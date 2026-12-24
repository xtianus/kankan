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
    ("analysis: claude-opus56-high", True),
    ("review: devin-swe21-medium", True),
    ("integ: claude-sonnet56-low", True),
    ("claude-opus55-medium", True),
    ("codex-gpt61sol-high", True),
    ("Resume 2026-12-22 18:30", True),
    ("impl: backend", False),
    ("impl:  claude-opus56-low", False),
    ("impl: nosuch-opus56-low", False),
    ("review: needs-more-work", False),
    ("review: nosuch-opus56-low", False),
    ("integration: claude-opus56-low", False),  # it names a branch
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


@pytest.mark.parametrize("name, phases", [
    ("analysis: claude-opus56-low", ["analysis"]),
    ("impl: claude-opus56-low", ["impl"]),
    ("review: claude-opus56-low", ["review"]),
    ("integ: claude-opus56-low", ["integration"]),
    ("claude-opus56-low", ["impl"]),  # set by an earlier version as the implementer label
    ("claude-related", []),
    ("Resume 2026-12-22 18:30", []),
])
def test_is_agent_label_of_a_phase(name, phases):
    harnesses = ["claude", "codex", "devin"]
    assert [phase for phase in labels.AGENT_LABEL_PREFIXES if labels.is_agent_label(name, harnesses, phase)] == phases
    assert labels.is_agent_label(name, harnesses) is bool(phases)


@pytest.mark.parametrize("phase, name", [
    ("analysis", "analysis: claude-opus56-low"),
    ("impl", "impl: claude-opus56-low"),
    ("review", "review: claude-opus56-low"),
    ("integration", "integ: claude-opus56-low"),
])
def test_agent_label_name(phase, name):
    assert labels.agent_label_name(phase, "claude-opus56-low") == name


def names(found):
    return [label.name for label in found]


def closed_reads(fake):
    return [path for method, path in fake.requests if path.endswith("/cards/closed")]


def test_obsolete_labels_are_those_no_unarchived_card_carries(project, fake_trello):
    board = project.cfg.board_id
    ideas, old = (fake_trello.add_list(board, name, closed=name == "Old")["id"] for name in ("Ideas", "Old"))
    for name, list_id, archived in [
            ("analysis: claude-opus56-low", project.cfg.lists["impl"], False),
            ("review: claude-opus56-low", ideas, False),
            ("impl: claude-opus56-low", project.cfg.lists["done"], True),
            ("integ: claude-opus56-low", old, False),
            ("Resume 2026-12-22 18:30", old, True)]:
        label = fake_trello.add_label(board, name)
        card = fake_trello.add_card(list_id, name)
        fake_trello.user_label(card["id"], label["id"])
        fake_trello.state["cards"][card["id"]]["closed"] = archived
    for name in ("impl: codex-gpt61sol-high", "claude-opus55-medium", "impl: backend", "integration:cms-rework"):
        fake_trello.add_label(board, name)
    fake_trello.requests.clear()
    assert names(labels.obsolete_labels(project)) == [
        "Resume 2026-12-22 18:30", "claude-opus55-medium", "impl: claude-opus56-low", "impl: codex-gpt61sol-high",
        "integ: claude-opus56-low"]
    assert closed_reads(fake_trello) == []


def test_obsolete_labels_counts_a_card_whose_list_is_unknown(project, fake_trello, monkeypatch):
    label = fake_trello.add_label(project.cfg.board_id, "impl: claude-opus56-low")
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    fake_trello.user_label(card["id"], label["id"])
    snapshot = project.board.snapshot(LIVE)
    del snapshot.lists[project.cfg.lists["impl"]]
    monkeypatch.setattr(project.board, "snapshot", lambda fresh: snapshot)
    assert labels.obsolete_labels(project) == []


def test_obsolete_labels_never_names_a_configured_label(project, fake_trello):
    fake_trello.state["labels"][project.cfg.labels["question"]]["name"] = "impl: claude-opus56-low"
    assert labels.obsolete_labels(project) == []


@pytest.mark.parametrize("mention, expected", [(True, "kankan: a problem.\n\n@boardowner"),
                                               (False, "kankan: a problem.")])
def test_a_labels_comment_gets_the_mention_once_unless_told_not_to(project, fake_trello, mention, expected):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    for _ in range(2):
        labels.set_label(project, card["id"], project.cfg.labels["error"], "startup", None,
                         comment="kankan: a problem.", op_id="op-1", mention=mention)
    comments = fake_trello.card_comments(card["id"])
    assert len(comments) == 1
    assert comments[0].startswith(expected)
    assert comments[0].count("@boardowner") == (1 if mention else 0)


def test_a_long_label_comment_is_cut_and_keeps_its_mention(project, fake_trello):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")
    labels.set_label(project, card["id"], project.cfg.labels["error"], "startup", None, comment="x" * 20000, op_id="op-1")
    [text] = fake_trello.card_comments(card["id"])
    assert len(text) <= 16384 and "… (truncated)\n\n@boardowner" in text


def test_a_repeated_label_comment_does_not_look_up_whom_to_mention(project, fake_trello):
    card = fake_trello.add_card(project.cfg.lists["impl"], "Task")

    def set_again():
        fake_trello.requests.clear()
        labels.set_label(project, card["id"], project.cfg.labels["error"], "startup", None,
                         comment="kankan: a problem.", op_id="op-1")
        # the member history (who was ever on the card) and the creator are both reads of the card's actions
        return [path for method, path in fake_trello.requests
                if method == "GET" and path.endswith(f"/cards/{card['id']}/actions")]

    first = set_again()
    second = set_again()
    # the second call reads the comments only, to find the one already posted
    assert len(first) > len(second) == 1
    assert len(fake_trello.card_comments(card["id"])) == 1
