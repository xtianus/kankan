"""Helpers to run the real supervisor → launcher → fake agent chain in a private tmux server."""

import json
import os
import secrets
import sys
import time
from pathlib import Path

from kankan.config import read_json
from kankan.tmux import session_name


def wait_for(predicate, timeout=20.0, interval=0.2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(interval)
    return False


def agent_events(log: Path):
    if not log.exists():
        return []
    return [json.loads(line) for line in log.read_text().splitlines() if line.strip()]


def agent_inputs(log: Path):
    """The lines the fake agent received, in order."""
    return [e["line"] for e in agent_events(log) if e["event"] == "input"]
