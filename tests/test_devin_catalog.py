"""devin-harness T§4: parsing and validating Devin's JSON catalog (pure, no Devin needed)."""

import copy
import json
from pathlib import Path

import pytest

from kankan import devin_catalog
from kankan.adapters import ModelDefinition

FIXTURES = Path(__file__).parent / "fixtures" / "models"


@pytest.fixture(scope="module")
def full():
    return json.loads((FIXTURES / "devin-models-full.json").read_text())


@pytest.fixture(scope="module")
def parsed_full(full):
    return devin_catalog.parse(full)


def catalog(*families):
    """A catalog of ``(slug, [(uid, cost_tier)])`` families."""
    return {"families": [{"slug": slug, "variants": [
        {"model_uid": uid, "label": uid.upper(), **({"cost_tier": tier} if tier else {})} for uid, tier in variants]}
        for slug, variants in families]}


def type_of(model: ModelDefinition) -> str:
    return f"devin-{model['name']}-{model['efforts'][0]}"


# ---------------------------------------------------------------- naming (F§4 examples)

@pytest.mark.parametrize("uid, expected", [
    ("swe-2-1-medium", "devin-swe21-medium"),
    ("swe-2-1", "devin-swe21-default"),
    ("claude-opus-5-5-high-fast", "devin-opus55fast-high"),
    ("swe-2-1-medium-lightning", "devin-swe21lightning-medium"),
    ("nemotron-3-ultra-high", "devin-nemotron3ultra-high"),
    ("glm-5-2-max-1m", "devin-glm521m-max"),
    ("claude-5-fable-low", "devin-fable5-low"),
    ("deepseek-v4-1-flash-1017-none", "devin-deepseekv41flash1017-none"),
    ("muse-wonder-1-0-minimal", "devin-musewonder10-minimal"),
    ("claude-opus-4-6-thinking-1m", "devin-opus46thinking1m-default"),
    ("adaptive", "devin-adaptive-default"),
    ("fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium", "devin-fopus55swe21medium-medium"),
    ("fusion-gpt-6-3-astra-xhigh-fast-sidekick-swe-2-1-medium", "devin-fgpt63astrafastswe21medium-xhigh"),
])
def test_names_of_the_functional_examples(uid, expected, parsed_full):
    assert type_of(parsed_full[0][uid]) == expected


def test_a_single_model_keeps_its_parts():
    models, _ = devin_catalog.parse(json.loads((FIXTURES / "devin-models.json").read_text()))
    model = models["claude-opus-5-5-high-fast"]
    assert (model["family"], model["version"], model["variant"], model["efforts"]) == ("opus", "55", "", ["high"])
    assert model["levels"] == ["paid", "single", "opus", "55", "", "fast", "high", ""]
    assert model["version_key"] == [5, 5]
    assert (model["cost"], model["kind"], model["display"]) == ("paid", "single", "Claude Opus 5.5 High Fast")
    assert "maker" not in model
    kimi = devin_catalog.parse(catalog(("kimi-k3.1-pro", [("kimi-k3-1-pro-max", None)])))[0]["kimi-k3-1-pro-max"]
    assert (kimi["version"], kimi["variant"], kimi["version_key"]) == ("k31", "pro", [3, 1])


def test_a_fusion_model_takes_its_lead_and_names_its_sidekick():
    models, _ = devin_catalog.parse(json.loads((FIXTURES / "devin-models.json").read_text()))
    model = models["fusion-gpt-6-3-astra-xhigh-fast-sidekick-swe-2-1-medium"]
    assert (model["family"], model["version"], model["variant"], model["efforts"]) == ("gpt", "63", "astra", ["xhigh"])
    assert model["levels"] == ["paid", "fusion", "gpt", "63", "astra", "fast", "xhigh", "+swe21medium"]
    assert model["version_key"] == [6, 3] and model["kind"] == "fusion"
    # the sidekick's own effort is part of its name, none when it names none
    bare = models["fusion-claude-opus-5-5-medium-sidekick-glm-5-2"]
    assert bare["name"] == "fopus55glm52" and bare["levels"][-1] == "+glm52"


def test_the_longest_lead_family_wins():
    data = catalog(("swe-2", [("swe-2-high", None)]), ("swe-2.1", [("swe-2-1-medium", None)]),
                   ("swe-2-flash", [("swe-2-flash-medium", None)]),
                   ("fusion", [("fusion-swe-2-1-medium-sidekick-swe-2-high", "High cost"),
                               ("fusion-swe-2-flash-medium-sidekick-swe-2-high", "High cost"),
                               ("fusion-swe-2-high-sidekick-swe-2-1-medium", "High cost")]))
    models, skipped = devin_catalog.parse(data)
    assert skipped == []
    assert [models[uid]["levels"][2:5] for uid in models if uid.startswith("fusion")] == [
        ["swe", "21", ""], ["swe", "2", "flash"], ["swe", "2", ""]]


def test_a_lead_need_not_be_listed_as_a_single_model():
    data = catalog(("gpt-6.3-astra", [("gpt-6-3-astra-medium", None)]), ("swe-2.1", [("swe-2-1-medium", "Free")]),
                   ("fusion", [("fusion-gpt-6-3-astra-xhigh-sidekick-swe-2-1-medium", "High cost")]))
    models, skipped = devin_catalog.parse(data)
    assert skipped == [] and type_of(models["fusion-gpt-6-3-astra-xhigh-sidekick-swe-2-1-medium"]) == \
        "devin-fgpt63astraswe21medium-xhigh"


# ---------------------------------------------------------------- cost

def test_cost_is_free_only_when_the_catalog_says_so():
    data = catalog(("swe-2.1", [("swe-2-1-medium", "Free"), ("swe-2-1-low", None), ("swe-2-1-high", "High cost")]),
                   ("fusion", [("fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium", "High cost")]),
                   ("claude-opus-5.5", [("claude-opus-5-5-medium", "Med cost")]))
    models, _ = devin_catalog.parse(data)
    assert [models[uid]["cost"] for uid in models] == ["free", "paid", "paid", "paid", "paid"]
    assert models["swe-2-1-medium"]["levels"][0] == "free"


def test_the_full_catalog_has_twelve_free_single_swe_models(parsed_full):
    models, _ = parsed_full
    free = [model for model in models.values() if model["cost"] == "free"]
    assert len(free) == 12
    assert {(model["kind"], model["family"]) for model in free} == {("single", "swe")}


# ---------------------------------------------------------------- order, skipped and malformed input

def test_models_come_in_the_catalogs_order():
    data = catalog(("swe-2.1", [("swe-2-1-low", None), ("swe-2-1-medium", None)]), ("adaptive", [("adaptive", None)]))
    assert list(devin_catalog.parse(data)[0]) == ["swe-2-1-low", "swe-2-1-medium", "adaptive"]


def test_models_that_cannot_be_named_are_skipped_with_a_reason():
    data = catalog(
        ("swe-2.1", [("swe-2-1-medium", None), ("swe-2-1-low-medium", None), ("swe-2-1-fast-lightning", None),
                     ("swe-2-medium", None), ("swe_2_1", None)]),
        ("fusion", [("fusion-swe-2-1-medium-sidekick-unknown-model", None), ("fusion-swe-2-1-medium", None),
                    ("fusion-unknown-1-medium-sidekick-swe-2-1-medium", None),
                    ("fusion-swe-2-1-medium-sidekick-swe-2-1-medium", None)]))
    models, skipped = devin_catalog.parse(data)
    assert list(models) == ["swe-2-1-medium", "fusion-swe-2-1-medium-sidekick-swe-2-1-medium"]
    reasons = dict(skipped)
    assert list(reasons) == ["swe-2-1-low-medium", "swe-2-1-fast-lightning", "swe-2-medium", "swe_2_1",
                             "fusion-swe-2-1-medium-sidekick-unknown-model", "fusion-swe-2-1-medium",
                             "fusion-unknown-1-medium-sidekick-swe-2-1-medium"]
    assert "two speeds or two efforts" in reasons["swe-2-1-low-medium"]
    assert "two speeds or two efforts" in reasons["swe-2-1-fast-lightning"]
    assert "family token" in reasons["swe-2-medium"]
    assert "family token" in reasons["swe_2_1"]
    assert "sidekick unknown-model" in reasons["fusion-swe-2-1-medium-sidekick-unknown-model"]
    assert "fusion-<lead>-sidekick-<sidekick>" in reasons["fusion-swe-2-1-medium"]
    assert "no listed family" in reasons["fusion-unknown-1-medium-sidekick-swe-2-1-medium"]


def test_models_with_the_same_name_and_effort_are_all_skipped():
    data = catalog(("swe-2.1", [("swe-2-1-medium", None), ("swe-medium-2-1", None)]), ("adaptive", [("adaptive", None)]))
    models, skipped = devin_catalog.parse(data)
    assert list(models) == ["adaptive"]
    assert [uid for uid, _ in skipped] == ["swe-2-1-medium", "swe-medium-2-1"]
    assert all("devin-swe21-medium" in reason for _, reason in skipped)


def test_a_uid_listed_twice_is_skipped():
    data = catalog(("swe-2.1", [("swe-2-1-medium", None)]), ("swe-2.1", [("swe-2-1-medium", None)]))
    models, skipped = devin_catalog.parse(data)
    assert models == {} and skipped == [("swe-2-1-medium", "listed more than once")]


def test_the_word_base_is_reserved_for_setting_cards():
    data = catalog(("opus-base", [("claude-opus-base-high", None)]), ("adaptive", [("adaptive", None)]))
    models, skipped = devin_catalog.parse(data)
    assert list(models) == ["adaptive"]
    assert "reserved" in dict(skipped)["claude-opus-base-high"]


@pytest.mark.parametrize("data", [
    None, [], {}, {"families": {}}, {"families": [1]}, {"families": [{"variants": []}]},
    {"families": [{"slug": "swe-2.1"}]}, {"families": [{"slug": "swe-2.1", "variants": [1]}]},
    {"families": [{"slug": "swe-2.1", "variants": [{"model_uid": 3}]}]},
    {"families": [{"slug": "swe-2.1", "variants": [{"model_uid": ""}]}]},
    {"families": [{"slug": " ", "variants": []}]},
])
def test_a_malformed_catalog_raises(data):
    with pytest.raises(ValueError):
        devin_catalog.parse(data)


def test_an_empty_catalog_has_no_models():
    assert devin_catalog.parse({"families": []}) == ({}, [])


def test_tokens_drop_a_leading_claude_only():
    assert devin_catalog.tokens("claude-opus-5.5") == ["opus", "5", "5"]
    assert devin_catalog.tokens("claude-5-fable-low") == ["5", "fable", "low"]
    assert devin_catalog.tokens("swe-claude-2") == ["swe", "claude", "2"]


# ---------------------------------------------------------------- the whole catalog (T§1, F§8)

def test_the_whole_catalog_is_named_uniquely(full, parsed_full):
    models, skipped = parsed_full
    assert len(models) == 1375 and skipped == []
    assert sum(model["kind"] == "fusion" for model in models.values()) == 1030
    types = [type_of(model) for model in models.values()]
    assert len(set(types)) == 1375
    assert max(len(text) for text in types) == 51
    assert list(models) == [variant["model_uid"] for family in full["families"] for variant in family["variants"]]
    assert devin_catalog.validate(models) == models


def tree_sizes(models):
    """The largest open level and the longest path of a choice tree over the levels, where a level with one value among
    the models below the chosen prefix is chosen automatically and not shown."""
    best = {"open": 0, "path": 0}

    def walk(rows, level, items):
        if level == len(devin_catalog.LEVELS):
            best["path"] = max(best["path"], items)
            return
        values = list(dict.fromkeys(row["levels"][level] for row in rows))
        if len(values) > 1:
            best["open"] = max(best["open"], len(values))
        for value in values:
            walk([row for row in rows if row["levels"][level] == value], level + 1, items + (len(values) > 1))

    walk(list(models.values()), 0, 0)
    return best


def test_the_trees_of_the_whole_catalog_stay_small(parsed_full):
    sizes = tree_sizes(parsed_full[0])
    assert sizes["open"] <= 15 and sizes["path"] <= 8


def test_under_free_the_kind_and_the_family_are_automatic(parsed_full):
    free = [model for model in parsed_full[0].values() if model["cost"] == "free"]
    assert {tuple(model["levels"][:3]) for model in free} == {("free", "single", "swe")}
    assert {model["version"] for model in free} == {"21", "2"}


# ---------------------------------------------------------------- validate

@pytest.fixture
def good():
    return devin_catalog.parse(json.loads((FIXTURES / "devin-models.json").read_text()))[0]


def test_validate_accepts_what_parse_returns_and_nothing(good):
    assert devin_catalog.validate(good) == good
    assert devin_catalog.validate({}) == {}


def test_validate_copies_and_drops_unknown_keys(good):
    raw = copy.deepcopy(good)
    raw["swe-2-1-medium"]["extra"] = 1  # type: ignore[typeddict-unknown-key] # test: a key the cache never holds
    result = devin_catalog.validate(raw)
    assert "extra" not in result["swe-2-1-medium"] and result == good


def test_validate_keeps_a_valid_maker(good):
    raw = copy.deepcopy(good)
    raw["swe-2-1-medium"]["maker"] = "cognition"
    assert devin_catalog.validate(raw)["swe-2-1-medium"]["maker"] == "cognition"


@pytest.mark.parametrize("change", [
    {"family": "Opus"}, {"family": ""}, {"family": "opus1"}, {"version": "5.5"}, {"version": 5}, {"variant": "Pro"},
    {"variant": "a-b"}, {"name": "5opus"}, {"name": ""}, {"name": "a-b"}, {"name": None}, {"efforts": []},
    {"efforts": ["high", "low"]}, {"efforts": ["High"]}, {"efforts": "high"}, {"display": ""}, {"display": "a\nb"},
    {"display": 3}, {"levels": ["free"] * 7}, {"levels": ["free"] * 7 + [1]}, {"levels": "x"}, {"version_key": "5"},
    {"version_key": [True]}, {"version_key": ["5"]}, {"cost": "cheap"}, {"kind": "double"}, {"cost": "free"},
    {"kind": "fusion"}, {"maker": "Cognition"}, {"maker": 3},
])
def test_validate_refuses_each_broken_rule(good, change):
    raw = copy.deepcopy(good)
    raw["adaptive"].update(change)  # type: ignore[typeddict-item] # test: deliberately broken values
    with pytest.raises(ValueError, match="adaptive"):
        devin_catalog.validate(raw)


@pytest.mark.parametrize("raw", [None, [], "x", {"": {}}, {"a": 1}, {"a b\n": {}}, {3: {}}])
def test_validate_refuses_a_malformed_object(raw):
    with pytest.raises(ValueError):
        devin_catalog.validate(raw)


def test_validate_refuses_a_missing_key(good):
    raw = copy.deepcopy(good)
    del raw["adaptive"]["levels"]
    with pytest.raises(ValueError, match="adaptive"):
        devin_catalog.validate(raw)


def test_validate_refuses_the_same_name_and_effort_twice(good):
    raw = copy.deepcopy(good)
    raw["twin"] = copy.deepcopy(raw["swe-2-1-medium"])
    with pytest.raises(ValueError, match="swe-2-1-medium and twin have the same type devin-swe21-medium"):
        devin_catalog.validate(raw)


def test_cost_details_survive_validation_and_old_cache():
    data = catalog(("swe-2.1", [("swe-2-1-medium", "Free")]))
    variant = data["families"][0]["variants"][0]
    variant["cost_summary"] = "$4 / 1M Input · Sidekick: Free"
    models, _ = devin_catalog.parse(data)
    model = models["swe-2-1-medium"]
    assert model["cost_tier"] == "Free"
    assert model["cost_summary"] == variant["cost_summary"]
    assert devin_catalog.validate(models) == models
    del model["cost_tier"]
    del model["cost_summary"]
    assert devin_catalog.validate(models) == models


def test_invalid_cost_details_are_omitted():
    data = catalog(("swe-2.1", [("swe-2-1-medium", "Free")]))
    variant = data["families"][0]["variants"][0]
    variant["cost_tier"] = "Free\npaid"
    variant["cost_summary"] = 42
    models, _ = devin_catalog.parse(data)
    assert "cost_tier" not in models["swe-2-1-medium"]
    assert "cost_summary" not in models["swe-2-1-medium"]


def test_parse_all_retains_colliding_definitions():
    uids = ("demo-1-ab-c-medium", "demo-1-a-bc-medium")
    data = catalog(("demo-1", [(uid, None) for uid in uids]))
    models, skipped, colliding, _ = devin_catalog.parse_all(data)
    assert not set(uids) & models.keys()
    assert set(dict(skipped)) == set(uids)
    assert all("devin-demo1abc-medium" in reason for _, reason in skipped)
    assert set(colliding) == set(uids)
    assert all(type_of(model) == "devin-demo1abc-medium" for model in colliding.values())
    assert devin_catalog.parse(data) == (models, skipped)


def test_validate_can_allow_duplicate_types():
    data = catalog(("demo-1", [("demo-1-ab-c-medium", None), ("demo-1-a-bc-medium", None)]))
    _, _, colliding, _ = devin_catalog.parse_all(data)
    assert devin_catalog.validate(colliding, unique=False) == colliding
    with pytest.raises(ValueError):
        devin_catalog.validate(colliding)
