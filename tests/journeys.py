"""Public CLI and per-instance fake harnesses for the private-tmux journeys."""

import json
import subprocess

from kankan import build
from kankan.project import Project
from tests.conftest import git
from tests.fakes.fake_trello import KEY, TOKEN
from tests.helpers import write_settings


def command(repo, *args):
    proc = subprocess.run(build.command(*args, "--json"), cwd=repo, stdin=subprocess.DEVNULL,
                          text=True, capture_output=True, timeout=100)
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return json.loads(proc.stdout)["data"]


def initialize(repo, fake, monkeypatch, tmux, scenarios, scripts):
    for name, value in {"KANKAN_TRELLO_URL": fake.url, "KANKAN_TRELLO_KEY": KEY, "KANKAN_TRELLO_TOKEN": TOKEN,
                        "KANKAN_TMUX_SOCKET": tmux.socket, "FAKE_AGENT_SCENARIO_DIR": str(scenarios),
                        "KANKAN_SCREEN_POLL": "0.2"}.items():
        monkeypatch.setenv(name, value)
    scenarios.mkdir()
    for instance, steps in scripts.items():
        (scenarios / f"{instance}.json").write_text(json.dumps({
            "log": str(scenarios / f"{instance}.log"), "steps": [{"shell": s} for s in steps]}))
    board = fake.add_board("journey")
    command(repo, "init", board["url"])
    write_settings(repo, {"poll_seconds": 5, "wait_poll_seconds": 5, "settings_poll_seconds": 5,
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
