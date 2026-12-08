"""`kankan autostart` of version 0.2 (agents technical §7.2): the user unit that runs `kankan up` with the saved
configuration at boot. (Its rewrite by `doctor` when `kankan` or a harness is missing from its `PATH` is tested
with `doctor`.)"""
import sys

import pytest

from kankan import build
from kankan.errors import KankanError, Status
from kankan.v2 import agents_up
from kankan.v2.config import save_config
from tests.v2.helpers import bind_project_v2

OPUS = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    project.cfg.agents = {"phases": {"analysis": [{"type": OPUS, "max": 1}], "impl": [{"type": OPUS, "max": 2},
                                                                                     {"type": CODEX, "max": 1}],
                                     "review": [{"type": CODEX, "max": 1}], "integration": [{"type": OPUS, "max": 1}]},
                          "teamreview": [], "order": ["analysis", "impl", "review", "integration"]}
    save_config(project.paths, project.cfg)
    return project


@pytest.fixture
def systemctl(monkeypatch):
    calls = []
    monkeypatch.setattr(agents_up, "systemctl", lambda *args: calls.append(args))
    return calls


def test_unit_runs_up_in_the_clone_with_the_agents_path(project, agent_path):
    """The unit is deterministic: `ExecStart` runs this installation's kankan (`v2 up`, no arguments: the saved
    configuration) in the clone; its `PATH` holds the directories of `kankan` and of each configured harness, then
    the system directories."""
    text = agents_up.unit_content(project)
    assert text == agents_up.unit_content(project)
    assert f"WorkingDirectory={project.paths.repo}\n" in text
    assert f'ExecStart={sys.executable} -c "{build.BOOTSTRAP}" v2 up\n' in text
    path = next(line for line in text.splitlines() if line.startswith("Environment=PATH="))[len("Environment=PATH="):]
    parts = path.split(":")
    assert parts[0] == str(agent_path)  # kankan, claude and codex all live there in the tests
    assert parts[-3:] == ["/usr/local/bin", "/usr/bin", "/bin"]
    assert agents_up.unit_name(project.paths) == "kankan-up@proj.service"


def test_enable_and_disable(project, systemctl, agent_path):
    path = agents_up.unit_path(project.paths)
    warnings = agents_up.autostart_enable(project)
    assert isinstance(warnings, list)
    assert path.read_text() == agents_up.unit_content(project)
    assert systemctl == [("daemon-reload",), ("enable", "kankan-up@proj.service")]
    assert agents_up.autostart_disable(project.paths) is True and not path.exists()
    assert systemctl[2:] == [("disable", "kankan-up@proj.service"), ("daemon-reload",)]
    assert agents_up.autostart_disable(project.paths) is False


def test_enable_without_a_saved_configuration_is_refused(project, systemctl):
    project.cfg.agents = {}
    with pytest.raises(KankanError) as err:
        agents_up.autostart_enable(project)
    assert err.value.status == Status.USAGE_ERROR and "kankan up" in err.value.message
    assert systemctl == [] and not agents_up.unit_path(project.paths).exists()


def test_systemctl_failure_is_needs_action(project, monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    with pytest.raises(KankanError) as err:
        agents_up.systemctl("daemon-reload")
    assert err.value.status == Status.NEEDS_ACTION and "systemctl --user daemon-reload" in err.value.message


def test_cli_autostart(project, systemctl, monkeypatch, capsys):
    from kankan.v2 import cli
    monkeypatch.chdir(project.paths.repo)
    assert cli.main(["autostart", "enable"]) == 0
    assert "kankan-up@proj.service" in capsys.readouterr().out
    assert cli.main(["autostart", "disable"]) == 0
    assert "autostart disabled" in capsys.readouterr().out
    assert cli.main(["autostart", "disable"]) == 0
    assert "was not enabled" in capsys.readouterr().out
