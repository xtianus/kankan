"""Logged-out agents, the login pause and the `Login` card (technical §31.11, agentlogin)."""

import json
import os
import time
from pathlib import Path

import pytest

from kankan import login, messages
from kankan.adapters import classify, expiring, harness_excerpt, load_adapter
from kankan.config import Config
from tests.launcher_helpers import wait_for

SCREENS = Path(__file__).parent / "fixtures" / "screens"
WARNING = "  ⏵⏵ bypass permissions on (shift+tab to cycle)        ⚠ Your login expires in 1 day · run /login to renew"


# ---------------------------------------------------------------- classification
def test_advance_warning_is_no_logout_and_is_read_apart():
    claude = load_adapter(None, "claude")
    screen = (SCREENS / "ready__claude_ready.txt").read_text().rstrip("\n") + "\n" + WARNING + "\n"
    assert classify(claude, screen).state == "ready"
    assert expiring(claude, screen) == "1 day"
    for pattern in claude.logged_out:
        import re
        assert not re.search(pattern, WARNING, re.I), pattern


def test_working_screen_with_login_words_is_working():
    claude = load_adapter(None, "claude")
    screen = "● Fixing the `Not logged in` message\n✶ Working… (3s · ↓ 10 tokens · esc to interrupt)\n"
    assert classify(claude, screen).state == "working"


def test_codex_login_words_count_only_on_its_sign_in_dialog():
    codex = load_adapter(None, "codex")
    assert classify(codex, (SCREENS / "logged_out__codex_signin.txt").read_text()).state == "logged_out"
    quoted = "• The user wrote: Sign in with ChatGPT\n\n  ← for agents · ? for shortcuts\n› "
    assert classify(codex, quoted).state == "ready"


def test_harness_prompt_excerpt_has_the_operation_and_no_countdown():
    claude = load_adapter(None, "claude")
    screen = (SCREENS / "harness_prompt__claude_dangerous_rm.txt").read_text()
    op, excerpt = harness_excerpt(claude, screen)
    assert op.startswith("Dangerous rm operation on '*'")
    assert "automatically block" not in excerpt and "Do you want to proceed?" in excerpt
    later = screen.replace("0:27", "0:12")
    assert harness_excerpt(claude, later)[1] == excerpt
    assert classify(claude, (SCREENS / "unknown__claude_bypass_confirm.txt").read_text()).state == "unknown"


def test_login_keys_are_validated(tmp_path, git_repo, kproject):
    (kproject.paths.kankan_dir / "agents.json").write_text(json.dumps({"claude": {"login_user_code": "(\\d+)"}}))
    with pytest.raises(Exception, match="group named code"):
        load_adapter(kproject.paths, "claude")
    (kproject.paths.kankan_dir / "agents.json").write_text(json.dumps({"claude": {"login_restart": "yes"}}))
    with pytest.raises(Exception, match="login_restart"):
        load_adapter(kproject.paths, "claude")


@pytest.mark.parametrize("key", ["login_poll_minutes", "login_attempt_minutes", "login_probe_seconds",
                                 "harness_ready_seconds", "ready_settle_seconds"])
def test_configuration_keys_are_positive_integers(kproject, key):
    data = kproject.cfg.to_dict()
    data[key] = 0
    with pytest.raises(ValueError, match=key):
        Config.from_dict(data)


# ---------------------------------------------------------------- commands and the login output
@pytest.mark.parametrize("text,expected", [
    ("login", ("login", None)), ("Login claude", ("login", "claude")), ("  login codex  \nthanks", ("login", "codex")),
    ("code: AbC-123", ("code", "AbC-123")), ("resume", ("resume", None)), ("please login", None), ("login a b", None),
    ("code:", None)])
def test_command_parsing(text, expected):
    assert login.parse_command(text) == expected


def test_link_and_code_extraction():
    claude, codex = load_adapter(None, "claude"), load_adapter(None, "codex")
    out = ("Opening browser to sign in…\nIf the browser didn't open, visit:\n"
           "https://claude.ai/oauth/authorize?code=true&client_id=PLACEHOLDER&state=X\n\nPaste code here if prompted > ")
    assert login.extract_link(claude, out) == ("https://claude.ai/oauth/authorize?code=true&client_id=PLACEHOLDER&state=X", None)
    device = ("Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
              "1. Open this link in your browser and sign in to your account\n   https://auth.openai.com/codex/device\n\n"
              "2. Enter this one-time code (expires in 15 minutes)\n   ABCD-EFGHI\n")
    assert login.extract_link(codex, device) == ("https://auth.openai.com/codex/device", "ABCD-EFGHI")
    assert login.extract_link(codex, device.split("2.")[0]) is None  # the code is not shown yet


# ---------------------------------------------------------------- the record
def test_episode_recovery_and_no_loop(kproject):
    paths = kproject.paths
    assert login.paused(paths) == []
    assert login.mark_out(kproject, "claude", "claude-1", "card1")
    assert not login.mark_out(kproject, "claude", "claude-2", None)  # one episode per type
    assert login.mark_out(kproject, "codex", "codex-1", None)
    assert login.paused(paths) == ["claude", "codex"]
    assert login.recover(kproject, "claude", "check")
    assert login.paused(paths) == ["codex"] and not login.load(paths).get("last_pause")  # partial: still paused
    assert login.recover(kproject, "codex", "check")
    last = login.load(paths)["last_pause"]
    assert set(last["types"]) == {"claude", "codex"} and not last["announced"]
    # logged out again within 5 minutes: the check alone does not end the pause
    assert login.mark_out(kproject, "claude", "claude-1", None)
    assert login.load(paths)["types"]["claude"]["resend_blocked"]
    assert not login.recover(kproject, "claude", "check")
    assert login.paused(paths) == ["claude"]
    assert login.recover(kproject, "claude", "resume", force=True)
    assert login.paused(paths) == [] and not login.load(paths)["types"]["claude"]["resend_blocked"]


def test_expanded_login_file_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert login.expand_path("${CODEX_HOME:-~/.codex}/auth.json") == f"{tmp_path}/auth.json"
    monkeypatch.delenv("CODEX_HOME")
    assert login.expand_path("${CODEX_HOME:-~/.codex}/auth.json") == os.path.expanduser("~/.codex/auth.json")


def test_one_coordinator_while_it_lives(kproject):
    login.mark_out(kproject, "claude", "claude-1", None)
    first = login.Coordinator(kproject, None, lambda *a, **k: None)
    second = login.Coordinator(kproject, None, lambda *a, **k: None)
    second.pid, second.start = os.getppid(), None  # another live process
    data = login.load(kproject.paths)
    assert first.elected(data)
    assert not second.elected(login.load(kproject.paths))
    login.change(kproject.paths, lambda r: r.update(coordinator={"pid": 999999, "start": 1}))  # a dead one
    assert second.elected(login.load(kproject.paths))


def test_check_without_answer_is_unknown(monkeypatch):
    monkeypatch.setattr(login, "LOGIN_TIMEOUT", 0.3)
    check = login.Check(["sleep", "5"])
    assert check.poll() is None
    assert wait_for(lambda: check.poll() == "unknown", timeout=3, interval=0.05)
    passing, failing = login.Check(["true"]), login.Check(["false"])
    assert wait_for(lambda: passing.poll() == "in", timeout=3, interval=0.05)
    assert wait_for(lambda: failing.poll() == "out", timeout=3, interval=0.05)


# ---------------------------------------------------------------- the coordinator and the `Login` card
CLAUDE_LOGIN = r'''#!/bin/sh
echo "Opening browser to sign in..."
echo "If the browser didn't open, visit:"
echo "https://claude.ai/oauth/authorize?code=true&client_id=PLACEHOLDER"
printf "Paste code here if prompted > "
read code
echo "$code" > "{dir}/code.txt"
echo "Login failed: invalid code" >&2
exit "$(cat "{dir}/exit" 2>/dev/null || echo 0)"
'''
CODEX_LOGIN = r'''#!/bin/sh
echo "1. Open this link in your browser and sign in to your account"
echo "   https://auth.openai.com/codex/device"
echo "2. Enter this one-time code (expires in 15 minutes)"
echo "   ABCD-EFGHI"
while [ ! -e "{dir}/codex-done" ]; do sleep 0.1; done
exit 0
'''
CHECK = '#!/bin/sh\nexit "$(cat "{dir}/check-result" 2>/dev/null || echo 1)"\n'


@pytest.fixture
def coord(kproject, fake_trello, tmux_server, tmp_path):
    """A coordinator with fake login commands and a fake login check, on a project with a `kankan` list."""
    settings = fake_trello.add_list(kproject.fake_board["id"], "kankan")["id"]
    kproject.cfg.settings_list = settings
    kproject.cfg.qa_poll_seconds = 1
    from kankan.config import save_config
    save_config(kproject.paths, kproject.cfg)
    scripts = {}
    for name, text in (("claude-login", CLAUDE_LOGIN), ("codex-login", CODEX_LOGIN), ("check", CHECK)):
        path = tmp_path / name
        path.write_text(text.replace("{dir}", str(tmp_path)))
        path.chmod(0o755)
        scripts[name] = str(path)
    (kproject.paths.kankan_dir / "agents.json").write_text(json.dumps({
        "claude": {"login_command": [scripts["claude-login"]], "login_check": [scripts["check"]]},
        "codex": {"login_command": [scripts["codex-login"]], "login_files": [str(tmp_path / "auth.json")]}}))
    events = []
    coordinator = login.Coordinator(kproject, tmux_server, lambda event, **fields: events.append((event, fields)))
    coordinator.events = events
    coordinator.dir = tmp_path
    coordinator.settings = settings
    yield coordinator
    coordinator.cancel()


def _login_cards(fake, settings):
    return [c for c in fake.state["cards"].values() if c["idList"] == settings and c["name"] == "Login"]


def _run(coord, until, timeout=15):
    def check():
        coord.next_card = 0.0
        coord.step()
        return until()
    return wait_for(check, timeout=timeout, interval=0.2)


def test_pause_creates_the_card_and_login_from_the_board(coord, kproject, fake_trello):
    fake = fake_trello
    other = fake.add_list(kproject.fake_board["id"], "x")  # noqa: F841 - a second list keeps the board realistic
    fake.add_card(coord.settings, "implementation", desc="settings")
    login.mark_out(kproject, "claude", "claude-1", None)
    assert _run(coord, lambda: _login_cards(fake, coord.settings))
    card = _login_cards(fake, coord.settings)[0]
    assert card["pos"] < min(c["pos"] for c in fake.state["cards"].values() if c["name"] == "implementation")
    assert "Agents paused: claude is logged out" in card["desc"] and "reply `login`" in card["desc"]
    assert any("claude is logged out" in t and "agents paused" in t for t in fake.card_comments(card["id"]))
    # a normal member cannot start an attempt
    member = fake.add_member("someone")
    fake.add_board_member(kproject.fake_board["id"], member, "normal")
    fake.user_comment(card["id"], "login", member["id"])
    assert _run(coord, lambda: fake.card_comments(card["id"])[-1].startswith(messages.LOGIN_NOT_ADMIN))
    assert not login.load(kproject.paths).get("attempts")
    # the admin's `login` posts the link; `code:` types the code; exit 0 ends the pause
    fake.user_comment(card["id"], "login")
    assert _run(coord, lambda: any("oauth/authorize" in t for t in fake.card_comments(card["id"])))
    assert any("code: <the code>" in t for t in fake.card_comments(card["id"]))
    fake.user_comment(card["id"], "code: SECRET-1")
    assert _run(coord, lambda: (coord.dir / "code.txt").exists())
    assert (coord.dir / "code.txt").read_text().strip() == "SECRET-1"
    assert _run(coord, lambda: login.paused(kproject.paths) == [] and fake.state["cards"][card["id"]]["closed"])
    texts = fake.card_comments(card["id"])
    assert any(t.startswith(messages.LOGIN_ATTEMPT_OK.format(type="claude")) for t in texts)
    assert any(t.startswith(messages.LOGIN_RESUMED) for t in texts)
    assert not any("SECRET-1" in json.dumps(fields) for _, fields in coord.events)  # the code is never logged


def test_failed_attempt_and_expiry(coord, kproject, fake_trello):
    fake = fake_trello
    (coord.dir / "exit").write_text("1")
    login.mark_out(kproject, "claude", "claude-1", None)
    assert _run(coord, lambda: _login_cards(fake, coord.settings))
    card = _login_cards(fake, coord.settings)[0]
    fake.user_comment(card["id"], "login claude")
    assert _run(coord, lambda: any("oauth/authorize" in t for t in fake.card_comments(card["id"])))
    fake.user_comment(card["id"], "code: WRONG")
    assert _run(coord, lambda: any("login failed" in t for t in fake.card_comments(card["id"])))
    assert login.paused(kproject.paths) == ["claude"]
    # an attempt without an outcome expires
    kproject.cfg.login_attempt_minutes = 1
    fake.user_comment(card["id"], "login")
    assert _run(coord, lambda: login.load(kproject.paths).get("attempts", {}).get("claude", {}).get("link_posted"))
    login.change(kproject.paths, lambda r: r["attempts"]["claude"].update(expires_at=time.time() - 1))
    assert _run(coord, lambda: any("sign-in link has expired" in t for t in fake.card_comments(card["id"])))
    assert not tmux_has(coord, "login-claude")


def tmux_has(coord, suffix):
    return any(name.endswith(suffix) for name in coord.tmux.sessions())


def test_device_login_and_check_recovery(coord, kproject, fake_trello):
    fake = fake_trello
    login.mark_out(kproject, "codex", "codex-1", None)
    login.mark_out(kproject, "claude", "claude-1", None)
    assert _run(coord, lambda: _login_cards(fake, coord.settings))
    card = _login_cards(fake, coord.settings)[0]
    fake.user_comment(card["id"], "login")
    assert _run(coord, lambda: any("which agent type" in t for t in fake.card_comments(card["id"])))
    fake.user_comment(card["id"], "login codex")
    assert _run(coord, lambda: any("ABCD-EFGHI" in t for t in fake.card_comments(card["id"])))
    (coord.dir / "codex-done").write_text("")
    assert _run(coord, lambda: login.paused(kproject.paths) == ["claude"])
    # the user logs claude in from a terminal: the next check recovers it without a comment
    (coord.dir / "check-result").write_text("0")
    coord.next_check = {}
    assert _run(coord, lambda: login.paused(kproject.paths) == [])
    assert _run(coord, lambda: fake.state["cards"][card["id"]]["closed"])


def test_resume_after_a_refused_login(coord, kproject, fake_trello):
    fake = fake_trello
    login.mark_out(kproject, "claude", "claude-1", None)
    (coord.dir / "check-result").write_text("0")
    assert _run(coord, lambda: login.paused(kproject.paths) == [])
    login.mark_out(kproject, "claude", "claude-1", None)  # refused again right away
    assert _run(coord, lambda: any("refused its login again" in t for c in _login_cards(fake, coord.settings)
                                   for t in fake.card_comments(c["id"])))
    coord.next_check = {}
    for _ in range(3):
        coord.step()
    assert login.paused(kproject.paths) == ["claude"]  # the check alone restarts nothing
    card = [c for c in _login_cards(fake, coord.settings) if not c["closed"]][0]
    fake.user_comment(card["id"], "resume")
    assert _run(coord, lambda: login.paused(kproject.paths) == [])


def test_advance_warning_card(coord, kproject, fake_trello):
    fake = fake_trello
    login.note_expiring(kproject.paths, "claude", "1 day")
    login.note_expiring(kproject.paths, "claude", "1 day")
    assert _run(coord, lambda: _login_cards(fake, coord.settings) and any(
        "expires in 1 day" in t for t in fake.card_comments(_login_cards(fake, coord.settings)[0]["id"])))
    card = _login_cards(fake, coord.settings)[0]
    assert "Nothing is paused" in card["desc"]
    for _ in range(3):
        coord.step()
    assert sum("expires in 1 day" in t for t in fake.card_comments(card["id"])) == 1  # once per type and day
    assert login.paused(kproject.paths) == []
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3700))
    login.change(kproject.paths, lambda r: r["types"]["claude"]["expiring"].update(seen_at=old))
    assert _run(coord, lambda: fake.state["cards"][card["id"]]["closed"])


def test_probe_recovers_codex_after_a_changed_login_file(coord, kproject, fake_trello, agent_path):
    fake = fake_trello
    kproject.cfg.login_probe_seconds = 1
    auth = coord.dir / "auth.json"
    auth.write_text("{}")
    login.mark_out(kproject, "codex", "codex-1", None, login_files=[str(auth)])
    assert _run(coord, lambda: _login_cards(fake, coord.settings))
    coord.step()
    assert not coord.probes  # unchanged login file: no probe
    os.utime(auth, (time.time() + 5, time.time() + 5))
    coord.next_check = {}
    assert _run(coord, lambda: login.paused(kproject.paths) == [], timeout=20)
    assert ("login_probe", {"type": "codex", "result": "in"}) in coord.events


def test_orphan_card_and_status(kproject, fake_trello):
    from kankan import diag
    settings = fake_trello.add_list(kproject.fake_board["id"], "kankan")["id"]
    kproject.cfg.settings_list = settings
    card = fake_trello.add_card(settings, "Login", desc="old")
    assert login.card_orphan(kproject) == card["id"]  # doctor reports it, and archives it with fixes
    login.mark_out(kproject, "claude", "claude-1", None)
    assert login.card_orphan(kproject) is None
    state = login.status_lines(kproject)
    assert state["paused"] == ["claude"] and state["logged_out"]["claude"]
    text = diag.status_text({"seats": [{"seat": "claude-1", "liveness": "alive", "launcher_state": "logged_out",
                                        "task": None, "stop_requested": False, "login": "logged out since x"}],
                             "waiting": [], "login": state})
    assert text.startswith("paused: login needed (claude)") and "logged out since x" in text
