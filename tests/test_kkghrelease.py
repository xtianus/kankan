"""Publishing a release: `kkghrelease` and `deploy/ghrelease.py` (release-install technical §4, §5, §10). GitHub is a
temporary bare repository at `…/xtianus/kankan.git`, the local release server and an injected API reader."""

import json
import os
import re
import shutil
import socketserver
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from kankan import doctor, releases
from tests.conftest import ROOT, git
from tests.release_helpers import Releases

sys.path.insert(0, str(ROOT / "deploy"))
import ghrelease  # noqa: E402

WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"


@pytest.fixture
def server(monkeypatch):
    served = Releases()
    monkeypatch.setenv(releases.BASE_ENV, served.base)
    monkeypatch.setenv(ghrelease.API_ENV, "http://127.0.0.1:9/api")
    yield served
    served.close()


def commit(repo, message, files=None):
    for name, text in (files or {}).items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", message)
    return git(repo, "rev-parse", "HEAD")


class GitHub:
    """The bare remote and the maintainer's clone of it, holding version 0.3.9 on `main`, pushed."""

    def __init__(self, tmp_path):
        self.remote = tmp_path / "xtianus" / "kankan.git"
        self.remote.parent.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True)
        self.clone = tmp_path / "clone"
        subprocess.run(["git", "init", "-q", "-b", "main", str(self.clone)], check=True)
        git(self.clone, "remote", "add", "origin", str(self.remote))
        commit(self.clone, "First card", {"kankan/VERSION": "0.3.9\n", ".github/workflows/release.yml": "name: r\n"})
        git(self.clone, "push", "-q", "origin", "main")

    def refs(self):
        return git(self.remote, "for-each-ref", "--format=%(refname) %(objectname)")

    def local_tags(self):
        return git(self.clone, "tag", "--list")


@pytest.fixture
def github(tmp_path):
    return GitHub(tmp_path)


class Run:
    """One `kkghrelease` with a virtual clock. ``on_sleep(run)`` plays what happens on GitHub meanwhile."""

    def __init__(self, github, server, *, yes=True, answer="y", interactive=True, on_sleep=None, runs=None):
        self.github, self.server, self.on_sleep = github, server, on_sleep
        self.now, self.output, self.asked, self.api_calls = 0.0, [], [], []
        self.answer, self.runs = answer, runs
        self.code = ghrelease.release(github.clone, yes=yes, interactive=interactive, ask=self.ask,
                                      say=self.output.append, clock=lambda: self.now, sleep=self.sleep, api=self.api)

    def ask(self, prompt):
        self.asked.append(prompt)
        return self.answer

    def sleep(self, seconds):
        self.now += seconds
        if self.on_sleep:
            self.on_sleep(self)

    def api(self, sha):
        self.api_calls.append((self.now, sha))
        return self.runs(self) if self.runs else None

    @property
    def text(self):
        return "\n".join(self.output)


def publishes(at, version="0.3.9"):
    def on_sleep(run):
        if run.now >= at:
            run.server.add(version)
    return on_sleep


def a_run(conclusion, url="https://github.com/xtianus/kankan/actions/runs/7", tag="v0.3.9", status="completed"):
    return {"status": status, "conclusion": conclusion, "html_url": url, "head_branch": tag}


# ---------------------------------------------------------------------- a release

def test_kkghrelease_shows_version_and_notes_then_pushes_main_and_tag_and_prints_the_address(github, server):
    """F§7 test 14, the local part."""
    head = commit(github.clone, "Second card", {"a.txt": "a"})
    git(github.clone, "switch", "-q", "-c", "other")
    commit(github.clone, "Not released", {"kankan/VERSION": "9.9.9\n"})
    run = Run(github, server, yes=False, on_sleep=publishes(20))
    assert run.code == 0, run.text
    assert f"refs/tags/v0.3.9 {head}" in github.refs() and f"refs/heads/main {head}" in github.refs()
    assert github.local_tags() == "v0.3.9" and len(run.asked) == 1
    assert "0.3.9" in run.text and head[:8] in run.text and "first release" in run.text.lower()
    assert "1 commit of main" in run.text
    assert f"{server.base}/tag/v0.3.9" in run.output[-1]


def test_the_maintainers_git_settings_for_tags_do_not_matter(github, server):
    git(github.clone, "tag", "-a", "-m", "mine", "private")
    git(github.clone, "config", "tag.gpgSign", "true")
    git(github.clone, "config", "push.followTags", "true")
    run = Run(github, server, on_sleep=publishes(20))
    assert run.code == 0, run.text
    assert "refs/tags/v0.3.9" in github.refs() and "private" not in github.refs()


def test_the_notes_list_the_first_parent_commits_since_the_latest_release(github, server):
    git(github.clone, "tag", "v0.3.8")
    git(github.clone, "push", "-q", "origin", "v0.3.8")
    git(github.clone, "tag", "-d", "v0.3.8")  # another clone tagged it: kkghrelease must fetch it
    server.add("0.3.8")
    git(github.clone, "switch", "-q", "-c", "card")
    commit(github.clone, "Work inside the card", {"b.txt": "b"})
    git(github.clone, "switch", "-q", "main")
    git(github.clone, "merge", "-q", "--no-ff", "-m", "Card title", "card")
    commit(github.clone, "Direct commit", {"c.txt": "c"})
    run = Run(github, server, on_sleep=publishes(10))
    assert run.code == 0, run.text
    assert "- Direct commit\n- Card title" in run.text
    assert "Work inside the card" not in run.text and "First card" not in run.text
    assert "v0.3.8" not in github.local_tags()


# ---------------------------------------------------------------------- refusals (F§7 test 15)

def assert_refused(github, server, *words, **options):
    refs, tags = github.refs(), github.local_tags()
    run = Run(github, server, **options)
    assert run.code == 1, run.text
    for word in words:
        assert word in run.text
    assert github.refs() == refs and github.local_tags() == tags
    return run


def test_answering_n_changes_nothing(github, server):
    run = assert_refused(github, server, yes=False, answer="n")
    assert len(run.asked) == 1


def test_without_a_terminal_and_without_yes_nothing_changes(github, server):
    run = assert_refused(github, server, "--yes", yes=False, interactive=False)
    assert not run.asked


def test_a_released_version_is_refused(github, server):
    git(github.clone, "tag", "v0.3.9")
    git(github.clone, "push", "-q", "origin", "v0.3.9")
    server.add("0.3.9")
    assert_refused(github, server, "already released", "kankan/VERSION")


def test_an_oversized_version_is_refused(github, server):
    commit(github.clone, "Oversized", {"kankan/VERSION": "9" * 5000 + ".0.0\n"})
    assert_refused(github, server, "which is not a version")


def test_a_version_lower_than_the_latest_release_is_refused(github, server):
    server.add("0.4.0")
    assert_refused(github, server, "0.4.0", "higher")


def test_a_main_that_lacks_commits_of_github_is_refused(github, server, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(github.remote), str(other)], check=True)
    commit(other, "From elsewhere")
    git(other, "push", "-q", "origin", "main")
    assert_refused(github, server, "pull")


def test_a_tag_on_github_without_a_release_names_the_workflow_page(github, server):
    git(github.clone, "push", "-q", "origin", "HEAD:refs/tags/v0.3.9")
    assert_refused(github, server, ghrelease.WORKFLOW_PAGE)


def test_a_tag_left_in_the_clone_says_how_to_delete_it(github, server):
    git(github.clone, "tag", "v0.3.9")
    assert_refused(github, server, "git tag -d v0.3.9")


def test_a_clone_of_another_repository_is_refused(github, server, tmp_path):
    git(github.clone, "remote", "set-url", "origin", str(tmp_path / "someone" / "kankan-fork.git"))
    assert_refused(github, server, "xtianus/kankan")


@pytest.mark.parametrize("url", ["https://github.com/xtianus/kankan", "git@github-kankan:xtianus/kankan.git",
                                 "ssh://git@host/xtianus/kankan.git/"])
def test_the_remote_is_recognised_by_its_last_two_parts(url):
    assert ghrelease.is_kankan(url)


@pytest.mark.parametrize("url", ["https://github.com/other/kankan.git", "git@host:xtianus/kankan-fork.git",
                                 "/srv/xtianus-kankan.git"])
def test_other_addresses_are_not_kankan(url):
    assert not ghrelease.is_kankan(url)


def test_outside_a_clone_is_refused(server, tmp_path):
    output = []
    assert ghrelease.release(tmp_path, yes=True, say=output.append) == 1
    assert "clone" in output[-1]


def test_a_main_without_the_workflow_is_refused(github, server):
    (github.clone / ".github" / "workflows" / "release.yml").unlink()
    commit(github.clone, "No workflow")
    assert_refused(github, server, "release.yml")


def test_an_unreachable_releases_page_is_refused(github, server):
    server.status = 500
    assert_refused(github, server, "500")


# ---------------------------------------------------------------------- the push

def install_hook(path, script):
    path.write_text("#!/bin/sh\n" + script)
    path.chmod(0o755)


@pytest.mark.parametrize("where", ["pre-push in the clone", "pre-receive on GitHub"])
def test_a_refused_push_leaves_no_tag_and_can_be_repeated(github, server, where):
    commit(github.clone, "To push", {"a.txt": "a"})
    hook = github.clone / ".git" / "hooks" / "pre-push" if where.startswith("pre-push") \
        else github.remote / "hooks" / "pre-receive"
    install_hook(hook, "exit 1\n")
    assert_refused(github, server, "push")
    hook.unlink()
    assert Run(github, server, on_sleep=publishes(10)).code == 0


def test_when_github_cannot_be_asked_after_a_failed_push_the_tag_is_kept(github, server):
    install_hook(github.clone / ".git" / "hooks" / "pre-push", f"mv '{github.remote}' '{github.remote}.gone'\nexit 1\n")
    run = Run(github, server)
    assert run.code == 1 and "git tag -d v0.3.9" in run.text and github.local_tags() == "v0.3.9"


def test_ctrl_c_while_pushing_removes_the_tag(github, server, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(ghrelease, "push", interrupted)
    run = Run(github, server)
    assert run.code == 1 and github.local_tags() == ""


def interrupt_git(monkeypatch, *words):
    """Ctrl-C in the Git command that starts with ``words``."""
    real = ghrelease.run_git

    def run_git(root, *args):
        if args[:len(words)] == words:
            raise KeyboardInterrupt
        return real(root, *args)

    monkeypatch.setattr(ghrelease, "run_git", run_git)


@pytest.mark.parametrize("case", ["ls-remote", "tag -d", "tag"])
def test_a_second_ctrl_c_after_tagging_begins_does_not_say_that_nothing_was_pushed(github, server, monkeypatch, case):
    """F§7 test 15: the command says how to delete the local tag."""
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(ghrelease, "push", interrupted)
    interrupt_git(monkeypatch, *{"ls-remote": ("ls-remote", "--tags"), "tag -d": ("tag", "-d"),
                                 "tag": ("tag", "--no-sign")}[case])
    # the check before tagging also asks GitHub with ls-remote
    if case == "ls-remote":
        monkeypatch.setattr(ghrelease.Release, "_check_tag", lambda self: None)
    run = Run(github, server)
    assert run.code == 1, run.text
    assert "git tag -d v0.3.9" in run.text and ghrelease.WORKFLOW_PAGE in run.text
    assert "nothing was pushed" not in run.text


def test_ctrl_c_at_the_question_says_that_nothing_was_pushed_and_leaves_no_tag(github, server):
    def interrupted(prompt):
        raise KeyboardInterrupt

    output = []
    assert ghrelease.release(github.clone, interactive=True, ask=interrupted, say=output.append) == 1
    assert "nothing was pushed" in output[-1] and github.local_tags() == ""


# ---------------------------------------------------------------------- the waiting

def test_a_failed_publication_ends_with_its_address(github, server):
    """F§7 test 16: `kkghrelease` ends with an error and the address of the failed publication."""
    run = Run(github, server, runs=lambda run: [a_run("failure")])
    assert run.code == 1 and "https://github.com/xtianus/kankan/actions/runs/7" in run.text
    assert run.now == 60 and len(run.api_calls) == 1
    assert github.local_tags() == "v0.3.9"


def test_only_the_newest_run_of_this_tag_counts(github, server):
    def runs(run):
        newer = a_run(None, status="in_progress")
        return [a_run("failure", tag="v0.3.8"), newer, a_run("failure")]
    run = Run(github, server, runs=runs, on_sleep=publishes(200))
    assert run.code == 0, run.text


def test_a_silent_api_leaves_the_release_page_and_the_time_limit(github, server):
    run = Run(github, server)
    assert run.code == 1 and ghrelease.WORKFLOW_PAGE in run.text and "15 minutes" in run.text
    assert 900 <= run.now < 920 and 1 <= len(run.api_calls) <= 15
    assert {sha for _, sha in run.api_calls} == {git(github.clone, "rev-parse", "main")}


def test_the_time_limit_gives_the_address_of_the_run(github, server):
    run = Run(github, server, runs=lambda run: [a_run(None, status="queued")])
    assert run.code == 1 and "actions/runs/7" in run.text


def test_a_failing_release_page_does_not_end_the_waiting(github, server):
    def on_sleep(run):
        run.server.status = 500 if run.now < 30 else None
        if run.now >= 30:
            run.server.add("0.3.9")
    assert Run(github, server, on_sleep=on_sleep).code == 0


def test_ctrl_c_ends_only_the_waiting(github, server):
    def on_sleep(run):
        raise KeyboardInterrupt
    run = Run(github, server, on_sleep=on_sleep)
    assert run.code == 130 and github.local_tags() == "v0.3.9" and "refs/tags/v0.3.9" in github.refs()


def test_the_api_reader_asks_for_the_runs_of_the_commit(monkeypatch):
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            seen.append((self.path, self.headers["User-Agent"]))
            body = json.dumps({"workflow_runs": [a_run("success")]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv(ghrelease.API_ENV, f"http://127.0.0.1:{server.server_port}/api")
        assert ghrelease.read_runs("abc") == [a_run("success")]
    finally:
        server.shutdown()
        server.server_close()
    assert seen == [("/api/actions/workflows/release.yml/runs?event=push&head_sha=abc", "kankan")]
    assert ghrelease.read_runs("abc") is None  # nothing listens any more


@pytest.fixture
def fixed_server():
    """Sends ``reply`` to every request and closes the connection."""
    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(65536)
            self.request.sendall(self.server.reply)

    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.reply = b""
    server.base = f"http://127.0.0.1:{server.server_address[1]}"
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()


SHORT_BODY = b"HTTP/1.1 200 OK\r\nContent-Length: 500\r\n\r\n{\"workflow_runs\":["
NOT_HTTP = b"garbage\r\n\r\n"
CLOSED = b""


@pytest.mark.parametrize("reply", [SHORT_BODY, NOT_HTTP, CLOSED], ids=["short body", "not HTTP", "closed"])
def test_the_api_reader_takes_a_cut_off_answer_as_no_answer(fixed_server, monkeypatch, reply):
    fixed_server.reply = reply
    monkeypatch.setenv(ghrelease.API_ENV, f"{fixed_server.base}/api")
    assert ghrelease.read_runs("abc") is None


@pytest.mark.parametrize("reply", [NOT_HTTP, CLOSED], ids=["not HTTP", "closed"])
def test_a_cut_off_releases_page_is_refused_and_does_not_end_the_waiting(github, server, fixed_server, monkeypatch,
                                                                          reply):
    fixed_server.reply = reply
    monkeypatch.setenv(releases.BASE_ENV, fixed_server.base)
    with pytest.raises(ghrelease.Refused):
        ghrelease.latest_release()

    def on_sleep(run):
        if run.now >= 30:
            server.add("0.3.9")
            monkeypatch.setenv(releases.BASE_ENV, server.base)
        else:
            monkeypatch.setenv(releases.BASE_ENV, fixed_server.base)

    monkeypatch.setenv(releases.BASE_ENV, server.base)
    run = Run(github, server, on_sleep=on_sleep)
    assert run.code == 0 and run.now >= 30, run.text


# ---------------------------------------------------------------------- check, notes and build (the workflow)

def as_runner(github):
    """The clone as the workflow sees it: `origin/main` and the pushed tag."""
    git(github.clone, "fetch", "-q", "origin")


def test_check_accepts_a_tag_on_main_with_its_version_and_higher_than_the_latest(github, server):
    git(github.clone, "tag", "v0.3.9")
    server.add("0.3.8")
    as_runner(github)
    ghrelease.check(github.clone, "v0.3.9")


@pytest.mark.parametrize("case", ["version", "outside main", "not higher", "no tag"])
def test_check_refuses_a_tag_that_must_not_be_published(github, server, case):
    """F§7 test 16: a tag pushed by hand that does not match the version or is outside `main`."""
    tag = "v0.4.0" if case == "version" else "v0.3.9"
    if case == "outside main":
        git(github.clone, "switch", "-q", "-c", "side")
        commit(github.clone, "Not on main", {"a.txt": "a"})
    if case != "no tag":
        git(github.clone, "tag", tag)
    server.add("0.3.9" if case == "not higher" else "0.3.8")
    as_runner(github)
    with pytest.raises(ghrelease.Refused):
        ghrelease.check(github.clone, tag)
    assert ghrelease.main(["check", tag], root=github.clone) == 1


def source_tree(path):
    shutil.copytree(ROOT / "kankan", path / "kankan", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, path / name)
    (path / "deploy" / "bin").mkdir(parents=True)
    (path / "deploy" / "bin" / "install.sh").write_text('#!/bin/bash\nVERSION="@VERSION@"\necho "$VERSION @VERSION@"\n')
    subprocess.run(["git", "init", "-q", "-b", "main", str(path)], check=True)
    commit(path, "Bring releases")
    return path


@pytest.mark.slow
def test_build_lays_out_the_wheel_the_filled_script_and_the_notes(server, tmp_path):
    pytest.importorskip("setuptools")
    source = source_tree(tmp_path / "source")
    version = (source / "kankan" / "VERSION").read_text().strip()
    git(source, "tag", f"v{version}")
    out = tmp_path / "out"
    ghrelease.build(source, f"v{version}", out, isolation=False)
    folder = out / "download" / f"v{version}"
    assert sorted(path.name for path in folder.iterdir()) == ["install.sh", f"kankan-{version}-py3-none-any.whl"]
    script = folder / "install.sh"
    assert os.access(script, os.X_OK)
    assert f'VERSION="{version}"\n' in script.read_text() and "$VERSION @VERSION@" in script.read_text()
    assert "first release" in (out / "notes.md").read_text().lower()


def test_build_refuses_a_script_without_the_version_line(server, tmp_path):
    source = source_tree(tmp_path / "source")
    (source / "deploy" / "bin" / "install.sh").write_text("#!/bin/bash\n")
    version = (source / "kankan" / "VERSION").read_text().strip()
    with pytest.raises(ghrelease.Refused):
        ghrelease.fill_script(source, releases.parse(version), tmp_path / "install.sh")


def test_the_installation_script_of_the_repository_can_be_filled(tmp_path):
    target = tmp_path / "install.sh"
    ghrelease.fill_script(ROOT, (1, 2, 3), target)
    text = target.read_text()
    assert re.search(r'^VERSION="1\.2\.3"', text, re.MULTILINE) and "@VERSION@\"  #" not in text
    subprocess.run(["bash", "-n", str(target)], check=True)


def test_the_minimum_versions_of_the_script_are_those_of_doctor():
    text = (ROOT / "deploy" / "bin" / "install.sh").read_text()
    for name, minimum in (("MIN_GIT", doctor.MIN_GIT), ("MIN_TMUX", doctor.MIN_TMUX)):
        assert re.findall(rf'^{name}="([^"]*)"', text, re.MULTILINE) == [".".join(map(str, minimum))], name


def test_the_notes_of_a_later_release_start_after_the_previous_tag(github, server):
    git(github.clone, "tag", "v0.3.8")
    server.add("0.3.8")
    commit(github.clone, "New card", {"a.txt": "a"})
    since = ghrelease.previous_commit(github.clone, releases.latest(5))
    assert ghrelease.notes(github.clone, "HEAD", since) == "- New card\n"


# ---------------------------------------------------------------------- the files of the repository

def run_blocks(text):
    """The `run:` scripts of the workflow, read without a YAML library."""
    blocks, lines = [], text.splitlines()
    for number, line in enumerate(lines):
        match = re.match(r"(\s*)(- )?run: (.*)", line)
        if not match:
            continue
        if match[3] != "|":
            blocks.append(match[3])
            continue
        indent = len(match[1]) + len(match[2] or "")
        body = []
        for following in lines[number + 1:]:
            if following.strip() and len(following) - len(following.lstrip()) <= indent:
                break
            body.append(following)
        blocks.append("\n".join(body))
    return blocks


def test_the_workflow_names_agree_with_the_code():
    text = WORKFLOW.read_text()
    blocks = run_blocks(text)
    scripts = "\n".join(blocks)
    assert blocks and "${{" not in scripts  # the tag reaches the scripts through the environment only
    assert re.search(r"tags: \['v\*'\]", text) and "contents: write" in text and "concurrency:" in text
    assert "runs-on: ubuntu-24.04" in text and "ubuntu:24.04" in scripts
    assert re.search(r"uses: actions/checkout@[0-9a-f]{40} # v\d+\.\d+\.\d+\n", text) and text.count("uses:") == 1
    assert "fetch-depth: 0" in text and "persist-credentials: false" in text
    assert text.count("GH_TOKEN") == 1 and text.index("GH_TOKEN") > text.index("check-install.sh")
    for name in set(re.findall(r"deploy/[\w./-]+\.(?:py|sh)", scripts)) | {"deploy/check-install.sh"}:
        assert (ROOT / name).is_file(), name
    commands = re.findall(r"deploy/ghrelease\.py (\w+)", scripts)
    assert commands == ["check", "build"]
    for command in commands:
        with pytest.raises(SystemExit) as err:
            ghrelease.main([command, "--help"])
        assert err.value.code == 0
    assert "--verify-tag --latest" in scripts and "notes.md" in scripts


def test_the_installation_check_installs_the_packages_of_the_user_manual():
    script = (ROOT / "deploy" / "check-install.sh").read_text()
    manual = (ROOT / "docs" / "user-manual.md").read_text()
    packages = re.search(r"^sudo apt install (python3 [^\n]*)$", manual, re.MULTILINE)[1]
    assert f"apt-get install -y {packages}" in script
    assert os.access(ROOT / "deploy" / "check-install.sh", os.X_OK)
    subprocess.run(["bash", "-n", str(ROOT / "deploy" / "check-install.sh")], check=True)


def test_kkghrelease_is_a_script_of_its_own_that_refuses_without_a_terminal(github, server):
    """F§7 test 15 through the script, run from the clone that holds it."""
    for folder in ("deploy", "kankan"):
        shutil.copytree(ROOT / folder, github.clone / folder, dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "VERSION"))
    refs = github.refs()
    script = github.clone / "deploy" / "bin" / "kkghrelease"
    assert os.access(script, os.X_OK)
    result = subprocess.run([str(script)], capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
                            cwd=github.remote.parent)
    assert result.returncode == 1 and "--yes" in result.stdout + result.stderr, result
    assert github.refs() == refs and github.local_tags() == ""
