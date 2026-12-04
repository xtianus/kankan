"""Stuck seats (stuckseat F§2–§4): version mismatch reported on the card, stale usage limits, stop pending in
``limited``."""

import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from kankan import build, codecheck, launcher as launcher_mod, seats, workflow
from kankan.refstore import card_ref
from kankan.seatstate import load_state, update_state
from tests.test_ask import FakeTmux, make_launcher
from tests.test_cli import agent, run  # noqa: F401 - the ``agent`` fixture

OLD = {"code": "1" * 12, "version": "0.1.31", "package": "/site/kankan"}
NEW = {"code": "2" * 12, "version": "0.1.36", "package": "/site/kankan"}


def mismatch_comments(fake, card):
    return [c for c in fake.card_comments(card["id"]) if "runs kankan" in c and "is installed" in c]


def test_refused_command_reports_once_and_keeps_work(agent, capsys, monkeypatch):
    project, fake, lease, task, wt, card = agent
    monkeypatch.setattr(build, "identity", lambda: OLD)
    seats.write_agent_file(project, lease.seat, lease.session, wt)
    monkeypatch.setattr(build, "identity", lambda: NEW)
    (wt / "staged.txt").write_text("work\n")
    subprocess.run(["git", "add", "staged.txt"], cwd=wt, check=True)
    ref_before = project.refs.read(card_ref(card["id"]))
    code, out = run(capsys, "note", "progress")
    assert code == 40 and out["status"] == "config_error"
    assert "kankan seat start" in out["message"]
    assert project.cfg.label_error in fake.state["cards"][card["id"]]["idLabels"]
    comments = mismatch_comments(fake, card)
    assert len(comments) == 1
    assert "0.1.31" in comments[0] and "0.1.36" in comments[0]
    assert f"kankan seat recover {lease.seat} --kill" in comments[0] and f"kankan seat start {lease.seat}" in comments[0]
    code, out = run(capsys, "done")
    assert code == 40
    assert len(mismatch_comments(fake, card)) == 1
    ref_after = project.refs.read(card_ref(card["id"]))
    assert ref_after.oid == ref_before.oid and ref_after.meta["owner"] == lease.seat
    status = subprocess.run(["git", "status", "--porcelain"], cwd=wt, capture_output=True, text=True).stdout
    assert "A  staged.txt" in status
    cause = load_state(project.paths, lease.seat).label_causes[card["id"]][project.cfg.label_error]
    assert cause["cause"] == "code_mismatch" and cause["codes"] == "1" * 12 + ":" + "2" * 12


def test_report_failure_keeps_config_error(agent, capsys, monkeypatch):
    project, fake, lease, task, wt, card = agent
    monkeypatch.setattr(build, "identity", lambda: OLD)
    seats.write_agent_file(project, lease.seat, lease.session, wt)
    monkeypatch.setattr(build, "identity", lambda: NEW)

    def broken(*args, **kwargs):
        raise RuntimeError("boom")
    monkeypatch.setattr(codecheck, "report", broken)
    code, out = run(capsys, "note", "x")
    assert code == 40 and out["status"] == "config_error"


def test_error_already_present_gets_comment_only(kproject, fake_trello):
    project, fake = kproject, fake_trello
    card = fake.add_card(project.cfg.backlog, "c")
    lease = seats.acquire(project, "claude")
    workflow.tick(project, lease)
    project.trello.add_label(card["id"], project.cfg.label_error)
    assert codecheck.report(project, lease.seat, OLD, NEW)
    assert codecheck.report(project, lease.seat, OLD, NEW)
    assert len(mismatch_comments(fake, card)) == 1
    assert project.cfg.label_error not in load_state(project.paths, lease.seat).label_causes.get(card["id"], {})


def test_no_task_reports_nothing(kproject, fake_trello):
    project, fake = kproject, fake_trello
    lease = seats.acquire(project, "claude")
    before = len(fake.requests)
    assert codecheck.report(project, lease.seat, OLD, NEW)
    assert len(fake.requests) == before


def test_disk_code_id_leaves_identity_alone():
    running = build.identity()["code"]
    assert build.disk_code_id() == running
    assert build.identity()["code"] == running


@pytest.fixture
def held(kproject, fake_trello):
    project, fake = kproject, fake_trello
    project.cfg.poll_seconds = 0
    card = fake.add_card(project.cfg.backlog, "c")
    lease = seats.acquire(project, "claude")
    task = workflow.tick(project, lease)
    tmux = FakeTmux()
    launcher = make_launcher(project, lease, tmux, task)
    return project, fake, card, launcher, tmux


def test_launcher_reports_changed_install_once_and_clears_on_start(held, monkeypatch):
    project, fake, card, launcher, tmux = held
    launcher.code_identity = OLD
    monkeypatch.setattr(codecheck, "installed_identity", lambda: NEW)
    launcher.check_code()
    launcher.next_code_check = 0.0
    launcher.check_code()
    assert len(mismatch_comments(fake, card)) == 1
    assert project.cfg.label_error in fake.state["cards"][card["id"]]["idLabels"]
    # a new launcher running the installed code removes the Error it set for the mismatch once its agent is ready
    launcher.code_identity = NEW
    launcher.spawning_pair = launcher_mod.ModelEffort("sonnet", "high")
    launcher.agent_ready()
    assert project.cfg.label_error not in fake.state["cards"][card["id"]]["idLabels"]
    assert project.cfg.label_error not in load_state(project.paths, launcher.lease.seat).label_causes.get(card["id"], {})


def test_check_code_survives_unexpected_errors(held, monkeypatch):
    project, fake, card, launcher, tmux = held

    def broken():
        raise RuntimeError("new data, old code")
    monkeypatch.setattr(codecheck, "installed_identity", broken)
    launcher.check_code()  # logged, not raised


def test_trello_failure_is_swallowed_and_retried(held, monkeypatch):
    from kankan.errors import KankanError, Status
    project, fake, card, launcher, tmux = held
    real = project.trello.add_label

    def failing(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "down")
    monkeypatch.setattr(project.trello, "add_label", failing)
    assert codecheck.report(project, launcher.lease.seat, OLD, NEW) is False
    monkeypatch.setattr(project.trello, "add_label", real)
    assert codecheck.report(project, launcher.lease.seat, OLD, NEW) is True
    assert len(mismatch_comments(fake, card)) == 1


def test_launcher_and_command_share_one_comment(held, monkeypatch):
    project, fake, card, launcher, tmux = held
    assert codecheck.report(project, launcher.lease.seat, OLD, NEW)  # the agent's refused command
    launcher.code_identity = OLD
    monkeypatch.setattr(codecheck, "installed_identity", lambda: NEW)
    launcher.check_code()
    assert len(mismatch_comments(fake, card)) == 1


def test_concurrent_mismatch_reports_share_one_comment(held):
    project, fake, card, launcher, tmux = held
    fake.response_delay = 0.5
    fake.inject("POST", f"/1/cards/{card['id']}/idLabels", "delay", times=1)
    start = Barrier(2, timeout=5)

    def report():
        start.wait()
        return codecheck.report(project, launcher.lease.seat, OLD, NEW)

    with ThreadPoolExecutor(2) as pool:
        reports = [pool.submit(report) for _ in range(2)]
        outcomes = [result.result(timeout=10) for result in reports]
    assert any(outcomes)
    # A reporter that timed out on the lock can retry at the next poll.
    assert codecheck.report(project, launcher.lease.seat, OLD, NEW)
    assert len(mismatch_comments(fake, card)) == 1


def label_names(fake, card):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card["id"]]["idLabels"] if l in fake.state["labels"]]


LIMIT = "  ⎿  You've hit your session limit · resets 11:58pm\n     /upgrade to increase your usage limit.\n"
PROMPT = "────\n❯ \n────\n"


def test_resumed_limit_leaves_limited(held):
    project, fake, card, launcher, tmux = held
    tmux.screen = LIMIT + "\n" + PROMPT
    launcher.step()
    assert launcher.state == "limited"
    assert any(n.startswith("Resume ") for n in label_names(fake, card))
    tmux.screen = LIMIT + "\n❯ resume\n\n● Done.\n\n" + PROMPT
    launcher.step()
    assert launcher.state == "working"
    assert not any(n.startswith("Resume ") for n in label_names(fake, card))
    launcher.step()
    assert launcher.state == "working"


def test_stop_pending_in_limited_is_reported_once(held, monkeypatch):
    project, fake, card, launcher, tmux = held
    tmux.screen = LIMIT + "\n" + PROMPT
    launcher.step()
    assert launcher.state == "limited"
    update_state(project.paths, launcher.lease.seat, lambda s: setattr(s, "stop_requested", True))
    assert launcher.step() is False
    assert not [c for c in fake.card_comments(card["id"]) if "stop request pending" in c]
    launcher.limit_stop_since -= launcher_mod.LIMIT_STOP_REPORT_SECONDS + 1
    launcher.step()
    launcher.step()
    pending = [c for c in fake.card_comments(card["id"]) if "stop request pending" in c]
    assert len(pending) == 1 and f"kankan seat recover {launcher.lease.seat} --kill" in pending[0]


def test_status_shows_force_command_for_limited_stop(held, capsys, monkeypatch):
    from kankan import cli
    project, fake, card, launcher, tmux = held
    monkeypatch.chdir(project.paths.repo)
    tmux.screen = LIMIT + "\n" + PROMPT
    launcher.step()
    update_state(project.paths, launcher.lease.seat, lambda s: setattr(s, "stop_requested", True))
    cli.main(["status"])
    out = capsys.readouterr().out
    assert f"stop now: kankan seat recover {launcher.lease.seat} --kill" in out
