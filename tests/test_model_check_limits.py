"""Claude model checks under a usage limit (claude-model-checks F§3, T§1–§4): the reading of a probe's output, the
project's limit episode and its one alert, the recovery on the same version, legacy rejections cleared, confirmed
logouts and explicit rejections after a version change. The fake harness stands in for the account: no live limit."""

import json
import time
from datetime import datetime, timezone

import pytest

from kankan import alerts, boardconfig, boardsettings, diag, doctor, login, messages, teamreview
from kankan.adapters import load_adapter
from kankan.model_catalog import parse_type
from kankan.modelcheck import classify
from tests.helpers import bind_project
from tests.test_phase_settings import (REJECTED_MODEL, card, has_error, judge, kankan_comments, scenario, ticked,
                                       up, write_user_adapters)

OPUS = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
# all four phases and Team Review Agents select the same Claude combination (the incident's configuration)
SHARED = {"phases": {phase: [{"type": OPUS, "max": 1}, {"type": CODEX, "max": 1}] for phase in boardconfig.PHASES}}
FIVE = ["Analysis Agents", "Implementation Agents", "Review Agents", "Integration Agents", "Team Review Agents"]
HAIKU = "claude-haiku55-low"
# Claude Code 2.1.348's output on 15 Dec 2026: an advance sign-in warning, the monthly spend limit and, on the same
# line, the reset of another (5-hour) limit
INCIDENT = (
    "Warning: this sign-in ends between 2026-12-22 and 2026-12-25 (in 7 days at the earliest). Renewing it does not "
    "move those dates. Run claude auth login before then, or use claude setup-token for unattended jobs.\n"
    "You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage?from=cc_cli_limit_message "
    "· your 5-hour limit resets 12:10am (Europe/Rome)")
NOW = datetime(2026, 12, 15, 20, 9, tzinfo=timezone.utc)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def claude():
    return load_adapter(None, "claude")


# ---------------------------------------------------------------- reading a probe's output (T§1)

def test_the_incident_output_is_the_monthly_spend_limit_without_the_other_limits_reset(claude):
    probe = classify(claude, INCIDENT, "claude-opus-5-5", "medium", NOW)
    assert (probe.cause, probe.reset, probe.auth, probe.rejection) == ("monthly spend limit", None, False, None)


def test_a_reset_counts_only_when_stated_for_the_limit_and_ahead(claude):
    own = classify(claude, "Error: You've hit your session limit · resets in 2h", "m", "low", NOW)
    assert own.cause == "session limit" and own.reset is not None and own.reset > NOW
    # a reset on the next line is not tied to the limit
    apart = classify(claude, "You've hit your session limit\nresets in 2h", "m", "low", NOW)
    assert apart.cause == "session limit" and apart.reset is None
    # without a known cause the generic label stands
    generic = classify(claude, "API Error: rate limit exceeded", "m", "low", NOW)
    assert generic.cause == "usage limit"


def test_an_advance_expiry_warning_is_not_an_authentication_diagnostic(claude):
    warning = "⚠ Your login expires in 1 day · run /login to renew"
    assert not classify(claude, f"{warning}\nOK", "m", "low", NOW).auth
    # next to a limit it is still neither a logout nor a rejection
    probe = classify(claude, f"{warning}\nYou've hit your weekly limit", "m", "low", NOW)
    assert (probe.auth, probe.cause, probe.rejection) == (False, "weekly limit", None)
    assert classify(claude, "Not logged in · Please run /login", "m", "low", NOW).auth


def test_explicit_rejections_name_the_selection(claude):
    # Claude Code 2.1.348: an unknown model fails; an unknown effort is ignored with a warning and the run succeeds
    unknown = ("Claude Code doesn't recognize the model \"claude-x-9\", so it assumes a context window of 1m tokens.\n"
               "There's an issue with the selected model (claude-x-9). It may not exist or you may not have access to "
               "it. Run --model to pick a different model.")
    assert classify(claude, unknown, "claude-x-9", "low", NOW).rejection.startswith("There's an issue")
    effort = "Warning: Unknown --effort value 'bogus' — ignoring it and using the default effort.\nOK"
    assert "bogus" in classify(claude, effort, "claude-haiku-5-5", "bogus", NOW).rejection
    # a rejection that names neither the model nor the effort is not this selection's
    assert classify(claude, unknown, "claude-opus-5-5", "low", NOW).rejection is None
    # the context-window warning alone is no rejection (a gateway model id prints it too)
    assert classify(claude, unknown.split("\n")[0], "claude-x-9", "low", NOW).rejection is None


# ---------------------------------------------------------------- the incident on the board (F§3)

def alert_comments(project, fake):
    alerts_card = card(project, fake, boardconfig.ALERTS_TITLE)
    return kankan_comments(fake, alerts_card["id"], messages.ALERT_TITLES["model_check_limit"])


def probes(path, model="claude-opus-5-5"):
    return [line for line in path.read_text().splitlines() if model in line] if path.exists() else []


def setup_incident(project, fake, tmp_path, monkeypatch, isolated_home, partners=None, **claude):
    """The five cards select OPUS; Claude Code is at 2.1.348 and answers the check as ``claude`` says."""
    monkeypatch.setattr(boardsettings, "VERSION_TTL", 0)
    up(project, agents=SHARED, teamreview=[OPUS], partners=partners)
    judge(project, fake)
    calls, auth = tmp_path / "probes.txt", tmp_path / "auth.txt"
    scenario(tmp_path, monkeypatch, version="2.1.348 (Claude Code)", probe_calls=str(calls), auth_calls=str(auth),
             **claude)
    write_user_adapters(isolated_home, {"claude": {"model_check_retry_seconds": 3600}})
    return [card(project, fake, title)["id"] for title in FIVE], calls, auth


def retry_interval_passes():
    """The retry interval of every cached result has passed (a controlled clock for the retries)."""
    path = boardsettings.check_cache_path()
    data = json.loads(path.read_text())
    for entry in data["results"].values():
        if "retry_at" in entry:
            entry["retry_at"] = time.time() - 1
    path.write_text(json.dumps(data))


def test_incident_limit_clears_the_false_rejection_alerts_once_and_recovers_on_the_same_version(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home, claude):
    """F§3 tests 1 and 2."""
    fake = fake_trello
    cards, calls, auth = setup_incident(project, fake, tmp_path, monkeypatch, isolated_home,
                                        probe_exit=1, probe_message=INCIDENT)
    # the earlier reading cached the limit as a rejection and set kankan's Error on the five cards
    write_user_adapters(isolated_home, {"claude": {"model_rejected": []}})
    assert boardsettings.run_checks(project)[OPUS] == "rejected"
    judge(project, fake)
    assert all(has_error(project, fake, card_id) for card_id in cards)
    # an unrelated label and an independent Error cause (two ticks) are kept through the reclassification
    impl, review = cards[1], cards[2]
    unrelated = fake.add_label(project.cfg.board_id, "customer", "green")
    fake.user_label(impl, unrelated["id"])
    [codex_list] = [c for c in fake.state["checklists"].values() if c["idCard"] == review and c["name"] == "codex"]
    for item in codex_list["checkItems"]:
        fake.user_tick_check_item(review, item["id"], True)
    judge(project, fake)
    # the classified reading checks the legacy rejection again: one probe for the shared combination
    write_user_adapters(isolated_home, {"claude": {"model_rejected": claude.model_rejected}})
    opus = parse_type(OPUS, boardsettings.adapters_for(project))
    assert boardsettings.check_status(project, opus) == "needed"
    before = len(probes(calls))
    statuses = boardsettings.run_checks(project)
    assert statuses[OPUS] == "limit" and statuses[CODEX] == "ok"
    assert len(probes(calls)) == before + 1 and not auth.exists()  # no authentication diagnostic: no login check
    judge(project, fake)
    assert [has_error(project, fake, card_id) for card_id in cards] == [False, False, True, False, False]
    assert unrelated["id"] in fake.state["cards"][impl]["idLabels"]
    assert all(ticked(fake, card_id, "claude") == [OPUS] for card_id in cards)
    assert login.out(project.paths) == []
    [alert] = alert_comments(project, fake)
    assert "Claude Code monthly spend limit" in alert and "12:10" not in alert and "sign-in" not in alert
    # status, text and JSON, with no card waiting; team review names the cause; Codex stays eligible
    data = diag.status(project)
    assert data["model_check_limits"]["claude"]["reason"] == "Claude Code monthly spend limit"
    assert "Usage limit: Claude Code monthly spend limit" in diag.status_text(data)
    review_round = teamreview.teammates(project, "codex")
    assert review_round.teammates == []
    assert any("monthly spend limit" in note for note in review_round.notes)
    assert boardsettings.check_status(project, parse_type(CODEX, boardsettings.adapters_for(project))) == "ok"
    # retries on the same version: not before the interval, then one probe each; still one alert, also for a fresh
    # reader of the state
    boardsettings.run_checks(project)
    assert len(probes(calls)) == before + 1
    retry_interval_passes()
    assert boardsettings.run_checks(project)[OPUS] == "limit"
    assert len(probes(calls)) == before + 2
    judge(project, fake)
    boardsettings.record_checks(project)
    assert len(alert_comments(project, fake)) == 1
    # the limit ends: a retry on 2.1.348 passes and the block clears with the same ticks
    scenario(tmp_path, monkeypatch, version="2.1.348 (Claude Code)", probe_calls=str(calls))
    retry_interval_passes()
    assert boardsettings.run_checks(project)[OPUS] == "ok"
    judge(project, fake)
    assert boardsettings.limit_blocks(project) == {}
    assert diag.status(project)["model_check_limits"] == {}
    assert all(ticked(fake, card_id, "claude") == [OPUS] for card_id in cards)
    assert not any(has_error(project, fake, card_id) for card_id in cards if card_id != review)
    # a later episode gets its own alert
    scenario(tmp_path, monkeypatch, version="2.1.349 (Claude Code)", probe_exit=1, probe_message=INCIDENT)
    assert boardsettings.run_checks(project)[OPUS] == "limit"
    judge(project, fake)
    assert len(alert_comments(project, fake)) == 2


def test_explicit_rejection_after_a_version_change_sets_error_with_each_cards_guidance(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """F§3 test 3: the limit episode ends with the rejection; the phases and Team Review describe their impact."""
    fake = fake_trello
    cards, _, _ = setup_incident(project, fake, tmp_path, monkeypatch, isolated_home, partners=[OPUS],
                                 probe_exit=1, probe_message=INCIDENT)
    cards.append(card(project, fake, "Partner Agents")["id"])
    boardsettings.run_checks(project)
    judge(project, fake)
    assert "claude" in boardsettings.limit_blocks(project)
    scenario(tmp_path, monkeypatch, version="2.1.350 (Claude Code)", probe_exit=1, probe_message=REJECTED_MODEL)
    assert boardsettings.run_checks(project)[OPUS] == "rejected"
    judge(project, fake)
    assert boardsettings.limit_blocks(project) == {}
    assert all(has_error(project, fake, card_id) for card_id in cards)
    [phase_comment] = kankan_comments(fake, cards[1], "rejected")
    [team_comment] = kankan_comments(fake, cards[4], "rejected")
    assert REJECTED_MODEL in phase_comment and "takes no new card of this card's phase" in phase_comment
    assert REJECTED_MODEL in team_comment and "Team review skips the claude teammate" in team_comment
    [partner_comment] = kankan_comments(fake, cards[5], "rejected")
    assert "Implementers cannot hand subtasks to the claude partner" in partner_comment
    # an unknown effort is a rejection although the run succeeds
    scenario(tmp_path, monkeypatch, version="2.1.351 (Claude Code)",
             probe_message="Warning: Unknown --effort value 'medium' — ignoring it\nOK")
    assert boardsettings.run_checks(project)[OPUS] == "rejected"


def test_confirmed_logout_goes_to_the_login_handling_and_is_checked_again_after_recovery(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    fake = fake_trello
    cards, calls, auth = setup_incident(project, fake, tmp_path, monkeypatch, isolated_home, probe_exit=1,
                                        probe_message="Not logged in · Please run /login", logged_in=False)
    assert boardsettings.run_checks(project)[OPUS] == "logged_out"
    assert auth.read_text().count("auth") == 1
    judge(project, fake)
    assert login.out(project.paths) == ["claude"]
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    # the existing login handling takes it over, without an instance
    coordinator = login.Coordinator(project, None, lambda *a, **k: None)
    try:
        coordinator.next_card = 0.0
        coordinator.step()
    finally:
        coordinator.cancel()
    [login_card] = [c for c in fake.state["cards"].values()
                    if c["idList"] == project.cfg.lists["kankan"] and c["name"] == "Login" and not c["closed"]]
    assert "claude is logged out" in login_card["desc"] and "None" not in login_card["desc"]
    assert boardsettings.limit_blocks(project) == {}
    # while the login handling holds the block, the logout is not checked again
    retry_interval_passes()
    boardsettings.run_checks(project)
    assert len(probes(calls)) == 1
    time.sleep(1.1)  # the recovery time has a one-second resolution
    assert login.recover(project, "claude", "test", force=True)
    scenario(tmp_path, monkeypatch, version="2.1.348 (Claude Code)", probe_calls=str(calls))
    assert boardsettings.run_checks(project)[OPUS] == "ok"
    judge(project, fake)
    assert login.out(project.paths) == []


def test_an_authentication_diagnostic_the_login_check_does_not_confirm_is_retried(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    cards, calls, auth = setup_incident(project, fake_trello, tmp_path, monkeypatch, isolated_home, probe_exit=1,
                                        probe_message="API Error: OAuth token has expired")
    assert boardsettings.run_checks(project)[OPUS] == "failed"
    assert auth.read_text().count("auth") == 1
    judge(project, fake_trello)
    assert login.out(project.paths) == [] and boardsettings.limit_blocks(project) == {}
    assert not any(has_error(project, fake_trello, card_id) for card_id in cards)
    boardsettings.run_checks(project)
    assert len(probes(calls)) == 1  # not before the retry interval
    retry_interval_passes()
    boardsettings.run_checks(project)
    assert len(probes(calls)) == 2


def test_codex_keeps_its_reading_of_a_failed_check(project, fake_trello, agent_path, tmp_path, monkeypatch,
                                                    isolated_home):
    """T§1: a harness without ``model_rejected`` keeps reading any failed exit as a rejection."""
    up(project, agents=SHARED, teamreview=[OPUS])
    write_user_adapters(isolated_home, {"codex": {"model_check": ["codex", "exec", "{model}", "{effort}"],
                                                  "version_command": ["codex", "--version"]}})
    path = tmp_path / "codex-scenario.json"
    path.write_text(json.dumps({"codex": {"probe_exit": 1, "probe_message": INCIDENT}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(path))
    assert boardsettings.run_checks(project)[CODEX] == "rejected"


def test_a_damaged_episode_record_is_dropped_not_the_settings(project, fake_trello):
    up(project)
    judge(project, fake_trello)
    path = project.paths.kankan_dir / "board-settings.json"
    data = json.loads(path.read_text())
    data["limit_episodes"] = {"claude": "broken", "codex": {"id": "codex-1", "contributors": []}}
    data["limit_counter"] = "x"
    path.write_text(json.dumps(data))
    state = boardsettings.load(project)
    assert state.settings and list(state.limit_episodes) == ["codex"] and state.limit_counter == 0


def test_an_episode_alert_has_its_own_identity(project):
    first = alerts.key("model_check_limit", None, "Claude Code monthly spend limit", "claude-1")
    assert first == alerts.key("model_check_limit", None, "Claude Code weekly limit", "claude-1")
    assert first != alerts.key("model_check_limit", None, "Claude Code monthly spend limit", "claude-2")


def test_a_combination_ticked_only_on_partner_agents_is_checked(project, fake_trello, agent_path, tmp_path,
                                                                 monkeypatch, isolated_home):
    _, calls, _ = setup_incident(project, fake_trello, tmp_path, monkeypatch, isolated_home, partners=[HAIKU])
    assert boardsettings.run_checks(project)[HAIKU] == "ok"
    assert len(probes(calls, "claude-haiku-5-5")) == 1


def test_an_unclassified_timeout_is_kept(project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home):
    """T§2: of the results cached before the classification, only a Claude rejection is checked again."""
    setup_incident(project, fake_trello, tmp_path, monkeypatch, isolated_home)
    boardsettings.run_checks(project)
    path = boardsettings.check_cache_path()
    data = json.loads(path.read_text())
    for entry in data["results"].values():
        entry.pop("format", None)
        entry.update(status="timeout", retry_at=time.time() + 3600)
    path.write_text(json.dumps(data))
    opus = parse_type(OPUS, boardsettings.adapters_for(project))
    assert boardsettings.check_status(project, opus) == "timeout"


def test_doctor_reports_the_limit_read_only_and_clears_the_stale_error_when_fixing(
        project, fake_trello, agent_path, tmp_path, monkeypatch, isolated_home, claude):
    """T§4: without a dispatcher, `doctor --no-fix` reports the classified outcome and writes nothing; `doctor`
    reconciles the fresh outcome and drains the feedback."""
    fake = fake_trello
    cards, calls, _ = setup_incident(project, fake, tmp_path, monkeypatch, isolated_home,
                                     probe_exit=1, probe_message=INCIDENT)
    write_user_adapters(isolated_home, {"claude": {"model_rejected": []}})
    boardsettings.run_checks(project)
    judge(project, fake)
    assert all(has_error(project, fake, card_id) for card_id in cards)
    write_user_adapters(isolated_home, {"claude": {"model_rejected": claude.model_rejected}})
    probed = len(probes(calls))
    checks = doctor._setting_cards(project, fix=False)
    assert any(c.name == f"model:{OPUS}" and "needed" in c.detail for c in checks)
    assert len(probes(calls)) == probed and all(has_error(project, fake, card_id) for card_id in cards)
    checks = doctor._setting_cards(project, fix=True)
    assert len(probes(calls)) == probed + 1
    assert not any(has_error(project, fake, card_id) for card_id in cards)
    assert len(alert_comments(project, fake)) == 1
    checks = doctor._setting_cards(project, fix=False)
    [line] = [c for c in checks if c.name == f"model:{OPUS}"]
    assert "usage limit" in line.detail and line.action == messages.DOCTOR_MODEL_RETRY
    assert len(probes(calls)) == probed + 1
