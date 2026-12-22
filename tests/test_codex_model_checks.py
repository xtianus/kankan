"""Codex model checks (codex-model-checks F§2–§4, T§1–§4): the reading of the three measured outputs of codex-cli
0.178.0 with the shipped adapter, and the sorting of a failed check on the board (usage limit, rejection, logout,
other failure, migration of an old rejection). The fake harness stands in for the account: no live limit."""

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from kankan import adapters, boardconfig, boardsettings, diag, doctor, login, messages
from kankan.adapters import _compile, load_adapter
from kankan.model_catalog import parse_type
from kankan.modelcheck import classify
from tests.helpers import bind_project
from tests.test_model_check_limits import alert_comments, probes, retry_interval_passes
from tests.test_phase_settings import card, has_error, judge, kankan_comments, ticked, up, write_user_adapters

CLAUDE = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
MODEL = "gpt-6.1-sol"
# all four phases and Team Review Agents select the same two combinations: one Claude and one Codex
SHARED = {"phases": {phase: [{"type": CLAUDE, "max": 1}, {"type": CODEX, "max": 1}] for phase in boardconfig.PHASES}}
FIVE = ["Analysis Agents", "Implementation Agents", "Review Agents", "Integration Agents", "Team Review Agents"]

# codex-cli 0.178.0, 17 Dec 2026 (technical §1): each diagnostic is printed twice, the run exits with 1
LIMIT_LINE = ("ERROR: You’ve hit your usage limit. Upgrade to Pro (https://chatgpt.com/explore/pro), visit "
              "https://chatgpt.com/codex/settings/usage to purchase more credits or try again at {reset}.")
MEASURED_RESET = "Dec 19th, 2026 9:01 AM"
LIMIT = "\n".join([LIMIT_LINE.format(reset=MEASURED_RESET)] * 2)
UNKNOWN_LINE = "ERROR: The '{model}' model is not supported when using Codex with a ChatGPT account."
METADATA = "warning: Model metadata for `{model}` not found. Defaulting to fallback metadata; this can degrade performance."
LOGGED_OUT = "Error: Not logged in. Run `codex login` or set CODEX_API_KEY."
# a fixed clock before the measured reset
NOW = datetime(2026, 12, 17, 20, 0, tzinfo=timezone.utc)


def unknown(model: str) -> str:
    return "\n".join([METADATA.format(model=model)] + [UNKNOWN_LINE.format(model=model)] * 2)


def reset_text(moment: datetime) -> str:
    """``moment`` in the form Codex prints it (``Dec 19th, 2026 9:01 AM``)."""
    day = moment.day
    suffix = "th" if 11 <= day % 100 <= 13 else {1: "st", 2: "nd", 3: "rd"}.get(day % 10, "th")
    return f"{moment:%b} {day}{suffix}, {moment.year} {moment.hour % 12 or 12}:{moment.minute:02d} {moment:%p}"


def tomorrow() -> datetime:
    """Tomorrow 09:01 local time: ahead of the real clock, as a reset the probe path keeps."""
    return (datetime.now().astimezone() + timedelta(days=1)).replace(hour=9, minute=1, second=0, microsecond=0)


@pytest.fixture
def codex() -> adapters.Adapter:
    return load_adapter(None, "codex")


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


# ---------------------------------------------------------------- reading a probe's output (T§1, T§2)

def test_the_usage_limit_is_a_limit_with_its_reset_and_neither_logout_nor_rejection(codex):
    probe = classify(codex, LIMIT, MODEL, "high", NOW)
    assert (probe.cause, probe.auth, probe.rejection) == ("usage limit", False, None)
    assert probe.reset == datetime(2026, 12, 19, 9, 1).astimezone()  # the message's time, in local time


def test_the_error_label_alone_is_not_a_limit_word_for_the_screen_but_classify_reads_the_limit(codex):
    line = LIMIT_LINE.format(reset=MEASURED_RESET)
    assert not any(_compile(pattern).search(line) for pattern in codex.limit_lines)
    assert classify(codex, line, MODEL, "high", NOW).cause == "usage limit"


def test_an_unknown_model_is_a_rejection_only_for_the_model_it_names(codex):
    probe = classify(codex, unknown(MODEL), MODEL, "high", NOW)
    assert probe.rejection is not None and MODEL in probe.rejection and "is not supported" in probe.rejection
    assert (probe.cause, probe.auth, probe.reset) == (None, False, None)
    # the same output checked for another model is not that model's rejection
    assert classify(codex, unknown(MODEL), "gpt-6.1-terra", "high", NOW).rejection is None
    # the metadata warning alone rejects nothing
    assert classify(codex, METADATA.format(model=MODEL), MODEL, "high", NOW).rejection is None


def test_a_logout_is_an_authentication_diagnostic_to_confirm(codex):
    probe = classify(codex, LOGGED_OUT, MODEL, "high", NOW)
    assert (probe.auth, probe.cause, probe.rejection) == (True, None, None)
    # an ordinary failure is none of them
    other = classify(codex, "ERROR: stream disconnected before completion", MODEL, "high", NOW)
    assert (other.auth, other.cause, other.rejection) == (False, None, None)


def test_the_login_status_of_a_logged_out_account_is_a_definite_logout(codex):
    assert any(re.search(pattern, "Not logged in", re.I) for pattern in codex.login_check_out)
    assert not any(re.search(pattern, "Logged in using ChatGPT", re.I) for pattern in codex.login_check_out)
    assert codex.login_check_confirms is False


def test_a_partner_run_that_fails_logged_out_is_a_logout_not_an_exit(codex):
    assert adapters.partner_failure(codex, LOGGED_OUT) == "logged_out"
    assert adapters.partner_failure(codex, LIMIT) == "usage_limit"
    assert adapters.partner_failure(codex, unknown(MODEL)) is None


def test_ordinary_screen_text_with_the_logout_message_is_not_a_logged_out_screen(codex):
    ready = "  ← for agents · ? for shortcuts\n› "
    text = "The user asked: not logged in. run codex login\n\n" + ready
    assert adapters.classify(codex, text).state == "ready"
    # the message without the layout of a login dialog is no logout, whether or not the prompt shows
    assert adapters.classify(codex, "not logged in. run codex login").state == "unknown"
    # inside the standalone login dialog the same pattern counts
    dialog = "Welcome to Codex\n  Not logged in. Run `codex login`\n  Press enter to continue"
    assert adapters.classify(codex, dialog).state == "logged_out"


# ---------------------------------------------------------------- the board (F§4)

def scenario_codex(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, **codex: Any) -> None:
    """The fake ``codex`` answers the model check, ``--version`` and ``login status`` as ``codex`` says, and the fake
    ``claude`` passes its checks; the stand-in commands of the test configuration are replaced by the fake harness."""
    path = tmp_path / "codex-scenario.json"
    path.write_text(json.dumps({"codex": codex, "claude": {"version": "2.1.348 (Claude Code)"}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(path))
    home = Path.home()
    write_user_adapters(home, {
        "codex": {"version_command": ["codex", "--version"],
                  "model_check": ["codex", "exec", "{model}", "{effort}"], "model_check_retry_seconds": 3600},
        "claude": {"version_command": ["claude", "--version"],
                   "model_check": ["claude", "-p", "--model", "{model}", "--effort", "{effort}", "Reply OK"]}})


def setup_codex(project, fake, tmp_path, monkeypatch, **codex):
    """The five cards select both combinations; codex-cli is at 0.178.0 and answers the check as ``codex`` says."""
    monkeypatch.setattr(boardsettings, "VERSION_TTL", 0)
    up(project, agents=SHARED, teamreview=[CLAUDE, CODEX])
    judge(project, fake)
    calls, auth = tmp_path / "probes.txt", tmp_path / "auth.txt"
    scenario_codex(tmp_path, monkeypatch, version="codex-cli 0.178.0", probe_calls=str(calls), auth_calls=str(auth),
                   **codex)
    return [card(project, fake, title)["id"] for title in FIVE], calls, auth


def test_usage_limit_pauses_codex_alone_alerts_once_and_recovers_after_the_reset(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """F§4 test 1."""
    fake = fake_trello
    reset = tomorrow()
    message = "\n".join([LIMIT_LINE.format(reset=reset_text(reset))] * 2)
    cards, calls, auth = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=message)
    statuses = boardsettings.run_checks(project)
    assert statuses[CODEX] == "limit" and statuses[CLAUDE] == "ok"
    assert not auth.exists()  # no authentication diagnostic: no login check
    judge(project, fake)
    assert list(boardsettings.limit_blocks(project)) == ["codex"]
    [alert] = alert_comments(project, fake)
    assert "usage limit" in alert and "codex" in alert.lower()
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert not any(kankan_comments(fake, card_id, "rejected") for card_id in cards)
    assert all(ticked(fake, card_id, "codex") == [CODEX] for card_id in cards)
    assert login.out(project.paths) == []
    data = diag.status(project)
    assert list(data["model_check_limits"]) == ["codex"]
    # the retry waits for the stated reset, not for the interval
    entry = next(e for e in json.loads(boardsettings.check_cache_path().read_text())["results"].values()
                 if e["harness"] == "codex")
    assert entry["status"] == "limit" and entry["cause"] == "usage limit"
    assert abs(entry["retry_at"] - reset.timestamp()) < 1
    before = len(probes(calls, MODEL))
    boardsettings.run_checks(project)
    assert len(probes(calls, MODEL)) == before
    # the stated reset has passed: the check passes, the block clears, the ticks are unchanged
    scenario_codex(tmp_path, monkeypatch, version="codex-cli 0.178.0", probe_calls=str(calls))
    retry_interval_passes()
    assert boardsettings.run_checks(project)[CODEX] == "ok"
    judge(project, fake)
    assert boardsettings.limit_blocks(project) == {}
    assert diag.status(project)["model_check_limits"] == {}
    assert all(ticked(fake, card_id, "codex") == [CODEX] for card_id in cards)
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert len(alert_comments(project, fake)) == 1


def test_a_model_codex_does_not_support_sets_the_rejection_comment_and_error(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """F§4 test 2."""
    fake = fake_trello
    cards, _, auth = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=unknown(MODEL))
    statuses = boardsettings.run_checks(project)
    assert statuses[CODEX] == "rejected" and statuses[CLAUDE] == "ok"
    assert not auth.exists()
    judge(project, fake)
    assert all(has_error(project, fake, card_id) for card_id in cards)
    [comment] = kankan_comments(fake, cards[1], "rejected")
    assert "is not supported" in comment and MODEL in comment
    assert boardsettings.limit_blocks(project) == {} and login.out(project.paths) == []
    assert all(ticked(fake, card_id, "codex") == [CODEX] for card_id in cards)
    [line] = [c for c in doctor._check_lines(statuses) if c.name == f"model:{CODEX}"]
    assert line.action == messages.DOCTOR_MODEL_STEP


def test_a_logout_confirmed_by_the_login_status_goes_to_the_login_handling(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """F§4 test 3."""
    fake = fake_trello
    cards, calls, auth = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=LOGGED_OUT,
                                     logged_in=False)
    assert boardsettings.run_checks(project)[CODEX] == "logged_out"
    assert auth.read_text().count("auth") == 1  # `codex login status` ran once
    judge(project, fake)
    assert login.out(project.paths) == ["codex"]
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert not any(kankan_comments(fake, card_id, "rejected") for card_id in cards)


def test_a_logout_message_the_login_status_does_not_confirm_is_retried(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    fake = fake_trello
    cards, calls, auth = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=LOGGED_OUT,
                                     logged_in=True)
    assert boardsettings.run_checks(project)[CODEX] == "failed"
    assert auth.read_text().count("auth") == 1
    judge(project, fake)
    assert login.out(project.paths) == [] and boardsettings.limit_blocks(project) == {}
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    boardsettings.run_checks(project)
    assert len(probes(calls, MODEL)) == 1  # not before the retry interval
    retry_interval_passes()
    boardsettings.run_checks(project)
    assert len(probes(calls, MODEL)) == 2


def test_an_unrecognised_failure_is_retried_without_comment_or_error(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """F§4 test 4."""
    fake = fake_trello
    cards, calls, _ = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1,
                                  probe_message="ERROR: stream disconnected before completion: network error")
    statuses = boardsettings.run_checks(project)
    assert statuses[CODEX] == "failed" and statuses[CLAUDE] == "ok"
    judge(project, fake)
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert not any(kankan_comments(fake, card_id, "rejected") for card_id in cards)
    assert boardsettings.limit_blocks(project) == {} and login.out(project.paths) == []
    boardsettings.run_checks(project)
    assert len(probes(calls, MODEL)) == 1
    retry_interval_passes()
    boardsettings.run_checks(project)
    assert len(probes(calls, MODEL)) == 2


def test_an_old_rejection_is_checked_again_and_its_error_and_comment_go_when_the_check_passes(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home, codex):
    """F§4 test 5 (F§3): the earlier reading cached any failed exit as a rejection, with no format marker."""
    fake = fake_trello
    cards, calls, _ = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=LIMIT)
    # the earlier reading: an adapter without ``model_rejected``
    write_user_adapters(isolated_home, {"codex": {"model_rejected": []}})
    assert boardsettings.run_checks(project)[CODEX] == "rejected"
    judge(project, fake)
    assert all(has_error(project, fake, card_id) for card_id in cards)
    assert all(len(kankan_comments(fake, card_id, "rejected")) == 1 for card_id in cards)
    # the classified reading checks the old rejection again; it passes
    write_user_adapters(isolated_home, {"codex": {"model_rejected": codex.model_rejected}})
    typ = parse_type(CODEX, boardsettings.adapters_for(project))
    assert boardsettings.check_status(project, typ) == "needed"
    scenario_codex(tmp_path, monkeypatch, version="codex-cli 0.178.0", probe_calls=str(calls))
    assert boardsettings.run_checks(project)[CODEX] == "ok"
    judge(project, fake)
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    # a comment already posted stays in the card's history; none is left waiting to be posted
    assert [a for a in boardsettings.load(project).pending if a["kind"] == "comment"] == []
    assert all(ticked(fake, card_id, "codex") == [CODEX] for card_id in cards)


def test_a_codex_result_that_passed_stays_valid_without_a_format_marker(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    setup_codex(project, fake_trello, tmp_path, monkeypatch)
    assert boardsettings.run_checks(project)[CODEX] == "ok"
    path = boardsettings.check_cache_path()
    data = json.loads(path.read_text())
    for entry in data["results"].values():
        entry.pop("format", None)
    path.write_text(json.dumps(data))
    typ = parse_type(CODEX, boardsettings.adapters_for(project))
    assert boardsettings.check_status(project, typ) == "ok"


# ---------------------------------------------------------------- doctor (T§4)

def test_doctor_shows_the_limit_and_the_logout_of_codex_with_the_existing_messages():
    limit, logged_out = doctor._check_lines({CODEX: "limit"}), doctor._check_lines({CODEX: "logged_out"})
    [line] = limit
    assert line.name == f"model:{CODEX}" and line.detail == "model check: usage limit"
    assert line.action == messages.DOCTOR_MODEL_RETRY == "kankan checks again later: nothing to do"
    [line] = logged_out
    assert line.detail == "model check: logged out" and line.action == messages.DOCTOR_MODEL_LOGIN


def test_doctor_reports_the_codex_limit_read_only(project, fake_trello, agent_path, tmp_path, monkeypatch,
                                                  isolated_home):
    message = "\n".join([LIMIT_LINE.format(reset=reset_text(tomorrow()))] * 2)
    setup_codex(project, fake_trello, tmp_path, monkeypatch, probe_exit=1, probe_message=message)
    doctor._setting_cards(project, True, [].append)
    judge(project, fake_trello)
    checks = []
    doctor._setting_cards(project, False, checks.append)
    [line] = [c for c in checks if c.name == f"model:{CODEX}"]
    assert "usage limit" in line.detail and line.action == messages.DOCTOR_MODEL_RETRY


def test_an_old_rejection_comment_not_posted_yet_is_cancelled_when_the_check_passes(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home, codex):
    """F§3: the comment kankan queued for an old rejection is cancelled, not posted, once the new check passes."""
    fake = fake_trello
    cards, calls, _ = setup_codex(project, fake, tmp_path, monkeypatch, probe_exit=1, probe_message=LIMIT)
    write_user_adapters(isolated_home, {"codex": {"model_rejected": []}})
    assert boardsettings.run_checks(project)[CODEX] == "rejected"
    # the judgement records the old rejection, but its feedback is not posted yet
    with monkeypatch.context() as held:
        held.setattr(boardsettings, "drain_actions", lambda project: None)
        judge(project, fake)
    assert [a for a in boardsettings.load(project).pending if a["kind"] == "comment"]
    write_user_adapters(isolated_home, {"codex": {"model_rejected": codex.model_rejected}})
    scenario_codex(tmp_path, monkeypatch, version="codex-cli 0.178.0", probe_calls=str(calls))
    assert boardsettings.run_checks(project)[CODEX] == "ok"
    judge(project, fake)
    assert [a for a in boardsettings.load(project).pending if a["kind"] == "comment"] == []
    assert not any(kankan_comments(fake, card_id, "rejected") for card_id in cards)
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert all(ticked(fake, card_id, "codex") == [CODEX] for card_id in cards)
