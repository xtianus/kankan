"""Resume prompts while waiting for the user (resume-prompt F§2–F§5, T§3–§4): a turn that starts with the word `resume`
(from `airesumer.sh` or by hand) is no answer typed in the terminal, and neither is any turn that starts while no
attached client has typed since the wait began; in process with a fake tmux, a fake board and virtual time."""
import pytest

from kankan import auditlog, checklists, instancestate, labels, messages, qa
from kankan.cards import Record
from kankan.config import save_config
from kankan.refstore import card_ref
from kankan import boardsettings
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps
from tests.test_approval_wait import ITEMS, errors, forward, holding

CLAUDE = "claude-opus55-medium"
LATER = 10 ** 11  # an attached client's keystroke after the wait began
BEFORE = 1.0  # one long before it
# the screens after a submitted prompt, as the harness echoes it (adapter notes: synthetic until captured live)
RESUMED = "  I still wait for your answer.\n\n❯ {prompt}\n\n✶ Proofing… (2s · ↓ 175 tokens · esc to interrupt)\n\n❯ \n"
LIMIT_BEFORE_RESUME = "  ⎿  You've hit your session limit · resets 11pm\n"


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

    def make(name="impl-claude-1", **kwargs):
        launcher = make_launcher(project, name, **kwargs)
        made.append(launcher)
        return launcher
    yield make
    for launcher in made:
        release(project, launcher)


def screen(prompt):
    return RESUMED.format(prompt=prompt)


def events(project, name):
    return [e for e in auditlog.read(project.paths) if e.get("event") == name]


def names(fake, card):
    return [fake.state["labels"][label]["name"] for label in fake.state["cards"][card["id"]]["idLabels"]
            if label in fake.state["labels"]]


def resumed_comments(fake, card):
    return [c for c in fake.card_comments(card["id"]) if messages.RESUMED in c]


def derived(project, launcher):
    return instancestate.load_state(project.paths, launcher.instance).state


def working(project, fake, launcher, kind="task"):
    """An implementer started on a fresh card, working."""
    card = fake.add_card(project.cfg.lists["impl"], "Wait", desc="Specification.")
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", holder=launcher.instance,
                    holder_type=CLAUDE, assignment=card["id"][-16:].rjust(16, "0"), held="assigned")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(record.to_dict()))
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    launcher.fresh_agent = True
    run_steps(launcher, 4)
    assert launcher.state == "working"
    launcher.tmux.on_paste = None
    return card


def waiting(project, fake, launcher, cause="ask"):
    """The agent ran `kankan ask` (or `kankan fail`): the label of its cause set, the signal consumed, the turn ended
    (a ready screen seen), so the next working screen is a candidate answer."""
    card = working(project, fake, launcher)
    key = "answer_needed" if cause == "ask" else "error"
    labels.set_label(project, card["id"], project.cfg.labels[key], cause, launcher.store)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human" and launcher.waiting_saw_ready
    return card


def label_of(cause):
    return "Answer needed" if cause == "ask" else "Error"


def assert_still_waiting(project, fake, launcher, card, cause="ask"):
    assert launcher.state == "waiting_human" and derived(project, launcher) == "waitinguser"
    assert label_of(cause) in names(fake, card)
    assert not resumed_comments(fake, card)
    assert not events(project, "resumed_from_terminal")


# ---------------------------------------------------------------------------------------------- F§5 tests 1 and 2

@pytest.mark.parametrize("cause", ["ask", "fail"])
def test_resume_with_nobody_attached_is_not_an_answer(project, fake, launchers, cause):
    """F§5 tests 1 and 8: `airesumer.sh` types `resume` into an agent waiting after `ask` or `fail`: the label stays,
    no "resumed" comment, still `waitinguser`; a comment posted afterwards is forwarded."""
    launcher = launchers()
    card = waiting(project, fake, launcher, cause)
    comments = len(fake.card_comments(card["id"]))
    launcher.tmux.show(screen("resume"))
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card, cause)
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["resume_prompt"]
    assert not launcher.waiting_saw_ready and launcher.ready_since is None
    assert len(fake.card_comments(card["id"])) == comments
    # the agent ends its one-line turn: still waiting, and a user comment is delivered
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card, cause)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    fake.user_comment(card["id"], "Here is my answer.")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert "Here is my answer." in launcher.tmux.pastes[-1] and launcher.state == "working"


@pytest.mark.parametrize("typed", ["Resume ", "  RESUME", "resume"])
def test_resume_typed_by_an_attached_user_is_not_an_answer_either(project, fake, launchers, typed):
    """F§5 test 2: the word typed by hand, in any letter case and with spaces, with client activity after the wait."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.tmux.activity = LATER
    launcher.tmux.show(screen(typed))
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card)
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["resume_prompt"]


# ---------------------------------------------------------------------------------------------------- F§5 test 3

def test_another_prompt_typed_by_an_attached_user_answers_as_today(project, fake, launchers):
    """F§5 test 3: text other than `resume` typed by a user attached to the session: label cleared, the "resumed"
    comment, the agent works."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.tmux.attached_at = BEFORE  # detached since, so that only the answer itself marks the turn as the user's
    launcher.tmux.activity = LATER
    launcher.tmux.show(screen("Option B, please."))
    run_steps(launcher, 3)
    assert launcher.state == "working" and derived(project, launcher) == "working"
    assert launcher.terminal_turn  # no reminder when it stops (agent-stops F§3)
    assert "Answer needed" not in names(fake, card)
    assert len(resumed_comments(fake, card)) == 1 and events(project, "resumed_from_terminal")
    assert not events(project, "resume_not_answer")


@pytest.mark.parametrize("activity", [None, BEFORE])
def test_a_turn_with_no_typing_since_the_wait_is_not_an_answer(project, fake, launchers, activity):
    """F§4, second paragraph: any turn that starts while nobody attached typed since the wait began (no client, or
    one that typed before the wait) keeps the wait, whatever the prompt reads."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.tmux.activity = activity
    launcher.tmux.show(screen("an external tool's words"))
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card)
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["no_client_input"]


def test_a_forwarded_paste_is_not_a_resume_prompt(project, fake, launchers):
    """T§2: a forwarded comment (a multi-line paste) never reads as the resume word; the forward path is unchanged."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show(screen(text.splitlines()[0]) + "\n  more\n")
    fake.user_comment(card["id"], "Please resume the work on B.")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert launcher.state == "working"
    assert not events(project, "resume_not_answer") and not resumed_comments(fake, card)


# ---------------------------------------------------------------------------------------------------- F§5 test 4

@pytest.mark.parametrize("step", ["approve_functional", "approve_revised_plan"])
def test_a_resume_prompt_at_an_approval_wait_accepts_nothing(project, fake, launchers, step):
    """F§5 test 4: the file waits for acceptance and the agent gets `resume`: the item stays unticked, no hand-over,
    still `waitinguser`; a later tick sends the agent on and a later comment still reaches it."""
    launcher, card = holding(project, fake, launchers, step)
    pastes = len(launcher.tmux.pastes)
    launcher.tmux.activity = None
    launcher.tmux.show(screen("resume"))
    run_steps(launcher, 4)
    assert launcher.state == "waiting_human" and derived(project, launcher) == "waitinguser"
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["resume_prompt"]
    item = checklists.find(project.trello.card(card["id"]), checklists.USER_COMMANDS, ITEMS[step])
    assert item.state != "complete" and len(launcher.tmux.pastes) == pastes
    assert not resumed_comments(fake, card) and not errors(fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    fake.user_comment(card["id"], "Please change the title.")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.state == "working":
            break
    assert "Please change the title." in launcher.tmux.pastes[-1]
    # the user ticks the item later: the wait goes on to the next step as today
    launcher.tmux.show("ready")
    run_steps(launcher, 25)
    assert launcher.state == "waiting_human"
    fake.user_tick_check_item(card["id"], item.id)
    run_steps(launcher, 10)
    assert messages.APPROVAL_TICKED.format(item=ITEMS[step]) in launcher.tmux.pastes[-1]


def test_a_resume_prompt_after_an_approval_wait_recovery_keeps_the_wait(project, fake, launchers):
    """F§5 test 4 (after a recovery) and T§3: the recovered wait would read the resumer's turn, which has no client
    input, as the classifier's reversal and go back to working; the resume check comes first, so it stays
    `waitinguser` and, since the instance never works, the inactivity rule never raises an `Error`."""
    launcher, card = holding(project, fake, launchers)
    forward(launcher, fake, card)
    launcher.tmux.show("ready")
    run_steps(launcher, 25)
    assert launcher.state == "waiting_human" and events(project, "approval_wait_recovered")
    assert launcher.recovered is not None
    launcher.tmux.show(screen("resume"))
    run_steps(launcher, 2)
    assert launcher.state == "waiting_human" and launcher.recovered is None
    assert not events(project, "approval_wait_reverted")
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["resume_prompt"]
    launcher.tmux.show("ready")
    run_steps(launcher, 80)
    assert launcher.state == "waiting_human" and derived(project, launcher) == "waitinguser"
    assert not errors(fake, card) and not resumed_comments(fake, card)


# ---------------------------------------------------------------------------------------------------- F§5 test 5

def test_a_limit_after_ask_then_resume_keeps_the_question_open(project, fake, launchers):
    """F§5 test 5: `ask` signalled, a usage limit stops the agent before it ends its turn: `limited` with the
    `Resume` label; `airesumer.sh` types `resume`: the label goes, the instance returns to waiting, the turn is no
    answer and the card keeps `Answer needed`."""
    launcher = launchers()
    card = working(project, fake, launcher)
    labels.set_label(project, card["id"], project.cfg.labels["answer_needed"], "ask", launcher.store)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    assert launcher.state == "waiting_human" and not launcher.waiting_saw_ready
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited" and derived(project, launcher) == "stalled"
    assert [n for n in names(fake, card) if n.startswith("Resume ")]
    launcher.tmux.show(LIMIT_BEFORE_RESUME + screen("resume"))
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human" and derived(project, launcher) == "waitinguser"
    assert not [n for n in names(fake, card) if n.startswith("Resume ")]
    assert "Answer needed" in names(fake, card) and not resumed_comments(fake, card)
    assert not events(project, "resumed_from_terminal")
    # the turn the agent finishes is not mistaken for an answer, and a later user comment is forwarded
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card)


def test_a_limit_with_the_ask_turn_ended_then_resume_is_no_answer(project, fake, launchers):
    """T§4: the limit arrives after the turn ended (a ready screen seen while waiting); the state restored is
    `waiting_human`, and the resumed screen goes through the same checks."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    launcher.tmux.show(LIMIT_BEFORE_RESUME + screen("resume"))
    run_steps(launcher, 3)
    assert_still_waiting(project, fake, launcher, card)


# ---------------------------------------------------------------------------------------------------- F§5 test 6

def test_a_limit_before_any_question_resumes_the_work_as_today(project, fake, launchers):
    """F§5 test 6: a usage limit in the middle of the work, before any signal: `resume` makes the agent go on, the
    instance is `working` again, and no `resume_not_answer` is logged."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.tmux.show("limit")
    run_steps(launcher, 2)
    assert launcher.state == "limited"
    launcher.tmux.show(LIMIT_BEFORE_RESUME + screen("resume"))
    run_steps(launcher, 3)
    assert launcher.state == "working" and derived(project, launcher) == "working"
    assert not [n for n in names(fake, card) if n.startswith("Resume ")]
    assert not events(project, "resume_not_answer") and not resumed_comments(fake, card)


# ---------------------------------------------------------------------------------------------------- F§5 test 7

def test_a_resume_prompt_on_a_question_card_starts_no_turn(project, fake, launchers, monkeypatch):
    """F§5 test 7: a question card whose agent answered and waits gets `resume`: no new turn, no comment; the next
    user comment starts the next turn."""
    launcher = launchers()
    card = working(project, fake, launcher)
    launcher.task = dict(launcher.task, kind="question", conversation="a" * 16)
    instancestate.write_signal(project.paths, launcher.instance, launcher.task["id"], "waiting")
    run_steps(launcher, 1)
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    assert launcher.state == "waiting_human"
    starts = []
    new_input = []
    monkeypatch.setattr(qa, "waiting_poll", lambda launcher: (starts.append(1), "b" * 16)[1] if new_input else None)
    comments = len(fake.card_comments(card["id"]))
    pastes = len(launcher.tmux.pastes)
    launcher.tmux.show(screen("resume"))
    run_steps(launcher, 4)
    assert launcher.state == "waiting_human" and derived(project, launcher) == "waitinguser"
    assert [e["reason"] for e in events(project, "resume_not_answer")][:1] == ["resume_prompt"]
    assert not starts and len(launcher.tmux.pastes) == pastes
    assert len(fake.card_comments(card["id"])) == comments
    launcher.tmux.show("ready")
    run_steps(launcher, 3)
    new_input.append(1)  # the next user comment: the poll finds input no answer covers
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    for _ in range(12):
        run_steps(launcher, 1)
        if launcher.writes:
            break
    # the poll started the next turn: its prompt is queued (the fake task has no conversation files to confirm it)
    assert starts and [w.text for w in launcher.writes] == [messages.QA_TURN_PROMPT]
    assert not resumed_comments(fake, card)


# ---------------------------------------------------------------------------------------------------- F§5 test 9

def test_a_comment_posted_during_the_resume_turn_is_forwarded_when_ready(project, fake, launchers):
    """F§5 test 9: a comment posted while the agent handles the resume prompt is forwarded once it is ready again."""
    launcher = launchers()
    card = waiting(project, fake, launcher)
    pastes = len(launcher.tmux.pastes)
    launcher.tmux.show(screen("resume"))
    run_steps(launcher, 2)
    fake.user_comment(card["id"], "Actually, go with option C.")
    run_steps(launcher, 8)  # the agent still works on the resume turn: nothing is written
    assert len(launcher.tmux.pastes) == pastes and launcher.state == "waiting_human"
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working")
    launcher.tmux.show("ready")
    for _ in range(12):
        run_steps(launcher, 1)
        if len(launcher.tmux.pastes) > pastes:
            break
    assert "Actually, go with option C." in launcher.tmux.pastes[-1]
    assert not resumed_comments(fake, card)


def devin_rows(mark, prompt):
    """The rows Devin draws for a submitted ``prompt``; the 3000.18 layout shows the time on the first row."""
    rows = [mark + (" " + row if row else "") for row in prompt.split("\n")]
    if mark == "┃":
        rows[0] += "  11:34"
    return rows


def devin_waiting(project, fake, launchers):
    from kankan.adapters import load_adapter

    launcher = launchers()
    card = waiting(project, fake, launcher)
    launcher.adapter = load_adapter(None, "devin")
    launcher.tmux.activity = LATER
    return launcher, card


def devin_screen(rows):
    return ("\n".join(rows) + "\n⡆⠀ Thinking · 0s (esc twice to interrupt)\n"
            + "─" * 80 + "\n❭ Guide Devin while it works\n" + "─" * 80
            + "\nSWE-2.1 Medium · bypass\n")


def assert_answered(project, fake, launcher, card):
    assert launcher.state == "working" and derived(project, launcher) == "working"
    assert "Answer needed" not in names(fake, card)


@pytest.mark.parametrize("mark", ["│", "┃"])
@pytest.mark.parametrize("prompt", ["resume", "answer\nresume", "answer\n\nresume"])
def test_devin_typed_resume_and_multiline_answer(project, fake, launchers, mark, prompt):
    launcher, card = devin_waiting(project, fake, launchers)
    launcher.tmux.show(devin_screen(devin_rows(mark, prompt)))
    run_steps(launcher, 3)
    if prompt == "resume":
        assert_still_waiting(project, fake, launcher, card)
    else:
        assert_answered(project, fake, launcher, card)


@pytest.mark.parametrize("mark", ["│", "┃"])
@pytest.mark.parametrize("prompt, hidden", [("answer\nresume", 1), ("answer\n\nresume", 1), ("answer\n\nresume", 2)])
def test_devin_clipped_multiline_answer_ends_the_wait(project, fake, launchers, mark, prompt, hidden):
    """devin-echo F§2.4: the first ``hidden`` rows of the answer have scrolled above the visible pane."""
    launcher, card = devin_waiting(project, fake, launchers)
    rows = devin_rows(mark, prompt)
    visible = devin_screen(rows[hidden:])
    history = "\n".join(["kankan-pane-capture 80 40 1 2000 2000", *rows[:hidden], visible])
    launcher.tmux.capture_history = lambda pane, lines=2000: history
    launcher.tmux.show(visible)
    run_steps(launcher, 3)
    assert_answered(project, fake, launcher, card)


@pytest.mark.parametrize("mark", ["│", "┃"])
@pytest.mark.parametrize("hidden", [0, 1])
def test_devin_typed_resume_at_or_above_the_top_of_the_pane_keeps_the_wait(project, fake, launchers, mark, hidden):
    """``hidden`` 1: output pushed the whole prompt above the visible pane, and only the history shows it."""
    launcher, card = devin_waiting(project, fake, launchers)
    rows = devin_rows(mark, "resume")
    visible = devin_screen(rows[hidden:])
    history = "\n".join(["kankan-pane-capture 80 40 1 2000 2000", "  I still wait for your answer.",
                         *rows[:hidden], visible])
    panes = []
    launcher.tmux.capture_history = lambda pane, lines=2000: panes.append(pane) or history
    launcher.tmux.show(visible)
    run_steps(launcher, 3)
    assert panes and set(panes) == {launcher.pane}
    assert_still_waiting(project, fake, launcher, card)


@pytest.mark.parametrize('mark', ['│', '┃'])
@pytest.mark.parametrize('prompt', ['answer\nresume', 'resume'])
def test_devin_history_failure_defers_resume_decision(project, fake, launchers, mark, prompt):
    from kankan.errors import KankanError, Status

    launcher, card = devin_waiting(project, fake, launchers)
    rows = devin_rows(mark, prompt)
    visible = devin_screen(rows[-1:])
    history = 'kankan-pane-capture 80 40 1 2000 2000\n' + devin_screen(rows)
    calls = []

    def capture(pane, lines=2000):
        calls.append(pane)
        if len(calls) == 1:
            raise KankanError(Status.INTERNAL_ERROR, 'history unavailable')
        return history

    launcher.tmux.capture_history = capture
    launcher.tmux.show(visible)
    run_steps(launcher, 1)
    assert_still_waiting(project, fake, launcher, card)
    assert not events(project, 'resume_not_answer') and not resumed_comments(fake, card)
    assert events(project, 'resume_check_deferred')[-1]['error'] == 'history unavailable'
    run_steps(launcher, 1)
    if prompt == 'resume':
        assert_still_waiting(project, fake, launcher, card)
        assert [e['reason'] for e in events(project, 'resume_not_answer')] == ['resume_prompt']
    else:
        assert_answered(project, fake, launcher, card)
