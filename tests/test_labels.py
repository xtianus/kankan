"""kankan's labels (workflow technical §4.2): causes in the setter's state, and the collection of `Resume` labels."""
from datetime import timedelta

import pytest

from kankan import clock
from kankan.boardreader import LIVE
from kankan import labels
from tests.helpers import MemoryState, bind_project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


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


@pytest.mark.parametrize("name, dynamic", [
    ("impl: claude-opus56-low", True),
    ("impl: claude-opus1-max", True),  # a model kankan no longer offers
    ("impl: devin-swe21-high", True),
    ("impl: claude-opus-medium", True),  # the prefix says it is kankan's
    ("impl: codex-gpt61sol-nosucheffort", True),
    ("claude-opus55-medium", True),
    ("codex-gpt61sol-high", True),
    ("Resume 2026-12-22 18:30", True),
    ("impl: backend", False),
    ("impl:  claude-opus56-low", False),
    ("impl: nosuch-opus56-low", False),
    ("nosuch-opus56-low", False),
    ("claude-code-review", False),
    ("devin-swe21-high", False),  # no version set a bare label for Devin
    ("claude-opus-medium", False),  # a bare name needs a version
    ("claude-opus56-banana", False),
    ("claude-opus56-minimal", False),  # an effort only Devin has
    ("codex-gpt6-none", False),
    ("codex-gpt61sol-ultra", True),
    ("Resume hiring", False),
    ("HOLD", False),
    ("question", False),
    ("Answer needed", False),
    ("Error", False),
    ("Review overflow", False),
    ("integration:cms-rework", False),
    ("", False),
])
def test_is_dynamic(name, dynamic):
    assert labels.is_dynamic(name, ["claude", "codex", "devin"]) is dynamic


def names(found):
    return [label.name for label in found]


def closed_reads(fake):
    return [path for method, path in fake.requests if path.endswith("/cards/closed")]


def test_obsolete_labels_are_those_no_card_carries(project, fake_trello):
    board = project.cfg.board_id
    lists = [project.cfg.lists["impl"], fake_trello.add_list(board, "Ideas")["id"],
             fake_trello.add_list(board, "Old", closed=True)["id"], project.cfg.lists["done"]]
    for index, list_id in enumerate(lists):
        label = fake_trello.add_label(board, f"impl: claude-opus5{index}-low")
        card = fake_trello.add_card(list_id, f"card {index}")
        fake_trello.user_label(card["id"], label["id"])
    fake_trello.state["cards"][card["id"]]["closed"] = True  # the last one is archived
    fake_trello.add_label(board, "impl: codex-gpt61sol-high", "sky")
    fake_trello.add_label(board, "claude-opus55-medium")
    fake_trello.add_label(board, "impl: backend")
    assert names(labels.obsolete_labels(project)) == ["claude-opus55-medium", "impl: codex-gpt61sol-high"]


def test_obsolete_labels_without_candidates_reads_no_archived_cards(project, fake_trello):
    label = fake_trello.add_label(project.cfg.board_id, "impl: claude-opus56-low")
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    fake_trello.user_label(card["id"], label["id"])
    fake_trello.add_label(project.cfg.board_id, "Resume hiring")
    fake_trello.requests.clear()
    assert labels.obsolete_labels(project) == []
    assert closed_reads(fake_trello) == []


@pytest.mark.parametrize("change", ["archived", "restored", "labelled", "renamed"])
def test_obsolete_labels_sees_a_change_during_the_archived_read(project, fake_trello, monkeypatch, change):
    label = fake_trello.add_label(project.cfg.board_id, "impl: claude-opus56-low")
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    state = fake_trello.state["cards"][card["id"]]
    if change == "restored":
        fake_trello.user_label(card["id"], label["id"])
        state["closed"] = True
    original = project.board.closed_cards
    reads = []

    def read(**kwargs):
        if change == "archived":
            fake_trello.user_label(card["id"], label["id"])
            state["closed"] = True
        if change == "restored":
            state["closed"] = False
        found = original(**kwargs)
        reads.append(len(found))
        if change == "labelled":
            fake_trello.user_label(card["id"], label["id"])
        if change == "renamed":
            fake_trello.state["labels"][label["id"]]["name"] = "Backend"
        return found

    monkeypatch.setattr(project.board, "closed_cards", read)
    assert labels.obsolete_labels(project) == []
    assert reads == [1 if change == "archived" else 0]


def test_obsolete_labels_never_names_a_configured_label(project, fake_trello):
    fake_trello.state["labels"][project.cfg.labels["question"]]["name"] = "impl: claude-opus56-low"
    assert labels.obsolete_labels(project) == []
