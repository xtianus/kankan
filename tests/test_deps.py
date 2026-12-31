"""Dependency evaluation classification and graph regressions."""
import json
from collections import Counter
from types import SimpleNamespace

import pytest

from kankan import fastpoll_titles
from kankan.deps import Evaluator
from kankan.errors import KankanError, Status
from kankan.trello import Attachment, Card, Snapshot


def card(short, place="work", *, board="board", closed=False, links=(), name=None, sent_at=None):
    urls = [f"https://trello.com/c/{link}" for link in links]
    items = [Attachment(str(i), "", "", url, None, None, "member", False, i)
             for i, url in enumerate(urls)]
    return Card(short, short, board, short if name is None else name, "description", "", place, 0, [], urls,
                closed, "", attachment_items=items, sent_at=sent_at)


def evaluator(cards=(), fetch=None, applies=None):
    project = SimpleNamespace(cfg=SimpleNamespace(lists={"impl": "work", "done": "done"}))
    snapshot = Snapshot("board", "", cards={c.id: c for c in cards})
    return Evaluator(project, snapshot, {"member"}, fetch=fetch, applies=applies)


def journal_project(tmp_path, entries=None):
    path = tmp_path / "fast-poll-titles.json"
    path.write_text(json.dumps({"entries": entries or {}}), encoding="utf-8")
    return SimpleNamespace(
        cfg=SimpleNamespace(lists={"impl": "work", "done": "done"}),
        paths=SimpleNamespace(kankan_dir=tmp_path),
        log=lambda *args, **kwargs: None,
    )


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


def test_titles_omit_prefixes_without_project_paths():
    snaps = [
        card("SNAPNM01", name="✅ Norm Title"),
        card("SNAPUS01", name="🔥 User Fire"),
        card("SNAPWK01", name="👷 Work Title"),
        card("SNAPWT01", name="🚦 Wait Title"),
        card("SNAPWF01", name="🚦 🔥 Wait User Fire"),
        card("SNAPST01", name="👷 🚦 Stacked"),
    ]
    fetched = {
        "FTCHUS01": card("FTCHUS01", name="🔥 Fetched User Fire", closed=True),
        "FTCHWT01": card("FTCHWT01", name="🚦 Fetched Wait", closed=True),
    }
    view = evaluator(snaps, fetch=fetched.get)
    links = [c.short for c in snaps] + list(fetched)
    result = view.evaluate(card("SOURCE01", links=links))
    titles = {t.short: t.title for t in result.targets}
    assert titles == {
        "SNAPNM01": "Norm Title",
        "SNAPUS01": "🔥 User Fire",
        "SNAPWK01": "Work Title",
        "SNAPWT01": "Wait Title",
        "SNAPWF01": "🔥 Wait User Fire",
        "SNAPST01": "Stacked",
        "FTCHUS01": "🔥 Fetched User Fire",
        "FTCHWT01": "Fetched Wait",
    }


def test_snapshot_target_titles_use_lazy_cached_journal(tmp_path, monkeypatch):
    project = journal_project(tmp_path, {
        "SNAPOW01": {"state": "owned", "confirmed_source_fires": 0},
        "SNAPMX01": {"state": "owned", "confirmed_source_fires": 1},
    })
    snaps = [
        card("SNAPWT01", name="🚦 Wait"),
        card("SNAPWK01", name="👷 Work"),
        card("SNAPOW01", name="🔥 🚦 Owned Title", sent_at=100.0),
        card("SNAPUS01", name="🔥 User Title", sent_at=100.0),
        card("SNAPMX01", name="🔥 🚦 🔥 Mixed Title", sent_at=100.0),
    ]
    snapshot = Snapshot("board", "", cards={c.id: c for c in snaps})
    calls = 0
    real_view = fastpoll_titles.view

    def counting_view(proj):
        nonlocal calls
        calls += 1
        return real_view(proj)

    monkeypatch.setattr(fastpoll_titles, "view", counting_view)
    view = Evaluator(project, snapshot, {"member"}, fetch=lambda short: None)

    missing = view.evaluate(card("SOURCE00", links=["MISSNG01"]))
    assert missing.targets[0].title is None
    assert calls == 0

    first = view.evaluate(card("SOURCE01", links=[c.short for c in snaps]))
    assert {t.short: t.title for t in first.targets} == {
        "SNAPWT01": "Wait",
        "SNAPWK01": "Work",
        "SNAPOW01": "Owned Title",
        "SNAPUS01": "🔥 User Title",
        "SNAPMX01": "🔥 Mixed Title",
    }
    assert calls == 1

    second = view.evaluate(card("SOURCE02", links=["SNAPOW01", "SNAPUS01"]))
    assert {t.short: t.title for t in second.targets} == {
        "SNAPOW01": "Owned Title",
        "SNAPUS01": "🔥 User Title",
    }
    assert calls == 1


def test_fetched_target_titles_read_fresh_journal_after_fetch(tmp_path, monkeypatch):
    project = journal_project(tmp_path, {})
    snap_target = card("SNAPWT01", name="🚦 Snap Wait", sent_at=100.0)
    snapshot = Snapshot("board", "", cards={snap_target.id: snap_target})
    events = []
    real_view = fastpoll_titles.view

    def recording_view(proj):
        events.append("view")
        return real_view(proj)

    def fetch(short):
        events.append(f"fetch:{short}")
        if short == "FTCHOW01":
            (tmp_path / "fast-poll-titles.json").write_text(
                json.dumps({"entries": {"FTCHOW01": {"state": "owned", "confirmed_source_fires": 0}}}),
                encoding="utf-8",
            )
            return card(short, name="🔥 🚦 Fetched Owned", sent_at=100.0)
        if short == "FTCHUS01":
            return card(short, name="🔥 Fetched User", sent_at=100.0)
        if short == "FTCHWT01":
            return card(short, name="🚦 Fetched Wait", closed=True, sent_at=100.0)
        return None

    monkeypatch.setattr(fastpoll_titles, "view", recording_view)
    view = Evaluator(project, snapshot, {"member"}, fetch=fetch)

    snap_result = view.evaluate(card("SOURCE01", links=["SNAPWT01"]))
    assert [t.title for t in snap_result.targets] == ["Snap Wait"]
    assert events == ["view"]

    fetch_result = view.evaluate(card("SOURCE02", links=["FTCHOW01", "FTCHUS01", "FTCHWT01"]))
    assert {t.short: t.title for t in fetch_result.targets} == {
        "FTCHOW01": "Fetched Owned",
        "FTCHUS01": "🔥 Fetched User",
        "FTCHWT01": "Fetched Wait",
    }
    assert events.count("view") == 4
    assert events.index("fetch:FTCHOW01") < events.index("view", 1)
