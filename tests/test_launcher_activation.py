"""The activation of an assignment by its instance's launcher (agents technical §6.4): the recheck of eligibility
rules 2 to 10 and of the type match against ``holder_type`` (else ``release_unsent``, which clears the ``claim_order``
it gave), the record scan that finds an assignment without a hint (review focus 1), the card's preparation, the
members, the implementer label and the claim comment."""
import pytest

from kankan import gitutil
from kankan.refstore import card_ref
from kankan import (activation, boardsettings, checklists, costs, dispatcher, instances, instancestate, tune,
                       worktrees)
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.config import save_config
from kankan.model_catalog import parse_type
from tests.helpers import bind_project, write_settings

CLAUDE = "claude-opus55-medium"
IMPL_CLAUDE = "impl: claude-opus55-medium"  # the implementer label (workflow T§8.1)
OTHER = "claude-opus55-high"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def leases(project):
    held = []

    def occupy(name, agent_type=CLAUDE):
        if project.refs.read(f"refs/agent-instances/{name}") is None:
            instances.create(project, name, agent_type)
        lease = instances.occupy(project, name)
        held.append(lease)
        return lease
    yield occupy
    for lease in held:
        instances.release(project, lease)


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def reserve(project, card, stage, instance, assignment, **fields):
    """A record as the dispatcher's assignment writes it (agents T§6.4 step 3)."""
    fields.setdefault("holder_type", CLAUDE)
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, holder=instance, assignment=assignment,
                    held="assigned", **fields)
    current = project.refs.read(card_ref(card["id"]))
    oid = project.refs.write_blob(record.to_dict())
    if current is None:
        project.refs.create(card_ref(card["id"]), oid)
    else:
        assert project.refs.update(card_ref(card["id"]), oid, current.oid)
    return record


def tick_only_use(project, card_id, item):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklists.WORKFLOW, [(item, True)])


def test_activation_rechecks_rules_2_to_9_and_releases_unsent(project, fake, leases):
    """A card changed between the assignment and the activation is given back (``release_unsent``): `HOLD`
    (rule 2), an emptied description (rule 3), a ticked `only use` naming another harness and an implementer label of
    another type; the ``claim_order`` the assignment gave is cleared, an earlier one kept. An eligible card is
    activated: ``held=active`` with the lease's session, its branch checked out, the instance state naming the task
    before the record says so."""
    cfg = project.cfg
    lease = leases("impl-claude-1")
    held = fake.add_card(cfg.lists["impl"], "On hold")
    reserve(project, held, "impl", lease.instance, "a" * 16, claim_order=7, claim_assignment="a" * 16)
    fake.user_label(held["id"], cfg.labels["hold"])
    assert activation.activate(project, lease, held["id"], "a" * 16) is None
    record = record_of(project, held["id"])
    assert record.holder is None and record.held is None and record.claim_order is None

    emptied = fake.add_card(cfg.lists["impl"], "Emptied", desc="   ")
    reserve(project, emptied, "impl", lease.instance, "b" * 16, claim_order=3, claim_assignment="c" * 16)
    assert activation.activate(project, lease, emptied["id"], "b" * 16) is None
    record = record_of(project, emptied["id"])
    assert record.holder is None and record.claim_order == 3  # another assignment gave it: kept

    other_harness = fake.add_card(cfg.lists["impl"], "Only codex")
    reserve(project, other_harness, "impl", lease.instance, "d" * 16)
    tick_only_use(project, other_harness["id"], "only use codex for implementation")
    assert activation.activate(project, lease, other_harness["id"], "d" * 16) is None
    assert record_of(project, other_harness["id"]).holder is None

    excluded = fake.add_card(cfg.lists["impl"], "Not claude")
    reserve(project, excluded, "impl", lease.instance, "2" * 16)
    tick_only_use(project, excluded["id"], "do not use claude for implementation")
    assert activation.activate(project, lease, excluded["id"], "2" * 16) is None
    assert record_of(project, excluded["id"]).holder is None

    labelled = fake.add_card(cfg.lists["impl"], "Labelled for another type")
    label = fake.add_label(cfg.board_id, OTHER, "blue")
    fake.user_label(labelled["id"], label["id"])
    reserve(project, labelled, "impl", lease.instance, "e" * 16)
    assert activation.activate(project, lease, labelled["id"], "e" * 16) is None
    assert record_of(project, labelled["id"]).holder is None

    moved = fake.add_card(cfg.lists["impl"], "Moved")
    reserve(project, moved, "impl", lease.instance, "f" * 16)
    fake.state["cards"][moved["id"]]["idList"] = cfg.lists["review"]
    assert activation.activate(project, lease, moved["id"], "f" * 16) is None
    assert record_of(project, moved["id"]).holder is None

    good = fake.add_card(cfg.lists["impl"], "Good")
    reserve(project, good, "impl", lease.instance, "1" * 16, claim_order=9, claim_assignment="1" * 16)
    done = activation.activate(project, lease, good["id"], "1" * 16)
    assert done is not None
    record = record_of(project, good["id"])
    assert record.held == "active" and record.session == lease.session and record.claim_order == 9
    assert record.branch == worktrees.branch_name(good["shortLink"]) and record.integration_branch == "kankan-agents"
    worktree = project.paths.worktree_root / lease.instance
    assert worktrees.current_branch(worktree) == record.branch
    state = instancestate.load_state(project.paths, lease.instance)
    assert state.task["id"] == done.task["id"] == activation.task_id("1" * 16)
    assert state.task["card"] == good["id"] and state.state == "working"
    # activated once: a second activation of the same assignment does nothing
    assert activation.activate(project, lease, good["id"], "1" * 16) is None


def test_record_scan_finds_an_assignment_without_a_hint(project, fake, leases):
    """Review focus 1: the dispatcher's assignment writes the record (and capacity counts it) before any hint; the
    launcher's scan of the records finds it, the activation keeps the ``claim_order``, and exactly one record holds
    the card."""
    card = fake.add_card(project.cfg.lists["impl"], "Scan me")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    record = record_of(project, card["id"])
    assert record.held == "assigned" and started == [record.holder] and record.claim_order is not None
    assert instancestate.load_state(project.paths, record.holder).assignment_hint is None  # a new instance: no hint
    lease = leases(record.holder)
    found = activation.assigned_to(project, lease.instance)
    assert [r.card for r in found] == [card["id"]]
    assert activation.activate(project, lease, card["id"], found[0].assignment) is not None
    after = record_of(project, card["id"])
    assert after.held == "active" and after.claim_order == record.claim_order
    assert activation.assigned_to(project, lease.instance) == []
    assert [r.card for r in activation.assigned_to(project, lease.instance, ("active",))] == [card["id"]]


def test_activation_rechecks_dependency_that_became_blocked_after_assignment(project, fake, leases):
    source = fake.add_card(project.cfg.lists["impl"], "Assigned while clear")
    target = fake.add_card(project.cfg.lists["done"], "Dependency")
    fake.add_attachment(source["id"], f"https://trello.com/c/{target['shortLink']}")
    dispatcher.cycle(project, start=lambda project, name: True)
    record = record_of(project, source["id"])
    assert record.held == "assigned"
    fake.user_move(target["id"], project.cfg.lists["review"])
    lease = leases(record.holder)
    assert activation.activate(project, lease, source["id"], record.assignment) is None
    assert record_of(project, source["id"]).holder is None


def test_members_added_at_first_analyst_activation(project, fake, leases):
    """WF§15 test 23: a card without members gets the board's admins and normal members at its first analyst
    activation, before the claim comment."""
    write_settings(project.paths.repo, {"add_card_members": True})
    colleague = {"id": "c" * 24, "username": "colleague", "fullName": "Colleague"}
    fake.add_board_member(project.cfg.board_id, colleague, "normal")
    card = fake.add_card(project.cfg.lists["analysis"], "Analyse me")
    lease = leases("analysis-claude-1")
    reserve(project, card, "analysis", lease.instance, "2" * 16)
    assert activation.activate(project, lease, card["id"], "2" * 16) is not None
    assert sorted(fake.state["cards"][card["id"]]["idMembers"]) == sorted([fake.owner["id"], colleague["id"]])
    record = record_of(project, card["id"])
    assert record.branch and record.label_snapshot == []
    posts = [path for method, path in fake.requests if method == "POST" and card["id"] in path]
    members = [i for i, path in enumerate(posts) if path.endswith("/idMembers")]
    comments = [i for i, path in enumerate(posts) if "/actions/comments" in path]
    assert members and comments and max(members) < min(comments)  # members before kankan's first comment


def test_with_the_setting_off_activation_adds_nobody_and_still_claims(project, fake, leases):
    card = fake.add_card(project.cfg.lists["analysis"], "Analyse me")
    lease = leases("analysis-claude-1")
    reserve(project, card, "analysis", lease.instance, "2" * 16)
    assert activation.activate(project, lease, card["id"], "2" * 16) is not None
    assert fake.state["cards"][card["id"]]["idMembers"] == []
    claims = fake.card_comments(card["id"])
    assert claims and not any("@" in text for text in claims)


def test_changing_the_setting_on_an_open_project_applies_at_the_next_assignment(project, fake, leases):
    """card-members F§4 test 10: off, on, then off again; setting cards of the `kankan` list never get members."""
    setting_card = fake.add_card(project.cfg.lists["kankan"], "Instructions")

    def assign(title, assignment, instance, card=None):
        card = card or fake.add_card(project.cfg.lists["analysis"], title)
        lease = leases(instance)
        reserve(project, card, "analysis", lease.instance, assignment)
        assert activation.activate(project, lease, card["id"], assignment) is not None
        return card

    def members(card):
        return fake.state["cards"][card["id"]]["idMembers"]

    first = assign("First", "2" * 16, "analysis-claude-1")
    assert members(first) == []
    write_settings(project.paths.repo, {"add_card_members": True})
    assert members(first) == []  # nobody at once: the card gets them when an instance next takes it
    assign("First", "3" * 16, "analysis-claude-2", first)
    boardsettings.ensure_alerts_members(project, project.board.settings_cards(project.cfg.lists["kankan"], LIVE))
    assert members(first) == [fake.owner["id"]]
    assert members(setting_card) == []
    write_settings(project.paths.repo, {"add_card_members": False})
    later = assign("Later", "4" * 16, "analysis-claude-3")
    assert members(later) == []
    assert members(first) == [fake.owner["id"]]


def test_implementer_label_added_at_activation(project, fake, leases):
    """WF§15 test 6 (ruling R4): the activation of an implementation task without ``implementer_type`` adds the
    type's label `impl: <type>` (created on demand) and records ``implementer_type``; an analysis activation adds only
    its ``analysis:`` label (phase-labels F§2)."""
    cfg = project.cfg
    analysed = fake.add_card(cfg.lists["analysis"], "Analysis")
    analyst = leases("analysis-claude-1")
    reserve(project, analysed, "analysis", analyst.instance, "3" * 16)
    assert activation.activate(project, analyst, analysed["id"], "3" * 16) is not None
    assert label_names(fake, analysed["id"]) == [f"analysis: {CLAUDE}"]

    card = fake.add_card(cfg.lists["impl"], "Implement")
    lease = leases("impl-claude-1")
    reserve(project, card, "impl", lease.instance, "4" * 16)
    assert activation.activate(project, lease, card["id"], "4" * 16) is not None
    names = [fake.state["labels"][l]["name"] for l in fake.state["cards"][card["id"]]["idLabels"]]
    assert names.count(IMPL_CLAUDE) == 1
    colour = boardsettings.adapters_for(project)["claude"].label_color
    assert colour and [fake.state["labels"][l]["color"] for l in fake.state["cards"][card["id"]]["idLabels"]
                       if fake.state["labels"][l]["name"] == IMPL_CLAUDE] == [colour]  # the harness's colour
    assert record_of(project, card["id"]).implementer_type == CLAUDE


# ------------------------------------------- the agent type label of each phase (phase-labels F§2, T§2)

CODEX = "codex-gpt61sol-high"
PHASE_LISTS = {"analysis": "analysis", "impl": "impl", "review": "review", "integration": "integration"}


def label_names(fake, card_id):
    return [fake.state["labels"][label]["name"] for label in fake.state["cards"][card_id]["idLabels"]]


def label_colours(fake, card_id):
    return {fake.state["labels"][label]["name"]: fake.state["labels"][label]["color"]
            for label in fake.state["cards"][card_id]["idLabels"]}


class Phases:
    """One card taken through the phases, each activation reserved as the dispatcher would write it."""

    def __init__(self, project, fake, leases, card=None):
        self.project, self.fake, self.leases = project, fake, leases
        self.card = card or fake.add_card(project.cfg.lists["analysis"], "Through the phases")
        self.count = 0
        self.held = {}

    def lease(self, phase, agent_type):
        name = f"{phase}-{agent_type.split('-')[0]}-1"
        if name not in self.held:
            self.held[name] = self.leases(name, agent_type)
        return self.held[name]

    def give(self, phase, agent_type=CLAUDE, **fields):
        self.count += 1
        assignment = f"{self.count:016x}"
        self.fake.state["cards"][self.card["id"]]["idList"] = self.project.cfg.lists[PHASE_LISTS[phase]]
        previous = record_of(self.project, self.card["id"])
        if previous is not None:
            for key in ("branch", "integration_branch", "label_snapshot", "implementer_type", "kind", "merge_request"):
                fields.setdefault(key, getattr(previous, key))
        lease = self.lease(phase, agent_type)
        reserve(self.project, self.card, phase, lease.instance, assignment, holder_type=agent_type, **fields)
        done = activation.activate(self.project, lease, self.card["id"], assignment)
        assert done is not None
        return lease, done


def test_every_phase_adds_its_label_in_its_harness_colour(project, fake, leases):
    """F§7 check 1: one label per phase, each with the type that worked in it and the colour of its harness; an
    ``integ:`` label leaves the card's integration branch alone (check 4)."""
    phases = Phases(project, fake, leases)
    phases.give("analysis")
    phases.give("impl", CODEX)
    phases.give("review", CLAUDE)
    phases.give("integration", CODEX)
    card_id = phases.card["id"]
    assert sorted(label_names(fake, card_id)) == sorted(
        [f"analysis: {CLAUDE}", f"impl: {CODEX}", f"review: {CLAUDE}", f"integ: {CODEX}"])
    adapters = boardsettings.adapters_for(project)
    colours = label_colours(fake, card_id)
    for name, colour in colours.items():
        assert colour == adapters[name.split(": ")[1].split("-")[0]].label_color and colour
    assert record_of(project, card_id).integration_branch == "kankan-agents"


def test_a_later_type_of_a_phase_replaces_its_label(project, fake, leases):
    """F§7 check 2: another type taking the same phase replaces its label, the other phases' stay; the same type again
    writes nothing."""
    phases = Phases(project, fake, leases)
    phases.give("analysis")
    phases.give("impl")
    phases.give("review", CLAUDE)
    phases.give("review", CODEX)
    card_id = phases.card["id"]
    expected = sorted([f"analysis: {CLAUDE}", f"impl: {CLAUDE}", f"review: {CODEX}"])
    assert sorted(label_names(fake, card_id)) == expected
    writes = [r for r in fake.requests if r[0] in ("POST", "DELETE") and "idLabels" in r[1]]
    phases.give("review", CODEX)
    assert sorted(label_names(fake, card_id)) == expected
    assert [r for r in fake.requests if r[0] in ("POST", "DELETE") and "idLabels" in r[1]] == writes


def test_labels_of_the_user_stay_beside_the_phase_label(project, fake, leases):
    """F§7 check 3: replacing a label removes only the phase's prefix plus an agent type."""
    phases = Phases(project, fake, leases)
    phases.give("analysis")
    card_id = phases.card["id"]
    for name in ("review: needs-more-work", f"review: {CODEX}", "review: nosuch-opus56-low"):
        fake.user_label(card_id, fake.add_label(project.cfg.board_id, name, "green")["id"])
    phases.give("impl")
    phases.give("review")
    names = label_names(fake, card_id)
    assert {"review: needs-more-work", "review: nosuch-opus56-low", f"review: {CLAUDE}"} <= set(names)
    assert f"review: {CODEX}" not in names


def test_an_existing_phase_label_is_adopted_not_duplicated(project, fake, leases):
    existing = fake.add_label(project.cfg.board_id, f"analysis: {CLAUDE}", "pink")
    phases = Phases(project, fake, leases)
    phases.give("analysis")
    assert existing["id"] in fake.state["cards"][phases.card["id"]]["idLabels"]
    names = [label["name"] for label in fake.state["labels"].values()]
    assert names.count(f"analysis: {CLAUDE}") == 1


def test_a_question_card_gets_no_agent_type_label(project, fake, leases):
    """F§7 check 5."""
    card = fake.add_card(project.cfg.lists["analysis"], "Why?")
    fake.user_label(card["id"], project.cfg.labels["question"])
    lease = leases("analysis-claude-1")
    reserve(project, card, "analysis", lease.instance, "7" * 16, kind="question")
    done = activation.activate(project, lease, card["id"], "7" * 16)
    assert done is not None and "label" not in done.task["after_lock"]
    assert label_names(fake, card["id"]) == ["question"]


def test_a_merge_request_gets_the_labels_of_its_phases_after_implementation(project, fake, leases):
    """F§2: a merge request card gets ``review:`` and ``integ:`` labels like a task card, and no ``impl:`` one."""
    card = fake.add_card(project.cfg.lists["review"], "Merge it")
    branch = worktrees.branch_name(card["shortLink"])
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    phases = Phases(project, fake, leases, card)
    fields = {"kind": "merge_request", "branch": branch, "integration_branch": "kankan-agents", "label_snapshot": []}
    phases.give("review", **fields)
    phases.give("integration")
    assert sorted(label_names(fake, card["id"])) == sorted([f"review: {CLAUDE}", f"integ: {CLAUDE}"])


def test_a_removed_label_is_not_restored_by_a_later_phase_or_a_finish(project, fake, leases):
    """F§7 check 6: nothing brings the ``analysis:`` label back once the user removed it."""
    phases = Phases(project, fake, leases)
    lease, done = phases.give("analysis")
    card_id = phases.card["id"]
    fake.state["cards"][card_id]["idLabels"].clear()
    record = record_of(project, card_id)
    assert activation.finish(project, lease, record, instancestate.load_state(project.paths, lease.instance).task) == []
    phases.give("impl")
    phases.give("review")
    phases.give("integration")
    assert not any(name.startswith("analysis: ") for name in label_names(fake, card_id))


@pytest.mark.parametrize("method, path", [("POST", r"/1/labels$"), ("POST", r"/idLabels$"),
                                          ("DELETE", r"/idLabels/")])
def test_a_refused_label_write_is_retried_by_finish(project, fake, leases, method, path):
    """F§7 check 8: the agent works, the step stays in ``after_lock`` and a later ``finish`` completes it; a refused
    removal leaves both labels, never none."""
    phases = Phases(project, fake, leases)
    phases.give("analysis")
    phases.give("impl")
    phases.give("review", CLAUDE)
    card_id = phases.card["id"]
    old = f"review: {CLAUDE}"
    fake.inject(method, path, "403")  # a 400 to a removal means the label is already off the card
    lease, done = phases.give("review", CODEX)
    assert done.pending == ["label"]
    assert old in label_names(fake, card_id)
    assert (f"review: {CODEX}" in label_names(fake, card_id)) is (method == "DELETE")
    task = instancestate.load_state(project.paths, lease.instance).task
    assert task["after_lock"] == ["label"]
    assert activation.finish(project, lease, record_of(project, card_id), task) == []
    names = label_names(fake, card_id)
    assert f"review: {CODEX}" in names and old not in names
    assert instancestate.load_state(project.paths, lease.instance).task["after_lock"] == []


def test_phase_label_of_a_card_that_is_gone_does_nothing(project, fake):
    card = fake.add_card(project.cfg.lists["analysis"], "Deleted")
    fake.user_delete(card["id"])
    activation.phase_label(project, card["id"], "analysis", CLAUDE)
    assert not any(label["name"].startswith("analysis: ") for label in fake.state["labels"].values())


def test_existing_implementer_label_is_adopted_not_duplicated(project, fake, leases):
    """Workflow T§8.1: an `impl: <type>` label already on the board is found by exact name and added to the card; no
    second label is created, and no bare type label is ever created."""
    existing = fake.add_label(project.cfg.board_id, IMPL_CLAUDE, "green")
    card = fake.add_card(project.cfg.lists["impl"], "Implement")
    lease = leases("impl-claude-1")
    reserve(project, card, "impl", lease.instance, "5" * 16)
    assert activation.activate(project, lease, card["id"], "5" * 16) is not None
    assert existing["id"] in fake.state["cards"][card["id"]]["idLabels"]
    names = [label["name"] for label in fake.state["labels"].values()]
    assert names.count(IMPL_CLAUDE) == 1 and CLAUDE not in names


def test_labelled_task_creates_its_integration_branch_and_card_branch_from_it(project, fake, leases):
    """Workflow F§9.8.2–§9.8.3, F§15 test 26: the first activation of a task card labelled `integration:26-cms` when no
    such branch exists creates `26-cms` from the default integration branch, records that kankan owns it, and creates
    the card branch from it; the default integration branch does not move."""
    from kankan import ibranches
    repo = project.paths.repo
    default_tip = gitutil.rev(repo, "refs/heads/kankan-agents")
    assert gitutil.rev(repo, "refs/heads/26-cms") is None
    card = fake.add_card(project.cfg.lists["analysis"], "Part of the rework")
    fake.user_label(card["id"], fake.add_label(project.cfg.board_id, "integration:26-cms", "purple")["id"])
    lease = leases("analysis-claude-1")
    reserve(project, card, "analysis", lease.instance, "6" * 16)
    assert activation.activate(project, lease, card["id"], "6" * 16) is not None
    assert gitutil.rev(repo, "refs/heads/26-cms") == default_tip and "26-cms" in ibranches.owned(project.refs)
    record = record_of(project, card["id"])
    assert record.integration_branch == "26-cms" and record.label_snapshot == ["integration:26-cms"]
    assert gitutil.rev(repo, f"refs/heads/{record.branch}") == default_tip
    assert gitutil.rev(repo, "refs/heads/kankan-agents") == default_tip


def test_claim_comment_names_type_display_and_skill_note(project, fake, leases):
    """Workflow T§20.2: the claim comment names the instance, the phase's verb, the branch, the harness, the model's
    display name and the effort, then the skills note when the phase's skills are overridden or extended."""
    extension = project.main_checkout / tune.TUNE_DIR / "skills-extend" / "kankan-workflow" / "SKILL.md"
    extension.parent.mkdir(parents=True, exist_ok=True)
    extension.write_text("Also do this.\n")
    card = fake.add_card(project.cfg.lists["impl"], "Claim")
    lease = leases("impl-claude-1")
    reserve(project, card, "impl", lease.instance, "5" * 16)
    done = activation.activate(project, lease, card["id"], "5" * 16)
    agent_type = parse_type(CLAUDE, boardsettings.adapters_for(project))
    branch = record_of(project, card["id"]).branch
    expected = (f"kankan: impl-claude-1 started implementing this card on branch `{branch}`, with claude "
                f"`{agent_type.display}`/`medium` (skills: kankan-workflow extended)")
    assert done.claim == expected
    claims = [text for text in fake.card_comments(card["id"]) if "started implementing" in text]
    assert len(claims) == 1 and claims[0].startswith(expected)


def test_review_activation_records_review_head_and_frees_a_dead_holders_worktree(project, fake, leases):
    """The review activation records ``review_head``; the card branch left checked out in another clean worktree
    (a released dead holder's) is detached first (task 9 carry)."""
    card = fake.add_card(project.cfg.lists["review"], "Review me")
    branch = worktrees.branch_name(card["shortLink"])
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    old = project.paths.worktree_root / "impl-claude-9"
    old.parent.mkdir(parents=True, exist_ok=True)
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(old), branch])
    lease = leases("review-claude-1")
    reserve(project, card, "review", lease.instance, "6" * 16, branch=branch, integration_branch="kankan-agents")
    done = activation.activate(project, lease, card["id"], "6" * 16)
    assert done is not None
    assert worktrees.current_branch(old) is None
    assert done.task["review_head"] == gitutil.rev(project.paths.repo, f"refs/heads/{branch}")
    assert instancestate.load_state(project.paths, lease.instance).task["review_head"] == done.task["review_head"]
    assert "started reviewing" in "".join(fake.card_comments(card["id"]))


@pytest.mark.parametrize("phase, kind, stored, expected", [
    ("review", "task", 0, 4),
    ("review", "merge_request", 0, 4),
    ("review", "task", 6, 6),
    ("impl", "task", 2, 2),
])
def test_activation_seeds_review_sequence_from_kankan_uploads(project, fake, leases, phase, kind, stored, expected):
    card = fake.add_card(project.cfg.lists[phase], "Earlier reviews")
    card_id = card["id"]
    for n in range(1, 5):
        fake.upload(card_id, f"review_{n}.md", b"Report", member_id=fake.me["id"])
    fake.upload(card_id, "review_9.md", b"Human report", member_id=fake.owner["id"])
    fake.add_attachment(card_id, "https://example.com", "review_8.md", member_id=fake.me["id"])
    lease = leases(f"{phase}-claude-1")
    reserve(project, card, phase, lease.instance, "a" * 16, kind=kind, review_seq=stored)

    assert activation.activate(project, lease, card_id, "a" * 16) is not None
    assert record_of(project, card_id).review_seq == expected


def test_release_active_detaches_a_clean_worktree_and_keeps_claim_order(project, fake, leases):
    """The lease-verified release after activation: holder fields cleared, ``claim_order`` and the list kept, the
    worktree detached; refused with uncommitted changes."""
    card = fake.add_card(project.cfg.lists["impl"], "Release me")
    lease = leases("impl-claude-1")
    reserve(project, card, "impl", lease.instance, "7" * 16, claim_order=4, claim_assignment="7" * 16)
    assert activation.activate(project, lease, card["id"], "7" * 16) is not None
    worktree = project.paths.worktree_root / lease.instance
    (worktree / "dirty.txt").write_text("x")
    assert activation.release_active(project, lease, card["id"], "test") is False
    (worktree / "dirty.txt").unlink()
    assert activation.release_active(project, lease, card["id"], "test") is True
    record = record_of(project, card["id"])
    assert record.holder is None and record.claim_order == 4 and record.stage == "impl"
    assert worktrees.current_branch(worktree) is None
    assert fake.state["cards"][card["id"]]["idList"] == project.cfg.lists["impl"]


def test_unexpected_preparation_error_releases_the_assignment(project, fake, monkeypatch):
    """Task 13's ruling, carried to Task 16: a ``KankanError`` the preparation did not expect is logged and the
    assignment is given back (``release_unsent``), so the card is not retried by the same launcher forever."""
    from kankan.errors import KankanError, Status
    from tests.launcher_fakes import make_launcher, release
    launcher = make_launcher(project, "impl-claude-1")
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Card")
        reserve(project, card, "impl", "impl-claude-1", "a" * 16)

        def broken(*args, **kwargs):
            raise KankanError(Status.INTERNAL_ERROR, "unexpected")
        monkeypatch.setattr(activation, "prepare", broken)
        assert launcher.try_activate(card["id"], "a" * 16) is False
        record = record_of(project, card["id"])
        assert record.holder is None and record.held is None and record.assignment is None
    finally:
        release(project, launcher)


# ---------------------------------------------------------------------- the model UID of a task (devin-harness T§5)

DEVIN = "devin-swe21-medium"


@pytest.fixture
def devin_project(project, agent_path):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    project.cfg.agents = {"phases": {"impl": [{"type": DEVIN, "max": 1}]}}
    save_config(project.paths, project.cfg)
    return project


def activate_with(project, fake, lease, holder_type):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=lease.instance,
                    holder_type=holder_type, assignment="3" * 16, held="assigned")
    oid = project.refs.write_blob(record.to_dict())
    project.refs.create(card_ref(card["id"]), oid)
    done = activation.activate(project, lease, card["id"], "3" * 16)
    assert done is not None
    return done


def test_the_activation_stores_the_model_uid_of_the_type(devin_project, fake, leases):
    lease = leases("impl-devin-1", DEVIN)
    done = activate_with(devin_project, fake, lease, DEVIN)
    assert done.task["model"] == "swe-2-1-medium"
    assert instancestate.load_state(devin_project.paths, lease.instance).task["model"] == "swe-2-1-medium"


def test_the_activation_stores_a_claude_model_too(project, fake, leases):
    done = activate_with(project, fake, leases("impl-claude-1"), CLAUDE)
    assert done.task["model"] == "claude-opus-5-5"


def launcher_holding(project, lease):
    from kankan.launcher import Launcher
    from tests.launcher_fakes import FakeTmux
    launcher = Launcher(project, FakeTmux(), lease.instance)
    launcher.lease = lease
    return launcher


def model_of(command):
    return command[command.index("--model") + 1]


def test_the_agent_restarts_with_the_model_it_started_with(devin_project, fake, leases):
    from dataclasses import replace
    lease = leases("impl-devin-1", DEVIN)
    activate_with(devin_project, fake, lease, DEVIN)
    assert model_of(launcher_holding(devin_project, lease).agent_command()) == "swe-2-1-medium"
    # the Devin list renamed the type: its old name no longer parses, the started UID still serves
    renamed = replace(lease, type="devin-oldname-medium")
    assert model_of(launcher_holding(devin_project, renamed).agent_command()) == "swe-2-1-medium"
    # the name now points at another model: the task goes on with the one it started with
    remapped = replace(lease, type="devin-swe21-high")
    command = launcher_holding(devin_project, remapped).agent_command()
    assert model_of(command) == "swe-2-1-medium"


def test_without_a_stored_model_the_type_is_parsed_as_before(devin_project, fake, leases):
    from dataclasses import replace
    from kankan.errors import KankanError
    lease = leases("impl-devin-1", DEVIN)
    activate_with(devin_project, fake, lease, DEVIN)

    def forget(state):
        state.task.pop("model")
    instancestate.update_state(devin_project.paths, lease.instance, forget)
    assert model_of(launcher_holding(devin_project, replace(lease, type="devin-swe21-high")).agent_command()) \
        == "swe-2-1-high"
    with pytest.raises(KankanError):
        launcher_holding(devin_project, replace(lease, type="devin-oldname-medium")).agent_command()


# ------------------------------------------- a name remapped between the reservation and the activation (devin T§5)

def remap_swe21_to_high(project):
    """The Devin list points ``devin-swe21-medium`` at ``swe-2-1-high`` (and renames the old model away, so that no
    type is shared): the reservation was made while the name meant ``swe-2-1-medium``."""
    from tests.test_phase_settings import write_user_adapters
    from pathlib import Path
    write_user_adapters(Path.home(), {"devin": {"names": {
        "swe-2-1-medium": {"name": "oldname"},
        "swe-2-1-high": {"name": "swe21", "effort": "medium"}}}})
    assert parse_type(DEVIN, boardsettings.adapters_for(project)).model == "swe-2-1-high"


def test_a_name_remapped_to_an_unchecked_model_gives_the_card_back(devin_project, fake, leases, monkeypatch):
    from kankan import auditlog
    lease = leases("impl-devin-1", DEVIN)
    remap_swe21_to_high(devin_project)
    monkeypatch.setattr(boardsettings, "check_status",
                        lambda project, agent_type: "ok" if agent_type.model == "swe-2-1-medium" else "needed")
    card = fake.add_card(devin_project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=lease.instance,
                    holder_type=DEVIN, assignment="3" * 16, held="assigned")
    devin_project.refs.create(card_ref(card["id"]), devin_project.refs.write_blob(record.to_dict()))
    assert activation.activate(devin_project, lease, card["id"], "3" * 16) is None
    released = [e for e in auditlog.read(devin_project.paths) if e["event"] == "activation_released"]
    assert released and released[-1]["reason"] == dispatcher.NOT_VERIFIED and released[-1]["card"] == card["id"]
    current = record_of(devin_project, card["id"])
    assert current is None or current.held != "active"
    assert instancestate.load_state(devin_project.paths, lease.instance).task is None


def test_a_name_remapped_to_a_checked_model_records_the_new_uid(devin_project, fake, leases):
    lease = leases("impl-devin-1", DEVIN)
    remap_swe21_to_high(devin_project)
    done = activate_with(devin_project, fake, lease, DEVIN)
    assert done.task["model"] == "swe-2-1-high"
    assert instancestate.load_state(devin_project.paths, lease.instance).task["model"] == "swe-2-1-high"


def test_another_harness_is_not_checked_again_at_activation(project, fake, leases, monkeypatch):
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "needed")
    done = activate_with(project, fake, leases("impl-claude-1"), CLAUDE)
    assert done.task["model"] == "claude-opus-5-5"


def test_a_devin_type_that_no_longer_resolves_gives_the_card_back(devin_project, fake, leases):
    from kankan import auditlog
    lease = leases("impl-devin-1", DEVIN)
    card = fake.add_card(devin_project.cfg.lists["impl"], "Task")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=lease.instance,
                    holder_type="devin-gone-medium", assignment="3" * 16, held="assigned")
    devin_project.refs.create(card_ref(card["id"]), devin_project.refs.write_blob(record.to_dict()))
    assert activation.activate(devin_project, lease, card["id"], "3" * 16) is None
    released = [e for e in auditlog.read(devin_project.paths) if e["event"] == "activation_released"]
    assert released and released[-1]["reason"] == dispatcher.NOT_VERIFIED


def plan_branch(project, short, files):
    repo = project.paths.repo
    branch = f"26kankan-{short}"
    blob = gitutil.out(repo, ["hash-object", "-w", "--stdin"],
                       input="## Affected files\n" + "".join(f"- {name}\n" for name in files))
    tree = gitutil.out(repo, ["mktree"], input=f"100644 blob {blob}\tplan.md\n")
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", "kankan-agents", "-m", "plan"])
    gitutil.out(repo, ["branch", branch, commit])
    return branch


def held_overlap_assignment(project, fake, leases):
    a = fake.add_card(project.cfg.lists["impl"], "Earlier")
    b = fake.add_card(project.cfg.lists["impl"], "Later")
    branches = [plan_branch(project, card["shortLink"], ["kankan/launcher.py"]) for card in (a, b)]
    record = Record(card=a["id"], short=a["shortLink"], stage="impl", claim_order=1,
                    branch=branches[0], plan={"path": "plan.md"}, integration_branch="kankan-agents")
    project.refs.create(card_ref(a["id"]), project.refs.write_blob(record.to_dict()))
    fake.user_label(a["id"], project.cfg.labels["hold"])
    lease = leases("impl-claude-1")
    reserve(project, b, "impl", lease.instance, "a" * 16, claim_order=2, claim_assignment="a" * 16,
            branch=branches[1], plan={"path": "plan.md"}, integration_branch="kankan-agents")
    return a, b, lease


def test_hold_removed_before_activation_gives_the_card_back(project, fake, leases):
    """Hold-overlap F§3: a guard of the unchanged recheck at activation, which passes without the rule on `HOLD` too."""
    from kankan import auditlog
    a, b, lease = held_overlap_assignment(project, fake, leases)
    fake.user_label(a["id"], project.cfg.labels["hold"], add=False)
    assert activation.activate(project, lease, b["id"], "a" * 16) is None
    released = [e for e in auditlog.read(project.paths) if e["event"] == "activation_released"]
    assert released[-1]["reason"] == f"overlaps {a['shortLink']}"
    record = record_of(project, b["id"])
    assert record.holder is None and record.claim_order is None


def test_hold_removed_during_work_interrupts_nothing_and_orders_the_next_dispatch(project, fake, leases):
    from kankan.boardreader import LIVE
    a, b, lease = held_overlap_assignment(project, fake, leases)
    assert activation.activate(project, lease, b["id"], "a" * 16) is not None
    before = record_of(project, b["id"])
    assert before.held == "active" and before.session == lease.session
    fake.user_label(a["id"], project.cfg.labels["hold"], add=False)
    report = dispatcher.cycle(project, start=lambda project, name: True)
    assert report.reasons[a["id"]] == f"type {CLAUDE} busy"  # capacity only: A does not wait for the later claim
    after = record_of(project, b["id"])
    assert after.held == "active" and after.holder == before.holder and after.session == before.session
    assert activation.release_active(project, lease, b["id"], "test")
    assert record_of(project, b["id"]).claim_order == 2
    ctx = dispatcher.context(project, project.board.snapshot(LIVE))
    assert ctx.overlaps[b["id"]].short_link == a["shortLink"]


def test_activation_releases_reservation_when_skip_affected_files_check_unticked(project, fake, leases, monkeypatch):
    from kankan import auditlog
    a, b, lease = held_overlap_assignment(project, fake, leases)
    fake.user_label(a["id"], project.cfg.labels["hold"], add=False)
    tick_only_use(project, b["id"], "skip affected files check")
    item = next(item["id"] for checklist in fake.state["checklists"].values()
                if checklist["idCard"] == b["id"] for item in checklist["checkItems"]
                if item["name"] == "skip affected files check")
    from kankan.boardreader import LIVE
    real_card = project.board.card
    reads = []

    def card(card_id, fresh):
        if card_id == b["id"] and fresh is LIVE:
            reads.append(card_id)
            if len(reads) == 2:
                fake.user_tick_check_item(b["id"], item, False)
        return real_card(card_id, fresh)

    monkeypatch.setattr(project.board, "card", card)
    assert activation.activate(project, lease, b["id"], "a" * 16) is None
    assert len(reads) >= 2
    released = [e for e in auditlog.read(project.paths) if e["event"] == "activation_released"]
    assert released[-1]["reason"] == f"overlaps {a['shortLink']}"
    record = record_of(project, b["id"])
    assert record.holder is None and record.claim_order is None


def test_a_card_given_back_for_an_exclusion_goes_to_the_other_type(project, fake, leases):
    """excluded-agents F§8 test 11: assigned, not begun, excluded: the next dispatcher cycle picks the other type."""
    codex = "codex-gpt61sol-high"
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}, {"type": codex, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    lease = leases("impl-codex-1", codex)
    raw = fake.add_card(project.cfg.lists["impl"], "Not codex")
    reserve(project, raw, "impl", lease.instance, "3" * 16, holder_type=codex)
    tick_only_use(project, raw["id"], "do not use codex for implementation")
    assert activation.activate(project, lease, raw["id"], "3" * 16) is None
    assert record_of(project, raw["id"]).holder is None
    dispatcher.cycle(project, start=lambda *args: True)
    record = record_of(project, raw["id"])
    assert (record.holder_type, record.held) == (CLAUDE, "assigned")


# ---------------------------------------------------------------------- force start (force-start T§5)

def force_items(fake, card_id):
    return [item["state"] for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS for item in c["checkItems"]
            if item["name"] == checklists.FORCE_START]


def forced_card(project, fake, ticked):
    card = fake.add_card(project.cfg.lists["impl"], "Forced")
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.USER_COMMANDS,
                            [(checklists.FORCE_START, ticked)])
    return card


@pytest.mark.parametrize("ticked", [False, True])
def test_the_activation_deletes_force_start(project, fake, leases, ticked):
    lease = leases("impl-claude-1")
    card = forced_card(project, fake, ticked)
    reserve(project, card, "impl", lease.instance, "a" * 16)
    done = activation.activate(project, lease, card["id"], "a" * 16)
    assert done is not None and done.pending == []
    assert force_items(fake, card["id"]) == []


def test_a_failed_force_start_deletion_is_completed_by_finish(project, fake, leases):
    lease = leases("impl-claude-1")
    card = forced_card(project, fake, True)
    reserve(project, card, "impl", lease.instance, "a" * 16)
    fake.inject("DELETE", r"/checkItems/", "403")
    done = activation.activate(project, lease, card["id"], "a" * 16)
    assert done is not None and done.pending == ["force_start"]
    assert force_items(fake, card["id"]) == ["complete"]
    task = instancestate.load_state(project.paths, lease.instance).task
    assert activation.finish(project, lease, record_of(project, card["id"]), task) == []
    assert force_items(fake, card["id"]) == []


def test_a_card_without_the_item_has_the_same_steps(project, fake, leases):
    lease = leases("impl-claude-1")
    card = fake.add_card(project.cfg.lists["impl"], "Plain")
    reserve(project, card, "impl", lease.instance, "a" * 16)
    fake.inject("POST", r"/actions/comments", "403")
    done = activation.activate(project, lease, card["id"], "a" * 16)
    assert done is not None and "force_start" not in done.task["after_lock"]


def test_a_refused_activation_keeps_the_tick(project, fake, leases):
    lease = leases("impl-claude-1")
    card = forced_card(project, fake, True)
    reserve(project, card, "impl", lease.instance, "a" * 16)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    assert activation.activate(project, lease, card["id"], "a" * 16) is None
    assert force_items(fake, card["id"]) == ["complete"]


# ---------------------------------------------------------------------- the token count (card-cost T§3.3, §3.4)

def holdings(project, card_id):
    ledger = costs.load(project.paths, card_id)
    return ledger["holdings"]


def test_beginning_a_task_opens_a_holding_of_its_card(project, fake, tmp_path, monkeypatch):
    from tests.launcher_fakes import make_launcher, release
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    launcher = make_launcher(project, "impl-claude-1")
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Card")
        reserve(project, card, "impl", "impl-claude-1", "a" * 16)
        assert launcher.try_activate(card["id"], "a" * 16) is True
        holding, = holdings(project, card["id"])
        assert (holding["state"], holding["instance"], holding["assignment"], holding["row"], holding["type"]) == (
            "open", "impl-claude-1", "a" * 16, "impl", CLAUDE)
        assert holding["worktree"] == str(project.paths.worktree_root / "impl-claude-1")
        assert holding["stores"] == [str((tmp_path / "claude").resolve())]
        assert costs.load(project.paths, card["id"])["earlier_work"] is None  # its own activation is no earlier work
        assert costs.pending(project.paths) == [card["id"]]
    finally:
        release(project, launcher)


def test_giving_an_unsent_task_back_ends_its_holding_as_not_worked(project, fake):
    from tests.launcher_fakes import make_launcher, release
    launcher = make_launcher(project, "impl-claude-1")
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Card")
        reserve(project, card, "impl", "impl-claude-1", "a" * 16)
        assert launcher.try_activate(card["id"], "a" * 16) is True
        assert launcher.give_back("stop") is True
        holding, = holdings(project, card["id"])
        assert (holding["state"], holding["worked"]) == ("ended", False)
        assert holding["until"] - holding["ended_at"] == costs.TAIL_SECONDS
    finally:
        release(project, launcher)


def test_the_next_task_cuts_the_tail_of_the_one_before(project, fake):
    from tests.launcher_fakes import make_launcher, release
    launcher = make_launcher(project, "impl-claude-1")
    try:
        first = fake.add_card(project.cfg.lists["impl"], "First")
        second = fake.add_card(project.cfg.lists["impl"], "Second")
        reserve(project, first, "impl", "impl-claude-1", "a" * 16)
        assert launcher.try_activate(first["id"], "a" * 16) is True
        launcher.end_task(clear_prefix=False)
        ended, = holdings(project, first["id"])
        assert ended["until"] > ended["ended_at"]
        reserve(project, second, "impl", "impl-claude-1", "b" * 16)
        assert launcher.try_activate(second["id"], "b" * 16) is True
        cut, = holdings(project, first["id"])
        assert cut["until"] <= holdings(project, second["id"])[0]["started_at"]
    finally:
        release(project, launcher)


def test_an_agy_agent_holding_a_moved_type_restarts_with_its_model(project, fake, leases, agent_path):
    """agy-quota-groups F§8 test 9: `agy` no longer offers the Claude type, and its agent still ends the card."""
    from dataclasses import replace
    from kankan import boardsettings
    from kankan.errors import KankanError
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_agy
    enable_agy(agent_path)
    lease = leases("impl-agy-1", "agy-geminihelium-high")
    activate_with(project, fake, lease, "agy-geminihelium-high")

    def before_the_split(state):
        state.task["model"] = "claude-opus-5-5-high"
    instancestate.update_state(project.paths, lease.instance, before_the_split)
    old = replace(lease, type="agy-opus55-high")
    with pytest.raises(KankanError):
        parse_type(old.type, boardsettings.adapters_for(project))
    assert model_of(launcher_holding(project, old).agent_command()) == "claude-opus-5-5-high"
