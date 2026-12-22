import json
import time

import pytest

from kankan.adapters import classify, last_submitted_prompt, load_adapter
from tests.helpers import enable_devin

pytestmark = pytest.mark.tmux


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return False


@pytest.mark.parametrize("agent_type", ["claude", "codex"])
def test_fake_agent_reaches_ready_and_runs_command(tmux_server, tmp_path, agent_path, agent_type):
    log = tmp_path / "agent.log"
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"trust": True, "log": str(log), "steps": [
        {"shell": "echo hi > out.txt", "screen": "working", "sleep": 1.5}]}))
    adapter = load_adapter(None, agent_type)
    tmux_server.new_session("fa", str(tmp_path), [agent_type, "--scenario", str(scenario)])
    pane = tmux_server.pane_of_session("fa")
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "trust"), tmux_server.capture(pane)
    tmux_server.send_keys(pane, classify(adapter, tmux_server.capture(pane)).answer)
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "ready")
    tmux_server.paste(pane, "do the task", "Enter")
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "working")
    assert wait_for(lambda: (tmp_path / "out.txt").exists())
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "ready")
    events = [json.loads(l)["event"] for l in log.read_text().splitlines()]
    assert events[0] == "start" and "input" in events and "shell" in events


def events_of(log, name):
    if not log.exists():
        return []
    return [e for e in (json.loads(l) for l in log.read_text().splitlines()) if e["event"] == name]


def start_draft_devin(tmux_server, tmp_path, agent_path, **options):
    """The scripted Devin with a retained, editable draft (fake_agent.py, "Devin draft mode") at its ready screen."""
    enable_devin(agent_path)
    log = tmp_path / "agent.log"
    scenario = tmp_path / "scenario.json"
    scenario.write_text(json.dumps({"devin_draft": True, "log": str(log),
                                    "steps": [{"screen": "working", "sleep": 0.5}], **options}))
    adapter = load_adapter(None, "devin")
    tmux_server.new_session("fd", str(tmp_path), ["devin", "--scenario", str(scenario)])
    pane = tmux_server.pane_of_session("fd")
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "ready"), tmux_server.capture(pane)
    return adapter, pane, log


def test_devin_draft_retained_after_ignored_submits_and_echoed_on_submit(tmux_server, tmp_path, agent_path):
    adapter, pane, log = start_draft_devin(tmux_server, tmp_path, agent_path, ignore_submits=2)
    tmux_server.paste(pane, "Run the current task.", "Enter")
    assert wait_for(lambda: len(events_of(log, "submit_ignored")) == 1), tmux_server.capture(pane)
    screen = tmux_server.capture(pane)
    assert "❭ Run the current task." in screen and "┃ Run the current task." not in screen
    assert classify(adapter, screen).state != "ready"
    assert not events_of(log, "input")
    tmux_server.send_keys(pane, ["Enter"])  # a manual keypress: ignored once more
    assert wait_for(lambda: len(events_of(log, "submit_ignored")) == 2)
    assert not events_of(log, "input")
    tmux_server.send_keys(pane, ["Enter"])  # the third submit goes through
    assert wait_for(lambda: events_of(log, "input"))
    assert events_of(log, "input")[0]["line"] == "Run the current task."
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "ready")
    screen = tmux_server.capture(pane)
    assert "┃ Run the current task." in screen
    assert last_submitted_prompt(adapter, screen) == "Run the current task."
    assert "❭ Run the current task." not in screen
    assert len(events_of(log, "paste")) == 1


def test_devin_draft_is_editable_and_pasting_appends(tmux_server, tmp_path, agent_path):
    adapter, pane, log = start_draft_devin(tmux_server, tmp_path, agent_path, ignore_submits=1)
    tmux_server.paste(pane, "abc", "Enter")
    assert wait_for(lambda: len(events_of(log, "submit_ignored")) == 1)
    tmux_server.send_keys(pane, ["BSpace", "d"])
    assert wait_for(lambda: "❭ abd" in tmux_server.capture(pane)), tmux_server.capture(pane)
    tmux_server.paste(pane, "X", None)  # pasted into the retained draft: joined to it
    assert wait_for(lambda: "❭ abdX" in tmux_server.capture(pane)), tmux_server.capture(pane)
    assert events_of(log, "paste")[-1]["joined"] is True
    tmux_server.send_keys(pane, ["Enter"])
    assert wait_for(lambda: events_of(log, "input"))
    assert events_of(log, "input")[0]["line"] == "abdX"


def test_devin_draft_ignored_submits_per_draft_and_within_window(tmux_server, tmp_path, agent_path):
    # the list gives the ignored submits of each successive draft; the first has none, the second one
    adapter, pane, log = start_draft_devin(tmux_server, tmp_path, agent_path, ignore_submits=[0, 1])
    tmux_server.paste(pane, "first", "Enter")
    assert wait_for(lambda: len(events_of(log, "input")) == 1)
    assert wait_for(lambda: classify(adapter, tmux_server.capture(pane)).state == "ready")
    assert not events_of(log, "submit_ignored")
    tmux_server.paste(pane, "second", "Enter")
    assert wait_for(lambda: len(events_of(log, "submit_ignored")) == 1)
    tmux_server.send_keys(pane, ["Enter"])
    assert wait_for(lambda: len(events_of(log, "input")) == 2)
    assert [e["line"] for e in events_of(log, "input")] == ["first", "second"]


def test_devin_draft_multiline_paste_and_submit_within_window(tmux_server, tmp_path, agent_path):
    adapter, pane, log = start_draft_devin(tmux_server, tmp_path, agent_path, ignore_submit_within=1.5)
    tmux_server.paste(pane, "line one\nline two", "Enter")  # Enter right after the paste: too soon, ignored
    assert wait_for(lambda: len(events_of(log, "submit_ignored")) == 1)
    assert events_of(log, "submit_ignored")[0]["too_soon"] is True
    screen = tmux_server.capture(pane)
    assert "❭ line one" in screen and "  line two" in screen
    time.sleep(1.6)
    tmux_server.send_keys(pane, ["Enter"])
    assert wait_for(lambda: events_of(log, "input"))
    assert events_of(log, "input")[0]["line"] == "line one\nline two"
