"""Card title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title, and their removal."""

from __future__ import annotations

from collections.abc import Callable

# State name -> the prefix: an emoji followed by one ASCII space. ``working``, ``stalled``, ``waitinguser`` and
# ``waitingtests`` are the instance states shown to the user (agents technical §5.3); ``normalized`` marks a card of
# ``Normalization``; ``waiting`` marks a card waiting for its turn in a phase list (waiting-prefix T§2).
PREFIXES: dict[str, str] = {
    "working": "\U0001F477 ",
    "stalled": "\U0001F634 ",
    "waitinguser_warm": "\U0001F7E2 ",
    "waitinguser_cold": "⚪ ",
    "waitingtests": "🧪 ",
    "normalized": "✅ ",
    "waiting": "\U0001F6A6 ",
}
WAITING: str = PREFIXES["waiting"]

_INSTANCE_EMOJI: frozenset[str] = frozenset(
    PREFIXES[state][:-1]
    for state in ("working", "stalled", "waitinguser_warm", "waitinguser_cold", "waitingtests")
)
_WAITING_EMOJI: str = PREFIXES["waiting"][:-1]
_NORMALIZED_EMOJI: str = PREFIXES["normalized"][:-1]
_EMOJI: tuple[str, ...] = tuple(text[:-1] for text in PREFIXES.values())
_VARIATION_SELECTOR = "️"
FAST_POLL = "\U0001F525 "
FAST_POLL_EMOJI = "\U0001F525"


def _split_prefix_once(name: str) -> tuple[str, str] | None:
    for emoji in _EMOJI:
        if name.startswith(emoji):
            rest = name[len(emoji):]
            if rest.startswith(_VARIATION_SELECTOR):
                rest = rest[1:]
            return emoji, (rest[1:] if rest.startswith(" ") else rest)
    return None


def _has_prefix(name: str, match: Callable[[str], bool]) -> bool:
    while True:
        split = _split_prefix_once(name)
        if split is None:
            return False
        emoji, rest = split
        if match(emoji):
            return True
        name = rest


def _without_prefixes(name: str, drop: Callable[[str], bool]) -> str:
    kept = ""
    while True:
        split = _split_prefix_once(name)
        if split is None:
            return kept + name
        emoji, rest = split
        if not drop(emoji):
            kept += name[:len(name) - len(rest)]
        name = rest


def strip_fast_poll_once(name: str) -> str | None:
    if not name.startswith(FAST_POLL_EMOJI):
        return None
    rest = name[len(FAST_POLL_EMOJI):]
    if rest.startswith(_VARIATION_SELECTOR):
        rest = rest[1:]
    return rest[1:] if rest.startswith(" ") else rest


def prepend_fast_poll(name: str) -> str:
    return FAST_POLL + name


def leading_fires(name: str) -> int:
    count = 0
    while True:
        rest = strip_fast_poll_once(name)
        if rest is not None:
            count += 1
        else:
            rest = plain_title_once(name)
            if rest is None:
                return count
        name = rest


def remove_one_fire(name: str) -> str | None:
    rest = name
    while True:
        stripped = strip_fast_poll_once(rest)
        if stripped is not None:
            return name[:len(name) - len(rest)] + stripped
        workflow = plain_title_once(rest)
        if workflow is None:
            return None
        rest = workflow


def plain_title(name: str) -> str:
    """The title without any kankan prefix: every prefix at the start is removed, repeatedly, with or without its
    space and with an emoji variation selector tolerated. Tasks, commit messages, comments and status never show them."""
    while True:
        stripped = plain_title_once(name)
        if stripped is None:
            return name
        name = stripped


def has_instance_prefix(name: str) -> bool:
    """Whether any leading kankan prefix is an instance-state prefix (``normalized`` and ``waiting`` are not)."""
    return _has_prefix(name, lambda emoji: emoji in _INSTANCE_EMOJI)


def has_waiting_prefix(name: str) -> bool:
    """Whether any leading kankan prefix is the ``waiting`` prefix."""
    return _has_prefix(name, lambda emoji: emoji == _WAITING_EMOJI)


def has_non_normalized_prefix(name: str) -> bool:
    """Whether any leading kankan prefix is not ``normalized`` (an instance prefix or ``waiting``)."""
    return _has_prefix(name, lambda emoji: emoji != _NORMALIZED_EMOJI)


def has_phase_stale_prefix(name: str) -> bool:
    """Whether any leading kankan prefix is not ``waiting`` (an instance prefix or ``normalized``)."""
    return _has_prefix(name, lambda emoji: emoji != _WAITING_EMOJI)


def with_waiting_prefix(name: str) -> str:
    """The title with a single ``waiting`` prefix replacing any leading kankan prefixes."""
    return WAITING + plain_title(name)


def without_instance_prefixes(name: str) -> str:
    """The title without leading instance-state prefixes: ``normalized`` and ``waiting`` marks stay as written."""
    return _without_prefixes(name, lambda emoji: emoji in _INSTANCE_EMOJI)


def without_non_normalized_prefixes(name: str) -> str:
    """The title without leading prefixes other than ``normalized`` (keeps ``normalized`` as written)."""
    return _without_prefixes(name, lambda emoji: emoji != _NORMALIZED_EMOJI)


def without_phase_stale_prefixes(name: str) -> str:
    """The title without leading prefixes other than ``waiting`` (keeps ``waiting`` as written)."""
    return _without_prefixes(name, lambda emoji: emoji != _WAITING_EMOJI)


def without_waiting_prefixes(name: str) -> str:
    """The title without leading ``waiting`` prefixes: any other leading prefix stays as written."""
    return _without_prefixes(name, lambda emoji: emoji == _WAITING_EMOJI)


def plain_title_once(name: str) -> str | None:
    """The title without its first kankan prefix, or None when it has none."""
    split = _split_prefix_once(name)
    return split[1] if split is not None else None


def wanted(state: str, cache_warm: bool) -> str:
    """The prefix a card should carry for an instance ``state`` (``working``, ``stalled``, ``waitinguser``, any
    other state, such as ``idle``, none), ``normalized`` or ``waiting``. ``cache_warm`` tells the two
    ``waitinguser`` variants."""
    if state == "waitinguser":
        state = "waitinguser_warm" if cache_warm else "waitinguser_cold"
    return PREFIXES.get(state, "")
