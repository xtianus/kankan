"""In-memory fake of the subset of the Trello REST API that kankan uses.

Runs an HTTP server on 127.0.0.1 in a background thread. Tests drive it through
the REST API (via TrelloClient) and through helper methods that play the human
user (``add_card``, ``user_move``, ``user_comment``...). Faults can be injected
per request with ``inject``.
"""

from __future__ import annotations

import collections
import copy
import email.parser
import email.policy
import itertools
import json
import re
import secrets
import string
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

KEY = "fakekey0123456789abcdef0123456789"
TOKEN = "faketoken" + "0" * 55
_UNSET: object = object()


class _Raw:
    """A non-JSON response body: an attachment download."""

    def __init__(self, att_id: str, content: bytes, mime_type, omit_length: bool):
        self.att_id, self.content, self.mime_type, self.omit_length = att_id, content, mime_type, omit_length


def _short() -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(8))


class FakeTrello:
    def __init__(self, key: str = KEY, token: str = TOKEN):
        self.key, self.token = key, token
        self.lock = threading.RLock()
        self._ids = itertools.count(1)
        self.request_count = 0
        self.requests = []  # (method, path)
        self.request_params = []  # (method, path, query parameters)
        self.faults = []  # [method, regex, fault, remaining]
        self.redirects = []  # [method, regex, location]: 302 to any matching request
        self.auth_log = []  # (method, path, has_auth)
        self.downloads = collections.Counter()  # attachment id -> complete downloads served
        self.contents = {}  # attachment id -> (bytes, mime type): kept out of ``state`` (JSON)
        self.download_redirects = {}  # attachment id -> Location
        self.omit_length = set()  # attachment ids served without Content-Length
        self.timeout_delay = 0.6
        self.response_delay = 1.0  # the "delay" fault: the request is served normally after this many seconds
        self.response_date = "auto"
        self.shuffled_comment_ids = False  # comment IDs of one second out of creation order, as on Trello
        self.rename_updates_activity = True
        self.put_card_omits_checklists = False
        self._last_now = None
        self.clock_offset = timedelta(0)  # how far the server's clock is ahead: ``pass_time``
        # C1 with nested comment actions (alerts T§30.2 step 4): "serve" as Trello does, "refuse" (400) or "ignore"
        # (answered without ``actions``), for the client's fallback
        self.nested_comments = "serve"
        # the board-wide read of comments and check-item changes (fast-poll T§2): True answers 400
        self.refuse_board_activity = False
        # the board-wide read of all actions (turbo-mode T§5.1): True answers 400
        self.refuse_board_user_activity = False
        # B3 with nested memberships (board-reads T§5.1): "serve", "refuse" (400) or "ignore" (answered without them)
        self.board_memberships = "serve"
        # B3 with pluginData=true (turbo-mode T§5.2): "serve", "refuse" (400) or "ignore" (answered without it)
        self.board_plugin_data = "serve"
        # B3 with card_pluginData=true (trello-power-up T§3.2): "serve", "refuse" (400) or "ignore" (answered without)
        self.card_plugin_data = "serve"
        # B10, the board's Power-Ups (trello-power-up T§3.3): True answers 400
        self.refuse_board_plugins = False
        self.workspace_board_limit = None
        self.board_list_limit = None
        self.nested_reads = 0  # card reads answered with nested comments
        self.me = {"id": self.new_id(), "username": "kankanbot", "fullName": "Kankan Bot"}  # the token owner
        self.owner = {"id": self.new_id(), "username": "boardowner", "fullName": "Board Owner"}  # the human
        self.members = {self.me["id"]: self.me, self.owner["id"]: self.owner}
        self.state = {"boards": {}, "lists": {}, "cards": {}, "labels": {}, "comments": {}, "checklists": {}}
        self.prev_state = copy.deepcopy(self.state)
        self.server = None
        self.thread = None

    # ---------------------------------------------------------------- lifecycle
    def __enter__(self):
        handler = self._make_handler()
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)  # fast shutdown
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    # ---------------------------------------------------------------- helpers
    def new_id(self) -> str:
        return f"{0x5f000000 + next(self._ids):024x}"

    def inject(self, method: str, path_regex: str, fault: str, times: int = 1, *, skip: int = 0,
               retry_after: object = _UNSET) -> None:
        """Inject a fault after allowing the first ``skip`` matching requests through.

        For ``fault == "429"``, ``retry_after`` defaults to ``"1"``; pass ``None`` to omit the header, or a string
        (seconds or HTTP date) to send that ``Retry-After`` value.
        """
        with self.lock:
            pattern = re.compile(path_regex)
            if skip:
                self.faults.append([method.upper(), pattern, None, skip, _UNSET])
            self.faults.append([method.upper(), pattern, fault, times, retry_after])

    def set_board_plugin_data(self, board_id: str, plugin_id: str, value: dict, *,
                              scope: str = "board", access: str = "shared") -> dict:
        """Store or replace a board ``pluginData`` entry (turbo-mode T§5.2)."""
        with self.lock:
            board = self.state["boards"][board_id]
            entries = board.setdefault("pluginData", [])
            encoded = json.dumps(value) if isinstance(value, dict) else value
            for entry in entries:
                if entry.get("idPlugin") == plugin_id and entry.get("scope") == scope and entry.get("access") == access:
                    entry["value"] = encoded
                    return entry
            entry = {"id": self.new_id(), "idPlugin": plugin_id, "scope": scope, "access": access,
                     "idModel": board_id, "value": encoded}
            entries.append(entry)
            return entry

    def set_card_plugin_data(self, card_id: str, plugin_id: str, value: dict, *,
                             scope: str = "card", access: str = "shared") -> dict:
        """Store or replace a card ``pluginData`` entry (trello-power-up T§3.2); a string ``value`` is kept as it is.
        As on Trello, the card's last activity does not move."""
        with self.lock:
            entries = self.state.setdefault("card_plugin_data", {}).setdefault(card_id, [])
            encoded = json.dumps(value) if isinstance(value, dict) else value
            for entry in entries:
                if entry.get("idPlugin") == plugin_id and entry.get("scope") == scope and entry.get("access") == access:
                    entry["value"] = encoded
                    return entry
            entry = {"id": self.new_id(), "idPlugin": plugin_id, "scope": scope, "access": access,
                     "idModel": card_id, "value": encoded}
            entries.append(entry)
            return entry

    def add_board_plugin(self, board_id: str, plugin_id: str, name: str, connector_url: str, *,
                         enabled: bool = True) -> dict:
        """Add or replace a Power-Up of the board (trello-power-up T§3.3)."""
        with self.lock:
            plugins = self.state.setdefault("board_plugins", {}).setdefault(board_id, {})
            plugins[plugin_id] = {"id": plugin_id, "name": name, "iframeConnectorUrl": connector_url,
                                  "enabled": enabled}
            return plugins[plugin_id]

    def pass_time(self, seconds: float) -> None:
        """Let ``seconds`` pass on the server's clock: what is already recorded becomes that much older, and later
        dates and ``Date`` headers come after it, so the order of everything stays."""
        with self.lock:
            self.clock_offset += timedelta(seconds=seconds)

    def _now(self) -> str:
        """Trello's dates have milliseconds; here they also strictly increase, so no two actions tie."""
        now = datetime.now(timezone.utc) + self.clock_offset
        now = now.replace(microsecond=now.microsecond // 1000 * 1000)
        if self._last_now is not None and now <= self._last_now:
            now = self._last_now + timedelta(milliseconds=1)
        self._last_now = now
        return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"

    def _comment_id(self) -> str:
        if not self.shuffled_comment_ids:
            return self.new_id()
        return f"{int(datetime.now(timezone.utc).timestamp()):08x}{secrets.token_hex(8)}"

    def _point(self, value: str) -> str:
        """A ``since``/``before`` value as a date: an action ID resolves to its date, a deleted one to the start of
        the second in its ID (observed on Trello); anything else is an ISO date."""
        if re.fullmatch(r"[0-9a-f]{24}", value):
            action = self.state["comments"].get(value)
            if action is not None:
                return action["date"]
            created = next((c for c in self.state.get("creations", {}).values() if c.get("id") == value), None)
            if created is not None:
                return created["date"]
            return datetime.fromtimestamp(int(value[:8], 16), timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
        return value

    def _action_page(self, actions, p: dict):
        """A page of actions as Trello serves them: newest first by date, ``since``/``before`` exclusive, ``limit`` at
        most 1000."""
        limit = int(p.get("limit", 50))
        if limit > 1000:
            return 400, "invalid value for limit"
        rows = sorted(actions, key=lambda c: (c["date"], c["id"]), reverse=True)
        if p.get("since"):
            since = self._point(p["since"])
            rows = [c for c in rows if c["date"] > since]
        if p.get("before"):
            before = self._point(p["before"])
            rows = [c for c in rows if c["date"] < before]
        return 200, [copy.deepcopy(c) for c in rows[:limit]]

    def _memberships_out(self, board: dict) -> list:
        out = []
        for m in board.get("memberships", []):
            member = self.members[m["idMember"]]
            out.append({"idMember": m["idMember"], "memberType": m["memberType"],
                        "member": {"id": member["id"], "username": member["username"]}})
        return out

    def _comment_actions(self, card_ids, p: dict):
        return self._action_page((c for c in self.state["comments"].values() if c["data"]["card"]["id"] in card_ids), p)

    # Card actions other than comments (v0.2 control cards and user-closed cards): ``updateCheckItemStateOnCard`` and the
    # ``updateCard`` that moves a card between lists (``data.old.idList``, ``listBefore``, ``listAfter``), recorded
    # whoever acts: the API (kankan's account, ``me``) or a person (``user_*``, ``owner``).
    ACTION_FILTERS = ("updateCheckItemStateOnCard", "updateCard:idList")

    def _record_action(self, card: dict, kind: str, by: str, data: dict) -> None:
        board = self.state["boards"].get(card["idBoard"], {})
        action = {"id": self.new_id(), "type": kind, "idMemberCreator": by, "date": self._now(),
                  "data": {"card": {"id": card["id"], "name": card["name"]},
                           "board": {"id": card["idBoard"], "name": board.get("name", "")}, **data},
                  "memberCreator": {"id": by, "username": self.members.get(by, {}).get("username", "")}}
        self.state.setdefault("card_actions", {}).setdefault(card["id"], []).append(action)

    def _record_list_move(self, card: dict, before_id: str, by: str) -> None:
        if before_id == card["idList"]:
            return
        lists = self.state["lists"]
        self._record_action(card, "updateCard", by, {
            "listBefore": {"id": before_id, "name": lists.get(before_id, {}).get("name", "")},
            "listAfter": {"id": card["idList"], "name": lists.get(card["idList"], {}).get("name", "")},
            "old": {"idList": before_id}})

    def _set_item_state(self, card: dict, checklist: dict, item: dict, state: str, by: str) -> None:
        if item["state"] == state:
            return
        item["state"] = state
        card["dateLastActivity"] = self._now()
        self._record_action(card, "updateCheckItemStateOnCard", by, {
            "checkItem": {"id": item["id"], "name": item["name"], "state": state},
            "checklist": {"id": checklist["id"], "name": checklist["name"]}})

    def _card_actions(self, card_id: str, p: dict):
        kinds = set(p["filter"].split(","))
        rows = [a for a in self.state.get("card_actions", {}).get(card_id, [])
                if a["type"] in kinds or (a["type"] == "updateCard" and "updateCard:idList" in kinds
                                          and "idList" in a["data"].get("old", {}))]
        return self._action_page(rows, p)

    def user_edit_comment(self, comment_id: str, text: str) -> None:
        """An edit in the Trello UI: the action's text changes, its date stays, no new action."""
        with self.lock:
            self.state["comments"][comment_id]["data"]["text"] = text

    def user_delete_comment(self, comment_id: str) -> None:
        with self.lock:
            self.state["comments"].pop(comment_id, None)

    def add_board(self, name: str = "board", desc: str = "", url_slug: str = None) -> dict:
        with self.lock:
            board = {"id": self.new_id(), "name": name, "desc": desc, "shortLink": _short(), "closed": False,
                     "idMemberCreator": self.owner["id"], "memberships": [{"idMember": self.owner["id"], "memberType": "admin"},
                                     {"idMember": self.me["id"], "memberType": "normal"}]}
            board["url"] = f"https://trello.com/b/{board['shortLink']}/{url_slug if url_slug is not None else name}"
            board["shortUrl"] = f"https://trello.com/b/{board['shortLink']}"
            self.state["boards"][board["id"]] = board
            return board

    def add_list(self, board_id: str, name: str, closed: bool = False) -> dict:
        with self.lock:
            pos = 1024 * (1 + sum(1 for l in self.state["lists"].values() if l["idBoard"] == board_id))
            lst = {"id": self.new_id(), "name": name, "closed": closed, "pos": pos, "idBoard": board_id}
            self.state["lists"][lst["id"]] = lst
            return lst

    def add_label(self, board_id: str, name: str, color: str = "red") -> dict:
        with self.lock:
            label = {"id": self.new_id(), "name": name, "color": color, "idBoard": board_id}
            self.state["labels"][label["id"]] = label
            return label

    def add_card(self, list_id: str, name: str = "card", desc: str = "Card specification.", pos: float = None, creator: str = None) -> dict:
        with self.lock:
            lst = self.state["lists"][list_id]
            short = _short()
            if pos is None:
                pos = 1 + max([c["pos"] for c in self.state["cards"].values() if c["idList"] == list_id] or [0]) + 1000
            card = {"id": self.new_id(), "name": name, "desc": desc, "idBoard": lst["idBoard"], "idList": list_id,
                    "pos": pos, "idLabels": [], "shortLink": short,
                    "url": f"https://trello.com/c/{short}/1-{re.sub('[^a-z0-9]+', '-', name.lower())}",
                    "closed": False, "dateLastActivity": self._now(), "attachments": [],
                    "idMemberCreator": creator or self.owner["id"], "idMembers": []}
            self.state["cards"][card["id"]] = card
            # the creation action keeps the list the card was created in, whatever moves it later (Inspector T§3)
            self.state.setdefault("creations", {})[card["id"]] = {"list": list_id, "date": self._now(),
                                                                  "board": lst["idBoard"], "by": card["idMemberCreator"],
                                                                  "id": self.new_id()}
            return card

    def _next_attachment_pos(self, card_id: str) -> float:
        return 16384 * (1 + len(self.state["cards"][card_id]["attachments"]))

    def add_attachment(self, card_id: str, url: str, name: str = None, member_id: str = None) -> dict:
        """A link attachment, as Trello reports it (no size, empty MIME type)."""
        with self.lock:
            by = member_id or self.owner["id"]
            att_name = name if name is not None else url
            attachment = {"id": self.new_id(), "name": att_name, "fileName": None, "url": url,
                          "bytes": None, "mimeType": "", "idMember": by, "isUpload": False,
                          "date": self._now(), "pos": self._next_attachment_pos(card_id)}
            card = self.state["cards"][card_id]
            card["attachments"].append(attachment)
            self._record_action(card, "addAttachmentToCard", by,
                                {"attachment": {"id": attachment["id"], "name": att_name, "url": url}})
            return attachment

    def upload(self, card_id: str, file_name: str, content: bytes, mime_type: str = None, member_id: str = None,
               name: str = None, url: str = None, bytes_reported="actual") -> dict:
        """An uploaded file; ``bytes_reported`` is the size Trello reports ("actual", None or a number)."""
        with self.lock:
            att_id = self.new_id()
            by = member_id or self.owner["id"]
            att_name = name if name is not None else file_name
            attachment = {"id": att_id, "name": att_name, "fileName": file_name,
                          "url": url or f"https://trello.com/1/cards/{card_id}/attachments/{att_id}/download/"
                                        f"{quote(file_name, safe='')}",
                          "bytes": len(content) if bytes_reported == "actual" else bytes_reported,
                          "mimeType": mime_type, "idMember": by, "isUpload": True,
                          "date": self._now(), "pos": self._next_attachment_pos(card_id)}
            card = self.state["cards"][card_id]
            card["attachments"].append(attachment)
            self.contents[att_id] = (content, mime_type)
            self._record_action(card, "addAttachmentToCard", by,
                                {"attachment": {"id": att_id, "name": att_name, "url": attachment["url"]}})
            return attachment

    def remove_attachment(self, card_id: str, att_id: str) -> None:
        with self.lock:
            card = self.state["cards"][card_id]
            removed = next((a for a in card["attachments"] if a["id"] == att_id), None)
            card["attachments"] = [a for a in card["attachments"] if a["id"] != att_id]
            self.contents.pop(att_id, None)
            if removed is not None:
                self._record_action(card, "deleteAttachmentFromCard", self.owner["id"],
                                    {"attachment": {"id": att_id, "name": removed.get("name", "")}})

    def redirect_download(self, att_id: str, location: str) -> None:
        with self.lock:
            self.download_redirects[att_id] = location

    def redirect_route(self, method: str, path_regex: str, location: str) -> None:
        with self.lock:
            self.redirects.append([method.upper(), re.compile(path_regex), location])

    def download_omit_length(self, att_id: str) -> None:
        with self.lock:
            self.omit_length.add(att_id)

    def join_board(self, board_id: str, member_id: str) -> None:
        with self.lock:
            memberships = self.state["boards"][board_id]["memberships"]
            if all(m["idMember"] != member_id for m in memberships):
                memberships.append({"idMember": member_id, "memberType": "normal"})

    def add_board_member(self, board_id: str, member: dict, member_type: str = "normal") -> None:
        """A person joining the board as ``member_type`` (admin, normal, observer)."""
        with self.lock:
            self.members[member["id"]] = member
            self.state["boards"][board_id]["memberships"].append({"idMember": member["id"], "memberType": member_type})

    def _member_action(self, card: dict, kind: str, member_id: str, by: str) -> None:
        self.state.setdefault("member_actions", {}).setdefault(card["id"], []).append(
            {"id": self.new_id(), "type": kind, "idMemberCreator": by, "date": self._now(),
             "data": {"idMember": member_id, "card": {"id": card["id"]}}})

    def user_add_card_member(self, card_id: str, member_id: str) -> None:
        """A person adding a member to a card in the Trello UI."""
        with self.lock:
            card = self.state["cards"][card_id]
            card.setdefault("idMembers", []).append(member_id)
            self._member_action(card, "addMemberToCard", member_id, self.owner["id"])

    def user_remove_card_member(self, card_id: str, member_id: str) -> None:
        with self.lock:
            card = self.state["cards"][card_id]
            card["idMembers"] = [m for m in card.get("idMembers", []) if m != member_id]
            self._member_action(card, "removeMemberFromCard", member_id, self.owner["id"])

    def leave_board(self, board_id: str, member_id: str) -> None:
        with self.lock:
            board = self.state["boards"][board_id]
            board["memberships"] = [m for m in board["memberships"] if m["idMember"] != member_id]

    def user_move(self, card_id: str, list_id: str, member_id: str = None) -> None:
        with self.lock:
            card = self.state["cards"][card_id]
            before, card["idList"] = card["idList"], list_id
            self._record_list_move(card, before, member_id or self.owner["id"])

    def user_rename(self, card_id: str, name: str) -> dict:
        with self.lock:
            card = self.state["cards"][card_id]
            old_name = card["name"]
            card["name"] = name
            card["dateLastActivity"] = self._now()
            self._record_action(card, "updateCard", self.owner["id"], {"old": {"name": old_name}})
            return card

    def user_tick_check_item(self, card_id: str, item_id: str, ticked: bool = True, member_id: str = None) -> None:
        """A person ticking (or unticking) a check item in the Trello UI: the state changes and the action is recorded."""
        with self.lock:
            card = self.state["cards"][card_id]
            for checklist in self.state["checklists"].values():
                for item in checklist["checkItems"]:
                    if checklist["idCard"] == card_id and item["id"] == item_id:
                        self._set_item_state(card, checklist, item, "complete" if ticked else "incomplete",
                                             member_id or self.owner["id"])
                        return
            raise KeyError(item_id)

    def user_label(self, card_id: str, label_id: str, add: bool = True) -> None:
        with self.lock:
            card = self.state["cards"][card_id]
            labels = card["idLabels"]
            if add and label_id not in labels:
                labels.append(label_id)
                self._record_action(card, "addLabelToCard", self.owner["id"], {"idLabel": label_id})
            elif not add and label_id in labels:
                labels.remove(label_id)
                self._record_action(card, "removeLabelFromCard", self.owner["id"], {"idLabel": label_id})

    def user_archive(self, card_id: str) -> None:
        with self.lock:
            card = self.state["cards"][card_id]
            old_closed = card["closed"]
            card["closed"] = True
            self._record_action(card, "updateCard", self.owner["id"], {"old": {"closed": old_closed}})

    def user_delete(self, card_id: str) -> None:
        with self.lock:
            self.state["cards"].pop(card_id, None)

    def add_member(self, username: str) -> dict:
        member = {"id": self.new_id(), "username": username, "fullName": username}
        self.members[member["id"]] = member
        return member

    def user_comment(self, card_id: str, text: str, member_id: str = None, date: str = None) -> dict:
        """A person's comment; ``date`` sets its date (several comments can then share a millisecond)."""
        with self.lock:
            comment = self._comment(card_id, text, member_id or self.owner["id"])
            if date is not None:
                comment["date"] = date
            return comment

    def _comment(self, card_id: str, text: str, member_id: str) -> dict:
        member = self.members[member_id]
        comment = {"id": self._comment_id(), "idMemberCreator": member_id, "type": "commentCard", "date": self._now(),
                   "data": {"text": text, "card": {"id": card_id}}, "memberCreator": {"id": member_id, "username": member["username"]}}
        self.state["comments"][comment["id"]] = comment
        return comment

    def member_reads(self) -> int:
        """Reads of the board's members: B6, or B3 with the nested memberships (board-reads T§5)."""
        with self.lock:
            return sum(1 for m, p, q in self.request_params if m == "GET" and
                       (p.endswith("/memberships") or (p.startswith("/1/boards/") and q.get("memberships") == "all")))

    def card_comments(self, card_id: str) -> list:
        with self.lock:
            return [c["data"]["text"] for c in sorted(self.state["comments"].values(), key=lambda c: (c["date"], c["id"]))
                    if c["data"]["card"]["id"] == card_id]

    def card_list(self, card_id: str) -> str:
        return self.state["cards"][card_id]["idList"]

    def list_by_name(self, board_id: str, name: str) -> list:
        return [l for l in self.state["lists"].values() if l["idBoard"] == board_id and l["name"] == name and not l["closed"]]

    def label_by_name(self, board_id: str, name: str) -> list:
        return [l for l in self.state["labels"].values() if l["idBoard"] == board_id and l["name"] == name]

    # ---------------------------------------------------------------- HTTP
    def _make_handler(self):
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args):
                pass

            def date_time_string(self, timestamp=None):
                if fake.response_date != "auto":
                    return fake.response_date or ""
                if timestamp is None:
                    timestamp = time.time() + fake.clock_offset.total_seconds()
                return super().date_time_string(timestamp)

            def _handle(self, method):
                parsed = urlparse(self.path)
                params = {k: v[-1] for k, v in parse_qs(parsed.query).items()}
                length = int(self.headers.get("Content-Length") or 0)
                if length:
                    body = self.rfile.read(length)
                    content_type = self.headers.get("Content-Type", "")
                    if content_type.startswith("multipart/form-data"):
                        params.update(_multipart(content_type, body))
                    else:
                        try:
                            params.update(json.loads(body))
                        except ValueError:
                            params.update({k: v[-1] for k, v in parse_qs(body.decode()).items()})
                auth = self.headers.get("Authorization", "")
                with fake.lock:
                    fake.request_count += 1
                    fake.requests.append((method, parsed.path))
                    fake.request_params.append((method, parsed.path, dict(params)))
                    fake.auth_log.append((method, parsed.path, bool(auth)))
                    fault = None
                    retry_after = _UNSET
                    for entry in fake.faults:
                        if entry[3] > 0 and entry[0] == method and entry[1].search(parsed.path):
                            entry[3] -= 1
                            fault = entry[2]
                            retry_after = entry[4] if len(entry) > 4 else _UNSET
                            break
                    redirect = next((r[2] for r in fake.redirects if r[0] == method and r[1].search(parsed.path)), None)
                if redirect is not None:
                    return self._redirect(redirect)
                if fault == "delay":  # a slow Trello: served normally, late (the fake's lock is not held)
                    time.sleep(fake.response_delay)
                    fault = None
                if fault == "timeout":
                    time.sleep(fake.timeout_delay)
                    self.close_connection = True
                    return
                if fault in ("400", "401", "403"):
                    return self._send(int(fault), "injected")
                if fault == "too_many_lists":
                    return self._send(403, "BOARD_TOO_MANY_LISTS")
                if fault == "too_many_lists_json":
                    return self._send(403, {"message": "Board has too many lists", "error": "BOARD_TOO_MANY_LISTS"})
                if fault in ("500", "503", "429"):
                    headers = {}
                    if fault == "429":
                        value = "1" if retry_after is _UNSET else retry_after
                        if value is not None:
                            headers["Retry-After"] = str(value)
                    return self._send(int(fault), {"message": "injected"}, headers)
                if fault == "404":  # a hostile server echoing the credential in its error body
                    return self._send(404, {"message": "not found", "echo": auth})
                if f'oauth_consumer_key="{fake.key}"' not in auth or f'oauth_token="{fake.token}"' not in auth:
                    return self._send(401, "invalid token")
                with fake.lock:
                    if fault == "stale_read" and method == "GET":
                        saved = fake.state
                        fake.state = fake.prev_state
                        try:
                            status, payload = fake.route(method, parsed.path, params)
                        finally:
                            fake.state = saved
                    else:
                        if method != "GET":
                            fake.prev_state = copy.deepcopy(fake.state)
                        status, payload = fake.route(method, parsed.path, params)
                if fault == "late_success":
                    time.sleep(fake.timeout_delay)
                    self.close_connection = True
                    return
                if status == 302:
                    return self._redirect(payload)
                if isinstance(payload, _Raw):
                    return self._send_raw(payload, truncate=fault == "truncate")
                self._send(status, payload, truncate=fault == "truncate")

            def _redirect(self, location):
                self.send_response(302)
                self.send_header("Location", location)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def _send(self, status, payload, headers=None, truncate=False):
                data = json.dumps(payload).encode() if not isinstance(payload, str) else payload.encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self._write(data, truncate)

            def _send_raw(self, raw, truncate=False):
                self.send_response(200)
                self.send_header("Content-Type", raw.mime_type or "application/octet-stream")
                if raw.omit_length:
                    self.send_header("Connection", "close")
                    self.close_connection = True
                else:
                    self.send_header("Content-Length", str(len(raw.content)))
                self.end_headers()
                # counted before the bytes go out, so a client that has read them all always sees the count;
                # taken back when the write fails
                if not truncate:
                    with fake.lock:
                        fake.downloads[raw.att_id] += 1
                if not self._write(raw.content, truncate) and not truncate:
                    with fake.lock:
                        fake.downloads[raw.att_id] -= 1

            def _write(self, data, truncate):
                """Send ``data`` (only its first half and close, if ``truncate``); True when all was sent."""
                if truncate:
                    data = data[:len(data) // 2]
                    self.close_connection = True
                try:
                    self.wfile.write(data)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    return False
                return not truncate

            def do_GET(self):
                self._handle("GET")

            def do_POST(self):
                self._handle("POST")

            def do_PUT(self):
                self._handle("PUT")

            def do_DELETE(self):
                self._handle("DELETE")

        return Handler

    # ---------------------------------------------------------------- routing
    def _find(self, kind: str, id_or_short: str):
        obj = self.state[kind].get(id_or_short)
        if obj is None:
            for candidate in self.state[kind].values():
                if candidate.get("shortLink") == id_or_short:
                    return candidate
        return obj

    def _card_out(self, card: dict, attachments: bool, checklists: bool = True, attachment_fields: str = "",
                  fields: str = "") -> dict:
        # idMembers only when the read asks for it, as on Trello: a read without it must never mean "no members"
        out = {k: v for k, v in card.items() if k not in ("attachments", "idMembers")}
        if "idMembers" in fields.split(","):
            out["idMembers"] = list(card.get("idMembers", []))
        if attachments:
            fields = [f for f in attachment_fields.split(",") if f]
            out["attachments"] = [{k: v for k, v in a.items() if not fields or k == "id" or k in fields}
                                  for a in card["attachments"]]
        if checklists:
            out["checklists"] = [copy.deepcopy(c) for c in self.state["checklists"].values() if c["idCard"] == card["id"]]
        return out

    def _at_list_limit(self, board_id: str) -> bool:
        return (self.board_list_limit is not None and
                sum(lst["idBoard"] == board_id for lst in self.state["lists"].values()) >= self.board_list_limit)

    def route(self, method: str, path: str, p: dict):
        parts = path.strip("/").split("/")
        if parts[0] != "1":
            return 404, "not found"
        parts = parts[1:]
        st = self.state
        if parts == ["members", "me"] and method == "GET":
            return 200, self.me
        if parts[0] == "members" and len(parts) == 2 and method == "GET":
            for member in self.members.values():
                if member["username"] == parts[1] or member["id"] == parts[1]:
                    return 200, member
            return 404, "member not found"
        if parts == ["members", "me", "boards"] and method == "GET":
            fields = p.get("fields", "").split(",")
            return 200, [{k: v for k, v in board.items() if k == "id" or k in fields}
                         for board in st["boards"].values()
                         if any(m["idMember"] == self.me["id"] for m in board.get("memberships", []))
                         and (p.get("filter") == "all" or not board["closed"])]
        if parts == ["boards"] and method == "POST":
            if (self.workspace_board_limit is not None and
                    sum(b.get("idMemberCreator") == self.me["id"] for b in st["boards"].values()) >= self.workspace_board_limit):
                return 403, "WORKSPACE_TOO_MANY_BOARDS"
            board = self.add_board(p["name"], p.get("desc", ""))
            board["idMemberCreator"] = self.me["id"]
            board["memberships"] = [{"idMember": self.me["id"], "memberType": "admin"}]
            return 200, board
        if parts[0] == "boards":
            board = self._find("boards", parts[1])
            if board is None:
                return 404, "board not found"
            if len(parts) == 2 and method == "GET":
                out = {"id": board["id"], "name": board["name"], "desc": board["desc"],
                       "shortLink": board["shortLink"], "url": board["url"]}
                fields = p.get("fields", "").split(",")
                for field in ("shortUrl", "idMemberCreator"):
                    if field in fields and field in board:
                        out[field] = board[field]
                if p.get("lists"):
                    out["lists"] = [{k: l[k] for k in ("id", "name", "closed", "pos")}
                                    for l in st["lists"].values() if l["idBoard"] == board["id"]
                                    and (p["lists"] == "all" or not l["closed"])]
                if p.get("cards"):
                    out["cards"] = [self._card_out(c, p.get("card_attachments") == "true", checklists=False, fields=p.get("card_fields", ""),
                                                   attachment_fields=p.get("card_attachment_fields", ""))
                                    for c in st["cards"].values() if c["idBoard"] == board["id"] and not c["closed"]]
                if p.get("checklists"):
                    out["checklists"] = [copy.deepcopy(c) for c in st["checklists"].values() if st["cards"].get(c["idCard"], {}).get("idBoard") == board["id"]]
                if p.get("memberships") == "all" and self.board_memberships != "ignore":
                    if self.board_memberships == "refuse":
                        return 400, "invalid value for memberships"
                    out["memberships"] = self._memberships_out(board)
                if p.get("pluginData") == "true" and self.board_plugin_data != "ignore":
                    if self.board_plugin_data == "refuse":
                        return 400, "invalid value for pluginData"
                    out["pluginData"] = copy.deepcopy(board.get("pluginData", []))
                if p.get("card_pluginData") == "true" and self.card_plugin_data != "ignore":
                    if self.card_plugin_data == "refuse":
                        return 400, "invalid value for card_pluginData"
                    for row in out.get("cards", []):
                        row["pluginData"] = copy.deepcopy(st.get("card_plugin_data", {}).get(row["id"], []))
                if p.get("labels"):
                    limit = int(p.get("labels_limit", 50))
                    out["labels"] = [{k: l[k] for k in ("id", "name", "color")}
                                     for l in st["labels"].values() if l["idBoard"] == board["id"]][:limit]
                return 200, out
            if len(parts) == 2 and method == "DELETE":
                with self.lock:
                    del st["boards"][board["id"]]
                    for kind in ("lists", "cards", "labels"):
                        for key in [k for k, v in st[kind].items() if v.get("idBoard") == board["id"]]:
                            del st[kind][key]
                return 200, {}
            if len(parts) == 2 and method == "PUT":
                if "desc" in p:
                    board["desc"] = p["desc"]
                return 200, board
            if (len(parts) == 3 and parts[2] == "actions" and method == "GET"
                    and set(p.get("filter", "").split(",")) == {"commentCard", "updateCheckItemStateOnCard"}):
                if self.refuse_board_activity:
                    return 400, "invalid value for filter"
                ids = {c["id"] for c in st["cards"].values() if c["idBoard"] == board["id"]}
                rows = [c for c in st["comments"].values() if c["data"]["card"]["id"] in ids]
                for card_id in ids:
                    rows += [a for a in st.get("card_actions", {}).get(card_id, [])
                             if a["type"] == "updateCheckItemStateOnCard"]
                return self._action_page(rows, p)
            if len(parts) == 3 and parts[2] == "actions" and method == "GET" and p.get("filter") == "all":
                if self.refuse_board_user_activity:
                    return 400, "invalid value for filter"
                ids = {c["id"] for c in st["cards"].values() if c["idBoard"] == board["id"]}
                rows = [c for c in st["comments"].values() if c["data"]["card"]["id"] in ids]
                for card_id in ids:
                    rows += list(st.get("card_actions", {}).get(card_id, []))
                    rows += list(st.get("member_actions", {}).get(card_id, []))
                for card_id, c in st.get("creations", {}).items():
                    if c.get("board") == board["id"]:
                        by = c.get("by") or self.owner["id"]
                        rows.append({"id": c.get("id") or card_id, "type": "createCard", "idMemberCreator": by,
                                     "date": c["date"], "data": {"card": {"id": card_id}, "list": {"id": c["list"]}},
                                     "memberCreator": {"id": by, "username": self.members.get(by, {}).get("username", "")}})
                return self._action_page(rows, p)
            if len(parts) == 3 and parts[2] == "actions" and method == "GET" and p.get("filter") == "createCard":
                # the creation stays after the card is archived or deleted (Inspector T§3)
                return self._action_page([{"id": c.get("id") or card_id, "type": "createCard", "idMemberCreator": c.get("by"),
                                           "date": c["date"], "data": {"card": {"id": card_id}, "list": {"id": c["list"]}}}
                                          for card_id, c in st.get("creations", {}).items()
                                          if c.get("board") == board["id"]], p)
            if len(parts) == 3 and parts[2] == "actions" and method == "GET" and p.get("filter") == "commentCard":
                return self._comment_actions({c["id"] for c in st["cards"].values() if c["idBoard"] == board["id"]}, p)
            if len(parts) == 3 and parts[2] == "plugins" and method == "GET":
                if self.refuse_board_plugins:
                    return 400, "invalid value for plugins"
                return 200, [{k: v for k, v in plugin.items() if k != "enabled"}
                             for plugin in st.get("board_plugins", {}).get(board["id"], {}).values()
                             if plugin["enabled"] or p.get("filter") != "enabled"]
            if len(parts) == 3 and parts[2] == "memberships" and method == "GET":
                return 200, self._memberships_out(board)
            if len(parts) == 4 and parts[2:] == ["cards", "closed"] and method == "GET":
                rows = sorted((c for c in st["cards"].values() if c["idBoard"] == board["id"] and c["closed"]),
                              key=lambda c: c["id"])
                if p.get("before"):
                    rows = [c for c in rows if c["id"] < p["before"]]
                rows = rows[-int(p.get("limit", 1000)):]
                fields = [f for f in p.get("fields", "").split(",") if f]
                return 200, [{k: v for k, v in self._card_out(c, False, checklists=False).items()
                              if not fields or k == "id" or k in fields} for c in reversed(rows)]
            if len(parts) == 4 and parts[2:] == ["cards", "all"] and method == "GET":
                rows = sorted((c for c in st["cards"].values() if c["idBoard"] == board["id"]), key=lambda c: c["id"])
                fields = [f for f in p.get("fields", "").split(",") if f]
                return 200, [{k: v for k, v in self._card_out(c, False, checklists=False).items()
                              if not fields or k == "id" or k in fields} for c in rows]
            if len(parts) == 3 and parts[2] == "labels" and method == "GET":
                labels = sorted((l for l in st["labels"].values() if l["idBoard"] == board["id"]), key=lambda l: l["id"])
                if p.get("before"):
                    labels = [l for l in labels if l["id"] < p["before"]]
                labels = labels[-int(p.get("limit", 50)):]
                return 200, [{k: l[k] for k in ("id", "name", "color")} for l in reversed(labels)]
            if len(parts) == 3 and parts[2] == "lists" and method == "GET":
                return 200, [l for l in st["lists"].values() if l["idBoard"] == board["id"]]
        if parts[0] == "lists":
            if len(parts) == 1 and method == "POST":
                if self._at_list_limit(p["idBoard"]):
                    return 403, "BOARD_TOO_MANY_LISTS"
                lst = self.add_list(p["idBoard"], p["name"])
                if p.get("pos") == "top":
                    lst["pos"] = 0.5
                elif p.get("pos") not in (None, "bottom"):
                    lst["pos"] = float(p["pos"])
                return 200, lst
            lst = st["lists"].get(parts[1])
            if lst is None:
                return 404, "list not found"
            if len(parts) == 2 and method == "GET":
                return 200, lst
            if len(parts) == 3 and parts[2] == "cards" and method == "GET":
                rows = [c for c in sorted(st["cards"].values(), key=lambda c: c["pos"])
                        if c["idList"] == lst["id"] and
                        (p.get("filter") == "all" or c["closed"] == (p.get("filter") == "closed"))]
                if "limit" in p:
                    rows = rows[:int(p["limit"])]
                return 200, [self._card_out(c, False, fields=p.get("fields", "")) for c in rows]
            if len(parts) == 3 and parts[2] == "closed" and method == "PUT":
                lst["closed"] = str(p.get("value")).lower() == "true"
                return 200, lst
            if len(parts) == 3 and parts[2] == "idBoard" and method == "PUT":
                if p.get("value") not in st["boards"]:
                    return 400, "invalid value for idBoard"
                if lst["idBoard"] != p["value"] and self._at_list_limit(p["value"]):
                    return 403, "BOARD_TOO_MANY_LISTS"
                lst["idBoard"] = p["value"]
                for card in st["cards"].values():
                    if card["idList"] == lst["id"]:
                        card["idBoard"] = p["value"]
                return 200, lst
            if len(parts) == 3 and parts[2] == "name" and method == "PUT":
                lst["name"] = p["value"]
                return 200, lst
            if len(parts) == 3 and parts[2] == "pos" and method == "PUT":
                try:
                    lst["pos"] = float(p["value"])
                except (KeyError, TypeError, ValueError):
                    return 400, "invalid value for pos"
                return 200, lst
        if parts[0] == "labels":
            if len(parts) == 1 and method == "POST":
                return 200, self.add_label(p["idBoard"], p["name"], p.get("color"))
            if len(parts) == 2 and method == "PUT":
                label = st["labels"].get(parts[1])
                if label is None:
                    return 404, "label not found"
                label.update({k: p[k] for k in ("name", "color") if k in p})
                return 200, label
            if method == "DELETE":
                if st["labels"].pop(parts[1], None) is None:
                    return 404, "label not found"
                for card in st["cards"].values():
                    if parts[1] in card["idLabels"]:
                        card["idLabels"].remove(parts[1])
                return 200, {}
        if parts[0] == "actions":
            if len(parts) == 2 and method == "PUT":
                action = st["comments"].get(parts[1])
                if action is None:
                    other = next((row for rows in st.get("card_actions", {}).values() for row in rows
                                  if row["id"] == parts[1]), None)
                    if other is not None:
                        return 400, "only comment actions can be updated"
                    return 404, "action not found"
                if action.get("type") != "commentCard":
                    return 400, "only comment actions can be updated"
                if action["idMemberCreator"] != self.me["id"]:
                    return 403, "unauthorized permission requested"
                if "text" not in p or len(p["text"]) > 16384:
                    return 400, "invalid value for text"
                action["data"]["text"] = p["text"]
                return 200, copy.deepcopy(action)
        if parts[0] == "checklists":
            checklist = st["checklists"].get(parts[1])
            if not checklist:
                return 404, "checklist not found"
            if len(parts) == 2 and method == "GET":
                return 200, checklist
            if len(parts) == 2 and method == "DELETE":
                del st["checklists"][checklist["id"]]
                return 200, {}
            if len(parts) == 3 and parts[2] == "checkItems" and method == "POST":
                pos = float(p["pos"]) if "pos" in p else 16384 + max([i["pos"] for i in checklist["checkItems"]] or [0])
                item = {"id": self.new_id(), "name": p["name"], "state": "complete" if str(p.get("checked")).lower() == "true" else "incomplete", "pos": pos}
                checklist["checkItems"].append(item)
                st["cards"][checklist["idCard"]]["dateLastActivity"] = self._now()
                return 200, item
            if len(parts) == 4 and method == "DELETE":
                checklist["checkItems"] = [item for item in checklist["checkItems"] if item["id"] != parts[3]]
                # the worst case of setting-tree T§3: kankan's own deletions move the card's activity too
                st["cards"][checklist["idCard"]]["dateLastActivity"] = self._now()
                return 200, {}
        if parts[0] == "cards":
            if len(parts) == 1 and method == "POST":
                if p.get("pos") == "top":
                    others = [c["pos"] for c in st["cards"].values() if c["idList"] == p["idList"]]
                    return 200, self.add_card(p["idList"], p.get("name", ""), p.get("desc", ""), pos=min(others or [1024]) / 2,
                                              creator=self.me["id"])
                if p.get("pos") not in (None, "bottom"):  # a number (Trello refuses a negative one)
                    try:
                        pos = float(p["pos"])
                    except (TypeError, ValueError):
                        return 400, "invalid value for pos"
                    if pos < 0:
                        return 400, "invalid value for pos"
                    return 200, self.add_card(p["idList"], p.get("name", ""), p.get("desc", ""), pos=pos,
                                              creator=self.me["id"])
                return 200, self.add_card(p["idList"], p.get("name", ""), p.get("desc", ""), creator=self.me["id"])
            card = self._find("cards", parts[1])
            if card is None:
                return 404, "The requested resource was not found."
            if len(parts) == 2 and method == "GET":
                out = self._card_out(card, p.get("attachments") == "true", attachment_fields=p.get("attachment_fields", ""),
                                     fields=p.get("fields", ""))
                if p.get("actions") == "commentCard" and self.nested_comments != "ignore":
                    if self.nested_comments == "refuse" or int(p.get("actions_limit", 50)) > 1000:
                        return 400, "invalid value for actions"
                    out["actions"] = self._comment_actions({card["id"]}, {"limit": p.get("actions_limit", "50")})[1]
                    self.nested_reads += 1
                return 200, out
            if len(parts) == 2 and method == "PUT":
                if "idList" in p:
                    before, card["idList"] = card["idList"], p["idList"]
                    self._record_list_move(card, before, self.me["id"])
                    others = [c["pos"] for c in st["cards"].values() if c["idList"] == p["idList"] and c is not card]
                    if p.get("pos") == "top":
                        card["pos"] = min(others or [1024]) / 2
                    elif p.get("pos") == "bottom":
                        card["pos"] = max(others or [0]) + 1024
                if "closed" in p:
                    card["closed"] = str(p["closed"]).lower() == "true"
                if "desc" in p:
                    card["desc"] = p["desc"]
                if "name" in p:
                    card["name"] = p["name"]
                if self.rename_updates_activity or any(field != "name" for field in p):
                    card["dateLastActivity"] = self._now()
                return 200, self._card_out(card, False, checklists=not self.put_card_omits_checklists)
            if len(parts) == 2 and method == "DELETE":
                del st["cards"][card["id"]]
                return 200, {}
            if parts[2:] == ["checklists"] and method == "POST":
                others = [c["pos"] for c in st["checklists"].values() if c["idCard"] == card["id"]]
                if p.get("pos") == "top":
                    pos = min(others or [1024]) / 2
                elif p.get("pos") in (None, "bottom"):
                    pos = max(max(others, default=0), 1024 * len(st["checklists"])) + 1024
                else:
                    pos = float(p["pos"])
                checklist = {"id": self.new_id(), "idCard": card["id"], "name": p["name"], "pos": pos,
                             "checkItems": []}
                st["checklists"][checklist["id"]] = checklist
                return 200, checklist
            if len(parts) == 4 and parts[2] == "checkItem" and method == "PUT":
                for checklist in st["checklists"].values():
                    if checklist["idCard"] != card["id"]:
                        continue
                    for item in checklist["checkItems"]:
                        if item["id"] == parts[3]:
                            if p.get("state", item["state"]) not in ("complete", "incomplete"):
                                return 400, "invalid value for state"
                            item.update({k: v for k, v in p.items() if k != "state"})
                            self._set_item_state(card, checklist, item, p.get("state", item["state"]), self.me["id"])
                            card["dateLastActivity"] = self._now()
                            return 200, item
                return 404, "item not found"
            if len(parts) == 5 and parts[2] == "actions" and parts[4] == "comments" and method == "DELETE":
                st["comments"].pop(parts[3], None)
                return 200, {}
            if parts[2] == "idLabels":
                if method == "POST":
                    if p["value"] in card["idLabels"]:
                        return 400, "that label is already on the card"
                    if p["value"] not in st["labels"]:
                        return 400, "invalid value for value"
                    card["idLabels"].append(p["value"])
                    return 200, card["idLabels"]
                if method == "DELETE":
                    if parts[3] not in card["idLabels"]:
                        return 400, "that label is not on the card"
                    card["idLabels"].remove(parts[3])
                    return 200, card["idLabels"]
            if parts[2] == "idMembers":
                ids = card.setdefault("idMembers", [])
                if method == "POST":
                    board = st["boards"][card["idBoard"]]
                    if all(m["idMember"] != p["value"] for m in board["memberships"]):
                        return 400, "member not found"
                    if p["value"] in ids:
                        return 400, "member is already on the card"
                    ids.append(p["value"])
                    self._member_action(card, "addMemberToCard", p["value"], self.me["id"])
                    return 200, [{"id": m} for m in ids]
                if method == "DELETE":
                    if parts[3] not in ids:
                        return 400, "member is not on the card"
                    ids.remove(parts[3])
                    self._member_action(card, "removeMemberFromCard", parts[3], self.me["id"])
                    return 200, [{"id": m} for m in ids]
            if parts[2:] == ["actions"] and method == "GET" and "MemberToCard" in p.get("filter", "") \
                    or parts[2:] == ["actions"] and method == "GET" and "MemberFromCard" in p.get("filter", ""):
                kinds = set(p["filter"].split(","))
                rows = [a for a in st.get("member_actions", {}).get(card["id"], []) if a["type"] in kinds]
                if p.get("before"):
                    rows = [action for action in rows if action["id"] < p["before"]]
                return 200, copy.deepcopy(rows[::-1][:int(p["limit"])])
            if parts[2:] == ["actions", "comments"] and method == "POST":
                if len(p["text"]) > 16384:
                    return 400, "invalid value for text"
                return 200, self._comment(card["id"], p["text"], self.me["id"])
            if parts[2:] == ["actions"] and method == "GET" and set(p.get("filter", "").split(",")) & set(self.ACTION_FILTERS):
                return self._card_actions(card["id"], p)
            if parts[2:] == ["actions"] and method == "GET" and "createCard" in p.get("filter", ""):
                creator = self.members[card["idMemberCreator"]]
                creation = st.get("creations", {}).get(card["id"], {})
                return 200, [{"id": card["id"], "type": "createCard", "idMemberCreator": creator["id"],
                              "date": creation.get("date", self._now()),
                              "data": {"list": {"id": creation.get("list", card["idList"])}},
                              "memberCreator": {"id": creator["id"], "username": creator["username"]}}]
            if parts[2:] == ["actions"] and method == "GET":
                return self._comment_actions({card["id"]}, p)
            if parts[2:] == ["attachments"] and method == "POST":
                if "file" in p:
                    file_name, content, mime_type = p["file"]
                    return 200, self.upload(card["id"], file_name, content, mime_type, member_id=self.me["id"],
                                            name=p.get("name"))
                return 200, self.add_attachment(card["id"], p["url"], p.get("name"), member_id=self.me["id"])
            if len(parts) == 4 and parts[2] == "attachments" and method == "DELETE":
                if all(a["id"] != parts[3] for a in card["attachments"]):
                    return 404, "attachment not found"
                self.remove_attachment(card["id"], parts[3])
                return 200, {}
            if parts[2:] == ["attachments"] and method == "GET":
                fields = [f for f in p.get("fields", "").split(",") if f]
                return 200, [{k: v for k, v in a.items() if not fields or k == "id" or k in fields}
                             for a in card["attachments"]]
            if len(parts) == 6 and parts[2] == "attachments" and parts[4] == "download" and method == "GET":
                attachment = next((a for a in card["attachments"] if a["id"] == parts[3]), None)
                if attachment is None or parts[3] not in self.contents or unquote(parts[5]) != attachment["fileName"]:
                    return 404, "not found"
                if parts[3] in self.download_redirects:
                    return 302, self.download_redirects[parts[3]]
                content, mime_type = self.contents[parts[3]]
                return 200, _Raw(parts[3], content, mime_type, parts[3] in self.omit_length)
        return 404, "not found"


def _multipart(content_type: str, body: bytes) -> dict:
    """Fields of a multipart/form-data body; a file field becomes (file name, bytes, MIME type)."""
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(
        f"Content-Type: {content_type}\r\n\r\n".encode() + body)
    fields = {}
    for part in message.iter_parts():
        name = part.get_param("name", header="content-disposition")
        payload = part.get_payload(decode=True)
        if part.get_filename() is not None:
            fields[name] = (part.get_filename(), payload, part.get_content_type())
        else:
            fields[name] = payload.decode()
    return fields
