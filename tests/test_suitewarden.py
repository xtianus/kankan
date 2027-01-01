"""The private tickets and ``kankan suite`` (suite warden T§4, T§6, T§13): the tested state, the history and the reuse
of a pass, the retention, what the command refuses, the other agent commands with a ticket open, the user's ``status``
and ``cancel``, and the fields of ``kankan task``. The runner itself is in ``test_suite_runner.py``."""
from __future__ import annotations

import contextlib
import io
import json
import time
from pathlib import Path
from typing import Any

import pytest

from kankan import cli, gitutil, instancestate, partners, suiteturns, suitewarden
from kankan.config_io import atomic_write_json
from tests.agent_helpers import CODEX, Agents
from tests.partner_helpers import fake_attempt
from tests.suite_helpers import (blocker, cleanup, directory, finished, implementer, make_project, read, set_setting,
                                 submit, suite, turn_folder, wait_state)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return make_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    agents = Agents(project, fake_trello, monkeypatch)
    with cleanup(project, agents):
        yield agents


def passed(project: Any, agent: Any, command: str = "true", *argv: str) -> str:
    ticket = str(submit(agent, command, *argv)["ticket"])
    assert finished(project, ticket)["state"] == "passed"
    return ticket


def user(monkeypatch: Any, project: Any, *argv: str) -> tuple[int, dict[str, Any]]:
    """``kankan suite <argv>`` typed by the user in the main checkout."""
    for name in ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project.main_checkout)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["suite", *argv, "--json"])
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


# ---------------------------------------------------------------------- the tested state, history, reuse, retention

def test_the_worktree_state_covers_uncommitted_files_and_leaves_the_index(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    worktree = agent.worktree
    agent.commit(".gitignore", "*.log\n")
    head, tree = suitewarden.worktree_state(worktree)
    assert head == gitutil.out(worktree, ["rev-parse", "HEAD"]) and suitewarden.is_clean(worktree, head, tree)

    (worktree / "ignored.log").write_text("x")
    assert suitewarden.worktree_state(worktree) == (head, tree)

    (worktree / "untracked.txt").write_text("x")
    untracked = suitewarden.worktree_state(worktree)[1]
    assert untracked != tree and not suitewarden.is_clean(worktree, head, untracked)
    assert gitutil.out(worktree, ["status", "--porcelain"]) == "?? untracked.txt"  # nothing was staged

    gitutil.out(worktree, ["add", "untracked.txt"])
    (worktree / "untracked.txt").write_text("changed after staging")
    index = gitutil.out(worktree, ["ls-files", "--stage"])
    staged = suitewarden.worktree_state(worktree)[1]
    assert staged not in (tree, untracked) and gitutil.out(worktree, ["ls-files", "--stage"]) == index


def test_the_estimate_is_the_median_of_the_latest_runs(project):
    paths = project.paths
    suitewarden.root(paths).mkdir(parents=True)
    assert suitewarden.expected_seconds(paths, "make test") is None
    record = {"command": "make test", "head": "a" * 40, "id": "T-0001"}
    for seconds in (900, 900, *range(1, 11)):
        suitewarden._add_history(paths, record, seconds, passed_clean=False)
    assert suitewarden.expected_seconds(paths, "make test") == 6  # the median of 1..10, the two older ones gone
    assert suitewarden.expected_seconds(paths, "make other") is None
    assert not suitewarden._history(paths, "make test").get("passes")


def test_a_clean_commit_that_passed_is_not_run_again(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    first = passed(project, agent)
    data = submit(agent, "true")
    assert data["reused"] is True and data["ticket"] == first and data["state"] == "passed"
    assert data["ended_at"] and data["log"].endswith(f"{first}/output.log")
    assert len(suitewarden.tickets(project.paths)) == 1

    again = passed(project, agent, "true", "--again")
    assert again != first
    assert submit(agent, "true")["ticket"] == again

    # another command, an uncommitted file and a new commit each ask for a run
    assert passed(project, agent, "true && true") not in (first, again)
    (agent.worktree / "new.txt").write_text("x")
    dirty = passed(project, agent)
    assert dirty not in (first, again)
    agent.commit("new.txt", "x")
    assert passed(project, agent) not in (first, again, dirty)


def test_only_a_recent_pass_with_its_log_is_reused(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    first = passed(project, agent)
    head = read(project, first)["head"]
    history = suitewarden.root(project.paths) / "history.json"
    data = json.loads(history.read_text())
    for entry in data.values():
        entry["passes"][0]["ended_at"] = time.time() - suitewarden.REUSE_SECONDS - 1
    atomic_write_json(history, data)
    second = passed(project, agent)
    assert second != first and read(project, second)["head"] == head

    (directory(project, second) / "output.log").unlink()
    assert passed(project, agent) != second


def test_a_failed_run_is_never_reused(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    first = submit(agent, "false")["ticket"]
    assert finished(project, first)["state"] == "failed"
    second = submit(agent, "false")
    assert second["reused"] is False and second["ticket"] != first
    finished(project, second["ticket"])


def test_old_tickets_go_once_their_outcome_was_told(project, monkeypatch):
    monkeypatch.setattr(suitewarden, "KEEP_LOGS", 2)
    paths = project.paths
    now = time.time()

    def put(name: str, age: float, log: bool = True, **fields: Any) -> None:
        folder = suitewarden.ticket_dir(paths, name)
        folder.mkdir(parents=True)
        atomic_write_json(folder / "ticket.json", {"id": name, "state": "passed", "submitted_at": now - age,
                                                   "ended_at": now - age, "notified": False, "board": {}, **fields})
        if log:
            (folder / "output.log").write_text("output")

    put("T-new1", 10)
    put("T-new2", 20)
    put("T-told", 30, notified=True)
    put("T-untold", 40)
    put("T-card", 50, notified=True, board={"settled": False})
    put("T-settled", 60, notified=True, board={"settled": True})
    put("T-yesterday", 25 * 3600, log=False)
    put("T-open", 26 * 3600, state="waiting")
    suitewarden._retain(paths)
    assert sorted(folder.name for folder, _ in suitewarden.tickets(paths)) == [
        "T-card", "T-new1", "T-new2", "T-open", "T-untold"]
    (suitewarden.ticket_dir(paths, "T-open") / "ticket.json").unlink()  # it has no runner to end


# ---------------------------------------------------------------------- submit: replacement, the command, the setting

def test_a_waiting_ticket_is_replaced_and_a_running_one_is_not(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, release = blocker(tmp_path)
    other = turn_folder(suiteturns.folder(str(project.settings.get("suite_turn_folder"))))
    ahead = other.add(60, 600)
    try:
        assert other.try_turn()  # another participant holds the turn: the ticket waits
        first = submit(agent, command)["ticket"]
        wait_state(project, first, "waiting")
        second = submit(agent, command)["ticket"]
        record = finished(project, first)
        assert record["state"] == "cancelled" and second in record["reason"]
    finally:
        other.release_turn()
        ahead.close()
        other.close()

    wait_state(project, second, "running")
    code, envelope = suite(agent, "submit", command=command)
    assert code != 0 and envelope["status"] == "needs_action" and second in envelope["message"]
    assert read(project, second)["state"] == "running" and len(suitewarden.tickets(project.paths)) == 2
    release()
    assert finished(project, second)["state"] == "passed"


def test_the_command_after_the_dashes_is_only_for_a_project_without_one(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    code, envelope = suite(agent, "submit")
    assert envelope["status"] == "usage_error" and code != 0 and "test_command" in envelope["message"]

    set_setting(project, test_command="true")
    code, envelope = suite(agent, "submit", command="false")
    assert envelope["status"] == "usage_error" and "`true`" in envelope["message"]
    assert suitewarden.tickets(project.paths) == []

    code, envelope = suite(agent, "submit")
    assert code == 0, envelope
    assert read(project, envelope["data"]["ticket"])["command"] == "true"
    finished(project, envelope["data"]["ticket"])


def test_with_the_suite_warden_off_no_ticket_is_given(project, agents, fake_trello):
    set_setting(project, suite_warden=False)
    agent = implementer(project, fake_trello, agents)
    for action, command in (("submit", "true"), ("wait", None), ("status", None)):
        code, envelope = suite(agent, action, command=command)
        assert code != 0 and envelope["status"] == "needs_action" and envelope["message"].endswith(
            "the suite warden is off"), (action, envelope)
    assert suitewarden.tickets(project.paths) == []
    task = agent.ok("task")
    assert task["workflow"]["suite_warden"] is False and task["test_ticket"] is None


def test_settings_are_read_when_the_ticket_is_submitted(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, release = blocker(tmp_path)
    set_setting(project, test_timeout=600, suite_longest_turn_minutes=7)
    ticket = submit(agent, command)["ticket"]
    set_setting(project, suite_warden=False, test_timeout=1, suite_longest_turn_minutes=1,
                suite_turn_folder=str(tmp_path / "elsewhere"))
    record = read(project, ticket)
    assert record["limit"] == 600 and record["longest_turn"] == 420
    assert record["turn_folder"] == str(suiteturns.folder("~/.config/kankan/suitewarden"))

    # turned off meanwhile: the open ticket is waited for as before
    code, envelope = suite(agent, "wait")
    assert code == 0 and envelope["data"]["waiting"] is True, envelope
    release()
    assert finished(project, ticket)["state"] == "passed"


@pytest.mark.parametrize("seconds", ["0", "-1", str(suitewarden.WAIT_MAX + 1)])
def test_the_wait_time_has_a_range(project, agents, fake_trello, seconds):
    agent = implementer(project, fake_trello, agents)
    code, envelope = suite(agent, "wait", "--timeout", seconds)
    assert code != 0 and envelope["status"] == "usage_error" and str(suitewarden.WAIT_MAX) in envelope["message"]


def test_wait_status_and_cancel_of_the_agent(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    code, envelope = suite(agent, "wait")
    assert envelope["status"] == "needs_action" and "kankan suite submit" in envelope["message"]
    command, _ = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    wait_state(project, ticket, "running")

    code, envelope = suite(agent, "status")
    assert code == 0 and envelope["data"]["ticket"] == ticket
    [row] = envelope["data"]["queue"]
    assert (row["ticket"], row["instance"], row["position"]) == (ticket, agent.instance, 1)

    before = time.time()
    code, envelope = suite(agent, "wait", "--timeout", "120")
    assert code == 0 and envelope["data"]["waiting"] is True and agent.signal() == "waitingtests"
    assert before + 119 < read(project, ticket)["wait"]["until"] < time.time() + 121

    code, envelope = suite(agent, "cancel", ticket.lower())  # an id is accepted in any case
    assert code == 0 and envelope["data"]["state"] == "cancelled", envelope
    assert read(project, ticket)["notified"] is True

    code, envelope = suite(agent, "wait")
    assert code == 0 and envelope["data"]["waiting"] is False and envelope["data"]["state"] == "cancelled"
    code, envelope = suite(agent, "status", "T-zzzz")
    assert envelope["status"] == "usage_error" and "T-zzzz" in envelope["message"]


def test_a_ticket_of_another_task_is_not_the_agents(project, agents, fake_trello):
    first = implementer(project, fake_trello, agents)
    ticket = passed(project, first)
    second = implementer(project, fake_trello, agents, name="impl-codex-1", agent_type=CODEX)
    for action in ("wait", "status", "cancel"):
        code, envelope = suite(second, action, ticket)
        assert code != 0 and envelope["status"] == "usage_error" and ticket in envelope["message"], (action, envelope)


# ---------------------------------------------------------------------- the other agent commands (T§6)

@pytest.mark.parametrize("stage,argv", [
    ("impl", ["done"]), ("impl", ["ask", "Which?"]), ("impl", ["wait"]), ("review", ["changes", "--file", "r.md"]),
    ("integration", ["sync"]), ("integration", ["integrate", "--tested", "0" * 40]),
    ("integration", ["tests-failed", "--file", "r.md"]),
])
def test_commands_that_give_the_card_on_refuse_with_a_ticket_open(project, agents, fake_trello, tmp_path, stage, argv):
    card = fake_trello.add_card(project.cfg.lists[stage], "Card", desc="Spec.")
    agent = agents.activate(card, stage)
    command, release = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    code, envelope = agent.run(*argv)
    assert code != 0 and envelope["status"] == "needs_action", envelope
    assert ticket in envelope["message"] and "kankan suite cancel" in envelope["message"]
    assert suitewarden.is_open(read(project, ticket))
    release()
    finished(project, ticket)


@pytest.mark.parametrize("argv", [["yield"], ["block", "Blocked."], ["fail", "Failed."]])
def test_commands_that_give_the_card_up_end_the_ticket(project, agents, fake_trello, tmp_path, argv):
    agent = implementer(project, fake_trello, agents)
    command, _ = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    wait_state(project, ticket, "running")
    if argv == ["yield"]:  # only a suspended card is given back
        fake_trello.user_label(agent.state().task["card"], project.cfg.labels["hold"])
    code, envelope = agent.run(*argv)
    assert code == 0, envelope
    record = finished(project, ticket)
    assert record["state"] == "cancelled" and record["reason"] == "its agent gave the card back"


def test_yield_ends_the_run_before_the_card_is_released(project, agents, fake_trello, monkeypatch):
    """Agent-stops T§1.1 step 5: a card released without its signal yet would look lost to the launcher."""
    from kankan import agentcmds
    agent = implementer(project, fake_trello, agents)
    card_id = agent.state().task["card"]
    fake_trello.user_label(card_id, project.cfg.labels["hold"])
    holders = []
    leftover = agent.worktree / "report.xml"  # of the run, which ends before the worktree is checked
    leftover.write_text("unfinished")
    actual = suitewarden.end_tickets

    def spy(*args, **kwargs):
        if not kwargs:  # not the fixture's cleanup
            holders.append(project.refs.read(f"refs/agent-cards/{card_id}").meta["holder"])
            leftover.unlink()
        return actual(*args, **kwargs)
    monkeypatch.setattr(suitewarden, "end_tickets", spy)
    agent.env()
    key = agentcmds.command_key("yield")
    agentcmds.yield_(agentcmds.context("yield", project=project, key=key), key)
    assert holders == [agent.instance] and agent.signal() == "released"


def test_agent_stops_3_a_refused_yield_leaves_the_run_open(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, release = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    wait_state(project, ticket, "running")
    code, envelope = agent.run("yield")
    assert envelope["status"] == "needs_action" and "this card is not suspended" in envelope["message"], envelope
    record = read(project, ticket)
    assert suitewarden.is_open(record) and record["state"] == "running"
    release()
    assert finished(project, ticket)["state"] == "passed"


def test_note_leaves_the_ticket_and_task_tells_of_it(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    task = agent.ok("task")
    assert task["workflow"]["suite_warden"] is True and task["test_ticket"] is None
    command, release = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    wait_state(project, ticket, "running")
    agent.ok("note", "Working.")
    task = agent.ok("task")
    assert task["test_ticket"]["ticket"] == ticket and task["test_ticket"]["state"] == "running"

    release()
    finished(project, ticket)
    assert agent.ok("task")["test_ticket"]["state"] == "passed"  # not told yet
    code, envelope = suite(agent, "wait")
    assert envelope["data"]["waiting"] is False and envelope["data"]["result"]["exit_code"] == 0
    assert agent.ok("task")["test_ticket"] is None


# ---------------------------------------------------------------------- partners

def test_a_partner_cannot_ask_for_a_run(project, agents, fake_trello, monkeypatch):
    agent = implementer(project, fake_trello, agents)
    monkeypatch.setenv(partners.ENV_VAR, f"{agent.instance}/{agent.state().task['id']}/1")
    for action, command in (("submit", "true"), ("wait", None), ("status", None), ("cancel", None)):
        code, envelope = suite(agent, action, command=command)
        assert code != 0 and envelope["status"] == "not_owner", (action, envelope)
    assert suitewarden.tickets(project.paths) == []


def test_no_run_and_no_wait_while_a_partner_is_active(project, agents, fake_trello, tmp_path):
    agent = implementer(project, fake_trello, agents)
    command, release = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    process, _ = fake_attempt(project.paths, agent.instance, str(agent.state().task["id"]))
    try:
        for action, given in (("submit", command), ("wait", None)):
            code, envelope = suite(agent, action, command=given)
            assert code != 0 and envelope["status"] == "needs_action" and "partner" in envelope["message"], envelope
        assert [folder.name for folder, _ in suitewarden.tickets(project.paths)] == [ticket]
        assert agent.signal() != "waitingtests"
    finally:
        process.kill()
        process.wait()
    release()
    finished(project, ticket)


@pytest.mark.parametrize("obstacle", ["partner", "hold"])
def test_a_finished_ticket_is_not_read_while_refused(project, agents, fake_trello, tmp_path, obstacle):
    agent = implementer(project, fake_trello, agents)
    command, release = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    release()
    finished(project, ticket)
    task_id = str(agent.state().task["id"])

    def suspend(value):
        instancestate.update_state(project.paths, agent.instance, lambda s: setattr(s, "suspend_requested", value))
    process = None
    if obstacle == "partner":
        process, _ = fake_attempt(project.paths, agent.instance, task_id)
    else:
        suspend({"task_id": task_id, "reason": "hold"})
    try:
        code, envelope = suite(agent, "wait")
        expected = "needs_action" if obstacle == "partner" else "on_hold"
        assert code != 0 and envelope["status"] == expected, envelope
        assert not read(project, ticket)["notified"]
    finally:
        if process is not None:
            process.kill()
            process.wait()
        else:
            suspend(None)
    code, envelope = suite(agent, "wait")
    assert code == 0 and envelope["data"]["waiting"] is False, envelope
    assert read(project, ticket)["notified"]


# ---------------------------------------------------------------------- the user and the queue

def test_the_user_reads_the_queue_and_stops_a_run(project, agents, fake_trello, tmp_path, monkeypatch):
    agent = implementer(project, fake_trello, agents)
    code, envelope = user(monkeypatch, project, "status")
    assert code == 0 and envelope["data"] == {"enabled": True, "queue": []}, envelope

    command, _ = blocker(tmp_path)
    ticket = submit(agent, command)["ticket"]
    wait_state(project, ticket, "running")
    code, envelope = user(monkeypatch, project, "status")
    [row] = envelope["data"]["queue"]
    assert (row["ticket"], row["instance"], row["state"]) == (ticket, agent.instance, "running")

    for argv in (["submit"], ["wait"], ["cancel"]):
        code, envelope = user(monkeypatch, project, *argv)
        assert code != 0 and envelope["status"] == "usage_error", (argv, envelope)
    assert read(project, ticket)["state"] == "running"

    code, envelope = user(monkeypatch, project, "cancel", ticket)
    assert code == 0 and envelope["data"]["state"] == "stopped", envelope
    assert envelope["data"]["result"]["stopped_by_user"] is True
    assert finished(project, ticket)["state"] == "stopped"

    set_setting(project, suite_warden=False)
    code, envelope = user(monkeypatch, project, "status")
    assert code == 0 and envelope["data"]["enabled"] is False
    assert envelope["message"].endswith("the suite warden is off")


def test_the_queue_shows_the_other_participants(project, agents, fake_trello):
    agent = implementer(project, fake_trello, agents)
    other = turn_folder(suiteturns.folder(str(project.settings.get("suite_turn_folder"))))
    ahead = other.add(60, 600)
    try:
        assert other.try_turn()
        ticket = submit(agent, "true")["ticket"]
        wait_state(project, ticket, "waiting")
        code, envelope = suite(agent, "status")
        first, second = envelope["data"]["queue"]
        assert first["position"] == 1 and first["ticket"] is None and first["instance"] is None
        assert second["position"] == 2 and second["ticket"] == ticket
        assert "another participant" in envelope["message"]
    finally:
        other.release_turn()
        ahead.close()
        other.close()
    assert finished(project, ticket)["state"] == "passed"
