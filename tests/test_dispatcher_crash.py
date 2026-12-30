"""Assignment and its crashes (agents technical §6.4, workflow technical §12.1, §12.3): one holder whatever happens
between the assignment's transaction and the instance's start, capacity reserved once, the claim order given in the
transaction and taken back only by ``release_unsent``, overlapping cards, parallel assignments (operations functional
§10 test 11) and the dispatcher's singleton (agents technical §6.1)."""
import fcntl
import os
import threading
import time

import pytest

from kankan import faults, gitutil
from kankan.boardreader import LIVE
from kankan.config import atomic_write_json, read_json
from kankan.refstore import INSTANCE_PREFIX, card_ref, instance_ref
from kankan import (boardsettings, clock, dispatcher, dispatcherstate, globalcommands, instances, instancestate, overlap,
                    usage)
from kankan.errors import KankanError, Status
from kankan.cards import InstanceActor, Record
from kankan.config import save_config
from tests.helpers import bind_project, comments_with, write_settings

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    project.cfg.agents = {"phases": {"analysis": [{"type": "claude-opus55-high", "max": 1}],
                                     "impl": [{"type": CLAUDE, "max": 2}],
                                     "review": [{"type": CODEX, "max": 1}],
                                     "integration": [{"type": CLAUDE, "max": 1}]}}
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


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def instance_names(project):
    return sorted(ref[len(INSTANCE_PREFIX):] for ref in project.refs.list_raw(INSTANCE_PREFIX))


def idle_instance(project, name, agent_type=CLAUDE):
    """A running idle instance: its ref, its lease flock held (by this test) and an idle state."""
    instances.create(project, name, agent_type)
    fd = instances._try_flock(project.paths, name)
    assert fd is not None

    def idle(state):
        state.state = "idle"
        state.launcher_state = "idle"
    instancestate.update_state(project.paths, name, idle)
    return fd


def crash_cycle(project, monkeypatch, actor, start):
    monkeypatch.setenv("KANKAN_FAULT", "v2_dispatch_after_assign_tx")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=start)
    monkeypatch.delenv("KANKAN_FAULT")


def store(project, record):
    oid = project.refs.write_blob(record.to_dict())
    project.refs.create(card_ref(record.card), oid)


def plan_branch(project, short, files):
    repo = project.paths.repo
    branch = f"26kankan-{short}"
    blob = gitutil.out(repo, ["hash-object", "-w", "--stdin"],
                       input="## Affected files\n" + "".join(f"- {name}\n" for name in files))
    tree = gitutil.out(repo, ["mktree"], input=f"100644 blob {blob}\tplan.md\n")
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", "kankan-agents", "-m", "plan"])
    gitutil.out(repo, ["branch", branch, commit])
    return branch


def test_assignment_crash_after_tx_recovered_by_idle_scan(project, fake, monkeypatch):
    """Review focus 1, idle instance: the hint is lost with the dispatcher; the record names the instance with
    `held=assigned`, which the idle launcher's record scan finds; the next cycle assigns nothing twice and counts the
    instance as working, so the capacity is reserved once."""
    fd = idle_instance(project, "impl-claude-1")
    try:
        first = fake.add_card(project.cfg.lists["impl"], "First")["id"]
        second = fake.add_card(project.cfg.lists["impl"], "Second")["id"]
        actor = dispatcher.occupy_lease(project)
        starts = Starts()
        crash_cycle(project, monkeypatch, actor, starts)
        record = record_of(project, first)
        assert (record.holder, record.held, record.holder_type) == ("impl-claude-1", "assigned", CLAUDE)
        assert instancestate.load_state(project.paths, "impl-claude-1").assignment_hint is None  # lost
        assert list(instances.held_records(project, "impl-claude-1")) == [first]  # what the launcher's scan finds
        oid = project.refs.read(card_ref(first)).oid
        report = dispatcher.cycle(project, actor, start=starts)
        assert report.assignments == [] and starts == []
        assert project.refs.read(card_ref(first)).oid == oid
        assert record_of(project, second) is None
        assert report.reasons[second] == f"type {CLAUDE} busy"
        assert instance_names(project) == ["impl-claude-1"]
    finally:
        os.close(fd)


def test_assignment_crash_before_new_instance_start_restarts_it_once(project, fake, monkeypatch):
    """Review focus 1, new instance: the ref was created with `session: null` in the transaction; the next cycle's
    recovery starts that same instance and no other card or instance is added."""
    first = fake.add_card(project.cfg.lists["impl"], "First")["id"]
    second = fake.add_card(project.cfg.lists["impl"], "Second")["id"]
    actor = dispatcher.occupy_lease(project)
    starts = Starts()
    crash_cycle(project, monkeypatch, actor, starts)
    assert starts == []
    assert instance_names(project) == ["impl-claude-1"]
    assert project.refs.read(instance_ref("impl-claude-1")).meta["session"] is None
    report = dispatcher.cycle(project, actor, start=starts)
    assert report.errors == {}
    assert starts == ["impl-claude-1"] and report.restarted == frozenset({"impl-claude-1"})
    assert report.assignments == [] and record_of(project, second) is None
    assert report.reasons[second] == f"type {CLAUDE} busy"
    assert instance_names(project) == ["impl-claude-1"]
    assert record_of(project, first).holder == "impl-claude-1"


def test_crash_after_tx_and_before_start_point(project, fake, monkeypatch):
    """The fault point after the lock: the assignment is written, the start not made; recovery starts it."""
    fake.add_card(project.cfg.lists["impl"], "Card")
    actor = dispatcher.occupy_lease(project)
    starts = Starts()
    monkeypatch.setenv("KANKAN_FAULT", "v2_dispatch_before_start")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=starts)
    monkeypatch.delenv("KANKAN_FAULT")
    assert starts == []
    dispatcher.cycle(project, actor, start=starts)
    assert starts == ["impl-claude-1"]


def test_claim_order_assigned_in_tx_and_cleared_by_release_unsent(project, fake):
    card = fake.add_card(project.cfg.lists["impl"], "Card")["id"]
    actor = dispatcher.occupy_lease(project)
    report = dispatcher.cycle(project, actor, start=Starts())
    [assigned] = report.assignments
    record = record_of(project, card)
    assert (record.claim_order, record.claim_assignment) == (1, assigned.assignment)
    assert read_json(project.paths.kankan_dir / "sequence.json", {}) == {"next": 2}
    lease = InstanceActor("impl-claude-1", project.refs.read(instance_ref("impl-claude-1")).oid)
    assert dispatcher.release_unsent(project, lease, card, assigned.assignment)
    record = record_of(project, card)
    assert (record.holder, record.held, record.claim_order, record.claim_assignment) == (None, None, None, None)
    assert not dispatcher.release_unsent(project, lease, card, assigned.assignment)  # once
    # assigned again: a new order (the counter only grows); activated, a later unsent assignment keeps it
    [again] = dispatcher.cycle(project, actor, start=Starts()).assignments
    assert record_of(project, card).claim_order == 2
    value = project.refs.read(card_ref(card))
    active = Record.from_blob(value.meta).evolve(held="active", session="s")
    assert project.refs.update(card_ref(card), project.refs.write_blob(active.to_dict()), value.oid)
    value = project.refs.read(card_ref(card))
    reassigned = Record.from_blob(value.meta).evolve(holder=again.instance, held="assigned", assignment="b" * 16,
                                                     session=None)
    assert project.refs.update(card_ref(card), project.refs.write_blob(reassigned.to_dict()), value.oid)
    lease = InstanceActor(again.instance, project.refs.read(instance_ref(again.instance)).oid)
    assert dispatcher.release_unsent(project, lease, card, "b" * 16)
    assert record_of(project, card).claim_order == 2


def test_two_overlapping_unstarted_cards_not_both_assigned(project, fake):
    """Workflow T§12.1: the claim order given in the assignment's transaction makes the second overlapping card wait
    in the same cycle, though an instance could take it."""
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 2}, {"type": CODEX, "max": 2}]
    save_config(project.paths, project.cfg)
    impl = project.cfg.lists["impl"]
    first = fake.add_card(impl, "A")
    second = fake.add_card(impl, "B")
    for raw, files in ((first, ["kankan/launcher.py"]), (second, ["kankan/*.py"])):
        store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl",
                              branch=plan_branch(project, raw["shortLink"], files), plan={"path": "plan.md"}))
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert [a.card for a in report.assignments] == [first["id"]]
    assert report.reasons[second["id"]] == f"overlaps {first['shortLink']}"
    assert record_of(project, second["id"]).claim_order is None
    assert len(overlap_comments(fake, second)) == 1


def test_active_overlapping_cards_finish_then_earlier_claim_goes_first(project, fake):
    """Workflow F§15 test 11: two started overlapping cards both back in `Implementation`: the earlier claim goes
    first even below the other; a card without affected files never waits."""
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 2}, {"type": CODEX, "max": 2}]
    save_config(project.paths, project.cfg)
    impl = project.cfg.lists["impl"]
    later = fake.add_card(impl, "Later claim")
    earlier = fake.add_card(impl, "Earlier claim")
    free = fake.add_card(impl, "No files")
    for raw, order in ((earlier, 1), (later, 2)):
        store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", claim_order=order,
                              branch=plan_branch(project, raw["shortLink"], ["kankan/launcher.py"]),
                              plan={"path": "plan.md"}))
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert {a.card for a in report.assignments} == {earlier["id"], free["id"]}
    assert report.reasons[later["id"]] == f"overlaps {earlier['shortLink']}"


@pytest.mark.parametrize("where", ["done", "blocked"])
def test_a_card_waiting_for_an_overlap_is_taken_once_the_earlier_card_leaves(project, fake, where):
    """Workflow F§8, F§15 test 11: card B, above started card A in the lists and overlapping it, waits with
    `overlaps A`; when the user moves A to `Done` (or `Blocked`) its files are freed and B is taken."""
    impl = project.cfg.lists["impl"]
    b = fake.add_card(impl, "B")
    a = fake.add_card(project.cfg.lists["review"], "A")
    store = project.refs
    for raw, files, order in ((a, ["kankan/launcher.py"], 1), (b, ["kankan/*.py"], None)):
        stage = "review" if raw is a else "impl"
        record = Record(card=raw["id"], short=raw["shortLink"], stage=stage, claim_order=order,
                        branch=plan_branch(project, raw["shortLink"], files), plan={"path": "plan.md"},
                        analysis={"step": "complete", "files": {"plan": {"path": "plan.md"}}})
        store.create(card_ref(raw["id"]), store.write_blob(record.to_dict()))
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
    assert b["id"] not in {assignment.card for assignment in report.assignments}
    fake.user_move(a["id"], project.cfg.lists[where])
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert b["id"] in {assignment.card for assignment in report.assignments}


def test_twenty_parallel_assignments_one_succeeds(project, fake):
    """Operations F§10 test 11: twenty assignments of one card at once, one wins; one record, one instance."""
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    actor = dispatcher.occupy_lease(project)
    snap = project.board.snapshot(LIVE)
    ctx = dispatcher.context(project, snap)
    card = snap.cards[raw["id"]]
    agent_type = dispatcher.choose_type(card, "impl", ctx)
    barrier = threading.Barrier(20)
    results = []

    def run():
        barrier.wait()
        results.append(dispatcher.assign(project, card, "impl", agent_type, actor, ctx))
    threads = [threading.Thread(target=run) for _ in range(20)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len([r for r in results if r is not None]) == 1
    assert instance_names(project) == ["impl-claude-1"]
    assert record_of(project, raw["id"]).holder == "impl-claude-1"


def test_second_dispatcher_exits_at_once(project):
    lock = project.paths.kankan_dir / "dispatcher.lock"
    fd = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        started = time.monotonic()
        assert dispatcher.main(str(project.paths.repo)) == 0
        assert time.monotonic() - started < 5
    finally:
        os.close(fd)


def test_a_launchers_shared_probe_does_not_stop_the_dispatcher(project):
    """A launcher probing `dispatcher.lock` shared (login.dispatcher_alive) for a moment never makes the starting
    dispatcher believe another one runs."""
    lock = project.paths.kankan_dir / "dispatcher.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    probe = os.open(lock, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(probe, fcntl.LOCK_SH)
    threading.Timer(0.3, lambda: os.close(probe)).start()
    fd = dispatcher.acquire_singleton(project.paths)
    assert fd is not None
    os.close(fd)


def test_archived_workflow_list_stops_the_dispatcher_with_fatal_exit(project, fake):
    """Workflow T§4.1: an archived workflow list is a configuration error: exit 3 (not restarted) and alert A1."""
    fake.state["lists"][project.cfg.lists["review"]]["closed"] = True
    assert dispatcher.main(str(project.paths.repo)) == dispatcher.FATAL_EXIT
    alerts = [card for card in fake.state["cards"].values() if card["name"] == "Alerts"]
    assert alerts and any("Review" in comment for comment in fake.card_comments(alerts[0]["id"]))


def test_stop_requested_ends_the_dispatcher(project):
    from kankan import dispatcherstate
    dispatcherstate.update(project.paths, lambda state: setattr(state, "stop_requested", True))
    assert dispatcher.main(str(project.paths.repo)) == 0


def test_newer_schema_configuration_stops_the_dispatcher_with_fatal_exit(project, capsys):
    """Review fix 1: `Project.open` refusing a configuration of another version is a fatal start error (exit 3,
    not restarted), not an uncaught error the supervisor would restart."""
    import json
    path = project.paths.kankan_dir / "config.json"
    data = json.loads(path.read_text())
    data["schema"] = 3
    path.write_text(json.dumps(data))
    assert dispatcher.main(str(project.paths.repo)) == dispatcher.FATAL_EXIT
    assert "config_error" in capsys.readouterr().out


def test_board_of_another_version_stops_the_dispatcher_with_a1(project, fake):
    from kankan.config import registry_block, write_registry_block
    board = fake.state["boards"][project.cfg.board_id]
    board["desc"] = write_registry_block(board["desc"], {**registry_block(board["desc"]), "board-version": "3"})
    assert dispatcher.main(str(project.paths.repo)) == dispatcher.FATAL_EXIT
    alerts = [card for card in fake.state["cards"].values() if card["name"] == "Alerts"]
    assert alerts and any("version" in comment for comment in fake.card_comments(alerts[0]["id"]))


def test_fenced_dispatcher_cannot_remove_an_instance(project):
    """Review fix 3: the removal's transaction verifies the dispatcher's lease; a fenced dispatcher removes nothing
    and leaves the instance's files."""
    actor = dispatcher.occupy_lease(project)
    instances.create(project, "impl-claude-1", CLAUDE)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: setattr(state, "state", "idle"))
    state_file = instancestate._path(project.paths, "impl-claude-1")
    dispatcher.occupy_lease(project)  # a newer dispatcher
    assert not dispatcher.remove_instance(project, actor, "impl-claude-1")
    assert project.refs.read(instance_ref("impl-claude-1")) is not None and state_file.exists()


def test_dependency_reads_happen_outside_the_project_lock(project, fake, monkeypatch):
    """Review fix 2: assignment and the unheld steps read the board (snapshots, linked cards) only outside the
    project lock; under it only the live read of the card in question."""
    from kankan import config_io as config
    from kankan.boardreader import BoardReader
    from kankan.cards import Record
    lock = str(project.paths.kankan_dir / "project.lock")
    under_lock = []
    real_snapshot, real_card = BoardReader.snapshot, BoardReader.card
    reading = {}

    def snapshot(self, fresh):
        if lock in config._LOCK_DEPTH:
            under_lock.append("snapshot")
        return real_snapshot(self, fresh)

    def card(self, card_id, fresh):
        if lock in config._LOCK_DEPTH and card_id != reading.get("card"):
            under_lock.append(card_id)
        return real_card(self, card_id, fresh)
    monkeypatch.setattr(BoardReader, "snapshot", snapshot)
    monkeypatch.setattr(BoardReader, "card", card)
    other = fake.add_board("other")
    foreign_list = fake.add_list(other["id"], "Elsewhere")
    foreign = fake.add_card(foreign_list["id"], "Foreign")
    done = fake.add_card(project.cfg.lists["done"], "Done dependency")
    impl = fake.add_card(project.cfg.lists["impl"], "Impl task")
    fake.add_attachment(impl["id"], done["url"])
    complete = fake.add_card(project.cfg.lists["analysis"], "Complete")
    fake.add_attachment(complete["id"], done["url"])
    fake.add_attachment(complete["id"], foreign["url"])
    store(project, Record(card=complete["id"], short=complete["shortLink"], stage="analysis",
                          analysis={"step": "complete", "selected": {}, "files": {}}))
    def own(fn):
        def wrapped(project, card, *args, **kwargs):
            reading["card"] = card.id
            try:
                return fn(project, card, *args, **kwargs)
            finally:
                reading.pop("card", None)
        return wrapped
    monkeypatch.setattr(dispatcher, "assign", own(dispatcher.assign))
    from kankan import unheld
    for method in ("_completions", "_approvals", "_question_analysis", "_question_impl"):
        original = getattr(unheld.Unheld, method)

        def bound(self, card, *args, _original=original):
            reading["card"] = card.id
            try:
                return _original(self, card, *args)
            finally:
                reading.pop("card", None)
        monkeypatch.setattr(unheld.Unheld, method, bound)
    from kankan import fastpoll_titles
    real_mutate = fastpoll_titles.mutate_workflow_title

    def mutate(project, card_id, *args, **kwargs):
        reading["card"] = card_id
        try:
            return real_mutate(project, card_id, *args, **kwargs)
        finally:
            reading.pop("card", None)
    monkeypatch.setattr(fastpoll_titles, "mutate_workflow_title", mutate)
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert impl["id"] in {a.card for a in report.assignments}
    assert under_lock == []


def test_later_cycle_refuses_a_live_registry_takeover_with_warm_cache(project, fake, monkeypatch):
    from kankan.config import registry_block, write_registry_block
    from kankan.errors import KankanError, Status

    actor = dispatcher.occupy_lease(project)
    dispatcher.cycle(project, actor, start=lambda *args: False)
    project.board.snapshot(LIVE)
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    board = fake.state["boards"][project.cfg.board_id]
    block = registry_block(board["desc"])
    board["desc"] = write_registry_block(board["desc"], {**block, "registry-id": "different-registry"})
    with pytest.raises(KankanError) as err:
        dispatcher.cycle(project, actor, start=lambda *args: False)
    assert err.value.status == Status.CONFIG_ERROR and err.value.data["board_registry"] == "different-registry"


def overlap_card(project, fake, name, files, order=None):
    stage = "review" if order is not None else "impl"
    raw = fake.add_card(project.cfg.lists[stage], name)
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage=stage, claim_order=order,
                          branch=plan_branch(project, raw["shortLink"], files), plan={"path": "plan.md"}))
    return raw


def overlap_comments(fake, raw):
    return comments_with(fake, raw["id"], "this card waits for")


def commit_version_fixture(project):
    repo = project.paths.repo
    branch = project.cfg.integration_branch
    blob = gitutil.out(repo, ["hash-object", "-w", "--stdin"], input="0.2.39\n")
    subdir = gitutil.out(repo, ["mktree"], input=f"100644 blob {blob}\tVERSION\n")
    tree = gitutil.out(repo, ["mktree"], input=f"040000 tree {subdir}\tkankan\n")
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", branch, "-m", "Fixture version"])
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", commit])


def test_overlap_comment_names_the_blocker_once_and_clears_state(project, fake):
    commit_version_fixture(project)
    a = overlap_card(project, fake, "Earlier task", ["kankan/trello.py", "kankan/VERSION"], order=1)
    b = overlap_card(project, fake, "Waiting task", ["kankan/VERSION", "kankan/trello.py"])
    actor = dispatcher.occupy_lease(project)

    for _ in range(4):
        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
    comment, = overlap_comments(fake, b)
    assert f"https://trello.com/c/{a['shortLink']}" in comment
    assert comment.split("\n\n`kankan:")[0] == (
        f"kankan: this card waits for https://trello.com/c/{a['shortLink']} (Earlier task), started earlier, because "
        "both change `kankan/trello.py`. It will be taken once that card is put on `HOLD`, reaches Done or Blocked "
        "or leaves the workflow, or when the affected files of either plan no longer overlap. "
        "To proceed despite the overlap, tick `skip affected files check` in `Workflow` "
        "(add the item first if it is missing).")
    assert dispatcherstate.load(project.paths).overlap_reported[b["id"]] == a["shortLink"]

    fake.user_move(a["id"], project.cfg.lists["done"])
    report = dispatcher.cycle(project, actor, start=Starts())
    assert b["id"] in {assignment.card for assignment in report.assignments}
    assert b["id"] not in dispatcherstate.load(project.paths).overlap_reported
    assert overlap_comments(fake, b) == [comment]


def test_overlap_comments_follow_the_blocker_and_skip_repeated_waits(project, fake):
    files = [f"src/{i}.py" for i in range(12)]
    a = overlap_card(project, fake, "First blocker", files, order=1)
    d = overlap_card(project, fake, "Second blocker", files, order=2)
    c = overlap_card(project, fake, "Waiting task", files)
    hold = project.cfg.labels["hold"]
    fake.user_label(c["id"], hold)
    actor = dispatcher.occupy_lease(project)

    dispatcher.cycle(project, actor, start=Starts())
    assert not overlap_comments(fake, c)
    fake.user_label(c["id"], hold, add=False)
    dispatcher.cycle(project, actor, start=Starts())
    first, = overlap_comments(fake, c)
    assert a["shortLink"] in first
    assert all(f"`{file}`" in first for file in files[:10])
    assert files[10] not in first and "and 2 more" in first

    fake.user_label(c["id"], hold)
    dispatcher.cycle(project, actor, start=Starts())
    fake.user_label(c["id"], hold, add=False)
    dispatcher.cycle(project, actor, start=Starts())
    assert overlap_comments(fake, c) == [first]
    fake.user_move(a["id"], project.cfg.lists["blocked"])
    dispatcher.cycle(project, actor, start=Starts())
    first_comment, second_comment = overlap_comments(fake, c)
    assert first_comment == first
    assert d["shortLink"] in second_comment


def test_overlap_comment_omits_the_title_when_the_blocker_is_missing(project, fake):
    b = fake.add_card(project.cfg.lists["impl"], "Waiting task")
    cycle = dispatcher.Cycle(project, dispatcher.occupy_lease(project), Starts(), None)
    cycle.report.waits[b["id"]] = overlap.Wait("missing1", "missing-card", ("src/shared.py",))
    dispatcher._overlap_reports(cycle)
    comment, = overlap_comments(fake, b)
    assert "waits for https://trello.com/c/missing1, started earlier" in comment


def context_overlaps(project):
    return dispatcher.context(project, project.board.snapshot(LIVE)).overlaps


def hold_holder(project, raw, files, order, stage="impl"):
    """A started card whose record is held, active, by ``impl-claude-1``; no files means no plan."""
    branch = plan_branch(project, raw["shortLink"], files) if files else None
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage=stage, claim_order=order, branch=branch,
                          plan={"path": "plan.md"} if files else None, holder="impl-claude-1", held="active",
                          holder_type=CLAUDE, assignment="a" * 16, session="s"))


@pytest.mark.parametrize("where", ["impl", "analysis", "review", "integration", "normalization"])
def test_a_card_on_hold_frees_its_files_until_hold_is_removed(project, fake, where):
    """Hold-overlap F§6 tests 1, 2 and 7: a started card on `HOLD`, in any workflow list, blocks no other card."""
    hold = project.cfg.labels["hold"]
    a = fake.add_card(project.cfg.lists[where], "A")
    b = fake.add_card(project.cfg.lists["impl"], "B")
    for raw, order in ((a, 1), (b, None)):
        stage = "impl" if raw is b or where == "normalization" else where
        store(project, Record(card=raw["id"], short=raw["shortLink"], stage=stage, claim_order=order,
                              branch=plan_branch(project, raw["shortLink"], ["kankan/launcher.py"]),
                              plan={"path": "plan.md"}))
    before = record_of(project, a["id"]).to_dict()

    assert context_overlaps(project)[b["id"]].short_link == a["shortLink"]
    fake.user_label(a["id"], hold)
    assert context_overlaps(project) == {}
    fake.user_label(a["id"], hold, add=False)
    assert context_overlaps(project)[b["id"]].short_link == a["shortLink"]
    assert record_of(project, a["id"]).to_dict() == before

    fake.user_label(a["id"], hold)
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert [assignment.card for assignment in report.assignments] == [b["id"]]
    after = record_of(project, a["id"])
    if where == "normalization":
        from kankan import normalization_reset
        assert after is None
        reset = normalization_reset.read(project.refs, a["id"])
        assert reset is not None and reset[0].operation is not None
        assert reset[0].operation.stage == "setting_up"
    else:
        assert report.reasons[a["id"]] == "hold"
        assert (after.branch, after.plan, after.claim_order) == (before["branch"], before["plan"], 1)


def test_a_suspending_card_on_hold_blocks_no_other(project, fake):
    """Hold-overlap F§6 test 3: the label counts even while the holder's agent has not given the card back."""
    fd = idle_instance(project, "impl-claude-1")
    try:
        a = fake.add_card(project.cfg.lists["impl"], "A")
        b = fake.add_card(project.cfg.lists["impl"], "B")
        hold_holder(project, a, ["kankan/launcher.py"], 1)
        store(project, Record(card=b["id"], short=b["shortLink"], stage="impl",
                              branch=plan_branch(project, b["shortLink"], ["kankan/launcher.py"]),
                              plan={"path": "plan.md"}))
        actor = dispatcher.occupy_lease(project)
        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"

        fake.user_label(a["id"], project.cfg.labels["hold"])
        report = dispatcher.cycle(project, actor, start=Starts())
        assert [assignment.card for assignment in report.assignments] == [b["id"]]
        assert record_of(project, b["id"]).claim_order == 2
        record = record_of(project, a["id"])
        assert (record.holder, record.held, record.claim_order) == ("impl-claude-1", "active", 1)
    finally:
        os.close(fd)


def test_with_the_earliest_blocker_on_hold_the_next_one_is_named(project, fake):
    """Hold-overlap F§6 test 4."""
    a = overlap_card(project, fake, "First blocker", ["src/shared.py"], order=1)
    d = overlap_card(project, fake, "Second blocker", ["src/shared.py"], order=2)
    b = overlap_card(project, fake, "Waiting task", ["src/shared.py"])
    assert context_overlaps(project)[b["id"]].short_link == a["shortLink"]

    fake.user_label(a["id"], project.cfg.labels["hold"])
    report = dispatcher.cycle(project, dispatcher.occupy_lease(project), start=Starts())
    assert report.reasons[b["id"]] == f"overlaps {d['shortLink']}"
    comment, = overlap_comments(fake, b)
    assert d["shortLink"] in comment and a["shortLink"] not in comment


def test_a_wait_that_returns_after_hold_gets_no_second_comment(project, fake):
    """Hold-overlap F§6 test 5: no implementer is free, so B stays unassigned."""
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 1}]
    save_config(project.paths, project.cfg)
    hold = project.cfg.labels["hold"]
    fd = idle_instance(project, "impl-claude-1")
    try:
        busy = fake.add_card(project.cfg.lists["impl"], "Busy")
        hold_holder(project, busy, [], 3)
        a = overlap_card(project, fake, "Earlier task", ["src/shared.py"], order=1)
        b = overlap_card(project, fake, "Waiting task", ["src/shared.py"])
        actor = dispatcher.occupy_lease(project)

        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
        comment, = overlap_comments(fake, b)

        fake.user_label(a["id"], hold)
        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == "max reached"
        assert b["id"] not in dispatcherstate.load(project.paths).overlap_reported

        fake.user_label(a["id"], hold, add=False)
        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
        assert overlap_comments(fake, b) == [comment]
    finally:
        os.close(fd)


@pytest.mark.parametrize("filename, setting, value, waits", [
    ("kankan/VERSION", "overlap_small_bytes", "100", False),
    ("kankan/VERSION", "overlap_small_bytes", "0", True),
    ("kankan/new_small.py", "overlap_small_bytes", "100", True),
    ("docs/user-manual.md", "overlap_ignore", "docs/**", False),
    ("**/*.md", "overlap_ignore", "docs/**", True),
])
def test_overlap_exclusions_apply_to_dispatch_and_comments(project, fake, filename, setting, value, waits):
    commit_version_fixture(project)
    write_settings(project.main_checkout, {setting: value})
    a = overlap_card(project, fake, "Earlier task", [filename, "docs/a.txt"], order=1)
    b = overlap_card(project, fake, "Waiting task", [filename, "kankan/cli.py"])
    actor = dispatcher.occupy_lease(project)
    report = dispatcher.cycle(project, actor, start=Starts())

    if waits:
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
        comment, = overlap_comments(fake, b)
        assert f"`{filename}`" in comment
        write_settings(project.main_checkout, {"overlap_ignore": "**"})
        report = dispatcher.cycle(project, actor, start=Starts())
        assert b["id"] in {assignment.card for assignment in report.assignments}
        assert overlap_comments(fake, b) == [comment]
    else:
        assert b["id"] in {assignment.card for assignment in report.assignments}
        assert not overlap_comments(fake, b)


def test_failed_overlap_comment_is_retried(project, fake, monkeypatch):
    overlap_card(project, fake, "Earlier task", ["src/shared.py"], order=1)
    b = overlap_card(project, fake, "Waiting task", ["src/shared.py"])
    actor = dispatcher.occupy_lease(project)
    original = project.trello.comment_once
    logs = []
    log = project.log

    def capture(event, **fields):
        logs.append((event, fields))
        log(event, **fields)

    def fail_overlap(card_id, text, op_id):
        if op_id.startswith("overlap-"):
            raise KankanError(Status.NETWORK_ERROR, "fixture comment failure")
        return original(card_id, text, op_id)

    monkeypatch.setattr(project, "log", capture)
    with monkeypatch.context() as patch:
        patch.setattr(project.trello, "comment_once", fail_overlap)
        dispatcher.cycle(project, actor, start=Starts())
    assert ("overlap_comment_failed", {"card": b["id"], "error": "fixture comment failure"}) in logs
    assert b["id"] not in dispatcherstate.load(project.paths).overlap_reported
    assert not overlap_comments(fake, b)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(overlap_comments(fake, b)) == 1


# ---------------------------------------------------------------------- dependency comment journal (T§3)

def dependency_comments(fake, raw):
    return comments_with(fake, raw["id"], "waiting for dependencies")


def waiting_on(project, fake, count=1):
    blockers = [fake.add_card(project.cfg.lists["review"], f"Blocker {n}") for n in range(count)]
    raw = fake.add_card(project.cfg.lists["impl"], "Waiting task")
    for blocker in blockers:
        fake.add_attachment(raw["id"], blocker["url"])
    return raw, blockers


def test_crash_after_the_post_recovers_by_marker_without_a_second_comment(project, fake, monkeypatch):
    raw, _ = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    monkeypatch.setenv("KANKAN_FAULT", "dependency_after_part_post")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=Starts())
    monkeypatch.delenv("KANKAN_FAULT")
    journal = dispatcherstate.load(project.paths).dependency_waits[raw["id"]]
    assert journal["pending"]["posted"] == 0 and journal["signature"] is None  # journaled before the POST
    assert len(dependency_comments(fake, raw)) == 1
    dispatcher.cycle(project, actor, start=Starts())
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == 1
    journal = dispatcherstate.load(project.paths).dependency_waits[raw["id"]]
    assert journal["pending"] is None and journal["signature"]


def test_a_stop_between_a_reserve_comment_and_its_record_posts_no_second_one(project, fake, monkeypatch):
    """usage-reserve T§9: the next cycle finds the comment by its operation ID."""
    at = clock.now().timestamp()
    adapter = boardsettings.adapters_for(project)["claude"]
    window = {"name": "5h", "used": 85, "resets_at": int(at) + 7200}
    usage._store(usage.cache_key(adapter), {"short": window, "week": None, "at": at, "tried_at": at, "error": None})
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": {}, "reserves": ["claude"]})
    raw = fake.add_card(project.cfg.lists["impl"], "Waiting task")
    actor = dispatcher.occupy_lease(project)
    monkeypatch.setenv("KANKAN_FAULT", "reserve_after_post")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=Starts())
    monkeypatch.delenv("KANKAN_FAULT")
    assert dispatcherstate.load(project.paths).reserve_reported[raw["id"]]["posted"] is False
    dispatcher.cycle(project, actor, start=Starts())
    dispatcher.cycle(project, actor, start=Starts())
    assert len(comments_with(fake, raw["id"], "usage allowance is reserved")) == 1
    assert dispatcherstate.load(project.paths).reserve_reported[raw["id"]]["posted"] is True


def test_a_failed_post_is_retried_with_the_same_operation(project, fake, monkeypatch):
    raw, _ = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    real = type(project.trello).comment_once
    calls = []

    def failing(self, card_id, text, op_id):
        calls.append(op_id)
        raise KankanError(Status.NETWORK_ERROR, "down")
    monkeypatch.setattr(type(project.trello), "comment_once", failing)
    dispatcher.cycle(project, actor, start=Starts())
    pending = dispatcherstate.load(project.paths).dependency_waits[raw["id"]]["pending"]
    assert pending["posted"] == 0 and not dependency_comments(fake, raw)
    monkeypatch.setattr(type(project.trello), "comment_once", real)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == 1
    assert dispatcherstate.load(project.paths).dependency_waits[raw["id"]]["pending"] is None
    assert calls == [f"dep-{pending['op']}-1"]


@pytest.mark.parametrize("failed_replacement", [False, True])
def test_a_delivered_but_unacknowledged_publication_can_be_superseded(project, fake, monkeypatch, failed_replacement):
    raw, (first,) = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    dispatcher.cycle(project, actor, start=Starts())
    second = fake.add_card(project.cfg.lists["blocked"], "Temporary blocker")
    attachment = fake.add_attachment(raw["id"], second["url"])
    monkeypatch.setenv("KANKAN_FAULT", "dependency_after_part_post")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=Starts())
    monkeypatch.delenv("KANKAN_FAULT")
    fake.remove_attachment(raw["id"], attachment["id"])
    if failed_replacement:
        third = fake.add_card(project.cfg.lists["blocked"], "Replacement blocker")
        replacement = fake.add_attachment(raw["id"], third["url"])
        original_post = type(project.trello).comment_once

        def fail_replacement(self, card_id, text, op_id):
            if card_id == raw["id"]:
                raise KankanError(Status.NETWORK_ERROR, "replacement could not be posted")
            return original_post(self, card_id, text, op_id)

        monkeypatch.setattr(type(project.trello), "comment_once", fail_replacement)
        dispatcher.cycle(project, actor, start=Starts())
        assert len(dependency_comments(fake, raw)) == 2
        fake.remove_attachment(raw["id"], replacement["id"])
        monkeypatch.setattr(type(project.trello), "comment_once", original_post)
    dispatcher.cycle(project, actor, start=Starts())
    original, changed, restored = dependency_comments(fake, raw)
    assert first["shortLink"] in original and second["shortLink"] in changed
    assert first["shortLink"] in restored and second["shortLink"] not in restored
    assert original != restored  # a new marker for the restored result


def test_a_multipart_comment_resumes_without_repeating_acknowledged_parts(project, fake, monkeypatch):
    from kankan import trello
    monkeypatch.setattr(trello, "COMMENT_MAX", 600)
    raw, blockers = waiting_on(project, fake, count=12)
    actor = dispatcher.occupy_lease(project)
    monkeypatch.setenv("KANKAN_FAULT", "dependency_after_part_post")
    with pytest.raises(faults.SimulatedCrash):
        dispatcher.cycle(project, actor, start=Starts())
    monkeypatch.delenv("KANKAN_FAULT")
    pending = dispatcherstate.load(project.paths).dependency_waits[raw["id"]]["pending"]
    assert len(pending["parts"]) > 1 and pending["posted"] == 0 and len(dependency_comments(fake, raw)) == 1
    dispatcher.cycle(project, actor, start=Starts())
    posted = dependency_comments(fake, raw)
    assert len(posted) == len(pending["parts"])
    assert all(blocker["shortLink"] in "\n".join(posted) for blocker in blockers)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == len(pending["parts"])


def test_a_card_that_moved_before_the_publication_is_not_commented(project, fake, monkeypatch):
    raw, _ = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    real = dispatcher._dependency_unchanged
    monkeypatch.setattr(dispatcher, "_dependency_unchanged", lambda cycle, wait: False)
    dispatcher.cycle(project, actor, start=Starts())
    assert not dependency_comments(fake, raw)
    assert raw["id"] not in dispatcherstate.load(project.paths).dependency_waits  # nothing journaled
    monkeypatch.setattr(dispatcher, "_dependency_unchanged", real)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == 1


def test_a_pending_dependency_target_alone_never_clears_the_journal(project, fake, monkeypatch):
    raw, (blocker,) = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == 1
    fake.user_archive(blocker["id"])  # removes the target from the open snapshot
    from kankan.boardreader import BoardReader
    real = BoardReader.card

    def flaky(self, card_id, fresh):
        if card_id == blocker["shortLink"] or card_id == blocker["id"]:
            raise KankanError(Status.NETWORK_ERROR, "timeout")
        return real(self, card_id, fresh)
    monkeypatch.setattr(BoardReader, "card", flaky)
    monkeypatch.setattr(dispatcher, "_dependency_unchanged", lambda cycle, wait: True)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert report.dependency_watch.gated[raw["id"]].status.targets[0].state == "pending"
    assert raw["id"] in dispatcherstate.load(project.paths).dependency_waits
    assert len(dependency_comments(fake, raw)) == 1


def test_stale_clear_observation_keeps_the_wait_journal(project, fake, monkeypatch):
    cfg = project.cfg
    raw, (blocker,) = waiting_on(project, fake)
    actor = dispatcher.occupy_lease(project)
    dispatcher.cycle(project, actor, start=Starts())
    fake.user_label(raw["id"], cfg.labels["hold"])
    fake.user_move(blocker["id"], cfg.lists["done"])
    new = fake.add_card(cfg.lists["blocked"], "New blocker")
    attachments = []

    def report_with_attachment_edit(cycle):
        attachments.append(fake.add_attachment(raw["id"], new["url"]))
        dispatcher._dependency_reports(cycle)

    steps = dispatcher.STEPS
    monkeypatch.setattr(dispatcher, "STEPS", [(name, report_with_attachment_edit if name == "dependency_reports" else step)
                                              for name, step in steps])
    dispatcher.cycle(project, actor, start=Starts())
    assert raw["id"] in dispatcherstate.load(project.paths).dependency_waits
    monkeypatch.setattr(dispatcher, "STEPS", steps)
    fake.remove_attachment(raw["id"], attachments[0]["id"])
    fake.user_move(blocker["id"], cfg.lists["review"])
    fake.user_label(raw["id"], cfg.labels["hold"], add=False)
    dispatcher.cycle(project, actor, start=Starts())
    assert len(dependency_comments(fake, raw)) == 1


def test_assignment_is_skipped_when_the_card_input_changes_under_the_lock(project, fake, monkeypatch):
    cfg = project.cfg
    done = fake.add_card(cfg.lists["done"], "Done")
    blocker = fake.add_card(cfg.lists["review"], "Blocker")
    raw = fake.add_card(cfg.lists["impl"], "Task")
    fake.add_attachment(raw["id"], done["url"])
    actor = dispatcher.occupy_lease(project)
    original_card = type(project.board).card
    state = {"n": 0}

    def card(self, card_id, fresh):
        result = original_card(self, card_id, fresh)
        if card_id == raw["id"] and fresh is LIVE:
            state["n"] += 1
            if state["n"] == 1:
                fake.add_attachment(raw["id"], blocker["url"])  # after the pre-lock read, before the lock read
        return result
    monkeypatch.setattr(type(project.board), "card", card)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert state["n"] >= 1 and raw["id"] not in {assignment.card for assignment in report.assignments}


def skip_affected_item(project, fake, card, checked=True):
    from kankan import checklists
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.WORKFLOW,
                            [("skip affected files check", checked)])
    return next(item["id"] for checklist in fake.state["checklists"].values()
                if checklist["idCard"] == card["id"] for item in checklist["checkItems"]
                if item["name"] == "skip affected files check")


def test_skip_affected_files_check_added_and_ticked_claims_waiting_card(project, fake):
    a = overlap_card(project, fake, "Earlier", ["src/shared.py"], order=1)
    b = overlap_card(project, fake, "Waiting", ["src/shared.py"])
    actor = dispatcher.occupy_lease(project)
    for _ in range(2):
        report = dispatcher.cycle(project, actor, start=Starts())
        assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
    comment, = overlap_comments(fake, b)
    assert "tick `skip affected files check` in `Workflow` (add the item first if it is missing)" in comment
    assert dispatcherstate.load(project.paths).overlap_reported[b["id"]] == a["shortLink"]
    skip_affected_item(project, fake, b)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert b["id"] in {assignment.card for assignment in report.assignments}
    assert b["id"] not in report.reasons
    assert b["id"] not in dispatcherstate.load(project.paths).overlap_reported
    assert overlap_comments(fake, b) == [comment]
    assert fake.state["cards"][a["id"]]["idList"] == project.cfg.lists["review"]


def test_skip_affected_files_check_default_yes_and_live_untick(project, fake, monkeypatch):
    write_settings(project.main_checkout, {"workflow.skip-affected-files-check": "yes"})
    a = overlap_card(project, fake, "Earlier", ["src/shared.py"], order=1)
    b = overlap_card(project, fake, "Default yes", ["src/shared.py"])
    actor = dispatcher.occupy_lease(project)
    report = dispatcher.cycle(project, actor, start=Starts())
    assigned = next(assignment for assignment in report.assignments if assignment.card == b["id"])
    lease = InstanceActor(assigned.instance, project.refs.read(instance_ref(assigned.instance)).oid)
    assert dispatcher.release_unsent(project, lease, b["id"], assigned.assignment)
    fake.user_move(b["id"], project.cfg.lists["done"])
    c = overlap_card(project, fake, "Live untick", ["src/shared.py"])
    item = skip_affected_item(project, fake, c)
    real_assign = dispatcher.assign
    unticked = []

    def untick_before_assign(project, card, *args, **kwargs):
        if card.id == c["id"]:
            unticked.append(card.id)
            fake.user_tick_check_item(c["id"], item, False)
        return real_assign(project, card, *args, **kwargs)

    monkeypatch.setattr(dispatcher, "assign", untick_before_assign)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert c["id"] not in {assignment.card for assignment in report.assignments}
    assert record_of(project, c["id"]).holder is None
    assert unticked == [c["id"]]
    report = dispatcher.cycle(project, actor, start=Starts())
    assert report.reasons[c["id"]] == f"overlaps {a['shortLink']}"


def test_skip_affected_files_check_respects_dependency_then_waits_after_untick(project, fake):
    a = overlap_card(project, fake, "Earlier", ["src/shared.py"], order=1)
    b = overlap_card(project, fake, "Waiting", ["src/shared.py"])
    dependency = fake.add_card(project.cfg.lists["review"], "Dependency")
    fake.add_attachment(b["id"], dependency["url"])
    item = skip_affected_item(project, fake, b)
    actor = dispatcher.occupy_lease(project)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert b["id"] in report.reasons and "depend" in report.reasons[b["id"]].lower()
    assert not overlap_comments(fake, b)
    fake.user_tick_check_item(b["id"], item, False)
    fake.user_move(dependency["id"], project.cfg.lists["done"])
    report = dispatcher.cycle(project, actor, start=Starts())
    assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
    assert len(overlap_comments(fake, b)) == 1


def test_skip_affected_files_check_ticked_in_place_claims_waiting_card(project, fake):
    a = overlap_card(project, fake, "Earlier", ["src/shared.py"], order=1)
    b = overlap_card(project, fake, "Waiting", ["src/shared.py"])
    item = skip_affected_item(project, fake, b, checked=False)
    actor = dispatcher.occupy_lease(project)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert report.reasons[b["id"]] == f"overlaps {a['shortLink']}"
    fake.user_tick_check_item(b["id"], item, True)
    report = dispatcher.cycle(project, actor, start=Starts())
    assert b["id"] in {assignment.card for assignment in report.assignments}
    assert b["id"] not in report.reasons
    assert b["id"] not in dispatcherstate.load(project.paths).overlap_reported
    assert fake.state["cards"][a["id"]]["idList"] == project.cfg.lists["review"]
