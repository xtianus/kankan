"""Releases served locally in place of GitHub, and the isolation of everything that installs kankan (release-install
technical §10). This machine may run the agents that run these tests: a trial that reached the real home would replace
their kankan and their skills."""

import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ISOLATED = ("HOME", "PIPX_HOME", "PIPX_BIN_DIR", "KANKAN_TMUX_SOCKET")
ROOT_PATH = "/xtianus/kankan/releases"


class Releases:
    """A server laid out as GitHub's releases: ``add("0.3.9", {"install.sh": b"..."})`` publishes a release, and the
    highest one is the latest. ``base`` is the value of ``KANKAN_RELEASES``."""

    def __init__(self):
        self.files = {}  # "0.3.9" -> {name: bytes}
        self.moved_to = None  # another ``base``, after a rename of the repository: every page answers 301
        self.delay = 0.0  # seconds before each answer
        self.status = None  # a fixed status for every request, such as 500
        self.requests = []  # (method, path, headers)
        self.closing = threading.Event()
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def answer(self, status, location=None, body=b""):
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if self.command == "GET":
                    self.wfile.write(body)

            def do_GET(self):
                path = urlsplit(self.path).path
                owner.requests.append((self.command, path, dict(self.headers)))
                if owner.delay:
                    owner.closing.wait(owner.delay)
                if owner.status:
                    return self.answer(owner.status)
                if not path.startswith(ROOT_PATH):
                    return self.answer(404)
                rest = path[len(ROOT_PATH):].strip("/")
                if owner.moved_to:
                    return self.answer(301, f"{owner.moved_to}/{rest}")
                parts = rest.split("/")
                if rest == "latest":
                    newest = owner.latest()
                    return self.answer(302, f"{owner.base}/tag/v{newest}" if newest else owner.base)
                if parts[0] == "tag":  # GitHub answers 200 also for a tag without a release
                    return self.answer(200)
                if parts[:2] == ["latest", "download"] and len(parts) == 3 and owner.latest():
                    return self.answer(302, f"{owner.base}/download/v{owner.latest()}/{parts[2]}")
                if parts[0] == "download" and len(parts) == 3:
                    body = owner.files.get(parts[1].removeprefix("v"), {}).get(parts[2])
                    return self.answer(404) if body is None else self.answer(200, body=body)
                return self.answer(404)

            do_HEAD = do_GET

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.server.block_on_close = False
        self.base = f"http://127.0.0.1:{self.server.server_port}{ROOT_PATH}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        self.thread.start()

    def add(self, version, files=None):
        self.files[version] = dict(files or {"install.sh": b"#!/bin/bash\n"})

    def latest(self):
        return max(self.files, key=lambda text: tuple(map(int, text.split("."))), default=None)

    def close(self):
        self.closing.set()
        self.server.shutdown()
        self.server.server_close()


def isolated_env(tmp_path, **extra):
    """An environment whose home, pipx folders and tmux server are private to the test, for ``run_isolated``. The
    server's name has the prefix of those that ``tests/conftest.py`` kills when the worker ends."""
    home = Path(tmp_path) / "isolated-home"
    home.mkdir(exist_ok=True)
    env = {key: value for key, value in os.environ.items()
           if key not in ("TMUX", "TMUX_PANE", "BASH_ENV", "ENV") and not key.startswith(("KANKAN_", "PIPX_", "XDG_", "SUDO_"))}
    env.update(HOME=str(home), PIPX_HOME=str(home / ".local/share/pipx"), PIPX_BIN_DIR=str(home / ".local/bin"),
               KANKAN_TMUX_SOCKET=f"kankan-test-{os.getpid()}-release-{time.monotonic_ns()}")
    env.update({key: str(value) for key, value in extra.items()})
    return env


def check_isolated(env):
    """Refuse an environment that would reach the real home, pipx or tmux server."""
    real = os.environ.get("KANKAN_REAL_HOME") or os.path.expanduser("~")
    for name in ISOLATED:
        value = env.get(name)
        assert value, f"{name} is not isolated"
        if name != "KANKAN_TMUX_SOCKET":
            assert os.path.isabs(value) and Path(value).resolve() != Path(real).resolve(), f"{name} is not isolated"
            for owned in (".local", ".claude", ".codex", ".agents", ".config"):
                assert not Path(value).resolve().is_relative_to(Path(real).resolve() / owned), f"{name} is not isolated"


def popen_isolated(argv, env, **kwargs):
    """``subprocess.Popen`` in an isolated environment: every trial that installs or updates kankan goes through this
    function or ``run_isolated``."""
    check_isolated(env)
    return subprocess.Popen([str(arg) for arg in argv], env=env, **kwargs)


def run_isolated(argv, env, **kwargs):
    check_isolated(env)
    kwargs = {"capture_output": True, "text": True, "timeout": 120, **kwargs}
    if "input" not in kwargs:
        kwargs.setdefault("stdin", subprocess.DEVNULL)
    return subprocess.run([str(arg) for arg in argv], env=env, **kwargs)
