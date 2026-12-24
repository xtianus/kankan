"""Convergence (workflow technical §19.2): pending moves completed or given up to a user's move, records following the
lists the user moves cards to (§13.3, §7.3), who converges which record, and the failure limit."""
import pytest

from kankan import attachments, faults, gitutil
from kankan.boardreader import LIVE
from kankan.refstore import card_ref
from kankan import checklists
from kankan.cards import Event, Record, converge, parse_records, transition
from tests.helpers import (MemoryState, bind_project, comments_with, dispatcher_actor, instance_actor,
                              kankan_moves)

HOLDER = "impl-claude-1"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def fake(fake_trello):
    return fake_trello


def add_card(project, fake, list_key, name="Task"):
    raw = fake.add_card(project.cfg.lists[list_key], name)
    return project.board.card(raw["id"], LIVE)


def store(project, record):
    oid = project.refs.write_blob(record.to_dict())
    project.refs.create(card_ref(record.card), oid)
    return project.refs.read(card_ref(record.card))


def record_of(project, card):
    value = project.refs.read(card_ref(card.id))
    return None if value is None else Record.from_blob(value.meta)


def unheld(card, stage="impl", **changes):
    return Record(card=card.id, short=card.short, stage=stage, branch=f"26kankan-{card.short}", **changes)


def converge_all(project, actor=None, liveness=lambda name: "dead", state=None):
    actor = actor or dispatcher_actor(project)
    return converge(project, actor, parse_records(project), project.board.snapshot(LIVE), liveness=liveness,
                    state=state if state is not None else MemoryState())


def crash_after_tx(monkeypatch, call):
    monkeypatch.setenv("KANKAN_FAULT", "v2_transition_after_tx")
    with pytest.raises(faults.SimulatedCrash):
        call()
    monkeypatch.delenv("KANKAN_FAULT")


def pending_done(project, fake, monkeypatch):
    """A card whose `done` crashed after its transaction: the record waits to move it from Implementation to Review."""
    actor = instance_actor(project, HOLDER)
    card = add_card(project, fake, "impl")
    expect = store(project, unheld(card, holder=HOLDER, held="active", session="s"))
    new = Record.from_blob(expect.meta).evolve(stage="review", holder=None, held=None, session=None)
    crash_after_tx(monkeypatch, lambda: transition(project, actor, card, expect, new, "kankan: done.", "done"))
    return card


def test_user_move_wins_over_pending_move(project, fake, monkeypatch):
    card = pending_done(project, fake, monkeypatch)
    fake.user_move(card.id, project.cfg.lists["integration"])
    events = converge_all(project)
    assert Event("followed", card.id, "integration") in events
    assert fake.card_list(card.id) == project.cfg.lists["integration"]  # never moved back
    assert kankan_moves(fake, card.id) == []
    assert len(comments_with(fake, card.id, "kankan: done.")) == 1  # the pending comment is still posted
    record = record_of(project, card)
    assert (record.stage, record.target_list, record.from_list, record.pending_comment, record.cause) == \
        ("integration", None, None, None, "user_move")
    assert converge_all(project) == []
    assert len(comments_with(fake, card.id, "kankan: done.")) == 1


def test_move_failing_three_times_sets_error(project, fake, monkeypatch):
    card = pending_done(project, fake, monkeypatch)
    fake.inject("PUT", f"^/1/cards/{card.id}$", "400", times=3)
    state = MemoryState()
    for attempt in range(1, 4):
        events = converge_all(project, state=state)
        assert Event("move_failed", card.id) in events
        assert state.convergence_failures[card.id] == attempt
    assert Event("error", card.id) in events
    error = project.cfg.labels["error"]
    assert error in fake.state["cards"][card.id]["idLabels"]
    assert state.cause(card.id, error) == "convergence"
    [stuck] = comments_with(fake, card.id, "cannot move this card")
    assert stuck.count("@boardowner") == 1
    assert fake.card_comments(card.id) == [c for c in fake.card_comments(card.id) if "cannot move" in c]
    events = converge_all(project, state=state)  # Trello works again
    assert Event("moved", card.id) in events
    assert fake.card_list(card.id) == project.cfg.lists["review"]
    assert card.id not in state.convergence_failures
    assert len(comments_with(fake, card.id, "kankan: done.")) == 1


@pytest.mark.parametrize("where", ["done", "blocked", "unknown list", "archived", "deleted"])
def test_record_follows_user_move(project, fake, where):
    card = add_card(project, fake, "impl")
    for label in ("hold", "error"):
        fake.user_label(card.id, project.cfg.labels[label])
    store(project, unheld(card, claim_order=4))
    folder = attachments.card_dir(project.paths, card.short) / "att1"
    folder.mkdir(parents=True)
    (folder / "spec.md").write_text("spec")
    if where == "done":
        fake.user_move(card.id, project.cfg.lists["done"])
    elif where == "blocked":
        fake.user_move(card.id, project.cfg.lists["blocked"])
    elif where == "unknown list":
        fake.user_move(card.id, fake.add_list(project.cfg.board_id, "Ideas")["id"])
    elif where == "archived":
        fake.user_archive(card.id)
    else:
        fake.user_delete(card.id)
    events = converge_all(project)
    record = record_of(project, card)
    if where == "blocked":
        assert events == [Event("followed", card.id, "blocked")]
        assert (record.stage, record.claim_order, record.cause) == ("blocked", None, "user_move")
        assert folder.exists()
    else:
        assert record is None
        assert events == [Event("closed" if where == "done" else "out", card.id)]
        assert not attachments.card_dir(project.paths, card.short).exists()
    if where == "done":  # closed without integration: kankan's labels go, HOLD stays (workflow T§4.2)
        assert fake.state["cards"][card.id]["idLabels"] == [project.cfg.labels["hold"]]
    if where != "deleted":
        assert kankan_moves(fake, card.id) == []
    assert converge_all(project) == []


def test_live_holders_card_is_suspended_by_its_launcher_never_converged_by_dispatcher(project, fake):
    card = add_card(project, fake, "impl")
    value = store(project, unheld(card, holder=HOLDER, held="active", session="s"))
    fake.user_move(card.id, project.cfg.lists["review"])
    assert converge_all(project, liveness=lambda name: "alive") == []
    assert project.refs.read(card_ref(card.id)).oid == value.oid
    other = instance_actor(project, "impl-claude-2")
    assert converge_all(project, actor=other) == []
    assert project.refs.read(card_ref(card.id)).oid == value.oid
    holder = instance_actor(project, HOLDER)
    assert converge_all(project, actor=holder) == [Event("suspend", card.id, HOLDER)]
    assert project.refs.read(card_ref(card.id)).oid == value.oid  # the record waits for the release


@pytest.mark.parametrize("liveness", ["dead", "free", "unavailable"])
def test_dispatcher_converges_a_card_whose_holder_is_not_alive(project, fake, liveness):
    card = add_card(project, fake, "impl")
    store(project, unheld(card, holder=HOLDER, held="active", session="s", holder_type="claude-opus55-high"))
    fake.user_move(card.id, project.cfg.lists["review"])
    assert converge_all(project, liveness=lambda name: liveness) == [Event("followed", card.id, "review")]
    record = record_of(project, card)
    assert (record.stage, record.holder, record.held, record.session, record.holder_type) == \
        ("review", None, None, None, None)


def test_launcher_converges_its_own_pending_move(project, fake, monkeypatch):
    actor = instance_actor(project, HOLDER)
    card = add_card(project, fake, "analysis")
    expect = store(project, unheld(card, stage="analysis", holder=HOLDER, held="active", session="s"))
    new = Record.from_blob(expect.meta).evolve(stage="impl")  # the conversion that keeps its holder
    crash_after_tx(monkeypatch, lambda: transition(project, actor, card, expect, new, "kankan: converted.", "convert"))
    assert converge_all(project, liveness=lambda name: "alive") == []  # the dispatcher leaves it to the holder
    assert converge_all(project, actor=actor) == [Event("moved", card.id)]
    assert fake.card_list(card.id) == project.cfg.lists["impl"]
    assert record_of(project, card).holder == HOLDER


@pytest.mark.parametrize("destination", ["impl", "analysis"])
def test_leaving_blocked_resets_counters_and_analysis_in_analysis(project, fake, destination):
    card = add_card(project, fake, "blocked")
    store(project, unheld(card, stage="blocked", review_cycle=2, test_failures=1, review_seq=3,
                          block={"comment": "c1", "merge": False, "phase": "impl"},
                          analysis={"step": "complete"}, plan={"path": "aiplans/x_plan.md"}))
    fake.user_move(card.id, project.cfg.lists[destination])
    assert converge_all(project) == [Event("followed", card.id, destination)]
    record = record_of(project, card)
    assert (record.stage, record.review_cycle, record.test_failures, record.block) == (destination, 0, 0, None)
    assert record.review_seq == 3  # survives every stage (workflow T§3.2)
    if destination == "analysis":
        assert (record.analysis, record.plan) == (None, None)
    else:
        assert record.analysis == {"step": "complete"} and record.plan == {"path": "aiplans/x_plan.md"}


@pytest.mark.parametrize("origin, destination, expected_cycle", [
    ("integration", "impl", 0), ("integration", "review", 0), ("review", "impl", 3),
])
def test_review_cycle_follows_user_move(project, fake, origin, destination, expected_cycle):
    card = add_card(project, fake, origin)
    store(project, unheld(card, stage=origin, review_cycle=3, test_failures=2, review_seq=7))

    fake.user_move(card.id, project.cfg.lists[destination])

    assert converge_all(project) == [Event("followed", card.id, destination)]
    record = record_of(project, card)
    assert (record.review_cycle, record.test_failures, record.review_seq) == (expected_cycle, 2, 7)


def test_moving_from_blocked_to_normalization_unblocks(project, fake):
    card = add_card(project, fake, "blocked")
    store(project, unheld(card, stage="blocked", review_cycle=2, test_failures=2,
                          block={"comment": "c1", "merge": False, "phase": "integration"},
                          analysis={"step": "complete"}))
    fake.user_move(card.id, project.cfg.lists["normalization"])
    assert converge_all(project) == [Event("followed", card.id, "normalization")]
    record = record_of(project, card)
    assert (record.stage, record.review_cycle, record.test_failures, record.block) == ("normalization", 0, 0, None)
    assert record.analysis == {"step": "complete"} and record.branch == f"26kankan-{card.short}"


def test_leaving_blocked_with_an_unfinished_merge_comments_once(project, fake):
    card = add_card(project, fake, "blocked")
    value = store(project, unheld(card, stage="blocked", block={"comment": "c1", "merge": True, "phase": "integration"}))
    worktree = project.paths.worktree_root / f"blocked-{card.short}"
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", "-b", f"26kankan-{card.short}", str(worktree), "main"])
    (worktree / "conflict.txt").write_text("<<<<<<<\n")
    fake.user_move(card.id, project.cfg.lists["integration"])
    converge_all(project)
    [comment] = comments_with(fake, card.id, "merge not completed")
    assert f"`{worktree}`" in comment and f"mergeopen-{value.oid}" in comment
    assert record_of(project, card).stage == "integration"
    converge_all(project)
    assert len(comments_with(fake, card.id, "merge not completed")) == 1


def user_commands(project, fake, card, items):
    checklist = project.trello.create_checklist(card.id, checklists.USER_COMMANDS)
    for name, ticked in items.items():
        item = project.trello.create_check_item(checklist.id, name, False, card_id=card.id)
        if ticked:
            fake.user_tick_check_item(card.id, item.id)


def ticks(project, card):
    current = project.board.card(card.id, LIVE)
    return {item.name: item.state == "complete" for item in checklists.items(current, checklists.USER_COMMANDS)}


@pytest.mark.parametrize("stage", ["impl", "review", "integration"])
def test_moving_back_to_analysis_from_later_phase_resets_analysis_and_unticks(project, fake, stage):
    card = add_card(project, fake, stage)
    user_commands(project, fake, card, {"Functional spec accepted": True, "Technical spec accepted": True,
                                        "Implementation plan accepted": False, "Revised plan accepted": True,
                                        "Question done": True})
    store(project, unheld(card, stage=stage, analysis={"step": "complete", "approved": {"plan": True}},
                          plan={"path": "aiplans/x_plan.md", "revised_approved": True}, claim_order=2))
    fake.user_move(card.id, project.cfg.lists["analysis"])
    assert converge_all(project) == [Event("followed", card.id, "analysis")]
    record = record_of(project, card)
    assert (record.stage, record.analysis, record.plan, record.claim_order) == ("analysis", None, None, 2)
    assert ticks(project, card) == {"Functional spec accepted": False, "Technical spec accepted": False,
                                    "Implementation plan accepted": False, "Revised plan accepted": False,
                                    "Question done": True}


def test_moving_to_analysis_from_normalization_keeps_the_analysis(project, fake):
    card = add_card(project, fake, "normalization")
    user_commands(project, fake, card, {"Functional spec accepted": True})
    store(project, unheld(card, stage="normalization", analysis={"step": "approve_technical"}))
    fake.user_move(card.id, project.cfg.lists["analysis"])
    converge_all(project)
    assert record_of(project, card).analysis == {"step": "approve_technical"}
    assert ticks(project, card) == {"Functional spec accepted": True}


def test_settled_and_malformed_records(project, fake):
    card = add_card(project, fake, "review")
    store(project, unheld(card, stage="review"))
    broken = add_card(project, fake, "impl")
    project.refs.create(card_ref(broken.id), project.refs.write_blob({"schema": 1, "phase": "impl"}))
    assert converge_all(project) == [Event("malformed", broken.id)]


def test_a_record_changed_since_the_listing_is_read_again(project, fake):
    """``records`` may be a cycle old: under the project lock the record is read again before acting."""
    card = add_card(project, fake, "impl")
    store(project, unheld(card))
    records = parse_records(project)
    fake.user_move(card.id, project.cfg.lists["review"])
    actor = dispatcher_actor(project)
    snapshot = project.board.snapshot(LIVE)
    current = project.refs.read(card_ref(card.id))
    later = Record.from_blob(current.meta).evolve(holder=HOLDER, held="active", session="s")
    assert project.refs.update(card_ref(card.id), project.refs.write_blob(later.to_dict()), current.oid)
    assert converge(project, actor, records, snapshot, liveness=lambda name: "alive", state=MemoryState()) == []
    assert record_of(project, card).holder == HOLDER


def test_a_stale_snapshot_never_decides_a_step(project, fake):
    """The snapshot may be a poll old: a record it does not show settled is decided from a live card read (workflow
    T§19.2). Here the snapshot saw the user's move to Review, and the user has moved the card back since."""
    card = add_card(project, fake, "impl")
    value = store(project, unheld(card))
    fake.user_move(card.id, project.cfg.lists["review"])
    stale = project.board.snapshot(LIVE)
    fake.user_move(card.id, project.cfg.lists["impl"])
    actor = dispatcher_actor(project)
    assert converge(project, actor, parse_records(project), stale, liveness=lambda name: "dead",
                    state=MemoryState()) == []
    assert project.refs.read(card_ref(card.id)).oid == value.oid


def test_an_unreadable_card_is_left_alone_and_the_others_converge(project, fake):
    """A card moved to a board kankan's account cannot read answers 401, not 404: it is not confirmed gone (C4). Its
    record stays, and the pass goes on with the other records."""
    lost = add_card(project, fake, "impl", "lost")
    lost_value = store(project, unheld(lost))
    moved = add_card(project, fake, "impl", "moved")
    store(project, unheld(moved))
    fake.user_move(lost.id, project.cfg.lists["review"])
    fake.user_move(moved.id, project.cfg.lists["review"])
    snapshot = project.board.snapshot(LIVE)
    del snapshot.cards[lost.id]  # on another board: not in this board's snapshot
    fake.inject("GET", f"^/1/cards/{lost.id}$", "401", times=5)
    events = converge(project, dispatcher_actor(project), parse_records(project), snapshot,
                      liveness=lambda name: "dead", state=MemoryState())
    assert Event("read_failed", lost.id) in events and Event("followed", moved.id, "review") in events
    assert project.refs.read(card_ref(lost.id)).oid == lost_value.oid
    assert record_of(project, moved).stage == "review"


def test_a_trello_failure_while_unticking_is_reported_and_retried(project, fake):
    card = add_card(project, fake, "impl")
    user_commands(project, fake, card, {"Functional spec accepted": True})
    value = store(project, unheld(card, analysis={"step": "complete"}))
    fake.user_move(card.id, project.cfg.lists["analysis"])
    fake.inject("PUT", f"^/1/cards/{card.id}/checkItem/", "400")
    assert converge_all(project) == [Event("read_failed", card.id)]
    assert project.refs.read(card_ref(card.id)).oid == value.oid
    assert converge_all(project) == [Event("followed", card.id, "analysis")]
    assert ticks(project, card) == {"Functional spec accepted": False}
