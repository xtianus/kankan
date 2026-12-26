"""Shared set-up of the suite warden tests (suite warden T§13): a project with the suite warden on and no test command
(each ticket names its own after ``--``), an agent's ``kankan suite`` run in process, real detached runners, and the
waits for what they record. The runner is a process of its own: ``patch_runner`` shortens its constants."""
from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from kankan import cli, gitutil, procutil, suiteturns, suitewarden, tune
from kankan.project import Project
from tests.agent_helpers import Agent, Agents, configure
from tests.helpers import bind_project, write_settings

_BOOTSTRAP = ("import sys; sys.path[:] = [p for p in sys.path if p]; "
              "from kankan import suiteturns, suitewarden; {patch}"
              "from kankan.cli import main; sys.exit(main())")


def make_project(repo: Path, fake: Any, monkeypatch: Any, **settings: Any) -> Project:
    project = bind_project(repo, fake, monkeypatch, normalization=False,
                           **{"suite_warden": True, "test_command": "", **settings})
    configure(project, monkeypatch)
    return project


def set_setting(project: Project, **settings: Any) -> None:
    """A change of ``kankan.tune`` that is read although the file may keep its size and its timestamp."""
    time.sleep(0.01)
    write_settings(project.main_checkout, settings)


@contextlib.contextmanager
def cleanup(project: Project, agents: Agents) -> Iterator[None]:
    """End every ticket the test left open, then release the instances."""
    try:
        yield
    finally:
        suitewarden.end_tickets(project.paths, None, "test ended", releases=True)
        for folder, _ in suitewarden.tickets(project.paths):
            for pid in procutil.pids_with_env(f"{suitewarden.DIR_VAR}={folder}"):
                with contextlib.suppress(OSError):
                    os.kill(pid, signal.SIGKILL)
        agents.release_all()


def implementer(project: Project, fake: Any, agents: Agents, name: Optional[str] = None, **fields: Any) -> Agent:
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc="Build the thing.")
    return agents.activate(card, "impl", name=name, **fields)


def patch_runner(monkeypatch: Any, **constants: float) -> None:
    """Start later runners with these constants of ``suitewarden`` (or ``suiteturns_<NAME>`` for ``suiteturns``)."""
    patch = "".join(f"suiteturns.{key[11:]} = {value!r}; " if key.startswith("suiteturns_")
                    else f"suitewarden.{key} = {value!r}; " for key, value in constants.items())
    code = _BOOTSTRAP.format(patch=patch)
    monkeypatch.setattr(suitewarden.build, "command", lambda *args, **kwargs: [sys.executable, "-c", code, *args])


def suite(agent: Agent, *argv: str, command: Optional[str] = None) -> tuple[int, dict[str, Any]]:
    """``kankan suite <argv> --json [-- <command>]``: ``--json`` goes before ``--``, or it would be part of it."""
    agent.env()
    full = ["suite", *argv, "--json", *(["--", command] if command is not None else [])]
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(full)
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


def submit(agent: Agent, command: str, *argv: str) -> dict[str, Any]:
    code, envelope = suite(agent, "submit", *argv, command=command)
    assert code == 0, envelope
    data: dict[str, Any] = envelope["data"]
    return data


def directory(project: Project, ticket: str) -> Path:
    return suitewarden.ticket_dir(project.paths, ticket)


def read(project: Project, ticket: str) -> dict[str, Any]:
    record = suitewarden.read_ticket(directory(project, ticket))
    assert record is not None
    return record


def wait_for(predicate: Callable[[], Any], timeout: float = 15.0, what: str = "condition") -> Any:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found = predicate()
        if found:
            return found
        time.sleep(0.03)
    raise AssertionError(f"timed out waiting for {what}")


def wait_state(project: Project, ticket: str, *states: str, timeout: float = 15.0) -> dict[str, Any]:
    def found() -> Optional[dict[str, Any]]:
        record = read(project, ticket)
        return record if record.get("state") in states else None
    result: dict[str, Any] = wait_for(found, timeout, f"{ticket} in {states}: {read(project, ticket)}")
    return result


def finished(project: Project, ticket: str, timeout: float = 15.0) -> dict[str, Any]:
    """The final record once its runner has exited (the history and the retention come after the result)."""
    record = wait_state(project, ticket, *suitewarden.FINAL, timeout=timeout)
    runner = record.get("runner")
    if runner:
        wait_for(lambda: not procutil.alive(runner["pid"], runner["start"]), timeout, f"runner of {ticket} gone")
    return read(project, ticket)


def blocker(tmp_path: Path, name: str = "go") -> tuple[str, Callable[[], None]]:
    """A command that runs until the returned function is called."""
    flag = tmp_path / name
    return f"while [ ! -e '{flag}' ]; do sleep 0.02; done", flag.touch


def pid_of(path: Path, timeout: float = 10.0) -> int:
    def found() -> Optional[int]:
        text = path.read_text().strip() if path.exists() else ""
        return int(text) if text else None
    result: int = wait_for(found, timeout, f"pid in {path}")
    return result


def gone(pid: int, timeout: float = 10.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if not procutil.alive(pid, None):
            return True
        time.sleep(0.03)
    return False


def turn_folder(path: Path) -> suiteturns.TurnFolder:
    return suiteturns.TurnFolder(path, create=True)


# ---------------------------------------------------------------------- kankan release

def set_local(project: Project, **settings: Any) -> None:
    """A setting for this clone only: the main checkout, where the user branch is, stays clean."""
    time.sleep(0.01)
    for key, value in settings.items():
        tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE, key, str(value))


def tip(project: Project, branch: str = "kankan-agents") -> str:
    return gitutil.out(project.paths.repo, ["rev-parse", f"refs/heads/{branch}"])


def integrate_card(project: Project, files: Optional[dict[str, Optional[str]]] = None, short: str = "Ab12Cd34",
                   title: str = "A card", branch: str = "kankan-agents") -> str:
    """The merge of a card into ``branch``, made without a checkout: ``files`` maps a path to its content, or to None
    to delete it. Returns the merge."""
    repo = project.paths.repo
    base = tip(project, branch)
    with tempfile.TemporaryDirectory() as scratch:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(scratch) / "index")}
        gitutil.run(repo, ["read-tree", base], env=env)
        for path, content in (files if files is not None else {f"{short}.txt": "work\n"}).items():
            if content is None:
                gitutil.run(repo, ["update-index", "--force-remove", path], env=env)
            else:
                blob = gitutil.out(repo, ["hash-object", "-w", "--stdin"], input=content)
                gitutil.run(repo, ["update-index", "--add", "--cacheinfo", f"100644,{blob},{path}"], env=env)
        tree = gitutil.out(repo, ["write-tree"], env=env)
    work = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-m", "work"])
    merge = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-p", work, "-F", "-"],
                        input=f"{title}\n\nKankan-Card: {short}\n")
    gitutil.run(repo, ["update-ref", f"refs/heads/{branch}", merge, base])
    return merge


def release_cli(project: Project, monkeypatch: Any, *argv: str) -> tuple[int, dict[str, Any], str]:
    """``kankan release <argv> --json`` typed by the user in the main checkout: (exit code, envelope, progress)."""
    for name in ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(project.main_checkout)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["release", *argv, "--json"])
    return code, json.loads(out.getvalue().strip().splitlines()[-1]), err.getvalue()


def release_env() -> dict[str, str]:
    """The environment of a release run as a process of its own: the user's, without an agent's identity."""
    env = {key: value for key, value in os.environ.items()
           if key not in ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT")}
    env["PYTHONPATH"] = str(Path(__file__).resolve().parent.parent)
    return env


def release_tickets(project: Project) -> list[dict[str, Any]]:
    return [record for _, record in suitewarden.tickets(project.paths) if record.get("kind") == "release"]
