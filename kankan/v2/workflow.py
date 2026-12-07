"""Eligibility of the cards of the phase lists (workflow technical §5.4), and the facts the dispatcher gathers once per
cycle to decide it: the ``Context``. Changed from ``workflow.choose``: the dispatcher alone chooses (agents T§6).

``eligibility`` is a pure decision over the ``Context``: the rules in the order of §5.4, each with the reason name of
``kankan status``. The type rules (§5.4 rule 10) are the dispatcher's (``dispatcher.choose_type``), which evaluates
them with capacity."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable, Literal, Mapping, Optional, Sequence, Union

from kankan.errors import KankanError
from kankan.refstore import RefValue
from kankan.trello import Card, Comment, Label, Snapshot
from kankan.v2 import analysis, cardsections, checklists, deps, ibranches, overlap, worktrees
from kankan.v2.cards import PHASE_STAGES, Record, list_stage
from kankan.v2.model_catalog import AgentType

if TYPE_CHECKING:
    from kankan.v2.project import Project

ELIGIBLE: Literal["eligible"] = "eligible"
# Rule 1 is no waiting reason of `kankan status`: a held card is not queued, a card outside the phase lists is not
# considered, and a control card is never dispatched (workflow T§15.6).
NOT_QUEUED = "not_queued"
HELD = "held"
CONTROL_CARD = "control_card"
HOLD = "hold"
NO_DESCRIPTION = "no_description"
INVALID_HEADINGS = "invalid_headings"
INTEGRATION_LABEL = "integration_label"
DEPENDENCY = "dependency"
MERGE_NOT_COMPLETED = "merge not completed"
OVERLAPS = "overlaps {short}"
AWAITING_APPROVAL = "awaiting approval"
MERGE_REQUEST_MARKER = re.compile(r"^kankan-merge-request: ", re.MULTILINE)  # workflow T§14 step 4


@dataclass
class InstanceView:
    """What the dispatcher knows of one instance in a cycle (agents T§4, §6.3): its ref, liveness, state and process
    record, and the records naming it."""
    name: str
    phase: str
    harness: str
    type: str  # the type of its ref
    liveness: str
    state: Optional[str] = None  # working, waitinguser, idle, stalled (its state file)
    launcher_state: Optional[str] = None
    gave_up: bool = False
    blocked: bool = False  # an unrecognized screen held for `screen_blocked_minutes` (agents T§5.9)
    stop_requested: bool = False
    hint: bool = False  # an `assignment_hint` waits in its state
    holds: list[str] = field(default_factory=list)  # card IDs of the records naming it as holder
    assigned: bool = False  # one of them is `held=assigned`
    restarted: bool = False  # restarted by this cycle's recovery (agents T§6.2 step 2)
    ref_oid: str = ""
    idle_since: Optional[float] = None

    def working(self) -> bool:
        """Counts as `working` for `one-working` (agents T§6.3 rule 2): its state says so, or it holds an `assigned`
        record or was just restarted, unless its saved state was `waitinguser` or `stalled`. A `gave_up` dead instance
        never does."""
        if self.gave_up and self.liveness != "alive":
            return False
        if self.state == "working":
            return True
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
    harnesses: list[str] = field(default_factory=list)  # configured harnesses (heading targets)
    offered: list[str] = field(default_factory=list)  # type names their adapters offer (heading targets)
    control_cards: frozenset[str] = frozenset()
    overlaps: dict[str, str] = field(default_factory=dict)  # card ID -> short link of the card it waits for
    comments: Optional[Callable[[str], Sequence[Comment]]] = None  # card ID -> board members' comments
    # the dispatcher's part (agents T§6.3)
    phase_types: dict[str, list[AgentType]] = field(default_factory=dict)
    maxima: dict[tuple[str, str], int] = field(default_factory=dict)  # (phase, harness) -> maximum
    instances: list[InstanceView] = field(default_factory=list)
    logged_out: set[str] = field(default_factory=set)
    check: Callable[[AgentType], str] = lambda agent_type: "ok"
    label_type: Callable[[str], Optional[AgentType]] = lambda name: None  # an agent type label's type
    _deps: dict[str, deps.DepStatus] = field(default_factory=dict)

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
        return "merge_request" if MERGE_REQUEST_MARKER.search(card.desc) else "task"

    def dependency(self, card: Card) -> deps.DepStatus:
        if card.id not in self._deps:
            self._deps[card.id] = deps.dep_status(self.project, self.snapshot, card, self.members)
        return self._deps[card.id]

    def newer_comment(self, card: Card, since: Optional[str]) -> bool:
        """A board member's comment newer than ``since`` (an ISO date) on the card."""
        if self.comments is None:
            return False
        after = _date(since)
        return any(after is None or (_date(c.date) or after) > after for c in self.comments(card.id))

    def label_problems(self, card: Card, record: Optional[Record]) -> list[str]:
        cfg = self.project.cfg
        return ibranches.label_branch(self.label_names(card), record, default=cfg.integration_branch,
                                      user=cfg.user_branch, store=self.project.refs)[1]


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


def eligibility(card: Card, record: Optional[Record], phase: str, snapshot: Snapshot,
                ctx: Context) -> Union[Literal["eligible"], str]:
    """``eligible`` or the first waiting reason of workflow T§5.4 (rules 1–9, in that order) for ``card`` in the phase
    list of ``phase``; ``record`` is its record (None without one). Rule 10, the type rules, is
    ``dispatcher.choose_type``'s."""
    cfg = ctx.project.cfg
    if card.id in ctx.control_cards:
        return CONTROL_CARD
    if card.closed or card.list_id != cfg.lists.get(phase) or phase not in PHASE_STAGES:
        return NOT_QUEUED
    if record is not None and record.held:
        return HELD
    if cfg.labels["hold"] in card.label_ids:
        return HOLD
    kind = ctx.kind(card, record)
    if not card.desc.strip() and not (record is not None and (record.handoff or
                                                              (kind == "question" and record.conversation))):
        return NO_DESCRIPTION
    if kind == "task" and not cardsections.parse(card.desc, ctx.harnesses, ctx.offered).valid:
        return INVALID_HEADINGS
    if ctx.label_problems(card, record):
        return INTEGRATION_LABEL
    if phase == "analysis" and record is not None and (record.analysis or {}).get("step") == analysis.COMPLETE:
        return DEPENDENCY  # complete, waiting for its dependencies (workflow T§7.5): never given to an analyst again
    if phase == "impl" and kind == "task" and not ctx.dependency(card).ok:
        return DEPENDENCY
    if _merge_open(ctx.project, card):
        return MERGE_NOT_COMPLETED
    if phase == "impl" and card.id in ctx.overlaps:
        return OVERLAPS.format(short=ctx.overlaps[card.id])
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
             label_branch: Callable[[Card, Optional[Record]], Optional[str]]) -> dict[str, str]:
    """The dispatch rule of workflow T§12.3 over the records and the cards of `Implementation`: card ID -> the short
    link of the earlier started card it waits for. A card whose plan cannot be read has no files (logged)."""
    cfg = project.cfg
    cache = project.paths.kankan_dir / "affected-files.json"
    inputs: list[overlap.OverlapInput] = []
    impl = cfg.lists["impl"]
    seen: set[str] = set()

    def files(record: Optional[Record]) -> list[str]:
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
        return overlap.affected_files(project.paths.repo, tip, path, cache,
                                      on_unreadable=lambda why: project.log("overlap_files_unreadable",
                                                                            card=record.card, reason=why))

    for card in snapshot.cards.values():
        if card.list_id != impl or card.closed:
            continue
        record = records.get(card.id)
        kind = record.kind if record else ("question" if cfg.labels["question"] in card.label_ids else "task")
        seen.add(card.id)
        inputs.append(overlap.OverlapInput(card.id, card.short, files(record), label_branch(card, record) or
                                           cfg.integration_branch, record.claim_order if record else None,
                                           record.integration_branch if record else None, True, kind == "task"))
    for card_id, record in records.items():
        if card_id in seen or record.claim_order is None:
            continue
        inputs.append(overlap.OverlapInput(card_id, record.short, files(record), cfg.integration_branch,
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


def only_use(card: Card, phase: str) -> list[str]:
    """The ticked `only use <who> for <phase>` items of the card's `Workflow` checklist (workflow T§4.3): ``who`` of
    each, a type name or a harness. Integration has no items."""
    name = {"analysis": "analysis", "impl": "implementation", "review": "review"}.get(phase)
    if name is None:
        return []
    pattern = re.compile(rf"^only use (\S+) for {name}$")
    result = []
    for item in checklists.items(card, checklists.WORKFLOW):
        match = pattern.match(item.name.strip())
        if match and item.state == "complete":
            result.append(match.group(1))
    return result

