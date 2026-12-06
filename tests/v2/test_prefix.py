"""Title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title and their removal."""
import pytest

from kankan.v2 import prefix


def test_prefixes_are_an_emoji_and_one_space():
    assert prefix.PREFIXES == {"working": "\U0001F477 ", "stalled": "\U0001F634 ", "waitinguser_warm": "\U0001F7E2 ",
                               "waitinguser_cold": "⚪ ", "normalized": "✅ "}
    for text in prefix.PREFIXES.values():
        assert text[-1] == " " and text[-2] != " " and len(text.rstrip(" ")) == len(text) - 1


@pytest.mark.parametrize("name, plain", [
    ("Add login", "Add login"),
    ("\U0001F477 Add login", "Add login"),
    ("✅ Add login", "Add login"),
    ("\U0001F477 ✅ \U0001F7E2 Add login", "Add login"),  # repeated prefixes
    ("\U0001F7E2Add login", "Add login"),  # without the space
    ("⚪️ Add login", "Add login"),  # emoji variation selector
    ("✅️Add login", "Add login"),
    ("\U0001F634  Add login", " Add login"),  # one space belongs to the prefix, the rest to the title
    ("✅ ", ""),
    ("", ""),
    ("Add login ✅", "Add login ✅"),  # only at the start
    ("Fix \U0001F477 shift", "Fix \U0001F477 shift"),
    ("✅Done parsing", "Done parsing"),
])
def test_plain_title_strips_repeated_prefixes_and_variation_selector(name, plain):
    assert prefix.plain_title(name) == plain


def test_wanted_prefix_by_state_and_cache():
    assert prefix.wanted("working", True) == "\U0001F477 "
    assert prefix.wanted("working", False) == "\U0001F477 "
    assert prefix.wanted("stalled", True) == "\U0001F634 "
    assert prefix.wanted("waitinguser", True) == "\U0001F7E2 "
    assert prefix.wanted("waitinguser", False) == "⚪ "
    assert prefix.wanted("normalized", False) == "✅ "
    assert prefix.wanted("idle", True) == ""
    assert prefix.wanted("", True) == ""
