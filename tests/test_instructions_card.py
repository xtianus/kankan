"""The `Instructions` help card of the `kankan` list (card instructions F§23.6, T§23.6)."""

import pytest

from kankan import boardsettings, settings_setup
from kankan.boardreader import LIVE
from kankan.cardsections import INSTRUCTIONS_TITLE, help_text, parse

TYPES = ["claude", "codex"]
FOOTER = "This card is maintained by `kankan doctor`: edits to it are overwritten."


def _help_cards(project):
    read = project.trello.settings_cards(project.reload_config().settings_list)
    return [card for card in read.cards if card.name == INSTRUCTIONS_TITLE]


def _ensure(project):
    return settings_setup.ensure(project, boardsettings.adapters_for(project.paths), say=lambda text: None)


def test_help_text_deterministic_and_complete():
    text = help_text(["codex", "claude"])
    assert text == help_text(TYPES)
    blocks = text.split("```")[1::2]
    headings = [line for block in blocks for line in block.splitlines() if line.startswith("## agent:")]
    for target in ("claude", "codex", "all"):
        for suffix in ("", " implementation", " review"):
            assert f"## agent: {target}{suffix}" in headings
    assert "never override" in text and "cluade" in text and text.rstrip().endswith(FOOTER)
    assert parse(text, TYPES).valid and parse(text, TYPES).sections == ()


def test_init_creates_card(kproject):
    reports = _ensure(kproject)
    cards = _help_cards(kproject)
    assert len(cards) == 1 and cards[0].desc == help_text(TYPES)
    assert "Instructions card created" in reports


def test_no_rewrite_when_unchanged(kproject, fake_trello):
    _ensure(kproject)
    card = _help_cards(kproject)[0]
    fake_trello.state["cards"][card.id]["desc"] = help_text(TYPES).replace("\n", "  \r\n") + "\n\n"
    before = len(fake_trello.requests)
    assert not any("Instructions" in r for r in _ensure(kproject))
    assert not [r for r in fake_trello.requests[before:] if r[0] == "PUT" and card.id in r[1]]


def test_doctor_rewrites_after_user_edit_and_new_type(kproject, fake_trello, monkeypatch):
    _ensure(kproject)
    card = _help_cards(kproject)[0]
    fake_trello.state["cards"][card.id]["desc"] = "my notes"
    reports = _ensure(kproject)
    assert "Instructions card updated (agent types: claude, codex)" in reports
    assert _help_cards(kproject)[0].desc == help_text(TYPES)
    monkeypatch.setattr(settings_setup, "adapter_types", lambda paths=None: ["claude", "codex", "gemini"])
    reports = _ensure(kproject)
    assert "Instructions card updated (agent types: claude, codex, gemini)" in reports
    assert "## agent: gemini review" in _help_cards(kproject)[0].desc


def test_doctor_no_fix_reports(kproject, fake_trello):
    _ensure(kproject)
    card = _help_cards(kproject)[0]
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=False) is None
    fake_trello.state["cards"][card.id]["desc"] = "edited"
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=False) == "Instructions card outdated"
    assert _help_cards(kproject)[0].desc == "edited"
    del fake_trello.state["cards"][card.id]
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=False) == "Instructions card missing"


def test_deleted_card_recreated(kproject, fake_trello):
    _ensure(kproject)
    del fake_trello.state["cards"][_help_cards(kproject)[0].id]
    _ensure(kproject)
    assert len(_help_cards(kproject)) == 1


def test_duplicates_not_written(kproject, fake_trello):
    _ensure(kproject)
    extra = fake_trello.add_card(kproject.cfg.settings_list, INSTRUCTIONS_TITLE, desc="mine")
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=True) is None
    assert fake_trello.state["cards"][extra["id"]]["desc"] == "mine"
    first = [c for c in _help_cards(kproject) if c.id != extra["id"]][0]
    del fake_trello.state["cards"][first.id]
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=True).startswith("Instructions card updated")
    assert fake_trello.state["cards"][extra["id"]]["desc"] == help_text(TYPES)


def test_new_board_has_alerts_first_and_instructions_second(kproject, fake_trello):
    """alerts F§30.2: on a new board `Alerts` is first and `Instructions` second, both with members."""
    reports = _ensure(kproject)
    assert "Alerts card created" in reports and "Instructions card created" in reports
    cards = kproject.trello.settings_cards(kproject.cfg.settings_list).cards
    assert [c.name for c in cards[:2]] == ["Alerts", INSTRUCTIONS_TITLE]
    assert fake_trello.state["cards"][cards[0].id]["idMembers"] == [fake_trello.owner["id"]]


def test_cards_are_never_moved(kproject, fake_trello):
    """alerts F§30.8: a card dragged above the `Instructions` or `Login` card stays there; nothing is reported."""
    _ensure(kproject)
    list_id = kproject.cfg.settings_list
    first = min(c["pos"] for c in fake_trello.state["cards"].values() if c["idList"] == list_id)
    fake_trello.add_card(list_id, "Login", desc="paused", pos=first / 2)
    dragged = fake_trello.add_card(list_id, "Dragged above", pos=first / 4)
    order = [c.id for c in kproject.trello.settings_cards(list_id).cards]
    assert settings_setup.ensure_instructions_card(kproject, TYPES, write=False) is None
    assert settings_setup.ensure_alerts_card(kproject, write=False) is None
    _ensure(kproject)
    assert [c.id for c in kproject.trello.settings_cards(list_id).cards] == order and order[0] == dragged["id"]


def test_missing_instructions_recreated_above_an_existing_alerts_card(kproject, fake_trello):
    _ensure(kproject)
    del fake_trello.state["cards"][_help_cards(kproject)[0].id]
    _ensure(kproject)
    cards = kproject.trello.settings_cards(kproject.cfg.settings_list).cards
    assert [c.name for c in cards[:2]] == [INSTRUCTIONS_TITLE, "Alerts"]


def test_alerts_card_rewritten_and_reported(kproject, fake_trello):
    from kankan import messages
    _ensure(kproject)
    card = next(c for c in fake_trello.state["cards"].values() if c["name"] == "Alerts")
    card["desc"] = messages.ALERTS_DESC + "  \n\n"
    assert settings_setup.ensure_alerts_card(kproject, write=False) is None  # whitespace is no difference
    card["desc"] = "edited"
    assert settings_setup.ensure_alerts_card(kproject, write=False) == "Alerts card outdated"
    assert card["desc"] == "edited"
    assert "Alerts card updated" in _ensure(kproject)
    assert card["desc"] == messages.ALERTS_DESC
    card["closed"] = True
    assert settings_setup.ensure_alerts_card(kproject, write=False) == "Alerts card missing"


@pytest.mark.parametrize("title", ["Login", "Alerts"])
def test_reserved_card_is_never_a_setting(kproject, fake_trello, title):
    """agentlogin F§9, alerts F§30.2: `Login` and `Alerts` are reserved names; two open cards are reported on both."""
    _ensure(kproject)
    list_id = kproject.cfg.settings_list
    for card in list(fake_trello.state["cards"].values()):
        if card["name"] == title:
            del fake_trello.state["cards"][card["id"]]
    one = fake_trello.add_card(list_id, title, desc="paused")
    error = kproject.cfg.label_error

    def evaluate():
        for card in fake_trello.state["cards"].values():  # settled: last activity well in the past
            card["dateLastActivity"] = "2020-01-01T00:00:00.000Z"
        read = boardsettings.from_snapshot(kproject, kproject.board.snapshot(LIVE))
        boardsettings.apply_read(kproject, read, boardsettings.adapters_for(kproject.paths))
        boardsettings.drain_actions(kproject)
    evaluate()
    assert error not in fake_trello.state["cards"][one["id"]]["idLabels"]
    two = fake_trello.add_card(list_id, title, desc="again")
    evaluate()
    assert error in fake_trello.state["cards"][one["id"]]["idLabels"]
    assert error in fake_trello.state["cards"][two["id"]]["idLabels"]
