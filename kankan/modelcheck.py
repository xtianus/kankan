"""Isolated one-shot model probes, polled by launchers and shared across projects, and the reading of a probe's
output (claude-model-checks T§1)."""
from __future__ import annotations

import json
import hashlib
import os
import re
import signal
import stat
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO, Iterable, Mapping, Optional, Sequence

if TYPE_CHECKING:
    from kankan.adapters import Adapter

TAIL_BYTES = 8192  # the end of a probe's output that is read, in memory
LOGIN_CHECK_SECONDS = 15.0  # the bound of the login check that confirms a probe's authentication diagnostic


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
        if any((parent/'.git').exists() or (parent/'AGENTS.md').exists() or (parent/'CLAUDE.md').exists() or (parent/'GEMINI.md').exists()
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
    credential_files: list[str] = field(default_factory=list)

    def message(self, output: BinaryIO) -> str:
        """The last 8 KiB of the check's output, credentials redacted and cut to its last lines."""
        return self.redact(tail(output))

    def redact(self, text: str) -> str:
        """``text`` with the credentials redacted, cut to its last lines."""
        return _sanitize(text, self.secrets)

    def cleanup(self) -> None:
        self.work.cleanup()
        self.home.cleanup()


TOML_STRING = re.compile(r"""=\s*["']([^"'\n]*)["']""")
XDG_ROOTS = ('XDG_CONFIG_HOME', 'XDG_DATA_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME')


def _file_secrets(original: Path, name: str) -> set[str]:
    """Every string value of one credential file (its whole text too); none when it cannot be read."""
    secrets: set[str] = set()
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
        if name.endswith('.toml'):
            # devin-harness T§9: Devin's credentials are TOML: each quoted value is a secret of its own
            secrets.update(value for value in TOML_STRING.findall(raw) if len(value) >= 8)
        else:
            collect(json.loads(raw))
    except (OSError, ValueError):
        pass
    return secrets


def _credential_source(home_spec: Mapping[str, Any]) -> Path:
    origin = home_spec.get('from')
    if origin:
        return Path(os.path.expanduser(str(origin)))
    variable = str(home_spec['env'])
    default = '~/.claude' if variable == 'CLAUDE_CONFIG_DIR' else '~/.codex'
    return Path(os.path.expanduser(os.environ.get(variable) or default))


def credential_values(home_spec: Mapping[str, Any] | None) -> set[str]:
    """The configured login values that must be redacted before an Inspector reads its evidence."""
    if not home_spec:
        return set()
    source = _credential_source(home_spec)
    secrets: set[str] = set()
    for name in home_spec.get('files', []):
        if (source/name).is_file():
            secrets.update(_file_secrets(source/name, name))
    return secrets


class _FixedDirectory(tempfile.TemporaryDirectory[str]):
    """A resettable private directory owned by an attempt."""

    def __init__(self, path: Path) -> None:
        if path.is_symlink():
            path.unlink()
        elif path.exists():
            shutil.rmtree(path)
        path.mkdir(mode=0o700, parents=True)
        self.name = str(path)

    def cleanup(self) -> None:
        path = Path(self.name)
        if path.is_symlink():
            path.unlink()
        else:
            shutil.rmtree(path, ignore_errors=True)


def check_sandbox(model_check_home: Mapping[str, Any] | None, parent: Path | None = None) -> CheckSandbox:
    """Prepare a model check's sandbox for an adapter's ``model_check_home`` (``{"env": ..., "files": [...], "from": ...}``)."""
    work = _isolated_directory('kankan-model-check-') if parent is None else _FixedDirectory(parent / 'work')
    home = _isolated_directory('kankan-model-home-') if parent is None else _FixedDirectory(parent / 'home')
    env = dict(os.environ)
    secrets: set[str] = set()
    if model_check_home:
        variable = model_check_home['env']
        # devin-harness T§9: ``from`` names the directory the files are linked from (``~`` expanded), whatever the
        # variable holds; without it the variable's own value (``~/.codex`` when unset)
        origin = model_check_home.get('from')
        source = Path(os.path.expanduser(origin)) if origin else Path(env.get(variable, str(Path.home()/'.codex')))
        for name in model_check_home.get('files', []):
            original = source / name
            if original.is_file():
                # A CLI failure can echo credential data; none of it belongs in the result cache.
                secrets.update(_file_secrets(original, name))
                target = Path(home.name)/name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(original.resolve())
        env[variable] = home.name
        if origin:
            # the harness finds its files under the private home only, not through inherited XDG roots
            for key in XDG_ROOTS:
                env.pop(key, None)
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR'):
        env.pop(key, None)
    env.update(PWD=work.name, TMPDIR=work.name, TEMP=work.name, TMP=work.name)
    return CheckSandbox(work, home, env, secrets)




def _inspector_work_name(parent: Path, root: Path) -> Path:
    identity = hashlib.sha256(os.fsencode(str(parent.resolve()))).hexdigest()
    return root / f'kankan-inspector-{os.getuid()}-{identity}'


def cleanup_inspector_work(parent: Path) -> None:
    """Remove only this attempt's owned, real work directory on either supported temporary root."""
    for root in (Path('/tmp').resolve(), Path('/var/tmp').resolve()):
        path = _inspector_work_name(parent, root)
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise OSError(f'Inspector work directory has unexpected ownership or mode: {path}')
        shutil.rmtree(path)


class _InspectorWork(tempfile.TemporaryDirectory[str]):
    """An attempt-named temporary directory that can be recovered after worker death."""

    def __init__(self, parent: Path) -> None:
        self.parent = parent
        cleanup_inspector_work(parent)
        for root in (Path('/tmp').resolve(), Path('/var/tmp').resolve()):
            if any((ancestor / '.git').exists() or (ancestor / 'AGENTS.md').exists()
                   or (ancestor / 'CLAUDE.md').exists() or (ancestor / 'GEMINI.md').exists()
                   or ((ancestor / 'HEAD').is_file() and (ancestor / 'objects').is_dir()
                       and (ancestor / 'refs').is_dir())
                   for ancestor in (root, *root.parents)):
                continue
            path = _inspector_work_name(parent, root)
            try:
                path.mkdir(mode=0o700)
            except OSError:
                continue
            self.name = str(path)
            return
        raise OSError('no temporary directory outside repositories and instruction files is available')

    def cleanup(self) -> None:
        cleanup_inspector_work(self.parent)


def _copy_inspector_login(source: Path, target: Path) -> None:
    """Retry a JSON login copy once if an interactive login is rewriting the source."""
    for index in range(2):
        try:
            shutil.copyfile(source, target)
        except FileNotFoundError:
            return
        if source.suffix == '.json':
            try:
                json.loads(target.read_bytes())
            except ValueError:
                target.unlink()
                if index == 0:
                    time.sleep(0.05)
                continue
        target.chmod(0o600)
        return


def inspector_sandbox(home_spec: Mapping[str, Any] | None, parent: Path) -> CheckSandbox:
    """Prepare private Inspector credentials without linking the user's login files."""
    work = _InspectorWork(parent)
    try:
        home = _FixedDirectory(parent / 'home')
    except BaseException:
        work.cleanup()
        raise
    env = dict(os.environ)
    secrets: set[str] = set()
    files: list[str] = []
    try:
        if home_spec:
            source = _credential_source(home_spec)
            for name in home_spec.get('files', []):
                files.append(str(name))
                original = source / name
                if original.is_file():
                    target = Path(home.name) / name
                    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                    _copy_inspector_login(original, target)
                    secrets.update(_file_secrets(target, str(name)))
        env.pop('CLAUDE_CONFIG_DIR', None)
        env.pop('CODEX_HOME', None)
        if home_spec:
            env[str(home_spec['env'])] = home.name
        env['HOME'] = home.name
        for key in (*XDG_ROOTS, 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_COMMON_DIR'):
            env.pop(key, None)
        scratch = _FixedDirectory(parent / 'tmp')
        env.update(PWD=work.name, TMPDIR=scratch.name, TEMP=scratch.name, TMP=scratch.name)
        return CheckSandbox(work, home, env, secrets, files)
    except BaseException:
        work.cleanup()
        home.cleanup()
        raise


def inspector_secrets(sandbox: CheckSandbox) -> set[str]:
    """Collect original and refreshed credentials before deleting the private home."""
    secrets = set(sandbox.secrets)
    for name in sandbox.credential_files:
        secrets.update(_file_secrets(Path(sandbox.home.name) / name, name))
    return secrets


def tail(output: BinaryIO) -> str:
    """The last ``TAIL_BYTES`` of a probe's combined output, decoded, without redaction: kept in memory only."""
    output.seek(0, os.SEEK_END)
    output.seek(max(0, output.tell() - TAIL_BYTES))
    return output.read().decode('utf-8', 'replace')


@dataclass(frozen=True)
class Probe:
    """What a completed probe's output says (claude-model-checks T§1). ``auth``: a current authentication
    diagnostic (never an advance expiry warning), to be confirmed by the login check. ``cause``: the label of a usage
    limit. ``reset``: when that limit ends, only when the diagnostic ties the time to it and it is still ahead.
    ``rejection``: the diagnostic line that rejects the selected model or effort."""
    auth: bool = False
    cause: Optional[str] = None
    reset: Optional[datetime] = None
    rejection: Optional[str] = None


def classify(adapter: Adapter, output: str, model: str, effort: str, now: datetime) -> Probe:
    """Read a probe's output with the adapter's signals: its ``logged_out`` and ``login_expiring`` patterns, its
    line-anchored ``limit`` patterns with the ``limit_causes`` labels and ``limit_reset``, and ``model_rejected``.
    Without the screen classifier's prompt and adjacent-line rules: a one-shot run prints its diagnostics and ends."""
    from kankan.adapters import _compile, _first, probe_text
    lines = [line for line in probe_text(output).split("\n") if line.strip()]
    auth = any(_first(adapter.logged_out, line) and not _first(adapter.login_expiring, line) for line in lines)
    limited = [line for line in lines
               if any(_compile(anchored).search(line) for anchored in adapter.limit_lines)]
    cause: Optional[str] = None
    reset: Optional[datetime] = None
    if limited:
        found = next(((line, pattern, label) for pattern, label in adapter.limit_causes for line in limited
                      if _compile(pattern).search(line)), None)
        if found is None:
            pattern = next(p for p in adapter.limit if any(_compile(p).search(line) for line in limited))
            line, label = next(line for line in limited if _compile(pattern).search(line)), "usage limit"
        else:
            line, pattern, label = found
        cause, reset = label, _reset(adapter, line, pattern, now)
    rejection = None
    wanted = [value.lower() for value in (model, effort) if value]
    for line in lines:
        if _first(adapter.model_rejected, line) and any(value in line.lower() for value in wanted):
            rejection = line.strip()
            break
    return Probe(auth=auth, cause=cause, reset=reset, rejection=rejection)


def _reset(adapter: Adapter, line: str, pattern: str, now: datetime) -> Optional[datetime]:
    """The reset of the limit that ``pattern`` names on ``line``: stated in the cause's own ``·`` segment or in a
    later one that names no other limit (``your 5-hour limit resets ...`` after a monthly spend limit is another
    limit's reset), and still ahead of ``now``."""
    from kankan.adapters import limit_reset_text, parse_resume
    reset_text = limit_reset_text(adapter, line, pattern)
    resume = parse_resume(reset_text, now) if reset_text is not None else None
    return resume if resume is not None and resume > now else None


def confirm_logged_out(argv: Sequence[str], patterns: Sequence[str], *, cwd: str | os.PathLike[str] | None = None,
                       env: Mapping[str, str] | None = None, timeout: float = LOGIN_CHECK_SECONDS) -> bool:
    """The adapter's ``login_check`` run once, bounded: True only for a definitive logout, a failed exit whose output
    matches one of ``patterns`` (``login_check_out``; without patterns any failed exit). A check that cannot run,
    does not finish or succeeds confirms nothing."""
    if not argv:
        return False
    command = PolledCommand(argv, timeout, cwd=cwd, env=env)
    try:
        if command.process is None:
            return False
        while True:
            finished, code = command.poll_exit()
            if finished:
                break
            time.sleep(0.05)
        if command.timed_out or code in (None, 0):
            return False
        text = tail(command.output)
        return not patterns or any(re.search(pattern, text, re.I) for pattern in patterns)
    finally:
        if not command.output.closed:
            command.output.close()
