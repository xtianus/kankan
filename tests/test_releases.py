"""Releases: addresses, versions, the latest release and the notice (release-install technical §2, §6.1, §7)."""

import json
import sys
import time
from datetime import timedelta

import pytest
from _pytest.capture import CaptureIO

from kankan import __version__, build, cli, clock, doctor, messages, releases
from kankan.errors import KankanError, Status
from tests.release_helpers import ISOLATED, Releases, isolated_env, run_isolated


@pytest.fixture
def server(monkeypatch):
    served = Releases()
    monkeypatch.setenv(releases.BASE_ENV, served.base)
    yield served
    served.close()


@pytest.mark.parametrize("text, version", [
    ("0.3.7", (0, 3, 7)), ("v0.3.10", (0, 3, 10)), ("0.3", None), ("0.3.7.1", None), ("0.3.7rc1", None), ("main", None),
    ("0.3.7\n", None), ("", None), ("٠.٣.٧", None),
    ("999999999.999999999.999999999", (999999999,) * 3), ("1000000000.0.0", None), ("0.1000000000.0", None),
    ("0.0.1000000000", None), pytest.param("9" * 5000 + ".0.0", None, id="oversized")])
def test_versions_are_three_numbers(text, version):
    assert releases.parse(text) == version


def test_versions_compare_as_numbers_and_addresses_name_the_tag(monkeypatch):
    monkeypatch.delenv(releases.BASE_ENV)
    old, new = releases.parse("0.3.9"), releases.parse("v0.3.10")
    assert new > old
    assert releases.file_url(new, "install.sh") == \
        "https://github.com/xtianus/kankan/releases/download/v0.3.10/install.sh"
    assert releases.notes_url(new) == "https://github.com/xtianus/kankan/releases/tag/v0.3.10"
    assert releases.wheel_name(new) == "kankan-0.3.10-py3-none-any.whl"


def test_latest_reads_the_redirect_and_sends_nothing_about_the_user(server):
    assert releases.latest(5) is None  # no release yet
    server.add("0.3.9")
    server.add("0.3.10")
    assert releases.latest(5) == (0, 3, 10)
    method, path, headers = server.requests[-1]
    assert method == "HEAD" and path.endswith("/releases/latest") and headers["User-Agent"] == "kankan"
    assert len(server.requests) == 2  # the redirect is read, not followed


def test_latest_follows_a_renamed_repository_at_most_three_times(server):
    other = Releases()
    try:
        other.add("0.4.0")
        server.moved_to = other.base
        assert releases.latest(5) == (0, 4, 0)
        assert releases.published((0, 4, 0), 5) and not releases.published((0, 4, 1), 5)
        server.moved_to = server.base
        server.requests.clear()
        with pytest.raises(KankanError) as err:
            releases.latest(5)
        assert err.value.status is Status.NETWORK_ERROR and len(server.requests) == 4
    finally:
        other.close()


def test_a_server_that_never_answers_is_given_up_in_time(server):
    server.delay = 30
    started = time.monotonic()
    with pytest.raises(KankanError) as err:
        releases.latest(0.3)
    assert err.value.status is Status.NETWORK_ERROR and time.monotonic() - started < 5


def test_an_unexpected_answer_is_a_network_error(server):
    server.status = 500
    for ask in (lambda: releases.latest(5), lambda: releases.published((0, 3, 9), 5)):
        with pytest.raises(KankanError) as err:
            ask()
        assert err.value.status is Status.NETWORK_ERROR and "500" in err.value.message


def test_a_tag_without_a_release_is_not_published(server):
    assert not releases.published((0, 3, 9), 5)  # its tag page answers 200, as GitHub's does
    server.add("0.3.9")
    assert releases.published((0, 3, 9), 5)


def test_download_tells_a_missing_version_from_a_failure(server, tmp_path):
    server.add("0.3.9", {"install.sh": b"echo hello\n"})
    target = tmp_path / "install.sh"
    assert releases.download((0, 3, 9), "install.sh", target, 5) and target.read_bytes() == b"echo hello\n"
    assert not releases.download((9, 9, 9), "install.sh", target, 5)
    server.status = 503
    with pytest.raises(KankanError):
        releases.download((0, 3, 9), "install.sh", target, 5)


@pytest.mark.parametrize("metadata, inside, expected", [(True, True, True), (True, False, False), (False, True, False)],
                         ids=["pipx copy", "editable", "other environment"])
def test_updatable_is_only_a_copy_installed_by_pipx(monkeypatch, tmp_path, metadata, inside, expected):
    prefix = tmp_path / "venvs" / "kankan"
    package = (prefix if inside else tmp_path / "checkout") / "kankan"
    package.mkdir(parents=True)
    prefix.mkdir(parents=True, exist_ok=True)
    if metadata:
        (prefix / "pipx_metadata.json").write_text("{}")
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(build, "PACKAGE", package)
    assert releases.updatable() is expected


def test_a_checkout_is_not_updatable():
    assert not releases.updatable()


@pytest.mark.tmux
def test_a_session_of_kankan_is_an_agents_session(tmux_server, monkeypatch, tmp_path):
    tmux_server.new_session("s", str(tmp_path), ["sleep", "60"])
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    monkeypatch.setenv("TMUX", "private")
    monkeypatch.setenv("TMUX_PANE", tmux_server.pane_of_session("s"))
    assert not releases.by_agent()
    tmux_server.set_option("s", "@kankan_repo", str(tmp_path))
    assert releases.by_agent()


# ---------------------------------------------------------------------- the notice

NEWER = "99.0.0"


@pytest.fixture
def terminal(server, monkeypatch, capsys):
    """Everything the notice asks for: a terminal, a kankan installed by pipx, no agent, a newer release.
    The class of the captured streams is patched, since pytest replaces the streams between the setup and the test."""
    server.add(NEWER)
    monkeypatch.setattr(CaptureIO, "isatty", lambda self: True)
    monkeypatch.setattr(releases, "updatable", lambda: True)
    monkeypatch.delenv("TMUX", raising=False)
    return server


def cache():
    return json.loads((releases.cache_dir() / "release.json").read_text())


def age(field, seconds):
    path = releases.cache_dir() / "release.json"
    path.write_text(json.dumps(dict(cache(), **{field: clock.iso(clock.now() - timedelta(seconds=seconds))})))


def test_the_notice_names_both_versions_and_the_notes(terminal, capsys):
    releases.notice()
    out, err = capsys.readouterr()
    assert out == "" and err == (f"kankan {NEWER} is available (installed: {__version__}). Update with `kankan update`. "
                                 f"Changes: {terminal.base}/tag/v{NEWER}\n")


@pytest.mark.parametrize("missing", ["stdout", "stderr", "pipx", "instance", "partner"])
def test_the_notice_needs_every_condition(terminal, monkeypatch, capsys, missing):
    releases.notice()
    assert NEWER in capsys.readouterr().err  # every condition holds before one is taken away
    terminal.requests.clear()
    if missing in ("stdout", "stderr"):
        monkeypatch.setattr(CaptureIO, "isatty", lambda self: self is not getattr(sys, missing))
    elif missing == "pipx":
        monkeypatch.setattr(releases, "updatable", lambda: False)
    else:
        monkeypatch.setenv(f"KANKAN_{missing.upper()}", "x")
    releases.notice(releases.ALWAYS)
    assert capsys.readouterr().err == "" and not terminal.requests


def test_no_notice_for_the_installed_or_an_older_release(terminal, monkeypatch, capsys):
    monkeypatch.setattr(releases, "__version__", NEWER)
    releases.notice()
    monkeypatch.setattr(releases, "__version__", "99.0.1")
    releases.notice()
    assert capsys.readouterr().err == ""


def test_github_is_asked_once_a_day(terminal, monkeypatch, capsys):
    releases.notice()
    releases.notice()
    assert len(terminal.requests) == 1 and capsys.readouterr().err.count(NEWER) == 4  # shown both times, from the cache
    age("checked_at", 23 * 3600)
    releases.notice()
    assert len(terminal.requests) == 1
    age("checked_at", 25 * 3600)
    releases.notice()
    assert len(terminal.requests) == 2
    monkeypatch.setattr(releases, "__version__", NEWER)  # after the update, without a request
    capsys.readouterr()
    releases.notice()
    assert len(terminal.requests) == 2 and capsys.readouterr().err == ""


def test_doctor_asks_every_time_and_never_offline(terminal, capsys):
    releases.notice(releases.NEVER)
    assert not terminal.requests and capsys.readouterr().err == ""
    releases.notice(releases.ALWAYS)
    releases.notice(releases.ALWAYS)
    assert len(terminal.requests) == 2
    releases.notice(releases.NEVER)
    assert len(terminal.requests) == 2 and capsys.readouterr().err.count("is available") == 3


def test_a_silent_github_costs_the_time_limit_once_an_hour(terminal, monkeypatch, capsys):
    monkeypatch.setattr(releases, "NOTICE_TIMEOUT", 0.3)
    terminal.delay = 30
    releases.notice()
    assert len(terminal.requests) == 1 and capsys.readouterr().err == "" and cache()["failed_at"]
    started = time.monotonic()
    releases.notice()
    assert time.monotonic() - started < 0.25 and len(terminal.requests) == 1
    terminal.delay = 0
    age("failed_at", 3700)
    releases.notice()
    assert NEWER in capsys.readouterr().err and cache()["failed_at"] is None


def test_the_notice_survives_a_damaged_cache_and_an_unwritable_folder(terminal, capsys):
    folder = releases.cache_dir()
    folder.mkdir(parents=True)
    (folder / "release.json").write_text("{broken")
    releases.notice()
    assert NEWER in capsys.readouterr().err
    (folder / "release.json").unlink()
    folder.rmdir()
    folder.write_text("a file in the way")
    releases.notice()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("argv, refresh", [
    (["status"], releases.DAILY), (["up"], releases.DAILY), (["start"], releases.DAILY),
    (["doctor"], releases.ALWAYS), (["doctor", "--offline"], releases.NEVER),
    (["status", "--json"], None), (["stop"], None)])
def test_which_commands_end_with_the_notice(monkeypatch, tmp_path, argv, refresh):
    """Outside a repository `status`, `up` and `start` fail: the notice also follows a failed result."""
    asked = []
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(releases, "notice", asked.append)
    monkeypatch.setattr(doctor, "run", lambda *args, **kwargs: [])
    cli.main(argv)
    assert asked == ([] if refresh is None else [refresh])


# ---------------------------------------------------------------------- the isolation of the trials

@pytest.mark.parametrize("name", ISOLATED)
def test_a_trial_needs_an_isolated_environment(tmp_path, name):
    env = isolated_env(tmp_path)
    assert run_isolated(["true"], env).returncode == 0
    env.pop(name)
    with pytest.raises(AssertionError, match=name):
        run_isolated(["true"], env)


def test_the_installation_command_is_the_address_of_the_latest_script(monkeypatch):
    monkeypatch.delenv(releases.BASE_ENV)
    assert messages.INSTALL_COMMAND == f"curl -fsSL {releases.base()}/latest/download/{releases.SCRIPT} | bash"
