"""``kankan release`` (release T§2–§5): the full test suite on the integration branch, in a folder of its own, and then
the user branch moved to the commit that was tested. Not to be confused with ``kankan/releases.py``, which is about the
published versions of kankan.

A foreground process of the user: it holds no project lock and writes no card record. The integration branch is only
read, and the board is used only for the fix card (``releasecard``). Everything the command needs is imported here: a
``kankan update`` in another terminal can replace the installed files while a suite runs."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional

from kankan import gitutil, inspector, integrate, messages, releasecard, suitewarden, worktrees
from kankan.config import file_lock
from kankan.config_io import FileLockTimeout
from kankan.errors import KankanError, Status
from kankan.project import Project

FOLDER = "release"  # beside the instances' worktrees; not a valid instance name
MARKER = "kankan-release"  # in the folder's Git administrative directory: the folder is kankan's
POLL_SECONDS = 1.0
END_MOVED_SECONDS = 60  # an expected end that moves by more is told
FILES_SHOWN = 10
_NO_HOOKS = ["-c", f"core.hooksPath={os.devnull}"]

Say = Callable[[str], None]


def refusal(reason: str, message: str, **data: Any) -> KankanError:
    """A release that does not go on (T§2): ``needs_action``, with ``reason`` for the envelope."""
    return KankanError(Status.NEEDS_ACTION, message, {"reason": reason, **data})


@contextlib.contextmanager
def lock(project: Project) -> Iterator[None]:
    """The project's only release: refused at once while another one runs (F§3.1, check 1)."""
    folder = releasecard.state_dir(project.paths)
    folder.mkdir(parents=True, exist_ok=True)
    folder.chmod(0o700)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(file_lock(folder / "lock", timeout=0, what="release lock"))
        except FileLockTimeout:
            raise refusal("running", messages.RELEASE_RUNNING) from None
        yield


# ---------------------------------------------------------------------- the checks (T§3)

@dataclass(frozen=True)
class Obstacle:
    """What keeps a checkout from following the release: its changed files, or files that Git does not track where the
    release brings one (``untracked``)."""
    untracked: bool
    files: list[str]

    def text(self) -> str:
        shown = ", ".join(f"`{name}`" for name in self.files[:FILES_SHOWN])
        more = len(self.files) - FILES_SHOWN
        return shown + (messages.SUITE_MORE_FILES.format(count=more) if more > 0 else "")


def checkout_of(repo: Path, branch: str) -> Optional[Path]:
    """The folder that has the branch checked out; a registered folder that is missing holds no files to update."""
    return next((path for path in worktrees.branch_checked_out(repo, branch) if path.is_dir()), None)


def checkout_obstacle(checkout: Path, old: str, new: str) -> list[Obstacle]:
    """What keeps the checkout from following: its changed files, then the files in the way. Both are told, or the user
    would solve one and meet the other."""
    changed = worktrees.dirty_files(checkout, untracked="no")
    in_the_way = [name for name in _in_the_way(checkout, old, new) if name not in changed]
    return [Obstacle(untracked, files) for untracked, files in ((False, changed), (True, in_the_way)) if files]


def _names(repo: Path, args: list[str]) -> list[str]:
    return [os.fsdecode(name) for name in gitutil.run_bytes(repo, args).stdout.split(b"\0") if name]


def _in_the_way(checkout: Path, old: str, new: str) -> list[str]:
    """The files that Git does not track, ignored ones included, at the paths the release adds: a plain ``git merge
    --ff-only`` would replace an ignored file without a word."""
    present = []
    for name in _names(checkout, ["diff", "--name-only", "--no-renames", "--diff-filter=A", "-z", old, new]):
        path = Path(name)
        # a file where the release needs a folder is in the way too
        for part in [*reversed(path.parents[:-1]), path]:
            full = checkout / part
            if os.path.lexists(full) and (part == path or full.is_symlink() or not full.is_dir()):
                present.append(part)
                break
    if not present:
        return []
    tracked = set(_names(checkout, ["ls-tree", "-r", "--name-only", "--full-tree", "-z", old]))
    found: set[str] = set()
    for part in present:
        full = checkout / part
        if full.is_dir() and not full.is_symlink():  # a folder: only the files Git does not track there
            found.update(_names(checkout, ["ls-files", "--others", "-z", "--", f":(top,literal){part}"]))
        elif str(part) not in tracked:
            found.add(str(part))
    return sorted(found)


def _tip(repo: Path, branch: str) -> str:
    found = gitutil.rev(repo, f"refs/heads/{branch}")
    if found is None:
        raise KankanError(Status.CONFIG_ERROR, messages.RELEASE_NO_BRANCH.format(branch=branch))
    return found


def _short(commit: str) -> str:
    return commit[:7]


# ---------------------------------------------------------------------- the release folder (T§4.1)

def managed(repo: Path, path: Path) -> bool:
    """Whether ``path`` is the release folder kankan made: a linked worktree of the repository with the marker."""
    if not worktrees.registered_linked(repo, path):
        return False
    marker = worktrees.git_dir(path) / MARKER
    return marker.is_file() and not marker.is_symlink()


def end_run(project: Project, reason: str) -> None:
    """End the open release ticket, if any. The caller holds the release lock, so the ticket is its own or the one of a
    release that was killed, whose suite may still be writing in the folder."""
    for directory, record in suitewarden.tickets(project.paths):
        if record.get("kind") == "release" and suitewarden.is_open(record):
            suitewarden.end_ticket(directory, "kankan", reason)


@contextlib.contextmanager
def _folder_git(path: Path) -> Iterator[None]:
    """A Git command that fails on the release folder (a file in it that cannot be removed, say) is explained: the user
    deletes the folder."""
    try:
        yield
    except KankanError as err:
        if err.status != Status.INTERNAL_ERROR:
            raise
        error = (err.data or {}).get("stderr") or err.message
        raise refusal("folder", messages.RELEASE_FOLDER_FAILED.format(folder=path, error=error)) from None


def folder(project: Project, commit: str) -> Path:
    """The release folder at ``commit``: made when it is missing, otherwise cleaned of everything but what Git
    ignores."""
    end_run(project, messages.RELEASE_OWNER_LOST)
    repo, path = project.paths.repo, project.paths.worktree_root / FOLDER
    if os.path.lexists(path):
        if not managed(repo, path):
            raise refusal("folder", messages.RELEASE_FOLDER_FOREIGN.format(folder=path))
        with _folder_git(path):
            clean(path)
            gitutil.run(path, [*_NO_HOOKS, "checkout", "-q", "--detach", commit])
            gitutil.run(path, [*_NO_HOOKS, "clean", "-q", "-ffd"])  # what the ignore rules of `commit` no longer cover
        return path
    path.parent.mkdir(parents=True, exist_ok=True)
    with _folder_git(path):
        try:
            # --force takes over the registration of a folder the user deleted, without a prune of other worktrees
            gitutil.run(repo, [*_NO_HOOKS, "worktree", "add", "--force", "--detach", str(path), commit])
            (worktrees.git_dir(path) / MARKER).write_text(FOLDER + "\n", encoding="utf-8")
        except BaseException:  # also Ctrl-C: a folder without its marker would be taken for the user's
            gitutil.run(repo, ["worktree", "remove", "--force", str(path)], check=False)
            raise
    return path


def clean(path: Path) -> None:
    """Undo what was changed in the release folder; the files Git ignores stay."""
    gitutil.run(path, [*_NO_HOOKS, "reset", "-q", "--hard"])
    gitutil.run(path, [*_NO_HOOKS, "clean", "-q", "-ffd"])


# ---------------------------------------------------------------------- what is released (T§5)

def cards_between(repo: Path, old: str, new: str) -> list[dict[str, str]]:
    """The cards integrated in ``old..new``, oldest first: the first-parent commits with a ``Kankan-Card`` trailer. A card
    merged more than once is one entry, that of its last merge."""
    # separators that str.strip() keeps
    text = gitutil.out(repo, ["log", "--first-parent", "--reverse",
                              "--format=%s%x01%(trailers:key=Kankan-Card,valueonly,separator=%x2c)%x02",
                              f"{old}..{new}"])
    result: dict[str, dict[str, str]] = {}
    for entry in text.split("\x02"):
        title, _, short = entry.strip("\n").partition("\x01")
        if short.strip():
            card = short.split(",")[0].strip()
            result.pop(card, None)  # listed where its last merge is
            result[card] = {"short": card, "title": title}
    return list(result.values())


def _count(number: int, what: str) -> str:
    return f"{number} {what}" + ("" if number == 1 else "s")


# ---------------------------------------------------------------------- the command

class _Release:
    def __init__(self, project: Project, skip_tests: bool, say: Say) -> None:
        self.project = project
        self.repo = project.paths.repo
        self.skip_tests = skip_tests
        self.say = say
        self.user = project.cfg.user_branch
        self.branch = project.cfg.integration_branch
        self.tested = _tip(self.repo, self.branch)
        self.old = _tip(self.repo, self.user)
        self.command = str(project.settings.get("test_command") or "").strip()
        self.moving = False

    def run(self) -> tuple[dict[str, Any], str]:
        if gitutil.is_ancestor(self.repo, self.tested, self.old):
            return {"released": False}, messages.RELEASE_NOTHING.format(user=self.user, branch=self.branch)
        self.check()
        seconds = None if self.skip_tests else self.test()
        self.moving = True
        blocked = self.move()
        if blocked is not None:
            text = messages.RELEASE_BLOCKED_SKIPPED if self.skip_tests else messages.RELEASE_BLOCKED_PASSED
            raise refusal("cannot_move", text.format(commit=_short(self.tested), user=self.user, reason=blocked),
                          **({} if self.skip_tests else {"commit": self.tested}))
        return self.report(seconds)

    def ahead_text(self, tip: str) -> str:
        count = worktrees.commits_ahead(self.repo, tip, self.tested)
        return messages.RELEASE_USER_AHEAD.format(user=self.user, branch=self.branch, commits=_count(count, "commit"))

    def check(self) -> None:
        """Checks 3 to 5 of F§3.1."""
        if not gitutil.is_ancestor(self.repo, self.old, self.tested):
            raise refusal("user_branch_ahead", self.ahead_text(self.old))
        checkout = checkout_of(self.repo, self.user)
        obstacles = checkout_obstacle(checkout, self.old, self.tested) if checkout is not None else []
        if obstacles:
            obstacle = obstacles[0]
            text = messages.RELEASE_IN_THE_WAY if obstacle.untracked else messages.RELEASE_CHANGED
            raise refusal("files_in_the_way" if obstacle.untracked else "changes",
                          text.format(user=self.user, folder=checkout, files=obstacle.text()))
        if not self.command and not self.skip_tests:
            raise refusal("no_test_command", messages.RELEASE_NO_TEST_COMMAND)

    # ---- the test run (T§4)

    def test(self) -> float:
        """The full suite on the tested commit; the seconds it took. Anything but a pass raises."""
        log = releasecard.state_dir(self.project.paths) / releasecard.LOG
        log.unlink(missing_ok=True)  # kept until the next release
        path = folder(self.project, self.tested)
        self.prepare(path)
        directory, record = self.run_suite(path)
        state = record.get("state")
        if state == "passed":
            return float(record.get("seconds") or 0)
        if state not in ("failed", "timeout"):
            text = suitewarden.result_text(directory, record)
            if state == "crashed" and not (directory / "output.log").exists():  # it never started: only its own log
                text = f"{text} {messages.SUITE_LOG.format(log=directory / 'runner.log')}"
            raise refusal(str(state), messages.RELEASE_NOT_TESTED.format(text=text))
        raise self.failed(directory, record, log)

    def prepare(self, path: Path) -> None:
        command = str(self.project.settings.get("release_prepare_command") or "").strip()
        if not command:
            return
        self.say(messages.RELEASE_PREPARING.format(folder=path, command=command))
        limit = float(self.project.settings.get("test_timeout"))
        ok, timed_out, code, output = integrate.run_command(command, path, limit)
        if not ok:
            raise refusal("prepare_failed", messages.RELEASE_PREPARE_FAILED.format(
                how=_how(None if timed_out else code, limit), output=inspector.redact_values(output)))
        # the suite tests exactly the commit, whatever the command changed or checked out
        with _folder_git(path):
            gitutil.run(path, [*_NO_HOOKS, "checkout", "-q", "-f", "--detach", self.tested])

    def run_suite(self, path: Path) -> tuple[Path, dict[str, Any]]:
        """The ticket's directory and its final record; an interruption ends the ticket and all it runs."""
        directory: Optional[Path] = None
        try:
            directory, record = suitewarden.create_release(self.project, path, self.command)
            self.say(messages.RELEASE_TESTING.format(commit=_short(self.tested), branch=self.branch,
                                                     ticket=directory.name))
            told: Optional[tuple[Any, ...]] = None
            told_end: Optional[float] = None
            while suitewarden.is_open(record):
                found = suitewarden.times(record)
                now = (record.get("state"), found["position"], len(record.get("warnings") or []))
                end = time.time() + found["end_seconds"] if found["end_seconds"] is not None else None
                moved = end is not None and (told_end is None or abs(end - told_end) > END_MOVED_SECONDS)
                if now != told or moved:
                    self.say(suitewarden.progress_text(directory, record))
                    told, told_end = now, end
                time.sleep(POLL_SECONDS)
                record = suitewarden.settle(directory) or record
        finally:
            end_run(self.project, messages.RELEASE_TICKET_REASON)  # also one whose creation was interrupted
            if directory is not None:  # not before: the runner could delete the ticket while it is read
                # the mark only lets the ticket go earlier: a full disk, say, must not replace the outcome
                with contextlib.suppress(OSError, FileLockTimeout):
                    suitewarden.mark_notified(directory)
        return directory, record

    def failed(self, directory: Path, record: dict[str, Any], log: Path) -> KankanError:
        """The failure told to the user, with the fix card (T§6)."""
        timed_out = record.get("state") == "timeout"
        how = _how(None if timed_out else record.get("exit_code"), float(record.get("limit") or 0))
        try:
            shutil.copyfile(directory / "output.log", log)
            log.chmod(0o600)
        except FileNotFoundError:
            pass
        except OSError:  # a full disk, say: the failure is told all the same, with the ticket's own log
            with contextlib.suppress(OSError):
                log.unlink()
            log = directory / "output.log"
        seconds = suitewarden.duration_text(record.get("seconds"))
        text = messages.RELEASE_FAILED.format(
            commit=_short(self.tested), branch=self.branch, how=how, seconds=seconds, user=self.user, log=log,
            output=inspector.redact_values(suitewarden.output_tail(directory, integrate.OUTPUT_TAIL)))
        self.say(text)  # at once: the board may take a while to answer, or not answer
        failure = releasecard.Failure(commit=self.tested, branch=self.branch, command=self.command, how=how,
                                      seconds=seconds, log=log, ticket=directory.name)
        reported = releasecard.report(self.project, failure)
        data: dict[str, Any] = {"test_failed": True, "commit": self.tested, "log": str(log)}
        if reported.card is not None:
            data["card"] = reported.card
        if reported.error is not None:
            data["card_error"] = reported.error
        return refusal("test_failed", messages.RELEASE_FAILED_SHORT.format(
            commit=_short(self.tested), user=self.user, log=log, card=reported.text), **data)

    # ---- moving the user branch (T§5)

    def move(self) -> Optional[str]:
        """The user branch at the tested commit, or why it cannot be moved. A branch that changes between the reading
        and the move is read again, once."""
        for _ in range(2):
            now = _tip(self.repo, self.user)
            if gitutil.is_ancestor(self.repo, self.tested, now):
                return None  # also when the user merged by hand meanwhile
            if not gitutil.is_ancestor(self.repo, now, self.tested):
                return self.ahead_text(now)
            checkout = checkout_of(self.repo, self.user)
            if checkout is None:
                updated = gitutil.run(self.repo, ["update-ref", "-m", "kankan release", f"refs/heads/{self.user}",
                                                  self.tested, now], check=False)
                if updated.returncode != 0 and _tip(self.repo, self.user) == now:  # not a branch that moved
                    return messages.RELEASE_BLOCKED_UPDATE.format(error=updated.stderr.strip())
                continue
            obstacles = checkout_obstacle(checkout, now, self.tested)
            if obstacles:
                texts = [(messages.RELEASE_BLOCKED_IN_THE_WAY if found.untracked else messages.RELEASE_BLOCKED_CHANGED)
                         .format(folder=checkout, files=found.text()) for found in obstacles]
                return " ".join([*texts, messages.RELEASE_BLOCKED_THEN.format(commit=self.tested)])
            with _signals_held():  # the repository's own hooks run, as in a merge by hand
                merged = gitutil.run(checkout, ["merge", "--ff-only", "--no-overwrite-ignore", self.tested],
                                     check=False)
            if merged.returncode != 0:
                return messages.RELEASE_BLOCKED_GIT.format(
                    folder=checkout, commit=self.tested, error=(merged.stderr or merged.stdout).strip())
        if gitutil.is_ancestor(self.repo, self.tested, _tip(self.repo, self.user)):
            return None
        return messages.RELEASE_BLOCKED_REF

    def report(self, seconds: Optional[float]) -> tuple[dict[str, Any], str]:
        cards = cards_between(self.repo, self.old, self.tested)
        tip = _tip(self.repo, self.branch)
        newer = cards_between(self.repo, self.tested, tip)
        tests = messages.RELEASE_TESTS_SKIPPED if seconds is None else \
            messages.RELEASE_TESTS_PASSED.format(seconds=suitewarden.duration_text(seconds))
        lines = [messages.RELEASE_DONE.format(user=self.user, commit=_short(self.tested), tests=tests,
                                              cards=f"{_count(len(cards), 'card')}, " if cards else ""),
                 *(f"- {card['title']}" for card in cards), *([""] if cards else []), messages.RELEASE_NOT_PUSHED]
        if newer:
            lines.append(messages.RELEASE_NEWER.format(branch=self.branch, cards=_count(len(newer), "newer card"),
                                                       them="it" if len(newer) == 1 else "them"))
        elif not gitutil.is_ancestor(self.repo, tip, self.tested):
            lines.append(messages.RELEASE_NEWER_COMMITS.format(branch=self.branch))
        return {"released": True, "commit": self.tested, "cards": cards, "newer": len(newer),
                "tests": "skipped" if seconds is None else "passed", "seconds": seconds}, "\n".join(lines)

    def log(self, outcome: str) -> None:
        # neither a record that cannot be written nor an interruption of the writing replaces the outcome
        with contextlib.suppress(OSError, KeyboardInterrupt):
            self.project.log("release", commit=self.tested, old=self.old,
                             tests="skipped" if self.skip_tests else "suite", outcome=outcome)


@contextlib.contextmanager
def _signals_held() -> Iterator[None]:
    """Within the block, an interruption waits, also for the Git commands started there, which inherit the mask: a merge
    cut off half-way would leave a part of the new files in the user's checkout."""
    previous = signal.pthread_sigmask(signal.SIG_BLOCK, (signal.SIGINT, signal.SIGTERM, signal.SIGHUP))
    try:
        yield
    finally:
        signal.pthread_sigmask(signal.SIG_SETMASK, previous)


def _how(code: Optional[int], limit: float) -> str:
    """How a command ended: its exit code, or None for its time limit."""
    return messages.RELEASE_TIME_LIMIT.format(limit=suitewarden.duration_text(limit)) if code is None \
        else messages.RELEASE_EXIT_CODE.format(code=code)


def run(project: Project, *, skip_tests: bool, say: Say) -> tuple[dict[str, Any], str]:
    """``kankan release [--skip-tests]``: the data and the text of a release, or of nothing to release. Every other end
    raises (T§2), an interruption too."""
    with lock(project):
        release = _Release(project, skip_tests, say)
        try:
            data, text = release.run()
        except KankanError as err:
            release.log(str((err.data or {}).get("reason") or err.status.value))
            raise
        except KeyboardInterrupt:
            release.log("interrupted")
            text = messages.RELEASE_INTERRUPTED_LATE if release.moving else messages.RELEASE_INTERRUPTED
            raise refusal("interrupted", text.format(user=release.user, commit=_short(release.tested))) from None
        release.log("released" if data["released"] else "nothing")
        return data, text
