"""The Devin harness on the setting cards (devin-harness T§5 renames, T§6 catalog changes, T§8 free models; F§12 tests
4, 6, 10): a rename of a type in force, a type refused once its model stops being free, the path of a model that
changes cost, and the free marks of `kankan up`."""

import json
import threading
import time
from pathlib import Path

import pytest

from kankan import agents_up, boardsettings, devin_catalog, dispatcher, messages, model_catalog, settings_setup, settingtree
from kankan.adapters import load_adapter
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.model_catalog import parse_type
from tests.helpers import DEVIN_FIXTURE, DEVIN_FULL_FIXTURE, bind_project, enable_devin
from tests.test_phase_settings import (IMPL, card, checklists, effective_name, has_error, judge, kankan_comments, up,
                                       write_user_adapters)
from tests.test_settingtree_board import step, user_tick

ROOT = Path(__file__).resolve().parent.parent
FREE = "devin-swe21-medium"
FUSION = "devin-fopus55swe21medium-medium"
FUSION_UID = "fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium"
SWE = "swe-2-1-medium"
DEVIN_IMPL = {"phases": {"impl": [{"type": "claude-opus55-medium", "max": 1}, {"type": FREE, "max": 1}]}}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, agent_path):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_devin(agent_path)
    return project


def save_catalog(fixture, edit=None):
    """Save the catalog of ``fixture`` as the one kankan read last, after ``edit(models)`` changed its models (UID ->
    catalog entry: ``cost_tier``, ``label``…), or dropped some with ``edit`` returning the UIDs to remove."""
    data = json.loads((ROOT / fixture).read_text())
    gone: set[str] = set()
    for family in data["families"]:
        for variant in family["variants"]:
            if edit is not None:
                gone |= set(edit(variant) or ())
        family["variants"] = [v for v in family["variants"] if v["model_uid"] not in gone]
    models, skipped = devin_catalog.parse(data)
    model_catalog._save("devin", {"version": "fake-v1", "source": "command", "models": models,
                                  "observed_at": time.time_ns(), "protocol": "devin-json",
                                  "skipped": [list(item) for item in skipped], "ok_at": time.time_ns()})


def set_cost(uid, tier, fixture=DEVIN_FIXTURE):
    def edit(variant):
        if variant["model_uid"] == uid:
            variant["cost_tier"] = tier
    save_catalog(fixture, edit)


def change_cost(project, uid, tier, fixture=DEVIN_FIXTURE):
    """The daily reading finds ``uid`` at cost ``tier``: the catalog is saved and the checklists follow it, as the
    dispatcher's `catalog_refresh` does after a reading that changes the models."""
    set_cost(uid, tier, fixture)
    assert settings_setup.sync_catalog(project, "devin")


def remove(uid, fixture=DEVIN_FIXTURE):
    save_catalog(fixture, lambda variant: [uid] if variant["model_uid"] == uid else [])


def devin_agents(*types):
    return {"phases": {"impl": [{"type": name, "max": 1} for name in types]}}


def impl_card(project, fake):
    return card(project, fake, IMPL)["id"]


# ---------------------------------------------------------------- the Devin list: renames (F§12 test 4)

def test_a_given_name_renames_the_type_in_force_once(project, fake_trello):
    up(project, devin_agents(FUSION), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    assert effective_name(project, "impl", "devin") == (FUSION, "card")
    items = [i["name"] for c in checklists(fake_trello, impl, "devin") for i in c["checkItems"]]
    home = Path.home()
    write_user_adapters(home, {"devin": {"names": {FUSION_UID: {"name": "fopus55swe21"}}}})
    judge(project, fake_trello)
    judge(project, fake_trello)
    new = "devin-fopus55swe21-medium"
    assert effective_name(project, "impl", "devin")[0] == new
    assert project.reload_config().agents["phases"]["impl"][0]["type"] == new
    text = messages.SETTINGS_RENAMED.format(harness="devin", old=FUSION, new=new)
    assert len(kankan_comments(fake_trello, impl, text)) == 1
    assert [i["name"] for c in checklists(fake_trello, impl, "devin") for i in c["checkItems"]] == items
    assert not kankan_comments(fake_trello, impl, "applied")


def test_an_invalid_name_stops_devin_and_nothing_else(project, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {FUSION_UID: {"name": "Bad-Name"}}}})
    with pytest.raises(KankanError) as error:
        load_adapter(git_repo, "devin")
    assert error.value.status == Status.CONFIG_ERROR
    assert load_adapter(git_repo, "claude") and load_adapter(git_repo, "codex")


# ---------------------------------------------------------------- free models (F§12 test 10)

def refused(project, type_name=FREE):
    return boardsettings.cost_refused(project, "impl", parse_type(type_name, boardsettings.adapters_for(project)))


def test_a_type_chosen_while_free_is_refused_once_paid_and_accepted_by_up(project, fake_trello):
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    assert not refused(project) and not has_error(project, fake_trello, impl)
    change_cost(project, SWE, "High cost")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert refused(project)
    assert has_error(project, fake_trello, impl)
    text = messages.SETTINGS_NO_LONGER_FREE.format(harness="devin", type=FREE)
    assert len(kankan_comments(fake_trello, impl, text)) == 1
    # the dispatcher's context knows it: the harness takes no new card there, and says why
    new_card = fake_trello.add_card(project.cfg.lists["impl"], "A task")
    snapshot = project.board.snapshot(dispatcher.LIVE)
    ctx = dispatcher.context(project, snapshot)
    assert ctx.cost_refused("impl", parse_type(FREE, boardsettings.adapters_for(project)))
    assert dispatcher.choose_type(snapshot.cards[new_card["id"]], "impl", ctx) == dispatcher.NO_LONGER_FREE
    # `kankan up impl=devin-swe21-medium` accepts the cost
    wanted = agents_up.parse_wanted([f"impl={FREE}:1"])
    types, teamreview, partners = agents_up.validate(wanted, boardsettings.adapters_for(project))
    accepted = agents_up._accept_costs(project, types, teamreview, partners)
    assert accepted == [f"impl={FREE}"]
    judge(project, fake_trello)
    assert not refused(project)
    assert not has_error(project, fake_trello, impl)
    assert kankan_comments(fake_trello, impl, messages.SETTINGS_COST_ACCEPTED.format(type=FREE))
    report = {"agents": project.cfg.agents, "dispatcher_started": False, "started": [], "given_up_cleared": [],
              "cost_accepted": accepted, "free": []}
    assert f"cost accepted: impl={FREE}" in agents_up.up_text(report)


def test_a_model_free_again_ends_the_refusal(project, fake_trello):
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    change_cost(project, SWE, "High cost")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert refused(project) and has_error(project, fake_trello, impl)
    change_cost(project, SWE, "Free")
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert not refused(project)
    assert not has_error(project, fake_trello, impl)


def test_a_type_chosen_while_paid_is_never_refused(project, fake_trello):
    set_cost(SWE, "High cost")
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "devin")[0] == FREE
    assert not refused(project)
    assert not has_error(project, fake_trello, impl_card(project, fake_trello))


# ---------------------------------------------------------------- catalog changes (T§6, F§12 test 6)

# F§12 test 6 lists `medium` too, but under paid/single/swe/21/standard the catalog has no other effort, so the level
# is chosen automatically and not shown (setting-tree F§2): the path ends at `standard`
PAID_PATH = ["paid", "single", "swe", "21", "standard"]


def read_devin(project, fake, card_id):
    """What the `devin` checklist of the card holds, read with the card's own tree (``spec.tree``)."""
    state = boardsettings.load(project)
    spec = boardsettings.specs(project, state, boardsettings.adapters_for(project))["impl"]
    [checklist] = checklists(fake, card_id, "devin")
    return settingtree.read(spec.tree("devin"), [(i["name"], i["state"] == "complete", i["pos"])
                                                 for i in checklist["checkItems"]], "devin", False)


def ticked_items(fake, card_id):
    """The ticked items below the switch."""
    [checklist] = checklists(fake, card_id, "devin")
    return [i["name"] for i in sorted(checklist["checkItems"], key=lambda i: i["pos"])
            if i["state"] == "complete" and i["name"] != settingtree.switch("devin")]


def test_a_model_that_changes_cost_moves_to_its_new_path(project, fake_trello):
    save_catalog(DEVIN_FULL_FIXTURE)
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    assert ticked_items(fake_trello, impl) == ["free", "21", "medium"]
    change_cost(project, SWE, "High cost", DEVIN_FULL_FIXTURE)
    assert ticked_items(fake_trello, impl) == PAID_PATH
    read = read_devin(project, fake_trello, impl)
    assert (read.kind, read.type) == ("complete", FREE)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "devin")[0] == FREE


def test_a_moved_path_is_written_without_a_comment(project, fake_trello):
    save_catalog(DEVIN_FULL_FIXTURE)
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    comments = len(fake_trello.card_comments(impl))
    change_cost(project, SWE, "High cost", DEVIN_FULL_FIXTURE)
    assert len(fake_trello.card_comments(impl)) == comments


def test_a_model_gone_from_the_catalog_is_withdrawn(project, fake_trello):
    up(project, devin_agents(FUSION), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    assert read_devin(project, fake_trello, impl).type == FUSION
    # the saved seed is another type: it stands in for the withdrawn value in force
    project.cfg.agents = devin_agents(FREE)
    save_config(project.paths, project.cfg)
    remove(FUSION_UID)
    assert settings_setup.sync_catalog(project, "devin")
    assert read_devin(project, fake_trello, impl).type == FREE
    assert kankan_comments(fake_trello, impl, "no longer offered")


def test_a_withdrawn_type_without_a_seed_reopens_the_first_level(project, fake_trello):
    """harness-enable T§6: Devin enabled only on the card has seed None; when its type is withdrawn the checklist
    shows the ticked switch with the first level, and no seed is invented."""
    up(project, devin_agents("claude-opus55-medium"), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    user_tick(fake_trello, impl, "devin", "devin enabled")
    step(project)
    for name in ("free", "21", "medium"):
        user_tick(fake_trello, impl, "devin", name)
        step(project)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert effective_name(project, "impl", "devin") == (FREE, "card")

    remove(SWE)
    assert settings_setup.sync_catalog(project, "devin")
    read = read_devin(project, fake_trello, impl)
    assert read.kind == "empty"
    assert read.layout[:1] == (("devin enabled", True),)
    assert {name for name, ticked in read.layout[1:] if not ticked} == {"free", "paid"}
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    assert [t.name for t in boardsettings.phase_types(project, "impl")] == ["claude-opus55-medium"]
    with pytest.raises(KankanError):
        boardsettings.effective(project, "impl", "devin")


def test_the_sync_does_nothing_while_the_construction_lock_is_held(project, fake_trello):
    save_catalog(DEVIN_FULL_FIXTURE)
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    set_cost(SWE, "High cost", DEVIN_FULL_FIXTURE)
    held, release, result = threading.Event(), threading.Event(), []

    def hold():
        with settings_setup.construction_lock(project):
            held.set()
            release.wait(10)

    thread = threading.Thread(target=hold)
    thread.start()
    try:
        assert held.wait(10)
        before = json.dumps(fake_trello.state["checklists"], sort_keys=True)
        result.append(settings_setup.sync_catalog(project, "devin"))
        assert json.dumps(fake_trello.state["checklists"], sort_keys=True) == before
    finally:
        release.set()
        thread.join()
    assert result == [False]
    assert ticked_items(fake_trello, impl) == ["free", "21", "medium"]


def test_an_invalid_devin_list_leaves_the_other_harnesses_working(project, agent_path):
    """devin-harness F§4 "Errors": the Devin harness stops with its config_error; Claude and Codex go on."""
    write_user_adapters(Path.home(), {"devin": {"names": {FUSION_UID: {"name": "Bad-Name"}}}})
    adapters = boardsettings.adapters_for(project)
    assert "devin" not in adapters and {"claude", "codex"} <= set(adapters)
    assert parse_type("claude-opus55-medium", adapters).harness == "claude"
    with pytest.raises(KankanError) as error:
        parse_type(FREE, adapters)
    assert error.value.status == Status.CONFIG_ERROR and FUSION_UID in error.value.message


def test_a_level_that_appears_keeps_the_type_in_force_complete(project, fake_trello):
    """devin-harness T§6 rule 1: a free lightning model makes the speed level visible under `free`, `21`: the path
    kankan applied is rewritten to the complete one, without a comment."""
    save_catalog(DEVIN_FULL_FIXTURE)
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    assert ticked_items(fake_trello, impl) == ["free", "21", "medium"]
    comments = len(fake_trello.card_comments(impl))
    change_cost(project, "swe-2-1-medium-lightning", "Free", DEVIN_FULL_FIXTURE)
    assert ticked_items(fake_trello, impl) == ["free", "21", "standard", "medium"]
    assert read_devin(project, fake_trello, impl).type == FREE
    assert len(fake_trello.card_comments(impl)) == comments
    judge(project, fake_trello)
    assert effective_name(project, "impl", "devin")[0] == FREE


def test_a_paid_catalog_refuses_before_the_setting_card_is_judged(project, fake_trello):
    """Review 1 point 1: the background reading publishes a catalog where the model is paid; until the next judgement
    records the refusal, the dispatcher, team review and partners still refuse the type from the cached catalog."""
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    impl = impl_card(project, fake_trello)
    set_cost(SWE, "High cost")  # read, not yet judged
    assert refused(project)
    assert not has_error(project, fake_trello, impl)
    new_card = fake_trello.add_card(project.cfg.lists["impl"], "A task")
    snapshot = project.board.snapshot(dispatcher.LIVE)
    ctx = dispatcher.context(project, snapshot)
    assert dispatcher.choose_type(snapshot.cards[new_card["id"]], "impl", ctx) == dispatcher.NO_LONGER_FREE
    # `kankan up` accepts the cost also before the judgement
    wanted = agents_up.parse_wanted([f"impl={FREE}:1"])
    types, teamreview, partners = agents_up.validate(wanted, boardsettings.adapters_for(project))
    assert agents_up._accept_costs(project, types, teamreview, partners) == [f"impl={FREE}"]
    assert not refused(project)
    assert settings_setup.sync_catalog(project, "devin")  # the checklists follow the reading, as catalog_refresh does
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert not refused(project) and not has_error(project, fake_trello, impl)


def test_a_type_chosen_while_paid_is_never_refused_by_the_catalog(project, fake_trello):
    set_cost(SWE, "High cost")
    up(project, devin_agents(FREE), named=("impl",))
    judge(project, fake_trello)
    assert not refused(project)
