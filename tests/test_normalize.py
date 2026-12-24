"""Normalization (workflow functional §5.1, technical §6; WF§15 tests 35–38, 44, 46)."""
import pytest

from kankan.config import read_json
from kankan.refstore import card_ref
from kankan import boardsettings, checklists, dispatcher, normalize
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project, write_settings

NORMALIZED = normalize.NORMALIZED
CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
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
def test_normalization_steps_and_stays(project, fake, add):
    """HOLD, the Workflow items (defaults ticked, `do not use` unticked), members, prefix and one comment per stay; the
    prefix removed by hand normalizes again without a second comment; a later stay comments again."""
    write_settings(project.paths.repo, {"add_card_members": add, "workflow.skip-review-phase": True,
                                        "workflow.skip-partner-in-implementation": True})
    norm = project.cfg.lists["normalization"]
    raw = fake.add_card(norm, "Task", desc="")  # no description needed in Normalization
    member = fake.add_member("alice")
    fake.add_board_member(project.cfg.board_id, member)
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
    assert "do not use claude for analysis" in workflow and not any("codex" in item for item in workflow)
    assert (member["id"] in card["idMembers"]) is add
    normalized = [c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]
    assert len(normalized) == 1
    assert normalized[0].count("@boardowner") == (0 if add else 1)
    assert read_json(project.paths.kankan_dir / normalize.FILE, {})[raw["id"]] == {"stay": 1, "commented": True}
    # nothing more while normalized and held
    run(project)
    assert len([c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]) == 1
    # the prefix removed by hand: normalized again, no second comment
    card["name"] = "Task"
    run(project)
    assert card_of(fake, raw["id"])["name"] == NORMALIZED + "Task"
    assert len([c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]) == 1
    # leaving by hand: the prefix goes once seen in a kankan list, the entry too
    fake.user_move(raw["id"], project.cfg.lists["blocked"])
    run(project)
    assert card_of(fake, raw["id"])["name"] == "Task"
    assert raw["id"] not in read_json(project.paths.kankan_dir / normalize.FILE, {})
    # a record keeps the stay count: the next stay comments again
    record = Record(card=raw["id"], short=raw["shortLink"], stage="normalization", normalization_stay=1)
    project.refs.create(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()))
    fake.user_move(raw["id"], norm)
    run(project)
    assert len([c for c in fake.card_comments(raw["id"]) if "this card is normalized" in c]) == 2
    assert Record.from_blob(project.refs.read(card_ref(raw["id"])).meta).normalization_stay == 2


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
    assert items(fake, question["id"], checklists.USER_COMMANDS) == {checklists.QUESTION_DONE: False}
    question_checklists = [c for c in fake.state["checklists"].values() if c["idCard"] == question["id"]]
    assert [c["name"] for c in sorted(question_checklists, key=lambda c: c["pos"])] == [
        checklists.USER_COMMANDS, checklists.WORKFLOW]
    assert items(fake, skip["id"], checklists.USER_COMMANDS) == {}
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


def test_agent_items_follow_the_serving_harnesses(project, fake):
    """harness-items F§5 tests 1 and 2, harness-enable F§7 and F§11 test 15: a newly normalized card is offered one
    item per harness serving each phase at that moment, and none of a disabled harness."""
    from tests.test_choose_type import write_card_values
    codex = "codex-gpt61sol-high"
    norm = project.cfg.lists["normalization"]

    def normalized(values):
        for phase in ("analysis", "impl", "review"):
            write_card_values(project, phase, values[phase])
        raw = fake.add_card(norm, "Task", desc="")
        run(project)
        return agent_items(fake, raw["id"])

    def unticked(*pairs):
        return [(f"do not use {who} for {phase}", False) for who, phase in pairs]

    both = {"claude": CLAUDE, "codex": codex}
    assert normalized({phase: both for phase in ("analysis", "impl", "review")}) == unticked(
        ("claude", "analysis"), ("codex", "analysis"), ("claude", "implementation"), ("codex", "implementation"),
        ("claude", "review"), ("codex", "review"))
    claude = {"claude": CLAUDE}
    assert normalized({"analysis": claude, "impl": claude, "review": both}) == unticked(
        ("claude", "analysis"), ("claude", "implementation"), ("claude", "review"), ("codex", "review"))
    only_codex = {"claude": None, "codex": codex}
    assert normalized({phase: only_codex for phase in ("analysis", "impl", "review")}) == unticked(
        ("codex", "analysis"), ("codex", "implementation"), ("codex", "review"))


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
        (f"do not use claude for {phase}", False) for phase in ("analysis", "implementation", "review")]
