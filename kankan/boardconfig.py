"""Pure judgement of the phase setting cards and the other cards of the ``kankan`` list (agents technical §3.1–§3.3,
workflow technical §4.4): it evaluates immutable Trello reads without
I/O or local time and returns the new state with the feedback to post.

A setting card has one checklist per harness: a phase card one per harness configured for the phase, ``Team Review
Agents`` and ``Partner Agents`` one per harness with an adapter. The items are agent type names. The **value in
force** of a card is, per harness, the type of its last valid judgement (``None`` on an optional card: not a teammate,
not a partner); a harness without one uses its seed (agents T§3.5).

Each checklist is a choice tree (setting-tree T§2, ``kankan.settingtree``): a complete path names the type, an
incomplete or empty one is a choice in progress that keeps the value in force (``none`` for an empty checklist on an
optional card). A ``flat`` checklist, with the full-type items of the earlier layout, keeps the one-tick rules on
those items until the tree step converts it (setting-tree T§6)."""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Collection, Mapping, NamedTuple, Optional, Sequence

from kankan import clock
from kankan.trello import Card, SettingsRead
from kankan import messages, settingtree

PHASES: tuple[str, ...] = ("analysis", "impl", "review", "integration")
TEAMREVIEW = "teamreview"
PARTNERS = "partners"  # strong-weak T§2
KEYS: tuple[str, ...] = PHASES + (TEAMREVIEW, PARTNERS)
# the cards that allow a checklist without a tick: one type per harness at most, seeded only by their own assignment
OPTIONAL_KEYS: tuple[str, ...] = (TEAMREVIEW, PARTNERS)
TITLES = {"analysis": "Analysis Agents", "impl": "Implementation Agents", "review": "Review Agents",
          "integration": "Integration Agents", TEAMREVIEW: "Team Review Agents", PARTNERS: "Partner Agents"}
BY_TITLE = {title: key for key, title in TITLES.items()}
# workflow T§4.4: the cards kankan maintains at the top of the list, recognized by name, never settings
INSTRUCTIONS_TITLE = "Instructions"
ALERTS_TITLE = "Alerts"
LOGIN_TITLE = "Login"
RESERVED = {ALERTS_TITLE: "alerts", INSTRUCTIONS_TITLE: "instructions", LOGIN_TITLE: "login"}
CONTROL_PREFIX = "Integration "  # control cards `Integration <branch>` of the branches kankan owns (workflow T§15.6)
SETTLE_SECONDS = 10  # a card is judged only when its last activity is at least this old (agents F§4.3)

TREE_FIELDS = ("user_activity", "own_activity", "own_fp")

class UserTick(NamedTuple):
    """A board member's tick or untick of a check item, from the card's history (setting-confirmation T§1)."""
    id: str
    date: str
    checklist_id: str


# setting-confirmation T§1: per card whose history was asked for, the members' ticks since its cursor, or None when the
# read failed; a card that was not asked for is absent
Evidence = Mapping[str, Optional[Sequence[UserTick]]]

Values = dict[str, Optional[str]]  # harness -> type name; None on an optional card: not a teammate or partner


@dataclass(frozen=True)
class CardSpec:
    """What a setting card must hold. ``harnesses`` maps each harness that needs a checklist to the type names its
    adapter offers, in checklist order; ``optional`` (``Team Review Agents``, ``Partner Agents``) allows a checklist without a tick;
    ``retiring`` are harnesses removed from the phase whose checklist stays until their holders finish (agents T§3.5):
    it is neither required nor judged. ``seeds`` is what a harness uses before the card was ever valid."""
    key: str
    harnesses: Mapping[str, tuple[str, ...]]
    seeds: Mapping[str, Optional[str]]
    optional: bool = False
    retiring: tuple[str, ...] = ()
    # devin-harness T§6: for a harness whose adapter names its models, each offered type's raw value at each of its
    # ``levels``; a harness absent from both is a tree of the four levels of ``settingtree.LEVELS``
    parts: Mapping[str, Mapping[str, tuple[str, ...]]] = field(default_factory=dict)
    levels: Mapping[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def title(self) -> str:
        return TITLES[self.key]

    def tree(self, harness: str) -> settingtree.Tree:
        """The choice tree of the checklist of ``harness``."""
        return settingtree.Tree.of(self.harnesses[harness], self.parts.get(harness),
                                   self.levels.get(harness, settingtree.LEVELS))


@dataclass
class SettingsAction:
    """Feedback to post on a card, by the feedback journal (``boardsettings.drain_actions``). ``id`` is the comment's
    op-id for ``comment`` actions."""
    id: str
    kind: str  # comment, add_error, remove_error, prune
    card_id: str
    revision: int
    text: str = ""
    mention: bool = True  # False: the comment reports no problem, so nobody is mentioned while the card has `Error`


@dataclass
class SettingsState:
    """``board-settings.json``. ``settings``: per key, the judged card (``card_id``, ``fingerprint``, ``revision``,
    ``invalid``) and the value in force (``value``). ``cards``: per card, its judgement (``key``, ``structural``
    problems, ``probes``: rejected model checks per harness, ``invalid``), who set its ``Error`` and ``confirm``, the
    cursor of the members' ticks already answered (setting-confirmation T§2). ``retiring``: per
    phase, the harnesses whose checklist is deleted once no holder of theirs remains. ``limit_episodes``: per harness,
the active usage-limit episode of the model checks (claude-model-checks T§3: ``id``, ``contributors``, ``cause``,
``reset``, ``alert``), numbered by ``limit_counter``. ``trees``: per card, the activity left by kankan's own tree
writes (setting-tree T§3: ``user_activity``, ``own_activity``, ``own_fp``), so they never delay the judgement."""
    settings: dict[str, Any] = field(default_factory=dict)
    cards: dict[str, Any] = field(default_factory=dict)
    pending: list[dict[str, Any]] = field(default_factory=list)
    last_date: Optional[str] = None
    last_fast_read: Optional[float] = None
    construction: dict[str, dict[str, Any]] = field(default_factory=dict)
    list_available: bool = True
    members_done: list[str] = field(default_factory=list)  # workflow T§20.1: kankan-list cards given members
    retiring: dict[str, list[str]] = field(default_factory=dict)
    limit_episodes: dict[str, Any] = field(default_factory=dict)
    limit_counter: int = 0
    trees: dict[str, Any] = field(default_factory=dict)
    # devin-harness T§5, T§8, T§6: per card key and harness, the model UID of the type in force (``models``) and
    # whether that type was chosen while its model was free (``chosen_free``: ``{"type", "free"}``); per card and
    # harness, the shown path of the value in force as kankan last wrote or judged it complete (``paths``)
    models: dict[str, Any] = field(default_factory=dict)
    chosen_free: dict[str, Any] = field(default_factory=dict)
    paths: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, value: Any) -> SettingsState:
        if not isinstance(value, dict):
            raise ValueError("settings state must be an object")
        state = cls(**{k: v for k, v in value.items() if k in {f.name for f in dataclasses.fields(cls)}})
        # a damaged episode record is only dropped: the next model checks rebuild it (claude-model-checks T§3)
        if not isinstance(state.limit_episodes, dict):
            state.limit_episodes = {}
        state.limit_episodes = {h: e for h, e in state.limit_episodes.items()
                                if isinstance(e, dict) and isinstance(e.get("id"), str)
                                and isinstance(e.get("contributors"), list)}
        if type(state.limit_counter) is not int or state.limit_counter < 0:
            state.limit_counter = 0
        # a malformed tree record is only dropped: the card is then judged by its own date (setting-tree T§3)
        if not isinstance(state.trees, dict):
            state.trees = {}
        state.trees = {card_id: entry for card_id, entry in state.trees.items()
                       if isinstance(entry, dict) and all(isinstance(entry.get(k), str) for k in TREE_FIELDS)
                       and activity(entry["user_activity"]) is not None and activity(entry["own_activity"]) is not None}
        for name in ("settings", "cards", "construction", "retiring", "models", "chosen_free", "paths"):
            if not isinstance(getattr(state, name), dict):
                raise ValueError(f"invalid {name}")
        if not isinstance(state.pending, list) or not isinstance(state.members_done, list):
            raise ValueError("invalid settings state")
        for key, record in state.settings.items():
            if not isinstance(record, dict):
                raise ValueError("invalid settings record")
            value = record.get("value", {})
            if not isinstance(value, dict) or not all(
                    isinstance(h, str) and (t is None or isinstance(t, str)) for h, t in value.items()):
                raise ValueError("invalid value in force")
            if "revision" in record and (type(record["revision"]) is not int or record["revision"] < 0):
                raise ValueError("invalid revision")
        for record in state.cards.values():
            if not isinstance(record, dict) or not isinstance(record.get("probes", {}), dict) \
                    or not isinstance(record.get("structural", []), list):
                raise ValueError("invalid card record")
            if "confirm" in record and not _valid_confirm(record["confirm"]):
                del record["confirm"]  # only dropped: the next read starts a new baseline
        for harnesses in state.retiring.values():
            if not isinstance(harnesses, list) or not all(isinstance(h, str) for h in harnesses):
                raise ValueError("invalid retiring harnesses")
        for intent in state.construction.values():
            if not isinstance(intent, dict) or (intent.get("card_id") is not None and not isinstance(intent["card_id"], str)):
                raise ValueError("invalid construction intent")
        for action in state.pending:
            if not isinstance(action, dict) or not all(isinstance(action.get(k), str) for k in ("id", "card_id", "kind")) \
                    or type(action.get("revision")) is not int:
                raise ValueError("invalid pending action")
        if state.last_fast_read is not None and (type(state.last_fast_read) not in (int, float)
                                                 or not math.isfinite(state.last_fast_read)):
            raise ValueError("invalid poll reservation")
        if state.last_date is not None and activity(state.last_date) is None:
            raise ValueError("invalid response date")
        return state


@dataclass
class Evaluation:
    values: dict[str, Values]
    state: SettingsState
    actions: list[SettingsAction]


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":")).encode()).hexdigest()[:24]


def name_hash(name: str) -> str:
    """The name hash of workflow T§4.4's op-ids."""
    return hashlib.sha1(name.encode()).hexdigest()[:8]


def activity(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def _valid_confirm(entry: Any) -> bool:
    """Whether ``entry`` is a usable ``confirm`` record (setting-confirmation T§2)."""
    return (isinstance(entry, dict) and isinstance(entry.get("key"), str) and activity(entry.get("since")) is not None
            and isinstance(entry.get("seen"), list) and isinstance(entry.get("replaced"), dict)
            and all(activity(date) is not None for date in entry["replaced"].values())
            and "covered" in entry and (entry["covered"] is None or isinstance(entry["covered"], str)))


def new_confirm(key: str, since: str) -> dict[str, Any]:
    """A ``confirm`` record that starts at ``since``: earlier ticks are never answered (setting-confirmation T§2)."""
    return {"key": key, "since": since, "seen": [], "covered": None, "replaced": {}}


def outstanding(entry: Mapping[str, Any], ticks: Sequence[UserTick]) -> list[UserTick]:
    """The ``ticks`` the card's comments have not answered yet: later than the cursor of ``entry`` and than kankan's
    last replacement of their checklist (setting-confirmation T§2)."""
    since = activity(entry["since"])
    result: list[UserTick] = []
    for tick in ticks:
        date, replaced = activity(tick.date), activity(entry["replaced"].get(tick.checklist_id))
        if date is None or since is None or date < since or tick.id in entry["seen"]:
            continue
        if replaced is None or date > replaced:
            result.append(tick)
    return result


def _answered(entry: dict[str, Any], ticks: Sequence[UserTick]) -> None:
    """Move the cursor of ``entry`` past ``ticks``, keeping the IDs of its exact date."""
    dates = {tick.id: date for tick in ticks if (date := activity(tick.date)) is not None}
    if not dates:
        return
    since, newest = activity(entry["since"]), max(dates.values())
    if since is None or newest >= since:
        kept = entry["seen"] if newest == since else []
        entry["seen"] = sorted({*kept, *(ident for ident, date in dates.items() if date == newest)})
        entry["since"] = newest.isoformat()


def item_name(value: str) -> str:
    return re.sub(r"\s+", "", value)


def display(values: Mapping[str, Optional[str]]) -> str:
    """The value of a card as comments quote it: ```claude-opus55-medium```, ```codex-gpt61sol-high```."""
    shown = [f"`{name}`" for name in values.values() if name]
    return ", ".join(shown) or messages.SETTINGS_NONE


def in_force(state: SettingsState, spec: CardSpec) -> Values:
    """The value in force of each harness of ``spec``: the card's last valid value, otherwise the seed."""
    stored = state.settings.get(spec.key, {}).get("value", {})
    return {harness: stored[harness] if harness in stored else spec.seeds.get(harness) for harness in spec.harnesses}


def _inputs(card: Card, effective_name: Optional[str] = None) -> list[Any]:
    name = effective_name if effective_name is not None else card.name
    return [card.id, name, [[c.name, c.pos, [[i.name, i.state, i.pos] for i in sorted(c.items, key=lambda i: i.pos)]]
                            for c in sorted(card.checklists, key=lambda c: c.pos)]]


def inputs_fingerprint(card: Card, *, effective_name: Optional[str] = None) -> str:
    """The fingerprint of what the judgement reads of ``card``: ``own_fp`` of setting-tree T§3."""
    return fingerprint(_inputs(card, effective_name))


def settled_activity(card: Card, trees: Mapping[str, Any], title_acks: Optional[Mapping[str, Any]] = None, *,
                     effective_name: Optional[str] = None) -> Optional[datetime]:
    """The activity ``card`` is judged by (setting-tree T§3, fast-poll-indicator T§4): its ``last_activity``, or the
    user's activity before kankan's latest applicable tree or title write when the card is unchanged since it."""
    timestamp = activity(card.last_activity)
    if timestamp is None:
        return timestamp
    fp = inputs_fingerprint(card, effective_name=effective_name)
    candidates: list[tuple[datetime, datetime]] = []
    for entry, exact in ((trees.get(card.id), False), ((title_acks or {}).get(card.id), True)):
        if not isinstance(entry, dict):
            continue
        own = activity(entry.get("own_activity"))
        user = activity(entry.get("user_activity"))
        if own is None or user is None or entry.get("own_fp") != fp:
            continue
        if exact and (timestamp != own or entry.get("raw_title") != card.name):
            continue
        if not exact and timestamp > own:
            continue
        candidates.append((own, user))
    if not candidates:
        return timestamp
    _, user = max(candidates, key=lambda candidate: candidate[0])
    return min(user, timestamp)


def _recent(ticks: Sequence[UserTick], date: datetime) -> bool:
    """Whether a member ticked less than ``SETTLE_SECONDS`` before ``date``, or after it: the read of the cards may be
    older than the read of the history (setting-confirmation T§1)."""
    return any(when is None or (date - when).total_seconds() < SETTLE_SECONDS
               for when in (activity(tick.date) for tick in ticks))


def _schema(spec: CardSpec) -> list[Any]:
    return [spec.optional, sorted(spec.retiring), [[name, list(types)] for name, types in sorted(spec.harnesses.items())]]


def _validate(card: Card, spec: CardSpec) -> tuple[Values, list[str], list[str]]:
    """Agents F§4.2 with setting-tree T§3: the chosen type per harness, the problems, and the harnesses whose
    checklist is a choice in progress (no entry in the chosen values: the value in force stays)."""
    problems: list[str] = []
    chosen: Values = {}
    progress: list[str] = []
    groups: dict[str, list[Any]] = {}
    for checklist in card.checklists:
        groups.setdefault(checklist.name, []).append(checklist)
    for name in groups:
        if name not in spec.harnesses and name not in spec.retiring:
            problems.append(messages.SETTINGS_UNKNOWN_CHECKLIST.format(name=name))
    for harness, offered in spec.harnesses.items():
        matches = groups.get(harness, [])
        if len(matches) != 1:
            template = messages.SETTINGS_MISSING_CHECKLIST if not matches else messages.SETTINGS_DUPLICATE_CHECKLIST
            problems.append(template.format(harness=harness))
            continue
        items = matches[0].items
        tree = settingtree.read(spec.tree(harness),
                                [(item.name, item.state == "complete", item.pos) for item in items], harness)
        if tree.kind == "flat":
            _validate_flat(harness, [item for item in items if "-" in item_name(item.name)], spec, offered, chosen,
                           problems)
        elif tree.kind == "invalid":
            problems.append(tree.problem or messages.SETTINGS_TWO_TICKS.format(harness=harness))
        elif tree.kind == "complete":
            chosen[harness] = tree.type
        elif tree.kind == "empty" and spec.optional:
            chosen[harness] = None
        else:
            progress.append(harness)
    return chosen, problems, sorted(progress)


def _validate_flat(harness: str, items: list[Any], spec: CardSpec, offered: tuple[str, ...], chosen: Values,
                   problems: list[str]) -> None:
    """The one-tick rules of agents F§4.2 on the full-type items of a checklist not converted yet (setting-tree T§6)."""
    ticked = [item for item in items if item.state == "complete"]
    if len(ticked) > 1:
        problems.append(messages.SETTINGS_TWO_TICKS.format(harness=harness))
    elif not ticked:
        if spec.optional:
            chosen[harness] = None
        else:
            problems.append(messages.SETTINGS_NO_TICK.format(harness=harness))
    elif item_name(ticked[0].name) not in offered:
        problems.append(messages.SETTINGS_NOT_OFFERED.format(harness=harness, item=ticked[0].name.strip()))
    else:
        chosen[harness] = item_name(ticked[0].name)


def applied_text(old: Mapping[str, Optional[str]], new: Mapping[str, Optional[str]]) -> Optional[str]:
    """``applied: `<old>` → `<new>`, from the next task`` for the harnesses whose value changed, or None."""
    changes = [messages.SETTINGS_CHANGE.format(old=display({h: old.get(h)}), new=display({h: new[h]}))
               for h in new if old.get(h) != new[h]]
    return messages.SETTINGS_APPLIED.format(changes=", ".join(changes)) if changes else None


def evaluate(read: SettingsRead, state: SettingsState, specs: Mapping[str, CardSpec],
             owned_branches: frozenset[str] = frozenset(), evidence: Optional[Evidence] = None, *,
             effective_names: Optional[Mapping[str, str]] = None,
             title_acks: Optional[Mapping[str, Any]] = None) -> Evaluation:
    """Judge the settled cards of the ``kankan`` list (agents T§3.2, workflow T§4.4); no I/O or local clock.
    ``owned_branches`` are the integration branches with an ownership ref: their `Integration <branch>` control cards
    are reserved. ``evidence`` holds the members' ticks of the cards (setting-confirmation T§1): those that change no
    value are answered with an "unchanged" comment."""
    evidence = evidence or {}
    logical_names = effective_names or {}
    state = copy.deepcopy(state)
    actions: list[SettingsAction] = []

    def result() -> Evaluation:
        return Evaluation({key: in_force(state, spec) for key, spec in specs.items()}, state, actions)

    date = read.response_date
    state.list_available = read.list_available
    if not read.list_available or date is None or date.tzinfo is None:
        return result()
    previous = activity(state.last_date) if state.last_date else None
    if previous and date < previous:
        return result()
    state.last_date = date.isoformat()
    groups: dict[str, list[Card]] = {}
    unknown: dict[str, list[Card]] = {}
    reserved: dict[str, list[Card]] = {title: [] for title in RESERVED}
    unsettled: set[str] = set()
    unsettled_names: set[str] = set()
    controls = {CONTROL_PREFIX + branch for branch in owned_branches}
    for card in read.cards:
        logical = logical_names.get(card.id, card.name)
        if card.closed or logical in controls:
            continue
        timestamp = settled_activity(card, state.trees, title_acks, effective_name=logical)
        fresh = timestamp is None or (date - timestamp).total_seconds() < SETTLE_SECONDS \
            or _recent(evidence.get(card.id) or (), date)
        if logical in RESERVED:
            reserved[logical].append(card)
            if fresh:
                unsettled_names.add(logical)
            continue
        key = BY_TITLE.get(logical)
        if key is not None and key not in specs:
            key = None
        (groups if key else unknown).setdefault(key or logical, []).append(card)
        if key and state.cards.get(card.id, {}).get("confirm", {}).get("key") != key:
            state.cards.setdefault(card.id, {})["confirm"] = new_confirm(key, date.isoformat())
        building = any(intent.get("card_id") == card.id for intent in state.construction.values())
        if fresh or building or (key and key in state.construction):
            if key:
                unsettled.add(key)
            else:
                unsettled_names.add(logical)
            old_key = state.cards.get(card.id, {}).get("key")
            if old_key:
                unsettled.add(old_key)

    def action(kind: str, card_id: str, record: dict[str, Any], text: str = "", ident: Optional[str] = None,
               mention: bool = True) -> None:
        revision = record.get("revision", 0)
        ident = ident or fingerprint([card_id, record.get("fingerprint"), revision, kind, text])
        if not any(p.get("id") == ident for p in state.pending):
            entry = SettingsAction(ident, kind, card_id, revision, text, mention)
            state.pending.append(dataclasses.asdict(entry))
            actions.append(entry)

    def card_error(card: Card, key: str, problems: list[str], fp: Optional[str], revision: int,
                   feedback: Optional[str] = None, ident: Optional[str] = None) -> None:
        record = state.cards.setdefault(card.id, {})
        was_invalid = record.get("invalid", False)
        old_fp = record.get("fingerprint")
        record.update(key=key, structural=problems, fingerprint=fp, revision=revision)
        invalid = bool(problems or record.get("probes") or record.get("costs"))
        record["invalid"] = invalid
        # Supersede label actions while preserving ordered, deduplicated feedback.
        state.pending = [a for a in state.pending
                         if a.get("card_id") != card.id or a.get("kind") not in ("add_error", "remove_error")]
        if invalid:
            record.setdefault("error_at", clock.iso(clock.now()))  # `reconcile`: an `Error` older than 7 days
        else:
            record.pop("error_at", None)
        if invalid and not record.get("observed_error"):
            record["owned_error"] = True
            action("add_error", card.id, record)
        elif not invalid and record.get("owned_error"):
            action("remove_error", card.id, record)
        if feedback and (old_fp != fp or was_invalid != invalid):
            action("comment", card.id, record, feedback, ident)

    def confirm(cards: Collection[Card], spec: CardSpec, commented: bool, progress: bool) -> None:
        """Setting-confirmation T§3: settle the members' ticks of the judged ``cards`` of one key. ``commented``: the
        judgement answered them with another comment (or the card is invalid); otherwise they get the "unchanged" one,
        once no checklist is in ``progress``."""
        for card in cards:
            entry = state.cards[card.id]["confirm"]
            ticks = evidence.get(card.id)
            if ticks is None:
                # not read: nothing new, or unknown, and then an answer covers what the history would tell later
                if commented and entry["covered"] != card.last_activity:
                    entry.update(since=date.isoformat(), seen=[])
                continue
            entry["covered"] = card.last_activity
            due = outstanding(entry, ticks)
            if progress and not commented:
                continue
            if due and not commented:
                current = in_force(state, spec)
                names = [c.name for c in sorted(card.checklists, key=lambda c: c.pos) if c.name in current]
                text = messages.SETTINGS_UNCHANGED.format(current=display({name: current[name] for name in names}))
                action("comment", card.id, state.cards[card.id], text,
                       fingerprint([card.id, "unchanged", sorted(tick.id for tick in due)]), mention=False)
            _answered(entry, ticks)

    for key, spec in specs.items():
        if key in unsettled:
            continue
        matches = groups.get(key, [])
        record = state.settings.setdefault(key, {})
        fp = fingerprint([[_inputs(card, logical_names.get(card.id, card.name))
                           for card in sorted(matches, key=lambda c: c.id)], _schema(spec)])
        if record.get("fingerprint") == fp:
            confirm(matches, spec, bool(record.get("invalid")), bool(record.get("progress")))
            continue
        was_invalid = record.get("invalid", False)
        revision = record.get("revision", 0) + 1
        old = in_force(state, spec)
        record.update(fingerprint=fp, revision=revision, card_id=matches[0].id if len(matches) == 1 else None)
        record.pop("progress", None)
        if not matches:
            record["invalid"] = False  # a missing card keeps its value in force (agents T§3.3)
            continue
        if len(matches) > 1:
            record["invalid"] = True
            for card in matches:
                card_error(card, key, [spec.title], fp, revision, messages.SETTINGS_DUPLICATE.format(name=spec.title),
                           f"duplicate-{card.id}-{name_hash(spec.title)}")
            confirm(matches, spec, True, False)
            continue
        card = matches[0]
        new, problems, progress = _validate(card, spec)
        record["invalid"] = bool(problems)
        if progress and not problems:
            record["progress"] = progress
        if problems:
            feedback: Optional[str] = messages.SETTINGS_INVALID.format(problem="; ".join(problems), current=display(old))
        else:
            value = dict(record.get("value", {}))
            value.update(new)
            record["value"] = value
            # devin-harness T§8: a new complete path is judged free or not again from its model's cost
            chosen = state.chosen_free.get(key, {})
            for harness, name in new.items():
                if chosen.get(harness, {}).get("type") != name:
                    chosen.pop(harness, None)
            feedback = applied_text(old, new)
            if feedback is None and was_invalid:
                feedback = messages.SETTINGS_FIXED.format(current=display(new))
            # A rejected model check belongs to the type it rejected: another type in force clears it, a choice in
            # progress does not.
            current = {**old, **new}
            entry = state.cards.setdefault(card.id, {})
            entry["probes"] = {h: probe for h, probe in entry.get("probes", {}).items()
                               if current.get(h) is not None and probe.get("type") == current.get(h)}
        card_error(card, key, problems, fp, revision, feedback)
        confirm(matches, spec, feedback is not None, bool(progress))
    for title, cards in reserved.items():
        reserved_key = RESERVED[title]
        if not (cards or reserved_key in state.settings) or title in unsettled_names:
            continue
        record = state.settings.setdefault(reserved_key, {})
        # An empty group is recorded too, so a card renamed away and back is judged again.
        group_fp = fingerprint(sorted(c.id for c in cards)) if cards else None
        stale = any(state.cards.get(c.id, {}).get("key") != reserved_key for c in cards)
        if not cards:
            record.update(fingerprint=None, invalid=False)
        elif record.get("fingerprint") != group_fp or stale:
            revision = record.get("revision", 0) + 1
            record.update(fingerprint=group_fp, revision=revision, invalid=len(cards) > 1)
            for card in cards:
                state.cards.setdefault(card.id, {})["probes"] = {}
                problems = [title] if len(cards) > 1 else []
                card_error(card, reserved_key, problems, group_fp, revision,
                           messages.SETTINGS_DUPLICATE.format(name=title) if problems else None,
                           f"duplicate-{card.id}-{name_hash(title)}")
    for name, cards in unknown.items():
        if name in unsettled_names:
            continue
        for card in cards:
            record = state.cards.get(card.id, {})
            fp = fingerprint(_inputs(card, logical_names.get(card.id, card.name)))
            card_error(card, name, [name], fp, record.get("revision", 0) + int(record.get("fingerprint") != fp),
                       messages.SETTINGS_UNKNOWN.format(name=name), f"unknown-{card.id}-{name_hash(name)}")
    present = {c.id for c in read.cards
               if not c.closed and logical_names.get(c.id, c.name) not in controls}
    state.trees = {card_id: entry for card_id, entry in state.trees.items() if card_id in present}
    for ident, record in state.cards.items():
        if ident not in present:
            record.pop("confirm", None)
        if ident not in present and record.get("key") not in unsettled:
            record["structural"] = []
            record["probes"] = {}
            record["invalid"] = False
            if record.get("owned_error"):
                action("remove_error", ident, record)
    return result()
