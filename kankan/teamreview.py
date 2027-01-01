"""Prepare detached worktree snapshots and teammate invocations (skills T§9.1)."""

from __future__ import annotations

import os
import shlex
import shutil
import stat
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, ContextManager, Iterator, Optional, Sequence

from kankan import gitutil
from kankan.config import FileLockTimeout, Paths, file_lock, project_lock
from kankan.errors import KankanError, Status
from kankan.model_catalog import AgentType, is_free
from kankan.trello import Card
from kankan import boardsettings, checklists, costs, globalcommands, instances, login, messages, partners, reserve as reserves, reviewloop, worktrees
from kankan.adapters import (expand, has_full_access, has_shipped_full_access, load_adapter, program, saved_teamreview,
                             template_program)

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
    role: str | None = None  # teamreview-loop T§3: ``new``, ``check`` or ``fixes``
    conversation: int | None = None


@dataclass(frozen=True)
class TeamReview:
    cwd: str | None
    skipped: str | None
    timeout_seconds: int
    teammates: list[Teammate]
    notes: list[str]
    round: int | None = None
    max_rounds: int | None = None
    not_continued: list[dict[str, Any]] = field(default_factory=list)

    def text(self) -> str:
        lines = [self.skipped or messages.TEAMREVIEW_READY.format(cwd=self.cwd, seconds=self.timeout_seconds)]
        if self.round is not None:
            lines.append(messages.TEAMREVIEW_ROUND_TEXT.format(round=self.round, rounds=self.max_rounds))
        lines += [t.display if t.conversation is None else messages.TEAMREVIEW_REQUEST_TEXT.format(
            conversation=t.conversation, role=t.role, command=t.display) for t in self.teammates]
        lines += [messages.TEAMREVIEW_NOT_CONTINUED_TEXT.format(**entry) for entry in self.not_continued]
        return "\n".join([*lines, *self.notes])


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
        # ls-files reports nested repositories as directory entries
        names = [name for name in untracked.split(b"\0") if name and not name.endswith(b"/")]
        for name in names:
            relative = os.fsdecode(name)
            target = path / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(author / relative, target, follow_symlinks=False)
        if names:  # so that `git diff <branch>`, the request's view of the change, shows them
            gitutil.run_bytes(path, ["update-index", "--add", "-z", "--stdin"], input=b"\0".join(names) + b"\0")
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
    return Facts(boardsettings.limit_blocks(project), login.harnesses_out(project.paths), globalcommands.paused(project),
                 card_key, prompt, reserves.left_out(project) if reserve else {})


def with_prompt(argv: list[str], prompt_file: Path, *, harness: str = "") -> list[str]:
    """``argv`` run by the wrapper that gives it ``prompt_file`` on its standard input."""
    from kankan import agy_stream
    import sys
    if program(harness) == "agy" and agy_stream.is_agy_stream(argv):
        argv = [sys.executable, "-m", "kankan.agy_stream", "--", *argv]
    return ["bash", str(WRAPPER), str(prompt_file.expanduser().resolve()), "--", *argv]


def unavailable(project: Project, agent_type: AgentType, facts: Facts, *, loop: bool = False) -> Optional[str]:
    """Why ``agent_type`` cannot be asked, or None, without starting a harness or running a model check. ``loop`` judges
    the command of a new conversation of the team review loop."""
    harness = agent_type.harness
    if harness in facts.paused:
        return messages.TEAMREVIEW_PAUSED.format(harness=harness)
    adapter = load_adapter(project.main_checkout, harness)
    if boardsettings.cost_refused(project, facts.card_key, agent_type):
        return messages.TEAMREVIEW_NOT_FREE.format(type=agent_type.name)  # devin-harness T§8
    if not facts.prompt and (has_full_access(adapter, adapter.teamreview)
                             or has_shipped_full_access(harness, adapter.teamreview)):
        return messages.TEAMREVIEW_NEEDS_PROMPT.format(type=agent_type.name)
    template = (loop and adapter.teamreview_keep) or adapter.teamreview
    if not template:
        return messages.TEAMREVIEW_NO_COMMAND.format(harness=harness)
    if template_program(template, model=agent_type.model, effort=agent_type.effort) is None:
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


def _candidates(project: Project, prompt: bool, *, loop: bool = False) -> reviewloop.Candidates:
    """The selected teammates that can be asked, in the order of the selection, and why the others cannot."""
    found = reviewloop.Candidates()
    read = facts(project, boardsettings.TEAMREVIEW, prompt, reserve=True)
    for agent_type in boardsettings.teammates(project):
        found.selected[agent_type.name] = agent_type
        reason = unavailable(project, agent_type, read, loop=loop)
        if reason is not None:
            found.reasons[agent_type.name] = reason
            continue
        found.available.append(agent_type)
        found.adapters[agent_type.harness] = load_adapter(project.main_checkout, agent_type.harness)
    return found


def teammates(project: Project, prompt_file: Path | None = None, *, cwd: Path | None = None,
              skip_reason: str | None = None, timeout_minutes: int | None = None) -> TeamReview:
    """Resolve effective settings and local commands, without starting a harness or running a model check."""
    notes: list[str] = []
    available: list[Teammate] = []
    if skip_reason is None:
        candidates = _candidates(project, prompt_file is not None)
        notes = candidates.notes
        for agent_type in candidates.available:
            adapter = candidates.adapters[agent_type.harness]
            argv = expand(adapter.teamreview, model=agent_type.model, effort=agent_type.effort)
            if prompt_file is not None:
                argv = with_prompt(argv, prompt_file, harness=agent_type.harness)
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


def prepare(ctx: AgentContext, prompt_file: Path | None = None, *, round_number: int | None = None,
            fixes_file: Path | None = None, checks: Sequence[str] = ()) -> TeamReview:
    """Prepare the round outside the project lock and recheck the card before publishing it. In implementation, a round
    with a request is one of the team review loop (teamreview-loop T§3)."""
    project = ctx.project
    if ctx.phase != "impl" and (round_number is not None or fixes_file is not None or checks):
        raise KankanError(Status.USAGE_ERROR, messages.TEAMREVIEW_LOOP_OPTIONS)
    with snapshot_lock(project.paths, ctx.instance):
        _bound_card(ctx)
        options = None
        if ctx.phase == "impl":
            options = reviewloop.options(ctx.record, partners.task_dir(project.paths, ctx.instance, str(ctx.task["id"])),
                                         round_number, prompt_file, fixes_file, checks)
        prompt_data = _read_prompt(prompt_file) if prompt_file is not None else None
        fixes_data = _read_prompt(fixes_file) if fixes_file is not None else None
        check_data = {number: _read_prompt(path) for number, path in options.checks.items()} if options else {}
        if ctx.phase == "impl":  # no old request may run against the new snapshot
            reviewloop.withdraw(project.paths, ctx.instance,
                                partners.task_dir(project.paths, ctx.instance, str(ctx.task["id"])))
        path = _snapshot(project, ctx.instance, _path(project, ctx.instance))
        try:
            timeout_minutes = project.settings.get("teamreview_timeout_minutes")
            combined = (_write_prompt(project, path, prompt_data, timeout_minutes)
                        if prompt_data is not None and options is None else None)
            card = _bound_card(ctx)
            item = messages.TEAMREVIEW_SKIP_OPTION.format(phase=messages.PHASE_NAMES[ctx.phase])
            skip_reason = item if checklists.option(card, item, project.settings) else None
            if options is None:
                return _recorded(ctx, path, combined, teammates(project, combined, cwd=path, skip_reason=skip_reason,
                                                                timeout_minutes=timeout_minutes))
            return _loop_round(ctx, options, path, skip_reason, timeout_minutes, prompt_data, fixes_data, check_data)
        except BaseException:
            try:
                _remove_snapshot(project, path)
            except Exception:
                pass
            raise


def _recorded(ctx: AgentContext, path: Path, prompt_file: Path | None, review: TeamReview) -> TeamReview:
    """The round noted for the card's token counts, its teammates then saving their conversations until they are
    counted and deleted; unchanged when it cannot be noted (card-cost T§5.2)."""
    paths = ctx.project.paths
    mates = [{"type": mate.type, "harness": mate.harness, "model": mate.model} for mate in review.teammates]
    if not mates or not costs.guard(paths, "record_round", ctx.card_id, costs.record_round, paths, ctx.task,
                                    ctx.instance, mates, str(path), os.environ):
        return review
    saved = []
    for mate in review.teammates:
        argv = expand(saved_teamreview(load_adapter(ctx.project.main_checkout, mate.harness)), model=mate.model,
                      effort=mate.effort)
        if prompt_file is not None:
            argv = with_prompt(argv, prompt_file, harness=mate.harness)
        saved.append(replace(mate, argv=argv, display=shlex.join(argv)))
    return replace(review, teammates=saved)


def _loop_round(ctx: AgentContext, options: reviewloop.Options, path: Path, skip_reason: str | None, minutes: int,
                prompt: bytes | None, fixes: bytes | None, checks: dict[int, bytes]) -> TeamReview:
    """Choose who is asked in a round of the loop and record the requests."""
    def result(skipped: str | None, chosen: reviewloop.Round, notes: list[str]) -> TeamReview:
        return TeamReview(str(path), skipped, minutes * 60, [
            Teammate(r.agent_type.name, r.agent_type.harness, r.agent_type.model, r.agent_type.effort, r.argv,
                     shlex.join(r.argv), r.role, r.conversation) for r in chosen.requests],
            notes, options.round, options.max_rounds, chosen.not_continued)

    if skip_reason is not None:
        return result(skip_reason, reviewloop.Round(), [])
    candidates = _candidates(ctx.project, True, loop=True)
    preambles = {role: text.format(budget=budget_minutes(minutes), minutes=minutes).encode("utf-8")
                 for role, text in (("new", messages.TEAMREVIEW_PREAMBLE), ("fixes", messages.TEAMREVIEW_PREAMBLE),
                                    ("check", messages.TEAMREVIEW_CHECK_PREAMBLE))}
    chosen = reviewloop.record_round(ctx, options, candidates, path, preambles, prompt, fixes, checks)
    if chosen.requests:
        try:
            ctx.log("teamreview_round", round=options.round,
                    teammates=[{"type": r.agent_type.name, "role": r.role} for r in chosen.requests])
        except OSError:  # the round is published: failing now would remove the snapshot it needs
            pass
    return result(None if chosen.requests else messages.TEAMREVIEW_NO_TEAMMATE, chosen, candidates.notes)


def _bound_card(ctx: AgentContext) -> Card:
    from kankan.agentcmds import locked_card

    with project_lock(ctx.project.paths):
        instances.verify_owner(ctx.project, ctx.instance, ctx.session)
        card, _, _ = locked_card(ctx)
        return card
