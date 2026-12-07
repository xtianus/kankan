"""Branches and worktrees of the phase workflow (workflow technical §17, §11.2, §11.5)."""
import pytest

from kankan import gitutil
from kankan.errors import KankanError, Status
from kankan.v2 import worktrees
from tests.conftest import git


def test_branch_name():
    assert worktrees.branch_name("Ab12Cd34", 2026) == "26kankan-Ab12Cd34"
    assert worktrees.branch_name("Ab12Cd34", 2105) == "05kankan-Ab12Cd34"
    with pytest.raises(KankanError):
        worktrees.branch_name("short", 2026)


def test_reserved_branches_are_the_default_integration_branch_the_user_branch_and_card_branches():
    for name in ("kankan-agents", "main", "26kankan-Ab12Cd34", "05kankan-Zz99Zz99"):
        assert worktrees.reserved_branch(name, default="kankan-agents", user="main"), name
    for name in ("cms-rework", "26kankan-Ab12Cd3", "26kankan-Ab12Cd345", "x26kankan-Ab12Cd34", "kankan-agents2"):
        assert not worktrees.reserved_branch(name, default="kankan-agents", user="main"), name


def test_worktrees_prepare_branch_commits_ahead_and_reflog_subjects(git_repo, tmp_path):
    # the card branch starts at the tip of the card's integration branch, not of the user branch
    git(git_repo, "checkout", "-q", "-b", "cms-rework")
    (git_repo / "cms.txt").write_text("cms\n")
    git(git_repo, "add", "cms.txt")
    git(git_repo, "commit", "-qm", "cms work")
    git(git_repo, "checkout", "-q", "main")
    tip = gitutil.rev(git_repo, "cms-rework")
    assert worktrees.prepare_branch(git_repo, "Ab12Cd34", "cms-rework", year=2026) == "26kankan-Ab12Cd34"
    assert gitutil.rev(git_repo, "26kankan-Ab12Cd34") == tip
    # the branch is reused wherever the integration branch has gone since
    assert worktrees.prepare_branch(git_repo, "Ab12Cd34", "main", year=2027) == "26kankan-Ab12Cd34"
    assert worktrees.commits_ahead(git_repo, "26kankan-Ab12Cd34", "cms-rework") == 0
    assert worktrees.commits_ahead(git_repo, "26kankan-Ab12Cd34", "main") == 1
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", "--detach", str(wt))
    worktrees.checkout(wt, "26kankan-Ab12Cd34")
    (wt / "a.txt").write_text("a\n")
    git(wt, "add", "a.txt")
    git(wt, "commit", "-qm", "first")
    assert worktrees.commits_ahead(git_repo, "26kankan-Ab12Cd34", "cms-rework") == 1
    git(wt, "commit", "-q", "--amend", "-m", "second")
    subjects = worktrees.reflog_subjects(wt)
    assert subjects[0] == "commit (amend): second" and subjects[1] == "commit: first"
    assert worktrees.reflog_length(wt) == len(subjects)
    assert worktrees.reflog_subjects(tmp_path / "nothing") == []


def test_branch_reuse_after_year_change(git_repo):
    git(git_repo, "branch", "25kankan-Ab12Cd34")
    assert worktrees.prepare_branch(git_repo, "Ab12Cd34", "main", year=2026) == "25kankan-Ab12Cd34"
    assert worktrees.prepare_branch(git_repo, "Zz12Zz12", "main", year=2026) == "26kankan-Zz12Zz12"
    git(git_repo, "branch", "26kankan-Ab12Cd34")
    with pytest.raises(KankanError) as exc:
        worktrees.prepare_branch(git_repo, "Ab12Cd34", "main", year=2026)
    assert exc.value.status == Status.NEEDS_RECONCILIATION
    assert exc.value.data["branches"] == ["25kankan-Ab12Cd34", "26kankan-Ab12Cd34"]


def test_dirty_files_ignores_gitignored(git_repo):
    (git_repo / ".gitignore").write_text("build/\n")
    git(git_repo, "add", ".gitignore")
    git(git_repo, "commit", "-qm", "ignore")
    (git_repo / "build").mkdir()
    (git_repo / "build" / "out.o").write_text("x")
    assert worktrees.dirty_files(git_repo) == []
    (git_repo / "a.txt").write_text("x")
    (git_repo / "README.md").write_text("changed\n")
    assert sorted(worktrees.dirty_files(git_repo)) == ["README.md", "a.txt"]


def test_where_checked_out_and_detach(git_repo, tmp_path):
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", "--detach", str(wt))
    git(git_repo, "branch", "feature")
    worktrees.checkout(wt, "feature")
    assert worktrees.where_checked_out(git_repo, "feature") == wt
    assert worktrees.current_branch(wt) == "feature"
    worktrees.detach(wt)
    assert worktrees.where_checked_out(git_repo, "feature") is None
    assert worktrees.branch_checked_out(git_repo, "main") == [git_repo]
    assert not worktrees.merge_in_progress(wt)


def test_remove_if_clean_keeps_a_worktree_with_changes(git_repo, tmp_path):
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", "--detach", str(wt))
    (wt / "new.txt").write_text("x")
    assert not worktrees.remove_if_clean(git_repo, wt) and wt.exists()
    (wt / "new.txt").unlink()
    assert worktrees.remove_if_clean(git_repo, wt) and not wt.exists()
    assert not worktrees.remove_if_clean(git_repo, wt)


def test_reset_detached_discards_everything_and_reports_the_reflog(git_repo, tmp_path):
    """The question checkout (workflow T§11.2): tracked changes, untracked and ignored files, nested repositories."""
    git(git_repo, "checkout", "-q", "-b", "cms-rework")
    (git_repo / ".gitignore").write_text("build/\n")
    git(git_repo, "add", ".gitignore")
    git(git_repo, "commit", "-qm", "ignore")
    git(git_repo, "checkout", "-q", "main")
    tip = gitutil.rev(git_repo, "cms-rework")
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", "--detach", str(wt))
    (wt / "README.md").write_text("changed\n")
    (wt / "junk.txt").write_text("x")
    (wt / "nested").mkdir()
    git(wt / "nested", "init", "-q")
    base, length = worktrees.reset_detached(wt, tip)
    assert base == tip and worktrees.current_branch(wt) is None
    assert length == worktrees.reflog_length(wt)
    assert worktrees.dirty_files(wt) == [] and not (wt / "nested").exists() and not (wt / "junk.txt").exists()
    (wt / "build").mkdir()
    (wt / "build" / "out.o").write_text("x")
    worktrees.reset_detached(wt, tip)
    assert not (wt / "build").exists()
