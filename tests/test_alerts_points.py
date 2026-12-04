"""Where alerts are posted (alerts technical §30.3, §30.11): the launcher, the supervisor, the board binding, the
agent commands' code check, `kankan up` without a terminal, and the resets of `up`, `start` and `agent`."""

import json
import sys
import time
from types import SimpleNamespace

import pytest

from kankan import agents_cmd, alerts, cli, launcher as launcher_mod, seats, stopall, supervisor, workflow
from kankan.config import Config, load_config, save_config
from kankan.errors import KankanError, Status


def _with_alerts_list(project, fake, interval=5):
    cfg = load_config(project.paths)
    cfg.settings_list = fake.add_list(project.cfg.board_id, "kankan")["id"]
    cfg.alert_min_interval_minutes = interval
    save_config(project.paths, cfg)
    project.reload_config()
    return cfg.settings_list


def _alerts(fake, list_id):
    cards = [c["id"] for c in fake.state["cards"].values() if c["idList"] == list_id and c["name"] == "Alerts"]
    rows = [c for c in fake.state["comments"].values() if c["data"]["card"]["id"] in cards]
    return [c["data"]["text"] for c in sorted(rows, key=lambda c: c["date"])]


@pytest.fixture
def board(kproject, fake_trello, monkeypatch):
    list_id = _with_alerts_list(kproject, fake_trello)
    monkeypatch.chdir(kproject.paths.repo)
    return kproject, fake_trello, list_id


class Dummy:
    """Stands in for the launcher class in ``launcher.main``."""
    behaviour = None

    def __init__(self, project, adapter, tmux, agent_type, seat):
        self.seat_name = seat
        self.stop_error = None

    def run(self):
        return type(self).behaviour(self)


def _main(monkeypatch, behaviour, seat="claude-1"):
    monkeypatch.setattr(launcher_mod, "Launcher", Dummy)
    monkeypatch.setattr(launcher_mod, "load_adapter", lambda paths, agent_type: object())
    monkeypatch.setattr(launcher_mod, "Tmux", lambda: None)
    Dummy.behaviour = behaviour
    return launcher_mod.main("claude", seat)


def test_launcher_config_error_posts_launcher_stopped_and_exits_fatally(board, monkeypatch):
    project, fake, list_id = board

    def fail(self):
        raise KankanError(Status.CONFIG_ERROR, "the Q&A list is missing or archived")
    assert _main(monkeypatch, fail) == launcher_mod.FATAL_EXIT
    [text] = _alerts(fake, list_id)
    assert text.startswith("kankan alert: Launcher stopped (seat claude-1)") and "Q&A list" in text


def test_invalid_adapter_configuration_is_a_launcher_stop(board, monkeypatch):
    project, fake, list_id = board

    def bad(paths, agent_type):
        raise KankanError(Status.CONFIG_ERROR, "agents.json: adapter must be an object")
    monkeypatch.setattr(launcher_mod, "load_adapter", bad)
    assert launcher_mod.main("claude", "claude-1") == launcher_mod.FATAL_EXIT
    assert _alerts(fake, list_id)[0].startswith("kankan alert: Launcher stopped (seat claude-1)")


def test_unexpected_exception_posts_launcher_failed_and_is_reraised(board, monkeypatch):
    project, fake, list_id = board

    def crash(self):
        raise RuntimeError("boom")
    with pytest.raises(RuntimeError):
        _main(monkeypatch, crash)
    [text] = _alerts(fake, list_id)
    assert text.startswith("kankan alert: Launcher failed (seat claude-1)") and "RuntimeError: boom" in text


def test_trello_error_posts_launcher_failed_network_error_does_not(board, monkeypatch):
    project, fake, list_id = board

    def trello(self):
        raise KankanError(Status.TRELLO_ERROR, "Trello GET card: HTTP 500")
    assert _main(monkeypatch, trello) == 2
    assert len(_alerts(fake, list_id)) == 1

    def network(self):
        raise KankanError(Status.NETWORK_ERROR, "connection failed")
    assert _main(monkeypatch, network) == 2
    assert len(_alerts(fake, list_id)) == 1


def test_config_error_caught_in_the_loop_posts_after_a_normal_exit(board, monkeypatch):
    project, fake, list_id = board

    def stopped(self):
        self.stop_error = "the list Backlog is archived"
        return 0
    assert _main(monkeypatch, stopped) == 0
    [text] = _alerts(fake, list_id)
    assert text.startswith("kankan alert: Launcher stopped") and "Backlog is archived" in text


def test_qa_pool_refusal_posts_nothing(board, monkeypatch):
    project, fake, list_id = board

    def refused(self):
        raise KankanError(Status.CONFIG_ERROR, "the Q&A pool is stopping", {"qa_pool_refused": True})
    assert _main(monkeypatch, refused) == 0
    assert _alerts(fake, list_id) == []


def test_config_stop_keeps_the_first_error():
    holder = SimpleNamespace(stop_after_task=False, stop_error=None)
    launcher_mod.Launcher.config_stop(holder, KankanError(Status.CONFIG_ERROR, "first"))
    launcher_mod.Launcher.config_stop(holder, KankanError(Status.CONFIG_ERROR, "second"))
    assert holder.stop_after_task and holder.stop_error == "first"


def test_registry_lost_posts_once(board):
    project, fake, list_id = board
    logged = []
    holder = SimpleNamespace(stop_after_task=False, task=None, project=project, held_lease=SimpleNamespace(seat="claude-2"),
                             log=lambda event, **fields: logged.append(event))
    launcher_mod.Launcher.registry_lost(holder, "the board is bound to another kankan clone")
    launcher_mod.Launcher.registry_lost(holder, "the board is bound to another kankan clone")
    [text] = _alerts(fake, list_id)
    assert text.startswith("kankan alert: Board binding lost (seat claude-2)") and "kankan init" in text
    assert logged == ["registry_lost"]


def test_supervisor_give_up_posts_once(board, monkeypatch):
    project, fake, list_id = board

    class Child:
        def wait(self):
            return 1

    class GaveUp(Exception):
        pass

    def sleep(seconds):
        if seconds >= 3600:
            raise GaveUp
    monkeypatch.setattr(supervisor, "subprocess", SimpleNamespace(Popen=lambda *a, **k: Child()))
    monkeypatch.setattr(supervisor, "time", SimpleNamespace(sleep=sleep, monotonic=time.monotonic))
    with pytest.raises(GaveUp):
        supervisor.run(str(project.paths.repo), "claude", "claude-1")
    [text] = _alerts(fake, list_id)
    assert text.startswith("kankan alert: Seat given up (seat claude-1)")
    assert "failed 6 times in 10 minutes (last exit code 1)" in text


def _run(capsys, *argv):
    code = cli.main(list(argv) + ["--json"])
    return code, json.loads(capsys.readouterr().out)


def test_code_mismatch_posts_then_is_rate_limited_then_replaced_after_a_reset(kproject, fake_trello, capsys, monkeypatch):
    from kankan import build
    list_id = _with_alerts_list(kproject, fake_trello)
    fake_trello.add_card(kproject.cfg.backlog, "Feature")
    lease = seats.acquire(kproject, "claude")
    workflow.tick(kproject, lease)
    wt = kproject.paths.seat_worktree(lease.seat)
    monkeypatch.setenv("KANKAN_SEAT", lease.seat)
    monkeypatch.setenv("KANKAN_SESSION", lease.session)
    monkeypatch.chdir(wt)
    seats.write_agent_file(kproject, lease.seat, lease.session, wt)
    monkeypatch.setattr(build, "code_id", lambda: "0" * 12)
    code, out = _run(capsys, "task")
    assert code == 40 and out["status"] == "config_error"
    [text] = _alerts(fake_trello, list_id)
    assert text.startswith(f"kankan alert: Different kankan (seat {lease.seat})") and "(code 000000000000)" in text
    assert "`kankan stop`, then `kankan start`" in text
    code, out = _run(capsys, "task")
    assert code == 40 and len(_alerts(fake_trello, list_id)) == 1  # within 5 minutes: suppressed
    alerts.reset(kproject.paths)  # what `kankan start` does
    code, out = _run(capsys, "task")
    [text] = _alerts(fake_trello, list_id)
    assert " +2 since " in text.splitlines()[0]


@pytest.mark.parametrize("terminal", [False, True])
def test_up_failure_posts_only_without_a_terminal(board, capsys, monkeypatch, terminal):
    project, fake, list_id = board
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: terminal))

    def fail(*args, **kwargs):
        raise KankanError(Status.NEEDS_ACTION, "claude is not installed")
    monkeypatch.setattr(agents_cmd, "up", fail)
    code, out = _run(capsys, "up", "claude=1")
    assert code == Status.NEEDS_ACTION.exit_code
    texts = _alerts(fake, list_id)
    if terminal:
        assert texts == []
    else:
        [text] = texts
        assert text.startswith("kankan alert: Start at boot failed\n") and "claude is not installed" in text


@pytest.mark.parametrize("command", ["up", "start", "agent"])
def test_up_start_and_agent_reset_before_starting(board, capsys, monkeypatch, command):
    project, fake, list_id = board
    order = []
    monkeypatch.setattr(alerts, "reset", lambda paths: order.append("reset"))

    def started(*args, **kwargs):
        order.append("start")
        raise KankanError(Status.NEEDS_ACTION, "stop here")
    monkeypatch.setattr(agents_cmd, "up", started)
    monkeypatch.setattr(agents_cmd, "agent", started)
    monkeypatch.setattr(stopall, "start_all", started)
    monkeypatch.setattr(stopall, "load_record", lambda paths: {})
    monkeypatch.setattr(sys, "stdin", SimpleNamespace(isatty=lambda: True))
    argv = {"up": ["up", "claude=1"], "start": ["start"], "agent": ["agent", "claude"]}[command]
    _run(capsys, *argv)
    assert order == ["reset", "start"]


def test_alert_interval_configuration(kproject):
    base = {k: v for k, v in kproject.cfg.to_dict().items() if k != "alert_min_interval_minutes"}
    assert Config.from_dict(base).alert_min_interval_minutes == 5
    assert Config.from_dict(dict(base, alert_min_interval_minutes=0)).alert_min_interval_minutes == 0
    for bad in (-1, True, "5"):
        with pytest.raises(ValueError):
            Config.from_dict(dict(base, alert_min_interval_minutes=bad))
