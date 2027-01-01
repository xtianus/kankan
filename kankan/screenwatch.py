"""Unrecognized screens (agents technical §5.9, functional §5.7): the episode of a launcher whose agent shows a screen
kankan does not recognize, the `Error` and comment on the held card once it is blocked, the alert A7 without a card,
the recovery, and the `keys:` answers a board member gives on the card.

The episode lives in the instance state's ``screen_blocked = {since, fingerprint, reported, comment_id,
error_set, cursor, keys_done, card, blocked, logged, block_logged}``: ``since`` (wall time) is set at the first
unrecognized classification; ``blocked`` is the locally active block and clears at the first recognized
classification, while the rest of the episode stays until its board recovery finishes. A change from one
unrecognized screen to another keeps it."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from kankan import clock
from kankan.boardreader import max_age
from kankan.errors import KankanError
from kankan import alerts, labels, messages, notify
from kankan.adapters import Classification, clean

if TYPE_CHECKING:
    from kankan.trello import Comment
    from kankan.launcher import Launcher

LINES = 15
MAX_KEYS = 10
LAST_WRITE_SECONDS = 60
KEYS_LINE = re.compile(r"^keys:\s*(.+)$", re.IGNORECASE)
# key name (lower case) -> tmux key name
NAMED_KEYS = {"enter": "Enter", "esc": "Escape", "tab": "Tab", "space": "Space", "up": "Up", "down": "Down",
              "left": "Left", "right": "Right", "bspace": "BSpace"}
KEY_NAMES = "`Enter`, `Esc`, `Tab`, `Space`, `Up`, `Down`, `Left`, `Right`, `BSpace`"


def lines(screen: str) -> List[str]:
    """The screen's last non-blank lines, colours and URLs removed."""
    return [line.rstrip().replace("`", "'") for line in clean(screen).splitlines() if line.strip()][-LINES:]


def fingerprint(screen: str) -> str:
    return hashlib.sha1("\n".join(line.strip() for line in lines(screen)).encode()).hexdigest()


def parse_keys(text: str) -> tuple[Optional[List[str]], Optional[str]]:
    """``(tmux keys, None)`` for a valid `keys:` first line, ``(None, refusal)`` for an invalid one, ``(None, None)``
    when the comment is not a `keys:` comment."""
    first = text.strip().splitlines()[0] if text.strip() else ""
    match = KEYS_LINE.match(first.strip())
    if not match:
        return None, None
    tokens = match.group(1).split()
    if len(tokens) > MAX_KEYS:
        return None, messages.KEYS_TOO_MANY.format(count=len(tokens), limit=MAX_KEYS)
    keys = []
    for token in tokens:
        if len(token) == 1 and token.isprintable() and not token.isspace():
            keys.append(token)
        elif token.lower() in NAMED_KEYS:
            keys.append(NAMED_KEYS[token.lower()])
        else:
            return None, messages.KEYS_UNKNOWN.format(key=token.replace("`", "'"), names=KEY_NAMES)
    return keys, None


def _age(seconds: float) -> str:
    return "less than a minute" if seconds < 60 else f"{int(seconds // 60)} minutes"


def step(launcher: Launcher, cls: Classification, *, publish: bool = True) -> bool:
    """The watch, once per step outside the start: True while the instance is blocked."""
    state = launcher.load()
    episode: Optional[Dict[str, Any]] = state.screen_blocked
    now = clock.now().timestamp()
    if cls.state != "unknown":
        launcher.unknown_since = None
        if episode is not None:
            if episode.get("blocked") or "blocked" not in episode:
                episode["blocked"] = False
                _save(launcher, episode)
            if publish:
                _recover(launcher, episode)
        return False
    if launcher.unknown_since is None:  # the duration is measured in this process (a restart starts it again)
        launcher.unknown_since = clock.monotonic()
    if episode is None:
        episode = {"since": now, "fingerprint": fingerprint(launcher.last_screen), "reported": None,
                   "comment_id": None, "error_set": False, "cursor": None, "keys_done": [],
                   "card": (launcher.task or {}).get("card"), "logged": False}
        launcher.update(lambda s: setattr(s, "screen_blocked", episode))
        launcher.log("screen_unrecognized", lines=lines(launcher.last_screen))
    if clock.monotonic() - launcher.unknown_since < launcher.setting("screen_blocked_minutes") * 60:
        return False
    if not episode.get("blocked"):
        episode["blocked"] = True
        _save(launcher, episode)
    if not publish:
        return True
    if not episode.get("logged"):
        _blocked(launcher, episode)
    elif episode.get("error_set"):
        _keys_poll(launcher, episode)
    return True


def _save(launcher: Launcher, episode: Dict[str, Any]) -> None:
    launcher.update(lambda s: setattr(s, "screen_blocked", dict(episode)))


def _blocked(launcher: Launcher, episode: Dict[str, Any]) -> None:
    """Blocking: logged once; with a card `Error` (cause ``screen``) and one comment; without one alert A7."""
    episode["logged"] = True
    episode["reported"] = fingerprint(launcher.last_screen)
    excerpt = "\n".join(lines(launcher.last_screen))
    if not episode.get("block_logged"):
        episode["block_logged"] = True
        launcher.log("screen_blocked", card=(launcher.task or {}).get("card"), lines=lines(launcher.last_screen))
    if launcher.task is None:
        _save(launcher, episode)
        alerts.post(launcher.project, "screen_unrecognized", messages.SCREEN_ALERT.format(excerpt=excerpt),
                    instance=launcher.instance)
        return
    card_id = launcher.task["card"]
    last_write = ""
    since = float(episode["since"])
    began = launcher.unknown_since if launcher.unknown_since is not None else clock.monotonic()
    if launcher.last_write_mono is not None and 0 <= began - launcher.last_write_mono < LAST_WRITE_SECONDS:
        text = launcher.last_write_text.splitlines()[0][:200].replace("`", "'") if launcher.last_write_text else ""
        last_write = messages.SCREEN_LAST_WRITE.format(text=text, age=_age(began - launcher.last_write_mono))
    session = launcher.session or launcher.instance
    text = messages.SCREEN_BLOCKED.format(instance=launcher.instance, excerpt=excerpt, last_write=last_write,
                                          session=session)
    op_id = f"screen-{launcher.task['id']}-{int(since)}"
    try:
        labels.set_label(launcher.project, card_id, launcher.project.cfg.labels["error"], "screen", launcher.store,
                         attribution=launcher.attribution(text))
        episode["error_set"] = True
        delivery = launcher.delivery
        if delivery and delivery.get("devin") and delivery["label_set"]:
            launcher.save_delivery({**delivery, "label_set": False})
        comment = launcher.project.trello.comment_once(
            card_id, f"{text} {notify.mention(launcher.project, card_id)}".rstrip(), op_id)
        episode.update(error_set=True, comment_id=comment.id, cursor=comment.date or "")
    except KankanError as err:
        launcher.log("label_failed", error=err.message)
        episode["logged"] = False  # tried again at the next step
    _save(launcher, episode)


def _recover(launcher: Launcher, episode: Dict[str, Any]) -> None:
    """Recognized again: the episode's `Error` removed (when kankan's cause is still recorded: a removal by hand
    stays), the recovery comment, the episode closed. Pending writes go out at the next ready screen."""
    card_id = episode.get("card")
    if episode.get("error_set") and card_id:
        try:
            labels.clear_label(launcher.project, card_id, launcher.project.cfg.labels["error"], "screen", launcher.store)
            launcher.project.trello.comment_once(card_id, messages.SCREEN_RECOVERED,
                                                 f"screen-ok-{card_id}-{int(float(episode['since']))}")
        except KankanError as err:
            launcher.log("label_failed", error=err.message)
            return
    launcher.update(lambda s: setattr(s, "screen_blocked", None))
    launcher.log("screen_recognized", blocked=bool(episode.get("blocked") or episode.get("logged")))


def _keys_poll(launcher: Launcher, episode: Dict[str, Any]) -> None:
    """Every ``wait_poll_seconds`` (or ``fast_poll_seconds``, clamped to ``wait_poll_seconds``, while the held card
    has a fast-poll window) while the episode's `Error` is on the card: board members' `keys:` comments since the
    blocking comment, each used once. Other comments wait for the forwarding poll."""
    now = clock.monotonic()
    if now < min(launcher.next_keys_poll, launcher.last_keys_poll + launcher.card_poll_interval()) or launcher.task is None:
        return
    launcher.last_keys_poll = now
    launcher.next_keys_poll = now + launcher.card_poll_interval()
    project, card_id = launcher.project, launcher.task["card"]
    fresh = max_age(launcher.card_poll_interval())
    try:
        card = project.board.card(card_id, fresh)
        if card is None or project.cfg.labels["error"] not in card.label_ids:
            return
        new, _ = project.board.new_comments(card_id, str(episode.get("cursor") or ""), fresh)
        wanted = notify.answers(project, new, fresh) if new else []
    except KankanError as err:
        launcher.log("comments_failed", error=err.message)
        return
    done: List[str] = list(episode.get("keys_done") or [])
    for comment in wanted:
        if comment.id in done:
            continue
        keys, refusal = parse_keys(comment.text)
        if keys is None and refusal is None:
            continue
        done.append(comment.id)
        episode["keys_done"] = done
        _save(launcher, episode)
        _answer(launcher, episode, comment, keys, refusal)


def _answer(launcher: Launcher, episode: Dict[str, Any], comment: Comment, keys: Optional[List[str]],
            refusal: Optional[str]) -> None:
    project, card_id = launcher.project, launcher.held_task["card"]
    op_id = f"keys-{comment.id}"
    try:
        if refusal is not None:
            project.trello.comment_once(card_id, refusal, op_id)
            return
        screen = launcher.tmux.capture(launcher.pane) if launcher.pane is not None else ""
        launcher.last_screen = screen or ""
        if fingerprint(launcher.last_screen) != episode.get("reported"):
            text = messages.KEYS_CHANGED
            from kankan.adapters import classify
            if classify(launcher.adapter, launcher.last_screen, launcher.setting("tail_lines"),
                        clock.now()).state == "unknown":
                text = messages.KEYS_CHANGED_SCREEN.format(text=text, excerpt="\n".join(lines(launcher.last_screen)))
            project.trello.comment_once(card_id, text, op_id)
            return
        for key in keys or []:
            launcher.send_user_key(key)
        launcher.log("keys_sent", card=card_id, keys=keys, comment=comment.id)
        shown = " ".join(comment.text.strip().splitlines()[0].split(":", 1)[1].split())
        project.trello.comment_once(card_id, messages.KEYS_SENT.format(keys=shown.replace("`", "'")), op_id)
    except KankanError as err:
        launcher.log("keys_failed", error=err.message)


def since_text(episode: Dict[str, Any]) -> str:
    return datetime.fromtimestamp(float(episode["since"]), timezone.utc).isoformat()
