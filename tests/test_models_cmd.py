import pytest

from kankan import models_cmd
from kankan.errors import KankanError, Status
from tests.helpers import enable_devin


def test_free_catalog(agent_path):
    enable_devin(agent_path)
    rows, text = models_cmd.models(None, "devin", True)
    assert rows and all(row["cost"] == "free" for row in rows)
    assert all(row["type"] in text for row in rows)
    assert set(rows[0]) == {"uid", "type", "display", "cost", "kind", "cost_tier", "cost_summary"}


def test_unread_catalog(agent_path):
    enable_devin(agent_path, catalog=None)
    with pytest.raises(KankanError) as error:
        models_cmd.models(None, "devin", False)
    assert error.value.status == Status.CONFIG_ERROR


def test_cli_free_catalog_excludes_skipped(agent_path, capsys):
    import json
    import time
    from pathlib import Path
    from kankan import cli, devin_catalog, model_catalog
    enable_devin(agent_path, catalog=None)
    fixture = Path(__file__).parent / 'fixtures' / 'models' / 'devin-models.json'
    data = json.loads(fixture.read_text())
    family = next(f for f in data['families'] if f['family_uid'] == 'fusion')
    family['variants'].append({'model_uid': 'fusion-unknown-sidekick-none', 'label': 'Unknown', 'cost_tier': 'High cost'})
    models, skipped = devin_catalog.parse(data)
    model_catalog._save('devin', {'version': 'fake-v1', 'source': 'command', 'models': models,
                                 'observed_at': time.time_ns(), 'protocol': 'devin-json',
                                 'skipped': [list(item) for item in skipped], 'ok_at': time.time_ns()})
    assert cli.main(['adapter', 'models', 'devin', '--json']) == 0
    assert 'needs a name' in capsys.readouterr().out
    assert cli.main(['adapter', 'models', 'devin', '--free', '--json']) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope['data'] and all(row['cost'] == 'free' for row in envelope['data'])


def test_cost_details_in_text_and_json(agent_path):
    enable_devin(agent_path)
    rows, text = models_cmd.models(None, "devin", False)
    row = next(row for row in rows if row["cost_summary"] and row["cost_tier"])
    assert row["cost_tier"]
    width = max(len(r["type"]) for r in rows)
    assert f'{row["type"]:<{width}}  ' + "  ".join((row["uid"], row["cost"], row["cost_tier"], row["cost_summary"])) in text


def test_catalog_alignment(agent_path):
    enable_devin(agent_path)
    rows, text = models_cmd.models(None, "devin", False)
    width = max(len(row["type"]) for row in rows)
    lines = text.splitlines()
    assert len(lines) == len(rows)
    for row, line in zip(rows, lines):
        assert line.startswith(f'{row["type"]:<{width}}  {row["uid"]}  ')


def test_skipped_alignment_and_json(agent_path, monkeypatch, capsys):
    import json
    from kankan import adapters, cli

    enable_devin(agent_path)
    adapter = adapters.load_adapter(None, "devin")
    adapter.catalog_skipped = [["unknown-model", "unknown family"]]
    monkeypatch.setattr(adapters, "load_adapter", lambda *args: adapter)
    rows, text = models_cmd.models(None, "devin", False)
    offered = rows[:-1]
    width = max(len(row["type"]) for row in offered)
    assert text.splitlines()[-1] == " " * (width + 2) + "unknown-model  needs a name: unknown family"
    keys = {"uid", "type", "display", "cost", "kind", "cost_tier", "cost_summary"}
    assert all(set(row) == keys for row in offered)
    assert rows[-1] == {"uid": "unknown-model", "type": None, "display": None, "cost": None,
                        "kind": None, "cost_tier": None, "cost_summary": None, "reason": "unknown family"}
    assert cli.main(["adapter", "models", "devin"]) == 0
    assert capsys.readouterr().out.rstrip("\n") == text
    assert cli.main(["adapter", "models", "devin", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == rows
    free_rows, free_text = models_cmd.models(None, "devin", True)
    free_width = max(len(row["type"]) for row in free_rows)
    assert max(len(row["type"]) for row in offered if row["cost"] != "free") > free_width
    assert free_width < width
    assert len(free_text.splitlines()) == len(free_rows)
    for row, line in zip(free_rows, free_text.splitlines()):
        assert row["cost"] == "free"
        assert line.startswith(f'{row["type"]:<{free_width}}  {row["uid"]}  ')
    assert "unknown-model" not in free_text


def test_skipped_only_alignment(agent_path, capsys):
    import time
    from kankan import cli, model_catalog

    enable_devin(agent_path, catalog=None)
    model_catalog._save("devin", {"version": "fake-v1", "source": "command", "models": {},
                                  "observed_at": time.time_ns(), "protocol": "devin-json",
                                  "skipped": [["unknown-model", "unknown family"]], "ok_at": time.time_ns()})
    rows, text = models_cmd.models(None, "devin", False)
    assert len(rows) == 1
    assert text == "unknown-model  needs a name: unknown family"
    assert cli.main(["adapter", "models", "devin"]) == 0
    assert capsys.readouterr().out.rstrip("\n") == text


def test_non_catalog_alignment(agent_path):
    rows, text = models_cmd.models(None, "claude", False)
    width = max(len(row["type"]) for row in rows)
    assert len(text.splitlines()) == len(rows)
    for row, line in zip(rows, text.splitlines()):
        assert line == f'{row["type"]:<{width}}  {row["uid"]}  -'


def test_agy_catalog_has_no_cost_and_free_excludes_it(monkeypatch):
    from kankan import adapters, agy_catalog

    adapter = adapters.load_adapter(None, "agy")
    adapter.models, _, _, _ = agy_catalog.parse_all("gemini-4-flash-high\tFlash\n")
    monkeypatch.setattr(adapters, "load_adapter", lambda *args: adapter)
    rows, text = models_cmd.models(None, "agy", False)
    assert rows[0]["cost"] is None and rows[0]["kind"] is None
    assert text == "agy-gemini4flash-high  gemini-4-flash-high  Flash"
    assert models_cmd.models(None, "agy", True) == ([], "")


def test_agy_and_agy3p_split_the_fixture_catalog(agent_path):
    from kankan import model_catalog
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    agy_rows, _ = models_cmd.models(None, "agy", False)
    agy3p_rows, _ = models_cmd.models(None, "agy3p", False)
    agy_uids = {row["uid"] for row in agy_rows}
    agy3p_uids = {row["uid"] for row in agy3p_rows}
    cached = model_catalog.cached("agy")
    assert cached is not None
    assert not (agy_uids & agy3p_uids)
    assert agy_uids | agy3p_uids == set(cached["models"])
    assert "orchestrator" in agy_uids and "orchestrator" not in agy3p_uids
    assert agy3p_uids == {"claude-opus-5-5-high", "claude-sonnet-5-5-medium"}
    assert all(row["type"].startswith("agy-") for row in agy_rows)
    assert all(row["type"].startswith("agy3p-") for row in agy3p_rows)


@pytest.mark.parametrize("catalog, expected", [
    ("uninstalled", "the agy3p harness is not installed"),
    (None, "agy's catalog has not been read yet"),
    ("tests/fixtures/models/agy-gemini-models.tsv",
     "the agy3p harness is not available: Antigravity offers no Claude or GPT model to this account"),
])
def test_agy3p_refusals(agent_path, catalog, expected):
    from tests.helpers import enable_agy

    if catalog != "uninstalled":
        enable_agy(agent_path, catalog=catalog)
    with pytest.raises(KankanError) as error:
        models_cmd.models(None, "agy3p", False)
    assert error.value.status == Status.CONFIG_ERROR
    assert error.value.message == expected
