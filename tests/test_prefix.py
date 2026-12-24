"""Title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title and their removal."""
import pytest

from kankan import prefix


def test_prefixes_are_an_emoji_and_one_space():
    assert prefix.PREFIXES == {"working": "\U0001F477 ", "stalled": "\U0001F634 ", "waitinguser_warm": "\U0001F7E2 ",
                               "waitinguser_cold": "⚪ ", "waitingtests": "🧪 ", "normalized": "✅ "}
    for text in prefix.PREFIXES.values():
        assert text[-1] == " " and text[-2] != " " and len(text.rstrip(" ")) == len(text) - 1


@pytest.mark.parametrize("name, plain", [
    ("Add login", "Add login"),
    ("\U0001F477 Add login", "Add login"),
    ("✅ Add login", "Add login"),
    ("\U0001F477 ✅ \U0001F7E2 Add login", "Add login"),  # repeated prefixes
    ("\U0001F7E2Add login", "Add login"),  # without the space
    ("⚪️ Add login", "Add login"),  # emoji variation selector
    ("🧪 Add login", "Add login"),
    ("🧪️Add login", "Add login"),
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


@pytest.mark.parametrize("name, kept", [
    ("\U0001F477 A", "A"),
    ("✅ \U0001F477 A", "✅ A"),
    ("\U0001F477 ✅ A", "✅ A"),
    ("✅ A", "✅ A"),
    ("⚪\ufe0f A", "A"),  # emoji variation selector
    ("✅\ufe0f \U0001F634 A", "✅\ufe0f A"),
    ("\U0001F7E2A", "A"),  # without the space
    ("✅\U0001F477A", "✅A"),
    ("\U0001F477 \U0001F634 A", "A"),  # repeated prefixes
    ("Fix \U0001F477 shift", "Fix \U0001F477 shift"),  # only at the start
    ("A", "A"),
    ("", ""),
])
def test_without_instance_prefixes_keeps_the_normalized_mark(name, kept):
    assert prefix.without_instance_prefixes(name) == kept


def test_wanted_prefix_by_state_and_cache():
    assert prefix.wanted("working", True) == "\U0001F477 "
    assert prefix.wanted("working", False) == "\U0001F477 "
    assert prefix.wanted("stalled", True) == "\U0001F634 "
    assert prefix.wanted("waitinguser", True) == "\U0001F7E2 "
    assert prefix.wanted("waitinguser", False) == "⚪ "
    assert prefix.wanted("waitingtests", True) == "🧪 "
    assert prefix.wanted("waitingtests", False) == "🧪 "
    assert prefix.wanted("normalized", False) == "✅ "
    assert prefix.wanted("idle", True) == ""
    assert prefix.wanted("", True) == ""


def test_fast_poll_strip_and_prepend():
    assert prefix.FAST_POLL == "🔥 "
    assert prefix.prepend_fast_poll("Review Agents") == "🔥 Review Agents"
    assert prefix.strip_fast_poll_once("🔥 Review Agents") == "Review Agents"
    assert prefix.strip_fast_poll_once("🔥Review Agents") == "Review Agents"
    assert prefix.strip_fast_poll_once("🔥️ Review Agents") == "Review Agents"
    assert prefix.strip_fast_poll_once("Review Agents") is None


@pytest.mark.parametrize("name,count", [
    ("🔥 Review Agents", 1), ("🔥 🔥 Review Agents", 2),
    ("🔥 👷 Review Agents", 1), ("🔥 👷 🔥 Review Agents", 2),
    ("👷 🔥 Review Agents", 1), ("Review 🔥 Agents", 0),
])
def test_leading_fires(name, count):
    assert prefix.leading_fires(name) == count


@pytest.mark.parametrize("name,result", [
    ("🔥 👷 Review Agents", "👷 Review Agents"),
    ("👷 🔥 Review Agents", "👷 Review Agents"),
    ("👷 Review Agents", None),
])
def test_remove_one_fire(name, result):
    assert prefix.remove_one_fire(name) == result


def test_workflow_prefix_helpers_do_not_strip_fire():
    assert prefix.plain_title("🔥 👷 Review Agents") == "🔥 👷 Review Agents"
    assert prefix.plain_title("👷 🔥 Review Agents") == "🔥 Review Agents"
    assert not prefix.has_instance_prefix("🔥 👷 Review Agents")
    assert not prefix.has_instance_prefix("🔥 Review Agents")
    assert prefix.has_instance_prefix("👷 🔥 Review Agents")
