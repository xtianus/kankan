"""The Inspector's isolated worker (inspector technical §2): the private snapshot, registration, the harness run with a
bounded deadline, the parsed report, the redacted transcript, polling, stopping and cleanup."""
import dataclasses
import json
import os
import subprocess
import sys
import time

import pytest

from kankan import adapters, clock, gitutil, inspector_run, inspectorstate, procutil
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
    real = adapters.load_adapter

    def load(main_checkout, name):
        return dataclasses.replace(real(main_checkout, "claude"), inspector=[sys.executable, str(script),
                                                                             "{model}", "{effort}"])
    monkeypatch.setattr(inspector_run, "load_adapter", load)
    # the real sandbox cannot run everywhere (an LXC container refuses its /proc): the harness runs bare here
    monkeypatch.setattr(inspector_run, "sandboxed", lambda argv, **kwargs: argv)
    # the worker ends its own session's other processes: in pytest that would be the test session
    monkeypatch.setattr(procutil, "terminate_session", lambda *args, **kwargs: [])

    def write(body):
        script.write_text("import sys, time\nprompt = sys.stdin.read()\n" + body)
    return write


def report_block(data):
    return f"{inspector_run.REPORT_OPEN}\n{json.dumps(data)}\n{inspector_run.REPORT_CLOSE}\n"


ACTIONABLE = {"verdict": "actionable", "title": "Fix the flaky delivery", "symptom": "s", "cause": "c",
              "evidence": "e", "prompt": "p", "verification": "v", "responsible": None}


def occurrence(project, *, revision=True, deadline=None, status="reserved"):
    """An occurrence with a reserved attempt, pinned at the repository's HEAD."""
    head = gitutil.rev(project.main_checkout, "HEAD")
    attempt = Attempt(id="a1", agent_type="codex-gpt61terra-medium", harness="codex", model="m", effort="low",
                      settings_key="analysis", deadline=deadline if deadline is not None else time.time() + 120,
                      reserved_at=clock.iso(clock.now()), status=status)

    def make(journal):
        occ = journal.new_occurrence("card1", "inactivity", clock.iso(clock.now()), revision=head if revision else None)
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


def run_worker(project, occ_id, attempt, brief="the brief"):
    folder = inspector_run.prepare(project, occ_id, attempt, brief)
    return folder, inspector_run.worker_main(str(folder), cwd=str(project.main_checkout))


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
    _, code = run_worker(project, occ_id, attempt)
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


def test_available_needs_a_template_and_its_program(monkeypatch):
    monkeypatch.setattr(inspector_run, "sandbox_works", lambda: True)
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


def test_the_sandbox_command_hides_before_it_binds_back(tmp_path):
    home, work, folder, clone = (tmp_path / name for name in ("sbhome", "sbwork", "sbattempt", "sbclone"))
    for path in (home, work, folder, clone):
        path.mkdir()
    credential = tmp_path / "creds.json"
    credential.write_text("{}")
    (home / "auth.json").symlink_to(credential)
    command = inspector_run.sandboxed([sys.executable, "-c", "pass"], folder=folder, writable=[str(work)],
                                      home=str(home), hide=(str(clone),))
    assert command[0] == "bwrap" and "--unshare-pid" in command and "--die-with-parent" in command
    pairs = [(command[i], command[i + 1]) for i in range(len(command) - 1)]
    hide_at = [i for i, pair in enumerate(pairs) if pair[0] == "--tmpfs"]
    bind_at = {pair[1]: i for i, pair in enumerate(pairs) if pair[0] in ("--ro-bind", "--bind") and pair[1] != "/"}
    assert "/tmp" in [pairs[i][1] for i in hide_at]  # the clone, under /tmp, is covered by it
    assert hide_at and max(hide_at) < min(bind_at.values())  # every hidden folder before any bind back
    for bound in (str(folder), str(work), str(home), str(credential.resolve())):
        assert bound in bind_at
    program = os.path.realpath(sys.executable)
    assert os.path.dirname(program) in bind_at
    assert command[command.index("--") + 1] == program
    assert command[command.index("--chdir") + 1] == str(folder)


def test_the_sandbox_hides_a_clone_outside_the_usual_roots(tmp_path, monkeypatch):
    clone = tmp_path / "clone"
    clone.mkdir()
    monkeypatch.setattr(inspector_run, "HIDDEN_ROOTS", ("/nonexistent-root",))
    command = inspector_run.sandboxed([sys.executable], folder=tmp_path, writable=[], home=str(tmp_path),
                                      hide=(str(clone),))
    assert ["--tmpfs", str(clone.resolve())] == command[command.index("--tmpfs"):command.index("--tmpfs") + 2]


def test_available_needs_a_working_sandbox(monkeypatch):
    adapter = dataclasses.replace(adapters.load_adapter(None, "claude"), inspector=[sys.executable, "-"])
    monkeypatch.setattr(inspector_run, "_SANDBOX_CACHE", [])
    monkeypatch.setattr(inspector_run.shutil, "which",
                        lambda name: None if name == "bwrap" else sys.executable)
    monkeypatch.setattr(inspector_run, "_probe_sandbox", lambda: pytest.fail("no bwrap: nothing runs"))
    assert not inspector_run.available(adapter)  # no bwrap: false without a probe
    monkeypatch.setattr(inspector_run.shutil, "which", lambda name: sys.executable)
    monkeypatch.setattr(inspector_run, "_probe_sandbox", lambda: False)
    assert not inspector_run.available(adapter)  # the probe fails
    inspector_run._SANDBOX_CACHE[:] = []
    answers = []
    monkeypatch.setattr(inspector_run, "_probe_sandbox", lambda: answers.append(1) or True)
    assert inspector_run.available(adapter) and inspector_run.available(adapter)
    assert answers == [1]  # the answer is kept
    inspector_run._SANDBOX_CACHE[:] = [(time.monotonic() - inspector_run.SANDBOX_CACHE_SECONDS - 1, False)]
    assert inspector_run.available(adapter) and answers == [1, 1]  # an old answer is probed again
