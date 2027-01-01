"""Card checklists (workflow functional §4.3, technical §4.3): the fixed-name ``Workflow`` items, reading an option and
adding the checklists and items kankan owns."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Callable, Collection, Iterable, Literal, Sequence, Union

from kankan.errors import KankanError, Status
from kankan.trello import Action, Card, CheckItem, Checklist

if TYPE_CHECKING:
    from kankan.boardreader import BoardReader
    from kankan.tune import Settings

WORKFLOW = "Workflow"
USER_COMMANDS = "User Commands"
KANKAN = "kankan"
SKIP_AFFECTED_FILES_CHECK = "skip affected files check"
QUESTION_DONE = "Question done"  # in `User Commands`: a question card the user ends (workflow F§7)
STOP_TEST_SUITE = "Stop test suite"  # in `User Commands` while an agent waits for a full test run (suitewarden F§5.3)
FORCE_START = "Force start"  # in `User Commands` of a card that waits for a slot (force-start T§1)
RESET_CARD = "Reset card"  # in `User Commands`: temporary choice on a returned started card (normalization-reset T§3)

# The fixed-name items of the ``Workflow`` checklist, in the order of workflow functional §4.3. Each is also a
# workflow default of the settings (``workflow.<item>``, spaces as ``-``).
WORKFLOW_ITEMS: tuple[str, ...] = (
    "skip functional specification",
    "skip technical specification",
    "skip implementation plan",
    "skip analysis phase",
    "skip review phase",
    "skip focused tests",
    "skip full test suite and kankan verify",
    SKIP_AFFECTED_FILES_CHECK,
    "skip teamreview in analysis",
    "skip teamreview in implementation",
    "skip partner in implementation",  # strong-weak F§3
    "skip partner in review",  # partner-tests F§3.1
    "skip partner in integration",  # partner-tests F§3.1
    "automatically approve functional specifications",
    "automatically approve technical specification",
    "automatically approve implementation plan in analysis",
    "automatically approve implementation plan in implementation",
)

# The former name of an item that was renamed: a card normalized before the rename keeps working (``option``), and the
# workflow default's former key stays an alias (settings).
FORMER_NAMES: dict[str, str] = {
    "skip focused tests": "skip all tests",
    "skip partner in implementation": "skip strong-weak collaboration in implementation",
}

# The tick an item is added with: a fixed one, or one decided from the card as it is when the item is added.
Tick = Union[bool, Callable[[Card], bool]]

_PHASES = ("analysis", "impl", "review")  # the phases that have agent items, in the order they are offered
_PHASE_NAMES = {"analysis": "analysis", "impl": "implementation", "review": "review"}


def _checklists(card: Card, name: str) -> list[Checklist]:
    """The checklists of that exact name, in board order (position; a tie keeps the card's order)."""
    return sorted((checklist for checklist in card.checklists if checklist.name == name),
                  key=lambda checklist: checklist.pos)


def position_above(card: Card, name: str) -> float | None:
    """Return a position immediately above the first checklist of this name, or None if absent."""
    matching = _checklists(card, name)
    if not matching:
        return None
    target_pos = matching[0].pos
    above_pos = max((checklist.pos for checklist in card.checklists if checklist.pos < target_pos), default=0.0)
    return (above_pos + target_pos) / 2


def items(card: Card, checklist_name: str) -> list[CheckItem]:
    """The items of the checklists named ``checklist_name``, merged in board order: the checklists by position, the
    items of each by position. A checklist is recognized by its exact name (case-sensitive, no trimming: the names are
    kankan's own); an item by its name after trimming spaces."""
    return [item for checklist in _checklists(card, checklist_name)
            for item in sorted(checklist.items, key=lambda item: item.pos)]


def find(card: Card, checklist_name: str, item_name: str) -> CheckItem | None:
    """The first item (in board order) whose name, trimmed, is ``item_name``, in the checklists of that name."""
    return next((item for item in items(card, checklist_name) if item.name.strip() == item_name), None)


def option(card: Card, item: str, settings: Settings) -> bool:
    """Whether a ``Workflow`` option is on: the tick of the card's item when the card has it, otherwise the workflow
    default of the settings read now (workflow technical §4.3). An item renamed since the card was normalized is read
    under its former name when the card lacks the new one."""
    found = find(card, WORKFLOW, item)
    if found is None and item in FORMER_NAMES:
        found = find(card, WORKFLOW, FORMER_NAMES[item])
    if found is not None:
        return found.state == "complete"
    return settings.workflow_default(item)


def do_not_use_items(phase_harnesses: dict[str, list[str]]) -> list[str]:
    """The ``do not use`` items normalization offers (workflow technical §4.3), from the supplied harnesses for each phase
    (keys ``analysis``, ``impl``, ``review``; a missing phase has none): one item per harness of each phase. Phases go
    in the order analysis, implementation, review; the phase ``impl`` is named ``implementation`` in the items."""
    return [f"do not use {harness} for {_PHASE_NAMES[phase]}"
            for phase in _PHASES for harness in phase_harnesses.get(phase, [])]


def ensure_items(board: BoardReader, card: Card, checklist: str, wanted: Sequence[tuple[str, Tick]],
                 accept: Callable[[Card], bool] | None = None) -> bool:
    """Add to the card's checklist ``checklist`` the ``wanted`` items (name, ticked) it lacks, creating the checklist
    when no checklist of that name exists. The tick of an item already present is never changed (workflow functional
    §4.3), and a missing item is added unticked or ticked as asked. ``card`` says what to look for; before each write
    the card is read again, so an item or a checklist added meanwhile (by the user, or by an interrupted earlier call)
    is not added twice, and a tick given as a function is decided from that read. A card that is gone needs nothing,
    and neither does one that ``accept``, asked about each of those reads, refuses: the answer is then False,
    otherwise True."""
    from kankan.boardreader import LIVE
    client = board.client
    for name, ticked in wanted:
        if find(card, checklist, name) is not None:
            continue
        current = board.card(card.id, LIVE)
        if current is None or (accept is not None and not accept(current)):
            return False
        card = current
        if find(card, checklist, name) is not None:
            continue
        existing = _checklists(card, checklist)
        if existing:
            target = existing[0]
        else:
            pos = position_above(card, WORKFLOW) if checklist == USER_COMMANDS else None
            target = client.create_checklist(card.id, checklist, pos=pos)
        client.create_check_item(target.id, name, ticked(card) if callable(ticked) else ticked, card_id=card.id)
    return True


@dataclass(frozen=True)
class ItemReconciliation:
    """Result of reconciling a tracked item to unticked and capturing its boundary action IDs."""
    status: Literal["settled", "missing", "rejected", "unstable"]
    card: Card | None = None
    checklist: Checklist | None = None
    item: CheckItem | None = None
    action_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class TickEvidence:
    """Result of verifying a new checked member action for a tracked item while accepted."""
    status: Literal["confirmed", "missing", "not_accepted", "item_missing", "unticked", "no_action", "ambiguous"]
    card: Card | None = None
    checklist: Checklist | None = None
    item: CheckItem | None = None
    actions: tuple[Action, ...] = ()


@dataclass(frozen=True)
class ChecklistResetDiff:
    """Missing ``Workflow`` default items and existing items whose tick differs from their reset value."""
    missing: tuple[tuple[str, bool], ...]
    updates: tuple[tuple[Checklist, CheckItem, bool], ...]

    @property
    def empty(self) -> bool:
        return not self.missing and not self.updates


def _parse_iso(value: str) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc) if parsed.tzinfo is not None else None


def find_by_id(card: Card, item_id: str, checklist_name: str | None = None,
               checklist_id: str | None = None) -> tuple[Checklist, CheckItem] | None:
    """Find ``item_id`` on ``card``, optionally restricted to ``checklist_name`` (exact) and/or ``checklist_id``."""
    selected = _checklists(card, checklist_name) if checklist_name is not None else sorted(
        card.checklists, key=lambda checklist: checklist.pos)
    for checklist in selected:
        if checklist_id is not None and checklist.id != checklist_id:
            continue
        for item in sorted(checklist.items, key=lambda item: item.pos):
            if item.id == item_id:
                return checklist, item
    return None


def item_ids(card: Card, checklist_name: str | None = None) -> set[str]:
    """IDs of all check items on ``card``, or only those in checklists named ``checklist_name``."""
    selected = _checklists(card, checklist_name) if checklist_name is not None else card.checklists
    return {item.id for checklist in selected for item in checklist.items}


def find_new_items(card: Card, checklist_name: str, item_name: str, pre_item_ids: Collection[str], *,
                   checklist_id: str | None = None) -> list[tuple[Checklist, CheckItem]]:
    """Items named ``item_name`` (trimmed) in ``checklist_name`` (and ``checklist_id`` when given) whose IDs are not
    in ``pre_item_ids``, in board order."""
    excluded = set(pre_item_ids)
    target = item_name.strip()
    return [(checklist, item) for checklist in _checklists(card, checklist_name)
            if checklist_id is None or checklist.id == checklist_id
            for item in sorted(checklist.items, key=lambda item: item.pos)
            if item.name.strip() == target and item.id not in excluded]


def create_tracked_item(
    board: BoardReader,
    card_id: str,
    checklist: str,
    name: str,
    pre_item_ids: Collection[str],
    *,
    ticked: bool = False,
    checklist_id: str | None = None,
    accept: Callable[[Card], bool] | None = None,
    on_checklist: Callable[[Checklist], None] | None = None,
) -> tuple[Checklist, CheckItem] | None:
    """Create one tracked check item in ``checklist`` and reconcile uncertain outcomes against ``pre_item_ids``
    (normalization-reset T§3).

    If exactly one matching item outside ``pre_item_ids`` already exists on the live read (e.g. from an earlier
    interrupted attempt), it is adopted; more than one raises ``NEEDS_RECONCILIATION``. When absent, creates the
    checklist if needed (calling ``on_checklist`` before creating the item so the caller can journal its ID) and
    calls ``create_check_item``. If that call returns an ID in ``pre_item_ids`` (possible after a timeout when an
    exact-name duplicate already existed) or fails ambiguously (``NETWORK_ERROR`` or ``MALFORMED_RESPONSE``), rereads
    the card live and reconciles strictly against ``pre_item_ids``. Returns ``None`` when the card is gone or
    ``accept`` refuses the initial live read."""
    from kankan.boardreader import LIVE
    from kankan.trello import MALFORMED_RESPONSE

    excluded = set(pre_item_ids)
    current = board.card(card_id, LIVE)
    if current is None or (accept is not None and not accept(current)):
        return None
    existing_new = find_new_items(current, checklist, name, excluded, checklist_id=checklist_id)
    if len(existing_new) == 1:
        return existing_new[0]
    if len(existing_new) > 1:
        raise KankanError(Status.NEEDS_RECONCILIATION,
                          f"multiple new check items named {name!r} found on card {card_id}")

    matching = [c for c in _checklists(current, checklist) if checklist_id is None or c.id == checklist_id]
    if matching:
        target = matching[0]
    else:
        pos = position_above(current, WORKFLOW) if checklist == USER_COMMANDS else None
        target = board.client.create_checklist(card_id, checklist, pos=pos)
    if on_checklist is not None:
        on_checklist(target)

    def _reconcile_after(err: KankanError | None) -> tuple[Checklist, CheckItem]:
        after = board.card(card_id, LIVE)
        if after is not None:
            found = find_new_items(after, checklist, name, excluded, checklist_id=target.id)
            if len(found) == 1:
                return found[0]
            if len(found) > 1:
                raise KankanError(Status.NEEDS_RECONCILIATION,
                                  f"multiple new check items named {name!r} found on card {card_id}")
        if err is not None:
            raise err
        raise KankanError(Status.NETWORK_ERROR,
                          f"could not confirm creation of check item {name!r} on card {card_id}")

    try:
        created = board.client.create_check_item(target.id, name, ticked, card_id=card_id)
    except KankanError as err:
        if err.status == Status.NETWORK_ERROR or (err.data or {}).get(MALFORMED_RESPONSE):
            return _reconcile_after(err)
        raise
    if created.id in excluded:
        return _reconcile_after(None)
    return target, created


def delete_item(board: BoardReader, card_id: str, item_id: str) -> bool:
    """Delete ``item_id`` from ``card_id`` by ID on a live read; absent counts as success. Returns True if a delete
    request was issued, False when the card or item was already absent."""
    from kankan.boardreader import LIVE

    current = board.card(card_id, LIVE)
    if current is None:
        return False
    found = find_by_id(current, item_id)
    if found is None:
        return False
    board.client.delete_check_item(found[0].id, item_id, card_id=card_id)
    return True


def item_state_actions(actions: Iterable[Action], item_id: str, *, card_id: str | None = None) -> list[Action]:
    """Deduplicated ``updateCheckItemStateOnCard`` actions for ``item_id`` (and ``card_id`` when given), preserving
    input order and never treating action IDs as chronological evidence."""
    seen: set[str] = set()
    found: list[Action] = []
    for action in actions:
        if action.type != "updateCheckItemStateOnCard" or action.id in seen:
            continue
        card_data = action.data.get("card")
        if card_id is not None and isinstance(card_data, dict) and card_data.get("id") not in (None, card_id):
            continue
        check_item = action.data.get("checkItem")
        if isinstance(check_item, dict) and check_item.get("id") == item_id:
            seen.add(action.id)
            found.append(action)
    return found


def reconcile_item_unticked(
    board: BoardReader,
    card_id: str,
    checklist_id: str,
    checklist_name: str,
    item_id: str,
    since: str,
    *,
    accept: Callable[[Card], bool] | None = None,
    max_attempts: int = 5,
) -> ItemReconciliation:
    """Reconcile the exact item ``item_id`` in ``checklist_name`` (``checklist_id``) to unticked and capture all
    existing state-change action IDs for that item from ``since`` (normalization-reset T§3).

    Repeats if the item is re-ticked or another action for it arrives before the confirming live read finishes.
    Propagates ``KankanError`` from writes or paged history reads so an incomplete boundary is never recorded."""
    from kankan.boardreader import LIVE

    for _ in range(max(1, max_attempts)):
        live = board.card(card_id, LIVE)
        if live is None:
            return ItemReconciliation("missing")
        if accept is not None and not accept(live):
            return ItemReconciliation("rejected", card=live)
        found = find_by_id(live, item_id, checklist_name=checklist_name, checklist_id=checklist_id)
        if found is None:
            return ItemReconciliation("missing", card=live)
        if found[1].state == "complete":
            board.client.set_check_item(card_id, item_id, False)
            continue
        before_ids = {action.id for action in item_state_actions(
            board.check_item_history(card_id, since), item_id, card_id=card_id)}
        after = board.card(card_id, LIVE)
        if after is None:
            return ItemReconciliation("missing")
        if accept is not None and not accept(after):
            return ItemReconciliation("rejected", card=after)
        found_after = find_by_id(after, item_id, checklist_name=checklist_name, checklist_id=checklist_id)
        if found_after is None:
            return ItemReconciliation("missing", card=after)
        checklist_after, item_after = found_after
        if item_after.state == "complete":
            board.client.set_check_item(card_id, item_id, False)
            continue
        after_ids = {action.id for action in item_state_actions(
            board.check_item_history(card_id, since), item_id, card_id=card_id)}
        if after_ids != before_ids:
            continue
        return ItemReconciliation("settled", card=after, checklist=checklist_after, item=item_after,
                                  action_ids=tuple(sorted(after_ids)))
    return ItemReconciliation("unstable")


def confirm_item_tick(
    board: BoardReader,
    card_id: str,
    checklist_id: str,
    checklist_name: str,
    item_id: str,
    since: str,
    seen_action_ids: Collection[str],
    member_ids: Collection[str],
    accept: Callable[[Card], bool],
    *,
    exclude_member_ids: Collection[str] = (),
    before_time: str | None = None,
) -> TickEvidence:
    """Confirm a new checked board-member action for ``item_id`` using a live card read, paged ``check_item_history``,
    and a confirming live card read (normalization-reset T§3).

    Deduplicates action IDs and never uses action IDs for chronological ordering. When ``before_time`` (ISO 8601) is
    given, requires at least one qualifying action strictly earlier than it; equal or unparseable timestamps yield
    ``ambiguous``. Propagates ``KankanError`` from history reads (e.g. malformed or non-progressing pages)."""
    from kankan.boardreader import LIVE

    before = board.card(card_id, LIVE)
    if before is None:
        return TickEvidence("missing")
    found_before = find_by_id(before, item_id, checklist_name=checklist_name, checklist_id=checklist_id)
    if not accept(before):
        return TickEvidence("not_accepted", card=before,
                            checklist=found_before[0] if found_before is not None else None,
                            item=found_before[1] if found_before is not None else None)
    if found_before is None:
        return TickEvidence("item_missing", card=before)
    if found_before[1].state != "complete":
        return TickEvidence("unticked", card=before, checklist=found_before[0], item=found_before[1])

    seen = set(seen_action_ids)
    allowed = set(member_ids) - set(exclude_member_ids)
    candidates: list[Action] = []
    for action in item_state_actions(board.check_item_history(card_id, since), item_id, card_id=card_id):
        if action.id in seen or action.member_id not in allowed:
            continue
        checklist_data = action.data.get("checklist")
        if isinstance(checklist_data, dict) and checklist_data.get("id") not in (None, checklist_id):
            continue
        check_item = action.data.get("checkItem")
        if isinstance(check_item, dict) and check_item.get("state") == "complete":
            candidates.append(action)
    if not candidates:
        return TickEvidence("no_action", card=before, checklist=found_before[0], item=found_before[1])

    if before_time is not None:
        boundary = _parse_iso(before_time)
        if boundary is None:
            return TickEvidence("ambiguous", card=before, checklist=found_before[0], item=found_before[1],
                                actions=tuple(candidates))
        strictly_before: list[Action] = []
        saw_ambiguous = False
        for action in candidates:
            when = _parse_iso(action.date)
            if when is None or when == boundary:
                saw_ambiguous = True
            elif when < boundary:
                strictly_before.append(action)
        if not strictly_before:
            return TickEvidence("ambiguous" if saw_ambiguous else "no_action", card=before,
                                checklist=found_before[0], item=found_before[1], actions=tuple(candidates))
        candidates = strictly_before

    after = board.card(card_id, LIVE)
    if after is None:
        return TickEvidence("missing")
    found_after = find_by_id(after, item_id, checklist_name=checklist_name, checklist_id=checklist_id)
    if not accept(after):
        return TickEvidence("not_accepted", card=after,
                            checklist=found_after[0] if found_after is not None else None,
                            item=found_after[1] if found_after is not None else None,
                            actions=tuple(candidates))
    if found_after is None:
        return TickEvidence("item_missing", card=after)
    if found_after[1].state != "complete":
        return TickEvidence("unticked", card=after, checklist=found_after[0], item=found_after[1])
    return TickEvidence("confirmed", card=after, checklist=found_after[0], item=found_after[1],
                        actions=tuple(candidates))


def _unique_defaults(defaults: Sequence[tuple[str, bool]]) -> list[tuple[str, bool]]:
    by_name: dict[str, bool] = {}
    for name, ticked in defaults:
        by_name[name.strip()] = bool(ticked)
    return list(by_name.items())


def reset_diff(card: Card, defaults: Sequence[tuple[str, bool]], *,
               exclude_item_ids: Collection[str] = ()) -> ChecklistResetDiff:
    """Compare ``card``'s checklists against the frozen ``Workflow`` ``defaults`` (normalization-reset T§4):
    every missing ``Workflow`` default item is listed in ``missing``; every existing item (except ``exclude_item_ids``)
    whose tick differs from its ``Workflow`` default — or from ``False`` for legacy aliases, commands and all items
    outside ``Workflow`` — is listed in ``updates``."""
    unique = _unique_defaults(defaults)
    default_map = dict(unique)
    excluded = set(exclude_item_ids)
    missing = tuple((name, ticked) for name, ticked in unique if find(card, WORKFLOW, name) is None)
    updates: list[tuple[Checklist, CheckItem, bool]] = []
    for checklist in sorted(card.checklists, key=lambda c: c.pos):
        is_workflow = checklist.name == WORKFLOW
        for item in sorted(checklist.items, key=lambda i: i.pos):
            if item.id in excluded:
                continue
            desired = default_map[item.name.strip()] if is_workflow and item.name.strip() in default_map else False
            if (item.state == "complete") != desired:
                updates.append((checklist, item, desired))
    return ChecklistResetDiff(missing=missing, updates=tuple(updates))


def reset_checklists(board: BoardReader, card_id: str, defaults: Sequence[tuple[str, bool]], *,
                     exclude_item_ids: Collection[str] = (),
                     accept: Callable[[Card], bool] | None = None) -> bool:
    """Restore ``Workflow`` items to ``defaults`` (keeping existing checklist and item IDs and creating missing ones)
    and untick all other items except ``exclude_item_ids``, calling ``set_check_item`` only for differences
    (normalization-reset T§4). Returns False if the card is gone or ``accept`` refuses a live read, else True."""
    from kankan.boardreader import LIVE

    current = board.card(card_id, LIVE)
    if current is None or (accept is not None and not accept(current)):
        return False
    unique = _unique_defaults(defaults)
    had_missing = any(find(current, WORKFLOW, name) is None for name, _ in unique)
    if had_missing:
        if not ensure_items(board, current, WORKFLOW, unique, accept=accept):
            return False
        current = board.card(card_id, LIVE)
        if current is None or (accept is not None and not accept(current)):
            return False
    diff = reset_diff(current, unique, exclude_item_ids=exclude_item_ids)
    for _checklist, item, desired in diff.updates:
        board.client.set_check_item(card_id, item.id, desired)
    return True
