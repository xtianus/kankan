"""Launcher behaviour around start and delivery, independent of the tmux reader."""

from types import SimpleNamespace

import pytest

from kankan import messages, seats
from kankan.adapters import Classification, load_adapter
from kankan.launcher import Launcher


@pytest.fixture
def launcher(kproject):
    launcher = Launcher(kproject, load_adapter(kproject.paths, "claude"), SimpleNamespace(), "claude")
    launcher.lease = seats.acquire(kproject, "claude")
    launcher.state = "idle"
    return launcher


@pytest.mark.parametrize("fresh", [True, False])
def test_assign_skips_new_conversation_only_for_fresh_agent(launcher, monkeypatch, fresh):
    launcher.fresh_agent = fresh
    monkeypatch.setattr(launcher, "flush_assignment", lambda cls: None)
    launcher.assign({"id": "test", "card": "card"}, Classification("ready"))
    assert launcher.pending_writes == ([messages.PROMPT] if fresh else ["/clear", messages.PROMPT])


def test_stop_after_prompt_keeps_assignment(launcher, monkeypatch):
    launcher.task = {"id": "test", "card": "card"}
    launcher.pending_writes = [messages.PROMPT]
    launcher.prompt_sent = True
    monkeypatch.setattr(launcher, "stop_requested", lambda: True)
    monkeypatch.setattr(launcher, "release_on_stop", lambda task: pytest.fail("the prompt was already sent"))
    assert launcher.idle(Classification("ready")) is False
    assert launcher.state == "working"
    assert launcher.task["id"] == "test"
    assert not launcher.pending_writes
