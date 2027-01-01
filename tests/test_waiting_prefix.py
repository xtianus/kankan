"""Waiting card title prefix `🚦 ` in full dispatcher cycles (waiting-prefix T§3–T§5, F§6 scenarios 1–20)."""
from __future__ import annotations

import pytest

from kankan import (activation, auditlog, boardsettings, checklists, controlcards, diag, dispatcher, dispatcherstate,
                    fastpoll, fastpoll_titles, gitutil, instances, instancestate, launcher, login,
                    normalization_reset, prefix, usage, waitingprefix, worktrees)
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.config import project_lock, save_config
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, instance_ref
from kankan.usage import UsageView
from tests.helpers import bind_project, comments_with
from tests.test_dispatcher_cycle import reading, tick_command, tick_reserve

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
WAITING = prefix.WAITING  # "\U0001F6A6 "
WORKING = prefix.PREFIXES["working"]  # "\U0001F477 "
NORMALIZED = prefix.PREFIXES["normalized"]  # "\u2705 "
FIRE = prefix.FAST_POLL  # "\U0001F525 "
PHASES = ("analysis", "impl", "review", "integration")


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    configure(project, [CLAUDE])
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def leases(project):
    held = {}

    def occupy(name, agent_type=CLAUDE):
        if name not in held:
            if project.refs.read(instance_ref(name)) is None:
                instances.create(project, name, agent_type)
            held[name] = instances.occupy(project, name)
        return held[name]
    yield occupy
    for lease in held.values():
        instances.release(project, lease)


def configure(project, types, maximum=1):
    project.cfg.agents = {"phases": {phase: [{"type": t, "max": maximum} for t in types] for phase in PHASES}}
    save_config(project.paths, project.cfg)


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def run(project):
    return dispatcher.cycle(project, start=Starts())


def add(project, fake, list_key="impl", title="Card", **kwargs):
    return fake.add_card(project.cfg.lists[list_key], title, **kwargs)["id"]


def name_of(fake, card_id):
    return fake.state["cards"][card_id]["name"]


def list_of(fake, card_id):
    return fake.state["cards"][card_id]["idList"]


def rename_writes(fake, card_id=None):
    return [r for r in fake.requests if r[0] == "PUT" and r[1].startswith("/1/cards/")
            and (card_id is None or r[1] == f"/1/cards/{card_id}")]


def write_record(project, record):
    current = project.refs.read(card_ref(record.card))
    oid = project.refs.write_blob(record.to_dict())
    if current is None:
        project.refs.create(card_ref(record.card), oid)
    else:
        assert project.refs.update(card_ref(record.card), oid, current.oid)


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def branch_record(project, fake, card_id, stage, **fields):
    short = fake.state["cards"][card_id]["shortLink"]
    branch = worktrees.branch_name(short)
    if gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None:
        gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    fields.setdefault("integration_branch", "kankan-agents")
    write_record(project, Record(card=card_id, short=short, stage=stage, branch=branch, **fields))


def plan_branch(project, fake, card_id, files, stage="impl", **fields):
    short = fake.state["cards"][card_id]["shortLink"]
    branch = worktrees.branch_name(short)
    repo = project.paths.repo
    worktree = repo.parent / f"wp-plan-{short}"
    gitutil.out(repo, ["worktree", "add", "-q", "-b", branch, str(worktree), "kankan-agents"])
    (worktree / "aiplans").mkdir(exist_ok=True)
    (worktree / "aiplans" / f"{short}_plan.md").write_text(
        "## Affected files\n" + "".join(f"- {name}\n" for name in files))
    gitutil.out(worktree, ["add", "aiplans"])
    gitutil.out(worktree, ["commit", "-q", "-m", "plan"])
    gitutil.out(repo, ["worktree", "remove", str(worktree)])
    write_record(project, Record(card=card_id, short=short, stage=stage, branch=branch,
                                 integration_branch="kankan-agents",
                                 plan={"path": f"aiplans/{short}_plan.md"}, **fields))


def begin(project, leases, card_id):
    record = record_of(project, card_id)
    assert record is not None and record.held == "assigned", record
    lease = leases(record.holder, record.holder_type)
    assert activation.activate(project, lease, card_id, record.assignment) is not None
    runner = launcher.Launcher(project, None, record.holder)
    runner.lease = lease
    runner.task = {"card": card_id}
    runner.state = "working"
    runner.refresh_prefix()
    return record.holder


def set_state(project, name, state):
    def put(value):
        value.state = value.launcher_state = state
    instancestate.update_state(project.paths, name, put)


def finish(project, fake, card_id, to="done"):
    record = record_of(project, card_id)
    name = record.holder
    write_record(project, record.evolve(holder=None, holder_type=None, held=None, assignment=None, session=None,
                                        stage=to if to in PHASES else record.stage))

    def idle(value):
        value.state = value.launcher_state = "idle"
        value.task = None
    instancestate.update_state(project.paths, name, idle)
    fake.user_move(card_id, project.cfg.lists[to])


def busy_card(project, fake, leases, phase="impl", title="Busy", **record):
    card_id = add(project, fake, phase, title)
    if record or phase in ("review", "integration"):
        branch_record(project, fake, card_id, phase, **record)
    run(project)
    begin(project, leases, card_id)
    return card_id


def add_item(project, card_id, checklist, name, ticked=False):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklist, [(name, ticked)])


def tick_item(fake, card_id, checklist, name, ticked=True):
    [item] = [item for c in fake.state["checklists"].values()
              if c["idCard"] == card_id and c["name"] == checklist
              for item in c["checkItems"] if item["name"] == name]
    fake.user_tick_check_item(card_id, item["id"], ticked)


def events(project, name):
    return [event for event in auditlog.read(project.paths) if event["event"] == name]


def has_force_start(fake, card_id):
    return any(item["name"] == checklists.FORCE_START
               for c in fake.state["checklists"].values()
               if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS
               for item in c["checkItems"])


# ---------------------------------------------------------------------- F§6 acceptance scenarios 1–20

@pytest.mark.parametrize("phase", ["analysis", "impl", "review"])
@pytest.mark.parametrize("blocker_state", ["working", "waitinguser", "waitingtests"])
def test_slot_wait_gets_waiting_prefix_and_replaced_on_start(project, fake, leases, phase, blocker_state):
    """F§6 test 1: missing slot (busy, waitinguser at max, waitingtests holding the slot) in Analysis, Implementation
    and Review gets `🚦 `, replaced by `👷 ` once started."""
    first = busy_card(project, fake, leases, phase, "First")
    if blocker_state != "working":
        set_state(project, record_of(project, first).holder, blocker_state)
    second = add(project, fake, phase, "Second")
    if phase == "review":
        branch_record(project, fake, second, "review")
    report = run(project)
    assert report.errors == {}
    assert name_of(fake, second) == WAITING + "Second"
    finish(project, fake, first)
    run(project)
    begin(project, leases, second)
    assert name_of(fake, second) == WORKING + "Second"


def test_integration_slot_wait_gets_prefix_without_force_start(project, fake, leases):
    """F§6 test 2: busy integrator gives waiting card `🚦 ` without `Force start`, replaced by `👷 ` when started."""
    first = busy_card(project, fake, leases, "integration", "First")
    second = add(project, fake, "integration", "Second")
    branch_record(project, fake, second, "integration")
    report = run(project)
    assert report.errors == {}
    assert name_of(fake, second) == WAITING + "Second"
    assert not has_force_start(fake, second)
    finish(project, fake, first)
    run(project)
    begin(project, leases, second)
    assert name_of(fake, second) == WORKING + "Second"


@pytest.mark.parametrize("phase", ["impl", "integration"])
def test_usage_reserve_wait_gets_prefix_until_force_start(project, fake, leases, phase):
    """F§6 test 3: idle reserved harness gives waiting card `🚦 `; ticking `Force start` starts it and replaces `🚦 `
    with `👷 `."""
    reading(project, "claude", short=85)
    tick_reserve(project, fake, "claude")
    card_id = add(project, fake, phase, "Reserved")
    if phase == "integration":
        branch_record(project, fake, card_id, "integration")
    report = run(project)
    assert report.errors == {}
    assert name_of(fake, card_id) == WAITING + "Reserved"
    tick_item(fake, card_id, checklists.USER_COMMANDS, checklists.FORCE_START, True)
    run(project)
    begin(project, leases, card_id)
    assert name_of(fake, card_id).removeprefix(FIRE) == WORKING + "Reserved"


def test_forced_card_still_waiting_for_slot_dependency_overlap_or_used_up(project, fake, leases):
    """F§6 test 4: forced card still waiting for Integration slot, dependency or overlap gets/keeps `🚦 `; forced card
    whose fresh allowance reading is used up loses `🚦 `."""
    busy_card(project, fake, leases, "integration", "Int1")
    forced_int = add(project, fake, "integration", "ForcedInt")
    branch_record(project, fake, forced_int, "integration")
    add_item(project, forced_int, checklists.USER_COMMANDS, checklists.FORCE_START, True)

    busy_card(project, fake, leases, "impl", "Impl1")
    started = add(project, fake, "review", "Started")
    plan_branch(project, fake, started, ["src/shared.py"], stage="review", claim_order=1)

    blocker = fake.add_card(project.cfg.lists["review"], "Blocker")
    forced_dep = add(project, fake, "impl", "ForcedDep")
    fake.add_attachment(forced_dep, blocker["url"])
    add_item(project, forced_dep, checklists.USER_COMMANDS, checklists.FORCE_START, True)

    forced_ov = add(project, fake, "impl", "ForcedOv")
    plan_branch(project, fake, forced_ov, ["src/shared.py"])
    add_item(project, forced_ov, checklists.USER_COMMANDS, checklists.FORCE_START, True)

    forced_used = add(project, fake, "impl", "ForcedUsed")
    add_item(project, forced_used, checklists.USER_COMMANDS, checklists.FORCE_START, False)

    # Initially Claude is busy with unknown allowance: all four wait and get `🚦 `.
    assert run(project).errors == {}
    assert name_of(fake, forced_int) == WAITING + "ForcedInt"
    assert name_of(fake, forced_dep) == WAITING + "ForcedDep"
    assert name_of(fake, forced_ov) == WAITING + "ForcedOv"
    assert name_of(fake, forced_used) == WAITING + "ForcedUsed"

    # Tick `Force start` on `forced_used` and record a fresh used-up allowance: `forced_used` loses `🚦 `, while
    # dependency and overlap cards keep `🚦 `.
    tick_item(fake, forced_used, checklists.USER_COMMANDS, checklists.FORCE_START, True)
    reading(project, "claude", short=100)
    assert run(project).errors == {}
    assert name_of(fake, forced_dep) == WAITING + "ForcedDep"
    assert name_of(fake, forced_ov) == WAITING + "ForcedOv"
    assert name_of(fake, forced_used).removeprefix(FIRE) == "ForcedUsed"


def test_overlapping_card_gets_prefix_even_with_idle_implementer(project, fake, leases):
    """F§6 test 5: overlapping card B gets `🚦 ` even when an implementer is idle, replaced by `👷 ` once A finishes."""
    started = add(project, fake, "review", "A")
    plan_branch(project, fake, started, ["src/a.py"], stage="review", claim_order=1)
    overlap_b = add(project, fake, "impl", "B")
    plan_branch(project, fake, overlap_b, ["src/a.py"])
    report = run(project)
    assert report.errors == {}
    assert report.reasons[overlap_b].startswith("overlaps")
    assert name_of(fake, overlap_b) == WAITING + "B"
    fake.user_move(started, project.cfg.lists["done"])
    run(project)
    begin(project, leases, overlap_b)
    assert name_of(fake, overlap_b) == WORKING + "B"


def test_dependency_wait_in_analysis_and_impl_and_transition(project, fake, leases):
    """F§6 test 6: completed Analysis card and queued Implementation card (unfinished, problem, pending check) get
    `🚦 `; when satisfied, moving from Analysis to Implementation replaces with `👷 `, keeps `🚦 ` if waiting for a
    qualifying reason, or removes `🚦 ` if non-qualifying."""
    blocker = fake.add_card(project.cfg.lists["review"], "Blocker")
    ana_wait = add(project, fake, "analysis", "AnaWait")
    fake.add_attachment(ana_wait, blocker["url"])
    write_record(project, Record(card=ana_wait, short=fake.state["cards"][ana_wait]["shortLink"], stage="analysis",
                                 analysis={"step": "complete", "selected": {}, "files": {}}))

    impl_wait = add(project, fake, "impl", "ImplWait")
    fake.add_attachment(impl_wait, blocker["url"])

    impl_problem = add(project, fake, "impl", "ImplProblem")
    fake.add_attachment(impl_problem, "https://trello.com/c/ZZZZZZZZ/missing")

    assert run(project).errors == {}
    assert name_of(fake, ana_wait) == WAITING + "AnaWait"
    assert name_of(fake, impl_wait) == WAITING + "ImplWait"
    assert name_of(fake, impl_problem) == WAITING + "ImplProblem"

    # Dependency satisfied: Analysis card moves to Implementation and is taken -> `👷 `.
    fake.user_move(blocker["id"], project.cfg.lists["done"])
    fake.user_move(impl_wait, project.cfg.lists["blocked"])
    run(project)
    begin(project, leases, ana_wait)
    assert name_of(fake, ana_wait) == WORKING + "AnaWait"

    # Another completed Analysis card moving to Implementation while slot is busy keeps `🚦 `.
    blocker2 = fake.add_card(project.cfg.lists["review"], "Blocker2")
    ana_keep = add(project, fake, "analysis", "AnaKeep")
    fake.add_attachment(ana_keep, blocker2["url"])
    write_record(project, Record(card=ana_keep, short=fake.state["cards"][ana_keep]["shortLink"], stage="analysis",
                                 analysis={"step": "complete", "selected": {}, "files": {}}))
    run(project)
    assert name_of(fake, ana_keep) == WAITING + "AnaKeep"
    fake.user_move(blocker2["id"], project.cfg.lists["done"])
    run(project)
    assert list_of(fake, ana_keep) == project.cfg.lists["impl"]
    assert name_of(fake, ana_keep) == WAITING + "AnaKeep"

    # Moving to non-qualifying state (HOLD) removes `🚦 ` within one poll.
    fake.user_label(ana_keep, project.cfg.labels["hold"])
    run(project)
    assert name_of(fake, ana_keep) == "AnaKeep"


def test_card_taken_immediately_never_gets_waiting_prefix(project, fake, leases):
    """F§6 test 7: a card finding a free agent on arrival never gets `🚦 `."""
    card_id = add(project, fake, "impl", "Free")
    report = run(project)
    assert [a.card for a in report.assignments] == [card_id]
    assert not events(project, "waiting_prefix_added")
    assert name_of(fake, card_id) == "Free"
    begin(project, leases, card_id)
    assert name_of(fake, card_id) == WORKING + "Free"


def test_non_qualifying_cards_never_get_waiting_prefix_and_hold_toggles_it(project, fake, leases):
    """F§6 test 8: every non-qualifying card gets no `🚦 `, `HOLD` removes and restores `🚦 `, and higher-precedence
    reasons beat dependency and overlap."""
    busy_card(project, fake, leases, "impl", "Busy")
    started = add(project, fake, "review", "Started")
    plan_branch(project, fake, started, ["src/x.py"], stage="review", claim_order=1)
    blocker = fake.add_card(project.cfg.lists["review"], "Blocker")

    hold = add(project, fake, "impl", "OnHold")
    fake.user_label(hold, project.cfg.labels["hold"])
    no_desc = add(project, fake, "impl", "NoDesc", desc="")
    bad_head = add(project, fake, "impl", "BadHead", desc="Do it.\n\n## agent: nobody-knows\nx\n")
    bad_ilabel = add(project, fake, "impl", "BadIlabel")
    l1 = fake.add_label(project.cfg.board_id, "integration: one")["id"]
    l2 = fake.add_label(project.cfg.board_id, "integration: two")["id"]
    fake.user_label(bad_ilabel, l1)
    fake.user_label(bad_ilabel, l2)
    lost_branch = add(project, fake, "impl", "LostBranch")
    write_record(project, Record(card=lost_branch, short=fake.state["cards"][lost_branch]["shortLink"],
                                 stage="impl", branch="26kankan-doesnotexist", integration_branch="kankan-agents"))
    reassigning = add(project, fake, "impl", "Reassigning")
    write_record(project, Record(card=reassigning, short=fake.state["cards"][reassigning]["shortLink"],
                                 stage="impl", limit_reassign={"state": "accepted"}))
    approval = add(project, fake, "impl", "Approval")
    write_record(project, Record(card=approval, short=fake.state["cards"][approval]["shortLink"], stage="impl",
                                 plan={"path": "p.md", "revised": True, "revised_approved": False,
                                       "revised_at": "2026-01-01T00:00:00Z"}))
    qa_wait = add(project, fake, "impl", "QaWait")
    fake.user_label(qa_wait, project.cfg.labels["question"])
    write_record(project, Record(card=qa_wait, short=fake.state["cards"][qa_wait]["shortLink"], stage="impl",
                                 kind="question", qa_reassigned={"at": "2026-01-01T00:00:00Z", "answered": True}))
    excluded = add(project, fake, "impl", "Excluded")
    add_item(project, excluded, checklists.WORKFLOW, "do not use claude for implementation", True)
    dep_no_desc = add(project, fake, "impl", "DepNoDesc", desc="")
    fake.add_attachment(dep_no_desc, blocker["url"])
    ov_bad_head = add(project, fake, "impl", "OvBadHead", desc="Do it.\n\n## agent: nobody-knows\nx\n")
    plan_branch(project, fake, ov_bad_head, ["src/x.py"])

    # Qualifying cards to toggle HOLD on.
    slot_wait = add(project, fake, "impl", "SlotWait")
    dep_wait = add(project, fake, "impl", "DepWait")
    fake.add_attachment(dep_wait, blocker["url"])
    ov_wait = add(project, fake, "impl", "OvWait")
    plan_branch(project, fake, ov_wait, ["src/x.py"])

    # Disabled phase card.
    from tests.test_choose_type import write_card_values
    write_card_values(project, "review", {"claude": None})
    disabled_card = add(project, fake, "review", "Disabled")
    branch_record(project, fake, disabled_card, "review")

    non_qualifying = [hold, no_desc, bad_head, bad_ilabel, lost_branch, reassigning, approval, qa_wait, excluded,
                      dep_no_desc, ov_bad_head, disabled_card]
    assert run(project).errors == {}
    for cid in non_qualifying:
        assert not name_of(fake, cid).startswith(WAITING), name_of(fake, cid)
    for cid in (slot_wait, dep_wait, ov_wait):
        assert name_of(fake, cid).startswith(WAITING)

    # Adding HOLD removes `🚦 ` within one poll; removing HOLD restores it.
    for cid in (slot_wait, dep_wait, ov_wait):
        fake.user_label(cid, project.cfg.labels["hold"])
    run(project)
    for cid in (slot_wait, dep_wait, ov_wait):
        assert not name_of(fake, cid).startswith(WAITING)
    for cid in (slot_wait, dep_wait, ov_wait):
        fake.user_label(cid, project.cfg.labels["hold"], add=False)
    run(project)
    for cid in (slot_wait, dep_wait, ov_wait):
        assert name_of(fake, cid).startswith(WAITING)


def test_unavailable_harnesses_vs_dependency_overlap_and_mixed(project, fake, leases, monkeypatch):
    """F§6 test 9: unavailable harnesses give no `🚦 ` at agent selection; pausing a busy harness removes `🚦 ` from
    slot/reserve waits while dependency/overlap waits keep it; busy/reserved Claude + paused/logged-out Codex still
    gets `🚦 `."""
    first = busy_card(project, fake, leases, "impl", "First")
    started = add(project, fake, "review", "Started")
    plan_branch(project, fake, started, ["src/z.py"], stage="review", claim_order=1)
    blocker = fake.add_card(project.cfg.lists["review"], "Blocker")
    dep_wait = add(project, fake, "impl", "DepWait")
    fake.add_attachment(dep_wait, blocker["url"])
    ov_wait = add(project, fake, "impl", "OvWait")
    plan_branch(project, fake, ov_wait, ["src/z.py"])
    slot_wait = add(project, fake, "impl", "SlotWait")

    # Initially Claude is busy -> all three wait and get `🚦 `.
    assert run(project).errors == {}
    assert name_of(fake, slot_wait) == WAITING + "SlotWait"
    assert name_of(fake, dep_wait) == WAITING + "DepWait"
    assert name_of(fake, ov_wait) == WAITING + "OvWait"

    # Pausing the busy harness removes `🚦 ` from the slot wait while dep and overlap keep it.
    tick_command(fake, project, "pause claude")
    run(project)
    assert name_of(fake, slot_wait) == "SlotWait"
    assert name_of(fake, dep_wait) == WAITING + "DepWait"
    assert name_of(fake, ov_wait) == WAITING + "OvWait"
    tick_command(fake, project, "pause claude", False)

    # Release `first` so agent selection runs directly for `slot_wait` under each unavailable state.
    finish(project, fake, first)

    # Logged out -> no `🚦 `.
    monkeypatch.setattr(login, "out", lambda paths: {"claude": {}})
    run(project)
    assert name_of(fake, slot_wait) == "SlotWait"
    monkeypatch.setattr(login, "out", lambda paths: {})

    # Unverified model check -> no `🚦 `.
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "timeout")
    run(project)
    assert name_of(fake, slot_wait) == "SlotWait"
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")

    # Used-up allowance -> no `🚦 `.
    reading(project, "claude", short=100)
    run(project)
    assert name_of(fake, slot_wait) == "SlotWait"
    reading(project, "claude", short=10)

    # Claude busy + Codex logged out -> `slot_wait` still gets `🚦 `.
    configure(project, [CLAUDE, CODEX])
    monkeypatch.setattr(login, "out", lambda paths: {"codex": {}})
    holder = add(project, fake, "impl", "TakeClaude", pos=0)
    run(project)
    begin(project, leases, holder)
    assert name_of(fake, slot_wait) == WAITING + "SlotWait"
    # Pausing Claude while busy and Codex logged out removes `🚦 ` from slot wait while dep and overlap keep it.
    tick_command(fake, project, "pause claude")
    run(project)
    assert name_of(fake, slot_wait) == "SlotWait"
    assert name_of(fake, dep_wait) == WAITING + "DepWait"
    assert name_of(fake, ov_wait) == WAITING + "OvWait"


def test_reading_harness_usage_leaves_waiting_prefix_unchanged(project, fake, monkeypatch):
    """F§6 test 10: while reading harness usage, a card without `🚦 ` does not get it and a card with `🚦 ` keeps it."""
    monkeypatch.setattr(usage, "view", lambda project: UsageView(0.0, {}, frozenset(["claude"])))
    monkeypatch.setattr(usage, "refresh", lambda project, harnesses: None)
    without = add(project, fake, "impl", "Without")
    with_prefix = add(project, fake, "impl", WAITING + "With")
    report = run(project)
    assert report.reasons[without] == dispatcher.READING_USAGE
    assert report.reasons[with_prefix] == dispatcher.READING_USAGE
    assert name_of(fake, without) == "Without"
    assert name_of(fake, with_prefix) == WAITING + "With"


def test_question_merge_request_and_control_cards(project, fake, leases):
    """F§6 test 11: question and merge-request cards get `🚦 ` and `👷 ` when taken; ticking `Question done` moves to
    `Done` and removes `🚦 `; control card in a phase list never gets `🚦 `."""
    first = busy_card(project, fake, leases, "impl", "Busy")
    question = add(project, fake, "impl", "Why?")
    fake.user_label(question, project.cfg.labels["question"])
    merge = add(project, fake, "impl", "Merge it")
    branch_record(project, fake, merge, "impl", kind="merge_request", label_snapshot=[])
    ctrl = add(project, fake, "impl", "Control")
    controlcards.save(project.paths, {"cards": {"feature": ctrl}})
    assert run(project).errors == {}
    assert name_of(fake, question) == WAITING + "Why?"
    assert name_of(fake, merge) == WAITING + "Merge it"
    assert name_of(fake, ctrl) == "Control"

    # Ticking `Question done` moves the waiting question card to `Done` and removes `🚦 ` in the same cycle.
    tick_item(fake, question, checklists.USER_COMMANDS, checklists.QUESTION_DONE, True)
    run(project)
    assert list_of(fake, question) == project.cfg.lists["done"]
    assert name_of(fake, question) == "Why?"

    # Releasing the busy implementer lets the merge request start and replace `🚦 ` with `👷 `.
    finish(project, fake, first)
    run(project)
    begin(project, leases, merge)
    assert name_of(fake, merge) == WORKING + "Merge it"


def test_manual_removal_deduplication_user_prefix_and_stale_replacement(project, fake, leases):
    """F§6 test 12: manual removal puts `🚦 ` back preserving the edit; existing `🚦 ` is not duplicated; user-typed
    `🚦 ` on HOLD card is removed; stale `👷 ` / leftover `✅ ` are replaced with `🚦 ` without stacking."""
    busy_card(project, fake, leases, "impl", "Busy")
    waiting = add(project, fake, "impl", "Wait")
    already = add(project, fake, "impl", WAITING + "Already")
    on_hold = add(project, fake, "impl", WAITING + "Held")
    fake.user_label(on_hold, project.cfg.labels["hold"])
    stale_worker = add(project, fake, "impl", WORKING + "StaleWorker")
    leftover_norm = add(project, fake, "impl", NORMALIZED + "LeftoverNorm")

    assert run(project).errors == {}
    assert name_of(fake, waiting) == WAITING + "Wait"
    assert name_of(fake, already) == WAITING + "Already"
    assert name_of(fake, on_hold) == "Held"
    assert name_of(fake, stale_worker) == WAITING + "StaleWorker"
    assert name_of(fake, leftover_norm) == WAITING + "LeftoverNorm"

    # Manual edit removing `🚦 ` puts it back on the next poll, keeping the rest of the title edit.
    fake.state["cards"][waiting]["name"] = "Wait edited"
    run(project)
    assert name_of(fake, waiting) == WAITING + "Wait edited"


def test_leaving_phase_to_blocked_done_or_normalization(project, fake, leases):
    """F§6 test 13 (dispatcher/normalization side): moving `🚦 ` cards to Blocked/Done removes `🚦 `; stacked prefixes
    in Done become plain titles in one cycle; moving to Normalization replaces `🚦 ` with `✅ `."""
    busy_card(project, fake, leases, "impl", "Busy")
    to_blocked = add(project, fake, "impl", "ToBlocked")
    to_done = add(project, fake, "impl", "ToDone")
    to_norm = add(project, fake, "normalization", "ToNorm")
    fake.user_move(to_norm, project.cfg.lists["impl"])
    run(project)
    assert name_of(fake, to_blocked) == WAITING + "ToBlocked"
    assert name_of(fake, to_done) == WAITING + "ToDone"
    assert name_of(fake, to_norm) == WAITING + "ToNorm"

    fake.user_move(to_blocked, project.cfg.lists["blocked"])
    fake.user_move(to_done, project.cfg.lists["done"])
    fake.user_move(to_norm, project.cfg.lists["normalization"])
    e = add(project, fake, "done", NORMALIZED + WAITING + "E")
    f = add(project, fake, "done", WAITING + NORMALIZED + "F")
    g = add(project, fake, "done", WORKING + WAITING + "G")
    assert run(project).errors == {}
    assert name_of(fake, to_blocked) == "ToBlocked"
    assert name_of(fake, to_done) == "ToDone"
    assert name_of(fake, to_norm) == NORMALIZED + "ToNorm"
    assert name_of(fake, e) == "E"
    assert name_of(fake, f) == "F"
    assert name_of(fake, g) == "G"


def test_waiting_prefix_in_analysis_left_alone_by_stale_cleanup(project, fake):
    """F§6 test 14 (stale-prefix side): `🚦 A` in Analysis with or without a local record is untouched by
    `remove_stale_prefixes`."""
    no_rec = add(project, fake, "analysis", WAITING + "A")
    with_rec = add(project, fake, "analysis", WAITING + "B")
    write_record(project, Record(card=with_rec, short=fake.state["cards"][with_rec]["shortLink"], stage="analysis"))
    removed = dispatcher.remove_stale_prefixes(project, project.board.snapshot(LIVE), lambda card_id: False)
    assert removed == []
    assert name_of(fake, no_rec) == WAITING + "A"
    assert name_of(fake, with_rec) == WAITING + "B"


def test_user_list_kankan_list_and_archived_cards_untouched(project, fake, leases):
    """F§6 test 15: user list (including dragged from phase list), `kankan` list, and archived card keep `🚦 `."""
    busy_card(project, fake, leases, "impl", "Busy")
    dragged = add(project, fake, "impl", "Dragged")
    run(project)
    assert name_of(fake, dragged) == WAITING + "Dragged"
    mine = fake.add_list(project.cfg.board_id, "Mine")
    fake.user_move(dragged, mine["id"])
    user_card = add(project, fake, "kankan", WAITING + "D")
    archived = add(project, fake, "impl", WAITING + "Archived")
    fake.user_archive(archived)
    assert run(project).errors == {}
    assert name_of(fake, dragged) == WAITING + "Dragged"
    assert name_of(fake, user_card) == WAITING + "D"
    assert name_of(fake, archived) == WAITING + "Archived"


def test_startup_keeps_waiting_prefix_until_activated_or_returned(project, fake, leases):
    """F§6 test 16: while assigned startup is in progress, `🚦 ` stays; activation replaces it with `👷 `; if startup
    fails and returns the card, `🚦 ` stays if still qualifying and is removed if not."""
    first = busy_card(project, fake, leases, "impl", "First")
    second = add(project, fake, "impl", "Second")
    run(project)
    assert name_of(fake, second) == WAITING + "Second"

    # First finishes: second is assigned (`held=assigned`), `🚦 ` stays until activation.
    finish(project, fake, first)
    run(project)
    rec = record_of(project, second)
    assert rec is not None and rec.held == "assigned"
    assert name_of(fake, second) == WAITING + "Second"
    run(project)
    assert name_of(fake, second) == WAITING + "Second"
    begin(project, leases, second)
    assert name_of(fake, second) == WORKING + "Second"

    # Startup failure returning to queue while HOLD was added removes `🚦 ` within one poll after release.
    third = add(project, fake, "impl", "Third")
    run(project)
    assert name_of(fake, third) == WAITING + "Third"
    finish(project, fake, second)
    run(project)
    rec3 = record_of(project, third)
    assert rec3 is not None and rec3.held == "assigned"
    fake.user_label(third, project.cfg.labels["hold"])
    run(project)
    assert name_of(fake, third) == WAITING + "Third"  # still assigned
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.release_unsent(project, actor, third, rec3.assignment)
    instancestate.update_state(project.paths, rec3.holder, lambda state: setattr(state, "assignment_hint", None))
    run(project)
    assert name_of(fake, third) == "Third"

    # Startup failure returning to queue while still qualifying keeps `🚦 `.
    blocker = busy_card(project, fake, leases, "impl", "Blocker")
    fourth = add(project, fake, "impl", "Fourth")
    fake.user_label(third, project.cfg.labels["hold"], add=False)
    run(project)  # `blocker` holds the slot, so `third` and `fourth` wait with `🚦 `
    assert name_of(fake, third) == WAITING + "Third"
    assert name_of(fake, fourth) == WAITING + "Fourth"
    finish(project, fake, blocker)
    run(project)  # `third` is assigned while carrying `🚦 Third`
    rec3 = record_of(project, third)
    assert rec3 is not None and rec3.held == "assigned"
    assert name_of(fake, third) == WAITING + "Third"
    assert name_of(fake, fourth) == WAITING + "Fourth"
    run(project)
    assert name_of(fake, third) == WAITING + "Third"
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.release_unsent(project, actor, third, rec3.assignment)
    instancestate.update_state(project.paths, rec3.holder, lambda state: setattr(state, "assignment_hint", None))
    # Give `fourth` higher position so it takes the slot and `third` stays waiting and keeps `🚦 `.
    fake.state["cards"][fourth]["pos"] = 0
    run(project)
    rec4 = record_of(project, fourth)
    assert rec4 is not None and rec4.held == "assigned"
    assert name_of(fake, third) == WAITING + "Third"


def test_waiting_card_moved_between_phase_lists(project, fake, leases):
    """F§6 test 17: moving a `🚦 ` card between phase lists replaces with `👷 ` if taken, keeps `🚦 ` if qualifying,
    and removes `🚦 ` if non-qualifying."""
    busy_card(project, fake, leases, "impl", "ImplBusy")
    card_id = add(project, fake, "impl", "Moving")
    run(project)
    assert name_of(fake, card_id) == WAITING + "Moving"

    # Moved to Review where a reviewer is free: taken and replaced with `👷 `.
    branch_record(project, fake, card_id, "review")
    fake.user_move(card_id, project.cfg.lists["review"])
    run(project)
    begin(project, leases, card_id)
    assert name_of(fake, card_id) == WORKING + "Moving"

    # Another waiting card moved to a busy Review keeps `🚦 `.
    card2 = add(project, fake, "impl", "Moving2")
    run(project)
    assert name_of(fake, card2) == WAITING + "Moving2"
    branch_record(project, fake, card2, "review")
    fake.user_move(card2, project.cfg.lists["review"])
    run(project)
    assert name_of(fake, card2) == WAITING + "Moving2"

    # Moved to Analysis with `claude` paused there -> loses `🚦 `.
    tick_command(fake, project, "pause claude")
    fake.user_move(card2, project.cfg.lists["analysis"])
    run(project)
    assert name_of(fake, card2) == "Moving2"


def test_user_fire_and_owned_fast_poll_fire_composition(project, fake, leases, monkeypatch):
    """F§6 test 18: user-authored `🔥` stays after `🚦 `; owned fast-poll `🔥 ` stays in front (`🔥 🚦 `) and `🚦 ` is
    removed beneath it when no longer qualifying."""
    busy_card(project, fake, leases, "impl", "Busy")
    user_fire = add(project, fake, "impl", FIRE + "UserFire")
    owned = fake.add_card(project.cfg.lists["analysis"], "Setting")
    openings = {owned["id"]: "opening-1"}
    monkeypatch.setattr(fastpoll, "open_windows_meta",
                        lambda project, now=None: {card_id: (opening, fastpoll.WORKFLOW)
                                                   for card_id, opening in openings.items()})
    fastpoll_titles.reconcile(project)
    assert name_of(fake, owned["id"]) == FIRE + "Setting"
    fake.user_move(owned["id"], project.cfg.lists["impl"])

    assert run(project).errors == {}
    assert name_of(fake, user_fire) == WAITING + FIRE + "UserFire"
    assert name_of(fake, owned["id"]) == FIRE + WAITING + "Setting"

    fake.user_label(owned["id"], project.cfg.labels["hold"])
    run(project)
    assert name_of(fake, owned["id"]) == FIRE + "Setting"


def test_waiting_prefix_omitted_from_status_overlap_and_dependency_comments(project, fake, leases):
    """F§6 test 19: `🚦 ` is omitted from `kankan status`, overlap comments (including empty title after stripping),
    and dependency comments."""
    started = add(project, fake, "review", WAITING + "Blocker")
    plan_branch(project, fake, started, ["src/o.py"], stage="review", claim_order=1)
    overlap_waiter = add(project, fake, "impl", "OverlapWaiter")
    plan_branch(project, fake, overlap_waiter, ["src/o.py"])

    dep_target = fake.add_card(project.cfg.lists["review"], WAITING + "DepTarget")
    dep_waiter = add(project, fake, "impl", "DepWaiter")
    fake.add_attachment(dep_waiter, dep_target["url"])

    # Blocker whose entire title is just the waiting prefix omits empty ` ()` in the overlap comment.
    bare_blocker = add(project, fake, "review", WAITING.rstrip())
    plan_branch(project, fake, bare_blocker, ["src/b.py"], stage="review", claim_order=2)
    bare_waiter = add(project, fake, "impl", "BareWaiter")
    plan_branch(project, fake, bare_waiter, ["src/b.py"])

    assert run(project).errors == {}
    status = diag.status(project)
    impl_waiting = {row["card"]: row["title"] for phase in status["phases"] if phase["phase"] == "impl"
                    for row in phase["waiting"]}
    assert impl_waiting[overlap_waiter] == "OverlapWaiter"
    assert impl_waiting[dep_waiter] == "DepWaiter"

    [ov_comment] = comments_with(fake, overlap_waiter, "this card waits for")
    assert "(Blocker)" in ov_comment and WAITING.rstrip() not in ov_comment
    [bare_comment] = comments_with(fake, bare_waiter, "this card waits for")
    assert " ()" not in bare_comment and WAITING.rstrip() not in bare_comment

    [dep_comment] = comments_with(fake, dep_waiter, "waiting for dependencies")
    assert "DepTarget" in dep_comment and WAITING.rstrip() not in dep_comment


def test_trello_rename_failure_continues_and_retries(project, fake, leases):
    """F§6 test 20: a failed rename on one waiting card does not block others, and the next poll fixes it."""
    busy_card(project, fake, leases, "impl", "Busy")
    first = add(project, fake, "impl", "First")
    second = add(project, fake, "impl", "Second")
    fake.inject("PUT", r"/1/cards/", "400")
    report = run(project)
    assert report.errors == {}
    prefixed = [cid for cid in (first, second) if name_of(fake, cid).startswith(WAITING)]
    assert len(prefixed) == 1
    assert len(events(project, "waiting_prefix_failed")) == 1
    run(project)
    assert name_of(fake, first) == WAITING + "First"
    assert name_of(fake, second) == WAITING + "Second"


# ---------------------------------------------------------------------- technical invariants (T§4)

def test_steady_state_writes_no_extra_renames(project, fake, leases):
    busy_card(project, fake, leases, "impl", "Busy")
    waiting = add(project, fake, "impl", "Waiting")
    run(project)
    assert name_of(fake, waiting) == WAITING + "Waiting"
    before = len(rename_writes(fake))
    run(project)
    assert len(rename_writes(fake)) == before


def test_waiting_prefix_noop_on_dispatch_error(project, fake, leases, monkeypatch):
    busy_card(project, fake, leases, "impl", "Busy")
    waiting = add(project, fake, "impl", "Waiting")

    def fail(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "boom")
    monkeypatch.setattr(dispatcher, "dispatch", fail)
    report = run(project)
    assert "dispatch" in report.errors
    assert name_of(fake, waiting) == "Waiting"


def test_waiting_prefix_noop_on_lost_lease(project, fake, leases, monkeypatch):
    busy_card(project, fake, leases, "impl", "Busy")
    waiting = add(project, fake, "impl", "Waiting")
    real = dispatcher.dispatch

    def fenced(project, *args, **kwargs):
        result = real(project, *args, **kwargs)
        dispatcher.occupy_lease(project)
        return result
    monkeypatch.setattr(dispatcher, "dispatch", fenced)
    run(project)
    assert name_of(fake, waiting) == "Waiting"


def test_concurrent_claim_under_project_lock_prevents_add_and_remove(project, fake, monkeypatch):
    """T§4: if an instance claims a card between dispatch and `waitingprefix.run`, neither adding nor removing touches
    its title."""
    add_card = add(project, fake, "impl", "AddCard")
    rm_card = add(project, fake, "impl", WAITING + "RmCard")
    done_card = fake.add_card(project.cfg.lists["done"], WAITING + "DoneCard")["id"]
    watch = waitingprefix.Watch(waiting={add_card}, others={rm_card})
    snapshot = project.board.snapshot(LIVE)

    real_read = project.refs.read
    claimed: set[str] = set()

    def claim_on_read(ref):
        if ref in (card_ref(add_card), card_ref(rm_card), card_ref(done_card)) and ref not in claimed:
            claimed.add(ref)
            cid = ref.rsplit("/", 1)[-1]
            project.refs.create(ref, project.refs.write_blob(
                Record(card=cid, short=fake.state["cards"][cid]["shortLink"], stage="impl",
                       holder="impl-claude-1", holder_type=CLAUDE, held="assigned",
                       assignment="a" * 16).to_dict()))
        return real_read(ref)
    monkeypatch.setattr(project.refs, "read", claim_on_read)
    monkeypatch.setattr(instances, "liveness", lambda proj, name: "alive" if name == "impl-claude-1" else "free")

    before = len(rename_writes(fake))
    waitingprefix.run(project, snapshot, {}, frozenset(), watch, lambda cid: False)
    assert len(rename_writes(fake)) == before
    assert name_of(fake, add_card) == "AddCard"
    assert name_of(fake, rm_card) == WAITING + "RmCard"
    assert name_of(fake, done_card) == WAITING + "DoneCard"


def test_config_error_propagates_from_waiting_prefix_run(project, fake, monkeypatch):
    card_id = add(project, fake, "impl", "Bad")
    snapshot = project.board.snapshot(LIVE)
    watch = waitingprefix.Watch(waiting={card_id})

    def boom(*args, **kwargs):
        raise KankanError(Status.CONFIG_ERROR, "bad config")
    monkeypatch.setattr(fastpoll_titles, "mutate_workflow_title", boom)
    with pytest.raises(KankanError) as exc:
        waitingprefix.run(project, snapshot, {}, frozenset(), watch, lambda cid: False)
    assert exc.value.status is Status.CONFIG_ERROR


def test_lost_lease_mid_pass_stops_waiting_prefix_run(project, fake, monkeypatch):
    first = add(project, fake, "impl", "First")
    second = add(project, fake, "impl", "Second")
    titles = {first: "First", second: "Second"}
    actor = dispatcher.occupy_lease(project)
    snapshot = project.board.snapshot(LIVE)
    watch = waitingprefix.Watch(waiting={first, second})
    real_mutate = fastpoll_titles.mutate_workflow_title
    calls: list[str] = []

    def rotate_after_first(proj, card_id, *args, **kwargs):
        result = real_mutate(proj, card_id, *args, **kwargs)
        calls.append(card_id)
        if len(calls) == 1:
            dispatcher.occupy_lease(proj)
        return result

    monkeypatch.setattr(fastpoll_titles, "mutate_workflow_title", rotate_after_first)
    waitingprefix.run(project, snapshot, {}, frozenset(), watch, lambda cid: False, actor_ref_oid=actor.ref_oid)
    ordered = sorted([first, second])
    assert calls == [ordered[0]]
    assert name_of(fake, ordered[0]) == WAITING + titles[ordered[0]]
    assert name_of(fake, ordered[1]) == titles[ordered[1]]


def test_gated_normalization_reset_cards_are_skipped(project, fake):
    add_card = add(project, fake, "impl", "GatedAdd")
    rm_card = add(project, fake, "impl", WAITING + "GatedRm")
    for cid in (add_card, rm_card):
        short = fake.state["cards"][cid]["shortLink"]
        lifecycle = normalization_reset.Lifecycle(
            cid, project.cfg.board_id, short, True,
            normalization_reset.Operation("stay-1", "op-1", "preserving", {}),
        )
        op = normalization_reset.write_op(project.refs, lifecycle, None)
        assert project.refs.transaction([op])
        assert normalization_reset.gated(project.refs, cid)
    snapshot = project.board.snapshot(LIVE)
    watch = waitingprefix.Watch(waiting={add_card}, others={rm_card})
    before = len(rename_writes(fake))
    waitingprefix.run(project, snapshot, {}, frozenset(), watch, lambda cid: False)
    assert len(rename_writes(fake)) == before
    assert name_of(fake, add_card) == "GatedAdd"
    assert name_of(fake, rm_card) == WAITING + "GatedRm"
