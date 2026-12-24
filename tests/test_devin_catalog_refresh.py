"""Devin in the dispatcher (devin-harness T§4 "The daily reading", T§7 review preference, T§8 refusal; functional §12
tests 7 and 11)."""
import json
import threading
import time
from dataclasses import replace

import pytest

from kankan import auditlog, boardsettings, dispatcher, model_catalog, settings_setup
from kankan.model_catalog import parse_type
from tests.helpers import enable_devin
from tests.test_choose_type import CLAUDE, CODEX, card, ctx_for, view

DEVIN_GPT = "devin-gpt63astra-medium"  # Anthropic's rival: another maker than the implementer's
DEVIN_OPUS = "devin-opus55fast-high"  # same maker (Anthropic) as the Claude implementer
DEVIN_FREE = "devin-swe21-medium"
ROOM = {("review", "claude"): 2, ("review", "codex"): 2, ("review", "devin"): 2}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, agent_path):
    from tests.helpers import bind_project
    enable_devin(agent_path)
    return bind_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def types(project):
    adapters = boardsettings.adapters_for(project)
    return lambda name: parse_type(name, adapters)


def devin_ctx(project, types, phase_types, **kwargs):
    """``ctx_for`` with the maker hook the dispatcher's own context has."""
    adapters = boardsettings.adapters_for(project)
    ctx = ctx_for(project, types, phase_types, **kwargs)
    return replace(ctx, maker=lambda agent_type: dispatcher._maker(adapters, agent_type),
                   cost_refused=lambda phase, agent_type: boardsettings.cost_refused(project, phase, agent_type))


def pick(project, types, card_id, phase_types, *, phase="review", **kwargs):
    ctx = devin_ctx(project, types, phase_types, **kwargs)
    result = dispatcher.choose_type(ctx.snapshot.cards[card_id], phase, ctx)
    return result if isinstance(result, str) else result.name


# ---------------------------------------------------------------------- T§7: the review preference by maker

def test_review_prefers_another_maker_then_another_harness(project, fake_trello, types):
    labelled = card(project, fake_trello, "review", labels=[f"impl: {CLAUDE}"])
    order = {"review": [DEVIN_OPUS, DEVIN_GPT, CODEX]}
    # Devin's GPT and Codex are not Anthropic's: the usual order between them decides, ahead of the Anthropic model
    assert pick(project, types, labelled, order, maxima=ROOM) == DEVIN_GPT
    order = {"review": [DEVIN_OPUS, CODEX, DEVIN_GPT]}
    assert pick(project, types, labelled, order, maxima=ROOM) == CODEX
    # the same-maker Devin type is chosen only when no other type can take the card
    alone = {"review": [DEVIN_OPUS, CODEX]}
    busy_codex = [view("review-codex-1", CODEX)]
    assert pick(project, types, labelled, alone, maxima=ROOM, views=busy_codex) == DEVIN_OPUS


def test_a_bare_type_label_counts_like_impl_label(project, fake_trello, types):
    labelled = card(project, fake_trello, "review", labels=[CLAUDE])  # a label of an earlier version
    order = {"review": [DEVIN_OPUS, DEVIN_GPT]}
    assert pick(project, types, labelled, order, maxima=ROOM) == DEVIN_GPT


def test_a_label_whose_type_is_no_longer_offered_steers_away_from_its_harness(project, fake_trello, types):
    labelled = card(project, fake_trello, "review", labels=["impl: claude-opus48-medium"])
    order = {"review": ["claude-opus55-medium", DEVIN_GPT]}
    assert pick(project, types, labelled, order, maxima=ROOM) == DEVIN_GPT  # no maker known: the harness rule


@pytest.mark.parametrize("first", [f"analysis: {CODEX}", "claude-related", "codex-related"])
def test_phase_labels_and_user_labels_do_not_hide_the_implementers_harness(project, fake_trello, types, first):
    """phase-labels F§7 check 7: the label added before the ``impl:`` one does not stand for its harness."""
    labelled = card(project, fake_trello, "review", labels=[first, "impl: claude-opus1-max"])
    order = {"review": ["claude-opus55-medium", DEVIN_GPT]}
    assert pick(project, types, labelled, order, maxima=ROOM) == DEVIN_GPT


# ---------------------------------------------------------------------- T§8: the refusal for cost

def test_a_type_refused_for_its_cost_takes_no_card(project, fake_trello, types, monkeypatch):
    plain = card(project, fake_trello, "impl")
    monkeypatch.setattr(boardsettings, "cost_refused",
                        lambda project, key, agent_type: agent_type.name == DEVIN_FREE)
    room = {("impl", "devin"): 2, ("impl", "claude"): 2}
    assert pick(project, types, plain, {"impl": [DEVIN_FREE]}, phase="impl", maxima=room) == dispatcher.NO_LONGER_FREE
    # a context built by the dispatcher itself carries the hook
    ctx = dispatcher.context(project, project.board.snapshot(dispatcher.LIVE), {})
    assert ctx.cost_refused("impl", types(DEVIN_FREE)) is True
    assert ctx.cost_refused("impl", types(CLAUDE)) is False


def test_the_refusal_yields_to_another_type_that_can_take_the_card(project, fake_trello, types, monkeypatch):
    plain = card(project, fake_trello, "impl")
    monkeypatch.setattr(boardsettings, "cost_refused",
                        lambda project, key, agent_type: agent_type.harness == "devin")
    room = {("impl", "devin"): 2, ("impl", "claude"): 2}
    assert pick(project, types, plain, {"impl": [DEVIN_FREE, CLAUDE]}, phase="impl", maxima=room) == CLAUDE


# ---------------------------------------------------------------------- T§4: the daily reading

def age_catalog(seconds):
    """The cached catalog's last successful reading moved ``seconds`` into the past."""
    path = model_catalog.cache_path("devin")
    data = json.loads(path.read_text())
    data["ok_at"] = time.time_ns() - int(seconds * 1e9)
    path.write_text(json.dumps(data))


def refreshed(project):
    return [e for e in auditlog.read(project.paths) if e.get("event") == "catalog_refreshed"]


@pytest.fixture(autouse=True)
def forget_attempts():
    dispatcher._CATALOG_TRIED.clear()
    dispatcher._CATALOG_RUNNING.clear()
    dispatcher._CATALOG_SYNCED.clear()
    yield
    dispatcher._CATALOG_TRIED.clear()
    dispatcher._CATALOG_RUNNING.clear()
    dispatcher._CATALOG_SYNCED.clear()


def synced(project):
    """The checklists of ``project`` brought to the cached catalog, as after the dispatcher's first cycle."""
    dispatcher._CATALOG_SYNCED[(str(project.paths.kankan_dir), "devin")] = dispatcher._models_hash("devin")


def test_a_fresh_reading_is_left_alone(project):
    synced(project)
    assert dispatcher.catalog_refresh(project) is None
    assert refreshed(project) == []


def test_a_reading_older_than_a_day_is_read_again_in_a_thread(project, monkeypatch):
    age_catalog(25 * 3600)
    synced(project)
    calls = []
    monkeypatch.setattr(settings_setup, "sync_catalog", lambda project, harness: calls.append(harness))
    thread = dispatcher.catalog_refresh(project)
    assert isinstance(thread, threading.Thread)
    thread.join(30)
    [event] = refreshed(project)
    assert event["harness"] == "devin" and event["changed"] is False
    assert model_catalog.catalog_age_seconds("devin") < 60  # a successful reading renews it
    assert calls == []  # the models did not change


def test_a_reading_that_changes_the_models_syncs_the_checklists(project, monkeypatch, tmp_path):
    changed = json.loads(open("tests/fixtures/models/devin-models.json").read())
    for family in changed["families"]:
        family["variants"] = [v for v in family["variants"] if v["model_uid"] != "swe-2-1-low"]
    path = tmp_path / "devin-models.json"
    path.write_text(json.dumps(changed))
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"devin": {"devin_catalog": str(path)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    age_catalog(25 * 3600)
    synced(project)
    calls = []
    monkeypatch.setattr(settings_setup, "sync_catalog", lambda project, harness: calls.append(harness))
    dispatcher.catalog_refresh(project).join(30)
    assert refreshed(project)[0]["changed"] is True
    assert calls == ["devin"]


def test_a_failed_reading_keeps_the_catalog_and_is_not_retried_within_an_hour(project, monkeypatch, tmp_path):
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"devin": {"catalog_fail": True}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    age_catalog(49 * 3600)
    synced(project)
    before = json.loads(model_catalog.cache_path("devin").read_text())
    dispatcher.catalog_refresh(project).join(30)
    after = json.loads(model_catalog.cache_path("devin").read_text())
    assert after["models"] == before["models"] and after["ok_at"] == before["ok_at"]
    assert model_catalog.catalog_age_seconds("devin") > 48 * 3600
    # within the hour: no new attempt; after it: another one
    assert dispatcher.catalog_refresh(project) is None
    key = (str(project.paths.kankan_dir), "devin")
    dispatcher._CATALOG_TRIED[key] -= dispatcher.CATALOG_RETRY_SECONDS + 1
    assert isinstance(dispatcher.catalog_refresh(project), threading.Thread)
    dispatcher._CATALOG_RUNNING[str(project.paths.kankan_dir)].join(30)


def test_a_catalog_never_read_is_read_at_the_first_cycle(project, agent_path):
    model_catalog.cache_path("devin").unlink()
    assert model_catalog.catalog_age_seconds("devin") is None
    dispatcher.catalog_refresh(project).join(30)
    assert model_catalog.catalog_age_seconds("devin") is not None


def test_the_first_cycle_brings_the_checklists_to_the_cached_catalog_once(project, monkeypatch):
    """A catalog another project's dispatcher read, or read before this dispatcher started, is synced once."""
    calls = []
    monkeypatch.setattr(settings_setup, "sync_catalog", lambda project, harness: calls.append(harness) or True)
    dispatcher.catalog_refresh(project).join(30)
    assert calls == ["devin"] and refreshed(project) == []
    assert dispatcher.catalog_refresh(project) is None


def test_a_skipped_sync_is_retried_at_the_next_cycle(project, monkeypatch):
    """The construction lock was busy (``sync_catalog`` False): the next cycle tries again until it runs."""
    answers = [False, True]
    calls = []
    monkeypatch.setattr(settings_setup, "sync_catalog", lambda project, harness: calls.append(harness) or answers.pop(0))
    dispatcher.catalog_refresh(project).join(30)
    dispatcher.catalog_refresh(project).join(30)
    assert calls == ["devin", "devin"]
    assert dispatcher.catalog_refresh(project) is None
