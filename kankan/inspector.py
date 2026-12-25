"""The Inspector's error entry point (inspector technical §1): the setting, failure-time attribution, the opening of an
error occurrence by the process that writes ``Error``, redaction and the recognition of eligible source cards.

The writers of a workflow ``Error`` (``labels.set_label`` and the direct heading-error write of
``cardsections_feedback``) pass an ``Attribution`` built in their reporting path while the task still owns its pane
and checkout. ``write_error`` then, with ``inspector_enabled`` on, reads the card live under the project lock, writes
the label and, when the label was absent, records the occurrence. With the setting off, or without an attribution, the
write goes on exactly as before: no journal, no lock window, no live read and no capture."""

from __future__ import annotations

import dataclasses
import os
import re
from pathlib import Path
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Iterable, Optional

from kankan import clock, inspectorstate
from kankan.adapters import clean
from kankan.boardreader import LIVE, max_age
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.inspectorstate import UNKNOWN_AGENT, Journal
from kankan.trello import Card

if TYPE_CHECKING:
    from kankan.project import Project

SETTING = "inspector_enabled"
ELIGIBLE_LISTS = ("analysis", "impl", "review", "integration")
SCREEN_MAX_BYTES = 64 * 1024  # a screen capture kept as evidence
DETAIL_MAX_CHARS = 4000
MARKER_PREFIX = "kankan:inspector-fix-"
LIST_PHASES = {"analysis": "analysis", "impl": "impl", "review": "review", "integration": "integration"}


@dataclass(frozen=True)
class Attribution:
    """Who failed and what was seen at the time of the error (inspector T§1 table).

    ``agent_type`` is None when no agent attempt failed (a heading, label or branch validation, a board move failure
    before assignment), ``UNKNOWN_AGENT`` when an attempt failed but its type is unavailable; never inferred from a
    later holder. ``screen`` is the raw capture of the failed attempt's pane (redacted before it is kept);
    ``screen_missing`` says why there is none. ``revision`` is the source checkout's HEAD, ``revision_source``
    ``checkout`` or ``integration``."""
    detail: str
    agent_type: Optional[str] = None
    phase: Optional[str] = None
    task_id: Optional[str] = None
    instance: Optional[str] = None
    screen: Optional[str] = None
    screen_source: Optional[str] = None  # "launcher" or "pane"
    screen_missing: Optional[str] = None
    revision: Optional[str] = None
    revision_source: Optional[str] = None

    @property
    def harness(self) -> Optional[str]:
        if self.agent_type is None or self.agent_type == UNKNOWN_AGENT:
            return None
        return self.agent_type.split("-", 1)[0]


def no_agent(detail: str, phase: Optional[str] = None) -> Attribution:
    """The attribution of an error independent of an agent attempt."""
    return Attribution(detail=detail, phase=phase, screen_missing="no agent attempt failed")


def enabled(project: Project) -> bool:
    """``inspector_enabled`` (inspector T§1); a settings error reads as off."""
    try:
        return bool(project.settings.get(SETTING))
    except (KankanError, KeyError):
        return False


# ------------------------------------------------------------------------------------------- redaction (T§1)

_SECRET_WORDS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY", "APIKEY", "CREDENTIAL", "AUTH")
_CREDENTIAL_LINE = re.compile(r"(?i)(api[_-]?key|secret|password|passwd|token|authorization|credential)s?\s*[:=]")


def known_secrets(project: Optional[Project] = None) -> list[str]:
    """Credential values to redact: the board's key and token and the secret-looking environment values."""
    values = [value for key, value in os.environ.items()
              if value and len(value) >= 6 and any(word in key.upper() for word in _SECRET_WORDS)]
    if project is not None:
        values.extend(getattr(project.trello, "_secrets", ()) or ())
        values.extend(_login_values(project))
    return values


def _login_values(project: Project) -> list[str]:
    """The values of the harnesses' credential files, so that a bare token in a screen is redacted at capture and in
    the brief, before any worker reads it. Unreadable adapters add nothing: redaction never blocks an `Error` write."""
    from kankan import boardsettings, modelcheck
    try:
        adapters = boardsettings.adapters_for(project)
    except (KankanError, OSError, ValueError):
        return []
    values: list[str] = []
    for adapter in adapters.values():
        for spec in {id(spec): spec for spec in (adapter.model_check_home, adapter.inspector_home) if spec}.values():
            values.extend(value for value in modelcheck.credential_values(spec) if len(value) >= 6)
    return values


def redact_values(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` without terminal controls and the known ``secrets``, leaving every other line as it is."""
    text = clean(text)
    for value in sorted({s for s in secrets if s and len(s) >= 4}, key=len, reverse=True):
        text = text.replace(value, "[redacted]")
    return text


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` without terminal controls, credential values and credential-bearing lines (inspector T§1), not
    truncated. Applied when evidence is captured and again when outputs are rendered."""
    text = redact_values(text, secrets)
    text = re.sub(r"(?i)(bearer\s+)\S+", r"\1[redacted]", text)
    text = re.sub(r'(?i)((?:access_token|refresh_token|api_key|apikey|password|token|secret)["\s:=]+)[^\s,"}]+',
                  r"\1[redacted]", text)
    text = re.sub(r"\b(sk|ghp|gho|xox[abp]|AKIA)[-_A-Za-z0-9]{12,}", "[redacted]", text)
    return "\n".join("[redacted line]" if _CREDENTIAL_LINE.search(line) and "[redacted]" not in line else line
                     for line in text.split("\n"))


def bounded(text: str, limit: int) -> str:
    """The end of ``text`` within ``limit`` UTF-8 bytes (a screen's latest lines matter most)."""
    data = text.encode("utf-8", "replace")
    if len(data) <= limit:
        return text
    return data[-limit:].decode("utf-8", "ignore")


# ------------------------------------------------------------------------------------- eligibility (F§1)

def marker(occ_id: str) -> str:
    return f"{MARKER_PREFIX}{occ_id}"


def is_fix_card(journal: Journal, card: Card) -> bool:
    """A card the Inspector created: by recorded ID, or by an in-flight marker until its ID is recovered."""
    if journal.is_fix_card(card.id):
        return True
    return any(mark in (card.desc or "") for mark in journal.markers())


def eligible_list(project: Project, card: Card) -> Optional[str]:
    """The phase list key of ``card`` when it is open in Analysis, Implementation, Review or Integration."""
    if card.closed:
        return None
    for key in ELIGIBLE_LISTS:
        if project.cfg.lists.get(key) == card.list_id:
            return key
    return None


def eligible_source(project: Project, journal: Journal, card: Card) -> bool:
    if eligible_list(project, card) is None:
        return False
    from kankan import controlcards  # lazily: controlcards imports cards, which imports labels
    if card.id in controlcards.card_ids(project.paths):
        return False
    return not is_fix_card(journal, card)


# -------------------------------------------------------------------------------------- the Error write (T§1)

def write_error(project: Project, card_id: str, cause: str, attribution: Optional[Attribution],
                write: Callable[[], None]) -> Optional[str]:
    """Run ``write`` (the board write adding ``Error``) and, when ``inspector_enabled`` is on and the label was absent,
    open an occurrence for it. Returns the occurrence ID opened, if any.

    The live read, the write and the record happen under the reentrant project lock; a failed or ambiguous write
    (``write`` raises) records nothing and its error propagates. A bookkeeping failure is logged and never suppresses
    the write or its report."""
    if attribution is None or not enabled(project):
        write()
        return None
    with project_lock(project.paths):
        try:
            card: Optional[Card] = project.board.card(card_id, LIVE)
        except KankanError as err:
            project.log("inspector_read_failed", card=card_id, error=err.message)
            card = None
        present = card is not None and project.cfg.labels["error"] in card.label_ids
        write()
        if card is None or present:
            return None
        try:
            return _open(project, card, cause, attribution)
        except (KankanError, OSError) as err:
            message = err.message if isinstance(err, KankanError) else str(err)
            project.log("inspector_bookkeeping_failed", card=card_id, cause=cause, error=message)
            return None


def integration_revision(project: Project, card: Card) -> Optional[str]:
    """The commit of the integration branch ``card`` integrates into (its `integration:` label's branch, else the
    default one) in the main clone, for an error that no agent attempt caused; None when the labels are invalid or the
    branch cannot be read (the diagnosis then has the board evidence alone; inspector T§1)."""
    try:
        from kankan import gitutil, ibranches
        snapshot = project.board.snapshot(max_age(60))
        names = [snapshot.labels[i].name for i in card.label_ids if i in snapshot.labels]
        branch, problems = ibranches.label_branch(names, None, default=project.cfg.integration_branch,
                                                  user=project.cfg.user_branch, store=project.refs)
        if problems:
            return None
        return gitutil.rev(project.paths.repo, f"refs/heads/{branch or project.cfg.integration_branch}")
    except (KankanError, OSError):
        return None


def _open(project: Project, card: Card, cause: str, attribution: Attribution) -> Optional[str]:
    secrets = known_secrets(project)
    if attribution.agent_type is None and attribution.revision is None:
        revision = integration_revision(project, card)
        if revision:
            attribution = dataclasses.replace(attribution, revision=revision, revision_source="integration")
    now = clock.iso(clock.now())

    def record(journal: Journal) -> Optional[str]:
        previous = journal.open_of(card.id)
        if previous is not None:  # its label was removed meanwhile (a person, or recovery): that occurrence ended
            journal.end(previous, "label_removed")
        if not eligible_source(project, journal, card):
            return None
        occ = journal.new_occurrence(
            card.id, cause, now, phase=attribution.phase or LIST_PHASES.get(eligible_list(project, card) or ""),
            task_id=attribution.task_id, agent_type=attribution.agent_type, harness=attribution.harness,
            instance=attribution.instance, revision=attribution.revision, revision_source=attribution.revision_source,
            detail=bounded(redact(attribution.detail, secrets), DETAIL_MAX_CHARS),
            screen_source=attribution.screen_source if attribution.screen else None,
            screen_at=now if attribution.screen else None,
            screen_missing=None if attribution.screen else (attribution.screen_missing or "no screen was captured"))
        if attribution.agent_type == UNKNOWN_AGENT:
            occ.state = inspectorstate.UNATTRIBUTED
            occ.outcome_reason = "the failed agent attempt's harness is unknown"
        return occ.id

    occ_id = inspectorstate.update(project.paths, record)
    if occ_id is None:
        return None
    _keep_evidence(project, occ_id, attribution, secrets)
    project.log("inspector_occurrence", card=card.id, occurrence=occ_id, cause=cause,
                agent_type=attribution.agent_type)
    return occ_id


def _keep_evidence(project: Project, occ_id: str, attribution: Attribution, secrets: list[str]) -> None:
    """The redacted screen in the occurrence's private directory and the pinned revision; best effort, recorded."""
    folder = inspectorstate.occurrence_dir(project.paths, occ_id)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    screen_file = None
    if attribution.screen:
        (folder / "screen.txt").write_text(bounded(redact(attribution.screen, secrets), SCREEN_MAX_BYTES))
        screen_file = "screen.txt"
    ref = None
    if attribution.revision:
        try:
            from kankan import gitutil
            gitutil.run(project.main_checkout, ["update-ref", inspectorstate.pinned_ref(occ_id), attribution.revision])
            ref = inspectorstate.pinned_ref(occ_id)
        except (KankanError, OSError) as err:
            project.log("inspector_pin_failed", occurrence=occ_id, error=str(err))

    def note(journal: Journal) -> None:
        occ = journal.occurrences.get(occ_id)
        if occ is not None:
            occ.screen_file = screen_file
            occ.pinned_ref = ref
            if attribution.revision and ref is None:
                occ.revision = None
                occ.revision_source = None
    inspectorstate.update(project.paths, note)


def checkout_revision(worktree: Optional[str | Path]) -> Optional[str]:
    """The HEAD commit of a source checkout, or None when it cannot be read (evidence then omits it)."""
    if not worktree:
        return None
    try:
        from kankan import gitutil
        return gitutil.rev(worktree, "HEAD")
    except (KankanError, OSError):
        return None


NO_OCCURRENCE = ""  # ``open_occurrence``: the journal was read and no occurrence was open


def open_occurrence(project: Project, card_id: str) -> Optional[str]:
    """The ID of the card's open occurrence, read before kankan removes ``Error``; ``NO_OCCURRENCE`` when none is open
    and None when it cannot be told (the removal then ends the card's current occurrence, as before). A journal read
    only, and nothing while ``inspector_enabled`` is off (the removal then takes its existing path)."""
    if not enabled(project):
        return None
    if not inspectorstate.exists(project.paths):
        return NO_OCCURRENCE
    try:
        return inspectorstate.load(project.paths).active.get(card_id, NO_OCCURRENCE)
    except (KankanError, OSError) as err:
        project.log("inspector_bookkeeping_failed", card=card_id, error=str(err))
        return None


def end_on_removal(project: Project, card_id: str, occurrence_id: Optional[str] = None) -> None:
    """kankan removed ``Error`` from a card (``labels.clear_label``): the occurrence that was open at the removal ends
    (inspector T§1). With ``occurrence_id`` only that occurrence ends: one opened since by another writer's ``Error``
    stays. Without it (the direct writes of ``cardsections_feedback``, which hold the project lock) the card's
    current open occurrence ends."""
    if not inspectorstate.exists(project.paths):
        return

    def end(journal: Journal) -> None:
        occ = journal.open_of(card_id)
        if occ is not None and (occurrence_id is None or occ.id == occurrence_id):
            journal.end(occ, "label_removed")
    try:
        inspectorstate.update(project.paths, end)
    except (KankanError, OSError) as err:
        project.log("inspector_bookkeeping_failed", card=card_id, error=str(err))
