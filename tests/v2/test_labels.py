"""kankan's labels (workflow technical §4.2): causes in the setter's state, and the collection of `Resume` labels."""
from datetime import timedelta

import pytest

from kankan import clock
from kankan.boardreader import LIVE
from kankan.v2 import labels
from tests.v2.helpers import MemoryState, bind_project_v2


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project_v2(git_repo, fake_trello, monkeypatch)


def test_answer_needed_removed_only_for_its_recorded_cause(project, fake_trello):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    label = project.cfg.labels["answer_needed"]
    state = MemoryState()
    labels.set_label(project, card["id"], label, "ask", state, comment="kankan: a question.", op_id="ask-1")
    labels.set_label(project, card["id"], label, "ask", state, comment="kankan: a question.", op_id="ask-1")
    assert len(fake_trello.card_comments(card["id"])) == 1
    assert not labels.clear_label(project, card["id"], label, "fail", state)
    assert label in fake_trello.state["cards"][card["id"]]["idLabels"]
    assert labels.clear_label(project, card["id"], label, "ask", state)
    assert label not in fake_trello.state["cards"][card["id"]]["idLabels"] and state.label_causes == {}
    fake_trello.user_label(card["id"], label)  # the user's own label has no cause: kankan never removes it
    assert not labels.clear_label(project, card["id"], label, "ask", state)


def test_resume_labels_collected_unless_used_outside_kankans_lists(project, fake_trello):
    board = project.cfg.board_id
    now = clock.now()
    old, recent = now - timedelta(hours=2), now + timedelta(minutes=30)
    unused = fake_trello.add_label(board, labels.resume_label_name(recent), "orange")
    past = fake_trello.add_label(board, labels.resume_label_name(old), "orange")
    active = fake_trello.add_label(board, labels.resume_label_name(recent + timedelta(minutes=1)), "orange")
    elsewhere = fake_trello.add_label(board, labels.resume_label_name(old - timedelta(minutes=1)), "orange")
    foreign = fake_trello.add_label(board, "Resume hiring", "green")
    in_impl = fake_trello.add_card(project.cfg.lists["impl"], "held")
    fake_trello.user_label(in_impl["id"], past["id"])
    fake_trello.user_label(in_impl["id"], active["id"])
    ideas = fake_trello.add_list(board, "Ideas")
    user_card = fake_trello.add_card(ideas["id"], "user's")
    fake_trello.user_label(user_card["id"], elsewhere["id"])
    deleted = labels.gc_resume_labels(project)
    assert sorted(deleted) == sorted([unused["id"], past["id"]])
    remaining = {label.id for label in project.board.snapshot(LIVE).labels.values()}
    assert {active["id"], elsewhere["id"], foreign["id"]} <= remaining
