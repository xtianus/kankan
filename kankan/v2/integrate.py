"""The integration phase (workflow technical §10), ``kankan resolve`` (§13.2) and merge requests (§14), the version
0.2 copy of ``kankan.integrate``; it absorbs the verification policy (§10.2), formerly ``policy.py``. ``kankan block``
and its journal are in ``blocks.py``.

The project lock is held only for short critical sections (workflow T§3.4): never across a test run, a merge in a
worktree, a fetch or a wait for an agent."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Mapping, Optional, Sequence

from kankan import gitutil
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import validate_short_link
from kankan.trello import Card
from kankan.v2 import blocks, cards, checklists, messages, overlap, tmux_names, worktrees
from kankan.v2.cards import AdminActor, Record

if TYPE_CHECKING:
    from kankan.refstore import RefValue
    from kankan.tmux import Tmux
    from kankan.v2.project import Project

# ---------------------------------------------------------------------- the verification policy (workflow T§10.2)

Policy = Literal["docs_only", "none", "focused", "full"]

SKIP_ALL = "skip all tests"
SKIP_FULL = "skip full test suite and kankan verify"
OPTION_ITEMS: tuple[str, ...] = (SKIP_ALL, SKIP_FULL)


def policy(diff_paths: Sequence[str], doc_globs: Sequence[str], options: Mapping[str, bool]) -> Policy:
    """``docs_only`` when every changed path matches a documentation glob (an empty diff is not documentation-only, and
    documentation beats the test skips); else ``none`` when ``skip all tests`` is on (it beats the other skip),
    ``focused`` when ``skip full test suite and kankan verify`` is, and ``full``. ``options`` says by item name whether
    each of ``OPTION_ITEMS`` is on (a missing name is off). The path matcher is the one of ``overlap`` (segment globs,
    ``*`` not crossing ``/``, ``**`` crossing), so affected files and documentation globs mean the same thing."""
    if diff_paths and all(any(overlap.path_matches(glob, path) for glob in doc_globs) for path in diff_paths):
        return "docs_only"
    if options.get(SKIP_ALL, False):
        return "none"
    if options.get(SKIP_FULL, False):
        return "focused"
    return "full"


def diff_paths(repo: Path, integration_branch: str, branch: Optional[str]) -> list[str]:
    """``git diff --name-only <integration_branch>...<branch>``: the files the card branch changes (none without a
    branch, or when Git cannot tell)."""
    if not branch:
        return []
    proc = gitutil.run(repo, ["diff", "--name-only", f"refs/heads/{integration_branch}...refs/heads/{branch}"],
                       check=False)
    return [line for line in proc.stdout.splitlines() if line.strip()] if proc.returncode == 0 else []


def card_policy(project: Project, card: Card, branch: Optional[str], integration_branch: str) -> Policy:
    """The policy of a card from its live read (the test options of its `Workflow` checklist or the workflow
    defaults) and its branch against its integration branch."""
    settings = project.settings
    options = {item: checklists.option(card, item, settings) for item in OPTION_ITEMS}
    return policy(diff_paths(project.paths.repo, integration_branch, branch), list(settings.get("doc_globs")), options)


# ---------------------------------------------------------------------- resolve (workflow T§13.2)

def find_record(project: Project, short: str) -> Optional[tuple[RefValue, Record]]:
    """The record of the card with the short link ``short``, if it has one."""
    for value in cards.parse_records(project).values():
        if isinstance(value, KankanError):
            continue
        try:
            record = Record.from_blob(value.meta)
        except KankanError:
            continue
        if record.short == short:
            return value, record
    return None


def resolve_help(short: str, blocked: Path, remaining: Sequence[str]) -> str:
    files = "\n".join(f"  - {path}" for path in remaining) or messages.RESOLVE_NO_FILES
    return messages.RESOLVE_HELP.format(short=short, path=blocked, files=files)


def resolve(project: Project, short: str, done: bool, tmux: Optional[Tmux] = None) -> tuple[dict[str, Any], str]:
    """``kankan resolve <shortLink> [--done]``, only for a blocked merge (a ``blocked-<shortLink>`` worktree; without
    one, ``needs_action`` saying to comment and move the card on the board). Without ``done``: the files still in
    conflict, the steps, and the tmux session ``<hidden><project>-resolve-<shortLink>`` opened in the worktree (kept
    when it exists). With ``done``: the merge committed and the worktree clean (``needs_action`` with the steps
    otherwise), the worktree removed, then, under the project lock, a card still in `Blocked` moved to the bottom of
    `Integration` (``review_cycle`` and ``test_failures`` reset, ``block`` cleared). A card the user already moved out
    of `Blocked` stays where it is. Repeated after the worktree's removal, the move of a card still blocked by a merge
    is finished."""
    validate_short_link(short)
    blocked = blocks.blocked_worktree(project.paths, short)
    if not (blocked / ".git").exists():
        if done and _blocked_merge(project, short):
            return _resolved(project, short)
        raise KankanError(Status.NEEDS_ACTION, messages.RESOLVE_NOTHING.format(short=short), {"short": short})
    remaining = blocks.conflicts(blocked)
    help_text = resolve_help(short, blocked, remaining)
    if not done:
        from kankan.tmux import Tmux as RealTmux
        server = tmux or RealTmux()
        name = tmux_names.resolve_session(project.settings, project.paths.project, short)
        if not server.has_session(name):
            server.new_session(name, str(blocked), ["bash", "-c", 'printf "%s\\n" "$KANKAN_RESOLVE_HELP"; '
                                                    'exec "${SHELL:-bash}"'], env={"KANKAN_RESOLVE_HELP": help_text})
            server.set_option(name, tmux_names.REPO_OPTION, str(project.paths.repo))
        return ({"short": short, "worktree": str(blocked), "conflicts": remaining, "tmux_session": name},
                help_text + messages.RESOLVE_SESSION.format(session=name))
    problems = []
    if worktrees.merge_in_progress(blocked):
        problems.append(messages.RESOLVE_MERGE_OPEN)
    dirty = worktrees.dirty_files(blocked)
    if dirty:
        problems.append(messages.RESOLVE_UNCLEAN.format(files=", ".join(dirty)))
    if problems:
        raise KankanError(Status.NEEDS_ACTION, "; ".join(problems) + "\n" + help_text, {"problems": problems})
    gitutil.run(project.paths.repo, ["worktree", "remove", str(blocked)])
    project.log("blocked_worktree_removed", short=short, worktree=str(blocked))
    return _resolved(project, short)


def _blocked_merge(project: Project, short: str) -> bool:
    found = find_record(project, short)
    return found is not None and found[1].stage == "blocked" and bool((found[1].block or {}).get("merge"))


def _resolved(project: Project, short: str) -> tuple[dict[str, Any], str]:
    """The card of a finished blocked merge to the bottom of `Integration`, when it is still in `Blocked`."""
    cfg = project.cfg
    with project_lock(project.paths):
        found = find_record(project, short)
        fresh = project.board.card(found[1].card, LIVE) if found is not None else None
        if found is None or fresh is None or fresh.closed or found[1].stage != "blocked" \
                or fresh.list_id != cfg.lists["blocked"]:
            return {"short": short, "stage": found[1].stage if found else None}, \
                messages.RESOLVE_DONE_LEFT.format(short=short)
        value, record = found
        new = record.evolve(stage="integration", review_cycle=0, test_failures=0, block=None, cause="resolved",
                            claim_order=None, claim_assignment=None)
        cards.transition(project, AdminActor(), fresh, value, new, messages.RESOLVED.format(short=short), "resolved")
    project.log("resolved", short=short)
    return {"short": short, "stage": "integration"}, messages.RESOLVE_DONE_MOVED.format(short=short)
