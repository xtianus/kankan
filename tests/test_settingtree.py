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


def read_enabled(tree: st.Tree, entries: list[tuple[str, bool, float]], harness: str,
                 in_use: bool = True) -> st.TreeRead:
    """Read a checklist of the new layout: its ticked switch first, then ``entries`` (harness-enable T§2)."""
    switch = (st.switch(harness), True, -1.0)
    return st.read(tree, [switch, *entries], harness, in_use)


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
    result = read_enabled(codex, items("62+", "sol+", "medium+"), "codex")
    assert result.kind == "complete" and result.type == "codex-gpt62sol-medium"
    assert result.layout == (("codex enabled", True), ("62", True), ("sol", True), ("medium", True))


def test_read_effort_ticked_with_siblings_still_there_is_complete() -> None:
    result = read_enabled(codex, items("62+", "terra+", "high+", "medium", "low"), "codex")
    assert result.kind == "complete" and result.type == "codex-gpt62terra-high"


def test_read_incomplete_and_empty() -> None:
    result = read_enabled(codex, items("62+", "astra", "sol", "terra", "luna"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"),)
    assert read_enabled(codex, items("62", "61", "6"), "codex").kind == "empty"
    assert read_enabled(codex, [], "codex").layout == (
        ("codex enabled", True), ("62", False), ("61", False), ("6", False))


def test_untick_middle_item_orphans_the_levels_below() -> None:  # F§8 test 2
    result = read_enabled(codex, items("62+", "sol", "medium+"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"),)
    assert result.layout == (
        ("codex enabled", True), ("62", True), ("astra", False), ("sol", False), ("terra", False), ("luna", False))


def test_untick_first_item_empties_the_path() -> None:  # F§8 tests 4, 5
    result = read_enabled(codex, items("62", "sol+", "medium+"), "codex")
    assert result.kind == "empty"
    assert result.layout == (("codex enabled", True), ("62", False), ("61", False), ("6", False))
    result = read_enabled(claude, items("opus", "55+", "high+"), "claude")
    assert [name for name, _ in result.layout] == ["claude enabled", "fable", "opus", "sonnet", "haiku"]


def test_tick_of_the_open_level_after_unticked_siblings_extends_the_path() -> None:  # F§8 test 3
    result = read_enabled(codex, items("62+", "astra", "sol", "terra+", "luna"), "codex")
    assert result.kind == "incomplete" and result.path == (("version", "62"), ("variant", "terra"))
    assert result.layout == (
        ("codex enabled", True), ("62", True), ("terra", True), ("high", False), ("medium", False), ("low", False))


def test_two_ticks_at_one_level_are_invalid() -> None:  # F§8 test 8
    result = read_enabled(codex, items("62+", "astra", "sol+", "terra+", "luna"), "codex")
    assert result.kind == "invalid"
    assert result.problem == messages.SETTINGS_TREE_TWO_TICKS.format(harness="codex", level="variant")
    assert result.layout == ()


def test_wrong_ticks_are_invalid() -> None:
    hand_made = read_enabled(codex, items("62+", "sol", "foo+"), "codex")
    assert hand_made.problem == messages.SETTINGS_NOT_OFFERED.format(harness="codex", item="foo")
    wrong_level = read_enabled(codex, items("medium+", "62", "61"), "codex")
    assert wrong_level.kind == "invalid"
    after_complete = read_enabled(codex, items("62+", "sol+", "medium+", "extra+"), "codex")
    assert after_complete.kind == "invalid"


def test_flat_items_are_recognized() -> None:
    assert read_enabled(codex, items("codex-gpt62sol-medium+", "62"), "codex").kind == "flat"


def test_names_are_normalized_and_sorted_by_position() -> None:
    result = read_enabled(codex, [("medium", True, 3.0), (" 6 2", True, 1.0), ("sol", True, 2.0)], "codex")
    assert result.type == "codex-gpt62sol-medium"


def test_switch_states_missing_duplicates_and_position() -> None:
    """harness-enable T§2, T§12 "Pure": the first switch decides; a missing one is read from the ticks and use."""
    path = items("62+", "sol+", "medium+")
    ticked = st.read(codex, [(st.switch("codex"), True, -1.0), *path], "codex", False)
    assert ticked.kind == "complete" and ticked.layout[0] == ("codex enabled", True)
    unticked = st.read(codex, [(st.switch("codex"), False, -1.0), *path], "codex", True)
    assert unticked.kind == "disabled" and unticked.layout == (("codex enabled", False),)

    assert st.read(codex, [], "codex", True).kind == "empty"  # missing, but the harness is in use
    assert st.read(codex, [], "codex", False).kind == "disabled"  # missing, nothing ticked, not in use
    assert st.read(codex, items("62+"), "codex", False).kind == "incomplete"  # another tick reads as enabled
    assert st.read(codex, items("62+"), "codex", True).kind == "incomplete"

    first_unticked = [("codex enabled", False, 1.0), ("codex enabled", True, 2.0), *path]
    assert st.read(codex, first_unticked, "codex", True).kind == "disabled"
    first_ticked = [("62", True, 1.0), ("codex enabled", True, 2.0), ("codex enabled", False, 3.0),
                    ("sol", True, 4.0), ("medium", True, 5.0)]
    out_of_place = st.read(codex, first_ticked, "codex", False)
    assert out_of_place.kind == "complete" and out_of_place.layout[0] == ("codex enabled", True)


def test_unticked_switch_wins_over_flat_and_orphan_items_and_an_empty_tree_has_no_options() -> None:
    """harness-enable T§2, T§12 "Pure": disabled is decided before the earlier layout; a tree without types is bare."""
    entries = items("codex enabled", "codex-gpt62sol-medium+", "62", "sol", "medium+")
    disabled = st.read(codex, entries, "codex", True)
    assert disabled.kind == "disabled" and disabled.layout == (("codex enabled", False),)
    empty = st.Tree.of(())
    ticked = st.read(empty, items("codex enabled+"), "codex", False)
    assert ticked.kind == "empty" and ticked.layout == (("codex enabled", True),)
    assert st.read(empty, items("codex enabled"), "codex", True).layout == (("codex enabled", False),)


def test_flat_checklist_without_a_tick_depends_on_use() -> None:
    """harness-enable T§2, T§12 "Pure": full-type items without a tick are flat only while the harness is in use."""
    entries = items("codex-gpt62sol-medium", "codex-gpt62terra-high")
    assert st.read(codex, entries, "codex", True).kind == "flat"
    disabled = st.read(codex, entries, "codex", False)
    assert disabled.kind == "disabled" and disabled.layout == (("codex enabled", False),)


def test_edits_create_a_missing_switch_with_its_state_without_ticking_existing_items() -> None:
    """harness-enable T§2, T§12 "Pure": creation carries the switch's tick; user ticks are never rewritten here."""
    enabled = st.edits(checklist("62+"), st.layout_of("codex", codex, ()))
    created = [op for op in enabled if op.kind == "create" and op.name == "codex enabled"]
    assert len(created) == 1 and created[0].ticked is True
    disabled = st.edits(checklist("62+"), st.layout_of("codex", codex, None))
    created = [op for op in disabled if op.kind == "create" and op.name == "codex enabled"]
    assert len(created) == 1 and created[0].ticked is False

    wrong_state = st.edits(checklist("codex enabled", "62+"), st.layout_of("codex", codex, ()))
    assert not [op for op in wrong_state if op.kind == "tick"]
    wrong_state = st.edits(checklist("codex enabled+", "62+"), st.layout_of("codex", codex, None))
    assert not [op for op in wrong_state if op.kind == "tick"]


def test_edits_minimal_writes_without_ticks() -> None:
    current = checklist("codex enabled+", "62+", "sol", "medium+")
    layout = read_enabled(codex, items("62+", "sol", "medium+"), "codex").layout
    ops = st.edits(current, layout)
    assert all(op.kind != "tick" for op in ops)
    assert [op.name for op in ops if op.kind == "create"] == ["astra", "terra", "luna"]
    assert all(not op.ticked for op in ops if op.kind == "create")
    assert [op.item_id for op in ops if op.kind == "delete"] == ["i3"]
    kinds = [op.kind for op in ops]
    assert kinds == sorted(kinds, key=["create", "tick", "move", "delete"].index)


def test_edits_nothing_when_at_layout() -> None:
    assert st.edits(checklist("codex enabled+", "62+", "sol+", "medium+"),
                      (("codex enabled", True), ("62", True), ("sol", True), ("medium", True))) == []


def test_edits_tick_path_writes_ticks_and_deletes_ticked_last() -> None:
    current = checklist("codex enabled+", "codex-gpt62sol-medium+", "codex-gpt62sol-low", "sol")
    ops = st.edits(current, (("codex enabled", True), ("62", True), ("sol", True), ("medium", True)), tick_path=True)
    creates = [op for op in ops if op.kind == "create"]
    assert [(op.name, op.ticked) for op in creates] == [("62", True), ("medium", True)]
    assert [op for op in ops if op.kind == "tick"] == [st.Op("tick", ticked=True, item_id="i3")]
    assert [op.item_id for op in ops if op.kind == "delete"] == ["i2", "i1"]
    lowest = 2048.0  # the first item left out of the layout: every layout position comes before it
    assert all(op.pos < lowest for op in ops if op.kind in ("create", "move"))


def test_edits_tick_path_unticks_for_an_empty_layout() -> None:
    ops = st.edits(checklist("codex enabled+", "62+", "sol+", "medium+"),
                   st.layout_of("codex", codex, ()), tick_path=True)
    assert st.Op("tick", ticked=False, item_id="i1") in ops
    assert {op.item_id for op in ops if op.kind == "delete"} == {"i2", "i3"}


# ---------------------------------------------------------------------- evaluator (setting-tree T§3)

from datetime import datetime, timedelta, timezone  # noqa: E402

from kankan import boardconfig  # noqa: E402
from kankan.trello import Card, CheckItem, Checklist, SettingsRead  # noqa: E402

NOW = datetime(2026, 12, 17, 12, 0, 0, tzinfo=timezone.utc)
SEED = "codex-gpt62sol-medium"


def setting_card(key: str, *spec: str, age: float = 30.0, card_id: str = "c1", harness: str = "codex",
                 switched: bool = True) -> Card:
    stamp = (NOW - timedelta(seconds=age)).isoformat().replace("+00:00", "Z")
    names = [f"{harness} enabled+", *spec] if switched else list(spec)
    entries = [CheckItem(f"{card_id}-{harness}-{i}", s.rstrip("+"), "complete" if s.endswith("+") else "incomplete",
                         float((i + 1) * 1024)) for i, s in enumerate(names)]
    return Card(card_id, "s", "b", boardconfig.TITLES[key], "", "", "l", 1.0, [], [], False, stamp,
                [Checklist("k1", card_id, harness, 1.0, entries)])


def spec_of(key: str) -> boardconfig.CardSpec:
    optional = key in boardconfig.OPTIONAL_KEYS
    return boardconfig.CardSpec(key, {"codex": CODEX}, {"codex": None if optional else SEED}, optional=optional)


def evaluate(card: Card, state: boardconfig.SettingsState, key: str = "impl",
             evidence: boardconfig.Evidence | None = None) -> boardconfig.Evaluation:
    return boardconfig.evaluate(SettingsRead([card], NOW, True), state, {key: spec_of(key)}, evidence=evidence)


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
    assert result.actions[0].text == boardconfig.applied_text({"codex": SEED}, {"codex": "codex-gpt62terra-high"}, "impl")


def test_two_ticks_give_error_and_keep_the_value() -> None:  # F§8 test 8
    result = evaluate(setting_card("impl", "62+", "astra", "sol+", "terra+"), in_force_state("impl", SEED))
    assert result.values["impl"] == {"codex": SEED}
    assert {a.kind for a in result.actions} == {"add_error", "comment"}
    assert "progress" not in result.state.settings["impl"]


def test_flat_checklist_keeps_the_one_tick_rules() -> None:
    result = evaluate(setting_card("impl", "codex-gpt62sol-medium", "codex-gpt62terra-high+", "62+",
                                   switched=False), in_force_state("impl", SEED))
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
    read = read_enabled(devin, items("paid+", "single", "fusion+", "opus+"), "devin")
    assert read.kind == "incomplete" and read.path == path
    assert [name for name, _ in devin.layout(read.path)] == ["paid", "fusion", "opus", "55", "5"]
    done = read_enabled(devin, items("paid+", "fusion+", "opus+", "55+", "standard+", "medium+", "+swe21medium+"), "devin")
    assert (done.kind, done.type) == ("complete", "devin-fopus55swe21medium-medium")
    # unticking an item shows the alternatives again: the path stops there
    again = read_enabled(devin, items("paid+", "single", "fusion"), "devin")
    assert again.kind == "incomplete" and again.path == (("cost", "paid"),)
    # a layout is written like any other: the missing items are created, the stale ones deleted
    ops = st.edits(checklist("devin enabled+", "free", "paid+"),
                   [("devin enabled", True), ("paid", True), ("single", False), ("fusion", False)])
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


def evidence_tick(ident: str, seconds: float = 20, checklist_id: str = "k1") -> boardconfig.UserTick:
    return boardconfig.UserTick(ident, (NOW - timedelta(seconds=seconds)).isoformat(), checklist_id)


def confirmation_state(card: Card) -> boardconfig.SettingsState:
    state = evaluate(card, in_force_state("impl", SEED)).state
    state.cards[card.id]["confirm"] = boardconfig.new_confirm("impl", (NOW - timedelta(minutes=2)).isoformat())
    return state


def test_confirmation_round_trips_and_replay() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    first = evaluate(card, confirmation_state(card), evidence={"c1": [evidence_tick("a")]})
    assert len(first.actions) == 1 and "unchanged" in first.actions[0].text
    assert first.actions[0].mention is False
    ticks = [evidence_tick("a"), evidence_tick("b", 19)]
    second = evaluate(card, first.state, evidence={"c1": ticks})
    assert len(second.actions) == 1 and second.actions[0].id != first.actions[0].id
    assert evaluate(card, second.state, evidence={"c1": ticks}).actions == []


def test_equal_dates_and_replacement_scope() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    state = confirmation_state(card)
    entry = state.cards["c1"]["confirm"]
    entry.update(since=evidence_tick("a").date, seen=["a"], replaced={"k1": evidence_tick("a").date})
    ticks = [evidence_tick("a"), evidence_tick("b"), evidence_tick("c", 19), evidence_tick("d", 20, "other")]
    assert [t.id for t in boardconfig.outstanding(entry, ticks)] == ["c", "d"]
    assert len(evaluate(card, state, evidence={"c1": ticks}).actions) == 1


def test_confirmation_waits_for_choice_completion() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    progress = setting_card("impl", "62+", "sol", "terra")
    ticks = {"c1": [evidence_tick("a")]}
    pending = evaluate(progress, confirmation_state(card), evidence=ticks)
    assert pending.actions == []
    done = evaluate(card, pending.state, evidence=ticks)
    assert len(done.actions) == 1 and "unchanged" in done.actions[0].text
    assert evaluate(card, done.state, evidence=ticks).actions == []


@pytest.mark.parametrize("seconds", [9.999, -1])
def test_recent_history_defers_whole_judgement(seconds: float) -> None:
    old = setting_card("impl", "62+", "sol+", "medium+")
    changed = setting_card("impl", "62+", "terra+", "high+")
    result = evaluate(changed, confirmation_state(old), evidence={"c1": [evidence_tick("a", seconds)]})
    assert result.actions == [] and result.values["impl"] == {"codex": SEED}


def test_tick_after_card_activity_can_confirm() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    result = evaluate(card, confirmation_state(card), evidence={"c1": [evidence_tick("a", 29.999)]})
    assert len(result.actions) == 1 and "unchanged" in result.actions[0].text


def test_unknown_history_retries_and_applied_answers_it() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    state = confirmation_state(card)
    state.cards["c1"]["confirm"]["covered"] = "old"
    unknown = evaluate(card, state, evidence={"c1": None})
    assert unknown.state.cards["c1"]["confirm"]["covered"] == "old"
    assert len(evaluate(card, unknown.state, evidence={"c1": [evidence_tick("a")]}).actions) == 1
    changed = setting_card("impl", "62+", "terra+", "high+")
    applied = evaluate(changed, unknown.state, evidence={"c1": None})
    assert len(applied.actions) == 1 and "applied" in applied.actions[0].text
    assert evaluate(changed, applied.state, evidence={"c1": [evidence_tick("a")]}).actions == []


@pytest.mark.parametrize("key", [None, "other"])
def test_confirmation_baseline_and_removed_card(key: str | None) -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    state = in_force_state("impl", SEED)
    if key is not None:
        state.cards["c1"] = {"confirm": boardconfig.new_confirm(key, evidence_tick("old", 60).date)}
    result = evaluate(card, state, evidence={"c1": [evidence_tick("a")]})
    assert not result.actions
    assert result.state.cards["c1"]["confirm"]["since"] == NOW.isoformat()
    removed = boardconfig.evaluate(SettingsRead([], NOW, True), result.state, {"impl": spec_of("impl")})
    assert "confirm" not in removed.state.cards.get("c1", {})


@pytest.mark.parametrize("damage", [{"since": 12}, {"replaced": {"k1": "never"}}, {"seen": None}, {"covered": 1}, None])
def test_malformed_confirmation_is_dropped(damage: dict[str, object] | None) -> None:
    entry = boardconfig.new_confirm("impl", NOW.isoformat())
    if damage is None:
        del entry["covered"]
    else:
        entry.update(damage)
    state = boardconfig.SettingsState.from_dict({"cards": {"c1": {"confirm": entry}}})
    assert "confirm" not in state.cards["c1"]


def two_harness_card(key: str = "impl", optional: bool = False) -> tuple[Card, boardconfig.CardSpec]:
    card = setting_card(key, "62+", "sol+", "medium+")
    other = setting_card(key, "opus+", "55+", "high+", harness="claude").checklists[0]
    other.id, other.name, other.pos = "k2", "claude", 0.0
    card.checklists.append(other)
    spec = boardconfig.CardSpec(key, {"codex": CODEX, "claude": CLAUDE},
                                {"codex": None if optional else SEED,
                                 "claude": None if optional else "claude-opus55-high"}, optional=optional)
    return card, spec


def test_other_checklist_progress_delays_all_ticks() -> None:
    card, spec = two_harness_card()
    state = boardconfig.evaluate(SettingsRead([card], NOW, True), boardconfig.SettingsState(), {"impl": spec}).state
    state.cards["c1"]["confirm"] = boardconfig.new_confirm("impl", evidence_tick("old", 60).date)
    progress, _ = two_harness_card()
    progress.checklists[1].items = setting_card("impl", "opus+", "55", "5", harness="claude").checklists[0].items
    ticks = {"c1": [evidence_tick("a"), evidence_tick("b", 19, "k2")]}
    pending = boardconfig.evaluate(SettingsRead([progress], NOW, True), state, {"impl": spec}, evidence=ticks)
    assert pending.actions == []
    done = boardconfig.evaluate(SettingsRead([card], NOW, True), pending.state, {"impl": spec}, evidence=ticks)
    assert len(done.actions) == 1 and "unchanged" in done.actions[0].text
    assert boardconfig.evaluate(SettingsRead([card], NOW, True), done.state, {"impl": spec}, evidence=ticks).actions == []


@pytest.mark.parametrize("case", ["applied", "fixed", "invalid"])
def test_other_judgement_answers_evidence(case: str) -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    state = confirmation_state(card)
    if case == "applied":
        card = setting_card("impl", "62+", "terra+", "high+")
    elif case == "fixed":
        broken = setting_card("impl", "62+", "sol+", "terra+")
        state = evaluate(broken, state).state
    else:
        card = setting_card("impl", "62+", "sol+", "terra+")
    ticks = {"c1": [evidence_tick("a")]}
    result = evaluate(card, state, evidence=ticks)
    comments = [a for a in result.actions if a.kind == "comment"]
    assert len(comments) == 1
    expected = "two items ticked" if case == "invalid" else case
    assert expected in comments[0].text
    assert "unchanged" not in comments[0].text
    assert not [a for a in evaluate(card, result.state, evidence=ticks).actions if a.kind == "comment"]


def test_duplicate_cards_answer_ticks_with_duplicate_comments() -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    duplicate = setting_card("impl", "62+", "sol+", "medium+", card_id="c2")
    state = confirmation_state(card)
    state.cards["c2"] = {"confirm": boardconfig.new_confirm("impl", evidence_tick("old", 60).date)}
    ticks = {"c1": [evidence_tick("a")], "c2": [evidence_tick("b")]}
    result = boardconfig.evaluate(SettingsRead([card, duplicate], NOW, True), state, {"impl": spec_of("impl")}, evidence=ticks)
    comments = [a for a in result.actions if a.kind == "comment"]
    assert len(comments) == 2 and all("duplicate" in a.text for a in comments)
    again = boardconfig.evaluate(SettingsRead([card, duplicate], NOW, True), result.state, {"impl": spec_of("impl")}, evidence=ticks)
    assert not [a for a in again.actions if a.kind == "comment"]


@pytest.mark.parametrize("empty", ["none", "codex", "both"])
def test_confirmation_text_order_and_optional_values(empty: str) -> None:
    key = boardconfig.TEAMREVIEW
    card, spec = two_harness_card(key, optional=True)
    if empty in ("codex", "both"):
        card.checklists[0].items = []
    if empty == "both":
        card.checklists[1].items = []
    state = boardconfig.evaluate(SettingsRead([card], NOW, True), boardconfig.SettingsState(), {key: spec}).state
    state.cards["c1"]["confirm"] = boardconfig.new_confirm(key, evidence_tick("old", 60).date)
    result = boardconfig.evaluate(SettingsRead([card], NOW, True), state, {key: spec}, evidence={"c1": [evidence_tick("a")]})
    assert len(result.actions) == 1
    text = result.actions[0].text
    if empty == "both":
        assert "no teammate" in text
    elif empty == "codex":
        assert "claude-opus55-high" in text and "codex" not in text
    else:
        assert text.index("claude-opus55-high") < text.index(SEED)


@pytest.mark.parametrize("refusal", ["probes", "costs"])
def test_refusal_stays_during_progress_and_retick(refusal: str) -> None:
    card = setting_card("impl", "62+", "sol+", "medium+")
    state = confirmation_state(card)
    state.cards["c1"].update({refusal: {"codex": {"type": SEED}}, "invalid": True, "owned_error": True})
    progress = setting_card("impl", "62+", "sol", "terra")
    ticks = {"c1": [evidence_tick("a")]}
    pending = evaluate(progress, state, evidence=ticks)
    assert pending.state.cards["c1"][refusal]
    assert not [a for a in pending.actions if a.kind == "remove_error"]
    done = evaluate(card, pending.state, evidence=ticks)
    assert done.state.cards["c1"][refusal]
    assert not [a for a in done.actions if a.kind == "remove_error"]
    comments = [a for a in done.actions if a.kind == "comment"]
    assert len(comments) == 1 and "unchanged" in comments[0].text and comments[0].mention is False
    if refusal == "probes":
        changed = setting_card("impl", "62+", "terra+", "high+")
        assert not evaluate(changed, done.state).state.cards["c1"]["probes"]


def test_agy_tree_version_and_effort_order():
    from kankan import agy_catalog
    from kankan.adapters import catalog_levels
    from kankan.model_catalog import offered_types

    adapter = load_adapter(None, "agy")
    adapter.models, _, _, _ = agy_catalog.parse_all(
        "gemini-helium-low\tHelium low\n"
        "gemini-4-hydrogen-low\tHydrogen low\n"
        "gemini-4-hydrogen-xhigh\tHydrogen xhigh\n"
        "gemini-4-hydrogen-medium\tHydrogen medium\n"
    )
    offered = offered_types(adapter)
    parts = {item.name: adapter.models[item.model]["levels"] for item in offered}
    tree = st.Tree.of([item.name for item in offered], parts, catalog_levels(adapter))
    assert tree.options(()) == st.Options("version", ("4", "noversion"))
    assert tree.options((("version", "4"),)) == st.Options("effort", ("xhigh", "medium", "low"))
    name = "agy-gemini4hydrogen-medium"
    assert tree.complete(tree.path_of(name)) == name
