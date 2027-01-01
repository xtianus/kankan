"""The agent commands of version 0.2 (skills technical §5; workflow technical §7-§9, §13.1): the phase and kind table,
the binding to the task current when a command starts, the code identity check, and each command's effect, run through
the command line as an agent runs them."""
import json
import os
import re
import sys

import pytest

from kankan import auditlog, build, cards, cli, faults, gitutil
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan import activation, agentcmds, blocks, checklists, instances, instancestate, worktrees
from tests.agent_helpers import CODEX, Agents, configure, record_of, write_record
from tests.helpers import bind_project, comments_with, dispatcher_actor, write_settings

STAGES = ("analysis", "impl", "review", "integration")
REVIEW_LIMIT_COMMENT = ("kankan: the review cycle reached its maximum of 4 reports; "
                        "the card goes to integration without further fixes.")


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def card_in(project, fake, stage, name="Card", desc="Card specification."):
    return fake.add_card(project.cfg.lists[stage], name, desc=desc)


def last_in(fake, list_id):
    """The card at the bottom of the list."""
    found = sorted((c for c in fake.state["cards"].values() if c["idList"] == list_id and not c.get("closed")),
                   key=lambda c: c["pos"])
    return found[-1]["id"]


def kankan_comments(fake, card_id):
    return [text for text in fake.card_comments(card_id) if "`kankan:" in text]


# ---------------------------------------------------------------------- the table and the binding (skills T§5.1)

def test_every_command_outside_phase_or_kind_is_usage_error(project, fake, agents):
    """Every command is refused with ``usage_error`` outside its phases and kinds; through the command line the
    refused command changes nothing: no comment, no label, the record as it was."""
    for command in agentcmds.COMMANDS:
        for phase in STAGES:
            for kind in agentcmds.KINDS:
                if command.allows(phase, kind):
                    assert agentcmds.require(command.name, phase, kind) is command
                    continue
                with pytest.raises(KankanError) as caught:
                    agentcmds.require(command.name, phase, kind)
                assert caught.value.status is Status.USAGE_ERROR, (command.name, phase, kind)
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    before = project.refs.read(f"refs/agent-cards/{card['id']}").oid
    comments = len(fake.card_comments(card["id"]))
    for argv in (["changes", "--file", "/tmp/x.md"], ["question"], ["done", "--spec", "aispecs/x_spec_functional.md"],
                 ["done", "--technical", "a", "--spec", "b"], ["done", "--skip-review"]):
        code, envelope = agent.run(*argv)
        assert code == 41 and envelope["status"] == "usage_error", (argv, envelope)
    assert project.refs.read(f"refs/agent-cards/{card['id']}").oid == before
    assert len(fake.card_comments(card["id"])) == comments
    assert agent.signal() is None

    question = card_in(project, fake, "impl", "A question")
    asker = agents.activate(question, "impl", name="impl-codex-1", agent_type=CODEX, kind="question")
    code, envelope = asker.run("ask", "what?")
    assert code == 41 and envelope["status"] == "usage_error"


def test_late_command_of_previous_task_has_no_effect(project, fake, agents):
    """Operations F§10 test 20: a command bound to the instance's earlier task that finishes after the next task began
    changes neither card (``not_owner``)."""
    first = card_in(project, fake, "impl", "First")
    agent = agents.activate(first, "impl")
    agent.env()
    late = agentcmds.context("note")  # started during the first task
    assert activation.release_active(project, agent.lease, first["id"], "test")
    instancestate.update_state(project.paths, agent.instance, lambda state: setattr(state, "task", None))
    second = card_in(project, fake, "impl", "Second")
    agents.activate(second, "impl", name=agent.instance)
    with pytest.raises(KankanError) as caught:
        agentcmds.note(late, "late progress")
    assert caught.value.status is Status.NOT_OWNER
    assert not comments_with(fake, first["id"], "late progress")
    assert not comments_with(fake, second["id"], "late progress")
    code, envelope = agent.run("note", "fresh progress")
    assert code == 0 and comments_with(fake, second["id"], f"{agent.instance}: fresh progress")


def test_session_rotated_and_no_task(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    instancestate.update_state(project.paths, agent.instance, lambda state: setattr(state, "task", None))
    code, envelope = agent.run("note", "x")
    assert code == 10 and envelope["status"] == "no_work"
    agent.lease.session = "another-session"
    code, envelope = agent.run("task")
    assert code == 31 and envelope["status"] == "not_owner"


def test_code_mismatch_refused_first_with_alert(project, fake, agents, monkeypatch):
    """Agents T§11: the command's code differs from the launcher's: ``config_error`` before anything else, alert A5 and
    `Error` with one comment on the held card."""
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    instances.write_proc(project, agent.instance, identity={"code": "0123456789ab", "version": "0.0.1",
                                                            "package": "/elsewhere/kankan"})
    posted = []
    from kankan import alerts
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: posted.append((kind, instance)))
    code, envelope = agent.run("note", "hello")
    assert code == 40 and envelope["status"] == "config_error"
    assert "kankan instance recover" in envelope["message"] and "0.0.1" in envelope["message"]
    assert posted == [("code_mismatch", agent.instance)]
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    assert not comments_with(fake, card["id"], "hello")
    # the same identity: the command runs
    instances.write_proc(project, agent.instance, identity=build.identity())
    assert agent.run("note", "hello")[0] == 0


# ---------------------------------------------------------------------- the hand-over to the launcher's kankan

class Redirected(BaseException):
    """Stands for the replaced process: a BaseException, so that the command line's error handling never catches it."""


@pytest.fixture
def execve(monkeypatch):
    """The calls of ``os.execve``, recorded instead of replacing the process."""
    calls = []

    def record(path, argv, env):
        calls.append((path, argv, env))
        raise Redirected

    monkeypatch.setattr(os, "execve", record)
    return calls


def launcher_package(tmp_path):
    """A package directory of another installation."""
    package = tmp_path / "installed" / "kankan"
    package.mkdir(parents=True, exist_ok=True)
    (package / "__init__.py").write_text("")
    return package


def launched(project, fake, agents, monkeypatch, tmp_path, **changes):
    """An agent of the impl phase whose launcher recorded another package and interpreter, ``changes`` applied."""
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    identity = {**build.identity(), "package": str(launcher_package(tmp_path)), "python": "/installed/bin/python",
                **changes}
    instances.write_proc(project, agent.instance, identity=identity)
    monkeypatch.delenv("KANKAN_OWN_CODE")
    agent.env()
    return agent, card


@pytest.mark.parametrize("argv", [
    ["note", "hello"],
    ["--json", "note", "hello"],
    ["note", "hello", "--json"],
    ["skill", "show", "kankan-review"],
    ["card", "add", "Analysis", "Title", "Description"],
    ["card", "read", "Ab12Cd34"],
    ["card", "edit", "Ab12Cd34", "Description"],
    ["suite", "status"],
    ["suite", "submit", "--", "make", "test"],
])
@pytest.mark.parametrize("code", ["0123456789ab", None], ids=["other-code", "equal-code"])
def test_another_package_hands_the_command_to_the_launcher(project, fake, agents, monkeypatch, tmp_path, execve,
                                                           argv, code):
    """Kankan-path T§2: one replacement, with the recorded interpreter, the arguments as received and the mark."""
    launched(project, fake, agents, monkeypatch, tmp_path, **({"code": code} if code else {}))
    with pytest.raises(Redirected):
        cli.main(argv)
    [(path, command, env)] = execve
    assert path == "/installed/bin/python"
    assert command == ["/installed/bin/python", "-c", build.BOOTSTRAP, *argv]
    assert env == {**os.environ, "KANKAN_OWN_CODE": f"redirected:{build.PACKAGE}"}


def test_the_users_suite_command_never_hands_over(project, fake, agents, monkeypatch, tmp_path, execve):
    """Suite warden T§6: ``kankan suite`` is an agent's only with the instance's variable (or from a partner)."""
    launched(project, fake, agents, monkeypatch, tmp_path, code="0123456789ab")
    monkeypatch.delenv("KANKAN_INSTANCE")
    assert cli.main(["suite", "status"]) == 0
    assert execve == []


def test_the_agent_file_alone_names_the_launcher(project, fake, agents, monkeypatch, tmp_path, execve):
    agent, _ = launched(project, fake, agents, monkeypatch, tmp_path)
    instances.write_proc(project, agent.instance, identity={})
    instances.write_agent_file(project, agent.instance, agent.lease.session, agent.worktree)
    path = instances._worktree_gitdir(agent.worktree) / instances.AGENT_FILE
    data = json.loads(path.read_text())
    assert data["python"] == sys.executable
    path.write_text(json.dumps({**data, "package": str(launcher_package(tmp_path)), "python": "/installed/python"}))
    with pytest.raises(Redirected):
        cli.main(["task"])
    assert [call[0] for call in execve] == ["/installed/python"]


@pytest.mark.parametrize("reason", ["no instance", "no identity", "same package", "no interpreter",
                                    "no package directory", "own code"])
def test_the_command_stays_in_this_copy(project, fake, agents, monkeypatch, tmp_path, execve, reason):
    changes = {"same package": {"package": str(build.PACKAGE)}, "no interpreter": {"python": None},
               "no package directory": {"package": str(tmp_path / "gone" / "kankan")}}.get(reason, {})
    agent, _ = launched(project, fake, agents, monkeypatch, tmp_path, **changes)
    if reason == "no instance":
        monkeypatch.delenv("KANKAN_INSTANCE")
        monkeypatch.chdir(tmp_path)
    elif reason == "no identity":
        instances.write_proc(project, agent.instance, identity={})
    elif reason == "own code":
        monkeypatch.setenv("KANKAN_OWN_CODE", "1")
    unavailable = reason in ("no interpreter", "no package directory")
    # a launcher that recorded no interpreter, or whose package is gone, cannot be started
    assert agentcmds.run_as_launcher("note", ["note", "hello"]) is unavailable
    assert execve == []


@pytest.mark.parametrize("code", ["0123456789ab", None], ids=["other-code", "equal-code"])
@pytest.mark.parametrize("interpreter", ["absent", "not executable"])
def test_an_interpreter_that_cannot_start_leaves_the_refusal(project, fake, agents, monkeypatch, tmp_path,
                                                             interpreter, code):
    """The real ``os.execve`` fails, then ``check_code`` refuses and reports as for an upgrade."""
    python = tmp_path / "python"
    if interpreter == "not executable":
        python.write_text("")
    agent, card = launched(project, fake, agents, monkeypatch, tmp_path, python=str(python),
                           **({"code": code} if code else {}))
    code, envelope = agent.run("note", "hello")
    assert code == 40 and envelope["status"] == "config_error"
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    assert not comments_with(fake, card["id"], "hello")


def test_a_handed_over_command_records_it_and_drops_the_mark(project, fake, agents, monkeypatch, tmp_path, execve):
    """Kankan-path T§3: never a second replacement, the mark gone for child processes, ``command_redirected``."""
    agent, card = launched(project, fake, agents, monkeypatch, tmp_path)
    monkeypatch.setenv("KANKAN_OWN_CODE", "redirected:/called/kankan")
    agent.ok("note", "hello")
    assert execve == [] and "KANKAN_OWN_CODE" not in os.environ
    [entry] = [e for e in auditlog.read(project.paths) if e["event"] == "command_redirected"]
    assert (entry["instance"], entry["command"], entry["package"], entry["called"]) == \
        (agent.instance, "note", str(build.PACKAGE), "/called/kankan")
    assert comments_with(fake, card["id"], "hello")


def test_own_code_runs_an_agent_command_of_equal_code(project, fake, agents, monkeypatch, tmp_path, execve):
    agent, card = launched(project, fake, agents, monkeypatch, tmp_path)
    monkeypatch.setenv("KANKAN_OWN_CODE", "1")
    agent.ok("note", "hello")
    assert execve == [] and comments_with(fake, card["id"], "hello")


def test_a_partner_is_refused_before_the_hand_over(project, fake, agents, monkeypatch, tmp_path, execve):
    agent, _ = launched(project, fake, agents, monkeypatch, tmp_path)
    monkeypatch.setenv("KANKAN_PARTNER", f"{agent.instance}/task/1")
    code, envelope = agent.run("note", "hello")
    assert code == 31 and envelope["status"] == "not_owner" and execve == []


def test_other_commands_never_hand_over(project, fake, agents, monkeypatch, tmp_path, execve):
    launched(project, fake, agents, monkeypatch, tmp_path)
    cli.main(["status", "--json"])
    assert execve == []


# ---------------------------------------------------------------------- note, ask, fail, yield

def test_note_ask_fail(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    agent.ok("note", "progress")
    agent.ok("note", "progress")  # the same note of the task is posted once
    assert len(comments_with(fake, card["id"], f"{agent.instance}: progress")) == 1
    assert agent.run("note", "   ")[1]["status"] == "needs_action"
    assert agent.run("note", "x" * 16001)[1]["status"] == "needs_action"

    agent.ok("ask", "Which database?")
    assert project.cfg.labels["answer_needed"] in fake.state["cards"][card["id"]]["idLabels"]
    asked = comments_with(fake, card["id"], "asks: Which database?")
    assert len(asked) == 1 and "Prompt cache " in asked[0]
    assert asked[0].count("@boardowner") == 1
    state = agent.state()
    assert state.signal["kind"] == "waiting" and state.cause(card["id"], project.cfg.labels["answer_needed"]) == "ask"
    assert state.comment_cursor[card["id"]]

    agent.ok("fail", "The tests cannot run")
    assert project.cfg.labels["error"] in fake.state["cards"][card["id"]]["idLabels"]
    assert agent.state().cause(card["id"], project.cfg.labels["error"]) == "fail"
    failed = comments_with(fake, card["id"], "needs help: The tests cannot run")
    assert len(failed) == 1 and "@boardowner" in failed[0]


def test_commands_refused_on_hold_or_moved_change_nothing(project, fake, agents):
    """Review focus 2: a user acting during a step wins: on `HOLD` (``on_hold``) and after a move (``ineligible``)
    a command posts nothing; ``yield`` still releases the card where the user put it. ``note`` is exempt like
    ``yield`` (background-work T§3a): the holder reports half-done work before it yields, and not after."""
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    agent.commit("work.txt", "work")
    fake.user_label(card["id"], project.cfg.labels["hold"])
    agent.ok("note", "stopped the purge half done")
    assert agent.run("done")[1]["status"] == "on_hold"
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    fake.user_move(card["id"], project.cfg.lists["analysis"])
    assert agent.run("ask", "moved?")[1]["status"] == "ineligible"
    assert agent.run("done")[1]["status"] == "ineligible"
    agent.ok("note", "after the move")
    assert not comments_with(fake, card["id"], "moved?")
    assert len(comments_with(fake, card["id"], f"{agent.instance}: stopped the purge half done")) == 1
    assert len(comments_with(fake, card["id"], f"{agent.instance}: after the move")) == 1
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    instancestate.update_state(project.paths, agent.instance,
                               lambda state: setattr(state, "suspend_requested", {"reason": "moved"}))
    data = agent.ok("yield")
    assert data["cause"] == "user_move" and agent.signal() == "released"
    record = record_of(project, card["id"])
    assert record.holder is None and record.cause == "user_move"
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]  # never moved back
    assert worktrees.current_branch(agent.worktree) is None
    assert agent.run("note", "after the release")[1]["status"] == "not_owner"
    assert not comments_with(fake, card["id"], "after the release")


def test_yield_needs_clean_worktree_and_is_recognized_when_repeated(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    fake.user_label(card["id"], project.cfg.labels["hold"])
    (agent.worktree / "wip.txt").write_text("uncommitted")
    code, envelope = agent.run("yield")
    assert envelope["status"] == "needs_action" and "wip.txt" in envelope["message"], envelope
    assert record_of(project, card["id"]).holder == agent.instance
    (agent.worktree / "wip.txt").unlink()
    agent.ok("yield")
    record = record_of(project, card["id"])
    assert record.holder is None and record.cause == "hold" and fake.card_list(card["id"]) == project.cfg.lists["impl"]
    # repeated after an ambiguous failure (the task not yet ended by the launcher): recognized, success, with the
    # first run's cause even though `HOLD` is gone meanwhile
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    assert agent.state().task["command"]["cause"] == "hold"
    assert agent.ok("yield")["cause"] == "hold"
    assert agent.run("note", "after")[1]["status"] == "not_owner"


# ---------------------------------------------------------------------- yield without a suspension (agent-stops F§2)

NOT_SUSPENDED = ("this card is not suspended (no `HOLD`, no move by the user, no request from kankan), so it cannot be "
                 "given back. Unfinished work is no reason to stop: go on with the task until it is finished. ")
ASK_FAIL = "If you need an answer from the user, run `kankan ask`. If something prevents you from going on, run "


def untouched(project, fake, agent, card_id):
    """All a refused ``yield`` must leave as it was: the card, its record, the worktree and the task."""
    card, state = fake.state["cards"][card_id], agent.state()
    return (card["idList"], list(card["idLabels"]), card["closed"], card["name"], card["desc"],
            list(fake.card_comments(card_id)), project.refs.read(f"refs/agent-cards/{card_id}").oid,
            worktrees.current_branch(agent.worktree), worktrees.dirty_files(agent.worktree), state.task,
            state.task_activity, state.signal)


def refused(project, fake, agent, card_id, way_out):
    """``yield`` is refused with the message of F§2 ending with ``way_out``, changes nothing and is logged."""
    before = untouched(project, fake, agent, card_id)
    logged = len([e for e in auditlog.read(project.paths) if e["event"] == "yield_refused"])
    code, envelope = agent.run("yield")
    assert code == 14 and envelope["status"] == "needs_action", envelope
    assert envelope["message"] == NOT_SUSPENDED + way_out
    assert untouched(project, fake, agent, card_id) == before
    entries = [e for e in auditlog.read(project.paths) if e["event"] == "yield_refused"]
    assert len(entries) == logged + 1
    assert (entries[-1]["instance"], entries[-1]["card"], entries[-1]["task"]) \
        == (agent.instance, card_id, before[9]["id"])
    return entries[-1]


def test_agent_stops_1_reviewer_without_suspension_keeps_the_card(project, fake, agents):
    card = card_in(project, fake, "review")
    agent = agents.activate(card, "review")
    entry = refused(project, fake, agent, card["id"], ASK_FAIL + "`kankan block` or `kankan fail`.")
    assert (entry["phase"], entry["kind"]) == ("review", "task")
    assert record_of(project, card["id"]).holder == agent.instance


def test_agent_stops_1_the_refusal_goes_before_the_clean_worktree_check(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    (agent.worktree / "wip.txt").write_text("uncommitted")
    refused(project, fake, agent, card["id"], ASK_FAIL + "`kankan block` or `kankan fail`.")
    assert (agent.worktree / "wip.txt").read_text() == "uncommitted"


@pytest.mark.parametrize("stage,kind,way_out", [
    ("analysis", "task", ASK_FAIL + "`kankan fail`."),
    ("impl", "task", ASK_FAIL + "`kankan block` or `kankan fail`."),
    ("integration", "task", "If something prevents you from going on, run `kankan block` or `kankan fail`."),
    ("impl", "question", "If something prevents you from going on, run `kankan fail`."),
], ids=["analyst", "implementer", "integrator", "question"])
def test_agent_stops_2_every_agent_gets_the_way_out_of_its_phase(project, fake, agents, stage, kind, way_out):
    card = card_in(project, fake, stage)
    agent = agents.activate(card, stage, kind=kind)
    refused(project, fake, agent, card["id"], way_out)


@pytest.mark.parametrize("stage,act,cause", [
    ("impl", "hold", "hold"), ("impl", "move", "user_move"), ("impl", "archive", "user_move"),
    ("impl", "delete", "user_move"), ("analysis", "question", "question"),
])
def test_agent_stops_4_the_users_action_lets_the_card_be_given_back(project, fake, agents, stage, act, cause):
    """Accepted from a live read of the card, before any request from kankan reached the agent."""
    card = card_in(project, fake, stage)
    agent = agents.activate(card, stage)
    if act in ("hold", "question"):
        fake.user_label(card["id"], project.cfg.labels[act])
    elif act == "move":
        fake.user_move(card["id"], project.cfg.lists["analysis"])
    elif act == "archive":
        fake.user_archive(card["id"])
    else:
        fake.user_delete(card["id"])
    assert agent.state().task.get("suspend_cause") is None and agent.state().suspend_requested is None
    assert agent.ok("yield")["cause"] == cause
    record = record_of(project, card["id"])
    assert record.holder is None and record.cause == cause and agent.signal() == "released"


def test_agent_stops_4_the_question_label_suspends_only_an_analysis_task(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    fake.user_label(card["id"], project.cfg.labels["question"])
    refused(project, fake, agent, card["id"], ASK_FAIL + "`kankan block` or `kankan fail`.")


def test_agent_stops_5_a_delivered_request_outlives_hold_but_not_the_task(project, fake, agents):
    """kankan asked for the card, then `HOLD` was removed: accepted. The same agent taking the card again cannot give it
    back."""
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    instancestate.update_state(project.paths, agent.instance,
                               lambda state: state.task.__setitem__("suspend_cause", "hold"))
    assert agent.ok("yield")["cause"] == "hold"
    assert record_of(project, card["id"]).cause == "hold"

    def end(state):  # as the launcher ends the released task
        state.task = state.signal = None
    instancestate.update_state(project.paths, agent.instance, end)
    again = agents.activate(card, "impl", name=agent.instance)
    refused(project, fake, again, card["id"], ASK_FAIL + "`kankan block` or `kankan fail`.")


def test_agent_stops_5_hold_removed_before_the_request_is_refused_and_the_request_dropped(project, fake, agents):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    task_id = agent.state().task["id"]
    instancestate.update_state(project.paths, agent.instance,
                               lambda s: setattr(s, "suspend_requested", {"task_id": task_id, "reason": "hold"}))
    refused(project, fake, agent, card["id"], ASK_FAIL + "`kankan block` or `kankan fail`.")
    assert agent.state().suspend_requested is None
    assert agent.ok("task")["kind"] == "task"  # no longer `hold_wip`


# ---------------------------------------------------------------------- analysis (workflow T§7)

def tick_options(project, card_id, *items):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklists.WORKFLOW,
                            [(item, True) for item in items])


def user_tick(project, fake, card_id, item):
    found = checklists.find(project.trello.card(card_id), checklists.USER_COMMANDS, item)
    assert found is not None, item
    fake.user_tick_check_item(card_id, found.id)


def item_state(project, card_id, checklist, item):
    found = checklists.find(project.trello.card(card_id), checklist, item)
    return None if found is None else found.state


def kankan_attachments(fake, card_id, name):
    return [att for att in fake.state["cards"][card_id]["attachments"]
            if att["name"] == name and att["idMember"] == fake.me["id"]]


def test_kankan_question_routes_and_deletes_empty_branch(project, fake, agents):
    """Workflow F§15 test 1 (the classification): `kankan question` labels the card `question`, adds `Question done`
    unticked, deletes the empty card branch and moves the card to the bottom of `Implementation`, releasing the
    analyst; a card branch with a commit is kept."""
    card_in(project, fake, "impl", "Already in Implementation")
    card = card_in(project, fake, "analysis", "Why is the sky blue?")
    agent = agents.activate(card, "analysis")
    branch = record_of(project, card["id"]).branch
    assert gitutil.rev(project.paths.repo, f"refs/heads/{branch}")
    data = agent.ok("question")
    assert data["branch_deleted"] is True and agent.signal() == "done"
    record = record_of(project, card["id"])
    assert record.kind == "question" and record.stage == "impl" and record.holder is None and record.branch is None
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert last_in(fake, project.cfg.lists["impl"]) == card["id"]  # the bottom
    assert project.cfg.labels["question"] in fake.state["cards"][card["id"]]["idLabels"]
    assert item_state(project, card["id"], checklists.USER_COMMANDS, checklists.QUESTION_DONE) == "incomplete"
    assert gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None
    assert worktrees.current_branch(agent.worktree) is None

    kept = card_in(project, fake, "analysis", "Another")
    analyst = agents.activate(kept, "analysis", name="analysis-codex-1", agent_type=CODEX)
    analyst.commit("notes.md", "notes")
    assert analyst.ok("question")["branch_deleted"] is False
    assert record_of(project, kept["id"]).branch and gitutil.rev(project.paths.repo,
                                                                 f"refs/heads/{record_of(project, kept['id']).branch}")


def test_uncommitted_spec_refused(project, fake, agents):
    """Skills F§9 test 8: a functional specification that is not committed is refused (``needs_action``) and the
    card does not change."""
    card = card_in(project, fake, "analysis")
    agent = agents.activate(card, "analysis")
    before = project.refs.read(f"refs/agent-cards/{card['id']}").oid
    path = "aispecs/topic_spec_functional.md"
    (agent.worktree / "aispecs").mkdir()
    (agent.worktree / path).write_text("draft")
    code, envelope = agent.run("done", "--spec", path)
    assert code == 14 and "commit" in envelope["message"]
    agent.commit(path, "draft")
    (agent.worktree / path).write_text("edited after the commit")
    assert agent.run("done", "--spec", path)[1]["status"] == "needs_action"
    assert agent.run("done", "--spec", "aispecs/topic_functional.md")[1]["status"] == "needs_action"  # its name
    assert project.refs.read(f"refs/agent-cards/{card['id']}").oid == before
    assert fake.state["cards"][card["id"]]["attachments"] == []
    assert checklists.find(project.trello.card(card["id"]), checklists.USER_COMMANDS, "Functional spec accepted") is None
    assert agent.signal() is None


def test_analysis_done_forms_through_cli(project, fake, agents):
    """Workflow F§15 tests 3-5: each file attached when handed over, its approval item added unticked in `User
    Commands` (no `Workflow` checklist), the analyst waiting; a revision replaces kankan's attachment and keeps a
    person's of the same name; an approval ticked before the hand-over lets the analyst go on at once; the last
    approval completes the analysis: summary, bottom of `Implementation`, analyst released."""
    card_in(project, fake, "impl", "Already in Implementation")
    card = card_in(project, fake, "analysis", "A task")
    agent = agents.activate(card, "analysis")
    spec, technical, plan = "aispecs/topic_spec_functional.md", "aispecs/topic_spec_technical.md", "aiplans/topic_plan.md"
    agent.commit(spec, "functional v1")
    assert agent.run("done", "--technical", technical)[1]["status"] == "needs_action"  # functional comes first
    data = agent.ok("done", "--spec", spec)
    assert data["signal"] == "waiting" and agent.signal() == "waiting"
    record = record_of(project, card["id"])
    assert record.analysis["step"] == "approve_functional" and record.analysis["approval_requested_at"]
    assert item_state(project, card["id"], checklists.USER_COMMANDS, "Functional spec accepted") == "incomplete"
    assert checklists.items(project.trello.card(card["id"]), checklists.WORKFLOW) == []
    attached = kankan_attachments(fake, card["id"], "topic_spec_functional.md")
    assert len(attached) == 1 and fake.contents[attached[0]["id"]][0] == b"functional v1"
    request = comments_with(fake, card["id"], "Functional spec accepted")
    assert len(request) == 1 and "Prompt cache " in request[0]

    # a person attaches a file of the same name; the analyst revises: kankan's attachment replaced, the person's kept
    fake.upload(card["id"], "topic_spec_functional.md", b"the user's copy")
    agent.commit(spec, "functional v2")
    assert agent.ok("done", "--spec", spec)["signal"] == "waiting"
    attached = kankan_attachments(fake, card["id"], "topic_spec_functional.md")
    assert len(attached) == 1 and fake.contents[attached[0]["id"]][0] == b"functional v2"
    assert len([a for a in fake.state["cards"][card["id"]]["attachments"]
                if a["name"] == "topic_spec_functional.md"]) == 2
    assert len(comments_with(fake, card["id"], "Functional spec accepted")) == 2  # a fresh request per version

    # ticked: the analyst's next hand-over (as the launcher's prompt makes it go on) moves to the technical file
    user_tick(project, fake, card["id"], "Functional spec accepted")
    assert agent.ok("done", "--spec", spec)["signal"] == "continue"
    assert record_of(project, card["id"]).analysis["step"] == "technical"
    agent.commit(technical, "technical")
    assert agent.ok("done", "--technical", technical)["signal"] == "waiting"
    assert item_state(project, card["id"], checklists.USER_COMMANDS, "Technical spec accepted") == "incomplete"
    # workflow F§15 test 4 for the plan: its approval ticked by hand before the plan is attached
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.USER_COMMANDS,
                            [("Implementation plan accepted", True)])
    user_tick(project, fake, card["id"], "Technical spec accepted")
    assert agent.ok("done", "--technical", technical)["signal"] == "continue"
    agent.commit(plan, "# Plan\n\n## Affected files\n\n- src/a.py\n")
    data = agent.ok("done", "--plan", plan)
    assert data["signal"] == "done" and agent.signal() == "done"
    record = record_of(project, card["id"])
    assert record.stage == "impl" and record.holder is None and record.analysis["step"] == "complete"
    assert set(record.analysis["files"]) == {"functional", "technical", "plan"}
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert last_in(fake, project.cfg.lists["impl"]) == card["id"]  # the bottom
    summary = comments_with(fake, card["id"], "analysis complete")
    assert len(summary) == 1 and "`src/a.py`" in summary[0]
    assert worktrees.current_branch(agent.worktree) is None


def test_analysis_skips_and_automatic_approvals(project, fake, agents):
    """Workflow F§15 tests 40, 41, 45: every file skipped, the analyst classifies with a bare `done`; an automatically
    approved functional specification is attached without waiting; the technical file and the plan, both approved
    automatically, are handed over together and complete the analysis."""
    skipped = card_in(project, fake, "analysis", "Skip all")
    tick_options(project, skipped["id"], "skip functional specification", "skip technical specification",
                 "skip implementation plan")
    agent = agents.activate(skipped, "analysis")
    assert agent.ok("done")["signal"] == "done"
    assert fake.card_list(skipped["id"]) == project.cfg.lists["impl"]
    assert fake.state["cards"][skipped["id"]]["attachments"] == []

    auto = card_in(project, fake, "analysis", "Auto functional")
    tick_options(project, auto["id"], "automatically approve functional specifications")
    analyst = agents.activate(auto, "analysis", name="analysis-codex-1", agent_type=CODEX)
    analyst.commit("aispecs/auto_spec_functional.md", "functional")
    assert analyst.ok("done", "--spec", "aispecs/auto_spec_functional.md")["signal"] == "continue"
    assert record_of(project, auto["id"]).analysis["step"] == "technical"
    assert checklists.find(project.trello.card(auto["id"]), checklists.USER_COMMANDS, "Functional spec accepted") is None
    analyst.commit("aispecs/auto_spec_technical.md", "technical")
    assert analyst.run("done", "--technical", "aispecs/auto_spec_technical.md", "--plan", "aiplans/auto_plan.md"
                       )[1]["status"] == "needs_action"  # the technical file needs its approval

    pair = card_in(project, fake, "analysis", "Pair")
    tick_options(project, pair["id"], "skip functional specification", "automatically approve technical specification",
                 "automatically approve implementation plan in analysis")
    third = agents.activate(pair, "analysis", name="analysis-claude-2")
    third.commit("aispecs/pair_spec_technical.md", "technical")
    third.commit("aiplans/pair_plan.md", "plan")
    data = third.ok("done", "--technical", "aispecs/pair_spec_technical.md", "--plan", "aiplans/pair_plan.md")
    assert data["signal"] == "done" and fake.card_list(pair["id"]) == project.cfg.lists["impl"]
    assert kankan_attachments(fake, pair["id"], "pair_spec_technical.md")
    assert kankan_attachments(fake, pair["id"], "pair_plan.md")


def test_dependent_card_analysed_then_waits(project, fake, agents):
    """Workflow F§15 test 17: the dependent card gets its files, then waits in `Analysis` (step ``complete``) with the
    analyst idle; once the other card is in a user list the dispatcher moves it to `Implementation`, where the implementer
    revises the plan before implementing."""
    from kankan.boardreader import LIVE
    from kankan import cards, unheld, workflow
    from tests.helpers import dispatcher_actor
    other = card_in(project, fake, "impl", "The dependency")
    card = card_in(project, fake, "analysis", "Dependent")
    fake.add_attachment(card["id"], f"https://trello.com/c/{other['shortLink']}/1-the-dependency")
    tick_options(project, card["id"], "skip functional specification", "skip technical specification",
                 "automatically approve implementation plan in analysis")
    agent = agents.activate(card, "analysis")
    agent.commit("aiplans/dep_plan.md", "# Plan\n")
    assert agent.ok("done", "--plan", "aiplans/dep_plan.md")["signal"] == "done"
    record = record_of(project, card["id"])
    assert record.stage == "analysis" and record.holder is None and record.analysis["step"] == "complete"
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    assert worktrees.current_branch(agent.worktree) is None

    def cycle():
        records, _ = workflow.parse_records(cards.parse_records(project))
        return unheld.Unheld(project, dispatcher_actor(project), project.board.snapshot(LIVE), records).run()
    cycle()
    assert fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    card_in(project, fake, "impl", "Already in Implementation")
    released = fake.add_list(project.cfg.board_id, "Released")
    fake.user_move(other["id"], released["id"])
    fake.user_label(card["id"], project.cfg.labels["hold"])
    assert (card["id"], "completion_moved") in cycle()
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert last_in(fake, project.cfg.lists["impl"]) == card["id"]  # the bottom
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    implementer = agents.activate(card, "impl", name="impl-codex-1", agent_type=CODEX)
    assert implementer.ok("task")["step"] == "check_plan"
    assert implementer.run("done")[1]["status"] == "needs_action"


def planned_card(project, fake, agents, title, path, *options):
    card = card_in(project, fake, "analysis", title)
    tick_options(project, card["id"], "skip functional specification", "skip technical specification",
                 "automatically approve implementation plan in analysis", *options)
    analyst = agents.activate(card, "analysis")
    analyst.commit(path, "# Plan\n")
    analyst.ok("done", "--plan", path)
    return card


def test_revised_plan_waits_and_a_revision_replaces_the_attachment(project, fake, agents):
    plan = "aiplans/p_plan.md"
    card = planned_card(project, fake, agents, "Revise the plan", plan)
    implementer = agents.activate(card, "impl")
    assert implementer.ok("done", "--plan", plan)["signal"] == "waiting"
    old, = kankan_attachments(fake, card["id"], "p_plan.md")

    request = fake.user_comment(card["id"], "Please revise the plan to use the current API.")
    inputs = implementer.ok("task")["comments"]
    [revision] = [comment for comment in inputs if comment["id"] == request["id"]]
    assert revision["role"] == "user" and revision["text"] == request["data"]["text"]
    implementer.commit(plan, "# Revised plan\n")
    assert implementer.ok("done", "--plan", plan)["signal"] == "waiting"
    revised, = kankan_attachments(fake, card["id"], "p_plan.md")
    assert revised["id"] != old["id"]
    assert fake.contents[revised["id"]][0] == b"# Revised plan\n"
    assert implementer.ok("task")["step"] == "approve_revised_plan"
    user_tick(project, fake, card["id"], "Revised plan accepted")
    assert implementer.ok("done", "--plan", plan)["signal"] == "continue"
    assert implementer.ok("task")["step"] == "implement"


def test_implementer_auto_approves_the_checked_plan(project, fake, agents):
    plan = "aiplans/p_plan.md"
    card = planned_card(project, fake, agents, "Approve the checked plan", plan,
                        "automatically approve implementation plan in implementation")
    implementer = agents.activate(card, "impl")
    assert implementer.ok("task")["step"] == "check_plan"
    implementer.commit(plan, "# Checked plan\n")
    assert implementer.ok("done", "--plan", plan)["signal"] == "continue"
    assert implementer.ok("task")["step"] == "implement"
    assert item_state(project, card["id"], checklists.USER_COMMANDS, "Revised plan accepted") is None

    implementer.commit("src/a.py", "change")
    assert implementer.ok("done")["stage"] == "review"


def test_revised_plan_preticked_continues(project, fake, agents):
    """Workflow T§8.2: the checked plan replaces the plan's attachment; with `Revised plan accepted` already ticked
    the implementer goes on (``continue``, step ``implement``); otherwise the request says whether the plan changed and
    the implementer waits."""
    def planned(name):
        card = card_in(project, fake, "analysis", name)
        tick_options(project, card["id"], "skip functional specification", "skip technical specification",
                     "automatically approve implementation plan in analysis")
        analyst = agents.activate(card, "analysis", name=f"analysis-claude-{name}")
        analyst.commit("aiplans/p_plan.md", "# Plan\n")
        analyst.ok("done", "--plan", "aiplans/p_plan.md")
        return card
    first = planned("1")
    checklists.ensure_items(project.board, project.trello.card(first["id"]), checklists.USER_COMMANDS,
                            [("Revised plan accepted", True)])
    agent = agents.activate(first, "impl")
    assert agent.ok("task")["step"] == "check_plan"
    agent.commit("aiplans/p_plan.md", "# Plan\n\nrevised\n")
    assert agent.ok("done", "--plan", "aiplans/p_plan.md")["signal"] == "continue"
    record = record_of(project, first["id"])
    assert record.plan["revised"] is True and record.plan["revised_approved"] is True
    assert agent.ok("task")["step"] == "implement"
    attached = kankan_attachments(fake, first["id"], "p_plan.md")
    assert len(attached) == 1 and fake.contents[attached[0]["id"]][0] == b"# Plan\n\nrevised\n"
    # review finding 1: at `implement` the plan is approved: another `done --plan` is refused and changes nothing
    agent.commit("aiplans/p_plan.md", "# Plan\n\nchanged after the approval\n")
    before = project.refs.read(f"refs/agent-cards/{first['id']}").oid
    code, envelope = agent.run("done", "--plan", "aiplans/p_plan.md")
    assert envelope["status"] == "needs_action" and "already approved" in envelope["message"]
    assert project.refs.read(f"refs/agent-cards/{first['id']}").oid == before
    attached = kankan_attachments(fake, first["id"], "p_plan.md")
    assert len(attached) == 1 and fake.contents[attached[0]["id"]][0] == b"# Plan\n\nrevised\n"

    second = planned("2")
    waiting = agents.activate(second, "impl", name="impl-codex-1", agent_type=CODEX)
    assert waiting.ok("done", "--plan", "aiplans/p_plan.md")["signal"] == "waiting"
    assert waiting.ok("task")["step"] == "approve_revised_plan"
    assert len(comments_with(fake, second["id"], "left it unchanged")) == 1
    assert item_state(project, second["id"], checklists.USER_COMMANDS, "Revised plan accepted") == "incomplete"
    waiting.commit("src/a.py", "code")
    assert waiting.run("done")[1]["status"] == "needs_action"  # no implementation before the approval


# ---------------------------------------------------------------------- implementation, review, block (WT§8, §9, §13.1)

def test_implementation_done_destinations(project, fake, agents):
    """Workflow T§8.3: a clean worktree and a commit beyond the integration branch; the card to the bottom of `Review`,
    or of `Integration` with `skip review phase`; ``--skip-review`` only on a merge request, ticking the item."""
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    assert agent.run("done")[1]["status"] == "needs_action"  # no commit
    agent.commit("src/a.py", "a")
    (agent.worktree / "stray.txt").write_text("x")
    assert agent.run("done")[1]["status"] == "needs_action"  # not clean
    (agent.worktree / "stray.txt").unlink()
    code, envelope = agent.run("done", "--skip-review")
    assert code == 41  # a task card
    data = agent.ok("done")
    assert data["stage"] == "review" and agent.signal() == "done"
    record = record_of(project, card["id"])
    assert record.stage == "review" and record.holder is None and fake.card_list(card["id"]) == project.cfg.lists["review"]
    assert len(comments_with(fake, card["id"], "finished implementing")) == 1

    skipping = card_in(project, fake, "impl", "Skips review")
    tick_options(project, skipping["id"], "skip review phase")
    second = agents.activate(skipping, "impl", name="impl-codex-1", agent_type=CODEX)
    second.commit("src/b.py", "b")
    assert second.ok("done")["stage"] == "integration"

    request = card_in(project, fake, "impl", "Merge branch x into kankan-agents")
    checklists.ensure_items(project.board, project.trello.card(request["id"]), checklists.WORKFLOW,
                            [("skip review phase", False)])
    mr_branch = worktrees.prepare_branch(project.paths.repo, request["shortLink"], "kankan-agents")
    third = agents.activate(request, "impl", name="impl-claude-2", kind="merge_request", branch=mr_branch,
                            integration_branch="kankan-agents",
                            merge_request={"source": "x", "commit": "c" * 40, "target": "kankan-agents"})
    third.commit("src/c.py", "c")
    assert third.ok("done", "--skip-review")["stage"] == "integration"
    assert item_state(project, request["id"], checklists.WORKFLOW, "skip review phase") == "complete"


def test_workflow_default_skips_review_for_a_card_without_workflow(project, fake, agents):
    """Workflow F§4.3 "Defaults", F§15 test 37: with `skip review phase` set to yes in the workflow defaults, a card
    without the `Workflow` checklist goes from `Implementation` to `Integration`; its own unticked item wins."""
    write_settings(project.paths.repo, {"workflow.skip-review-phase": True})
    card = card_in(project, fake, "impl", "No checklist")
    agent = agents.activate(card, "impl")
    agent.commit("src/a.py", "a")
    assert agent.ok("done")["stage"] == "integration"
    assert fake.card_list(card["id"]) == project.cfg.lists["integration"]
    own = card_in(project, fake, "impl", "Unticked by the user")
    checklists.ensure_items(project.board, project.trello.card(own["id"]), checklists.WORKFLOW,
                            [("skip review phase", False)])
    second = agents.activate(own, "impl", name="impl-codex-1", agent_type=CODEX)
    second.commit("src/b.py", "b")
    assert second.ok("done")["stage"] == "review"


def test_revised_plan_is_awaited_once_and_never_without_a_plan(project, fake, agents, tmp_path):
    """Workflow F§6.5, F§15 test 45: after `Revised plan accepted`, a card sent back by review is implemented again
    without a second wait; a card that skipped the plan never waits for it."""
    plan = "aiplans/p_plan.md"
    card = planned_card(project, fake, agents, "Reviewed twice", plan)
    implementer = agents.activate(card, "impl")
    assert implementer.ok("done", "--plan", plan)["signal"] == "waiting"
    user_tick(project, fake, card["id"], "Revised plan accepted")
    assert implementer.ok("done", "--plan", plan)["signal"] == "continue"
    implementer.commit("src/a.py", "a")
    assert implementer.ok("done")["stage"] == "review"
    reviewer = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
    report = tmp_path / "report.md"
    report.write_text("Fix the edge case.\n")
    assert reviewer.ok("changes", "--file", str(report))["stage"] == "impl"
    again = agents.activate(card, "impl", name="impl-claude-2")
    assert again.ok("task")["step"] == "implement"
    again.commit("src/a.py", "a, fixed")
    assert again.ok("done")["stage"] == "review"
    assert len(comments_with(fake, card["id"], "Revised plan accepted")) == 1  # one request in all

    no_plan = card_in(project, fake, "analysis", "No plan")
    tick_options(project, no_plan["id"], "skip implementation plan", "skip technical specification",
                 "automatically approve functional specifications")
    analyst = agents.activate(no_plan, "analysis", name="analysis-codex-1", agent_type=CODEX)
    analyst.commit("aispecs/np_spec_functional.md", "spec")
    assert analyst.ok("done", "--spec", "aispecs/np_spec_functional.md")["signal"] == "done"
    implementer = agents.activate(no_plan, "impl", name="impl-codex-1", agent_type=CODEX)
    assert implementer.ok("task").get("step") is None  # no plan: no plan step
    implementer.commit("src/b.py", "b")
    assert implementer.ok("done")["stage"] == "review"
    assert item_state(project, no_plan["id"], checklists.USER_COMMANDS, "Revised plan accepted") is None


def test_a_second_card_revising_a_topic_overwrites_its_files(project, fake, agents):
    """Workflow F§6.3, F§15 test 5: the files of a topic already on the integration branch are revised in place by a
    later card, whose card gets attachments of the same names with the new content."""
    spec = "aispecs/login-pause_spec_functional.md"
    where = project.paths.worktree_root / "earlier-card"
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(where), "kankan-agents"])
    (where / "aispecs").mkdir(exist_ok=True)
    (where / spec).write_text("first version\n")
    gitutil.out(where, ["add", spec])
    gitutil.out(where, ["commit", "-q", "-m", "an earlier card's specification"])
    gitutil.out(project.paths.repo, ["worktree", "remove", str(where)])
    card = card_in(project, fake, "analysis", "Revise login pause")
    agent = agents.activate(card, "analysis")
    assert (agent.worktree / spec).read_text() == "first version\n"
    agent.commit(spec, "second version\n")
    assert agent.ok("done", "--spec", spec)["signal"] == "waiting"
    attached, = kankan_attachments(fake, card["id"], "login-pause_spec_functional.md")
    assert fake.contents[attached["id"]][0] == b"second version\n"
    assert [p.name for p in (agent.worktree / "aispecs").iterdir()] == ["login-pause_spec_functional.md"]


def test_analyst_handover_leaves_the_workflow_checklist_alone(project, fake, agents):
    """Workflow F§4.3, F§15 test 36: on a normalized card the analyst's handover adds `Functional spec accepted` to
    `User Commands` and leaves `Workflow` with its items and ticks."""
    card = card_in(project, fake, "analysis", "Normalized earlier")
    workflow = [(item, item == "skip review phase") for item in checklists.WORKFLOW_ITEMS]
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.WORKFLOW, workflow)

    def workflow_items():
        return [(item.name, item.state == "complete")
                for item in checklists.items(project.trello.card(card["id"]), checklists.WORKFLOW)]
    before = workflow_items()
    agent = agents.activate(card, "analysis")
    agent.commit("aispecs/w_spec_functional.md", "spec")
    assert agent.ok("done", "--spec", "aispecs/w_spec_functional.md")["signal"] == "waiting"
    assert item_state(project, card["id"], checklists.USER_COMMANDS, "Functional spec accepted") == "incomplete"
    assert workflow_items() == before


def test_merge_request_with_edits_goes_to_review_unless_skip_review_is_ticked(project, fake, agents):
    """Workflow F§9.6, F§15 tests 25 and 39: a merge request whose implementer resolved conflicts or edited declares it
    done as usual: to `Review` with `skip review phase` unticked, to `Integration` with it ticked."""
    for n, (ticked, stage) in enumerate(((False, "review"), (True, "integration")), start=1):
        request = card_in(project, fake, "impl", f"Merge branch x{n} into kankan-agents")
        checklists.ensure_items(project.board, project.trello.card(request["id"]), checklists.WORKFLOW,
                                [("skip review phase", ticked)])
        branch = worktrees.prepare_branch(project.paths.repo, request["shortLink"], "kankan-agents")
        agent = agents.activate(request, "impl", name=f"impl-claude-{n}", kind="merge_request", branch=branch,
                                integration_branch="kankan-agents",
                                merge_request={"source": f"x{n}", "commit": "c" * 40, "target": "kankan-agents"})
        agent.commit("src/resolved.py", "conflict resolved")
        assert agent.ok("done")["stage"] == stage
        assert fake.card_list(request["id"]) == project.cfg.lists[stage]
        assert item_state(project, request["id"], checklists.WORKFLOW, "skip review phase") \
            == ("complete" if ticked else "incomplete")


def overflow_labels(fake, card_id):
    """The colours of the card's `Review overflow` labels."""
    labels = fake.state["labels"]
    return [labels[label]["color"] for label in fake.state["cards"][card_id]["idLabels"]
            if label in labels and labels[label]["name"] == "Review overflow"]


def test_review_overflow_label_is_adopted_added_once_and_kept(project, fake):
    """Workflow T§4.2: `Review overflow` is found by exact name whatever its colour, else created red; adding it twice
    adds it once; kankan's `Done` cleanup leaves it."""
    from kankan import labels
    existing = fake.add_label(project.cfg.board_id, "Review overflow", "blue")
    card = card_in(project, fake, "review")
    labels.add_review_overflow(project, card["id"])
    labels.add_review_overflow(project, card["id"])
    assert fake.state["cards"][card["id"]]["idLabels"] == [existing["id"]]
    assert [label["name"] for label in fake.state["labels"].values()].count("Review overflow") == 1
    labels.clear_kankan_labels(project, project.board.card(card["id"], LIVE))
    assert existing["id"] in fake.state["cards"][card["id"]]["idLabels"]


@pytest.mark.parametrize("previous_reports, clean_final_review", [(0, False), (3, False), (0, True)],
                         ids=["four-reports", "reset-cycle", "clean-after-three"])
def test_review_changes_header_and_fourth_report_to_integration(project, fake, agents, tmp_path,
                                                               previous_reports, clean_final_review):
    """Review loops F§3, workflow F§15 test 34, and skills F§9 test 12: report names count attachments, and routing
    counts the current cycle.

    The first three reports send the card to the top of `Implementation`. A fourth report or a clean review sends
    it to the bottom of `Integration`. Only a fourth report posts the end-of-cycle comment.
    """
    from kankan import boardsettings
    from kankan.model_catalog import parse_type
    display = parse_type(CODEX, boardsettings.adapters_for(project)).display
    card_in(project, fake, "integration", "Already in Integration")
    card_in(project, fake, "impl", "Already in Implementation")
    card = card_in(project, fake, "review")
    card_id = card["id"]
    write_record(project, card_id, Record(card=card_id, short=card["shortLink"], stage="review",
                                          review_seq=previous_reports))
    report = tmp_path / "report.md"
    for cycle in range(1, 5):
        n = previous_reports + cycle
        reviewer = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
        if cycle == 4 and clean_final_review:
            assert reviewer.ok("done")["stage"] == "integration" and reviewer.signal() == "done"
            assert fake.card_list(card_id) == project.cfg.lists["integration"]
            assert last_in(fake, project.cfg.lists["integration"]) == card_id
            assert not kankan_attachments(fake, card_id, f"review_{n}.md")
            assert not comments_with(fake, card_id, "the review cycle reached its maximum")
            assert not overflow_labels(fake, card_id)  # a clean review never adds `Review overflow`
            record = record_of(project, card_id)
            assert (record.review_seq, record.review_cycle) == (n - 1, 3)
            break
        report.write_text(f"# My own title\n\nObjection {n}.\n")
        data = reviewer.ok("changes", "--file", str(report))
        assert data["report"] == f"review_{n}.md" and reviewer.signal() == "done"
        attached = kankan_attachments(fake, card_id, f"review_{n}.md")
        assert len(attached) == 1
        assert fake.contents[attached[0]["id"]][0].decode() == (f"# Review {n} by {CODEX} ({display})\n\n"
                                                                f"# My own title\n\nObjection {n}.\n")
        record = record_of(project, card_id)
        assert (record.review_seq, record.review_cycle) == (n, cycle)
        if cycle < 4:
            assert data["stage"] == "impl" and fake.card_list(card_id) == project.cfg.lists["impl"]
            lists = fake.state["cards"]
            impl_cards = sorted((c for c in lists.values() if c["idList"] == project.cfg.lists["impl"]),
                                key=lambda c: c["pos"])
            assert impl_cards[0]["id"] == card_id  # top
            assert not comments_with(fake, card_id, "the review cycle reached its maximum")
            assert not overflow_labels(fake, card_id)  # the first three reports add no `Review overflow`
            # the implementer's turn, then the card back in `Review` (the test stands in for both)
            fake.user_move(card_id, project.cfg.lists["review"])
            write_record(project, card_id, record.evolve(stage="review"))
        else:
            assert data["stage"] == "integration" and fake.card_list(card_id) == project.cfg.lists["integration"]
            assert last_in(fake, project.cfg.lists["integration"]) == card_id  # the bottom
            assert len(comments_with(fake, card_id, REVIEW_LIMIT_COMMENT)) == 1
            assert overflow_labels(fake, card_id) == ["red"]  # created on demand, red (review-loops F§1)


@pytest.mark.parametrize("reopen_from", ["done", "integration", "archive"])
def test_reopened_review_starts_a_new_cycle_and_continues_numbering(project, fake, agents, tmp_path, reopen_from):
    card_in(project, fake, "impl", "Already in Implementation")
    card_in(project, fake, "integration", "Already in Integration")
    card = card_in(project, fake, "integration")
    card_id = card["id"]
    write_record(project, card_id, Record(card=card_id, short=card["shortLink"], stage="integration",
                                          review_seq=4, review_cycle=4))
    for n in range(1, 5):
        fake.upload(card_id, f"review_{n}.md", f"# Review {n} by {CODEX} (model)\n\nFinding\n".encode(),
                    member_id=fake.me["id"])
    actor = dispatcher_actor(project)
    if reopen_from == "archive":
        fake.user_archive(card_id)
    elif reopen_from == "done":
        fake.user_move(card_id, project.cfg.lists["done"])
    if reopen_from != "integration":
        cards.converge(project, actor, cards.parse_records(project), project.board.snapshot(LIVE),
                       liveness=lambda _: "dead")
        assert record_of(project, card_id) is None

    if reopen_from == "archive":
        fake.state["cards"][card_id]["closed"] = False
        fake.user_move(card_id, project.cfg.lists["review"])
    else:
        fake.user_move(card_id, project.cfg.lists["impl"])
        cards.converge(project, actor, cards.parse_records(project), project.board.snapshot(LIVE),
                       liveness=lambda _: "dead")
        implementer = agents.activate(card, "impl")
        last_report = implementer.ok("task")["reviews"][-1]
        assert (last_report["n"], last_report["outcome_posted"]) == (4, False)
        implementer.ok("note", f"Review outcome: review_4.md by {CODEX}: 1 objections, 0 not valid")
        implementer.commit("src/fix.py", "fix = 4\n")
        assert implementer.ok("done")["stage"] == "review"

    report = tmp_path / "review.md"
    report.write_text("Another finding.\n")
    end = 8 if reopen_from == "done" else 5
    for n in range(5, end + 1):
        reviewer = agents.activate(card, "review", agent_type=CODEX)
        stage = "integration" if n == 8 else "impl"
        assert reviewer.ok("changes", "--file", str(report)) == {
            "card": card_id, "report": f"review_{n}.md", "stage": stage,
        }
        [attachment] = kankan_attachments(fake, card_id, f"review_{n}.md")
        assert fake.contents[attachment["id"]][0].startswith(f"# Review {n} by {CODEX} (".encode())
        record = record_of(project, card_id)
        assert (record.review_seq, record.review_cycle) == (n, n - 4)
        assert fake.card_list(card_id) == project.cfg.lists[stage]
        if stage == "integration":
            assert last_in(fake, project.cfg.lists["integration"]) == card_id
            assert len(comments_with(fake, card_id, REVIEW_LIMIT_COMMENT)) == 1
        else:
            impl_cards = [c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["impl"]]
            assert min(impl_cards, key=lambda c: c["pos"])["id"] == card_id
            implementer = agents.activate(card, "impl")
            reviews = implementer.ok("task")["reviews"]
            assert [entry["n"] for entry in reviews] == list(range(1, n + 1))
            assert reviews[-1]["outcome_posted"] is False
            if reopen_from == "done":
                assert reviews[3]["outcome_posted"] is True
                assert implementer.ok("done")["stage"] == "review"


def test_review_changes_retries_upload_with_same_number(project, fake, agents, tmp_path, monkeypatch):
    card = card_in(project, fake, "review")
    card_id = card["id"]
    fake.upload(card_id, "review_1.md", b"Previous report", member_id=fake.me["id"])
    human = fake.upload(card_id, "review_2.md", b"Human report", member_id=fake.owner["id"])
    reviewer = agents.activate(card, "review", agent_type=CODEX)
    report = tmp_path / "review.md"
    report.write_text("Another finding.\n")

    def interrupt_transition(*args, **kwargs):
        raise faults.SimulatedCrash("after review upload")

    with monkeypatch.context() as patch:
        patch.setattr(cards, "transition", interrupt_transition)
        with pytest.raises(faults.SimulatedCrash):
            reviewer.run("changes", "--file", str(report))

    [original] = kankan_attachments(fake, card_id, "review_2.md")
    assert reviewer.ok("changes", "--file", str(report))["stage"] == "impl"
    assert kankan_attachments(fake, card_id, "review_2.md") == [original]
    assert fake.contents[human["id"]][0] == b"Human report"
    record = record_of(project, card_id)
    assert (record.review_seq, record.review_cycle) == (2, 1)
    implementer = agents.activate(card, "impl")
    implementer.commit("src/fix.py", "fix = 2\n")
    assert implementer.ok("done")["stage"] == "review"
    reviewer = agents.activate(card, "review", agent_type=CODEX)
    assert reviewer.ok("changes", "--file", str(report))["report"] == "review_3.md"


def test_review_head_moved_refused(project, fake, agents, tmp_path):
    """Workflow T§9: the reviewer changes nothing on the branch: `changes` and `done` refuse a committed or modified
    worktree (``needs_action``)."""
    card = card_in(project, fake, "review")
    reviewer = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
    report = tmp_path / "r.md"
    report.write_text("problems")
    reviewer.commit("src/fix.py", "a fix")
    assert reviewer.run("done")[1]["status"] == "needs_action"
    assert reviewer.run("changes", "--file", str(report))[1]["status"] == "needs_action"
    gitutil.out(reviewer.worktree, ["reset", "-q", "--hard", "HEAD~1"])
    (reviewer.worktree / "README.md").write_text("edited")
    assert reviewer.run("done")[1]["status"] == "needs_action"
    gitutil.out(reviewer.worktree, ["checkout", "--", "README.md"])
    inside = reviewer.worktree / "report.md"
    inside.write_text("inside")
    assert reviewer.run("changes", "--file", str(inside))[1]["status"] == "needs_action"
    inside.unlink()
    empty = tmp_path / "empty.md"
    empty.write_text("  \n")
    assert reviewer.run("changes", "--file", str(empty))[1]["status"] == "needs_action"
    assert fake.state["cards"][card["id"]]["attachments"] == []
    assert reviewer.ok("done")["stage"] == "integration"


def test_task_comments_mark_answers_block(project, fake, agents):
    """Workflow T§13.1 (a block without a merge) and workflow F§15 test 14: the block comment names the phase and how
    to overrule; the next agent's task marks it (``block``) and the board member's later answer (``answers_block``)."""
    card = card_in(project, fake, "review")
    reviewer = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
    (reviewer.worktree / "dirty.txt").write_text("x")
    assert reviewer.run("block", "The API is wrong")[1]["status"] == "needs_action"
    (reviewer.worktree / "dirty.txt").unlink()
    assert reviewer.ok("block", "The API is wrong")["stage"] == "blocked"
    record = record_of(project, card["id"])
    assert record.stage == "blocked" and record.claim_order is None and record.holder is None
    assert fake.card_list(card["id"]) == project.cfg.lists["blocked"]
    announced = comments_with(fake, card["id"], f"{reviewer.instance} blocked this card during review: The API is wrong")
    assert len(announced) == 1 and "To overrule" in announced[0] and "kankan resolve" not in announced[0]
    # review finding 2 (workflow T§13.1): `block.comment` is the block comment's ID
    block_id = next(c["id"] for c in fake.state["comments"].values() if c["data"]["text"] == announced[0])
    assert record.block == {"comment": block_id, "merge": False, "phase": "review"}
    # repeated after it completed (the launcher has not ended the task yet): recognized, nothing posted again
    assert reviewer.ok("block", "The API is wrong")["stage"] == "blocked"
    assert len(comments_with(fake, card["id"], "blocked this card during review")) == 1
    assert record_of(project, card["id"]).block["comment"] == block_id
    fake.user_comment(card["id"], "The API is right: keep it.")
    fake.user_move(card["id"], project.cfg.lists["review"])
    from kankan.boardreader import LIVE
    from kankan import cards
    from tests.helpers import MemoryState, dispatcher_actor
    cards.converge(project, dispatcher_actor(project), cards.parse_records(project), project.board.snapshot(LIVE),
                   liveness=lambda name: "free", state=MemoryState())
    assert record_of(project, card["id"]).stage == "review"
    second = agents.activate(card, "review", name="review-claude-1")
    comments = second.ok("task")["comments"]
    block = next(c for c in comments if c["block"])
    answer = next(c for c in comments if c["text"] == "The API is right: keep it.")
    assert block["role"] == "kankan" and answer["role"] == "user" and answer["answers_block"] == block["id"]
    assert all(c["answers_block"] is None for c in comments if c["role"] == "kankan")


@pytest.mark.parametrize("command", ["done-impl", "changes", "changes-at-limit", "block", "question", "done-analysis",
                                     "done-plan", "done-plan-waiting"])
def test_rerun_after_crash_recognizes_its_transition(project, fake, agents, monkeypatch, tmp_path, command):
    """Review focus 3 (workflow T§3.3, ops F§10 test 16): a releasing command killed right after its record transaction
    is repeated: it recognizes its own record and completes the move and the comment once, with the op-id stored in
    the record; the upload is not repeated."""
    from kankan import faults
    at_review_limit = command == "changes-at-limit"
    if at_review_limit:
        command = "changes"
    stage = {"done-impl": "impl", "changes": "review", "block": "impl", "question": "analysis",
             "done-analysis": "analysis", "done-plan": "analysis", "done-plan-waiting": "analysis"}[command]
    card = card_in(project, fake, stage)
    if at_review_limit:
        card_in(project, fake, "integration", "Already in Integration")
        write_record(project, card["id"], Record(card=card["id"], short=card["shortLink"], stage="review",
                                                 review_cycle=3, review_seq=3))
    if command == "done-analysis":
        tick_options(project, card["id"], "skip functional specification", "skip technical specification",
                     "skip implementation plan")
    if command.startswith("done-plan"):
        tick_options(project, card["id"], "skip functional specification", "skip technical specification",
                     "automatically approve implementation plan in analysis")
    if command == "done-plan-waiting":
        other = card_in(project, fake, "impl", "Dependency")
        fake.add_attachment(card["id"], f"https://trello.com/c/{other['shortLink']}/1-dependency")
    agent = agents.activate(card, stage, name=f"{stage}-codex-1", agent_type=CODEX)
    if command in ("done-impl", "block"):
        agent.commit("src/a.py", "a")
    if command.startswith("done-plan"):
        agent.commit("aiplans/x_plan.md", "# Plan\n")
    report = tmp_path / "report.md"
    report.write_text("fix it")
    argv = {"done-impl": ["done"], "changes": ["changes", "--file", str(report)], "block": ["block", "stuck"],
            "question": ["question"], "done-analysis": ["done"], "done-plan": ["done", "--plan", "aiplans/x_plan.md"],
            "done-plan-waiting": ["done", "--plan", "aiplans/x_plan.md"]}[command]
    if command == "done-plan-waiting":  # no move: the release is one record write, repeated after it succeeded
        assert agent.ok(*argv)["signal"] == "done"
    else:
        monkeypatch.setenv("KANKAN_FAULT", "v2_transition_after_tx")
        with pytest.raises(faults.SimulatedCrash):
            agent.run(*argv)
        monkeypatch.delenv("KANKAN_FAULT")
        assert record_of(project, card["id"]).target_list is not None  # the move is pending
        if command == "done-analysis":
            blocker = card_in(project, fake, "review", "Added after the move was committed")
            fake.add_attachment(card["id"], f"https://trello.com/c/{blocker['shortLink']}")
    data = agent.ok(*argv)
    assert data and agent.signal() in ("done", "released")
    record = record_of(project, card["id"])
    assert record.target_list is None and record.holder is None
    moves = [a for a in fake.state.get("card_actions", {}).get(card["id"], []) if a["type"] == "updateCard"]
    assert len(moves) == (0 if command == "done-plan-waiting" else 1)
    if command.startswith("done-plan"):
        assert len(kankan_attachments(fake, card["id"], "x_plan.md")) == 1
        assert record.analysis["step"] == "complete"
        assert record.analysis["files"]["plan"]["attachment"] == kankan_attachments(fake, card["id"], "x_plan.md")[0]["id"]
        assert len(comments_with(fake, card["id"], "analysis complete")) == 1
    texts = kankan_comments(fake, card["id"])
    assert len(texts) == len(set(texts))
    if at_review_limit:
        assert data["stage"] == "integration" and record.stage == "integration"
        assert len(kankan_attachments(fake, card["id"], "review_4.md")) == 1
        assert len(comments_with(fake, card["id"], REVIEW_LIMIT_COMMENT)) == 1
        assert last_in(fake, project.cfg.lists["integration"]) == card["id"]
        assert (record.review_seq, record.review_cycle) == (4, 4)
    elif command == "changes":
        assert len(kankan_attachments(fake, card["id"], "review_1.md")) == 1
        assert record.review_seq == 1
    if command == "block":
        assert record.block["comment"] and record.block["comment"] in {c["id"] for c in fake.state["comments"].values()}


def test_rerun_starts_from_the_record_read_under_the_lock(project, fake, agents, monkeypatch):
    """Review finding 3: the record changed between the command's start and its lock, still the instance's: the
    command remembers the record it read under the lock, so its repeat after a crash is recognized."""
    from kankan import faults
    from tests.agent_helpers import write_record
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl", name="impl-codex-1", agent_type=CODEX)
    agent.commit("src/a.py", "a")
    agent.env()
    key = agentcmds.command_key("block", "stuck")
    ctx = agentcmds.context("block", key=key)
    write_record(project, card["id"], record_of(project, card["id"]).evolve(test_failures=1))  # meanwhile
    monkeypatch.setenv("KANKAN_FAULT", "v2_transition_after_tx")
    with pytest.raises(faults.SimulatedCrash):
        blocks.block(ctx, "stuck", key)
    monkeypatch.delenv("KANKAN_FAULT")
    assert agent.ok("block", "stuck")["stage"] == "blocked"
    record = record_of(project, card["id"])
    assert record.target_list is None and record.test_failures == 1 and fake.card_list(card["id"]) == \
        project.cfg.lists["blocked"]
    assert len(comments_with(fake, card["id"], "blocked this card")) == 1


# ---------------------------------------------------------------------- board-reads F§4 tests 1, 6 and 8

def card_and_comment_reads(fake, card_id, since=0):
    """``(nested card reads, separate comment reads)`` of the card since request ``since``."""
    rows = fake.request_params[since:]
    nested = sum(1 for m, p, q in rows if m == "GET" and p == f"/1/cards/{card_id}" and q.get("actions") == "commentCard")
    separate = sum(1 for m, p, q in rows if m == "GET" and p == f"/1/cards/{card_id}/actions"
                   and q.get("filter") == "commentCard")
    return nested, separate


@pytest.mark.parametrize("count,separate", [(10, 0), (1500, 1)])
def test_task_reads_the_card_and_its_comments_in_one_request(project, fake, agents, count, separate):
    """F§4 test 1: the card and 10 comments cost one request, where they cost two; test 6: 1500 comments all shown.
    The attachments' listing reads the card again live, as before: the second nested read."""
    card = card_in(project, fake, "review")
    for i in range(count):
        fake.user_comment(card["id"], f"m{i}", date=f"2026-12-01T{i // 3600:02d}:{(i // 60) % 60:02d}:{i % 60:02d}.000Z")
    reviewer = agents.activate(card, "review", name="review-claude-1")
    since = len(fake.request_params)
    texts = [c["text"] for c in reviewer.ok("task")["comments"]]
    assert sum(1 for t in texts if re.fullmatch(r"m\d+", t)) == count
    assert card_and_comment_reads(fake, card["id"], since) == (2, separate)


def test_task_with_the_cache_and_the_combined_read_refused(project, fake, agents, monkeypatch):
    """F§4 test 8: the command behaves as before; the refused read is tried once, then the separate reads."""
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    card = card_in(project, fake, "review")
    fake.user_comment(card["id"], "a reply")
    reviewer = agents.activate(card, "review", name="review-claude-1")
    fake.nested_comments = "refuse"
    since = len(fake.request_params)
    assert "a reply" in [c["text"] for c in reviewer.ok("task")["comments"]]
    assert card_and_comment_reads(fake, card["id"], since) == (1, 1)
    since = len(fake.request_params)
    assert "a reply" in [c["text"] for c in reviewer.ok("task")["comments"]]
    assert card_and_comment_reads(fake, card["id"], since) == (0, 1)


# ---------------------------------------------------------------------- wait (approval-wait T§1)

def _drop_item(fake, card_id, name):
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == card_id:
            checklist["checkItems"] = [item for item in checklist["checkItems"] if item["name"] != name]


@pytest.mark.parametrize("artifact,option,path,item", [
    ("functional", "--spec", "aispecs/w_spec_functional.md", "Functional spec accepted"),
    ("technical", "--technical", "aispecs/w_spec_technical.md", "Technical spec accepted"),
    ("plan", "--plan", "aiplans/w_plan.md", "Implementation plan accepted"),
])
def test_wait_returns_to_each_analysis_approval_and_changes_nothing(project, fake, agents, artifact, option, path,
                                                                   item):
    """Approval-wait F§1, T§1: after an explanation, `kankan wait` signals ``waiting`` (marked as an approval wait)
    and leaves the record, the attachment, the comments, the item and both cursors as they were; repeating it has the
    same effect; a ticked item still counts."""
    card = card_in(project, fake, "analysis", "Explain the file")
    skips = {"functional": (), "technical": ("skip functional specification",),
             "plan": ("skip functional specification", "skip technical specification")}[artifact]
    tick_options(project, card["id"], *skips)
    analyst = agents.activate(card, "analysis")
    analyst.commit(path, "v1\n")
    assert analyst.ok("done", option, path)["signal"] == "waiting"
    fake.user_comment(card["id"], "Why this approach?")
    analyst.ok("note", "Because it keeps the API stable.")
    record = project.refs.read(f"refs/agent-cards/{card['id']}").oid
    [request] = comments_with(fake, card["id"], f"Tick `{item}`")
    assert request.count("@boardowner") == 1
    comments, attachments = list(fake.card_comments(card["id"])), list(fake.state["cards"][card["id"]]["attachments"])
    cursors = (analyst.state().comment_cursor, analyst.state().attachment_cursor)
    instancestate.update_state(project.paths, analyst.instance, lambda s: setattr(s, "signal", None))
    for _ in range(2):
        assert analyst.ok("wait") == {"card": card["id"], "signal": "waiting"}
        assert analyst.state().signal["kind"] == "waiting" and analyst.state().signal["payload"] == {"approval_wait": True}
    assert project.refs.read(f"refs/agent-cards/{card['id']}").oid == record
    assert fake.card_comments(card["id"]) == comments
    assert fake.state["cards"][card["id"]]["attachments"] == attachments
    assert (analyst.state().comment_cursor, analyst.state().attachment_cursor) == cursors
    assert item_state(project, card["id"], checklists.USER_COMMANDS, item) == "incomplete"
    user_tick(project, fake, card["id"], item)
    assert analyst.ok("wait")["signal"] == "waiting"


def test_wait_at_the_revised_plan_and_its_refusals(project, fake, agents):
    """Approval-wait T§1: `wait` at `approve_revised_plan`; refused with ``needs_action`` when the file was revised
    (naming the hand-over form), when the item is missing, and when no approval is pending; ``on_hold`` on `HOLD` and
    with a pending suspension; ``usage_error`` in review and on merge requests."""
    plan = "aiplans/r_plan.md"
    card = planned_card(project, fake, agents, "Wait for the revised plan", plan)
    implementer = agents.activate(card, "impl")
    code, envelope = implementer.run("wait")
    assert code == 14 and "no approval is pending at step `check_plan`" in envelope["message"]
    assert implementer.ok("done", "--plan", plan)["signal"] == "waiting"
    assert implementer.ok("wait")["signal"] == "waiting"
    # an uncommitted change, then a committed revision of the handed-over file
    (implementer.worktree / plan).write_text("# Changed\n")
    code, envelope = implementer.run("wait")
    assert code == 14 and "`kankan done --plan aiplans/r_plan.md`" in envelope["message"]
    implementer.commit(plan, "# Changed\n")
    assert implementer.run("wait")[0] == 14
    implementer.ok("done", "--plan", plan)
    assert implementer.ok("wait")["signal"] == "waiting"
    # a pending suspension and HOLD go first
    task_id = implementer.state().task["id"]
    instancestate.update_state(project.paths, implementer.instance,
                               lambda s: setattr(s, "suspend_requested", {"task_id": task_id, "reason": "hold"}))
    code, envelope = implementer.run("wait")
    assert code == 15 and "kankan yield" in envelope["message"]
    instancestate.update_state(project.paths, implementer.instance, lambda s: setattr(s, "suspend_requested", None))
    fake.user_label(card["id"], project.cfg.labels["hold"])
    assert implementer.run("wait")[0] == 15
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    _drop_item(fake, card["id"], "Revised plan accepted")
    code, envelope = implementer.run("wait")
    assert code == 14 and "Revised plan accepted" in envelope["message"]
    with pytest.raises(KankanError) as caught:
        agentcmds.require("wait", "review", "task")
    assert caught.value.status is Status.USAGE_ERROR
    with pytest.raises(KankanError):
        agentcmds.require("wait", "impl", "merge_request")


def test_wait_routes_a_question_label_on_an_analysis_card(project, fake, agents):
    card = card_in(project, fake, "analysis", "Routed")
    tick_options(project, card["id"], "skip functional specification", "skip technical specification")
    analyst = agents.activate(card, "analysis")
    analyst.commit("aiplans/q_plan.md", "v1\n")
    analyst.ok("done", "--plan", "aiplans/q_plan.md")
    fake.user_label(card["id"], project.cfg.labels["question"])
    code, envelope = analyst.run("wait")
    assert code == 15 and "question" in envelope["message"]


def test_a_question_during_an_approval_then_a_new_hand_over(project, fake, agents):
    """Approval-wait F§3 scenario 8: a decision needed at an approval step goes through `ask` (the record stays at
    the approval); in a later turn the revised file is committed and handed over again, replacing the attachment."""
    plan = "aiplans/s_plan.md"
    card = planned_card(project, fake, agents, "Ask during the approval", plan)
    implementer = agents.activate(card, "impl")
    implementer.ok("done", "--plan", plan)
    old, = kankan_attachments(fake, card["id"], "s_plan.md")
    fake.user_comment(card["id"], "Should the plan cover the old API too?")
    implementer.ok("ask", "Keep the old API until the next release?")
    assert implementer.signal() == "waiting" and implementer.ok("task")["step"] == "approve_revised_plan"
    fake.user_comment(card["id"], "Yes, keep it.")
    implementer.commit(plan, "# Plan keeping the old API\n")
    assert implementer.ok("done", "--plan", plan)["signal"] == "waiting"
    new, = kankan_attachments(fake, card["id"], "s_plan.md")
    assert new["id"] != old["id"] and implementer.ok("wait")["signal"] == "waiting"


@pytest.mark.parametrize("command", ["ask", "block"])
def test_comment_longer_than_the_limit_keeps_its_mention(project, fake, agents, command):
    card = card_in(project, fake, "impl")
    agent = agents.activate(card, "impl")
    agent.ok(command, "y" * 20000)
    [text] = comments_with(fake, card["id"], "yyyy")
    assert len(text) <= 16384 and "… (truncated)" in text
    assert text.count("@boardowner") == 1


def test_replace_upload_replaces_only_kankan_own_attachment(project, fake):
    """card-cost T§7.2: the upload without an agent's context keeps a person's file of the same name."""
    card = card_in(project, fake, "done", "Finished")
    fake.upload(card["id"], "card-cost.md", b"mine")
    live = project.board.card(card["id"], LIVE)
    agentcmds.replace_upload(project, live, "card-cost.md", b"first")
    agentcmds.replace_upload(project, project.board.card(card["id"], LIVE), "card-cost.md", b"second")
    own = kankan_attachments(fake, card["id"], "card-cost.md")
    assert len(own) == 1 and fake.contents[own[0]["id"]][0] == b"second"
    assert len(fake.state["cards"][card["id"]]["attachments"]) == 2
