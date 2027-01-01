"""Offline checks for limit-implementer-label F§5 and T§6."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from kankan import (analysis, auditlog, boardsettings, checklists, clock, deps, dispatcher, globalcommands,
                    inspector_publish, instances, instancestate, limit_reassign, login, model_catalog,
                    normalization_reset, usage, workflow, worktrees)
from kankan.boardreader import LIVE
from kankan.cards import Record
from kankan.errors import KankanError, Status
from kankan.refstore import card_ref, instance_ref
from tests.test_dispatcher_cycle import (CLAUDE, CODEX, PAUSE_CLAUDE, add_item, both_types, fake, items,
                                         project, reading, record_of, run, sent_back, store, tick_reserve)
from tests.test_force_start import configure, plan_branch


def label_present(fake, raw, label):
    return label in fake.state["cards"][raw["id"]]["idLabels"]


def removed(report, raw):
    return (raw["id"], "implementer_label_removed") in report.unheld


def save_instance_state(project, name, **fields):
    def put(value):
        for key, val in fields.items():
            setattr(value, key, val)
    instancestate.update_state(project.paths, name, put)


def add_stalled_instance(project, fake, name, agent_type):
    phase = name.split("-", 1)[0]
    held = fake.add_card(project.cfg.lists[phase], f"Held by {name}")
    project.refs.create(instance_ref(name), project.refs.write_blob(instances.new_blob(name, agent_type)))
    save_instance_state(project, name, state="working", launcher_state="limited",
                        task={"card": held["id"], "id": f"task-{name}"})
    store(project, Record(card=held["id"], short=held["shortLink"], stage=phase, holder=name,
                          holder_type=agent_type, assignment="c" * 16, held="active", session=f"s-{name}"))


def add_busy_instance(project, name, agent_type, card_id, *, state="working"):
    project.refs.create(instance_ref(name), project.refs.write_blob(instances.new_blob(name, agent_type)))
    save_instance_state(project, name, state=state, launcher_state=state)
    store(project, Record(card=card_id, short=card_id[-8:], stage="impl", holder=name, holder_type=agent_type,
                          assignment="b" * 16, held="active", session="s1"))


def run_implementer_labels(project):
    actor = dispatcher.occupy_lease(project)
    cycle = dispatcher.Cycle(project, actor, lambda _p, _n: True, None)
    dispatcher._read(cycle)
    dispatcher._implementer_labels(cycle)
    return cycle.report


def set_check_limit(monkeypatch, harness, contributors):
    monkeypatch.setattr(boardsettings, "limit_blocks",
                        lambda _project: {harness: {"contributors": list(contributors), "cause": "usage limit"}})


def test_stalled_analyst_and_used_up_daily_window_frees_returned_card(project, fake, virtual_time):
    """F§5 test 1: stalled analyst + 0% allowance frees a returned card and unblocks an overlapping card."""
    both_types(project)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    reading(project, "claude", short=100, week=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Returned", test_failures=1, review_cycle=1, claim_order=3)
    branch = worktrees.branch_name(raw["shortLink"])
    # Earlier returned card touches src/a.py; a later card also touches src/a.py.
    plan_branch(project, fake, raw["id"], ["src/a.py"], stage="impl", implementer_type=CLAUDE,
                test_failures=1, review_cycle=1, claim_order=3)
    later = fake.add_card(project.cfg.lists["impl"], "Later overlapping")
    plan_branch(project, fake, later["id"], ["src/a.py"])
    before = list(fake.card_comments(raw["id"]))
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    rec = record_of(project, raw["id"])
    assert rec.holder_type == CODEX
    assert rec.test_failures == 1
    assert rec.review_cycle == 1
    assert rec.claim_order == 3
    assert rec.branch == branch
    assert rec.plan is not None and rec.plan["path"] == f"aiplans/{raw['shortLink']}_plan.md"
    assert project.cfg.labels["error"] not in fake.state["cards"][raw["id"]]["idLabels"]
    assert fake.card_comments(raw["id"]) == before
    assert report.reasons[later["id"]].startswith("overlaps")
    # Once Codex finishes the returned card, the later overlapping card is no longer held up by Claude's reset.
    fake.user_move(raw["id"], project.cfg.lists["done"])
    value = project.refs.read(card_ref(raw["id"]))
    assert project.refs.update(card_ref(raw["id"]),
                               project.refs.write_blob(record_of(project, raw["id"]).evolve(
                                   holder=None, holder_type=None, held=None, assignment=None).to_dict()),
                               value.oid)
    save_instance_state(project, rec.holder, state="idle", launcher_state="idle")
    run(project)
    run(project)
    assert record_of(project, later["id"]).holder_type == CODEX


@pytest.mark.parametrize("usage_state", ["positive", "stale", "unknown"])
def test_stalled_instance_alone_frees_both_label_forms_without_usage_read(project, fake, virtual_time, monkeypatch,
                                                                          usage_state):
    """F§5 test 2: stalled instance removes both impl: and legacy bare labels immediately without waiting for usage."""
    both_types(project)
    monkeypatch.setattr(usage, "_skipped", lambda: False)
    monkeypatch.setattr(usage, "refresh_due", lambda _proj: None)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    if usage_state == "positive":
        reading(project, "claude", short=20)
    elif usage_state == "stale":
        reading(project, "claude", short=20, age=300)
    reading(project, "codex", short=10)
    refreshed = []
    monkeypatch.setattr(usage, "refresh", lambda proj, harnesses: refreshed.extend(harnesses))
    raw, label = sent_back(project, fake, "Stalled")
    bare = fake.add_label(project.cfg.board_id, CLAUDE, "yellow")
    unrelated = fake.add_label(project.cfg.board_id, "priority", "green")
    fake.user_label(raw["id"], bare["id"])
    fake.user_label(raw["id"], unrelated["id"])
    before = list(fake.card_comments(raw["id"]))
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert not label_present(fake, raw, bare["id"])
    assert label_present(fake, raw, unrelated["id"])
    assert record_of(project, raw["id"]).holder_type == CODEX
    assert "claude" not in refreshed
    assert fake.card_comments(raw["id"]) == before


def test_model_check_usage_limit_frees_card_immediately(project, fake, virtual_time, monkeypatch):
    """F§5 test 3: model-check usage limit frees the card with no comment and no Error."""
    both_types(project)
    set_check_limit(monkeypatch, "claude", [CLAUDE])
    reading(project, "claude", short=20)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Check limited")
    before = list(fake.card_comments(raw["id"]))
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX
    assert project.cfg.labels["error"] not in fake.state["cards"][raw["id"]]["idLabels"]
    assert fake.card_comments(raw["id"]) == before


@pytest.mark.parametrize("short, week, age, reset", [
    (100, 20, 0, 7200),
    (100, 20, 180, 7200),
    (100, 20, 0, 900),
    (10, 100, 0, 7200),
])
def test_used_up_reading_frees_the_card_immediately(project, fake, virtual_time, short, week, age, reset):
    """F§5 tests 4 and 5: usable 0% (short or week), including an old reading (>2 min, <=30 min) and a 15-min reset."""
    both_types(project)
    reading(project, "claude", short=short, week=week, short_in=reset, age=age)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Returned", review_cycle=1)
    before = list(fake.card_comments(raw["id"]))
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX
    assert record_of(project, raw["id"]).review_cycle == 1
    assert not any("Error" in comment for comment in fake.card_comments(raw["id"]))
    assert fake.card_comments(raw["id"]) == before


@pytest.mark.parametrize("scenario", ["stale_positive", "passed_reset"])
def test_stale_or_passed_reset_reading_waits_for_fresh_reading(project, fake, virtual_time, monkeypatch, scenario):
    """F§5 test 4: stale >0% reading or passed reset keeps label while reading usage, then frees on fresh 0%."""
    both_types(project)
    monkeypatch.setattr(usage, "_skipped", lambda: False)
    if scenario == "stale_positive":
        reading(project, "claude", short=20, short_in=7200, age=300)
    else:
        reading(project, "claude", short=100, short_in=-60, age=300)
    reading(project, "codex", short=10)
    refreshed = []
    monkeypatch.setattr(usage, "refresh", lambda proj, harnesses: refreshed.extend(harnesses))
    monkeypatch.setattr(usage, "refresh_due", lambda proj: None)
    raw, label = sent_back(project, fake, "Stale or reset")
    first = run(project)
    assert not removed(first, raw)
    assert label_present(fake, raw, label)
    assert first.reasons[raw["id"]] == dispatcher.READING_USAGE
    assert "claude" in refreshed
    # Fresh reading confirms 0% left -> next poll frees card and Codex takes it.
    reading(project, "claude", short=100, short_in=7200, age=0)
    second = run(project)
    assert removed(second, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX


@pytest.mark.parametrize("mode", ["failed_old", "unsupported"])
def test_unknown_or_failed_allowance_keeps_label(project, fake, virtual_time, monkeypatch, mode):
    """F§5 test 4: failed readings beyond KEEP_SECONDS or unsupported harness never count as used up."""
    both_types(project)
    reading(project, "codex", short=10)
    monkeypatch.setattr(usage, "refresh", lambda proj, harnesses: None)
    monkeypatch.setattr(usage, "refresh_due", lambda proj: None)
    if mode == "failed_old":
        reading(project, "claude", short=100, short_in=7200, age=usage.KEEP_SECONDS + 60)
        adapter = boardsettings.adapters_for(project)["claude"]
        usage._store(usage.cache_key(adapter), {"short": None, "week": None,
                                                "at": clock.now().timestamp() - usage.KEEP_SECONDS - 60,
                                                "tried_at": clock.now().timestamp(), "error": "timeout"})
    else:
        real_adapters = boardsettings.adapters_for

        def no_claude_usage(proj):
            found = dict(real_adapters(proj))
            from dataclasses import replace
            found["claude"] = replace(found["claude"], usage={})
            return found

        monkeypatch.setattr(boardsettings, "adapters_for", no_claude_usage)
    raw, label = sent_back(project, fake, "Unknown " + mode)
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CLAUDE


@pytest.mark.parametrize("codex_state", ["working", "waitinguser"])
@pytest.mark.parametrize("claude_recovers", [False, True])
def test_busy_alternative_frees_card_and_label_does_not_return(project, fake, virtual_time, codex_state,
                                                               claude_recovers):
    """F§5 test 6: busy or at-max alternative frees card with Force start offered; removed label never returns."""
    both_types(project)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    reading(project, "claude", short=10)
    reading(project, "codex", short=10)
    busy = fake.add_card(project.cfg.lists["impl"], "Busy codex")
    add_busy_instance(project, "impl-codex-1", CODEX, busy["id"], state=codex_state)
    raw, label = sent_back(project, fake, "Waiting for codex")
    first = run(project)
    assert removed(first, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder is None
    assert checklists.FORCE_START in items(fake, raw["id"], checklists.USER_COMMANDS)
    if claude_recovers:
        # Claude recovers before Codex finishes: removed label does not return and Claude can take it normally.
        save_instance_state(project, "analysis-claude-1", state="working", launcher_state="working")
        second = run(project)
        assert not label_present(fake, raw, label)
        assert record_of(project, raw["id"]).holder_type == CLAUDE
    else:
        # Codex finishes its current card and takes the waiting card.
        fake.user_move(busy["id"], project.cfg.lists["done"])
        value = project.refs.read(card_ref(busy["id"]))
        assert project.refs.update(card_ref(busy["id"]),
                                   project.refs.write_blob(record_of(project, busy["id"]).evolve(
                                       holder=None, holder_type=None, held=None, assignment=None).to_dict()),
                                   value.oid)
        save_instance_state(project, "impl-codex-1", state="idle", launcher_state="idle")
        run(project)
        second = run(project)
        assert record_of(project, raw["id"]).holder_type == CODEX


@pytest.mark.parametrize("codex_outcome", ["available", "used_up", "busy_unknown"])
def test_stale_or_unknown_alternative_allowance(project, fake, virtual_time, monkeypatch, codex_outcome):
    """F§5 test 7: stale or unknown alternative frees the card; if fresh reading is 0%, removed label stays gone."""
    both_types(project)
    monkeypatch.setattr(usage, "_skipped", lambda: False)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    reading(project, "claude", short=10)
    refreshed = []
    monkeypatch.setattr(usage, "refresh", lambda proj, harnesses: refreshed.extend(harnesses))
    monkeypatch.setattr(usage, "refresh_due", lambda proj: None)
    if codex_outcome == "busy_unknown":
        busy = fake.add_card(project.cfg.lists["impl"], "Busy codex")
        add_busy_instance(project, "impl-codex-1", CODEX, busy["id"], state="working")
    else:
        reading(project, "codex", short=10, age=300)
    raw, label = sent_back(project, fake, "Stale alt")
    first = run(project)
    assert removed(first, raw)
    assert not label_present(fake, raw, label)
    if codex_outcome == "busy_unknown":
        assert record_of(project, raw["id"]).holder is None
        assert checklists.FORCE_START in items(fake, raw["id"], checklists.USER_COMMANDS)
        return
    assert first.reasons[raw["id"]] == dispatcher.READING_USAGE
    assert "codex" in refreshed
    if codex_outcome == "available":
        reading(project, "codex", short=10, age=0)
        second = run(project)
        assert record_of(project, raw["id"]).holder_type == CODEX
    else:
        reading(project, "codex", short=100, age=0)
        second = run(project)
        assert not label_present(fake, raw, label)
        assert record_of(project, raw["id"]).holder is None
        assert "codex allowance used up" in second.reasons[raw["id"]]


@pytest.mark.parametrize("restriction", ["only use claude for implementation", "do not use codex for implementation"])
def test_restricted_card_keeps_the_label(project, fake, virtual_time, restriction):
    """F§5 test 8: card restrictions exclude the alternative."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Restricted")
    add_item(project, raw["id"], checklists.WORKFLOW, restriction, True)
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert not report.assignments
    assert "allowance used up" in report.reasons[raw["id"]]


def test_reserved_alternative_does_not_offer_force_start(project, fake, virtual_time):
    """F§5 test 8: the existing label keeps the reserved alternative out of the offer."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=85)
    tick_reserve(project, fake, "codex")
    raw, label = sent_back(project, fake, "Reserved alternative")
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert checklists.FORCE_START not in items(fake, raw["id"], checklists.USER_COMMANDS)
    assert "allowance used up" in report.reasons[raw["id"]]


@pytest.mark.parametrize("obstacle", [
    "only_harness", "paused", "used_up", "stalled", "check_limit",
    "logged_out", "unverified", "cost_refused", "not_starting",
])
def test_no_other_implementer_can_take_over(project, fake, virtual_time, monkeypatch, obstacle):
    """F§5 test 8: every obstacle on the alternative keeps the labelled type's label."""
    if obstacle == "only_harness":
        configure(project, [CLAUDE])
    else:
        both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=100 if obstacle == "used_up" else 10)
    if obstacle == "paused":
        globalcommands.save(project.paths, {"codex": {"always": {"until": None, "name": None}}})
    elif obstacle == "stalled":
        add_stalled_instance(project, fake, "analysis-codex-1", CODEX)
    elif obstacle == "check_limit":
        set_check_limit(monkeypatch, "codex", [CODEX])
    elif obstacle == "logged_out":
        monkeypatch.setattr(login, "out", lambda _paths: {"codex"})
    elif obstacle == "unverified":
        monkeypatch.setattr(boardsettings, "check_status",
                            lambda _proj, agent_type: "failed" if agent_type.harness == "codex" else "ok")
    elif obstacle == "cost_refused":
        monkeypatch.setattr(boardsettings, "cost_refused",
                            lambda _proj, _phase, agent_type: agent_type.harness == "codex")
    elif obstacle == "not_starting":
        project.refs.create(instance_ref("impl-codex-1"),
                            project.refs.write_blob(instances.new_blob("impl-codex-1", CODEX)))
        save_instance_state(project, "impl-codex-1",
                            start_failures={"count": project.settings.get("start_failure_threshold"),
                                            "since": "2026-12-30T00:00:00Z"})
    raw, label = sent_back(project, fake, "No alt " + obstacle)
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert not report.assignments
    assert "claude allowance used up" in report.reasons[raw["id"]]


@pytest.mark.parametrize("limit_kind", ["paid_stalled", "paid_check", "free_stalled", "free_check"])
def test_free_type_unaffected_by_paid_limits_but_stopped_by_free_limit(project, fake, virtual_time, monkeypatch,
                                                                      limit_kind):
    """F§5 test 9: free type ignores paid limits and 0% allowance, but loses label on a free type's limit."""
    both_types(project)
    # Treat CLAUDE as a free type on its harness, with a distinct paid type on the same harness.
    paid_claude = "claude-sonnet56-high"
    monkeypatch.setattr(model_catalog, "is_free", lambda _adapters, agent_type: agent_type.name == CLAUDE)
    reading(project, "claude", short=100, week=100)
    reading(project, "codex", short=10)
    if limit_kind == "paid_stalled":
        add_stalled_instance(project, fake, "analysis-claude-1", paid_claude)
    elif limit_kind == "paid_check":
        set_check_limit(monkeypatch, "claude", [paid_claude])
    elif limit_kind == "free_stalled":
        add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    else:
        set_check_limit(monkeypatch, "claude", [CLAUDE])
    raw, label = sent_back(project, fake, "Free type " + limit_kind)
    report = run(project)
    if limit_kind.startswith("paid_"):
        assert not removed(report, raw)
        assert label_present(fake, raw, label)
        assert record_of(project, raw["id"]).holder_type == CLAUDE
    else:
        assert removed(report, raw)
        assert not label_present(fake, raw, label)
        assert record_of(project, raw["id"]).holder_type == CODEX


def test_free_alternative_can_take_over(project, fake, virtual_time, monkeypatch):
    """F§5 test 10: a free alternative takes over even when its harness is 0%, reserved, and paid-limited."""
    both_types(project)
    paid_codex = "codex-gpt61terra-high"
    monkeypatch.setattr(model_catalog, "is_free", lambda _adapters, agent_type: agent_type.name == CODEX)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    add_stalled_instance(project, fake, "analysis-codex-1", paid_codex)
    set_check_limit(monkeypatch, "codex", [paid_codex])
    reading(project, "claude", short=10)
    reading(project, "codex", short=100, week=100)
    tick_reserve(project, fake, "codex")
    raw, label = sent_back(project, fake, "Free alt")
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX


def test_held_card_stalled_by_limit_is_unaffected(project, fake, virtual_time):
    """F§5 test 11: a card held by a stalled agent keeps its holder and label and gets Reassign."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Held stalled", holder="impl-claude-1", holder_type=CLAUDE,
                           assignment="a" * 16, held="active", session="s1")
    project.refs.create(instance_ref("impl-claude-1"),
                        project.refs.write_blob(instances.new_blob("impl-claude-1", CLAUDE)))
    save_instance_state(project, "impl-claude-1", state="working", launcher_state="limited",
                        task={"card": raw["id"], "id": "t1"})
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    rec = record_of(project, raw["id"])
    assert rec.holder == "impl-claude-1"
    assert limit_reassign.other_types(project, project.board.card(raw["id"], LIVE), rec) == [CODEX]


@pytest.mark.parametrize("recover", [False, True])
def test_hold_delays_limit_removal_until_it_clears(project, fake, virtual_time, recover):
    """F§5 test 12: the labelled harness may recover while HOLD blocks the card."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Held")
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    assert not removed(run(project), raw)
    assert label_present(fake, raw, label)
    if recover:
        reading(project, "claude", short=10)
    fake.user_label(raw["id"], project.cfg.labels["hold"], add=False)
    report = run(project)
    assert removed(report, raw) is (not recover)
    assert record_of(project, raw["id"]).holder_type == (CLAUDE if recover else CODEX)


@pytest.mark.parametrize("blocker", ["dependency", "overlap", "revised_plan", "revised_plan_comment"])
def test_ineligible_cards_keep_label_until_blocker_clears(project, fake, virtual_time, blocker):
    """F§5 test 12: dependency, overlap, or Revised plan accepted wait (tick or comment) keeps label until cleared."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    if blocker == "dependency":
        dep = fake.add_card(project.cfg.lists["review"], "Dependency")
        raw, label = sent_back(project, fake, "Dependent")
        fake.add_attachment(raw["id"], dep["url"])
    elif blocker == "overlap":
        started = fake.add_card(project.cfg.lists["review"], "Started")
        plan_branch(project, fake, started["id"], ["src/a.py"], stage="review", claim_order=1)
        raw, label = sent_back(project, fake, "Overlapping")
        plan_branch(project, fake, raw["id"], ["src/a.py"], stage="impl", implementer_type=CLAUDE)
    else:
        requested_at = (datetime.now(timezone.utc) - timedelta(hours=1)
                        if blocker == "revised_plan_comment" else datetime.now(timezone.utc)).isoformat()
        raw, label = sent_back(project, fake, "Needs approval",
                               plan={"path": "aiplans/p.md", "revised": True, "revised_approved": False,
                                     "approval_requested_at": requested_at})
        add_item(project, raw["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, False)
    first = run(project)
    assert not removed(first, raw)
    assert label_present(fake, raw, label)
    # Clear the blocker while Claude is still used up -> next poll removes label and Codex takes it.
    if blocker == "dependency":
        fake.user_move(dep["id"], project.cfg.lists["done"])
    elif blocker == "overlap":
        fake.user_move(started["id"], project.cfg.lists["done"])
    elif blocker == "revised_plan_comment":
        fake.user_comment(raw["id"], "Please revise step 2")
    else:
        item = next(item for checklist in fake.state["checklists"].values()
                    if checklist["idCard"] == raw["id"] for item in checklist["checkItems"]
                    if item["name"] == analysis.REVISED_PLAN_ITEM)
        fake.user_tick_check_item(raw["id"], item["id"], True)
    second = run(project)
    assert removed(second, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX


def test_paused_label_is_removed_even_on_hold(project, fake, virtual_time):
    """F§5 test 13: the pre-existing pause rule takes precedence."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Held")
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    globalcommands.save(project.paths, PAUSE_CLAUDE)
    assert removed(run(project), raw)
    assert not label_present(fake, raw, label)


def test_obsolete_label_is_removed_even_on_hold(project, fake, virtual_time):
    """F§5 test 13: the obsolete-type rule is independent of eligibility."""
    configure(project, [CODEX])
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Obsolete on HOLD")
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    assert removed(run(project), raw)
    assert not label_present(fake, raw, label)


def test_reserved_label_is_removed_even_on_hold(project, fake, virtual_time):
    """F§5 test 13: reserve removal also precedes eligibility."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    raw, label = sent_back(project, fake, "Reserved on HOLD")
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    assert removed(run(project), raw)
    assert not label_present(fake, raw, label)


def test_precedence_on_dependency_blocked_card(project, fake, virtual_time):
    """F§5 test 13: reserve removal still removes Claude's label on a dependency-blocked card."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    dep = fake.add_card(project.cfg.lists["review"], "Dependency")
    raw, label = sent_back(project, fake, "Reserved with dep")
    fake.add_attachment(raw["id"], dep["url"])
    assert removed(run(project), raw)
    assert not label_present(fake, raw, label)


def test_force_start_can_use_a_reserved_alternative(project, fake, virtual_time):
    """F§5 test 14: a pre-existing Force start tick ignores the alternative's reserve."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=85)
    tick_reserve(project, fake, "codex")
    raw, label = sent_back(project, fake, "Forced")
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.FORCE_START, True)
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX
    assert any(event["event"] == "assigned" and event["card"] == raw["id"] and event["forced"] is True
               for event in auditlog.read(project.paths))


def test_ticked_force_start_keeps_label_under_reserve_alone(project, fake, virtual_time):
    """F§5 test 14: a reserve alone does not override Force start."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    raw, label = sent_back(project, fake, "Reserved and forced")
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.FORCE_START, True)
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CLAUDE


@pytest.mark.parametrize("case", ["busy_alt", "reserved_and_stalled", "reserved_and_check_limit"])
def test_ticked_force_start_with_busy_alternative_and_reserve_plus_limit(project, fake, virtual_time, monkeypatch,
                                                                         case):
    """F§5 test 14: Force start starts a busy alternative and overrides reserve+limit."""
    both_types(project)
    reading(project, "claude", short=85 if case != "busy_alt" else 100)
    reading(project, "codex", short=10)
    if case == "busy_alt":
        busy = fake.add_card(project.cfg.lists["impl"], "Busy codex")
        add_busy_instance(project, "impl-codex-1", CODEX, busy["id"])
    elif case == "reserved_and_stalled":
        tick_reserve(project, fake, "claude")
        add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    else:
        tick_reserve(project, fake, "claude")
        set_check_limit(monkeypatch, "claude", [CLAUDE])
    raw, label = sent_back(project, fake, "Forced " + case)
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.FORCE_START, True)
    report = run(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX
    if case == "busy_alt":
        assert any(event["event"] == "assigned" and event["card"] == raw["id"] and event["forced"] is True
                   for event in auditlog.read(project.paths))


@pytest.mark.parametrize("obstacle", ["stalled", "check_limit", "logged_out", "unverified"])
def test_usage_reserve_alone_with_obstacle_blocked_alternative(project, fake, virtual_time, monkeypatch, obstacle):
    """F§5 test 15: reserve alone keeps the label when the alternative has an obstacle."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    if obstacle == "stalled":
        add_stalled_instance(project, fake, "analysis-codex-1", CODEX)
    elif obstacle == "check_limit":
        set_check_limit(monkeypatch, "codex", [CODEX])
    elif obstacle == "logged_out":
        monkeypatch.setattr(login, "out", lambda _paths: {"codex"})
    else:
        monkeypatch.setattr(boardsettings, "check_status",
                            lambda _proj, agent_type: "failed" if agent_type.harness == "codex" else "ok")
    raw, label = sent_back(project, fake, "Reserve obstacle " + obstacle)
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert "reserved" in report.reasons[raw["id"]]


@pytest.mark.parametrize("conflict", ["restriction", "second_label"])
def test_conflicting_implementer_inputs_keep_labels(project, fake, virtual_time, conflict):
    """F§5 test 16: conflicts are reported rather than silently resolved."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Conflict")
    if conflict == "restriction":
        add_item(project, raw["id"], checklists.WORKFLOW, "do not use claude for implementation", True)
    else:
        other = fake.add_label(project.cfg.board_id, f"impl: {CODEX}", "blue")
        fake.user_label(raw["id"], other["id"])
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    if conflict == "second_label":
        assert label_present(fake, raw, other["id"])
    assert not report.assignments
    assert project.cfg.labels["error"] in fake.state["cards"][raw["id"]]["idLabels"]
    assert any("error" in comment.lower() for comment in fake.card_comments(raw["id"]))


@pytest.mark.parametrize("fields", [{"stage": "review"}, {"stage": "impl", "target_list": "review"}])
def test_pending_or_mismatched_record_keeps_label(project, fake, virtual_time, fields):
    """T§6: a snapshot that assign would refuse cannot trigger limit-only removal."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Pending")
    value = project.refs.read(card_ref(raw["id"]))
    record = record_of(project, raw["id"]).evolve(**fields)
    assert project.refs.update(card_ref(raw["id"]), project.refs.write_blob(record.to_dict()), value.oid)
    report = run_implementer_labels(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)


def test_inspector_gate_keeps_label(project, fake, virtual_time, monkeypatch):
    """T§6: inspector publishing gates the limit-only path."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Gated")
    monkeypatch.setattr(inspector_publish, "gated", lambda project, card: card.id == raw["id"])
    report = run(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)


def test_normalization_reset_gate_and_config_error(project, fake, virtual_time, monkeypatch):
    """T§2: normalization_reset.gated keeps the label on the limit-only path, and CONFIG_ERROR propagates."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, label = sent_back(project, fake, "Reset gated")
    monkeypatch.setattr(normalization_reset, "gated", lambda _refs, cid: cid == raw["id"])
    report = run_implementer_labels(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    monkeypatch.setattr(normalization_reset, "gated", lambda _refs, _cid: False)
    monkeypatch.setattr(dispatcher, "_replaceable",
                        lambda *_a, **_kw: (_ for _ in ()).throw(KankanError(Status.CONFIG_ERROR, "bad config")))
    with pytest.raises(KankanError) as exc_info:
        run_implementer_labels(project)
    assert exc_info.value.status == Status.CONFIG_ERROR


@pytest.mark.parametrize("change", ["hold", "restriction", "second_label", "revised_plan_unticked", "overlap_unticked"])
def test_live_recheck_keeps_label_after_board_change(project, fake, virtual_time, monkeypatch, change):
    """T§6: a board change between snapshot and live read wins."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    extra = {}
    if change == "revised_plan_unticked":
        extra["plan"] = {"path": "aiplans/p.md", "revised": True, "revised_approved": False,
                         "approval_requested_at": datetime.now(timezone.utc).isoformat()}
    raw, label = sent_back(project, fake, "Race", **extra)
    other = fake.add_label(project.cfg.board_id, f"impl: {CODEX}", "blue")
    if change == "restriction":
        add_item(project, raw["id"], checklists.WORKFLOW, "do not use codex for implementation", False)
    elif change == "revised_plan_unticked":
        add_item(project, raw["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, True)
    elif change == "overlap_unticked":
        started = fake.add_card(project.cfg.lists["review"], "Started")
        plan_branch(project, fake, started["id"], ["src/a.py"], stage="review", claim_order=1)
        plan_branch(project, fake, raw["id"], ["src/a.py"], stage="impl", implementer_type=CLAUDE)
        add_item(project, raw["id"], checklists.WORKFLOW, checklists.SKIP_AFFECTED_FILES_CHECK, True)
    real = dispatcher._replaceable
    changed = False

    def mutate(card, labelled, ctx):
        nonlocal changed
        result = real(card, labelled, ctx)
        if card.id == raw["id"] and result and not changed:
            changed = True
            if change == "hold":
                fake.user_label(raw["id"], project.cfg.labels["hold"])
            elif change == "second_label":
                fake.user_label(raw["id"], other["id"])
            elif change == "restriction":
                item = next(item for checklist in fake.state["checklists"].values()
                            if checklist["idCard"] == raw["id"] for item in checklist["checkItems"]
                            if item["name"] == "do not use codex for implementation")
                fake.user_tick_check_item(raw["id"], item["id"], True)
            elif change == "overlap_unticked":
                item = next(item for checklist in fake.state["checklists"].values()
                            if checklist["idCard"] == raw["id"] for item in checklist["checkItems"]
                            if item["name"] == checklists.SKIP_AFFECTED_FILES_CHECK)
                fake.user_tick_check_item(raw["id"], item["id"], False)
            else:
                item = next(item for checklist in fake.state["checklists"].values()
                            if checklist["idCard"] == raw["id"] for item in checklist["checkItems"]
                            if item["name"] == analysis.REVISED_PLAN_ITEM)
                fake.user_tick_check_item(raw["id"], item["id"], False)
        return result

    monkeypatch.setattr(dispatcher, "_replaceable", mutate)
    report = (run_implementer_labels(project)
              if change in ("revised_plan_unticked", "overlap_unticked") else run(project))
    assert changed
    assert not removed(report, raw)
    assert label_present(fake, raw, label)


@pytest.mark.parametrize("change", ["dependency", "normalization_reset", "inspector_publish"])
def test_live_recheck_keeps_label_after_late_gate(project, fake, virtual_time, monkeypatch, change):
    """T§2: a new dependency or gate after the pre-lock eligibility check wins under the lock."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    dep = fake.add_card(project.cfg.lists["review"], "Dependency")
    raw, label = sent_back(project, fake, "Late " + change)
    changed = False
    if change == "normalization_reset":
        monkeypatch.setattr(normalization_reset, "gated", lambda _refs, cid: changed and cid == raw["id"])
    elif change == "inspector_publish":
        monkeypatch.setattr(inspector_publish, "gated", lambda _project, card: changed and card.id == raw["id"])
    real = workflow.eligibility
    verdicts = []

    # Not `_replaceable`: its first call precedes the pre-lock gates, which would then never reach the recheck.
    def change_after_check(card, record, phase, snapshot, ctx):
        nonlocal changed
        result = real(card, record, phase, snapshot, ctx)
        if card.id == raw["id"]:
            verdicts.append(result)
            if not changed:
                changed = True
                if change == "dependency":
                    fake.add_attachment(raw["id"], dep["url"])
        return result

    monkeypatch.setattr(workflow, "eligibility", change_after_check)
    report = run_implementer_labels(project)
    assert changed
    # One call only: eligible before the lock, then stopped under it before the second eligibility check.
    assert verdicts == [workflow.ELIGIBLE]
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert not any(event["event"] == "implementer_label_failed" for event in auditlog.read(project.paths))


@pytest.mark.parametrize("first_card", ["eligible", "awaiting_approval"])
def test_waiting_cards_share_the_pre_lock_branch_view(project, fake, virtual_time, monkeypatch, first_card):
    """T§2: one `BranchView` serves every pre-lock check; each removal reads a fresh one under the lock."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    extra = {}
    if first_card == "awaiting_approval":
        extra["plan"] = {"path": "aiplans/p.md", "revised": True, "revised_approved": False,
                         "approval_requested_at": datetime.now(timezone.utc).isoformat()}
    first = sent_back(project, fake, "First", **extra)
    if first_card == "awaiting_approval":
        add_item(project, first[0]["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, False)
    others = [sent_back(project, fake, f"Waiting {n}") for n in range(2)]
    real_lock = dispatcher.project_lock
    in_lock = False
    views_under_lock = []

    @contextmanager
    def spy_lock(paths):
        nonlocal in_lock
        with real_lock(paths):
            in_lock = True
            try:
                yield
            finally:
                in_lock = False

    class SpyView(workflow.BranchView):
        def __init__(self, repo, worktree_root):
            views_under_lock.append(in_lock)
            super().__init__(repo, worktree_root)

    monkeypatch.setattr(dispatcher, "project_lock", spy_lock)
    monkeypatch.setattr(workflow, "BranchView", SpyView)
    report = run_implementer_labels(project)
    freed = others if first_card == "awaiting_approval" else [first, *others]
    assert all(removed(report, raw) for raw, _ in freed)
    assert removed(report, first[0]) is (first_card == "eligible")
    assert views_under_lock == [False] + [True] * len(freed)


def test_late_force_start_on_reserve_plus_limit_defers_without_extra_locked_reads(project, fake, virtual_time,
                                                                                   monkeypatch):
    """T§6: reserve+limit with Force start ticked between snapshot and live read defers cleanly one cycle."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    tick_reserve(project, fake, "claude")
    run(project)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    raw, label = sent_back(project, fake, "Late force")
    add_item(project, raw["id"], checklists.USER_COMMANDS, checklists.FORCE_START, False)
    real = dispatcher._replaceable
    ticked = False

    def tick_late(card, labelled, ctx):
        nonlocal ticked
        result = real(card, labelled, ctx)
        if card.id == raw["id"] and result and not ticked:
            ticked = True
            item = next(item for checklist in fake.state["checklists"].values()
                        if checklist["idCard"] == raw["id"] for item in checklist["checkItems"]
                        if item["name"] == checklists.FORCE_START)
            fake.user_tick_check_item(raw["id"], item["id"], True)
        return result

    real_lock = dispatcher.project_lock
    in_lock = False
    locked_reads = []

    @contextmanager
    def spy_lock(paths):
        nonlocal in_lock
        with real_lock(paths):
            in_lock = True
            try:
                yield
            finally:
                in_lock = False

    real_card = project.board.card
    real_thread = project.board.thread

    def spy_card(cid, *args, **kwargs):
        if in_lock:
            locked_reads.append(("card", cid))
        return real_card(cid, *args, **kwargs)

    def spy_thread(cid, *args, **kwargs):
        if in_lock:
            locked_reads.append(("thread", cid))
        return real_thread(cid, *args, **kwargs)

    monkeypatch.setattr(dispatcher, "project_lock", spy_lock)
    monkeypatch.setattr(project.board, "card", spy_card)
    monkeypatch.setattr(project.board, "thread", spy_thread)
    monkeypatch.setattr(dispatcher, "_replaceable", tick_late)
    first = run_implementer_labels(project)
    assert ticked
    assert not removed(first, raw)
    assert label_present(fake, raw, label)
    assert locked_reads == [("card", raw["id"])]
    # Next cycle runs pre-lock eligibility and removes the label.
    monkeypatch.setattr(dispatcher, "_replaceable", real)
    second = run(project)
    assert removed(second, raw)
    assert not label_present(fake, raw, label)
    assert record_of(project, raw["id"]).holder_type == CODEX


def test_pre_lock_laziness_on_hold_avoids_dependency_and_comment_reads(project, fake, virtual_time, monkeypatch):
    """T§6: a card on HOLD short-circuits before evaluating dependencies or reading comments in _implementer_labels."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    dep = fake.add_card(project.cfg.lists["review"], "Dependency")
    raw, label = sent_back(project, fake, "Hold lazy",
                           plan={"path": "aiplans/p.md", "revised": True, "revised_approved": False,
                                 "approval_requested_at": datetime.now(timezone.utc).isoformat()})
    add_item(project, raw["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, False)
    fake.add_attachment(raw["id"], dep["url"])
    fake.user_label(raw["id"], project.cfg.labels["hold"])
    thread_calls = []
    dep_eval_calls = []
    real_thread = project.board.thread
    real_eval = deps.Evaluator.evaluate

    def spy_thread(card_id, *args, **kwargs):
        thread_calls.append(card_id)
        return real_thread(card_id, *args, **kwargs)

    def spy_eval(self, card, *args, **kwargs):
        dep_eval_calls.append(card.id)
        return real_eval(self, card, *args, **kwargs)

    monkeypatch.setattr(project.board, "thread", spy_thread)
    monkeypatch.setattr(deps.Evaluator, "evaluate", spy_eval)
    report = run_implementer_labels(project)
    assert not removed(report, raw)
    assert label_present(fake, raw, label)
    assert raw["id"] not in thread_calls
    assert raw["id"] not in dep_eval_calls


def test_prechecked_removal_reads_only_the_card_under_the_lock(project, fake, virtual_time, monkeypatch):
    """T§2: the recheck reuses the pre-lock dependency status and comments, so it reads only the live card."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    dep = fake.add_card(project.cfg.lists["done"], "Satisfied dependency")
    fake.user_archive(dep["id"])  # outside the snapshot, so evaluating it takes a card read
    requested_at = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    raw, label = sent_back(project, fake, "Prechecked",
                           plan={"path": "aiplans/p.md", "revised": True, "revised_approved": False,
                                 "approval_requested_at": requested_at})
    add_item(project, raw["id"], checklists.USER_COMMANDS, analysis.REVISED_PLAN_ITEM, False)
    fake.add_attachment(raw["id"], dep["url"])
    fake.user_comment(raw["id"], "Please revise step 2")  # newer than the request: bypasses the approval wait
    real_lock = dispatcher.project_lock
    in_lock = False
    reads = []

    @contextmanager
    def spy_lock(paths):
        nonlocal in_lock
        with real_lock(paths):
            in_lock = True
            try:
                yield
            finally:
                in_lock = False

    real_card = project.board.card
    real_thread = project.board.thread

    def spy_card(cid, *args, **kwargs):
        reads.append((in_lock, "card", cid))
        return real_card(cid, *args, **kwargs)

    def spy_thread(cid, *args, **kwargs):
        reads.append((in_lock, "thread", cid))
        return real_thread(cid, *args, **kwargs)

    monkeypatch.setattr(dispatcher, "project_lock", spy_lock)
    monkeypatch.setattr(project.board, "card", spy_card)
    monkeypatch.setattr(project.board, "thread", spy_thread)
    report = run_implementer_labels(project)
    assert removed(report, raw)
    assert not label_present(fake, raw, label)
    assert (False, "card", dep["shortLink"]) in reads
    assert (False, "thread", raw["id"]) in reads
    assert [(kind, cid) for locked, kind, cid in reads if locked] == [("card", raw["id"])]


@pytest.mark.parametrize("dep_list", ["done", "review"])
def test_shared_dependency_evaluator_fetches_missing_card_once(project, fake, virtual_time, monkeypatch, dep_list):
    """T§2: _implementer_labels shares one deps.Evaluator across waiting cards (eligible and ineligible)."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    dep = fake.add_card(project.cfg.lists[dep_list], "Archived dependency")
    fake.user_archive(dep["id"])
    waiting = [sent_back(project, fake, f"Waiting {n}") for n in range(3)]
    for raw, _ in waiting:
        fake.add_attachment(raw["id"], dep["url"])
    card_reads = []
    real_card = project.board.card

    def spy_card(card_id, *args, **kwargs):
        card_reads.append(card_id)
        return real_card(card_id, *args, **kwargs)

    monkeypatch.setattr(project.board, "card", spy_card)
    report = run_implementer_labels(project)
    assert [cid for cid in card_reads if cid in (dep["id"], dep["shortLink"])] == [dep["shortLink"]]
    for raw, label in waiting:
        if dep_list == "done":
            assert removed(report, raw)
            assert not label_present(fake, raw, label)
        else:
            assert not removed(report, raw)
            assert label_present(fake, raw, label)


def test_one_card_error_does_not_prevent_later_label_removal(project, fake, virtual_time, monkeypatch):
    """T§6: a per-card Trello/state error is isolated and the cycle refreshes."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    first, first_label = sent_back(project, fake, "Transient error")
    second, second_label = sent_back(project, fake, "Next card")
    real = dispatcher._replaceable
    failed = False

    def fail_once(card, labelled, ctx):
        nonlocal failed
        if card.id == first["id"] and not failed:
            failed = True
            raise KankanError(Status.TRELLO_ERROR, "temporary failure")
        return real(card, labelled, ctx)

    monkeypatch.setattr(dispatcher, "_replaceable", fail_once)
    report = run(project)
    assert failed
    assert label_present(fake, first, first_label)
    assert not label_present(fake, second, second_label)
    assert removed(report, second)
    assert record_of(project, second["id"]).holder_type == CODEX
    assert any(event["event"] == "implementer_label_failed" and event["card"] == first["id"]
               and "temporary failure" in event["error"] for event in auditlog.read(project.paths))


def test_used_up_removal_records_its_reason(project, fake, virtual_time):
    """T§6: the audit event distinguishes exhausted allowance from a limit."""
    both_types(project)
    reading(project, "claude", short=100)
    reading(project, "codex", short=10)
    raw, _ = sent_back(project, fake, "Audited")
    run(project)
    events = [event for event in auditlog.read(project.paths)
              if event["event"] == "implementer_label_removed" and event["card"] == raw["id"]]
    assert len(events) == 1
    assert events[0]["reason"] == "used_up"


def test_usage_limit_removal_records_its_reason(project, fake, virtual_time):
    """T§6: the audit event records usage_limit when stopped by a stalled instance."""
    both_types(project)
    add_stalled_instance(project, fake, "analysis-claude-1", CLAUDE)
    reading(project, "claude", short=10)
    reading(project, "codex", short=10)
    raw, _ = sent_back(project, fake, "Audited limit")
    run(project)
    events = [event for event in auditlog.read(project.paths)
              if event["event"] == "implementer_label_removed" and event["card"] == raw["id"]]
    assert len(events) == 1
    assert events[0]["reason"] == "usage_limit"


@pytest.mark.parametrize("reason", ["not_serving", "paused", "reserved"])
def test_existing_removal_rules_record_their_reason(project, fake, virtual_time, reason):
    """T§6: audit events identify the existing label-removal rules."""
    both_types(project)
    reading(project, "claude", short=85)
    reading(project, "codex", short=10)
    if reason == "reserved":
        tick_reserve(project, fake, "claude")
    elif reason == "paused":
        globalcommands.save(project.paths, PAUSE_CLAUDE)
    else:
        configure(project, [CODEX])
    raw, _ = sent_back(project, fake, "Audit " + reason)
    assert removed(run(project), raw)
    events = [event for event in auditlog.read(project.paths)
              if event["event"] == "implementer_label_removed" and event["card"] == raw["id"]]
    assert len(events) == 1 and events[0]["reason"] == reason
