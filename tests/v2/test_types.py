"""Agent types (agents technical §2.3, §3.1): parsing, the compact and display names, the offered types and their order,
the alias resolution of `migrate` and the dynamic Codex catalog."""
import json
from pathlib import Path

import pytest

from kankan.errors import KankanError, Status
from kankan.v2 import model_catalog
from kankan.v2.adapters import load_adapter
from kankan.v2.model_catalog import AgentType, compact, display, offered_types, parse_catalog, parse_type, resolve_alias

FIXTURE = Path(__file__).parents[1] / "fixtures" / "models" / "codex-0.167.0.json"


@pytest.fixture
def adapters():
    return {name: load_adapter(None, name) for name in ("claude", "codex")}


def test_parse_type_examples(adapters):
    opus = parse_type("claude-opus55-high", adapters)
    assert opus == AgentType("claude", "opus", "5.5", "", "high", "claude-opus-5-5")
    assert (opus.name, opus.display) == ("claude-opus55-high", "opus 5.5")
    sol = parse_type("codex-gpt61sol-high", adapters)
    assert sol == AgentType("codex", "gpt", "6.1", "sol", "high", "gpt-6.1-sol")
    assert (sol.name, sol.display) == ("codex-gpt61sol-high", "gpt 6.1 sol")
    assert parse_type("codex-gpt6astra-ultra", adapters).model == "gpt-6-astra"  # version "6", variant "astra"
    assert parse_type("claude-sonnet46-low", adapters).model == "claude-sonnet-4-6"
    assert parse_type("claude-sonnet5-low", adapters).version == "5"  # `sonnet5` is version 5, not 5.5
    assert parse_type("claude-sonnet55-low", adapters).version == "5.5"


@pytest.mark.parametrize("text, reason", [
    ("claude-opus55-turbo", "effort `turbo`"),
    ("claude-sonnet46-ultra", "effort `ultra`"),  # Codex's effort, not Claude's
    ("claude-sonnet46-xhigh", "effort `xhigh`"),  # the 4.6 models have no `xhigh`
    ("claude-sonnet-medium", "no model version"),  # an alias without a version is never a type
    ("claude-opus-high", "no model version"),
    ("claude-opus99-high", "no model `opus99`"),
    ("codex-gpt61-high", "no model `gpt61`"),  # the variant is part of the model
    ("codex-gpt61luna-high", "no model `gpt61luna`"),
    ("codex-gpt61sol-", "not an agent type"),
    ("claude+opus55-medium", "not an agent type"),
    ("claude-opus55", "not an agent type"),
    ("opus55-high", "not an agent type"),
    ("Claude-Opus55-High", "not an agent type"),
    ("claude-opus-5-5-high", "not an agent type"),
    ("claude-opus55-high ", "not an agent type"),
    ("", "not an agent type"),
    ("gemini-pro15-high", "unknown harness `gemini`"),
    ("claude-gpt61-high", "no model family `gpt`"),
])
def test_parse_type_refuses_with_the_reason(adapters, text, reason):
    with pytest.raises(KankanError) as refused:
        parse_type(text, adapters)
    assert refused.value.status is Status.USAGE_ERROR
    assert reason in refused.value.message


def test_refusals_say_what_is_offered(adapters):
    with pytest.raises(KankanError) as refused:
        parse_type("claude-sonnet-medium", adapters)
    assert "sonnet46" in refused.value.message and "sonnet55" in refused.value.message
    with pytest.raises(KankanError) as refused:
        parse_type("claude-opus55-turbo", adapters)
    assert "high" in refused.value.message and "medium" in refused.value.message


def test_compact_and_display_names():
    assert compact({"family": "opus", "version": "5.5", "variant": "", "display": "opus 5.5", "efforts": ["low"]}) == "opus55"
    assert compact({"family": "gpt", "version": "6.1", "variant": "sol", "display": "x", "efforts": ["low"]}) == "gpt61sol"
    assert compact({"family": "gpt", "version": "6", "variant": "astra", "display": "x", "efforts": ["low"]}) == "gpt6astra"
    assert display({"family": "gpt", "version": "6.1", "variant": "sol", "display": "GPT 6.1 Sol", "efforts": ["low"]}) == "GPT 6.1 Sol"
    # without a display: `<family> <version>` with the variant appended
    bare = {"family": "gpt", "version": "6.1", "variant": "sol", "display": "", "efforts": ["low"]}
    assert display(bare) == "gpt 6.1 sol"
    assert display({**bare, "variant": ""}) == "gpt 6.1"


def test_offered_types_order(adapters):
    claude = [t.name for t in offered_types(adapters["claude"])]
    assert claude[:5] == [f"claude-fable52-{effort}" for effort in ("max", "xhigh", "high", "medium", "low")]
    families = [t.family for t in offered_types(adapters["claude"])]
    assert [f for i, f in enumerate(families) if i == 0 or families[i - 1] != f] == ["fable", "opus", "sonnet", "haiku"]
    opus = [t for t in offered_types(adapters["claude"]) if t.family == "opus"]
    assert [t.version for t in opus if t.effort == "max"] == ["5.5", "5", "4.8"]  # versions newest first
    sonnet46 = [t.effort for t in offered_types(adapters["claude"]) if t.version == "4.6" and t.family == "sonnet"]
    assert sonnet46 == ["max", "high", "medium", "low"]  # efforts in the adapter's order, `xhigh` absent
    # Codex: a family is a family with its variant (GPT Sol), the newest version first within it; the order of
    # the families is the order of the catalog, whose priorities mix versions
    codex = [(t.version, t.variant) for t in offered_types(adapters["codex"]) if t.effort == "ultra" or t.variant == "luna"]
    assert [v for v in dict.fromkeys(codex)] == [("6.1", "sol"), ("6", "sol"), ("5.6", "sol"), ("6", "astra"), ("6.1", "terra"),
                                                  ("5.6", "terra"), ("6", "luna"), ("5.6", "luna")]
    assert [t.name for t in offered_types(adapters["codex"])][:6] == [
        f"codex-gpt61sol-{effort}" for effort in ("ultra", "max", "xhigh", "high", "medium", "low")]


def test_offered_types_orders_versions_numerically_and_keeps_catalog_order_for_ties(tmp_path):
    models = {"m-6": ("6", ""), "m-10": ("6.10", ""), "m-61": ("6.1", ""), "z-b": ("1", "b"), "z-a": ("1", "a"), "n-2": ("2", "")}
    spec = {slug: {"family": "m" if slug.startswith("m-") or slug == "n-2" else "z", "version": version, "variant": variant,
                   "efforts": ["high", "low"]} for slug, (version, variant) in models.items()}
    checkout = tmp_path / "proj"
    (checkout / "kankan.tune").mkdir(parents=True)
    (checkout / "kankan.tune" / "agents.json").write_text(json.dumps({"claude": {"models": spec}}))
    order = [(t.model, t.effort) for t in offered_types(load_adapter(checkout, "claude"))]
    assert list(dict.fromkeys(model for model, _ in order)) == ["m-10", "m-61", "m-6", "n-2", "z-b", "z-a"]  # 6.10 > 6.1 > 6 > 2
    assert [effort for _, effort in order[:2]] == ["high", "low"]


def test_every_offered_type_parses_back_to_itself(adapters):
    for adapter in adapters.values():
        types = offered_types(adapter)
        assert types and len({t.name for t in types}) == len(types)
        for offered in types:
            assert parse_type(offered.name, adapters) == offered
            assert offered.display == display(adapter.models[offered.model])


def test_resolve_alias_names_the_newest_version_of_the_family(adapters):
    claude, codex = adapters["claude"], adapters["codex"]
    assert resolve_alias(claude, "sonnet") == "claude-sonnet-5-5"
    assert resolve_alias(claude, "opus") == "claude-opus-5-5"
    assert resolve_alias(claude, "fable") == "claude-fable-5-2"
    assert resolve_alias(claude, "haiku") == "claude-haiku-5-5"
    assert resolve_alias(claude, "Sonnet") == "claude-sonnet-5-5"
    assert resolve_alias(claude, "claude-opus-4-8") == "claude-opus-4-8"  # a versioned model is kept
    assert resolve_alias(codex, "gpt-6.1-terra") == "gpt-6.1-terra"
    assert resolve_alias(codex, "gpt") == "gpt-6.1-sol"  # first of the newest version, in the catalog's order
    assert resolve_alias(claude, "mythos") is None
    assert resolve_alias(claude, "") is None


# ---------------------------------------------------------------------- the dynamic catalog of Codex

def test_codex_dynamic_catalog_slug_parsing():
    models = parse_catalog(json.loads(FIXTURE.read_text()))
    assert list(models) == ["gpt-6.1-sol", "gpt-6-astra", "gpt-6.1-terra", "gpt-6-sol", "gpt-6-luna", "gpt-5.6-sol",
                            "gpt-5.6-terra", "gpt-5.6-luna"]  # by priority, hidden models left out
    assert models["gpt-6.1-sol"] == {"family": "gpt", "version": "6.1", "variant": "sol", "display": "gpt 6.1 sol",
                                     "efforts": ["ultra", "max", "xhigh", "high", "medium", "low"]}
    assert (models["gpt-6-astra"]["version"], models["gpt-6-astra"]["variant"]) == ("6", "astra")
    assert models["gpt-5.6-luna"]["efforts"] == ["max", "xhigh", "high", "medium", "low"]
    assert [compact(model) for model in models.values()] == ["gpt61sol", "gpt6astra", "gpt61terra", "gpt6sol", "gpt6luna",
                                                             "gpt56sol", "gpt56terra", "gpt56luna"]


def test_catalog_slugs_that_cannot_be_types_are_skipped():
    entry = {"visibility": "list", "supported_reasoning_levels": ["low", "high"]}
    models = parse_catalog({"models": [
        {**entry, "slug": "gpt-6.2-sol", "priority": 1},
        {**entry, "slug": "codex-mini", "priority": 2},  # no version: never a type
        {**entry, "slug": "gpt-7", "priority": 3},  # a version without a variant is a type
        {**entry, "slug": "GPT-7-Sol", "priority": 4},  # uppercase
        {**entry, "slug": "gpt-7-sol-fast", "priority": 5},  # two-part variant
    ]})
    assert list(models) == ["gpt-6.2-sol", "gpt-7"]
    assert models["gpt-7"]["variant"] == "" and models["gpt-7"]["display"] == "gpt 7"
    with pytest.raises(ValueError):
        parse_catalog({"models": [{**entry, "slug": "codex-mini", "priority": 1}]})


@pytest.mark.parametrize("data", [
    {}, {"models": []}, {"models": "x"},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": "1", "supported_reasoning_levels": ["low"]}]},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": 1, "supported_reasoning_levels": []}]},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": 1, "supported_reasoning_levels": ["low", "low"]}]},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": 1, "supported_reasoning_levels": ["Low"]}]},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": 1}]},
    {"models": [{"slug": "gpt-6-sol", "visibility": "list", "priority": 1, "supported_reasoning_levels": ["low"]},
                {"slug": "gpt-6-sol", "visibility": "list", "priority": 2, "supported_reasoning_levels": ["low"]}]},
])
def test_malformed_catalogs_are_refused(data):
    with pytest.raises(ValueError):
        parse_catalog(data)


def test_a_catalog_with_many_models_is_not_capped_at_the_v1_seed_keys():
    levels = ["max", "xhigh", "high", "medium", "low"]
    data = {"models": [{"slug": f"gpt-{n}-sol", "visibility": "list", "priority": n, "supported_reasoning_levels": levels}
                       for n in range(1, 31)]}
    assert sum(len(model["efforts"]) for model in parse_catalog(data).values()) == 150


def test_the_cache_directory_is_the_versioned_one(isolated_home):
    assert model_catalog.cache_path("codex") == isolated_home / ".cache" / "kankan" / "v2" / "codex-models.json"
