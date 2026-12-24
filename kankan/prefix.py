"""Card title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title, and their removal."""

from __future__ import annotations

# State name -> the prefix: an emoji followed by one ASCII space. ``working``, ``stalled``, ``waitinguser`` and
# ``waitingtests`` are the instance states shown to the user (agents technical §5.3); ``normalized`` marks a card of
# ``Normalization``.
PREFIXES: dict[str, str] = {
    "working": "\U0001F477 ",
    "stalled": "\U0001F634 ",
    "waitinguser_warm": "\U0001F7E2 ",
    "waitinguser_cold": "⚪ ",
    "waitingtests": "🧪 ",
    "normalized": "✅ ",
}

_EMOJI: tuple[str, ...] = tuple(text[:-1] for text in PREFIXES.values())
_VARIATION_SELECTOR = "️"
FAST_POLL = "\U0001F525 "
FAST_POLL_EMOJI = "\U0001F525"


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
    """Whether the title starts with an instance-state prefix, among any kankan prefixes: the ``normalized`` mark is
    not one (a normalized card the user moved keeps it until the dispatcher sees the card, workflow T§6)."""
    normalized = PREFIXES["normalized"][:-1]
    while True:
        stripped = plain_title_once(name)
        if stripped is None:
            return False
        if not name.startswith(normalized):
            return True
        name = stripped


def without_instance_prefixes(name: str) -> str:
    """The title without the instance-state prefixes among its leading kankan prefixes: every ``normalized`` mark
    there stays as written (done-prefix T§2), since normalization or the user may have put it."""
    normalized = PREFIXES["normalized"][:-1]
    kept = ""
    while True:
        rest = plain_title_once(name)
        if rest is None:
            return kept + name
        if name.startswith(normalized):
            kept += name[:len(name) - len(rest)]
        name = rest


def plain_title_once(name: str) -> str | None:
    """The title without its first kankan prefix, or None when it has none."""
    for emoji in _EMOJI:
        if name.startswith(emoji):
            rest = name[len(emoji):]
            if rest.startswith(_VARIATION_SELECTOR):
                rest = rest[1:]
            return rest[1:] if rest.startswith(" ") else rest
    return None


def wanted(state: str, cache_warm: bool) -> str:
    """The prefix a card should carry for an instance ``state`` (``working``, ``stalled``, ``waitinguser``, any
    other state, such as ``idle``, none) or ``normalized``. ``cache_warm`` tells the two ``waitinguser`` variants."""
    if state == "waitinguser":
        state = "waitinguser_warm" if cache_warm else "waitinguser_cold"
    return PREFIXES.get(state, "")
