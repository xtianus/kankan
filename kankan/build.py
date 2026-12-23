"""Identity of the kankan code being run, so launchers and agent commands can detect a mismatch, and the command
that starts this same kankan in another process."""

from __future__ import annotations

import functools
import hashlib
import sys
from pathlib import Path
from typing import List, Optional

from kankan import __version__

PACKAGE = Path(__file__).resolve().parent
SUFFIXES = {".py", ".json", ".service", ""}  # not the skill text: agents read it fresh anyway

# `python -m kankan` puts the current directory first on sys.path, so a directory holding a `kankan/` package
# (kankan's own repository, where the launchers and agents run) would be imported instead of this installation.
# The bootstrap drops the current directory ("") before importing kankan: the effect of `-P`, which needs 3.11.
# It holds no quotes, `$` or `%`, so it can be quoted as is for a shell or a systemd unit.
BOOTSTRAP = "import sys; sys.path[:] = [p for p in sys.path if p]; from kankan.cli import main; sys.exit(main())"


def command(*args: str, python: Optional[str] = None) -> List[str]:
    """argv running this installation's kankan with ``args``, whatever the working directory holds; with ``python``,
    the kankan of the installation that interpreter belongs to."""
    return [python or sys.executable, "-c", BOOTSTRAP, *args]


def _hash(package: Path) -> str:
    h = hashlib.sha256()
    for path in sorted(p for p in package.rglob("*") if p.is_file() and "__pycache__" not in p.parts
                       and p.suffix in SUFFIXES):
        h.update(str(path.relative_to(package)).encode() + b"\0" + path.read_bytes() + b"\0")
    return h.hexdigest()[:12]


_digest = functools.lru_cache(maxsize=None)(_hash)


def code_id(package: Optional[Path] = None) -> str:
    """Short hash of the package files: changes with any edit, even in an editable install."""
    if package is None:
        return _digest(PACKAGE)
    _digest.cache_clear()
    return _digest(Path(package))


def disk_code_id() -> str:
    """``code_id`` of the package as it is on disk now, outside the cache: what an upgrade or an edit installed since
    this process loaded its code (agents T§11). ``identity()`` keeps describing the running code."""
    return _hash(PACKAGE)


def identity() -> dict:
    """What the seat file records about the running kankan: the hash compares, version and location explain,
    and the interpreter starts it from another copy (kankan-path T§2)."""
    return {"code": code_id(), "version": __version__, "package": str(PACKAGE), "python": sys.executable}
