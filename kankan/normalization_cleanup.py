"""Board-content cleanup for an already authorized normalization reset.

The caller owns the durable authorization and must fence publishers before invoking
this module. Each invocation performs one bounded inventory and deletion pass.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from kankan import attachments
from kankan.boardreader import LIVE
from kankan.errors import KankanError
from kankan.trello import Card

if TYPE_CHECKING:
    from kankan.project import Project


@dataclass(frozen=True)
class Obstacle:
    kind: str
    item_id: str
    detail: str


@dataclass(frozen=True)
class CleanupResult:
    complete: bool
    obstacles: tuple[Obstacle, ...]


def _bound_card(project: Project, card_id: str, short: str, board_id: str) -> Card | None:
    card = project.board.card(card_id, LIVE)
    if (card is None or card.id != card_id or card.short != short or card.board_id != board_id
            or board_id != project.cfg.board_id or card.closed):
        return None
    return card


def purge(project: Project, card_id: str, short: str, board_id: str, bot_id: str, *,
          notice_prefix: str = "") -> CleanupResult:
    """Remove current comments and bot-owned attachments from a bound, open card.

    Permission refusals become obstacles. Other failures propagate so the caller
    retries rather than recording an incomplete inventory as successful.
    """
    if not bot_id:
        return CleanupResult(False, (Obstacle("identity", card_id, "The configured account identity is unavailable."),))
    card = _bound_card(project, card_id, short, board_id)
    if card is None:
        return CleanupResult(False, (Obstacle("card", card_id, "Card is unavailable, archived, or on another board."),))
    obstacles: list[Obstacle] = []
    comments = project.board.live_comment_inventory(card_id)
    notices = {comment.id for comment in comments if notice_prefix and comment.member_id == bot_id
               and any(line.startswith(f"`kankan:{notice_prefix}") for line in comment.text.splitlines())}
    try:
        for comment in comments:
            if comment.id in notices:
                continue
            if _bound_card(project, card_id, short, board_id) is None:
                return CleanupResult(False, (Obstacle("card", card_id, "Card is no longer available on the bound board."),))
            try:
                project.trello.delete_comment(card_id, comment.id)
            except KankanError as err:
                if (err.data or {}).get("status") != 403:
                    raise
                obstacles.append(Obstacle("comment", comment.id,
                                          f"{card.url}#comment-{comment.id} by {comment.username or comment.member_id}"))
        for item in card.attachment_items:
            if item.member_id != bot_id:
                continue
            if _bound_card(project, card_id, short, board_id) is None:
                return CleanupResult(False, (Obstacle("card", card_id, "Card is no longer available on the bound board."),))
            try:
                project.trello.delete_attachment(card_id, item.id)
            except KankanError as err:
                if (err.data or {}).get("status") != 403:
                    raise
                obstacles.append(Obstacle("attachment", item.id, item.name))
    finally:
        project.board.invalidate_reset(card_id)

    if not attachments.discard(project.paths, short):
        obstacles.append(Obstacle("cache", short, "Attachment cache is busy or could not be removed."))
    current = _bound_card(project, card_id, short, board_id)
    if current is None:
        obstacles.append(Obstacle("card", card_id, "Card is no longer available on the bound board."))
        return CleanupResult(False, tuple(obstacles))
    remaining_comments = project.board.live_comment_inventory(card_id)
    remaining_attachments = [item for item in current.attachment_items if item.member_id == bot_id]
    if obstacles or remaining_attachments or any(comment.id not in notices for comment in remaining_comments):
        return CleanupResult(False, tuple(obstacles))
    for comment in remaining_comments:
        if _bound_card(project, card_id, short, board_id) is None:
            return CleanupResult(False, ())
        try:
            project.trello.delete_comment(card_id, comment.id)
        except KankanError as err:
            if (err.data or {}).get("status") != 403:
                raise
            obstacles.append(Obstacle("comment", comment.id,
                                      f"{current.url}#comment-{comment.id} by {comment.username or comment.member_id}"))
    if remaining_comments:
        project.board.invalidate_reset(card_id)
    if obstacles:
        return CleanupResult(False, tuple(obstacles))
    return CleanupResult(not project.board.live_comment_inventory(card_id), ())
