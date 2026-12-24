"""Control cards (workflow technical §15.6; WF§15 test 30, existence part)."""
import pytest

from kankan import gitutil
from kankan.boardreader import LIVE
from kankan import boardsettings, checklists, controlcards, dispatcher, ibranches
from tests.helpers import bind_project, write_settings


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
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


@pytest.mark.parametrize("add", [False, True])
def test_control_card_created_and_moved_to_done_when_ahead_zero(project, fake, add):
    repo = project.paths.repo
    write_settings(repo, {"add_card_members": add})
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
    assert card["idMembers"] == []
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


def _tick(project, card_id, name):
    card = project.board.card(card_id, LIVE)
    item = checklists.find(card, checklists.KANKAN, name)
    project.trello.set_check_item(card_id, item.id, True)
    return item.id


def _ticked(project, card_id):
    return [item.name for item in checklists.items(project.board.card(card_id, LIVE), checklists.KANKAN)
            if item.state == "complete"]


def test_control_card_tick_handled_once_after_crash(project, fake, monkeypatch):
    """Workflow F§15 test 30 (ticks): `Merge into <default>` creates one merge request of the branch even when the
    dispatcher crashed after creating it; a refused `Update from <default>` is commented once; each tick is unticked
    and its action recorded as handled."""
    from kankan import faults
    from tests.helpers import dispatcher_actor
    repo = project.paths.repo
    default = project.cfg.integration_branch
    assert ibranches.create(project.refs, "cms", gitutil.rev(repo, f"refs/heads/{default}"), [])
    commit_on(repo, "cms", "cms work", "Kankan-Card: Ab12Cd34")
    actor = dispatcher_actor(project)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    card_id = controlcards.load(project.paths)["cards"]["cms"]
    update, merge = controlcards.items(default)
    _tick(project, card_id, merge)
    monkeypatch.setenv("KANKAN_FAULT", "v2_control_tick_handled")
    with pytest.raises(faults.SimulatedCrash):
        controlcards.run(project, project.board.snapshot(LIVE), actor)
    monkeypatch.delenv("KANKAN_FAULT")
    title = f"Merge branch cms into {default}"
    requests = [c for c in fake.state["cards"].values() if c["name"] == title]
    assert len(requests) == 1 and _ticked(project, card_id) == [merge]
    assert _label_names(fake, requests[0]) == []  # it integrates into the default integration branch: unlabelled
    assert controlcards.load(project.paths)["handled"] == []
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    assert len([c for c in fake.state["cards"].values() if c["name"] == title]) == 1
    assert _ticked(project, card_id) == []
    handled = controlcards.load(project.paths)["handled"]
    assert len(handled) == 1
    from tests.agent_helpers import record_of
    record = record_of(project, requests[0]["id"])
    assert record.merge_request["op_id"] == f"ctl-{handled[0]}" and record.merge_request["source"] == "cms"
    controlcards.run(project, project.board.snapshot(LIVE), actor)  # nothing ticked: no read, nothing done
    assert controlcards.load(project.paths)["handled"] == handled

    _tick(project, card_id, update)  # cms already contains the default branch: nothing to merge
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    handled = controlcards.load(project.paths)["handled"]
    assert len(handled) == 2 and _ticked(project, card_id) == []
    refused = [text for text in fake.card_comments(card_id) if f"`{update}` was not done" in text]
    assert len(refused) == 1 and "nothing to merge" in refused[0]
    assert not [c for c in fake.state["cards"].values() if c["name"] == f"Merge branch {default} into cms"]


def _label_names(fake, card):
    return [fake.state["labels"][label]["name"] for label in fake.state["cards"][card["id"]].get("idLabels", [])]


def _setup_ahead(project):
    repo = project.paths.repo
    default = project.cfg.integration_branch
    assert ibranches.create(project.refs, "cms", gitutil.rev(repo, f"refs/heads/{default}"), [])
    commit_on(repo, "cms", "cms work", "Kankan-Card: Ab12Cd34")
    commit_on(repo, default, "default work")
    from tests.helpers import dispatcher_actor
    actor = dispatcher_actor(project)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    return actor, controlcards.load(project.paths)["cards"]["cms"]


def test_control_tick_retry_found_by_op_id_after_the_source_moved(project, fake, monkeypatch):
    """Review r1 finding 4: `Update from <default>` crashed after its card was created; the default branch moves
    before the retry, which finds the card by its op-id ``ctl-<action id>`` instead of creating a second one."""
    from kankan import faults
    actor, card_id = _setup_ahead(project)
    default = project.cfg.integration_branch
    update, _ = controlcards.items(default)
    _tick(project, card_id, update)
    monkeypatch.setenv("KANKAN_FAULT", "v2_merge_request_card")
    with pytest.raises(faults.SimulatedCrash):
        controlcards.run(project, project.board.snapshot(LIVE), actor)
    monkeypatch.delenv("KANKAN_FAULT")
    commit_on(project.paths.repo, default, "default moves again")
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    title = f"Merge branch {default} into cms"
    requests = [c for c in fake.state["cards"].values() if c["name"] == title]
    assert len(requests) == 1 and _ticked(project, card_id) == []
    handled = controlcards.load(project.paths)["handled"]
    from tests.agent_helpers import record_of
    record = record_of(project, requests[0]["id"])
    assert record.merge_request["op_id"] == f"ctl-{handled[0]}" and record.integration_branch == "cms"
    assert _label_names(fake, requests[0]) == ["integration:cms"]


@pytest.mark.parametrize("status", ["main_moved", "not_owner", "network_error"])
def test_control_tick_left_for_a_transient_failure(project, fake, monkeypatch, status):
    """Review r1 finding 5: a race (`main_moved`), a replaced dispatcher (`not_owner`) or a network failure is not a
    refusal: no comment, the tick stays and is not recorded as handled."""
    from kankan.errors import KankanError, Status
    from kankan import integrate
    actor, card_id = _setup_ahead(project)
    _, merge = controlcards.items(project.cfg.integration_branch)
    _tick(project, card_id, merge)

    def failing(*args, **kwargs):
        raise KankanError(Status(status), "transient")
    monkeypatch.setattr(integrate, "merge_request", failing)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    assert _ticked(project, card_id) == [merge]
    assert controlcards.load(project.paths)["handled"] == []
    assert not [text for text in fake.card_comments(card_id) if "was not done" in text]


def test_tick_after_the_earlier_request_is_done_is_refused(project, fake, monkeypatch):
    """Review r2 finding 1(ii): `Update from <default>` ticked again after its earlier request was integrated (the
    default branch unmoved) matches the `Done` card no more: the refusal is commented and nothing is recorded on the
    finished card."""
    actor, card_id = _setup_ahead(project)
    default = project.cfg.integration_branch
    update, _ = controlcards.items(default)
    _tick(project, card_id, update)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    title = f"Merge branch {default} into cms"
    request = next(c for c in fake.state["cards"].values() if c["name"] == title)
    repo = project.paths.repo
    tree = gitutil.out(repo, ["rev-parse", "refs/heads/cms^{tree}"]).strip()
    merge = gitutil.out(repo, ["commit-tree", tree, "-p", "refs/heads/cms", "-p", f"refs/heads/{default}",
                               "-m", "integrated"]).strip()
    gitutil.out(repo, ["update-ref", "refs/heads/cms", merge])
    project.trello.move_card(request["id"], project.cfg.lists["done"], pos="top")
    gitutil.out(repo, ["update-ref", "-d", f"refs/agent-cards/{request['id']}"])
    _tick(project, card_id, update)
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    refused = [text for text in fake.card_comments(card_id) if f"`{update}` was not done" in text]
    assert len(refused) == 1 and "nothing to merge" in refused[0]
    assert _ticked(project, card_id) == [] and len(controlcards.load(project.paths)["handled"]) == 2
    from tests.agent_helpers import record_of
    assert record_of(project, request["id"]) is None


def test_ticks_only_handles_the_named_cards(project, fake):
    """Fast-poll T§5: ``ticks(only=...)`` leaves the ticks of the other control cards for the usual cycle."""
    from tests.helpers import dispatcher_actor
    repo = project.paths.repo
    default = project.cfg.integration_branch
    update, merge = controlcards.items(default)
    actor = dispatcher_actor(project)
    cards = {}
    for branch in ("cms", "cms2"):
        assert ibranches.create(project.refs, branch, gitutil.rev(repo, f"refs/heads/{default}"), [])
        commit_on(repo, branch, f"{branch} work", "Kankan-Card: Ab12Cd34")
    controlcards.run(project, project.board.snapshot(LIVE), actor)
    cards = controlcards.load(project.paths)["cards"]
    for card_id in cards.values():
        _tick(project, card_id, merge)
    handled = controlcards.ticks(project, project.board.snapshot(LIVE), actor, only=frozenset({cards["cms"]}))
    assert handled == [("cms", "merge_request")]
    assert _ticked(project, cards["cms"]) == [] and _ticked(project, cards["cms2"]) == [merge]
    assert controlcards.ticks(project, project.board.snapshot(LIVE), actor, only=frozenset()) == []
    assert _ticked(project, cards["cms2"]) == [merge]
    assert controlcards.ticks(project, project.board.snapshot(LIVE), actor) == [("cms2", "merge_request")]
