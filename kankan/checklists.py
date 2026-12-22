"""Card checklists (workflow functional §4.3, technical §4.3): the fixed-name ``Workflow`` items, reading an option and
adding the checklists and items kankan owns."""

from __future__ import annotations

from typing import TYPE_CHECKING

from kankan.trello import Card, CheckItem, Checklist

if TYPE_CHECKING:
    from kankan.boardreader import BoardReader
    from kankan.tune import Settings

WORKFLOW = "Workflow"
USER_COMMANDS = "User Commands"
KANKAN = "kankan"
SKIP_AFFECTED_FILES_CHECK = "skip affected files check"
QUESTION_DONE = "Question done"  # in `User Commands`: a question card the user ends (workflow F§7)

# The fixed-name items of the ``Workflow`` checklist, in the order of workflow functional §4.3. Each is also a
# workflow default of the settings (``workflow.<item>``, spaces as ``-``).
WORKFLOW_ITEMS: tuple[str, ...] = (
    "skip functional specification",
    "skip technical specification",
    "skip implementation plan",
    "skip analysis phase",
    "skip review phase",
    "skip all tests",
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
FORMER_NAMES: dict[str, str] = {"skip partner in implementation": "skip strong-weak collaboration in implementation"}

_PHASES = ("analysis", "impl", "review")  # the phases that have ``only use`` items, in the order they are offered
_PHASE_NAMES = {"analysis": "analysis", "impl": "implementation", "review": "review"}
_SHORTCUT_HARNESSES = ("claude", "codex")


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


def only_use_items(phase_types: dict[str, list[str]], phase_harnesses: dict[str, list[str]]) -> list[str]:
    """The ``only use`` items normalization offers (workflow technical §4.3), from the effective types and the harnesses
    of each phase (keys ``analysis``, ``impl``, ``review``; a missing phase has none): one type item per type of each
    phase, then one harness item per harness of each phase, then the ``claude`` and ``codex`` shortcuts of the three
    phases not listed yet. Phases go in the order analysis, implementation, review; the phase ``impl`` is named
    ``implementation`` in the items."""
    result: list[str] = []

    def offer(who: str, phase: str) -> None:
        name = f"only use {who} for {_PHASE_NAMES[phase]}"
        if name not in result:
            result.append(name)

    for phase in _PHASES:
        for agent_type in phase_types.get(phase, []):
            offer(agent_type, phase)
    for phase in _PHASES:
        for harness in phase_harnesses.get(phase, []):
            offer(harness, phase)
    for phase in _PHASES:
        for harness in _SHORTCUT_HARNESSES:
            offer(harness, phase)
    return result


def ensure_items(board: BoardReader, card: Card, checklist: str, wanted: list[tuple[str, bool]]) -> None:
    """Add to the card's checklist ``checklist`` the ``wanted`` items (name, ticked) it lacks, creating the checklist
    when no checklist of that name exists. The tick of an item already present is never changed (workflow functional
    §4.3), and a missing item is added unticked or ticked as asked. ``card`` says what to look for; before each write
    the card is read again, so an item or a checklist added meanwhile (by the user, or by an interrupted earlier call)
    is not added twice. A card that is gone needs nothing."""
    from kankan.boardreader import LIVE
    client = board.client
    for name, ticked in wanted:
        if find(card, checklist, name) is not None:
            continue
        current = board.card(card.id, LIVE)
        if current is None:
            return
        card = current
        if find(card, checklist, name) is not None:
            continue
        existing = _checklists(card, checklist)
        if existing:
            target = existing[0]
        else:
            pos = position_above(card, WORKFLOW) if checklist == USER_COMMANDS else None
            target = client.create_checklist(card.id, checklist, pos=pos)
        client.create_check_item(target.id, name, ticked, card_id=card.id)
