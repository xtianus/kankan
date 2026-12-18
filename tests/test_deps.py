"""Dependency evaluation classification and graph regressions."""
from collections import Counter
from types import SimpleNamespace

import pytest

from kankan.deps import Evaluator
from kankan.errors import KankanError, Status
from kankan.trello import Attachment, Card, Snapshot


def card(short, place="work", *, board="board", closed=False, links=()):
    urls = [f"https://trello.com/c/{link}" for link in links]
    items = [Attachment(str(i), "", "", url, None, None, "member", False, i)
             for i, url in enumerate(urls)]
    return Card(short, short, board, short, "description", "", place, 0, [], urls, closed, "",
                attachment_items=items)


def evaluator(cards=(), fetch=None, applies=None):
    project = SimpleNamespace(cfg=SimpleNamespace(lists={"impl": "work", "done": "done"}))
    snapshot = Snapshot("board", "", cards={c.id: c for c in cards})
    return Evaluator(project, snapshot, {"member"}, fetch=fetch, applies=applies)


@pytest.mark.parametrize(("place", "closed", "state", "codes"), [
    ("work", False, "waiting", ()),
    ("work", True, "problem", ("archived_not_done",)),
    ("done", True, "satisfied", ()),
    ("user-list-named-work", True, "satisfied", ()),
])
def test_placement_by_id(place, closed, state, codes):
    target = card("TARGET01", place, closed=closed)
    view = evaluator(fetch=lambda short: target) if closed else evaluator([target])
    result = view.evaluate(card("SOURCE01", links=[target.short]))
    assert (result.targets[0].state, result.targets[0].problems) == (state, codes)


@pytest.mark.parametrize(("target", "error", "state", "code"), [
    (None, None, "problem", "missing"),
    (card("TARGET01", board="foreign"), None, "problem", "other_board"),
    (card("TARGET01", board=""), None, "pending", None),
    (None, KankanError(Status.CONFIG_ERROR, "refused", {"status": 403}), "problem", "unreadable"),
    (None, KankanError(Status.NEEDS_ACTION, "too many lists", {"status": 403}), "pending", None),
    (None, KankanError(Status.TRELLO_ERROR, "timeout"), "pending", None),
])
def test_remote_outcomes(target, error, state, code):
    def fetch(short):
        if error:
            raise error
        return target

    result = evaluator(fetch=fetch).evaluate(card("SOURCE01", links=["TARGET01"]))
    assert result.targets[0].state == state
    assert result.targets[0].problems == ((code,) if code else ())


def test_root_cycle_uses_live_root_and_reports_each_direct_link():
    stale = card("SOURCE01")
    a = card("AAAAAAA1", links=["SOURCE01"])
    b = card("BBBBBBB1", links=["AAAAAAA1"])
    live = card("SOURCE01", links=[a.short, b.short])
    result = evaluator([stale, a, b]).evaluate(live)
    assert [t.short for t in result.targets] == [a.short, b.short]
    assert all(t.state == "problem" and "cycle" in t.problems for t in result.targets)


def test_shared_descendants_and_satisfied_nodes_do_not_establish_a_cycle():
    root = card("SOURCE01", links=["AAAAAAA1", "BBBBBBB1"])
    a = card("AAAAAAA1", links=["CCCCCCC1"])
    b = card("BBBBBBB1", links=["CCCCCCC1"])
    shared = card("CCCCCCC1", links=["TERMINAL"])
    terminal = card("TERMINAL", "released", links=["SOURCE01"])
    result = evaluator([root, a, b, shared, terminal]).evaluate(root)
    assert result.waiting == [a.short, b.short]
    assert not result.problems


def test_lookup_failures_and_missing_are_shared_between_roots():
    calls = Counter()

    def fetch(short):
        calls[short] += 1
        if short == "PENDING1":
            raise KankanError(Status.NETWORK_ERROR, "timeout")
        return None

    view = evaluator(fetch=fetch)
    for root in ("SOURCE01", "SOURCE02"):
        result = view.evaluate(card(root, links=["MISSING1", "PENDING1"]))
        assert [t.state for t in result.targets] == ["problem", "pending"]
    assert calls == {"MISSING1": 1, "PENDING1": 1}


def test_pending_descendant_keeps_direct_wait_and_incomplete_cycle():
    target = card("TARGET01", links=["PENDING1"])

    def fetch(short):
        raise KankanError(Status.NETWORK_ERROR, "timeout")

    result = evaluator([target], fetch=fetch).evaluate(card("SOURCE01", links=[target.short]))
    assert result.targets[0].state == "waiting"
    assert result.targets[0].cycle_pending
    assert not result.targets[0].cycle


def test_non_task_target_ends_graph_and_unknown_author_is_ignored():
    target = card("TARGET01", links=["SOURCE01"])
    source = card("SOURCE01", links=[target.short, "UNKNOWN1"])
    source.attachment_items[1].member_id = ""
    result = evaluator([target], applies=lambda c: c.short != target.short).evaluate(source)
    assert len(result.targets) == 1
    assert result.targets[0].state == "waiting"
    assert not result.targets[0].cycle
