"""The releases of kankan on GitHub: their addresses and versions, the latest one, and the notice that a newer one
exists (release-install technical §2, §6.1, §7). ``deploy/ghrelease.py`` uses this module from a clone."""

from __future__ import annotations

import os
import re
import shutil
import sys
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, List, Optional, Tuple, TypeVar

from kankan import __version__, build, clock, messages
from kankan.config import atomic_write_json, read_json
from kankan.errors import KankanError, Status
from kankan.tmux import Tmux

BASE = "https://github.com/xtianus/kankan/releases"
BASE_ENV = "KANKAN_RELEASES"  # replaces BASE: tests, and the installation check of the release workflow
SCRIPT = "install.sh"
USER_AGENT = "kankan"  # says nothing about the user, the machine or the installed version
MAX_MOVES = 3  # redirects followed when the repository was renamed

NOTICE_COMMANDS = frozenset({"up", "start", "status", "doctor"})
NOTICE_TIMEOUT = 3.0
CHECK_SECONDS = 24 * 3600.0
RETRY_SECONDS = 3600.0
DAILY, ALWAYS, NEVER = "daily", "always", "never"  # when ``notice`` asks GitHub

Version = Tuple[int, int, int]
T = TypeVar("T")
_VERSION = re.compile(r"v?([0-9]{1,9})\.([0-9]{1,9})\.([0-9]{1,9})")


# ---------------------------------------------------------------------- versions and addresses (T§2)

def parse(text: str) -> Optional[Version]:
    """``0.3.7`` or ``v0.3.7`` as numbers that compare; None for anything else."""
    match = _VERSION.fullmatch(text)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def text_of(version: Version) -> str:
    return ".".join(str(number) for number in version)


def base() -> str:
    return (os.environ.get(BASE_ENV) or BASE).rstrip("/")


def file_url(version: Version, name: str) -> str:
    return f"{base()}/download/v{text_of(version)}/{name}"


def notes_url(version: Version) -> str:
    return f"{base()}/tag/v{text_of(version)}"


def wheel_name(version: Version) -> str:
    return f"kankan-{text_of(version)}-py3-none-any.whl"


# ---------------------------------------------------------------------- requests

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


def _bounded(action: Callable[[], T], timeout: float, url: str) -> T:
    """``action`` in a daemon thread, given up after ``timeout`` seconds: a socket timeout does not limit the name
    resolution. Any failure is a ``network_error``."""
    results: List[T] = []
    failures: List[BaseException] = []

    def work() -> None:
        try:
            results.append(action())
        except BaseException as err:  # noqa: BLE001 - reported by the calling thread
            failures.append(err)

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout)
    if results:
        return results[0]
    reason = failures[0] if failures else messages.RELEASES_TIMEOUT.format(seconds=f"{timeout:g}")
    if isinstance(reason, KankanError):
        raise reason
    raise KankanError(Status.NETWORK_ERROR, messages.RELEASES_UNREACHABLE.format(url=url, reason=reason))


def _head(url: str, timeout: float) -> Tuple[int, str]:
    """The status of a ``HEAD`` request and its absolute ``Location`` ("" without one), without following it."""
    request = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.build_opener(_NoRedirect).open(request, timeout=timeout) as response:
            return int(response.status), ""
    except urllib.error.HTTPError as err:
        with err:
            location = err.headers.get("Location")
            return err.code, urllib.parse.urljoin(url, location) if location else ""


def _unexpected(url: str, code: int) -> KankanError:
    return KankanError(Status.NETWORK_ERROR, messages.RELEASES_UNREACHABLE.format(
        url=url, reason=messages.RELEASES_ANSWER.format(code=code)))


def latest(timeout: float) -> Optional[Version]:
    """The latest release, None when there is no release yet: read from where ``<base>/latest`` redirects."""
    start = f"{base()}/latest"

    def ask() -> Optional[Version]:
        url = start
        for _ in range(MAX_MOVES + 1):
            code, location = _head(url, timeout)
            target = location.rstrip("/")
            if code not in (301, 302, 303, 307, 308) or not target:
                raise _unexpected(url, code)
            folder, _, tag = target.rpartition("/")
            if folder.endswith("/tag"):
                version = parse(tag)
                if version is None:
                    raise _unexpected(target, code)
                return version
            if target == url.rpartition("/")[0]:
                return None
            if code not in (301, 308):  # only a renamed repository is followed
                raise _unexpected(target, code)
            url = target
        raise _unexpected(url, code)
    return _bounded(ask, timeout, start)


def published(version: Version, timeout: float) -> bool:
    """Whether the release exists: its own file answers. The page of its tag answers also without a release."""
    start = file_url(version, SCRIPT)

    def ask() -> bool:
        url = start
        for _ in range(MAX_MOVES + 1):
            code, location = _head(url, timeout)
            if code in (200, 302):
                return True
            if code == 404:
                return False
            if code not in (301, 308) or not location:
                break
            url = location
        raise _unexpected(url, code)
    return _bounded(ask, timeout, start)


def download(version: Version, name: str, target: Path, timeout: float) -> bool:
    """Save a file of the release at ``target``; False when the release or the file does not exist."""
    url = file_url(version, name)

    def fetch() -> bool:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response, open(target, "wb") as file:
                shutil.copyfileobj(response, file)
                expected = response.headers.get("Content-Length")
        except urllib.error.HTTPError as err:
            with err:
                if err.code == 404:
                    return False
                raise _unexpected(url, err.code) from None
        if expected is not None and target.stat().st_size != int(expected):
            raise OSError(messages.RELEASES_INCOMPLETE)
        return True
    return _bounded(fetch, timeout, url)


# ---------------------------------------------------------------------- this installation (T§6.1)

def updatable() -> bool:
    """Whether the running kankan is a copy installed by pipx: not a checkout, nor an editable installation of one."""
    prefix = Path(sys.prefix).resolve()
    return (prefix / "pipx_metadata.json").is_file() and build.PACKAGE.is_relative_to(prefix)


def by_agent() -> bool:
    """Whether this command runs for an agent: its environment says so, or its tmux session is one of kankan's."""
    if os.environ.get("KANKAN_INSTANCE") or os.environ.get("KANKAN_PARTNER"):
        return True
    pane = os.environ.get("TMUX_PANE")
    if not os.environ.get("TMUX") or not pane:
        return False
    try:
        shown = Tmux().run(["display-message", "-p", "-t", pane, "#{@kankan_repo}"], check=False)
    except OSError:
        return False
    return shown.returncode == 0 and bool(shown.stdout.strip())


# ---------------------------------------------------------------------- the notice of a new version (T§7)

def cache_dir() -> Path:
    return Path.home() / ".cache" / "kankan" / "v2"


def _older(value: Any, seconds: float) -> bool:
    """Whether the recorded time is missing, unreadable, in the future or more than ``seconds`` old."""
    try:
        age = (clock.now() - datetime.fromisoformat(str(value).replace("Z", "+00:00"))).total_seconds()
    except (ValueError, TypeError):
        return True
    return not 0 <= age <= seconds


def _known_latest(refresh: str) -> Optional[Version]:
    """The latest release, from the cache or from GitHub as ``refresh`` says; None when none is known."""
    path = cache_dir() / "release.json"
    try:
        cache = read_json(path, None)
    except (ValueError, OSError):
        cache = None
    if not isinstance(cache, dict):
        cache = {}
    due = _older(cache.get("checked_at"), CHECK_SECONDS) and _older(cache.get("failed_at"), RETRY_SECONDS)
    if refresh == ALWAYS or (refresh == DAILY and due):
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            found = latest(NOTICE_TIMEOUT)
        except KankanError:
            atomic_write_json(path, dict(cache, failed_at=clock.iso(clock.now())))
            return None
        atomic_write_json(path, {"latest": text_of(found) if found else None, "checked_at": clock.iso(clock.now()),
                                 "failed_at": None})
        return found
    return parse(str(cache.get("latest")))


def notice(refresh: str = DAILY) -> None:
    """One line on standard error when a release newer than this kankan exists, only in a user's terminal. It never
    fails and never changes the result of the command."""
    try:
        if not (sys.stdout.isatty() and sys.stderr.isatty()) or not updatable() or by_agent():
            return
        installed, newest = parse(__version__), _known_latest(refresh)
        if installed is not None and newest is not None and newest > installed:
            print(messages.RELEASE_NOTICE.format(new=text_of(newest), installed=__version__, url=notes_url(newest)),
                  file=sys.stderr, flush=True)
    except (Exception, KeyboardInterrupt):  # noqa: BLE001 - information only
        pass
