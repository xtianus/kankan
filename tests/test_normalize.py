"""Normalization (workflow functional §5.1, technical §6; WF§15 tests 35–38, 44, 46), and normalizing a card again
(renormalize F§6 tests 1–9, T§6)."""
import json
import re
from pathlib import Path

import pytest

from kankan.config import read_json
from kankan.refstore import card_ref
from kankan import adapters, boardsettings, checklists, dispatcher, messages, normalize, notify, tune
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project, enable_devin, write_settings

NORMALIZED = normalize.NORMALIZED
CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    # No fast-poll windows: their real-time 🔥 indicator would change the asserted titles under parallel load.
    project = bind_project(git_repo, fake_trello, monkeypatch, fast_window_seconds=0)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def run(project):
    return dispatcher.cycle(project, start=Starts())


def card_of(fake, card_id):
    return fake.state["cards"][card_id]


def ordered(fake, list_id):
    """The open cards of a list, top first."""
    return [c["id"] for c in sorted((c for c in fake.state["cards"].values()
                                      if c["idList"] == list_id and not c.get("closed")), key=lambda c: c["pos"])]


def items(fake, card_id, checklist):
    return {item["name"]: item["state"] == "complete" for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklist for item in c["checkItems"]}


@pytest.mark.parametrize("add", [False, True])
def test_normalization_steps_and_stays(project, fake, add, monkeypatch):
    """HOLD, the Workflow items (defaults ticked, `do not use` unticked), members, prefix and one comment per stay; the
    prefix removed by hand normalizes again without a second comment; a later stay comments again."""
    write_settings(project.paths.repo, {"add_card_members": add, "workflow.skip-review-phase": True,
                                        "workflow.skip-partner-in-implementation": True})
    norm = project.cfg.lists["normalization"]
    raw = fake.add_card(norm, "Task", desc="")  # no description needed in Normalization
    member = fake.add_member("alice")
    fake.add_board_member(project.cfg.board_id, member)

    def unexpected_mention(*args):
        pytest.fail("normalization must not request mentions")

    monkeypatch.setattr(notify, "mention", unexpected_mention)
    report = run(project)
    assert (raw["id"], "normalized") in report.normalized
    card = card_of(fake, raw["id"])
    assert card["name"] == NORMALIZED + "Task"
    assert project.cfg.labels["hold"] in card["idLabels"]
    workflow = items(fake, raw["id"], checklists.WORKFLOW)
    assert set(checklists.WORKFLOW_ITEMS) <= set(workflow)
    assert workflow["skip review phase"] and not workflow["skip analysis phase"]
    assert workflow["skip partner in implementation"]  # strong-weak F§3: its workflow default
    assert not workflow["skip partner in review"] and not workflow["skip partner in integration"]  # partner-tests F§3.1
    assert "do not use claude for analysis" in workflow and "do not use codex for analysis" in workflow
    assert (member["id"] in card["idMembers"]) is add
    normalized = [c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]
    assert len(normalized) == 1
    assert normalized[0].startswith(messages.NORMALIZED)
    assert "@" not in normalized[0]
    stay = entry(project, raw["id"])["stay"]
    assert isinstance(stay, str) and stay and entry(project, raw["id"])["commented"] is True
    # nothing more while normalized and held
    run(project)
    assert len([c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]) == 1
    # the prefix removed by hand: normalized again, no second comment
    card["name"] = "Task"
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    assert len([c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]) == 1
    assert entry(project, raw["id"]) == {"stay": stay, "commented": True}
    # leaving by hand: the prefix goes once seen in a kankan list, the entry too
    fake.user_move(raw["id"], project.cfg.lists["blocked"])
    run(project)
    assert card_of(fake, raw["id"])["name"] == "Task"
    assert raw["id"] not in read_json(project.paths.kankan_dir / normalize.FILE, {})
    # a later stay, also of a card without a record, has another identifier and comments again
    fake.user_move(raw["id"], norm)
    run(project)
    assert comment_count(fake, raw["id"]) == 2
    assert all(c.startswith(messages.NORMALIZED) and "@" not in c for c in fake.card_comments(raw["id"]))
    assert entry(project, raw["id"])["stay"] != stay


@pytest.mark.parametrize(("committed", "local", "ticked"), [
    ("", "", False),
    ("workflow.skip-focused-tests=yes", "", True),
    ("workflow.skip-all-tests=yes", "", True),
    ("workflow.skip-all-tests=yes\nworkflow.skip-focused-tests=no", "", False),
    ("workflow.skip-all-tests=yes", "workflow.skip-all-tests=no", False),
], ids=["default", "new-key", "former-key", "former-and-new-key", "former-key-off-locally"])
def test_new_card_gets_skip_focused_tests_in_its_place(project, fake, committed, local, ticked):
    """Skip-focused-tests F§4 tests 1 and 10: a new card has `skip focused tests` between `skip review phase` and the
    full-suite box, ticked as the default or its former key says, and no `skip all tests`."""
    for file, text in ((tune.COMMITTED_FILE, committed), (tune.LOCAL_FILE, local)):
        path = project.main_checkout / tune.TUNE_DIR / file
        path.write_text((path.read_text() if path.exists() else "") + text + "\n")
    card_id = normalized_card(project, fake)
    names, workflow = item_names(fake, card_id), workflow_items(fake, card_id)
    place = names.index("skip focused tests")
    assert names[place - 1:place + 2] == [
        "skip review phase", "skip focused tests", "skip full test suite and kankan verify"]
    assert "skip all tests" not in names
    assert workflow["skip focused tests"] is ticked and not workflow["skip full test suite and kankan verify"]


def test_normalized_card_moved_to_implementation_by_hand_is_any_card_there(project, fake):
    """Workflow F§5.1 "Leaving", F§15 test 38: a normalized card the user drags to `Implementation` loses `✅ `,
    stays there and follows that list's rules: it waits while `HOLD` is on and is taken once the user removes it."""
    raw = fake.add_card(project.cfg.lists["normalization"], "Task")
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    fake.user_move(raw["id"], project.cfg.lists["impl"])
    report = run(project)
    card = card_of(fake, raw["id"])
    assert card["name"] == "Task" and card["idList"] == project.cfg.lists["impl"]
    assert raw["id"] not in {assignment.card for assignment in report.assignments}
    fake.user_label(raw["id"], project.cfg.labels["hold"], add=False)
    report = run(project)
    assert raw["id"] in {assignment.card for assignment in report.assignments}
    assert card_of(fake, raw["id"])["idList"] == project.cfg.lists["impl"]


def test_complete_card_gets_only_the_prefix_and_the_comment(project, fake):
    """Workflow F§5.1, F§15 test 35: a card that already carries `HOLD`, `Workflow` and every required item gets only
    the `✅ ` prefix and the comment; nothing is added to it and the items the user ticked stay ticked."""
    raw = fake.add_card(project.cfg.lists["normalization"], "Ready")
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    run(project)  # a first card shows the complete item list offered here
    wanted = items(fake, raw["id"], checklists.WORKFLOW)
    other = fake.add_card(project.cfg.lists["normalization"], "Prepared by hand")
    fake.user_label(other["id"], project.cfg.labels["hold"])
    checklists.ensure_items(project.board, project.trello.card(other["id"]), checklists.WORKFLOW,
                            [(name, name == "skip review phase") for name in wanted])
    before = len(fake.requests)
    run(project)
    written = [(method, path) for method, path in fake.requests[before:] if method in ("POST", "PUT", "DELETE")]
    assert not [path for _, path in written if "checkItems" in path or "checklists" in path or "idLabels" in path]
    assert card_of(fake, other["id"])["name"] == NORMALIZED + "Prepared by hand"
    assert len([c for c in fake.card_comments(other["id"]) if "this card is normalized" in c]) == 1
    assert {name for name, ticked in items(fake, other["id"], checklists.WORKFLOW).items() if ticked} \
        == {"skip review phase"}


def test_hold_removed_before_normalization_is_added_again(project, fake):
    raw = fake.add_card(project.cfg.lists["normalization"], "Task")
    fake.user_label(raw["id"], project.cfg.labels["hold"], add=False)
    run(project)
    assert project.cfg.labels["hold"] in card_of(fake, raw["id"])["idLabels"]


def test_edited_workflow_defaults_apply_only_to_newly_normalized_cards(project, fake):
    settings_path = project.paths.repo / "kankan.tune" / "config.properties"
    write_settings(project.paths.repo, {"workflow.skip-review-phase": True,
                                       "workflow.automatically-approve-technical-specification": True})
    norm = project.cfg.lists["normalization"]
    first = fake.add_card(norm, "Before settings edit")["id"]
    run(project)
    assert {name for name, ticked in items(fake, first, checklists.WORKFLOW).items() if ticked} == {
        "skip review phase", "automatically approve technical specification",
    }

    text = settings_path.read_text(encoding="utf-8")
    settings_path.write_text(text.replace("\nworkflow.skip-review-phase=yes\n", "\nworkflow.skip-review-phase=no\n"),
                             encoding="utf-8")
    second = fake.add_card(norm, "After settings edit")["id"]
    run(project)
    assert {name for name, ticked in items(fake, second, checklists.WORKFLOW).items() if ticked} == {
        "automatically approve technical specification",
    }
    assert items(fake, first, checklists.WORKFLOW)["skip review phase"]


def test_card_normalized_earlier_gets_the_new_partner_items_when_normalized_again(project, fake):
    """partner-tests T§2, workflow F§5.1: a card waiting with `✅ ` on HOLD keeps its checklist as the user left it (the
    two phase items stay absent); once back in `Normalization` without `✅ ` it gets them with the workflow defaults,
    its own ticks stay and no item is added twice."""
    write_settings(project.paths.repo, {"workflow.skip-partner-in-review": True})
    raw = fake.add_card(project.cfg.lists["normalization"], "Task")
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    gone = ("skip partner in review", "skip partner in integration")
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == raw["id"] and checklist["name"] == checklists.WORKFLOW:
            checklist["checkItems"] = [i for i in checklist["checkItems"] if i["name"] not in gone]
            for item in checklist["checkItems"]:
                if item["name"] == "skip review phase":
                    item["state"] = "complete"  # the user's tick
    run(project)
    waiting = items(fake, raw["id"], checklists.WORKFLOW)
    assert not set(gone) & set(waiting) and waiting["skip review phase"]
    card_of(fake, raw["id"])["name"] = "Task"
    run(project)
    workflow = items(fake, raw["id"], checklists.WORKFLOW)
    assert workflow["skip partner in review"] and not workflow["skip partner in integration"]
    assert workflow["skip review phase"]
    assert set(checklists.WORKFLOW_ITEMS) <= set(workflow)
    names = [item["name"] for c in fake.state["checklists"].values()
             if c["idCard"] == raw["id"] and c["name"] == checklists.WORKFLOW for item in c["checkItems"]]
    assert len(names) == len(set(names))


def test_hold_removed_routes_without_requiring_items(project, fake):
    """A normalized card whose items were removed by hand still routes on the removal of HOLD: `Analysis` bottom,
    `skip analysis phase` to `Implementation` bottom (with `Question done` on a question card), a merge request to
    `Implementation` top; no record is created for a card without one."""
    norm = project.cfg.lists["normalization"]
    fake.add_card(project.cfg.lists["analysis"], "Already in Analysis", desc="")  # no description: never taken
    fake.add_card(project.cfg.lists["impl"], "Already in Implementation", desc="")
    plain = fake.add_card(norm, "Plain")
    skip = fake.add_card(norm, "Skip")
    question = fake.add_card(norm, "Question?")
    fake.user_label(question["id"], project.cfg.labels["question"])
    run(project)
    for checklist in list(fake.state["checklists"].values()):
        if checklist["idCard"] == plain["id"]:
            del fake.state["checklists"][checklist["id"]]  # the user removed the checklist
    for raw in (skip, question):
        for checklist in fake.state["checklists"].values():
            if checklist["idCard"] == raw["id"]:
                for item in checklist["checkItems"]:
                    if item["name"] == "skip analysis phase":
                        fake.user_tick_check_item(raw["id"], item["id"])
    for raw in (plain, skip, question):
        fake.user_label(raw["id"], project.cfg.labels["hold"], add=False)
    report = run(project)
    assert {(plain["id"], "routed:analysis"), (skip["id"], "routed:impl"),
            (question["id"], "routed:impl")} <= set(report.normalized)
    assert card_of(fake, plain["id"])["idList"] == project.cfg.lists["analysis"]
    assert card_of(fake, plain["id"])["name"] == "Plain"
    assert card_of(fake, skip["id"])["idList"] == project.cfg.lists["impl"]
    assert ordered(fake, project.cfg.lists["analysis"])[-1] == plain["id"]  # the bottom
    impl = project.cfg.lists["impl"]
    assert ordered(fake, impl)[-2:] in ([skip["id"], question["id"]], [question["id"], skip["id"]])
    taken = {assignment.card for assignment in report.assignments}
    assert len(taken & {skip["id"], question["id"]}) == 1  # one implementer: the other card waits with `Force start`
    offer = {raw["id"]: {} if raw["id"] in taken else {checklists.FORCE_START: False} for raw in (skip, question)}
    assert items(fake, question["id"], checklists.USER_COMMANDS) == {
        checklists.QUESTION_DONE: False, **offer[question["id"]]}
    question_checklists = [c for c in fake.state["checklists"].values() if c["idCard"] == question["id"]]
    assert [c["name"] for c in sorted(question_checklists, key=lambda c: c["pos"])] == [
        checklists.USER_COMMANDS, checklists.WORKFLOW]
    assert items(fake, skip["id"], checklists.USER_COMMANDS) == offer[skip["id"]]
    # routing creates no record: the only one is the analyst's assignment in the same cycle's dispatch
    assert Record.from_blob(project.refs.read(card_ref(plain["id"])).meta).held == "assigned"


@pytest.mark.parametrize("bottom", [False, True])
def test_merge_request_items_ticked_and_routed_to_impl_top(project, fake, bottom):
    """Workflow F§9.6, F§15 test 39: a merge request is normalized with `skip analysis phase` and `skip review phase`
    ticked and, once `HOLD` is removed, goes to the top or the bottom of `Implementation` as requested."""
    impl = project.cfg.lists["impl"]
    first = fake.add_card(impl, "Existing", desc="")  # no description: never taken
    raw = fake.add_card(project.cfg.lists["normalization"], "Merge", desc="kankan-merge-request: abc\n")
    record = Record(card=raw["id"], short=raw["shortLink"], stage="normalization", kind="merge_request",
                    merge_request={"bottom": bottom})
    project.refs.create(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()))
    run(project)
    workflow = items(fake, raw["id"], checklists.WORKFLOW)
    assert workflow["skip analysis phase"] and workflow["skip review phase"]
    fake.user_label(raw["id"], project.cfg.labels["hold"], add=False)
    run(project)
    card = card_of(fake, raw["id"])
    assert card["idList"] == impl
    assert ordered(fake, impl) == ([first["id"], raw["id"]] if bottom else [raw["id"], first["id"]])
    assert Record.from_blob(project.refs.read(card_ref(raw["id"])).meta).stage == "impl"


def test_card_created_in_analysis_has_no_workflow_checklist(project, fake):
    """WF§15 test 37: a card created in `Analysis` is not normalized, whatever the defaults."""
    write_settings(project.paths.repo, {"workflow.skip-analysis-phase": True})
    raw = fake.add_card(project.cfg.lists["analysis"], "Task")
    report = run(project)
    card = card_of(fake, raw["id"])
    assert items(fake, raw["id"], checklists.WORKFLOW) == {}
    assert project.cfg.labels["hold"] not in card["idLabels"]
    assert card["idList"] == project.cfg.lists["analysis"]
    # `skip analysis phase` acts only when a card leaves `Normalization`: this one is given to an analyst
    assert raw["id"] in {assignment.card for assignment in report.assignments}


def test_normalization_off_or_list_archived_pauses(project, fake):
    norm = project.cfg.lists["normalization"]
    raw = fake.add_card(norm, "Task")
    fake.state["lists"][norm]["closed"] = True
    report = run(project)
    assert report.normalized == [] and "read" not in report.errors
    assert card_of(fake, raw["id"])["name"] == "Task"


@pytest.mark.parametrize("selected", [True, False])
def test_skip_affected_files_default_and_preserved_selection(project, fake, selected):
    option = checklists.SKIP_AFFECTED_FILES_CHECK
    norm = project.cfg.lists["normalization"]
    first = fake.add_card(norm, "Default")
    run(project)
    assert not items(fake, first["id"], checklists.WORKFLOW)[option]
    write_settings(project.paths.repo, {"workflow.skip-affected-files-check": True})
    second = fake.add_card(norm, "Configured")
    run(project)
    assert items(fake, second["id"], checklists.WORKFLOW)[option]
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == second["id"] and checklist["name"] == checklists.WORKFLOW:
            for item in checklist["checkItems"]:
                if item["name"] == option:
                    item["state"] = "complete" if selected else "incomplete"
    card_of(fake, second["id"])["name"] = "Configured"
    run(project)
    assert items(fake, second["id"], checklists.WORKFLOW)[option] is selected


def agent_items(fake, card_id):
    """The `only use` and `do not use` items of the card's `Workflow` checklist in board order, with their ticks."""
    found = [item for c in fake.state["checklists"].values()
             if c["idCard"] == card_id and c["name"] == checklists.WORKFLOW for item in c["checkItems"]]
    return [(item["name"], item["state"] == "complete") for item in sorted(found, key=lambda item: item["pos"])
            if item["name"].startswith(("only use ", "do not use "))]


def test_agent_items_include_known_harnesses_in_every_phase(project, fake):
    """Every known harness is offered in each phase regardless of phase settings."""
    from tests.test_choose_type import write_card_values
    codex = "codex-gpt61sol-high"
    norm = project.cfg.lists["normalization"]
    expected = [(f"do not use {name} for {phase}", False)
                for phase in ("analysis", "implementation", "review") for name in ("claude", "codex")]

    for phase, values in {
        "analysis": {"claude": None, "codex": codex},
        "impl": {"claude": None, "codex": codex},
        "review": {"claude": CLAUDE, "codex": codex},
    }.items():
        write_card_values(project, phase, values)
    raw = fake.add_card(norm, "Mixed", desc="")
    run(project)
    assert agent_items(fake, raw["id"]) == expected

    write_card_values(project, "review", {"claude": None, "codex": None})
    raw = fake.add_card(norm, "Disabled", desc="")
    run(project)
    assert agent_items(fake, raw["id"]) == expected


def test_offered_items_canonical_order_with_restored_shipped_adapter(project):

    home = Path.home()
    user_file = home / ".config" / "kankan" / "agents.json"
    existing = json.loads(user_file.read_text()) if user_file.exists() else {}
    existing["claude"] = None
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_text(json.dumps(existing))
    tune = project.main_checkout / "kankan.tune"
    tune.mkdir(exist_ok=True)
    (tune / "agents.json").write_text(json.dumps({"custom": {}, "claude": adapters._shipped()["claude"]}))
    assert normalize.offered_items(project) == [
        f"do not use {name} for {phase}"
        for phase in ("analysis", "implementation", "review")
        for name in ("claude", "codex", "custom")
    ]


def test_new_adapter_is_added_on_next_normalization_stay(project, fake):
    card_id = normalized_card(project, fake)
    tick_box(fake, card_id, "do not use claude for review")
    before = agent_items(fake, card_id)
    tune = project.main_checkout / "kankan.tune"
    tune.mkdir(exist_ok=True)
    (tune / "agents.json").write_text(json.dumps({"custom": adapters._shipped()["claude"]}))
    run(project)
    assert agent_items(fake, card_id) == before
    move_away(project, fake, card_id)
    move_back(project, fake, card_id)
    assert agent_items(fake, card_id) == before + [
        (f"do not use custom for {phase}", False)
        for phase in ("analysis", "implementation", "review")
    ]


@pytest.mark.parametrize("untick", [False, True])
def test_generated_review_exclusion_controls_assignment(project, fake, untick):
    from tests.test_choose_type import CODEX, write_card_values
    from tests.test_dispatcher_cycle import record_of, release

    project.cfg.agents["phases"]["review"].append({"type": CODEX, "max": 1})
    save_config(project.paths, project.cfg)
    write_card_values(project, "review", {"claude": None, "codex": CODEX})
    card_id = normalized_card(project, fake)
    tick_box(fake, card_id, "do not use claude for review")
    busy = fake.add_card(project.cfg.lists["review"], "Busy", desc="Specification")
    tick = project.trello.card(busy["id"])
    checklists.ensure_items(project.board, tick, checklists.WORKFLOW, [("do not use claude for review", True)])
    write_card_values(project, "review", {"claude": CLAUDE, "codex": CODEX})
    run(project)
    assert record_of(project, busy["id"]).holder_type == CODEX
    fake.user_move(card_id, project.cfg.lists["review"])
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    run(project)
    assert record_of(project, card_id) is None
    if untick:
        tick_box(fake, card_id, "do not use claude for review", False)
    else:
        release(project, fake, busy)
        run(project)  # The released instance is removed before another card can be assigned.
    run(project)
    assert record_of(project, card_id).holder_type == (CLAUDE if untick else CODEX)


def test_missing_settings_and_optional_harness_inventory(project, fake, agent_path):

    review = fake.add_card(project.cfg.lists["kankan"], "Review Agents")
    card_id = normalized_card(project, fake)
    assert ("do not use claude for review", False) in agent_items(fake, card_id)
    assert not any("devin" in name for name, _ in agent_items(fake, card_id))
    checklist = project.trello.create_checklist(review["id"], "claude")
    project.trello.create_check_item(checklist.id, "claude enabled", True, card_id=review["id"])
    incomplete = normalized_card(project, fake, "Incomplete")
    assert ("do not use claude for review", False) in agent_items(fake, incomplete)
    fake.state["cards"][review["id"]]["closed"] = True
    absent = normalized_card(project, fake, "Absent settings")
    assert ("do not use claude for review", False) in agent_items(fake, absent)
    enable_devin(agent_path)
    offered = normalize.offered_items(project)
    assert offered == [f"do not use {name} for {phase}"
                       for phase in ("analysis", "implementation", "review")
                       for name in ("claude", "codex", "devin")]


def test_normalizing_again_keeps_the_items_naming_a_type(project, fake):
    """harness-items F§5 test 3."""
    raw = fake.add_card(project.cfg.lists["normalization"], "Task", desc="")
    run(project)
    checklist = next(c for c in fake.state["checklists"].values()
                     if c["idCard"] == raw["id"] and c["name"] == checklists.WORKFLOW)
    for phase, ticked in (("analysis", True), ("review", False)):
        project.trello.create_check_item(checklist["id"], f"only use {CLAUDE} for {phase}", ticked, card_id=raw["id"])
    card_of(fake, raw["id"])["name"] = "Task"
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    typed = [(name, ticked) for name, ticked in agent_items(fake, raw["id"]) if CLAUDE in name]
    assert typed == [(f"only use {CLAUDE} for analysis", True), (f"only use {CLAUDE} for review", False)]


def test_normalizing_adds_exclusions_beside_the_only_use_items(project, fake):
    """excluded-agents F§8 test 8: a card carrying only the `only use` items of an earlier version."""
    raw = fake.add_card(project.cfg.lists["normalization"], "Task", desc="")
    checklist = project.trello.create_checklist(raw["id"], checklists.WORKFLOW)
    earlier = [("only use claude for analysis", True), ("only use claude for review", False)]
    for name, ticked in earlier:
        project.trello.create_check_item(checklist.id, name, ticked, card_id=raw["id"])
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    assert agent_items(fake, raw["id"]) == earlier + [
        (name, False) for name in normalize.offered_items(project)]


# ------------------------------------------------------------------ normalizing a card again (renormalize F§6)


def comment_count(fake, card_id):
    return len([c for c in fake.card_comments(card_id) if "this card is normalized" in c])


def entry(project, card_id):
    return read_json(project.paths.kankan_dir / normalize.FILE, {}).get(card_id)


def workflow_items(fake, card_id):
    return items(fake, card_id, checklists.WORKFLOW)


def item_names(fake, card_id):
    """Every `Workflow` item name of the card, duplicates included."""
    return [item["name"] for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklists.WORKFLOW for item in c["checkItems"]]


def delete_boxes(fake, card_id, *names):
    """The user deletes these `Workflow` boxes."""
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == card_id and checklist["name"] == checklists.WORKFLOW:
            checklist["checkItems"] = [i for i in checklist["checkItems"] if i["name"] not in names]


def tick_box(fake, card_id, name, on=True):
    """The user ticks or unticks a `Workflow` box."""
    [found] = [item for c in fake.state["checklists"].values()
               if c["idCard"] == card_id and c["name"] == checklists.WORKFLOW
               for item in c["checkItems"] if item["name"] == name]
    fake.user_tick_check_item(card_id, found["id"], on)


def move_away(project, fake, card_id, list_id=None):
    """The user moves the card out of `Normalization` (to a list of their own unless ``list_id``), seen by a poll."""
    if list_id is None:
        list_id = fake.add_list(project.cfg.board_id, "My list")["id"]
    fake.user_move(card_id, list_id)
    run(project)
    assert entry(project, card_id) is None


def move_back(project, fake, card_id):
    fake.user_move(card_id, project.cfg.lists["normalization"])
    run(project)


def has_hold(project, fake, card_id):
    return project.cfg.labels["hold"] in card_of(fake, card_id)["idLabels"]


def normalized_card(project, fake, name="Task", **kwargs):
    raw = fake.add_card(project.cfg.lists["normalization"], name, **kwargs)
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + name
    return raw["id"]


def test_returning_card_gets_the_deleted_boxes_and_keeps_the_ticks(project, fake):
    """Renormalize F§6 test 1: back with `✅ ` and `HOLD`, the deleted boxes return with the workflow defaults, every
    other box keeps its tick, a new comment is written and the title has one `✅ `."""
    write_settings(project.paths.repo, {"workflow.skip-review-phase": True})
    card_id = normalized_card(project, fake)
    move_away(project, fake, card_id)
    delete_boxes(fake, card_id, "skip review phase", "skip focused tests")
    tick_box(fake, card_id, "skip implementation plan")
    before = workflow_items(fake, card_id)
    move_back(project, fake, card_id)
    after = workflow_items(fake, card_id)
    assert after == {**before, "skip review phase": True, "skip focused tests": False}
    assert len(item_names(fake, card_id)) == len(set(item_names(fake, card_id)))
    assert card_of(fake, card_id)["name"] == NORMALIZED + "Task"
    assert has_hold(project, fake, card_id)
    assert comment_count(fake, card_id) == 2


def test_returning_card_without_hold_waits_then_goes_on_as_its_boxes_say(project, fake):
    """Renormalize F§6 test 2: back with `✅ ` and without `HOLD`, the card gets `HOLD` and stays; once the user removes
    it, the card follows its boxes."""
    card_id = normalized_card(project, fake)
    move_away(project, fake, card_id)
    tick_box(fake, card_id, "skip analysis phase")
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    move_back(project, fake, card_id)
    assert has_hold(project, fake, card_id)
    assert card_of(fake, card_id)["idList"] == project.cfg.lists["normalization"]
    assert comment_count(fake, card_id) == 2
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    report = run(project)
    assert (card_id, "routed:impl") in report.normalized
    assert card_of(fake, card_id)["idList"] == project.cfg.lists["impl"]
    assert card_of(fake, card_id)["name"] == "Task"


def test_changed_defaults_change_no_box_of_a_returning_card(project, fake):
    """Renormalize F§6 test 3: the workflow defaults change in both directions between two stays; no box changes."""
    write_settings(project.paths.repo, {"workflow.skip-review-phase": True, "workflow.skip-focused-tests": False})
    card_id = normalized_card(project, fake)
    before = workflow_items(fake, card_id)
    assert before["skip review phase"] and not before["skip focused tests"]
    move_away(project, fake, card_id)
    write_settings(project.paths.repo, {"workflow.skip-review-phase": False, "workflow.skip-focused-tests": True})
    move_back(project, fake, card_id)
    assert workflow_items(fake, card_id) == before
    assert comment_count(fake, card_id) == 2


@pytest.mark.parametrize("source", ["analysis", "done", "user-list-without-prefix"])
def test_card_coming_back_from_anywhere_is_normalized_with_a_new_comment(project, fake, source):
    """Renormalize F§6 test 4: back from a phase list, from `Done` without a record, or from a list of the user with
    `✅ ` removed, the card is normalized and gets a new comment."""
    card_id = normalized_card(project, fake)
    if source == "user-list-without-prefix":
        move_away(project, fake, card_id)
        fake.user_rename(card_id, "Task")
    else:
        move_away(project, fake, card_id, project.cfg.lists[source])
    assert project.refs.read(card_ref(card_id)) is None
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    move_back(project, fake, card_id)
    assert card_of(fake, card_id)["name"] == NORMALIZED + "Task"
    assert has_hold(project, fake, card_id)
    assert comment_count(fake, card_id) == 2


def test_returning_legacy_card_gets_missing_exclusions(project, fake):
    """A later stay appends missing exclusions and preserves existing items and ticks."""
    card_id = normalized_card(project, fake)
    tick_box(fake, card_id, "do not use claude for review")
    missing = [f"do not use codex for {phase}" for phase in ("analysis", "implementation", "review")]
    delete_boxes(fake, card_id, *missing)
    before = agent_items(fake, card_id)
    run(project)
    assert agent_items(fake, card_id) == before
    move_away(project, fake, card_id)
    move_back(project, fake, card_id)
    assert agent_items(fake, card_id) == before + [(name, False) for name in missing]


def test_copy_of_a_normalized_card_is_normalized_and_keeps_its_ticks(project, fake):
    """Renormalize F§6 test 6: a new card whose title has `✅ ` and which has ticked boxes is normalized like any new
    card."""
    raw = fake.add_card(project.cfg.lists["normalization"], NORMALIZED + "Copy")
    checklist = project.trello.create_checklist(raw["id"], checklists.WORKFLOW)
    for name, ticked in (("skip focused tests", True), ("skip review phase", False)):
        project.trello.create_check_item(checklist.id, name, ticked, card_id=raw["id"])
    run(project)
    workflow = workflow_items(fake, raw["id"])
    assert set(checklists.WORKFLOW_ITEMS) <= set(workflow)
    assert workflow["skip focused tests"] and not workflow["skip review phase"]
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Copy"
    assert has_hold(project, fake, raw["id"])
    assert comment_count(fake, raw["id"]) == 1


@pytest.mark.parametrize("former", [True, False])
@pytest.mark.parametrize("new", ["skip focused tests", "skip partner in implementation"])
def test_renamed_option_keeps_the_tick_of_the_former_box(project, fake, new, former):
    """Renormalize F§6 test 7, skip-focused-tests F§4 test 8: the box added under the new name takes the tick of the
    former one, against the opposite default; the full-suite box keeps its own tick; once both boxes are there the
    former one has no effect."""
    old, full = checklists.FORMER_NAMES[new], "skip full test suite and kankan verify"
    write_settings(project.paths.repo, {f"workflow.{new.replace(' ', '-')}": not former})
    raw = fake.add_card(project.cfg.lists["normalization"], "Task")
    checklist = project.trello.create_checklist(raw["id"], checklists.WORKFLOW)
    project.trello.create_check_item(checklist.id, old, former, card_id=raw["id"])
    project.trello.create_check_item(checklist.id, full, not former, card_id=raw["id"])
    run(project)
    workflow = workflow_items(fake, raw["id"])
    assert workflow[new] is former and workflow[old] is former and workflow[full] is not former
    tick_box(fake, raw["id"], new, not former)
    move_away(project, fake, raw["id"])
    move_back(project, fake, raw["id"])
    workflow = workflow_items(fake, raw["id"])
    assert workflow[new] is not former and workflow[old] is former and workflow[full] is not former
    assert checklists.option(project.trello.card(raw["id"]), new, project.settings) is not former


@pytest.mark.parametrize("former", [True, False])
@pytest.mark.parametrize("change", ["tick", "delete"])
@pytest.mark.parametrize("new", ["skip focused tests", "skip partner in implementation"])
def test_former_box_is_read_when_the_new_one_is_added(project, fake, monkeypatch, new, change, former):
    """Renormalize F§3, skip-focused-tests F§4 test 8: the user changes the former box after normalization decided which
    boxes to add. The new box takes its tick as it is when the box is added, or the default when it was deleted."""
    old = checklists.FORMER_NAMES[new]
    write_settings(project.paths.repo, {f"workflow.{new.replace(' ', '-')}": not former})
    raw = fake.add_card(project.cfg.lists["normalization"], "Task")
    checklist = project.trello.create_checklist(raw["id"], checklists.WORKFLOW)
    project.trello.create_check_item(checklist.id, old, former, card_id=raw["id"])
    ensure, changed = checklists.ensure_items, []

    def change_then_ensure(board, card, name, wanted, accept=None):
        if name == checklists.WORKFLOW and card.id == raw["id"] and not changed:
            changed.append(card.id)
            if change == "tick":
                tick_box(fake, raw["id"], old, not former)
            else:
                delete_boxes(fake, raw["id"], old)
        return ensure(board, card, name, wanted, accept)

    monkeypatch.setattr(checklists, "ensure_items", change_then_ensure)
    run(project)
    assert changed and workflow_items(fake, raw["id"])[new] is not former


def test_waiting_card_is_left_alone_until_the_prefix_is_removed(project, fake):
    """Renormalize F§6 test 8: a waiting card with a deleted box is not written to over two polls; without `✅ ` it is
    completed, with no second comment."""
    card_id = normalized_card(project, fake)
    delete_boxes(fake, card_id, "skip focused tests")
    ids = [card_id] + [c["id"] for c in fake.state["checklists"].values() if c["idCard"] == card_id]
    before = len(fake.requests)
    run(project)
    run(project)
    assert not [(method, path) for method, path in fake.requests[before:]
                if method != "GET" and any(i in path for i in ids)]
    assert "skip focused tests" not in workflow_items(fake, card_id)
    assert comment_count(fake, card_id) == 1
    fake.user_rename(card_id, "Task")
    run(project)
    assert "skip focused tests" in workflow_items(fake, card_id)
    assert card_of(fake, card_id)["name"] == NORMALIZED + "Task"
    assert comment_count(fake, card_id) == 1


@pytest.mark.parametrize("path,skip", [(r"/idLabels$", 0), (r"/checkItems$", 1), (r"/actions/comments$", 0)],
                         ids=["label", "middle-box", "comment"])
def test_interrupted_normalization_of_a_returning_card_finishes(project, fake, path, skip):
    """Renormalize F§6 test 9: a refused request leaves the work incomplete; the next poll finishes it, adds nothing
    twice and writes one comment for the stay."""
    card_id = normalized_card(project, fake)
    move_away(project, fake, card_id)
    delete_boxes(fake, card_id, "skip review phase", "skip focused tests", "skip affected files check")
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    fake.inject("POST", path, "400", skip=skip)
    before = len(fake.requests)
    move_back(project, fake, card_id)
    assert all(fault[3] == 0 for fault in fake.faults)  # the refused request was made
    assert len([p for m, p in fake.requests[before:] if m == "POST" and re.search(path, p)]) == skip + 1
    assert entry(project, card_id)["commented"] is False
    assert comment_count(fake, card_id) == 1
    stay = entry(project, card_id)["stay"]
    run(project)
    assert entry(project, card_id) == {"stay": stay, "commented": True}
    names = item_names(fake, card_id)
    assert set(checklists.WORKFLOW_ITEMS) <= set(names) and len(names) == len(set(names))
    assert has_hold(project, fake, card_id)
    assert card_of(fake, card_id)["name"] == NORMALIZED + "Task"
    assert comment_count(fake, card_id) == 2


def test_returning_merge_request_gets_its_skip_box_ticked(project, fake):
    """Renormalize T§6, F§3: a returning merge request gets the deleted `skip analysis phase` box ticked, and the
    `skip review phase` box the user unticked stays unticked."""
    card_id = normalized_card(project, fake, "Merge", desc="kankan-merge-request: abc\n")
    move_away(project, fake, card_id)
    delete_boxes(fake, card_id, "skip analysis phase")
    tick_box(fake, card_id, "skip review phase", False)
    move_back(project, fake, card_id)
    workflow = workflow_items(fake, card_id)
    assert workflow["skip analysis phase"] and not workflow["skip review phase"]


def test_entries_of_the_earlier_version(project, fake):
    """Renormalize T§6, F§4: a `✅ ` card with an entry of the earlier version is left alone; without an entry it is
    normalized."""
    norm = project.cfg.lists["normalization"]
    current = fake.add_card(norm, NORMALIZED + "Current")
    came_back = fake.add_card(norm, NORMALIZED + "Came back")
    for raw in (current, came_back):
        fake.user_label(raw["id"], project.cfg.labels["hold"])
    normalize.save(project.paths, {current["id"]: {"stay": 1, "commented": True}})
    run(project)
    assert workflow_items(fake, current["id"]) == {} and comment_count(fake, current["id"]) == 0
    assert entry(project, current["id"]) == {"stay": 1, "commented": True}
    assert set(checklists.WORKFLOW_ITEMS) <= set(workflow_items(fake, came_back["id"]))
    assert comment_count(fake, came_back["id"]) == 1


def test_card_back_right_after_its_routing_is_a_new_stay(project, fake):
    """Renormalize T§1: kankan's own routing ends the stay, also when the user moves the card back before another
    board read."""
    card_id = normalized_card(project, fake, desc="")  # no description: no agent takes it in `Analysis`
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    assert (card_id, "routed:analysis") in run(project).normalized
    assert entry(project, card_id) is None
    move_back(project, fake, card_id)
    assert has_hold(project, fake, card_id)
    assert comment_count(fake, card_id) == 2


def test_stays_end_while_the_list_is_archived(project, fake):
    """Renormalize T§1: with the list archived, a card seen in another list ends its stay; one that is in the archived
    list, or absent from the board read, keeps it."""
    norm = project.cfg.lists["normalization"]
    moved, waiting = normalized_card(project, fake, "Moved"), normalized_card(project, fake, "Waiting")
    absent = {"stay": "0a1b2c3d", "commented": True}
    entries = read_json(project.paths.kankan_dir / normalize.FILE, {})
    normalize.save(project.paths, {**entries, "f" * 24: absent})
    fake.state["lists"][norm]["closed"] = True
    fake.user_label(moved, project.cfg.labels["hold"], add=False)
    move_away(project, fake, moved)
    assert entry(project, waiting) == entries[waiting] and entry(project, "f" * 24) == absent
    fake.state["lists"][norm]["closed"] = False
    move_back(project, fake, moved)
    assert has_hold(project, fake, moved) and card_of(fake, moved)["idList"] == norm
    assert (comment_count(fake, moved), comment_count(fake, waiting)) == (2, 1)


@pytest.mark.parametrize("gemini_only", [False, True])
def test_normalized_card_offers_antigravity_group_exclusions(project, fake, agent_path, gemini_only):
    from tests.helpers import enable_agy

    catalog = "tests/fixtures/models/agy-gemini-models.tsv" if gemini_only else "tests/fixtures/models/agy-models.tsv"
    enable_agy(agent_path, catalog=catalog)
    card_id = normalized_card(project, fake)
    offered = agent_items(fake, card_id)
    for phase in ("analysis", "implementation", "review"):
        agy = (f"do not use agy for {phase}", False)
        third = (f"do not use agy3p for {phase}", False)
        assert agy in offered
        if gemini_only:
            assert third not in offered
        else:
            assert offered.index(third) == offered.index(agy) + 1
