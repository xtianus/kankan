"""The rules of a release of kankan on GitHub, shared by ``deploy/bin/kkghrelease`` in the maintainer's clone and the
release workflow in GitHub Actions (release-install technical §4, §5). It is not part of the installed program.

``python3 deploy/ghrelease.py check <tag>`` and ``build <tag> <folder>`` are the steps of the workflow."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from kankan import releases  # noqa: E402  - from the clone, not from an installed kankan
from kankan.errors import KankanError  # noqa: E402

REPOSITORY = ("xtianus", "kankan")
API = "https://api.github.com/repos/xtianus/kankan"
API_ENV = "KANKAN_GITHUB_API"  # replaces API: tests
WORKFLOW = ".github/workflows/release.yml"
WORKFLOW_PAGE = "https://github.com/xtianus/kankan/actions/workflows/release.yml"
VERSION_FILE = "kankan/VERSION"
VERSION_LINE = 'VERSION="@VERSION@"'
FIRST_NOTES = "- First release: kankan can be installed and updated from its releases.\n"

TIMEOUT = 10.0  # seconds for a request
WAIT_SECONDS = 15 * 60.0
POLL_SECONDS = 10.0
API_SECONDS = 60.0  # at most 15 of the 60 requests per hour that GitHub allows without a login

Runs = list[dict[str, Any]]


class Refused(Exception):
    """Why nothing, or nothing more, is done; the message is for the maintainer."""


# ---------------------------------------------------------------------- git

def run_git(root: Path, *args: str) -> "subprocess.CompletedProcess[str]":
    """Git in ``root``, its output captured."""
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, stdin=subprocess.DEVNULL)


def git(root: Path, *args: str) -> str:
    done = run_git(root, *args)
    if done.returncode != 0:
        raise Refused(f"git {args[0]} failed: {done.stderr.strip()}")
    return done.stdout.strip()


def is_ancestor(root: Path, older: str, newer: str) -> bool:
    return run_git(root, "merge-base", "--is-ancestor", older, newer).returncode == 0


def commit_of(root: Path, ref: str) -> str | None:
    done = run_git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    return done.stdout.strip() if done.returncode == 0 else None


def version_at(root: Path, ref: str) -> releases.Version:
    text = git(root, "show", f"{ref}:{VERSION_FILE}")
    version = releases.parse(text)
    if version is None:
        raise Refused(f"{VERSION_FILE} holds {text!r}, which is not a version such as 0.3.7")
    return version


def tag_of(version: releases.Version) -> str:
    return f"v{releases.text_of(version)}"


# ---------------------------------------------------------------------- what the two sides share

def latest_release() -> releases.Version | None:
    try:
        return releases.latest(TIMEOUT)
    except KankanError as err:
        raise Refused(err.message) from None


def previous_commit(root: Path, latest: releases.Version | None, remote: str | None = None) -> str | None:
    """The commit of the latest release, fetched from ``remote`` when given (the clone may not have its tag, and none
    is created); None without a release."""
    if latest is None:
        return None
    ref = f"refs/tags/{tag_of(latest)}"
    if remote is not None:
        git(root, "fetch", "--quiet", "--no-tags", remote, ref)
        ref = "FETCH_HEAD"
    found = commit_of(root, ref)
    if found is None:
        raise Refused(f"the tag of the latest release, {tag_of(latest)}, is not in this clone")
    return found


def notes(root: Path, commit: str, since: str | None) -> str:
    """One line for each card or commit merged into ``main`` since the previous release."""
    if since is None:
        return FIRST_NOTES
    lines = git(root, "log", "--first-parent", "--format=- %s", f"{since}..{commit}")
    return f"{lines}\n" if lines else ""


# ---------------------------------------------------------------------- the workflow (T§5)

def check(root: Path, tag: str) -> releases.Version:
    """Refuse a tag that must not be published."""
    commit = commit_of(root, f"refs/tags/{tag}")
    if commit is None:
        raise Refused(f"there is no tag {tag}")
    version = version_at(root, commit)
    if tag != tag_of(version):
        raise Refused(f"the tag {tag} does not name the version of kankan there, {tag_of(version)}")
    if not is_ancestor(root, commit, "refs/remotes/origin/main"):
        raise Refused(f"the commit of {tag} is not on main")
    latest = latest_release()
    if latest is not None and version <= latest:
        raise Refused(f"{tag} is not higher than the latest release, {tag_of(latest)}")
    return version


def fill_script(root: Path, version: releases.Version, target: Path) -> None:
    """``install.sh`` with its version filled in, executable."""
    text = (root / "deploy" / "bin" / releases.SCRIPT).read_text(encoding="utf-8")
    filled, count = re.subn(rf"^{re.escape(VERSION_LINE)}(?=\s|$)", f'VERSION="{releases.text_of(version)}"', text,
                            flags=re.MULTILINE)
    if count != 1:
        raise Refused(f"{releases.SCRIPT} must have exactly one line starting with {VERSION_LINE}")
    target.write_text(filled, encoding="utf-8")
    target.chmod(0o755)


def build(root: Path, tag: str, folder: Path, isolation: bool = True) -> None:
    """The files of the release ``tag`` under ``<folder>/download/<tag>/``, and its notes in ``<folder>/notes.md``.
    ``isolation=False`` builds with the setuptools of this Python, without downloading it."""
    version = version_at(root, "HEAD")
    if tag != tag_of(version):
        raise Refused(f"the tag {tag} does not name the version of kankan here, {tag_of(version)}")
    target = folder / "download" / tag
    target.mkdir(parents=True, exist_ok=True)
    fill_script(root, version, target / releases.SCRIPT)
    command = [sys.executable, "-m", "pip", "wheel", str(root), "--no-deps", "--quiet", "--wheel-dir", str(target)]
    if not isolation:
        command.append("--no-build-isolation")
    if subprocess.run(command, stdin=subprocess.DEVNULL).returncode != 0:
        raise Refused("the wheel could not be built")
    if not (target / releases.wheel_name(version)).is_file():
        raise Refused(f"the build did not produce {releases.wheel_name(version)}")
    since = previous_commit(root, latest_release())
    (folder / "notes.md").write_text(notes(root, "HEAD", since), encoding="utf-8")


# ---------------------------------------------------------------------- kkghrelease (T§4)

def is_kankan(url: str) -> bool:
    """Whether a remote address ends with ``xtianus/kankan``: split at ``/`` and ``:``, so an SSH host alias works."""
    parts = [part for part in re.split(r"[/:]", url) if part]
    return len(parts) >= 2 and parts[-2] == REPOSITORY[0] and parts[-1].removesuffix(".git") == REPOSITORY[1]


def find_remote(root: Path) -> str:
    for name in git(root, "remote").splitlines():
        if is_kankan(git(root, "remote", "get-url", name)):
            return name
    raise Refused("this clone has no remote for the GitHub repository xtianus/kankan")


def read_runs(commit: str) -> Runs | None:
    """The runs of the release workflow for ``commit``, newest first; None when GitHub's API does not answer."""
    base = (os.environ.get(API_ENV) or API).rstrip("/")
    url = f"{base}/actions/workflows/release.yml/runs?event=push&head_sha={commit}"
    request = urllib.request.Request(url, headers={"User-Agent": releases.USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            runs = json.load(response)["workflow_runs"]
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):  # also a cut-off answer
        return None
    return [run for run in runs if isinstance(run, dict)] if isinstance(runs, list) else None


class Release:
    """The version of the local ``main`` of the clone ``root``, checked and ready to be tagged and pushed."""

    def __init__(self, root: Path) -> None:
        self.root = root
        if run_git(root, "rev-parse", "--git-dir").returncode != 0:
            raise Refused("this is not a clone of the kankan repository: run kkghrelease from a clone")
        self.remote = find_remote(root)
        commit = commit_of(root, "refs/heads/main")
        if commit is None:
            raise Refused("this clone has no branch `main`")
        self.commit = commit
        self._fetch_main()
        self.unpushed = int(git(root, "rev-list", "--count", f"{self.github_main}..{commit}"))
        self.version = version_at(root, commit)
        self.tag = tag_of(self.version)
        if run_git(root, "cat-file", "-e", f"{commit}:{WORKFLOW}").returncode != 0:
            raise Refused(f"`main` has no {WORKFLOW}, so GitHub would publish nothing")
        self.latest = latest_release()
        self._check_tag()
        if self.latest is not None and self.version <= self.latest:
            raise Refused(f"version {releases.text_of(self.version)} is not higher than the latest release, "
                          f"{releases.text_of(self.latest)}: raise {VERSION_FILE} on `main`")
        self.notes = notes(root, commit, previous_commit(root, self.latest, self.remote))
        self.tagging = False  # from then on, the tag may be in the clone and on GitHub

    def _fetch_main(self) -> None:
        git(self.root, "fetch", "--quiet", "--no-tags", self.remote, "refs/heads/main")
        self.github_main = git(self.root, "rev-parse", "FETCH_HEAD")
        if not is_ancestor(self.root, self.github_main, self.commit):
            raise Refused("`main` on GitHub has commits that the local `main` lacks: pull `main`, then run it again")

    def _check_tag(self) -> None:
        on_github = git(self.root, "ls-remote", "--tags", self.remote, f"refs/tags/{self.tag}")
        if on_github:
            try:
                published = releases.published(self.version, TIMEOUT)
            except KankanError as err:
                raise Refused(err.message) from None
            if published:
                raise Refused(f"{self.tag} is already released: raise {VERSION_FILE} on `main`")
            raise Refused(f"the tag {self.tag} is on GitHub without a release. When its publication failed, start it "
                          f"again from {WORKFLOW_PAGE}, or raise {VERSION_FILE} on `main`")
        if commit_of(self.root, f"refs/tags/{self.tag}") is not None:
            raise Refused(f"the tag {self.tag} is in this clone but not on GitHub: delete it with "
                          f"`git tag -d {self.tag}`, then run it again")

    def summary(self) -> str:
        subject = git(self.root, "log", "-1", "--format=%s", self.commit)
        latest = releases.text_of(self.latest) if self.latest else "none, this is the first release"
        commits = "1 commit" if self.unpushed == 1 else f"{self.unpushed} commits"
        return (f"Version:        {releases.text_of(self.version)}\n"
                f"Commit:         {self.commit[:8]} {subject}\n"
                f"Latest release: {latest}\n"
                f"Notes:\n{self.notes}"
                f"{commits} of main still to be pushed.")


def push(root: Path, remote: str, commit: str, tag: str) -> bool:
    """Push ``main`` and the tag together. Git's own messages, and those of hooks, go to the terminal."""
    return subprocess.run(["git", "-C", str(root), "push", "--atomic", "--no-follow-tags", remote, f"{commit}:refs/heads/main",
                           f"refs/tags/{tag}"]).returncode == 0


def unknown_push(tag: str) -> str:
    """What to say when it is not known whether GitHub has the tag."""
    return (f"It is not known whether GitHub has the tag {tag} and the release is on its way: see {WORKFLOW_PAGE}. "
            f"When GitHub does not have the tag and `git tag -l {tag}` shows it, delete it with "
            f"`git tag -d {tag}` and run it again")


def tag_and_push(release: Release, say: Callable[[str], None]) -> None:
    """Create the tag and push it with ``main``; when GitHub did not get the tag, the local one is removed."""
    root, tag = release.root, release.tag
    release.tagging = True
    git(root, "tag", "--no-sign", tag, release.commit)  # lightweight, whatever tag.gpgSign says
    pushed = False
    try:
        pushed = push(root, release.remote, release.commit, tag)
    except KeyboardInterrupt:
        say("Interrupted.")
    if pushed:
        return
    asked = run_git(root, "ls-remote", "--tags", release.remote, f"refs/tags/{tag}")
    if asked.returncode != 0:
        raise Refused(f"the push failed and GitHub does not answer. {unknown_push(tag)}")
    if asked.stdout.strip():
        return  # the push went through although Git reported a failure
    git(root, "tag", "-d", tag)
    raise Refused(f"the push was refused or interrupted: nothing reached GitHub, and the tag {tag} was removed")


def wait(release: Release, say: Callable[[str], None], clock: Callable[[], float], sleep: Callable[[float], None],
         api: Callable[[str], Runs | None]) -> None:
    """Return when the release is published; refuse when its publication failed or takes too long."""
    say(f"Waiting for GitHub to publish {release.tag} (at most {WAIT_SECONDS / 60:g} minutes)...")
    start = clock()
    asked = start
    address = WORKFLOW_PAGE
    while True:
        try:
            if releases.published(release.version, TIMEOUT):
                return
        except KankanError:
            pass  # asked again at the next round
        if clock() - asked >= API_SECONDS:
            asked = clock()
            runs = api(release.commit) or []
            run = next((run for run in runs if run.get("head_branch") in (None, release.tag)), None)
            if run is not None:
                address = str(run.get("html_url") or WORKFLOW_PAGE)
                if run.get("status") == "completed" and run.get("conclusion") != "success":
                    raise Refused(f"the publication of {release.tag} failed: {address}")
        if clock() - start >= WAIT_SECONDS:
            raise Refused(f"{release.tag} is not published after {WAIT_SECONDS / 60:g} minutes, see {address}")
        sleep(POLL_SECONDS)


def release(root: Path, yes: bool = False, *, interactive: bool | None = None, ask: Callable[[str], str] = input,
            say: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic,
            sleep: Callable[[float], None] = time.sleep,
            api: Callable[[str], Runs | None] = read_runs) -> int:
    """``kkghrelease [--yes]``: 0 published, 1 refused or failed, 130 when the waiting is interrupted."""
    if interactive is None:
        interactive = sys.stdin.isatty()
    prepared: Release | None = None
    try:
        if shutil.which("git") is None:
            raise Refused("Git is not installed")
        prepared = Release(root)
        say(prepared.summary())
        if not yes:
            if not interactive:
                raise Refused("without a terminal, run `kkghrelease --yes` to release without the question")
            try:
                answer = ask(f"Release {prepared.tag}? [y/N] ")
            except EOFError:
                answer = ""
            if answer.strip().lower() not in ("y", "yes"):
                raise Refused("nothing was changed")
        tag_and_push(prepared, say)
        # inside the outer try: an interruption before the waiting starts is still one after the tag
        try:
            wait(prepared, say, clock, sleep, api)
        except KeyboardInterrupt:
            say(f"\nStopped waiting; GitHub goes on publishing {prepared.tag}: {WORKFLOW_PAGE}")
            return 130
    except Refused as err:
        say(f"kkghrelease: {err}")
        return 1
    except KeyboardInterrupt:
        if prepared is not None and prepared.tagging:
            say(f"\nkkghrelease: interrupted. {unknown_push(prepared.tag)}")
        else:
            say("\nkkghrelease: interrupted, nothing was pushed")
        return 1
    say(f"Released {prepared.tag}: {releases.notes_url(prepared.version)}")
    return 0


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(prog="ghrelease.py", description="The steps of the release workflow.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="refuse a tag that must not be published").add_argument("tag")
    building = commands.add_parser("build", help="build the files and the notes of a release")
    building.add_argument("tag")
    building.add_argument("folder", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "check":
            check(root, args.tag)
            print(f"{args.tag} can be published")
        else:
            build(root, args.tag, args.folder.resolve())
    except Refused as err:
        print(f"ghrelease: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
