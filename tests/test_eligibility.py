"""Eligibility (workflow technical §5.4): the ten rules in their order, dependencies (workflow functional §15 tests 16,
17) and cards waiting for approval (§7.3, §8.2)."""
from datetime import datetime, timedelta, timezone

import pytest

from kankan import gitutil
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref
from kankan.trello import TrelloClient
from kankan import analysis, boardsettings, checklists, controlcards, dispatcher, workflow
from kankan.cards import Record
from kankan.config import save_config
from tests.helpers import bind_project

AGENTS = {"phases": {
    "analysis": [{"type": "claude-opus55-high", "max": 1}],
    "impl": [{"type": "claude-opus55-medium", "max": 1}],
    "review": [{"type": "codex-gpt61sol-high", "max": 1}],
    "integration": [{"type": "claude-opus55-medium", "max": 1}]}}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    project.cfg.agents = AGENTS
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


def store(project, record):
    oid = project.refs.write_blob(record.to_dict())
    current = project.refs.read(card_ref(record.card))
    if current is None:
        project.refs.create(card_ref(record.card), oid)
    else:
        assert project.refs.update(card_ref(record.card), oid, current.oid)


def decide(project, card_id, phase="impl"):
    snap = project.board.snapshot(LIVE)
    ctx = dispatcher.context(project, snap)
    card = snap.cards.get(card_id) or project.board.card(card_id, LIVE)
    result = dispatcher.decide(card, phase, ctx).result
    return result if isinstance(result, str) else result.name


def plan_branch(project, short, files):
    """A card branch whose committed plan lists ``files`` as affected files."""
    repo = project.paths.repo
    branch = f"26kankan-{short}"
    gitutil.out(repo, ["branch", branch, "kankan-agents"])
    tree = gitutil.out(repo, ["mktree"], input=f"100644 blob {gitutil.out(repo, ['hash-object', '-w', '--stdin'], input='## Affected files\n' + ''.join(f'- {f}\n' for f in files))}\tplan.md\n")
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", branch, "-m", "plan"])
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", commit])
    return branch


def tick(project, card_id, checklist, item, ticked=True):
    found = project.trello.create_checklist(card_id, checklist)
    project.trello.create_check_item(found.id, item, ticked, card_id=card_id)


def blocked_worktree(project, short):
    path = project.paths.worktree_root / f"blocked-{short}"
    gitutil.out(project.paths.repo, ["worktree", "add", "--detach", str(path), "kankan-agents"])
    (path / "conflict.txt").write_text("unresolved\n")


def test_eligibility_reason_order(project, fake):
    """Each row breaks one rule (and, applied together with the later rows, every later rule): the reason given is
    always the earliest broken rule, in the order of workflow T§5.4."""
    impl = project.cfg.lists["impl"]
    started = fake.add_card(impl, "Started")
    store(project, Record(card=started["id"], short=started["shortLink"], stage="impl", claim_order=1,
                          branch=plan_branch(project, started["shortLink"], ["kankan/*.py"]), plan={"path": "plan.md"},
                          integration_branch="kankan-agents"))
    other = fake.add_card(impl, "Dependency, still in Implementation")

    def held(card, record):
        record["held"] = "assigned"
        record["holder"] = "impl-claude-1"

    def hold(card, record):
        fake.user_label(card["id"], project.cfg.labels["hold"])

    def no_description(card, record):
        fake.state["cards"][card["id"]]["desc"] = ""

    def invalid_headings(card, record):
        fake.state["cards"][card["id"]]["desc"] = "Spec.\n\n## agent: cluade\nDo it.\n"

    def integration_label(card, record):
        label = fake.add_label(project.cfg.board_id, "integration:main", "purple")
        fake.user_label(card["id"], label["id"])

    def dependency(card, record):
        fake.add_attachment(card["id"], f"https://trello.com/c/{other['shortLink']}")

    def merge_open(card, record):
        blocked_worktree(project, card["shortLink"])

    def overlaps(card, record):
        record["branch"] = plan_branch(project, card["shortLink"], ["kankan/launcher.py"])
        record["plan"] = {"path": "plan.md", **record.get("plan", {})}

    def awaiting(card, record):
        record["plan"] = {"path": "plan.md", "revised": True, "revised_approved": False,
                          "approval_requested_at": datetime.now(timezone.utc).isoformat()}

    def types(card, record):
        tick(project, card["id"], checklists.WORKFLOW, "only use codex for implementation")

    rows = [(held, workflow.HELD), (hold, "hold"), (no_description, "no_description"),
            (invalid_headings, "invalid_headings"), (integration_label, "integration_label"),
            (dependency, "dependency"), (merge_open, "merge not completed"),
            (overlaps, f"overlaps {started['shortLink']}"), (awaiting, "awaiting approval"),
            (types, dispatcher.UNAVAILABLE)]
    for index, (_, expected) in enumerate(rows):
        card = fake.add_card(impl, f"Card {index}")
        record = {}
        for breaker, _ in reversed(rows[index:]):
            breaker(card, record)
        if record:
            store(project, Record(card=card["id"], short=card["shortLink"], stage="impl", **record))
        assert decide(project, card["id"]) == expected, expected
    plain = fake.add_card(impl, "Plain")
    assert decide(project, plain["id"]) == "claude-opus55-medium"


def test_control_card_and_complete_analysis_never_dispatched(project, fake):
    control = fake.add_card(project.cfg.lists["impl"], "Integration cms")
    controlcards.save(project.paths, {"cards": {"cms": control["id"]}, "handled": []})
    assert decide(project, control["id"]) == workflow.CONTROL_CARD
    complete = fake.add_card(project.cfg.lists["analysis"], "Analysed")
    store(project, Record(card=complete["id"], short=complete["shortLink"], stage="analysis",
                          analysis={"step": analysis.COMPLETE}))
    assert decide(project, complete["id"], "analysis") == workflow.NOT_QUEUED
    blocker = fake.add_card(project.cfg.lists["impl"], "Blocker")
    fake.add_attachment(complete["id"], f"https://trello.com/c/{blocker['shortLink']}")
    assert decide(project, complete["id"], "analysis") == workflow.DEPENDENCY


def test_dispatch_waits_for_a_description_in_each_phase(project, fake):
    cards = {phase: fake.add_card(project.cfg.lists[phase], phase, desc="")["id"]
             for phase in ("analysis", "impl", "review", "integration")}
    waiting = dispatcher.cycle(project, start=lambda project, name: True)
    assert waiting.reasons == {card_id: "no_description" for card_id in cards.values()}
    assert waiting.assignments == []
    assert all(project.refs.read(card_ref(card_id)) is None for card_id in cards.values())

    with fake.lock:
        for card_id in cards.values():
            fake.state["cards"][card_id]["desc"] = "The requested change."

    dispatched = dispatcher.cycle(project, start=lambda project, name: True)
    assert not dispatched.errors, dispatched.errors
    assignments = {assignment.card: assignment.instance for assignment in dispatched.assignments}
    assert assignments.keys() == set(cards.values())
    for phase, card_id in cards.items():
        value = project.refs.read(card_ref(card_id))
        record = Record.from_blob(value.meta)
        assert card_id not in dispatched.reasons
        assert record.stage == phase and record.held == "assigned" and record.holder == assignments[card_id]


def test_hold_keeps_a_card_from_dispatch_in_each_phase(project, fake):
    """Workflow F§12, F§15 test 15: a card on `HOLD` is given to no instance in any phase list; once the user removes
    the label it is taken."""
    cards = {phase: fake.add_card(project.cfg.lists[phase], phase)["id"]
             for phase in ("analysis", "impl", "review", "integration")}
    for card_id in cards.values():
        fake.user_label(card_id, project.cfg.labels["hold"])
    waiting = dispatcher.cycle(project, start=lambda project, name: True)
    assert waiting.reasons == {card_id: "hold" for card_id in cards.values()} and waiting.assignments == []
    for card_id in cards.values():
        fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    dispatched = dispatcher.cycle(project, start=lambda project, name: True)
    assert {assignment.card for assignment in dispatched.assignments} == set(cards.values())


@pytest.mark.parametrize("case", ["waiting", "deleted", "pending", "other_board", "archived", "cycle", "blocked",
                                  "done", "released", "archived_released", "kankan_link"])
def test_dependency_problems_make_the_card_wait(project, fake, monkeypatch, case):
    lists = project.cfg.lists
    card = fake.add_card(lists["impl"], "Dependent")
    if case == "deleted":
        url = "https://trello.com/c/ZZZZZZZZ"
    elif case == "pending":
        dep = fake.add_card(lists["done"], "Gone missing")
        del fake.state["cards"][dep["id"]]
        url = f"https://trello.com/c/{dep['shortLink']}"
        real = TrelloClient.read_card

        def failing(client, ident, comments=False, **kw):
            if ident == dep["shortLink"]:
                raise KankanError(Status.TRELLO_ERROR, "Trello GET card: HTTP 500")
            return real(client, ident, comments, **kw)
        monkeypatch.setattr(TrelloClient, "read_card", failing)
    elif case == "other_board":
        board = fake.add_board("other")
        dep = fake.add_card(fake.add_list(board["id"], "Done")["id"], "Elsewhere")
        url = f"https://trello.com/c/{dep['shortLink']}"
    else:
        where = {"waiting": "impl", "archived": "impl", "cycle": "impl", "blocked": "blocked", "done": "done",
                 "released": "done", "archived_released": "done", "kankan_link": "impl"}[case]
        dep = fake.add_card(lists[where], "Dependency")
        url = f"https://trello.com/c/{dep['shortLink']}"
        if case in ("released", "archived_released"):
            released = fake.add_list(project.cfg.board_id, "Released")["id"]
            fake.user_move(dep["id"], released)
        if case in ("archived", "archived_released"):
            fake.user_archive(dep["id"])
        if case == "cycle":
            fake.add_attachment(dep["id"], f"https://trello.com/c/{card['shortLink']}")
    fake.add_attachment(card["id"], url, member_id=fake.me["id"] if case == "kankan_link" else None)
    expected = "claude-opus55-medium" if case in ("done", "released", "archived_released", "kankan_link") else "dependency"
    assert decide(project, card["id"]) == expected


def test_awaiting_approval_unheld_card_waits_and_tick_advances(project, fake):
    """An unheld card at `approve_A` (Analysis) or `approve_revised_plan` (Implementation) waits with `awaiting
    approval` until the item is ticked or a board member comments after the request."""
    asked = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
    analysed = fake.add_card(project.cfg.lists["analysis"], "Analysed")
    store(project, Record(card=analysed["id"], short=analysed["shortLink"], stage="analysis",
                          analysis={"step": "approve_functional", "approval_requested_at": asked}))
    revised = fake.add_card(project.cfg.lists["impl"], "Revised")
    store(project, Record(card=revised["id"], short=revised["shortLink"], stage="impl",
                          plan={"path": "plan.md", "revised": True, "revised_approved": False,
                                "approval_requested_at": asked}))
    assert decide(project, analysed["id"], "analysis") == "awaiting approval"
    assert decide(project, revised["id"]) == "awaiting approval"
    tick(project, analysed["id"], checklists.USER_COMMANDS, analysis.APPROVAL_ITEMS["functional"])
    assert decide(project, analysed["id"], "analysis") == "claude-opus55-high"
    fake.user_comment(revised["id"], "Please keep the old API.")
    assert decide(project, revised["id"]) == "claude-opus55-medium"  # eligible to revise the plan


def test_a_dependency_on_hold_still_blocks(project, fake):
    a = fake.add_card(project.cfg.lists["impl"], "Dependency")
    b = fake.add_card(project.cfg.lists["impl"], "Dependent")
    fake.user_label(a["id"], project.cfg.labels["hold"])
    fake.add_attachment(b["id"], f"https://trello.com/c/{a['shortLink']}")
    assert decide(project, b["id"]) == "dependency"
