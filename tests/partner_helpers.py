"""Shared set-up of the strong-weak tests (strong-weak T§14): a project whose implementer `impl-claude-1` holds an
implementation card, `Partner Agents` seeded with a Claude and a Codex partner, and both adapters' partner templates
running ``tests/fakes/fake_partner.py``."""
import json
import sys
import time
from pathlib import Path

from kankan import partners, tune
from kankan.config import save_config
from tests.agent_helpers import Agents, configure

FAKE = str(Path(__file__).parent / "fakes" / "fake_partner.py")
CLAUDE_PARTNER = "claude-sonnet46-low"
CODEX_PARTNER = "codex-gpt61sol-low"
SESSION = "11111111-2222-3333-4444-555555555555"


def templates(report: bool = True) -> dict:
    """The partner templates of both harnesses, with their full-access arguments, running the fake partner."""
    tail = ["--report", "{report}"] if report else []
    claude = [sys.executable, FAKE, "--dangerously-skip-permissions", "--model", "{model}", "--effort", "{effort}"]
    codex = [sys.executable, FAKE, "--dangerously-bypass-approvals-and-sandbox", "--model", "{model}", "--effort",
             "{effort}"]
    return {"claude": {"partner": claude + tail, "partner_fork": claude + ["--resume", "{session}"] + tail,
                       "session_env": "CLAUDE_CODE_SESSION_ID"},
            "codex": {"partner": codex + tail, "partner_fork": [], "session_env": "CODEX_THREAD_ID"}}


def set_up(project, fake, monkeypatch, report: bool = True, partners_list=(CLAUDE_PARTNER, CODEX_PARTNER)):
    """Configure the project for partners; returns the ``Agents`` of the test (release them at its end)."""
    configure(project, monkeypatch)
    project.cfg.agents["partners"] = list(partners_list)
    save_config(project.paths, project.cfg)
    folder = project.paths.repo / tune.TUNE_DIR
    folder.mkdir(exist_ok=True)
    (folder / "agents.json").write_text(json.dumps(templates(report)))
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    monkeypatch.delenv("CODEX_THREAD_ID", raising=False)
    monkeypatch.delenv(partners.ENV_VAR, raising=False)
    return Agents(project, fake, monkeypatch)


def implementer(project, fake, agents, title="Implement me"):
    card = fake.add_card(project.cfg.lists["impl"], title, desc="Build the thing.")
    return card, agents.activate(card, "impl")


def brief(tmp_path, *lines, name="brief.md") -> str:
    path = tmp_path / name
    path.write_text("Do the subtask.\n" + "".join(f"FAKE: {line}\n" for line in lines))
    return str(path)


def record(project, agent, n=1):
    task_id = agent.state().task["id"]
    return partners.read_attempt(partners.task_dir(project.paths, agent.instance, task_id) / str(n))


def wait_final(project, agent, n=1, timeout=30.0):
    """The attempt's record once it is final (the runner works in the background)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        found = record(project, agent, n)
        if found and found.get("status") in partners.FINAL:
            return found
        time.sleep(0.05)
    raise AssertionError(f"attempt {n} still {record(project, agent, n)}")
