"""kankan starts its own processes with the installed kankan, never with a kankan/ package of the working directory."""

import json
import os
import shlex
import shutil
import subprocess
import sys

import pytest

from kankan import __version__, agents_up, auditlog, build, instances, supervisor
from tests.agent_helpers import Agents, configure
from tests.helpers import bind_project, comments_with


@pytest.fixture
def decoy(tmp_path):
    """A directory holding a kankan/ package, like kankan's own repository where its agents run."""
    root = tmp_path / "repo"
    (root / "kankan").mkdir(parents=True)
    (root / "kankan" / "__init__.py").write_text("")
    (root / "kankan" / "__main__.py").write_text("print('decoy kankan')\n")
    (root / "kankan" / "cli.py").write_text("def main():\n    print('decoy kankan')\n    return 0\n")
    return root


def output(argv, cwd) -> str:
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=60).stdout.strip()


def test_python_m_imports_the_working_directory(decoy):
    """Why the bootstrap exists: `-m kankan` runs the decoy."""
    assert output([sys.executable, "-m", "kankan", "--version"], decoy) == "decoy kankan"


def test_command_ignores_the_working_directory(decoy):
    assert output(build.command("--version"), decoy) == f"kankan {__version__}"


def test_supervisor_and_instance_wrapper_use_the_bootstrap(decoy, kproject):
    assert supervisor.child_argv(None) == build.command("dispatcher")
    assert supervisor.child_argv("impl-claude-1") == build.command("launcher", "--instance=impl-claude-1")
    bin_dir = instances.agent_path(kproject.paths, "/usr/bin:/bin").split(":")[0]
    assert output([f"{bin_dir}/kankan", "--version"], decoy) == f"kankan {__version__}"


def test_autostart_unit_ignores_the_working_directory(decoy, kproject):
    line = next(line for line in agents_up.unit_content(kproject).splitlines() if line.startswith("ExecStart="))
    argv = shlex.split(line.removeprefix("ExecStart="))
    assert argv == build.command("up")
    assert output(argv[:-1] + ["--version"], decoy) == f"kankan {__version__}"


# ---------------------------------------------------------------------- another copy of kankan (kankan-path F§6)

COPY_VERSION = "9.9.9"
MARKER = "COPY-ONLY SKILL TEXT"
SKILL = "kankan-review"
OTHER_CODE = "0123456789ab"


def make_copy(root, version=COPY_VERSION):
    """A copy of the package with another skill text and, unless None, another version; returns its directory."""
    package = root / "copy" / "kankan"
    shutil.copytree(build.PACKAGE, package, ignore=shutil.ignore_patterns("__pycache__"))
    if version:
        (package / "VERSION").write_text(version + "\n")
    with (package / "skills" / SKILL / "SKILL.md").open("a") as text:
        text.write(f"\n{MARKER}\n")
    return package


class Seat:
    """An impl agent whose launcher runs the checkout, calling kankan through a copy from its worktree."""

    def __init__(self, repo, fake, monkeypatch, copy):
        self.fake, self.copy, self.repo = fake, copy, repo
        self.project = bind_project(repo, fake, monkeypatch, normalization=False)
        configure(self.project, monkeypatch)
        self.agents = Agents(self.project, fake, monkeypatch)
        self.card = fake.add_card(self.project.cfg.lists["impl"], "Card", desc="Card specification.")
        self.agent = self.agents.activate(self.card, "impl")
        self.launched()
        self.agent.env()

    def launched(self, **changes):
        """Write the launcher's process record: the checkout's identity with ``changes``."""
        instances.write_proc(self.project, self.agent.instance, identity={**build.identity(), **changes})

    def run(self, *argv, cwd=None, own=None, agent=True, copy=True):
        """``kankan <argv>`` as a subprocess, through the copy (or the checkout)."""
        env = {key: value for key, value in os.environ.items()
               if key not in ("KANKAN_OWN_CODE", "KANKAN_PARTNER", "KANKAN_PARTNER_DIR", "PYTHONPATH")}
        if not agent:
            for key in ("KANKAN_INSTANCE", "KANKAN_SESSION", "KANKAN_PROJECT"):
                env.pop(key, None)
        if own is not None:
            env["KANKAN_OWN_CODE"] = own
        command = build.command(*argv)
        if copy:  # the copy's parent first on sys.path, as an editable install puts its checkout there
            command[2] = build.BOOTSTRAP.replace("from kankan.cli",
                                                 f"sys.path.insert(0, {str(self.copy.parent)!r}); from kankan.cli")
        return subprocess.run(command, cwd=cwd or self.agent.worktree, env=env, capture_output=True, text=True,
                              timeout=60)

    def json(self, *argv, code=0, **kwargs):
        done = self.run(*argv, "--json", **kwargs)
        assert done.returncode == code, (done.stdout, done.stderr)
        return json.loads(done.stdout.strip().splitlines()[-1])

    def comments(self):
        return {card_id: list(self.fake.card_comments(card_id)) for card_id in self.fake.state["cards"]}

    def events(self, name):
        return [entry for entry in auditlog.read(self.project.paths) if entry["event"] == name]

    def redirections(self):
        found = self.events("command_redirected")
        for entry in found:
            assert (entry["instance"], entry["package"], entry["called"]) == \
                (self.agent.instance, str(build.PACKAGE), str(self.copy))
        return [entry["command"] for entry in found]

    def has_error(self):
        return self.project.cfg.labels["error"] in self.fake.state["cards"][self.card["id"]]["idLabels"]

    def assert_refused(self, text):
        """``note`` through the copy ends with ``config_error``, `Error` and one comment on the card."""
        before = self.fake.card_comments(self.card["id"])
        envelope = self.json("note", text, code=40)
        assert envelope["status"] == "config_error"
        assert self.has_error()
        added = self.fake.card_comments(self.card["id"])[len(before):]
        assert len(added) == 1 and not comments_with(self.fake, self.card["id"], text)
        return added[0]


@pytest.fixture
def seat_factory(git_repo, fake_trello, monkeypatch, tmp_path):
    seats = []

    def make(version=COPY_VERSION):
        seats.append(Seat(git_repo, fake_trello, monkeypatch, make_copy(tmp_path, version)))
        assert seats[-1].run("--version").stdout.strip() == f"kankan {version or __version__}"
        return seats[-1]

    yield make
    for seat in seats:
        seat.agents.release_all()


def test_a_task_and_a_note_through_the_copy_are_handed_over(seat_factory):
    seat = seat_factory()
    before = seat.comments()
    assert seat.json("task")["ok"]
    assert seat.json("note", "from the copy")["ok"]
    after = seat.comments()
    assert after.keys() == before.keys()
    assert len(comments_with(seat.fake, seat.card["id"], "from the copy")) == 1
    assert {card: len(texts) for card, texts in after.items()} == \
        {card: len(texts) + (card == seat.card["id"]) for card, texts in before.items()}
    assert not seat.has_error()
    assert not seat.events("alert_posted") and not seat.events("inspector_occurrence")
    assert seat.redirections() == ["task", "note"]


@pytest.mark.parametrize("version", [COPY_VERSION, None], ids=["other-version", "same-version"])
def test_a_skill_shown_through_the_copy_is_the_launchers(seat_factory, version):
    seat = seat_factory(version)
    shown = seat.json("skill", "show", SKILL)["data"]
    assert shown == seat.json("skill", "show", SKILL, copy=False)["data"]
    assert MARKER not in shown["text"]
    assert seat.redirections() == ["skill"]


def read_and_edit(seat, card_id, desc, **run):
    """``card read`` and ``card edit`` of ``card_id``, checked against the fake board (card reading and editing)."""
    assert seat.json("card", "read", card_id, **run)["data"]["desc"] == seat.fake.state["cards"][card_id]["desc"]
    assert seat.json("card", "edit", card_id, desc, **run)["data"]["card"] == card_id
    assert seat.fake.state["cards"][card_id]["desc"] == desc


def test_a_card_added_through_the_copy_is_created_once(seat_factory):
    seat = seat_factory()
    before = set(seat.fake.state["cards"])
    added = seat.json("card", "add", "kk: Analysis", "From the copy", "Description.")["data"]
    assert set(seat.fake.state["cards"]) - before == {added["card"]}
    assert seat.redirections() == ["card"]
    read_and_edit(seat, added["card"], "Changed through the copy.")
    assert seat.redirections() == ["card"] * 3


def test_an_upgrade_is_reported_with_the_installed_version(seat_factory):
    seat = seat_factory()
    seat.launched(code=OTHER_CODE, version="0.0.1")
    comment = seat.assert_refused("after the upgrade")
    assert "0.0.1" in comment and __version__ in comment and COPY_VERSION not in comment
    assert seat.redirections() == ["note"]


@pytest.mark.parametrize("broken, version", [
    ("no-interpreter", COPY_VERSION), ("no-package-directory", COPY_VERSION), ("another-package", COPY_VERSION),
    ("no-interpreter", None), ("no-package-directory", None),  # equal code hashes: only the skill texts differ
])
def test_a_launchers_kankan_that_cannot_run_is_a_refusal(seat_factory, tmp_path, broken, version):
    seat = seat_factory(version)
    if broken == "no-interpreter":
        seat.launched(python=str(tmp_path / "gone" / "python"))
    elif broken == "no-package-directory":
        seat.launched(package=str(tmp_path / "gone" / "kankan"))
    else:  # the interpreter starts the checkout, not the recorded package: handed over once, never again
        other = tmp_path / "other" / "kankan"
        other.mkdir(parents=True)
        (other / "__init__.py").write_text("")
        seat.launched(package=str(other), code=OTHER_CODE)
    seat.assert_refused("cannot run")
    assert seat.redirections() == (["note"] if broken == "another-package" else [])


@pytest.mark.parametrize("broken", ["no-interpreter", "no-package-directory"])
def test_a_skill_and_a_card_still_run_the_copy_when_the_launchers_cannot(seat_factory, tmp_path, broken):
    seat = seat_factory(None)
    if broken == "no-interpreter":
        seat.launched(python=str(tmp_path / "gone" / "python"))
    else:
        seat.launched(package=str(tmp_path / "gone" / "kankan"))
    assert MARKER in seat.json("skill", "show", SKILL)["data"]["text"]
    before = set(seat.fake.state["cards"])
    added = seat.json("card", "add", "kk: Analysis", "Still the copy", "Description.")["data"]
    assert set(seat.fake.state["cards"]) - before == {added["card"]}
    read_and_edit(seat, added["card"], "Changed by the copy.")
    assert seat.redirections() == [] and not seat.has_error()


def test_other_commands_and_no_agent_run_the_copy(seat_factory):
    seat = seat_factory()  # the factory checked `--version`
    assert seat.json("status")["ok"]
    shown = seat.json("skill", "show", SKILL, cwd=seat.repo, agent=False)["data"]
    assert MARKER in shown["text"]
    assert seat.redirections() == []


def test_own_code_runs_the_copy(seat_factory):
    seat = seat_factory()
    assert MARKER in seat.json("skill", "show", SKILL, own="1")["data"]["text"]
    before = set(seat.fake.state["cards"])
    added = seat.json("card", "add", "kk: Analysis", "Own code", "Description.", own="1")["data"]
    assert set(seat.fake.state["cards"]) - before == {added["card"]}
    read_and_edit(seat, added["card"], "Changed by own code.", own="1")
    comments = seat.fake.card_comments(seat.card["id"])
    assert seat.json("note", "own code", code=40, own="1")["status"] == "config_error"
    assert seat.has_error() and len(seat.fake.card_comments(seat.card["id"])) == len(comments) + 1
    assert not comments_with(seat.fake, seat.card["id"], "own code")
    assert seat.redirections() == []
