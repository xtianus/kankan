"""Whether a usage reserve holds (usage-reserve T§4)."""

from datetime import datetime
from types import SimpleNamespace

import pytest

from kankan import boardsettings, globalcommands, messages, reserve, tune, usage
from tests.helpers import bind_project

NOW = 1_798_000_000.0
HOUR, MINUTE, DAY = 3600.0, 60.0, 86400.0
READABLE = SimpleNamespace(usage={"command": ["x"]})


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(boardsettings, "adapters_for",
                        lambda project: {"claude": READABLE, "codex": READABLE, "devin": SimpleNamespace(usage={})})
    globalcommands.save(project.paths, {}, ["claude"])
    return project


def setting(project, key, value):
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE, key, value)


def view(short=(10.0, 2 * HOUR), week=(20.0, 3 * DAY), harness="claude"):
    """Each window as ``(used, seconds to its reset)``, the latter None when the reset is not known."""
    def reset(seconds):
        return None if seconds is None else NOW + seconds
    allowance = usage.Allowance(100 - short[0], reset(short[1]), 100 - week[0], reset(week[1]))
    return usage.UsageView(NOW, {harness: allowance})


def found(project, **windows):
    return reserve.in_force(project, view(**windows))["claude"]


@pytest.mark.parametrize("short,week,until", [
    ((85.0, 2 * HOUR), (40.0, 3 * DAY), NOW + 2 * HOUR - 30 * MINUTE),
    ((85.0, 25 * MINUTE), (40.0, 3 * DAY), False),
    ((85.0, 25 * MINUTE), (82.0, 3 * DAY), NOW + 3 * DAY - HOUR),
    ((50.0, 2 * HOUR), (90.0, 45 * MINUTE), False),
    ((85.0, 25 * MINUTE), (95.0, 40 * MINUTE), False),
])
def test_the_reserve_holds_as_in_each_row_of_the_table(project, short, week, until):
    result = found(project, short=short, week=week)
    assert result.holds == (until is not False)
    assert result.until == (None if until is False else until)
    assert result.limit == 80 and not result.used_up


def test_the_limit_counts_as_reached_at_exactly_that_percentage(project):
    assert found(project, short=(80.0, 2 * HOUR)).windows == (("5h", 80.0),)
    assert not found(project, short=(79.9, 2 * HOUR)).holds


def test_a_window_resetting_exactly_at_the_margin_does_not_hold(project):
    assert not found(project, short=(85.0, 30 * MINUTE)).holds
    assert found(project, short=(85.0, 30 * MINUTE + 1)).holds
    assert not found(project, week=(85.0, HOUR)).holds
    assert found(project, week=(85.0, HOUR + 1)).holds


def test_both_windows_hold_and_the_later_end_is_the_end(project):
    result = found(project, short=(90.0, 4 * HOUR), week=(81.0, 2 * HOUR))
    assert [name for name, _ in result.windows] == ["5h", "week"]
    assert result.until == NOW + 4 * HOUR - 30 * MINUTE


def test_unknown_reset_holds_and_the_end_is_not_known(project):
    result = found(project, short=(85.0, None))
    assert result.holds and result.until is None
    result = found(project, short=(85.0, None), week=(85.0, 3 * DAY))
    assert len(result.windows) == 2 and result.until is None


def test_an_unknown_usage_does_not_hold(project):
    result = reserve.in_force(project, usage.UsageView(NOW))["claude"]
    assert not result.holds and not result.used_up and result.until is None


@pytest.mark.parametrize("short,back", [((100.0, 2 * HOUR), NOW + 2 * HOUR), ((100.0, None), None)])
def test_a_used_up_harness_is_not_reserved(project, short, back):
    result = found(project, short=short, week=(90.0, 3 * DAY))
    assert result.used_up and not result.holds and result.back_at == back


def test_margin_zero_keeps_the_reserve_until_the_reset(project):
    setting(project, "usage_reserve_short_minutes", "0")
    result = found(project, short=(85.0, 1.0))
    assert result.holds and result.until == NOW + 1.0


def test_a_margin_as_long_as_the_window_never_holds(project):
    setting(project, "usage_reserve_short_minutes", "300")
    assert not found(project, short=(85.0, 5 * HOUR)).holds
    setting(project, "usage_reserve_week_minutes", "10080")
    assert not found(project, week=(85.0, 7 * DAY)).holds


def test_the_limit_of_each_harness(project):
    setting(project, "usage_limits", "claude: 90")
    assert reserve.limit(project.settings, "claude") == 90
    assert reserve.limit(project.settings, "codex") == reserve.DEFAULT_LIMIT
    assert not found(project, short=(85.0, 2 * HOUR)).holds


def test_reserves_in_force_need_a_tick_a_readable_usage_and_a_limit_below_100(project):
    globalcommands.save(project.paths, {}, ["claude", "codex", "devin", "gone"])
    setting(project, "usage_limits", "codex: 100")
    assert list(reserve.in_force(project, usage.UsageView(NOW))) == ["claude"]
    globalcommands.save(project.paths, {}, [])
    assert reserve.in_force(project, usage.UsageView(NOW)) == {}


def test_a_harness_in_the_state_that_is_not_offered_has_no_reserve(project, monkeypatch):
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"codex": READABLE})
    assert reserve.in_force(project, view(short=(85.0, 2 * HOUR))) == {}


def test_left_out_gives_the_reason_of_a_holding_or_used_up_reserve(project, monkeypatch):
    def with_view(**windows):
        monkeypatch.setattr(usage, "view", lambda project: view(**windows))
        return reserve.left_out(project)

    until = datetime.fromtimestamp(NOW + 2 * HOUR - 30 * MINUTE).strftime("%Y-%m-%d %H:%M")
    assert with_view(short=(85.0, 2 * HOUR)) == {"claude": f"usage reserved above 80% until {until}"}
    assert with_view(short=(85.0, None)) == {"claude": "usage reserved above 80%"}
    back = datetime.fromtimestamp(NOW + HOUR).strftime("%Y-%m-%d %H:%M")
    assert with_view(short=(100.0, HOUR)) == {"claude": messages.USED_UP_RESET.format(reset=back)}
    assert with_view(short=(10.0, HOUR)) == {}


def test_antigravity_reserves_are_independent(project, monkeypatch):
    monkeypatch.setattr(boardsettings, "adapters_for", lambda project: {"agy": READABLE, "agy3p": READABLE})
    globalcommands.save(project.paths, {}, ["agy", "agy3p"])
    agy = view(short=(85, 2 * HOUR), harness="agy").allowances["agy"]
    third = view(short=(10, 2 * HOUR), harness="agy3p").allowances["agy3p"]
    result = reserve.in_force(project, usage.UsageView(NOW, {"agy": agy, "agy3p": third}))
    assert result["agy"].holds and not result["agy3p"].holds
