"""Read the optional Trello presence signal once per normal board snapshot."""

import hashlib
import hmac
import http.client
import json
import re
from collections.abc import Iterable
from urllib.parse import urlsplit

TRELLO_ID = re.compile(r"[0-9a-f]{24}")
MAX_RESPONSE_BYTES = 64 * 1024


def presence_bearer(bot_token: str, board_id: str, power_up_id: str) -> str:
    """Derive the credential to provision privately on the Worker."""
    if not TRELLO_ID.fullmatch(board_id) or not TRELLO_ID.fullmatch(power_up_id):
        raise ValueError("Use full Trello board and Power-Up IDs")
    message = f"kankan-trello-presence-v1:{board_id}:{power_up_id}"
    return hmac.new(bot_token.encode(), message.encode(), hashlib.sha256).hexdigest()


def read_open_cards(
    service_origin: str,
    board_id: str,
    power_up_id: str,
    bot_token: str,
    current_card_ids: Iterable[str],
    *,
    timeout: float = 2.0,
) -> set[str] | None:
    """Return matching open card IDs, or None when presence is unavailable."""
    if not bot_token or timeout <= 0:
        return None

    try:
        bearer = presence_bearer(bot_token, board_id, power_up_id)
        origin = urlsplit(service_origin)
        if (
            origin.scheme != "https"
            or not origin.hostname
            or origin.username is not None
            or origin.path not in ("", "/")
            or origin.query
            or origin.fragment
        ):
            return None

        connection = http.client.HTTPSConnection(origin.hostname, origin.port, timeout=timeout)
        try:
            connection.request(
                "GET",
                f"/v1/boards/{board_id}/open-cards",
                headers={"Authorization": f"Bearer {bearer}", "Accept": "application/json"},
            )
            with connection.getresponse() as response:
                if response.status != 200:
                    return None
                body = response.read(MAX_RESPONSE_BYTES + 1)
        finally:
            connection.close()
        if len(body) > MAX_RESPONSE_BYTES:
            return None
        payload = json.loads(body)
    except (OSError, ValueError, http.client.HTTPException, RecursionError):
        return None

    if not isinstance(payload, dict) or payload.get("boardId") != board_id:
        return None
    card_ids = payload.get("cardIds")
    if not isinstance(card_ids, list) or any(
        not isinstance(card_id, str) or not TRELLO_ID.fullmatch(card_id) for card_id in card_ids
    ):
        return None
    return set(card_ids).intersection(current_card_ids)
