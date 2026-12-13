"""``kankan card add`` (card creation T§§1-3): a card in any open list of the bound board, at a user's request."""

from __future__ import annotations

import math
import re
from typing import Any, Union

from kankan import boardconfig, boardsettings, messages, prefix
from kankan.boardreader import LIVE
from kankan.config import check_registry
from kankan.errors import KankanError, Status
from kankan.project import Project
from kankan.trello import MALFORMED_RESPONSE, TList

Position = Union[str, int, float]

# A signed decimal number with optional fractional and exponent parts, in ASCII digits.
_NUMBER = re.compile(r"[+-]?([0-9]+(\.[0-9]*)?|\.[0-9]+)([eE][+-]?[0-9]+)?")
_INTEGER = re.compile(r"[+-]?[0-9]+")


def parse_position(text: str) -> Position:
    """``top``, ``bottom`` or a finite number (an integer stays an integer); ``usage_error`` otherwise."""
    if text in ("top", "bottom"):
        return text
    try:
        if _INTEGER.fullmatch(text):
            return int(text)
        if _NUMBER.fullmatch(text):
            value = float(text)
            if math.isfinite(value):
                return value
    except ValueError:  # an integer with more digits than Python converts
        pass
    raise KankanError(Status.USAGE_ERROR, messages.CARD_POS_INVALID.format(value=text))


def check_content(title: str, description: str) -> None:
    """``usage_error`` for a blank title or description, or a title of more than one line."""
    if not title.strip():
        raise KankanError(Status.USAGE_ERROR, messages.CARD_TITLE_BLANK)
    if title.splitlines() != [title]:
        raise KankanError(Status.USAGE_ERROR, messages.CARD_TITLE_MULTILINE)
    if not description.strip():
        raise KankanError(Status.USAGE_ERROR, messages.CARD_DESCRIPTION_BLANK)


def _entries(lists: list[TList]) -> list[dict[str, str]]:
    return [{"id": lst.id, "name": lst.name} for lst in lists]


def _listing(lists: list[TList]) -> str:
    return ", ".join(messages.CARD_LIST_ENTRY.format(name=lst.name, id=lst.id) for lst in lists)


def choose_list(open_lists: list[TList], wanted: str) -> TList:
    """The open list whose ID is ``wanted``, else the one whose exact name it is (``needs_action`` when none or
    several have it)."""
    for lst in open_lists:
        if lst.id == wanted:
            return lst
    named = [lst for lst in open_lists if lst.name == wanted]
    if len(named) == 1:
        return named[0]
    if named:
        raise KankanError(Status.NEEDS_ACTION, messages.CARD_LIST_AMBIGUOUS.format(name=wanted, lists=_listing(named)),
                          {"list": wanted, "lists": _entries(named)})
    raise KankanError(Status.NEEDS_ACTION, messages.CARD_LIST_UNKNOWN.format(name=wanted, lists=_listing(open_lists)),
                      {"list": wanted, "lists": _entries(open_lists)})


def check_title(project: Project, title: str, lst: TList) -> None:
    """``needs_action`` for a title with a kankan state prefix, or one of the reserved names of the ``kankan`` list
    when the card goes there (workflow T§4.4, T§4.6 and T§15.6)."""
    if prefix.plain_title_once(title) is not None:
        raise KankanError(Status.NEEDS_ACTION, messages.CARD_TITLE_PREFIX.format(title=title), {"title": title})
    if lst.id != project.cfg.lists.get("kankan"):
        return
    controls = {boardconfig.CONTROL_PREFIX + branch for branch in boardsettings.owned_branches(project)}
    if title in boardconfig.RESERVED or title in boardconfig.BY_TITLE or title in controls:
        raise KankanError(Status.NEEDS_ACTION, messages.CARD_TITLE_RESERVED.format(title=title, list_name=lst.name),
                          {"title": title, "list": lst.id})


def _uncertain(reason: str, where: dict[str, str]) -> KankanError:
    return KankanError(Status.NEEDS_RECONCILIATION, messages.CARD_UNCERTAIN.format(reason=reason, **where), where)


def add(project: Project, wanted_list: str, title: str, description: str, pos: Position) -> dict[str, Any]:
    """Check the binding and the destination on one live read, then create the card in a single attempt. A lost or
    unreadable answer is ``needs_reconciliation``: the card may exist, and nothing is retried (card creation T§3)."""
    snapshot = project.board.snapshot(LIVE)
    check_registry(project.cfg, snapshot.desc)
    open_lists = sorted((lst for lst in snapshot.lists.values() if not lst.closed), key=lambda lst: lst.pos)
    lst = choose_list(open_lists, wanted_list)
    check_title(project, title, lst)
    where = {"list": lst.id, "list_name": lst.name, "title": title}
    trello = project.trello
    try:
        card = trello.create_card(lst.id, title, desc=description, pos=pos)
    except KankanError as err:
        if err.status == Status.TRELLO_ERROR and not (err.data or {}).get(MALFORMED_RESPONSE):
            raise KankanError(Status.TRELLO_ERROR,
                              messages.CARD_REJECTED.format(reason=trello.redact(err.message), **where),
                              {**(err.data or {}), **where}) from err
        raise _uncertain(trello.redact(err.message), where) from err
    except Exception as err:  # the local board cache mark failed after the request: the card may exist
        raise _uncertain(trello.redact(str(err) or type(err).__name__), where) from err
    if not all(value.strip() for value in (card.id, card.short, card.url)):
        raise _uncertain(messages.CARD_ANSWER_INCOMPLETE, where)
    return {"card": card.id, "short": card.short, "url": card.url, "list": lst.id, "list_name": lst.name}
