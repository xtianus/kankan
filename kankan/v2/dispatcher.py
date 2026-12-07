"""The dispatcher (agents technical §6): the only process that assigns cards to instances, starts and stops instances,
normalizes cards, routes question cards, maintains control cards and sweeps stale prefixes and `Resume` labels.

``choose_type`` and ``decide`` are pure decisions over a ``workflow.Context``; ``assign`` rechecks them on live data
under the project lock and writes the assignment in one ref transaction."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Mapping, Optional, Union

from kankan.boardreader import max_age
from kankan.errors import KankanError
from kankan.refstore import INSTANCE_PREFIX, RefValue
from kankan.trello import Card, Snapshot
from kankan.v2 import boardsettings, cards, controlcards, ibranches, instances, instancestate, login, notify, workflow
from kankan.v2.model_catalog import AgentType, offered_types, parse_type
from kankan.v2.workflow import Context, InstanceView

if TYPE_CHECKING:
    from kankan.v2.project import Project

CONFLICT = "workflow agents conflict"
UNAVAILABLE = "workflow agent unavailable"
BUSY = "type {type} busy"
MAX_REACHED = "max reached"
NOT_VERIFIED = "not verified"
LOGGED_OUT = "harness logged out"


def _harness_of(name: str) -> str:
    return name.split("-", 1)[0]


def label_types(card: Card, ctx: Context) -> list[AgentType]:
    """The agent types of the card's agent type labels (workflow T§8.1): every label whose name parses as a type of a
    known harness, each once."""
    found: dict[str, AgentType] = {}
    for name in ctx.label_names(card):
        agent_type = ctx.label_type(name)
        if agent_type is not None:
            found.setdefault(agent_type.name, agent_type)
    return list(found.values())


def _allowed(card: Card, phase: str, ctx: Context) -> Union[list[AgentType], str]:
    """Rule 1 of agents T§6.3: the types of the phase the card's `only use` items and implementer label allow, or
    `workflow agents conflict` / `workflow agent unavailable`."""
    record = ctx.records.get(card.id)
    ticks = workflow.only_use(card, phase)
    tick_types = {tick for tick in ticks if "-" in tick}
    tick_harnesses = {tick for tick in ticks if "-" not in tick}
    if len(tick_types) > 1 or len(tick_harnesses) > 1:
        return CONFLICT
    want_type = next(iter(tick_types), None)
    want_harness = next(iter(tick_harnesses), None)
    if want_type and want_harness and _harness_of(want_type) != want_harness:
        return CONFLICT
    label: Optional[AgentType] = None
    if phase == "impl" and ctx.kind(card, record) != "question":
        labelled = label_types(card, ctx)
        if len(labelled) > 1:
            return CONFLICT
        label = labelled[0] if labelled else None
        if label is not None and ((want_type and want_type != label.name)
                                  or (want_harness and want_harness != label.harness)):
            return CONFLICT
    allowed = [agent_type for agent_type in ctx.phase_types.get(phase, [])
               if (want_type is None or agent_type.name == want_type)
               and (want_harness is None or agent_type.harness == want_harness)
               and (label is None or agent_type.name == label.name)]
    return allowed if allowed else UNAVAILABLE


def _in_phase(ctx: Context, phase: str, harness: str) -> list[InstanceView]:
    return [view for view in ctx.instances if view.phase == phase and view.harness == harness]


def _limited(ctx: Context, harness: str) -> bool:
    return any(view.harness == harness and view.launcher_state == "limited" for view in ctx.instances)


def idle_instance(ctx: Context, phase: str, agent_type: AgentType) -> Optional[InstanceView]:
    """The idle, unblocked instance of ``agent_type`` in ``phase`` with the lowest number (agents T§6.4 step 2)."""
    idle = [view for view in _in_phase(ctx, phase, agent_type.harness) if view.type == agent_type.name and view.idle()]
    return min(idle, key=lambda view: int(view.name.rsplit("-", 1)[1]), default=None)


def choose_type(card: Card, phase: str, ctx: Context) -> Union[AgentType, str]:
    """The type that takes ``card`` in ``phase`` (agents T§6.3), or the reason none does: rule 1 (allowed), rule 2
    (can take: no `working` instance of its harness in the phase, none `limited`, harness logged in, check `ok`),
    rule 3 (room: an idle unblocked instance of the type, or fewer instances of its harness in the phase than its
    maximum), rule 4 (preference: in review another harness than the implementer label's, then fewest instances in the
    phase, then the order of `up`)."""
    allowed = _allowed(card, phase, ctx)
    if isinstance(allowed, str):
        return allowed
    takers = []
    logged_out = unverified = False
    for agent_type in allowed:
        if agent_type.harness in ctx.logged_out:
            logged_out = True
        elif ctx.check(agent_type) != "ok":
            unverified = True
        elif _limited(ctx, agent_type.harness) or any(view.working() for view in
                                                       _in_phase(ctx, phase, agent_type.harness)):
            continue
        else:
            takers.append(agent_type)
    if not takers:
        if logged_out:
            return LOGGED_OUT
        if unverified:
            return NOT_VERIFIED
        return UNAVAILABLE if workflow.only_use(card, phase) else BUSY.format(type=allowed[0].name)
    roomy = [agent_type for agent_type in takers if idle_instance(ctx, phase, agent_type) is not None
             or len(_in_phase(ctx, phase, agent_type.harness)) < ctx.maxima.get((phase, agent_type.harness), 1)]
    if not roomy:
        return MAX_REACHED
    implementer = label_types(card, ctx) if phase == "review" else []
    order = [agent_type.name for agent_type in ctx.phase_types.get(phase, [])]

    def preference(agent_type: AgentType) -> tuple[int, int, int]:
        same = int(bool(implementer) and implementer[0].harness == agent_type.harness)
        return same, len(_in_phase(ctx, phase, agent_type.harness)), order.index(agent_type.name)
    return min(roomy, key=preference)


def decide(card: Card, phase: str, ctx: Context) -> Union[AgentType, str]:
    """Eligibility (workflow T§5.4 rules 1–9), then the type rules (rule 10): the type that takes the card, or the
    first reason it waits."""
    reason = workflow.eligibility(card, ctx.records.get(card.id), phase, ctx.snapshot, ctx)
    if reason != workflow.ELIGIBLE:
        return reason
    return choose_type(card, phase, ctx)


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


def instance_views(project: Project, records: Mapping[str, cards.Record], *,
                   restarted: frozenset[str] = frozenset()) -> list[InstanceView]:
    """Every instance of this project (its ref) with its liveness, state and process record, and the records naming
    it (agents T§4, §6.3)."""
    views = []
    blocked_after = project.settings.get("screen_blocked_minutes") * 60
    now = time.time()
    for ref, (oid, _kind, _body) in sorted(project.refs.list_raw(INSTANCE_PREFIX).items()):
        name = ref[len(INSTANCE_PREFIX):]
        try:
            phase, harness, _ = instances.parse_name(name)
            value = project.refs.read_blob(oid)
        except KankanError:
            continue
        try:
            state = instancestate.load_state(project.paths, name)
        except ValueError:
            state = instancestate.InstanceState()
        proc = instances.read_proc(project, name) or {}
        blocked = state.screen_blocked or {}
        since = _wall(blocked.get("since"))
        holds = [card_id for card_id, record in records.items() if record.holder == name]
        views.append(InstanceView(
            name=name, phase=phase, harness=harness, type=str(value.meta.get("type") or ""),
            liveness=instances.liveness(project, name), state=state.state, launcher_state=state.launcher_state,
            gave_up=bool(proc.get("gave_up")), blocked=since is not None and now - since >= blocked_after,
            stop_requested=state.stop_requested, hint=state.assignment_hint is not None, holds=holds,
            assigned=any(records[card_id].held == "assigned" for card_id in holds), restarted=name in restarted,
            ref_oid=oid, idle_since=_wall((state.notes or {}).get("idle_since"))))
    return views


def maxima(agents: Mapping[str, Any]) -> dict[tuple[str, str], int]:
    """(phase, harness) -> the maximum `up` saved for the harness's type (agents T§7.1; default 1)."""
    result: dict[tuple[str, str], int] = {}
    phases = agents.get("phases") if isinstance(agents, Mapping) else None
    for phase, entries in (phases.items() if isinstance(phases, Mapping) else []):
        for entry in entries if isinstance(entries, list) else []:
            name = entry.get("type") if isinstance(entry, Mapping) else None
            if isinstance(name, str) and "-" in name:
                maximum = entry.get("max", 1)
                result[(phase, _harness_of(name))] = maximum if isinstance(maximum, int) and maximum >= 1 else 1
    return result


def context(project: Project, snapshot: Snapshot, raw: Optional[Mapping[str, Union[RefValue, KankanError]]] = None,
            *, restarted: frozenset[str] = frozenset()) -> Context:
    """The facts of one cycle, from ``snapshot`` and the records (``raw``, as ``cards.parse_records`` gives them;
    read now when None): every input of ``eligibility`` and ``choose_type``."""
    records, oids = workflow.parse_records(cards.parse_records(project) if raw is None else raw)
    adapters = boardsettings.adapters_for(project)
    harnesses = sorted({harness for phase in instances.PHASES
                        for harness, _ in boardsettings.configured(project.cfg.agents, phase)})
    offered = [agent_type.name for harness in harnesses if harness in adapters
               for agent_type in offered_types(adapters[harness])]
    wait = max_age(project.settings.get("wait_poll_seconds"))
    members = notify.input_members(project, max_age(project.settings.get("poll_seconds")))
    cfg = project.cfg

    def label_type(name: str) -> Optional[AgentType]:
        if _harness_of(name) not in adapters:
            return None
        try:
            return parse_type(name, adapters)
        except KankanError:
            return None

    def label_branch(card: Card, record: Optional[cards.Record]) -> Optional[str]:
        names = [snapshot.labels[label].name for label in card.label_ids if label in snapshot.labels]
        return ibranches.label_branch(names, record, default=cfg.integration_branch, user=cfg.user_branch,
                                      store=project.refs)[0]

    return Context(
        project=project, snapshot=snapshot, records=records, oids=oids, members=members, harnesses=harnesses,
        offered=offered, control_cards=controlcards.card_ids(project.paths),
        overlaps=workflow.overlaps(project, snapshot, records, label_branch),
        comments=lambda card_id: notify.answers(project, project.board.thread(card_id, wait), wait),
        phase_types={phase: boardsettings.phase_types(project, phase) for phase in instances.PHASES},
        maxima=maxima(cfg.agents), instances=instance_views(project, records, restarted=restarted),
        logged_out=set(login.out(project.paths)), check=lambda agent_type: boardsettings.check_status(project, agent_type),
        label_type=label_type)
