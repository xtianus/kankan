"""Logged-out harnesses and the `Login` card (agents functional §8, technical §8): one harness logged out stops only
its own agents, the coordinator's checks, probes and attempts, and the board commands of admins. The journeys through
a real launcher belong to the launcher's tests."""

import json
import os
import time

import pytest

from kankan import login, messages
from kankan.adapters import load_adapter
from tests.launcher_helpers import wait_for
from tests.helpers import bind_project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, login_attempt_minutes=1, login_probe_seconds=1)


@pytest.mark.parametrize("text,expected", [
    ("login", ("login", None)), ("Login claude", ("login", "claude")), ("  login codex  \nthanks", ("login", "codex")),
    ("code: AbC-123", ("code", "AbC-123")), ("resume", ("resume", None)), ("please login", None), ("login a b", None),
    ("code:", None)])
def test_command_parsing(text, expected):
    assert login.parse_command(text) == expected


def test_link_and_code_extraction(project):
    claude, codex = load_adapter(project.main_checkout, "claude"), load_adapter(project.main_checkout, "codex")
    out = ("Opening browser to sign in…\nIf the browser didn't open, visit:\n"
           "https://claude.ai/oauth/authorize?code=true&client_id=PLACEHOLDER&state=X\n\nPaste code here if prompted > ")
    assert login.extract_link(claude, out) == ("https://claude.ai/oauth/authorize?code=true&client_id=PLACEHOLDER&state=X", None)
    device = ("Follow these steps to sign in with ChatGPT using device code authorization:\n\n"
              "1. Open this link in your browser and sign in to your account\n   https://auth.openai.com/codex/device\n\n"
              "2. Enter this one-time code (expires in 15 minutes)\n   ABCD-EFGHI\n")
    assert login.extract_link(codex, device) == ("https://auth.openai.com/codex/device", "ABCD-EFGHI")
    assert login.extract_link(codex, device.split("2.")[0]) is None  # the code is not shown yet


def test_logged_out_codex_leaves_claude_types_available(project):
    paths = project.paths
    assert login.out(paths) == []
    assert login.mark_out(project, "codex", "impl-codex-1")
    assert not login.mark_out(project, "codex", "review-codex-1")  # one episode per harness
    assert login.harness_out(project, "codex") and not login.harness_out(project, "claude")
    assert login.mark_out(project, "claude", "impl-claude-1")
    assert login.out(paths) == ["claude", "codex"]
    assert login.recover(project, "claude", "check")
    assert login.out(paths) == ["codex"]  # each harness recovers on its own
    assert not login.harness_out(project, "claude")


def test_resend_blocked_within_five_minutes(project):
    paths = project.paths
    login.mark_out(project, "claude", "impl-claude-1")
    assert login.recover(project, "claude", "check")
    # logged out again within 5 minutes: the check alone does not recover it
    assert login.mark_out(project, "claude", "impl-claude-1")
    assert login.load(paths)["harnesses"]["claude"]["resend_blocked"]
    assert not login.recover(project, "claude", "check")
    assert login.out(paths) == ["claude"]
    assert login.recover(project, "claude", "resume", force=True)
    assert login.out(paths) == [] and not login.load(paths)["harnesses"]["claude"]["resend_blocked"]
    # an episode more than 5 minutes after the recovery is not blocked
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 400))
    login.change(paths, lambda r: r["harnesses"]["claude"].update(recovered_at=old))
    login.mark_out(project, "claude", "impl-claude-1")
    assert not login.load(paths)["harnesses"]["claude"]["resend_blocked"]


def test_expanded_login_file_paths(monkeypatch, tmp_path):
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert login.expand_path("${CODEX_HOME:-~/.codex}/auth.json") == f"{tmp_path}/auth.json"
    monkeypatch.delenv("CODEX_HOME")
    assert login.expand_path("${CODEX_HOME:-~/.codex}/auth.json") == os.path.expanduser("~/.codex/auth.json")


def test_one_coordinator_while_it_lives(project):
    login.mark_out(project, "claude", "impl-claude-1")
    first = login.Coordinator(project, None, lambda *a, **k: None)
    second = login.Coordinator(project, None, lambda *a, **k: None)
    second.pid, second.start = os.getppid(), None  # another live process
    assert first.elected(login.load(project.paths))
    assert not second.elected(login.load(project.paths))
    assert second.elected(login.load(project.paths), force=True)  # the dispatcher takes over
    login.change(project.paths, lambda r: r.update(coordinator={"pid": 999999, "start": 1}))  # a dead one
    assert first.elected(login.load(project.paths))


def test_launcher_does_not_coordinate_while_the_dispatcher_lives(project, fake_trello):
    import fcntl
    login.mark_out(project, "claude", "impl-claude-1")
    lock = project.paths.kankan_dir / "dispatcher.lock"
    with open(lock, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        coordinator = login.coordinate(project, False, tmux=object())
        assert not login.load(project.paths).get("coordinator")
        assert not [c for c in fake_trello.state["cards"].values() if c["name"] == "Login"]
    coordinator.step(False)  # the dispatcher is gone: the launcher is elected
    assert login.load(project.paths)["coordinator"]["pid"] == os.getpid()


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
def coord(project, fake_trello, tmux_server, tmp_path, isolated_home):
    """A coordinator with fake login commands and a fake login check."""
    scripts = {}
    for name, text in (("claude-login", CLAUDE_LOGIN), ("codex-login", CODEX_LOGIN), ("check", CHECK)):
        path = tmp_path / name
        path.write_text(text.replace("{dir}", str(tmp_path)))
        path.chmod(0o755)
        scripts[name] = str(path)
    overrides = isolated_home / ".config" / "kankan" / "agents.json"
    current = json.loads(overrides.read_text()) if overrides.exists() else {}
    current.setdefault("claude", {}).update(login_command=[scripts["claude-login"]], login_check=[scripts["check"]])
    current.setdefault("codex", {}).update(login_command=[scripts["codex-login"]],
                                           login_files=[str(tmp_path / "auth.json")])
    overrides.parent.mkdir(parents=True, exist_ok=True)
    overrides.write_text(json.dumps(current))
    events = []
    coordinator = login.Coordinator(project, tmux_server, lambda event, **fields: events.append((event, fields)))
    coordinator.events = events
    coordinator.dir = tmp_path
    yield coordinator
    coordinator.cancel()
    login.kill_sessions(tmux_server, project)


def login_cards(project, fake):
    return [c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["kankan"] and c["name"] == "Login"]


def run(coord, until, timeout=15):
    def check():
        coord.next_card = 0.0
        coord.step()
        return until()
    return wait_for(check, timeout=timeout, interval=0.2)


def test_login_card_commands_by_admins_only(coord, project, fake_trello):
    fake = fake_trello
    fake.add_card(project.cfg.lists["kankan"], "Implementation Agents", desc="settings")
    login.mark_out(project, "claude", "impl-claude-1")
    assert run(coord, lambda: login_cards(project, fake))
    card = login_cards(project, fake)[0]
    assert card["pos"] < min(c["pos"] for c in fake.state["cards"].values() if c["name"] == "Implementation Agents")
    assert "claude is logged out" in card["desc"] and "reply `login`" in card["desc"]
    [announced] = [t for t in fake.card_comments(card["id"]) if "the other harnesses go on" in t]
    assert "claude is logged out" in announced and announced.count("@boardowner") == 1
    assert not card["idMembers"]
    # a normal member cannot start an attempt
    member = fake.add_member("someone")
    fake.add_board_member(project.fake_board["id"], member, "normal")
    fake.user_comment(card["id"], "login", member["id"])
    assert run(coord, lambda: fake.card_comments(card["id"])[-1].startswith(messages.LOGIN_NOT_ADMIN))
    assert not login.load(project.paths).get("attempts")
    # the admin's `login` posts the link; `code:` types the code; exit 0 recovers the harness
    fake.user_comment(card["id"], "login")
    assert run(coord, lambda: any("oauth/authorize" in t for t in fake.card_comments(card["id"])))
    assert any("code: <the code>" in t for t in fake.card_comments(card["id"]))
    fake.user_comment(card["id"], "code: SECRET-1")
    assert run(coord, lambda: (coord.dir / "code.txt").exists())
    assert (coord.dir / "code.txt").read_text().strip() == "SECRET-1"
    assert run(coord, lambda: login.out(project.paths) == [] and fake.state["cards"][card["id"]]["closed"])
    texts = fake.card_comments(card["id"])
    assert any(t.startswith(messages.LOGIN_ATTEMPT_OK.format(harness="claude")) for t in texts)
    assert any(t.startswith(messages.LOGIN_RESUMED.format(harness="claude")) for t in texts)
    assert [t for t in texts if "@boardowner" in t] == [announced]  # link, replies and recovery mention nobody
    assert all(t.startswith("kankan: ") for t in texts if "SECRET" not in t and t not in ("login", "code: SECRET-1"))
    assert not any("SECRET-1" in json.dumps(fields) for _, fields in coord.events)  # the code is never logged


def test_failed_attempt_and_expiry(coord, project, fake_trello):
    fake = fake_trello
    (coord.dir / "exit").write_text("1")
    login.mark_out(project, "claude", "impl-claude-1")
    assert run(coord, lambda: login_cards(project, fake))
    card = login_cards(project, fake)[0]
    fake.user_comment(card["id"], "login claude")
    assert run(coord, lambda: any("oauth/authorize" in t for t in fake.card_comments(card["id"])))
    fake.user_comment(card["id"], "code: WRONG")
    assert run(coord, lambda: any("login failed" in t for t in fake.card_comments(card["id"])))
    assert login.out(project.paths) == ["claude"]
    assert all("@boardowner" in t for t in fake.card_comments(card["id"]) if "login failed" in t)
    assert not any("@boardowner" in t for t in fake.card_comments(card["id"]) if "oauth/authorize" in t)
    # an attempt without an outcome expires
    fake.user_comment(card["id"], "login")
    assert run(coord, lambda: login.load(project.paths).get("attempts", {}).get("claude", {}).get("link_posted"))
    login.change(project.paths, lambda r: r["attempts"]["claude"].update(expires_at=time.time() - 1))
    assert run(coord, lambda: any("sign-in link of claude has expired" in t for t in fake.card_comments(card["id"])))
    [expired] = [t for t in fake.card_comments(card["id"]) if "has expired" in t]
    assert expired.count("@boardowner") == 1
    assert not any(name.endswith("login-claude") for name in coord.tmux.sessions())


def test_device_login_and_check_recovery(coord, project, fake_trello):
    fake = fake_trello
    login.mark_out(project, "codex", "impl-codex-1")
    login.mark_out(project, "claude", "impl-claude-1")
    assert run(coord, lambda: login_cards(project, fake))
    card = login_cards(project, fake)[0]
    assert "`login claude`" in card["desc"] and "`login codex`" in card["desc"]
    fake.user_comment(card["id"], "login")
    assert run(coord, lambda: any("which harness" in t for t in fake.card_comments(card["id"])))
    fake.user_comment(card["id"], "login codex")
    assert run(coord, lambda: any("ABCD-EFGHI" in t for t in fake.card_comments(card["id"])))
    (coord.dir / "codex-done").write_text("")
    assert run(coord, lambda: login.out(project.paths) == ["claude"])
    assert any(t.startswith(messages.LOGIN_RESUMED.format(harness="codex")) for t in fake.card_comments(card["id"]))
    # the user logs claude in from a terminal: the next check recovers it
    (coord.dir / "check-result").write_text("0")
    coord.next_check = {}
    assert run(coord, lambda: login.out(project.paths) == [])
    assert run(coord, lambda: fake.state["cards"][card["id"]]["closed"])


def test_resume_after_a_refused_login(coord, project, fake_trello):
    fake = fake_trello
    login.mark_out(project, "claude", "impl-claude-1")
    (coord.dir / "check-result").write_text("0")
    assert run(coord, lambda: login.out(project.paths) == [])
    login.mark_out(project, "claude", "impl-claude-1")  # logged out again right away
    assert run(coord, lambda: any("logged out again within 5 minutes" in t for c in login_cards(project, fake)
                                  for t in fake.card_comments(c["id"])))
    [again] = [t for c in login_cards(project, fake) for t in fake.card_comments(c["id"])
               if "logged out again within 5 minutes" in t]
    assert again.count("@boardowner") == 1
    coord.next_check = {}
    for _ in range(3):
        coord.step()
    assert login.out(project.paths) == ["claude"]  # the check alone restarts nothing
    card = [c for c in login_cards(project, fake) if not c["closed"]][0]
    fake.user_comment(card["id"], "resume")
    assert run(coord, lambda: login.out(project.paths) == [])


def test_login_expiring_warning_and_codex_probe_recovery(coord, project, fake_trello, agent_path):
    fake = fake_trello
    login.note_expiring(project.paths, "claude", "1 day")
    login.note_expiring(project.paths, "claude", "1 day")
    assert run(coord, lambda: login_cards(project, fake) and any(
        "expires in 1 day" in t for t in fake.card_comments(login_cards(project, fake)[0]["id"])))
    card = login_cards(project, fake)[0]
    assert "nothing waits for it yet" in card["desc"]
    for _ in range(3):
        coord.step()
    [expiring] = [t for t in fake.card_comments(card["id"]) if "expires in 1 day" in t]  # once per harness and day
    assert expiring.count("@boardowner") == 1
    assert login.out(project.paths) == []
    # meanwhile codex is logged out; its stored login file changes and a probe agent shows no sign-in screen
    auth = coord.dir / "auth.json"
    auth.write_text("{}")
    login.mark_out(project, "codex", "impl-codex-1", login_files=[str(auth)])
    coord.step()
    assert not coord.probes  # unchanged login file: no probe
    os.utime(auth, (time.time() + 5, time.time() + 5))
    coord.next_check = {}
    assert run(coord, lambda: login.out(project.paths) == [], timeout=20)
    assert ("login_probe", {"harness": "codex", "result": "in"}) in coord.events
    # the warning, last seen over an hour ago, no longer keeps the card
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 3700))
    login.change(project.paths, lambda r: r["harnesses"]["claude"]["expiring"].update(seen_at=old))
    assert run(coord, lambda: fake.state["cards"][card["id"]]["closed"])


def test_orphan_card_and_status(project, fake_trello):
    card = fake_trello.add_card(project.cfg.lists["kankan"], "Login", desc="old")
    assert login.card_orphan(project) == card["id"]
    login.mark_out(project, "claude", "impl-claude-1")
    assert login.card_orphan(project) is None
    state = login.status_lines(project)
    assert list(state["logged_out"]) == ["claude"] and state["logged_out"]["claude"]


def test_devin_terminal_only_login(coord, project, fake_trello, agent_path, tmp_path, monkeypatch):
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    scenario = tmp_path / 'devin-scenario.json'
    scenario.write_text(json.dumps({'devin': {'logged_in': False}}))
    monkeypatch.setenv('FAKE_AGENT_SCENARIO', str(scenario))
    login.mark_out(project, 'devin', 'impl-devin-1')
    text = messages.LOGIN_DESC_TERMINAL_ONLY.format(host=login.host(), login='devin auth login', harness='devin')
    assert text in login.card_desc(project, login.load(project.paths))
    assert '--force-manual-token-flow' in text
    assert run(coord, lambda: login_cards(project, fake_trello))
    card = login_cards(project, fake_trello)[0]
    assert text in card['desc']
    assert '`login devin`' not in card['desc']
    fake_trello.user_comment(card['id'], 'login devin')
    assert run(coord, lambda: any(comment.startswith('kankan: ' + text)
                                  for comment in fake_trello.card_comments(card['id'])))
    assert not login.load(project.paths).get('attempts')


@pytest.mark.parametrize("logged_in, expected", [(True, "in"), (False, "out")])
def test_devin_login_check_reads_the_output_since_auth_status_exits_0(agent_path, tmp_path, monkeypatch, logged_in,
                                                                     expected):
    """devin-harness T§2: `devin auth status` exits 0 also when logged out; the shipped check fails only then."""
    import time
    from kankan.adapters import load_adapter
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    scenario = tmp_path / 'devin-scenario.json'
    scenario.write_text(json.dumps({'devin': {'logged_in': logged_in}}))
    monkeypatch.setenv('FAKE_AGENT_SCENARIO', str(scenario))
    check = login.Check(list(load_adapter(None, "devin").login_check))
    deadline = time.monotonic() + 20
    while (result := check.poll()) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert result == expected


@pytest.mark.parametrize("add_card_members", ["no", "yes"])
def test_login_card_gets_no_card_members_and_its_first_comment_mentions_the_admins(
        git_repo, fake_trello, monkeypatch, tmux_server, add_card_members):
    project = bind_project(git_repo, fake_trello, monkeypatch, add_card_members=add_card_members)
    login.mark_out(project, "claude", "impl-claude-1")
    coordinator = login.Coordinator(project, tmux_server, lambda *a, **k: None)
    coordinator.card_step()
    [card] = login_cards(project, fake_trello)
    assert card["idMembers"] == []
    assert fake_trello.card_comments(card["id"])[0].count("@boardowner") == 1


def test_a_repeated_login_comment_does_not_look_up_whom_to_mention(project, fake_trello, tmux_server):
    coordinator = login.Coordinator(project, tmux_server, lambda *a, **k: None)
    card_id = coordinator.ensure_card()

    def post_again():
        fake_trello.requests.clear()
        coordinator.post("kankan: someone must sign in.", "op-1", mention=True)
        # the member history (who was ever on the card) and the creator are both reads of the card's actions
        return [path for method, path in fake_trello.requests
                if method == "GET" and path.endswith(f"/cards/{card_id}/actions")]

    first = post_again()
    second = post_again()
    # the second call reads the comments only, to find the one already posted
    assert len(first) > len(second) == 1
    [text] = fake_trello.card_comments(card_id)
    assert text.count("@boardowner") == 1


@pytest.mark.parametrize("board", [True, False])
def test_agy_login_recovers_on_the_board_or_in_the_terminal(
        board, coord, project, fake_trello, agent_path, tmp_path):
    agy = agent_path / "agy"
    signed_in = tmp_path / "signed-in"
    url = "https://accounts.google.com/o/oauth2/auth?client_id=fixture"
    agy.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  "login --status")\n'
        f'    if [ -f "{signed_in}" ]; then echo "Signed in as fixture (Google OAuth)."; exit 0; fi\n'
        '    echo "Error: not signed in; run agy login to sign in" >&2; exit 1 ;;\n'
        '  "login --no-browser")\n'
        f'    echo "{url}"\n'
        '    echo "Paste the authorization code (or full callback URL) and press Enter:"\n'
        '    read -r code\n'
        f'    [ "$code" = fixture-code ] && touch "{signed_in}" ;;\n'
        '  *) exit 2 ;;\n'
        'esac\n'
    )
    agy.chmod(0o755)
    login.mark_out(project, "agy", "impl-agy-1")
    assert run(coord, lambda: login_cards(project, fake_trello))
    [card] = login_cards(project, fake_trello)
    assert "`login`" in card["desc"]
    if board:
        fake_trello.user_comment(card["id"], "login agy")
        assert run(coord, lambda: any(url in comment for comment in fake_trello.card_comments(card["id"])))
        fake_trello.user_comment(card["id"], "code: fixture-code")
    else:
        signed_in.touch()
        coord.next_check = {}
    assert run(coord, lambda: login.out(project.paths) == [])
    assert signed_in.exists()


def _install_fake_agy_login(agent_path, tmp_path):
    signed_in = tmp_path / "signed-in"
    url = "https://accounts.google.com/o/oauth2/auth?client_id=fixture"
    agy = agent_path / "agy"
    agy.write_text(
        "#!/bin/sh\n"
        'case "$*" in\n'
        '  "login --status")\n'
        f'    if [ -f "{signed_in}" ]; then echo "Signed in as fixture (Google OAuth)."; exit 0; fi\n'
        '    echo "Error: not signed in; run agy login to sign in" >&2; exit 1 ;;\n'
        '  "login --no-browser")\n'
        f'    echo "{url}"\n'
        '    echo "Paste the authorization code (or full callback URL) and press Enter:"\n'
        '    read -r code\n'
        f'    [ "$code" = fixture-code ] && touch "{signed_in}" ;;\n'
        '  *) exit 2 ;;\n'
        'esac\n'
    )
    agy.chmod(0o755)
    return signed_in, url


def test_agy3p_sign_out_and_model_check_store_program_agy(project, agent_path):
    from kankan import boardsettings
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    assert login.mark_out(project, "agy3p", "impl-agy3p-1")
    assert not login.mark_out(project, "agy", "impl-agy-1")  # same program, same episode
    assert list(login.load(project.paths)["harnesses"]) == ["agy"]
    assert login.out(project.paths) == ["agy"]
    assert login.harness_out(project, "agy") and login.harness_out(project, "agy3p")
    assert not login.harness_out(project, "claude")
    assert login.harnesses_out(project.paths) == {"agy", "agy3p"}

    assert login.mark_out(project, "claude", "impl-claude-1")
    assert login.out(project.paths) == ["agy", "claude"]
    assert login.harnesses_out(project.paths) == {"agy", "agy3p", "claude"}

    assert login.recover(project, "agy3p", "check")
    assert not login.harness_out(project, "agy") and not login.harness_out(project, "agy3p")
    assert login.harnesses_out(project.paths) == {"claude"}

    boardsettings._mark_logged_out(project, "agy3p", {"agy3p-opus55-high": {"started": time.time(), "status": "logged_out"}})
    assert "agy3p" not in login.load(project.paths)["harnesses"]
    assert login.out(project.paths) == ["agy", "claude"]
    assert login.harnesses_out(project.paths) == {"agy", "agy3p", "claude"}
    assert boardsettings._login_entry(project, "agy3p").get("since")
    events = [json.loads(line) for line in (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()]
    assert any(ev.get("event") == "agent_logged_out" and ev.get("harness") == "agy" and ev.get("instance") is None
               and ev.get("excerpt") == messages.MODEL_CHECK_LOGGED_OUT for ev in events)


def test_agy_and_agy3p_share_one_login_card_entry_and_waiting_cards(project, agent_path):
    from kankan.refstore import Create, card_ref
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    cards = [
        (f"{1:024x}", {"schema": 2, "short": "a1", "holder": "impl-agy-1", "stage": "impl"}),
        (f"{2:024x}", {"schema": 2, "short": "a2", "holder": "impl-agy3p-1", "stage": "impl"}),
        (f"{3:024x}", {"schema": 2, "short": "a3", "holder": None, "implementer_type": "agy-gemini4neon-xhigh", "stage": "impl"}),
        (f"{4:024x}", {"schema": 2, "short": "a4", "holder": None, "implementer_type": "agy3p-opus55-high", "stage": "impl"}),
        (f"{5:024x}", {"schema": 2, "short": "c1", "holder": "impl-claude-1", "stage": "impl"}),
    ]
    assert project.refs.transaction([Create(card_ref(cid), project.refs.write_blob(meta)) for cid, meta in cards])

    login.mark_out(project, "agy3p", "impl-agy3p-1")
    expected_urls = sorted(f"https://trello.com/c/{short}" for short in ("a1", "a2", "a3", "a4"))
    assert sorted(login.waiting_cards(project, "agy")) == expected_urls
    assert sorted(login.waiting_cards(project, "agy3p")) == expected_urls
    assert "agy" in login.project_harnesses(project) and "agy3p" not in login.project_harnesses(project)
    assert list(login.status_lines(project)["logged_out"]) == ["agy"]

    desc = login.card_desc(project, login.load(project.paths))
    assert desc.count("agy is logged out") == 1 and "agy3p is logged out" not in desc
    assert "reply `login`" in desc and "login agy3p" not in desc
    for url in expected_urls:
        assert url in desc
    assert "https://trello.com/c/c1" not in desc

    login.mark_out(project, "claude", "impl-claude-1")
    desc = login.card_desc(project, login.load(project.paths))
    assert "`login agy`" in desc and "`login claude`" in desc and "`login agy3p`" not in desc


def test_login_agy3p_comment_starts_agy_attempt(coord, project, fake_trello, agent_path, tmp_path):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    signed_in, url = _install_fake_agy_login(agent_path, tmp_path)
    login.mark_out(project, "agy3p", "impl-agy3p-1")
    login.mark_out(project, "claude", "impl-claude-1")  # bare `login` would be ambiguous
    assert run(coord, lambda: login_cards(project, fake_trello))
    [card] = login_cards(project, fake_trello)
    fake_trello.user_comment(card["id"], "login agy3p")
    assert run(coord, lambda: any(url in comment for comment in fake_trello.card_comments(card["id"])))
    assert list(login.load(project.paths)["attempts"]) == ["agy"]
    fake_trello.user_comment(card["id"], "code: fixture-code")
    assert run(coord, lambda: not login.harness_out(project, "agy") and not login.harness_out(project, "agy3p"))
    assert login.out(project.paths) == ["claude"]
    assert signed_in.exists()


def test_agy_login_works_with_invalid_names_entry(coord, project, fake_trello, agent_path, isolated_home, tmp_path):
    from kankan.errors import KankanError
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    signed_in, url = _install_fake_agy_login(agent_path, tmp_path)
    overrides = isolated_home / ".config" / "kankan" / "agents.json"
    current = json.loads(overrides.read_text()) if overrides.exists() else {}
    current.setdefault("agy", {})["names"] = {
        "gemini-4-neon-xhigh": {"name": "Bad-Name"},
        "claude-opus-5-5-high": {"name": "Bad-Name"},
    }
    overrides.write_text(json.dumps(current))
    with pytest.raises(KankanError):
        load_adapter(project.main_checkout, "agy")
    with pytest.raises(KankanError):
        load_adapter(project.main_checkout, "agy3p")

    login.mark_out(project, "agy3p", "impl-agy3p-1")
    assert run(coord, lambda: login_cards(project, fake_trello))
    [card] = login_cards(project, fake_trello)
    assert "agy login --no-browser" in card["desc"]
    fake_trello.user_comment(card["id"], "login agy3p")
    assert run(coord, lambda: any(url in comment for comment in fake_trello.card_comments(card["id"])))
    fake_trello.user_comment(card["id"], "code: fixture-code")
    assert run(coord, lambda: login.harnesses_out(project.paths) == set())
    assert signed_in.exists()


def test_no_usage_reading_of_agy_or_agy3p_while_signed_out(project, agent_path, monkeypatch):
    from kankan import usage
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT", raising=False)
    monkeypatch.setattr(usage, "_DISABLED", set())
    monkeypatch.setattr(usage, "_STEPS", {})
    started = []
    monkeypatch.setattr(usage, "_start", lambda project, adapter: started.append(adapter.type) or adapter.type)
    monkeypatch.setattr(usage, "_load", lambda: {})

    login.mark_out(project, "agy3p", "impl-agy3p-1")
    usage.refresh(project, ["agy", "agy3p"])
    usage.refresh_due(project)
    assert not ({"agy", "agy3p"} & set(started))
    assert not ({"agy", "agy3p"} & usage.view(project).stale)

    # once signed back in, both are stale and refreshing both starts one shared reading (Step 2 cache_key)
    login.recover(project, "agy", "check")
    started.clear()
    assert {"agy", "agy3p"} <= usage.view(project).stale
    usage.refresh(project, ["agy", "agy3p"])
    assert started == ["agy"]
    assert set(usage._step(project).requested) == {"agy", "agy3p"}


def test_login_presence_advances_an_existing_card_check(project, fake_trello, monkeypatch):
    from kankan import fastpoll
    from kankan.config import atomic_write_json
    from tests.helpers import write_settings

    write_settings(project.main_checkout, {"turbo_mode": "no", "wait_poll_seconds": 30, "fast_poll_seconds": 3})
    card = fake_trello.add_card(project.cfg.lists["kankan"], messages.LOGIN_TITLE)
    checks = []
    coordinator = login.Coordinator(project, object(), lambda *args, **kwargs: None)
    monkeypatch.setattr(coordinator, "card_needed", lambda *args: True)
    monkeypatch.setattr(coordinator, "commands", checks.append)
    monkeypatch.setattr(login.clock, "monotonic", lambda: 100.0)
    coordinator.card_step()
    assert checks == [card["id"]]
    assert coordinator.next_card == 130.0
    atomic_write_json(project.paths.kankan_dir / "fast-poll.json",
                      {"windows": {card["id"]: {"kind": fastpoll.LOGIN, "name": messages.LOGIN_TITLE,
                                               "presence_at": time.time() * 1000, "presence_origin": time.time()}}})
    monkeypatch.setattr(login.clock, "monotonic", lambda: 103.0)
    coordinator.card_step()
    assert checks == [card["id"], card["id"]]
    assert coordinator.next_card == 106.0
