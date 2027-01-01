"""The Inspector's isolated worker (inspector technical §2): the private snapshot, registration, the harness run with a
bounded deadline, the parsed report, the redacted transcript, polling, stopping and cleanup."""
import dataclasses
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kankan import adapters, cards, clock, gitutil, inspector_run, inspectorstate, procutil
from kankan.refstore import card_ref
from kankan.inspectorstate import Attempt
from tests.helpers import bind_project

TOKEN = "sk-planted0123456789abcdef"
TWO_LINES = "two\nlines"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def harness(tmp_path, monkeypatch):
    """The adapter's ``inspector`` invocation is a Python script whose behaviour the test writes."""
    script = tmp_path / "fake_harness.py"
    source = tmp_path / "claude-login"
    source.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(source))
    worker = """import dataclasses, sys
from kankan import adapters, inspector_run

def load(checkout, name):
    return dataclasses.replace(
        adapters.load_adapter(checkout, "claude"),
        inspector=[sys.executable, sys.argv[2], "{model}", "{effort}"],
    )

inspector_run.load_adapter = load
sys.exit(inspector_run.worker_main(sys.argv[1]))
"""
    monkeypatch.setattr(inspector_run.build, "command",
                        lambda command, folder: [sys.executable, "-c", worker, folder, str(script)])

    def write(body, *, stream_json=False, shipped_arguments=False):
        if stream_json:
            stream_worker = worker.replace('"{effort}"]', '"{effort}", "--input-format", "stream-json"]')
            monkeypatch.setattr(inspector_run.build, "command",
                                lambda command, folder: [sys.executable, "-c", stream_worker, folder, str(script)])
        if shipped_arguments:
            shipped_worker = worker.replace('"{model}", "{effort}"]',
                                            '*adapters.load_adapter(checkout, name).inspector[1:]]')
            monkeypatch.setattr(inspector_run.build, "command",
                                lambda command, folder: [sys.executable, "-c", shipped_worker, folder, str(script)])
        script.write_text("import sys, time\nprompt = sys.stdin.read()\n" + body)
    return write


def report_block(data):
    return f"{inspector_run.REPORT_OPEN}\n{json.dumps(data)}\n{inspector_run.REPORT_CLOSE}\n"


ACTIONABLE = {"verdict": "actionable", "title": "Fix the flaky delivery", "symptom": "s", "cause": "c",
              "evidence": "e", "prompt": "p", "verification": "v", "responsible": None}


def occurrence(project, *, card_id="card1", revision=True, deadline=None, status="reserved", harness="codex",
               agent_type="codex-gpt61terra-medium"):
    """An occurrence with a reserved attempt, pinned at the repository's HEAD."""
    head = gitutil.rev(project.main_checkout, "HEAD")
    attempt = Attempt(id="a1", agent_type=agent_type, harness=harness, model="m", effort="low",
                      settings_key="analysis", deadline=deadline if deadline is not None else time.time() + 120,
                      reserved_at=clock.iso(clock.now()), status=status)

    def make(journal):
        occ = journal.new_occurrence(card_id, "inactivity", clock.iso(clock.now()), revision=head if revision else None)
        occ.state = inspectorstate.RUNNING
        occ.attempt = attempt
        return occ.id
    occ_id = inspectorstate.update(project.paths, make)
    if revision:
        ref = inspectorstate.pinned_ref(occ_id)
        gitutil.run(project.main_checkout, ["update-ref", ref, head])
        inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ_id], "pinned_ref", ref))
    return occ_id, attempt


def attempt_of(project, occ_id):
    return inspectorstate.load(project.paths).occurrences[occ_id].attempt


def launch_worker(project, occ_id, attempt, brief="the brief"):
    folder = inspector_run.prepare(project, occ_id, attempt, brief)
    workers = []
    popen = subprocess.Popen

    def track_worker(*args, **kwargs):
        worker = popen(*args, **kwargs)
        workers.append(worker)
        return worker

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(inspector_run.subprocess, "Popen", track_worker)
        inspector_run.launch(project, occ_id, attempt.id)
    [worker] = workers
    return folder, worker


def run_worker(project, occ_id, attempt, brief="the brief"):
    folder, worker = launch_worker(project, occ_id, attempt, brief)
    try:
        return folder, worker.wait(timeout=15)
    finally:
        if worker.poll() is None:
            inspector_run.stop(project, occ_id)
            worker.wait(timeout=5)


# ---------------------------------------------------------------------------------------------- prepare

def test_prepare_copies_committed_files_only(project):
    repo = project.main_checkout
    (repo / "committed.txt").write_text("committed\n")
    os.symlink("../../outside", repo / "escape")
    os.symlink("committed.txt", repo / "inside")
    gitutil.run(repo, ["add", "committed.txt", "escape", "inside"])
    gitutil.run(repo, ["commit", "-qm", "files"])
    (repo / "committed.txt").write_text("dirty\n")
    (repo / "untracked.txt").write_text("untracked\n")
    occ_id, attempt = occurrence(project)
    folder = inspector_run.prepare(project, occ_id, attempt, f"brief with {TOKEN}")
    src = folder / "src"
    assert (src / "committed.txt").read_text() == "committed\n"
    assert not (src / "untracked.txt").exists() and not (src / ".git").exists()
    assert not (src / "escape").is_symlink() and (src / "inside").is_symlink()
    assert TOKEN not in (folder / "brief.md").read_text() and TOKEN not in (folder / "prompt.txt").read_text()
    assert inspector_run.REPORT_OPEN in (folder / "prompt.txt").read_text()


def test_prepare_redacts_default_claude_login_values(project, tmp_path, monkeypatch):
    home = tmp_path / "home"
    login = home / ".claude" / ".credentials.json"
    login.parent.mkdir(parents=True)
    secret = "plain-fixture-secret-with-no-token-prefix"
    login.write_text(json.dumps({"accessToken": secret}))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    occ_id, attempt = occurrence(project)
    folder = inspector_run.prepare(project, occ_id, attempt, f"credential from error evidence: {secret}")
    assert "[redacted]" in (folder / "brief.md").read_text()
    assert secret not in (folder / "prompt.txt").read_text()


def test_prepare_without_revision_says_the_evidence_is_the_boards(project):
    occ_id, attempt = occurrence(project, revision=False)
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    assert not (folder / "src").exists()
    assert "board's alone" in (folder / "prompt.txt").read_text()


# ---------------------------------------------------------------------------------------- registration

def test_worker_refuses_an_attempt_that_is_not_current(project, harness):
    harness("print('never run')\n")
    occ_id, attempt = occurrence(project)
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ_id].attempt, "id", "other"))
    assert inspector_run.worker_main(str(folder), cwd=str(project.main_checkout)) == 1
    assert not (folder / "transcript.txt").exists()


def test_worker_refuses_an_attempt_past_its_deadline(project, harness):
    harness("print('never run')\n")
    occ_id, attempt = occurrence(project, deadline=time.time() - 1)
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    code = inspector_run.worker_main(str(folder), cwd=str(project.main_checkout))
    assert code == 1 and attempt_of(project, occ_id).status == "reserved"


# ------------------------------------------------------------------------------------------------ outcomes

def test_a_valid_report_is_done_and_its_result_readable(project, harness):
    harness(f"print('thinking')\nprint({report_block(dict(ACTIONABLE, cause='uses ' + TOKEN))!r})\n")
    occ_id, attempt = occurrence(project)
    folder, code = run_worker(project, occ_id, attempt)
    assert code == 0 and inspector_run.poll(project, occ_id) == "done"
    result = inspector_run.read_result(project, occ_id, attempt.id)
    assert result["verdict"] == "actionable" and result["title"] == "Fix the flaky delivery"
    assert TOKEN not in json.dumps(result) and TOKEN not in (folder / "transcript.txt").read_text()
    assert "exit status: 0" in (folder / "transcript.txt").read_text()


@pytest.mark.parametrize("name", ["agy", "agy3p"])
@pytest.mark.parametrize("status,expected", [("SUCCESS", "done"), ("ERROR", "unusable")])
def test_stream_json_worker_checks_the_result_status(project, harness, status, expected, name):
    event = {"event": "result", "result": {"status": status, "response": report_block(ACTIONABLE)}}
    harness("import json\n"
            'assert "the brief" in json.loads(prompt)["message"]["content"]\n'
            f"print({json.dumps(event)!r})\n", stream_json=True)
    occ_id, attempt = occurrence(project, harness=name)
    run_worker(project, occ_id, attempt)
    assert attempt_of(project, occ_id).status == expected


def test_worker_uses_private_login_and_redacts_refreshed_credentials(project, harness, monkeypatch, tmp_path):
    source = Path(os.environ["CLAUDE_CONFIG_DIR"]) / ".credentials.json"
    original = "fixture-original-credential"
    refreshed = "fixture-refreshed-credential"
    source.write_text(json.dumps({"accessToken": original}))
    injected = tmp_path / "inherited-settings"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(injected))
    monkeypatch.setenv("KANKAN_TEST_HOST_SECRET", "must-not-be-inherited")
    harness(f"""\
import json, os
from pathlib import Path
home = Path(os.environ["HOME"])
config = Path(os.environ["CLAUDE_CONFIG_DIR"])
work = Path.cwd()
assert home != {str(source.parent)!r}
assert config != {str(source.parent)!r}
assert Path(os.environ["TMPDIR"]).name == "tmp"
assert Path(os.environ["TMPDIR"]).parent == home.parent
assert os.environ.get("XDG_CONFIG_HOME") != {str(injected)!r}
assert "KANKAN_TEST_HOST_SECRET" not in os.environ
assert not any((parent / ".git").exists() for parent in (work, *work.parents))
assert sys.argv[1:] == ["m", "low"]
login = config / ".credentials.json"
assert not login.is_symlink()
assert json.loads(login.read_text()) == {{"accessToken": {original!r}}}
login.write_text(json.dumps({{"accessToken": {refreshed!r}}}))
print({report_block(dict(ACTIONABLE, evidence=f"{original} {refreshed}"))!r})
""")
    occ_id, attempt = occurrence(project)
    folder, code = run_worker(project, occ_id, attempt)
    assert code == 0 and inspector_run.poll(project, occ_id) == "done"
    assert json.loads(source.read_text()) == {"accessToken": original}
    result = inspector_run.read_result(project, occ_id, attempt.id)
    assert result is not None
    for secret in (original, refreshed):
        assert secret not in json.dumps(result)
        assert secret not in (folder / "transcript.txt").read_text()


def test_the_last_report_block_counts(project, harness):
    first = report_block({"verdict": "inconclusive", "checked": "a", "missing": "b"})
    harness(f"print({first!r})\nprint({report_block(ACTIONABLE)!r})\n")
    occ_id, attempt = occurrence(project)
    run_worker(project, occ_id, attempt)
    assert inspector_run.read_result(project, occ_id, attempt.id)["verdict"] == "actionable"


@pytest.mark.parametrize("body", [
    "print('no report at all')\n",
    f"print({report_block({'verdict': 'actionable', 'title': 'only a title'})!r})\n",
    f"print({report_block(dict(ACTIONABLE, title=TWO_LINES))!r})\n",
    f"print('{inspector_run.REPORT_OPEN}')\nprint('x' * {inspector_run.REPORT_MAX_BYTES + 10})\n"
    f"print('{inspector_run.REPORT_CLOSE}')\n",
])
def test_a_missing_or_invalid_report_is_unusable(project, harness, body):
    harness(body)
    occ_id, attempt = occurrence(project)
    run_worker(project, occ_id, attempt)
    assert attempt_of(project, occ_id).status == "unusable"


def test_a_failed_exit_without_report_is_exited(project, harness):
    harness("print('crash')\nsys.exit(3)\n")
    occ_id, attempt = occurrence(project)
    run_worker(project, occ_id, attempt)
    found = attempt_of(project, occ_id)
    assert found.status == "exited" and found.exit_code == 3


def test_a_usage_limit_is_a_temporary_block(project, harness):
    harness("print(\"You've hit your usage limit · resets 7pm\")\nsys.exit(1)\n")
    occ_id, attempt = occurrence(project)
    run_worker(project, occ_id, attempt)
    found = attempt_of(project, occ_id)
    assert found.status == "blocked" and found.blocked == "usage_limit"


def test_the_deadline_ends_the_run_as_timeout(project, harness):
    harness("time.sleep(30)\n")
    occ_id, attempt = occurrence(project, deadline=time.time() + 1.5)
    started = time.monotonic()
    run_worker(project, occ_id, attempt)
    assert attempt_of(project, occ_id).status == "timeout" and time.monotonic() - started < 15


# ----------------------------------------------------------------------------------- polling and cleanup

def test_poll_turns_a_dead_registered_worker_into_exited(project):
    occ_id, _ = occurrence(project)
    dead = subprocess.Popen([sys.executable, "-c", "pass"])
    dead.wait()

    def register(journal):
        attempt = journal.occurrences[occ_id].attempt
        attempt.status, attempt.pid, attempt.boot_id = "running", dead.pid, procutil.boot_id()
    inspectorstate.update(project.paths, register)
    assert inspector_run.poll(project, occ_id) == "exited"


def test_poll_removes_private_scratch_before_returning_a_final_status(project):
    occ_id, attempt = occurrence(project, status="exited")
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    login = folder / "scratch" / "home" / ".credentials.json"
    login.parent.mkdir(parents=True)
    login.write_text("{}")
    assert inspector_run.poll(project, occ_id) == "exited"
    assert not (folder / "scratch").exists()


def test_poll_of_a_reserved_attempt_never_launched_waits_then_exits(project, monkeypatch):
    occ_id, _ = occurrence(project)
    assert inspector_run.poll(project, occ_id) == "reserved"
    monkeypatch.setattr(inspector_run, "LAUNCH_GRACE_SECONDS", -1)
    assert inspector_run.poll(project, occ_id) == "exited"


def test_poll_past_the_deadline_is_timeout(project):
    occ_id, _ = occurrence(project)
    inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ_id].attempt, "deadline", time.time() - 1))
    assert inspector_run.poll(project, occ_id) == "timeout"


def test_cleanup_removes_the_files_and_the_pinned_ref(project):
    occ_id, attempt = occurrence(project)
    inspector_run.prepare(project, occ_id, attempt, "brief")
    inspector_run.cleanup(project.paths, occ_id)
    assert not inspectorstate.occurrence_dir(project.paths, occ_id).exists()
    assert gitutil.rev(project.main_checkout, inspectorstate.pinned_ref(occ_id)) is None


def test_available_needs_a_template_and_its_program():
    base = adapters.load_adapter(None, "claude")
    assert not inspector_run.available(dataclasses.replace(base, inspector=[]))
    assert inspector_run.available(dataclasses.replace(base, inspector=[sys.executable, "-"]))
    assert not inspector_run.available(dataclasses.replace(base, inspector=["no-such-program-xyz"]))


@pytest.mark.parametrize("action", ["poll", "stop", "destroy"])
def test_a_dead_workers_harness_is_ended_before_the_retry(project, action):
    occ_id, attempt = occurrence(project)
    folder = inspector_run.attempt_dir(project.paths, occ_id, attempt.id)
    folder.mkdir(parents=True, exist_ok=True)
    child_file = folder / "child.pid"
    spawn = ("import subprocess, sys; child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
             " cwd=sys.argv[1]); open(sys.argv[2], 'w').write(str(child.pid))")
    worker = subprocess.Popen([sys.executable, "-c", spawn, str(folder), str(child_file)], start_new_session=True)
    worker.wait()  # the worker is gone, its harness (the child) is not
    child = int(child_file.read_text())
    assert procutil.alive(child, None)

    def register(journal):
        attempt = journal.occurrences[occ_id].attempt
        attempt.status, attempt.pid, attempt.boot_id = "running", worker.pid, procutil.boot_id()
    inspectorstate.update(project.paths, register)
    if action == "poll":
        assert inspector_run.poll(project, occ_id) == "exited"
    elif action == "stop":
        inspector_run.stop(project, occ_id)
    else:
        inspector_run.stop_paths(project.paths, occ_id)
    assert not procutil.alive(child, None) or procutil.is_zombie(child)


def test_launch_alive(project, monkeypatch):
    occ_id, attempt = occurrence(project)
    folder = inspector_run.attempt_dir(project.paths, occ_id, attempt.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "launch.json").write_text(json.dumps({"pid": 99999999, "start": 1, "boot_id": procutil.boot_id()}))
    assert not inspector_run.launch_alive(project.paths, occ_id, attempt)
    monkeypatch.setattr(procutil, "alive", lambda pid, start: True)
    monkeypatch.setattr(procutil, "session_id", lambda pid: pid)
    assert inspector_run.launch_alive(project.paths, occ_id, attempt)


def test_a_launch_record_that_cannot_be_written_ends_the_spawned_worker(project, monkeypatch):
    occ_id, attempt = occurrence(project)
    inspector_run.prepare(project, occ_id, attempt, "brief")
    spawned = []
    monkeypatch.setattr(inspector_run.build, "command",
                        lambda *args: [sys.executable, "-c", "import time; time.sleep(60)"])

    def refuse(path, payload):
        spawned.append(payload["pid"])
        raise OSError("disk full")
    monkeypatch.setattr(inspector_run, "atomic_write_json", refuse)
    with pytest.raises(OSError, match="disk full"):
        inspector_run.launch(project, occ_id, attempt.id)
    assert spawned and (not procutil.alive(spawned[0], None) or procutil.is_zombie(spawned[0]))


def test_cleanup_fails_while_the_pinned_ref_remains(project, monkeypatch):
    occ_id, attempt = occurrence(project)
    real = gitutil.run

    def refuse(repo, args, *rest, **kwargs):
        if args[:2] == ["update-ref", "-d"]:
            return subprocess.CompletedProcess(args, 1, "", "cannot lock ref")
        return real(repo, args, *rest, **kwargs)
    monkeypatch.setattr(inspector_run.gitutil, "run", refuse)
    with pytest.raises(OSError, match="pinned ref"):
        inspector_run.cleanup(project.paths, occ_id)
    monkeypatch.undo()
    inspector_run.cleanup(project.paths, occ_id)  # a retry succeeds; a ref that is absent is not a failure
    inspector_run.cleanup(project.paths, occ_id)


def test_large_output_keeps_only_tail_and_report(project, harness):
    harness(f"print('x' * {inspector_run.TRANSCRIPT_MAX_BYTES * 3})\nprint({report_block(ACTIONABLE)!r})\n")
    occ_id, attempt = occurrence(project)
    folder, code = run_worker(project, occ_id, attempt)
    assert code == 0 and attempt_of(project, occ_id).status == "done"
    assert inspector_run.read_result(project, occ_id, attempt.id)["verdict"] == "actionable"
    transcript = (folder / "transcript.txt").read_bytes()
    assert len(transcript.split(b"\n\n", 1)[1]) <= inspector_run.TRANSCRIPT_MAX_BYTES
    assert not list(folder.rglob("output.log"))


def test_abrupt_worker_scratch_is_removed_by_occurrence_cleanup(project):
    from kankan import modelcheck
    occ_id, attempt = occurrence(project)
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    sandbox = modelcheck.inspector_sandbox(None, parent=folder / "scratch")
    work = Path(sandbox.work.name)
    assert work.is_dir()
    assert Path(sandbox.home.name) == folder / "scratch" / "home"
    (Path(sandbox.work.name) / "leftover").write_text("data")
    inspector_run.cleanup(project.paths, occ_id)
    assert not folder.exists()
    assert not work.exists()


@pytest.mark.parametrize("event", ["exit", "timeout", "stop", "stop_interrupted", "timeout_then_stop", "worker_killed"])
def test_supervision_reaps_reparented_harness_processes(project, harness, tmp_path, event):
    marker = tmp_path / "descendant"
    body = f"""\
import os, signal
from pathlib import Path
if os.fork() == 0:
    os.setsid()
    if os.fork() != 0:
        os._exit(0)
    os.chdir("/")
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    ready = Path({str(marker)!r})
    staging = ready.with_suffix(".tmp")
    staging.write_text(str(os.getpid()))
    staging.rename(ready)
    time.sleep(60)
while not Path({str(marker)!r}).exists():
    time.sleep(0.01)
"""
    harness(body + ("sys.exit(0)\n" if event == "exit" else "time.sleep(60)\n"))
    deadline = time.time() + 3 if event == "timeout" else None
    occ_id, attempt = occurrence(project, deadline=deadline)
    unrelated = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    folder, worker = launch_worker(project, occ_id, attempt)
    try:
        until = time.monotonic() + 5
        while not marker.exists() and time.monotonic() < until:
            time.sleep(0.02)
        descendant = int(marker.read_text())
        original = procutil.start_time(descendant)
        assert original is not None
        if event == "worker_killed":
            worker.kill()
        elif event == "stop":
            inspector_run.stop_paths(project.paths, occ_id)
        elif event in ("stop_interrupted", "timeout_then_stop"):
            launch = json.loads((folder / "launch.json").read_text())
            inspector_run.atomic_write_json(folder / "supervisor-stop.json",
                                            {"generation": launch["generation"],
                                             "suspend": event == "stop_interrupted"})
            if event == "timeout_then_stop":
                inspector_run.stop_paths(project.paths, occ_id)
        worker.wait(timeout=15)
        status = inspector_run.poll(project, occ_id)
        until = time.monotonic() + 10
        while status == "running" and time.monotonic() < until:
            time.sleep(0.05)
            status = inspector_run.poll(project, occ_id)
        assert status == {"exit": "unusable", "timeout": "timeout", "stop": "reserved",
                          "stop_interrupted": "reserved", "timeout_then_stop": "timeout",
                          "worker_killed": "exited"}[event]
        assert not procutil.alive(descendant, original)
        assert unrelated.poll() is None
        assert not (folder / "scratch").exists()
        inspector_run.cleanup(project.paths, occ_id)
        assert not folder.exists()
    finally:
        if worker.poll() is None:
            worker.kill()
            worker.wait(timeout=5)
        unrelated.terminate()
        unrelated.wait(timeout=5)


def test_cleanup_record_must_match_the_authorized_supervisor(project, monkeypatch):
    occ_id, attempt = occurrence(project, status="running")
    folder = inspector_run.prepare(project, occ_id, attempt, "brief")
    boot_id = procutil.boot_id()
    launch = {"pid": 99999998, "start": 10, "boot_id": boot_id, "generation": "current"}
    auth = {**launch, "pid": 99999999, "start": 11}
    for name, record in (
        ("launch.json", launch),
        ("supervisor.json", auth),
        ("supervisor-result.json", {**auth, "start": 12, "clean": True, "exit_code": 0}),
    ):
        (folder / name).write_text(json.dumps(record))
    assert inspector_run.poll(project, occ_id) == "running"
    assert inspectorstate.load(project.paths).occurrences[occ_id].wait == inspector_run.CLEANUP_WAIT
    with pytest.raises(OSError, match=inspector_run.CLEANUP_WAIT):
        inspector_run.stop_paths(project.paths, occ_id)
    with pytest.raises(OSError, match=inspector_run.CLEANUP_WAIT):
        inspector_run.cleanup(project.paths, occ_id)
    assert (folder / "supervisor.json").exists()
    monkeypatch.setattr(procutil, "boot_id", lambda: "new-boot")
    assert inspector_run.poll(project, occ_id) == "reserved"
    resumed = inspectorstate.load(project.paths).occurrences[occ_id]
    assert resumed.attempt.suspended and not resumed.retried
    assert resumed.wait is None
    inspector_run.cleanup(project.paths, occ_id)
    assert not folder.exists()


def test_unavailable_reason_distinguishes_unsupported_and_missing_program():
    base = adapters.load_adapter(None, "claude")
    unsupported = inspector_run.unavailable_reason(dataclasses.replace(base, inspector=[]))
    missing = inspector_run.unavailable_reason(
        dataclasses.replace(base, inspector=["no-such-inspector-program-xyz"]))
    assert unsupported
    assert missing
    assert unsupported != missing
    assert inspector_run.unavailable_reason(dataclasses.replace(base, inspector=[sys.executable, "-"])) is None


def test_same_harness_worker_isolated_from_running_source(project, fake_trello, harness, tmp_path):
    source_session = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "source-session.json"
    source_session.write_text('{"session": "source-session-id"}')
    source_input = tmp_path / "source-input"
    ready = tmp_path / "source-ready"
    observed = tmp_path / "inspector-observed.json"
    release = tmp_path / "inspector-release"
    source_code = """import os, select, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(str(os.getpid()))
while True:
    if select.select([sys.stdin], [], [], 0.05)[0]:
        data = os.read(0, 4096)
        if data:
            Path(sys.argv[2]).write_bytes(data)
        else:
            break
"""
    card = fake_trello.add_card(project.cfg.lists["impl"], "Failed source card")
    claim = cards.Record(card=card["id"], short=card["shortLink"], stage="impl", holder="impl-claude-1",
                         assignment="source-assignment", held="active", session="source-session-id",
                         holder_type="claude-opus55-medium", claim_order=1)
    claim_ref = card_ref(claim.card)
    project.refs.create(claim_ref, project.refs.write_blob(claim.to_dict()))
    original_claim = project.refs.read(claim_ref)
    assert original_claim is not None
    source = subprocess.Popen([sys.executable, "-c", source_code, str(ready), str(source_input)],
                              stdin=subprocess.PIPE, start_new_session=True)
    worker = None
    occ_id = None
    try:
        until = time.monotonic() + 5
        while not ready.exists() and time.monotonic() < until:
            time.sleep(0.02)
        assert ready.exists()
        harness(f'''\
import json, os
from pathlib import Path
Path({str(observed)!r}).write_text(json.dumps({{
    "pid": os.getpid(), "sid": os.getsid(0), "home": os.environ["HOME"],
    "config": os.environ["CLAUDE_CONFIG_DIR"], "tmp": os.environ["TMPDIR"],
    "cwd": os.getcwd(), "argv": sys.argv[1:], "prompt": prompt,
    "copied_session": (Path(os.environ["CLAUDE_CONFIG_DIR"]) / "source-session.json").exists(),
}}))
while not Path({str(release)!r}).exists():
    time.sleep(0.02)
print({report_block(ACTIONABLE)!r})
''', shipped_arguments=True)
        occ_id, attempt = occurrence(project, card_id=claim.card, harness="claude", agent_type="claude-test-low")

        def attribute(journal):
            occ = journal.occurrences[occ_id]
            occ.harness = "claude"
            occ.agent_type = claim.holder_type
            occ.instance = claim.holder
            occ.task_id = claim.assignment
        inspectorstate.update(project.paths, attribute)
        folder, worker = launch_worker(project, occ_id, attempt, "isolation test brief")
        until = time.monotonic() + 10
        while not observed.exists() and time.monotonic() < until:
            time.sleep(0.02)
        assert observed.exists()
        assert project.refs.read(claim_ref) == original_claim
        assert source.poll() is None
        release.touch()
        assert worker.wait(timeout=15) == 0
        assert inspector_run.poll(project, occ_id) == "done"
        result = json.loads(observed.read_text())
        assert not result["copied_session"]
        assert result["pid"] != source.pid
        assert result["sid"] != os.getsid(source.pid)
        assert result["argv"] == [
            "-p", "--no-session-persistence", "--model", "m", "--effort", "low",
            "--permission-mode", "plan", "--tools", "Read,Glob,Grep",
            "--setting-sources", "", "--strict-mcp-config",
        ]
        assert "isolation test brief" in result["prompt"]
        assert Path(result["home"]).parent == folder / "scratch"
        assert Path(result["tmp"]).parent == folder / "scratch"
        assert Path(result["config"]).is_relative_to(Path(result["home"]))
        assert Path(result["config"]) != Path(os.environ["CLAUDE_CONFIG_DIR"])
        assert Path(result["cwd"]).name.startswith("kankan-inspector-")
        assert not Path(result["cwd"]).exists()
        inspector_run.cleanup(project.paths, occ_id)
        assert project.refs.read(claim_ref) == original_claim
        assert source.poll() is None
        assert source_session.read_text() == '{"session": "source-session-id"}'
        assert not source_input.exists()
    finally:
        try:
            if worker is not None and worker.poll() is None:
                release.touch()
                inspector_run.stop(project, occ_id)
                worker.wait(timeout=5)
        finally:
            source.terminate()
            source.wait(timeout=5)
            source.stdin.close()
