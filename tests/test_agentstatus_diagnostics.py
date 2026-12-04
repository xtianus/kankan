import json
from pathlib import Path
from types import SimpleNamespace

from kankan import cli, diag, seats, tmux
from kankan.config import atomic_write_json


SCREEN = Path(__file__).parent / "fixtures" / "screens" / "ready__codex_ready.txt"
LAST = {"status": "busy", "value": "working", "at": 1_000.0}


def test_status_shows_latest_event_and_silent_only_for_configured_channels(kproject, monkeypatch):
    seats.ensure_created(kproject, "codex-1", "codex")
    seats.ensure_created(kproject, "codex-2", "codex")
    seats.ensure_created(kproject, "claude-1", "claude")
    for seat in ("codex-1", "codex-2", "claude-1"):
        atomic_write_json(kproject.paths.seats_dir / f"{seat}.state.json",
                          {"status_last": LAST, "status_silent": seat == "codex-2"})
    monkeypatch.setattr(diag, "time", SimpleNamespace(time=lambda: 1_012.0))

    data = diag.status(kproject)
    rows = {row["seat"]: row for row in data["seats"]}
    assert rows["codex-1"]["status_last"] == LAST
    assert rows["codex-2"]["status_silent"] is True
    assert "status_last" not in rows["claude-1"]
    lines = diag.status_text(data).splitlines()
    assert any("codex-1" in line and "(status: busy 12s ago)" in line for line in lines)
    assert any("codex-2" in line and "(status: silent)" in line for line in lines)
    assert all("(status:" not in line for line in lines if "claude-1" in line)


def test_adapter_check_saved_screen_explains_channel_is_unavailable(capsys):
    assert cli.main(["adapter", "check", str(SCREEN)]) == 0
    assert "A saved screen cannot show the status channel." in capsys.readouterr().out


def test_adapter_check_seat_shows_channel_settings_and_event(kproject, monkeypatch, capsys):
    monkeypatch.chdir(kproject.paths.repo)
    monkeypatch.setattr(tmux.Tmux, "pane_of_session", lambda self, session: "%7")
    monkeypatch.setattr(tmux.Tmux, "capture", lambda self, pane: SCREEN.read_text())
    atomic_write_json(kproject.paths.seats_dir / "codex-1.state.json", {"status_last": LAST})

    assert cli.main(["adapter", "check", "codex-1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["status"]["osc"] == 7501
    assert data["status"]["confirm"]["prompt"] == ["busy"]
    assert data["status_last"] == LAST
    assert cli.main(["adapter", "check", "codex-1"]) == 0
    out = capsys.readouterr().out
    config_line = next(line for line in out.splitlines() if line.startswith("status channel: "))
    event_line = next(line for line in out.splitlines() if line.startswith("last status: "))
    assert json.loads(config_line.removeprefix("status channel: "))["osc"] == 7501
    assert json.loads(event_line.removeprefix("last status: ")) == LAST


def test_adapter_check_hides_stale_event_when_status_override_disables_channel(kproject, monkeypatch, capsys):
    monkeypatch.chdir(kproject.paths.repo)
    monkeypatch.setattr(tmux.Tmux, "pane_of_session", lambda self, session: "%7")
    monkeypatch.setattr(tmux.Tmux, "capture", lambda self, pane: SCREEN.read_text())
    atomic_write_json(kproject.paths.kankan_dir / "agents.json", {"codex": {"status": None}})
    atomic_write_json(kproject.paths.seats_dir / "codex-1.state.json", {"status_last": LAST})

    assert cli.main(["adapter", "check", "codex-1", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)["data"]
    assert data["state"] == "ready"
    assert data["status"] is None
    assert data["status_last"] is None
