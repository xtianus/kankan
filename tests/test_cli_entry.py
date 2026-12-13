"""The public command line accepts JSON on either side of the command name."""
import pytest

from kankan import cli


@pytest.mark.parametrize("argv", [["--json", "status"], ["status", "--json"]])
def test_command_receives_json_flag(argv, monkeypatch):
    received = []
    monkeypatch.setattr(cli, "is_exempt", lambda args: True)
    monkeypatch.setitem(cli.COMMANDS, "status", lambda args: received.append(args.json) or {})
    assert cli.main(argv) == 0
    assert received == [True]
