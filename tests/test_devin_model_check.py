"""The model check of a Devin combination (devin-harness T§9, F§9, F§12 test 13): a one-shot request in a private
home that holds only the credentials link, so none of the user's instruction files reach it."""

import json
import os
from pathlib import Path

from kankan import boardsettings
from kankan.adapters import load_adapter
from kankan.model_catalog import parse_type
from kankan.modelcheck import check_sandbox
from tests.helpers import enable_devin

CREDENTIALS = ".local/share/devin/credentials.toml"


def user_home() -> Path:
    home = Path(os.environ["HOME"])
    (home / CREDENTIALS).parent.mkdir(parents=True)
    (home / CREDENTIALS).write_text('token = "secret-token-1234"\n')
    (home / ".claude").mkdir()
    (home / ".claude" / "CLAUDE.md").write_text("Print a sentence in every answer.\n")
    return home


def test_the_sandbox_links_only_the_credentials_into_a_private_home(agent_path):
    enable_devin(agent_path)
    home = user_home()
    adapter = load_adapter(None, "devin")
    sandbox = check_sandbox(adapter.model_check_home)
    try:
        private = Path(sandbox.env["HOME"])
        assert private != home and private == Path(sandbox.home.name)
        link = private / CREDENTIALS
        assert link.is_symlink() and link.resolve() == (home / CREDENTIALS).resolve()
        assert sorted(p.name for p in private.iterdir()) == [".local"]
        assert not (private / ".claude").exists()
        assert "secret-token-1234" in sandbox.secrets
        assert sandbox.redact("error: bad token secret-token-1234") == "error: bad token [redacted]"
    finally:
        sandbox.cleanup()


def test_the_sandbox_drops_the_inherited_xdg_roots(agent_path, monkeypatch, tmp_path):
    enable_devin(agent_path)
    user_home()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    sandbox = check_sandbox(load_adapter(None, "devin").model_check_home)
    try:
        assert "XDG_CONFIG_HOME" not in sandbox.env and "XDG_DATA_HOME" not in sandbox.env
    finally:
        sandbox.cleanup()


def test_the_check_runs_devin_in_that_home_with_the_model_uid_and_no_effort(agent_path, tmp_path, monkeypatch):
    enable_devin(agent_path)
    home = user_home()
    homes, calls = tmp_path / "homes.txt", tmp_path / "calls.txt"
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"probe_homes": str(homes), "probe_calls": str(calls)}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    adapter = load_adapter(None, "devin")
    agent_type = parse_type("devin-swe21-medium", {"devin": adapter})
    entry = boardsettings._run_check(adapter, agent_type, "fake-v1", force=True, login_entry=None)
    assert entry is not None and entry["status"] == "ok" and entry["effort"] == "medium"
    [seen] = homes.read_text().split()
    assert seen != str(home) and Path(seen).name.startswith("kankan-model-home-")
    argv = calls.read_text().split()
    assert argv[argv.index("--model") + 1] == "swe-2-1-medium" and "--effort" not in argv
    assert "--permission-mode" in argv and argv[argv.index("--permission-mode") + 1] == "normal"


def test_an_unrecognized_failure_is_retried_and_never_a_rejection(agent_path):
    """devin-harness T§9: Devin's checks are classified, so a failed exit that names no rejection (a logout before the
    login check confirms it, a network error) is `failed`, checked again, rather than a lasting rejection."""
    import dataclasses
    enable_devin(agent_path)
    user_home()
    adapter = dataclasses.replace(load_adapter(None, "devin"), model_check=["sh", "-c", "echo boom; exit 3"])
    assert boardsettings.classified(adapter)
    agent_type = parse_type("devin-swe21-medium", {"devin": adapter})
    entry = boardsettings._run_check(adapter, agent_type, "fake-v1", force=True, login_entry=None)
    assert entry is not None and entry["status"] == "failed" and "retry_at" in entry
