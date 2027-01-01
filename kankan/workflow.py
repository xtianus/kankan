"""Eligibility of the cards of the phase lists (workflow technical §5.4), and the facts the dispatcher gathers once per
cycle to decide it: the ``Context``. The dispatcher alone chooses (agents T§6).

``eligibility`` is a pure decision over the ``Context``: the rules in the order of §5.4, each with the reason name of
``kankan status``. The type rules (§5.4 rule 11) are the dispatcher's (``dispatcher.choose_type``), which evaluates
them with capacity."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Literal, Mapping, Optional, Sequence, Union

from kankan import gitutil
from kankan.errors import KankanError
from kankan.refstore import RefValue
from kankan.trello import Card, CheckItem, Comment, Label, Snapshot
from kankan import analysis, cardsections, checklists, deps, ibranches, overlap, worktrees
from kankan.cards import PHASE_STAGES, Record, list_stage, reassigning
from kankan.model_catalog import AgentType
from kankan.usage import UsageView

if TYPE_CHECKING:
    from kankan.project import Project
    from kankan.reserve import Reserve

ELIGIBLE: Literal["eligible"] = "eligible"
# Rule 1 is no waiting reason of `kankan status`: a held card is not queued, a card outside the phase lists is not
# considered, and a control card is never dispatched (workflow T§15.6).
NOT_QUEUED = "not_queued"
HELD = "held"
CONTROL_CARD = "control_card"
HOLD = "hold"
REASSIGNING = "reassigning"  # limit-reassign T§5: the handover of a stalled holder's card is not finished
AWAITING_QUESTION = "awaiting question input"  # limit-reassign T§5: a reassigned question with every input answered
NO_DESCRIPTION = "no_description"
INVALID_HEADINGS = "invalid_headings"
INTEGRATION_LABEL = "integration_label"
DEPENDENCY = "dependency"
MERGE_NOT_COMPLETED = "merge not completed"
# Rule 8, the card branch (workflow T§5.4): its activation could not check it out
BRANCHES = "branches"  # more than one `??kankan-<short>` branch
BRANCH_MISSING = "branch_missing"  # the record's branch no longer exists
BRANCH_ELSEWHERE = "branch_elsewhere"  # checked out in another worktree with uncommitted changes or a merge
_KANKAN_BRANCH = re.compile(r"^..kankan-(.+)$")


class BranchView:
    """The local branches and worktrees as one cycle (or one activation recheck) sees them, read lazily once: rule 8
    of workflow T§5.4 costs at most two Git commands per cycle plus a status of each worktree holding a card branch."""

    def __init__(self, repo: Path, worktree_root: Path) -> None:
        self.repo = repo
        self.worktree_root = worktree_root  # where the `blocked-<short>` worktrees of blocked merges live (§3.1)
        self._heads: Optional[set[str]] = None
        self._kankan: dict[str, list[str]] = {}
        self._checkouts: Optional[dict[str, list[Path]]] = None
        self._unclean: dict[Path, bool] = {}

    def heads(self) -> set[str]:
        if self._heads is None:
            out = gitutil.out(self.repo, ["for-each-ref", "--format=%(refname:short)", "refs/heads"])
            self._heads = {line for line in out.splitlines() if line}
            for name in sorted(self._heads):
                found = _KANKAN_BRANCH.match(name)
                if found:
                    self._kankan.setdefault(found.group(1), []).append(name)
        return self._heads

    def kankan_branches(self, short: str) -> list[str]:
        """The `??kankan-<short>` branches (``worktrees.find_branches``)."""
        self.heads()
        return self._kankan.get(short, [])

    def checked_out(self, branch: str) -> list[Path]:
        if self._checkouts is None:
            self._checkouts = {}
            for entry in worktrees.worktree_list(self.repo):
                head = entry.get("branch")
                if isinstance(head, str) and head.startswith("refs/heads/"):
                    self._checkouts.setdefault(head[len("refs/heads/"):], []).append(Path(str(entry["worktree"])))
        return self._checkouts.get(branch, [])

    def unclean(self, path: Path) -> bool:
        """A merge in progress or uncommitted files (an unreadable worktree counts as unclean)."""
        if path not in self._unclean:
            try:
                self._unclean[path] = worktrees.merge_in_progress(path) or bool(worktrees.dirty_files(path))
            except KankanError:
                self._unclean[path] = True
        return self._unclean[path]

    def condition(self, short: str, record: Optional[Record], kind: str,
                  mine: Optional[Path] = None) -> Optional[tuple[str, str]]:
        """Rule 8: the reason (``branches``, ``branch_missing``, ``branch_elsewhere``) and its detail (the branches,
        the branch, or the branch and the worktree) when the card branch cannot be checked out by an activation, else
        None. Question cards (their own checkout) and merge requests without a branch have none. ``mine``, the
        activating instance's worktree, is not "elsewhere"; a clean worktree holding the branch is freed by the
        activation, and the card's own blocked-merge worktree (``<worktree_root>/blocked-<short>``, its ``.git`` present)
        with changes is rule 7's; a `blocked-<short>` directory elsewhere, or one deleted by hand without
        ``git worktree prune``, is not."""
        if kind == "question":
            return None
        branch = record.branch if record is not None else None
        try:
            if branch is None:
                if kind == "merge_request":
                    return None
                found = self.kankan_branches(short)
                if len(found) > 1:
                    return BRANCHES, ", ".join(found)
                if not found:
                    return None
                branch = found[0]
            elif branch not in self.heads():
                return BRANCH_MISSING, branch
            for path in self.checked_out(branch):
                if mine is not None and path.resolve() == mine.resolve():
                    continue
                own = self.worktree_root / f"blocked-{short}"
                if path.resolve() == own.resolve() and (own / ".git").exists():
                    continue  # rule 7's (`merge not completed`), reported by WT§13.3, never twice
                if self.unclean(path):
                    return BRANCH_ELSEWHERE, f"{branch} {path}"
        except KankanError:
            return None  # Git unreadable: the activation's own checks decide
        return None
OVERLAPS = "overlaps {short}"
AWAITING_APPROVAL = "awaiting approval"
MERGE_REQUEST_MARKER = re.compile(r"^kankan-merge-request: ", re.MULTILINE)  # workflow T§14 step 4
_REQUEST_LINE = re.compile(r"^kankan-merge-request: (\S+) ([0-9a-f]{40}) (\S+) (top|bottom)[ \t]*$", re.MULTILINE)


def request_line(source: str, commit: str, target: str, bottom: bool) -> str:
    """The machine line of a merge-request card's description (workflow T§14 step 4)."""
    return f"kankan-merge-request: {source} {commit} {target} {'bottom' if bottom else 'top'}"


def request_op_line(op_id: str) -> str:
    """The line naming the operation that created a merge-request card, by which its retry finds it (T§15.6)."""
    return f"kankan-merge-request-op: {op_id}"


def parse_request(desc: str) -> Optional[dict[str, Any]]:
    """The request a merge-request card's machine line names (source, commit, target, bottom), or None."""
    found = _REQUEST_LINE.search(desc)
    if found is None:
        return None
    return {"source": found.group(1), "commit": found.group(2), "target": found.group(3),
            "bottom": found.group(4) == "bottom"}


@dataclass
class InstanceView:
    """What the dispatcher knows of one instance in a cycle (agents T§4, §6.3): its ref, liveness, state and process
    record, and the records naming it."""
    name: str
    phase: str
    harness: str
    type: str  # the type of its ref
    liveness: str
    state: Optional[str] = None  # working, waitinguser, waitingtests, idle, stalled (its state file)
    launcher_state: Optional[str] = None
    gave_up: bool = False
    # an unrecognized screen held for `screen_blocked_minutes`, or a dirty worktree without a card (agents T§5.9)
    blocked: bool = False
    stop_requested: bool = False
    hint: bool = False  # an `assignment_hint` waits in its state
    holds: list[str] = field(default_factory=list)  # card IDs of the records naming it as holder
    assigned: bool = False  # one of them is `held=assigned`
    restarted: bool = False  # restarted by this cycle's recovery (agents T§6.2 step 2)
    ref_oid: str = ""
    idle_since: Optional[float] = None
    # its agent failed to start `start_failure_threshold` times in a row: its type takes no card in its phase, the
    # instance is kept (assignment fallback T§4)
    not_starting: bool = False
    # `waitingtests` that counts as working (suite warden F§6): a short wait, the integrator's, or one without estimate
    short_test_wait: bool = False

    def working(self) -> bool:
        """Counts as `working` for `one-working` (agents T§6.3 rule 2), which question cards do not wait for
        (question-slots T§1): its state says so, or it holds an `assigned`
        record or was just restarted, unless its saved state was `waitinguser` or `stalled`. A `gave_up` dead instance
        never does."""
        if self.gave_up and self.liveness != "alive":
            return False
        if self.state == "working":
            return True
        if self.state == "waitingtests" and not self.restarted:  # restarted: its ticket ended, its agent works
            return self.short_test_wait
        return (self.assigned or self.restarted) and self.state not in ("waitinguser", "stalled")

    def idle(self) -> bool:
        """Idle and assignable: alive, holding no record, without a pending hint, a stop request or a blocked
        screen (whatever its state file says, a record naming it makes it busy)."""
        return self.liveness == "alive" and not self.holds and not self.hint and not self.stop_requested \
            and not self.blocked and self.state in ("idle", None) and self.launcher_state in ("idle", None)


@dataclass
class Context:
    """The facts of one dispatcher cycle (or of one assignment's live recheck)."""
    project: Project
    snapshot: Snapshot
    records: dict[str, Record]  # card ID -> record (unreadable records left out)
    oids: dict[str, str] = field(default_factory=dict)  # card ID -> record oid
    members: Optional[set[str]] = None  # input members (`notify.input_members`), None: every link counts
    harnesses: list[str] = field(default_factory=list)  # harnesses with an adapter (heading targets)
    offered: list[str] = field(default_factory=list)  # type names their adapters offer (heading targets)
    named: list[str] = field(default_factory=list)  # harnesses whose adapter names its models (devin-harness T§4)
    control_cards: frozenset[str] = frozenset()
    overlaps: dict[str, overlap.Wait] = field(default_factory=dict)
    comments: Optional[Callable[[str], Sequence[Comment]]] = None  # card ID -> board members' comments
    # the dispatcher's part (agents T§6.3)
    phase_types: dict[str, list[AgentType]] = field(default_factory=dict)
    unserved: list[str] = field(default_factory=list)  # phases no harness serves (harness-enable T§5)
    maxima: dict[tuple[str, str], int] = field(default_factory=dict)  # (phase, harness) -> maximum
    instances: list[InstanceView] = field(default_factory=list)
    logged_out: set[str] = field(default_factory=set)
    check: Callable[[AgentType], str] = lambda agent_type: "ok"
    # claude-model-checks T§2: per harness, the usage limit that paused its new work, as the reason it gives
    check_limits: dict[str, str] = field(default_factory=dict)
    # an implementer label's type (`impl: <type>` or bare)
    label_type: Callable[[str], Optional[AgentType]] = lambda name: None
    # devin-harness T§7: a type's model maker (its harness when unknown); T§8: whether a type is refused for its cost
    maker: Callable[[AgentType], str] = lambda agent_type: agent_type.harness
    cost_refused: Callable[[str, AgentType], bool] = lambda phase, agent_type: False
    # harness-usage T§5: whether a type name's model costs nothing, per harness the types of its model-check usage-limit
    # episode, and the allowances of the harnesses
    free: Callable[[str], bool] = lambda name: False
    limit_types: dict[str, list[str]] = field(default_factory=dict)
    usage: UsageView = field(default_factory=UsageView)
    # global-pause T§5: the harnesses paused on the `Global Commands` card -> when the pause ends, None without an end
    paused: dict[str, Optional[float]] = field(default_factory=dict)
    # usage-reserve T§5: the harnesses whose reserve holds; their paid types take no new card
    reserved: dict[str, Reserve] = field(default_factory=dict)
    own_worktree: Optional[Path] = None  # an activation recheck: the activating instance's worktree (rule 8)
    _deps: dict[str, deps.DepStatus] = field(default_factory=dict)
    _dep_evaluator: Optional[deps.Evaluator] = field(default=None, init=False, repr=False)
    _branches: Optional[BranchView] = None

    @property
    def labels(self) -> Mapping[str, Label]:
        return self.snapshot.labels

    def label_names(self, card: Card) -> list[str]:
        return [self.labels[label].name for label in card.label_ids if label in self.labels]

    def kind(self, card: Card, record: Optional[Record]) -> str:
        """The card's kind: its record's, else `question` for a `question`-labelled card, `merge_request` for a card
        with the merge-request marker, `task` otherwise."""
        if record is not None:
            return record.kind
        if self.project.cfg.labels["question"] in card.label_ids:
            return "question"
        from kankan import normalization_reset
        if MERGE_REQUEST_MARKER.search(card.desc) and not normalization_reset.ignores_request(
                self.project.refs, card.id, card.desc):
            return "merge_request"
        return "task"

    def dependency_applies(self, card: Card, record: Optional[Record]) -> bool:
        return card.id not in self.control_cards and self.kind(card, record) == "task"

    def dependency_gate(self, card: Card, record: Optional[Record]) -> bool:
        """Whether the card is at a dependency gate, including while held or paused."""
        phase = list_stage(self.project.cfg, card.list_id)
        if card.closed or card.board_id != self.snapshot.board_id or not self.dependency_applies(card, record):
            return False
        if record is not None and (record.stage != phase or record.target_list is not None):
            return False
        return phase == "impl" or (phase == "analysis" and record is not None and
                                   (record.analysis or {}).get("step") == analysis.COMPLETE)

    def dependency_input(self, card: Card, record: Optional[Record]) -> tuple[object, ...]:
        """Compare the source of a pre-lock decision with the live card and record."""
        links = tuple(sorted(deps.dependencies(card, self.members))) if self.dependency_applies(card, record) else ()
        state = (record.stage, record.target_list, record.holder, record.held, reassigning(record),
                 (record.analysis or {}).get("step")) if record is not None else None
        return (card.board_id, card.list_id, card.closed, card.desc, frozenset(card.label_ids),
                self.kind(card, record), card.id in self.control_cards, state, links)

    def dependency(self, card: Card, *, refresh: bool = False) -> deps.DepStatus:
        if refresh or card.id not in self._deps:
            if self._dep_evaluator is None:
                self._dep_evaluator = deps.Evaluator(
                    self.project, self.snapshot, self.members,
                    applies=lambda target: self.dependency_applies(target, self.records.get(target.id)))
            result = self._dep_evaluator.evaluate(card)
            if refresh:
                return result
            self._deps[card.id] = result
        return self._deps[card.id]

    def newer_comment(self, card: Card, since: Optional[str]) -> bool:
        """A board member's comment newer than ``since`` (an ISO date) on the card."""
        if self.comments is None:
            return False
        from kankan import normalization_reset
        after = _date(max(since or "", normalization_reset.historical_boundary(self.project.refs, card.id)))
        return any(after is None or (_date(c.date) or after) > after for c in self.comments(card.id))

    def branch_condition(self, card: Card, record: Optional[Record]) -> Optional[tuple[str, str]]:
        """Rule 8 (``BranchView.condition``), the view read once per context."""
        if self._branches is None:
            self._branches = BranchView(self.project.paths.repo, self.project.paths.worktree_root)
        return self._branches.condition(card.short, record, self.kind(card, record), self.own_worktree)

    def label_problems(self, card: Card, record: Optional[Record]) -> list[str]:
        cfg = self.project.cfg
        return ibranches.label_branch(self.label_names(card), record, default=cfg.integration_branch,
                                      user=cfg.user_branch, store=self.project.refs)[1]


def _reassigned_input(ctx: Context, card: Card, marker: dict[str, Any]) -> bool:
    """An answered question given to another agent (limit-reassign T§5) has a member input to answer: a comment or
    attachment the old conversation's recorded coverage does not cover, read now (an input deleted since no longer
    counts); without a coverage, a comment newer than the release."""
    if ctx.comments is None or not isinstance(marker.get("covered"), dict):
        return ctx.newer_comment(card, marker.get("at"))
    from kankan import qa
    return qa.reassigned_input(ctx.project, card, list(ctx.comments(card.id)), marker)


def _date(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def phase_of(project: Project, card: Card) -> Optional[str]:
    """The phase of the list holding ``card``, None outside the phase lists."""
    stage = list_stage(project.cfg, card.list_id)
    return stage if stage in PHASE_STAGES else None


def approval_waiting(record: Record, phase: str) -> Optional[tuple[str, Optional[str]]]:
    """The approval item an unheld card waits for and the date of its request (workflow T§7.3, §8.2): `approve_A` in
    `Analysis`, `approve_revised_plan` in `Implementation`; None when it waits for none."""
    if phase == "analysis" and record.analysis:
        step = str(record.analysis.get("step", ""))
        artifact = step[len("approve_"):] if step.startswith("approve_") else None
        if artifact in analysis.APPROVAL_ITEMS:
            return analysis.APPROVAL_ITEMS[artifact], record.analysis.get("approval_requested_at")
    if phase == "impl" and record.plan and record.plan.get("revised") and not record.plan.get("revised_approved"):
        return analysis.REVISED_PLAN_ITEM, record.plan.get("approval_requested_at")
    return None


DONE_OPTIONS = {analysis.FUNCTIONAL: "--spec", analysis.TECHNICAL: "--technical", analysis.PLAN: "--plan"}


@dataclass(frozen=True)
class ApprovalRequest:
    """The approval a held task waits for (approval-wait T§1): its item, the date of its request, the artifact and the
    file entry the request handed over, and the ``kankan done`` option that hands that artifact over again."""
    item: str
    requested_at: Optional[str]
    artifact: str
    file: Mapping[str, Any]
    option: str


def approval_request(record: Record, phase: str) -> Optional[ApprovalRequest]:
    """``approval_waiting`` with the handed-over file: the request of an analysis artifact or of the revised plan;
    None when the record waits for no approval or has no recorded file for it."""
    waiting = approval_waiting(record, phase)
    if waiting is None:
        return None
    if phase == "analysis":
        artifact = str((record.analysis or {}).get("step", ""))[len("approve_"):]
        entry = ((record.analysis or {}).get("files") or {}).get(artifact)
    else:
        artifact, entry = analysis.PLAN, (record.plan or {}).get("file")
    if not isinstance(entry, Mapping) or not entry.get("path") or not entry.get("blob"):
        return None
    return ApprovalRequest(waiting[0], waiting[1], artifact, entry, DONE_OPTIONS[artifact])


def approval_item(card: Card, request: ApprovalRequest) -> Optional[CheckItem]:
    """The request's item in the card's `User Commands`, ticked or not (a tick still counts until the waiting loop
    consumes it, approval-wait T§1)."""
    return checklists.find(card, checklists.USER_COMMANDS, request.item)


def eligibility(card: Card, record: Optional[Record], phase: str, snapshot: Snapshot,
                ctx: Context) -> Union[Literal["eligible"], str]:
    """``eligible`` or the first waiting reason of workflow T§5.4 (rules 1–10, in that order) for ``card`` in the phase
    list of ``phase``; ``record`` is its record (None without one). Rule 11, the type rules, is
    ``dispatcher.choose_type``'s."""
    cfg = ctx.project.cfg
    if card.id in ctx.control_cards:
        return CONTROL_CARD
    if card.closed or card.list_id != cfg.lists.get(phase) or phase not in PHASE_STAGES:
        return NOT_QUEUED
    if record is not None and record.held:
        return HELD
    if reassigning(record):
        return REASSIGNING
    if cfg.labels["hold"] in card.label_ids:
        return HOLD
    kind = ctx.kind(card, record)
    if not card.desc.strip() and not (record is not None and (record.handoff or
                                                              (kind == "question" and record.conversation))):
        return NO_DESCRIPTION
    if kind == "task" and not cardsections.parse(card.desc, ctx.harnesses, ctx.offered, ctx.named).valid:
        return INVALID_HEADINGS
    if ctx.label_problems(card, record):
        return INTEGRATION_LABEL
    if phase == "analysis" and record is not None and (record.analysis or {}).get("step") == analysis.COMPLETE:
        # Unheld owns the move to Implementation. A completed analysis never gets another analyst.
        return DEPENDENCY if ctx.dependency_gate(card, record) and not ctx.dependency(card).ok else NOT_QUEUED
    if phase == "impl" and kind == "task" and not ctx.dependency(card).ok:
        return DEPENDENCY
    if _merge_open(ctx.project, card):
        return MERGE_NOT_COMPLETED
    branch = ctx.branch_condition(card, record)
    if branch is not None:
        return branch[0]
    if phase == "impl" and card.id in ctx.overlaps:
        return OVERLAPS.format(short=ctx.overlaps[card.id].short_link)
    if kind == "question" and record is not None and isinstance(record.qa_reassigned, dict) \
            and record.qa_reassigned.get("answered", True) and not _reassigned_input(ctx, card, record.qa_reassigned):
        return AWAITING_QUESTION
    if record is not None:
        waiting = approval_waiting(record, phase)
        if waiting is not None:
            item, since = waiting
            found = checklists.find(card, checklists.USER_COMMANDS, item)
            if (found is None or found.state != "complete") and not ctx.newer_comment(card, since):
                return AWAITING_APPROVAL
    return ELIGIBLE


def _merge_open(project: Project, card: Card) -> bool:
    """Rule 7: the card's branch is checked out in its `blocked-<shortLink>` worktree with a merge in progress or
    uncommitted files (workflow T§13.3)."""
    worktree = project.paths.worktree_root / f"blocked-{card.short}"
    if not (worktree / ".git").exists():
        return False
    try:
        return worktrees.merge_in_progress(worktree) or bool(worktrees.dirty_files(worktree))
    except KankanError:
        return True


def overlaps(project: Project, snapshot: Snapshot, records: Mapping[str, Record],
             label_branch: Callable[[Card, Optional[Record]], Optional[str]]) -> dict[str, overlap.Wait]:
    """The dispatch rule of workflow T§12.3, using the filtered affected files of each card. A card on `HOLD` in the
    snapshot, in any list, takes no part, whatever its record says (hold-overlap T§1)."""
    cfg = project.cfg
    cache = project.paths.kankan_dir / "affected-files.json"
    inputs: list[overlap.OverlapInput] = []
    impl = cfg.lists["impl"]
    seen: set[str] = set()
    settings = project.settings
    ignore: list[str] = settings.get("overlap_ignore")
    limit: int = settings.get("overlap_small_bytes")
    small_by_branch: dict[str, frozenset[str]] = {}
    on_hold = {card.id for card in snapshot.cards.values() if cfg.labels["hold"] in card.label_ids}

    def files(record: Optional[Record], label: str) -> list[str]:
        if record is None or not record.branch:
            return []
        path = (record.plan or {}).get("path") or ((record.analysis or {}).get("files", {}).get("plan") or {}).get("path")
        if not path:
            return []
        from kankan import gitutil
        tip = gitutil.rev(project.paths.repo, f"refs/heads/{record.branch}")
        if tip is None:
            project.log("overlap_files_unreadable", card=record.card, reason="missing branch")
            return []
        entries = overlap.affected_files(project.paths.repo, tip, path, cache,
                                         on_unreadable=lambda why: project.log("overlap_files_unreadable",
                                                                               card=record.card, reason=why))
        if not entries:
            return []
        branch = record.integration_branch or label
        if branch not in small_by_branch:
            small_by_branch[branch] = overlap.small_files(project.paths.repo, branch, limit, cache)
        return overlap.exclude(entries, ignore, small_by_branch[branch])

    for card in snapshot.cards.values():
        if card.list_id != impl or card.closed or card.id in on_hold:
            continue
        record = records.get(card.id)
        kind = record.kind if record else ("question" if cfg.labels["question"] in card.label_ids else "task")
        seen.add(card.id)
        label = label_branch(card, record) or cfg.integration_branch
        inputs.append(overlap.OverlapInput(card.id, card.short, files(record, label), label,
                                           record.claim_order if record else None,
                                           record.integration_branch if record else None, True, kind == "task",
                                           skip_affected_files_check=checklists.option(
                                               card, checklists.SKIP_AFFECTED_FILES_CHECK, settings)))
    for card_id, record in records.items():
        if card_id in seen or card_id in on_hold or record.claim_order is None:
            continue
        inputs.append(overlap.OverlapInput(card_id, record.short, files(record, cfg.integration_branch),
                                           cfg.integration_branch,
                                           record.claim_order, record.integration_branch, False,
                                           record.kind == "task"))
    return overlap.waits_for(inputs)


def parse_records(raw: Mapping[str, Union[RefValue, KankanError]]) -> tuple[dict[str, Record], dict[str, str]]:
    """The readable records (card ID -> record) and their oids, from ``cards.parse_records``."""
    records: dict[str, Record] = {}
    oids: dict[str, str] = {}
    for card_id, value in raw.items():
        if isinstance(value, KankanError):
            continue
        try:
            records[card_id] = Record.from_blob(value.meta)
        except KankanError:
            continue
        oids[card_id] = value.oid
    return records, oids


@dataclass(frozen=True)
class AgentItem:
    """A ticked agent item of the `Workflow` checklist (excluded-agents T§2): ``who`` is a harness or a type name (it
    has a `-`), and ``excludes`` tells `do not use` from the `only use` of earlier versions."""

    name: str
    who: str
    excludes: bool

    def accepts(self, type_name: str) -> bool:
        """Whether an agent of ``type_name`` satisfies the item."""
        named = self.who in (type_name, type_name.split("-", 1)[0])
        return named != self.excludes


def agent_items(card: Card, phase: str) -> list[AgentItem]:
    """The ticked `do not use <who> for <phase>` and `only use <who> for <phase>` items of the card's `Workflow`
    checklist, in board order (excluded-agents T§2). Integration has no items."""
    name = {"analysis": "analysis", "impl": "implementation", "review": "review"}.get(phase)
    if name is None:
        return []
    pattern = re.compile(rf"^(do not|only) use (\S+) for {name}$")
    result = []
    for item in checklists.items(card, checklists.WORKFLOW):
        match = pattern.match(item.name.strip())
        if match and item.state == "complete":
            result.append(AgentItem(item.name.strip(), match.group(2), match.group(1) == "do not"))
    return result
