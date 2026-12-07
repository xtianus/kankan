"""The dispatch cycle's work on cards no instance holds (agents technical §6.2 step 3): question routing (WF§15 tests 2,
39), analysis completions waiting for dependencies, approvals, label and heading reports (WF§15 test 23), and the
user's action winning over a step decided from the snapshot (review focus 2)."""
import pytest

from kankan import gitutil
from kankan.boardreader import BoardReader
from kankan.refstore import card_ref
from kankan.v2 import analysis, boardsettings, checklists, dispatcher, dispatcherstate
from kankan.v2.cards import Record
from kankan.v2.config import save_config
from tests.v2.helpers import bind_project_v2

CLAUDE = "claude-opus55-medium"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch)
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def run(project):
    return dispatcher.cycle(project, start=Starts())


def store(project, record):
    project.refs.create(card_ref(record.card), project.refs.write_blob(record.to_dict()))


def record_of(project, card_id):
    value = project.refs.read(card_ref(card_id))
    return None if value is None else Record.from_blob(value.meta)


def items(fake, card_id, checklist):
    return {item["name"]: item["state"] == "complete" for c in fake.state["checklists"].values()
            if c["idCard"] == card_id and c["name"] == checklist for item in c["checkItems"]}


def add_item(project, card_id, checklist, name, ticked=False):
    checklists.ensure_items(project.trello, project.trello.card(card_id), checklist, [(name, ticked)])


def list_of(fake, card_id):
    return fake.state["cards"][card_id]["idList"]


def test_question_label_routed_to_impl_with_question_done(project, fake):
    """An unheld `question` card in `Analysis` goes to `Implementation` bottom with `Question done` and no record; a
    yielded analysis gets `kind=question` and its empty card branch deleted; a `question` card the user put in
    `Implementation` gets the item; ticked, the card goes to `Done`."""
    cfg = project.cfg
    asked = fake.add_card(cfg.lists["analysis"], "Why?")
    fake.user_label(asked["id"], cfg.labels["question"])
    yielded = fake.add_card(cfg.lists["analysis"], "Was a task")
    fake.user_label(yielded["id"], cfg.labels["question"])
    branch = f"26kankan-{yielded['shortLink']}"
    gitutil.out(project.paths.repo, ["branch", branch, "kankan-agents"])
    store(project, Record(card=yielded["id"], short=yielded["shortLink"], stage="analysis", branch=branch,
                          integration_branch="kankan-agents", analysis={"step": "classify"}))
    direct = fake.add_card(cfg.lists["impl"], "Direct question")
    fake.user_label(direct["id"], cfg.labels["question"])
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 0}]  # nothing dispatched in impl
    save_config(project.paths, project.cfg)
    report = run(project)
    assert {(asked["id"], "question_routed"), (yielded["id"], "question_routed branch_deleted"),
            (direct["id"], "question_done_added")} <= set(report.unheld)
    for raw in (asked, yielded, direct):
        assert list_of(fake, raw["id"]) == cfg.lists["impl"]
        assert items(fake, raw["id"], checklists.USER_COMMANDS) == {checklists.QUESTION_DONE: False}
    assert record_of(project, asked["id"]) is None
    record = record_of(project, yielded["id"])
    assert (record.kind, record.stage, record.analysis, record.branch) == ("question", "impl", None, None)
    assert gitutil.rev(project.paths.repo, f"refs/heads/{branch}") is None
    # `Question done` ticked on an unheld question card: `Done`, top
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == asked["id"]:
            fake.user_tick_check_item(asked["id"], checklist["checkItems"][0]["id"])
    report = run(project)
    assert (asked["id"], "question_done") in report.unheld
    assert list_of(fake, asked["id"]) == cfg.lists["done"]


def test_question_label_removed_on_unheld_card_goes_back_as_task(project, fake):
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["impl"], "Question")
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="impl", kind="question", conversation="c1"))
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.QUESTION_DONE)
    project.cfg.agents["phases"]["analysis"] = [{"type": CLAUDE, "max": 0}]
    save_config(project.paths, project.cfg)
    report = run(project)
    assert (raw["id"], "question_label_removed:normalization") in report.unheld
    assert list_of(fake, raw["id"]) == cfg.lists["normalization"]
    assert items(fake, raw["id"], checklists.USER_COMMANDS) == {}
    record = record_of(project, raw["id"])
    assert (record.kind, record.conversation, record.stage) == ("task", None, "normalization")
    assert [c for c in fake.card_comments(raw["id"]) if "`question` label was removed" in c]


def test_complete_card_moves_when_dependency_done(project, fake):
    cfg = project.cfg
    dependency = fake.add_card(cfg.lists["review"], "Dependency")
    raw = fake.add_card(cfg.lists["analysis"], "Complete")
    fake.add_attachment(raw["id"], dependency["url"])
    store(project, Record(card=raw["id"], short=raw["shortLink"], stage="analysis",
                          analysis={"step": "complete", "selected": {}, "files": {}}))
    project.cfg.agents["phases"]["review"] = [{"type": CLAUDE, "max": 0}]
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 0}]
    save_config(project.paths, project.cfg)
    run(project)
    assert list_of(fake, raw["id"]) == cfg.lists["analysis"]
    fake.user_move(dependency["id"], cfg.lists["done"])
    report = run(project)
    assert (raw["id"], "completion_moved") in report.unheld
    assert list_of(fake, raw["id"]) == cfg.lists["impl"]
    assert record_of(project, raw["id"]).stage == "impl"


def test_unheld_approval_tick_advances_and_completes(project, fake):
    """An unheld card at `approve_plan` whose item is ticked: analysis completes directly (summary, move); a card at
    `approve_functional` with the technical step selected advances; the revised plan is approved in `Implementation`."""
    cfg = project.cfg
    project.cfg.agents["phases"]["impl"] = [{"type": CLAUDE, "max": 0}]
    project.cfg.agents["phases"]["analysis"] = [{"type": CLAUDE, "max": 0}]
    save_config(project.paths, project.cfg)
    last = fake.add_card(cfg.lists["analysis"], "Last")
    store(project, Record(card=last["id"], short=last["shortLink"], stage="analysis",
                          analysis={"step": "approve_plan", "selected": {"functional": False, "technical": False,
                                                                          "plan": True},
                                    "files": {"plan": {"path": "aiplans/x_plan.md"}}}))
    first = fake.add_card(cfg.lists["analysis"], "First")
    store(project, Record(card=first["id"], short=first["shortLink"], stage="analysis",
                          analysis={"step": "approve_functional", "selected": {"functional": True},
                                    "files": {"functional": {"path": "aispecs/x_spec_functional.md"}}}))
    revised = fake.add_card(cfg.lists["impl"], "Revised")
    store(project, Record(card=revised["id"], short=revised["shortLink"], stage="impl",
                          plan={"path": "p.md", "revised": True, "revised_approved": False}))
    add_item(project, last["id"], checklists.USER_COMMANDS, analysis.APPROVAL_ITEMS["plan"], ticked=True)
    add_item(project, first["id"], checklists.USER_COMMANDS, analysis.APPROVAL_ITEMS["functional"], ticked=True)
    add_item(project, revised["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, ticked=True)
    report = run(project)
    assert {(last["id"], "analysis_complete moved"), (first["id"], "approved:functional"),
            (revised["id"], "revised_plan_approved")} <= set(report.unheld)
    assert list_of(fake, last["id"]) == cfg.lists["impl"]
    assert [c for c in fake.card_comments(last["id"]) if "analysis complete" in c and "x_plan.md" in c]
    assert record_of(project, first["id"]).analysis["step"] == "technical"
    assert record_of(project, revised["id"]).plan["revised_approved"] is True


def test_user_action_during_a_step_wins(project, fake, monkeypatch):
    """Review focus 2: the card is moved by the user between the snapshot and the step's live read: the step does
    nothing, no move back, no comment, and the next cycle sees the card where the user put it."""
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["analysis"], "Why?")
    fake.user_label(raw["id"], cfg.labels["question"])
    real = BoardReader.card

    def moved_meanwhile(self, card_id, fresh):
        if card_id == raw["id"] and list_of(fake, raw["id"]) == cfg.lists["analysis"]:
            fake.user_move(raw["id"], cfg.lists["blocked"])
        return real(self, card_id, fresh)
    monkeypatch.setattr(BoardReader, "card", moved_meanwhile)
    report = run(project)
    assert report.unheld == []
    assert list_of(fake, raw["id"]) == cfg.lists["blocked"]
    assert items(fake, raw["id"], checklists.USER_COMMANDS) == {}
    assert fake.card_comments(raw["id"]) == []


def test_members_added_at_normalization_and_invalid_headings(project, fake):
    """WF§15 test 23: members are given before the normalization comment and before the heading refusal."""
    alice = fake.add_member("alice")
    fake.add_board_member(cfg_board(project), alice)
    normal = fake.add_card(project.cfg.lists["normalization"], "Normalize me")
    bad = fake.add_card(project.cfg.lists["analysis"], "Bad", desc="Do it.\n\n## agent: nobody-knows\nx\n")
    run(project)
    for raw in (normal, bad):
        assert alice["id"] in fake.state["cards"][raw["id"]]["idMembers"]
    assert project.cfg.labels["error"] in fake.state["cards"][bad["id"]]["idLabels"]
    assert [c for c in fake.card_comments(bad["id"]) if "this card is not started" in c]
    assert dispatcherstate.load(project.paths).reasons[bad["id"]] == "invalid_headings"


def cfg_board(project):
    return project.cfg.board_id


def test_integration_label_report_once_and_cleared(project, fake):
    cfg = project.cfg
    raw = fake.add_card(cfg.lists["impl"], "Two labels")
    added = []
    for name in ("integration: one", "integration: two"):
        added.append(fake.add_label(cfg.board_id, name)["id"])
        fake.user_label(raw["id"], added[-1])
    run(project)
    run(project)
    assert cfg.labels["error"] in fake.state["cards"][raw["id"]]["idLabels"]
    assert len([c for c in fake.card_comments(raw["id"]) if "`integration:` labels are invalid" in c]) == 1
    assert raw["id"] in dispatcherstate.load(project.paths).ilabel_reported
    fake.user_label(raw["id"], added[-1], add=False)
    run(project)
    assert cfg.labels["error"] not in fake.state["cards"][raw["id"]]["idLabels"]
    assert raw["id"] not in dispatcherstate.load(project.paths).ilabel_reported
