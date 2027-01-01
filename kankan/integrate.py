"""The integration phase (workflow technical §10), ``kankan resolve`` (§13.2) and merge requests (§14), the version
0.2 copy of ``kankan.integrate``; it absorbs the verification policy (§10.2), formerly ``policy.py``. ``kankan block``
and its journal are in ``blocks.py``.

The project lock is held only for short critical sections (workflow T§3.4): never across a test run, a merge in a
worktree, a fetch or a wait for an agent."""

from __future__ import annotations

import hashlib
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, Mapping, NoReturn, Optional, Sequence

from kankan import fastpoll_titles
from kankan import clock, faults, gitutil
from kankan.boardreader import LIVE, max_age
from kankan.config import check_registry, project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import Create, Integration, RefValue, Update, card_ref, validate_short_link
from kankan.trello import Card, Label
from kankan import (agentcmds, blocks, cards, checklists, ibranches, instances, instancestate, labels, messages,
                       notify, overlap, prefix, tmux_names, workflow, worktrees, partners, suitewarden)
from kankan.agentcmds import AgentContext
from kankan.cards import AdminActor, Record
from kankan.instancestate import InstanceState

if TYPE_CHECKING:
    from kankan import tune
    from kankan.tmux import Tmux
    from kankan.project import Project

# ---------------------------------------------------------------------- the verification policy (workflow T§10.2)

Policy = Literal["no_changes", "docs_only", "none", "focused", "full"]

SKIP_FOCUSED = "skip focused tests"
CANNOT_RUN_CODES = (126, 127)  # the shell's codes for a command that is not executable or not found
SKIP_FULL = "skip full test suite and kankan verify"
OPTION_ITEMS: tuple[str, ...] = (SKIP_FOCUSED, SKIP_FULL)


def policy(diff_paths: Optional[Sequence[str]], doc_globs: Sequence[str], options: Mapping[str, bool]) -> Policy:
    """``no_changes`` when the diff is known and empty (a branch with commits that changes no file: it beats every other
    rule); ``docs_only`` when every changed path matches a documentation glob (an unknown diff, ``None``, is neither,
    and documentation beats the test skips); else ``full`` unless ``skip full test suite and kankan verify`` is on;
    with it, ``none`` when ``skip focused tests`` is on too, and ``focused`` otherwise. A card that skips only the focused
    tests is therefore ``full``: see ``phase_tests``. ``options`` says by item name whether each of ``OPTION_ITEMS`` is on
    (a missing name is off). The path matcher is the one of ``overlap`` (segment globs,
    ``*`` not crossing ``/``, ``**`` crossing), so affected files and documentation globs mean the same thing."""
    if diff_paths is not None and not diff_paths:
        return "no_changes"
    if diff_paths and all(any(overlap.path_matches(glob, path) for glob in doc_globs) for path in diff_paths):
        return "docs_only"
    if not options.get(SKIP_FULL, False):
        return "full"
    return "none" if options.get(SKIP_FOCUSED, False) else "focused"


def verify_required(policy: Policy, test_command: Optional[str]) -> bool:
    """Test runs T§1: kankan verifies full-policy cards when the project has a test command."""
    return policy == "full" and bool((test_command or "").strip())


def phase_tests(phase: str, policy: Policy, verify: bool,
                skip_focused: bool) -> Literal["full", "focused", "none"]:
    """Test runs T§1: the tests the agent in this phase runs itself. ``skip_focused`` says whether the card skips focused
    tests, which the policy ``full`` does not tell."""
    if policy == "no_changes" or policy == "docs_only" or (phase == "integration" and verify):
        return "none"
    if phase == "review" and policy == "full":
        return "none" if skip_focused else "focused"
    return policy


def revision_diff(repo: Path, old: str, new: str) -> Optional[list[str]]:
    """``git diff --name-only -z --ignore-submodules=none <old> <new>``: the changed paths, each verbatim (raw
    NUL-separated bytes decoded with ``surrogateescape``, so a name made of spaces, holding ``\\r``, quoted by
    ``core.quotePath`` or not UTF-8 is kept as stored), a changed gitlink included whatever the configuration, or
    ``None`` when Git fails. An empty diff counts only when the two trees are equal: a tree differing by an empty
    subtree alone, which Git lists no path for, is ``None`` (unknown), never a change of no file."""
    proc = gitutil.run_bytes(repo, ["diff", "--name-only", "-z", "--ignore-submodules=none", old, new], check=False)
    if proc.returncode != 0:
        return None
    paths = [path.decode("utf-8", "surrogateescape") for path in proc.stdout.split(b"\0") if path]
    if not paths:
        trees = gitutil.run(repo, ["rev-parse", f"{old}^{{tree}}", f"{new}^{{tree}}"], check=False)
        found = trees.stdout.split()
        if trees.returncode != 0 or len(found) != 2 or found[0] != found[1]:
            return None
    return paths


def diff_paths(repo: Path, integration_branch: str, branch: Optional[str]) -> Optional[list[str]]:
    """``revision_diff`` from the merge base of ``<integration_branch>`` and ``<branch>`` to ``<branch>``: the files the
    card branch changes, possibly none; ``None`` (unknown, never empty) without a branch, without a commit beyond the
    integration branch, with several merge bases (the diff from one of them can be empty while the merge changes
    files), when the trees differ without a changed path, or when Git fails. The commits are counted here, unchecked,
    rather than by the raising ``worktrees.commits_ahead``."""
    if not branch:
        return None
    base, head = f"refs/heads/{integration_branch}", f"refs/heads/{branch}"
    count = gitutil.run(repo, ["rev-list", "--count", f"{base}..{head}"], check=False)
    if count.returncode != 0 or not count.stdout.strip().isdigit() or int(count.stdout.strip()) < 1:
        return None
    bases = gitutil.run(repo, ["merge-base", "--all", base, head], check=False)
    found = bases.stdout.split()
    if bases.returncode != 0 or len(found) != 1:
        return None
    return revision_diff(repo, found[0], head)


def card_policy(project: Project, card: Card, branch: Optional[str], integration_branch: str,
                settings: tune.Settings) -> Policy:
    """The policy of a card from its live read (the test options of its `Workflow` checklist or the workflow
    defaults) and its branch against its integration branch. ``settings`` is the caller's one read of them, which it
    also uses for what depends on the policy: a setting saved in between cannot make the two disagree."""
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


# ---------------------------------------------------------------------- shared checks

OUTPUT_TAIL = 4000
_HASH = re.compile(r"^[0-9a-f]{40}$")
# workflow T§10.2: the `Kankan-Tested` trailer of a policy other than `full`
TESTED_VALUES: dict[str, str] = {"no_changes": "no-changes", "docs_only": "docs-only", "none": "skipped-all", "focused": "skipped-full-suite"}


def integration_branch(ctx: AgentContext, record: Optional[Record] = None) -> str:
    """The card's integration branch: its record's, else the task's, else the default one."""
    found = (record or ctx.record).integration_branch or ctx.task.get("integration_branch")
    return str(found or ctx.project.cfg.integration_branch)


def _commit(ctx: AgentContext, tested: str) -> str:
    full = gitutil.rev(ctx.worktree, f"{tested}^{{commit}}") if tested else None
    if not full or not _HASH.match(full):
        raise KankanError(Status.USAGE_ERROR, messages.INTEGRATE_NOT_A_COMMIT.format(tested=tested))
    return full


def _for_task(ctx: AgentContext, fn: Any) -> None:
    """Change the instance state for this command's task only (a later task's state is never touched)."""
    task_id = ctx.task["id"]

    def put(state: InstanceState) -> None:
        if state.task and state.task.get("id") == task_id:
            fn(state)
    instancestate.update_state(ctx.project.paths, ctx.instance, put)


def _requirement_changed(ctx: AgentContext, found: Policy, verify: bool) -> None:
    """Test runs T§2: request a task read when the recorded policy or verification requirement differs."""
    state = ctx.state()
    data = {"policy": found, "policy_seen": state.policy_seen, "verify": verify, "verify_seen": state.verify_seen}
    if state.policy_seen != found:
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_POLICY_CHANGED.format(
            seen=state.policy_seen or "none read", found=found), data)
    if state.verify_seen is None:
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_VERIFY_UNREAD, data)
    if state.verify_seen != verify:
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_VERIFY_CHANGED.format(
            requirement="now required" if verify else "no longer required"), data)


def _live_card(ctx: AgentContext) -> Card:
    card = ctx.project.board.card(ctx.card_id, LIVE)
    if card is None or card.closed:
        raise KankanError(Status.INELIGIBLE, messages.AGENT_CARD_LEFT.format(short=ctx.short, list="Integration"))
    return card


# ---------------------------------------------------------------------- sync (workflow T§10.1)

def sync(ctx: AgentContext) -> dict[str, Any]:
    """``kankan sync``: a clean worktree on the card branch merges the tip of the card's integration branch
    (``git merge --no-edit``), without the project lock; conflicts are ``needs_action`` with the files, the merge left
    in progress. The tip merged is recorded (``synced_with``) and stays after a refusal of the phase check, which runs
    last in integration."""
    record = ctx.record
    branch = record.branch or ""
    base = integration_branch(ctx)
    worktree = ctx.worktree
    if worktrees.merge_in_progress(worktree):
        raise KankanError(Status.NEEDS_ACTION, messages.SYNC_MERGE_OPEN, {"conflicts": blocks.conflicts(worktree)})
    current = worktrees.current_branch(worktree)
    if not branch or current != branch:
        raise KankanError(Status.NEEDS_ACTION, messages.AGENT_NOT_ON_BRANCH.format(
            current=f"`{current}`" if current else "a detached HEAD", branch=branch))
    agentcmds.require_clean(worktree)
    tip = gitutil.rev(ctx.project.paths.repo, f"refs/heads/{base}")
    if tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INTEGRATION_BRANCH_MISSING.format(branch=base))
    agentcmds.record_activity(ctx)
    proc = gitutil.run(worktree, ["merge", "--no-edit", "-m", f"Merge branch '{base}' into {branch}", tip],
                       check=False)
    if proc.returncode != 0:
        found = blocks.conflicts(worktree)
        if found:
            raise KankanError(Status.NEEDS_ACTION, messages.SYNC_CONFLICTS.format(files=", ".join(found)),
                              {"conflicts": found})
        raise KankanError(Status.INTERNAL_ERROR, messages.SYNC_FAILED.format(error=proc.stderr.strip()[-500:]))
    _for_task(ctx, lambda state: setattr(state, "synced_with", tip))
    ctx.log("synced", integration_branch=base, tip=tip)
    if ctx.phase == "integration":  # not a merge request in implementation, whose phase has not ended
        from kankan import phasecheck  # phasecheck imports this module
        phasecheck.run(ctx)
    return {"branch": branch, "head": gitutil.rev(worktree, "HEAD"), "integration_branch": base, "synced_with": tip}


# ---------------------------------------------------------------------- verify (workflow T§10.3)

def _preconditions(ctx: AgentContext, tested: str) -> list[str]:
    """Why a verification of ``tested`` cannot be run or recorded (empty: it can)."""
    project = ctx.project
    problems = []
    value = project.refs.read(card_ref(ctx.card_id))
    record = Record.from_blob(value.meta) if value is not None else None
    if not agentcmds._bound(record, ctx.instance, ctx.session, ctx.task):
        problems.append(messages.VERIFY_NOT_HELD)
    try:
        instances.verify_owner(project, ctx.instance, ctx.session)
    except KankanError:
        problems.append(messages.VERIFY_NOT_OWNER)
    if (ctx.state().task or {}).get("id") != ctx.task["id"]:
        problems.append(messages.VERIFY_TASK_CHANGED)
    branch = ctx.record.branch
    if worktrees.current_branch(ctx.worktree) != branch:
        problems.append(messages.VERIFY_NOT_ON_BRANCH.format(branch=branch))
    if gitutil.rev(ctx.worktree, "HEAD") != tested:
        problems.append(messages.VERIFY_NOT_TIP.format(tested=tested))
    if worktrees.merge_in_progress(ctx.worktree):
        problems.append(messages.SYNC_MERGE_OPEN)
    dirty = worktrees.dirty_files(ctx.worktree)
    if dirty:
        problems.append(messages.AGENT_NOT_CLEAN.format(files=", ".join(dirty)))
    base = integration_branch(ctx)
    tip = gitutil.rev(project.paths.repo, f"refs/heads/{base}")
    if tip is None or not gitutil.is_ancestor(project.paths.repo, tip, tested):
        problems.append(messages.VERIFY_NOT_SYNCED.format(branch=base))
    return problems


def _kill_group(pgid: int) -> None:
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(pgid, sig)
        except (ProcessLookupError, PermissionError):
            return
        if sig == signal.SIGTERM:
            clock.sleep(0.5)


def run_command(command: str, worktree: Path, timeout: float, tail: int = OUTPUT_TAIL,
                env: Optional[Mapping[str, str]] = None) -> tuple[bool, bool, int, str]:
    """``bash -c <command>`` in the worktree, its own process group, stdin from ``/dev/null``, output to a temporary
    file (never a pipe: a background child keeping it open must not block), the group killed at the end, also when the
    wait is interrupted; ``env``, when given, replaces the inherited environment: (ok, timed out, exit code, the
    output's last ``tail`` characters)."""
    timed_out = False
    with tempfile.TemporaryFile() as output_file:
        proc = subprocess.Popen(["bash", "-c", command], cwd=str(worktree), stdout=output_file,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True, env=env)
        try:
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
        finally:
            _kill_group(proc.pid)
            proc.wait()
        output_file.seek(0, os.SEEK_END)
        size = output_file.tell()
        output_file.seek(max(0, size - tail * 4))
        output = output_file.read()
    text = (output or b"").decode("utf-8", "replace")[-tail:]
    return proc.returncode == 0 and not timed_out, timed_out, proc.returncode, text


def _verify_in_turn(ctx: AgentContext, tested: str, command: str, wait_seconds: Optional[int]
                    ) -> dict[str, Any] | tuple[Path, bool, bool, int, str, int]:
    """Suite warden T§9: the verification as a full test run of its own ticket. The answer of
    ``kankan suite wait`` while the agent has to wait for it (the signal is sent), otherwise the ticket's folder,
    what ``run_command`` gives, and the time limit the run had."""
    found = suitewarden.verification(ctx, tested, command)
    if found is None or found[1]["state"] in ("not_run", "stopped", "cancelled", "crashed"):
        partners.require_none_active(ctx.project, ctx.instance, str(ctx.task["id"]))
        suitewarden.refuse_suspended(ctx)
        head, tree = suitewarden.worktree_state(ctx.worktree)
        base = integration_branch(ctx)
        tip = gitutil.rev(ctx.project.paths.repo, f"refs/heads/{base}") or ""
        found = suitewarden.create(ctx, "verification", command, head, tree, integration=(base, tip))
    directory, record = found
    if suitewarden.is_open(record):
        answer = suitewarden.wait(ctx, str(record["id"]), wait_seconds)
        if answer["waiting"]:
            return answer
        record = suitewarden.read_ticket(directory) or record  # it ended in the meantime
    if record["state"] not in ("passed", "failed", "timeout"):
        raise KankanError(Status.NEEDS_ACTION, suitewarden.result_text(directory, record), {"ticket": record["id"]})
    tail = suitewarden.output_tail(directory, OUTPUT_TAIL)
    if record["state"] == "passed" and record.get("changed_files"):
        suitewarden.mark_used(directory)  # it tested another state: the next verification runs the tests again
        problem = messages.SUITE_CHANGED_DURING.format(files=suitewarden.files_text(record["changed_files"]))
        raise KankanError(Status.NEEDS_ACTION, messages.VERIFY_CHANGED.format(problems=problem),
                          {"problems": [problem], "output_tail": tail})
    code = record.get("exit_code")
    return directory, record["state"] == "passed", record["state"] == "timeout", int(code) if code is not None else -1, \
        tail, int(record["limit"])


def verify(ctx: AgentContext, tested: str, wait_seconds: Optional[int] = None) -> dict[str, Any]:
    """``kankan verify --tested <hash>`` checks ownership, the clean and synchronized branch tip, and the task's
    policy and verification requirement. When verification is required, the test command runs without any lock; with
    the suite warden on it takes a ticket, and the answer is ``waiting`` until the run is over (suite warden T§9).
    The worktree checks are repeated (a changed worktree discards the result) and the outcome is recorded
    (``verifications[<hash>]``). A failure is a test failure: the card goes back as with ``tests-failed``.
    A command that could not run (``CANNOT_RUN_CODES``) is not: nothing is recorded and the card stays."""
    project = ctx.project
    suitewarden.check_timeout(wait_seconds)
    tested = _commit(ctx, tested)
    card, settings = _live_card(ctx), project.settings
    found = card_policy(project, card, ctx.record.branch, integration_branch(ctx), settings)
    command = str(settings.get("test_command") or "").strip()
    required = verify_required(found, command)
    _requirement_changed(ctx, found, required)
    problems = _preconditions(ctx, tested)
    if problems:
        raise KankanError(Status.NEEDS_ACTION, messages.VERIFY_CANNOT.format(problems="; ".join(problems)),
                          {"problems": problems})
    agentcmds.record_activity(ctx)
    if not required:
        return {"tested": tested, "ok": True, "skipped": True, "policy": found}
    timeout = float(project.settings.get("test_timeout"))
    ticket_dir: Optional[Path] = None
    if suitewarden.enabled(project) or suitewarden.verification(ctx, tested, command) is not None:
        outcome_of_run = _verify_in_turn(ctx, tested, command, wait_seconds)
        if isinstance(outcome_of_run, dict):
            return {"tested": tested, "policy": found, **outcome_of_run}
        ticket_dir, ok, timed_out, code, tail, limit = outcome_of_run
        timeout = float(limit)
    else:
        ok, timed_out, code, tail = run_command(command, ctx.worktree, timeout)
    problems = _preconditions(ctx, tested)
    if problems:
        raise KankanError(Status.NEEDS_ACTION, messages.VERIFY_CHANGED.format(problems="; ".join(problems)),
                          {"problems": problems, "output_tail": tail})
    if ticket_dir is not None:  # only now: a refusal above keeps the run's result for the next `kankan verify`
        suitewarden.mark_used(ticket_dir)
    if not timed_out and code in CANNOT_RUN_CODES:
        ctx.log("verify", tested=tested, ok=False, timed_out=False, cannot_run=True, exit_code=code)
        raise KankanError(Status.NEEDS_ACTION, messages.VERIFY_CANNOT_RUN.format(code=code),
                          {"tested": tested, "cannot_run": True, "exit_code": code, "output_tail": tail})
    outcome = {"ok": ok, "at": clock.iso(clock.now()), "output_tail": tail}
    _for_task(ctx, lambda state: state.verifications.__setitem__(tested, outcome))
    ctx.log("verify", tested=tested, ok=ok, timed_out=timed_out)
    if ok:
        return {"tested": tested, "ok": True, "skipped": False}
    reason = messages.VERIFY_TIMED_OUT.format(seconds=int(timeout)) if timed_out \
        else messages.VERIFY_EXIT.format(code=code)
    returned = _return_card(ctx, messages.VERIFY_SUMMARY.format(reason=reason, tail=tail.strip()), None)
    raise KankanError(Status.NEEDS_ACTION, messages.VERIFY_FAILED.format(reason=reason, stage=returned["stage"]),
                      {"tested": tested, "test_failed": True, "output_tail": tail, **returned})


# ---------------------------------------------------------------------- test failures (workflow T§10.6)

TEST_FAILURE_LIMIT = 3


def tests_failed(ctx: AgentContext, path: str, key: str) -> dict[str, Any]:
    """``kankan tests-failed --file <summary>``: the failure the integrator saw, returned like a failed ``verify``."""
    try:
        summary = Path(path).expanduser().read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as err:
        reason = err.strerror if isinstance(err, OSError) and err.strerror else type(err).__name__
        raise KankanError(Status.NEEDS_ACTION, messages.TESTS_FAILED_UNREADABLE.format(path=path, reason=reason)) \
            from err
    if not summary.strip():
        raise KankanError(Status.NEEDS_ACTION, messages.TESTS_FAILED_EMPTY.format(path=path))
    return _return_card(ctx, summary.strip(), key)


def _return_card(ctx: AgentContext, summary: str, key: Optional[str]) -> dict[str, Any]:
    """Under the project lock, ``test_failures+1``, the comment `kankan: tests failed (<n>/3)` with the summary, and
    the card to the top of `Implementation`, or at the third failure to the bottom of `Blocked` (``claim_order``
    cleared); the instance released either way (signal ``done``)."""
    project = ctx.project
    with project_lock(project.paths):
        fresh, value, record = agentcmds.locked_card(ctx)
        n = record.test_failures + 1
        stage = "blocked" if n >= TEST_FAILURE_LIMIT else "impl"
        changes: dict[str, Any] = {"claim_order": None, "claim_assignment": None} if stage == "blocked" else {}
        new = record.evolve(stage=stage, test_failures=n, test_failure_seq=max(record.test_failure_seq, record.test_failures) + 1,
                            cause="tests_failed", **changes, **agentcmds.HOLDER_FIELDS)
        text = messages.TESTS_FAILED.format(n=n, limit=TEST_FAILURE_LIMIT, summary=summary)
        # only the failure that blocks the card needs the user (card-members F§3)
        text = notify.with_mention(project, ctx.card_id, text, notify.COMMENT_ROOM) if stage == "blocked" \
            else agentcmds.fit(text)
        if key is not None:
            agentcmds._remember(ctx, key, value)
        cards.transition(project, ctx.lease.actor(), fresh, value, new, text, "testsfailed")
    ctx.log("tests_failed", n=n, stage=stage)
    agentcmds.signal(ctx, "done")
    return {"card": ctx.card_id, "stage": stage, "test_failures": n}


# ---------------------------------------------------------------------- integrate (workflow T§10.4, §10.5)

def merges_on(repo: Path, branch: str, limit: int = 200) -> list[dict[str, str]]:
    """The first-parent merges of ``branch`` with their kankan trailers and parents (``first``, ``second``), newest
    first."""
    fmt = ("%H%x1f%(trailers:key=Kankan-Card,valueonly,separator=%x2c)%x1f"
           "%(trailers:key=Kankan-Tested,valueonly,separator=%x2c)%x1f%P%x1e")
    proc = gitutil.run(repo, ["log", "--first-parent", f"-n{limit}", f"refs/heads/{branch}", f"--format={fmt}"],
                       check=False)
    result: list[dict[str, str]] = []
    for entry in proc.stdout.split("\x1e"):
        entry = entry.strip("\n")
        if not entry:
            continue
        sha, card, tested, parents = (entry.split("\x1f") + ["", "", ""])[:4]
        split = parents.split()
        first = split[0] if split else ""
        second = split[1] if len(split) > 1 else ""
        result.append({"merge": sha.strip(), "card": card.strip(), "tested": tested.strip(), "first": first,
                       "second": second})
    return result


def card_merged(repo: Path, branch: str, short: str) -> Optional[str]:
    """The merge of the card ``short`` on the first-parent line of ``branch``, if any."""
    return next((merge["merge"] for merge in merges_on(repo, branch, 10000) if merge["card"] == short), None)


def merge_message(card: Card, record: Record, tested: str, project: Optional[Project] = None) -> str:
    """Workflow T§10.4 step 6, with `Kankan-Merge-Request` for a merge-request card (§15.5)."""
    title = (fastpoll_titles.effective_title(project, card) if project is not None
             else prefix.plain_title(card.name)) or record.short
    trailers = f"Kankan-Card: {record.short}\nKankan-Tested: {tested}\n"
    if record.kind == "merge_request" and record.merge_request and record.merge_request.get("source"):
        trailers += f"Kankan-Merge-Request: {record.merge_request['source']}\n"
    return f"{title}\n\n{card.url}\n\n{trailers}"


def _integrated(project: Project, ctx: AgentContext, record: Record, card: Card, merge: str, tested: str) -> Record:
    """The record of an integrated card (workflow T§10.4 step 6): ``stage=done``, its move to the top of `Done` and
    the integration comment pending, the holder kept until ``done``."""
    branch = integration_branch(ctx, record)
    text = messages.INTEGRATED.format(branch=branch, merge=merge)
    return record.evolve(merge=merge, tested=tested, stage="done", from_list=card.list_id,
                         target_list=project.cfg.lists["done"], pending_comment={"op_id": f"integrated-{merge}",
                                                                                 "text": text})


def _phase_check(ctx: AgentContext, tested: str) -> None:
    """The phase check before the merge (branch-check T§4), only when ``tested`` is a tip that can be merged: otherwise
    the code under the lock returns the merge already made, repairs a crash or refuses with its own message."""
    repo = ctx.project.paths.repo
    tip = gitutil.rev(repo, f"refs/heads/{integration_branch(ctx)}")
    if ctx.record.stage == "done" or tip is None or gitutil.rev(repo, f"refs/heads/{ctx.record.branch}") != tested \
            or worktrees.merge_in_progress(ctx.worktree) or not gitutil.is_ancestor(repo, tip, tested):
        return
    from kankan import phasecheck  # phasecheck imports this module
    phasecheck.run(ctx)


def integrate(ctx: AgentContext, tested: str) -> dict[str, Any]:
    """``kankan integrate --tested <hash>`` (workflow T§10.4), under the project lock: a repeat returns the recorded
    merge; ownership, `Integration`, no `HOLD`, unchanged `integration:` labels; the repair of a crash after the
    branch moved; the checks; then the merge commit and one transaction moving the integration branch and recording
    the integration. The phase check runs before the lock, publishing (``push_main``) after it."""
    tested = _commit(ctx, tested)
    _phase_check(ctx, tested)
    board_labels: Mapping[str, Label] = {}
    if ctx.record.stage != "done":
        snapshot = ctx.project.board.snapshot(LIVE)
        check_registry(ctx.project.cfg, snapshot.desc)
        board_labels = snapshot.labels
    with project_lock(ctx.project.paths):
        result = _integrate_locked(ctx, tested, board_labels)
    publish(ctx.project, ctx.card_id, result["integration_branch"], result["merge"])
    return result


def _integrate_locked(ctx: AgentContext, tested: str, board_labels: Mapping[str, Label]) -> dict[str, Any]:
    project = ctx.project
    repo = project.paths.repo
    value, record = agentcmds._still_bound(ctx)
    if record.merge and record.stage == "done":  # a merge kept on a record that left `Done` is not this task's
        cards._check_lease(project, ctx.lease.actor())
        return {"merge": record.merge, "tested": record.tested, "integration_branch": integration_branch(ctx, record)}
    fresh, value, record = agentcmds.locked_card(ctx)
    base = integration_branch(ctx, record)
    if any(label not in board_labels for label in fresh.label_ids):
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_LABEL_NAMES_UNAVAILABLE)
    if record.label_snapshot is not None:
        now = ibranches.integration_labels(board_labels[label].name for label in fresh.label_ids)
        if now != sorted(record.label_snapshot):
            raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_LABELS_CHANGED.format(
                before=", ".join(record.label_snapshot) or "none", after=", ".join(now) or "none"))
    settings = project.settings
    found = card_policy(project, fresh, record.branch, base, settings)
    value_tested = TESTED_VALUES.get(found, tested)
    options = {item: checklists.option(fresh, item, settings) for item in OPTION_ITEMS}
    doc_globs = list(settings.get("doc_globs"))
    for earlier in merges_on(repo, base):
        # this very commit merged (its second parent): a test value alone is constant for a card whose policy
        # is not `full`, and would adopt the merge of an earlier integration of the card. After that merge the card
        # branch is in the integration branch, so the merge's own diff (first parent, an ancestor of `tested` when
        # kankan merged it, to `tested`) gives its policy.
        if earlier["card"] != record.short or earlier["second"] != tested or not earlier["first"]:
            continue
        merged = policy(revision_diff(repo, earlier["first"], tested), doc_globs, options)
        if earlier["tested"] == TESTED_VALUES.get(merged, tested):
            return _record_integrated(ctx, value, _integrated(project, ctx, record, fresh, earlier["merge"],
                                                              earlier["tested"]), repaired=True)
    required = verify_required(found, settings.get("test_command"))
    _requirement_changed(ctx, found, required)
    problems = []
    if gitutil.rev(repo, f"refs/heads/{record.branch}") != tested:
        problems.append(messages.VERIFY_NOT_TIP.format(tested=tested))
    if worktrees.merge_in_progress(ctx.worktree):
        problems.append(messages.SYNC_MERGE_OPEN)
    dirty = worktrees.dirty_files(ctx.worktree)
    if dirty:
        problems.append(messages.AGENT_NOT_CLEAN.format(files=", ".join(dirty)))
    if required:
        verified = ctx.state().verifications.get(tested)
        if not verified or not verified.get("ok"):
            problems.append(messages.INTEGRATE_NOT_VERIFIED.format(tested=tested))
    if problems:
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_CANNOT.format(problems="; ".join(problems)),
                          {"problems": problems})
    tip = gitutil.rev(repo, f"refs/heads/{base}")
    if tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INTEGRATION_BRANCH_MISSING.format(branch=base))
    if not gitutil.is_ancestor(repo, tip, tested):
        _main_moved(ctx, base)
    tree = gitutil.out(repo, ["rev-parse", f"{tested}^{{tree}}"])
    if found == "no_changes" and tree != gitutil.out(repo, ["rev-parse", f"{tip}^{{tree}}"]):
        raise KankanError(Status.NEEDS_ACTION, messages.INTEGRATE_NO_CHANGES_STALE)
    merge = gitutil.out(repo, ["commit-tree", tree, "-p", tip, "-p", tested, "-F", "-"],
                        input=merge_message(fresh, record, value_tested, project))
    new = _integrated(project, ctx, record, fresh, merge, value_tested)
    oid = project.refs.write_blob(new.to_dict())
    faults.point("v2_before_integrate_tx")
    if not project.refs.transaction([*cards._verify(ctx.lease.actor()), Update(card_ref(ctx.card_id), oid,
                                                                               value.oid),
                                     Integration(base, merge, tip)]):
        cards._check_lease(project, ctx.lease.actor())
        current = project.refs.read(card_ref(ctx.card_id))
        if current is None or current.oid != value.oid:
            raise KankanError(Status.INELIGIBLE, messages.TRANSITION_RECORD_CHANGED.format(short=record.short))
        _main_moved(ctx, base)
    faults.point("v2_after_integrate_tx")
    _for_task(ctx, lambda state: setattr(state, "main_moved_count", 0))
    project.log("integrated", card=ctx.card_id, instance=ctx.instance, merge=merge, tested=value_tested,
                branch=base, old=tip)
    return {"merge": merge, "tested": value_tested, "integration_branch": base}


def _record_integrated(ctx: AgentContext, value: RefValue, new: Record, repaired: bool) -> dict[str, Any]:
    """Step 3, the repair of a crash after the branch moved (a merge of this card with this test value already on the
    integration branch): the record written as integrated, verifying the lease."""
    project = ctx.project
    oid = project.refs.write_blob(new.to_dict())
    if not project.refs.transaction([*cards._verify(ctx.lease.actor()), Update(card_ref(ctx.card_id), oid,
                                                                               value.oid)]):
        cards._check_lease(project, ctx.lease.actor())
        raise KankanError(Status.INELIGIBLE, messages.TRANSITION_RECORD_CHANGED.format(short=new.short))
    _for_task(ctx, lambda state: setattr(state, "main_moved_count", 0))
    project.log("integrate_repaired", card=ctx.card_id, merge=new.merge)
    return {"merge": new.merge, "tested": new.tested, "integration_branch": integration_branch(ctx, new),
            "repaired": repaired}


def _main_moved(ctx: AgentContext, branch: str) -> NoReturn:
    """Workflow T§10.5: the integration branch moved since the sync; beyond ``main_moved_retries`` the card gets
    `Error` (cause ``main_moved``, one comment per task)."""
    project = ctx.project

    def bump(state: InstanceState) -> int:
        state.main_moved_count += 1
        return state.main_moved_count
    count = instancestate.update_state(project.paths, ctx.instance, bump)
    if count > int(project.settings.get("main_moved_retries")):
        try:
            labels.set_label(project, ctx.card_id, project.cfg.labels["error"], "main_moved",
                             instancestate.Store(project.paths, ctx.instance),
                             comment=messages.MAIN_MOVED_LIMIT.format(count=count, branch=branch),
                             op_id=f"mainmoved-{ctx.task['id']}",
                             attribution=cards.error_attribution(
                                 project, messages.MAIN_MOVED_LIMIT.format(count=count, branch=branch),
                                 instance=ctx.instance, task=ctx.task, worktree=ctx.worktree))
        except KankanError as err:
            project.log("label_failed", card=ctx.card_id, error=err.message)
    raise KankanError(Status.MAIN_MOVED, messages.MAIN_MOVED.format(branch=branch), {"attempt": count})


def _remote_contains(repo: Path, ref: str, merge: str) -> bool:
    remote = gitutil.run(repo, ["ls-remote", "--exit-code", "origin", ref], check=False, timeout=30)
    if remote.returncode != 0:
        return False
    tip, separator, _ = remote.stdout.partition("\t")
    if not separator:
        return False
    if gitutil.rev(repo, f"{tip}^{{commit}}") is None:
        gitutil.run(repo, ["fetch", "--no-tags", "--no-write-fetch-head", "origin", ref], check=False, timeout=30)
    return gitutil.is_ancestor(repo, merge, tip)


def publish(project: Project, card_id: str, branch: str, merge: str) -> None:
    """Publish a completed merge outside the project lock, including after a retry or before converging a record."""
    if not project.settings.get("push_main"):
        return
    repo, ref = project.paths.repo, f"refs/heads/{branch}"
    try:
        proc = gitutil.run(repo, ["push", "origin", f"{merge}:{ref}"], check=False, timeout=120,
                           env={**os.environ, "KANKAN_PUSH": "1"})
        if proc.returncode == 0 or _remote_contains(repo, ref, merge):
            project.log("pushed", branch=branch, merge=merge)
            return
        error = proc.stderr.strip()
    except subprocess.TimeoutExpired as err:
        error = str(err)
    project.log("push_failed", card=card_id, branch=branch, merge=merge, error=error[-500:])
    try:
        plain = messages.PUSH_FAILED.format(branch=branch, error=error[-300:])
        # a function: a comment already posted does not pay for its mention
        project.trello.comment_once(
            card_id, lambda: notify.with_mention(project, card_id, plain), f"pushfail-{merge}")
    except KankanError as err:
        project.log("comment_failed", card=card_id, error=err.message)


# ---------------------------------------------------------------------- done in integration (workflow T§10.4)

def done(ctx: AgentContext) -> dict[str, Any]:
    """``kankan done`` in integration: the record's ``merge`` required; the worktree detached from the card branch,
    then the pending move to the top of `Done` completed with its comment (op-id from the merge) and the record
    deleted once the move is confirmed; ``delete_card_branches`` honoured. A card the user moved since the
    integration stays where it is: the holder lets go and convergence follows the move."""
    project = ctx.project
    deleted = False
    with project_lock(project.paths):
        _, record = agentcmds._still_bound(ctx)
        if not record.merge:
            raise KankanError(Status.NEEDS_ACTION, messages.DONE_NOT_INTEGRATED)
        cards._check_lease(project, ctx.lease.actor())
    publish(project, ctx.card_id, integration_branch(ctx, record), record.merge)
    with project_lock(project.paths):
        cards._check_lease(project, ctx.lease.actor())
        value, record = agentcmds._still_bound(ctx)
        if not record.merge:
            raise KankanError(Status.NEEDS_ACTION, messages.DONE_NOT_INTEGRATED)
        fresh = project.board.card(ctx.card_id, LIVE)
        leave_worktree(project, ctx.worktree, record.branch)
        if fresh is not None and not fresh.closed and fresh.list_id in (record.from_list, record.target_list):
            result, _, failed = cards._complete(project, ctx.lease.actor(), card_ref(ctx.card_id), value, fresh,
                                                clear_labels=False,
                                                state=instancestate.Store(project.paths, ctx.instance),
                                                board_labels=None)
            if failed is not None:
                raise failed
            deleted = result is None
        else:
            agentcmds.write_record(ctx, value, record.evolve(**agentcmds.HOLDER_FIELDS))
            project.log("human_moved", card=ctx.card_id, phase="integrated")
    if deleted:
        delete_card_branch(project, record.branch, integration_branch(ctx, record))
    agentcmds.signal(ctx, "done")
    return {"card": ctx.card_id, "stage": "done" if deleted else "integrated", "merge": record.merge}


def done_after_convergence(project: Optional[Project], refused: KankanError) -> dict[str, Any]:
    """Workflow T§10.4: integration ``done`` recognizing a card that convergence already moved to `Done` and whose
    record it deleted (the only exception to skills T§5.1's record check): the session still owns the instance, the
    task is an integration task, the card has no record, is in `Done` and its merge is on the task's integration
    branch. Anything else raises ``refused``, the binding's own answer."""
    instance, session, project_dir = instances.AgentEnv.from_environ()
    if project is None:
        from kankan.project import Project as ProjectClass
        project = ProjectClass.open(project_dir or os.getcwd())
    instances.verify_owner(project, instance, session)
    task = instancestate.load_state(project.paths, instance).task or {}
    branch = task.get("integration_branch")
    if task.get("phase") != "integration" or not branch or not task.get("card") \
            or project.refs.read(card_ref(str(task["card"]))) is not None:
        raise refused
    card = project.board.card(str(task["card"]), LIVE)
    if card is None or card.list_id != project.cfg.lists["done"] \
            or card_merged(project.paths.repo, str(branch), str(task.get("short") or card.short)) is None:
        raise refused
    worktree = project.paths.worktree_root / instance
    leave_worktree(project, worktree, task.get("branch"))
    delete_card_branch(project, task.get("branch"), str(branch))
    instancestate.write_signal(project.paths, instance, str(task["id"]), "done")
    project.log("integration_done_converged", instance=instance, card=card.id)
    return {"card": card.id, "stage": "done"}


def leave_worktree(project: Project, worktree: Path, branch: Optional[str]) -> None:
    """Detach the instance's worktree only from this task's card branch and only when it is clean (never a newer
    task's)."""
    if branch and worktrees.registered_linked(project.paths.repo, worktree) and worktrees.current_branch(worktree) == branch \
            and not worktrees.dirty_files(worktree):
        worktrees.detach(worktree)


def delete_card_branch(project: Project, branch: Optional[str], base: Optional[str]) -> None:
    """Workflow T§17: with ``delete_card_branches``, the integrated card branch deleted when no worktree has it checked
    out, refusing (as ``git branch -d`` does) a branch whose tip is not in its integration branch ``base``; the
    deletion is conditional on that tip."""
    if not branch or not base or not project.settings.get("delete_card_branches"):
        return
    repo = project.paths.repo
    tip = gitutil.rev(repo, f"refs/heads/{branch}")
    if tip is None:
        return
    if worktrees.branch_checked_out(repo, branch) or not gitutil.is_ancestor(repo, tip, f"refs/heads/{base}"):
        project.log("card_branch_kept", branch=branch)
        return
    proc = gitutil.run(repo, ["update-ref", "-d", f"refs/heads/{branch}", tip], check=False)
    project.log("card_branch_deleted" if proc.returncode == 0 else "card_branch_kept", branch=branch)


# ---------------------------------------------------------------------- merge requests (workflow T§14)

INTEGRATION_LABEL_COLOR = "purple"  # workflow F§4.2: every `integration:` label kankan creates has this colour


def _usage(text: str, **fields: Any) -> NoReturn:
    raise KankanError(Status.USAGE_ERROR, text.format(**fields))


def _validate(project: Project, source: str, into: Optional[str]) -> str:
    """Step 1: the source and the target named; returns the target."""
    cfg, repo = project.cfg, project.paths.repo
    default = cfg.integration_branch
    target = into or default
    if source.startswith("-") or gitutil.run(repo, ["check-ref-format", "--branch", source], check=False).returncode:
        _usage(messages.MR_SOURCE_INVALID, source=source)
    if worktrees.CARD_BRANCH.match(source):
        _usage(messages.MR_SOURCE_CARD, source=source)
    if into is None and source == default:
        _usage(messages.MR_SOURCE_DEFAULT, source=source)
    if source == target:
        _usage(messages.MR_SAME, source=source)
    if into is None:
        return target
    owned = ibranches.owned(project.refs)
    if source in owned:
        _usage(messages.MR_CHAIN, source=source, target=target, default=default)
    if gitutil.run(repo, ["check-ref-format", "--branch", target], check=False).returncode \
            or worktrees.reserved_branch(target, default=default, user=cfg.user_branch):
        _usage(messages.MR_TARGET_INVALID, target=target)
    if gitutil.rev(repo, f"refs/heads/{target}") is not None and target not in owned:
        _usage(messages.MR_TARGET_NOT_OWNED, target=target)
    return target


def _source_commit(project: Project, source: str, remote: bool) -> str:
    """Step 2: the local branch, or the one on `origin` (fetched into its remote-tracking ref only) with ``remote`` or
    when there is no local branch."""
    repo = project.paths.repo
    sha = None if remote else gitutil.rev(repo, f"refs/heads/{source}")
    if sha is None:
        if "origin" in gitutil.out(repo, ["remote"], check=False).split():
            proc = gitutil.run(repo, ["fetch", "-q", "origin", f"+refs/heads/{source}:refs/remotes/origin/{source}"],
                               check=False, timeout=120)
            if proc.returncode != 0:
                raise KankanError(Status.NETWORK_ERROR, messages.MR_FETCH_FAILED.format(
                    source=source, error=proc.stderr.strip()[-300:]))
        sha = gitutil.rev(repo, f"refs/remotes/origin/{source}")
    if sha is None:
        _usage(messages.MR_SOURCE_MISSING, source=source)
    return gitutil.out(repo, ["rev-parse", f"{sha}^{{commit}}"])


def _find_request(project: Project, source: str, commit: str, target: str, op_id: Optional[str]) -> Optional[Card]:
    """The card of an earlier run of this request still in the workflow (open, in a phase list, `Normalization` or
    `Blocked`; a card in `Done` or out of the workflow is a finished request, and the request falls through to the
    nothing-to-merge check): with ``op_id``, the card whose description or record carries it (a control card's tick is
    retried after its source moved, workflow T§15.6); otherwise, or then, the card with the machine line of this
    source, commit and target."""
    snapshot = project.board.snapshot(LIVE)
    cfg = project.cfg

    from kankan import normalization_reset

    def pending(card: Card) -> bool:
        return (not card.closed and cards.list_stage(cfg, card.list_id) not in (None, "done")
                and not normalization_reset.ignores_request(project.refs, card.id, card.desc))
    open_cards = [card for card in snapshot.cards.values() if pending(card)]
    if op_id:
        marker = workflow.request_op_line(op_id)
        found = next((card for card in open_cards if marker in card.desc.splitlines()), None)
        if found is not None:
            return found
        for card_id, value in cards.parse_records(project).items():
            if isinstance(value, KankanError) or (value.meta.get("merge_request") or {}).get("op_id") != op_id:
                continue
            card = project.board.card(card_id, LIVE)
            if card is not None and pending(card):
                return card
    prefix_line = f"kankan-merge-request: {source} {commit} {target} "
    return next((card for card in open_cards if any(line.startswith(prefix_line) for line in card.desc.splitlines())),
                None)


def _integration_label(project: Project, target: str) -> tuple[str, str]:
    """The board's `integration:<target>` label (id, name as written), created in the integration colour when
    missing."""
    board_labels = project.board.snapshot(LIVE).labels
    for label in board_labels.values():
        if ibranches.is_integration_label(label.name) and ibranches.label_branch_name(label.name) == target:
            return label.id, label.name
    name = f"{ibranches.LABEL_PREFIX}{target}"
    created = project.trello.create_label(project.cfg.board_id, name, INTEGRATION_LABEL_COLOR)
    project.log("label_created", label=name)
    return created.id, created.name


def _prepare_target(project: Project, actor: cards.Actor, target: str) -> None:
    """Step 3: a missing target created (or recreated) from the default integration tip, one needing it reopened."""
    store, default = project.refs, project.cfg.integration_branch
    default_tip = gitutil.rev(project.paths.repo, f"refs/heads/{default}")
    if default_tip is None:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INTEGRATION_BRANCH_MISSING.format(branch=default))
    verify = cards._verify(actor)
    if gitutil.rev(project.paths.repo, f"refs/heads/{target}") is None:
        made = ibranches.recreate(store, target, default_tip, verify) if target in ibranches.owned(store) \
            else ibranches.create(store, target, default_tip, verify)
        if not made:
            cards._check_lease(project, actor)
            raise KankanError(Status.MAIN_MOVED, messages.INTEGRATION_REOPEN_FAILED.format(branch=target))
        project.log("integration_branch_created", branch=target, tip=default_tip)
    elif ibranches.reopen(store, target, default, verify) is not None:
        project.log("integration_branch_reopened", branch=target)


def _ensure_record(project: Project, actor: cards.Actor, card: Card, stage: str, request: dict[str, Any],
                   names: list[str]) -> None:
    """The record of a merge-request card, created right after the card, or completed when an earlier run (or the
    dispatcher, which records a card with the description marker) left it without ``merge_request``,
    ``integration_branch`` or, before its card branch exists, ``label_snapshot``; every write verifies the actor's
    lease."""
    ref = card_ref(card.id)
    verify = cards._verify(actor)
    snapshot_names = ibranches.integration_labels(names)
    current = project.refs.read(ref)
    if current is None:
        record = Record(card=card.id, short=card.short, stage=stage, kind="merge_request", merge_request=request,
                        integration_branch=request["target"], label_snapshot=snapshot_names)
        if project.refs.transaction([*verify, Create(ref, project.refs.write_blob(record.to_dict()))]):
            return
        cards._check_lease(project, actor)
        current = project.refs.read(ref)
        if current is None:
            raise KankanError(Status.INTERNAL_ERROR, messages.TRANSITION_RECORD_CHANGED.format(short=card.short))
    record = Record.from_blob(current.meta)
    changes: dict[str, Any] = {}
    if record.merge_request is None:
        changes["merge_request"] = request
    if record.integration_branch is None:
        changes["integration_branch"] = request["target"]
    if record.label_snapshot is None and record.branch is None:
        changes["label_snapshot"] = snapshot_names
    if not changes:
        return
    if not project.refs.transaction([*verify, Update(ref, project.refs.write_blob(record.evolve(**changes).to_dict()),
                                                     current.oid)]):
        cards._check_lease(project, actor)
        raise KankanError(Status.INELIGIBLE, messages.TRANSITION_RECORD_CHANGED.format(short=card.short))
    project.log("merge_request_record_completed", card=card.id, fields=sorted(changes))


def merge_request(project: Project, actor: cards.Actor, source: Optional[str] = None, into: Optional[str] = None,
                  remote: bool = False, bottom: bool = False, op_id: Optional[str] = None) -> Card:
    """``kankan merge-request [<source>] [--into <target>] [--remote] [--bottom]`` (workflow T§14), also run by the
    control cards' ticks (``op_id`` ``ctl-<action id>``, T§15.6): the card asking an implementer to merge the source
    commit into the target, then its record, then its `integration:` label. A repeat finds the card of an earlier run
    (by its op-id, or by its description line) and completes what that run left, keeping the request the card
    names."""
    cfg = project.cfg
    default = cfg.integration_branch
    source = source or (default if into else cfg.user_branch)
    target = _validate(project, source, into)
    commit = _source_commit(project, source, remote)
    op_id = op_id or "mr-" + hashlib.sha1(f"{source}\0{commit}\0{target}".encode()).hexdigest()
    with project_lock(project.paths):
        cards._check_lease(project, actor)
        repo = project.paths.repo
        card = _find_request(project, source, commit, target, op_id)
        normalization = cfg.lists.get("normalization")
        if card is None:
            default_tip = gitutil.rev(repo, f"refs/heads/{default}")
            target_tip = gitutil.rev(repo, f"refs/heads/{target}")
            reopening = into is not None and target_tip is not None and default_tip is not None \
                and target_tip != default_tip and gitutil.is_ancestor(repo, target_tip, default_tip)
            base = default if into is not None and (target_tip is None or reopening) else target
            if gitutil.is_ancestor(repo, commit, f"refs/heads/{base}"):
                raise KankanError(Status.NEEDS_ACTION, messages.MR_NOTHING.format(target=base, source=source),
                                  {"source": source, "commit": commit, "target": target})
            if into is not None:
                _prepare_target(project, actor, target)
            normalized = bool(cfg.normalization and normalization) and \
                not getattr(project.board.snapshot(LIVE).lists.get(normalization or ""), "closed", True)
            request: dict[str, Any] = {"source": source, "commit": commit, "target": target, "bottom": bottom,
                                       "op_id": op_id}
            desc = messages.MR_DESC.format(source=source, commit=commit, short_commit=commit[:12], target=target,
                                           line=workflow.request_line(source, commit, target, bottom),
                                           op=workflow.request_op_line(op_id))
            title = messages.MR_TITLE.format(source=source, target=target)
            stage = "normalization" if normalized else "impl"
            card = project.trello.create_card(cfg.lists[stage], title, desc=desc,
                                              pos="bottom" if normalized or bottom else "top")
            project.log("merge_request", card=card.id, source=source, commit=commit, target=target, op_id=op_id)
        else:
            # the request the card names (its source may have moved since, a control card's in particular)
            request = {**(workflow.parse_request(card.desc) or {"source": source, "commit": commit, "target": target,
                                                                 "bottom": bottom}), "op_id": op_id}
            stage = "normalization" if normalization and card.list_id == normalization else "impl"
        faults.point("v2_merge_request_card")
        label: Optional[tuple[str, str]] = None
        if str(request["target"]) != default:
            label = _integration_label(project, str(request["target"]))
        _ensure_record(project, actor, card, stage, request, [label[1]] if label else [])
        if label is not None:
            project.trello.add_label(card.id, label[0])
    return card
