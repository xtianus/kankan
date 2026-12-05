"""Status-channel acceptance cases through a real tmux seat and a fake board."""

import pytest

from kankan import auditlog, boardconfig, labels, messages
from kankan.config import atomic_write_json, save_config
from kankan.refstore import card_ref
from kankan.seatstate import load_state, update_state
from tests.conftest import git
from tests.helpers import bind_project
from tests.launcher_helpers import agent_events, agent_inputs, launcher_state, seat_session, start_agent, wait_for

pytestmark = [pytest.mark.tmux, pytest.mark.slow]

SEAT = "codex-1"
DONE = "echo x > f.txt && git add f.txt && git commit -qm work && kankan done --json"
REVIEW = ("kankan sync --json && head=$(git rev-parse HEAD) && kankan verify --tested $head --json && "
          "kankan integrate --tested $head --json && kankan done --json")


@pytest.fixture
def chain(git_repo, fake_trello, monkeypatch, agent_path, tmux_server):
    git(git_repo, "branch", "kankan-agents")
    project = bind_project(git_repo, fake_trello, monkeypatch, integration_branch="kankan-agents",
                           poll_seconds=1, write_quiet_seconds=0)
    status_override(project)
    return project, fake_trello, tmux_server


def status_override(project, **values):
    status = {"settle_seconds": 0.4, "silent_seconds": 0.8, "confirm_seconds": 1.5} | values
    atomic_write_json(project.paths.kankan_dir / "agents.json", {"codex": {"status": status}})


def state(project):
    return load_state(project.paths, SEAT)


def events(project, name, **fields):
    return [record for record in auditlog.read(project.paths) if record["event"] == name
            and record.get("seat") == SEAT and all(record.get(key) == value for key, value in fields.items())]


def delivered(project, fake, card):
    return (fake.card_list(card["id"]) == project.reload_config().seats[SEAT].implemented
            and events(project, "signal_received", kind="done"))


@pytest.mark.parametrize("blip", [False, True])
def test_review_waits_for_restarted_agent_to_be_ready(chain, blip):
    project, fake, tmux = chain
    status_override(project, settle_seconds=2)
    settings = boardconfig.load(project.paths)
    settings.settings["review"] = {"value": {"codex": {"model": "gpt-6.1-sol", "effort": "low"}}, "revision": 1}
    atomic_write_json(project.paths.kankan_dir / "board-settings.json", settings.to_dict())
    card = fake.add_card(project.cfg.backlog, "review waits through startup")
    start_agent(tmux, project, scenario={"steps": [{"shell": DONE}]})
    assert wait_for(lambda: fake.card_list(card["id"]) == project.reload_config().seats["claude-1"].implemented, 40)
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "splash": 3,
                                                                     "startup_blip": blip, "steps": [{"shell": REVIEW}]})
    assert wait_for(lambda: fake.card_list(card["id"]) == project.cfg.done, 55)
    assert wait_for(lambda: len(events(project, "status_period_closed", reason="confirmed")) == 1)
    assert len(events(project, "status_period_closed", reason="ready")) == 2
    assert len(events(project, "agent_restart", effort="low")) == 1
    assert agent_inputs(log) == ["/exit", messages.PROMPT]
    seen = [entry["value"] for entry in events(project, "status_event")]
    expected = ["idle", "working", "idle"] * 2 if blip else ["idle"] * 2
    assert seen[:len(expected)] == expected


@pytest.mark.parametrize("scenario, expected", [
    ({}, "silent"),
    ({"status": True, "status_values": {"idle": "renamed"}}, "unknown"),
    ({"status": True, "splash": 2}, "disabled"),
])
def test_channel_fallback_delivers_using_real_ready_screen(chain, scenario, expected):
    project, fake, tmux = chain
    if expected == "disabled":
        atomic_write_json(project.paths.kankan_dir / "agents.json", {"codex": {"status": None}})
    card = fake.add_card(project.cfg.backlog, "screen fallback")
    _, log = start_agent(tmux, project, agent_type="codex", scenario=scenario | {"steps": [{"shell": DONE}]})
    assert wait_for(lambda: delivered(project, fake, card), 40)
    assert agent_inputs(log) == [messages.PROMPT]
    assert bool(events(project, "status_value_unknown")) == (expected == "unknown")
    assert bool(events(project, "status_channel_silent")) == (expected != "disabled")
    assert not events(project, "status_period_opened", reason="confirmation")
    if expected == "disabled":
        assert not events(project, "status_period_opened")


@pytest.mark.parametrize("drop, step, expected", [
    (True, {"shell": DONE}, 2),
    (False, {"shell": DONE, "silent_work": True, "sleep": 2}, 1),
    (False, {"screen": "ready", "silent_work": True, "shell": "kankan task --json", "sleep": 2}, 1),
])
def test_prompt_retried_only_without_evidence(chain, drop, step, expected):
    project, fake, tmux = chain
    card = fake.add_card(project.cfg.backlog, "write evidence")
    steps = ([{"drop_prompt": True}] if drop else []) + [step]
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "steps": steps})
    assert wait_for(lambda: events(project, "status_period_closed", reason="confirmed"), 30)
    assert len(events(project, "write_unconfirmed")) == int(drop)
    assert agent_inputs(log) == [messages.PROMPT] * expected
    assert project.cfg.label_error not in fake.state["cards"][card["id"]]["idLabels"]
    pane = tmux.pane_of_session(seat_session(project, SEAT))
    assert pane and not tmux.pane_pipe(pane) and state(project).status_period is None


@pytest.mark.parametrize("recover", ["manual", "remove_label", "existing_error", "stop"])
def test_failed_prompt_stays_claimed_and_can_recover(chain, recover):
    project, fake, tmux = chain
    card = fake.add_card(project.cfg.backlog, "dropped prompt")
    failing = [{"drop_prompt": True}] * (4 if recover == "remove_label" else 2)
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "steps": failing + [
        {"shell": DONE, "sleep": 2}]})
    assert wait_for(lambda: events(project, "status_period_opened", reason="confirmation"), 30)
    if recover == "existing_error":
        labels.set_label(project, card["id"], project.cfg.label_error, "inactivity", SEAT)
    assert wait_for(lambda: (state(project).delivery or {}).get("label_set"), 30)
    assert agent_inputs(log) == [messages.PROMPT] * 2
    assert state(project).launcher_state == "idle"
    assert state(project).task["card"] == card["id"]
    assert project.refs.read(card_ref(card["id"])).meta["owner"] == SEAT
    assert any("did not take the task prompt twice" in text for text in fake.card_comments(card["id"]))

    if recover == "remove_label":
        fake.user_label(card["id"], project.cfg.label_error, add=False)
        assert wait_for(lambda: len(events(project, "delivery_failed")) == 2, 20)
        assert wait_for(lambda: (state(project).delivery or {}).get("label_set"))
        assert agent_inputs(log) == [messages.PROMPT] * 4
        assert events(project, "delivery_retry_requested")
    elif recover == "stop":
        update_state(project.paths, SEAT, lambda current: setattr(current, "stop_requested", True))
        assert wait_for(lambda: not tmux.has_session(seat_session(project, SEAT)))
        assert state(project).task["card"] == card["id"]
        assert project.refs.read(card_ref(card["id"])).meta["owner"] == SEAT
        _, resumed = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "steps": [{"shell": DONE}]})
        assert wait_for(lambda: delivered(project, fake, card), 40)
        assert agent_inputs(resumed) == [messages.PROMPT]
    else:
        pane = tmux.pane_of_session(seat_session(project, SEAT))
        tmux.paste(pane, messages.PROMPT)
        assert wait_for(lambda: events(project, "delivery_recovered"))
        assert any(messages.DELIVERY_RECOVERED in text for text in fake.card_comments(card["id"]))
        cause = labels.label_cause(state(project), card["id"], project.cfg.label_error)
        assert cause == ("inactivity" if recover == "existing_error" else None)


def test_trust_window_clear_does_not_stop_the_start(chain):
    """Codex 0.174 states `clear` (read as exited) when its trust window is answered, then idle: the start goes on."""
    project, fake, tmux = chain
    card = fake.add_card(project.cfg.backlog, "first start in an untrusted folder")
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"trust": True, "status": True,
                                                                     "steps": [{"shell": DONE}]})
    assert wait_for(lambda: delivered(project, fake, card), 40)
    assert [entry["status"] for entry in events(project, "status_event")][:3] == ["busy", "exited", "ready"]
    assert events(project, "status_period_closed", reason="ready")
    assert agent_inputs(log) == [messages.PROMPT]


@pytest.mark.parametrize("drop", [False, True])
def test_new_conversation_is_not_confirmed_and_the_prompt_follows(chain, drop):
    """F§9 tests 5 and 9: Codex states nothing reliable after `/new`, so only the prompt is confirmed."""
    project, fake, tmux = chain
    first = fake.add_card(project.cfg.backlog, "first")
    _, log = start_agent(tmux, project, agent_type="codex", scenario={
        "status": True, "drop_new_conversation": drop, "steps": [{"shell": DONE}, {"shell": DONE}],
    })
    assert wait_for(lambda: delivered(project, fake, first), 40)
    second = fake.add_card(project.cfg.backlog, "warm seat")
    assert wait_for(lambda: len(events(project, "signal_received", kind="done")) == 2, 40)
    assert agent_inputs(log) == [messages.PROMPT, "/new", messages.PROMPT]
    assert any(entry["event"] == "new_dialog_answer" for entry in agent_events(log)) != drop
    assert not events(project, "write_unconfirmed") and not events(project, "delivery_failed")
    assert project.cfg.label_error not in fake.state["cards"][second["id"]]["idLabels"]


def test_stop_while_awaiting_prompt_keeps_task_and_claim(chain):
    project, fake, tmux = chain
    status_override(project, confirm_seconds=8)
    card = fake.add_card(project.cfg.backlog, "stop while paste pending")
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "steps": [{"drop_prompt": True}]})
    assert wait_for(lambda: any(entry["event"] == "prompt_dropped" for entry in agent_events(log)), 30)
    update_state(project.paths, SEAT, lambda current: setattr(current, "stop_requested", True))
    assert wait_for(lambda: launcher_state(project, SEAT) == "working")
    assert state(project).task["card"] == card["id"]
    assert project.refs.read(card_ref(card["id"])).meta["owner"] == SEAT
    assert not events(project, "stop_yield")
    assert agent_inputs(log) == [messages.PROMPT]


def test_hold_before_retry_is_seen_even_when_regular_poll_is_not_due(chain, monkeypatch):
    project, fake, tmux = chain
    monkeypatch.setenv("KANKAN_TEST_READS", "1")
    project.cfg.poll_seconds = 60
    save_config(project.paths, project.cfg)
    status_override(project, confirm_seconds=4)
    card = fake.add_card(project.cfg.backlog, "hold between confirmation attempts")
    _, log = start_agent(tmux, project, agent_type="codex", scenario={"status": True, "steps": [{"drop_prompt": True}]})
    assert wait_for(lambda: any(entry["event"] == "prompt_dropped" for entry in agent_events(log)), 30)

    def ran_post_paste_poll():
        records = [entry["event"] for entry in auditlog.read(project.paths) if entry.get("seat") == SEAT]
        return "pane_write" in records and "poll_done" in records[records.index("pane_write") + 1:]

    assert wait_for(ran_post_paste_poll)
    fake.user_label(card["id"], project.cfg.label_hold)
    assert wait_for(lambda: events(project, "suspend_requested", reason="hold"), 15)
    assert agent_inputs(log).count(messages.PROMPT) == 1
    assert not events(project, "stop_yield")
