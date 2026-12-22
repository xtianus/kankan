"""Unrecognized screens and `keys:` answers (agents technical §5.9, functional §5.7; AF§12 test 14), in-process with
a fake tmux and virtual time, plus known dialogs and the trust window (AF§12 test 20)."""
import dataclasses
import json
import os

import pytest

from kankan.refstore import card_ref
from kankan import alerts, boardsettings, instancestate, screenwatch, stopall
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.config import save_config
from tests.helpers import bind_project, enable_devin
from tests.launcher_fakes import DraftTmux, make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
DEVIN = "devin-swe21-medium"
PROMPT = "Run the current kankan task (kankan-implementation skill)."


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, screen_blocked_minutes=1)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launchers(project, agent_path):
    made = []

    def make(name="impl-claude-1", **kwargs):
        if kwargs.get("harness") == "devin":
            enable_devin(agent_path)
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def reserve(project, card, instance, assignment, kind="task", holder_type=CLAUDE):
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", kind=kind, holder=instance,
                    holder_type=holder_type, assignment=assignment, held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))


def labels_of(fake, card_id):
    return fake.state["cards"][card_id]["idLabels"]


def comments(fake, card_id, text):
    return [c for c in fake.card_comments(card_id) if text in c]


def failing(*args, **kwargs):
    raise KankanError(Status.NETWORK_ERROR, "Trello timed out")


def blocked_on_clear(project, fake, launcher, title="Task", kind="task"):
    """A task activated whose `/clear` opens an unrecognized dialog, which stays for 70 s: blocked."""
    card = fake.add_card(project.cfg.lists["impl"], title)
    reserve(project, card, launcher.instance, card["id"][-16:].rjust(16, "0"), kind=kind)

    def react(text):
        if text == "/clear":
            launcher.tmux.show("unknown")
    launcher.tmux.on_paste = react
    run_steps(launcher, 75)
    return card


def test_screen_blocked_error_removed_on_recovery(project, fake, launchers):
    """Blocked after ``screen_blocked_minutes``: `Error` (cause ``screen``) and one comment quoting the screen and,
    the dialog having appeared right after it, kankan's last write; recognized again: the `Error` removed, the
    recovery comment, and the pending prompt sent on the ready screen."""
    launcher = launchers()
    card = blocked_on_clear(project, fake, launcher)
    error = project.cfg.labels["error"]
    assert error in labels_of(fake, card["id"])
    blocked = comments(fake, card["id"], "shows a screen kankan does not recognize")
    assert len(blocked) == 1 and "Press any key to continue..." in blocked[0]
    assert "kankan's last write to the agent was `/clear` less than a minute before the screen appeared" in blocked[0]
    assert "keys:" in blocked[0] and launcher.tmux.pastes == ["/clear"]
    run_steps(launcher, 20)
    assert len(comments(fake, card["id"], "shows a screen kankan does not recognize")) == 1
    launcher.tmux.show("ready")
    run_steps(launcher, 4)
    assert error not in labels_of(fake, card["id"])
    assert comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")
    assert launcher.tmux.pastes == ["/clear", PROMPT]


def test_recognition_without_publication_clears_the_active_block_and_keeps_recovery_metadata(
        project, fake, launchers):
    """A recognized screen is no longer an active block even while board publication is disabled; the episode's
    metadata stays, so the ordinary recovery publication can finish when publication is enabled again."""
    launcher = launchers()
    card = blocked_on_clear(project, fake, launcher)
    before = instancestate.load_state(project.paths, launcher.instance).screen_blocked
    assert before is not None and before["blocked"] is True
    launcher.tmux.show("ready")
    assert screenwatch.step(launcher, launcher.screen(), publish=False) is False
    episode = instancestate.load_state(project.paths, launcher.instance).screen_blocked
    assert episode == {**before, "blocked": False}
    assert project.cfg.labels["error"] in labels_of(fake, card["id"])
    assert not comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")
    assert screenwatch.step(launcher, launcher.screen()) is False
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked is None
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")


def test_failed_recovery_clears_the_active_block_keeps_metadata_and_leaves_stop_diagnosis_to_delivery(
        project, fake, launchers, monkeypatch):
    """A board failure during recovery does not make the recognized screen blocked again: the metadata needed to
    retry the removal and comment stays, while stop reporting can show a current delivery failure instead."""
    launcher = launchers()
    card = blocked_on_clear(project, fake, launcher)
    before = instancestate.load_state(project.paths, launcher.instance).screen_blocked
    assert before is not None and before["blocked"] is True
    real_comment = project.trello.comment_once
    monkeypatch.setattr(project.trello, "comment_once", failing)
    launcher.tmux.show("ready")
    assert screenwatch.step(launcher, launcher.screen()) is False
    episode = instancestate.load_state(project.paths, launcher.instance).screen_blocked
    assert episode == {**before, "blocked": False}
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert not comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "delivery", {
        "kind": "forward", "attempt": 2, "n": 1, "failed": True, "label_set": True, "devin": True}))
    assert "delivery failed" in stopall._state_line(project, launcher.instance)
    monkeypatch.setattr(project.trello, "comment_once", real_comment)
    assert screenwatch.step(launcher, launcher.screen()) is False
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked is None
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")


def test_last_write_line_only_within_a_minute_and_user_removed_error_not_set_again(project, fake, launchers):
    launcher = launchers()
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reserve(project, card, launcher.instance, "a" * 16)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text == PROMPT else None
    run_steps(launcher, 6)
    assert launcher.state == "working"
    run_steps(launcher, 70)  # the agent works more than a minute after the prompt, then the dialog appears
    launcher.tmux.show("unknown")
    run_steps(launcher, 65)
    blocked = comments(fake, card["id"], "shows a screen kankan does not recognize")
    assert len(blocked) == 1 and "kankan's last write" not in blocked[0]
    fake.user_label(card["id"], project.cfg.labels["error"], add=False)
    launcher.tmux.show("Another unknown dialog\n> [ok]")  # another unrecognized screen: the same episode
    run_steps(launcher, 70)
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert len(comments(fake, card["id"], "shows a screen kankan does not recognize")) == 1


def test_running_command_panel_is_an_unrecognized_screen(project, fake, launchers):
    """Background work F§5 test 11: Claude Code's panel of a running command, opened from the ready screen with a
    background shell, is reported as an unrecognized screen as today; kankan writes nothing to it."""
    from pathlib import Path
    screens = Path(__file__).parent / "fixtures" / "screens"
    launcher = launchers()
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reserve(project, card, launcher.instance, "b" * 16)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text == PROMPT else None
    run_steps(launcher, 6)
    assert launcher.state == "working"
    launcher.tmux.show((screens / "ready__claude_background_shell.txt").read_text())
    run_steps(launcher, 5)
    launcher.tmux.show((screens / "unknown__claude_running_command_panel.txt").read_text())
    run_steps(launcher, 65)
    blocked = comments(fake, card["id"], "shows a screen kankan does not recognize")
    assert len(blocked) == 1 and "Status: running" in blocked[0]
    assert project.cfg.labels["error"] in labels_of(fake, card["id"])
    assert launcher.tmux.pastes == ["/clear", PROMPT]


def test_keys_answer_sends_only_on_same_fingerprint(project, fake, launchers):
    """A member's `keys:` comment is sent as keys while the reported screen still shows (each comment once, `Esc`
    allowed); invalid names and more than 10 keys are refused; a changed screen gets nothing and a comment; other
    comments wait; on a question card a `keys:` comment is a key answer."""
    launcher = launchers()
    card = blocked_on_clear(project, fake, launcher, kind="question")
    fake.user_comment(card["id"], "keys: F13")
    run_steps(launcher, 6)
    assert comments(fake, card["id"], "kankan: not sent: unknown key `F13`")
    fake.user_comment(card["id"], "keys: " + " ".join(["a"] * 11))
    run_steps(launcher, 6)
    assert comments(fake, card["id"], "kankan: not sent: 11 keys; at most 10 keys per comment.")
    fake.user_comment(card["id"], "Just a remark, not keys.")
    fake.user_comment(card["id"], "keys: Down esc 2")
    run_steps(launcher, 6)
    assert launcher.tmux.sent_keys() == ["Down", "Escape", "2"]
    assert comments(fake, card["id"], "kankan: sent the keys `Down esc 2` to the agent.")
    run_steps(launcher, 12)
    assert launcher.tmux.sent_keys() == ["Down", "Escape", "2"]  # used once
    launcher.tmux.show("Yet another dialog\n(y/n)")
    fake.user_comment(card["id"], "keys: y")
    run_steps(launcher, 6)
    assert launcher.tmux.sent_keys() == ["Down", "Escape", "2"]
    changed = comments(fake, card["id"], "kankan: the screen changed since it was reported; keys not sent.")
    assert changed and "Yet another dialog" in changed[0]
    assert not any(text.startswith("New comments") for text in launcher.tmux.pastes)


def test_parse_keys():
    assert screenwatch.parse_keys("keys: 2") == (["2"], None)
    assert screenwatch.parse_keys("KEYS:  Down  Enter\nthanks") == (["Down", "Enter"], None)
    assert screenwatch.parse_keys("hello") == (None, None)
    assert screenwatch.parse_keys("keys: Ctrl-C")[1].startswith("kankan: not sent: unknown key `Ctrl-C`")


def test_blocked_without_a_card_alerts_once_and_takes_no_card(project, fake, launchers, monkeypatch):
    """An idle instance blocked: alert A7 once per episode, the episode's ``since`` in its state (the dispatcher's
    instance view counts it as blocked), the assignment found by the scan not activated."""
    posted = []
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: posted.append((kind, instance)))
    launcher = launchers()
    launcher.tmux.show("unknown")
    run_steps(launcher, 70)
    assert posted == [("screen_unrecognized", launcher.instance)]
    since = instancestate.load_state(project.paths, launcher.instance).screen_blocked["since"]
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reserve(project, card, launcher.instance, "b" * 16)
    run_steps(launcher, 20)
    assert posted == [("screen_unrecognized", launcher.instance)]
    assert Record.from_blob(project.refs.read(card_ref(card["id"])).meta).held == "assigned"
    assert instancestate.load_state(project.paths, launcher.instance).screen_blocked["since"] == since


def test_ready_settle_before_the_first_write(project, fake, launchers):
    """Claude reports no status: the first write after a start waits ``ready_settle_seconds`` of uninterrupted
    ready screen."""
    launcher = launchers()
    launcher.settled = False
    launcher.fresh_agent = True
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reserve(project, card, launcher.instance, "c" * 16)
    run_steps(launcher, 1)
    assert launcher.tmux.pastes == []
    launcher.tmux.show("unknown")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 1)
    assert launcher.tmux.pastes == []
    run_steps(launcher, 3)
    assert launcher.tmux.pastes == [PROMPT]


def test_trust_answered_only_under_worktree_root(project, fake, launchers, tmp_path):
    """AF§12 test 20: the trust window is answered only when the worktree resolves under ``worktree_root``;
    Codex's model retirement notice is answered with "2" (Use existing model) and its text logged."""
    launcher = launchers()
    launcher.tmux.show("trust")
    run_steps(launcher, 2)
    assert launcher.tmux.keys == [["Down", "Enter"]]
    outside = launchers("impl-claude-2")
    worktree = project.paths.worktree_root / outside.instance
    target = tmp_path / "elsewhere"
    os.rename(worktree, target)
    os.symlink(target, worktree)
    outside.tmux.show("trust")
    run_steps(outside, 3)
    assert outside.tmux.keys == []
    codex = launchers("impl-codex-1", harness="codex", agent_type=CODEX)
    codex.adapter = dataclasses.replace(codex.adapter, status=None)
    codex.tmux.show("retirement")
    run_steps(codex, 2)
    assert codex.tmux.keys == [["2"]]
    events = [json.loads(line) for line in (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()]
    answered = [e for e in events if e["event"] == "dialog_answered" and e.get("dialog") == "model_retirement"]
    assert answered and any("retires on" in line for line in answered[0]["text"])


# ------------------------------------------------------------------ Devin: a pasted text kept in the composer while
# an unrecognized screen covers it (devin-delivery F§1, T§2)

def blocked_over_a_draft(project, fake, launchers, ignore_submits):
    """A Devin task whose prompt was pasted and kept in the composer, then a dialog covering the pane for 75 s."""
    tmux = DraftTmux(ignore_submits)
    launcher = launchers("impl-devin-1", harness="devin", agent_type=DEVIN, tmux=tmux)
    launcher.fresh_agent = True
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reserve(project, card, launcher.instance, "d" * 16, holder_type=DEVIN)
    for _ in range(10):
        run_steps(launcher, 1)
        if tmux.draft == PROMPT or tmux.submitted:
            break
    assert tmux.pastes == [PROMPT]
    tmux.cover("unknown")
    run_steps(launcher, 75)
    assert project.cfg.labels["error"] in labels_of(fake, card["id"])
    assert len(comments(fake, card["id"], "shows a screen kankan does not recognize")) == 1
    return launcher, card, tmux


def test_a_manual_submit_during_a_screen_block_is_not_resent(project, fake, launchers):
    """The member submits the kept prompt by hand while the dialog hides the composer: the recovered screen shows its
    new echo, so the delivery counts as made and the prompt goes neither out again nor as a key."""
    launcher, card, tmux = blocked_over_a_draft(project, fake, launchers, ignore_submits=99)
    assert tmux.keys == [] and launcher.writes != []
    tmux.user_enter()
    tmux.uncover()
    run_steps(launcher, 5)
    assert launcher.tmux.pastes == [PROMPT] and tmux.keys == [] and tmux.submitted == [PROMPT]
    assert launcher.state == "working" and launcher.delivery is None and launcher.writes == []
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")
    run_steps(launcher, 20)
    assert launcher.tmux.pastes == [PROMPT] and tmux.keys == [] and tmux.submitted == [PROMPT]


def test_a_draft_left_through_a_screen_block_is_retried_by_the_key_alone_after_recovery(project, fake, launchers):
    """The pending prompt is not pasted again on recovery: with the draft visible again, the first submit-only attempt
    goes out, and the block's `Error` is removed as usual."""
    launcher, card, tmux = blocked_over_a_draft(project, fake, launchers, ignore_submits=1)
    assert tmux.draft == PROMPT and tmux.keys == []
    tmux.uncover()
    run_steps(launcher, 6)
    assert launcher.tmux.pastes == [PROMPT] and tmux.keys == [["Enter"]] and tmux.submitted == [PROMPT]
    assert launcher.state == "working" and launcher.delivery is None
    assert project.cfg.labels["error"] not in labels_of(fake, card["id"])
    assert comments(fake, card["id"], "the agent's screen is recognized again; the task goes on.")
