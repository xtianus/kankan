"""Construction of the phase setting cards (agents technical §3.1, §3.4, §3.6): cards created with their seeds, checklists kept in step with the configuration and the
adapters' catalogs, withdrawn ticks replaced, and the seeds of ``kankan up`` ticked, with the switch of every harness
(harness-enable T§6).

The construction runs under ``settings-construction.lock`` with short project-lock holds, and marks each card it
builds in ``construction`` so that the judgement does not evaluate a half-built card."""

from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from typing import (TYPE_CHECKING, Any, Callable, Collection, ContextManager, Iterable, Literal, Mapping, Optional,
                    Sequence, Union)

from kankan.adapters import Adapter, program, program_harnesses
from kankan.boardreader import LIVE
from kankan.checklists import position_above
from kankan.config import FileLockTimeout, file_lock, project_lock
from kankan.errors import KankanError, Status
from kankan.trello import Card, CheckItem, Checklist
from kankan import boardconfig, boardsettings, fastpoll_titles, messages, settingtree
from kankan.boardconfig import KEYS, OPTIONAL_KEYS, PARTNERS, PHASES, TEAMREVIEW, TITLES, CardSpec
from kankan.model_catalog import AgentType, moved_type

if TYPE_CHECKING:
    from kankan.project import Project

POS_STEP = 1024

# what a synchronization wrote on a checklist: nothing, only its layout (options added or removed, the choice kept),
# or the path of a type kankan chose (setting-confirmation T§3)
Written = Literal["none", "layout", "path"]


def _effective_names(project: Project, cards: Collection[Card]) -> dict[str, str]:
    """The logical names of ``cards``: raw titles with any owned fast-poll indicator projected away."""
    return fastpoll_titles.effective_names(cards, fastpoll_titles.view(project))


def _titled_card(project: Project, cards: Collection[Card], title: str) -> Optional[Card]:
    """The first open card whose logical name is ``title``."""
    effective = _effective_names(project, cards)
    return next((card for card in cards if effective.get(card.id, card.name) == title and not card.closed), None)


def _quiet(_text: str) -> None:
    pass


def construction_lock(project: Project, *, blocking: bool = True) -> ContextManager[None]:
    """``settings-construction.lock``, reentrant within one process: ``kankan up`` holds it from the save of its
    configuration to the end of the construction, so that an overlapping ``up`` cannot save between the two. Without
    ``blocking`` (the tree step, setting-tree T§4) a busy lock raises ``FileLockTimeout`` at once."""
    path = project.paths.kankan_dir / "settings-construction.lock"
    if blocking:
        return file_lock(path, what="settings construction lock")
    return file_lock(path, timeout=0, what="settings construction lock")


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
    effective = _effective_names(project, read.cards)
    present = {effective.get(card.id, card.name) for card in read.cards if not card.closed}
    return [TITLES[key] for key in KEYS
            if not (key in PHASES and not specs[key].seeds) and TITLES[key] not in present]


def apply_seeds(project: Project, agents_cfg: Mapping[str, Any], teamreview: Optional[list[AgentType]], *,
                partners: Optional[list[AgentType]] = None, named: Collection[str] = (),
                say: Callable[[str], None] = _quiet, progress: Callable[[str], None] = _quiet) -> list[str]:
    """``kankan up`` (agents T§3.4): ``agents_cfg`` is the configuration ``up`` saved in ``config.json`` (``project.cfg``
    is brought in step with it); a missing card is created with the seeds ticked. For the phases in ``named`` (those
    this ``up`` names), the seed of each harness of the list is ticked and every other harness disabled.
    ``teamreview`` None keeps the teammates of `Team Review Agents`; a list ticks them and disables the others.
    ``partners`` does the same for `Partner Agents` (strong-weak T§2). Returns the reports printed with ``say``."""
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
        effective, acks = boardsettings._projection(project, read)
        boardsettings.apply_read(project, read)
        boardsettings.drain_actions(project)
        adapters = boardsettings.adapters_for(project)
        for key in KEYS:
            state = boardsettings.load(project)
            spec = boardsettings.specs(project, state, adapters)[key]
            if key in PHASES and not spec.seeds:
                continue  # the phase is not configured yet
            cards = [card for card in read.cards
                     if effective.get(card.id, card.name) == TITLES[key] and not card.closed]
            if len(cards) > 1:
                continue  # invalid user choices are not repaired by guessing
            current = boardconfig.in_force(state, spec)
            wanted = dict(current)
            supplied = key in named
            if supplied:
                wanted = dict(spec.seeds)
            chosen_types = optional.get(key) if key in OPTIONAL_KEYS else None
            if chosen_types is not None:
                chosen = {agent_type.harness: agent_type.name for agent_type in chosen_types}
                wanted = {harness: chosen.get(harness) for harness in spec.seeds}
                supplied = True
            _build(project, list_id, spec, cards[0] if cards else None, current, wanted, report, progress,
                   adapters=adapters, supplied=supplied, title_acks=acks)
        read = project.board.settings_cards(list_id, LIVE)
        boardsettings.apply_read(project, read)
        boardsettings.tree_step(project, read)  # converts the flat checklists (setting-tree T§6)
        boardsettings.ensure_alerts_members(project, read)
        boardsettings.drain_actions(project)
    return reports


def _build(project: Project, list_id: str, spec: CardSpec, existing: Optional[Card], current: Mapping[str, Optional[str]],
           wanted: Mapping[str, Optional[str]], report: Callable[[str], None], progress: Callable[[str], None], *,
           adapters: Mapping[str, Adapter], supplied: bool = False, title_acks: Optional[Mapping[str, Any]] = None) -> None:
    """Create or update the card of ``spec``. When ``supplied`` (this ``up`` names its values), the checklists are
    brought to ``wanted`` from their actual ticks, also on a card not judged yet whose value in force is the seed
    just saved; otherwise only a ``wanted`` value other than the value in force is ticked. A ``wanted`` None disables
    the harness."""
    key = spec.key
    with project_lock(project.paths):
        state = boardsettings.load(project)
        creating = existing is None or bool(state.construction.get(key, {}).get("creating"))
        state.construction[key] = {"card_id": existing.id if existing else None, "creating": creating}
        boardsettings._save(project, state)
    if existing is None:
        progress(messages.SETTINGS_PROGRESS_CREATING.format(title=spec.title))
        card = project.trello._write_once(
            lambda: project.trello.create_card(list_id, spec.title, _help(spec), pos="bottom"),
            lambda: _titled_card(project, project.board.settings_cards(list_id, LIVE).cards, spec.title))
    else:
        card = existing
        from kankan import cardsections
        # setting-tree T§5: older boards get the tree's help text
        if cardsections.normalize_help(existing.desc) != cardsections.normalize_help(_help(spec)):
            project.trello.set_card_desc(card.id, _help(spec))
    wrote = False
    replaced: set[str] = set()  # setting-confirmation T§3: the checklists whose path is written here, not chosen there
    with project_lock(project.paths):
        state = boardsettings.load(project)
        state.construction[key] = {"card_id": card.id, "creating": creating}
        if existing is None and boardconfig.activity(card.last_activity) is not None:
            state.cards.setdefault(card.id, {})["confirm"] = boardconfig.new_confirm(key, card.last_activity)
        boardsettings._save(project, state)
    ticked: dict[str, Optional[str]] = {}
    for harness in _creation_order(spec.harnesses):
        checklists = [c for c in card.checklists if c.name == harness]
        if len(checklists) > 1:
            continue
        new = creating or not checklists
        if existing is not None and not checklists:
            progress(messages.SETTINGS_PROGRESS_CHECKLIST.format(harness=harness, title=spec.title))
        checklist = checklists[0] if checklists else project.trello.create_checklist(
            card.id, harness, pos=_creation_position(card, harness))
        target = wanted.get(harness)
        tree = spec.tree(harness)
        texts, synced = _sync_checklist(project, card.id, checklist, tree, current.get(harness),
                                        spec.seeds.get(harness), target, adapters=adapters, creating=new,
                                        leaving=harness in spec.leaving)
        wrote = wrote or synced != "none"
        if synced == "path":
            replaced.add(checklist.id)
        for text in texts:
            report(text)
        if not new and (supplied or target != current.get(harness)):
            def announce(target: Optional[str] = target, harness: str = harness) -> None:
                if target is None:
                    progress(messages.SETTINGS_PROGRESS_UNTICKING.format(harness=harness, title=spec.title))
                else:
                    progress(messages.SETTINGS_PROGRESS_TICKING.format(item=target, title=spec.title))
            written = _tick(project, card.id, checklist, tree, target, announce)
            wrote = wrote or written
            if written:
                replaced.add(checklist.id)
            if written or target != current.get(harness):
                ticked[harness] = target
    for harness in spec.absent:  # nothing is created for it; what it has is disabled when `up` leaves it out
        checklists = [c for c in card.checklists if c.name == harness]
        if wanted.get(harness) is not None or not (supplied or harness in spec.leaving):
            continue
        written = len(checklists) == 1 and _tick(project, card.id, checklists[0], boardsettings.NO_TREE, None)
        if written:
            wrote = True
            replaced.add(checklists[0].id)
        if supplied and (written or current.get(harness) is not None):
            ticked[harness] = None
    with project_lock(project.paths):
        state = boardsettings.load(project)
        boardsettings.mark_switched(state, spec)
        if ticked:
            record = state.settings.setdefault(key, {})
            old = boardconfig.in_force(state, spec)
            record["value"] = {**record.get("value", {}), **ticked}
            applied = boardconfig.applied_text(old, ticked, key)
            if applied:
                ident = boardconfig.fingerprint([card.id, "seed", record.get("revision", 0), ticked])
                state.pending.append(dataclasses.asdict(boardconfig.SettingsAction(
                    ident, "comment", card.id, record.get("revision", 0), applied)))
        state.construction.pop(key, None)
        boardsettings._save(project, state)
    if wrote:
        activity = (boardsettings.tree_user_activity(project, existing, state.trees, spec.title, title_acks=title_acks)
                    if existing is not None else _now_activity(project, card.id))
        boardsettings.record_tree(project, card.id, activity, replaced)
    if existing is None:
        shown = boardconfig.display({h: wanted.get(h) for h in spec.harnesses}, key)
        report(messages.SETTINGS_CREATED.format(title=spec.title, values=shown))
        return
    if any(ticked.values()):
        report(messages.SETTINGS_TICKED.format(title=spec.title, values=boardconfig.display(ticked, key)))
    disabled = [f"`{harness}`" for harness, target in ticked.items() if target is None]
    if disabled:
        report(messages.SETTINGS_DISABLED.format(title=spec.title, harnesses=", ".join(disabled)))


def _creation_order(harnesses: Iterable[str]) -> list[str]:
    """The order in which the checklists of a card are written: that of ``harnesses``, except that the harness that
    defines a program comes before the ones inheriting it (agy-quota-groups F§3)."""
    order = list(harnesses)
    for harness in tuple(order):
        main = program(harness)
        if main != harness and main in order and order.index(main) > order.index(harness):
            order.remove(main)
            order.insert(order.index(harness), main)
    return order


def _creation_position(card: Card, harness: str) -> Optional[float]:
    """Where a missing checklist is created: directly above those the card already has for the harnesses inheriting
    ``harness`` (agy-quota-groups F§3), otherwise None, the bottom of the card."""
    if program(harness) != harness:
        return None
    above = (position_above(card, other) for other in program_harnesses(harness)[1:])
    return min((pos for pos in above if pos is not None), default=None)


def _help(spec: CardSpec) -> str:
    """The description of a setting card (setting-tree T§5, setting-confirmation T§3, harness-enable T§6), with the line
    of the Devin levels on a card that has a ``devin`` checklist (devin-harness T§6)."""
    text = {TEAMREVIEW: messages.SETTINGS_TEAMREVIEW_HELP, PARTNERS: messages.SETTINGS_PARTNERS_HELP}.get(
        spec.key, messages.SETTINGS_HELP)
    text = f"{text} {messages.SETTINGS_HELP_SWITCH} {messages.SETTINGS_HELP_CONFIRM}"
    return f"{text}\n\n{messages.SETTINGS_HELP_DEVIN}" if "devin" in spec.harnesses else text


def _now_activity(project: Project, card_id: str) -> str:
    """The activity of a card kankan just created: nobody else has touched it."""
    card = project.board.card(card_id, LIVE)
    return card.last_activity if card else ""


def _fresh(project: Project, card_id: str, checklist: Checklist) -> Checklist:
    card = project.board.card(card_id, LIVE)
    return next((c for c in card.checklists if c.id == checklist.id), checklist) if card else checklist


def _tick(project: Project, card_id: str, checklist: Checklist, tree: settingtree.Tree, target: Optional[str],
          announce: Callable[[], None] = lambda: None) -> bool:
    """Setting-tree T§7 "Seeds": write the ticked switch with the complete path of ``target``, or the unticked switch
    for ``None``; the other items are deleted. The checklist is read again first, so items added by ``_sync_checklist``
    are seen. ``announce`` runs once before the first write; returns whether anything was written."""
    fresh = _fresh(project, card_id, checklist)
    ops = settingtree.edits(fresh.items, _wanted_layout(checklist.name, tree, target), tick_path=True)
    if ops:
        announce()
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
    if target in tree.offered:
        boardsettings.remember_path(project, card_id, checklist.name, target, [item for _, item in tree.path_of(target)])
    return bool(ops)


def _wanted_layout(harness: str, tree: settingtree.Tree, wanted: Optional[str]) -> settingtree.Layout:
    """harness-enable T§6: the path of ``wanted``, the first level when it is not offered, disabled for None."""
    target: boardsettings.Target = wanted if wanted is None or wanted in tree.offered else boardsettings.OPEN
    return boardsettings.tree_layout(harness, tree, target)


def _sync_checklist(project: Project, card_id: str, checklist: Checklist, tree: settingtree.Tree,
                    current: Optional[str], seed: Optional[str], wanted: Optional[str], *,
                    adapters: Mapping[str, Adapter], creating: bool, leaving: bool = False) -> tuple[list[str], Written]:
    """Agents F§4.6 with setting-tree T§7 and harness-enable T§6: a new checklist gets the complete path of ``wanted``
    (the unticked switch alone for ``None``); one whose switch is unticked, or of a ``leaving`` harness, is brought to
    the unticked switch alone; a complete path whose type is no longer offered is replaced by the path of the value in
    force when still offered, otherwise the seed's, and commented without mentions (the new path's items are ticked
    before the old ones are deleted, so an interrupted run resumes); a type that another harness of the program offers
    now (``moved_type`` in ``adapters``) is told so before rewriting, also when no value is left to write
    (agy-quota-groups T§4); an incomplete or empty one is brought to its
    layout, which drops withdrawn options and shows new ones. A flat checklist is left to the tree step (T§6) and an
    invalid one alone. Returns the reports and what was written."""
    offered = tree.offered
    harness = checklist.name
    items = settingtree.choice_items(boardsettings.tree_entries(checklist), harness)
    if creating or leaving:
        ops = settingtree.edits(checklist.items, _wanted_layout(harness, tree, None if leaving else wanted),
                                tick_path=True)
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
        if wanted in tree.offered and not leaving:
            boardsettings.remember_path(project, card_id, harness, wanted, [item for _, item in tree.path_of(wanted)])
        return [], "path" if ops else "none"
    read = settingtree.read(tree, boardsettings.tree_entries(checklist), harness, current is not None)
    if read.kind == "disabled":
        ops = settingtree.edits(checklist.items, read.layout)
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
        return [], "layout" if ops else "none"
    ticks = [boardconfig.item_name(name) for name, ticked, _ in sorted(items, key=lambda i: i[2]) if ticked]
    stored = boardsettings.stored_path(project, card_id, checklist.name)
    if current in offered and stored is not None and stored == (current, ticks) and read.type != current:
        # devin-harness T§6 rule 1, a moved path: the checklist still shows the path kankan applied, and the value in
        # force is offered at another one (its cost changed, or a level appeared): written there, without a comment
        ops = settingtree.edits(checklist.items, boardsettings.tree_layout(harness, tree, current), tick_path=True)
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
        boardsettings.remember_path(project, card_id, checklist.name, current, [item for _, item in tree.path_of(current)])
        return [], "path" if ops else "none"
    if read.kind in ("complete", "incomplete", "empty"):
        ops = settingtree.edits(checklist.items, read.layout)
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
        if read.kind == "complete" and read.type is not None:
            boardsettings.remember_path(project, card_id, checklist.name, read.type, [item for _, item in read.path])
        return [], "layout" if ops else "none"
    if read.kind != "invalid":
        return [], "none"
    withdrawn = next((t for t in (current, seed) if t and t not in offered
                      and (settingtree.names_path(t, ticks) or stored == (t, ticks))), None)
    if withdrawn is None:
        path = settingtree.truncated(tree, items)
        if path is None:
            return [], "none"  # a user's error: left to the user
        ops = settingtree.edits(checklist.items, settingtree.layout_of(harness, tree, path))
        boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
        return [], "layout" if ops else "none"
    use_seed = current not in offered
    target = seed if use_seed and seed in offered else (current if not use_seed else None)
    ops = settingtree.edits(checklist.items, boardsettings.tree_layout(harness, tree, target or boardsettings.OPEN),
                            tick_path=True)
    moved = moved_type(withdrawn, adapters)
    if moved is not None:
        text = messages.SETTINGS_MOVED.format(harness=harness, withdrawn=withdrawn, new=moved.name,
                                              other=moved.harness)
        project.trello.comment_once(card_id, text, f"retick-{card_id}-{checklist.id}-{boardconfig.name_hash(withdrawn)}")
    boardsettings.apply_tree_ops(project, card_id, checklist.id, ops)
    if target is not None:
        boardsettings.remember_path(project, card_id, checklist.name, target,
                                    [item for _, item in tree.path_of(target)])
    if moved is not None:
        return [text], "path"
    if target is None:  # neither is offered: the first level leaves the choice to the user
        return [], "path" if ops else "none"
    template = messages.SETTINGS_RETICKED_SEED if use_seed else messages.SETTINGS_RETICKED
    text = template.format(harness=harness, withdrawn=withdrawn, target=target)
    project.trello.comment_once(card_id, text, f"retick-{card_id}-{checklist.id}-{boardconfig.name_hash(withdrawn)}")
    return [text], "path"


def sync_catalog(project: Project, harness: str) -> bool:
    """devin-harness T§6 "Catalog changes": after a reading that changed ``harness``'s models, bring each of its
    setting checklists to the catalog: a moved path is rewritten, a withdrawn value replaced, an incomplete or empty
    tree brought to its new layout. The construction lock is taken without waiting: when busy, nothing is done and the
    dispatcher retries at its next cycle. Returns whether it ran on a readable board."""
    try:
        with construction_lock(project, blocking=False):
            return _sync_catalog(project, harness)
    except FileLockTimeout:
        project.log("catalog_sync_skipped", harness=harness, reason="construction busy")
        return False


def _sync_catalog(project: Project, harness: str) -> bool:
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)
    if not read.list_available:
        return False
    # Not judged first: the checklists still show the old catalog's paths, which the new tree would call invalid.
    state = boardsettings.load(project)
    effective, acks = boardsettings._projection(project, read)
    adapters = boardsettings.adapters_for(project)
    for key, spec in boardsettings.specs(project, state, adapters).items():
        if harness not in spec.harnesses:
            continue
        cards = [card for card in read.cards
                 if effective.get(card.id, card.name) == TITLES[key] and not card.closed]
        checklists = [c for c in cards[0].checklists if c.name == harness] if len(cards) == 1 else []
        if len(checklists) != 1:
            continue
        _, wrote = _sync_checklist(project, cards[0].id, checklists[0], spec.tree(harness),
                                   boardconfig.in_force(state, spec).get(harness), spec.seeds.get(harness), None,
                                   adapters=adapters, creating=False, leaving=harness in spec.leaving)
        if wrote != "none":
            activity = boardsettings.tree_user_activity(project, cards[0], state.trees,
                                                        effective.get(cards[0].id, cards[0].name), title_acks=acks)
            boardsettings.record_tree(project, cards[0].id, activity,
                                      [checklists[0].id] if wrote == "path" else [])
    boardsettings.drain_actions(project)
    return True


def instructions_text(project: Project) -> str:
    """The description of the `Instructions` card (workflow T§18.5): ``cardsections.help_text`` of every harness with
    an adapter and of the effective types."""
    from kankan import cardsections
    types = [agent_type.name for agent_type in boardsettings.effective_types(project)]
    return cardsections.help_text(list(boardsettings.adapters_for(project)), types)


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
    effective = _effective_names(project, read.cards)
    cards = [card for card in read.cards
             if effective.get(card.id, card.name) == boardconfig.INSTRUCTIONS_TITLE and not card.closed]
    if len(cards) > 1:
        return None
    text = instructions_text(project)
    if not cards:
        if not write:
            return messages.INSTRUCTIONS_CARD_MISSING
        project.trello._write_once(
            lambda: project.trello.create_card(list_id, boardconfig.INSTRUCTIONS_TITLE, text, pos="top"),
            lambda: _titled_card(project, project.board.settings_cards(list_id, LIVE).cards,
                                 boardconfig.INSTRUCTIONS_TITLE))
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
    effective = _effective_names(project, read.cards)
    cards = [card for card in read.cards
             if effective.get(card.id, card.name) == messages.ALERTS_TITLE and not card.closed]
    if len(cards) > 1:
        return None
    if not cards:
        if not write:
            return messages.ALERTS_CARD_MISSING
        created = project.trello._write_once(
            lambda: project.trello.create_card(list_id, messages.ALERTS_TITLE, messages.ALERTS_DESC, pos="top"),
            lambda: _titled_card(project, project.board.settings_cards(list_id, LIVE).cards,
                                 messages.ALERTS_TITLE))
        from kankan import notify
        notify.ensure_members(project, created.id, always=True)
        return messages.ALERTS_CARD_CREATED
    if cardsections.normalize_help(cards[0].desc) == cardsections.normalize_help(messages.ALERTS_DESC):
        return None
    if not write:
        return messages.ALERTS_CARD_OUTDATED
    project.trello.set_card_desc(cards[0].id, messages.ALERTS_DESC)
    return messages.ALERTS_CARD_UPDATED


def ensure_global_card(project: Project, *, write: bool, blocking: bool = True) -> Optional[str]:
    """``init``, ``doctor`` and, when the card is missing, the dispatcher (global-pause T§4): create the `Global
    Commands` card just below `Alerts` (at the top without it) or rewrite its description; never moved. Two or more are
    left alone, as for `Alerts`. ``globalcommands.run`` keeps its checklist. A write holds the construction lock, so
    that two processes never create two cards; without ``blocking`` a busy lock raises ``FileLockTimeout``."""
    from kankan import cardsections
    list_id = project.cfg.lists.get("kankan")
    if not list_id:
        return None
    with construction_lock(project, blocking=blocking) if write else nullcontext():
        read = project.board.settings_cards(list_id, LIVE)
        if not read.list_available:
            return None
        effective = _effective_names(project, read.cards)
        opened = sorted((card for card in read.cards if not card.closed), key=lambda card: card.pos)
        cards = [card for card in opened if effective.get(card.id, card.name) == boardconfig.GLOBAL_TITLE]
        if len(cards) > 1:
            return None
        if not cards:
            if not write:
                return messages.GLOBAL_CARD_MISSING
            position = _below_alerts(opened, effective)
            project.trello._write_once(
                lambda: project.trello.create_card(list_id, boardconfig.GLOBAL_TITLE, messages.GLOBAL_DESC, pos=position),
                lambda: _titled_card(project, project.board.settings_cards(list_id, LIVE).cards,
                                     boardconfig.GLOBAL_TITLE))
            return messages.GLOBAL_CARD_CREATED
        if cardsections.normalize_help(cards[0].desc) == cardsections.normalize_help(messages.GLOBAL_DESC):
            return None
        if not write:
            return messages.GLOBAL_CARD_OUTDATED
        project.trello.set_card_desc(cards[0].id, messages.GLOBAL_DESC)
        return messages.GLOBAL_CARD_UPDATED


def _below_alerts(cards: Sequence[Card], effective: Mapping[str, str]) -> Union[str, float]:
    """The position between the uppermost `Alerts` card and the card after it; ``cards`` are open and sorted."""
    index = next((i for i, card in enumerate(cards)
                  if effective.get(card.id, card.name) == messages.ALERTS_TITLE), None)
    if index is None:
        return "top"
    if index + 1 == len(cards):
        return cards[index].pos + 65536
    return (cards[index].pos + cards[index + 1].pos) / 2
