"""Real-process checks for the Inspector supervisor handshake and cleanup."""

import os
import subprocess
import sys
import time
from pathlib import Path

from kankan import procutil
from kankan.config_io import atomic_write_json, read_json


SUPERVISOR = (
    "import sys; from pathlib import Path; "
    "from kankan.inspector_supervisor import supervise; "
    "sys.exit(supervise(Path(sys.argv[1]), int(sys.argv[2]), "
    "[sys.executable, '-c', sys.argv[3]], sys.argv[1], float(sys.argv[4])))"
)


def start_supervisor(folder: Path, code: str) -> tuple[subprocess.Popen[bytes], int, dict[str, object]]:
    read_fd, write_fd = os.pipe()
    child = subprocess.Popen(
        [sys.executable, "-c", SUPERVISOR, str(folder), str(read_fd), code, str(time.time() + 20)],
        pass_fds=(read_fd,), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    os.close(read_fd)
    auth: dict[str, object] = {
        "pid": child.pid, "start": procutil.start_time(child.pid),
        "boot_id": procutil.boot_id(), "generation": "test-generation",
    }
    atomic_write_json(folder / "launch.json", {"generation": auth["generation"], "boot_id": auth["boot_id"]})
    atomic_write_json(folder / "supervisor.json", auth)
    return child, write_fd, auth


def test_revoked_authorization_never_spawns(tmp_path: Path) -> None:
    marker = tmp_path / "spawned"
    child, control, auth = start_supervisor(tmp_path, f"open({str(marker)!r}, 'w').close()")
    atomic_write_json(tmp_path / "supervisor-stop.json", {"generation": auth["generation"]})
    os.write(control, b"S")
    os.close(control)
    child.wait(timeout=10)
    assert not marker.exists()
    assert read_json(tmp_path / "supervisor-result.json", None) == {**auth, "clean": True, "exit_code": None}


def test_closed_control_before_start_records_clean(tmp_path: Path) -> None:
    marker = tmp_path / "spawned"
    child, control, auth = start_supervisor(tmp_path, f"open({str(marker)!r}, 'w').close()")
    os.close(control)
    child.wait(timeout=10)
    assert not marker.exists()
    assert read_json(tmp_path / "supervisor-result.json", None) == {**auth, "clean": True, "exit_code": None}
