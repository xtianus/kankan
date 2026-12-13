"""``kankan supervisor --instance=<instance>`` and ``kankan supervisor --dispatcher`` (workflow technical §1.1, agents
technical §5.1, §6.1). Copied from ``kankan/supervisor.py``: the pane's first process starts the launcher of an
instance, or the dispatcher, and restarts it when it dies; after 5 failures in 10 minutes it gives up, records
``gave_up`` in the process record and posts alert A3. An exit with ``FATAL_EXIT`` (a configuration problem) is not
restarted."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path
from typing import List, Optional

from kankan import build

MAX_RESTARTS = 5
WINDOW_SECONDS = 600
FATAL_EXIT = 3
START_FAILED_EXIT = 4


def _ignore_job_signals() -> None:
    for sig in (signal.SIGINT, signal.SIGTSTP, signal.SIGQUIT):
        signal.signal(sig, signal.SIG_IGN)


def child_argv(instance: Optional[str]) -> List[str]:
    """The launcher of ``instance`` (as ``--instance=<name>``: the ``=`` keeps ``airesumer.sh`` from mistaking the
    process for an agent), or the dispatcher when ``instance`` is None."""
    return build.command("launcher", f"--instance={instance}") if instance else build.command("dispatcher")


def _proc_path(cwd: str, instance: Optional[str]) -> Optional[Path]:
    try:
        from kankan.config import discover
        from kankan.instances import proc_path
        paths = discover(Path(cwd))
    except Exception:  # noqa: BLE001 - the supervisor keeps its pane whatever happens
        return None
    return proc_path(paths, instance) if instance else paths.kankan_dir / "dispatcher.proc.json"


def _record_gave_up(cwd: str, instance: Optional[str]) -> None:
    """Record ``gave_up`` in the process record (agents T§4.2, §6.2: a given-up instance is not restarted until ``up``
    or ``start`` clears it). Best effort; the other fields are kept."""
    path = _proc_path(cwd, instance)
    if path is None:
        return
    try:
        from kankan import clock
        from kankan.config import atomic_write_json, read_json
        data = read_json(path, None)
        data = data if isinstance(data, dict) else {}
        data["gave_up"] = True
        data["gave_up_at"] = clock.iso(clock.now())
        atomic_write_json(path, data)
    except Exception:  # noqa: BLE001 - best effort
        pass


def _alert_gave_up(cwd: str, instance: Optional[str], count: int, code: int) -> None:
    """Alert A3 (agents T§10), naming the instance or the dispatcher; best effort."""
    from kankan import messages
    try:
        from kankan import alerts
        from kankan.project import Project
        project = Project.open(cwd)
    except Exception as err:  # noqa: BLE001 - the supervisor keeps its pane whatever happens
        print(messages.SUPERVISOR_ALERT_NOT_POSTED.format(error=err), flush=True)
        return
    alerts.post(project, "instance_given_up", messages.ALERT_GAVE_UP.format(count=count, minutes=WINDOW_SECONDS // 60,
                                                                            code=code), instance=instance or "dispatcher")


def _startup_below_threshold(cwd: str, instance: str) -> bool:
    """Let rapid startup failures reach the configured threshold before applying the restart limit."""
    from kankan import instancestate, tune
    from kankan.config import discover
    from kankan.errors import KankanError
    try:
        paths = discover(cwd)
        state = instancestate.load_state(paths, instance)
        count = (state.start_failures or {}).get("count")
        threshold = tune.Settings.load(paths.repo).get("start_failure_threshold")
        return isinstance(count, int) and 0 < count < threshold
    except (KankanError, OSError, ValueError):
        return False


def run(project_cwd: str, instance: Optional[str]) -> int:
    """Supervise the launcher of ``instance``, or the dispatcher when it is None."""
    from kankan import messages
    _ignore_job_signals()
    env = dict(os.environ)
    if os.getsid(0) == os.getpid():
        env["KANKAN_SUPERVISOR_PID"] = str(os.getpid())
    restarts: List[float] = []
    delay = 2
    what = instance or "dispatcher"
    while True:
        child = subprocess.Popen(child_argv(instance), cwd=project_cwd, env=env)
        code = child.wait()
        if code == 0:
            return 0
        if code == FATAL_EXIT:
            _record_gave_up(project_cwd, instance)
            print(messages.SUPERVISOR_FATAL.format(what=what), flush=True)
            time.sleep(600)
            return 1
        now = time.monotonic()
        restarts = [t for t in restarts if now - t < WINDOW_SECONDS]
        if len(restarts) >= MAX_RESTARTS and not (
                code == START_FAILED_EXIT and instance and _startup_below_threshold(project_cwd, instance)):
            _record_gave_up(project_cwd, instance)
            print(messages.SUPERVISOR_GAVE_UP.format(what=what, count=len(restarts) + 1,
                                                     minutes=WINDOW_SECONDS // 60, code=code), flush=True)
            _alert_gave_up(project_cwd, instance, len(restarts) + 1, code)
            while True:  # keep the error visible in the pane until the user closes it
                time.sleep(3600)
        restarts.append(now)
        print(messages.SUPERVISOR_RESTART.format(what=what, code=code, delay=delay), flush=True)
        time.sleep(delay)
        delay = min(delay * 2, 60)
