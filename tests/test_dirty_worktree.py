"""Fix round 2 of task 13, with real dispatcher cycles: a dirty worktree of an idle instance blocks the instance, not
the card (agents T§5.9, alert A8; workflow T§19.3), so the card never loops back to it; the card branch's Git
conditions make the card wait with their reason, reported once, and eligible again once fixed (workflow T§5.4
rule 8). In-process launchers with a fake tmux and virtual time."""
import json

import pytest

from kankan import gitutil
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan import activation, alerts, boardsettings, dispatcher, dispatcherstate, instances, instancestate, \
    workflow, worktrees
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project
from tests.launcher_fakes import make_launcher, release, run_steps

CLAUDE = "claude-opus55-medium"


def configure(project, maximum):
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": maximum}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, virtual_time):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, ready_settle_seconds=2,
                              wait_poll_seconds=5, poll_seconds=5, idle_ready_minutes=5)
    configure(project, 1)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def posted(monkeypatch):
    found = []
    monkeypatch.setattr(alerts, "post", lambda project, kind, text, instance=None: found.append(
        (kind, instance, text)) or True)
    return found


@pytest.fixture
def made(project):
    launchers = []
    yield launchers
    for launcher in launchers:
        release(project, launcher)


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def cycle(project, starts=None):
    return dispatcher.cycle(project, start=starts if starts is not None else Starts())


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def label_names(fake, card_id):
    return [fake.state["labels"][l]["name"] for l in fake.state["cards"][card_id]["idLabels"]
            if l in fake.state["labels"]]


def kankan_comments(fake, card_id):
    return [text for text in fake.card_comments(card_id) if text.startswith("kankan")]


def idle_launcher(project, made, name="impl-claude-1"):
    launcher = make_launcher(project, name)
    made.append(launcher)
    launcher.fresh_agent = True
    launcher.tmux.on_paste = lambda text: launcher.tmux.show("working") if text.startswith("Run") else None
    return launcher


def test_dirty_idle_instance_is_blocked_and_the_card_waits_without_a_loop(project, fake, made, posted):
    """(a) The only instance allowed (maximum 1) has uncommitted changes in its worktree: the assignment the
    dispatcher made before it knew is given back by the launcher (``release_unsent``, nothing on the card), the
    instance is blocked (``worktree_blocked``, alert A8 once), and the following cycles leave the card waiting with
    ``max reached`` instead of giving it to the same instance again. Clean again, the instance takes the card."""
    launcher = idle_launcher(project, made)
    worktree = project.paths.worktree_root / launcher.instance
    (worktree / "left.txt").write_text("x")
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    report = cycle(project)
    assert record_of(project, card["id"]).holder == launcher.instance  # not yet known as blocked
    run_steps(launcher, 2)
    record = record_of(project, card["id"])
    assert record.holder is None and record.held is None and launcher.task is None
    state = instancestate.load_state(project.paths, launcher.instance)
    assert state.worktree_blocked["files"] == ["left.txt"]
    assert [(kind, instance) for kind, instance, _ in posted] == [("worktree_dirty", launcher.instance)]
    assert str(worktree) in posted[0][2] and "`left.txt`" in posted[0][2]
    for _ in range(3):
        report = cycle(project)
        run_steps(launcher, 6)
        assert record_of(project, card["id"]).holder is None
        assert report.reasons[card["id"]] == "max reached"
    assert len(posted) == 1
    assert "Error" not in label_names(fake, card["id"]) and kankan_comments(fake, card["id"]) == []
    (worktree / "left.txt").unlink()
    run_steps(launcher, 6)
    assert instancestate.load_state(project.paths, launcher.instance).worktree_blocked is None
    cycle(project)
    run_steps(launcher, 4)
    assert record_of(project, card["id"]).held == "active" and launcher.task["card"] == card["id"]
    assert launcher.tmux.pastes == ["Run the current kankan task (kankan-implementation skill)."]


def test_card_of_a_dirty_instance_goes_to_another_one(project, fake, made, posted):
    """(a) With room for two instances, the card refused by the blocked instance is given to another (here a new
    one the cycle starts), never back to the blocked one."""
    configure(project, 2)
    launcher = idle_launcher(project, made)
    (project.paths.worktree_root / launcher.instance / "left.txt").write_text("x")
    run_steps(launcher, 1)  # the idle poll finds the dirty worktree
    assert instancestate.load_state(project.paths, launcher.instance).worktree_blocked is not None
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    starts = Starts()
    cycle(project, starts)
    assert record_of(project, card["id"]).holder == "impl-claude-2" and starts == ["impl-claude-2"]
    run_steps(launcher, 3)
    assert record_of(project, card["id"]).holder == "impl-claude-2"
    assert len(posted) == 1


def test_removal_keeps_a_dirty_worktree_and_reports_it(project, fake, posted):
    """Agents T§4.5: the dispatcher's removal of an instance never force-removes a worktree with uncommitted changes;
    it keeps the files and reports them with A8."""
    instances.create(project, "impl-claude-3", CLAUDE)
    worktree = instances.ensure_worktree(project, "impl-claude-3")
    (worktree / "work.txt").write_text("x")
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is False
    assert (worktree / "work.txt").exists() and project.refs.read("refs/agent-instances/impl-claude-3") is not None
    assert [(kind, instance) for kind, instance, _ in posted] == [("worktree_dirty", "impl-claude-3")]
    (worktree / "work.txt").unlink()
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is True
    assert not worktree.exists()


def test_question_checkout_leftovers_are_no_block_and_are_discarded(project, fake, made, posted):
    """Workflow T§11.2: what a question conversation left in the worktree is no dirty block; the next task's
    activation discards it."""
    launcher = idle_launcher(project, made)
    worktree = project.paths.worktree_root / launcher.instance
    instancestate.update_state(project.paths, launcher.instance, lambda state: setattr(state, "question_checkout", True))
    (worktree / "answer-notes.txt").write_text("x")
    card = fake.add_card(project.cfg.lists["impl"], "Task after a question")
    cycle(project)
    run_steps(launcher, 4)
    assert posted == []
    assert record_of(project, card["id"]).held == "active" and not (worktree / "answer-notes.txt").exists()
    assert instancestate.load_state(project.paths, launcher.instance).question_checkout is False


def test_branch_conditions_make_the_card_wait_reported_once_then_eligible(project, fake, made):
    """(b) Workflow T§5.4 rule 8: a card with two `??kankan-<short>` branches waits with ``branches`` (the next card
    is dispatched instead), gets `Error` and one comment over several cycles; with one branch deleted the `Error`
    kankan set is removed and only the type rules hold the card. ``branch_missing`` and ``branch_elsewhere`` (the branch checked
    out with uncommitted changes in another worktree) are reasons too."""
    configure(project, 2)
    first = fake.add_card(project.cfg.lists["impl"], "Two branches")
    second = fake.add_card(project.cfg.lists["impl"], "Fine")
    one, two = (worktrees.branch_name(first["shortLink"], year) for year in (2025, 2026))
    for branch in (one, two):
        gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    starts = Starts()
    report = cycle(project, starts)
    assert report.reasons[first["id"]] == "branches"
    assert record_of(project, first["id"]) is None or record_of(project, first["id"]).holder is None
    assert record_of(project, second["id"]).holder == "impl-claude-1"
    for _ in range(3):
        assert cycle(project, starts).reasons[first["id"]] == "branches"
    assert "Error" in label_names(fake, first["id"])
    reports = [text for text in fake.card_comments(first["id"]) if "more than one branch" in text]
    assert len(reports) == 1 and one in reports[0] and two in reports[0]
    gitutil.out(project.paths.repo, ["branch", "-D", one])
    report = cycle(project, starts)
    assert "Error" not in label_names(fake, first["id"])
    assert dispatcherstate.load(project.paths).branch_reported == {}
    # eligible again: it now waits only for the type rules (one working instance per harness and phase)
    assert report.reasons[first["id"]] == f"type {CLAUDE} busy"

    missing = fake.add_card(project.cfg.lists["review"], "Branch gone")
    project.refs.create(card_ref(missing["id"]), project.refs.write_blob(Record(
        card=missing["id"], short=missing["shortLink"], stage="review", branch="26kankan-gone0000",
        integration_branch="kankan-agents").to_dict()))
    elsewhere = fake.add_card(project.cfg.lists["review"], "Branch busy")
    branch = worktrees.branch_name(elsewhere["shortLink"])
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    other = project.paths.worktree_root / "somewhere"
    other.parent.mkdir(parents=True, exist_ok=True)
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(other), branch])
    (other / "wip.txt").write_text("x")
    project.refs.create(card_ref(elsewhere["id"]), project.refs.write_blob(Record(
        card=elsewhere["id"], short=elsewhere["shortLink"], stage="review", branch=branch,
        integration_branch="kankan-agents").to_dict()))
    report = cycle(project, starts)
    assert report.reasons[missing["id"]] == "branch_missing"
    assert report.reasons[elsewhere["id"]] == "branch_elsewhere"
    assert len([t for t in fake.card_comments(elsewhere["id"]) if str(other) in t]) == 1


def test_activation_recheck_applies_the_branch_rule_without_a_card_error(project, fake, made):
    """The launcher's recheck uses the same rule: a condition that appeared after the assignment gives the card back
    (``release_unsent``); only the dispatcher reports it, once."""
    launcher = idle_launcher(project, made)
    card = fake.add_card(project.cfg.lists["impl"], "Task")
    cycle(project)
    assert record_of(project, card["id"]).holder == launcher.instance
    for year in (2025, 2026):
        gitutil.out(project.paths.repo, ["branch", worktrees.branch_name(card["shortLink"], year), "kankan-agents"])
    run_steps(launcher, 3)
    assert record_of(project, card["id"]).holder is None and launcher.task is None
    assert "Error" not in label_names(fake, card["id"])
    assert cycle(project).reasons[card["id"]] == "branches"
    assert len([t for t in fake.card_comments(card["id"]) if "more than one branch" in t]) == 1
    assert activation.assigned_to(project, launcher.instance) == []


def test_blocked_worktree_card_waits_with_merge_not_completed_only(project, fake, made):
    """Round 3, finding 1: a card whose branch is checked out in its `blocked-<short>` worktree with uncommitted files
    waits with ``merge not completed`` (rule 7) and is never reported as ``branch_elsewhere`` by the branch reports."""
    card = fake.add_card(project.cfg.lists["impl"], "Back from Blocked")
    branch = worktrees.branch_name(card["shortLink"])
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    blocked = project.paths.worktree_root / f"blocked-{card['shortLink']}"
    blocked.parent.mkdir(parents=True, exist_ok=True)
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(blocked), branch])
    (blocked / "conflict.txt").write_text("x")
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(Record(
        card=card["id"], short=card["shortLink"], stage="impl", branch=branch,
        integration_branch="kankan-agents").to_dict()))
    for _ in range(2):
        assert cycle(project).reasons[card["id"]] == "merge not completed"
    assert dispatcherstate.load(project.paths).branch_reported == {}
    assert not any("is checked out in" in text for text in fake.card_comments(card["id"]))


def test_unreadable_worktree_is_kept_and_reported_as_kept(project, fake, posted, monkeypatch):
    """Round 3, findings 4 and 5: a worktree Git cannot read counts as dirty (never force-removed), and the A8 of a
    refused removal says that kankan kept the worktree instead of removing the instance."""
    instances.create(project, "impl-claude-3", CLAUDE)
    worktree = instances.ensure_worktree(project, "impl-claude-3")

    def unreadable(path):
        raise KankanError(Status.INTERNAL_ERROR, "git status failed")
    monkeypatch.setattr(worktrees, "dirty_files", unreadable)
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is False
    assert worktree.exists()
    assert [(kind, instance) for kind, instance, _ in posted] == [("worktree_dirty", "impl-claude-3")]
    assert "kept its worktree" in posted[0][2] and "Git cannot read" in posted[0][2]


@pytest.mark.parametrize("case", ["deleted_unpruned", "foreign"])
def test_blocked_named_worktree_not_the_cards_own_is_branch_elsewhere(project, fake, case, tmp_path):
    """Task 13's ruling, carried to Task 16: only the card's own blocked-merge worktree (``<worktree_root>/blocked-<short>``
    with its ``.git``) is rule 7's. A blocked directory deleted by hand without ``git worktree prune`` and a foreign
    ``blocked-<short>`` checkout outside ``worktree_root`` are reported ``branch_elsewhere``."""
    card = fake.add_card(project.cfg.lists["impl"], "Back from Blocked")
    branch = worktrees.branch_name(card["shortLink"])
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    if case == "foreign":
        where = tmp_path / "elsewhere" / f"blocked-{card['shortLink']}"
    else:
        where = project.paths.worktree_root / f"blocked-{card['shortLink']}"
    where.parent.mkdir(parents=True, exist_ok=True)
    gitutil.out(project.paths.repo, ["worktree", "add", "-q", str(where), branch])
    (where / "conflict.txt").write_text("x")
    if case == "deleted_unpruned":
        import shutil
        shutil.rmtree(where)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(Record(
        card=card["id"], short=card["shortLink"], stage="impl", branch=branch,
        integration_branch="kankan-agents").to_dict()))
    record = Record(card=card["id"], short=card["shortLink"], stage="impl", branch=branch,
                    integration_branch="kankan-agents")
    view = workflow.BranchView(project.paths.repo, project.paths.worktree_root)
    assert view.condition(card["shortLink"], record, "task") == ("branch_elsewhere", f"{branch} {where}")
    if case == "foreign":  # (the dispatcher's repairs prune a deleted worktree before its dispatch step)
        assert cycle(project).reasons[card["id"]] == "branch_elsewhere"


@pytest.mark.parametrize("kind", ["ordinary", "foreign", "locked", "symlink"])
def test_instance_cleanup_preserves_worktrees_git_does_not_authorize(project, posted, tmp_path, kind):
    name = "impl-claude-3"
    instances.create(project, name, CLAUDE)
    path = project.paths.worktree_root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    if kind == "locked":
        instances.ensure_worktree(project, name)
        gitutil.out(project.paths.repo, ["worktree", "lock", str(path)])
    elif kind == "foreign":
        gitutil.out(tmp_path, ["init", str(path)])
    elif kind == "symlink":
        target = tmp_path / "different-checkout"
        gitutil.out(project.paths.repo, ["worktree", "add", "--detach", str(target), "HEAD"])
        path.symlink_to(target, target_is_directory=True)
    else:
        path.mkdir()
        (path / "local-work").write_text("keep this")

    actor = dispatcher.occupy_lease(project)
    assert not dispatcher.remove_instance(project, actor, name)
    assert path.is_dir()
    assert project.refs.read(f"refs/agent-instances/{name}") is not None
    if kind in {"ordinary", "foreign", "symlink"}:
        with pytest.raises(KankanError):
            instances.ensure_worktree(project, name)


def test_cleanup_rechecks_occupation_before_worktree_removal(project, monkeypatch):
    from kankan import dirtyworktree

    name = "impl-claude-3"
    instances.create(project, name, CLAUDE)
    path = instances.ensure_worktree(project, name)
    actor = dispatcher.occupy_lease(project)
    real_check = dirtyworktree.check
    leases = []

    def check(*args, **kwargs):
        dirty = real_check(*args, **kwargs)
        leases.append(instances.occupy(project, name))
        return dirty

    monkeypatch.setattr(dirtyworktree, "check", check)
    try:
        assert not dispatcher.remove_instance(project, actor, name)
        assert path.is_dir()
    finally:
        for lease in leases:
            instances.release(project, lease)


def test_stale_question_marker_on_writable_branch_preserves_changes(project, posted):
    name = "impl-claude-3"
    instances.create(project, name, CLAUDE)
    path = instances.ensure_worktree(project, name)
    gitutil.out(path, ["checkout", "-b", "converted-card"])
    instancestate.update_state(project.paths, name, lambda state: setattr(state, "question_checkout", True))
    (path / "report.md").write_text("keep this")

    actor = dispatcher.occupy_lease(project)
    assert not dispatcher.remove_instance(project, actor, name)
    assert (path / "report.md").read_text() == "keep this"


def retired(project, name):
    """A cardless instance whose launcher ended after giving its card away (limit-reassign T§4): its state keeps the
    retirement marker of the old checkout."""
    instances.create(project, name, CLAUDE)
    worktree = instances.ensure_worktree(project, name)
    marker = {"branch": "26kankan-abcdefgh", "card": "c" * 24, "head": gitutil.rev(worktree, "HEAD"), "op": "0" * 16,
              "reflog": worktrees.reflog_length(worktree), "worktree": str(worktree)}
    instancestate.update_state(project.paths, name, lambda state: setattr(
        state, "limit_episode", {"id": "1" * 16, "retire": marker}))
    return worktree


def test_removal_drops_the_retirement_marker_of_an_instance_whose_launcher_ended(project, posted):
    """Limit-reassign F§5 test 8, T§4, agents T§6.6: nothing restarts a cardless instance stopped before its former conversation
    resumed, so the dispatcher's removal drops the marker and removes the clean old checkout."""
    worktree = retired(project, "impl-claude-3")
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is True
    assert not worktree.exists() and project.refs.read("refs/agent-instances/impl-claude-3") is None
    assert posted == []
    log = (project.paths.kankan_dir / "log.jsonl").read_text().splitlines()
    assert any(json.loads(line)["event"] == "limit_reassign_retirement_dropped" for line in log)


def test_removal_after_dropping_the_marker_keeps_a_dirty_old_checkout(project, posted):
    """Limit-reassign F§5 test 8: the removal neither detaches nor cleans the retired checkout: a file left there keeps it, A8 names that file
    (not the pending handover), and the instance goes once the file is gone."""
    worktree = retired(project, "impl-claude-3")
    (worktree / "left.txt").write_text("x")
    actor = dispatcher.occupy_lease(project)
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is False
    assert (worktree / "left.txt").exists()
    assert instancestate.load_state(project.paths, "impl-claude-3").limit_episode is None
    assert [(kind, instance) for kind, instance, _ in posted] == [("worktree_dirty", "impl-claude-3")]
    assert "left.txt" in posted[0][2]
    (worktree / "left.txt").unlink()
    assert dispatcher.remove_instance(project, actor, "impl-claude-3") is True
