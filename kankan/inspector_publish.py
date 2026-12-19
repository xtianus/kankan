"""Publication of an Inspector's fix card (inspector technical §3, §4): the card's text, the cap of open fix cards, the
single-attempt create with its recovery, the screen attachment, the Workflow items of a card created in Analysis, the
readiness gate, the link on the source card and the comments of terminal outcomes without a fix card.

Everything here is driven by the dispatcher step (``inspector_dispatch``): it checks the guards before a create (the
source still eligible, no ``HOLD``, an open destination) and calls ``advance``, which re-checks the cap under the
project lock. The state of a publication lives in the journal (``inspectorstate``); only what does not fit there is
kept in ``fixcards.json`` beside it: per fix card its starting list, whether it left that list (``departed``, durable)
and the card's last seen activity, which says when its move history must be read again.

``ValueError`` is raised, before anything changed, for a result that cannot be shown on a card."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from kankan import cardadd, cardsections, cardsections_feedback, checklists, clock, inspector, inspectorstate, notify
from kankan.boardreader import LIVE
from kankan.config import atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.inspectorstate import (CREATE_CREATED, CREATE_NONE, CREATE_PREPARED, CREATE_SENDING, CREATE_UNCERTAIN,
                                   FAILED, INCONCLUSIVE, PUBLISHED, PUBLISHING, READY, UNATTRIBUTED, Journal,
                                   Occurrence, Publication)
from kankan.project import Project
from kankan.trello import MALFORMED_RESPONSE, Card, Snapshot, TList, upload_matches

CAP = 10  # open fix cards still in their starting list (inspector F§3)
EVIDENCE_MAX_BYTES = 256 * 1024  # the attached screen
TITLE_MAX = 200
# the longest prose of each report field on a card; with the fixed text they leave room for the evidence in Trello's
# 16384 characters
FIELD_MAX = {"symptom": 2500, "cause": 3000, "prompt": 3500, "verification": 3000, "evidence": 4000, "detail": 1200}
ANALYSIS_ITEMS = ("automatically approve functional specifications", "skip analysis phase")
RETRY_SECONDS = 300.0  # after a definite refusal of the board, the same write is not tried again sooner
MARKER_FILE = "fixcards.json"

_HISTORY_CHECKED: set[tuple[str, str]] = set()
_RETRY_AT: dict[str, float] = {}  # (kind, occurrence) -> monotonic time of the next try
_LIMIT = cardsections.DESCRIPTION_LIMIT


# ------------------------------------------------------------------------------------------ small helpers

def attachment_name(occ_id: str) -> str:
    """The deterministic file name of an occurrence's screen attachment (independent of the attempt)."""
    return f"inspector-screen-{occ_id}.txt"


def _inside(folder: Path, name: str) -> Optional[Path]:
    """``folder/name`` when it stays inside ``folder`` (the journal's relative names are not trusted blindly)."""
    path = (folder / name).resolve()
    return path if path.is_relative_to(folder.resolve()) else None


def _read_text(path: Optional[Path]) -> Optional[str]:
    if path is None:
        return None
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _change(paths: Any, occ_id: str, fn: Callable[[Occurrence], None]) -> None:
    def apply(journal: Journal) -> None:
        occ = journal.occurrences.get(occ_id)
        if occ is not None:
            fn(occ)
    inspectorstate.update(paths, apply)


def _wait(project: Project, occ_id: str, reason: str) -> str:
    """Record why the publication does not go on now; the reason is also the return value of ``advance``."""
    def apply(occ: Occurrence) -> None:
        occ.wait = reason
    _change(project.paths, occ_id, apply)
    return reason


def _later(kind: str, occ_id: str) -> bool:
    return clock.monotonic() < _RETRY_AT.get(f"{kind}:{occ_id}", 0.0)


def _back_off(kind: str, occ_id: str) -> None:
    _RETRY_AT[f"{kind}:{occ_id}"] = clock.monotonic() + RETRY_SECONDS


def _definite(err: KankanError) -> bool:
    """The board answered with a refusal: a 4xx (but 429, which the client retries) or a configuration refusal; any
    other failure leaves a write's outcome unknown."""
    if err.status == Status.CONFIG_ERROR:
        return True
    return err.status == Status.TRELLO_ERROR and not (err.data or {}).get(MALFORMED_RESPONSE) \
        and isinstance((err.data or {}).get("status"), int) and 400 <= (err.data or {})["status"] < 500 \
        and (err.data or {})["status"] != 429


def _now_text() -> str:
    return clock.now().isoformat(timespec="milliseconds")


# --------------------------------------------------------------------------------------- text of the card

_RISKY_LINE = re.compile(r"^( {0,3}(#|`{3}|~{3})|\s*kankan)", re.IGNORECASE)


def _plain(text: str, limit: int, secrets: list[str]) -> str:
    """Task text from a report field: redacted, bounded and unable to act as markup of kankan. A line that opens a
    heading, a fence or a ``kankan`` marker (agent headings, merge requests) gets a backslash in front."""
    text = inspector.redact(text, secrets).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + " … (shortened)"
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    return "\n".join("\\" + line if _RISKY_LINE.match(line) else line for line in lines)


def _quoted(text: str, limit: int, secrets: list[str]) -> str:
    """A report field as a quotation: every line behind ``> ``, so no line of it is a heading, a fence or a marker."""
    text = inspector.redact(text, secrets).strip()
    if len(text) > limit:
        text = text[:limit].rstrip() + " … (shortened)"
    return "\n".join("> " + line if line else ">" for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"))


def _field(result: dict[str, Any], name: str, *, optional: bool = False) -> str:
    value = result.get(name)
    if value is None and optional:
        return ""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"the report has no {name}")
    return value


def _title(project: Project, result: dict[str, Any], secrets: list[str]) -> str:
    title = " ".join(inspector.redact(_field(result, "title"), secrets).split())
    if not title:
        raise ValueError("the report has an empty title")
    if len(title) > TITLE_MAX:
        title = title[:TITLE_MAX - 1].rstrip() + "…"
    try:
        cardadd.check_title(project, title, TList(id="", name="", closed=False, pos=0.0))
    except KankanError as err:
        raise ValueError(err.message) from err
    return title


def render(project: Project, occ: Occurrence, result: dict[str, Any], source: Card) -> tuple[str, str]:
    """The title and description of the fix card for an actionable ``result`` (inspector T§3).

    The description links the source card, gives the symptom with the phase and conditions, the cause, the evidence
    as a quotation, the requested fix (naming who must act when it is not the project's agents), the verification and
    the way to reproduce, says which screen is attached, and ends with the occurrence marker. Every report field is
    redacted again, bounded and neutralized; the description is checked by the agent-heading parser and must carry no
    section. ``ValueError`` when the result cannot be shown."""
    if result.get("verdict") != "actionable":
        raise ValueError("the report is not an actionable diagnosis")
    secrets = inspector.known_secrets(project)
    title = _title(project, result, secrets)
    symptom = _plain(_field(result, "symptom"), FIELD_MAX["symptom"], secrets)
    cause = _plain(_field(result, "cause"), FIELD_MAX["cause"], secrets)
    prompt = _plain(_field(result, "prompt"), FIELD_MAX["prompt"], secrets)
    verification = _plain(_field(result, "verification"), FIELD_MAX["verification"], secrets)
    evidence = _quoted(_field(result, "evidence"), FIELD_MAX["evidence"], secrets)
    responsible = result.get("responsible")
    who = _plain(responsible, 500, secrets) if isinstance(responsible, str) and responsible.strip() else ""
    agent = occ.agent_type if occ.agent_type and occ.agent_type != inspectorstate.UNKNOWN_AGENT else "none"
    seen = f"Seen in phase `{occ.phase or 'unknown'}`, error cause `{occ.cause}`, failed agent type `{agent}`."
    shown = screen_evidence(project, occ)
    screen = shown[1] if shown is not None else "no screen capture is available yet"
    parts = [
        f"Fix requested by the kankan Inspector for the error of {source.url}",
        f"## Symptom\n\n{symptom}\n\n{seen}",
        f"## Diagnosed cause\n\n{cause}",
        f"## Evidence\n\n{evidence}\n\nAttached as `{attachment_name(occ.id)}`: {screen}.",
        "## Requested fix\n\n" + prompt + (f"\n\nWho can act: {who}" if who else ""),
        f"## How to verify\n\n{verification}",
        f"`{inspector.marker(occ.id)}`",
    ]
    description = "\n\n".join(parts) + "\n"
    if len(description) > _LIMIT:
        excess = len(description) - _LIMIT
        evidence_limit = max(0, min(len(_field(result, "evidence")), FIELD_MAX["evidence"]) - excess - 30)
        parts[3] = f"## Evidence\n\n{_quoted(_field(result, 'evidence'), evidence_limit, secrets)}\n\nAttached as `{attachment_name(occ.id)}`: {screen}."
        description = "\n\n".join(parts) + "\n"
        if len(description) > _LIMIT:
            raise ValueError(f"the description has {len(description)} characters; the board takes {_LIMIT}")
    try:
        cardadd.check_content(title, description)
    except KankanError as err:
        raise ValueError(err.message) from err
    harnesses, types = cardsections_feedback.targets(project)
    parsed = cardsections.parse(description, harnesses, types, cardsections_feedback.named(project))
    if parsed.sections or not parsed.valid:
        raise ValueError("the description would carry agent headings")
    return title, description


def _result(project: Project, occ: Occurrence) -> dict[str, Any]:
    """The Inspector's validated result of the occurrence."""
    folder = inspectorstate.occurrence_dir(project.paths, occ.id)
    names = [occ.result_file] if occ.result_file else []
    if occ.attempt is not None:
        names.append(f"{occ.attempt.id}/result.json")
    for name in names:
        text = _read_text(_inside(folder, name))
        if text is None:
            continue
        try:
            data = json.loads(text)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    raise ValueError("the Inspector's result is missing")


def screen_evidence(project: Project, occ: Occurrence) -> Optional[tuple[str, str]]:
    """``(text, label)`` of the screen to attach: the failed agent's redacted screen, else the transcript of the
    Inspector's own run introduced as such, with the reason the agent's screen is absent. None when neither exists
    (the publication waits). The text is redacted again and bounded."""
    folder = inspectorstate.occurrence_dir(project.paths, occ.id)
    secrets = inspector.known_secrets(project)
    text = _read_text(_inside(folder, occ.screen_file)) if occ.screen_file else None
    if text is not None and text.strip():
        label = "the failed agent's screen when the error was recorded"
    else:
        text = _read_text(_inside(folder, f"{occ.attempt.id}/transcript.txt")) if occ.attempt is not None else None
        if text is None or not text.strip():
            return None
        reason = occ.screen_missing or "no screen of the failed agent was captured"
        label = f"the Inspector's screen from its investigation (the failed agent's screen is absent: {reason})"
    prefix = f"{label}\n\n"
    available = max(0, EVIDENCE_MAX_BYTES - len(prefix.encode("utf-8")) - 1)
    body = inspector.bounded(inspector.redact(text, secrets), available)
    return f"{prefix}{body}\n", label


# ------------------------------------------------------------------------- fix cards and the cap (T§3)

def destination(project: Project, snapshot: Snapshot) -> Optional[tuple[str, str]]:
    """``(list key, list ID)`` a fix card goes to now: the configured Normalization list when normalization is on,
    otherwise Analysis; None while that list is not open."""
    key = "normalization" if project.cfg.normalization else "analysis"
    list_id = project.cfg.lists.get(key)
    found = snapshot.lists.get(list_id) if list_id else None
    return (key, list_id) if found is not None and not found.closed and list_id else None


def _fix_lock(paths: Any) -> Any:
    return file_lock(inspectorstate.root(paths) / "fixcards.lock", timeout=30, what="Inspector fix card lock")


def _load_side(paths: Any) -> dict[str, dict[str, Any]]:
    data = read_json(inspectorstate.root(paths) / MARKER_FILE, {})
    cards = data.get("cards") if isinstance(data, dict) else None
    if not isinstance(cards, dict) or not all(isinstance(v, dict) for v in cards.values()):
        if data:
            raise ValueError("the fix card file is malformed")
        return {}
    return {str(k): dict(v) for k, v in cards.items()}


def _update_side(paths: Any, fn: Callable[[dict[str, dict[str, Any]]], None]) -> None:
    folder = inspectorstate.root(paths)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _fix_lock(paths):
        cards = _load_side(paths)
        fn(cards)
        atomic_write_json(folder / MARKER_FILE, {"version": 1, "cards": cards})


def _new_entry(occ_id: str, list_id: str, list_key: str) -> dict[str, Any]:
    return {"occ": occ_id, "list_id": list_id, "list_key": list_key, "departed": False, "activity": None}


def _track(paths: Any, card_id: str, occ_id: str, list_id: str, list_key: str) -> None:
    def apply(cards: dict[str, dict[str, Any]]) -> None:
        cards.setdefault(card_id, _new_entry(occ_id, list_id, list_key))
    _update_side(paths, apply)


def _mark(paths: Any, card_id: str, entry: dict[str, Any], **fields: Any) -> None:
    """Change fields of a fix card's entry, writing the entry first when only the journal knew the card."""
    def apply(cards: dict[str, dict[str, Any]]) -> None:
        cards.setdefault(card_id, dict(entry)).update(fields)
    _update_side(paths, apply)


def _tracked(paths: Any, journal: Journal) -> dict[str, dict[str, Any]]:
    """Every fix card with a known ID: the file's entries plus any card of the journal not written there yet."""
    cards = _load_side(paths)
    for occ in journal.occurrences.values():
        pub = occ.publication
        if pub is not None and pub.card_id and pub.card_id not in cards:
            cards[pub.card_id] = _new_entry(occ.id, pub.list_id, pub.list_key)
    return cards


def _left_start(action: Any, list_id: str) -> bool:
    before = action.data.get("listBefore") if isinstance(action.data, dict) else None
    after = action.data.get("listAfter") if isinstance(action.data, dict) else None
    return isinstance(before, dict) and isinstance(after, dict) and before.get("id") == list_id \
        and after.get("id") != list_id


def count_open(project: Project, snapshot: Snapshot) -> Optional[int]:
    """The open fix cards still in their starting list, across both possible destinations, plus the creations whose
    outcome is unknown (a reserved slot each); None when it cannot be established (unreadable card or history).

    A card seen in another list, archived or deleted is out for good (its departure is persisted); a card whose
    activity changed since it was last looked at has its whole list-move history read, so one that left and came back
    between two polls is out as well."""
    try:
        return _count(project, snapshot)
    except (KankanError, OSError, ValueError, KeyError, TypeError) as err:
        project.log("inspector_count_unknown", error=err.message if isinstance(err, KankanError) else str(err))
        return None


def _count(project: Project, snapshot: Snapshot) -> int:
    paths = project.paths
    if not inspectorstate.exists(paths):
        return 0
    journal = inspectorstate.load(paths)
    count = sum(1 for occ in journal.occurrences.values()
                if occ.publication is not None and occ.publication.card_id is None
                and occ.publication.create in (CREATE_SENDING, CREATE_UNCERTAIN))
    for card_id, entry in _tracked(paths, journal).items():
        if entry.get("departed"):
            continue
        card: Optional[Card] = snapshot.cards.get(card_id)
        if card is None:
            card = project.board.card(card_id, LIVE)  # deleted: None; archived: closed
        if card is None or card.closed or card.list_id != entry["list_id"]:  # deleted, archived or moved: out for good
            _mark(paths, card_id, entry, departed=True)
            continue
        history_key = (str(inspectorstate.root(paths)), card_id)
        if history_key not in _HISTORY_CHECKED or entry.get("activity") != card.last_activity:
            left = any(_left_start(action, str(entry["list_id"]))
                       for action in project.board.list_move_history(card_id))
            _mark(paths, card_id, entry, activity=card.last_activity, **({"departed": True} if left else {}))
            _HISTORY_CHECKED.add(history_key)
            if left:
                continue
        count += 1
    return count


def gated(project: Project, card: Card) -> bool:
    """True while ``card`` is an Inspector fix card that is not released yet, or carries the marker of a creation
    whose card ID is not recorded: dispatch, fast-poll and normalization must leave it alone (inspector T§3). A
    journal read, no board call; an unreadable journal gates marked cards in starting lists."""
    try:
        try:
            inspectorstate.path(project.paths).stat()
        except FileNotFoundError:
            return False
        journal = inspectorstate.load(project.paths)
    except (KankanError, OSError) as err:
        project.log("inspector_bookkeeping_failed", card=card.id, error=str(err))
        return (card.list_id in {project.cfg.lists.get("normalization"), project.cfg.lists.get("analysis")}
                and re.search(re.escape(inspector.MARKER_PREFIX) + r"[A-Za-z0-9_-]+", card.desc or "") is not None)
    occ_id = journal.fix_cards.get(card.id)
    if occ_id is not None:
        occ = journal.occurrences.get(occ_id)
        pub = occ.publication if occ is not None else None
        return pub is not None and not pub.released
    return any(marker in (card.desc or "") for marker in journal.markers())


# --------------------------------------------------------------------------------- the publication (T§3)

def advance(project: Project, occ_id: str, source: Optional[Card]) -> str:
    """Drive one occurrence's publication as far as it goes now and return its state, or why it waits.

    Before a card exists: the intent is journaled, the cap is checked under the project lock, ``sending`` is
    journaled right before the single create, and a crash in between leaves the creation ``uncertain``, never sent
    twice. Once a card exists its ID is journaled at once, then the screen attachment, the Workflow items (a card in
    Analysis), the release of the gate and the link on the source card follow, each re-checked on a replay."""
    journal = inspectorstate.load(project.paths)
    occ = journal.occurrences.get(occ_id)
    if occ is None:
        return "unknown occurrence"
    pub = occ.publication
    if pub is None or pub.create in (CREATE_NONE, CREATE_PREPARED):
        if occ.terminal():
            return occ.state
        return _create(project, occ, source)
    if pub.create in (CREATE_SENDING, CREATE_UNCERTAIN):
        if reconcile(project, occ_id) != CREATE_CREATED:
            current = inspectorstate.load(project.paths).occurrences.get(occ_id)
            return (current.wait if current is not None else None) or CREATE_UNCERTAIN
    return _finish(project, occ_id)


def _create(project: Project, occ: Occurrence, source: Optional[Card]) -> str:
    paths = project.paths
    if source is None:
        return _wait(project, occ.id, "the source card is not available")
    if _later("create", occ.id):
        return occ.wait or "the board refused the fix card; trying again later"
    shown = screen_evidence(project, occ)
    if shown is None:
        return _wait(project, occ.id, "waiting for a screen capture to attach")
    title, description = render(project, occ, _result(project, occ), source)  # ValueError: nothing changed yet
    snapshot = project.board.snapshot(LIVE)
    where = destination(project, snapshot)
    if where is None:
        return _wait(project, occ.id, "the destination list is not open")
    key, list_id = where
    marker = inspector.marker(occ.id)
    with project_lock(paths):
        # inspector T§3: the occurrence, the capacity, then the source read live last, right before the intent and the
        # create (a removal of `Error` that holds no project lock is left the shortest window)
        current = inspectorstate.load(paths).occurrences.get(occ.id)
        if current is None or current.ended is not None or current.terminal():
            return current.state if current is not None else "unknown occurrence"
        count = count_open(project, snapshot)
        if count is None:
            return _wait(project, occ.id, "waiting: the open fix cards cannot be counted")
        if count >= CAP:
            return _wait(project, occ.id, f"waiting: {count} fix cards are still open in their starting list")
        live = project.board.card(occ.card_id, LIVE)
        if live is None or live.closed or inspector.eligible_list(project, live) is None:
            return _wait(project, occ.id, "the source card left the eligible lists")
        if project.cfg.labels["hold"] in live.label_ids:
            return _wait(project, occ.id, "the source card is on HOLD")
        if project.cfg.labels["error"] not in live.label_ids:
            inspectorstate.update(paths, lambda journal: journal.end(journal.occurrences[occ.id], "label_removed"))
            return "label_removed"

        def intent(o: Occurrence) -> None:
            if o.publication is None:
                o.publication = Publication(marker=marker, list_id=list_id, list_key=key)
            # no card exists yet: the list of the next POST is the one recorded (normalization may have changed)
            o.publication.list_id, o.publication.list_key = list_id, key
            o.publication.create = CREATE_PREPARED
            o.state = PUBLISHING
            o.wait = None
        _change(paths, occ.id, intent)

        def sending(o: Occurrence) -> None:
            assert o.publication is not None
            o.publication.create = CREATE_SENDING
            o.publication.sending_at = _now_text()
        _change(paths, occ.id, sending)
        created: Optional[Card] = None
        failure: Optional[KankanError] = None
        try:
            created = project.trello.create_card(list_id, title, desc=description, pos="bottom")
        except KankanError as err:
            failure = err
        except Exception as err:  # an unexpected failure out of the create call: the card may exist
            failure = KankanError(Status.INTERNAL_ERROR, str(err) or type(err).__name__)
        if created is not None and not all(value.strip() for value in (created.id, created.short, created.url)):
            created, failure = None, KankanError(Status.TRELLO_ERROR, "an answer that does not confirm a card")
        if created is not None:
            card_id = created.id
            inspectorstate.update(paths, lambda journal: _adopt(journal, occ.id, card_id))
            _track(paths, card_id, occ.id, list_id, key)
        else:
            assert failure is not None
            reason = project.trello.redact(failure.message)
            if _definite(failure):
                def rejected(o: Occurrence) -> None:
                    assert o.publication is not None
                    o.publication.create = CREATE_PREPARED
                    o.state = READY
                    o.wait = f"the board refused the fix card: {reason}"
                _change(paths, occ.id, rejected)
                _back_off("create", occ.id)
                return f"the board refused the fix card: {reason}"
            return _uncertain(project, occ.id, f"the fix card creation is uncertain: {reason}")
    return _finish(project, occ.id)


def _adopt(journal: Journal, occ_id: str, card_id: str) -> None:
    """Record the fix card's ID: in the publication and in ``fix_cards``, in one journal write; only while the
    creation is still unresolved, so a slow lookup (``kankan reconcile --fix``) never overwrites what a dispatcher
    recorded meanwhile."""
    occ = journal.occurrences.get(occ_id)
    if occ is None or occ.publication is None or occ.publication.card_id is not None \
            or occ.publication.create not in (CREATE_SENDING, CREATE_UNCERTAIN):
        return
    occ.publication.create = CREATE_CREATED
    occ.publication.card_id = card_id
    occ.state = PUBLISHING
    occ.wait = None
    journal.fix_cards[card_id] = occ_id


def _uncertain(project: Project, occ_id: str, reason: str) -> str:
    """The creation's outcome is unknown: reconciliation looks for the marker; nothing is sent again."""
    def apply(occ: Occurrence) -> None:
        if occ.publication is not None and occ.publication.card_id is None:
            occ.publication.create = CREATE_UNCERTAIN
            occ.wait = reason
    _change(project.paths, occ_id, apply)
    return reason


def reconcile(project: Project, occ_id: str) -> str:
    """Settle a creation of unknown outcome (``sending`` after a crash, or ``uncertain``): read the board's card
    creations since just before the create was sent and adopt the one card created by kankan in the recorded list
    whose description (open or archived) carries the occurrence marker. Returns ``created`` when a card is adopted and ``uncertain`` while it stays unresolved, with the
    marker and destination in the occurrence's wait reason (status and ``kankan reconcile`` show it). A second create
    needs reliable evidence of a refusal; the absence of a card proves nothing."""
    occ = inspectorstate.load(project.paths).occurrences.get(occ_id)
    pub = occ.publication if occ is not None else None
    if occ is None or pub is None:
        return CREATE_NONE
    if pub.create not in (CREATE_SENDING, CREATE_UNCERTAIN):
        return pub.create
    where = f"marker {pub.marker} in list {pub.list_key} ({pub.list_id})"
    try:
        mine = notify.kankan_member_id(project)
        verified = []
        for card_id, member, list_id in project.board.card_creations_since(_window_start(pub.sending_at or occ.at)):
            if member != mine or list_id != pub.list_id:
                continue
            card = project.board.card(card_id, LIVE)  # open or archived; None once deleted
            if card is not None and pub.marker in card.desc:
                verified.append(card)
    except KankanError as err:
        _uncertain(project, occ_id, f"the fix card creation is unresolved ({where}): {err.message}")
        return CREATE_UNCERTAIN
    if len(verified) == 1:
        card_id = verified[0].id
        inspectorstate.update(project.paths, lambda journal: _adopt(journal, occ_id, card_id))
        _track(project.paths, card_id, occ_id, pub.list_id, pub.list_key)
        project.log("inspector_fix_card_adopted", occurrence=occ_id, card_id=card_id)
        return CREATE_CREATED
    found = "no card carries it" if not verified else f"{len(verified)} cards carry it"
    _uncertain(project, occ_id, f"the fix card creation is unresolved ({where}): {found}")
    return CREATE_UNCERTAIN


CLOCK_MARGIN = timedelta(hours=1)  # the local clock may run ahead of Trello's


def _window_start(sent: str) -> str:
    """The lower bound of the creation lookup: the local time the create was sent, less ``CLOCK_MARGIN``."""
    start = datetime.fromisoformat(sent.replace("Z", "+00:00")) - CLOCK_MARGIN
    return start.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def _finish(project: Project, occ_id: str) -> str:
    """The steps after the create, each skipped when its result is already confirmed."""
    paths = project.paths
    occ = inspectorstate.load(paths).occurrences.get(occ_id)
    pub = occ.publication if occ is not None else None
    if occ is None or pub is None or not pub.card_id:
        return CREATE_UNCERTAIN
    card = project.board.card(pub.card_id, LIVE)
    if card is None or card.closed:
        why = "deleted" if card is None else "archived"

        def gone(o: Occurrence) -> None:
            if o.publication is not None:
                o.publication.released = True  # the gate retires: a card restored later is the user's to handle
            o.state = inspectorstate.CLOSED
            o.ended = o.ended or f"the fix card was {why}"
            o.wait = None
        _change(paths, occ_id, gone)
        return f"the fix card was {why}"
    if not pub.released:
        waiting = _attach(project, occ, pub, card) or _items(project, occ, pub)
        if waiting:
            return _wait(project, occ_id, waiting)

        def release(o: Occurrence) -> None:
            assert o.publication is not None
            o.publication.released = True
            o.wait = None
        _change(paths, occ_id, release)
    return _link(project, occ_id, card)


def _attach(project: Project, occ: Occurrence, pub: Publication, card: Card) -> Optional[str]:
    """Upload the screen text unless the card already has it; the reason it is not there yet, else None."""
    again = False  # an earlier upload is not on the card (deleted by someone) or was refused: a new attempt
    if pub.attachment_id is not None:
        if any(item.id == pub.attachment_id for item in card.attachment_items):  # the live card read fills them
            return None
        again = True
    if pub.attachment_refused is not None:
        if _later("attach", occ.id):
            return f"the screen attachment was refused: {pub.attachment_refused}"
        again = True
    shown = screen_evidence(project, occ)
    if shown is None:
        return "the screen evidence is no longer available"
    started = pub.attachment_started
    if started is not None and not again:
        # a replay: an upload that succeeded before its ID was journaled is adopted by its deterministic name
        name = attachment_name(occ.id)
        member_id = notify.kankan_member_id(project)
        made = [item for item in card.attachment_items if
                upload_matches(item, name, len(shown[0].encode("utf-8")), datetime.fromisoformat(started),
                               member_id)]
        if made:
            adopted = made[0].id

            def adopt(o: Occurrence) -> None:
                assert o.publication is not None
                o.publication.attachment_id = adopted
                o.publication.attachment_refused = None
            _change(project.paths, occ.id, adopt)
            return None
    if started is None or again:
        started = _now_text()  # journaled before the upload: it bounds the search for an upload that got lost

        def begin(o: Occurrence) -> None:
            assert o.publication is not None
            o.publication.attachment_started = started
            o.publication.attachment_id = None
        _change(project.paths, occ.id, begin)
    try:
        uploaded = project.trello.upload_attachment(card.id, attachment_name(occ.id), shown[0].encode("utf-8"),
                                                    "text/plain", op_started=datetime.fromisoformat(started),
                                                    member_id=notify.kankan_member_id(project))
    except KankanError as err:
        if not _definite(err):
            return f"the screen attachment is not uploaded yet: {project.trello.redact(err.message)}"
        reason = project.trello.redact(err.message)

        def refused(o: Occurrence) -> None:
            assert o.publication is not None
            o.publication.attachment_refused = reason
        _change(project.paths, occ.id, refused)
        _back_off("attach", occ.id)
        try:
            project.trello.comment_once(card.id, f"kankan: the screen capture could not be attached to this card "
                                                 f"({reason}). The card stays held back until it is.",
                                        f"inspector-attach-{occ.id}")
        except KankanError as comment_err:
            project.log("inspector_publish_failed", occurrence=occ.id, error=comment_err.message)
        return f"the screen attachment was refused: {reason}"
    attachment_id = uploaded.id

    def uploaded_ok(o: Occurrence) -> None:
        assert o.publication is not None
        o.publication.attachment_id = attachment_id
        o.publication.attachment_refused = None
    _change(project.paths, occ.id, uploaded_ok)
    return None


def _items(project: Project, occ: Occurrence, pub: Publication) -> Optional[str]:
    """The two Workflow items of a card in Analysis, unticked whatever the project's defaults say and left alone once
    a board member changed them; a card in Normalization gets its items from the normalizer."""
    if pub.checklist_ok:
        return None
    card_id = pub.card_id or ""
    if pub.list_key == "analysis":
        card = project.board.card(card_id, LIVE)
        if card is None:
            return "the fix card is not readable"
        checklists.ensure_items(project.board, card, checklists.WORKFLOW, [(name, False) for name in ANALYSIS_ITEMS])
        fresh = project.board.card(card_id, LIVE)
        if fresh is None or any(checklists.find(fresh, checklists.WORKFLOW, name) is None for name in ANALYSIS_ITEMS):
            return "the Workflow items of the fix card are not confirmed yet"

    def done(o: Occurrence) -> None:
        assert o.publication is not None
        o.publication.checklist_ok = True
    _change(project.paths, occ.id, done)
    return None


def _link(project: Project, occ_id: str, fix: Card) -> str:
    """The one comment of the source card linking the fix card (once per occurrence), then the end of the occurrence's
    publication. A deleted source card is recorded, never retried."""
    paths = project.paths
    occ = inspectorstate.load(paths).occurrences.get(occ_id)
    pub = occ.publication if occ is not None else None
    if occ is None or pub is None:
        return "unknown occurrence"
    if not pub.link_posted and pub.link_failed is None:
        failed: Optional[str] = None
        try:
            if project.board.card(occ.card_id, LIVE) is None:
                failed = "the source card was deleted"
            else:
                project.trello.comment_once(
                    occ.card_id, f"kankan: the Inspector prepared a fix card for this error: {fix.url}",
                    f"inspector-link-{occ.id}")
        except KankanError as err:
            if (err.data or {}).get("status") != 404:
                return _wait(project, occ_id, f"the link on the source card is not posted yet: {err.message}")
            failed = "the source card was deleted"

        def linked(o: Occurrence) -> None:
            assert o.publication is not None
            if failed is None:
                o.publication.link_posted = True
            else:
                o.publication.link_failed = failed
        _change(paths, occ_id, linked)

    def finished(o: Occurrence) -> None:
        o.state = PUBLISHED
        o.wait = None
    _change(paths, occ_id, finished)
    return PUBLISHED


# ------------------------------------------------------------------ outcomes without a fix card, and reports

def _outcome_text(project: Project, occ: Occurrence) -> str:
    secrets = inspector.known_secrets(project)
    reason = occ.outcome_reason or "no reason was recorded"
    if occ.state == INCONCLUSIVE:
        checked, missing = reason, ""
        try:
            result = _result(project, occ)
            checked = str(result.get("checked") or reason)
            missing = str(result.get("missing") or "")
        except ValueError:
            pass
        text = "kankan: inspection inconclusive\n\nChecked: " + checked + ("\n\nMissing: " + missing if missing else "")
    elif occ.state == FAILED:
        text = f"kankan: inspection failed\n\n{reason}"
    else:
        text = f"kankan: inspection could not run\n\n{reason}"
    return inspector.bounded(inspector.redact(text, secrets), 6000)


def post_outcome(project: Project, occ_id: str) -> None:
    """The one comment on the source card of an ``inconclusive``, ``failed`` or ``unattributed`` occurrence, once per
    occurrence and outcome (``comment_once``), then ``outcome_posted``. A deleted source card has nothing to comment
    on and counts as posted."""
    occ = inspectorstate.load(project.paths).occurrences.get(occ_id)
    if occ is None or occ.outcome_posted or occ.state not in (INCONCLUSIVE, FAILED, UNATTRIBUTED):
        return
    text, op_id = _outcome_text(project, occ), f"inspector-{occ.state}-{occ.id}"
    try:
        if project.board.card(occ.card_id, LIVE) is not None:
            project.trello.comment_once(occ.card_id, text, op_id)
    except KankanError as err:
        if (err.data or {}).get("status") != 404:
            raise

    def posted(o: Occurrence) -> None:
        o.outcome_posted = True
    _change(project.paths, occ_id, posted)


def unresolved(project: Project) -> list[dict[str, Any]]:
    """The publications that need attention, for status and ``kankan reconcile``: a creation of unknown outcome with
    its marker and destination, and a fix card whose evidence, items or link are not settled yet."""
    if not inspectorstate.exists(project.paths):
        return []
    found: list[dict[str, Any]] = []
    for occ in inspectorstate.load(project.paths).ordered():
        pub = occ.publication
        if pub is None:
            continue
        entry = {"occurrence": occ.id, "source": occ.card_id, "marker": pub.marker, "list_id": pub.list_id,
                 "list": pub.list_key, "fix_card": pub.card_id}
        if pub.create in (CREATE_SENDING, CREATE_UNCERTAIN):
            found.append({**entry, "reason": occ.wait or "the fix card creation is unresolved"})
        elif pub.create == CREATE_CREATED and occ.state != inspectorstate.CLOSED \
                and not (pub.released and (pub.link_posted or pub.link_failed)):
            found.append({**entry, "reason": occ.wait or "the fix card is not complete yet"})
    return found
