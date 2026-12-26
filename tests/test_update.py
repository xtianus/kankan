"""``kankan update`` (release-install technical §6, functional §4 and §7 tests 6 to 11)."""

import fcntl
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from kankan import cli, procutil, releases, update
from kankan.errors import KankanError, Status
from kankan.tmux import Tmux
from tests.conftest import ROOT, git
from tests.release_helpers import Releases, isolated_env, popen_isolated

OLD, NEW = "0.3.6", "0.3.9"


@pytest.fixture
def server(monkeypatch):
    served = Releases()
    monkeypatch.setenv(releases.BASE_ENV, served.base)
    served.add("0.3.5")
    served.add(OLD)
    served.add("0.3.7")
    served.add(NEW)
    yield served
    served.close()


@pytest.fixture(autouse=True)
def installed(monkeypatch):
    """A kankan installed by pipx, in version ``OLD``, run by the user."""
    monkeypatch.setattr(releases, "updatable", lambda: True)
    monkeypatch.setattr(update, "__version__", OLD)
    for name in ("TMUX", "TMUX_PANE", "SUDO_USER"):
        monkeypatch.delenv(name, raising=False)


def record_file():
    return releases.cache_dir() / "update.json"


def stop_file(folder):
    return Path(folder) / ".git" / "kankan" / "stop.json"


def write_stop(folder, at):
    stop_file(folder).parent.mkdir(parents=True, exist_ok=True)
    stop_file(folder).write_text(json.dumps({"autostart": False, "at": at}))


class World:
    """Recorded commands: ``events`` in order, projects that stop, install and start as told."""

    def __init__(self, tmp_path, agents=()):
        self.events = []
        self.messages = []
        self.projects = []
        self.stop_fails = set()
        self.start_fails = {}
        self.install_code = 0
        self.check_code = 0
        self.on_stop = self.on_install = self.on_start = lambda *args: None
        self.stops = 0
        self.environment = lambda: Path(sys.prefix).resolve()
        for index, count in enumerate(agents):
            self.projects.append(self.folder(tmp_path, f"project{index}", count))

    def folder(self, tmp_path, name, agents=1):
        folder = tmp_path / name
        folder.mkdir()
        git(folder, "init", "-q")
        stop_file(folder).parent.mkdir()
        return update.Running(str(folder), agents)

    def stopped(self, folder):
        return stop_file(folder).exists()

    def commands(self):
        def find(say):
            return [p for p in self.projects if not self.stopped(p.folder)]

        def check(script):
            self.events.append("check")
            return self.check_code, "tmux is missing" if self.check_code else ""

        def stop(folder):
            self.events.append(f"stop {Path(folder).name}")
            self.on_stop(folder)
            self.stops += 1
            write_stop(folder, f"2026-01-01T00:00:{self.stops:02d}Z")
            if folder in self.stop_fails:
                return update.Outcome(False, "claude-1 could not be stopped")
            return update.Outcome(True, "stopped")

        def install(script, as_json):
            self.events.append("install")
            self.on_install()
            return self.install_code

        def start(folder):
            self.events.append(f"start {Path(folder).name}")
            self.on_start(folder)
            if folder in self.start_fails:
                return update.Outcome(False, self.start_fails[folder])
            stop_file(folder).unlink()
            return update.Outcome(True, "started")

        return update.Commands(find=find, check=check, stop=stop, install=install, start=start,
                               environment=lambda: self.environment())

    def run(self, version=None, confirm=lambda text: True):
        def asked(text):
            self.events.append("confirm")
            self.question = text
            return confirm(text)

        return update.run(version, confirm=asked, say=self.messages.append, commands=self.commands())


def states(data):
    return {Path(p["folder"]).name: p["state"] for p in data["projects"]}


def test_update_stops_installs_and_starts_in_order_and_lists_the_agents(server, tmp_path):
    world = World(tmp_path, agents=(3, 1))
    data, text = world.run()
    assert world.events == ["check", "confirm", "stop project0", "stop project1", "install", "start project0",
                            "start project1"]
    assert world.question.startswith(f"kankan {OLD} → {NEW}\n")
    assert "project0 (3 agents)" in world.question and "project1 (1 agent)" in world.question
    assert data["from"] == OLD and data["to"] == NEW and data["installed"] is True
    assert states(data) == {"project0": "started", "project1": "started"}
    assert releases.notes_url((0, 3, 9)) in text and NEW in text
    assert not record_file().exists()


def test_with_no_project_running_update_installs_without_asking(server, tmp_path):
    world = World(tmp_path)
    data, _ = world.run()
    assert world.events == ["check", "install"] and data["installed"] is True


def test_answering_no_changes_nothing_and_says_how_to_let_agents_finish(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    data, text = world.run(confirm=lambda question: False)
    assert world.events == ["check", "confirm"] and data["installed"] is False
    assert "kankan stop --graceful" in text and "kankan update" in text
    assert not record_file().exists()


@pytest.mark.parametrize("installed_version, version, words", [
    (NEW, None, "already installed"), (NEW, NEW, "already installed"), ("0.4.0", None, "newer than the latest")])
def test_nothing_to_install_leaves_running_projects_alone(server, tmp_path, monkeypatch, installed_version, version,
                                                          words):
    monkeypatch.setattr(update, "__version__", installed_version)
    world = World(tmp_path, agents=(1,))
    data, text = world.run(version)
    assert world.events == [] and data["installed"] is False and words in text


def test_an_older_version_can_be_asked_for(server, tmp_path, monkeypatch):
    monkeypatch.setattr(update, "__version__", NEW)
    world = World(tmp_path)
    data, _ = world.run("0.3.7")
    assert data["to"] == "0.3.7" and world.events == ["check", "install"]


def test_a_version_that_does_not_exist_stops_nothing(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    with pytest.raises(KankanError) as err:
        world.run("9.9.9")
    assert err.value.status is Status.NEEDS_ACTION and "9.9.9 does not exist" in err.value.message
    assert world.events == []


def test_an_unreachable_github_stops_nothing(server, tmp_path):
    server.status = 500
    world = World(tmp_path, agents=(1,))
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NETWORK_ERROR and world.events == []


def test_a_missing_requirement_stops_nothing_and_shows_the_script(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    world.check_code = 2
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NEEDS_ACTION and "tmux is missing" in err.value.message
    assert world.events == ["check"]


def test_a_check_that_cannot_run_is_a_failed_check(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))  # no bash
    code, output = update.default_commands(print).check(tmp_path / "install.sh")
    assert code != 0 and "bash" in output


def test_a_project_that_cannot_stop_starts_all_and_installs_nothing(server, tmp_path):
    world = World(tmp_path, agents=(1, 1, 1))
    world.stop_fails.add(world.projects[1].folder)
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events[2:] == ["stop project0", "stop project1", "start project0", "start project1"]
    assert err.value.status is Status.NEEDS_ACTION and "claude-1 could not be stopped" in err.value.message
    assert err.value.data["installed"] is False
    assert states(err.value.data) == {"project0": "started", "project1": "started"}
    assert not record_file().exists()


@pytest.mark.parametrize("code", [1, 130])
def test_a_failed_installation_starts_the_stopped_projects_with_the_previous_kankan(server, tmp_path, code):
    world = World(tmp_path, agents=(1, 1))
    world.install_code = code
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events[-3:] == ["install", "start project0", "start project1"]
    assert err.value.status is Status.NEEDS_ACTION and err.value.data["installed"] is False
    assert OLD in err.value.message and not record_file().exists()


def test_a_project_that_cannot_start_does_not_stop_the_others(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    first = world.projects[0].folder
    world.start_fails[first] = "the board needs a newer kankan"
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events[-2:] == ["start project0", "start project1"]
    assert err.value.status is Status.NEEDS_ACTION and err.value.data["installed"] is True
    assert first in err.value.message and "the board needs a newer kankan" in err.value.message
    assert f"cd {first} && kankan start" in err.value.message
    assert states(err.value.data) == {"project0": "failed", "project1": "started"}
    assert not record_file().exists()


def test_an_older_version_that_cannot_start_points_back_to_the_latest(server, tmp_path, monkeypatch):
    monkeypatch.setattr(update, "__version__", NEW)
    world = World(tmp_path, agents=(1,))
    world.start_fails[world.projects[0].folder] = "needs migrate"
    with pytest.raises(KankanError) as err:
        world.run("0.3.7")
    assert "`kankan update`" in err.value.message


def test_an_interrupt_during_a_stop_completes_it_and_installs_nothing(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    world.on_stop = lambda folder: os.kill(os.getpid(), signal.SIGINT)
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events[2:] == ["stop project0", "start project0"]
    assert err.value.data["installed"] is False and "interrupted" in err.value.message
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_an_interrupt_during_the_starts_is_noted_and_they_go_on(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    world.on_start = lambda folder: os.kill(os.getpid(), signal.SIGINT)
    data, _ = world.run()
    assert states(data) == {"project0": "started", "project1": "started"}
    assert any("being started" in message for message in world.messages)


def test_a_full_disk_during_the_stops_still_starts_the_stopped_projects(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1, 1))
    write = update._write_record

    def full(entries):
        if len(entries) == 2:
            raise OSError("no space left on device")
        write(entries)

    monkeypatch.setattr(update, "_write_record", full)
    with pytest.raises(KankanError) as err:
        world.run()
    assert "no space left" in err.value.message and err.value.data["installed"] is False
    assert world.events == ["check", "confirm", "stop project0", "start project0"]


def test_an_error_of_one_start_does_not_stop_the_others_and_the_command_to_run_is_quoted(server, tmp_path):
    world = World(tmp_path)
    world.projects = [world.folder(tmp_path, "my shop"), world.folder(tmp_path, "other")]

    def broken(folder):
        if folder.endswith("shop"):
            raise OSError("too many open files")

    world.on_start = broken
    with pytest.raises(KankanError) as err:
        world.run()
    assert states(err.value.data) == {"my shop": "failed", "other": "started"}
    assert "too many open files" in err.value.message and f"cd '{tmp_path}/my shop' && kankan start" in err.value.message


def test_a_recorded_project_whose_folder_is_missing_is_reported_not_taken_as_handled(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    Path(world.projects[0].folder).rename(tmp_path / "unmounted")
    monkeypatch.setattr(update, "__version__", NEW)
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NEEDS_ACTION and states(err.value.data) == {"project0": "failed"}


def test_progress_on_a_closed_terminal_does_not_fail_the_command(monkeypatch):
    class Closed:
        def write(self, text):
            raise OSError(5, "Input/output error")

        flush = write

    monkeypatch.setattr(sys, "stderr", Closed())
    cli._say("starting")


def test_the_record_is_written_before_the_first_stop_and_after_each(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    seen = []

    def look(*args):
        seen.append(json.loads(record_file().read_text())["projects"])

    world.on_stop = world.on_install = look
    world.run()
    first, second, third = seen
    assert [Path(e["folder"]).name for e in first] == ["project0"] and first[0]["at"] is None
    assert [Path(e["folder"]).name for e in second] == ["project0", "project1"] and second[0]["at"]
    assert all(entry["at"] for entry in third)


class Killed(BaseException):
    pass


def kill():
    raise Killed


def cut_off(world, **hooks):
    """An update killed by ``hooks``: the record stays."""
    for name, hook in hooks.items():
        setattr(world, name, hook)
    with pytest.raises(Killed):
        world.run()
    world.on_stop = world.on_install = world.on_start = lambda *args: None
    world.events.clear()
    assert record_file().exists()


def test_an_update_killed_after_a_stop_is_completed_by_the_next(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    data, _ = world.run()
    assert world.events == ["check", "install", "start project0"]
    assert states(data) == {"project0": "started"} and not record_file().exists()


def test_a_cut_off_update_starts_its_projects_even_with_nothing_to_install(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    monkeypatch.setattr(update, "__version__", NEW)  # the installation had finished
    data, text = world.run()
    assert world.events == ["start project0"] and states(data) == {"project0": "started"}
    assert "already installed" in text and not record_file().exists()


def test_a_cut_off_update_starts_its_projects_without_a_network(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    server.status = 500
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NETWORK_ERROR and world.events == ["start project0"]
    assert not record_file().exists()


def no_temporary(*args, **kwargs):
    raise OSError("No usable temporary directory")


def test_a_cut_off_update_starts_its_projects_without_a_temporary_folder(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    monkeypatch.setattr(update.tempfile, "TemporaryDirectory", no_temporary)
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events == ["start project0"] and states(err.value.data) == {"project0": "started"}
    assert err.value.status is Status.NEEDS_ACTION and "No usable temporary directory" in err.value.message
    assert not record_file().exists()


def test_a_project_command_does_not_use_the_systems_temporary_folder(monkeypatch, tmp_path):
    answer = """print('{"ok": true, "message": "started"}')"""
    monkeypatch.setattr(update.build, "command", lambda *args, **kwargs: [sys.executable, "-c", answer])
    monkeypatch.setattr(update.tempfile, "gettempdir", no_temporary)
    releases.cache_dir().mkdir(parents=True, exist_ok=True)
    assert update._project_command(str(tmp_path), "start") == update.Outcome(True, "started")


def test_a_failed_start_after_an_early_error_needs_action(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    server.status = 500
    world.start_fails[world.projects[0].folder] = "the board needs a newer kankan"
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NEEDS_ACTION and err.value.data["installed"] is False
    assert "500" in err.value.message and "the board needs a newer kankan" in err.value.message
    assert states(err.value.data) == {"project0": "failed"}


def test_declining_after_a_cut_off_still_starts_the_recorded_projects(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    cut_off(world, on_stop=lambda folder: kill() if folder == world.projects[1].folder else None)
    data, _ = world.run(confirm=lambda question: False)
    assert world.events == ["check", "confirm", "start project0"]
    assert states(data) == {"project0": "started", "project1": "skipped"}  # project1 was never stopped
    assert not record_file().exists()


def test_a_project_the_user_handled_since_the_cut_off_is_left_alone(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1, 1))
    cut_off(world, on_install=kill)
    first, second = (p.folder for p in world.projects)
    stop_file(first).unlink()  # started by the user
    write_stop(second, "2027-01-01T00:00:00Z")  # stopped again by the user
    monkeypatch.setattr(update, "__version__", NEW)
    data, _ = world.run()
    assert world.events == [] and states(data) == {"project0": "skipped", "project1": "skipped"}
    assert not record_file().exists()


def test_a_project_being_stopped_when_cut_off_is_started_if_it_has_a_stop_record(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))

    def stopping(folder):
        write_stop(folder, "2026-01-01T00:00:00Z")
        kill()

    cut_off(world, on_stop=stopping)
    monkeypatch.setattr(update, "__version__", NEW)
    world.run()
    assert world.events == ["start project0"]


def test_a_second_update_is_refused(server, tmp_path):
    releases.cache_dir().mkdir(parents=True)
    with open(releases.cache_dir() / "update.lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        world = World(tmp_path, agents=(1,))
        with pytest.raises(KankanError) as err:
            world.run()
    assert "another `kankan update`" in err.value.message and world.events == []


@pytest.mark.parametrize("case", ["instance", "partner", "sudo", "checkout"])
def test_update_is_refused(server, tmp_path, monkeypatch, case):
    world = World(tmp_path, agents=(1,))
    if case in ("instance", "partner"):
        monkeypatch.setenv(f"KANKAN_{case.upper()}", "x")
        word = "agent"
    elif case == "sudo":
        monkeypatch.setattr(os, "geteuid", lambda: 0)
        monkeypatch.setenv("SUDO_USER", "someone")
        word = "sudo"
    else:
        monkeypatch.setattr(releases, "updatable", lambda: False)
        word = "not installed by pipx"
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.USAGE_ERROR and word in err.value.message and world.events == []


@pytest.mark.tmux
def test_update_in_an_agents_tmux_session_is_refused(server, tmux_server, monkeypatch, tmp_path):
    tmux_server.new_session("s", str(tmp_path), ["sleep", "60"])
    tmux_server.set_option("s", "@kankan_repo", str(tmp_path))
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
    monkeypatch.setenv("TMUX", "private")
    monkeypatch.setenv("TMUX_PANE", tmux_server.pane_of_session("s"))
    with pytest.raises(KankanError) as err:
        World(tmp_path).run()
    assert "agent" in err.value.message


@pytest.mark.parametrize("version", ["main", "9" * 5000 + ".0.0"], ids=["name", "oversized"])
def test_an_invalid_version_is_a_usage_error(server, tmp_path, version):
    with pytest.raises(KankanError) as err:
        World(tmp_path).run(version)
    assert err.value.status is Status.USAGE_ERROR


def cannot_run(self, args, **kwargs):
    raise OSError("tmux is not there")


def refused(self, args, **kwargs):
    return subprocess.CompletedProcess(args, 1, "", "error connecting to /tmp/x (Permission denied)\n")


@pytest.mark.parametrize("run, error", [(refused, "Permission denied"), (cannot_run, "tmux is not there")])
def test_a_tmux_that_cannot_answer_is_not_no_project_running(monkeypatch, run, error):
    monkeypatch.setattr(Tmux, "run", run)
    with pytest.raises(KankanError) as err:
        update.find_running(print)
    assert err.value.status is Status.NEEDS_ACTION and error in err.value.message
    assert "nothing was installed" in err.value.message


def test_unknown_running_projects_stop_and_install_nothing_but_start_the_recorded_ones(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    monkeypatch.setattr(Tmux, "run", refused)
    commands = world.commands()
    commands.find = update.find_running
    with pytest.raises(KankanError) as err:
        update.run(None, confirm=lambda text: pytest.fail("asked"), say=world.messages.append, commands=commands)
    assert world.events == ["check", "start project0"]
    assert err.value.status is Status.NEEDS_ACTION and "Permission denied" in err.value.message
    assert err.value.data["installed"] is False and states(err.value.data) == {"project0": "started"}
    assert not record_file().exists()


@pytest.mark.parametrize("fails", [False, True])
def test_an_invalid_version_still_starts_the_projects_of_a_cut_off_update(server, tmp_path, fails):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    if fails:
        world.start_fails[world.projects[0].folder] = "the board needs a newer kankan"
    with pytest.raises(KankanError) as err:
        world.run("main")
    assert world.events == ["start project0"]
    assert err.value.status is (Status.NEEDS_ACTION if fails else Status.USAGE_ERROR)
    assert "'main' is not a version" in err.value.message
    assert states(err.value.data) == {"project0": "failed" if fails else "started"}
    assert not record_file().exists()


def test_an_agents_invalid_version_starts_nothing(server, tmp_path, monkeypatch):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    monkeypatch.setenv("KANKAN_INSTANCE", "impl-claude-1")
    with pytest.raises(KankanError) as err:
        world.run("main")
    assert world.events == [] and "agent" in err.value.message
    assert record_file().exists()


# ---------------------------------------------------------------------- the folder the script replaces (T§6.2)

def test_a_pipx_that_installs_elsewhere_stops_nothing_and_names_both_folders(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    world.environment = lambda: tmp_path / "other" / "venvs" / "kankan"
    with pytest.raises(KankanError) as err:
        world.run()
    assert err.value.status is Status.NEEDS_ACTION and world.events == ["check"]
    message = err.value.message
    assert str(tmp_path / "other" / "venvs" / "kankan") in message and str(Path(sys.prefix).resolve()) in message
    for word in ("PIPX_HOME", "PIPX_BIN_DIR", "kankan stop", "kankan start", releases.messages.INSTALL_COMMAND):
        assert word in message


@pytest.mark.parametrize("start_fails", [False, True])
def test_a_pipx_that_installs_elsewhere_starts_the_recorded_projects(server, tmp_path, start_fails):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    if start_fails:
        world.start_fails[world.projects[0].folder] = "the board needs a newer kankan"
    world.environment = lambda: tmp_path / "other" / "venvs" / "kankan"
    with pytest.raises(KankanError) as err:
        world.run(confirm=lambda text: pytest.fail("asked"))
    assert world.events == ["check", "start project0"]
    message = err.value.message
    assert err.value.status is Status.NEEDS_ACTION
    assert str(tmp_path / "other" / "venvs" / "kankan") in message and str(Path(sys.prefix).resolve()) in message
    assert states(err.value.data) == {"project0": "failed" if start_fails else "started"}
    if start_fails:
        assert world.projects[0].folder in message and "newer kankan" in message
    assert not record_file().exists()


def test_the_same_folder_through_a_symbolic_link_is_accepted(server, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(sys.prefix)
    world = World(tmp_path)
    world.environment = lambda: link
    data, _ = world.run()
    assert world.events == ["check", "install"] and data["installed"] is True


def stand_in_pipx(tmp_path, monkeypatch, body):
    """``pipx`` on a PATH of its own; without ``body``, no ``pipx`` at all."""
    folder = tmp_path / "pipx-bin"
    folder.mkdir()
    if body is not None:
        (folder / "pipx").write_text("#!/bin/sh\n" + body)
        (folder / "pipx").chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))


def test_the_folder_is_the_one_pipx_prints(tmp_path, monkeypatch):
    stand_in_pipx(tmp_path, monkeypatch,
                  '[ "$*" = "environment --value PIPX_LOCAL_VENVS" ] && echo "/some/ve nvs "\n')
    assert update.find_environment() == Path("/some/ve nvs /kankan")


PIPX_FAILURES = {"fails": ("echo broken >&2; exit 1\n", "broken"), "prints nothing": ("exit 0\n", "exit code 0"),
                 "missing": (None, "pipx")}


@pytest.mark.parametrize("start_fails", [False, True])
@pytest.mark.parametrize("case", sorted(PIPX_FAILURES))
def test_a_pipx_that_cannot_answer_stops_nothing_but_starts_the_recorded_projects(server, tmp_path, monkeypatch, case,
                                                                                 start_fails):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)
    body, word = PIPX_FAILURES[case]
    if start_fails:
        world.start_fails[world.projects[0].folder] = "the board needs a newer kankan"
    git_path = os.environ["PATH"]
    stand_in_pipx(tmp_path, monkeypatch, body)
    commands = world.commands()
    broken_path = os.environ["PATH"]

    def environment():
        monkeypatch.setenv("PATH", broken_path)
        try:
            return update.find_environment()
        finally:
            monkeypatch.setenv("PATH", git_path)

    monkeypatch.setenv("PATH", git_path)
    commands.environment = environment
    with pytest.raises(KankanError) as err:
        update.run(None, confirm=lambda text: pytest.fail("asked"), say=world.messages.append, commands=commands)
    assert world.events == ["check", "start project0"]
    assert err.value.status is Status.NEEDS_ACTION and word in err.value.message and "pipx" in err.value.message
    assert states(err.value.data) == {"project0": "failed" if start_fails else "started"}
    if start_fails:
        assert world.projects[0].folder in err.value.message and "newer kankan" in err.value.message
    assert not record_file().exists()


def test_a_value_error_before_the_update_starts_the_recorded_projects(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    cut_off(world, on_install=kill)

    def broken():
        raise ValueError("embedded null byte")

    world.environment = broken
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events == ["check", "start project0"]
    assert err.value.status is Status.NEEDS_ACTION and "embedded null byte" in err.value.message
    assert "interrupted" not in err.value.message and not record_file().exists()


# ---------------------------------------------------------------------- looking again (T§6.3, T§6.4)

def adding(world, tmp_path, name="late", agents=2):
    def add(*args):
        world.projects.append(world.folder(tmp_path, name, agents))
    return add


def test_a_project_started_during_the_question_is_asked_about_again(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    add = adding(world, tmp_path)
    questions = []

    def confirm(question):
        questions.append(question)
        if len(questions) == 1:
            add()
        return True

    data, _ = world.run(confirm=confirm)
    assert world.events == ["check", "confirm", "confirm", "stop project0", "stop late", "install", "start project0",
                            "start late"]
    assert "late" not in questions[0]
    assert "project0 (1 agent)" in questions[1] and "late (2 agents)" in questions[1]
    assert {Path(p["folder"]).name: p["agents"] for p in data["projects"]} == {"project0": 1, "late": 2}


def test_declining_the_second_question_changes_nothing(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    add = adding(world, tmp_path)
    answers = iter([True, False])

    def confirm(question):
        answer = next(answers)
        if answer:
            add()
        return answer

    data, text = world.run(confirm=confirm)
    assert world.events == ["check", "confirm", "confirm"] and data["installed"] is False
    assert "kankan stop --graceful" in text and not record_file().exists()


def test_with_yes_a_project_started_meanwhile_is_included_without_a_question(server, tmp_path, monkeypatch, capsys):
    world = World(tmp_path, agents=(1,))
    add = adding(world, tmp_path)
    finds = []
    commands = world.commands()
    original = commands.find

    def find(say):
        finds.append(None)
        if len(finds) == 2:
            add()
        return original(say)

    commands.find = find
    monkeypatch.setattr(update, "default_commands", lambda say: commands)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["update", "--yes"]) == 0
    assert "Go on?" not in capsys.readouterr().err  # where the question is printed
    assert world.events == ["check", "stop project0", "stop late", "install", "start project0", "start late"]


@pytest.mark.parametrize("left", [1, 0])
def test_a_project_that_ends_during_the_question_is_left_out(server, tmp_path, left):
    world = World(tmp_path, agents=(1,) * (left + 1))
    gone = world.projects[-1]

    def confirm(question):
        world.projects.remove(gone)
        return True

    data, _ = world.run(confirm=confirm)
    stays = ["stop project0", "install", "start project0"] if left else ["install"]
    assert world.events == ["check", "confirm", *stays] and data["installed"] is True
    assert len(data["projects"]) == left


def test_with_yes_a_project_that_ends_meanwhile_is_left_out(server, tmp_path, monkeypatch, capsys):
    world = World(tmp_path, agents=(1, 1))
    finds = []
    commands = world.commands()
    original = commands.find

    def find(say):
        finds.append(None)
        if len(finds) == 2:
            world.projects.pop()
        return original(say)

    commands.find = find
    monkeypatch.setattr(update, "default_commands", lambda say: commands)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    assert cli.main(["update", "--yes"]) == 0
    assert "Go on?" not in capsys.readouterr().err  # where the question is printed
    assert world.events == ["check", "stop project0", "install", "start project0"]


def test_each_warning_of_the_searches_is_shown_once(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    finds = []
    commands = world.commands()
    original = commands.find

    def find(say):
        finds.append(None)
        say("cannot read gone")
        if len(finds) > 1:  # a project that becomes unreadable between two searches is still reported
            say("cannot read later")
        return original(say)

    commands.find = find
    data, _ = update.run(None, confirm=lambda text: True, say=world.messages.append, commands=commands)
    assert len(finds) == 3 and data["installed"] is True
    assert world.messages.count("cannot read gone") == 1 and world.messages.count("cannot read later") == 1


def test_a_project_started_during_the_stops_installs_nothing_and_is_named(server, tmp_path):
    world = World(tmp_path, agents=(1,))
    world.on_stop = adding(world, tmp_path)
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events == ["check", "confirm", "stop project0", "start project0"]
    assert err.value.status is Status.NEEDS_ACTION and str(tmp_path / "late") in err.value.message
    assert "`kankan update` again" in err.value.message and err.value.data["installed"] is False


def test_a_stopped_project_started_again_during_the_stops_installs_nothing(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    first, second = (p.folder for p in world.projects)
    world.on_stop = lambda folder: stop_file(first).unlink() if folder == second else None
    with pytest.raises(KankanError) as err:
        world.run()
    assert world.events == ["check", "confirm", "stop project0", "stop project1", "start project1"]
    assert first in err.value.message and states(err.value.data) == {"project0": "skipped", "project1": "started"}


def after_stops(world, action):
    """``world``'s commands, where the search that follows the stops runs ``action`` first."""
    commands = world.commands()
    original = commands.find

    def find(say):
        if "stop project0" in world.events:
            action()
        return original(say)

    commands.find = find
    return commands


def test_a_search_that_fails_after_the_stops_starts_the_stopped_projects(server, tmp_path):
    world = World(tmp_path, agents=(1,))

    def fail():
        raise KankanError(Status.NEEDS_ACTION, "tmux broke")

    with pytest.raises(KankanError) as err:
        update.run(None, confirm=lambda text: True, say=world.messages.append, commands=after_stops(world, fail))
    assert world.events == ["check", "stop project0", "start project0"]
    assert "tmux broke" in err.value.message and err.value.data["installed"] is False


@pytest.mark.parametrize("fails", [False, True])
def test_ctrl_c_during_the_search_after_the_stops_is_an_interruption(server, tmp_path, fails):
    world = World(tmp_path, agents=(1,))

    def interrupt():
        os.kill(os.getpid(), signal.SIGINT)
        if fails:
            raise KankanError(Status.NEEDS_ACTION, "tmux broke")

    with pytest.raises(KankanError) as err:
        update.run(None, confirm=lambda text: True, say=world.messages.append, commands=after_stops(world, interrupt))
    assert world.events == ["check", "stop project0", "start project0"]
    assert "interrupted" in err.value.message and "tmux broke" not in err.value.message


def test_a_tmux_error_at_the_second_search_still_starts_the_recorded_projects(server, tmp_path):
    world = World(tmp_path, agents=(1, 1))
    cut_off(world, on_install=kill)
    stop_file(world.projects[1].folder).unlink()  # one project runs again, the other one is still stopped
    commands = world.commands()
    original = commands.find
    finds = []

    def find(say):
        finds.append(None)
        if len(finds) == 2:
            raise KankanError(Status.NEEDS_ACTION, "tmux broke")
        return original(say)

    commands.find = find
    with pytest.raises(KankanError) as err:
        update.run(None, confirm=lambda text: True, say=world.messages.append, commands=commands)
    assert world.events == ["check", "start project0"]
    assert "tmux broke" in err.value.message and not record_file().exists()


# ---------------------------------------------------------------------- the command line

def cli_world(monkeypatch, world):
    monkeypatch.setattr(update, "default_commands", lambda say: world.commands())


@pytest.mark.parametrize("yes", [False, True])
def test_without_a_terminal_a_running_project_needs_yes(server, tmp_path, monkeypatch, capsys, yes):
    world = World(tmp_path, agents=(1,))
    cli_world(monkeypatch, world)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    code = cli.main(["update", "--yes"] if yes else ["update"])
    err = capsys.readouterr().err
    if yes:
        assert code == 0 and "install" in world.events
    else:
        assert code == Status.USAGE_ERROR.exit_code and "--yes" in err and "install" not in world.events


def test_json_holds_the_versions_and_projects(server, tmp_path, monkeypatch, capsys):
    world = World(tmp_path, agents=(2,))
    cli_world(monkeypatch, world)
    assert cli.main(["update", "--yes", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["from"] == OLD and data["to"] == NEW and data["installed"] is True
    assert data["projects"] == [{"folder": world.projects[0].folder, "agents": 2, "state": "started",
                                 "message": "started"}]


def test_running_prints_the_folders_and_applies_no_refusal(tmp_path, monkeypatch, capsys):
    world = World(tmp_path, agents=(1, 1))
    cli_world(monkeypatch, world)
    monkeypatch.setattr(releases, "updatable", lambda: False)
    assert cli.main(["update", "--running"]) == 0
    assert capsys.readouterr().out == "".join(f"{p.folder}\n" for p in world.projects)
    world.projects.clear()
    assert cli.main(["update", "--running"]) == 0
    assert capsys.readouterr().out == ""


def test_update_needs_no_board_and_hides_running(capsys):
    assert "update" in cli.EXEMPT_COMMANDS
    with pytest.raises(SystemExit):
        cli.build_parser().parse_args(["update", "--help"])
    text = capsys.readouterr().out
    assert "--yes" in text and "--running" not in text


# ---------------------------------------------------------------------- finding running projects

@pytest.mark.tmux
def test_a_running_project_is_found_with_its_agents(tmux_server, monkeypatch, tmp_path):
    processes = [subprocess.Popen(["sleep", "60"]) for _ in range(3)]
    try:
        world = World(tmp_path)
        running, idle = world.folder(tmp_path, "running").folder, world.folder(tmp_path, "idle").folder
        kankan_dir = Path(running) / ".git" / "kankan"
        (kankan_dir / "instances").mkdir(parents=True)

        def record(path, main, process):
            path.write_text(json.dumps({"boot_id": procutil.boot_id(), "identity": {"code": "abc"},
                                        main: {"pid": process.pid, "start": procutil.start_time(process.pid)}}))

        from kankan.config import Paths
        from kankan.instancestate import instances_dir
        folder = instances_dir(Paths.discover(running, raw={}))
        folder.mkdir(parents=True, exist_ok=True)
        record(kankan_dir / "dispatcher.proc.json", "dispatcher", processes[0])
        record(folder / "impl-claude-1.proc.json", "launcher", processes[1])
        record(folder / "review-codex-1.proc.json", "launcher", processes[2])
        for name, repo in (("one", running), ("two", running), ("three", idle), ("four", str(tmp_path / "gone"))):
            tmux_server.new_session(name, str(tmp_path), ["sleep", "60"])
            tmux_server.set_option(name, "@kankan_repo", repo)
        monkeypatch.setenv("KANKAN_TMUX_SOCKET", tmux_server.socket)
        warnings = []
        assert update.find_running(warnings.append) == [update.Running(running, 2)]
        assert len(warnings) == 1 and "gone" in warnings[0]
    finally:
        for process in processes:
            process.kill()
            process.wait()


STRICT_FIND = """import json, os
from kankan import update
warnings = []
found = update.find_running(warnings.append)
print(json.dumps([[os.fsencode(p.folder).hex() for p in found], [p.agents for p in found], warnings]))
"""


@pytest.mark.tmux
def test_a_running_project_in_a_non_ascii_folder_is_found_in_a_strict_c_locale(tmux_server, tmp_path):
    process = subprocess.Popen(["sleep", "60"])
    try:
        folder = World(tmp_path).folder(tmp_path, "\u00c5\u00e9 p").folder
        (Path(folder) / ".git" / "kankan" / "dispatcher.proc.json").write_text(json.dumps(
            {"boot_id": procutil.boot_id(), "identity": {"code": "abc"},
             "dispatcher": {"pid": process.pid, "start": procutil.start_time(process.pid)}}))
        tmux_server.new_session("one", str(tmp_path), ["sleep", "60"])
        tmux_server.set_option("one", "@kankan_repo", folder)
        env = {key: value for key, value in os.environ.items() if key != "TMUX"}
        env.update(LC_ALL="C", PYTHONCOERCECLOCALE="0", PYTHONUTF8="0", PYTHONPATH=str(ROOT),
                   KANKAN_TMUX_SOCKET=tmux_server.socket)
        done = subprocess.run([sys.executable, "-c", STRICT_FIND], env=env, cwd=tmp_path, capture_output=True,
                              text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert json.loads(done.stdout) == [[os.fsencode(folder).hex()], [0], []]
    finally:
        process.kill()
        process.wait()


# ---------------------------------------------------------------------- Ctrl-C to the whole process group

STUB = """import json, os, sys, time
command, folder, shared = sys.argv[1], os.getcwd(), os.environ["SHARED"]
name = command + "-" + os.path.basename(folder)
open(os.path.join(shared, name + ".running"), "w").close()
while not os.path.exists(os.path.join(shared, name + ".go")):
    time.sleep(0.02)
record = os.path.join(folder, ".git", "kankan", "stop.json")
if command == "stop":
    os.makedirs(os.path.dirname(record), exist_ok=True)
    with open(record, "w") as file:
        json.dump({"at": "2026-01-01T00:00:00Z"}, file)
else:
    os.unlink(record)
open(os.path.join(shared, name + ".done"), "w").close()
print(json.dumps({"ok": True, "status": "success", "message": command, "data": {}}))
"""

SCRIPT = b"""#!/bin/bash
[ "$1" = --check ] && exit 0
trap 'touch "$SHARED/install.restored"; exit 130' INT
touch "$SHARED/install.running"
while [ ! -e "$SHARED/install.go" ]; do sleep 0.02; done
touch "$SHARED/install.done"
"""

DRIVER = """import json, os, sys
from pathlib import Path
from kankan import build, cli, releases, update
folders = json.loads(os.environ["FOLDERS"])
releases.updatable = lambda: True
update.__version__ = "0.3.6"
build.command = lambda *args, **kwargs: [sys.executable, os.environ["STUB"], args[0]]
update.find_running = lambda say: [update.Running(folder, 1) for folder in folders
                                   if not os.path.exists(os.path.join(folder, ".git", "kankan", "stop.json"))]
update.find_environment = lambda: Path(sys.prefix).resolve()
before = set()
original = update._install
def install(*args, **kwargs):
    before.update(sys.modules)
    return original(*args, **kwargs)
update._install = install
code = cli.main(["update", "--yes"])
late = sorted(name for name in set(sys.modules) - before if name.startswith("kankan")) if before else []
with open(os.path.join(os.environ["SHARED"], "late.json"), "w") as file:
    json.dump(late, file)
sys.exit(code)
"""


def wait_for(path, process):
    deadline = time.monotonic() + 60
    while not path.exists():
        assert process.poll() is None and time.monotonic() < deadline, f"{path.name}: {process.communicate()}"
        time.sleep(0.02)


@pytest.fixture
def driven(server, tmp_path):
    server.add(NEW, {"install.sh": SCRIPT})
    shared = tmp_path / "shared"
    shared.mkdir()
    (tmp_path / "stub.py").write_text(STUB)
    (tmp_path / "driver.py").write_text(DRIVER)
    world = World(tmp_path, agents=(1, 1))
    env = isolated_env(tmp_path, KANKAN_RELEASES=server.base, SHARED=shared, STUB=tmp_path / "stub.py",
                       FOLDERS=json.dumps([p.folder for p in world.projects]), PYTHONPATH=ROOT)
    processes = []

    def start():
        processes.append(popen_isolated([sys.executable, tmp_path / "driver.py"], env, cwd=tmp_path, text=True,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True))
        return processes[-1]

    yield start, shared
    for name in ("stop-project0", "stop-project1", "start-project0", "start-project1", "install"):
        (shared / f"{name}.go").touch()
    for process in processes:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGKILL)
        process.communicate()


def release(shared, *names):
    for name in names:
        (shared / f"{name}.go").touch()


def test_ctrl_c_during_a_stop_lets_it_finish_and_restarts_without_installing(driven):
    start, shared = driven
    process = start()
    wait_for(shared / "stop-project0.running", process)
    os.killpg(process.pid, signal.SIGINT)
    release(shared, "stop-project0", "start-project0")
    out, err = process.communicate(timeout=60)
    assert process.returncode == Status.NEEDS_ACTION.exit_code, err
    assert (shared / "stop-project0.done").exists() and (shared / "start-project0.done").exists()
    assert not (shared / "install.running").exists() and not (shared / "stop-project1.running").exists()


def test_ctrl_c_during_the_installation_reaches_the_script_and_restarts(driven):
    start, shared = driven
    release(shared, "stop-project0", "stop-project1", "start-project0", "start-project1")
    process = start()
    wait_for(shared / "install.running", process)
    os.killpg(process.pid, signal.SIGINT)
    out, err = process.communicate(timeout=60)
    assert process.returncode == Status.NEEDS_ACTION.exit_code, err
    assert (shared / "install.restored").exists()
    assert (shared / "start-project0.done").exists() and (shared / "start-project1.done").exists()


def test_ctrl_c_during_a_start_goes_on_and_no_module_is_imported_after_installing(driven):
    start, shared = driven
    release(shared, "stop-project0", "stop-project1", "install")
    process = start()
    wait_for(shared / "start-project0.running", process)
    os.killpg(process.pid, signal.SIGINT)
    release(shared, "start-project0", "start-project1")
    out, err = process.communicate(timeout=60)
    assert process.returncode == 0, err
    assert (shared / "start-project1.done").exists() and "being started" in err
    assert json.loads((shared / "late.json").read_text()) == []
