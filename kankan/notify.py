"""Who kankan notifies and whose comments it forwards (spec §14.2, §14.3).

kankan acts through its own Trello account (the token owner). It mentions the human behind a card: the card's
creator, or the board's admins when kankan itself created the card (or the creator is unknown). Every comment not
written by kankan's account is an answer for the agent.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

from kankan.boardreader import LIVE, Freshness, max_age
from kankan.errors import KankanError
from kankan.trello import Comment

if TYPE_CHECKING:
    from kankan.project import Project


def kankan_member_id(project: Project) -> str:
    """The id of kankan's own Trello account (recorded by init; read from Trello for older configurations)."""
    if not project.cfg.kankan_member_id:
        me = project.board.me(max_age(86400))  # the token's member, kept per credentials
        project.cfg.kankan_member_id, project.cfg.kankan_username = me["id"], me["username"]
    return project.cfg.kankan_member_id


def recipients(project: Project, card_id: str) -> list[tuple[str, str]]:
    """(id, username) of the people to notify about a card."""
    me = kankan_member_id(project)
    creator = project.board.card_creator(card_id)
    if creator and creator[0] != me:
        return [creator]
    return [a for a in project.board.admins(max_age(project.cfg.poll_seconds)) if a[0] != me]


def mention(project: Project, card_id: str) -> str:
    """``@user`` mentions for a card ('' if nobody can be found: the comment is still written)."""
    try:
        people = recipients(project, card_id)
    except KankanError as err:
        project.log("mention_failed", card=card_id, error=err.message)
        return ""
    return " ".join(f"@{username}" for _, username in people if username)


def input_members(project: Project, fresh: Freshness | None = None) -> set[str]:
    """Ids of the board members whose comments and card attachments reach the agent: every member but kankan's
    own account (spec §13.3, §14.3)."""
    members = {member_id for member_id, _, _ in project.board.members(fresh or LIVE)}  # pollers pass their interval
    return members - {kankan_member_id(project)}


def answers(project: Project, comments: Iterable[Comment], fresh: Freshness | None = None) -> list[Comment]:
    """Comments the agent should receive: written by a board member other than kankan's account, without kankan's
    marker. Comments by people outside the board are never forwarded (open commenting would let anyone type into
    the agent's terminal)."""
    from kankan.trello import MARKER_PREFIX
    candidates = [c for c in comments if c.member_id != kankan_member_id(project) and f"`{MARKER_PREFIX}" not in c.text]
    if not candidates:
        return []
    members = input_members(project, fresh)
    return [c for c in candidates if c.member_id in members]
