"""``kankan cost <card>`` (card-cost F§5, T§8): the ledger and what is not settled, read without the configuration or
the board, and nothing written. Records are invented."""

import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kankan import cli, costs, messages, partners, reviewloop
from kankan.config import Paths
from kankan import gitutil

CARD = "5f0000000000000000000abc"
SHORT = "AbCd1234"
INSTANCE = "impl-claude-1"
MODEL = "claude-opus-5-6"
ASSIGNMENT = "00000000000000a1"


class Work:
    def __init__(self, repo, tmp_path):
        self.repo = repo
        self.paths = Paths.discover(repo, raw={})
        self.store = tmp_path / "claude-store"
        self.worktree = tmp_path / "worktree"
        self.count = 0

    def task(self, phase="impl"):
        return {"card": CARD, "short": SHORT, "assignment": ASSIGNMENT, "kind": "task", "phase": phase,
                "worktree": str(self.worktree), "type": "claude-opus55-medium"}

    def begin(self):
        costs.begin(self.paths, self.task(), INSTANCE, "claude", {"CLAUDE_CONFIG_DIR": str(self.store)})

    def end(self):
        costs.end(self.paths, self.task(), INSTANCE, "claude", tail=0)

    def record(self, output, session, cwd=None, input=100):
        self.count += 1
        folder = self.store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", str(cwd or self.worktree))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session}.jsonl"
        entry = {"type": "assistant", "timestamp": datetime.now(timezone.utc).isoformat(),
                 "message": {"id": f"msg-{self.count}", "model": MODEL,
                             "usage": {"input_tokens": input, "cache_creation_input_tokens": 0,
                                       "cache_read_input_tokens": 0, "output_tokens": output}}}
        with path.open("a") as handle:
            handle.write(json.dumps(entry) + "\n")
        os.utime(path, (time.time() + 1, time.time() + 1))


@pytest.fixture
def work(git_repo, tmp_path, monkeypatch):
    monkeypatch.chdir(git_repo)
    return Work(git_repo, tmp_path)


def run(capsys, ref, json_form=True):
    capsys.readouterr()
    code = cli.main(["cost", ref, *(["--json"] if json_form else [])])
    out = capsys.readouterr().out
    return code, (json.loads(out.strip().splitlines()[-1]) if json_form else out)


def data_of(capsys, ref=SHORT):
    code, envelope = run(capsys, ref)
    assert code == 0, envelope
    return envelope["data"]


def state(paths):
    return {str(p.relative_to(paths.kankan_dir)): (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in sorted(paths.kankan_dir.rglob("*"))}


@pytest.mark.parametrize("ref", [CARD, SHORT, f"https://trello.com/c/{SHORT}",
                                 f"https://trello.com/c/{SHORT}/12-a-card"])
def test_the_card_is_named_by_id_short_link_or_link(work, capsys, ref):
    work.begin()
    work.record(200, "s1")
    work.end()
    data = data_of(capsys, ref)
    assert (data["card"], data["short"], data["in_progress"], data["complete"]) == (CARD, SHORT, False, True)
    assert data["rows"] == [{"phase": "impl", "worker": "agent", "model": MODEL, "input": 100, "cache_write": 0,
                             "cache_read": 0, "output": 200}]
    assert data["missing"] == []


def test_the_text_form_shows_the_two_tables(work, capsys):
    work.begin()
    work.record(1234, "s1")
    work.end()
    code, out = run(capsys, SHORT, json_form=False)
    assert code == 0
    assert "Phase" in out and "Model" in out and "1.23 k" in out and f"`{MODEL}`" in out
    assert "**Total**" in out and messages.COST_IN_PROGRESS not in out


def test_work_in_progress_grows_between_two_runs(work, capsys):
    work.begin()
    first = data_of(capsys)
    assert first["in_progress"] and first["rows"] == [] and first["missing"] == []
    work.record(200, "s1")
    second = data_of(capsys)
    assert second["rows"][0]["output"] == 200
    work.record(300, "s1")
    third = data_of(capsys)
    assert third["rows"][0]["output"] == 500 and third["missing"] == [] and third["complete"]
    code, out = run(capsys, SHORT, json_form=False)
    assert messages.COST_IN_PROGRESS in out


def test_an_active_partner_attempt_is_read_in_memory(work, capsys):
    work.begin()
    task_id = f"{ASSIGNMENT}-0"
    directory = partners.task_dir(work.paths, INSTANCE, task_id) / "1"
    directory.mkdir(parents=True)
    record = {"id": 1, "instance": INSTANCE, "task_id": task_id, "card": CARD, "type": "claude-sonnet56-medium",
              "harness": "claude", "worktree": str(work.worktree), "session_store": str(work.store),
              "partner_session": "partner-1", "started_at": time.time(), "row": "impl", "status": "running"}
    (directory / "attempt.json").write_text(json.dumps(record))
    costs.start_attempt(work.paths, record, SHORT)
    work.record(50, "partner-1")
    rows = data_of(capsys)["rows"]
    assert [(r["worker"], r["output"]) for r in rows] == [("partners", 50)]
    ledger = costs.load(work.paths, CARD)
    assert [entry["state"] for entry in ledger["conversations"].values()] == ["started"]


def test_a_loop_conversation_not_yet_deleted_is_read_in_memory(work, capsys):
    work.begin()
    task_id = f"{ASSIGNMENT}-0"
    snapshot = work.repo / "snapshot"
    conversation = {"number": 1, "folder": 1, "type": "claude-sonnet56-medium", "harness": "claude",
                    "model": MODEL, "effort": "medium", "worktree": str(snapshot), "kept": True,
                    "session": "mate-1", "lead_session": "lead", "session_store": str(work.store),
                    "session_deleted": False, "discarded": False, "card": CARD, "short": SHORT,
                    "created_at": time.time()}
    folder = partners.task_dir(work.paths, INSTANCE, task_id) / reviewloop.FOLDER
    folder.mkdir(parents=True)
    (folder / "loop.json").write_text(json.dumps(
        {"rounds": [{"requests": [{"conversation": 1, "role": "new", "folder": 1}]}], "conversations": [conversation]}))
    costs.start_conversations(work.paths, CARD, SHORT, INSTANCE, task_id, [conversation])
    work.record(70, "mate-1", cwd=snapshot)
    data = data_of(capsys)
    assert [(r["phase"], r["worker"], r["output"]) for r in data["rows"]] == [("impl", "teamreview", 70)]
    assert data["missing"] == []


def test_nothing_is_written(work, capsys):
    work.begin()
    work.record(200, "s1")
    before = state(work.paths)
    data_of(capsys)
    run(capsys, SHORT, json_form=False)
    assert state(work.paths) == before


def test_neither_configuration_nor_board_is_needed(work, capsys, monkeypatch):
    for name in ("KANKAN_TRELLO_KEY", "KANKAN_TRELLO_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    work.begin()
    work.end()
    assert not (work.paths.kankan_dir / "config.json").exists()
    assert data_of(capsys)["card"] == CARD


def test_it_works_from_a_worktree(work, capsys, monkeypatch, tmp_path):
    work.begin()
    work.record(200, "s1")
    work.end()
    other = tmp_path / "other"
    gitutil.out(work.repo, ["worktree", "add", "--detach", str(other)])
    monkeypatch.chdir(other)
    assert data_of(capsys)["rows"][0]["output"] == 200


@pytest.mark.parametrize("ref", [CARD, SHORT, "Zz99Zz99"])
def test_a_card_without_counts_answers_that_none_is_recorded(work, capsys, ref):
    data = data_of(capsys, ref)
    assert data == {"card": None, "short": None, "in_progress": False, "complete": True, "rows": [], "missing": []}
    code, out = run(capsys, ref, json_form=False)
    assert code == 0 and messages.COST_NONE.format(card=ref) in out


def test_an_invalid_value_is_refused(work, capsys):
    code, envelope = run(capsys, "xx")
    assert code != 0 and envelope["status"] == "usage_error"
    assert envelope["message"] == messages.CARD_REF_INVALID.format(value="xx")


@pytest.mark.parametrize("ref", [CARD, SHORT])
def test_a_damaged_ledger_is_refused_and_left_alone(work, capsys, ref):
    path = costs.folder(work.paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    path.write_text("{broken")
    code, envelope = run(capsys, ref)
    assert code != 0 and envelope["status"] == "needs_reconciliation" and str(path) in envelope["message"]
    assert path.read_text() == "{broken"


def test_a_ledger_of_the_wrong_shape_needs_reconciliation(work, capsys):
    path = costs.folder(work.paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    path.write_text('{"version": 1}')
    code, envelope = run(capsys, CARD)
    assert code == 30 and str(path) in envelope["message"] and path.read_text() == '{"version": 1}'


def test_a_time_outside_the_calendar_needs_reconciliation(work, capsys):
    path = costs.folder(work.paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    content = json.dumps({"version": 1, "card": CARD, "short": SHORT, "earlier_work": 1e30, "holdings": [],
                          "conversations": {}, "rounds": [], "finishes": []})
    path.write_text(content)
    code, envelope = run(capsys, CARD)
    assert code == 30 and str(path) in envelope["message"] and path.read_text() == content
