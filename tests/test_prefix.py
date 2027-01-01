"""Title prefixes (workflow technical §4.6): the emoji kankan puts before a card's title and their removal."""
import pytest

from kankan import fastpoll_titles, prefix
from kankan.trello import Card


def _card(name: str, card_id: str = "c1") -> Card:
    return Card(id=card_id, short="s1", board_id="b1", name=name, desc="", url="", list_id="l1",
                pos=1.0, label_ids=[], attachments=[], closed=False, last_activity="")


def test_prefixes_are_an_emoji_and_one_space():
    assert prefix.PREFIXES == {"working": "\U0001F477 ", "stalled": "\U0001F634 ", "waitinguser_warm": "\U0001F7E2 ",
                               "waitinguser_cold": "⚪ ", "waitingtests": "🧪 ", "normalized": "✅ ",
                               "waiting": "\U0001F6A6 "}
    assert prefix.WAITING == "\U0001F6A6 "
    for text in prefix.PREFIXES.values():
        assert text[-1] == " " and text[-2] != " " and len(text.rstrip(" ")) == len(text) - 1


@pytest.mark.parametrize("name, plain", [
    ("Add login", "Add login"),
    ("\U0001F477 Add login", "Add login"),
    ("✅ Add login", "Add login"),
    ("\U0001F6A6 Add login", "Add login"),
    ("\U0001F477 ✅ \U0001F7E2 Add login", "Add login"),  # repeated prefixes
    ("\U0001F477 ✅ \U0001F6A6 Add login", "Add login"),
    ("\U0001F7E2Add login", "Add login"),  # without the space
    ("\U0001F6A6Add login", "Add login"),
    ("⚪️ Add login", "Add login"),  # emoji variation selector
    ("🧪 Add login", "Add login"),
    ("🧪️Add login", "Add login"),
    ("✅️Add login", "Add login"),
    ("\U0001F6A6️Add login", "Add login"),
    ("\U0001F634  Add login", " Add login"),  # one space belongs to the prefix, the rest to the title
    ("\U0001F6A6  Add login", " Add login"),
    ("✅ ", ""),
    ("\U0001F6A6 ", ""),
    ("", ""),
    ("Add login ✅", "Add login ✅"),  # only at the start
    ("Add login \U0001F6A6", "Add login \U0001F6A6"),
    ("Fix \U0001F477 shift", "Fix \U0001F477 shift"),
    ("Fix \U0001F6A6 light", "Fix \U0001F6A6 light"),
    ("✅Done parsing", "Done parsing"),
    ("\U0001F6A6 🔥 Add login", "🔥 Add login"),
])
def test_plain_title_strips_repeated_prefixes_and_variation_selector(name, plain):
    assert prefix.plain_title(name) == plain


@pytest.mark.parametrize("name, expected", [
    ("\U0001F477 A", True),
    ("\U0001F634 A", True),
    ("\U0001F7E2 A", True),
    ("⚪\ufe0f A", True),
    ("🧪 A", True),
    ("✅ A", False),
    ("\U0001F6A6 A", False),
    ("\U0001F6A6\ufe0f A", False),
    ("✅ \U0001F6A6 A", False),
    ("\U0001F6A6 ✅ A", False),
    ("\U0001F6A6 \U0001F477 A", True),
    ("\U0001F477 \U0001F6A6 A", True),
    ("✅ \U0001F477 A", True),
    ("🔥 \U0001F477 A", False),
    ("🔥 \U0001F6A6 A", False),
    ("\U0001F477 🔥 A", True),
    ("Fix \U0001F477 shift", False),
    ("A", False),
    ("", False),
])
def test_has_instance_prefix(name, expected):
    assert prefix.has_instance_prefix(name) is expected


@pytest.mark.parametrize("name, expected", [
    ("\U0001F6A6 A", True),
    ("\U0001F6A6\ufe0fA", True),
    ("✅ \U0001F6A6 A", True),
    ("\U0001F477 \U0001F6A6 A", True),
    ("\U0001F6A6 ✅ A", True),
    ("\U0001F6A6 \U0001F477 A", True),
    ("\U0001F6A6 🔥 A", True),
    ("✅ A", False),
    ("\U0001F477 A", False),
    ("🔥 \U0001F6A6 A", False),
    ("Fix \U0001F6A6 light", False),
    ("A", False),
    ("", False),
])
def test_has_waiting_prefix(name, expected):
    assert prefix.has_waiting_prefix(name) is expected


@pytest.mark.parametrize("name, expected", [
    ("✅ A", False),
    ("✅ ✅ A", False),
    ("✅\ufe0f A", False),
    ("\U0001F477 A", True),
    ("🧪 A", True),
    ("\U0001F6A6 A", True),
    ("\U0001F6A6\ufe0fA", True),
    ("✅ \U0001F6A6 A", True),
    ("\U0001F6A6 ✅ A", True),
    ("\U0001F477 \U0001F6A6 A", True),
    ("🔥 \U0001F6A6 A", False),
    ("🔥 \U0001F477 A", False),
    ("A", False),
    ("", False),
])
def test_has_non_normalized_prefix(name, expected):
    assert prefix.has_non_normalized_prefix(name) is expected


@pytest.mark.parametrize("name, expected", [
    ("\U0001F6A6 A", False),
    ("\U0001F6A6 \U0001F6A6 A", False),
    ("\U0001F6A6\ufe0f A", False),
    ("\U0001F477 A", True),
    ("🧪 A", True),
    ("✅ A", True),
    ("✅\ufe0fA", True),
    ("\U0001F6A6 ✅ A", True),
    ("✅ \U0001F6A6 A", True),
    ("\U0001F477 \U0001F6A6 A", True),
    ("🔥 ✅ A", False),
    ("🔥 \U0001F477 A", False),
    ("A", False),
    ("", False),
])
def test_has_phase_stale_prefix(name, expected):
    assert prefix.has_phase_stale_prefix(name) is expected


@pytest.mark.parametrize("name, result", [
    ("A", "\U0001F6A6 A"),
    ("\U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F6A6 \U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F6A6A", "\U0001F6A6 A"),
    ("\U0001F6A6\ufe0f A", "\U0001F6A6 A"),
    ("\U0001F477 A", "\U0001F6A6 A"),
    ("✅ A", "\U0001F6A6 A"),
    ("\U0001F477 \U0001F6A6 A", "\U0001F6A6 A"),
    ("✅ \U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F6A6 ✅ A", "\U0001F6A6 A"),
    ("🔥 A", "\U0001F6A6 🔥 A"),
    ("", "\U0001F6A6 "),
    ("\U0001F6A6 ", "\U0001F6A6 "),
    ("\U0001F6A6  A", "\U0001F6A6  A"),
])
def test_with_waiting_prefix(name, result):
    assert prefix.with_waiting_prefix(name) == result


@pytest.mark.parametrize("name, kept", [
    ("\U0001F477 A", "A"),
    ("✅ \U0001F477 A", "✅ A"),
    ("\U0001F477 ✅ A", "✅ A"),
    ("✅ A", "✅ A"),
    ("\U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F6A6 \U0001F477 A", "\U0001F6A6 A"),
    ("\U0001F477 \U0001F6A6 A", "\U0001F6A6 A"),
    ("✅ \U0001F6A6 \U0001F477 A", "✅ \U0001F6A6 A"),
    ("\U0001F6A6\ufe0f \U0001F477 A", "\U0001F6A6\ufe0f A"),
    ("\U0001F6A6A", "\U0001F6A6A"),
    ("⚪\ufe0f A", "A"),  # emoji variation selector
    ("✅\ufe0f \U0001F634 A", "✅\ufe0f A"),
    ("\U0001F7E2A", "A"),  # without the space
    ("✅\U0001F477A", "✅A"),
    ("\U0001F477 \U0001F634 A", "A"),  # repeated prefixes
    ("Fix \U0001F477 shift", "Fix \U0001F477 shift"),  # only at the start
    ("A", "A"),
    ("", ""),
])
def test_without_instance_prefixes_keeps_normalized_and_waiting_marks(name, kept):
    assert prefix.without_instance_prefixes(name) == kept


@pytest.mark.parametrize("name, kept", [
    ("\U0001F477 A", "A"),
    ("\U0001F6A6 A", "A"),
    ("\U0001F6A6\ufe0f A", "A"),
    ("\U0001F6A6A", "A"),
    ("✅ \U0001F6A6 A", "✅ A"),
    ("\U0001F6A6 ✅ A", "✅ A"),
    ("\U0001F477 \U0001F6A6 A", "A"),
    ("✅ \U0001F477 \U0001F6A6 A", "✅ A"),
    ("✅\ufe0f \U0001F6A6 A", "✅\ufe0f A"),
    ("✅\U0001F6A6A", "✅A"),
    ("✅ A", "✅ A"),
    ("🔥 \U0001F6A6 A", "🔥 \U0001F6A6 A"),
    ("Fix \U0001F6A6 light", "Fix \U0001F6A6 light"),
    ("A", "A"),
    ("", ""),
])
def test_without_non_normalized_prefixes(name, kept):
    assert prefix.without_non_normalized_prefixes(name) == kept


@pytest.mark.parametrize("name, kept", [
    ("\U0001F477 A", "A"),
    ("✅ A", "A"),
    ("✅\ufe0f A", "A"),
    ("\U0001F6A6 ✅ A", "\U0001F6A6 A"),
    ("✅ \U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F477 \U0001F6A6 A", "\U0001F6A6 A"),
    ("\U0001F6A6 \U0001F477 ✅ A", "\U0001F6A6 A"),
    ("\U0001F6A6\ufe0f ✅ A", "\U0001F6A6\ufe0f A"),
    ("\U0001F6A6✅A", "\U0001F6A6A"),
    ("\U0001F6A6 A", "\U0001F6A6 A"),
    ("🔥 ✅ A", "🔥 ✅ A"),
    ("Fix ✅ done", "Fix ✅ done"),
    ("A", "A"),
    ("", ""),
])
def test_without_phase_stale_prefixes(name, kept):
    assert prefix.without_phase_stale_prefixes(name) == kept


@pytest.mark.parametrize("name, kept", [
    ("\U0001F6A6 A", "A"),
    ("\U0001F6A6 \U0001F6A6 A", "A"),
    ("\U0001F6A6\ufe0fA", "A"),
    ("✅ \U0001F6A6 A", "✅ A"),
    ("\U0001F6A6 ✅ A", "✅ A"),
    ("\U0001F477 \U0001F6A6 A", "\U0001F477 A"),
    ("\U0001F6A6 \U0001F477 A", "\U0001F477 A"),
    ("\U0001F477\ufe0f \U0001F6A6 A", "\U0001F477\ufe0f A"),
    ("✅ A", "✅ A"),
    ("\U0001F477 A", "\U0001F477 A"),
    ("🔥 \U0001F6A6 A", "🔥 \U0001F6A6 A"),
    ("\U0001F6A6 🔥 A", "🔥 A"),
    ("Fix \U0001F6A6 light", "Fix \U0001F6A6 light"),
    ("A", "A"),
    ("", ""),
])
def test_without_waiting_prefixes(name, kept):
    assert prefix.without_waiting_prefixes(name) == kept


def test_wanted_prefix_by_state_and_cache():
    assert prefix.wanted("working", True) == "\U0001F477 "
    assert prefix.wanted("working", False) == "\U0001F477 "
    assert prefix.wanted("stalled", True) == "\U0001F634 "
    assert prefix.wanted("waitinguser", True) == "\U0001F7E2 "
    assert prefix.wanted("waitinguser", False) == "⚪ "
    assert prefix.wanted("waitingtests", True) == "🧪 "
    assert prefix.wanted("waitingtests", False) == "🧪 "
    assert prefix.wanted("normalized", False) == "✅ "
    assert prefix.wanted("waiting", True) == "\U0001F6A6 "
    assert prefix.wanted("waiting", False) == "\U0001F6A6 "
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
    ("🔥 \U0001F6A6 Review Agents", 1), ("🔥 \U0001F6A6 🔥 Review Agents", 2),
    ("\U0001F6A6 🔥 Review Agents", 1), ("🔥 👷 \U0001F6A6 Review Agents", 1),
])
def test_leading_fires(name, count):
    assert prefix.leading_fires(name) == count


@pytest.mark.parametrize("name,result", [
    ("🔥 👷 Review Agents", "👷 Review Agents"),
    ("👷 🔥 Review Agents", "👷 Review Agents"),
    ("👷 Review Agents", None),
    ("🔥 \U0001F6A6 Review Agents", "\U0001F6A6 Review Agents"),
    ("\U0001F6A6 🔥 Review Agents", "\U0001F6A6 Review Agents"),
    ("\U0001F6A6 Review Agents", None),
])
def test_remove_one_fire(name, result):
    assert prefix.remove_one_fire(name) == result


def test_workflow_prefix_helpers_do_not_strip_fire():
    assert prefix.plain_title("🔥 👷 Review Agents") == "🔥 👷 Review Agents"
    assert prefix.plain_title("👷 🔥 Review Agents") == "🔥 Review Agents"
    assert prefix.plain_title("🔥 \U0001F6A6 Review Agents") == "🔥 \U0001F6A6 Review Agents"
    assert prefix.plain_title("\U0001F6A6 🔥 Review Agents") == "🔥 Review Agents"
    assert not prefix.has_instance_prefix("🔥 👷 Review Agents")
    assert not prefix.has_instance_prefix("🔥 Review Agents")
    assert prefix.has_instance_prefix("👷 🔥 Review Agents")


@pytest.mark.parametrize("name, owned, waiting, non_norm, phase_stale, instance", [
    ("🔥 \U0001F6A6 A", True, True, True, False, False),
    ("🔥 ✅ A", True, False, False, True, False),
    ("🔥 \U0001F477 A", True, False, True, True, True),
    ("🔥 A", True, False, False, False, False),
    ("🔥 \U0001F6A6 🔥 A", True, True, True, False, False),
    ("🔥 \U0001F6A6 A", False, False, False, False, False),
])
def test_fastpoll_titles_wrappers_respect_ownership(name, owned, waiting, non_norm, phase_stale, instance):
    entries = {"c1": {"state": "owned", "confirmed_source_fires": 0}} if owned else {}
    journal = fastpoll_titles.JournalView(entries)
    card = _card(name)
    assert fastpoll_titles.has_waiting_prefix(card, journal) is waiting
    assert fastpoll_titles.has_non_normalized_prefix(card, journal) is non_norm
    assert fastpoll_titles.has_phase_stale_prefix(card, journal) is phase_stale
    assert fastpoll_titles.has_instance_prefix(card, journal) is instance
