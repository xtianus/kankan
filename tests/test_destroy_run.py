"""``kankan destroy`` of version 0.2: the questions and the execution (operations F§7 steps 3–7, T§7), ported from
``tests/test_destroy_run.py`` on the version-0.2 project of ``tests/destroy_helpers.py``."""

import fcntl
import os
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

from kankan import messages as trello_messages
from kankan.config import LIST_NAMES, Paths, REGISTRY_START, write_registry_block
from kankan.errors import KankanError, Status
from kankan.trello import TrelloClient
from kankan import destroy, messages, release
from kankan.project import Project
from tests.conftest import git
from tests.helpers import bind_project
from tests.destroy_helpers import (DESC, IMPL, NAME, RESUME, SHORT, SLUG, Script, agent_refs, answers,  # noqa: F401
                                      board_phrase, disk, full_project, run, target_lists, writes)


def destroy_full(full):
    """The right phrase on the full project; returns the report."""
    script = Script(board_phrase())
    report = run(full.repo, script)
    assert len(script.prompts) == 1
    return report


# --- The whole run ------------------------------------------------------------------------------------------

def test_name_never_printed(full_project):
    full = full_project
    said = []
    script = Script(None)
    run(full.repo, script, said=said)
    with pytest.raises(KankanError) as caught:
        run(full.repo, confirm=[f"destroy {SLUG}"], said=said)
    assert caught.value.status == Status.USAGE_ERROR
    report = run(full.repo, Script(board_phrase()), said=said)
    texts = said + script.prompts + [destroy.report_text(report), caught.value.message]
    for text in texts:
        assert NAME not in text and SLUG not in text
    assert any(f"https://trello.com/b/{full.cfg.board_short}" in text for text in said)
    assert NAME not in repr(report) and SLUG not in repr(report)


# --- Work at risk and the questions -------------------------------------------------------------------------

def test_at_risk_needs_discard(full_project):
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    said = []
    script = Script(destroy.DISCARD_PHRASE, None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    assert destroy.DISCARD_PHRASE in script.prompts[0] and len(script.prompts) == 2
    text = "\n".join(said)
    wt = shlex.quote(str(full.impl_wt))
    assert "new.txt" in text and f"git -C {wt} status" in text
    assert f"git -C {wt} clean -fd" in text and f"git -C {wt} switch -c" in text
    assert not writes(full.fake) and (full.impl_wt / "new.txt").exists()
    script = Script(None)
    assert run(full.repo, script) == {"cancelled": True}
    assert len(script.prompts) == 1 and not writes(full.fake)
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert str(full.impl_wt) in report["worktrees_removed"] and not full.impl_wt.exists()


def test_block_snapshot_needs_discard(full_project):
    full = full_project
    snap = full.paths.kankan_dir / "instances" / f"{IMPL}.block"
    (snap / "files" / "dir").mkdir(parents=True)
    (snap / "files" / "dir" / "work.txt").write_text("w")
    said = []
    script = Script(None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    assert destroy.DISCARD_PHRASE in script.prompts[0]
    text = "\n".join(said)
    assert str(snap) in text and "dir/work.txt" in text and "kankan agent" not in text
    assert not writes(full.fake)


def test_block_journal_names_launcher(full_project):
    full = full_project
    from kankan.instancestate import update_state
    update_state(full.paths, IMPL, lambda s: setattr(s, "block_journal", {"short": SHORT, "files": ["a"]}))
    said = []
    assert run(full.repo, Script(None), said=said) == {"cancelled": True}
    assert f"complete it: kankan up (the launcher of {IMPL} restores" in "\n".join(said)


def test_ignored_only_asks_once(full_project):
    full = full_project
    exclude = full.paths.gcd / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "build/\n")
    (full.impl_wt / "build").mkdir()
    (full.impl_wt / "build" / "out.o").write_text("o")
    said = []
    script = Script(board_phrase())
    report = run(full.repo, script, said=said)
    assert len(script.prompts) == 1 and destroy.DISCARD_PHRASE not in script.prompts[0]
    assert "build/out.o" in "\n".join(said)
    assert not full.impl_wt.exists() and report["board"]["registry_removed"]


def test_confirm_rules(full_project):
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    for confirm in ([destroy.DISCARD_PHRASE], [board_phrase()], [destroy.DISCARD_PHRASE, board_phrase(), "x"],
                    [destroy.DISCARD_PHRASE, destroy.DISCARD_PHRASE, board_phrase()],
                    [destroy.DISCARD_PHRASE, destroy.LOCAL_PHRASE]):
        with pytest.raises(KankanError) as caught:
            run(full.repo, confirm=confirm)
        assert caught.value.status == Status.USAGE_ERROR, confirm
        assert NAME not in caught.value.message
        assert not writes(full.fake) and (full.impl_wt / "new.txt").exists()
    report = run(full.repo, confirm=[f"  {board_phrase()} ", destroy.DISCARD_PHRASE])
    assert not full.impl_wt.exists() and report["board"]["registry_removed"]


def test_discard_confirm_when_nothing_at_risk(full_project):
    full = full_project
    with pytest.raises(KankanError) as caught:
        run(full.repo, confirm=[destroy.DISCARD_PHRASE, board_phrase()])
    assert caught.value.status == Status.USAGE_ERROR and not writes(full.fake)


def test_confirm_answers_question_with_terminal(full_project):
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    script = Script(board_phrase())
    run(full.repo, script, confirm=[destroy.DISCARD_PHRASE])
    assert len(script.prompts) == 1 and destroy.DISCARD_PHRASE not in script.prompts[0]


# --- Re-checks under the lock -------------------------------------------------------------------------------

def assert_needs_action_nothing_deleted(full, ask, text=None):
    with pytest.raises(KankanError) as caught:
        run(full.repo, ask)
    assert caught.value.status == Status.NEEDS_ACTION
    if text is not None:
        assert caught.value.message.startswith(text)
    assert not [r for r in writes(full.fake) if r[0] == "DELETE" or r[1].endswith("/closed")]
    assert full.impl_wt.exists() and (full.paths.kankan_dir / "config.json").exists()
    assert git(full.repo, "for-each-ref", "refs/agent-cards") != ""
    return caught.value


def test_rename_after_answer_cancels(full_project):
    full = full_project

    def rename():
        full.fake.state["boards"][full.cfg.board_id]["name"] = "Renamed"
        return board_phrase()
    err = assert_needs_action_nothing_deleted(full, Script(rename), messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not writes(full.fake)
    assert NAME not in err.message and "Renamed" not in err.message


def test_rebind_after_answer_cancels(full_project):
    full = full_project

    def rebind():
        board = full.fake.state["boards"][full.cfg.board_id]
        board["desc"] = write_registry_block(DESC, {"registry-id": "other0000000000"})
        return board_phrase()
    assert_needs_action_nothing_deleted(full, Script(rebind), messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not writes(full.fake)


def test_block_removed_after_answer_cancels(full_project):
    full = full_project

    def unbind():
        full.fake.state["boards"][full.cfg.board_id]["desc"] = DESC
        return board_phrase()
    assert_needs_action_nothing_deleted(full, Script(unbind), messages.DESTROY_BOARD_CHANGED_AFTER)


def test_gate_after_answer(full_project):
    full = full_project
    held = []

    def take_lock():
        path = full.paths.kankan_dir / "instances" / f"{IMPL}.lock"
        path.parent.mkdir(exist_ok=True)
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        held.append(fd)
        return board_phrase()
    try:
        err = assert_needs_action_nothing_deleted(full, Script(take_lock))
    finally:
        for fd in held:
            os.close(fd)
    assert "kankan stop" in err.message and not writes(full.fake)


def test_dirty_after_answer_cancels(full_project):
    full = full_project

    def dirty():
        (full.impl_wt / "late.txt").write_text("late work")
        return board_phrase()
    err = assert_needs_action_nothing_deleted(full, Script(dirty))
    assert "changed since the inventory" in err.message and str(full.impl_wt) in err.message
    assert (full.impl_wt / "late.txt").exists()


def test_other_worktree_dirty_after_discard_cancels(full_project):
    """The discard phrase covers only the worktrees at risk at the inventory: another one dirtied while the
    questions are open stops destroy before the first board write."""
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    late = full.blocked_wt / "late.txt"

    def dirty():
        late.write_text("late work")
        return board_phrase()
    err = assert_needs_action_nothing_deleted(full, Script(destroy.DISCARD_PHRASE, dirty))
    assert "changed since the inventory" in err.message and str(full.blocked_wt) in err.message
    assert not writes(full.fake)
    assert late.read_text() == "late work" and full.blocked_wt.exists()
    assert (full.impl_wt / "new.txt").exists()


def test_discarded_worktree_edited_after_answer_removed(full_project):
    """Edits inside a worktree confirmed for discard while the questions are open are discarded with it."""
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")

    def edit():
        (full.impl_wt / "new.txt").write_text("more work")
        (full.impl_wt / "later.txt").write_text("later work")
        return board_phrase()
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, edit))
    assert str(full.impl_wt) in report["worktrees_removed"] and not full.impl_wt.exists()
    assert not full.blocked_wt.exists() and report["state_removed"]


def test_gate_before_questions(full_project):
    full = full_project
    fd = os.open(full.paths.kankan_dir / "instances" / f"{IMPL}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        script = Script()
        with pytest.raises(KankanError) as caught:
            run(full.repo, script)
    finally:
        os.close(fd)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == []
    assert "kankan stop" in caught.value.message and caught.value.data["running"]


# --- Interruptions ------------------------------------------------------------------------------------------

def test_card_404_during_delete(full_project, monkeypatch):
    full = full_project
    card = next(c for c in full.fake.state["cards"].values() if c["idList"] == full.cfg.lists["analysis"])
    real = TrelloClient.card_place

    def place_then_gone(self, card_id):
        result = real(self, card_id)
        if card_id == card["id"]:
            full.fake.user_delete(card_id)  # deleted by a user between the re-read and the delete
        return result

    monkeypatch.setattr(TrelloClient, "card_place", place_then_gone)
    report = run(full.repo, Script(board_phrase()))
    assert ("DELETE", f"/1/cards/{card['id']}") in full.fake.requests
    assert report["state_removed"] and not (full.paths.kankan_dir / "config.json").exists()


def test_user_deleted_card_during_question(full_project):
    full = full_project

    def user_delete():
        card = next(c for c in full.fake.state["cards"].values() if c["idList"] == full.cfg.lists["analysis"])
        full.fake.user_delete(card["id"])
        return board_phrase()
    report = run(full.repo, Script(user_delete))
    assert report["state_removed"]


def test_board_items_moved_during_question_kept(full_project):
    full = full_project
    card = next(c for c in full.fake.state["cards"].values()
                if c["idList"] == full.cfg.lists["normalization"] and full.resume not in c["idLabels"])["id"]

    def move():
        full.fake.user_move(card, full.ideas)
        full.fake.user_label(full.ideas_card, full.resume)
        return board_phrase()
    report = run(full.repo, Script(move))
    assert card in full.fake.state["cards"] and full.resume in full.fake.state["labels"]
    assert report["board"]["labels_deleted"] == [] and report["state_removed"]
    assert ("DELETE", f"/1/cards/{card}") not in full.fake.requests


def test_interrupt_during_cards_then_rerun(full_project, virtual_time):
    full = full_project
    plan, _ = destroy.board_plan(destroy.Ctx.open(full.repo))
    order = [card for cards in plan.cards.values() for card in cards]
    full.fake.inject("DELETE", f"/1/cards/{order[2]}$", "500", times=10)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION
    assert sum(err.data["board"]["cards_deleted"].values()) == 2
    assert err.data["left"] and not err.data["worktrees_removed"]
    assert NAME not in err.message and "injected" not in err.message
    assert (full.paths.kankan_dir / "config.json").exists() and full.impl_wt.exists()
    full.fake.faults.clear()
    plan, _ = destroy.board_plan(destroy.Ctx.open(full.repo))
    assert len([card for cards in plan.cards.values() for card in cards]) == len(order) - 2
    report = run(full.repo, Script(board_phrase()))
    assert report["state_removed"] and not full.impl_wt.exists()
    assert not [c for c in full.fake.state["cards"].values() if c["idList"] in target_lists(full.cfg)]


def test_interrupt_after_registry_then_rerun(full_project, monkeypatch):
    full = full_project
    original = destroy._remove_worktree

    def broken(ctx, target, **kwargs):
        raise KankanError(Status.NEEDS_ACTION, "simulated")
    monkeypatch.setattr(destroy, "_remove_worktree", broken)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert caught.value.status == Status.NEEDS_ACTION
    assert caught.value.data["board"]["registry_removed"]
    assert REGISTRY_START not in full.fake.state["boards"][full.cfg.board_id]["desc"]
    assert (full.paths.kankan_dir / "config.json").exists()
    assert git(full.repo, "for-each-ref", "refs/agent-cards") != ""
    monkeypatch.setattr(destroy, "_remove_worktree", original)
    said = []
    report = run(full.repo, Script(board_phrase()), said=said)
    assert report["board"]["registry_removed"] is False and sum(report["board"]["cards_deleted"].values()) == 0
    assert report["state_removed"] and not full.impl_wt.exists()
    assert full.fake.state["boards"][full.cfg.board_id]["desc"] == DESC


def test_worktree_failure_stops_before_refs(full_project, monkeypatch):
    full = full_project
    real = destroy.gitutil.run_bytes

    def failing(repo, args, **kwargs):
        if args[:2] == ["worktree", "remove"]:
            raise PermissionError(13, "Permission denied")
        return real(repo, args, **kwargs)
    monkeypatch.setattr(destroy.gitutil, "run_bytes", failing)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and "Permission denied" in err.message
    assert str(full.blocked_wt) in err.message or str(full.impl_wt) in err.message
    assert git(full.repo, "for-each-ref", "refs/agent-cards") != ""
    assert (full.paths.kankan_dir / "config.json").exists()


def test_state_permission_error_keeps_config(full_project, monkeypatch):
    full = full_project
    real = os.unlink

    def denied(path, *args, **kwargs):
        if str(path).endswith("yarn.lock"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(destroy.os, "unlink", denied)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert caught.value.status == Status.NEEDS_ACTION and "yarn.lock" in caught.value.message
    assert (full.paths.kankan_dir / "config.json").exists()
    monkeypatch.setattr(destroy.os, "unlink", real)
    report = run(full.repo, Script(board_phrase()))
    assert report["state_removed"]


def test_ref_changed_stops(full_project):
    full = full_project
    project = full.project
    ref = git(full.repo, "for-each-ref", "--format=%(refname)", "refs/agent-cards")
    new = {}

    def change():
        oid = project.refs.write_blob({"schema": 2, "changed": True})
        git(full.repo, "update-ref", ref, oid)
        new[ref] = oid
        return board_phrase()
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(change))
    err = caught.value
    # changed during the questions: the re-check under the lock stops before any write
    assert err.status == Status.NEEDS_ACTION and err.message == messages.DESTROY_REFS_CHANGED_BEFORE
    assert not writes(full.fake) and full.impl_wt.exists()
    assert git(full.repo, "rev-parse", ref) == new[ref]
    report = run(full.repo, Script(board_phrase()))
    assert report["refs_deleted"] == 5 and report["state_removed"]
    assert agent_refs(full.repo) == ""


def test_ref_changed_during_destruction_stops(full_project, monkeypatch):
    full = full_project
    project = full.project
    ref = git(full.repo, "for-each-ref", "--format=%(refname)", "refs/agent-cards")
    new = {}
    real = TrelloClient.delete_label

    def change(self, label_id):
        if not new:
            oid = project.refs.write_blob({"schema": 2, "changed": True})
            git(full.repo, "update-ref", ref, oid)
            new[ref] = oid
        return real(self, label_id)

    monkeypatch.setattr(TrelloClient, "delete_label", change)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    monkeypatch.setattr(TrelloClient, "delete_label", real)
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and err.message.startswith(messages.DESTROY_REFS_CHANGED.split("{")[0])
    assert not [c for c in full.fake.state["cards"].values() if c["idList"] in target_lists(full.cfg)]
    assert not full.impl_wt.exists() and not full.blocked_wt.exists()
    assert git(full.repo, "rev-parse", ref) == new[ref]
    assert git(full.repo, "for-each-ref", "refs/agent-instances") != ""
    assert (full.paths.kankan_dir / "config.json").exists()
    report = run(full.repo, Script(board_phrase()))
    assert report["refs_deleted"] == 5 and report["state_removed"]
    assert agent_refs(full.repo) == ""


def test_symbolic_ref_refuses(full_project):
    full = full_project
    main = git(full.repo, "rev-parse", "refs/heads/main")
    git(full.repo, "symbolic-ref", "refs/agent-instances/impl-claude-7", "refs/heads/main")
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == []
    assert "git update-ref --no-deref -d refs/agent-instances/impl-claude-7" in caught.value.message
    assert git(full.repo, "rev-parse", "refs/heads/main") == main and not writes(full.fake)


def test_unrelated_stale_registration_kept(full_project, tmp_path):
    full = full_project
    elsewhere = tmp_path / "elsewhere"
    git(full.repo, "worktree", "add", "-q", "--detach", str(elsewhere))
    admin = full.paths.gcd / "worktrees" / "elsewhere"
    assert admin.is_dir()
    shutil.rmtree(elsewhere)
    destroy_full(full)
    assert admin.is_dir()


def test_missing_target_unregistered(full_project):
    full = full_project
    shutil.rmtree(full.impl_wt)
    report = destroy_full(full)
    assert str(full.impl_wt) in report["worktrees_removed"]
    assert not (full.paths.gcd / "worktrees" / IMPL).exists()


def test_user_worktree_under_root_kept(full_project):
    full = full_project
    mine = full.paths.worktree_root / "mine"
    git(full.repo, "worktree", "add", "-q", "--detach", str(mine))
    report = destroy_full(full)
    assert mine.is_dir() and full.paths.worktree_root.is_dir()
    assert any(str(mine) in text for text in report["kept"])


def test_foreign_hook_kept(full_project):
    full = full_project
    hook = full.paths.gcd / "hooks" / "pre-push"
    hook.write_text(hook.read_text() + "# mine\n")
    report = destroy_full(full)
    assert hook.exists() and report["hook"] == "foreign, kept"


# --- Board left alone ---------------------------------------------------------------------------------------

def test_other_clone_local_only(full_project):
    full = full_project
    board = full.fake.state["boards"][full.cfg.board_id]
    board["desc"] = write_registry_block(DESC, {"registry-id": "other0000000000"})
    desc = board["desc"]
    script = Script(destroy.LOCAL_PHRASE)
    report = run(full.repo, script)
    assert destroy.LOCAL_PHRASE in script.prompts[0]
    assert report["board"] is None and report["board_skipped"] == "another clone"
    assert report["manual_board_cleanup"] is None
    assert not writes(full.fake) and board["desc"] == desc
    assert not (full.paths.kankan_dir / "config.json").exists() and not full.impl_wt.exists()
    assert "another clone" in destroy.report_text(report)


def test_unreadable_manual_note(full_project):
    full = full_project
    full.fake.inject("GET", f"/1/boards/{full.cfg.board_id}$", "404", times=100)
    said = []
    report = run(full.repo, Script(destroy.LOCAL_PHRASE), said=said)
    assert report["board"] is None and report["board_skipped"] == "unreadable: 404"
    assert report["manual_board_cleanup"] == "unreadable: 404"
    text = destroy.report_text(report)
    assert "by hand" in text and "kankan-registry" in text and "by hand" in "\n".join(said)
    for manual in (text, "\n".join(said)):
        assert "unprefixed Claude or Codex implementer labels of earlier versions" in manual
        assert "`claude-opus55-medium`" in manual and "agent types without a prefix" not in manual
    assert not writes(full.fake) and not (full.paths.kankan_dir / "config.json").exists()


def test_transient_board_read_changes_nothing(full_project, virtual_time):
    full = full_project
    full.fake.inject("GET", f"/1/boards/{full.cfg.board_id}$", "timeout", times=100)
    before = disk(full.paths)
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == []
    assert disk(full.paths) == before


def test_full_page_of_archived_cards_asks_and_writes_nothing(full_project, monkeypatch):
    full = full_project
    original = TrelloClient.closed_cards
    monkeypatch.setattr(TrelloClient, "closed_cards", lambda self, board_id, limit=1000: original(self, board_id, limit=1))
    lst = full.fake.add_list(full.cfg.board_id, "Archive")
    full.fake.add_card(lst["id"], "old")["closed"] = True
    before = disk(full.paths)
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script)
    assert caught.value.status == Status.NEEDS_ACTION
    assert caught.value.message == trello_messages.TOO_MANY_ARCHIVED_CARDS.format(limit=1)
    assert script.prompts == [] and not writes(full.fake)
    assert disk(full.paths) == before


def test_no_configuration_local_only(git_repo):
    paths = Paths.discover(git_repo)
    paths.kankan_dir.mkdir()
    (paths.kankan_dir / "stopped.json").write_text("{}")
    git(git_repo, "update-ref", "refs/agent-seats/claude-1", git(git_repo, "rev-parse", "HEAD"))
    script = Script(destroy.LOCAL_PHRASE)
    report = run(git_repo, script)
    assert report["board"] is None and report["board_skipped"] == "no configuration"
    assert report["next"] == "kankan init <board-url>"
    assert git(git_repo, "for-each-ref", "refs/agent-seats") == ""
    assert not (paths.kankan_dir / "stopped.json").exists() and not (paths.kankan_dir / "log.jsonl").exists()
    assert run(git_repo) == {"nothing_to_destroy": True}
    assert destroy.report_text({"nothing_to_destroy": True}).startswith("nothing to destroy")


# --- Report -------------------------------------------------------------------------------------------------

def test_integration_branch_report(full_project):
    full = full_project
    report = destroy_full(full)
    integration = report["integration_branch"]
    assert integration["name"] == "kankan-agents" and integration["local"] and integration["origin"] is False
    assert not integration["is_user_branch"]
    assert integration["commands"] == ["git branch -m kankan-agents kankan-agents-old"]
    text = destroy.report_text(report)
    assert "The integration branch `kankan-agents` is kept (local)" in text
    assert "The next `kankan init` will reuse it" in text
    assert "kankan-agents-2" in text and "git branch -m kankan-agents kankan-agents-old" in text


def test_integration_branch_is_user_branch(git_repo, fake_trello, monkeypatch):
    import json
    project = bind_project(git_repo, fake_trello, monkeypatch)
    path = project.paths.kankan_dir / "config.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "integration_branch": "main"}))
    report = run(project.paths.repo, Script(f"destroy {project.fake_board['name']}"))
    integration = report["integration_branch"]
    assert integration["name"] == "main" and integration["is_user_branch"] and integration["commands"] == []
    text = destroy.report_text(report)
    assert "git branch -m" not in text and "git push" not in text and "main-2" not in text
    assert "proposes `kankan-agents`" in text


def test_progress_every_25_cards(full_project):
    full = full_project
    for index in range(30):
        full.fake.add_card(full.cfg.lists["analysis"], f"c{index}")
    said = []
    run(full.repo, Script(board_phrase()), said=said)
    assert any("25 of" in text for text in said)


# --- Start again --------------------------------------------------------------------------------------------

def test_destroy_then_init(full_project):
    full = full_project
    cfg = full.cfg
    destroy_full(full)
    from kankan import init
    new, _ = init.init(full.repo, full.board["url"], prompt=answers(), say=lambda text: None, interactive=True)
    assert new.lists == cfg.lists and new.labels == cfg.labels  # the kept lists and labels adopted by name
    names = [c["name"] for c in full.fake.state["cards"].values()
             if c["idList"] == new.lists["kankan"] and not c["closed"]]
    assert sorted(names) == ["Alerts", "Global Commands", "Instructions"]
    assert (full.paths.kankan_dir / "config.json").exists()
    assert new.registry_id != cfg.registry_id


def test_destroy_then_init_keeps_the_branch_but_refuses_its_label(full_project, monkeypatch):
    from kankan import dispatcher, init
    from kankan.project import Project
    from kankan.refstore import card_ref, integration_ref
    from tests.destroy_helpers import OWNED
    from tests.helpers import comments_with

    full = full_project
    tip = git(full.repo, "rev-parse", OWNED)
    assert full.project.refs.read(integration_ref(OWNED)) is not None
    destroy_full(full)
    assert git(full.repo, "rev-parse", OWNED) == tip
    assert full.owned_label in full.fake.state["labels"]
    assert full.project.refs.read(integration_ref(OWNED)) is None

    init.init(full.repo, full.board["url"], prompt=answers(), say=lambda text: None, interactive=True)
    project = Project.open(full.repo)
    card = full.fake.add_card(project.cfg.lists["analysis"], "Use the old branch")
    full.fake.user_label(card["id"], full.owned_label)
    dispatcher.cycle(project, start=lambda project, name: pytest.fail(f"Started {name} for an ineligible card"))
    assert full.fake.card_list(card["id"]) == project.cfg.lists["analysis"]
    assert project.cfg.labels["error"] in full.fake.state["cards"][card["id"]]["idLabels"]
    assert comments_with(full.fake, card["id"], OWNED)
    assert project.refs.read(card_ref(card["id"])) is None
    assert git(full.repo, "rev-parse", OWNED) == tip


def test_unreachable_only_offers_branch(full_project):
    full = full_project
    git(full.impl_wt, "commit", "-q", "--allow-empty", "-m", "lonely")
    said = []
    script = Script(None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    text = "\n".join(said)
    assert destroy.DISCARD_PHRASE in script.prompts[0] and "lonely" in text
    wt = shlex.quote(str(full.impl_wt))
    assert f"git -C {wt} branch <name>" in text and "switch -c" not in text
    assert f"git -C {wt} log --oneline HEAD --not --branches --remotes --tags" in text


def test_missing_worktree_at_risk(full_project):
    full = full_project
    git(full.impl_wt, "commit", "-q", "--allow-empty", "-m", "lonely")
    tip = git(full.impl_wt, "rev-parse", "--short=7", "HEAD")
    shutil.rmtree(full.impl_wt)
    said = []
    assert run(full.repo, Script(None), said=said) == {"cancelled": True}
    text = "\n".join(said)
    assert f"git -C {shlex.quote(str(full.repo))} branch <name> {tip}" in text
    assert f"git -C {shlex.quote(str(full.impl_wt))}" not in text
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert str(full.impl_wt) in report["worktrees_removed"]
    assert not (full.paths.gcd / "worktrees" / IMPL).exists()


def test_exclude_rewrite_keeps_other_bytes(tmp_path):
    (tmp_path / "info").mkdir()
    path = tmp_path / "info" / "exclude"
    path.write_bytes(b"# git ls-files\r\n/.kankan/\n# kankan\r\n/.kankan/\r\nbin\xff\n# kankan\n")
    os.chmod(path, 0o640)
    assert destroy._remove_exclude(path)
    assert path.read_bytes() == b"# git ls-files\r\n/.kankan/\nbin\xff\n# kankan\n"
    assert (os.stat(path).st_mode & 0o777) == 0o640
    assert not destroy._remove_exclude(path)
    assert sorted(p.name for p in path.parent.iterdir()) == ["exclude"]


def test_user_kankan_exclude_line_kept(full_project):
    full = full_project
    exclude = full.paths.gcd / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "/.kankan/\n")
    destroy_full(full)
    lines = exclude.read_text().splitlines()
    assert "/.kankan/" in lines and "# kankan" not in lines


def test_rebase_in_progress_needs_discard(full_project):
    full = full_project
    wt = full.impl_wt
    git(wt, "switch", "-q", "-c", "topic")
    (wt / "README.md").write_text("topic\n")
    git(wt, "commit", "-qam", "topic change")
    (full.repo / "README.md").write_text("main\n")
    git(full.repo, "commit", "-qam", "main change")
    assert subprocess.run(["git", "-C", str(wt), "rebase", "main"], capture_output=True).returncode != 0
    said = []
    script = Script(None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    assert destroy.DISCARD_PHRASE in script.prompts[0]
    assert f"git -C {shlex.quote(str(wt))} rebase --abort" in "\n".join(said) and not writes(full.fake)
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert not wt.exists() and report["state_removed"]


def test_renamed_backlog_reported(full_project):
    full = full_project
    full.fake.state["lists"][full.cfg.lists["analysis"]]["name"] = "Todo"
    report = destroy_full(full)
    assert {"id": full.cfg.lists["analysis"], "name": "Todo"} in report["kept_lists"]
    text = destroy.report_text(report)
    assert "the list Todo" in text and "rename it back to kk: Analysis" in text


def test_bare_list_names_are_not_reported_renamed(full_project):
    """A board set up before the list prefix keeps its bare names, which the next `init` adopts as they are."""
    full = full_project
    for key, list_id in full.cfg.lists.items():
        full.fake.state["lists"][list_id]["name"] = LIST_NAMES[key]
    text = destroy.report_text(destroy_full(full))
    assert "rename it back" not in text


def test_partial_text_lists_board_items_without_cards(full_project, monkeypatch, virtual_time):
    full = full_project
    full.fake.inject("DELETE", f"/1/labels/{full.resume}$", "500", times=10)
    with pytest.raises(KankanError):
        run(full.repo, Script(board_phrase()))  # every card deleted, stops at the Resume label
    full.fake.faults.clear()

    def broken(ctx, target, **kwargs):
        raise KankanError(Status.NEEDS_ACTION, "simulated")
    monkeypatch.setattr(destroy, "_remove_worktree", broken)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))  # no card left: deletes the label, removes the block, then stops
    assert caught.value.data["board"]["cards_deleted"] == {}
    done = caught.value.message.split(messages.DESTROY_PARTIAL_DONE)[1].split(messages.DESTROY_PARTIAL_LEFT)[0]
    assert "Board https://trello.com/b/" in done and RESUME in done


# --- Fix round 1 --------------------------------------------------------------------------------------------

def test_log_symlink_refused_before_questions(full_project):
    full = full_project
    target = Path.home() / ".config" / "kankan" / "agents.json"
    before = target.read_bytes()
    log = full.paths.kankan_dir / "log.jsonl"
    if os.path.lexists(log):
        log.unlink()
    log.symlink_to(target)
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == []
    assert str(log) in caught.value.message
    assert target.read_bytes() == before and not writes(full.fake)


def test_log_symlink_created_during_question_refused(full_project):
    full = full_project
    target = Path.home() / ".config" / "kankan" / "agents.json"
    before = target.read_bytes()
    log = full.paths.kankan_dir / "log.jsonl"

    def plant():
        if os.path.lexists(log):
            log.unlink()
        log.symlink_to(target)
        return board_phrase()
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(plant))
    assert caught.value.status == Status.NEEDS_ACTION
    assert target.read_bytes() == before and not writes(full.fake)
    assert (full.paths.kankan_dir / "config.json").exists()


def test_auditlog_no_follow(tmp_path):
    from kankan import auditlog
    paths = Paths.discover
    kdir = tmp_path / "kankan"
    kdir.mkdir()
    target = tmp_path / "sentinel"
    target.write_bytes(b"keep")
    (kdir / "log.jsonl").symlink_to(target)

    class P:
        kankan_dir = kdir
    with pytest.raises(OSError):
        auditlog.append(P, "destroy", follow=False)
    assert target.read_bytes() == b"keep"
    os.unlink(kdir / "log.jsonl")
    os.mkfifo(kdir / "log.jsonl")
    with pytest.raises(OSError):
        auditlog.append(P, "destroy", follow=False)  # never blocks on a FIFO
    os.unlink(kdir / "log.jsonl")
    auditlog.append(P, "destroy", follow=False, n=1)
    assert b'"destroy"' in (kdir / "log.jsonl").read_bytes()
    del paths


def wrap_board_step(monkeypatch, before):
    original = destroy._board_step

    def wrapped(*args, **kwargs):
        before()
        return original(*args, **kwargs)
    monkeypatch.setattr(destroy, "_board_step", wrapped)


def test_file_created_during_board_step_stops(full_project, monkeypatch):
    full = full_project
    late = full.impl_wt / "late.txt"
    wrap_board_step(monkeypatch, lambda: late.write_text("late work"))
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and str(full.impl_wt) in err.message
    assert late.read_text() == "late work" and (full.paths.kankan_dir / "config.json").exists()
    assert err.data["board"]["registry_removed"] and str(full.impl_wt) not in err.data["worktrees_removed"]
    assert git(full.repo, "for-each-ref", "refs/agent-cards") != ""


def test_git_refuses_dirty_clean_target(full_project, monkeypatch):
    """The backstop: without the discard phrase for it, a target is removed without --force."""
    full = full_project
    late = full.impl_wt / "late.txt"
    wrap_board_step(monkeypatch, lambda: late.write_text("late work"))
    monkeypatch.setattr(destroy, "_reinspect", lambda ctx, target: target)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert caught.value.status == Status.NEEDS_ACTION and str(full.impl_wt) in caught.value.message
    assert late.read_text() == "late work" and (full.paths.kankan_dir / "config.json").exists()


def test_discarded_target_forced(full_project, monkeypatch):
    full = full_project
    (full.impl_wt / "new.txt").write_text("work")
    wrap_board_step(monkeypatch, lambda: (full.impl_wt / "later.txt").write_text("x"))
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert not full.impl_wt.exists() and report["state_removed"]


def test_new_card_during_question_stops(full_project):
    full = full_project

    def add():
        full.fake.add_card(full.cfg.lists["analysis"], "new card")
        return board_phrase()
    err = assert_needs_action_nothing_deleted(full, Script(add), messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not writes(full.fake) and err.data["board"]["cards_deleted"] == {}


def test_new_agent_type_label_during_question_stops(full_project):
    """Phase labels F§5: an agent type label that appears after the inventory stops the run with nothing changed."""
    full = full_project

    def add():
        full.fake.add_label(full.cfg.board_id, "review: claude-opus56-low")
        return board_phrase()
    assert_needs_action_nothing_deleted(full, Script(add), messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not writes(full.fake)


def test_card_moved_between_target_lists_stops(full_project):
    full = full_project
    card = next(c for c in full.fake.state["cards"].values() if c["idList"] == full.cfg.lists["analysis"])["id"]

    def move():
        full.fake.user_move(card, full.cfg.lists["done"])
        return board_phrase()
    assert_needs_action_nothing_deleted(full, Script(move), messages.DESTROY_BOARD_CHANGED_AFTER)
    assert not writes(full.fake)


def test_report_uses_fresh_inventory(full_project):
    full = full_project

    def change():
        full.fake.user_label(full.ideas_card, full.resume)
        full.fake.state["lists"][full.cfg.lists["done"]]["name"] = "Finished"
        return board_phrase()
    report = run(full.repo, Script(change))
    assert full.resume in full.fake.state["labels"] and report["board"]["labels_deleted"] == []
    text = destroy.report_text(report)
    assert f"the label {RESUME}" in text and "the list Finished" in text
    assert "Finished" in report["board"]["cards_deleted"] and "Done" not in report["board"]["cards_deleted"]


def test_update_ref_oserror_stops(full_project, monkeypatch):
    full = full_project
    real = destroy.gitutil.run

    def failing(repo, args, **kwargs):
        if args[:1] == ["update-ref"]:
            raise PermissionError(13, "Permission denied")
        return real(repo, args, **kwargs)
    monkeypatch.setattr(destroy.gitutil, "run", failing)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and "Permission denied" in err.message
    assert len(err.data["worktrees_removed"]) == 4 and err.data["refs_deleted"] == 0
    assert (full.paths.kankan_dir / "config.json").exists()


def test_root_removal_oserror_stops(full_project, monkeypatch):
    full = full_project
    real = os.rmdir
    root = str(full.paths.worktree_root)

    def denied(path, *args, **kwargs):
        if str(path) == root:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(destroy.os, "rmdir", denied)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and "Permission denied" in err.message and root in err.message
    assert len(err.data["worktrees_removed"]) == 4
    assert (full.paths.kankan_dir / "config.json").exists()


def test_invalid_short_link_falls_back_to_config(full_project):
    full = full_project
    full.fake.state["boards"][full.cfg.board_id]["shortLink"] = f"{full.cfg.board_short}/{SLUG}"
    said = []
    report = run(full.repo, Script(board_phrase()), said=said)
    assert all(SLUG not in text for text in said) and SLUG not in repr(report)
    assert report["board"]["url"] == f"https://trello.com/b/{full.cfg.board_short}"


def test_invalid_short_link_everywhere_needs_action(full_project):
    from kankan.config import load_config, save_config
    full = full_project
    full.fake.state["boards"][full.cfg.board_id]["shortLink"] = f"x/{SLUG}"
    cfg = load_config(full.paths)
    cfg.board_short = f"y/{SLUG}"
    save_config(full.paths, cfg)
    said = []
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script, said=said)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == [] and said == []
    assert SLUG not in caught.value.message


def test_empty_plan_validates_confirm(git_repo):
    for confirm in (["anything"], [destroy.LOCAL_PHRASE], [destroy.LOCAL_PHRASE, destroy.LOCAL_PHRASE]):
        with pytest.raises(KankanError) as caught:
            run(git_repo, confirm=confirm)
        assert caught.value.status == Status.USAGE_ERROR
    assert run(git_repo) == {"nothing_to_destroy": True}


def test_named_locks_kept_with_inodes(full_project):
    full = full_project
    kdir = full.paths.kankan_dir
    names = ["project.lock", "up.lock", "seats/claude-1.lock", "seats/claude-1.state.lock",
             "seats/claude-1.block.lock", f"attachment-locks/{SHORT}.lock", "qa/conv1/op.lock",
             "conversations/abcd1234/lock", f"instances/{IMPL}.lock", f"instances/{IMPL}.state.lock", "dispatcher.lock"]
    for name in names:
        (kdir / name).parent.mkdir(parents=True, exist_ok=True)
        (kdir / name).touch()
    (kdir / "conversations" / "abcd1234" / "turn.json").write_text("{}")
    names += sorted({p.name for p in kdir.glob("*.lock")} - set(names))  # those init itself created
    before = {name: os.stat(kdir / name).st_ino for name in names}
    destroy_full(full)
    assert {name: os.stat(kdir / name).st_ino for name in names if (kdir / name).exists()} == before
    assert not (kdir / "conversations" / "abcd1234" / "turn.json").exists()
    assert sorted(str(p.relative_to(kdir)) for p in kdir.rglob("*") if p.is_file()) == sorted(names)


# --- Fix round 2 --------------------------------------------------------------------------------------------

def test_root_removal_failure_left_names_root(full_project, monkeypatch):
    full = full_project
    real = os.rmdir
    root = str(full.paths.worktree_root)

    def denied(path, *args, **kwargs):
        if str(path) == root:
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)
    monkeypatch.setattr(destroy.os, "rmdir", denied)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    assert any(root in item for item in caught.value.data["left"])


@pytest.mark.parametrize("where", ["trello", "config"])
def test_short_link_with_trailing_newline_rejected(full_project, where):
    from kankan.config import load_config, save_config
    full = full_project
    bad = full.cfg.board_short + "\n"
    if where == "trello":
        full.fake.state["boards"][full.cfg.board_id]["shortLink"] = bad
        said = []
        report = run(full.repo, Script(board_phrase()), said=said)
        assert report["board"]["url"] == f"https://trello.com/b/{full.cfg.board_short}"
        lines = [line for text in said for line in text.split("\n")]
        assert f"Board https://trello.com/b/{full.cfg.board_short}" in lines
        assert "" not in lines[:3]  # no line break carried by the short link
    else:
        full.fake.state["boards"][full.cfg.board_id]["shortLink"] = "x/" + SLUG
        cfg = load_config(full.paths)
        cfg.board_short = bad
        save_config(full.paths, cfg)
        with pytest.raises(KankanError) as caught:
            run(full.repo, Script())
        assert caught.value.status == Status.NEEDS_ACTION
    assert not destroy._valid_short(bad) and destroy._url(bad) == "<board-url>"


def test_reinspection_launch_failure_keeps_partial_report(full_project, monkeypatch):
    full = full_project
    real = destroy.gitutil.run_bytes

    def failing(repo, args, **kwargs):
        if args[:1] == ["symbolic-ref"]:
            raise OSError(24, "Too many open files")
        return real(repo, args, **kwargs)
    monkeypatch.setattr(destroy.gitutil, "run_bytes", failing)
    with pytest.raises(KankanError) as caught:
        run(full.repo, Script(board_phrase()))
    err = caught.value
    assert err.status == Status.NEEDS_ACTION and "Too many open files" in err.message
    assert err.data["board"]["registry_removed"] and sum(err.data["board"]["cards_deleted"].values()) > 0
    assert any("worktrees to remove" in item for item in err.data["left"])
    assert (full.paths.kankan_dir / "config.json").exists()


def add_submodule(full, tmp_path):
    sub = tmp_path / "subrepo"
    sub.mkdir()
    git(sub, "init", "-q", "-b", "main")
    (sub / "f").write_text("x")
    git(sub, "add", "f")
    git(sub, "commit", "-qm", "sub")
    wt = full.impl_wt
    git(wt, "switch", "-q", "-c", "with-sub")
    git(wt, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "vendor/sub")
    git(wt, "commit", "-qm", "add submodule")
    assert git(wt, "status", "--porcelain") == ""


def test_submodule_worktree_needs_discard(full_project, tmp_path):
    full = full_project
    add_submodule(full, tmp_path)
    ctx = destroy.Ctx.open(full.repo)
    plan = destroy.local_plan(ctx, destroy.known_seats(ctx))
    target = next(t for t in plan.worktrees if t.path == full.impl_wt)
    assert target.submodules == ["vendor/sub"] and target.at_risk
    said = []
    script = Script(None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    text = "\n".join(said)
    assert destroy.DISCARD_PHRASE in script.prompts[0] and "vendor/sub" in text
    assert f"git -C {shlex.quote(str(full.impl_wt))} submodule status" in text
    assert not writes(full.fake) and full.impl_wt.exists()
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert not full.impl_wt.exists() and report["state_removed"]


def test_log_hard_link_refused(full_project):
    full = full_project
    target = Path.home() / ".config" / "kankan" / "agents.json"
    before = target.read_bytes()
    log = full.paths.kankan_dir / "log.jsonl"
    if os.path.lexists(log):
        log.unlink()
    os.link(target, log)
    script = Script()
    with pytest.raises(KankanError) as caught:
        run(full.repo, script)
    assert caught.value.status == Status.NEEDS_ACTION and script.prompts == []
    assert target.read_bytes() == before and not writes(full.fake)


def test_auditlog_no_follow_refuses_hard_link(tmp_path):
    from kankan import auditlog
    kdir = tmp_path / "kankan"
    kdir.mkdir()
    target = tmp_path / "sentinel"
    target.write_bytes(b"keep")
    os.link(target, kdir / "log.jsonl")

    class P:
        kankan_dir = kdir
    with pytest.raises(OSError):
        auditlog.append(P, "destroy", follow=False)
    assert target.read_bytes() == b"keep"


# --- Fix round 3 --------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", [SHORT + "\n", "not-a-short-link"])
def test_block_snapshot_with_invalid_name_needs_discard(full_project, name):
    full = full_project
    work = full.paths.kankan_dir / "blocks" / name / "files" / "work.txt"
    work.parent.mkdir(parents=True)
    work.write_text("only copy")
    said = []
    script = Script(None)
    assert run(full.repo, script, said=said) == {"cancelled": True}
    assert destroy.DISCARD_PHRASE in script.prompts[0]
    assert repr(name) in "\n".join(said) and "work.txt" in "\n".join(said)
    assert work.read_text() == "only copy" and not writes(full.fake)
    with pytest.raises(KankanError) as caught:
        run(full.repo, confirm=[board_phrase()])  # no TTY: the discard phrase is missing
    assert caught.value.status == Status.USAGE_ERROR and work.read_text() == "only copy" and not writes(full.fake)
    report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
    assert report["state_removed"] and not work.exists()


# --- Fix round 4 --------------------------------------------------------------------------------------------

def test_block_snapshot_files_link_needs_discard_and_is_not_followed(full_project, tmp_path):
    full = full_project
    outside = tmp_path / "outside"
    (outside / "locked").mkdir(parents=True)
    (outside / "locked" / "l.txt").write_text("l")
    (outside / "keep.txt").write_text("k")
    os.chmod(outside / "locked", 0)
    try:
        snap = full.paths.kankan_dir / "instances" / f"{IMPL}.block"
        snap.mkdir(parents=True)
        os.symlink(outside, snap / "files")
        said = []
        script = Script(None)
        assert run(full.repo, script, said=said) == {"cancelled": True}
        assert destroy.DISCARD_PHRASE in script.prompts[0]
        text = "\n".join(said)
        assert str(snap) in text and messages.DESTROY_RISK_BLOCK_FILES_LINK in text and "keep.txt" not in text
        assert not writes(full.fake)
        report = run(full.repo, Script(destroy.DISCARD_PHRASE, board_phrase()))
        assert report["state_removed"] and not os.path.lexists(snap / "files")
        assert (outside / "keep.txt").read_text() == "k"
    finally:
        os.chmod(outside / "locked", 0o700)
    assert (outside / "locked" / "l.txt").read_text() == "l"


# --- The release folder (release F§10) -----------------------------------------------------------------------

def release_folder(full):
    """The folder of ``kankan release`` with files changed by its suite, and the files of its state."""
    project = Project.open(full.repo)
    path = release.folder(project, git(full.repo, "rev-parse", "main"))
    (path / "README.md").write_text("changed by the suite\n")
    (path / "new.txt").write_text("left behind\n")
    state = project.paths.kankan_dir / "release"
    state.mkdir(exist_ok=True)
    for name in ("lock", "state.json", "output.log"):
        (state / name).write_text("{}")
    return path, state


def test_release_folder_removed_without_a_question(full_project):
    full = full_project
    path, state = release_folder(full)
    report = destroy_full(full)  # one question only: the main phrase
    assert str(path) in report["worktrees_removed"]
    assert not path.exists()
    assert str(path) not in git(full.repo, "worktree", "list", "--porcelain")
    assert sorted(p.name for p in state.iterdir()) == ["lock"]


def test_release_folder_missing_is_unregistered(full_project):
    full = full_project
    path, _ = release_folder(full)
    shutil.rmtree(path)
    report = destroy_full(full)
    assert str(path) in report["worktrees_removed"]
    assert str(path) not in git(full.repo, "worktree", "list", "--porcelain")


def test_release_folder_marker_lost_during_questions_stops(full_project):
    full = full_project
    path, _ = release_folder(full)
    admin = Path(git(path, "rev-parse", "--absolute-git-dir"))

    def ask(prompt):
        (admin / release.MARKER).unlink()
        return board_phrase()

    with pytest.raises(KankanError) as caught:
        run(full.repo, ask)
    assert caught.value.status == Status.NEEDS_ACTION
    assert path.exists()


def test_running_release_is_refused(full_project):
    full = full_project
    path, state = release_folder(full)
    before = writes(full.fake)
    with open(state / "lock", "w") as held:
        fcntl.flock(held, fcntl.LOCK_EX)
        with pytest.raises(KankanError) as caught:
            run(full.repo, confirm=[board_phrase()])
    assert caught.value.status == Status.NEEDS_ACTION
    assert "`kankan release`" in caught.value.message
    assert path.exists() and writes(full.fake) == before

