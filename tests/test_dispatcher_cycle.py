"""The dispatch cycle's work on cards no instance holds (agents technical §6.2 step 3): question routing (WF§15 tests 2,
39), analysis completions waiting for dependencies, approvals, label and heading reports (WF§15 test 23), and the
user's action winning over a step decided from the snapshot (review focus 2)."""
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from kankan import gitutil, prefix
from kankan.boardreader import LIVE, BoardReader
from kankan.refstore import card_ref, instance_ref
from kankan import (analysis, boardconfig, boardsettings, checklists, clock, dispatcher, dispatcherstate, globalcommands,
                    instances, instancestate, messages, model_catalog, teamreview, usage)
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError, Status
from tests.helpers import bind_project, comments_with, write_settings

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def run(project):
    return dispatcher.cycle(project, start=Starts())


def store(project, record):
    project.refs.create(card_ref(record.card), project.refs.write_blob(record.to_dict()))


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def items(fake, card_id, checklist):
    return {item["name"]: item["state"] == "complete" for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklist for item in c["checkItems"]}


def add_item(project, card_id, checklist, name, ticked=False):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklist, [(name, ticked)])


def list_of(fake, card_id):
    return fake.state["cards"][card_id]["idList"]


def test_question_label_routed_to_impl_with_question_done(project, fake):
    """An unheld `question` card in `Analysis` goes to `Implementation` bottom with `Question done` and no record; a
    yielded analysis gets `kind=question` and its empty card branch deleted; a `question` card the user put in
    `Implementation` gets the item; ticked, the card goes to `Done`."""
    cfg = project.cfg
    asked = fake.add_card(cfg.lists["analysis"], "Why?")
    fake.user_label(asked["id"], cfg.labels["question"])
    yielded = fake.add_card(cfg.lists["analysis"], "Was a task")
    fake.user_label(yielded["id"], cfg.labels["question"])
    branch = f"26kankan-{yielded['shortLink']}"
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    store(project, Record(card=yielded["id"], short=yielded["shortLink"], stage="analysis", branch=branch,
                          integration_branch="kankan-agents", analysis={"step": "classify"}))
    direct = fake.add_card(cfg.lists["impl"], "Direct question")
    fake.user_label(direct["id"], cfg.labels["question"])
    report = run(project)
    assert {(asked["id"], "question_routed"), (yielded["id"], "question_routed branch_deleted"),
            (direct["id"], "question_done_added")} <= set(report.unheld)
    for raw in (asked, yielded, direct):
        assert list_of(fake, raw["id"]) == cfg.lists["impl"]
        expected = {checklists.QUESTION_DONE: False}
        if raw["id"] not in {assignment.card for assignment in report.assignments}:  # the implementer is taken
            expected[checklists.FORCE_START] = False
        assert items(fake, raw["id"], checklists.USER_COMMANDS) == expected
    assert len(report.assignments) == 1
    assert record_of(project, asked["id"]) is None
    record = record_of(project, yielded["id"])
    assert (record.kind, record.stage, record.analysis, record.branch) == ("question", "impl", None, None)
    assert gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None
    # `Question done` ticked on an unheld question card: `Done`, top
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == asked["id"]:
            fake.user_tick_check_item(asked["id"], checklist["checkItems"][0]["id"])
    report = run(project)
    assert (asked["id"], "question_done") in report.unheld
    assert list_of(fake, asked["id"]) == cfg.lists["done"]


def test_question_label_removed_on_unheld_card_goes_back_as_task(project, fake):
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["impl"], "Question")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", kind="question", conversation="c1"))
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.QUESTION_DONE)
    report = run(project)
    assert (raw["id"], "question_label_removed:normalization") in report.unheld
    assert list_of(fake, raw["id"]) == cfg.lists["normalization"]
    assert items(fake, raw["id"], checklists.USER_COMMANDS) == {}
    record = record_of(project, raw["id"])
    assert (record.kind, record.conversation, record.stage) == ("task", None, "normalization")
    assert [c for c in fake.card_comments(raw["id"]) if "the card goes to analysis as a task" in c]


def test_complete_card_moves_when_dependency_done(project, fake):
    cfg = project.cfg
    dependency = fake.add_card(cfg.lists["review"], "Dependency")
    raw = fake.add_card(cfg.lists["analysis"], "Complete")
    fake.add_attachment(raw["id"], dependency["url"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="analysis",
                          analysis={"step": "complete", "selected": {}, "files": {}}))
    run(project)
    assert list_of(fake, raw["id"]) == cfg.lists["analysis"]
    fake.user_move(dependency["id"], cfg.lists["done"])
    report = run(project)
    assert (raw["id"], "completion_moved") in report.unheld
    assert list_of(fake, raw["id"]) == cfg.lists["impl"]
    assert record_of(project, raw["id"]).stage == "impl"


def test_unheld_approval_tick_advances_and_completes(project, fake):
    """An unheld card at `approve_plan` whose item is ticked: analysis completes directly (summary, move); a card at
    `approve_functional` with the technical step selected advances; the revised plan is approved in `Implementation`."""
    cfg = project.cfg
    last = fake.add_card(cfg.lists["analysis"], "Last")
    store(project, Record(card=last["id"], short=last["shortLink"], stage="analysis",
                          analysis={"step": "approve_plan", "selected": {"functional": False, "technical": False,
                                                                          "plan": True},
                                    "files": {"plan": {"path": "aiplans/x_plan.md"}}}))
    first = fake.add_card(cfg.lists["analysis"], "First")
    store(project, Record(card=first["id"], short=first["shortLink"], stage="analysis",
                          analysis={"step": "approve_functional", "selected": {"functional": True},
                                    "files": {"functional": {"path": "aispecs/x_spec_functional.md"}}}))
    revised = fake.add_card(cfg.lists["impl"], "Revised")
    store(project, Record(card=revised["id"], short=revised["shortLink"], stage="impl",
                          plan={"path": "p.md", "revised": True, "revised_approved": False}))
    add_item(project, last["id"], checklists.USER_COMMANDS, analysis.APPROVAL_ITEMS["plan"], ticked=True)
    add_item(project, first["id"], checklists.USER_COMMANDS, analysis.APPROVAL_ITEMS["functional"], ticked=True)
    add_item(project, revised["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, ticked=True)
    report = run(project)
    assert {(last["id"], "analysis_complete moved"), (first["id"], "approved:functional"),
            (revised["id"], "revised_plan_approved")} <= set(report.unheld)
    assert list_of(fake, last["id"]) == cfg.lists["impl"]
    assert [c for c in fake.card_comments(last["id"]) if "analysis complete" in c and "x_plan.md" in c]
    assert record_of(project, first["id"]).analysis["step"] == "technical"
    assert record_of(project, revised["id"]).plan["revised_approved"] is True


def test_user_action_during_a_step_wins(project, fake, monkeypatch):
    """Review focus 2: the card is moved by the user between the snapshot and the step's live read: the step does
    nothing, no move back, no comment, and the next cycle sees the card where the user put it."""
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["analysis"], "Why?")
    fake.user_label(raw["id"], cfg.labels["question"])
    real = BoardReader.card

    def moved_meanwhile(self, card_id, fresh):
        if card_id == raw["id"] and list_of(fake, raw["id"]) == cfg.lists["analysis"]:
            fake.user_move(raw["id"], cfg.lists["blocked"])
        return real(self, card_id, fresh)
    monkeypatch.setattr(BoardReader, "card", moved_meanwhile)
    report = run(project)
    assert report.unheld == []
    assert list_of(fake, raw["id"]) == cfg.lists["blocked"]
    assert items(fake, raw["id"], checklists.USER_COMMANDS) == {}
    assert fake.card_comments(raw["id"]) == []


@pytest.mark.parametrize("add", [False, True])
def test_members_added_at_normalization_and_invalid_headings(project, fake, add):
    """WF§15 test 23: members are given before the normalization comment and before the heading refusal."""
    write_settings(project.paths.repo, {"add_card_members": add})
    alice = fake.add_member("alice")
    fake.add_board_member(cfg_board(project), alice)
    normal = fake.add_card(project.cfg.lists["normalization"], "Normalize me")
    bad = fake.add_card(project.cfg.lists["analysis"], "Bad", desc="Do it.\n\n## agent: nobody-knows\nx\n")
    run(project)
    for raw in (normal, bad):
        assert (alice["id"] in fake.state["cards"][raw["id"]]["idMembers"]) is add
    assert project.cfg.labels["error"] in fake.state["cards"][bad["id"]]["idLabels"]
    refusals = [c for c in fake.card_comments(bad["id"]) if "this card is not started" in c]
    assert len(refusals) == 1 and refusals[0].count("@boardowner") == (0 if add else 1)
    assert dispatcherstate.load(project.paths).reasons[bad["id"]] == "invalid_headings"


def cfg_board(project):
    return project.cfg.board_id


def test_branch_report_mentions_the_creator_exactly_once(project, fake):
    raw = fake.add_card(project.cfg.lists["impl"], "Lost branch")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl",
                          branch=f"26kankan-{raw['shortLink']}", integration_branch="kankan-agents"))
    run(project)
    run(project)
    assert project.cfg.labels["error"] in fake.state["cards"][raw["id"]]["idLabels"]
    assert len(fake.card_comments(raw["id"])) == 1
    assert fake.card_comments(raw["id"])[0].count("@boardowner") == 1


def test_integration_label_report_once_and_cleared(project, fake):
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["impl"], "Two labels")
    added = []
    for name in ("integration: one", "integration: two"):
        added.append(fake.add_label(cfg.board_id, name)["id"])
        fake.user_label(raw["id"], added[-1])
    run(project)
    run(project)
    assert cfg.labels["error"] in fake.state["cards"][raw["id"]]["idLabels"]
    reports = [c for c in fake.card_comments(raw["id"]) if "`integration:` labels are invalid" in c]
    assert len(reports) == 1 and reports[0].count("@boardowner") == 1
    assert raw["id"] in dispatcherstate.load(project.paths).ilabel_reported
    fake.user_label(raw["id"], added[-1], add=False)
    run(project)
    assert cfg.labels["error"] not in fake.state["cards"][raw["id"]]["idLabels"]
    assert raw["id"] not in dispatcherstate.load(project.paths).ilabel_reported


# ---------------------------------------------------------------------- instances: obsolete, extra, removed

def idle_instance(project, name, agent_type=CLAUDE):
    """A running idle instance: its ref, its lease flock held by this test, an idle state."""
    import os
    from kankan import instances, instancestate
    instances.create(project, name, agent_type)
    fd = instances._try_flock(project.paths, name)
    assert fd is not None

    def idle(state):
        state.state = "idle"
        state.launcher_state = "idle"
    instancestate.update_state(project.paths, name, idle)
    return fd


def stop_requested(project, name):
    from kankan import instancestate
    return instancestate.load_state(project.paths, name).stop_requested


def close_all(fds):
    import os
    for fd in fds:
        os.close(fd)


def test_idle_management_stops_obsolete_type_and_extra_idle(project, fake):
    """AF§12 test 6: of two idle instances of one type the higher number is asked to exit; an idle instance of a type
    no longer serving its phase is asked to exit; an exited instance holding nothing is removed."""
    from kankan.refstore import instance_ref
    from kankan import instances
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 3}]
    save_config(project.paths, project.cfg)
    fds = [idle_instance(project, "impl-claude-1"), idle_instance(project, "impl-claude-2"),
           idle_instance(project, "review-claude-1", "claude-opus48-medium")]
    instances.create(project, "integration-claude-1", CLAUDE)  # never started, holds nothing: removed
    try:
        report = run(project)
        assert not stop_requested(project, "impl-claude-1")
        assert stop_requested(project, "impl-claude-2") and stop_requested(project, "review-claude-1")
        assert {"impl-claude-2", "review-claude-1"} <= set(report.stopped)
        assert report.removed == ["integration-claude-1"]
        assert project.refs.read(instance_ref("integration-claude-1")) is None
        assert project.refs.read(instance_ref("impl-claude-2")) is not None  # alive: asked to exit, not removed
    finally:
        close_all(fds)


def test_obsolete_idle_stopped_before_dispatch_frees_room(project, fake):
    """The obsolete idle instance is asked to exit in step 3, so that the card is assigned in this cycle's dispatch
    though the harness's maximum is 1."""
    fds = [idle_instance(project, "impl-claude-1", "claude-opus48-medium")]
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    try:
        report = run(project)
        steps = report.steps
        assert steps.index("obsolete_instances") < steps.index("dispatch") < steps.index("idle")
        assert "impl-claude-1" in report.stopped
        [assigned] = report.assignments
        assert (assigned.card, assigned.instance, assigned.type.name) == (raw["id"], "impl-claude-2", CLAUDE)
    finally:
        close_all(fds)


def test_label_type_no_longer_serving_removed_when_unheld(project, fake):
    """WF§15 test 8: a card back in `Implementation` whose labelled type no longer serves the phase loses the label
    and `implementer_type`, and is taken by the phase's type."""
    raw = fake.add_card(project.cfg.lists["impl"], "Back")
    old = fake.add_label(project.cfg.board_id, "claude-opus48-medium", "orange")
    fake.user_label(raw["id"], old["id"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl",
                          implementer_type="claude-opus48-medium"))
    report = run(project)
    assert (raw["id"], "implementer_label_removed") in report.unheld
    assert old["id"] not in fake.state["cards"][raw["id"]]["idLabels"]
    record = record_of(project, raw["id"])
    assert record.implementer_type is None and record.holder_type == CLAUDE


def test_removal_of_a_type_no_longer_serving_takes_both_label_forms(project, fake):
    """Workflow T§8.1: `impl: <type>` and a bare `<type>` label of an earlier version bind the same type; when it no
    longer serves the phase both are removed, other labels stay."""
    raw = fake.add_card(project.cfg.lists["impl"], "Back")
    other = fake.add_label(project.cfg.board_id, "Unrelated", "green")
    forms = [fake.add_label(project.cfg.board_id, name, "orange") for name in
             ("impl: claude-opus48-medium", "claude-opus48-medium")]
    for label in forms + [other]:
        fake.user_label(raw["id"], label["id"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl",
                          implementer_type="claude-opus48-medium"))
    report = run(project)
    assert (raw["id"], "implementer_label_removed") in report.unheld
    assert fake.state["cards"][raw["id"]]["idLabels"] == [other["id"]]
    assert record_of(project, raw["id"]).implementer_type is None


def test_legacy_bare_label_still_binds_the_implementer_type(project, fake):
    """Workflow T§8.1: a card labelled with the bare type by an earlier version stays bound to it: a type that still
    serves the phase keeps its label."""
    raw = fake.add_card(project.cfg.lists["impl"], "Legacy")
    label = fake.add_label(project.cfg.board_id, CLAUDE, "orange")
    fake.user_label(raw["id"], label["id"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", implementer_type=CLAUDE))
    report = run(project)
    assert (raw["id"], "implementer_label_removed") not in report.unheld
    assert label["id"] in fake.state["cards"][raw["id"]]["idLabels"]


def test_cycle_runs_the_steps_in_order(project):
    report = run(project)
    assert report.steps == ["read", "recovery", "limit_reassign", "convergence", "stale_prefixes", "suite_tickets",
                            "normalization", "unheld", "control_cards", "global_commands", "label_reports", "branch_reports", "heading_reports",
                            "repairs", "resume_gc", "settings", "implementer_labels", "agent_reports", "inspector", "obsolete_instances", "dispatch",
                            "overlap_reports", "dependency_reports", "force_start", "waiting_prefix", "reserve_reports",
                            "costs", "idle"]
    assert report.errors == {}
    assert dispatcherstate.load(project.paths).cycle == 1


def test_stale_prefixes_preserves_waiting_prefix_in_phase_lists(project, fake):
    """waiting-prefix T§5: in phase lists, stale instance prefixes and `✅ ` are removed while `🚦 ` stays."""
    waiting = fake.add_card(project.cfg.lists["impl"], "\U0001F6A6 Waiting")
    stacked_inst = fake.add_card(project.cfg.lists["impl"], "\U0001F477 \U0001F6A6 Inst")
    stacked_norm = fake.add_card(project.cfg.lists["impl"], "\u2705 \U0001F6A6 Norm")
    stale_only = fake.add_card(project.cfg.lists["impl"], "\U0001F477 Stale")
    removed = dispatcher.remove_stale_prefixes(project, project.board.snapshot(LIVE), lambda card_id: False)
    assert set(removed) == {stacked_inst["id"], stacked_norm["id"], stale_only["id"]}
    assert name_of(fake, waiting) == "\U0001F6A6 Waiting"
    assert name_of(fake, stacked_inst) == "\U0001F6A6 Inst"
    assert name_of(fake, stacked_norm) == "\U0001F6A6 Norm"
    assert name_of(fake, stale_only) == "Stale"


def test_stale_prefixes_refreshes_snapshot_so_done_waiting_and_normalized_clears_in_one_cycle(project, fake):
    """waiting-prefix T§5: `🚦 ✅ F` in `Done` becomes `✅ F` in `stale_prefixes`, and `cycle.refresh()` lets
    `normalization` remove `✅ ` in the same cycle."""
    card = fake.add_card(project.cfg.lists["done"], "\U0001F6A6 \u2705 F")
    report = run(project)
    assert report.errors == {}
    assert name_of(fake, card) == "F"


def test_automatic_repairs(project, fake):
    """Operations T§5.1: kankan's labels leave a card in `Done` without a record, attachment directories of cards
    without a record go, a leftover `teamreview-*` worktree of no running instance goes."""
    from kankan import attachments
    raw = fake.add_card(project.cfg.lists["done"], "Done card")
    fake.user_label(raw["id"], project.cfg.labels["error"])
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    attachments.card_dir(project.paths, "Zz99Yy88").mkdir(parents=True)
    instances.ensure_worktree(project, "impl-claude-1")
    leftover = teamreview.snapshot(project, "impl-claude-1")
    report = run(project)
    assert {(raw["id"], "done_labels"), ("Zz99Yy88", "orphan_attachments"),
            ("teamreview-impl-claude-1", "teamreview_worktree")} <= set(report.repairs)
    assert fake.state["cards"][raw["id"]]["idLabels"] == [project.cfg.labels["hold"]]
    assert not leftover.exists()
    assert "Zz99Yy88" not in attachments.directories(project.paths)


def test_cycle_defers_busy_teamreview_cleanup_and_retries_after_release(project):
    busy, available = "impl-claude-1", "impl-claude-2"
    for name in (busy, available):
        instances.create(project, name, CLAUDE)
        instances.ensure_worktree(project, name)
        teamreview.snapshot(project, name)
    root = project.paths.worktree_root
    busy_snapshot = root / (teamreview.PREFIX + busy)
    available_snapshot = root / (teamreview.PREFIX + available)
    with ThreadPoolExecutor(max_workers=1) as dispatcher_thread:
        with teamreview.snapshot_lock(project.paths, busy):
            # Keep the actual flock held by this thread until the dispatcher's cycle has returned.
            report = dispatcher_thread.submit(run, project).result(timeout=5)
            assert report.steps[-1] == "idle" and report.errors == {}
            assert (available_snapshot.name, "teamreview_worktree") in report.repairs
            assert (busy_snapshot.name, "teamreview_worktree") not in report.repairs
            assert report.removed == [available]
            assert busy_snapshot.is_dir() and (root / busy).is_dir()
            assert project.refs.read(instance_ref(busy)) is not None
            assert not available_snapshot.exists()

        report = dispatcher_thread.submit(run, project).result(timeout=5)
    assert (busy_snapshot.name, "teamreview_worktree") in report.repairs
    assert report.removed == [busy] and not busy_snapshot.exists()
    assert project.refs.read(instance_ref(busy)) is None


def test_exited_instance_kept_while_its_supervisor_or_session_runs(project, fake, monkeypatch):
    """A free instance holding nothing is not removed while its supervisor runs (a crashed launcher being restarted)
    or a session of this clone runs it (one still starting)."""
    instances.create(project, "impl-claude-1", CLAUDE)
    instances.ensure_worktree(project, "impl-claude-1")
    snapshot = teamreview.snapshot(project, "impl-claude-1")
    (snapshot / "review-output").touch()
    monkeypatch.setattr(instances, "supervisor_running", lambda project, name: True)
    actor = dispatcher.occupy_lease(project)
    assert not dispatcher.remove_instance(project, actor, "impl-claude-1")
    monkeypatch.setattr(instances, "supervisor_running", lambda project, name: False)
    monkeypatch.setattr(dispatcher, "session_running", lambda project, name, tmux: True)
    assert not dispatcher.remove_instance(project, actor, "impl-claude-1", tmux=object())
    assert project.refs.read(instance_ref("impl-claude-1")) is not None
    assert snapshot.is_dir()
    assert dispatcher.remove_instance(project, actor, "impl-claude-1")
    assert project.refs.read(instance_ref("impl-claude-1")) is None
    assert not snapshot.exists()


def test_question_label_removed_goes_to_analysis_when_normalization_list_closed(project, fake):
    """Review fix 4 (WT§11.6): `Normalization` only when used and open; otherwise `Analysis` bottom."""
    cfg = project.cfg
    fake.state["lists"][cfg.lists["normalization"]]["closed"] = True
    raw = fake.add_card(cfg.lists["impl"], "Question")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", kind="question", conversation="c1"))
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.QUESTION_DONE)
    report = run(project)
    assert (raw["id"], "question_label_removed:analysis") in report.unheld
    assert list_of(fake, raw["id"]) == cfg.lists["analysis"]
    assert [c for c in fake.card_comments(raw["id"])
            if "kankan: the `question` label was removed; the card goes to analysis as a task." in c]


def test_question_label_removed_without_normalization(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    raw = fake_trello.add_card(project.cfg.lists["impl"], "Question")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", kind="question", conversation="c1"))
    report = run(project)
    assert (raw["id"], "question_label_removed:analysis") in report.unheld
    assert list_of(fake_trello, raw["id"]) == project.cfg.lists["analysis"]


# ---------------------------------------------------------------------- dependency waits (dependency-waits T§2–T§4)

def dependency_comments(fake, raw):
    return comments_with(fake, raw["id"], "waiting for dependencies")


def waiting_task(project, fake, *blockers, stage="impl"):
    raw = fake.add_card(project.cfg.lists[stage], "Waiting task")
    for blocker in blockers:
        fake.add_attachment(raw["id"], blocker["url"])
    return raw


def test_dependency_comment_is_posted_once_per_wait_and_retired_with_it(project, fake):
    cfg = project.cfg
    first = fake.add_card(cfg.lists["review"], "First blocker")
    second = fake.add_card(cfg.lists["blocked"], "Second blocker")
    raw = waiting_task(project, fake, first, second)
    for _ in range(3):
        report = run(project)
        assert report.reasons[raw["id"]] == "dependency"
    comment, = dependency_comments(fake, raw)
    assert first["shortLink"] in comment and second["shortLink"] in comment
    assert "First blocker" in comment and "Second blocker" in comment
    state = dispatcherstate.load(project.paths)
    assert state.dependency_waits[raw["id"]]["pending"] is None
    assert state.dependency_waits[raw["id"]]["signature"].keys() == {first["shortLink"], second["shortLink"]}
    row = state.dependency_details[raw["id"]]
    assert row["phase"] == "impl"
    assert {item["short"] for item in row["dependencies"]} == {first["shortLink"], second["shortLink"]}
    assert set(row["dependencies"][0]) == {"short", "title", "state", "problems", "cycle"}

    # a confirmed change gets a new comment naming only what remains
    released = fake.add_list(cfg.board_id, "Released")
    fake.user_move(first["id"], released["id"])
    run(project)
    _, newer = dependency_comments(fake, raw)
    assert second["shortLink"] in newer and first["shortLink"] not in newer
    run(project)
    assert len(dependency_comments(fake, raw)) == 2

    # the wait ends: the task is taken, the journal and the details go
    fake.user_move(second["id"], cfg.lists["done"])
    report = run(project)
    assert raw["id"] in {assignment.card for assignment in report.assignments}
    state = dispatcherstate.load(project.paths)
    assert raw["id"] not in state.dependency_waits and raw["id"] not in state.dependency_details


def test_a_later_wait_for_the_same_card_gets_a_new_comment(project, fake):
    cfg = project.cfg
    blocker = fake.add_card(cfg.lists["review"], "Blocker")
    raw = waiting_task(project, fake, blocker)
    run(project)
    fake.user_move(blocker["id"], cfg.lists["done"])
    fake.user_move(raw["id"], cfg.lists["review"])  # leaves the dependency-checking phases
    run(project)
    assert raw["id"] not in dispatcherstate.load(project.paths).dependency_waits
    fake.user_move(blocker["id"], cfg.lists["review"])
    fake.user_move(raw["id"], cfg.lists["impl"])
    run(project)
    assert len(dependency_comments(fake, raw)) == 2


def test_hold_masks_the_comment_without_ending_the_wait(project, fake):
    cfg = project.cfg
    blocker = fake.add_card(cfg.lists["review"], "Blocker")
    raw = waiting_task(project, fake, blocker)
    fake.user_label(raw["id"], cfg.labels["hold"])
    report = run(project)
    assert report.reasons[raw["id"]] == "HOLD" or report.reasons[raw["id"]].lower() == "hold"
    assert not dependency_comments(fake, raw)
    assert dispatcherstate.load(project.paths).dependency_details[raw["id"]]["phase"] == "impl"
    fake.user_label(raw["id"], cfg.labels["hold"], add=False)
    run(project)
    assert len(dependency_comments(fake, raw)) == 1
    for _ in range(2):  # HOLD on and off during the wait does not repeat the comment
        fake.user_label(raw["id"], cfg.labels["hold"])
        run(project)
        fake.user_label(raw["id"], cfg.labels["hold"], add=False)
        run(project)
    assert len(dependency_comments(fake, raw)) == 1


def test_a_complete_analysis_waits_with_a_comment_and_the_analysis_phase(project, fake):
    cfg = project.cfg
    blocker = fake.add_card(cfg.lists["review"], "Blocker")
    raw = waiting_task(project, fake, blocker, stage="analysis")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="analysis",
                          analysis={"step": "complete", "selected": {}, "files": {}}))
    run(project)
    run(project)
    assert len(dependency_comments(fake, raw)) == 1
    assert dispatcherstate.load(project.paths).dependency_details[raw["id"]]["phase"] == "analysis"


def test_an_attachment_on_a_question_card_makes_no_wait(project, fake):
    cfg = project.cfg
    blocker = fake.add_card(cfg.lists["review"], "Blocker")
    raw = waiting_task(project, fake, blocker)
    fake.user_label(raw["id"], cfg.labels["question"])
    run(project)
    assert not dependency_comments(fake, raw)
    assert raw["id"] not in dispatcherstate.load(project.paths).dependency_details


def test_dependency_comment_omits_pending_target_without_forgetting_it(project, fake, monkeypatch):
    cfg = project.cfg
    first = fake.add_card(cfg.lists["blocked"], "First blocker")
    raw = waiting_task(project, fake, first)
    run(project)
    fake.user_archive(first["id"])  # forces an individual target read
    original = type(project.board).card

    def card(self, ident, fresh):
        if ident == first["shortLink"]:
            raise KankanError(Status.NETWORK_ERROR, "timeout")
        return original(self, ident, fresh)

    monkeypatch.setattr(type(project.board), "card", card)
    second = fake.add_card(cfg.lists["blocked"], "Second blocker")
    fake.add_attachment(raw["id"], second["url"])
    run(project)
    _, latest = dependency_comments(fake, raw)
    assert second["shortLink"] in latest and first["shortLink"] not in latest
    with fake.lock:
        fake.state["cards"][first["id"]]["closed"] = False
    monkeypatch.setattr(type(project.board), "card", original)
    run(project)
    assert len(dependency_comments(fake, raw)) == 2


def done_and_blocked_cards(project, fake, *titles):
    lists = project.cfg.lists
    return [fake.add_card(lists[key], title) for key, title in titles]


def name_of(fake, card):
    return fake.state["cards"][card["id"]]["name"]


def test_one_cycle_removes_leftover_prefixes_in_done_and_blocked(project, fake):
    """done-prefix F§4 check 4: a regular poll cleans `Done` and `Blocked`; a second one writes no title."""
    done, blocked = done_and_blocked_cards(project, fake, ("done", "\U0001F477 A"), ("blocked", "\u26aa B"))
    assert run(project).errors == {}
    assert (name_of(fake, done), name_of(fake, blocked)) == ("A", "B")
    writes = len([r for r in fake.requests if r[0] == "PUT"])
    assert run(project).errors == {}
    assert len([r for r in fake.requests if r[0] == "PUT"]) == writes


def test_leftover_cleanup_keeps_the_mark_and_the_users_lists(project, fake):
    """done-prefix F§4 check 5: the leftover cleanup keeps `✅ ` in `Done`, also beside a removed state prefix, and
    does not touch a user list. In a whole cycle the normalization step then removes the `✅ ` (workflow T§6)."""
    done_mark, done_both = done_and_blocked_cards(project, fake, ("done", "\u2705 C"), ("done", "\u2705 \U0001F477 E"))
    mine = fake.add_list(project.cfg.board_id, "Mine")
    user_card = fake.add_card(mine["id"], "\U0001F477 D")
    dispatcher.remove_stale_prefixes(project, project.board.snapshot(LIVE), lambda card_id: False)
    assert name_of(fake, done_mark) == "\u2705 C"
    assert name_of(fake, done_both) == "\u2705 E"
    assert name_of(fake, user_card) == "\U0001F477 D"
    assert run(project).errors == {}
    assert [name_of(fake, card) for card in (done_mark, done_both, user_card)] == ["C", "E", "\U0001F477 D"]


def test_leftover_cleanup_leaves_a_done_card_held_by_a_live_instance(project, fake):
    """done-prefix F§4 check 6: the prefix stays while a running instance holds the card."""
    card = fake.add_card(project.cfg.lists["done"], "\U0001F477 Held")
    fd = idle_instance(project, "integration-claude-1")
    try:
        store(project, Record(card=card["id"], short=card["shortLink"], stage="done",
                              holder="integration-claude-1", holder_type=CLAUDE))
        assert run(project).errors == {}
        assert name_of(fake, card) == "\U0001F477 Held"
    finally:
        close_all([fd])


@pytest.mark.parametrize("change", ["archived", "moved"])
def test_leftover_cleanup_requires_the_card_open_and_in_its_snapshot_list(project, fake, change):
    """done-prefix T§3: a card archived or moved between the snapshot and the live read is left alone."""
    card = fake.add_card(project.cfg.lists["done"], "\U0001F477 Gone")
    snapshot = project.board.snapshot(LIVE)
    if change == "archived":
        fake.user_archive(card["id"])
    else:
        fake.user_move(card["id"], project.cfg.lists["blocked"])
    assert dispatcher.remove_stale_prefixes(project, snapshot, lambda card_id: False) == []
    assert name_of(fake, card) == "\U0001F477 Gone"


# ---------------------------------------------------------------------- disabled harnesses (harness-enable F§3, F§11 test 11)

CODEX = "codex-gpt61sol-high"


def test_unserved_phase_waits_and_a_card_is_taken_after_enabling(project, fake):
    """harness-enable F§11 test 11: with every harness of `integration` disabled the card waits with
    `no agent type enabled`; once one has a type in force again, the same card is taken."""
    from tests.test_choose_type import write_card_values
    write_card_values(project, "integration", {"claude": None})
    raw = fake.add_card(project.cfg.lists["integration"], "Integrate")
    report = run(project)
    assert report.reasons.get(raw["id"]) == dispatcher.NO_TYPE
    assert not report.assignments
    write_card_values(project, "integration", {"claude": CLAUDE})
    report = run(project)
    [assignment] = report.assignments
    assert (assignment.card, assignment.type.name) == (raw["id"], CLAUDE)
    assert raw["id"] not in report.reasons


def test_disabled_harness_idle_exits_while_its_holder_keeps_the_card_and_label_is_removed(project, fake):
    """harness-enable F§11 tests 2 and 3: an idle instance of a disabled harness is asked to exit; the instance
    holding a card is not, and an unheld card loses the implementer label of the disabled type."""
    from tests.test_choose_type import write_card_values
    project.cfg.agents["phases"]["impl"].append({"type": CODEX, "max": 1})
    save_config(project.paths, project.cfg)
    write_card_values(project, "impl", {"codex": None})
    fds = [idle_instance(project, "impl-codex-1", CODEX), idle_instance(project, "impl-codex-2", CODEX)]
    held = fake.add_card(project.cfg.lists["impl"], "Held")
    store(project, Record(card=held["id"], short=held["shortLink"], stage="impl", holder="impl-codex-2", holder_type=CODEX,
                          assignment="a" * 16, held="active", session="session"))
    unheld = fake.add_card(project.cfg.lists["impl"], "Back")
    label = fake.add_label(project.cfg.board_id, CODEX, "orange")
    fake.user_label(unheld["id"], label["id"])
    store(project, Record(card=unheld["id"], short=unheld["shortLink"], stage="impl", implementer_type=CODEX))
    try:
        report = run(project)
        assert "impl-codex-1" in report.stopped and stop_requested(project, "impl-codex-1")
        assert not stop_requested(project, "impl-codex-2")
        assert record_of(project, held["id"]).holder == "impl-codex-2"
        assert (unheld["id"], "implementer_label_removed") in report.unheld
        assert label["id"] not in fake.state["cards"][unheld["id"]]["idLabels"]
        assert record_of(project, unheld["id"]).implementer_type is None
    finally:
        close_all(fds)


# ---------------------------------------------------------------------- usage readings (harness-usage T§6, T§10)

class Readings:
    """A fake ``usage.read`` with a virtual clock: ``used`` percent of both windows; ``gate`` holds a reading back."""

    def __init__(self, offset):
        self.offset = offset
        self.count = 0
        self.used = 10.0
        self.reset = None
        self.error = None
        self.gate = threading.Event()
        self.gate.set()

    def __call__(self, adapter):
        self.count += 1
        assert self.gate.wait(30)
        if self.error is not None:
            raise self.error
        window = {"name": "5h", "used": self.used, "resets_at": self.reset}
        return {"short": window, "week": {**window, "name": "week"}}

    def finish(self):
        for thread in list(usage._RUNNING.values()):
            thread.join(30)
            assert not thread.is_alive()


@pytest.fixture
def readings(project, monkeypatch, virtual_time):
    """Usage readings on (the other preflight work stays off), none in the background."""
    fake_reader = Readings(virtual_time)
    started = datetime.now(timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: started + timedelta(seconds=virtual_time[0]))
    monkeypatch.setattr(usage, "_skipped", lambda: False)
    monkeypatch.setattr(usage, "read", fake_reader)
    monkeypatch.setattr(usage, "refresh_due", lambda project: None)
    for name, value in (("_RUNNING", {}), ("_DISABLED", set()), ("_STEPS", {})):
        monkeypatch.setattr(usage, name, value)
    yield fake_reader
    fake_reader.gate.set()
    fake_reader.finish()


def assigned_cards(report):
    return [assignment.card for assignment in report.assignments]


def test_a_card_waits_for_the_usage_and_is_assigned_in_the_next_cycle(project, fake, readings, monkeypatch):
    events = []
    log = project.log
    monkeypatch.setattr(project, "log", lambda event, **data: (events.append((event, data)), log(event, **data)))
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    report = run(project)
    assert report.reasons[raw["id"]] == dispatcher.READING_USAGE and not report.assignments
    readings.finish()
    assert dispatcher.readings_ended(project, report)
    report = run(project)
    assert assigned_cards(report) == [raw["id"]] and readings.count == 1
    [event] = [data for name, data in events if name == "assigned"]
    assert event["usage"] == {CLAUDE: {"free": False, "short_left": 90.0, "short_reset": None, "week_left": 90.0,
                                       "week_reset": None}}
    assert not dispatcher.readings_ended(project, report)  # this step asked for none


def test_a_card_a_free_type_takes_needs_no_reading(project, fake, readings, monkeypatch):
    monkeypatch.setattr(model_catalog, "cost", lambda adapters, agent_type: "free")
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    report = run(project)
    assert assigned_cards(report) == [raw["id"]] and readings.count == 0
    assert not usage.requested(project)


def test_a_card_waiting_for_a_slow_reading_is_assigned_within_a_minute(project, fake, readings, monkeypatch,
                                                                       virtual_time):
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    readings.gate.clear()
    advance = clock.sleep

    def sleep(seconds):
        advance(seconds)
        if virtual_time[0] >= usage.READ_SECONDS:
            readings.gate.set()
            readings.finish()
    monkeypatch.setattr(clock, "sleep", sleep)
    actor = dispatcher.occupy_lease(project)
    started = clock.monotonic()
    for _ in range(12):
        report = dispatcher.cycle(project, actor, start=Starts())
        if report.assignments:
            break
        assert report.reasons[raw["id"]] == dispatcher.READING_USAGE
        dispatcher.wait_next_cycle(project, actor, report)
    assert assigned_cards(report) == [raw["id"]] and readings.count == 1
    assert clock.monotonic() - started < 60


def test_the_wait_ends_early_only_for_requested_readings(project, fake, readings, virtual_time):
    actor = dispatcher.occupy_lease(project)
    from kankan import turbo
    seconds = turbo.poll_interval(project, "wait_poll_seconds")

    def waited(report):
        before = virtual_time[0]
        dispatcher.wait_next_cycle(project, actor, report)
        return virtual_time[0] - before
    assert waited(dispatcher.cycle(project, actor, start=Starts())) >= seconds - 1  # nothing asked for
    fake.add_card(project.cfg.lists["impl"], "Card")
    readings.gate.clear()
    report = dispatcher.cycle(project, actor, start=Starts())
    assert not dispatcher.readings_ended(project, report)  # still running
    assert waited(report) >= seconds - 1
    readings.gate.set()
    readings.finish()
    assert waited(report) == 0
    # an earlier request ends no wait after a cycle that failed before or in its dispatch step
    assert not dispatcher.readings_ended(project, None)
    failed = dispatcher.CycleReport(steps=["read", "dispatch"], errors={"dispatch": "boom"})
    assert not dispatcher.readings_ended(project, failed)
    assert not dispatcher.readings_ended(project, dispatcher.CycleReport(steps=["read"]))


def test_a_disabled_reading_still_lets_the_harness_take_cards(project, fake, readings):
    readings.error = usage.UsageDisabled("the command was taken as a prompt")
    first = fake.add_card(project.cfg.lists["impl"], "Card")
    assert run(project).reasons[first["id"]] == dispatcher.READING_USAGE
    readings.finish()
    assert assigned_cards(run(project)) == [first["id"]]
    second = fake.add_card(project.cfg.lists["review"], "Second")
    readings.offset[0] += 10 * usage.FRESH_SECONDS
    assert assigned_cards(run(project)) == [second["id"]] and readings.count == 1


def test_a_long_cycle_does_not_ask_again_in_the_next_step_only(project, fake, readings):
    first = fake.add_card(project.cfg.lists["impl"], "Card")
    run(project)
    readings.finish()
    readings.offset[0] += 2 * usage.FRESH_SECONDS
    assert assigned_cards(run(project)) == [first["id"]] and readings.count == 1
    second = fake.add_card(project.cfg.lists["review"], "Second")
    assert run(project).reasons[second["id"]] == dispatcher.READING_USAGE
    readings.finish()
    assert readings.count == 2


def test_the_recheck_keeps_the_usage_of_the_walk(project, fake, readings, monkeypatch):
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    actor = dispatcher.occupy_lease(project)
    snapshot = project.board.snapshot(LIVE)
    ctx = dispatcher.context(project, snapshot)
    ctx = replace(ctx, usage=usage.UsageView(ctx.usage.now))
    monkeypatch.setattr(usage, "view",
                        lambda project: usage.UsageView(ctx.usage.now, {}, frozenset(["claude"])))
    chosen = dispatcher.decide(snapshot.cards[raw["id"]], "impl", ctx).result
    assert dispatcher.assign(project, snapshot.cards[raw["id"]], "impl", chosen, actor, ctx) is not None


def test_a_used_up_harness_takes_the_card_after_its_reset(project, fake, readings):
    raw = fake.add_card(project.cfg.lists["impl"], "Card")
    readings.used, readings.reset = 100.0, clock.now().timestamp() + 600
    run(project)
    readings.finish()
    report = run(project)
    assert report.reasons[raw["id"]].startswith("claude allowance used up, resets ")
    readings.used, readings.reset = 10.0, None
    readings.offset[0] += 601
    assert run(project).reasons[raw["id"]] == dispatcher.READING_USAGE
    readings.finish()
    assert assigned_cards(run(project)) == [raw["id"]]


def test_a_failing_background_reading_does_not_stop_the_login_coordination(project, monkeypatch):
    coordinated = []

    def fail(project):
        raise RuntimeError("boom")
    monkeypatch.setattr(usage, "refresh_due", fail)
    monkeypatch.setattr(dispatcher.login, "coordinate", lambda *args, **kwargs: coordinated.append(1))
    assert "settings" not in run(project).errors and coordinated == [1]


# ---------------------------------------------------------------------- global pause (global-pause T§5)

PAUSE_CLAUDE = {"claude": {"always": {"until": None, "name": None}}}


def both_types(project):
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}, {"type": CODEX, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)


def tick_command(fake, project, name, ticked=True):
    """The user's tick of an item of the `Global Commands` card."""
    card_id = next(c["id"] for c in fake.state["cards"].values() if c["name"].removeprefix(prefix.FAST_POLL) == boardconfig.GLOBAL_TITLE)
    item = next(item for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == "Commands"
                for item in c["checkItems"] if item["name"] == name)
    fake.user_tick_check_item(card_id, item["id"], ticked)


def sent_back(project, fake, title, **record):
    """An unheld card in `Implementation` with the implementer label of CLAUDE."""
    raw = fake.add_card(project.cfg.lists["impl"], title)
    label = next((found for found in fake.state["labels"].values() if found["name"] == f"impl: {CLAUDE}"), None) \
        or fake.add_label(project.cfg.board_id, f"impl: {CLAUDE}", "orange")
    fake.user_label(raw["id"], label["id"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", implementer_type=CLAUDE, **record))
    return raw, label["id"]


@pytest.mark.parametrize("record", [{}, {"review_cycle": 1}], ids=["waiting", "sent back by a reviewer"])
def test_paused_harness_loses_the_implementer_label(project, fake, record):
    both_types(project)
    raw, label = sent_back(project, fake, "Back", **record)
    globalcommands.save(project.paths, PAUSE_CLAUDE)
    report = run(project)
    assert (raw["id"], "implementer_label_removed") in report.unheld
    assert label not in fake.state["cards"][raw["id"]]["idLabels"]
    assert record_of(project, raw["id"]).holder_type == CODEX


def test_a_held_card_goes_on_while_its_harness_is_paused(project, fake):
    both_types(project)
    raw, label = sent_back(project, fake, "Held", holder="impl-claude-1", holder_type=CLAUDE, assignment="a" * 16,
                           held="active", session="session")
    globalcommands.save(project.paths, PAUSE_CLAUDE)
    report = run(project)
    assert (raw["id"], "implementer_label_removed") not in report.unheld
    assert label in fake.state["cards"][raw["id"]]["idLabels"]
    assert record_of(project, raw["id"]).holder == "impl-claude-1"


def test_tick_pauses_and_untick_resumes_within_one_cycle(project, fake):
    """global-pause F§3: with `only use claude` the card waits while Claude is ticked and is taken in the cycle that
    sees the untick."""
    both_types(project)
    run(project)
    tick_command(fake, project, "pause claude")
    raw = fake.add_card(project.cfg.lists["impl"], "Only claude")
    add_item(project, raw["id"], checklists.WORKFLOW, "only use claude for implementation", True)
    report = run(project)
    assert report.reasons[raw["id"]] == "claude paused"
    assert record_of(project, raw["id"]) is None
    tick_command(fake, project, "pause claude", False)
    run(project)
    assert record_of(project, raw["id"]).holder_type == CLAUDE


def test_excluding_a_begun_cards_harness_leaves_it_with_its_agent(project, fake):
    """excluded-agents F§8 test 11: only a card the agent has not begun is given back."""
    both_types(project)
    run(project)
    raw = fake.add_card(project.cfg.lists["impl"], "Begun")
    run(project)
    value = project.refs.read(card_ref(raw["id"]))
    record = Record.from_blob(value.meta).evolve(held="active", session="session")
    assert project.refs.update(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()), value.oid)
    holder, holder_type = record.holder, record.holder_type
    add_item(project, raw["id"], checklists.WORKFLOW,
             f"do not use {holder_type.split('-', 1)[0]} for implementation", True)
    run(project)
    record = record_of(project, raw["id"])
    assert (record.holder, record.holder_type) == (holder, holder_type)


# ---------------------------------------------------------------------- the usage reserve (usage-reserve T§5-§9)

RESERVED_TEXT = "part of the usage allowance is reserved"
DAY = 86400


@pytest.fixture
def later(monkeypatch, virtual_time):
    """A clock that the test moves: ``later[0]`` seconds after the start."""
    started = datetime.now(timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: started + timedelta(seconds=virtual_time[0]))
    return virtual_time


def reading(project, harness, short=85.0, short_in=7200, week=20.0, week_in=3 * DAY, age=0):
    """A reading of ``harness``, ``age`` seconds old: the used percentages and the seconds to each reset (None when
    not reported). Returns the two reset times."""
    at = clock.now().timestamp() - age
    resets = [None if seconds is None else int(clock.now().timestamp()) + seconds for seconds in (short_in, week_in)]
    adapter = boardsettings.adapters_for(project)[harness]
    usage._store(usage.cache_key(adapter), {"short": {"name": "5h", "used": short, "resets_at": resets[0]},
                                            "week": {"name": "week", "used": week, "resets_at": resets[1]},
                                            "at": at, "tried_at": at, "error": None})
    return resets


def reserve_item(harness, limit=80):
    return f"reserve {harness} usage above {limit}%"


def tick_reserve(project, fake, *harnesses):
    """The cycle that creates the items of the `Global Commands` card, then the user's ticks."""
    run(project)
    for harness in harnesses:
        tick_command(fake, project, reserve_item(harness))


def reserve_comments(fake, raw):
    return comments_with(fake, raw["id"], RESERVED_TEXT)


def waiting_card(project, fake, list_name="impl", title="Card"):
    return fake.add_card(project.cfg.lists[list_name], title)


def release(project, fake, raw):
    """The agent of ``raw`` is done with it: the card leaves the phases and nobody holds it."""
    fake.user_move(raw["id"], project.cfg.lists["done"])
    value = project.refs.read(card_ref(raw["id"]))
    record = Record.from_blob(value.meta).evolve(holder=None, holder_type=None, assignment=None, held=None)
    assert project.refs.update(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()), value.oid)


@pytest.mark.parametrize("short, short_in, week, week_in, holds", [
    (85, 7200, 40, 3 * DAY, True), (85, 1500, 40, 3 * DAY, False), (85, 1500, 82, 3 * DAY, True),
    (50, 7200, 90, 2700, False), (85, 1500, 95, 2400, False)])
def test_a_card_waits_exactly_when_a_row_of_the_table_holds_the_reserve(project, fake, short, short_in, week,
                                                                        week_in, holds):
    """usage-reserve F§8 test 3."""
    reading(project, "claude", short, short_in, week, week_in)
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    report = run(project)
    if holds:
        assert not report.assignments and report.reasons[raw["id"]].startswith("claude usage reserved above 80%")
    else:
        assert assigned_cards(report) == [raw["id"]] and not reserve_comments(fake, raw)


def test_one_comment_for_a_reserved_wait_over_cycles_and_a_restart_until_the_item_is_unticked(project, fake):
    """usage-reserve F§8 test 4."""
    reset, _ = reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    report = run(project)
    assert report.reasons[raw["id"]] == f"claude {messages.reserved_reason(80, reset - 1800)}"
    for _ in range(3):
        run(project)  # each takes the dispatcher's lease anew, as a restart does
    [comment] = reserve_comments(fake, raw)
    commands = next(c for c in fake.state["cards"].values() if c["name"].removeprefix(prefix.FAST_POLL) == boardconfig.GLOBAL_TITLE)
    assert f"- `claude`: reserved above 80%, 5h 85% used; takes new cards again from " \
        f"{messages.local_time(reset - 1800)}" in comment
    assert f"[Global Commands](https://trello.com/c/{commands['shortLink']})" in comment
    assert "`usage_limits` in `kankan.tune/config.local.properties`" in comment
    assert comment.split("\n\n`kankan:")[0].endswith(messages.RESERVE_COMMENT_FORCE)
    tick_command(fake, project, reserve_item("claude"), False)
    assert assigned_cards(run(project)) == [raw["id"]]
    assert len(reserve_comments(fake, raw)) == 1
    assert not dispatcherstate.load(project.paths).reserve_reported


@pytest.mark.parametrize("minutes, free_after", [(None, 7200 - 1800), (60, 7200 - 3600), (0, 7200)])
def test_the_reserve_ends_the_configured_time_before_the_reset(project, fake, later, minutes, free_after):
    """usage-reserve F§8 test 5: with 0 minutes only the reset itself ends it."""
    if minutes is not None:
        write_settings(project.main_checkout, {"usage_reserve_short_minutes": minutes})
    reset, week_reset = reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    end = reset - (30 if minutes is None else minutes) * 60
    later[0] = free_after - 120
    reading(project, "claude", short_in=reset - int(clock.now().timestamp()))
    report = run(project)
    assert report.reasons[raw["id"]] == f"claude {messages.reserved_reason(80, end)}"
    later[0] = free_after + 120
    reading(project, "claude", short_in=reset - int(clock.now().timestamp()))
    assert assigned_cards(run(project)) == [raw["id"]]


def test_no_comment_while_the_other_harness_is_busy_and_it_takes_the_card_when_free(project, fake):
    """usage-reserve F§8 test 6."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    first = waiting_card(project, fake, title="First")
    assert assigned_cards(run(project)) == [first["id"]]
    second = waiting_card(project, fake, title="Second")
    report = run(project)
    assert report.reasons[second["id"]].startswith("claude usage reserved above 80%")
    assert not reserve_comments(fake, second)
    release(project, fake, first)
    run(project)  # the released instance is idle, then removed, before the next card is given
    run(project)
    assert record_of(project, second["id"]).holder_type == CODEX


def test_one_comment_names_both_harnesses_when_the_busy_one_becomes_reserved_too(project, fake):
    """usage-reserve F§8 test 7."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude", "codex")
    first = waiting_card(project, fake, title="First")
    run(project)
    second = waiting_card(project, fake, title="Second")
    run(project)
    assert not reserve_comments(fake, second)
    reading(project, "codex", short=90, short_in=10800)
    run(project)
    run(project)
    [comment] = reserve_comments(fake, second)
    assert "- `claude`: reserved above 80%" in comment and "- `codex`: reserved above 80%, 5h 90% used" in comment
    assert record_of(project, first["id"]).holder_type == CODEX


def test_a_harness_reserved_after_the_comment_gets_a_second_one_naming_it(project, fake):
    """usage-reserve F§6: another comment only for a harness not named before."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude", "codex")
    add_item(project, (raw := waiting_card(project, fake))["id"], checklists.WORKFLOW,
             "do not use codex for implementation", True)
    run(project)
    [first] = reserve_comments(fake, raw)
    assert "codex" not in first
    reading(project, "codex", short=90)
    checklist = next(c for c in fake.state["checklists"].values()
                     if c["idCard"] == raw["id"] and c["name"] == checklists.WORKFLOW)
    fake.user_tick_check_item(raw["id"], checklist["checkItems"][-1]["id"], False)
    run(project)
    run(project)
    [_, second] = reserve_comments(fake, raw)
    assert "`codex`" in second and "`claude`" in second


def test_a_card_sent_back_loses_the_label_of_a_reserved_harness_and_another_takes_it(project, fake):
    """usage-reserve F§8 test 8."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    raw, label = sent_back(project, fake, "Back", review_cycle=1)
    report = run(project)
    assert (raw["id"], "implementer_label_removed") in report.unheld
    assert label not in fake.state["cards"][raw["id"]]["idLabels"]
    record = record_of(project, raw["id"])
    assert record.holder_type == CODEX


def test_a_card_restricted_to_the_reserved_harness_keeps_its_label_waits_and_is_commented(project, fake):
    """usage-reserve F§8 test 8, with `only use claude`."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    raw, label = sent_back(project, fake, "Back")
    add_item(project, raw["id"], checklists.WORKFLOW, "only use claude for implementation", True)
    report = run(project)
    assert (raw["id"], "implementer_label_removed") not in report.unheld and not report.assignments
    assert label in fake.state["cards"][raw["id"]]["idLabels"]
    assert len(reserve_comments(fake, raw)) == 1


@pytest.mark.parametrize("other", ["paused", "used up", "reserved", "single type"])
def test_the_label_stays_while_no_other_harness_can_take_over(project, fake, other):
    """usage-reserve T§6."""
    if other != "single type":
        both_types(project)
    reading(project, "claude")
    if other != "single type":
        reading(project, "codex", short={"paused": 10, "used up": 100, "reserved": 90}[other])
    tick_reserve(project, fake, "claude", *(["codex"] if other == "reserved" else []))
    if other == "paused":
        tick_command(fake, project, "pause codex")
    raw, label = sent_back(project, fake, "Back")
    report = run(project)
    assert (raw["id"], "implementer_label_removed") not in report.unheld and not report.assignments
    assert label in fake.state["cards"][raw["id"]]["idLabels"]
    assert record_of(project, raw["id"]).implementer_type == CLAUDE


@pytest.mark.parametrize("late", [False, True], ids=["ticked", "ticked before the live read"])
def test_a_ticked_card_keeps_the_label_of_a_reserved_harness(project, fake, monkeypatch, late):
    """force-start T§6: another harness could take over, but the tick starts the labelled type."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    raw, label = sent_back(project, fake, "Back")
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.FORCE_START, not late)
    if late:
        real = dispatcher._replaceable

        def tick_after_the_snapshot(card, labelled, ctx):
            found = real(card, labelled, ctx)
            if card.id == raw["id"] and found:
                [item] = [item for c in fake.state["checklists"].values() if c["idCard"] == card.id
                          for item in c["checkItems"] if item["name"] == checklists.FORCE_START]
                fake.user_tick_check_item(card.id, item["id"], True)
            return found
        monkeypatch.setattr(dispatcher, "_replaceable", tick_after_the_snapshot)
    report = run(project)
    assert (raw["id"], "implementer_label_removed") not in report.unheld
    assert label in fake.state["cards"][raw["id"]]["idLabels"]
    assert [(a.card, a.type.name) for a in report.assignments] == [(raw["id"], CLAUDE)]


def test_a_held_card_keeps_its_label_and_agent_when_the_reserve_begins_and_no_other_is_taken(project, fake):
    """usage-reserve F§8 test 12."""
    project.cfg.agents = {"phases": {"impl": [{"type": CLAUDE, "max": 2}, {"type": CODEX, "max": 1}]}}
    save_config(project.paths, project.cfg)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    held, label = sent_back(project, fake, "At work", holder="impl-claude-1", holder_type=CLAUDE,
                            assignment="a" * 16, held="active", session="session")
    other = waiting_card(project, fake, title="Other")
    add_item(project, other["id"], checklists.WORKFLOW, "only use claude for implementation", True)
    report = run(project)
    assert not report.assignments
    assert label in fake.state["cards"][held["id"]]["idLabels"]
    assert record_of(project, held["id"]).holder == "impl-claude-1"
    assert record_of(project, other["id"]) is None


def test_a_reading_too_old_leaves_the_item_ticked_and_the_harness_free(project, fake):
    """usage-reserve F§8 test 13."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    run(project)
    reading(project, "claude", age=usage.KEEP_SECONDS + 60)
    assert assigned_cards(run(project)) == [raw["id"]]
    commands = next(c for c in fake.state["cards"].values() if c["name"].removeprefix(prefix.FAST_POLL) == boardconfig.GLOBAL_TITLE)
    assert items(fake, commands["id"], "Commands")[reserve_item("claude")] is True


def test_a_used_up_harness_waits_without_a_reserve_comment(project, fake):
    """usage-reserve F§8 test 14."""
    reading(project, "claude", short=100)
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    report = run(project)
    assert report.reasons[raw["id"]].startswith("claude allowance used up, resets ")
    assert not reserve_comments(fake, raw)


def test_a_card_in_integration_is_commented(project, fake):
    """usage-reserve F§6 in the integration phase."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake, "integration")
    run(project)
    assert len(reserve_comments(fake, raw)) == 1
    assert dispatcherstate.load(project.paths).reserve_reported[raw["id"]]["phase"] == "integration"


def test_the_comment_names_every_window_that_holds_and_omits_an_unknown_end(project, fake):
    """usage-reserve F§6."""
    reading(project, "claude", short=85.9, short_in=None, week=91, week_in=3 * DAY)
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    run(project)
    [comment] = reserve_comments(fake, raw)
    assert "- `claude`: reserved above 80%, 5h 85% used, week 91% used\n" in comment
    assert "takes new cards again" not in comment


@pytest.mark.parametrize("name", ["config.properties", "config.local.properties"])
def test_the_comment_names_the_file_that_sets_the_limit(project, fake, name):
    """usage-reserve T§9."""
    folder = project.main_checkout / "kankan.tune"
    folder.mkdir(exist_ok=True)
    (folder / name).write_text("usage_limits=claude: 70\n", encoding="utf-8")
    reading(project, "claude", short=75)
    run(project)
    tick_command(fake, project, reserve_item("claude", 70))
    raw = waiting_card(project, fake)
    run(project)
    [comment] = reserve_comments(fake, raw)
    assert f"`usage_limits` in `kankan.tune/{name}`" in comment and "reserved above 70%" in comment


def test_the_comment_has_no_link_with_two_global_commands_cards(project, fake):
    """usage-reserve T§9: the name alone."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    run(project)
    fake.add_card(project.cfg.lists["kankan"], boardconfig.GLOBAL_TITLE)
    raw = waiting_card(project, fake)
    run(project)
    [comment] = reserve_comments(fake, raw)
    assert "item on Global Commands," in comment


def test_a_card_that_left_its_list_and_waits_again_gets_a_new_comment(project, fake):
    """usage-reserve F§6: one comment per wait."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    run(project)
    fake.user_move(raw["id"], project.cfg.lists["done"])
    run(project)
    assert raw["id"] not in dispatcherstate.load(project.paths).reserve_reported
    fake.user_move(raw["id"], project.cfg.lists["impl"])
    run(project)
    assert len(reserve_comments(fake, raw)) == 2


@pytest.mark.parametrize("then", ["retried", "held", "only busy", "reserved too"])
def test_a_failed_comment_is_retried_only_while_the_card_still_waits_for_the_reserve(project, fake, monkeypatch, then):
    """usage-reserve T§9."""
    both_types(project)
    reading(project, "claude")
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude", "codex")
    raw = waiting_card(project, fake)
    add_item(project, raw["id"], checklists.WORKFLOW, "do not use codex for implementation", True)
    real = type(project.trello).comment_once

    def failing(self, card_id, text, op_id):
        raise KankanError(Status.NETWORK_ERROR, "down")
    monkeypatch.setattr(type(project.trello), "comment_once", failing)
    run(project)
    assert not reserve_comments(fake, raw)
    assert dispatcherstate.load(project.paths).reserve_reported[raw["id"]]["posted"] is False
    monkeypatch.setattr(type(project.trello), "comment_once", real)
    if then == "held":
        fake.user_label(raw["id"], project.cfg.labels["hold"])
    elif then != "retried":
        checklist = next(c for c in fake.state["checklists"].values()
                         if c["idCard"] == raw["id"] and c["name"] == checklists.WORKFLOW)
        fake.user_tick_check_item(raw["id"], checklist["checkItems"][-1]["id"], False)
        if then == "only busy":
            fake.add_card(project.cfg.lists["impl"], "Busy", pos=1)  # above: it takes Codex first
        else:
            reading(project, "codex", short=90)
    run(project)
    posted = reserve_comments(fake, raw)
    assert len(posted) == (0 if then in ("held", "only busy") else 1)
    assert record_of(project, raw["id"]) is None  # still waiting
    if then == "reserved too":
        assert "`codex`" in posted[0]


@pytest.mark.parametrize("entry", ["text", {"phase": "impl"}, {"phase": "impl", "op": "1", "posted": True, "named": 3}])
def test_a_malformed_reserve_entry_is_replaced_and_the_comment_is_posted(project, fake, entry):
    """usage-reserve T§9: it never stops the comments of the other cards."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    dispatcherstate.update(project.paths, lambda state: state.reserve_reported.update({raw["id"]: entry}))
    assert "reserve_reports" not in run(project).errors
    assert len(reserve_comments(fake, raw)) == 1


def test_a_dispatcher_that_lost_its_lease_posts_nothing(project, fake, monkeypatch):
    """usage-reserve T§9."""
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    steps = dispatcher.STEPS
    real = dict(steps)["reserve_reports"]

    def fenced(cycle):
        dispatcher.occupy_lease(project)
        real(cycle)
    monkeypatch.setattr(dispatcher, "STEPS", [(name, fenced if name == "reserve_reports" else step)
                                              for name, step in steps])
    run(project)
    assert not reserve_comments(fake, raw)
    assert not dispatcherstate.load(project.paths).reserve_reported


@pytest.mark.parametrize("status, commented", [("needed", False), ("timeout", False), ("failed", False),
                                               ("rejected", True)])
def test_a_pending_model_check_of_another_harness_holds_the_comment_back(project, fake, monkeypatch, status,
                                                                        commented):
    """usage-reserve F§6."""
    both_types(project)
    monkeypatch.setattr(boardsettings, "check_status",
                        lambda project, agent_type: status if agent_type.harness == "codex" else "ok")
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    run(project)
    assert bool(reserve_comments(fake, raw)) is commented


def test_a_logged_out_harness_does_not_hold_the_comment_back_even_with_a_pending_check(project, fake, monkeypatch):
    """usage-reserve F§6."""
    both_types(project)
    monkeypatch.setattr(boardsettings, "check_status",
                        lambda project, agent_type: "needed" if agent_type.harness == "codex" else "ok")
    monkeypatch.setattr(dispatcher.login, "out", lambda paths: {"codex"})
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    run(project)
    assert len(reserve_comments(fake, raw)) == 1


def test_no_comment_while_the_usage_of_another_harness_is_being_read(project, fake, readings):
    """usage-reserve F§6: the card waits for the reading."""
    both_types(project)
    reading(project, "claude")
    tick_reserve(project, fake, "claude")
    raw = waiting_card(project, fake)
    report = run(project)
    assert report.reasons[raw["id"]] == dispatcher.READING_USAGE and not reserve_comments(fake, raw)


# ---------------------------------------------------------------------- question cards take any free slot (question-slots T§1)


def set_instance_state(project, name, value):
    def put(state):
        state.state = state.launcher_state = value
    instancestate.update_state(project.paths, name, put)


def maximum(project, count):
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": count}]
    save_config(project.paths, project.cfg)


def impl_card(project, fake, title, question=False, **record):
    """A task or question card at the bottom of `Implementation`, with a record when ``record`` is given."""
    raw = fake.add_card(project.cfg.lists["impl"], title)
    if question:
        fake.user_label(raw["id"], project.cfg.labels["question"])
    if record:
        store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl",
                              kind="question" if question else "task", **record))
    return raw["id"]


@pytest.fixture
def agents(project, fake):
    """Running instances: ``agents(n, state)`` starts `impl-claude-<n>`, holding an active card unless idle."""
    fds = []

    def start(number, state="working", question=False):
        name = f"impl-claude-{number}"
        fds.append(idle_instance(project, name))
        if state == "idle":
            return None
        set_instance_state(project, name, state)
        return impl_card(project, fake, f"Held by {name}", question, holder=name, holder_type=CLAUDE,
                         assignment=str(number) * 16, held="active", session="session")
    yield start
    close_all(fds)


def release_card(project, fake, card_id):
    """The agent's card is released and put on `HOLD`; its instance is idle."""
    record = record_of(project, card_id)
    value = project.refs.read(card_ref(card_id))
    released = record.evolve(holder=None, holder_type=None, held=None, assignment=None, session=None)
    assert project.refs.update(card_ref(card_id), project.refs.write_blob(released.to_dict()), value.oid)
    fake.user_label(card_id, project.cfg.labels["hold"])
    set_instance_state(project, record.holder, "idle")


def taken(report):
    return {a.card: a.instance for a in report.assignments}


def test_a_question_starts_a_third_instance_beside_a_waiting_and_a_working_one(project, fake, agents):
    """question-slots F§4 test 1."""
    maximum(project, 5)
    agents(1, "waitinguser")
    agents(2)
    task = impl_card(project, fake, "Task")
    question = impl_card(project, fake, "Why?", question=True)
    report = run(project)
    [assigned] = report.assignments
    assert (assigned.card, assigned.instance, assigned.new) == (question, "impl-claude-3", True)
    assert report.reasons[task] == f"type {CLAUDE} busy"


def test_waiting_questions_take_one_free_slot_each(project, fake, agents):
    """question-slots F§4 test 4."""
    maximum(project, 3)
    agents(1)
    first, second, third = [impl_card(project, fake, f"Why {n}?", question=True) for n in range(3)]
    report = run(project)
    assert taken(report) == {first: "impl-claude-2", second: "impl-claude-3"}
    assert all(a.new for a in report.assignments)
    assert report.reasons[third] == dispatcher.MAX_REACHED


def test_a_question_goes_to_the_idle_instance_before_a_new_one(project, fake, agents):
    """question-slots F§4 test 5."""
    maximum(project, 3)
    agents(1)
    agents(2, "idle")
    question = impl_card(project, fake, "Why?", question=True)
    report = run(project)
    [assigned] = report.assignments
    assert (assigned.card, assigned.instance, assigned.new) == (question, "impl-claude-2", False)
    assert project.refs.read(instance_ref("impl-claude-3")) is None


@pytest.mark.parametrize("question_first, slots, waiting", [
    (False, 2, dispatcher.MAX_REACHED),
    (True, 2, f"type {CLAUDE} busy"),
    (False, 3, None),
    (True, 3, f"type {CLAUDE} busy"),
], ids=["task above, one slot", "question above, one slot", "task above, two slots", "question above, two slots"])
def test_the_order_of_the_list_decides_between_a_task_card_and_a_question(project, fake, agents, question_first,
                                                                          slots, waiting):
    """question-slots F§4 test 7."""
    maximum(project, slots)
    agents(1, "waitinguser")
    cards = [impl_card(project, fake, "First", question_first), impl_card(project, fake, "Second", not question_first)]
    report = run(project)
    if waiting is None:
        assert taken(report) == {cards[0]: "impl-claude-2", cards[1]: "impl-claude-3"}
    else:
        assert taken(report) == {cards[0]: "impl-claude-2"}
        assert report.reasons[cards[1]] == waiting


@pytest.mark.parametrize("slots", [2, 1])
def test_a_question_takes_the_slot_of_a_released_instance(project, fake, agents, slots):
    """question-slots F§4 tests 2 (maximum 2: the other instance still works) and 3 (maximum 1)."""
    maximum(project, slots)
    held = agents(1)
    if slots == 2:
        held = agents(2, "waitinguser")
    question = impl_card(project, fake, "Why?", question=True)
    report = run(project)
    assert report.assignments == [] and report.reasons[question] == dispatcher.MAX_REACHED
    release_card(project, fake, held)
    assert taken(run(project)) == {question: f"impl-claude-{slots}"}


def test_a_task_card_waits_only_until_the_question_is_answered(project, fake, agents):
    """question-slots F§4 test 6."""
    maximum(project, 2)
    asked = agents(1, question=True)
    task = impl_card(project, fake, "Task")
    report = run(project)
    assert report.assignments == [] and report.reasons[task] == f"type {CLAUDE} busy"
    set_instance_state(project, "impl-claude-1", "waitinguser")
    assert taken(run(project)) == {task: "impl-claude-2"}
    assert record_of(project, asked).holder == "impl-claude-1"


@pytest.mark.parametrize("reassigned", [False, True], ids=["given back", "reassigned and answered"])
def test_a_question_given_back_takes_a_free_slot(project, fake, agents, reassigned):
    """question-slots F§2."""
    maximum(project, 2)
    agents(1)
    marker = {"qa_reassigned": {"at": "2000-01-01T00:00:00.000Z", "answered": True}} if reassigned else {}
    question = impl_card(project, fake, "Why?", question=True, holder=None, **marker)
    report = run(project)
    if reassigned:
        assert report.assignments == [] and report.reasons[question] == "awaiting question input"
        fake.user_comment(question, "And the other case?")
        report = run(project)
    assert taken(report) == {question: "impl-claude-2"}


@pytest.mark.parametrize("initial, expected_end, expected_steps", [
    (False, 4, [3]),
    (True, 12, [2, 8]),
])
def test_wait_recalculates_intervals_when_turbo_changes(project, monkeypatch, virtual_time,
                                                        initial, expected_end, expected_steps):
    from kankan import fastpoll_titles, turbo
    write_settings(project.main_checkout, {"wait_poll_seconds": 12, "fast_poll_seconds": 6})
    monkeypatch.setattr(clock, "monotonic", lambda: virtual_time[0])
    monkeypatch.setattr(turbo, "is_active", lambda project, now=None: initial if virtual_time[0] < 3 else not initial)
    monkeypatch.setattr(fastpoll_titles, "next_due_at", lambda project: None)
    steps = []
    monkeypatch.setattr(dispatcher, "_fast_step", lambda project, actor: steps.append(virtual_time[0]))
    dispatcher.wait_next_cycle(project, None, None)
    assert virtual_time[0] == expected_end
    assert steps == expected_steps


def test_title_fast_step_uses_interval_at_each_step(project, monkeypatch, virtual_time):
    from kankan import fastpoll_titles, turbo
    write_settings(project.main_checkout, {"wait_poll_seconds": 12, "fast_poll_seconds": 6})
    monkeypatch.setattr(clock, "monotonic", lambda: virtual_time[0])
    monkeypatch.setattr(turbo, "is_active", lambda project, now=None: virtual_time[0] < 3)
    monkeypatch.setattr(fastpoll_titles, "next_due_at", lambda project: 0.0)
    steps = []
    monkeypatch.setattr(dispatcher, "_fast_step", lambda project, actor: steps.append(virtual_time[0]))
    next_title = dispatcher.wait_next_cycle(project, None, None)
    assert steps == [1, 3, 9]
    assert next_title == 15


def test_unheld_fast_poll_window_wakes_the_dispatcher_early(project, monkeypatch, virtual_time):
    from kankan import fastpoll, fastpoll_titles, turbo
    write_settings(project.main_checkout, {"wait_poll_seconds": 30, "fast_poll_seconds": 3})
    monkeypatch.setattr(clock, "monotonic", lambda: virtual_time[0])
    monkeypatch.setattr(turbo, "is_active", lambda project, now=None: False)
    monkeypatch.setattr(fastpoll, "needs_dispatcher_cycle", lambda project: True)
    monkeypatch.setattr(fastpoll_titles, "next_due_at", lambda project: None)
    steps = []
    monkeypatch.setattr(dispatcher, "_fast_step", lambda project, actor: steps.append(virtual_time[0]))
    dispatcher.wait_next_cycle(project, None, None)
    assert virtual_time[0] == 3
    assert steps == []


@pytest.mark.parametrize("status", [401, 403])
def test_cycle_survives_plugin_discovery_permission_refusal(project, fake, status):
    from kankan import fastpoll

    fake.inject("GET", r"/1/boards/[^/]+/plugins$", str(status), times=10)
    run(project)
    assert fastpoll._load(project)["plugins_unsupported_logged"]


def test_cycle_continues_settings_after_refused_activity(project, monkeypatch):
    from kankan import fastpoll

    original_poll = boardsettings.poll
    calls = []

    def poll(*args, **kwargs):
        calls.append(True)
        return original_poll(*args, **kwargs)

    def refused(*args, **kwargs):
        raise KankanError(Status.CONFIG_ERROR, "activity refused")

    monkeypatch.setattr(project.board, "board_activity", refused)
    monkeypatch.setattr(boardsettings, "poll", poll)
    run(project)
    assert calls
    assert fastpoll.backing_off(project)


def test_due_title_runs_before_shortened_dispatcher_deadline(project, monkeypatch, virtual_time):
    from kankan import fastpoll, fastpoll_titles, turbo

    write_settings(project.main_checkout, {"wait_poll_seconds": 30, "fast_poll_seconds": 3})
    monkeypatch.setattr(clock, "monotonic", lambda: virtual_time[0])
    monkeypatch.setattr(turbo, "is_active", lambda project, now=None: False)
    monkeypatch.setattr(fastpoll, "needs_dispatcher_cycle", lambda project: True)
    monkeypatch.setattr(fastpoll_titles, "next_due_at", lambda project: 0.0)
    steps = []
    monkeypatch.setattr(dispatcher, "_fast_step", lambda project, actor: steps.append(virtual_time[0]))
    dispatcher.wait_next_cycle(project, None, None)
    assert steps == [1]
    assert virtual_time[0] == 3


@pytest.mark.parametrize("source", ["settings_read", "settings_step", "board_read"])
def test_dispatcher_transient_errors_back_off_open_windows(project, monkeypatch, source):
    from kankan import fastpoll
    from kankan.project import Project

    window = fastpoll.Window("workflow", fastpoll.WORKFLOW, "Implement feature", float("inf"))
    monkeypatch.setattr(fastpoll, "windows", lambda project: [window])
    error = KankanError(Status.NETWORK_ERROR, "offline")

    def fail(_cycle):
        raise error

    if source == "settings_read":
        monkeypatch.setattr(boardsettings, "poll", lambda project, **kwargs: error)
        assert "settings" not in run(project).errors
    elif source == "settings_step":
        steps = [(name, fail if name == "settings" else step) for name, step in dispatcher.STEPS]
        monkeypatch.setattr(dispatcher, "STEPS", steps)
        assert run(project).errors["settings"] == "offline"
    else:
        def finish_wait(project, actor, report, next_title):
            assert report is None
            assert fastpoll.backing_off(project)
            dispatcherstate.update(project.paths, lambda state: setattr(state, "stop_requested", True))
            return next_title

        monkeypatch.setattr(Project, "open", lambda cwd: project)
        monkeypatch.setattr(dispatcher, "cycle", lambda project, actor: fail(None))
        monkeypatch.setattr(dispatcher, "wait_next_cycle", finish_wait)
        assert dispatcher.main(str(project.paths.repo)) == 0
    assert fastpoll.backing_off(project)


@pytest.mark.parametrize("status", [401, 403])
def test_refused_activity_keeps_presence_acceleration(project, fake, monkeypatch, status):
    from time import time

    from kankan import fastpoll

    plugin = "kankan-test-powerup"
    write_settings(project.main_checkout, {"fast_poll_power_up_id": plugin, "turbo_mode": "no"})
    card = fake.add_card(project.cfg.lists["analysis"], "Open card")
    fake.user_label(card["id"], project.cfg.labels["hold"])
    fake.set_card_plugin_data(card["id"], plugin, {"presenceAt": time() * 1000})
    read_activity = project.board.board_activity

    def refuse_activity(*args, **kwargs):
        fake.inject("GET", r"/1/boards/[^/]+/actions$", str(status))
        return read_activity(*args, **kwargs)

    monkeypatch.setattr(project.board, "board_activity", refuse_activity)
    report = run(project)
    assert "settings" not in report.errors
    assert fastpoll._load(project)["unsupported"] is not None
    assert not fastpoll.backing_off(project)
    assert card["id"] in {window.card_id for window in fastpoll.windows(project)}
    assert fastpoll.needs_dispatcher_cycle(project)
