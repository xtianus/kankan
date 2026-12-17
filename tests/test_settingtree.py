"""Unit tests of the choice trees (setting-tree T§10 "Unit")."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from kankan import messages, settingtree as st
from kankan.adapters import adapter_types, load_adapter
from kankan.model_catalog import offered_types

EFFORTS = ("high", "medium", "low")
CODEX = tuple(f"codex-gpt62{v}-{e}" for v in ("astra", "sol", "terra", "luna") for e in EFFORTS) \
    + tuple(f"codex-gpt61{v}-{e}" for v in ("sol", "terra") for e in EFFORTS) \
    + tuple(f"codex-gpt6{v}-{e}" for v in ("", "sol") for e in EFFORTS)
CLAUDE = tuple(f"claude-{m}-{e}" for m in ("fable5", "opus55", "opus5", "sonnet55", "haiku45") for e in EFFORTS) \
    + ("claude-haiku4-low",)


def items(*spec: str) -> list[tuple[str, bool, float]]:
    """``"62+"`` is ticked, ``"sol"`` unticked, in position order."""
    return [(s.rstrip("+"), s.endswith("+"), float(i)) for i, s in enumerate(spec)]


@dataclass(frozen=True)
class FakeItem:
    id: str
    name: str
    state: str
    pos: float


def checklist(*spec: str) -> list[FakeItem]:
    return [FakeItem(f"i{i}", s.rstrip("+"), "complete" if s.endswith("+") else "incomplete", float((i + 1) * 1024))
            for i, s in enumerate(spec)]


codex = st.Tree.of(CODEX)
claude = st.Tree.of(CLAUDE)


def test_codex_single_family_is_automatic_and_starts_at_the_version() -> None:
    assert codex.options(()) == st.Options("version", ("62", "61", "6"))
    assert codex.path_of("codex-gpt62sol-medium") == (("version", "62"), ("variant", "sol"), ("effort", "medium"))


def test_claude_never_shows_a_variant_level() -> None:
    assert claude.options(()) == st.Options("family", ("fable", "opus", "sonnet", "haiku"))
    assert claude.options((("family", "opus"),)) == st.Options("version", ("55", "5"))
    assert claude.path_of("claude-opus5-high") == (("family", "opus"), ("version", "5"), ("effort", "high"))
    assert claude.path_of("claude-fable5-low") == (("family", "fable"), ("effort", "low"))


def test_single_effort_model_completes_when_reached() -> None:
    path = (("family", "haiku"), ("version", "4"))
    assert claude.options(path) is None
    assert claude.complete(path) == "claude-haiku4-low"


def test_base_in_a_mixed_version() -> None:
    assert codex.options((("version", "6"),)) == st.Options("variant", (st.BASE, "sol"))
    assert codex.path_of("codex-gpt6-high") == (("version", "6"), ("variant", st.BASE), ("effort", "high"))
    assert codex.complete((("version", "6"), ("variant", st.BASE), ("effort", "low"))) == "codex-gpt6-low"


def test_options_keep_the_adapter_order() -> None:
    assert codex.options((("version", "62"),)) == st.Options("variant", ("astra", "sol", "terra", "luna"))
    assert codex.options((("version", "62"), ("variant", "sol"))) == st.Options("effort", EFFORTS)


@pytest.mark.parametrize("harness", ["claude", "codex"])
def test_path_of_every_shipped_type(harness: str) -> None:
    names = [t.name for t in offered_types(load_adapter(None, harness))]
    tree = st.Tree.of(names)
    for name in names:
        assert tree.complete(tree.path_of(name)) == name
        assert "-" not in "".join(item for _, item in tree.path_of(name))
    assert set(adapter_types(None)) >= {"claude", "codex"}


def test_read_complete_shows_only_the_path() -> None:  # F§8 test 1
    result = st.read(codex, items("62+", "sol+", "medium+"), "codex")
    assert result.kind == "complete" and result.type == "codex-gpt62sol-medium"
    assert result.layout == (("62", True), ("sol", True), ("medium", True))


def test_read_effort_ticked_with_siblings_still_there_is_complete() -> None:
    result = st.read(codex, items("62+", "terra+", "high+", "medium", "low"), "codex")
    assert result.kind == "complete" and result.type == "codex-gpt62terra-high"


def test_read_incomplete_and_empty() -> None:
    result = st.read(codex, items("62+", "astra", "sol", "terra", "luna"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"),)
    assert st.read(codex, items("62", "61", "6"), "codex").kind == "empty"
    assert st.read(codex, [], "codex").layout == (("62", False), ("61", False), ("6", False))


def test_untick_middle_item_orphans_the_levels_below() -> None:  # F§8 test 2
    result = st.read(codex, items("62+", "sol", "medium+"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"),)
    assert result.layout == (("62", True), ("astra", False), ("sol", False), ("terra", False), ("luna", False))


def test_untick_first_item_empties_the_path() -> None:  # F§8 tests 4, 5
    result = st.read(codex, items("62", "sol+", "medium+"), "codex")
    assert result.kind == "empty"
    assert result.layout == (("62", False), ("61", False), ("6", False))
    result = st.read(claude, items("opus", "55+", "high+"), "claude")
    assert [name for name, _ in result.layout] == ["fable", "opus", "sonnet", "haiku"]


def test_tick_of_the_open_level_after_unticked_siblings_extends_the_path() -> None:  # F§8 test 3
    result = st.read(codex, items("62+", "astra", "sol", "terra+", "luna"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"), ("variant", "terra"))
    assert result.layout == (("62", True), ("terra", True), ("high", False), ("medium", False), ("low", False))


def test_two_ticks_at_one_level_are_invalid() -> None:  # F§8 test 8
    result = st.read(codex, items("62+", "astra", "sol+", "terra+", "luna"), "codex")
    assert result.kind == "invalid"
    assert result.problem == messages.SETTINGS_TREE_TWO_TICKS.format(harness="codex", level="variant")
    assert result.layout == ()


def test_wrong_ticks_are_invalid() -> None:
    hand_made = st.read(codex, items("62+", "sol", "foo+"), "codex")
    assert hand_made.problem == messages.SETTINGS_NOT_OFFERED.format(harness="codex", item="foo")
    wrong_level = st.read(codex, items("medium+", "62", "61"), "codex")
    assert wrong_level.kind == "invalid"
    after_complete = st.read(codex, items("62+", "sol+", "medium+", "extra+"), "codex")
    assert after_complete.kind == "invalid"


def test_flat_items_are_recognized() -> None:
    assert st.read(codex, items("codex-gpt62sol-medium+", "62"), "codex").kind == "flat"


def test_names_are_normalized_and_sorted_by_position() -> None:
    result = st.read(codex, [("medium", True, 3.0), (" 6 2", True, 1.0), ("sol", True, 2.0)], "codex")
    assert result.type == "codex-gpt62sol-medium"


def test_edits_minimal_writes_without_ticks() -> None:
    current = checklist("62+", "sol", "medium+")
    layout = st.read(codex, items("62+", "sol", "medium+"), "codex").layout
    ops = st.edits(current, layout)
    assert all(op.kind != "tick" for op in ops)
    assert [op.name for op in ops if op.kind == "create"] == ["astra", "terra", "luna"]
    assert all(not op.ticked for op in ops if op.kind == "create")
    assert [op.item_id for op in ops if op.kind == "delete"] == ["i2"]
    kinds = [op.kind for op in ops]
    assert kinds == sorted(kinds, key=["create", "tick", "move", "delete"].index)


def test_edits_nothing_when_at_layout() -> None:
    assert st.edits(checklist("62+", "sol+", "medium+"), (("62", True), ("sol", True), ("medium", True))) == []


def test_edits_tick_path_writes_ticks_and_deletes_ticked_last() -> None:
    current = checklist("codex-gpt62sol-medium+", "codex-gpt62sol-low", "sol")
    ops = st.edits(current, (("62", True), ("sol", True), ("medium", True)), tick_path=True)
    creates = [op for op in ops if op.kind == "create"]
    assert [(op.name, op.ticked) for op in creates] == [("62", True), ("medium", True)]
    assert [op for op in ops if op.kind == "tick"] == [st.Op("tick", ticked=True, item_id="i2")]
    assert [op.item_id for op in ops if op.kind == "delete"] == ["i1", "i0"]
    lowest = 1024.0
    assert all(op.pos < lowest for op in ops if op.kind in ("create", "move"))


def test_edits_tick_path_unticks_for_an_empty_layout() -> None:
    ops = st.edits(checklist("62+", "sol+", "medium+"), codex.layout(()), tick_path=True)
    assert st.Op("tick", ticked=False, item_id="i0") in ops
    assert {op.item_id for op in ops if op.kind == "delete"} == {"i1", "i2"}


# ---------------------------------------------------------------------- evaluator (setting-tree T§3)

from datetime import datetime, timedelta, timezone  # noqa: E402

from kankan import boardconfig  # noqa: E402
from kankan.trello import Card, CheckItem, Checklist, SettingsRead  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
SEED = "codex-gpt62sol-medium"


def setting_card(key: str, *spec: str, age: float = 30.0, card_id: str = "c1") -> Card:
    stamp = (NOW - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
    entries = [CheckItem(f"{card_id}-{i}", s.rstrip("+"), "complete" if s.endswith("+") else "incomplete",
                         float((i + 1) * 1024)) for i, s in enumerate(spec)]
    return Card(card_id, "s", "b", boardconfig.TITLES[key], "", "", "l", 1.0, [], [], False, stamp,
                [Checklist("k1", card_id, "codex", 1.0, entries)])


def spec_of(key: str) -> boardconfig.CardSpec:
    optional = key in boardconfig.OPTIONAL_KEYS
    return boardconfig.CardSpec(key, {"codex": CODEX}, {"codex": None if optional else SEED}, optional=optional)


def evaluate(card: Card, state: boardconfig.SettingsState, key: str = "impl") -> boardconfig.Evaluation:
    return boardconfig.evaluate(SettingsRead([card], NOW, True), state, {key: spec_of(key)})


def in_force_state(key: str, value: object) -> boardconfig.SettingsState:
    return boardconfig.SettingsState(settings={key: {"value": {"codex": value}, "revision": 1}})


@pytest.mark.parametrize("spec", [("62+", "astra", "sol", "terra", "luna"), ("62", "61", "6")])
def test_choice_in_progress_keeps_the_value_in_force(spec: tuple[str, ...]) -> None:  # F§8 test 6
    result = evaluate(setting_card("impl", *spec), in_force_state("impl", "codex-gpt61sol-high"))
    assert result.values["impl"] == {"codex": "codex-gpt61sol-high"}
    assert result.actions == []
    record = result.state.settings["impl"]
    assert record["progress"] == ["codex"] and not record["invalid"]


def test_empty_optional_card_means_none_and_is_applied() -> None:  # F§8 test 7
    key = boardconfig.TEAMREVIEW
    result = evaluate(setting_card(key, "62", "61", "6"), in_force_state(key, SEED), key)
    assert result.values[key] == {"codex": None}
    assert [a.kind for a in result.actions] == ["comment"]
    assert "progress" not in result.state.settings[key]


def test_complete_path_applies_its_type() -> None:  # F§8 test 3
    result = evaluate(setting_card("impl", "62+", "terra+", "high+"), in_force_state("impl", SEED))
    assert result.values["impl"] == {"codex": "codex-gpt62terra-high"}
    assert result.actions[0].text == boardconfig.applied_text({"codex": SEED}, {"codex": "codex-gpt62terra-high"})


def test_two_ticks_give_error_and_keep_the_value() -> None:  # F§8 test 8
    result = evaluate(setting_card("impl", "62+", "astra", "sol+", "terra+"), in_force_state("impl", SEED))
    assert result.values["impl"] == {"codex": SEED}
    assert {a.kind for a in result.actions} == {"add_error", "comment"}
    assert "progress" not in result.state.settings["impl"]


def test_flat_checklist_keeps_the_one_tick_rules() -> None:
    result = evaluate(setting_card("impl", "codex-gpt62sol-medium", "codex-gpt62terra-high+", "62+"),
                      in_force_state("impl", SEED))
    assert result.values["impl"] == {"codex": "codex-gpt62terra-high"}


def test_own_rewrite_is_judged_by_the_user_activity() -> None:
    card = setting_card("impl", "62+", "terra+", "high+", age=2)  # kankan's rewrite 2 s ago
    state = in_force_state("impl", SEED)
    own = card.last_activity
    state.trees["c1"] = {"user_activity": (NOW - timedelta(seconds=20)).isoformat(), "own_activity": own,
                         "own_fp": boardconfig.inputs_fingerprint(card)}
    assert evaluate(card, state).values["impl"] == {"codex": "codex-gpt62terra-high"}
    changed = setting_card("impl", "62+", "terra+", "high+", "x", age=2)  # a user change after the rewrite
    assert evaluate(changed, state).values["impl"] == {"codex": SEED}


def test_malformed_tree_records_are_dropped_and_left_cards_forgotten() -> None:
    state = boardconfig.SettingsState.from_dict({"trees": {"a": {"user_activity": 1}, "b": {
        "user_activity": NOW.isoformat(), "own_activity": NOW.isoformat(), "own_fp": "x"}}})
    assert list(state.trees) == ["b"]
    assert evaluate(setting_card("impl", "62+", "sol+", "medium+"), state).state.trees == {}
