"""`kankan partner` (strong-weak T§5–§9, F§10): modes, prompt and context files, availability, the subcommands and
their refusals, the waits and the refusal of agent commands run by partners."""
import json
import os
import subprocess
import sys
import time

import pytest

from kankan import auditlog, boardsettings, clock, globalcommands, instancestate, messages, partners, usage
from kankan.config import atomic_write_json
from tests.conftest import ROOT
from tests.helpers import bind_project, write_settings
from tests.partner_helpers import (CLAUDE_PARTNER, CODEX_PARTNER, SESSION, brief, implementer, record, set_up,
                                   wait_final)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch, normalization=False)


@pytest.fixture
def agents(project, fake_trello, monkeypatch):
    found = set_up(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def test_start_runs_a_partner_in_the_lead_worktree_and_wait_returns_when_it_ends(project, fake_trello, agents,
                                                                                  tmp_path, monkeypatch):
    """F§10 tests 5–6: a same-harness partner forks the lead's conversation; its changes appear uncommitted in the
    lead's worktree; `wait` returns as soon as it ends and the report is readable."""
    _, lead = implementer(project, fake_trello, agents)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    argv_file = tmp_path / "argv.json"
    started = lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief",
                      brief(tmp_path, "write module_a.py print('a')", "say did module a", f"argv {argv_file}"))
    assert started["id"] == 1 and started["mode"] == "fork"
    waited = lead.ok("partner", "wait", "--id", str(started["id"]))
    assert waited["ended"] == [1] and waited["attention"] is None
    final = wait_final(project, lead)
    assert final["status"] == "done" and final["exit_code"] == 0
    assert (lead.worktree / "module_a.py").read_text() == "print('a')\n"
    assert open(started["report"]).read() == "did module a\n"
    argv = json.loads(argv_file.read_text())
    assert argv[argv.index("--resume") + 1] == SESSION and argv[argv.index("--model") + 1] == "claude-sonnet-4-6"
    assert lead.state().partner_command_at is not None


# ---------------------------------------------------------------------- modes, prompt and context (T§6.2)

class _Adapter:
    def __init__(self, fork=("x", "{session}"), session_env="SID"):
        self.partner_fork, self.session_env = list(fork), session_env


def test_choose_mode_and_its_reasons():
    env = {"SID": "abc"}
    assert partners.choose_mode("claude", "claude", _Adapter(), env) == ("fork", None, "abc")
    assert partners.choose_mode("codex", "claude", _Adapter(), env) == ("brief", "other harness", None)
    assert partners.choose_mode("claude", "claude", _Adapter(fork=()), env) == ("brief", "no fork template", None)
    assert partners.choose_mode("claude", "claude", _Adapter(), {"SID": ""}) == ("brief", "no session id", None)
    assert partners.choose_mode("claude", "claude", _Adapter(session_env=""), env) == ("brief", "no session id", None)


def test_prompt_holds_the_partner_rules_and_names_the_context_only_in_brief_mode(tmp_path):
    """F§5: the partner is not the implementer, runs no kankan command, never commits, changes only its files and
    ends with a short report."""
    context = tmp_path / "context.md"
    forked = partners.prompt_text("fork", context, "the brief")
    for rule in ("You are not the lead", "Run no `kankan` command", "Never commit, change branch, stash",
                 "Change only the files your brief allows", "End with a short report"):
        assert rule in forked
    assert forked.endswith("the brief") and str(context) not in forked
    assert str(context) in partners.prompt_text("brief", context, "the brief")


def test_context_file_marks_card_data_lists_reports_and_holds_no_test_policy():
    data = {"short": "AbC", "title": "T", "url": "https://trello.com/c/AbC", "desc": "Build it.",
            "files": [{"artifact": "plan", "path": "aiplans/x_plan.md"}],
            "reviews": [{"n": 1, "type": "codex-gpt61sol-high", "path": "/cache/review_1.md"},
                        {"n": 2, "type": "unknown", "status": "not_downloaded"}],
            "attachments": [{"name": "a.png", "status": "not_downloaded"}],
            "comments": [{"author": "alice", "date": "2026-12-16", "text": "Also do Y."}],
            "workflow": {"tests": "none"}}
    text = partners.context_text(data)
    assert messages.PARTNER_CONTEXT_DATA in text and "Build it." in text and "`aiplans/x_plan.md`" in text
    assert "review 1 by codex-gpt61sol-high: `/cache/review_1.md`" in text and "review 2 by unknown: not_downloaded" in text
    assert "alice (2026-12-16)" in text and "Also do Y." in text
    assert "tests" not in text.lower().replace("the task", "")


def test_a_partner_of_another_harness_gets_the_brief_and_the_context_file(project, fake_trello, agents, tmp_path):
    """F§10 test 5: brief mode, with the card's description in the context file the prompt names."""
    _, lead = implementer(project, fake_trello, agents)
    started = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say ok"))
    assert started["mode"] == "brief"
    final = wait_final(project, lead)
    assert final["mode_reason"] == "other harness" and final["status"] == "done"
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    context = (folder / "context.md").read_text()
    assert "Build the thing." in context and "Implement me" in context
    assert str(folder / "context.md") in (folder / "prompt.md").read_text()


def test_a_devin_partner_gets_the_brief_without_an_effort_and_its_output_is_the_report(
        project, fake_trello, agents, agent_path, tmp_path, monkeypatch):
    """devin-harness F§12 test 9: a Devin partner (effort in the model UID, no `{effort}`, no `{report}`, no fork
    template) runs in brief mode, receives the brief and the context file, and the end of its output is its report;
    a Devin lead's Devin partner does too."""
    import sys
    from kankan import tune
    from kankan.config import save_config
    from tests.helpers import enable_devin
    from tests.partner_helpers import FAKE, templates
    enable_devin(agent_path)
    devin_partner = "devin-swe21-medium"
    project.cfg.agents["partners"] = [devin_partner, CLAUDE_PARTNER]
    save_config(project.paths, project.cfg)
    data = templates()
    devin = [sys.executable, FAKE, "--permission-mode", "dangerous", "--model", "{model}", "--export", "{export}"]
    data["devin"] = {"partner": devin, "partner_continue": devin + ["-r", "{session}"]}
    (project.paths.repo / tune.TUNE_DIR / "agents.json").write_text(json.dumps(data))
    _, lead = implementer(project, fake_trello, agents)
    assert devin_partner in [entry["type"] for entry in lead.ok("partner", "list")["available"]]
    argv_file = tmp_path / "argv.json"
    started = lead.ok("partner", "start", "--type", devin_partner, "--brief",
                      brief(tmp_path, "say devin did it", f"argv {argv_file}"))
    assert started["mode"] == "brief"
    final = wait_final(project, lead)
    assert final["status"] == "done" and final["mode_reason"] == "other harness"
    assert open(started["report"]).read() == "devin did it\n"
    argv = json.loads(argv_file.read_text())
    assert argv[argv.index("--model") + 1] == "swe-2-1-medium" and "--effort" not in argv
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    assert str(folder / "context.md") in (folder / "prompt.md").read_text()
    assert final["partner_session"] and not (folder / "export.json").exists()
    latest = lead.ok("partner", "continue", "--id", "1",
                     "--brief", brief(tmp_path, "say revised", name="devin-followup.md"))
    assert wait_final(project, lead, 2)["partner_session"] == final["partner_session"]
    assert open(latest["report"]).read() == "revised\n"
    lead.ok("partner", "continue", "--id", "2",
            "--brief", brief(tmp_path, "sleep 15", name="devin-slow.md"))
    partners.change_attempt(folder.parent / "3", lambda r: r.update(deadline=time.time()) is None)
    timed_out = wait_final(project, lead, 3)
    assert timed_out["status"] == "timeout" and timed_out["partner_session"] is None
    entries = {item["id"]: item for item in lead.ok("partner", "list")["attempts"]}
    assert entries[2]["continue_reason"] == "superseded by 3"
    assert entries[3]["continue_reason"] == "session not kept"


def test_a_partner_no_longer_free_is_left_out_with_that_reason(project, fake_trello, agents, agent_path, monkeypatch):
    """devin-harness F§6: a partner type refused for its cost is left out of the list and cannot be started."""
    from kankan import boardsettings
    from kankan.config import save_config
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    devin_partner = "devin-swe21-medium"
    project.cfg.agents["partners"] = [devin_partner, CLAUDE_PARTNER]
    save_config(project.paths, project.cfg)
    _, lead = implementer(project, fake_trello, agents)
    monkeypatch.setattr(boardsettings, "cost_refused",
                        lambda project, key, agent_type: key == boardsettings.PARTNERS
                        and agent_type.name == devin_partner)
    listed = lead.ok("partner", "list")
    assert {"type": devin_partner, "reason": "no longer free"} in listed["left_out"]
    assert devin_partner not in [entry["type"] for entry in listed["available"]]
    assert CLAUDE_PARTNER in [entry["type"] for entry in listed["available"]]
    code, envelope = lead.run("partner", "start", "--type", devin_partner, "--brief", "/nonexistent")
    assert code == 41 and envelope["status"] == "usage_error"


def test_a_devin_lead_gives_its_devin_partner_a_brief_for_want_of_a_fork_template(monkeypatch):
    class Devin:
        partner_fork: list[str] = []
        session_env = ""
    assert partners.choose_mode("devin", "devin", Devin(), {}) == ("brief", "no fork template", None)


# ---------------------------------------------------------------------- availability and checks of start (T§5)

def test_list_reports_available_types_left_out_ones_and_limits(project, fake_trello, agents, monkeypatch):
    from kankan import boardsettings
    _, lead = implementer(project, fake_trello, agents)
    listed = lead.ok("partner", "list")
    assert [entry["type"] for entry in listed["available"]] == [CLAUDE_PARTNER, CODEX_PARTNER]
    assert [entry["fork"] for entry in listed["available"]] == [True, False]
    assert listed["left_out"] == [] and listed["skipped"] is None
    assert (listed["max_parallel"], listed["timeout_seconds"]) == (4, 1200)
    monkeypatch.setattr(boardsettings, "check_status",
                        lambda project, agent_type: "needed" if agent_type.harness == "codex" else "rejected")
    listed = lead.ok("partner", "list")
    assert listed["available"] == []
    assert listed["left_out"] == [{"type": CLAUDE_PARTNER, "reason": "model rejected"},
                                  {"type": CODEX_PARTNER, "reason": "model not verified"}]
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", "/nonexistent")
    assert code == 41 and envelope["status"] == "usage_error" and "available: none" in envelope["message"]


def test_list_gives_the_usage_limit_and_logout_of_a_partners_harness(project, fake_trello, agents, monkeypatch):
    """claude-model-checks T§2: a model check's usage limit and a logout leave the harness's partner out."""
    from kankan import boardsettings, login
    _, lead = implementer(project, fake_trello, agents)
    monkeypatch.setattr(boardsettings, "limit_blocks", lambda project: {"claude": {"id": "claude-1", "cause": None}})
    listed = lead.ok("partner", "list")
    assert [entry["type"] for entry in listed["available"]] == [CODEX_PARTNER]
    assert listed["left_out"] == [{"type": CLAUDE_PARTNER, "reason": "usage limit"}]
    monkeypatch.setattr(boardsettings, "limit_blocks", lambda project: {})
    monkeypatch.setattr(login, "out", lambda paths, data=None: ["codex"])
    listed = lead.ok("partner", "list")
    assert listed["left_out"] == [{"type": CODEX_PARTNER, "reason": "logged out"}]


def test_start_refuses_a_bad_brief_and_beyond_the_parallel_limit(project, fake_trello, agents, tmp_path):
    """F§10 test 11: with `partner_max_parallel` 2, a third attempt is refused while two run."""
    write_settings(project.paths.repo, {"partner_max_parallel": 2})
    _, lead = implementer(project, fake_trello, agents)
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", str(tmp_path / "missing.md"))
    assert envelope["status"] == "usage_error" and "readable regular file" in envelope["message"]
    for n in (1, 2):
        lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30", name=f"b{n}"))
    code, envelope = lead.run("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "needs_action" and "partner_max_parallel is 2" in envelope["message"]
    assert lead.ok("partner", "stop", "--id", "1")["attempts"][0]["status"] == "stopped"
    assert lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say x"))["id"] == 3
    lead.ok("partner", "stop", "--all")


def test_concurrent_starts_never_exceed_the_limit(project, fake_trello, agents, tmp_path):
    """T§5: the count and launch of `start` are serialized by the partner lock; `starting` attempts count."""
    import threading
    write_settings(project.paths.repo, {"partner_max_parallel": 1})
    _, lead = implementer(project, fake_trello, agents)
    lead.env()
    ctx = __import__("kankan.agentcmds", fromlist=["context"]).context("partner")
    results = []

    def one(n):
        try:
            results.append(partners.start(ctx, CODEX_PARTNER, brief(tmp_path, "sleep 30", name=f"c{n}"))["id"])
        except Exception as err:  # noqa: BLE001 - the refusal is the expected outcome of one of them
            results.append(getattr(err, "status", err))
    threads = [threading.Thread(target=one, args=(n,)) for n in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(r for r in results if isinstance(r, int)) == [1]
    assert len([r for r in results if not isinstance(r, int)]) == 2
    lead.ok("partner", "stop", "--all")


ITEM = messages.PARTNERS_SKIP_OPTION.format(phase="implementation")
SKIPPED_REASON = messages.PARTNER_SKIPPED_REASON.format(item=ITEM)


def test_a_skipped_item_refuses_start_and_list_reports_it(project, fake_trello, agents, tmp_path):
    """F§10 test 4: with the `Workflow` item ticked the implementer delegates nothing."""
    from tests.test_task_json import workflow_item
    card, lead = implementer(project, fake_trello, agents)
    workflow_item(fake_trello, card, ITEM)
    assert lead.ok("task")["workflow"]["partners"] is False
    assert lead.ok("partner", "list")["skipped"] == SKIPPED_REASON
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "needs_action" and "skip partner in implementation" in envelope["message"]


def test_a_first_list_freezes_the_skip_item_for_the_task(project, fake_trello, agents, tmp_path):
    """T§4: `partner list` run before `task` resolves the ticked item, and an untick after it changes nothing."""
    from tests.test_task_json import workflow_item
    card, lead = implementer(project, fake_trello, agents)
    assert "partners_enabled" not in lead.state().task
    workflow_item(fake_trello, card, ITEM)
    listed = lead.ok("partner", "list")
    assert listed["skipped"] == SKIPPED_REASON and listed["available"] == []
    assert lead.state().task["partners_enabled"] is False
    workflow_item(fake_trello, card, ITEM, ticked=False)
    assert lead.ok("partner", "list")["skipped"] == SKIPPED_REASON
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "needs_action" and "skip partner in implementation" in envelope["message"]


def test_a_choice_frozen_by_an_overlapping_command_wins(project, fake_trello, agents):
    """T§4: a command whose snapshot predates another command's freeze returns the stored value, not its own."""
    from kankan import agentcmds
    from kankan.config_io import project_lock
    _, lead = implementer(project, fake_trello, agents)
    lead.env()
    ctx = agentcmds.context("partner")
    assert "partners_enabled" not in ctx.task
    instancestate.update_state(project.paths, lead.instance, lambda s: s.task.update(partners_enabled=False))
    with project_lock(project.paths):
        card, _, _ = agentcmds.locked_card(ctx, check=False)
    assert partners._enabled(ctx, card) is False


def test_a_first_list_under_hold_freezes_the_choice_and_returns(project, fake_trello, agents):
    """T§5: `list` works with `HOLD` on the card also when it is the command that freezes the choice."""
    card, lead = implementer(project, fake_trello, agents)
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    listed = lead.ok("partner", "list")
    assert listed["skipped"] is None and listed["attempts"] == []
    assert lead.state().task["partners_enabled"] is True


def test_start_after_an_interrupted_preparation_takes_the_next_id(project, fake_trello, agents, tmp_path):
    """T§5: a numbered directory left without a record by an interrupted `start` never blocks later starts."""
    _, lead = implementer(project, fake_trello, agents)
    stale = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    stale.mkdir(parents=True)
    (stale / "brief.md").write_text("half written")
    first = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say a", name="a"))
    second = lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say b", name="b"))
    assert (first["id"], second["id"]) == (2, 3)
    assert [a["id"] for a in lead.ok("partner", "list")["attempts"]] == [2, 3]
    lead.ok("partner", "stop", "--all")


def test_a_usage_limit_fails_the_attempt_and_leaves_the_type_out(project, fake_trello, agents, tmp_path):
    """F§10 test 10: no change to the lead's instance; no further attempt to that type in the task."""
    _, lead = implementer(project, fake_trello, agents)
    before = lead.state()
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "limit"))
    final = wait_final(project, lead)
    assert (final["status"], final["failure"]) == ("failed", "usage_limit")
    listed = lead.ok("partner", "list")
    assert {"type": CODEX_PARTNER, "reason": "usage limit"} in listed["left_out"]
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "usage_error"
    after = lead.state()
    assert (after.launcher_state, after.state, after.limit_episode) == (before.launcher_state, before.state,
                                                                         before.limit_episode)
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "logout", name="b2"))
    assert (wait_final(project, lead, 2)["failure"]) == "logged_out"
    assert lead.ok("partner", "list")["available"] == []


def test_a_type_that_failed_to_start_is_left_out_for_the_task(project, fake_trello, agents, tmp_path):
    """F§7: a partner that fails to start gets no further attempt in the task."""
    _, lead = implementer(project, fake_trello, agents)
    folder = partners.task_dir(project.paths, lead.instance, lead.state().task["id"]) / "1"
    folder.mkdir(parents=True)
    (folder / "attempt.json").write_text(json.dumps({"id": 1, "type": CODEX_PARTNER, "status": "failed",
                                                     "failure": "launch_failed"}))
    assert {"type": CODEX_PARTNER, "reason": "failed to start"} in lead.ok("partner", "list")["left_out"]
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "usage_error"


# ---------------------------------------------------------------------- phases, kinds and releasing commands

def test_partner_is_refused_in_analysis_and_on_question_cards(project, fake_trello, agents):
    from tests.agent_helpers import CODEX
    analysis = fake_trello.add_card(project.cfg.lists["analysis"], "Analyse me", desc="x")
    analyst = agents.activate(analysis, "analysis", name="analysis-codex-1", agent_type=CODEX)
    assert analyst.run("partner", "list")[1]["status"] == "usage_error"
    question = fake_trello.add_card(project.cfg.lists["impl"], "Why?", desc="x")
    asker = agents.activate(question, "impl", name="impl-claude-2", kind="question")
    assert asker.run("partner", "list")[1]["status"] == "usage_error"


@pytest.mark.parametrize("argv", [("done",), ("yield",), ("block", "stuck"), ("ask", "why?"), ("fail", "broken"),
                                  ("teamreview",), ("wait",)])
def test_releasing_and_turn_ending_commands_refuse_while_a_partner_runs(project, fake_trello, agents, tmp_path, argv):
    card, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    if argv == ("yield",):  # only a suspended card is given back, and then only without partners
        fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    code, envelope = lead.run(*argv)
    assert envelope["status"] == "needs_action" and "kankan partner stop --all" in envelope["message"], envelope
    assert lead.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"
    code, envelope = lead.run(*argv)
    assert "kankan partner stop" not in (envelope.get("message") or "")


def test_agent_stops_1_an_unsuspended_yield_is_refused_before_the_partner_check(project, fake_trello, agents,
                                                                               tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    code, envelope = lead.run("yield")
    assert envelope["status"] == "needs_action" and "this card is not suspended" in envelope["message"], envelope
    assert "kankan partner" not in envelope["message"]
    assert [e["instance"] for e in auditlog.read(project.paths) if e["event"] == "yield_refused"] == [lead.instance]
    assert lead.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"  # it was still running


# ---------------------------------------------------------------------- review and integration (partner-tests T§3–§5)

def phase_lead(project, fake_trello, agents, stage, kind="task"):
    """The card and the agent of a review or integration task."""
    title = "Merge branch feature into kankan-agents" if kind == "merge_request" else f"{stage} me"
    card = fake_trello.add_card(project.cfg.lists[stage], title, desc="Build the thing.")
    return card, agents.activate(card, stage, kind=kind)


@pytest.mark.parametrize("kind", ["task", "merge_request"])
@pytest.mark.parametrize("stage", ["review", "integration"])
def test_every_partner_subcommand_works_in_review_and_integration(project, fake_trello, agents, tmp_path, stage, kind):
    _, lead = phase_lead(project, fake_trello, agents, stage, kind)
    listed = lead.ok("partner", "list")
    assert listed["skipped"] is None and CODEX_PARTNER in [t["type"] for t in listed["available"]]
    started = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say ran"))
    # by ID: without one, `wait` watches only the running attempts, and this one may have ended already
    assert lead.ok("partner", "wait", "--id", str(started["id"]))["ended"] == [started["id"]]
    assert wait_final(project, lead)["status"] == "done"
    continued = lead.ok("partner", "continue", "--id", "1", "--brief", brief(tmp_path, "say again", name="next.md"))
    assert continued["continues"] == 1 and wait_final(project, lead, continued["id"])["status"] == "done"
    running = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30", name="b.md"))
    assert lead.ok("partner", "stop", "--id", str(running["id"]))["attempts"][0]["status"] == "stopped"


def test_a_first_list_under_hold_works_in_review(project, fake_trello, agents):
    card, lead = phase_lead(project, fake_trello, agents, "review")
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    listed = lead.ok("partner", "list")
    assert listed["skipped"] is None and lead.state().task["partners_enabled"] is True


@pytest.mark.parametrize("stage", ["review", "integration"])
def test_start_is_refused_naming_the_phases_item_when_it_is_ticked(project, fake_trello, agents, tmp_path, stage):
    from tests.test_task_json import workflow_item
    card = fake_trello.add_card(project.cfg.lists[stage], f"{stage} me", desc="x")
    item = f"skip partner in {stage}"
    workflow_item(fake_trello, card, item)
    lead = agents.activate(card, stage)
    assert lead.ok("task")["workflow"]["partners"] is False
    assert item in lead.ok("partner", "list")["skipped"]
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x"))
    assert envelope["status"] == "needs_action" and f"`{item}`" in envelope["message"]
    assert "skip partner in implementation" not in envelope["message"]


@pytest.mark.parametrize("stage,argv", [
    ("review", ("changes", "--file", "missing.md")),
    ("integration", ("sync",)),
    ("integration", ("verify", "--tested", "0" * 40)),
    ("integration", ("integrate", "--tested", "0" * 40)),
    ("integration", ("tests-failed", "--file", "missing.md"))])
def test_the_new_releasing_commands_refuse_while_a_partner_runs(project, fake_trello, agents, tmp_path, stage, argv):
    """partner-tests T§4: the commands that give the card on or change the tested tip refuse with an active attempt
    and no longer for that reason once it ended; changes and tests-failed then succeed."""
    _, lead = phase_lead(project, fake_trello, agents, stage)
    if argv[0] in ("changes", "tests-failed"):
        report = tmp_path / "report.md"
        report.write_text("Fix the edge case.\n" if argv[0] == "changes" else "Tests failed.\n")
        argv = (argv[0], "--file", str(report))
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    code, envelope = lead.run(*argv)
    assert envelope["status"] == "needs_action" and "kankan partner stop --all" in envelope["message"], envelope
    assert lead.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"
    code, envelope = lead.run(*argv)
    assert "kankan partner stop" not in (envelope.get("message") or "")
    if argv[0] in ("changes", "tests-failed"):
        assert code == 0 and envelope["status"] == "success", envelope
        assert envelope["data"]["stage"] == "impl"


def test_sync_of_a_merge_request_in_implementation_refuses_while_a_partner_runs(project, fake_trello, agents, tmp_path):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Merge branch feature into kankan-agents", desc="x")
    lead = agents.activate(card, "impl", kind="merge_request")
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    code, envelope = lead.run("sync")
    assert envelope["status"] == "needs_action" and "kankan partner stop --all" in envelope["message"], envelope
    lead.ok("partner", "stop", "--all")
    assert "kankan partner stop" not in (lead.run("sync")[1].get("message") or "")


def test_the_prompts_hold_the_test_run_paragraph_and_the_lead_wording(tmp_path):
    """partner-tests T§5: a fresh attempt names the lead as implementer, reviewer or integrator; a continued one keeps
    its own wording and gets the same test-run rules through `PARTNER_RULES`."""
    fresh = partners.prompt_text("brief", tmp_path / "context.md", "the brief")
    assert "the card's implementer, reviewer or integrator" in fresh and "You are not the lead" in fresh
    continued = partners.continue_prompt_text("the follow-up")
    for text in (fresh, continued):
        for phrase in ("change no tracked file", "git status --porcelain", "each failing test", "run it once more",
                       "about time", "expired wait or timeout", "passed deadline",
                       "event that had not happened yet when the test checked", "about unexpected state",
                       "extra or missing process, file, record or value that waiting would not change",
                       "not told by the output", "it does not show whether waiting would have changed what the test found",
                       "quote the values"):
            assert phrase in text, (phrase, text)
    assert "the card's implementer, reviewer or integrator" not in continued


# ---------------------------------------------------------------------- waits (T§7)

class _Cache:
    prompt_cache = {"lifetime_minutes": 60}


def test_wait_seconds_from_an_exact_expiry_an_advanced_estimate_none_and_a_near_expiry(project, monkeypatch):
    from kankan import promptcache
    now = 1_000_000.0
    monkeypatch.setattr(promptcache, "expiry", lambda project, instance, adapter: (now + 3600, True))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == partners.PARTNER_WAIT_MAX
    monkeypatch.setattr(promptcache, "expiry", lambda project, instance, adapter: (now + 300, True))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == 240
    monkeypatch.setattr(promptcache, "expiry", lambda project, instance, adapter: (now + 30, True))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == 0  # the next request refreshes it
    monkeypatch.setattr(promptcache, "expiry", lambda project, instance, adapter: (None, False))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == partners.PARTNER_WAIT_MAX
    instancestate.update_state(project.paths, "impl-claude-1",
                               lambda s: (setattr(s, "turn_ended_at", now - 3500), setattr(s, "partner_command_at", None)))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == 40  # the turn end alone: near
    instancestate.update_state(project.paths, "impl-claude-1", lambda s: setattr(s, "partner_command_at", now - 100))
    assert partners.wait_seconds(project, "impl-claude-1", _Cache(), now) == partners.PARTNER_WAIT_MAX  # advanced


def test_wait_returns_attention_on_hold_and_on_a_suspension(project, fake_trello, agents, tmp_path, monkeypatch):
    """T§7: the lead learns of `HOLD` or a suspension mid-turn; `list`, `wait` and `stop` work under `HOLD`, `start`
    does not."""
    monkeypatch.setattr(partners, "POLL_SECONDS", 0.05)
    card, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "sleep 30"))
    instancestate.update_state(project.paths, lead.instance, lambda s: setattr(s, "suspend_requested", {"r": 1}))
    assert lead.ok("partner", "wait")["attention"] == "suspend"
    instancestate.update_state(project.paths, lead.instance, lambda s: setattr(s, "suspend_requested", None))
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    waited = lead.ok("partner", "wait", "--id", "1")
    assert waited["attention"] == "hold" and waited["ended"] == []
    lead.ok("partner", "list")
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say x", name="b"))
    assert envelope["status"] == "on_hold"
    assert lead.ok("partner", "stop", "--all")["attempts"][0]["status"] == "stopped"


def test_wait_and_stop_name_only_attempts_of_the_task(project, fake_trello, agents):
    _, lead = implementer(project, fake_trello, agents)
    assert lead.run("partner", "wait", "--id", "7")[1]["status"] == "usage_error"
    assert lead.run("partner", "stop")[1]["status"] == "usage_error"
    waited = lead.ok("partner", "wait")  # nothing running: at once
    assert waited["attempts"] == [] and waited["ended"] == []


# ---------------------------------------------------------------------- refusing agent commands (T§9)

def test_every_agent_command_from_a_partner_is_refused_and_changes_nothing(project, fake_trello, agents, monkeypatch):
    """F§10 test 6: by the variable, even with the instance's variables (or `kankan-agent.json`) in place."""
    from kankan import auditlog, cli
    card, lead = implementer(project, fake_trello, agents)
    before = json.dumps(fake_trello.state, sort_keys=True, default=str)
    monkeypatch.setenv(partners.ENV_VAR, f"{lead.instance}/t/1")
    for argv in (("task",), ("note", "hello"), ("done",), ("yield",), ("partner", "list"), ("ask", "x"), ("wait",),
                 ("suite", "status")):
        code, envelope = lead.run(*argv)
        assert (code, envelope["status"]) == (31, "not_owner"), argv
        assert envelope["message"] == messages.PARTNER_COMMAND_REFUSED
    assert json.dumps(fake_trello.state, sort_keys=True, default=str) == before
    refused = [e for e in auditlog.read(project.paths) if e.get("event") == "partner_command_refused"]
    assert [e["command"] for e in refused] == ["task", "note", "done", "yield", "partner", "ask", "wait", "suite"]
    assert cli.main(["status", "--json"]) in (0, 14)  # a user command is not an agent command


def test_a_partner_without_the_variable_is_refused_by_ancestry(project, fake_trello, agents, tmp_path):
    """T§9: a partner that drops `KANKAN_PARTNER` (and the instance's variables) is still refused, though its worktree
    holds the lead's `kankan-agent.json`."""
    _, lead = implementer(project, fake_trello, agents)
    out = tmp_path / "kankan.json"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, f"kankan {out} done"))
    assert wait_final(project, lead)["status"] == "done"
    result = json.loads(out.read_text())
    envelope = json.loads(result["out"].strip().splitlines()[-1])
    assert (result["code"], envelope["status"], envelope["message"]) == (31, "not_owner",
                                                                        messages.PARTNER_COMMAND_REFUSED)
    assert record(project, lead)["status"] == "done"


def test_a_partner_can_run_the_tests_of_kankan(tmp_path):
    """`tests/conftest.py` clears `KANKAN_PARTNER`, so the agent commands of a suite run by a partner are not refused."""
    env = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    env.update({partners.ENV_VAR: "integration-devin-1/t/1", partners.DIR_VAR: str(tmp_path / "attempt")})
    done = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--basetemp", str(tmp_path / "inner"),
         "tests/test_block_resolve.py::test_resolve_without_blocked_merge_says_comment_and_move"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_task_directory_removed_while_it_is_listed_is_skipped(project, monkeypatch):
    """Review 3: another instance's launcher deletes the directory of a task that ended between its discovery and its
    listing; the scans skip it and go on, so the ancestry check still finds a surviving partner's runner."""
    import pathlib
    import shutil
    from kankan import procutil
    monkeypatch.delenv(partners.ENV_VAR, raising=False)
    monkeypatch.setattr(procutil, "ancestors", lambda pid: {4242})
    monkeypatch.setattr(procutil, "start_time", lambda pid: 7 if pid == 4242 else None)
    gone = partners.task_dir(project.paths, "impl-a-ended", "ended")  # sorts before the surviving instance
    kept = partners.task_dir(project.paths, "impl-lead", "live")

    def write(folder, runner):
        (folder / "1").mkdir(parents=True)
        (folder / "1" / "attempt.json").write_text(json.dumps({"id": 1, "status": "running", "runner": runner}))

    write(gone, {"pid": 1, "start": None})
    write(kept, {"pid": 4242, "start": 7})
    original = pathlib.Path.iterdir

    def racing(self):
        if self == gone and self.exists():
            shutil.rmtree(self)  # the cleanup lands right before the enumeration
        return original(self)

    monkeypatch.setattr(pathlib.Path, "iterdir", racing)
    assert [(i, d.parent.name) for i, d, _ in partners.every_attempt(project.paths)] == [("impl-lead", "live")]
    write(gone, {"pid": 1, "start": None})
    assert partners.partner_of_this_process(str(project.paths.repo)) == "impl-lead/live/1"
    assert not gone.exists()
    write(gone, {"pid": 1, "start": None})
    assert partners.attempts(project.paths, "impl-a-ended", "ended") == []
    (gone / "1").mkdir(parents=True)
    assert partners.next_id(gone, []) == 1


def test_a_record_deleted_before_it_is_settled_is_not_active_and_not_recreated(project, monkeypatch):
    """Team review: a scan read an active record whose process is gone, then the cleanup deleted its directory before
    the scan marks it `lost`; it does not count as active and its directory is not recreated by the lock."""
    import shutil
    folder = partners.task_dir(project.paths, "impl-x", "t") / "1"
    folder.mkdir(parents=True)
    record = {"id": 1, "status": "running", "runner": {"pid": 1, "start": None}, "session": None}
    monkeypatch.setattr(partners, "members", lambda r: [])
    shutil.rmtree(folder.parent)
    assert partners._settled(folder, record)["status"] not in partners.ACTIVE
    assert not folder.exists()


@pytest.mark.parametrize("partner_type", [CLAUDE_PARTNER, CODEX_PARTNER])
def test_continue_preserves_reports_and_exposes_chain_in_wait(
        project, fake_trello, agents, tmp_path, monkeypatch, partner_type):
    _, lead = implementer(project, fake_trello, agents)
    home_key = "CLAUDE_CONFIG_DIR" if partner_type == CLAUDE_PARTNER else "CODEX_HOME"
    original_store = tmp_path / "session-store"
    monkeypatch.setenv(home_key, str(original_store))
    started = lead.ok("partner", "start", "--type", partner_type, "--brief",
                      brief(tmp_path, "say first", name="first.md"))
    first = wait_final(project, lead)
    assert first["partner_session"]
    monkeypatch.setenv(home_key, str(tmp_path / "alternate-store"))
    env_file = tmp_path / "continued-env.json"
    continued = lead.ok("partner", "continue", "--id", "1", "--brief",
                        brief(tmp_path, "say second", f"env {env_file}", name="second.md"))
    assert continued["id"] == 2 and continued["continues"] == 1
    waited = lead.ok("partner", "wait", "--id", "2")
    second = wait_final(project, lead, 2)
    assert second["partner_session"] == first["partner_session"]
    assert json.loads(env_file.read_text())[home_key] == str(original_store)
    assert open(started["report"]).read() == "first\n"
    assert open(continued["report"]).read() == "second\n"
    entries = {item["id"]: item for item in waited["attempts"]}
    assert entries[2]["can_continue"] is True
    listed = {item["id"]: item for item in lead.ok("partner", "list")["attempts"]}
    assert listed[1]["can_continue"] is False
    assert "superseded" in listed[1]["continue_reason"]
    assert lead.run("partner", "continue", "--id", "1", "--brief",
                    brief(tmp_path, "say old", name="old.md"))[1]["status"] == "needs_action"
    assert lead.run("partner", "continue", "--id", "999", "--brief",
                    brief(tmp_path, "say unknown", name="unknown.md"))[1]["status"] == "usage_error"


def test_continue_obeys_hold_parallel_limit_and_partner_command_refusal(project, fake_trello, agents, tmp_path):
    write_settings(project.paths.repo, {"partner_max_parallel": 1})
    card, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say first"))
    wait_final(project, lead)
    followup = brief(tmp_path, "say second", name="next.md")
    fake_trello.user_label(card["id"], project.cfg.labels["hold"])
    assert lead.run("partner", "continue", "--id", "1", "--brief", followup)[1]["status"] == "on_hold"
    fake_trello.user_label(card["id"], project.cfg.labels["hold"], add=False)
    active = lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief",
                     brief(tmp_path, "sleep 15", name="running.md"))
    _, envelope = lead.run("partner", "continue", "--id", "1", "--brief", followup)
    assert envelope["status"] == "needs_action" and "partner_max_parallel" in envelope["message"]
    lead.ok("partner", "stop", "--id", str(active["id"]))
    refused = tmp_path / "partner-command.json"
    resumed = lead.ok("partner", "continue", "--id", "1", "--brief",
                      brief(tmp_path, f"kankan {refused} task", name="partner-command.md"))
    assert wait_final(project, lead, resumed["id"])["status"] == "done"
    assert json.loads(json.loads(refused.read_text())["out"])["status"] == "not_owner"


@pytest.mark.parametrize("harness,partner_type,session_env", [
    ("claude", CLAUDE_PARTNER, "CLAUDE_CODE_SESSION_ID"), ("codex", CODEX_PARTNER, "CODEX_THREAD_ID")])
def test_fork_continuation_reuses_only_the_partner_session(project, fake_trello, agents, tmp_path, monkeypatch,
                                                         harness, partner_type, session_env):
    from kankan import tune
    from tests.agent_helpers import CLAUDE, CODEX
    from tests.partner_helpers import templates
    data = templates()
    data["codex"]["partner_fork"] = data["codex"]["partner_continue"] + ["--fork"]
    (project.paths.repo / tune.TUNE_DIR / "agents.json").write_text(json.dumps(data))
    card = fake_trello.add_card(project.cfg.lists["impl"], "Use a fork")
    lead = agents.activate(card, "impl", agent_type=CLAUDE if harness == "claude" else CODEX)
    monkeypatch.setenv(session_env, SESSION)
    started = lead.ok("partner", "start", "--type", partner_type, "--brief", brief(tmp_path, "say start"))
    assert started["mode"] == "fork"
    original = wait_final(project, lead)
    assert original["partner_session"] and original["partner_session"] != SESSION
    lead.ok("partner", "continue", "--id", "1", "--brief", brief(tmp_path, "say continued", name="c.md"))
    assert wait_final(project, lead, 2)["partner_session"] == original["partner_session"]


def test_continue_serializes_the_chain_before_checking_parallel_slots(project, fake_trello, agents, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from kankan import agentcmds
    from kankan.errors import KankanError, Status
    write_settings(project.paths.repo, {"partner_max_parallel": 1})
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say done"))
    wait_final(project, lead)
    followup = brief(tmp_path, "sleep 15", name="slow.md")
    ctx = agentcmds.context("partner")

    def continue_once(_):
        try:
            return partners.continue_attempt(ctx, 1, followup)["id"]
        except KankanError as err:
            return err

    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(continue_once, range(2)))
    assert 2 in replies
    refusal = next(reply for reply in replies if isinstance(reply, KankanError))
    assert refusal.status == Status.NEEDS_ACTION and "active" in refusal.message
    listed = lead.ok("partner", "stop", "--id", "2")["attempts"]
    assert len(listed) == 1 and listed[0]["status"] == "stopped" and listed[0]["can_continue"] is True
    child = lead.ok("partner", "continue", "--id", "2", "--brief", brief(tmp_path, "say third", name="third.md"))
    assert child["id"] == 3 and child["continues"] == 2
    wait_final(project, lead, 3)


def test_teardown_fences_new_attempts_even_before_the_first_partner(project, fake_trello, agents, tmp_path):
    _, lead = implementer(project, fake_trello, agents)
    partners.end_attempts(project.paths, lead.instance, delete_sessions=True)
    _, refused = lead.run("partner", "start", "--type", CLAUDE_PARTNER, "--brief", brief(tmp_path, "say no"))
    assert refused["status"] == "not_owner"


def test_a_paused_harness_is_no_partner(project, fake_trello, agents, tmp_path):
    """global-pause T§5: `partner list` leaves the type out as `paused`, `start` and `continue` refuse it; what ran
    before goes on."""
    from kankan import globalcommands
    _, lead = implementer(project, fake_trello, agents)
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say first", name="first.md"))
    wait_final(project, lead)
    globalcommands.save(project.paths, {"codex": {"always": {"until": None, "name": None}}})
    listed = lead.ok("partner", "list")
    assert [entry["type"] for entry in listed["available"]] == [CLAUDE_PARTNER]
    assert listed["left_out"] == [{"type": CODEX_PARTNER, "reason": "paused"}]
    assert listed["attempts"][0]["can_continue"] is False
    code, envelope = lead.run("partner", "start", "--type", CODEX_PARTNER, "--brief",
                              brief(tmp_path, "say again", name="again.md"))
    assert code == 41 and envelope["status"] == "usage_error"
    code, envelope = lead.run("partner", "continue", "--id", "1", "--brief",
                              brief(tmp_path, "say more", name="more.md"))
    assert envelope["status"] == "needs_action"
    assert len(lead.ok("partner", "list")["attempts"]) == 1
    globalcommands.save(project.paths, {})
    assert lead.ok("partner", "list")["left_out"] == []


# ---------------------------------------------------------------------- the usage reserve (usage-reserve F§5, T§7)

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


def test_a_reserve_that_begins_lets_a_running_partner_finish_and_starts_no_other(project, fake_trello, agents,
                                                                                 tmp_path):
    """usage-reserve F§8 test 16: a Claude partner of a Codex implementer finishes; no other one starts or continues,
    the other partners stay, and after the reserve Claude partners are available again."""
    card = fake_trello.add_card(project.cfg.lists["impl"], "Implement me", desc="Build the thing.")
    lead = agents.activate(card, "impl", agent_type="codex-gpt61sol-medium")
    lead.ok("partner", "start", "--type", CLAUDE_PARTNER, "--brief",
            brief(tmp_path, "sleep 2", "say finished", name="first.md"))
    reset = reading(project, "claude", 85)
    reserve_on(project, "claude")
    listed = lead.ok("partner", "list")
    assert [entry["type"] for entry in listed["available"]] == [CODEX_PARTNER]
    assert listed["left_out"] == [{"type": CLAUDE_PARTNER, "reason": messages.reserved_reason(80, reset - 1800)}]
    assert wait_final(project, lead)["status"] == "done"
    code, envelope = lead.run("partner", "start", "--type", CLAUDE_PARTNER, "--brief",
                              brief(tmp_path, "say again", name="again.md"))
    assert code == 41 and envelope["status"] == "usage_error"
    code, envelope = lead.run("partner", "continue", "--id", "1", "--brief",
                              brief(tmp_path, "say more", name="more.md"))
    assert envelope["status"] == "needs_action"
    lead.ok("partner", "start", "--type", CODEX_PARTNER, "--brief", brief(tmp_path, "say other", name="other.md"))
    assert wait_final(project, lead, 2)["status"] == "done"
    reserve_on(project)
    listed = lead.ok("partner", "list")
    assert listed["left_out"] == []
    assert listed["attempts"][0]["can_continue"] is True


def test_a_used_up_harness_is_no_partner_while_its_reserve_item_is_ticked(project, fake_trello, agents):
    """usage-reserve F§5: left out with the used-up reason; with the item unticked it is offered as before."""
    _, lead = implementer(project, fake_trello, agents)
    reset = reading(project, "codex", 100)
    assert lead.ok("partner", "list")["left_out"] == []
    reserve_on(project, "codex")
    assert lead.ok("partner", "list")["left_out"] == [{"type": CODEX_PARTNER,
                                                      "reason": messages.used_up_reason(reset)}]


def test_a_free_partner_type_ignores_the_reserve_of_its_harness(project, fake_trello, agents, agent_path):
    """usage-reserve F§5: a free model does not use the allowance."""
    from kankan.config import save_config
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    free = "devin-swe21-medium"
    project.cfg.agents["partners"] = [free, CLAUDE_PARTNER]
    save_config(project.paths, project.cfg)
    _, lead = implementer(project, fake_trello, agents)
    reading(project, "devin", 85)
    reserve_on(project, "devin")
    listed = lead.ok("partner", "list")
    assert free in [entry["type"] for entry in listed["available"]]
    assert free not in [entry["type"] for entry in listed["left_out"]]


@pytest.mark.parametrize("harness", ["agy", "agy3p"])
def test_agy_session_cleanup_uses_recorded_home(tmp_path, monkeypatch, harness):
    store = tmp_path / ".gemini" / "antigravity-cli"
    store.mkdir(parents=True)
    observed = {}

    def clean(argv, **kwargs):
        observed.update(argv=argv, env=kwargs["env"])
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(subprocess, "run", clean)
    assert partners.delete_session(harness, SESSION, str(tmp_path), session_store=str(store))
    assert observed["argv"] == ["agy", "conversations", "clean", "--yes", SESSION]
    assert observed["env"]["HOME"] == str(tmp_path)


def test_agy_resume_refusal_is_recognized():
    assert "conversation not found" in partners.RESUME_REFUSALS


@pytest.mark.parametrize("harness", ["agy", "agy3p"])
def test_agy_sessions_are_in_stop_inventory(tmp_path, monkeypatch, harness):
    session = "d2411f69-6c47-4daf-a3b6-a60fe512cd12"
    monkeypatch.setattr(partners, "every_attempt", lambda paths: [
        ("impl-1", tmp_path, {"harness": harness, "partner_session": session})])
    monkeypatch.setattr(partners, "_entries", lambda path: [])
    monkeypatch.setattr(partners, "root", lambda paths: tmp_path)
    assert partners.instances_with_sessions(None) == ["impl-1"]


@pytest.mark.parametrize("partner", ["agy-gemini4hydrogen-medium", "agy3p-opus55-high"])
def test_agy_partner_receives_brief_and_keeps_its_conversation(
        project, fake_trello, agents, agent_path, tmp_path, monkeypatch, partner):
    from kankan.config import save_config
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    project.cfg.agents["partners"] = [partner]
    save_config(project.paths, project.cfg)
    prompt = tmp_path / "captured.json"
    scenario = tmp_path / "agy-partner.json"
    scenario.write_text(json.dumps({"agy": {"stream_response": "agy report", "stream_prompt": str(prompt)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    _, lead = implementer(project, fake_trello, agents)
    first = lead.ok("partner", "start", "--type", partner, "--brief", brief(tmp_path, "agy work"))
    assert first["mode"] == "brief"
    final = wait_final(project, lead)
    assert final["status"] == "done" and final["partner_session"]
    assert open(first["report"]).read() == "agy report"
    content = json.loads(prompt.read_text())["message"]["content"]
    assert "agy work" in content and "context.md" in content
    followup = brief(tmp_path, "agy follow-up", name="agy-followup.md")
    lead.ok("partner", "continue", "--id", "1", "--brief", followup)
    latest = wait_final(project, lead, 2)
    assert latest["status"] == "done" and latest["partner_session"] == final["partner_session"]
    assert "agy follow-up" in json.loads(prompt.read_text())["message"]["content"]


@pytest.mark.parametrize("harness", ["agy", "agy3p"])
def test_agy_partner_session_is_found_in_its_output_without_a_recorded_id(tmp_path, harness):
    """agy-quota-groups T§7: a runner killed before it recorded the ID left it in the log."""
    session = "d2411f69-6c47-4daf-a3b6-a60fe512cd12"
    (tmp_path / "output.log").write_text(json.dumps({"event": "init", "conversation_id": session}) + "\n")
    record = {"harness": harness, "partner_session": None, "session_store": "/store"}
    assert partners.session_ids(tmp_path, record) == {session}
