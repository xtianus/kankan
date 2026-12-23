"""The Devin harness on the board (devin-harness F§12 tests 1, 2, 3 and 5): an optional harness, its catalog read
or not, and its choice trees on the setting cards, with the fake `devin` of ``tests.helpers.enable_devin``."""
import json

import pytest

from kankan import adapters, boardconfig, boardsettings, doctor, messages, settings_setup, settingtree
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.model_catalog import parse_type
from tests.helpers import DEVIN_FULL_FIXTURE, bind_project, enable_devin
from tests.test_phase_settings import judge
from tests.test_settingtree_board import step, user_tick

AGENTS = {"phases": {
    "analysis": [{"type": "claude-opus55-high", "max": 1}],
    "impl": [{"type": "claude-opus55-medium", "max": 1}],
    "review": [{"type": "codex-gpt61sol-high", "max": 1}],
    "integration": [{"type": "claude-sonnet5-medium", "max": 1}]}}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


def up(project, agents):
    cfg = json.loads(json.dumps(agents))
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    return settings_setup.apply_seeds(project, cfg, None, named=boardconfig.PHASES)


def with_phase(phase, *types):
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"][phase] = agents["phases"][phase] + [{"type": name, "max": 1} for name in types]
    return agents


def setting_card(project, fake, title):
    [found] = [c for c in fake.state["cards"].values()
               if c["idList"] == project.cfg.lists["kankan"] and c["name"] == title and not c["closed"]]
    return found


def items(fake, card_id, harness):
    """The (name, ticked) items of the card's ``harness`` checklist in position order; None without one."""
    found = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == harness]
    if not found:
        return None
    return [(i["name"], i["state"] == "complete") for i in sorted(found[0]["checkItems"], key=lambda i: i["pos"])]


def has_error(project, fake, card_id):
    return project.cfg.labels["error"] in fake.state["cards"][card_id]["idLabels"]


def test_without_devin_nothing_changes_and_its_types_are_refused(project, fake_trello):
    """F§12 test 1: on a machine without `devin` the board has no Devin checklist and a Devin type is refused."""
    assert "devin" not in adapters.adapter_types(project.main_checkout)
    assert "devin" in adapters.adapter_types(project.main_checkout, installed_only=False)
    up(project, AGENTS)
    settings_setup.ensure(project)
    for title in ("Team Review Agents", "Partner Agents", "Analysis Agents"):
        assert items(fake_trello, setting_card(project, fake_trello, title)["id"], "devin") is None
    harness_checks = []
    doctor.check_harnesses(project.main_checkout, None, harness_checks.append)
    assert not [c for c in harness_checks if "devin" in c.name]
    with pytest.raises(KankanError) as refused:
        parse_type("devin-swe21-high", boardsettings.adapters_for(project))
    assert refused.value.status == Status.CONFIG_ERROR
    assert refused.value.message == "the devin harness is not installed"


def test_an_unread_catalog_offers_no_devin_type(project, agent_path):
    """F§12 test 5, second sentence: Devin installed but its catalog never read."""
    enable_devin(agent_path, catalog=None)
    with pytest.raises(KankanError) as refused:
        parse_type("devin-swe21-high", boardsettings.adapters_for(project))
    assert refused.value.status == Status.CONFIG_ERROR
    assert refused.value.message == "devin's catalog has not been read yet"


def test_enabled_devin_before_and_after_its_first_catalog(project, fake_trello, agent_path):
    """harness-enable F§4, T§6: a ticked `devin enabled` stays alone while no catalog was read; the first catalog
    adds the first level under it, unticked."""
    enable_devin(agent_path, catalog=None)
    up(project, AGENTS)
    analysis = setting_card(project, fake_trello, "Analysis Agents")["id"]
    user_tick(fake_trello, analysis, "devin", "devin enabled")
    step(project)
    assert items(fake_trello, analysis, "devin") == [("devin enabled", True)]
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, analysis)

    enable_devin(agent_path)  # the first catalog is read
    assert settings_setup.sync_catalog(project, "devin")
    assert items(fake_trello, analysis, "devin") == [
        ("devin enabled", True), ("free", False), ("paid", False)]


def test_absent_devin_with_a_type_in_force_is_judged_by_its_switch_alone(project, fake_trello, agent_path):
    """harness-enable T§4: an absent harness is never a structural problem; while its switch stays ticked its type in
    force remains, an unticked switch chooses None, and a missing checklist is valid."""
    enable_devin(agent_path)
    up(project, with_phase("analysis", "devin-swe21-medium"))
    judge(project, fake_trello)
    analysis_card = setting_card(project, fake_trello, "Analysis Agents")
    analysis = analysis_card["id"]
    (agent_path / "devin").unlink()
    assert "devin" not in adapters.adapter_types(project.main_checkout)
    assert "devin" in adapters.adapter_types(project.main_checkout, installed_only=False)

    judge(project, fake_trello)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, analysis)
    assert boardsettings.load(project).settings["analysis"]["value"]["devin"] == "devin-swe21-medium"
    user_tick(fake_trello, analysis, "devin", "devin enabled", False)
    judge(project, fake_trello)
    judge(project, fake_trello)
    assert boardsettings.load(project).settings["analysis"]["value"]["devin"] is None
    [checklist] = [c for c in fake_trello.state["checklists"].values()
                   if c["idCard"] == analysis and c["name"] == "devin"]
    fake_trello.state["checklists"].pop(checklist["id"])
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, analysis)


def test_record_installed_marks_an_absent_devin_with_a_type_in_force(project, fake_trello, agent_path, monkeypatch):
    """harness-enable T§8: with KANKAN_SKIP_PREFLIGHT unset, an absent Devin that still has a type in force is missing
    its program: the card gets one Error comment, not one per check."""
    enable_devin(agent_path)
    up(project, with_phase("analysis", "devin-swe21-medium"))
    judge(project, fake_trello)
    analysis = setting_card(project, fake_trello, "Analysis Agents")["id"]
    (agent_path / "devin").unlink()
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT")
    boardsettings.record_installed(project)
    boardsettings.record_installed(project)
    assert has_error(project, fake_trello, analysis)
    text = messages.SETTINGS_NOT_INSTALLED.format(type="devin-swe21-medium", harness="devin", program="devin")
    assert len([c for c in fake_trello.card_comments(analysis) if c.startswith(text)]) == 1


def test_installed_devin_gets_its_checklists_and_a_free_path(project, fake_trello, agent_path):
    """F§12 test 2 with harness-enable F§2: the optional cards get a disabled `devin` checklist; a phase that
    `up` does not name Devin for gets it disabled too, and one that `up` assigns to Devin gets the complete path of its seed; the claim names the catalog's model."""
    enable_devin(agent_path)
    up(project, AGENTS)
    for title in ("Team Review Agents", "Partner Agents"):
        assert items(fake_trello, setting_card(project, fake_trello, title)["id"], "devin") == [
            ("devin enabled", False)]
    assert items(fake_trello, setting_card(project, fake_trello, "Analysis Agents")["id"], "devin") == [
        ("devin enabled", False)]
    up(project, with_phase("analysis", "devin-swe21-medium"))
    analysis = setting_card(project, fake_trello, "Analysis Agents")
    assert items(fake_trello, analysis["id"], "devin") == [
        ("devin enabled", True), ("free", True), ("21", True), ("medium", True)]
    assert "devin" in analysis["desc"] and messages.SETTINGS_HELP_DEVIN in analysis["desc"]
    agent_type = parse_type("devin-swe21-medium", boardsettings.adapters_for(project))
    assert (agent_type.model, agent_type.display) == ("swe-2-1-medium", "SWE-2.1 Medium")


def test_a_fusion_path_and_a_single_path_on_the_implementation_card(project, fake_trello, agent_path):
    """F§12 test 3 on the tree of the whole catalog: the fusion path completes the fusion type, the single path the
    single one, and a single path never shows a sidekick level."""
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    up(project, with_phase("impl", "devin-swe21-medium"))
    state = boardsettings.load(project)
    spec = boardsettings.specs(project, state, boardsettings.adapters_for(project))["impl"]
    tree = spec.tree("devin")
    fusion = ("paid", "fusion", "opus", "55", "standard", "medium", "+swe21medium")
    single = ("paid", "single", "opus", "55", "standard", "medium")
    assert [item for _, item in tree.path_of("devin-fopus55swe21medium-medium")] == list(fusion)
    assert [item for _, item in tree.path_of("devin-opus55-medium")] == list(single)
    assert tree.complete(tuple(zip(settingtree.DEVIN_LEVELS[:2] + settingtree.DEVIN_LEVELS[2:4]
                                   + settingtree.DEVIN_LEVELS[5:], fusion))) == "devin-fopus55swe21medium-medium"
    assert all(level != "sidekick" for level, _ in tree.path_of("devin-opus55-medium"))
    assert tree.options((("cost", "free"),)).values == ("21", "2")


def test_reticking_a_sidekick_is_confirmed_with_the_full_type_name(project, fake_trello, agent_path, monkeypatch):
    """Setting-confirmation F§1: the path of this fusion type shows neither the version `4` nor the variant `neon`, and
    the confirmation names both."""
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    name = "devin-fgemini4neonswe21medium-medium"
    up(project, with_phase("analysis", name))
    judge(project, fake_trello)
    analysis = setting_card(project, fake_trello, "Analysis Agents")["id"]
    assert [item for item, _ in items(fake_trello, analysis, "devin")] == [
        "devin enabled", "paid", "fusion", "gemini", "standard", "medium", "+swe21medium"]
    user_tick(fake_trello, analysis, "devin", "+swe21medium", False)
    step(project)
    user_tick(fake_trello, analysis, "devin", "+swe21medium")
    judge(project, fake_trello)
    [comment] = [c for c in fake_trello.card_comments(analysis) if c.startswith("kankan: unchanged")]
    assert comment.startswith(f"kankan: unchanged; still using `claude-opus55-high`, `{name}`\n")
