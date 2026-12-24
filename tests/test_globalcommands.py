"""Global Commands card and dispatcher reconciliation (global-pause T§§1–4)."""

import time
from datetime import datetime, timezone

import pytest

from kankan import auditlog, boardsettings, clock, globalcommands as gc, usage
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from tests.helpers import bind_project


@pytest.fixture
def env(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    now = [datetime(2026, 12, 24, 12, 0, tzinfo=timezone.utc).timestamp()]
    resets = {"claude": {"short": ("5h", now[0] + 3600, 50), "week": ("week", now[0] + 7200, 40)},
              "devin": {"short": ("day", now[0] + 1800, 30)}}
    monkeypatch.setattr(clock, "now", lambda: datetime.fromtimestamp(now[0], timezone.utc))
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"claude": None, "devin": None})
    monkeypatch.setattr(usage, "resets", lambda project: resets)
    return project, fake_trello, now, resets


def run(env):
    project = env[0]
    gc.run(project, project.board.snapshot(LIVE))


def card(env):
    project, fake, _, _ = env
    return next(c for c in fake.state["cards"].values() if c["idList"] == project.cfg.lists["kankan"]
                and c["name"] == "Global Commands" and not c["closed"])


def items(env):
    project = env[0]
    return [item for checklist in project.board.card(card(env)["id"], LIVE).checklists
            if checklist.name == "Commands" for item in checklist.items]


def item(env, prefix):
    return next(i for i in items(env) if i.name.startswith(prefix))


def tick(env, prefix, value=True):
    env[1].user_tick_check_item(card(env)["id"], item(env, prefix).id, value)


def test_parse_and_rounding():
    harnesses = {"claude", "devin"}
    for name, window in [("5h", "short"), ("3h", "short"), ("day", "short"), ("week", "week")]:
        command = gc.parse(f" pause claude until {name} reset (2026-12-24 13:15) ", harnesses)
        assert command.window == window and command.name == name
        assert gc.local(command.until) == "2026-12-24 13:15"
    assert gc.parse("pause claude until 5h reset", harnesses).until is None
    assert gc.parse("pause unknown", harnesses) is None
    assert gc.parse("my own item", harnesses) is None
    assert gc.rounded(89) == 60 and gc.rounded(90) == 120


@pytest.mark.parametrize("placement", ["between", "last", "no_alerts"])
def test_creation_position(env, placement):
    project, fake, _, _ = env
    list_id = project.cfg.lists["kankan"]
    if placement != "no_alerts":
        alerts = fake.add_card(list_id, "Alerts", pos=1000)
    if placement in ("between", "no_alerts"):
        after = fake.add_card(list_id, "Other", pos=3000)
    run(env)
    made = card(env)
    if placement == "between":
        assert alerts["pos"] < made["pos"] < after["pos"]
    elif placement == "last":
        assert made["pos"] == alerts["pos"] + 65536
    else:
        assert made["pos"] < after["pos"]
    assert [i.name.split(" until ")[0] for i in items(env)] == ["pause claude"] * 3 + ["pause devin"] * 2


def test_tick_untick_and_idempotent_writes(env):
    run(env)
    tick(env, "pause claude")
    run(env)
    assert gc.paused(env[0]) == {"claude": None}
    before = len(env[1].requests)
    run(env)
    assert [r for r in env[1].requests[before:] if r[0] != "GET"] == []
    tick(env, "pause claude", False)
    run(env)
    assert gc.paused(env[0]) == {}


def test_multiple_ticks_expire_at_each_time(env):
    run(env)
    tick(env, "pause claude until 5h")
    tick(env, "pause claude until week")
    run(env)
    assert gc.paused(env[0]) == {"claude": env[2][0] + 7200}
    env[2][0] += 3600
    env[3]["claude"]["short"] = ("5h", env[2][0] + 18000, 50)
    run(env)
    assert item(env, "pause claude until 5h").state == "incomplete"
    assert item(env, "pause claude until week").state == "complete"
    assert gc.paused(env[0]) == {"claude": env[2][0] + 3600}
    env[2][0] += 3600
    run(env)
    assert gc.paused(env[0]) == {}
    assert item(env, "pause claude until week").state == "incomplete"


@pytest.mark.parametrize("left,advance,expected_follow", [(100, 0, False), (50, 3541, False), (50, 3540, True), (50, 0, True)])
def test_follow_reading_and_margin(env, left, advance, expected_follow):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    old = env[2][0] + 3600
    env[2][0] += advance
    new = env[2][0] + 7200
    env[3]["claude"]["short"] = ("3h", new, left)
    run(env)
    assert gc.paused(env[0])["claude"] == (new if expected_follow else old)
    current = item(env, "pause claude until ")
    assert current.state == "complete"
    assert ("3h reset" in current.name) == expected_follow


@pytest.mark.parametrize("ticked", [False, True])
def test_unknown_reset(env, ticked):
    run(env)
    if ticked:
        tick(env, "pause claude until 5h")
        run(env)
    del env[3]["claude"]["short"]
    run(env)
    found = [i for i in items(env) if "claude until 5h" in i.name]
    assert bool(found) == ticked
    if ticked:
        assert found[0].state == "complete" and gc.paused(env[0])["claude"] == env[2][0] + 3600
    else:
        env[3]["claude"]["short"] = ("5h", env[2][0] + 3600, 50)
        run(env)
        assert item(env, "pause claude until 5h").state == "incomplete"


def test_tick_between_snapshot_and_deletion(env, monkeypatch):
    run(env)
    project, fake, _, resets = env
    target = item(env, "pause claude until 5h")
    snapshot = project.board.snapshot(LIVE)
    del resets["claude"]["short"]
    fake.user_tick_check_item(card(env)["id"], target.id, True)
    gc.run(project, snapshot)
    assert item(env, "pause claude until 5h").state == "complete"
    run(env)
    assert gc.paused(project) == {"claude": env[2][0] + 3600}


def test_item_renamed_by_the_user_before_the_deletion_is_kept(env):
    run(env)
    project, fake, _, resets = env
    target = item(env, "pause claude until 5h")
    snapshot = project.board.snapshot(LIVE)
    del resets["claude"]["short"]
    project.trello.rename_check_item(card(env)["id"], target.id, "my reminder")
    gc.run(project, snapshot)
    assert any(i.id == target.id and i.name == "my reminder" for i in items(env))


@pytest.mark.parametrize("removed", ["item", "checklist", "card", "deleted_card", "renamed"])
def test_removed_commands_are_recreated_with_tick(env, removed):
    run(env)
    tick(env, "pause claude")
    run(env)
    project, fake, _, _ = env
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    if removed == "item":
        project.trello.delete_check_item(checklist.id, item(env, "pause claude").id, card_id=current.id)
    elif removed == "checklist":
        fake.state["checklists"].pop(checklist.id)
    elif removed == "renamed":
        fake.state["checklists"][checklist.id]["name"] = "My commands"
    elif removed == "deleted_card":
        fake.user_delete(current.id)
    else:
        fake.user_archive(current.id)
    run(env)
    assert item(env, "pause claude").state == "complete"
    assert gc.paused(project) == {"claude": None}


def test_duplicates_and_lost_state(env):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    project, fake, now, _ = env
    gc.state_path(project.paths).unlink()
    run(env)
    assert gc.paused(project) == {"claude": now[0] + 3600}
    state = gc.state_path(project.paths).read_bytes()
    fake.add_card(project.cfg.lists["kankan"], "Global Commands")
    now[0] += 3600
    run(env)
    assert gc.state_path(project.paths).read_bytes() == state
    assert gc.paused(project) == {}


def test_malformed_state_rebuilt(env):
    run(env)
    tick(env, "pause claude")
    gc.state_path(env[0].paths).write_text("{")
    run(env)
    assert gc.paused(env[0]) == {"claude": None}


def test_failed_untick_is_retried_even_if_name_is_later(env, monkeypatch):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    project, _, now, _ = env
    now[0] += 3600
    target = item(env, "pause claude until 5h")
    original = project.trello.set_check_item
    def fail(*args, **kwargs):
        raise KankanError(Status.NEEDS_ACTION, "refused")
    monkeypatch.setattr(project.trello, "set_check_item", fail)
    run(env)
    assert gc.paused(project) == {} and item(env, "pause claude until 5h").state == "complete"
    project.trello.rename_check_item(card(env)["id"], target.id, gc.item_name("claude", "5h", now[0] + 7200))
    monkeypatch.setattr(project.trello, "set_check_item", original)
    run(env)
    assert gc.paused(project) == {} and item(env, "pause claude until 5h").state == "incomplete"


def test_two_checklists_duplicate_windows_and_user_items(env):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    second = project.trello.create_checklist(current.id, "Commands")
    later = env[2][0] + 10800
    extra = project.trello.create_check_item(second.id, gc.item_name("claude", "3h", later), True, card_id=current.id)
    custom = project.trello.create_check_item(second.id, "my reminder", True, card_id=current.id)
    tick(env, "pause claude until 5h")
    del env[3]["claude"]["short"]
    run(env)
    assert gc.paused(project) == {"claude": later}
    assert any(i.id == custom.id and i.state == "complete" for i in items(env))
    assert any(i.id == extra.id and i.state == "complete" for i in items(env))


def test_untimed_user_command_uses_known_reset(env):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    existing = item(env, "pause claude until 5h")
    project.trello.delete_check_item(checklist.id, existing.id, card_id=current.id)
    project.trello.create_check_item(checklist.id, "pause claude until 5h reset", True, card_id=current.id)
    run(env)
    assert gc.paused(project) == {"claude": env[2][0] + 3600}
    assert item(env, "pause claude until 5h").state == "complete"


def test_list_unavailable_and_busy_lock(env, monkeypatch):
    from kankan import settings_setup
    from kankan.config import FileLockTimeout

    project, fake, _, _ = env
    gc.save(project.paths, {"claude": {"always": {"until": None, "name": None}}})
    fake.state["lists"][project.cfg.lists["kankan"]]["closed"] = True
    run(env)
    assert gc.paused(project) == {"claude": None}
    assert not [c for c in fake.state["cards"].values() if c["name"] == "Global Commands"]
    fake.state["lists"][project.cfg.lists["kankan"]]["closed"] = False
    def busy(*args, **kwargs):
        raise FileLockTimeout(Status.NEEDS_ACTION, "busy")
    monkeypatch.setattr(settings_setup, "ensure_global_card", busy)
    run(env)
    assert gc.paused(project) == {"claude": None}
    assert not [c for c in fake.state["cards"].values() if c["name"] == "Global Commands"]


def test_missing_items_are_inserted_in_order(env):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    target = item(env, "pause claude until 5h")
    project.trello.delete_check_item(checklist.id, target.id, card_id=current.id)
    run(env)
    found = items(env)
    assert [gc.parse(i.name, {"claude", "devin"}).window for i in found] == ["always", "short", "week", "always", "short"]
    assert [i.pos for i in found] == sorted(i.pos for i in found)


def test_first_checklist_receives_missing_items_and_unknown_commands_stay(env):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    first = next(c for c in current.checklists if c.name == "Commands")
    second = project.trello.create_checklist(current.id, "Commands")
    custom = project.trello.create_check_item(second.id, "pause unknown", True, card_id=current.id)
    target = item(env, "pause devin until day")
    project.trello.delete_check_item(first.id, target.id, card_id=current.id)
    run(env)
    current = project.board.card(current.id, LIVE)
    lists = {c.id: c for c in current.checklists}
    assert any(i.name.startswith("pause devin until day") for i in lists[first.id].items)
    assert any(i.id == custom.id and i.state == "complete" for i in lists[second.id].items)
    assert gc.paused(project) == {}


def devin_missing(monkeypatch):
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"claude": None})


def writes(env, since):
    return [r for r in env[1].requests[since:] if r[0] != "GET"]


def logged(env, name):
    return [(e["harness"], e["until"]) for e in auditlog.read(env[0].paths) if e.get("event") == name]


def test_untick_while_the_harness_is_missing_ends_the_pause(env, monkeypatch):
    run(env)
    tick(env, "pause devin")
    run(env)
    devin_missing(monkeypatch)
    tick(env, "pause devin", False)
    run(env)
    assert gc.paused(env[0]) == {}


def test_timed_pause_ends_while_the_harness_is_missing(env, monkeypatch):
    run(env)
    tick(env, "pause devin until day")
    run(env)
    devin_missing(monkeypatch)
    env[2][0] += 1800
    run(env)
    assert item(env, "pause devin until day").state == "incomplete"
    assert gc.paused(env[0]) == {} and "devin" not in gc.load(env[0].paths)


def test_missing_harness_keeps_its_tick_and_items(env, monkeypatch):
    run(env)
    tick(env, "pause devin")
    run(env)
    devin_missing(monkeypatch)
    before = len(env[1].requests)
    for _ in range(3):
        run(env)
    assert writes(env, before) == []
    assert item(env, "pause devin").state == "complete" and gc.paused(env[0]) == {"devin": None}
    # the unticked item of the missing harness was left alone
    assert item(env, "pause devin until day").state == "incomplete"
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    project.trello.delete_check_item(checklist.id, item(env, "pause devin").id, card_id=current.id)
    run(env)
    assert item(env, "pause devin").state == "complete"


def test_harness_without_an_adapter_is_recognized_from_the_state(env, monkeypatch):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    project.trello.create_check_item(checklist.id, "pause gone", False, card_id=current.id)
    gc.save(project.paths, {"gone": {"always": {"until": None, "name": None}}})
    run(env)
    assert gc.paused(project) == {}


def renames_needed(env):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    env[3]["claude"]["short"] = ("5h", env[2][0] + 5400, 50)
    env[3]["claude"]["week"] = ("week", env[2][0] + 9000, 40)


def failing_rename(env, monkeypatch, status):
    project = env[0]
    original = project.trello.rename_check_item
    calls = []

    def rename(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            raise KankanError(status, "no")
        original(*args, **kwargs)

    monkeypatch.setattr(project.trello, "rename_check_item", rename)
    return calls


def test_board_that_does_not_answer_stops_the_writes_until_the_next_cycle(env, monkeypatch):
    renames_needed(env)
    calls = failing_rename(env, monkeypatch, Status.NETWORK_ERROR)
    before = len(env[1].requests)
    run(env)
    assert len(calls) == 1 and writes(env, before) == []
    assert gc.paused(env[0]) == {"claude": env[2][0] + 5400}
    run(env)
    assert gc.local(env[2][0] + 5400) in item(env, "pause claude until 5h").name
    assert gc.local(env[2][0] + 9000) in item(env, "pause claude until week").name


def test_refused_write_is_logged_and_the_others_go_on(env, monkeypatch):
    renames_needed(env)
    calls = failing_rename(env, monkeypatch, Status.NEEDS_ACTION)
    run(env)
    assert len(calls) == 2
    assert gc.local(env[2][0] + 9000) in item(env, "pause claude until week").name
    assert [e["what"] for e in auditlog.read(env[0].paths)
            if e.get("event") == "global_commands_write_failed"] == ["rename"]


def test_log_of_a_pause_without_an_end(env):
    run(env)
    tick(env, "pause claude")
    run(env)
    run(env)
    tick(env, "pause claude", False)
    run(env)
    run(env)
    assert logged(env, "harness_paused") == [("claude", None)]
    assert logged(env, "harness_resumed") == [("claude", None)]


def test_log_of_a_pause_that_ends_between_cycles(env):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    end = env[2][0] + 3600
    env[2][0] += 3600
    run(env)
    run(env)
    assert logged(env, "harness_paused") == [("claude", end)]
    assert logged(env, "harness_resumed") == [("claude", end)]


def test_log_with_a_failing_untick(env, monkeypatch):
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    project = env[0]
    end = env[2][0] + 3600
    env[2][0] += 3600
    original = project.trello.set_check_item

    def fail(*args, **kwargs):
        raise KankanError(Status.NEEDS_ACTION, "refused")

    monkeypatch.setattr(project.trello, "set_check_item", fail)
    run(env)
    run(env)
    assert logged(env, "harness_resumed") == [("claude", end)]
    tick(env, "pause claude")
    run(env)
    assert logged(env, "harness_paused") == [("claude", end), ("claude", None)]
    monkeypatch.setattr(project.trello, "set_check_item", original)
    run(env)
    assert item(env, "pause claude until 5h").state == "incomplete"
    assert logged(env, "harness_resumed") == [("claude", end)]


def test_an_item_ticked_with_a_past_time_logs_nothing(env):
    run(env)
    project = env[0]
    current = project.board.card(card(env)["id"], LIVE)
    checklist = next(c for c in current.checklists if c.name == "Commands")
    project.trello.delete_check_item(checklist.id, item(env, "pause claude until 5h").id, card_id=current.id)
    past = gc.item_name("claude", "5h", env[2][0] - 60)
    project.trello.create_check_item(checklist.id, past, True, card_id=current.id)
    run(env)
    run(env)
    assert logged(env, "harness_paused") == [] and logged(env, "harness_resumed") == []


def test_only_a_true_ended_mark_is_loaded(env):
    paths = env[0].paths
    entry = {"until": 1.0, "name": "5h"}
    gc.save(paths, {"claude": {"short": {**entry, "ended": True}, "week": {**entry, "ended": "yes"}}})
    assert gc.load(paths) == {"claude": {"short": {**entry, "ended": True}, "week": entry}}


@pytest.fixture
def rome(monkeypatch):
    monkeypatch.setenv("TZ", "Europe/Rome")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


def test_reset_in_the_repeated_hour_is_kept_exactly(env, rome):
    reset = datetime(2026, 10, 25, 1, 30, tzinfo=timezone.utc).timestamp()
    env[2][0] = reset - 600
    env[3].clear()
    env[3]["claude"] = {"short": ("5h", reset, 100)}
    run(env)
    tick(env, "pause claude until 5h")
    run(env)
    assert gc.paused(env[0]) == {"claude": reset}
