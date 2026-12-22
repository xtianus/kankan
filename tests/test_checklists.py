"""Card checklists (workflow functional §4.3, technical §4.3): recognized by exact name, items by trimmed name."""
from pathlib import Path

import pytest

from kankan.boardreader import BoardReader

from kankan.trello import Card, CheckItem, Checklist, TrelloClient
from kankan import checklists, tune
from tests.fakes.fake_trello import KEY, TOKEN, FakeTrello


def card_with(*lists):
    """A decoded card whose checklists are ``(name, pos, [(item name, state, pos)])``."""
    card = Card("c1", "abc", "b1", "Title", "", "", "l1", 1.0, [], [], False, "")
    card.checklists = [Checklist(f"cl{index}", "c1", name, pos, [CheckItem(f"i{index}{n}", item, state, ipos)
                                                                  for n, (item, state, ipos) in enumerate(items)])
                       for index, (name, pos, items) in enumerate(lists)]
    return card


def test_workflow_items_are_the_seventeen_of_the_specification_in_order():
    assert checklists.USER_COMMANDS == "User Commands"
    assert checklists.SKIP_AFFECTED_FILES_CHECK == "skip affected files check"
    assert checklists.WORKFLOW_ITEMS == (
        "skip functional specification", "skip technical specification", "skip implementation plan",
        "skip analysis phase", "skip review phase", "skip all tests", "skip full test suite and kankan verify",
        "skip affected files check", "skip teamreview in analysis", "skip teamreview in implementation",
        "skip partner in implementation",  # strong-weak F§3
        "skip partner in review", "skip partner in integration",  # partner-tests F§3.1
        "automatically approve functional specifications", "automatically approve technical specification",
        "automatically approve implementation plan in analysis",
        "automatically approve implementation plan in implementation")


def test_items_merge_same_name_checklists_in_board_order_and_match_items_after_trimming():
    card = card_with(("Workflow", 20, [("skip all tests", "incomplete", 2), (" skip review phase ", "complete", 1)]),
                     ("Other", 5, [("x", "incomplete", 1)]),
                     ("Workflow", 10, [("skip analysis phase", "complete", 1)]),
                     ("workflow", 1, [("lower case is another checklist", "incomplete", 1)]),
                     (" Workflow ", 2, [("a padded name is another checklist", "incomplete", 1)]))
    assert [item.name for item in checklists.items(card, "Workflow")] == [
        "skip analysis phase", " skip review phase ", "skip all tests"]
    assert checklists.items(card, "User Commands") == []
    assert checklists.items(card_with(), "Workflow") == []


@pytest.mark.parametrize(("checklist_positions", "expected"), [
    ([("workflow", 10)], None),
    ([("Workflow", 20)], 10),
    ([("Other", 10), ("Workflow", 20)], 15),
    ([("Other", 30), ("Workflow", 20)], 10),
    ([("Workflow", 40), ("Other", 10), ("Workflow", 20)], 15),
])
def test_position_above_the_first_workflow(checklist_positions, expected):
    card = card_with(*[(name, pos, []) for name, pos in checklist_positions])
    assert checklists.position_above(card, "Workflow") == expected


def test_option_tick_wins_over_the_default():
    settings = tune.Settings.load(Path("/nonexistent-main-checkout"))
    card = card_with(("Workflow", 1, [("skip review phase", "complete", 1), (" skip all tests ", "incomplete", 2)]))
    assert checklists.option(card, "skip review phase", settings) is True
    assert checklists.option(card, "skip all tests", settings) is False  # trimmed name, unticked


def test_option_falls_back_to_workflow_default_with_dashes(tmp_path):
    folder = tmp_path / "kankan.tune"
    folder.mkdir()
    (folder / "config.properties").write_text("workflow.skip-review-phase=yes\n"
                                              "workflow.skip-full-test-suite-and-kankan-verify = yes\n")
    settings = tune.Settings.load(tmp_path)
    assert checklists.option(card_with(), "skip review phase", settings) is True
    assert checklists.option(card_with(("Workflow", 1, [])), "skip review phase", settings) is True  # item missing
    assert checklists.option(card_with(), "skip full test suite and kankan verify", settings) is True
    assert checklists.option(card_with(), "skip all tests", settings) is False
    assert checklists.option(card_with(), "only use claude for analysis", settings) is False  # no default
    ticked_off = card_with(("Workflow", 1, [("skip review phase", "incomplete", 1)]))
    assert checklists.option(ticked_off, "skip review phase", settings) is False  # the card's own item wins


def test_option_reads_the_former_name_of_a_renamed_item(tmp_path):
    """strong-weak F§3: a card normalized before the rename keeps working; the new name wins when both are there."""
    folder = tmp_path / "kankan.tune"
    folder.mkdir()
    (folder / "config.properties").write_text("workflow.skip-partner-in-implementation=yes\n")
    settings = tune.Settings.load(tmp_path)
    new, former = "skip partner in implementation", "skip strong-weak collaboration in implementation"
    assert checklists.FORMER_NAMES[new] == former
    assert checklists.option(card_with(("Workflow", 1, [(former, "incomplete", 1)])), new, settings) is False
    assert checklists.option(card_with(("Workflow", 1, [(former, "complete", 1)])), new, settings) is True
    both = card_with(("Workflow", 1, [(former, "complete", 1), (new, "incomplete", 2)]))
    assert checklists.option(both, new, settings) is False  # the new name wins
    assert checklists.option(card_with(("Workflow", 1, [])), new, settings) is True  # neither: the default


def test_only_use_items_order_and_implementation_phase_name():
    items = checklists.only_use_items(
        {"analysis": ["claude-opus4.7-high"], "impl": ["claude-opus4.7-high", "codex-gpt6-high"],
         "review": ["codex-gpt6-high"]},
        {"analysis": ["claude"], "impl": ["claude", "codex"], "review": ["codex"]})
    assert items == [
        # one item per effective type of each phase
        "only use claude-opus4.7-high for analysis",
        "only use claude-opus4.7-high for implementation", "only use codex-gpt6-high for implementation",
        "only use codex-gpt6-high for review",
        # then one per harness configured for each phase
        "only use claude for analysis", "only use claude for implementation", "only use codex for implementation",
        "only use codex for review",
        # then the fixed claude and codex shortcuts for the three phases, when not listed yet
        "only use codex for analysis", "only use claude for review"]
    assert all("for impl " not in item and not item.endswith(" for impl") for item in items)


def test_only_use_items_fixed_shortcuts_without_phase_settings_and_no_duplicates():
    assert checklists.only_use_items({}, {}) == [
        "only use claude for analysis", "only use codex for analysis",
        "only use claude for implementation", "only use codex for implementation",
        "only use claude for review", "only use codex for review"]
    # a type named like a harness, and a harness repeated, are listed once
    assert checklists.only_use_items({"review": ["claude"], "analysis": []}, {"review": ["claude", "claude"]}) == [
        "only use claude for review",
        "only use claude for analysis", "only use codex for analysis",
        "only use claude for implementation", "only use codex for implementation",
        "only use codex for review"]


@pytest.fixture
def fake():
    with FakeTrello() as server:
        yield server


@pytest.fixture
def trello(fake):
    return TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=0.5)


@pytest.fixture
def reader(trello):
    return BoardReader.unbound(trello)


@pytest.fixture
def card_id(fake):
    board = fake.add_board("b")
    return fake.add_card(fake.add_list(board["id"], "Normalization")["id"], "First")["id"]


def writes(fake):
    return [(method, path) for method, path in fake.requests if method in ("POST", "PUT", "DELETE")]


def item_states(fake, card_id, name="Workflow"):
    return {i["name"]: i["state"] for cl in fake.state["checklists"].values() if cl["idCard"] == card_id and cl["name"] == name
            for i in cl["checkItems"]}


def test_ensure_items_preserves_existing_ticks(fake, trello, reader, card_id):
    checklist = trello.create_checklist(card_id, "Workflow")
    trello.create_check_item(checklist.id, "skip review phase", True, 1)
    trello.create_check_item(checklist.id, "skip all tests", False, 2)
    before = len(fake.requests)
    checklists.ensure_items(reader, trello.card(card_id), "Workflow", [
        ("skip review phase", False), ("skip all tests", True), ("skip analysis phase", True),
        ("skip teamreview in analysis", False)])
    assert item_states(fake, card_id) == {"skip review phase": "complete", "skip all tests": "incomplete",
                                          "skip analysis phase": "complete", "skip teamreview in analysis": "incomplete"}
    assert not [r for r in fake.requests[before:] if r[0] == "PUT"]  # no tick or untick was written
    # a second call finds everything and writes nothing
    before = len(fake.requests)
    checklists.ensure_items(reader, trello.card(card_id), "Workflow", [("skip review phase", True),
                                                                      ("skip analysis phase", False)])
    assert not [r for r in fake.requests[before:] if r[0] in ("POST", "PUT", "DELETE")]


@pytest.mark.parametrize(("initial", "expected"), [
    (["Workflow"], ["User Commands", "Workflow"]),
    (["Above", "Workflow", "Below"], ["Above", "User Commands", "Workflow", "Below"]),
    (["Other"], ["Other", "User Commands"]),
    (["Workflow", "User Commands"], ["Workflow", "User Commands"]),
])
def test_ensure_items_positions_user_commands_only_on_creation(fake, trello, reader, card_id, initial, expected):
    stale = trello.card(card_id)
    existing = [trello.create_checklist(card_id, name) for name in initial]
    before = len(fake.requests)

    checklists.ensure_items(reader, stale, "User Commands", [("Functional spec accepted", False)])

    saved = trello.card(card_id)
    assert [c.name for c in sorted(saved.checklists, key=lambda checklist: checklist.pos)] == expected
    assert {c.id: c.pos for c in saved.checklists if c.name in initial} == {c.id: c.pos for c in existing}
    assert item_states(fake, card_id, "User Commands") == {"Functional spec accepted": "incomplete"}
    assert all(method != "PUT" for method, _ in fake.requests[before:])


def test_ensure_items_creates_workflow_without_position(fake, trello, reader, card_id):
    checklists.ensure_items(reader, trello.card(card_id), "Workflow", [("skip all tests", False)])
    path = f"/1/cards/{card_id}/checklists"
    assert [params for method, route, params in fake.request_params if (method, route) == ("POST", path)] == [
        {"name": "Workflow"}]


def test_ensure_items_creates_the_checklist_once_with_items_in_order(fake, trello, reader, card_id):
    checklists.ensure_items(reader, trello.card(card_id), "User Commands", [("Functional spec accepted", False)])
    checklists.ensure_items(reader, trello.card(card_id), "User Commands", [("Functional spec accepted", False),
                                                                           ("Technical spec accepted", False)])
    card = trello.card(card_id)
    assert [c.name for c in card.checklists] == ["User Commands"]
    assert [i.name for i in card.checklists[0].items] == ["Functional spec accepted", "Technical spec accepted"]
    assert sum(1 for m, p in fake.requests if m == "POST" and p.endswith("/checklists")) == 1


def test_ensure_items_rereads_the_card_before_each_write(fake, trello, reader, card_id):
    stale = trello.card(card_id)  # no checklist yet
    checklist = trello.create_checklist(card_id, "Workflow")  # the user adds it after the snapshot
    trello.create_check_item(checklist.id, "skip review phase", True, 1)
    before = len(fake.requests)
    checklists.ensure_items(reader, stale, "Workflow", [("skip review phase", False)])
    assert not [r for r in fake.requests[before:] if r[0] in ("POST", "PUT", "DELETE")]
    assert item_states(fake, card_id) == {"skip review phase": "complete"}
    # an item missing from the snapshot but present now is not duplicated; the missing one is added to that checklist
    checklists.ensure_items(reader, stale, "Workflow", [("skip review phase", False), ("skip all tests", False)])
    assert [cl["name"] for cl in fake.state["checklists"].values()] == ["Workflow"]
    assert item_states(fake, card_id) == {"skip review phase": "complete", "skip all tests": "incomplete"}


def test_ensure_items_adds_to_the_first_of_same_name_checklists_and_matches_trimmed(fake, trello, reader, card_id):
    first = trello.create_checklist(card_id, "Workflow")
    trello.create_check_item(first.id, " skip review phase ", True, 1)
    second = trello.create_checklist(card_id, "Workflow")
    trello.create_check_item(second.id, "skip all tests", False, 1)
    checklists.ensure_items(reader, trello.card(card_id), "Workflow", [("skip review phase", False),
                                                                      ("skip all tests", True), ("new item", False)])
    names = lambda cl: [i["name"] for i in fake.state["checklists"][cl.id]["checkItems"]]  # noqa: E731
    assert names(first) == [" skip review phase ", "new item"]
    assert names(second) == ["skip all tests"]


def test_ensure_items_does_nothing_for_a_deleted_card(fake, trello, reader, card_id):
    snapshot = trello.card(card_id)
    fake.user_delete(card_id)
    before = len(fake.requests)
    checklists.ensure_items(reader, snapshot, "Workflow", [("skip review phase", False)])
    assert not [r for r in fake.requests[before:] if r[0] in ("POST", "PUT", "DELETE")]


def test_skip_affected_files_check_default_and_explicit_untick(tmp_path):
    option = checklists.SKIP_AFFECTED_FILES_CHECK
    missing = (card_with(), card_with(("Workflow", 1, [])))
    settings = tune.Settings.load(tmp_path)
    assert all(not checklists.option(card, option, settings) for card in missing)
    folder = tmp_path / "kankan.tune"
    folder.mkdir()
    (folder / "config.properties").write_text("workflow.skip-affected-files-check=yes\n")
    settings = tune.Settings.load(tmp_path)
    assert all(checklists.option(card, option, settings) for card in missing)
    unticked = card_with(("Workflow", 1, [(option, "incomplete", 1)]))
    assert not checklists.option(unticked, option, settings)
