"""``kankan reconcile`` of version 0.2 (operations technical §5.1; operations functional §10 tests 2, 6, 7 and 10;
workflow functional §15 test 33)."""
import contextlib
import fcntl
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from kankan import clock, gitutil, messages, procutil, stopall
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
    released = fake_trello.add_list(project.cfg.board_id, "Released")
    fake_trello.user_move(second["id"], released["id"])
    assert kinds(diag.reconcile(project), "unsatisfiable_dependency") == {missing["id"]}


def test_reconcile_reports_only_confirmed_problems_from_qualifying_attachments(project, fake_trello):
    lists = project.cfg.lists
    source = fake_trello.add_card(lists["review"], "Source")
    question = fake_trello.add_card(lists["impl"], "Question")
    fake_trello.user_label(question["id"], project.cfg.labels["question"])
    archived = fake_trello.add_card(lists["review"], "Archived work")
    fake_trello.user_archive(archived["id"])
    fake_trello.add_attachment(source["id"], archived["url"])
    blocker = fake_trello.add_card(lists["blocked"], "Ordinary wait")
    fake_trello.add_attachment(source["id"], blocker["url"])
    fake_trello.add_attachment(source["id"], "https://trello.com/c/KKKKKKKK", member_id=fake_trello.me["id"])
    fake_trello.add_attachment(question["id"], "https://trello.com/c/ZZZZZZZZ")
    fake_trello.add_attachment(source["id"], "https://trello.com/c/PENDING1")
    fake_trello.inject("GET", "/1/cards/PENDING1$", "500", times=10)
    issue, = [row for row in diag.reconcile(project) if row.kind == "unsatisfiable_dependency"]
    assert issue.subject == source["id"]
    assert issue.detail == f"{source['shortLink']} -> {archived['shortLink']}: archived_not_done"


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


# ---------------------------------------------------------------------- remedies (reconcile-fix T§2–§4)

REMEDY_PREFIX = "  → "


def dead_holder(project, fake, name, title, stage="impl", worktree=True):
    """A card in the ``stage`` list held by the dead instance ``name`` (a session whose launcher is gone); its worktree
    directory exists unless ``worktree`` is false, which makes the card stranded."""
    card = fake.add_card(project.cfg.lists[stage], title)
    instances.create(project, name, OPUS)
    lease_ref(project, instance_ref(name))
    if worktree:
        (project.paths.worktree_root / name).mkdir(parents=True, exist_ok=True)
    record(project, card, stage=stage, holder=name, held="active", holder_type=OPUS, assignment="a" * 16)
    return card


@contextlib.contextmanager
def dispatcher_running(project):
    """The project's dispatcher flock held: ``login.dispatcher_alive`` is true."""
    project.paths.kankan_dir.mkdir(parents=True, exist_ok=True)
    fd = os.open(project.paths.kankan_dir / "dispatcher.lock", os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        yield
    finally:
        os.close(fd)


def stop_recorded(project):
    stopall.record_path(project.paths).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(stopall.record_path(project.paths), {"autostart": False, "at": OLD})


def remedy_of(issues, kind, subject):
    return next(issue.remedy for issue in issues if issue.kind == kind and issue.subject == subject)


def test_remedy_start_kankan_groups_the_stopped_instances(project, fake_trello):
    """Reconcile-fix F§5 test 1: with kankan not running, two instances stopped by `kankan stop`, each holding a card,
    are printed together with their cards, followed once by a remedy that says to run `kankan start`; without a
    recorded stop it says `kankan up`; a second `--fix` repeats the same text and repairs nothing."""
    first = dead_holder(project, fake_trello, "impl-claude-1", "First held")
    second = dead_holder(project, fake_trello, "review-claude-1", "Second held", stage="review")
    stop_recorded(project)
    issues = diag.reconcile(project, fix=True)
    assert not [issue for issue in issues if issue.fixed]
    text = diag.issues_text(issues, fix=True)
    assert text.startswith("Nothing was repaired.")
    lines = text.splitlines()
    remedy_lines = [line for line in lines if line.startswith(REMEDY_PREFIX)]
    assert len(remedy_lines) == 1 and "kankan is not running" in remedy_lines[0] and "`kankan start`" in remedy_lines[0]
    assert lines.index(remedy_lines[0]) == len(lines) - 1  # one group: the remedy follows all four issues
    assert {issue.subject for issue in issues if issue.kind == "holder_not_alive"} == {first["id"], second["id"]}
    assert {issue.subject for issue in issues if issue.kind == "instance_dead"} == {"impl-claude-1", "review-claude-1"}
    assert diag.issues_text(diag.reconcile(project, fix=True), fix=True) == text  # forever the same, nothing changed
    stopall.record_path(project.paths).unlink()
    again = diag.issues_text(diag.reconcile(project), fix=False)
    assert "`kankan up`" in again and "`kankan start`" not in again


def test_remedy_with_the_dispatcher_running_and_given_up(project, fake_trello):
    """Reconcile-fix F§5 test 2: with the dispatcher running, a dead instance holding a card needs nothing; when the
    instance was given up after repeated failed starts, the remedy says to run `kankan up`."""
    card = dead_holder(project, fake_trello, "impl-claude-1", "Held")
    with dispatcher_running(project):
        issues = diag.reconcile(project)
        assert "nothing to do" in remedy_of(issues, "holder_not_alive", card["id"])
        assert "nothing to do" in remedy_of(issues, "instance_dead", "impl-claude-1")
        instances.write_proc(project, "impl-claude-1", reset=True, gave_up=True)
        issues = diag.reconcile(project)
        for kind, subject in (("holder_not_alive", card["id"]), ("instance_dead", "impl-claude-1")):
            remedy = remedy_of(issues, kind, subject)
            assert "gave up restarting impl-claude-1" in remedy and "`kankan up`" in remedy


def test_remedy_recover_release_and_stranded(project, fake_trello):
    """Reconcile-fix F§5 test 3: an `unavailable` instance names `kankan instance recover <instance> --kill` (and
    starting kankan when it is not running); a card held by an instance that no longer exists names `kankan reset
    <short>`; a card held by a dead instance whose worktree is gone gets the repair remedy on both of its lines in
    report mode."""
    held = dead_holder(project, fake_trello, "impl-claude-1", "Held by a survivor's instance")
    survivor = subprocess.Popen(["sleep", "1000"])
    try:
        instances.write_proc(project, "impl-claude-1", reset=True)
        data = instances.read_proc(project, "impl-claude-1")
        data["unavailable"] = [{"pid": survivor.pid, "start": procutil.start_time(survivor.pid)}]
        instances.proc_path(project.paths, "impl-claude-1").write_text(json.dumps(data))
        gone = fake_trello.add_card(project.cfg.lists["impl"], "Held by nobody")
        (project.paths.worktree_root / "impl-claude-5").mkdir(parents=True, exist_ok=True)
        record(project, gone, stage="impl", holder="impl-claude-5", held="active", holder_type=OPUS,
               assignment="b" * 16)
        lost = dead_holder(project, fake_trello, "review-claude-1", "Worktree lost", stage="review", worktree=False)
        issues = diag.reconcile(project)
        recover = remedy_of(issues, "holder_not_alive", held["id"])
        assert "`kankan instance recover impl-claude-1 --kill`" in recover and "`kankan up`" in recover
        assert remedy_of(issues, "instance_unavailable", "impl-claude-1") == recover
        release = remedy_of(issues, "holder_not_alive", gone["id"])
        assert f"`kankan reset {gone['shortLink']}`" in release and "no instance impl-claude-5" in release
        assert remedy_of(issues, "holder_not_alive", lost["id"]) == messages.RECONCILE_REMEDY_FIX
        assert remedy_of(issues, "stranded_card", lost["id"]) == messages.RECONCILE_REMEDY_FIX
        with dispatcher_running(project):
            assert "`kankan up`" not in remedy_of(diag.reconcile(project), "instance_unavailable", "impl-claude-1")
    finally:
        survivor.kill()
        survivor.wait()


def test_fix_prints_what_remains_and_ends_clean(project, fake_trello):
    """Reconcile-fix F§5 test 4: `--fix` removing a stale title prefix prints the `fixed` line and does not list the
    stale prefix again; with nothing remaining it ends with "No issues remain."; having repaired nothing it says
    "Nothing was repaired."."""
    card = fake_trello.add_card(project.cfg.lists["review"], "\U0001F477 Left by a stopped reviewer")
    record(project, card, stage="review")
    issues = diag.reconcile(project, fix=True)
    text = diag.issues_text(issues, fix=True)
    assert text.splitlines() == [f"fixed stale_prefix_removed: {card['id']} — instance prefix removed",
                                 "No issues remain."]
    held = dead_holder(project, fake_trello, "impl-claude-1", "Held")
    text = diag.issues_text(diag.reconcile(project, fix=True), fix=True)
    assert text.startswith("Nothing was repaired.\nholder_not_alive: " + held["id"])
    assert "fixed " not in text and "No issues remain." not in text


def test_report_mode_remedies(project, fake_trello):
    """Reconcile-fix F§5 test 5: report mode prints the repair remedy under a stale title prefix, and a `Done` card
    without a merge gets the remedy that says to move it back to `Integration` or into `Done` by hand."""
    lists = project.cfg.lists
    stale = fake_trello.add_card(lists["review"], "\U0001F477 Left by a stopped reviewer")
    record(project, stale, stage="review")
    unmerged = fake_trello.add_card(lists["review"], "No merge")
    project.trello.move_card(unmerged["id"], lists["done"])
    issues = diag.reconcile(project)
    assert remedy_of(issues, "stale_prefix", stale["id"]) == messages.RECONCILE_REMEDY_FIX
    assert remedy_of(issues, "done_without_merge", unmerged["id"]) == messages.RECONCILE_REMEDY_DONE_WITHOUT_MERGE
    assert "`kankan reconcile --fix` repairs it" in diag.issues_text(issues)
    assert "move the card back to Integration" in diag.issues_text(issues)


def test_json_gives_every_issue_a_remedy(project, fake_trello, capsys):
    """Reconcile-fix F§5 test 6: `kankan reconcile --json` gives every issue a remedy and keeps `kind`, `subject`,
    `detail` and `fixed`."""
    dead_holder(project, fake_trello, "impl-claude-1", "Held")
    stale = fake_trello.add_card(project.cfg.lists["review"], "\U0001F477 Left by a stopped reviewer")
    record(project, stale, stage="review")
    code = v2_cli.main(["reconcile", "--json"])
    out, err = capsys.readouterr()
    assert code == 0, err
    data = json.loads(out)["data"]
    assert len(data) >= 3
    for issue in data:
        assert {"kind", "subject", "detail", "fixed", "remedy"} <= set(issue) and issue["fixed"] is False
        assert issue["remedy"]
    capsys.readouterr()
    code = v2_cli.main(["reconcile", "--fix"])
    out, err = capsys.readouterr()
    assert code == 0, err
    assert "fixed stale_prefix_removed" in out and REMEDY_PREFIX in out


def stranded_card(project, fake):
    return dead_holder(project, fake, "review-claude-1", "Worktree lost", stage="review", worktree=False)


def test_failed_repair_skipped_because_the_card_moved(project, fake_trello, monkeypatch):
    """Reconcile-fix T§2, F§2 last row: a stranded card the user moved while `--fix` ran is skipped, and the remaining
    issues say why."""
    card = stranded_card(project, fake_trello)
    original = project.board.card
    calls = []

    def moved_meanwhile(card_id, *args, **kwargs):
        if not calls:
            calls.append(card_id)
            fake_trello.user_move(card_id, project.cfg.lists["impl"])  # still a phase list
        return original(card_id, *args, **kwargs)

    monkeypatch.setattr(project.board, "card", moved_meanwhile)
    issues = diag.reconcile(project, fix=True)
    assert calls and not [issue for issue in issues if issue.kind == "stranded_card_moved"]
    remedies = {issue.remedy for issue in issues if issue.subject == card["id"] and not issue.fixed}
    assert remedies == {"the repair was skipped: the card moved meanwhile; run `kankan reconcile --fix` again"}


def test_failed_repair_refused_by_trello(project, fake_trello):
    """Reconcile-fix T§2, F§2 last row: a move Trello refuses leaves the stranded card with a remedy that gives
    Trello's refusal."""
    card = stranded_card(project, fake_trello)
    fake_trello.inject("PUT", f"^/1/cards/{card['id']}$", "400", times=10)
    issues = diag.reconcile(project, fix=True)
    remedies = {issue.remedy for issue in issues if issue.subject == card["id"] and not issue.fixed}
    assert remedies and all(remedy.startswith("the repair failed: Trello refused:") for remedy in remedies)
    assert all(remedy.endswith("run `kankan reconcile --fix` again") for remedy in remedies)


def test_a_repair_without_a_known_reason_points_to_the_audit_log(project, fake_trello, monkeypatch):
    """Reconcile-fix F§2 last row: a repair that leaves its issue with no reason known says to see the audit log."""
    from kankan import dispatcher
    card = fake_trello.add_card(project.cfg.lists["review"], "\U0001F477 Left by a stopped reviewer")
    record(project, card, stage="review")
    monkeypatch.setattr(dispatcher, "remove_stale_prefixes", lambda *args, **kwargs: [])
    issues = diag.reconcile(project, fix=True)
    assert remedy_of(issues, "stale_prefix", card["id"]) == \
        "the repair failed: see the audit log; run `kankan reconcile --fix` again"


def test_every_reported_kind_has_an_explicit_remedy():
    """Reconcile-fix T§3: every kind of issue `_detect` can emit is worded by `_remedies` (no kind falls to the
    unknown remedy)."""
    source = Path(diag.__file__).read_text()
    emitted = set(re.findall(r'Issue\("([a-z_]+)", [^\n]*', source))
    emitted |= {"instance_dead", "instance_unavailable"}  # Issue(f"instance_{state}", ...)
    fixed = set(re.findall(r'Issue\(f?"([a-z_{}]+)"[^\n]*True\)', source))
    fixed |= {"stranded_card_moved", "record_{event.kind}"}
    emitted = {kind for kind in emitted if kind not in fixed and "{" not in kind}
    assert emitted - set(diag.REMEDY_KINDS) == set(), emitted - set(diag.REMEDY_KINDS)
    assert set(diag.REMEDY_KINDS) <= emitted | {"holder_not_alive"}


@pytest.mark.parametrize("fix", [False, True])
def test_remedies_word_every_listed_kind(project, fix):
    """Reconcile-fix T§3: `_remedies` words every kind of `REMEDY_KINDS` itself, none falling to the unknown remedy,
    in report mode and after `--fix`."""
    holder_kinds = {"holder_not_alive", "record_list_mismatch", "record_of_gone_card", "reassignment_pending",
                    "instance_dead", "instance_unavailable"}
    issues = [diag.Issue(kind, "c1", "detail", instance="impl-claude-1" if kind in holder_kinds else None)
              for kind in sorted(diag.REMEDY_KINDS)]
    liveness = {"impl-claude-1": "dead"}
    diag._remedies(project, diag._Detected(issues, {"c1": "short1"}, liveness), fix, {})
    for issue in issues:
        assert issue.remedy and issue.remedy != messages.RECONCILE_REMEDY_UNKNOWN, issue


def test_reconcile_reports_and_removes_leftover_prefixes_in_done_and_blocked(project, fake_trello):
    """done-prefix F§4 checks 4 and 5: `Done` and `Blocked` leftovers are reported, then removed by `--fix` without
    moving or commenting on the cards; `✅ ` and the user's lists keep their titles."""
    lists = project.cfg.lists
    done = fake_trello.add_card(lists["done"], "\U0001F477 A")
    blocked = fake_trello.add_card(lists["blocked"], "\u26aa B")
    both = fake_trello.add_card(lists["done"], "\u2705 \U0001F477 E")
    marked = fake_trello.add_card(lists["done"], "\u2705 C")
    mine = fake_trello.add_list(project.cfg.board_id, "Mine")
    user_card = fake_trello.add_card(mine["id"], "\U0001F477 D")
    stale = {done["id"], blocked["id"], both["id"]}
    assert kinds(diag.reconcile(project), "stale_prefix") == stale
    fixed = diag.reconcile(project, fix=True)
    assert kinds(fixed, "stale_prefix_removed") == stale
    cards = fake_trello.state["cards"]
    assert [cards[c["id"]]["name"] for c in (done, blocked, both, marked, user_card)] == \
        ["A", "B", "\u2705 E", "\u2705 C", "\U0001F477 D"]
    assert (cards[done["id"]]["idList"], cards[blocked["id"]]["idList"]) == (lists["done"], lists["blocked"])
    assert not any(fake_trello.card_comments(c["id"]) for c in (done, blocked, both))
    assert not kinds(diag.reconcile(project, fix=True), "stale_prefix_removed")


def test_reconcile_ignores_waiting_prefix_in_phase_lists(project, fake_trello):
    """waiting-prefix F§4, F§6 test 14, T§5: `🚦 ` in `Analysis` (with or without a local record, and while kankan is
    stopped) is reported as neither `stale_prefix` nor `stranded_card`, and `--fix` leaves it alone."""
    lists = project.cfg.lists
    without_record = fake_trello.add_card(lists["analysis"], "\U0001F6A6 A")
    with_record = fake_trello.add_card(lists["analysis"], "\U0001F6A6 B")
    record(project, with_record, stage="analysis")
    stop_recorded(project)
    issues = diag.reconcile(project)
    for card in (without_record, with_record):
        assert card["id"] not in kinds(issues, "stale_prefix")
        assert card["id"] not in kinds(issues, "stranded_card")
    fixed = diag.reconcile(project, fix=True)
    for card in (without_record, with_record):
        assert card["id"] not in kinds(fixed, "stale_prefix_removed")
        assert card["id"] not in kinds(fixed, "stranded_card_moved")
        assert not fake_trello.card_comments(card["id"])
    assert fake_trello.state["cards"][without_record["id"]]["idList"] == lists["analysis"]
    assert fake_trello.state["cards"][with_record["id"]]["idList"] == lists["analysis"]
    assert fake_trello.state["cards"][without_record["id"]]["name"] == "\U0001F6A6 A"
    assert fake_trello.state["cards"][with_record["id"]]["name"] == "\U0001F6A6 B"


def test_reconcile_ignores_waiting_prefix_in_normalization(git_repo, fake_trello, monkeypatch):
    """waiting-prefix F§4, T§5: `🚦 ` in `Normalization` is reported as neither `stale_prefix` nor `stranded_card`,
    and `--fix` leaves its list and title unchanged with no comments."""
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=True)
    monkeypatch.chdir(git_repo)
    norm_list = project.cfg.lists["normalization"]
    norm_card = fake_trello.add_card(norm_list, "\U0001F6A6 N")
    issues = diag.reconcile(project)
    assert norm_card["id"] not in kinds(issues, "stale_prefix")
    assert norm_card["id"] not in kinds(issues, "stranded_card")
    fixed = diag.reconcile(project, fix=True)
    assert norm_card["id"] not in kinds(fixed, "stale_prefix_removed")
    assert norm_card["id"] not in kinds(fixed, "stranded_card_moved")
    assert not fake_trello.card_comments(norm_card["id"])
    assert fake_trello.state["cards"][norm_card["id"]]["idList"] == norm_list
    assert fake_trello.state["cards"][norm_card["id"]]["name"] == "\U0001F6A6 N"


def test_reconcile_reports_and_removes_waiting_prefix_in_blocked_and_done(project, fake_trello):
    """waiting-prefix F§4, F§6 tests 13 and 15, T§5: leftover `🚦 ` (alone or stacked with `✅ ` or an instance
    prefix) in `Blocked` and `Done` is reported as `stale_prefix` and repaired by `--fix` while keeping `✅ `; user
    lists and the `kankan` list are untouched."""
    lists = project.cfg.lists
    blocked = fake_trello.add_card(lists["blocked"], "\U0001F6A6 A")
    done = fake_trello.add_card(lists["done"], "\U0001F6A6 B")
    norm_wait = fake_trello.add_card(lists["done"], "\u2705 \U0001F6A6 E")
    wait_norm = fake_trello.add_card(lists["done"], "\U0001F6A6 \u2705 F")
    work_wait = fake_trello.add_card(lists["done"], "\U0001F477 \U0001F6A6 G")
    mine = fake_trello.add_list(project.cfg.board_id, "Mine")
    user_card = fake_trello.add_card(mine["id"], "\U0001F6A6 D")
    kankan_card = fake_trello.add_card(lists["kankan"], "\U0001F6A6 D")
    repaired = (blocked, done, norm_wait, wait_norm, work_wait)
    stale = {c["id"] for c in repaired}
    assert kinds(diag.reconcile(project), "stale_prefix") == stale
    fixed = diag.reconcile(project, fix=True)
    assert kinds(fixed, "stale_prefix_removed") == stale
    cards = fake_trello.state["cards"]
    assert [cards[c["id"]]["name"] for c in (*repaired, user_card, kankan_card)] == \
        ["A", "B", "\u2705 E", "\u2705 F", "G", "\U0001F6A6 D", "\U0001F6A6 D"]
    assert cards[blocked["id"]]["idList"] == lists["blocked"]
    assert all(cards[c["id"]]["idList"] == lists["done"] for c in (done, norm_wait, wait_norm, work_wait))
    assert cards[user_card["id"]]["idList"] == mine["id"]
    assert cards[kankan_card["id"]]["idList"] == lists["kankan"]
    assert not any(fake_trello.card_comments(c["id"]) for c in repaired)
    assert not kinds(diag.reconcile(project, fix=True), "stale_prefix_removed")
