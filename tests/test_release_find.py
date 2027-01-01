"""``kankan release --find-test-command`` (release T§7, F§4, F§8 test 17), with stand-in harnesses."""
from __future__ import annotations

import json
import os
import shlex
import stat
import sys
from pathlib import Path

import pytest

from kankan import boardsettings, clock, globalcommands, init, messages, release, releasefind, teamreview, tune, \
    usage, worktrees
from kankan.config import atomic_write_json
from kankan.errors import KankanError, Status
from tests.agent_helpers import CLAUDE, CODEX, configure
from tests.conftest import git
from tests.helpers import bind_project, write_settings

TEST = ".venv/bin/python -m pytest -q"
PREPARE = "python -m venv .venv && .venv/bin/pip install -e .[dev]"

# The same stand-in serves as ``claude`` and as ``codex``: it records what it was given and prints ``answer``.
_FAKE = """#!{python}
import json, os, subprocess, sys, time
from pathlib import Path
home = Path({home!r})
(home / "call.json").write_text(json.dumps({{"name": Path(sys.argv[0]).name, "argv": sys.argv[1:],
    "cwd": os.getcwd(), "stdin": sys.stdin.read()}}))
plan = json.loads((home / "plan.json").read_text())
if plan.get("meddle"):
    Path("README.md").write_text("changed")
    Path("junk.txt").write_text("junk")
    subprocess.run(["git", "checkout", "-q", "-b", "agent-branch"], check=True)
sys.stdout.write(plan.get("output", ""))
sys.stdout.flush()
time.sleep(plan.get("sleep", 0))
sys.exit(plan.get("exit", 0))
"""


def answer(test=TEST, prepare=PREPARE, where="docs/developer-manual.md section 1") -> str:
    return "Here it is:\n" + json.dumps({"test_command": test, "prepare_command": prepare, "where": where}) + "\n"


class Harness:
    def __init__(self, home: Path) -> None:
        self.home = home
        self.plan(output=answer())

    def plan(self, **fields: object) -> None:
        (self.home / "plan.json").write_text(json.dumps(fields))

    @property
    def called(self) -> bool:
        return (self.home / "call.json").exists()

    @property
    def call(self) -> dict:
        return json.loads((self.home / "call.json").read_text())


@pytest.fixture
def harness(tmp_path, monkeypatch):
    home = tmp_path / "fake"
    home.mkdir()
    for name in ("claude", "codex"):
        script = home / name
        script.write_text(_FAKE.format(python=sys.executable, home=str(home)))
        script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{home}{os.pathsep}{os.environ['PATH']}")
    return Harness(home)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, harness):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, test_command="")
    configure(project, monkeypatch)
    return project


class Terminal:
    """The user's answers, one per question; then end of input."""

    def __init__(self, *answers: str) -> None:
        self.answers = list(answers)
        self.questions: list[str] = []

    def __call__(self, question: str) -> str:
        self.questions.append(question)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)


def find(project, *answers: str, interactive: bool = True):
    said: list[str] = []
    terminal = Terminal(*answers)
    data, text = releasefind.run(project, init.Asker(terminal, interactive), said.append)
    return data, text, "\n".join(said), terminal


def refused(project, *answers: str, interactive: bool = True) -> KankanError:
    with pytest.raises(KankanError) as err:
        find(project, *answers, interactive=interactive)
    assert err.value.status is Status.NEEDS_ACTION
    return err.value


def local_file(project) -> Path:
    return project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE


def saved(project, key: str):
    return tune.file_value(local_file(project), key)


def pause(project, *harnesses: str) -> None:
    globalcommands.save(project.paths, {name: {"always": {"until": None, "name": None}} for name in harnesses})


def test_a_project_with_a_test_command_starts_no_agent(project, harness):
    write_settings(project.main_checkout, {"test_command": "make test"})
    data, text, _, terminal = find(project)
    assert text == messages.RELEASE_FIND_SET.format(command="make test")
    assert data["test_command"] == "make test" and data["saved"] is False
    assert not harness.called and not terminal.questions


def test_the_accepted_proposal_is_saved_for_this_clone_only(project, harness):
    before = git(project.paths.repo, "status", "--porcelain")
    data, text, said, terminal = find(project, "", "", "y")
    assert data == {"test_command": TEST, "prepare_command": PREPARE, "where": "docs/developer-manual.md section 1",
                    "agent_type": CLAUDE, "saved": True}
    assert text == messages.RELEASE_FIND_SAVED
    assert saved(project, "test_command") == TEST and saved(project, "release_prepare_command") == PREPARE
    assert tune.Settings.load(project.main_checkout).get("test_command") == TEST
    assert git(project.paths.repo, "status", "--porcelain") == before  # the local file is ignored
    assert TEST in said and PREPARE in said and "developer-manual.md" in said and messages.RELEASE_FIND_WARNINGS in said
    assert [question.split("[")[0] for question in terminal.questions][:2] == [
        messages.RELEASE_FIND_ASK_TEST.split("[")[0], messages.RELEASE_FIND_ASK_PREPARE.split("[")[0]]


def test_the_agent_reads_the_integration_tip_with_the_prompt_on_its_input(project, harness):
    repo = project.paths.repo
    git(repo, "checkout", "-q", "kankan-agents")
    (repo / "only-here.txt").write_text("x")
    git(repo, "add", "only-here.txt")
    git(repo, "commit", "-q", "-m", "work")
    git(repo, "checkout", "-q", "main")
    find(project, "", "", "n")
    folder = project.paths.worktree_root / release.FOLDER
    call = harness.call
    assert call["name"] == "claude" and "--model" in call["argv"]
    assert Path(call["cwd"]) == folder and (folder / "only-here.txt").exists()
    assert call["stdin"] == messages.RELEASE_FIND_PROMPT
    assert not (worktrees.git_dir(folder) / releasefind.PROMPT_NAME).exists()


def test_the_folder_is_reset_whatever_the_agent_did(project, harness):
    harness.plan(output=answer(), meddle=True)
    find(project, "", "", "n")
    folder = project.paths.worktree_root / release.FOLDER
    assert (folder / "README.md").read_text() == "hello\n" and not (folder / "junk.txt").exists()
    assert worktrees.detached(folder)


def test_both_commands_can_be_edited(project, harness):
    data, _, _, _ = find(project, "make check", "-", "yes")
    assert data["test_command"] == "make check" and data["prepare_command"] is None and data["saved"] is True
    assert saved(project, "test_command") == "make check"
    assert saved(project, "release_prepare_command") is None


def test_no_preparation_clears_a_preparation_already_set(project, harness):
    write_settings(project.main_checkout, {"release_prepare_command": "old"})
    find(project, "", "-", "y")
    assert tune.Settings.load(project.main_checkout).get("release_prepare_command") == ""


def test_a_bad_edit_is_asked_again(project, harness):
    _, _, said, terminal = find(project, "x" * 1001, "make\tcheck", "make check", "", "y")
    assert messages.RELEASE_FIND_BAD_COMMAND.format(maximum=releasefind.MAXIMUM) in said
    assert saved(project, "test_command") == "make check"
    assert len(terminal.questions) == 5


@pytest.mark.parametrize("answers", [("", "", "n"), ("", "", ""), ("-",), (), ("",), ("", "")])
def test_declining_saves_nothing(project, harness, answers):
    data, text, _, _ = find(project, *answers)
    assert data["saved"] is False and text == messages.RELEASE_FIND_DECLINED
    assert saved(project, "test_command") is None and saved(project, "release_prepare_command") is None


def test_without_a_terminal_the_proposal_is_the_answer(project, harness):
    data, text, _, terminal = find(project, interactive=False)
    assert TEST in text and PREPARE in text and messages.RELEASE_FIND_WARNINGS in text
    assert text.endswith(messages.RELEASE_FIND_NOT_SAVED)
    assert data["test_command"] == TEST and data["saved"] is False and not terminal.questions
    assert saved(project, "test_command") is None


@pytest.mark.parametrize("command", [
    r"printf 'a\tb\\n' && echo C:\x", "make test # all", "A=1 B=x=y make test", 'echo "quoted" \'single\'',
    "pytest -k 'è ü ☃'", "make test \\", "! true", "key: value"])
def test_an_accepted_command_reads_back_as_it_was(project, harness, command):
    harness.plan(output=answer(command, None))
    data, *_ = find(project, "", "", "y")
    assert data["test_command"] == command
    tune.Settings._cache.clear()
    assert tune.Settings.load(project.main_checkout).get("test_command") == command


def test_an_answer_without_a_test_command_saves_nothing(project, harness):
    harness.plan(output=answer(None, None))
    error = refused(project)
    assert error.data["reason"] == "not_found"
    assert error.message == messages.RELEASE_FIND_NOTHING.format(type=CLAUDE)
    assert saved(project, "test_command") is None


@pytest.mark.parametrize("output", [
    "no JSON at all",
    messages.RELEASE_FIND_PROMPT,  # an echoed prompt never matches
    "{\"test_command\": ",
    answer("make a\nmake b"),
    answer("x" * 1001),
    answer(""),
    answer(3),
    answer("make test", "a\nb"),
    answer("make \u0007"),
    answer("make \u2028 test"),
])
def test_an_unusable_answer_saves_nothing(project, harness, output):
    harness.plan(output=output)
    error = refused(project)
    assert error.data["reason"] == "invalid_answer"
    assert error.message == messages.RELEASE_FIND_INVALID.format(type=CLAUDE)
    assert saved(project, "test_command") is None


def test_the_last_answer_counts_also_after_a_failed_exit(project, harness):
    harness.plan(output=answer("first") + "```json\n" + answer("second") + "```\n", exit=1)
    data, *_ = find(project, "", "", "n")
    assert data["test_command"] == "second"


@pytest.mark.parametrize("output, explained", [
    ("boom", messages.RELEASE_EXIT_CODE.format(code=3)),
    ("Error: You've hit your session limit · resets 3pm\n", "usage_limit"),
    ("Not logged in · Please run /login\n", "logged_out"),
])
def test_a_failed_run_is_explained(project, harness, output, explained):
    harness.plan(output=output, exit=3)
    error = refused(project)
    assert error.data["reason"] == "agent_failed"
    assert error.message == messages.RELEASE_FIND_FAILED.format(type=CLAUDE, error=explained)


def test_an_agent_that_does_not_answer_in_time_is_ended(project, harness, monkeypatch):
    monkeypatch.setattr(releasefind, "SECONDS", 2)
    harness.plan(output=answer(), sleep=60)
    error = refused(project)
    assert error.data["reason"] == "timeout"
    assert saved(project, "test_command") is None


def test_an_interruption_saves_nothing_and_resets_the_folder(project, harness, monkeypatch):
    def interrupted(*_: object, **__: object):
        raise KeyboardInterrupt

    monkeypatch.setattr(releasefind.integrate, "run_command", interrupted)
    error = refused(project)
    assert error.data["reason"] == "interrupted"
    assert saved(project, "test_command") is None


def test_the_first_available_type_by_name_is_asked(project, harness):
    pause(project, "claude")
    data, *_ = find(project, "", "", "n")
    assert data["agent_type"] == CODEX and harness.call["name"] == "codex"


def test_without_an_available_type_the_reasons_are_told(project, harness):
    pause(project, "claude", "codex")
    error = refused(project)
    assert error.data["reason"] == "no_agent"
    assert "claude" in error.message and "codex" in error.message
    assert not harness.called


def test_a_project_without_analysis_types_says_so(project, harness):
    project.cfg.agents = {}
    error = refused(project)
    assert error.message == messages.RELEASE_FIND_NO_AGENT.format(reasons=messages.RELEASE_FIND_NO_TYPES)


def test_a_release_already_running_is_refused(project, harness):
    with release.lock(project):
        import threading
        caught: list[KankanError] = []

        def other() -> None:
            try:
                find(project)
            except KankanError as err:
                caught.append(err)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join(30)
    assert caught and caught[0].data["reason"] == "running"
    assert not harness.called


@pytest.mark.parametrize("type_name, unsaved", [
    (CLAUDE, "--no-session-persistence"), (CODEX, "--ephemeral")])
def test_the_search_saves_no_conversation(project, tmp_path, type_name, unsaved):
    """card-cost T§5.2: the release search keeps the unsaved arguments of the team review command."""
    agent_type = next(t for t in boardsettings.phase_types(project, "analysis") if t.name == type_name)
    assert unsaved in shlex.split(releasefind.command_line(project, agent_type, tmp_path / "prompt"))


def test_the_command_line_holds_the_wrapped_harness_command(project, harness, tmp_path):
    from kankan import boardsettings
    agent_type = next(t for t in boardsettings.phase_types(project, "analysis") if t.name == CLAUDE)
    prompt = tmp_path / "prompt"
    line = releasefind.command_line(project, agent_type, prompt)
    argv = shlex.split(line)
    assert argv[:4] == ["bash", str(teamreview.WRAPPER), str(prompt.resolve()), "--"]
    assert argv[4] == "claude"
    assert prompt.read_text() == messages.RELEASE_FIND_PROMPT
    assert stat.S_IMODE(prompt.stat().st_mode) == 0o600


@pytest.mark.parametrize("writes", [0, 1, 2])
def test_an_interruption_while_saving_says_to_check_the_settings(project, harness, monkeypatch, writes):
    """``writes`` settings are saved before Ctrl-C: the second one is the last."""
    real = tune.write_value
    done: list[str] = []

    def interrupting(path: Path, key: str, value: str) -> None:
        if len(done) < writes:
            real(path, key, value)
            done.append(key)
        if len(done) == writes:
            raise KeyboardInterrupt

    monkeypatch.setattr(releasefind.tune, "write_value", interrupting)
    error = refused(project, "", "", "y")
    assert error.data["reason"] == "interrupted"
    late = writes > 0
    assert error.message == (messages.RELEASE_FIND_INTERRUPTED_LATE if late else messages.RELEASE_FIND_INTERRUPTED)
    assert saved(project, "test_command") == (TEST if late else None)


def reserve_on(project, *harnesses):
    """The `reserve ...` items of ``harnesses`` ticked, as the dispatcher records it."""
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": {}, "reserves": sorted(harnesses)})


def reading(project, harness, used, resets_in=7200):
    """A fresh reading of ``harness``: ``used`` percent of the short window; returns the window's reset."""
    at = clock.now().timestamp()
    reset = int(at) + resets_in
    adapter = boardsettings.adapters_for(project)[harness]
    usage._store(usage.cache_key(adapter), {"short": {"name": "5h", "used": used, "resets_at": reset},
                                            "week": {"name": "week", "used": 20, "resets_at": reset + 86400},
                                            "at": at, "tried_at": at, "error": None})
    return reset


def test_the_reserve_does_not_keep_the_release_from_asking_a_claude_type(project, harness):
    """usage-reserve F§8 test 17: the user asks at the terminal, so a reserve that holds is ignored."""
    reading(project, "claude", 85)
    reserve_on(project, "claude")
    data, *_ = find(project, "", "", "n")
    assert data["agent_type"] == CLAUDE and harness.call["name"] == "claude"


def test_release_discovery_encodes_the_agy_prompt(project, agent_path, tmp_path, monkeypatch):
    import subprocess
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    adapter = boardsettings.adapters_for(project)
    agent_type = parse_type("agy-geminihelium-high", adapter)
    answer = {"test_command": TEST, "prepare_command": PREPARE, "where": "test configuration"}
    captured = tmp_path / "captured.json"
    scenario = tmp_path / "release-agy.json"
    scenario.write_text(json.dumps({"agy": {"stream_response": json.dumps(answer), "stream_prompt": str(captured)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    command = releasefind.command_line(project, agent_type, tmp_path / "prompt")
    result = subprocess.run(shlex.split(command), cwd=project.main_checkout, capture_output=True, timeout=30, text=True)
    assert result.returncode == 0 and json.loads(result.stdout) == answer
    assert json.loads(captured.read_text())["message"]["content"] == messages.RELEASE_FIND_PROMPT
