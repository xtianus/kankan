"""Approval waits after forwarded comments (approval-wait F§2, F§3; T§2): the launcher returns a forwarded turn that
ends without a signal to its approval wait after the grace, and leaves every other turn to the inactivity rule; in
process with a fake tmux and virtual time."""
import time
from pathlib import Path

import pytest

from kankan import (approvalwait, auditlog, checklists, clock, faults, gitutil, instancestate, limit_reassign, messages,
                    partners, prefix, worktrees)
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.config import save_config
from kankan.refstore import card_ref
from kankan import boardsettings
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"
BACKGROUND = (Path(__file__).parent / "fixtures" / "screens" / "ready__claude_background_shell.txt").read_text()
HARNESS_PROMPT = (Path(__file__).parent / "fixtures" / "screens" / "harness_prompt__claude_dangerous_rm.txt").read_text()
ITEMS = {"approve_functional": "Functional spec accepted", "approve_technical": "Technical spec accepted",
         "approve_plan": "Implementation plan accepted", "approve_revised_plan": "Revised plan accepted"}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    # No fast-poll windows: their real-time 🔥 indicator would change the asserted titles under parallel load.
    # Drive approval grace periods only with the steps the test advances.
    start = clock.monotonic() - virtual_time[0]
    monkeypatch.setattr(clock, "monotonic", lambda: start + virtual_time[0])
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                           wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=1, harness_ready_seconds=3,
                           fast_window_seconds=0)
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
    return [c for c in fake.card_comments(card["id"]) if "agent stopped without a signal" in c]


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
    name = fake.state["cards"][card["id"]]["name"]
    assert name.startswith((prefix.PREFIXES["waitinguser_warm"], prefix.PREFIXES["waitinguser_cold"])), name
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
    fake.user_comment(card["id"], "A reply while it explains.")
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting", {"approval_wait": True})
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and launcher.next_comment_poll == 0.0  # the next step polls at once
    run_steps(launcher, 1)
    assert launcher.next_comment_poll > 0
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert "A reply while it explains." in launcher.tmux.pastes[-1]
    assert not events(project, "approval_wait_recovered")


def test_outside_an_approval_step_the_inactivity_rule_applies(project, fake, launchers):
    """F§3 scenario 3: a turn forwarded while the record waits for no approval gets the ordinary `Error`."""
    launcher, card = holding(project, fake, launchers)
    value = project.refs.read(card_ref(card["id"]))
    record = Record.from_blob(value.meta)
    moved = record.evolve(analysis={**record.analysis, "step": "technical"})
    project.refs.update(card_ref(card["id"]), project.refs.write_blob(moved.to_dict()), value.oid)
    forward(launcher, fake, card)
    launcher.tmux.on_paste = None  # the agent ignores the reminder
    launcher.tmux.show("ready")
    run_steps(launcher, 130)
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
    launcher.tmux.on_paste = None  # the agent ignores the reminder
    launcher.tmux.show(BACKGROUND if case == "background" else "ready")
    run_steps(launcher, 130)
    assert launcher.state == "working" and not events(project, "approval_wait_recovered")
    if case != "terminal":
        assert messages.REMINDER_APPROVAL in launcher.tmux.pastes
    assert len(errors(fake, card)) == 1


@pytest.mark.parametrize("case", ["hold", "move", "signal", "key"])
def test_signals_holds_moves_and_later_writes_go_before_the_recovery(project, fake, launchers, case):
    """F§3 scenario 7 and T§2.1–§2.3: a `HOLD` or a move during the grace suspends the agent; a signal is taken by the
    working loop; a later write to the pane (a `keys:` answer) ends the turn's eligibility. No recovery happens."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 5)
    if case == "hold":
        fake.user_label(card["id"], project.cfg.labels["hold"])
    elif case == "move":
        fake.user_move(card["id"], project.cfg.lists["impl"])
    elif case == "signal":
        instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "continue")
    else:
        launcher.send_user_key("y")
    run_steps(launcher, 25)
    assert not events(project, "approval_wait_recovered")
    assert launcher.state == ("suspending" if case in ("hold", "move") else "working")


def test_readiness_must_be_continuous(project, fake, launchers):
    """T§2.2: a working screen during the grace starts it again."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 1, seconds=10)  # few long steps: little real time adds to the virtual time
    launcher.tmux.show("working")
    run_steps(launcher, 2)
    launcher.tmux.show("ready")
    run_steps(launcher, 1, seconds=8)
    run_steps(launcher, 1)
    assert launcher.state == "working" and not events(project, "approval_wait_recovered")
    run_steps(launcher, 1, seconds=7)
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human"


@pytest.mark.parametrize("case,reason", [("item", "item_missing"), ("question", "card"), ("step", "request_changed"),
                                         ("moved", "card")])
def test_the_recheck_refuses_a_changed_card_or_record(project, fake, launchers, case, reason):
    """T§2.3: under the project lock the request, its item and the live card are checked again."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    if case == "item":
        for checklist in fake.state["checklists"].values():
            if checklist["idCard"] == card["id"]:
                checklist["checkItems"] = [i for i in checklist["checkItems"] if i["name"] != ITEMS["approve_functional"]]
    elif case == "question":
        fake.user_label(card["id"], project.cfg.labels["question"])
    elif case == "step":
        value = project.refs.read(card_ref(card["id"]))
        record = Record.from_blob(value.meta)
        moved = record.evolve(analysis={**record.analysis, "step": "technical"})
        project.refs.update(card_ref(card["id"]), project.refs.write_blob(moved.to_dict()), value.oid)
    else:
        fake.user_move(card["id"], project.cfg.lists["impl"])
    launcher.tmux.show("ready")
    assert approvalwait._check(launcher, launcher.approval_turn) == reason


def test_an_unacknowledged_forward_still_recovers_and_the_next_input_follows(project, fake, launchers, monkeypatch):
    """T§2.4: the `forwarded` comment failing does not block the return to waiting; once it posts, the next
    comment is forwarded."""
    from kankan.errors import KankanError as Error
    original, failing = project.trello.comment_once, [True]

    def comment_once(card_id, text, op_id):
        if failing[0] and text == messages.FORWARDED:
            raise Error(Status.NETWORK_ERROR, "down")
        return original(card_id, text, op_id)
    monkeypatch.setattr(project.trello, "comment_once", comment_once)
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    assert launcher.load().pending_forward["status"] == "confirmed"
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_human" and events(project, "approval_wait_recovered")
    fake.user_comment(card["id"], "After the outage.")
    run_steps(launcher, 10)
    assert not any("After the outage." in text for text in launcher.tmux.pastes)
    failing[0] = False
    run_steps(launcher, 15)
    assert sum("After the outage." in text for text in launcher.tmux.pastes) == 1


@pytest.mark.parametrize("committed", [False, True])
def test_a_replayed_forward_recovers_unless_a_commit_came_since_its_first_paste(project, fake, launchers, monkeypatch,
                                                                                committed):
    """T§2.1: a launcher that crashed just before the paste replays the forward under a new task; its turn recovers
    when the worktree is still at the commit recorded before the first paste, and gets the inactivity `Error` when a
    commit came in between."""
    launcher, card = holding(project, fake, launchers)
    fake.user_comment(card["id"], "Explain, please.")
    monkeypatch.setenv("KANKAN_FAULT", "v2_before_forward_paste")
    with pytest.raises(faults.SimulatedCrash):
        run_steps(launcher, 12)
    monkeypatch.delenv("KANKAN_FAULT")
    if committed:
        worktree = project.paths.worktree_root / launcher.instance
        (worktree / "draft.md").write_text("draft\n")
        gitutil.run(worktree, ["add", "draft.md"])
        gitutil.run(worktree, ["-c", "user.name=t", "-c", "user.email=t@x", "commit", "-qm", "draft"])
    previous = launcher.load()
    release(project, launcher)
    again = launchers(launcher.instance, state=None)
    again.fresh_agent = True
    again.resume_held(previous)
    again.set_state(again.resume_state)
    again.tmux.on_paste = lambda text: again.tmux.show("working")
    for _ in range(12):
        run_steps(again, 1)
        if again.state == "working":
            break
    assert "Explain, please." in again.tmux.pastes[-1]
    again.tmux.on_paste = None
    again.tmux.show("ready")
    run_steps(again, 130)
    if committed:
        assert again.state == "working" and not events(project, "approval_wait_recovered")
        assert len(errors(fake, card)) == 1
    else:
        assert again.state == "waiting_human" and events(project, "approval_wait_recovered")
        assert not errors(fake, card)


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


@pytest.mark.parametrize("later_end", [False, True])
def test_a_short_turn_takes_its_turn_end_from_the_first_fresh_ready_screen(project, fake, launchers, later_end):
    """T§2.2 and T§3 (a short activity-confirmed turn): a forward confirmed by an agent command while the screen never
    showed work records no turn end; the recovery estimates it at the first fresh ready screen, so the waiting prefix
    is warm. A turn end recorded after the send is kept."""
    launcher, card = holding(project, fake, launchers)
    old = 1000.0  # a turn end long before the forward: a cold cache
    instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "turn_ended_at", old))

    def note_quickly(text):  # `kankan note` during the paste; the screen stays ready
        task_id = launcher.task["id"]
        instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(
            s, "task_activity", {"task_id": task_id, "turn": None, "at": time.time()}))
    launcher.tmux.on_paste = note_quickly
    launcher.tmux.show("ready")
    forward(launcher, fake, card)
    assert launcher.load().turn_ended_at == old
    recorded = None
    if later_end:
        recorded = time.time()
        instancestate.update_state(project.paths, launcher.instance, lambda s: setattr(s, "turn_ended_at", recorded))
    estimate = None
    for _ in range(25):
        run_steps(launcher, 1)
        if launcher.approval_turn is not None and launcher.approval_turn["ready_wall"] is not None:
            estimate = launcher.approval_turn["ready_wall"]
        if launcher.state == "waiting_human":
            break
    assert launcher.state == "waiting_human" and events(project, "approval_wait_recovered")
    assert estimate is not None and estimate > old
    assert launcher.load().turn_ended_at == (recorded if later_end else estimate)
    name = fake.state["cards"][card["id"]]["name"]
    assert name.startswith(prefix.PREFIXES["waitinguser_warm"]), name


def test_a_harness_prompt_during_the_turn_becomes_a_harness_question(project, fake, launchers, monkeypatch):
    """T§2.2 and T§3 (an open harness episode): a harness prompt shown during the forwarded turn follows the harness
    question path even when its readiness lasts longer than the grace; it is never recovered."""
    launcher, card = holding(project, fake, launchers)
    setting = launcher.setting
    # longer than the grace: only the guard prevents a recovery
    monkeypatch.setattr(launcher, "setting", lambda key: 30 if key == "harness_ready_seconds" else setting(key))
    forward(launcher, fake, card)
    launcher.tmux.show(HARNESS_PROMPT)
    run_steps(launcher, 2)
    assert launcher.harness_episode is not None
    launcher.tmux.show("ready")
    for _ in range(40):
        run_steps(launcher, 1)
        if launcher.state == "waiting_human":
            break
    assert launcher.state == "waiting_human" and not events(project, "approval_wait_recovered")
    assert any("dangerous" in c or "rm -rf" in c for c in fake.card_comments(card["id"])
               if c.startswith(messages.HARNESS_QUESTION.split("{")[0]))
    assert project.cfg.labels["answer_needed"] in fake.state["cards"][card["id"]]["idLabels"]


def test_a_restarted_launcher_during_the_grace_applies_the_inactivity_rule(project, fake, launchers):
    """T§2.1 and T§3 (a restarted launcher during the grace): the marker lives in the launcher only, so a launcher
    restarted after a confirmed forward does not recover the turn; the ordinary inactivity rule applies."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 5)
    assert launcher.approval_turn is not None and launcher.state == "working"
    previous = launcher.load()
    release(project, launcher)
    again = launchers(launcher.instance, state=None)
    again.fresh_agent = True
    again.resume_held(previous)
    again.set_state(again.resume_state)
    assert again.state == "working" and again.approval_turn is None
    again.tmux.on_paste = lambda text: again.tmux.show("working")
    for _ in range(30):  # the resumed task is prompted again: a new turn that no forward started
        run_steps(again, 1)
        if again.tmux.pastes and not again.writes and again.awaiting is None:
            break
    assert again.tmux.pastes and not again.writes and again.approval_turn is None
    again.tmux.on_paste = None
    again.tmux.show("ready")
    run_steps(again, 130)
    assert again.state == "working" and not events(project, "approval_wait_recovered")
    assert len(errors(fake, card)) == 1


def test_an_answer_to_an_agent_question_at_an_approval_step_recovers(project, fake, launchers):
    """T§3 (a forwarded answer to an agent question during approval): the agent `ask`s during a forwarded turn, the
    board member's answer is forwarded while the record still waits for the approval, and the agent stops without a
    signal: the turn returns to the approval wait."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")  # `kankan ask`
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and launcher.approval_turn is None
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    forward(launcher, fake, card, "Option B, please.")
    assert launcher.approval_turn is not None
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_human" and len(events(project, "approval_wait_recovered")) == 1
    assert not errors(fake, card)


def test_a_new_turn_is_not_throttled_by_an_earlier_check(project, fake, launchers):
    """T§2.3: the check throttle belongs to one candidate turn; a turn forwarded after a recovery is checked as soon
    as its own grace ends."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_human"
    launcher.next_recovery_check = clock.monotonic() + 1000  # a throttle left over from an earlier candidate
    forward(launcher, fake, card, "A quick follow-up.")
    assert launcher.next_recovery_check == 0.0
    launcher.tmux.show("ready")
    run_steps(launcher, 20)
    assert launcher.state == "waiting_human" and len(events(project, "approval_wait_recovered")) == 2


def test_agent_stops_18_edited_approval_file_gets_reminder(project, fake, launchers):
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    (project.paths.worktree_root / launcher.instance / "draft.md").write_text("changed\n")
    launcher.tmux.show("ready")
    run_steps(launcher, 1, seconds=61)
    run_steps(launcher, 1)
    assert messages.REMINDER_APPROVAL in launcher.tmux.pastes
    assert not events(project, "approval_wait_recovered") and not errors(fake, card)
