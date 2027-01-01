"""The dispatcher (agents technical §6): the only process that assigns cards to instances, starts and stops instances,
normalizes cards, routes question cards, maintains control cards and sweeps stale prefixes and `Resume` labels.

``choose_type`` and ``decide`` are pure decisions over a ``workflow.Context``; ``assign`` rechecks them on live data
under the project lock and writes the assignment in one ref transaction. ``choose_type`` also weighs the harnesses'
usage allowances (harness-usage T§6), which the context carries."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import secrets
import socket
import threading
import time
from contextlib import ExitStack
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Mapping, NamedTuple, Optional, Sequence, Union

from kankan import normalization_controller, normalization_reset
from kankan import agentreports, attachments, build, clock, faults, gitutil, inspector_dispatch, inspector_publish, procutil
from kankan import turbo
from kankan.boardreader import LIVE, max_age
from kankan.config import Paths, atomic_write_json, file_lock, project_lock, read_json
from kankan.errors import KankanError, Status
from kankan.refstore import (INSTANCE_PREFIX, Create, Delete, Op, RefValue, Update, Verify, card_ref, dispatcher_ref,
                             instance_ref)
from kankan.tmux import Tmux
from kankan.trello import Card, Snapshot
from kankan import (alerts, boardconfig, boardsettings, cards, costs, fastpoll, fastpoll_titles, cardsections, cardsections_feedback,
                       config, controlcards, deps, dirtyworktree, dispatcherstate, forcestart, globalcommands, ibranches, inspector, instances, instancestate, labels,
                       limit_reassign, login, messages, model_catalog, normalize, notify, overlap, prefix, reserve, teamreview,
                       tmux_names, trello, tune, unheld, usage, waitingprefix, workflow, worktrees)
from kankan.adapters import Adapter, adapter_types, load_adapter, maker, named_catalog, program
from kankan.model_catalog import AgentType, offered_types, parse_type
from kankan.workflow import Context, InstanceView

if TYPE_CHECKING:
    from kankan.project import Project

CONFLICT = "workflow agents conflict"
UNAVAILABLE = "workflow agent unavailable"
BUSY = "type {type} busy"
MAX_REACHED = "max reached"
NOT_VERIFIED = "not verified"
NO_LONGER_FREE = "no longer free"  # devin-harness T§8: a type chosen while free whose model is now paid
LOGGED_OUT = "harness logged out"
NOT_STARTING = "type {type} not starting"
NO_TYPE = "no agent type enabled"  # harness-enable F§3: every harness of the phase is disabled
READING_USAGE = "reading harness usage"  # harness-usage T§6: the card waits for the allowance of a harness
NEARLY_FINISHED_WEEK = 10  # harness-usage F§4: less than this left in the week sets a paid type aside
RESET_SOON_SECONDS = 3600  # a short window that resets within this makes the week decide
SIMILAR_LEFT = 20  # percentage points under which two allowances are alike


def _harness_of(name: str) -> str:
    return name.split("-", 1)[0]


def _maker(adapters: Mapping[str, Adapter], agent_type: AgentType) -> str:
    """devin-harness T§7: the maker of a type's model, its harness when the adapter no longer lists the model."""
    adapter = adapters.get(agent_type.harness)
    model = adapter.models.get(agent_type.model) if adapter is not None else None
    return maker(adapter, model) if adapter is not None and model is not None else agent_type.harness


def label_types(card: Card, ctx: Context) -> list[AgentType]:
    """The agent types of the card's implementer labels (workflow T§8.1): every label named ``impl: <type>`` or, set by
    an earlier version, ``<type>``, whose type is one of a known harness, each type once."""
    found: dict[str, AgentType] = {}
    for name in ctx.label_names(card):
        agent_type = ctx.label_type(name)
        if agent_type is not None:
            found.setdefault(agent_type.name, agent_type)
    return list(found.values())


def _question(card: Card, phase: str, ctx: Context) -> bool:
    """Whether the type rules treat ``card`` as a question (question-slots T§1): its implementer label does not bind
    it, and a `working` instance does not keep a type from taking it."""
    return phase == "impl" and ctx.kind(card, ctx.records.get(card.id)) == "question"


def _allowed(card: Card, phase: str, ctx: Context) -> Union[list[AgentType], str]:
    """Rule 1 of agents T§6.3: the types of the phase the card's agent items and implementer label allow, or
    `workflow agents conflict` / `workflow agent unavailable`; `no agent type enabled` when no harness serves it."""
    if phase in ctx.unserved:
        return NO_TYPE
    labelled: Optional[list[AgentType]] = None
    if phase == "impl" and not _question(card, phase, ctx):
        labelled = label_types(card, ctx)
    return static_types(card, phase, ctx.phase_types.get(phase, []), labelled)


def static_types(card: Card, phase: str, types: Sequence[AgentType], labelled: Optional[list[AgentType]] = None
                 ) -> Union[list[AgentType], str]:
    """The configured ``types`` of ``phase`` the card's agent items accept and, when ``labelled`` (the types of
    the card's implementer labels) is given, its implementer label, whatever the instances' availability; else
    `workflow agents conflict` / `workflow agent unavailable`. A reassignment (limit-reassign T§2) checks it without
    the implementer label. Only the `only use` items can contradict each other (excluded-agents T§3)."""
    ticks = workflow.agent_items(card, phase)
    required = {item.who for item in ticks if not item.excludes}
    tick_types = {who for who in required if "-" in who}
    tick_harnesses = {who for who in required if "-" not in who}
    if len(tick_types) > 1 or len(tick_harnesses) > 1:
        return CONFLICT
    if tick_types and tick_harnesses and _harness_of(next(iter(tick_types))) not in tick_harnesses:
        return CONFLICT
    label: Optional[AgentType] = None
    if labelled is not None:
        if len(labelled) > 1:
            return CONFLICT
        label = labelled[0] if labelled else None
        if label is not None and not all(item.accepts(label.name) for item in ticks):
            return CONFLICT
    allowed = [agent_type for agent_type in types
               if all(item.accepts(agent_type.name) for item in ticks)
               and (label is None or agent_type.name == label.name)]
    return allowed if allowed else UNAVAILABLE


def _in_phase(ctx: Context, phase: str, harness: str) -> list[InstanceView]:
    return [view for view in ctx.instances if view.phase == phase and view.harness == harness]


def _limited(ctx: Context, harness: str,
             counts: Optional[Callable[[InstanceView], bool]] = None) -> Optional[InstanceView]:
    """The first instance of ``harness`` stalled by a usage limit, of those ``counts`` accepts."""
    return min((view for view in ctx.instances if view.harness == harness and view.launcher_state == "limited"
                and (counts is None or counts(view))), key=lambda view: view.name, default=None)


def idle_instance(ctx: Context, phase: str, agent_type: AgentType) -> Optional[InstanceView]:
    """The idle, unblocked instance of ``agent_type`` in ``phase`` with the lowest number (agents T§6.4 step 2)."""
    idle = [view for view in _in_phase(ctx, phase, agent_type.harness) if view.type == agent_type.name and view.idle()]
    return min(idle, key=lambda view: int(view.name.rsplit("-", 1)[1]), default=None)


def _counted(ctx: Context, phase: str, harness: str) -> list[InstanceView]:
    """The instances that count against the maximum: an instance asked to exit that holds no card no longer does,
    so that stopping an obsolete or extra idle instance frees its room in the same cycle (agents T§6.2 step 3)."""
    return [view for view in _in_phase(ctx, phase, harness) if not (view.stop_requested and not view.holds)]


def _paused(types: Sequence[AgentType], ctx: Context) -> str:
    """The reason when the harness of every type is paused: the one whose pause ends first, one without an end last."""
    def end(agent_type: AgentType) -> tuple[bool, float]:
        until = ctx.paused[agent_type.harness]
        return until is None, until or 0.0
    first = min(types, key=end).harness
    return messages.paused_reason(first, ctx.paused[first])


# What stops a type before its room is considered, in the order in which the reasons of a phase's types are shown
_LOGIN, _CHECK_LIMIT, _CHECK, _COST, _STARTING, _LIMIT = range(6)
_CHECK_PENDING = frozenset({"needed", "timeout", "failed"})  # a check that is not finished: it is made again by itself


@dataclass(frozen=True)
class Obstacle:
    """The first thing that stops a type, with its waiting reason; ``check`` is the status of its model check when that
    is what stops it."""
    kind: int
    text: str
    check: str = ""


def _stalled(agent_type: AgentType, ctx: Context) -> Optional[InstanceView]:
    """The instance whose usage limit stops the type: a free type (harness-usage F§4) only by a free type's."""
    return _limited(ctx, agent_type.harness,
                    (lambda view: ctx.free(view.type)) if ctx.free(agent_type.name) else None)


def _check_limited(agent_type: AgentType, ctx: Context) -> bool:
    """Whether a model-check usage limit stops this type (limit-implementer-label T§1): a free type only when a free
    type of its harness met it."""
    harness = agent_type.harness
    return harness in ctx.check_limits and (not ctx.free(agent_type.name) or
                                            any(ctx.free(name) for name in ctx.limit_types.get(harness, [])))


def _obstacle(phase: str, agent_type: AgentType, ctx: Context) -> Optional[Obstacle]:
    """Rule 2 of agents T§6.3 for one type, before the room. A free type (harness-usage F§4) is stopped by a usage limit
    only when a free type of its harness met it."""
    harness = agent_type.harness
    if harness in ctx.logged_out:
        return Obstacle(_LOGIN, LOGGED_OUT)
    if _check_limited(agent_type, ctx):
        return Obstacle(_CHECK_LIMIT, ctx.check_limits[harness])  # claude-model-checks T§2: it paused the new work
    status = ctx.check(agent_type)
    if status != "ok":
        return Obstacle(_CHECK, NOT_VERIFIED, status)
    if ctx.cost_refused(phase, agent_type):
        return Obstacle(_COST, NO_LONGER_FREE)
    if any(view.not_starting and view.type == agent_type.name for view in _in_phase(ctx, phase, harness)):
        # assignment fallback T§4, before `working`: it may hold its kept card
        return Obstacle(_STARTING, NOT_STARTING.format(type=agent_type.name))
    blocker = _stalled(agent_type, ctx)
    if blocker is not None:
        return Obstacle(_LIMIT, f"{harness} usage limit ({blocker.name})")
    return None


def _held(agent_type: AgentType, ctx: Context) -> bool:
    """Whether the reserve of its harness keeps new cards from the type (usage-reserve T§5)."""
    return agent_type.harness in ctx.reserved and not ctx.free(agent_type.name)


def _reserved(held: Sequence[AgentType], ctx: Context) -> str:
    """The reason of the ``held`` types: the one whose reserve ends first, one without a known end last."""
    def end(agent_type: AgentType) -> tuple[bool, float]:
        until = ctx.reserved[agent_type.harness].until
        return until is None, until or 0.0
    first = min(held, key=end).harness
    found = ctx.reserved[first]
    return f"{first} {messages.reserved_reason(found.limit, found.until)}"


def _held_types(card: Card, phase: str, ctx: Context) -> list[AgentType]:
    """The allowed types that only a reserve, and maybe the lack of room, keeps from ``card``."""
    allowed = _allowed(card, phase, ctx)
    return [] if isinstance(allowed, str) else [
        agent_type for agent_type in allowed if agent_type.harness not in ctx.paused and _held(agent_type, ctx)
        and _obstacle(phase, agent_type, ctx) is None]


def reserve_wait(card: Card, phase: str, ctx: Context, reason: str) -> dict[str, reserve.Reserve]:
    """Usage-reserve T§9: the reserved harnesses to name in the comment on ``card``, which waits for ``reason``. None
    when it waits for something else, or when another type may still take it: one that is only busy, or whose model
    check is not finished."""
    held = _held_types(card, phase, ctx)
    allowed = _allowed(card, phase, ctx)
    if not held or isinstance(allowed, str) or reason != _reserved(held, ctx):
        return {}
    for agent_type in allowed:
        if agent_type.harness in ctx.paused or _held(agent_type, ctx):
            continue
        obstacle = _obstacle(phase, agent_type, ctx)
        if obstacle is None:
            if not _known_used_up(agent_type, ctx):
                return {}
        elif obstacle.check in _CHECK_PENDING and _stalled(agent_type, ctx) is None:
            return {}
    return {agent_type.harness: ctx.reserved[agent_type.harness] for agent_type in held}


def _known_used_up(agent_type: AgentType, ctx: Context) -> bool:
    known = ctx.usage.allowances.get(agent_type.harness)
    return not ctx.free(agent_type.name) and known is not None and known.used_up()


def _takers(card: Card, phase: str, ctx: Context,
            ignored: frozenset[str] = frozenset()) -> Union[list[AgentType], str]:
    """Rules 1 to 3 of agents T§6.3: the types that can take ``card`` and have room for it, or the reason none does.
    The types of a harness paused on the `Global Commands` card are left out right after rule 1 (global-pause T§5),
    those held by a usage reserve after the obstacles and before the room (usage-reserve T§5). A question card skips
    only the `one-working` condition: the other checks made here still come before the room, and ``choose_type`` checks
    the usage allowances after it (question-slots T§1). With
    ``forcestart.SLOTS`` in ``ignored`` (force-start T§2) neither a `working` instance nor the maximum counts, with
    ``forcestart.RESERVE`` no reserve holds a type."""
    allowed = _allowed(card, phase, ctx)
    if isinstance(allowed, str):
        return allowed
    working = [agent_type for agent_type in allowed if agent_type.harness not in ctx.paused]
    if not working:
        return _paused(allowed, ctx)
    allowed = working  # global-pause T§5: as if a paused harness did not serve the phase
    beside_working = forcestart.SLOTS in ignored or _question(card, phase, ctx)
    takers: list[AgentType] = []
    held: list[AgentType] = []
    obstacles: list[Obstacle] = []
    for agent_type in allowed:
        obstacle = _obstacle(phase, agent_type, ctx)
        if obstacle is not None:
            obstacles.append(obstacle)
        elif forcestart.RESERVE not in ignored and _held(agent_type, ctx):
            held.append(agent_type)
        elif beside_working or not any(
                view.working() for view in _in_phase(ctx, phase, agent_type.harness)):
            takers.append(agent_type)
    roomy = takers if forcestart.SLOTS in ignored else [
        agent_type for agent_type in takers if idle_instance(ctx, phase, agent_type) is not None
        or len(_counted(ctx, phase, agent_type.harness)) < ctx.maxima.get((phase, agent_type.harness), 1)]
    if roomy:
        return roomy
    if held:
        return _reserved(held, ctx)
    if takers:
        return MAX_REACHED
    if obstacles:
        first = min(obstacles, key=lambda obstacle: obstacle.kind)
        return UNAVAILABLE if first.kind == _STARTING and workflow.agent_items(card, phase) else first.text
    return UNAVAILABLE if workflow.agent_items(card, phase) else BUSY.format(type=allowed[0].name)


def roomy_types(card: Card, phase: str, ctx: Context, ignored: frozenset[str] = frozenset()) -> list[AgentType]:
    """The types that can take ``card`` in ``phase`` and have room for it, before the usage allowances; ``ignored``
    are the limits of force-start T§2."""
    found = _takers(card, phase, ctx, ignored)
    return [] if isinstance(found, str) else found


def stale_for(card: Card, phase: str, ctx: Context, ignored: frozenset[str] = frozenset()) -> set[str]:
    """The harnesses to read before ``card`` is given to a paid type (harness-usage T§6)."""
    return {agent_type.harness for agent_type in roomy_types(card, phase, ctx, ignored)
            if not ctx.free(agent_type.name)} & ctx.usage.stale


def _independence(card: Card, phase: str, ctx: Context) -> Callable[[AgentType], tuple[int, int]]:
    """devin-harness T§7: in review, whether a type's model has the maker of the implementer label's type, then whether
    it has its harness; lower is more independent. Equal for every type in the other phases."""
    implementer = label_types(card, ctx) if phase == "review" else []
    # an implementer label whose type is no longer offered contributes its harness only (devin-harness T§7,
    # phase-labels T§3): only a candidate's harness matters to the comparison
    harnesses = [agent_type.harness for agent_type in ctx.phase_types.get(phase, [])]
    label_harness = implementer[0].harness if implementer else next(
        (_harness_of(labels.implementer_label_type(name) or "") for name in ctx.label_names(card)
         if labels.is_agent_label(name, harnesses, "impl")), None) if phase == "review" else None
    label_maker = ctx.maker(implementer[0]) if implementer else None

    def independence(agent_type: AgentType) -> tuple[int, int]:
        return (int(label_maker is not None and label_maker == ctx.maker(agent_type)),
                int(label_harness == agent_type.harness))
    return independence


def prefer(types: Sequence[AgentType], ctx: Context, independence: Callable[[AgentType], tuple[int, int]],
           balance: Callable[[AgentType], tuple[int, int]]) -> AgentType:
    """The seven steps of harness-usage F§4 as successive filters over ``types``, none of the paid ones used up:
    nearly finished week, independent review, free, known allowance, most left, first to reset, ``balance``."""
    usage = ctx.usage
    types = [t for t in types if ctx.free(t.name) or t.harness not in usage.allowances
             or usage.allowances[t.harness].week_left >= NEARLY_FINISHED_WEEK] or list(types)
    best_independence = min(map(independence, types))
    types = [t for t in types if independence(t) == best_independence]
    free = [t for t in types if ctx.free(t.name)]
    if free:
        return min(free, key=balance)
    known = [t for t in types if t.harness in usage.allowances]
    if not known:
        return min(types, key=balance)
    found = {t.harness: usage.allowances[t.harness] for t in known}
    weekly = any(a.short_reset is not None and 0 < a.short_reset - usage.now <= RESET_SOON_SECONDS
                 for a in found.values())
    windows = {harness: (a.week_left, a.week_reset) if weekly else (a.short_left, a.short_reset)
               for harness, a in found.items()}
    best = max(left for left, _ in windows.values())
    similar = [t for t in known if best - windows[t.harness][0] < SIMILAR_LEFT]

    def reset_order(agent_type: AgentType) -> tuple[bool, float]:
        reset = windows[agent_type.harness][1]
        return reset is None, reset or 0.0
    first = min(map(reset_order, similar))
    return min((t for t in similar if reset_order(t) == first), key=balance)


def _used_up(types: Sequence[AgentType], ctx: Context) -> str:
    """The reason when every type's allowance is used up: the one whose harness is back first."""
    def back(agent_type: AgentType) -> tuple[bool, float]:
        reset = ctx.usage.allowances[agent_type.harness].back_at()
        return reset is None, reset or 0.0
    first = min(types, key=back)
    unknown, reset = back(first)
    return f"{first.harness} {messages.used_up_reason(None if unknown else reset)}"


def choose_type(card: Card, phase: str, ctx: Context,
                ignored: frozenset[str] = frozenset()) -> Union[AgentType, str]:
    """The type that takes ``card`` in ``phase`` (agents T§6.3, harness-usage T§6), or the reason none does: rule 1
    (allowed, without the paused harnesses), rule 2 (can take: no `working` instance of its harness in the phase unless the card is a question, none `limited`, none of the type not
    starting, harness logged in and not paused by a model check's usage limit, check `ok`; a free type is stopped only
    by a usage limit of a free type; a type held by a usage reserve cannot take), rule 3 (room: an idle unblocked instance of the type, or fewer instances of its
    harness in the phase than its maximum). Then a free type that no paid one beats as a reviewer takes the card at
    once; else the card waits while a paid type's harness is stale, used-up harnesses are left out and ``prefer``
    decides, with the fewest instances in the phase and then the order of `up` last. ``ignored`` leaves out the limits
    a `Force start` tick ignores (force-start T§2)."""
    roomy = _takers(card, phase, ctx, ignored)
    if isinstance(roomy, str):
        return roomy
    independence = _independence(card, phase, ctx)
    order = [agent_type.name for agent_type in ctx.phase_types.get(phase, [])]

    def balance(agent_type: AgentType) -> tuple[int, int]:
        return len(_in_phase(ctx, phase, agent_type.harness)), order.index(agent_type.name)
    free = [agent_type for agent_type in roomy if ctx.free(agent_type.name)]
    paid = [agent_type for agent_type in roomy if not ctx.free(agent_type.name)]
    if free:
        first = min(free, key=lambda agent_type: (independence(agent_type), balance(agent_type)))
        if not any(independence(agent_type) < independence(first) for agent_type in paid):
            return first
    if any(agent_type.harness in ctx.usage.stale for agent_type in paid):
        return READING_USAGE
    exhausted = [agent_type for agent_type in paid if _known_used_up(agent_type, ctx)]
    left = [agent_type for agent_type in roomy if agent_type not in exhausted]
    if not left:
        held = [] if forcestart.RESERVE in ignored else _held_types(card, phase, ctx)
        return _reserved(held, ctx) if held else _used_up(exhausted, ctx)
    return prefer(left, ctx, independence, balance)


INSPECTOR_GATED = "Inspector fix card not complete yet"


class Decision(NamedTuple):
    """What ``decide`` found (force-start T§2)."""
    result: Union[AgentType, str]  # the type that takes the card, or the reason it waits
    eligible: bool  # false when the reason comes from before the types are looked at
    ignored: frozenset[str]  # the limits ignored by the pass that gave ``result``; empty for the regular pass


def decide(card: Card, phase: str, ctx: Context) -> Decision:
    """Eligibility (workflow T§5.4 rules 1–10), then the type rules (rule 11): the type that takes the card, or the
    reason it waits. A card with a ticked `Force start` that the regular pass gives to nobody is chosen for again
    without the limits the phase's tick ignores (force-start T§2)."""
    if inspector_publish.gated(ctx.project, card):  # a fix card whose publication is not complete (inspector T§3)
        return Decision(INSPECTOR_GATED, False, frozenset())
    reason = workflow.eligibility(card, ctx.records.get(card.id), phase, ctx.snapshot, ctx)
    if reason != workflow.ELIGIBLE:
        return Decision(reason, False, frozenset())
    chosen = choose_type(card, phase, ctx)
    ignored = forcestart.IGNORED.get(phase, frozenset())
    if not isinstance(chosen, str) or chosen == READING_USAGE or not ignored or not forcestart.ticked(card):
        return Decision(chosen, True, frozenset())
    return Decision(choose_type(card, phase, ctx, ignored), True, ignored)


ALL_IGNORED: frozenset[str] = frozenset({forcestart.SLOTS, forcestart.RESERVE})


def _could_take_ignoring(card: Card, phase: str, ctx: Context, decision: Decision,
                         ignored: frozenset[str]) -> bool:
    """Whether some type could take ``card`` without ``ignored`` and is free or not used up (an unknown allowance
    counts as available)."""
    if not (decision.eligible and isinstance(decision.result, str) and decision.result != READING_USAGE and ignored):
        return False
    for agent_type in roomy_types(card, phase, ctx, ignored):
        allowance = ctx.usage.allowances.get(agent_type.harness)
        if ctx.free(agent_type.name) or allowance is None or not allowance.used_up():
            return True
    return False


def offered(card: Card, phase: str, ctx: Context, decision: Decision) -> bool:
    """Whether only a limit a tick ignores keeps the card waiting, so that it is offered `Force start` (force-start
    T§3): some type could take it without those limits and is free or not used up (an unknown allowance counts as
    available)."""
    return _could_take_ignoring(card, phase, ctx, decision, forcestart.IGNORED.get(phase, frozenset()))


def waiting_for_turn(card: Card, phase: str, ctx: Context, decision: Decision) -> bool:
    """Whether ``card`` waits for its turn and qualifies for the `🚦 ` waiting prefix (waiting-prefix T§3)."""
    if decision.result == workflow.DEPENDENCY:
        return True
    if phase == "impl" and card.id in ctx.overlaps and decision.result == workflow.OVERLAPS.format(
            short=ctx.overlaps[card.id].short_link):
        return True
    return _could_take_ignoring(card, phase, ctx, decision, ALL_IGNORED)


# ---------------------------------------------------------------------- the facts of a cycle

def _wall(value: Any) -> Optional[float]:
    """A time recorded as epoch seconds or as an ISO date."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        return (parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)).timestamp()
    return None


def not_starting(state: instancestate.InstanceState, threshold: int) -> bool:
    """The instance's agent failed to start ``threshold`` times in a row (assignment fallback T§3), alive, restarting
    or given up."""
    count = (state.start_failures or {}).get("count")
    return isinstance(count, int) and count >= threshold


def _instance_names(project: Project) -> list[str]:
    names = []
    for ref in sorted(project.refs.list_raw(INSTANCE_PREFIX)):
        name = ref[len(INSTANCE_PREFIX):]
        if instances.NAME_RE.match(name):
            names.append(name)
    return names


def _state(project: Project, name: str) -> instancestate.InstanceState:
    try:
        return instancestate.load_state(project.paths, name)
    except ValueError:
        return instancestate.InstanceState()


def not_starting_instances(project: Project, records: Mapping[str, cards.Record]) -> frozenset[str]:
    """The instances (their ref exists) that hold no record and whose agent is not starting: recovery restarts them,
    since no record does (assignment fallback T§4)."""
    threshold = project.settings.get("start_failure_threshold")
    holders = {record.holder for record in records.values() if record.holder}
    return frozenset(name for name in _instance_names(project)
                     if name not in holders and not_starting(_state(project, name), threshold))


def _short_test_wait(project: Project, name: str, phase: str, state: instancestate.InstanceState) -> bool:
    """Suite warden T§7: whether an instance waiting for a full test run still counts as working."""
    from kankan import suitewarden
    if phase == "integration" or state.task is None:
        return True
    found = suitewarden.latest(project.paths, name, str(state.task.get("id")))
    end = suitewarden.times(found[1])["end_seconds"] if found is not None else None
    return end is None or end < project.settings.get("suite_short_wait_minutes") * 60


def instance_views(project: Project, records: Mapping[str, cards.Record], *,
                   restarted: frozenset[str] = frozenset()) -> list[InstanceView]:
    """Every instance of this project (its ref) with its liveness, state and process record, and the records naming
    it (agents T§4, §6.3)."""
    views = []
    blocked_after = project.settings.get("screen_blocked_minutes") * 60
    threshold = project.settings.get("start_failure_threshold")
    now = time.time()
    retiring = normalization_reset.retiring_instances(project.refs)
    for ref, (oid, _kind, _body) in sorted(project.refs.list_raw(INSTANCE_PREFIX).items()):
        name = ref[len(INSTANCE_PREFIX):]
        try:
            phase, harness, _ = instances.parse_name(name)
            value = project.refs.read_blob(oid)
        except KankanError:
            continue
        state = _state(project, name)
        proc = instances.read_proc(project, name) or {}
        blocked = state.screen_blocked or {}
        paused = not_starting(state, threshold)
        since = _wall(blocked.get("since"))
        holds = [card_id for card_id, record in records.items() if record.holder == name]
        views.append(InstanceView(
            name=name, phase=phase, harness=harness, type=str(value.meta.get("type") or ""),
            liveness=instances.liveness(project, name), state=state.state, launcher_state=state.launcher_state,
            gave_up=bool(proc.get("gave_up")),
            blocked=(since is not None and now - since >= blocked_after) or state.worktree_blocked is not None
            or paused, not_starting=paused,
            stop_requested=state.stop_requested or name in retiring, hint=state.assignment_hint is not None, holds=holds,
            assigned=any(records[card_id].held == "assigned" for card_id in holds), restarted=name in restarted,
            short_test_wait=state.state == "waitingtests" and _short_test_wait(project, name, phase, state),
            ref_oid=oid, idle_since=_wall((state.notes or {}).get("idle_since"))))
    return views


def maxima(project: Project) -> dict[tuple[str, str], int]:
    """(phase, harness) -> the maximum `up` saved for the harness's type (agents T§7.1; default 1), ``DEFAULT_MAX`` for
    a harness enabled only on the phase's card (harness-enable T§5)."""
    agents = project.cfg.agents
    result = {(phase, harness): boardsettings.DEFAULT_MAX for phase in instances.PHASES
              for harness in boardsettings.serving(project, phase)}
    phases = agents.get("phases") if isinstance(agents, Mapping) else None
    for phase, entries in (phases.items() if isinstance(phases, Mapping) else []):
        for entry in entries if isinstance(entries, list) else []:
            name = entry.get("type") if isinstance(entry, Mapping) else None
            if isinstance(name, str) and "-" in name:
                maximum = entry.get("max", 1)
                result[(phase, _harness_of(name))] = maximum if isinstance(maximum, int) and maximum >= 1 else 1
    return result


def _label_branch(project: Project, snapshot: Snapshot) -> Callable[[Card, Optional[cards.Record]], Optional[str]]:
    """The integration branch lookup of ``workflow.overlaps``, with label names resolved through ``snapshot``."""
    def label_branch(card: Card, record: Optional[cards.Record]) -> Optional[str]:
        names = [snapshot.labels[label].name for label in card.label_ids if label in snapshot.labels]
        return ibranches.label_branch(names, record, default=project.cfg.integration_branch,
                                      user=project.cfg.user_branch, store=project.refs)[0]
    return label_branch


def context(project: Project, snapshot: Snapshot, raw: Optional[Mapping[str, Union[RefValue, KankanError]]] = None,
            *, restarted: frozenset[str] = frozenset()) -> Context:
    """The facts of one cycle, from ``snapshot`` and the records (``raw``, as ``cards.parse_records`` gives them;
    read now when None): every input of ``eligibility`` and ``choose_type``."""
    records, oids = workflow.parse_records(cards.parse_records(project) if raw is None else raw)
    adapters = boardsettings.adapters_for(project)
    harnesses = sorted(adapters)
    offered = [agent_type.name for harness in harnesses for agent_type in offered_types(adapters[harness])]
    wait = max_age(turbo.poll_interval(project, "wait_poll_seconds"))
    members = notify.input_members(project, max_age(turbo.poll_interval(project, "poll_seconds")))

    def label_type(name: str) -> Optional[AgentType]:
        text = labels.implementer_label_type(name)
        if text is None or _harness_of(text) not in adapters:
            return None
        try:
            return parse_type(text, adapters)
        except KankanError:
            return None

    def free(name: str) -> bool:
        if _harness_of(name) not in adapters:
            return False
        try:
            return model_catalog.is_free(adapters, parse_type(name, adapters))
        except KankanError:
            return False

    limit_blocks = boardsettings.limit_blocks(project)
    allowances = usage.view(project)

    return Context(
        project=project, snapshot=snapshot, records=records, oids=oids, members=members, harnesses=harnesses,
        offered=offered, named=[h for h, a in adapters.items() if named_catalog(a)], control_cards=controlcards.card_ids(project.paths),
        overlaps=workflow.overlaps(project, snapshot, records, _label_branch(project, snapshot)),
        comments=lambda card_id: notify.answers(project, project.board.thread(card_id, wait), wait),
        phase_types={phase: boardsettings.phase_types(project, phase) for phase in instances.PHASES},
        unserved=[phase for phase in instances.PHASES if not boardsettings.serving(project, phase)],
        maxima=maxima(project), instances=instance_views(project, records, restarted=restarted),
        logged_out=login.harnesses_out(project.paths), check=lambda agent_type: boardsettings.check_status(project, agent_type),
        check_limits={harness: boardsettings.limit_text(episode, harness) for harness, episode in limit_blocks.items()},
        free=free,
        limit_types={harness: list(episode.get("contributors", [])) for harness, episode in limit_blocks.items()},
        label_type=label_type, maker=lambda agent_type: _maker(adapters, agent_type), usage=allowances,
        paused=globalcommands.paused(project),
        reserved={harness: found for harness, found in reserve.in_force(project, allowances).items() if found.holds},
        cost_refused=lambda phase, agent_type: boardsettings.cost_refused(project, phase, agent_type))


# ---------------------------------------------------------------------- assignment (agents T§6.4)

@dataclass(frozen=True)
class Assignment:
    card: str
    instance: str
    type: AgentType
    assignment: str
    new: bool  # a new instance (to start), else an idle one (to hint)
    record_oid: str


SEQUENCE = "sequence.json"


def next_claim(project: Project, records: Mapping[str, cards.Record]) -> int:
    """The next claim order (workflow T§12.1), the caller holding the project lock: ``sequence.json`` ``next`` (never
    below an order a record holds), written ``n+1`` before the assignment's transaction, so a crash burns a number but
    never gives one twice."""
    path = project.paths.kankan_dir / SEQUENCE
    try:
        data = read_json(path, {})
    except ValueError:
        data = {}
    stored = data.get("next") if isinstance(data, dict) else None
    number = stored if isinstance(stored, int) and stored >= 1 else 1
    number = max([number] + [record.claim_order + 1 for record in records.values() if record.claim_order is not None])
    atomic_write_json(path, {"next": number + 1})
    return number


def _fresh_context(project: Project, ctx: Context, fresh: Card,
                   deps_of: Optional[Mapping[str, deps.DepStatus]] = None) -> Context:
    """The cycle's context with the live card, the records, overlaps and instances read again (agents T§6.4 step 1);
    Trello-derived facts (members, comments, the dependency results of other cards) are the cycle's, and
    ``deps_of`` gives the dependency results computed outside the project lock for the card in question. Nothing here
    reads Trello: under the project lock only the live read of the card itself is made (workflow T§3.4)."""
    snapshot = replace(ctx.snapshot, cards={**ctx.snapshot.cards, fresh.id: fresh})
    records, oids = workflow.parse_records(cards.parse_records(project))
    fresh_ctx = replace(ctx, snapshot=snapshot, records=records, oids=oids,
                        overlaps=workflow.overlaps(project, snapshot, records, _label_branch(project, snapshot)),
                        instances=instance_views(project, records, restarted=frozenset(
                            view.name for view in ctx.instances if view.restarted)),
                        _deps={**ctx._deps, **dict(deps_of or {})}, _branches=None)
    fresh_ctx._dep_evaluator = ctx._dep_evaluator
    return fresh_ctx


def _usage_entries(card: Card, phase: str, ctx: Context,
                   ignored: frozenset[str] = frozenset()) -> dict[str, dict[str, Any]]:
    """The ``usage`` of the ``assigned`` event (harness-usage T§6): per type with room, whether it is free and what
    its harness has left, null when unknown."""
    entries: dict[str, dict[str, Any]] = {}
    for agent_type in roomy_types(card, phase, ctx, ignored):
        known = ctx.usage.allowances.get(agent_type.harness)
        entries[agent_type.name] = {"free": ctx.free(agent_type.name), **{
            name: getattr(known, name) if known is not None else None
            for name in ("short_left", "short_reset", "week_left", "week_reset")}}
    return entries


def assign(project: Project, card: Card, phase: str, agent_type: AgentType, actor: cards.DispatcherActor,
           ctx: Context) -> Optional[Assignment]:
    """Assign ``card`` to an instance of ``agent_type`` (agents T§6.4 steps 1–3): under the project lock, from a live
    read of the card and a fresh read of records and instance refs, recheck the eligibility and the choice (anything
    changed: None, the card is skipped this cycle); pick the lowest idle instance of the type in the phase, or a new
    name; then one ref transaction verifying the dispatcher's lease, verifying the idle instance's ref or creating the
    new one (``session: null``), and creating or updating the record (``held=assigned``, ``claim_order`` for an
    unstarted task card in `Implementation`). A failed transaction is ``already_claimed``: None. Step 4 (the hint or
    the start) is the caller's, outside the lock.

    The card's dependencies are read before the lock (a live read of the card, then of its linked cards not in the
    snapshot); under the lock the card is read live again and, the input of that decision (effective links, phase,
    `HOLD`, kind, stage, holder) changed meanwhile, it is skipped."""
    pre = project.board.card(card.id, LIVE)
    if pre is None or pre.closed or pre.list_id != card.list_id:
        return None
    decided = ctx.dependency_input(pre, ctx.records.get(card.id))
    status = ctx.dependency(pre, refresh=True) if phase == "impl" else deps.DepStatus()
    with project_lock(project.paths):
        fresh = project.board.card(card.id, LIVE)
        if fresh is None or fresh.closed or fresh.list_id != card.list_id:
            return None
        if normalization_reset.gated(project.refs, card.id):
            return None
        fresh_ctx = _fresh_context(project, ctx, fresh, {card.id: status})
        record = fresh_ctx.records.get(card.id)
        if fresh_ctx.dependency_input(fresh, record) != decided:
            return None  # its links, phase, HOLD or state changed since the dependencies were read (T§2)
        if record is not None and (record.stage != phase or record.target_list is not None):
            return None
        decision = decide(fresh, phase, fresh_ctx)
        chosen = decision.result
        if isinstance(chosen, str) or chosen.name != agent_type.name:
            project.log("assignment_skipped", card=card.id, phase=phase, reason=chosen if isinstance(chosen, str)
                        else chosen.name)
            return None
        view = idle_instance(fresh_ctx, phase, agent_type)
        name = view.name if view is not None else instances.next_name(project.refs, phase, agent_type.harness)
        assignment = secrets.token_hex(8)
        previous = normalization_reset.previous_branch(project.refs, fresh.id)
        base = record or cards.Record(card=fresh.id, short=fresh.short, stage=phase,
                                      kind=fresh_ctx.kind(fresh, None), **previous)
        changes: dict[str, Any] = {"holder": name, "holder_type": agent_type.name, "assignment": assignment,
                                   "held": "assigned", "session": None, "cause": None}
        if phase == "impl" and base.kind == "task" and base.claim_order is None:
            changes.update(claim_order=next_claim(project, fresh_ctx.records), claim_assignment=assignment)
        new = base.evolve(**changes)
        oid = project.refs.write_blob(new.to_dict())
        allowances = _usage_entries(fresh, phase, fresh_ctx, decision.ignored)  # before the record makes the instance busy
        ops: list[Op] = [Verify(dispatcher_ref(), actor.ref_oid)]
        if view is not None:
            ops.append(Verify(instance_ref(name), view.ref_oid))
        else:
            instancestate.reset_state(project.paths, name)  # a name reused: nothing of an earlier instance applies
            ops.append(Create(instance_ref(name), project.refs.write_blob(instances.new_blob(name, agent_type.name))))
        expect = fresh_ctx.oids.get(card.id)
        ops.append(Update(card_ref(card.id), oid, expect) if expect else Create(card_ref(card.id), oid))
        if not project.refs.transaction(ops):
            project.log("assignment_failed", card=card.id, instance=name, status="already_claimed")
            return None
        project.log("assigned", card=card.id, instance=name, type=agent_type.name, assignment=assignment,
                    new=view is None, claim_order=new.claim_order, usage=allowances, forced=bool(decision.ignored))
        faults.point("v2_dispatch_after_assign_tx")
        return Assignment(card.id, name, agent_type, assignment, view is None, oid)


def release_unsent(project: Project, actor: cards.Actor, card_id: str, assignment: str, *,
                   start_failure_since: Optional[str] = None) -> bool:
    """Cancel an unactivated assignment (agents T§6.4: the activation found the card no longer eligible): the
    record's holder fields cleared, and its ``claim_order`` too when this assignment gave it (workflow T§12.1). The
    transaction verifies the actor's lease. A fallback also verifies the qualifying failure episode under the
    instance state lock, held through the transaction."""
    ref = card_ref(card_id)
    with ExitStack() as locks:
        locks.enter_context(project_lock(project.paths))
        value = project.refs.read(ref)
        if value is None:
            return False
        record = cards.Record.from_blob(value.meta)
        if record.assignment != assignment or record.held != "assigned":
            return False
        if start_failure_since is not None:
            if not record.holder:
                return False
            locks.enter_context(instancestate.state_lock(project.paths, record.holder))
            state = _state(project, record.holder)
            if (state.start_failures or {}).get("since") != start_failure_since or not not_starting(
                    state, project.settings.get("start_failure_threshold")):
                return False
        changes: dict[str, Any] = {"holder": None, "assignment": None, "held": None, "session": None,
                                   "holder_type": None}
        if record.claim_assignment == assignment:
            changes.update(claim_order=None, claim_assignment=None)
        oid = project.refs.write_blob(record.evolve(**changes).to_dict())
        lease = cards._verify(actor)
        if not project.refs.transaction([*lease, Update(ref, oid, value.oid)]):
            return False
        project.log("release_unsent", card=card_id, assignment=assignment, holder=record.holder)
        return True


def hint(project: Project, assigned: Assignment) -> None:
    """Step 4 for an idle instance: the assignment hint in its state (agents T§6.4), which its launcher reads."""
    def put(state: instancestate.InstanceState) -> None:
        state.assignment_hint = {"card": assigned.card, "record": assigned.record_oid,
                                 "assignment": assigned.assignment}
    instancestate.update_state(project.paths, assigned.instance, put)


# ---------------------------------------------------------------------- starting an instance (agents T§6.5)

Starter = Callable[["Project", str], bool]


def session_running(project: Project, name: str, tmux: Tmux) -> bool:
    """Whether a tmux session of this clone runs the instance: its own session or a hidden starting one."""
    settings = project.settings
    wanted = tmux_names.session_name(settings, project.paths.project, name)
    starting = wanted.replace(settings.get("session_prefix"), tmux_names.hidden_prefix(
        settings.get("session_prefix")), 1) + "-starting-"
    return any(session == wanted or session.startswith(starting)
               for session in tmux_names.project_sessions(tmux, str(project.paths.repo)))


def start_instance(project: Project, name: str, tmux: Optional[Tmux] = None) -> bool:
    """Start the instance ``name`` unless a session of this clone runs it (agents T§6.5): outside the project lock,
    under ``instance-start-<instance>.lock``, a hidden starting session in the clone directory running
    ``kankan supervisor --instance=<instance>`` with the agents' ``PATH``, marked with ``@kankan_repo``. True when a
    session was created."""
    tmux = tmux or Tmux()
    repo = str(project.paths.repo)
    settings = project.settings
    with file_lock(project.paths.kankan_dir / f"instance-start-{name}.lock", timeout=30, what="instance start lock"):
        if session_running(project, name, tmux):
            return False
        session = tmux_names.session_name(settings, project.paths.project, name, starting=True)
        tmux.new_session(session, repo, build.command("supervisor", f"--instance={name}"),
                         env={"PATH": instances.agent_path(project.paths)})
        tmux.set_option(session, tmux_names.REPO_OPTION, repo)
    project.log("instance_started", instance=name, session=session)
    return True


def recover(project: Project, records: Mapping[str, cards.Record], start: Starter,
            cardless: frozenset[str] = frozenset()) -> frozenset[str]:
    """Step 2 of the cycle (agents T§6.2): every instance holding a record that is `dead` or `free` is restarted (same
    name, same worktree), unless its supervisor gave up (it stays stopped with its card until `up` or `start` clears
    `gave_up`); an `unavailable` one is reported. The ``cardless`` instances (not starting, assignment fallback T§4)
    are restarted the same way. Returns the instances restarted."""
    restarted = set()
    for name in sorted({record.holder for record in records.values() if record.holder} | cardless):
        if not instances.NAME_RE.match(name) or project.refs.read(instance_ref(name)) is None:
            project.log("holder_unknown", instance=name)
            continue
        state = instances.liveness(project, name)
        if state == "unavailable":
            project.log("instance_unavailable_reported", instance=name)
        elif state in ("dead", "free") and not (instances.read_proc(project, name) or {}).get("gave_up"):
            start(project, name)
            restarted.add(name)
    return frozenset(restarted)


# ---------------------------------------------------------------------- dispatch (agents T§6.2 step 4)

@dataclass(frozen=True)
class GatedWait:
    """An open unheld task card at a dependency gate as the dispatch walk saw it (dependency-waits T§2): its phase,
    its effective waiting reason (empty when eligible), the evaluation and the decision input of the observation."""
    card: str
    phase: str
    reason: str
    status: deps.DepStatus
    key: tuple[object, ...]


@dataclass
class DependencyWatch:
    """What one dispatch walk observed about dependency waits. ``gated`` are the cards still waiting; ``clear`` the
    cards observed with every dependency satisfied or definitely out of the gate (their journal retires). A held card
    or one not walked is in neither: a transient read, a held card or a failed pass never clears a journal."""
    gated: dict[str, GatedWait] = field(default_factory=dict)
    clear: dict[str, Optional[tuple[object, ...]]] = field(default_factory=dict)

    def observe(self, ctx: Context, card: Card, phase: str, chosen: Union[str, AgentType]) -> None:
        record = ctx.records.get(card.id)
        if not ctx.dependency_gate(card, record):
            self.clear[card.id] = None
            return
        if record is not None and record.held:
            return
        status = ctx.dependency(card)
        if status.ok:
            self.clear[card.id] = ctx.dependency_input(card, record)
            return
        self.gated[card.id] = GatedWait(card.id, phase, chosen if isinstance(chosen, str) else "", status,
                                        ctx.dependency_input(card, record))


@dataclass(frozen=True)
class ReserveWait:
    """A card that waits only because of usage reserves (usage-reserve T§9), with the harnesses that hold it."""
    phase: str
    held: dict[str, reserve.Reserve]


def dispatch(project: Project, actor: cards.DispatcherActor, ctx: Context, start: Starter,
             watch: Optional[DependencyWatch] = None, force: Optional[forcestart.Watch] = None,
             reserve_waits: Optional[dict[str, ReserveWait]] = None,
             waiting: Optional[waitingprefix.Watch] = None
             ) -> tuple[list[Assignment], dict[str, str], dict[str, overlap.Wait]]:
    """Per phase, independently, in the order analysis, impl, review, integration: walk the phase list from the top
    (Trello ``pos``); an eligible card gets a type and an assignment, a card that cannot be taken records its reason
    and the walk goes on. The records and instances are read again after each assignment, so the next card sees the
    capacity and the claim order it took. A card that waits for the usage of a harness has its reading started at once
    (harness-usage T§6). Returns the assignments, reasons and reported overlap waits; ``watch`` collects the
    dependency observations of the walk, ``force`` those of the `Force start` offer (force-start T§3),
    ``reserve_waits`` the cards to comment because of a usage reserve, and ``waiting`` those of the `🚦 ` waiting
    prefix (waiting-prefix T§3)."""
    done: list[Assignment] = []
    reasons: dict[str, str] = {}
    waits: dict[str, overlap.Wait] = {}
    for phase in instances.PHASES:
        list_id = project.cfg.lists[phase]
        queue = sorted((card for card in ctx.snapshot.cards.values() if card.list_id == list_id and not card.closed),
                       key=lambda card: card.pos)
        for card in queue:
            decision = decide(card, phase, ctx)
            chosen = decision.result
            if watch is not None:
                watch.observe(ctx, card, phase, chosen)
            record = ctx.records.get(card.id)
            if force is not None and not (record is not None and record.held):
                if offered(card, phase, ctx, decision):
                    force.offers.add(card.id)
                elif isinstance(chosen, str) and chosen != READING_USAGE:
                    force.others.add(card.id)
            if waiting is not None and not (record is not None and record.held):
                if waiting_for_turn(card, phase, ctx, decision):
                    waiting.waiting.add(card.id)
                elif isinstance(chosen, str) and chosen not in (READING_USAGE, workflow.CONTROL_CARD):
                    waiting.others.add(card.id)
            if isinstance(chosen, str):
                if chosen not in (workflow.HELD, workflow.NOT_QUEUED, workflow.CONTROL_CARD):
                    reasons[card.id] = chosen
                if reserve_waits is not None and (held := reserve_wait(card, phase, ctx, chosen)):
                    reserve_waits[card.id] = ReserveWait(phase, held)
                if chosen == READING_USAGE:
                    usage.refresh(project, stale_for(card, phase, ctx, decision.ignored))
                wait = ctx.overlaps.get(card.id)
                if phase == "impl" and wait is not None and chosen == workflow.OVERLAPS.format(short=wait.short_link):
                    waits[card.id] = wait
                continue
            try:
                assigned = assign(project, card, phase, chosen, actor, ctx)
            except KankanError as err:
                project.log("assignment_error", card=card.id, status=err.status.value, error=err.message)
                continue
            if assigned is None:
                continue
            done.append(assigned)
            ctx = _fresh_context(project, ctx, card)
            faults.point("v2_dispatch_before_start")
            if assigned.new:
                start(project, assigned.instance)
            else:
                hint(project, assigned)
    return done, reasons, waits


# ---------------------------------------------------------------------- the process (agents T§6.1)

FATAL_EXIT = 3  # a configuration problem: the supervisor does not restart the dispatcher
SINGLETON_TRIES = 10  # a launcher's shared probe of `dispatcher.lock` lasts a moment: retry before giving way
SINGLETON_PAUSE = 0.1


def acquire_singleton(paths: Paths) -> Optional[int]:
    """The flock ``dispatcher.lock`` for the process's life (agents T§6.1), or None when another dispatcher holds it.
    A launcher probing whether a dispatcher runs holds it shared for a moment, so the attempt is repeated for about a
    second before concluding that another dispatcher runs."""
    lock = paths.kankan_dir / "dispatcher.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    for attempt in range(SINGLETON_TRIES):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            if attempt + 1 < SINGLETON_TRIES:
                time.sleep(SINGLETON_PAUSE)
    os.close(fd)
    return None


def occupy_lease(project: Project) -> cards.DispatcherActor:
    """Replace the lease ``refs/agent-dispatcher`` with a new session (agents T§6.1): every transaction of the
    dispatcher verifies it, so an earlier dispatcher's writes are fenced out."""
    pid = os.getpid()
    meta = {"schema": 2, "session": secrets.token_hex(16), "host": socket.gethostname(),
            "boot_id": procutil.boot_id(), "pid": pid, "start": procutil.start_time(pid)}
    with project_lock(project.paths):
        current = project.refs.read(dispatcher_ref())
        oid = project.refs.write_blob(meta)
        op: Op = Update(dispatcher_ref(), oid, current.oid) if current is not None else Create(dispatcher_ref(), oid)
        if not project.refs.transaction([op]):
            raise KankanError(Status.NEEDS_RECONCILIATION, messages.DISPATCHER_LEASE_CHANGED)
    project.log("dispatcher_lease", session=meta["session"])
    return cards.DispatcherActor(oid)


def write_proc(project: Project) -> None:
    """``dispatcher.proc.json``: its processes with their start times and its code identity (agents T§6.1)."""
    data: dict[str, Any] = {"boot_id": procutil.boot_id(), "identity": build.identity()}
    pids = {"dispatcher": os.getpid()}
    supervisor = os.environ.get(instances.SUPERVISOR_ENV, "")
    if supervisor.isdigit():
        pids["supervisor"] = int(supervisor)
    for name, pid in pids.items():
        data[name] = {"pid": pid, "start": procutil.start_time(pid)}
    atomic_write_json(project.paths.kankan_dir / "dispatcher.proc.json", data)


def check_lists(project: Project, snapshot: Snapshot) -> None:
    """Workflow T§4.1: every workflow list exists and is open, ``config_error`` otherwise, except the `kankan` list
    (logged: the last valid settings stay in force) and `Normalization` (normalization pauses)."""
    for key, list_id in project.cfg.lists.items():
        found = snapshot.lists.get(list_id)
        if found is not None and not found.closed:
            continue
        if key in ("kankan", "normalization"):
            project.log("list_unavailable", list=key)
            continue
        raise KankanError(Status.CONFIG_ERROR, messages.DISPATCHER_LIST_UNAVAILABLE.format(
            name=config.LIST_NAMES.get(key, key), list=list_id), {"list": list_id})


def list_open(snapshot: Snapshot, list_id: Optional[str]) -> bool:
    found = snapshot.lists.get(list_id) if list_id else None
    return found is not None and not found.closed


# ---------------------------------------------------------------------- the cycle (agents T§6.2)

@dataclass
class CycleReport:
    cycle: int = 0
    steps: list[str] = field(default_factory=list)  # the steps run, in order
    errors: dict[str, str] = field(default_factory=dict)  # step -> the error that ended it (logged)
    restarted: frozenset[str] = frozenset()
    events: list[cards.Event] = field(default_factory=list)
    assignments: list[Assignment] = field(default_factory=list)
    reasons: dict[str, str] = field(default_factory=dict)
    waits: dict[str, overlap.Wait] = field(default_factory=dict)
    dependency_watch: DependencyWatch = field(default_factory=DependencyWatch)
    force_watch: forcestart.Watch = field(default_factory=forcestart.Watch)
    waiting_watch: waitingprefix.Watch = field(default_factory=waitingprefix.Watch)
    reserve_waits: dict[str, ReserveWait] = field(default_factory=dict)
    started: list[str] = field(default_factory=list)
    normalized: list[tuple[str, str]] = field(default_factory=list)
    unheld: list[tuple[str, str]] = field(default_factory=list)
    control: list[tuple[str, str]] = field(default_factory=list)
    repairs: list[tuple[str, str]] = field(default_factory=list)
    stopped: list[str] = field(default_factory=list)  # idle instances asked to exit
    removed: list[str] = field(default_factory=list)  # instances removed


class Cycle:
    """One dispatch cycle: the facts it read and what it did, passed from step to step."""

    def __init__(self, project: Project, actor: cards.DispatcherActor, start: Starter, tmux: Optional[Tmux]) -> None:
        self.project = project
        self.actor = actor
        self.tmux = tmux
        self.store = dispatcherstate.Store(project.paths)
        self.report = CycleReport()
        self.dispatch_ctx: Optional[Context] = None  # the dispatch step's context (dependency reports)
        self.snapshot: Snapshot = Snapshot(board_id=project.cfg.board_id, desc="")
        self.raw: dict[str, Union[RefValue, KankanError]] = {}
        self.records: dict[str, cards.Record] = {}

        def started(project: Project, name: str) -> bool:
            created = start(project, name)
            self.report.started.append(name)
            return created
        self.start: Starter = started

    def refresh(self, live: bool = False) -> None:
        """Read the board (``poll_seconds`` freshness, or live) and every record again."""
        self.snapshot = self.project.board.snapshot(LIVE if live else max_age(turbo.poll_interval(self.project, "poll_seconds")))
        config.check_registry(self.project.cfg, self.snapshot.desc)
        self.raw = cards.parse_records(self.project)
        self.records = workflow.parse_records(self.raw)[0]

    def holder_alive(self, card_id: str) -> bool:
        record = self.records.get(card_id)
        return record is not None and record.holder is not None \
            and instances.liveness(self.project, record.holder) == "alive"


def _read(cycle: Cycle) -> None:
    """Step 1: the configuration, the settings, the board (binding, version, lists) and every record."""
    project = cycle.project
    project.reload_config()
    cycle.refresh(live=True)
    check_lists(project, cycle.snapshot)


def _normalization_reset(cycle: Cycle) -> None:
    normalization_controller.run(cycle.project, cycle.actor, cycle.snapshot)
    cycle.refresh()


def _recovery(cycle: Cycle) -> None:
    _normalization_reset(cycle)
    cycle.report.restarted = recover(cycle.project, cycle.records, cycle.start,
                                     not_starting_instances(cycle.project, cycle.records))
    if fall_back(cycle):
        cycle.refresh()  # the dispatch step sees the cards given back


def _other_type(card: Card, phase: str, own: str, ctx: Context) -> bool:
    """Whether a type of ``phase`` other than ``own`` may take ``card`` under rule 1 of agents T§6.3."""
    allowed = _allowed(card, phase, ctx)
    return not isinstance(allowed, str) and any(agent_type.name != own for agent_type in allowed)


def fall_back(cycle: Cycle) -> list[str]:
    """Assignment fallback T§3 and T§5, after recovery: each not-starting instance gives back every `assigned` record
    another type of the card's phase may take (confirmed on a live read of the card; ``release_unsent`` leaves a
    record the launcher activated meanwhile); a record no other type may take is kept, and an `active` one is never
    touched. Then alert A9, once per episode (``start_failures.reported``, stamped under the state lock before
    posting). Returns the cards given back."""
    project = cycle.project
    threshold = project.settings.get("start_failure_threshold")
    paused = [name for name in _instance_names(project) if not_starting(_state(project, name), threshold)]
    if not paused:
        return []
    ctx = context(project, cycle.snapshot, cycle.raw)
    given_back: list[str] = []
    for name in paused:
        value = project.refs.read(instance_ref(name))
        if value is None:
            continue
        own = str(value.meta.get("type") or "")
        phase = instances.parse_name(name)[0]
        state = _state(project, name)
        failures = state.start_failures or {}
        since = failures.get("since")
        if not isinstance(since, str) or not not_starting(state, threshold):
            continue
        released: list[cards.Record] = []
        kept: list[cards.Record] = []
        begun: list[cards.Record] = []
        deferred = False
        for card_id, record in sorted(cycle.records.items()):
            if record.holder != name:
                continue
            if record.held != "assigned" or record.assignment is None:
                begun.append(record)
                continue
            card = cycle.snapshot.cards.get(card_id)
            if card is None:
                continue
            stage = record.stage or phase
            if _other_type(card, stage, own, ctx):
                live_ctx = ctx
                if stage == "impl":
                    snapshot = project.board.snapshot(LIVE)
                    config.check_registry(project.cfg, snapshot.desc)
                    live_ctx = replace(ctx, snapshot=snapshot)
                    live = snapshot.cards.get(card_id)
                    if live is not None and any(label not in snapshot.labels for label in live.label_ids):
                        deferred = True
                        continue
                else:
                    live = project.board.card(card_id, LIVE)
                if live is None or live.closed or live.list_id != card.list_id:
                    deferred = True  # convergence handles a card that moved or disappeared
                    continue
                if _other_type(live, stage, own, live_ctx):
                    if release_unsent(project, cycle.actor, card_id, record.assignment, start_failure_since=since):
                        project.log("assignment_released_not_starting", instance=name, card=card_id,
                                    assignment=record.assignment, count=failures.get("count"))
                        released.append(record)
                        given_back.append(card_id)
                        continue
                    now = project.refs.read(card_ref(card_id))
                    current = cards.Record.from_blob(now.meta) if now is not None else None
                    if current is None or current.holder != name:
                        continue
                    if current.held != "assigned":
                        begun.append(current)
                        continue
            kept.append(record)
            _log_kept(project, name, since, record, failures.get("count"))
        if failures.get("reported") == since or (deferred and not released):
            continue

        threshold_now = project.settings.get("start_failure_threshold")

        def stamp(state: instancestate.InstanceState) -> bool:
            current = state.start_failures
            if (not current or current.get("since") != since or current.get("reported") == since
                    or not not_starting(state, threshold_now)):
                return False
            current["reported"] = since
            return True
        if not instancestate.update_state(project.paths, name, stamp):
            continue
        if released:
            card_text = messages.ALERT_START_FAILING_CARD_RELEASED.format(short=released[0].short)
        elif kept:
            card_text = messages.ALERT_START_FAILING_CARD_KEPT.format(short=kept[0].short, type=own)
        elif begun:
            card_text = messages.ALERT_START_FAILING_CARD_BEGUN.format(short=begun[0].short)
        else:
            card_text = ""
        text = messages.ALERT_START_FAILING.format(
            instance=name, count=failures.get("count"), reason=failures.get("reason"), card=card_text,
            hint=messages.ALERT_START_FAILING_HINT.format(type=own, phase=messages.PHASE_NAMES[phase], instance=name))
        project.log("start_failing_reported", instance=name, since=since,
                    cards=[record.card for record in released + kept + begun])
        alerts.post(project, "start_failing", text, instance=name)
    return given_back


def _log_kept(project: Project, name: str, since: Any, record: cards.Record, count: Any) -> None:
    """``assignment_kept_not_starting``, once per episode and card (the card's ID in ``start_failures.kept``)."""
    def note(state: instancestate.InstanceState) -> bool:
        current = state.start_failures
        if not current or current.get("since") != since or record.card in (current.get("kept") or []):
            return False
        current["kept"] = [*(current.get("kept") or []), record.card]
        return True
    if instancestate.update_state(project.paths, name, note):
        project.log("assignment_kept_not_starting", instance=name, card=record.card, assignment=record.assignment,
                    count=count)


def _limit_reassign(cycle: Cycle) -> None:
    """Limit-reassign T§5: the board cleanup of released reassignments and stale offers, before convergence."""
    if limit_reassign.converge(cycle.project):
        cycle.refresh()


def _convergence(cycle: Cycle) -> None:
    cycle.report.events = cards.converge(cycle.project, cycle.actor, cycle.raw, cycle.snapshot,
                                         liveness=instances.liveness_of(cycle.project), state=cycle.store)
    cycle.refresh()


def _stale_prefixes(cycle: Cycle) -> None:
    if remove_stale_prefixes(cycle.project, cycle.snapshot, cycle.holder_alive):
        cycle.refresh()


def _suite_tickets(cycle: Cycle) -> None:
    """Suite warden T§5, T§8: crashed full test runs settled, and the cards of those without a launcher put in order."""
    from kankan import suitewait
    alive: dict[str, Optional[str]] = {}
    for name in _instance_names(cycle.project):
        if instances.liveness(cycle.project, name) == "alive":
            task = _state(cycle.project, name).task
            alive[name] = str(task.get("id")) if task else None
    suitewait.sync_abandoned(cycle.project, alive)


def stale_prefix_lists(project: Project) -> tuple[set[str], set[str]]:
    """The IDs of the phase lists and of the lists a finished card rests in (`blocked`, `done`), where leftover
    prefixes are looked for (done-prefix T§3)."""
    lists = project.cfg.lists
    return {lists[phase] for phase in instances.PHASES}, {lists["blocked"], lists["done"]}


def remove_stale_prefixes(project: Project, snapshot: Snapshot, holder_alive: Callable[[str], bool]) -> list[str]:
    """Workflow T§4.6: an instance prefix on a card of a phase list, `Blocked` or `Done` that no live instance holds
    is removed, from a live read and a fresh record under the project lock (a launcher that just activated the card
    keeps its prefix). In the phase lists leftover instance prefixes and `✅ ` go while `🚦 ` stays (waiting-prefix
    T§5); in `Blocked` and `Done` instance prefixes and `🚦 ` go while `✅ ` stays (done-prefix T§3, waiting-prefix
    T§5). The `✅ ` of a card in `Normalization` is never touched here. Also run by ``kankan reconcile --fix``.
    Returns the cards whose prefix was removed. An owned fast-poll marker stays (fast-poll-indicator T§2)."""
    journal = fastpoll_titles.view(project)
    phase_lists, rest_lists = stale_prefix_lists(project)
    removed: list[str] = []
    for card in list(snapshot.cards.values()):
        if card.list_id in phase_lists:
            candidate = fastpoll_titles.has_phase_stale_prefix(card, journal)
            transform = prefix.without_phase_stale_prefixes
        elif card.list_id in rest_lists:
            candidate = fastpoll_titles.has_non_normalized_prefix(card, journal)
            transform = prefix.without_non_normalized_prefixes
        else:
            continue
        if not candidate or holder_alive(card.id):
            continue
        with project_lock(project.paths):
            value = project.refs.read(card_ref(card.id))
            holder = value.meta.get("holder") if value is not None else None
            if isinstance(holder, str) and instances.liveness(project, holder) == "alive":
                continue
            stripped: list[str] = []  # filled when the title is about to be written

            def strip(name: str) -> Optional[str]:
                changed = transform(name)
                if changed == name:
                    return None
                stripped.append(changed)
                return changed

            list_id = card.list_id
            fastpoll_titles.mutate_workflow_title(
                project, card.id, strip, live_check=lambda fresh: not fresh.closed and fresh.list_id == list_id)
            if not stripped:
                continue
            project.log("stale_prefix_removed", card=card.id)
            removed.append(card.id)
    return removed


def _normalization(cycle: Cycle) -> None:
    records, oids = workflow.parse_records(cycle.raw)
    cycle.report.normalized = normalize.Normalizer(cycle.project, cycle.actor, cycle.snapshot, records, oids).run()
    if cycle.report.normalized:
        cycle.refresh()


def _unheld(cycle: Cycle) -> None:
    members = notify.input_members(cycle.project, max_age(turbo.poll_interval(cycle.project, "poll_seconds")))
    cycle.report.unheld = unheld.Unheld(cycle.project, cycle.actor, cycle.snapshot, cycle.records, members).run()
    if cycle.report.unheld:
        cycle.refresh()


def _phase_cards(cycle: Cycle) -> list[Card]:
    phase_lists = {cycle.project.cfg.lists[phase] for phase in instances.PHASES}
    return [card for card in cycle.snapshot.cards.values() if card.list_id in phase_lists and not card.closed
            and not normalization_reset.gated(cycle.project.refs, card.id)]


def _label_reports(cycle: Cycle) -> None:
    """Workflow T§15.3: a card of a phase list whose `integration:` labels are invalid gets `Error` (cause
    `integration_label`; only the comment when it already has `Error`) and a comment, once per version of its labels
    (op-id ``ilabel-<cardId>-<sha1(sorted label names)[:8]>``, ``ilabel_reported``); valid again (or gone from the
    phase lists), the `Error` the dispatcher set is removed."""
    project = cycle.project
    error = project.cfg.labels["error"]
    reported = dict(dispatcherstate.load(project.paths).ilabel_reported)
    seen: set[str] = set()
    for card in _phase_cards(cycle):
        seen.add(card.id)
        names = [cycle.snapshot.labels[label].name for label in card.label_ids if label in cycle.snapshot.labels]
        record = cycle.records.get(card.id)
        problems = ibranches.label_branch(names, record, default=project.cfg.integration_branch,
                                          user=project.cfg.user_branch, store=project.refs)[1]
        key = hashlib.sha1("\n".join(sorted(ibranches.integration_labels(names))).encode()).hexdigest()[:8]
        if problems and reported.get(card.id) != key:
            text = notifying(project, card.id, messages.ILABEL_REPORT.format(problems="; ".join(problems)))
            with project_lock(project.paths):
                fresh = project.board.card(card.id, LIVE)
                if fresh is None or fresh.list_id != card.list_id or [cycle.snapshot.labels[label].name for label in
                                                                      fresh.label_ids if label in cycle.snapshot.labels
                                                                      ] != names:
                    continue
                op_id = f"ilabel-{card.id}-{key}"
                if error in fresh.label_ids:
                    project.trello.comment_once(card.id, text, op_id)
                else:
                    labels.set_label(project, card.id, error, "integration_label", cycle.store, text, op_id,
                                     attribution=inspector.no_agent("; ".join(problems), "integration"),
                                     mention=False)
            dispatcherstate.update(project.paths, lambda state: state.ilabel_reported.__setitem__(card.id, key))
        elif not problems and card.id in reported:
            _clear_ilabel(cycle, card.id)
    for card_id in reported:
        if card_id not in seen:
            _clear_ilabel(cycle, card_id)


def _clear_ilabel(cycle: Cycle, card_id: str) -> None:
    labels.clear_label(cycle.project, card_id, cycle.project.cfg.labels["error"], "integration_label", cycle.store)
    dispatcherstate.update(cycle.project.paths, lambda state: state.ilabel_reported.pop(card_id, None))


def _branch_reports(cycle: Cycle) -> None:
    """Workflow T§5.4 rule 8: an unheld card of a phase list whose card branch cannot be checked out (``branches``,
    ``branch_missing``, ``branch_elsewhere``) gets `Error` (with that cause; only the comment when it already has
    `Error`) and a comment, once per distinct condition (op-id ``branch-<cardId>-<cause>-<sha1(detail)[:8]>``,
    ``branch_reported``); once the condition is gone (or the card left the phase lists, or is held), the `Error` the
    dispatcher set for it is removed. The card waits with that reason meanwhile, the next card being considered."""
    project = cycle.project
    error = project.cfg.labels["error"]
    reported = dict(dispatcherstate.load(project.paths).branch_reported)
    view = workflow.BranchView(project.paths.repo, project.paths.worktree_root)
    seen: set[str] = set()
    for card in _phase_cards(cycle):
        record = cycle.records.get(card.id)
        if record is not None and record.held:
            continue
        kind = Context(project, cycle.snapshot, cycle.records).kind(card, record)
        condition = view.condition(card.short, record, kind)
        if condition is None:
            continue
        seen.add(card.id)
        cause, detail = condition
        key = f"{cause}-{hashlib.sha1(detail.encode()).hexdigest()[:8]}"
        previous = reported.get(card.id)
        if previous == key:
            continue
        if previous is not None and previous.rsplit("-", 1)[0] != cause:
            labels.clear_label(project, card.id, error, previous.rsplit("-", 1)[0], cycle.store)
        text = notifying(project, card.id, _branch_text(cause, detail))
        op_id = f"branch-{card.id}-{key}"
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            if fresh is None or fresh.list_id != card.list_id:
                continue
            if error in fresh.label_ids:
                project.trello.comment_once(card.id, text, op_id)
            else:
                labels.set_label(project, card.id, error, cause, cycle.store, text, op_id,
                                 attribution=inspector.no_agent(f"{cause}: {detail}"), mention=False)
        dispatcherstate.update(project.paths, lambda state: state.branch_reported.__setitem__(card.id, key))
    for card_id, value in reported.items():
        if card_id not in seen:
            labels.clear_label(project, card_id, error, value.rsplit("-", 1)[0], cycle.store)
            dispatcherstate.update(project.paths, lambda state: state.branch_reported.pop(card_id, None))


def _branch_text(cause: str, detail: str) -> str:
    if cause == workflow.BRANCHES:
        return messages.ACTIVATION_BRANCHES.format(branches=detail)
    if cause == workflow.BRANCH_MISSING:
        return messages.ACTIVATION_BRANCH_MISSING.format(branch=detail)
    branch, _, path = detail.partition(" ")
    return messages.ACTIVATION_BRANCH_ELSEWHERE.format(branch=branch, path=path)


def _heading_reports(cycle: Cycle) -> None:
    """Workflow T§18.4: an unheld task card of a phase list whose agent headings are invalid is reported (members
    given first, then `Error` and the comment, ``cardsections_feedback``); a fixed card's report is cleared."""
    project = cycle.project
    harnesses, types = cardsections_feedback.targets(project)
    named = cardsections_feedback.named(project)
    question = project.cfg.labels["question"]
    for card in _phase_cards(cycle):
        record = cycle.records.get(card.id)
        if (record is not None and (record.holder or record.kind != "task")) or question in card.label_ids \
                or Context(project, cycle.snapshot, cycle.records).kind(card, record) != "task":
            continue
        parsed = cardsections.parse(card.desc, harnesses, types, named)
        if parsed.valid:
            continue
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            if fresh is None or fresh.list_id != card.list_id or fresh.desc != card.desc:
                continue
            cardsections_feedback.record_invalid_locked(project, fresh, cardsections.fingerprint(fresh.desc, types),
                                                        parsed.problems)
    cardsections_feedback.sweep(project, cycle.snapshot)
    cardsections_feedback.drain(project)


def _agent_reports(cycle: Cycle) -> None:
    """Unavailable-agents T§2: `Error` and a comment on a card that no configured agent may ever take, cleared once
    it is no longer stuck."""
    agentreports.step(cycle.project, cycle.snapshot, _phase_cards(cycle), cycle.records, cycle.raw, cycle.store,
                      cycle.report.restarted)


def _control_cards(cycle: Cycle) -> None:
    cycle.report.control = controlcards.run(cycle.project, cycle.snapshot, cycle.actor)


def _global_commands(cycle: Cycle) -> None:
    globalcommands.run(cycle.project, cycle.snapshot)


def _limit_stopped(agent_type: AgentType, ctx: Context) -> bool:
    """Whether a usage limit or a known used-up allowance stops the type (limit-implementer-label T§1)."""
    return _stalled(agent_type, ctx) is not None or _check_limited(agent_type, ctx) or _known_used_up(agent_type, ctx)


def _other_can_take_over(card: Card, labelled: AgentType, ctx: Context, *, ignore_reserve: bool = False) -> bool:
    """Whether an allowed type of another harness can take the card when room opens (limit-implementer-label T§1,
    usage-reserve T§6): not paused, reserved (unless ``ignore_reserve``), stopped or used up; busy types count."""
    if "impl" in ctx.unserved:
        return False
    allowed = static_types(card, "impl", ctx.phase_types.get("impl", []))
    return not isinstance(allowed, str) and any(
        agent_type.harness != labelled.harness and agent_type.harness not in ctx.paused
        and (ignore_reserve or not _held(agent_type, ctx)) and _obstacle("impl", agent_type, ctx) is None
        and not _known_used_up(agent_type, ctx) for agent_type in allowed)


def _reserve_replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool:
    """Whether a reserve permits removing the label (usage-reserve T§6, limit-implementer-label T§1); a ticked
    ``Force start`` keeps it (force-start T§6)."""
    return (_held(labelled, ctx) and not forcestart.ticked(card)
            and _other_can_take_over(card, labelled, ctx))


def _limit_replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool:
    """Whether a usage limit or used-up allowance permits removing the label without hiding a restriction conflict
    (limit-implementer-label T§1); with ``Force start`` ticked a reserved type can take over (force-start T§6)."""
    return (_limit_stopped(labelled, ctx)
            and not isinstance(static_types(card, "impl", ctx.phase_types.get("impl", []), [labelled]), str)
            and _other_can_take_over(card, labelled, ctx, ignore_reserve=forcestart.ticked(card)))


def _replaceable(card: Card, labelled: AgentType, ctx: Context) -> bool:
    """Whether a reserve or usage limit permits another implementer to take over (limit-implementer-label T§1,
    usage-reserve T§6)."""
    return _reserve_replaceable(card, labelled, ctx) or _limit_replaceable(card, labelled, ctx)


def _implementer_labels(cycle: Cycle) -> None:
    """An unheld task card in `Implementation` with one agent type label loses the label and ``implementer_type`` when:
    the type no longer serves the phase (not the effective type of its harness in `impl`; workflow T§8.1); its harness
    is paused (global-pause T§5); its usage is reserved while another type can take over (usage-reserve T§6); or a usage
    limit or used-up allowance stops it while another type can take over (limit-implementer-label T§1–§2). The removal
    is made under the project lock from a live read, before the card is considered; after the settings, so that it and
    ``agent_reports`` use the same values in force, and before ``agent_reports``, so that a removed label raises no
    transient `Error`. Only the usage-limit path also needs the card to be eligible: checked before the lock, where
    dependencies and comments may be read, and repeated under it without further Trello reads
    (limit-implementer-label T§1–§2)."""
    project = cycle.project
    ctx = context(project, cycle.snapshot, cycle.raw, restarted=cycle.report.restarted)
    serving = {agent_type.name for agent_type in ctx.phase_types.get("impl", [])}
    impl = project.cfg.lists["impl"]
    for card in [card for card in cycle.snapshot.cards.values() if card.list_id == impl and not card.closed]:
        try:
            record = cycle.records.get(card.id)
            if (record is not None and record.holder) or ctx.kind(card, record) != "task":
                continue
            labelled = label_types(card, ctx)
            if len(labelled) != 1:
                continue
            kept = labelled[0].name in serving and labelled[0].harness not in ctx.paused
            prechecked = False
            reserve_now = False
            cached_comments: tuple[trello.Comment, ...] = ()
            dep_status: Optional[deps.DepStatus] = None
            decided: Optional[tuple[object, ...]] = None
            if kept:
                if not _replaceable(card, labelled[0], ctx):
                    continue
                reserve_snap = _reserve_replaceable(card, labelled[0], ctx)
                if not reserve_snap:
                    if (record is not None and (record.stage != "impl" or record.target_list is not None)
                            or normalization_reset.gated(project.refs, card.id)
                            or inspector_publish.gated(project, card)):
                        continue
                    comments_read = False

                    def _comments(cid: str) -> tuple[trello.Comment, ...]:
                        nonlocal cached_comments, comments_read
                        if not comments_read:
                            cached_comments = tuple(ctx.comments(cid)) if ctx.comments is not None else ()
                            comments_read = True
                        return cached_comments

                    pre_ctx = replace(ctx, comments=_comments, _deps={k: v for k, v in ctx._deps.items()
                                                                      if k != card.id})
                    pre_ctx._dep_evaluator = ctx._dep_evaluator
                    try:
                        eligible = workflow.eligibility(card, record, "impl", ctx.snapshot, pre_ctx)
                    finally:
                        ctx._dep_evaluator = pre_ctx._dep_evaluator  # created lazily: shared with later waiting cards
                        ctx._branches = pre_ctx._branches  # likewise; `lock_ctx` reads a fresh view under the lock
                    if eligible != workflow.ELIGIBLE:
                        continue
                    dep_status = pre_ctx._deps[card.id]
                    decided = ctx.dependency_input(card, record)
                    prechecked = True
            with project_lock(project.paths):
                fresh = project.board.card(card.id, LIVE)
                value = project.refs.read(card_ref(card.id))
                current = cards.Record.from_blob(value.meta) if value is not None else None
                if (fresh is None or fresh.closed or fresh.list_id != impl
                        or (current is not None and current.holder) or ctx.kind(fresh, current) != "task"):
                    continue
                if label_types(fresh, ctx) != labelled:
                    continue
                if kept:
                    if not _replaceable(fresh, labelled[0], ctx):
                        continue
                    reserve_now = _reserve_replaceable(fresh, labelled[0], ctx)
                    if not reserve_now:
                        if not prechecked:
                            continue
                        if (current is not None and (current.stage != "impl" or current.target_list is not None)
                                or normalization_reset.gated(project.refs, fresh.id)
                                or inspector_publish.gated(project, fresh)
                                or ctx.dependency_input(fresh, current) != decided):
                            continue
                        assert dep_status is not None
                        lock_snapshot = replace(ctx.snapshot, cards={**ctx.snapshot.cards, fresh.id: fresh})
                        lock_records = {**ctx.records, fresh.id: current} if current is not None else {
                            k: v for k, v in ctx.records.items() if k != fresh.id}

                        lock_ctx = replace(ctx, snapshot=lock_snapshot, records=lock_records,
                                           overlaps=workflow.overlaps(project, lock_snapshot, lock_records,
                                                                      _label_branch(project, lock_snapshot)),
                                           comments=lambda _cid: cached_comments,
                                           _deps={**ctx._deps, card.id: dep_status}, _branches=None)
                        if workflow.eligibility(fresh, current, "impl", lock_ctx.snapshot, lock_ctx) != workflow.ELIGIBLE:
                            continue
                if current is not None and value is not None and current.implementer_type is not None:
                    oid = project.refs.write_blob(current.evolve(implementer_type=None).to_dict())
                    if not project.refs.transaction([Verify(dispatcher_ref(), cycle.actor.ref_oid),
                                                     Update(card_ref(card.id), oid, value.oid)]):
                        # the record changed or this dispatcher was fenced: the label stays, the next cycle decides
                        project.log("implementer_label_kept", card=card.id, reason="record_changed")
                        continue
                ids = [label for label in fresh.label_ids if label in ctx.snapshot.labels
                       and labels.implementer_label_type(ctx.snapshot.labels[label].name) == labelled[0].name]
                for label in ids:
                    project.trello.remove_label(card.id, label)
            if labelled[0].name not in serving:
                reason = "not_serving"
            elif labelled[0].harness in ctx.paused:
                reason = "paused"
            elif reserve_now:
                reason = "reserved"
            elif _stalled(labelled[0], ctx) is not None or _check_limited(labelled[0], ctx):
                reason = "usage_limit"
            else:
                reason = "used_up"
            project.log("implementer_label_removed", card=card.id, type=labelled[0].name, reason=reason)
            cycle.report.unheld.append((card.id, "implementer_label_removed"))
        except KankanError as err:
            if err.status == Status.CONFIG_ERROR:
                raise
            project.log("implementer_label_failed", card=card.id, error=err.message)
    cycle.refresh()


def _repairs(cycle: Cycle) -> None:
    """Operations T§5.1's automatic cycle repairs: kankan's labels on cards in `Done`, attachment directories of
    cards without a record, and leftover `teamreview-*` worktrees of no running instance."""
    project = cycle.project
    cycle.report.repairs += [(card_id, "done_labels") for card_id in
                             repair_done_labels(project, cycle.snapshot, cycle.records, cycle.store)]
    cycle.report.repairs += [(short, "orphan_attachments") for short in repair_orphan_attachments(project)]
    cycle.report.repairs += [(name, "teamreview_worktree") for name in repair_teamreview_worktrees(project)]


def repair_done_labels(project: Project, snapshot: Snapshot, records: Mapping[str, Any],
                       store: Optional[labels.CauseStore]) -> list[str]:
    """kankan's labels removed from the cards in `Done` without a record (checked again live under the project lock).
    Returns the cards repaired."""
    done = project.cfg.lists["done"]
    repaired: list[str] = []
    for card in [card for card in snapshot.cards.values() if card.list_id == done and not card.closed]:
        if card.id in records or not labels.kankan_label_ids(project, card, snapshot.labels):
            continue
        with project_lock(project.paths):
            fresh = project.board.card(card.id, LIVE)
            if fresh is not None and fresh.list_id == done and project.refs.read(card_ref(card.id)) is None:
                labels.clear_kankan_labels(project, fresh, snapshot.labels, store=store)
                repaired.append(card.id)
    return repaired


def repair_orphan_attachments(project: Project) -> list[str]:
    """The attachment directories of cards without a record deleted, under the project lock. Returns their names."""
    removed: list[str] = []
    with project_lock(project.paths):
        shorts = {str(value.meta.get("short")) for value in cards.parse_records(project).values()
                  if isinstance(value, RefValue)}
        for short in attachments.directories(project.paths):
            if short not in shorts and attachments.discard(project.paths, short):
                removed.append(short)
    return removed


def repair_teamreview_worktrees(project: Project, *, wait: bool = False) -> list[str]:
    """Remove snapshots of stopped instances (workflow T§3.1). Automatic repair defers a busy lock."""
    removed: list[str] = []
    root = project.paths.worktree_root
    for worktree in sorted(root.glob(teamreview.PREFIX + "*")):
        owner = worktree.name.removeprefix(teamreview.PREFIX)
        if not instances.NAME_RE.fullmatch(owner):
            continue
        if instances.liveness(project, owner) not in ("free", "dead"):
            continue
        with teamreview.snapshot_cleanup_lock(project.paths, owner, wait=wait) as acquired:
            if acquired and instances.liveness(project, owner) in ("free", "dead") \
                    and teamreview.remove_snapshot(project, owner):
                removed.append(worktree.name)
    return removed


GC_SECONDS = 600  # `Resume` labels are collected every 10 minutes (workflow T§4.2)


def _resume_gc(cycle: Cycle) -> None:
    now = time.time()
    if (dispatcherstate.load(cycle.project.paths).gc_at or 0) + GC_SECONDS > now:
        return
    removed = labels.gc_resume_labels(cycle.project)
    dispatcherstate.update(cycle.project.paths, lambda state: setattr(state, "gc_at", now))
    if removed:
        cycle.project.log("resume_labels_removed", labels=removed)


def _settings(cycle: Cycle) -> None:
    """The setting cards (agents T§3.2), their programs not installed (harness-enable T§8), the model checks (run in a background thread, never holding the project lock) and the login coordinator (T§9)."""
    project = cycle.project
    try:
        fastpoll.observe(project, cycle.snapshot)
    except KankanError as err:
        fastpoll.failed(project, err)
    error = boardsettings.poll(project, observe=False)
    if error is not None and error.status in fastpoll.TRANSIENT and fastpoll.windows(project):
        fastpoll.failed(project, error)
    boardsettings.record_installed(project)
    boardsettings.run_needed_checks(project)
    catalog_refresh(project)
    try:
        usage.refresh_due(project)
    except Exception as err:  # noqa: BLE001 - a reading never stops the work (harness-usage T§4)
        project.log("usage_failed", reason=type(err).__name__)
    login.coordinate(project, is_dispatcher=True, tmux=cycle.tmux)


def _inspector(cycle: Cycle) -> None:
    """The Inspector (inspector T§2): occurrences ended, outcomes posted, at most one run, fix cards published. After
    the error reports and the settings, before phase dispatch; it takes no claim and no phase slot."""
    inspector_dispatch.step(cycle.project, cycle.snapshot, cycle.records)


CATALOG_DAY_SECONDS = 24 * 3600  # devin-harness T§4: a named catalog is read at least once a day
CATALOG_RETRY_SECONDS = 3600  # and at most once an hour per harness after a failed reading
_CATALOG_TRIED: dict[tuple[str, str], float] = {}  # (project, harness) -> monotonic time of the last attempt
_CATALOG_RUNNING: dict[str, threading.Thread] = {}
_CATALOG_SYNCED: dict[tuple[str, str], str] = {}  # (project, harness) -> models hash its checklists were brought to


def _models_hash(harness: str) -> str:
    catalog = model_catalog.cached(harness)
    models = [catalog["models"], catalog.get("colliding", {}), catalog.get("unnamed", {})] if catalog else [{}, {}, {}]
    return hashlib.sha256(json.dumps(models, sort_keys=True).encode()).hexdigest()


def _loads(project: Project, harness: str) -> bool:
    """Whether the adapter of ``harness`` is valid with its ``names`` list: only then can its checklists be written."""
    try:
        load_adapter(project.main_checkout, harness)
    except KankanError:
        return False
    return True


def catalog_refresh(project: Project) -> Optional[threading.Thread]:
    """devin-harness T§4 "The daily reading": in a background thread, outside every lock, read again each installed
    named catalog (Devin's) whose last successful reading is older than a day, at most once an hour per harness;
    whenever the cached models differ from those this project's checklists were last brought to (another project's
    reading included, and once after the dispatcher starts), bring them to the catalog (``settings_setup.sync_catalog``),
    again at the next cycle when that is skipped. The harnesses of one program share its reading, and each has its
    checklists brought to it (agy-quota-groups T§3); an invalid ``names`` entry stops only those. The thread never
    raises; it logs."""
    key = str(project.paths.kankan_dir)
    running = _CATALOG_RUNNING.get(key)
    if running is not None and running.is_alive():
        return running
    due, unsynced = [], []
    for harness in adapter_types(project.main_checkout):
        try:
            adapter = load_adapter(project.main_checkout, harness, names=False)
        except KankanError:
            continue
        if not named_catalog(adapter):
            continue
        shared = program(harness) != harness
        age = model_catalog.catalog_age_seconds(harness)
        tried = _CATALOG_TRIED.get((key, harness))
        if not shared and (age is None or age >= CATALOG_DAY_SECONDS) and (tried is None or clock.monotonic() - tried >= CATALOG_RETRY_SECONDS):
            due.append(harness)
        elif _CATALOG_SYNCED.get((key, harness)) != _models_hash(harness) and _loads(project, harness):
            unsynced.append(harness)
    if not due and not unsynced:
        return None

    def body() -> None:
        from kankan import settings_setup
        for harness in due + unsynced:
            try:
                if harness in due:
                    _CATALOG_TRIED[(key, harness)] = clock.monotonic()
                    before = _models_hash(harness)
                    model_catalog.refresh(project.main_checkout, harness, force=True)
                    project.log("catalog_refreshed", harness=harness, changed=_models_hash(harness) != before)
                current = _models_hash(harness)
                if _CATALOG_SYNCED.get((key, harness)) != current and _loads(project, harness) \
                        and settings_setup.sync_catalog(project, harness):
                    _CATALOG_SYNCED[(key, harness)] = current
            except Exception as err:  # noqa: BLE001 - a background reading never ends its process
                project.log("catalog_refresh_failed", harness=harness, error=f"{type(err).__name__}: {err}")
    thread = threading.Thread(target=body, name="kankan-catalog-refresh", daemon=True)
    _CATALOG_RUNNING[key] = thread
    thread.start()
    return thread


def _fast_step(project: Project, actor: cards.Actor) -> None:
    """Fast-poll T§5: between cycles, the checks of the cards with an open fast-poll window. The board being
    unreachable is logged like a failed cycle; the window state's back-off keeps the fast step quiet meanwhile."""
    try:
        fastpoll.step(project, actor)
    except KankanError as err:
        if err.status not in (Status.NETWORK_ERROR, Status.TRELLO_ERROR):
            raise
        project.log("fast_poll_step_failed", status=err.status.value, error=err.message)


def _request_stop(project: Project, name: str, why: str) -> None:
    def stop(state: instancestate.InstanceState) -> None:
        state.stop_requested = True
    instancestate.update_state(project.paths, name, stop)
    project.log("instance_stop_requested", instance=name, reason=why)


def _obsolete(cycle: Cycle) -> None:
    """End of step 3 (agents T§6.2, §6.6): idle instances whose type is no longer the effective type of their
    harness in their phase (or whose harness is disabled there), and idle instances beyond a lowered maximum, are asked
    to exit now, so that their room is free for this cycle's dispatch."""
    project = cycle.project
    ctx = context(project, cycle.snapshot, cycle.raw, restarted=cycle.report.restarted)
    for phase in instances.PHASES:
        serving = {agent_type.name for agent_type in ctx.phase_types.get(phase, [])}
        for view in ctx.instances:
            if view.phase == phase and view.idle() and view.type not in serving:
                _request_stop(project, view.name, "obsolete_type")
                cycle.report.stopped.append(view.name)
        for (max_phase, harness), maximum in ctx.maxima.items():
            if max_phase != phase:
                continue
            views = [view for view in ctx.instances if view.phase == phase and view.harness == harness
                     and view.name not in cycle.report.stopped and not view.stop_requested]
            extra = len(views) - maximum
            idle = sorted((view for view in views if view.idle()), key=lambda view: instances.parse_name(view.name)[2],
                          reverse=True)
            for view in idle[:max(0, extra)]:
                _request_stop(project, view.name, "max_lowered")
                cycle.report.stopped.append(view.name)


def _idle(cycle: Cycle) -> None:
    """Step 5 (agents T§6.6): per phase and type, idle instances beyond one are asked to exit (the lowest number
    stays), and with ``idle_exit_minutes`` set an instance idle longer than that; then every instance whose launcher
    has exited and that holds no record is removed, unless its agent is not starting (assignment fallback T§4: the
    removal would forget its count, and so end the pause)."""
    project = cycle.project
    cycle.refresh()
    views = instance_views(project, cycle.records, restarted=cycle.report.restarted)
    minutes = project.settings.get("idle_exit_minutes")
    now = time.time()
    groups: dict[tuple[str, str], list[InstanceView]] = {}
    for view in views:
        if view.idle() and view.name not in cycle.report.stopped:
            groups.setdefault((view.phase, view.type), []).append(view)
    for group in groups.values():
        group.sort(key=lambda view: instances.parse_name(view.name)[2])
        for view in group[1:]:
            _request_stop(project, view.name, "extra_idle")
            cycle.report.stopped.append(view.name)
        if minutes and group[0].idle_since is not None and now - group[0].idle_since > minutes * 60:
            _request_stop(project, group[0].name, "idle_exit_minutes")
            cycle.report.stopped.append(group[0].name)
    for view in views:
        if view.liveness in ("free", "dead") and not view.holds and not view.not_starting \
                and remove_instance(project, cycle.actor, view.name, cycle.tmux):
            cycle.report.removed.append(view.name)


def remove_instance(project: Project, actor: cards.DispatcherActor, name: str, tmux: Optional[Tmux] = None) -> bool:
    """Remove an instance whose launcher has exited and that holds no record (agents T§6.6): `free` or `dead`, no
    supervisor of it running (a crashed launcher being restarted keeps its instance), no recorded process alive, and
    no session of this clone for it (one still starting). The dirty check can post an alert outside the project lock.
    Under that lock, recheck the same instance and dispatcher lease before Git removal and ref deletion, fencing
    new occupation until both complete. A busy snapshot lock defers removal. Without ``tmux`` the session check is skipped."""
    if name in normalization_reset.retiring_instances(project.refs):
        return False

    def removable() -> Optional[RefValue]:
        value = project.refs.read(instance_ref(name))
        if value is None or instances.held_records(project, name) or instances.liveness(project, name) not in (
                "free", "dead") or instances.supervisor_running(project, name) or instances.running(
                project.paths, name) or (tmux is not None and session_running(project, name, tmux)):
            return None
        return value
    with teamreview.snapshot_cleanup_lock(project.paths, name) as acquired:
        if not acquired:
            return False
        with project_lock(project.paths):
            original = removable()
            if original is None:
                return False
        worktree = project.paths.worktree_root / name
        limit_reassign.drop_retirement(project, name)  # limit-reassign T§4: no launcher is left to retire it
        if dirtyworktree.check(project, name, removing=True):  # agents T§4.5: keep uncommitted changes
            project.log("instance_removal_refused", instance=name, reason="dirty_worktree")
            return False
        with project_lock(project.paths):
            value = removable()
            dispatcher_lease = project.refs.read(dispatcher_ref())
            if value is None or value.oid != original.oid or dispatcher_lease is None or dispatcher_lease.oid != actor.ref_oid:
                return False
            if worktree.exists() or worktree.is_symlink():
                if not worktrees.registered_linked(project.paths.repo, worktree):
                    return False
                flags = ["--force"] if dirtyworktree.disposable_question(project, name) else []
                removed = gitutil.run(project.paths.repo, ["worktree", "remove", *flags, str(worktree)], check=False)
                if removed.returncode:
                    project.log("instance_removal_refused", instance=name, reason="git_refused",
                                error=removed.stderr.strip())
                    return False
            if not project.refs.transaction([Verify(dispatcher_ref(), actor.ref_oid), Delete(instance_ref(name), value.oid)]):
                project.log("instance_removal_failed", instance=name, reason="lease_or_ref_changed")
                return False
            for path in (instancestate._path(project.paths, name), instances.proc_path(project.paths, name)):
                path.unlink(missing_ok=True)
        teamreview.remove_snapshot(project, name)
    project.log("instance_removed", instance=name)
    return True


def notifying(project: Project, card_id: str, text: str) -> str:
    return normalize.notifying(project, card_id, text)


def _dispatch(cycle: Cycle) -> None:
    project = cycle.project
    cycle.refresh()
    usage.begin_step(project)
    ctx = context(project, cycle.snapshot, cycle.raw, restarted=cycle.report.restarted)
    cycle.dispatch_ctx = ctx
    cycle.report.assignments, cycle.report.reasons, cycle.report.waits = dispatch(project, cycle.actor, ctx, cycle.start,
                                                                                    cycle.report.dependency_watch,
                                                                                    cycle.report.force_watch,
                                                                                    cycle.report.reserve_waits,
                                                                                    cycle.report.waiting_watch)


def _overlap_reports(cycle: Cycle) -> None:
    """Post one comment per waiter and blocker, retrying failed posts in later cycles."""
    if "dispatch" in cycle.report.errors:
        return
    project = cycle.project
    reported = dispatcherstate.load(project.paths).overlap_reported
    waits = cycle.report.waits
    for card_id, wait in waits.items():
        if reported.get(card_id) == wait.short_link:
            continue
        blocker = cycle.snapshot.cards.get(wait.card_id)
        files = ", ".join(f"`{entry}`" for entry in wait.shared[:10])
        if len(wait.shared) > 10:
            files += " " + messages.OVERLAP_WAIT_MORE.format(n=len(wait.shared) - 10)
        blocker_title = fastpoll_titles.effective_title(project, blocker) if blocker is not None else ""
        text = messages.OVERLAP_WAIT.format(url=f"https://trello.com/c/{wait.short_link}", files=files,
                                            title=f" ({blocker_title})" if blocker_title else "")
        try:
            project.trello.comment_once(card_id, text, f"overlap-{card_id}-{wait.short_link}")
        except KankanError as err:
            project.log("overlap_comment_failed", card=card_id, error=err.message)
            continue
        dispatcherstate.update(project.paths, lambda state: state.overlap_reported.__setitem__(card_id, wait.short_link))

    stale = reported.keys() - waits.keys()
    if stale:
        def clear(state: dispatcherstate.DispatcherState) -> None:
            for card_id in stale:
                state.overlap_reported.pop(card_id, None)

        dispatcherstate.update(project.paths, clear)


def dependency_details(watch: DependencyWatch) -> dict[str, Any]:
    """The rows saved with the reasons (dependency-waits T§4): per waiting card its phase and each blocking or pending
    attachment (short link, same-board title, state, problem codes, cycle evidence)."""
    return {card_id: {"phase": wait.phase,
                      "dependencies": [{key: value for key, value in target.as_dict().items() if key != "cycle_pending"}
                                       for target in wait.status.targets if target.state != "satisfied"]}
            for card_id, wait in watch.gated.items()}


def dependency_signature(status: deps.DepStatus, previous: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """The confirmed blockers of an evaluation, short link -> sorted problem codes and normalized cycle (dependency-waits
    T§3). A pending target keeps what ``previous`` (the last published signature) confirmed for it, and a target whose
    cycle check is incomplete keeps the cycle of ``previous``: uncertainty never clears a confirmed blocker."""
    old: Mapping[str, Any] = previous or {}
    signature: dict[str, Any] = {}
    for target in status.targets:
        before = old.get(target.short)
        before = before if isinstance(before, Mapping) else {}
        if target.state == "pending":
            if before:
                signature[target.short] = dict(before)
        elif target.state in ("waiting", "problem"):
            codes = set(target.problems)
            cycle = list(target.cycle)
            if not cycle and target.cycle_pending and before.get("cycle"):
                cycle = list(before["cycle"])
                codes.add("cycle")
            signature[target.short] = {"problems": sorted(codes), "cycle": cycle}
    return signature


def _dependency_unchanged(cycle: Cycle, wait: GatedWait) -> bool:
    """The recheck before a publication (dependency-waits T§3), outside the project lock: the card still sits where
    the decision saw it with the same effective gating input and its record is not held."""
    project, ctx = cycle.project, cycle.dispatch_ctx
    assert ctx is not None
    live = project.board.card(wait.card, LIVE)
    if live is None or live.closed or live.id in controlcards.card_ids(project.paths):
        return False
    value = project.refs.read(card_ref(wait.card))
    record = cards.Record.from_blob(value.meta) if value is not None else None
    if record is not None and record.held:
        return False
    return ctx.dependency_input(live, record) == wait.key


def _publish_dependency(cycle: Cycle, wait: GatedWait) -> None:
    project = cycle.project
    card_id = wait.card
    targets = [target for target in wait.status.targets if target.state in ("waiting", "problem")]
    if not targets:
        return
    journal = dispatcherstate.load(project.paths).dependency_waits.get(card_id)
    journal = journal if isinstance(journal, dict) else {}
    pending = journal.get("pending") if isinstance(journal.get("pending"), dict) else None
    published = journal.get("signature") if isinstance(journal.get("signature"), dict) else None
    signature = dependency_signature(wait.status, (pending or {}).get("signature") if pending else published)
    if pending is None and signature == published:
        return
    if not _dependency_unchanged(cycle, wait):
        project.log("dependency_comment_deferred", card=card_id)
        return
    if pending is not None and pending.get("signature") != signature:
        delivered = bool(pending.get("posted"))
        if not delivered:
            try:
                marker = trello.marker(f"dep-{pending['op']}-1")
                delivered = any(comment.text.rstrip().endswith(marker)
                                for comment in project.board.thread(card_id, LIVE))
            except KankanError as err:
                project.log("dependency_comment_lookup_failed", card=card_id, error=err.message)
                return
        if delivered:
            published = pending["signature"]
        elif signature == published:
            dispatcherstate.update(project.paths, lambda state: state.dependency_waits.get(card_id, {}).update(pending=None))
            return
        pending = None  # superseded: the parts already delivered stay in the history, a new operation begins
    if pending is None:
        parts = messages.dependency_wait_parts(targets,
                                               trello.COMMENT_MAX - len(trello.marker("x" * 48)) - 2)

        def begin(state: dispatcherstate.DispatcherState) -> dict[str, Any]:
            entry = state.dependency_waits.get(card_id)
            if not isinstance(entry, dict) or not entry.get("id"):
                entry = {"id": secrets.token_hex(8), "seq": 0, "signature": None, "pending": None}
            entry["seq"] = int(entry.get("seq") or 0) + 1
            entry["signature"] = published
            entry["pending"] = {"op": f"{entry['id']}-{entry['seq']}", "signature": signature, "parts": parts,
                                "posted": 0}
            state.dependency_waits[card_id] = entry
            return dict(entry["pending"])
        pending = dispatcherstate.update(project.paths, begin)
    parts = list(pending["parts"])
    for index in range(int(pending.get("posted") or 0), len(parts)):
        try:
            project.trello.comment_once(card_id, parts[index], f"dep-{pending['op']}-{index + 1}")
        except KankanError as err:
            project.log("dependency_comment_failed", card=card_id, error=err.message)
            return
        faults.point("dependency_after_part_post")

        def posted(state: dispatcherstate.DispatcherState, count: int = index + 1) -> None:
            entry = state.dependency_waits.get(card_id)
            if isinstance(entry, dict) and isinstance(entry.get("pending"), dict) \
                    and entry["pending"].get("op") == pending["op"]:
                entry["pending"]["posted"] = count
        dispatcherstate.update(project.paths, posted)

    def finished(state: dispatcherstate.DispatcherState) -> None:
        entry = state.dependency_waits.get(card_id)
        if isinstance(entry, dict) and isinstance(entry.get("pending"), dict) \
                and entry["pending"].get("op") == pending["op"]:
            entry["signature"], entry["pending"] = pending["signature"], None
    dispatcherstate.update(project.paths, finished)


def _dependency_reports(cycle: Cycle) -> None:
    """Post a routine comment when a card's dependency wait starts or its confirmed blockers change, and retire the
    journal of a wait that ended (dependency-waits T§3). A held or unobserved card keeps its journal."""
    ctx = cycle.dispatch_ctx
    if "dispatch" in cycle.report.errors or ctx is None:
        return
    project = cycle.project
    lease = project.refs.read(dispatcher_ref())
    if lease is None or lease.oid != cycle.actor.ref_oid:
        return
    watch = cycle.report.dependency_watch
    journals = dispatcherstate.load(project.paths).dependency_waits
    phase_lists = {project.cfg.lists[phase] for phase in instances.PHASES}
    present = {card.id for card in cycle.snapshot.cards.values() if not card.closed and card.list_id in phase_lists}
    assigned = {assignment.card for assignment in cycle.report.assignments}
    ended = set(journals) & assigned
    for card_id in journals:
        if card_id in ended or (card_id not in watch.clear and card_id in present):
            continue
        try:
            live = project.board.card(card_id, LIVE)
            value = project.refs.read(card_ref(card_id))
            record = cards.Record.from_blob(value.meta) if value is not None else None
        except KankanError as err:
            project.log("dependency_clear_deferred", card=card_id, error=err.message)
            continue
        if live is None or not ctx.dependency_gate(live, record) or \
                ctx.dependency_input(live, record) == watch.clear.get(card_id):
            ended.add(card_id)
    if ended:
        def retire(state: dispatcherstate.DispatcherState) -> None:
            for card_id in ended:
                state.dependency_waits.pop(card_id, None)
        dispatcherstate.update(project.paths, retire)
    for card_id, wait in watch.gated.items():
        if wait.reason == workflow.DEPENDENCY:
            try:
                _publish_dependency(cycle, wait)
            except KankanError as err:
                project.log("dependency_comment_deferred", card=card_id, error=err.message)


def _force_start(cycle: Cycle) -> None:
    """The `Force start` items (force-start T§4)."""
    ctx = cycle.dispatch_ctx
    if "dispatch" in cycle.report.errors or ctx is None:
        return
    lease = cycle.project.refs.read(dispatcher_ref())
    if lease is None or lease.oid != cycle.actor.ref_oid:
        return
    forcestart.run(cycle.project, cycle.snapshot, cycle.records, ctx.control_cards, cycle.report.force_watch)


def _waiting_prefix(cycle: Cycle) -> None:
    """The `🚦 ` waiting prefixes (waiting-prefix T§4)."""
    ctx = cycle.dispatch_ctx
    if "dispatch" in cycle.report.errors or ctx is None:
        return
    lease = cycle.project.refs.read(dispatcher_ref())
    if lease is None or lease.oid != cycle.actor.ref_oid:
        return
    waitingprefix.run(cycle.project, cycle.snapshot, cycle.records, ctx.control_cards, cycle.report.waiting_watch,
                      cycle.holder_alive, actor_ref_oid=cycle.actor.ref_oid)


def reserve_text(project: Project, snapshot: Snapshot, wait: ReserveWait, force: bool = False) -> str:
    """The comment on a card that waits because of usage reserves (usage-reserve F§6); ``force``: the card has the item
    `Force start`."""
    lines = []
    for harness, found in wait.held.items():
        windows = ", ".join(messages.RESERVE_COMMENT_WINDOW.format(name=name, used=int(used))
                            for name, used in found.windows)
        line = messages.RESERVE_COMMENT_LINE.format(harness=harness, limit=found.limit, windows=windows)
        if found.until is not None:
            line += messages.RESERVE_COMMENT_UNTIL.format(until=messages.local_time(found.until))
        lines.append(line)
    commands = globalcommands.open_cards(project, snapshot)
    title = boardconfig.GLOBAL_TITLE
    link = f"[{title}](https://trello.com/c/{commands[0].short})" if len(commands) == 1 else title
    text = messages.RESERVE_COMMENT.format(
        lines="\n".join(lines), card=link,
        file=project.settings.source("usage_limits") or f"{tune.TUNE_DIR}/{tune.LOCAL_FILE}")
    return text + messages.RESERVE_COMMENT_FORCE if force else text


def _reserve_reports(cycle: Cycle) -> None:
    """One comment per wait on a card that no agent can take because of usage reserves, and another one only when a
    harness not named before is reserved too (usage-reserve T§9). The wait ends when an agent takes the card or the
    card leaves the list; a wait for another reason in between keeps it."""
    if "dispatch" in cycle.report.errors:
        return
    project = cycle.project
    lease = project.refs.read(dispatcher_ref())
    if lease is None or lease.oid != cycle.actor.ref_oid:
        return
    waits = cycle.report.reserve_waits
    assigned = {assignment.card for assignment in cycle.report.assignments}

    def ended(card_id: str, entry: Any) -> bool:
        card, record = cycle.snapshot.cards.get(card_id), cycle.records.get(card_id)
        return (card_id in assigned or (record is not None and bool(record.holder)) or card is None or card.closed
                or not isinstance(entry, dict) or not isinstance(entry.get("named"), list)
                or not {"op", "posted"} <= entry.keys()  # malformed: as if the wait began now
                or card.list_id != project.cfg.lists.get(str(entry.get("phase"))))

    def advance(state: dispatcherstate.DispatcherState) -> dict[str, Any]:
        entries = state.reserve_reported
        for card_id in [card_id for card_id, entry in entries.items() if ended(card_id, entry)]:
            del entries[card_id]
        for card_id, wait in waits.items():
            named = entries[card_id]["named"] if card_id in entries else []
            if card_id not in entries or not set(wait.held) <= set(named):
                entries[card_id] = {"phase": wait.phase, "op": secrets.token_hex(8), "posted": False,
                                    "named": [*named, *(harness for harness in wait.held if harness not in named)]}
        return {card_id: dict(entries[card_id]) for card_id in waits if not entries[card_id]["posted"]}

    if not waits and not dispatcherstate.load(project.paths).reserve_reported:
        return
    for card_id, entry in dispatcherstate.update(project.paths, advance).items():
        try:
            live = project.board.card(card_id, LIVE)  # the snapshot predates the step `force_start`
            force = live is not None and forcestart.present(live)
            project.trello.comment_once(card_id, reserve_text(project, cycle.snapshot, waits[card_id], force),
                                        f"reserve-{entry['op']}")
        except KankanError as err:
            project.log("reserve_comment_failed", card=card_id, error=err.message)
            continue
        faults.point("reserve_after_post")
        dispatcherstate.update(project.paths, lambda state: state.reserve_reported[card_id].update(posted=True))


def _costs(cycle: Cycle) -> None:
    """The token counts of cards settled, and the reports of finished cards posted (card-cost T§6, T§7)."""
    costs.settle(cycle.project)


Step = Callable[[Cycle], None]
# Agents T§6.2, in this exact order: step 1 (read), step 2 (recovery), step 3 (the upkeep, ending with the stop of
# obsolete idle instances so that their room is free for step 4), step 4 (dispatch, with the reports and the
# `Force start` items that follow it), step 5 (idle management).
STEPS: list[tuple[str, Step]] = [
    ("read", _read),
    ("recovery", _recovery),
    ("limit_reassign", _limit_reassign),
    ("convergence", _convergence),
    ("stale_prefixes", _stale_prefixes),
    ("suite_tickets", _suite_tickets),
    ("normalization", _normalization),
    ("unheld", _unheld),  # question routing, analysis completions waiting, approvals
    ("control_cards", _control_cards),
    ("global_commands", _global_commands),  # before everything that gives work to a harness
    ("label_reports", _label_reports),
    ("branch_reports", _branch_reports),
    ("heading_reports", _heading_reports),
    ("repairs", _repairs),
    ("resume_gc", _resume_gc),
    ("settings", _settings),
    ("implementer_labels", _implementer_labels),
    ("agent_reports", _agent_reports),
    ("inspector", _inspector),
    ("obsolete_instances", _obsolete),
    ("dispatch", _dispatch),
    ("overlap_reports", _overlap_reports),
    ("dependency_reports", _dependency_reports),
    ("force_start", _force_start),
    ("waiting_prefix", _waiting_prefix),
    ("reserve_reports", _reserve_reports),
    ("costs", _costs),
    ("idle", _idle),
]
FATAL_STEPS = frozenset({"read"})  # an error there ends the cycle (and, for a configuration error, the dispatcher)


def cycle(project: Project, actor: Optional[cards.DispatcherActor] = None, *, start: Optional[Starter] = None,
          tmux: Optional[Tmux] = None) -> CycleReport:
    """One dispatch cycle (agents T§6.2): the steps of ``STEPS`` in order. A Trello or state error in a step after the
    read is logged and the cycle goes on with the next step; an error of the read propagates. Then the cycle counter,
    its time, the reasons and the instances started are written to ``dispatcher.state.json``. Without ``actor`` the
    lease is taken now (tests; the dispatcher's ``main`` keeps the lease of its start)."""
    actor = actor or occupy_lease(project)
    if tmux is None and start is None:
        tmux = Tmux()
    starter: Starter = start if start is not None else (lambda project, name: start_instance(project, name, tmux))
    run = Cycle(project, actor, starter, tmux)
    for name, step in STEPS:
        run.report.steps.append(name)
        if name in FATAL_STEPS:
            step(run)
            continue
        try:
            step(run)
        except (KankanError, OSError) as err:
            if isinstance(err, KankanError) and err.status == Status.CONFIG_ERROR:
                raise
            if (name in ("control_cards", "global_commands", "settings") and isinstance(err, KankanError)
                    and err.status in fastpoll.TRANSIENT and fastpoll.windows(project)):
                fastpoll.failed(project, err)
            message = err.message if isinstance(err, KankanError) else str(err)
            run.report.errors[name] = message
            project.log("dispatcher_step_failed", step=name, error=message)

    def finish(state: dispatcherstate.DispatcherState) -> int:
        state.cycle += 1
        state.cycle_at = clock.iso(clock.now())
        state.reasons = dict(run.report.reasons)
        state.dependency_details = dependency_details(run.report.dependency_watch)
        state.started = list(dict.fromkeys(run.report.started))
        return state.cycle
    run.report.cycle = dispatcherstate.update(project.paths, finish)
    return run.report


def readings_ended(project: Project, report: Optional[CycleReport]) -> bool:
    """harness-usage T§6 "Waking up": whether the dispatch step of the last cycle (``report``, None when it failed)
    asked for usage readings that have all ended. A cycle without a completed dispatch step never counts: the requests
    of an earlier one would end every wait."""
    if report is None or "dispatch" not in report.steps or "dispatch" in report.errors:
        return False
    return usage.requested(project) and not usage.pending(project)


def wait_next_cycle(project: Project, actor: cards.DispatcherActor, report: Optional[CycleReport],
                    next_title: float = 0.0) -> float:
    """Wait ``wait_poll_seconds`` for the next cycle, running the fast steps, until a stop request or until the
    readings the last cycle asked for have ended (``readings_ended``). ``next_title`` spaces the extra fast steps of
    title work that stays due, across waits; returns its new value."""
    started = clock.monotonic()
    fast_started = started
    while True:
        deadline = started + turbo.poll_interval(project, "wait_poll_seconds")
        if fastpoll.needs_dispatcher_cycle(project):
            deadline = min(deadline, started + turbo.poll_interval(project, "fast_poll_seconds"))
        if clock.monotonic() >= deadline or dispatcherstate.load(project.paths).stop_requested \
                or readings_ended(project, report):
            break
        clock.sleep(min(1.0, max(0.0, deadline - clock.monotonic())))
        now = clock.monotonic()
        deadline = started + turbo.poll_interval(project, "wait_poll_seconds")
        if fastpoll.needs_dispatcher_cycle(project):
            deadline = min(deadline, started + turbo.poll_interval(project, "fast_poll_seconds"))
        fast_due = fast_started + turbo.poll_interval(project, "fast_poll_seconds")
        # fast-poll-indicator T§3: a final window's expiry or a retry does not wait for the next fast step
        due_at = fastpoll_titles.next_due_at(project)
        title_due = due_at is not None and due_at <= time.time() and now >= next_title
        if title_due or (now >= fast_due and now < deadline):
            fast_started = now
            if title_due:
                next_title = now + turbo.poll_interval(project, "fast_poll_seconds")
            _fast_step(project, actor)
    return next_title


def _log_without_project(cwd: Optional[str], err: KankanError) -> None:
    """Log a start failure in the clone's audit log when the clone can still be found; best effort."""
    try:
        from kankan import auditlog
        from kankan.config import discover
        auditlog.append(discover(Path(cwd or os.getcwd())), "dispatcher_error", status=err.status.value,
                        error=err.message)
    except Exception:  # noqa: BLE001 - nothing more can be said
        pass


def main(cwd: Optional[str] = None) -> int:
    """``kankan dispatcher`` (agents T§6.1): exit 0 at once when another dispatcher runs; otherwise hold
    ``dispatcher.lock`` and a new lease, and run a cycle every ``wait_poll_seconds`` until ``stop_requested``. A
    binding, board-version or list error stops it with ``FATAL_EXIT`` and alert A1 (A4 for a binding taken over);
    another failure posts A2 and lets the supervisor restart it."""
    from kankan.project import Project
    try:
        project = Project.open(cwd or os.getcwd())
    except KankanError as err:
        # a configuration of another version (BoardVersionError) or any other configuration problem at start: not
        # restarted by the supervisor; without a project no alert can be posted, so the pane and the log say it
        print(messages.DISPATCHER_STOPPED.format(status=err.status.value, error=err.message), flush=True)
        _log_without_project(cwd, err)
        if err.status in (Status.CONFIG_ERROR, Status.USAGE_ERROR):
            return FATAL_EXIT
        return 2
    fd = acquire_singleton(project.paths)
    if fd is None:
        project.log("dispatcher_already_running")
        return 0
    try:
        write_proc(project)
        actor = occupy_lease(project)
        project.log("dispatcher_started", pid=os.getpid())
        next_title = 0.0
        while True:
            if dispatcherstate.load(project.paths).stop_requested:
                project.log("dispatcher_stopped")
                return 0
            report: Optional[CycleReport] = None
            try:
                report = cycle(project, actor)
            except KankanError as err:
                if err.status not in (Status.NETWORK_ERROR, Status.TRELLO_ERROR):
                    raise
                # agents T§6.1: only a binding, board-version or list error stops the dispatcher; the board being
                # unreachable is retried at the next poll (an exit would make the supervisor give up in a minute)
                if fastpoll.windows(project):
                    fastpoll.failed(project, err)
                project.log("dispatcher_cycle_failed", status=err.status.value, error=err.message)
            next_title = wait_next_cycle(project, actor, report, next_title)
    except KankanError as err:
        project.log("dispatcher_error", status=err.status.value, error=err.message)
        print(messages.DISPATCHER_STOPPED.format(status=err.status.value, error=err.message), flush=True)
        if err.status in (Status.CONFIG_ERROR, Status.USAGE_ERROR):
            kind = "registry_lost" if "board_registry" in (err.data or {}) else "launcher_stopped"
            alerts.post(project, kind, err.message, instance="dispatcher")
            return FATAL_EXIT
        alerts.post(project, "launcher_failed", err.message, instance="dispatcher")
        return 2
    except Exception as err:
        alerts.post(project, "launcher_failed", alerts.problem_of(err), instance="dispatcher")
        raise
    finally:
        os.close(fd)
