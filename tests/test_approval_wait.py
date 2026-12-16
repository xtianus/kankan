"""Approval waits after forwarded comments (approval-wait F§2, F§3; T§2): the launcher returns a forwarded turn that
ends without a signal to its approval wait after the grace, and leaves every other turn to the inactivity rule; in
process with a fake tmux and virtual time."""
from pathlib import Path

import pytest

from kankan import (approvalwait, auditlog, checklists, gitutil, instancestate, limit_reassign, messages, partners,
                    worktrees)
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.config import save_config
from kankan.refstore import card_ref
from kankan import boardsettings
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
BACKGROUND = (Path(__file__).parent / "fixtures" / "screens" / "ready__claude_background_shell.txt").read_text()
ITEMS = {"approve_functional": "Functional spec accepted", "approve_technical": "Technical spec accepted",
         "approve_plan": "Implementation plan accepted", "approve_revised_plan": "Revised plan accepted"}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, harness_ready_seconds=3)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 3}]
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

    def make(name, **kwargs):
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def _record(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return Record.from_blob(value.meta)


def holding(project, fake, launchers, step="approve_functional"):
    """A launcher holding a task card that waits for the approval of ``step`` (its record, file entry and item
    as the hand-over left them), started working, then waiting after its signal."""
    stage = "impl" if step == "approve_revised_plan" else "analysis"
    launcher = launchers(f"{stage}-claude-1")
    card = fake.add_card(project.cfg.lists[stage], "Approval", desc="Specification.")
    entry = {"path": "aispecs/a_spec_functional.md", "commit": "c" * 40, "blob": "b" * 40, "attachment": "x",
             "name": "a_spec_functional.md"}
    record = Record(card=card["id"], short=card["shortLink"], stage=stage, holder=launcher.instance,
                    holder_type=CLAUDE, assignment=card["id"][-16:].rjust(16, "0"), held="assigned",
                    analysis={"step": "functional", "files": {}} if stage == "analysis" else
                    {"step": "complete", "files": {"plan": entry}})
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    launcher.fresh_agent = True
    run_steps(launcher, 4)
    assert launcher.state == "working"
    # the hand-over: the record waits for the approval of the file, its item unticked
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta)
    if stage == "analysis":
        artifact = {"approve_functional": "functional", "approve_technical": "technical", "approve_plan": "plan"}[step]
        record = record.evolve(analysis={"step": step, "files": {artifact: entry},
                                         "approval_requested_at": "2026-12-15T18:27:00Z"})
    else:
        record = record.evolve(plan={"path": entry["path"], "revised": True, "revised_approved": False, "file": entry,
                                     "approval_requested_at": "2026-12-15T18:27:00Z"})
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(record.to_dict()), value.oid)
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.USER_COMMANDS,
                            [(ITEMS[step], False)])
    launcher.tmux.show("ready")
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human"
    return launcher, card


def forward(launcher, fake, card, text="Why this approach?"):
    """A board member's comment, forwarded and confirmed: the agent works on it."""
    pastes = len(launcher.tmux.pastes)
    fake.user_comment(card["id"], text)
    for _ in range(12):
        run_steps(launcher, 1)
        if len(launcher.tmux.pastes) > pastes and launcher.state == "working":
            break
    assert text in launcher.tmux.pastes[-1] and launcher.state == "working"


def events(project, name):
    return [e for e in auditlog.read(project.paths) if e.get("event") == name]


def errors(fake, card):
    return [c for c in fake.card_comments(card["id"]) if messages.NO_SIGNAL in c]


@pytest.mark.parametrize("step", list(ITEMS))
def test_a_silent_turn_returns_to_its_approval_wait_and_the_next_comments_arrive(project, fake, launchers, step):
    """F§3 scenarios 1 and 2: the agent answers with only a note (or nothing) and stops; after the grace the instance
    waits again, without `Error`, recovery comment or cache note, with the waiting prefix and one audit event; the
    reply posted while it worked and a later one are both forwarded."""
    launcher, card = holding(project, fake, launchers, step)
    comments = len(fake.card_comments(card["id"]))
    forward(launcher, fake, card)
    fake.user_comment(card["id"], "Also: what about the cache?")  # posted while the agent works
    launcher.tmux.show("ready")
    run_steps(launcher, 10)
    assert launcher.state == "working"  # within the grace
    pastes = len(launcher.tmux.pastes)
    for _ in range(10):
        run_steps(launcher, 1)
        if launcher.state != "working":
            break
    assert launcher.state == "waiting_human" or "what about the cache" in launcher.tmux.pastes[-1]
    [event] = events(project, "approval_wait_recovered")
    assert event["card"] == card["id"] and event["item"] == ITEMS[step] and event["task"] == launcher.task["id"]
    run_steps(launcher, 3)
    assert any("what about the cache" in text for text in launcher.tmux.pastes[pastes:])
    added = fake.card_comments(card["id"])[comments:]
    assert not errors(fake, card) and not any("Prompt cache" in c for c in added)
    assert all(c.startswith(messages.FORWARDED) or "Why this" in c or "what about" in c for c in added)
    # that reply's turn recovers too, and a comment after the return to waiting is forwarded
    launcher.tmux.show("ready")
    run_steps(launcher, 25)
    assert launcher.state == "waiting_human" and len(events(project, "approval_wait_recovered")) == 2
    assert instancestate.load_state(project.paths, launcher.instance).state == "waitinguser"
    forward(launcher, fake, card, "One more question.")
    assert not errors(fake, card)


def test_a_tick_during_the_reply_is_consumed_before_the_pending_comments(project, fake, launchers):
    """F§3 scenario 2: the approval ticked while the agent replied advances the step when waiting resumes."""
    launcher, card = holding(project, fake, launchers, "approve_revised_plan")
    forward(launcher, fake, card)
    found = checklists.find(project.trello.card(card["id"]), checklists.USER_COMMANDS, "Revised plan accepted")
    fake.user_tick_check_item(card["id"], found.id)
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert events(project, "approval_wait_recovered")
    assert _record(project, card["id"]).plan["revised_approved"] is True
    assert messages.APPROVAL_TICKED.format(item="Revised plan accepted") in launcher.tmux.pastes[-1]


def test_explicit_wait_needs_no_grace(project, fake, launchers):
    """F§3 scenario 5: the agent's `wait` signal makes it wait at once; no recovery is logged."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting", {"approval_wait": True})
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and launcher.next_comment_poll == 0.0  # the next step polls at once
    run_steps(launcher, 1)
    assert launcher.next_comment_poll > 0
    assert not events(project, "approval_wait_recovered")


def test_outside_an_approval_step_the_inactivity_rule_applies(project, fake, launchers):
    """F§3 scenario 3: a turn forwarded while the record waits for no approval gets the ordinary `Error`."""
    launcher, card = holding(project, fake, launchers)
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta)
    moved = record.evolve(analysis={**record.analysis, "step": "technical"})
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(moved.to_dict()), value.oid)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 70)
    assert launcher.state == "working" and not events(project, "approval_wait_recovered")
    assert len(errors(fake, card)) == 1


@pytest.mark.parametrize("case", ["dirty", "unreadable", "commit", "background", "partner", "reassign", "terminal"])
def test_a_turn_that_did_work_keeps_the_inactivity_rule(project, fake, launchers, monkeypatch, case):
    """F§3 scenarios 4 and 6: uncommitted changes, an unreadable worktree, a new commit, background work shown, a running partner, a pending
    limit reassignment or the user typing in the terminal: no recovery, the ordinary inactivity rule (a reminder
    first for background work)."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    worktree = project.paths.worktree_root / launcher.instance
    if case == "dirty":
        (worktree / "draft.md").write_text("draft\n")
    elif case == "unreadable":
        def unreadable(path):
            raise KankanError(Status.INTERNAL_ERROR, "git status failed")
        monkeypatch.setattr(worktrees, "dirty_files", unreadable)
    elif case == "commit":
        (worktree / "draft.md").write_text("draft\n")
        gitutil.run(worktree, ["add", "draft.md"])
        gitutil.run(worktree, ["-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "draft"])
    elif case == "partner":
        monkeypatch.setattr(partners, "active", lambda paths, instance, task_id: [1])
    elif case == "reassign":
        monkeypatch.setattr(limit_reassign, "pending", lambda launcher: {"state": "accepted"})
    elif case == "terminal":
        launcher.tmux.activity = 10 ** 11
    launcher.tmux.show(BACKGROUND if case == "background" else "ready")
    run_steps(launcher, 70)
    assert launcher.state == "working" and not events(project, "approval_wait_recovered")
    if case == "background":
        assert messages.BACKGROUND_REMINDER in launcher.tmux.pastes
    else:
        assert len(errors(fake, card)) == 1


def test_signals_and_holds_go_before_the_recovery(project, fake, launchers):
    """F§3 scenario 7 and T§2.3: a signal written during the grace is taken by the working loop; a `HOLD` during the
    grace suspends the agent and no recovery happens."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 5)
    fake.user_label(card["id"], project.cfg.labels["hold"])
    run_steps(launcher, 25)
    assert launcher.state == "suspending" and not events(project, "approval_wait_recovered")


def test_a_reverted_classification_after_recovery_works_again_silently(project, fake, launchers):
    """T§2.4: the screen shows work again right after the recovery with no delivery or typing: back to working,
    without the terminal-resumption comment."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_human"
    launcher.tmux.show("working")
    run_steps(launcher, 1)
    assert launcher.state == "working" and events(project, "approval_wait_reverted")
    assert not any(messages.RESUMED in c for c in fake.card_comments(card["id"]))


def test_the_baseline_is_kept_across_a_retry_and_a_legacy_journal_has_none(project, fake, launchers):
    """T§2.1: the HEAD recorded before the first paste stays when the journal is pasted again; a journal left in
    `sending` without a baseline is requeued with the unavailable one, and its turn does not recover."""
    launcher, card = holding(project, fake, launchers)
    head = approvalwait.baseline(launcher)
    launcher.tmux.on_paste = lambda text: None  # the paste is not confirmed
    fake.user_comment(card["id"], "Hello?")
    run_steps(launcher, 8)
    pending = launcher.load().pending_forward
    assert pending["status"] == "sending" and pending["head"] == head
    instancestate.update_state(project.paths, launcher.instance,
                               lambda s: s.pending_forward.update(head="0" * 40))
    run_steps(launcher, 20)  # retried after the unconfirmed first attempt
    assert launcher.load().pending_forward["head"] == "0" * 40
    instancestate.update_state(project.paths, launcher.instance, lambda s: s.pending_forward.pop("head"))
    previous = launcher.load()
    release(project, launcher)
    again = launchers(launcher.instance, state=None)
    again.resume_held(previous)
    assert again.load().pending_forward["head"] is None and again.load().pending_forward["status"] == "queued"
