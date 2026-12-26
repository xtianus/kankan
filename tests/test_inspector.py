"""The Inspector's error entry point (inspector technical §1): the setting, the occurrence the ``Error`` writer opens,
failure-time attribution at the reporting paths and the evidence kept for it."""
import json

import pytest

from kankan import gitutil, inspector, inspectorstate, labels
from kankan.errors import KankanError, Status
from kankan.launcher import Launcher
from tests.agent_helpers import Agents, configure
from tests.helpers import MemoryState, bind_project, write_settings
from tests.launcher_fakes import FakeTmux

TOKEN = "tok-planted-0123456789abcdef"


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


def turn_on(project):
    write_settings(project.main_checkout, {"inspector_enabled": True})


def error_of(project):
    return project.cfg.labels["error"]


def labels_of(fake, card_id):
    return fake.state["cards"][card_id]["idLabels"]


def attribution(**fields):
    values = dict(detail="the agent failed", agent_type="claude-opus55-medium", phase="impl", task_id="t-1",
                  instance="impl-claude-1", screen="last screen\n", screen_source="launcher")
    values.update(fields)
    return inspector.Attribution(**values)


def report(project, card_id, attribution_, state=None, cause="inactivity"):
    labels.set_label(project, card_id, error_of(project), cause, state or MemoryState(), attribution=attribution_)


def journal(project):
    return inspectorstate.load(project.paths)


# ---------------------------------------------------------------------------------------------- the setting

def test_off_by_default_writes_the_label_and_touches_nothing_else(project, fake, monkeypatch):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    reads = []
    real = project.board.card
    monkeypatch.setattr(project.board, "card", lambda *args, **kwargs: reads.append(args) or real(*args, **kwargs))
    report(project, card["id"], attribution())
    assert error_of(project) in labels_of(fake, card["id"])
    assert reads == [] and not inspectorstate.root(project.paths).exists()


def test_setting_is_a_bool_off_by_default(project):
    assert project.settings.get("inspector_enabled") is False
    turn_on(project)
    assert inspector.enabled(project) is True


def test_attribution_is_not_built_while_off(project):
    from kankan import cards
    assert cards.error_attribution(project, "x", instance="impl-claude-1", task={"type": "claude-opus55-medium"}) is None


# ------------------------------------------------------------------------------------------ opening occurrences

def test_error_write_opens_one_occurrence_with_redacted_evidence(project, fake, monkeypatch):
    monkeypatch.setenv("HARNESS_LOGIN_TOKEN", TOKEN)  # a credential value kankan knows is redacted wherever it shows
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    head = gitutil.rev(project.main_checkout, "HEAD")
    screen = f"output\nAuthorization: Bearer {TOKEN}\napi_key={TOKEN}\nmore output\n"
    occ_id = inspector.write_error(
        project, card["id"], "fail",
        attribution(screen=screen, detail=f"failed with {TOKEN}", revision=head, revision_source="checkout"),
        lambda: project.trello.add_label(card["id"], error_of(project)))
    assert occ_id is not None and error_of(project) in labels_of(fake, card["id"])
    found = journal(project)
    occ = found.occurrences[occ_id]
    assert found.active == {card["id"]: occ_id}
    assert occ.state == inspectorstate.QUEUED and occ.agent_type == "claude-opus55-medium" and occ.harness == "claude"
    assert occ.task_id == "t-1" and occ.instance == "impl-claude-1" and occ.phase == "impl"
    assert occ.revision == head and occ.pinned_ref == inspectorstate.pinned_ref(occ_id)
    assert gitutil.rev(project.main_checkout, occ.pinned_ref) == head
    kept = (inspectorstate.occurrence_dir(project.paths, occ_id) / "screen.txt").read_text()
    assert "output" in kept and TOKEN not in kept
    assert TOKEN not in json.dumps(found.to_dict()) and "[redacted]" in occ.detail


def test_a_second_report_while_the_label_is_present_opens_nothing(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], attribution())
    report(project, card["id"], attribution(detail="again"), cause="delivery")
    assert len(journal(project).occurrences) == 1


def test_a_label_added_by_hand_opens_nothing(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    fake.user_label(card["id"], error_of(project))
    report(project, card["id"], attribution())
    assert journal(project).occurrences == {}


def test_hand_removal_then_a_kankan_write_ends_the_old_occurrence_and_opens_a_new_one(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], attribution())
    first = journal(project).active[card["id"]]
    fake.user_label(card["id"], error_of(project), add=False)
    report(project, card["id"], attribution(detail="later"))
    found = journal(project)
    assert found.occurrences[first].state == inspectorstate.CLOSED
    assert found.occurrences[first].ended == "label_removed"
    assert found.active[card["id"]] != first and len(found.occurrences) == 2


def test_clearing_the_label_through_kankan_ends_the_occurrence(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    state = MemoryState()
    report(project, card["id"], attribution(), state, cause="fail")
    assert labels.clear_label(project, card["id"], error_of(project), "fail", state)
    found = journal(project)
    assert found.active == {} and next(iter(found.occurrences.values())).ended == "label_removed"


def test_an_attempt_of_unknown_type_is_recorded_without_an_inspection(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], attribution(agent_type=inspectorstate.UNKNOWN_AGENT))
    occ = next(iter(journal(project).occurrences.values()))
    assert occ.state == inspectorstate.UNATTRIBUTED and occ.harness is None


def test_no_agent_attempt_records_why_there_is_no_screen(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], inspector.no_agent("board move failed"))
    occ = next(iter(journal(project).occurrences.values()))
    assert occ.agent_type is None and occ.screen_file is None and occ.screen_missing


@pytest.mark.parametrize("where", ["normalization", "done", "kankan"])
def test_cards_outside_the_eligible_lists_open_nothing(project, fake, where):
    turn_on(project)
    lists = project.cfg.lists
    list_id = lists.get(where) or lists["kankan"]
    card = fake.add_card(list_id, "Card")
    report(project, card["id"], attribution())
    assert error_of(project) in labels_of(fake, card["id"]) and journal(project).occurrences == {}


def test_a_recorded_fix_card_or_an_in_flight_marker_opens_nothing(project, fake):
    turn_on(project)
    recorded = fake.add_card(project.cfg.lists["impl"], "Fix")
    marked = fake.add_card(project.cfg.lists["impl"], "Fix 2", desc=f"text\n`{inspector.marker('abc123')}`")

    def seed(found):
        found.fix_cards[recorded["id"]] = "occ-1"
        occurrence = found.new_occurrence("source", "fail", "2026-12-19T10:00:00+00:00")
        occurrence.publication = inspectorstate.Publication(marker=inspector.marker("abc123"), list_id="l",
                                                            list_key="analysis")
    inspectorstate.update(project.paths, seed)
    before = len(journal(project).occurrences)
    for card in (recorded, marked):
        report(project, card["id"], attribution())
    assert len(journal(project).occurrences) == before


def test_a_control_card_opens_nothing(project, fake, monkeypatch):
    from kankan import controlcards
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Control")
    monkeypatch.setattr(controlcards, "card_ids", lambda paths: frozenset({card["id"]}))
    report(project, card["id"], attribution())
    assert journal(project).occurrences == {}


def test_a_failing_write_raises_and_records_nothing(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")

    def refused():
        raise KankanError(Status.TRELLO_ERROR, "refused")
    with pytest.raises(KankanError):
        inspector.write_error(project, card["id"], "fail", attribution(), refused)
    assert journal(project).occurrences == {}


def test_a_malformed_journal_never_suppresses_the_error_write(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    inspectorstate.root(project.paths).mkdir(parents=True)
    inspectorstate.path(project.paths).write_text("{not json")
    report(project, card["id"], attribution())
    assert error_of(project) in labels_of(fake, card["id"])
    with pytest.raises(KankanError):
        inspectorstate.load(project.paths)


# ------------------------------------------------------------------------------------- the reporting paths

def test_agent_fail_passes_the_attempt_that_failed(project, fake, agents):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agent = agents.activate(card, "impl")
    agent.ok("fail", "The tests cannot run")
    assert error_of(project) in labels_of(fake, card["id"])
    occ = next(iter(journal(project).occurrences.values()))
    task = agent.state().task
    assert occ.card_id == card["id"] and occ.cause == "fail" and occ.instance == agent.instance
    assert occ.agent_type == task["type"] and occ.task_id == task["id"] and occ.phase == "impl"
    assert occ.revision and occ.revision_source == "checkout" and occ.pinned_ref
    assert "The tests cannot run" in occ.detail and occ.screen_missing  # no pane in the test's process record


def test_agent_ask_opens_nothing(project, fake, agents):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agents.activate(card, "impl").ok("ask", "Which database?")
    assert journal(project).occurrences == {}


def test_agent_fail_with_the_setting_off_leaves_no_trace(project, fake, agents):
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agents.activate(card, "impl").ok("fail", "The tests cannot run")
    assert not inspectorstate.root(project.paths).exists()


def test_launcher_start_failure_passes_its_screen_and_task(project, fake, agents, monkeypatch):
    monkeypatch.setenv("HARNESS_LOGIN_TOKEN", TOKEN)
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agent = agents.activate(card, "impl")
    launcher = Launcher(project, FakeTmux(), agent.instance)
    launcher.lease = agent.lease
    launcher.task = agent.state().task
    launcher.last_screen = f"Starting...\nstuck here {TOKEN}\n"
    launcher.last_screen_task = launcher.task["id"]
    with pytest.raises(KankanError):
        launcher.failed_start("the agent exited before it was ready", screen=True)
    occ = next(iter(journal(project).occurrences.values()))
    assert occ.cause == "startup" and occ.agent_type == launcher.task["type"] and occ.screen_source == "launcher"
    kept = (inspectorstate.occurrence_dir(project.paths, occ.id) / occ.screen_file).read_text()
    assert "stuck here" in kept and TOKEN not in kept


def test_convergence_and_branch_reports_have_no_agent(project, fake):
    from kankan import cards
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    attribution_ = inspector.no_agent("convergence: move failed")
    assert attribution_.agent_type is None and attribution_.harness is None
    report(project, card["id"], attribution_, cause="convergence")
    occ = next(iter(journal(project).occurrences.values()))
    assert occ.cause == "convergence" and occ.agent_type is None
    assert cards.error_attribution is not None


# ------------------------------------------------------------------------------- review 1: capture provenance

def test_launcher_never_passes_a_screen_read_under_another_task(project, fake, agents, monkeypatch):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agent = agents.activate(card, "impl")
    launcher = Launcher(project, FakeTmux(), agent.instance)
    launcher.lease = agent.lease
    launcher.task = agent.state().task
    launcher.last_screen = "screen of the previous card\n"
    launcher.last_screen_task = "an-earlier-task"
    attribution_ = launcher.attribution("startup failed")
    assert attribution_.screen is None and attribution_.screen_source is None and attribution_.screen_missing
    launcher.last_screen_task = launcher.task["id"]
    assert launcher.attribution("startup failed").screen == "screen of the previous card\n"


def test_the_pane_is_read_only_while_the_instance_holds_the_failing_task(project, fake, agents, monkeypatch):
    from kankan import cards, instances
    from kankan.tmux import Tmux
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    agent = agents.activate(card, "impl")
    task = agent.state().task
    instances.write_proc(project, agent.instance, pane="%7")
    monkeypatch.setattr(Tmux, "capture", lambda self, pane: f"pane {pane}\n")
    own = cards.error_attribution(project, "x", instance=agent.instance, task=task)
    assert own.screen == "pane %7\n" and own.screen_source == "pane"
    other = cards.error_attribution(project, "x", instance=agent.instance, task={**task, "id": "not-the-held-task"})
    assert other.screen is None and "no longer belongs" in other.screen_missing
    nobody = cards.error_attribution(project, "x", instance=agent.instance)
    assert nobody.screen is None and "no task" in nobody.screen_missing


def test_a_removal_closes_only_the_occurrence_that_was_open_at_the_removal(project, fake, monkeypatch):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    state = MemoryState()
    report(project, card["id"], attribution(), state, cause="fail")
    first = next(iter(journal(project).occurrences))
    real = project.trello.remove_label

    def remove_then_a_new_failure(card_id, label_id):  # another process reports a fresh failure right after
        real(card_id, label_id)
        report(project, card_id, attribution(task_id="t-2"), MemoryState(), cause="inactivity")
    monkeypatch.setattr(project.trello, "remove_label", remove_then_a_new_failure)
    assert labels.clear_label(project, card["id"], error_of(project), "fail", state)
    found = journal(project)
    second = found.active[card["id"]]
    assert second != first and found.occurrences[second].ended is None
    assert found.occurrences[first].ended == "label_removed"


def test_a_removal_without_an_open_occurrence_leaves_a_newer_one_open(project, fake, monkeypatch):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    state = MemoryState()
    state.record_cause(card["id"], error_of(project), "fail")
    fake.state["cards"][card["id"]]["idLabels"].append(error_of(project))  # a label set before the Inspector ran
    real = project.trello.remove_label

    def remove_then_a_new_failure(card_id, label_id):
        real(card_id, label_id)
        report(project, card_id, attribution(), MemoryState())
    monkeypatch.setattr(project.trello, "remove_label", remove_then_a_new_failure)
    assert labels.clear_label(project, card["id"], error_of(project), "fail", state)
    found = journal(project)
    assert list(found.active) == [card["id"]] and found.occurrences[found.active[card["id"]]].ended is None


def test_an_error_without_an_agent_records_the_integration_revision(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], inspector.no_agent("convergence: move failed"), cause="convergence")
    occ = next(iter(journal(project).occurrences.values()))
    tip = gitutil.rev(project.paths.repo, f"refs/heads/{project.cfg.integration_branch}")
    assert tip and occ.revision == tip and occ.revision_source == "integration" and occ.pinned_ref


def test_an_agent_error_keeps_its_own_checkout_revision(project, fake):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report(project, card["id"], attribution(revision="a" * 40, revision_source="checkout"))
    occ = next(iter(journal(project).occurrences.values()))
    assert occ.revision_source == "checkout" or occ.revision is None  # a pin that fails drops it, never replaces it
    assert occ.revision != gitutil.rev(project.paths.repo, f"refs/heads/{project.cfg.integration_branch}")


def test_an_unreadable_integration_branch_leaves_the_board_evidence_alone(project, fake, monkeypatch):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")

    def broken(*args, **kwargs):
        raise KankanError(Status.INTERNAL_ERROR, "git failed")
    monkeypatch.setattr(gitutil, "rev", broken)
    report(project, card["id"], inspector.no_agent("convergence: move failed"), cause="convergence")
    occ = next(iter(journal(project).occurrences.values()))
    assert error_of(project) in labels_of(fake, card["id"])
    assert occ.revision is None and occ.revision_source is None


def test_redact_values_keeps_lines_that_only_look_like_credentials():
    """Release T§6: known values and terminal controls go, the patterns of ``redact`` do not apply."""
    text = f"\x1b[31mtoken: x\x1b[0m\nvalue {TOKEN} here"
    assert inspector.redact_values(text, [TOKEN]) == "token: x\nvalue [redacted] here"
    assert inspector.redact(text, [TOKEN]) == "token: [redacted]\nvalue [redacted] here"
