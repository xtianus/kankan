"""The public command line accepts JSON on either side of the command name."""
import json
import signal

import pytest

from kankan import agents_up, cli, messages
from tests.helpers import bind_project


@pytest.mark.parametrize("argv", [["--json", "status"], ["status", "--json"]])
def test_command_receives_json_flag(argv, monkeypatch):
    received = []
    monkeypatch.setattr(cli, "is_exempt", lambda args: True)
    monkeypatch.setitem(cli.COMMANDS, "status", lambda args: received.append(args.json) or {})
    assert cli.main(argv) == 0
    assert received == [True]


@pytest.mark.parametrize("argv", [
    ["--json", "suite", "submit", "--", "make", "-j", "4"], ["suite", "submit", "--json", "--", "make", "-j", "4"],
])
def test_suite_command_after_the_dashes_keeps_its_options(argv, monkeypatch, tmp_path):
    """Suite warden T§6: what follows ``--`` is the command, its options included; ``--json`` goes before it."""
    received = []
    monkeypatch.setattr(cli, "is_exempt", lambda args: True)
    monkeypatch.setitem(cli.COMMANDS, "suite", lambda args: received.append((args.json, args.suite_command)) or {})
    monkeypatch.delenv("KANKAN_INSTANCE", raising=False)
    monkeypatch.chdir(tmp_path)  # outside any project: a partner running these tests is not taken for the caller
    assert cli.main(argv) == 0
    assert received == [(True, ["make", "-j", "4"])]


def test_up_announces_before_board_check_and_keeps_stdout_json(git_repo, fake_trello, monkeypatch, capsys):
    bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    real_check = cli.check_board_version
    at_check = []

    def check():
        at_check.append(capsys.readouterr())
        return real_check()

    monkeypatch.setattr(cli, "check_board_version", check)
    monkeypatch.setattr(agents_up, "start_dispatcher", lambda *args, **kwargs: True)
    monkeypatch.setattr(agents_up, "wait_started", lambda *args, **kwargs: ([], []))
    items = [f"{phase}=claude-opus55-medium" for phase in agents_up.PHASES]
    assert cli.main(["up", "--json", *items]) == 0
    out, err = capsys.readouterr()
    opening = "kankan up: checking the agent configuration...\n"
    assert at_check == [("", opening)]
    assert opening not in err
    assert "updating the setting cards on the board...\n" in err
    result = json.loads(out)
    assert result["ok"] and result["status"] == "success"
    assert set(result["data"]) == {"agents", "dispatcher_started", "started", "not_started", "given_up_cleared", "settings",
                                   "cost_accepted", "free", "effective"}
    assert all(": created with " in line for line in result["data"]["settings"])


def test_up_help_shows_the_short_form(capsys):
    """up-short-syntax F§2: the help shows a shared list, a phase override, the default maximum and how to clear the
    teammates."""
    with pytest.raises(SystemExit):
        cli.main(["up", "--help"])
    out = capsys.readouterr().out
    assert "kankan up [<type>[:<max>][,...] ...] [<phase>=<type>[:<max>][,...] ...] [teamreview=[<type>,...]]" in out
    assert "an empty teamreview= clears them" in out and "without a maximum gets 5" in out
    assert "kankan up claude-opus55-medium,codex-gpt61sol-high:2 integration=claude-sonnet5-medium" in out


def test_up_json_reports_the_expanded_short_form(git_repo, fake_trello, monkeypatch, capsys):
    """up-short-syntax F§2: JSON reports the saved phase lists with their maxima and the saved teammates."""
    bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    monkeypatch.setattr(agents_up, "start_dispatcher", lambda *args, **kwargs: True)
    monkeypatch.setattr(agents_up, "wait_started", lambda *args, **kwargs: ([], []))
    shared = ["claude-opus55-medium", "codex-gpt61sol-high:2"]
    assert cli.main(["up", "--json", ",".join(shared), "integration=claude-opus55-low"]) == 0
    agents = json.loads(capsys.readouterr().out)["data"]["agents"]
    both = [{"type": "claude-opus55-medium", "max": 5}, {"type": "codex-gpt61sol-high", "max": 2}]
    assert agents["phases"] == {"analysis": both, "impl": both, "review": both,
                                "integration": [{"type": "claude-opus55-low", "max": 5}]}
    assert agents["teamreview"] == ["claude-opus55-medium", "codex-gpt61sol-high"]


def test_up_json_unrepresentable_maximum_is_a_usage_error(git_repo, fake_trello, monkeypatch, capsys):
    """up-short-syntax T§2: a maximum beyond the interpreter's integer conversion limit is a usage error naming it."""
    bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    entry = "claude-opus55-medium:" + "9" * 4301
    assert cli.main(["up", "--json", entry]) == 41
    result = json.loads(capsys.readouterr().out)
    assert result["status"] == "usage_error" and entry in result["message"]


@pytest.mark.parametrize("argv", [["--json", "release"], ["release", "--json"]])
def test_release_receives_json_flag(argv, monkeypatch):
    received = []
    monkeypatch.setitem(cli.COMMANDS, "release", lambda args: received.append(args.json) or {})
    assert cli.main(argv) == 0
    assert received == [True]


@pytest.mark.parametrize("argv", [["release", "Ab12Cd34"], ["release", "Ab12Cd34", "--force"], ["release", "--force"],
                                  ["release", "--skip-tests", "Ab12Cd34"]])
def test_release_takes_no_card(argv, monkeypatch, tmp_path, capsys):
    """Release F§6: the former command is answered before anything else, also outside a project."""
    monkeypatch.chdir(tmp_path)
    assert cli.main([*argv, "--json"]) == 41
    assert json.loads(capsys.readouterr().out)["message"] == messages.RELEASE_NO_CARD


def test_release_help_hides_the_former_arguments(capsys):
    with pytest.raises(SystemExit):
        cli.main(["release", "--help"])
    out = capsys.readouterr().out
    assert "--skip-tests" in out and "--find-test-command" in out
    assert "--force" not in out and "card" not in out.split("options:")[0]


def test_release_leaves_an_ignored_signal_ignored():
    """release T§2: a release started with ``nohup`` survives the closing of its terminal."""
    numbers = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
    previous = {number: signal.getsignal(number) for number in numbers}
    try:
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        with cli._ended_like_ctrl_c():
            assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
            with pytest.raises(KeyboardInterrupt):
                signal.raise_signal(signal.SIGTERM)
        assert signal.getsignal(signal.SIGHUP) == signal.SIG_IGN
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


@pytest.mark.parametrize("argv", [["--json", "cost", "AbCd1234"], ["cost", "AbCd1234", "--json"]])
def test_cost_needs_no_board_check(argv, git_repo, monkeypatch, capsys):
    """card-cost T§8: the command is exempt, so it runs in a clone that was never initialised."""
    monkeypatch.chdir(git_repo)
    monkeypatch.setattr(cli, "check_board_version", lambda: pytest.fail("the board is not read"))
    assert cli.main(argv) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["ok"] and result["data"]["rows"] == []
