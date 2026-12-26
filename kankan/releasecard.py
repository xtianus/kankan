"""The fix card of a release whose full suite failed (release T§6): created in ``Analysis``, or updated while the last
one is still open."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from kankan import agentcmds, cardadd, checklists, inspector, integrate, messages, notify
from kankan import modelcheck  # noqa: F401 - inspector imports it lazily: a `kankan update` meanwhile changes the files
from kankan.boardreader import LIVE
from kankan.config import Paths, atomic_write_json, check_registry, read_json
from kankan.errors import KankanError, Status
from kankan.project import Project

LOG = "output.log"  # the complete output of the last failed suite, kept until the next release
COMMAND_SHOWN = 1000  # of the test command, in a description or a comment


def state_dir(paths: Paths) -> Path:
    """``lock``, ``state.json`` and the log of the last failed suite (T§1)."""
    return paths.kankan_dir / "release"


@dataclass(frozen=True)
class Failure:
    """A failed full suite: the commit tested, the integration branch, the test command, how the run ended and how long
    it took (as texts), its complete log and its ticket."""
    commit: str
    branch: str
    command: str
    how: str
    seconds: str
    log: Path
    ticket: str


@dataclass(frozen=True)
class Reported:
    """What happened on the board: ``card`` (id, short, url) when there is one, ``error`` when something failed, and
    the text for the user."""
    text: str
    card: Optional[dict[str, Any]] = None
    error: Optional[str] = None


@dataclass
class _Progress:
    """How far the writing got, for the answer to an interruption: ``reading`` the board, ``none`` (no card is open),
    ``creating`` one, ``created``, or updating the ``open`` one."""
    stage: str = "reading"
    card: Optional[dict[str, Any]] = None  # of ``created`` and ``open``


def report(project: Project, failure: Failure) -> Reported:
    """Comment on the open fix card or create one. A failure of the board or of a file, or an interruption, is part of
    the answer, never an exception: the test failure must not be hidden."""
    progress = _Progress()
    try:
        return _report(project, failure, progress)
    except KeyboardInterrupt:
        return _interrupted(project, failure, progress)


def _report(project: Project, failure: Failure, progress: _Progress) -> Reported:
    try:
        snapshot = project.board.snapshot(LIVE)
        check_registry(project.cfg, snapshot.desc)
        secrets = inspector.known_secrets(project)
        log, missing = _log(failure, secrets)
        found = _open_card(project)
    except (KankanError, OSError) as err:
        known = _known_card(project)
        if known is None:
            return _failed(messages.RELEASE_CARD_FAILED, err)
        return _failed(messages.RELEASE_CARD_UNREPORTED, err, url=known[1])
    progress.stage, progress.card = ("none", None) if found is None else ("open", found)
    facts = {"commit": failure.commit[:7], "full": failure.commit, "branch": failure.branch,
             "command": _inline(inspector.redact_values(failure.command, secrets)), "how": failure.how,
             "seconds": failure.seconds, "output": _fenced(log[-integrate.OUTPUT_TAIL:])}
    content = None if missing is not None else log.encode("utf-8", "replace")
    if found is not None:
        return _comment(project, failure, found, facts, content, missing)
    return _create(project, failure, facts, content, missing, progress)


def _interrupted(project: Project, failure: Failure, progress: _Progress) -> Reported:
    error = messages.RELEASE_CARD_INTERRUPTED
    card = progress.card
    if card is None:
        if progress.stage == "creating":
            title = messages.RELEASE_CARD_TITLE.format(commit=failure.commit[:7])
            return Reported(messages.RELEASE_CARD_UNCERTAIN.format(error=error, title=title), error=error)
        known = _known_card(project) if progress.stage == "reading" else None
        if known is None:
            return Reported(messages.RELEASE_CARD_FAILED.format(error=error), error=error)
        return Reported(messages.RELEASE_CARD_UNREPORTED.format(url=known[1], error=error), error=error)
    problems = [messages.RELEASE_CARD_PARTS.format(item=integrate.SKIP_FULL)]
    if progress.stage == "open":
        return _reported(messages.RELEASE_CARD_OPEN, card, problems)
    try:  # the interruption may have come before the card was saved: without it, a second card would follow
        _save(project, failure, card)
    except OSError as err:
        problems.append(_error(err))
    return _reported(messages.RELEASE_CARD_CREATED, card, problems)


def _error(err: Exception) -> str:
    return err.message if isinstance(err, KankanError) else str(err)


def _failed(template: str, err: Exception, **fields: str) -> Reported:
    error = _error(err)
    return Reported(template.format(error=error, **fields), error=error)


def _log(failure: Failure, secrets: list[str]) -> tuple[str, Optional[str]]:
    """The redacted log and, when it cannot be read, why. Redacted whole, then cut, so that no secret is halved."""
    try:
        data = failure.log.read_bytes()
    except OSError as err:
        return "", str(err)
    return inspector.redact_values(data.decode("utf-8", "replace"), secrets), None


def _inline(command: str) -> str:
    """``command`` as the text of a one-line code span: no newline (a line could be an agent heading) or backtick."""
    text = re.sub(r"\s+", " ", command).replace("`", "'").strip()
    return text if len(text) <= COMMAND_SHOWN else text[:COMMAND_SHOWN] + "…"


def _fenced(tail: str) -> str:
    """``tail`` in a fence longer than any run of backticks in it, so that no line of it closes the fence."""
    fence = "`" * max(3, 1 + max((len(run) for run in re.findall("`+", tail)), default=0))
    return f"{fence}\n{tail.rstrip()}\n{fence}"


# ---------------------------------------------------------------------- the fix card kept (T§6 point 3)

def _state_path(project: Project) -> Path:
    return state_dir(project.paths) / "state.json"


def _known_card(project: Project) -> Optional[tuple[str, str]]:
    """The id and url (the id when there is none) of the fix card of ``state.json``; a file that cannot be read or is
    malformed names none."""
    try:
        data = read_json(_state_path(project), {})
    except (OSError, ValueError):
        return None
    card = data.get("fix_card") if isinstance(data, dict) else None
    ident = card.get("id") if isinstance(card, dict) else None
    if not isinstance(card, dict) or not isinstance(ident, str) or not ident:
        return None
    url = card.get("url")
    return ident, url if isinstance(url, str) and url else ident


def _save(project: Project, failure: Failure, card: dict[str, Any]) -> None:
    atomic_write_json(_state_path(project), {"fix_card": {**card, "commit": failure.commit}})


def _open_card(project: Project) -> Optional[dict[str, Any]]:
    """The last fix card while it is on the project's board and neither deleted, archived nor in ``Done``. A read that
    fails raises: it never stands for "no card"."""
    known = _known_card(project)
    if known is None:
        return None
    ident = known[0]
    card = project.board.card(ident, LIVE)
    if (card is None or card.closed or card.board_id != project.cfg.board_id
            or card.list_id == project.cfg.lists["done"]):
        return None
    return {"id": card.id, "short": card.short, "url": card.url}


# ---------------------------------------------------------------------- writing (T§6 points 3 to 5)

def _comment(project: Project, failure: Failure, card: dict[str, Any], facts: dict[str, str],
             content: Optional[bytes], missing: Optional[str]) -> Reported:
    template = messages.RELEASE_CARD_COMMENTED
    problems: list[str] = []
    try:
        project.trello.comment_once(card["id"], agentcmds.fit(messages.RELEASE_CARD_AGAIN.format(**facts)),
                                    f"release-{failure.ticket}")
    except (KankanError, OSError) as err:
        template = messages.RELEASE_CARD_OPEN
        problems.append(messages.RELEASE_CARD_NOT_COMMENTED.format(error=_error(err)))
    problems += _tick(project, card["id"])  # an earlier attempt may have failed to add it
    problems += _attach(project, failure, card["id"], content, missing)
    return _reported(template, card, problems)


def _create(project: Project, failure: Failure, facts: dict[str, str], content: Optional[bytes],
            missing: Optional[str], progress: _Progress) -> Reported:
    title = messages.RELEASE_CARD_TITLE.format(**facts)
    description = "\n\n".join([messages.RELEASE_CARD_FACTS.format(**facts), "## agent: all",
                                messages.RELEASE_CARD_INSTRUCTIONS.format(**facts)])
    progress.stage = "creating"
    try:
        made = cardadd.add(project, project.cfg.lists["analysis"], title, description, "top")
    except KankanError as err:
        if err.status == Status.NEEDS_RECONCILIATION:
            return Reported(messages.RELEASE_CARD_UNCERTAIN.format(error=err.message, title=title), error=err.message)
        return _failed(messages.RELEASE_CARD_FAILED, err)
    except OSError as err:
        return _failed(messages.RELEASE_CARD_FAILED, err)
    card = {"id": made["card"], "short": made["short"], "url": made["url"]}
    progress.stage, progress.card = "created", card
    problems = []
    try:  # first of all: a later failure must not lead to a second card
        _save(project, failure, card)
    except OSError as err:
        problems.append(_error(err))
    problems += _tick(project, card["id"])
    problems += _attach(project, failure, card["id"], content, missing)
    return _reported(messages.RELEASE_CARD_CREATED, card, problems)


def _tick(project: Project, card_id: str) -> list[str]:
    """The fix card's ticked item, added when the card lacks it; a tick the user changed stays. The errors."""
    try:
        found = project.board.card(card_id, LIVE)
        if found is not None:
            checklists.ensure_items(project.board, found, checklists.WORKFLOW, [(integrate.SKIP_FULL, True)])
    except (KankanError, OSError) as err:
        return [messages.RELEASE_CARD_NOT_TICKED.format(item=integrate.SKIP_FULL, error=_error(err))]
    return []


def _attach(project: Project, failure: Failure, card_id: str, content: Optional[bytes],
            missing: Optional[str]) -> list[str]:
    """Upload the redacted log; when that fails, say in a comment where it is on the machine. The errors."""
    if content is not None:
        try:
            project.trello.upload_attachment(card_id, f"full-suite-{failure.commit[:7]}.log", content, "text/plain",
                                             op_started=datetime.now(timezone.utc),
                                             member_id=notify.kankan_member_id(project))
            return []
        except (KankanError, OSError) as err:
            missing = _error(err)
    problems = [missing or ""]
    try:
        project.trello.comment_once(card_id, agentcmds.fit(messages.RELEASE_CARD_LOG_LOCAL.format(
            error=missing, log=failure.log)), f"release-log-{failure.ticket}")
    except (KankanError, OSError) as err:
        problems.append(_error(err))
    return problems


def _reported(template: str, card: dict[str, Any], problems: list[str]) -> Reported:
    text = template.format(url=card["url"])
    if not problems:
        return Reported(text, card)
    error = "; ".join(problems)
    return Reported(f"{text}\n{messages.RELEASE_CARD_INCOMPLETE.format(error=error)}", card, error)
