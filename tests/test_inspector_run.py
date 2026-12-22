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
    yield write
    # with `terminate_session` replaced, a harness stopped by the deadline would stay a child of this pytest process
    left = [pid for pid in procutil.all_pids() if procutil.parent_pid(pid) == os.getpid()
            and str(script).encode() in Path(f"/proc/{pid}/cmdline").read_bytes()]
    assert not procutil.terminate_pids([(pid, procutil.start_time(pid)) for pid in left], grace=2)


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


def test_the_sandbox_shows_only_its_allowlist(tmp_path):
    """Review 2 objection 2: no host root bind; the system folders, empty writable folders, then the prepared ones."""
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
    assert ("--ro-bind", "/") not in pairs and ("--bind", "/") not in pairs
    bound = _bound(command)
    assert "/usr" in bound and "/etc" in bound
    for private in ("/home", "/srv", "/mnt", "/media", "/opt", "/var", "/run", "/run/user", str(clone)):
        assert private not in bound
    empty = [pair[1] for pair in pairs if pair[0] == "--tmpfs"]
    assert "/tmp" in empty and str(Path.home()) in empty
    last_empty = max(i for i, pair in enumerate(pairs) if pair[0] == "--tmpfs")
    bind_at = {pair[1]: i for i, pair in enumerate(pairs) if pair[0] in ("--ro-bind", "--bind")}
    for prepared in (str(folder), str(work), str(home), str(credential.resolve())):
        assert bind_at[prepared] > last_empty  # bound after the empty folders that may hold them
    assert ("--bind", str(work)) in pairs and ("--ro-bind", str(folder)) in pairs
    program = os.path.realpath(sys.executable)
    assert os.path.dirname(program) in bind_at
    assert command[command.index("--") + 1] == program
    assert command[command.index("--chdir") + 1] == str(folder)


def test_a_clone_under_a_system_folder_is_hidden(tmp_path, monkeypatch):
    system = tmp_path / "usr"
    clone = system / "local" / "src" / "clone"
    clone.mkdir(parents=True)
    monkeypatch.setattr(inspector_run, "SYSTEM_ROOTS", (str(system),))
    command = inspector_run.sandboxed([sys.executable], folder=tmp_path / "attempt", writable=[], home="/nonexistent",
                                      hide=(str(clone),))
    pairs = [(command[i], command[i + 1]) for i in range(len(command) - 1)]
    assert pairs.index(("--ro-bind", str(system))) < pairs.index(("--tmpfs", str(clone)))
    assert pairs.index(("--tmpfs", str(clone))) < pairs.index(("--ro-bind", str(tmp_path / "attempt")))


def test_the_interpreter_of_a_script_launcher_is_bound(tmp_path, monkeypatch):
    runtime = tmp_path / "opt" / "node"
    node = _tool(runtime / "bin")
    launcher = runtime / "lib" / "node_modules" / "harness" / "cli.js"
    launcher.parent.mkdir(parents=True)
    launcher.write_text("#!/usr/bin/env tool\n")
    launcher.chmod(0o755)
    monkeypatch.setenv("PATH", f"{node.parent}:{os.environ['PATH']}")
    bound = _bound(inspector_run.sandboxed([str(launcher)], folder=tmp_path, writable=[], home="/nonexistent"))
    assert str(launcher.parent) in bound and str(node.parent) in bound and str(runtime) in bound
    assert inspector_run._interpreter(sys.executable) == []  # a binary has none


def test_the_file_resolv_conf_links_to_is_shown(tmp_path, monkeypatch):
    resolver = tmp_path / "nm"
    resolver.mkdir()
    (resolver / "resolv.conf").write_text("nameserver 1.1.1.1\n")
    real = inspector_run.os.path.realpath
    monkeypatch.setattr(inspector_run.os.path, "realpath",
                        lambda path: str(resolver / "resolv.conf") if path == "/etc/resolv.conf" else real(path))
    bound = _bound(inspector_run.sandboxed([sys.executable], folder=tmp_path / "a", writable=[], home="/nonexistent"))
    assert str(resolver / "resolv.conf") in bound and str(resolver) not in bound


def test_program_bind_boundaries(tmp_path):
    home = str(tmp_path / "home")
    clone = str(tmp_path / "clone")
    covered = [home, clone]
    def binds(relative):
        return _bound(inspector_run._program_binds(home + "/" + relative, covered, home, [clone]))
    assert binds(".local/bin/x") == [home + "/.local/bin"]
    assert binds(".nvm/versions/node/v22/bin/node") == [home + "/.nvm/versions/node/v22/bin", home + "/.nvm/versions/node/v22"]
    assert binds(".local/share/claude/versions/2.1.0") == [home + "/.local/share/claude/versions"]
    assert binds(".npm-global/lib/node_modules/@openai/codex/bin/codex.js") == [home + "/.npm-global/lib/node_modules/@openai/codex/bin", home + "/.npm-global/lib/node_modules/@openai/codex"]
    assert _bound(inspector_run._program_binds(clone + "/bin/x", covered, home, [clone])) == [clone + "/bin/x"]
    # a folder right under the root mixes unrelated data (team review): /opt alone is never bound
    assert _bound(inspector_run._program_binds("/opt/x", covered, home, [clone])) == ["/opt/x"]
    assert _bound(inspector_run._program_binds("/opt/tool/bin/x", covered, home, [clone])) == \
        ["/opt/tool/bin", "/opt/tool"]


def test_sandbox_problem_reasons(monkeypatch):
    monkeypatch.setattr(inspector_run, "_SANDBOX_CACHE", [])
    monkeypatch.setattr(inspector_run.shutil, "which", lambda name: None)
    assert inspector_run.sandbox_problem() == "bubblewrap (bwrap) is not installed"
    monkeypatch.setattr(inspector_run.shutil, "which", lambda name: "/usr/bin/bwrap")
    monkeypatch.setattr(inspector_run, "_probe_sandbox", lambda: False)
    assert inspector_run.sandbox_problem() == "bubblewrap cannot create the Inspector's sandbox on this machine"


def test_launch_alive(project, monkeypatch):
    occ_id, attempt = occurrence(project)
    folder = inspector_run.attempt_dir(project.paths, occ_id, attempt.id)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "launch.json").write_text(json.dumps({"pid": 99999999, "start": 1, "boot_id": procutil.boot_id()}))
    assert not inspector_run.launch_alive(project.paths, occ_id, attempt)
    monkeypatch.setattr(procutil, "alive", lambda pid, start: True)
    monkeypatch.setattr(procutil, "session_id", lambda pid: pid)
    assert inspector_run.launch_alive(project.paths, occ_id, attempt)


def test_the_sandbox_recreates_a_top_level_system_link(monkeypatch):
    monkeypatch.setattr(inspector_run, "SYSTEM_ROOTS", ("/bin",))
    monkeypatch.setattr(inspector_run.os.path, "islink", lambda path: path == "/bin")
    monkeypatch.setattr(inspector_run.os, "readlink", lambda path: "usr/bin")
    command = inspector_run.sandboxed([sys.executable], folder=Path("/x"), writable=[], home="/nonexistent-home")
    assert command[command.index("--symlink"):command.index("--symlink") + 3] == ["--symlink", "usr/bin", "/bin"]


def test_the_probe_checks_the_boundary_of_the_real_layout(monkeypatch):
    seen = []

    def run(command, **kwargs):
        seen.append(command)
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(inspector_run.shutil, "which", lambda name: f"/usr/bin/{name}")
    monkeypatch.setattr(inspector_run.subprocess, "run", run)
    assert inspector_run._probe_sandbox()
    [command] = seen
    script = command[command.index("--") + 3]
    assert script == inspector_run.SANDBOX_PROBE_SCRIPT and "canary" in script
    beside, home = command[-2:]
    assert home == str(Path.home()) and beside not in _bound(command)
    assert not Path(beside).exists()  # the scratch folders are removed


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


def _bound(command):
    return [command[i + 1] for i in range(len(command) - 1) if command[i] in ("--ro-bind", "--bind")]


def _tool(folder):
    folder.mkdir(parents=True, exist_ok=True)
    tool = folder / "tool"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o755)
    return tool


def test_the_sandbox_never_binds_the_home_folder_back_for_an_executable_in_it(tmp_path, monkeypatch):
    """An executable in ``~/bin`` or ``~`` must not reopen the hidden home through its folder (review: inspector T§2)."""
    fake_home = tmp_path / "realhome"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
    kwargs = dict(folder=tmp_path, writable=[], home=str(tmp_path))
    in_bin = inspector_run.sandboxed([str(_tool(fake_home / "bin"))], **kwargs)
    bound = _bound(in_bin)
    assert str(fake_home / "bin" / "tool") in bound and str(fake_home / "bin") not in bound
    direct = inspector_run.sandboxed([str(_tool(fake_home))], **kwargs)
    bound = _bound(direct)
    assert str(fake_home / "tool") in bound and str(fake_home) not in bound  # the program file alone


def test_the_sandbox_never_binds_back_a_folder_that_holds_a_hidden_clone(tmp_path, monkeypatch):
    clone = tmp_path / "work" / "clone"
    clone.mkdir(parents=True)
    tool = _tool(tmp_path / "work" / "bin")
    command = inspector_run.sandboxed([str(tool)], folder=tmp_path, writable=[], home=str(tmp_path),
                                      hide=(str(clone),))
    assert str(tmp_path / "work") not in _bound(command) and str(tool.parent) in _bound(command)
    beside = _tool(tmp_path / "work" / "clone" / "bin")
    bound = _bound(inspector_run.sandboxed([str(beside)], folder=tmp_path, writable=[],
                                          home=str(tmp_path), hide=(str(clone),)))
    assert str(beside) in bound and str(beside.parent) not in bound
    alone = _tool(clone)  # the clone itself holds the program: only the file is bound
    only = _bound(inspector_run.sandboxed([str(alone)], folder=tmp_path, writable=[], home=str(tmp_path),
                                          hide=(str(clone),)))
    assert str(alone) in only and str(clone) not in only


def test_the_sandbox_hides_the_runtime_sockets_and_binds_credentials_read_write(tmp_path):
    assert not any(root.startswith("/run/user") or root.startswith("/var/run") for root in inspector_run.SYSTEM_ROOTS)
    home = tmp_path / "sbhome"
    home.mkdir()
    credential = tmp_path / "creds.json"
    credential.write_text("{}")
    (home / "creds.json").symlink_to(credential)
    command = inspector_run.sandboxed([sys.executable], folder=tmp_path, writable=[], home=str(home))
    at = command.index(str(credential.resolve()))
    assert command[at - 1] == "--bind"  # a refreshed token is written back


def test_the_inspector_home_defaults_to_the_model_check_home(monkeypatch):
    claude, codex = adapters.load_adapter(None, "claude"), adapters.load_adapter(None, "codex")
    assert inspector_run.home_spec(claude)["files"] == [".claude/.credentials.json"]
    assert inspector_run.home_spec(codex) == codex.model_check_home  # no inspector_home: the model check's
    env = inspector_run._environment(claude, "/work", {"HOME": "/private/home"})
    assert env["HOME"] == "/private/home"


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
    sandbox = modelcheck.check_sandbox(None, parent=folder / "scratch")
    assert Path(sandbox.work.name) == folder / "scratch" / "work"
    assert Path(sandbox.home.name) == folder / "scratch" / "home"
    (Path(sandbox.work.name) / "leftover").write_text("data")
    inspector_run.cleanup(project.paths, occ_id)
    assert not folder.exists()
