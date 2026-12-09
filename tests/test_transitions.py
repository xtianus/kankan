"""Card transitions (workflow technical §5.1): live check, release, ref transaction, move, comment, confirmation; reruns
after an ambiguous failure (§3.3); closing in ``Done`` (§4.2); ``HOLD`` after integration (§19.1)."""
import pytest

from kankan import faults, gitutil
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.refstore import Integration, card_ref, instance_ref
from kankan.trello import marker
from kankan import cards, worktrees
from kankan.cards import Record, converge, parse_records, transition
from tests.helpers import (MemoryState, bind_project, comments_with, dispatcher_actor, instance_actor,
                              kankan_moves, lease_ref)

HOLDER = "impl-claude-1"
DONE_TEXT = "kankan: impl-claude-1 finished this card."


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


def held(card, stage="impl", holder=HOLDER, **changes):
    return Record(card=card.id, short=card.short, stage=stage, holder=holder, held="active", session="s",
                  holder_type="claude-opus55-high", branch=f"26kankan-{card.short}", claim_order=1, **changes)


def released(value, **changes):
    return Record.from_blob(value.meta).evolve(holder=None, assignment=None, held=None, session=None,
                                               holder_type=None, **changes)


def record_of(project, card):
    value = project.refs.read(card_ref(card.id))
    return None if value is None else Record.from_blob(value.meta)


def converge_all(project, actor=None, liveness=lambda name: "dead", state=None):
    actor = actor or dispatcher_actor(project)
    return converge(project, actor, parse_records(project), project.board.snapshot(LIVE), liveness=liveness,
                    state=state or MemoryState())


def crash(monkeypatch, point, call):
    monkeypatch.setenv("KANKAN_FAULT", point)
    with pytest.raises(faults.SimulatedCrash):
        call()
    monkeypatch.delenv("KANKAN_FAULT")


@pytest.fixture
def done_card(project, fake):
    """A card held in ``Implementation``, about to be done: (actor, card, expect)."""
    actor = instance_actor(project, HOLDER)
    card = add_card(project, fake, "impl")
    return actor, card, store(project, held(card))


def done(project, actor, card, expect):
    return transition(project, actor, card, expect, released(expect, stage="review"), DONE_TEXT, "done")


def test_transition_moves_comments_and_confirms(project, fake, done_card):
    actor, card, expect = done_card
    result = done(project, actor, card, expect)
    assert result.moved and fake.card_list(card.id) == project.cfg.lists["review"]
    record = record_of(project, card)
    assert (record.stage, record.holder, record.target_list, record.from_list, record.pending_comment) == \
        ("review", None, None, None, None)
    assert record.pos == fake.state["cards"][card.id]["pos"]
    [comment] = fake.card_comments(card.id)
    assert comment.startswith(DONE_TEXT) and "`kankan:done-" in comment


def test_releasing_holder_detaches_its_worktree_first(project, fake, done_card):
    actor, card, expect = done_card
    branch = Record.from_blob(expect.meta).branch
    worktree = project.paths.worktree_root / HOLDER
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", "-b", branch, str(worktree), "kankan-agents"])
    assert worktrees.current_branch(worktree) == branch
    done(project, actor, card, expect)
    assert worktrees.current_branch(worktree) is None  # the card branch is free for the next phase's instance


def test_refused_transition_leaves_the_worktree_alone(project, fake, done_card):
    """A record changed since the decision (the holder's launcher recorded an approval tick meanwhile) is refused
    before step 2: the holder keeps the card and its worktree stays on the card branch."""
    actor, card, expect = done_card
    branch = Record.from_blob(expect.meta).branch
    worktree = project.paths.worktree_root / HOLDER
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", "-b", branch, str(worktree), "kankan-agents"])
    other = Record.from_blob(expect.meta).evolve(review_seq=5)
    assert project.refs.update(card_ref(card.id), project.refs.write_blob(other.to_dict()), expect.oid)
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.INELIGIBLE
    assert worktrees.current_branch(worktree) == branch


def test_fenced_session_leaves_the_worktree_alone(project, fake, done_card):
    actor, card, expect = done_card
    branch = Record.from_blob(expect.meta).branch
    worktree = project.paths.worktree_root / HOLDER
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", "-b", branch, str(worktree), "kankan-agents"])
    lease_ref(project, instance_ref(HOLDER))  # a new session occupies the instance and works in this worktree
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.NOT_OWNER
    assert worktrees.current_branch(worktree) == branch


@pytest.mark.parametrize("point", ["v2_transition_after_tx", "v2_transition_after_move",
                                   "v2_transition_after_comment"])
def test_crash_at_each_transition_point_converges_once(project, fake, done_card, monkeypatch, point):
    actor, card, expect = done_card
    crash(monkeypatch, point, lambda: done(project, actor, card, expect))
    converge_all(project)
    assert fake.card_list(card.id) == project.cfg.lists["review"]
    record = record_of(project, card)
    assert (record.stage, record.target_list, record.pending_comment) == ("review", None, None)
    assert converge_all(project) == []
    assert len(kankan_moves(fake, card.id)) == 1
    assert len(comments_with(fake, card.id, DONE_TEXT)) == 1


def test_converged_move_keeps_the_tables_position(project, fake, monkeypatch):
    """A review report sends the card back to the top of ``Implementation`` (workflow T§5.1, §5.3), also when the move
    is completed by convergence after a crash."""
    for name in ("first", "second"):
        add_card(project, fake, "impl", name)
    actor = instance_actor(project, "review-codex-1")
    card = add_card(project, fake, "review")
    expect = store(project, held(card, stage="review", holder="review-codex-1"))
    new = released(expect, stage="impl", review_cycle=1, review_seq=1)
    crash(monkeypatch, "v2_transition_after_tx",
          lambda: transition(project, actor, card, expect, new, "kankan: changes requested.", "changes", pos="top"))
    converge_all(project)
    impl = [c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["impl"]]
    assert min(impl, key=lambda c: c["pos"])["id"] == card.id


def test_pos_contradicting_the_table_is_an_internal_error(project, fake, done_card):
    actor, card, expect = done_card
    with pytest.raises(KankanError) as exc:
        transition(project, actor, card, expect, released(expect, stage="review"), DONE_TEXT, "done", pos="top")
    assert exc.value.status == Status.INTERNAL_ERROR
    assert project.refs.read(card_ref(card.id)).oid == expect.oid


POINTS = ["v2_transition_after_tx", "v2_transition_after_move", "v2_transition_after_comment"]


@pytest.mark.parametrize("scenario,point", [*(("update", point) for point in POINTS),
                                            *(("create", point) for point in POINTS)])
def test_repeat_after_ambiguous_tx_recognizes_own_record_and_reuses_op_id(project, fake, monkeypatch, scenario, point):
    """A rerun after an ambiguous failure computes its record again (another ``updated``, another transition id in the
    op-id and, for a record it creates, another ``created``) and recognizes the first run's record: it completes it with
    the stored op-id, so no second comment and no second move (workflow T§3.3). ``same_effect`` compares ``created``,
    so a record-creating rerun carries the found record's (Task 4's carry)."""
    if scenario == "update":
        actor = instance_actor(project, HOLDER)
        card = add_card(project, fake, "impl")
        expect = store(project, held(card))

        def run(created):
            return done(project, actor, card, expect)
        text, target = DONE_TEXT, "review"
    else:
        actor = dispatcher_actor(project)
        card = add_card(project, fake, "normalization")

        def run(created):
            new = Record(card=card.id, short=card.short, stage="impl", kind="merge_request",
                         merge_request={"source": "feature", "commit": "c" * 40, "target": "kankan-agents"},
                         created=created, updated=created)
            return transition(project, actor, card, None, new, "kankan: merge request routed.", "route", pos="top")
        text, target = "kankan: merge request routed.", "impl"
    crash(monkeypatch, point, lambda: run("2026-12-07T10:00:00Z"))
    op_id = project.refs.read(card_ref(card.id)).meta["pending_comment"]["op_id"]
    result = run("2026-12-07T10:00:05Z")
    assert result.recognized
    assert fake.card_list(card.id) == project.cfg.lists[target]
    [comment] = comments_with(fake, card.id, text)
    assert comment.endswith(marker(op_id))
    assert len(kankan_moves(fake, card.id)) == 1
    record = record_of(project, card)
    assert record.pending_comment is None and record.target_list is None
    if scenario == "create":
        assert record.created == "2026-12-07T10:00:00Z"


def test_rerun_after_completion_changes_nothing(project, fake, done_card):
    actor, card, expect = done_card
    done(project, actor, card, expect)
    confirmed = project.refs.read(card_ref(card.id))
    result = done(project, actor, card, expect)
    assert result.recognized and result.ref.oid == confirmed.oid
    assert len(fake.card_comments(card.id)) == 1 and len(kankan_moves(fake, card.id)) == 1


def test_rerun_by_a_fenced_session_is_not_owner(project, fake, done_card, monkeypatch):
    actor, card, expect = done_card
    crash(monkeypatch, "v2_transition_after_tx", lambda: done(project, actor, card, expect))
    lease_ref(project, instance_ref(HOLDER))  # `instance recover` rotated the lease
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.NOT_OWNER
    assert fake.card_comments(card.id) == [] and kankan_moves(fake, card.id) == []


def test_transition_after_lease_rotated_is_not_owner(project, fake, done_card):
    actor, card, expect = done_card
    lease_ref(project, instance_ref(HOLDER))
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.NOT_OWNER
    assert project.refs.read(card_ref(card.id)).oid == expect.oid


@pytest.mark.parametrize("action", ["move", "archive", "delete"])
def test_transition_on_a_card_the_user_moved_is_ineligible(project, fake, done_card, action):
    actor, card, expect = done_card
    {"move": lambda: fake.user_move(card.id, project.cfg.lists["analysis"]),
     "archive": lambda: fake.user_archive(card.id), "delete": lambda: fake.user_delete(card.id)}[action]()
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.INELIGIBLE
    assert project.refs.read(card_ref(card.id)).oid == expect.oid
    assert kankan_moves(fake, card.id) == []


def test_transition_on_a_changed_record_is_ineligible(project, fake, done_card):
    actor, card, expect = done_card
    other = Record.from_blob(expect.meta).evolve(review_seq=5)
    assert project.refs.update(card_ref(card.id), project.refs.write_blob(other.to_dict()), expect.oid)
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.INELIGIBLE


def test_creating_a_record_that_exists_is_already_claimed(project, fake):
    actor = dispatcher_actor(project)
    card = add_card(project, fake, "analysis")
    store(project, Record(card=card.id, short=card.short, stage="analysis"))
    new = Record(card=card.id, short=card.short, stage="analysis", holder="analysis-claude-1", held="assigned")
    with pytest.raises(KankanError) as exc:
        transition(project, actor, card, None, new, None, "assign")
    assert exc.value.status == Status.ALREADY_CLAIMED


@pytest.mark.parametrize("crash_at", [None, "v2_transition_after_tx"])
def test_done_keeps_hold_question_integration_and_type_labels(project, fake, monkeypatch, crash_at):
    board = project.cfg.board_id
    keep = [project.cfg.labels["hold"], project.cfg.labels["question"],
            fake.add_label(board, "integration:cms-rework", "purple")["id"],
            fake.add_label(board, "claude-opus55-medium", "orange")["id"]]
    drop = [project.cfg.labels["answer_needed"], project.cfg.labels["error"],
            fake.add_label(board, "Resume 2026-12-07 10:00", "orange")["id"]]
    actor = instance_actor(project, HOLDER)
    raw = add_card(project, fake, "impl")
    for label in keep + drop:
        fake.user_label(raw.id, label)
    card = project.board.card(raw.id, LIVE)
    expect = store(project, held(card, kind="question"))
    state = MemoryState()
    state.record_cause(card.id, project.cfg.labels["answer_needed"], "ask")
    new = released(expect, stage="done", claim_order=None)

    def finish():
        return transition(project, actor, card, expect, new, "kankan: the question is done.", "qdone",
                          clear_kankan_labels=True, state=state)

    if crash_at:
        crash(monkeypatch, crash_at, finish)
        converge_all(project, state=state)
    else:
        assert finish().ref is None
    assert fake.card_list(card.id) == project.cfg.lists["done"]
    assert sorted(fake.state["cards"][card.id]["idLabels"]) == sorted(keep)
    assert project.refs.read(card_ref(card.id)) is None  # deleted once the move is confirmed (workflow T§3.2)
    assert state.label_causes == {}
    assert len(comments_with(fake, card.id, "the question is done")) == 1


@pytest.mark.parametrize("crash_at", [None, "v2_transition_after_tx"])
def test_hold_after_integration_goes_to_done_with_revert_hint(project, fake, monkeypatch, crash_at):
    add_card(project, fake, "done", "older")
    actor = instance_actor(project, "integration-claude-1")
    card = add_card(project, fake, "integration")
    expect = store(project, held(card, stage="integration", holder="integration-claude-1",
                                 integration_branch="cms-rework", label_snapshot=["integration:cms-rework"]))
    merge = "a" * 40
    new = released(expect, stage="done", merge=merge, tested="full", claim_order=None)

    def finish():
        return transition(project, actor, card, expect, new, "kankan: integrated.", "done", pos="top")

    if crash_at:
        crash(monkeypatch, crash_at, finish)
        fake.user_label(card.id, project.cfg.labels["hold"])  # the user's HOLD arrives after the merge
        converge_all(project)
    else:
        fake.user_label(card.id, project.cfg.labels["hold"])
        finish()
    converge_all(project)
    done_cards = [c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["done"]]
    assert min(done_cards, key=lambda c: c["pos"])["id"] == card.id
    [hint] = comments_with(fake, card.id, "HOLD arrived after integration")
    assert f"into `cms-rework`; to undo: `git revert -m 1 {merge}`" in hint
    assert hint.endswith(marker(f"holdlate-{merge}"))
    assert project.cfg.labels["hold"] in fake.state["cards"][card.id]["idLabels"]
    assert project.refs.read(card_ref(card.id)) is None


def test_admin_transition_and_convergence(project, fake, monkeypatch):
    """``resolve --done`` moves a blocked card to ``Integration`` as an admin, under the project lock, with no lease."""
    card = add_card(project, fake, "blocked")
    expect = store(project, Record(card=card.id, short=card.short, stage="blocked", review_cycle=2, test_failures=3,
                                   block={"comment": "c1", "merge": True, "phase": "integration"}))
    new = Record.from_blob(expect.meta).evolve(stage="integration", review_cycle=0, test_failures=0, block=None)
    crash(monkeypatch, "v2_transition_after_tx",
          lambda: transition(project, cards.AdminActor(), card, expect, new, "kankan: merge resolved.", "resolve"))
    assert converge_all(project, actor=cards.AdminActor()) == [cards.Event("moved", card.id)]
    assert fake.card_list(card.id) == project.cfg.lists["integration"]
    assert len(comments_with(fake, card.id, "merge resolved")) == 1
    assert record_of(project, card).target_list is None


def test_failed_move_leaves_the_comment_pending(project, fake, done_card):
    actor, card, expect = done_card
    fake.inject("PUT", f"^/1/cards/{card.id}$", "400")
    result = done(project, actor, card, expect)
    assert not result.moved
    assert fake.card_list(card.id) == project.cfg.lists["impl"]
    assert fake.card_comments(card.id) == []  # posted after the move, by convergence (workflow T§19.2)
    record = record_of(project, card)
    assert record.target_list == project.cfg.lists["review"] and record.pending_comment["text"] == DONE_TEXT
    converge_all(project)
    assert fake.card_list(card.id) == project.cfg.lists["review"]
    assert len(comments_with(fake, card.id, DONE_TEXT)) == 1


def test_card_already_in_its_list_is_not_moved(project, fake):
    """``yield`` leaves the card in its list (workflow T§19.1): no move, the comment is posted, the record confirmed."""
    actor = instance_actor(project, HOLDER)
    card = add_card(project, fake, "impl")
    expect = store(project, held(card))
    result = transition(project, actor, card, expect, released(expect, cause="hold"), "kankan: yielded.", "yield")
    assert kankan_moves(fake, card.id) == [] and result.ref is not None
    assert len(comments_with(fake, card.id, "yielded")) == 1
    assert record_of(project, card).target_list is None


def test_transition_extra_ops_apply_in_the_same_transaction(project, fake, done_card):
    actor, card, expect = done_card
    tip = gitutil.out(project.paths.repo, ["rev-parse", "kankan-agents"])
    with pytest.raises(KankanError) as exc:
        transition(project, actor, card, expect, released(expect, stage="review"), DONE_TEXT, "done",
                   extra_ops=[Integration("kankan-agents", tip, "b" * 40)])
    assert exc.value.status == Status.MAIN_MOVED
    assert project.refs.read(card_ref(card.id)).oid == expect.oid


def test_confirmed_rerun_checks_the_lease_before_recognition(project, fake, done_card):
    actor, card, expect = done_card
    done(project, actor, card, expect)
    assert done(project, actor, card, expect).recognized
    lease_ref(project, instance_ref(HOLDER))
    with pytest.raises(KankanError) as exc:
        done(project, actor, card, expect)
    assert exc.value.status == Status.NOT_OWNER
