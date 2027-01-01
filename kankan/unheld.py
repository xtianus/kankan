"""The dispatcher's work on cards no instance holds (agents technical §6.2 step 3, workflow technical §7.1, §7.3, §7.5,
§8.2, §11): question routing, approval ticks and newer comments, and analysis completions waiting for dependencies.

Every step decides from the cycle's snapshot and acts under the project lock from a live read of the card and a fresh
read of its record: a user acting meanwhile (a move, `HOLD`, an unticked item, a label removed or added again) wins,
the card is left where it is and the step is not re-read in this cycle. ``complete_analysis`` is shared with the agent
command ``done`` (workflow T§7.5)."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Mapping, Optional

from kankan import gitutil, normalization_reset, turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock
from kankan.errors import KankanError, Status
from kankan.refstore import RefValue, Update, card_ref
from kankan.trello import Card, Snapshot
from kankan import (analysis, cards, checklists, controlcards, deps, labels, limit_reassign, messages, normalize,
                    notify, overlap, workflow)
from kankan.cards import Record

if TYPE_CHECKING:
    from kankan.project import Project

CARD_BRANCH = re.compile(r"^\d\dkankan-[A-Za-z0-9]{8}$")
RELEASED: dict[str, Any] = {"holder": None, "assignment": None, "held": None, "session": None, "holder_type": None}


def _ticked(card: Card, item: str) -> bool:
    found = checklists.find(card, checklists.USER_COMMANDS, item)
    return found is not None and found.state == "complete"


def options(project: Project, card: Card) -> dict[str, bool]:
    """The analysis options of ``card`` (analysis.Options) from one read of it."""
    result = {item: checklists.option(card, item, project.settings) for item in analysis.WORKFLOW_OPTIONS}
    result.update({item: _ticked(card, item) for item in analysis.APPROVAL_ITEMS.values()})
    return result


def _live(project: Project, card_id: str) -> tuple[Optional[Card], Optional[RefValue], Optional[Record]]:
    """The caller holds the project lock: a live read of the card and a fresh read of its record. A card whose
    reassignment is in progress (limit-reassign T§5) is none of the unheld steps' business: nothing is returned."""
    value = project.refs.read(card_ref(card_id))
    record = Record.from_blob(value.meta) if value is not None else None
    if limit_reassign.gated(record) or normalization_reset.gated(project.refs, card_id):
        return None, None, None
    return project.board.card(card_id, LIVE), value, record


def _write(project: Project, actor: cards.Actor, value: RefValue, record: Record) -> None:
    oid = project.refs.write_blob(record.to_dict())
    if not project.refs.transaction([*cards._verify(actor), Update(card_ref(record.card), oid, value.oid)]):
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.UNHELD_RECORD_CHANGED.format(card=record.card))


# ---------------------------------------------------------------------- analysis completion (workflow T§7.5)

def summary(project: Project, record: Record, progress: analysis.Progress) -> str:
    """The analysis summary: each file with its path and approval, then the plan's affected files."""
    lines = []
    for artifact in (analysis.FUNCTIONAL, analysis.TECHNICAL, analysis.PLAN):
        file = progress.files.get(artifact)
        if not file:
            continue
        how = messages.SUMMARY_AUTO if progress.auto.get(artifact) else messages.SUMMARY_APPROVED
        lines.append(messages.SUMMARY_FILE.format(artifact=analysis.APPROVAL_ITEMS[artifact].rsplit(" ", 1)[0],
                                                  path=file.get("path", "?"), how=how))
    plan = progress.files.get(analysis.PLAN)
    if plan and record.branch and plan.get("commit"):
        files = overlap.affected_files(project.paths.repo, str(plan["commit"]), str(plan.get("path", "")),
                                       project.paths.kankan_dir / "affected-files.json")
        lines.append(messages.SUMMARY_AFFECTED.format(files=", ".join(f"`{name}`" for name in files)
                                                      or messages.SUMMARY_NO_FILES))
    return messages.ANALYSIS_SUMMARY.format(lines="\n".join(lines) or messages.SUMMARY_NOTHING)


@dataclass(frozen=True)
class Dependencies:
    """A live dependency gate input and the result evaluated outside the project lock."""
    context: workflow.Context
    source: tuple[object, ...]
    status: deps.DepStatus

    def still(self, fresh: Card, record: Record) -> bool:
        return self.source == self.context.dependency_input(fresh, record)


def dependencies(project: Project, snapshot: Snapshot, card: Card, *,
                 context: Optional[workflow.Context] = None) -> Dependencies:
    """Evaluate the live source card and its targets outside the project lock."""
    if context is None:
        records, _ = workflow.parse_records(cards.parse_records(project))
        members = notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds")))
        context = workflow.Context(project, snapshot, records, members=members,
                                   control_cards=controlcards.card_ids(project.paths))
    record = context.records.get(card.id)
    return Dependencies(context, context.dependency_input(card, record),
                        context.dependency(card, refresh=True))


def complete_analysis(project: Project, actor: cards.Actor, card: Card, value: RefValue, record: Record,
                      progress: analysis.Progress, dependencies: Optional[Dependencies]) -> bool:
    """Complete the analysis (workflow T§7.5), the caller holding the project lock with ``card`` read live and
    ``dependencies`` computed before the lock: the summary (once per set of handed-over files), then, every
    dependency satisfied, the move to `Implementation` bottom releasing the holder; otherwise (or when the card's
    links changed since ``dependencies`` was computed) the holder released and the card left in `Analysis` at step
    ``complete``, where the dispatcher moves it once they are satisfied. True when the card moved."""
    progress = analysis.Progress.from_dict({**progress.to_dict(), "step": analysis.COMPLETE})
    digest = hashlib.sha1(repr(sorted((k, v.get("commit")) for k, v in progress.files.items())).encode()).hexdigest()
    project.trello.comment_once(card.id, summary(project, record, progress), f"summary-{card.id}-{digest[:12]}")
    status = dependencies.status if dependencies is not None and dependencies.still(card, record) else None
    if status is not None and status.ok:
        new = record.evolve(stage="impl", analysis=progress.to_dict(), **RELEASED)
        cards.transition(project, actor, card, value, new, None, "analysis-complete")
        project.log("analysis_completed", card=card.id, moved=True)
        return True
    _write(project, actor, value, record.evolve(analysis=progress.to_dict(), **RELEASED))
    project.log("analysis_completed", card=card.id, moved=False, waiting=status.waiting if status else [],
                problems=status.problems if status else [], stale=status is None)
    return False


# ---------------------------------------------------------------------- the steps

class Unheld:
    """The cycle's work on unheld cards; ``done`` lists (card ID, what) for the cycle report."""

    def __init__(self, project: Project, actor: cards.DispatcherActor, snapshot: Snapshot,
                 records: Mapping[str, Record], members: Optional[set[str]] = None) -> None:
        self.project = project
        self.actor = actor
        self.snapshot = snapshot
        self.records = records
        self.context = workflow.Context(project, snapshot, dict(records), members=members,
                                        control_cards=controlcards.card_ids(project.paths))
        self.done: list[tuple[str, str]] = []

    def _cards(self, key: str) -> list[Card]:
        list_id = self.project.cfg.lists[key]
        return sorted((card for card in self.snapshot.cards.values() if card.list_id == list_id and not card.closed),
                      key=lambda card: card.pos)

    def _unheld(self, card: Card) -> bool:
        record = self.records.get(card.id)
        return record is None or record.holder is None

    def _question(self, card: Card) -> bool:
        return self.project.cfg.labels["question"] in card.label_ids

    def run(self) -> list[tuple[str, str]]:
        for name, step in (("question_analysis", self.questions_in_analysis),
                           ("question_impl", self.questions_in_impl),
                           ("completions", self.completions),
                           ("approvals", self.approvals)):
            for card in step():
                try:
                    found = None
                    if name == "completions" or (name == "approvals" and
                                                 card.list_id == self.project.cfg.lists["analysis"]):
                        pre = self.project.board.card(card.id, LIVE)
                        if pre is None:
                            continue
                        found = dependencies(self.project, self.snapshot, pre, context=self.context)
                    with project_lock(self.project.paths):
                        action = getattr(self, f"_{name}")
                        what = action(card, found) if name in ("completions", "approvals") else action(card)
                except KankanError as err:
                    self.project.log("unheld_step_failed", step=name, card=card.id, status=err.status.value,
                                     error=err.message)
                    continue
                if what:
                    self.project.log("unheld_step", step=name, card=card.id, what=what)
                    self.done.append((card.id, what))
        return self.done

    # ------------------------------------------------------------------ question cards in Analysis (WT§7.1)

    def questions_in_analysis(self) -> list[Card]:
        return [card for card in self._cards("analysis") if self._unheld(card) and self._question(card)]

    def _question_analysis(self, card: Card) -> Optional[str]:
        """An unheld `question` card in `Analysis` (created there, or yielded by an analyst after `question` was added
        while held): `Question done` added, the card branch deleted when it has no commit beyond its integration
        branch, the record (if any) made a question card in `Implementation`, the card moved to its bottom."""
        project = self.project
        fresh, value, record = _live(project, card.id)
        if fresh is None or fresh.closed or fresh.list_id != card.list_id or not self._question(fresh) \
                or (record is not None and (record.holder is not None or record.stage != "analysis")):
            return None
        checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS, [(checklists.QUESTION_DONE, False)])
        if record is None or value is None:
            started = normalization_reset.started_op(project.refs, fresh.id, fresh.board_id, fresh.short)
            if not project.refs.transaction([*cards._verify(self.actor), started]):
                raise KankanError(Status.NEEDS_RECONCILIATION,
                                  messages.UNHELD_RECORD_CHANGED.format(card=fresh.id))
            normalize.route_card(project, self.actor, fresh, None, None, "impl")
            return "question_routed"
        empty = None
        if record.branch and CARD_BRANCH.match(record.branch):
            base = record.integration_branch or project.cfg.integration_branch
            tip = gitutil.rev(project.paths.repo, f"refs/heads/{record.branch}")
            ahead = gitutil.out(project.paths.repo, ["rev-list", "--count", f"{base}..{tip}"]) if tip else "1"
            empty = tip if tip and ahead.strip() == "0" else None
        new = record.evolve(kind="question", stage="impl", analysis=None,
                            branch=None if empty else record.branch, **RELEASED)
        normalization_reset.clear_ignored_question_items(project, self.actor, fresh.id)
        cards.transition(project, self.actor, fresh, value, new, None, "question")
        if empty and record.branch:
            # after the record no longer names it, and only at the tip checked: a crash in between leaves an empty
            # branch, which a later analysis reuses by name
            gitutil.run(project.paths.repo, ["update-ref", "-d", f"refs/heads/{record.branch}", empty], check=False)
        return "question_routed" + (" branch_deleted" if empty else "")

    # ------------------------------------------------------------------ question cards in Implementation (WT§11)

    def questions_in_impl(self) -> list[Card]:
        found = []
        for card in self._cards("impl"):
            record = self.records.get(card.id)
            if not self._unheld(card):
                continue
            item = checklists.find(card, checklists.USER_COMMANDS, checklists.QUESTION_DONE)
            question_kind = (record is not None and record.kind == "question") or (
                record is None and item is not None
                and not normalization_reset.is_historical_question_item(self.project.refs, card.id, item.id))
            if self._question(card) or question_kind:
                found.append(card)
        return found

    def _question_impl(self, card: Card) -> Optional[str]:
        """An unheld question card in `Implementation`: `Question done` added when missing (a `question` card the
        user put there); ticked, the card goes to `Done` top; its `question` label removed, the card goes back as a
        task: `Question done` removed, `Normalization` top when used, else `Analysis` bottom, with a comment."""
        project = self.project
        cfg = project.cfg
        fresh, value, record = _live(project, card.id)
        if fresh is None or fresh.closed or fresh.list_id != card.list_id or (record is not None and record.holder):
            return None
        item = checklists.find(fresh, checklists.USER_COMMANDS, checklists.QUESTION_DONE)
        labelled = self._question(fresh)
        active_item = item is not None and not normalization_reset.is_historical_question_item(
            project.refs, card.id, item.id)
        is_question = labelled or (record is not None and record.kind == "question") or (record is None and active_item)
        if not is_question:
            return None
        if labelled:
            normalization_reset.clear_ignored_question_items(project, self.actor, fresh.id)
        if item is not None and item.state == "complete":
            if record is not None and value is not None:
                cards.transition(project, self.actor, fresh, value, record.evolve(stage="done", **RELEASED), None,
                                 "question-done")
            else:
                started = normalization_reset.started_op(project.refs, fresh.id, fresh.board_id, fresh.short)
                if not project.refs.transaction([*cards._verify(self.actor), started]):
                    raise KankanError(Status.NEEDS_RECONCILIATION,
                                      messages.UNHELD_RECORD_CHANGED.format(card=fresh.id))
                project.trello.move_card(card.id, cfg.lists["done"], "top")
                labels.clear_kankan_labels(project, fresh)
                from kankan import costs  # card-cost T§7.1: a finish without a record
                costs.guard(project.paths, "finish", card.id, costs.finish, project.paths, card.id, fresh.short)
            return "question_done"
        if not labelled:
            for checklist in fresh.checklists:
                if checklist.name == checklists.USER_COMMANDS:
                    for found in checklist.items:
                        if found.name.strip() == checklists.QUESTION_DONE:
                            project.trello.delete_check_item(checklist.id, found.id, card_id=card.id)
            # workflow T§11.6: `Normalization` top when normalization is used and the list is open, else `Analysis`
            norm = self.snapshot.lists.get(cfg.lists.get("normalization") or "")
            stage = "normalization" if cfg.normalization and norm is not None and not norm.closed else "analysis"
            normalize.route_card(project, self.actor, fresh, value, record, stage,
                                 comment=messages.QUESTION_LABEL_REMOVED, kind="question-removed",
                                 changes={"kind": "task", "conversation": None, **RELEASED})
            if record is not None and record.conversation:
                from kankan import qa  # workflow T§11.6: the conversation ends with the question
                qa.discard_conversation(project.paths, record.conversation)
            return f"question_label_removed:{stage}"
        if item is None:
            checklists.ensure_items(project.board, fresh, checklists.USER_COMMANDS,
                                    [(checklists.QUESTION_DONE, False)])
            return "question_done_added"
        return None

    # ------------------------------------------------------------------ approvals (WT§7.3, §8.2)

    def approvals(self) -> list[Card]:
        found = []
        for key, phase in (("analysis", "analysis"), ("impl", "impl")):
            for card in self._cards(key):
                record = self.records.get(card.id)
                if record is None or record.holder or record.stage != phase:
                    continue
                waiting = workflow.approval_waiting(record, phase)
                if waiting is not None and _ticked(card, waiting[0]):
                    found.append(card)
        return found

    def _approvals(self, card: Card, found: Optional[Dependencies]) -> Optional[str]:
        """An unheld card waiting for an approval whose item is ticked: in `Analysis` the step advances (the analysis
        completing directly when no artifact is left); in `Implementation` the revised plan is approved. The tick is
        read again live: unticked meanwhile, nothing happens."""
        project = self.project
        fresh, value, record = _live(project, card.id)
        if fresh is None or value is None or record is None or record.holder or fresh.list_id != card.list_id:
            return None
        phase = record.stage
        waiting = workflow.approval_waiting(record, phase)
        if waiting is None or not _ticked(fresh, waiting[0]):
            return None
        if phase == "impl":
            _write(project, self.actor, value, record.evolve(plan={**(record.plan or {}), "revised_approved": True}))
            return "revised_plan_approved"
        progress = analysis.Progress.from_dict(record.analysis)
        artifact = progress.step[len("approve_"):]
        result = analysis.on_tick(progress, artifact, options(project, fresh))
        if isinstance(result, analysis.Complete):
            moved = complete_analysis(project, self.actor, fresh, value, record, result.progress, found)
            return "analysis_complete" + (" moved" if moved else "")
        if isinstance(result, analysis.Advance):
            _write(project, self.actor, value, record.evolve(analysis=result.progress.to_dict()))
            return f"approved:{artifact}"
        return None

    # ------------------------------------------------------------------ completions waiting (WT§7.5)

    def completions(self) -> list[Card]:
        return [card for card in self._cards("analysis")
                if (record := self.records.get(card.id)) is not None and not record.holder
                and record.stage == "analysis" and (record.analysis or {}).get("step") == analysis.COMPLETE]

    def _completions(self, card: Card, found: Optional[Dependencies]) -> Optional[str]:
        project = self.project
        fresh, value, record = _live(project, card.id)
        if fresh is None or value is None or record is None or record.holder or fresh.list_id != card.list_id \
                or (record.analysis or {}).get("step") != analysis.COMPLETE:
            return None
        if found is None or not found.still(fresh, record) or not found.status.ok:
            return None
        cards.transition(project, self.actor, fresh, value, record.evolve(stage="impl", **RELEASED), None,
                         "analysis-complete")
        return "completion_moved"
