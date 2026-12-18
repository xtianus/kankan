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


# ---------------------------------------------------------------------- Devin trees (devin-harness T§6, F§8)

@pytest.fixture
def devin(agent_path, git_repo):
    """The Devin tree of the full catalog (tests/fixtures/models/devin-models-full.json) and its offered type names."""
    from tests.helpers import DEVIN_FULL_FIXTURE, enable_devin
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    adapter = load_adapter(git_repo, "devin")
    types = offered_types(adapter)
    parts = {t.name: tuple(adapter.models[t.model]["levels"]) for t in types}
    return st.Tree.of([t.name for t in types], parts, st.DEVIN_LEVELS)


def devin_path(tree, *shown):
    """The complete type of a path given as shown item names, each at the level the tree offers next."""
    path: st.Path = ()
    for name in shown:
        options = tree.options(path)
        assert options is not None and name in options.values, (path, name, options)
        path += ((options.level, name),)
    return path


def test_devin_levels_come_from_the_catalog_and_first_levels_split_by_cost_and_kind(devin):
    assert devin.levels == st.DEVIN_LEVELS == ("cost", "kind", "family", "version", "variant", "speed", "effort",
                                                "sidekick")
    assert devin.options(()) == st.Options("cost", ("free", "paid"))
    assert devin.options(devin_path(devin, "paid")) == st.Options("kind", ("single", "fusion"))


def test_under_free_the_kind_and_family_are_chosen_automatically(devin):
    """The 12 free models are single SWE ones (F§8): free leads straight to the SWE versions."""
    assert devin.path_of("devin-swe21-medium") == (("cost", "free"), ("version", "21"), ("effort", "medium"))
    options = devin.options(devin_path(devin, "free"))
    assert options is not None and (options.level, options.values[:2]) == ("version", ("21", "2"))
    path = devin_path(devin, "free", "21", "medium")
    assert devin.complete(path) == "devin-swe21-medium"
    assert devin.complete(devin_path(devin, "free", "21", "default")) == "devin-swe21-default"


def test_a_fusion_path_ends_with_its_sidekick_and_a_single_path_never_has_one(devin):
    fusion = devin.path_of("devin-fopus55swe21medium-medium")
    assert [name for _, name in fusion] == ["paid", "fusion", "opus", "55", "standard", "medium", "+swe21medium"]
    assert devin.complete(fusion) == "devin-fopus55swe21medium-medium"
    single = devin.path_of("devin-opus55-medium")
    assert single[:3] == (("cost", "paid"), ("kind", "single"), ("family", "opus"))
    assert ("speed", "standard") in single and single[-1] == ("effort", "medium")
    assert all(level != "sidekick" for level, _ in single)
    assert devin.complete(single) == "devin-opus55-medium"
    for name in devin.offered:
        assert devin.complete(devin.path_of(name)) == name


def test_the_open_levels_show_the_word_for_an_empty_value_and_the_per_level_order(devin):
    opus = devin_path(devin, "paid", "single", "opus")
    versions = devin.options(opus)
    assert versions is not None and versions.level == "version"
    assert versions.values[:5] == ("55", "5", "48", "47", "46")  # newest first, whatever the catalog's order
    speeds = devin.options(devin_path(devin, "paid", "single", "opus", "55"))
    assert speeds is not None and speeds.level == "speed" and speeds.values[0] == "standard"
    efforts = devin.options(devin_path(devin, "paid", "single", "opus", "55", "standard"))
    assert efforts is not None and efforts.level == "effort"
    assert efforts.values.index("max") < efforts.values.index("high") < efforts.values.index("medium") \
        < efforts.values.index("low")
    assert (st.Tree._shown("version", ""), st.Tree._shown("speed", ""), st.Tree._shown("variant", "")) == (
        st.NOVERSION, st.STANDARD, st.BASE)
    assert st.Tree._shown("effort", "") == "" and st.Tree._shown("family", "opus") == "opus"


def test_paid_swe_21_shows_lightning_and_priority_never_standard(devin):
    """Standard SWE-2.1 models are free, so under paid, single, swe, 21 the speed level has no standard item (F§12 6)."""
    speeds = devin.options(devin_path(devin, "paid", "single", "swe", "21"))
    assert speeds is not None and speeds.level == "speed"
    assert "standard" not in speeds.values and {"lightning", "priority"} <= set(speeds.values)


def test_a_devin_checklist_is_read_and_edited_like_any_other(devin):
    path = devin_path(devin, "paid", "fusion", "opus")
    read = st.read(devin, items("paid+", "single", "fusion+", "opus+"), "devin")
    assert read.kind == "incomplete" and read.path == path
    assert [name for name, _ in devin.layout(read.path)] == ["paid", "fusion", "opus", "55", "5"]
    done = st.read(devin, items("paid+", "fusion+", "opus+", "55+", "standard+", "medium+", "+swe21medium+"), "devin")
    assert (done.kind, done.type) == ("complete", "devin-fopus55swe21medium-medium")
    # unticking an item shows the alternatives again: the path stops there
    again = st.read(devin, items("paid+", "single", "fusion"), "devin")
    assert again.kind == "incomplete" and again.path == (("cost", "paid"),)
    # a layout is written like any other: the missing items are created, the stale ones deleted
    ops = st.edits(checklist("free", "paid+"), [("paid", True), ("single", False), ("fusion", False)])
    assert sorted(op.kind for op in ops) == ["create", "create", "delete", "move"]


def test_names_path_with_parts_recognizes_a_path_of_a_type_no_longer_offered(devin):
    parts = ("paid", "fusion", "opus", "55", "", "", "medium", "+swe21medium")
    shown = ["paid", "fusion", "opus", "55", st.BASE, st.STANDARD, "medium", "+swe21medium"]
    assert st.names_path("devin-fopus55swe21medium-medium", ["paid", "fusion", "opus", "+swe21medium"], parts,
                         st.DEVIN_LEVELS)
    assert not st.names_path("devin-fopus55swe21medium-medium", ["paid", "single", "opus"], parts, st.DEVIN_LEVELS)
    assert not st.names_path("devin-fopus55swe21medium-medium", shown[:3], parts, st.DEVIN_LEVELS)  # not ended by its tail
    assert not st.names_path("devin-fopus55swe21medium-medium", ["paid"])  # no parts: a Devin name has no such split


def test_a_card_spec_builds_the_tree_of_each_harness_from_its_levels(devin, git_repo):
    """``CardSpec.tree`` uses ``parts`` and ``levels`` for a named catalog's harness only (devin-harness T§6)."""
    from kankan.boardconfig import CardSpec, TEAMREVIEW
    adapters = {harness: load_adapter(git_repo, harness) for harness in ("claude", "devin")}
    offered = {harness: tuple(t.name for t in offered_types(adapter)) for harness, adapter in adapters.items()}
    parts = {t.name: tuple(adapters["devin"].models[t.model]["levels"]) for t in offered_types(adapters["devin"])}
    spec = CardSpec(TEAMREVIEW, offered, {}, optional=True, parts={"devin": parts}, levels={"devin": st.DEVIN_LEVELS})
    assert spec.tree("claude").levels == st.LEVELS and spec.tree("devin").levels == st.DEVIN_LEVELS
    assert spec.tree("devin").options(()) == st.Options("cost", ("free", "paid"))
    claude_options = spec.tree("claude").options(())
    assert claude_options is not None and claude_options.level == "family"
