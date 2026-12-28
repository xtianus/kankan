"""The partner runner and the ending of attempts (strong-weak T§6.3–§6.4): final statuses and failures, the attempt's
own Unix session and its grandchildren, a refused fork, both ways of producing the report, the partner's environment,
and ``end_attempts`` after its runner died."""
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kankan import auditlog, costs, partners, procutil, tune
from kankan.config import save_config
from kankan.errors import KankanError, Status
from tests.helpers import bind_project, enable_devin
from tests.partner_helpers import (CLAUDE_PARTNER, CODEX_PARTNER, FAKE, SESSION, brief, implementer, record, set_up,
                                   templates, wait_final)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    found = set_up(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def gone(pid_file, timeout=10.0):
    pid = int(open(pid_file).read())
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not procutil.alive(pid, None):
            return True
        time.sleep(0.05)
    return False


def test_an_exit_code_is_a_failure_and_grandchildren_end_with_the_partner(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "grandchild.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
            brief(tmp_path, f"grandchild {pid_file}", "say could not do it", "exit 3"))
    final = wait_final(project, lead)
    assert (final["status"], final["failure"], final["exit_code"]) == ("failed", "exit", 3)
    assert gone(pid_file)  # drained before the final status
    runner = final["runner"]
    assert runner["sid"] == runner["pid"] and runner["sid"] != os.getsid(0)  # a session of its own


def test_a_timeout_stops_the_partner_and_its_grandchildren(project, fake_trello, agents, tmp_path):
    """F§10 test 7: an attempt past its deadline is stopped and counts as failed (`timeout`)."""
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "grandchild.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
            brief(tmp_path, f"grandchild {pid_file}", "write half_done.py x", "sleep 60"))
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    deadline = time.monotonic() + 10
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    partners.change_attempt(folder, lambda r: r.update(deadline=time.time()) is None)  # due now
    final = wait_final(project, lead)
    assert final["status"] == "timeout" and gone(pid_file)
    assert (lead.worktree / "half_done.py").exists()  # the lead decides what to keep


def test_tool_calls_in_sessions_of_their_own_end_with_a_stop(project, fake_trello, agents, tmp_path):
    """T§6.4: the harnesses run tool calls in Unix sessions of their own; they carry the attempt's `KANKAN_PARTNER`,
    which reaches them where the runner's session does not, before the attempt is recorded `stopped`."""
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "tool.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, f"tool {pid_file}", "sleep 60"))
    deadline = time.monotonic() + 10
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    tool = int(pid_file.read_text())
    assert procutil.session_id(tool) != record(project, lead)["runner"]["sid"]
    assert tool in partners.members(record(project, lead))
    stopped = lead.ok("partner", "stop", "--all")["attempts"]
    assert stopped[0]["status"] == "stopped" and gone(pid_file)


def test_a_tool_left_after_the_partner_exits_ends_before_the_final_status(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "tool.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, f"tool {pid_file}", "say done"))
    assert wait_final(project, lead)["status"] == "done" and gone(pid_file, 0.5)


def test_a_timeout_ends_a_tool_in_a_session_of_its_own(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "tool.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, f"tool {pid_file}", "sleep 60"))
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    deadline = time.monotonic() + 10
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    partners.change_attempt(folder, lambda r: r.update(deadline=time.time()) is None)
    assert wait_final(project, lead)["status"] == "timeout" and gone(pid_file, 0.5)


def test_end_attempts_reaches_a_tool_after_its_runner_was_killed(project, fake_trello, agents, tmp_path):
    """A tool in a session of its own, left by a runner killed outright, keeps the attempt alive until it ends."""
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "tool.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
            brief(tmp_path, f"tool {pid_file}", "kill-runner", "exit 0"))
    runner = record(project, lead)["runner"]
    deadline = time.monotonic() + 10
    while procutil.alive(runner["pid"], runner["start"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    task_id = lead.state().task["id"]
    deadline = time.monotonic() + 10
    while partners.session_members(record(project, lead)) and time.monotonic() < deadline:
        time.sleep(0.05)  # the partner exits: only the tool, outside the session, is left
    assert partners.active(project.paths, lead.instance, task_id) == [1]
    assert partners.end_attempts(project.paths, lead.instance, task_id) == {1: "stopped"}
    assert gone(pid_file, 0.5)


def test_a_refused_fork_falls_back_to_brief_mode(project, fake_trello, agents, tmp_path, monkeypatch):
    _, lead = implementer(project, fake_trello, agents)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    assert lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief",
                   brief(tmp_path, "refuse-fork", "say briefed"))["mode"] == "fork"
    final = wait_final(project, lead)
    assert (final["status"], final["mode"], final["mode_reason"]) == ("done", "brief", "fork refused")
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    assert "context.md" in (folder / "prompt.md").read_text()
    assert open(final["report"]).read() == "briefed\n"
    abandoned, = final["abandoned_sessions"]
    assert abandoned not in (final["partner_session"], SESSION)
    store = Path(final["session_store"]) / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", str(lead.worktree))
    assert (store / f"{final['partner_session']}.jsonl").is_file()
    assert not (store / f"{abandoned}.jsonl").exists()


def test_a_fork_stopped_at_once_by_a_usage_limit_does_not_fall_back(project, fake_trello, agents, tmp_path,
                                                                    monkeypatch):
    _, lead = implementer(project, fake_trello, agents)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "limit"))
    final = wait_final(project, lead)
    assert (final["status"], final["failure"], final["mode"]) == ("failed", "usage_limit", "fork")


def test_the_report_is_the_end_of_the_output_without_a_report_placeholder(project, fake_trello, tmp_path, monkeypatch):
    found = set_up(project, fake_trello, monkeypatch, report=False)
    try:
        _, lead = implementer(project, fake_trello, found)
        lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say line one", "say line two"))
        final = wait_final(project, lead)
        assert open(final["report"]).read() == "line one\nline two\n"
    finally:
        found.release_all()


def test_the_partner_environment_has_no_instance_variables(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    env_file = tmp_path / "env.json"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, f"env {env_file}"))
    wait_final(project, lead)
    env = json.loads(env_file.read_text())
    assert not {"KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT"} & set(env)
    assert env["KANKAN_PARTNER"] == f"{lead.instance}/{lead.state().task['id']}/1"


def test_end_attempts_ends_a_partner_whose_runner_was_killed(project, fake_trello, agents, tmp_path):
    """T§6.4: the recorded session reaches the partner and its descendants after the runner died."""
    _, lead = implementer(project, fake_trello, agents)
    pid_file = tmp_path / "grandchild.pid"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
            brief(tmp_path, f"grandchild {pid_file}", "kill-runner", "sleep 60"))
    runner = record(project, lead)["runner"]
    deadline = time.monotonic() + 10
    while procutil.alive(runner["pid"], runner["start"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert record(project, lead)["status"] == "running" and partners.session_members(record(project, lead))
    task_id = lead.state().task["id"]
    assert partners.end_attempts(project.paths, lead.instance, task_id) == {1: "stopped"}
    assert gone(pid_file) and not partners.session_members(record(project, lead))
    assert partners.end_attempts(project.paths, lead.instance, task_id) == {}  # nothing active is left


def test_an_active_record_without_a_process_left_is_lost(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    task_id = lead.state().task["id"]
    folder = partners.task_dir(project.paths, lead.instance, task_id) / "1"
    folder.mkdir(parents=True)
    dead = {"pid": 999999, "start": 1, "sid": 999999}
    (folder / "attempt.json").write_text(json.dumps({"id": 1, "status": "running", "runner": dead,
                                                     "started_at": time.time()}))
    assert partners.active(project.paths, lead.instance, task_id) == []
    assert partners.read_attempt(folder)["status"] == "lost"
    partners.change_attempt(folder, lambda r: r.update(status="running") is None)  # a final status never moves back
    assert partners.read_attempt(folder)["status"] == "lost"


def test_partner_run_refuses_a_directory_that_is_not_a_waiting_attempt(project, tmp_path):
    for target in (tmp_path, partners.root(project.paths) / "x" / "t" / "1"):
        with pytest.raises(KankanError) as err:
            partners.run(str(target), cwd=str(project.paths.repo))
        assert err.value.status == Status.USAGE_ERROR


def test_a_running_runner_is_a_busy_kankan_command(project, fake_trello, agents, tmp_path):
    """T§6.4 and limit-reassign: the stop barrier defers acceptance while a kankan command runs in the agent's tree;
    an adopted runner is one, so a stalled lead's card is not handed over while its partners work."""
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    runner = record(project, lead)["runner"]
    assert procutil.busy_command(runner["pid"])
    # the runner is a child of this process, as an adopted runner is the launcher's: the barrier sees it and defers
    agent = subprocess.Popen(["sleep", "1000"])
    try:
        frozen, reason = procutil.freeze_tree(agent.pid, procutil.start_time(agent.pid), keep=[], own=set(),
                                              deadline=time.monotonic() + 5)
        assert frozen == [] and "Git or kankan command" in reason
        assert not procutil.stopped(agent.pid) and not procutil.stopped(runner["pid"])
    finally:
        agent.kill()
        agent.wait(5)
    lead.ok("partner", "stop", "--all")


def test_a_record_of_another_boot_is_lost_and_its_session_never_signalled(project, fake_trello, agents, tmp_path):
    """After a reboot, a stale record's session id may name an unrelated session: nothing is signalled."""
    from tests.partner_helpers import ended, fake_attempt
    process, folder = fake_attempt(project.paths, "impl-claude-1", "t-0")
    partners.change_attempt(folder, lambda r: r["runner"].update(boot_id="another-boot") is None)
    assert partners.end_attempts(project.paths, "impl-claude-1") == {1: "lost"}
    assert not ended(process, 0.3)
    process.kill()
    process.wait(5)


def test_refused_continuation_does_not_fall_back_to_a_new_session(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say first"))
    wait_final(project, lead)
    lead.ok("partner", "continue", "--id", "1", "--brief",
            brief(tmp_path, "refuse-resume", "say should not run", name="continue.md"))
    result = wait_final(project, lead, 2)
    assert (result["status"], result["failure"], result["mode"]) == ("failed", "resume_refused", "continue")
    listed = {item["id"]: item for item in lead.ok("partner", "list")["attempts"]}
    assert listed[2]["can_continue"] is False
    assert listed[1]["continue_reason"] == listed[2]["continue_reason"] == "resume refused"
    assert CLAUDE_PARTNER in {item["type"] for item in lead.ok("partner", "list")["available"]}


@pytest.mark.parametrize("action,failure", [
    ("limit", "usage_limit"), ("json-limit", "usage_limit"), ("logout", "logged_out"), ("json-logout", "logged_out"),
    ("turn-then-exit", "exit")])
def test_codex_continuation_classifies_real_diagnostics_before_resume_refusal(
        project, fake_trello, agents, tmp_path, action, failure):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say start"))
    wait_final(project, lead)
    lead.ok("partner", "continue", "--id", "1", "--brief", brief(tmp_path, action, name="next.md"))
    assert wait_final(project, lead, 2)["failure"] == failure
    listed = lead.ok("partner", "list")
    if failure == "exit":
        assert listed["attempts"][1]["can_continue"]
        lead.ok("partner", "continue", "--id", "2", "--brief", brief(tmp_path, "say retried", name="retry.md"))
        assert wait_final(project, lead, 3)["status"] == "done"
    else:
        assert {item["continue_reason"] for item in listed["attempts"]} == {"type unavailable"}


def test_timed_out_kept_session_can_be_continued(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    ready = tmp_path / "ready"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
            brief(tmp_path, f"argv {ready}", "sleep 20"))
    end = time.monotonic() + 10
    while not ready.exists() and time.monotonic() < end:
        time.sleep(0.05)
    assert ready.exists()
    folder = Path(record(project, lead)["directory"])
    partners.change_attempt(folder, lambda r: r.update(deadline=time.time()) is None)
    timed_out = wait_final(project, lead)
    assert timed_out["status"] == "timeout" and timed_out["partner_session"]
    lead.ok("partner", "continue", "--id", "1", "--brief", brief(tmp_path, "say recovered", name="next.md"))
    assert wait_final(project, lead, 2)["partner_session"] == timed_out["partner_session"]


def test_codex_cleanup_recovers_the_thread_id_and_only_deletes_its_exact_rollout(project, tmp_path, monkeypatch):
    instance, task = "impl-codex-1", "task-1"
    directory = partners.task_dir(project.paths, instance, task) / "1"
    directory.mkdir(parents=True)
    store = tmp_path / "captured"
    wrong_store = tmp_path / "current"
    monkeypatch.setenv("CODEX_HOME", str(wrong_store))
    for root in (store, wrong_store):
        sessions = root / "sessions" / "2026" / "12" / "18"
        sessions.mkdir(parents=True)
        for suffix in ("partner.jsonl", "not-partner.jsonl", "lead.jsonl"):
            (sessions / f"rollout-2026-12-18T12-00-00-{suffix}").write_text(suffix)
    (directory / "output.log").write_text('{"type":"thread.started","thread_id":"partner"}\n')
    (directory / "attempt.json").write_text(json.dumps({
        "id": 1, "status": "lost", "harness": "codex", "mode": "fork", "session": "lead",
        "partner_session": None, "session_store": str(store), "worktree": str(project.paths.repo),
    }))
    assert partners.instances_with_sessions(project.paths) == [instance]
    partners.end_attempts(project.paths, instance, delete_sessions=True)
    assert partners.read_attempt(directory)["session_deleted"]
    assert {p.name for p in (store / "sessions").rglob("*.jsonl")} == {
        "rollout-2026-12-18T12-00-00-not-partner.jsonl", "rollout-2026-12-18T12-00-00-lead.jsonl",
    }
    assert len(list((wrong_store / "sessions").rglob("*.jsonl"))) == 3


# ---------------------------------------------------------------------- the token count (card-cost T§4)

def conversations(project, lead):
    """The card's partner entries, by attempt number."""
    ledger = costs.load(project.paths, lead.state().task["card"])
    return {int(key.rsplit("/", 1)[1]): entry for key, entry in ledger["conversations"].items()}


def usage(model, *numbers):
    return {model: dict(zip(("input", "cache_write", "cache_read", "output"), numbers))}


def cost_events(project):
    return [e for e in auditlog.read(project.paths) if e["event"] == "cost_failed"]


@pytest.mark.parametrize("partner", [CLAUDE_PARTNER, CODEX_PARTNER])
def test_the_runner_counts_the_partner_before_its_final_status(project, fake_trello, agents, tmp_path, partner):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", partner, "--brief",
            brief(tmp_path, "usage model-a 10 20 30 40", "usage model-a 1 2 3 4", "usage model-b 5 0 0 7"))
    assert wait_final(project, lead)["status"] == "done"
    entry = conversations(project, lead)[1]
    assert (entry["state"], entry["worker"], entry["row"], entry["type"]) == ("counted", "partners", "impl", partner)
    assert entry["usage"] == {**usage("model-a", 11, 22, 33, 44), **usage("model-b", 5, 0, 0, 7)}
    assert (entry["requests"], entry["missing"], len(entry["sessions"])) == (3, None, 1)


def test_a_failed_read_for_the_count_leaves_the_final_status_and_the_report(project, monkeypatch):
    """The runner runs here, its partner faked: the read made only for the count fails once."""
    folder = partners.task_dir(project.paths, "impl-claude-1", "t-0") / "1"
    folder.mkdir(parents=True)
    (folder / "attempt.json").write_text(json.dumps({"id": 1, "status": "starting", "runner": None, "card": "a" * 24,
                                                     "started_at": time.time()}))
    real, broken = partners.read_attempt, []

    def read(directory):
        if broken:
            broken.pop()
            raise OSError("cannot be read")
        return real(directory)

    def run_partner(paths, directory, record, stop):
        (directory / "report.md").write_text("all done")
        broken.append(True)
        return {"status": "done", "exit_code": 0, "report": str(directory / "report.md")}
    monkeypatch.setattr(partners, "read_attempt", read)
    monkeypatch.setattr(partners, "_run_partner", run_partner)
    handler = signal.getsignal(signal.SIGTERM)
    try:
        assert partners.run(str(folder), cwd=str(project.paths.repo)) == 0
    finally:
        signal.signal(signal.SIGTERM, handler)
    final = real(folder)
    assert not broken and (final["status"], Path(final["report"]).read_text()) == ("done", "all done")
    assert [e["operation"] for e in cost_events(project)] == ["count_attempt"]


@pytest.mark.parametrize("partner", [CLAUDE_PARTNER, CODEX_PARTNER])
def test_a_continued_attempt_counts_only_its_own_requests(project, fake_trello, agents, tmp_path, partner):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", partner, "--brief", brief(tmp_path, "usage model-a 10 0 0 1"))
    assert wait_final(project, lead)["status"] == "done"
    lead.ok("partner", "continue", "--id", "1", "--brief",
            brief(tmp_path, "usage model-a 200 0 0 2", name="again.md"))
    assert wait_final(project, lead, 2)["status"] == "done"
    found = conversations(project, lead)
    assert found[1]["usage"] == usage("model-a", 10, 0, 0, 1)
    assert found[2]["usage"] == usage("model-a", 200, 0, 0, 2)
    assert found[1]["sessions"] == found[2]["sessions"]


def test_a_partner_without_any_record_is_not_found(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say done"))
    assert wait_final(project, lead)["status"] == "done"
    entry = conversations(project, lead)[1]
    assert (entry["state"], entry["usage"], entry["missing"]) == ("counted", {}, "not_found")


def test_a_partner_that_ended_before_asking_anything_misses_nothing(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "logout"))
    assert wait_final(project, lead)["failure"] == "logged_out"
    entry = conversations(project, lead)[1]
    assert (entry["state"], entry["usage"], entry["missing"]) == ("counted", {}, None)


def test_a_failing_count_leaves_the_final_status_and_the_cleanup_alone(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    card = lead.state().task["card"]
    costs.folder(project.paths).mkdir(parents=True, exist_ok=True)
    ledger = costs.folder(project.paths) / f"{card}.json"
    ledger.write_text("damaged")
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "usage model-a 1 1 1 1"))
    final = wait_final(project, lead)
    assert (final["status"], final["exit_code"]) == ("done", 0)
    assert {e["operation"] for e in cost_events(project)} == {"start_attempt", "count_attempt"}
    transcript = (Path(final["session_store"]) / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", str(lead.worktree))
                  / f"{final['partner_session']}.jsonl")
    assert transcript.is_file()
    partners.remove_task(project.paths, lead.instance, lead.state().task["id"])
    assert not transcript.exists() and ledger.read_text() == "damaged"


def test_the_export_of_a_devin_run_is_counted(project, fake_trello, agents, agent_path, tmp_path, monkeypatch):
    """T§4: the runner reads the session only from the export, which it captures after the run."""
    enable_devin(agent_path)
    devin_partner = "devin-swe21-medium"
    project.cfg.agents["partners"] = [devin_partner]
    save_config(project.paths, project.cfg)
    devin = [sys.executable, FAKE, "--permission-mode", "dangerous", "--model", "{model}", "--export", "{export}"]
    data = {**templates(), "devin": {"partner": devin, "partner_continue": devin + ["-r", "{session}"]}}
    (project.paths.repo / tune.TUNE_DIR / "agents.json").write_text(json.dumps(data))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", devin_partner, "--brief", brief(tmp_path, "usage swe 9 0 5 3"))
    final = wait_final(project, lead)
    assert final["status"] == "done"
    entry = conversations(project, lead)[1]
    assert entry["usage"] == usage("swe", 9, 0, 5, 3) and entry["missing"] is None
    assert entry["sessions"] == [final["partner_session"]]
