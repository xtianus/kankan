"""Returning a previously started card to Normalization."""

import pytest

from kankan import checklists, dispatcher, messages, normalization_controller, normalization_reset, notify
from kankan.boardreader import LIVE
from tests.helpers import bind_project


@pytest.fixture
def forbid_mentions(monkeypatch):
    def unexpected_mention(*args):
        pytest.fail("normalization reset must not request mentions")

    monkeypatch.setattr(notify, "mention", unexpected_mention)


def prepare(git_repo, fake, monkeypatch):
    project = bind_project(git_repo, fake, monkeypatch)
    card = fake.add_card(project.cfg.lists["normalization"], "Returning task")
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, card["id"], project.cfg.board_id, card["shortLink"])
    ])
    actor = dispatcher.occupy_lease(project)
    return project, card, actor


def step(project, actor):
    normalization_controller.run(project, actor, project.board.snapshot(LIVE))


def offer(project, actor, card_id):
    for _ in range(8):
        step(project, actor)
        current = normalization_reset.read(project.refs, card_id)
        if current and current[0].operation and current[0].operation.stage == "offered":
            return current[0].operation
    raise AssertionError("reset offer did not settle")


def test_unhold_preserves_comments_and_ticks(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    project.trello.add_comment(card_id, "Keep this", "reset-preserve-test")
    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    item = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    assert item is not None
    fake.user_tick_check_item(card_id, item.id)
    fake.user_tick_check_item(card_id, operation.data["item_id"])
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    assert checklists.find_by_id(live, operation.data["item_id"]) is None
    preserved = checklists.find_by_id(live, item.id)
    assert preserved is not None and preserved[1].state == "complete"
    assert any(comment.text.startswith("Keep this") for comment in project.board.live_comment_inventory(card_id))


def test_authorized_reset_restores_defaults_and_removes_comments(git_repo, fake_trello, monkeypatch, forbid_mentions):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    project.trello.add_comment(card_id, "Old comment", "reset-cleanup-test")
    operation = offer(project, actor, card_id)
    offers = [c.text for c in project.board.live_comment_inventory(card_id)
              if c.text.startswith(messages.NORMALIZATION_RESET_OFFER)]
    assert len(offers) == 1 and "@" not in offers[0]
    live = project.board.card(card_id, LIVE)
    assert live is not None
    item = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    assert item is not None
    fake.user_tick_check_item(card_id, item.id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    for _ in range(8):
        step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "settled"
    live = project.board.card(card_id, LIVE)
    assert live is not None
    restored = checklists.find_by_id(live, item.id)
    assert restored is not None and restored[1].state == "incomplete"
    assert checklists.find_by_id(live, operation.data["item_id"]) is None
    comments = project.board.live_comment_inventory(card_id)
    assert len(comments) == 1 and comments[0].text.startswith(messages.NORMALIZED)
    assert "@" not in comments[0].text


def test_preserved_merge_request_marker_does_not_restore_merge_routing(git_repo, fake_trello, monkeypatch):
    from kankan import normalize, workflow

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    marker = "kankan-merge-request: feature 0123456789abcdef kankan-agents request"
    fake.state["cards"][card_id]["desc"] = marker
    offer(project, actor, card_id)
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.desc == marker
    snapshot = project.board.snapshot(LIVE)
    assert workflow.Context(project, snapshot, {}).kind(live, None) == "task"
    assert normalize.route_normalized(project, actor, card_id) == "analysis"


def test_cleanup_resumes_after_manual_departure(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    operation = offer(project, actor, card_id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    fake.user_move(card_id, project.cfg.lists["impl"])
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    for _ in range(6):
        step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.list_id == project.cfg.lists["normalization"]
    assert project.cfg.labels["hold"] in live.label_ids


def test_new_card_does_not_get_a_reset_offer(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["normalization"], "New card")
    actor = dispatcher.occupy_lease(project)
    step(project, actor)
    assert normalization_reset.read(project.refs, card["id"]) is None


def test_git_reset_refuses_a_tip_changed_after_inventory(git_repo, fake_trello, monkeypatch):
    import pytest
    from kankan import gitutil, normalization_git
    from kankan.errors import KankanError

    project = bind_project(git_repo, fake_trello, monkeypatch)
    short = "abcdefgh"
    ref = f"refs/heads/26kankan-{short}"
    gitutil.run(git_repo, ["update-ref", ref, "HEAD"])
    inventory = normalization_git.inventory(project, short)
    gitutil.run(git_repo, ["commit", "--allow-empty", "-m", "New tip"])
    gitutil.run(git_repo, ["update-ref", ref, "HEAD"])
    with pytest.raises(KankanError, match="changed after reset authorization"):
        normalization_git.delete_inventory(project, short, inventory)
    assert gitutil.rev(git_repo, ref) == gitutil.rev(git_repo, "HEAD")


def test_reset_fences_held_record_and_preserves_dirty_checkout(git_repo, fake_trello, monkeypatch):
    from kankan import cards, gitutil, worktrees
    from kankan.refstore import card_ref

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    holder = "impl-codex-1"
    branch = f"26kankan-{short}"
    checkout = project.paths.worktree_root / holder
    checkout.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(git_repo, ["worktree", "add", "-b", branch, str(checkout)])
    tip = gitutil.rev(git_repo, f"refs/heads/{branch}")
    (checkout / "unfinished.txt").write_text("unfinished", encoding="utf-8")
    old = cards.Record(card=card_id, short=short, stage="impl", holder=holder, held="active", assignment="old",
                       session="old", branch=branch, plan={"path": "old-plan.md"})
    project.refs.create(card_ref(card_id), project.refs.write_blob(old.to_dict()))
    operation = offer(project, actor, card_id)
    assert project.refs.read(card_ref(card_id)) is None
    recovered = project.paths.worktree_root / "normalization-recovery" / f"{short}-{operation.operation_id}"
    assert (recovered / "unfinished.txt").read_text(encoding="utf-8") == "unfinished"
    assert worktrees.detached(recovered)
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") == tip


def test_unknown_remote_card_branch_stops_inventory(git_repo, fake_trello, monkeypatch, tmp_path):
    import pytest
    from kankan import gitutil, normalization_git
    from kankan.errors import KankanError

    project = bind_project(git_repo, fake_trello, monkeypatch)
    remote = tmp_path / "remote.git"
    gitutil.run(git_repo, ["init", "--bare", str(remote)])
    gitutil.run(git_repo, ["remote", "add", "origin", str(remote)])
    gitutil.run(git_repo, ["push", "origin", "HEAD:refs/heads/26kankan-abcdefgh"])
    with pytest.raises(KankanError, match="unverified card branches on origin"):
        normalization_git.inventory(project, "abcdefgh")


def test_lost_stay_file_keeps_settled_reset_epoch(git_repo, fake_trello, monkeypatch):
    from kankan import normalize

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    offer(project, actor, card_id)
    fake_trello.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    entries = normalize.load(project.paths)
    stay = entries[card_id]["stay"]
    (project.paths.kankan_dir / normalize.FILE).unlink()
    fake_trello.user_label(card_id, project.cfg.labels["hold"])
    normalizer = normalize.Normalizer(project, actor, project.board.snapshot(LIVE), {}, {})
    normalizer.run()
    assert normalize.load(project.paths)[card_id]["stay"] == stay


def test_preserve_offer_names_removed_integration_label(git_repo, fake_trello, monkeypatch, forbid_mentions):
    from kankan import cards, gitutil
    from kankan.refstore import card_ref

    project, card, actor = prepare(git_repo, fake_trello, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    branch = f"26kankan-{short}"
    gitutil.run(git_repo, ["branch", branch])
    gitutil.run(git_repo, ["branch", "non-default"])
    label = project.trello.create_label(project.cfg.board_id, "integration:non-default", "blue")
    fake_trello.user_label(card_id, label.id)
    previous = cards.Record(card=card_id, short=short, stage="impl", branch=branch,
                            integration_branch="non-default", label_snapshot=["integration:non-default"])
    project.refs.create(card_ref(card_id), project.refs.write_blob(previous.to_dict()))
    offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None and label.id not in live.label_ids
    offers = [comment.text for comment in project.board.live_comment_inventory(card_id)
              if "restore the removed label" in comment.text and "integration:non-default" in comment.text]
    assert len(offers) == 1 and "@" not in offers[0]
    fake_trello.user_label(card_id, label.id)
    fake_trello.user_label(card_id, project.cfg.labels["hold"], add=False)
    step(project, actor)
    step(project, actor)
    assert normalization_reset.previous_branch(project.refs, card_id)["integration_branch"] == "non-default"
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") is not None


def test_legacy_return_from_done_with_missing_history_stays_held(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["done"], "Legacy card")
    card_id = card["id"]
    fake_trello.user_move(card_id, project.cfg.lists["normalization"])
    actor = dispatcher.occupy_lease(project)
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.data["history_unknown"]
    live = project.board.card(card_id, LIVE)
    assert live is not None and project.cfg.labels["hold"] in live.label_ids
    assert checklists.find(live, checklists.USER_COMMANDS, checklists.RESET_CARD) is None


def test_reset_merge_request_uses_task_defaults_and_routing(git_repo, fake_trello, monkeypatch):
    from kankan import normalize

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    marker = "kankan-merge-request: feature 0123456789abcdef kankan-agents request"
    fake.state["cards"][card_id]["desc"] = marker
    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    skips = [checklists.find(live, checklists.WORKFLOW, name)
             for name in ("skip analysis phase", "skip review phase")]
    for item in skips:
        assert item is not None
        fake.user_tick_check_item(card_id, item.id)
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=member["id"])
    for _ in range(8):
        step(project, actor)
    live = project.board.card(card_id, LIVE)
    assert live is not None and live.desc == marker
    for name in ("skip analysis phase", "skip review phase"):
        item = checklists.find(live, checklists.WORKFLOW, name)
        assert item is not None and item.state == "incomplete"
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    assert normalize.route_normalized(project, actor, card_id) == "analysis"


class _Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def _add_reset_member(project, fake):
    member = fake.add_member("reset-user")
    fake.add_board_member(project.cfg.board_id, member)
    return member


def _authorize(project, fake, actor, card_id, operation, member=None):
    voter = member or _add_reset_member(project, fake)
    fake.user_tick_check_item(card_id, operation.data["item_id"], member_id=voter["id"])
    return voter


def _settle(project, actor, card_id, limit=12):
    for _ in range(limit):
        step(project, actor)
        current = normalization_reset.read(project.refs, card_id)
        if current and current[0].operation and current[0].operation.stage == "settled":
            return current[0]
    raise AssertionError("reset operation did not settle")


def _configure_agents(project, monkeypatch):
    from kankan import boardsettings
    from kankan.config import save_config

    project.cfg.agents = {
        "phases": {phase: [{"type": "claude-opus55-medium", "max": 1}]
                   for phase in ("analysis", "impl", "review", "integration")}
    }
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda proj, agent_type: "ok")


def test_question_handoff_normalizes_and_routes_in_dispatcher_cycle(git_repo, fake_trello, monkeypatch):
    from kankan import cards, normalize
    from kankan.refstore import card_ref

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    handoff = cards.Record(card=card_id, short=card["shortLink"], stage="normalization", kind="task",
                           handoff="Implement feature")
    project.refs.create(card_ref(card_id), project.refs.write_blob(handoff.to_dict()))

    report = dispatcher.cycle(project, actor, start=_Starts())
    assert "recovery" not in report.errors and "normalization" not in report.errors

    live = project.board.card(card_id, LIVE)
    assert live is not None
    assert project.cfg.labels["hold"] in live.label_ids
    assert live.name.startswith(normalize.NORMALIZED)
    assert checklists.find(live, checklists.USER_COMMANDS, checklists.RESET_CARD) is None
    assert any("this card is normalized" in comment.text
               for comment in project.board.live_comment_inventory(card_id))
    lifecycle = normalization_reset.read(project.refs, card_id)
    assert lifecycle is not None and lifecycle[0].started is True and lifecycle[0].operation is None

    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    report = dispatcher.cycle(project, actor, start=_Starts())
    assert "recovery" not in report.errors and "normalization" not in report.errors
    routed = project.board.card(card_id, LIVE)
    assert routed is not None and routed.list_id == project.cfg.lists["analysis"]
    value = project.refs.read(card_ref(card_id))
    assert value is not None and cards.Record.from_blob(value.meta).stage == "analysis"


def test_second_destructive_reset_removes_prior_recovery_worktree_after_preserve(git_repo, fake_trello, monkeypatch):
    from kankan import cards, gitutil, normalize, worktrees
    from kankan.refstore import card_ref

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    branch = f"26kankan-{short}"

    checkout1 = project.paths.worktree_root / "impl-codex-1"
    checkout1.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(git_repo, ["worktree", "add", "-b", branch, str(checkout1)])
    (checkout1 / "unfinished.txt").write_text("first run", encoding="utf-8")
    first_record = cards.Record(card=card_id, short=short, stage="impl", holder="impl-codex-1", held="active",
                                assignment="run-1", session="s1", branch=branch)
    project.refs.create(card_ref(card_id), project.refs.write_blob(first_record.to_dict()))

    op1 = offer(project, actor, card_id)
    recovered1 = project.paths.worktree_root / "normalization-recovery" / f"{short}-{op1.operation_id}"
    assert (recovered1 / "unfinished.txt").read_text(encoding="utf-8") == "first run"
    assert worktrees.detached(recovered1)

    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    after_preserve = _settle(project, actor, card_id)
    assert recovered1.exists()
    assert [entry["destination"] for entry in after_preserve.recovery_checkouts] == [str(recovered1)]

    fake.user_move(card_id, project.cfg.lists["impl"])
    step(project, actor)
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, card_id, project.cfg.board_id, short)
    ])
    checkout2 = project.paths.worktree_root / "impl-codex-2"
    gitutil.run(git_repo, ["worktree", "add", str(checkout2), branch])
    (checkout2 / "second.txt").write_text("second run", encoding="utf-8")
    second_record = cards.Record(card=card_id, short=short, stage="impl", holder="impl-codex-2", held="active",
                                 assignment="run-2", session="s2", branch=branch)
    project.refs.create(card_ref(card_id), project.refs.write_blob(second_record.to_dict()))
    fake.user_move(card_id, project.cfg.lists["normalization"])
    normalize.forget_stays(project.paths, [card_id])

    op2 = offer(project, actor, card_id)
    recovered2 = project.paths.worktree_root / "normalization-recovery" / f"{short}-{op2.operation_id}"
    assert (recovered2 / "second.txt").read_text(encoding="utf-8") == "second run"
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None
    assert {entry["destination"] for entry in current[0].recovery_checkouts} == {str(recovered1), str(recovered2)}

    _authorize(project, fake, actor, card_id, op2)
    after_reset = _settle(project, actor, card_id)
    assert not recovered1.exists()
    assert not recovered2.exists()
    assert after_reset.recovery_checkouts == []
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") is None


def test_retained_question_done_does_not_reroute_after_destructive_reset(git_repo, fake_trello, monkeypatch):
    from kankan import unheld, workflow

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    fake.user_label(card_id, project.cfg.labels["question"])
    assert checklists.ensure_items(project.board, project.board.card(card_id, LIVE), checklists.USER_COMMANDS,
                                   [(checklists.QUESTION_DONE, True)])
    before = project.board.card(card_id, LIVE)
    assert before is not None
    qd_item = checklists.find(before, checklists.USER_COMMANDS, checklists.QUESTION_DONE)
    assert qd_item is not None

    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)
    settled = _settle(project, actor, card_id)

    live = project.board.card(card_id, LIVE)
    assert live is not None
    assert project.cfg.labels["question"] not in live.label_ids
    retained = checklists.find_by_id(live, qd_item.id, checklist_name=checklists.USER_COMMANDS)
    assert retained is not None and retained[1].state == "incomplete"
    assert qd_item.id in settled.ignored_question_items

    skip = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    assert skip is not None
    fake.user_tick_check_item(card_id, skip.id)
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)

    report = dispatcher.cycle(project, actor, start=_Starts())
    assert "normalization" not in report.errors and "unheld" not in report.errors
    report2 = dispatcher.cycle(project, actor, start=_Starts())
    assert "unheld" not in report2.errors

    in_impl = project.board.card(card_id, LIVE)
    assert in_impl is not None and in_impl.list_id == project.cfg.lists["impl"]
    assert checklists.find_by_id(in_impl, qd_item.id, checklist_name=checklists.USER_COMMANDS) is not None
    assert not any("the card goes to analysis as a task" in comment.text
                   for comment in project.board.live_comment_inventory(card_id))
    snapshot = project.board.snapshot(LIVE)
    assert card_id not in {c.id for c in unheld.Unheld(project, actor, snapshot, {}).questions_in_impl()}
    assert workflow.Context(project, snapshot, {}).kind(in_impl, None) == "task"

    fake.user_label(card_id, project.cfg.labels["question"])
    dispatcher.cycle(project, actor, start=_Starts())
    after_label = normalization_reset.read(project.refs, card_id)
    assert after_label is not None and after_label[0].ignored_question_items == []
    snapshot = project.board.snapshot(LIVE)
    assert card_id in {c.id for c in unheld.Unheld(project, actor, snapshot, {}).questions_in_impl()}

    fake.user_tick_check_item(card_id, qd_item.id)
    dispatcher.cycle(project, actor, start=_Starts())
    done_card = project.board.card(card_id, LIVE)
    assert done_card is not None and done_card.list_id == project.cfg.lists["done"]


def test_force_start_survives_setup_offer_and_preserve_in_dispatcher_cycle(git_repo, fake_trello, monkeypatch):
    from kankan import forcestart

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    _configure_agents(project, monkeypatch)
    card_id = card["id"]
    assert checklists.ensure_items(project.board, project.board.card(card_id, LIVE), checklists.USER_COMMANDS,
                                   [(checklists.FORCE_START, True)])

    offered = None
    saw_setup = False
    for _ in range(10):
        report = dispatcher.cycle(project, actor, start=_Starts())
        assert "force_start" in report.steps and "force_start" not in report.errors
        assert "recovery" not in report.errors and "normalization" not in report.errors
        live = project.board.card(card_id, LIVE)
        assert live is not None
        assert forcestart.present(live) and forcestart.ticked(live)
        current = normalization_reset.read(project.refs, card_id)
        assert current is not None and current[0].operation is not None
        if current[0].operation.stage == "setting_up":
            saw_setup = True
        if current[0].operation.stage == "offered":
            offered = current[0].operation
            break
    assert saw_setup and offered is not None

    report = dispatcher.cycle(project, actor, start=_Starts())
    assert "force_start" in report.steps and "force_start" not in report.errors
    live = project.board.card(card_id, LIVE)
    assert live is not None and forcestart.present(live) and forcestart.ticked(live)

    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    for _ in range(3):
        report = dispatcher.cycle(project, actor, start=_Starts())
        assert "force_start" not in report.errors
        assert "recovery" not in report.errors and "normalization" not in report.errors
        current = normalization_reset.read(project.refs, card_id)
        if current is None or current[0].operation is None:
            break
    routed = project.board.card(card_id, LIVE)
    assert routed is not None
    assert routed.list_id == project.cfg.lists["analysis"]
    assert checklists.find_by_id(routed, offered.data["item_id"]) is None
    assert forcestart.present(routed) and forcestart.ticked(routed)


def test_confirmed_remote_branch_deletion_timeout_and_uncertain_push(git_repo, fake_trello, monkeypatch, tmp_path):
    import subprocess
    from kankan import gitutil

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    ref = f"refs/heads/26kankan-{short}"
    remote = tmp_path / "origin.git"
    gitutil.run(git_repo, ["init", "--bare", str(remote)])
    gitutil.run(git_repo, ["remote", "add", "origin", str(remote)])
    gitutil.run(git_repo, ["push", "origin", f"HEAD:{ref}"])
    tip = gitutil.rev(remote, ref)
    assert tip is not None

    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)
    step(project, actor)
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    live = project.board.card(card_id, LIVE)
    assert live is not None and project.cfg.labels["hold"] in live.label_ids
    assert any("unverified card branches on origin" in comment.text and ref in comment.text
               for comment in project.board.live_comment_inventory(card_id))
    assert gitutil.rev(remote, ref) == tip

    real_run = gitutil.run

    def timeout_ls_remote(repo, args, *pargs, **kwargs):
        if "ls-remote" in args:
            raise subprocess.TimeoutExpired(["git", *args], 30)
        return real_run(repo, args, *pargs, **kwargs)

    monkeypatch.setattr(gitutil, "run", timeout_ls_remote)
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    live = project.board.card(card_id, LIVE)
    assert live is not None and project.cfg.labels["hold"] in live.label_ids
    assert any("Timed out while verifying card branches on origin." in comment.text
               for comment in project.board.live_comment_inventory(card_id))

    push_calls = []

    def uncertain_push(repo, args, *pargs, **kwargs):
        if "push" in args:
            push_calls.append(list(args))
            real_run(repo, args, *pargs, **kwargs)
            raise subprocess.TimeoutExpired(["git", *args], 30)
        return real_run(repo, args, *pargs, **kwargs)

    monkeypatch.setattr(gitutil, "run", uncertain_push)
    normalization_reset.confirm_remote_branch(project, actor, card_id, "origin", ref, tip)
    _settle(project, actor, card_id)
    assert any(f"--force-with-lease={ref}:{tip}" in args and f":{ref}" in args for args in push_calls)
    assert gitutil.rev(remote, ref) is None


def test_remote_delete_timeout_with_branch_still_present_raises_obstacle(git_repo, fake_trello, monkeypatch, tmp_path):
    import subprocess
    import pytest
    from kankan import gitutil, normalization_git
    from kankan.errors import KankanError, Status

    project = bind_project(git_repo, fake_trello, monkeypatch)
    short = "abcdefgh"
    ref = f"refs/heads/26kankan-{short}"
    remote = tmp_path / "origin.git"
    gitutil.run(git_repo, ["init", "--bare", str(remote)])
    gitutil.run(git_repo, ["remote", "add", "origin", str(remote)])
    gitutil.run(git_repo, ["push", "origin", f"HEAD:{ref}"])
    tip = gitutil.rev(remote, ref)
    assert tip is not None

    real_run = gitutil.run

    def stalled_push(repo, args, *pargs, **kwargs):
        if "push" in args:
            raise subprocess.TimeoutExpired(["git", *args], 30)
        return real_run(repo, args, *pargs, **kwargs)

    monkeypatch.setattr(gitutil, "run", stalled_push)
    with pytest.raises(KankanError, match="still present") as exc:
        normalization_git.delete_remote_inventory(project, short, {ref: tip})
    assert exc.value.status == Status.NEEDS_RECONCILIATION
    assert gitutil.rev(remote, ref) == tip


def test_prior_phase_return_with_missing_history_holds_and_user_only_move_normalizes(
    git_repo, fake_trello, monkeypatch
):
    from kankan import normalize

    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch)
    actor = dispatcher.occupy_lease(project)

    unknown = fake.add_card(project.cfg.lists["review"], "Missing history")
    fake.user_move(unknown["id"], project.cfg.lists["normalization"])
    step(project, actor)
    normalizer = normalize.Normalizer(project, actor, project.board.snapshot(LIVE), {}, {})
    normalizer.run()

    current = normalization_reset.read(project.refs, unknown["id"])
    assert current is not None and current[0].started is False
    assert current[0].operation is not None and current[0].operation.data["history_unknown"] is True
    live_unknown = project.board.card(unknown["id"], LIVE)
    assert live_unknown is not None
    assert project.cfg.labels["hold"] in live_unknown.label_ids
    assert not live_unknown.name.startswith(normalize.NORMALIZED)
    assert checklists.find(live_unknown, checklists.USER_COMMANDS, checklists.RESET_CARD) is None
    assert any("Restore this card's prior workflow history" in comment.text
               for comment in project.board.live_comment_inventory(unknown["id"]))
    assert not any("this card is normalized" in comment.text
                   for comment in project.board.live_comment_inventory(unknown["id"]))

    user_moved = fake.add_card(project.cfg.lists["normalization"], "User only bounce")
    fake.user_move(user_moved["id"], project.cfg.lists["analysis"])
    fake.user_move(user_moved["id"], project.cfg.lists["normalization"])
    report = dispatcher.cycle(project, actor, start=_Starts())
    assert "recovery" not in report.errors and "normalization" not in report.errors

    fresh_state = normalization_reset.read(project.refs, user_moved["id"])
    assert fresh_state is not None and fresh_state[0].started is False and fresh_state[0].operation is None
    live_moved = project.board.card(user_moved["id"], LIVE)
    assert live_moved is not None
    assert project.cfg.labels["hold"] in live_moved.label_ids
    assert live_moved.name.startswith(normalize.NORMALIZED)
    assert checklists.find(live_moved, checklists.USER_COMMANDS, checklists.RESET_CARD) is None
    assert any("this card is normalized" in comment.text
               for comment in project.board.live_comment_inventory(user_moved["id"]))


def test_destructive_reset_removes_old_hold_before_fresh_hold_and_recovers_if_interrupted(
    git_repo, fake_trello, monkeypatch
):
    from kankan import normalize
    from kankan.errors import KankanError, Status

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    hold_id = project.cfg.labels["hold"]
    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)

    events = []
    real_remove_label = project.trello.remove_label
    real_add_label = project.trello.add_label

    def stage():
        current = normalization_reset.read(project.refs, card_id)
        return current[0].operation.stage if current and current[0].operation else None

    def spy_remove(target_card, label_id):
        if target_card == card_id and label_id == hold_id:
            events.append(("remove", label_id, stage()))
        return real_remove_label(target_card, label_id)

    def spy_add(target_card, label_id):
        if target_card == card_id and label_id == hold_id:
            events.append(("add", label_id, stage()))
        return real_add_label(target_card, label_id)

    monkeypatch.setattr(project.trello, "remove_label", spy_remove)
    monkeypatch.setattr(project.trello, "add_label", spy_add)

    real_write_op = normalization_reset.write_op
    real_transaction = project.refs.transaction
    crash_next = {"armed": False, "fired": False}

    def watch_write(store, state, expected):
        if (state.card == card_id and state.operation is not None
                and state.operation.stage == "finalizing" and not crash_next["fired"]):
            crash_next["armed"] = True
        return real_write_op(store, state, expected)

    def crash_after_finalizing(ops):
        result = real_transaction(ops)
        if crash_next["armed"] and not crash_next["fired"]:
            crash_next["fired"] = True
            raise KankanError(Status.TRELLO_ERROR, "interrupted after finalizing")
        return result

    monkeypatch.setattr(normalization_reset, "write_op", watch_write)
    monkeypatch.setattr(project.refs, "transaction", crash_after_finalizing)

    for _ in range(6):
        step(project, actor)
        if crash_next["fired"]:
            break
    assert crash_next["fired"]
    mid = normalization_reset.read(project.refs, card_id)
    assert mid is not None and mid[0].operation is not None and mid[0].operation.stage == "finalizing"
    mid_card = project.board.card(card_id, LIVE)
    assert mid_card is not None and hold_id not in mid_card.label_ids
    assert ("remove", hold_id, "authorized_cleanup") in events

    _settle(project, actor, card_id)
    remove_idx = events.index(("remove", hold_id, "authorized_cleanup"))
    add_idx = events.index(("add", hold_id, "finalizing"))
    assert remove_idx < add_idx
    live = project.board.card(card_id, LIVE)
    assert live is not None and hold_id in live.label_ids
    assert live.name.startswith(normalize.NORMALIZED)
    comments = project.board.live_comment_inventory(card_id)
    assert len(comments) == 1 and "this card is normalized" in comments[0].text


def test_fresh_cost_ledger_ignores_pre_reset_activation_and_keeps_audit_log(git_repo, fake_trello, monkeypatch):
    import json
    from kankan import auditlog, costs

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    auditlog.append(project.paths, "activated", card=card_id, assignment="old-assign")

    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)
    _settle(project, actor, card_id)

    costs.begin(
        project.paths,
        {"card": card_id, "short": card["shortLink"], "assignment": "new-assign",
         "phase": "analysis", "kind": "task", "worktree": str(git_repo)},
        "analysis-claude-1", "claude", {},
    )
    ledger = costs.load(project.paths, card_id)
    assert ledger is not None and ledger["earlier_work"] is None

    events = [json.loads(line) for line in (project.paths.kankan_dir / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(event.get("event") == "activated" and event.get("card") == card_id
               and event.get("assignment") == "old-assign" for event in events)
    assert any(event.get("event") == "cost_reset" and event.get("card") == card_id for event in events)


def test_reset_restores_all_default_edge_cases_and_updated_defaults(git_repo, fake_trello, monkeypatch):
    from kankan import normalize
    from tests.helpers import write_settings

    fake = fake_trello
    project = bind_project(
        git_repo, fake, monkeypatch,
        **{
            "workflow.skip-functional-specification": True,
            "workflow.skip-technical-specification": True,
            "workflow.skip-implementation-plan": False,
            "workflow.skip-analysis-phase": False,
        },
    )
    card = fake.add_card(project.cfg.lists["normalization"], "Defaults card")
    card_id = card["id"]
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, card_id, project.cfg.board_id, card["shortLink"])
    ])
    actor = dispatcher.occupy_lease(project)

    operation = offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None
    skip_func = checklists.find(live, checklists.WORKFLOW, "skip functional specification")
    skip_tech = checklists.find(live, checklists.WORKFLOW, "skip technical specification")
    skip_plan = checklists.find(live, checklists.WORKFLOW, "skip implementation plan")
    skip_analysis = checklists.find(live, checklists.WORKFLOW, "skip analysis phase")
    workflow_cl = next(cl for cl in live.checklists if cl.name == checklists.WORKFLOW)
    assert all(item is not None for item in (skip_func, skip_tech, skip_plan, skip_analysis))

    fake.user_tick_check_item(card_id, skip_func.id, ticked=False)
    fake.user_tick_check_item(card_id, skip_plan.id, ticked=True)
    project.trello.delete_check_item(workflow_cl.id, skip_tech.id, card_id=card_id)
    project.trello.delete_check_item(workflow_cl.id, skip_analysis.id, card_id=card_id)
    user_cl = next(cl for cl in live.checklists if cl.name == checklists.USER_COMMANDS)
    approval = project.trello.create_check_item(user_cl.id, "Functional spec accepted", True, card_id=card_id)
    custom_cl = project.trello.create_checklist(card_id, "Custom")
    custom_item = project.trello.create_check_item(custom_cl.id, "Custom note", True, card_id=card_id)

    member = _authorize(project, fake, actor, card_id, operation)
    _settle(project, actor, card_id)

    after = project.board.card(card_id, LIVE)
    assert after is not None
    assert checklists.find_by_id(after, skip_func.id)[1].state == "complete"
    assert checklists.find(after, checklists.WORKFLOW, "skip technical specification").state == "complete"
    assert checklists.find_by_id(after, skip_plan.id)[1].state == "incomplete"
    assert checklists.find(after, checklists.WORKFLOW, "skip analysis phase").state == "incomplete"
    assert checklists.find_by_id(after, approval.id)[1].state == "incomplete"
    assert checklists.find_by_id(after, custom_item.id)[1].state == "incomplete"

    write_settings(git_repo, {
        "workflow.skip-functional-specification": False,
        "workflow.skip-analysis-phase": True,
    })
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, card_id, project.cfg.board_id, card["shortLink"])
    ])
    normalize.forget_stays(project.paths, [card_id])
    operation2 = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation2, member=member)
    _settle(project, actor, card_id)

    after2 = project.board.card(card_id, LIVE)
    assert after2 is not None
    assert checklists.find(after2, checklists.WORKFLOW, "skip functional specification").state == "incomplete"
    assert checklists.find(after2, checklists.WORKFLOW, "skip technical specification").state == "complete"
    assert checklists.find(after2, checklists.WORKFLOW, "skip implementation plan").state == "incomplete"
    assert checklists.find(after2, checklists.WORKFLOW, "skip analysis phase").state == "complete"


def test_setup_interruption_during_tracked_item_creation_avoids_duplicates(git_repo, fake_trello, monkeypatch):
    from kankan.errors import KankanError, Status

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]

    for _ in range(6):
        step(project, actor)
        current = normalization_reset.read(project.refs, card_id)
        if (current and current[0].operation and current[0].operation.stage == "setting_up"
                and "before_items" in current[0].operation.data):
            break
    else:
        raise AssertionError("setup did not record before_items")

    created_ids = []
    real_create = project.trello.create_check_item

    def fail_after_create(checklist_id, name, checked, pos=None, *, card_id=None):
        item = real_create(checklist_id, name, checked, pos, card_id=card_id)
        created_ids.append(item.id)
        raise KankanError(Status.TRELLO_ERROR, "interrupted before recording item_id")

    monkeypatch.setattr(project.trello, "create_check_item", fail_after_create)
    step(project, actor)
    assert len(created_ids) == 1
    mid = normalization_reset.read(project.refs, card_id)
    assert mid is not None and mid[0].operation is not None
    assert mid[0].operation.data.get("item_id") is None

    def fail_if_called(*args, **kwargs):
        raise AssertionError("create_check_item should not be called again after restart")

    monkeypatch.setattr(project.trello, "create_check_item", fail_if_called)
    offered = offer(project, actor, card_id)
    assert offered.data["item_id"] == created_ids[0]
    live = project.board.card(card_id, LIVE)
    assert live is not None
    reset_items = [
        item for item in checklists.items(live, checklists.USER_COMMANDS)
        if item.name.startswith(checklists.RESET_CARD)
    ]
    assert [item.id for item in reset_items] == [created_ids[0]]
    assert reset_items[0].name == checklists.RESET_CARD
    assert len(project.board.live_comment_inventory(card_id)) == 1


def test_finalization_interruption_after_comment_post_adopts_without_duplicate(git_repo, fake_trello, monkeypatch):
    from kankan import normalize
    from kankan.errors import KankanError, Status

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)

    for _ in range(8):
        step(project, actor)
        current = normalization_reset.read(project.refs, card_id)
        if current and current[0].operation and current[0].operation.stage == "finalizing":
            break
    else:
        raise AssertionError("reset did not reach finalizing")

    real_comment_once = project.trello.comment_once
    posted = []

    def fail_after_post(target_card, text, op_id):
        comment = real_comment_once(target_card, text, op_id)
        posted.append((target_card, op_id, comment.id))
        raise KankanError(Status.NETWORK_ERROR, "connection lost")

    monkeypatch.setattr(project.trello, "comment_once", fail_after_post)
    step(project, actor)
    assert len(posted) == 1
    mid = normalization_reset.read(project.refs, card_id)
    assert mid is not None and mid[0].operation is not None and mid[0].operation.stage == "finalizing"
    expected_op = normalize.stay_op_id(card_id, mid[0].operation.stay_id)
    assert posted[0][1] == expected_op
    assert len(project.board.live_comment_inventory(card_id)) == 1

    monkeypatch.setattr(project.trello, "comment_once", real_comment_once)
    _settle(project, actor, card_id)
    comments = project.board.live_comment_inventory(card_id)
    assert len(comments) == 1 and "this card is normalized" in comments[0].text


def test_stale_dispatcher_lease_and_unavailable_card_skip_pre_lock_side_effects(
    git_repo, fake_trello, monkeypatch, tmp_path
):
    import pytest
    from kankan import gitutil, normalization_git, suitewait
    from kankan.errors import KankanError, Status

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "setting_up" and not current[0].operation.data.get("retired")

    new_actor = dispatcher.occupy_lease(project)
    calls = []
    monkeypatch.setattr(normalization_controller, "_retire", lambda *a, **kw: calls.append("retire"))
    monkeypatch.setattr(suitewait, "retire_card", lambda *a, **kw: calls.append("suite"))
    with pytest.raises(KankanError) as exc:
        normalization_controller._card(project, actor, card_id, set())
    assert exc.value.status == Status.NOT_OWNER
    assert calls == []

    monkeypatch.undo()
    ref = f"refs/heads/26kankan-{short}"
    remote = tmp_path / "origin.git"
    gitutil.run(git_repo, ["init", "--bare", str(remote)])
    gitutil.run(git_repo, ["remote", "add", "origin", str(remote)])
    gitutil.run(git_repo, ["push", "origin", f"HEAD:{ref}"])
    tip = gitutil.rev(remote, ref)
    assert tip is not None

    operation = offer(project, new_actor, card_id)
    _authorize(project, fake, new_actor, card_id, operation)
    step(project, new_actor)
    normalization_reset.confirm_remote_branch(project, new_actor, card_id, "origin", ref, tip)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    updated = normalization_reset.Operation(
        current[0].operation.stay_id, current[0].operation.operation_id, "authorized_cleanup",
        {**current[0].operation.data, "targets": {}},
    )
    normalization_controller._write(project, new_actor, normalization_reset.Lifecycle(
        current[0].card, current[0].board, current[0].short, current[0].started, updated,
        current[0].ignored_request, current[0].retained_branch, current[0].historical_before,
        current[0].recovery_checkouts, current[0].ignored_question_items, current[0].remote_confirmations,
    ), current[1])

    fresh_actor = dispatcher.occupy_lease(project)
    remote_calls = []
    real_verify = normalization_git.verify_remote
    real_delete = normalization_git.delete_remote_inventory
    monkeypatch.setattr(normalization_git, "verify_remote",
                        lambda *a, **kw: (remote_calls.append("verify"), real_verify(*a, **kw))[1])
    monkeypatch.setattr(normalization_git, "delete_remote_inventory",
                        lambda *a, **kw: (remote_calls.append("delete"), real_delete(*a, **kw))[1])
    with pytest.raises(KankanError) as exc:
        normalization_controller._card(project, new_actor, card_id, set())
    assert exc.value.status == Status.NOT_OWNER
    assert remote_calls == []
    assert gitutil.rev(remote, ref) == tip

    fake.state["cards"][card_id]["closed"] = True
    normalization_controller._card(project, fresh_actor, card_id, set())
    assert remote_calls == []
    assert gitutil.rev(remote, ref) == tip


def test_preserved_started_card_keeps_started_and_offers_reset_again(git_repo, fake_trello, monkeypatch):
    from kankan import normalize

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    offer(project, actor, card_id)
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    preserved = _settle(project, actor, card_id)
    assert preserved.started is True

    fake.user_move(card_id, project.cfg.lists["impl"])
    step(project, actor)
    fake.user_move(card_id, project.cfg.lists["normalization"])
    normalize.forget_stays(project.paths, [card_id])

    second = offer(project, actor, card_id)
    assert second.stage == "offered"
    after = normalization_reset.read(project.refs, card_id)
    assert after is not None and after[0].started is True


def test_checked_accepts_tick_with_equal_offer_activity_timestamp(git_repo, fake_trello, monkeypatch):
    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    operation = offer(project, actor, card_id)
    member = _authorize(project, fake, actor, card_id, operation)
    item_id = operation.data["item_id"]
    for action in fake.state["card_actions"][card_id]:
        if action["type"] == "updateCheckItemStateOnCard" and action["data"]["checkItem"]["id"] == item_id:
            action["date"] = operation.data["offer_activity"]
            expected_id = action["id"]
            break
    else:
        raise AssertionError("tick action not recorded")
    live = project.board.card(card_id, LIVE)
    assert live is not None
    found = normalization_controller._checked(project, live, operation, item_id)
    assert found is not None and found.id == expected_id and found.member_id == member["id"]


def test_converge_defers_started_card_in_normalization_and_mr_ordinary_entry(git_repo, fake_trello, monkeypatch):
    from kankan import cards, instances
    from kankan.refstore import card_ref

    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch)
    card = fake.add_card(project.cfg.lists["impl"], "Held active card")
    card_id = card["id"]
    short = card["shortLink"]
    started_lc = normalization_reset.Lifecycle(card_id, project.cfg.board_id, short, True)
    unstarted_lc = normalization_reset.Lifecycle(card_id, project.cfg.board_id, short, False)

    mr_record = cards.Record(card=card_id, short=short, stage="normalization", kind="merge_request",
                             merge_request={"source": "feat"})
    assert normalization_reset.ordinary_entry(mr_record, started_lc) is False
    assert normalization_reset.ordinary_entry(mr_record, unstarted_lc) is True
    assert normalization_reset.ordinary_entry(mr_record, None) is True

    handoff = cards.Record(card=card_id, short=short, stage="normalization", kind="task",
                           handoff={"from": "question"})
    assert normalization_reset.ordinary_entry(handoff, started_lc) is True
    assert normalization_reset.ordinary_entry(handoff.evolve(branch=f"26kankan-{short}"), started_lc) is False
    assert normalization_reset.ordinary_entry(handoff.evolve(holder="impl-1"), started_lc) is False

    instances.create(project, "impl-codex-1", "codex-gpt62sol-low")
    lease = instances.occupy(project, "impl-codex-1")
    try:
        active = cards.Record(card=card_id, short=short, stage="impl", holder="impl-codex-1",
                              held="active", assignment="a1", session=lease.session)
        project.refs.create(card_ref(card_id), project.refs.write_blob(active.to_dict()))
        ref = project.refs.read(card_ref(card_id))
        assert ref is not None
        fake.user_move(card_id, project.cfg.lists["normalization"])
        events = cards.converge(
            project, lease.actor(), {card_id: ref}, project.board.snapshot(LIVE),
            liveness=lambda name: "alive",
        )
        assert events == []
        still = project.refs.read(card_ref(card_id))
        assert still is not None and cards.Record.from_blob(still.meta).holder == "impl-codex-1"
    finally:
        instances.release(project, lease)


def test_cleanup_worktree_remove_timeout_and_corrupt_instance_state_in_admit(git_repo, fake_trello, monkeypatch):
    import subprocess
    from kankan import cards, gitutil, instancestate
    from kankan.refstore import card_ref

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    holder = "impl-corrupt-1"
    branch = f"26kankan-{short}"
    checkout = project.paths.worktree_root / holder
    checkout.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(git_repo, ["worktree", "add", "-b", branch, str(checkout)])
    (checkout / "dirty.txt").write_text("wip", encoding="utf-8")
    rec = cards.Record(card=card_id, short=short, stage="impl", holder=holder, held="active",
                       assignment="a1", session="s1", branch=branch)
    project.refs.create(card_ref(card_id), project.refs.write_blob(rec.to_dict()))
    state_path = instancestate.instances_dir(project.paths) / f"{holder}.state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text("{corrupt-json", encoding="utf-8")

    other = fake.add_card(project.cfg.lists["normalization"], "Other started card")
    assert project.refs.transaction([
        normalization_reset.started_op(project.refs, other["id"], project.cfg.board_id, other["shortLink"])
    ])

    step(project, actor)
    assert normalization_reset.read(project.refs, card_id) is not None
    assert normalization_reset.read(project.refs, other["id"]) is not None

    operation = offer(project, actor, card_id)
    _authorize(project, fake, actor, card_id, operation)
    real_run = gitutil.run

    def timeout_remove(repo, args, *pargs, **kwargs):
        if args[:3] == ["worktree", "remove", "--force"]:
            raise subprocess.TimeoutExpired(["git", *args], 15)
        return real_run(repo, args, *pargs, **kwargs)

    monkeypatch.setattr(gitutil, "run", timeout_remove)
    for _ in range(4):
        step(project, actor)
    current = normalization_reset.read(project.refs, card_id)
    assert current is not None and current[0].operation is not None
    assert current[0].operation.stage == "authorized_cleanup"
    assert any("Timed out removing worktree" in comment.text
               for comment in project.board.live_comment_inventory(card_id))


def test_corrupt_cost_ledger_does_not_deadlock_retire_publication(git_repo, fake_trello, monkeypatch):
    import json
    from kankan import costs

    project = bind_project(git_repo, fake_trello, monkeypatch)
    card_id = "0123456789abcdef01234567"
    ledger_path = costs._path(project.paths, card_id)
    pending_path = costs._pending_path(project.paths, card_id)
    intent_path = costs.folder(project.paths) / "finishes" / f"{card_id}-k1.json"
    ledger_path.parent.mkdir(parents=True, exist_ok=True)
    pending_path.parent.mkdir(parents=True, exist_ok=True)
    intent_path.parent.mkdir(parents=True, exist_ok=True)
    ledger_path.write_text("{broken", encoding="utf-8")
    pending_path.write_text("", encoding="utf-8")
    intent_path.write_text("{}", encoding="utf-8")

    costs.retire_publication(project.paths, card_id, clear=True)
    assert not ledger_path.exists()
    assert not pending_path.exists()
    assert not intent_path.exists()
    events = [json.loads(line) for line in (project.paths.kankan_dir / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert any(e.get("event") == "cost_failed" and e.get("operation") == "retire_publication"
               and e.get("card") == card_id for e in events)
    assert any(e.get("event") == "cost_reset" and e.get("card") == card_id for e in events)


def test_leftover_blocked_worktree_captured_and_removed_when_block_cleared(git_repo, fake_trello, monkeypatch):
    from kankan import blocks, cards, gitutil
    from kankan.refstore import card_ref

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    short = card["shortLink"]
    branch = f"26kankan-{short}"
    base = gitutil.rev(git_repo, "HEAD")
    gitutil.run(git_repo, ["branch", "other-merge", base])
    blocked = blocks.blocked_worktree(project.paths, short)
    blocked.parent.mkdir(parents=True, exist_ok=True)
    gitutil.run(git_repo, ["worktree", "add", "-b", branch, str(blocked)])
    merge_head = gitutil.out(blocked, ["rev-parse", "--git-path", "MERGE_HEAD"])
    from pathlib import Path
    mh_path = Path(merge_head) if Path(merge_head).is_absolute() else blocked / merge_head
    mh_path.write_text(f"{base}\n", encoding="utf-8")

    rec = cards.Record(card=card_id, short=short, stage="impl", branch=branch, block=None)
    project.refs.create(card_ref(card_id), project.refs.write_blob(rec.to_dict()))

    operation = offer(project, actor, card_id)
    assert operation.data.get("blocked_identity") is not None
    assert operation.data.get("blocked_branch") == branch

    _authorize(project, fake, actor, card_id, operation)
    _settle(project, actor, card_id)
    assert not blocked.exists()
    assert gitutil.rev(git_repo, f"refs/heads/{branch}") is None


def test_suitewait_gated_stays_unsettled_and_cleans_item_without_stale_comment(git_repo, fake_trello, monkeypatch):
    import time
    from kankan import suitewait, suitewarden
    from kankan.config_io import atomic_write_json

    fake = fake_trello
    project, card, actor = prepare(git_repo, fake, monkeypatch)
    card_id = card["id"]
    user_cl = project.trello.create_checklist(card_id, checklists.USER_COMMANDS)
    stop_item = project.trello.create_check_item(user_cl.id, checklists.STOP_TEST_SUITE, False, card_id=card_id)
    ticket_dir = suitewarden.ticket_dir(project.paths, "T-0001")
    ticket_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(ticket_dir / "ticket.json", {
        "id": "T-0001", "kind": "run", "instance": "impl-1", "session": "s1",
        "assignment": "a1", "task_id": "t1", "card": card_id, "short": card["shortLink"],
        "state": "waiting", "reason": None, "warnings": [], "exit_code": None, "seconds": None,
        "submitted_at": time.time(), "started_at": None, "ended_at": None, "changed_files": [],
        "estimate": {"at": time.time(), "position": 1, "wait_seconds": 10, "end_seconds": 20},
        "runner": None, "suite": None, "shared": None, "stop": None, "wait": None,
        "board": {"base": "Waiting", "item_wanted": True, "item_id": stop_item.id,
                  "checklist_id": user_cl.id, "comment_id": None, "comment_text": None,
                  "comment_gone": False, "settled": False},
    })

    step(project, actor)
    suitewait.retire_card(project, card_id)
    mid_ticket = suitewarden.read_ticket(ticket_dir)
    assert mid_ticket is not None and mid_ticket["state"] == "cancelled"
    assert mid_ticket["board"]["settled"] is False
    assert mid_ticket["board"]["reset_retired"] is True
    offer(project, actor, card_id)
    live = project.board.card(card_id, LIVE)
    assert live is not None and checklists.find_by_id(live, stop_item.id) is not None

    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    _settle(project, actor, card_id)
    suitewait.sync_board(project, ticket_dir, waiting=False)
    after_ticket = suitewarden.read_ticket(ticket_dir)
    assert after_ticket is not None and after_ticket["board"]["settled"] is True
    after_card = project.board.card(card_id, LIVE)
    assert after_card is not None and checklists.find_by_id(after_card, stop_item.id) is None
    assert not any("cancelled" in c.text for c in project.board.live_comment_inventory(card_id))


def test_purge_handles_403_on_notice_comment_deletion(git_repo, fake_trello, monkeypatch):
    from kankan import normalization_cleanup, notify
    from kankan.errors import KankanError, Status

    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch)
    card = fake.add_card(project.cfg.lists["normalization"], "Notice 403")
    card_id = card["id"]
    bot_id = notify.kankan_member_id(project)
    project.trello.comment_once(card_id, "Temporary obstacle", "reset-obstacle-op1-abc123")
    monkeypatch.setattr(
        project.trello, "delete_comment",
        lambda *a, **kw: (_ for _ in ()).throw(KankanError(Status.CONFIG_ERROR, "forbidden", {"status": 403})),
    )
    result = normalization_cleanup.purge(project, card_id, card["shortLink"], project.cfg.board_id, bot_id,
                                         notice_prefix="reset-obstacle-op1-")
    assert result.complete is False
    assert len(result.obstacles) == 1 and result.obstacles[0].kind == "comment"


def test_departed_parses_iso_and_refresh_log_uses_lte_reset_mark(git_repo, fake_trello, monkeypatch):
    from kankan.boardreader import BoardReader
    from kankan.trello import Read

    fake = fake_trello
    project = bind_project(git_repo, fake, monkeypatch)
    card = fake.add_card(project.cfg.lists["normalization"], "ISO move")
    card_id = card["id"]
    fake.user_move(card_id, project.cfg.lists["impl"])
    fake.user_move(card_id, project.cfg.lists["normalization"])
    for action in fake.state["card_actions"][card_id]:
        if action["type"] == "updateCard":
            action["date"] = "2026-12-30T12:00:00.000+02:00"
    live = project.board.card(card_id, LIVE)
    assert live is not None
    assert normalization_controller._departed(project, live, "2026-12-30T10:00:00.000Z") is True

    reader = BoardReader(project.paths.kankan_dir, project.trello, project.cfg.board_id)
    stored = Read({"cursor": "2026-12-30T10:00:00.000Z", "horizon": "origin", "entries": [{"id": "old"}]}, 100.0)
    monkeypatch.setattr(reader, "_load", lambda key: stored if key == "log" else None)
    monkeypatch.setattr(reader, "_marks", lambda: {"reset-log": 100.0})
    fetched = []
    real_comments = reader.client.read_board_comments
    monkeypatch.setattr(
        reader.client, "read_board_comments",
        lambda *a, **kw: (fetched.append(kw), real_comments(*a, **kw))[1],
    )
    reader._refresh_log()
    assert len(fetched) == 1 and "after" not in fetched[0] and fetched[0].get("limit") is not None

