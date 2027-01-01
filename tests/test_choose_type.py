"""Choosing a type (agents technical §6.3; agents functional §12 tests 1–4, 7; workflow functional §15 test 7;
workflow technical §8.1; agents technical §5.9)."""
import json
from dataclasses import replace
from datetime import datetime

import pytest

from kankan.boardreader import LIVE
from kankan.refstore import card_ref
from kankan import boardsettings, checklists, dispatcher, forcestart, labels, messages, usage
from kankan.cards import Record
from kankan.config import save_config
from kankan.model_catalog import parse_type
from kankan.reserve import Reserve
from kankan.usage import Allowance, UsageView
from kankan.workflow import Context, InstanceView
from tests.helpers import bind_project, enable_devin

CLAUDE = "claude-opus55-medium"
CLAUDE_OLD = "claude-opus48-medium"
CODEX = "codex-gpt61sol-high"
CLAUDE_GONE = "claude-opus1-max"  # a type no adapter offers any more


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def types(project):
    adapters = boardsettings.adapters_for(project)
    return lambda name: parse_type(name, adapters)


def ctx_for(project, types, phase_types, views=(), maxima=None, logged_out=(), check=lambda t: "ok", paused=None):
    snap = project.board.snapshot(LIVE)
    records = {}
    for card_id in snap.cards:
        value = project.refs.read(card_ref(card_id))
        if value is not None:
            records[card_id] = Record.from_blob(value.meta)

    def label_type(name):
        try:
            return types(labels.implementer_label_type(name) or "")
        except Exception:
            return None
    return Context(project=project, snapshot=snap, records=records,
                   phase_types={phase: [types(name) for name in names] for phase, names in phase_types.items()},
                   maxima=maxima or {}, instances=list(views), logged_out=set(logged_out), check=check,
                   label_type=label_type, paused=dict(paused or {}))


def view(name, agent_type, state="working", liveness="alive", **changes):
    phase, harness, _ = name.split("-")
    return InstanceView(name=name, phase=phase, harness=harness, type=agent_type, liveness=liveness, state=state,
                        launcher_state=state, **changes)


def card(project, fake, list_key="impl", labels=(), ticks=(), question=False, force=None):
    raw = fake.add_card(project.cfg.lists[list_key], "Card")
    for name in labels:
        found = [label for label in fake.state["labels"].values() if label["name"] == name]
        label = found[0] if found else fake.add_label(project.cfg.board_id, name, "orange")
        fake.user_label(raw["id"], label["id"])
    if question:
        fake.user_label(raw["id"], project.cfg.labels["question"])
    for item in ticks:
        checklist = project.trello.create_checklist(raw["id"], checklists.WORKFLOW)
        project.trello.create_check_item(checklist.id, item, True, card_id=raw["id"])
    if force is not None:  # the `Force start` item of `User Commands`, ticked or not
        checklist = project.trello.create_checklist(raw["id"], checklists.USER_COMMANDS)
        project.trello.create_check_item(checklist.id, checklists.FORCE_START, force, card_id=raw["id"])
    return raw["id"]


def choose(project, types, card_id, phase="impl", **kwargs):
    ctx = ctx_for(project, types, **kwargs)
    result = dispatcher.choose_type(ctx.snapshot.cards[card_id], phase, ctx)
    return result if isinstance(result, str) else result.name


def test_choose_type_every_rule(project, fake, types):
    both = {"impl": [CLAUDE, CODEX]}
    room = {("impl", "claude"): 3, ("impl", "codex"): 3}
    # rule 1: `only use` items, conflicts and unavailable types
    assert choose(project, types, card(project, fake, ticks=["only use codex for implementation"]),
                  phase_types=both, maxima=room) == CODEX
    assert choose(project, types, card(project, fake, ticks=[f"only use {CLAUDE} for implementation",
                                                             f"only use {CODEX} for implementation"]),
                  phase_types=both, maxima=room) == dispatcher.CONFLICT
    assert choose(project, types, card(project, fake, ticks=[f"only use {CLAUDE} for implementation",
                                                             "only use codex for implementation"]),
                  phase_types=both, maxima=room) == dispatcher.CONFLICT
    exact_old = card(project, fake, ticks=[f"only use {CLAUDE_OLD} for implementation"])
    assert choose(project, types, exact_old, phase_types=both, maxima=room) == dispatcher.UNAVAILABLE
    assert choose(project, types, card(project, fake, ticks=["only use codex for review"]),
                  phase_types=both, maxima=room) in (CLAUDE, CODEX)  # another phase's item does not count
    # the implementer label restricts implementation to its type; two type labels conflict; a question is free
    assert choose(project, types, card(project, fake, labels=[CLAUDE]), phase_types=both, maxima=room,
                  views=[view("impl-codex-1", CODEX, "waitinguser")]) == CLAUDE
    assert choose(project, types, card(project, fake, labels=[CLAUDE], ticks=["only use codex for implementation"]),
                  phase_types=both, maxima=room) == dispatcher.CONFLICT
    assert choose(project, types, card(project, fake, labels=[CLAUDE, CODEX]), phase_types=both,
                  maxima=room) == dispatcher.CONFLICT
    # `impl: <type>` binds like the bare type of an earlier version; one of each for a type is no conflict
    assert choose(project, types, card(project, fake, labels=[f"impl: {CLAUDE}"]), phase_types=both, maxima=room,
                  views=[view("impl-codex-1", CODEX, "waitinguser")]) == CLAUDE
    assert choose(project, types, card(project, fake, labels=[f"impl: {CLAUDE}", CLAUDE]), phase_types=both,
                  maxima=room) == CLAUDE
    assert choose(project, types, card(project, fake, labels=[f"impl: {CLAUDE}", f"impl: {CODEX}"]),
                  phase_types=both, maxima=room) == dispatcher.CONFLICT
    assert choose(project, types, card(project, fake, labels=[f"impl: {CLAUDE}", CODEX]), phase_types=both,
                  maxima=room) == dispatcher.CONFLICT
    assert choose(project, types, card(project, fake, labels=[CLAUDE], question=True), phase_types=both, maxima=room,
                  views=[view("impl-claude-1", CLAUDE)]) == CODEX
    # rule 2: one working instance per harness in the phase, whatever its type (a type change included)
    plain = card(project, fake)
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima=room,
                  views=[view("impl-claude-1", CLAUDE_OLD)]) == f"type {CLAUDE} busy"
    assert choose(project, types, plain, phase_types=both, maxima=room,
                  views=[view("impl-claude-1", CLAUDE_OLD)]) == CODEX
    assert choose(project, types, exact_old, phase_types={"impl": [CLAUDE_OLD]}, maxima=room,
                  views=[view("impl-claude-1", CLAUDE)]) == dispatcher.UNAVAILABLE  # restricted to a busy type
    # an assigned record counts as working; a waitinguser instance does not (agents F§12 test 3)
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima=room,
                  views=[view("impl-claude-1", CLAUDE, "idle", assigned=True, holds=["x"])]) == f"type {CLAUDE} busy"
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima=room,
                  views=[view(f"impl-claude-{n}", CLAUDE, "waitinguser") for n in (1, 2)]) == CLAUDE
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima=room,
                  views=[view(f"impl-claude-{n}", CLAUDE, "waitinguser") for n in (1, 2, 3)]) == dispatcher.MAX_REACHED
    # a gave_up dead instance does not block one-working but counts toward the maximum
    given_up = view("impl-claude-1", CLAUDE, "working", liveness="dead", gave_up=True, holds=["x"])
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima={("impl", "claude"): 2},
                  views=[given_up]) == CLAUDE
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima={("impl", "claude"): 1},
                  views=[given_up]) == dispatcher.MAX_REACHED
    # limited (any phase), logged out, not verified, in that order of reasons
    limited = view("analysis-claude-1", CLAUDE, "limited")
    assert choose(project, types, plain, phase_types=both, maxima=room, views=[limited]) == CODEX
    assert choose(project, types, plain, phase_types=both, maxima=room, logged_out=["claude"],
                  check=lambda t: "timeout") == dispatcher.LOGGED_OUT
    assert choose(project, types, plain, phase_types=both, maxima=room,
                  check=lambda t: "timeout") == dispatcher.NOT_VERIFIED
    # rule 3: an idle instance blocked on an unrecognized screen gives no room and is never picked
    blocked = view("impl-claude-1", CLAUDE, "idle", blocked=True)
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, maxima={("impl", "claude"): 1},
                  views=[blocked]) == dispatcher.MAX_REACHED
    idle = view("impl-claude-2", CLAUDE, "idle")
    ctx = ctx_for(project, types, {"impl": [CLAUDE]}, views=[blocked, idle], maxima={("impl", "claude"): 1})
    assert dispatcher.choose_type(ctx.snapshot.cards[plain], "impl", ctx).name == CLAUDE
    assert dispatcher.idle_instance(ctx, "impl", types(CLAUDE)).name == "impl-claude-2"
    # rule 4: balance, fewest instances first, then the order of `up` (agents F§12 test 4)
    assert choose(project, types, plain, phase_types=both, maxima=room,
                  views=[view("impl-claude-1", CLAUDE, "waitinguser")]) == CODEX
    assert choose(project, types, plain, phase_types=both, maxima=room) == CLAUDE


def test_three_cards_are_distributed_to_three_harnesses(project, fake, types):
    third = replace(types(CLAUDE), harness="other")
    configured = {agent_type.name: agent_type for agent_type in (*map(types, (CLAUDE, CODEX)), third)}
    serving = {"impl": list(configured)}
    maxima = {("impl", agent_type.harness): 3 for agent_type in configured.values()}
    cards = [card(project, fake) for _ in range(3)]
    assigned = []
    for card_id, expected in zip(cards, serving["impl"]):
        chosen = choose(project, configured.__getitem__, card_id, phase_types=serving, maxima=maxima, views=assigned)
        assert chosen == expected
        harness = configured[chosen].harness
        assigned.append(view(f"impl-{harness}-1", chosen, "idle", assigned=True, holds=[card_id]))


def test_review_prefers_another_harness_unless_capped(project, fake, types):
    """Agents F§12 test 7, workflow F§15 test 7: a card labelled with a Claude type goes to a Codex reviewer when one
    can take it, otherwise to a Claude reviewer; a capped preferred type never leaves the card waiting."""
    review = {"review": [CLAUDE, CODEX]}
    labelled = card(project, fake, "review", labels=[CLAUDE])
    room = {("review", "claude"): 2, ("review", "codex"): 2}
    assert choose(project, types, labelled, "review", phase_types=review, maxima=room,
                  views=[view("review-codex-1", CODEX, "waitinguser")]) == CODEX
    capped = {("review", "claude"): 2, ("review", "codex"): 1}
    assert choose(project, types, labelled, "review", phase_types=review, maxima=capped,
                  views=[view("review-codex-1", CODEX, "waitinguser")]) == CLAUDE
    assert choose(project, types, labelled, "review", phase_types=review, maxima=room,
                  views=[view("review-codex-1", CODEX)]) == CLAUDE  # the Codex reviewer works


@pytest.mark.parametrize("names, expected", [
    ([f"analysis: {CODEX}", f"impl: {CLAUDE_GONE}"], CODEX),
    ([f"impl: {CLAUDE_GONE}"], CODEX),
    (["claude-related", f"impl: {CLAUDE_GONE}"], CODEX),
    (["codex-related", f"impl: {CLAUDE_GONE}"], CODEX),
    (["claude-related"], CLAUDE),  # not an implementer label: no preference
    ([f"analysis: {CLAUDE}"], CLAUDE),
])
def test_review_preference_reads_only_implementer_labels(project, fake, types, names, expected):
    """phase-labels F§3 and F§7 check 7 (T§3): the harness of an implementer label whose type is no longer offered."""
    review = {"review": [CLAUDE, CODEX]}
    room = {("review", "claude"): 2, ("review", "codex"): 2}
    labelled = card(project, fake, "review", labels=names)
    assert choose(project, types, labelled, "review", phase_types=review, maxima=room) == expected


# ---------------------------------------------------------------------- a type paused by an instance not starting

CODEX_MEDIUM = "codex-gpt61sol-medium"


def not_starting(name, agent_type):
    """An instance whose agent failed to start the configured number of times in a row (assignment fallback T§4):
    between two restarts, with no record."""
    return view(name, agent_type, state=None, liveness="dead", not_starting=True)


def test_paused_type_cannot_take(project, fake, types):
    """Assignment fallback T§4: a not-starting instance of a type in the phase pauses the type there; the card goes
    to the phase's other type, and the type takes cards in the other phases."""
    room = {("impl", "claude"): 3, ("impl", "codex"): 3, ("review", "codex"): 3}
    plain = card(project, fake)
    assert choose(project, types, plain, phase_types={"impl": [CODEX, CLAUDE]}, maxima=room,
                  views=[not_starting("impl-codex-1", CODEX)]) == CLAUDE
    assert choose(project, types, plain, phase="review", phase_types={"review": [CODEX]}, maxima=room,
                  views=[not_starting("impl-codex-1", CODEX)]) == CODEX


def test_card_restricted_by_label_waits_not_starting(project, fake, types):
    labelled = card(project, fake, labels=[CODEX])
    assert choose(project, types, labelled, phase_types={"impl": [CLAUDE, CODEX]},
                  maxima={("impl", "claude"): 3, ("impl", "codex"): 3},
                  views=[not_starting("impl-codex-1", CODEX)]) == f"type {CODEX} not starting"


def test_card_restricted_by_only_use_waits_unavailable(project, fake, types):
    ticked = card(project, fake, ticks=[f"only use {CODEX} for implementation"])
    assert choose(project, types, ticked, phase_types={"impl": [CLAUDE, CODEX]},
                  maxima={("impl", "claude"): 3, ("impl", "codex"): 3},
                  views=[not_starting("impl-codex-1", CODEX)]) == dispatcher.UNAVAILABLE


def test_type_item_against_the_type_in_force(project, fake, types):
    """harness-items F§5 test 4: an item naming a type keeps requiring it; a harness item follows the type in force."""
    typed = card(project, fake, ticks=[f"only use {CLAUDE} for implementation"])
    harness = card(project, fake, ticks=["only use claude for implementation"])
    room = {("impl", "claude"): 3}
    for ident in (typed, harness):
        assert choose(project, types, ident, phase_types={"impl": [CLAUDE]}, maxima=room) == CLAUDE
    assert choose(project, types, typed, phase_types={"impl": [CLAUDE_OLD]}, maxima=room) == dispatcher.UNAVAILABLE
    assert choose(project, types, harness, phase_types={"impl": [CLAUDE_OLD]}, maxima=room) == CLAUDE_OLD


def test_not_starting_reason_wins_over_busy(project, fake, types):
    """A not-starting instance that still holds its kept card, or was just restarted, counts as `working`: the reason
    names the pause, not a busy type."""
    labelled = card(project, fake, labels=[CODEX])
    holding = view("impl-codex-1", CODEX, state=None, liveness="dead", not_starting=True, restarted=True)
    assert choose(project, types, labelled, phase_types={"impl": [CLAUDE, CODEX]},
                  maxima={("impl", "claude"): 3, ("impl", "codex"): 3},
                  views=[holding]) == f"type {CODEX} not starting"


def test_not_starting_instance_counts_toward_max(project, fake, types):
    """It exists, like a `gave_up` one: another type of its harness in the phase finds no room."""
    plain = card(project, fake)
    assert choose(project, types, plain, phase_types={"impl": [CODEX, CODEX_MEDIUM]},
                  maxima={("impl", "codex"): 1},
                  views=[not_starting("impl-codex-1", CODEX)]) == dispatcher.MAX_REACHED


def test_a_model_check_usage_limit_pauses_its_harness_and_names_the_cause(project, fake, types):
    """claude-model-checks T§2: the limit pauses every type of its harness; another harness takes the card; the reason
    prefers a logout, then the limit, then a check still needed."""
    both = {"impl": [CLAUDE, CODEX]}
    room = {("impl", "claude"): 3, ("impl", "codex"): 3}
    limits = {"claude": "Claude Code monthly spend limit"}

    def pick(card_id, **kwargs):
        ctx = replace(ctx_for(project, types, both, maxima=room, **kwargs), check_limits=limits)
        result = dispatcher.choose_type(ctx.snapshot.cards[card_id], "impl", ctx)
        return result if isinstance(result, str) else result.name
    assert pick(card(project, fake)) == CODEX
    only_claude = card(project, fake, ticks=["only use claude for implementation"])
    assert pick(only_claude) == "Claude Code monthly spend limit"
    assert pick(only_claude, check=lambda t: "needed") == "Claude Code monthly spend limit"
    assert pick(only_claude, logged_out={"claude"}) == dispatcher.LOGGED_OUT
    # limit reassignment counts the paused type as permitted (limit-reassign T§2)
    assert [t.name for t in dispatcher.static_types(fake_card(project, only_claude), "impl", [types(CLAUDE)])] == \
        [CLAUDE]


def test_do_not_use_items_exclude_their_harness(project, fake, types):
    """excluded-agents F§8 tests 3, 4 and 12: exclusions add up, act on their phase only, and ignore the unknown."""
    three = {"impl": [CLAUDE, CODEX]}
    room = {("impl", "claude"): 3, ("impl", "codex"): 3, ("review", "claude"): 3, ("review", "codex"): 3}
    one = card(project, fake, ticks=["do not use claude for implementation"])
    assert choose(project, types, one, phase_types=three, maxima=room) == CODEX
    both = card(project, fake, ticks=["do not use claude for implementation", "do not use codex for implementation"])
    assert choose(project, types, both, phase_types=three, maxima=room) == dispatcher.UNAVAILABLE
    other_phase = card(project, fake, ticks=["do not use codex for review"])
    assert choose(project, types, other_phase, phase_types={"impl": [CODEX]}, maxima=room) == CODEX
    review = card(project, fake, "review", ticks=["do not use codex for review"])
    review_types = {"review": [CLAUDE, CODEX]}
    assert choose(project, types, review, "review", phase_types=review_types, maxima=room) == CLAUDE
    assert choose(project, types, review, "review", phase_types=review_types, maxima=room,
                  views=[view("review-claude-1", CLAUDE)]) == dispatcher.UNAVAILABLE  # busy, Codex free but excluded
    unknown = card(project, fake, ticks=["do not use devin for implementation", "do not use cluade for implementation"])
    assert choose(project, types, unknown, phase_types={"impl": [CLAUDE]}, maxima=room) == CLAUDE


def test_excluding_two_harnesses_leaves_the_third(project, fake, agent_path):
    """excluded-agents F§8 test 4."""
    enable_devin(agent_path)
    adapters = boardsettings.adapters_for(project)

    def parsed(name):
        return parse_type(name, adapters)
    two = card(project, fake, ticks=["do not use claude for implementation", "do not use codex for implementation"])
    assert choose(project, parsed, two, phase_types={"impl": [CLAUDE, CODEX, "devin-swe21-high"]}) == \
        "devin-swe21-high"


def test_do_not_use_item_naming_a_type(project, fake, types):
    """excluded-agents F§8 test 9: a type item excludes that type only; a harness item follows the type in force."""
    typed = card(project, fake, ticks=[f"do not use {CLAUDE} for implementation"])
    harness = card(project, fake, ticks=["do not use claude for implementation"])
    room = {("impl", "claude"): 3}
    for ident in (typed, harness):
        assert choose(project, types, ident, phase_types={"impl": [CLAUDE]}, maxima=room) == dispatcher.UNAVAILABLE
    assert choose(project, types, typed, phase_types={"impl": [CLAUDE_OLD]}, maxima=room) == CLAUDE_OLD
    assert choose(project, types, harness, phase_types={"impl": [CLAUDE_OLD]}, maxima=room) == dispatcher.UNAVAILABLE


def test_both_wordings_together_and_with_the_label(project, fake, types):
    """excluded-agents F§8 test 7: both wordings must hold, exclusions never conflict, a label they reject does."""
    both = {"impl": [CLAUDE, CODEX]}
    room = {("impl", "claude"): 3, ("impl", "codex"): 3}
    kept = card(project, fake, ticks=["only use claude for implementation", "do not use codex for implementation"])
    assert choose(project, types, kept, phase_types=both, maxima=room) == CLAUDE
    none = card(project, fake, ticks=["only use claude for implementation", "do not use claude for implementation"])
    assert choose(project, types, none, phase_types=both, maxima=room) == dispatcher.UNAVAILABLE
    labelled = card(project, fake, labels=[CODEX], ticks=["do not use codex for implementation"])
    assert choose(project, types, labelled, phase_types=both, maxima=room) == dispatcher.CONFLICT
    allowed = card(project, fake, labels=[CLAUDE], ticks=["do not use codex for implementation"])
    assert choose(project, types, allowed, phase_types=both, maxima=room) == CLAUDE


def fake_card(project, card_id):
    return project.board.snapshot(LIVE).cards[card_id]


def test_instance_limit_reason_and_precedence(project, fake, types):
    plain = card(project, fake)
    restricted = card(project, fake, ticks=["only use claude for implementation"])
    limited = [view("review-claude-2", CLAUDE, "limited"), view("analysis-claude-1", CLAUDE, "limited"),
               view("impl-claude-2", CLAUDE, "idle")]
    reason = "claude usage limit (analysis-claude-1)"
    for ident in (plain, restricted):
        assert choose(project, types, ident, phase_types={"impl": [CLAUDE]}, views=limited) == reason
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE, CODEX]}, views=limited) == CODEX
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE]}, views=limited,
                  check=lambda _: "needed") == dispatcher.NOT_VERIFIED
    ctx = replace(ctx_for(project, types, {"impl": [CLAUDE]}, views=limited),
                  check_limits={"claude": "model check limit"})
    assert dispatcher.choose_type(ctx.snapshot.cards[plain], "impl", ctx) == "model check limit"
    assert choose(project, types, plain, phase_types={"impl": [CLAUDE, CODEX]}, views=limited +
                  [view("impl-codex-1", CODEX, "waitinguser")]) == dispatcher.MAX_REACHED


# ---------------------------------------------------------------------- harnesses enabled on the setting cards (harness-enable T§5)

def write_card_values(project, key, values):
    """Replace the values in force of one setting card in ``board-settings.json`` and mark its phase converted."""
    path = project.paths.kankan_dir / "board-settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(path.read_text()) if path.exists() else {}
    record = state.setdefault("settings", {}).setdefault(key, {})
    record["value"] = values
    if key in ("analysis", "impl", "review", "integration") and key not in state.setdefault("switched", []):
        state["switched"].append(key)
    path.write_text(json.dumps(state))


def test_unserved_phase_waits_with_no_agent_type_enabled(project, fake, types):
    """harness-enable F§11 test 11: the reason of a phase whose harnesses are all disabled precedes the card's other
    type restrictions."""
    restricted = card(project, fake, labels=[CLAUDE], ticks=["only use codex for implementation"])
    ctx = replace(ctx_for(project, types, {"impl": [CLAUDE, CODEX]}), unserved=["impl"])
    assert dispatcher.choose_type(ctx.snapshot.cards[restricted], "impl", ctx) == dispatcher.NO_TYPE


def test_serving_order_and_default_maximum_of_card_only_harnesses(project, isolated_home):
    """harness-enable F§4 and T§5: configured harnesses keep the order of `up`; the others follow claude, codex,
    devin and then an override, and a harness enabled only on the card has the default maximum of 5."""
    overrides = isolated_home / ".config" / "kankan" / "agents.json"
    data = json.loads(overrides.read_text())
    data.update({"zzz1": {}, "zzz2": {}, "zzz9": {}})
    overrides.write_text(json.dumps(data))
    project.cfg.agents = {"phases": {"impl": [{"type": "zzz2-x1-medium", "max": 7},
                                              {"type": "zzz1-x1-medium", "max": 8}]}}
    save_config(project.paths, project.cfg)
    write_card_values(project, "impl", {"claude": CLAUDE, "codex": CODEX,
                                        "devin": "devin-swe21-medium", "zzz9": "zzz9-x1-medium"})
    assert boardsettings.serving(project, "impl") == ["zzz2", "zzz1", "claude", "codex", "devin", "zzz9"]
    maxima = dispatcher.maxima(project)
    assert maxima[("impl", "zzz2")] == 7 and maxima[("impl", "zzz1")] == 8
    assert all(maxima[("impl", harness)] == 5 for harness in ("claude", "codex", "devin", "zzz9"))


# ------------------------------------------------------------------- usage allowances and free types (harness-usage T§6)

NOW = 1_800_000_000.0
DEVIN = "devin-paid-high"  # stand-ins: the choice looks only at a type's name, harness, model maker and cost
FREE = "devin-free-high"
FREE_TWO = "devin-freetoo-high"
THREE = [CLAUDE, CODEX, DEVIN]


def allow(short, short_hours, week, week_hours=100.0):
    def reset(hours):
        return None if hours is None else NOW + hours * 3600
    return Allowance(short, reset(short_hours), week, reset(week_hours))


def usage_ctx(project, types, allowances, serving=THREE, phase="impl", stale=(), views=(),
              free=(FREE, FREE_TWO), limits=None, limit_types=None, room=3, reserved=None, **kwargs):
    fake_types = {name: replace(types(CLAUDE), harness="devin", model_name=name.split("-")[1], effort="high")
                  for name in (DEVIN, FREE, FREE_TWO)}

    def resolve(name):
        return fake_types.get(name) or types(name)
    ctx = ctx_for(project, resolve, {phase: list(serving)}, views=views,
                  maxima={(phase, name.split("-")[0]): room for name in serving}, **kwargs)
    return replace(ctx, free=lambda name: name in free, usage=UsageView(NOW, allowances, frozenset(stale)),
                   check_limits=limits or {}, limit_types=limit_types or {}, reserved=reserved or {})


def usage_choose(project, types, card_id, allowances, serving=THREE, phase="impl", **kwargs):
    ctx = usage_ctx(project, types, allowances, serving, phase, **kwargs)
    result = dispatcher.choose_type(ctx.snapshot.cards[card_id], phase, ctx)
    return result if isinstance(result, str) else result.name


@pytest.mark.parametrize("claude, codex, devin, expected", [
    ((70, 4, 50), (40, 2, 80), None, CLAUDE),
    ((70, 4, 50), (55, 2, 80), None, CODEX),
    ((10, 0.5, 60), None, (60, 4, 30), CLAUDE),
    ((41, 3, 51), (100, 5, 2), None, CLAUDE),
    ((90, 5, 50), (75, 2, 50), (60, 1.5, 50), CODEX),
    ((0, 3, 50), (15, 4, 5), None, CODEX),
])
def test_usage_examples_with_paid_types(project, fake, types, claude, codex, devin, expected):
    """harness-usage F§4, the table of paid types."""
    values = {"claude": claude, "codex": codex, "devin": devin}
    serving = [name for name in THREE if values[name.split("-")[0]] is not None]
    allowances = {harness: allow(*value) for harness, value in values.items() if value is not None}
    assert usage_choose(project, types, card(project, fake), allowances, serving) == expected


@pytest.mark.parametrize("phase, implementer, week, devin_busy, expected", [
    ("impl", None, 80, False, FREE),
    ("impl", None, 80, True, CLAUDE),
    ("review", CLAUDE, 80, False, FREE),
    ("review", FREE, 80, False, CLAUDE),
    ("review", FREE, 5, False, FREE),
])
def test_usage_examples_with_a_free_type(project, fake, types, phase, implementer, week, devin_busy, expected):
    """harness-usage F§4, the table with a free type: Devin has nothing left in both windows."""
    ident = card(project, fake, phase, labels=[f"impl: {implementer}"] if implementer else [])
    allowances = {"claude": allow(90, 4, week), "devin": allow(0, 4, 0)}
    views = [view(f"{phase}-devin-1", FREE)] if devin_busy else []
    assert usage_choose(project, types, ident, allowances, [CLAUDE, FREE], phase, views=views) == expected


@pytest.mark.parametrize("codex_week, expected", [(40, CODEX), (5, CLAUDE)])
def test_usage_independence_needs_a_week_left(project, fake, types, codex_week, expected):
    """harness-usage F§6 test 4."""
    ident = card(project, fake, "review", labels=[f"impl: {CLAUDE}"])
    allowances = {"claude": allow(90, 3, 60), "codex": allow(30, 3, codex_week)}
    assert usage_choose(project, types, ident, allowances, [CLAUDE, CODEX], "review") == expected


def test_usage_exact_limits(project, fake, types):
    both = [CLAUDE, CODEX]
    ident = card(project, fake)

    def pick(claude, codex):
        return usage_choose(project, types, ident, {"claude": allow(*claude), "codex": allow(*codex)}, both)
    # 10% of the week is not nearly finished, less is
    assert pick((20, 5, 50), (90, 5, 10)) == CODEX
    assert pick((20, 5, 50), (90, 5, 9.9)) == CLAUDE
    assert pick((20, 5, 9), (90, 5, 9)) == CODEX  # every type is nearly finished
    # a difference of 20 points is not alike
    assert pick((70, 4, 50), (50, 2, 50)) == CLAUDE
    assert pick((70, 4, 50), (50.1, 2, 50)) == CODEX
    # a reset in exactly one hour makes the week decide
    assert pick((10, 1, 90), (80, 5, 40)) == CLAUDE
    assert pick((10, 1.001, 90), (80, 5, 40)) == CODEX
    assert pick((10, 0, 90), (80, 5, 40)) == CODEX  # a reset that is now is not ahead
    # a window without a known reset comes last; equal allowances leave the fewest instances, then the order
    assert pick((70, None, 50), (60, 4, 50)) == CODEX
    assert pick((70, 4, 50), (70, 4, 50)) == CLAUDE
    assert usage_choose(project, types, ident, {"claude": allow(70, 4, 50), "codex": allow(70, 4, 50)}, both,
                        views=[view("impl-claude-1", CLAUDE, "waitinguser")]) == CODEX


def test_usage_unknown_allowances(project, fake, types):
    ident = card(project, fake)
    both = [CLAUDE, CODEX]
    assert usage_choose(project, types, ident, {}, both) == CLAUDE
    assert usage_choose(project, types, ident, {}, both,
                        views=[view("impl-claude-1", CLAUDE, "waitinguser")]) == CODEX
    # a known allowance is preferred to an unknown one, however little is left
    assert usage_choose(project, types, ident, {"codex": allow(1, 4, 50)}, both) == CODEX
    assert usage_choose(project, types, ident, {"codex": allow(0, 4, 50)}, both) == CLAUDE


def test_usage_used_up_reasons(project, fake, types):
    ident = card(project, fake)
    both = [CLAUDE, CODEX]

    def when(hours):
        return datetime.fromtimestamp(NOW + hours * 3600).strftime("%Y-%m-%d %H:%M")
    assert usage_choose(project, types, ident, {"claude": allow(0, 3, 50)}, [CLAUDE]) == \
        f"claude allowance used up, resets {when(3)}"
    assert usage_choose(project, types, ident, {"claude": allow(50, 3, 0, 100)}, [CLAUDE]) == \
        f"claude allowance used up, resets {when(100)}"
    # both windows used up: back when both have reset; the harness that is back first is named
    assert usage_choose(project, types, ident, {"claude": allow(0, 3, 0, 100), "codex": allow(0, 5, 50)}, both) == \
        f"codex allowance used up, resets {when(5)}"
    assert usage_choose(project, types, ident, {"claude": allow(0, None, 50), "codex": allow(0, 5, 50)}, both) == \
        f"codex allowance used up, resets {when(5)}"
    assert usage_choose(project, types, ident, {"claude": allow(0, 3, 0, None)}, [CLAUDE]) == "claude allowance used up"


def test_usage_stale_harness_comes_before_the_allowance(project, fake, types):
    ident = card(project, fake)
    both = [CLAUDE, CODEX]
    allowances = {"claude": allow(0, 3, 50)}
    assert usage_choose(project, types, ident, allowances, both, stale=["codex"]) == dispatcher.READING_USAGE
    assert usage_choose(project, types, ident, allowances, [CLAUDE], stale=["claude"]) == dispatcher.READING_USAGE
    # a type that cannot take the card is not read
    assert usage_choose(project, types, ident, {}, both, stale=["codex"],
                        views=[view("impl-codex-1", CODEX)]) == CLAUDE
    ctx = replace(ctx_for(project, types, {"impl": both}, views=[view("impl-codex-1", CODEX)],
                          maxima={("impl", "claude"): 3, ("impl", "codex"): 3}),
                  usage=UsageView(NOW, {}, frozenset(["claude", "codex"])))
    assert dispatcher.stale_for(ctx.snapshot.cards[ident], "impl", ctx) == {"claude"}
    assert [t.name for t in dispatcher.roomy_types(ctx.snapshot.cards[ident], "impl", ctx)] == [CLAUDE]


@pytest.mark.parametrize("allowances, stale", [
    ({}, ["devin", "claude"]), ({}, []), ({"devin": allow(0, 4, 0), "claude": allow(90, 4, 90)}, [])])
def test_usage_free_type_is_chosen_whatever_the_allowance(project, fake, types, allowances, stale):
    assert usage_choose(project, types, card(project, fake), allowances, [CLAUDE, FREE], stale=stale) == FREE


def test_usage_free_review_waits_only_for_a_more_independent_type(project, fake, types):
    by_claude = card(project, fake, "review", labels=[f"impl: {CLAUDE}"])
    by_devin = card(project, fake, "review", labels=[f"impl: {FREE}"])
    serving = [CLAUDE, FREE]
    assert usage_choose(project, types, by_claude, {}, serving, "review", stale=["claude"]) == FREE
    assert usage_choose(project, types, by_devin, {}, serving, "review", stale=["claude"]) == dispatcher.READING_USAGE
    # among free types the more independent one, then the fewest instances and the order
    assert usage_choose(project, types, card(project, fake), {}, [FREE, FREE_TWO]) == FREE
    assert usage_choose(project, types, card(project, fake), {}, [FREE_TWO, FREE]) == FREE_TWO


def test_usage_free_types_and_limits(project, fake, types):
    ident = card(project, fake)
    serving = [FREE]

    def pick(**kwargs):
        return usage_choose(project, types, ident, {}, serving, **kwargs)
    paid_stall = view("analysis-devin-1", DEVIN, "limited")
    free_stall = view("analysis-devin-2", FREE_TWO, "limited")
    assert pick(views=[paid_stall]) == FREE
    assert pick(views=[free_stall]) == "devin usage limit (analysis-devin-2)"
    assert pick(views=[paid_stall, free_stall]) == "devin usage limit (analysis-devin-2)"
    limits = {"devin": "devin usage limit"}
    assert pick(limits=limits, limit_types={"devin": [DEVIN]}) == FREE
    assert pick(limits=limits, limit_types={"devin": [FREE_TWO]}) == "devin usage limit"
    assert pick(limits=limits, limit_types={"devin": [DEVIN, FREE]}) == "devin usage limit"
    # a paid type is stopped by either
    assert usage_choose(project, types, ident, {}, [DEVIN], views=[free_stall]) == \
        "devin usage limit (analysis-devin-2)"
    assert usage_choose(project, types, ident, {}, [DEVIN], limits=limits,
                        limit_types={"devin": [FREE]}) == "devin usage limit"
    # the other rules hold for a free type
    assert pick(logged_out=["devin"]) == dispatcher.LOGGED_OUT
    assert pick(check=lambda t: "needed") == dispatcher.NOT_VERIFIED
    assert pick(views=[view("impl-devin-1", FREE_TWO)]) == f"type {FREE} busy"
    assert pick(views=[view("impl-devin-1", FREE, "waitinguser")], room=1) == dispatcher.MAX_REACHED


def test_usage_context_tells_free_types_and_limit_contributors(project, monkeypatch):
    adapters = boardsettings.adapters_for(project)
    claude = adapters["claude"]
    models = dict(claude.models)
    new, old = (parse_type(name, adapters).model for name in (CLAUDE, CLAUDE_OLD))
    models[new] = {**models[new], "cost": "free"}
    models[old] = {**models[old], "cost": "paid"}  # as a fusion with a paid lead and a free sidekick
    monkeypatch.setattr(boardsettings, "adapters_for",
                        lambda _: {**adapters, "claude": replace(claude, models=models)})
    monkeypatch.setattr(boardsettings, "limit_blocks",
                        lambda _: {"claude": {"id": "claude-1", "contributors": [CLAUDE], "cause": "usage limit"}})
    ctx = dispatcher.context(project, project.board.snapshot(LIVE))
    assert ctx.free(CLAUDE)
    for name in (CLAUDE_OLD, CODEX, CLAUDE_GONE, "nothing-x-high", "claude"):
        assert not ctx.free(name), name
    assert ctx.limit_types == {"claude": [CLAUDE]}


def test_paused_harness_takes_no_card(project, fake, types):
    """global-pause T§5: the types of a paused harness are left out after rule 1; the others are judged as usual."""
    both = {"impl": [CLAUDE, CODEX]}
    room = {("impl", "claude"): 3, ("impl", "codex"): 3}
    ident = card(project, fake)
    end = datetime(2027, 1, 2, 3, 4).timestamp()

    assert choose(project, types, ident, phase_types={"impl": [CLAUDE]}, maxima=room,
                  paused={"claude": None}) == "claude paused"
    assert choose(project, types, ident, phase_types={"impl": [CLAUDE]}, maxima=room,
                  paused={"claude": end}) == "claude paused until 2027-01-02 03:04"
    # another type that can take the card does
    assert choose(project, types, ident, phase_types=both, maxima=room, paused={"claude": None}) == CODEX
    # another type that cannot gives its own reason
    assert choose(project, types, ident, phase_types=both, maxima=room, paused={"claude": None},
                  views=[view("impl-codex-1", CODEX)]) == f"type {CODEX} busy"


@pytest.mark.parametrize("paused, reason", [
    ({"claude": 2, "codex": 1}, "codex paused until {1}"),
    ({"claude": 1, "codex": 2}, "claude paused until {1}"),
    ({"claude": None, "codex": 2}, "codex paused until {2}"),
    ({"claude": None, "codex": None}, "claude paused"),
])
def test_all_types_paused_names_the_pause_that_ends_first(project, fake, types, paused, reason):
    """global-pause T§5: the harness whose pause ends first is named, one without an end last, then the type order."""
    base = datetime(2027, 1, 2, 3, 0)
    ends = {name: None if hour is None else base.replace(hour=3 + hour).timestamp() for name, hour in paused.items()}
    ident = card(project, fake)
    shown = {hour: base.replace(hour=3 + hour).strftime("%Y-%m-%d %H:%M") for hour in (1, 2)}
    expected = reason.replace("{1}", shown[1]).replace("{2}", shown[2])
    assert choose(project, types, ident, phase_types={"impl": [CLAUDE, CODEX]}, paused=ends) == expected


def test_a_paused_harness_is_not_read_before_a_card_is_handed_over(project, fake, types):
    """global-pause T§5: a paused harness with a stale usage reading is not in ``stale_for`` and does not make the card
    wait."""
    ident = card(project, fake)
    ctx = ctx_for(project, types, {"impl": [CLAUDE, CODEX]}, maxima={("impl", "claude"): 3, ("impl", "codex"): 3},
                  paused={"claude": None})
    ctx = replace(ctx, usage=UsageView(now=0.0, stale=frozenset({"claude"})))
    shown = ctx.snapshot.cards[ident]
    assert dispatcher.stale_for(shown, "impl", ctx) == set()
    assert dispatcher.choose_type(shown, "impl", ctx).name == CODEX
    ctx = replace(ctx, paused={})
    assert dispatcher.stale_for(shown, "impl", ctx) == {"claude"}


# ---------------------------------------------------------------------- force start (force-start T§2, T§3)

SLOTS = frozenset({forcestart.SLOTS})
FORCED = forcestart.IGNORED["impl"]  # what a tick ignores outside `Integration`
EITHER = {"impl": [CLAUDE, CODEX]}


def second(project, types, card_id, phase="impl", **kwargs):
    ctx = ctx_for(project, types, **kwargs)
    result = dispatcher.choose_type(ctx.snapshot.cards[card_id], phase, ctx, SLOTS)
    return result if isinstance(result, str) else result.name


@pytest.mark.parametrize("views, maxima", [
    ([view("impl-claude-1", CLAUDE)], 3),  # a busy harness
    ([view(f"impl-claude-{n}", CLAUDE, "waitinguser") for n in (1, 2)], 1),  # a reached maximum
    ([view("impl-claude-1", CLAUDE)], 1),  # both
])
def test_the_second_pass_ignores_both_limits(project, fake, types, views, maxima):
    ident = card(project, fake)
    kwargs = dict(phase_types={"impl": [CLAUDE]}, views=views, maxima={("impl", "claude"): maxima})
    assert choose(project, types, ident, **kwargs) in (f"type {CLAUDE} busy", dispatcher.MAX_REACHED)
    assert second(project, types, ident, **kwargs) == CLAUDE


@pytest.mark.parametrize("card_kwargs, kwargs, reason", [
    (dict(ticks=["only use codex for implementation"]), {}, dispatcher.UNAVAILABLE),
    (dict(labels=[CODEX]), {}, dispatcher.UNAVAILABLE),
    ({}, dict(paused={"claude": None}), messages.paused_reason("claude", None)),
    ({}, dict(logged_out=["claude"]), dispatcher.LOGGED_OUT),
    ({}, dict(check=lambda t: "timeout"), dispatcher.NOT_VERIFIED),
    ({}, dict(views=[view("impl-claude-1", CLAUDE, not_starting=True)]), f"type {CLAUDE} not starting"),
    ({}, dict(views=[view("impl-claude-1", CLAUDE, "limited")]), "claude usage limit (impl-claude-1)"),
])
def test_the_second_pass_keeps_every_other_rule(project, fake, types, card_kwargs, kwargs, reason):
    ident = card(project, fake, **card_kwargs)
    result = second(project, types, ident, phase_types={"impl": [CLAUDE]}, **kwargs)
    assert result == reason


def test_the_second_pass_keeps_the_cost_rule(project, fake, types):
    ident = card(project, fake)
    ctx = ctx_for(project, types, {"impl": [CLAUDE]})
    ctx = replace(ctx, cost_refused=lambda phase, agent_type: True)
    assert dispatcher.choose_type(ctx.snapshot.cards[ident], "impl", ctx, SLOTS) == dispatcher.NO_LONGER_FREE


def forced_ctx(project, types, phase="impl", allowances=None, stale=(), phase_types=None, views=(), reserved=None,
               **kwargs):
    ctx = ctx_for(project, types, phase_types or {phase: [CLAUDE]}, views=views, **kwargs)
    return replace(ctx, usage=UsageView(NOW, allowances or {}, frozenset(stale)), reserved=reserved or {})


def decide(ctx, card_id, phase="impl"):
    decision = dispatcher.decide(ctx.snapshot.cards[card_id], phase, ctx)
    result = decision.result
    return decision, result if isinstance(result, str) else result.name


BUSY_CLAUDE = view("impl-claude-1", CLAUDE)


def test_a_tick_runs_the_second_pass(project, fake, types):
    unticked, ticked = card(project, fake, force=False), card(project, fake, force=True)
    ctx = forced_ctx(project, types, views=[BUSY_CLAUDE])
    decision, result = decide(ctx, unticked)
    assert (result, decision.eligible, decision.ignored) == (f"type {CLAUDE} busy", True, frozenset())
    decision, result = decide(ctx, ticked)
    assert (result, decision.eligible, decision.ignored) == (CLAUDE, True, FORCED)
    used = forced_ctx(project, types, views=[BUSY_CLAUDE], allowances={"claude": allow(0, 4, 50)})
    decision, result = decide(used, ticked)
    assert result.startswith("claude allowance used up") and decision.ignored == FORCED


def test_the_regular_pass_comes_first(project, fake, types):
    """A free slot wins, in review also against a more independent busy type."""
    ident = card(project, fake, "review", labels=[CLAUDE], force=True)
    ctx = forced_ctx(project, types, "review", phase_types={"review": [CLAUDE, CODEX]},
                     views=[view("review-codex-1", CODEX)], maxima={("review", "claude"): 2})
    decision, result = decide(ctx, ident, "review")
    assert result == CLAUDE and decision.ignored == frozenset()


def test_reading_usage_in_either_pass(project, fake, types):
    ident = card(project, fake, force=True)
    free = forced_ctx(project, types, stale=["claude"])
    decision, result = decide(free, ident)
    assert result == dispatcher.READING_USAGE and decision.ignored == frozenset()
    assert dispatcher.stale_for(free.snapshot.cards[ident], "impl", free, decision.ignored) == {"claude"}
    busy = forced_ctx(project, types, views=[BUSY_CLAUDE], stale=["claude"])
    decision, result = decide(busy, ident)
    assert result == dispatcher.READING_USAGE and decision.ignored == FORCED
    assert dispatcher.stale_for(busy.snapshot.cards[ident], "impl", busy, decision.ignored) == {"claude"}
    assert dispatcher.stale_for(busy.snapshot.cards[ident], "impl", busy) == set()


def test_integration_never_ignores_a_slot(project, fake, types):
    ident = card(project, fake, "integration", force=True)
    ctx = forced_ctx(project, types, "integration", views=[view("integration-claude-1", CLAUDE)])
    decision, result = decide(ctx, ident, "integration")
    assert result == f"type {CLAUDE} busy" and decision.ignored == {forcestart.RESERVE}
    assert not dispatcher.offered(ctx.snapshot.cards[ident], "integration", ctx, decision)


def is_offered(ctx, card_id, phase="impl"):
    decision = dispatcher.decide(ctx.snapshot.cards[card_id], phase, ctx)
    return dispatcher.offered(ctx.snapshot.cards[card_id], phase, ctx, decision)


@pytest.mark.parametrize("kwargs, card_kwargs, expected", [
    (dict(views=[BUSY_CLAUDE]), {}, True),
    (dict(views=[view("impl-claude-1", CLAUDE, "waitinguser")]), {}, True),  # maximum of 1
    ({}, {}, False),  # taken at once
    (dict(logged_out=["claude"]), {}, False),
    (dict(paused={"claude": None}), {}, False),
    (dict(views=[view("impl-claude-1", CLAUDE, "limited")]), {}, False),
    (dict(views=[view("impl-claude-1", CLAUDE, not_starting=True)]), {}, False),
    (dict(check=lambda t: "timeout"), {}, False),
    (dict(views=[BUSY_CLAUDE], allowances={"claude": allow(0, 4, 50)}), {}, False),  # used up
    (dict(views=[BUSY_CLAUDE], allowances={"claude": allow(40, 4, 50)}), {}, True),
    (dict(stale=["claude"]), {}, False),  # reading
    # the waiting reason hides the busy type
    (dict(phase_types=EITHER, views=[BUSY_CLAUDE], logged_out=["codex"]), {}, True),
    (dict(phase_types=EITHER, views=[BUSY_CLAUDE]), dict(ticks=["only use claude for implementation"]), True),
])
def test_offered(project, fake, types, kwargs, card_kwargs, expected):
    ident = card(project, fake, **card_kwargs)
    assert is_offered(forced_ctx(project, types, **kwargs), ident) is expected


@pytest.mark.parametrize("change", ["hold", "description"])
def test_an_ineligible_card_is_not_offered(project, fake, types, change):
    ident = card(project, fake)
    if change == "hold":
        fake.user_label(ident, project.cfg.labels["hold"])
    else:
        fake.state["cards"][ident]["desc"] = ""
    ctx = forced_ctx(project, types, views=[BUSY_CLAUDE])
    assert not is_offered(ctx, ident)


# ------------------------------------------------------------------- usage reserve (usage-reserve T§5, T§9)

BOTH = [CLAUDE, CODEX]


def held(hours=2.0, limit=80):
    """A reserve that holds, ending ``hours`` after NOW (None: the end is not known)."""
    return Reserve(limit, (("5h", 85.0),), None if hours is None else NOW + hours * 3600)


def reason(harness, hours=2.0, limit=80):
    until = None if hours is None else NOW + hours * 3600
    return f"{harness} {messages.reserved_reason(limit, until)}"


def reserve_waits(project, types, card_id, allowances=None, serving=BOTH, phase="impl", **kwargs):
    """The reason ``card_id`` waits and the harnesses its comment would name."""
    ctx = usage_ctx(project, types, allowances or {}, serving, phase, **kwargs)
    shown = ctx.snapshot.cards[card_id]
    chosen = dispatcher.choose_type(shown, phase, ctx)
    assert isinstance(chosen, str), chosen
    return chosen, sorted(dispatcher.reserve_wait(shown, phase, ctx, chosen))


@pytest.mark.parametrize("reserved, expected", [({}, CLAUDE), ({"claude": held()}, CODEX)])
def test_reserved_harness_is_passed_over_for_another_that_can_take_the_card(project, fake, types, reserved,
                                                                           expected):
    """usage-reserve F§8 test 2: Claude resets first and takes the card, unless its reserve holds."""
    allowances = {"claude": allow(15, 2, 80), "codex": allow(10, 3, 80)}
    assert usage_choose(project, types, card(project, fake), allowances, BOTH, reserved=reserved) == expected


@pytest.mark.parametrize("phase, serving", [("impl", [DEVIN, FREE]), ("review", [DEVIN, FREE])])
def test_reserved_harness_with_a_free_type_still_takes_the_card(project, fake, types, phase, serving):
    """usage-reserve F§8 test 9."""
    ident = card(project, fake, phase)
    assert usage_choose(project, types, ident, {}, serving, phase, reserved={"devin": held()}) == FREE


def test_reserve_reason_when_the_held_type_is_alone(project, fake, types):
    ident = card(project, fake)
    assert reserve_waits(project, types, ident, serving=[CLAUDE], reserved={"claude": held(2, 70)}) == \
        (reason("claude", 2, 70), ["claude"])
    assert reserve_waits(project, types, ident, serving=[CLAUDE], reserved={"claude": held(None)}) == \
        (reason("claude", None), ["claude"])


@pytest.mark.parametrize("views, room", [
    ([view("impl-claude-1", CLAUDE)], 3),  # reserved and busy
    ([view("impl-claude-1", CLAUDE, "waitinguser")], 1),  # reserved and at its maximum
])
def test_reserve_reason_of_a_held_type_without_room(project, fake, types, views, room):
    assert reserve_waits(project, types, card(project, fake), serving=[CLAUDE], views=views, room=room,
                         reserved={"claude": held()}) == (reason("claude"), ["claude"])


@pytest.mark.parametrize("kwargs, expected", [
    ({"logged_out": ["claude"]}, dispatcher.LOGGED_OUT),
    ({"check": lambda t: "rejected"}, dispatcher.NOT_VERIFIED),
    ({"views": [view("analysis-claude-1", CLAUDE, "limited")]}, "claude usage limit (analysis-claude-1)"),
])
def test_reserve_does_not_replace_the_reason_of_a_type_that_could_not_start(project, fake, types, kwargs, expected):
    """usage-reserve T§5: unticking the reserve would not free it, so it is not held."""
    assert reserve_waits(project, types, card(project, fake), serving=[CLAUDE], reserved={"claude": held()},
                         **kwargs) == (expected, [])


def test_reserve_leaves_a_more_independent_reviewer_to_the_implementer_harness(project, fake, types):
    ident = card(project, fake, "review", labels=[f"impl: {CLAUDE}"])
    assert usage_choose(project, types, ident, {}, BOTH, "review") == CODEX
    assert usage_choose(project, types, ident, {}, BOTH, "review", reserved={"codex": held()}) == CLAUDE


@pytest.mark.parametrize("views, room", [
    ([view("impl-codex-1", CODEX)], 3),
    ([view("impl-codex-1", CODEX, "waitinguser")], 1),
])
def test_reserved_card_waits_without_a_comment_while_another_harness_is_only_busy(project, fake, types, views, room):
    """usage-reserve F§8 test 6: the reason is the reserve, and Codex takes the card once free."""
    assert reserve_waits(project, types, card(project, fake), views=views, room=room,
                         reserved={"claude": held()}) == (reason("claude"), [])


@pytest.mark.parametrize("status, named", [
    ("needed", []), ("timeout", []), ("failed", []),
    ("rejected", ["claude"]), ("limit", ["claude"]), ("logged_out", ["claude"]),
])
def test_reserve_comment_and_the_model_check_of_another_type(project, fake, types, status, named):
    """usage-reserve T§9: only a check that is not finished keeps the comment back."""
    def check(agent_type):
        return status if agent_type.name == CODEX else "ok"
    assert reserve_waits(project, types, card(project, fake), check=check,
                         reserved={"claude": held()}) == (reason("claude"), named)


@pytest.mark.parametrize("kwargs", [
    {"logged_out": ["codex"]},
    {"views": [view("analysis-codex-1", CODEX, "limited")]},
    {"views": [view("analysis-codex-1", CODEX, "limited")],
     "check": lambda t: "needed" if t.name == CODEX else "ok"},
    {"limits": {"codex": "codex usage limit"}},
    {"views": [view("impl-codex-1", CODEX, not_starting=True)]},
    {"paused": {"codex": None}},
    {"allowances": {"codex": allow(0, 3, 50)}},
])
def test_reserve_comment_when_the_other_harness_cannot_take_the_card(project, fake, types, kwargs):
    """usage-reserve F§6: logged out, stalled, not starting, paused or used up does not keep the comment back."""
    assert reserve_waits(project, types, card(project, fake), reserved={"claude": held()},
                         **kwargs) == (reason("claude"), ["claude"])


def test_reserve_comment_waits_for_a_stale_reading_of_another_harness(project, fake, types):
    ident = card(project, fake)
    assert reserve_waits(project, types, ident, stale=["codex"], reserved={"claude": held()}) == \
        (dispatcher.READING_USAGE, [])


def test_reserve_comment_with_an_unknown_usage_of_another_harness(project, fake, types):
    """An unread but idle harness takes the card; a busy one of unknown usage keeps the comment back."""
    ident = card(project, fake)
    reserved = {"claude": held()}
    assert usage_choose(project, types, ident, {}, BOTH, reserved=reserved) == CODEX
    assert reserve_waits(project, types, ident, views=[view("impl-codex-1", CODEX)], reserved=reserved) == \
        (reason("claude"), [])


@pytest.mark.parametrize("claude, codex, named", [
    (5, 2, "codex"), (2, 5, "claude"), (None, 9, "codex"), (9, None, "claude"), (None, None, "claude"),
])
def test_reserve_reason_names_the_harness_whose_reserve_ends_first(project, fake, types, claude, codex, named):
    reserved = {"claude": held(claude), "codex": held(codex)}
    hours = {"claude": claude, "codex": codex}[named]
    assert reserve_waits(project, types, card(project, fake), reserved=reserved) == \
        (reason(named, hours), ["claude", "codex"])


def test_reserve_reason_comes_before_used_up(project, fake, types):
    ident = card(project, fake)
    reserved = {"claude": held()}
    assert reserve_waits(project, types, ident, {"codex": allow(0, 3, 50)}, reserved=reserved) == \
        (reason("claude"), ["claude"])


def test_used_up_harness_alone_waits_as_used_up_without_a_comment(project, fake, types):
    """usage-reserve F§8 test 14: a used-up harness is not reserved."""
    ident = card(project, fake)
    when = datetime.fromtimestamp(NOW + 3 * 3600).strftime("%Y-%m-%d %H:%M")
    assert reserve_waits(project, types, ident, {"claude": allow(0, 3, 50)}, [CLAUDE]) == \
        (f"claude allowance used up, resets {when}", [])


def test_paused_harness_is_never_named_by_the_reserve(project, fake, types):
    """usage-reserve F§5: a pause prevails."""
    ident = card(project, fake)
    reserved = {"claude": held(1), "codex": held(2)}
    assert reserve_waits(project, types, ident, reserved=reserved, paused={"claude": None, "codex": None}) == \
        ("claude paused", [])
    assert reserve_waits(project, types, ident, reserved=reserved, paused={"claude": None}) == \
        (reason("codex", 2), ["codex"])


def test_reserved_harness_is_not_read_before_a_card_is_handed_over(project, fake, types):
    ident = card(project, fake)
    ctx = usage_ctx(project, types, {}, BOTH, stale=["claude", "codex"], reserved={"claude": held()})
    shown = ctx.snapshot.cards[ident]
    assert dispatcher.stale_for(shown, "impl", ctx) == {"codex"}
    assert [t.name for t in dispatcher.roomy_types(shown, "impl", ctx)] == [CODEX]
    assert usage_choose(project, types, ident, {}, BOTH, stale=["claude"], reserved={"claude": held()}) == CODEX


# ---------------------------------------------------------------------- force start with a reserve (force-start T§6)

@pytest.mark.parametrize("views", [[], [BUSY_CLAUDE]], ids=["reserve alone", "reserve and busy"])
def test_a_tick_ignores_the_reserve(project, fake, types, views):
    unticked, ticked = card(project, fake, force=False), card(project, fake, force=True)
    ctx = forced_ctx(project, types, views=views, reserved={"claude": held()})
    assert decide(ctx, unticked)[1] == reason("claude")
    assert is_offered(ctx, unticked)
    decision, result = decide(ctx, ticked)
    assert (result, decision.ignored) == (CLAUDE, FORCED)


@pytest.mark.parametrize("kwargs, expected", [
    (dict(paused={"claude": None}), messages.paused_reason("claude", None)),
    (dict(allowances={"claude": allow(0, 4, 50)}), "claude allowance used up"),
])
def test_a_tick_starts_no_paused_or_used_up_reserved_harness(project, fake, types, kwargs, expected):
    ident = card(project, fake, force=True)
    ctx = forced_ctx(project, types, reserved={"claude": held()}, **kwargs)
    assert decide(ctx, ident)[1].startswith(expected)
    assert not is_offered(ctx, ident)


def test_a_free_unreserved_harness_takes_a_ticked_card_in_the_regular_pass(project, fake, types):
    ident = card(project, fake, force=True)
    ctx = forced_ctx(project, types, phase_types=EITHER, reserved={"claude": held()})
    decision, result = decide(ctx, ident)
    assert (result, decision.ignored) == (CODEX, frozenset())
    assert not is_offered(ctx, ident)


@pytest.mark.parametrize("views, taken", [([], True), ([view("integration-claude-1", CLAUDE)], False)],
                         ids=["idle integrator", "busy integrator"])
def test_integration_offers_only_for_the_reserve(project, fake, types, views, taken):
    ident = card(project, fake, "integration", force=True)
    ctx = forced_ctx(project, types, "integration", views=views, reserved={"claude": held()})
    decision, result = decide(ctx, ident, "integration")
    assert decision.ignored == {forcestart.RESERVE}
    assert result == (CLAUDE if taken else f"type {CLAUDE} busy")
    unticked = card(project, fake, "integration", force=False)
    ctx = forced_ctx(project, types, "integration", views=views, reserved={"claude": held()})
    assert is_offered(ctx, unticked, "integration") is taken


@pytest.mark.parametrize("claude, expected", [(None, CLAUDE), (allow(0, 4, 50), "codex allowance used up")])
def test_a_ticked_card_never_gets_the_reserves_reason(project, fake, types, claude, expected):
    """Codex is used up; Claude is reserved, and in the second row used up too."""
    ident = card(project, fake, force=True)
    allowances = {"codex": allow(0, 2, 50), **({"claude": claude} if claude else {})}
    ctx = forced_ctx(project, types, phase_types=EITHER, allowances=allowances, reserved={"claude": held()})
    result = decide(ctx, ident)[1]
    assert result.startswith(expected) and "reserved" not in result


def test_the_forced_pass_reads_the_reserved_harness(project, fake, types):
    ident = card(project, fake, force=True)
    ctx = forced_ctx(project, types, stale=["claude"], reserved={"claude": held()})
    decision, result = decide(ctx, ident)
    assert (result, decision.ignored) == (dispatcher.READING_USAGE, FORCED)
    shown = ctx.snapshot.cards[ident]
    assert dispatcher.stale_for(shown, "impl", ctx, decision.ignored) == {"claude"}
    assert dispatcher.stale_for(shown, "impl", ctx) == set()


# ---------------------------------------------------------------------- question cards take any free slot (question-slots T§1)


def question_and_task(project, fake, **kwargs):
    """A question card and a task card with the same items."""
    return card(project, fake, question=True, **kwargs), card(project, fake, **kwargs)


@pytest.mark.parametrize("busy", [
    view("impl-claude-2", CLAUDE),
    view("impl-claude-2", CLAUDE, "idle", assigned=True, holds=["x"]),
], ids=["working", "assigned"])
def test_a_question_takes_a_free_slot_beside_a_working_instance(project, fake, types, busy):
    """question-slots F§4 tests 1 and 3."""
    question, task = question_and_task(project, fake)
    kwargs = dict(phase_types={"impl": [CLAUDE]}, views=[view("impl-claude-1", CLAUDE, "waitinguser"), busy],
                  maxima={("impl", "claude"): 5})
    assert choose(project, types, question, **kwargs) == CLAUDE
    assert choose(project, types, task, **kwargs) == f"type {CLAUDE} busy"
    alone = dict(phase_types={"impl": [CLAUDE]}, views=[busy], maxima={("impl", "claude"): 1})
    assert choose(project, types, question, **alone) == dispatcher.MAX_REACHED
    assert choose(project, types, task, **alone) == f"type {CLAUDE} busy"


def test_a_question_waits_with_max_reached_when_no_slot_is_free(project, fake, types):
    """question-slots F§4 test 2."""
    kwargs = dict(phase_types={"impl": [CLAUDE]}, maxima={("impl", "claude"): 2},
                  views=[view("impl-claude-1", CLAUDE), view("impl-claude-2", CLAUDE, "waitinguser")])
    question, task = question_and_task(project, fake)
    assert choose(project, types, question, **kwargs) == dispatcher.MAX_REACHED
    assert choose(project, types, task, **kwargs) == f"type {CLAUDE} busy"
    question, task = question_and_task(project, fake, ticks=["do not use codex for implementation"])
    assert choose(project, types, question, **kwargs) == dispatcher.MAX_REACHED
    assert choose(project, types, task, **kwargs) == dispatcher.UNAVAILABLE


BESIDE = view("impl-claude-1", CLAUDE)


@pytest.mark.parametrize("kwargs, expected, named", [
    (dict(logged_out=["claude"], views=[BESIDE]), dispatcher.LOGGED_OUT, []),
    (dict(paused={"claude": None}, views=[BESIDE]), "claude paused", []),
    (dict(views=[BESIDE, view("impl-claude-2", CLAUDE, "limited")]), "claude usage limit (impl-claude-2)", []),
    (dict(views=[BESIDE, not_starting("impl-claude-2", CLAUDE)]), f"type {CLAUDE} not starting", []),
    (dict(check=lambda t: "needed", views=[BESIDE]), dispatcher.NOT_VERIFIED, []),
    (dict(reserved={"claude": held()}, views=[BESIDE]), reason("claude"), ["claude"]),
], ids=["logged out", "paused", "limited", "not starting", "check not finished", "reserved"])
def test_a_question_waits_for_the_same_obstacles_beside_a_working_instance(project, fake, types, kwargs, expected,
                                                                           named):
    """question-slots F§4 test 8."""
    for ident in question_and_task(project, fake):
        assert reserve_waits(project, types, ident, serving=[CLAUDE], **kwargs) == (expected, named)


def test_a_question_goes_to_the_preferred_of_two_working_types(project, fake, types):
    """question-slots F§4 test 9: Claude resets first and is preferred."""
    allowances = {"claude": allow(15, 2, 80), "codex": allow(10, 3, 80)}
    working = [view("impl-claude-1", CLAUDE), view("impl-codex-1", CODEX)]
    question, task = question_and_task(project, fake)
    ticked = card(project, fake, question=True, ticks=["do not use claude for implementation"])

    def pick(ident, views=working, **kwargs):
        return usage_choose(project, types, ident, allowances, BOTH, views=views, **kwargs)
    assert pick(question) == CLAUDE
    assert pick(task) == f"type {CLAUDE} busy"
    assert pick(ticked) == CODEX
    full = working + [view(f"impl-codex-{n}", CODEX, "waitinguser") for n in (2, 3)]  # usage_ctx's maximum is 3
    assert pick(ticked, full) == dispatcher.MAX_REACHED
    assert pick(question, stale=("claude",)) == dispatcher.READING_USAGE


def test_a_question_goes_to_a_working_free_type(project, fake, types):
    """question-slots F§4 test 10."""
    question, task = question_and_task(project, fake)
    views = [view("impl-devin-1", FREE), view("impl-claude-1", CLAUDE, "idle")]

    def pick(ident):
        return usage_choose(project, types, ident, {}, [CLAUDE, FREE], views=views, room=2)
    assert pick(question) == FREE
    assert pick(task) == CLAUDE


# ---------------------------------------------------------------------- waiting_for_turn (waiting-prefix T§3)

def is_waiting(ctx, card_id, phase="impl"):
    shown = ctx.snapshot.cards[card_id]
    decision = dispatcher.decide(shown, phase, ctx)
    return dispatcher.waiting_for_turn(shown, phase, ctx, decision)


@pytest.mark.parametrize("phase", ["analysis", "impl", "review", "integration"])
@pytest.mark.parametrize("views", [
    "busy",
    "max_waitinguser",
    "waitingtests",
    "blocked_idle",
], ids=["busy", "max waitinguser", "waitingtests", "blocked idle"])
def test_waiting_for_turn_missing_slot_in_all_phases(project, fake, types, phase, views):
    """waiting-prefix T§3: missing slots qualify in all four phases, including `integration`, `waitingtests` and
    blocked idle instances filling the maximum."""
    ident = card(project, fake, phase)
    if views == "busy":
        inst = [view(f"{phase}-claude-1", CLAUDE, "working")]
        room = 3
    elif views == "max_waitinguser":
        inst = [view(f"{phase}-claude-1", CLAUDE, "waitinguser")]
        room = 1
    elif views == "waitingtests":
        inst = [view(f"{phase}-claude-1", CLAUDE, "waitingtests", short_test_wait=True)]
        room = 3
    else:
        inst = [view(f"{phase}-claude-1", CLAUDE, "idle", blocked=True)]
        room = 1
    ctx = forced_ctx(project, types, phase, views=inst, maxima={(phase, "claude"): room})
    assert is_waiting(ctx, ident, phase) is True


@pytest.mark.parametrize("phase", ["analysis", "impl", "review", "integration"])
def test_waiting_for_turn_usage_reserve_in_all_phases(project, fake, types, phase):
    ident = card(project, fake, phase)
    ctx = forced_ctx(project, types, phase, reserved={"claude": held()})
    assert is_waiting(ctx, ident, phase) is True


def test_waiting_for_turn_overlap_and_dependency(project, fake, types):
    from kankan import overlap
    from kankan.deps import DepStatus, Target

    dep_card = card(project, fake, "impl")
    ctx = replace(forced_ctx(project, types), _deps={dep_card: DepStatus((Target("abcdefgh", "Blocker", "waiting"),))})
    assert is_waiting(ctx, dep_card, "impl") is True
    # Dependency wait keeps qualifying even when the harness is paused or logged out.
    ctx_paused = replace(ctx, paused={"claude": None}, logged_out={"claude"})
    assert is_waiting(ctx_paused, dep_card, "impl") is True
    # Pending check and dependency problem also qualify.
    for state, problems in (("pending", ()), ("problem", ("missing",))):
        ctx_state = replace(forced_ctx(project, types),
                            _deps={dep_card: DepStatus((Target("abcdefgh", "Blocker", state, problems),))})
        assert is_waiting(ctx_state, dep_card, "impl") is True

    # Completed analysis waiting on a dependency qualifies.
    ana_card = card(project, fake, "analysis")
    ana_rec = Record(card=ana_card, short=fake.state["cards"][ana_card]["shortLink"], stage="analysis",
                     analysis={"step": "complete", "selected": {}, "files": {}})
    ctx_ana = replace(forced_ctx(project, types, "analysis"),
                      records={ana_card: ana_rec},
                      _deps={ana_card: DepStatus((Target("abcdefgh", "Blocker", "waiting"),))},
                      paused={"claude": None})
    assert is_waiting(ctx_ana, ana_card, "analysis") is True

    # File overlap in `impl` qualifies (even with idle implementer and paused harness), but not in `review`.
    ov_card = card(project, fake, "impl")
    wait = overlap.Wait(card_id="blocker", short_link="Blk12345", shared=("a.py",))
    ctx_ov = replace(forced_ctx(project, types, "impl"), overlaps={ov_card: wait}, paused={"claude": None})
    assert is_waiting(ctx_ov, ov_card, "impl") is True
    ov_review = card(project, fake, "review")
    ctx_ov_rev = replace(forced_ctx(project, types, "review"), overlaps={ov_review: wait})
    assert is_waiting(ctx_ov_rev, ov_review, "review") is False


def test_waiting_for_turn_force_start_ticked_cases(project, fake, types):
    from kankan import overlap
    from kankan.deps import DepStatus, Target

    # Integration with busy integrator and Force start ticked still waits for its turn.
    int_card = card(project, fake, "integration", force=True)
    ctx_int = forced_ctx(project, types, "integration", views=[view("integration-claude-1", CLAUDE)])
    assert is_waiting(ctx_int, int_card, "integration") is True

    # Implementation with Force start ticked and dependency or overlap still waits for its turn.
    dep_card = card(project, fake, "impl", force=True)
    ctx_dep = replace(forced_ctx(project, types), _deps={dep_card: DepStatus((Target("abcdefgh", "B", "waiting"),))})
    assert is_waiting(ctx_dep, dep_card, "impl") is True

    ov_card = card(project, fake, "impl", force=True)
    ctx_ov = replace(forced_ctx(project, types),
                     overlaps={ov_card: overlap.Wait("blocker", "Blk12345", ("a.py",))})
    assert is_waiting(ctx_ov, ov_card, "impl") is True

    # Implementation with Force start ticked and used-up allowance does NOT wait for its turn.
    used_card = card(project, fake, "impl", force=True)
    ctx_used = forced_ctx(project, types, views=[BUSY_CLAUDE], allowances={"claude": allow(0, 4, 50)})
    assert is_waiting(ctx_used, used_card, "impl") is False

    # Implementation with Force start ticked and room + available allowance is assigned directly.
    free_card = card(project, fake, "impl", force=True)
    ctx_free = forced_ctx(project, types, views=[BUSY_CLAUDE], allowances={"claude": allow(50, 4, 50)})
    assert is_waiting(ctx_free, free_card, "impl") is False


@pytest.mark.parametrize("kwargs, card_kwargs, expected", [
    ({}, {}, False),  # taken at once
    (dict(logged_out=["claude"]), {}, False),
    (dict(paused={"claude": None}), {}, False),
    (dict(views=[view("impl-claude-1", CLAUDE, "limited")]), {}, False),
    (dict(views=[view("impl-claude-1", CLAUDE, not_starting=True)]), {}, False),
    (dict(check=lambda t: "timeout"), {}, False),
    (dict(views=[BUSY_CLAUDE], allowances={"claude": allow(0, 4, 50)}), {}, False),
    (dict(stale=["claude"]), {}, False),  # READING_USAGE
    (dict(unserved=["impl"]), {}, False),  # disabled phase
    (dict(phase_types={"impl": [CLAUDE]}), dict(ticks=["do not use claude for implementation"]), False),
    (dict(phase_types={"impl": [CLAUDE]}), dict(labels=[CODEX]), False),
    (dict(phase_types={"impl": [CLAUDE, CODEX]}),
     dict(ticks=[f"only use {CLAUDE} for implementation", f"only use {CODEX} for implementation"]), False),
    # Mixed busy/reserved + unavailable harness still qualifies.
    (dict(phase_types=EITHER, views=[BUSY_CLAUDE], logged_out=["codex"]), {}, True),
    (dict(phase_types=EITHER, views=[BUSY_CLAUDE], paused={"codex": None}), {}, True),
    (dict(phase_types=EITHER, reserved={"claude": held()}, logged_out=["codex"]), {}, True),
    (dict(phase_types=EITHER, reserved={"claude": held()}, paused={"codex": None}), {}, True),
    # Window whose reset time has passed counts as available (via usage.allowance / usage._window).
    (dict(views=[BUSY_CLAUDE], allowances={"claude": usage.allowance(
        {"at": NOW, "short": {"name": "5h", "used": 100, "resets_at": NOW - 60},
         "week": {"name": "week", "used": 50, "resets_at": NOW + 3600}}, NOW)}), {}, True),
])
def test_waiting_for_turn_unavailable_mixed_reading_restrictions_and_disabled(project, fake, types, kwargs,
                                                                            card_kwargs, expected):
    ident = card(project, fake, **card_kwargs)
    unserved = kwargs.pop("unserved", None) if "unserved" in kwargs else None
    ctx = forced_ctx(project, types, **kwargs)
    if unserved is not None:
        ctx = replace(ctx, unserved=unserved)
    assert is_waiting(ctx, ident, "impl") is expected


def test_waiting_for_turn_model_check_limit_is_false(project, fake, types):
    ident = card(project, fake)
    ctx = replace(forced_ctx(project, types), check_limits={"claude": "Claude Code monthly spend limit"})
    assert is_waiting(ctx, ident, "impl") is False


@pytest.mark.parametrize("reason", ["hold", "description", "headings", "ilabel", "branch", "reassigning",
                                    "approval", "question_input", "control_card"])
def test_waiting_for_turn_higher_precedence_reasons_win_over_dep_and_overlap(project, fake, types, reason):
    from kankan import overlap
    from kankan.deps import DepStatus, Target

    ident = card(project, fake, "impl")
    short = fake.state["cards"][ident]["shortLink"]
    records = {}
    extra = {}
    if reason == "hold":
        fake.user_label(ident, project.cfg.labels["hold"])
    elif reason == "description":
        fake.state["cards"][ident]["desc"] = ""
    elif reason == "headings":
        fake.state["cards"][ident]["desc"] = "Do it.\n\n## agent: nobody-knows\nx\n"
    elif reason == "ilabel":
        l1 = fake.add_label(project.cfg.board_id, "integration: one")["id"]
        l2 = fake.add_label(project.cfg.board_id, "integration: two")["id"]
        fake.user_label(ident, l1)
        fake.user_label(ident, l2)
    elif reason == "branch":
        records[ident] = Record(card=ident, short=short, stage="impl", branch="26kankan-doesnotexist",
                                integration_branch="kankan-agents")
    elif reason == "reassigning":
        records[ident] = Record(card=ident, short=short, stage="impl", limit_reassign={"state": "accepted"})
    elif reason == "approval":
        records[ident] = Record(card=ident, short=short, stage="impl",
                                plan={"path": "p.md", "revised": True, "revised_approved": False,
                                      "revised_at": "2026-01-01T00:00:00Z"})
    elif reason == "question_input":
        fake.user_label(ident, project.cfg.labels["question"])
        records[ident] = Record(card=ident, short=short, stage="impl", kind="question",
                                qa_reassigned={"at": "2026-01-01T00:00:00Z", "answered": True})
    elif reason == "control_card":
        extra["control_cards"] = frozenset({ident})
    # Rule 6 (DEPENDENCY) precedes rule 8 (branch); rule 10 (approval / question_input) follows rule 9 (OVERLAPS).
    if reason in ("approval", "question_input"):
        deps_map = {}
        ov_map = {}
    elif reason == "branch":
        deps_map = {}
        ov_map = {ident: overlap.Wait("blocker", "Blk12345", ("a.py",))}
    else:
        deps_map = {ident: DepStatus((Target("abcdefgh", "Blocker", "waiting"),))}
        ov_map = {ident: overlap.Wait("blocker", "Blk12345", ("a.py",))}
    ctx = replace(
        forced_ctx(project, types, views=[BUSY_CLAUDE]),
        records=records,
        overlaps=ov_map,
        _deps=deps_map,
        **extra,
    )
    assert is_waiting(ctx, ident, "impl") is False
