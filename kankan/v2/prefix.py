"""Card title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title, and their removal."""

from __future__ import annotations

# State name -> the prefix: an emoji followed by one ASCII space. ``working``, ``stalled`` and ``waitinguser`` are the
# instance states shown to the user (agents technical §5.3); ``normalized`` marks a card of ``Normalization``.
PREFIXES: dict[str, str] = {
    "working": "\U0001F477 ",
    "stalled": "\U0001F634 ",
    "waitinguser_warm": "\U0001F7E2 ",
    "waitinguser_cold": "⚪ ",
    "normalized": "✅ ",
}

_EMOJI: tuple[str, ...] = tuple(text[:-1] for text in PREFIXES.values())
_VARIATION_SELECTOR = "️"


def plain_title(name: str) -> str:
    """The title without any kankan prefix: every prefix at the start is removed, repeatedly, with or without its
    space and with an emoji variation selector tolerated. Tasks, commit messages, comments and status never show them."""
    while True:
        for emoji in _EMOJI:
            if name.startswith(emoji):
                rest = name[len(emoji):]
                if rest.startswith(_VARIATION_SELECTOR):
                    rest = rest[1:]
                name = rest[1:] if rest.startswith(" ") else rest
                break
        else:
            return name


def wanted(state: str, cache_warm: bool) -> str:
    """The prefix a card should carry for an instance ``state`` (``working``, ``stalled``, ``waitinguser``, any
    other state, such as ``idle``, none) or ``normalized``. ``cache_warm`` tells the two ``waitinguser`` variants."""
    if state == "waitinguser":
        state = "waitinguser_warm" if cache_warm else "waitinguser_cold"
    return PREFIXES.get(state, "")
