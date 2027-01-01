"""Public CLI and per-instance fake harnesses for the private-tmux journeys."""

import json
import os
import subprocess
from pathlib import Path

from kankan import build
from kankan.project import Project
from tests.conftest import git
from tests.fakes.fake_trello import KEY, TOKEN
from tests.helpers import write_settings
from tests.process_speed import apply

ROOT = Path(__file__).resolve().parent.parent
HOOKS = Path(__file__).resolve().parent / "process_hooks"


def command(repo, *args):
    proc = subprocess.run(build.command(*args, "--json"), cwd=repo, stdin=subprocess.DEVNULL,
                          text=True, capture_output=True, timeout=100)
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)["data"]


def initialize(repo, fake, monkeypatch, tmux, scenarios, scripts):
    # slow-tests technical §1/§2: the test process judges the settings as its children will; the hook folder comes
    # first on PYTHONPATH (an existing one is kept, the checkout root next), so the dispatcher and the launchers,
    # which inherit the variable through the private tmux server, run the hook; a one-second wait poll cycle and no
    # status line processes in the fake agents. poll_seconds and settings_poll_seconds stay 5, KANKAN_SCREEN_POLL 0.2.
    apply(monkeypatch.setattr)
    rest = [part for part in os.environ.get("PYTHONPATH", "").split(os.pathsep)
            if part and part not in (str(HOOKS), str(ROOT))]
    for name, value in {"KANKAN_TRELLO_URL": fake.url, "KANKAN_TRELLO_KEY": KEY, "KANKAN_TRELLO_TOKEN": TOKEN,
                        "KANKAN_TMUX_SOCKET": tmux.socket, "FAKE_AGENT_SCENARIO_DIR": str(scenarios),
                        "KANKAN_SCREEN_POLL": "0.2",
                        "KANKAN_TEST_HOOK_LOG": str(scenarios / "hook.log"),
                        "PYTHONPATH": os.pathsep.join([str(HOOKS), str(ROOT), *rest])}.items():
        monkeypatch.setenv(name, value)
    scenarios.mkdir()
    for instance, steps in scripts.items():
        (scenarios / f"{instance}.json").write_text(json.dumps({
            "log": str(scenarios / f"{instance}.log"), "status_line": False, "steps": [{"shell": s} for s in steps]}))
    board = fake.add_board("journey")
    command(repo, "init", board["url"])
    write_settings(repo, {"poll_seconds": 5, "wait_poll_seconds": 1, "settings_poll_seconds": 5,
                          "ready_settle_seconds": 0, "write_quiet_seconds": 0,
                          "suite_warden": False, "test_command": "test -f README.md",
                          **{f"workflow.skip-{artifact}": True for artifact in
                             ("functional-specification", "technical-specification", "implementation-plan")}})
    git(repo, "add", "kankan.tune")
    git(repo, "commit", "-qm", "Configure the journey")
    return Project.open(repo)


def start(repo):
    return command(repo, "up", *(f"{phase}=claude-opus55-medium:1" for phase in ("analysis", "impl", "review", "integration")))


def diagnostics(project, scenarios):
    logs = {p.name: p.read_text()[-3000:] for p in scenarios.glob("*.log")}
    log = project.paths.kankan_dir / "log.jsonl"
    return logs, log.read_text()[-5000:] if log.exists() else ""
