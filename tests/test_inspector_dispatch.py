"""The dispatcher's Inspector step (inspector technical §2–§4): candidate tiers, at most one run, the run's outcomes,
waits, the setting turned off, the end of occurrences and the status entries. The worker is replaced by a fake."""
import json

import pytest

from kankan import boardsettings, diag, inspector, inspector_dispatch, inspector_publish, inspector_run, \
    inspectorstate, labels, workflow
from kankan.adapters import load_adapter
from kankan.boardreader import LIVE
from kankan.model_catalog import parse_type
from tests.agent_helpers import configure
from tests.helpers import MemoryState, bind_project, write_settings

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


class Worker:
    """The worker's API as the step uses it: each launch runs ``outcome`` (status, result)."""

    def __init__(self, project, monkeypatch):
        self.project = project
        self.outcomes = []
        self.launched = []
        self.stopped = []
        monkeypatch.setattr(inspector_run, "available", lambda adapter: True)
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
            attempt.status = status
            attempt.blocked = "usage_limit" if status == "blocked" else None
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
    monkeypatch.setattr(boardsettings, "phase_types", lambda project, phase: [agent_type(n) for n in tiers[phase]])
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [agent_type(n) for n in tiers["teamreview"]])
    monkeypatch.setattr(boardsettings, "partners", lambda project: [agent_type(n) for n in tiers["partners"]])
    monkeypatch.setattr(inspector_dispatch, "light_context",
                        lambda project, snapshot, records: workflow.Context(project=project, snapshot=snapshot,
                                                                            records={}))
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


def comments_on(fake, card_id, needle):
    return [c for c in fake.state["comments"].values()
            if c["data"]["card"]["id"] == card_id and needle in c["data"]["text"]]


# ------------------------------------------------------------------------------------------ candidates

def test_the_failed_harness_is_excluded_and_ties_go_by_name(project, candidates, worker):
    ctx = workflow.Context(project=project, snapshot=None, records={})
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", lambda t: True)
    assert chosen.agent_type.name == CODEX and chosen.settings_key == "analysis"
    chosen, _ = inspector_dispatch.choose(project, ctx, None, lambda t: True)
    assert chosen.agent_type.name == CLAUDE


def test_tiers_fall_back_to_implementation_then_any_type(project, candidates, worker):
    ctx = workflow.Context(project=project, snapshot=None, records={})
    candidates["analysis"] = [CLAUDE]
    candidates["impl"] = [CODEX]
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", lambda t: True)
    assert chosen.settings_key == "impl"
    candidates["impl"] = []
    candidates["partners"] = [CODEX]
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", lambda t: True)
    assert chosen.settings_key == "partners"
    candidates["partners"] = []
    chosen, reason = inspector_dispatch.choose(project, ctx, "claude", lambda t: True)
    assert chosen is None and "claude" in reason


def test_unavailable_candidates_are_skipped_with_their_reason(project, candidates, worker):
    ctx = workflow.Context(project=project, snapshot=None, records={}, logged_out={"codex"})
    chosen, reason = inspector_dispatch.choose(project, ctx, "claude", lambda t: True)
    assert chosen is None and reason == "codex logged out"
    ctx = workflow.Context(project=project, snapshot=None, records={})
    chosen, _ = inspector_dispatch.choose(project, ctx, "claude", lambda t: t.harness != "codex")
    assert chosen is None  # no verified Inspector profile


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
    turn_on(project)
    fail_card(project, fake)
    worker.outcomes += [("blocked", None), ("running", None)]
    step(project)
    step(project)
    occ = only(project)
    assert occ.state == inspectorstate.QUEUED and not occ.retried and occ.wait == "codex usage limit"
    assert len(worker.launched) == 1
    inspectorstate.update(project.paths, lambda j: setattr(j.occurrences[occ.id], "not_before", 0))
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


def _stopped(project, occ_id, **fields):
    """What `kankan stop` leaves: the attempt reserved again, without its launch record."""
    def apply(journal):
        attempt = journal.occurrences[occ_id].attempt
        attempt.status = "reserved"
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
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"codex": Adapter()})
    text = inspector.redact("bare plantedAccess0123 on screen", inspector.known_secrets(project))
    assert "plantedAccess0123" not in text
