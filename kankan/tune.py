"""``kankan.tune`` (operations technical §2.5, skills technical §3): the table of settings, the two properties files
that hold them, their sshd-like layout and the folder structure around them, and the effective skills of a project
(the shipped skill, its override and its extension) with their materialization for the agents.

The files are plain ``key=value`` text, not Java ``.properties`` (``kankan.properties`` escapes backslashes, accepts
``:`` and spaces as separators, treats ``!`` as a comment and keeps credentials at mode 600): a shell ``test_command``
keeps its backslashes and colons, and a committed file stays readable by the team that clones it.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import tempfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Any

from kankan import __version__, skiprules
from kankan.config_io import file_lock
from kankan.errors import KankanError, Status
from kankan import messages
from kankan.checklists import FORMER_NAMES, WORKFLOW_ITEMS

TUNE_DIR = "kankan.tune"
COMMITTED_FILE = "config.properties"
LOCAL_FILE = "config.local.properties"
SKILLS: tuple[str, ...] = ("kankan-workflow", "kankan-analysis", "kankan-implementation", "kankan-review",
                           "kankan-integration", "kankan-teamreview", "kankan-partners")
OVERRIDE_DIR = "skills-override"
EXTEND_DIR = "skills-extend"
SKILL_FILE = "SKILL.md"
LOADER_FILE = "LOADER.md"
# The skills an agent reads in each phase, besides ``kankan-workflow`` (skills technical §3.3). The task's ``phase``
# names them; a question agent works in ``impl``. Team review is done by analysts and implementers.
PHASE_SKILLS: dict[str, tuple[str, ...]] = {
    "analysis": ("kankan-analysis", "kankan-teamreview"),
    "impl": ("kankan-implementation", "kankan-teamreview", "kankan-partners"),
    "review": ("kankan-review", "kankan-partners"),
    "integration": ("kankan-integration", "kankan-partners"),
}
# The settings whose invalid value commands refuse (``config_error``) instead of replacing it by the default.
STRICT_KEYS = frozenset({"session_prefix", "project_name", "worktree_root"})


@dataclass(frozen=True)
class Setting:
    """One row of the table of operations technical §2.5. ``values`` says what is valid, ``default`` is the text of the
    default setting as the files show it, ``local`` marks the keys usually set in ``config.local.properties``.
    ``kind`` and ``minimum`` tell how a value is checked and parsed."""
    section: str
    key: str
    values: str
    default: str
    local: bool
    description: str
    # bool, int, int_or_empty, float, list, relpath, name, list_prefix, session_prefix, worktree_root, user_path,
    # skip_rules, usage_limits, power_up_id or text
    kind: str = "text"
    minimum: float = 0


def _workflow_setting(item: str) -> Setting:
    return Setting("Workflow", "workflow." + item.replace(" ", "-"), "yes, no", "no", False,
                   messages.TUNE_WORKFLOW_DESCRIPTION.format(item=item), "bool")


def _setting(section: str, key: str, values: str, default: str, local: bool = False, kind: str = "text",
             minimum: float = 0) -> Setting:
    return Setting(section, key, values, default, local, messages.TUNE_DESCRIPTIONS[key], kind, minimum)


_DOC_GLOBS = "*.md, *.txt, *.doc, *.docx, *.pdf, docs/**, aispecs/**, aiplans/**, aiknowledge/**"
_PATH_INSIDE = "path relative to the repository root, inside it (no absolute path or `..`)"
_SKIP_OBJECTIONS = ("likelihood < possible and effects < serious and fix effort > small; "
                    "likelihood < certain and effects < serious and fix effort > medium")

SETTINGS: list[Setting] = [
    *[_workflow_setting(item) for item in WORKFLOW_ITEMS],
    _setting("Tests", "test_command", "shell command; empty: no tests", ""),
    _setting("Tests", "test_timeout", "seconds, >= 1", "1800", kind="int", minimum=1),
    _setting("Tests", "release_prepare_command", "shell command; empty: none", ""),
    _setting("Tests", "phase_check_command", "shell command; empty: none", ""),
    _setting("Tests", "suite_warden", "yes, no", "yes", kind="bool"),
    _setting("Tests", "suite_turn_folder", "path starting with `/` or `~/`, without `..`", "~/.config/kankan/suitewarden",
             True, kind="user_path"),
    _setting("Tests", "suite_longest_turn_minutes", "minutes, >= 1", "120", kind="int", minimum=1),
    _setting("Tests", "suite_short_wait_minutes", "minutes, >= 0", "5", kind="int", minimum=0),
    _setting("Documents", "doc_globs", "comma-separated Git pathspec globs", _DOC_GLOBS, kind="list"),
    _setting("Documents", "spec_dir", _PATH_INSIDE, "aispecs", kind="relpath"),
    _setting("Documents", "plan_dir", _PATH_INSIDE, "aiplans", kind="relpath"),
    _setting("Board", "list_prefix", "text before the name of each list kankan creates; empty: none", "kk:",
             kind="list_prefix"),
    _setting("Board", "add_card_members", "yes, no", "no", kind="bool"),
    _setting("Integration", "push_main", "yes, no", "no", True, kind="bool"),
    _setting("Integration", "main_moved_retries", "count, >= 1", "5", kind="int", minimum=1),
    _setting("Integration", "delete_card_branches", "yes, no", "no", kind="bool"),
    _setting("Overlap", "overlap_ignore", "comma-separated paths or globs", "", kind="list"),
    _setting("Overlap", "overlap_small_bytes", "bytes, >= 0 (0 turns this off)", "100", kind="int"),
    _setting("Review", "skip_objections_when",
             "rules separated by `;`, each one or more conditions joined by `and`; empty: skip none",
             _SKIP_OBJECTIONS, kind="skip_rules"),
    _setting("Agents", "project_name", "letters, digits, `_`, `-`; empty: the clone directory's name", "", True,
             kind="name"),
    _setting("Agents", "worktree_root", "absolute path or `~/...`, outside <git common dir>/kankan",
             "~/coding/.kankan", True, kind="worktree_root"),
    _setting("Agents", "session_prefix", "letters, digits or `_`, then `-`", "kk-", True, kind="session_prefix"),
    _setting("Agents", "idle_ready_minutes", "minutes, >= 1", "10", kind="int", minimum=1),
    _setting("Agents", "idle_exit_minutes", "minutes, >= 1, or empty: never", "", True, kind="int_or_empty", minimum=1),
    _setting("Agents", "screen_blocked_minutes", "minutes, >= 1", "3", True, kind="int", minimum=1),
    _setting("Agents", "ready_settle_seconds", "seconds, >= 0", "10", True, kind="int"),
    _setting("Agents", "start_failure_threshold", "integer, >= 1", "3", True, kind="int", minimum=1),
    _setting("Agents", "harness_ready_seconds", "seconds, >= 1", "30", True, kind="int", minimum=1),
    _setting("Agents", "write_quiet_seconds", "seconds, >= 0", "20", True, kind="int"),
    _setting("Agents", "tail_lines", "count, >= 5", "30", True, kind="int", minimum=5),
    _setting("Agents", "teamreview_timeout_minutes", "minutes, >= 1", "15", kind="int", minimum=1),
    _setting("Agents", "inspector_enabled", "yes, no", "no", kind="bool"),
    _setting("Agents", "partner_timeout_minutes", "minutes, >= 1", "20", kind="int", minimum=1),
    _setting("Agents", "partner_max_parallel", "count, >= 1", "4", kind="int", minimum=1),
    _setting("Usage", "usage_limits", "comma-separated `<harness>: <limit>`, limits from 1 to 100",
             "claude: 80, codex: 80, devin: 80", True, kind="usage_limits"),
    _setting("Usage", "usage_reserve_short_minutes", "minutes, >= 0", "30", True, kind="int"),
    _setting("Usage", "usage_reserve_week_minutes", "minutes, >= 0", "60", True, kind="int"),
    _setting("Login", "login_poll_minutes", "minutes, >= 1", "2", True, kind="int", minimum=1),
    _setting("Login", "login_attempt_minutes", "minutes, >= 1", "15", True, kind="int", minimum=1),
    _setting("Login", "login_probe_seconds", "seconds, >= 1", "20", True, kind="int", minimum=1),
    _setting("Board polling", "poll_seconds", "seconds, >= 5", "60", True, kind="int", minimum=5),
    _setting("Board polling", "wait_poll_seconds", "seconds, >= 5", "20", True, kind="int", minimum=5),
    _setting("Board polling", "settings_poll_seconds", "seconds, >= 5", "20", True, kind="int", minimum=5),
    _setting("Board polling", "fast_poll_seconds", "seconds, >= 1", "3", True, kind="int", minimum=1),
    _setting("Board polling", "fast_window_seconds", "seconds, >= 0; 0 turns the fast-poll window off", "60", True,
             kind="int", minimum=0),
    _setting("Board polling", "fast_poll_power_up_id",
             "Trello Power-Up ID, `off` to disable, or empty to discover the enabled kankan Power-Up", "", True,
             kind="power_up_id"),
    _setting("Board polling", "turbo_mode", "yes, no", "yes", True, kind="bool"),
    _setting("Board polling", "turbo_idle_minutes", "minutes, >= 0; 0 turns inactivity pausing off", "30", True,
             kind="int", minimum=0),
    _setting("Board polling", "trello_timeout", "seconds, decimal, > 0", "5.0", True, kind="float"),
    _setting("Alerts", "alert_min_interval_minutes", "minutes, >= 0; 0 posts every occurrence", "5", True,
             kind="int"),
    _setting("Attachments", "attachment_max_bytes", "bytes, >= 0", "26214400", kind="int"),
]
BY_KEY: dict[str, Setting] = {setting.key: setting for setting in SETTINGS}
# Former workflow default keys (strong-weak T§4), by the key that replaced them: still read as an alias, and reported.
FORMER_KEYS: dict[str, str] = {"workflow." + former.replace(" ", "-"): "workflow." + item.replace(" ", "-")
                               for item, former in FORMER_NAMES.items()}
SECTIONS: list[str] = list(dict.fromkeys(setting.section for setting in SETTINGS))

# ---------------------------------------------------------------------- values

_INTEGER = re.compile(r"[0-9]+")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]*)?|\.[0-9]+")
_NAME = re.compile(r"[A-Za-z0-9_-]*")
_SESSION_PREFIX = re.compile(r"[A-Za-z0-9_]+-")
_USAGE_LIMIT = re.compile(r"([A-Za-z0-9_-]+)\s*:\s*([0-9]+)")
_POWER_UP_ID = re.compile(r"[A-Za-z0-9_-]+")


def _usage_limits(raw: str) -> dict[str, int]:
    """usage-reserve T§2: harness -> limit, empty for an empty value; ValueError when any part is not valid."""
    limits: dict[str, int] = {}
    for part in raw.split(",") if raw.strip() else ():
        found = _USAGE_LIMIT.fullmatch(part.strip())
        if found is None or found.group(1) in limits or not 1 <= int(found.group(2)) <= 100:
            raise ValueError(raw)
        limits[found.group(1)] = int(found.group(2))
    return limits


def _parse(setting: Setting, raw: str, main_checkout: Path) -> Any:
    """The value of ``raw`` for ``setting`` (``bool``, ``int``, ``float``, ``list[str]``, ``list[skiprules.Rule]`` for
    the kind ``skip_rules``, ``dict[str, int]`` for ``usage_limits``, or ``str``; ``None`` for an empty ``idle_exit_minutes``); ValueError when it is not
    valid."""
    kind = setting.kind
    if kind == "bool":
        if raw in ("yes", "no"):
            return raw == "yes"
    elif kind in ("int", "int_or_empty"):
        if kind == "int_or_empty" and raw == "":
            return None
        if _INTEGER.fullmatch(raw) and int(raw) >= setting.minimum:
            return int(raw)
    elif kind == "float":
        if _DECIMAL.fullmatch(raw) and float(raw) > 0:
            return float(raw)
    elif kind == "list":
        if not raw.strip() and not setting.default:
            return []
        items = [item.strip() for item in raw.split(",")]
        if raw.strip() and all(items):
            return items
    elif kind == "skip_rules":
        return skiprules.parse(raw)
    elif kind == "usage_limits":
        return _usage_limits(raw)
    elif kind == "relpath":
        if raw and not raw.startswith(("/", "~")) and ".." not in PurePosixPath(raw).parts:
            return raw
    elif kind == "name":
        if _NAME.fullmatch(raw):
            return raw
    elif kind == "power_up_id":
        # ``off`` only as written: ``OFF`` taken as an ID would silently match no Power-Up
        if raw == "" or (_POWER_UP_ID.fullmatch(raw) and (raw == "off" or raw.lower() != "off")):
            return raw
    elif kind == "list_prefix":
        return raw.strip()  # kankan adds the one space between the prefix and the name
    elif kind == "session_prefix":
        if _SESSION_PREFIX.fullmatch(raw):
            return raw
    elif kind == "worktree_root":
        if raw.startswith(("/", "~/")):
            where = os.path.normpath(os.path.expanduser(raw))
            private = os.path.normpath(os.path.join(os.path.abspath(main_checkout), ".git", "kankan"))
            if where != private and not where.startswith(private + os.sep):
                return raw
    elif kind == "user_path":
        if raw.startswith(("/", "~/")) and ".." not in PurePosixPath(raw).parts:
            return raw
    else:
        return raw
    raise ValueError(raw)


@dataclass
class _File:
    """What one properties file says: the last value of each key, how many times each known key is set, and the
    lines that are not valid."""
    label: str  # as shown to the user, such as kankan.tune/config.properties
    values: dict[str, str]
    counts: dict[str, int]
    unknown: list[tuple[int, str]]  # (line number, key)
    malformed: list[int]  # line numbers
    unreadable: str | None = None
    renamed: list[tuple[int, str]] = field(default_factory=list)  # (line number, former key)


def _read_file(path: Path) -> _File:
    file = _File(f"{TUNE_DIR}/{path.name}", {}, {}, [], [])
    try:
        text = path.read_bytes().decode("utf-8", "replace")
    except FileNotFoundError:
        return file
    except OSError as err:
        file.unreadable = str(err)
        return file
    former: dict[str, str] = {}  # the value of the last line of a former key, by the key that replaced it
    for number, line in enumerate(_split_lines(text), 1):
        content = line.strip()
        if not content or content.startswith("#"):
            continue
        key, separator, value = content.partition("=")
        key = key.strip()
        if not separator or not key:
            file.malformed.append(number)
        elif key in FORMER_KEYS:
            file.renamed.append((number, key))
            former[FORMER_KEYS[key]] = value.strip()
        elif key not in BY_KEY:
            file.unknown.append((number, key))
        else:
            file.values[key] = value.strip()
            file.counts[key] = file.counts.get(key, 0) + 1
    for key, value in former.items():
        file.values.setdefault(key, value)  # the former key is an alias used when the file does not set the new one
    return file


def file_value(path: Path, key: str) -> str | None:
    """The value line of ``key`` in one properties file as written (the last one), or None when the file does not set
    it: what ``init`` offers as the default of a question about that file (operations technical §2.1 step 12)."""
    return _read_file(Path(path)).values.get(key)


def _signature(path: Path) -> tuple[int, int, int] | None:
    try:
        info = os.stat(path)
    except OSError:
        return None
    return info.st_mtime_ns, info.st_size, info.st_ino


class Settings:
    """The settings of a project in force: each key from the local file, else the committed file, else its default.
    Read from the working tree of the main checkout (never from a worktree or a branch), so a saved edit applies
    without a commit. An invalid value takes the default (``no`` for a workflow default) and is reported by
    ``problems()``, except an invalid ``session_prefix``, ``project_name`` or ``worktree_root``, which ``get`` and
    ``require_valid`` refuse with ``config_error``."""

    _cache: dict[Path, tuple[tuple[tuple[int, int, int] | None, ...], "Settings"]] = {}

    def __init__(self, main_checkout: Path, committed: _File, local: _File) -> None:
        self.main_checkout: Path = main_checkout
        self._values: dict[str, Any] = {}
        self._refused: dict[str, str] = {}
        self._sources: dict[str, str] = {}
        self._problems: list[str] = []
        for setting in SETTINGS:
            source = local if setting.key in local.values else committed
            raw = source.values.get(setting.key, setting.default)
            try:
                self._values[setting.key] = _parse(setting, raw, main_checkout)
                if setting.key in source.values:
                    self._sources[setting.key] = source.label
            except ValueError:
                self._values[setting.key] = _parse(setting, setting.default, main_checkout)
                if setting.key in STRICT_KEYS:
                    self._refused[setting.key] = messages.TUNE_REFUSED.format(
                        key=setting.key, file=source.label, value=raw, values=setting.values)
        for file in (committed, local):
            self._report(file, committed, local)

    @classmethod
    def load(cls, main_checkout: str | Path) -> "Settings":
        """The settings of the main checkout, cached per process until one of the two files changes (modification
        time, size or inode)."""
        root = Path(main_checkout)
        paths = (root / TUNE_DIR / COMMITTED_FILE, root / TUNE_DIR / LOCAL_FILE)
        signature = tuple(_signature(path) for path in paths)
        cached = cls._cache.get(root)
        if cached is not None and cached[0] == signature:
            return cached[1]
        settings = cls(root, _read_file(paths[0]), _read_file(paths[1]))
        cls._cache[root] = (signature, settings)
        return settings

    def get(self, key: str) -> Any:
        """The value in force: a ``bool`` for ``yes``/``no`` keys, an ``int`` for counts, seconds, minutes and bytes
        (``None`` for an empty ``idle_exit_minutes``), a ``float`` for ``trello_timeout``, a ``list[str]`` for
        ``doc_globs`` and ``overlap_ignore``, a ``list[skiprules.Rule]`` for ``skip_objections_when``, a
        ``dict[str, int]`` (harness -> limit) for ``usage_limits``, otherwise a ``str``. KeyError for a key that is not a setting.
        ``config_error`` for an invalid ``session_prefix``, ``project_name`` or ``worktree_root``."""
        if key in self._refused:
            raise KankanError(Status.CONFIG_ERROR, self._refused[key])
        return self._values[key]

    def source(self, key: str) -> str | None:
        """The file whose value of ``key`` is in force (the local one first), such as
        ``kankan.tune/config.local.properties``; None for the default, also when the file's value is invalid."""
        return self._sources.get(key)

    def workflow_default(self, item: str) -> bool:
        """Whether new cards get the ``Workflow`` item ticked: ``workflow.<item>`` with spaces as ``-``; ``no`` for an
        item without a default (the agent items) and for an invalid value."""
        return bool(self._values.get("workflow." + item.replace(" ", "-"), False))

    def require_valid(self) -> None:
        """Refuse with ``config_error`` when ``session_prefix``, ``project_name`` or ``worktree_root`` is invalid."""
        for key in self._refused:
            self.get(key)

    def problems(self) -> list[str]:
        """What is wrong in the two files, for ``doctor`` and ``status``: unreadable files, lines that are not
        ``key=value``, unknown keys, keys set twice in one file and invalid values (committed file first)."""
        return list(self._problems)

    def _report(self, file: _File, committed: _File, local: _File) -> None:
        if file.unreadable is not None:
            self._problems.append(messages.TUNE_UNREADABLE.format(file=file.label, reason=file.unreadable))
        self._problems += [messages.TUNE_NOT_KEY_VALUE.format(file=file.label, line=line) for line in file.malformed]
        self._problems += [messages.TUNE_UNKNOWN_KEY.format(file=file.label, line=line, key=key)
                           for line, key in file.unknown]
        self._problems += [messages.TUNE_RENAMED_KEY.format(file=file.label, line=line, key=key, new=FORMER_KEYS[key])
                           for line, key in file.renamed]
        for setting in SETTINGS:
            if file.counts.get(setting.key, 0) > 1:
                self._problems.append(messages.TUNE_DUPLICATE_KEY.format(
                    file=file.label, key=setting.key, count=file.counts[setting.key]))
            raw = file.values.get(setting.key)
            if raw is None:
                continue
            try:
                _parse(setting, raw, self.main_checkout)
            except ValueError:
                winner = local if setting.key in local.values else committed
                if winner is not file:
                    consequence = messages.TUNE_CONSEQUENCE_OVERRULED
                elif setting.key in STRICT_KEYS:
                    consequence = messages.TUNE_CONSEQUENCE_REFUSED
                else:
                    consequence = messages.TUNE_CONSEQUENCE_DEFAULT.format(default=setting.default)
                self._problems.append(messages.TUNE_INVALID_VALUE.format(
                    file=file.label, key=setting.key, value=raw, values=setting.values, consequence=consequence))


# ---------------------------------------------------------------------- the files' layout

_SECTION_HEADER = re.compile(r"# === (.+?) ===\s*")
_LINE = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+")


def _split_lines(text: str) -> list[str]:
    """The lines of ``text`` without their terminators, splitting only at ``\\r\\n``, ``\\n`` and ``\\r``."""
    return [line.rstrip("\r\n") for line in _LINE.findall(text)]


class _Document:
    """The text of a properties file as lines that keep their own terminators, so every byte kankan does not own
    survives a rewrite; the lines kankan adds use the terminator of the file's first line (default ``\\n``)."""

    def __init__(self, text: str) -> None:
        self.lines: list[str] = _LINE.findall(text)
        first = next((line for line in self.lines if line.endswith(("\n", "\r"))), "\n")
        self.eol: str = "\r\n" if first.endswith("\r\n") else first[-1:]

    def content(self, index: int) -> str:
        return self.lines[index].rstrip("\r\n")

    def text(self) -> str:
        return "".join(self.lines)

    def insert(self, index: int, new: list[str]) -> None:
        if index == len(self.lines) and self.lines and not self.lines[-1].endswith(("\n", "\r")):
            self.lines[-1] += self.eol  # the last line gets a terminator; its text is unchanged
        self.lines[index:index] = [line + self.eol for line in new]

    def find_default(self, key: str) -> int | None:
        return next((i for i in range(len(self.lines)) if self.content(i).startswith(f"#{key}=")), None)

    def value_lines(self, key: str) -> list[int]:
        found = []
        for i in range(len(self.lines)):
            content = self.content(i).strip()
            name, separator, _ = content.partition("=")
            if separator and not content.startswith("#") and name.strip() == key:
                found.append(i)
        return found

    def find_section(self, section: str) -> int | None:
        return next((i for i in range(len(self.lines)) if self.content(i) == f"# === {section} ==="), None)

    def section_end(self, header: int) -> int:
        """Where the section opened at ``header`` ends: at the next section header, else at the end of the file."""
        return next((i for i in range(header + 1, len(self.lines)) if _SECTION_HEADER.fullmatch(self.content(i))),
                    len(self.lines))


def _description(setting: Setting) -> str:
    return setting.description + (f" {messages.TUNE_LOCAL_MARK}" if setting.local else "")


def _ensure_section(document: _Document, section: str) -> tuple[int, list[str]]:
    """The index of the header of ``section``, adding the header, in table order, when the file lacks it."""
    header = document.find_section(section)
    if header is not None:
        return header, []
    later = SECTIONS[SECTIONS.index(section) + 1:]
    index = next((i for name in later if (i := document.find_section(name)) is not None), len(document.lines))
    text = f"# === {section} ==="
    spacer = [""] if index == len(document.lines) and document.lines and document.content(index - 1).strip() else []
    document.insert(index, spacer + [text])
    return index + len(spacer), [text]


def _ensure_key(document: _Document, setting: Setting) -> list[str]:
    """Add the description and default lines of ``setting`` in its section when its default line is missing, or
    rewrite its default line when the default changed. Returns the lines written (without blank ones)."""
    default_line = f"#{setting.key}={setting.default}"
    index = document.find_default(setting.key)
    if index is not None:
        if document.content(index) == default_line:
            return []
        document.lines[index] = default_line + document.lines[index][len(document.content(index)):]
        return [default_line]
    header, written = _ensure_section(document, setting.section)
    end = document.section_end(header)
    block = [f"# {_description(setting)}", default_line]
    spacer = [""] if end - 1 != header and document.content(end - 1).strip() else []
    document.insert(end, spacer + block + ([] if end == len(document.lines) else [""]))
    return written + block


def _header_lines(local: bool) -> list[str]:
    return list(messages.TUNE_HEADER_LOCAL if local else messages.TUNE_HEADER_COMMITTED)


def _maintain(document: _Document, local: bool) -> list[str]:
    added: list[str] = []
    if not document.lines:
        added = _header_lines(local)
        document.insert(0, added + [""])
    for setting in SETTINGS:
        added += _ensure_key(document, setting)
    return added


def _read_document(path: Path) -> _Document:
    try:
        return _Document(path.read_bytes().decode("utf-8", "surrogateescape"))
    except FileNotFoundError:
        return _Document("")


def _write_document(path: Path, document: _Document) -> None:
    """Replace the file atomically: a new file has the permissions the umask gives (a committed file is read by the
    team), an existing one keeps its own."""
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        mode: int | None = stat.S_IMODE(path.stat().st_mode)
    except FileNotFoundError:
        mode = None
    temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o666)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(document.text().encode("utf-8", "surrogateescape"))
            if mode is not None:
                os.fchmod(handle.fileno(), mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def maintain_file(path: Path, local: bool, *, write: bool = True) -> list[str]:
    """Create ``path`` or complete it in the layout of operations technical §2.5: sections in the order of the table,
    each opened by ``# === <Section> ===``; each key with a description comment, a comment with its default setting
    (``#test_timeout=1800``) and, only when the user set it, its value line. Adds the lines of keys the file lacks, in
    their sections, and rewrites a default line whose default changed. Never changes or moves a value line or a line the
    user wrote, nor the line terminators of the file. Returns the non-blank lines it wrote (added lines, and rewritten
    default lines); with ``write=False`` it only reports them. ``local`` says whether this is the clone's own file (its
    header says so)."""
    document = _read_document(Path(path))
    added = _maintain(document, local)
    if added and write:
        _write_document(Path(path), document)
    return added


def write_value(path: Path, key: str, value: str) -> None:
    """Save ``key=value`` right after the key's default line, replacing any value line the file has for the key (a
    new file is created complete; a file lacking the key's documentation gets it). ValueError for a key that is not a
    setting and for a value that spans lines."""
    path = Path(path)
    setting = BY_KEY.get(key)
    if setting is None:
        raise ValueError(f"unknown setting {key}")
    if "\n" in value or "\r" in value:
        raise ValueError("a setting's value is one line")
    document = _read_document(path)
    if document.lines:
        _ensure_key(document, setting)
    else:
        _maintain(document, path.name == LOCAL_FILE)
    for index in reversed(document.value_lines(key)):
        del document.lines[index]
    default = document.find_default(key)
    assert default is not None  # _ensure_key and _maintain add every default line
    document.insert(default + 1, [f"{key}={value}"])
    _write_document(path, document)


# ---------------------------------------------------------------------- the folder

def readme_text(kind: str, skill: str | None = None) -> str:
    """The text of a ``readme.md`` of ``kankan.tune``: ``kind`` ``tune`` is the folder's own, ``skills-override`` and
    ``skills-extend`` are those of the two folders, and with ``skill`` the one of that skill's folder inside them."""
    if skill is not None and skill not in SKILLS:
        raise ValueError(f"unknown skill {skill}")
    if kind == "tune" and skill is None:
        return messages.TUNE_README
    if kind == "skills-override":
        template = messages.TUNE_README_OVERRIDE if skill is None else messages.TUNE_README_OVERRIDE_SKILL
    elif kind == "skills-extend":
        template = messages.TUNE_README_EXTEND if skill is None else messages.TUNE_README_EXTEND_SKILL
    else:
        raise ValueError(f"unknown readme {kind}")
    return template.format(skill=skill, covers=skill_covers(skill) if skill else "")


def ensure_structure(main_checkout: str | Path, *, write: bool = True) -> list[str]:
    """Create the files of ``kankan.tune`` that are missing (skills technical §3.4): ``readme.md``, ``.gitignore``
    (listing ``config.local.properties``), both properties files, the readmes of ``skills-override`` and
    ``skills-extend`` and of each of their six skill folders. Existing files are never rewritten, except that the
    properties files get the documentation lines they lack. Returns the files created or completed, relative to the
    main checkout; with ``write=False`` it only reports them."""
    folder = Path(main_checkout) / TUNE_DIR
    changed: list[str] = []

    def create(relative: str, text: str) -> None:
        path = folder / relative
        if path.exists():
            return
        changed.append(f"{TUNE_DIR}/{relative}")
        if write:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")

    create("readme.md", readme_text("tune"))
    create(".gitignore", f"{LOCAL_FILE}\n")
    for name, local in ((COMMITTED_FILE, False), (LOCAL_FILE, True)):
        if maintain_file(folder / name, local, write=write):
            changed.append(f"{TUNE_DIR}/{name}")
    for kind in ("skills-override", "skills-extend"):
        create(f"{kind}/readme.md", readme_text(kind))
        for skill in SKILLS:
            create(f"{kind}/{skill}/readme.md", readme_text(kind, skill))
    return changed


# ---------------------------------------------------------------------- effective skills

_FRONT_MATTER_DELIMITER = "---"
_HEADER_COMMENT = re.compile(r"<!-- kankan skill [^\n]* -->\r?\n")
_COVERS = re.compile(r"Covers (.+?)\. Use when .+\.")


def shipped_skills_dir() -> Path:
    """The folder of the shipped skills in the installed package: ``<skill>/SKILL.md`` and ``<skill>/LOADER.md``."""
    return Path(__file__).parent / "skills"


def _check_skill(skill: str) -> None:
    if skill not in SKILLS:
        raise KankanError(Status.USAGE_ERROR, messages.SKILL_UNKNOWN.format(skill=skill, skills=", ".join(SKILLS)))


def split_front_matter(text: str) -> tuple[str, str]:
    """``(front matter, body)``: the front matter is the block from a first line ``---`` to the next line ``---``
    inclusive, or empty when the text does not start with one (a block that is never closed is not front matter).
    ``front + body`` is always ``text``."""
    lines = text.splitlines(keepends=True)
    if lines and lines[0].rstrip() == _FRONT_MATTER_DELIMITER:
        for index in range(1, len(lines)):
            if lines[index].rstrip() == _FRONT_MATTER_DELIMITER:
                return "".join(lines[:index + 1]), "".join(lines[index + 1:])
    return "", text


def skill_covers(skill: str) -> str:
    """What ``skill`` covers, as its shipped ``description`` says it (``Covers <what>. Use when <when>.``): the text of
    the ``kankan.tune`` readmes of the skill (skills technical §3.4)."""
    front = split_front_matter((shipped_skills_dir() / skill / SKILL_FILE).read_text(encoding="utf-8"))[0]
    for line in front.splitlines():
        match = _COVERS.fullmatch(line[len("description: "):]) if line.startswith("description: ") else None
        if match:
            return match.group(1)
    raise KankanError(Status.INTERNAL_ERROR, messages.SKILL_NO_DESCRIPTION.format(skill=skill))


@dataclass
class EffectiveSkill:
    """The skill a project's agents read. ``origin`` is ``default``, ``overridden``, ``extended`` or ``overridden and
    extended``; ``sources`` are the files of ``kankan.tune`` it is made of, relative to the main checkout (the override
    first); ``warnings`` say which files were ignored; ``folder`` is where ``materialize`` puts the skill for the
    git common directory given (``None`` without one)."""
    skill: str
    text: str
    origin: str
    sources: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    folder: Path | None = None


def _skill_source(main_checkout: Path, kind: str, skill: str) -> tuple[str, str | None, str | None]:
    """The file ``<kind>/<skill>/SKILL.md`` of ``kankan.tune``: ``(label, text, warning)``. The text is ``None`` when
    the file is missing (no warning), unreadable, not UTF-8 or empty after its front matter (a warning)."""
    label = f"{TUNE_DIR}/{kind}/{skill}/{SKILL_FILE}"
    try:
        raw = (main_checkout / label).read_bytes()
    except (FileNotFoundError, NotADirectoryError):
        return label, None, None
    except OSError as err:
        return label, None, messages.SKILL_WARNING_UNREADABLE.format(file=label, reason=err.strerror or err)
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return label, None, messages.SKILL_WARNING_NOT_UTF8.format(file=label)
    header = _HEADER_COMMENT.match(text)  # the first line of what ``skill show`` prints, when it was copied whole
    text = text[header.end():] if header else text
    if not split_front_matter(text)[1].strip():
        return label, None, messages.SKILL_WARNING_EMPTY.format(file=label)
    return label, text, None


def effective(main_checkout: str | Path | None, skill: str, gcd: str | Path | None = None) -> EffectiveSkill:
    """The effective skill of a project (skills technical §3.1), read from the working tree of its main checkout (never
    from an agent's worktree): the override when it is valid, else the shipped skill, then the extension appended after
    a line naming its file. An override keeps its own front matter, or gets the shipped one when it has none; an
    extension's front matter is dropped. A file that is unreadable or empty is ignored with a warning. Without a main
    checkout (outside any project) the result is the shipped skill. UsageError for a name that is not a skill."""
    _check_skill(skill)
    shipped = (shipped_skills_dir() / skill / SKILL_FILE).read_text(encoding="utf-8")
    result = EffectiveSkill(skill, shipped, messages.SKILL_ORIGIN_DEFAULT,
                            folder=Path(gcd) / "kankan" / "skills" / skill if gcd is not None else None)
    if main_checkout is None:
        return result
    root = Path(main_checkout)
    label, override, warning = _skill_source(root, OVERRIDE_DIR, skill)
    if warning:
        result.warnings.append(warning)
    if override is not None:
        front, body = split_front_matter(override)
        result.text = override if front else split_front_matter(shipped)[0] + body
        result.origin = messages.SKILL_ORIGIN_OVERRIDDEN
        result.sources.append(label)
    label, extension, warning = _skill_source(root, EXTEND_DIR, skill)
    if warning:
        result.warnings.append(warning)
    if extension is not None:
        marker = messages.SKILL_EXTENSION_MARKER.format(source=label)
        result.text = f"{result.text.rstrip()}\n\n{marker}\n\n{split_front_matter(extension)[1].strip()}\n"
        result.origin = (messages.SKILL_ORIGIN_BOTH if override is not None else messages.SKILL_ORIGIN_EXTENDED)
        result.sources.append(label)
    return result


def claim_note(main_checkout: str | Path | None, phase: str) -> str:
    """What the claim comment says of the skills of ``phase`` (``analysis``, ``impl``, ``review`` or ``integration``)
    that are overridden or extended, for example ``(skills: kankan-review overridden, kankan-workflow extended)``
    (skills technical §3.3); empty when all of them are the defaults. ValueError for another phase."""
    if phase not in PHASE_SKILLS:
        raise ValueError(f"unknown phase {phase}")
    parts = []
    for skill in sorted({"kankan-workflow", *PHASE_SKILLS[phase]}):
        origin = effective(main_checkout, skill).origin
        if origin != messages.SKILL_ORIGIN_DEFAULT:
            parts.append(f"{skill} {origin}")
    return messages.SKILL_CLAIM_NOTE.format(skills=", ".join(parts)) if parts else ""


def _companions(folder: Path) -> list[Path]:
    """The files of an override or extension folder that belong next to the effective skill: everything but its
    ``SKILL.md`` and its ``readme.md`` (kankan's own documentation of the folder)."""
    found = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder)
        if path.is_file() and not (len(relative.parts) == 1 and relative.name.lower() in (SKILL_FILE.lower(), "readme.md")):
            found.append(path)
    return found


def _skill_signature(main_checkout: Path, skill: str) -> list[list[Any]]:
    """What the materialized folder is made of, as ``[file, modification time, size]`` of the shipped skill and of
    every file of the two source folders (so an added or removed file is noticed too), plus the kankan version."""
    entries: list[list[Any]] = [["kankan", __version__, 0]]
    paths = [shipped_skills_dir() / skill / SKILL_FILE]
    for kind in (OVERRIDE_DIR, EXTEND_DIR):
        folder = main_checkout / TUNE_DIR / kind / skill
        paths += sorted(path for path in folder.rglob("*") if path.is_file()) if folder.is_dir() else []
    for path in paths:
        try:
            info = os.stat(path)
            entries.append([str(path), info.st_mtime_ns, info.st_size])
        except OSError:
            entries.append([str(path), None, None])
    return entries


def materialize(gcd: str | Path, skill: str, main_checkout: str | Path | None = None) -> Path:
    """Make the effective ``skill`` of the project of ``gcd`` (its git common directory) available as the folder
    ``<gcd>/kankan/skills/<skill>/``: the effective ``SKILL.md`` and, copied, the other files of the override and the
    extension folders (the extension's winning a name clash), so scripts and references sit next to the skill (skills technical §3.2). Under the lock ``<gcd>/kankan/skills.lock``, the folder is built beside the final one
    and replaced by renames; it is rebuilt only when a source file changed (modification time or size), appeared or
    disappeared, or kankan was upgraded. ``main_checkout`` defaults to the parent of ``gcd``."""
    _check_skill(skill)
    gcd = Path(gcd)
    main = Path(main_checkout) if main_checkout is not None else gcd.parent
    skills = gcd / "kankan" / "skills"
    target = skills / skill
    stamp = skills / f".{skill}.stamp"
    with file_lock(gcd / "kankan" / "skills.lock", what="skills lock"):
        signature = _skill_signature(main, skill)  # before reading the texts: a change in between shows up next time
        try:
            if json.loads(stamp.read_text(encoding="utf-8")) == signature and target.is_dir():
                return target
        except (OSError, ValueError):
            pass
        skills.mkdir(parents=True, exist_ok=True)
        for leftover in [*skills.glob(f".build-{skill}-*"), *skills.glob(f".old-{skill}-*")]:
            shutil.rmtree(leftover, ignore_errors=True)  # a build that crashed: nobody else builds under the lock
        result = effective(main, skill, gcd)
        building = Path(tempfile.mkdtemp(prefix=f".build-{skill}-", dir=skills))
        old = skills / f".old-{skill}-{os.getpid()}"
        try:
            os.chmod(building, 0o755)
            for kind in (OVERRIDE_DIR, EXTEND_DIR):  # the override first: the extension's files win a name clash
                folder = main / TUNE_DIR / kind / skill
                for path in _companions(folder) if folder.is_dir() else []:
                    destination = building / path.relative_to(folder)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, destination)
            (building / SKILL_FILE).write_text(result.text, encoding="utf-8")
            if os.path.lexists(target):
                os.rename(target, old)
            os.rename(building, target)
        except BaseException:
            shutil.rmtree(building, ignore_errors=True)
            if os.path.lexists(old) and not os.path.lexists(target):
                os.rename(old, target)  # keep the previous folder when the swap itself failed
            raise
        shutil.rmtree(old, ignore_errors=True)
        stamp.write_text(json.dumps(signature), encoding="utf-8")
    return target
