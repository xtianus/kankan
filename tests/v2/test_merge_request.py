"""Merge requests (workflow technical §14): ``kankan merge-request`` validation, the source commit, the target branch,
the card and its record, and the preparation of the card branch at activation."""
import contextlib
import io
import json
import os

import pytest

from kankan import auditlog
from kankan.v2 import activation, cli, ibranches, integrate
from kankan.v2.cards import AdminActor
from tests.conftest import git
from tests.v2.agent_helpers import Agents, configure, record_of, write_record
from tests.v2.helpers import bind_project_v2


def make(git_repo, fake_trello, monkeypatch, normalization):
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=normalization)
    configure(project, monkeypatch)
    git(git_repo, "checkout", "-q", "-b", "my-work", "main")
    (git_repo / "work.py").write_text("work\n")
    git(git_repo, "add", ".")
    git(git_repo, "commit", "-qm", "my work")
    git(git_repo, "checkout", "-q", "main")
    os.chdir(git_repo)
    return project


def run(*argv):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main([*argv, "--json"])
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


def record_op(project, card_id):
    return record_of(project, card_id).merge_request["op_id"][len("mr-"):]


def cards_titled(fake, title):
    return [c for c in fake.state["cards"].values() if c["name"] == title and not c.get("closed")]


def ordered(fake, list_id):
    return [c["id"] for c in sorted((c for c in fake.state["cards"].values()
                                     if c["idList"] == list_id and not c.get("closed")), key=lambda c: c["pos"])]


def label_names(fake, card_id):
    return [fake.state["labels"][label]["name"] for label in fake.state["cards"][card_id]["idLabels"]]


def test_merge_request_cards(git_repo, fake_trello, monkeypatch):
    """Workflow F§15 tests 25, 32: the card and its record; a retry finds the card by its description line; nothing to
    merge never creates the target; refusals; the target created and labelled; a label removed before the card branch
    is created refuses the activation instead of merging into another branch."""
    project = make(git_repo, fake_trello, monkeypatch, normalization=False)
    fake = fake_trello
    commit = git(git_repo, "rev-parse", "my-work")
    other = fake.add_card(project.cfg.lists["impl"], "Other")
    code, envelope = run("merge-request", "my-work")
    assert code == 0, envelope
    card_id = envelope["data"]["card"]
    title = "Merge branch my-work into kankan-agents"
    assert fake.state["cards"][card_id]["name"] == title
    assert ordered(fake, project.cfg.lists["impl"]) == [card_id, other["id"]]  # top of Implementation
    desc = fake.state["cards"][card_id]["desc"]
    assert f"\nkankan-merge-request: my-work {commit} kankan-agents top\n" in desc
    assert desc.endswith("kankan-merge-request-op: mr-" + record_op(project, card_id))
    record = record_of(project, card_id)
    assert record.kind == "merge_request" and record.stage == "impl" and record.label_snapshot == []
    assert record.integration_branch == "kankan-agents"
    assert record.merge_request["source"] == "my-work" and record.merge_request["commit"] == commit
    assert record.merge_request["target"] == "kankan-agents" and record.merge_request["bottom"] is False
    assert record.merge_request["op_id"].startswith("mr-")
    assert run("merge-request", "my-work")[1]["data"]["card"] == card_id  # a retry finds the card
    assert len(cards_titled(fake, title)) == 1

    code, envelope = run("merge-request", "main", "--into", "26-cms")
    assert code == 14 and "nothing to merge" in envelope["message"]
    assert git(git_repo, "rev-parse", "--verify", "-q", "refs/heads/26-cms", check=False) == ""
    assert "26-cms" not in ibranches.owned(project.refs)

    code, envelope = run("merge-request", "my-work", "--into", "26-cms", "--bottom")
    assert code == 0, envelope
    cms_card = envelope["data"]["card"]
    assert "26-cms" in ibranches.owned(project.refs)
    assert git(git_repo, "rev-parse", "26-cms") == git(git_repo, "rev-parse", "kankan-agents")
    assert fake.state["cards"][cms_card]["name"] == "Merge branch my-work into 26-cms"
    assert label_names(fake, cms_card) == ["integration:26-cms"]
    label = next(l for l in fake.state["labels"].values() if l["name"] == "integration:26-cms")
    assert label["color"] == integrate.INTEGRATION_LABEL_COLOR
    assert ordered(fake, project.cfg.lists["impl"])[-1] == cms_card  # --bottom
    record = record_of(project, cms_card)
    assert record.integration_branch == "26-cms" and record.label_snapshot == ["integration:26-cms"]

    for argv, text in ((["my-work", "--into", "my-work"], "into itself"),
                       (["main", "--into", "my-work"], "kankan did not create"),
                       (["26-cms", "--into", "26-other"], "never another `integration:` branch"),
                       (["26kankan-Ab12Cd34"], "card branch"), (["kankan-agents"], "default integration branch"),
                       (["no-such-branch"], "neither locally nor on origin")):
        code, envelope = run("merge-request", *argv)
        assert code == 41 and text in envelope["message"], (argv, envelope)
    assert "26-other" not in ibranches.owned(project.refs)

    # the default integration branch as the source of a request into an `integration:` branch with work of its own
    # (one strictly behind would be reopened: nothing to merge)
    for branch, name in (("kankan-agents", "new.py"), ("26-cms", "cms.py")):
        where = project.paths.worktree_root / f"editor-{name}"
        git(git_repo, "worktree", "add", "-q", str(where), branch)
        (where / name).write_text("new\n")
        git(where, "add", ".")
        git(where, "commit", "-qm", f"{branch} moves")
        git(git_repo, "worktree", "remove", str(where))
    code, envelope = run("merge-request", "--into", "26-cms")
    assert code == 0, envelope
    assert record_of(project, envelope["data"]["card"]).merge_request["source"] == "kankan-agents"

    # the label removed before the card branch exists: the activation is refused, nothing merged elsewhere
    agents = Agents(project, fake, monkeypatch)
    try:
        project.trello.remove_label(cms_card, label["id"])
        lease = agents.occupy("impl-claude-1")
        write_record(project, cms_card, record.evolve(holder="impl-claude-1", holder_type=lease.type,
                                                      assignment="00000000000000aa", held="assigned"))
        assert activation.activate(project, lease, cms_card, "00000000000000aa") is None
        refused = [e for e in auditlog.read(project.paths) if e["event"] == "activation_released"]
        assert refused and refused[-1]["reason"] == "integration_label" and refused[-1]["card"] == cms_card
        assert record_of(project, cms_card).branch is None
    finally:
        agents.release_all()


def test_merge_request_in_normalization_and_branch_from_target(git_repo, fake_trello, monkeypatch):
    """Workflow F§15 test 39: with `Normalization` used the card is created at its bottom (``stage=normalization``,
    ``--bottom`` kept for the routing); the activation in `Implementation` creates the card branch from the target,
    keeping the label snapshot recorded at creation."""
    project = make(git_repo, fake_trello, monkeypatch, normalization=True)
    fake = fake_trello
    first = fake.add_card(project.cfg.lists["normalization"], "First")
    card = integrate.merge_request(project, AdminActor(), "my-work", "26-cms", bottom=True)
    assert fake.card_list(card.id) == project.cfg.lists["normalization"]
    assert ordered(fake, project.cfg.lists["normalization"]) == [first["id"], card.id]
    record = record_of(project, card.id)
    assert record.stage == "normalization" and record.merge_request["bottom"] is True
    agents = Agents(project, fake, monkeypatch)
    try:
        project.trello.move_card(card.id, project.cfg.lists["impl"], pos="top")
        write_record(project, card.id, record.evolve(stage="impl"))
        agent = agents.activate({"id": card.id, "shortLink": card.short}, "impl", kind="merge_request")
        record = record_of(project, card.id)
        assert record.branch and record.integration_branch == "26-cms"
        assert record.label_snapshot == ["integration:26-cms"]
        assert git(git_repo, "rev-parse", record.branch) == git(git_repo, "rev-parse", "26-cms")
        assert git(agent.worktree, "rev-parse", "--abbrev-ref", "HEAD") == record.branch
    finally:
        agents.release_all()


@pytest.mark.parametrize("crash", ["v2_merge_request_card"])
def test_merge_request_crash_after_card_creation_finishes_once(git_repo, fake_trello, monkeypatch, crash):
    """A crash after the card was created: the repeated request finds the card by its description line and adds the
    label and the record, never a second card."""
    from kankan import faults
    project = make(git_repo, fake_trello, monkeypatch, normalization=False)
    monkeypatch.setenv("KANKAN_FAULT", crash)
    with pytest.raises(faults.SimulatedCrash):
        integrate.merge_request(project, AdminActor(), "my-work", "26-cms")
    monkeypatch.delenv("KANKAN_FAULT")
    card = integrate.merge_request(project, AdminActor(), "my-work", "26-cms")
    assert len(cards_titled(fake_trello, "Merge branch my-work into 26-cms")) == 1
    assert label_names(fake_trello, card.id) == ["integration:26-cms"]
    assert record_of(project, card.id).kind == "merge_request"


def test_merge_request_record_completed_after_a_crash_and_activated(git_repo, fake_trello, monkeypatch):
    """Review r1 finding 3: a crash right after the card was created, then the dispatcher's own record for it (a
    merge request by its description, without target): the repeated request completes the record and labels the card;
    and an activation of a merge-request record without a recorded target takes it from the card's machine line
    instead of refusing it at every activation."""
    from kankan import faults
    from kankan.v2.cards import Record
    project = make(git_repo, fake_trello, monkeypatch, normalization=False)

    def crash_then_bare(into):
        monkeypatch.setenv("KANKAN_FAULT", "v2_merge_request_card")
        with pytest.raises(faults.SimulatedCrash):
            integrate.merge_request(project, AdminActor(), "my-work", into)
        monkeypatch.delenv("KANKAN_FAULT")
        title = f"Merge branch my-work into {into or 'kankan-agents'}"
        card = next(c for c in fake_trello.state["cards"].values() if c["name"] == title)
        assert record_of(project, card["id"]) is None
        # as the dispatcher records a card with the description marker
        write_record(project, card["id"], Record(card=card["id"], short=card["shortLink"], stage="impl",
                                                 kind="merge_request"))
        return card

    card = crash_then_bare("26-cms")
    assert integrate.merge_request(project, AdminActor(), "my-work", "26-cms").id == card["id"]
    assert len(cards_titled(fake_trello, "Merge branch my-work into 26-cms")) == 1
    record = record_of(project, card["id"])
    assert record.integration_branch == "26-cms" and record.merge_request["target"] == "26-cms"
    assert record.label_snapshot == ["integration:26-cms"] and label_names(fake_trello, card["id"]) == [
        "integration:26-cms"]

    plain = crash_then_bare(None)
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        agent = agents.activate(plain, "impl", kind="merge_request")
        record = record_of(project, plain["id"])
        assert record.integration_branch == "kankan-agents" and record.merge_request["source"] == "my-work"
        assert record.label_snapshot == []  # review r2 finding 2: recorded at activation
        assert agent.ok("task")["merge_request"]["commit"] == git(git_repo, "rev-parse", "my-work")
    finally:
        agents.release_all()


def test_merge_request_record_is_fenced(git_repo, fake_trello, monkeypatch):
    """Review r1 finding 6: a request by an actor whose lease was replaced creates nothing: the lease is checked
    before the card is created and verified in the record's transaction."""
    from kankan.errors import KankanError, Status
    from kankan.v2.cards import DispatcherActor
    project = make(git_repo, fake_trello, monkeypatch, normalization=False)
    with pytest.raises(KankanError) as caught:
        integrate.merge_request(project, DispatcherActor("0" * 40), "my-work")
    assert caught.value.status is Status.NOT_OWNER
    assert not cards_titled(fake_trello, "Merge branch my-work into kankan-agents")


def test_finished_request_falls_through_to_nothing_to_merge(git_repo, fake_trello, monkeypatch):
    """Review r2 finding 1(i): a repeat of a request whose card was integrated and is in `Done` is refused with
    "nothing to merge", writing no record on the finished card."""
    project = make(git_repo, fake_trello, monkeypatch, normalization=False)
    card = integrate.merge_request(project, AdminActor(), "my-work")
    repo = project.paths.repo
    tree = git(repo, "rev-parse", "my-work^{tree}")
    merge = git(repo, "commit-tree", tree, "-p", "kankan-agents", "-p", "my-work", "-m", "integrated")
    git(repo, "update-ref", "refs/heads/kankan-agents", merge)
    project.trello.move_card(card.id, project.cfg.lists["done"], pos="top")
    git(repo, "update-ref", "-d", f"refs/agent-cards/{card.id}")  # convergence deleted the record
    code, envelope = run("merge-request", "my-work")
    assert code == 14 and "nothing to merge" in envelope["message"], envelope
    assert record_of(project, card.id) is None
