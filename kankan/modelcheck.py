"""Isolated one-shot model probes, polled by launchers and shared across projects."""
from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO, Iterable, Mapping, Sequence


_RETIRED: list[subprocess.Popen[bytes]] = []


def _sanitize(text: str, secrets: Iterable[str] = ()) -> str:
    for value in sorted(secrets, key=len, reverse=True):
        if len(value) >= 4:
            text = text.replace(value, "[redacted]")
    for key, value in os.environ.items():
        if value and len(value) >= 4 and any(word in key.upper() for word in ('TOKEN', 'SECRET', 'PASSWORD', 'API_KEY')):
            text = text.replace(value, '[redacted]')
    text = re.sub(r'(?i)(bearer\s+)\S+', r'\1[redacted]', text)
    text = re.sub(r'(?i)((?:access_token|refresh_token|api_key|password)["\s:=]+)[^\s,"}]+', r'\1[redacted]', text)
    return '\n'.join(text.splitlines()[-8:])[-2000:]


def _kill(process: subprocess.Popen[bytes] | None) -> None:
    if process is not None and process.poll() is None:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _retire(process: subprocess.Popen[bytes] | None) -> None:
    if process is not None and process.poll() is None and process not in _RETIRED:
        _RETIRED.append(process)


def poll_retired() -> set[int]:
    """Keep Popen ownership after bounded cancellation until the child can actually be reaped."""
    _RETIRED[:] = [process for process in _RETIRED if process.poll() is None]
    return {process.pid for process in _RETIRED}


class PolledCommand:
    def __init__(self, argv: Sequence[str], timeout: float, *, cwd: str | os.PathLike[str] | None = None,
                 env: Mapping[str, str] | None = None, output_dir: str | os.PathLike[str] | None = None) -> None:
        self.output: BinaryIO = tempfile.TemporaryFile(dir=output_dir)
        self.deadline: float = time.monotonic() + timeout
        self.kill_deadline: float | None = None
        self.timed_out: bool = False
        self.process: subprocess.Popen[bytes] | None
        try:
            self.process = subprocess.Popen(argv, stdout=self.output, stderr=subprocess.STDOUT,
                stdin=subprocess.DEVNULL, start_new_session=True, cwd=cwd, env=env)
        except OSError:
            self.process = None

    def poll_exit(self) -> tuple[bool, int | None]:
        """No wait(), including after SIGKILL; hand off an unreapable child after a bounded grace."""
        code = self.process.poll() if self.process is not None else 1
        now = time.monotonic()
        if code is not None:
            return True, code
        if self.kill_deadline is None:
            if now < self.deadline:
                return False, None
            self.timed_out = True
            _kill(self.process)
            self.kill_deadline = now+2
            return False, None
        if now < self.kill_deadline:
            return False, None
        _retire(self.process)
        return True, None

    def cancel_child(self) -> None:
        _kill(self.process)
        _retire(self.process)
        if not self.output.closed:
            self.output.close()


def _isolated_directory(prefix: str) -> tempfile.TemporaryDirectory[str]:
    """Ignore inherited TMPDIR; reject repository and instruction-file ancestors explicitly."""
    for root in (Path('/tmp'), Path('/var/tmp')):
        root = root.resolve()
        ancestors = (root, *root.parents)
        if any((parent/'.git').exists() or (parent/'AGENTS.md').exists() or (parent/'CLAUDE.md').exists()
               or ((parent/'HEAD').is_file() and (parent/'objects').is_dir() and (parent/'refs').is_dir())
               for parent in ancestors):
            continue
        try:
            return tempfile.TemporaryDirectory(prefix=prefix, dir=str(root))
        except OSError:
            continue
    raise OSError('no temporary directory outside repositories and instruction files is available')


@dataclass
class CheckSandbox:
    """Where one model check runs: an empty work
    directory and a private home outside every repository, the environment pointing at them, and the secrets a
    failure message must never carry (every string value of the credential files linked into the home)."""
    work: tempfile.TemporaryDirectory[str]
    home: tempfile.TemporaryDirectory[str]
    env: dict[str, str]
    secrets: set[str]

    def message(self, output: BinaryIO) -> str:
        """The last 8 KiB of the check's output, credentials redacted and cut to its last lines."""
        output.seek(0, os.SEEK_END)
        output.seek(max(0, output.tell()-8192))
        return _sanitize(output.read().decode('utf-8', 'replace'), self.secrets)

    def cleanup(self) -> None:
        self.work.cleanup()
        self.home.cleanup()


def check_sandbox(model_check_home: Mapping[str, Any] | None) -> CheckSandbox:
    """Prepare a model check's sandbox for an adapter's ``model_check_home`` (``{"env": ..., "files": [...]}``)."""
    work = _isolated_directory('kankan-model-check-')
    home = _isolated_directory('kankan-model-home-')
    env = dict(os.environ)
    secrets: set[str] = set()
    if model_check_home:
        variable = model_check_home['env']
        source = Path(env.get(variable, str(Path.home()/'.codex')))
        for name in model_check_home.get('files', []):
            original = source / name
            if original.is_file():
                # A CLI failure can echo credential data; none of it belongs in the result cache.
                try:
                    raw = original.read_text()
                    secrets.add(raw.strip())

                    def collect(value: object) -> None:
                        if isinstance(value, str):
                            secrets.add(value)
                        elif isinstance(value, dict):
                            for item in value.values():
                                collect(item)
                        elif isinstance(value, list):
                            for item in value:
                                collect(item)
                    collect(json.loads(raw))
                except (OSError, ValueError):
                    pass
                target = Path(home.name)/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(original.resolve())
        env[variable] = home.name
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR'):
        env.pop(key, None)
    env.update(PWD=work.name, TMPDIR=work.name, TEMP=work.name, TMP=work.name)
    return CheckSandbox(work, home, env, secrets)
