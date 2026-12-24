"""Choosing a type (agents technical §6.3; agents functional §12 tests 1–4, 7; workflow functional §15 test 7;
workflow technical §8.1; agents technical §5.9)."""
import json
from dataclasses import replace

import pytest

from kankan.boardreader import LIVE
from kankan.refstore import card_ref
from kankan import boardsettings, checklists, dispatcher, labels
from kankan.cards import Record
from kankan.config import save_config
from kankan.model_catalog import parse_type
from kankan.workflow import Context, InstanceView
from tests.helpers import bind_project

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


def ctx_for(project, types, phase_types, views=(), maxima=None, logged_out=(), check=lambda t: "ok"):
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
                   label_type=label_type)


def view(name, agent_type, state="working", liveness="alive", **changes):
    phase, harness, _ = name.split("-")
    return InstanceView(name=name, phase=phase, harness=harness, type=agent_type, liveness=liveness, state=state,
                        launcher_state=state, **changes)


def card(project, fake, list_key="impl", labels=(), ticks=(), question=False):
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
