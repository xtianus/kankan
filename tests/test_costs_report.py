"""The dispatcher step ``costs`` on a finished card (card-cost T§7, T§11): the file, then the comment, with the fake
Trello. The card is finished through ``cards.transition`` to ``done``; the records are invented."""

import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kankan import activation, auditlog, cards, clock, costs, dispatcher, faults, messages
from kankan.cards import Record
from kankan.refstore import card_ref
from tests.agent_helpers import CLAUDE, configure, record_of, write_record
from tests.helpers import bind_project

INSTANCE = "impl-claude-1"
ALWAYS = "claude-opus-5-6"


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def project(git_repo, fake, monkeypatch):
    project = bind_project(git_repo, fake, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    costs._damaged.clear()
    return project


class Work:
    """Holdings of one card, with invented Claude records in a temporary store."""

    def __init__(self, project, fake, tmp_path, stage="impl"):
        self.project, self.fake = project, fake
        self.store = tmp_path / "claude-store"
        self.worktree = tmp_path / "worktree"
        self.card = fake.add_card(project.cfg.lists[stage], "Counted")
        self.id, self.short = self.card["id"], self.card["shortLink"]
        self.count = 0

    def task(self, assignment, phase="impl"):
        return {"card": self.id, "short": self.short, "assignment": assignment, "kind": "task", "phase": phase,
                "worktree": str(self.worktree), "type": CLAUDE}

    def record(self, output, *, input=100, session=None):
        self.count += 1
        session = session or f"session-{self.count}"
        folder = self.store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", str(self.worktree))
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{session}.jsonl"
        entry = {"type": "assistant", "timestamp": datetime.now(timezone.utc).isoformat(),
                 "message": {"id": f"msg-{self.count}", "model": ALWAYS,
                             "usage": {"input_tokens": input, "cache_creation_input_tokens": 0,
                                       "cache_read_input_tokens": 0, "output_tokens": output}}}
        with path.open("a") as handle:
            handle.write(json.dumps(entry) + "\n")
        os.utime(path, (time.time() + 1, time.time() + 1))  # written after the holding began, whatever the clocks

    def hold(self, assignment="a1", output=200, phase="impl", tail=0):
        """One holding with one request (none when ``output`` is None), ended."""
        task = self.task(assignment, phase)
        costs.begin(self.project.paths, task, INSTANCE, "claude", {"CLAUDE_CONFIG_DIR": str(self.store)})
        if output is not None:
            self.record(output)
        costs.end(self.project.paths, task, INSTANCE, "claude", tail=tail)

    def finish(self):
        """The card really reaches `Done` through kankan, which notes the finish (T§7.1)."""
        project = self.project
        actor = dispatcher.occupy_lease(project)
        value = project.refs.read(card_ref(self.id))
        if value is None:
            record = Record(card=self.id, short=self.short, stage="impl")
            write_record(project, self.id, record)
            value = project.refs.read(card_ref(self.id))
        record = record_of(project, self.id)
        card = project.board.card(self.id, __import__("kankan.boardreader", fromlist=["LIVE"]).LIVE)
        cards.transition(project, actor, card, value, record.evolve(stage="done", **activation.HOLDER_FIELDS), None,
                         "question-done")

    def ledger(self):
        return costs.load(self.project.paths, self.id)

    def states(self):
        return [finish["state"] for finish in self.ledger()["finishes"]]

    def files(self):
        return [a for a in self.fake.state["cards"][self.id]["attachments"] if a["fileName"] == messages.COST_FILE]

    def file_text(self):
        [attachment] = [a for a in self.files() if a["idMember"] == self.fake.me["id"]]
        return self.fake.contents[attachment["id"]][0].decode()

    def comments(self):
        return [c["data"]["text"] for c in self.fake.state["comments"].values()
                if c["data"]["card"]["id"] == self.id and c["data"]["text"].startswith("kankan: ")
                and "tokens used by" in c["data"]["text"]]


@pytest.fixture
def work(project, fake, tmp_path):
    return Work(project, fake, tmp_path)


def settle(work):
    costs.settle(work.project)


def later(monkeypatch, seconds):
    real = clock.now
    monkeypatch.setattr(clock, "now", lambda: real() + timedelta(seconds=seconds))


def requests(fake, method, pattern):
    return [path for found, path, _ in fake.auth_log if found == method and re.search(pattern, path)]


def test_a_finished_card_gets_the_file_then_the_comment(work, fake):
    work.hold()
    work.finish()
    order = []
    original = work.project.trello.add_comment
    upload = work.project.trello.upload_attachment
    work.project.trello.add_comment = lambda *a, **k: order.append("comment") or original(*a, **k)
    work.project.trello.upload_attachment = lambda *a, **k: order.append("file") or upload(*a, **k)
    settle(work)
    assert order == ["file", "comment"]
    assert work.states() == ["posted"]
    text = work.file_text()
    assert text.startswith(f"# Tokens used by the card {work.short} until ")
    assert "| **Total**" in text and "Implementation" in text and f"`{ALWAYS}`" in text
    [comment] = work.comments()
    assert comment.startswith("kankan: tokens used by this card: input 100, cache writes 0, cache reads 0, "
                              "output 200. Details in `card-cost.md`.")
    assert costs.pending(work.project.paths) == []


def test_the_dispatch_cycle_runs_the_step(work):
    work.hold()
    work.finish()
    report = dispatcher.cycle(work.project, start=lambda *a: None)
    assert "costs" in report.steps and report.errors == {}
    assert work.states() == ["posted"] and len(work.comments()) == 1


@pytest.mark.parametrize("point", ["cost_after_upload", "cost_after_attached", "cost_after_comment"])
def test_a_crash_after_each_step_gives_one_file_and_one_comment(work, monkeypatch, point):
    work.hold()
    work.finish()
    monkeypatch.setenv("KANKAN_FAULT", point)
    with pytest.raises(faults.SimulatedCrash):
        settle(work)
    monkeypatch.delenv("KANKAN_FAULT")
    settle(work)
    settle(work)
    assert work.states() == ["posted"]
    assert len(work.files()) == 1 and len(work.comments()) == 1


@pytest.mark.parametrize("change", ["archived", "moved"])
def test_an_archived_or_moved_card_still_gets_them(work, fake, change):
    work.hold()
    work.finish()
    if change == "archived":
        fake.user_archive(work.id)
    else:
        fake.user_move(work.id, work.project.cfg.lists["review"])
    settle(work)
    assert work.states() == ["posted"] and len(work.files()) == 1 and len(work.comments()) == 1


def test_a_deleted_card_is_dropped(work, fake):
    work.hold()
    work.finish()
    fake.user_delete(work.id)
    settle(work)
    assert work.states() == ["dropped"] and costs.pending(work.project.paths) == []


def test_a_card_deleted_between_the_read_and_the_write_is_dropped_in_the_next_cycle(work, fake):
    """T§7.2: the failed write is retried, and the next live read finds no card."""
    work.hold()
    work.finish()
    fake.inject("POST", r"/attachments$", "404")
    settle(work)
    assert work.states() == ["due"]
    fake.user_delete(work.id)
    settle(work)
    assert work.states() == ["dropped"]


def test_a_second_finish_gives_a_second_comment_and_one_newer_file(work):
    work.hold("a1", output=200)
    work.finish()
    settle(work)
    first = work.file_text()
    work.fake.user_move(work.id, work.project.cfg.lists["impl"])
    time.sleep(0.01)
    work.hold("a2", output=300)
    work.finish()
    settle(work)
    assert work.states() == ["posted", "posted"]
    assert len(work.files()) == 1 and len(work.comments()) == 2
    assert "output 500." in work.comments()[1] and "output 200." in work.comments()[0]
    assert work.file_text() != first and "500" in work.file_text()


def test_a_file_of_that_name_attached_by_a_person_is_kept(work, fake):
    fake.upload(work.id, messages.COST_FILE, b"mine")
    work.hold()
    work.finish()
    settle(work)
    contents = sorted(fake.contents[a["id"]][0] for a in work.files())
    assert len(contents) == 2 and b"mine" in contents


def test_nothing_counted_and_nothing_missing_gives_neither(work):
    task = work.task("a1")
    costs.begin(work.project.paths, task, INSTANCE, "claude", {"CLAUDE_CONFIG_DIR": str(work.store)})
    costs.end(work.project.paths, task, INSTANCE, "claude", tail=0, worked=False)
    work.finish()
    settle(work)
    assert work.states() == ["skipped"] and work.files() == [] and work.comments() == []


def test_only_missing_entries_are_listed_without_tables(work):
    work.hold(output=None)
    work.finish()
    settle(work)
    [comment] = work.comments()
    assert comment.startswith("kankan: the tokens used by this card could not be counted. Details in `card-cost.md`.")
    text = work.file_text()
    assert messages.COST_NOT_COUNTED in text and "- implementation, agent impl-claude-1: no usage found" in text
    assert "|" not in text


@pytest.mark.parametrize("fault", ["500", "400"])
def test_a_trello_error_is_logged_and_retried(work, fake, fault):
    work.hold()
    work.finish()
    fake.inject("POST", r"/attachments$", fault, times=10)
    settle(work)
    assert work.states() == ["due"] and work.comments() == []
    assert any(e["event"] == "cost_report_failed" for e in auditlog.read(work.project.paths))
    fake.faults.clear()
    settle(work)
    assert work.states() == ["posted"] and len(work.files()) == 1 and len(work.comments()) == 1


def test_a_failed_comment_keeps_the_totals_of_the_attached_file(work, fake):
    work.hold()
    work.finish()
    fake.inject("POST", r"/actions/comments$", "500", times=10)
    settle(work)
    assert work.states() == ["attached"]
    fake.faults.clear()
    settle(work)
    assert work.states() == ["posted"] and len(work.files()) == 1 and len(work.comments()) == 1


def test_it_waits_until_the_holding_is_settled(work, monkeypatch):
    work.hold(tail=costs.TAIL_SECONDS)
    work.finish()
    settle(work)
    assert work.states() == ["due"] and work.files() == []
    later(monkeypatch, costs.TAIL_SECONDS + 1)
    settle(work)
    assert work.states() == ["posted"] and len(work.comments()) == 1


def test_a_card_the_user_moves_to_done_has_no_finish(work, fake):
    work.hold()
    write_record(work.project, work.id, Record(card=work.id, short=work.short, stage="impl"))
    fake.user_move(work.id, work.project.cfg.lists["done"])
    report = dispatcher.cycle(work.project, start=lambda *a: None)
    assert report.errors == {} and work.ledger()["finishes"] == []
    assert work.files() == [] and work.comments() == []


def fail_the_next_ledger_write(monkeypatch):
    real, failed = costs.atomic_write_json, []

    def write(path, *args, **kwargs):
        if path.parent.name == "costs" and not failed:
            failed.append(path)
            raise OSError("disk full")
        real(path, *args, **kwargs)
    monkeypatch.setattr(costs, "atomic_write_json", write)
    return failed


@pytest.mark.parametrize("archived", [False, True])
def test_a_finish_that_could_not_be_written_is_applied_later(work, fake, monkeypatch, archived):
    work.hold()
    failed = fail_the_next_ledger_write(monkeypatch)
    work.finish()
    assert failed and work.ledger()["finishes"] == []
    if archived:
        fake.state["cards"][work.id]["closed"] = True
    settle(work)
    settle(work)
    assert work.states() == ["posted"]
    assert len(work.files()) == 1 and len(work.comments()) == 1
    assert list((costs.folder(work.project.paths) / "finishes").iterdir()) == []


def test_a_finish_of_a_card_without_a_ledger_is_dropped(work):
    folder = costs.folder(work.project.paths) / "finishes"
    folder.mkdir(parents=True)
    (folder / f"{work.id}-k.json").write_text(json.dumps({"card": work.id, "short": "s", "key": "k", "at": 1.0}))
    (folder / "broken-k.json").write_text("{")
    settle(work)
    assert list(folder.iterdir()) == [] and work.ledger() is None
    assert [e["event"] for e in auditlog.read(work.project.paths) if e["event"] == "cost_failed"] == ["cost_failed"]


def test_finished_card_counts_and_cleans_up_an_agy_teammate(work, agent_path, tmp_path):
    import sqlite3
    from tests.helpers import enable_agy
    from tests.test_tokenusage import _agy_field

    enable_agy(agent_path)
    home = tmp_path / "mate-home"
    store = home / ".gemini" / "antigravity-cli"
    (store / "conversations").mkdir(parents=True)
    snapshot = tmp_path / "review-snapshot"
    task = work.task("a1")
    env = {"HOME": str(home), "CLAUDE_CONFIG_DIR": str(work.store)}
    paths = work.project.paths
    costs.begin(paths, task, INSTANCE, "claude", env)
    work.record(200)
    model = "gemini-helium-low"
    costs.record_round(paths, task, INSTANCE, [{"type": "agy-geminihelium-low", "harness": "agy", "model": model}],
                       str(snapshot), env)
    at = time.time_ns()
    seconds, nanos = divmod(at, 1_000_000_000)
    timestamp = _agy_field(1, _agy_field(1, seconds) + _agy_field(2, nanos))
    usage = _agy_field(2, 20) + _agy_field(3, 5) + _agy_field(5, 80)
    session = "agy-session"
    with sqlite3.connect(store / "conversation_summaries.db") as db:
        db.execute("create table conversation_summaries (conversation_id text, workspace_uris text, last_modified_time real)")
        db.execute("insert into conversation_summaries values (?, ?, ?)",
                   (session, json.dumps([snapshot.as_uri()]), at / 1e9))
    transcript = store / "conversations" / f"{session}.db"
    with sqlite3.connect(transcript) as db:
        db.execute("create table steps (idx integer, step_type integer, metadata blob)")
        db.execute("insert into steps values (0, 15, ?)", (timestamp + _agy_field(9, usage) +
                                                          _agy_field(35, model.encode()),))
    costs.end(paths, task, INSTANCE, "claude", tail=0)
    work.finish()
    settle(work)
    assert work.states() == ["posted"]
    assert re.search(r"`gemini-helium-low`\s+\|\s+20\s+\|\s+–\s+\|\s+80\s+\|\s+5", work.file_text())
    [comment] = work.comments()
    assert "cache reads 80" in comment and "output 205" in comment
    assert not transcript.exists()
