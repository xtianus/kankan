"""Turbo mode (turbo-mode F, T): polling interval math, config ceiling, HTTP 429 auto-disable,
board-action and Power-Up inactivity detection, Global Commands reconciliation, and status output."""

from __future__ import annotations

import io
import json
import math
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from kankan import (adapters, agents_up, auditlog, boardsettings, cards, clock, diag, doctor, fastpoll,
                    globalcommands as gc, init, login, messages, settings_setup, stopall, trello as trello_mod,
                    tune, turbo, usage)
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.project import Project
from kankan.trello import RateLimitEvent, TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN
from tests.helpers import bind_project


def _offer(monkeypatch, **offered):
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: offered)


@pytest.fixture
def env(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    base = datetime.now(timezone.utc).replace(microsecond=0).timestamp()
    now = [base]
    mono = [1000.0]
    resets = {"claude": {"short": ("5h", base + 3600, 50)}}
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(now[0], timezone.utc))
    monkeypatch.setattr(clock, "monotonic", lambda: mono[0])
    monkeypatch.setattr(clock, "sleep", lambda s: mono.__setitem__(0, mono[0] + max(0.0, s)))
    _offer(monkeypatch, claude=adapters.load_adapter(git_repo, "claude"))
    monkeypatch.setattr(usage, "resets", lambda project: resets)

    def advance(seconds: float) -> None:
        now[0] += seconds
        mono[0] += seconds
        fake_trello.pass_time(seconds)

    yield SimpleNamespace(
        project=project,
        fake=fake_trello,
        repo=git_repo,
        now=now,
        mono=mono,
        resets=resets,
        advance=advance,
    )
    gc._started.discard(str(project.paths.kankan_dir))
    turbo._last_observed.pop(str(project.paths.kankan_dir), None)
    turbo._malformed_logged.discard(str(turbo._path(project)))


def _run(env) -> None:
    gc.run(env.project, env.project.board.snapshot(LIVE))


def _restart(env) -> Project:
    gc._started.discard(str(env.project.paths.kankan_dir))
    turbo._last_observed.pop(str(env.project.paths.kankan_dir), None)
    env.project = Project.open(env.repo)
    return env.project


def _set_local(env, key: str, value: object) -> None:
    text = ("yes" if value else "no") if isinstance(value, bool) else str(value)
    tune.write_value(env.repo / tune.TUNE_DIR / tune.LOCAL_FILE, key, text)


def _remove_local(env, key: str) -> None:
    path = env.repo / tune.TUNE_DIR / tune.LOCAL_FILE
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    kept = [line for line in lines if not line.lstrip().startswith(f"{key}=")]
    path.write_text("".join(kept), encoding="utf-8")


def _state(env) -> dict[str, Any]:
    path = turbo._path(env.project)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _write_state(env, data: dict[str, Any]) -> None:
    turbo._save(env.project, data)


def _global_cards(env) -> list[dict[str, Any]]:
    return [c for c in env.fake.state["cards"].values()
            if c["idList"] == env.project.cfg.lists["kankan"]
            and c["name"] == "Global Commands" and not c["closed"]]


def _global_card(env) -> dict[str, Any]:
    found = _global_cards(env)
    assert len(found) == 1, f"expected 1 open Global Commands card, got {len(found)}"
    return found[0]


def _items(env) -> list[trello_mod.CheckItem]:
    card = env.project.board.card(_global_card(env)["id"], LIVE)
    return [item for checklist in card.checklists if checklist.name == "Commands" for item in checklist.items]


def _turbo_items(env) -> list[trello_mod.CheckItem]:
    return [item for item in _items(env) if turbo.matches_item(item.name)]


def _turbo_item(env) -> trello_mod.CheckItem:
    found = _turbo_items(env)
    assert len(found) == 1, f"expected 1 turbo item, got {[i.name for i in found]}"
    return found[0]


def _tick_turbo(env, ticked: bool = True, *, item_id: str | None = None, member_id: str | None = None) -> None:
    card_id = _global_card(env)["id"]
    target_id = item_id or _turbo_item(env).id
    env.fake.user_tick_check_item(card_id, target_id, ticked, member_id=member_id)


def _comments(env) -> list[str]:
    return env.fake.card_comments(_global_card(env)["id"])


def _events(env, name: str) -> list[dict[str, Any]]:
    return [entry for entry in auditlog.read(env.project.paths) if entry.get("event") == name]


def _trigger_429(env, *, method: str = "GET", path_regex: str | None = None, retry_after: object = "5") -> None:
    pattern = path_regex or f"^/1/boards/{env.project.cfg.board_id}$"
    env.fake.inject(method, pattern, "429", times=1, retry_after=retry_after)
    env.project.board.snapshot(LIVE)


def _iso_at(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _set_plugin_raw(env, value: dict[str, Any], *, plugin_id: str = "kankan-pu",
                    scope: str = "board", access: str = "shared") -> None:
    env.fake.set_board_plugin_data(env.project.cfg.board_id, plugin_id, value, scope=scope, access=access)


def _pause_for_idle(env, minutes: int = 30) -> None:
    env.advance(minutes * 60)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete"
    assert item.name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)


# ---------------------------------------------------------------------- scenario 1: default enabled & upgrade

def test_init_creates_global_card_only_and_first_cycle_adds_ticked_item_first(env):
    done = settings_setup.ensure_global_card(env.project, write=True)
    assert done is not None
    card = _global_card(env)
    assert card["desc"] == messages.GLOBAL_DESC
    assert "within one polling cycle" in card["desc"]
    assert "within about half a minute" not in card["desc"]
    assert _items(env) == []

    # Before first run, turbo defaults to active on a new board
    assert turbo.poll_interval(env.project, "poll_seconds") == 20
    assert turbo.poll_interval(env.project, "wait_poll_seconds") == 6
    assert turbo.poll_interval(env.project, "settings_poll_seconds") == 6
    assert turbo.poll_interval(env.project, "fast_poll_seconds") == 1
    assert turbo.poll_interval(env.project, "fast_window_seconds") == 60
    assert turbo.poll_interval(env.project, "login_poll_minutes") == 2

    _run(env)
    items = _items(env)
    assert items[0].name == turbo.TURBO_NAME_ON
    assert items[0].state == "complete"
    assert items[1].name.startswith("pause claude")
    assert any(item.name.startswith("reserve claude") for item in items[1:])

    # Invalid values fall back to defaults and are reported by doctor and status
    _set_local(env, "turbo_mode", "maybe")
    _set_local(env, "turbo_idle_minutes", "-5")
    assert env.project.settings.get("turbo_mode") is True
    assert env.project.settings.get("turbo_idle_minutes") == 30
    st = diag.status(env.project)
    assert any("turbo_mode" in p for p in st["settings_problems"])
    assert any("turbo_idle_minutes" in p for p in st["settings_problems"])
    checks = doctor.run(env.repo, fix=False, online=True)
    joined = "\n".join(c.detail for c in checks)
    assert "turbo_mode" in joined and "turbo_idle_minutes" in joined


def test_upgrade_adds_item_and_doctor_updates_description_and_settings(env):
    old_desc = "Old description. It takes effect within about half a minute, while kankan is running."
    card = env.fake.add_card(env.project.cfg.lists["kankan"], "Global Commands", desc=old_desc)
    checklist = env.project.trello.create_checklist(card["id"], "Commands")
    env.project.trello.create_check_item(checklist.id, "pause claude", False, 16384.0, card_id=card["id"])

    cfg_path = env.repo / tune.TUNE_DIR / tune.COMMITTED_FILE
    local_path = env.repo / tune.TUNE_DIR / tune.LOCAL_FILE
    for path in (cfg_path, local_path):
        filtered = "\n".join(
            line for line in path.read_text(encoding="utf-8").splitlines()
            if "turbo_mode" not in line and "turbo_idle_minutes" not in line
        ) + "\n"
        path.write_text(filtered, encoding="utf-8")

    # Report-only doctor changes nothing
    before_cfg = cfg_path.read_text(encoding="utf-8")
    before_local = local_path.read_text(encoding="utf-8")
    doctor.run(env.repo, fix=False, online=True)
    assert _global_card(env)["desc"] == old_desc
    assert cfg_path.read_text(encoding="utf-8") == before_cfg
    assert local_path.read_text(encoding="utf-8") == before_local

    # Doctor with fix=True updates description and both properties files
    doctor.run(env.repo, fix=True, online=True)
    assert _global_card(env)["desc"] == messages.GLOBAL_DESC
    for path in (cfg_path, local_path):
        content = path.read_text(encoding="utf-8")
        assert "turbo_mode" in content and "turbo_idle_minutes" in content

    # Starting kankan adds ticked turbo item at index 0 above existing pause item
    _run(env)
    items = _items(env)
    assert items[0].name == turbo.TURBO_NAME_ON
    assert items[0].state == "complete"
    assert items[1].name == "pause claude"
    assert items[0].pos < items[1].pos


# ---------------------------------------------------------------------- scenario 2: floor math, timeouts, fast-poll

@pytest.mark.parametrize("key, configured, expected", [
    ("poll_seconds", 60, 20),
    ("wait_poll_seconds", 20, 6),
    ("settings_poll_seconds", 20, 6),
    ("fast_poll_seconds", 3, 1),
    ("poll_seconds", 5, 1),
    ("poll_seconds", 10, 3),
    ("fast_poll_seconds", 1, 1),
    ("fast_poll_seconds", 2, 1),
])
def test_poll_interval_math_and_non_polling_exclusions(env, monkeypatch, key, configured, expected):
    _set_local(env, key, configured)
    assert turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, key) == expected

    # When disabled, configured value is returned
    _set_local(env, "turbo_mode", False)
    assert turbo.poll_interval(env.project, key) == configured
    _set_local(env, "turbo_mode", True)

    # Non-polling keys are never reduced
    _set_local(env, "idle_exit_minutes", 5)
    non_polling = (
        "fast_window_seconds", "idle_ready_minutes", "idle_exit_minutes",
        "screen_blocked_minutes", "ready_settle_seconds", "harness_ready_seconds", "write_quiet_seconds",
        "teamreview_timeout_minutes", "partner_timeout_minutes", "login_attempt_minutes", "login_probe_seconds",
        "alert_min_interval_minutes", "test_timeout", "login_poll_minutes",
    )
    assert "trello_timeout" not in turbo.POLL_KEYS
    for other in non_polling:
        assert other not in turbo.POLL_KEYS
        assert turbo.poll_interval(env.project, other) == env.project.settings.get(other)

    # fast-poll duration, horizon, failed back-off, login poll, and stopall/agents_up slack use configured values
    _set_local(env, "poll_seconds", 60)
    _set_local(env, "wait_poll_seconds", 20)
    _set_local(env, "settings_poll_seconds", 20)
    _set_local(env, "fast_window_seconds", 60)
    assert fastpoll._duration(env.project) == 60
    assert fastpoll._horizon(env.project, 60) == 60 + 20 + 20
    monkeypatch.setattr(time, "time", lambda: env.now[0])
    fastpoll.failed(env.project, KankanError(Status.NETWORK_ERROR, "boom"))
    fp_state = fastpoll._load(env.project)
    assert fp_state["backoff_until"] == pytest.approx(env.now[0] + 20)
    monkeypatch.delenv("KANKAN_LOGIN_POLL_SECONDS", raising=False)
    assert login.poll_seconds(env.project) == float(env.project.settings.get("login_poll_minutes") * 60)
    assert stopall.DISPATCHER_SLACK_SECONDS == 60.0
    assert agents_up.CYCLE_SLACK_SECONDS == 90.0

    # diag.reconcile keeps 2 * configured poll_seconds (120 s), not 2 * turbo (40 s), for staleness grace
    card = env.fake.add_card(env.project.cfg.lists["review"], "Moved card")
    recent_updated = clock.now() - timedelta(seconds=90)
    from kankan.refstore import Create, card_ref
    blob = env.project.refs.write_blob(
        cards.Record(card=card["id"], short=card["shortLink"], stage="impl",
                     updated=clock.iso(recent_updated)).to_dict())
    assert env.project.refs.transaction([Create(card_ref(card["id"]), blob)])
    issues = diag.reconcile(env.project, fix=False)
    assert not any(i.kind == "malformed_record" for i in issues)
    assert not any(i.kind == "record_list_mismatch" and i.subject == card["id"] for i in issues)
    env.advance(31)
    issues = diag.reconcile(env.project, fix=False)
    assert any(i.kind == "record_list_mismatch" and i.subject == card["id"] for i in issues)


def test_open_fast_poll_window_keeps_remaining_duration_across_pause_and_disable(env, monkeypatch):
    _run(env)
    _set_local(env, "fast_window_seconds", 60)
    _set_local(env, "fast_poll_seconds", 3)
    card_id = _global_card(env)["id"]
    noticed = env.now[0]
    fastpoll._save(env.project, {
        "cursor": "", "read_at": noticed, "backoff_until": None, "failing": False, "unsupported": None,
        "windows": {card_id: {"kind": fastpoll.SETTINGS, "name": "Global Commands", "noticed_at": noticed}},
    })
    monkeypatch.setattr(time, "time", lambda: env.now[0])

    # Active: 60 s window, 1 s effective interval
    assert turbo.poll_interval(env.project, "fast_poll_seconds") == 1
    assert fastpoll._interval(env.project) == 1
    assert fastpoll.windows(env.project)[0].expires_at == pytest.approx(noticed + 60)

    # Advance 20 s and pause for inactivity -> still 40 s remaining, effective interval returns to 3 s
    env.advance(20)
    state = _state(env)
    state["last_activity_at"] = env.now[0] - 30 * 60
    _write_state(env, state)
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "fast_poll_seconds") == 3
    assert fastpoll._interval(env.project) == 3
    assert fastpoll.windows(env.project)[0].expires_at - env.now[0] == pytest.approx(40)

    # Disable via user untick -> still 40 s remaining and horizon unchanged
    _tick_turbo(env, False)
    _run(env)
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "fast_poll_seconds") == 3
    assert fastpoll._interval(env.project) == 3
    assert fastpoll.windows(env.project)[0].expires_at - env.now[0] == pytest.approx(40)
    assert fastpoll._horizon(env.project, 60) == 100


# ---------------------------------------------------------------------- scenario 3: manual toggle

def test_manual_toggle_persists_across_restart(env):
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)

    _tick_turbo(env, False)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "incomplete" and item.name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 60

    _restart(env)
    _run(env)
    assert not turbo.is_active(env.project)
    assert _turbo_item(env).state == "incomplete"

    _tick_turbo(env, True)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 20


# ---------------------------------------------------------------------- scenarios 4 & 5: config ceiling

def test_config_ceiling_silent_untick_and_single_plain_comment_per_tick(env, monkeypatch):
    _run(env)
    assert turbo.is_active(env.project)

    # Initial untick fails transiently -> no false refusal comment on retry!
    _set_local(env, "turbo_mode", False)
    orig_set = env.project.trello.set_check_item

    def fail_set(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "injected transient refusal")

    monkeypatch.setattr(env.project.trello, "set_check_item", fail_set)
    _run(env)
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 60
    assert _turbo_item(env).state == "complete"
    assert _comments(env) == []

    # Retry succeeds silently
    monkeypatch.setattr(env.project.trello, "set_check_item", orig_set)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF
    assert _comments(env) == []

    # User ticks while turbo_mode=no; first untick fails transiently, then succeeds after restart -> 1 plain comment
    env.advance(1)
    _tick_turbo(env, True)
    monkeypatch.setattr(env.project.trello, "set_check_item", fail_set)
    _run(env)
    assert len(_comments(env)) == 1
    comment = _comments(env)[0]
    assert "kankan.tune/config.local.properties" in comment
    assert "@" not in comment

    # Subsequent poll while still failing and after restart does not duplicate
    _run(env)
    _restart(env)
    _run(env)
    assert len(_comments(env)) == 1
    assert _turbo_item(env).state == "incomplete"

    # Second deliberate tick after untick posts one new comment
    env.advance(1)
    _tick_turbo(env, True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 2


def test_config_ceiling_pending_list_preserves_earlier_comment(env):
    _run(env)
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _turbo_item(env).state == "incomplete"

    # First refusal comment fails transiently (500), untick succeeds
    env.fake.inject("POST", "/actions/comments", "500", times=20)
    env.advance(1)
    _tick_turbo(env, True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_state(env)["ceiling_refusals"]) == 1

    # Second distinct tick arrives while first comment is still pending
    env.advance(1)
    _tick_turbo(env, True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    refusals = _state(env)["ceiling_refusals"]
    assert len(refusals) == 2
    assert refusals[0]["op_id"] != refusals[1]["op_id"]

    # Recover comment endpoint -> both refusal comments are posted once each
    env.fake.faults.clear()
    _run(env)
    comments = _comments(env)
    assert len(comments) == 2
    assert all(trello_mod.marker(r["op_id"]) in "\n".join(comments) for r in refusals)
    assert _state(env)["ceiling_refusals"] == []
    assert len(_state(env)["handled_refusal_ids"]) == 2


def test_config_ceiling_restoration_evaluates_elapsed_inactivity(env):
    _run(env)
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _turbo_item(env).state == "incomplete"

    # Restore within turbo_idle_minutes (by removing local override) -> active green ticked
    env.advance(5 * 60)
    _remove_local(env, "turbo_mode")
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)

    # Flip no, wait > 30 min, flip yes -> ticked AND paused (red)
    _set_local(env, "turbo_mode", False)
    _run(env)
    env.advance(35 * 60)
    _set_local(env, "turbo_mode", True)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)

    # Human activity wakes the restored paused turbo mode
    env.fake.user_comment(_global_card(env)["id"], "back online")
    env.advance(60)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)

    # Ceiling flipped yes -> no -> yes while kankan list is archived (tick_without_card) restores ticked card
    kankan_list_id = env.project.cfg.lists["kankan"]
    env.fake.state["lists"][kankan_list_id]["closed"] = True
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _state(env)["ceiling_active"] is True
    _set_local(env, "turbo_mode", True)
    _run(env)
    assert _state(env)["restore_tick"] is True
    env.fake.state["lists"][kankan_list_id]["closed"] = False
    _run(env)
    assert _turbo_item(env).state == "complete"


def test_config_ceiling_initial_untick_missing_card_no_false_refusal(env):
    _run(env)
    kankan_list_id = env.project.cfg.lists["kankan"]
    env.fake.state["lists"][kankan_list_id]["closed"] = True

    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _state(env)["ceiling_active"] is True
    assert _state(env)["ceiling_entered_at"] is not None

    # Reopen list with the still-ticked card (tick predates ceiling entry) -> silent untick, no refusal comment
    env.fake.state["lists"][kankan_list_id]["closed"] = False
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert _comments(env) == []


def test_config_ceiling_respects_prior_user_untick_and_rate_limit(env):
    _run(env)
    # 1. Prior manual untick
    _tick_turbo(env, False)
    _run(env)
    _set_local(env, "turbo_mode", False)
    _run(env)
    env.advance(1)
    _tick_turbo(env, True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 1
    assert _state(env)["board_enabled"] is False

    _set_local(env, "turbo_mode", True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)

    # 2. Prior HTTP 429 disable
    _tick_turbo(env, True)
    _run(env)
    assert turbo.is_active(env.project)
    _trigger_429(env, retry_after="0")
    _run(env)
    assert _state(env)["rate_limit"] is not None
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert turbo.status_entry(env.project)["reason"] == "config"
    env.advance(1)
    _tick_turbo(env, True)
    _run(env)
    _set_local(env, "turbo_mode", True)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert turbo.status_entry(env.project)["reason"] == "rate_limit"


def test_fresh_board_started_with_turbo_mode_no(env):
    _set_local(env, "turbo_mode", False)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "incomplete" and item.name == turbo.TURBO_NAME_OFF
    assert _state(env)["board_enabled"] is True
    assert _comments(env) == []

    _set_local(env, "turbo_mode", True)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)


# ---------------------------------------------------------------------- scenario 6: HTTP 429 auto-disable

@pytest.mark.parametrize("mode", ["active", "paused"])
def test_rate_limit_disables_active_and_paused_with_comment(env, mode):
    _run(env)
    if mode == "paused":
        _pause_for_idle(env)

    # HTTP 429 whose retry succeeds with 200
    _trigger_429(env, retry_after="5")
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 60
    rl = _state(env)["rate_limit"]
    assert rl is not None and rl["pending_untick"] is True and rl["pending_comment"] is True

    # Respects Retry-After backoff: no untick or comment while retry_until is in the future
    env.advance(2)
    before = len(env.fake.requests)
    _run(env)
    assert [r for r in env.fake.requests[before:] if r[0] in ("POST", "PUT")] == []
    assert _turbo_item(env).state == "complete"
    assert _comments(env) == []

    # Once Retry-After passes, unticks, renames to red, posts 1 comment mentioning admin
    env.advance(4)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "incomplete" and item.name == turbo.TURBO_NAME_OFF
    rl_comments = [c for c in _comments(env) if "HTTP 429" in c]
    assert len(rl_comments) == 1
    body = rl_comments[0]
    assert "@boardowner" in body
    assert f"GET /1/boards/{env.project.cfg.board_id}" in body
    assert KEY not in body and TOKEN not in body
    assert messages.local_time(rl["at"]) in body
    assert "Retry-After" in body and "5" in body
    assert "Enable turbo mode" in body
    assert "turbo_mode=no" in body

    # Further 429 while already disabled posts no extra comment
    _trigger_429(env, retry_after="1")
    _run(env)
    assert len([c for c in _comments(env) if "HTTP 429" in c]) == 1

    # Restart and human board activity never re-enable
    _restart(env)
    env.fake.user_comment(_global_card(env)["id"], "human activity")
    env.advance(60)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert not turbo.is_active(env.project)

    # User re-ticks -> active again -> subsequent 429 creates a new event & comment
    first_op = _state(env)["rate_limit"]["op_id"]
    _tick_turbo(env, True)
    _run(env)
    assert turbo.is_active(env.project)
    _trigger_429(env, retry_after=None)
    _run(env)
    rl_comments = [c for c in _comments(env) if "HTTP 429" in c]
    assert len(rl_comments) == 2
    assert _state(env)["rate_limit"]["op_id"] != first_op
    assert "Retry-After" not in rl_comments[1]


def test_rate_limit_comment_notifies_card_members_when_joined(env):
    _run(env)
    alice = env.fake.add_member("alice")
    env.fake.add_board_member(env.project.fake_board["id"], alice, "normal")
    env.fake.user_add_card_member(_global_card(env)["id"], alice["id"])

    _trigger_429(env, retry_after="0")
    _run(env)
    comments = _comments(env)
    assert len(comments) == 1
    # When a card has members, Trello notifies them directly so notify.with_mention adds no @ mention
    assert "@boardowner" not in comments[0]
    assert "@alice" not in comments[0]
    assert "HTTP 429" in comments[0]


def test_rate_limit_redacts_query_and_percent_encoded_secrets(env):
    _run(env)
    encoded_key = quote(KEY, safe="")
    encoded_token = quote(TOKEN, safe="")
    dirty_path = f"/1/cards/{encoded_key}/{encoded_token}?key={KEY}&token={TOKEN}"
    env.project.trello._report_rate_limit("PUT", dirty_path, 3.0)

    rl = _state(env)["rate_limit"]
    assert rl["method"] == "PUT"
    assert "?" not in rl["path"]
    assert KEY not in rl["path"] and TOKEN not in rl["path"]
    assert encoded_key not in rl["path"] and encoded_token not in rl["path"]
    assert "[redacted]" in rl["path"]

    env.advance(4)
    _run(env)
    comment = _comments(env)[0]
    assert KEY not in comment and TOKEN not in comment
    assert encoded_key not in comment and encoded_token not in comment
    assert "?" not in comment


def test_rate_limit_download_same_origin_vs_third_party_redirect(env):
    _run(env)
    card_id = _global_card(env)["id"]
    att = env.fake.upload(card_id, "a.bin", b"hello")
    target = env.fake.upload(card_id, "b.bin", b"hello")
    api_path = f"/1/cards/{card_id}/attachments/{att['id']}/download/{att['name']}"
    counts = {"429": 0}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if counts["429"] == 0:
                counts["429"] += 1
                self.send_response(429)
                self.send_header("Retry-After", "1")
                self.send_header("Content-Length", "0")
                self.end_headers()
            else:
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"hello")

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        other_origin = f"http://localhost:{server.server_address[1]}"
        env.fake.redirect_download(att["id"], other_origin + "/cdn/a.bin")
        out = io.BytesIO()
        assert env.project.trello.download(api_path, out, 10**6, clock.monotonic() + 15.0) == 5
        assert counts["429"] == 1
        assert turbo.is_active(env.project)
        assert _state(env)["rate_limit"] is None

        # Same-origin attachment download 429 disables turbo mode immediately
        target_path = f"/1/cards/{card_id}/attachments/{target['id']}/download/{target['name']}"
        env.fake.inject("GET", f"/attachments/{target['id']}/download/", "429", times=1, retry_after="2")
        out = io.BytesIO()
        assert env.project.trello.download(target_path, out, 10**6, clock.monotonic() + 15.0) == 5
        assert not turbo.is_active(env.project)
        assert _state(env)["rate_limit"]["path"] == target_path
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------- scenario 7: races, concurrency, unavailable

def test_rate_limit_concurrent_threads_single_event_and_comment(env):
    _run(env)
    barrier = threading.Barrier(8)
    errors: list[Exception] = []

    def worker(idx: int) -> None:
        try:
            barrier.wait(timeout=5)
            turbo.on_rate_limit(env.project, RateLimitEvent("GET", f"/1/cards/c{idx}", 1.0))
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert errors == []
    assert _state(env)["rate_limit"] is not None
    assert len(_events(env, "turbo_rate_limited")) == 1

    env.advance(2)
    _run(env)
    assert len(_comments(env)) == 1


def test_rate_limit_stale_tick_ignored_while_untick_pending(env, monkeypatch):
    _run(env)
    _trigger_429(env, retry_after="10")
    assert _turbo_item(env).state == "complete"

    # During backoff, ticked box is ignored
    _run(env)
    assert not turbo.is_active(env.project)
    assert _state(env)["rate_limit"]["pending_untick"] is True

    # After backoff, untick fails transiently and kankan restarts -> still ignored
    env.advance(11)
    orig_set = env.project.trello.set_check_item

    def fail_set(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "refused")

    monkeypatch.setattr(env.project.trello, "set_check_item", fail_set)
    _run(env)
    _restart(env)
    assert not turbo.is_active(env.project)
    assert _state(env)["rate_limit"]["pending_untick"] is True
    _run(env)
    assert not turbo.is_active(env.project)

    # Untick succeeds, then a fresh user tick re-enables turbo
    monkeypatch.setattr(env.project.trello, "set_check_item", orig_set)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert _state(env)["rate_limit"]["pending_untick"] is False
    _tick_turbo(env, True)
    _run(env)
    assert turbo.is_active(env.project)
    assert _state(env)["rate_limit"] is None


def test_rate_limit_merge_on_save_mid_reconcile(env):
    _run(env)
    # Force activity poll to run on next reconcile and return HTTP 429 (retry succeeds 200)
    state = _state(env)
    state["activity_read_at"] = None
    _write_state(env, state)
    env.fake.inject("GET", f"^/1/boards/{env.project.cfg.board_id}/actions$", "429", times=1, retry_after="0")

    _run(env)
    assert not turbo.is_active(env.project)
    assert _state(env)["board_enabled"] is False
    assert _state(env)["rate_limit"] is not None
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 1


def test_rate_limit_lost_comment_response_recovers_without_duplicate(env):
    _run(env)
    _trigger_429(env, retry_after="0")
    op_id = _state(env)["rate_limit"]["op_id"]

    # Case 1: late_success drops response after server stored the comment
    env.fake.inject("POST", "/actions/comments", "late_success", times=1)
    _run(env)
    comments = _comments(env)
    assert len(comments) == 1
    assert trello_mod.marker(op_id) in comments[0]
    assert _state(env)["rate_limit"]["pending_comment"] is False

    # Case 2: pending_comment still True after restart when marker comment is already present
    state = _state(env)
    state["rate_limit"]["pending_comment"] = True
    _write_state(env, state)
    _restart(env)
    before = len([r for r in env.fake.requests if r[0] == "POST" and r[1].endswith("/actions/comments")])
    _run(env)
    after = len([r for r in env.fake.requests if r[0] == "POST" and r[1].endswith("/actions/comments")])
    assert after == before
    assert len(_comments(env)) == 1
    assert _state(env)["rate_limit"]["pending_comment"] is False


def test_rate_limit_stopped_readonly_command_defers_to_dispatcher(env):
    _run(env)
    env.fake.inject("GET", f"^/1/boards/{env.project.cfg.board_id}$", "429", times=1, retry_after="0")
    before = len(env.fake.requests)
    diag.status(env.project)
    doctor.run(env.repo, fix=False, online=True)
    assert [r for r in env.fake.requests[before:] if r[0] != "GET"] == []
    rl = _state(env)["rate_limit"]
    assert rl is not None and rl["pending_untick"] is True and rl["pending_comment"] is True

    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 1


def test_rate_limit_destroy_and_init_step13_excluded(env, tmp_path, monkeypatch):
    _run(env)
    # 1. destroy's TrelloClient leaves on_rate_limit unset
    destroy_client = TrelloClient(KEY, TOKEN, base_url=env.fake.url, timeout=0.5)
    assert destroy_client.on_rate_limit is None
    env.fake.inject("GET", f"^/1/boards/{env.project.cfg.board_id}$", "429", times=1, retry_after="0")
    destroy_client.snapshot(env.project.cfg.board_id)
    assert turbo.is_active(env.project)
    assert _state(env)["rate_limit"] is None

    # 2. init step 13 clears project.trello.on_rate_limit before ensure_global_card
    from kankan import gitutil
    repo2 = tmp_path / "fresh"
    repo2.mkdir()
    gitutil.out(repo2, ["init", "-q", "-b", "main"])
    gitutil.out(repo2, ["config", "user.name", "Test"])
    gitutil.out(repo2, ["config", "user.email", "t@example.com"])
    (repo2 / "README").write_text("hi\n", encoding="utf-8")
    gitutil.out(repo2, ["add", "README"])
    gitutil.out(repo2, ["commit", "-q", "-m", "init"])
    board2 = env.fake.add_board("fresh-init")
    env.fake.inject("POST", "^/1/cards$", "429", times=1, retry_after="0")
    monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
    monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    init.init(repo2, f"https://trello.com/b/{board2['shortLink']}/fresh-init",
              interactive=False, base_url=env.fake.url, say=lambda _msg: None)
    proj2 = Project.open(repo2)
    load_raw = turbo._load(proj2)
    assert load_raw["rate_limit"] is None and load_raw["board_enabled"] is True


def test_rate_limit_missing_card_recreated_unticked_and_respects_retry_after(env):
    _run(env)
    card_id = _global_card(env)["id"]
    env.fake.state["cards"][card_id]["closed"] = True
    env.project.trello._report_rate_limit("GET", f"/1/boards/{env.project.cfg.board_id}", 5.0)

    # During Retry-After backoff, card creation is deferred
    env.advance(2)
    before_creates = [r for r in env.fake.requests if r == ("POST", "/1/cards")]
    _run(env)
    assert [r for r in env.fake.requests if r == ("POST", "/1/cards")] == before_creates

    # After backoff, Global Commands is recreated unticked (red) with the rate-limit comment
    env.advance(4)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "incomplete" and item.name == turbo.TURBO_NAME_OFF
    assert len(_comments(env)) == 1
    assert "HTTP 429" in _comments(env)[0]


def test_rate_limit_duplicate_cards_and_archived_kankan_list_deferred(env):
    _run(env)
    # 1. Duplicate open Global Commands cards
    dup = env.fake.add_card(env.project.cfg.lists["kankan"], "Global Commands")
    _trigger_429(env, retry_after="0")
    before = len(env.fake.requests)
    _run(env)
    assert not turbo.is_active(env.project)
    assert [r for r in env.fake.requests[before:] if r[0] != "GET"] == []
    env.fake.state["cards"][dup["id"]]["closed"] = True
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 1

    # Re-enable, then test archived kankan list
    _tick_turbo(env, True)
    _run(env)
    assert turbo.is_active(env.project)
    kankan_list_id = env.project.cfg.lists["kankan"]
    env.fake.state["lists"][kankan_list_id]["closed"] = True
    _trigger_429(env, retry_after="0")
    before = len(env.fake.requests)
    _run(env)
    assert not turbo.is_active(env.project)
    assert [r for r in env.fake.requests[before:] if r[0] != "GET"] == []
    env.fake.state["lists"][kankan_list_id]["closed"] = False
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert len(_comments(env)) == 2


# ---------------------------------------------------------------------- scenario 8: local rate bucket pacing

def test_local_rate_bucket_pacing_does_not_disable_turbo(env):
    _run(env)
    bucket = trello_mod._RateBucket(limit=2, window=10.0)
    bucket.take()
    bucket.take()
    before_mono = env.mono[0]
    bucket.take()
    assert env.mono[0] > before_mono
    assert turbo.is_active(env.project)
    assert _state(env)["board_enabled"] is True
    assert _state(env)["rate_limit"] is None


# ---------------------------------------------------------------------- scenario 9: inactivity via board actions

def test_inactivity_pause_and_resume_via_board_actions(env):
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    user_list = env.fake.add_list(env.project.fake_board["id"], "User Ideas")

    # Advance 20 min; kankan bot actions & indicator rename do not count as user activity
    env.advance(20 * 60)
    env.fake.user_comment(_global_card(env)["id"], "bot note", member_id=env.fake.me["id"])
    bot_card = env.fake.add_card(user_list["id"], "bot card", creator=env.fake.me["id"])
    env.fake.user_move(bot_card["id"], env.project.cfg.lists["analysis"], member_id=env.fake.me["id"])
    env.project.trello.rename_check_item(_global_card(env)["id"], _turbo_item(env).id, turbo.TURBO_NAME_OFF)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON

    # At 29m59s still active; at 30m00s pauses (stays ticked, red, no comment)
    env.advance(10 * 60 - 1)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)
    env.advance(1)
    _run(env)
    item = _turbo_item(env)
    assert item.state == "complete" and item.name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 60
    assert _comments(env) == ["bot note"]
    assert "Turbo: paused (idle for 30m)" in diag.status_text(diag.status(env.project))

    # Human action on a non-kankan user list wakes turbo within one normal poll
    env.fake.add_card(user_list["id"], "human idea", creator=env.fake.owner["id"])
    env.advance(60)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)
    assert turbo.poll_interval(env.project, "poll_seconds") == 20

    # Pause again; a bot action alone never wakes turbo
    _pause_for_idle(env)
    env.fake.user_comment(_global_card(env)["id"], "still bot", member_id=env.fake.me["id"])
    env.advance(60)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)


def test_activity_read_failure_spaces_retries_via_activity_read_at(env, monkeypatch):
    _run(env)
    state = _state(env)
    state["activity_read_at"] = None
    _write_state(env, state)
    calls = [0]

    def fail_activity(since, limit=1000):
        calls[0] += 1
        raise KankanError(Status.TRELLO_ERROR, "injected 500")

    monkeypatch.setattr(env.project.board, "board_user_activity", fail_activity)

    _run(env)
    assert calls[0] == 1
    assert _state(env)["activity_read_at"] == pytest.approx(env.now[0])

    # Within active poll_seconds (20 s), does not retry
    env.advance(10)
    _run(env)
    assert calls[0] == 1

    # Once 20 s elapsed, retries
    env.advance(10)
    _run(env)
    assert calls[0] == 2


# ---------------------------------------------------------------------- scenario 10: restarts & downtime activity

@pytest.mark.parametrize("age_minutes, expect_active", [(35, False), (10, True)])
def test_restart_event_time_vs_observation_time(env, age_minutes, expect_active):
    _run(env)
    card_id = _global_card(env)["id"]
    # Simulate 45 min downtime with a human comment posted age_minutes ago
    env.advance((45 - age_minutes) * 60)
    env.fake.user_comment(card_id, f"comment {age_minutes}m ago")
    env.advance(age_minutes * 60)
    _restart(env)
    _run(env)

    item = _turbo_item(env)
    assert item.state == "complete"
    assert item.name == (turbo.TURBO_NAME_ON if expect_active else turbo.TURBO_NAME_OFF)
    assert turbo.is_active(env.project) is expect_active
    if not expect_active:
        assert _events(env, "turbo_resumed_idle") == []
    else:
        entry = turbo.status_entry(env.project)
        assert entry["idle_remaining_minutes"] in (20, 21)


# ---------------------------------------------------------------------- scenarios 11 & 12: Power-Up & fallback

def test_powerup_presence_wakes_and_handles_clock_skew(env):
    _run(env)
    _pause_for_idle(env)

    # Non-shared, wrong-scope, malformed, bool, zero and negative values are ignored
    _set_plugin_raw(env, {"turboActivityAt": int(env.now[0] * 1000)}, plugin_id="p-priv", access="private")
    _set_plugin_raw(env, {"turboActivityAt": int(env.now[0] * 1000)}, plugin_id="p-card", scope="card")
    env.fake.state["boards"][env.project.cfg.board_id]["pluginData"].append(
        {"id": env.fake.new_id(), "idPlugin": "p-bad", "scope": "board", "access": "shared", "value": "{bad"})
    env.fake.state["boards"][env.project.cfg.board_id]["pluginData"].append(
        {"id": env.fake.new_id(), "idPlugin": "p-list", "scope": "board", "access": "shared", "value": "[]"})
    _set_plugin_raw(env, {"turboActivityAt": True}, plugin_id="p-bool")
    _set_plugin_raw(env, {"turboActivityAt": 0}, plugin_id="p-zero")
    _set_plugin_raw(env, {"turboActivityAt": -50}, plugin_id="p-neg")
    _run(env)
    assert not turbo.is_active(env.project)

    # Fast browser clock on non-startup powerup_last_raw is None -> clamped to now (cannot pin active past 30 min)
    future_ms = int((env.now[0] + 3600) * 1000)
    _set_plugin_raw(env, {"turboActivityAt": future_ms})
    _run(env)
    assert turbo.is_active(env.project)
    assert _state(env)["last_activity_at"] == pytest.approx(env.now[0])
    assert _state(env)["powerup_last_raw"] == float(future_ms)

    # Unchanged value on restart never wakes, and untouched tab still pauses after 30 min
    env.advance(30 * 60)
    _restart(env)
    _run(env)
    assert not turbo.is_active(env.project)
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF

    # Fresh live change from a lagging browser clock while running (not startup, prev is not None) wakes to now
    lagging_ms = int((env.now[0] - 7200) * 1000)
    _set_plugin_raw(env, {"turboActivityAt": lagging_ms})
    _run(env)
    assert turbo.is_active(env.project)
    assert _state(env)["last_activity_at"] == pytest.approx(env.now[0])
    assert _state(env)["powerup_last_raw"] == float(lagging_ms)

    # Card-level presenceProbeAt is separate and ignored by turbo
    _pause_for_idle(env)
    card_id = _global_card(env)["id"]
    env.fake.state["cards"][card_id]["pluginData"] = [
        {"id": env.fake.new_id(), "idPlugin": "kankan-pu", "scope": "card", "access": "shared",
         "value": json.dumps({"presenceProbeAt": int(env.now[0] * 1000)})}
    ]
    _run(env)
    assert not turbo.is_active(env.project)

    # powerup_last_raw still refreshes while disabled by turbo_mode=no
    _set_local(env, "turbo_mode", False)
    _run(env)
    disabled_ms = int((env.now[0] + 10) * 1000)
    _set_plugin_raw(env, {"turboActivityAt": disabled_ms})
    _run(env)
    assert _state(env)["powerup_last_raw"] == float(disabled_ms)


def test_fallback_without_powerup_and_refused_activity_read(env):
    for mode in ("ignore", "refuse"):
        env.fake.board_plugin_data = mode
        _run(env)
        _pause_for_idle(env)
        env.fake.user_comment(_global_card(env)["id"], f"wake {mode}")
        env.advance(60)
        _run(env)
        assert turbo.is_active(env.project)

    # Refused board_user_activity (HTTP 400) degrades silently and retries after UNSUPPORTED_RETRY (24 h)
    env.fake.refuse_board_user_activity = True
    state = _state(env)
    state["activity_read_at"] = None
    _write_state(env, state)
    _run(env)
    assert _state(env)["activity_unsupported"] == pytest.approx(env.now[0])
    assert len(_events(env, "turbo_activity_unsupported")) == 1

    env.advance(3600)
    _run(env)
    assert len(_events(env, "turbo_activity_unsupported")) == 1

    env.fake.refuse_board_user_activity = False
    env.advance(turbo.UNSUPPORTED_RETRY)
    _run(env)
    assert _state(env)["activity_unsupported"] is None


# ---------------------------------------------------------------------- scenarios 13 & 14: idle tuning & untick paused

def test_idle_minutes_live_tuning_and_zero(env):
    _run(env)
    _pause_for_idle(env)

    # Setting turbo_idle_minutes=0 while paused resumes immediately and stays active
    _set_local(env, "turbo_idle_minutes", 0)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    assert turbo.is_active(env.project)
    env.advance(90 * 60)
    _run(env)
    assert turbo.is_active(env.project)

    # Changing 0 -> 30 after 2 hours idle pauses on next cycle
    _set_local(env, "turbo_idle_minutes", 30)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF
    assert not turbo.is_active(env.project)

    # Raising strictly above elapsed age (120m < 130m) resumes; lowering to exact equality (<= 120m) pauses
    _set_local(env, "turbo_idle_minutes", 130)
    _run(env)
    assert turbo.is_active(env.project)
    _set_local(env, "turbo_idle_minutes", 120)
    _run(env)
    assert not turbo.is_active(env.project)

    # Setting turbo_idle_minutes=0 never enables a disabled turbo mode (user or rate limit)
    _tick_turbo(env, False)
    _run(env)
    _set_local(env, "turbo_idle_minutes", 0)
    _run(env)
    assert _turbo_item(env).state == "incomplete" and not turbo.is_active(env.project)


def test_untick_while_paused_disables_permanently(env):
    _run(env)
    _pause_for_idle(env)
    _tick_turbo(env, False)
    _run(env)
    assert _state(env)["board_enabled"] is False
    assert _turbo_item(env).state == "incomplete"

    # Subsequent human board action and fresh Power-Up write do not re-enable
    env.fake.user_comment(_global_card(env)["id"], "wake me?")
    _set_plugin_raw(env, {"turboActivityAt": int(env.now[0] * 1000)})
    env.advance(60)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert not turbo.is_active(env.project)


# ---------------------------------------------------------------------- scenario 15: deletion, renames, duplicates

@pytest.mark.parametrize("case", [
    "delete_active", "delete_paused", "delete_checklist", "rename_item", "emoji_only_edit", "archive_card"
])
def test_item_deletion_checklist_deletion_rename_emoji_and_archive(env, case):
    _run(env)
    paused = case == "delete_paused"
    if paused:
        _pause_for_idle(env)
    card_id = _global_card(env)["id"]
    card = env.project.board.card(card_id, LIVE)
    checklist = next(c for c in card.checklists if c.name == "Commands")
    item = _turbo_item(env)
    expected_name = turbo.TURBO_NAME_OFF if paused else turbo.TURBO_NAME_ON

    if case in ("delete_active", "delete_paused"):
        env.project.trello.delete_check_item(checklist.id, item.id, card_id=card_id)
    elif case == "delete_checklist":
        env.fake.state["checklists"].pop(checklist.id)
    elif case == "rename_item":
        env.project.trello.rename_check_item(card_id, item.id, "My turbo note")
    elif case == "emoji_only_edit":
        env.project.trello.rename_check_item(card_id, item.id, turbo.TURBO_NAME_OFF)
    elif case == "archive_card":
        env.fake.user_archive(card_id)

    _run(env)
    restored = _turbo_item(env)
    assert restored.state == "complete"
    assert restored.name == expected_name
    assert _state(env)["board_enabled"] is True
    assert turbo.is_active(env.project) is (not paused)
    if case in ("delete_active", "delete_paused", "delete_checklist"):
        assert _items(env)[0].id == restored.id


def test_duplicate_matching_items_and_duplicate_global_cards(env):
    _run(env)
    assert turbo.matches_item("  enable TURBO mode  ")
    assert turbo.matches_item("ENABLE TURBO MODE \U0001F7E2\uFE0F")
    assert turbo.matches_item("Enable turbo mode \U0001F534")
    assert not turbo.matches_item("Enable turbo mode extra")

    # User reorders turbo item below pause claude -> left alone
    card_id = _global_card(env)["id"]
    checklist = next(c for c in env.project.board.card(card_id, LIVE).checklists if c.name == "Commands")
    first = _turbo_item(env)
    env.fake.state["checklists"][checklist.id]["checkItems"][0]["pos"] = 999999.0
    _run(env)
    assert _items(env)[-1].id == first.id

    # Add second matching item (ticked) while unticking the first -> stays enabled, both normalized
    second = env.project.trello.create_check_item(checklist.id, "  enable turbo mode \U0001F534\uFE0F", True,
                                                  card_id=card_id)
    _tick_turbo(env, False, item_id=first.id)
    _run(env)
    matched = _turbo_items(env)
    assert len(matched) == 2
    assert all(m.name == turbo.TURBO_NAME_ON for m in matched)
    assert turbo.is_active(env.project)

    # Config ceiling unticks ALL matching items
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert all(m.state == "incomplete" and m.name == turbo.TURBO_NAME_OFF for m in _turbo_items(env))
    _set_local(env, "turbo_mode", True)
    _run(env)

    # Concurrent tick during indicator rename is never overwritten (rename sends only `name`)
    env.advance(30 * 60 + 2)
    _run(env)
    assert any(m.state == "complete" for m in _turbo_items(env))
    assert all(m.name == turbo.TURBO_NAME_OFF for m in _turbo_items(env))
    snapshot = env.project.board.snapshot(LIVE)
    _tick_turbo(env, False, item_id=first.id)
    _tick_turbo(env, False, item_id=second.id)
    env.fake.user_comment(card_id, "wake")
    gc.run(env.project, snapshot)
    assert all(m.state == "incomplete" for m in _turbo_items(env))
    _run(env)
    assert _state(env)["board_enabled"] is False

    # Duplicate open Global Commands cards: ticks ignored, turbo still obeys config ceiling, 429 and inactivity
    dup = env.fake.add_card(env.project.cfg.lists["kankan"], "Global Commands")
    dup_cl = env.project.trello.create_checklist(dup["id"], "Commands")
    env.project.trello.create_check_item(dup_cl.id, turbo.TURBO_NAME_ON, True, card_id=dup["id"])
    _run(env)
    assert _state(env)["board_enabled"] is False
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _state(env)["ceiling_active"] is True
    assert not turbo.is_active(env.project)


def test_transient_write_failure_recovers_indicator(env, monkeypatch):
    _run(env)
    orig_rename = env.project.trello.rename_check_item

    def fail_rename(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "rename refused")

    monkeypatch.setattr(env.project.trello, "rename_check_item", fail_rename)
    env.advance(30 * 60)
    _run(env)
    assert not turbo.is_active(env.project)
    assert _turbo_item(env).name == turbo.TURBO_NAME_ON
    assert len(_events(env, "global_commands_write_failed")) >= 1

    monkeypatch.setattr(env.project.trello, "rename_check_item", orig_rename)
    _run(env)
    assert _turbo_item(env).name == turbo.TURBO_NAME_OFF
    assert _turbo_item(env).state == "complete"


# ---------------------------------------------------------------------- scenario 16: kankan status visibility

def test_status_text_and_json_all_states_precedence_rounding_order(env):
    _run(env)

    # Active with idle_minutes=0 -> "Turbo: on"
    _set_local(env, "turbo_idle_minutes", 0)
    st = diag.status(env.project)
    assert st["turbo"]["state"] == "on" and st["turbo"]["idle_remaining_minutes"] is None
    assert "Turbo: on" in diag.status_text(st).splitlines()

    # Active with last_activity_at=None -> remaining equals idle_minutes
    _set_local(env, "turbo_idle_minutes", 30)
    state = _state(env)
    state["last_activity_at"] = None
    _write_state(env, state)
    assert turbo.status_entry(env.project)["idle_remaining_minutes"] == 30

    # Active with negative elapsed (future last_activity_at) -> clamped to 0, full remaining
    state["last_activity_at"] = env.now[0] + 600
    _write_state(env, state)
    assert turbo.status_entry(env.project)["idle_remaining_minutes"] == 30

    # Ceiling rounding: 5m59s elapsed -> 25m remaining; 29m59s elapsed -> 1m remaining
    state["last_activity_at"] = env.now[0] - (5 * 60 + 59)
    _write_state(env, state)
    assert "Turbo: on (pauses in 25m if idle)" in diag.status_text(diag.status(env.project)).splitlines()
    state["last_activity_at"] = env.now[0] - (29 * 60 + 59)
    _write_state(env, state)
    assert "Turbo: on (pauses in 1m if idle)" in diag.status_text(diag.status(env.project)).splitlines()

    # Recomputed while stopped (zero Trello writes): floor rounding for paused idle minutes
    state["last_activity_at"] = env.now[0] - (35 * 60 + 59)
    _write_state(env, state)
    before = len(env.fake.requests)
    entry = turbo.status_entry(env.project)
    assert env.fake.requests[before:] == []
    assert entry["state"] == "paused" and entry["reason"] == "idle"
    assert entry["idle_elapsed_minutes"] == math.floor((35 * 60 + 59) / 60) == 35
    text = diag.status_text(diag.status(env.project))
    assert "Turbo: paused (idle for 35m)" in text.splitlines()

    # User off
    state["board_enabled"] = False
    _write_state(env, state)
    entry = turbo.status_entry(env.project)
    assert entry["state"] == "off" and entry["reason"] == "user"
    assert "Turbo: off" in diag.status_text(diag.status(env.project)).splitlines()

    # Rate limit beats user off (local timestamp shown)
    rl_at = env.now[0] - 120
    state["rate_limit"] = {"at": rl_at, "method": "GET", "path": "/1/boards/b", "retry_after": None,
                           "retry_until": rl_at, "op_id": "turbo-429-000000000001",
                           "pending_untick": False, "pending_comment": False}
    _write_state(env, state)
    entry = turbo.status_entry(env.project)
    assert entry["state"] == "off" and entry["reason"] == "rate_limit"
    expected_rl_line = f"Turbo: off (disabled by Trello rate limit at {messages.local_time(rl_at)})"
    assert expected_rl_line in diag.status_text(diag.status(env.project)).splitlines()

    # Config ceiling beats rate limit and user off
    _set_local(env, "turbo_mode", False)
    st = diag.status(env.project)
    assert st["turbo"]["state"] == "off" and st["turbo"]["reason"] == "config"
    assert st["turbo"]["configured"] is False
    assert st["turbo"]["configured_source"] == "kankan.tune/config.local.properties"
    assert ("Turbo: off (disabled by turbo_mode=no in kankan.tune/config.local.properties)"
            in diag.status_text(st).splitlines())

    # Line order: after Usage reserve: (and after Paused: when no reserve) and before Usage:
    st_with_reserve = dict(st, paused={"claude": None},
                           usage_reserve=[{"harness": "claude", "limit": 80, "until": None, "holds": False}],
                           usage=[{"harness": "claude", "reason": "not read", "short": None, "week": None}])
    lines = diag.status_text(st_with_reserve).splitlines()
    idx_paused = next(i for i, line in enumerate(lines) if line.startswith("Paused:"))
    idx_reserve = next(i for i, line in enumerate(lines) if line.startswith("Usage reserve:"))
    idx_turbo = next(i for i, line in enumerate(lines) if line.startswith("Turbo:"))
    idx_usage = next(i for i, line in enumerate(lines) if line == "Usage:")
    assert idx_paused < idx_reserve < idx_turbo < idx_usage

    st_no_reserve = dict(st, paused={"claude": None}, usage_reserve=[],
                         usage=[{"harness": "claude", "reason": "not read", "short": None, "week": None}])
    lines2 = diag.status_text(st_no_reserve).splitlines()
    assert (next(i for i, line in enumerate(lines2) if line.startswith("Paused:"))
            < next(i for i, line in enumerate(lines2) if line.startswith("Turbo:"))
            < next(i for i, line in enumerate(lines2) if line == "Usage:"))


def test_retick_preserves_failed_rate_limit_comment(env):
    _run(env)
    _trigger_429(env, retry_after="0")
    env.fake.inject("POST", "/actions/comments", "500", times=20)
    _run(env)
    assert _turbo_item(env).state == "incomplete"
    assert _state(env)["rate_limit"]["pending_comment"]
    _tick_turbo(env)
    _run(env)
    assert _state(env)["rate_limit"] is None
    assert len(_state(env)["pending_rate_limit_comments"]) == 1
    env.fake.faults.clear()
    _run(env)
    _run(env)
    assert len([c for c in _comments(env) if "HTTP 429" in c]) == 1
    assert not _state(env)["pending_rate_limit_comments"]


def test_mid_write_429_stops_turbo_restore_and_comments(env, monkeypatch):
    _run(env)
    item = _turbo_item(env)
    state = _state(env)
    state["restore_tick"] = True
    _write_state(env, state)
    plan = turbo.ReconcilePlan(name=turbo.TURBO_NAME_ON, want_ticked=True, active=True,
                               matching=[item], restore_tick=True,
                               pending_ceiling_comments=[{"op_id": "refusal", "file": "config"}])
    card = env.project.board.card(_global_card(env)["id"], LIVE)
    original = env.project.trello.set_check_item
    def limit(*args, **kwargs):
        turbo.on_rate_limit(env.project, RateLimitEvent("PUT", "/test", 10))
        return original(*args, **kwargs)
    monkeypatch.setattr(env.project.trello, "set_check_item", limit)
    before = len(env.fake.requests)
    gc._write(env.project, card, [], [], [], set(), plan)
    writes = [r for r in env.fake.requests[before:] if r[0] in ("POST", "PUT")]
    assert len(writes) == 1
    assert not _comments(env)


def test_refusal_fallback_backfills_action_without_duplicate(env, monkeypatch):
    _run(env)
    _set_local(env, "turbo_mode", False)
    _run(env)
    env.advance(1)
    _tick_turbo(env)
    original_actions = env.project.board.check_item_actions
    original_set = env.project.trello.set_check_item
    def fail(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "temporary")
    monkeypatch.setattr(env.project.board, "check_item_actions", fail)
    monkeypatch.setattr(env.project.trello, "set_check_item", fail)
    _run(env)
    assert len(_comments(env)) == 1
    monkeypatch.setattr(env.project.board, "check_item_actions", original_actions)
    monkeypatch.setattr(env.project.trello, "set_check_item", original_set)
    _run(env)
    _run(env)
    assert len(_comments(env)) == 1
    assert _state(env)["handled_refusal_ids"]


def test_two_simultaneous_refusals_partial_untick_one_comment(env, monkeypatch):
    _run(env)
    card = env.project.board.card(_global_card(env)["id"], LIVE)
    checklist = next(c for c in card.checklists if c.name == "Commands")
    first_id = _turbo_item(env).id
    second = env.project.trello.create_check_item(checklist.id, turbo.TURBO_NAME_OFF, False, card_id=card.id)
    _set_local(env, "turbo_mode", False)
    _run(env)
    env.advance(1)
    _tick_turbo(env, item_id=first_id)
    _tick_turbo(env, item_id=second.id)
    original = env.project.trello.set_check_item
    def partial_failure(card_id, item_id, ticked):
        if item_id == second.id:
            raise KankanError(Status.TRELLO_ERROR, "temporary")
        return original(card_id, item_id, ticked)
    monkeypatch.setattr(env.project.trello, "set_check_item", partial_failure)
    _run(env)
    assert len(_comments(env)) == 1
    monkeypatch.setattr(env.project.trello, "set_check_item", original)
    _run(env)
    _run(env)
    assert len(_comments(env)) == 1
    assert len(_state(env)["handled_refusal_ids"]) == 2


def test_ceiling_comment_waits_for_rate_limit_backoff(env):
    _run(env)
    _trigger_429(env, retry_after="10")
    state = _state(env)
    state["ceiling_refusals"] = [{"action_id": None, "covered_action_ids": [], "op_id": "ceiling-test",
                                  "file": "config", "pending_untick": False, "pending_comment": True}]
    _write_state(env, state)
    plan = turbo._plan_from_state(True, 30, turbo._load(env.project), _turbo_items(env), env.now[0])
    assert not plan.pending_ceiling_comments
    env.advance(11)
    plan = turbo._plan_from_state(True, 30, turbo._load(env.project), _turbo_items(env), env.now[0])
    assert len(plan.pending_ceiling_comments) == 1


def test_fresh_no_to_yes_establishes_idle_baseline(env):
    _set_local(env, "turbo_mode", False)
    _run(env)
    assert _state(env)["last_activity_at"] is None
    _set_local(env, "turbo_mode", True)
    _run(env)
    assert _state(env)["last_activity_at"] == env.now[0]
    env.advance(30 * 60)
    _run(env)
    assert not turbo.is_active(env.project)


def test_new_member_activity_refreshes_roster(env):
    _run(env)
    _pause_for_idle(env)
    env.project.board.members(LIVE)
    member = {"id": "new-member", "username": "newperson", "fullName": "New Person"}
    env.fake.add_board_member(env.project.fake_board["id"], member)
    env.fake.user_comment(_global_card(env)["id"], "hello", member_id=member["id"])
    state = _state(env)
    state["activity_read_at"] = None
    _write_state(env, state)
    env.advance(1)
    _run(env)
    assert turbo.is_active(env.project)


def test_429_on_live_reread_prevents_ticked_create_and_comment(env, monkeypatch):
    _run(env)
    card = env.project.board.card(_global_card(env)["id"], LIVE)
    checklist = next(c for c in card.checklists if c.name == "Commands")
    env.project.trello.delete_check_item(checklist.id, _turbo_item(env).id, card_id=card.id)
    card = env.project.board.card(card.id, LIVE)
    plan = turbo.ReconcilePlan(name=turbo.TURBO_NAME_ON, want_ticked=True, active=True, matching=[],
                               pending_ceiling_comments=[{"op_id": "refusal", "file": "config"}])
    original = env.project.board.card
    def limit(*args, **kwargs):
        turbo.on_rate_limit(env.project, RateLimitEvent("GET", "/test", 10))
        return original(*args, **kwargs)
    monkeypatch.setattr(env.project.board, "card", limit)
    before = len(env.fake.requests)
    gc._write(env.project, card, [], [], [gc.Wanted(gc.TURBO_KEY, turbo.TURBO_NAME_ON, True)], set(), plan)
    assert not [r for r in env.fake.requests[before:] if r[0] in ("POST", "PUT")]
    assert not _comments(env)
