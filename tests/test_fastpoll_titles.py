"""Ownership and reconciliation of the fast-poll title indicator."""
import threading

import pytest

from kankan import fastpoll, fastpoll_titles as titles
from kankan.boardreader import LIVE
from tests.helpers import bind_project


@pytest.fixture
def setup_titles(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["kankan"], "Review Agents")
    openings = {card["id"]: "opening-1"}
    monkeypatch.setattr(fastpoll, "open_openings", lambda project, now=None: dict(openings))
    return project, fake_trello, card, openings


def writes(fake, card):
    return [r for r in fake.requests if r == ("PUT", "/1/cards/" + card["id"])]


def test_open_close_and_steady_state(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    assert card["name"] == "🔥 Review Agents"
    assert len(writes(fake, card)) == 1
    titles.reconcile(project)
    assert len(writes(fake, card)) == 1
    openings.clear()
    titles.reconcile(project)
    assert card["name"] == "Review Agents"
    titles.reconcile(project)
    assert len(writes(fake, card)) == 2


def test_user_fire_and_manual_edit_survive_cleanup(setup_titles):
    project, fake, card, openings = setup_titles
    card["name"] = "🔥 Review Agents"
    titles.reconcile(project)
    assert card["name"] == "🔥 🔥 Review Agents"
    card["name"] = "🔥 🔥 Edited"
    openings.clear()
    titles.reconcile(project)
    assert card["name"] == "🔥 Edited"


def test_manual_removal_suppresses_same_opening(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    card["name"] = "Review Agents"
    observed = project.board.card(card["id"], LIVE)
    titles.reconcile(project, [observed])
    assert len(writes(fake, card)) == 1
    card["name"] = "🔥 User edit"
    titles.reconcile(project)
    assert len(writes(fake, card)) == 1
    openings[card["id"]] = "opening-2"
    titles.reconcile(project)
    assert card["name"] == "🔥 🔥 User edit"


def test_workflow_mutation_updates_owned_journal(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    for inner in ("👷 Review Agents", "✅ Review Agents", "Review Agents"):
        titles.mutate_workflow_title(project, card["id"], lambda name: inner)
        entry = titles.view(project).entries[card["id"]]
        assert card["name"] == "🔥 " + inner
        assert entry["confirmed_source"] == inner
        assert entry["confirmed_target"] == card["name"]


def test_recent_removal_fences_projection(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    titles.reconcile(project)
    journal = titles.view(project)
    mark = journal.entries[card["id"]]["recent_removal"]["mark"]
    assert titles.effective_name(card["id"], "🔥 Review Agents", journal, sent_at=mark) == "Review Agents"
    assert titles.effective_name(card["id"], "🔥 Review Agents", journal, sent_at=mark + 1) == "🔥 Review Agents"
    observed = project.board.card(card["id"], LIVE)
    titles.retire_observed(project, [observed], {card["id"]: mark + 1})
    assert titles.view(project).entries.get(card["id"], {}).get("recent_removal") is None


def test_concurrent_reconcilers_write_once(setup_titles):
    project, fake, card, openings = setup_titles
    fake.inject("PUT", r"/1/cards/", "delay", 1)
    fake.response_delay = 0.2
    threads = [threading.Thread(target=titles.reconcile, args=(project,)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(writes(fake, card)) == 1
    assert titles.view(project).entries[card["id"]]["state"] == "owned"


@pytest.mark.parametrize("operation,current,open_window,expected,writes_expected", [
    ("add", "🔥 Review Agents", True, "🔥 Review Agents", 0),
    ("add", "Review Agents", False, "Review Agents", 0),
    ("add", "Review Agents", True, "🔥 Review Agents", 1),
    ("add", "🔥 User edit", True, "🔥 User edit", 0),
    ("add", "Edited", False, "Edited", 0),
    ("remove", "Review Agents", False, "Review Agents", 0),
    ("remove", "🔥 Review Agents", False, "Review Agents", 1),
    ("remove", "🔥 Review Agents", True, "🔥 Review Agents", 0),
    ("remove", "Edited", False, "Edited", 0),
])
def test_pending_restart_reconciles_current_title(setup_titles, operation, current, open_window, expected, writes_expected):
    project, fake, card, openings = setup_titles
    if not open_window:
        openings.clear()
    source, target = (("Review Agents", "🔥 Review Agents") if operation == "add"
                      else ("🔥 Review Agents", "Review Agents"))
    card["name"] = current
    def seed(entry):
        entry.update(state="pending_" + operation, confirmed_source="Review Agents",
                     confirmed_target="🔥 Review Agents", confirmed_source_fires=0,
                     opening_id="opening-1", pending={"op": operation, "source": source,
                                                       "target": target, "opening_id": "opening-1"})
    titles._update_entry(project, card["id"], seed)
    titles.reconcile(project)
    assert card["name"] == expected
    assert len(writes(fake, card)) == writes_expected


def clear_retry(project, card):
    titles._update_entry(project, card["id"], lambda entry: entry.update(retry_at=None))


@pytest.mark.parametrize("operation", ["add", "remove"])
def test_lost_response_recovers_without_repeating_write(setup_titles, operation):
    project, fake, card, openings = setup_titles
    if operation == "remove":
        titles.reconcile(project)
        openings.clear()
    before = len(writes(fake, card))
    fake.inject("PUT", r"/1/cards/.*", "late_success", 1)
    titles.reconcile(project)
    entry = titles.view(project).entries[card["id"]]
    assert entry["state"] == "pending_" + operation
    assert len(writes(fake, card)) == before + 1
    clear_retry(project, card)
    titles.reconcile(project)
    assert len(writes(fake, card)) == before + 1
    assert card["name"] == ("🔥 Review Agents" if operation == "add" else "Review Agents")
    assert titles.view(project).entries.get(card["id"], {}).get("state", "none") == ("owned" if operation == "add" else "none")


def test_stale_prefix_repair_preserves_owned_fire(setup_titles):
    from kankan import dispatcher
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    titles.mutate_workflow_title(project, card["id"], lambda name: "👷 " + name)
    card["idList"] = project.cfg.lists["analysis"]
    lone = fake.add_card(project.cfg.lists["analysis"], "🔥 User title")
    snapshot = project.board.snapshot(LIVE)
    removed = dispatcher.remove_stale_prefixes(project, snapshot, lambda card_id: False)
    assert card["id"] in removed
    assert lone["id"] not in removed
    assert card["name"] == "🔥 Review Agents"
    assert lone["name"] == "🔥 User title"


@pytest.mark.parametrize("disposition", ["moved", "archived", "deleted"])
def test_cleanup_ineligible_or_deleted_card(setup_titles, monkeypatch, disposition):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    monkeypatch.setattr(fastpoll, "drop_window", lambda project, card_id, why: openings.pop(card_id, None))
    if disposition == "moved":
        card["idList"] = project.cfg.lists["analysis"]
    elif disposition == "archived":
        card["closed"] = True
    else:
        del fake.state["cards"][card["id"]]
    # Force a live reconciliation even though the window is still open.
    titles._reconcile_one(project, card["id"], force=True)
    assert card["id"] not in openings
    assert titles.view(project).entries.get(card["id"], {}).get("state", "none") == "none"
    if disposition != "deleted":
        assert card["name"] == "Review Agents"
        assert card["closed"] is (disposition == "archived")
    else:
        assert len(writes(fake, card)) == 1


def test_transient_cleanup_retries_at_ordinary_pace(setup_titles):
    import time
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    fake.inject("PUT", r"/1/cards/.*", "503", 1)
    before = time.time()
    titles.reconcile(project)
    retry = titles.view(project).entries[card["id"]]["retry_at"]
    assert before + project.settings.get("poll_seconds") <= retry <= time.time() + project.settings.get("poll_seconds")
    assert card["name"] == "🔥 Review Agents"
    clear_retry(project, card)
    titles.reconcile(project)
    assert card["name"] == "Review Agents"


def test_cleanup_does_not_write_manually_removed_or_unowned_title(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    card["name"] = "Edited"
    openings.clear()
    titles.reconcile(project)
    assert card["name"] == "Edited"
    assert len(writes(fake, card)) == 1
    card["name"] = "🔥 User title"
    titles.reconcile(project)
    assert card["name"] == "🔥 User title"
    assert len(writes(fake, card)) == 1
