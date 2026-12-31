"""Antigravity's optional harness and catalog on the setting cards."""
import json
from pathlib import Path

import pytest

from kankan import adapters, boardconfig, boardsettings, messages, model_catalog, settings_setup
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.model_catalog import parse_type
from tests.helpers import bind_project, enable_agy
from tests.test_devin_board import AGENTS, has_error, items, setting_card, up, with_phase
from tests.test_phase_settings import judge
from tests.test_settingtree_board import step, user_tick

GEMINI_ONLY = "tests/fixtures/models/agy-gemini-models.tsv"
TITLES = [boardconfig.TITLES[key] for key in boardconfig.KEYS]
OPUS = "agy3p-opus55-high"
NO_MODELS = "the agy3p harness is not available: Antigravity offers no Claude or GPT model to this account"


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
    assert set(tree.offered) == {"agy-gemini4hydrogen-medium", "agy-gemini4neon-high"}
    third = boardsettings.specs(project, boardsettings.load(project),
                                boardsettings.adapters_for(project))["impl"].tree("agy3p")
    assert set(third.offered) == {OPUS}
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
    gemini, opus = "agy-geminihelium-low", OPUS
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
    windows["groups"]["gemini"]["week"]["used"] = 100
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


# ---------------------------------------------------------------------- agy-quota-groups F§8


def old_agy(isolated_home, on=True):
    """Before the split, Antigravity was one harness with every model: ``agy`` takes the Claude family too."""
    config = isolated_home / ".config" / "kankan" / "agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    data = json.loads(config.read_text()) if config.exists() else {}
    if on:
        data["agy"] = {"model_families": ["gemini", "gemma", "orchestrator", "claude"]}
    else:
        data.pop("agy", None)
    config.write_text(json.dumps(data))


def offered(project, key, harness):
    spec = boardsettings.specs(project, boardsettings.load(project), boardsettings.adapters_for(project))[key]
    return spec.harnesses[harness]


def checklist_order(fake, card_id):
    found = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id]
    return [c["name"] for c in sorted(found, key=lambda c: c["pos"])]


def test_agy3p_checklists_are_added_after_agy_when_the_account_gets_its_models(project, fake_trello, agent_path):
    """F§8 test 1: the checklists `kankan doctor` or the next `kankan up` add, and what each harness offers."""
    enable_agy(agent_path, catalog=GEMINI_ONLY)
    up(project, AGENTS)
    for title in TITLES:
        assert items(fake_trello, setting_card(project, fake_trello, title)["id"], "agy3p") is None
    enable_agy(agent_path)
    settings_setup.ensure(project)
    for title in TITLES:
        card_id = setting_card(project, fake_trello, title)["id"]
        assert items(fake_trello, card_id, "agy3p") == [("agy3p enabled", False)]
        order = checklist_order(fake_trello, card_id)
        assert order.index("agy3p") > order.index("agy")
    for key in boardconfig.KEYS:
        assert offered(project, key, "agy")
        assert not [name for name in offered(project, key, "agy") if "opus" in name or "sonnet" in name]
        assert set(offered(project, key, "agy3p")) == {OPUS, "agy3p-sonnet55-medium"}


@pytest.mark.parametrize("configured", [[OPUS], [OPUS, "agy-geminihelium-low"]], ids=["only", "ahead of agy"])
def test_a_new_phase_card_has_the_agy3p_checklist_after_the_one_of_agy(project, fake_trello, agent_path, configured):
    """F§3: whatever the order in which the phase names the two harnesses."""
    enable_agy(agent_path)
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"] = [{"type": name, "max": 1} for name in configured]
    up(project, agents)
    order = checklist_order(fake_trello, setting_card(project, fake_trello, "Implementation Agents")["id"])
    assert order.index("agy3p") == order.index("agy") + 1


def test_an_agy_checklist_added_later_goes_above_the_one_of_agy3p(project, fake_trello, agent_path, isolated_home):
    """F§3: an invalid Gemini name leaves only `agy` out; once it is corrected, its checklist is not the last."""
    enable_agy(agent_path)
    config = isolated_home / ".config" / "kankan" / "agents.json"
    valid = config.read_text()
    data = json.loads(valid)
    data.setdefault("agy", {})["names"] = {"gemini-helium-low": {"name": "Not Valid"}}
    config.write_text(json.dumps(data))
    up(project, AGENTS)
    cards = [setting_card(project, fake_trello, title)["id"] for title in TITLES]
    before = [checklist_order(fake_trello, card_id) for card_id in cards]
    assert all("agy3p" in order and "agy" not in order for order in before)
    config.write_text(valid)
    settings_setup.ensure(project)
    for card_id, order in zip(cards, before):
        at = order.index("agy3p")
        assert checklist_order(fake_trello, card_id) == [*order[:at], "agy", *order[at:]]
        assert items(fake_trello, card_id, "agy") == [("agy enabled", False)]


def test_an_account_with_gemini_only_never_mentions_agy3p(
        project, fake_trello, agent_path, tmp_path, monkeypatch):
    """F§8 test 2, first half."""
    from kankan import doctor, globalcommands, normalize
    from kankan.boardreader import LIVE

    scenario = tmp_path / "gemini.json"  # what `agy models` answers when `kankan doctor` reads it again
    scenario.write_text(json.dumps({"agy": {"agy_catalog": str(Path(GEMINI_ONLY).resolve())}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    enable_agy(agent_path, catalog=GEMINI_ONLY)
    up(project, AGENTS)
    settings_setup.ensure(project)
    globalcommands.run(project, project.board.snapshot(LIVE))
    checks = []
    doctor.check_harnesses(project.main_checkout, None, checks.append)
    doctor.online_checks(project, True, checks.append)
    assert any(check.name == "harness:agy" for check in checks)
    assert not [check for check in checks if "agy3p" in f"{check.name} {check.detail} {check.action}"]
    assert not [item for item in normalize.offered_items(project) if "agy3p" in item]
    assert not [c for c in fake_trello.state["checklists"].values()
                if c["name"] == "agy3p" or any("agy3p" in item["name"] for item in c["checkItems"])]
    with pytest.raises(KankanError) as refused:
        parse_type(OPUS, boardsettings.adapters_for(project))
    assert (refused.value.status, refused.value.message) == (Status.CONFIG_ERROR, NO_MODELS)


def test_agy3p_models_that_disappear_flag_the_setting_card_until_they_return(
        project, fake_trello, agent_path, monkeypatch):
    """F§8 test 2, second half, and F§3 "When its models disappear later"."""
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    up(project, with_phase("impl", OPUS))
    judge(project, fake_trello)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    boardsettings.record_installed(project)
    assert not has_error(project, fake_trello, impl)
    enable_agy(agent_path, catalog=GEMINI_ONLY)
    boardsettings.record_installed(project)
    boardsettings.record_installed(project)
    assert has_error(project, fake_trello, impl)
    text = messages.SETTINGS_NO_MODELS.format(type=OPUS, harness="agy3p")
    assert text == ("kankan: `agy3p-opus55-high` cannot run: Antigravity offers no Claude or GPT model to this "
                    "account; untick `agy3p enabled` or wait until it does")
    assert len([c for c in fake_trello.card_comments(impl) if c.startswith(text)]) == 1
    enable_agy(agent_path)
    boardsettings.record_installed(project)
    assert not has_error(project, fake_trello, impl)


def test_agy3p_reports_nothing_before_the_first_reading_and_names_a_missing_program(
        project, fake_trello, agent_path, monkeypatch):
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    up(project, with_phase("impl", OPUS))
    judge(project, fake_trello)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    model_catalog.cache_path("agy").unlink()
    boardsettings.record_installed(project)
    assert not has_error(project, fake_trello, impl)
    (agent_path / "agy").unlink()
    boardsettings.record_installed(project)
    assert has_error(project, fake_trello, impl)
    text = messages.SETTINGS_NOT_INSTALLED.format(type=OPUS, harness="agy3p", program="agy")
    assert len([c for c in fake_trello.card_comments(impl) if c.startswith(text)]) == 1


def test_both_antigravity_harnesses_implement_at_the_same_time(project, fake_trello, agent_path, monkeypatch):
    """F§8 test 3."""
    from kankan import dispatcher
    from tests.test_choose_type import card

    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"] = [{"type": "agy-geminihelium-medium", "max": 1}, {"type": OPUS, "max": 1}]
    up(project, agents)
    judge(project, fake_trello)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    for harness in ("agy", "agy3p"):
        assert items(fake_trello, impl, harness)[0] == (f"{harness} enabled", True)
    card(project, fake_trello)
    card(project, fake_trello)
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert sorted(started) == ["impl-agy-1", "impl-agy3p-1"]


def test_global_commands_pause_and_reserve_each_antigravity_harness(project, fake_trello, agent_path):
    """F§8 test 6."""
    from kankan import globalcommands, reserve
    from kankan.boardreader import LIVE
    from kankan.usage import UsageView
    from tests.test_choose_type import NOW, allow, card, choose

    gemini = "agy-geminihelium-high"
    enable_agy(agent_path)
    up(project, with_phase("impl", gemini, OPUS))

    def run():
        globalcommands.run(project, project.board.snapshot(LIVE))

    def commands():
        card_id = setting_card(project, fake_trello, "Global Commands")["id"]
        return {item["name"]: (card_id, item["id"])
                for c in fake_trello.state["checklists"].values() if c["idCard"] == card_id
                for item in c["checkItems"]}

    def tick(prefix, on=True):
        [name] = [name for name in commands() if name == prefix or name.startswith(prefix + " ")]
        fake_trello.user_tick_check_item(*commands()[name], on)
        run()

    run()
    names = commands()
    for harness in ("agy", "agy3p"):
        assert f"pause {harness}" in names
        assert any(name.startswith(f"reserve {harness} usage above ") for name in names)
    loaded = boardsettings.adapters_for(project)
    types = lambda name: parse_type(name, loaded)
    waiting = card(project, fake_trello)
    both = {"impl": [gemini, OPUS]}
    room = {("impl", "agy"): 1, ("impl", "agy3p"): 1}
    tick("pause agy")
    paused = globalcommands.paused(project)
    assert "agy" in paused and "agy3p" not in paused
    assert choose(project, types, waiting, phase_types=both, maxima=room, paused=paused) == OPUS
    tick("pause agy", on=False)
    tick("reserve agy3p usage above")
    allowances = {harness: allow(10, 4, 10) for harness in ("agy", "agy3p")}
    assert set(reserve.in_force(project, UsageView(NOW, allowances, frozenset()))) == {"agy3p"}


def test_a_type_of_the_other_antigravity_harness_is_refused_by_name(project, agent_path):
    enable_agy(agent_path)
    loaded = boardsettings.adapters_for(project)
    for text, new in (("agy-opus55-high", OPUS), ("agy3p-geminihelium-low", "agy-geminihelium-low")):
        with pytest.raises(KankanError) as refused:
            parse_type(text, loaded)
        assert refused.value.status == Status.USAGE_ERROR
        assert f"`{new}`" in refused.value.message
        moved = model_catalog.moved_type(text, loaded)
        assert moved is not None and moved.name == new
    assert model_catalog.moved_type("agy-opus55-high", {"agy": loaded["agy"]}) is None
    assert model_catalog.moved_type("claude-opus55-high", loaded) is None
    assert model_catalog.moved_type("agy-nothing1-low", loaded) is None


MOVED = ("kankan: agy: `agy-opus55-high` is now `agy3p-opus55-high`; to use it, tick `agy3p enabled` and choose it "
         "on the `agy3p` checklist")


@pytest.mark.parametrize("judged_first", [False, True])  # True: the dispatcher's and `kankan up`'s order
@pytest.mark.parametrize("named_by_up", ["agy-opus55-high", "agy-geminihelium-low"])
def test_a_claude_type_in_force_under_agy_moves_with_one_comment(
        project, fake_trello, agent_path, isolated_home, monkeypatch, named_by_up, judged_first):
    """F§8 test 9 and F§7: `agy-opus55-high` in force on `Review Agents`, chosen by `kankan up` or on the card."""
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    old_agy(isolated_home)
    up(project, with_phase("review", "agy-opus55-high"))
    judge(project, fake_trello)
    review = setting_card(project, fake_trello, "Review Agents")["id"]
    assert boardsettings.load(project).settings["review"]["value"]["agy"] == "agy-opus55-high"
    if named_by_up != "agy-opus55-high":  # `kankan up` named a Gemini type, the user then chose Opus on the card
        project.cfg.agents = with_phase("review", named_by_up)
        save_config(project.paths, project.cfg)
    old_agy(isolated_home, on=False)

    if judged_first:
        judge(project, fake_trello)
        assert not has_error(project, fake_trello, review)
    for _ in range(2):
        assert settings_setup.sync_catalog(project, "agy")
        judge(project, fake_trello)

    comments = fake_trello.card_comments(review)
    assert len([c for c in comments if c.startswith(MOVED + "\n")]) == 1
    assert not [c for c in comments if "no longer offered" in c or "not offered" in c]
    assert not has_error(project, fake_trello, review)
    ticked = [name for name, on in items(fake_trello, review, "agy") if on]
    in_force = [t.name for t in boardsettings.phase_types(project, "review") if t.harness == "agy"]
    assert items(fake_trello, review, "agy")[0] == ("agy enabled", True)
    if named_by_up == "agy-opus55-high":
        assert ticked == ["agy enabled"] and not in_force  # the first choice to make
    else:
        assert in_force == [named_by_up]
    with pytest.raises(KankanError) as refused:
        parse_type("agy-opus55-high", boardsettings.adapters_for(project))
    assert f"`{OPUS}`" in refused.value.message


@pytest.mark.parametrize("named_by_up", ["agy-opus55-high", "agy-geminihelium-low"])
@pytest.mark.parametrize("failure", ["comment", "write"])
def test_moved_type_sync_retries_after_failure(
        project, fake_trello, agent_path, isolated_home, monkeypatch, named_by_up, failure):
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    old_agy(isolated_home)
    up(project, with_phase("review", "agy-opus55-high"))
    judge(project, fake_trello)
    review = setting_card(project, fake_trello, "Review Agents")["id"]
    if named_by_up != "agy-opus55-high":
        project.cfg.agents = with_phase("review", named_by_up)
        save_config(project.paths, project.cfg)
    old_agy(isolated_home, on=False)

    comment_once = project.trello.comment_once
    apply_tree_ops = boardsettings.apply_tree_ops
    failed = False

    def comment(card_id, text, op_id):
        nonlocal failed
        if failure == "comment" and card_id == review and not failed:
            failed = True
            raise RuntimeError("comment failed")
        return comment_once(card_id, text, op_id)

    def write(project, card_id, checklist_id, ops):
        nonlocal failed
        if failure == "write" and card_id == review and ops and not failed:
            failed = True
            raise RuntimeError("write failed")
        return apply_tree_ops(project, card_id, checklist_id, ops)

    with monkeypatch.context() as patch:
        patch.setattr(project.trello, "comment_once", comment)
        patch.setattr(boardsettings, "apply_tree_ops", write)
        with pytest.raises(RuntimeError, match=f"{failure} failed"):
            settings_setup.sync_catalog(project, "agy")
        assert failed
        assert settings_setup.sync_catalog(project, "agy")

    judge(project, fake_trello)
    comments = fake_trello.card_comments(review)
    assert len([c for c in comments if c.startswith(MOVED + "\n")]) == 1
    assert not [c for c in comments if "no longer offered" in c or "not offered" in c]
    assert not has_error(project, fake_trello, review)
    ticked = [name for name, on in items(fake_trello, review, "agy") if on]
    in_force = [t.name for t in boardsettings.phase_types(project, "review") if t.harness == "agy"]
    assert items(fake_trello, review, "agy")[0] == ("agy enabled", True)
    if named_by_up == "agy-opus55-high":
        assert ticked == ["agy enabled"] and not in_force
    else:
        assert in_force == [named_by_up]


@pytest.mark.parametrize("exhausted, available", [("agy", "agy3p"), ("agy3p", "agy")])
def test_exhausted_antigravity_group_leaves_the_other_available(project, fake_trello, agent_path, exhausted, available):
    """agy-quota-groups F§8 test 4: selection and the waiting reason are independent."""
    from datetime import datetime
    from tests.test_choose_type import NOW, allow, card, usage_choose

    enable_agy(agent_path)
    gemini = "agy-geminihelium-high"
    names = {"agy": gemini, "agy3p": OPUS}
    up(project, with_phase("impl", gemini, OPUS))
    loaded = boardsettings.adapters_for(project)
    types = lambda name: parse_type(name, loaded)
    waiting = card(project, fake_trello)
    allowances = {exhausted: allow(0, 3, 50), available: allow(75, 4, 80)}
    assert usage_choose(project, types, waiting, allowances, [gemini, OPUS]) == names[available]
    reset = datetime.fromtimestamp(NOW + 3 * 3600).strftime("%Y-%m-%d %H:%M")
    assert usage_choose(project, types, waiting, allowances, [names[exhausted]]) == (
        f"{exhausted} allowance used up, resets {reset}")


def override(isolated_home, data):
    config = isolated_home / ".config" / "kankan" / "agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps(data))


def test_agy3p_with_its_own_missing_command_is_reported_as_not_installed(
        project, fake_trello, agent_path, isolated_home, monkeypatch):
    """F§3: the program is missing, not the models, also when only the command of `agy3p` was changed."""
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_agy(agent_path)
    up(project, with_phase("impl", OPUS))
    judge(project, fake_trello)
    impl = setting_card(project, fake_trello, "Implementation Agents")["id"]
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    command = adapters.load_adapter(None, "agy3p").command
    override(isolated_home, {"agy3p": {"command": ["agy-of-nobody", *command[1:]]}})
    boardsettings.record_installed(project)
    comments = fake_trello.card_comments(impl)
    text = messages.SETTINGS_NOT_INSTALLED.format(type=OPUS, harness="agy3p", program="agy-of-nobody")
    assert len([c for c in comments if c.startswith(text)]) == 1
    assert not [c for c in comments if "offers no Claude or GPT model" in c]


@pytest.mark.parametrize("changed", ["agy", "agy3p"])
@pytest.mark.parametrize("families", ["gemini", [123], ["Gemini"]])
def test_an_invalid_family_list_neither_shows_nor_hides_agy3p(agent_path, isolated_home, families, changed):
    """T§2: the shipped list says whether `agy3p` is known, and the error is the one of the list."""
    enable_agy(agent_path, catalog=GEMINI_ONLY)
    override(isolated_home, {changed: {"model_families": families}})
    assert "agy3p" not in adapters.adapter_types(None)
    enable_agy(agent_path)
    assert "agy3p" in adapters.adapter_types(None) and adapters.absent_reason(None, "agy3p") is None
    with pytest.raises(KankanError, match="model_families must be a list"):
        adapters.load_adapter(None, "agy3p")


@pytest.mark.parametrize("harness", ["agy", "agy3p"])
def test_an_invalid_name_does_not_stop_the_skills(project, agent_path, isolated_home, monkeypatch, capsys, harness):
    """T§2: the skills belong to the program, so they need no model names."""
    from kankan import cli, doctor

    enable_agy(agent_path)
    override(isolated_home, {harness: {"names": "not a list"}})
    with pytest.raises(KankanError):
        adapters.load_adapter(project.main_checkout, harness)
    monkeypatch.chdir(project.main_checkout)
    assert cli.main(["skill", "install"]) == 0
    assert doctor.check_skills(project.main_checkout, False).status == doctor.OK


def test_up_refuses_the_old_name_and_gives_the_new_one(project, agent_path, monkeypatch, capsys):
    """F§8 test 9."""
    from kankan import cli

    enable_agy(agent_path)
    monkeypatch.chdir(project.main_checkout)
    assert cli.main(["up", "--json", "claude-opus55-medium", "review=agy-opus55-high:1"]) != 0
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "usage_error" and f"`{OPUS}`" in result["message"]
