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
    models, skipped, colliding = devin_catalog.parse_all(data)
    cache = {"version": "fake-v1", "source": "command", "models": models,
             "observed_at": time.time_ns(), "protocol": "devin-json",
             "skipped": [list(item) for item in skipped], "ok_at": time.time_ns(),
             "colliding": colliding}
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
