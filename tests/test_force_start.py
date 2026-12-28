"""`Force start` in full dispatcher cycles (force-start T§3, T§4, T§8; acceptance tests F§7 1 to 27, usage-reserve F§8 18 to
20)."""
import pytest

from kankan import (activation, auditlog, boardsettings, checklists, dispatcher, forcestart, gitutil, instances,
                    instancestate, login, messages, usage, worktrees)
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, instance_ref
from kankan.usage import UsageView
from tests.helpers import bind_project, comments_with
from tests.test_dispatcher_cycle import RESERVED_TEXT, reading, tick_command, tick_reserve

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
ITEM = checklists.FORCE_START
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


def add(project, fake, phase="impl", title="Card", **kwargs):
    raw = fake.add_card(project.cfg.lists[phase], title, **kwargs)
    return raw["id"]


def branch_record(project, fake, card_id, stage, **fields):
    """A record of an unheld card with its card branch (review, integration and merge-request cards need one)."""
    short = fake.state["cards"][card_id]["shortLink"]
    branch = worktrees.branch_name(short)
    if gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None:
        gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    fields.setdefault("integration_branch", "kankan-agents")
    write_record(project, Record(card=card_id, short=short, stage=stage, branch=branch, **fields))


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


def begin(project, leases, card_id):
    """The launcher of the assigned instance activates the card."""
    record = record_of(project, card_id)
    assert record.held == "assigned", record
    lease = leases(record.holder, record.holder_type)
    assert activation.activate(project, lease, card_id, record.assignment) is not None
    return record.holder


def set_state(project, name, state):
    def put(value):
        value.state = value.launcher_state = state
    instancestate.update_state(project.paths, name, put)


def finish(project, fake, card_id, to="done"):
    """The agent finished its card: released, its instance idle, the card moved on."""
    record = record_of(project, card_id)
    name = record.holder
    write_record(project, record.evolve(holder=None, holder_type=None, held=None, assignment=None, session=None,
                                        stage=to if to in PHASES else record.stage))

    def idle(value):
        value.state = value.launcher_state = "idle"
        value.task = None
    instancestate.update_state(project.paths, name, idle)
    fake.user_move(card_id, project.cfg.lists[to])


def items(fake, card_id, name=ITEM):
    """The ticks of the card's `User Commands` items of that name."""
    return [item["state"] == "complete" for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS for item in c["checkItems"]
            if item["name"] == name]


def tick(fake, card_id, ticked=True):
    [item] = [item for c in fake.state["checklists"].values() if c["idCard"] == card_id for item in c["checkItems"]
              if item["name"] == ITEM]
    fake.user_tick_check_item(card_id, item["id"], ticked)


def add_item(project, card_id, ticked=False, checklist=checklists.USER_COMMANDS, name=ITEM):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklist, [(name, ticked)])


def holders(project, *card_ids):
    return [None if (r := record_of(project, c)) is None else r.holder for c in card_ids]


def events(project, name):
    return [event for event in auditlog.read(project.paths) if event["event"] == name]


def busy_card(project, fake, leases, phase="impl", title="Busy", **record):
    """A card an agent works on, after a first cycle assigned it."""
    card_id = add(project, fake, phase, title)
    if record or phase in ("review", "integration"):
        branch_record(project, fake, card_id, phase, **record)
    run(project)
    begin(project, leases, card_id)
    return card_id


# ---------------------------------------------------------------------- the offer and the tick

def test_a_busy_agent_offers_the_item_and_the_tick_starts_a_second(project, fake, leases):
    """F§7 test 1."""
    first = busy_card(project, fake, leases)
    second = add(project, fake, title="Second")
    assert items(fake, second) == []
    report = run(project)
    assert report.reasons[second] == f"type {CLAUDE} busy" and report.assignments == []
    assert items(fake, second) == [False]  # in the cycle in which it waits
    tick(fake, second)
    report = run(project)
    [assigned] = report.assignments
    assert (assigned.card, assigned.instance, assigned.new) == (second, "impl-claude-2", True)
    assert events(project, "assigned")[-1]["forced"] is True
    begin(project, leases, second)
    assert items(fake, second) == []
    assert holders(project, first, second) == ["impl-claude-1", "impl-claude-2"]
    assert record_of(project, first).held == "active"


def test_beyond_the_maximum_the_next_card_waits_for_both_agents(project, fake, leases):
    """F§7 test 2: with a maximum of 1 two agents work; a third card left unticked waits for both."""
    first = busy_card(project, fake, leases)
    second = add(project, fake, title="Second")
    run(project)
    tick(fake, second)
    run(project)
    begin(project, leases, second)
    third = add(project, fake, title="Third")
    run(project)
    assert items(fake, third) == [False]
    assert len([name for name in project.refs.list_raw("refs/agent-instances/") if "impl-claude" in name]) == 2
    finish(project, fake, first)
    assert run(project).assignments == []
    assert record_of(project, third) is None
    finish(project, fake, second)
    for _ in range(3):
        run(project)
        if record_of(project, third) is not None:
            break
    assert record_of(project, third).held == "assigned"


def test_a_reached_maximum_of_waiting_agents(project, fake, leases):
    """F§7 test 3: agents that wait for the user keep their cards."""
    first = busy_card(project, fake, leases)
    set_state(project, "impl-claude-1", "waitinguser")
    second = add(project, fake, title="Second")
    assert run(project).reasons[second] == dispatcher.MAX_REACHED
    assert items(fake, second) == [False]
    tick(fake, second)
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.instance) == (second, "impl-claude-2")
    assert record_of(project, first).holder == "impl-claude-1"


def test_a_card_a_free_agent_takes_never_has_the_item(project, fake, leases):
    """F§7 test 4."""
    card_id = add(project, fake)
    report = run(project)
    assert [a.card for a in report.assignments] == [card_id]
    assert items(fake, card_id) == [] and not events(project, "force_start_offered")
    begin(project, leases, card_id)
    assert items(fake, card_id) == []


def test_other_reasons_are_not_offered_until_removed(project, fake, leases):
    """F§7 test 5: `HOLD`, an unfinished dependency, an overlap and no description."""
    busy_card(project, fake, leases)
    started = add(project, fake, "review", "Started")  # no agent holds it, its files still block
    plan_branch(project, fake, started, ["src/a.py"], stage="review", claim_order=1)
    hold = add(project, fake, title="Hold")
    fake.user_label(hold, project.cfg.labels["hold"])
    dependency = fake.add_card(project.cfg.lists["review"], "Dependency")
    dependent = add(project, fake, title="Dependent")
    fake.add_attachment(dependent, dependency["url"])
    overlapping = add(project, fake, title="Overlapping")
    plan_branch(project, fake, overlapping, ["src/a.py"])
    empty = add(project, fake, title="Empty", desc="")
    waiting = [hold, dependent, overlapping, empty]
    report = run(project)
    assert report.reasons[overlapping].startswith("overlaps")
    assert [items(fake, c) for c in waiting] == [[], [], [], []]
    fake.user_label(hold, project.cfg.labels["hold"], add=False)
    fake.user_move(dependency["id"], project.cfg.lists["done"])
    fake.user_move(started, project.cfg.lists["done"])
    fake.state["cards"][empty]["desc"] = "Do it."
    run(project)
    assert [items(fake, c) for c in waiting] == [[False]] * 4


@pytest.mark.parametrize("cause", ["logged_out", "paused"])
def test_the_only_harness_cannot_work(project, fake, leases, monkeypatch, cause):
    """F§7 test 6."""
    busy_card(project, fake, leases)
    second = add(project, fake, title="Second")
    if cause == "logged_out":
        monkeypatch.setattr(login, "out", lambda paths: {"claude": {}})
    else:
        monkeypatch.setattr(dispatcher.globalcommands, "paused", lambda project: {"claude": None})
    run(project)
    assert items(fake, second) == []


def test_busy_claude_and_logged_out_codex(project, fake, leases, monkeypatch):
    """F§7 test 7."""
    configure(project, [CLAUDE, CODEX])
    monkeypatch.setattr(login, "out", lambda paths: {"codex": {}})
    busy_card(project, fake, leases)
    second = add(project, fake, title="Second")
    assert run(project).reasons[second] == dispatcher.LOGGED_OUT
    assert items(fake, second) == [False]
    tick(fake, second)
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.type.name) == (second, CLAUDE)


def test_review_excluding_codex_starts_a_second_claude_reviewer(project, fake, leases):
    """F§7 test 8."""
    configure(project, [CLAUDE])
    busy_card(project, fake, leases, "review")
    configure(project, [CLAUDE, CODEX])
    card_id = add(project, fake, "review", "Second")
    branch_record(project, fake, card_id, "review")
    add_item(project, card_id, True, checklists.WORKFLOW, "do not use codex for review")
    run(project)
    assert items(fake, card_id) == [False]
    tick(fake, card_id)
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.type.name, assigned.instance) == (card_id, CLAUDE, "review-claude-2")


def test_review_takes_a_free_codex_at_once(project, fake, leases):
    """F§7 test 17."""
    busy_card(project, fake, leases, "review")
    configure(project, [CLAUDE, CODEX])
    card_id = add(project, fake, "review", "Second")
    branch_record(project, fake, card_id, "review")
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.type.name) == (card_id, CODEX)
    assert items(fake, card_id) == [] and not events(project, "force_start_offered")


def test_the_implementer_label_keeps_its_type(project, fake, leases):
    """F§7 test 9: a card back in `Implementation` for a fix, its labelled type busy and Codex free."""
    configure(project, [CLAUDE])
    busy_card(project, fake, leases)
    configure(project, [CLAUDE, CODEX])
    card_id = add(project, fake, title="Fix")
    branch_record(project, fake, card_id, "impl", implementer_type=CLAUDE)
    label = fake.add_label(project.cfg.board_id, f"impl: {CLAUDE}", "orange")
    fake.user_label(card_id, label["id"])
    assert run(project).assignments == []
    assert items(fake, card_id) == [False]
    tick(fake, card_id)
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.type.name) == (card_id, CLAUDE)


def test_hold_removes_an_unticked_item_and_keeps_a_ticked_one(project, fake, leases):
    """F§7 test 10."""
    busy_card(project, fake, leases)
    plain, ticked = add(project, fake, title="Plain"), add(project, fake, title="Ticked")
    run(project)
    tick(fake, ticked)
    for card_id in (plain, ticked):
        fake.user_label(card_id, project.cfg.labels["hold"])
    assert run(project).assignments == []
    assert items(fake, plain) == [] and items(fake, ticked) == [True]
    fake.user_label(ticked, project.cfg.labels["hold"], add=False)
    [assigned] = run(project).assignments
    assert assigned.card == ticked


def test_a_tick_taken_back_before_the_poll_starts_nothing(project, fake, leases):
    """F§7 test 11."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    run(project)
    tick(fake, card_id)
    tick(fake, card_id, False)
    assert run(project).assignments == []
    assert items(fake, card_id) == [False]


def test_a_tick_removed_between_the_snapshot_and_the_assignment(project, fake, leases, monkeypatch):
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    run(project)
    tick(fake, card_id)
    real = dispatcher.assign

    def assign(project, card, *args):
        tick(fake, card.id, False)
        return real(project, card, *args)
    monkeypatch.setattr(dispatcher, "assign", assign)
    report = run(project)
    assert report.assignments == [] and record_of(project, card_id) is None
    assert events(project, "assignment_skipped")[-1]["card"] == card_id
    assert items(fake, card_id) == [False]


def test_a_forced_card_is_offered_afresh_in_the_next_phase(project, fake, leases):
    """F§7 test 12."""
    busy_card(project, fake, leases, "analysis")
    busy_card(project, fake, leases, "impl")
    card_id = add(project, fake, "analysis", "Forced")
    run(project)
    tick(fake, card_id)
    run(project)
    begin(project, leases, card_id)
    assert items(fake, card_id) == []
    finish(project, fake, card_id, "impl")
    run(project)
    assert record_of(project, card_id).holder is None
    assert items(fake, card_id) == [False]


def test_integration_never_offers_for_a_slot(project, fake, leases):
    """F§7 test 13: a hand-added ticked item starts no second integrator."""
    first = busy_card(project, fake, leases, "integration")
    card_id = add(project, fake, "integration", "Second")
    branch_record(project, fake, card_id, "integration")
    run(project)
    assert items(fake, card_id) == []
    add_item(project, card_id, True)
    assert run(project).assignments == []
    assert items(fake, card_id) == [True]
    finish(project, fake, first)
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.instance) == (card_id, "integration-claude-1")


def test_question_and_merge_request_cards(project, fake, leases):
    """F§7 test 14."""
    busy_card(project, fake, leases)
    question = add(project, fake, title="Why?")
    fake.user_label(question, project.cfg.labels["question"])
    merge = add(project, fake, title="Merge it")
    branch_record(project, fake, merge, "impl", kind="merge_request", label_snapshot=[])
    run(project)
    assert items(fake, question) == [False] and items(fake, merge) == [False]
    tick(fake, question)
    tick(fake, merge)
    assert {a.card for a in run(project).assignments} == {question, merge}


def test_only_a_question_without_a_free_slot_is_offered_the_item_when_slots_decide(project, fake, leases):
    """question-slots T§1: where only the slots decide, only a question that waits for one gets the item."""
    configure(project, [CLAUDE], 2)
    busy_card(project, fake, leases)
    first, second = add(project, fake, title="Why?"), add(project, fake, title="How?")
    for question in (first, second):
        fake.user_label(question, project.cfg.labels["question"])
    report = run(project)
    assert [(a.card, a.instance) for a in report.assignments] == [(first, "impl-claude-2")]
    assert report.reasons[second] == dispatcher.MAX_REACHED
    assert items(fake, first) == [] and items(fake, second) == [False]


def test_the_extra_instance_is_stopped_once_idle(project, fake, leases):
    """F§7 test 15."""
    first = busy_card(project, fake, leases)
    second = add(project, fake, title="Second")
    run(project)
    tick(fake, second)
    run(project)
    begin(project, leases, second)
    finish(project, fake, second)
    finish(project, fake, first)
    stopped: list[str] = []
    for _ in range(3):
        stopped += run(project).stopped
    idle = [name for name in ("impl-claude-1", "impl-claude-2") if project.refs.read(instance_ref(name))
            and not instancestate.load_state(project.paths, name).stop_requested]
    assert len(idle) <= 1 and "impl-claude-2" in stopped


def plan_branch(project, fake, card_id, files, stage="impl", **fields):
    """A record whose committed plan lists ``files`` as affected (workflow T§12)."""
    short = fake.state["cards"][card_id]["shortLink"]
    branch = worktrees.branch_name(short)
    repo = project.paths.repo
    worktree = repo.parent / f"plan-{short}"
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


@pytest.mark.parametrize("common", [False, True])
def test_two_ticked_cards_of_one_walk(project, fake, leases, common):
    """F§7 test 16: without common files both start; with them the second waits for the overlap."""
    busy_card(project, fake, leases)
    cards = [add(project, fake, title=f"Card {n}") for n in (1, 2)]
    for number, card_id in enumerate(cards):
        plan_branch(project, fake, card_id, ["src/same.py" if common else f"src/{number}.py"])
    run(project)
    for card_id in cards:
        tick(fake, card_id)
    report = run(project)
    assigned = {a.card: a.instance for a in report.assignments}
    if common:
        assert list(assigned) == [cards[0]]
        assert report.reasons[cards[1]].startswith("overlaps")
        assert items(fake, cards[1]) == [True]
    else:
        assert sorted(assigned.values()) == ["impl-claude-2", "impl-claude-3"]


def test_a_ticked_card_moved_from_analysis_to_implementation(project, fake, leases):
    """F§7 test 18."""
    busy_card(project, fake, leases, "analysis")
    busy_card(project, fake, leases, "impl")
    card_id = add(project, fake, "analysis", "Moved")
    run(project)
    tick(fake, card_id)
    fake.user_move(card_id, project.cfg.lists["impl"])
    [assigned] = run(project).assignments
    assert (assigned.card, assigned.instance) == (card_id, "impl-claude-2")


def test_a_deleted_item_comes_back_unticked(project, fake, leases):
    """F§7 test 19."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    run(project)
    tick(fake, card_id)
    [checklist] = [c for c in fake.state["checklists"].values()
                   if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS]
    project.trello.delete_check_item(checklist["id"], checklist["checkItems"][0]["id"], card_id=card_id)
    run(project)
    assert items(fake, card_id) == [False] and record_of(project, card_id) is None


def test_a_card_without_any_checklist(project, fake, leases):
    """F§7 test 20."""
    busy_card(project, fake, leases, "analysis")
    card_id = add(project, fake, "analysis", "Bare")
    assert not [c for c in fake.state["checklists"].values() if c["idCard"] == card_id]
    run(project)
    [checklist] = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id]
    assert checklist["name"] == checklists.USER_COMMANDS and items(fake, card_id) == [False]


def test_the_item_joins_an_existing_checklist(project, fake, leases):
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    add_item(project, card_id, name="Other")
    run(project)
    assert items(fake, card_id) == [False] and items(fake, card_id, "Other") == [False]
    assert len([c for c in fake.state["checklists"].values()
                if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS]) == 1


# ---------------------------------------------------------------------- the deletion table (force-start T§4)

@pytest.mark.parametrize("ticked", [False, True])
@pytest.mark.parametrize("target", ["blocked", "done", "normalization"])
def test_outside_the_phase_lists_every_item_goes(project, fake, target, ticked):
    card_id = add(project, fake, target)
    add_item(project, card_id, ticked)
    run(project)
    assert items(fake, card_id) == []


@pytest.mark.parametrize("ticked", [False, True])
def test_an_item_of_an_active_card_goes(project, fake, leases, ticked):
    card_id = busy_card(project, fake, leases)
    add_item(project, card_id, ticked)
    run(project)
    assert items(fake, card_id) == []


@pytest.mark.parametrize("ticked", [False, True])
def test_an_assigned_card_keeps_its_item(project, fake, ticked):
    card_id = add(project, fake)
    run(project)
    assert record_of(project, card_id).held == "assigned"
    add_item(project, card_id, ticked)
    run(project)
    assert items(fake, card_id) == [ticked]


def test_reading_usage_leaves_the_item(project, fake, monkeypatch):
    monkeypatch.setattr(usage, "view", lambda project: UsageView(0.0, {}, frozenset(["claude"])))
    monkeypatch.setattr(usage, "refresh", lambda project, harnesses: None)
    card_id = add(project, fake)
    add_item(project, card_id)
    report = run(project)
    assert report.reasons[card_id] == dispatcher.READING_USAGE
    assert items(fake, card_id) == [False]


def test_a_tick_made_before_the_live_read_is_kept(project, fake, monkeypatch):
    card_id = add(project, fake)
    fake.user_label(card_id, project.cfg.labels["hold"])
    add_item(project, card_id)
    real = forcestart.run

    def ticked_meanwhile(*args):
        tick(fake, card_id)
        real(*args)
    monkeypatch.setattr(forcestart, "run", ticked_meanwhile)
    run(project)
    assert items(fake, card_id) == [True]


def test_an_error_on_one_card_does_not_stop_the_next(project, fake):
    cards = [add(project, fake, "blocked", f"Card {n}") for n in (1, 2)]
    for card_id in cards:
        add_item(project, card_id)
    fake.inject("DELETE", r"/checkItems/", "403")
    report = run(project)
    assert report.errors == {}
    assert sorted(len(items(fake, c)) for c in cards) == [0, 1]
    assert len(events(project, "force_start_failed")) == 1
    run(project)
    assert [items(fake, c) for c in cards] == [[], []]


def test_an_error_adding_one_item_is_retried(project, fake, leases):
    busy_card(project, fake, leases)
    cards = [add(project, fake, title=f"Card {n}") for n in (1, 2)]
    fake.inject("POST", r"/checkItems$", "403")
    report = run(project)
    assert report.errors == {}
    assert sorted(len(items(fake, c)) for c in cards) == [0, 1]
    run(project)
    assert [items(fake, c) for c in cards] == [[False], [False]]


def test_nothing_is_touched_when_dispatch_failed(project, fake, monkeypatch):
    card_id = add(project, fake, "blocked")
    add_item(project, card_id)

    def fail(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "boom")
    monkeypatch.setattr(dispatcher, "dispatch", fail)
    assert "dispatch" in run(project).errors
    assert items(fake, card_id) == [False]


def test_nothing_is_touched_once_the_lease_is_lost(project, fake, monkeypatch):
    card_id = add(project, fake, "blocked")
    add_item(project, card_id)
    real = dispatcher.dispatch

    def taken_over(project, *args, **kwargs):
        result = real(project, *args, **kwargs)
        dispatcher.occupy_lease(project)
        return result
    monkeypatch.setattr(dispatcher, "dispatch", taken_over)
    run(project)
    assert items(fake, card_id) == [False]


@pytest.mark.parametrize("change", ["done", "archived", "review", "hold"])
def test_a_card_that_left_the_queue_is_not_offered(project, fake, leases, monkeypatch, change):
    """The offer judges a live read before it writes (force-start T§4)."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    real = forcestart.run

    def changed_meanwhile(*args):
        if change == "hold":
            fake.user_label(card_id, project.cfg.labels["hold"])
        elif change == "archived":
            fake.state["cards"][card_id]["closed"] = True
        else:
            fake.user_move(card_id, project.cfg.lists[change])
        real(*args)
    monkeypatch.setattr(forcestart, "run", changed_meanwhile)
    assert run(project).errors == {}
    assert not [c for c in fake.state["checklists"].values()
                if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS]
    assert not events(project, "force_start_offered")


def test_the_offer_writes_from_the_read_it_judged(project, fake, leases, monkeypatch):
    """force-start T§4: one live read, so that no change can come between the judgment and a second read."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    real, read, reads = forcestart.run, project.board.card, []

    def counted(asked, fresh):
        reads.append(asked)
        return read(asked, fresh)

    def observed(*args):
        with monkeypatch.context() as patch:
            patch.setattr(project.board, "card", counted)
            real(*args)
    monkeypatch.setattr(forcestart, "run", observed)
    assert run(project).errors == {}
    assert items(fake, card_id) == [False] and reads == [card_id]


# ---------------------------------------------------------------------- with the usage reserve

def reserve_claude(project, fake, **usage_left):
    """A reading over the limit, and the user's tick of Claude's reserve."""
    reading(project, "claude", **usage_left)
    tick_reserve(project, fake, "claude")


def reserve_comment(fake, card_id):
    """The one comment about the reserve on the card, without its operation marker."""
    [comment] = comments_with(fake, card_id, RESERVED_TEXT)
    return comment.split("\n\n`kankan:")[0]


def mentions_force_start(fake, card_id):
    return reserve_comment(fake, card_id).endswith(messages.RESERVE_COMMENT_FORCE)


def integration_card(project, fake, title="Card"):
    card_id = add(project, fake, "integration", title)
    branch_record(project, fake, card_id, "integration")
    return card_id


def assigned(report):
    return [(a.card, a.instance) for a in report.assignments]


def test_a_tick_starts_an_idle_reserved_harness_once(project, fake, leases):
    """F§7 test 21, usage-reserve F§8 test 18."""
    reserve_claude(project, fake)
    first, second = add(project, fake, title="First"), add(project, fake, title="Second")
    assert run(project).assignments == []
    assert items(fake, first) == [False] and mentions_force_start(fake, first)
    tick(fake, first)
    assert assigned(run(project)) == [(first, "impl-claude-1")]
    begin(project, leases, first)
    run(project)
    assert items(fake, first) == [] and items(fake, second) == [False]
    assert record_of(project, second) is None
    finish(project, fake, first, "review")
    assert run(project).assignments == []
    assert items(fake, first) == [False]


def test_a_tick_starts_a_second_reserved_agent(project, fake, leases):
    """F§7 test 22, usage-reserve F§8 test 19."""
    first = busy_card(project, fake, leases)
    reserve_claude(project, fake)
    second = add(project, fake, title="Second")
    run(project)
    assert items(fake, second) == [False] and mentions_force_start(fake, second)
    tick(fake, second)
    assert assigned(run(project)) == [(second, "impl-claude-2")]
    assert record_of(project, first).holder == "impl-claude-1"


def test_the_comment_mentions_an_item_of_an_earlier_cycle(project, fake, leases):
    """usage-reserve T§9: the item was offered for a missing slot, before the reserve began."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    run(project)
    assert items(fake, card_id) == [False] and not comments_with(fake, card_id, RESERVED_TEXT)
    reserve_claude(project, fake)
    run(project)
    assert items(fake, card_id) == [False] and mentions_force_start(fake, card_id)


def test_the_comment_does_not_mention_an_item_just_deleted(project, fake, leases, monkeypatch):
    """usage-reserve T§9: the user deletes the item after the snapshot of the poll that posts the comment."""
    busy_card(project, fake, leases)
    card_id = add(project, fake, title="Second")
    run(project)
    assert items(fake, card_id) == [False]
    reserve_claude(project, fake)
    real = forcestart.run

    def deleted_meanwhile(*args):
        forcestart.clear(project, card_id)
        real(*args)
    monkeypatch.setattr(forcestart, "run", deleted_meanwhile)
    run(project)
    assert items(fake, card_id) == [] and not mentions_force_start(fake, card_id)


def test_a_free_harness_takes_the_card_of_a_reserved_one(project, fake):
    """F§7 test 23."""
    configure(project, [CLAUDE, CODEX])
    reading(project, "codex", short=10)
    reserve_claude(project, fake)
    card_id = add(project, fake)
    assert [(a.card, a.type.name) for a in run(project).assignments] == [(card_id, CODEX)]
    assert items(fake, card_id) == [] and not events(project, "force_start_offered")


@pytest.mark.parametrize("cause", ["paused", "used up"])
def test_a_tick_starts_no_paused_or_used_up_harness(project, fake, cause):
    """F§7 test 24, usage-reserve F§8 test 19."""
    reserve_claude(project, fake, short=100 if cause == "used up" else 85)
    if cause == "paused":
        tick_command(fake, project, "pause claude")
    plain, ticked = add(project, fake, title="Plain"), add(project, fake, title="Ticked")
    add_item(project, ticked, True)
    assert run(project).assignments == []
    assert items(fake, plain) == [] and items(fake, ticked) == [True]


def test_integration_offers_an_idle_reserved_integrator(project, fake, leases):
    """F§7 test 25, usage-reserve F§8 test 20."""
    reserve_claude(project, fake)
    card_id = integration_card(project, fake)
    assert run(project).assignments == []
    assert items(fake, card_id) == [False] and mentions_force_start(fake, card_id)
    tick(fake, card_id)
    assert assigned(run(project)) == [(card_id, "integration-claude-1")]
    begin(project, leases, card_id)
    assert items(fake, card_id) == []


def test_integration_offers_nothing_while_the_reserved_integrator_works(project, fake, leases):
    """F§7 test 26, usage-reserve F§8 test 20."""
    first = busy_card(project, fake, leases, "integration")
    reserve_claude(project, fake)
    card_id = integration_card(project, fake, "Second")
    run(project)
    assert items(fake, card_id) == [] and not mentions_force_start(fake, card_id)
    finish(project, fake, first)
    assert run(project).assignments == []
    assert items(fake, card_id) == [False]


def test_two_ticked_cards_are_integrated_one_after_the_other(project, fake, leases):
    """F§7 test 27."""
    reserve_claude(project, fake)
    cards = [integration_card(project, fake, f"Card {n}") for n in (1, 2)]
    run(project)
    for card_id in cards:
        tick(fake, card_id)
    assert assigned(run(project)) == [(cards[0], "integration-claude-1")]
    begin(project, leases, cards[0])
    assert run(project).assignments == []
    finish(project, fake, cards[0])
    assert assigned(run(project)) == [(cards[1], "integration-claude-1")]


def test_the_comment_does_not_mention_an_item_that_could_not_be_added(project, fake):
    """usage-reserve T§9."""
    reserve_claude(project, fake)
    card_id = add(project, fake)
    fake.inject("POST", r"/checkItems$", "403")
    run(project)
    assert items(fake, card_id) == [] and not mentions_force_start(fake, card_id)
