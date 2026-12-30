"""Antigravity's optional harness and catalog on the setting cards."""
import json

import pytest

from kankan import adapters, boardconfig, boardsettings, settings_setup
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.model_catalog import parse_type
from tests.helpers import bind_project, enable_agy
from tests.test_devin_board import AGENTS, items, setting_card, up, with_phase
from tests.test_settingtree_board import step, user_tick


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


def test_absent_agy_has_no_checklist_and_cannot_be_selected(project, fake_trello):
    assert "agy" not in adapters.adapter_types(project.main_checkout)
    up(project, AGENTS)
    settings_setup.ensure(project)
    for title in ("Analysis Agents", "Team Review Agents", "Partner Agents"):
        assert items(fake_trello, setting_card(project, fake_trello, title)["id"], "agy") is None
    with pytest.raises(KankanError) as error:
        parse_type("agy-geminihelium-low", boardsettings.adapters_for(project))
    assert error.value.status == Status.CONFIG_ERROR
    assert error.value.message == "the agy harness is not installed"


def test_unread_agy_catalog_refuses_a_type(project, agent_path):
    enable_agy(agent_path, catalog=None)
    with pytest.raises(KankanError) as error:
        parse_type("agy-geminihelium-low", boardsettings.adapters_for(project))
    assert error.value.status == Status.CONFIG_ERROR
    assert "catalog has not been read" in error.value.message


def test_installed_agy_has_disabled_switch_and_seeded_choice(project, fake_trello, agent_path):
    enable_agy(agent_path)
    up(project, AGENTS)
    for title in ("Analysis Agents", "Team Review Agents", "Partner Agents"):
        assert items(fake_trello, setting_card(project, fake_trello, title)["id"], "agy") == [
            ("agy enabled", False)]
    up(project, with_phase("analysis", "agy-geminihelium-low"))
    analysis = setting_card(project, fake_trello, "Analysis Agents")["id"]
    choices = items(fake_trello, analysis, "agy")
    assert choices[0] == ("agy enabled", True)
    assert ("noversion", True) in choices
    selected = parse_type("agy-geminihelium-low", boardsettings.adapters_for(project))
    assert selected.model == "gemini-helium-low"


def test_catalog_arrival_adds_choices_to_enabled_card(project, fake_trello, agent_path, tmp_path, monkeypatch):
    from kankan import model_catalog

    enable_agy(agent_path, catalog=None)
    up(project, AGENTS)
    analysis = setting_card(project, fake_trello, "Analysis Agents")["id"]
    user_tick(fake_trello, analysis, "agy", "agy enabled")
    step(project)
    assert items(fake_trello, analysis, "agy") == [("agy enabled", True)]
    scenario = tmp_path / "catalog.json"
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    scenario.write_text(json.dumps({"agy": {"catalog_fail": True}}))
    failed = model_catalog.refresh(project.main_checkout, "agy", force=True)
    assert not failed["models"] and model_catalog.cached("agy") is None
    scenario.write_text("{}")
    found = model_catalog.refresh(project.main_checkout, "agy", force=True)
    assert found["source"] == "command" and found["models"]
    assert settings_setup.sync_catalog(project, "agy")
    assert len(items(fake_trello, analysis, "agy")) > 1


def test_phase_seed_uses_its_catalog_model(project, agent_path):
    enable_agy(agent_path)
    config = json.loads(json.dumps(AGENTS))
    config["phases"]["analysis"].append({"type": "agy-gemini4hydrogen-high", "max": 1})
    project.cfg.agents = config
    save_config(project.paths, project.cfg)
    settings_setup.apply_seeds(project, config, None, named=boardconfig.PHASES)
    selected = parse_type("agy-gemini4hydrogen-high", boardsettings.adapters_for(project))
    assert selected.model == "gemini-4-hydrogen-high"


def test_free_catalog_choice_tree_on_implementation_card(project, fake_trello, agent_path, tmp_path, monkeypatch):
    from tests.test_phase_settings import judge

    fixture = tmp_path / "free.tsv"
    fixture.write_text("".join(
        f"gemini-{model}-{effort}\tGemini {model} {effort}\n"
        for model in ("helium", "4-hydrogen")
        for effort in ("xhigh", "high", "medium", "low")))
    enable_agy(agent_path, catalog=str(fixture))
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    up(project, AGENTS)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    user_tick(fake_trello, impl, "agy", "agy enabled")
    step(project)
    assert items(fake_trello, impl, "agy")[1:] == [("4", False), ("noversion", False)]
    user_tick(fake_trello, impl, "agy", "4")
    step(project)
    assert [name for name, _ in items(fake_trello, impl, "agy")][-4:] == ["xhigh", "high", "medium", "low"]
    user_tick(fake_trello, impl, "agy", "medium")
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["impl"]["value"]["agy"] == "agy-gemini4hydrogen-medium"
    assert any("applied: disabled → `agy-gemini4hydrogen-medium`" in c
               for c in fake_trello.card_comments(impl))


def test_catalog_addition_and_withdrawal_updates_choice_tree(project, fake_trello, agent_path, tmp_path, monkeypatch):
    from kankan import model_catalog

    fixture = tmp_path / "catalog.tsv"
    fixture.write_text("gemini-4-hydrogen-medium\tHydrogen\n")
    enable_agy(agent_path, catalog=None)
    scenario = tmp_path / "catalog.json"
    scenario.write_text(json.dumps({"agy": {"agy_catalog": str(fixture)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    assert model_catalog.refresh(project.main_checkout, "agy", force=True)["source"] == "command"
    up(project, AGENTS)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    user_tick(fake_trello, impl, "agy", "agy enabled")
    step(project)
    fixture.write_text("gemini-4-hydrogen-medium\tHydrogen\ngemini-4-neon-high\tNeon\n"
                       "claude-opus-5-5-high\tOpus\n")
    assert model_catalog.refresh(project.main_checkout, "agy", force=True)["source"] == "command"
    assert settings_setup.sync_catalog(project, "agy")
    tree = boardsettings.specs(project, boardsettings.load(project),
                               boardsettings.adapters_for(project))["impl"].tree("agy")
    assert set(tree.options(()).values) == {"gemini", "opus"}
    assert set(tree.options((("family", "gemini"),)).values) == {"hydrogen", "neon"}
    fixture.write_text("gemini-4-neon-high\tNeon\nclaude-opus-5-5-high\tOpus\n")
    assert model_catalog.refresh(project.main_checkout, "agy", force=True)["source"] == "command"
    assert settings_setup.sync_catalog(project, "agy")
    with pytest.raises(KankanError):
        parse_type("agy-gemini4hydrogen-medium", boardsettings.adapters_for(project))


def test_review_prefers_a_different_maker_for_agy_implementers(project, fake_trello, agent_path):
    from tests.test_choose_type import card
    from tests.test_devin_catalog_refresh import pick

    enable_agy(agent_path)
    loaded = boardsettings.adapters_for(project)
    types = lambda name: parse_type(name, loaded)
    claude, codex = "claude-opus55-medium", "codex-gpt61sol-high"
    gemini, opus = "agy-geminihelium-low", "agy-opus55-high"
    room = {("review", name): 2 for name in ("agy", "claude", "codex")}
    labelled = card(project, fake_trello, "review", labels=[f"impl: {opus}"])
    assert pick(project, types, labelled, {"review": [claude, codex]}, maxima=room) == codex
    labelled = card(project, fake_trello, "review", labels=[f"impl: {gemini}"])
    assert pick(project, types, labelled, {"review": [gemini, claude]}, maxima=room) == claude


def test_agy_allowance_and_global_commands(project, fake_trello, agent_path, monkeypatch):
    from kankan import globalcommands, usage
    from kankan.boardreader import LIVE
    from tests.test_choose_type import card, usage_choose

    enable_agy(agent_path)
    name = "agy-geminihelium-high"
    up(project, with_phase("impl", name))
    adapter = adapters.load_adapter(project.main_checkout, "agy")
    windows = usage.read(adapter)
    assert windows["short"] is None and windows["week"]["used"] == 25
    assert windows["week"]["resets_at"] is not None
    usage._store(usage.cache_key(adapter), {**windows, "at": usage._now()})
    [agy] = [entry for entry in usage.status_entries(project) if entry["harness"] == "agy"]
    assert agy["week"]["left"] == 75
    assert agy["week"]["resets_at"]
    globalcommands.run(project, project.board.snapshot(LIVE))
    card_id = setting_card(project, fake_trello, "Global Commands")["id"]
    checklists = [c for c in fake_trello.state["checklists"].values() if c["idCard"] == card_id]
    names = [item["name"] for checklist in checklists for item in checklist["checkItems"]]
    assert "pause agy" in names
    assert any(item.startswith("pause agy until week reset") for item in names)
    assert any(item.startswith("reserve agy usage above") for item in names)

    windows["week"]["used"] = 100
    usage._store(usage.cache_key(adapter), {**windows, "at": usage._now()})
    loaded = boardsettings.adapters_for(project)
    waiting = card(project, fake_trello)
    exhausted = usage.view(project).allowances
    assert exhausted["agy"].used_up()
    choice = usage_choose(project, lambda name: parse_type(name, loaded), waiting, exhausted, [name])
    assert choice != name
    assert "allowance used up" in choice


def test_agy_model_check_uses_private_home_and_version_key(agent_path, tmp_path, monkeypatch):
    import os
    from pathlib import Path
    from kankan.modelcheck import check_sandbox

    enable_agy(agent_path)
    home = Path(os.environ["HOME"])
    credentials = home / ".gemini/antigravity-cli/antigravity-oauth-token-unified"
    credentials.parent.mkdir(parents=True, exist_ok=True)
    credentials.write_text('{"access_token":"fake-token"}')
    calls, homes = tmp_path / "calls", tmp_path / "homes"
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"probe_calls": str(calls), "probe_homes": str(homes)}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    adapter = adapters.load_adapter(None, "agy")
    model = parse_type("agy-geminihelium-low", {"agy": adapter})
    (home / "GEMINI.md").write_text("private instruction")
    sandbox = check_sandbox(adapter.model_check_home)
    try:
        private = Path(sandbox.env["HOME"])
        assert (private / credentials.relative_to(home)).is_symlink()
        assert not (private / "GEMINI.md").exists()
    finally:
        sandbox.cleanup()
    assert boardsettings._check_key(adapter, "v1", model) != boardsettings._check_key(adapter, "v2", model)
    for version in ("v1", "v2"):
        result = boardsettings._run_check(adapter, model, version, force=True, login_entry=None)
        assert result is not None and result["status"] == "ok"
    assert len(calls.read_text().splitlines()) == 2
    assert all(path != str(home) for path in homes.read_text().splitlines())


def test_saved_agy_selection_follows_alias_and_invalid_alias_is_isolated(
        project, fake_trello, agent_path, isolated_home, monkeypatch):
    from tests.test_phase_settings import judge

    enable_agy(agent_path)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    original, renamed = "agy-gemini4hydrogen-medium", "agy-hydrogen-medium"
    up(project, with_phase("impl", original))
    judge(project, fake_trello)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    path = items(fake_trello, impl, "agy")
    config = isolated_home / ".config" / "kankan" / "agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(config.read_text()) if config.exists() else {}
    names = {"gemini-4-hydrogen-medium": {"name": "hydrogen"}}
    data["agy"] = {"names": names}
    config.write_text(json.dumps(data))
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["impl"]["value"]["agy"] == renamed
    assert renamed in [entry["type"] for entry in project.cfg.agents["phases"]["impl"]]
    assert items(fake_trello, impl, "agy") == path
    assert any(f"agy: `{original}` renamed `{renamed}`" in c for c in fake_trello.card_comments(impl))
    names["gemini-helium-medium"] = {"name": "hydrogen"}
    config.write_text(json.dumps(data))
    loaded = boardsettings.adapters_for(project)
    assert "agy" not in loaded and "claude" in loaded
    with pytest.raises(KankanError) as error:
        parse_type(renamed, loaded)
    assert error.value.status == Status.CONFIG_ERROR
