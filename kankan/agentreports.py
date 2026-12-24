"""Cards that no configured agent may ever take (unavailable-agents T§1-T§3): the decision that a card is stuck, the
text of its comment and the dispatcher step that reports it with `Error` and clears it again.

``dispatcher`` is imported inside the functions, as ``limit_reassign.other_types`` does, to avoid an import cycle."""

from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal, Mapping, Optional, Sequence, Union

from kankan import (boardconfig, boardsettings, dispatcherstate, inspector, inspector_publish, instances, labels,
                    messages, model_catalog, normalize, workflow)
from kankan.boardreader import LIVE
from kankan.config import project_lock
from kankan.errors import KankanError
from kankan.trello import Card, Snapshot
from kankan.workflow import Context

if TYPE_CHECKING:
    from kankan.project import Project
    from kankan.refstore import RefValue

CAUSE = "workflow_agents"

# the answer of ``stuck`` when a type it needs cannot be resolved: neither report nor clear
UNKNOWN: Literal["unknown"] = "unknown"


@dataclass(frozen=True)
class Stuck:
    """Why no configured agent may ever take a card (unavailable-agents T§1). ``items`` are the names of the agent
    items the comment speaks of, ``labels`` the card's implementer label names, ``configured`` the phase's types in the
    order of the harnesses, a harness without a usable type appearing as its name (a type always has a `-`)."""

    case: str
    phase: str
    items: tuple[str, ...]
    labels: tuple[str, ...]
    label_types: tuple[str, ...]
    configured: tuple[str, ...]

    @property
    def key(self) -> str:
        """``<phase>-<sha1[:8]>`` over the case and the sorted items, label types and configured types."""
        data = [self.case, sorted(self.items), sorted(self.label_types), sorted(self.configured)]
        return f"{self.phase}-{hashlib.sha1(json.dumps(data).encode()).hexdigest()[:8]}"


def stuck(card: Card, phase: str, ctx: Context) -> Union[Stuck, Literal["unknown"], None]:
    """Whether rule 1 of agents T§6.3 alone keeps every configured type of ``phase`` from ``card``, whatever the
    instances' availability (unavailable-agents T§1): None (not stuck), ``UNKNOWN`` or why."""
    from kankan import dispatcher
    allowed = dispatcher._allowed(card, phase, ctx)
    if not isinstance(allowed, str) or allowed == dispatcher.NO_TYPE:
        return None
    types = ctx.phase_types.get(phase, [])
    resolved = {agent_type.harness: agent_type.name for agent_type in types}
    configured = tuple(resolved.get(harness, harness) for harness in boardsettings.serving(ctx.project, phase))

    ticks = workflow.agent_items(card, phase)
    required = [item for item in ticks if not item.excludes]
    label_names: tuple[str, ...] = ()
    labelled = []
    if phase == "impl" and ctx.kind(card, ctx.records.get(card.id)) != "question":
        labelled = dispatcher.label_types(card, ctx)
        label_names = tuple(name for name in ctx.label_names(card) if ctx.label_type(name) is not None)

    alone = dispatcher.static_types(card, phase, types, None)
    named_items = ticks
    if alone == dispatcher.CONFLICT:
        case, named_items = "items_conflict", required
    elif alone == dispatcher.UNAVAILABLE and required and not any(
            all(item.accepts(agent_type.name) for item in required) for agent_type in types):
        case, named_items = "items_unavailable", required
    elif alone == dispatcher.UNAVAILABLE and ticks:  # without items it only means that no type was resolved
        case = "items_excluded"
    elif len(labelled) > 1:
        case = "labels_conflict"
    elif allowed == dispatcher.CONFLICT:
        case = "label_items"
        named_items = [item for item in ticks if not item.accepts(labelled[0].name)]
    else:
        case = "label_unavailable"
    items = tuple(item.name for item in named_items)

    unresolved = [entry for entry in configured if "-" not in entry]
    wanted = {item.who.split("-", 1)[0] for item in required}
    if case in ("items_unavailable", "label_unavailable"):
        named = wanted | {agent_type.harness for agent_type in labelled}
        if any(not named or entry in named for entry in unresolved):
            return UNKNOWN
    elif case == "items_excluded":  # an excluded harness is excluded whatever its type
        excluded = {item.who for item in ticks if item.excludes}
        if any(entry not in excluded and (not required or entry in wanted) for entry in unresolved):
            return UNKNOWN
    return Stuck(case, phase, items, label_names, tuple(agent_type.name for agent_type in labelled), configured)


def why_text(found: Stuck) -> str:
    """The sentence saying why the card is stuck (unavailable-agents F§3)."""
    both = len(found.labels) > 1  # both forms of one type's label
    template = {"items_conflict": messages.AGENTS_WHY_ITEMS_CONFLICT,
                "items_unavailable": messages.AGENTS_WHY_ITEMS_UNAVAILABLE,
                "items_excluded": messages.AGENTS_WHY_ITEMS_EXCLUDED,
                "labels_conflict": messages.AGENTS_WHY_LABELS_CONFLICT,
                "label_items": messages.AGENTS_WHY_LABELS_ITEMS if both else messages.AGENTS_WHY_LABEL_ITEMS,
                "label_unavailable": messages.AGENTS_WHY_LABELS_UNAVAILABLE if both
                else messages.AGENTS_WHY_LABEL_UNAVAILABLE}[found.case]
    return template.format(items=_quoted(found.items), labels=_quoted(found.labels))


def fix_text(found: Stuck) -> str:
    """The way to fix a stuck card (unavailable-agents F§3), for one ticked item or several."""
    several = len(found.items) > 1
    both = len(found.labels) > 1  # both forms of one type's label
    if both:
        label_items = messages.AGENTS_FIX_LABELS_ITEMS_MANY if several else messages.AGENTS_FIX_LABELS_ITEMS
        label_unavailable = messages.AGENTS_FIX_LABELS_UNAVAILABLE
    else:
        label_items = messages.AGENTS_FIX_LABEL_ITEMS_MANY if several else messages.AGENTS_FIX_LABEL_ITEMS
        label_unavailable = messages.AGENTS_FIX_LABEL_UNAVAILABLE
    template = {"items_conflict": messages.AGENTS_FIX_ITEMS_CONFLICT,
                "items_unavailable": messages.AGENTS_FIX_ITEMS_UNAVAILABLE_MANY if several
                else messages.AGENTS_FIX_ITEMS_UNAVAILABLE,
                "items_excluded": messages.AGENTS_FIX_ITEMS_EXCLUDED_MANY if several
                else messages.AGENTS_FIX_ITEMS_EXCLUDED,
                "labels_conflict": messages.AGENTS_FIX_LABELS_CONFLICT,
                "label_items": label_items,
                "label_unavailable": label_unavailable}[found.case]
    return template.format(card=boardconfig.TITLES[found.phase])


def comment_text(found: Stuck) -> str:
    """The whole comment on a stuck card, without mentions."""
    configured = ", ".join(f"`{entry}`" if "-" in entry else messages.AGENTS_NO_TYPE.format(harness=entry)
                           for entry in found.configured)
    return messages.AGENTS_STUCK.format(phase=messages.PHASE_NAMES[found.phase], why=why_text(found),
                                        configured=configured, fix=fix_text(found))


def _quoted(values: Sequence[str]) -> str:
    return ", ".join(f"`{value}`" for value in values)


def _restricted(card: Card, phase: str, snapshot: Snapshot) -> bool:
    """Whether ``card`` has anything that could restrict it in ``phase``, read without a context."""
    if workflow.agent_items(card, phase):
        return True
    if phase != "impl":
        return False
    names = (snapshot.labels[label].name for label in card.label_ids if label in snapshot.labels)
    return any(model_catalog.TYPE_PATTERN.fullmatch(labels.implementer_label_type(name) or "") for name in names)


def step(project: Project, snapshot: Snapshot, cards_: Sequence[Card], records: Mapping[str, Any],
         raw: Mapping[str, Union[RefValue, KankanError]], store: labels.CauseStore,
         restarted: frozenset[str] = frozenset()) -> None:
    """Report the stuck cards of the phase lists and clear the reports of those no longer stuck (unavailable-agents
    T§2). A Trello or state error of one card is logged and the step goes on with the next one."""
    from kankan import dispatcher
    reported = dict(dispatcherstate.load(project.paths).agents_reported)
    phases = {project.cfg.lists[phase]: phase for phase in instances.PHASES}
    candidates: list[tuple[Card, str]] = []
    for card in cards_:
        record = records.get(card.id)
        if record is not None and record.held:
            continue
        phase = phases[card.list_id]
        if _restricted(card, phase, snapshot):
            candidates.append((card, phase))
    if not candidates and not reported:
        return
    keep: set[str] = set()
    ctx = dispatcher.context(project, snapshot, raw, restarted=restarted) if candidates else None
    for card, phase in candidates:
        assert ctx is not None
        keep.add(card.id)
        try:
            found = stuck(card, phase, ctx)
            if found is None:
                keep.discard(card.id)
            elif found != UNKNOWN:
                _report(project, card, found, reported.get(card.id), ctx, store)
        except KankanError as err:
            project.log("agent_report_failed", card=card.id, error=err.message)
    for card_id in reported:
        if card_id in keep:
            continue
        try:
            labels.clear_label(project, card_id, project.cfg.labels["error"], CAUSE, store)
        except KankanError as err:
            project.log("agent_report_failed", card=card_id, error=err.message)
            continue
        dispatcherstate.update(project.paths, lambda state: state.agents_reported.pop(card_id, None))


def _report(project: Project, card: Card, found: Stuck, entry: Optional[Mapping[str, Any]], ctx: Context,
            store: labels.CauseStore) -> None:
    """One comment per problem: record the report as pending, then add `Error` and the comment from a live read."""
    same = entry is not None and entry["key"] == found.key
    if same and entry is not None and entry["posted"]:
        return
    if inspector_publish.gated(project, card) or workflow.eligibility(
            card, ctx.records.get(card.id), found.phase, ctx.snapshot, ctx) != workflow.ELIGIBLE:
        return  # other reasons come first; an earlier report is kept
    episode = entry["episode"] if same and entry is not None else secrets.token_hex(4)
    pending = {"key": found.key, "episode": episode, "posted": False}
    dispatcherstate.update(project.paths, lambda state: state.agents_reported.__setitem__(card.id, pending))
    error = project.cfg.labels["error"]
    why = why_text(found)
    text = normalize.notifying(project, card.id, comment_text(found))
    op_id = f"agents-{card.id}-{episode}"
    with project_lock(project.paths):
        fresh = project.board.card(card.id, LIVE)
        if fresh is None or fresh.closed or fresh.list_id != card.list_id \
                or project.cfg.labels["hold"] in fresh.label_ids:
            return
        live = stuck(fresh, found.phase, ctx)
        if not isinstance(live, Stuck) or live.key != found.key:
            return
        if error in fresh.label_ids:
            project.trello.comment_once(card.id, text, op_id)
        else:
            labels.set_label(project, card.id, error, CAUSE, store, text, op_id,
                             attribution=inspector.no_agent(f"{CAUSE}: {why}", found.phase), mention=False)
    dispatcherstate.update(project.paths,
                           lambda state: state.agents_reported.__setitem__(card.id, {**pending, "posted": True}))
    project.log("agent_report_posted", card=card.id, phase=found.phase, case=found.case)
