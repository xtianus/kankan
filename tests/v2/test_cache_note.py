"""The prompt cache's expiry and the cache note (agents technical §5.7, workflow technical §20.4), ported from the
expiry cases of ``tests/test_qapool_expiry.py`` to ``kankan.v2.promptcache``: exact readings of the current agent
process, estimates from the last turn's end, and the note of a comment posted mid-turn (now plus the lifetime)."""
import os
import time

import pytest

from kankan import procutil
from kankan.config import atomic_write_json
from kankan.v2 import boardsettings, instances, messages, promptcache
from kankan.v2.instancestate import instances_dir, update_state
from tests.v2.agent_helpers import configure
from tests.v2.helpers import bind_project_v2

INSTANCE = "impl-claude-1"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    return project


def adapter(project, harness):
    return boardsettings.adapters_for(project)[harness]


def reading(project, expires_at, pid=None, start=None, instance=INSTANCE):
    pid = pid or os.getpid()
    atomic_write_json(instances_dir(project.paths) / f"{instance}.cache.json",
                      {"expires_at": expires_at, "ttl": "1h",
                       "agent": {"pid": pid, "start": start or procutil.start_time(pid)}, "read_at": time.time()})


def turn_ended(project, when, instance=INSTANCE):
    update_state(project.paths, instance, lambda s: setattr(s, "turn_ended_at", when))


def clock_text(when):
    return time.strftime("%H:%M", time.localtime(when))


def test_expiry_exact_for_the_current_process(project):
    claude = adapter(project, "claude")
    instances.write_proc(project, INSTANCE, agent=os.getpid())
    reading(project, time.time() + 600)
    when, exact = promptcache.expiry(project, INSTANCE, claude)
    assert exact and abs(when - (time.time() + 600)) < 5 and promptcache.warm(project, INSTANCE, claude)
    reading(project, time.time() - 1)  # a past expiry means cold
    assert promptcache.expiry(project, INSTANCE, claude)[1] and not promptcache.warm(project, INSTANCE, claude)


def test_reading_of_a_previous_process_is_ignored(project):
    claude = adapter(project, "claude")
    lifetime = promptcache.lifetime_seconds(claude)
    instances.write_proc(project, INSTANCE, agent=os.getpid())
    reading(project, time.time() + 600, start=1)  # another process with the same pid
    assert promptcache.expiry(project, INSTANCE, claude) == (None, False)
    ended = time.time() - 60
    turn_ended(project, ended)
    when, exact = promptcache.expiry(project, INSTANCE, claude)
    assert not exact and abs(when - (ended + lifetime)) < 1
    reading(project, None)  # no request yet: estimated
    assert promptcache.expiry(project, INSTANCE, claude)[1] is False


def test_expiry_estimated_from_the_turn_end_without_a_reporter(project):
    codex = adapter(project, "codex")
    lifetime = promptcache.lifetime_seconds(codex)
    instances.write_proc(project, "impl-codex-1", agent=os.getpid())
    reading(project, time.time() + 6000, instance="impl-codex-1")  # no reporter: a reading never counts
    ended = time.time() - 100
    turn_ended(project, ended, instance="impl-codex-1")
    when, exact = promptcache.expiry(project, "impl-codex-1", codex)
    assert not exact and abs(when - (ended + lifetime)) < 1
    assert promptcache.warm(project, "impl-codex-1", codex)
    assert not promptcache.warm(project, "impl-codex-1", codex, now=ended + lifetime + 1)


def test_cold_without_a_finished_turn(project):
    claude = adapter(project, "claude")
    assert promptcache.expiry(project, INSTANCE, claude) == (None, False)
    assert not promptcache.warm(project, INSTANCE, claude)


def test_cache_note_mid_turn_uses_now_plus_lifetime(project, monkeypatch):
    """Workflow T§20.4: an answer posted mid-turn (by `kankan answer`) estimates ``now + lifetime``, not the end of the
    previous turn; a comment the launcher posts after the turn uses ``turn_ended_at + lifetime``; an exact reading in
    the future wins over both."""
    monkeypatch.setattr(promptcache, "zone_name", lambda: "Europe/Rome")
    codex = adapter(project, "codex")
    lifetime = promptcache.lifetime_seconds(codex)
    now = time.time()
    ended = now - 20 * 60  # the previous turn ended long ago: its estimate would be 20 minutes early
    turn_ended(project, ended, instance="impl-codex-1")
    estimated = messages.CACHE_ESTIMATED
    mid = promptcache.note_text(project, "impl-codex-1", codex, mid_turn=True, now=now)
    assert mid == estimated.format(time=clock_text(now + lifetime), zone="Europe/Rome")
    after = promptcache.note_text(project, "impl-codex-1", codex, mid_turn=False, now=now)
    assert after == estimated.format(time=clock_text(ended + lifetime), zone="Europe/Rome")
    fresh = promptcache.note_text(project, "impl-codex-2", codex, mid_turn=False, now=now)  # no turn end yet
    assert fresh == estimated.format(time=clock_text(now + lifetime), zone="Europe/Rome")
    claude = adapter(project, "claude")
    instances.write_proc(project, INSTANCE, agent=os.getpid())
    reading(project, now + 300)
    exact = promptcache.note_text(project, INSTANCE, claude, mid_turn=True, now=now)
    assert exact == messages.CACHE_EXACT.format(time=clock_text(now + 300), zone="Europe/Rome")
    reading(project, now - 5)  # a past reading: the mid-turn estimate
    assert promptcache.note_text(project, INSTANCE, claude, mid_turn=True, now=now) == \
        estimated.format(time=clock_text(now + promptcache.lifetime_seconds(claude)), zone="Europe/Rome")


def test_an_answer_carries_the_mid_turn_note(project, fake_trello, monkeypatch):
    """The last part of `kankan answer` ends with the mid-turn note of the holder's harness."""
    from kankan.v2 import qa, qa_answer
    from tests.v2.agent_helpers import Agents
    from tests.v2.test_qa_answer import question
    monkeypatch.setattr(promptcache, "zone_name", lambda: "UTC")
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = question(project, fake_trello)
        fake_trello.user_comment(card["id"], "why?")
        agent = agents.activate(card, "impl", kind="question")
        turn_ended(project, time.time() - 50 * 60, instance=agent.instance)
        token = qa.first(project, agent.lease, agent.state().task)
        before = time.time()
        qa_answer.run(qa_answer.Holding(project, agent.lease, agent.state().task), token, "Because.", "answer")
        lifetime = promptcache.lifetime_seconds(adapter(project, agent.lease.harness))
        texts = [t for t in fake_trello.card_comments(card["id"]) if t.startswith("Because.")]
        expected = {messages.CACHE_ESTIMATED.format(time=clock_text(at + lifetime), zone="UTC")
                    for at in (before, time.time())}
        assert len(texts) == 1 and any(note in texts[0] for note in expected), texts
    finally:
        agents.release_all()
