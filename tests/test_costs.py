"""The ledger of the tokens of a card (card-cost T§3–§7, T§11): holdings, partner attempts, team review rounds,
settling and the report, over invented harness records (``tests/cost_helpers.py``)."""
import fcntl
import json
import os
import sqlite3
import threading
from datetime import datetime, timezone

import pytest

from kankan import auditlog, clock, costs, instancestate, messages, partners, reviewloop
from kankan.config import Paths
from kankan.errors import KankanError, Status
from tests.agent_helpers import CLAUDE, Agents, configure
from tests.cost_helpers import claude_answer, claude_session, codex_session, devin_session
from tests.partner_helpers import fake_attempt

CARD, CARD2 = "a" * 24, "b" * 24
ASSIGN, ASSIGN2 = "1" * 16, "2" * 16
INSTANCE = "impl-claude-1"
T0 = datetime(2026, 12, 20, 10, 0, tzinfo=timezone.utc).timestamp()


@pytest.fixture
def now(monkeypatch):
    """The ledger's clock, moved by the test: ``now[0]``."""
    current = [T0]
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(current[0], timezone.utc))
    monkeypatch.setattr(costs, "_damaged", set())
    return current


@pytest.fixture
def paths(tmp_path):
    return Paths(repo=tmp_path, gcd=tmp_path / "git", kankan_dir=tmp_path / "git" / "kankan", project="p",
                 worktree_root=tmp_path / "wt")


class World:
    """The folders of one instance and its stores."""

    def __init__(self, root):
        self.worktree = str(root / "wt" / INSTANCE)
        self.claude, self.codex = root / "claude", root / "codex"
        self.devin = root / "data" / "devin" / "cli"
        self.env = {"CLAUDE_CONFIG_DIR": str(self.claude), "CODEX_HOME": str(self.codex),
                    "XDG_DATA_HOME": str(root / "data")}

    def task(self, card=CARD, assignment=ASSIGN, phase="impl", kind="task"):
        return {"card": card, "short": card[:8], "assignment": assignment, "phase": phase, "kind": kind,
                "type": CLAUDE, "worktree": self.worktree, "id": f"{assignment}-0"}


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def holdings(paths, card=CARD):
    return costs.load(paths, card)["holdings"]


def begin(paths, world, harness="claude", **task):
    costs.begin(paths, world.task(**task), INSTANCE, harness, world.env)


def end(paths, world, **task):
    worked = task.pop("worked", True)
    costs.end(paths, world.task(**task), INSTANCE, "claude", worked=worked)


def events(paths, name):
    return [e for e in auditlog.read(paths) if e["event"] == name]


def attempt(paths, world, n=1, **fields):
    """A partner's attempt folder and record, as ``partners.start`` writes it."""
    directory = partners.task_dir(paths, INSTANCE, f"{ASSIGN}-0") / str(n)
    directory.mkdir(parents=True, exist_ok=True)
    record = {"id": n, "task_id": f"{ASSIGN}-0", "instance": INSTANCE, "card": CARD, "type": "p-type",
              "harness": "claude", "worktree": world.worktree, "directory": str(directory), "status": "done",
              "failure": None, "started_at": T0, "ended_at": T0 + 100, "row": "impl", "mode": "brief",
              "partner_session": None, "session_store": str(world.claude), **fields}
    (directory / "attempt.json").write_text(json.dumps(record))
    return directory, record


def conversations(paths):
    return costs.load(paths, CARD)["conversations"]


# ---------------------------------------------------------------------- holdings

def test_begin_twice_keeps_one_holding_and_end_ends_it(paths, world, now):
    begin(paths, world)
    now[0] += 5
    begin(paths, world)
    holding, = holdings(paths)
    assert (holding["state"], holding["started_at"], holding["stores"]) == ("open", T0, [str(world.claude)])
    now[0] += 5
    end(paths, world)
    holding, = holdings(paths)
    assert (holding["state"], holding["ended_at"], holding["until"]) == ("ended", T0 + 10, T0 + 10 + 120)
    assert costs.pending(paths) == [CARD]


def test_work_whose_begin_failed_after_an_earlier_holding_is_noted_as_lost(paths, world, now):
    """`make-task` ended the question's holding and could not begin the task's."""
    begin(paths, world, kind="question")
    costs.stop_others(paths, INSTANCE)
    now[0] += 50
    end(paths, world)
    assert [(h["row"], h["missing"]) for h in holdings(paths)] == [("question", None), ("impl", "unreadable")]


def test_a_change_of_row_ends_the_holding_and_starts_another(paths, world, now):
    begin(paths, world, kind="question", phase="analysis")
    now[0] += 30
    begin(paths, world, phase="analysis")
    first, second = holdings(paths)
    assert (first["row"], first["state"], first["until"]) == ("question", "ended", T0 + 30)
    assert (second["row"], second["state"], second["id"]) == ("analysis", "open", 2)


def test_the_next_activation_cuts_the_tail_of_the_earlier_one(paths, world, now):
    begin(paths, world)
    end(paths, world)
    now[0] += 10
    begin(paths, world, card=CARD2, assignment=ASSIGN2)
    assert holdings(paths)[0]["until"] == T0 + 10
    now[0] += 10
    begin(paths, world, card=CARD2, assignment=ASSIGN2)  # a resume changes nothing more
    assert holdings(paths)[0]["until"] == T0 + 10 and len(holdings(paths, CARD2)) == 1


def test_stop_others_ends_open_holdings_of_the_instance_only(paths, world, now):
    begin(paths, world)
    costs.begin(paths, world.task(card=CARD2), "impl-claude-2", "claude", world.env)
    now[0] += 7
    costs.stop_others(paths, INSTANCE)
    assert (holdings(paths)[0]["state"], holdings(paths)[0]["until"]) == ("ended", T0 + 7)
    assert holdings(paths, CARD2)[0]["state"] == "open"


def test_end_without_begin_notes_a_lost_holding(paths, world, now):
    end(paths, world)
    holding, = holdings(paths)
    assert (holding["state"], holding["missing"], holding["until"]) == ("settled", "unreadable", T0)


def test_end_of_a_task_the_agent_never_got_without_a_holding_writes_nothing(paths, world, now):
    end(paths, world, worked=False)
    assert costs.load(paths, CARD) is None and costs.pending(paths) == []


def test_give_back_marks_the_holding_as_not_worked(paths, world, now):
    begin(paths, world)
    end(paths, world, worked=False)
    assert holdings(paths)[0]["worked"] is False


# ---------------------------------------------------------------------- the files

def test_a_busy_lock_fails_through_guard_and_is_logged(paths, world, now, monkeypatch):
    begin(paths, world)
    monkeypatch.setattr(costs, "LOCK_SECONDS", 0.05)
    with open(costs.folder(paths) / f"{CARD}.lock", "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert costs.guard(paths, "end", CARD, costs.end, paths, world.task(), INSTANCE, "claude") is False
    assert holdings(paths)[0]["state"] == "open"
    failed, = events(paths, "cost_failed")
    assert (failed["operation"], failed["card"]) == ("end", CARD)


@pytest.mark.parametrize("content", ["not json", "[]", '{"version": 2}'])
def test_a_damaged_ledger_is_left_alone(paths, world, now, content):
    path = costs.folder(paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    path.write_text(content)
    with pytest.raises(KankanError) as error:
        costs.load(paths, CARD)
    assert error.value.status == Status.NEEDS_RECONCILIATION and str(path) in error.value.message
    assert costs.guard(paths, "begin", CARD, begin, paths, world) is False
    assert path.read_text() == content
    with pytest.raises(KankanError):
        costs.find(paths, CARD)


def test_a_damaged_ledger_is_logged_once_and_the_others_are_settled(kproject, world, now):
    paths = kproject.paths
    begin(paths, world, card=CARD2)
    end(paths, world, card=CARD2)
    (costs.folder(paths) / f"{CARD}.json").write_text("broken")
    (costs.folder(paths) / "pending" / CARD).touch()
    now[0] += 200
    costs.settle(kproject)
    costs.settle(kproject)
    assert holdings(paths, CARD2)[0]["state"] == "settled"
    assert [e["card"] for e in events(paths, "cost_failed")] == [CARD]


def test_a_passing_read_error_is_retried_and_a_repaired_ledger_goes_on(kproject, world, now, monkeypatch):
    paths = kproject.paths
    begin(paths, world)
    end(paths, world)
    now[0] += 200
    real = costs.load

    def failing(*_):
        raise OSError("too many open files")
    monkeypatch.setattr(costs, "load", failing)
    costs.settle(kproject)
    monkeypatch.setattr(costs, "load", real)
    path = costs.folder(paths) / f"{CARD}.json"
    text = path.read_text()
    path.write_text("broken")
    costs.settle(kproject)
    path.write_text(text)
    costs.settle(kproject)
    assert holdings(paths)[0]["state"] == "settled"


def test_guard_returns_whether_the_call_succeeded_and_never_raises(paths):
    def boom():
        raise ValueError("bang")
    assert costs.guard(paths, "op", None, lambda: None) is True
    assert costs.guard(paths, "op", None, boom) is False
    assert events(paths, "cost_failed")[0]["error"] == "ValueError: bang"


# ---------------------------------------------------------------------- earlier work (T§3.4)

def activated(paths, assignment, card=CARD):
    auditlog.append(paths, "activated", instance=INSTANCE, card=card, assignment=assignment, phase="impl")


def test_the_activation_of_the_beginning_task_is_no_earlier_work(paths, world, now):
    activated(paths, ASSIGN)
    activated(paths, ASSIGN2, card=CARD2)  # another card's
    costs.begin(paths, world.task(), INSTANCE, "claude", world.env, activated=True)
    assert costs.load(paths, CARD)["earlier_work"] is None


@pytest.mark.parametrize("assignments, activated_now", [((ASSIGN2, ASSIGN), True), ((ASSIGN,), False)])
def test_earlier_work_from_the_log_when_begin_creates_the_ledger(paths, world, now, assignments, activated_now):
    for assignment in assignments:
        activated(paths, assignment)
    costs.begin(paths, world.task(), INSTANCE, "claude", world.env, activated=activated_now)
    assert costs.load(paths, CARD)["earlier_work"] == T0


def creators():
    record = {"id": 1, "task_id": f"{ASSIGN}-0", "instance": INSTANCE, "card": CARD, "type": "p", "harness": "claude",
              "worktree": "/nowhere", "started_at": T0, "failure": "launch_failed", "row": "impl"}
    conversation = {"number": 1, "type": "m", "harness": "claude", "card": CARD, "worktree": "/nowhere",
                    "created_at": T0, "session": None}
    return {
        "start_attempt": lambda paths, world: costs.start_attempt(paths, record, "short"),
        "start_conversations": lambda paths, world: costs.start_conversations(
            paths, CARD, "short", INSTANCE, f"{ASSIGN}-0", [conversation]),
        "count_attempt": lambda paths, world: costs.count_attempt(paths, paths.kankan_dir / "x", record),
        "count_conversation": lambda paths, world: costs.count_conversation(
            paths, INSTANCE, f"{ASSIGN}-0", conversation, None, dropped=False),
        "end": lambda paths, world: end(paths, world),
    }


@pytest.mark.parametrize("name", list(creators()))
def test_each_function_that_creates_a_ledger_sets_earlier_work(paths, world, now, name):
    activated(paths, ASSIGN)
    creators()[name](paths, world)
    assert costs.load(paths, CARD)["earlier_work"] == T0


@pytest.mark.parametrize("name", list(creators()))
def test_a_card_without_earlier_activation_has_no_earlier_work(paths, world, now, name):
    creators()[name](paths, world)
    assert costs.load(paths, CARD)["earlier_work"] is None


# ---------------------------------------------------------------------- settling (T§6)

def open_and_end(paths, world, harness="claude", **task):
    begin(paths, world, harness=harness, **task)
    now = clock.now().timestamp()
    end(paths, world, **task)
    return now


def test_a_holding_is_settled_only_after_its_tail(kproject, world, now):
    paths = kproject.paths
    claude_session(world.claude, world.worktree, "s1", claude_answer("m1", T0 + 1), claude_answer("m2", T0 + 100),
                   claude_answer("m3", T0 + 121))
    open_and_end(paths, world)
    now[0] += 119
    costs.settle(kproject)
    assert holdings(paths)[0]["state"] == "ended"
    now[0] += 2
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["state"], holding["requests"], holding["missing"]) == ("settled", 2, None)
    assert holding["usage"] == {"claude-a": {"input": 2, "cache_write": 4, "cache_read": 6, "output": 8}}
    assert costs.pending(paths) == []
    assert [(e["row"], e["requests"]) for e in events(paths, "cost_settled")] == [("impl", 2)]


@pytest.mark.parametrize("worked, missing", [(True, "not_found"), (False, None)])
def test_no_session_is_missing_only_for_an_agent_that_worked(kproject, world, now, worked, missing):
    begin(kproject.paths, world)
    end(kproject.paths, world, worked=worked)
    now[0] += 200
    costs.settle(kproject)
    assert holdings(kproject.paths)[0]["missing"] == missing


def test_an_unreadable_record_is_retried_for_ten_minutes_then_settled_with_the_rest(kproject, world, now):
    paths = kproject.paths
    claude_session(world.claude, world.worktree, "s1", claude_answer("m1", T0 + 1))
    bad = claude_session(world.claude, world.worktree, "s2", claude_answer("m2", T0 + 2))
    bad.write_text("{broken\n" + bad.read_text())
    os.utime(bad, (T0 + 3, T0 + 3))
    open_and_end(paths, world)
    now[0] = T0 + 200
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["state"], holding["first_error_at"]) == ("ended", T0 + 200)
    now[0] = T0 + 200 + 599
    costs.settle(kproject)
    assert holdings(paths)[0]["state"] == "ended" and not events(paths, "cost_settled")
    now[0] = T0 + 200 + 600
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["state"], holding["missing"], holding["requests"]) == ("settled", "unreadable", 2)


def test_answers_without_requests_make_the_holding_unreadable(kproject, world, now):
    silent = claude_answer("m1", T0 + 1)
    del silent["message"]["usage"]
    claude_session(world.claude, world.worktree, "s1", silent)
    open_and_end(kproject.paths, world)
    now[0] = T0 + 200
    costs.settle(kproject)
    now[0] += 600
    costs.settle(kproject)
    assert holdings(kproject.paths)[0]["missing"] == "unreadable"


def test_a_holding_waits_for_its_active_partner(kproject, world, now):
    paths = kproject.paths
    open_and_end(paths, world)
    process, _ = fake_attempt(paths, INSTANCE, f"{ASSIGN}-0")
    now[0] += 200
    try:
        costs.settle(kproject)
        assert holdings(paths)[0]["state"] == "ended"
    finally:
        process.kill()
        process.wait()
    costs.settle(kproject)
    assert holdings(paths)[0]["state"] == "settled"


def test_a_holding_nobody_ends_is_ended_by_the_dispatcher(kproject, world, now):
    paths = kproject.paths
    begin(paths, world)
    now[0] += 30
    costs.settle(kproject)  # no record, and no instance holds its lease
    holding, = holdings(paths)
    assert (holding["state"], holding["ended_at"], holding["until"]) == ("settled", T0 + 30, T0 + 30)


def test_the_holding_of_a_live_instance_on_the_same_task_stays_open(kproject, fake_trello, world, now, monkeypatch):
    paths = kproject.paths
    configure(kproject, monkeypatch)
    agents = Agents(kproject, fake_trello, monkeypatch)
    agents.occupy(INSTANCE)
    try:
        begin(paths, world)
        instancestate.update_state(paths, INSTANCE, lambda s: setattr(s, "task", world.task()))
        costs.settle(kproject)
        assert holdings(paths)[0]["state"] == "open"
        instancestate.update_state(paths, INSTANCE, lambda s: setattr(s, "task", world.task(assignment=ASSIGN2)))
        costs.settle(kproject)
        assert holdings(paths)[0]["state"] == "settled"
    finally:
        agents.release_all()


def test_the_lead_leaves_out_partner_sessions_and_their_codex_descendants(kproject, world, now):
    paths = kproject.paths
    codex_session(world.codex, world.worktree, "lead", T0, (T0 + 1, 100, 40, 1))
    codex_session(world.codex, world.worktree, "leadkid", T0 + 2, (T0 + 3, 200, 0, 2), parent="lead")
    codex_session(world.codex, world.worktree, "partner", T0 + 4, (T0 + 5, 1000, 0, 3))
    codex_session(world.codex, world.worktree, "partnerkid", T0 + 6, (T0 + 7, 1000, 0, 4), parent="partner")
    codex_session(world.codex, world.worktree, "grandkid", T0 + 8, (T0 + 9, 1000, 0, 5), parent="partnerkid")
    attempt(paths, world, harness="codex", partner_session="partner", session_store=str(world.codex))
    open_and_end(paths, world, harness="codex")
    now[0] += 200
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["requests"], holding["usage"]["gpt-a"]["output"]) == (2, 3)


def test_the_lead_leaves_out_a_partner_descendant_behind_threads_written_before_the_holding(kproject, world, now):
    paths = kproject.paths
    codex_session(world.codex, world.worktree, "lead", T0, (T0 + 1, 100, 40, 1))
    codex_session(world.codex, world.worktree, "partner", T0 - 100, (T0 - 99, 1000, 0, 3))
    codex_session(world.codex, world.worktree, "partnerkid", T0 - 50, (T0 - 49, 1000, 0, 4), parent="partner")
    codex_session(world.codex, world.worktree, "grandkid", T0 - 40, (T0 + 5, 1000, 0, 5), parent="partnerkid")
    attempt(paths, world, harness="codex", partner_session="partner", session_store=str(world.codex))
    open_and_end(paths, world, harness="codex")
    now[0] += 200
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["requests"], holding["usage"]["gpt-a"]["output"]) == (1, 1)


def test_the_lead_leaves_out_the_sessions_of_the_ledger_after_the_partner_folder_is_gone(kproject, world, now):
    paths = kproject.paths
    claude_session(world.claude, world.worktree, "lead", claude_answer("m1", T0 + 1))
    claude_session(world.claude, world.worktree, "partner", claude_answer("m2", T0 + 2))
    directory, record = attempt(paths, world, partner_session="partner")
    open_and_end(paths, world)
    costs.count_attempt(paths, directory, record)
    (directory / "attempt.json").unlink()
    now[0] += 200
    costs.settle(kproject)
    assert holdings(paths)[0]["requests"] == 1
    assert conversations(paths)[costs.attempt_key(INSTANCE, f"{ASSIGN}-0", 1)]["requests"] == 1


def test_a_forked_partner_counts_only_its_own_requests(kproject, world, now):
    paths = kproject.paths
    copied = [claude_answer("m1", T0 + 10, o=100), claude_answer("m2", T0 + 20, o=100)]
    claude_session(world.claude, world.worktree, "lead", *copied)
    claude_session(world.claude, world.worktree, "fork", *copied, claude_answer("m3", T0 + 40, o=7))
    directory, record = attempt(paths, world, partner_session="fork", started_at=T0 + 30, mode="fork")
    open_and_end(paths, world)
    costs.count_attempt(paths, directory, record)
    now[0] += 200
    costs.settle(kproject)
    entry, = conversations(paths).values()
    assert (entry["requests"], entry["usage"]["claude-a"]["output"]) == (1, 7)
    holding, = holdings(paths)
    assert (holding["requests"], holding["usage"]["claude-a"]["output"]) == (2, 200)


# ---------------------------------------------------------------------- partner attempts (T§4)

def test_an_attempt_with_a_known_session_is_counted(paths, world, now):
    claude_session(world.claude, world.worktree, "p1", claude_answer("m1", T0 + 5), claude_answer("m2", T0 + 200))
    directory, record = attempt(paths, world, partner_session="p1")
    costs.start_attempt(paths, record, "short")
    assert conversations(paths)[costs.attempt_key(INSTANCE, f"{ASSIGN}-0", 1)]["state"] == "started"
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["state"], entry["worker"], entry["row"], entry["type"]) == ("counted", "partners", "impl", "p-type")
    assert (entry["requests"], entry["sessions"], entry["missing"]) == (1, ["p1"], None)


@pytest.mark.parametrize("failure, missing", [(None, "not_found"), ("exit", "not_found"), *[
    (failure, None) for failure in ("launch_failed", "logged_out", "usage_limit", "resume_refused")]])
def test_an_attempt_without_a_session(paths, world, now, failure, missing):
    directory, record = attempt(paths, world, failure=failure)
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["missing"], entry["usage"]) == (missing, {})


def test_an_unreadable_attempt_session_is_named(paths, world, now):
    bad = claude_session(world.claude, world.worktree, "p1", claude_answer("m1", T0 + 5))
    bad.write_text("{broken\n" + bad.read_text())
    directory, record = attempt(paths, world, partner_session="p1")
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["missing"], entry["requests"]) == ("unreadable", 1)


def test_a_stopped_devin_run_is_found_by_the_context_path_of_its_prompt(paths, world, now):
    directory, record = attempt(paths, world, harness="devin", session_store=str(world.devin), status="stopped")
    devin_session(world.devin, world.worktree, "mine", T0 + 1, (T0 + 2, 10, 20, 30),
                  prompt=f"Read {directory / 'context.md'} first")
    devin_session(world.devin, world.worktree, "lead", T0 + 1, (T0 + 2, 1, 1, 1))
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["sessions"], entry["missing"]) == (["mine"], None)
    assert entry["usage"] == {"devin-a": {"input": 10, "cache_write": None, "cache_read": 20, "output": 30}}


def test_an_attempt_of_an_earlier_version_has_no_row_and_no_store(paths, world, now, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(world.claude))
    claude_session(world.claude, world.worktree, "p1", claude_answer("m1", T0 + 5))
    directory, record = attempt(paths, world, partner_session="p1", session_store=None)
    del record["row"]
    record["instance"] = "review-claude-1"
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["row"], entry["requests"]) == ("review", 1)


def test_a_continued_session_is_split_between_its_attempts(paths, world, now):
    claude_session(world.claude, world.worktree, "p1", claude_answer("m1", T0 + 10, o=5),
                   claude_answer("m2", T0 + 210, o=7))
    first = attempt(paths, world, 1, partner_session="p1")
    second = attempt(paths, world, 2, partner_session=None, session="p1", mode="continue", started_at=T0 + 200,
                     ended_at=T0 + 300)
    for directory, record in (first, second):
        costs.count_attempt(paths, directory, record)
    entries = list(conversations(paths).values())
    assert [(e["requests"], e["usage"]["claude-a"]["output"]) for e in entries] == [(1, 5), (1, 7)]
    assert costs.report(costs.load(paths, CARD)).total().output == 12


def test_count_uncounted_keeps_a_counted_attempt_and_a_lower_count_does_not_replace_it(paths, world, now):
    session = claude_session(world.claude, world.worktree, "p1", claude_answer("m1", T0 + 5))
    directory, record = attempt(paths, world, partner_session="p1")
    costs.count_uncounted(paths, directory, record)
    session.unlink()
    costs.count_uncounted(paths, directory, record)
    costs.count_attempt(paths, directory, record)
    entry, = conversations(paths).values()
    assert (entry["requests"], entry["missing"]) == (1, None)


# ---------------------------------------------------------------------- team review rounds (T§5.2)

def mate(type_name, model, harness="claude"):
    return {"type": type_name, "harness": harness, "model": model}


@pytest.fixture
def cwd(tmp_path):
    return str(tmp_path / "snapshot")


def round_(paths, world, cwd, *mates):
    costs.record_round(paths, world.task(), INSTANCE, list(mates), cwd, world.env)


def test_a_round_needs_an_open_holding(paths, world, now, cwd):
    with pytest.raises(KankanError):
        round_(paths, world, cwd, mate("m", "claude-a"))
    begin(paths, world)
    end(paths, world)
    with pytest.raises(KankanError):
        round_(paths, world, cwd, mate("m", "claude-a"))


def settle_after_end(kproject, world, now, at=T0 + 1000):
    now[0] = at
    end(kproject.paths, world)
    now[0] = at + 200
    costs.settle(kproject)
    return costs.load(kproject.paths, CARD)["rounds"]


def test_teammates_are_matched_by_model_then_by_order_and_the_rest_not_run(kproject, world, now, cwd):
    paths = kproject.paths
    begin(paths, world)
    round_(paths, world, cwd, mate("b", "claude-b"), mate("a", "claude-a"), mate("c", "claude-c"),
           mate("d", "claude-d"))
    claude_session(world.claude, cwd, "s-other", claude_answer("m1", T0 + 1, model="claude-x"))
    claude_session(world.claude, cwd, "s-a", claude_answer("m2", T0 + 2, model="claude-a"))
    claude_session(world.claude, cwd, "s-b", claude_answer("m3", T0 + 3, model="claude-b"))
    found, = settle_after_end(kproject, world, now)
    assert found["missing"] == [{"type": "d", "reason": "not_run"}]
    assert found["requests"] == 3


def test_a_session_without_requests_is_not_a_missing_teammate(kproject, world, now, cwd):
    begin(kproject.paths, world)
    round_(kproject.paths, world, cwd, mate("a", "claude-a"))
    claude_session(world.claude, cwd, "s", {"type": "user", "timestamp": claude_answer("m", T0 + 1)["timestamp"]})
    found, = settle_after_end(kproject, world, now)
    assert found["missing"] == []


def test_a_harness_without_a_store_or_a_session_is_not_run(kproject, world, now, cwd):
    begin(kproject.paths, world)
    round_(kproject.paths, world, cwd, mate("x", "model", "other"), mate("a", "claude-a"))
    found, = settle_after_end(kproject, world, now)
    assert sorted(m["type"] for m in found["missing"]) == ["a", "x"]
    assert {m["reason"] for m in found["missing"]} == {"not_run"}


def test_an_unreadable_round_names_its_teammates(kproject, world, now, cwd):
    paths = kproject.paths
    begin(paths, world)
    round_(paths, world, cwd, mate("a", "claude-a"))
    bad = claude_session(world.claude, cwd, "s", claude_answer("m1", T0 + 1))
    bad.write_text("{broken\n" + bad.read_text())
    os.utime(bad, (T0 + 3, T0 + 3))
    settle_after_end(kproject, world, now)
    now[0] += 600
    costs.settle(kproject)
    found, = costs.load(paths, CARD)["rounds"]
    assert found["missing"] == [{"type": "a", "reason": "unreadable"}]
    assert not bad.exists()  # deleted also when settled as unreadable


def test_rounds_of_a_holding_are_split_at_the_next_and_the_next_card_is_left_alone(kproject, world, now, cwd):
    paths = kproject.paths
    begin(paths, world)
    round_(paths, world, cwd, mate("a", "claude-a"))
    now[0] = T0 + 100
    round_(paths, world, cwd, mate("a", "claude-a"))
    first = claude_session(world.claude, cwd, "first", claude_answer("m1", T0 + 20, o=1))
    second = claude_session(world.claude, cwd, "second", claude_answer("m2", T0 + 120, o=2))
    later = claude_session(world.claude, cwd, "later", claude_answer("m3", T0 + 1500, o=50))
    rounds = settle_after_end(kproject, world, now)
    assert [r["usage"]["claude-a"]["output"] for r in rounds] == [1, 2]
    assert not first.exists() and not second.exists() and later.exists()
    assert [r["delete"] for r in rounds] == [[], []]


def test_devin_sessions_are_counted_and_kept(kproject, world, now, cwd):
    paths = kproject.paths
    begin(paths, world)
    round_(paths, world, cwd, mate("d", "devin-a", "devin"))
    database = devin_session(world.devin, cwd, "d1", T0 + 1, (T0 + 2, 1, 2, 3))
    found, = settle_after_end(kproject, world, now)
    assert (found["requests"], found["missing"], found["delete"]) == (1, [], [])
    assert database.exists()


def settled_round_with_failing_deletion(kproject, world, now, cwd, tmp_path):
    """A settled round whose transcript cannot be deleted: a symlink, which the deletion refuses."""
    paths = kproject.paths
    begin(paths, world)
    round_(paths, world, cwd, mate("a", "claude-a"))
    transcript = claude_session(world.claude, cwd, "s", claude_answer("m1", T0 + 1))
    real = tmp_path / "real.jsonl"
    transcript.rename(real)
    transcript.symlink_to(real)
    os.utime(real, (T0 + 3, T0 + 3))
    rounds = settle_after_end(kproject, world, now)
    return transcript, real, rounds


def test_a_failed_deletion_is_retried_then_logged_and_given_up(kproject, world, now, cwd, tmp_path):
    paths = kproject.paths
    transcript, _, (found,) = settled_round_with_failing_deletion(kproject, world, now, cwd, tmp_path)
    assert [s["session"] for s in found["delete"]] == ["s"] and costs.pending(paths) == [CARD]
    now[0] = found["settled_at"] + 599
    costs.settle(kproject)
    assert costs.load(paths, CARD)["rounds"][0]["delete"] and not events(paths, "cost_session_left")
    now[0] = found["settled_at"] + 600
    costs.settle(kproject)
    assert costs.load(paths, CARD)["rounds"][0]["delete"] == [] and costs.pending(paths) == []
    assert [(e["harness"], e["session"]) for e in events(paths, "cost_session_left")] == [("claude", "s")]
    assert transcript.is_symlink()


def test_a_deletion_that_succeeds_later_leaves_the_list(kproject, world, now, cwd, tmp_path):
    paths = kproject.paths
    transcript, real, _ = settled_round_with_failing_deletion(kproject, world, now, cwd, tmp_path)
    transcript.unlink()
    real.rename(transcript)
    costs.settle(kproject)
    assert costs.load(paths, CARD)["rounds"][0]["delete"] == [] and not transcript.exists()


def test_destroy_deletes_the_sessions_of_pending_rounds(paths, world, now, cwd):
    begin(paths, world)
    round_(paths, world, cwd, mate("a", "claude-a"))
    transcript = claude_session(world.claude, cwd, "s", claude_answer("m1", T0 + 1))
    now[0] += 10
    costs.delete_rounds(paths)
    assert not transcript.exists()


# ---------------------------------------------------------------------- conversations given up (T§6)

def started(paths, world):
    directory, record = attempt(paths, world)
    costs.start_attempt(paths, record, "short")
    (directory / "attempt.json").unlink()
    directory.rmdir()
    directory.parent.rmdir()


def state(paths):
    entry, = conversations(paths).values()
    return entry["state"], entry["missing"]


def test_a_conversation_without_holding_or_folder_is_given_up_after_ten_minutes(kproject, world, now):
    started(kproject.paths, world)
    now[0] += 599
    costs.settle(kproject)
    assert state(kproject.paths) == ("started", None)
    now[0] += 1
    costs.settle(kproject)
    assert state(kproject.paths) == ("counted", "unreadable")
    assert costs.pending(kproject.paths) == []


def test_a_conversation_waits_ten_minutes_after_the_holding(kproject, world, now):
    paths = kproject.paths
    open_and_end(paths, world)
    started(paths, world)
    now[0] = T0 + 120 + 599
    costs.settle(kproject)
    assert state(paths)[0] == "started"
    now[0] += 1
    costs.settle(kproject)
    assert state(paths) == ("counted", "unreadable")


def test_a_conversation_nobody_counted_is_read_before_it_is_given_up(kproject, world, now):
    """An agent stalled by a usage limit leaves its partners and teammates to be counted when it resumes."""
    paths = kproject.paths
    open_and_end(paths, world)
    directory, record = attempt(paths, world, partner_session="p", status="done", ended_at=T0 + 60)
    costs.start_attempt(paths, record, "short")
    claude_session(world.claude, world.worktree, "p", claude_answer("m1", T0 + 1, o=9))
    now[0] = T0 + 120 + 600
    costs.settle(kproject)
    assert state(paths) == ("counted", None)
    entry, = conversations(paths).values()
    assert entry["usage"]["claude-a"]["output"] == 9


def test_a_conversation_of_an_open_holding_is_not_given_up(kproject, fake_trello, world, now, monkeypatch):
    paths = kproject.paths
    configure(kproject, monkeypatch)
    agents = Agents(kproject, fake_trello, monkeypatch)
    agents.occupy(INSTANCE)
    try:
        instancestate.update_state(paths, INSTANCE, lambda s: setattr(s, "task", world.task()))
        begin(paths, world)
        started(paths, world)
        now[0] += 5000
        costs.settle(kproject)
        assert state(paths)[0] == "started"
    finally:
        agents.release_all()


# ---------------------------------------------------------------------- the report (T§7)

@pytest.mark.parametrize("value, text", [
    (None, "–"), (0, "0"), (999, "999"), (1000, "1.00 k"), (1204, "1.20 k"), (12345, "12.3 k"), (99949, "99.9 k"),
    (99950, "100 k"), (999499, "999 k"), (999500, "1.00 M"), (999950, "1.00 M"), (27_900_000, "27.9 M"),
    (999_499_999, "999 M"), (999_500_000, "1000 M"), (1_310_400_000, "1310 M")])
def test_short_number(value, text):
    assert costs.short_number(value) == text


def usage(model, i, w, r, o):
    return {model: {"input": i, "cache_write": w, "cache_read": r, "output": o}}


def holding(row, used, instance=INSTANCE, missing=None):
    return {"row": row, "instance": instance, "usage": used, "missing": missing}


def ledger(holdings_=(), rounds=(), conversations_=(), earlier=None):
    return {"card": CARD, "short": "TYTAbcNf", "holdings": list(holdings_), "earlier_work": earlier,
            "conversations": {str(n): c for n, c in enumerate(conversations_)}, "rounds": list(rounds)}


def example():
    """The numbers of the example of F§3.1."""
    opus = "claude-opus-5-6"
    return ledger(
        [holding("integration", usage(opus, 310, 80_000, 610_000, 3_100)),
         holding("analysis", usage(opus, 1_200, 390_000, 9_100_000, 71_000)),
         holding("impl", usage(opus, 2_100, 510_000, 12_400_000, 88_000)),
         holding("review", usage(opus, 1_100, 260_000, 5_100_000, 44_000))],
        rounds=[{"row": "analysis", "usage": usage("gpt-6.2-sol", 309_000, 0, 700_000, 21_000), "missing": []}])


PHASE_TABLE = """| Phase | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| **Analysis** | 310 k | 390 k | 9.80 M | 92.0 k |
| – agent | 1.20 k | 390 k | 9.10 M | 71.0 k |
| – team review | 309 k | 0 | 700 k | 21.0 k |
| **Implementation** | 2.10 k | 510 k | 12.4 M | 88.0 k |
| **Review** | 1.10 k | 260 k | 5.10 M | 44.0 k |
| **Integration** | 310 | 80.0 k | 610 k | 3.10 k |
| **Total** | 314 k | 1.24 M | 27.9 M | 227 k |"""

MODEL_TABLE = """| Model | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| `claude-opus-5-6` | 4.71 k | 1.24 M | 27.2 M | 206 k |
| `gpt-6.2-sol` | 309 k | 0 | 700 k | 21.0 k |"""


def unpadded(text):
    """The tables without the padding of their columns."""
    lines = []
    for line in text.splitlines():
        if line.startswith("|"):
            cells = [cell.strip() for cell in line.strip("|").split("|")]
            cells = ["---" if set(cell) == {"-"} else cell for cell in cells]
            line = "|---|---|---|---|---|" if cells[0] == "---" else "| " + " | ".join(cells) + " |"
        lines.append(line)
    return "\n".join(lines)


def test_the_tables_of_the_example():
    found = costs.report(example())
    assert unpadded(costs.tables(found)) == f"{PHASE_TABLE}\n\n{MODEL_TABLE}"
    widths = {len(line) for line in costs.tables(found).split("\n\n")[0].splitlines()}
    assert len(widths) == 1  # padded columns


def test_the_comment_and_file_of_the_example():
    data = example()
    found = costs.report(data)
    assert costs.comment_text(found) == (
        "kankan: tokens used by this card: input 314 k, cache writes 1.24 M, cache reads 27.9 M, output 227 k. "
        "Details in `card-cost.md`.")
    at = datetime(2026, 12, 28, 10, 15).timestamp()
    text = costs.file_text(data, found, at)
    assert text.splitlines()[0] == "# Tokens used by the card TYTAbcNf until 2026-12-28 10:15"
    assert unpadded(text) == f"# Tokens used by the card TYTAbcNf until 2026-12-28 10:15\n\n{PHASE_TABLE}" \
        f"\n\n{MODEL_TABLE}"
    assert text.endswith("|\n")


def test_what_could_not_be_counted_is_listed_in_the_words_of_the_specification():
    data = example()
    data["holdings"].append(holding("review", {}, instance="review-claude-1", missing="unreadable"))
    data["conversations"] = {"1": {"row": "impl", "worker": "partners", "type": "codex-gpt62sol-high",
                                   "usage": {}, "missing": "not_found"},
                             "2": {"row": "analysis", "worker": "teamreview", "type": "devin-swe21-low",
                                   "usage": {}, "missing": "not_run"}}
    data["earlier_work"] = datetime(2026, 12, 28, 10, 15).timestamp()
    found = costs.report(data)
    text = costs.tables(found)
    assert "**Total (incomplete)**" in text
    assert text.split("\n\n")[-2:] == ["Not counted:", "\n".join([
        "- analysis, team review devin-swe21-low: not run, or no usage found",
        "- implementation, partner codex-gpt62sol-high: no usage found",
        "- review, agent review-claude-1: its usage could not be read",
        "- work before 2026-12-28 10:15"])]
    assert costs.comment_text(found) == (
        "kankan: tokens used by this card (incomplete): input 314 k, cache writes 1.24 M, cache reads 27.9 M, "
        "output 227 k. Details in `card-cost.md`.")


def test_only_missing_entries_give_a_list_without_tables():
    found = costs.report(ledger([holding("impl", {}, missing="not_found")]))
    assert costs.tables(found) == "Not counted:\n\n- implementation, agent impl-claude-1: no usage found"
    assert costs.comment_text(found) == (
        "kankan: the tokens used by this card could not be counted. Details in `card-cost.md`.")


def test_kinds_nothing_reported_show_a_dash_and_partial_ones_the_sum():
    devin = {"swe": {"input": 10, "cache_write": None, "cache_read": 1, "output": 2}}
    found = costs.report(ledger([holding("review", devin), holding("impl", usage("claude-a", 1, 5, 1, 1))]))
    text = unpadded(costs.tables(found))
    assert "| **Review** | 10 | – | 1 | 2 |" in text
    assert "| **Total** | 11 | 5 | 2 | 3 |" in text
    assert "| `swe` | 10 | – | 1 | 2 |" in text


def test_models_are_ordered_by_output_and_workers_within_a_phase():
    data = ledger([holding("impl", usage("small", 1, 1, 1, 1))],
                  conversations_=[{"row": "impl", "worker": "partners", "type": "p", "missing": None,
                                   "usage": usage("big", 1, 1, 1, 100)}],
                  rounds=[{"row": "impl", "usage": usage("small", 1, 1, 1, 5), "missing": []}])
    text = unpadded(costs.tables(costs.report(data)))
    assert [line.split("|")[1].strip() for line in text.splitlines() if line.startswith("| –")] == [
        "– agent", "– partners", "– team review"]
    assert text.index("| `big`") < text.index("| `small`")


def test_the_ledger_texts_are_those_of_the_messages():
    assert messages.COST_FILE == "card-cost.md"
    assert messages.COST_NONE.format(card="x") == "no token usage is recorded for the card x"
    assert messages.COST_IN_PROGRESS == "Work in progress: only completed requests are counted."


def test_finish_is_recorded_once_per_key_and_needs_a_ledger(paths, world, now):
    costs.finish(paths, CARD, "short", "k1")
    assert costs.load(paths, CARD) is None
    begin(paths, world)
    costs.finish(paths, CARD, "short", "k1")
    costs.finish(paths, CARD, "short", "k1")
    costs.finish(paths, CARD, "short")
    assert [(f["key"], f["state"]) for f in costs.load(paths, CARD)["finishes"]] == [("k1", "due"),
                                                                                     (f"question-{T0}", "due")]


# ---------------------------------------------------------------------- review 1

def test_a_first_write_keeps_its_mark_against_the_dispatcher(kproject, world, now, monkeypatch):
    paths = kproject.paths
    real, threads = costs.atomic_write_json, []

    def interleaved(path, data, *args, **kwargs):
        if not threads:
            threads.append(threading.Thread(target=costs._settle_card, args=(kproject, CARD)))
            threads[0].start()
            threads[0].join(0.5)
        real(path, data, *args, **kwargs)
    monkeypatch.setattr(costs, "atomic_write_json", interleaved)
    begin(paths, world)
    threads[0].join(10)
    assert costs.pending(paths) == [CARD]


def test_a_mark_without_a_ledger_is_removed(kproject, world, now):
    mark = costs.folder(kproject.paths) / "pending" / CARD
    mark.parent.mkdir(parents=True)
    mark.touch()
    costs.settle(kproject)
    assert costs.pending(kproject.paths) == []


def stopped_devin(paths, world, cwd, number, *requests):
    """A conversation of the loop whose Devin run left no export, and its stored session."""
    conversation = {"number": number, "card": CARD, "type": "d", "harness": "devin", "worktree": cwd,
                    "session_store": str(world.devin), "created_at": T0, "prompt_id": f"/loop/{number}"}
    devin_session(world.devin, cwd, f"d{number}", T0 + 1, *requests,
                  prompt="review it\n\n" + messages.TEAMREVIEW_PROMPT_ID.format(folder=f"/loop/{number}") + "\n")
    return conversation


def test_a_stopped_devin_teammate_is_found_by_its_request_folder(paths, world, now, cwd):
    begin(paths, world)
    now[0] = T0 + 100
    one = stopped_devin(paths, world, cwd, 1, (T0 + 2, 1, 2, 3))
    stopped_devin(paths, world, cwd, 10, (T0 + 3, 10, 20, 30))
    devin_session(world.devin, cwd, "other", T0 + 1, (T0 + 2, 5, 5, 5), prompt="something else")
    costs.count_conversation(paths, INSTANCE, f"{ASSIGN}-0", one, None, dropped=False)
    entry, = conversations(paths).values()
    assert (entry["sessions"], entry["requests"], entry["missing"]) == (["d1"], 1, None)


def test_a_stopped_devin_teammate_waits_for_a_busy_database(paths, world, now, cwd, monkeypatch):
    begin(paths, world)
    now[0] = T0 + 100
    one = stopped_devin(paths, world, cwd, 1, (T0 + 2, 1, 2, 3))
    costs.start_conversations(paths, CARD, "short", INSTANCE, f"{ASSIGN}-0", [one])
    real, message = sqlite3.connect, ["database is locked"]

    def busy(*args, **kwargs):
        raise sqlite3.OperationalError(message[0])
    monkeypatch.setattr(sqlite3, "connect", busy)
    costs.count_conversation(paths, INSTANCE, f"{ASSIGN}-0", one, None, dropped=False)
    assert costs.unread(one) and [e["state"] for e in conversations(paths).values()] == ["started"]
    monkeypatch.setattr(sqlite3, "connect", real)
    costs.count_conversation(paths, INSTANCE, f"{ASSIGN}-0", one, None, dropped=False)
    entry, = conversations(paths).values()
    assert not costs.unread(one) and (entry["requests"], entry["missing"]) == (1, None)


def test_a_changed_devin_schema_is_not_tried_again(paths, world, now, cwd):
    begin(paths, world)
    one = stopped_devin(paths, world, cwd, 1, (T0 + 2, 1, 2, 3))
    with sqlite3.connect(world.devin / "sessions.db") as database:
        database.execute("alter table sessions rename to chats")
    costs.count_conversation(paths, INSTANCE, f"{ASSIGN}-0", one, None, dropped=False)
    entry, = conversations(paths).values()
    assert not costs.unread(one) and entry["missing"] == "unreadable"


def test_two_question_finishes_that_could_not_be_written_are_both_kept(paths, world, now, monkeypatch):
    begin(paths, world, kind="question")
    with monkeypatch.context() as patch:
        patch.setattr(costs, "_add_finish", lambda *args: (_ for _ in ()).throw(OSError("disk full")))
        for at in (T0 + 1, T0 + 2):
            now[0] = at
            with pytest.raises(OSError):
                costs.finish(paths, CARD, "short")
    intents = {path: path.read_text() for path in (costs.folder(paths) / "finishes").iterdir()}
    assert len(intents) == 2
    for _ in range(2):  # the same intents applied again add nothing
        costs._apply_finishes(paths)
        found = costs.load(paths, CARD)["finishes"]
        assert [(f["key"], f["at"], f["state"]) for f in found] == [(f"question-{at}", at, "due")
                                                                    for at in (T0 + 1, T0 + 2)]
        assert list((costs.folder(paths) / "finishes").iterdir()) == []
        for path, text in intents.items():
            path.write_text(text)


def test_a_mixed_session_is_incomplete_but_keeps_its_counts(kproject, world, now):
    paths = kproject.paths
    bare = claude_answer("m2", T0 + 2)
    del bare["message"]["usage"]
    claude_session(world.claude, world.worktree, "s1", claude_answer("m1", T0 + 1), bare)
    open_and_end(paths, world)
    now[0] += 120 + 600
    costs.settle(kproject)
    now[0] += 600
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["requests"], holding["missing"]) == (1, "unreadable")


@pytest.mark.parametrize("harness", ["claude", "devin"])
def test_a_transcript_of_an_earlier_round_is_not_that_of_a_later_one(kproject, world, now, cwd, harness):
    paths = kproject.paths
    begin(paths, world)
    model = "claude-a" if harness == "claude" else "devin-a"
    round_(paths, world, cwd, mate("a", model, harness))
    now[0] = T0 + 100
    round_(paths, world, cwd, mate("a", model, harness))
    if harness == "claude":
        path = claude_session(world.claude, cwd, "first", claude_answer("m1", T0 + 20, o=1),
                              claude_answer("m2", T0 + 120, o=2))
    else:
        devin_session(world.devin, cwd, "first", T0 + 20, (T0 + 21, 1, 1, 1), (T0 + 120, 1, 1, 2))
    first, second = settle_after_end(kproject, world, now)
    assert (first["requests"], first["missing"]) == (2, [])
    assert (second["requests"], second["delete"], second["missing"]) == (0, [], [{"type": "a", "reason": "not_run"}])
    if harness == "claude":
        assert not path.exists()


@pytest.mark.parametrize("old", [["parent"], ["parent", "kid"]])
def test_a_thread_of_an_old_codex_session_stays_with_the_round_of_that_session(kproject, world, now, cwd, monkeypatch,
                                                                              old):
    paths = kproject.paths
    monkeypatch.setattr(costs, "_delete_sessions", lambda *_: None)  # keeps the lists to delete
    begin(paths, world)
    round_(paths, world, cwd, mate("a", "gpt-a", "codex"))
    now[0] = T0 + 100
    round_(paths, world, cwd, mate("a", "gpt-a", "codex"))
    parent = None
    for number, sid in enumerate(old):
        codex_session(world.codex, cwd, sid, T0 + 20 + number, (T0 + 20 + number, 1, 0, 1), parent=parent)
        parent = sid
    codex_session(world.codex, cwd, "late", T0 + 120, (T0 + 120, 1, 0, 2), parent=parent)
    first, second = settle_after_end(kproject, world, now)
    assert first["requests"] == len(old) + 1 and first["missing"] == []
    assert sorted(s["session"] for s in first["delete"]) == sorted([*old, "late"])
    assert (second["requests"], second["delete"], second["missing"]) == (0, [], [{"type": "a", "reason": "not_run"}])


def shaped(data):
    return {"version": 1, "card": CARD, "short": "s", "earlier_work": None, "holdings": [], "conversations": {},
            "rounds": [], "finishes": [], **data}


BAD_SHAPES = [{"version": 1}, shaped({"holdings": {}}), shaped({"conversations": []}),
              shaped({"rounds": [1]}), shaped({"finishes": [{"key": "k"}]}),
              shaped({"finishes": [{"key": "k", "at": "soon", "state": "due", "comment": None}]}),
              shaped({"conversations": {"i/t/1": {
                  "worker": "partners", "row": "impl", "type": "p", "harness": "claude", "state": "counted", "at": 1.0,
                  "sessions": [], "usage": {"m": 3}, "requests": 1, "missing": None}}})]


def valid_holding(**fields):
    return {"id": 1, "assignment": ASSIGN, "instance": INSTANCE, "harness": "claude", "type": CLAUDE, "row": "impl",
            "worktree": "/w", "stores": [], "started_at": 1.0, "ended_at": 2.0, "until": 3.0, "worked": True,
            "state": "ended", "usage": {}, "requests": 0, "missing": None, "first_error_at": None, **fields}


def valid_round(**fields):
    return {"holding": 1, "row": "impl", "at": 1.0, "cwd": "/c", "stores": {}, "teammates": [], "state": "settled",
            "usage": {}, "requests": 0, "missing": [], "delete": [], "settled_at": 2.0, **fields}


def valid_conversation(**fields):
    return {"worker": "partners", "row": "impl", "type": "p", "harness": "claude", "state": "counted", "at": 1.0,
            "sessions": [], "usage": {}, "requests": 0, "missing": None, **fields}


def valid_finish(**fields):
    return {"key": "k", "at": 1.0, "state": "attached", "comment": "c", **fields}


BAD_SHAPES += [
    None,
    shaped({"holdings": [valid_holding()], "rounds": [valid_round(missing=[1])]}),
    shaped({"holdings": [valid_holding(missing="bored")]}),
    shaped({"holdings": [valid_holding()], "rounds": [valid_round(holding=2)]}),
    shaped({"holdings": [valid_holding(until=None)]}),
    shaped({"holdings": [valid_holding(usage={"m": {"input": 1, "cache_write": None, "cache_read": 1,
                                                    "output": "100"}})]}),
    shaped({"conversations": {"nonsense": valid_conversation()}}),
    shaped({"finishes": [valid_finish(comment=None)]}),
    shaped({"earlier_work": 1e30}),
    shaped({"earlier_work": float("inf")}),
    shaped({"earlier_work": float("nan")}),
    shaped({"holdings": [valid_holding(started_at=1e30)]}),
]


def test_the_valid_entries_the_bad_shapes_start_from_load(paths):
    data = shaped({"holdings": [valid_holding()], "rounds": [valid_round()],
                   "conversations": {"i/t/1": valid_conversation()}, "finishes": [valid_finish()]})
    path = costs.folder(paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    assert costs.load(paths, CARD) == data


@pytest.mark.parametrize("data", BAD_SHAPES)
def test_a_ledger_of_the_wrong_shape_is_left_alone(kproject, world, now, data):
    paths = kproject.paths
    path = costs.folder(paths) / f"{CARD}.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(data))
    (path.parent / "pending").mkdir()
    (path.parent / "pending" / CARD).touch()
    with pytest.raises(KankanError) as error:
        costs.load(paths, CARD)
    assert error.value.status == Status.NEEDS_RECONCILIATION and str(path) in error.value.message
    costs.settle(kproject)
    costs.settle(kproject)
    assert path.read_text() == json.dumps(data) and len(events(paths, "cost_failed")) == 1


# ---------------------------------------------------------------------- review 2

def stopped_devin_partner(paths, world):
    """A Devin lead and a stopped Devin partner of it without an export, in one database and worktree."""
    begin(paths, world, harness="devin")
    directory, record = attempt(paths, world, harness="devin", session_store=str(world.devin), status="stopped")
    costs.start_attempt(paths, record, "short")
    devin_session(world.devin, world.worktree, "lead", T0 + 1, (T0 + 2, 1, 1, 1))
    devin_session(world.devin, world.worktree, "mine", T0 + 1, (T0 + 2, 10, 20, 30),
                  prompt=f"Read {directory / 'context.md'} first")
    end(paths, world)


def test_the_lead_leaves_out_a_stopped_devin_partner_not_counted_yet(kproject, world, now):
    paths = kproject.paths
    stopped_devin_partner(paths, world)
    now[0] = T0 + 120
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["requests"], holding["usage"]["devin-a"]["output"], state(paths)[0]) == (1, 1, "started")
    now[0] += 600
    costs.settle(kproject)
    found = costs.report(costs.load(paths, CARD))
    assert state(paths) == ("counted", None) and found.missing == []
    total = found.total()
    assert (total.input, total.cache_read, total.output) == (11, 21, 31)


def test_a_failed_lookup_of_a_partner_session_retries_the_holding(kproject, world, now, monkeypatch):
    paths = kproject.paths
    stopped_devin_partner(paths, world)
    now[0] = T0 + 120
    with monkeypatch.context() as patch:
        patch.setattr(costs.tokenusage, "prompted",
                      lambda *args: (set(), costs.Reading(unreadable=True, failed=True)))
        costs.settle(kproject)
    assert holdings(paths)[0]["state"] == "ended" and holdings(paths)[0]["first_error_at"] == T0 + 120
    costs.settle(kproject)
    holding, = holdings(paths)
    assert (holding["state"], holding["requests"], holding["missing"]) == ("settled", 1, None)


@pytest.mark.parametrize("error", [OSError("cannot be read"), KeyError("conversations")])  # the latter: damaged
def test_an_unreadable_teammate_record_holds_back_neither_the_others_nor_the_report(kproject, world, now, cwd,
                                                                                  monkeypatch, error):
    paths = kproject.paths
    open_and_end(paths, world)
    mates = [{"number": n, "type": "t", "harness": "claude"} for n in (1, 2)]
    costs.start_conversations(paths, CARD, "short", INSTANCE, f"{ASSIGN}-0", mates)
    costs.finish(paths, CARD, "short", "k1")
    claude_session(world.claude, cwd, "mate", claude_answer("m1", T0 + 1, o=9))

    def find(folder, number):
        if number == 1:
            raise error
        return ({"harness": "claude", "worktree": cwd, "session_store": str(world.claude), "created_at": T0},
                "mate", False)
    monkeypatch.setattr(reviewloop, "find_conversation", find)
    now[0] = T0 + 120 + 600
    costs.settle(kproject)
    one, two = (conversations(paths)[costs.loop_key(INSTANCE, f"{ASSIGN}-0", n)] for n in (1, 2))
    assert (one["state"], one["missing"]) == ("counted", "unreadable")
    assert (two["state"], two["missing"], two["usage"]["claude-a"]["output"]) == ("counted", None, 9)
    ledger = costs.load(paths, CARD)
    assert costs._settled_for(ledger, ledger["finishes"][0]["at"])


def test_agy_round_ownership_uses_fractional_creation():
    from kankan import costs, tokenusage

    before = tokenusage.Session("before", created_at=100.25)
    after = tokenusage.Session("after", created_at=100.75)
    reading = tokenusage.Reading(sessions=[before, after])
    assert [session.id for session in costs._owned("agy", reading, 100.5, 101.0, set())] == ["after"]


def test_agy_partner_accounting_uses_its_prompt_marker(paths, world, now, tmp_path, agent_path, monkeypatch):
    from pathlib import Path
    from tests.helpers import enable_agy
    from tests.test_tokenusage import _agy_field

    enable_agy(agent_path)
    home = tmp_path / "agy-home"
    world.env["HOME"] = str(home)
    folder = home / ".gemini" / "antigravity-cli"
    begin(paths, world, harness="agy")
    (folder / "conversations").mkdir(parents=True)
    directory, record = attempt(paths, world, harness="agy", session_store=str(folder))
    workspace = Path(world.worktree).as_uri()
    with sqlite3.connect(folder / "conversation_summaries.db") as db:
        db.execute("create table conversation_summaries (conversation_id text, workspace_uris text, last_modified_time int)")
        db.executemany("insert into conversation_summaries values (?, ?, ?)",
                       [(sid, json.dumps([workspace]), T0 + 2) for sid in ("partner", "lead")])
    stamp = lambda seconds: _agy_field(1, _agy_field(1, int(seconds)))
    counts = _agy_field(2, 20) + _agy_field(3, 5) + _agy_field(5, 80)
    for sid, prompt in (("partner", str(directory / "context.md")), ("lead", "lead request")):
        with sqlite3.connect(folder / "conversations" / f"{sid}.db") as db:
            db.execute("create table steps (idx integer, step_type integer, metadata blob, step_payload blob)")
            db.execute("insert into steps values (0, 14, ?, ?)", (stamp(T0 + 1), prompt.encode()))
            db.execute("insert into steps values (1, 15, ?, null)", (
                stamp(T0 + 2) + _agy_field(9, counts) + _agy_field(35, b"gemini-helium-low"),))
    found, missing = costs._read_attempt(directory, record)
    assert missing is None and found.sessions == ["partner"] and found.requests == 1
    assert found.usage == {"gemini-helium-low": {"input": 20, "output": 5, "cache_read": 80, "cache_write": None}}

    ledger = costs.load(paths, CARD)
    assert costs._read_lead(paths, ledger, ledger["holdings"][0], T0 + 100).sessions == ["lead"]
    with monkeypatch.context() as patch:
        patch.setattr(costs, "find_agy_attempt", lambda *args: costs.Reading(unreadable=True, failed=True))
        assert not partners._delete_attempt_sessions(paths, INSTANCE, f"{ASSIGN}-0")
        assert not partners.read_attempt(directory).get("session_deleted")
    assert partners._delete_attempt_sessions(paths, INSTANCE, f"{ASSIGN}-0")
    assert not (folder / "conversations" / "partner.db").exists()
    assert (folder / "conversations" / "lead.db").exists()


def agy_session(folder, worktree, sid, model, at, prompt=b""):
    """An Antigravity conversation of ``model`` in ``worktree`` with one request at ``at``."""
    from pathlib import Path
    from tests.test_tokenusage import _agy_field

    (folder / "conversations").mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(folder / "conversation_summaries.db") as db:
        db.execute("create table if not exists conversation_summaries "
                   "(conversation_id text, workspace_uris text, last_modified_time int)")
        db.execute("insert into conversation_summaries values (?, ?, ?)",
                   (sid, json.dumps([Path(worktree).as_uri()]), int(at)))
    stamp = lambda seconds: _agy_field(1, _agy_field(1, int(seconds)))
    counts = _agy_field(2, 20) + _agy_field(3, 5) + _agy_field(5, 80)
    with sqlite3.connect(folder / "conversations" / f"{sid}.db") as db:
        db.execute("create table steps (idx integer, step_type integer, metadata blob, step_payload blob)")
        db.execute("insert into steps values (0, 14, ?, ?)", (stamp(at - 1), prompt or b"request"))
        db.execute("insert into steps values (1, 15, ?, null)",
                   (stamp(at) + _agy_field(9, counts) + _agy_field(35, model.encode()),))


@pytest.fixture
def agy_store(world, tmp_path, agent_path):
    """Antigravity installed; the store it keeps for the instance's ``HOME``."""
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    home = tmp_path / "agy-home"
    world.env["HOME"] = str(home)
    return home / ".gemini" / "antigravity-cli"


def test_an_agy3p_partner_of_an_agy_lead_is_counted_once(paths, world, now, agy_store):
    """agy-quota-groups T§7: one store, so the partner's session is neither the lead's nor counted again."""
    begin(paths, world, harness="agy")
    directory, record = attempt(paths, world, harness="agy3p", session_store=str(agy_store))
    agy_session(agy_store, world.worktree, "partner", "claude-opus-5-5-high", T0 + 2,
                str(directory / "context.md").encode())
    agy_session(agy_store, world.worktree, "lead", "gemini-helium-low", T0 + 3)
    found, missing = costs._read_attempt(directory, record)
    assert (found.sessions, found.requests, missing) == (["partner"], 1, None)
    ledger = costs.load(paths, CARD)
    assert costs._read_lead(paths, ledger, ledger["holdings"][0], T0 + 100).sessions == ["lead"]
    assert partners._delete_attempt_sessions(paths, INSTANCE, f"{ASSIGN}-0")
    assert partners.read_attempt(directory)["session_deleted"]
    assert not (agy_store / "conversations" / "partner.db").exists()
    assert (agy_store / "conversations" / "lead.db").exists()


@pytest.mark.parametrize("ran", [("gemini", "claude"), ("gemini",)])
def test_a_round_with_teammates_of_both_agy_harnesses_counts_each_session_once(kproject, world, now, cwd, agy_store,
                                                                            ran):
    paths = kproject.paths
    begin(paths, world, harness="agy")
    round_(paths, world, cwd, mate("g", "gemini-helium-low", "agy"), mate("c", "claude-opus-5-5-high", "agy3p"))
    models = {"gemini": "gemini-helium-low", "claude": "claude-opus-5-5-high"}
    for offset, name in enumerate(ran):
        agy_session(agy_store, cwd, name, models[name], T0 + 2 + offset)
    found, = settle_after_end(kproject, world, now)
    assert found["requests"] == len(ran)
    assert sorted(found["usage"]) == sorted(models[name] for name in ran)
    assert all(counts["output"] == 5 for counts in found["usage"].values())
    assert found["missing"] == ([] if len(ran) == 2 else [{"type": "c", "reason": "not_run"}])
    assert not any((agy_store / "conversations" / f"{name}.db").exists() for name in ran)


def test_an_agy3p_round_alone_is_matched_and_deleted(kproject, world, now, cwd, agy_store):
    paths = kproject.paths
    begin(paths, world, harness="agy3p")
    round_(paths, world, cwd, mate("c", "claude-opus-5-5-high", "agy3p"))
    agy_session(agy_store, cwd, "claude", "claude-opus-5-5-high", T0 + 2)
    found, = settle_after_end(kproject, world, now)
    assert (found["requests"], found["missing"]) == (1, [])
    assert not (agy_store / "conversations" / "claude.db").exists()


@pytest.mark.parametrize("harness", ["agy", "agy3p"])
def test_a_team_review_conversation_without_a_reported_id_is_found(paths, world, now, agy_store, harness):
    snapshot = str(paths.worktree_root / "snapshot")
    marker = messages.TEAMREVIEW_PROMPT_ID.format(folder="/loop/1")
    agy_session(agy_store, snapshot, "mine", "claude-opus-5-5-high", T0 + 2, marker.encode())
    agy_session(agy_store, snapshot, "other", "claude-opus-5-5-high", T0 + 3)
    conversation = {"harness": harness, "worktree": snapshot, "session_store": str(agy_store), "created_at": T0,
                    "prompt_id": "/loop/1"}
    now[0] = T0 + 100
    count, missing = costs._read_conversation(conversation, None, dropped=False)
    assert (count.sessions, count.requests, missing) == (["mine"], 1, None)
