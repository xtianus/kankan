"""Reassigning a card whose holder is stalled by a usage limit (limit-reassign F§5), in-process with a fake tmux, the
fake board, real Git worktrees and virtual time."""
import dataclasses
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kankan import activation, admin, analysis, boardsettings, checklists, clock, dispatcher, faults, gitutil, instancestate, labels
from kankan import costs, limit_reassign, login, worktrees
from kankan.adapters import classify, load_adapter
from kankan.cards import Record
from kankan.config import save_config
from kankan.errors import KankanError
from kankan.refstore import card_ref
from tests.helpers import bind_project, enable_agy, enable_devin
from tests.launcher_fakes import FakeTmux, make_launcher, release
from tests.launcher_fakes import run_steps as launcher_steps

CLAUDE = "claude-opus55-medium"
IMPL_CLAUDE = "impl: claude-opus55-medium"  # the implementer label (workflow T§8.1)
CODEX = "codex-gpt61sol-high"
DEVIN = "devin-swe21-medium"
ITEM = limit_reassign.ITEM
RESUMED = "  ⎿  You've hit your session limit · resets 11pm\n❯ go on\n✶ Working… (3s · esc to interrupt)"


def run_steps(launcher, count):
    """Launcher steps, each followed by the dispatcher's pass that owns the board cleanup of a released card."""
    for _ in range(count):
        launcher_steps(launcher, 1)
        limit_reassign.converge(launcher.project)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    # No fast-poll windows: fastpoll uses wall-clock time.time(), not virtual_time, so under load it would add the
    # 🔥 indicator to the asserted card titles.
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, harness_ready_seconds=3,
                           fast_window_seconds=0)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 3}, {"type": CODEX, "max": 3}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def launchers(project):
    made = []

    def make(name="impl-claude-1", **kwargs):
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def held(project, fake, launcher, stage="impl", title="Task", kind="task", holder_type=CLAUDE):
    """A card ``launcher`` holds and works on (its card branch checked out by the activation)."""
    card = fake.add_card(project.cfg.lists[stage], title)
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, kind=kind, holder=launcher.instance,
                    holder_type=holder_type, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    launcher.fresh_agent = True
    run_steps(launcher, 4)
    assert launcher.state == "working"
    return card


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def label_names(fake, card_id):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card_id]["idLabels"]
            if l in fake.state["labels"]]


def offer_items(fake, card_id):
    return [item for checklist in fake.state["checklists"].values() if checklist["idCard"] == card_id
            for item in checklist["checkItems"] if item["name"] == ITEM]


def stall(launcher, steps=8):
    launcher.tmux.show("limit")
    run_steps(launcher, steps)
    assert launcher.state == "limited"


def tick(fake, card_id):
    [item] = offer_items(fake, card_id)
    fake.user_tick_check_item(card_id, item["id"])
    return item


def worktree(project, launcher):
    return project.paths.worktree_root / launcher.instance


def git(path, *args):
    return subprocess.run(["git", "-C", str(path), *args], capture_output=True, text=True, check=True).stdout.strip()


def test_offer_follows_the_stall_and_is_withdrawn_on_resume(project, fake, launchers):
    """F§5 test 1: a usage-limit stall with a held card adds the label and one unticked item; a later estimate keeps
    the same item; resuming removes the label and the unticked item. A login stall offers nothing."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    [item] = offer_items(fake, card["id"])
    assert item["state"] == "incomplete"
    assert [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    data = record_of(project, card["id"]).limit_reassign
    assert data["state"] == "offered" and data["item"] == item["id"]
    launcher.tmux.show("  ⎿  You've hit your session limit · resets 10pm")  # a new estimate, the same episode
    run_steps(launcher, 8)
    assert [i["id"] for i in offer_items(fake, card["id"])] == [item["id"]]
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 2)
    assert launcher.state == "working"
    assert offer_items(fake, card["id"]) == []
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    assert record_of(project, card["id"]).limit_reassign is None
    assert instancestate.load_state(project.paths, launcher.instance).limit_episode is None


def test_tick_saves_work_releases_and_redispatches(project, fake, launchers):
    """F§5 test 2: tracked edits and an untracked file are saved in one kankan WIP commit; the old worktree is clean and
    detached; the card stays where it is, loses its holder, prefix and implementer type; one comment names the
    commit; the old agent's session is fenced; the instance stays stalled without a card. On resumption the old
    conversation is retired and the instance becomes idle."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    tip = git(path, "rev-parse", "HEAD")
    (path / "README.md").write_text("changed\n")
    (path / "notes.txt").write_text("draft\n")
    old_session = launcher.held_lease.session
    position = fake.state["cards"][card["id"]]["pos"]
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    wip = git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")
    assert wip != tip
    assert git(project.paths.repo, "log", "-1", "--format=%an <%ae>|%s|%P", wip) == \
        f"kankan <kankan@localhost>|WIP: reassign {card['shortLink']}|{tip}"
    assert set(git(project.paths.repo, "show", "--name-only", "--format=", wip).split()) == {"README.md", "notes.txt"}
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []
    record = record_of(project, card["id"])
    assert record.holder is None and record.session is None and record.implementer_type is None
    assert record.limit_reassign is None  # the board cleanup ran and cleared the gate
    assert fake.state["cards"][card["id"]]["idList"] == project.cfg.lists["impl"]
    assert fake.state["cards"][card["id"]]["pos"] == position
    assert fake.state["cards"][card["id"]]["name"] == "Task"
    assert offer_items(fake, card["id"]) == []
    assert not [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")]
    comments = [c for c in fake.card_comments(card["id"]) if "given back for another agent" in c]
    assert len(comments) == 1 and wip in comments[0]
    assert launcher.task is None and launcher.state == "limited"
    assert launcher.held_lease.session != old_session
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"
    with pytest.raises(KankanError):
        from kankan import instances
        instances.verify_owner(project, launcher.instance, old_session)
    # the dispatcher may give the card to another type: the holder's harness is limited
    eligible = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
    assert dispatcher.workflow.eligibility(project.board.card(card["id"], limit_reassign.LIVE), record, "impl",
                                           eligible.snapshot, eligible) == "eligible"
    # resumption: the old conversation is retired and the instance becomes idle with a clean worktree
    (path / "late.txt").write_text("written by the old conversation\n")
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 2)
    assert launcher.state == "idle"
    assert worktrees.dirty_files(path) == [] and worktrees.detached(path)
    assert instancestate.load_state(project.paths, launcher.instance).limit_episode is None


def set_record(project, card_id, **changes):
    value = project.refs.read(card_ref(card_id))
    record = Record.from_blob(value.meta).evolve(**changes)
    assert project.refs.transaction([limit_reassign.Update(card_ref(card_id), project.refs.write_blob(record.to_dict()),
                                                           value.oid)])


def only_use(project, card_id, name):
    target = project.trello.create_checklist(card_id, checklists.WORKFLOW)
    return project.trello.create_check_item(target.id, name, True, card_id=card_id)


def comments_with(fake, card_id, text):
    return [c for c in fake.card_comments(card_id) if text in c]


def test_no_other_permitted_type_unticks_and_explains(project, fake, launchers):
    """F§5 test 4: only the holder's type is permitted: the item is unticked with one explanation and the holder stays.
    Permitting another type and ticking again reassigns, removing the implementer label in Implementation."""
    launcher = launchers()
    card = held(project, fake, launcher)
    restriction = only_use(project, card["id"], f"only use {CLAUDE} for implementation")
    stall(launcher)
    item = tick(fake, card["id"])
    run_steps(launcher, 12)
    [current] = offer_items(fake, card["id"])
    assert current["state"] == "incomplete"
    assert len(comments_with(fake, card["id"], "reassigning it needs an agent type other than")) == 1
    assert record_of(project, card["id"]).holder == launcher.instance
    project.trello.set_check_item(card["id"], restriction.id, False)
    assert IMPL_CLAUDE in label_names(fake, card["id"])  # the implementer label of the activation
    fake.user_tick_check_item(card["id"], item["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    assert IMPL_CLAUDE not in label_names(fake, card["id"])
    assert len(comments_with(fake, card["id"], "reassigning it needs an agent type other than")) == 1


def test_exclusions_refuse_then_allow_a_reassignment(project, fake, launchers):
    """excluded-agents F§8 test 10."""
    launcher = launchers()
    card = held(project, fake, launcher)
    exclusion = only_use(project, card["id"], "do not use codex for implementation")
    stall(launcher)
    item = tick(fake, card["id"])
    run_steps(launcher, 12)
    [current] = offer_items(fake, card["id"])
    assert current["state"] == "incomplete"
    refusal, = comments_with(fake, card["id"], "reassigning it needs an agent type other than")
    assert "the `do not use` and `only use` items of the card's `Workflow` checklist" in refusal
    assert record_of(project, card["id"]).holder == launcher.instance
    project.trello.set_check_item(card["id"], exclusion.id, False)
    fake.user_tick_check_item(card["id"], item["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    dispatcher.cycle(project, start=lambda *args: True)
    record = record_of(project, card["id"])
    assert (record.holder_type, record.held) == (CODEX, "assigned")


def test_conflicting_restrictions_permit_no_type(project, fake, launchers):
    """F§5 test 4: restrictions that permit no type at all keep the holder, like a single permitted type."""
    launcher = launchers()
    card = held(project, fake, launcher)
    only_use(project, card["id"], f"only use {CLAUDE} for implementation")
    only_use(project, card["id"], f"only use {CODEX} for implementation")
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 12)
    assert record_of(project, card["id"]).holder == launcher.instance
    assert [i["state"] for i in offer_items(fake, card["id"])] == ["incomplete"]


def test_stale_ticks_never_force_a_release(project, fake, launchers):
    """F§5 test 5: a tick read after the agent resumed is removed with the offer and the agent keeps its card; `HOLD`
    retires the offer, and removing it during the same stall offers a fresh unticked item."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    tick(fake, card["id"])
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 6)
    assert launcher.state == "working" and record_of(project, card["id"]).holder == launcher.instance
    assert offer_items(fake, card["id"]) == []
    stall(launcher)
    tick(fake, card["id"])
    fake.user_label(card["id"], project.cfg.labels["hold"])
    run_steps(launcher, 8)
    assert offer_items(fake, card["id"]) == [] and record_of(project, card["id"]).holder == launcher.instance
    fake.user_label(card["id"], project.cfg.labels["hold"], add=False)
    run_steps(launcher, 8)
    assert [i["state"] for i in offer_items(fake, card["id"])] == ["incomplete"]


def test_deleted_offer_declines_for_the_episode(project, fake, launchers):
    """limit-reassign T§1: an offered item the user deletes is a decline for the rest of the episode."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    [item] = offer_items(fake, card["id"])
    checklist = next(c for c in fake.state["checklists"].values() if item in c["checkItems"])
    project.trello.delete_check_item(checklist["id"], item["id"], card_id=card["id"])
    run_steps(launcher, 12)
    assert offer_items(fake, card["id"]) == [] and record_of(project, card["id"]).limit_reassign is None


def merge_in_progress(path):
    """A merge without commit of a side commit adding ``side.txt``."""
    env = {"GIT_INDEX_FILE": str(path / ".." / "side-index")}
    import os
    env = {**os.environ, **env}
    subprocess.run(["git", "-C", str(path), "read-tree", "HEAD"], env=env, check=True)
    blob = subprocess.run(["git", "-C", str(path), "hash-object", "-w", "--stdin"], input="side\n", text=True,
                          capture_output=True, check=True).stdout.strip()
    subprocess.run(["git", "-C", str(path), "update-index", "--add", "--cacheinfo", f"100644,{blob},side.txt"],
                   env=env, check=True)
    tree = subprocess.run(["git", "-C", str(path), "write-tree"], env=env, capture_output=True, text=True,
                          check=True).stdout.strip()
    side = git(path, "commit-tree", tree, "-p", "HEAD", "-m", "side")
    subprocess.run(["git", "-C", str(path), "merge", "--no-ff", "--no-commit", side], capture_output=True, check=True)
    assert worktrees.merge_in_progress(path)


def test_unfinished_merge_is_discarded_and_clean_worktree_needs_no_commit(project, fake, launchers):
    """F§5 test 3: an unfinished merge and its worktree changes are discarded, earlier commits survive and the
    comment reports the discard; a clean worktree is released without an empty WIP commit."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "kept.txt").write_text("kept\n")
    git(path, "add", "kept.txt")
    git(path, "commit", "-q", "-m", "earlier work")
    tip = git(path, "rev-parse", "HEAD")
    merge_in_progress(path)
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    branch = record_of(project, card["id"]).branch
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{branch}") == tip
    assert not worktrees.merge_in_progress(path) and worktrees.dirty_files(path) == [] and worktrees.detached(path)
    assert len(comments_with(fake, card["id"], "unfinished merge was discarded")) == 1
    other = launchers("impl-claude-2")
    clean = held(project, fake, other, title="Clean")
    clean_tip = git(worktree(project, other), "rev-parse", "HEAD")
    stall(other)
    tick(fake, clean["id"])
    run_steps(other, 8)
    clean_branch = record_of(project, clean["id"]).branch
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{clean_branch}") == clean_tip
    assert len(comments_with(fake, clean["id"], "had no uncommitted work")) == 1


@pytest.mark.parametrize("stage", ["review", "integration"])
def test_review_and_integration_keep_the_change_unchanged(project, fake, launchers, stage):
    """F§5 test 3: scratch edits in Review or Integration stay in a WIP commit, and a follow-up commit restores the
    branch contents from before it. In Integration two configured types suffice without restrictions."""
    launcher = launchers(f"{stage}-claude-1")
    card = held(project, fake, launcher, stage=stage)
    path = worktree(project, launcher)
    tip = git(path, "rev-parse", "HEAD")
    (path / "scratch.md").write_text("draft findings\n")
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    branch = record_of(project, card["id"]).branch
    restored = git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")
    wip = git(project.paths.repo, "rev-parse", f"{restored}^")
    assert git(project.paths.repo, "rev-parse", f"{wip}^") == tip
    assert git(project.paths.repo, "rev-parse", f"{restored}^{{tree}}") == git(project.paths.repo, "rev-parse",
                                                                                f"{tip}^{{tree}}")
    assert "scratch.md" in git(project.paths.repo, "show", "--name-only", "--format=", wip)
    [comment] = comments_with(fake, card["id"], "restores the branch contents")
    assert wip in comment and restored in comment
    assert not (path / "scratch.md").exists()


def test_already_merged_card_is_never_reassigned(project, fake, launchers):
    """F§2: a card already merged into its integration branch retires the offer; the normal closeout applies."""
    launcher = launchers("integration-claude-1")
    card = held(project, fake, launcher, stage="integration")
    stall(launcher)
    set_record(project, card["id"], merge="0" * 40)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert record_of(project, card["id"]).holder == launcher.instance
    assert offer_items(fake, card["id"]) == []


def test_revised_plan_wait_survives_the_reassignment(project, fake, launchers):
    """F§4: a revised plan awaiting approval keeps its request; the released card waits without an agent."""
    launcher = launchers()
    card = held(project, fake, launcher)
    plan = {"revised": True, "approval_requested_at": "2026-12-15T10:00:00.000Z", "path": "aiplans/x.md"}
    set_record(project, card["id"], plan=plan)
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.plan == plan
    ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
    live = project.board.card(card["id"], limit_reassign.LIVE)
    assert dispatcher.workflow.eligibility(live, record, "impl", ctx.snapshot, ctx) == "awaiting approval"


@pytest.mark.parametrize("point", ["limit_reassign_after_accept", "limit_reassign_after_wip",
                                   "limit_reassign_before_detached_journal", "limit_reassign_after_release"])
def test_interrupted_handover_completes_after_a_restart(project, fake, launchers, monkeypatch, point):
    """F§5 test 7: a crash during the handover is completed by the restarted launcher before anything else: the saved
    work survives, with one WIP commit and one comment, and the card is dispatched only once its gate is clear."""
    from kankan import instances
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    tip = git(path, "rev-parse", "HEAD")
    (path / "README.md").write_text("changed\n")
    stall(launcher)
    tick(fake, card["id"])
    monkeypatch.setenv("KANKAN_FAULT", point)
    with pytest.raises(faults.SimulatedCrash):
        run_steps(launcher, 8)
    monkeypatch.delenv("KANKAN_FAULT")
    record = record_of(project, card["id"])
    if point != "limit_reassign_after_release":
        assert record.limit_reassign["state"] == "accepted"
        ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
        live = project.board.card(card["id"], limit_reassign.LIVE)
        assert dispatcher.workflow.eligibility(live, record, "impl", ctx.snapshot, ctx) in ("held", "reassigning")
    instances.release(project, launcher.lease)
    launcher.lease = None
    again = make_launcher(project, launcher.instance)
    try:
        limit_reassign.recover(again)
        dispatcher.cycle(project, start=lambda project, name: True)
    finally:
        release(project, again)
    record = record_of(project, card["id"])
    assert record.limit_reassign is None and record.holder != launcher.instance  # released, then dispatched afresh
    branch = record.branch
    wip = git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")
    assert git(project.paths.repo, "rev-parse", f"{wip}^") == tip
    assert git(project.paths.repo, "rev-list", "--count", f"{tip}..{wip}") == "1"
    assert len(comments_with(fake, card["id"], "given back for another agent")) == 1
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []


def test_board_cleanup_interrupted_is_retried_by_the_dispatcher(project, fake, launchers, monkeypatch):
    """F§5 test 7: a crash before the comment leaves the gate set (no dispatch); the dispatcher's pass posts one
    comment and clears it."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    tick(fake, card["id"])
    monkeypatch.setenv("KANKAN_FAULT", "limit_reassign_before_comment")
    with pytest.raises(faults.SimulatedCrash):
        run_steps(launcher, 8)
    monkeypatch.delenv("KANKAN_FAULT")
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "released"
    ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
    live = project.board.card(card["id"], limit_reassign.LIVE)
    assert dispatcher.workflow.eligibility(live, record, "impl", ctx.snapshot, ctx) == "reassigning"
    report = dispatcher.cycle(project, start=lambda project, name: True)
    assert "limit_reassign" not in report.errors
    assert record_of(project, card["id"]).limit_reassign is None
    dispatcher.cycle(project, start=lambda project, name: True)
    assert len(comments_with(fake, card["id"], "given back for another agent")) == 1


def test_accepted_operation_fences_old_commands_and_admin_release(project, fake, launchers):
    """limit-reassign T§4, T§5: an accepted operation refuses the old agent's binding and `reset`."""
    from kankan import admin, agentcmds
    launcher = launchers()
    card = held(project, fake, launcher)
    record = record_of(project, card["id"])
    task = launcher.task
    assert agentcmds._bound(record, launcher.instance, launcher.held_lease.session, task)
    set_record(project, card["id"], limit_reassign={"op": "0" * 16, "state": "accepted"})
    record = record_of(project, card["id"])
    assert not agentcmds._bound(record, launcher.instance, launcher.held_lease.session, task)
    with pytest.raises(KankanError) as err:
        admin.reset(project, card["shortLink"])
    assert "reassignment" in err.value.message


def test_answered_question_waits_for_new_input_after_reassignment(project, fake, launchers, monkeypatch):
    """F§4, F§5 test 6: a question whose answer covers every input is released without a checkout change on a branch
    (no WIP, no card branch); its conversation goes and it waits unheld until a member comments again."""
    from tests.test_question_cards import answered_and_waiting, held_question
    launcher = launchers()
    card, agent = held_question(project, fake, launcher, monkeypatch)
    conversation = launcher.task["conversation"]
    answered_and_waiting(launcher, agent)
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.branch is None and record.conversation is None
    assert record.qa_reassigned is not None and record.limit_reassign is None
    assert len(comments_with(fake, card["id"], "question checkout was discarded")) == 1
    from kankan import qa
    assert conversation not in qa.conversations(project.paths)
    path = worktree(project, launcher)
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []

    def reason():
        ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
        live = project.board.card(card["id"], limit_reassign.LIVE)
        return dispatcher.workflow.eligibility(live, record_of(project, card["id"]), "impl", ctx.snapshot, ctx)
    assert reason() == "awaiting question input"
    fake.user_comment(card["id"], "And what about the other case?")
    assert reason() == "eligible"


def test_login_stall_offers_nothing(project, fake, launchers):
    """F§1, F§5 test 1: a login stall is no usage limit: no offer."""
    launcher = launchers()
    card = held(project, fake, launcher)
    launcher.tmux.show("logged_out")
    run_steps(launcher, 8)
    assert offer_items(fake, card["id"]) == [] and record_of(project, card["id"]).limit_reassign is None


def test_failed_handover_is_retried_live_without_a_restart(project, fake, launchers, monkeypatch):
    """A Git failure after the acceptance leaves the operation accepted and the card gated; the instance stays
    ``limited`` with its card, even if its agent resumes, and a later poll completes the handover."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    real_save = worktrees.save_wip
    calls = []

    def failing_save(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(["git"], 1)
        return real_save(*args, **kwargs)
    monkeypatch.setattr(worktrees, "save_wip", failing_save)
    for _ in range(4):
        run_steps(launcher, 1)
        if calls:
            break
    assert len(calls) == 1  # inspect the interrupted handover before its next retry
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
    assert launcher.task is not None
    assert len(comments_with(fake, card["id"], "keeps the request and tries")) == 1
    launcher.tmux.show(RESUMED)  # the old conversation resumes before the retry: no resumption of the gated card
    run_steps(launcher, 6)
    record = record_of(project, card["id"])
    assert len(calls) == 2 and record.holder is None and record.limit_reassign is None
    assert launcher.task is None and worktrees.detached(path) and worktrees.dirty_files(path) == []


def test_failed_release_read_is_retried_live(project, fake, launchers, monkeypatch):
    """A board failure on the release's live card read leaves the detached handover journalled; the next poll
    releases the card."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    tick(fake, card["id"])
    real_card = project.board.card
    failures = []

    def flaky_card(card_id, *args, **kwargs):
        record = record_of(project, card["id"])
        data = record.limit_reassign or {}
        if data.get("detached") and data.get("state") == "accepted" and not failures:
            failures.append(1)
            raise KankanError(limit_reassign.Status.INTERNAL_ERROR, "board unavailable")
        return real_card(card_id, *args, **kwargs)
    monkeypatch.setattr(project.board, "card", flaky_card)
    for _ in range(10):
        run_steps(launcher, 1)
        if failures:
            break
    assert failures and record_of(project, card["id"]).limit_reassign["state"] == "accepted"
    # the old conversation resumes and hits a new limit before the retry: it is not retired while the card is held
    launcher.tmux.show(RESUMED + "\n  \u23bf  You've hit your session limit \u00b7 resets 11pm\n\n\u276f \n")
    run_steps(launcher, 1)
    record = record_of(project, card["id"])
    assert launcher.state == "limited" and (record.holder is None) == (launcher.task is None)
    run_steps(launcher, 10)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None and launcher.task is None


def test_start_refuses_to_resume_a_card_whose_handover_cannot_complete(project, fake, launchers, monkeypatch):
    """T§3: a replay finding the card branch moved since the journal stops the start instead of resuming the
    task or overwriting the commit."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    monkeypatch.setenv("KANKAN_FAULT", "limit_reassign_after_accept")
    with pytest.raises(faults.SimulatedCrash):
        run_steps(launcher, 8)
    monkeypatch.delenv("KANKAN_FAULT")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "a commit made after the acceptance")
    head = git(path, "rev-parse", "HEAD")
    with pytest.raises(KankanError) as err:
        limit_reassign.recover(launcher)
    assert err.value.status is limit_reassign.Status.NEEDS_RECONCILIATION
    assert record_of(project, card["id"]).limit_reassign["state"] == "accepted"
    assert git(path, "rev-parse", "HEAD") == head


def test_agent_processes_are_stopped_through_the_handover_and_ended_at_retirement(project, fake, launchers,
                                                                                   monkeypatch):
    """The stop barrier with a real process tree: stopped while the Git steps and the release run, continued after,
    and ended when the old conversation resumes; a fresh agent then starts without a card."""
    from kankan import procutil
    launcher = launchers()
    card = held(project, fake, launcher)
    agent = subprocess.Popen(["sleep", "1000"])
    try:
        launcher.agent = agent
        stall(launcher)
        tick(fake, card["id"])
        seen = []
        real_save = worktrees.save_wip

        def watching_save(*args, **kwargs):
            seen.append(procutil.stopped(agent.pid))
            return real_save(*args, **kwargs)
        monkeypatch.setattr(worktrees, "save_wip", watching_save)
        (worktree(project, launcher) / "notes.txt").write_text("draft\n")
        spawned = []
        monkeypatch.setattr(launcher, "spawn_agent", lambda: spawned.append(1))
        run_steps(launcher, 8)
        assert seen == [True]
        assert record_of(project, card["id"]).holder is None
        assert agent.poll() is None and not procutil.stopped(agent.pid)  # continued, still stalled
        launcher.tmux.show(RESUMED)
        run_steps(launcher, 1)
        agent.wait(10)
        assert spawned == [1] and launcher.task is None and launcher.state == "starting"
    finally:
        if agent.poll() is None:
            agent.kill()
            agent.wait(5)


def test_each_resumed_stall_is_a_new_episode(project, fake, launchers):
    """Three stalls separated by resumption evidence on the screen alone (no poll saw a resume): each one is a new
    episode, so an older tick never carries over; a capture losing earlier limits lowers the baseline."""
    from kankan.adapters import Classification
    launcher = launchers()
    held(project, fake, launcher)
    ids = []
    for resumes in (0, 1, 2, 2):
        limit_reassign.observe_limit(launcher, Classification("limit", limit_resumes=resumes))
        ids.append(limit_reassign.episode(launcher)["id"])
    assert len(set(ids[:3])) == 3 and ids[3] == ids[2]
    limit_reassign.observe_limit(launcher, Classification("limit", limit_resumes=0))
    assert limit_reassign.episode(launcher) == {**limit_reassign.episode(launcher), "id": ids[2], "resumes": 0}
    limit_reassign.observe_limit(launcher, Classification("limit", limit_resumes=1))
    assert limit_reassign.episode(launcher)["id"] != ids[2]


def test_interrupted_discard_never_cleans_another_branch_at_the_same_tip(project, fake, launchers, monkeypatch):
    """Review 1 finding 1: the first discard times out; before the retry the worktree is switched to another branch
    at the same commit with an untracked file. The retry refuses: the file stays and the operation stays pending."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    merge_in_progress(path)
    stall(launcher)
    tick(fake, card["id"])
    real_discard = worktrees.discard_merge
    calls = []

    def failing_discard(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise subprocess.TimeoutExpired(["git"], 1)
        return real_discard(*args, **kwargs)
    monkeypatch.setattr(worktrees, "discard_merge", failing_discard)
    for _ in range(4):
        run_steps(launcher, 1)
        if calls:
            break
    assert len(calls) == 1  # inspect the interrupted handover before its next retry
    assert calls and record_of(project, card["id"]).limit_reassign["state"] == "accepted"
    git(path, "merge", "--abort")
    git(path, "checkout", "-q", "-b", "unrelated")
    (path / "precious.txt").write_text("keep\n")
    run_steps(launcher, 6)
    assert len(calls) >= 2 and (path / "precious.txt").read_text() == "keep\n"
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance


def _released_and_stalled(project, fake, launchers):
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert record_of(project, card["id"]).holder is None and launcher.task is None
    return launcher, card, path


def test_retirement_with_surviving_processes_restarts_before_any_new_work(project, fake, launchers, monkeypatch):
    """Review 1 finding 2: old processes survive the termination: no fresh agent, the marker stays, the worktree is
    reported pending, and the launcher exits; its next start cleans the old checkout before anything else."""
    from kankan import dirtyworktree, procutil
    launcher, card, path = _released_and_stalled(project, fake, launchers)
    monkeypatch.setattr(procutil, "terminate_agent_tree", lambda *args, **kwargs: [424242])
    launcher.agent = subprocess.Popen(["true"])
    launcher.agent.wait()
    restarted = []
    monkeypatch.setattr(launcher, "restart_fresh", lambda: restarted.append(1))
    (path / "late.txt").write_text("written by the old conversation\n")
    launcher.tmux.show(RESUMED)
    with pytest.raises(KankanError) as err:  # the launcher fails with exit 2: its supervisor restarts it
        launcher_steps(launcher, 2)
    assert err.value.status is limit_reassign.Status.NEEDS_RECONCILIATION and restarted == []
    assert limit_reassign.episode(launcher)["retire"] is not None
    assert dirtyworktree.dirty(project, launcher.instance) == [dirtyworktree.HANDOVER]
    limit_reassign.recover(launcher)  # the next start, once the occupation ended the old tree
    assert worktrees.dirty_files(path) == [] and worktrees.detached(path)
    assert limit_reassign.episode(launcher) is None and dirtyworktree.dirty(project, launcher.instance) == []


def test_retirement_with_an_uncleanable_checkout_keeps_the_marker(project, fake, launchers, monkeypatch):
    """Review 1 finding 2: the old conversation put its worktree on another branch: the cleanup refuses, no fresh
    agent starts, and the start stops for reconciliation with the marker kept and the branch's files untouched."""
    launcher, card, path = _released_and_stalled(project, fake, launchers)
    restarted = []
    monkeypatch.setattr(launcher, "restart_fresh", lambda: restarted.append(1))
    git(path, "checkout", "-q", "-b", "elsewhere")
    (path / "theirs.txt").write_text("other branch work\n")
    launcher.tmux.show(RESUMED)
    with pytest.raises(KankanError):
        launcher_steps(launcher, 2)
    assert restarted == []
    with pytest.raises(KankanError) as err:
        limit_reassign.recover(launcher)
    assert err.value.status is limit_reassign.Status.NEEDS_RECONCILIATION
    assert limit_reassign.episode(launcher)["retire"] is not None
    assert (path / "theirs.txt").read_text() == "other branch work\n"


def test_failed_withdrawal_is_retried_and_its_tick_never_acts(project, fake, launchers, monkeypatch):
    """Review 1 finding 5: the item's deletion fails once when the agent resumes: the operation stays
    ``withdrawing``, a tick of the stale item reassigns nothing, and the dispatcher's next pass withdraws it."""
    launcher = launchers()
    card = held(project, fake, launcher)
    stall(launcher)
    real_delete = project.trello.delete_check_item
    failures = []

    def flaky_delete(*args, **kwargs):
        if not failures:
            failures.append(1)
            raise KankanError(limit_reassign.Status.NETWORK_ERROR, "board unavailable")
        return real_delete(*args, **kwargs)
    monkeypatch.setattr(project.trello, "delete_check_item", flaky_delete)
    launcher.tmux.show(RESUMED)
    launcher_steps(launcher, 2)
    assert failures and launcher.state == "working"
    assert record_of(project, card["id"]).limit_reassign["state"] == limit_reassign.WITHDRAWING
    tick(fake, card["id"])
    limit_reassign.converge(project)
    assert offer_items(fake, card["id"]) == [] and record_of(project, card["id"]).limit_reassign is None
    record = record_of(project, card["id"])
    assert record.holder == launcher.instance and launcher.task is not None


def _question_eligibility(project, card):
    ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
    live = project.board.card(card["id"], limit_reassign.LIVE)
    return dispatcher.workflow.eligibility(live, record_of(project, card["id"]), "impl", ctx.snapshot, ctx)


def test_answered_question_wakes_on_an_attachment_alone(project, fake, launchers, monkeypatch):
    """Review 1 finding 3: the coverage kept at the release makes a member's attachment, without a comment, a new
    input of the waiting question; the replacement's first turn gets it as input and the answered thread as context."""
    from kankan import qa
    from tests.test_question_cards import answered_and_waiting, held_question
    launcher = launchers()
    card, agent = held_question(project, fake, launcher, monkeypatch)
    answered_and_waiting(launcher, agent)
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    marker = record_of(project, card["id"]).qa_reassigned
    assert marker["answered"] is True and marker["covered"] is not None
    assert _question_eligibility(project, card) == "awaiting question input"
    attachment = fake.add_attachment(card["id"], "https://example.com/log.txt")
    assert _question_eligibility(project, card) == "eligible"
    live, comments = project.board.card_thread(card["id"], limit_reassign.LIVE)
    inputs, _ = qa.first_turn(project, live, comments, marker["covered"])
    assert inputs.attachments == [attachment["id"]] and inputs.comments == []


def test_follow_up_during_the_answered_turn_stays_an_input(project, fake, launchers, monkeypatch):
    """Review 1 finding 3: a follow-up posted while the old turn ran, before its answer, is not covered by it: the
    question is eligible at once and the replacement's first turn takes the follow-up as input."""
    from kankan import qa
    from tests.test_question_cards import held_question
    launcher = launchers()
    card, agent = held_question(project, fake, launcher, monkeypatch)
    follow_up = fake.user_comment(card["id"], "And the other case?")
    agent.ok("answer", "--turn", agent.ok("task")["turn"], "It works like this.")
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.qa_reassigned["answered"] is True
    assert _question_eligibility(project, card) == "eligible"
    live, comments = project.board.card_thread(card["id"], limit_reassign.LIVE)
    inputs, _ = qa.first_turn(project, live, comments, record.qa_reassigned["covered"])
    assert follow_up["id"] in inputs.comments
    # team review finding 6: the only outstanding input deleted before dispatch: the question waits again
    del fake.state["comments"][follow_up["id"]]
    assert _question_eligibility(project, card) == "awaiting question input"


def test_reassigned_question_marker_stays_until_the_first_turn(project, fake, launchers, monkeypatch):
    """Team review finding 5: the activation keeps the coverage on the card; the replacement's first turn takes the
    follow-up as input and only then clears the marker."""
    from kankan import qa
    from tests.test_question_cards import held_question
    launcher = launchers()
    card, agent = held_question(project, fake, launcher, monkeypatch)
    follow_up = fake.user_comment(card["id"], "And the other case?")
    agent.ok("answer", "--turn", agent.ok("task")["turn"], "It works like this.")
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    marker = record_of(project, card["id"]).qa_reassigned
    other = launchers("impl-claude-2")
    set_record(project, card["id"], holder=other.instance, holder_type=CLAUDE, held="active",
               assignment="1" * 16, session=other.held_lease.session)
    record = record_of(project, card["id"])
    assert record.qa_reassigned == marker  # nothing cleared it while held
    conversation = qa.new_conversation(project, record)
    set_record(project, card["id"], conversation=conversation)
    task = {"id": "t1", "card": card["id"], "conversation": conversation, "integration": None, "reflog": 0}
    other.update(lambda state: setattr(state, "task", dict(task)))
    qa.first(project, other.held_lease, task)
    turn = qa.read_turn(project.paths, conversation)
    assert follow_up["id"] in turn["inputs"]["comments"]
    assert record_of(project, card["id"]).qa_reassigned is None


def test_question_replay_never_purges_another_detached_checkout(project, fake, launchers):
    """Team review finding 3: a question handover replayed after the checkout moved to another detached commit
    refuses before any reset or clean; the ignored file stays."""
    launcher = launchers()
    held(project, fake, launcher)
    path = worktree(project, launcher)
    tip = git(path, "rev-parse", "HEAD")
    git(path, "commit", "-q", "--allow-empty", "-m", "elsewhere")
    git(path, "checkout", "-q", "--detach")
    (path / "keep.txt").write_text("keep\n")
    data = {"op": "0" * 16, "worktree": str(path), "branch": None, "tip": tip, "disposition": "question"}
    with pytest.raises(KankanError) as err:
        limit_reassign.handover(project, "card", data)
    assert err.value.status is limit_reassign.Status.NEEDS_RECONCILIATION and (path / "keep.txt").exists()


def _fail_once(monkeypatch, module, name, when=lambda *args, **kwargs: True):
    """``module.name`` raises a Git timeout on its first matching call, then behaves as usual; the calls seen."""
    real = getattr(module, name)
    calls = []

    def flaky(*args, **kwargs):
        if when(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise subprocess.TimeoutExpired(["git"], 1)
        return real(*args, **kwargs)
    monkeypatch.setattr(module, name, flaky)
    return calls


def test_wip_replay_never_resets_away_a_later_staged_edit(project, fake, launchers, monkeypatch):
    """Review 2 finding 1: the save times out after the branch moved to the WIP and before the index followed it.
    Before the retry a different version is staged and the file put back as in the WIP. The replay refuses to reset
    the index: the staged content stays and the operation stays pending."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    tip = git(path, "rev-parse", "HEAD")
    (path / "README.md").write_text("changed\n")
    stall(launcher)
    tick(fake, card["id"])
    calls = _fail_once(monkeypatch, gitutil, "run", lambda repo, args, *rest, **kwargs: args == ["reset", "-q"])
    for _ in range(4):
        run_steps(launcher, 1)
        if calls:
            break
    assert len(calls) == 1  # inspect the interrupted handover before its next retry
    assert calls and git(path, "rev-parse", f"refs/heads/{branch}") != tip  # the WIP is on the branch
    (path / "README.md").write_text("staged later\n")
    git(path, "add", "README.md")
    (path / "README.md").write_text("changed\n")
    staged = git(path, "write-tree")
    run_steps(launcher, 6)
    assert git(path, "write-tree") == staged
    assert git(path, "show", ":README.md") == "staged later"
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance


def test_wip_replay_with_the_saved_index_completes(project, fake, launchers, monkeypatch):
    """The same interruption with the index untouched: the replay resets it to the WIP and releases the card."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "README.md").write_text("changed\n")
    git(path, "add", "README.md")
    (path / "README.md").write_text("changed again\n")
    stall(launcher)
    tick(fake, card["id"])
    calls = _fail_once(monkeypatch, gitutil, "run", lambda repo, args, *rest, **kwargs: args == ["reset", "-q"])
    run_steps(launcher, 12)
    assert len(calls) >= 2
    record = record_of(project, card["id"])
    assert record.holder is None and worktrees.detached(path) and worktrees.dirty_files(path) == []


def test_save_replay_never_clears_a_cherry_pick_started_since(project, fake, launchers, monkeypatch):
    """Review 3 finding 1: the accepted save fails before any write; a conflicting cherry-pick is then resolved and
    staged. The retry leaves its metadata, index and branch alone and the operation stays pending."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    tip = git(path, "rev-parse", "HEAD")
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    calls = _fail_once(monkeypatch, gitutil, "run", lambda repo, args, *rest, **kwargs: args[:2] == ["add", "-A"])
    for _ in range(4):
        run_steps(launcher, 1)
        if calls:
            break
    assert len(calls) == 1  # inspect the interrupted handover before its next retry
    assert calls and record_of(project, card["id"]).limit_reassign["state"] == "accepted"
    pick = worktrees.git_dir(path) / "CHERRY_PICK_HEAD"
    pick.write_text(tip + "\n")
    (path / "README.md").write_text("picked\n")
    git(path, "add", "README.md")
    run_steps(launcher, 6)
    assert pick.exists() and git(path, "show", ":README.md") == "picked"
    assert git(path, "rev-parse", f"refs/heads/{branch}") == tip and not worktrees.detached(path)
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance


def test_release_refuses_a_git_operation_in_the_handed_over_checkout(project, fake, launchers):
    """Team review of review 3: a cherry-pick left in the detached old checkout after the handover stops the
    release check."""
    launcher = launchers()
    held(project, fake, launcher)
    path = worktree(project, launcher)
    git(path, "checkout", "-q", "--detach")
    head = git(path, "rev-parse", "HEAD")
    limit_reassign._check_handed_over(path, head)
    (worktrees.git_dir(path) / "CHERRY_PICK_HEAD").write_text(head + "\n")
    with pytest.raises(KankanError) as err:
        limit_reassign._check_handed_over(path, head)
    assert err.value.status is limit_reassign.Status.NEEDS_RECONCILIATION


def test_commit_before_the_detach_is_never_released(project, fake, launchers, monkeypatch):
    """Review 2 finding 2, before the detach: the detach times out after the journalled WIP; a commit lands on the
    card branch before the retry. The retry neither detaches nor releases."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    calls = _fail_once(monkeypatch, worktrees, "detach")
    for _ in range(4):
        run_steps(launcher, 1)
        if calls:
            break
    assert len(calls) == 1  # inspect the interrupted handover before its next retry
    assert calls and record_of(project, card["id"]).limit_reassign.get("wip")
    (path / "later.txt").write_text("new work\n")
    git(path, "add", "later.txt")
    git(path, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "later")
    run_steps(launcher, 6)
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
    assert not record.limit_reassign.get("detached") and not worktrees.detached(path)


def test_branch_moved_after_the_detach_is_never_released(project, fake, launchers, monkeypatch):
    """Review 2 finding 2, after the detach: the release's live read fails once; the card branch moves before the
    retry. The retry does not release the card."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    real_card = project.board.card
    failures = []

    def flaky_card(card_id, *args, **kwargs):
        data = record_of(project, card["id"]).limit_reassign or {}
        if data.get("detached") and data.get("state") == "accepted" and not failures:
            failures.append(1)
            raise KankanError(limit_reassign.Status.INTERNAL_ERROR, "board unavailable")
        return real_card(card_id, *args, **kwargs)
    monkeypatch.setattr(project.board, "card", flaky_card)
    for _ in range(10):
        run_steps(launcher, 1)
        if failures:
            break
    assert failures
    head = record_of(project, card["id"]).limit_reassign["head"]
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{branch}") == head
    tree = git(project.paths.repo, "rev-parse", f"{head}^{{tree}}")
    moved = git(project.paths.repo, "commit-tree", tree, "-p", head, "-m", "elsewhere")
    git(project.paths.repo, "update-ref", f"refs/heads/{branch}", moved, head)
    run_steps(launcher, 6)
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{branch}") == moved


def test_slow_acceptance_ends_the_window_and_continues_the_agent(project, fake, launchers, monkeypatch, virtual_time):
    """Review 2 finding 3, acceptance: rechecks that outlast the write window cancel the request with the agent
    continued; the operation stays offered and a later poll accepts it."""
    from kankan import procutil
    launcher = launchers()
    card = held(project, fake, launcher)
    agent = subprocess.Popen(["sleep", "1000"])
    try:
        launcher.agent = agent
        stall(launcher)
        tick(fake, card["id"])
        real_recheck = limit_reassign._recheck
        slow = []

        def slow_recheck(*args, **kwargs):
            if not slow:
                slow.append(procutil.stopped(agent.pid))
                virtual_time[0] += limit_reassign.WRITE_WINDOW_SECONDS + 1
            return real_recheck(*args, **kwargs)
        monkeypatch.setattr(limit_reassign, "_recheck", slow_recheck)
        monkeypatch.setattr(launcher, "spawn_agent", lambda: None)
        for _ in range(6):
            run_steps(launcher, 1)
            if slow:
                break
        assert slow == [True]
        assert not procutil.stopped(agent.pid)
        assert record_of(project, card["id"]).limit_reassign["state"] == "offered"
        run_steps(launcher, 8)
        assert record_of(project, card["id"]).holder is None
    finally:
        agent.kill()
        agent.wait(5)


def test_slow_handover_continues_the_agent_before_reporting(project, fake, launchers, monkeypatch, virtual_time):
    """Review 2 finding 3, handover: a save that outlasts the write window stops at the window's end; the agent is
    continued before the obstacle comment, the operation stays accepted and the next poll completes it."""
    from kankan import procutil
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    agent = subprocess.Popen(["sleep", "1000"])
    try:
        launcher.agent = agent
        stall(launcher)
        tick(fake, card["id"])
        real_save = worktrees.save_wip
        calls = []

        def slow_save(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                virtual_time[0] += limit_reassign.WRITE_WINDOW_SECONDS + 1  # the next Git command is past the end
            return real_save(*args, **kwargs)
        monkeypatch.setattr(worktrees, "save_wip", slow_save)
        real_obstacle = limit_reassign._obstacle
        at_report = []

        def watching_obstacle(*args, **kwargs):
            at_report.append(procutil.stopped(agent.pid))
            return real_obstacle(*args, **kwargs)
        monkeypatch.setattr(limit_reassign, "_obstacle", watching_obstacle)
        monkeypatch.setattr(launcher, "spawn_agent", lambda: None)
        for _ in range(6):
            run_steps(launcher, 1)
            if calls:
                break
        assert calls == [1] and at_report == [False]
        record = record_of(project, card["id"])
        assert record.limit_reassign["state"] == "accepted" and "wip" not in record.limit_reassign
        assert len(comments_with(fake, card["id"], "keeps the request and tries")) == 1
        run_steps(launcher, 8)
        assert len(calls) == 2 and record_of(project, card["id"]).holder is None
        assert worktrees.detached(path) and worktrees.dirty_files(path) == []
    finally:
        agent.kill()
        agent.wait(5)


def test_branch_moved_during_the_release_is_never_released(project, fake, launchers, monkeypatch):
    """Team review of review 2, finding 2: the card branch moves after the release's checks and before its
    transaction (here while the released record is written); the transaction verifies the branch and does not
    release."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    (path / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    real_write = project.refs.write_blob
    moved = []

    def moving_write(meta, *args, **kwargs):
        if not moved and (meta.get("limit_reassign") or {}).get("state") == "released":
            head = git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")
            tree = git(project.paths.repo, "rev-parse", f"{head}^{{tree}}")
            moved.append(git(project.paths.repo, "commit-tree", tree, "-p", head, "-m", "elsewhere"))
            git(project.paths.repo, "update-ref", f"refs/heads/{branch}", moved[0], head)
        return real_write(meta, *args, **kwargs)
    monkeypatch.setattr(project.refs, "write_blob", moving_write)
    run_steps(launcher, 10)
    assert moved
    record = record_of(project, card["id"])
    assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{branch}") == moved[0]


def test_git_writes_are_refused_after_the_window_and_never_cut_off(project, virtual_time, monkeypatch):
    """A Git write starts only within the window and then runs without its deadline; a bounded read takes no
    optional lock (a killed ``git status`` leaves no ``index.lock``)."""
    end = gitutil.clock.monotonic() + 30
    seen = []
    real_run = subprocess.run

    def recording_run(*args, **kwargs):
        seen.append((kwargs.get("timeout"), (kwargs.get("env") or {}).get("GIT_OPTIONAL_LOCKS")))
        return real_run(*args, **kwargs)
    monkeypatch.setattr(gitutil.subprocess, "run", recording_run)
    with gitutil.deadline(end):
        gitutil.run(project.paths.repo, ["status", "--porcelain"])
        with gitutil.uninterrupted():
            gitutil.run(project.paths.repo, ["status", "--porcelain"])
        virtual_time[0] += 31
        with pytest.raises(subprocess.TimeoutExpired):
            with gitutil.uninterrupted():
                gitutil.run(project.paths.repo, ["status", "--porcelain"])
        with pytest.raises(subprocess.TimeoutExpired):
            gitutil.run(project.paths.repo, ["status", "--porcelain"])
    (bounded_timeout, bounded_locks), (write_timeout, write_locks) = seen
    assert bounded_timeout is not None and bounded_timeout <= 30 and bounded_locks == "0"
    assert write_timeout is None and write_locks is None


def test_board_reads_of_acceptance_and_release_never_hold_the_project_lock(project, fake, launchers, monkeypatch):
    """The board decision (live list, `HOLD`, the ticked item, permitted types) and the release's label read happen
    before the project lock is taken, so a slow board never blocks other kankan commands (limit-reassign T§2)."""
    import contextlib
    launcher = launchers()
    card = held(project, fake, launcher)
    (worktree(project, launcher) / "notes.txt").write_text("draft\n")
    stall(launcher)
    tick(fake, card["id"])
    held_during = []
    real_card, real_snapshot = project.board.card, project.board.snapshot

    depth = [0]
    real_lock = limit_reassign.project_lock

    @contextlib.contextmanager
    def counted_lock(*args, **kwargs):
        with real_lock(*args, **kwargs):
            depth[0] += 1
            try:
                yield
            finally:
                depth[0] -= 1
    monkeypatch.setattr(limit_reassign, "project_lock", counted_lock)

    def lock_free():
        return depth[0] == 0

    def watching_card(*args, **kwargs):
        if launcher.task is not None and (record_of(project, card["id"]).limit_reassign or {}).get("state") in (
                "offered", "accepted"):
            held_during.append(lock_free())
        return real_card(*args, **kwargs)

    def watching_snapshot(*args, **kwargs):
        if (record_of(project, card["id"]).limit_reassign or {}).get("state") == "accepted":
            held_during.append(lock_free())
        return real_snapshot(*args, **kwargs)
    monkeypatch.setattr(project.board, "card", watching_card)
    monkeypatch.setattr(project.board, "snapshot", watching_snapshot)
    run_steps(launcher, 10)
    assert record_of(project, card["id"]).holder is None
    assert held_during and all(held_during)


def test_retirement_ends_the_stalled_conversation_partners_and_their_records(project, fake, launchers, monkeypatch):
    """Strong-weak T§6.4: `retire` ends the partners of the retired conversation (a stand-in runner here) and deletes
    their attempt directories; an accepted operation fences `partner` like every agent command of the old agent."""
    from kankan import agentcmds, partners
    from tests.partner_helpers import ended, fake_attempt
    launcher = launchers()
    card = held(project, fake, launcher)
    task_id = str(launcher.task["id"])
    process, folder = fake_attempt(project.paths, launcher.instance, task_id)
    process.kill()  # ended before acceptance: the stop barrier defers while a runner lives (test_partner_runner)
    process.wait(5)
    stall(launcher)
    tick(fake, card["id"])
    monkeypatch.setattr(launcher, "spawn_agent", lambda: None)
    run_steps(launcher, 8)
    assert record_of(project, card["id"]).holder is None
    assert not agentcmds._bound(record_of(project, card["id"]), launcher.instance, launcher.held_lease.session,
                                {"id": task_id})
    late, _ = fake_attempt(project.paths, launcher.instance, task_id, n=2)  # left by the stalled conversation
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 1)
    assert ended(late) and not partners.instance_dir(project.paths, launcher.instance).joinpath(task_id).exists()


def test_a_stalled_integrators_reassignment_waits_for_its_partner_runner(project, fake, launchers, monkeypatch):
    """The stop barrier defers an integrator's reassignment while its partner runner is active."""
    from kankan import procutil
    from tests.partner_helpers import ended, fake_attempt
    launcher = launchers("integration-claude-1")
    card = held(project, fake, launcher, stage="integration")
    task_id = str(launcher.task["id"])
    process, _ = fake_attempt(project.paths, launcher.instance, task_id)
    agent = subprocess.Popen(["sleep", "300"])
    launcher.agent = agent
    real_busy = procutil.busy_command
    monkeypatch.setattr(procutil, "busy_command", lambda pid: pid == process.pid or real_busy(pid))
    try:
        stall(launcher)
        tick(fake, card["id"])
        run_steps(launcher, 4)
        assert not ended(process, 0.2)
        assert record_of(project, card["id"]).holder == launcher.instance
        process.kill()
        process.wait(5)
        monkeypatch.setattr(launcher, "spawn_agent", lambda: None)
        run_steps(launcher, 8)
        assert record_of(project, card["id"]).holder is None
    finally:
        for child in (agent, process):
            if child.poll() is None:
                child.kill()
                child.wait(5)


def test_a_released_conversation_stays_limited_with_its_marker_until_it_resumes(project, fake, launchers):
    """false-usage-limits F§4.5: after the release the former conversation holds no card, and cardless polls of the
    unchanged limit keep it ``limited`` with its retirement marker (the cardless recovery never takes it), blocking
    the harness until the conversation resumes and is retired."""
    launcher, card, path = _released_and_stalled(project, fake, launchers)
    marker = limit_reassign.episode(launcher)["retire"]
    assert marker is not None
    for _ in range(3):
        run_steps(launcher, 3)
        assert launcher.state == "limited" and launcher.task is None
        assert instancestate.load_state(project.paths, launcher.instance).launcher_state == "limited"
        assert limit_reassign.episode(launcher)["retire"] == marker
    fake.add_card(project.cfg.lists["analysis"], "Queued")
    started = []
    dispatcher.cycle(project, start=lambda project, name: started.append(name) or True)
    assert not [name for name in started if "claude" in name]  # the harness stays blocked pending retirement
    restarted = []
    launcher.restart_fresh = lambda: restarted.append(1)  # type: ignore[method-assign]  # test double
    launcher.tmux.show(RESUMED)
    run_steps(launcher, 2)
    assert restarted == [1] and limit_reassign.episode(launcher) is None


def test_a_released_conversation_resuming_into_a_newer_limit_is_retired(project, fake, launchers):
    """false-usage-limits F§4.5: the former conversation resumes and meets a newer limit before any poll saw the
    resumption: the cardless recovery leaves its marked episode alone and the limit observation retires it."""
    launcher, card, path = _released_and_stalled(project, fake, launchers)
    restarted = []
    launcher.restart_fresh = lambda: restarted.append(1)  # type: ignore[method-assign]  # test double
    launcher.tmux.show(RESUMED + "\n  ⎿  You've hit your session limit · resets 3am")
    run_steps(launcher, 2)
    assert restarted == [1] and limit_reassign.episode(launcher) is None and launcher.task is None


def test_a_stop_after_the_release_exits_without_waiting_for_the_limit(project, fake, launchers):
    """F§2: graceful stop does not wait for a card already released: the cardless, still ``limited`` launcher exits on
    its next step, with the retirement left pending."""
    launcher, card, path = _released_and_stalled(project, fake, launchers)
    marker = limit_reassign.episode(launcher)["retire"]
    assert marker is not None and not launcher_steps(launcher, 1)
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    assert launcher_steps(launcher, 1)
    assert launcher.state == "limited" and launcher.task is None
    assert limit_reassign.episode(launcher)["retire"] == marker


# ---------------------------------------------------------------------- an offer without a known reset estimate

# The monthly spend limit names the reset of another limit: no estimate (tests/test_adapters_v2.py).
MONTHLY = "  ⎿  You've hit your monthly spend limit · your weekly limit resets 11am (Europe/Rome)"
NO_RESET = "  ⎿  You've hit your session limit"
RESETS_11 = "  ⎿  You've hit your session limit · resets 11pm"
RESETS_10 = "  ⎿  You've hit your session limit · resets 10pm"
LOGGED_OUT_OVER_LIMIT = RESETS_11 + "\n● Login expired · Please run /login"
NO_ESTIMATE = pytest.mark.parametrize("screen", [MONTHLY, NO_RESET], ids=["monthly", "no-reset-text"])


def resume_labels(fake, card_id):
    return [name for name in label_names(fake, card_id) if name.startswith("Resume ")]


def assert_no_estimate(screen):
    found = classify(load_adapter(None, "claude"), screen, 30, clock.now())
    assert (found.state, found.resume_at, found.resume_window) == ("limit", None, None)


def show(launcher, screen, steps=8):
    launcher.tmux.show(screen)
    run_steps(launcher, steps)


def offer_identity(project, fake, launcher, card_id):
    """The episode, operation and item IDs and the tick state of the one outstanding offer."""
    [item] = offer_items(fake, card_id)
    data = record_of(project, card_id).limit_reassign
    assert data["state"] == "offered" and data["item"] == item["id"]
    assert data["episode"] == limit_reassign.episode(launcher)["id"]
    return data["episode"], data["op"], item["id"], item["state"]


@NO_ESTIMATE
@pytest.mark.parametrize("stage, kind", [("analysis", "task"), ("impl", "task"), ("impl", "merge_request"),
                                         ("review", "task"), ("integration", "task")])
def test_offer_without_a_reset_estimate_in_every_phase(project, fake, launchers, screen, stage, kind):
    """F§5 cases 6 and 9: a confirmed limit with no known reset offers one unticked item without a `Resume` label;
    ticking it releases the card."""
    assert_no_estimate(screen)
    launcher = launchers(f"{stage}-claude-1")
    card = held(project, fake, launcher, stage=stage, kind=kind)
    show(launcher, screen, 16)
    assert launcher.state == "limited"
    assert [item["state"] for item in offer_items(fake, card["id"])] == ["incomplete"]
    assert resume_labels(fake, card["id"]) == []
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    assert offer_items(fake, card["id"]) == [] and resume_labels(fake, card["id"]) == []


@NO_ESTIMATE
def test_question_offer_without_a_reset_estimate(project, fake, launchers, monkeypatch, screen):
    """F§5 case 6: the same offer on a question card."""
    from tests.test_question_cards import held_question
    assert_no_estimate(screen)
    launcher = launchers()
    card, _ = held_question(project, fake, launcher, monkeypatch)
    show(launcher, screen, 16)
    assert [item["state"] for item in offer_items(fake, card["id"])] == ["incomplete"]
    assert resume_labels(fake, card["id"]) == []
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None


@pytest.mark.parametrize("ticked", [False, True], ids=["unticked", "ticked"])
@pytest.mark.parametrize("final", [RESETS_11, NO_RESET], ids=["restored", "absent"])
def test_estimate_changes_keep_the_same_offer(project, fake, launchers, ticked, final):
    """F§5 case 10: an estimate that is absent, known, changed, absent and restored adds, replaces and removes only the
    label; the episode, operation, item and tick state stay, and a tick still acts afterwards."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, NO_RESET)
    assert resume_labels(fake, card["id"]) == []
    if ticked:
        launcher.last_reassign_poll = float("inf")
        launcher.next_reassign_poll = float("inf")
        tick(fake, card["id"])
    identity = offer_identity(project, fake, launcher, card["id"])
    assert identity[3] == ("complete" if ticked else "incomplete")
    show(launcher, RESETS_11)
    [first] = resume_labels(fake, card["id"])
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    show(launcher, RESETS_10)
    [changed] = resume_labels(fake, card["id"])
    assert changed != first and offer_identity(project, fake, launcher, card["id"]) == identity
    show(launcher, NO_RESET)
    assert resume_labels(fake, card["id"]) == []
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    show(launcher, RESETS_11)
    assert resume_labels(fake, card["id"]) == [first]
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    show(launcher, final)
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    if not ticked:
        tick(fake, card["id"])
    launcher.next_reassign_poll = 0.0
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    assert offer_items(fake, card["id"]) == [] and resume_labels(fake, card["id"]) == []


@pytest.mark.parametrize("operation, before, after", [("set_label", NO_RESET, RESETS_11),
                                                      ("clear_label", RESETS_11, NO_RESET)])
def test_failed_label_write_keeps_the_offer_and_is_retried(project, fake, launchers, monkeypatch, operation, before,
                                                           after):
    """F§5 case 10: a failed label addition or removal leaves the offer alone and is retried."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, before)
    identity = offer_identity(project, fake, launcher, card["id"])
    real = getattr(labels, operation)
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise KankanError(limit_reassign.Status.NETWORK_ERROR, "board unavailable")
        return real(*args, **kwargs)
    monkeypatch.setattr(labels, operation, flaky)
    show(launcher, after)
    assert len(calls) >= 2
    assert bool(resume_labels(fake, card["id"])) == (after == RESETS_11)
    assert offer_identity(project, fake, launcher, card["id"]) == identity


def test_deleted_offer_is_not_recreated_by_estimate_changes(project, fake, launchers):
    """F§5 case 10: a deleted item declines the episode, whatever the estimate does next."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, NO_RESET)
    [item] = offer_items(fake, card["id"])
    checklist = next(c for c in fake.state["checklists"].values() if item in c["checkItems"])
    project.trello.delete_check_item(checklist["id"], item["id"], card_id=card["id"])
    for screen in (NO_RESET, RESETS_11, RESETS_10, NO_RESET, RESETS_11):
        show(launcher, screen)
        assert offer_items(fake, card["id"]) == []
        assert bool(resume_labels(fake, card["id"])) == (screen != NO_RESET)
    assert record_of(project, card["id"]).limit_reassign is None


@pytest.mark.parametrize("ticked", [False, True], ids=["unticked", "ticked"])
def test_unknown_screen_keeps_label_and_offer(project, fake, launchers, ticked):
    """F§1: an unrecognized screen pauses acceptance and does not say the estimate disappeared."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, RESETS_11)
    shown = resume_labels(fake, card["id"])
    assert shown
    identity = offer_identity(project, fake, launcher, card["id"])
    launcher.tmux.show("an unrecognized screen")
    if ticked:
        tick(fake, card["id"])
        identity = (*identity[:3], "complete")
    run_steps(launcher, 12)
    assert resume_labels(fake, card["id"]) == shown
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    assert record_of(project, card["id"]).holder == launcher.instance
    show(launcher, RESETS_11)
    assert (record_of(project, card["id"]).holder is None) == ticked


def test_passed_estimate_keeps_label_and_offer(project, fake, launchers, monkeypatch):
    """F§1, F§5 case 1: wall-clock time passing the recorded reset withdraws nothing while the stall persists."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, RESETS_11)
    shown = resume_labels(fake, card["id"])
    identity = offer_identity(project, fake, launcher, card["id"])
    real_now = clock.now
    monkeypatch.setattr(clock, "now", lambda *args: real_now(*args) + timedelta(days=2))
    run_steps(launcher, 12)
    assert resume_labels(fake, card["id"]) == shown
    assert offer_identity(project, fake, launcher, card["id"]) == identity


# ---------------------------------------------------------------------- login, logout and replaced conversations

@pytest.fixture
def login_check(monkeypatch):
    """The harness's login check answers ``result[0]``: None (pending), ``in`` or ``out``."""
    result = ["out"]

    class Check:
        def __init__(self, argv):
            pass

        def poll(self):
            return result[0]

        def cancel(self):
            pass
    monkeypatch.setattr(login, "Check", Check)
    return result


def test_login_stall_has_no_item_or_label(project, fake, launchers, login_check):
    """F§5 case 1: a confirmed logout offers nothing."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, "logged_out", 16)
    assert launcher.state == "logged_out"
    assert offer_items(fake, card["id"]) == [] and resume_labels(fake, card["id"]) == []
    assert record_of(project, card["id"]).limit_reassign is None


@pytest.mark.parametrize("result", [None, "in"], ids=["pending", "contradicted"])
def test_unconfirmed_logout_keeps_the_offer(project, fake, launchers, login_check, result):
    """F§1: a pending or negative login check is no transition."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, RESETS_11)
    identity = offer_identity(project, fake, launcher, card["id"])
    login_check[0] = result
    show(launcher, LOGGED_OUT_OVER_LIMIT)
    assert launcher.state == "limited"
    assert offer_identity(project, fake, launcher, card["id"]) == identity
    assert resume_labels(fake, card["id"])


@pytest.mark.parametrize("ticked", [False, True], ids=["unticked", "ticked"])
@pytest.mark.parametrize("delete_fails", [False, True], ids=["deleted", "delete-fails-once"])
def test_logout_withdraws_the_offer_and_a_new_stall_gets_a_fresh_one(project, fake, launchers, monkeypatch,
                                                                    login_check, ticked, delete_fails):
    """F§5 cases 1 and 9-11: a confirmed logout withdraws an unaccepted offer and its label; after the login a new
    stall has a new unticked item, and the old tick releases nothing."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, RESETS_11)
    identity = offer_identity(project, fake, launcher, card["id"])
    if delete_fails:
        real_delete = project.trello.delete_check_item
        failures = []

        def flaky_delete(*args, **kwargs):
            if not failures:
                failures.append(1)
                raise KankanError(limit_reassign.Status.NETWORK_ERROR, "board unavailable")
            return real_delete(*args, **kwargs)
        monkeypatch.setattr(project.trello, "delete_check_item", flaky_delete)
    if ticked:
        tick(fake, card["id"])
    show(launcher, "logged_out")
    assert launcher.state == "logged_out"
    assert offer_items(fake, card["id"]) == [] and resume_labels(fake, card["id"]) == []
    record = record_of(project, card["id"])
    assert record.limit_reassign is None and record.holder == launcher.instance
    launcher.tmux.show("ready")
    assert login.recover(project, "claude", "test", force=True)
    run_steps(launcher, 6)
    assert launcher.state == "working"
    show(launcher, RESETS_11)
    episode, op, item, state = offer_identity(project, fake, launcher, card["id"])
    assert state == "incomplete" and episode != identity[0] and op != identity[1] and item != identity[2]
    assert record_of(project, card["id"]).holder == launcher.instance


def test_replaced_conversation_never_honours_the_old_tick(project, fake, launchers):
    """F§5 case 11: another harness process (instance recovery) retires a ticked, unaccepted offer; its new stall is
    offered afresh and unticked."""
    launcher = launchers()
    card = held(project, fake, launcher)
    old, new = subprocess.Popen(["sleep", "300"]), subprocess.Popen(["sleep", "300"])
    try:
        launcher.agent = old
        show(launcher, NO_RESET)
        identity = offer_identity(project, fake, launcher, card["id"])
        tick(fake, card["id"])
        launcher.agent = new
        run_steps(launcher, 16)
        episode, op, item, state = offer_identity(project, fake, launcher, card["id"])
        assert state == "incomplete" and episode != identity[0] and op != identity[1] and item != identity[2]
        assert record_of(project, card["id"]).holder == launcher.instance
    finally:
        for process in (old, new):
            process.kill()
            process.wait(5)


# ---------------------------------------------------------------------- Integration from Claude to Codex (F§5 case 9)

class CodexTmux(FakeTmux):
    """A Codex pane: its adapter opens the status pipe, which this fake leaves silent."""

    def __init__(self):
        super().__init__("codex")

    def pipe_open(self, pane, command):
        pass

@NO_ESTIMATE
def test_integration_card_is_released_and_taken_by_codex(project, fake, launchers, screen):
    """F§5 case 9: the tick releases the Integration card through the safe handover; after the board cleanup the
    dispatcher gives it to Codex, which activates it on its branch with the integration prompt."""
    launcher = launchers("integration-claude-1")
    card = held(project, fake, launcher, stage="integration")
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    tip = git(path, "rev-parse", "HEAD")
    position = fake.state["cards"][card["id"]]["pos"]
    (path / "scratch.md").write_text("draft\n")
    codex = launchers("integration-codex-1", harness="codex", agent_type=CODEX, tmux=CodexTmux())
    codex.tmux.on_paste = lambda text: codex.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    codex.fresh_agent = True
    old_session = launcher.held_lease.session
    show(launcher, screen, 16)
    assert resume_labels(fake, card["id"]) == []
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    assert launcher.task is None and launcher.held_lease.session != old_session
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []
    restored = git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")
    assert git(project.paths.repo, "rev-parse", f"{restored}^^") == tip
    assert git(project.paths.repo, "rev-parse", f"{restored}^{{tree}}") == \
        git(project.paths.repo, "rev-parse", f"{tip}^{{tree}}")
    assert len(comments_with(fake, card["id"], "given back for another agent")) == 1
    assert offer_items(fake, card["id"]) == [] and resume_labels(fake, card["id"]) == []
    assert fake.state["cards"][card["id"]]["name"] == "Task"
    assert fake.state["cards"][card["id"]]["pos"] == position
    dispatcher.cycle(project, start=lambda project, name: True)
    launcher_steps(codex, 8)
    record = record_of(project, card["id"])
    assert record.holder == codex.instance and record.holder_type == CODEX
    assert codex.task["phase"] == "integration" and codex.state == "working"
    assert worktrees.current_branch(worktree(project, codex)) == branch
    assert activation.task_prompt("integration") in codex.tmux.pastes


@NO_ESTIMATE
def test_integration_recovery_before_acceptance_releases_nothing(project, fake, launchers, screen):
    """F§5 case 9: Claude resumes before the request is accepted: the ticked item goes and the card stays."""
    launcher = launchers("integration-claude-1")
    card = held(project, fake, launcher, stage="integration")
    show(launcher, screen)
    tick(fake, card["id"])
    show(launcher, RESUMED)
    assert launcher.state == "working"
    assert offer_items(fake, card["id"]) == []
    record = record_of(project, card["id"])
    assert record.holder == launcher.instance and record.limit_reassign is None
    assert comments_with(fake, card["id"], "given back for another agent") == []


# ---------------------------------------------------------------------- an accepted handover and a logout

@pytest.mark.parametrize("released", ["before-logout", "while-logged-out", "after-the-credentials-recovered"])
def test_accepted_handover_completes_despite_a_logout_and_retires_after_the_login(project, fake, launchers,
                                                                                  monkeypatch, login_check, released):
    """limit-reassign T§1: a confirmed logout never withdraws an accepted request. Its pending handover is retried
    while logged out, also once the credentials are back and before the login recovery; the recovery then retires the
    cardless conversation instead of prompting it with the released task."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    (path / "notes.txt").write_text("draft\n")
    failing = [released != "before-logout"]
    real_save = worktrees.save_wip

    def save(*args, **kwargs):
        if failing[0]:
            raise subprocess.TimeoutExpired(["git"], 1)
        return real_save(*args, **kwargs)
    monkeypatch.setattr(worktrees, "save_wip", save)
    restarts = []
    real_restart = launcher.restart_fresh
    monkeypatch.setattr(launcher, "restart_fresh", lambda: (restarts.append(1), real_restart()))
    show(launcher, RESETS_11)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    if failing[0]:
        assert record_of(project, card["id"]).limit_reassign["state"] == "accepted"
    else:
        assert record_of(project, card["id"]).holder is None
    pastes = list(launcher.tmux.pastes)
    show(launcher, "logged_out")
    assert login.harness_out(project, "claude") and restarts == []
    if released == "while-logged-out":
        record = record_of(project, card["id"])
        assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
        assert [item["state"] for item in offer_items(fake, card["id"])] == ["complete"]
        failing[0] = False
        run_steps(launcher, 12)
        assert login.harness_out(project, "claude")
        assert record_of(project, card["id"]).holder is None
    elif released == "after-the-credentials-recovered":
        launcher.tmux.show("ready")
        assert login.recover(project, "claude", "test", force=True)
        run_steps(launcher, 12)
        record = record_of(project, card["id"])
        assert record.limit_reassign["state"] == "accepted" and record.holder == launcher.instance
        assert launcher.tmux.pastes == pastes and restarts == []
        failing[0] = False
        run_steps(launcher, 12)
        assert record_of(project, card["id"]).holder is None
    if released != "after-the-credentials-recovered":
        assert limit_reassign.episode(launcher)["retire"] is not None and restarts == []
        launcher.tmux.show("ready")
        assert login.recover(project, "claude", "test", force=True)
        run_steps(launcher, 6)
    assert restarts == [1] and limit_reassign.episode(launcher) is None
    assert launcher.task is None and launcher.state == "idle" and launcher.tmux.pastes == pastes
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []
    assert len(comments_with(fake, card["id"], "given back for another agent")) == 1


# ---------------------------------------------------------------------- instance recovery (F§5 case 11)

def test_instance_recovery_never_honours_the_old_tick(project, fake, launchers):
    """F§5 case 11: `instance recover` fences the launcher; the next one resumes the card, retires the ticked,
    unaccepted offer and offers the new stall afresh."""
    launcher = launchers()
    card = held(project, fake, launcher)
    show(launcher, NO_RESET)
    identity = offer_identity(project, fake, launcher, card["id"])
    tick(fake, card["id"])
    assert admin.instance_recover(project, launcher.instance)["fenced"]
    launcher.next_lease_check = 0.0
    assert launcher.step()
    release(project, launcher)
    again = launchers(launcher.instance)
    again.tmux.on_paste = lambda text: again.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    again.fresh_agent = True
    limit_reassign.recover(again)
    again.resume_held()
    again.set_state("working")
    run_steps(again, 4)
    assert again.task["card"] == card["id"] and again.state == "working"
    show(again, NO_RESET, 16)
    episode, op, item, state = offer_identity(project, fake, again, card["id"])
    assert state == "incomplete" and episode != identity[0] and op != identity[1] and item != identity[2]
    assert record_of(project, card["id"]).holder == again.instance


# ---------------------------------------------------------------------- what the replacement continues (F§4)

@pytest.mark.parametrize("stage, kind", [("impl", "task"), ("impl", "merge_request"), ("review", "task"),
                                         ("integration", "task")])
def test_replacement_activation_keeps_counters_and_card_history(project, fake, launchers, stage, kind):
    """F§4, F§5 case 6: review and test counters, the plan and the merge request survive the release and the
    replacement's activation."""
    launcher = launchers(f"{stage}-claude-1")
    card = held(project, fake, launcher, stage=stage, kind=kind)
    kept = {"review_cycle": 2, "review_seq": 3, "test_failures": 1, "plan": {"path": "aiplans/x.md"}}
    if kind == "merge_request":
        kept["merge_request"] = {"source": "feature", "target": "kankan-agents"}
    set_record(project, card["id"], **kept)
    branch = record_of(project, card["id"]).branch
    other = launchers(f"{stage}-codex-1", harness="codex", agent_type=CODEX, tmux=CodexTmux())
    other.tmux.on_paste = lambda text: other.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    other.fresh_agent = True
    show(launcher, NO_RESET, 16)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert record_of(project, card["id"]).holder is None
    dispatcher.cycle(project, start=lambda project, name: True)
    launcher_steps(other, 8)
    record = record_of(project, card["id"])
    assert record.holder == other.instance and other.task["phase"] == stage and other.state == "working"
    assert record.branch == branch and record.kind == kind
    assert {name: getattr(record, name) for name in kept} == kept


@pytest.mark.parametrize("revision", [False, True], ids=["awaiting-approval", "unfinished-revision"])
@pytest.mark.parametrize("stage", ["analysis", "impl"])
def test_approval_state_survives_the_reassignment(project, fake, launchers, stage, revision):
    """F§4, F§5 case 6: the approval request and its unticked item stay. Without a revision the released card waits
    without an agent; a revision requested before the stall lets a replacement take it."""
    launcher = launchers(f"{stage}-claude-1")
    card = held(project, fake, launcher, stage=stage)
    requested = "2020-01-01T00:00:00.000Z"
    if stage == "analysis":
        field, name = "analysis", analysis.APPROVAL_ITEMS[analysis.FUNCTIONAL]
        value = {"step": f"approve_{analysis.FUNCTIONAL}", "approval_requested_at": requested}
    else:
        field, name = "plan", analysis.REVISED_PLAN_ITEM
        value = {"revised": True, "approval_requested_at": requested, "path": "aiplans/x.md"}
    set_record(project, card["id"], **{field: value})
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.USER_COMMANDS, [(name, False)])
    if revision:
        fake.user_comment(card["id"], "Please revise the second section.")
    show(launcher, NO_RESET, 16)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and getattr(record, field) == value
    live = project.board.card(card["id"], limit_reassign.LIVE)
    assert checklists.find(live, checklists.USER_COMMANDS, name).state == "incomplete"
    ctx = dispatcher.context(project, project.board.snapshot(limit_reassign.LIVE))
    assert dispatcher.workflow.eligibility(live, record, stage, ctx.snapshot, ctx) == \
        ("eligible" if revision else "awaiting approval")


def test_unanswered_question_is_taken_up_by_the_replacement(project, fake, launchers, monkeypatch):
    """F§4: a question reassigned before any answer is eligible at once; the replacement starts a new conversation
    and a first turn."""
    from kankan import qa
    from tests.test_question_cards import held_question
    launcher = launchers()
    card, _ = held_question(project, fake, launcher, monkeypatch)
    old = launcher.task["conversation"]
    other = launchers("impl-codex-1", harness="codex", agent_type=CODEX, tmux=CodexTmux())
    other.tmux.on_paste = lambda text: other.tmux.show("working") \
        if text.startswith("Run the current kankan task") else None
    other.fresh_agent = True
    show(launcher, NO_RESET, 16)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    record = record_of(project, card["id"])
    assert record.holder is None and record.conversation is None
    assert _question_eligibility(project, card) == "eligible"
    dispatcher.cycle(project, start=lambda project, name: True)
    launcher_steps(other, 8)
    record = record_of(project, card["id"])
    assert record.holder == other.instance and other.state == "working"
    assert record.conversation == other.task["conversation"] != old
    assert qa.read_turn(project.paths, record.conversation)["token"]
    assert record.qa_reassigned is None


# ---------------------------------------------------------------------- a stale holder's resumption or logout

@pytest.mark.parametrize("owner", ["another-instance", "own-earlier-assignment", "own-successor-assignment"])
@pytest.mark.parametrize("ticked", [False, True], ids=["unticked", "ticked"])
@pytest.mark.parametrize("transition", ["resumption", "logout"])
def test_stale_holder_withdraws_only_its_own_offer(project, fake, launchers, login_check, transition, ticked, owner):
    """limit-reassign T§1: a launcher that has not yet seen its card's assignment end resumes or logs out. It leaves the
    offer, tick and label of another instance or of its own successor assignment alone, and still withdraws the stale
    offer of its own old assignment."""
    launcher = launchers()
    other = launchers("impl-claude-2")
    card = held(project, fake, launcher)
    show(launcher, RESETS_11)
    [item] = offer_items(fake, card["id"])
    labelled = resume_labels(fake, card["id"])
    assert labelled
    successor = launcher if owner == "own-successor-assignment" else other
    holder = {"holder": successor.instance, "assignment": "1" * 16, "session": successor.held_lease.session}
    offer = record_of(project, card["id"]).limit_reassign
    assert launcher.task["assignment"] == offer["assignment"] != holder["assignment"]
    if owner != "own-earlier-assignment":
        offer = {**offer, "instance": successor.instance, "assignment": holder["assignment"],
                 "session": holder["session"], "episode": "f" * 16}
    set_record(project, card["id"], limit_reassign=offer, **holder)
    if ticked:
        tick(fake, card["id"])
    assert launcher.task["card"] == limit_reassign.episode(launcher)["card"] == card["id"]
    launcher.tmux.show(RESUMED if transition == "resumption" else "logged_out")
    for _ in range(4):
        launcher_steps(launcher, 1)
        if limit_reassign.episode(launcher) is None and (
                transition != "logout" or launcher.state == "logged_out"):
            break
    assert limit_reassign.episode(launcher) is None
    assert (launcher.state == "logged_out") == (transition == "logout")
    record = record_of(project, card["id"])
    assert record.holder == successor.instance and resume_labels(fake, card["id"]) == labelled
    if owner != "own-earlier-assignment":
        assert record.limit_reassign == offer
        [kept] = offer_items(fake, card["id"])
        assert kept["id"] == item["id"] and kept["state"] == ("complete" if ticked else "incomplete")
    else:
        assert record.limit_reassign is None and offer_items(fake, card["id"]) == []


def test_label_that_never_gets_written_does_not_block_offer_or_release(project, fake, launchers, monkeypatch):
    """limit-reassign T§1: with every `Resume` label addition failing from the first confirmed limit, the item is
    still offered, and its tick releases the card with the work saved while the failure goes on."""
    launcher = launchers()
    card = held(project, fake, launcher)
    path = worktree(project, launcher)
    branch = record_of(project, card["id"]).branch
    tip = git(path, "rev-parse", "HEAD")
    (path / "notes.txt").write_text("draft\n")
    real_add = project.trello.add_label
    failures = []

    def failing_add(card_id, label_id, *args, **kwargs):
        if fake.state["labels"][label_id]["name"].startswith("Resume "):
            failures.append(label_id)
            raise KankanError(limit_reassign.Status.NETWORK_ERROR, "board unavailable")
        return real_add(card_id, label_id, *args, **kwargs)
    monkeypatch.setattr(project.trello, "add_label", failing_add)
    show(launcher, RESETS_11)
    assert failures and resume_labels(fake, card["id"]) == []
    assert offer_identity(project, fake, launcher, card["id"])[3] == "incomplete"
    attempts = len(failures)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert len(failures) >= attempts and resume_labels(fake, card["id"]) == []
    record = record_of(project, card["id"])
    assert record.holder is None and record.limit_reassign is None and launcher.task is None
    assert offer_items(fake, card["id"]) == []
    assert worktrees.detached(path) and worktrees.dirty_files(path) == []
    assert git(project.paths.repo, "rev-parse", f"refs/heads/{branch}^") == tip
    assert len(comments_with(fake, card["id"], "given back for another agent")) == 1


# ---------------------------------------------------------------------- the token count (card-cost T§3.3)

def test_releasing_a_stalled_agent_ends_its_holding_without_a_tail(project, fake, launchers):
    """The stalled agent asks nothing more: what its worktree records from the release on is not the card's."""
    launcher = launchers()
    card = held(project, fake, launcher)
    [holding] = costs.load(project.paths, card["id"])["holdings"]
    assert holding["state"] == "open"
    stall(launcher)
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert record_of(project, card["id"]).holder is None
    [holding] = costs.load(project.paths, card["id"])["holdings"]
    assert holding["state"] != "open"
    assert holding["until"] == holding["ended_at"]


def test_agy_quota_menu_stalls_and_offers_reassignment_without_input(
        project, fake, launchers, monkeypatch, agent_path):
    enable_agy(agent_path)
    agent_type = "agy-geminihelium-high"
    fixed_now = datetime(2026, 12, 30, 20, tzinfo=timezone.utc)
    monkeypatch.setattr(clock, "now", lambda: fixed_now)
    launcher = launchers("analysis-agy-1", harness="agy", agent_type=agent_type)
    card = held(project, fake, launcher, stage="analysis", holder_type=agent_type)
    screen = (Path(__file__).parent / "fixtures/screens/limit__agy_quota_dialog.txt").read_text()
    pastes = list(launcher.tmux.paste_calls)
    keys = list(launcher.tmux.keys)
    raw_keys = launcher.tmux.sent_keys()
    launcher.tmux.show(screen)
    run_steps(launcher, 8)
    # Advance beyond the unknown-screen timeout with the menu still visible.
    clock.sleep((launcher.setting("screen_blocked_minutes") + 1) * 60)
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    assert instancestate.load_state(project.paths, launcher.instance).state == "stalled"
    local_now = fixed_now.astimezone()
    reset = local_now.replace(hour=22, minute=16, second=0, microsecond=0)
    if reset <= local_now:
        reset += timedelta(days=1)
    assert [name for name in label_names(fake, card["id"]) if name.startswith("Resume ")] == [
        labels.resume_label_name(reset)]
    assert [item["state"] for item in offer_items(fake, card["id"])] == ["incomplete"]
    assert "Error" not in label_names(fake, card["id"])
    assert launcher.tmux.paste_calls == pastes
    assert launcher.tmux.keys == keys
    assert launcher.tmux.sent_keys() == raw_keys


@pytest.mark.parametrize("harness, holder", [("claude", CLAUDE), ("codex", CODEX), ("devin", DEVIN)])
def test_other_harnesses_get_no_automatic_quota_recovery(project, fake, launchers, monkeypatch, agent_path,
                                                         virtual_time, harness, holder):
    """agy-quota-resume F§3 test 8: past the reset nothing is typed or recorded for Claude Code, Codex and Devin,
    a long pending stop is still reported and the retirement marker of a reassignment has no deadline."""
    if harness == "devin":
        enable_devin(agent_path)
        project.cfg.agents = {"phases": {"impl": [{"type": DEVIN, "max": 3}, {"type": CLAUDE, "max": 3}]}}
        save_config(project.paths, project.cfg)
    launcher = launchers(f"impl-{harness}-1", harness=harness, agent_type=holder)
    launcher.adapter = dataclasses.replace(launcher.adapter, status=None)  # no status pipe on the fake pane
    card = held(project, fake, launcher, holder_type=holder)
    guarded = []
    launcher.tmux.watchers = lambda pane: guarded.append("watchers")
    launcher.tmux.guarded_input = lambda pane, **kwargs: guarded.append(kwargs)
    stall(launcher)
    pastes, keys, raw_keys = list(launcher.tmux.paste_calls), list(launcher.tmux.keys), launcher.tmux.sent_keys()
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", True))
    run_steps(launcher, 2)
    later = clock.now() + timedelta(days=2)  # any reset on the screen has passed
    monkeypatch.setattr(clock, "now", lambda: later)
    clock.sleep(31 * 60)
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    assert len(comments_with(fake, card["id"], f"kankan instance recover {launcher.instance} --kill")) == 1
    assert instancestate.load_state(project.paths, launcher.instance).agy_recovery is None
    assert guarded == []
    assert (launcher.tmux.paste_calls, launcher.tmux.keys, launcher.tmux.sent_keys()) == (pastes, keys, raw_keys)

    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "stop_requested", False))
    tick(fake, card["id"])
    run_steps(launcher, 8)
    assert launcher.task is None and launcher.state == "limited"
    marker = limit_reassign.episode(launcher)["retire"]
    assert "due" not in marker
    later += timedelta(days=2)
    run_steps(launcher, 8)
    assert launcher.state == "limited" and limit_reassign.episode(launcher)["retire"] == marker
    assert guarded == [] and launcher.tmux.paste_calls == pastes


def test_stalled_agy_allows_agy3p_to_take_new_and_reassigned_cards(
        project, fake, launchers, agent_path, monkeypatch):
    """agy-quota-groups F§8 test 5: the stalled quota does not block the other group."""
    enable_agy(agent_path)
    gemini, third = "agy-geminihelium-high", "agy3p-opus55-high"
    project.cfg.agents = {"phases": {phase: [{"type": gemini, "max": 1}, {"type": third, "max": 2}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    launcher = launchers("impl-agy-1", harness="agy", agent_type=gemini)
    original = held(project, fake, launcher, holder_type=gemini)
    screen = (Path(__file__).parent / "fixtures/screens/limit__agy_quota_limit.txt").read_text()
    launcher.tmux.show(screen)
    run_steps(launcher, 8)
    assert launcher.state == "limited"
    new = fake.add_card(project.cfg.lists["impl"], "New")
    dispatcher.cycle(project, start=lambda project, name: True)
    assert record_of(project, new["id"]).holder_type == third
    from tests.test_dispatcher_cycle import release as finish_card
    finish_card(project, fake, new)
    dispatcher.cycle(project, start=lambda project, name: True)
    tick(fake, original["id"])
    run_steps(launcher, 8)
    assert record_of(project, original["id"]).holder is None
    report = dispatcher.cycle(project, start=lambda project, name: True)
    assert record_of(project, original["id"]).holder_type == third, report.reasons
