"""kankan's labels on cards, added and removed one at a time with recorded causes (spec §14.1)."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Iterable, Mapping

from kankan.boardreader import LIVE
from kankan import clock
from kankan.errors import KankanError
from kankan.seatstate import SeatState, update_state
from kankan.trello import Card, Label

if TYPE_CHECKING:
    from kankan.project import Project

RESUME_PREFIX = "Resume "


def _mention(project: Project, card_id: str) -> str:
    from kankan import notify
    return notify.mention(project, card_id)


def set_label(project: Project, card_id: str, label_id: str, cause: str, seat: str | None,
              comment: str | None = None, op_id: str | None = None, mention: bool = True) -> None:
    """Add one label, record why, and optionally comment (with a mention of the configured user)."""
    project.trello.add_label(card_id, label_id)
    if seat:
        def record(state: SeatState) -> None:
            state.label_causes.setdefault(card_id, {})[label_id] = {"cause": cause, "at": clock.iso(clock.now())}
        update_state(project.paths, seat, record)
    if comment:
        text = f"{comment} {_mention(project, card_id)}".rstrip() if mention else comment
        project.trello.add_comment(card_id, text, op_id or f"label-{label_id}-{cause}-{clock.iso(clock.now())}")
    project.log("label_set", card=card_id, label=label_id, cause=cause, seat=seat)


def label_cause(state: SeatState, card_id: str, label_id: str) -> str | None:
    entry = state.label_causes.get(card_id, {}).get(label_id)
    return entry["cause"] if entry else None


def clear_label(project: Project, card_id: str, label_id: str, cause: str | None, seat: str | None) -> bool:
    """Remove one label if kankan set it for ``cause`` (any cause when None); return True if removed."""
    if seat and cause is not None:
        from kankan.seatstate import load_state
        if label_cause(load_state(project.paths, seat), card_id, label_id) != cause:
            return False
    project.trello.remove_label(card_id, label_id)
    if seat:
        def forget(state: SeatState) -> None:
            state.label_causes.get(card_id, {}).pop(label_id, None)
            if not state.label_causes.get(card_id):
                state.label_causes.pop(card_id, None)
        update_state(project.paths, seat, forget)
    project.log("label_cleared", card=card_id, label=label_id, cause=cause, seat=seat)
    return True


def clear_causes(project: Project, seat: str, card_id: str, label_ids: Iterable[str]) -> None:
    """Remove the labels a seat set on a card (seat T§27.4.1: its state, which records why, is about to go); a
    Trello failure is logged. HOLD is never among them: kankan never sets it."""
    for label_id in label_ids:
        try:
            clear_label(project, card_id, label_id, None, seat)
        except KankanError as err:
            project.log("label_failed", card=card_id, error=err.message)


def kankan_label_ids(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None) -> list[str]:
    """kankan's own labels on ``card``: Question, Error and Resume ones (never HOLD)."""
    if board_labels is None:
        board_labels = project.board.snapshot(LIVE).labels
    own = {project.cfg.label_question, project.cfg.label_error}
    result = []
    for label_id in card.label_ids:
        label = board_labels.get(label_id)
        if label_id in own or (label is not None and label.name.startswith(RESUME_PREFIX)):
            result.append(label_id)
    return result


def clear_kankan_labels(project: Project, card: Card, board_labels: Mapping[str, Label] | None = None,
                        seat: str | None = None) -> None:
    """Remove kankan's labels from a card reaching Done; HOLD always stays."""
    for label_id in kankan_label_ids(project, card, board_labels):
        try:
            clear_label(project, card.id, label_id, None, seat)
        except KankanError as err:
            project.log("label_failed", card=card.id, error=err.message)


def resume_label_name(when: datetime) -> str:
    return f"{RESUME_PREFIX}{when.astimezone().strftime('%Y-%m-%d %H:%M')}"


def resume_label(project: Project, when: datetime) -> str:
    """Create or reuse the board label ``Resume YYYY-MM-DD hh:mm`` (server time zone)."""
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
    """Delete Resume labels no card uses or whose time passed more than an hour ago (§14.1)."""
    from datetime import timedelta
    from kankan.config import project_lock
    deleted = []
    with project_lock(project.paths):
        snap = project.board.snapshot(LIVE)
        used = {label_id for card in snap.cards.values() for label_id in card.label_ids}
        now = clock.now()
        for label in snap.labels.values():
            if not label.name.startswith(RESUME_PREFIX):
                continue
            when = resume_time(label.name)
            if when is None:
                continue
            if label.id not in used or now - when > timedelta(hours=1):
                project.trello.delete_label(label.id)
                deleted.append(label.id)
                project.log("resume_label_deleted", label=label.name)
    return deleted
