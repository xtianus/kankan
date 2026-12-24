"""``kankan destroy`` of version 0.2: operations F§10 tests 8, 10 (destroy part) and 21–24, the team review and
blocked worktrees, and a version-1 board (operations F§7, T§7)."""

import fcntl
import json
import os
import subprocess
from pathlib import Path

import pytest

from kankan.config import registry_block
from kankan.errors import KankanError, Status
from kankan import cli, destroy, messages, teamreview, tune
from tests.conftest import git
from tests.fixtures.v1_board import build_v1_board
from tests.destroy_helpers import (AGENT_LABELS, DESC, IMPL, KANKAN_LISTS, NAME, OWNED, RESUME, RESUME_OUTSIDE, REVIEW,
                                   SHORT, SLUG, Script, add_agent_labels, agent_refs, board_phrase, branches, disk,
                                   full_project, only_locks, run, target_lists, writes)  # noqa: F401 - the fixture


def held_lock(path):
    """A flock held on ``path`` as a running launcher or dispatcher holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    return fd


class Sessions:
    """A tmux server holding sessions of the clone."""

    def __init__(self, repo, *names):
        self.owned = {name: str(repo) for name in names}

    def sessions_with_option(self, option):
        return dict(self.owned)


# --- F§10 test 8 -----------------------------------------------------------------------------------------------

def test_destroy_refuses_while_agents_run(full_project, tmp_path, monkeypatch):
    """F§10 test 8: an instance, the dispatcher, a project session or the autostart unit makes destroy refuse,
    naming `kankan stop`; a `kankan resolve` session is closed by hand; nothing is read or written."""
    full = full_project
    (full.paths.kankan_dir / "dispatcher.lock").touch()
    lock = held_lock(full.paths.kankan_dir / "instances" / f"{IMPL}.lock")
    before = (repr(full.fake.state), disk(full.paths))
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())
    os.close(lock)
    assert caught.value.status == Status.NEEDS_ACTION
    assert f"instance {IMPL} is running (lock held)" in caught.value.message
    assert "kankan stop" in caught.value.message
    assert (repr(full.fake.state), disk(full.paths)) == before and not writes(full.fake)

    dispatcher = held_lock(full.paths.kankan_dir / "dispatcher.lock")
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())
    os.close(dispatcher)
    assert "the dispatcher is running (lock held)" in caught.value.message

    resolve = f"kkx-{full.repo.name}-resolve-{SHORT}"
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(), tmux=Sessions(full.repo, f"kk-{full.repo.name}-{IMPL}", resolve))
    entries = caught.value.data["running"]
    assert [entry["remedy"] for entry in entries] == ["kankan stop", f"tmux kill-session -t {resolve}"]

    from kankan import agents_up
    unit = agents_up.unit_path(full.paths)
    unit.parent.mkdir(parents=True, exist_ok=True)
    unit.write_text("[Unit]\n")
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())
    assert "autostart unit" in caught.value.message
    unit.unlink()
    assert (repr(full.fake.state), disk(full.paths)) == before and not writes(full.fake)


def test_destroy_wrong_phrase_changes_nothing(full_project):
    """F§10 test 8: any other answer, Ctrl-C or end of input cancels with nothing changed."""
    full = full_project
    for answer in ("destroy team board 2", f"destroy {SLUG}", "", None, "remove local kankan state"):
        before = (repr(full.fake.state), disk(full.paths))
        requests = len(full.fake.requests)
        assert run(full.repo, Script(answer)) == {"cancelled": True}
        assert (repr(full.fake.state), disk(full.paths)) == before
        assert not writes(full.fake) and all(m == "GET" for m, _ in full.fake.requests[requests:])


def test_destroy_empties_lists_and_removes_local_state_keeps_branches_tune_credentials(full_project):
    """F§10 test 8 and the destroy part of test 10: kankan's lists emptied and kept, `Resume` labels deleted (not
    one a card outside kankan's lists carries, nor `Resume hiring`), the registry block removed; the instances',
    team review and blocked worktrees, every agent ref and the state removed; the branches (the `integration:`
    branch included, with its label), `kankan.tune`, the credentials and the user-level folders kept."""
    full = full_project
    fake, cfg, paths = full.fake, full.cfg, full.paths
    before_branches = branches(full.repo)
    tune_before = sorted((p.relative_to(full.tune), p.read_bytes()) for p in full.tune.rglob("*") if p.is_file())
    said = []
    script = Script(board_phrase())
    report = run(full.repo, script, said=said)
    assert len(script.prompts) == 1
    state = fake.state
    targets = target_lists(cfg)
    assert not [card for card in state["cards"].values() if card["idList"] in targets]
    assert all(not state["lists"][list_id]["closed"] for list_id in targets)
    assert sorted(state["lists"][list_id]["name"] for list_id in targets) == sorted(KANKAN_LISTS)
    labels = state["labels"]
    assert full.resume not in labels
    assert {full.resume_outside, full.hiring, full.owned_label} <= set(labels)
    assert set(cfg.labels.values()) <= set(labels)
    assert state["boards"][cfg.board_id]["desc"] == DESC
    assert full.ideas_card in state["cards"] and not state["lists"][full.ideas]["closed"]
    for worktree in (full.impl_wt, full.review_wt, full.teamreview_wt, full.blocked_wt):
        assert not worktree.exists()
    assert git(full.repo, "worktree", "list", "--porcelain").count("worktree ") == 1
    assert agent_refs(full.repo) == ""
    ok, files = only_locks(paths.kankan_dir)
    assert ok, files
    assert not (paths.kankan_dir / "config.json").exists() and not (paths.kankan_dir / "attachments").exists()
    assert not (paths.gcd / "hooks" / "pre-push").exists()
    assert subprocess.run(["git", "-C", str(full.repo), "config", "--get", "kankan.integrationBranch"],
                          capture_output=True).returncode == 1
    exclude = (paths.gcd / "info" / "exclude").read_text().splitlines()
    assert "# kankan" not in exclude and "/.kankan/" not in exclude and "*.tmp" in exclude
    assert branches(full.repo) == before_branches and f"refs/heads/{OWNED} " in before_branches
    assert sorted((p.relative_to(full.tune), p.read_bytes()) for p in full.tune.rglob("*") if p.is_file()) \
        == tune_before and tune_before
    assert all(path.read_text() == "keep" for path in full.sentinels)
    assert {path: path.read_bytes() for path in full.user_files} == full.user_files  # credentials, agents.json
    assert not (paths.kankan_dir / "log.jsonl").exists() and (paths.kankan_dir / "project.lock").exists()
    board = report["board"]
    assert board["url"] == f"https://trello.com/b/{cfg.board_short}"
    assert report["board_skipped"] is None and report["manual_board_cleanup"] is None
    assert report["next"] == f"kankan init https://trello.com/b/{cfg.board_short}"
    assert board["registry_removed"] and board["labels_deleted"] == [RESUME] and board["lists_archived"] == []
    assert sum(board["cards_deleted"].values()) == 9  # six cards, `Instructions`, `Alerts` and `Global Commands`
    assert sorted(item["name"] for item in report["kept_lists"]) == sorted(KANKAN_LISTS)
    assert sorted(report["worktrees_removed"]) == sorted(
        str(path) for path in (full.impl_wt, full.review_wt, full.teamreview_wt, full.blocked_wt))
    assert report["refs_deleted"] == 5  # a card record, two instances, the integration branch, the dispatcher
    assert report["hook"] == "removed" and report["git_config"] and report["exclude"] and report["state_removed"]
    assert report["owned_branches"] == [{"name": OWNED, "local": True, "origin": False}]
    text = destroy.report_text(report)
    assert f"The integration branch `{OWNED}` is kept (local)" in text and "kankan.tune" in text
    assert f"kankan init https://trello.com/b/{cfg.board_short}" in text and RESUME_OUTSIDE in text
    assert NAME not in text and NAME not in "\n".join(said + script.prompts)
    assert run(full.repo, Script()) == {"nothing_to_destroy": True}
    assert destroy.report_text({"cancelled": True}) == "cancelled: nothing changed"


def test_destroy_deletes_every_agent_type_label(full_project):
    """Phase labels F§7 check 12: named in the inventory, deleted whoever carries them and named in the report; the
    user's card stays without the label, the user's labels and an outside card's `Resume` label stay."""
    full = full_project
    ids = add_agent_labels(full)
    said = []
    report = run(full.repo, Script(board_phrase()), said=said)
    inventory = next(line for line in "\n".join(said).splitlines() if line.startswith("  delete 5 labels: "))
    assert all(name in inventory for name in (RESUME, *AGENT_LABELS))
    labels = {label["name"] for label in full.fake.state["labels"].values()}
    assert not set(AGENT_LABELS) & labels
    assert {"review: needs-more-work", "Review overflow", "integration:cms-rework", RESUME_OUTSIDE,
            "Resume hiring"} <= labels
    card = full.fake.state["cards"][full.ideas_card]
    assert ids[AGENT_LABELS[2]] not in card["idLabels"] and full.resume_outside in card["idLabels"]
    assert sorted(report["board"]["labels_deleted"]) == sorted((RESUME, *AGENT_LABELS))
    assert report["board"]["labels_kept"] == []
    text = destroy.report_text(report)
    assert all(name in text for name in AGENT_LABELS)


def test_destroy_interrupted_run_is_finished_by_the_next(full_project, monkeypatch):
    """F§10 test 8: a run stopped by a failed worktree removal leaves the configuration; the next run finishes."""
    full = full_project
    real = destroy._remove_worktree

    def fail_once(ctx, target, force=False):
        if target.path == full.review_wt:
            raise KankanError(Status.NEEDS_ACTION, "simulated failure")
        return real(ctx, target, force)
    monkeypatch.setattr(destroy, "_remove_worktree", fail_once)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert caught.value.status == Status.NEEDS_ACTION and "simulated failure" in caught.value.message
    assert (full.paths.kankan_dir / "config.json").exists() and agent_refs(full.repo)
    assert registry_block(full.fake.state["boards"][full.cfg.board_id]["desc"]) is None
    monkeypatch.setattr(destroy, "_remove_worktree", real)
    report = run(full.repo, Script(board_phrase()))  # a board without a block after an interrupted run is ours
    assert report["state_removed"] and not full.review_wt.exists() and agent_refs(full.repo) == ""
    assert run(full.repo, Script()) == {"nothing_to_destroy": True}


def test_destroy_leaves_a_board_bound_to_another_clone_alone(full_project):
    """F§10 test 8: a board whose registry block names another clone is not touched: `remove local kankan state`."""
    full = full_project
    board = full.fake.state["boards"][full.cfg.board_id]
    board["desc"] = board["desc"].replace(full.cfg.registry_id, "f" * 32)
    before = repr(full.fake.state)
    script = Script("remove local kankan state")
    report = run(full.repo, script)
    assert report["board"] is None and report["board_skipped"] == "another clone"
    assert repr(full.fake.state) == before and not writes(full.fake)
    assert report["state_removed"] and agent_refs(full.repo) == ""
    assert "The board was left alone" in destroy.report_text(report)


# --- F§10 test 21 ----------------------------------------------------------------------------------------------

def test_destroy_work_at_risk_prints_commands_and_needs_the_discard_phrase(full_project):
    """F§10 test 21: a dirty worktree, a rebase in progress, an unreachable detached commit, an interrupted block
    snapshot and a missing worktree whose index holds a staged file each print commands and need `discard
    uncommitted work`; ignored files alone are counted and ask nothing."""
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    git(full.review_wt, "commit", "-q", "--allow-empty", "-m", "lost commit")
    blocked = full.blocked_wt
    (blocked / "a.txt").write_text("1\n")
    git(blocked, "add", "a.txt")
    git(blocked, "commit", "-q", "-m", "base")
    git(blocked, "checkout", "-q", "-b", "side")
    (blocked / "a.txt").write_text("2\n")
    git(blocked, "commit", "-q", "-am", "side")
    git(blocked, "checkout", "-q", "--detach", "HEAD~1")
    (blocked / "a.txt").write_text("3\n")
    git(blocked, "commit", "-q", "-am", "other")
    subprocess.run(["git", "-C", str(blocked), "rebase", "side"], capture_output=True)
    snapshot = full.paths.kankan_dir / "instances" / f"{IMPL}.block" / "files"
    snapshot.mkdir(parents=True)
    (snapshot / "merged.py").write_text("x")
    (full.paths.kankan_dir / "instances" / f"{IMPL}.state.json").write_text(json.dumps(
        {"block_journal": {"short": SHORT, "card": "c" * 24, "files": ["merged.py"], "done": ["snapshot"]}}))
    said = []
    assert run(full.repo, Script(None), said=said) == {"cancelled": True}
    text = "\n".join(said)
    assert f"Uncommitted work in {full.impl_wt}" in text and f"git -C {full.impl_wt} status" in text
    assert "rebase" in text and f"git -C {blocked} rebase --abort" in text
    assert "lost commit" in text and f"git -C {full.review_wt} branch <name>" in text
    assert f"Interrupted kankan block {SHORT} (instance {IMPL})" in text and "merged.py" in text
    assert f"complete it: kankan up (the launcher of {IMPL}" in text and "kankan agent" not in text
    report = run(full.repo, Script("discard uncommitted work", board_phrase()))
    assert report["state_removed"] and not full.impl_wt.exists() and not blocked.exists()


def test_destroy_ignored_files_alone_ask_nothing(full_project):
    full = full_project
    (full.repo / ".gitignore").write_text("*.log\n")
    git(full.repo, "add", ".gitignore")
    git(full.repo, "commit", "-q", "-m", "ignore logs")
    git(full.impl_wt, "checkout", "-q", "--detach", "main")
    (full.impl_wt / "build.log").write_text("x")
    said = []
    script = Script(board_phrase())
    report = run(full.repo, script, said=said)
    assert len(script.prompts) == 1 and report["state_removed"]
    assert f"  remove the worktree {full.impl_wt} (detached HEAD); 1 ignored files deleted with it, e.g. build.log" \
        in "\n".join(said).split("\n")


# --- F§10 test 22 ----------------------------------------------------------------------------------------------

def test_destroy_refuses_a_root_inside_the_state_directory_and_symbolic_links(full_project, tmp_path):
    """F§10 test 22: a worktree root inside kankan's state directory, with a user's directory under it, is refused
    before any question; a symbolic link in kankan's state directory is refused and nothing is followed."""
    full = full_project
    from kankan import tune as tune_module
    user_dir = full.paths.kankan_dir / "wt" / full.paths.project / "mine"
    user_dir.mkdir(parents=True)
    (user_dir / "keep.txt").write_text("keep")
    local = full.repo / tune_module.TUNE_DIR / tune_module.LOCAL_FILE
    saved = local.read_bytes()
    tune_module.write_value(local, "worktree_root", str(full.paths.kankan_dir / "wt"))
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())  # the setting itself is refused: the worktree root is unknown
    assert caught.value.status == Status.NEEDS_ACTION and "worktree root is unknown" in caught.value.message
    assert (user_dir / "keep.txt").read_text() == "keep" and not writes(full.fake)
    alias = tmp_path / "alias"
    os.symlink(full.paths.kankan_dir / "wt", alias)  # the setting is valid; the root resolves inside the state
    tune_module.write_value(local, "worktree_root", str(alias))
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())
    assert caught.value.status == Status.NEEDS_ACTION and str(full.paths.kankan_dir) in caught.value.message
    assert (user_dir / "keep.txt").read_text() == "keep" and not writes(full.fake)
    local.write_bytes(saved)

    outside = tmp_path / "outside.json"
    outside.write_text("{}")
    link = full.paths.kankan_dir / "instances" / f"{REVIEW}.proc.json"
    link.parent.mkdir(exist_ok=True)
    os.symlink(outside, link)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script())
    assert caught.value.status == Status.NEEDS_ACTION and str(link) in caught.value.message
    assert outside.read_text() == "{}" and not writes(full.fake)


# --- F§10 test 23 ----------------------------------------------------------------------------------------------

def during_prompt(action, phrase):
    def reply():
        action()
        return phrase
    return reply


def test_destroy_changes_during_the_questions_stop_the_run(full_project):
    """F§10 test 23: a card added, a configuration written or a ref added while the questions are open stops the
    run with nothing changed."""
    full = full_project
    fake, cfg = full.fake, full.cfg
    actions = [
        lambda: fake.add_card(cfg.lists["analysis"], "late"),
        lambda: (full.paths.kankan_dir / "config.json").write_text(
            (full.paths.kankan_dir / "config.json").read_text().replace('"main"', '"trunk"')),
        lambda: git(full.repo, "update-ref", "refs/agent-instances/analysis-claude-1",
                    git(full.repo, "rev-parse", "HEAD")),
    ]
    for index, action in enumerate(actions):
        try:
            run(full.repo, Script(during_prompt(action, board_phrase())))
        except KankanError as err:
            caught = err
        else:
            raise AssertionError(f"action {index} did not stop the run")
        assert caught.status == Status.NEEDS_ACTION
        assert not writes(fake)
        assert (full.paths.kankan_dir / "config.json").exists() and full.impl_wt.exists(), index


def test_destroy_card_moved_out_survives_and_user_hooks_and_labels_stay(full_project, tmp_path, monkeypatch):
    """F§10 test 23: a card moved out of kankan's lists during the deletion survives; a kankan hook in a global
    `core.hooksPath` survives; a `Resume hiring` label survives."""
    full = full_project
    fake, cfg = full.fake, full.cfg
    hooks = tmp_path / "global-hooks"
    hooks.mkdir()
    (hooks / "pre-push").write_text((full.paths.gcd / "hooks" / "pre-push").read_text())
    config = tmp_path / "gitconfig"
    config.write_text(f"[core]\n\thooksPath = {hooks}\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    moving = fake.add_card(cfg.lists["review"], "moving")["id"]
    from kankan.boardreader import BoardReader
    real = BoardReader.card_place

    def place(self, card_id):
        if card_id == moving:
            fake.user_move(moving, full.ideas)
        return real(self, card_id)
    monkeypatch.setattr(BoardReader, "card_place", place)
    report = run(full.repo, Script(board_phrase()))
    assert moving in fake.state["cards"] and fake.state["cards"][moving]["idList"] == full.ideas
    assert report["board"]["cards_skipped"] == 1
    assert (hooks / "pre-push").exists() and report["hook"] == "shared, kept"
    assert full.hiring in fake.state["labels"]


# --- F§10 test 24 ----------------------------------------------------------------------------------------------

def cli_destroy(repo, monkeypatch, *argv):
    monkeypatch.chdir(repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    monkeypatch.setattr("kankan.tmux.Tmux.sessions_with_option", lambda self, option: {})
    return cli.main(["destroy", *argv])


def test_destroy_without_a_terminal_needs_every_phrase_and_hides_arguments(full_project, monkeypatch, capsys):
    """F§10 test 24: without a terminal destroy proceeds only with every required phrase given; an invalid
    invocation is refused without repeating the arguments."""
    full = full_project
    (full.impl_wt / "dirty.txt").write_text("x")
    before = disk(full.paths)
    assert cli_destroy(full.repo, monkeypatch) == Status.USAGE_ERROR.exit_code
    err = capsys.readouterr().err
    assert "discard uncommitted work" in err and NAME not in err
    assert cli_destroy(full.repo, monkeypatch, "--confirm", board_phrase()) == Status.USAGE_ERROR.exit_code
    capsys.readouterr()
    assert disk(full.paths) == before and not writes(full.fake)
    assert cli_destroy(full.repo, monkeypatch, "--confirm", "destroy", "Team", "Board", "2") \
        == Status.USAGE_ERROR.exit_code
    err = capsys.readouterr().err
    assert err.strip() == f"usage_error: {messages.DESTROY_USAGE}" and "Team" not in err
    assert cli_destroy(full.repo, monkeypatch, "--json", "--confirm", "Board 2") == Status.USAGE_ERROR.exit_code
    out = capsys.readouterr().out
    assert "Board 2" not in out
    assert cli_destroy(full.repo, monkeypatch, "--confirm", "discard uncommitted work",
                       "--confirm", board_phrase()) == 0
    assert not (full.paths.kankan_dir / "config.json").exists() and not full.impl_wt.exists()


# --- worktrees and version-1 boards ------------------------------------------------------------------------------

def test_destroy_removes_teamreview_and_blocked_worktrees(full_project, tmp_path):
    """Operations T§7: the instances', `teamreview-…` and `blocked-…` worktrees are removed; a user's directory in
    the worktree root and a worktree of the user elsewhere are kept."""
    full = full_project
    mine = full.paths.worktree_root / "my-notes"
    mine.mkdir()
    elsewhere = tmp_path / "elsewhere"
    git(full.repo, "worktree", "add", "-q", "--detach", str(elsewhere), "main")
    said = []
    report = run(full.repo, Script(board_phrase()), said=said)
    lines = "\n".join(said).split("\n")
    assert f"  remove the worktree {full.teamreview_wt} (detached HEAD)" in lines
    assert f"  remove the worktree {full.blocked_wt} (detached HEAD)" in lines
    assert not full.teamreview_wt.exists() and not full.blocked_wt.exists()
    assert str(full.teamreview_wt) in report["worktrees_removed"] and str(full.blocked_wt) in report["worktrees_removed"]
    assert mine.is_dir() and elsewhere.is_dir()
    assert str(elsewhere) in git(full.repo, "worktree", "list")


def test_destroy_finds_managed_snapshot_through_symlinked_root_but_keeps_user_checkout(full_project, tmp_path):
    full = full_project
    alias = tmp_path / "worktree-root-alias"
    alias.symlink_to(full.paths.worktree_root.parent, target_is_directory=True)
    tune.write_value(full.repo / tune.TUNE_DIR / tune.LOCAL_FILE, "worktree_root", str(alias))
    foreign = full.paths.worktree_root / "teamreview-analysis-claude-7"
    git(full.repo, "worktree", "add", "-q", "--detach", str(foreign), "main")
    report = run(full.repo, Script(board_phrase()))
    assert str(full.teamreview_wt) in report["worktrees_removed"]
    assert not full.teamreview_wt.exists() and foreign.is_dir() and alias.is_symlink()


def test_destroy_stops_when_a_snapshot_lock_appears_before_final_validation(full_project, monkeypatch):
    full = full_project
    lock = teamreview.snapshot_lock_path(full.paths, IMPL)
    take_project_lock = destroy.project_lock

    def create_snapshot_lock(*args, **kwargs):
        assert not lock.exists()
        lock.touch()
        return take_project_lock(*args, **kwargs)

    monkeypatch.setattr(destroy, "project_lock", create_snapshot_lock)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert caught.value.status is Status.NEEDS_ACTION and caught.value.data["path"] == str(lock)
    assert full.teamreview_wt.is_dir()


def test_destroy_on_a_version_1_board(git_repo, fake_trello, monkeypatch):
    """A clone still configured by version 1 is destroyed as version 1 did: its cards deleted, its seat lists
    archived, its seat refs, worktrees and state removed, its branches kept."""
    v1 = build_v1_board(git_repo, fake_trello, monkeypatch)
    project = v1.project
    cfg = project.cfg
    paths = project.paths
    fake_trello.state["boards"][cfg.board_id]["name"] = NAME
    hook = paths.gcd / "hooks" / "pre-push"  # version 1's hook, which version 1's init installed
    hook.parent.mkdir(exist_ok=True)
    hook.write_text((Path(__file__).parent / "fixtures" / "v1_pre_push").read_text())
    seat_wt = paths.seat_worktree("claude-1")
    assert seat_wt.exists()
    before = branches(git_repo)
    report = run(git_repo, Script(board_phrase()))
    state = fake_trello.state
    seat_lists = [list_id for seat in cfg.seats.values() if seat.role != "qa"
                  for list_id in (seat.in_progress, seat.implemented, seat.review)]
    assert all(state["lists"][list_id]["closed"] for list_id in seat_lists)
    for list_id in (cfg.backlog, cfg.done, cfg.blocked, cfg.qa_list, cfg.settings_list):
        assert not state["lists"][list_id]["closed"]
        assert not [card for card in state["cards"].values() if card["idList"] == list_id]
    assert report["board"]["registry_removed"] and len(report["board"]["lists_archived"]) == len(seat_lists)
    assert sorted(item["name"] for item in report["kept_lists"]) == sorted(
        f"kk: {name}" for name in ("Backlog", "Done", "Blocked", "Q&A", "kankan"))
    assert not seat_wt.exists() and agent_refs(git_repo) == ""
    ok, files = only_locks(paths.kankan_dir)
    assert ok, files
    assert branches(git_repo) == before
    assert Path(paths.kankan_dir / "config.json").exists() is False
    assert report["hook"] == "removed" and not hook.exists()
