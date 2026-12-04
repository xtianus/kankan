"""Recoverable settings-list/card construction, serialized separately from workflow transactions."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable, Optional

if TYPE_CHECKING:
    from kankan.project import Project

from kankan.boardreader import LIVE
from kankan import boardconfig, boardsettings, cardsections, listnames, messages
from kankan.adapters import adapter_types, combinations
from kankan.config import file_lock, load_config, project_lock, save_config
from kankan.errors import KankanError, Status


def ensure(project: Project, adapters: dict[str, Any], *, say: Callable[[str], None]) -> list[str]:
    reports: list[str] = []
    with file_lock(project.paths.kankan_dir / 'settings-construction.lock', what='settings construction lock'):
        cfg = project.reload_config()
        snap = project.board.snapshot(LIVE)
        from kankan.config import check_registry
        check_registry(cfg, snap.desc)
        existing = snap.lists.get(cfg.settings_list) if cfg.settings_list else None
        if existing and existing.closed:
            project.trello.unarchive_list(existing.id)
        elif existing is None:
            # An interrupted create is adopted by name before making another object.
            match = listnames.find_for_adoption(cfg, snap.lists.values(), 'kankan')
            ident = match.id if match else project.trello.create_list(
                cfg.board_id, cfg.list_prefix + 'kankan', exclude=snap.lists.keys()).id
            with project_lock(project.paths):
                fresh = load_config(project.paths)
                fresh.settings_list = ident
                save_config(project.paths, fresh)
            project.reload_config()
        settings_list = project.cfg.settings_list
        if settings_list is None:  # set just above
            raise KankanError(Status.INTERNAL_ERROR, "the settings list is not configured")
        read = project.board.settings_cards(settings_list, LIVE)
        boardsettings.apply_read(project, read, adapters)
        boardsettings.drain_actions(project)
        specs = boardconfig.schema(adapters, boardconfig.roles(project.paths))
        for key, spec in specs.items():
            name = boardconfig.title(key, spec)
            cards = [card for card in read.cards if card.name == name]
            if len(cards) > 1:
                continue  # Invalid user choices are not repaired by guessing.
            created = not cards
            with project_lock(project.paths):
                state = boardconfig.load(project.paths)
                creating = not cards or bool(state.construction.get(key, {}).get('creating'))
                state.construction[key] = {'card_id': cards[0].id if cards else None, 'creating': creating}
                boardsettings._save(project, state)
                values = boardconfig._values(state, specs)[key]
                recorded = state.settings.get(key, {}).get('value')
            try:
                card = cards[0] if cards else project.trello._write_once(
                    lambda: project.trello.create_card(settings_list, name, spec.help if spec.kind == 'checklist' else str(values)),
                    lambda: next((c for c in project.board.settings_cards(settings_list, LIVE).cards if c.name == name), None))
                with project_lock(project.paths):
                    state = boardconfig.load(project.paths)
                    state.construction[key] = {'card_id': card.id, 'creating': creating}
                    boardsettings._save(project, state)
                if spec.kind == 'description':
                    project.trello.comment_once(card.id, spec.help, 'help')
                for agent_type, adapter in (adapters.items() if spec.kind == 'checklist' else []):
                    checklists = [c for c in card.checklists if c.name == agent_type]
                    if len(checklists) > 1:
                        continue
                    new_checklist = not checklists
                    checklist = checklists[0] if checklists else project.trello.create_checklist(card.id, agent_type)
                    allowed = {boardconfig.item_name(pair.name): pair for pair in combinations(adapter)}
                    for item in checklist.items:
                        if boardconfig.item_name(item.name) not in allowed:
                            project.trello.delete_check_item(checklist.id, item.id, card_id=card.id)
                    for index, pair in enumerate(combinations(adapter), 1):
                        same_items = [i for i in checklist.items if boardconfig.item_name(i.name) == boardconfig.item_name(pair.name)]
                        if not same_items:
                            # Only a new checklist gets a seed/current tick. Existing invalid choices stay invalid.
                            project.trello.create_check_item(checklist.id, pair.name,
                                bool((new_checklist or creating) and values.get(agent_type) == pair), index * 1024,
                                card_id=card.id)
                        else:
                            for item in same_items:
                                if item.pos != index * 1024:
                                    project.trello.move_check_item(card.id, item.id, index * 1024)
                if created:
                    source = 'last valid board value' if recorded else 'seeds from ' + ', '.join(dict.fromkeys(
                        adapter.seed_sources.get(key, 'agents.json') for adapter in adapters.values()))
                    report = messages.SETTINGS_CREATED.format(role=name, values=boardconfig.display(values), source=source)
                    reports.append(report)
                    say(report)
            except KankanError:
                # Keep the construction intent for resumption by name under the next construction lock.
                raise
            else:
                with project_lock(project.paths):
                    state = boardconfig.load(project.paths)
                    state.construction.pop(key, None)
                    boardsettings._save(project, state)
        for card_report in (ensure_instructions_card(project, adapter_types(project.paths), write=True),
                            ensure_alerts_card(project, write=True)):  # alerts T§30.4: `Alerts` ends up above
            if card_report:
                reports.append(card_report)
                say(card_report)
        read = project.board.settings_cards(settings_list, LIVE)
        result = boardsettings.apply_read(project, read, adapters)
        boardsettings.ensure_list_members(project, read)
        boardsettings.drain_actions(project)
    return reports


def ensure_instructions_card(project: Project, agent_types: list[str], *, write: bool) -> Optional[str]:
    """Create the `Instructions` card at the top of the list or update its description (card instructions T§23.6);
    an existing card is never moved (alerts T§30.4). With ``write`` false, only report.

    Two or more such cards are left alone: the settings evaluation reports the duplicate."""
    list_id = project.cfg.settings_list
    if not list_id:
        return None
    read = project.board.settings_cards(list_id, LIVE)
    if not read.list_available:
        return None
    cards = [card for card in read.cards if card.name == cardsections.INSTRUCTIONS_TITLE and not card.closed]
    text = cardsections.help_text(agent_types)
    if len(cards) > 1:
        return None
    if not cards:
        if not write:
            return messages.INSTRUCTIONS_CARD_MISSING
        project.trello._write_once(
            lambda: project.trello.create_card(list_id, cardsections.INSTRUCTIONS_TITLE, text, pos="top"),
            lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                          if c.name == cardsections.INSTRUCTIONS_TITLE), None))
        return messages.INSTRUCTIONS_CARD_CREATED
    card = cards[0]
    if cardsections.normalize_help(card.desc) == cardsections.normalize_help(text):
        return None
    if not write:
        return messages.INSTRUCTIONS_CARD_OUTDATED
    project.trello.set_card_desc(card.id, text)
    return messages.INSTRUCTIONS_CARD_UPDATED.format(types=", ".join(sorted(set(agent_types))))


def ensure_alerts_card(project: Project, *, write: bool) -> Optional[str]:
    """Create the `Alerts` card at the top of the `kankan` list or rewrite its description (alerts T§30.4); never
    moved. Two or more are left alone: the settings evaluation reports the duplicate. With ``write`` false, only
    report."""
    list_id = project.cfg.settings_list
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
        project.trello._write_once(
            lambda: project.trello.create_card(list_id, messages.ALERTS_TITLE, messages.ALERTS_DESC, pos="top"),
            lambda: next((c for c in project.board.settings_cards(list_id, LIVE).cards
                          if c.name == messages.ALERTS_TITLE and not c.closed), None))
        return messages.ALERTS_CARD_CREATED
    if cardsections.normalize_help(cards[0].desc) == cardsections.normalize_help(messages.ALERTS_DESC):
        return None
    if not write:
        return messages.ALERTS_CARD_OUTDATED
    project.trello.set_card_desc(cards[0].id, messages.ALERTS_DESC)
    return messages.ALERTS_CARD_UPDATED
