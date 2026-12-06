"""The hidden ``kankan v2`` entry (removed at the swap): it forwards every argument to the v2 CLI before the v1
parser sees any."""
import json
import subprocess
import sys

import pytest

from kankan import __version__, cli
from kankan.v2 import cli as v2_cli
from tests.conftest import ROOT


@pytest.mark.parametrize("flags", [["--version"], ["--help"], ["--json"], ["--json", "--version"], ["status", "--json"]])
def test_v2_entry_forwards_the_remaining_arguments_unchanged(monkeypatch, flags):
    seen = []
    monkeypatch.setattr(v2_cli, "main", lambda argv: seen.append(argv) or 7)
    assert cli.main(["v2", *flags]) == 7
    assert seen == [flags]


def test_hidden_v2_entry_reaches_v2_cli_including_flags(tmp_path, capsys):
    with pytest.raises(SystemExit) as exit_info:
        cli.main(["v2", "--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"kankan {__version__}\n"

    with pytest.raises(SystemExit) as exit_info:
        cli.main(["v2", "--help"])
    assert exit_info.value.code == 0
    out = capsys.readouterr().out
    assert "usage: kankan v2" in out

    assert cli.main(["v2", "--json"]) == 41  # usage_error: no command yet, answered in the JSON envelope
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] is False and envelope["status"] == "usage_error"

    # the real process: ``--json`` is not swallowed by the v1 parser, and ``v2`` is not a v1 command
    result = subprocess.run([sys.executable, "-m", "kankan", "v2", "--json"], capture_output=True, text=True,
                            cwd=tmp_path, env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PYTHONPATH": str(ROOT)})
    assert result.returncode == 41, result.stderr
    assert json.loads(result.stdout)["status"] == "usage_error"


def test_v2_is_not_a_listed_v1_command(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert " v2" not in capsys.readouterr().out
