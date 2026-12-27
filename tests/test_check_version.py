"""This repository's phase check script, ``kankan.tune/check-version.py`` (branch-check F§3, T§7), on small
repositories."""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kankan import tune
from tests.conftest import git

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "kankan.tune" / "check-version.py"
INVALID = "The program changed, but kankan/VERSION is missing or is not three numbers separated by dots.\n"


@pytest.fixture(autouse=True)
def _git_identity(monkeypatch):
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "Test")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "test@example.invalid")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("KANKAN_PHASE", raising=False)
    monkeypatch.delenv("KANKAN_INTEGRATION_BRANCH", raising=False)


class Repo:
    """``main`` is the integration branch at version 0.3.32; ``card`` is checked out."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.commit("start", {"kankan/VERSION": "0.3.32\n", "kankan/a.py": "a = 1\n", "pyproject.toml": "[p]\n"})
        self.git("checkout", "-q", "-b", "card")

    def git(self, *args: str, check: bool = True) -> str:
        return git(self.path, *args, check=check)

    def commit(self, title: str, files: dict[str, str | None] | None = None, version: str | None = None) -> str:
        changes = dict(files or {})
        if version is not None:
            changes["kankan/VERSION"] = version + "\n"
        for name, text in changes.items():
            target = self.path / name
            if text is None:
                target.unlink()
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", title)
        return self.git("rev-parse", "--short", "HEAD")

    def switch(self, branch: str, start: str | None = None) -> None:
        self.git("checkout", "-q", *(["-b", branch, start] if start else [branch]))

    def merge(self, branch: str) -> None:
        self.git("merge", "-q", "--no-ff", "--no-edit", branch)

    def check(self, *args: str, phase: str | None = "impl", branch: str = "main",
              cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
        env = dict(os.environ, KANKAN_INTEGRATION_BRANCH=branch)
        if phase is not None:
            env["KANKAN_PHASE"] = phase
        return subprocess.run([sys.executable, "-I", str(SCRIPT), *args], cwd=cwd or self.path, env=env,
                              capture_output=True, text=True, timeout=60)


@pytest.fixture
def repo(git_repo):
    return Repo(git_repo)


def passes(repo: Repo, **kwargs) -> None:
    done = repo.check(**kwargs)
    assert done.returncode == 0, done.stdout + done.stderr


def refused(repo: Repo, **kwargs) -> str:
    done = repo.check(**kwargs)
    assert done.returncode == 1, done.stdout + done.stderr
    return done.stdout


# ---------------------------------------------------------------------- F§5 test 15

def test_two_commits_without_an_increment_are_both_listed_with_both_versions(repo):
    first = repo.commit("first change", {"kankan/a.py": "a = 2\n"})
    second = repo.commit("second change", {"kankan/b.py": "b\n"})
    out = refused(repo)
    assert f"{first} first change" in out and f"{second} second change" in out
    assert out.index(first) < out.index(second)
    assert out.count("0.3.32") >= 2 and "`main`" in out
    assert "above 0.3.32" in out and "without rewriting" in out
    assert out.index(second) < out.index("above 0.3.32")


def test_only_the_commit_after_the_increment_is_listed(repo):
    repo.commit("raises", {"kankan/a.py": "a = 2\n"}, version="0.3.33")
    second = repo.commit("forgets", {"kankan/a.py": "a = 3\n"})
    out = refused(repo)
    assert f"{second} forgets" in out and " raises\n" not in out
    assert "above 0.3.33" in out and "not higher" not in out


def test_a_later_increment_covers_the_earlier_commit(repo):
    repo.commit("forgets", {"kankan/a.py": "a = 2\n"})
    repo.commit("raises", {"kankan/a.py": "a = 3\n"}, version="0.3.33")
    passes(repo)


# ---------------------------------------------------------------------- F§5 test 16

def test_a_commit_that_only_raises_the_version_makes_a_refused_branch_pass(repo):
    repo.commit("first change", {"kankan/a.py": "a = 2\n"})
    repo.commit("second change", {"kankan/b.py": "b\n"})
    head = repo.git("rev-parse", "HEAD")
    refused(repo)
    repo.commit("version", version="0.3.33")
    passes(repo)
    assert repo.git("rev-parse", "HEAD~1") == head


# ---------------------------------------------------------------------- F§5 test 17

def test_changes_outside_the_program_need_no_increment(repo):
    repo.commit("others", {"tests/t.py": "t\n", "deploy/d.sh": "d\n", "docs/m.md": "m\n", "README.md": "r\n",
                           "kankan.tune/config.properties": "c\n"})
    passes(repo)


@pytest.mark.parametrize("path", ["kankan/skills/kankan-x/SKILL.md", "pyproject.toml"])
def test_a_skill_text_or_the_packaging_alone_needs_an_increment(repo, path):
    repo.commit("change", {path: "new\n"})
    assert "change" in refused(repo)


def test_a_change_of_the_program_that_is_undone_needs_no_increment(repo):
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    repo.commit("undo", {"kankan/a.py": "a = 1\n"})
    passes(repo)


def test_an_undone_change_is_listed_when_the_branch_changes_the_program_otherwise(repo):
    change = repo.commit("change", {"kankan/a.py": "a = 2\n"})
    repo.commit("undo", {"kankan/a.py": "a = 1\n"})
    repo.commit("other", {"kankan/b.py": "b\n"})
    assert f"{change} change" in refused(repo)


# ---------------------------------------------------------------------- F§5 test 18

def test_two_branches_raising_to_the_same_number_are_told_after_the_synchronization(repo):
    repo.commit("mine", {"kankan/mine.py": "m\n"}, version="0.3.33")
    repo.switch("other", "main")
    repo.commit("theirs", {"kankan/theirs.py": "t\n"}, version="0.3.33")
    repo.switch("main")
    repo.merge("other")
    repo.switch("card")
    passes(repo)  # before the synchronization
    repo.merge("main")
    out = refused(repo, phase="integration")
    assert "0.3.33 is not higher than the 0.3.33 of `main`" in out
    assert "mine" not in out and "above 0.3.33" in out
    repo.commit("version", version="0.3.34")
    passes(repo, phase="integration")


# ---------------------------------------------------------------------- F§5 test 19

def test_a_conflict_resolved_above_the_integration_version_needs_no_further_increment(repo):
    repo.commit("mine", {"kankan/a.py": "a = 'mine'\n"}, version="0.3.34")
    repo.switch("main")
    repo.commit("theirs", {"kankan/a.py": "a = 'theirs'\n"}, version="0.3.33")
    repo.switch("card")
    repo.git("merge", "-q", "main", check=False)
    repo.commit("resolved", {"kankan/a.py": "a = 'both'\n"}, version="0.3.34")
    assert len(repo.git("rev-list", "--parents", "-n1", "HEAD").split()) == 3
    passes(repo, phase="integration")


# ---------------------------------------------------------------------- F§5 test 20

def test_a_branch_without_the_script_is_checked_by_it(repo):
    assert not (repo.path / "kankan.tune").exists()
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    refused(repo)


# ---------------------------------------------------------------------- F§5 test 21

def test_a_merged_branch_without_increments_is_listed_and_one_commit_covers_it(repo):
    repo.switch("topic", "main")
    one = repo.commit("one", {"kankan/one.py": "1\n"})
    two = repo.commit("two", {"kankan/two.py": "2\n"})
    repo.switch("card")
    repo.merge("topic")
    out = refused(repo)
    assert f"{one} one" in out and f"{two} two" in out and "Merge" not in out
    repo.commit("version", version="0.3.33")
    passes(repo)


# ---------------------------------------------------------------------- F§5 test 22

@pytest.mark.parametrize("text", ["0.4\n", None, "1.2.3.4\n", "0.3.x\n", "\u00b9.2.3\n"])
def test_an_invalid_or_missing_version_has_its_own_message(repo, text):
    repo.commit("zebra", {"kankan/a.py": "a = 2\n", "kankan/VERSION": text})
    assert refused(repo) == INVALID + ("Set kankan/VERSION above 0.3.32, the version of `main`, in a new commit, "
                                       "without rewriting the existing commits.\n")


def test_an_invalid_version_with_none_to_compare_with_asks_for_three_numbers(repo):
    repo.switch("main")
    repo.commit("broken", version="0.4")
    repo.switch("next", "main")
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    assert refused(repo) == INVALID + ("Set kankan/VERSION to three numbers separated by dots, in a new commit, "
                                       "without rewriting the existing commits.\n")


# ---------------------------------------------------------------------- an integration branch that moved on

def move_main(repo: Repo, version: str) -> None:
    repo.switch("main")
    repo.commit("theirs", {"kankan/theirs.py": "t\n"}, version=version)
    repo.switch("card")


def test_the_advice_is_above_the_version_of_a_moved_integration_branch(repo):
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    move_main(repo, "0.3.36")
    out = refused(repo)
    assert "The version 0.3.32 is not higher than 0.3.32, the version where this branch last met `main`." in out
    assert "above 0.3.36 (this branch has 0.3.32, `main` has 0.3.36)" in out
    assert "`main` has 0.3.32" not in out and "of `main`" not in out


def test_an_invalid_version_is_told_the_version_of_a_moved_integration_branch(repo):
    repo.commit("change", {"kankan/a.py": "a = 2\n"}, version="0.4")
    move_main(repo, "0.3.36")
    assert refused(repo) == INVALID + ("Set kankan/VERSION above 0.3.36, the version of `main`, in a new commit, "
                                       "without rewriting the existing commits.\n")


@pytest.mark.parametrize("version", ["0.3.1", "0.4"])
def test_an_invalid_version_names_the_meeting_point_when_it_is_the_highest(repo, version):
    repo.commit("change", {"kankan/a.py": "a = 2\n"}, version="0.4")
    move_main(repo, version)
    assert refused(repo) == INVALID + ("Set kankan/VERSION above 0.3.32, the version where this branch last met "
                                       "`main`, in a new commit, without rewriting the existing commits.\n")


@pytest.mark.parametrize("version", ["0.3.36", "0.4"])
def test_a_moved_integration_branch_does_not_change_what_passes(repo, version):
    repo.commit("change", {"kankan/a.py": "a = 2\n"}, version="0.3.33")
    move_main(repo, version)
    passes(repo)


def test_an_integration_branch_that_moved_to_an_invalid_version_is_told_as_such(repo):
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    move_main(repo, "0.4")
    out = refused(repo)
    assert "The version 0.3.32 is not higher than 0.3.32, the version where this branch last met `main`." in out
    assert "above 0.3.32 (this branch has 0.3.32, `main` has (no valid version))" in out


# ---------------------------------------------------------------------- F§5 test 23

@pytest.mark.parametrize("phase", ["analysis", "review"])
def test_analysis_and_review_pass_whatever_the_branch_contains(repo, phase):
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    passes(repo, phase=phase)
    refused(repo, phase="impl")


# ---------------------------------------------------------------------- merges and versions

def test_a_merge_that_takes_over_the_higher_version_covers_nothing(repo):
    forgot = repo.commit("forgets", {"kankan/mine.py": "m\n"})
    repo.switch("topic", "main")
    repo.commit("raised", {"kankan/t.py": "t\n"}, version="0.3.33")
    repo.switch("card")
    repo.merge("topic")
    out = refused(repo)
    assert f"{forgot} forgets" in out and "Merge" not in out


def test_a_merge_that_raises_above_both_sides_covers_both(repo):
    repo.commit("forgets", {"kankan/mine.py": "m\n"})
    repo.switch("topic", "main")
    repo.commit("raised", {"kankan/t.py": "t\n"}, version="0.3.33")
    repo.commit("forgets too", {"kankan/u.py": "u\n"})
    repo.switch("card")
    repo.git("merge", "-q", "--no-ff", "--no-commit", "topic")
    repo.commit("merged", version="0.3.34")
    passes(repo)


def test_versions_are_compared_number_by_number(repo):
    repo.commit("nine", {"kankan/a.py": "a = 2\n"}, version="0.3.99")
    repo.switch("main")
    repo.git("merge", "-q", "--ff-only", "card")
    repo.commit("base", version="0.3.9")
    repo.switch("next", "main")
    repo.commit("ten", {"kankan/a.py": "a = 3\n"}, version="0.3.10")
    passes(repo)


def test_an_invalid_version_on_the_integration_branch_counts_as_lower(repo):
    repo.switch("main")
    repo.commit("broken", version="0.4")
    repo.switch("next", "main")
    repo.commit("change", {"kankan/a.py": "a = 2\n"}, version="0.0.1")
    passes(repo)


def test_commits_of_the_integration_branch_are_not_examined(repo):
    repo.switch("main")
    repo.commit("theirs without increment", {"kankan/t.py": "t\n"})
    repo.switch("card")
    repo.commit("docs", {"README.md": "r\n"})
    repo.merge("main")
    repo.commit("mine", {"kankan/m.py": "m\n"}, version="0.3.33")
    passes(repo)


def test_titles_are_printed_as_they_are(repo):
    repo.commit("odd | title\ttab %s é", {"kankan/a.py": "a = 2\n"})
    assert "odd | title\ttab %s é" in refused(repo)


# ---------------------------------------------------------------------- the way it runs

def test_a_failing_git_command_exits_2_with_its_error(repo):
    done = repo.check(branch="no-such-branch")
    assert done.returncode == 2 and "no-such-branch" in done.stdout


def test_a_branch_without_a_common_commit_exits_2_and_says_so(repo):
    repo.git("checkout", "-q", "--orphan", "unrelated")
    repo.commit("unrelated")
    done = repo.check()
    assert done.returncode == 2 and "no common commit" in done.stdout


def test_without_an_integration_branch_it_exits_2(repo):
    done = repo.check(branch="")
    assert done.returncode == 2 and "KANKAN_INTEGRATION_BRANCH" in done.stdout


def test_the_first_argument_names_the_integration_branch_and_a_subfolder_works(repo):
    repo.commit("change", {"kankan/a.py": "a = 2\n", "sub/x": "x\n"})
    done = repo.check("main", phase=None, branch="", cwd=repo.path / "sub")
    assert done.returncode == 1, done.stdout + done.stderr


def test_the_setting_of_this_repository_runs_the_script_from_a_path_with_a_space(repo, tmp_path):
    command = tune.Settings.load(ROOT).get("phase_check_command")
    assert command, "phase_check_command is not set in kankan.tune/config.properties"
    checkout = tmp_path / "main checkout"
    (checkout / "kankan.tune").mkdir(parents=True)
    shutil.copy(SCRIPT, checkout / "kankan.tune")
    repo.commit("change", {"kankan/a.py": "a = 2\n"})
    env = dict(os.environ, KANKAN_MAIN_CHECKOUT=str(checkout), KANKAN_PHASE="impl", KANKAN_INTEGRATION_BRANCH="main")
    done = subprocess.run(["bash", "-c", command], cwd=repo.path, env=env, capture_output=True, text=True, timeout=60)
    assert done.returncode == 1 and "change" in done.stdout, done.stdout + done.stderr
