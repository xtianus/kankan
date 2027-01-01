"""kankan's labels on cards (workflow technical §4.2): added and removed one at a time, never by writing a card's label
list, with the cause of each ``Answer needed`` or ``Error`` recorded in the setter's state; the labels removed when a
card reaches ``Done``; ``Resume`` labels and their collection; which labels kankan composes and which are obsolete
(phase-labels T§1, T§4).

The setter's state is an instance's state for an instance and ``dispatcher.state.json`` for the dispatcher (workflow
T§4.2), which other modules own: they pass it as a ``CauseStore``, and may build one on the ``label_causes`` mapping of
their state with ``note_cause``, ``cause_in`` and ``drop_cause``."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Collection, Iterable, Mapping, MutableMapping, Protocol

from kankan import adapters, clock, inspector, model_catalog, notify
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.trello import Card, Label, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

RESUME_PREFIX = "Resume "
IMPL_LABEL_PREFIX = "impl: "
# phase -> the prefix of its agent type label (phase-labels T§1); ``integration:`` would name a branch
AGENT_LABEL_PREFIXES = {"analysis": "analysis: ", "impl": IMPL_LABEL_PREFIX, "review": "review: ",
                        "integration": "integ: "}
REVIEW_OVERFLOW = "Review overflow"

# ``label_causes`` of a state: card ID -> label ID -> {"cause": ..., "at": ...}
Causes = MutableMapping[str, Any]


class CauseStore(Protocol):
    """Why the setter set a label on a card (workflow T§4.2 ``label_causes``), kept in the setter's state."""

    def record_cause(self, card_id: str, label_id: str, cause: str,
                     details: Mapping[str, str] | None = None) -> None: ...

    def cause(self, card_id: str, label_id: str) -> str | None: ...

    def forget_cause(self, card_id: str, label_id: str) -> None: ...


def note_cause(causes: Causes, card_id: str, label_id: str, cause: str,
               details: Mapping[str, str] | None = None) -> None:
    causes.setdefault(card_id, {})[label_id] = {**(details or {}), "cause": cause, "at": clock.iso(clock.now())}


def cause_in(causes: Mapping[str, Any], card_id: str, label_id: str) -> str | None:
    entry = causes.get(card_id, {}).get(label_id)
    return entry["cause"] if isinstance(entry, dict) else None


def drop_cause(causes: Causes, card_id: str, label_id: str) -> None:
    causes.get(card_id, {}).pop(label_id, None)
    if not causes.get(card_id):
        causes.pop(card_id, None)


def set_label(project: Project, card_id: str, label_id: str, cause: str, store: CauseStore | None,
              comment: str | None = None, op_id: str | None = None,
              attribution: inspector.Attribution | None = None, details: Mapping[str, str] | None = None,
              *, mention: bool = True) -> None:
    """Add one label, record why in ``store`` (the setter's state), and optionally comment, once per ``op_id``.
    The comment is a notifying one (card-members T§3): it gets the card's mention, unless the caller passes
    ``mention=False`` because its text has it already.
    ``details`` is persisted with the cause.

    A workflow ``Error`` passes its failure-time ``attribution``: with ``inspector_enabled`` on, the write may open an
    Inspector occurrence (inspector T§1)."""
    if label_id == project.cfg.labels.get("error") and attribution is not None:
        inspector.write_error(project, card_id, cause, attribution, lambda: project.trello.add_label(card_id, label_id))
    else:
        project.trello.add_label(card_id, label_id)
    if store is not None:
        store.record_cause(card_id, label_id, cause, details)
    if comment:
        plain = comment
        # a function: a comment already posted does not pay for its mention
        text = (lambda: notify.with_mention(project, card_id, plain, notify.COMMENT_ROOM)) if mention else plain
        project.trello.comment_once(card_id, text, op_id or f"label-{label_id}-{cause}-{clock.iso(clock.now())}")
    project.log("label_set", card=card_id, label=label_id, cause=cause)


def clear_label(project: Project, card_id: str, label_id: str, cause: str | None, store: CauseStore | None) -> bool:
    """Remove one label if ``store`` records that it was set for ``cause`` (any cause, or no store, when ``cause`` is
    None); return True if removed. A label the user set has no recorded cause and stays (workflow T§4.2)."""
    if store is not None and cause is not None and store.cause(card_id, label_id) != cause:
        return False
    is_error = label_id == project.cfg.labels.get("error")
    open_occurrence = inspector.open_occurrence(project, card_id) if is_error else None  # before the removal
    project.trello.remove_label(card_id, label_id)
    if store is not None:
        store.forget_cause(card_id, label_id)
    if is_error:
        inspector.end_on_removal(project, card_id, open_occurrence)
    project.log("label_cleared", card=card_id, label=label_id, cause=cause)
    return True


def agent_label_name(phase: str, agent_type: str) -> str:
    """The name of the label showing the agent type of a phase (phase-labels T§1), such as ``review: <type>``."""
    return f"{AGENT_LABEL_PREFIXES[phase]}{agent_type}"


def implementer_label_name(agent_type: str) -> str:
    """The name of the implementer label of an agent type (workflow T§8.1): ``impl: <type>``."""
    return agent_label_name("impl", agent_type)


def implementer_label_type(name: str) -> str | None:
    """The agent type a label name may stand for (workflow T§8.1): the text after ``impl: `` (stripped), or the whole
    name for a bare type label set by an earlier version; None for an empty text. The caller still validates the
    result as an agent type."""
    text = name[len(IMPL_LABEL_PREFIX):].strip() if name.startswith(IMPL_LABEL_PREFIX) else name
    return text or None


def find_or_create_label(project: Project, name: str, color: str | None, snapshot: Snapshot | None = None) -> str:
    """The ID of the board label named exactly ``name`` (whatever its colour), created with ``color`` when absent."""
    snap = snapshot if snapshot is not None else project.board.snapshot(LIVE)
    for label in snap.labels.values():
        if label.name == name:
            return label.id
    return project.trello.create_label(project.cfg.board_id, name, color).id


def add_review_overflow(project: Project, card_id: str) -> None:
    """Add the red ``Review overflow`` label (workflow T§4.2) to a card whose review cycle reached its maximum, found
    or created by exact name, once: a card that has it keeps it. kankan never removes it."""
    label_id = find_or_create_label(project, REVIEW_OVERFLOW, "red")
    card = project.board.card(card_id, LIVE)
    if card is not None and label_id in card.label_ids:
        return
    project.trello.add_label(card_id, label_id)
    project.log("label_set", card=card_id, label=label_id, cause="review_overflow")


def kankan_label_ids(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None) -> list[str]:
    """The labels of ``card`` that kankan removes when it reaches ``Done`` (workflow T§4.2): ``Answer needed``,
    ``Error`` and ``Resume`` labels; never ``HOLD``, ``question``, ``integration:``, ``Review overflow`` or implementer
    labels."""
    if board_labels is None:
        board_labels = project.board.snapshot(LIVE).labels
    own = {project.cfg.labels["answer_needed"], project.cfg.labels["error"]}
    result = []
    for label_id in card.label_ids:
        label = board_labels.get(label_id)
        if label_id in own or (label is not None and resume_time(label.name) is not None):
            result.append(label_id)
    return result


def clear_kankan_labels(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None,
                        store: CauseStore | None = None) -> None:
    """Remove kankan's labels from a card reaching ``Done``, whatever their cause; a Trello failure is logged."""
    for label_id in kankan_label_ids(project, card, board_labels):
        try:
            clear_label(project, card.id, label_id, None, store)
        except KankanError as err:
            project.log("label_failed", card=card.id, error=err.message)


def reset_label_ids(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None, *,
                    include_exempt: bool = False) -> list[str]:
    """The label IDs on ``card`` that normalization reset removes (normalization-reset T§3, T§4): kankan's fixed
    labels (excluding ``hold`` and ``question`` unless ``include_exempt`` is true), ``Resume`` labels,
    ``Review overflow``, agent type labels of any phase (including legacy bare implementer types) and
    ``integration:`` labels. When ``include_exempt`` is true and ``hold`` is present, ``hold`` is placed last."""
    from kankan import ibranches

    if board_labels is None:
        board_labels = project.board.snapshot(LIVE).labels
    harnesses = adapters.adapter_types(project.main_checkout, installed_only=False)
    own = set(project.cfg.labels.values())
    hold_id = project.cfg.labels.get("hold")
    exempt = {hold_id, project.cfg.labels.get("question")} - {None}
    seen: set[str] = set()
    result: list[str] = []
    for label_id in card.label_ids:
        if label_id in seen:
            continue
        seen.add(label_id)
        if label_id in own:
            if include_exempt or label_id not in exempt:
                result.append(label_id)
            continue
        label = board_labels.get(label_id)
        if label is not None and (
            resume_time(label.name) is not None
            or label.name == REVIEW_OVERFLOW
            or is_agent_label(label.name, harnesses)
            or ibranches.is_integration_label(label.name)
        ):
            result.append(label_id)
    if hold_id is not None and hold_id in result:
        result = [label_id for label_id in result if label_id != hold_id] + [hold_id]
    return result


def clear_reset_labels(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None,
                       store: CauseStore | None = None, *, include_exempt: bool = False,
                       label_ids: Iterable[str] | None = None) -> list[str]:
    """Remove normalization-reset labels from ``card`` only (never deleting board label definitions), propagating
    ``KankanError`` so callers do not advance past a failed removal. Uses ``label_ids`` when supplied, else
    ``reset_label_ids``. Keeps ``hold`` last when it is among the targets. Returns the removed label IDs."""
    targets = list(dict.fromkeys(
        label_ids if label_ids is not None else reset_label_ids(project, card, board_labels,
                                                                include_exempt=include_exempt)))
    hold_id = project.cfg.labels.get("hold")
    if hold_id is not None and hold_id in targets:
        targets = [label_id for label_id in targets if label_id != hold_id] + [hold_id]
    for label_id in targets:
        clear_label(project, card.id, label_id, None, store)
    return targets


def clear_causes(project: Project, store: CauseStore, card_id: str, label_ids: Iterable[str]) -> None:
    """Remove the labels a setter set on a card when its state, which records why, is about to go; a Trello failure is
    logged. ``HOLD`` is never among them: kankan sets it only when it normalizes a card."""
    for label_id in label_ids:
        try:
            clear_label(project, card_id, label_id, None, store)
        except KankanError as err:
            project.log("label_failed", card=card_id, error=err.message)


def resume_label_name(when: datetime) -> str:
    return f"{RESUME_PREFIX}{when.astimezone().strftime('%Y-%m-%d %H:%M')}"


def resume_label(project: Project, when: datetime) -> str:
    """Create or reuse the board label ``Resume YYYY-MM-DD hh:mm`` (local time), found by exact name."""
    name = resume_label_name(when)
    snap = project.board.snapshot(LIVE)
    for label in snap.labels.values():
        if label.name == name:
            return label.id
    return project.trello.create_label(project.cfg.board_id, name, "orange").id


def resume_time(name: str) -> datetime | None:
    """The local time of a label named exactly like ``resume_label_name`` writes it, else None.

    Strict: the literal ``Resume `` prefix and a suffix that formats back to itself (``Resume 2026-1-2 3:04`` and
    ``Resume hiring`` are not kankan's).
    """
    if not isinstance(name, str) or not name.startswith(RESUME_PREFIX):
        return None
    suffix = name[len(RESUME_PREFIX):]
    try:
        parsed = datetime.strptime(suffix, "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    return parsed.astimezone() if parsed.strftime("%Y-%m-%d %H:%M") == suffix else None


def gc_resume_labels(project: Project) -> list[str]:
    """Delete the ``Resume`` labels carried by no card or whose time is more than an hour past, unless a card outside
    kankan's lists carries it (workflow T§4.2): the user may use it there. Returns the deleted label IDs.

    The board is read before the project lock, which is held only for the deletions (workflow T§3.4)."""
    deleted = []
    snap = project.board.snapshot(LIVE)
    workflow_lists = set(project.cfg.lists.values())
    used: set[str] = set()
    kept: set[str] = set()
    for card in snap.cards.values():
        used.update(card.label_ids)
        if card.list_id not in workflow_lists:
            kept.update(card.label_ids)
    now = clock.now()
    doomed = []
    for label in snap.labels.values():
        when = resume_time(label.name)
        if when is None or label.id in kept:
            continue
        if label.id not in used or now - when > timedelta(hours=1):
            doomed.append(label)
    with project_lock(project.paths):
        for label in doomed:
            project.trello.delete_label(label.id)
            deleted.append(label.id)
            project.log("resume_label_deleted", label=label.name)
    return deleted


# The harnesses and efforts kankan shipped up to version 0.2.72, the last to set implementer labels without the prefix.
BARE_TYPE_HARNESSES = ("claude", "codex")
BARE_TYPE_EFFORTS = ("ultra", "max", "xhigh", "high", "medium", "low")


def is_agent_label(name: str, harnesses: Collection[str], phase: str | None = None) -> bool:
    """Whether ``name`` is an agent type label (phase-labels T§1), of ``phase`` when given: a phase's prefix and a type
    with a harness of ``harnesses``, or the bare type an earlier version set as the implementer label
    (``BARE_TYPE_HARNESSES`` only)."""
    prefixes = AGENT_LABEL_PREFIXES.values() if phase is None else (AGENT_LABEL_PREFIXES[phase],)
    prefix = next((prefix for prefix in prefixes if name.startswith(prefix)), None)
    if prefix is None and phase not in (None, "impl"):
        return False
    found = model_catalog.TYPE_PATTERN.fullmatch(name[len(prefix or ""):])
    if found is None:
        return False
    harness, model, effort = found.groups()
    if harness not in harnesses:
        return False
    if prefix is not None:
        return True
    # stricter for a bare name: ``claude-code-review`` and ``devin-swe21-high`` are the user's
    if harness not in BARE_TYPE_HARNESSES:
        return False
    parts = model_catalog.MODEL_PARTS.fullmatch(model)
    return parts is not None and bool(parts.group(2)) and effort in BARE_TYPE_EFFORTS


def is_dynamic(name: str, harnesses: Collection[str]) -> bool:
    """Whether ``name`` is a label kankan composes (obsolete-labels T§1): a ``Resume`` label or an agent type label."""
    return resume_time(name) is not None or is_agent_label(name, harnesses)


def obsolete_labels(project: Project) -> list[Label]:
    """The dynamic labels no unarchived card of an unarchived list carries, sorted by name (phase-labels T§4); the
    labels of ``config.json`` never. A card whose list is not in the snapshot counts as unarchived."""
    harnesses = adapters.adapter_types(project.main_checkout, installed_only=False)
    fixed = set(project.cfg.labels.values())
    snap = project.board.snapshot(LIVE)
    archived = {lst.id for lst in snap.lists.values() if lst.closed}
    used = {label_id for card in snap.cards.values() if not card.closed and card.list_id not in archived
            for label_id in card.label_ids}
    return sorted((label for label in snap.labels.values()
                   if label.id not in used and label.id not in fixed and is_dynamic(label.name, harnesses)),
                  key=lambda label: label.name)
