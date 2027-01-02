"""Who kankan notifies and whose comments it forwards (workflow F§14.1, F§14.3, T§20.1), for the
version 0.2 project: its polling interval is the ``poll_seconds`` setting.

kankan acts through its own Trello account (the token owner). Trello notifies a card's members about its comments.
With ``add_card_members`` on, kankan gives the cards it works on members when they have none and never had any; the
`Alerts` card gets them whatever the setting (card-members T§2). Only a card that never had members
gets a mention of the human behind it: the card's creator, or the board's admins when kankan itself created the card
(or the creator is unknown). A card whose members were all removed is not notified. Every comment not written by
kankan's account is an answer for the agent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from kankan import turbo
from kankan.boardreader import LIVE, Freshness, max_age
from kankan.errors import KankanError, Status
from kankan.trello import COMMENT_MAX, Comment

if TYPE_CHECKING:
    from kankan.project import Project

TRUNCATED = "… (truncated)"
COMMENT_ROOM = COMMENT_MAX - 80  # what fits in one Trello comment with its marker (workflow T§20.2)


def kankan_member_id(project: Project) -> str:
    """The id of kankan's own Trello account (recorded by init; read from Trello when the configuration has none)."""
    if not project.cfg.kankan_member_id:
        project.cfg.kankan_member_id = project.board.me(max_age(86400))["id"]  # the token's member, kept per credentials
    return project.cfg.kankan_member_id


def recipients(project: Project, card_id: str) -> list[tuple[str, str]]:
    """(id, username) of the people to notify about a card."""
    me = kankan_member_id(project)
    creator = project.board.card_creator(card_id)
    if creator and creator[0] != me:
        return [creator]
    return [a for a in project.board.admins(max_age(turbo.poll_interval(project, "poll_seconds"))) if a[0] != me]


def members(project: Project, card_id: str) -> list[str] | None:
    """The card's member IDs other than kankan's account (one live card read); None when the card is gone.
    A read without ``idMembers`` raises: a missing field never reads as "no members"."""
    card = project.board.card(card_id, LIVE)
    if card is None:
        return None
    if card.member_ids is None:
        raise KankanError(Status.TRELLO_ERROR, "Trello card read: no idMembers")
    me = kankan_member_id(project)
    return [m for m in card.member_ids if m != me]


def had_members(project: Project, card_id: str) -> bool:
    """Whether the card's member actions name anyone but kankan's account: it had members at some time."""
    me = kankan_member_id(project)
    return any(m != me for m in project.board.member_history(card_id))


def ensure_members(project: Project, card_id: str, *, always: bool = False) -> bool:
    """Workflow F§14.1: with ``add_card_members`` on, or ``always`` (the `Alerts` card), a card without members that
    never had any gets the board's admins and normal members other than kankan's account. Returns True when nothing
    more is due; False after a Trello failure (logged: the caller goes on and a following notifying comment falls back to
    a mention)."""
    if not always and not project.settings.get("add_card_members"):
        return True
    try:
        current = members(project, card_id)
        if current is None or current or had_members(project, card_id):
            return True
        me = kankan_member_id(project)
        people = [(member_id, username) for member_id, username, kind
                  in project.board.members(max_age(turbo.poll_interval(project, "poll_seconds")))
                  if kind in ("admin", "normal") and member_id != me]
        failed: list[str] = []
        for member_id, username in people:  # each one tried: one refusal does not stop the others
            try:
                project.trello.add_card_member(card_id, member_id)
            except KankanError as err:
                failed.append(username)
                project.log("card_member_failed", card=card_id, member=username, error=err.message)
        project.log("card_members_added", card=card_id,
                    members=[username for _, username in people if username not in failed])
        return not failed
    except KankanError as err:
        project.log("card_members_failed", card=card_id, error=err.message)
        return False


def mention(project: Project, card_id: str) -> str:
    """``@user`` mentions for a comment on a card (workflow F§14.1): '' when the card has members (Trello notifies
    them) or had members that were all removed (the user chose silence); otherwise the recipients ('' if nobody can
    be found: the comment is still written). A failing read never silences: it falls back to the recipients."""
    try:
        current = members(project, card_id)
        if current:
            return ""
        if current is not None and had_members(project, card_id):
            project.log("mention_silenced", card=card_id)
            return ""
    except KankanError as err:
        project.log("members_read_failed", card=card_id, error=err.message)
    try:
        people = recipients(project, card_id)
    except KankanError as err:
        project.log("mention_failed", card=card_id, error=err.message)
        return ""
    return " ".join(f"@{username}" for _, username in people if username)


def cut(text: str, room: int) -> str:
    """``text`` cut to ``room`` characters, ending with ``TRUNCATED`` when something was left out."""
    return text if len(text) <= room else text[:room - len(TRUNCATED) - 1] + "\n" + TRUNCATED


def with_mention(project: Project, card_id: str, text: str, room: int | None = None) -> str:
    """The text of a notifying comment (card-members T§3) with the card's ``mention``, when there is one, as a
    paragraph of its own. With ``room``, the text is cut, never the mention, so that the whole fits."""
    who = mention(project, card_id)
    tail = f"\n\n{who}" if who else ""
    return (text if room is None else cut(text, room - len(tail))) + tail


def input_members(project: Project, fresh: Freshness | None = None) -> set[str]:
    """Ids of the board members whose comments and card attachments reach the agent: every member but kankan's
    own account (workflow F§14.3)."""
    members = {member_id for member_id, _, _ in project.board.members(fresh or LIVE)}  # pollers pass their interval
    return members - {kankan_member_id(project)}


def answers(project: Project, comments: Iterable[Comment], fresh: Freshness | None = None,
            recheck: bool = False) -> list[Comment]:
    """Comments the agent should receive: written by a board member other than kankan's account, without kankan's
    marker. Comments by people outside the board are never forwarded (open commenting would let anyone type into
    the agent's terminal). With ``recheck`` (a caller whose cursor moves past the comments it drops), an author
    missing from a kept roster is checked against the roster read live, so a member who joined after the kept read
    is not skipped for good (board-reads F§3)."""
    from kankan.trello import MARKER_PREFIX
    candidates = [c for c in comments if c.member_id != kankan_member_id(project) and f"`{MARKER_PREFIX}" not in c.text]
    if not candidates:
        return []
    members = input_members(project, fresh)
    if recheck and fresh is not None and not fresh.live and any(c.member_id not in members for c in candidates):
        members = input_members(project, LIVE)
    return [c for c in candidates if c.member_id in members]
