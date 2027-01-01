"""Per-harness adapters and screen classification (agents technical §2, §5.4): the adapter of a harness is the shipped ``adapters_default.json`` deep-merged with
``~/.config/kankan/agents.json`` and ``kankan.tune/agents.json`` of the main checkout (a ``null`` deletes a key), and
every model carries the family, version and variant that make agent types."""

from __future__ import annotations

import json
import os
import re
import math
import shutil
import string
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from functools import lru_cache
from importlib import resources
from itertools import takewhile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Collection, Iterable, List, Mapping, Optional, TypedDict, cast

from kankan import messages
from kankan.agentstatus import STATUSES, Status as AgentStatus, StatusConfig
from kankan.errors import KankanError, Status
from kankan.tune import TUNE_DIR

_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)")
_URL = re.compile(r"https?://\S*")
_FLAGS = re.I | re.M


CACHE_REPORTERS = ("claude_status_line",)  # the mechanisms kankan knows for an exact cache expiry (agents T§5.7)
DEFAULT_PROMPT_CACHE = {"expiry": "estimated", "lifetime_minutes": 30, "reporter": None}
# one check item per combination on a flat checklist; Trello caps a checklist at 200 items. A named catalog's models
# (devin-harness T§2) are never counted: its checklists are choice trees
MAX_COMBINATIONS = 200
# The parts of an agent type ``<harness>-<family><version>-<effort>`` (agents T§2.3): every name must parse back.
_HARNESS = re.compile(r"[a-z][a-z0-9]*")
_FAMILY = re.compile(r"[a-z]+")
_VARIANT = re.compile(r"[a-z]*")
_VERSION = re.compile(r"[0-9]+(\.[0-9]+)*")
_EFFORT = re.compile(r"[a-z]+")
_COLOR = re.compile(r"([a-z]+(_[a-z]+)?)?")


class _ModelRequired(TypedDict):
    family: str
    version: str
    variant: str
    display: str
    efforts: list[str]


class ModelDefinition(_ModelRequired, total=False):
    """One model of an adapter, keyed by the slug of the harness's ``--model`` argument. The ``version`` keeps its dots
    (``5.5``); ``efforts`` are the supported efforts, highest first. The optional keys belong to catalog models with
    their own names (devin-harness T§4), absent for Claude Code and Codex: ``name`` (the model name of the type),
    ``levels`` (the tree values in ``devin_catalog.LEVELS`` order, empty for none), ``version_key`` (the numbers of the
    version, its sort key), ``cost`` (``free`` or ``paid``), ``kind`` (``single`` or ``fusion``) and ``maker``. A
    fusion model's ``family`` and ``version`` are its lead's."""
    name: str
    levels: list[str]
    version_key: list[int]
    cost: str
    cost_tier: str
    cost_summary: str
    kind: str
    maker: str


class _CatalogSource(TypedDict, total=False):
    command: list[str]
    file: str
    protocol: str  # how the command answers (CATALOG_PROTOCOLS); ``json`` when absent


CATALOG_PROTOCOLS = ("json", "claude-stream-json", "devin-json", "agy-tsv")
# devin-harness T§2: a catalog that names its own models; its adapter takes no ``models`` list
NAMED_CATALOGS = frozenset({"devin-json", "agy-tsv"})
NAMED_MODELS_REFUSED = "{harness} models come from its catalog; name them with `names`"
# harness-usage T§2: how the usage allowance of a harness is read
USAGE_PROTOCOLS = ("claude-usage", "codex-app-server", "devin-screen", "agy-json")

# strong-weak T§10, devin-harness T§9: ``from`` is the directory the ``files`` are linked from (a path, ``~`` expanded);
# without it, the home variable's own value
_ModelCheckHome = TypedDict("_ModelCheckHome", {"env": str, "files": list[str], "from": str}, total=False)


@dataclass
class Adapter:
    type: str
    command: List[str]
    new_conversation: str
    submit_key: str
    queue_while_working: bool
    ready: List[str]
    working: List[str]
    limit: List[str]
    limit_reset: List[str]
    trust: List[str]
    trust_answer: List[str]
    known: list[dict[str, Any]] = field(default_factory=list)
    login_check: List[str] = field(default_factory=list)
    full_access: List[str] = field(default_factory=list)  # arguments that must be in `command` (agents T§2.2)
    models: dict[str, ModelDefinition] = field(default_factory=dict)
    model_args: List[str] = field(default_factory=list)
    effort_args: List[str] = field(default_factory=list)
    exit_command: str = "/exit"
    submit_delay_seconds: float = 0
    exit_timeout_seconds: float = 20
    start_timeout_seconds: float = 120
    models_from: _CatalogSource = field(default_factory=_CatalogSource)
    version_command: List[str] = field(default_factory=list)
    model_check: List[str] = field(default_factory=list)
    model_check_home: _ModelCheckHome = field(default_factory=_ModelCheckHome)
    # inspector T§2: the private home of an Inspector run (same shape as ``model_check_home``, which it defaults to)
    inspector_home: _ModelCheckHome = field(default_factory=_ModelCheckHome)
    model_check_timeout_seconds: float = 90
    model_check_retry_seconds: float = 600
    # claude-model-checks T§1: a model check's output line that rejects the selection (it must also name the model or
    # the effort); empty keeps the harness's earlier reading of a check, where any failed exit is a rejection
    model_rejected: List[str] = field(default_factory=list)
    # claude-model-checks T§1: the labels of the ``limit`` causes, ``[pattern, label]`` in order of preference
    limit_causes: List[List[str]] = field(default_factory=list)
    restart_keep: List[str] = field(default_factory=list)
    # how the prompt cache's expiry is known (agents T§5.7): exact with a reporter, or estimated from the last turn's end
    prompt_cache: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_PROMPT_CACHE))
    # Logged-out agents and their login (agents T§8)
    logged_out: List[str] = field(default_factory=list)
    logged_out_layout: List[str] = field(default_factory=list)  # all must match too, unless the login check confirms
    login_expiring: List[str] = field(default_factory=list)
    login_check_confirms: bool = True
    # claude-model-checks T§1: the output of a failed ``login_check`` that confirms the logout; empty: any failure does
    login_check_out: List[str] = field(default_factory=list)
    login_command: List[str] = field(default_factory=list)
    login_url: str = ""
    login_user_code: str = ""
    login_code_prompt: str = ""
    login_files: List[str] = field(default_factory=list)
    login_restart: bool = True
    # Harness prompts (agents T§9): every pattern must match; ``harness_operation`` extracts the group ``op``
    harness_prompt: List[str] = field(default_factory=list)
    harness_operation: str = ""
    status: StatusConfig | None = None
    # agents T§5.8: what may precede the limit wording on its line (the harness marker and a few words); empty means
    # leading whitespace only
    limit_line_prefix: str = ""
    # the ``limit`` patterns anchored with ``limit_line_prefix``, in the same order, always rebuilt by ``load_adapter``
    # (an ordinary field so that ``dataclasses.replace`` copies it)
    limit_lines: List[str] = field(default_factory=list, repr=False)
    # auto-resume T§7: the messages, with the harness's marker, that end a turn on a temporary error of the model service
    temporary_error: List[str] = field(default_factory=list)
    # agents T§5.4: a prompt line, submitted message or composer; two below a limit message make it stale
    prompt_line: List[str] = field(default_factory=list)
    # background work (background-work T§2): matched only below the last ``prompt_line`` match of a ready screen
    background: List[str] = field(default_factory=list)
    # agents T§2.2: the colour of the agent type labels, the harness's user skill folder and the team review
    # command template with ``{model}`` and ``{effort}`` (skills T§9.1; empty: the harness is not a teammate)
    label_color: str = ""
    skills_dir: str = ""
    teamreview: List[str] = field(default_factory=list)
    # card-cost T§5.2: the arguments of ``teamreview`` that keep the harness from saving the conversation, which a
    # counted round leaves out
    teamreview_unsaved: List[str] = field(default_factory=list)
    # teamreview-loop T§2: the first and a further request of a team review conversation that can be continued
    # (``{model}``, ``{effort}``, and ``{session}`` in the further one; empty: the conversation is not kept)
    teamreview_keep: List[str] = field(default_factory=list)
    teamreview_continue: List[str] = field(default_factory=list)
    inspector: List[str] = field(default_factory=list)
    # strong-weak T§10: the partner commands, brief mode (``{model}``, ``{effort}``, optional ``{report}``) and fork
    # mode (also ``{session}``; empty: no fork), both with the full-access arguments, and the variable that holds the
    # lead's conversation id in its tools' environment
    partner: List[str] = field(default_factory=list)
    partner_fork: List[str] = field(default_factory=list)
    partner_continue: List[str] = field(default_factory=list)
    session_env: str = ""
    # devin-harness T§3: a harness known only where its command is installed
    optional: bool = False
    # devin-harness T§10: the login command the user runs in a terminal when the harness has no board login
    login_terminal: str = ""
    # harness-usage T§2: ``{"protocol", "command"}``; empty: the allowance is unknown and never read
    usage: dict[str, Any] = field(default_factory=dict)
    # devin-harness T§7: the maker of every model of the harness, else of the models of a family
    maker: str = ""
    makers: dict[str, str] = field(default_factory=dict)
    # devin-harness T§5: the Devin list, model UID -> {name, effort, maker}, every field optional
    names: dict[str, dict[str, str]] = field(default_factory=dict)
    # devin-harness T§4, T§5: what ``load_adapter`` found for doctor, never configured: the catalog's models left out
    # (``[uid, reason]``) and the ``names`` entries whose model the catalog does not list
    catalog_skipped: List[List[str]] = field(default_factory=list, repr=False)
    unlisted_names: List[str] = field(default_factory=list, repr=False)
    # agy-quota-groups T§2: the harness whose merged entry this one inherits (shipped only), its group in the usage
    # report, and the first words of the model IDs that belong to the parent (the others belong to the inheriting one)
    based_on: str = ""
    quota_group: str = ""
    model_families: List[str] = field(default_factory=list)

    if TYPE_CHECKING:
        # A model version probe attaches this observation only after it has finished.
        _check_version: str = field(init=False)


@dataclass
class Classification:
    state: str  # known, harness_prompt, trust, limit, working, logged_out, ready, unknown
    pattern: Optional[str] = None
    answer: Optional[List[str]] = None
    resume_at: Optional[datetime] = None
    resume_window: str | None = None
    background: Optional[str] = None  # the matching ``background`` pattern of a ready screen (background-work T§2)
    # limit-reassign T§1: on a limit screen, how many earlier limit lines of the capture the agent resumed from (a
    # submission then ready, or working, below each before the next limit): a count that grows is a new stall even if
    # no poll saw the resume
    limit_resumes: int = 0
    # agy-quota-resume T§1: the row of the capture that states the blocking limit
    limit_row: Optional[str] = field(default=None, compare=False)


# ``all`` names every agent type in card agent headings (workflow T§18.2).
RESERVED_TYPE = "all"
RESERVED_MESSAGE = "the adapter type `all` is reserved"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Objects merge key by key, every other value replaces, a ``null`` deletes the key (agents T§2.1). ``models`` is the
    exception that keeps v1's rule: an override replaces the whole list, so the user can remove and reorder models.
    Neither argument is changed; the result shares their unmerged values, so callers pass data they have just read."""
    result = dict(base)
    for key, value in (override or {}).items():
        if value is None:
            result.pop(key, None)
        elif isinstance(value, dict):
            current = result.get(key)
            result[key] = _deep_merge(current if key != "models" and isinstance(current, dict) else {}, value)  # no null survives
        else:
            result[key] = value
    return result


def _read(path: Path) -> dict[str, Any]:
    try:
        if not path.exists():
            return {}
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        for key, value in data.items():
            if not key.startswith("_") and value is not None and not isinstance(value, dict):
                raise ValueError(f"adapter `{key}` must be an object or null")
            if isinstance(value, dict) and "based_on" in value:
                raise ValueError(f"adapter `{key}`: `based_on` cannot be configured")
        return data
    except (OSError, ValueError) as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter overrides in {path}: {err}")


def sources(main_checkout: Path | None) -> list[Path]:
    """The override files, in the order they apply: the user's, then the project's ``kankan.tune/agents.json`` in the
    main checkout (the repository's own clone, never a worktree)."""
    user = Path(os.path.expanduser("~")) / ".config" / "kankan" / "agents.json"
    return [user] + ([main_checkout / TUNE_DIR / "agents.json"] if main_checkout is not None else [])


def _shipped() -> dict[str, Any]:
    data: dict[str, Any] = json.loads(resources.files("kankan").joinpath("adapters_default.json").read_text())
    return data


def _overrides(main_checkout: Path | None) -> list[dict[str, Any]]:
    return [_read(path) for path in sources(main_checkout)]


@lru_cache(maxsize=None)
def _parents() -> dict[str, str]:
    """Each inheriting harness and the one it is based on (agy-quota-groups T§2), as shipped: no file changes it."""
    return {harness: entry["based_on"] for harness, entry in _shipped().items()
            if isinstance(entry, dict) and "based_on" in entry}


@lru_cache(maxsize=None)
def shipped_sandbox(harness: str) -> tuple[str | None, tuple[str, ...], str | None]:
    """The ``env``, ``files`` and ``from`` of the ``model_check_home`` that ``harness`` has as shipped, after
    inheritance."""
    home = _merged([]).get(harness, {}).get("model_check_home", {})
    return home.get("env"), tuple(home.get("files", [])), home.get("from")


def program(harness: str) -> str:
    """The program of ``harness`` (agy-quota-groups T§1), named as the harness that defines it: what is installed,
    signed in and keeps conversations. Harnesses that differ only in their quota share it."""
    return _parents().get(harness, harness)


def program_harnesses(harness: str) -> list[str]:
    """Every shipped harness of the program of ``harness``, the defining one first."""
    main = program(harness)
    return [main, *(name for name, parent in _parents().items() if parent == main)]


def _merged(overrides: list[dict[str, Any]]) -> dict[str, Any]:
    """The shipped entries with every layer applied. An inheriting harness starts from the finished entry of its
    parent, takes its own shipped entry and then its own entry of each layer, and follows its parent in the order; it
    goes with a parent that is missing or ``null`` (agy-quota-groups T§2)."""
    shipped, parents = _shipped(), _parents()
    data = _layered({key: entry for key, entry in shipped.items() if key not in parents},
                    [{key: entry for key, entry in override.items() if key not in parents} for override in overrides])
    result: dict[str, Any] = {}
    for key, entry in data.items():
        result[key] = entry
        for harness in (name for name, parent in parents.items() if parent == key and isinstance(entry, dict)):
            own = {harness: _deep_merge(entry, shipped[harness])}
            result.update(_layered(own, [{harness: override[harness]} for override in overrides if harness in override]))
    return result


def _layered(data: dict[str, Any], overrides: list[dict[str, Any]]) -> dict[str, Any]:
    for override in overrides:
        for harness, entry in override.items():
            if isinstance(entry, dict) and entry.get("partner") == []:
                entry = dict(entry)
                entry.setdefault("partner_fork", [])
                entry.setdefault("partner_continue", [])
                override = {**override, harness: entry}
        for harness, entry in override.items():
            # teamreview-loop T§2: a layer's own command is the one of every round, so the commands that depend on it
            # are cleared unless the layer gives them; a ``null`` counts as given
            if isinstance(entry, dict) and ("teamreview" in entry or "teamreview_keep" in entry):
                entry = dict(entry)
                if "teamreview" in entry:
                    entry.setdefault("teamreview_keep", [])
                entry.setdefault("teamreview_continue", [])
                override = {**override, harness: entry}
        data = _deep_merge(data, override)
    return data


def _override_layer(overrides: list[dict[str, Any]], harness: str) -> int | None:
    """The index of the layer whose ``models`` list for ``harness`` is in force: the last layer that says anything about
    them, when it gives a list (not a ``null``, and not a ``null`` for the whole harness)."""
    layer: int | None = None
    for index, override in enumerate(overrides):
        entry = override.get(harness)
        if isinstance(entry, dict) and "models" in entry:
            layer = index if entry["models"] is not None else None
        elif harness in override and entry is None:
            layer = None
    return layer


def _models_overridden(overrides: list[dict[str, Any]], harness: str) -> bool:
    return _override_layer(overrides, harness) is not None


def models_override_source(main_checkout: Path | None, harness: str) -> Path | None:
    """The user or project file whose model list for ``harness`` is in force, standing in for the harness's catalog
    (doctor-model-refresh T§1); ``None`` when no file sets one."""
    layer = _override_layer(_overrides(main_checkout), harness)
    return None if layer is None else sources(main_checkout)[layer]


def models_overridden(main_checkout: Path | None, harness: str) -> bool:
    """Whether a user or project file gives ``harness`` its own model list, which stands in for the harness's catalog."""
    return models_override_source(main_checkout, harness) is not None


def _entry_installed(entry: object) -> bool:
    """Whether a merged adapter entry's harness is present: always, unless the entry is ``optional`` and its command's
    program is not on ``PATH`` (devin-harness T§3)."""
    if not isinstance(entry, dict) or entry.get("optional") is not True:
        return True
    return _command_on_path(entry)


def _command_on_path(entry: object) -> bool:
    """Whether the program of a merged adapter entry's command is on ``PATH``."""
    command = entry.get("command") if isinstance(entry, dict) else None
    return isinstance(command, list) and bool(command) and isinstance(command[0], str) \
        and shutil.which(command[0]) is not None


def _harness_installed(data: Mapping[str, Any], harness: str) -> bool:
    """Whether the programs of ``harness``'s merged entry in ``data`` are present. An inheriting harness needs its own
    and its parent's, which reads the catalog and signs in for it, whether or not the entries are ``optional``
    (agy-quota-groups F§3)."""
    parent = _parents().get(harness)
    if parent is None:
        return _entry_installed(data.get(harness))
    return _command_on_path(data.get(harness)) and _command_on_path(data.get(parent))


def installed(adapter: Adapter) -> bool:
    """devin-harness T§3: the harness's program is on ``PATH``."""
    return bool(adapter.command) and shutil.which(adapter.command[0]) is not None


def adapter_types(main_checkout: Path | None = None, installed_only: bool = True) -> list[str]:
    """The harnesses that have an adapter (the keys of the merged files, ``null`` entries deleted). An optional harness
    whose program is not installed is left out unless ``installed_only`` is false (devin-harness T§3), and so is an
    inheriting harness without a model in its program's catalog (agy-quota-groups T§2)."""
    data = _merged(_overrides(main_checkout))
    if any(key.lower() == RESERVED_TYPE for key in data):  # headings ignore case
        raise KankanError(Status.CONFIG_ERROR, RESERVED_MESSAGE)
    return [key for key, entry in data.items()
            if not key.startswith("_") and (not installed_only or _harness_installed(data, key) and _has_models(key, entry))]


_CATALOG_UIDS: dict[Path, tuple[tuple[int, int, int], frozenset[str] | None]] = {}  # catalog file -> its state, its models


def _catalog_uids(harness: str) -> frozenset[str] | None:
    """The models of the cached catalog of ``harness``'s program that are, or with a name could be, offered; ``None``
    before the first reading. Kept while the file is unchanged: ``adapter_types`` runs many times per cycle."""
    from kankan.model_catalog import cache_path, cached
    path = cache_path(harness)
    try:
        found = path.stat()
    except OSError:
        return None
    state = (found.st_mtime_ns, found.st_size, found.st_ino)
    known = _CATALOG_UIDS.get(path)
    if known is not None and known[0] == state:
        return known[1]
    catalog = cached(harness)
    uids = None if catalog is None else frozenset(
        [*catalog["models"], *catalog.get("colliding", {}), *catalog.get("unnamed", {})])
    _CATALOG_UIDS[path] = (state, uids)
    return uids


def _has_models(harness: str, entry: Mapping[str, Any]) -> bool:
    """Whether an inheriting harness has a model in the last catalog read; every other harness counts as having one."""
    if harness not in _parents():
        return True
    families = entry.get("model_families", [])
    if not _valid_families(families):  # the shipped list decides; ``load_adapter`` then reports the invalid one
        families = _merged([])[harness].get("model_families", [])
    return any(_in_families(families, True, uid) for uid in _catalog_uids(harness) or ())


def _valid_families(families: object) -> bool:
    return isinstance(families, list) and all(
        isinstance(word, str) and re.fullmatch(r"[a-z0-9]+", word) for word in families)


def _in_families(families: Collection[object], inherits: bool, uid: str) -> bool:
    if not families:
        return True
    return (re.split(r"[-.]", uid.lower(), maxsplit=1)[0] in families) != inherits


def in_group(adapter: Adapter, uid: str) -> bool:
    """Whether the model ``uid`` of the program's catalog belongs to ``adapter`` (agy-quota-groups T§2): the first word
    of its ID is one of ``model_families``, and the opposite for an inheriting harness."""
    return _in_families(adapter.model_families, bool(adapter.based_on), uid)


def shipped_types() -> list[str]:
    """The harnesses of the shipped adapters, installed or not: for ``destroy``, which works with an unreadable
    adapter file (phase-labels T§5)."""
    return [key for key in _shipped() if not key.startswith("_")]


def optional_harness(harness: str) -> bool:
    """devin-harness T§3: the shipped adapter of ``harness`` is optional (Devin)."""
    return bool(_merged([]).get(harness, {}).get("optional"))


def absent_harness(main_checkout: Path | None, harness: str) -> bool:
    """devin-harness T§3: ``harness`` has an adapter but is optional and not installed, or it has no model in its
    program's catalog (agy-quota-groups T§2)."""
    return harness in adapter_types(main_checkout, installed_only=False) and \
        harness not in adapter_types(main_checkout)


def lacks_models(main_checkout: Path | None, harness: str) -> bool:
    """Whether the absent ``harness`` inherits its adapter and both its own command and its parent's are installed, so
    that only the models are missing (agy-quota-groups T§2)."""
    return harness in _parents() and _harness_installed(_merged(_overrides(main_checkout)), harness)


def catalog_unread(harness: str) -> bool:
    """Whether the catalog of ``harness``'s program was never read, or cannot be read back."""
    return _catalog_uids(harness) is None


def absent_reason(main_checkout: Path | None, harness: str) -> str | None:
    """Why ``harness`` has an adapter but cannot be used (agy-quota-groups F§3); ``None`` when it can."""
    if not absent_harness(main_checkout, harness):
        return None
    if not lacks_models(main_checkout, harness):
        return messages.HARNESS_NOT_INSTALLED.format(harness=harness)
    if catalog_unread(harness):
        return messages.DEVIN_CATALOG_UNREAD.format(harness=program(harness))
    return messages.HARNESS_NO_MODELS.format(harness=harness)


def expand(template: list[str], **values: str) -> list[str]:
    return [arg.format_map(values) for arg in template]


def template_program(template: list[str], **values: str) -> Optional[str]:
    """Where the program of ``template`` is found, or None. Only its first argument is expanded; a placeholder that
    ``values`` does not give counts as empty."""
    return shutil.which(template[0].format_map(defaultdict(str, values)))


def start_command(adapter: Adapter, model: str, effort: str) -> list[str]:
    """The command that starts the harness with ``model`` (its ``--model`` slug) and ``effort``."""
    return list(adapter.command) + expand(adapter.model_args, model=model) + expand(adapter.effort_args, effort=effort)


def version_key(version: str) -> tuple[int, ...]:
    """``5.5`` → ``(5, 5)``: versions compare numerically, part by part (``6.10`` is newer than ``6.9``)."""
    return tuple(int(part) for part in version.split("."))


def compact(model: ModelDefinition) -> str:
    """The compact name of a model in agent types: family, version without dots and variant (``opus55``, ``gpt61sol``)."""
    return model["family"] + model["version"].replace(".", "") + model["variant"]


def model_name(model: ModelDefinition) -> str:
    """The model name of a type (devin-harness T§4): the catalog's or the Devin list's ``name``, else the compact name."""
    return model.get("name") or compact(model)


def effort_in_model(adapter: Adapter) -> bool:
    """devin-harness T§2: an adapter without ``effort_args`` passes the effort as part of the model UID."""
    return not adapter.effort_args


def catalog_levels(adapter: Adapter) -> tuple[str, ...]:
    from kankan import devin_catalog, settingtree
    return devin_catalog.LEVELS if adapter.models_from.get("protocol") == "devin-json" else settingtree.LEVELS


def named_catalog(adapter: Adapter) -> bool:
    """devin-harness T§4: the adapter's models come from a catalog that names them (Devin's)."""
    return adapter.models_from.get("protocol") in NAMED_CATALOGS


def maker(adapter: Adapter, model: ModelDefinition) -> str:
    """devin-harness T§7: the model's maker (the Devin list's), else the family's in ``makers``, else the harness's,
    else the family itself. A fusion model's family is its lead's."""
    return model.get("maker") or adapter.makers.get(model["family"]) or adapter.maker or model["family"]


def display(model: ModelDefinition) -> str:
    """The display name of a model (claim comments, ``status``, review headers): the catalog's, else ``<family>
    <version>`` with the variant appended."""
    return model["display"] or _derived_display(model["family"], model["version"], model["variant"])


def _derived_display(family: str, version: str, variant: str) -> str:
    return f"{family} {version}" + (f" {variant}" if variant else "")


def _name(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not any(char in value for char in "\r\n\x00")


def normalize_models(raw: object) -> dict[str, ModelDefinition]:
    """Validate a model list and fill the optional keys (``variant``: empty, ``display``: derived), keeping its order.
    Raises ValueError. Every offered type must parse back from its name (agents T§2.3), so the parts are restricted and
    two models may not share a compact name."""
    if not isinstance(raw, dict) or not raw:
        raise ValueError("models must be a nonempty object")
    result: dict[str, ModelDefinition] = {}
    compacts: dict[str, str] = {}
    combinations = 0
    for slug, value in raw.items():
        if not _name(slug) or not isinstance(value, dict):
            raise ValueError(f"invalid model {slug!r}")
        family, version, variant = value.get("family"), value.get("version"), value.get("variant", "")
        if not isinstance(family, str) or not _FAMILY.fullmatch(family):
            raise ValueError(f"{slug}: family must be lowercase letters, such as opus")
        if not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError(f"{slug}: version must be digits with optional dots, such as 5.5")
        if not isinstance(variant, str) or not _VARIANT.fullmatch(variant):
            raise ValueError(f"{slug}: variant must be lowercase letters or empty")
        if variant == "base":
            raise ValueError(f"{slug}: variant base is reserved for setting cards, use another name")
        efforts = value.get("efforts")
        if not isinstance(efforts, list) or not efforts or len(efforts) != len(set(map(str, efforts))) \
                or not all(isinstance(effort, str) and _EFFORT.fullmatch(effort) for effort in efforts):
            raise ValueError(f"{slug}: efforts must be a nonempty unique list of lowercase words")
        shown = value.get("display") or _derived_display(family, version, variant)
        if not _name(shown):
            raise ValueError(f"{slug}: display must be one line of text")
        model: ModelDefinition = {"family": family, "version": version, "variant": variant, "display": shown,
                                  "efforts": list(efforts)}
        name = compact(model)
        if name in compacts:
            raise ValueError(f"{compacts[name]} and {slug} have the same compact name {name}")
        compacts[name] = slug
        combinations += len(efforts)
        result[slug] = model
    if combinations > MAX_COMBINATIONS:
        raise ValueError(f"at most {MAX_COMBINATIONS} model/effort combinations are supported")
    return result


def _template(argv: object, allowed: Collection[str], required: Iterable[str] = ()) -> None:
    if not isinstance(argv, list) or not all(isinstance(arg, str) and "\x00" not in arg for arg in argv):
        raise ValueError("argument template must be a string list")
    fields = []
    for arg in argv:
        for _, name, spec, conversion in string.Formatter().parse(arg):
            if name is not None:
                if name not in allowed or spec or conversion:
                    raise ValueError(f"invalid placeholder {name!r}")
                fields.append(name)
    if any(fields.count(name) != 1 for name in required):
        raise ValueError(f"template must contain each of {required} exactly once")


def _placeholders(argv: list[str]) -> list[str]:
    return [name for arg in argv for _, name, _, _ in string.Formatter().parse(arg) if name is not None]


_ERROR_LABEL = re.compile(r"^[ \t]*(?:[A-Za-z]+[ \t]+){0,2}error:[ \t]*", re.I | re.M)


def _required(adapter: Adapter, *names: str) -> list[str]:
    """The placeholders a template must hold: ``{effort}`` only when the effort has its own arguments (devin-harness
    T§2: an effort-in-model adapter's templates may omit it)."""
    return [name for name in names if name != "effort" or not effort_in_model(adapter)]


def _contains_args(argv: list[str], seq: list[str]) -> bool:
    """Whether ``argv`` holds ``seq`` as a contiguous sequence; False when ``seq`` is empty."""
    return bool(seq) and any(argv[i:i + len(seq)] == seq for i in range(len(argv) - len(seq) + 1))


def has_full_access(adapter: Adapter, argv: list[str]) -> bool:
    """Whether ``argv`` holds the adapter's full-access arguments as a contiguous sequence; False when it has none."""
    return _contains_args(argv, adapter.full_access)


def has_shipped_full_access(harness: str, argv: list[str]) -> bool:
    """``has_full_access`` against the harness's shipped arguments, which no adapter layer can change."""
    entry = _merged([]).get(harness)
    access = entry.get("full_access") if isinstance(entry, dict) else None
    return isinstance(access, list) and _contains_args(argv, access)


def _check_placeholders(adapter: Adapter, key: str, allowed: Collection[str], required: Iterable[str]) -> None:
    """The template ``key``, when set, holds only ``allowed`` placeholders, each of ``required`` once, and each of the
    optional ones at most once."""
    argv = getattr(adapter, key)
    _template(argv, allowed, required if argv else [])
    placeholders = _placeholders(argv)
    for name in ("report", "partner_session", "export"):
        if placeholders.count(name) > 1:
            raise ValueError(f"{key} must contain {{{name}}} at most once")


def saved_teamreview(adapter: Adapter) -> list[str]:
    """The ``teamreview`` template that saves the conversation (card-cost T§5.2)."""
    return [arg for arg in adapter.teamreview if arg not in adapter.teamreview_unsaved]


def _check_teamreview_loop(adapter: Adapter) -> None:
    """teamreview-loop T§2: the placeholders and dependencies of the continuable team review templates; unlike a
    partner's, they need no full access."""
    _check_placeholders(adapter, "teamreview_keep", {"model", "effort", "report", "partner_session", "export"},
                        _required(adapter, "model", "effort"))
    _check_placeholders(adapter, "teamreview_continue", {"model", "effort", "session", "report", "export"},
                        _required(adapter, "model", "effort", "session"))
    if adapter.teamreview_keep and not adapter.teamreview:
        raise ValueError("teamreview_keep needs a teamreview template")
    if adapter.teamreview_continue and not adapter.teamreview_keep:
        raise ValueError("teamreview_continue needs a teamreview_keep template")


def _check_partner(adapter: Adapter) -> None:
    """Validate placeholders, the full-access argument sequence and template dependencies (partner-continue T§2)."""
    for key, allowed, required in (
            ("partner", {"model", "effort", "report", "partner_session", "export"},
             _required(adapter, "model", "effort")),
            ("partner_fork", {"model", "effort", "session", "report", "partner_session", "export"},
             _required(adapter, "model", "effort", "session")),
            ("partner_continue", {"model", "effort", "session", "report", "export"},
             _required(adapter, "model", "effort", "session"))):
        _check_placeholders(adapter, key, allowed, required)
        argv = getattr(adapter, key)
        access = adapter.full_access
        if argv and access and not has_full_access(adapter, argv):
            raise ValueError(f"{key} must contain the full-access arguments {' '.join(access)}")
        if key != "partner" and argv and not adapter.partner:
            raise ValueError(f"{key} needs a partner template")
    if not isinstance(adapter.session_env, str) or (
            adapter.session_env and not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", adapter.session_env)):
        raise ValueError("session_env must be an environment variable name")


def probe_text(output: str) -> str:
    """A one-shot run's output as its diagnostics are matched: cleaned, each line's error label (``Error:``,
    ``API Error:``, ``ERROR:``) removed so that the line-anchored patterns apply (strong-weak T§6.3,
    claude-model-checks T§1)."""
    return _ERROR_LABEL.sub("", clean(output))


def partner_failure(adapter: Adapter, output: str) -> Optional[str]:
    """strong-weak T§6.3 step 7: ``usage_limit`` or ``logged_out`` when the end of a partner's output (a non-interactive
    run that exited non-zero) shows the harness's usage limit (the line-anchored ``limit`` patterns) or a logout (the
    ``logged_out`` patterns, without the screen layout of an interactive login dialog); otherwise None."""
    # a non-interactive run prints its errors after a label (``Error:``, ``API Error:``, ``ERROR:``) that the screen's
    # line prefix does not accept as a word: the label is dropped, the line anchoring kept
    text = probe_text(output)
    if _limit_match(adapter, text) is not None:
        return "usage_limit"
    if _first(adapter.logged_out, text) is not None:
        return "logged_out"
    return None


def _check_usage(adapter: Adapter) -> None:
    """harness-usage T§2: ``usage`` is empty, or a known protocol with a command without placeholders."""
    usage = adapter.usage
    if usage == {}:
        return
    if not isinstance(usage, dict) or set(usage) != {"protocol", "command"} or usage["protocol"] not in USAGE_PROTOCOLS:
        raise ValueError(f"usage must hold a command and a protocol, one of {', '.join(USAGE_PROTOCOLS)}")
    command = usage["command"]
    if not command or not isinstance(command, list):
        raise ValueError("usage command must be a nonempty string list")
    _template(command, set())


def _check_group(adapter: Adapter) -> None:
    """agy-quota-groups T§2: ``quota_group`` a string, ``model_families`` lowercase words."""
    if not isinstance(adapter.quota_group, str):
        raise ValueError("quota_group must be a string")
    if not _valid_families(adapter.model_families):
        raise ValueError("model_families must be a list of lowercase words")


def load_adapter(main_checkout: Path | None, harness: str, *, names: bool = True) -> Adapter:
    """Load the merged configuration and an already prepared catalog; never run discovery here. Of a named catalog,
    an adapter takes the models and the ``names`` entries of its own group (``in_group``). Without ``names`` the
    ``names`` list is left out: an invalid entry must not stop what the harnesses of a program share, the reading of
    the catalog and the login (agy-quota-groups T§2)."""
    if harness.lower() == RESERVED_TYPE:
        raise KankanError(Status.CONFIG_ERROR, RESERVED_MESSAGE)
    overrides = _overrides(main_checkout)
    merged = _merged(overrides).get(harness)
    try:
        if not isinstance(merged, dict) or not merged:
            raise ValueError("no adapter defined")
        if not _HARNESS.fullmatch(harness):
            raise ValueError("a harness name is lowercase letters and digits and starts with a letter: it begins agent types")
        merged = dict(merged)
        if not names:
            merged.pop("names", None)
        merged.pop("seed", None)  # v1 seeds in the user file they share with this version: types come from the board
        named = isinstance(merged.get("models_from"), dict) and merged["models_from"].get("protocol") in NAMED_CATALOGS
        # Models from the agent's catalog (or the shipped list standing in for a missing one) follow the account.
        if not named and not _models_overridden(overrides, harness) and merged.get("models_from"):
            from kankan.model_catalog import cached
            catalog = cached(harness)
            if catalog:
                merged["models"] = catalog["models"]
        merged["status"] = _status_config(merged.get("status"))
        skipped: list[list[str]] = []
        colliding: dict[str, ModelDefinition] = {}
        unnamed: dict[str, ModelDefinition] = {}
        if named:
            if _models_overridden(overrides, harness) or "models" in merged:
                raise ValueError(NAMED_MODELS_REFUSED.format(harness=harness))
            from kankan.model_catalog import cached
            catalog = cached(harness)
            from kankan import devin_catalog, agy_catalog
            catalog_parser = agy_catalog if merged["models_from"]["protocol"] == "agy-tsv" else devin_catalog
            merged["models"] = catalog_parser.validate(catalog["models"] if catalog else {})
            colliding = catalog.get("colliding", {}) if catalog else {}
            unnamed = catalog.get("unnamed", {}) if catalog else {}
            skipped = [list(item) for item in catalog.get("skipped", [])] if catalog else []
        else:
            merged["models"] = normalize_models(merged.get("models"))
        adapter = Adapter(type=harness, **{k: v for k, v in merged.items() if not k.startswith("_")})
        delay = adapter.submit_delay_seconds
        # Bound seconds before any conversion to the platform's sleep interval.
        if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not 0 <= delay <= 2_147_483_647:
            raise ValueError("submit_delay_seconds must be a number from 0 to 2147483647")
        adapter.catalog_skipped = skipped
        missing = [arg for arg in adapter.full_access if arg not in adapter.command]
        if missing:
            raise ValueError(f"command must contain the full-access arguments {' '.join(missing)}")
        _template(adapter.model_args, {"model"}, ["model"])
        _template(adapter.effort_args, {"effort"}, ["effort"] if adapter.effort_args else [])
        _template(adapter.model_check, {"model", "effort"}, _required(adapter, "model", "effort"))
        _template(adapter.teamreview, {"model", "effort"}, _required(adapter, "model", "effort") if adapter.teamreview else [])
        _template(adapter.inspector, {"model", "effort"}, _required(adapter, "model", "effort") if adapter.inspector else [])
        unsaved = adapter.teamreview_unsaved
        if not isinstance(unsaved, list) or not all(isinstance(arg, str) and arg and "\x00" not in arg
                                                    for arg in unsaved):
            raise ValueError("teamreview_unsaved must be a list of non-empty strings")
        _check_teamreview_loop(adapter)
        _check_partner(adapter)
        _template(adapter.version_command, set())
        _template(adapter.models_from.get("command", []), set())
        _template([adapter.models_from.get("file", "")], {"CODEX_HOME", "HOME"})
        if adapter.models_from.get("protocol", "json") not in CATALOG_PROTOCOLS:
            raise ValueError(f"models_from protocol must be one of {', '.join(CATALOG_PROTOCOLS)}")
        for home_key in ("model_check_home", "inspector_home"):
            home: _ModelCheckHome = getattr(adapter, home_key)
            if home:
                if not isinstance(home.get("env"), str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", home["env"]):
                    raise ValueError(f"invalid {home_key} variable")
                for target in home.get("files", []):
                    if Path(target).is_absolute() or ".." in Path(target).parts or not _name(target):
                        raise ValueError(f"{home_key} files must be relative names")
                if not isinstance(home.get("from", ""), str):
                    raise ValueError(f"{home_key} from must be a path")
        for key in ("exit_timeout_seconds", "start_timeout_seconds", "model_check_timeout_seconds", "model_check_retry_seconds"):
            value = getattr(adapter, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be positive")
        _check_prompt_cache(adapter)
        if not _name(adapter.exit_command):
            raise ValueError("invalid exit command")
        _check_login(adapter)
        _check_usage(adapter)
        if not isinstance(adapter.label_color, str) or not _COLOR.fullmatch(adapter.label_color):
            raise ValueError("label_color must be a Trello label colour such as orange or blue_dark")
        if not isinstance(adapter.skills_dir, str):
            raise ValueError("skills_dir must be a string")
        _check_known(adapter)
        _check_background(adapter)
        _check_temporary_error(adapter)
        _check_makers(adapter)
        _check_group(adapter)
        if named:
            adapter.models = {uid: model for uid, model in adapter.models.items() if in_group(adapter, uid)}
            colliding = {uid: model for uid, model in colliding.items() if in_group(adapter, uid)}
            unnamed = {uid: model for uid, model in unnamed.items() if in_group(adapter, uid)}
            skipped = adapter.catalog_skipped = [item for item in skipped if in_group(adapter, item[0])]
            adapter.names = {uid: entry for uid, entry in adapter.names.items() if in_group(adapter, uid)}
            adapter.models, adapter.unlisted_names = _apply_names(adapter, colliding, unnamed)
            adapter.catalog_skipped = [item for item in skipped if item[0] not in adapter.models]
        elif adapter.names:
            raise ValueError("names apply to a harness whose catalog names its models")
        adapter.limit_lines = _anchored_limits(adapter)
        _check_model_check_patterns(adapter)
        for group in (adapter.ready, adapter.working, adapter.limit, adapter.limit_reset, adapter.trust, adapter.restart_keep,
                      adapter.logged_out, adapter.logged_out_layout, adapter.login_expiring, adapter.harness_prompt,
                      adapter.prompt_line, adapter.model_rejected, adapter.login_check_out,
                      [cause[0] for cause in adapter.limit_causes]):
            for pattern in group:
                _compile(pattern)
        for pattern in (adapter.login_url, adapter.login_user_code, adapter.login_code_prompt, adapter.harness_operation):
            if pattern:
                _compile(pattern)
        return adapter
    except (TypeError, ValueError, KeyError) as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter for {harness}: {err}")


_GLOBAL_FLAGS = re.compile(r"^\(\?([aiLmsux]+)\)")


def _scoped(pattern: str) -> str:
    """``pattern`` as one group that keeps its own meaning inside a larger expression: leading global inline flags
    such as ``(?i)`` become the group's scoped flags (``(?i:...)``), so they apply to it alone and stay legal off the
    start, and a verbose pattern's trailing comment ends before the group's closing parenthesis."""
    flags = ""
    match = _GLOBAL_FLAGS.match(pattern)
    while match:
        flags += match.group(1)
        pattern = pattern[match.end():]
        match = _GLOBAL_FLAGS.match(pattern)
    return f"(?{flags}:{pattern}\n)" if "x" in flags else f"(?{flags}:{pattern})"


def _anchored_limits(adapter: Adapter) -> List[str]:
    """Each ``limit`` pattern anchored at the start of a line after ``limit_line_prefix`` (limit-detection T§2), so
    that a limit sentence later in a line of the agent's own reply never counts. The line start is always enforced,
    also for a prefix without its own ``^``."""
    prefix = adapter.limit_line_prefix
    if not isinstance(prefix, str):
        raise ValueError("limit_line_prefix must be a string")
    prefix = prefix or r"^\s*"
    if not isinstance(adapter.limit, list):
        raise ValueError("limit must be a list of patterns")
    _compile(prefix)
    anchored = []
    for pattern in adapter.limit:
        if not isinstance(pattern, str):
            raise ValueError("limit patterns must be strings")
        _compile(pattern)
        composed = f"^{_scoped(prefix)}{_scoped(pattern)}"
        _compile(composed)
        anchored.append(composed)
    return anchored


def _limit_match(adapter: Adapter, text: str) -> Optional[str]:
    """The configured ``limit`` pattern whose anchored form matches ``text``, as ``adapter check`` reports it."""
    for pattern, anchored in zip(adapter.limit, adapter.limit_lines):
        if _compile(anchored).search(text):
            return pattern
    return None


def limit_line(adapter: Adapter, row: str) -> bool:
    """``row`` states a usage limit."""
    return _limit_match(adapter, row) is not None


_MAKER = re.compile(r"[a-z][a-z0-9]*")
_MODEL_NAME = re.compile(r"[a-z][a-z0-9]*")


def _check_makers(adapter: Adapter) -> None:
    """devin-harness T§2, T§3, T§7: ``optional`` a boolean, ``login_terminal`` a string, ``maker`` and the values of
    ``makers`` maker words."""
    if not isinstance(adapter.optional, bool):
        raise ValueError("optional must be true or false")
    if not isinstance(adapter.login_terminal, str):
        raise ValueError("login_terminal must be a string")
    if not isinstance(adapter.maker, str) or adapter.maker and not _MAKER.fullmatch(adapter.maker):
        raise ValueError("maker must be lowercase letters and digits")
    if not isinstance(adapter.makers, dict) or not all(
            isinstance(family, str) and isinstance(value, str) and _MAKER.fullmatch(value)
            for family, value in adapter.makers.items()):
        raise ValueError("makers must map families to lowercase maker names")
    if not isinstance(adapter.names, dict):
        raise ValueError("names must map model UIDs to entries")


def _apply_names(adapter: Adapter, colliding: Optional[Mapping[str, ModelDefinition]] = None,
                 unnamed: Optional[Mapping[str, ModelDefinition]] = None) \
        -> tuple[dict[str, ModelDefinition], list[str]]:
    """devin-harness T§5: the Devin list applied to the catalog's models, to the ``colliding`` ones (left out because
    another model derives the same type) and to the ``unnamed`` ones (left out because kankan cannot name them): a given
    name, effort or maker replaces the derived one (the tree levels stay). Colliding models without an entry whose
    type is still shared only among them stay out, and so do unnamed models without an entry; a colliding model with
    an entry whose tree levels another model also has takes its name as its variant level; an unnamed model takes its
    name as its variant level, its effort as its effort level and, for a fusion model, ``+<name>`` as its sidekick
    level. Returns the models and the entries whose model the catalog does not list. Raises ValueError naming the
    entry for an invalid one, one whose type another model already has, an unnamed model given no name, and a rescued
    model whose setting path another model has or is made of the shown words ``base`` or ``noversion``."""
    levels_order = catalog_levels(adapter)
    variant_at, effort_at, version_at = (levels_order.index(level) for level in ("variant", "effort", "version"))
    sidekick_at = levels_order.index("sidekick") if "sidekick" in levels_order else 0
    candidates = dict(colliding or {})
    rescued_unnamed = {uid: model for uid, model in (unnamed or {}).items() if uid in adapter.names}
    models = {uid: cast(ModelDefinition, dict(model))
              for uid, model in {**adapter.models, **candidates, **rescued_unnamed}.items()}
    unlisted: list[str] = []
    listed = {item[0] for item in adapter.catalog_skipped}
    renamed = {uid for uid, entry in adapter.names.items()
               if isinstance(entry, dict) and (entry.get("name") or entry.get("effort"))}
    for uid, entry in adapter.names.items():
        if not isinstance(entry, dict) or not set(entry) <= {"name", "effort", "maker"}:
            raise ValueError(f"names entry {uid}: give an object with name, effort or maker")
        name, effort, made = entry.get("name"), entry.get("effort"), entry.get("maker")
        if name is not None and (not isinstance(name, str) or not _MODEL_NAME.fullmatch(name)):
            raise ValueError(f"names entry {uid}: a name is lowercase letters and digits starting with a letter")
        if effort is not None and (not isinstance(effort, str) or not _EFFORT.fullmatch(effort)):
            raise ValueError(f"names entry {uid}: an effort is lowercase letters")
        if made is not None and (not isinstance(made, str) or not _MAKER.fullmatch(made)):
            raise ValueError(f"names entry {uid}: a maker is lowercase letters and digits")
        model = models.get(uid)
        if model is None:
            if uid not in listed:  # a UID the catalog lists but left out is doctor's skipped model, not unlisted
                unlisted.append(uid)
            continue
        if uid in rescued_unnamed:
            if not name:
                raise ValueError(f"names entry {uid}: kankan cannot name this model: give a name")
            levels = list(model["levels"])
            levels[variant_at] = name
            levels[effort_at] = effort or model["efforts"][0]
            if model.get("kind") == "fusion":
                levels[sidekick_at] = "+" + name
            model["levels"] = levels
        if name:
            model["name"] = name
        if effort:
            model["efforts"] = [effort]
        if made:
            model["maker"] = made
    groups: dict[tuple[str, str], list[str]] = {}
    for uid, model in models.items():
        groups.setdefault((model_name(model), model["efforts"][0]), []).append(uid)
    for group in groups.values():
        if len(group) > 1 and all(uid in candidates and uid not in adapter.names for uid in group):
            for uid in group:  # an unresolved collision: offered once an entry names one of them
                del models[uid]
    paths = Counter(tuple(model["levels"]) for model in models.values())
    for uid in candidates:
        model = models.get(uid)
        if model is not None and uid in adapter.names and paths[tuple(model["levels"])] > 1:
            levels = list(model["levels"])  # a rescued model gets its own setting path: its name as its variant
            levels[variant_at] = model_name(model)
            model["levels"] = levels
    owners: dict[tuple[str, str], str] = {}
    for uid, model in models.items():
        key = (model_name(model), model["efforts"][0])
        if key in owners:
            given = uid if uid in renamed else owners[key]  # the entry that gave the pair, not a maker-only one
            raise ValueError(f"names entry {given}: the type {adapter.type}-{key[0]}-{key[1]} is already "
                             f"{owners[key] if given == uid else uid}'s")
        owners[key] = uid
    final = Counter(tuple(model["levels"]) for model in models.values())
    for uid in [*candidates, *rescued_unnamed]:
        model = models.get(uid)
        if model is None or uid not in adapter.names:
            continue
        levels = model["levels"]
        if levels[variant_at] == "base" or levels[version_at] == "noversion":
            raise ValueError(f"names entry {uid}: the name {model_name(model)} is a word the setting cards show; "
                             f"give another name")
        if final[tuple(levels)] > 1:
            raise ValueError(f"names entry {uid}: the setting path of {adapter.type}-{model_name(model)} is another "
                             f"model's; give another name")
    return models, unlisted


def _check_known(adapter: Adapter) -> None:
    """Known dialogs (agents T§5.9): objects with a ``patterns`` list, an ``answer`` list of keys, an optional ``all``."""
    if not isinstance(adapter.known, list):
        raise ValueError("known must be a list of dialogs")
    for dialog in adapter.known:
        if not isinstance(dialog, dict):
            raise ValueError("every known dialog must be an object")
        for key in ("patterns", "answer"):
            value = dialog.get(key, [])
            if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
                raise ValueError(f"known dialog {dialog.get('name', '')!r}: {key} must be a list of non-empty strings")
        for pattern in dialog.get("patterns", []):
            _compile(pattern)


def _check_background(adapter: Adapter) -> None:
    """``background`` (background-work T§2): a list (a bare string is refused, not iterated) of non-empty strings,
    each compiling."""
    if not isinstance(adapter.background, list) or not all(isinstance(item, str) and item for item in adapter.background):
        raise ValueError("background must be a list of non-empty strings")
    for pattern in adapter.background:
        _compile(pattern)


def _check_temporary_error(adapter: Adapter) -> None:
    """``temporary_error`` (auto-resume T§7): a list (a bare string is refused, not iterated) of non-empty strings, each
    compiling."""
    found = adapter.temporary_error
    if not isinstance(found, list) or not all(isinstance(item, str) and item for item in found):
        raise ValueError("temporary_error must be a list of non-empty strings")
    for pattern in found:
        _compile(pattern)


def temporary_error(adapter: Adapter, block: str) -> Optional[str]:
    """``block``, the last message of a transcript with its rows joined, when it begins with a temporary error."""
    return block if any(_compile(pattern).match(block) for pattern in adapter.temporary_error) else None


def _status_config(raw: object) -> StatusConfig | None:
    """Validate the adapter's status channel (agents T§5.5)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("status must be an object or null")
    durations = {"settle_seconds": 2.0, "confirm_seconds": 15.0, "silent_seconds": 20.0}
    for name in raw:
        if name not in ("channel", "osc", "key", "require", "values", "confirm") and name not in durations:
            raise ValueError(f"status.{name} is unknown")
    if raw.get("channel") != "osc":
        raise ValueError("status.channel must be osc")
    osc = raw.get("osc")
    if isinstance(osc, bool) or not isinstance(osc, int) or osc < 0:
        raise ValueError("status.osc must be a nonnegative integer")
    key = raw.get("key", "state")
    if not _name(key) or not isinstance(key, str):
        raise ValueError("status.key must be a nonempty string")
    require = raw.get("require", {})
    if not isinstance(require, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in require.items()):
        raise ValueError("status.require must be an object of strings")
    values = raw.get("values")
    if not isinstance(values, dict) or not all(isinstance(k, str) and v in STATUSES for k, v in values.items()):
        raise ValueError("status.values must map strings to ready, busy or exited")
    confirm = raw.get("confirm", {})
    if not isinstance(confirm, dict):
        raise ValueError("status.confirm must be an object")
    sequences: dict[str, tuple[AgentStatus, ...]] = {}
    for kind, sequence in confirm.items():
        if kind not in ("new_conversation", "prompt"):
            raise ValueError(f"status.confirm.{kind} is unknown")
        if not isinstance(sequence, list) or not all(status in STATUSES for status in sequence):
            raise ValueError(f"status.confirm.{kind} must be a list of ready, busy or exited")
        sequences[kind] = tuple(cast(list[AgentStatus], sequence))
    for name, default in durations.items():
        value = raw.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"status.{name} must be a finite number")
        try:
            seconds = float(value)
        except OverflowError:
            raise ValueError(f"status.{name} must be a finite number") from None
        if not math.isfinite(seconds) or seconds < 0 or name == "confirm_seconds" and seconds == 0:
            raise ValueError(f"status.{name} is outside its allowed range")
        durations[name] = seconds
    return StatusConfig("osc", osc, values, key=key, require=require, confirm=sequences, **durations)


def _check_model_check_patterns(adapter: Adapter) -> None:
    """claude-model-checks T§1: ``model_rejected`` and ``login_check_out`` are lists of non-empty strings,
    ``limit_causes`` a list of ``[pattern, label]`` pairs."""
    for key in ("model_rejected", "login_check_out"):
        value = getattr(adapter, key)
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f"{key} must be a list of non-empty strings")
    causes = adapter.limit_causes
    if not isinstance(causes, list) or not all(
            isinstance(cause, list) and len(cause) == 2 and all(isinstance(item, str) and item for item in cause)
            for cause in causes):
        raise ValueError("limit_causes must be a list of [pattern, label] pairs")


def _check_login(adapter: Adapter) -> None:
    """The login and harness keys (agents T§8, T§9): string lists, strings and booleans of the right shape."""
    for key in ("logged_out", "logged_out_layout", "login_expiring", "login_command", "login_files", "harness_prompt"):
        value = getattr(adapter, key)
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f"{key} must be a list of non-empty strings")
    for key in ("login_url", "login_user_code", "login_code_prompt", "harness_operation"):
        if not isinstance(getattr(adapter, key), str):
            raise ValueError(f"{key} must be a string")
    for key in ("login_check_confirms", "login_restart"):
        if not isinstance(getattr(adapter, key), bool):
            raise ValueError(f"{key} must be true or false")
    if adapter.login_user_code and "(?P<code>" not in adapter.login_user_code:
        raise ValueError("login_user_code must have a group named code")
    if adapter.harness_operation and "(?P<op>" not in adapter.harness_operation:
        raise ValueError("harness_operation must have a group named op")
    _template(adapter.login_command, set())


def _check_prompt_cache(adapter: Adapter) -> None:
    """``prompt_cache`` (agents T§5.7): ``expiry`` exact (with a known reporter) or estimated, a positive lifetime."""
    cache = adapter.prompt_cache
    if not isinstance(cache, dict):
        raise ValueError("prompt_cache must be an object")
    cache = dict(DEFAULT_PROMPT_CACHE, **cache)
    lifetime = cache["lifetime_minutes"]
    if cache["expiry"] not in ("exact", "estimated"):
        raise ValueError("prompt_cache.expiry must be exact or estimated")
    if isinstance(lifetime, bool) or not isinstance(lifetime, (int, float)) or not math.isfinite(lifetime) \
            or lifetime <= 0:
        raise ValueError("prompt_cache.lifetime_minutes must be positive")
    if cache["reporter"] is not None and cache["reporter"] not in CACHE_REPORTERS:
        raise ValueError(f"prompt_cache.reporter must be one of {', '.join(CACHE_REPORTERS)} or null")
    if cache["expiry"] == "exact" and cache["reporter"] is None:
        raise ValueError("prompt_cache.expiry exact needs a reporter")
    adapter.prompt_cache = cache


def _compile(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, _FLAGS)
    except re.error as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter pattern {pattern!r}: {err}")


def plain(screen: str) -> str:
    """``screen`` without terminal sequences, with its URLs: for the text of a composer."""
    return _CSI.sub("", _OSC.sub("", screen))


def clean(screen: str) -> str:
    return _URL.sub("", plain(screen))


def tail(screen: str, lines: int) -> str:
    """The last ``lines`` non-blank lines (agents T§5.4). Blank rows are dropped, never counted: a full-screen harness
    such as Codex pins its composer to the bottom of the pane, and the blank rows between the transcript and the
    composer, as many as the pane is tall, would otherwise push a recent message (a usage limit) out of the window."""
    rows = [row for row in clean(screen).split("\n") if row.strip()]
    return "\n".join(rows[-lines:]) if lines > 0 else ""


def _first(patterns: List[str], text: str) -> Optional[str]:
    for pattern in patterns:
        if _compile(pattern).search(text):
            return pattern
    return None


def classify(adapter: Adapter, screen: str, tail_lines: int = 30, now: Optional[datetime] = None,
             tz: Optional[tzinfo] = None) -> Classification:
    text = tail(screen, tail_lines)
    for dialog in adapter.known:
        patterns = dialog.get("patterns", [])
        hits = [p for p in patterns if _compile(p).search(text)]
        if patterns and ((dialog.get("all") and len(hits) == len(patterns)) or (not dialog.get("all") and hits)):
            return Classification("known", dialog.get("name") or hits[0], list(dialog.get("answer") or []))
    if adapter.harness_prompt and all(_compile(p).search(text) for p in adapter.harness_prompt):
        return Classification("harness_prompt", adapter.harness_prompt[0])  # agents T§9: before limits
    pattern = _first(adapter.trust, text)
    if pattern:
        return Classification("trust", pattern, list(adapter.trust_answer))
    pattern = _limit_match(adapter, text)
    if pattern:
        limit = _classify_limit(adapter, text, pattern, now, tz)
        if limit is not None:
            return limit
    pattern = _first(adapter.working, text)
    if pattern:
        return Classification("working", pattern)
    pattern = _logged_out(adapter, text)
    if pattern:
        return Classification("logged_out", pattern)
    pattern = _first(adapter.ready, text)
    if pattern:
        return Classification("ready", pattern, background=background(adapter, text))
    return Classification("unknown")


def background(adapter: Adapter, text: str) -> Optional[str]:
    """The first ``background`` pattern matching the lines of ``text`` below its last ``prompt_line`` match (the
    composer and its footer), or None (background-work T§2). Lines of the conversation above the composer, such as a
    turn's closing line that still says a shell is running, never count; without a ``prompt_line`` match there is no
    background work."""
    if not adapter.background:
        return None
    lines = text.split("\n")
    last = next((index for index in range(len(lines) - 1, -1, -1) if _first(adapter.prompt_line, lines[index])), None)
    if last is None:
        return None
    return _first(adapter.background, "\n".join(lines[last + 1:]))


def last_submitted_prompt(adapter: Adapter, text: str) -> Optional[str]:
    """The text of the last prompt submitted to the agent on a captured screen (resume-prompt T§2): of the lines matching
    ``prompt_line``, the bottom-most is the composer and is skipped, the next one up is the echo of the submitted
    prompt, returned without the match and stripped. Only that first line is read, except for Devin, which marks every
    row of a prompt: there the whole block is returned, its rows joined by newlines (devin-echo T§4). With fewer than two
    matching lines it returns None."""
    lines = text.split("\n")
    composer_seen = False
    for index in range(len(lines) - 1, -1, -1):
        pattern = _first(adapter.prompt_line, lines[index])
        if pattern is None:
            continue
        if not composer_seen:
            composer_seen = True
            continue
        if adapter.type == "devin" and _DEVIN_ECHO.match(lines[index]):
            above = list(takewhile(_DEVIN_ECHO.match, reversed(lines[:index])))
            block = above[::-1] + list(takewhile(_DEVIN_ECHO.match, lines[index:]))
            return "\n".join(devin_echo_text(block)).strip()
        found = _compile(pattern).search(lines[index])
        return lines[index][found.end():].strip() if found else None
    return None


DEVIN_QUOTA_BANNER = r"▲[^\S\r\n]+quota exhausted[^\S\r\n]*$"
# one row of Devin's ``/usage`` report: the window, the percentage used and the optional reset text
DEVIN_USAGE_ROW = (r"(?m)^[ \t]*(Daily|Weekly)[ \t]+[^\n]*?\s([0-9]+(?:\.[0-9]+)?)% used"
                   r"(?: · (resets in [^\n]+))?")


def devin_usage_reset(lines: list[str], now: datetime) -> Optional[tuple[datetime, str]]:
    """The latest reset of the used-up allowances in Devin's last /usage report of ``lines``, with its text."""
    text = "\n".join(lines)
    reports = re.findall(
        r"(?m)^[│┃][ \t]+/usage(?:[ \t]+[0-9]{1,2}:[0-9]{2})?[ \t]*$"
        r"\n(?:[ \t]*\n)*[ \t]*Usage[ \t]*$((?:\n[ \t]*(?:Daily|Weekly)[ \t]+[^\n]*)+)",
        text,
    )
    if not reports:
        return None
    resets = []
    for _, used, window in re.findall(DEVIN_USAGE_ROW, reports[-1]):
        if float(used) != 100 or not window:
            continue
        reset = parse_resume(window, now)
        if reset is not None:
            resets.append((reset, window))
    return max(resets, default=None)


def _count_submitted_prompts(adapter: Adapter, lines: List[str]) -> int:
    """The prompt lines of ``lines``. The ``/usage`` that kankan itself submits below Devin's quota banner is left out:
    it does not show that work resumed (devin-echo T§4)."""
    count = 0
    for index, line in enumerate(lines):
        if not _first(adapter.prompt_line, line):
            continue
        if (adapter.type == "devin" and _DEVIN_ECHO.match(line)
                and (index == 0 or not _DEVIN_ECHO.match(lines[index - 1]))
                and (index + 1 == len(lines) or not _DEVIN_ECHO.match(lines[index + 1]))
                and devin_echo_text([line]) == ["/usage"]):
            continue
        count += 1
    return count


def _classify_limit(adapter: Adapter, text: str, pattern: str, now: Optional[datetime],
                    tz: Optional[tzinfo]) -> Optional[Classification]:
    """Use the latest limit line for both freshness and resume time (agents T§5.8)."""
    lines = text.split("\n")
    for index in range(len(lines) - 1, -1, -1):
        line_pattern = _limit_match(adapter, lines[index])
        if line_pattern is None:
            continue
        below = lines[index + 1:]
        prompts = _count_submitted_prompts(adapter, below)
        if prompts >= 2 or _first(adapter.working, "\n".join(below)) is not None:
            return None
        resumes = _resumes_above(adapter, lines[:index])
        if line_pattern == DEVIN_QUOTA_BANNER:
            usage = devin_usage_reset(below, now or datetime.now(timezone.utc))
            if usage is not None:
                return Classification("limit", pattern, resume_at=usage[0], resume_window=usage[1],
                                      limit_resumes=resumes, limit_row=lines[index])
        window = limit_reset_text(adapter, " ".join(lines[index:index + 8]), line_pattern)
        if window is not None:
            resume_at = parse_resume(window, now or datetime.now(timezone.utc), tz)
            return Classification("limit", pattern, resume_at=resume_at, resume_window=window,
                                  limit_resumes=resumes, limit_row=lines[index])
        return Classification("limit", pattern, limit_resumes=resumes, limit_row=lines[index])
    return Classification("limit", pattern)


def limit_reset_text(adapter: Adapter, message: str, pattern: str) -> Optional[str]:
    """Find a reset in the matched limit's segment or a continuation before another limit."""
    segments = message.split("·")
    start = next((index for index, segment in enumerate(segments) if _compile(pattern).search(segment)), None)
    if start is None:
        return None
    for index in range(start, len(segments)):
        segment = segments[index]
        reset_pattern = _first(adapter.limit_reset, segment)
        reset = _compile(reset_pattern).search(segment) if reset_pattern is not None else None
        prefix = segment[:reset.start()] if reset is not None else segment
        if index > start and re.search(r"\blimits?\b", prefix, re.I):
            return None
        if reset is not None:
            return segment
    return None


def _resumes_above(adapter: Adapter, lines: List[str]) -> int:
    """How many limit lines of ``lines`` (the capture above the latest limit line) are stale by the rule of
    ``_classify_limit`` before the next limit line: two prompt lines or a working screen between them
    (limit-reassign T§1)."""
    count, end = 0, len(lines)
    for index in range(len(lines) - 1, -1, -1):
        if not _limit_match(adapter, lines[index]):
            continue
        between = lines[index + 1:end]
        prompts = _count_submitted_prompts(adapter, between)
        if prompts >= 2 or _first(adapter.working, "\n".join(between)) is not None:
            count += 1
        end = index
    return count


def _logged_out(adapter: Adapter, text: str) -> Optional[str]:
    """A ``logged_out`` pattern (agents T§8). For a type whose login check cannot confirm a logout, the match counts only on
    its standalone authentication dialog: every ``logged_out_layout`` pattern matches and the normal prompt does not."""
    pattern = _first(adapter.logged_out, text)
    if pattern is None or adapter.login_check_confirms:
        return pattern
    if not adapter.logged_out_layout or not all(_compile(p).search(text) for p in adapter.logged_out_layout):
        return None
    return None if _first(adapter.ready, text) else pattern


def expiring(adapter: Adapter, screen: str, tail_lines: int = 30) -> Optional[str]:
    """The time left of an advance login warning (agents T§8), never part of the classification."""
    text = tail(screen, tail_lines)
    for pattern in adapter.login_expiring:
        match = _compile(pattern).search(text)
        if match:
            return (match.groupdict().get("left") or match.group(0)).strip()
    return None


def harness_excerpt(adapter: Adapter, screen: str, lines: int = 15) -> tuple[str, str]:
    """A harness prompt's operation line and excerpt (agents T§9): at most ``lines`` lines, the countdown removed
    so two captures of one prompt compare equal."""
    rows = [row for row in tail(screen, 30).split("\n") if not re.search(r"automatically block this request", row, re.I)]
    excerpt = "\n".join(rows[-lines:]).strip("\n")
    op = ""
    if adapter.harness_operation:
        match = _compile(adapter.harness_operation).search(excerpt)
        if match:
            op = match.group("op").strip()
    return op, excerpt


_DURATION = re.compile(r"(\d+)\s*(weeks?|w|days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", re.I)
_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


def _zone(text: str) -> Optional[tzinfo]:
    match = re.search(r"\((UTC|GMT|[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)+)\)", text)
    if not match:
        return None
    name = match.group(1)
    if name in ("UTC", "GMT"):
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return None


def reset_zone(text: str) -> Optional[tzinfo]:
    """The zone a reset text names, None when it is the server's."""
    return _zone(text)


def parse_resume(text: str, now: datetime, tz: Optional[tzinfo] = None) -> Optional[datetime]:
    """Resume time stated by a limit message (§8.6): the message's zone, else the server's;
    a time already passed means the next day. Returns an aware datetime or None."""
    text = _URL.sub("", text)
    if re.search(r"(resets?|try\s+again|retry|wait)\s+in[:\s]+", text, re.I):
        total = 0
        for number, unit in _DURATION.findall(text):
            total += int(number) * _UNITS[unit[0].lower()]
        if total:
            return now + timedelta(seconds=total)
    zone = _zone(text) or tz or datetime.now().astimezone().tzinfo
    local_now = now.astimezone(zone)
    match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text, re.I)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        ampm = match.group(3).lower()
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    else:
        match = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
        if not match:
            return None
        hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    date_match = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?,?(?:\s+(\d{4}))?",
                           text, re.I)
    if date_match:
        year = int(date_match.group(3) or local_now.year)
        try:
            dated = local_now.replace(year=year, month=months.index(date_match.group(1).lower()) + 1,
                                      day=int(date_match.group(2)), hour=hour, minute=minute, second=0, microsecond=0)
            # a date without a year far in the past is of the next year (harness-usage T§3)
            if not date_match.group(3) and dated < local_now - timedelta(days=180):
                dated = dated.replace(year=year + 1)
            return dated
        except ValueError:
            return None
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    day_match = re.search(
        r"\b(mon(?:day)?|tue(?:s|sday)?|wed(?:nesday)?|thu(?:rs|rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?)\b",
        text, re.I,
    )
    if day_match:
        target = "mon tue wed thu fri sat sun".split().index(day_match.group(1)[:3].lower())
        candidate += timedelta(days=(target - local_now.weekday()) % 7)
        if candidate <= local_now:
            candidate += timedelta(days=7)
        return candidate
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate


# Draft continuation rows are indented; only column-zero markers delimit the real composer.
_DEVIN_INPUT = re.compile(r"^❭ ")
_DEVIN_ECHO = re.compile(r"^[│┃](?: |$)")  # Devin 3000.17 and 3000.18 (devin-echo T§1)
_DEVIN_ECHO_TIME = re.compile(r" {2,}[0-9]{1,2}:[0-9]{2}$")
_DEVIN_RULE = re.compile(r"^─{5,}")
_DEVIN_BOTTOM_RULE = re.compile(r"^─{5,}\s*$")
_DEVIN_USAGE = re.compile(r"^\s*\w[\w ]* · [0-9]+% remaining(?: \(resets in [^()]*\))?\s*$")  # any plan
_DEVIN_WORKING_PLACEHOLDER = "guide devin while it works"
_DEVIN_PLACEHOLDERS = {"ask devin to build features, fix bugs, or work on your code", _DEVIN_WORKING_PLACEHOLDER}


def devin_rows(screen: str) -> list[str]:
    # The generic classifier strips URLs to avoid accidental classification matches. Here they are input.
    return [row.rstrip(" ") for row in _CSI.sub("", _OSC.sub("", screen)).split("\n")]


def devin_composer_span(rows: list[str]) -> tuple[int, int] | None:
    """The input row and the bottom rule of the bottom Devin composer, None when the rows do not end with one."""
    # A rstrip above can remove the marker's space when the editor has no visible text.
    index = next((i for i in range(len(rows) - 1, 0, -1) if _DEVIN_INPUT.match(rows[i])), None)
    if index is None or not _DEVIN_RULE.match(rows[index - 1]):
        return None
    end = next((i for i in range(index + 1, len(rows)) if _DEVIN_BOTTOM_RULE.fullmatch(rows[i])), None)
    if end is None or end + 1 >= len(rows) or " · bypass" not in rows[end + 1]:
        return None
    return index, end


def devin_working_composer(screen: str) -> bool:
    """The bottom Devin composer is empty and shows the placeholder of a turn at work (devin-echo T§3)."""
    rows = devin_rows(screen)
    span = devin_composer_span(rows)
    if span is None:
        return False
    trailing = rows[span[1] + 2:]
    if trailing and _DEVIN_USAGE.fullmatch(trailing[0]):
        trailing = trailing[1:]
    return all(not row.strip() for row in trailing) and span[1] == span[0] + 1 \
        and _DEVIN_INPUT.sub("", rows[span[0]], count=1).casefold() == _DEVIN_WORKING_PLACEHOLDER


def devin_composer(screen: str, expected: Optional[str] = None) -> str:
    """Identify an empty or fully attributable draft in the bottom Devin composer."""
    rows = devin_rows(screen)
    span = devin_composer_span(rows)
    if span is None:
        return "unknown"
    index, end = span
    first = _DEVIN_INPUT.sub("", rows[index], count=1)
    continuation = rows[index + 1:end]
    if not continuation and first.casefold() in _DEVIN_PLACEHOLDERS:
        return "empty"
    if expected is not None and all(not row or row.startswith("  ") for row in continuation):
        lines = [first, *(row[2:] for row in continuation)]
        columns = min(len(rows[index - 1]), len(rows[end])) - 2
        if lines[-1] and expected == "\n".join(lines) and _devin_hard_breaks(lines, columns):
            return "draft"
    return "ambiguous"


def _devin_display_width(text: str) -> int | None:
    """A conservative upper bound in terminal cells, unknown when a character has no portable width."""
    width = 0
    for char in text:
        if not char.isprintable():
            return None
        width += 1 if char.isascii() else 2
    return width


def _devin_hard_breaks(lines: list[str], columns: int | None) -> bool:
    """Every row boundary is a typed newline: the terminal would not have wrapped there."""
    for previous, current in zip(lines, lines[1:]):
        if not previous or not current:
            continue  # a blank line is never the product of a wrap
        if columns is None or columns <= 0:
            return False
        stripped = current.lstrip()
        head = current[:len(current) - len(stripped)] + stripped.split()[0] if stripped else current
        separator = "" if current[0].isspace() else " "
        previous_width = _devin_display_width(previous)
        head_width = _devin_display_width(head)
        if previous_width is None or head_width is None \
                or previous_width + len(separator) + head_width >= columns:
            return False  # the next word could have been wrapped here: indistinguishable from a soft wrap
    return True


def _devin_transcript(capture: str) -> tuple[list[str], list[int]]:
    rows = devin_rows(capture)
    metadata: list[int] = []
    if rows and rows[0].startswith("kankan-pane-capture "):
        parts = rows.pop(0).split()[1:]
        metadata = [int(value) for value in parts] if all(value.isdecimal() for value in parts) else [-1]
    for index in range(len(rows) - 1, 0, -1):
        if _DEVIN_INPUT.match(rows[index]) and _DEVIN_RULE.match(rows[index - 1]):
            rows = rows[:index - 1]
            break
    while rows and (not rows[-1] or rows[-1].lstrip().startswith("● ")):
        rows.pop()
    return rows, metadata


def devin_new_echo(before: str, after: str, expected: str) -> bool:
    """Verify a marked echo of ``expected``, its whitespace aside, in the appended portion of the same pane
    transcript (devin-echo T§2)."""
    old, before_meta = _devin_transcript(before)
    new, after_meta = _devin_transcript(after)
    if not expected or not old or not new:
        return False
    offset = None
    if before_meta or after_meta:
        if len(before_meta) != 5 or len(after_meta) != 5 or before_meta[:2] != after_meta[:2]:
            return False  # changed geometry can reflow both transcript and composer
        width, height, before_size, before_limit, before_lines = before_meta
        _, _, after_size, after_limit, after_lines = after_meta
        if width <= 2 or height <= 0 or before_size > after_size:
            return False
        if before_size < before_limit and after_size < after_limit:
            offset = max(0, after_size - after_lines) - max(0, before_size - before_lines)
    ends = [i + 1 for i, row in enumerate(new) if row == old[-1]] if offset is None else [len(old) - offset]
    best_size, boundary = 0, 0
    for end in ends:
        if not 0 < end <= len(new):
            continue
        size = 0
        for earlier, current in zip(reversed(old), reversed(new[:end])):
            if earlier != current:
                break
            size += 1
        # The rows before the echo must all be the previous capture's: whatever the scroll removed from its head
        # (the new capture then starts inside the old one), or all of it. A matching tail below a different head
        # is a redraw, which cannot show that the echo was appended.
        if size == end and size > best_size:
            best_size, boundary = size, end
    if best_size < min(2, len(old)):
        return False
    anchor = "\n" + "\n".join(old[-best_size:]) + "\n"
    if not _unique_devin_rows(old, anchor) or not _unique_devin_rows(new, anchor):
        return False
    appended = new[boundary:]
    return any(_matches_devin_echo(appended, i, expected) for i in range(len(appended)))


def _unique_devin_rows(rows: list[str], anchor: str) -> bool:
    transcript = "\n" + "\n".join(rows) + "\n"
    first = transcript.find(anchor)
    return first >= 0 and transcript.find(anchor, first + 1) < 0


def devin_echo_row(row: str) -> bool:
    """``row`` belongs to the echo of a submitted prompt."""
    return _DEVIN_ECHO.match(row) is not None


def devin_echo_text(rows: list[str]) -> list[str]:
    """The text of the rows of one echo block, without the mark and without the time Devin 3000.18 shows at the end of
    the first row. Exactly one time is removed: a text that itself ends in a time keeps its own."""
    texts = [_DEVIN_ECHO.sub("", row.rstrip(" "), count=1) for row in rows]
    if rows and rows[0].startswith("┃"):
        texts[0] = _DEVIN_ECHO_TIME.sub("", texts[0])
    return texts


def _matches_devin_echo(rows: list[str], start: int, expected: str) -> bool:
    """An echo block starts at ``start`` and its whole text is ``expected``. Devin wraps long lines, so whitespace is not
    compared: unlike a draft match, an echo match authorizes no key press and no release of the card."""
    if not _DEVIN_ECHO.match(rows[start]) or (start > 0 and _DEVIN_ECHO.match(rows[start - 1])):
        return False
    block = list(takewhile(_DEVIN_ECHO.match, rows[start:]))
    wanted = "".join(expected.split())
    return bool(wanted) and "".join("".join(devin_echo_text(block)).split()) == wanted
