"""The phase check (branch-check F§2, F§5 tests 1-14; T§3-§5, §9): the project's ``phase_check_command``, run by the
agent commands that end a phase, on the fake board and through the command line as an agent runs them."""
import shlex
import time
from pathlib import Path

import pytest

from kankan import (agentcmds, auditlog, cards, dispatcher, faults, gitutil, integrate, phasecheck, procutil, qa,
                    unheld, worktrees)
from kankan.refstore import card_ref
from tests.agent_helpers import CODEX, Agents, configure, record_of, write_record
from tests.conftest import git
from tests.helpers import bind_project, comments_with, write_settings
from tests.test_agentcmds import kankan_attachments, tick_options, user_tick

PLAN = "aiplans/p_plan.md"
SPEC = "aispecs/topic_spec_functional.md"
TECHNICAL = "aispecs/topic_spec_technical.md"
SKIP_FT = ("skip functional specification", "skip technical specification")
AUTO_PLAN = "automatically approve implementation plan in analysis"
AUTO_IMPL_PLAN = "automatically approve implementation plan in implementation"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, test_command="",
                           suite_warden=False)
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


class Check:
    """A check command noting what it is told in a file outside the worktree. It fails while the file ``block`` exists,
    or while the branch holds ``poison`` but not ``need`` (without ``poison``: while it lacks ``need``)."""

    def __init__(self, project, folder: Path):
        self.project = project
        self.notes, self.block = folder / "notes", folder / "block"

    def set(self, need: str = "", poison: str = "", command: str = "", before: str = "") -> None:
        if not command:
            fails = f"[ -e {shlex.quote(str(self.block))} ]"
            if need:
                missing = f"[ ! -e {shlex.quote(need)} ]"
                if poison:
                    missing = f"{{ [ -e {shlex.quote(poison)} ] && {missing}; }}"
                fails += f" || {missing}"
            command = (f'echo "$KANKAN_PHASE $KANKAN_INTEGRATION_BRANCH $KANKAN_MAIN_CHECKOUT" >> '
                       f"{shlex.quote(str(self.notes))}; {before}"
                       f"if {fails}; then echo 'no changelog entry'; exit 1; fi")
        write_settings(self.project.main_checkout, {"phase_check_command": command})

    def phases(self) -> list:
        if not self.notes.exists():
            return []
        return [line.split()[0] for line in self.notes.read_text().splitlines()]


@pytest.fixture
def check(project, tmp_path):
    return Check(project, tmp_path)


def card_in(project, fake, stage, name="Card"):
    return fake.add_card(project.cfg.lists[stage], name, desc="Card specification.")


def head(agent):
    return git(agent.worktree, "rev-parse", "HEAD")


def tip(project, branch="kankan-agents"):
    return git(project.paths.repo, "rev-parse", f"refs/heads/{branch}")


def snapshot(project, fake, card_id, agent=None):
    """What a refusal must leave as it was: the list, comments, labels, attachments, the record and the branch."""
    raw = fake.state["cards"][card_id]
    record = record_of(project, card_id)
    return {"list": raw["idList"], "comments": fake.card_comments(card_id), "labels": sorted(raw["idLabels"]),
            "attachments": [a["id"] for a in raw["attachments"]], "record": record and record.to_dict(),
            "head": head(agent) if agent else None, "tip": tip(project)}


def refused(agent, *argv, phase):
    code, envelope = agent.run(*argv)
    assert code == 14 and envelope["status"] == "needs_action", envelope
    assert envelope["data"]["phase_check"] == {"phase": phase, "exit_code": 1, "timed_out": False}, envelope
    assert envelope["data"]["output_tail"] == "no changelog entry\n"
    assert "no changelog entry" in envelope["message"] and f"`{phase}`" in envelope["message"]
    assert "kankan fail" in envelope["message"]
    return envelope


def implementer(project, fake, agents, name="Card", files=("src/a.py",), **fields):
    card = card_in(project, fake, "impl", name)
    agent = agents.activate(card, "impl", **fields)
    for path in files:
        agent.commit(path, f"{path}\n", f"add {path}")
    return card, agent


def reviewer(project, fake, agents, name="Card"):
    card = card_in(project, fake, "review", name)
    return card, agents.activate(card, "review")


def integrator(project, fake, agents, files=("src/a.py",), name="Card", **fields):
    card = card_in(project, fake, "integration", name)
    agent = agents.activate(card, "integration", **fields)
    for path in files:
        agent.commit(path, f"{path}\n", f"add {path}")
    agent.ok("task")
    return card, agent


def analyst(project, fake, agents, *options, name="Card"):
    card = card_in(project, fake, "analysis", name)
    if options:
        tick_options(project, card["id"], *options)
    return card, agents.activate(card, "analysis")


def merge_request_agent(project, fake, agents, *ticked):
    card = card_in(project, fake, "impl", "Merge branch x into kankan-agents")
    for item in ticked:
        tick_options(project, card["id"], item)
    branch = worktrees.prepare_branch(project.paths.repo, card["shortLink"], "kankan-agents")
    agent = agents.activate(card, "impl", kind="merge_request", branch=branch, integration_branch="kankan-agents",
                            merge_request={"source": "x", "commit": "c" * 40, "target": "kankan-agents"})
    agent.commit("src/merged.py", "merged\n")
    return card, agent


def on_integration_branch(project, path, text):
    """A commit on the integration branch writing ``path``, made in a scratch worktree."""
    scratch = project.paths.worktree_root / "integration-commit"
    git(project.paths.repo, "worktree", "add", "-q", "--detach", str(scratch), "kankan-agents")
    (scratch / path).parent.mkdir(parents=True, exist_ok=True)
    (scratch / path).write_text(text)
    git(scratch, "add", path)
    git(scratch, "commit", "-q", "-m", f"add {path}")
    git(project.paths.repo, "update-ref", "refs/heads/kankan-agents", git(scratch, "rev-parse", "HEAD"))
    git(project.paths.repo, "worktree", "remove", "--force", str(scratch))


# ---------------------------------------------------------------------- F§5 tests 1-4: the phases

def journey(project, fake, agents, *options, name="Journey"):
    """A card through analysis (plan only), implementation, review and integration."""
    card, agent = analyst(project, fake, agents, *SKIP_FT, AUTO_PLAN, AUTO_IMPL_PLAN, *options, name=name)
    agent.commit(PLAN, "# Plan\n")
    agent.ok("done", "--plan", PLAN)
    agent = agents.activate(card, "impl")
    agent.ok("done", "--plan", PLAN)
    agent.commit("src/a.py", "a\n")
    stage = agent.ok("done")["stage"]
    if stage == "review":
        agents.activate(card, "review").ok("done")
    agent = agents.activate(card, "integration")
    agent.ok("task")
    agent.ok("sync")
    agent.ok("integrate", "--tested", head(agent))
    agent.ok("done")
    assert fake.card_list(card["id"]) == project.cfg.lists["done"]
    return card


def test_without_a_setting_no_phase_is_checked(project, fake, agents, check):
    """F§5 test 1."""
    journey(project, fake, agents)
    assert not [e for e in auditlog.read(project.paths) if e["event"] == "phase_check"]
    assert check.phases() == []


@pytest.mark.parametrize("options,expected", [
    ((), ["analysis", "impl", "review", "integration", "integration"]),
    (("skip review phase",), ["analysis", "impl", "integration", "integration"]),
])
def test_each_phase_tells_the_command_its_name_and_integration_branch(project, fake, agents, check, options,
                                                                      expected):
    """F§5 test 2, T§3 Environment."""
    check.set()
    journey(project, fake, agents, *options)
    lines = check.notes.read_text().splitlines()
    assert [line.split()[0] for line in lines] == expected
    assert {tuple(line.split()[1:]) for line in lines} == {("kankan-agents", str(project.main_checkout))}
    events = [e for e in auditlog.read(project.paths) if e["event"] == "phase_check"]
    assert [(e["phase"], e["ok"], e["timed_out"], e["exit_code"]) for e in events] == \
        [(phase, True, False, 0) for phase in expected]


def test_a_merge_request_skipping_analysis_and_review_is_checked_in_implementation_and_twice_in_integration(
        project, fake, agents, check):
    """F§5 test 2."""
    check.set()
    card, agent = merge_request_agent(project, fake, agents)
    agent.ok("done", "--skip-review")
    agent = agents.activate(card, "integration", kind="merge_request")
    agent.ok("task")
    agent.ok("sync")
    agent.ok("integrate", "--tested", head(agent))
    assert check.phases() == ["impl", "integration", "integration"]


def test_the_command_runs_in_the_agent_worktree_and_gets_the_card_integration_branch(project, fake, agents, tmp_path,
                                                                                     monkeypatch):
    """F§2.1, T§3 step 4: a merge request into an `integration:` branch."""
    git(project.paths.repo, "checkout", "-q", "-b", "my-work", "main")
    git(project.paths.repo, "commit", "-q", "--allow-empty", "-m", "my work")
    git(project.paths.repo, "checkout", "-q", "main")
    monkeypatch.chdir(project.paths.repo)
    found = integrate.merge_request(project, cards.AdminActor(), "my-work", "26-cms")
    seen = tmp_path / "seen"
    write_settings(project.main_checkout,
                   {"phase_check_command": f'echo "$KANKAN_INTEGRATION_BRANCH $(pwd -P)" > {seen}'})
    agent = agents.activate({"id": found.id, "shortLink": found.short}, "impl", kind="merge_request")
    git(agent.worktree, "merge", "-q", "--no-ff", "--no-edit", "my-work")
    agent.ok("done", "--skip-review")
    assert seen.read_text().split() == ["26-cms", str(agent.worktree.resolve())]


def test_a_refused_implementation_changes_nothing_and_passes_after_a_new_commit(project, fake, agents, check):
    """F§5 test 3, T§4 impl."""
    check.set(need="CHANGELOG")
    card, agent = implementer(project, fake, agents)
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", phase="impl")
    assert snapshot(project, fake, card["id"], agent) == before and agent.signal() is None
    assert record_of(project, card["id"]).holder == agent.instance
    agent.commit("CHANGELOG", "entry\n")
    assert agent.ok("done")["stage"] == "review"
    assert fake.card_list(card["id"]) == project.cfg.lists["review"]


@pytest.mark.parametrize("items", [("skip focused tests",),
                                   ("skip focused tests", "skip full test suite and kankan verify"),
                                   ("skip review phase",)], ids=["focused", "every-test", "review"])
def test_a_card_with_a_skip_item_is_still_checked(project, fake, agents, check, items):
    """F§5 test 4, F§2.2."""
    check.set(need="CHANGELOG")
    card, agent = implementer(project, fake, agents, "Skips")
    tick_options(project, card["id"], *items)
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", phase="impl")
    assert snapshot(project, fake, card["id"], agent) == before


def test_a_plain_merge_request_is_checked(project, fake, agents, check):
    """F§5 test 4."""
    check.set(need="CHANGELOG")
    card, agent = merge_request_agent(project, fake, agents)
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", "--skip-review", phase="impl")
    assert snapshot(project, fake, card["id"], agent) == before


def test_a_documentation_only_card_and_a_merge_request_changing_no_file_are_checked(project, fake, agents, check):
    """F§2.2, T§9."""
    check.set()
    _, docs = integrator(project, fake, agents, files=("README.md",), name="Docs")
    docs.ok("sync")
    docs.ok("integrate", "--tested", head(docs))
    card = card_in(project, fake, "integration", "Merge branch y into kankan-agents")
    empty = agents.activate(card, "integration", kind="merge_request", name="integration-codex-1",
                            agent_type=CODEX)
    git(empty.worktree, "commit", "-q", "--allow-empty", "-m", "Nothing new to merge from y")
    empty.ok("task")
    empty.ok("sync")
    empty.ok("integrate", "--tested", head(empty))
    assert check.phases() == ["integration"] * 4


# ---------------------------------------------------------------------- F§5 test 5: analysis

def test_analysis_checks_only_the_last_file_and_attaches_nothing_when_refused(project, fake, agents, check):
    """F§5 test 5, T§4 Analysis: earlier files are attached and approved without the check; the last is refused before
    the upload; once it passes, its approval completes the analysis without another run."""
    check.set(need="ok.txt")
    card, agent = analyst(project, fake, agents, "automatically approve technical specification")
    agent.commit(SPEC, "functional")
    assert agent.ok("done", "--spec", SPEC)["signal"] == "waiting"
    user_tick(project, fake, card["id"], "Functional spec accepted")
    assert agent.ok("done", "--spec", SPEC)["signal"] == "continue"
    agent.commit(TECHNICAL, "technical")
    assert agent.ok("done", "--technical", TECHNICAL)["signal"] == "continue"
    assert check.phases() == []

    agent.commit(PLAN, "# Plan\n")
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", "--plan", PLAN, phase="analysis")
    assert snapshot(project, fake, card["id"], agent) == before
    assert not kankan_attachments(fake, card["id"], "p_plan.md")

    agent.commit("ok.txt", "ok")
    assert agent.ok("done", "--plan", PLAN)["signal"] == "waiting"
    assert kankan_attachments(fake, card["id"], "p_plan.md")
    assert check.phases() == ["analysis", "analysis"]

    # the launcher or the dispatcher takes the tick: the check does not run again
    user_tick(project, fake, card["id"], "Implementation plan accepted")
    write_record(project, card["id"], record_of(project, card["id"]).evolve(**unheld.RELEASED))
    check.set(need="never")
    dispatcher.cycle(project, start=lambda project, name: True)
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert check.phases() == ["analysis", "analysis"]


@pytest.mark.parametrize("auto", [False, True], ids=["with-approval", "automatic"])
def test_the_last_file_is_refused_before_the_upload(project, fake, agents, check, auto):
    """T§9: with and without an approval of its own."""
    check.set(need="ok.txt")
    card, agent = analyst(project, fake, agents, *SKIP_FT, *([AUTO_PLAN] if auto else []))
    agent.commit(PLAN, "# Plan\n")
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", "--plan", PLAN, phase="analysis")
    assert snapshot(project, fake, card["id"], agent) == before
    agent.commit("ok.txt", "ok")
    assert agent.ok("done", "--plan", PLAN)["signal"] == ("done" if auto else "waiting")


def test_a_revision_of_the_last_file_is_checked_again(project, fake, agents, check):
    """F§2.2."""
    check.set()
    card, agent = analyst(project, fake, agents, *SKIP_FT)
    agent.commit(PLAN, "# Plan\n")
    agent.ok("done", "--plan", PLAN)
    agent.commit(PLAN, "# Plan 2\n")
    check.block.touch()
    refused(agent, "done", "--plan", PLAN, phase="analysis")
    assert check.phases() == ["analysis", "analysis"]


def test_a_refused_bare_done_keeps_a_card_with_every_file_skipped_in_analysis(project, fake, agents, check):
    """F§5 test 5."""
    check.set(need="ok.txt")
    card, agent = analyst(project, fake, agents, *SKIP_FT, "skip implementation plan")
    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "done", phase="analysis")
    assert snapshot(project, fake, card["id"], agent) == before
    agent.commit("ok.txt", "ok")
    agent.ok("done")
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]


def test_a_hand_over_that_became_the_last_one_asks_for_the_same_command(project, fake, agents, check, monkeypatch):
    """T§4 Analysis: a skip item ticked while a hand-over that was not the last is under way."""
    check.set()
    card, agent = analyst(project, fake, agents)
    agent.commit(SPEC, "functional")
    real = agentcmds.cache_note

    def tick_then_note(ctx):
        tick_options(project, card["id"], "skip technical specification", "skip implementation plan")
        return real(ctx)

    monkeypatch.setattr(agentcmds, "cache_note", tick_then_note)
    code, envelope = agent.run("done", "--spec", SPEC)
    assert code == 14 and "run the same command again" in envelope["message"], envelope
    assert check.phases() == [] and not kankan_attachments(fake, card["id"], "topic_spec_functional.md")
    monkeypatch.setattr(agentcmds, "cache_note", real)
    assert agent.ok("done", "--spec", SPEC)["signal"] == "waiting"
    assert check.phases() == ["analysis"]


# ---------------------------------------------------------------------- F§5 test 6: review

def test_a_refused_review_keeps_the_card_and_a_report_is_accepted_unchecked(project, fake, agents, check, tmp_path):
    """F§5 test 6, T§4 review."""
    check.set()
    check.block.touch()
    card, agent = reviewer(project, fake, agents)
    before = snapshot(project, fake, card["id"], agent)
    envelope = refused(agent, "done", phase="review")
    assert "kankan changes --file" in envelope["message"]
    assert snapshot(project, fake, card["id"], agent) == before
    report = tmp_path / "report.md"
    report.write_text("no changelog entry\n")
    assert agent.ok("changes", "--file", str(report))["report"] == "review_1.md"
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    top = sorted((c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["impl"]),
                 key=lambda c: c["pos"])[0]
    assert top["id"] == card["id"]
    assert check.phases() == ["review"]


def test_a_refused_review_succeeds_once_the_command_passes(project, fake, agents, check):
    check.set()
    check.block.touch()
    card, agent = reviewer(project, fake, agents)
    refused(agent, "done", phase="review")
    check.block.unlink()
    assert agent.ok("done")["stage"] == "integration"


# ---------------------------------------------------------------------- F§5 test 7: where the command does not run

def test_the_revised_plan_is_handed_over_without_a_check(project, fake, agents, check):
    """F§5 test 7."""
    card, agent = analyst(project, fake, agents, *SKIP_FT, AUTO_PLAN)
    agent.commit(PLAN, "# Plan\n")
    agent.ok("done", "--plan", PLAN)
    check.set()
    check.block.touch()
    implement = agents.activate(card, "impl")
    assert implement.ok("done", "--plan", PLAN)["signal"] == "waiting"
    assert check.phases() == []


@pytest.mark.parametrize("command", ["answer", "handoff"])
def test_a_question_card_is_answered_without_a_check(project, fake, agents, check, tmp_path, command):
    """F§5 test 7, T§4."""
    check.set()
    check.block.touch()
    card = card_in(project, fake, "impl", "Why?")
    fake.user_label(card["id"], project.cfg.labels["question"])
    agent = agents.activate(card, "impl", kind="question")
    token = qa.first(project, agent.lease, agent.state().task)
    text = tmp_path / "answer.md"
    text.write_text("Because.\n")
    agent.ok(command, "--turn", token, "--file", str(text))
    assert check.phases() == []


def test_changes_and_tests_failed_do_not_run_the_command(project, fake, agents, check, tmp_path):
    """T§4."""
    check.set()
    check.block.touch()
    text = tmp_path / "text.md"
    text.write_text("broken\n")
    _, review = reviewer(project, fake, agents, "Review")
    review.ok("changes", "--file", str(text))
    _, integration = integrator(project, fake, agents, name="Integrate")
    integration.ok("tests-failed", "--file", str(text))
    assert check.phases() == []


def test_the_synchronization_of_a_merge_request_in_implementation_is_not_checked(project, fake, agents, check):
    """T§4 Synchronization."""
    check.set()
    check.block.touch()
    _, agent = merge_request_agent(project, fake, agents)
    agent.ok("sync")
    assert check.phases() == []


def test_a_rerun_after_a_crash_does_not_run_the_command_again(project, fake, agents, check, monkeypatch):
    """T§3 step 1."""
    check.set()
    card, agent = implementer(project, fake, agents)
    monkeypatch.setenv("KANKAN_FAULT", "v2_transition_after_tx")
    with pytest.raises(faults.SimulatedCrash):
        agent.run("done")
    monkeypatch.delenv("KANKAN_FAULT")
    check.block.touch()
    agent.ok("done")
    assert check.phases() == ["impl"]
    assert fake.card_list(card["id"]) == project.cfg.lists["review"]


def test_a_repeated_and_a_repaired_merge_do_not_run_the_command_again(project, fake, agents, check, monkeypatch):
    """T§4 Merge."""
    check.set()
    card, agent = integrator(project, fake, agents)
    agent.ok("sync")
    before = project.refs.read(card_ref(card["id"]))
    monkeypatch.setenv("KANKAN_FAULT", "v2_after_integrate_tx")
    with pytest.raises(faults.SimulatedCrash):
        agent.run("integrate", "--tested", head(agent))
    monkeypatch.delenv("KANKAN_FAULT")
    merge = tip(project)
    check.block.touch()
    write_record(project, card["id"], cards.Record.from_blob(before.meta))  # as if only the branch had moved
    assert agent.ok("integrate", "--tested", head(agent))["repaired"] is True
    assert agent.ok("integrate", "--tested", head(agent))["merge"] == merge
    assert check.phases() == ["integration", "integration"]


# ---------------------------------------------------------------------- F§5 tests 8-10: integration

def poisoned(project, fake, agents, check, files=("src/a.py",), path="poison.txt"):
    """A card that passes until the integration branch, which gets ``path``, is merged into it."""
    write_settings(project.main_checkout, {"test_command": "true"})
    check.set(need="ok.txt", poison="poison.txt")
    card = card_in(project, fake, "impl", "Poisoned")
    agent = agents.activate(card, "impl")
    for file in files:
        agent.commit(file, "card\n")
    agent.ok("done")
    agents.activate(card, "review").ok("done")
    on_integration_branch(project, path, "main\n")
    if path != "poison.txt":
        on_integration_branch(project, "poison.txt", "main\n")
    agent = agents.activate(card, "integration")
    agent.ok("task")
    return card, agent


def assert_refused_counters(project, fake, card, comments):
    record = record_of(project, card["id"])
    assert (record.stage, record.test_failures, record.review_cycle, record.review_seq) == ("integration", 0, 0, 0)
    assert fake.card_comments(card["id"]) == comments


def test_a_refusal_after_the_synchronization_keeps_it_and_stops_the_merge_until_corrected(project, fake, agents,
                                                                                          check):
    """F§5 test 8, T§4 Synchronization and Merge."""
    card, agent = poisoned(project, fake, agents, check)
    comments, base = fake.card_comments(card["id"]), tip(project)
    envelope = refused(agent, "sync", phase="integration")
    assert "kankan tests-failed" in envelope["message"] and "conflicts" not in envelope["data"]
    assert gitutil.is_ancestor(project.paths.repo, base, head(agent))
    assert (agent.worktree / "poison.txt").exists() and agent.state().synced_with == base
    assert agent.state().verifications == {}

    before = snapshot(project, fake, card["id"], agent)
    refused(agent, "integrate", "--tested", head(agent), phase="integration")
    assert snapshot(project, fake, card["id"], agent) == before
    agent.commit("src/other.py", "not enough\n")
    refused(agent, "sync", phase="integration")
    refused(agent, "integrate", "--tested", head(agent), phase="integration")
    assert tip(project) == base
    assert_refused_counters(project, fake, card, comments)

    agent.commit("ok.txt", "ok\n")
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    merge = agent.ok("integrate", "--tested", head(agent))["merge"]
    assert tip(project) == merge


def test_conflicts_are_checked_once_resolved_and_the_merge_is_checked_without_a_second_sync(project, fake, agents,
                                                                                           check):
    """F§5 test 9, T§9."""
    card, agent = poisoned(project, fake, agents, check, path="src/a.py")
    comments = fake.card_comments(card["id"])
    ran = len(check.phases())
    code, envelope = agent.run("sync")
    assert code == 14 and envelope["data"]["conflicts"] == ["src/a.py"] and len(check.phases()) == ran
    (agent.worktree / "src/a.py").write_text("both\n")
    git(agent.worktree, "add", "src/a.py")
    git(agent.worktree, "commit", "-q", "--no-edit")
    refused(agent, "integrate", "--tested", head(agent), phase="integration")
    refused(agent, "sync", phase="integration")
    assert agent.state().verifications == {}
    assert_refused_counters(project, fake, card, comments)
    agent.commit("ok.txt", "ok\n")
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    agent.ok("integrate", "--tested", head(agent))


def test_every_synchronization_of_a_task_is_checked(project, fake, agents, check):
    """T§4 Synchronization: also with nothing to merge."""
    check.set()
    _, agent = integrator(project, fake, agents)
    for _ in range(3):
        agent.ok("sync")
    assert check.phases() == ["integration"] * 3


def test_returning_a_refused_card_counts_one_test_failure_with_the_reason(project, fake, agents, check, tmp_path):
    """F§5 test 10."""
    card, agent = poisoned(project, fake, agents, check)
    envelope = refused(agent, "sync", phase="integration")
    ran = len(check.phases())
    summary = tmp_path / "summary.md"
    summary.write_text(envelope["message"])
    data = agent.ok("tests-failed", "--file", str(summary))
    assert data["stage"] == "impl" and data["test_failures"] == 1
    [text] = comments_with(fake, card["id"], "kankan: tests failed (1/3)")
    assert "no changelog entry" in text
    assert len(check.phases()) == ran


def test_a_tip_the_integration_branch_was_moved_to_by_hand_is_checked(project, fake, agents, check):
    """T§4 Merge."""
    check.set()
    card, agent = integrator(project, fake, agents)
    agent.ok("sync")
    git(project.paths.repo, "update-ref", "refs/heads/kankan-agents", head(agent))
    check.block.touch()
    refused(agent, "integrate", "--tested", head(agent), phase="integration")


def test_a_command_moving_the_integration_branch_gives_main_moved_and_no_merge(project, fake, agents, check):
    """T§4 Merge."""
    repo = shlex.quote(str(project.paths.repo))
    move = (f'if [ -e {shlex.quote(str(check.block))}.move ]; then git -C {repo} update-ref refs/heads/kankan-agents '
            f'"$(git -C {repo} commit-tree kankan-agents^{{tree}} -p kankan-agents -m moved)"; fi; ')
    check.set(before=move)
    card, agent = integrator(project, fake, agents)
    agent.ok("sync")
    Path(f"{check.block}.move").touch()
    start = tip(project)
    code, envelope = agent.run("integrate", "--tested", head(agent))
    assert code == 13 and envelope["status"] == "main_moved", envelope
    assert tip(project) != start and git(project.paths.repo, "rev-parse", "kankan-agents^") == start
    assert record_of(project, card["id"]).merge is None


# ---------------------------------------------------------------------- HOLD and user moves

def ready(project, fake, agents, which):
    """(card, agent, argv) of the command ``which``, one that would run the check."""
    if which == "analysis":
        card, agent = analyst(project, fake, agents, *SKIP_FT)
        agent.commit(PLAN, "# Plan\n")
        return card, agent, ["done", "--plan", PLAN]
    if which == "impl":
        card, agent = implementer(project, fake, agents)
        return card, agent, ["done"]
    if which == "review":
        card, agent = reviewer(project, fake, agents)
        return card, agent, ["done"]
    card, agent = integrator(project, fake, agents)
    if which == "sync":
        return card, agent, ["sync"]
    agent.ok("sync")
    return card, agent, ["integrate", "--tested", head(agent)]


WHICH = ["analysis", "impl", "review", "sync", "integrate"]


def disturb(project, fake, card, how):
    if how == "hold":
        fake.user_label(card["id"], project.cfg.labels["hold"])
    else:
        fake.user_move(card["id"], project.cfg.lists["blocked"])


EXPECTED = {"hold": (15, "on_hold"), "moved": (12, "ineligible")}


@pytest.mark.parametrize("how", ["hold", "moved"])
@pytest.mark.parametrize("which", WHICH)
def test_a_held_or_moved_card_does_not_run_the_command(project, fake, agents, check, which, how):
    """F§2.2, T§3 step 2."""
    card, agent, argv = ready(project, fake, agents, which)
    check.set()
    disturb(project, fake, card, how)
    code, envelope = agent.run(*argv)
    assert (code, envelope["status"]) == EXPECTED[how], envelope
    assert check.phases() == []


@pytest.mark.parametrize("how", ["hold", "moved"])
@pytest.mark.parametrize("which", WHICH)
def test_a_card_held_or_moved_while_the_command_passes_does_not_go_on(project, fake, agents, check, monkeypatch,
                                                                      which, how):
    """T§4: the checks under the lock find what happened during the command."""
    card, agent, argv = ready(project, fake, agents, which)
    check.set()
    real = integrate.run_command

    def run_then_disturb(*args, **kwargs):
        result = real(*args, **kwargs)
        disturb(project, fake, card, how)
        return result

    monkeypatch.setattr(integrate, "run_command", run_then_disturb)
    before_tip = tip(project)
    code, envelope = agent.run(*argv)
    if which == "sync":  # sync has nothing to move on the card
        assert code == 0, envelope
        code, envelope = agent.run("integrate", "--tested", head(agent))  # the next command finds it
    assert (code, envelope["status"]) == EXPECTED[how], envelope
    assert tip(project) == before_tip and record_of(project, card["id"]).merge is None
    assert not kankan_attachments(fake, card["id"], "p_plan.md")
    assert len(check.phases()) == 1


# ---------------------------------------------------------------------- the checkout (T§3 steps 3 and 7)

@pytest.mark.parametrize("state", [["checkout", "-q", "--detach"], ["checkout", "-q", "-b", "elsewhere"]],
                         ids=["detached", "other-branch"])
@pytest.mark.parametrize("which", ["impl", "integrate"])
def test_another_checkout_than_the_card_branch_is_refused_without_running(project, fake, agents, check, which, state):
    card, agent, argv = ready(project, fake, agents, which)
    check.set()
    git(agent.worktree, *state)
    code, envelope = agent.run(*argv)
    assert code == 14 and "not on the card branch" in envelope["message"], envelope
    assert check.phases() == []


@pytest.mark.parametrize("command", ["git commit -q --allow-empty -m made", "git checkout -q --detach",
                                     "git checkout -q -b other"],
                         ids=["commits", "detaches", "branches"])
def test_a_command_that_moves_the_checkout_is_refused_naming_the_commit(project, fake, agents, command):
    card, agent = implementer(project, fake, agents)
    start = head(agent)
    write_settings(project.main_checkout, {"phase_check_command": command})
    before = fake.card_list(card["id"])
    code, envelope = agent.run("done")
    assert code == 14 and start in envelope["message"] and "only check" in envelope["message"], envelope
    assert fake.card_list(card["id"]) == before


def test_a_command_that_leaves_a_file_stops_the_card_until_it_is_removed(project, fake, agents, tmp_path):
    """F§5 test 12."""
    marker = tmp_path / "once"
    write_settings(project.main_checkout,
                   {"phase_check_command": f"[ -e {marker} ] || {{ touch {marker}; touch leftover.txt; }}"})
    card, agent = implementer(project, fake, agents)
    code, envelope = agent.run("done")
    assert code == 14 and "leftover.txt" in envelope["message"], envelope
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert agent.run("done")[1]["status"] == "needs_action"  # still there
    (agent.worktree / "leftover.txt").unlink()
    assert agent.ok("done")["stage"] == "review"


# ---------------------------------------------------------------------- the setting, the limit and the output

def test_a_command_that_never_ends_is_stopped_and_leaves_no_process(project, fake, agents, tmp_path, monkeypatch):
    """F§5 test 11, T§2."""
    assert phasecheck.TIME_LIMIT == 120
    monkeypatch.setattr(phasecheck, "TIME_LIMIT", 1)
    pids = tmp_path / "pids"
    write_settings(project.main_checkout, {"phase_check_command": f"sleep 60 & echo $$ $! > {pids}; wait"})
    card, agent = implementer(project, fake, agents)
    code, envelope = agent.run("done")
    assert code == 14 and "ran for more than 1 seconds" in envelope["message"], envelope
    assert envelope["data"]["phase_check"]["timed_out"] is True
    found = [int(pid) for pid in pids.read_text().split()]
    deadline = time.monotonic() + 5
    while any(procutil.alive(pid, None) for pid in found) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not [pid for pid in found if procutil.alive(pid, None)]


def test_the_setting_changed_while_an_agent_works_applies_to_its_next_command(project, fake, agents, check):
    """F§5 test 13."""
    card, agent = implementer(project, fake, agents)
    check.set(need="CHANGELOG")
    refused(agent, "done", phase="impl")
    check.set()
    assert agent.ok("done")["stage"] == "review"


def test_a_blank_setting_checks_nothing(project, fake, agents, check):
    check.set(command="   ")
    _, agent = implementer(project, fake, agents)
    agent.ok("done")
    assert not [e for e in auditlog.read(project.paths) if e["event"] == "phase_check"]


def test_a_merge_request_refused_gets_one_commit_and_is_declared_plain_again(project, fake, agents, check):
    """F§5 test 14."""
    check.set(need="CHANGELOG")
    card, agent = merge_request_agent(project, fake, agents)
    refused(agent, "done", "--skip-review", phase="impl")
    agent.commit("CHANGELOG", "entry\n")
    assert agent.ok("done", "--skip-review")["stage"] == "integration"


@pytest.mark.parametrize("size,kept", [(10000, 10001), (20000, phasecheck.OUTPUT_LIMIT)])
def test_a_long_output_is_kept_up_to_the_limit(project, fake, agents, size, kept):
    write_settings(project.main_checkout,
                   {"phase_check_command": f"printf 'x%.0s' $(seq {size}); echo; exit 3"})
    _, agent = implementer(project, fake, agents)
    code, envelope = agent.run("done")
    assert code == 14 and len(envelope["data"]["output_tail"]) == kept
    assert envelope["data"]["phase_check"]["exit_code"] == 3 and "exit code 3" in envelope["message"]


def test_a_command_that_prints_nothing_says_so(project, fake, agents):
    write_settings(project.main_checkout, {"phase_check_command": "exit 1"})
    _, agent = implementer(project, fake, agents)
    code, envelope = agent.run("done")
    assert code == 14 and "(the command printed nothing)" in envelope["message"], envelope
