"""Construction of the phase setting cards (agents technical §3.1, §3.4, §3.6): cards created with their seeds, checklists kept in step with the configuration and the
adapters' catalogs, withdrawn ticks replaced, and the seeds of ``kankan up`` ticked.

The construction runs under ``settings-construction.lock`` with short project-lock holds, and marks each card it
builds in ``construction`` so that the judgement does not evaluate a half-built card."""

from __future__ import annotations

import dataclasses
import functools
from typing import TYPE_CHECKING, Any, Callable, Collection, ContextManager, Mapping, Optional

from kankan.boardreader import LIVE
from kankan.config import file_lock, project_lock
from kankan.errors import KankanError, Status
from kankan.trello import Card, CheckItem, Checklist
from kankan import boardconfig, boardsettings, messages
from kankan.boardconfig import KEYS, OPTIONAL_KEYS, PARTNERS, PHASES, TEAMREVIEW, TITLES, CardSpec
from kankan.adapters import adapter_types
from kankan.model_catalog import AgentType

if TYPE_CHECKING:
    from kankan.project import Project

POS_STEP = 1024


def _quiet(_text: str) -> None:
    pass


def construction_lock(project: Project) -> ContextManager[None]:
    """``settings-construction.lock``, reentrant within one process: ``kankan up`` holds it from the save of its
    configuration to the end of the construction, so that an overlapping ``up`` cannot save between the two."""
    return file_lock(project.paths.kankan_dir / "settings-construction.lock", what="settings construction lock")


def ensure(project: Project, *, say: Callable[[str], None] = _quiet) -> list[str]:
    """``doctor``: create the missing setting cards with the values in force, keep their checklists in step with the
    saved configuration and the catalogs, replace withdrawn ticks; no seed is ticked again."""
    return _construct(project, (), {}, say)


def missing_titles(project: Project) -> list[str]:
    """``doctor --no-fix``: the titles of the setting cards ``ensure`` would create, read without writing anything."""
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    if not read.list_available:
        return []
    state = boardsettings.load(project)
    specs = boardsettings.specs(project, state, boardsettings.adapters_for(project))
    present = {card.name for card in read.cards if not card.closed}
    return [TITLES[key] for key in KEYS
            if not (key in PHASES and not specs[key].harnesses) and TITLES[key] not in present]


def apply_seeds(project: Project, agents_cfg: Mapping[str, Any], teamreview: Optional[list[AgentType]], *,
                partners: Optional[list[AgentType]] = None, named: Collection[str] = (),
                say: Callable[[str], None] = _quiet, progress: Callable[[str], None] = _quiet) -> list[str]:
    """``kankan up`` (agents T§3.4): ``agents_cfg`` is the configuration ``up`` saved in ``config.json`` (``project.cfg``
    is brought in step with it); a missing card is created with the seeds ticked and the checklist of a newly
    configured harness with its seed. For the phases in ``named`` (those this ``up`` names), a seed other than the
    value in force is ticked and the other items of its checklist unticked. ``teamreview`` None keeps the teammates
    of `Team Review Agents`; a list ticks them, and ``[]`` clears them. ``partners`` does the same for `Partner
    Agents` (strong-weak T§2). Returns the reports printed with ``say``."""
    project.cfg.agents = dict(agents_cfg)
    return _construct(project, named, {TEAMREVIEW: teamreview, PARTNERS: partners}, say, progress)


def _construct(project: Project, named: Collection[str], optional: Mapping[str, Optional[list[AgentType]]],
               say: Callable[[str], None], progress: Callable[[str], None] = _quiet) -> list[str]:
    """``optional`` maps each optional card (``OPTIONAL_KEYS``) to the types to tick, or None to keep its ticks."""
    reports: list[str] = []

    def report(text: str) -> None:
        reports.append(text)
        say(text)

    list_id = boardsettings.kankan_list(project)
    with construction_lock(project):
        read = project.board.settings_cards(list_id, LIVE)
        if not read.list_available:
            raise KankanError(Status.CONFIG_ERROR, messages.SETTINGS_LIST_UNAVAILABLE)
        boardsettings.apply_read(project, read)
        boardsettings.drain_actions(project)
        adapters = boardsettings.adapters_for(project)
        for key in KEYS:
            state = boardsettings.load(project)
            spec = boardsettings.specs(project, state, adapters)[key]
            if key in PHASES and not spec.harnesses:
                continue  # the phase is not configured yet
            cards = [card for card in read.cards if card.name == TITLES[key] and not card.closed]
            if len(cards) > 1:
                continue  # invalid user choices are not repaired by guessing
            current = boardconfig.in_force(state, spec)
            wanted = dict(current)
            supplied = key in named
            if supplied:
                wanted.update({harness: seed for harness, seed in spec.seeds.items() if seed})
            chosen_types = optional.get(key) if key in OPTIONAL_KEYS else None
            if chosen_types is not None:
                chosen = {agent_type.harness: agent_type.name for agent_type in chosen_types}
                wanted = {harness: chosen.get(harness) for harness in spec.harnesses}
                supplied = True
            _build(project, list_id, spec, cards[0] if cards else None, current, wanted, report, progress,
                   supplied=supplied)
        read = project.board.settings_cards(list_id, LIVE)
        boardsettings.apply_read(project, read)
        boardsettings.ensure_list_members(project, read)
        boardsettings.drain_actions(project)
    return reports


def _build(project: Project, list_id: str, spec: CardSpec, existing: Optional[Card], current: Mapping[str, Optional[str]],
           wanted: Mapping[str, Optional[str]], report: Callable[[str], None], progress: Callable[[str], None], *,
           supplied: bool = False) -> None:
    """Create or update the card of ``spec``. When ``supplied`` (this ``up`` names its values), the checklists are
    brought to ``wanted`` from their actual ticks, also on a card not judged yet whose value in force is the seed
    just saved; otherwise only a ``wanted`` value other than the value in force is ticked."""
    key = spec.key
    known = set(adapter_types(project.main_checkout))
    with project_lock(project.paths):
        state = boardsettings.load(project)
        creating = existing is None or bool(state.construction.get(key, {}).get("creating"))
        state.construction[key] = {"card_id": existing.id if existing else None, "creating": creating}
        boardsettings._save(project, state)
    if existing is None:
        progress(messages.SETTINGS_PROGRESS_CREATING.format(title=spec.title))
        card = project.trello._write_once(
            lambda: project.trello.create_card(list_id, spec.title, _help(key), pos="bottom"),
            lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                          if c.name == spec.title and not c.closed), None))
    else:
        card = existing
    with project_lock(project.paths):
        state = boardsettings.load(project)
        state.construction[key] = {"card_id": card.id, "creating": creating}
        boardsettings._save(project, state)
    ticked: dict[str, Optional[str]] = {}
    for harness, offered in spec.harnesses.items():
        checklists = [c for c in card.checklists if c.name == harness]
        if len(checklists) > 1:
            continue
        new = creating or not checklists
        if existing is not None and not checklists:
            progress(messages.SETTINGS_PROGRESS_CHECKLIST.format(harness=harness, title=spec.title))
        checklist = checklists[0] if checklists else project.trello.create_checklist(card.id, harness)
        target = wanted.get(harness)
        for text in _sync_checklist(project, card.id, checklist, offered, current.get(harness), spec.seeds.get(harness),
                                    target, creating=new):
            report(text)
        if not new and (supplied or target != current.get(harness)):
            def announce(target: Optional[str] = target, harness: str = harness) -> None:
                if target is None:
                    progress(messages.SETTINGS_PROGRESS_UNTICKING.format(harness=harness, title=spec.title))
                else:
                    progress(messages.SETTINGS_PROGRESS_TICKING.format(item=target, title=spec.title))
            if _tick(project, card.id, checklist, offered, target, announce) or target != current.get(harness):
                ticked[harness] = target
    with project_lock(project.paths):
        state = boardsettings.load(project)
        if key in PHASES:  # agents T§3.5: a checklist of a removed harness stays until its holders finish
            leaving = {c.name for c in card.checklists if c.name not in spec.harnesses and c.name in known}
            merged = sorted((set(state.retiring.get(key, [])) | leaving) - set(spec.harnesses))
            if merged:
                state.retiring[key] = merged
            else:
                state.retiring.pop(key, None)
        if ticked:
            record = state.settings.setdefault(key, {})
            old = boardconfig.in_force(state, spec)
            record["value"] = {**record.get("value", {}), **ticked}
            applied = boardconfig.applied_text(old, ticked)
            if applied:
                ident = boardconfig.fingerprint([card.id, "seed", record.get("revision", 0), ticked])
                state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(
                    ident, "comment", card.id, record.get("revision", 0), applied)))
        state.construction.pop(key, None)
        boardsettings._save(project, state)
    shown = boardconfig.display({h: wanted.get(h) for h in spec.harnesses})
    if existing is None:
        report(messages.SETTINGS_CREATED.format(title=spec.title, values=shown))
    elif ticked:
        report(messages.SETTINGS_TICKED.format(title=spec.title, values=boardconfig.display(ticked)))


def _help(key: str) -> str:
    return {TEAMREVIEW: messages.SETTINGS_TEAMREVIEW_HELP, PARTNERS: messages.SETTINGS_PARTNERS_HELP}.get(
        key, messages.SETTINGS_HELP)


def _items(checklist: Checklist) -> dict[str, list[CheckItem]]:
    by_name: dict[str, list[CheckItem]] = {}
    for item in checklist.items:
        by_name.setdefault(boardconfig.item_name(item.name), []).append(item)
    return by_name


def _tick(project: Project, card_id: str, checklist: Checklist, offered: tuple[str, ...], target: Optional[str],
          announce: Callable[[], None] = lambda: None) -> bool:
    """Tick ``target`` (created when missing) and untick every other item of the checklist; ``None`` unticks all.
    The checklist is read again first, so items added by ``_sync_checklist`` are seen. ``announce`` runs once before
    the first write; returns whether anything was written."""
    card = project.board.card(card_id, LIVE)
    fresh = next((c for c in card.checklists if c.id == checklist.id), checklist) if card else checklist
    by_name = _items(fresh)
    writes: list[Callable[[], object]] = []
    if target is not None:
        matches = by_name.get(target)
        if matches:
            if matches[0].state != "complete":
                writes.append(lambda: project.trello.set_check_item(card_id, matches[0].id, True))
        else:
            position = (offered.index(target) + 1) * POS_STEP if target in offered else None
            writes.append(lambda: project.trello.create_check_item(checklist.id, target, True, position,
                                                                   card_id=card_id))
    for name, items in by_name.items():
        for index, item in enumerate(items):
            if item.state == "complete" and (name != target or index > 0):
                writes.append(functools.partial(project.trello.set_check_item, card_id, item.id, False))
    if writes:
        announce()
    for write in writes:
        write()
    return bool(writes)


def _sync_checklist(project: Project, card_id: str, checklist: Checklist, offered: tuple[str, ...],
                    current: Optional[str], seed: Optional[str], wanted: Optional[str], *, creating: bool) -> list[str]:
    """Agents F§4.6: add new items unticked (``wanted`` ticked on a new checklist), delete the items no longer
    offered and restore the order. A deleted ticked item with no other tick is replaced first by the value in force
    when still offered, otherwise the seed, and commented without mentions; the tick comes before the delete, so an
    interrupted run resumes."""
    positions = {name: index * POS_STEP for index, name in enumerate(offered, 1)}
    by_name = _items(checklist)
    obsolete = [item for name, items in by_name.items() if name not in positions for item in items]
    withdrawn = [item for item in obsolete if item.state == "complete"]
    kept = any(item.state == "complete" for name, items in by_name.items() if name in positions for item in items)
    reports: list[str] = []
    if withdrawn and not kept:
        use_seed = current not in positions
        target = seed if use_seed else current
        if target is not None and target in positions:
            matches = by_name.get(target)
            if matches:
                project.trello.set_check_item(card_id, matches[0].id, True)
            else:
                by_name[target] = [project.trello.create_check_item(checklist.id, target, True, positions[target],
                                                                    card_id=card_id)]
            template = messages.SETTINGS_RETICKED_SEED if use_seed else messages.SETTINGS_RETICKED
            for item in withdrawn:
                text = template.format(harness=checklist.name, withdrawn=item.name.strip(), target=target)
                project.trello.comment_once(card_id, text, f"retick-{card_id}-{checklist.id}-{item.id}")
                reports.append(text)
    for item in obsolete:
        project.trello.delete_check_item(checklist.id, item.id, card_id=card_id)
    for name, pos in positions.items():
        matches = by_name.get(name)
        if not matches:
            project.trello.create_check_item(checklist.id, name, creating and wanted == name, pos, card_id=card_id)
        else:
            for item in matches:
                if item.pos != pos:
                    project.trello.move_check_item(card_id, item.id, pos)
    return reports


def instructions_text(project: Project) -> str:
    """The description of the `Instructions` card (workflow T§18.5): ``cardsections.help_text`` of the harnesses
    configured in some phase (every harness with an adapter while ``kankan up`` has configured none) and of the
    effective types."""
    from kankan import cardsections
    harnesses = list(dict.fromkeys(harness for phase in PHASES
                                   for harness, _ in boardsettings.configured(project.cfg.agents, phase)))
    types = [agent_type.name for agent_type in boardsettings.effective_types(project)]
    return cardsections.help_text(harnesses or adapter_types(project.main_checkout), types)


def ensure_instructions_card(project: Project, *, write: bool) -> Optional[str]:
    """``init`` and ``doctor`` (workflow T§18.5): create the `Instructions` card at the top of the `kankan` list or
    rewrite its description when it differs after ``normalize_help``; never moved. Two or more are left alone: the
    `kankan` list's evaluation reports the duplicate. With ``write`` false, only report. None when nothing is due or
    the list is unavailable."""
    from kankan import cardsections
    list_id = project.cfg.lists.get("kankan")
    if not list_id:
        return None
    read = project.board.settings_cards(list_id, LIVE)
    if not read.list_available:
        return None
    cards = [card for card in read.cards if card.name == boardconfig.INSTRUCTIONS_TITLE and not card.closed]
    if len(cards) > 1:
        return None
    text = instructions_text(project)
    if not cards:
        if not write:
            return messages.INSTRUCTIONS_CARD_MISSING
        project.trello._write_once(
            lambda: project.trello.create_card(list_id, boardconfig.INSTRUCTIONS_TITLE, text, pos="top"),
            lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                          if c.name == boardconfig.INSTRUCTIONS_TITLE and not c.closed), None))
        return messages.INSTRUCTIONS_CARD_CREATED
    if cardsections.normalize_help(cards[0].desc) == cardsections.normalize_help(text):
        return None
    if not write:
        return messages.INSTRUCTIONS_CARD_OUTDATED
    project.trello.set_card_desc(cards[0].id, text)
    return messages.INSTRUCTIONS_CARD_UPDATED


def ensure_alerts_card(project: Project, *, write: bool) -> Optional[str]:
    """``init`` and ``doctor`` (agents F§10): create the `Alerts` card at the top of the `kankan` list or rewrite its
    description; never moved. Two or more are left alone: the `kankan` list's evaluation reports the duplicate. With
    ``write`` false, only report. None when nothing is due or the list is unavailable."""
    from kankan import cardsections
    list_id = project.cfg.lists.get("kankan")
    if not list_id:
        return None
    read = project.board.settings_cards(list_id, LIVE)
    if not read.list_available:
        return None
    cards = [card for card in read.cards if card.name == messages.ALERTS_TITLE and not card.closed]
    if len(cards) > 1:
        return None
    if not cards:
        if not write:
            return messages.ALERTS_CARD_MISSING
        created = project.trello._write_once(
            lambda: project.trello.create_card(list_id, messages.ALERTS_TITLE, messages.ALERTS_DESC, pos="top"),
            lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                          if c.name == messages.ALERTS_TITLE and not c.closed), None))
        from kankan import notify
        notify.ensure_members(project, created.id)
        return messages.ALERTS_CARD_CREATED
    if cardsections.normalize_help(cards[0].desc) == cardsections.normalize_help(messages.ALERTS_DESC):
        return None
    if not write:
        return messages.ALERTS_CARD_OUTDATED
    project.trello.set_card_desc(cards[0].id, messages.ALERTS_DESC)
    return messages.ALERTS_CARD_UPDATED
