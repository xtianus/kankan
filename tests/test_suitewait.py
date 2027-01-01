"""The launcher's side of a full test run (suite warden T§7, T§8): state `waiting_tests`, the prompts that resume the
agent, the comment and the item `Stop test suite`, capacity and endings. In process with a fake tmux, virtual time and
ticket records written directly instead of runners."""
from __future__ import annotations

import time
from pathlib import Path
from typing import Any, Optional

import pytest

from kankan import (boardsettings, checklists, clock, diag, instancestate, messages, prefix, suitewait, suitewarden,
                    workflow)
from kankan.boardreader import LIVE
from kankan.config import atomic_write_json, save_config
from tests.helpers import bind_project
from tests.agent_helpers import CODEX
from tests.launcher_fakes import make_launcher, release, run_steps
from tests.test_launcher_resume import CLAUDE, PROMPT, record_of, reserve

COUNT = [0]


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=60, suite_warden=True)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    monkeypatch.setattr(suitewarden, "END_SECONDS", 0.1)
    monkeypatch.setattr(suitewarden, "START_LOST_SECONDS", 1e9)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launcher(project, fake):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    launcher = make_launcher(project, "impl-claude-1")
    launcher.fresh_agent = True
    reserve(project, card, launcher.instance, "a" * 16)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    run_steps(launcher, 4)
    assert launcher.state == "working"
    launcher.tmux.on_paste = None
    launcher.tmux.pastes.clear()
    yield launcher
    release(project, launcher)


def ticket(project, launcher, state: str = "waiting", wait: float = 600, **fields: Any) -> Path:
    COUNT[0] += 1
    name = f"T-{COUNT[0]:04x}"
    directory = suitewarden.ticket_dir(project.paths, name)
    directory.mkdir(parents=True)
    task = launcher.held_task
    record = {
        "id": name, "kind": "run", "instance": launcher.instance, "session": launcher.held_lease.session,
        "assignment": task.get("assignment"), "task_id": str(task["id"]), "card": task["card"],
        "short": task["short"], "integration_branch": None, "integration_tip": None, "command": "true",
        "worktree": task["worktree"], "head": "0" * 40, "tree": "0" * 40, "turn_folder": str(directory),
        "create_folder": True, "longest_turn": 7200, "limit": 100, "expected": 30, "state": state, "reason": None,
        "warnings": [], "exit_code": None, "seconds": None, "submitted_at": time.time() + COUNT[0] * 1e-3,
        "started_at": None, "ended_at": None, "changed_files": [],
        "estimate": {"at": time.time(), "position": 2, "wait_seconds": 60, "end_seconds": 90}, "runner": None,
        "suite": None, "shared": None, "stop": None, "wait": {"until": time.time() + wait, "automatic": False},
        "notified": False, "used": False, "board": {}, **fields}
    atomic_write_json(directory / "ticket.json", record)
    return directory


def read(directory: Path) -> dict[str, Any]:
    record = suitewarden.read_ticket(directory)
    assert record is not None
    return record


def finish(directory: Path, state: str = "passed", **fields: Any) -> None:
    fields = {"exit_code": 0, "seconds": 12, **fields}
    suitewarden.change_ticket(directory, lambda r: r.update(state=state, ended_at=time.time(), **fields) is None)


def enter(launcher) -> None:
    launcher.tmux.show("ready")
    launcher.handle_signal({"kind": "waitingtests", "task_id": launcher.held_task["id"]})


def card_of(project, launcher):
    return project.board.card(launcher.held_task["card"], LIVE)


def stop_items(project, launcher) -> list[Any]:
    return [i for i in checklists.items(card_of(project, launcher), checklists.USER_COMMANDS)
            if i.name == checklists.STOP_TEST_SUITE]


def suite_comments(fake, card_id: str) -> list[str]:
    return [text for text in fake.card_comments(card_id) if "run `T-" in text]


def pasted(launcher, steps: int = 6) -> str:
    launcher.tmux.show("ready")
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    run_steps(launcher, steps)
    return "\n".join(launcher.tmux.pastes)


def test_waiting_shows_prefix_item_and_comment(project, fake, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    card_id = launcher.held_task["card"]
    assert launcher.state == "waiting_tests" and launcher.derived() == "waitingtests"
    assert fake.state["cards"][card_id]["name"].startswith(prefix.PREFIXES["waitingtests"])
    assert [i.state for i in stop_items(project, launcher)] == ["incomplete"]
    (comment,) = suite_comments(fake, card_id)
    assert "position 2" in comment
    assert launcher.load().state == "waitingtests"
    run_steps(launcher, 8)
    assert launcher.state == "waiting_tests" and launcher.tmux.pastes == []
    assert read(directory)["board"]["item_id"]


@pytest.mark.parametrize("state,kind,expected", [
    ("passed", "run", messages.SUITE_PROMPT_NEXT),
    ("failed", "run", messages.SUITE_PROMPT_NEXT),
    ("timeout", "run", messages.SUITE_PROMPT_NEXT),
    ("not_run", "run", messages.SUITE_PROMPT_NEXT_NOT_RUN),
    ("crashed", "run", messages.SUITE_PROMPT_NEXT_NOT_RUN),
    ("cancelled", "run", messages.SUITE_PROMPT_NEXT_NOT_RUN),
    ("stopped", "run", messages.SUITE_PROMPT_NEXT_STOPPED),
    ("passed", "verification", messages.SUITE_PROMPT_NEXT_VERIFICATION),
    ("not_run", "verification", messages.SUITE_PROMPT_NEXT_SYNC),
])
def test_result_prompt(project, fake, launcher, state, kind, expected):
    directory = ticket(project, launcher, kind=kind)
    enter(launcher)
    finish(directory, state, reason="because")
    text = pasted(launcher)
    assert launcher.state == "working" and expected in text and read(directory)["id"] in text
    assert read(directory)["notified"]
    assert stop_items(project, launcher) == []
    assert len(suite_comments(fake, launcher.held_task["card"])) == 1
    assert read(directory)["board"]["settled"]


def test_finished_at_entry_resumes_at_once(project, launcher):
    directory = ticket(project, launcher, state="passed", ended_at=time.time(), exit_code=0, seconds=3)
    enter(launcher)
    assert launcher.state == "working"
    assert messages.SUITE_PROMPT_NEXT in pasted(launcher) and read(directory)["notified"]


def test_time_over(project, launcher):
    directory = ticket(project, launcher, wait=0.01)
    enter(launcher)
    time.sleep(0.02)
    text = pasted(launcher)
    assert "kankan suite wait --timeout" in text and launcher.state == "working"
    assert read(directory)["wait"] is None and not read(directory)["notified"]


def test_two_waits_recreate_the_item_and_keep_one_comment_per_ticket(project, fake, launcher):
    directory = ticket(project, launcher, wait=0.01)
    enter(launcher)
    first = read(directory)["board"]["item_id"]
    time.sleep(0.02)
    pasted(launcher)
    assert stop_items(project, launcher) == []
    suitewarden.begin_wait(directory, 600)
    enter(launcher)
    second = read(directory)["board"]["item_id"]
    assert second and second != first and len(stop_items(project, launcher)) == 1
    assert len(suite_comments(fake, launcher.held_task["card"])) == 1
    finish(directory, "failed", exit_code=3)
    pasted(launcher)
    (comment,) = suite_comments(fake, launcher.held_task["card"])
    assert "exit code 3" in comment


def test_tick_stops_and_deleted_item_stops_nothing(project, fake, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    (item,) = stop_items(project, launcher)
    card_id = launcher.held_task["card"]
    checklist = card_of(project, launcher).checklists[0]
    project.trello.delete_check_item(checklist.id, item.id, card_id=card_id)
    run_steps(launcher, 12)
    assert read(directory)["stop"] is None and read(directory)["board"]["item_gone"]
    assert stop_items(project, launcher) == []
    # the next wait makes a new item; a tick then asks the runner to stop
    finish(directory)
    pasted(launcher)
    directory = ticket(project, launcher)
    enter(launcher)
    (item,) = stop_items(project, launcher)
    project.trello.set_check_item(card_id, item.id, True)
    run_steps(launcher, 8)
    assert read(directory)["stop"]["by"] == "user"


def rename_user_commands(fake, card_id: str) -> str:
    (checklist,) = [c for c in fake.state["checklists"].values()
                    if c["idCard"] == card_id and c["name"] == checklists.USER_COMMANDS]
    checklist["name"] = "Renamed"
    return str(checklist["id"])


def all_stop_items(project, launcher) -> list[Any]:
    return [i for c in card_of(project, launcher).checklists for i in c.items
            if i.name == checklists.STOP_TEST_SUITE]


def test_a_renamed_checklist_keeps_the_item_usable(project, fake, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    card_id = launcher.held_task["card"]
    checklist_id = rename_user_commands(fake, card_id)
    assert read(directory)["board"]["checklist_id"] == checklist_id
    run_steps(launcher, 12)
    assert not read(directory)["board"]["item_gone"] and read(directory)["stop"] is None
    (item,) = all_stop_items(project, launcher)
    project.trello.set_check_item(card_id, item.id, True)
    run_steps(launcher, 8)
    assert read(directory)["stop"]["by"] == "user"
    finish(directory, "stopped")
    pasted(launcher)
    assert all_stop_items(project, launcher) == []
    assert read(directory)["board"]["checklist_id"] is None


def test_a_renewed_wait_removes_an_item_left_in_a_renamed_checklist(project, fake, launcher, monkeypatch):
    from kankan.errors import KankanError, Status
    directory = ticket(project, launcher, wait=0.01)
    enter(launcher)
    rename_user_commands(fake, launcher.held_task["card"])
    real = project.trello.delete_check_item

    def failing(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "down")
    monkeypatch.setattr(project.trello, "delete_check_item", failing)
    time.sleep(0.02)
    pasted(launcher)
    (old,) = all_stop_items(project, launcher)
    monkeypatch.setattr(project.trello, "delete_check_item", real)
    suitewarden.begin_wait(directory, 600)
    enter(launcher)
    (new,) = all_stop_items(project, launcher)
    assert new.id != old.id


def test_trello_failure_is_retried_without_duplicates(project, fake, launcher, monkeypatch):
    from kankan.errors import KankanError, Status
    directory = ticket(project, launcher)
    real = project.trello.comment_once

    def failing(*args, **kwargs):
        raise KankanError(Status.NETWORK_ERROR, "down")
    monkeypatch.setattr(project.trello, "comment_once", failing)
    enter(launcher)
    assert launcher.state == "waiting_tests" and suite_comments(fake, launcher.held_task["card"]) == []
    monkeypatch.setattr(project.trello, "comment_once", real)
    run_steps(launcher, 12)
    assert len(suite_comments(fake, launcher.held_task["card"])) == 1 and len(stop_items(project, launcher)) == 1


@pytest.mark.parametrize("action", ["hold", "move", "archive"])
def test_user_action_while_waiting_releases_a_clean_worktree(project, fake, launcher, action):
    directory = ticket(project, launcher)
    enter(launcher)
    card_id = launcher.held_task["card"]
    if action == "hold":
        fake.state["cards"][card_id]["idLabels"].append(project.cfg.labels["hold"])
    elif action == "move":
        fake.state["cards"][card_id]["idList"] = project.cfg.lists["blocked"]
    else:
        fake.state["cards"][card_id]["closed"] = True
    run_steps(launcher, 12)
    assert not suitewarden.is_open(read(directory)) and launcher.task is None and launcher.state == "idle"


def test_hold_with_dirty_worktree_suspends(project, fake, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    (Path(launcher.held_task["worktree"]) / "dirty.txt").write_text("x")
    fake.state["cards"][launcher.held_task["card"]]["idLabels"].append(project.cfg.labels["hold"])
    text = pasted(launcher, 12)
    assert not suitewarden.is_open(read(directory)) and launcher.state == "suspending" and text
    assert stop_items(project, launcher) == []


def test_hold_while_working_ends_the_ticket(project, fake, launcher):
    directory = ticket(project, launcher)
    fake.state["cards"][launcher.held_task["card"]]["idLabels"].append(project.cfg.labels["hold"])
    run_steps(launcher, 12)
    assert not suitewarden.is_open(read(directory))


def test_typing_in_terminal_returns_to_working_then_waits_again(project, launcher):
    ticket(project, launcher)
    enter(launcher)
    run_steps(launcher, 2)
    launcher.tmux.attached_at = 1.0  # detached since, so that only the input itself marks the turn as the user's
    launcher.tmux.activity = time.time() + 5
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    assert launcher.state == "working" and launcher.terminal_turn  # no reminder when it stops (agent-stops F§3)
    launcher.tmux.show("ready")
    run_steps(launcher, 10)
    assert launcher.state == "working"
    run_steps(launcher, 10)
    assert launcher.state == "waiting_tests" and launcher.tmux.pastes == []


def test_forgotten_wait(project, launcher, monkeypatch, virtual_time):
    start = clock.monotonic() - virtual_time[0]
    monkeypatch.setattr(clock, "monotonic", lambda: start + virtual_time[0])
    directory = ticket(project, launcher, wait=0, board={})
    launcher.tmux.show("ready")
    run_steps(launcher, 1, seconds=40)  # few long steps: little real time adds to the virtual time
    run_steps(launcher, 1)
    assert launcher.state == "working"
    run_steps(launcher, 1, seconds=20)
    run_steps(launcher, 1)
    assert launcher.state == "waiting_tests" and read(directory)["wait"]["automatic"]


def test_forgotten_wait_comes_before_a_reminder_due_at_the_same_time(project, launcher, monkeypatch):
    """Agent-stops T§3.5: with an inactivity time of one minute, a check made less than a second before the minute ends
    does not let the reminder go first."""
    now = [10 ** 6]
    monkeypatch.setattr(clock, "monotonic", lambda: now[0])
    setting = launcher.setting
    monkeypatch.setattr(launcher, "setting", lambda key: 1 if key == "idle_ready_minutes" else setting(key))
    ticket(project, launcher, wait=0, board={})
    launcher.tmux.show("ready")
    for now[0] in (10 ** 6, 10 ** 6 + 59.5, 10 ** 6 + 60):
        launcher.working(launcher.screen())
    assert launcher.state == "waiting_tests" and launcher.tmux.pastes == []


@pytest.mark.parametrize("why", ["background", "partner", "notified"])
def test_no_forgotten_wait(project, launcher, monkeypatch, why):
    if why == "notified":
        ticket(project, launcher, state="passed", ended_at=time.time(), notified=True)
    else:
        ticket(project, launcher, wait=0)
    launcher.tmux.show("ready")
    if why == "partner":
        monkeypatch.setattr(suitewait.partners, "active", lambda *args: ["1"])
    if why == "background":
        from kankan.adapters import Classification
        monkeypatch.setattr(launcher, "screen", lambda: Classification("ready", background="bg"))
    for seconds in (20, 20, 20, 5, 5):  # past a forgotten wait, well before the reminder of a stopped agent
        run_steps(launcher, 1, seconds=seconds)
    run_steps(launcher, 1)
    assert launcher.state == "working" and launcher.tmux.pastes == []


@pytest.mark.parametrize("screen,state", [("limit", "limited"), ("logged_out", "logged_out")])
def test_limit_and_logout_while_waiting(project, launcher, screen, state):
    directory = ticket(project, launcher)
    enter(launcher)
    launcher.tmux.show(screen)
    run_steps(launcher, 3)
    assert launcher.state == state and suitewait.waits(launcher)
    assert suitewarden.is_open(read(directory))


def test_sync_abandoned_updates_the_card(project, fake, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    finish(directory, "cancelled")
    suitewait.sync_abandoned(project, {launcher.instance: launcher.held_task["id"]})
    assert stop_items(project, launcher)
    suitewait.sync_abandoned(project, {})
    assert not stop_items(project, launcher) and read(directory)["board"]["settled"]
    (comment,) = suite_comments(fake, launcher.held_task["card"])
    assert "cancelled" in comment


def test_sync_abandoned_settles_a_crashed_runner(project, launcher):
    directory = ticket(project, launcher, state="running", runner={"pid": 999999999, "start": 1, "boot_id": "x"})
    suitewait.sync_abandoned(project, {})
    assert read(directory)["state"] == "crashed"


def test_status_row_and_stop_line(project, launcher):
    from kankan import stopall
    ticket(project, launcher)
    enter(launcher)
    found = diag._test_ticket(project, launcher.instance)
    assert found is not None and found["position"] == 2 and found["ends_at"]
    row = {"instance": launcher.instance, "type": CLAUDE, "liveness": "alive", "state": "waitingtests",
           "cards": [], "cache": None, "gave_up": False, "stop_requested": False, "blocked": [],
           "test_ticket": found}
    assert found["ticket"] in "\n".join(diag._instance_text(row))
    assert found["ticket"] in stopall._state_line(project, launcher.instance)


@pytest.mark.parametrize("phase,end,restarted,expected", [
    ("impl", 30, False, True), ("impl", 3600, False, False), ("integration", 3600, False, True),
    ("impl", None, False, True), ("impl", 3600, True, True),
])
def test_capacity(project, launcher, phase, end, restarted, expected):
    from kankan import dispatcher
    estimate = None if end is None else {"at": time.time(), "position": 1, "wait_seconds": 0, "end_seconds": end}
    ticket(project, launcher, estimate=estimate)
    state = launcher.load()
    state.state = "waitingtests"
    short = dispatcher._short_test_wait(project, launcher.instance, phase, state)
    view = workflow.InstanceView(launcher.instance, phase, "claude", CLAUDE, "alive", state="waitingtests",
                                 short_test_wait=short, restarted=restarted, assigned=True)
    assert view.working() is expected


def test_end_task_and_launcher_shutdown_end_tickets(project, launcher):
    directory = ticket(project, launcher)
    launcher.end_task(clear_prefix=True)
    assert read(directory)["state"] == "cancelled" and read(directory)["reason"] == messages.SUITE_TASK_ENDED


def test_restart_ends_the_ticket_and_sends_the_task_prompt(project, fake, launcher, monkeypatch):
    from tests.test_launcher_resume import restarted
    directory = ticket(project, launcher)
    enter(launcher)
    release(project, launcher)
    made: list[Any] = []
    again, _ = restarted(project, made, monkeypatch)
    try:
        assert read(directory)["state"] == "cancelled"
        again.tmux.show("ready")
        again.tmux.on_paste = lambda text: again.tmux.show("working")
        run_steps(again, 8)
        assert any(PROMPT in text for text in again.tmux.pastes)
    finally:
        for other in made:
            release(project, other)


def test_graceful_stop_waits_for_the_result(project, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    launcher.update(lambda s: setattr(s, "stop_requested", True))
    assert not run_steps(launcher, 8)
    assert launcher.state == "waiting_tests" and suitewarden.is_open(read(directory))
    finish(directory)
    assert messages.SUITE_PROMPT_NEXT in pasted(launcher)


def test_result_is_delivered_after_a_usage_limit(project, launcher):
    from tests.test_limit_reassign import RESUMED, stall
    directory = ticket(project, launcher)
    enter(launcher)
    stall(launcher)
    finish(directory)
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 2)
    assert messages.SUITE_PROMPT_NEXT in pasted(launcher) and read(directory)["notified"]


def test_login_recovery_sends_the_task_prompt_and_keeps_the_ticket(project, launcher):
    directory = ticket(project, launcher)
    enter(launcher)
    launcher.tmux.show("logged_out")
    run_steps(launcher, 3)
    assert launcher.state == "logged_out"
    launcher.after_login()
    assert launcher.state == "working" and suitewarden.is_open(read(directory))
    assert PROMPT in pasted(launcher)


def test_reassignment_ends_the_ticket_before_the_barrier(project, fake, launcher):
    from tests.test_limit_reassign import stall, tick
    project.cfg.agents["phases"]["impl"].append({"type": CODEX, "max": 2})
    save_config(project.paths, project.cfg)
    directory = ticket(project, launcher)
    enter(launcher)
    card_id = launcher.held_task["card"]
    stall(launcher)
    tick(fake, card_id)
    run_steps(launcher, 12)
    record = read(directory)
    assert record["state"] == "cancelled" and record["reason"] == messages.SUITE_REASSIGNED
    assert record_of(project, card_id).holder is None


def test_shutdown_recovery_and_reconcile_end_tickets(project, launcher):
    from kankan import instances
    instances.create(project, "impl-claude-2", CLAUDE)
    other = ticket(project, launcher, instance="impl-claude-2")
    orphan = ticket(project, launcher, instance="impl-claude-9")
    own = ticket(project, launcher)
    instances.recover_dead(project, "impl-claude-2", kill_alive=True)
    assert read(other)["reason"] == messages.SUITE_INSTANCE_ENDED and suitewarden.is_open(read(own))
    issues = diag.reconcile(project, fix=True)
    assert any(issue.kind == "full_test_run_ended" and issue.subject == "impl-claude-9" for issue in issues)
    assert not suitewarden.is_open(read(orphan)) and suitewarden.is_open(read(own))
    launcher.shutdown()
    assert read(own)["reason"] == messages.SUITE_INSTANCE_ENDED


def test_status_row_is_collected(project, launcher):
    directory = ticket(project, launcher)
    data = diag.status(project)
    rows = [row for phase in data["phases"] for row in phase["instances"] if row["instance"] == launcher.instance]
    assert rows and rows[0]["test_ticket"]["ticket"] == read(directory)["id"]
