"""``kankan update``: install a release of kankan over this one (release-install technical §6). It stops the running
projects, runs the release's installation script and starts them again, keeping a record that a next update completes
if this one is cut off.

After the installation the files on disk belong to another version: everything this process needs is imported here."""

from __future__ import annotations

import contextlib
import json
import os
import shlex
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

from kankan import __version__, build, codecheck, config, messages, releases
from kankan.config import Paths, atomic_write_json, file_lock, read_json
from kankan.config_io import FileLockTimeout
from kankan.errors import KankanError, Status
from kankan.stopall import record_path
from kankan.tmux import Tmux

LATEST_TIMEOUT = 10.0
DOWNLOAD_TIMEOUT = 60.0

Say = Callable[[str], None]
Confirm = Callable[[str], bool]
# {"folder", "file", "at"}: a project of the record, its stop.json and the ``at`` of that file once stopped
Entry = Dict[str, Optional[str]]


@dataclass
class Running:
    folder: str
    agents: int


@dataclass
class Outcome:
    ok: bool
    message: str


@dataclass
class Commands:
    """What the update does to the machine, replaced by tests: find the running projects, check a release's script,
    stop a project, run the script, start a project, find the folder that the script replaces."""
    find: Callable[[Say], List[Running]]
    check: Callable[[Path], Tuple[int, str]]
    stop: Callable[[str], Outcome]
    install: Callable[[Path, bool], int]
    start: Callable[[str], Outcome]
    environment: Callable[[], Path]


# ---------------------------------------------------------------------- the real commands

def find_running(say: Say) -> List[Running]:
    """The projects whose dispatcher or an agent runs, found by the tmux sessions of kankan (T§6.3)."""
    try:
        options = Tmux().sessions_with_option("@kankan_repo", strict=True)
    except (KankanError, OSError) as err:
        raise KankanError(Status.NEEDS_ACTION, messages.UPDATE_NO_SESSIONS.format(
            error=getattr(err, "message", err))) from None
    found: List[Running] = []
    for folder in sorted({value for value in options.values() if value}):
        try:
            running = codecheck.running_identities(config.discover(folder))
        except (KankanError, OSError, ValueError) as err:
            say(messages.UPDATE_UNREADABLE.format(folder=folder, error=getattr(err, "message", err)))
            continue
        if running:
            found.append(Running(folder, sum(1 for name, _ in running if name != "dispatcher")))
    return found


def find_environment() -> Path:
    """The environment of kankan that the installation script would replace (T§6.2)."""
    try:
        proc = subprocess.run(["pipx", "environment", "--value", "PIPX_LOCAL_VENVS"], capture_output=True,
                              stdin=subprocess.DEVNULL)
    except OSError as err:
        raise KankanError(Status.NEEDS_ACTION, messages.UPDATE_NO_PIPX.format(error=err)) from None
    folder = os.fsdecode(proc.stdout).rstrip("\n")
    if proc.returncode != 0 or not folder:
        error = proc.stderr.decode(errors="replace").strip() or f"exit code {proc.returncode}"
        raise KankanError(Status.NEEDS_ACTION, messages.UPDATE_NO_PIPX.format(error=error))
    return Path(folder) / "kankan"


def _check(script: Path) -> Tuple[int, str]:
    try:
        proc = subprocess.run(["bash", str(script), "--check"], capture_output=True, text=True, errors="replace",
                              stdin=subprocess.DEVNULL)
    except OSError as err:
        return 1, str(err)
    return proc.returncode, (proc.stdout + proc.stderr).strip()


def _install(script: Path, as_json: bool) -> int:
    """The script runs in this terminal and process group, so Ctrl-C reaches it and it restores what it replaced."""
    try:
        return subprocess.run(["bash", str(script)], env=dict(os.environ, KANKAN_UPDATE="1"), stdin=subprocess.DEVNULL,
                              stdout=2 if as_json else None).returncode
    except OSError:
        return 1


def _project_command(folder: str, *args: str) -> Outcome:
    """``kankan <args>`` of the installed kankan in ``folder``, in a session of its own, so that neither Ctrl-C nor a
    closed terminal cuts it halfway. Its progress (standard error) passes through."""
    # a file, not a pipe: a long-lived child holding a pipe would keep this process waiting. It is beside
    # update.lock, so that a project starts also when the system's temporary folder cannot be used
    try:
        with tempfile.TemporaryFile("w+", dir=releases.cache_dir(), encoding="utf-8", errors="replace") as out:
            code = subprocess.run(build.command(*args, "--json"), cwd=folder, stdin=subprocess.DEVNULL, stdout=out,
                                  start_new_session=True).returncode
            out.seek(0)
            lines = out.read().strip().splitlines()
    except OSError as err:
        return Outcome(False, str(err))
    try:
        answer = json.loads(lines[-1])
        return Outcome(bool(answer["ok"]), str(answer["message"]))
    except (IndexError, ValueError, KeyError, TypeError):
        return Outcome(False, messages.UPDATE_NO_ANSWER.format(command=" ".join(args), code=code))


def default_commands(say: Say) -> Commands:
    return Commands(find=find_running, check=_check, stop=lambda folder: _project_command(folder, "stop", "--yes"),
                    install=_install, start=lambda folder: _project_command(folder, "start"),
                    environment=find_environment)


# ---------------------------------------------------------------------- the record of an update (T§6.4)

def _record_file() -> Path:
    return releases.cache_dir() / "update.json"


def _read_record() -> List[Entry]:
    try:
        data = read_json(_record_file(), None)
    except (OSError, ValueError):
        return []
    projects = data.get("projects") if isinstance(data, dict) else None
    if not isinstance(projects, list):
        return []
    return [{"folder": entry["folder"], "file": entry["file"], "at": entry.get("at")} for entry in projects
            if isinstance(entry, dict) and isinstance(entry.get("folder"), str) and isinstance(entry.get("file"), str)]


def _write_record(entries: Dict[str, Entry]) -> None:
    atomic_write_json(_record_file(), {"projects": list(entries.values())})


def _stop_at(entry: Entry) -> Optional[str]:
    """The ``at`` of the project's ``stop.json``; None without one. ``OSError`` or ``ValueError`` when it cannot be
    known, also when its folder is not there (a disk not mounted yet). No Git command, which Ctrl-C would end."""
    file = Path(str(entry["file"]))
    data = read_json(file, None)
    if data is None and not file.parent.is_dir():
        raise FileNotFoundError(messages.UPDATE_NO_FOLDER.format(folder=file.parent))
    return str(data.get("at") or "") if isinstance(data, dict) else None


def _due(entry: Entry) -> bool:
    """Whether the project is still as the update left it: otherwise the user has handled it since."""
    at = _stop_at(entry)
    return at is not None and (entry["at"] is None or at == entry["at"])


class _Interrupts:
    """While active, Ctrl-C is only noted (and announced during the starts)."""

    def __init__(self, say: Say) -> None:
        self.say = say
        self.requested = False
        self.starting = False

    def _note(self, _number: int, _frame: Optional[FrameType]) -> None:
        self.requested = True
        if self.starting:
            self.say(messages.UPDATE_STARTING_ANYWAY)

    @contextlib.contextmanager
    def held(self) -> Iterator[None]:
        previous = signal.signal(signal.SIGINT, self._note)
        try:
            yield
        finally:
            signal.signal(signal.SIGINT, previous)


# ---------------------------------------------------------------------- the update

@dataclass
class _Plan:
    script: Path
    target: str
    running: List[Running]


class _Update:
    def __init__(self, commands: Commands, say: Say, confirm: Confirm) -> None:
        self.commands = commands
        self.say = say
        self.confirm = confirm
        self.interrupts = _Interrupts(say)
        self.entries: Dict[str, Entry] = {str(entry["folder"]): entry for entry in _read_record()}
        self.results: List[Dict[str, Any]] = []
        self.agents: Dict[str, int] = {}
        self.files: Dict[str, str] = {}  # the stop.json of each running project
        self.target: Optional[str] = None
        self.warned: Set[str] = set()

    def warn_once(self, text: str) -> None:
        """The ``say`` of the searches: an update searches several times and shows each warning once."""
        if text not in self.warned:
            self.warned.add(text)
            self.say(text)

    def start_recorded(self) -> None:
        """Start again every project of the record that is still stopped, then delete the record."""
        self.interrupts.starting = True
        for folder, entry in list(self.entries.items()):
            outcome = None
            try:
                if _due(entry):
                    self.say(messages.UPDATE_STARTING.format(folder=folder))
                    outcome = self.commands.start(folder)
            except (OSError, ValueError) as err:  # the others are started all the same
                outcome = Outcome(False, str(err))
            state = "skipped" if outcome is None else "started" if outcome.ok else "failed"
            self.results.append({"folder": folder, "agents": self.agents.get(folder), "state": state,
                                 "message": "" if outcome is None else outcome.message})
        _record_file().unlink(missing_ok=True)
        self.entries.clear()

    def data(self, installed: bool) -> Dict[str, Any]:
        return {"from": __version__, "to": self.target, "installed": installed, "projects": self.results}

    def project_lines(self) -> List[str]:
        lines = []
        for result in self.results:
            lines.append(messages.UPDATE_STATE[result["state"]].format(folder=result["folder"]))
            if result["state"] == "failed":
                lines.append(messages.UPDATE_START_FAILED.format(reason=result["message"],
                                                                folder=shlex.quote(result["folder"])))
        return lines

    def start_failed(self) -> bool:
        return any(result["state"] == "failed" for result in self.results)

    def finish(self, lines: List[str], installed: bool, failed: bool) -> Tuple[Dict[str, Any], str]:
        """The result of the command: ``needs_action`` when something failed or a project did not start."""
        start_failed = self.start_failed()
        if start_failed and installed and _version(str(self.target)) < _version(__version__):
            lines.append(messages.UPDATE_BACK_TO_LATEST)
        text = "\n".join(lines + self.project_lines())
        if failed or start_failed:
            raise KankanError(Status.NEEDS_ACTION, text, self.data(installed))
        return self.data(installed), text

    # ------------------------------------------------------------------ before anything is stopped (T§6.2, T§6.3)

    def prepare(self, version: Optional[releases.Version], folder: Path) -> Tuple[Optional[_Plan], str]:
        """The plan of the update, or None with the message saying why there is nothing to do."""
        current = releases.parse(__version__)
        target = version if version is not None else releases.latest(LATEST_TIMEOUT)
        if target is None:
            return None, messages.UPDATE_NO_RELEASE
        self.target = releases.text_of(target)
        if target == current:
            return None, messages.UPDATE_ALREADY.format(version=self.target)
        if version is None and current is not None and target < current:
            return None, messages.UPDATE_NEWER.format(installed=__version__, latest=self.target)
        script = folder / releases.SCRIPT
        if not releases.download(target, releases.SCRIPT, script, DOWNLOAD_TIMEOUT):
            raise KankanError(Status.NEEDS_ACTION, messages.UPDATE_NO_VERSION.format(version=self.target))
        code, output = self.commands.check(script)
        if code != 0:
            raise KankanError(Status.NEEDS_ACTION, output or messages.UPDATE_CHECK_FAILED.format(code=code))
        self._check_environment()
        running = self._find()
        while running:
            listed = "\n".join(messages.UPDATE_PROJECT.format(
                folder=project.folder, agents=project.agents, s="" if project.agents == 1 else "s")
                for project in running)
            question = messages.UPDATE_QUESTION.format(installed=__version__, target=self.target, projects=listed)
            if not self.confirm(question):
                return None, messages.UPDATE_DECLINED
            # the question may have stayed open for long: ask again about a project that was not listed
            shown = {project.folder for project in running}
            running = self._find()
            if all(project.folder in shown for project in running):
                break
        return _Plan(script, self.target, running), ""

    def _check_environment(self) -> None:
        """Refuse when the script would replace another kankan than the one running (T§6.2)."""
        target, running = self.commands.environment().resolve(), Path(sys.prefix).resolve()
        if target != running:
            raise KankanError(Status.NEEDS_ACTION,
                              messages.UPDATE_OTHER_FOLDER.format(running=running, target=target))

    def _find(self) -> List[Running]:
        running = self.commands.find(self.warn_once)
        self.agents = {project.folder: project.agents for project in running}
        self.files = {project.folder: str(record_path(Paths.discover(project.folder, raw={}))) for project in running}
        return running

    # ------------------------------------------------------------------ stop, install, start (T§6.4 to §6.6)

    def stop_and_install(self, plan: _Plan, as_json: bool) -> Optional[str]:
        """Stop the running projects and install; None when done, otherwise why nothing was installed."""
        for project in plan.running:
            if self.interrupts.requested:
                break
            entry: Entry = {"folder": project.folder, "file": self.files[project.folder], "at": None}
            self.entries[project.folder] = entry
            _write_record(self.entries)
            self.say(messages.UPDATE_STOPPING.format(folder=project.folder))
            outcome = self.commands.stop(project.folder)
            entry["at"] = _stop_at(entry)
            _write_record(self.entries)
            if not outcome.ok:
                return messages.UPDATE_STOP_FAILED.format(folder=project.folder, reason=outcome.message)
        started: List[Running] = []
        if plan.running and not self.interrupts.requested:
            # stopping can take minutes; Ctrl-C also reaches tmux, so its error is then the interruption's
            try:
                started = self.commands.find(self.warn_once)
            except (KankanError, OSError, ValueError):
                if not self.interrupts.requested:
                    raise
        if self.interrupts.requested:
            return messages.UPDATE_INTERRUPTED.format(installed=__version__)
        if started:
            return messages.UPDATE_STARTED_MEANWHILE.format(folders=", ".join(project.folder for project in started))
        if self.commands.install(plan.script, as_json) != 0:
            return messages.UPDATE_INSTALL_FAILED.format(target=plan.target, installed=__version__)
        return None

    def apply(self, plan: _Plan, as_json: bool) -> Tuple[Dict[str, Any], str]:
        with self.interrupts.held():
            try:
                failure = self.stop_and_install(plan, as_json)
            except (OSError, ValueError) as err:  # such as a full disk: the stopped projects still start again
                failure = messages.UPDATE_ERROR.format(error=err, installed=__version__)
            except KankanError as err:  # the running projects cannot be listed after the stops
                failure = err.message
            self.start_recorded()
        lines = [failure] if failure else [messages.UPDATE_DONE.format(
            version=plan.target, url=releases.notes_url(_version(plan.target)))]
        return self.finish(lines, failure is None, failure is not None)

    def recover(self) -> None:
        if self.entries:
            with self.interrupts.held():
                self.start_recorded()


def _version(text: str) -> releases.Version:
    """``text`` as a version: the target and this kankan's version are always one."""
    version = releases.parse(text)
    assert version is not None
    return version


def _refuse() -> None:
    """The commands that may not update (T§6.1): ``usage_error``."""
    if releases.by_agent():
        raise KankanError(Status.USAGE_ERROR, messages.UPDATE_REFUSED_AGENT)
    if os.geteuid() == 0 and os.environ.get("SUDO_USER", "root") != "root":
        raise KankanError(Status.USAGE_ERROR, messages.UPDATE_REFUSED_SUDO)
    if not releases.updatable():
        raise KankanError(Status.USAGE_ERROR, messages.UPDATE_REFUSED_NOT_PIPX.format(package=build.PACKAGE))


def run(version: Optional[str], *, confirm: Confirm, say: Say, commands: Commands,
        as_json: bool = False) -> Tuple[Dict[str, Any], str]:
    """``kankan update [<version>]`` (F§4): the data and the text of the result."""
    _refuse()
    wanted = None if version is None else releases.parse(version)
    with _single_update(), contextlib.ExitStack() as stack:
        update = _Update(commands, say, confirm)
        try:
            # inside the try: a cut-off update's projects start also with an invalid version (T§6.2)
            if version is not None and wanted is None:
                raise KankanError(Status.USAGE_ERROR, messages.UPDATE_BAD_VERSION.format(version=version))
            folder = stack.enter_context(tempfile.TemporaryDirectory(prefix="kankan-update-"))
            plan, message = update.prepare(wanted, Path(folder))
        except (KankanError, OSError, ValueError, KeyboardInterrupt) as err:
            update.recover()
            status, text, data = (err.status, err.message, err.data) if isinstance(err, KankanError) else (
                Status.NEEDS_ACTION, messages.UPDATE_INTERRUPTED.format(installed=__version__)
                if isinstance(err, KeyboardInterrupt) else
                messages.UPDATE_ERROR.format(error=err, installed=__version__), None)
            if not update.results:
                raise KankanError(status, text, data) from None
            if update.start_failed():
                status = Status.NEEDS_ACTION
            raise KankanError(status, "\n".join([text, *update.project_lines()]), update.data(False)) from None
        if plan is None:
            update.recover()
            return update.finish([message], False, False)
        return update.apply(plan, as_json)


@contextlib.contextmanager
def _single_update() -> Iterator[None]:
    """``update.lock``, held for the whole command: a second update is refused."""
    try:
        with file_lock(releases.cache_dir() / "update.lock", timeout=0, what="update lock"):
            yield
    except FileLockTimeout:
        raise KankanError(Status.USAGE_ERROR, messages.UPDATE_BUSY) from None
