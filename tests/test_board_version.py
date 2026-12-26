"""The board version gate and the command frame of the v0.2 CLI (operations technical §1, §3, §9; operations
functional §10 tests 3-4).

The gate and its exemptions are tested through a recording handler table: an exempt invocation reaches its handler on a
version-1 board, a refused one never does. The commands themselves belong to later tasks."""
import json

import pytest

from kankan import __version__
from kankan.config import registry_block, write_registry_block
from kankan import cli as v2_cli
from kankan import messages
from kankan.project import Project
from tests.fixtures.v1_board import build_v1_board
from tests.helpers import bind_project

REFUSED_V1 = "board version 1, this kankan needs 2: run `kankan migrate`"
REFUSED_V3 = "the board was set up by a newer kankan (board version 3): upgrade kankan"
UP_START = "kankan up: checking the agent configuration...\n"
SCREEN = "SCREEN"  # replaced by the path of a saved screen file

# every command the frame knows how to parse
PARSED = ("init", "migrate", "up", "autostart", "stop", "start", "status", "doctor", "destroy", "adapter",
          "statusline", "skill", "dispatcher", "supervisor", "launcher",
          "task", "note", "ask", "fail", "block", "yield", "question", "done", "changes", "answer", "handoff",
          "make-task", "teamreview", "partner", "wait", "resolve", "sync", "verify", "integrate", "tests-failed", "merge-request", "instance",
          "release", "reset", "claims", "purge-remote", "reconcile", "card")

# operations technical §1 and §3: what runs on a board of another version (the invocation is the evidence)
EXEMPT = [
    ["migrate"],
    ["doctor"], ["doctor", "--no-fix", "--offline"],
    ["destroy"], ["destroy", "--confirm", "a phrase"],
    ["status"], ["status", "--verbose"],
    ["stop"], ["stop", "--graceful", "--yes"],
    ["statusline"],
    ["skill", "install"], ["skill", "install", "--force"], ["skill", "show", "implementation"],
    ["adapter", "check", SCREEN, "--harness", "claude"],
    # the hidden processes check the board themselves (agents technical §6.1)
    ["dispatcher"], ["supervisor", "--dispatcher"], ["supervisor", "--instance=impl-claude-1"],
    ["launcher", "--instance=impl-claude-1"],
    # `card add` checks the binding on the read that chooses its list (card creation T§2), `card read` and `card edit`
    # on the read that finds their card (card reading and editing T§2)
    ["card", "add", "Analysis", "A title", "A description"], ["card", "add", "L", "T", "D", "--pos=-1e3"],
    ["card", "read", "Ab12Cd34"], ["card", "edit", "Ab12Cd34", "A description"],
    # a release that passes needs no board; the fix card checks the binding before its writes (release T§2)
    ["release"], ["release", "--skip-tests"], ["release", "--find-test-command"],
]
# every other command is refused, `adapter check` of an instance among them
REFUSED = [
    ["up"], ["up", "analysis=claude-opus55-high:2", "teamreview=codex-gpt61sol-high"],
    ["up", "partners=claude-sonnet46-low"],
    ["autostart", "enable"], ["autostart", "disable"],
    ["start"],
    ["adapter", "check", "impl-claude-1"],
    # the agent commands (skills technical §5.1); run outside an agent, they skip the code check
    ["task"], ["note", "progress"], ["ask", "which?"], ["fail", "broken"], ["block", "conflict"], ["yield"],
    ["question"], ["done"], ["done", "--spec", "aispecs/a_spec_functional.md"], ["changes", "--file", "/tmp/r.md"],
    ["answer", "--turn", "0123", "the answer"], ["handoff", "--turn", "0123", "--file", "/tmp/s.md"],
    ["make-task", "--turn", "0123"], ["teamreview", "--file", "/tmp/prompt.md"],
    ["partner", "list"], ["partner", "start", "--type", "codex-gpt61sol-low", "--brief", "/tmp/b.md"], ["partner", "wait"],
    ["partner", "stop", "--all"], ["wait"],
    ["resolve", "Ab12Cd34"], ["resolve", "Ab12Cd34", "--done"], ["sync"], ["verify", "--tested", "abc"],
    ["integrate", "--tested", "abc"], ["tests-failed", "--file", "x.md"], ["merge-request", "my-work"],
    # the administration commands (operations technical §5.2)
    ["instance", "recover", "impl-claude-1"], ["instance", "recover", "impl-claude-1", "--kill"],
    ["reset", "Ab12Cd34"], ["claims"], ["reconcile"], ["reconcile", "--fix"], ["purge-remote"], ["purge-remote", "--remote", "upstream"],
]


class Recorder:
    """A handler table that records which handler ran, with its arguments."""

    def __init__(self):
        self.calls = []
        self.table = {name: self._handler(name) for name in PARSED}

    def _handler(self, name):
        def handle(args):
            self.calls.append((name, args))
            return {"handled": name}
        return handle

    @property
    def names(self):
        return [name for name, _ in self.calls]


@pytest.fixture
def recorder(monkeypatch):
    recorder = Recorder()
    monkeypatch.setattr(v2_cli, "COMMANDS", recorder.table)
    return recorder


@pytest.fixture
def screen(tmp_path):
    path = tmp_path / "screen.txt"
    path.write_text("a saved screen\n")
    return str(path)


@pytest.fixture
def v1_board(git_repo, fake_trello, monkeypatch):
    board = build_v1_board(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    return board


@pytest.fixture
def v2_project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    return project


def set_registry(fake, board_id, **fields):
    """Change (value None: remove) fields of the board's registry block."""
    desc = fake.state["boards"][board_id]["desc"]
    block = {**registry_block(desc), **fields}
    fake.state["boards"][board_id]["desc"] = write_registry_block(
        desc, {name: value for name, value in block.items() if value is not None})


def run(capsys, argv):
    code = v2_cli.main(argv)
    out, err = capsys.readouterr()
    return code, out, err


def argv_with(argv, screen):
    return [screen if word == SCREEN else word for word in argv]


# ---------------------------------------------------------------------- refusal

def test_v1_board_refuses_up_with_migrate_step(v1_board, recorder, capsys):
    code, out, err = run(capsys, ["up"])
    assert code == 40 and out == ""  # config_error
    assert err == f"{UP_START}config_error: {REFUSED_V1}\n"
    code, out, err = run(capsys, ["--json", "up", "analysis=claude-opus55-high"])
    assert err == UP_START
    envelope = json.loads(out)
    assert code == 40 and envelope["ok"] is False and envelope["status"] == "config_error"
    assert envelope["message"] == REFUSED_V1 and envelope["data"] == {"board_version": 1}
    assert recorder.calls == []


def test_schema_2_configuration_on_a_version_1_board_refuses_the_same_way(v2_project, fake_trello, recorder, capsys):
    """`kankan migrate` writes the schema-2 configuration before `board-version: 2` (operations technical §3 steps 6
    and 7): a run interrupted between them leaves a board that still counts as version 1, whatever the file says."""
    set_registry(fake_trello, v2_project.cfg.board_id, **{"board-version": None})
    code, _, err = run(capsys, ["up"])
    assert code == 40 and err == f"{UP_START}config_error: {REFUSED_V1}\n"
    set_registry(fake_trello, v2_project.cfg.board_id, **{"board-version": "1"})
    assert run(capsys, ["start"])[2] == f"config_error: {REFUSED_V1}\n"
    assert recorder.calls == []


def test_v3_board_says_upgrade(v2_project, fake_trello, recorder, capsys):
    set_registry(fake_trello, v2_project.cfg.board_id, **{"board-version": "3"})
    code, _, err = run(capsys, ["up"])
    assert code == 40 and err == f"{UP_START}config_error: {REFUSED_V3}\n"
    _, out, _ = run(capsys, ["--json", "start"])
    assert json.loads(out)["data"] == {"board_version": 3}
    assert recorder.calls == []


def test_a_malformed_board_version_is_refused(v2_project, fake_trello, recorder, capsys):
    set_registry(fake_trello, v2_project.cfg.board_id, **{"board-version": "two"})
    code, _, err = run(capsys, ["up"])
    assert code == 40 and "invalid board-version: 'two'" in err
    assert recorder.calls == []


def test_a_board_bound_to_another_clone_is_still_refused(v2_project, fake_trello, recorder, capsys):
    set_registry(fake_trello, v2_project.cfg.board_id, **{"registry-id": "f" * 32})
    code, _, err = run(capsys, ["up"])
    assert code == 40 and err == f"{UP_START}config_error: {messages.REGISTRY_OTHER_CLONE}\n"
    fake_trello.state["boards"][v2_project.cfg.board_id]["desc"] = "a description without the block"
    code, _, err = run(capsys, ["up"])
    assert code == 40 and err == f"{UP_START}config_error: {messages.REGISTRY_MISSING}\n"
    assert recorder.calls == []


def test_an_uninitialized_clone_refuses(git_repo, recorder, monkeypatch, capsys):
    monkeypatch.chdir(git_repo)
    code, _, err = run(capsys, ["up"])
    assert code == 40 and "kankan is not initialized" in err
    assert recorder.calls == []


# ---------------------------------------------------------------------- the gate lets a version 2 board through

@pytest.mark.parametrize("argv", [["up"], ["up", "analysis=claude-opus55-high:2", "teamreview=codex-gpt61sol-high"],
                                  ["up", "partners=claude-sonnet46-low"], ["autostart", "enable"], ["autostart", "disable"], ["start"]])
def test_a_version_2_board_reaches_the_handler(v2_project, recorder, capsys, argv):
    """The positive control: a gate that refuses everything must not pass the other tests."""
    code, _, err = run(capsys, argv)
    assert (code, err) == (0, UP_START if argv[0] == "up" else "")
    assert recorder.names == [argv[0]]


def test_adapter_check_of_an_instance_reaches_the_handler_on_a_version_2_board(v2_project, recorder, capsys):
    assert run(capsys, ["adapter", "check", "impl-claude-1"])[0] == 0
    (_, args), = recorder.calls
    assert (args.action, args.target, args.harness) == ("check", "impl-claude-1", None)


def test_the_gate_reads_the_description_live(v2_project, fake_trello, recorder, capsys, monkeypatch):
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE")  # the suite reads everything live; this test needs the real freshness
    run(capsys, ["start"])
    set_registry(fake_trello, v2_project.cfg.board_id, **{"board-version": "3"})  # no write mark: only a live read sees it
    assert run(capsys, ["start"])[0] == 40
    assert recorder.names == ["start"]


# ---------------------------------------------------------------------- exemptions

@pytest.mark.parametrize("argv", EXEMPT, ids=lambda argv: " ".join(argv))
def test_exempt_commands_run_on_v1_board(v1_board, recorder, screen, capsys, argv):
    code, _, err = run(capsys, argv_with(argv, screen))
    assert (code, err) == (0, "")
    assert recorder.names == [argv[0]]


def test_init_is_not_checked_by_the_frame(v1_board, recorder, capsys):
    """`init` binds the clone and reads the board's registry block itself (operations technical §2.3)."""
    assert run(capsys, ["init", "https://trello.com/b/abcdefgh/board"])[0] == 0
    assert recorder.names == ["init"]


@pytest.mark.parametrize("argv", REFUSED, ids=lambda argv: " ".join(argv))
def test_everything_else_is_refused_on_v1_board(v1_board, recorder, screen, capsys, argv):
    code, _, err = run(capsys, argv_with(argv, screen))
    progress = UP_START if argv[0] == "up" else ""
    assert code == 40 and err == f"{progress}config_error: {REFUSED_V1}\n"
    assert recorder.calls == []


def test_adapter_check_of_a_directory_is_not_a_saved_screen(v1_board, recorder, git_repo, capsys):
    """Only a file is a saved screen: a directory with an instance's name leaves it an instance."""
    (git_repo / "impl-claude-1").mkdir()
    code, _, err = run(capsys, ["adapter", "check", "impl-claude-1"])
    assert code == 40 and err == f"config_error: {REFUSED_V1}\n"
    assert recorder.calls == []


def test_exempt_commands_need_no_project(tmp_path, recorder, screen, monkeypatch, capsys):
    """Outside any repository: the exempt path never opens the project."""
    def refuse(cwd):
        raise AssertionError("an exempt command opened the project")
    monkeypatch.setattr(Project, "open", staticmethod(refuse))
    monkeypatch.chdir(tmp_path)
    for argv in EXEMPT:
        recorder.calls.clear()
        code, _, err = run(capsys, argv_with(argv, screen))
        assert (code, err) == (0, ""), argv
        assert recorder.names == [argv[0]]


def test_version_runs_on_v1_board(v1_board, recorder, capsys):
    with pytest.raises(SystemExit) as stop:
        v2_cli.main(["--version"])
    assert stop.value.code == 0
    assert capsys.readouterr().out == f"kankan {__version__}\n"
    assert recorder.calls == []


def test_help_describes_the_installed_version(v1_board, recorder, capsys):
    with pytest.raises(SystemExit) as stop:
        v2_cli.main(["--help"])
    assert stop.value.code == 0
    assert f"kankan {__version__}, the phase workflow." in capsys.readouterr().out
    assert recorder.calls == []


def test_a_command_without_a_handler_says_so(v2_project, monkeypatch, capsys):
    monkeypatch.setattr(v2_cli, "COMMANDS", {})
    code, _, err = run(capsys, ["start"])
    assert code == 41 and err == "usage_error: " + messages.V2_NOT_IMPLEMENTED.format(command="start") + "\n"


# ---------------------------------------------------------------------- removed commands (operations technical §9)

REMOVED = [
    (["agent", "claude"], ["`kankan agent` was removed", "`kankan up <phase>=<type>[:<max>]`"]),
    (["agent", "claude", "--qa", "--attach"], ["`kankan agent` was removed"]),
    (["agent", "codex", "--seat", "codex-2", "--json"], ["`kankan agent` was removed"]),
    (["--json", "agent", "claude"], ["`kankan agent` was removed"]),
    (["seat", "start", "claude-1", "--attach"], ["`kankan seat start` was removed", "`kankan up`"]),
    (["seat", "stop", "claude-1"], ["`kankan seat stop` was removed", "`kankan stop [--graceful]`"]),
    (["seat", "remove", "claude-1", "--graceful", "--yes"],
     ["`kankan seat remove` was removed", "`kankan up <phase>=<type>[:<max>]`", "`kankan stop"]),
    (["--json", "seat", "recover", "claude-1", "--kill"],
     ["`kankan seat recover` was removed", "`kankan instance recover <instance> [--kill]`"]),
    (["seat"], ["`kankan seat` was removed", "`kankan instance recover <instance>`"]),
    (["up", "qa=claude"], ["`qa=claude` was removed", "implementation phase"]),
    (["up", "impl=claude-opus55-medium:2", "qa=codex-gpt61sol-high"], ["`qa=codex-gpt61sol-high` was removed"]),
    (["up", "claude=2"], ["`claude=2` was removed", "`<phase>=<type>[:<max>]`", "kankan up impl=claude-opus55-medium:3"]),
    (["up", "--json", "analysis=claude-opus55-high", "codex=1"], ["`codex=1` was removed"]),
    (["autostart", "enable", "claude=2"],
     ["`kankan autostart enable` takes no arguments", "`claude=2` was removed", "`kankan up"]),
    (["autostart", "disable", "claude=1", "qa=claude"], ["`kankan autostart disable` takes no arguments",
                                                         "`claude=1 qa=claude` was removed"]),
    (["--json", "autostart", "enable", "claude=1"], ["takes no arguments"]),
]


@pytest.mark.parametrize("argv, texts", REMOVED, ids=lambda value: " ".join(value) if isinstance(value, list) else "")
def test_removed_commands_name_replacement(tmp_path, monkeypatch, recorder, capsys, argv, texts):
    monkeypatch.chdir(tmp_path)  # outside any repository: nothing needs a project
    code, out, err = run(capsys, argv)
    message = json.loads(out)["message"] if "--json" in argv else err
    status = json.loads(out)["status"] if "--json" in argv else err.split(":")[0]
    assert (code, status) == (41, "usage_error")
    for text in texts:
        assert text in message
    assert recorder.calls == []


def test_removed_commands_answer_before_the_version_refusal(v1_board, recorder, capsys):
    for argv in (["agent", "claude"], ["up", "qa=claude"], ["seat", "stop", "claude-1"]):
        code, _, err = run(capsys, argv)
        assert code == 41 and "was removed" in err, argv
    assert recorder.calls == []


@pytest.mark.parametrize("argv", [["up"], ["up", "analysis=claude-opus55-high:2", "impl=claude-opus55-medium:3,codex-gpt61sol-high:3"],
                                  ["up", "teamreview=", "review=codex-gpt61sol-high"], ["autostart", "enable"]])
def test_the_new_forms_are_not_removed(v2_project, recorder, capsys, argv):
    assert run(capsys, argv)[0] == 0
    assert recorder.names == [argv[0]]
