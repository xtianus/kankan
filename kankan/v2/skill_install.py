"""``kankan skill install`` of version 0.2 (skills technical §2): in the skill folder of each harness (adapter key
``skills_dir``), a real directory ``<skill>/`` holds ``SKILL.md``, a symbolic link to the ``LOADER.md`` of the installed
package. The loader tells the agent to run ``kankan skill show <skill>``, which prints the skill of the agent's
project (skills technical §3.2); version 1 linked the skill directories themselves.

A link that points into a kankan installation (this one, an older one, or a missing one) is kankan's own and is
replaced; anything else in the way is the user's: reported and left unchanged, or with ``force`` renamed to
``<skill>.kankan-backup-<timestamp>``. ``doctor`` performs the same repairs without ``force``."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Iterable

from kankan import clock
from kankan.errors import KankanError, Status
from kankan.v2 import messages, tune
from kankan.v2.adapters import Adapter

# A link text that points into a kankan installation: the package's skill directory of version 1
# (``.../kankan/skills/<skill>``) or the loader or skill file of version 0.2 (``.../kankan/v2/skills/<skill>/LOADER.md``
# before the swap, ``.../kankan/skills/<skill>/LOADER.md`` after it). The installation may be gone.
_KANKAN_PATH = re.compile(r"(?:^|/)kankan/(?:v2/)?skills/(?P<skill>[^/]+)(?:/(?:LOADER|SKILL)\.md)?/?$")
# The link version 1 once made to the package's ``skill`` directory, before the skill was named ``kankan-workflow``.
_LEGACY_PATH = re.compile(r"(?:^|/)kankan/skill/?$")
WORKFLOW = "kankan-workflow"


def _kankan_owned(link_text: str, skill: str) -> bool:
    match = _KANKAN_PATH.search(link_text)
    return match is not None and match["skill"] == skill


def _backup_name(path: Path) -> Path:
    stamp = clock.now().strftime("%Y%m%d-%H%M%S")
    backup = path.with_name(f"{path.name}.kankan-backup-{stamp}")
    count = 1
    while os.path.lexists(backup):
        count += 1
        backup = path.with_name(f"{path.name}.kankan-backup-{stamp}-{count}")
    return backup


def _install_skill(folder: Path, skill: str, loader: Path, force: bool, lines: list[str]) -> bool:
    """Install ``skill`` into ``folder``, appending what was done to ``lines``; whether it is installed afterwards."""
    directory = folder / skill
    link = directory / tune.SKILL_FILE
    replaced = ""
    conflict = False
    # Never write through a link at ``directory``: version 1 linked it to the package's own skill directory.
    if directory.is_symlink():
        old = os.readlink(directory)
        if _kankan_owned(old, skill) or not directory.exists():
            directory.unlink()
            replaced = messages.SKILL_OLD_LINK_REPLACED.format(target=directory, old=old)
        else:
            conflict = True
    elif directory.is_dir():
        if link.is_symlink():
            old = os.readlink(link)
            if link.exists() and link.resolve() == loader.resolve():
                lines.append(messages.SKILL_ALREADY_INSTALLED.format(target=directory))
                return True
            if _kankan_owned(old, skill) or not link.exists():
                link.unlink()
                replaced = messages.SKILL_STALE_LINK_REPLACED.format(link=link, old=old)
            else:
                conflict = True
        elif os.path.lexists(link) or any(directory.iterdir()):
            conflict = True  # a skill of the user's, or a folder of something else
    elif os.path.lexists(directory):
        conflict = True
    if conflict:
        if not force:
            lines.append(messages.SKILL_CONFLICT.format(path=directory, skill=skill))
            return False
        backup = _backup_name(directory)
        os.rename(directory, backup)
        lines.append(messages.SKILL_BACKED_UP.format(path=directory, backup=backup))
    directory.mkdir(parents=True, exist_ok=True)
    link.symlink_to(loader)
    lines.append(replaced or messages.SKILL_INSTALLED.format(link=link, loader=loader))
    return True


def install(adapters: Iterable[Adapter], force: bool = False) -> list[str]:
    """Install the six skills into the skill folder of each adapter that has one; a folder shared by two adapters is
    done once. Returns the lines to show: what was linked, replaced, left alone or renamed."""
    package = tune.shipped_skills_dir()
    loaders = {skill: package / skill / tune.LOADER_FILE for skill in tune.SKILLS}
    for loader in loaders.values():
        if not loader.is_file():
            raise KankanError(Status.INTERNAL_ERROR, messages.SKILL_LOADER_MISSING.format(loader=loader))
    lines: list[str] = []
    done: set[Path] = set()
    for adapter in adapters:
        if not adapter.skills_dir:
            continue
        folder = Path(os.path.expanduser(adapter.skills_dir))
        if folder in done:
            continue
        done.add(folder)
        installed = {skill: _install_skill(folder, skill, loaders[skill], force, lines) for skill in tune.SKILLS}
        legacy = folder / "kankan"
        if installed[WORKFLOW] and legacy.is_symlink() and _LEGACY_PATH.search(os.readlink(legacy)):
            legacy.unlink()
            lines.append(messages.SKILL_LEGACY_REMOVED.format(path=legacy))
    return lines
