"""Colliding catalog names survive the cache and can be resolved by a user name."""

import time
from pathlib import Path

import pytest

from kankan import devin_catalog, model_catalog
from kankan.adapters import load_adapter
from kankan.errors import KankanError, Status
from tests.helpers import enable_devin
from tests.test_devin_catalog import catalog
from tests.test_phase_settings import write_user_adapters

FIRST = "demo-1-ab-c-medium"
SECOND = "demo-1-a-bc-medium"
OTHER = "demo-1-other-medium"


@pytest.fixture
def saved_catalog(agent_path):
    enable_devin(agent_path, catalog=None)
    data = catalog(("demo-1", [(FIRST, None), (SECOND, None), (OTHER, None)]))
    models, skipped, colliding, unnamed = devin_catalog.parse_all(data)
    cache = {"version": "fake-v1", "source": "command", "models": models,
             "observed_at": time.time_ns(), "protocol": "devin-json",
             "skipped": [list(item) for item in skipped], "ok_at": time.time_ns(),
             "colliding": colliding, "unnamed": unnamed}
    model_catalog._save("devin", cache)
    return cache


def test_cache_preserves_collisions_and_accepts_old_entries(saved_catalog):
    assert model_catalog.cached("devin")["colliding"] == saved_catalog["colliding"]
    del saved_catalog["colliding"]
    model_catalog._save("devin", saved_catalog)
    assert model_catalog.cached("devin")["colliding"] == {}


def test_unresolved_collisions_are_skipped(saved_catalog, git_repo):
    adapter = load_adapter(git_repo, "devin")
    assert not {FIRST, SECOND} & adapter.models.keys()
    assert {FIRST, SECOND} <= {item[0] for item in adapter.catalog_skipped}


def test_given_name_resolves_both_colliding_models(saved_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {FIRST: {"name": "jack"}}}})
    adapter = load_adapter(git_repo, "devin")
    assert {FIRST, SECOND} <= adapter.models.keys()
    assert model_catalog.parse_type("devin-jack-medium", {"devin": adapter}).model == FIRST
    assert model_catalog.parse_type("devin-demo1abc-medium", {"devin": adapter}).model == SECOND
    assert not {FIRST, SECOND} & {item[0] for item in adapter.catalog_skipped}


def test_given_name_clashing_with_offered_model_is_config_error(saved_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {FIRST: {"name": "demo1other"}}}})
    with pytest.raises(KankanError) as error:
        load_adapter(git_repo, "devin")
    assert error.value.status == Status.CONFIG_ERROR
    assert FIRST in error.value.message


def test_rescued_models_get_distinct_setting_paths(saved_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {FIRST: {"name": "jack"}}}})
    adapter = load_adapter(git_repo, "devin")
    assert adapter.models[FIRST]["levels"] != adapter.models[SECOND]["levels"]
    assert adapter.models[FIRST]["levels"][devin_catalog.LEVELS.index("variant")] == "jack"
    assert adapter.models[OTHER]["levels"] == saved_catalog["models"][OTHER]["levels"]


def test_an_entry_clashing_with_unresolved_models_is_config_error(saved_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {OTHER: {"name": "demo1abc"}}}})
    with pytest.raises(KankanError) as error:
        load_adapter(git_repo, "devin")
    assert error.value.status == Status.CONFIG_ERROR
    assert OTHER in error.value.message


def test_the_models_hash_follows_the_colliding_models(saved_catalog):
    from kankan import dispatcher
    before = dispatcher._models_hash("devin")
    saved_catalog["colliding"][FIRST] = dict(saved_catalog["colliding"][FIRST], cost_summary="changed")
    model_catalog._save("devin", saved_catalog)
    assert dispatcher._models_hash("devin") != before


def _config_error(git_repo, names):
    write_user_adapters(Path.home(), {"devin": {"names": names}})
    with pytest.raises(KankanError) as error:
        load_adapter(git_repo, "devin")
    assert error.value.status == Status.CONFIG_ERROR
    return error.value.message


def test_a_rescued_name_whose_setting_path_is_taken_is_config_error(saved_catalog, git_repo):
    # the rescued model's own path would be variant "other", which OTHER has
    assert FIRST in _config_error(git_repo, {FIRST: {"name": "other"}})


def test_a_rescued_name_that_is_a_shown_word_is_config_error(saved_catalog, git_repo):
    assert FIRST in _config_error(git_repo, {FIRST: {"name": "base"}})


UNNAMED = "demo-1-high-medium"  # two efforts: kankan cannot name it


@pytest.fixture
def unnamed_catalog(agent_path):
    enable_devin(agent_path, catalog=None)
    data = catalog(("demo-1", [(UNNAMED, None), (OTHER, None)]), ("fusion", [
        ("fusion-demo-1-low-sidekick-demo-1-other-medium", "Free"), ("fusion-nothing-1-sidekick-demo-1-other-medium", None)]))
    models, skipped, colliding, unnamed = devin_catalog.parse_all(data)
    cache = {"version": "fake-v1", "source": "command", "models": models, "observed_at": time.time_ns(),
             "protocol": "devin-json", "skipped": [list(item) for item in skipped], "ok_at": time.time_ns(),
             "colliding": colliding, "unnamed": unnamed}
    model_catalog._save("devin", cache)
    return cache


def test_unnamed_models_are_kept_as_placeholders(unnamed_catalog):
    unnamed = unnamed_catalog["unnamed"]
    assert set(unnamed) == {UNNAMED, "fusion-nothing-1-sidekick-demo-1-other-medium"}
    assert unnamed[UNNAMED]["levels"] == ["paid", "single", "demo", "1", "", "", "default", "" ]
    assert unnamed[UNNAMED]["name"] == "unnamed" and unnamed[UNNAMED]["efforts"] == ["default"]
    lost = unnamed["fusion-nothing-1-sidekick-demo-1-other-medium"]
    assert (lost["family"], lost["version"], lost["levels"][-1]) == ("other", "", "+")
    assert model_catalog.cached("devin")["unnamed"] == unnamed


def test_unnamed_without_an_entry_stays_out(unnamed_catalog, git_repo):
    adapter = load_adapter(git_repo, "devin")
    assert UNNAMED not in adapter.models
    assert UNNAMED in {item[0] for item in adapter.catalog_skipped}
    assert UNNAMED not in adapter.unlisted_names


def test_an_entry_names_an_unnamed_model(unnamed_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {UNNAMED: {"name": "rescue", "effort": "medium"}}}})
    adapter = load_adapter(git_repo, "devin")
    assert adapter.models[UNNAMED]["levels"] == ["paid", "single", "demo", "1", "rescue", "", "medium", ""]
    assert model_catalog.parse_type("devin-rescue-medium", {"devin": adapter}).model == UNNAMED
    assert UNNAMED not in adapter.unlisted_names
    assert UNNAMED not in {item[0] for item in adapter.catalog_skipped}


def test_an_entry_names_an_unnamed_fusion_model(unnamed_catalog, git_repo):
    uid = "fusion-nothing-1-sidekick-demo-1-other-medium"
    write_user_adapters(Path.home(), {"devin": {"names": {uid: {"name": "mix"}}}})
    adapter = load_adapter(git_repo, "devin")
    assert adapter.models[uid]["levels"] == ["paid", "fusion", "other", "", "mix", "", "default", "+mix"]


def test_an_entry_for_an_unnamed_model_needs_a_name(unnamed_catalog, git_repo):
    message = _config_error(git_repo, {UNNAMED: {"effort": "medium"}})
    assert UNNAMED in message and "give a name" in message


def test_an_unnamed_model_given_a_taken_path_is_config_error(unnamed_catalog, git_repo):
    assert UNNAMED in _config_error(git_repo, {UNNAMED: {"name": "other", "effort": "medium"}})


def test_a_cache_without_unnamed_loads(unnamed_catalog, git_repo):
    del unnamed_catalog["unnamed"]
    model_catalog._save("devin", unnamed_catalog)
    assert model_catalog.cached("devin")["unnamed"] == {}
    assert UNNAMED not in load_adapter(git_repo, "devin").models


def test_the_models_hash_follows_the_unnamed_models(unnamed_catalog):
    from kankan import dispatcher
    before = dispatcher._models_hash("devin")
    unnamed_catalog["unnamed"][UNNAMED] = dict(unnamed_catalog["unnamed"][UNNAMED], cost_summary="changed")
    model_catalog._save("devin", unnamed_catalog)
    assert dispatcher._models_hash("devin") != before


def test_a_type_clash_names_the_entry_that_gave_the_type_not_a_maker_only_one(saved_catalog, git_repo):
    write_user_adapters(Path.home(), {"devin": {"names": {FIRST: {"maker": "demo"}, SECOND: {"name": "jack"},
                                                         OTHER: {"name": "demo1abc"}}}})
    with pytest.raises(KankanError) as error:
        load_adapter(git_repo, "devin")
    assert error.value.status == Status.CONFIG_ERROR
    assert f"names entry {OTHER}:" in error.value.message


def test_an_entry_for_a_skipped_uid_is_not_reported_unlisted(saved_catalog, git_repo):
    del saved_catalog["unnamed"]  # an older cache: the skipped model has no placeholder yet
    saved_catalog["skipped"].append(["demo-1-high-medium", "the model names two speeds or two efforts"])
    model_catalog._save("devin", saved_catalog)
    write_user_adapters(Path.home(), {"devin": {"names": {"demo-1-high-medium": {"name": "rescue"},
                                                         "demo-9-absent": {"name": "absent"}}}})
    adapter = load_adapter(git_repo, "devin")
    assert adapter.unlisted_names == ["demo-9-absent"]
