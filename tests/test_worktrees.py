"""Branches and worktrees of the phase workflow (workflow technical §17, §11.2, §11.5)."""
import pytest

from kankan import gitutil
from kankan.errors import KankanError, Status
from kankan import worktrees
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


# ---------------------------------------------------------------------- the handover of a reassigned card (limit-reassign T§3)

def _card_worktree(git_repo, tmp_path):
    branch = worktrees.prepare_branch(git_repo, "Ab12Cd34", "main", year=2026)
    wt = tmp_path / "wt"
    git(git_repo, "worktree", "add", "-q", str(wt), branch)
    (wt / ".gitignore").write_text("ignored.log\n")
    (wt / "tracked.txt").write_text("one\n")
    (wt / "gone.txt").write_text("bye\n")
    git(wt, "add", ".")
    git(wt, "commit", "-qm", "base")
    return wt, branch, gitutil.rev(wt, "HEAD")


def test_preserve_checkout_keeps_index_files_and_branch(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "tracked.txt").write_text("staged\n")
    git(wt, "add", "tracked.txt")
    (wt / "tracked.txt").write_text("unstaged\n")
    (wt / "new.txt").write_text("new\n")
    identity = worktrees.recovery_identity(wt)
    dest = tmp_path / "recovery" / "saved"
    worktrees.preserve_checkout(git_repo, wt, dest, branch, tip, identity)
    assert gitutil.rev(git_repo, branch) == tip
    assert worktrees.detached(dest)
    assert (dest / "tracked.txt").read_text() == "unstaged\n"
    assert git(dest, "show", ":tracked.txt") == "staged"
    assert (dest / "new.txt").read_text() == "new\n"
    worktrees.preserve_checkout(git_repo, wt, dest, branch, tip, identity)


def test_preserve_checkout_keeps_unfinished_merge(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    side = git(wt, "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "side")
    git(wt, "merge", "-q", "--no-ff", "--no-commit", side)
    identity = worktrees.recovery_identity(wt)
    dest = tmp_path / "recovery"
    worktrees.preserve_checkout(git_repo, wt, dest, branch, tip, identity)
    assert worktrees.merge_in_progress(dest)
    assert worktrees.detached(dest)
    assert gitutil.rev(git_repo, branch) == tip


def test_preserve_checkout_refuses_changed_index(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    identity = worktrees.recovery_identity(wt)
    (wt / "tracked.txt").write_text("changed\n")
    git(wt, "add", "tracked.txt")
    with pytest.raises(KankanError):
        worktrees.preserve_checkout(git_repo, wt, tmp_path / "recovery", branch, tip, identity)
    assert wt.exists()


def test_save_wip_keeps_every_change_like_a_stash(git_repo, tmp_path):
    """Staged, unstaged, deleted and untracked non-ignored files go into one kankan commit on the branch (first parent
    the old tip, a second parent with the distinct staged tree); ignored files stay untouched; a replay returns it."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "tracked.txt").write_text("staged\n")
    git(wt, "add", "tracked.txt")
    (wt / "tracked.txt").write_text("unstaged on top\n")
    (wt / "gone.txt").unlink()
    (wt / "new.txt").write_text("untracked\n")
    (wt / "ignored.log").write_text("ignored\n")
    assert worktrees.handoff_obstacle(git_repo, wt, branch, tip) is None
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == wip
    first, second = git(wt, "rev-list", "--parents", "-n1", wip).split()[1:]
    assert first == tip
    assert git(wt, "show", f"{second}:tracked.txt") == "staged"
    assert git(wt, "show", f"{wip}:tracked.txt") == "unstaged on top"
    assert git(wt, "show", f"{wip}:new.txt") == "untracked"
    assert "gone.txt" not in git(wt, "ls-tree", "--name-only", wip).split()
    assert "ignored.log" not in git(wt, "ls-tree", "--name-only", wip).split() and (wt / "ignored.log").exists()
    assert git(wt, "log", "-1", "--format=%an <%ae> %cn|%s|%(trailers:key=Kankan-Reassign,valueonly)", wip) \
        == "kankan <kankan@localhost> kankan|WIP: reassign Ab12Cd34|0123456789abcdef"
    assert worktrees.dirty_files(wt) == []
    assert worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef") == wip


def test_save_wip_of_staged_content_the_worktree_reverses(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "tracked.txt").write_text("staged\n")
    git(wt, "add", "tracked.txt")
    (wt / "tracked.txt").write_text("one\n")
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    assert wip is not None and git(wt, "rev-parse", f"{wip}^{{tree}}") == git(wt, "rev-parse", f"{tip}^{{tree}}")
    assert git(wt, "show", f"{wip}^2:tracked.txt") == "staged"


def test_save_wip_of_a_clean_worktree_makes_no_commit(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "ignored.log").write_text("ignored\n")
    assert worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef") is None
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == tip


def test_restore_before_wip_and_discard_merge(git_repo, tmp_path):
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "scratch.md").write_text("draft\n")
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    restored = worktrees.restore_before_wip(wt, branch, tip, wip, "Restore", "0123456789abcdef")
    assert git(wt, "rev-parse", f"{restored}^") == wip
    assert git(wt, "rev-parse", f"{restored}^{{tree}}") == git(wt, "rev-parse", f"{tip}^{{tree}}")
    assert not (wt / "scratch.md").exists() and worktrees.dirty_files(wt) == []
    assert worktrees.restore_before_wip(wt, branch, tip, wip, "Restore", "0123456789abcdef") == restored
    side = git(wt, "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "side")
    git(wt, "merge", "-q", "--no-ff", "--no-commit", side)
    (wt / "leftover.txt").write_text("x\n")
    assert worktrees.merge_in_progress(wt)
    worktrees.discard_merge(wt, branch, restored)
    assert not worktrees.merge_in_progress(wt) and worktrees.dirty_files(wt) == []
    assert gitutil.rev(wt, "HEAD") == restored


def test_handoff_obstacles(git_repo, tmp_path):
    """Another branch, a detached checkout expected on a branch, a Git lock, an unsupported operation, a moved tip."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    assert "does not have" in worktrees.handoff_obstacle(git_repo, wt, "other", None)
    assert "is not at" in worktrees.handoff_obstacle(git_repo, wt, branch, "0" * 40)
    private = worktrees.git_dir(wt)
    (private / "index.lock").write_text("")
    assert "another Git command" in worktrees.handoff_obstacle(git_repo, wt, branch, tip)
    (private / "index.lock").unlink()
    (private / "rebase-merge").mkdir()
    assert "rebase" in worktrees.handoff_obstacle(git_repo, wt, branch, tip)
    (private / "rebase-merge").rmdir()
    assert "not a registered" in worktrees.handoff_obstacle(git_repo, tmp_path / "nowhere", branch, tip)
    worktrees.detach(wt)
    assert worktrees.handoff_obstacle(git_repo, wt, None, tip) is None


def test_handover_steps_never_overwrite_newer_commits(git_repo, tmp_path):
    """A replay finding the branch moved since the operation's journal leaves it for reconciliation."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "later.txt").write_text("later\n")
    git(wt, "add", "later.txt")
    git(wt, "commit", "-qm", "a commit made after the request")
    with pytest.raises(KankanError) as err:
        worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    assert err.value.status is Status.NEEDS_RECONCILIATION
    with pytest.raises(KankanError):
        worktrees.discard_merge(wt, branch, tip)
    with pytest.raises(KankanError):
        worktrees.restore_before_wip(wt, branch, tip, tip, "Restore", "0123456789abcdef")
    assert (wt / "later.txt").exists() and gitutil.rev(wt, "HEAD") != tip


def test_handover_steps_never_touch_another_branch_at_the_same_tip(git_repo, tmp_path):
    """A retry finding the worktree on another branch at the journalled commit leaves its files alone: no discard,
    no save onto the card branch, no restoration reset (limit-reassign T§2, T§3)."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    git(wt, "checkout", "-q", "-b", "unrelated")
    (wt / "precious.txt").write_text("keep\n")
    (wt / "tracked.txt").write_text("unrelated work\n")
    for step in (lambda: worktrees.discard_merge(wt, branch, tip),
                 lambda: worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef"),
                 lambda: worktrees.restore_before_wip(wt, branch, tip, tip, "Restore", "0123456789abcdef")):
        with pytest.raises(KankanError) as err:
            step()
        assert err.value.status is Status.NEEDS_RECONCILIATION and "unrelated" in err.value.message
    assert (wt / "precious.txt").read_text() == "keep\n" and (wt / "tracked.txt").read_text() == "unrelated work\n"
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == tip


def test_save_replay_on_another_branch_keeps_its_index(git_repo, tmp_path):
    """A save already applied, then the worktree switched to another branch with staged work: the replay refuses."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "draft.md").write_text("draft\n")
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    git(wt, "checkout", "-q", "-b", "unrelated")
    (wt / "staged.txt").write_text("staged\n")
    git(wt, "add", "staged.txt")
    with pytest.raises(KankanError):
        worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    assert "staged.txt" in git(wt, "diff", "--cached", "--name-only")
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == wip


@pytest.mark.parametrize("staged", [False, True])
def test_restore_refuses_content_changed_after_the_wip(git_repo, tmp_path, staged):
    """Between a failed attempt and its retry the worktree changed (staged or unstaged): the restoration's hard reset
    never runs over it, before or after the restoration commit."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "scratch.md").write_text("draft\n")
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    (wt / "scratch.md").write_text("written after the WIP\n")
    if staged:
        git(wt, "add", "scratch.md")
    with pytest.raises(KankanError) as err:
        worktrees.restore_before_wip(wt, branch, tip, wip, "Restore", "0123456789abcdef")
    assert err.value.status is Status.NEEDS_RECONCILIATION
    assert (wt / "scratch.md").read_text() == "written after the WIP\n"
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == wip


def test_discard_merge_replay_finishes_an_interrupted_clean(git_repo, tmp_path):
    """The reset ran but the clean did not: the merge metadata is gone, and a replay on the same branch finishes."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    side = git(wt, "commit-tree", f"{tip}^{{tree}}", "-p", tip, "-m", "side")
    git(wt, "merge", "-q", "--no-ff", "--no-commit", side)
    git(wt, "reset", "-q", "--hard", tip)
    (wt / "leftover.txt").write_text("x\n")
    worktrees.discard_merge(wt, branch, tip)
    assert not (wt / "leftover.txt").exists() and worktrees.dirty_files(wt) == []


def test_restore_refuses_a_staged_change_the_worktree_reverses(git_repo, tmp_path):
    """Team review finding 2: a new version staged, then the file put back on disk: the combined tree matches the
    WIP but the real index does not, so the hard reset never runs over the staged version."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "scratch.md").write_text("draft\n")
    wip = worktrees.save_wip(wt, branch, tip, "WIP: reassign Ab12Cd34", "0123456789abcdef")
    (wt / "scratch.md").write_text("staged later\n")
    git(wt, "add", "scratch.md")
    (wt / "scratch.md").write_text("draft\n")
    with pytest.raises(KankanError):
        worktrees.restore_before_wip(wt, branch, tip, wip, "Restore", "0123456789abcdef")
    assert git(wt, "show", ":scratch.md") == "staged later"


def test_reset_detached_starts_each_write_only_within_the_deadline(git_repo, tmp_path, virtual_time, monkeypatch):
    """Review 3 finding 2: the deadline passes during the reset; the clean and the detach are refused (a retry does
    them), and the write that ran had its own timeout."""
    import subprocess
    wt, _, _ = _card_worktree(git_repo, tmp_path)
    git(wt, "checkout", "-q", "--detach")
    seen = []
    real_run = subprocess.run

    def slow_run(cmd, *args, **kwargs):
        seen.append((cmd[3:], kwargs.get("timeout")))
        result = real_run(cmd, *args, **kwargs)
        virtual_time[0] += 31
        return result
    monkeypatch.setattr(gitutil.subprocess, "run", slow_run)
    with gitutil.deadline(gitutil.clock.monotonic() + 30):
        with pytest.raises(subprocess.TimeoutExpired):
            worktrees.reset_detached(wt, "HEAD", timeout=worktrees.HANDOFF_TIMEOUT)
    assert seen == [(["reset", "-q", "--hard"], worktrees.HANDOFF_TIMEOUT)]


def test_replay_guards_refuse_a_git_operation_started_since(git_repo, tmp_path):
    """Review 3 finding 1: a cherry-pick (or a new merge) in progress stops the replayed save, restoration and
    discard before any write; its metadata and staged files stay."""
    wt, branch, tip = _card_worktree(git_repo, tmp_path)
    (wt / "tracked.txt").write_text("picked\n")
    git(wt, "add", "tracked.txt")
    pick = worktrees.git_dir(wt) / "CHERRY_PICK_HEAD"
    pick.write_text(tip + "\n")
    with pytest.raises(KankanError) as err:
        worktrees.save_wip(wt, branch, tip, "WIP", "0123456789abcdef")
    assert err.value.status is Status.NEEDS_RECONCILIATION and "cherry-pick" in err.value.message
    with pytest.raises(KankanError):
        worktrees.discard_merge(wt, branch, tip)
    assert pick.exists() and gitutil.rev(git_repo, f"refs/heads/{branch}") == tip
    assert git(wt, "show", ":tracked.txt") == "picked"
    pick.unlink()
    (worktrees.git_dir(wt) / "MERGE_HEAD").write_text(tip + "\n")
    with pytest.raises(KankanError) as err:
        worktrees.expect_checkout(wt, branch, tip)
    assert "merge" in err.value.message
    worktrees.expect_no_operation(wt, branch, merge_ok=True)
    (worktrees.git_dir(wt) / "MERGE_HEAD").unlink()
    (worktrees.git_dir(wt) / "ORIG_HEAD.lock").write_text("")
    with pytest.raises(KankanError) as err:
        worktrees.expect_checkout(wt, branch, tip)
    assert "ORIG_HEAD.lock" in err.value.message
