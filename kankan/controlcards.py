"""Control cards (workflow technical §15.6): one card `Integration <branch>` per integration branch kankan owns, in the
`kankan` list while the branch has work the default integration branch lacks. This module keeps their existence,
description, placement and the ticks of their `kankan` checklist.

``control-cards.json`` maps branches to card IDs (``cards``) and keeps the handled tick actions (``handled``)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import faults, gitutil
from kankan.boardreader import LIVE
from kankan.config import Paths, atomic_write_json, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.trello import Card, CheckItem, Snapshot
from kankan import checklists, fastpoll_titles, ibranches, messages, notify

if TYPE_CHECKING:
    from kankan.cards import Actor
    from kankan.project import Project

FILE = "control-cards.json"
HANDLED_KEPT = 200
# a refused merge request is commented on the control card; any other failure (a race on a branch, a replaced
# dispatcher, the network) leaves the tick for the next cycle
REFUSALS = (Status.NEEDS_ACTION, Status.USAGE_ERROR, Status.INELIGIBLE)


def _path(paths: Paths) -> Path:
    return paths.kankan_dir / FILE


def load(paths: Paths) -> dict[str, Any]:
    """The file's content; a missing or malformed file is empty (``doctor`` reports a malformed one)."""
    try:
        data = read_json(_path(paths), {})
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    cards = data.get("cards")
    data["cards"] = {str(k): str(v) for k, v in cards.items() if isinstance(v, str)} if isinstance(cards, dict) else {}
    handled = data.get("handled")
    data["handled"] = [str(item) for item in handled] if isinstance(handled, list) else []
    return data


def save(paths: Paths, data: dict[str, Any]) -> None:
    atomic_write_json(_path(paths), data)


def card_ids(paths: Paths) -> frozenset[str]:
    """The IDs of the control cards: never dispatched, wherever the user moves them (workflow T§15.6)."""
    return frozenset(load(paths)["cards"].values())


def title(branch: str) -> str:
    return f"Integration {branch}"


def items(default: str) -> list[str]:
    """The two items of the card's `kankan` checklist (workflow F§9.8.5)."""
    return [f"Update from {default}", f"Merge into {default}"]


def integrated(repo: Path, default: str, branch: str) -> list[tuple[str, str]]:
    """The cards integrated into ``branch`` since it left ``default`` (workflow T§15.5): (short link, merge subject) of
    each first-parent merge with a `Kankan-Card` trailer, oldest first, except the merge requests that brought
    ``default`` in."""
    base = gitutil.out(repo, ["merge-base", f"refs/heads/{branch}", f"refs/heads/{default}"]).strip()
    # separators that str.strip() keeps (it strips \x1c-\x1f as whitespace)
    fmt = "%s%x01%(trailers:key=Kankan-Card,valueonly,separator=%x2c)%x01" \
          "%(trailers:key=Kankan-Merge-Request,valueonly,separator=%x2c)%x02"
    text = gitutil.out(repo, ["log", "--first-parent", "--reverse", f"--format={fmt}", f"{base}..refs/heads/{branch}"])
    result = []
    for entry in text.split("\x02"):
        parts = entry.strip("\n").split("\x01")
        if len(parts) < 3 or not parts[1].strip():
            continue
        if parts[2].strip() and default in [name.strip() for name in parts[2].split(",")]:
            continue
        result.append((parts[1].split(",")[0].strip(), parts[0]))
    return result


def description(repo: Path, default: str, branch: str, ahead: int, behind: int) -> str:
    lines = [messages.CONTROL_COUNTS.format(branch=branch, default=default, ahead=ahead, behind=behind), ""]
    cards = integrated(repo, default, branch)
    lines += [messages.CONTROL_CARD_LINE.format(short=short, title=subject) for short, subject in cards] \
        or [messages.CONTROL_NO_CARDS]
    lines += ["", messages.CONTROL_CLOSING]
    return "\n".join(lines)


def _same(first: str, second: str) -> bool:
    """Equal ignoring line endings and trailing whitespace (workflow T§15.6)."""
    def norm(text: str) -> list[str]:
        return [line.rstrip() for line in text.replace("\r\n", "\n").rstrip().split("\n")]
    return norm(first) == norm(second)


def _find(project: Project, snapshot: Snapshot, list_id: str, name: str) -> Optional[Card]:
    """An open card of that logical name in the `kankan` list: one created before a crash lost its ID."""
    journal = fastpoll_titles.view(project)
    sent_at = dict(project.board.last_card_sent_at)
    return next((card for card in sorted(snapshot.cards.values(), key=lambda card: card.pos)
                 if card.list_id == list_id and not card.closed
                 and fastpoll_titles.effective_name(card.id, card.name, journal, sent_at=sent_at.get(card.id)) == name),
                None)


def run(project: Project, snapshot: Snapshot, actor: Optional[Actor] = None) -> list[tuple[str, str]]:
    """Existence, description and placement of the control cards (workflow T§15.6), at every dispatcher cycle and by
    ``doctor``: for each owned branch, with work pending (``ahead > 0``) a missing card is created at the bottom of
    `kankan` (members, the `kankan` checklist with its two items unticked) and a card in `Done` is brought back there
    with its items unticked; the description is rewritten when it differs; with ``ahead == 0`` the card moves to
    `Done` top. With ``actor`` (the dispatcher), the ticks are handled (``ticks``). Returns (branch, what) for each
    change."""
    cfg = project.cfg
    repo = project.paths.repo
    default = cfg.integration_branch
    kankan_list, done_list = cfg.lists["kankan"], cfg.lists["done"]
    data = load(project.paths)
    changes: list[tuple[str, str]] = []
    for branch in ibranches.owned(project.refs):
        if gitutil.rev(repo, f"refs/heads/{branch}") is None:
            continue
        try:
            ahead, behind = ibranches.ahead_behind(repo, default, branch)
        except KankanError as err:
            project.log("control_card_unreadable", branch=branch, error=err.message)
            continue
        card_id = data["cards"].get(branch)
        card = snapshot.cards.get(card_id) if card_id else None
        if card is not None and card.closed:
            card = None
        if card is None and ahead == 0:
            continue
        with project_lock(project.paths):
            if card is None:
                card = _find(project, snapshot, kankan_list, title(branch)) or project.trello.create_card(
                    kankan_list, title(branch), description(repo, default, branch, ahead, behind), "bottom")
                data = load(project.paths)
                data["cards"][branch] = card.id
                save(project.paths, data)
                notify.ensure_members(project, card.id)
                checklists.ensure_items(project.board, card, checklists.KANKAN,
                                        [(item, False) for item in items(default)])
                changes.append((branch, "created"))
                card = project.board.card(card.id, LIVE) or card
            if ahead == 0:
                if card.list_id != done_list:
                    project.trello.move_card(card.id, done_list, "top")
                    changes.append((branch, "done"))
                continue
            if card.list_id == done_list:
                project.trello.move_card(card.id, kankan_list, "bottom")
                fresh = project.board.card(card.id, LIVE) or card
                for item in checklists.items(fresh, checklists.KANKAN):
                    if item.state == "complete":
                        project.trello.set_check_item(card.id, item.id, False)
                changes.append((branch, "reopened"))
            wanted = description(repo, default, branch, ahead, behind)
            if not _same(card.desc, wanted):
                project.trello.set_card_desc(card.id, wanted)
                changes.append((branch, "description"))
    if actor is not None:
        changes += ticks(project, snapshot, actor)
    for branch, what in changes:
        project.log("control_card", branch=branch, what=what)
    return changes


def _tick_action(project: Project, card_id: str, item: CheckItem) -> Optional[str]:
    """The ID of the action that ticked ``item``: the newest ``complete`` state change of the item, read live."""
    for action in project.board.check_item_actions(card_id):
        check = action.data.get("checkItem") or {}
        if check.get("id") == item.id:
            return action.id if check.get("state") == "complete" else None
    return None


def ticks(project: Project, snapshot: Snapshot, actor: Actor,
          only: Optional[frozenset[str]] = None) -> list[tuple[str, str]]:
    """Workflow T§15.6: each ticked item of a control card is handled once. Only when an item is ticked is the card's
    check-state history read (live) to name the tick by its action ID; a new tick runs the merge request (`Update from
    <default>`: into the branch from the default integration branch; `Merge into <default>`: the branch into the
    default one) with op-id ``ctl-<action id>``, or comments its refusal with that op-id; then the action is recorded
    as handled (the last 200 kept) and the item unticked. A crash before the record leaves the tick: the next cycle
    finds the request's card again by its description line, or the comment by its op-id, and only unticks. With
    ``only`` (the fast step, fast-poll T§5), only those cards are handled."""
    from kankan import integrate  # integrate imports the agent commands, which the dispatcher does not need
    default = project.cfg.integration_branch
    update, merge = items(default)
    changes: list[tuple[str, str]] = []
    for branch, card_id in sorted(load(project.paths)["cards"].items()):
        if only is not None and card_id not in only:
            continue
        card = snapshot.cards.get(card_id)
        if card is None or card.closed:
            continue
        for item in checklists.items(card, checklists.KANKAN):
            name = item.name.strip()
            if item.state != "complete" or name not in (update, merge):
                continue
            try:
                action_id = _tick_action(project, card_id, item)
            except KankanError as err:
                project.log("control_tick_unread", branch=branch, error=err.message)
                continue
            if action_id is None:
                project.log("control_tick_unnamed", branch=branch, item=name)
                continue
            op_id = f"ctl-{action_id}"
            if action_id not in load(project.paths)["handled"]:
                try:
                    if name == update:
                        integrate.merge_request(project, actor, None, branch, op_id=op_id)
                    else:
                        integrate.merge_request(project, actor, branch, None, op_id=op_id)
                    changes.append((branch, "merge_request"))
                except KankanError as err:
                    if err.status not in REFUSALS:
                        project.log("control_tick_failed", branch=branch, item=name, error=err.message)
                        continue
                    try:
                        project.trello.comment_once(card_id, messages.CONTROL_REFUSED.format(item=name,
                                                                                            reason=err.message), op_id)
                    except KankanError as failed:
                        project.log("comment_failed", card=card_id, error=failed.message)
                        continue
                    changes.append((branch, "refused"))
                faults.point("v2_control_tick_handled")
                with project_lock(project.paths):
                    data = load(project.paths)
                    data["handled"] = [*data["handled"], action_id][-HANDLED_KEPT:]
                    save(project.paths, data)
            try:
                project.trello.set_check_item(card_id, item.id, False)
            except KankanError as err:
                project.log("control_untick_failed", branch=branch, error=err.message)
    return changes
