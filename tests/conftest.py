import os
import subprocess
from pathlib import Path

import pytest

from tests import suite_speed

pytest_plugins = ("pytester",)


def pytest_configure(config):
    """Keep the temporary files in memory when there is room: a slow filesystem slows a full run down. An explicit
    ``--basetemp`` or ``PYTEST_DEBUG_TEMPROOT`` wins; xdist workers get their directory from the main process."""
    if hasattr(config, "workerinput") or config.option.basetemp or os.environ.get("PYTEST_DEBUG_TEMPROOT"):
        return
    root = suite_speed.ram_temproot()
    if root is not None:
        os.environ["PYTEST_DEBUG_TEMPROOT"] = str(root)


@pytest.hookimpl(trylast=True)  # after -m and -k removed the tests that do not run
def pytest_collection_modifyitems(config, items):
    """In a parallel run every worker starts with the tests marked ``slow``."""
    workerinput = getattr(config, "workerinput", None)
    if workerinput is not None:
        items[:] = suite_speed.spread_slow(items, lambda item: item.get_closest_marker("slow") is not None,
                                           workerinput["workercount"])


def git(repo, *args, check=True):
    return subprocess.run(["git", "-C", str(repo), *args], check=check, capture_output=True, text=True).stdout.strip()


@pytest.fixture(autouse=True, scope="session")
def no_fsync():
    """Skip fsync in the pytest process: on a slow disk it dominated unit test time, and no in-process test
    checks durability across a power loss (crash tests kill processes, which the page cache survives)."""
    patch = pytest.MonkeyPatch()
    patch.setattr(os, "fsync", lambda fd: None)
    yield
    patch.undo()


@pytest.fixture(scope="session")
def _git_repo_template(tmp_path_factory):
    """One initialized repository per session, copied by ``git_repo`` instead of running git four times per test."""
    repo = tmp_path_factory.mktemp("template") / "proj"
    repo.mkdir()
    env = {**os.environ, "GIT_AUTHOR_NAME": "Test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
           "GIT_COMMITTER_NAME": "Test", "GIT_COMMITTER_EMAIL": "test@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull}
    for args in (["init", "-q", "-b", "main"], ["add", "."], ["commit", "-q", "-m", "init"]):
        if args[0] == "add":
            (repo / "README.md").write_text("hello\n")
        subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True, env=env)
    return repo


@pytest.fixture(autouse=True)
def board_reader_test_hooks(tmp_path, monkeypatch):
    """Board reader test switch: polling reads behave as live ones, since tests change the fake board directly, which
    sets no write mark (the reader's own tests unset it). This is the first autouse fixture and requests ``tmp_path``
    before ``monkeypatch``, so a test's patches and working directory are undone before its directory is deleted."""
    monkeypatch.setenv("KANKAN_TEST_NO_CACHE", "1")


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch, request):
    """Keep every test away from the real ~/.config, ~/coding/.kankan and skills."""
    monkeypatch.setenv("KANKAN_REAL_HOME", os.environ.get("KANKAN_REAL_HOME") or os.path.expanduser("~"))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    for var in ("KANKAN_FAULT", "KANKAN_TRELLO_KEY", "KANKAN_TRELLO_TOKEN", "KANKAN_SEAT", "KANKAN_INSTANCE",
                "KANKAN_SESSION", "KANKAN_PROJECT", "KANKAN_SEAT_EXISTING_ONLY",
                "CODEX_HOME", "CLAUDE_CONFIG_DIR",
                "KANKAN_PARTNER"):  # a partner may run the suite; KANKAN_PARTNER_DIR stays: it marks its processes
        monkeypatch.delenv(var, raising=False)
    # kankan-path T§3: a command with an instance's identity runs this checkout, never the kankan of a launcher
    monkeypatch.setenv("KANKAN_OWN_CODE", "1")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    # devin-harness T§3: Devin is an optional harness, known where `devin` is on PATH. No test runs a real one: the
    # directories holding it leave PATH, and the tests that need Devin put tests/fakes/devin on it.
    monkeypatch.setenv("PATH", os.pathsep.join(
        entry for entry in os.environ.get("PATH", "").split(os.pathsep)
        if entry and not os.access(os.path.join(entry, "devin"), os.X_OK)))
    # no test asks GitHub for a release: a closed local address refuses at once (tests/release_helpers.py serves one)
    monkeypatch.setenv("KANKAN_RELEASES", "http://127.0.0.1:9/releases")
    monkeypatch.setenv("KANKAN_SKIP_PREFLIGHT", "1")  # tests/test_doctor.py unsets it where it matters
    # launchers started by tests (real processes in private tmux servers) step every 0.5 s instead of 1 s;
    # tests/test_e2e.py::test_card_goes_from_backlog_to_done keeps the real pace
    monkeypatch.setenv("KANKAN_SCREEN_POLL", "0.5")
    if request.node.get_closest_marker("trello_live") is None:
        from kankan import trello
        monkeypatch.setattr(trello, "_BUCKET", trello._RateBucket(limit=10 ** 9))
    # `kankan init` waits settle_seconds (3 s) before reading the registry back from the real Trello; the fake
    # server is consistent at once, so tests skip that wait (it is the only clock call in kankan.init)
    from kankan import init
    monkeypatch.setattr(init, "SETTLE_SECONDS", 0.0)
    # Explicit offline choices; runtime never supplies implicit seeds.
    # No test reaches the real Claude Code catalog; discovery tests opt in with stub commands.
    import json
    import sys
    overrides = home / ".config/kankan/agents.json"
    overrides.parent.mkdir(parents=True)
    overrides.write_text(json.dumps({agent_type: {
        "version_command": [sys.executable, "-c", "print('fake-v1')"],
        "model_check": [sys.executable, "-c", "import sys; sys.exit(0)", "{model}", "{effort}"],
        **({"models_from": {"command": [sys.executable, "-c", "print(chr(123)+chr(125))"], "file": str(home / 'absent-models.json')},
            "status": {"silent_seconds": 0.1}} if agent_type == 'codex' else {"models_from": None}),
        "seed": {
        role: {"model": model, "effort": "high"} for role in ("implementation", "review")}}
        for agent_type, model in (("claude", "sonnet"), ("codex", "gpt-6.1-sol"))}))
    return home


@pytest.fixture
def git_repo(tmp_path, _git_repo_template):
    import shutil
    repo = tmp_path / "coding" / "proj"
    repo.parent.mkdir(parents=True)
    shutil.copytree(_git_repo_template, repo, symlinks=True)
    return repo


@pytest.fixture
def virtual_time(monkeypatch):
    """Sleeps advance a virtual offset instead of blocking; monotonic includes it."""
    import time
    from kankan import clock
    offset = [0.0]
    monkeypatch.setattr(clock, "sleep", lambda s: offset.__setitem__(0, offset[0] + s))
    monkeypatch.setattr(clock, "monotonic", lambda: time.monotonic() + offset[0])
    return offset


@pytest.fixture
def fake_trello():
    from tests.fakes.fake_trello import FakeTrello
    with FakeTrello() as server:
        yield server


@pytest.fixture
def kproject(git_repo, fake_trello, monkeypatch):
    """A project bound to a fake board, with fast process kills."""
    from tests.helpers import bind_project
    return bind_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def holders():
    procs = []
    yield procs
    for proc in procs:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


TMUX_PREFIX = "kankan-test-"


def _kill_tmux_server(name: str) -> None:
    """Kill a private tmux server and remove its socket; a server still answering after the first try is killed
    again (a test could leave one behind, and its supervisors and agents kept running for later runs)."""
    for _ in range(3):
        subprocess.run(["tmux", "-L", name, "kill-server"], capture_output=True, timeout=10)
        if subprocess.run(["tmux", "-L", name, "list-sessions"], capture_output=True, timeout=10).returncode != 0:
            break
    socket = Path(f"/tmp/tmux-{os.getuid()}") / name
    if socket.exists():
        socket.unlink()


def _kill_processes_under(path) -> None:
    """SIGKILL every process whose working directory is under ``path`` (a test's temporary directory): the
    supervisors, launchers and agents a test started, even when they escaped their tmux server."""
    import signal
    from kankan import procutil
    for pid in procutil.pids_with_cwd_under(str(path)):
        if pid not in (os.getpid(), os.getppid()):
            try:
                os.kill(pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass


@pytest.fixture(autouse=True, scope="session")
def no_leftover_processes(tmp_path_factory):
    """When this pytest process (an xdist worker, or the whole run) ends, nothing it started keeps running:
    its private tmux servers are killed, then any process left under its temporary directory."""
    yield
    sockets = Path(f"/tmp/tmux-{os.getuid()}")
    for socket in sockets.glob(f"{TMUX_PREFIX}{os.getpid()}-*"):
        _kill_tmux_server(socket.name)
    _kill_processes_under(tmp_path_factory.getbasetemp())


@pytest.fixture
def tmux_server(tmp_path):
    """A private tmux server, killed at teardown with every process the test left under ``tmp_path``."""
    from kankan.tmux import Tmux
    server = Tmux(f"{TMUX_PREFIX}{os.getpid()}-{id(object())}")
    yield server
    _kill_tmux_server(server.socket)
    _kill_processes_under(tmp_path)


ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def agent_path(tmp_path, monkeypatch):
    """A PATH directory with ``claude``/``codex`` (the fake agent) and ``kankan`` (this checkout)."""
    import sys
    bindir = tmp_path / "bin"
    bindir.mkdir()
    fake = ROOT / "tests" / "fakes" / "fake_agent.py"
    for name in ("claude", "codex"):
        script = bindir / name
        script.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv.insert(1, '--type={name}')\n"
                          f"runpy.run_path({str(fake)!r}, run_name='__main__')\n")
        script.chmod(0o755)
    kankan = bindir / "kankan"
    kankan.write_text(f"#!/bin/sh\nexec {sys.executable} -m kankan \"$@\"\n")
    kankan.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bindir}:{os.environ['PATH']}")
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    return bindir


@pytest.fixture
def external_host():
    """An HTTP server on ``localhost``: another origin than the fake Trello server on ``127.0.0.1``."""
    from tests.fakes.external_host import ExternalHost
    with ExternalHost(b"external content\n" * 1000) as server:
        yield server
