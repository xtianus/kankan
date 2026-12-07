"""Control cards (workflow technical §15.6; WF§15 test 30, existence part)."""
import pytest

from kankan import gitutil
from kankan.v2 import boardsettings, checklists, controlcards, dispatcher, ibranches
from tests.v2.helpers import bind_project_v2


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


class Starts(list):
    def __call__(self, project, name):
        self.append(name)
        return True


def commit_on(repo, branch, message, trailer=None):
    tree = gitutil.out(repo, ["rev-parse", f"refs/heads/{branch}^{{tree}}"]).strip()
    text = message + (f"\n\n{trailer}" if trailer else "")
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", f"refs/heads/{branch}", "-m", text]).strip()
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", commit])
    return commit


def test_control_card_created_and_moved_to_done_when_ahead_zero(project, fake):
    repo = project.paths.repo
    default = project.cfg.integration_branch
    tip = gitutil.rev(repo, f"refs/heads/{default}")
    assert ibranches.create(project.refs, "cms", tip, [])
    run = lambda: dispatcher.cycle(project, start=Starts())  # noqa: E731
    report = run()
    assert report.control == []  # no work pending: no card
    commit_on(repo, "cms", "Merge card Ab12Cd34", "Kankan-Card: Ab12Cd34")
    report = run()
    assert ("cms", "created") in report.control
    card_id = controlcards.load(project.paths)["cards"]["cms"]
    card = fake.state["cards"][card_id]
    assert (card["name"], card["idList"]) == ("Integration cms", project.cfg.lists["kankan"])
    assert "1 commit(s) ahead" in card["desc"] and "- Ab12Cd34: Merge card Ab12Cd34" in card["desc"]
    assert card["desc"].endswith(controlcards.messages.CONTROL_CLOSING)
    items = {item["name"]: item["state"] for c in fake.state["checklists"].values() if c["idCard"] == card_id
             and c["name"] == checklists.KANKAN for item in c["checkItems"]}
    assert items == {f"Update from {default}": "incomplete", f"Merge into {default}": "incomplete"}
    assert card_id in controlcards.card_ids(project.paths)
    # an edit by the user is overwritten; an unchanged description is not rewritten
    card["desc"] = "mine"
    assert ("cms", "description") in run().control
    assert run().control == []
    # archived while work is pending: recreated
    fake.user_archive(card_id)
    assert ("cms", "created") in run().control
    card_id = controlcards.load(project.paths)["cards"]["cms"]
    # the branch's work merged into the default branch: `Done`, top
    gitutil.out(repo, ["update-ref", f"refs/heads/{default}", gitutil.rev(repo, "refs/heads/cms")])
    assert ("cms", "done") in run().control
    assert fake.state["cards"][card_id]["idList"] == project.cfg.lists["done"]
    assert run().control == []
    # reopened (work again): back to `kankan`
    commit_on(repo, "cms", "Merge card Zz99Yy88", "Kankan-Card: Zz99Yy88")
    assert ("cms", "reopened") in run().control
    assert fake.state["cards"][card_id]["idList"] == project.cfg.lists["kankan"]


def test_control_card_in_a_phase_list_is_never_dispatched(project, fake):
    repo = project.paths.repo
    tip = gitutil.rev(repo, f"refs/heads/{project.cfg.integration_branch}")
    assert ibranches.create(project.refs, "cms", tip, [])
    commit_on(repo, "cms", "work", "Kankan-Card: Ab12Cd34")
    dispatcher.cycle(project, start=Starts())
    card_id = controlcards.load(project.paths)["cards"]["cms"]
    fake.user_move(card_id, project.cfg.lists["impl"])
    report = dispatcher.cycle(project, start=Starts())
    assert all(a.card != card_id for a in report.assignments) and card_id not in report.reasons
