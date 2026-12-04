"""A seat's launcher running a different kankan than the installed one, reported on the seat's card (stuckseat F§2,
T§1.1). Two detectors share ``report``: an agent command refused for running different code than its launcher, and a
launcher finding that the package on disk changed since it started."""

from __future__ import annotations

from typing import Any, Dict, Optional

from kankan import build, labels, messages, notify
from kankan.boardreader import LIVE
from kankan.errors import KankanError
from kankan.project import Project
from kankan.seatstate import SeatState, load_state, update_state

CAUSE = "code_mismatch"


def installed_identity() -> Optional[Dict[str, str]]:
    """The identity of the kankan installed at ``build.PACKAGE`` as it is on disk now; None while it cannot be read
    (an upgrade replacing the files)."""
    try:
        version = (build.PACKAGE / "VERSION").read_text(encoding="ascii").strip()
        return {"code": build.disk_code_id(), "version": version, "package": str(build.PACKAGE)}
    except OSError:
        return None


def _side(info: Dict[str, Any], other: Dict[str, Any]) -> str:
    version = str(info.get("version") or "?")
    return f"{version} (code {info.get('code')})" if version == other.get("version") else version


def _key(launcher: Dict[str, Any], installed: Dict[str, Any]) -> str:
    return f"{launcher.get('code')}:{installed.get('code')}"


def reported(state: SeatState, card_id: str, error_label: str, launcher: Dict[str, Any],
             installed: Dict[str, Any]) -> bool:
    entry = state.label_causes.get(card_id, {}).get(error_label) or {}
    return entry.get("cause") == CAUSE and entry.get("codes") == _key(launcher, installed)


def report(project: Project, seat: str, launcher: Dict[str, Any], installed: Dict[str, Any]) -> bool:
    """Put ``Error`` and one comment on the card ``seat`` holds, once per pair of codes and card; False only when a
    Trello error left it unreported (to retry). Nothing else changes (claim, ref, branch, worktree). Trello errors are logged, never raised."""
    log = project.log
    versions = {"launcher": launcher.get("version"), "installed": installed.get("version")}
    state = load_state(project.paths, seat)
    card_id = (state.task or {}).get("card")
    if not card_id:
        log("code_mismatch", seat=seat, card=None, **versions)
        return True
    error = project.cfg.label_error
    if reported(state, card_id, error, launcher, installed):
        return True
    key = _key(launcher, installed)
    op_id = f"code-mismatch-{seat}-{key.replace(':', '-')}"
    text = messages.CODE_MISMATCH_CARD.format(seat=seat, launcher=_side(launcher, installed),
                                              installed=_side(installed, launcher))
    try:
        card = project.board.card(card_id, LIVE)
        if card is None:
            log("code_mismatch", seat=seat, card=card_id, **versions)
            return True
        if error in card.label_ids:
            project.trello.comment_once(card_id, f"{text} {notify.mention(project, card_id)}".rstrip(), op_id)
        else:
            labels.set_label(project, card_id, error, CAUSE, seat, comment=text, op_id=op_id)

            def record(current: SeatState) -> None:
                entry = current.label_causes.get(card_id, {}).get(error)
                if entry is not None and entry.get("cause") == CAUSE:
                    entry["codes"] = key
            update_state(project.paths, seat, record)
    except KankanError as err:
        log("code_mismatch_report_failed", seat=seat, card=card_id, error=err.message)
        return False
    log("code_mismatch_reported", seat=seat, card=card_id, **versions)
    return True


def clear(project: Project, seat: str) -> None:
    """Remove the ``Error`` this seat set for a mismatch: called by a launcher whose agent started (T§1.3)."""
    log = project.log
    state = load_state(project.paths, seat)
    for card_id, causes in list(state.label_causes.items()):
        if (causes.get(project.cfg.label_error) or {}).get("cause") == CAUSE:
            try:
                labels.clear_label(project, card_id, project.cfg.label_error, CAUSE, seat)
            except KankanError as err:
                log("label_failed", error=err.message)
