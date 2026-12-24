"""Choice trees on the board (setting-tree T§4, T§6, T§10 "Integration"): the tree step after a user's tick or untick,
the flat conversion of an existing board, the construction lock, a racing user tick, the fast pace and the judgement
of a card with the fast-poll indicator (fast-poll-indicator F§3 check 6)."""

import dataclasses
import json
import threading
import types

import pytest

from kankan import boardconfig, boardsettings, fastpoll, fastpoll_titles, messages, prefix, settings_setup, settingtree, teamreview
from kankan.boardreader import LIVE
from kankan.config import save_config
from tests.helpers import bind_project, dispatcher_actor, enable_devin
from tests.test_fastpoll import renames, title_of
from tests.test_phase_settings import (AGENTS, IMPL, TEAM, card, choose, override_models, tree_read, checklists, effective_name,
                                       has_error, judge, kankan_comments, switch, tree_of, up)

ANALYSIS = "Analysis Agents"
WINDOW = 30
FAST = 3


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, fast_poll_seconds=FAST, fast_window_seconds=WINDOW)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


def step(project):
    """One tree step on a live read of the `kankan` list, as ``poll`` runs it."""
    boardsettings.tree_step(project, project.board.settings_cards(boardsettings.kankan_list(project), LIVE))


def raw(fake, card_id, harness):
    """Every item of the checklist, the switch included."""
    [checklist] = checklists(fake, card_id, harness)
    return [(i["name"], i["state"] == "complete") for i in sorted(checklist["checkItems"], key=lambda i: i["pos"])]


def shown(fake, card_id, harness):
    """The options under the switch, which must be there, ticked and first (harness-enable F§2)."""
    first, *rest = raw(fake, card_id, harness)
    assert first == (f"{harness} enabled", True)
    return rest


def user_tick(fake, card_id, harness, name, on=True):
    [checklist] = checklists(fake, card_id, harness)
    [item] = [i for i in checklist["checkItems"] if i["name"] == name]
    fake.user_tick_check_item(card_id, item["id"], on)


def started(project, fake):
    """`kankan up` judged: Implementation Agents holds `61` `sol` `high` for codex."""
    up(project)
    judge(project, fake)
    impl = card(project, fake, IMPL)["id"]
    assert shown(fake, impl, "codex") == [("61", True), ("sol", True), ("high", True)]
    return impl


def variants_of_61(project):
    return [name for name in tree_of("codex").options((("version", "61"),)).values]


def remove_item(fake, card_id, harness, name):
    """Remove one item of the fake checklist, as a user deleting it on Trello leaves it."""
    [checklist] = checklists(fake, card_id, harness)
    checklist["checkItems"] = [i for i in checklist["checkItems"] if i["name"] != name]


# ---------------------------------------------------------------------- the harness switch (harness-enable F§2–F§6)

def test_switch_untick_disables_and_retick_restarts_the_choice(project, fake_trello):
    """harness-enable F§3, F§4 and F§11 tests 2, 4: disabled applies, re-enabling opens the first level."""
    impl = started(project, fake_trello)
    switch(fake_trello, impl, "codex", False)
    step(project)
    assert raw(fake_trello, impl, "codex") == [("codex enabled", False)]
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["impl"]["value"]["codex"] is None
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → disabled, from the next task")

    switch(fake_trello, impl, "codex", True)
    step(project)
    assert shown(fake_trello, impl, "codex") == [(v, False) for v in tree_of("codex").options(()).values]
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["impl"]["value"]["codex"] is None
    assert len(kankan_comments(fake_trello, impl, "applied:")) == 1
    choose(fake_trello, impl, "codex", "codex-gpt61terra-medium")
    step(project)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61terra-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied: disabled → `codex-gpt61terra-medium`, from the next task")


def test_undo_untick_before_the_tree_step_leaves_the_path_untouched(project, fake_trello):
    """harness-enable F§4 and F§11 test 6: an untick undone before kankan reads it changes nothing."""
    impl = started(project, fake_trello)
    before = raw(fake_trello, impl, "codex")
    switch(fake_trello, impl, "codex", False)
    switch(fake_trello, impl, "codex", True)
    judge(project, fake_trello)
    assert raw(fake_trello, impl, "codex") == before
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert kankan_comments(fake_trello, impl, "unchanged; still using")
    assert not kankan_comments(fake_trello, impl, "applied:")


def test_undo_untick_after_the_items_are_deleted_restarts_without_applying_disabled(project, fake_trello):
    """harness-enable F§4 and F§11 test 6: after deletion the first level returns; the old type stays meanwhile."""
    impl = started(project, fake_trello)
    switch(fake_trello, impl, "codex", False)
    step(project)
    assert raw(fake_trello, impl, "codex") == [("codex enabled", False)]
    switch(fake_trello, impl, "codex", True)
    step(project)
    assert shown(fake_trello, impl, "codex") == [(v, False) for v in tree_of("codex").options(()).values]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert boardsettings.load(project).settings["impl"]["progress"] == ["codex"]
    assert not kankan_comments(fake_trello, impl, "applied:")


def test_a_deleted_switch_is_recreated_ticked_in_use_and_unticked_when_disabled(project, fake_trello):
    """harness-enable F§6 and F§11 test 12: a missing switch follows the type in force, or lack of one."""
    impl = started(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    remove_item(fake_trello, impl, "codex", "codex enabled")
    remove_item(fake_trello, team, "claude", "claude enabled")
    step(project)
    assert raw(fake_trello, impl, "codex")[:4] == [
        ("codex enabled", True), ("61", True), ("sol", True), ("high", True)]
    assert raw(fake_trello, team, "claude") == [("claude enabled", False)]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not has_error(project, fake_trello, impl) and not has_error(project, fake_trello, team)


def test_disabling_an_optional_harness_removes_the_teammate_until_a_new_choice(project, fake_trello):
    """harness-enable F§4 and F§11 test 10: Team Review follows the switch, with no teammate while choosing."""
    up(project, teamreview=["claude-opus55-medium"])
    judge(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    assert [t.name for t in boardsettings.teammates(project)] == ["claude-opus55-medium"]
    switch(fake_trello, team, "claude", False)
    step(project)
    judge(project, fake_trello)
    assert boardsettings.teammates(project) == []
    switch(fake_trello, team, "claude", True)
    step(project)
    assert shown(fake_trello, team, "claude") == [(v, False) for v in tree_of("claude").options(()).values]
    judge(project, fake_trello)
    assert boardsettings.teammates(project) == []


def test_up_lists_set_switches_empty_teamreview_clears_and_bare_up_preserves(project, fake_trello):
    """harness-enable F§5 and F§11 tests 7–9: card choices survive bare ``up``; lists and empty lists reset them."""
    up(project, teamreview=["claude-opus55-medium", "codex-gpt61sol-high"])
    judge(project, fake_trello)
    analysis = card(project, fake_trello, ANALYSIS)["id"]
    choose(fake_trello, analysis, "codex", "codex-gpt61sol-high")
    judge(project, fake_trello)
    assert "codex-gpt61sol-high" in [t.name for t in boardsettings.phase_types(project, "analysis")]

    up(project, named=())  # `kankan up` without arguments: the cards stay the source of truth
    judge(project, fake_trello)
    assert "codex-gpt61sol-high" in [t.name for t in boardsettings.phase_types(project, "analysis")]
    assert raw(fake_trello, analysis, "codex")[0] == ("codex enabled", True)

    up(project, named=("analysis",))  # the analysis list names Claude alone: Codex is disabled there
    assert raw(fake_trello, analysis, "codex") == [("codex enabled", False)]
    up(project, teamreview=[], named=())
    team = card(project, fake_trello, TEAM)["id"]
    assert raw(fake_trello, team, "claude") == [("claude enabled", False)]
    assert raw(fake_trello, team, "codex") == [("codex enabled", False)]


# ---------------------------------------------------------------------- conversion of an existing board (harness-enable T§7)

def make_preupgrade(project, phase="impl"):
    """The state of a phase card written before the switches: converted phases are unmarked again."""
    state = boardsettings.load(project)
    state.switched = [key for key in state.switched if key != phase]
    boardsettings._save(project, state)


@pytest.mark.parametrize("checklist_present", [True, False], ids=["old-checklist", "checklist-already-deleted"])
def test_existing_board_conversion_disables_a_stale_harness_up_left_out(project, fake_trello, checklist_present):
    """harness-enable T§7 and F§11 test 14: a stale type left by an earlier version is ignored and disabled."""
    impl = started(project, fake_trello)
    project.cfg.agents["phases"]["impl"] = project.cfg.agents["phases"]["impl"][:1]  # Codex was left out earlier
    make_preupgrade(project)
    if not checklist_present:
        [old] = checklists(fake_trello, impl, "codex")
        del fake_trello.state["checklists"][old["id"]]

    step(project)
    state = boardsettings.load(project)
    assert "impl" in state.switched and "codex" not in state.settings["impl"].get("value", {})
    if checklist_present:
        assert raw(fake_trello, impl, "codex") == [("codex enabled", False)]
    else:
        assert checklists(fake_trello, impl, "codex") == []
        settings_setup.ensure(project)
        assert raw(fake_trello, impl, "codex") == [("codex enabled", False)]
    judge(project, fake_trello)
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium"]
    assert not kankan_comments(fake_trello, impl, "applied:") and not has_error(project, fake_trello, impl)


def strip_switches(fake, project):
    """Remove every harness switch of the setting cards, as a board written before this feature looks."""
    setting_cards = {c["id"] for c in fake.state["cards"].values()
                     if c["idList"] == project.cfg.lists["kankan"] and c["name"] in boardconfig.TITLES.values()}
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] in setting_cards:
            checklist["checkItems"] = [i for i in checklist["checkItems"] if not i["name"].endswith(" enabled")]


def test_existing_board_upgrade_adds_switches_without_changing_values_or_commenting(project, fake_trello):
    """harness-enable F§8 and F§11 test 14: conversion preserves values, a teammate and a choice in progress."""
    initial = json.loads(json.dumps(AGENTS))
    initial["phases"]["review"].insert(0, {"type": "claude-opus55-high", "max": 2})
    up(project, initial, teamreview=["claude-opus55-medium"])
    judge(project, fake_trello)
    analysis = card(project, fake_trello, ANALYSIS)["id"]
    user_tick(fake_trello, analysis, "claude", "high", False)  # a choice in progress: opus, 55 stay ticked
    strip_switches(fake_trello, project)

    agents = json.loads(json.dumps(project.cfg.agents))
    agents["phases"]["impl"] = agents["phases"]["impl"][:1]  # Codex was named earlier, then left out
    agents["phases"]["review"] = agents["phases"]["review"][:1]
    project.cfg.agents = agents
    save_config(project.paths, project.cfg)
    state = boardsettings.load(project)
    state.switched = []
    boardsettings._save(project, state)
    before = {phase: dict(state.settings.get(phase, {}).get("value", {})) for phase in boardconfig.PHASES}
    team_before = [t.name for t in boardsettings.teammates(project)]

    up(project, agents, named=())  # `kankan up` without arguments, as the first run after the upgrade
    judge(project, fake_trello)

    for title in boardconfig.TITLES.values():
        setting = card(project, fake_trello, title)
        for checklist in checklists(fake_trello, setting["id"], "claude") + checklists(fake_trello, setting["id"], "codex"):
            first = min(checklist["checkItems"], key=lambda item: item["pos"])
            assert first["name"] == f"{checklist['name']} enabled"
    for title in ("Analysis Agents", IMPL, "Review Agents", "Integration Agents"):
        setting = card(project, fake_trello, title)
        assert raw(fake_trello, setting["id"], "codex") == [("codex enabled", False)]
    state = boardsettings.load(project)
    assert all(not state.settings.get(phase, {}).get("value", {}).get("codex") for phase in boardconfig.PHASES)
    for phase, values in before.items():
        for harness, name in values.items():
            if harness != "codex":
                assert state.settings[phase]["value"].get(harness) == name
    assert [t.name for t in boardsettings.teammates(project)] == team_before
    read = tree_read(fake_trello, analysis, "claude")
    assert read.kind == "incomplete" and read.path == (("family", "opus"), ("version", "55"))
    assert not kankan_comments(fake_trello, analysis, "applied:")
    for title in boardconfig.TITLES.values():
        assert not kankan_comments(fake_trello, card(project, fake_trello, title)["id"], "applied:")


def test_interruption_before_the_conversion_save_repeats_it_with_the_same_result(project, fake_trello, monkeypatch):
    """harness-enable T§7: a crash before ``switched`` is saved does not keep the stale type or duplicate writes."""
    impl = started(project, fake_trello)
    project.cfg.agents["phases"]["impl"] = project.cfg.agents["phases"]["impl"][:1]
    make_preupgrade(project)
    real_save = boardsettings._save
    crashed = False

    def crash_at_conversion(project_, state):
        nonlocal crashed
        if "impl" in state.switched and not crashed:
            crashed = True
            raise RuntimeError("crash before the conversion save")
        real_save(project_, state)

    monkeypatch.setattr(boardsettings, "_save", crash_at_conversion)
    with pytest.raises(RuntimeError, match="conversion save"):
        step(project)
    assert crashed and "impl" not in boardsettings.load(project).switched
    monkeypatch.setattr(boardsettings, "_save", real_save)

    step(project)
    state = boardsettings.load(project)
    assert "impl" in state.switched and "codex" not in state.settings["impl"].get("value", {})
    assert raw(fake_trello, impl, "codex") == [("codex enabled", False)]
    judge(project, fake_trello)
    assert not kankan_comments(fake_trello, impl, "applied:") and not has_error(project, fake_trello, impl)


def test_untick_tick_and_effort_lead_to_a_new_type(project, fake_trello):  # F§8 tests 2, 3
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True)] + [(v, False) for v in variants_of_61(project)]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not has_error(project, fake_trello, impl) and not kankan_comments(fake_trello, impl, "applied")
    user_tick(fake_trello, impl, "codex", "terra")
    step(project)
    efforts = tree_of("codex").options((("version", "61"), ("variant", "terra"))).values
    assert shown(fake_trello, impl, "codex") == [("61", True), ("terra", True)] + [(e, False) for e in efforts]
    user_tick(fake_trello, impl, "codex", "medium")
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True), ("terra", True), ("medium", True)]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61terra-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → `codex-gpt61terra-medium`")


def test_orphans_below_an_untick_are_deleted(project, fake_trello):
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "61", False)  # `sol` and `high` stay ticked below: orphans
    step(project)
    assert shown(fake_trello, impl, "codex") == [(v, False) for v in tree_of("codex").options(()).values]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not has_error(project, fake_trello, impl)


def test_the_step_records_the_user_activity_before_its_writes(project, fake_trello):
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    before = fake_trello.state["cards"][impl]["dateLastActivity"]
    step(project)
    entry = boardsettings.load(project).trees[impl]
    assert entry["user_activity"] == before
    assert entry["own_activity"] == fake_trello.state["cards"][impl]["dateLastActivity"]


def test_two_ticks_are_left_alone_until_one_is_unticked(project, fake_trello):  # F§8 test 8
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    user_tick(fake_trello, impl, "codex", "sol")
    user_tick(fake_trello, impl, "codex", "terra")
    before = shown(fake_trello, impl, "codex")
    step(project)
    assert shown(fake_trello, impl, "codex") == before
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    assert [name for name, on in shown(fake_trello, impl, "codex") if on] == ["61", "terra"]
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)


def test_the_step_is_skipped_under_the_construction_lock(project, fake_trello):
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    held, release = threading.Event(), threading.Event()

    def hold():
        with settings_setup.construction_lock(project):
            held.set()
            release.wait(10)
    thread = threading.Thread(target=hold)
    thread.start()
    held.wait(10)
    try:
        step(project)
        assert shown(fake_trello, impl, "codex") == [("61", True), ("sol", False), ("high", True)]
    finally:
        release.set()
        thread.join()
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True)] + [(v, False) for v in variants_of_61(project)]


def test_a_user_tick_during_the_writes_converges_at_the_next_step(project, fake_trello, monkeypatch):
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    real = boardsettings.apply_tree_ops

    def racing(project_, card_id, checklist_id, ops):
        monkeypatch.setattr(boardsettings, "apply_tree_ops", real)
        user_tick(fake_trello, impl, "codex", "sol")  # the user changes their mind meanwhile
        real(project_, card_id, checklist_id, ops)
    monkeypatch.setattr(boardsettings, "apply_tree_ops", racing)
    step(project)
    step(project)
    efforts = tree_of("codex").options((("version", "61"), ("variant", "sol"))).values
    assert shown(fake_trello, impl, "codex") == [("61", True), ("sol", True)] + [(e, False) for e in efforts]


# ---------------------------------------------------------------------- flat boards (setting-tree T§6, F§8 test 12)

def make_flat(project, fake, card_id, harness, ticks):
    """The checklist of the earlier layout: every offered type, with ``ticks`` ticked."""
    [checklist] = checklists(fake, card_id, harness)
    checklist["checkItems"] = [{"id": fake.new_id(), "name": name, "state": "complete" if name in ticks else "incomplete",
                                "pos": (i + 1) * 1024} for i, name in enumerate(tree_of(harness).offered)]


def test_flat_board_with_one_tick_becomes_its_path_without_comment(project, fake_trello):
    impl = started(project, fake_trello)
    make_flat(project, fake_trello, impl, "codex", {"codex-gpt61sol-high"})
    judge(project, fake_trello)
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True), ("sol", True), ("high", True)]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not kankan_comments(fake_trello, impl, "applied") and not has_error(project, fake_trello, impl)


def test_flat_board_with_several_ticks_takes_the_value_in_force(project, fake_trello):
    impl = started(project, fake_trello)
    make_flat(project, fake_trello, impl, "codex", {"codex-gpt61terra-medium", "codex-gpt6astra-high"})
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True), ("sol", True), ("high", True)]
    text = messages.SETTINGS_TREE_CONVERTED.format(harness="codex", target="`codex-gpt61sol-high`")
    assert kankan_comments(fake_trello, impl, text)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not kankan_comments(fake_trello, impl, "applied")


def test_flat_phase_checklist_without_tick_becomes_the_empty_tree(project, fake_trello):
    impl = started(project, fake_trello)
    make_flat(project, fake_trello, impl, "codex", set())
    step(project)
    assert shown(fake_trello, impl, "codex") == [(v, False) for v in tree_of("codex").options(()).values]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not has_error(project, fake_trello, impl)


def test_flat_team_review_with_one_tick_keeps_the_teammate(project, fake_trello):
    up(project, teamreview=["codex-gpt61sol-high"])
    judge(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    make_flat(project, fake_trello, team, "codex", {"codex-gpt61sol-high"})
    make_flat(project, fake_trello, team, "claude", set())
    step(project)
    judge(project, fake_trello)
    assert [t.name for t in boardsettings.teammates(project)] == ["codex-gpt61sol-high"]
    assert raw(fake_trello, team, "claude") == [("claude enabled", False)]


def test_flat_team_review_with_several_ticks_and_no_teammate_becomes_the_empty_tree(project, fake_trello):
    # The seed is a Codex teammate; the card's value in force (none) must win over it.
    up(project, teamreview=["codex-gpt61sol-high"])
    judge(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    make_flat(project, fake_trello, team, "codex", set())
    judge(project, fake_trello)
    assert boardsettings.teammates(project) == []
    applied = len(kankan_comments(fake_trello, team, "applied"))
    make_flat(project, fake_trello, team, "codex", {"codex-gpt61sol-high", "codex-gpt61terra-medium"})
    step(project)
    assert raw(fake_trello, team, "codex") == [("codex enabled", False)]
    text = messages.SETTINGS_TREE_CONVERTED.format(harness="codex", target=messages.SETTINGS_NONE)
    assert kankan_comments(fake_trello, team, text)
    judge(project, fake_trello)
    assert boardsettings.teammates(project) == []
    assert len(kankan_comments(fake_trello, team, "applied")) == applied


def test_interrupted_conversion_is_judged_flat_and_completed_next(project, fake_trello, monkeypatch):
    impl = started(project, fake_trello)
    make_flat(project, fake_trello, impl, "codex", {"codex-gpt61sol-high"})
    real = settingtree.edits

    def first_writes(items, layout, **kwargs):
        ops = real(items, layout, **kwargs)
        return [op for op in ops if op.kind == "create"] + [op for op in ops if op.kind == "delete"][:3]
    monkeypatch.setattr(settingtree, "edits", first_writes)
    step(project)
    monkeypatch.setattr(settingtree, "edits", real)
    names = [name for name, _ in shown(fake_trello, impl, "codex")]
    assert "61" in names and any("-" in name for name in names)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not has_error(project, fake_trello, impl)
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True), ("sol", True), ("high", True)]


# ---------------------------------------------------------------------- the fast pace (F§8 tests 2, 9)

def test_fast_step_answers_and_kankan_writes_do_not_extend_the_window(project, fake_trello, monkeypatch):
    offset = {"s": 0.0}
    import time
    real_time = time.time
    fake_clock = types.SimpleNamespace(time=lambda: real_time() + offset["s"])
    monkeypatch.setattr(fastpoll, "time", fake_clock)
    impl = started(project, fake_trello)
    snap = project.board.snapshot(LIVE)
    fastpoll.observe(project, [c for c in snap.cards.values() if c.list_id == project.cfg.lists["kankan"]])
    user_tick(fake_trello, impl, "codex", "sol", False)
    offset["s"] += FAST + 1
    snap = project.board.snapshot(LIVE)
    fastpoll.observe(project, [c for c in snap.cards.values() if c.list_id == project.cfg.lists["kankan"]])
    [window] = fastpoll.windows(project)
    assert window.card_id == impl
    offset["s"] += FAST + 1
    fastpoll.step(project, dispatcher_actor(project))
    assert shown(fake_trello, impl, "codex")[1:] == [(v, False) for v in variants_of_61(project)]
    offset["s"] += FAST + 1
    snap = project.board.snapshot(LIVE)
    fastpoll.observe(project, [c for c in snap.cards.values() if c.list_id == project.cfg.lists["kankan"]])
    assert fastpoll.windows(project) == [window]  # kankan's rewrite is not activity
    offset["s"] += WINDOW
    assert fastpoll.windows(project) == []


def test_doctor_drops_a_withdrawn_option_of_the_open_level(project, fake_trello, isolated_home):  # F§8 test 11
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    assert "terra" in [name for name, _ in shown(fake_trello, impl, "codex")]
    override_models(isolated_home, "codex", {"gpt-6.1-terra"})
    settings_setup.ensure(project)
    names = [name for name, _ in shown(fake_trello, impl, "codex")]
    assert "terra" not in names and names[0] == "61"
    assert tree_read(fake_trello, impl, "codex").kind in ("incomplete", "complete")


def test_doctor_cuts_an_incomplete_path_at_a_withdrawn_value(project, fake_trello, isolated_home):  # F§7
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "high", False)
    step(project)  # `61` `sol` ticked, the efforts open
    override_models(isolated_home, "codex", {"gpt-6.1-sol"})
    settings_setup.ensure(project)
    read = tree_read(fake_trello, impl, "codex")
    assert read.kind in ("incomplete", "complete") and ("variant", "sol") not in read.path
    assert "sol" not in [name for name, _ in shown(fake_trello, impl, "codex")]


def test_kankans_rewrite_does_not_delay_the_judgement_of_the_users_effort(project, fake_trello):  # F§8 test 3
    """The user ticked the effort 11 s ago; kankan's deletion of its siblings just now moves the card's activity, yet
    the card is judged by the user's tick (``trees``), and would not be without the record."""
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    user_tick(fake_trello, impl, "codex", "terra")
    step(project)
    user_tick(fake_trello, impl, "codex", "medium")
    fake_trello.pass_time(11)  # the tick and the card's activity are 11 s old
    step(project)  # deletes the other efforts: the card's activity is now
    assert shown(fake_trello, impl, "codex") == [("61", True), ("terra", True), ("medium", True)]
    path = project.paths.kankan_dir / "board-settings.json"
    import json
    saved = json.loads(path.read_text())
    assert impl in saved["trees"]
    path.write_text(json.dumps({**saved, "trees": {}}))  # control: without the record the card is not settled
    boardsettings.refresh(project)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    current = json.loads(path.read_text())
    path.write_text(json.dumps({**current, "trees": saved["trees"]}))
    boardsettings.refresh(project)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61terra-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → `codex-gpt61terra-medium`")


# ---------------------------------------------------------------------- the devin checklist (devin-harness T§6, F§8)

def test_a_devin_checklist_is_a_tree_of_its_own_levels_with_a_help_line(project, fake_trello, agent_path):
    from tests.helpers import DEVIN_FULL_FIXTURE, enable_devin
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    up(project, teamreview=["claude-opus55-medium"])
    team = card(project, fake_trello, TEAM)
    assert messages.SETTINGS_HELP_DEVIN in team["desc"]
    assert raw(fake_trello, team["id"], "devin") == [("devin enabled", False)]
    impl = card(project, fake_trello, IMPL)
    assert messages.SETTINGS_HELP_DEVIN in impl["desc"]  # every card has a devin checklist (harness-enable F§2)
    assert raw(fake_trello, impl["id"], "devin") == [("devin enabled", False)]
    user_tick(fake_trello, team["id"], "devin", "devin enabled")
    step(project)
    assert shown(fake_trello, team["id"], "devin") == [("free", False), ("paid", False)]
    user_tick(fake_trello, team["id"], "devin", "paid")
    step(project)
    assert shown(fake_trello, team["id"], "devin") == [("paid", True), ("single", False), ("fusion", False)]
    user_tick(fake_trello, team["id"], "devin", "fusion")
    step(project)
    [(first, _), (second, _), *rest] = shown(fake_trello, team["id"], "devin")
    assert (first, second) == ("paid", "fusion") and rest and all(not ticked for _, ticked in rest)


# ---------------------------------------------------------------------- the indicator (fast-poll-indicator T§4, T§5)

FIRE = prefix.FAST_POLL
UNCHANGED = "unchanged; still using"


@pytest.fixture
def clock(monkeypatch):
    """The wall clock of the windows and of the title work, moved by ``clock.offset``."""
    import time
    real_time = time.time
    clock = types.SimpleNamespace(offset=0.0)
    clock.time = lambda: real_time() + clock.offset
    monkeypatch.setattr(fastpoll, "time", clock)
    monkeypatch.setattr(fastpoll_titles, "time", clock)
    return clock


def observe_kankan(project, clock):
    clock.offset += FAST + 1
    snap = project.board.snapshot(LIVE)
    fastpoll.observe(project, [c for c in snap.cards.values() if c.list_id == project.cfg.lists["kankan"]])


def indicated(project, fake, clock):
    """A judged board whose Implementation Agents card has the indicator, opened by a comment."""
    impl = started(project, fake)
    observe_kankan(project, clock)  # places the cursor
    fake.user_comment(impl, "a note")
    observe_kankan(project, clock)
    assert title_of(fake, impl) == FIRE + IMPL
    return impl


@pytest.mark.parametrize("omits_checklists", [False, True])
def test_ac6_the_rename_does_not_delay_the_judgement_of_an_unchanged_choice(project, fake_trello, clock,
                                                                            omits_checklists):
    fake_trello.put_card_omits_checklists = omits_checklists
    impl = started(project, fake_trello)
    observe_kankan(project, clock)
    choose(fake_trello, impl, "codex", "codex-gpt61terra-medium")
    fake_trello.pass_time(11)  # the choice is otherwise due
    chosen_at = fake_trello.state["cards"][impl]["dateLastActivity"]
    observe_kankan(project, clock)
    assert title_of(fake_trello, impl) == FIRE + IMPL
    assert fake_trello.state["cards"][impl]["dateLastActivity"] != chosen_at  # the rename moved the activity
    boardsettings.refresh(project)  # at once
    assert effective_name(project, "impl", "codex") == ("codex-gpt61terra-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → `codex-gpt61terra-medium`")
    assert not has_error(project, fake_trello, impl)


def test_ac6_a_later_checklist_edit_under_the_indicator_is_judged(project, fake_trello, clock):
    impl = indicated(project, fake_trello, clock)
    choose(fake_trello, impl, "codex", "codex-gpt61terra-medium")
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61terra-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → `codex-gpt61terra-medium`")
    assert title_of(fake_trello, impl) == FIRE + IMPL


def test_ac6_the_rename_is_not_confirmed_but_a_users_round_trip_is(project, fake_trello, clock):
    impl = indicated(project, fake_trello, clock)
    for _ in range(2):
        judge(project, fake_trello)
    assert not kankan_comments(fake_trello, impl, UNCHANGED)
    user_tick(fake_trello, impl, "claude", "medium", False)
    user_tick(fake_trello, impl, "claude", "medium")
    judge(project, fake_trello)
    assert len(kankan_comments(fake_trello, impl, UNCHANGED)) == 1
    assert title_of(fake_trello, impl) == FIRE + IMPL


def test_ac6_a_read_of_the_decorated_name_completing_after_removal_is_still_recognized(project, fake_trello, clock):
    impl = indicated(project, fake_trello, clock)
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    assert [c.name for c in read.cards if c.id == impl] == [FIRE + IMPL]
    clock.offset += WINDOW + 1
    observe_kankan(project, clock)
    assert title_of(fake_trello, impl) == IMPL
    comments = fake_trello.card_comments(impl)
    boardsettings.apply_read(project, read)  # the read of before the removal is judged now
    assert not has_error(project, fake_trello, impl)
    assert fake_trello.card_comments(impl) == comments
    assert not boardsettings.load(project).cards.get(impl, {}).get("invalid")
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")


def test_the_indicator_costs_one_write_to_add_and_one_to_remove(project, fake_trello, clock):
    impl = indicated(project, fake_trello, clock)
    actor = dispatcher_actor(project)
    for _ in range(3):
        observe_kankan(project, clock)
        fastpoll.step(project, actor)
    judge(project, fake_trello)
    assert renames(fake_trello, impl) == [FIRE + IMPL]
    clock.offset += WINDOW + 1
    for _ in range(3):
        observe_kankan(project, clock)
        fastpoll.step(project, actor)
    assert renames(fake_trello, impl) == [FIRE + IMPL, IMPL]


def test_straddling_read_after_removal_and_fence_retirement_still_recognizes_setting(project, fake_trello, clock):
    started(project, fake_trello)
    analysis = card(project, fake_trello, ANALYSIS)["id"]
    observe_kankan(project, clock)  # places the cursor
    fake_trello.user_comment(analysis, "a note")
    observe_kankan(project, clock)
    assert title_of(fake_trello, analysis) == FIRE + ANALYSIS
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    assert [c.name for c in read.cards if c.id == analysis] == [FIRE + ANALYSIS]
    clock.offset += WINDOW + 1
    observe_kankan(project, clock)  # removes the indicator
    assert title_of(fake_trello, analysis) == ANALYSIS
    fastpoll_titles.retire_observed(project, [project.board.card(analysis, LIVE)])
    assert fastpoll_titles.view(project).entries[analysis]["recent_removal"] is not None
    fresh = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    boardsettings.apply_read(project, fresh)
    comments = fake_trello.card_comments(analysis)
    assert boardsettings._projection(project, read)[0][analysis] == ANALYSIS
    boardsettings.apply_read(project, read)
    assert not has_error(project, fake_trello, analysis)
    assert fake_trello.card_comments(analysis) == comments


def test_tree_step_under_indicator_preserves_pre_rename_settled_activity(project, fake_trello, clock):
    impl = started(project, fake_trello)
    observe_kankan(project, clock)  # places the cursor
    user_tick(fake_trello, impl, "codex", "sol", False)
    ticked_at = fake_trello.state["cards"][impl]["dateLastActivity"]
    observe_kankan(project, clock)
    assert title_of(fake_trello, impl) == FIRE + IMPL
    renamed_at = fake_trello.state["cards"][impl]["dateLastActivity"]
    assert renamed_at != ticked_at
    assert impl in fastpoll_titles.title_acks(project)
    step(project)
    assert shown(fake_trello, impl, "codex") == [("61", True)] + [(v, False) for v in variants_of_61(project)]
    recorded = boardsettings.load(project).trees[impl]["user_activity"]
    assert boardconfig.activity(recorded) == boardconfig.activity(ticked_at)


def test_ensure_keeps_straddling_indicator_name_after_removal_retirement(project, fake_trello, clock, monkeypatch):
    impl = indicated(project, fake_trello, clock)
    original_drain = boardsettings.drain_actions
    first = True

    def drain_with_removal(project):
        nonlocal first
        if first:
            first = False
            clock.offset += WINDOW + 1
            observe_kankan(project, clock)
            assert title_of(fake_trello, impl) == IMPL
            live = project.board.card(impl, LIVE)
            assert live is not None
            fastpoll_titles.retire_observed(project, [live])
            assert fastpoll_titles.view(project).entries[impl]["recent_removal"] is not None
        original_drain(project)

    monkeypatch.setattr(boardsettings, "drain_actions", drain_with_removal)
    settings_setup.ensure(project)
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    assert [card.id for card in read.cards if not card.closed and card.name == IMPL] == [impl]


def test_tree_write_preserves_activity_when_ack_retires_mid_write(project, fake_trello, clock, monkeypatch):
    impl = started(project, fake_trello)
    observe_kankan(project, clock)
    user_tick(fake_trello, impl, "codex", "sol", False)
    ticked_at = fake_trello.state["cards"][impl]["dateLastActivity"]
    observe_kankan(project, clock)
    assert impl in fastpoll_titles.title_acks(project)
    original = boardsettings.apply_tree_ops

    def apply_and_retire(project, card_id, checklist_id, ops):
        original(project, card_id, checklist_id, ops)
        fastpoll_titles._update_entry(project, impl, lambda entry: entry.pop("ack", None))

    monkeypatch.setattr(boardsettings, "apply_tree_ops", apply_and_retire)
    step(project)
    assert impl not in fastpoll_titles.title_acks(project)
    assert boardconfig.activity(boardsettings.load(project).trees[impl]["user_activity"]) == boardconfig.activity(ticked_at)


def test_restored_fire_projects_by_each_reads_send_time(project, fake_trello, clock):
    impl = indicated(project, fake_trello, clock)
    old = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    clock.offset += WINDOW + 1
    observe_kankan(project, clock)
    fake_trello.user_rename(impl, FIRE + IMPL)
    fresh = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    mark = fastpoll_titles.view(project).entries[impl]["recent_removal"]["mark"]
    fresh = dataclasses.replace(fresh, cards=[dataclasses.replace(c, sent_at=mark + 1) for c in fresh.cards])
    boardsettings.apply_read(project, fresh)
    assert boardsettings._projection(project, fresh)[0][impl] == FIRE + IMPL
    assert boardsettings._projection(project, old)[0][impl] == IMPL


def test_missing_titles_during_removal(project, fake_trello, clock, monkeypatch):
    impl = indicated(project, fake_trello, clock)
    original = project.board.settings_cards
    def read_then_remove(*args):
        old = original(*args)
        clock.offset += WINDOW + 1
        observe_kankan(project, clock)
        boardsettings.apply_read(project, original(*args))
        return old
    monkeypatch.setattr(project.board, "settings_cards", read_then_remove)
    assert IMPL not in settings_setup.missing_titles(project)


def test_an_existing_team_review_card_gains_teammates_and_the_new_description(project, fake_trello, agent_path):
    """own-harness F§6 tests 7 and 8: the ticks of a board in use give three teammates, and the repair rewrites the
    description without a comment."""
    enable_devin(agent_path)
    ticks = ["claude-opus55-high", "codex-gpt61sol-high", "devin-opus55fast-high"]
    up(project, teamreview=ticks)
    judge(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    new = "The types are the teammates team review asks, also when the agent asking runs on the same harness."
    current = fake_trello.state["cards"][team]["desc"]
    assert new in current
    project.trello.set_card_desc(team, current.replace(new, "The types are the teammates team review asks."))
    assert new not in fake_trello.state["cards"][team]["desc"]
    before = {harness: raw(fake_trello, team, harness) for harness in ("claude", "codex", "devin")}
    comments = fake_trello.card_comments(team)

    result = teamreview.teammates(project, project.paths.repo / "prompt")
    assert [mate.type for mate in result.teammates] == ticks and result.notes == []

    settings_setup.ensure(project)
    assert new in fake_trello.state["cards"][team]["desc"]
    assert {harness: raw(fake_trello, team, harness) for harness in ("claude", "codex", "devin")} == before
    assert fake_trello.card_comments(team) == comments
