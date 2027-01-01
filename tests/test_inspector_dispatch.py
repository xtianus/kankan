"""The dispatcher's Inspector step (inspector technical §2–§4): candidate tiers, at most one run, the run's outcomes,
waits, the setting turned off, the end of occurrences and the status entries. The worker is replaced by a fake."""
import json
from datetime import datetime

import pytest

from kankan import boardconfig, boardsettings, clock, diag, inspector, inspector_dispatch, inspector_publish, \
    inspector_run, inspectorstate, labels, messages, model_catalog, usage, workflow
from kankan import globalcommands
from kankan.config import atomic_write_json
from kankan.adapters import load_adapter
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.model_catalog import parse_type
from tests.agent_helpers import configure
from tests.helpers import MemoryState, NoTmux, bind_project, enable_devin, write_settings

ACTIONABLE = dict(verdict="actionable", title="Fix it", symptom="s", cause="c", evidence="e", prompt="p",
                  verification="v", responsible=None)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    monkeypatch.setattr(inspector_publish, "_HISTORY_CHECKED", set())
    monkeypatch.setattr(inspector_publish, "_RETRY_AT", {})
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


def agent_type(name):
    harness = name.split("-", 1)[0]
    return parse_type(name, {harness: load_adapter(None, harness)})


CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61terra-medium"
SONNET = "claude-sonnet5-medium"
REAL_LIGHT_CONTEXT = inspector_dispatch.light_context


def usable(harness):
    """Every harness has an Inspector profile."""
    return None


def context(project, **facts):
    return workflow.Context(project=project, snapshot=None, records={}, **facts)


def waiting(*reasons):
    return messages.INSPECTOR_NO_CANDIDATE.format(reasons="; ".join(reasons))


class Worker:
    """The worker's API as the step uses it: each launch runs ``outcome`` (status, result)."""

    def __init__(self, project, monkeypatch):
        self.project = project
        self.outcomes = []
        self.launched = []
        self.stopped = []
        monkeypatch.setattr(inspector_run, "unavailable_reason", lambda adapter: None)
        monkeypatch.setattr(inspector_run, "launch", self.launch)
        monkeypatch.setattr(inspector_run, "stop", lambda project, occ_id: self.stopped.append(occ_id))
        monkeypatch.setattr(inspector_run, "poll", self.poll)
        real_prepare = inspector_run.prepare
        monkeypatch.setattr(inspector_run, "prepare",
                            lambda project, occ_id, attempt, brief: self.prepare(real_prepare, project, occ_id,
                                                                                 attempt, brief))
        self.briefs = []

    def prepare(self, real, project, occ_id, attempt, brief):
        self.briefs.append(brief)
        return real(project, occ_id, attempt, brief)

    def launch(self, project, occ_id, attempt_id):
        self.launched.append((occ_id, attempt_id))
        folder = inspector_run.attempt_dir(project.paths, occ_id, attempt_id)
        (folder / "launch.json").write_text("{}")
        status, result = self.outcomes.pop(0)
        (folder / "transcript.txt").write_text("inspector run\n")
        if result is not None:
            (folder / "result.json").write_text(json.dumps(result))

        def finish(journal):
            attempt = journal.occurrences[occ_id].attempt
            attempt.status = "blocked" if status == "signed_out" else status
            attempt.blocked = {"blocked": "usage_limit", "signed_out": "logout"}.get(status)
        inspectorstate.update(project.paths, finish)

    def poll(self, project, occ_id):
        occ = inspectorstate.load(project.paths).occurrences[occ_id]
        return occ.attempt.status


@pytest.fixture
def worker(project, monkeypatch):
    return Worker(project, monkeypatch)


@pytest.fixture
def candidates(project, monkeypatch):
    """The tiers: Analysis has claude and codex unless a test changes ``tiers``."""
    tiers = {"analysis": [CLAUDE, CODEX], "impl": [], "review": [], "integration": [], "teamreview": [],
             "partners": []}
    monkeypatch.setattr(boardsettings, "phase_types",
                        lambda project, phase, seen=None: [agent_type(n) for n in tiers[phase]])
    monkeypatch.setattr(boardsettings, "teammates",
                        lambda project, seen=None: [agent_type(n) for n in tiers["teamreview"]])
    monkeypatch.setattr(boardsettings, "partners",
                        lambda project, seen=None: [agent_type(n) for n in tiers["partners"]])
    monkeypatch.setattr(inspector_dispatch, "light_context",
                        lambda project, snapshot, records, seen=None: workflow.Context(project=project,
                                                                                       snapshot=snapshot, records={}))
    return tiers


def turn_on(project):
    write_settings(project.main_checkout, {"inspector_enabled": True})


def fail_card(project, fake, agent=CLAUDE, list_key="impl"):
    """A card whose agent failed: `Error` written with its attribution, opening an occurrence."""
    card = fake.add_card(project.cfg.lists[list_key], "Task")
    labels.set_label(project, card["id"], project.cfg.labels["error"], "inactivity", MemoryState(),
                     attribution=inspector.Attribution(detail="no signal", agent_type=agent, phase=list_key,
                                                       task_id="t1", screen="the screen\n",
                                                       screen_source="launcher"))
    return card["id"]


def step(project):
    inspector_dispatch.step(project, project.board.snapshot(LIVE), {})


def only(project):
    [occ] = inspectorstate.load(project.paths).occurrences.values()
    return occ


def set_wait(project, wait):
    def apply(journal):
        [occ] = journal.occurrences.values()
        occ.wait = wait
    inspectorstate.update(project.paths, apply)


def comments_on(fake, card_id, needle):
    return [c for c in fake.state["comments"].values()
            if c["data"]["card"]["id"] == card_id and needle in c["data"]["text"]]


# ------------------------------------------------------------------------------------------ candidates

def test_another_harness_comes_first_and_ties_go_by_name(project, candidates, worker):
    chosen, _ = inspector_dispatch.choose(project, context(project), "claude", usable)
    assert chosen.agent_type.name == CODEX and chosen.settings_key == "analysis"
    chosen, _ = inspector_dispatch.choose(project, context(project), None, usable)
    assert chosen.agent_type.name == CLAUDE


def test_another_harness_in_a_later_tier_comes_before_the_failed_one(project, candidates, worker):
    """inspector-selection F§3 test 1."""
    candidates["analysis"] = [CODEX]
    candidates["impl"] = [SONNET, CLAUDE]
    candidates["review"] = ["claude-sonnet5-high"]
    chosen, _ = inspector_dispatch.choose(project, context(project), "codex", usable)
    assert (chosen.agent_type.name, chosen.settings_key) == (CLAUDE, "impl")
    unchecked = context(project, check=lambda t: "needed" if t.name in (CLAUDE, SONNET) else "ok")
    chosen, _ = inspector_dispatch.choose(project, unchecked, "codex", usable)
    assert (chosen.agent_type.name, chosen.settings_key) == ("claude-sonnet5-high", "review")


def test_tiers_fall_back_to_implementation_then_any_type_then_the_failed_harness(project, candidates, worker):
    ctx = context(project)
    candidates["analysis"] = [CLAUDE]
    candidates["impl"] = [CODEX]
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", usable)
    assert chosen.settings_key == "impl"
    candidates["impl"] = []
    candidates["partners"] = [CODEX]
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", usable)
    assert chosen.settings_key == "partners"
    candidates["partners"] = []
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", usable)
    assert (chosen.agent_type.name, chosen.settings_key) == (CLAUDE, "analysis")
    candidates["impl"] = [SONNET, CLAUDE]  # the failed harness ranks by tier, then by name
    candidates["analysis"] = []
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", usable)
    assert (chosen.agent_type.name, chosen.settings_key) == (CLAUDE, "impl")


def test_unavailable_candidates_are_skipped_with_their_reason(project, candidates, worker):
    chosen, reason = inspector_dispatch.choose(project, context(project, logged_out={"claude", "codex"}), "claude",
                                               usable)
    assert chosen is None and "claude logged out" in reason and "codex logged out" in reason
    chosen, reason = inspector_dispatch.choose(project, context(project), "claude",
                                               lambda harness: f"{harness} has no profile")
    assert chosen is None and "claude has no profile" in reason and "codex has no profile" in reason


def test_every_cause_of_a_candidate_is_reported_once(project, candidates, worker):
    candidates["analysis"] = [CODEX]
    candidates["impl"] = [CODEX]
    stalled = workflow.InstanceView(name="impl-codex-1", phase="impl", harness="codex", type=CODEX, liveness="alive",
                                    launcher_state="limited")
    ctx = context(project, paused={"codex": None}, logged_out={"codex"}, instances=[stalled],
                  check=lambda t: "needed", cost_refused=lambda key, t: key == "analysis")
    chosen, reason = inspector_dispatch.choose(project, ctx, None, usable, {"codex": {"usage_limit"}})
    assert chosen is None
    for expected in ("codex blocked during the last inspection run (usage limit)", "codex paused",
                     "codex logged out", "codex usage limit (impl-codex-1)", f"{CODEX} model not verified",
                     f"{CODEX} refused for its cost on Analysis Agents"):
        assert reason.count(expected) == 1, expected
    assert "on Implementation Agents" not in reason


def test_a_cost_refusal_on_one_card_leaves_the_type_eligible_on_another(project, candidates, worker):
    candidates["analysis"] = [CODEX]
    candidates["impl"] = [CODEX]
    ctx = context(project, cost_refused=lambda key, t: key == "analysis")
    chosen, _ = inspector_dispatch.choose(project, ctx, None, usable)
    assert chosen.settings_key == "impl"


@pytest.mark.parametrize("status, facts, expected", [
    ("limit", {}, "codex usage limit"),
    ("limit", {"check_limits": {"codex": "Codex usage limit"}}, "Codex usage limit"),
    ("logged_out", {}, "codex logged out"),
    ("logged_out", {"logged_out": {"codex"}}, "codex logged out")])
def test_a_check_that_met_a_limit_or_a_logout_is_described_by_its_cause(project, candidates, worker, status, facts,
                                                                       expected):
    candidates["analysis"] = [CODEX]
    chosen, reason = inspector_dispatch.choose(project, context(project, check=lambda t: status, **facts), None, usable)
    assert chosen is None and reason.count(expected) == 1
    assert "not verified" not in reason and reason.lower().count(expected.lower()) == 1


# ---------------------------------------------------------------------------------------------- the run

def test_an_actionable_run_publishes_one_linked_fix_card(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("done", ACTIONABLE))
    step(project)
    assert worker.launched and only(project).attempt.agent_type == CODEX
    assert "the screen" in worker.briefs[0] and "no signal" in worker.briefs[0]
    step(project)
    occ = only(project) if inspectorstate.load(project.paths).occurrences else None
    fixes = [c for c in fake.state["cards"].values() if inspector.MARKER_PREFIX in (c.get("desc") or "")]
    assert len(fixes) == 1 and fixes[0]["idList"] == project.cfg.lists["analysis"]
    assert len(comments_on(fake, source, "prepared a fix card")) == 1
    assert occ is None or occ.state == inspectorstate.PUBLISHED
    step(project)
    assert len(worker.launched) == 1  # nothing more for this occurrence


def test_one_run_at_a_time_and_the_others_wait(project, fake, candidates, worker):
    turn_on(project)
    fail_card(project, fake)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    waits = sorted((o.state, o.wait) for o in inspectorstate.load(project.paths).occurrences.values())
    assert waits == [("queued", inspector_dispatch.WAIT_RUNNING), ("running", None)]


def test_one_unexpected_exit_is_retried_then_the_second_fails(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes += [("exited", None), ("exited", None)]
    step(project)
    step(project)  # the exit is seen: queued again, retry spent, launched again
    step(project)
    assert len(worker.launched) == 2
    occ = only(project)
    assert occ.state == inspectorstate.FAILED
    assert len(comments_on(fake, source, "kankan: inspection failed")) == 1


def test_a_usage_limit_requeues_without_spending_the_retry(project, fake, candidates, worker):
    candidates["analysis"] = [CODEX]
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes += [("blocked", None), ("running", None)]
    step(project)
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.QUEUED and not occ.retried
    assert "codex blocked during the last inspection run (usage limit)" in occ.wait
    assert "claude has no agent type configured" in occ.wait  # the whole explanation, also while it backs off
    assert len(worker.launched) == 1
    inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ.id], "blocks", {}))
    step(project)
    assert len(worker.launched) == 2


def test_an_inconclusive_run_comments_and_creates_no_card(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("done", {"verdict": "inconclusive", "checked": "logs", "missing": "trace"}))
    step(project)
    step(project)
    assert len(comments_on(fake, source, "kankan: inspection inconclusive")) == 1
    assert not [c for c in fake.state["cards"].values() if inspector.MARKER_PREFIX in (c.get("desc") or "")]


def test_an_unknown_failed_harness_gets_one_comment_and_no_run(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake, agent=inspectorstate.UNKNOWN_AGENT)
    step(project)
    step(project)
    assert worker.launched == []
    assert len(comments_on(fake, source, "kankan: inspection could not run")) == 1


# ------------------------------------------------------------------------------------------------ waits

def test_hold_and_a_closed_destination_explain_the_wait(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    fake.state["cards"][source]["idLabels"].append(project.cfg.labels["hold"])
    step(project)
    assert only(project).wait == inspector_dispatch.WAIT_HOLD and worker.launched == []
    fake.state["cards"][source]["idLabels"].remove(project.cfg.labels["hold"])
    fake.state["lists"][project.cfg.lists["analysis"]]["closed"] = True
    step(project)
    assert only(project).wait == inspector_dispatch.WAIT_DESTINATION.format(name="analysis")


def test_removing_error_closes_the_inspection_and_stops_its_run(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    fake.state["cards"][source]["idLabels"].remove(project.cfg.labels["error"])
    step(project)
    assert worker.stopped and inspectorstate.load(project.paths).active == {}


def test_moving_the_source_out_of_the_eligible_lists_closes_it(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    fake.user_move(source, project.cfg.lists["done"])
    step(project)
    journal = inspectorstate.load(project.paths)
    assert journal.active == {}
    assert all(o.state == inspectorstate.CLOSED for o in journal.occurrences.values())


# -------------------------------------------------------------------------------------- the setting off

def test_off_without_journal_does_nothing(project, fake, candidates, worker):
    step(project)
    assert not inspectorstate.root(project.paths).exists()


def test_turned_off_keeps_queued_inspections_waiting(project, fake, candidates, worker):
    turn_on(project)
    fail_card(project, fake)
    write_settings(project.main_checkout, {"inspector_enabled": False})
    step(project)
    assert only(project).wait == inspector_dispatch.WAIT_DISABLED and worker.launched == []
    turn_on(project)
    worker.outcomes.append(("running", None))
    step(project)
    assert worker.launched


def test_turned_off_still_finishes_an_existing_fix_card(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("done", ACTIONABLE))
    step(project)
    real = inspector_publish._link
    monkeypatch.setattr(inspector_publish, "_link", lambda *args: "held back")  # the link waits
    step(project)
    write_settings(project.main_checkout, {"inspector_enabled": False})
    monkeypatch.setattr(inspector_publish, "_link", real)
    step(project)
    assert len(comments_on(fake, source, "prepared a fix card")) == 1


# ------------------------------------------------------------------------------------------------ status

def test_status_lists_waiting_inspections(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    fake.state["cards"][source]["idLabels"].append(project.cfg.labels["hold"])
    step(project)
    entries = inspector_dispatch.status_entries(project)
    assert [(e["card"], e["state"], e["wait"]) for e in entries] == [(source, "queued", inspector_dispatch.WAIT_HOLD)]
    lines = diag.inspector_lines([dict(entries[0], short="abc")])
    assert lines == [f"  abc  queued, waiting: {inspector_dispatch.WAIT_HOLD}"]


def test_status_without_journal_has_no_inspector_entries(project):
    assert inspector_dispatch.status_entries(project) == []


def test_status_shows_unconfirmed_cleanup_even_on_a_terminal_record(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)

    def terminal(journal):
        occ = next(iter(journal.occurrences.values()))
        occ.state = inspectorstate.FAILED
        occ.outcome_posted = True
        occ.wait = inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED
    inspectorstate.update(project.paths, terminal)
    entries = inspector_dispatch.status_entries(project)
    assert [(e["card"], e["state"], e["wait"]) for e in entries] == [
        (source, inspectorstate.FAILED, inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED)]


def test_a_created_fix_card_survives_the_recovery_of_its_source(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("done", ACTIONABLE))
    step(project)
    real = inspector_publish._link
    monkeypatch.setattr(inspector_publish, "_link", lambda *args: "held back")
    step(project)  # the card exists, its link waits
    labels.clear_label(project, source, project.cfg.labels["error"], None, None)  # recovery removes `Error`
    monkeypatch.setattr(inspector_publish, "_link", real)
    step(project)
    fixes = [c for c in fake.state["cards"].values() if inspector.MARKER_PREFIX in (c.get("desc") or "")]
    assert len(fixes) == 1 and not fixes[0]["closed"]
    assert len(comments_on(fake, source, "prepared a fix card")) == 1


def test_a_harness_blocked_during_the_run_lets_another_one_inspect(project, fake, candidates, worker):
    turn_on(project)
    fail_card(project, fake, agent=None)  # no failed harness: claude comes first by name
    worker.outcomes += [("blocked", None), ("running", None)]
    step(project)
    step(project)  # claude met a usage limit: codex starts at once, the retry unspent
    occ = only(project)
    assert occ.attempt.harness == "codex" and not occ.retried and len(worker.launched) == 2


def _stopped(project, occ_id, suspended=True, **fields):
    """What `kankan stop` leaves: the attempt reserved again and suspended, without its launch record."""
    def apply(journal):
        attempt = journal.occurrences[occ_id].attempt
        attempt.status = "reserved"
        attempt.suspended = suspended
        for name, value in fields.items():
            setattr(attempt, name, value)
        folder = inspector_run.attempt_dir(project.paths, occ_id, attempt.id)
        (folder / "launch.json").unlink(missing_ok=True)
    inspectorstate.update(project.paths, apply)


def test_a_run_stopped_past_its_deadline_starts_again_with_a_fresh_one(project, fake, candidates, worker):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    occ = only(project)
    _stopped(project, occ.id, deadline=0)  # the project stayed stopped longer than the run's time
    step(project)
    occ = only(project)
    assert len(worker.launched) == 2 and occ.state == inspectorstate.RUNNING
    assert occ.attempt.deadline > 0 and not occ.retried


def test_a_stopped_run_whose_source_went_on_hold_waits_in_the_queue(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    _stopped(project, only(project).id)
    fake.state["cards"][source]["idLabels"].append(project.cfg.labels["hold"])
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.QUEUED and occ.wait == inspector_dispatch.WAIT_HOLD
    assert len(worker.launched) == 1


def test_turned_off_posts_no_outcome_until_turned_on(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)

    def failed(journal):
        occ = next(iter(journal.occurrences.values()))
        occ.state, occ.outcome_reason = inspectorstate.FAILED, "the Inspector did not finish in time"
    inspectorstate.update(project.paths, failed)
    write_settings(project.main_checkout, {"inspector_enabled": False})
    step(project)
    assert comments_on(fake, source, "kankan: inspection failed") == []
    turn_on(project)
    step(project)
    assert len(comments_on(fake, source, "kankan: inspection failed")) == 1


def test_credential_file_values_are_redacted_from_captures(project, tmp_path, monkeypatch):
    home = tmp_path / "codex-home"
    home.mkdir()
    (home / "auth.json").write_text(json.dumps({"tokens": {"access_token": "plantedAccess0123"}}))

    class Adapter:
        model_check_home = {"env": "CODEX_HOME", "from": str(home), "files": ["auth.json"]}
        inspector_home = None
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"codex": Adapter()})
    text = inspector.redact("bare plantedAccess0123 on screen", inspector.known_secrets(project))
    assert "plantedAccess0123" not in text


# ------------------------------------------------------------------- review 1: the end of a running inspection

def test_recovery_removing_error_during_a_run_stops_the_worker_before_any_new_run(project, fake, candidates, worker,
                                                                                   monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    running = only(project)
    events = []
    monkeypatch.setattr(inspector_run, "stop", lambda project, occ_id: events.append(("stop", occ_id)))
    monkeypatch.setattr(inspector_run, "cleanup", lambda paths, occ_id: events.append(("cleanup", occ_id)))
    real_launch = worker.launch
    monkeypatch.setattr(inspector_run, "launch",
                        lambda project, occ_id, attempt_id: (events.append(("launch", occ_id)),
                                                             real_launch(project, occ_id, attempt_id)))
    other = fail_card(project, fake)  # queued behind the running inspection
    worker.outcomes.append(("running", None))
    labels.clear_label(project, source, project.cfg.labels["error"], None, None)  # the existing recovery path
    journal = inspectorstate.load(project.paths)
    assert journal.occurrences[running.id].state == inspectorstate.RUNNING  # the worker may be alive
    assert journal.occurrences[running.id].ended == "label_removed" and source not in journal.active
    step(project)
    assert events[0] == ("stop", running.id)
    assert ("cleanup", running.id) not in events[:events.index(("stop", running.id))]
    assert [name for name, occ_id in events if name == "launch" and occ_id != running.id]
    assert inspectorstate.load(project.paths).occurrences[running.id].state in (inspectorstate.CLOSED, "closed") \
        or running.id not in inspectorstate.load(project.paths).occurrences
    assert other in inspectorstate.load(project.paths).active


def test_a_failing_stop_keeps_the_occurrence_running_and_blocks_a_new_run(project, fake, candidates, worker,
                                                                          monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    fail_card(project, fake)
    labels.clear_label(project, source, project.cfg.labels["error"], None, None)

    def refuse(project, occ_id):
        raise OSError("cannot signal the worker")
    monkeypatch.setattr(inspector_run, "stop", refuse)
    step(project)
    assert len(worker.launched) == 1
    assert [o.state for o in inspectorstate.load(project.paths).ordered()][0] == inspectorstate.RUNNING


def test_ended_running_occurrence_is_reaped_while_the_setting_is_off(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    write_settings(project.main_checkout, {"inspector_enabled": False})
    labels.clear_label(project, source, project.cfg.labels["error"], None, None)
    step(project)
    assert worker.stopped


# ---------------------------------------------------------------- review 1: a preparation that keeps failing

def test_a_failing_preparation_spends_the_retry_then_fails(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)

    def broken(project, occ_id, attempt, brief):
        raise OSError("no space left on device")
    monkeypatch.setattr(inspector_run, "prepare", broken)
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.QUEUED and occ.retried and occ.attempt is None
    assert "could not be prepared" in occ.wait and worker.launched == []
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.FAILED and "could not be prepared" in occ.outcome_reason
    assert len(comments_on(fake, source, "kankan: inspection failed")) == 1
    step(project)
    assert worker.launched == []


def test_a_suspended_attempt_that_cannot_be_prepared_is_bounded_too(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    occ = only(project)
    _stopped(project, occ.id)
    (inspector_run.attempt_dir(project.paths, occ.id, occ.attempt.id) / "prompt.txt").unlink(missing_ok=True)

    def broken(project, occ_id, attempt, brief):
        raise OSError("disk failure")
    monkeypatch.setattr(inspector_run, "prepare", broken)
    step(project)
    assert only(project).state == inspectorstate.QUEUED and only(project).retried
    step(project)
    assert only(project).state == inspectorstate.FAILED


def test_an_unexplained_missing_launch_is_an_exit_not_a_fresh_deadline(project, fake, candidates, worker,
                                                                      monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    occ = only(project)
    deadline = occ.attempt.deadline
    _stopped(project, occ.id, suspended=False, deadline=deadline)  # a crash between the reservation and the launch
    first = occ.attempt.id
    monkeypatch.setattr(inspector_run, "poll", lambda project, occ_id: "exited")
    step(project)
    occ = only(project)
    assert occ.retried  # the retry is spent by the unexpected exit
    assert (occ.attempt is None or occ.attempt.id != first) and (first not in [a for _, a in worker.launched[1:]])
    _stopped(project, occ.id, suspended=False)
    step(project)
    assert only(project).state == inspectorstate.FAILED
    assert len(comments_on(fake, source, "kankan: inspection failed")) == 1


def test_stop_runs_marks_the_attempt_suspended_and_the_next_cycle_relaunches_it(project, fake, candidates, worker,
                                                                                monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    occ = only(project)

    def real_like_stop(project, occ_id):  # what `inspector_run.stop` leaves
        _stopped(project, occ_id, suspended=False)
    monkeypatch.setattr(inspector_run, "stop", real_like_stop)
    set_wait(project, inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED)  # left by an earlier unconfirmed stop
    assert inspector_dispatch.stop_runs(project) == [occ.id]
    assert only(project).attempt.suspended and only(project).wait is None
    step(project)
    assert len(worker.launched) == 2 and not only(project).attempt.suspended and not only(project).retried


def test_suspension_recovers_if_stop_left_its_launch_record(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    occ = only(project)
    first = occ.attempt.id

    def suspend(journal):
        attempt = journal.occurrences[occ.id].attempt
        attempt.status = "reserved"
        attempt.suspended = True
    inspectorstate.update(project.paths, suspend)
    monkeypatch.setattr(inspector_run, "stop", _stopped)

    step(project)
    assert [attempt_id for _, attempt_id in worker.launched] == [first, first]
    assert not only(project).attempt.suspended
    assert not only(project).retried


def test_unconfirmed_cleanup_is_not_suspended_and_is_visible_in_status(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    occ = only(project)
    folder = inspector_run.attempt_dir(project.paths, occ.id, occ.attempt.id)

    def unconfirmed(project, occ_id):
        raise OSError(inspector_run.CLEANUP_WAIT)
    monkeypatch.setattr(inspector_run, "stop", unconfirmed)
    with pytest.raises(OSError, match="Inspector process cleanup could not be confirmed"):
        inspector_dispatch.stop_runs(project)
    occ = only(project)
    assert not occ.attempt.suspended and occ.wait == inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED
    assert (folder / "launch.json").exists()
    assert inspector_dispatch.status_entries(project)[0]["wait"] == inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED


def test_kankan_stop_reports_unconfirmed_cleanup(project, fake, candidates, worker, monkeypatch):
    from kankan import stopall
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)

    def unconfirmed(project, occ_id):
        raise OSError(inspector_run.CLEANUP_WAIT)
    monkeypatch.setattr(inspector_run, "stop", unconfirmed)
    with pytest.raises(KankanError) as caught:
        stopall.stop_all(project, confirm=lambda text: True, say=lambda text: None, tmux=NoTmux())
    assert inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED in str(caught.value)


def test_unconfirmed_cleanup_keeps_an_ended_occurrence_and_its_artifacts(project, fake, candidates, worker,
                                                                         monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    occ = only(project)
    folder = inspector_run.attempt_dir(project.paths, occ.id, occ.attempt.id)
    labels.clear_label(project, source, project.cfg.labels["error"], None, None)

    def unconfirmed(project, occ_id):
        raise OSError(inspector_run.CLEANUP_WAIT)
    monkeypatch.setattr(inspector_run, "stop", unconfirmed)
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.RUNNING and occ.ended == "label_removed"
    assert occ.wait == inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED and folder.exists()


def test_destroy_stop_propagates_unconfirmed_cleanup_without_removing_the_attempt(project, fake, candidates, worker,
                                                                                 monkeypatch):
    from kankan import destroy
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    occ = only(project)
    folder = inspector_run.attempt_dir(project.paths, occ.id, occ.attempt.id)

    def unconfirmed(paths, occ_id):
        raise OSError(inspector_run.CLEANUP_WAIT)
    monkeypatch.setattr(inspector_run, "stop_paths", unconfirmed)
    with pytest.raises(OSError, match="Inspector process cleanup could not be confirmed"):
        destroy._stop_inspectors(project.paths)
    assert only(project).wait == inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED
    assert inspectorstate.exists(project.paths) and folder.exists()


# --------------------------------------------------------------------- review 1: status and the record's files

def test_a_reconciliation_reason_is_not_replaced_by_the_generic_wait(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)

    def uncertain(journal):
        occ = next(iter(journal.occurrences.values()))
        occ.state = inspectorstate.PUBLISHING
        occ.publication = inspectorstate.Publication(marker="mk", list_id=project.cfg.lists["analysis"],
                                                     list_key="analysis", create=inspectorstate.CREATE_UNCERTAIN,
                                                     sending_at="2026-12-19T10:00:00")
    inspectorstate.update(project.paths, uncertain)
    detail = "the fix card creation is unresolved (marker mk in list analysis): no card carries it"

    def reconcile(project, occ_id):
        inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ_id], "wait", detail))
        return inspectorstate.CREATE_UNCERTAIN
    monkeypatch.setattr(inspector_publish, "reconcile", reconcile)
    step(project)
    assert only(project).wait == detail
    monkeypatch.setattr(inspector_publish, "reconcile", lambda project, occ_id: (
        inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ_id], "wait", None)),
        inspectorstate.CREATE_UNCERTAIN)[1])
    step(project)
    assert only(project).wait == inspector_dispatch.WAIT_UNCERTAIN


def _settle(project, fake, **publication):
    """An inspected card whose publication ended: a fix card that exists, released, with ``publication`` set."""
    source = fail_card(project, fake)
    fix = fake.add_card(project.cfg.lists["analysis"], "Fix")
    folder = inspectorstate.occurrence_dir(project.paths, only(project).id)
    (folder / "attempt").mkdir(parents=True, exist_ok=True)
    (folder / "attempt" / "snapshot.txt").write_text("evidence")

    def apply(journal):
        occ = next(iter(journal.occurrences.values()))
        occ.state = inspectorstate.PUBLISHED
        occ.publication = inspectorstate.Publication(
            marker="mk", list_id=project.cfg.lists["analysis"], list_key="analysis",
            create=inspectorstate.CREATE_CREATED, card_id=fix["id"], released=True, **publication)
        journal.fix_cards[fix["id"]] = occ.id
    inspectorstate.update(project.paths, apply)
    return source, folder


def test_a_failed_link_stays_in_status_but_its_files_go(project, fake, candidates, worker):
    turn_on(project)
    _, folder = _settle(project, fake, link_failed="the source card was deleted")
    inspectorstate.update(project.paths, lambda j: j.active.clear())
    step(project)
    assert not folder.exists()
    assert only(project).cleaned
    entries = inspector_dispatch.status_entries(project)
    assert [e["link_failed"] for e in entries] == ["the source card was deleted"]
    step(project)
    assert len(inspector_dispatch.status_entries(project)) == 1


def test_a_terminal_inspection_with_its_error_still_active_loses_its_files_but_keeps_its_identity(project, fake,
                                                                                                 candidates, worker):
    turn_on(project)
    source, folder = _settle(project, fake, link_posted=True)
    step(project)
    assert not folder.exists()
    journal = inspectorstate.load(project.paths)
    assert journal.active.get(source) == only(project).id and only(project).cleaned  # no second inspection
    step(project)
    assert worker.launched == []


def test_files_that_cannot_be_removed_are_tried_again(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    _, folder = _settle(project, fake, link_posted=True)
    inspectorstate.update(project.paths, lambda j: j.active.clear())
    real = inspector_run.cleanup
    monkeypatch.setattr(inspector_run, "cleanup", lambda paths, occ_id: (_ for _ in ()).throw(OSError("busy")))
    step(project)
    assert folder.exists() and not only(project).cleaned
    monkeypatch.setattr(inspector_run, "cleanup", real)
    step(project)
    assert not folder.exists() and not inspectorstate.load(project.paths).occurrences


def test_closed_released_fix_is_settled_without_link():
    pub = inspectorstate.Publication(marker="marker", list_id="list", list_key="analysis",
                                     card_id="fix", released=True)
    occ = inspectorstate.Occurrence(id="id", card_id="source", cause="error", at="now", seq=1,
                                    state=inspectorstate.CLOSED, publication=pub)
    assert inspector_dispatch._settled(occ)
    pub.released = False
    assert not inspector_dispatch._settled(occ)


def test_stop_finds_a_running_inspector_worker_after_a_dispatcher_crash(project, fake):
    """A registered worker outlives a crashed dispatcher: ``kankan stop`` must not find nothing to stop (team review)."""
    from kankan import stopall
    turn_on(project)
    fail_card(project, fake)
    occ = only(project)
    assert stopall._inspector_runs(project) == []

    def running(journal):
        current = journal.occurrences[occ.id]
        current.state = inspectorstate.RUNNING
        current.attempt = inspectorstate.Attempt(id="a1", agent_type=CODEX, harness="codex", model="m", effort="e",
                                                 settings_key="analysis", deadline=0.0, reserved_at="", status="running")
    inspectorstate.update(project.paths, running)
    assert stopall._inspector_runs(project) == [occ.id]
    assert not stopall.Inventory(liveness={}, sessions=[], dispatcher=False, unit=False, inspector=[occ.id]).nothing_to_stop()


# ------------------------------------------------------------- a stale snapshot never ends an occurrence

def test_a_snapshot_read_before_the_error_was_written_does_not_end_the_new_occurrence(project, fake, candidates,
                                                                                    worker):
    turn_on(project)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    stale = project.board.snapshot(LIVE)  # read while the card has no Error
    labels.set_label(project, card["id"], project.cfg.labels["error"], "inactivity", MemoryState(),
                     attribution=inspector.Attribution(detail="no signal", agent_type=CLAUDE, phase="impl",
                                                       task_id="t1", screen="the screen\n", screen_source="launcher"))
    occurrence = only(project)
    inspector_dispatch.step(project, stale, {})
    journal = inspectorstate.load(project.paths)
    assert journal.active == {card["id"]: occurrence.id}
    assert journal.occurrences[occurrence.id].ended is None


def test_an_unreadable_source_leaves_the_occurrence_alone(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    source = fail_card(project, fake)
    fake.state["cards"][source]["idLabels"].remove(project.cfg.labels["error"])
    snapshot = project.board.snapshot(LIVE)

    def unreadable(card_id, freshness=None):
        raise KankanError(Status.NETWORK_ERROR, "no network")
    monkeypatch.setattr(project.board, "card", unreadable)
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).ended is None and source in inspectorstate.load(project.paths).active


def test_a_live_card_without_error_ends_the_occurrence_as_label_removed(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    fake.state["cards"][source]["idLabels"].remove(project.cfg.labels["error"])
    step(project)
    journal = inspectorstate.load(project.paths)
    assert journal.active == {}
    assert all(o.ended == "label_removed" for o in journal.occurrences.values())


@pytest.mark.parametrize("legacy", sorted(inspector_dispatch.LEGACY_SANDBOX_WAITS))
def test_a_legacy_sandbox_wait_is_retired_and_the_inspection_can_start(project, fake, candidates, worker, legacy):
    turn_on(project)
    fail_card(project, fake)
    set_wait(project, legacy)
    worker.outcomes.append(("running", None))
    step(project)
    assert worker.launched and only(project).wait is None


def test_a_legacy_sandbox_wait_is_retired_before_an_unreadable_live_read(project, fake, candidates, worker,
                                                                        monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    legacy = "bubblewrap (bwrap) is not installed"
    set_wait(project, legacy)
    snapshot = project.board.snapshot(LIVE)
    monkeypatch.setattr(project.board, "card", _unreadable_card)
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).wait is None and not worker.launched


def test_an_unrelated_wait_is_display_state_and_not_retired(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    set_wait(project, "kept observation")
    snapshot = project.board.snapshot(LIVE)
    monkeypatch.setattr(project.board, "card", _unreadable_card)
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).wait == "kept observation" and not worker.launched


def test_a_legacy_sandbox_wait_is_retired_while_the_inspector_is_disabled(project, fake, candidates, worker):
    turn_on(project)
    fail_card(project, fake)
    write_settings(project.main_checkout, {"inspector_enabled": False})
    legacy = "bubblewrap cannot create the Inspector's sandbox on this machine"
    set_wait(project, legacy)
    step(project)
    assert only(project).wait == inspector_dispatch.WAIT_DISABLED and not worker.launched


def test_a_legacy_sandbox_wait_does_not_keep_an_ended_error_open(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    set_wait(project, "bubblewrap (bwrap) is not installed")
    fake.state["cards"][source]["idLabels"].remove(project.cfg.labels["error"])
    step(project)
    journal = inspectorstate.load(project.paths)
    assert journal.active == {}
    assert all(o.wait is None for o in journal.occurrences.values())

# Review 3: live rechecks, publication recovery and worker discovery.

def _unreadable_card(card_id, freshness=None):
    raise KankanError(Status.NETWORK_ERROR, "no network")


def test_live_hold_after_snapshot_prevents_reservation(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    snapshot = project.board.snapshot(LIVE)
    fake.state["cards"][source]["idLabels"].append(project.cfg.labels["hold"])
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).state == inspectorstate.QUEUED
    assert only(project).attempt is None and only(project).wait == inspector_dispatch.WAIT_HOLD
    assert not worker.launched


def test_live_read_failure_prevents_reservation(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    snapshot = project.board.snapshot(LIVE)
    monkeypatch.setattr(project.board, "card", _unreadable_card)
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).state == inspectorstate.QUEUED and only(project).attempt is None
    assert not worker.launched


def test_suspended_live_hold_after_snapshot_requeues(project, fake, candidates, worker):
    turn_on(project)
    source = fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    _stopped(project, only(project).id)
    snapshot = project.board.snapshot(LIVE)
    fake.state["cards"][source]["idLabels"].append(project.cfg.labels["hold"])
    inspector_dispatch.step(project, snapshot, {})
    assert only(project).state == inspectorstate.QUEUED and only(project).wait == inspector_dispatch.WAIT_HOLD
    assert only(project).attempt is None and len(worker.launched) == 1


def test_suspended_live_read_failure_preserves_attempt(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    _stopped(project, only(project).id)
    before = only(project)
    snapshot = project.board.snapshot(LIVE)
    calls = []
    monkeypatch.setattr(inspector_run, "launch", lambda *args: calls.append(args))
    monkeypatch.setattr(project.board, "card", _unreadable_card)
    inspector_dispatch.step(project, snapshot, {})
    occ = only(project)
    assert occ.state == inspectorstate.RUNNING and occ.attempt.id == before.attempt.id
    assert occ.attempt.status == "reserved" and occ.attempt.suspended and occ.retried == before.retried
    assert calls == []


@pytest.mark.parametrize("alive", [False, True])
def test_diag_continues_created_publication_only_without_dispatcher(project, fake, monkeypatch, alive):
    from kankan import login
    from tests.test_inspector_publish import ready, advance
    occ_id, source = ready(project, fake)
    real = inspector_publish._attach
    monkeypatch.setattr(inspector_publish, "_attach", lambda *args: "held back")
    advance(project, occ_id)
    before = inspectorstate.load(project.paths)
    pub = before.occurrences[occ_id].publication
    assert pub.create == inspectorstate.CREATE_CREATED and pub.card_id and not pub.released
    monkeypatch.setattr(inspector_publish, "_attach", real)
    monkeypatch.setattr(login, "dispatcher_alive", lambda paths: alive)
    issues = diag._inspector_issues(project, fix=True)
    after = inspectorstate.load(project.paths)
    if alive:
        assert after == before
    else:
        pub = after.occurrences[occ_id].publication
        assert pub.released and pub.link_posted
        assert any(issue.fixed for issue in issues)
        assert comments_on(fake, source, "prepared a fix card")


def test_settled_publication_does_not_call_publish(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    _settle(project, fake, link_posted=True)
    monkeypatch.setattr(inspector_publish, "advance", lambda *args: pytest.fail("advance called"))
    monkeypatch.setattr(inspector_publish, "reconcile", lambda *args: pytest.fail("reconcile called"))
    step(project)


def test_terminal_uncertain_creation_is_reconciled(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake)
    def uncertain(journal):
        occ = next(iter(journal.occurrences.values()))
        occ.state = inspectorstate.CLOSED
        occ.publication = inspectorstate.Publication(marker="mk", list_id=project.cfg.lists["analysis"],
                                                     list_key="analysis", create=inspectorstate.CREATE_UNCERTAIN)
    inspectorstate.update(project.paths, uncertain)
    calls = []
    monkeypatch.setattr(inspector_publish, "reconcile", lambda project, occ_id: calls.append(occ_id))
    step(project)
    assert calls and set(calls) == {only(project).id}


@pytest.mark.parametrize("alive", [False, True])
def test_stop_finds_reserved_attempt_only_when_launch_alive(project, fake, candidates, worker, monkeypatch, alive):
    from kankan import stopall
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes.append(("running", None))
    step(project)
    occ_id = only(project).id
    _stopped(project, occ_id)
    monkeypatch.setattr(inspector_run, "launch_alive", lambda *args: alive)
    assert stopall._inspector_runs(project) == ([occ_id] if alive else [])


@pytest.mark.parametrize("retried", [False, True])
def test_a_suspended_attempt_whose_executable_disappeared_returns_to_candidate_selection(
        project, fake, candidates, worker, monkeypatch, retried):
    turn_on(project)
    fail_card(project, fake, agent=None)  # no failed harness: claude inspects first
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    first = only(project)
    assert first.attempt.harness == "claude"
    first_id = first.attempt.id
    _stopped(project, first.id)
    inspectorstate.update(project.paths, lambda journal: setattr(journal.occurrences[first.id], "retried", retried))
    monkeypatch.setattr(inspector_run, "unavailable_reason",
                        lambda adapter: "claude is gone" if adapter.type == "claude" else None)
    step(project)
    occ = only(project)
    assert len(worker.launched) == 2 and occ.state == inspectorstate.RUNNING
    assert occ.attempt.id != first_id and occ.attempt.harness == "codex"
    assert occ.retried is retried and not occ.attempt.suspended


def test_a_link_recorded_before_the_published_state_is_not_settled():
    """Team review: a process that stopped between the link and ``published`` leaves the occurrence to be finished."""
    pub = inspectorstate.Publication(marker="m", list_id="l", list_key="analysis", create=inspectorstate.CREATE_CREATED,
                                     card_id="fix", released=True, link_posted=True)
    occ = inspectorstate.Occurrence(id="id", card_id="source", cause="error", at="now", seq=1,
                                    state=inspectorstate.PUBLISHING, publication=pub)
    assert not inspector_dispatch._publication_settled(occ)
    occ.state = inspectorstate.PUBLISHED
    assert inspector_dispatch._publication_settled(occ)


def test_a_late_adoption_never_overwrites_a_recorded_fix_card():
    """Team review: a slow ``reconcile --fix`` lookup leaves alone a card the dispatcher recorded meanwhile."""
    pub = inspectorstate.Publication(marker="m", list_id="l", list_key="analysis", create=inspectorstate.CREATE_CREATED,
                                     card_id="fix", released=True, link_posted=True)
    occ = inspectorstate.Occurrence(id="id", card_id="source", cause="error", at="now", seq=1,
                                    state=inspectorstate.PUBLISHED, publication=pub)
    journal = inspectorstate.Journal(occurrences={"id": occ})
    inspector_publish._adopt(journal, "id", "other")
    assert occ.state == inspectorstate.PUBLISHED and pub.card_id == "fix" and "other" not in journal.fix_cards


def test_brief_distinguishes_owned_and_user_fire(project, fake, monkeypatch):
    from kankan import fastpoll, fastpoll_titles
    owned = fake.add_card(project.cfg.lists["analysis"], "Owned")
    user = fake.add_card(project.cfg.lists["kankan"], "🔥 User")
    monkeypatch.setattr(fastpoll, "open_windows_meta",
                        lambda project, now=None: {owned["id"]: ("opening", fastpoll.WORKFLOW)})
    fastpoll_titles.reconcile(project)
    fastpoll_titles.mutate_workflow_title(project, owned["id"], lambda name: "👷 " + name)
    assert owned["name"] == "🔥 👷 Owned"
    for raw, expected in ((owned, "Owned"), (user, "🔥 User")):
        card = project.board.card(raw["id"], LIVE)
        occ = inspectorstate.Occurrence(id="id", card_id=raw["id"], cause="error", at="now", seq=1)
        assert f"Source card: {expected} (" in inspector_dispatch.brief(project, occ, card)


def test_a_paused_harness_runs_no_inspector(project, candidates, worker):
    """global-pause T§5: skipped with its reason, also while its pause has an end."""
    candidates["analysis"] = [CODEX]
    end = datetime(2099, 1, 2, 3, 4).timestamp()
    chosen, reason = inspector_dispatch.choose(project, context(project, paused={"codex": None}), "claude", usable)
    assert chosen is None and "codex paused" in reason
    chosen, reason = inspector_dispatch.choose(project, context(project, paused={"codex": end}), "claude", usable)
    assert chosen is None and "codex paused until 2099-01-02 03:04" in reason
    candidates["analysis"] = [CLAUDE, CODEX]
    chosen, _ = inspector_dispatch.choose(project, context(project, paused={"claude": None}), None, usable)
    assert chosen is not None and chosen.agent_type.name == CODEX


def test_light_context_reads_the_pauses(project):
    globalcommands.save(project.paths, {"claude": {"always": {"until": None, "name": None}}})
    ctx = inspector_dispatch.light_context(project, project.board.snapshot(LIVE), {})
    assert ctx.paused == {"claude": None}


def reserve_on(project, *harnesses):
    """The `reserve ...` items of ``harnesses`` ticked, as the dispatcher records it."""
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": {}, "reserves": sorted(harnesses)})


def reading(project, harness, used, resets_in=7200):
    """A fresh reading of ``harness``: ``used`` percent of the short window; returns the window's reset."""
    at = clock.now().timestamp()
    reset = int(at) + resets_in
    adapter = boardsettings.adapters_for(project)[harness]
    usage._store(usage.cache_key(adapter), {"short": {"name": "5h", "used": used, "resets_at": reset},
                                            "week": {"name": "week", "used": 20, "resets_at": reset + 86400},
                                            "at": at, "tried_at": at, "error": None})
    return reset


def test_the_inspector_ignores_the_reserve_of_its_harness(project, fake, candidates, worker):
    """usage-reserve F§8 test 17: an inspection starts as before while the reserve holds."""
    turn_on(project)
    fail_card(project, fake)  # the failed Claude agent leaves Codex to inspect
    reading(project, "codex", 85)
    reserve_on(project, "codex")
    worker.outcomes.append(("done", ACTIONABLE))
    step(project)
    assert worker.launched and only(project).attempt.agent_type == CODEX


# ------------------------------------------------------------------------- two harnesses of one program (agy-quota-groups T§8)

AGY = "agy-geminihelium-high"
AGY3P = "agy3p-opus55-high"


@pytest.fixture
def both_agy(agent_path):
    from tests.helpers import enable_agy

    enable_agy(agent_path)


@pytest.mark.parametrize("failed, sibling", [("agy", "agy3p"), ("agy3p", "agy")])
def test_the_sibling_of_the_failed_harness_is_excluded_but_not_the_failed_one(project, candidates, worker, both_agy,
                                                                            failed, sibling):
    """inspector-selection F§3 test 5."""
    candidates["analysis"] = [AGY, AGY3P, CODEX]
    chosen, _ = inspector_dispatch.choose(project, context(project), failed, usable)
    assert chosen.agent_type.name == CODEX
    candidates["analysis"] = [AGY, AGY3P]
    chosen, _ = inspector_dispatch.choose(project, context(project), failed, usable)
    assert chosen.agent_type.harness == failed
    chosen, reason = inspector_dispatch.choose(project, context(project, paused={failed: None}), failed, usable)
    assert chosen is None and f"{failed} paused" in reason
    assert f"{sibling} shares the program of the failed {failed}" in reason


@pytest.mark.parametrize("outcome, next_harness", [("signed_out", "codex"), ("blocked", "agy3p")])
def test_a_sign_out_blocks_both_harnesses_and_a_usage_limit_only_its_own(project, fake, candidates, worker, both_agy,
                                                                         outcome, next_harness):
    candidates["analysis"] = [AGY, AGY3P, CODEX]
    turn_on(project)
    fail_card(project, fake, agent=None)  # no failed harness: agy comes first by name
    worker.outcomes += [(outcome, None), ("running", None)]
    step(project)
    assert only(project).attempt.harness == "agy"
    step(project)
    occ = only(project)
    assert occ.attempt.harness == next_harness and not occ.retried and len(worker.launched) == 2
    assert list(occ.blocks) == ["agy"]
    assert list(occ.blocks["agy"]) == ["logout" if outcome == "signed_out" else "usage_limit"]


def test_a_sign_out_waits_while_only_the_same_program_is_left(project, fake, candidates, worker, both_agy):
    candidates["analysis"] = [AGY, AGY3P]
    turn_on(project)
    fail_card(project, fake, agent=None)
    worker.outcomes += [("signed_out", None)]
    step(project)
    step(project)
    step(project)
    assert len(worker.launched) == 1
    for harness in ("agy", "agy3p"):
        assert f"{harness} blocked during the last inspection run (logout)" in only(project).wait


def test_the_wait_of_a_gemini_only_account_reports_the_group_without_a_model(project, candidates, worker, agent_path):
    from tests.helpers import enable_agy

    candidates["analysis"] = []
    enable_agy(agent_path, catalog=None)
    chosen, reason = inspector_dispatch.choose(project, context(project), None, usable)
    assert chosen is None
    assert "agy3p cannot inspect until the agy catalog is read" in reason
    assert "agy's catalog has not been read yet" in reason

    enable_agy(agent_path)
    catalog = model_catalog.cached("agy")
    assert catalog is not None
    catalog.update(models={}, colliding={}, unnamed={})
    model_catalog._save("agy", catalog)
    chosen, reason = inspector_dispatch.choose(project, context(project), None, usable)
    assert chosen is None and "agy has no available models in its catalog" in reason

    enable_agy(agent_path, catalog="tests/fixtures/models/agy-gemini-models.tsv")
    candidates["analysis"] = [AGY]
    chosen, reason = inspector_dispatch.choose(project, context(project, paused={"agy": None}), "agy", usable)
    assert chosen is None and "agy paused" in reason
    assert "agy3p shares the program of the failed agy" in reason
    assert messages.HARNESS_NO_MODELS.format(harness="agy3p") in reason


@pytest.mark.parametrize("fields, blocks", [
    ({}, {}),
    ({"not_before": 5.0, "blocked_harness": "agy"}, {"agy": {"usage_limit": 5.0}}),
    ({"not_before": 5.0, "blocked_harness": "agy", "blocked_login": True}, {"agy": {"logout": 5.0}}),
    ({"not_before": 5.0, "blocked_harness": "agy", "wait": "agy logout"}, {"agy": {"logout": 5.0}}),
    ({"not_before": 5.0, "blocked_harness": "agy", "blocks": {}}, {})])
def test_the_block_of_an_older_record_is_read_as_one_entry(fields, blocks):
    data = {"id": "o", "card_id": "c", "cause": "x", "at": "2027-01-01T00:00:00Z", "seq": 1, **fields}
    assert inspectorstate.Occurrence.from_dict(data).blocks == blocks


@pytest.mark.parametrize("fields", [
    {"blocks": {"agy": 5.0}},
    {"blocks": {"agy": {"logout": True}}},
    {"blocks": {"agy": {"logout": float("inf")}}},
    {"blocks": {"agy": {"logout": float("nan")}}},
    {"blocks": {"": {"logout": 5.0}}},
    {"blocks": {"agy": {"": 5.0}}},
    {"not_before": 5.0, "blocked_harness": ["agy"]},
])
def test_malformed_blocks_fail_closed(fields):
    data = {"id": "o", "card_id": "c", "cause": "x", "at": "now", "seq": 1, **fields}
    with pytest.raises(ValueError):
        inspectorstate.Occurrence.from_dict(data)


# ------------------------------------------------------------------- inspector-selection: blocks, fallback, reasons

def test_successive_blocks_keep_their_own_deadlines(project, fake, candidates, worker, monkeypatch):
    turn_on(project)
    fail_card(project, fake, agent=None)
    worker.outcomes += [("blocked", None), ("blocked", None), ("running", None)]
    step(project)
    step(project)  # claude met a limit: codex starts
    step(project)  # codex met one too: nobody is left
    occ = only(project)
    assert occ.state == inspectorstate.QUEUED and sorted(occ.blocks) == ["claude", "codex"]
    for harness in ("claude", "codex"):
        assert f"{harness} blocked during the last inspection run (usage limit)" in occ.wait
    monkeypatch.setattr(inspector_dispatch, "light_context", REAL_LIGHT_CONTEXT)
    globalcommands.save(project.paths, {"codex": {"always": {"until": None, "name": None}}})
    step(project)
    assert "codex paused" in only(project).wait  # another reason appears during the backoff

    def expire(journal):
        journal.occurrences[occ.id].blocks["claude"]["usage_limit"] = 0.0
    inspectorstate.update(project.paths, expire)
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.RUNNING and occ.attempt.harness == "claude" and occ.wait is None
    assert occ.active_blocks(clock.now().timestamp()).keys() == {"codex"}


@pytest.mark.parametrize("then", ["another harness", "still eligible", "stalled"])
def test_a_suspended_fallback_is_selected_again_before_its_relaunch(project, fake, candidates, worker, monkeypatch,
                                                                    then):
    candidates["analysis"] = [CODEX]
    turn_on(project)
    fail_card(project, fake, agent=CODEX)
    worker.outcomes += [("running", None), ("running", None)]
    step(project)
    occ = only(project)
    assert occ.attempt.harness == "codex"
    first = occ.attempt.id
    _stopped(project, occ.id)
    inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ.id], "retried", True))
    if then == "another harness":
        candidates["analysis"] = [CODEX, CLAUDE]
    elif then == "stalled":
        stalled = workflow.InstanceView(name="impl-codex-1", phase="impl", harness="codex", type=CODEX,
                                        liveness="alive", launcher_state="limited")
        monkeypatch.setattr(inspector_dispatch, "light_context",
                            lambda project, snapshot, records, seen=None: context(project, instances=[stalled]))
    step(project)
    occ = only(project)
    assert occ.retried
    if then == "stalled":
        assert occ.state == inspectorstate.QUEUED and occ.attempt is None and len(worker.launched) == 1
        assert "codex usage limit (impl-codex-1)" in occ.wait
    else:
        assert occ.state == inspectorstate.RUNNING and occ.attempt.id != first and len(worker.launched) == 2
        assert occ.attempt.harness == ("claude" if then == "another harness" else "codex")


@pytest.mark.parametrize("old_wait, expected", [
    (inspector_dispatch.WAIT_CLEANUP_UNCONFIRMED, None),
    ("another wait", "another wait"),
])
def test_suspended_fallback_clears_only_the_resolved_cleanup_wait(project, fake, candidates, worker, monkeypatch,
                                                                  old_wait, expected):
    candidates["analysis"] = [CODEX]
    turn_on(project)
    fail_card(project, fake, agent=CODEX)
    worker.outcomes.append(("running", None))
    step(project)
    occ = only(project)
    _stopped(project, occ.id)
    folder = inspector_run.attempt_dir(project.paths, occ.id, occ.attempt.id)
    (folder / "launch.json").write_text("{}")
    set_wait(project, old_wait)
    monkeypatch.setattr(inspector_run, "stop", _stopped)
    facts = inspector_dispatch.Facts(project, project.board.snapshot(LIVE), {}, True)

    assert inspector_dispatch._relaunch(facts, only(project)) == "requeued"
    assert only(project).wait == expected


def save_settings(project, *, switched=(), **records):
    state = boardconfig.SettingsState(settings=records, switched=list(switched))
    atomic_write_json(project.paths.kankan_dir / "board-settings.json", state.to_dict())


def absence(project, harness):
    return boardsettings.absence_reasons(project, boardsettings.view(project), harness)


def test_the_absence_of_a_type_is_explained_by_the_settings_in_force(project):
    assert absence(project, "devin") == ["devin has no agent type configured"]
    save_settings(project, impl={"value": {"claude": None}}, review={"value": {"claude": None}})
    assert absence(project, "claude") == ["claude is disabled on Implementation Agents, Review Agents"]
    save_settings(project, impl={"value": {"claude": None}},
                  review={"value": {"claude": None}, "progress": ["claude"]})
    assert absence(project, "claude") == [
        messages.STATUS_NOT_IN_USE.format(harness="claude", card="Review Agents"),
        "claude is disabled on Implementation Agents"]
    save_settings(project, teamreview={"value": {"devin": "devin-gone-medium"}})
    assert absence(project, "devin") == ["devin-gone-medium on Team Review Agents is not available"]


def test_absence_reports_both_an_unavailable_phase_choice_and_its_seed(project):
    phase = "impl"
    seed = dict(boardsettings.configured(project.cfg.agents, phase))["claude"]
    stored = "claude-withdrawn-medium"
    save_settings(project, impl={"value": {"claude": stored}})
    seen = boardsettings.View(boardsettings.view(project).state, {})
    reasons = boardsettings.absence_reasons(project, seen, "claude")
    assert [reason for reason in reasons if " on Implementation Agents " in reason] == [
        f"{stored} on Implementation Agents is not available",
        f"{seed} on Implementation Agents is not available",
    ]


def test_unswitched_phases_and_unset_optional_choices_disable_nothing(project):
    save_settings(project, analysis={"value": {"devin": None}}, partners={"value": {"devin": None}})
    assert absence(project, "devin") == ["devin has no agent type configured"]
    save_settings(project, switched=["analysis"], analysis={"value": {"devin": None}})
    assert absence(project, "devin") == ["devin is disabled on Analysis Agents"]


def test_the_profile_of_a_harness_tells_why_it_cannot_inspect(project, agent_path, monkeypatch):
    enable_devin(agent_path)
    profile = inspector_dispatch.profiles(project, boardsettings.view(project))
    assert profile("claude") is None
    assert profile("devin") == "devin does not support inspections"
    assert profile("gone") == "gone has no adapter any more"
    override = project.main_checkout / "kankan.tune" / "agents.json"
    override.write_text(json.dumps({"claude": {"inspector": ["no-such-program-xyz", "{model}", "{effort}"]},
                                    "devin": {"exit_command": ""}}))
    profile = inspector_dispatch.profiles(project, boardsettings.view(project))
    assert profile("claude") == "claude Inspector executable `no-such-program-xyz` is not installed"
    assert profile("devin") == "devin adapter is invalid"
    override.write_text(json.dumps({"claude": {"exit_command": ""}}))
    with pytest.raises(KankanError):
        inspector_dispatch.profiles(project, boardsettings.View(boardconfig.SettingsState(), {}))("claude")


def test_the_wait_explains_every_harness(project, agent_path, monkeypatch):
    """inspector-selection F§3 test 3, by the saved settings: no fake candidates."""
    configure(project, monkeypatch)
    enable_devin(agent_path)
    save_settings(project, **{phase: {"value": {"claude": None}} for phase in boardconfig.PHASES})
    view = boardsettings.view(project)
    ctx = context(project, paused={"codex": None})
    chosen, reason = inspector_dispatch.choose(project, ctx, "codex", inspector_dispatch.profiles(project, view),
                                               seen=view)
    assert chosen is None
    assert reason == waiting(
        "claude is disabled on Analysis Agents, Implementation Agents, Review Agents, Integration Agents",
        "codex paused", "devin does not support inspections",
        "agy Inspector executable `agy` is not installed", "agy3p Inspector executable `agy` is not installed")
