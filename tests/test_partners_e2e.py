"""Strong-weak acceptance (F§10) through the agent command line, with real partner runners and
``tests/fakes/fake_partner.py``: a lead delegating parallel subtasks, a timeout, a retry and a takeover, the outcome
note before `done`, and the paths where nothing is delegated."""
import time

import pytest

from kankan import partners
from tests.helpers import bind_project, comments_with
from tests.partner_helpers import CLAUDE_PARTNER, CODEX_PARTNER, brief, implementer, set_up, wait_final


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    found = set_up(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def outcome(lead, task_id):
    """The lead's `Partner outcome:` note from its attempts' records (F§8)."""
    counts = {}
    for _, record in partners.attempts(lead.project.paths, lead.instance, task_id):
        made, failed = counts.get(record["type"], (0, 0))
        counts[record["type"]] = (made + 1, failed + (record["status"] != "done"))
    lines = [f"- {kind}: {made} attempts, {failed} failed" for kind, (made, failed) in counts.items()]
    return "\n".join(["Partner outcome:", *lines, "- taken over: 1 subtasks", "  - module a: two failed attempts"])


def test_parallel_delegation_with_a_timeout_a_retry_a_takeover_and_the_outcome_note_before_done(
        project, fake_trello, agents, tmp_path, monkeypatch):
    """F§10 tests 6, 7 and 12: two parallel attempts, one timing out after editing a file and one succeeding; the
    lead keeps the successful changes, retries once, takes the subtask over, posts the outcome and finishes."""
    monkeypatch.setattr(partners, "POLL_SECONDS", 0.05)
    card, lead = implementer(project, fake_trello, agents)
    assert lead.ok("task")["workflow"]["partners"] is True
    assert [entry["type"] for entry in lead.ok("partner", "list")["available"]] == [CLAUDE_PARTNER, CODEX_PARTNER]
    slow = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
                   brief(tmp_path, "write src/a.py half", "sleep 60", name="a.md"))
    fast = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
                   brief(tmp_path, "write src/b.py b = 2", "say module b done", name="b.md"))
    task_id = lead.state().task["id"]
    folder = partners.task_dir(project.paths, lead.instance, task_id)
    end = time.monotonic() + 10
    while not (lead.worktree / "src" / "a.py").exists() and time.monotonic() < end:
        time.sleep(0.05)
    partners.change_attempt(folder / str(slow["id"]), lambda r: r.update(deadline=time.time()) is None)
    while partners.active(project.paths, lead.instance, task_id):
        lead.ok("partner", "wait")
    assert wait_final(project, lead, slow["id"])["status"] == "timeout"
    assert wait_final(project, lead, fast["id"])["status"] == "done"
    assert (lead.worktree / "src" / "b.py").read_text() == "b = 2\n"  # kept, uncommitted
    retry = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
                    brief(tmp_path, "say cannot", "exit 2", name="a2.md"))
    lead.ok("partner", "wait", "--id", str(retry["id"]))
    assert wait_final(project, lead, retry["id"])["failure"] == "exit"
    (lead.worktree / "src" / "a.py").write_text("a = 1\n")  # taken over
    code, envelope = lead.run("done")
    assert envelope["status"] != "ok"  # nothing committed yet
    lead.ok("note", outcome(lead, task_id))
    lead.commit("src/b.py", "b = 2\n", message="module a and b")
    lead.commit("src/a.py", "a = 1\n", message="module a")
    lead.ok("done")
    comments = fake_trello.card_comments(card["id"])
    note = next(i for i, text in enumerate(comments) if "Partner outcome:" in text)
    assert "codex-gpt61sol-low: 3 attempts, 2 failed" in comments[note] and "taken over: 1 subtasks" in comments[note]
    assert note < next(i for i, text in enumerate(comments) if "finished implementing" in text)
    assert partners.active(project.paths, lead.instance, task_id) == []


def source_commit(project, path="feature.py", text="value = 1\n"):
    """A commit of a side branch that adds one file to the integration branch, made without touching any checkout:
    the source of a merge request."""
    from kankan import gitutil
    repo = project.paths.repo
    base = gitutil.out(repo, ["rev-parse", project.cfg.integration_branch])
    blob = gitutil.run(repo, ["hash-object", "-w", "--stdin"], input=text).stdout.strip()
    listing = gitutil.out(repo, ["ls-tree", base])
    tree = gitutil.run(repo, ["mktree"], input=f"{listing}\n100644 blob {blob}\t{path}\n").stdout.strip()
    return gitutil.out(repo, ["commit-tree", tree, "-p", base, "-m", "feature work"])


def test_question_cards_delegate_nothing_and_plain_merge_can_delegate_tests(
        project, fake_trello, agents, tmp_path):
    """strong-weak F§10 test 12, partner-tests F§7 test 7: a question card cannot start partners, while a plain merge
    (a clean `git merge --no-ff` of exactly the requested commit, no edits) has the tests of its result run by a
    partner, posts the short note with the `test runs:` line before `done --skip-review`, and goes to integration."""
    from kankan import gitutil, worktrees
    question = fake_trello.add_card(project.cfg.lists["impl"], "Why?", desc="x")
    asker = agents.activate(question, "impl", name="impl-claude-2", kind="question")
    assert asker.ok("task")["workflow"]["partners"] is False
    assert asker.run("partner", "start", "--type", CODEX_PARTNER, "--brief", "/x")[1]["status"] == "usage_error"
    commit = source_commit(project)
    merge = fake_trello.add_card(project.cfg.lists["impl"], "Merge branch feature into kankan-agents", desc="x")
    branch = worktrees.prepare_branch(project.paths.repo, merge["shortLink"], project.cfg.integration_branch)
    lead = agents.activate(merge, "impl", name="impl-claude-3", kind="merge_request", branch=branch,
                           integration_branch=project.cfg.integration_branch,
                           merge_request={"source": "feature", "commit": commit,
                                          "target": project.cfg.integration_branch})
    gitutil.out(lead.worktree, ["merge", "--no-ff", "-q", "-m", "Merge branch feature into kankan-agents", commit])
    merged = gitutil.out(lead.worktree, ["rev-parse", "HEAD"])
    assert gitutil.out(lead.worktree, ["rev-parse", "HEAD^2"]) == commit
    data = lead.ok("task")
    assert data["workflow"]["partners"] is True and data["workflow"]["tests"] != "none"
    attempt = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say tests passed"))
    lead.ok("partner", "wait", "--id", str(attempt["id"]))
    assert wait_final(project, lead, attempt["id"])["status"] == "done"
    assert gitutil.out(lead.worktree, ["rev-parse", "HEAD"]) == merged
    lead.ok("note", f"Partner outcome:\n- {CODEX_PARTNER}: 1 attempts, 0 failed\n- test runs: 1 by partners, "
                    "0 taken over")
    assert lead.ok("done", "--skip-review")["stage"] == "integration"
    comments = fake_trello.card_comments(merge["id"])
    note = next(i for i, text in enumerate(comments) if "Partner outcome:" in text)
    assert "test runs: 1 by partners, 0 taken over" in comments[note]
    assert note < next(i for i, text in enumerate(comments) if "finished implementing" in text)
    assert comments_with(fake_trello, question["id"], "Partner outcome:") == []


def test_continuation_counts_as_a_separate_attempt_before_done(project, fake_trello, agents, tmp_path):
    card, lead = implementer(project, fake_trello, agents)
    first = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
                    brief(tmp_path, "write module.py value = 0", "say incomplete"))
    lead.ok("partner", "wait", "--id", str(first["id"]))
    retry = lead.ok("partner", "continue", "--id", str(first["id"]), "--brief",
                    brief(tmp_path, "write module.py value = 1", "say corrected", name="correction.md"))
    lead.ok("partner", "wait", "--id", str(retry["id"]))
    assert open(first["report"]).read() == "incomplete\n"
    assert open(retry["report"]).read() == "corrected\n"
    lead.commit("module.py", "value = 1\n", message="Complete the subtask")
    lead.ok("note", f"Partner outcome:\n- {CODEX_PARTNER}: 2 attempts, 1 failed\n- taken over: 0 subtasks")
    lead.ok("done")
    comments = fake_trello.card_comments(card["id"])
    assert any("2 attempts, 1 failed" in comment for comment in comments)


def test_review_test_attempt_keeps_clean_commit_and_blocks_changes(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 4: a reviewer's test attempt leaves the reviewed commit clean; `changes` waits for it."""
    from kankan import gitutil
    card, lead = implementer(project, fake_trello, agents)
    commit = lead.commit("app.py", "value = 1\n")
    lead.ok("done")
    reviewer = agents.activate(card, "review")
    attempt = reviewer.ok("partner", "start", "--type", CODEX_PARTNER,
                          "--brief", brief(tmp_path, "sleep 3", "say tests passed"))
    report = tmp_path / "review.md"
    report.write_text("Fix this.\n")
    refused = reviewer.run("changes", "--file", str(report))[1]
    assert refused["status"] == "needs_action" and "partner stop" in refused["message"]
    reviewer.ok("partner", "wait", "--id", str(attempt["id"]))
    assert wait_final(project, reviewer, attempt["id"])["status"] == "done"
    assert gitutil.out(reviewer.worktree, ["rev-parse", "HEAD"]) == commit
    assert gitutil.out(reviewer.worktree, ["status", "--porcelain"]) == ""


def test_hold_stops_implementation_test_attempt_before_yield(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 12: `HOLD` during a test attempt stops it with no result before `yield`."""
    card, lead = implementer(project, fake_trello, agents)
    attempt = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    assert lead.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"
    assert wait_final(project, lead, attempt["id"])["status"] == "stopped"
    lead.ok("yield")


def test_review_skip_does_not_disable_implementation_partner(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 13: `skip partner in review` refuses the reviewer's partners, not the implementer's."""
    from kankan import checklists
    card, lead = implementer(project, fake_trello, agents)
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.WORKFLOW,
                            [("skip partner in review", True)])
    attempt = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say passed"))
    lead.ok("partner", "wait", "--id", str(attempt["id"]))
    lead.commit("app.py", "value = 1\n")
    lead.ok("done")
    reviewer = agents.activate(card, "review")
    envelope = reviewer.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say passed"))[1]
    assert envelope["status"] == "needs_action"
    assert "skip partner in review" in envelope["message"]


def test_hold_stops_review_test_attempt_before_yield(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 6: a reviewer's test attempt is stopped on `HOLD` before it yields."""
    card, lead = implementer(project, fake_trello, agents)
    lead.commit("app.py", "value = 1\n")
    lead.ok("done")
    reviewer = agents.activate(card, "review")
    attempt = reviewer.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    assert reviewer.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"
    assert wait_final(project, reviewer, attempt["id"])["status"] == "stopped"
    reviewer.ok("yield")


def test_integration_test_attempt_blocks_integrate_and_retests_after_sync(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 5: `integrate` waits for the test attempt; after the integration branch moved, the old
    tip is refused by the tip check, and the synchronized tip gets a new test attempt."""
    from kankan import gitutil
    card, lead = implementer(project, fake_trello, agents)
    lead.commit("app.py", "value = 1\n")
    lead.ok("done")
    reviewer = agents.activate(card, "review")
    reviewer.ok("done")
    integrator = agents.activate(card, "integration")
    integrator.ok("sync")
    integrator.ok("task")  # the policy read: a later refusal comes from the partner or the tip check
    old = gitutil.out(integrator.worktree, ["rev-parse", "HEAD"])
    attempt = integrator.ok("partner", "start", "--type", CODEX_PARTNER,
                            "--brief", brief(tmp_path, "sleep 3", "say tests passed"))
    refused = integrator.run("integrate", "--tested", old)[1]
    assert refused["status"] == "needs_action" and "partner stop" in refused["message"]
    integrator.ok("partner", "wait", "--id", str(attempt["id"]))
    assert wait_final(project, integrator, attempt["id"])["status"] == "done"
    repo = project.paths.repo
    branch = project.cfg.integration_branch
    base = gitutil.out(repo, ["rev-parse", branch])
    tree = gitutil.out(repo, ["rev-parse", f"{base}^{{tree}}"])
    moved = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-m", "integration moved"])
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", moved, base])
    stale = integrator.run("integrate", "--tested", old)[1]
    assert stale["status"] in ("needs_action", "main_moved") and "partner stop" not in stale["message"]
    integrator.ok("sync")
    integrator.ok("task")
    new = gitutil.out(integrator.worktree, ["rev-parse", "HEAD"])
    assert new != old
    retry = integrator.ok("partner", "start", "--type", CODEX_PARTNER,
                          "--brief", brief(tmp_path, "say tests passed", name="retry.md"))
    integrator.ok("partner", "wait", "--id", str(retry["id"]))
    assert wait_final(project, integrator, retry["id"])["status"] == "done"
    integrator.ok("integrate", "--tested", new)
    assert gitutil.out(repo, ["rev-parse", f"{branch}^2"]) == new


def test_an_integrator_follows_a_policy_changed_after_a_reread(project, fake_trello, agents, tmp_path):
    """partner-tests F§7 test 11: without a test command the integrator's partner tests the tip; once a test command
    is set, `verify` is refused until the task is read again, the reread policy gives no tests and kankan's
    verification, which runs on the tip the partner tested; that tip is integrated with no second partner attempt."""
    import shlex
    from kankan import gitutil, tune
    card = fake_trello.add_card(project.cfg.lists["integration"], "Integrate me")
    integrator = agents.activate(card, "integration")
    integrator.commit("src/code.py", "print(1)")
    data = integrator.ok("task")
    assert data["workflow"]["partners"] is True
    assert data["workflow"]["tests"] == "full" and data["workflow"]["verify"] is False
    tested = gitutil.out(integrator.worktree, ["rev-parse", "HEAD"])
    task_id = integrator.state().task["id"]
    attempt = integrator.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say passed"))
    integrator.ok("partner", "wait", "--id", str(attempt["id"]))
    assert wait_final(project, integrator, attempt["id"])["status"] == "done"
    recorded = tmp_path / "verified-head"
    command = f"git rev-parse HEAD > {shlex.quote(str(recorded))}"
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE, "test_command", command)
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE, "suite_warden", "no")
    refusal = integrator.run("verify", "--tested", tested)[1]
    assert refusal["status"] == "needs_action"
    assert "test command was set or cleared" in refusal["message"]
    assert not recorded.exists()
    data = integrator.ok("task")
    assert data["workflow"]["tests"] == "none" and data["workflow"]["verify"] is True
    assert data["workflow"]["partners"] is True  # frozen for the task; the skill gives no tests when the policy says none
    assert gitutil.out(integrator.worktree, ["rev-parse", "HEAD"]) == tested
    verified = integrator.ok("verify", "--tested", tested)
    assert verified["ok"] is True and verified["skipped"] is False
    assert recorded.read_text().strip() == tested
    integrator.ok("integrate", "--tested", tested)
    branch = project.cfg.integration_branch
    assert gitutil.out(project.paths.repo, ["rev-parse", f"{branch}^2"]) == tested
    assert [record["id"] for _, record in partners.attempts(project.paths, integrator.instance, task_id)] \
        == [attempt["id"]]
