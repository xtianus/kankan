"""Ownership and reconciliation of the fast-poll title indicator."""
import dataclasses
import threading

import pytest

from kankan import boardsettings, fastpoll, fastpoll_titles as titles
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from tests.helpers import bind_project


@pytest.fixture
def setup_titles(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    card = fake_trello.add_card(project.cfg.lists["kankan"], "Review Agents")
    openings = {card["id"]: "opening-1"}
    state = boardsettings.load(project)
    state.settings["review"] = {"card_id": card["id"]}
    boardsettings._save(project, state)
    monkeypatch.setattr(fastpoll, "open_windows_meta",
                        lambda project, now=None: {card_id: (opening, fastpoll.SETTINGS)
                                                   for card_id, opening in openings.items()})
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
    observed = project.board.card(card["id"], LIVE)
    decorated = dataclasses.replace(observed, name="🔥 Review Agents", sent_at=mark)
    assert titles.effective_name(decorated, journal) == "Review Agents"
    assert titles.effective_name(dataclasses.replace(decorated, sent_at=mark + 1), journal) == "🔥 Review Agents"
    observed = project.board.card(card["id"], LIVE)
    titles.retire_observed(project, [dataclasses.replace(observed, sent_at=mark + 1)])
    assert titles.view(project).entries[card["id"]]["recent_removal"] is not None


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
    monkeypatch.setattr(fastpoll, "drop_window", lambda project, card_id, why, **kwargs: openings.pop(card_id, None))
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


def test_403_access_error_schedules_retry_and_isolates_other_cards(setup_titles):
    project, fake, card, openings = setup_titles
    other = fake.add_card(project.cfg.lists["kankan"], "Other Agents")
    openings[other["id"]] = "opening-1"
    titles.reconcile(project)
    openings.clear()
    first, second = sorted((card, other), key=lambda c: c["id"])  # the failing card is reconciled first
    fake.inject("GET", r"/1/cards/" + first["id"] + "$", "403")
    titles.reconcile(project)
    assert titles.view(project).entries[first["id"]]["retry_at"] is not None
    assert first["name"].startswith("🔥 ")
    assert not second["name"].startswith("🔥")


def test_workflow_rename_during_pending_remove_keeps_owned_for_cleanup(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    fake.inject("PUT", r"/1/cards/.*", "503", 1)
    titles.reconcile(project)
    assert titles.view(project).entries[card["id"]]["state"] == "pending_remove"
    assert card["name"] == "🔥 Review Agents"
    titles.mutate_workflow_title(project, card["id"], lambda name: "👷 " + name)
    entry = titles.view(project).entries[card["id"]]
    assert card["name"] == "🔥 👷 Review Agents"
    assert entry["state"] == "owned"
    assert entry["pending"] is None
    titles.reconcile(project)
    assert card["name"] == "👷 Review Agents"


def test_initial_live_get_failure_keeps_retry_deadline(setup_titles, monkeypatch):
    project, fake, card, openings = setup_titles
    reads = []

    def failing_card(card_id, fresh):
        reads.append(card_id)
        raise KankanError(Status.NETWORK_ERROR, "offline")

    monkeypatch.setattr(project.board, "card", failing_card)
    titles.reconcile(project)
    retry = titles.view(project).entries[card["id"]]["retry_at"]
    assert retry is not None
    assert not titles.due(project, retry - 0.5)
    assert not titles.due(project)
    titles.reconcile(project)
    titles.reconcile(project)
    assert reads == [card["id"]]
    assert titles.view(project).entries[card["id"]]["retry_at"] == retry


def test_stale_read_does_not_retire_newer_ack(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    ack = titles.view(project).entries[card["id"]]["ack"]
    old = dataclasses.replace(project.board.card(card["id"], LIVE), name="Review Agents")
    titles.retire_observed(project, [dataclasses.replace(old, sent_at=ack["mark"] - 1)])
    assert titles.view(project).entries[card["id"]]["ack"] == ack
    titles.retire_observed(project, [dataclasses.replace(old, sent_at=ack["mark"] + 1)])
    assert titles.view(project).entries[card["id"]]["ack"] is None


def test_lost_add_response_with_user_edit_keeping_fire_does_not_add_second_fire(setup_titles):
    project, fake, card, openings = setup_titles
    card["name"] = "🔥 Edited"
    titles._update_entry(project, card["id"], lambda entry: entry.update(
        state="pending_add", pending={"op": "add", "source": "Review Agents", "target": "🔥 Review Agents",
                                      "opening_id": "opening-1"}))
    titles.reconcile(project)
    titles.reconcile(project)
    entry = titles.view(project).entries[card["id"]]
    assert entry["state"] == "none"
    assert entry["suppressed_opening_id"] == "opening-1"
    assert card["name"] == "🔥 Edited"
    assert not writes(fake, card)


def test_confirmed_deletion_removes_entire_journal_entry(setup_titles, monkeypatch):
    project, fake, card, openings = setup_titles
    monkeypatch.setattr(fastpoll, "drop_window", lambda project, card_id, why, **kwargs: openings.pop(card_id, None))
    titles._update_entry(project, card["id"], lambda entry: entry.update(
        ack={"mark": 1.0}, recent_removal={"decorated": "🔥 Review Agents", "mark": 1.0},
        suppressed_opening_id="opening-1"))
    openings[card["id"]] = "opening-2"  # a new opening makes the entry due
    del fake.state["cards"][card["id"]]
    titles.reconcile(project)
    assert card["id"] not in titles.view(project).entries


def test_window_expiring_before_add_put_aborts_without_writing(setup_titles, monkeypatch):
    project, fake, card, openings = setup_titles
    update = titles._update_entry
    saved = []

    def closing_update(project, card_id, updater):
        entry = update(project, card_id, updater)
        if entry["state"] == "pending_add":
            saved.append(entry["pending"])
            openings.clear()
        return entry

    monkeypatch.setattr(titles, "_update_entry", closing_update)
    titles.reconcile(project)
    assert len(saved) == 1
    assert not writes(fake, card)
    assert card["name"] == "Review Agents"
    assert titles.view(project).entries.get(card["id"], {}).get("pending") is None


def test_workflow_rename_after_cleanup_respects_user_restored_fire(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    titles.reconcile(project)
    assert titles.view(project).entries[card["id"]]["recent_removal"] is not None
    fake.user_rename(card["id"], "🔥 Review Agents")
    titles.mutate_workflow_title(project, card["id"], lambda name: "👷 " + name)
    assert card["name"] == "👷 🔥 Review Agents"


def test_title_lock_uses_deterministic_bounded_buckets(setup_titles):
    project, _, _, _ = setup_titles
    directory = project.paths.kankan_dir / "title-locks"
    with titles.title_lock(project, "same-card"):
        pass
    first = set(directory.iterdir())
    with titles.title_lock(project, "same-card"):
        pass
    assert set(directory.iterdir()) == first
    for number in range(256):
        with titles.title_lock(project, f"card-{number}"):
            pass
    files = list(directory.iterdir())
    assert len(files) <= 64
    assert all(path.name.startswith("bucket-") and path.name.endswith(".lock") for path in files)


def test_reconcile_prunes_only_closed_stale_fences(setup_titles, monkeypatch):
    project, _, card, openings = setup_titles
    now = 10000.0
    monkeypatch.setattr(titles.time, "time", lambda: now)
    stale = now - titles._STALE_FENCE_SECONDS - 1
    entries = {
        "suppressed": {"suppressed_opening_id": "old"},
        "stale-removal": {"recent_removal": {"mark": stale}},
        "stale-ack": {"ack": {"mark": stale}},
        "fresh": {"recent_removal": {"mark": now}, "ack": {"mark": now}},
        card["id"]: {"suppressed_opening_id": openings[card["id"]]},
    }
    for card_id, entry in entries.items():
        titles._update_entry(project, card_id, lambda current, entry=entry: current.update(entry))
    titles.reconcile(project)
    remaining = titles.view(project).entries
    assert set(remaining) == {"fresh", card["id"]}
    assert remaining["fresh"]["recent_removal"]["mark"] == now
    assert remaining["fresh"]["ack"]["mark"] == now
    assert remaining[card["id"]]["suppressed_opening_id"] == openings[card["id"]]


def test_prune_preserves_suppression_from_window_opened_mid_reconcile(setup_titles, monkeypatch):
    project, _, card, openings = setup_titles
    new_card = "new-card"

    def reconcile_one(project, card_id, *, force=False, archived_lists=None, observed=None):
        openings[new_card] = "new-opening"
        titles._update_entry(project, new_card, lambda entry: entry.update(suppressed_opening_id="new-opening"))

    monkeypatch.setattr(titles, "_reconcile_one", reconcile_one)
    titles.reconcile(project)
    assert titles.view(project).entries[new_card]["suppressed_opening_id"] == "new-opening"


def test_window_reopens_before_remove_put(setup_titles, monkeypatch):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    update = titles._update_entry

    def reopening(project, card_id, updater):
        entry = update(project, card_id, updater)
        if entry["state"] == "pending_remove":
            openings[card_id] = "opening-2"
        return entry

    monkeypatch.setattr(titles, "_update_entry", reopening)
    titles.reconcile(project)
    entry = titles.view(project).entries[card["id"]]
    assert len(writes(fake, card)) == 1
    assert (entry["state"], entry["opening_id"], entry["pending"]) == ("owned", "opening-2", None)
    monkeypatch.setattr(titles, "_update_entry", update)
    openings.clear()
    titles.reconcile(project)
    assert card["name"] == "Review Agents"
    assert len(writes(fake, card)) == 2


def test_fresh_card_reads_preserve_restored_user_fire(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    openings.clear()
    titles.reconcile(project)
    fake.user_rename(card["id"], "🔥 Review Agents")
    direct = project.board.card(card["id"], LIVE)
    thread = project.board.card_thread(card["id"], LIVE)[0]
    snapshot = project.board.snapshot(LIVE)
    row = snapshot.cards[card["id"]]
    for observed in (direct, thread, row):
        assert observed.sent_at is not None
        assert titles.effective_title(project, observed) == "🔥 Review Agents"


def test_manual_removal_preserves_old_read_projection(setup_titles):
    project, fake, card, openings = setup_titles
    titles.reconcile(project)
    old = project.board.card(card["id"], LIVE)
    fake.user_rename(card["id"], "Review Agents")
    titles.reconcile(project, [project.board.card(card["id"], LIVE)])
    assert titles.effective_name(old, titles.view(project)) == "Review Agents"


def test_reconcile_fix_preserves_owned_fire_on_workflow_card(git_repo, fake_trello, monkeypatch, capsys):
    """F§6, F§11 test 8: ``kankan reconcile --fix`` keeps an owned ``🔥 `` on workflow cards."""
    import json
    import time

    from kankan import cli as v2_cli
    from kankan.cards import Record
    from kankan.refstore import card_ref
    from tests.helpers import write_settings

    plugin = "kankan-test-powerup"
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    write_settings(project.main_checkout, {"fast_poll_power_up_id": plugin, "turbo_mode": "no"})

    stranded = fake_trello.add_card(project.cfg.lists["impl"], "👷 Stranded card")
    stale = fake_trello.add_card(project.cfg.lists["impl"], "👷 Held-less card")
    plain = fake_trello.add_card(project.cfg.lists["analysis"], "Open workflow card")
    lone = fake_trello.add_card(project.cfg.lists["analysis"], "🔥 User title")
    record = Record(card=stale["id"], short=stale["shortLink"], stage="impl")
    project.refs.create(card_ref(stale["id"]), project.refs.write_blob(record.to_dict()))
    now_ms = time.time() * 1000
    for target in (stranded, stale, plain):
        fake_trello.set_card_plugin_data(target["id"], plugin, {"presenceAt": now_ms})

    fastpoll.observe(project, project.board.snapshot(LIVE))
    assert stranded["name"] == "🔥 👷 Stranded card"
    assert stale["name"] == "🔥 👷 Held-less card"
    assert plain["name"] == "🔥 Open workflow card"

    code = v2_cli.main(["reconcile", "--fix", "--json"])
    out, err = capsys.readouterr()
    assert code == 0, err
    issues = json.loads(out)["data"]
    fixed = {(issue["kind"], issue["subject"]) for issue in issues if issue["fixed"]}
    assert ("stranded_card_moved", stranded["id"]) in fixed
    assert ("stale_prefix_removed", stale["id"]) in fixed
    assert not any(issue["kind"] == "stale_prefix" and not issue["fixed"] for issue in issues)

    assert stranded["idList"] == project.cfg.lists["analysis"]
    assert stranded["name"] == "🔥 Stranded card"
    assert stale["idList"] == project.cfg.lists["impl"]
    assert stale["name"] == "🔥 Held-less card"
    assert plain["name"] == "🔥 Open workflow card"
    assert lone["name"] == "🔥 User title"
    entries = titles.view(project).entries
    for target, expected in ((stranded, "Stranded card"), (stale, "Held-less card"), (plain, "Open workflow card")):
        assert entries[target["id"]]["state"] == "owned"
        assert entries[target["id"]]["confirmed_source"] == expected
