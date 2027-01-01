from pathlib import Path

import pytest

from kankan import agy_catalog


def test_catalog_names_and_efforts():
    text = (Path(__file__).parent / "fixtures/models/agy-models.tsv").read_text()
    models, skipped, colliding, unnamed = agy_catalog.parse_all(text)
    assert not skipped and not colliding and not unnamed
    assert models["claude-opus-5-5-high"]["name"] == "opus55"
    assert models["gemini-3-8-flash-medium"]["version_key"] == [3, 8]
    assert models["orchestrator"]["efforts"] == ["default"]


def test_skips_duplicates_collisions_and_invalid_names():
    text = ("gemini-4-flash-high\tFirst\n"
            "gemini.4.flash.high\tSecond\n"
            "bad--model\tBad\n"
            "duplicate\tOne\n"
            "duplicate\tTwo\n")
    models, skipped, colliding, unnamed = agy_catalog.parse_all(text)
    assert not models
    assert set(colliding) == {"gemini-4-flash-high", "gemini.4.flash.high"}
    assert "bad--model" in unnamed
    assert dict(skipped)["duplicate"] == "duplicate model id"


@pytest.mark.parametrize("text", ["", "one column", "a\tb\tc", "a\t"])
def test_malformed_catalog(text):
    with pytest.raises(ValueError):
        agy_catalog.parse_all(text)


def test_unconvertible_digit_and_reserved_variant_leave_other_models_usable():
    models, skipped, _, unnamed = agy_catalog.parse_all(
        "gemini-²-flash-high\tSuperscript\n"
        "gemini-4-base-low\tReserved\n"
        "gemini-4a-flash-high\tMixed\n"
        "gemini-4-flash-low\tValid\n"
    )
    assert set(models) == {"gemini-4a-flash-high", "gemini-4-flash-low"}
    assert models["gemini-4a-flash-high"]["variant"] == "4aflash"
    assert set(unnamed) == {"gemini-²-flash-high", "gemini-4-base-low"}
    assert len(skipped) == 2


def test_catalog_cache_names_and_selection_survive_reload(isolated_home):
    import json
    import time

    from kankan import adapters, model_catalog

    models, skipped, colliding, unnamed = agy_catalog.parse_all(
        "gemini-4-flash-high\tFlash high\n"
        "gemini-4-flash-low\tFlash low\n"
        "bad--model\tBad\n"
    )
    model_catalog._save("agy", {
        "version": "1", "source": "command", "models": models, "observed_at": time.time_ns(),
        "protocol": "agy-tsv", "skipped": [list(row) for row in skipped],
        "colliding": colliding, "unnamed": unnamed, "ok_at": time.time_ns(),
    })
    config = isolated_home / ".config" / "kankan" / "agents.json"
    config.parent.mkdir(parents=True, exist_ok=True)
    config.write_text(json.dumps({"agy": {"names": {
        "gemini-4-flash-high": {"name": "spark"},
        "bad--model": {"name": "rescued", "effort": "low"},
    }}}))
    agy = adapters.load_adapter(None, "agy")
    agy3p = adapters.load_adapter(None, "agy3p")
    loaded = {"agy": agy, "agy3p": agy3p}
    selected = model_catalog.parse_type("agy-spark-high", loaded)
    reloaded = model_catalog.parse_type("agy-spark-high", {"agy": adapters.load_adapter(None, "agy")})
    assert selected.model == reloaded.model == "gemini-4-flash-high"
    # bad--model is not in agy's model_families, so agy's names entry rescues it under agy3p
    assert model_catalog.parse_type("agy3p-rescued-low", loaded).model == "bad--model"
    with pytest.raises(Exception, match="offers no model `rescued`"):
        model_catalog.parse_type("agy-rescued-low", {"agy": agy})
    assert model_catalog.cache_path("agy3p") == model_catalog.cache_path("agy")
    assert model_catalog.cached("agy3p") == model_catalog.cached("agy")
    assert model_catalog.cached("agy")["protocol"] == "agy-tsv"
