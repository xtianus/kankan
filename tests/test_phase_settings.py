"""Phase setting cards (agents functional §4, technical §3): judgement, the 10-second activity age, seeds and
`kankan up`, team review teammates, withdrawn combinations, model checks under the version 0.2 cache, and the other
cards of the `kankan` list (workflow technical §4.4)."""

import json
import os
import shutil
import time
from pathlib import Path

import pytest

from kankan.refstore import card_ref, integration_ref
from kankan import boardconfig, boardsettings, messages, settings_setup, settingtree
from kankan.adapters import load_adapter
from kankan.model_catalog import offered_types
from kankan.adapters import _shipped
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError
from kankan.boardreader import LIVE
from kankan.model_catalog import parse_type
from tests.helpers import bind_project, write_settings

AGENTS = {"phases": {
    "analysis": [{"type": "claude-opus55-high", "max": 2}],
    "impl": [{"type": "claude-opus55-medium", "max": 3}, {"type": "codex-gpt61sol-high", "max": 3}],
    "review": [{"type": "codex-gpt61sol-high", "max": 2}],
    "integration": [{"type": "claude-sonnet5-medium", "max": 1}]}}
IMPL = "Implementation Agents"
TEAM = "Team Review Agents"
# strong-weak T§2: each optional card, with its accessor of the types in force and its effective-line key
OPTIONAL = [(boardconfig.TEAMREVIEW, TEAM, boardsettings.teammates),
            (boardconfig.PARTNERS, "Partner Agents", boardsettings.partners)]


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


def up(project, agents=None, teamreview=None, named=boardconfig.PHASES, partners=None, **kwargs):
    """What `kankan up` does with the setting cards: save the configuration, then apply the seeds."""
    cfg = json.loads(json.dumps(agents or AGENTS))
    for key, names in (("teamreview", teamreview), ("partners", partners)):
        if names is not None:
            cfg[key] = list(names)
        elif key in project.cfg.agents:
            cfg[key] = project.cfg.agents[key]
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    adapters = boardsettings.adapters_for(project)
    types = None if teamreview is None else [parse_type(name, adapters) for name in teamreview]
    chosen = None if partners is None else [parse_type(name, adapters) for name in partners]
    return settings_setup.apply_seeds(project, cfg, types, partners=chosen, named=named, **kwargs)


def up_optional(project, key, names, **kwargs):
    """``up`` naming the types of one optional card (``teamreview=`` or ``partners=``)."""
    return up(project, **{key: names}, **kwargs)


def age(fake, seconds=30):
    """Let ``seconds`` pass on the board. The server's clock moves instead of the recorded dates: card activity and
    check-item actions become older together, while the dates stored in ``board-settings.json`` (the cursor of the
    answered ticks) keep their relation to them."""
    fake.pass_time(seconds)


def judge(project, fake):
    age(fake)
    boardsettings.refresh(project)


def card(project, fake, title):
    [found] = [c for c in fake.state["cards"].values()
               if c["idList"] == project.cfg.lists["kankan"] and c["name"] == title and not c["closed"]]
    return found


def checklists(fake, card_id, name):
    return [c for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == name]


def tree_of(harness):
    """The choice tree of ``harness``: the adapter's offered types (the user's model list included)."""
    return settingtree.Tree.of(t.name for t in offered_types(load_adapter(None, harness)))


def tree_read(fake, card_id, harness):
    [checklist] = checklists(fake, card_id, harness)
    return settingtree.read(tree_of(harness), [(i["name"], i["state"] == "complete", i["pos"])
                                               for i in checklist["checkItems"]], harness, False)


def ticked(fake, card_id, name):
    """The type a checklist names: ``[type]`` for a complete path, ``[]`` for a disabled, empty or incomplete one, and
    the ticked item names of a flat or invalid one."""
    [checklist] = checklists(fake, card_id, name)
    read = tree_read(fake, card_id, name)
    if read.kind == "complete":
        return [read.type]
    if read.kind in ("disabled", "empty", "incomplete"):
        return []
    return [item["name"] for item in checklist["checkItems"] if item["state"] == "complete"]


def tick(fake, card_id, harness, type_name, on=True):
    """The user ticks ``type_name``: in a flat checklist its item; in a tree, the path of ``type_name`` when nothing
    complete is chosen, otherwise the item of its first differing level next to the ticked one (two ticks at that
    level). ``on`` False unticks the first ticked item of the path (the checklist reads empty)."""
    [checklist] = checklists(fake, card_id, harness)
    flat = [i for i in checklist["checkItems"] if i["name"] == type_name]
    if flat:
        fake.user_tick_check_item(card_id, flat[0]["id"], on)
        return
    switch = next(i for i in checklist["checkItems"] if i["name"] == settingtree.switch(harness))
    items = sorted((i for i in checklist["checkItems"] if i is not switch), key=lambda i: i["pos"])
    if not on:
        first = next(i for i in items if i["state"] == "complete")
        fake.user_tick_check_item(card_id, first["id"], False)
        return
    tree = tree_of(harness)
    read = tree_read(fake, card_id, harness)
    path = tree.path_of(type_name)
    if read.kind == "complete":
        level = next(i for i, (step, other) in enumerate(zip(path, read.path)) if step != other)
        [sibling] = [i for i in items if i["state"] == "complete" and i["name"] == read.path[level][1]]
        item = {"id": fake.new_id(), "name": path[level][1], "state": "incomplete", "pos": sibling["pos"] + 1}
        checklist["checkItems"].append(item)
    else:
        switch["state"] = "complete"
        checklist["checkItems"] = [switch] + [
            {"id": fake.new_id(), "name": value, "state": "complete", "pos": switch["pos"] + (i + 1) * 1024}
            for i, (_, value) in enumerate(path)]
        item = checklist["checkItems"][-1]
        item["state"] = "incomplete"
    fake.user_tick_check_item(card_id, item["id"])


def choose(fake, card_id, harness, type_name):
    """The user unticks the ticked path and ticks the one of ``type_name``."""
    if ticked(fake, card_id, harness):
        tick(fake, card_id, harness, None, False)
    tick(fake, card_id, harness, type_name)


def names_of(fake, card_id, harness):
    """The (name, ticked) items of the card's ``harness`` checklist in position order."""
    [checklist] = checklists(fake, card_id, harness)
    return [(i["name"], i["state"] == "complete") for i in sorted(checklist["checkItems"], key=lambda i: i["pos"])]


def switch(fake, card_id, harness, on):
    """The user ticks or unticks the harness's switch."""
    [checklist] = checklists(fake, card_id, harness)
    [item] = [i for i in checklist["checkItems"] if i["name"] == settingtree.switch(harness)]
    fake.user_tick_check_item(card_id, item["id"], on)


def replace_items(fake, card_id, harness, entries):
    """Replace the items of the harness's checklist with ``(name, ticked)`` entries, as an old board can show them."""
    [checklist] = checklists(fake, card_id, harness)
    checklist["checkItems"] = [
        {"id": fake.new_id(), "name": name, "state": "complete" if ticked else "incomplete", "pos": (i + 1) * 1024}
        for i, (name, ticked) in enumerate(entries)]


def step(project):
    """One tree step on a live read of the `kankan` list, as `poll` runs it."""
    boardsettings.tree_step(project, project.board.settings_cards(boardsettings.kankan_list(project), LIVE))


def has_error(project, fake, card_id):
    return project.cfg.labels["error"] in fake.state["cards"][card_id]["idLabels"]


def kankan_comments(fake, card_id, text=""):
    return [c for c in fake.card_comments(card_id) if text in c]


def effective_name(project, phase, harness):
    agent_type, origin = boardsettings.effective(project, phase, harness)
    return agent_type.name, origin


def override_models(home, harness, drop):
    """A user model list for ``harness`` without the models in ``drop`` (the harness withdrew them)."""
    models = {slug: model for slug, model in _shipped()[harness]["models"].items() if slug not in drop}
    write_user_adapters(home, {harness: {"models": models}})


def write_user_adapters(home, data):
    path = Path(home) / ".config" / "kankan" / "agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    current = json.loads(path.read_text()) if path.exists() else {}
    for harness, keys in data.items():
        current.setdefault(harness, {}).update(keys)
    path.write_text(json.dumps(current))


# ---------------------------------------------------------------- seeds, judgement and changes

def test_up_creates_the_cards_with_the_seeds_ticked(project, fake_trello):
    reports = up(project)
    impl = card(project, fake_trello, IMPL)
    assert ticked(fake_trello, impl["id"], "claude") == ["claude-opus55-medium"]
    assert ticked(fake_trello, impl["id"], "codex") == ["codex-gpt61sol-high"]
    assert impl["desc"] == f"{messages.SETTINGS_HELP} {messages.SETTINGS_HELP_SWITCH} {messages.SETTINGS_HELP_CONFIRM}"
    assert [c["name"] for c in fake_trello.state["checklists"].values() if c["idCard"] == card(project, fake_trello, "Review Agents")["id"]] == ["codex", "claude"]
    team = card(project, fake_trello, TEAM)
    assert sorted(c["name"] for c in fake_trello.state["checklists"].values() if c["idCard"] == team["id"]) == ["claude", "codex"]
    assert ticked(fake_trello, team["id"], "claude") == [] and ticked(fake_trello, team["id"], "codex") == []
    assert any(r.startswith("Implementation Agents: created with") for r in reports)
    # setting-tree F§8 test 10: the seed's complete path, ticked; an optional harness without a type is empty
    [claude] = checklists(fake_trello, impl["id"], "claude")
    names = [(i["name"], i["state"]) for i in sorted(claude["checkItems"], key=lambda i: i["pos"])]
    assert names == [("claude enabled", "complete"), ("opus", "complete"), ("55", "complete"), ("medium", "complete")]
    [team_claude] = checklists(fake_trello, team["id"], "claude")
    assert [i["name"] for i in sorted(team_claude["checkItems"], key=lambda i: i["pos"])] == [
        "claude enabled"]  # harness-enable F§2: an optional harness without a type is disabled
    assert effective_name(project, "impl", "claude") == ("claude-opus55-medium", "seed")
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium", "codex-gpt61sol-high"]


def test_first_up_seeds_the_switches_on_every_card(project, fake_trello):
    """harness-enable F§11 test 1: every card has a checklist per known harness, with the configured path or only
    the unticked switch. Devin's row is covered in `test_devin_board.py`, where the harness is installed."""
    up(project)
    expected = {
        "analysis": {"claude": ["claude-opus55-high"], "codex": []},
        "impl": {"claude": ["claude-opus55-medium"], "codex": ["codex-gpt61sol-high"]},
        "review": {"claude": [], "codex": ["codex-gpt61sol-high"]},
        "integration": {"claude": ["claude-sonnet5-medium"], "codex": []},
        "teamreview": {"claude": [], "codex": []},
        "partners": {"claude": [], "codex": []},
    }
    for key, by_harness in expected.items():
        card_id = card(project, fake_trello, boardconfig.TITLES[key])["id"]
        assert sorted(c["name"] for c in fake_trello.state["checklists"].values() if c["idCard"] == card_id) == [
            "claude", "codex"]
        for harness, types in by_harness.items():
            assert ticked(fake_trello, card_id, harness) == types
            if not types:
                assert names_of(fake_trello, card_id, harness) == [(f"{harness} enabled", False)]
            else:
                assert names_of(fake_trello, card_id, harness)[0] == (f"{harness} enabled", True)


def test_disabling_and_reenabling_a_harness_judges_disabled_and_empty(project, fake_trello):
    """harness-enable T§4: an unticked switch chooses None whatever the other items; a ticked switch without a choice
    is progress without an entry. A stored None is not replaced by the seed (T§5). Covers F§11 tests 2 and 4."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    switch(fake_trello, impl, "codex", False)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["impl"]["value"]["codex"] is None
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium"]
    with pytest.raises(KankanError):
        boardsettings.effective(project, "impl", "codex")
    assert kankan_comments(fake_trello, impl, "applied: `codex-gpt61sol-high` → disabled, from the next task")

    step(project)
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", False)]
    switch(fake_trello, impl, "codex", True)
    step(project)
    first = tree_of("codex").options(()).values
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", True)] + [(name, False) for name in first]
    applied = len(kankan_comments(fake_trello, impl, "applied"))
    judge(project, fake_trello)
    assert len(kankan_comments(fake_trello, impl, "applied")) == applied  # a choice in progress is not applied
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium"]

    choose(fake_trello, impl, "codex", "codex-gpt61sol-high")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == [
        "claude-opus55-medium", "codex-gpt61sol-high"]
    assert kankan_comments(fake_trello, impl, "applied: disabled → `codex-gpt61sol-high`, from the next task")


def test_undoing_an_untick_before_and_after_the_items_are_deleted(project, fake_trello):
    """harness-enable F§4, F§11 test 6: re-ticking the switch before kankan reads the untick leaves the path untouched;
    after the items were deleted the tree restarts, while the type in force stays until a new choice completes."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    before = names_of(fake_trello, impl, "codex")
    switch(fake_trello, impl, "codex", False)
    switch(fake_trello, impl, "codex", True)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert names_of(fake_trello, impl, "codex") == before
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert kankan_comments(fake_trello, impl, "unchanged; still using")
    assert not kankan_comments(fake_trello, impl, "applied")

    switch(fake_trello, impl, "codex", False)
    step(project)
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", False)]
    switch(fake_trello, impl, "codex", True)
    step(project)
    first = tree_of("codex").options(()).values
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", True)] + [(name, False) for name in first]
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card")
    assert not kankan_comments(fake_trello, impl, "applied")


def test_a_deleted_switch_comes_back_with_the_tick_of_the_value_in_force(project, fake_trello):
    """harness-enable F§6, F§11 test 12: a missing switch is recreated ticked where the harness has a type in force,
    unticked where it is disabled."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    review = card(project, fake_trello, "Review Agents")["id"]
    for card_id, harness in ((impl, "claude"), (review, "claude")):
        [checklist] = checklists(fake_trello, card_id, harness)
        checklist["checkItems"] = [i for i in checklist["checkItems"] if i["name"] != settingtree.switch(harness)]
    step(project)
    assert names_of(fake_trello, impl, "claude")[0] == ("claude enabled", True)
    assert names_of(fake_trello, review, "claude") == [("claude enabled", False)]
    judge(project, fake_trello)
    assert effective_name(project, "impl", "claude") == ("claude-opus55-medium", "card")
    assert not has_error(project, fake_trello, impl)


def test_disabling_every_harness_reports_no_agent_type(project, fake_trello):
    """harness-enable F§3, T§4: a phase may have no harness; its comments say `disabled`, `no agent type` and
    SETTINGS_PHASE_EMPTY. Covers F§11 test 11."""
    up(project)
    judge(project, fake_trello)
    review = card(project, fake_trello, "Review Agents")["id"]
    switch(fake_trello, review, "codex", False)
    judge(project, fake_trello)
    judge(project, fake_trello)
    expected = ("kankan: applied: `codex-gpt61sol-high` → disabled, from the next task; "
                + messages.SETTINGS_PHASE_EMPTY)
    assert kankan_comments(fake_trello, review, expected)
    assert "review: codex disabled" in boardsettings.effective_lines(project)
    assert "review: claude disabled" in boardsettings.effective_lines(project)

    duplicate = project.trello.create_checklist(review, "claude")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, review)
    assert kankan_comments(fake_trello, review, "still using no agent type")
    fake_trello.state["checklists"].pop(duplicate.id)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, review)
    assert kankan_comments(fake_trello, review, "fixed; still using no agent type")


@pytest.mark.parametrize("key,title,in_force", OPTIONAL)
def test_invalid_optional_card_without_a_type_says_no_teammate(project, fake_trello, key, title, in_force):
    """harness-enable T§4: on the optional cards the text without any type stays `no teammate`."""
    up(project)
    judge(project, fake_trello)
    card_id = card(project, fake_trello, title)["id"]
    project.trello.create_checklist(card_id, "claude")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, card_id)
    assert kankan_comments(fake_trello, card_id, "still using no teammate")
    assert in_force(project) == []


def test_missing_checklist_of_harness_without_a_type_is_valid(project, fake_trello):
    """harness-enable T§4: a phase card may lack the checklist of a harness with no type in force; construction adds
    it back disabled."""
    up(project)
    judge(project, fake_trello)
    review = card(project, fake_trello, "Review Agents")["id"]
    [claude] = checklists(fake_trello, review, "claude")
    fake_trello.state["checklists"].pop(claude["id"])
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, review)
    assert not kankan_comments(fake_trello, review, "missing checklist")
    settings_setup.ensure(project)
    assert names_of(fake_trello, review, "claude") == [("claude enabled", False)]


def test_stale_value_of_a_leaving_harness_is_ignored(project, fake_trello):
    """harness-enable T§4, T§7: before its card is converted, a harness `up` does not name is leaving: its stored type
    and old ticked checklist do not count, and the checklist becomes the unticked switch. Covers F§11 test 14."""
    up(project)
    judge(project, fake_trello)
    review = card(project, fake_trello, "Review Agents")["id"]
    state = boardsettings.load(project)
    state.switched.remove("review")
    state.settings.setdefault("review", {}).setdefault("value", {})["claude"] = "claude-opus55-high"
    boardsettings._save(project, state)
    replace_items(fake_trello, review, "claude", [("opus", True), ("55", True), ("high", True)])

    spec = boardsettings.specs(project, boardsettings.load(project), boardsettings.adapters_for(project))["review"]
    assert "claude" in spec.leaving
    assert boardconfig.in_force(boardsettings.load(project), spec)["claude"] is None
    assert [t.name for t in boardsettings.phase_types(project, "review")] == ["codex-gpt61sol-high"]
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, review)
    step(project)
    assert names_of(fake_trello, review, "claude") == [("claude enabled", False)]
    state = boardsettings.load(project)
    assert "review" in state.switched and "claude" not in state.settings["review"].get("value", {})


def test_up_without_arguments_and_keep_switches(project, fake_trello):
    """harness-enable F§5, F§11 test 7: `up` without arguments and `settings_setup.ensure` keep a harness enabled only
    on a card, a harness disabled there and a user's path."""
    up(project)
    judge(project, fake_trello)
    analysis = card(project, fake_trello, "Analysis Agents")["id"]
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, analysis, "codex", "codex-gpt61sol-high")
    judge(project, fake_trello)
    switch(fake_trello, impl, "codex", False)
    step(project)
    judge(project, fake_trello)
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    before_analysis = names_of(fake_trello, analysis, "codex")
    before_impl = names_of(fake_trello, impl, "codex")

    up(project, named=())
    settings_setup.ensure(project)
    assert names_of(fake_trello, analysis, "codex") == before_analysis
    assert names_of(fake_trello, impl, "codex") == before_impl
    assert ticked(fake_trello, impl, "claude") == ["claude-opus5-medium"]
    assert [t.name for t in boardsettings.phase_types(project, "analysis")] == [
        "claude-opus55-high", "codex-gpt61sol-high"]
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus5-medium"]


def test_up_phase_and_empty_optional_lists_set_switches(project, fake_trello):
    """harness-enable F§5, F§11 tests 8 and 9: a phase list disables the harnesses it leaves out only on its card;
    `teamreview=` unticks every teammate switch and a partner list ticks one and unticks the others."""
    up(project)
    judge(project, fake_trello)
    analysis = card(project, fake_trello, "Analysis Agents")["id"]
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, analysis, "codex", "codex-gpt61sol-high")
    judge(project, fake_trello)
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["analysis"] = [{"type": "claude-opus55-high", "max": 2}]
    reports = up(project, agents, named=("analysis",))
    assert names_of(fake_trello, analysis, "codex") == [("codex enabled", False)]
    assert ticked(fake_trello, analysis, "claude") == ["claude-opus55-high"]
    assert ticked(fake_trello, impl, "codex") == ["codex-gpt61sol-high"]  # another card is unchanged
    assert "Analysis Agents: disabled `codex`" in reports

    up_optional(project, "teamreview", ["codex-gpt61sol-high"], named=())
    up_optional(project, "teamreview", [], named=())
    team = card(project, fake_trello, TEAM)["id"]
    assert names_of(fake_trello, team, "claude") == [("claude enabled", False)]
    assert names_of(fake_trello, team, "codex") == [("codex enabled", False)]
    up_optional(project, "partners", ["claude-sonnet46-medium"], named=())
    partners = card(project, fake_trello, "Partner Agents")["id"]
    assert ticked(fake_trello, partners, "claude") == ["claude-sonnet46-medium"]
    assert names_of(fake_trello, partners, "codex") == [("codex enabled", False)]


def test_judged_only_after_ten_seconds_of_activity_age(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    assert effective_name(project, "impl", "claude") == ("claude-opus55-medium", "card")
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    boardsettings.refresh(project)  # the user's last change is less than 10 seconds old: not judged yet
    assert effective_name(project, "impl", "claude") == ("claude-opus55-medium", "card")
    assert not kankan_comments(fake_trello, impl, "applied")
    age(fake_trello, seconds=boardconfig.SETTLE_SECONDS + 1)
    boardsettings.refresh(project)
    assert effective_name(project, "impl", "claude") == ("claude-opus5-medium", "card")
    assert kankan_comments(fake_trello, impl, "applied")


def test_change_applies_from_next_card_comment(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    judge(project, fake_trello)
    [applied] = kankan_comments(fake_trello, impl, "applied")
    assert applied.startswith("kankan: applied: `claude-opus55-medium` → `claude-opus5-medium`, from the next task")
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus5-medium", "codex-gpt61sol-high"]
    assert not has_error(project, fake_trello, impl)
    # an invalid card (two ticks) keeps the last valid value, with `Error` and one comment
    tick(fake_trello, impl, "claude", "claude-opus55-medium")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    [invalid] = kankan_comments(fake_trello, impl, "two items ticked")
    assert invalid.startswith("kankan: claude: two items ticked among version options; still using `claude-opus5-medium`, `codex-gpt61sol-high`")
    assert invalid.count("@boardowner") == 1  # a setting card has no card members: the admins are mentioned
    assert effective_name(project, "impl", "claude") == ("claude-opus5-medium", "card")
    tick(fake_trello, impl, "claude", "claude-opus55-medium", False)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    assert kankan_comments(fake_trello, impl, "kankan: fixed; still using")


def _project_lock_free(project):
    """Whether another process can take the project lock now (``file_lock`` is reentrant within this one)."""
    import subprocess
    import sys
    code = ("import fcntl, os, sys\nfd = os.open(sys.argv[1], os.O_RDWR | os.O_CREAT)\n"
            "try:\n    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\nexcept BlockingIOError:\n    sys.exit(1)\n")
    return subprocess.run([sys.executable, "-c", code, str(project.paths.kankan_dir / "project.lock")]).returncode == 0


def test_feedback_written_outside_the_project_lock(project, fake_trello, monkeypatch):
    """Agents T§3.2: the `Error` label and the comment of an invalid card are written while the project lock is free,
    so a transition is never held up by the settings feedback."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    tick(fake_trello, impl, "claude", "claude-opus5-medium")
    seen = []
    trello = project.trello
    for name in ("add_label", "add_comment", "remove_label"):
        original = getattr(trello, name)

        def spy(*args, _original=original, _name=name, **kwargs):
            seen.append((_name, _project_lock_free(project)))
            return _original(*args, **kwargs)
        monkeypatch.setattr(trello, name, spy)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl) and kankan_comments(fake_trello, impl, "two items ticked")
    tick(fake_trello, impl, "claude", "claude-opus5-medium", False)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    assert {name for name, _ in seen} == {"add_label", "add_comment", "remove_label"}
    assert all(free for _, free in seen), seen


@pytest.mark.parametrize("form", ["two_ticks", "unknown_item", "missing", "duplicate", "unknown_harness"])
def test_every_invalid_form_sets_error_once(project, fake_trello, form):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    [claude] = checklists(fake_trello, impl, "claude")
    if form == "two_ticks":
        tick(fake_trello, impl, "claude", "claude-opus5-medium")
        problem = "claude: two items ticked"
    elif form == "unknown_item":
        item = next(i for i in claude["checkItems"] if i["state"] == "complete")
        item["name"] = "claude-opus99-medium"  # a full-type item: the checklist reads flat
        problem = "claude: `claude-opus99-medium` is not offered"
    elif form == "missing":
        del fake_trello.state["checklists"][claude["id"]]
        problem = "claude: missing checklist"
    elif form == "duplicate":
        project.trello.create_checklist(impl, "claude")
        problem = "claude: duplicate checklist"
    elif form == "unknown_harness":
        project.trello.create_checklist(impl, "gemini")
        problem = "unknown checklist `gemini`"
    for _ in range(3):
        judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    [comment] = kankan_comments(fake_trello, impl, problem)
    assert "still using `claude-opus55-medium`" in comment
    assert effective_name(project, "impl", "claude") == ("claude-opus55-medium", "card")
    errors = [r for _, r in fake_trello.requests if r.endswith("/idLabels")]
    assert len(errors) == 1  # the label was added once


def test_user_error_label_is_kept_when_the_card_is_fixed(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    fake_trello.user_label(impl, project.cfg.labels["error"])
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)


@pytest.mark.parametrize("key,title,in_force", OPTIONAL)
def test_optional_card_zero_or_one_tick_valid(project, fake_trello, key, title, in_force):
    up(project)
    judge(project, fake_trello)
    team = card(project, fake_trello, title)["id"]
    assert not has_error(project, fake_trello, team)
    assert in_force(project) == []
    tick(fake_trello, team, "codex", "codex-gpt61sol-high")
    judge(project, fake_trello)
    assert [t.name for t in in_force(project)] == ["codex-gpt61sol-high"]
    assert not has_error(project, fake_trello, team)
    tick(fake_trello, team, "claude", "claude-opus55-max")
    tick(fake_trello, team, "claude", "claude-opus55-high")
    judge(project, fake_trello)
    assert has_error(project, fake_trello, team)
    assert kankan_comments(fake_trello, team, "claude: two items ticked among effort options; still using `codex-gpt61sol-high`")
    assert [t.name for t in in_force(project)] == ["codex-gpt61sol-high"]


@pytest.mark.parametrize("key,title,in_force", OPTIONAL)
def test_omitting_optional_key_on_later_up_keeps_its_ticks(project, fake_trello, key, title, in_force):
    up_optional(project, key, ["codex-gpt61sol-high"])
    team = card(project, fake_trello, title)["id"]
    assert ticked(fake_trello, team, "codex") == ["codex-gpt61sol-high"]
    assert [t.name for t in in_force(project)] == ["codex-gpt61sol-high"]
    judge(project, fake_trello)
    up(project, named=("impl",))  # no `teamreview=` or `partners=`: the saved types stay
    assert ticked(fake_trello, team, "codex") == ["codex-gpt61sol-high"]
    judge(project, fake_trello)
    assert [t.name for t in in_force(project)] == ["codex-gpt61sol-high"]
    up_optional(project, key, ["claude-opus55-max"], named=())
    assert ticked(fake_trello, team, "codex") == [] and ticked(fake_trello, team, "claude") == ["claude-opus55-max"]
    assert [t.name for t in in_force(project)] == ["claude-opus55-max"]
    lines = []
    up_optional(project, key, [], named=(), say=lines.append, progress=lines.append)
    assert lines[0] == f"disabling claude on {title}..."
    assert lines[1:] == [f"{title}: disabled `claude`"]
    assert ticked(fake_trello, team, "claude") == []
    assert kankan_comments(fake_trello, team, "applied: `claude-opus55-max` → no teammate")
    judge(project, fake_trello)
    assert in_force(project) == []


def test_later_up_ticks_another_seed_and_the_same_seed_changes_nothing(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    up(project, named=())  # `kankan up` without arguments: the card is the source of truth
    assert ticked(fake_trello, impl, "claude") == ["claude-opus5-medium"]
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"][0]["type"] = "claude-opus48-medium"
    lines = []
    reports = up(project, agents, named=("impl",), say=lines.append, progress=lines.append)
    assert ticked(fake_trello, impl, "claude") == ["claude-opus48-medium"]
    assert effective_name(project, "impl", "claude") == ("claude-opus48-medium", "card")
    assert any("ticked `claude-opus48-medium`" in r for r in reports)
    assert lines == ["ticking claude-opus48-medium on Implementation Agents...", *reports]
    judge(project, fake_trello)
    assert kankan_comments(fake_trello, impl, "applied: `claude-opus5-medium` → `claude-opus48-medium`")
    lines = boardsettings.effective_lines(project)
    assert "impl: claude `claude-opus48-medium` (card)" in lines and "teamreview: claude none (card)" in lines


def test_up_announces_a_newly_configured_harness_before_ticking_its_checklist(project, fake_trello):
    """harness-enable F§2, F§5: the checklist already exists, disabled; `up` announces the seed before ticking it."""
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"].pop()
    up(project, agents)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", False)]
    lines = []

    def progress(line):
        assert names_of(fake_trello, impl, "codex") == [("codex enabled", False)]
        lines.append(line)

    up(project, AGENTS, named=("impl",), progress=progress)
    assert lines == ["ticking codex-gpt61sol-high on Implementation Agents..."]
    assert ticked(fake_trello, impl, "codex") == ["codex-gpt61sol-high"]


def test_ensure_creates_missing_card_with_only_the_existing_report(project, fake_trello):
    up(project)
    impl = card(project, fake_trello, IMPL)
    fake_trello.user_archive(impl["id"])
    lines = []
    assert settings_setup.ensure(project, say=lines.append) == lines
    assert len(lines) == 1 and lines[0].startswith("Implementation Agents: created with ")


def test_card_invalid_from_creation_leaves_the_seeds(project, fake_trello):
    up(project)
    impl = card(project, fake_trello, IMPL)["id"]
    tick(fake_trello, impl, "codex", "codex-gpt61sol-medium")
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    assert effective_name(project, "impl", "codex") == ("codex-gpt61sol-high", "card invalid: seed")


@pytest.mark.parametrize("key,title,in_force", OPTIONAL)
def test_invalid_optional_card_reports_seed_origin(project, fake_trello, key, title, in_force):
    up_optional(project, key, ["codex-gpt61sol-high"])
    team = card(project, fake_trello, title)["id"]
    tick(fake_trello, team, "codex", "codex-gpt61sol-medium")
    judge(project, fake_trello)
    assert has_error(project, fake_trello, team)
    assert f"{key}: codex `codex-gpt61sol-high` (card invalid: seed)" in boardsettings.effective_lines(project)


def test_effective_types_include_the_partners(project, fake_trello):
    """strong-weak T§2: the partners' types are in force for the model checks and printed by `up` and `doctor`."""
    up(project, teamreview=["codex-gpt61sol-high"], partners=["claude-haiku55-low"])
    names = [t.name for t in boardsettings.effective_types(project)]
    assert "claude-haiku55-low" in names and names.count("codex-gpt61sol-high") == 1
    lines = boardsettings.effective_lines(project)
    assert "partners: claude `claude-haiku55-low` (seed)" in lines and "partners: codex none (seed)" in lines


def test_every_function_naming_teamreview_covers_partners():
    """strong-weak T§2: every function that special-cases the `Team Review Agents` key also handles `Partner Agents`
    (it names ``PARTNERS`` or ``OPTIONAL_KEYS``), except the team review accessors that have a partner counterpart."""
    import ast
    import kankan
    counterparts = {"saved_teammates": "saved_partners", "teammates": "partners"}
    package = Path(kankan.__file__).parent
    missing = []
    for path in sorted(package.glob("*.py")):
        if path.name == "teamreview.py":
            continue
        tree = ast.parse(path.read_text())
        names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.FunctionDef):
                continue
            used = {child.id for child in ast.walk(node) if isinstance(child, ast.Name)} \
                | {child.attr for child in ast.walk(node) if isinstance(child, ast.Attribute)}
            if "TEAMREVIEW" not in used or used & {"PARTNERS", "OPTIONAL_KEYS"}:
                continue
            if counterparts.get(node.name) in names:
                continue
            missing.append(f"{path.name}:{node.name}")
    assert missing == []


def test_deleted_card_keeps_its_value_and_is_recreated_with_it(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    fake_trello.user_archive(impl)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "claude") == ("claude-opus5-medium", "card")
    settings_setup.ensure(project)
    assert ticked(fake_trello, card(project, fake_trello, IMPL)["id"], "claude") == ["claude-opus5-medium"]


# ---------------------------------------------------------------- withdrawn combinations (agents F§4.6, T§3.6)

def test_withdrawn_tick_reticks_value_in_force_before_delete(project, fake_trello, isolated_home):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-sonnet5-medium")
    judge(project, fake_trello)  # in force: sonnet 5
    choose(fake_trello, impl, "claude", "claude-opus55-medium")  # ticked, not judged yet
    override_models(isolated_home, "claude", {"claude-opus-5-5"})
    start = len(fake_trello.requests)
    reports = settings_setup.ensure(project)
    assert ticked(fake_trello, impl, "claude") == ["claude-sonnet5-medium"]
    [checklist] = checklists(fake_trello, impl, "claude")
    assert not [i for i in checklist["checkItems"] if i["name"].startswith("claude-opus55")]
    text = "kankan: claude: `claude-opus55-medium` is no longer offered; ticked `claude-sonnet5-medium`, the value in force"
    assert text in reports
    assert [c for c in fake_trello.card_comments(impl) if c.startswith(text)]
    requests = fake_trello.requests[start:]
    tick_at = next(i for i, (method, path) in enumerate(requests)
                   if method == "PUT" and path.startswith(f"/1/cards/{impl}/checkItem/"))
    delete_at = next(i for i, (method, path) in enumerate(requests)
                     if method == "DELETE" and path.startswith(f"/1/checklists/{checklist['id']}/checkItems/"))
    assert tick_at < delete_at
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)


def test_withdrawn_value_in_force_reticks_the_seed(project, fake_trello, isolated_home):
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"][0]["type"] = "claude-sonnet5-medium"
    up(project, agents)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    choose(fake_trello, impl, "claude", "claude-opus55-medium")
    judge(project, fake_trello)  # in force: opus 5.5, which is withdrawn next
    override_models(isolated_home, "claude", {"claude-opus-5-5"})
    reports = settings_setup.ensure(project)
    assert ticked(fake_trello, impl, "claude") == ["claude-sonnet5-medium"]
    assert any("ticked the seed `claude-sonnet5-medium`" in r for r in reports)


def test_catalog_hash_change_rejudges_at_once(project, fake_trello, isolated_home):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    boardsettings.refresh(project)
    assert not has_error(project, fake_trello, impl)
    override_models(isolated_home, "claude", {"claude-opus-5-5"})
    boardsettings.refresh(project)  # no card edit: the changed catalog alone makes the card judged again
    assert has_error(project, fake_trello, impl)
    assert kankan_comments(fake_trello, impl, "claude: `55` is not offered")  # the path's first withdrawn item
    # the withdrawn value in force (also the seed) no longer names a type: claude has no type in implementation, and
    # the dispatcher's reads do not raise
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["codex-gpt61sol-high"]


# ---------------------------------------------------------------- the `kankan` list (workflow T§4.4)

def test_unknown_and_duplicate_kankan_list_cards_get_error(project, fake_trello):
    up(project)
    kankan = project.cfg.lists["kankan"]
    unknown = fake_trello.add_card(kankan, "Cleanup ideas")
    first = fake_trello.add_card(kankan, "Alerts")
    second = fake_trello.add_card(kankan, "Alerts")
    login = fake_trello.add_card(kankan, "Login")
    instructions = fake_trello.add_card(kankan, "Instructions")
    blob = project.refs.write_blob({"schema": 2, "branch": "feature-x"})
    project.refs.create(integration_ref("feature-x"), blob)
    control = fake_trello.add_card(kankan, "Integration feature-x")
    stray = fake_trello.add_card(kankan, "Integration feature-y")
    for _ in range(2):
        judge(project, fake_trello)
    assert has_error(project, fake_trello, unknown["id"])
    [text] = fake_trello.card_comments(unknown["id"])
    assert text.startswith("kankan: unknown setting `Cleanup ideas`")
    assert f"`kankan:unknown-{unknown['id']}-{boardconfig.name_hash('Cleanup ideas')}`" in text
    for duplicate in (first, second):
        assert has_error(project, fake_trello, duplicate["id"])
        [text] = fake_trello.card_comments(duplicate["id"])
        assert f"`kankan:duplicate-{duplicate['id']}-{boardconfig.name_hash('Alerts')}`" in text
    for fine in (login, instructions, control):
        assert not has_error(project, fake_trello, fine["id"]) and not fake_trello.card_comments(fine["id"])
    assert has_error(project, fake_trello, stray["id"])
    # the duplicate archived: the remaining card is fine again
    fake_trello.user_archive(second["id"])
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, first["id"])


def test_setting_card_keeps_latest_ten_kankan_comments(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    for index in range(12):
        project.trello.add_comment(impl, f"kankan: old {index}", f"old-{index}")
    project.trello.add_comment(impl, "kankan: replacement", "retick-a-b-c")
    fake_trello.user_comment(impl, "a person's note `kankan:copied`")
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    texts = fake_trello.card_comments(impl)
    marked = [t for t in texts if t.startswith("kankan:") and "replacement" not in t]
    assert len(marked) == boardsettings.KEEP_COMMENTS
    assert any("applied" in t for t in marked)
    assert any("a person's note" in t for t in texts) and any("replacement" in t for t in texts)


def test_removed_harness_checklist_stays_disabled_while_a_holder_keeps_its_card(project, fake_trello):
    """harness-enable F§5, T§6: the checklist of a harness that `up` leaves out stays, disabled, holder or not."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    holder = "b" * 24
    record = Record(card=holder, short="bbbbbbbb", stage="impl", holder="impl-codex-1", held="active",
                    holder_type="codex-gpt61sol-high")
    project.refs.create(card_ref(holder), project.refs.write_blob(record.to_dict()))
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"] = agents["phases"]["impl"][:1]  # codex removed from implementation
    reports = up(project, agents, named=("impl",))
    assert f"{IMPL}: disabled `codex`" in reports
    assert names_of(fake_trello, impl, "codex") == [("codex enabled", False)]
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium"]
    assert project.refs.read(card_ref(holder)) is not None


# ------------------------------------------------------ a harness program not installed (harness-enable T§8)

def only_claude_on_path(agent_path, tmp_path, monkeypatch):
    """Put a directory with `claude` alone on PATH, so `codex` is not installed for `record_installed`."""
    bindir = tmp_path / "only-claude-bin"
    bindir.mkdir()
    (bindir / "claude").symlink_to(agent_path / "claude")
    (bindir / "git").symlink_to(shutil.which("git"))  # judgements read the project's refs
    monkeypatch.setenv("PATH", str(bindir))


def missing_codex_comments(fake, card_id):
    text = messages.SETTINGS_NOT_INSTALLED.format(type="codex-gpt61sol-high", harness="codex", program="codex")
    return kankan_comments(fake, card_id, text)


def test_record_installed_marks_missing_program_once_and_recovers(project, fake_trello, agent_path, tmp_path,
                                                                  monkeypatch):
    """harness-enable T§8, F§11 test 13: with KANKAN_SKIP_PREFLIGHT unset and no `codex` on PATH the cards with a
    Codex type in force get Error and one comment; an unrelated change and later judgements keep it, and the program's
    return removes it."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    review = card(project, fake_trello, "Review Agents")["id"]
    original_path = os.environ["PATH"]
    only_claude_on_path(agent_path, tmp_path, monkeypatch)
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")

    boardsettings.record_installed(project)
    boardsettings.record_installed(project)
    for card_id in (impl, review):
        assert has_error(project, fake_trello, card_id)
        assert len(missing_codex_comments(fake_trello, card_id)) == 1
    analysis = card(project, fake_trello, "Analysis Agents")["id"]
    assert not has_error(project, fake_trello, analysis)  # Codex is disabled there: no type in force

    choose(fake_trello, impl, "claude", "claude-opus5-medium")  # unrelated to the missing program
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    assert len(missing_codex_comments(fake_trello, impl)) == 1
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)

    monkeypatch.setenv("PATH", original_path)
    boardsettings.record_installed(project)
    assert not has_error(project, fake_trello, impl)
    assert not has_error(project, fake_trello, review)


def test_record_installed_error_is_removed_when_the_harness_is_disabled(project, fake_trello, agent_path, tmp_path,
                                                                        monkeypatch):
    """harness-enable T§8, F§11 test 13: unticking the switch of the harness whose program is missing ends the cause;
    the next installation check removes the Error it set."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    only_claude_on_path(agent_path, tmp_path, monkeypatch)
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    boardsettings.record_installed(project)
    assert has_error(project, fake_trello, impl)

    switch(fake_trello, impl, "codex", False)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)  # an unrelated judgement does not remove the recorded cause by itself
    boardsettings.record_installed(project)
    assert not has_error(project, fake_trello, impl)
    assert boardsettings.load(project).cards[impl].get("missing") == {}


def test_record_installed_error_follows_another_type_of_the_missing_harness(project, fake_trello, agent_path,
                                                                            tmp_path, monkeypatch):
    """harness-enable F§4: the Error is removed only when the harness gets a usable type; another type of the same
    missing program is not usable, so the cause follows the type in force instead of disappearing."""
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    only_claude_on_path(agent_path, tmp_path, monkeypatch)
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    boardsettings.record_installed(project)
    assert missing_codex_comments(fake_trello, impl)

    choose(fake_trello, impl, "codex", "codex-gpt61terra-medium")
    judge(project, fake_trello)
    judge(project, fake_trello)
    boardsettings.record_installed(project)
    assert has_error(project, fake_trello, impl)
    assert kankan_comments(
        fake_trello, impl,
        messages.SETTINGS_NOT_INSTALLED.format(type="codex-gpt61terra-medium", harness="codex", program="codex"))


# ---------------------------------------------------------------- model checks (agents F§4.5, T§3.6)

def test_run_checks_reports_each_type_before_the_next_is_tried(project, monkeypatch):
    """Doctor-output F§5 test 2: with several types needing a check, each is reported before the next is tried; a
    type whose check is not due is reported too, in its place, and the returned statuses equal the reported ones."""
    up(project)
    adapters = boardsettings.adapters_for(project)
    checked_type = parse_type("claude-opus55-medium", adapters)  # its cached result makes its check not due
    version = boardsettings._observe_version(adapters["claude"])
    boardsettings._run_check(adapters["claude"], checked_type, version)
    reported, tried = [], []
    monkeypatch.setattr(boardsettings, "_run_check", lambda adapter, agent_type, version, **kwargs:
                        tried.append((agent_type.name, [name for name, _status in reported])))
    statuses = boardsettings.run_checks(project, checked=lambda name, status: reported.append((name, status)))
    high, medium = "claude-opus55-high", "claude-opus55-medium"
    codex, sonnet = "codex-gpt61sol-high", "claude-sonnet5-medium"
    assert tried == [(high, []), (codex, [high, medium]), (sonnet, [high, medium, codex])]
    assert reported == [(high, "needed"), (medium, "ok"), (codex, "needed"), (sonnet, "needed")]
    assert list(statuses.items()) == reported

# Claude Code 2.1.348's answer to an unknown model (docs/adapter-notes.md)
REJECTED_MODEL = ("There's an issue with the selected model (claude-opus-5-5). It may not exist or you may not have "
                  "access to it. Run --model to pick a different model.")


def scenario(tmp_path, monkeypatch, **claude):
    """The fake `claude` answers the model check and `--version` as ``claude`` says (probe_exit, probe_message,
    probe_sleep, version); the test configuration's stand-in commands are replaced by the fake harness."""
    path = tmp_path / "probe-scenario.json"
    path.write_text(json.dumps({"claude": claude}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(path))
    write_user_adapters(Path.home(), {"claude": {
        "version_command": ["claude", "--version"],
        "model_check": ["claude", "-p", "--model", "{model}", "--effort", "{effort}", "Reply OK"]}})


def test_credential_echoed_by_a_rejected_check_never_reaches_the_cache_or_the_board(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """The shared sandbox of kankan.modelcheck: every string value of a credential file linked into the check's
    home is redacted, also one the harness echoes alone (not matched by the generic token patterns)."""
    token = "eyJhbGciOiJSUzI1NiJ9.c2lnbmVkLWlk.dG9rZW4tc2ln"
    account = "acct-7f3e2a9c41"
    credentials = tmp_path / "harness-home"
    credentials.mkdir()
    (credentials / "auth.json").write_text(json.dumps({"tokens": {"id_token": token, "account_id": account}}))
    monkeypatch.setenv("KK_TEST_HARNESS_HOME", str(credentials))
    up(project)
    judge(project, fake_trello)
    # a recognized rejection (claude-model-checks T§1) that echoes the credentials
    scenario(tmp_path, monkeypatch, probe_exit=1, probe_message=(
        f"There's an issue with the selected model (claude-opus-5-5) for account {account} id {token}."))
    write_user_adapters(isolated_home, {"claude": {
        "model_check_home": {"env": "KK_TEST_HARNESS_HOME", "files": ["auth.json"]}}})
    statuses = boardsettings.run_checks(project)
    assert statuses["claude-opus55-medium"] == "rejected"
    cache = boardsettings.check_cache_path().read_text()
    assert "[redacted]" in cache and token not in cache and account not in cache
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    [rejected] = kankan_comments(fake_trello, impl, "rejected")
    assert "[redacted]" in rejected
    everything = json.dumps(fake_trello.state)
    assert token not in everything and account not in everything


def test_rejected_check_sets_error_and_not_verified(project, fake_trello, agent_path, tmp_path, monkeypatch,
                                                     isolated_home):
    up(project)
    judge(project, fake_trello)
    impl = card(project, fake_trello, IMPL)["id"]
    opus = parse_type("claude-opus55-medium", boardsettings.adapters_for(project))
    assert boardsettings.check_status(project, opus) == "needed"
    scenario(tmp_path, monkeypatch, probe_exit=1, probe_message=REJECTED_MODEL)
    statuses = boardsettings.run_checks(project)
    assert statuses["claude-opus55-medium"] == "rejected" and statuses["codex-gpt61sol-high"] == "ok"
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    [rejected] = kankan_comments(fake_trello, impl, "rejected")
    assert f"claude rejected `claude-opus55-medium`: {REJECTED_MODEL}" in rejected
    analysis = card(project, fake_trello, "Analysis Agents")["id"]
    assert has_error(project, fake_trello, analysis)  # opus 5.5 high was rejected too
    # a check that does not finish: `timeout` (not verified, no `Error`), retried after the retry interval
    write_user_adapters(isolated_home, {"claude": {"model_check_timeout_seconds": 0.3,
                                                   "model_check_retry_seconds": 3600}})
    scenario(tmp_path, monkeypatch, probe_sleep=5)
    choose(fake_trello, analysis, "claude", "claude-opus5-high")
    judge(project, fake_trello)
    high = parse_type("claude-opus5-high", boardsettings.adapters_for(project))
    boardsettings.run_needed_checks(project).join(timeout=30)
    assert boardsettings.check_status(project, high) == "timeout"
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, analysis)
    scenario(tmp_path, monkeypatch)
    boardsettings.run_checks(project)
    assert boardsettings.check_status(project, high) == "timeout"  # not due yet
    write_user_adapters(isolated_home, {"claude": {"model_check_timeout_seconds": 90}})
    path = boardsettings.check_cache_path()
    data = json.loads(path.read_text())
    for entry in data["results"].values():
        if "retry_at" in entry:
            entry["retry_at"] = time.time() - 1
    path.write_text(json.dumps(data))
    boardsettings.run_checks(project)
    assert boardsettings.check_status(project, high) == "ok"
    # another tick clears the rejection; the new type needs its own check
    choose(fake_trello, impl, "claude", "claude-opus5-medium")
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    assert boardsettings.check_status(project, parse_type("claude-opus5-medium", boardsettings.adapters_for(project))) == "needed"


def test_model_checks_cached_under_v2_dir_and_isolated_from_v1(project, fake_trello, agent_path, tmp_path, monkeypatch,
                                                              isolated_home):
    old = isolated_home / ".cache" / "kankan" / "model-checks.json"
    old.parent.mkdir(parents=True)
    old.write_text('{"results": {}, "versions": {}}')
    up(project)
    scenario(tmp_path, monkeypatch)
    boardsettings.run_needed_checks(project).join(timeout=30)
    cache = isolated_home / ".cache" / "kankan" / "v2" / "model-checks.json"
    assert boardsettings.check_cache_path() == cache and cache.exists()
    assert old.read_text() == '{"results": {}, "versions": {}}'
    assert not (isolated_home / ".cache" / "kankan" / "model-check-locks").exists()
    adapters = boardsettings.adapters_for(project)
    opus = parse_type("claude-opus55-medium", adapters)
    assert boardsettings.check_status(project, opus) == "ok"
    data = json.loads(cache.read_text())
    [entry] = [e for e in data["results"].values() if e["model"] == "claude-opus-5-5" and e["effort"] == "medium"]
    assert entry["status"] == "ok" and entry["harness"] == "claude" and entry["version"] == "fake-v1" and entry["at"]
    # unknown keys are ignored on read and kept
    data["future"] = {"x": 1}
    for value in data["results"].values():
        value["extra"] = "later"
    cache.write_text(json.dumps(data))
    assert boardsettings.check_status(project, opus) == "ok"
    # another `model_check` template: the cached result no longer applies
    template = list(adapters["claude"].model_check) + ["--verbose"]
    write_user_adapters(isolated_home, {"claude": {"model_check": template}})
    assert boardsettings.check_status(project, opus) == "needed"
    boardsettings.run_checks(project)
    assert boardsettings.check_status(project, opus) == "ok"
    assert json.loads(cache.read_text())["future"] == {"x": 1}
    # a new harness version needs a new check
    monkeypatch.setattr(boardsettings, "VERSION_TTL", 0)
    scenario(tmp_path, monkeypatch, version="fake-v2")
    boardsettings._observe_version(boardsettings.adapters_for(project)["claude"])
    assert boardsettings.check_status(project, opus) == "needed"


def test_global_commands_card_is_reserved_and_duplicates_get_error(project, fake_trello):
    up(project)
    list_id = project.cfg.lists["kankan"]
    first = fake_trello.add_card(list_id, "Global Commands")
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, first["id"])
    assert not fake_trello.card_comments(first["id"])
    second = fake_trello.add_card(list_id, "Global Commands")
    judge(project, fake_trello)
    for duplicate in (first, second):
        assert has_error(project, fake_trello, duplicate["id"])
        assert any("duplicate" in text for text in fake_trello.card_comments(duplicate["id"]))


@pytest.mark.parametrize("add", [False, True])
def test_a_settings_poll_gives_card_members_to_alerts_only_and_retries_a_failure(project, fake_trello, add):
    write_settings(project.paths.repo, {"add_card_members": add})
    up(project)
    list_id = project.cfg.lists["kankan"]
    alerts = fake_trello.add_card(list_id, messages.ALERTS_TITLE)
    others = [fake_trello.add_card(list_id, title)["id"] for title in ("Instructions", "Global Commands")]
    others += [c["id"] for c in fake_trello.state["cards"].values()
               if c["idList"] == list_id and c["id"] not in others and c["id"] != alerts["id"]]
    state = boardsettings.load(project)
    state.members_done = list(others)  # recorded by an earlier version
    boardsettings._save(project, state)
    fake_trello.inject("POST", rf"/1/cards/{alerts['id']}/idMembers", "404", times=1)
    judge(project, fake_trello)
    assert fake_trello.state["cards"][alerts["id"]]["idMembers"] == []
    assert boardsettings.load(project).members_done == []
    judge(project, fake_trello)
    assert fake_trello.state["cards"][alerts["id"]]["idMembers"] == [fake_trello.owner["id"]]
    assert boardsettings.load(project).members_done == [alerts["id"]]
    assert all(fake_trello.state["cards"][card_id]["idMembers"] == [] for card_id in others)
