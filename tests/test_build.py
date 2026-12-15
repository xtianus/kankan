"""kankan starts its own processes with the installed kankan, never with a kankan/ package of the working directory."""

import shlex
import subprocess
import sys

import pytest

from kankan import __version__, agents_up, build, instances, supervisor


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
