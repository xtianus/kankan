"""The team review loop of an implementation (teamreview-loop T§3–§6, T§9): the command, who is asked, the requests,
the record, the conversations' sessions and their deletion. The wrapper's own tests are in test_teamreview_keep.py."""

import json
import os
import re
import stat
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kankan import (agentcmds, auditlog, boardconfig, boardsettings, checklists, clock, costs, globalcommands,
                    launcher, messages, partners, procutil, reviewloop, stopall, teamreview)
from kankan.config import save_config
from tests.agent_helpers import CODEX, Agents, configure
from tests.helpers import bind_project, enable_devin
from tests.launcher_fakes import FakeTmux

CLAUDE_MATE = "claude-opus55-high"
DEVIN_MATE = "devin-swe21-medium"

# A stand-in for `claude`, `codex` and `devin`. It reads what to do from `behaviour.json` beside it and writes the
# harness's artifacts: an answer, Codex's `thread.started` event and report file, Devin's export file.
STAND_IN = """#!{python}
import json, sys, time, uuid
from pathlib import Path
name = Path(sys.argv[0]).name
data = sys.stdin.buffer.read()
do = json.loads((Path(sys.argv[0]).parent / "behaviour.json").read_text()).get(name, {{}})
args = sys.argv[1:]
answer = do.get("answer", "finding 1")
if name == "codex":
    if do.get("thread", True):
        print(json.dumps({{"type": "thread.started", "thread_id": do.get("thread_id") or str(uuid.uuid4())}}))
    if answer:
        Path(args[args.index("--output-last-message") + 1]).write_text(answer)
else:
    if name == "devin" and "--export" in args:
        Path(args[args.index("--export") + 1]).write_text(json.dumps({{"session_id": do.get("session", "devin-1")}}))
    sys.stdout.write(answer)
sys.stdout.flush()
time.sleep(do.get("sleep", 0))
sys.exit(do.get("code", 0))
"""


class Loop:
    def __init__(self, tmp_path, agents, monkeypatch):
        self.tmp, self.agents, self.project = tmp_path, agents, agents.project
        self.bin = tmp_path / "stand-ins"
        self.claude_store = tmp_path / "claude-store"
        self.codex_store = tmp_path / "codex-store"
        self.bin.mkdir()
        for name in ("claude", "codex", "devin"):
            (self.bin / name).write_text(STAND_IN.format(python=sys.executable))
            (self.bin / name).chmod(0o755)
        self.behaviour({})
        monkeypatch.setenv("PATH", f"{self.bin}{os.pathsep}{os.environ['PATH']}")
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(self.claude_store))
        monkeypatch.setenv("CODEX_HOME", str(self.codex_store))
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "lead-claude")
        monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
        self.card = None

    def behaviour(self, data):
        (self.bin / "behaviour.json").write_text(json.dumps(data))

    def select(self, *names):
        project = self.project
        project.cfg.agents["teamreview"] = list(names)
        save_config(project.paths, project.cfg)
        boardsettings._save(project, boardconfig.SettingsState(settings={"teamreview": {
            "value": {name.split("-", 1)[0]: name for name in names},
        }}))

    def start(self, **fields):
        self.card = self.agents.fake.add_card(self.project.cfg.lists["impl"], "Team review")
        self.agent = self.agents.activate(self.card, "impl", **fields)
        return self.agent

    def file(self, name, text):
        path = self.tmp / name
        path.write_text(text)
        return str(path)

    def ok(self, *argv):
        return self.agent.ok("teamreview", *argv)

    def run(self, *argv):
        return self.agent.run("teamreview", *argv)[1]

    def first(self, text="the request"):
        return self.ok("--file", self.file("request", text))

    def further(self, number, *checks, text="check the fix"):
        argv = ["--round", str(number)]
        for conversation in checks:
            argv += ["--check", f"{conversation}={self.file(f'check{conversation}', f'{text} {conversation}')}"]
        return self.ok(*argv)

    def answer(self, result):
        """Run every command of a round as the agent does."""
        return [subprocess.run(mate["argv"], cwd=result["cwd"], capture_output=True, timeout=30)
                for mate in result["teammates"]]

    def task_folder(self):
        return partners.task_dir(self.project.paths, self.agent.instance, self.agent.state().task["id"])

    def folder(self):
        return self.task_folder() / reviewloop.FOLDER

    def data(self):
        return json.loads((self.folder() / "loop.json").read_text())

    def transcript(self, conversation):
        """A transcript of the conversation where its harness would keep it."""
        session = conversation["session"]
        if conversation["harness"] == "claude":
            name = re.sub(r"[^A-Za-z0-9-]", "-", conversation["worktree"])
            path = self.claude_store / "projects" / name / f"{session}.jsonl"
        else:
            path = self.codex_store / "sessions" / "2026" / "10" / "01" / f"rollout-2026-10-01T10-00-00-{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("transcript")
        return path


@pytest.fixture
def agents(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    found = Agents(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


@pytest.fixture
def loop(agents, tmp_path, monkeypatch):
    found = Loop(tmp_path, agents, monkeypatch)
    found.select(CLAUDE_MATE, CODEX)
    return found


def shape(result):
    return [(mate["type"], mate["role"], mate["conversation"]) for mate in result["teammates"]]


def status_of(envelope):
    return envelope["status"], envelope["message"]


# ---------------------------------------------------------------------- the command (T§3)


def test_round_one_asks_everybody_and_reports_the_round(loop):
    loop.start()
    result = loop.first()
    assert shape(result) == [(CLAUDE_MATE, "new", 1), (CODEX, "new", 2)]
    assert (result["round"], result["max_rounds"], result["not_continued"], result["skipped"]) == (1, 3, [], None)
    assert [mate["argv"][1] for mate in result["teammates"]] == [str(reviewloop.WRAPPER)] * 2
    assert [run.returncode for run in loop.answer(result)] == [0, 0]
    assert [r["role"] for r in loop.data()["rounds"][0]["requests"]] == ["new", "new"]


def test_a_round_one_without_a_request_lists_commands_and_records_nothing(loop):
    loop.start()
    result = loop.ok()
    assert (result["round"], result["max_rounds"]) == (None, None)
    assert [mate["role"] for mate in result["teammates"]] == [None, None]
    assert not loop.folder().exists()


def test_round_limit_and_order_of_rounds(loop):
    loop.start()
    request = loop.file("request", "r")
    assert status_of(loop.run("--round", "4"))[0] == "needs_action"
    assert messages.TEAMREVIEW_LIMIT.format(round=4, rounds=3) in loop.run("--round", "4")["message"]
    for number in ("0", "-1", "2", "3"):
        assert loop.run("--round", number)["status"] == "usage_error", number
    loop.ok("--file", request)
    assert loop.run("--round", "3")["status"] == "usage_error"


def test_options_refused_in_the_wrong_place(loop):
    loop.start()
    request = loop.file("request", "r")
    assert loop.run("--file", request, "--round", "2")["status"] == "usage_error"  # nothing recorded yet
    assert loop.run("--file", request, "--check", f"1={request}")["status"] == "usage_error"
    assert loop.run("--file", request, "--fixes", request)["status"] == "usage_error"  # three rounds allowed
    loop.ok("--file", request)
    assert loop.run("--round", "2", "--file", request)["status"] == "usage_error"
    for value in ("x", "1", "=a", "one=a"):
        assert loop.run("--round", "2", "--check", value)["status"] == "usage_error", value
    assert loop.run("--round", "2", "--check", f"9={request}")["status"] == "usage_error"
    assert loop.run("--round", "2", "--check", f"1={request}", "--check", f"1={request}")["status"] == "usage_error"
    missing = str(loop.tmp / "missing")
    refused = loop.run("--round", "2", "--check", f"1={missing}")
    assert refused["status"] == "needs_action" and missing in refused["message"]
    refused = loop.run("--file", missing)
    assert refused["status"] == "needs_action" and missing in refused["message"]
    assert loop.run("--round", "2", "--check", f"{'9' * 5000}={request}")["status"] == "usage_error"
    assert len(loop.data()["rounds"]) == 1


def test_fixes_needs_a_request_and_a_returned_card(loop):
    loop.start(review_seq=1)
    request = loop.file("request", "r")
    assert loop.run("--fixes", request)["status"] == "usage_error"
    assert loop.run("--round", "2")["status"] == "needs_action"  # only one round
    assert not loop.folder().exists()


@pytest.mark.parametrize("option", ["--round", "--fixes", "--check"])
def test_analysis_refuses_the_loop_options(loop, option):
    """T§3: the three new options are a usage_error in analysis."""
    card = loop.agents.fake.add_card(loop.project.cfg.lists["analysis"], "Team review")
    loop.agent = loop.agents.activate(card, "analysis")
    value = {"--round": "1", "--fixes": loop.file("f", "x"), "--check": "1=" + loop.file("c", "x")}[option]
    assert status_of(loop.run(option, value)) == ("usage_error", messages.TEAMREVIEW_LOOP_OPTIONS)


def test_analysis_is_unchanged_and_keeps_nothing(loop):
    card = loop.agents.fake.add_card(loop.project.cfg.lists["analysis"], "Team review")
    loop.agent = loop.agents.activate(card, "analysis")
    result = loop.first()
    assert (result["round"], result["max_rounds"], result["not_continued"]) == (None, None, [])
    assert [mate["conversation"] for mate in result["teammates"]] == [None, None]
    assert [mate["argv"][1] for mate in result["teammates"]] == [str(teamreview.WRAPPER)] * 2
    codex = result["teammates"][1]["argv"]
    assert "--ephemeral" in codex
    assert "--no-session-persistence" in result["teammates"][0]["argv"]
    assert not loop.folder().exists()


def test_nobody_available_skips_round_one_and_writes_nothing(loop):
    loop.select(CLAUDE_MATE)
    globalcommands.save(loop.project.paths, {"claude": {"always": {"until": None, "name": None}}})
    loop.start()
    result = loop.first()
    assert result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE and result["teammates"] == []
    assert result["notes"] and not loop.folder().exists()


def test_nobody_available_on_a_returned_card(loop):
    globalcommands.save(loop.project.paths, {h: {"always": {"until": None, "name": None}} for h in ("claude", "codex")})
    loop.start(review_seq=1)
    request = loop.file("request", "r")
    result = loop.ok("--file", request, "--fixes", request)
    assert result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE and result["teammates"] == []
    assert not loop.folder().exists()


def test_skip_item_ticked_between_rounds(loop):
    loop.start()
    loop.answer(loop.first())
    checklists.ensure_items(loop.project.board, loop.project.trello.card(loop.card["id"]), checklists.WORKFLOW,
                            [("skip teamreview in implementation", True)])
    result = loop.further(2, 1)
    assert "skip teamreview in implementation" in result["skipped"] and result["teammates"] == []
    assert len(loop.data()["rounds"]) == 1


def test_repeating_a_round_drops_it_and_the_later_ones_but_keeps_their_conversations(loop):
    loop.start()
    loop.answer(loop.first())
    second = loop.further(2, 1)
    loop.answer(second)
    loop.further(3, 1)
    assert len(loop.data()["rounds"]) == 3
    again = loop.further(2, 2)
    data = loop.data()
    assert len(data["rounds"]) == 2
    folders = [r["folder"] for round_ in data["rounds"] for r in round_["requests"]]
    assert len(set(folders)) == len(folders) and max(folders) == max(int(p.name) for p in loop.folder().iterdir()
                                                                     if p.name.isdigit())
    numbers = [c["number"] for c in data["conversations"]]
    assert len(set(numbers)) == len(numbers)
    dropped = set(numbers) - {r["conversation"] for round_ in data["rounds"] for r in round_["requests"]}
    assert dropped and all(mate["conversation"] not in dropped for mate in again["teammates"])


def test_a_repeated_round_does_not_continue_a_conversation_that_was_checked(loop):
    answered(loop)
    loop.answer(loop.further(2, 1))
    expected = [{"conversation": 1, "type": CLAUDE_MATE, "reason": messages.TEAMREVIEW_DISCARDED}]
    for _ in range(2):
        again = loop.further(2, 1)
        assert again["not_continued"] == expected
        assert [mate["role"] for mate in again["teammates"]] == ["new"]


def test_a_repeated_round_continues_a_conversation_whose_check_never_ran(loop):
    answered(loop)
    second = loop.further(2, 1)
    again = loop.further(2, 1)
    assert again["not_continued"] == []
    assert shape(again)[0] == (CLAUDE_MATE, "check", 1)
    assert [run.returncode for run in loop.answer(second)] == [1, 1]
    assert not list(loop.folder().glob(f"{Path(second['teammates'][0]['argv'][2]).name}/output.log"))
    assert [run.returncode for run in loop.answer(again)] == [0, 0]


def test_repeating_round_one_starts_over(loop):
    loop.start()
    loop.first()
    result = loop.first()
    assert [mate["conversation"] for mate in result["teammates"]] == [3, 4]
    assert len(loop.data()["rounds"]) == 1 and len(loop.data()["conversations"]) == 4


def test_round_is_logged(loop, monkeypatch):
    loop.start()
    seen = []
    original = agentcmds.AgentContext.log
    monkeypatch.setattr(agentcmds.AgentContext, "log",
                        lambda self, event, **fields: (seen.append((event, fields)), original(self, event, **fields)))
    loop.first()
    [(_, fields)] = [item for item in seen if item[0] == "teamreview_round"]
    assert fields == {"round": 1, "teammates": [{"type": CLAUDE_MATE, "role": "new"}, {"type": CODEX, "role": "new"}]}


def test_the_text_form_names_the_round_and_the_conversations(loop):
    loop.start()
    loop.agent.env()
    ctx = agentcmds.context("teamreview", project=loop.project)
    review = teamreview.prepare(ctx, Path(loop.file("request", "r")))
    text = review.text()
    assert messages.TEAMREVIEW_ROUND_TEXT.format(round=1, rounds=3) in text
    assert "conversation 2 (new): " in text


# ---------------------------------------------------------------------- who is asked (T§3)


@pytest.mark.parametrize("review_seq, test_failure_seq, test_failures, returns", [
    (0, 0, 0, 0), (1, 0, 0, 1), (0, 1, 1, 1), (0, 0, 2, 2), (0, 3, 0, 3), (1, 2, 0, 3), (2, 1, 1, 3),
])
def test_returns_counts_reviews_and_test_failures(review_seq, test_failure_seq, test_failures, returns):
    """T§3: `test_failures` returns to 0 after Blocked, `test_failure_seq` is never reset."""
    from kankan.cards import Record
    record = Record(card="c", short="s", stage="impl", review_seq=review_seq, test_failure_seq=test_failure_seq,
                    test_failures=test_failures)
    assert reviewloop.returns(record) == returns
    assert reviewloop.max_rounds(record) == (1 if returns else 3)


def test_a_card_that_left_blocked_keeps_its_single_round(loop):
    loop.start(test_failure_seq=3, test_failures=0)
    assert loop.ok("--file", loop.file("request", "r"))["max_rounds"] == 1


@pytest.mark.parametrize("fields, checker, looker", [
    (dict(review_seq=1), 0, 1), (dict(test_failure_seq=2), 1, 0), (dict(review_seq=2, test_failure_seq=1), 0, 1),
])
def test_a_returned_card_has_one_check_and_one_new_look(loop, fields, checker, looker):
    loop.start(**fields)
    names = [CLAUDE_MATE, CODEX]
    request = loop.file("request", "the change")
    fixes = loop.file("fixes", "the report")
    result = loop.ok("--file", request, "--fixes", fixes)
    assert shape(result) == [(names[checker], "fixes", 1), (names[looker], "new", 2)]
    assert result["max_rounds"] == 1
    prompts = [Path(mate["argv"][2], "prompt.md").read_bytes() for mate in result["teammates"]]
    preamble = messages.TEAMREVIEW_PREAMBLE.format(budget=10, minutes=15).encode()
    assert prompts == [preamble + b"the report", preamble + b"the change"]


def test_a_single_teammate_does_both_in_two_conversations(loop):
    loop.select(CODEX)
    loop.start(review_seq=1)
    request = loop.file("request", "r")
    assert shape(loop.ok("--file", request, "--fixes", request)) == [(CODEX, "fixes", 1), (CODEX, "new", 2)]


def test_a_returned_card_without_fixes_asks_everybody(loop):
    """An override skill that knows nothing of --fixes."""
    loop.start(review_seq=1)
    assert shape(loop.first()) == [(CLAUDE_MATE, "new", 1), (CODEX, "new", 2)]


def test_one_teammate_checks_and_looks_in_separate_conversations(loop):
    loop.select(CLAUDE_MATE)
    loop.start()
    loop.answer(loop.first())
    result = loop.further(2, 1)
    assert shape(result) == [(CLAUDE_MATE, "check", 1), (CLAUDE_MATE, "new", 2)]


def test_the_new_look_goes_round_two_teammates(loop):
    loop.start()
    loop.answer(loop.first())
    second = loop.further(2, 1)
    assert shape(second) == [(CLAUDE_MATE, "check", 1), (CLAUDE_MATE, "new", 3)]
    loop.answer(second)
    third = loop.further(3, 3)
    assert shape(third) == [(CLAUDE_MATE, "check", 3), (CODEX, "new", 4)]  # Claude took one look already


def test_new_look_with_three_teammates(agent_path, loop):
    enable_devin(agent_path)
    loop.select(CLAUDE_MATE, CODEX, DEVIN_MATE)
    loop.start()
    first = loop.first()
    assert [mate["type"] for mate in first["teammates"]] == [CLAUDE_MATE, CODEX, DEVIN_MATE]
    loop.answer(first)
    looks = [loop.further(2)]
    loop.answer(looks[0])
    looks.append(loop.further(3))
    assert [shape(r)[0][0] for r in looks] == [CLAUDE_MATE, CODEX]
    assert all(mate["role"] == "new" for r in looks for mate in r["teammates"])


@pytest.mark.parametrize("failing", [{"code": 3}, {"answer": ""}])
def test_a_teammate_that_did_not_answer_comes_last(loop, failing):
    loop.behaviour({"claude": failing})
    loop.start()
    loop.answer(loop.first())
    loop.behaviour({})
    assert [mate["type"] for mate in loop.further(2)["teammates"]] == [CODEX]


def test_an_empty_report_with_output_is_not_an_answer(loop):
    """A Codex output holds events also without an answer."""
    loop.select(CODEX)
    loop.behaviour({"codex": {"answer": ""}})
    loop.start()
    loop.answer(loop.first())
    result = loop.further(2, 1)
    assert result["not_continued"] == [{"conversation": 1, "type": CODEX,
                                        "reason": messages.TEAMREVIEW_NOT_ANSWERED}]
    assert shape(result) == [(CODEX, "new", 2)]


def test_round_three_checks_the_conversations_of_round_two(loop):
    loop.select(CLAUDE_MATE)
    loop.start()
    loop.answer(loop.first())
    loop.answer(loop.further(2, 1))
    result = loop.further(3, 1, 2)
    assert shape(result) == [(CLAUDE_MATE, "check", 1), (CLAUDE_MATE, "check", 2), (CLAUDE_MATE, "new", 3)]


def test_a_new_look_gets_the_bytes_of_round_one(loop):
    loop.start()
    loop.answer(loop.first("the request\nwith two lines"))
    second = loop.further(2)
    third_name = loop.further(2)
    first_bytes = Path(loop.folder() / "1" / "prompt.md").read_bytes()
    for result in (second, third_name):
        [mate] = result["teammates"]
        assert Path(mate["argv"][2], "prompt.md").read_bytes() == first_bytes
    assert first_bytes.endswith(b"the request\nwith two lines")


def test_a_check_gets_its_instruction_and_its_own_request(loop):
    loop.start()
    loop.answer(loop.first("THE-ROUND-ONE-REQUEST"))
    check = loop.further(2, 2, text="FINDING-TEXT")["teammates"][0]
    text = Path(check["argv"][2], "prompt.md").read_bytes()
    assert text == messages.TEAMREVIEW_CHECK_PREAMBLE.format(budget=10, minutes=15).encode() + b"FINDING-TEXT 2"
    assert b"read them again" in text and b"THE-ROUND-ONE-REQUEST" not in text


def test_the_private_modes_of_the_record(loop):
    loop.start()
    loop.answer(loop.first())
    for path in [loop.folder(), loop.folder() / "1", loop.folder() / "2"]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o700, path
    request = loop.folder() / str(loop.data()["rounds"][0]["request"]) / "request.md"
    for path in [request, loop.folder() / "loop.json"]:
        assert stat.S_IMODE(path.stat().st_mode) == 0o600, path
    for number in ("1", "2"):
        for path in (loop.folder() / number).iterdir():
            if path.name in ("report.md", "export.json"):
                continue  # written by the harness: the folder protects it
            if path.name == "started":
                assert stat.S_IMODE(path.stat().st_mode) == 0o700, path
                continue
            assert stat.S_IMODE(path.stat().st_mode) == 0o600, path


# ---------------------------------------------------------------------- not continued (T§3)


def check_refused(loop, reason, conversation=1):
    result = loop.further(2, conversation)
    assert result["not_continued"] == [{"conversation": conversation, "type": CLAUDE_MATE, "reason": reason}]
    assert all(mate["role"] == "new" for mate in result["teammates"])
    return result


def answered(loop):
    loop.start()
    loop.answer(loop.first())


def test_not_continued_when_no_longer_selected(loop):
    answered(loop)
    loop.select(CODEX)
    check_refused(loop, messages.TEAMREVIEW_NOT_SELECTED)


def test_not_continued_when_the_effort_changed(loop):
    answered(loop)
    loop.select("claude-opus55-max", CODEX)
    check_refused(loop, messages.TEAMREVIEW_NOT_SELECTED)


def test_not_continued_when_the_harness_is_unavailable(loop):
    answered(loop)
    globalcommands.save(loop.project.paths, {"claude": {"always": {"until": None, "name": None}}})
    check_refused(loop, messages.TEAMREVIEW_PAUSED.format(harness="claude"))


def test_not_continued_without_a_continue_template(loop):
    tune_dir = loop.project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"claude": {"teamreview_continue": []}}))
    answered(loop)
    check_refused(loop, messages.TEAMREVIEW_NOT_CONTINUABLE.format(harness="claude"))


def override(loop, data):
    tune_dir = loop.project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps(data))


MISSING = ["no-such-program", "--model", "{model}", "--effort", "{effort}"]


def test_a_missing_keep_executable_leaves_the_teammate_out_of_the_loop(loop):
    override(loop, {"claude": {"teamreview_keep": MISSING}})
    loop.start()
    result = loop.first()
    assert shape(result) == [(CODEX, "new", 1)]
    assert result["notes"] == [messages.TEAMREVIEW_NOT_INSTALLED.format(harness="claude")]


def test_a_missing_keep_executable_does_not_touch_analysis(loop):
    override(loop, {"claude": {"teamreview_keep": MISSING}})
    card = loop.agents.fake.add_card(loop.project.cfg.lists["analysis"], "Analyse")
    loop.agent = loop.agents.activate(card, "analysis")
    result = loop.first()
    assert [mate["type"] for mate in result["teammates"]] == [CLAUDE_MATE, CODEX]
    assert result["notes"] == []


def test_not_continued_when_the_continue_executable_is_missing(loop):
    override(loop, {"claude": {"teamreview_continue": [*MISSING, "--resume", "{session}"]}})
    answered(loop)
    check_refused(loop, messages.TEAMREVIEW_NOT_INSTALLED.format(harness="claude"))


def test_not_continued_when_the_session_was_deleted(loop):
    answered(loop)
    data = loop.data()
    data["conversations"][0]["session_deleted"] = True
    (loop.folder() / "loop.json").write_text(json.dumps(data))
    check_refused(loop, messages.TEAMREVIEW_NOT_KEPT)


def test_a_harness_without_a_keep_template_is_recorded_but_not_kept(loop):
    tune_dir = loop.project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"claude": {"teamreview": [
        "claude", "-p", "--model", "{model}", "--effort", "{effort}"]}}))
    loop.start()
    result = loop.first()
    assert "--session-id" not in result["teammates"][0]["argv"]
    loop.answer(result)
    data = loop.data()
    assert data["conversations"][0]["kept"] is False and data["conversations"][0]["session"] is None
    check_refused(loop, messages.TEAMREVIEW_NOT_CONTINUABLE.format(harness="claude"))


def test_login_restart_in_a_task_leaves_the_conversations_not_kept(loop):
    """T§6: the conversations are deleted and a later check finds them not kept."""
    answered(loop)
    paths, instance = loop.project.paths, loop.agent.instance
    task = loop.agent.state().task["id"]
    partners.end_attempts(paths, instance, delete_sessions=True)
    assert all(c["session_deleted"] for c in loop.data()["conversations"])
    partners.reopen_task(paths, instance, task)
    check_refused(loop, messages.TEAMREVIEW_NOT_KEPT)


def test_a_failed_deletion_at_a_login_restart_does_not_stop_team_review(loop, monkeypatch):
    """T§6: the deletion is retried at the end of the task, without keeping the fence."""
    answered(loop)
    paths, instance = loop.project.paths, loop.agent.instance
    monkeypatch.setattr(partners, "delete_session", lambda *args, **kwargs: False)
    partners.end_attempts(paths, instance, delete_sessions=True)
    partners.reopen_task(paths, instance, loop.agent.state().task["id"])
    assert not all(c["session_deleted"] for c in loop.data()["conversations"])
    assert loop.first()["round"] == 1


def test_nobody_available_in_a_further_round(loop):
    """F§5: the loop ends there; the result says why and nothing is recorded."""
    answered(loop)
    globalcommands.save(loop.project.paths, {h: {"always": {"until": None, "name": None}} for h in ("claude", "codex")})
    result = loop.further(2, 1)
    assert result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE and result["teammates"] == []
    assert [entry["conversation"] for entry in result["not_continued"]] == [1]
    assert result["notes"] and len(loop.data()["rounds"]) == 1


# ---------------------------------------------------------------------- sessions (T§4)


def test_the_session_of_each_harness(agent_path, loop):
    enable_devin(agent_path)
    loop.select(CLAUDE_MATE, CODEX, DEVIN_MATE)
    loop.behaviour({"codex": {"thread_id": "thread-77"}, "devin": {"session": "devin-77"}})
    loop.start()
    result = loop.first()
    claude, codex, devin = result["teammates"]
    generated = claude["argv"][claude["argv"].index("--session-id") + 1]
    loop.answer(result)
    loop.further(2, 1, 2, 3)
    sessions = [c["session"] for c in loop.data()["conversations"][:3]]
    assert sessions == [generated, "thread-77", "devin-77"]
    assert [c["harness"] for c in loop.data()["conversations"][:3]] == ["claude", "codex", "devin"]


def test_the_check_continues_the_session(loop):
    loop.behaviour({"codex": {"thread_id": "thread-5"}})
    answered(loop)
    second = loop.further(2, 1, 2)
    claude, codex = second["teammates"][:2]
    session = loop.data()["conversations"][0]["session"]
    assert claude["argv"][claude["argv"].index("--resume") + 1] == session
    assert codex["argv"][codex["argv"].index("resume") + 1] == "thread-5"
    assert "--sandbox" in codex["argv"] and "read-only" in codex["argv"]


def store_prefixes(result):
    """What stands before the harness in each command: between ``--`` and the program."""
    found = []
    for mate in result["teammates"]:
        argv = mate["argv"]
        start = argv.index("--") + 1
        program = next(i for i in range(start, len(argv)) if argv[i] in ("claude", "codex"))
        found.append(argv[start:program])
    return found


def test_the_session_store_is_pinned_for_every_request(loop, monkeypatch):
    loop.start()
    first = loop.first()
    pinned = [["env", f"CLAUDE_CONFIG_DIR={loop.claude_store}"], ["env", f"CODEX_HOME={loop.codex_store}"]]
    assert store_prefixes(first) == pinned
    loop.answer(first)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(loop.tmp / "other-claude"))
    monkeypatch.setenv("CODEX_HOME", str(loop.tmp / "other-codex"))
    second = loop.further(2, 1, 2)
    assert store_prefixes(second)[:2] == pinned


def test_an_unset_store_variable_is_removed_from_every_request(loop, monkeypatch):
    monkeypatch.setenv("HOME", str(loop.tmp / "home"))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    monkeypatch.delenv("CODEX_HOME")
    loop.start()
    first = loop.first()
    unset = [["env", "-u", "CLAUDE_CONFIG_DIR"], ["env", "-u", "CODEX_HOME"]]
    assert store_prefixes(first) == unset
    loop.answer(first)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(loop.tmp / "other"))
    assert store_prefixes(loop.further(2, 1, 2))[:2] == unset


def test_codex_output_without_the_event_is_not_kept(loop):
    loop.select(CODEX)
    loop.behaviour({"codex": {"thread": False}})
    loop.start()
    loop.answer(loop.first())
    result = loop.further(2, 1)
    assert result["not_continued"] == [{"conversation": 1, "type": CODEX, "reason": messages.TEAMREVIEW_NOT_KEPT}]


def test_the_callers_own_session_is_refused(loop, monkeypatch):
    loop.select(CODEX)
    monkeypatch.setenv("CODEX_THREAD_ID", "lead-thread")
    loop.behaviour({"codex": {"thread_id": "lead-thread"}})
    loop.start()
    loop.answer(loop.first())
    assert loop.data()["conversations"][0]["lead_session"] == "lead-thread"
    assert loop.further(2, 1)["not_continued"][0]["reason"] == messages.TEAMREVIEW_NOT_KEPT


# ---------------------------------------------------------------------- failure (T§5)


def test_an_oserror_leaves_the_record_as_it_was(loop, monkeypatch):
    loop.start()
    loop.answer(loop.first())
    before = (loop.folder() / "loop.json").read_bytes()
    folders = sorted(p.name for p in loop.folder().iterdir())

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(reviewloop, "atomic_write_json", fail)
    refused = loop.run("--round", "2")
    assert status_of(refused) == ("internal_error", messages.TEAMREVIEW_RECORD_FAILED.format(error="disk full"))
    assert (loop.folder() / "loop.json").read_bytes() == before
    assert sorted(p.name for p in loop.folder().iterdir()) == folders
    assert not (loop.agent.worktree.parent / f"teamreview-{loop.agent.instance}").exists()


def test_an_oserror_while_repeating_round_one_keeps_its_request(loop, monkeypatch):
    loop.start()
    loop.answer(loop.first("the original request"))
    request = loop.folder() / str(loop.data()["rounds"][0]["request"]) / "request.md"
    record = (loop.folder() / "loop.json").read_bytes()
    original = reviewloop.atomic_write_json

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(reviewloop, "atomic_write_json", fail)
    assert loop.run("--file", loop.file("another", "another request"))["status"] == "internal_error"
    assert (loop.folder() / "loop.json").read_bytes() == record
    assert request.read_bytes() == b"the original request"
    monkeypatch.setattr(reviewloop, "atomic_write_json", original)
    [mate] = loop.further(2)["teammates"]
    assert Path(mate["argv"][2], "prompt.md").read_bytes().endswith(b"the original request")


def test_an_oserror_in_round_one_writes_no_request(loop, monkeypatch):
    loop.start()

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(reviewloop, "atomic_write_json", fail)
    assert loop.run("--file", loop.file("request", "r"))["status"] == "internal_error"
    assert not (loop.folder() / "loop.json").exists()
    assert not [p for p in loop.folder().glob("*") if p.is_dir()]


def assert_refused(loop, result):
    """The commands of a withdrawn round, run where the agent would be: their snapshot may be gone."""
    runs = [subprocess.run(mate["argv"], cwd=loop.tmp, capture_output=True, timeout=30)
            for mate in result["teammates"]]
    assert [run.returncode for run in runs] == [1] * len(runs)
    assert not any(Path(mate["argv"][2], "output.log").exists() for mate in result["teammates"])


def test_an_oserror_while_repeating_a_round_leaves_it_repeatable(loop, monkeypatch):
    answered(loop)
    second = loop.further(2, 1)
    record = (loop.folder() / "loop.json").read_bytes()
    original = reviewloop.atomic_write_json

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(reviewloop, "atomic_write_json", fail)
    assert loop.run("--round", "2", "--check", f"1={loop.file('c', 'again')}")["status"] == "internal_error"
    monkeypatch.setattr(reviewloop, "atomic_write_json", original)
    assert (loop.folder() / "loop.json").read_bytes() == record
    assert_refused(loop, second)
    again = loop.further(2, 1)
    assert again["not_continued"] == []
    assert shape(again)[0] == (CLAUDE_MATE, "check", 1)
    assert [run.returncode for run in loop.answer(again)] == [0, 0]


def test_an_old_command_is_refused_while_the_snapshot_is_replaced(loop, monkeypatch):
    answered(loop)
    second = loop.further(2, 1)
    original = teamreview._snapshot
    ran = []

    def run_first(*args, **kwargs):
        assert_refused(loop, second)
        ran.append(True)
        return original(*args, **kwargs)

    monkeypatch.setattr(teamreview, "_snapshot", run_first)
    loop.further(3)
    assert ran


def test_a_teammate_still_running_is_ended_before_the_snapshot_is_replaced(loop, monkeypatch):
    answered(loop)
    second = loop.further(2, 1)
    loop.behaviour({"claude": {"sleep": 60}})
    argv, original, seen = second["teammates"][0]["argv"], teamreview._snapshot, []
    marker = f"{reviewloop.DIR_VAR}={argv[2]}"
    process = subprocess.Popen(argv, cwd=second["cwd"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)

    def look(*args, **kwargs):
        seen.append(procutil.pids_with_env(marker))
        return original(*args, **kwargs)

    try:
        output = Path(argv[2]) / "output.log"
        end = time.monotonic() + 10
        while not (output.exists() and output.stat().st_size) and time.monotonic() < end:
            time.sleep(0.02)
        assert procutil.pids_with_env(marker)
        monkeypatch.setattr(teamreview, "_snapshot", look)
        assert loop.further(2, 1)["not_continued"][0]["reason"] == messages.TEAMREVIEW_DISCARDED
        assert seen == [[]]
    finally:
        process.kill()
        process.wait()


def test_a_teammate_that_survives_keeps_the_snapshot(loop, monkeypatch):
    answered(loop)
    second = loop.further(2, 1)
    kept = Path(second["cwd"], "kept")
    kept.touch()
    monkeypatch.setattr(reviewloop, "_end_teammate", lambda directory: [7] if directory.name == "1" else [])
    assert status_of(loop.run("--round", "2")) == ("needs_action", messages.TEAMREVIEW_STILL_RUNNING.format(pids="7"))
    assert kept.exists()


def test_a_skipped_repeat_withdraws_the_old_commands(loop):
    answered(loop)
    second = loop.further(2, 1)
    record = (loop.folder() / "loop.json").read_bytes()
    loop.select()
    assert loop.ok("--round", "2")["skipped"]
    assert (loop.folder() / "loop.json").read_bytes() == record
    assert_refused(loop, second)


def test_a_repeat_killed_after_the_withdrawal_keeps_the_conversation(loop, monkeypatch):
    answered(loop)
    second = loop.further(2, 1)
    original = teamreview._snapshot

    class Killed(BaseException):
        pass

    def kill(*args, **kwargs):
        raise Killed

    monkeypatch.setattr(teamreview, "_snapshot", kill)
    with pytest.raises(Killed):
        loop.run("--round", "2", "--check", f"1={loop.file('c', 'again')}")
    monkeypatch.setattr(teamreview, "_snapshot", original)
    assert_refused(loop, second)
    assert loop.further(2, 1)["not_continued"] == []


def test_a_task_ended_meanwhile_is_refused(loop):
    loop.start()
    folder = loop.task_folder()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".ended").touch()
    assert loop.run("--file", loop.file("request", "r"))["status"] == "not_owner"
    assert not loop.folder().exists()


# ---------------------------------------------------------------------- deletion (T§6)


def test_deletion_after_a_loop_of_one_round(loop):
    loop.start()
    loop.answer(loop.first())
    claude, codex = loop.data()["conversations"]
    assert codex["session"] is None  # no check read it: the deletion finds it itself
    claude_file = loop.transcript(claude)
    codex_file = loop.transcript({**codex, "session": partners.extract_codex_thread_id(
        loop.folder() / "2" / "output.log")})
    instance, task = loop.agent.instance, loop.agent.state().task["id"]
    assert partners.instances_with_sessions(loop.project.paths) == [instance]
    partners.remove_task(loop.project.paths, instance, task)
    assert not claude_file.exists() and not codex_file.exists() and not loop.task_folder().exists()
    assert partners.instances_with_sessions(loop.project.paths) == []


def test_deletion_after_a_request_stopped_at_the_time_limit(loop):
    loop.behaviour({"codex": {"thread_id": "thread-stopped", "sleep": 30}})
    loop.select(CODEX)
    loop.start()
    [mate] = loop.first()["teammates"]
    stopped = subprocess.run(["timeout", "1", *mate["argv"]], cwd=loop.agent.worktree, capture_output=True, timeout=20)
    assert stopped.returncode == 124
    assert not (Path(mate["argv"][2]) / "exit").exists()
    transcript = loop.transcript({**loop.data()["conversations"][0], "session": "thread-stopped"})
    partners.remove_task(loop.project.paths, loop.agent.instance, loop.agent.state().task["id"])
    assert not transcript.exists()


def test_a_teammate_still_running_is_ended_before_the_deletion(loop):
    loop.select(CLAUDE_MATE)
    loop.behaviour({"claude": {"sleep": 60}})
    loop.start()
    result = loop.first()
    [mate] = result["teammates"]
    process = subprocess.Popen(mate["argv"], cwd=result["cwd"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    try:
        output = Path(mate["argv"][2]) / "output.log"
        end = time.monotonic() + 10
        while not (output.exists() and output.stat().st_size) and time.monotonic() < end:
            time.sleep(0.02)
        transcript = loop.transcript(loop.data()["conversations"][0])
        partners.end_attempts(loop.project.paths, loop.agent.instance, delete_sessions=True)
        process.wait(timeout=10)  # its status is unknown here: the deletion can reap it, being also its parent
        done = output.parent / "exit"
        assert not done.exists() or done.read_text() != "0\n"
        assert procutil.pids_with_env(f"{reviewloop.DIR_VAR}={output.parent}") == []
        assert not transcript.exists() and loop.data()["conversations"][0]["session_deleted"]
    finally:
        process.kill()
        process.wait()


def test_the_deletion_withdraws_a_request_never_started(loop):
    loop.start()
    result = loop.first()
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is True
    assert [run.returncode for run in loop.answer(result)] == [1, 1]
    assert not list(loop.folder().glob("*/output.log"))


def test_a_process_left_by_a_finished_teammate_is_ended(loop):
    loop.start()
    argv = loop.first()["teammates"][0]["argv"]
    folder = argv[2]
    done = subprocess.run([*argv[:5], "bash", "-c", "setsid sleep 60 & echo answer"], capture_output=True, timeout=20)
    assert done.returncode == 0
    marker = f"{reviewloop.DIR_VAR}={folder}"
    assert procutil.pids_with_env(marker)
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is True
    assert procutil.pids_with_env(marker) == []


def test_a_survivor_keeps_the_conversations_for_a_retry(loop, monkeypatch):
    answered(loop)
    monkeypatch.setattr(reviewloop, "_end_teammate", lambda directory: [1])
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is False
    assert not any(c["session_deleted"] for c in loop.data()["conversations"])


def test_a_failed_deletion_is_retried(loop, monkeypatch):
    answered(loop)
    instance, task = loop.agent.instance, loop.agent.state().task["id"]
    original = partners.delete_session
    monkeypatch.setattr(partners, "delete_session", lambda *a, **k: False)
    partners.remove_task(loop.project.paths, instance, task)
    assert loop.task_folder().exists() and partners.instances_with_sessions(loop.project.paths) == [instance]
    monkeypatch.setattr(partners, "delete_session", original)
    partners.remove_task(loop.project.paths, instance, task)
    assert not loop.task_folder().exists()


def test_a_conversation_without_a_session_is_not_retried_for_ever(loop, monkeypatch):
    loop.select(CODEX)
    loop.behaviour({"codex": {"thread": False}})
    loop.start()
    loop.answer(loop.first())
    monkeypatch.setattr(partners, "delete_session", lambda *a, **k: pytest.fail("nothing to delete"))
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is True
    assert loop.data()["conversations"][0]["session_deleted"]
    assert not reviewloop.has_sessions(loop.task_folder())


def test_dropped_rounds_conversations_are_deleted_too(loop):
    loop.select(CLAUDE_MATE)
    answered(loop)
    first = loop.data()["conversations"][0]
    loop.first()
    files = [loop.transcript(c) for c in loop.data()["conversations"]]
    assert first["number"] == 1 and len(files) == 2
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is True
    assert not any(path.exists() for path in files)


def test_immediate_stop_ends_and_deletes_the_conversations(loop, monkeypatch):
    answered(loop)
    claude_file = loop.transcript(loop.data()["conversations"][0])
    monkeypatch.setattr(stopall, "_sessions", lambda *args: [])
    monkeypatch.setattr(stopall.login, "dispatcher_alive", lambda *args: False)
    monkeypatch.setattr(stopall.login, "kill_sessions", lambda *args: [])
    monkeypatch.setattr(stopall, "_stop_dispatcher", lambda *args: None)
    inventory = stopall.inventory(loop.project, object())
    assert loop.agent.instance in inventory.partners
    loop.agents.release_all()
    stopall.stop_all(loop.project, confirm=lambda _: True, say=lambda _: None, tmux=object())
    assert not claude_file.exists()


def test_reconcile_deletes_the_conversations_of_an_instance_that_is_gone(loop):
    loop.start()
    loop.answer(loop.first())
    claude_file = loop.transcript(loop.data()["conversations"][0])
    partners.remove_orphans(loop.project.paths, [])
    assert not claude_file.exists() and not loop.task_folder().exists()


# ---------------------------------------------------------------------- task data (T§3, T§9)


@pytest.mark.parametrize("fields, skip, expected", [
    ({}, False, 3), ({"review_seq": 1}, False, 1), ({"test_failures": 1}, False, 1),
    ({"test_failure_seq": 1}, False, 1), ({}, True, None), ({"review_seq": 1}, True, None),
])
def test_task_data_names_the_rounds_allowed(loop, fields, skip, expected):
    loop.start(**fields)
    if skip:
        checklists.ensure_items(loop.project.board, loop.project.trello.card(loop.card["id"]), checklists.WORKFLOW,
                                [("skip teamreview in implementation", True)])
    assert loop.agent.ok("task")["workflow"]["teamreview_rounds"] == expected


def test_analysis_task_data_has_no_rounds(loop):
    card = loop.agents.fake.add_card(loop.project.cfg.lists["analysis"], "Analyse")
    agent = loop.agents.activate(card, "analysis")
    assert "teamreview_rounds" not in agent.ok("task")["workflow"]


def end_task(loop):
    ended = launcher.Launcher(loop.project, FakeTmux(), loop.agent.instance)
    ended.lease = loop.agent.lease
    ended.task = dict(loop.agent.state().task)
    ended.end_task(clear_prefix=False)
    return ended


def test_the_end_of_a_task_ends_the_teammates_before_removing_the_snapshot(loop, monkeypatch):
    loop.select(CLAUDE_MATE)
    loop.behaviour({"claude": {"sleep": 60}})
    loop.start()
    result = loop.first()
    [mate] = result["teammates"]
    marker = f"{reviewloop.DIR_VAR}={mate['argv'][2]}"
    process = subprocess.Popen(mate["argv"], cwd=result["cwd"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    original, seen = teamreview.remove_snapshot, []

    def look(*args):
        seen.append((procutil.pids_with_env(marker), (Path(mate["argv"][2]) / "started").is_dir()))
        return original(*args)

    try:
        output = Path(mate["argv"][2]) / "output.log"
        end = time.monotonic() + 10
        while not (output.exists() and output.stat().st_size) and time.monotonic() < end:
            time.sleep(0.02)
        assert procutil.pids_with_env(marker)
        monkeypatch.setattr(teamreview, "remove_snapshot", look)
        end_task(loop)
        assert seen == [([], True)]
        assert not Path(result["cwd"]).exists()
    finally:
        process.kill()
        process.wait()


def test_a_teammate_that_survives_the_end_of_its_task_keeps_the_snapshot(loop, monkeypatch):
    loop.start()
    result = loop.first()
    monkeypatch.setattr(reviewloop, "_end_teammate", lambda directory: [7])
    ended = end_task(loop)
    assert Path(result["cwd"]).exists()
    assert ended.task is None and loop.agent.state().task is None
    assert [r for r in auditlog.read(loop.project.paths) if r["event"] == "teamreview_removal_deferred"]


def test_a_session_that_cannot_be_read_is_retried(loop, monkeypatch):
    loop.select(CODEX)
    loop.start()
    loop.answer(loop.first())
    log = loop.folder() / "1" / "output.log"
    session = partners.extract_codex_thread_id(log)
    transcript = loop.transcript({**loop.data()["conversations"][0], "session": session})
    original = Path.open

    def unreadable(path, *args, **kwargs):
        if path == log:
            raise PermissionError("no")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", unreadable)
        assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is False
        assert not loop.data()["conversations"][0]["session_deleted"] and transcript.exists()
        [refused] = loop.further(2, 1)["not_continued"]
        assert refused["reason"] == messages.TEAMREVIEW_NOT_KEPT
    assert reviewloop.delete_sessions(loop.project.paths, loop.task_folder()) is True
    assert not transcript.exists()


def test_a_failed_audit_entry_leaves_the_round_usable(loop, monkeypatch):
    loop.start()
    original = agentcmds.AgentContext.log

    def log(self, event, **fields):
        if event == "teamreview_round":
            raise OSError("audit")
        original(self, event, **fields)

    monkeypatch.setattr(agentcmds.AgentContext, "log", log)
    first = loop.first()
    assert Path(first["cwd"]).exists() and len(loop.data()["rounds"]) == 1
    loop.answer(first)
    assert loop.further(2, 1)["round"] == 2


@pytest.mark.parametrize("command", [["claude-{model}"], ["x{{claude}}", "--model", "{model}"]])
def test_an_executable_found_only_after_expansion_is_available(loop, command):
    loop.select(CLAUDE_MATE)
    model = boardsettings.teammates(loop.project)[0].model
    found = command[0].format(model=model)
    (loop.bin / found).write_text((loop.bin / "claude").read_text())
    (loop.bin / found).chmod(0o755)
    common = [*command, "--effort", "{effort}"]
    override(loop, {"claude": {"teamreview": common, "teamreview_keep": [*common, "--session-id", "{partner_session}"],
                               "teamreview_continue": [*common, "--resume", "{session}"]}})
    card = loop.agents.fake.add_card(loop.project.cfg.lists["analysis"], "Analyse")
    loop.agent = loop.agents.activate(card, "analysis")
    assert [mate["type"] for mate in loop.first()["teammates"]] == [CLAUDE_MATE]
    loop.agents.release_all()
    loop.start()
    loop.answer(loop.first())
    again = loop.further(2, 1)
    assert again["not_continued"] == [] and shape(again)[0] == (CLAUDE_MATE, "check", 1)


# ---------------------------------------------------------------------- token counts (card-cost T§5.1)


def transcript_with_usage(loop, conversation, *outputs):
    """A transcript of a Claude conversation with one request for each of ``outputs``."""
    path = loop.transcript(conversation)
    path.write_text("".join(json.dumps({
        "type": "assistant", "timestamp": datetime.now(timezone.utc).isoformat(),
        "message": {"id": f"msg-{number}", "model": "claude-opus-5-6",
                    "usage": {"input_tokens": 1, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0,
                              "output_tokens": output}}}) + "\n" for number, output in enumerate(outputs)))
    os.utime(path, (time.time() + 1, time.time() + 1))
    return path


def counted(loop):
    """The loop's entries of the card's ledger, by conversation number."""
    ledger = costs.load(loop.project.paths, loop.card["id"])
    return {int(key.rsplit("/", 1)[1]): entry for key, entry in ledger["conversations"].items()}


def delete(loop):
    return reviewloop.delete_sessions(loop.project.paths, loop.task_folder())


def test_a_conversation_of_two_rounds_is_counted_once_before_its_deletion(loop):
    loop.select(CLAUDE_MATE)
    answered(loop)
    assert counted(loop)[1]["state"] == "started"
    first = loop.data()["conversations"][0]
    transcript_with_usage(loop, first, 5)
    loop.further(2, 1)
    path = transcript_with_usage(loop, first, 5, 7)
    assert delete(loop) is True and not path.exists()
    entry = counted(loop)[1]
    assert (entry["state"], entry["requests"], entry["usage"]["claude-opus-5-6"]["output"]) == ("counted", 2, 12)
    assert entry["missing"] is None


def test_a_deletion_retried_does_not_lower_the_count(loop, monkeypatch):
    loop.select(CLAUDE_MATE)
    answered(loop)
    path = transcript_with_usage(loop, loop.data()["conversations"][0], 5, 7)
    original = partners.delete_session

    def half(*args, **kwargs):
        path.write_text("")  # a part of the records went before the deletion failed
        return False

    monkeypatch.setattr(partners, "delete_session", half)
    assert delete(loop) is False
    monkeypatch.setattr(partners, "delete_session", original)
    assert delete(loop) is True
    assert counted(loop)[1]["usage"]["claude-opus-5-6"]["output"] == 12


def test_a_dropped_round_that_never_ran_is_not_missing(loop):
    loop.select(CLAUDE_MATE)
    loop.start()
    loop.first()
    loop.answer(loop.first())  # the first call's request is withdrawn and asked again
    transcript_with_usage(loop, loop.data()["conversations"][1], 3)
    assert delete(loop) is True
    entries = counted(loop)
    assert entries[1]["missing"] is None and entries[1]["requests"] == 0
    assert entries[2]["missing"] is None and entries[2]["requests"] == 1


def test_a_teammate_that_left_no_record_is_not_run(loop):
    loop.select(CLAUDE_MATE)
    answered(loop)
    assert delete(loop) is True
    assert counted(loop)[1]["missing"] == "not_run"


def test_a_harness_without_a_keep_template_is_not_run(loop):
    tune_dir = loop.project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"claude": {"teamreview": [
        "claude", "-p", "--model", "{model}", "--effort", "{effort}"]}}))
    loop.select(CLAUDE_MATE)
    answered(loop)
    assert delete(loop) is True
    assert counted(loop)[1]["missing"] == "not_run"


def test_a_count_that_fails_leaves_the_deletion_alone(loop, monkeypatch):
    loop.select(CLAUDE_MATE)
    answered(loop)
    path = transcript_with_usage(loop, loop.data()["conversations"][0], 5)

    def fail(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(costs, "count_conversation", fail)
    assert delete(loop) is True and not path.exists()
    assert counted(loop)[1]["state"] == "started"


def test_the_threads_of_a_codex_teammate_are_counted_and_deleted_with_its_own(loop):
    loop.select(CODEX)
    answered(loop)
    root = loop.data()["conversations"][0]
    session = partners.extract_codex_thread_id(loop.task_folder() / reviewloop.FOLDER / "1" / "output.log")
    path = loop.transcript({**root, "session": session})
    child = path.with_name("rollout-2026-10-01T10-00-01-child.jsonl")
    other = path.with_name("rollout-2026-10-01T10-00-02-other.jsonl")
    for target, name, source in ((path, session, "exec"), (other, "other", "exec"), (
            child, "child", {"subagent": {"thread_spawn": {"parent_thread_id": session}}})):
        now = datetime.now(timezone.utc).isoformat()
        usage = {"input_tokens": 3, "cached_input_tokens": 1, "output_tokens": 4}
        target.write_text("".join(json.dumps(line) + "\n" for line in (
            {"timestamp": now, "type": "session_meta",
             "payload": {"id": name, "cwd": root["worktree"], "timestamp": now, "source": source}},
            {"timestamp": now, "type": "event_msg", "payload": {"type": "token_count", "info": {
                "last_token_usage": usage, "total_token_usage": usage}}})))
        os.utime(target, (time.time() + 1, time.time() + 1))
    assert delete(loop) is True
    assert not path.exists() and not child.exists() and other.exists()
    entry = counted(loop)[1]
    assert (entry["requests"], entry["usage"]["unknown"]["output"]) == (2, 8)


def test_a_devin_request_names_its_folder_for_the_count(agent_path, loop):
    enable_devin(agent_path)
    loop.select(DEVIN_MATE)
    answered(loop)
    conversation = loop.data()["conversations"][0]
    folder = loop.task_folder() / reviewloop.FOLDER / "1"
    line = messages.TEAMREVIEW_PROMPT_ID.format(folder=folder)
    assert conversation["prompt_id"] == str(folder)
    assert (folder / "prompt.md").read_text().endswith(f"\n\n{line}\n")
    assert line not in (folder / "request.md").read_text()


def codex_threads(loop, names):
    """Rollouts of the first conversation and of the threads it started, ``names`` in the order of their nesting."""
    root = loop.data()["conversations"][0]
    session = partners.extract_codex_thread_id(loop.task_folder() / reviewloop.FOLDER / "1" / "output.log")
    path = loop.transcript({**root, "session": session})
    paths, parent = [path], session
    for name, source in [(session, "exec")] + [(n, None) for n in names]:
        target = path if source else path.with_name(f"rollout-2026-10-01T10-00-0{len(paths)}-{name}.jsonl")
        if not source:
            source = {"subagent": {"thread_spawn": {"parent_thread_id": parent}}}
            paths.append(target)
        now = datetime.now(timezone.utc).isoformat()
        target.write_text(json.dumps({"timestamp": now, "type": "session_meta", "payload": {
            "id": name, "cwd": root["worktree"], "timestamp": now, "source": source}}) + "\n")
        os.utime(target, (time.time() + 1, time.time() + 1))
        parent = name
    return paths


def test_nested_threads_are_deleted_deepest_first(loop, monkeypatch):
    loop.select(CODEX)
    answered(loop)
    root, parent, child = codex_threads(loop, ["a-parent", "b-child"])
    original, calls = partners.delete_session, []

    def once(*args, **kwargs):
        calls.append(args[1])
        return len(calls) == 1 and original(*args, **kwargs)

    monkeypatch.setattr(partners, "delete_session", once)
    assert delete(loop) is False
    assert not child.exists() and parent.exists() and root.exists()
    monkeypatch.setattr(partners, "delete_session", original)
    assert delete(loop) is True
    assert not parent.exists() and not root.exists()


def unreadable_transcript(loop):
    loop.select(CLAUDE_MATE)
    answered(loop)
    path = transcript_with_usage(loop, loop.data()["conversations"][0], 5)
    path.chmod(0)
    return path


def test_a_transcript_that_cannot_be_read_is_kept_and_counted_later(loop):
    path = unreadable_transcript(loop)
    assert delete(loop) is False and path.exists()
    assert counted(loop)[1]["state"] == "started"
    path.chmod(0o600)
    assert delete(loop) is True and not path.exists()
    entry = counted(loop)[1]
    assert (entry["requests"], entry["missing"]) == (1, None)


def test_a_transcript_that_stays_unreadable_is_given_up_after_ten_minutes(loop, monkeypatch):
    path = unreadable_transcript(loop)
    assert delete(loop) is False
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real() + timedelta(seconds=costs.GIVE_UP_SECONDS + 1))
    assert delete(loop) is True and not path.exists()
    entry = counted(loop)[1]
    assert (entry["state"], entry["missing"]) == ("counted", "unreadable")


@pytest.mark.parametrize("teammate", ["agy-geminihelium-high", "agy3p-opus55-high"])
def test_agy_review_loop_continues_the_reported_conversation(loop, monkeypatch, teammate):
    from tests.helpers import enable_agy

    enable_agy(loop.bin)
    loop.select(teammate)
    prompt = loop.tmp / "agy-prompt.json"
    scenario = loop.file("agy-scenario.json", json.dumps({
        "agy": {"stream_response": "1. finding", "stream_prompt": str(prompt)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", scenario)
    loop.start()
    first = loop.first()
    assert shape(first) == [(teammate, "new", 1)]
    [answer] = loop.answer(first)
    assert answer.returncode == 0 and b"1. finding" in answer.stdout
    assert "the request" in json.loads(prompt.read_text())["message"]["content"]
    second = loop.further(2, 1)
    [check] = [mate for mate in second["teammates"] if mate["role"] == "check"]
    [conversation] = loop.data()["conversations"][:1]
    argv = check["argv"]
    assert conversation["session"]
    assert argv[argv.index("--resume") + 1] == conversation["session"]
    assert all(answer.returncode == 0 for answer in loop.answer(second))
