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


def test_question_cards_delegate_nothing_and_the_skills_send_plain_merges_alone(project, fake_trello, agents):
    """F§10 test 12: a question card cannot start partners; the implementation skill keeps plain merges alone."""
    from tests.test_skill_files import skill_text
    question = fake_trello.add_card(project.cfg.lists["impl"], "Why?", desc="x")
    asker = agents.activate(question, "impl", name="impl-claude-2", kind="question")
    assert asker.ok("task")["workflow"]["partners"] is False
    assert asker.run("partner", "start", "--type", CODEX_PARTNER, "--brief", "/x")[1]["status"] == "usage_error"
    assert "never in a plain merge" in skill_text("kankan-partners")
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
