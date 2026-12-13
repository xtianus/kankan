"""``kankan reconcile`` of version 0.2 (operations technical §5.1; operations functional §10 tests 2, 6, 7 and 10;
workflow functional §15 test 33)."""
import json

import pytest

from kankan import clock, gitutil
from kankan.boardreader import LIVE, max_age
from kankan.config import atomic_write_json
from kankan.refstore import card_ref, instance_ref
from kankan import (boardsettings, cardsections_feedback, controlcards, diag, dispatcherstate, ibranches, instances,
                       instancestate, teamreview)
from kankan import cli as v2_cli
from kankan.cards import Record
from tests.helpers import bind_project, lease_ref

OPUS = "claude-opus55-medium"
OLD = "2026-11-01T10:00:00Z"  # more than 7 days before the tests' clock
RECENT = None  # replaced by "now" in the tests


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    monkeypatch.chdir(git_repo)
    return project


def add_label(fake, card, label_id):
    with fake.lock:
        fake.state["cards"][card["id"]].setdefault("idLabels", []).append(label_id)


def new_label(fake, project, name):
    return fake.add_label(project.cfg.board_id, name, "purple")["id"]


def commit_on(repo, branch, message, *, merge_of=None):
    """A commit on ``branch`` (a merge of a side commit when ``merge_of`` is true), bypassing kankan."""
    tip = gitutil.rev(repo, f"refs/heads/{branch}")
    tree = gitutil.out(repo, ["rev-parse", f"{tip}^{{tree}}"]).strip()
    parents = ["-p", tip]
    if merge_of:
        side = gitutil.out(repo, ["commit-tree", tree, "-p", tip, "-m", "side"]).strip()
        parents += ["-p", side]
    commit = gitutil.out(repo, ["commit-tree", tree, *parents, "-m", message]).strip()
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", commit])
    return commit


def card_merge(repo, branch, short):
    return commit_on(repo, branch, f"Merge card {short}\n\nKankan-Card: {short}\nKankan-Tested: abc\n", merge_of=True)


def owned(project, branch):
    tip = gitutil.rev(project.paths.repo, "refs/heads/kankan-agents")
    assert ibranches.create(project.refs, branch, tip, [])


def record(project, card, **fields):
    value = Record(card=card["id"], short=card["shortLink"], **fields)
    project.refs.create(card_ref(card["id"]), project.refs.write_blob(value.to_dict()))
    return value


def kinds(issues, kind):
    return {issue.subject for issue in issues if issue.kind == kind}


def test_reconcile_done_without_merge_except_user_closed_and_question(project, fake_trello):
    """Operations F§10 test 6, T§5.1; workflow F§15 test 33: a card kankan moved to `Done` without a `Kankan-Card`
    merge in its integration branch is reported (the record's branch, else its `integration:` label, else the
    default; a deleted `integration:` branch falls back to `git log --grep` on the default branch); question cards,
    cards the user closed, control cards and cards merged into their own `integration:` branch are not. `Answer
    needed`/`Error` older than 7 days are reported from every state file while the card carries them, and a commit
    kankan did not make on an owned `integration:` branch. Asked to repair, the record of an archived released card is
    deleted."""
    repo, lists, labels = project.paths.repo, project.cfg.lists, project.cfg.labels
    cmsfix = new_label(fake_trello, project, "integration:26-cmsfix")
    gone_label = new_label(fake_trello, project, "integration:26-gone")
    owned(project, "26-cmsfix")
    owned(project, "26-gone")

    def done_card(name, by_user=False, label=None):
        card = fake_trello.add_card(lists["review"], name)
        if label:
            add_label(fake_trello, card, label)
        if by_user:
            fake_trello.user_move(card["id"], lists["done"])
        else:
            project.trello.move_card(card["id"], lists["done"])
        return card

    unmerged = done_card("No merge")
    closed = done_card("Closed by the user", by_user=True)
    question = done_card("A question", label=labels["question"])
    merged = done_card("Merged")
    card_merge(repo, "kankan-agents", merged["shortLink"])
    in_branch = done_card("Merged into its branch", label=cmsfix)
    card_merge(repo, "26-cmsfix", in_branch["shortLink"])
    branch_unmerged = done_card("Not merged into its branch", label=cmsfix)
    deleted_merged = done_card("Branch deleted, merge in default", label=gone_label)
    deleted_unmerged = done_card("Branch deleted, no merge", label=gone_label)
    card_merge(repo, "kankan-agents", deleted_merged["shortLink"])
    gitutil.out(repo, ["branch", "-D", "26-gone"])
    control = done_card("Control card of 26-cmsfix")
    controlcards.save(project.paths, {"cards": {"26-cmsfix": control["id"]}})

    # foreign commits on an owned integration: branch; kankan's merges and a reopen merge are not
    foreign = commit_on(repo, "26-cmsfix", "hand-made fix")
    commit_on(repo, "26-cmsfix", "Reopen 26-cmsfix", merge_of=True)

    # labels older than 7 days, from each state that records them
    stale = {}
    for name, label in (("dispatcher", labels["error"]), ("instance", labels["answer_needed"]),
                        ("settings", labels["error"]), ("sections", labels["error"]), ("recent", labels["error"]),
                        ("removed", labels["error"])):
        card = fake_trello.add_card(lists["impl"], f"Old label: {name}")
        if name != "removed":
            add_label(fake_trello, card, label)
        stale[name] = card
    recent = clock.iso(clock.now())
    dispatcherstate.update(project.paths, lambda state: state.label_causes.update({
        stale["dispatcher"]["id"]: {labels["error"]: {"cause": "integration_label", "at": OLD}},
        stale["recent"]["id"]: {labels["error"]: {"cause": "integration_label", "at": recent}},
        stale["removed"]["id"]: {labels["error"]: {"cause": "integration_label", "at": OLD}}}))
    instances.create(project, "impl-claude-1", OPUS)
    instancestate.update_state(project.paths, "impl-claude-1", lambda state: state.label_causes.update({
        stale["instance"]["id"]: {labels["answer_needed"]: {"cause": "ask", "at": OLD}}}))
    settings = boardsettings.load(project)
    settings.cards[stale["settings"]["id"]] = {"key": "impl", "invalid": True, "owned_error": True, "error_at": OLD}
    boardsettings._save(project, settings)
    cardsections_feedback.save(project.paths, {"cards": {stale["sections"]["id"]: {
        "report": "bad heading", "at": OLD, "fingerprint": None, "state": "reported", "pending": [],
        "owned_error": True, "error_write_started": True, "error_confirmed": True}}})

    issues = diag.reconcile(project)
    assert kinds(issues, "done_without_merge") == {unmerged["id"], branch_unmerged["id"], deleted_unmerged["id"]}
    detail = next(issue.detail for issue in issues if issue.subject == branch_unmerged["id"])
    assert "26-cmsfix" in detail
    assert kinds(issues, "old_label") == {stale[name]["id"] for name in ("dispatcher", "instance", "settings",
                                                                          "sections")}
    foreign_issues = [issue for issue in issues if issue.kind == "foreign_commit"]
    assert [issue.subject for issue in foreign_issues] == ["26-cmsfix"] and foreign[:12] in foreign_issues[0].detail
    for card in (closed, question, merged, in_branch, deleted_merged, control):
        assert card["id"] not in {issue.subject for issue in issues}

    # repair: the record of an archived released card is deleted
    archived = fake_trello.add_card(lists["impl"], "Archived")
    record(project, archived, stage="impl")
    with fake_trello.lock:
        fake_trello.state["cards"][archived["id"]]["closed"] = True
    issues = diag.reconcile(project)
    assert archived["id"] in kinds(issues, "record_of_gone_card")
    fixed = diag.reconcile(project, fix=True)
    assert archived["id"] in {issue.subject for issue in fixed if issue.fixed}
    assert project.refs.read(card_ref(archived["id"])) is None


def test_reconcile_fix_moves_stranded_to_analysis(project, fake_trello, capsys):
    """Operations F§10 test 2 (the reconcile part), F§5.1, T§5.1: a phase-list card with another clone's instance
    prefix and no local record, a card held by a dead instance whose worktree is gone, and a `Blocked` card kankan
    blocked in another clone are reported; `--fix` moves them to the top of `Analysis` with one comment each, removes
    the prefix, releases the local record; a card the user dragged into `Blocked` by hand is left alone; leftover
    `teamreview-*` worktrees are removed."""
    lists = project.cfg.lists
    first = fake_trello.add_card(lists["analysis"], "Already in Analysis")
    other_clone = fake_trello.add_card(lists["impl"], "\U0001F477 Other clone's card")
    lost = fake_trello.add_card(lists["review"], "Dead holder")
    instances.create(project, "review-claude-1", OPUS)
    lease_ref(project, instance_ref("review-claude-1"))  # a session whose launcher is gone: dead
    record(project, lost, stage="review", holder="review-claude-1", held="active", holder_type=OPUS,
           assignment="a" * 16)
    blocked_elsewhere = fake_trello.add_card(lists["blocked"], "Blocked in the other clone")
    project.trello.add_comment(blocked_elsewhere["id"], "kankan: impl-claude-3 blocked this card during "
                               "implementation: conflict", "block-x")
    by_hand = fake_trello.add_card(lists["blocked"], "Dragged by hand")
    instances.ensure_worktree(project, "impl-claude-7")
    leftover = teamreview.snapshot(project, "impl-claude-7")

    issues = diag.reconcile(project)
    assert kinds(issues, "stranded_card") == {other_clone["id"], lost["id"], blocked_elsewhere["id"]}
    assert other_clone["id"] in kinds(issues, "stale_prefix")
    assert lost["id"] in kinds(issues, "holder_not_alive")

    code = v2_cli.main(["reconcile", "--fix", "--json"])
    out, err = capsys.readouterr()
    assert code == 0, err
    fixed = {(issue["kind"], issue["subject"]) for issue in json.loads(out)["data"] if issue["fixed"]}
    for card in (other_clone, lost, blocked_elsewhere):
        assert ("stranded_card_moved", card["id"]) in fixed
        assert fake_trello.state["cards"][card["id"]]["idList"] == lists["analysis"]
        assert len([c for c in fake_trello.card_comments(card["id"]) if "back to the top of Analysis" in c]) == 1
    analysis = sorted((c for c in fake_trello.state["cards"].values() if c["idList"] == lists["analysis"]),
                      key=lambda c: c["pos"])
    assert analysis[-1]["id"] == first["id"]  # moved to the top
    assert fake_trello.state["cards"][other_clone["id"]]["name"] == "Other clone's card"
    value = project.refs.read(card_ref(lost["id"]))
    assert value is not None and value.meta.get("holder") is None and value.meta["stage"] == "analysis"
    assert fake_trello.state["cards"][by_hand["id"]]["idList"] == lists["blocked"]
    assert ("teamreview_worktree_removed", "teamreview-impl-claude-7") in fixed and not leftover.exists()

    # a second repair finds nothing left to move and posts no second comment
    assert not kinds(diag.reconcile(project, fix=True), "stranded_card_moved")
    assert len([c for c in fake_trello.card_comments(other_clone["id"]) if "back to the top" in c]) == 1


def test_reconcile_reports_missing_and_cyclic_dependencies(project, fake_trello):
    """Workflow F§9.3, F§15 test 17: a dependency on a card that does not exist and a cycle of dependencies are
    reported; a dependency in `Done` is not."""
    lists = project.cfg.lists
    missing = fake_trello.add_card(lists["impl"], "Depends on a missing card")
    fake_trello.add_attachment(missing["id"], "https://trello.com/c/ZZZZZZZZ")
    first = fake_trello.add_card(lists["impl"], "First of a cycle")
    second = fake_trello.add_card(lists["analysis"], "Second of a cycle")
    fake_trello.add_attachment(first["id"], f"https://trello.com/c/{second['shortLink']}")
    fake_trello.add_attachment(second["id"], f"https://trello.com/c/{first['shortLink']}")
    done = fake_trello.add_card(lists["done"], "Done")
    satisfied = fake_trello.add_card(lists["impl"], "Depends on a finished card")
    fake_trello.add_attachment(satisfied["id"], f"https://trello.com/c/{done['shortLink']}")
    found = kinds(diag.reconcile(project), "unsatisfiable_dependency")
    assert missing["id"] in found and first["id"] in found and satisfied["id"] not in found


def test_reconcile_fix_removes_a_stale_instance_prefix(project, fake_trello):
    """Workflow F§4.6, F§15 test 24: an instance prefix on a phase-list card with a local record and no running
    holder is reported; `--fix` removes only the prefix, leaving the card in its list without a comment, and a second
    repair finds nothing."""
    lists = project.cfg.lists
    working = fake_trello.add_card(lists["review"], "\U0001F477 Left by a stopped reviewer")
    record(project, working, stage="review")
    waiting = fake_trello.add_card(lists["impl"], "⚪ Left by a stopped implementer")
    record(project, waiting, stage="impl")
    stale = {working["id"], waiting["id"]}
    issues = diag.reconcile(project)
    assert kinds(issues, "stale_prefix") == stale and not kinds(issues, "stranded_card") & stale
    fixed = diag.reconcile(project, fix=True)
    assert kinds(fixed, "stale_prefix_removed") == stale
    cards = fake_trello.state["cards"]
    assert cards[working["id"]]["name"] == "Left by a stopped reviewer"
    assert cards[waiting["id"]]["name"] == "Left by a stopped implementer"
    assert (cards[working["id"]]["idList"], cards[waiting["id"]]["idList"]) == (lists["review"], lists["impl"])
    assert not fake_trello.card_comments(working["id"]) and not fake_trello.card_comments(waiting["id"])
    assert not kinds(diag.reconcile(project, fix=True), "stale_prefix_removed")


def test_reconcile_leaves_a_normalized_card_the_user_moved(project, fake_trello):
    """Workflow F§5.1, T§6: a normalized card the user drags from `Normalization` into a phase list keeps its `✅ `
    mark until the dispatcher sees it, with no record: it is not stranded, has no stale instance prefix, and
    `--fix` neither moves it nor comments on it."""
    lists = project.cfg.lists
    moved = fake_trello.add_card(lists["impl"], "\u2705 Normalized and moved by the user")
    issues = diag.reconcile(project)
    assert moved["id"] not in kinds(issues, "stranded_card")
    assert moved["id"] not in kinds(issues, "stale_prefix")
    fixed = diag.reconcile(project, fix=True)
    assert moved["id"] not in kinds(fixed, "stranded_card_moved")
    assert fake_trello.state["cards"][moved["id"]]["idList"] == lists["impl"]
    assert not [c for c in fake_trello.card_comments(moved["id"]) if "back to the top" in c]


def test_next_command_sees_user_and_kankan_moves(project, fake_trello, monkeypatch, capsys):
    """Operations F§10 test 7, F§6: after the user moves a card, the next command sees its new list even when the
    board cache holds an older read; after kankan moves a card, later reads (the dispatcher's cached ones included)
    see the new list."""
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    lists = project.cfg.lists
    card = fake_trello.add_card(lists["impl"], "Moved")
    record(project, card, stage="impl", updated=OLD)
    poll = max_age(3600)
    assert project.board.snapshot(poll).cards[card["id"]].list_id == lists["impl"]  # the cache holds this read
    fake_trello.user_move(card["id"], lists["review"])  # no write mark: only a live read sees it
    assert project.board.snapshot(poll).cards[card["id"]].list_id == lists["impl"]
    code = v2_cli.main(["reconcile", "--json"])
    out, err = capsys.readouterr()
    assert code == 0, err
    mismatch = [issue for issue in json.loads(out)["data"] if issue["kind"] == "record_list_mismatch"]
    assert [issue["subject"] for issue in mismatch] == [card["id"]] and "Review" in mismatch[0]["detail"]
    project.trello.move_card(card["id"], lists["integration"])  # kankan's own move marks the cache
    assert project.board.snapshot(poll).cards[card["id"]].list_id == lists["integration"]
    assert project.board.card(card["id"], LIVE).list_id == lists["integration"]
