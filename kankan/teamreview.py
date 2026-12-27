"""Prepare detached worktree snapshots and teammate invocations (skills T§9.1)."""

from __future__ import annotations

import os
import shlex
import shutil
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, ContextManager, Iterator, Optional

from kankan import gitutil
from kankan.config import FileLockTimeout, Paths, file_lock, project_lock
from kankan.errors import KankanError, Status
from kankan.model_catalog import AgentType, is_free
from kankan.trello import Card
from kankan import boardsettings, checklists, globalcommands, instances, login, messages, reserve as reserves, worktrees
from kankan.adapters import expand, has_full_access, has_shipped_full_access, load_adapter

if TYPE_CHECKING:
    from kankan.agentcmds import AgentContext
    from kankan.project import Project

PREFIX = "teamreview-"
WRAPPER = Path(__file__).resolve().parent / "scripts" / "teamreview-run.sh"
MARKER = "kankan-teamreview"
PROMPT_NAME = "kankan-teamreview-prompt.md"


@dataclass(frozen=True)
class Teammate:
    type: str
    harness: str
    model: str
    effort: str
    argv: list[str]
    display: str


@dataclass(frozen=True)
class TeamReview:
    cwd: str | None
    skipped: str | None
    timeout_seconds: int
    teammates: list[Teammate]
    notes: list[str]

    def text(self) -> str:
        summary = self.skipped or messages.TEAMREVIEW_READY.format(cwd=self.cwd, seconds=self.timeout_seconds)
        return "\n".join([summary, *(t.display for t in self.teammates), *self.notes])


def _path(project: Project, instance: str) -> Path:
    instances.parse_name(instance)
    return project.paths.worktree_root.resolve() / (PREFIX + instance)


def snapshot_lock_path(paths: Paths, instance: str) -> Path:
    instances.parse_name(instance)
    return paths.kankan_dir / f"{PREFIX}{instance}.lock"


def snapshot_lock(paths: Paths, instance: str, *, timeout: float = 60) -> ContextManager[None]:
    return file_lock(snapshot_lock_path(paths, instance), timeout=timeout, what="team review lock", nofollow=True)


@contextmanager
def snapshot_cleanup_lock(paths: Paths, instance: str, *, wait: bool = False) -> Iterator[bool]:
    """Yield False on contention during automatic cleanup. Explicit cleanup uses the normal deadline."""
    with ExitStack() as stack:
        try:
            lock = snapshot_lock(paths, instance) if wait else snapshot_lock(paths, instance, timeout=0)
            stack.enter_context(lock)
        except FileLockTimeout:
            if wait:
                raise
            yield False
        else:
            yield True


def _backlink(admin: Path, dotgit: Path) -> bool:
    try:
        registered = os.fsdecode((admin / "gitdir").read_bytes().removesuffix(b"\n"))
    except OSError:
        return False
    return (admin / registered).resolve() == dotgit


def _registration(project: Project, path: Path) -> Path | None:
    """The Git administrative directory of this checkout's own registration."""
    dotgit = path / ".git"
    if not dotgit.is_file() or dotgit.is_symlink():
        return None
    result = gitutil.run_bytes(project.paths.repo, ["rev-parse", "--resolve-git-dir", str(dotgit)], check=False)
    if result.returncode != 0:
        return None
    admin = Path(os.fsdecode(result.stdout.removesuffix(b"\n"))).resolve()
    if admin.parent == (project.paths.gcd / "worktrees").resolve() and _backlink(admin, dotgit):
        return admin
    return None


def is_managed(admin: Path, worktree_name: str) -> bool:
    marker = admin / MARKER
    try:
        return marker.is_file() and not marker.is_symlink() and marker.read_bytes() == os.fsencode(worktree_name + "\n")
    except OSError:
        return False


def remove_snapshot(project: Project, instance: str) -> bool:
    """Remove only a kankan-managed detached worktree at the snapshot path."""
    with snapshot_lock(project.paths, instance):
        return _remove_snapshot(project, _path(project, instance))


def _remove_snapshot(project: Project, path: Path) -> bool:
    if path.is_symlink():
        return False
    if path.exists():
        admin = _registration(project, path)
        if admin is None or not is_managed(admin, path.name):
            return False
    elif not any(not admin.is_symlink() and is_managed(admin, path.name) and _backlink(admin, path / ".git")
                 for admin in (project.paths.gcd / "worktrees").glob("*")):
        return False  # a disappeared snapshot can still have a registration to remove
    if not any(entry.get("worktree") == str(path) and entry.get("detached")
               for entry in worktrees.worktree_list(project.paths.repo)):
        return False
    return gitutil.run(project.paths.repo, ["worktree", "remove", "--force", str(path)], check=False).returncode == 0


def snapshot(project: Project, instance: str) -> Path:
    """Copy the working state at the author's HEAD without writing to that checkout or its index."""
    with snapshot_lock(project.paths, instance):
        return _snapshot(project, instance, _path(project, instance))


def _snapshot(project: Project, instance: str, path: Path) -> Path:
    author = path.parent / instance
    read_only = ["--no-optional-locks", "-c", "core.fsmonitor=false"]
    head = gitutil.out(author, ["rev-parse", "HEAD"])
    diff = gitutil.run_bytes(author, [*read_only, "diff", "--binary", "--no-ext-diff", "--no-textconv",
                                     "--src-prefix=a/", "--dst-prefix=b/", head, "--"]).stdout
    untracked = gitutil.run_bytes(author, [*read_only, "ls-files", "--others", "--exclude-standard", "-z"]).stdout
    _remove_snapshot(project, path)
    if os.path.lexists(path):
        raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_OCCUPIED.format(path=path))
    gitutil.run(project.paths.repo, ["-c", f"core.hooksPath={os.devnull}", "worktree", "add", "--detach", str(path), head])
    try:
        admin = _registration(project, path)
        if admin is None:
            raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_REGISTRATION.format(path=path))
        (admin / MARKER).write_text(path.name + "\n", encoding="utf-8")
        if diff:
            gitutil.run_bytes(path, ["apply", "--index", "--whitespace=nowarn"], input=diff)
        for name in untracked.split(b"\0"):
            if not name or name.endswith(b"/"):  # ls-files reports nested repositories as directory entries
                continue
            relative = os.fsdecode(name)
            target = path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(author / relative, target, follow_symlinks=False)
    except OSError as err:
        _remove_snapshot(project, path)
        raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_COPY_FAILED.format(error=err)) from err
    except KankanError:
        _remove_snapshot(project, path)
        raise
    return path


@dataclass(frozen=True)
class Facts:
    """What ``unavailable`` needs that is the same for every agent type, read once."""
    limits: dict[str, dict[str, Any]]
    logged_out: set[str]
    paused: dict[str, Optional[float]]
    card_key: str  # the setting card whose type ``cost_refused`` judges
    prompt: bool  # whether the request reaches the harness in a prompt file
    reserved: dict[str, str]  # harness -> why its paid types are left out (usage-reserve T§7), without its name


def facts(project: Project, card_key: str, prompt: bool, *, reserve: bool) -> Facts:
    """``reserve`` says whether the usage reserve leaves types out; it has no default so that every caller chooses."""
    return Facts(boardsettings.limit_blocks(project), set(login.out(project.paths)), globalcommands.paused(project),
                 card_key, prompt, reserves.left_out(project) if reserve else {})


def with_prompt(argv: list[str], prompt_file: Path) -> list[str]:
    """``argv`` run by the wrapper that gives it ``prompt_file`` on its standard input."""
    return ["bash", str(WRAPPER), str(prompt_file.expanduser().resolve()), "--", *argv]


def unavailable(project: Project, agent_type: AgentType, facts: Facts) -> Optional[str]:
    """Why ``agent_type`` cannot be asked, or None, without starting a harness or running a model check."""
    harness = agent_type.harness
    if harness in facts.paused:
        return messages.TEAMREVIEW_PAUSED.format(harness=harness)
    adapter = load_adapter(project.main_checkout, harness)
    if boardsettings.cost_refused(project, facts.card_key, agent_type):
        return messages.TEAMREVIEW_NOT_FREE.format(type=agent_type.name)  # devin-harness T§8
    if not facts.prompt and (has_full_access(adapter, adapter.teamreview)
                             or has_shipped_full_access(harness, adapter.teamreview)):
        return messages.TEAMREVIEW_NEEDS_PROMPT.format(type=agent_type.name)
    argv = expand(adapter.teamreview, model=agent_type.model, effort=agent_type.effort)
    if not argv:
        return messages.TEAMREVIEW_NO_COMMAND.format(harness=harness)
    if shutil.which(argv[0]) is None:
        return messages.TEAMREVIEW_NOT_INSTALLED.format(harness=harness)
    # claude-model-checks T§2: a logout, a usage limit and a rejection skip the teammate with their reason
    status = boardsettings.check_status(project, agent_type)
    if harness in facts.logged_out or status == "logged_out":
        return messages.TEAMREVIEW_LOGGED_OUT.format(harness=harness)
    if harness in facts.limits or status == "limit":
        episode = facts.limits.get(harness) or {"cause": None}
        return messages.TEAMREVIEW_LIMITED.format(harness=harness,
                                                  reason=boardsettings.limit_text(episode, harness))
    if status == "rejected":
        return messages.TEAMREVIEW_MODEL_REJECTED.format(harness=harness)
    if harness in facts.reserved and not is_free({harness: adapter}, agent_type):
        return messages.TEAMREVIEW_LIMITED.format(harness=harness, reason=facts.reserved[harness])
    return None


def teammates(project: Project, prompt_file: Path | None = None, *, cwd: Path | None = None,
              skip_reason: str | None = None, timeout_minutes: int | None = None) -> TeamReview:
    """Resolve effective settings and local commands, without starting a harness or running a model check."""
    notes: list[str] = []
    available: list[Teammate] = []
    if skip_reason is None:
        read = facts(project, boardsettings.TEAMREVIEW, prompt_file is not None, reserve=True)
        for agent_type in boardsettings.teammates(project):
            reason = unavailable(project, agent_type, read)
            if reason is not None:
                notes.append(reason)
                continue
            adapter = load_adapter(project.main_checkout, agent_type.harness)
            argv = expand(adapter.teamreview, model=agent_type.model, effort=agent_type.effort)
            if prompt_file is not None:
                argv = with_prompt(argv, prompt_file)
            available.append(Teammate(agent_type.name, agent_type.harness, agent_type.model, agent_type.effort, argv,
                                      shlex.join(argv)))
    if not available and skip_reason is None:
        skip_reason = messages.TEAMREVIEW_NO_TEAMMATE
    minutes = project.settings.get("teamreview_timeout_minutes") if timeout_minutes is None else timeout_minutes
    return TeamReview(str(cwd) if cwd is not None else None, skip_reason, minutes * 60, available, notes)


def budget_minutes(minutes: int) -> int:
    return max(1, minutes * 2 // 3)


def _read_prompt(prompt_file: Path) -> bytes:
    try:
        resolved = prompt_file.expanduser().resolve()
        if not stat.S_ISREG(os.stat(resolved).st_mode):
            raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_PROMPT_UNREADABLE.format(
                path=prompt_file, error="not a regular file"))
        fd = os.open(resolved, os.O_RDONLY | os.O_NONBLOCK)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_PROMPT_UNREADABLE.format(
                    path=prompt_file, error="not a regular file"))
            with os.fdopen(fd, "rb", closefd=False) as handle:
                return handle.read()
        finally:
            os.close(fd)
    except (OSError, RuntimeError) as err:
        raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_PROMPT_UNREADABLE.format(
            path=prompt_file, error=err)) from err


def _write_prompt(project: Project, path: Path, data: bytes, minutes: int) -> Path:
    admin = _registration(project, path)
    if admin is None:
        raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_REGISTRATION.format(path=path))
    target = admin / PROMPT_NAME
    preamble = messages.TEAMREVIEW_PREAMBLE.format(budget=budget_minutes(minutes), minutes=minutes).encode("utf-8")
    try:
        fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb", closefd=False) as handle:
                handle.write(preamble)
                handle.write(data)
        finally:
            os.close(fd)
    except OSError as err:
        raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_COPY_FAILED.format(error=err)) from err
    return target


def prepare(ctx: AgentContext, prompt_file: Path | None = None) -> TeamReview:
    """Prepare the round outside the project lock and recheck the card before publishing it."""
    project = ctx.project
    with snapshot_lock(project.paths, ctx.instance):
        _bound_card(ctx)
        prompt_data = _read_prompt(prompt_file) if prompt_file is not None else None
        path = _snapshot(project, ctx.instance, _path(project, ctx.instance))
        try:
            timeout_minutes = project.settings.get("teamreview_timeout_minutes")
            combined = (_write_prompt(project, path, prompt_data, timeout_minutes)
                        if prompt_data is not None else None)
            card = _bound_card(ctx)
            item = messages.TEAMREVIEW_SKIP_OPTION.format(phase=messages.PHASE_NAMES[ctx.phase])
            skip_reason = item if checklists.option(card, item, project.settings) else None
            return teammates(project, combined, cwd=path, skip_reason=skip_reason, timeout_minutes=timeout_minutes)
        except BaseException:
            try:
                _remove_snapshot(project, path)
            except Exception:
                pass
            raise


def _bound_card(ctx: AgentContext) -> Card:
    from kankan.agentcmds import locked_card

    with project_lock(ctx.project.paths):
        instances.verify_owner(ctx.project, ctx.instance, ctx.session)
        card, _, _ = locked_card(ctx)
        return card
