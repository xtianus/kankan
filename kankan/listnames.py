"""Names used when provisioning or renaming the board's managed lists."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Iterable, Optional

from kankan.boardreader import LIVE
from kankan.config import DEFAULT_LIST_PREFIX, ListPrefixUpdate, ListRename, check_registry, project_lock, save_config

if TYPE_CHECKING:
    from kankan.config import Config
    from kankan.project import Project
    from kankan.trello import TList


def base_names(cfg: Optional[Config], name: str) -> list[str]:
    """``name`` without each prefix a managed list may have (this clone's current and previous ones, the default
    one used by another clone, none), for recognizing lists by name (takeover T§25.2)."""
    prefixes = (DEFAULT_LIST_PREFIX, "") if cfg is None else (cfg.list_prefix, cfg.applied_list_prefix, DEFAULT_LIST_PREFIX, "")
    return list(dict.fromkeys(name[len(prefix):] for prefix in prefixes if name.startswith(prefix)))


def find_for_adoption(cfg: Config, lists: Iterable[TList], base: str) -> Optional[TList]:
    """Find an open, unassigned list with the current or a legacy spelling."""
    names = (cfg.list_prefix + base, cfg.applied_list_prefix + base, base)
    assigned = cfg.workflow_lists()
    return min((lst for lst in lists if not lst.closed and lst.name in names
                and lst.id not in assigned and lst.id != cfg.settings_list),
               key=lambda lst: (names.index(lst.name), lst.pos), default=None)


def _renames(cfg: Config, lists: dict[str, TList]) -> dict[str, ListRename]:
    managed = cfg.workflow_lists()
    if cfg.settings_list:
        managed[cfg.settings_list] = "kankan"
    previous = cfg.list_prefix_update.renames if cfg.list_prefix_update else {}
    renames = {}
    for ident, base in managed.items():
        lst = lists.get(ident)
        if lst is None or lst.name == cfg.list_prefix + base:
            continue
        interrupted = previous.get(ident)
        if interrupted and lst.name in (interrupted.before, interrupted.after):
            suffix = interrupted.suffix
        elif (cfg.applied_list_prefix and cfg.applied_list_prefix != cfg.list_prefix
              and lst.name.startswith(cfg.applied_list_prefix)):
            # A previous prefix can overlap the requested one. Keep the whole suffix.
            suffix = lst.name.removeprefix(cfg.applied_list_prefix)
        elif lst.name.startswith(cfg.list_prefix):
            continue
        else:
            suffix = lst.name
        desired = cfg.list_prefix + suffix
        if suffix and desired != lst.name:
            renames[ident] = ListRename(lst.name, desired, suffix)
    return renames


def needs_update(cfg: Config, lists: dict[str, TList]) -> bool:
    return bool(cfg.list_prefix_update or _renames(cfg, lists))


def synchronize(project: Project) -> bool:
    """Apply the configured prefix. Return whether any list names changed."""
    with project_lock(project.paths):
        cfg = project.reload_config()
        snap = project.board.snapshot(LIVE)
        check_registry(cfg, snap.desc)
        lists = dict(snap.lists)
        changed = False
        if cfg.list_prefix_update and cfg.list_prefix_update.prefix == cfg.list_prefix:
            changed = _finish_update(project, cfg, lists)
        renames = _renames(cfg, lists)
        if renames or cfg.list_prefix != cfg.applied_list_prefix or cfg.list_prefix_update:
            cfg.list_prefix_update = ListPrefixUpdate(cfg.list_prefix, renames)
            save_config(project.paths, cfg)
            changed = _finish_update(project, cfg, lists) or changed
        return changed


def _finish_update(project: Project, cfg: Config, lists: dict[str, TList]) -> bool:
    update = cfg.list_prefix_update
    if update is None:
        return False
    managed = cfg.workflow_lists()
    changed = False
    for ident, rename in update.renames.items():
        if ident not in managed and ident != cfg.settings_list:
            continue
        lst = lists.get(ident)
        if lst is not None and lst.name == rename.before:
            project.trello.rename_list(ident, rename.after)
            lists[ident] = replace(lst, name=rename.after)
            changed = True
    cfg.applied_list_prefix = update.prefix
    cfg.list_prefix_update = None
    save_config(project.paths, cfg)
    return changed
