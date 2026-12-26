"""``kankan release`` (release T§2–§5; F§8 tests 1–6 and 12–16): the checks and their order, the release folder and its
preparation, and both ways of moving the user branch. The fix card is replaced by a stub
(tests/test_release_card.py)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Optional

import pytest

from kankan import gitutil, messages, release, releasecard
from kankan.config_io import file_lock
from kankan.project import Project
from tests.suite_helpers import (integrate_card, make_project, release_cli, release_env, release_tickets, set_local,
                                 tip)

NEEDS_ACTION = 14
USAGE_ERROR = 41


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = make_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(release, "POLL_SECONDS", 0.05)
    set_local(project, test_command="true")
    return project


@pytest.fixture(autouse=True)
def failures(monkeypatch):
    """The fix card stubbed out: the failures it was given."""
    seen: list[releasecard.Failure] = []

    def report(project: Any, failure: releasecard.Failure) -> releasecard.Reported:
        seen.append(failure)
        return releasecard.Reported("card stub")

    monkeypatch.setattr(releasecard, "report", report)
    return seen


@pytest.fixture
def cli(project, monkeypatch) -> Callable[..., tuple[int, dict[str, Any], str]]:
    return lambda *argv: release_cli(project, monkeypatch, *argv)


def git(project: Any, *args: str, cwd: Optional[Path] = None) -> str:
    return gitutil.out(cwd or project.main_checkout, list(args))


def commit_main(project: Any, name: str, content: str = "mine\n") -> str:
    """A commit of the user on the branch checked out in the main checkout."""
    path = project.main_checkout / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    git(project, "add", "-f", name)
    git(project, "commit", "-q", "-m", name)
    return git(project, "rev-parse", "HEAD")


def counting(tmp_path: Path, then: str = "true") -> tuple[str, Callable[[], int]]:
    """A test command that counts its runs."""
    runs = tmp_path / "runs"
    return f"echo x >> '{runs}'; {then}", lambda: len(runs.read_text().split()) if runs.exists() else 0


def refused(result: tuple[int, dict[str, Any], str], reason: str) -> str:
    code, envelope, _ = result
    assert code == NEEDS_ACTION, envelope
    assert envelope["data"]["reason"] == reason, envelope
    message: str = envelope["message"]
    return message


def released(result: tuple[int, dict[str, Any], str]) -> dict[str, Any]:
    code, envelope, _ = result
    assert code == 0, envelope
    assert envelope["data"]["released"] is True, envelope
    data: dict[str, Any] = envelope["data"]
    return {**data, "message": envelope["message"]}


def during_suite(monkeypatch: Any, action: Callable[[], Any]) -> None:
    """Run ``action`` once the suite is over and before the user branch is moved: what happened meanwhile."""
    real = release._Release.run_suite

    def run_suite(self: Any, path: Path) -> Any:
        result = real(self, path)
        action()
        return result

    monkeypatch.setattr(release._Release, "run_suite", run_suite)


def audit(project: Any) -> list[dict[str, Any]]:
    lines = (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()
    return [entry for entry in map(json.loads, lines) if entry["event"] == "release"]


# ---------------------------------------------------------------------- releasing

def test_a_release_moves_a_checked_out_user_branch_to_the_tested_commit(project, cli):
    integrate_card(project, short="aaaaaaaa", title="First card")
    tested = integrate_card(project, short="bbbbbbbb", title="Second card")
    data = released(cli())
    assert data["commit"] == tested and data["tests"] == "passed" and data["newer"] == 0
    assert [card["short"] for card in data["cards"]] == ["aaaaaaaa", "bbbbbbbb"]
    assert tip(project, "main") == tested  # no new commit
    assert (project.main_checkout / "bbbbbbbb.txt").read_text() == "work\n"
    assert not git(project, "status", "--porcelain", "--untracked-files=no")
    assert "2 cards" in data["message"] and "- First card" in data["message"]
    assert messages.RELEASE_NOT_PUSHED in data["message"]
    assert audit(project)[-1]["outcome"] == "released" and audit(project)[-1]["commit"] == tested
    assert audit(project)[-1]["tests"] == "suite"


def test_a_release_moves_a_branch_that_is_not_checked_out(project, cli):
    git(project, "checkout", "-q", "-b", "mine")
    before = git(project, "rev-parse", "HEAD")
    tested = integrate_card(project)
    released(cli())
    assert tip(project, "main") == tested
    assert git(project, "rev-parse", "HEAD") == before and not (project.main_checkout / "Ab12Cd34.txt").exists()


def test_a_release_updates_the_second_worktree_that_has_the_user_branch(project, cli, tmp_path):
    git(project, "checkout", "-q", "-b", "mine")
    other = tmp_path / "other"
    git(project, "worktree", "add", "-q", str(other), "main")
    tested = integrate_card(project)
    released(cli())
    assert tip(project, "main") == tested and (other / "Ab12Cd34.txt").read_text() == "work\n"


def test_a_registered_worktree_whose_folder_is_missing_is_no_obstacle(project, cli, tmp_path):
    git(project, "checkout", "-q", "-b", "mine")
    other = tmp_path / "other"
    git(project, "worktree", "add", "-q", str(other), "main")
    shutil.rmtree(other)
    tested = integrate_card(project)
    released(cli())
    assert tip(project, "main") == tested


def test_a_release_without_cards_reports_the_commit(project, cli):
    repo = project.paths.repo
    commit = gitutil.out(repo, ["commit-tree", "main^{tree}", "-p", tip(project), "-m", "no card"])
    gitutil.run(repo, ["update-ref", "refs/heads/kankan-agents", commit])
    data = released(cli())
    assert data["cards"] == [] and f"commit {commit[:7]}" in data["message"] and "cards" not in data["message"]


def test_the_release_runs_as_a_process_and_pushes_nothing(project, tmp_path):
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    git(project, "remote", "add", "origin", str(origin))
    git(project, "push", "-q", "origin", "main", "kankan-agents")
    old = tip(project, "main")
    tested = integrate_card(project)
    done = subprocess.run([sys.executable, "-m", "kankan", "release"], cwd=project.main_checkout, env=release_env(),
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert tip(project, "main") == tested
    assert gitutil.out(origin, ["rev-parse", "main"]) == old
    assert "Released to `main`: 1 card," in done.stdout and "Running the full suite" in done.stderr


# ---------------------------------------------------------------------- the checks

def test_nothing_to_release(project, cli):
    code, envelope, _ = cli()
    assert code == 0 and envelope["data"] == {"released": False}
    assert envelope["message"] == messages.RELEASE_NOTHING.format(user="main", branch="kankan-agents")
    assert not release_tickets(project) and audit(project)[-1]["outcome"] == "nothing"


def test_nothing_to_release_comes_before_a_user_branch_ahead_and_a_dirty_checkout(project, cli):
    commit_main(project, "mine.txt")
    (project.main_checkout / "README.md").write_text("changed\n")
    code, envelope, _ = cli()
    assert code == 0 and envelope["data"]["released"] is False


def test_after_the_merge_request_is_integrated_a_release_moves_the_user_branch(project, cli):
    own = commit_main(project, "own.txt")
    integrate_card(project)
    refused(cli(), "user_branch_ahead")
    tree = git(project, "merge-tree", "--write-tree", "kankan-agents", "main")
    merged = git(project, "commit-tree", tree, "-p", "kankan-agents", "-p", "main", "-m", "Merge main")
    git(project, "update-ref", "refs/heads/kankan-agents", merged)
    code, envelope, _ = cli()
    assert code == 0, envelope
    assert tip(project, "main") == merged and gitutil.is_ancestor(project.paths.repo, own, "main")
    assert (project.main_checkout / "Ab12Cd34.txt").exists() and (project.main_checkout / "own.txt").exists()


@pytest.mark.parametrize("count, words", [(1, "1 commit "), (3, "3 commits ")])
def test_a_user_branch_ahead_names_merge_request(project, cli, count, words):
    integrate_card(project)
    for number in range(count):
        commit_main(project, f"mine{number}.txt")
    (project.main_checkout / "README.md").write_text("changed\n")  # a later check: not told
    set_local(project, test_command="")
    old = tip(project, "main")
    message = refused(cli(), "user_branch_ahead")
    assert words in message and "kankan merge-request" in message
    assert tip(project, "main") == old and not release_tickets(project)
    assert audit(project)[-1]["outcome"] == "user_branch_ahead"


def test_changes_in_the_checkout_refuse_before_the_test_command(project, cli):
    integrate_card(project)
    (project.main_checkout / "README.md").write_text("changed\n")
    set_local(project, test_command="")
    message = refused(cli(), "changes")
    assert "`README.md`" in message and str(project.main_checkout) in message
    assert not release_tickets(project)


def test_untracked_files_elsewhere_are_no_obstacle(project, cli):
    tested = integrate_card(project)
    (project.main_checkout / "notes.txt").write_text("mine\n")
    released(cli())
    assert tip(project, "main") == tested and (project.main_checkout / "notes.txt").read_text() == "mine\n"


@pytest.mark.parametrize("ignored", [False, True])
def test_a_file_in_the_way_is_named_and_kept(project, cli, ignored):
    old = tip(project, "main")
    if ignored:
        (project.paths.gcd / "info").mkdir(exist_ok=True)
        (project.paths.gcd / "info" / "exclude").write_text(".env\n")
    integrate_card(project, {".env": "theirs\n"})
    (project.main_checkout / ".env").write_text("secret\n")
    message = refused(cli(), "files_in_the_way")
    assert "`.env`" in message and not release_tickets(project)
    assert (project.main_checkout / ".env").read_text() == "secret\n" and tip(project, "main") == old


def test_the_new_path_of_a_renamed_file_is_in_the_way(project, cli):
    integrate_card(project, {"README.md": None, "NEW.md": "hello\n"})
    (project.main_checkout / "NEW.md").write_text("mine\n")
    assert "`NEW.md`" in refused(cli(), "files_in_the_way")


def test_an_untracked_file_where_the_release_needs_a_folder_is_in_the_way(project, cli):
    integrate_card(project, {"sub/inner.txt": "x\n"})
    (project.main_checkout / "sub").write_text("mine\n")
    assert "`sub`" in refused(cli(), "files_in_the_way")


def test_untracked_files_in_a_folder_the_release_replaces_by_a_file_are_in_the_way(project, cli):
    integrate_card(project, {"sub": "x\n"})
    (project.main_checkout / "sub").mkdir()
    (project.main_checkout / "sub" / "mine.txt").write_text("mine\n")
    assert "`sub/mine.txt`" in refused(cli(), "files_in_the_way")


def test_a_tracked_file_or_folder_the_release_replaces_is_no_obstacle(project, cli):
    commit_main(project, "thing", "x\n")
    commit_main(project, "dir/a", "x\n")
    git(project, "branch", "-f", "kankan-agents", "main")
    tested = integrate_card(project, {"thing": None, "thing/inner": "y\n", "dir/a": None, "dir": "z\n"})
    released(cli())
    assert tip(project, "main") == tested
    assert (project.main_checkout / "thing" / "inner").read_text() == "y\n"
    assert (project.main_checkout / "dir").read_text() == "z\n"


def test_no_test_command_stops_the_release(project, cli):
    integrate_card(project)
    set_local(project, test_command="")
    assert refused(cli(), "no_test_command") == messages.RELEASE_NO_TEST_COMMAND
    assert not release_tickets(project) and not (project.paths.worktree_root / "release").exists()


def test_skip_tests_moves_at_once_without_a_command_or_a_folder(project, cli):
    tested = integrate_card(project)
    set_local(project, test_command="", release_prepare_command="false")
    data = released(cli("--skip-tests"))
    assert data["tests"] == "skipped" and data["seconds"] is None and messages.RELEASE_TESTS_SKIPPED in data["message"]
    assert tip(project, "main") == tested
    assert not release_tickets(project) and not (project.paths.worktree_root / "release").exists()
    assert audit(project)[-1]["tests"] == "skipped"


def test_skip_tests_still_makes_the_other_checks(project, cli):
    integrate_card(project)
    (project.main_checkout / "README.md").write_text("changed\n")
    refused(cli("--skip-tests"), "changes")


def test_the_two_options_exclude_each_other(project, cli):
    code, envelope, _ = cli("--skip-tests", "--find-test-command")
    assert code == USAGE_ERROR, envelope


def test_an_agent_is_refused(project, monkeypatch):
    integrate_card(project)
    monkeypatch.chdir(project.main_checkout)
    monkeypatch.setenv("KANKAN_INSTANCE", "impl-claude-1")
    done = subprocess.run([sys.executable, "-m", "kankan", "release", "--json"], cwd=project.main_checkout,
                          env={**release_env(), "KANKAN_INSTANCE": "impl-claude-1"}, capture_output=True, text=True,
                          timeout=60)
    assert done.returncode == USAGE_ERROR and json.loads(done.stdout)["message"] == messages.RELEASE_BY_AGENT
    assert not release_tickets(project)


def test_a_second_release_is_refused_first(project, cli):
    folder = releasecard.state_dir(project.paths)
    folder.mkdir(parents=True, exist_ok=True)
    holder = subprocess.Popen([sys.executable, "-c",
                               "import fcntl,sys,time; f=open(sys.argv[1],'a'); fcntl.flock(f, fcntl.LOCK_EX); "
                               "print('held', flush=True); time.sleep(60)", str(folder / "lock")],
                              stdout=subprocess.PIPE, text=True)
    try:
        assert holder.stdout is not None and holder.stdout.readline().strip() == "held"
        assert refused(cli(), "running") == messages.RELEASE_RUNNING  # although there is nothing to release
    finally:
        holder.kill()
        holder.wait()
    with file_lock(folder / "lock", timeout=0):  # a dead holder leaves the lock free
        pass


# ---------------------------------------------------------------------- what happens during the suite

def test_a_card_integrated_during_the_suite_is_left_for_the_next_release(project, cli, monkeypatch):
    tested = integrate_card(project, short="aaaaaaaa")
    during_suite(monkeypatch, lambda: integrate_card(project, short="bbbbbbbb"))
    data = released(cli())
    assert tip(project, "main") == tested and data["newer"] == 1
    assert [card["short"] for card in data["cards"]] == ["aaaaaaaa"]
    assert "has 1 newer card: run `kankan release` again to release it" in data["message"]


def test_a_commit_of_the_user_during_the_suite_stays(project, cli, monkeypatch):
    tested = integrate_card(project)
    during_suite(monkeypatch, lambda: commit_main(project, "mine.txt"))
    result = cli()
    message = refused(result, "cannot_move")
    assert "kankan merge-request" in message and "passed the full suite" in message
    assert result[1]["data"]["commit"] == tested
    assert tip(project, "main") != tested and (project.main_checkout / "mine.txt").exists()
    assert audit(project)[-1]["outcome"] == "cannot_move"


def test_a_change_during_the_suite_gives_the_merge_command_that_works_after_a_stash(project, cli, monkeypatch):
    tested = integrate_card(project)
    old = tip(project, "main")
    during_suite(monkeypatch, lambda: (project.main_checkout / "README.md").write_text("changed\n"))
    message = refused(cli(), "cannot_move")
    assert f"git merge --ff-only --no-overwrite-ignore {tested}" in message and "git stash" in message
    assert tip(project, "main") == old and (project.main_checkout / "README.md").read_text() == "changed\n"
    git(project, "stash", "-q")
    git(project, "merge", "-q", "--ff-only", tested)
    assert tip(project, "main") == tested


def test_a_file_in_the_way_made_during_the_suite_is_kept(project, cli, monkeypatch):
    integrate_card(project, {"new.txt": "theirs\n"})
    old = tip(project, "main")
    during_suite(monkeypatch, lambda: (project.main_checkout / "new.txt").write_text("mine\n"))
    message = refused(cli(), "cannot_move")
    assert "`new.txt`" in message and "git merge --ff-only" in message
    assert tip(project, "main") == old and (project.main_checkout / "new.txt").read_text() == "mine\n"


def test_a_change_and_an_ignored_file_made_during_the_suite_are_both_told_and_kept(project, cli, monkeypatch):
    (project.paths.gcd / "info").mkdir(exist_ok=True)
    (project.paths.gcd / "info" / "exclude").write_text(".env\n")
    integrate_card(project, {".env": "theirs\n"})
    old = tip(project, "main")

    def meanwhile() -> None:
        (project.main_checkout / "README.md").write_text("changed\n")
        (project.main_checkout / ".env").write_text("secret\n")

    during_suite(monkeypatch, meanwhile)
    message = refused(cli(), "cannot_move")
    assert "`README.md`" in message and "`.env`" in message
    git(project, "stash", "-q")
    command = re.search(r"`git (merge --ff-only[^`]*)`", message)
    assert command is not None
    done = subprocess.run(["git", "-C", str(project.main_checkout), *command[1].split()], capture_output=True)
    assert done.returncode != 0 and tip(project, "main") == old
    assert (project.main_checkout / ".env").read_text() == "secret\n"


def test_a_merge_by_hand_during_the_suite_is_a_success(project, cli, monkeypatch):
    tested = integrate_card(project)
    during_suite(monkeypatch, lambda: git(project, "merge", "-q", "--ff-only", tested))
    assert released(cli())["commit"] == tested
    assert tip(project, "main") == tested


# ---------------------------------------------------------------------- the release folder and the preparation

def test_the_folder_keeps_ignored_files_only(project, cli, tmp_path):
    folder = project.paths.worktree_root / "release"
    integrate_card(project, {".gitignore": "cache/\n"}, short="aaaaaaaa")
    set_local(project, test_command="mkdir -p cache && echo x > cache/kept; echo junk > junk; echo more >> README.md")
    released(cli())
    assert (folder / "cache" / "kept").is_file() and (folder / "junk").is_file()
    integrate_card(project, short="bbbbbbbb")
    set_local(project, test_command="test -f cache/kept && test ! -e junk && test \"$(cat README.md)\" = hello "
                                    "&& test -f bbbbbbbb.txt")
    released(cli())


def test_a_foreign_folder_is_refused_and_left_alone(project, cli):
    integrate_card(project)
    folder = project.paths.worktree_root / "release"
    folder.mkdir(parents=True)
    (folder / "mine").write_text("x")
    assert str(folder) in refused(cli(), "folder")
    assert (folder / "mine").read_text() == "x" and not release_tickets(project)


def test_a_worktree_of_the_user_at_the_folder_is_refused(project, cli):
    integrate_card(project)
    folder = project.paths.worktree_root / "release"
    git(project, "worktree", "add", "-q", "--detach", str(folder), "main")
    refused(cli(), "folder")


def test_a_deleted_folder_is_made_again(project, cli):
    integrate_card(project, short="aaaaaaaa")
    released(cli())
    folder = project.paths.worktree_root / "release"
    shutil.rmtree(folder)
    tested = integrate_card(project, short="bbbbbbbb")
    released(cli())
    assert gitutil.out(folder, ["rev-parse", "HEAD"]) == tested


def test_the_preparation_runs_before_the_ticket_and_its_tracked_changes_are_undone(project, cli, tmp_path):
    integrate_card(project)
    seen = tmp_path / "tickets"
    tickets = project.paths.kankan_dir / "suite" / "tickets"
    set_local(project, release_prepare_command=f"ls '{tickets}' 2>/dev/null | wc -l > '{seen}'; echo x >> README.md; "
                                               "echo env > prepared",
              test_command="test -f prepared && test \"$(cat README.md)\" = hello")
    _, _, progress = result = cli()
    released(result)
    assert seen.read_text().strip() == "0" and "Preparing" in progress


@pytest.mark.parametrize("command, limit, words", [
    ("echo broken-thing; exit 3", 1800, "exit code 3"), ("echo broken-thing; sleep 60", 1, "time limit of 1 s")])
def test_a_failed_preparation_merges_nothing(project, cli, failures, command, limit, words):
    integrate_card(project)
    old = tip(project, "main")
    set_local(project, release_prepare_command=command, test_timeout=limit)
    message = refused(cli(), "prepare_failed")
    assert words in message and "broken-thing" in message
    assert tip(project, "main") == old and not release_tickets(project) and not failures
    assert audit(project)[-1]["outcome"] == "prepare_failed"


def test_a_documentation_change_and_an_already_passed_commit_both_run(project, cli, tmp_path):
    command, runs = counting(tmp_path)
    set_local(project, test_command=command)
    old = tip(project, "main")
    integrate_card(project, {"docs/note.md": "x\n"})
    released(cli())
    assert runs() == 1
    git(project, "reset", "-q", "--hard", old)
    released(cli())
    assert runs() == 2


def test_an_interruption_waits_for_the_end_of_the_merge(project, cli, tmp_path):
    """A signal to kankan and to Git while the checkout is updated: the files and the branch are never half-way."""
    done = tmp_path / "hook-done"
    hook = project.paths.gcd / "hooks" / "post-merge"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text(f"#!/bin/sh\nkill -INT {os.getpid()} $PPID\nsleep 0.2\ntouch '{done}'\n")
    hook.chmod(0o755)
    merge = integrate_card(project)
    refused(cli(), "interrupted")
    assert done.exists() and tip(project, "main") == merge
    assert (project.main_checkout / "Ab12Cd34.txt").exists() and not git(project, "status", "--porcelain", "-uno")


def test_a_preparation_that_moves_the_folder_does_not_change_the_commit_tested(project, cli, tmp_path):
    seen = tmp_path / "tested"
    set_local(project, release_prepare_command="git checkout -q --detach HEAD~1",
              test_command=f"git rev-parse HEAD > '{seen}'")
    merge = integrate_card(project)
    assert cli()[0] == 0
    assert seen.read_text().strip() == merge == tip(project, "main")


def test_a_branch_git_refuses_to_move_gives_its_error(project, cli):
    git(project, "checkout", "-q", "--detach")
    integrate_card(project)
    lock = project.paths.gcd / "refs" / "heads" / "main.lock"
    lock.touch()
    assert "main.lock" in refused(cli(), "cannot_move")


# ---------------------------------------------------------------------- what goes wrong on the disk

@pytest.mark.skipif(os.geteuid() == 0, reason="root removes files of a read-only folder")
def test_a_folder_the_suite_left_undeletable_is_named(project, cli):
    integrate_card(project, short="aaaaaaaa")
    set_local(project, test_command="mkdir junk && touch junk/f && chmod 555 junk")
    released(cli())
    folder = project.paths.worktree_root / "release"
    old = tip(project, "main")
    integrate_card(project, short="bbbbbbbb")
    try:
        message = refused(cli(), "folder")
        assert str(folder) in message and "junk" in message and tip(project, "main") == old
    finally:
        (folder / "junk").chmod(0o755)


def test_a_log_that_cannot_be_copied_does_not_hide_the_failure(project, cli, failures, monkeypatch):
    real = shutil.copyfile

    def full(source: Any, target: Any, **options: Any) -> Any:
        if Path(target) != releasecard.state_dir(project.paths) / releasecard.LOG:
            return real(source, target, **options)
        Path(target).write_text("half")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(release.shutil, "copyfile", full)
    set_local(project, test_command="echo broken-thing; exit 3")
    integrate_card(project)
    result = cli()
    message = refused(result, "test_failed")
    log = Path(result[1]["data"]["log"])
    assert log.name == "output.log" and log.parent.parent.name == "tickets" and str(log) in message
    assert log.read_text() == "broken-thing\n" and str(log) in result[2] and "broken-thing" in result[2]
    assert [failure.log for failure in failures] == [log]
    assert not (releasecard.state_dir(project.paths) / releasecard.LOG).exists()


def test_an_audit_record_that_cannot_be_written_does_not_replace_the_outcome(project, cli, monkeypatch):
    real = Project.log

    def log(self: Project, event: str, **fields: Any) -> None:
        if event == "release":
            raise OSError(28, "No space left on device")
        real(self, event, **fields)

    monkeypatch.setattr(Project, "log", log)
    set_local(project, test_command="false")
    integrate_card(project)
    refused(cli(), "test_failed")
    set_local(project, test_command="true")
    released(cli())


def test_a_card_merged_twice_is_listed_and_counted_once(project, cli, monkeypatch):
    integrate_card(project, {"a.txt": "1\n"}, short="aaaaaaaa", title="First try")
    integrate_card(project, short="bbbbbbbb", title="Other")
    integrate_card(project, {"a.txt": "2\n"}, short="aaaaaaaa", title="Second try")

    def twice() -> None:
        integrate_card(project, {"c.txt": "1\n"}, short="cccccccc")
        integrate_card(project, {"c.txt": "2\n"}, short="cccccccc")

    during_suite(monkeypatch, twice)
    data = released(cli())
    assert [card["title"] for card in data["cards"]] == ["Other", "Second try"] and data["newer"] == 1
    assert "2 cards" in data["message"] and "First try" not in data["message"]


def interrupt_audit(monkeypatch: Any) -> None:
    """Ctrl-C while the outcome of a release is written to the audit log."""
    real = Project.log

    def log(self: Project, event: str, **fields: Any) -> None:
        if event == "release":
            raise KeyboardInterrupt
        real(self, event, **fields)

    monkeypatch.setattr(Project, "log", log)


def test_an_interrupted_record_of_a_release_keeps_the_success(project, cli, monkeypatch):
    tested = integrate_card(project)
    interrupt_audit(monkeypatch)
    assert released(cli())["commit"] == tested and tip(project, "main") == tested


def test_an_interrupted_record_of_a_refused_release_keeps_its_reason(project, cli, monkeypatch):
    old = tip(project, "main")
    integrate_card(project)
    set_local(project, test_command="false")
    interrupt_audit(monkeypatch)
    refused(cli(), "test_failed")
    assert tip(project, "main") == old
