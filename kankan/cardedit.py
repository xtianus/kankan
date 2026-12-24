"""``kankan card read`` and ``kankan card edit`` (card reading and editing T§§2-4): the description of an open card of
the bound board, printed or replaced at a user's request."""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from kankan import messages
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.config import check_registry
from kankan.config_io import project_lock
from kankan.errors import KankanError, Status
from kankan.project import Project
from kankan.refstore import card_ref
from kankan.trello import Card, Snapshot, TList

# The lists, by role, whose cards cannot be edited (F§4.1).
CLOSED_ROLES = ("kankan", "impl", "review", "integration", "blocked", "done")

_ID_OR_SHORT = re.compile(r"[0-9a-f]{24}|[A-Za-z0-9]{8}")
_LINK = re.compile(r"https?://trello\.com/c/([A-Za-z0-9]{8})(?:[/?#].*)?")


class CardRef(NamedTuple):
    given: str  # as the user gave it, for the messages
    key: str  # the card ID or short link in it


def parse_card(text: str) -> CardRef:
    """The card that ``text`` (an ID, a short link or a card's link) names; ``usage_error`` for anything else."""
    value = text.strip()
    if _ID_OR_SHORT.fullmatch(value):
        return CardRef(value, value)
    link = _LINK.fullmatch(value)
    if link is None:
        raise KankanError(Status.USAGE_ERROR, messages.CARD_REF_INVALID.format(value=value))
    return CardRef(value, link.group(1))


def _not_found(wanted: CardRef) -> KankanError:
    return KankanError(Status.NEEDS_ACTION, messages.CARD_NOT_FOUND.format(value=wanted.given),
                       {"card": wanted.given})


def _open_list(snapshot: Snapshot, card: Card, wanted: CardRef) -> TList:
    """The card's list; a card in an archived or unknown list counts as not found."""
    lst = snapshot.lists.get(card.list_id)
    if lst is None or lst.closed:
        raise _not_found(wanted)
    return lst


def _find(project: Project, wanted: CardRef) -> tuple[Snapshot, Card, TList]:
    """The card on one live read of the board, which also checks the binding. The read holds only the open cards of
    the bound board, so archived, deleted and foreign cards are not found."""
    snapshot = project.board.snapshot(LIVE)
    check_registry(project.cfg, snapshot.desc)
    for card in snapshot.cards.values():
        if wanted.key in (card.id, card.short):
            return snapshot, card, _open_list(snapshot, card, wanted)
    raise _not_found(wanted)


def _where(card: Card, lst: TList) -> dict[str, Any]:
    return {"card": card.id, "short": card.short, "title": card.name, "url": card.url, "list": lst.id,
            "list_name": lst.name}


def read(project: Project, wanted: CardRef) -> dict[str, Any]:
    """The card's description as it is on the board, with its title, list and link."""
    _, card, lst = _find(project, wanted)
    return {**_where(card, lst), "desc": card.desc}


def _check_holder(project: Project, card: Card) -> None:
    """``needs_action`` for a card an instance holds, or whose record cannot be read: its holder is then unknown.
    ``needs_reconciliation`` would make an agent stop its own task."""
    try:
        value = project.refs.read(card_ref(card.id))
        holder = Record.from_blob(value.meta).holder if value is not None else None
    except KankanError as err:
        if err.status != Status.NEEDS_RECONCILIATION:
            raise
        raise KankanError(Status.NEEDS_ACTION, messages.CARD_EDIT_RECORD_UNREADABLE.format(
            short=card.short, reason=err.message), {"card": card.id}) from err
    if holder is not None:
        raise KankanError(Status.NEEDS_ACTION, messages.CARD_EDIT_HELD.format(short=card.short, holder=holder),
                          {"card": card.id, "holder": holder})


def edit(project: Project, wanted: CardRef, description: str) -> dict[str, Any]:
    """Replace the card's description. The card's list and holder are checked under the project lock, which
    assignments and kankan's moves also take, so no instance gets the card between the checks and the write."""
    snapshot, found, _ = _find(project, wanted)
    with project_lock(project.paths):
        card = project.board.card(found.id, LIVE)
        if card is None or card.closed or card.board_id != project.cfg.board_id:
            raise _not_found(wanted)
        lst = _open_list(snapshot, card, wanted)
        if lst.id in {project.cfg.lists.get(role) for role in CLOSED_ROLES}:
            raise KankanError(Status.NEEDS_ACTION, messages.CARD_EDIT_LIST.format(short=card.short, list_name=lst.name),
                              {"card": card.id, "list": lst.id, "list_name": lst.name})
        _check_holder(project, card)
        _write(project, card, description)
    return _where(card, lst)


def _write(project: Project, card: Card, description: str) -> None:
    """The write, and its failures as T§4 maps them: a 4xx is a refusal, anything else leaves the outcome unknown and
    says that repeating the edit is safe."""
    trello = project.trello
    try:
        answered = trello.set_card_desc(card.id, description).id
    except KankanError as err:
        code = (err.data or {}).get("status")
        if isinstance(code, int) and 400 <= code < 500:
            raise KankanError(err.status, messages.CARD_EDIT_REJECTED.format(
                short=card.short, reason=trello.redact(err.message)), {**(err.data or {}), "card": card.id}) from err
        status = Status.NETWORK_ERROR if err.status == Status.NETWORK_ERROR else Status.TRELLO_ERROR
        raise _uncertain(status, card, trello.redact(err.message)) from err
    except (KeyError, TypeError, AttributeError) as err:  # JSON that is not a card
        raise _uncertain(Status.TRELLO_ERROR, card, messages.CARD_EDIT_ANSWER_INVALID) from err
    except Exception as err:  # for example a failing mark of the local board cache: the write may have happened
        raise _uncertain(Status.TRELLO_ERROR, card, trello.redact(str(err) or type(err).__name__)) from err
    if answered != card.id:
        raise _uncertain(Status.TRELLO_ERROR, card, messages.CARD_EDIT_ANSWER_INVALID)


def _uncertain(status: Status, card: Card, reason: str) -> KankanError:
    return KankanError(status, messages.CARD_EDIT_UNCERTAIN.format(reason=reason), {"card": card.id})
