"""Exercise the fake's status output independently from the launcher."""

import json
import re
import subprocess
import sys
from pathlib import Path


FAKE_AGENT = Path(__file__).parent / "fakes" / "fake_agent.py"
STATUS = re.compile(r"\x1b\]7501;state=([^:]+):app=codex\x07")


def run_fake(tmp_path, scenario, input_text):
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps(scenario))
    result = subprocess.run(
        [sys.executable, str(FAKE_AGENT), "--type=codex", "--scenario", str(scenario_path)],
        input=input_text, capture_output=True, text=True, check=True, timeout=5,
    )
    return result.stdout


def test_codex_splash_discards_input_before_status(tmp_path):
    log = tmp_path / "agent.log"
    output = run_fake(tmp_path, {"status": True, "splash": 0.05, "log": str(log)}, "too early\n")
    assert output.index("? for shortcuts") < output.index("← for agents") < output.index("state=idle")
    assert STATUS.findall(output) == ["idle", "clear"]
    assert all(json.loads(line)["event"] != "input" for line in log.read_text().splitlines())


def test_codex_status_controls_prompt_delivery(tmp_path):
    output = run_fake(tmp_path, {
        "status": True, "startup_blip": 0.01, "status_values": {"done": "another_done"},
        "steps": [{"drop_prompt": True}, {"silent_work": True, "sleep": 0}, {"sleep": 0}],
    }, "dropped\nsilent work\nregular work\n/exit\n")
    assert STATUS.findall(output) == ["idle", "working", "idle", "another_done", "working", "another_done", "clear"]
    assert output.count("• Working") == 2


def test_codex_new_conversation_states_only_changes(tmp_path):
    """Codex 0.174: `/new` after a turn states idle, the dialog's answer nothing, a second `/new` nothing."""
    output = run_fake(tmp_path, {"status": True, "steps": [{"sleep": 0}]}, "work\n/new\n\n/new\n\n/exit\n")
    assert STATUS.findall(output) == ["idle", "working", "done", "idle", "clear"]
    assert output.count("Where should the new conversation run?") == 2
