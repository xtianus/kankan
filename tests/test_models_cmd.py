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
    assert "  ".join((row["uid"], row["type"], row["cost"], row["cost_tier"], row["cost_summary"])) in text
