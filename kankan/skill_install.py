"""``kankan skill install``: link bundled skills into Claude Code and Codex skill directories."""

from __future__ import annotations

import os
from importlib import resources
from pathlib import Path
from typing import Sequence


def skill_links(types: Sequence[str] = ("claude", "codex")) -> list[tuple[Path, Path]]:
    root = Path(str(resources.files("kankan").joinpath("skills")))
    sources = [entry.parent for entry in sorted(root.glob("*/SKILL.md")) if entry.is_file()]
    home = Path.home()
    return [(source, home / f".{agent_type}" / "skills" / source.name)
            for agent_type in types if agent_type in ("claude", "codex") for source in sources]


def link_points_to(target: Path, source: Path) -> bool:
    return target.is_symlink() and Path(os.path.abspath(target.parent / target.readlink())) == source


def legacy_links(links: Sequence[tuple[Path, Path]]) -> list[Path]:
    """Find the old links from this package whose replacement is available."""
    return [target.with_name("kankan") for source, target in links
            if source.name == "kankan-workflow"
            and link_points_to(target.with_name("kankan"), source.parents[1] / "skill")]


def skill_install(force: bool = False) -> list[str]:
    """Symlink each bundled skill and warn about real files or directories in the way."""
    links = skill_links()
    messages = []
    for source, target in links:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink():
            if link_points_to(target, source) and not force:
                messages.append(f"{target}: already installed")
                continue
            target.unlink()
        elif target.exists():
            messages.append(f"warning: {target} exists and is not a symlink; left unchanged")
            continue
        target.symlink_to(source, target_is_directory=True)
        messages.append(f"{target} -> {source}")
    for legacy in legacy_links(links):
        replacement = legacy.with_name("kankan-workflow")
        if any(target == replacement and link_points_to(target, source) for source, target in links):
            legacy.unlink(missing_ok=True)
            messages.append(f"{legacy}: removed old link")
    return messages
