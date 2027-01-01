"""Every path that ends an agent ends its partners first (strong-weak T§6.4): the launcher at the end of a task, at
shutdown and at start, recovery of a dead instance, `stop-all`, `reconcile --fix` and `destroy`."""
import json
import re
import time
from pathlib import Path

import pytest

from kankan import costs, instances, partners, procutil, tune
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release
from tests.partner_helpers import (CLAUDE_PARTNER, brief, ended, fake_attempt, implementer, record, set_up, templates,
                                   wait_final)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def launcher(project):
    made = make_launcher(project, "impl-claude-1")
    yield made
    release(project, made)


def _record_claude_session(folder, tmp_path):
    store = tmp_path / "claude"
    worktree = str(tmp_path / "work")
    session = "partner-123"
    transcript = store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", worktree) / f"{session}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    transcript.write_text("partner")
    record = partners.read_attempt(folder)
    record.update(harness="claude", worktree=worktree, partner_session=session, session_store=str(store))
    (folder / "attempt.json").write_text(json.dumps(record))
    return transcript


def test_end_task_ends_the_task_partners_and_deletes_their_directory(project, launcher, tmp_path):
    process, folder = fake_attempt(project.paths, "impl-claude-1", "t-0")
    transcript = _record_claude_session(folder, tmp_path)
    other, kept = fake_attempt(project.paths, "impl-claude-1", "t-other")
    launcher.task = {"id": "t-0", "card": "c0", "phase": "impl"}
    launcher.end_task(clear_prefix=False)
    assert ended(process) and not folder.parent.exists() and not transcript.exists()
    assert not ended(other, 0.2) and kept.exists()  # another task's attempt is not the ended task's
    partners.end_attempts(project.paths, "impl-claude-1")
    assert ended(other)


@pytest.mark.parametrize("phase,instance", [("review", "review-claude-1"), ("integration", "integration-claude-1")])
def test_end_task_ends_the_partners_of_a_reviewer_and_an_integrator(project, tmp_path, phase, instance):
    """partner-tests T§4: nothing below the command layer keys on the phase, so the end of a review or integration
    task ends its test attempts and deletes their directory, and another task's attempt stays."""
    made = make_launcher(project, instance)
    try:
        process, folder = fake_attempt(project.paths, instance, "t-0")
        transcript = _record_claude_session(folder, tmp_path)
        other, kept = fake_attempt(project.paths, instance, "t-other")
        made.task = {"id": "t-0", "card": "c0", "phase": phase}
        made.end_task(clear_prefix=False)
        assert ended(process) and not folder.parent.exists() and not transcript.exists()
        assert not ended(other, 0.2) and kept.exists()
        partners.end_attempts(project.paths, instance)
        assert ended(other)
    finally:
        release(project, made)


@pytest.mark.parametrize("instance", ["review-claude-2", "integration-claude-2"])
def test_recovering_a_dead_reviewer_or_integrator_ends_its_partners_and_keeps_the_records(project, tmp_path, instance):
    """An immediate stop and `instance recover` end the active test attempt of a reviewer and of an integrator."""
    instances.create(project, instance, "claude-opus55-medium")
    process, folder = fake_attempt(project.paths, instance, "t-0")
    transcript = _record_claude_session(folder, tmp_path)
    instances.recover_dead(project, instance, kill_alive=True)
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"
    assert not transcript.exists() and partners.read_attempt(folder)["session_deleted"]


@pytest.mark.parametrize("instance", ["review-claude-1", "integration-claude-1"])
def test_an_immediate_stop_ends_the_attempts_of_a_reviewer_and_an_integrator(project, instance, monkeypatch):
    from kankan import procutil
    monkeypatch.setattr(procutil, "terminate_agent_tree", lambda *a, **k: [])
    process, folder = fake_attempt(project.paths, instance, "t-0")
    survivor, kept = fake_attempt(project.paths, "impl-claude-1", "t-0")
    made = make_launcher(project, instance)
    try:
        made.shutdown()
    finally:
        release(project, made)
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"
    assert not ended(survivor, 0.2) and kept.exists()
    partners.end_attempts(project.paths, "impl-claude-1")


def test_shutdown_ends_every_partner_of_the_instance_before_its_tree(project, launcher, monkeypatch):
    from kankan import procutil
    process, folder = fake_attempt(project.paths, "impl-claude-1", "t-0")
    order = []
    monkeypatch.setattr(partners, "end_attempts",
                        lambda paths, instance, *, delete_sessions: order.append(("partners", delete_sessions)) or {})
    monkeypatch.setattr(procutil, "terminate_agent_tree", lambda *a, **k: order.append("tree") or [])
    launcher.shutdown()
    assert order[:2] == [("partners", True), "tree"]
    monkeypatch.undo()
    partners.end_attempts(project.paths, "impl-claude-1")
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"


def test_recovering_a_dead_instance_ends_its_partners_and_keeps_the_records(project, tmp_path):
    instances.create(project, "impl-claude-2", "claude-opus55-medium")
    process, folder = fake_attempt(project.paths, "impl-claude-2", "t-0")
    transcript = _record_claude_session(folder, tmp_path)
    instances.recover_dead(project, "impl-claude-2", kill_alive=True)
    assert ended(process) and partners.read_attempt(folder)["status"] == "stopped"
    assert not transcript.exists() and partners.read_attempt(folder)["session_deleted"]


def test_reconcile_and_destroy_end_the_partners_of_instances_that_no_longer_exist(project):
    process, folder = fake_attempt(project.paths, "impl-claude-9", "t-0")
    survivor, kept = fake_attempt(project.paths, "impl-claude-1", "t-0")
    assert partners.remove_orphans(project.paths, ["impl-claude-1"]) == ["impl-claude-9"]
    assert ended(process) and not folder.parent.parent.exists()
    assert not ended(survivor, 0.2) and kept.exists()
    assert partners.remove_orphans(project.paths, []) == ["impl-claude-1"]  # destroy: none exists any more
    assert ended(survivor)


def test_reconcile_fix_reports_the_partner_cleanup(project, tmp_path):
    from kankan import diag
    process, folder = fake_attempt(project.paths, "impl-claude-9", "t-0")
    transcript = _record_claude_session(folder, tmp_path)
    issues = diag.reconcile(project, fix=True)
    assert ended(process) and not transcript.exists()
    assert any(issue.kind == "partner_attempts_removed" and issue.subject == "impl-claude-9" and issue.fixed
               for issue in issues), issues


def test_end_task_clears_the_task_before_ending_its_attempts(project, launcher, monkeypatch):
    """A `partner start` waiting for the partner lock while the task ends finds no task: the state is cleared first."""
    from kankan import instancestate
    seen = []
    monkeypatch.setattr(partners, "remove_task", lambda paths, instance, *a, **k: seen.append(
        instancestate.load_state(paths, instance).task) or {})
    launcher.task = {"id": "t-0", "card": "c0", "phase": "impl"}
    instancestate.update_state(project.paths, "impl-claude-1", lambda s: setattr(s, "task", dict(launcher.task)))
    launcher.end_task(clear_prefix=False)
    assert seen == [None]


def test_final_only_session_is_in_stop_inventory_and_cleaned(project, tmp_path, monkeypatch):
    from kankan import stopall
    folder = partners.task_dir(project.paths, "impl-claude-9", "task") / "1"
    folder.mkdir(parents=True)
    (folder / "attempt.json").write_text(json.dumps({"id": 1, "status": "done"}))
    transcript = _record_claude_session(folder, tmp_path)
    monkeypatch.setattr(stopall, "_sessions", lambda *args: [])
    monkeypatch.setattr(stopall.login, "dispatcher_alive", lambda *args: False)
    monkeypatch.setattr(stopall.login, "kill_sessions", lambda *args: [])
    monkeypatch.setattr(stopall, "_stop_dispatcher", lambda *args: None)
    inv = stopall.inventory(project, object())
    assert "impl-claude-9" in inv.partners and not inv.nothing_to_stop()
    stopall.stop_all(project, confirm=lambda _: True, say=lambda _: None, tmux=object())
    assert not transcript.exists()
    assert partners.read_attempt(folder)["session_deleted"]


def test_shared_session_cleanup_preserves_lead_and_retries_failure(project, tmp_path, monkeypatch):
    store = tmp_path / "claude"
    worktree = str(tmp_path / "work")
    project_dir = store / "projects" / re.sub(r"[^A-Za-z0-9-]", "-", worktree)
    project_dir.mkdir(parents=True)
    for session in ("lead", "partner", "unrelated"):
        (project_dir / f"{session}.jsonl").write_text(session)
    task = partners.task_dir(project.paths, "impl-claude-9", "task")
    for number in (1, 2):
        folder = task / str(number)
        folder.mkdir(parents=True)
        (folder / "attempt.json").write_text(json.dumps({"id": number, "status": "done", "harness": "claude",
            "worktree": worktree, "partner_session": "partner", "lead_session": "lead",
            "session_store": str(store), "session_deleted": False, "continues": 1 if number == 2 else None}))
    original = partners.delete_session
    monkeypatch.setattr(partners, "delete_session", lambda *a, **k: False)
    partners.remove_task(project.paths, "impl-claude-9", "task")
    assert task.exists() and (project_dir / "partner.jsonl").exists()
    monkeypatch.setattr(partners, "delete_session", original)
    partners.remove_task(project.paths, "impl-claude-9", "task")
    assert not task.exists() and not (project_dir / "partner.jsonl").exists()
    assert (project_dir / "lead.jsonl").exists() and (project_dir / "unrelated.jsonl").exists()


# ---------------------------------------------------------------------- the count before the deletion (card-cost T§4)

@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    found = set_up(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def counted(project, card, n=1):
    ledger = costs.load(project.paths, card)
    return next(entry for key, entry in ledger["conversations"].items() if key.endswith(f"/{n}"))


def transcript_of(lead, found):
    slug = re.sub(r"[^A-Za-z0-9-]", "-", str(lead.worktree))
    return Path(found["session_store"]) / "projects" / slug / f"{found['partner_session']}.jsonl"


def test_a_killed_runner_is_counted_before_its_session_is_deleted(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    task_id, card = lead.state().task["id"], lead.state().task["card"]
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief",
            brief(tmp_path, "usage model-a 10 20 30 40", "kill-runner", "sleep 60"))
    runner = record(project, lead)["runner"]
    deadline = time.monotonic() + 10
    while procutil.alive(runner["pid"], runner["start"]) and time.monotonic() < deadline:
        time.sleep(0.05)
    transcript = transcript_of(lead, record(project, lead))
    assert transcript.is_file() and counted(project, card)["state"] == "started"
    partners.end_attempts(project.paths, lead.instance, task_id, delete_sessions=True)
    assert not transcript.exists()
    entry = counted(project, card)
    assert (entry["state"], entry["missing"], entry["requests"]) == ("counted", None, 1)
    assert entry["usage"] == {"model-a": {"input": 10, "cache_write": 20, "cache_read": 30, "output": 40}}


def test_a_counted_attempt_keeps_its_numbers_when_its_session_is_deleted(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    task_id, card = lead.state().task["id"], lead.state().task["card"]
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "usage model-a 1 2 3 4"))
    final = wait_final(project, lead)
    before = counted(project, card)
    partners.remove_task(project.paths, lead.instance, task_id)
    assert not transcript_of(lead, final).exists() and counted(project, card) == before


def test_an_attempt_that_failed_to_start_misses_nothing(project, fake_trello, agents, tmp_path):
    broken = tmp_path / "broken"
    broken.write_text("#!/nonexistent/interpreter\n")
    broken.chmod(0o755)
    data = templates()
    data["claude"]["partner"] = [str(broken), *data["claude"]["partner"][2:]]
    (project.paths.repo / tune.TUNE_DIR / "agents.json").write_text(json.dumps(data))
    _, lead = implementer(project, fake_trello, agents)
    card = lead.state().task["card"]
    lead.run("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert wait_final(project, lead)["failure"] == "launch_failed"
    entry = counted(project, card)
    assert (entry["state"], entry["usage"], entry["missing"]) == ("counted", {}, None)


def test_a_count_that_raises_leaves_the_deletion_alone(project, fake_trello, agents, tmp_path, monkeypatch):
    _, lead = implementer(project, fake_trello, agents)
    task_id = lead.state().task["id"]
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "usage model-a 1 2 3 4"))
    final = wait_final(project, lead)
    transcript = transcript_of(lead, final)
    assert transcript.is_file()

    def fail(*args, **kwargs):
        raise OSError("no")
    monkeypatch.setattr(costs, "count_uncounted", fail)
    partners.remove_task(project.paths, lead.instance, task_id)
    assert not transcript.exists() and not partners.task_dir(project.paths, lead.instance, task_id).exists()
