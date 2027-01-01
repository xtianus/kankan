"""Agent types and the ordered, versioned CLI model catalogs (agents technical §2.3, §3.1, §3.6). Preparation is
explicit and outside project locks; the catalog cache lives in the versioned directory ``~/.cache/kankan/v2/``, which
isolates this version from older or newer installations sharing the machine."""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal, Mapping, TypedDict, cast

from kankan.config import atomic_write_json, file_lock
from kankan.errors import KankanError, Status
from kankan import messages
from kankan.adapters import (NAMED_CATALOGS, Adapter, ModelDefinition, absent_reason, adapter_types, compact, display,
                             expand, load_adapter, model_name, models_overridden, named_catalog, normalize_models,
                             optional_harness, program, program_harnesses, version_key)

__all__ = ["AgentType", "Catalog", "DoctorRefresh", "cache_path", "cached", "compact", "display", "offered_types",
           "moved_type", "parse_catalog", "parse_claude_catalog", "parse_type", "refresh", "refresh_for_doctor",
           "resolve_alias"]

# ``<harness>-<model name>-<effort>`` (devin-harness T§4); a harness without a named catalog splits the model name into
# ``<family><version digits><variant>`` (agents T§2.3), where empty digits parse but are never a type.
TYPE_PATTERN = re.compile(r"([a-z][a-z0-9]*)-([a-z][a-z0-9]*)-([a-z]+)")
MODEL_PARTS = re.compile(r"([a-z]+)(\d*)([a-z]*)")
# A Codex catalog slug: ``gpt-6.1-sol``, ``gpt-6-astra``, ``gpt-7``: family, version, optional variant.
_SLUG = re.compile(r"([a-z]+)-([0-9]+(?:\.[0-9]+)*)(?:-([a-z]+))?")


@dataclass(frozen=True)
class AgentType:
    """A harness, a model version and an effort. ``model`` is the slug of the harness's ``--model`` argument (what
    ``model_args``, ``model_check`` and ``teamreview`` pass); ``display`` is the model's display name, which names the
    version in claim comments and ``status`` and is not part of the type's identity."""
    harness: str
    family: str
    version: str  # keeps its dots: 5.5, 6.1
    variant: str
    effort: str
    model: str
    display: str = field(default="", compare=False)
    # devin-harness T§4: the model name of a named catalog's model; empty for the compact name
    model_name: str = field(default="", compare=False)

    @property
    def name(self) -> str:
        """The full type name, as ticked on a setting card and written to ``kankan up``."""
        middle = self.model_name or f"{self.family}{self.version.replace('.', '')}{self.variant}"
        return f"{self.harness}-{middle}-{self.effort}"


def _type_of(harness: str, slug: str, model: ModelDefinition, effort: str) -> AgentType:
    return AgentType(harness, model["family"], model["version"], model["variant"], effort, slug, display(model),
                     model.get("name", ""))


_NAME_MAPS: dict[int, tuple[dict[str, ModelDefinition], dict[tuple[str, str], str]]] = {}


def _name_map(adapter: Adapter) -> dict[tuple[str, str], str]:
    """``(model name, effort) -> model UID`` of a named catalog (devin-harness T§4), built once per loaded model list."""
    found = _NAME_MAPS.get(id(adapter.models))
    if found is not None and found[0] is adapter.models:
        return found[1]
    mapping = {(model_name(model), model["efforts"][0]): slug for slug, model in adapter.models.items()}
    if len(_NAME_MAPS) > 16:
        _NAME_MAPS.clear()
    _NAME_MAPS[id(adapter.models)] = (adapter.models, mapping)
    return mapping


def moved_type(name: str, adapters: Mapping[str, Adapter]) -> AgentType | None:
    """The type that another harness of the same program offers under the model name and effort of ``name``
    (agy-quota-groups T§4); None when there is none, also when that harness is not in ``adapters``."""
    found = TYPE_PATTERN.fullmatch(name)
    if found is None:
        return None
    harness, model, effort = found.groups()
    for other in program_harnesses(harness):
        adapter = adapters.get(other)
        if other == harness or adapter is None:
            continue
        wanted = f"{other}-{model}-{effort}"
        for agent_type in offered_types(adapter):
            if agent_type.name == wanted:
                return agent_type
    return None


def parse_type(text: str, adapters: Mapping[str, Adapter]) -> AgentType:
    """The agent type named by ``text``, or a ``usage_error`` that says why it is not one. ``adapters`` maps each known
    harness to its adapter. A model alias without a version (``claude-sonnet-medium``) is never a type."""
    found = TYPE_PATTERN.fullmatch(text)
    if found is None:
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_FORMAT.format(text=text))
    harness, name, effort = found.groups()
    adapter = adapters.get(harness)
    if adapter is None:
        reason = absent_reason(None, harness)
        if reason is not None:
            raise KankanError(Status.CONFIG_ERROR, reason)
        if optional_harness(harness) and harness in adapter_types(None):
            load_adapter(None, harness)  # left out by `adapters_for` for its error: raise that config_error
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_HARNESS.format(
            text=text, harness=harness, known=", ".join(sorted(adapters)) or "none"))
    if named_catalog(adapter):
        slug = _name_map(adapter).get((name, effort))
        moved = moved_type(text, adapters) if slug is None else None
        if moved is not None:
            raise KankanError(Status.USAGE_ERROR, messages.TYPE_MOVED.format(
                text=text, harness=moved.harness, new=moved.name))
        if not adapter.models:
            raise KankanError(Status.CONFIG_ERROR, messages.DEVIN_CATALOG_UNREAD.format(harness=harness))
        if slug is None:
            raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_MODEL.format(
                text=text, harness=harness, model=name, names=messages.TYPE_NAMES_HINT.format(harness=harness)))
        return _type_of(harness, slug, adapter.models[slug], effort)
    parts = MODEL_PARTS.fullmatch(name)
    if parts is None:
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_FORMAT.format(text=text))
    family, digits, variant = parts.groups()
    of_family = [(slug, model) for slug, model in adapter.models.items() if model["family"] == family]
    if not of_family:
        families = ", ".join(dict.fromkeys(model["family"] for model in adapter.models.values()))
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_FAMILY.format(
            text=text, harness=harness, family=family, families=families))
    names = ", ".join(compact(model) for _, model in of_family)
    if not digits:
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_NO_VERSION.format(text=text, family=family, names=names))
    for slug, model in of_family:
        if model["version"].replace(".", "") == digits and model["variant"] == variant:
            if effort not in model["efforts"]:
                raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_EFFORT.format(
                    text=text, harness=harness, display=display(model), effort=effort, efforts=", ".join(model["efforts"])))
            return _type_of(harness, slug, model, effort)
    raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_MODEL.format(
        text=text, harness=harness, model=family + digits + variant, names=names))


def _ordered(adapter: Adapter) -> list[tuple[str, ModelDefinition]]:
    """The models by family, newest version first within it (a family is a family and variant, such as GPT Sol; the
    families keep the order of their first model in the adapter, most powerful first); models of one version keep the
    adapter's order. Both sorts are stable."""
    families: dict[tuple[str, str], int] = {}
    rows = [(families.setdefault((model["family"], model["variant"]), len(families)), slug, model)
            for slug, model in adapter.models.items()]
    rows.sort(key=lambda row: version_key(row[2]["version"]), reverse=True)
    rows.sort(key=lambda row: row[0])
    return [(slug, model) for _, slug, model in rows]


# devin-harness T§6: the order of a named catalog's levels that is not the catalog's first appearance
_COSTS = ("free", "paid")
_KINDS = ("single", "fusion")
EFFORT_ORDER = ("ultra", "max", "xhigh", "high", "medium", "low", "minimal", "none", "default")


def _tree_ordered(adapter: Adapter) -> list[tuple[str, ModelDefinition]]:
    """A named catalog's models in tree order (devin-harness T§6): cost free first, kind single first, family, variant
    and sidekick by first appearance, version newest first (none last), speed standard first then by first appearance,
    effort highest first then ``default``. A version sorts as its negated numbers then 1, so ``21`` comes before
    ``2`` (``(-2, -1, 1) < (-2, 1)``) as ``(2, 1) > (2,)``. Every level's order holds within each subtree, so a tree built from this
    list by first appearance shows each level in its order."""
    seen: dict[tuple[int, str], int] = {}

    def first(level: int, value: str) -> int:
        return seen.setdefault((level, value), len(seen))

    rows = []
    for slug, model in adapter.models.items():
        levels = model.get("levels") or [""] * 8
        if len(levels) == 4:
            family, _, variant, effort = levels
            cost, kind, speed, sidekick = "", "", "", ""
        else:
            cost, kind, family, _, variant, speed, effort, sidekick = levels
        version = model.get("version_key") or []
        rows.append(((_COSTS.index(cost) if cost in _COSTS else 2, _KINDS.index(kind) if kind in _KINDS else 2,
                      first(2, family), 0 if version else 1, (*(-part for part in version), 1), first(4, variant),
                      0 if not speed else 1, first(5, speed),
                      EFFORT_ORDER.index(effort) if effort in EFFORT_ORDER else len(EFFORT_ORDER), first(7, sidekick)),
                     slug, model))
    rows.sort(key=lambda row: row[0])
    return [(slug, model) for _, slug, model in rows]


def offered_types(adapter: Adapter) -> list[AgentType]:
    """Every type the adapter offers, in the order of a setting card's checklist (agents T§3.1): family order, then
    version descending, then effort in the adapter's order (highest first); a named catalog's in tree order."""
    ordered = _tree_ordered(adapter) if named_catalog(adapter) else _ordered(adapter)
    return [_type_of(adapter.type, slug, model, effort) for slug, model in ordered for effort in model["efforts"]]


def cost(adapters: Mapping[str, Adapter], agent_type: AgentType) -> str | None:
    """devin-harness T§8: ``free`` or ``paid`` for a model whose catalog states its cost (Devin's), else None."""
    adapter = adapters.get(agent_type.harness)
    model = adapter.models.get(agent_type.model) if adapter is not None else None
    return model.get("cost") if model is not None else None


def is_free(adapters: Mapping[str, Adapter], agent_type: AgentType) -> bool:
    """Whether the type's model costs nothing: neither the allowance nor its reserve concerns it (usage-reserve T§7)."""
    return cost(adapters, agent_type) == "free"


def resolve_alias(adapter: Adapter, alias: str) -> str | None:
    """The slug of the model an old board's model name stands for, for `migrate` (operations technical §3): a model the
    adapter lists is kept; an alias without a version (``sonnet``) names the newest version of that family (the first
    of them in the adapter's order when variants share it). None when the adapter has no such model."""
    if alias in adapter.models:
        return alias
    newest: tuple[str, ModelDefinition] | None = None
    for slug, model in adapter.models.items():
        if model["family"] == alias.lower() and (newest is None or version_key(model["version"]) > version_key(newest[1]["version"])):
            newest = (slug, model)
    return newest[0] if newest else None


# ---------------------------------------------------------------------- the harness's catalog

class _CatalogObservation(TypedDict, total=False):
    observed_at: int


class _NamedObservation(_CatalogObservation, total=False):
    # devin-harness T§4: a named catalog's protocol, the models it left out (``[uid, reason]``) and the time of the
    # last successful reading (nanoseconds); ``colliding``: the definitions of the models left out only because
    # another model derives the same type and ``unnamed``: the placeholders of the others left out (not listed twice),
    # which a Devin list entry can still name (devin-harness T§5)
    protocol: str
    skipped: list[list[str]]
    colliding: dict[str, ModelDefinition]
    unnamed: dict[str, ModelDefinition]
    ok_at: int


class Catalog(_NamedObservation):
    version: str
    source: str
    models: dict[str, ModelDefinition]


# devin-harness T§4, T§5: a named catalog's reading: its models, the ``[uid, reason]`` it left out, and the colliding
# and unnamed definitions
_Named = tuple[dict[str, ModelDefinition], list[list[str]], dict[str, ModelDefinition], dict[str, ModelDefinition]]


def cache_path(harness: str) -> Path:
    """The catalog file of ``harness``'s program, which its harnesses share (agy-quota-groups T§3)."""
    return Path.home() / '.cache' / 'kankan' / 'v2' / f'{program(harness)}-models.json'


def parse_catalog(data: object) -> dict[str, ModelDefinition]:
    """The listed models of a harness's catalog (``codex debug models``), by priority, each with the family, version and
    variant its slug names (``gpt-6.1-sol``). A listed slug that names no version can never be a type and is skipped;
    raises ValueError for a malformed catalog or one without any model that can be a type."""
    if not isinstance(data, dict) or not isinstance(data.get('models'), list):
        raise ValueError('missing models array')
    ordered: list[tuple[int | float, str, list[str]]] = []
    for entry in data['models']:
        if not isinstance(entry, dict) or not all(key in entry for key in ('slug', 'visibility', 'priority', 'supported_reasoning_levels')):
            raise ValueError('malformed catalog entry')
        slug, priority, levels = entry['slug'], entry['priority'], entry['supported_reasoning_levels']
        if not isinstance(slug, str) or not slug.strip() or any(c in slug for c in '\r\n\x00'):
            raise ValueError('invalid model name')
        if isinstance(priority, bool) or not isinstance(priority, (int, float)) or not math.isfinite(priority):
            raise ValueError('invalid priority')
        if not isinstance(levels, list) or not levels or not isinstance(entry['visibility'], str):
            raise ValueError('invalid reasoning levels')
        efforts = [level.get('effort') if isinstance(level, dict) else level for level in levels]
        if not all(isinstance(e, str) and e.strip() and not any(c in e for c in '\r\n\x00') for e in efforts) or len(set(efforts)) != len(efforts):
            raise ValueError('invalid effort')
        if entry['visibility'] == 'list':
            ordered.append((priority, slug, list(reversed(cast(list[str], efforts)))))
    if len({slug for _, slug, _ in ordered}) != len(ordered):
        raise ValueError('duplicate model')
    raw: dict[str, object] = {}
    for _, slug, supported in sorted(ordered, key=lambda row: row[0]):
        found = _SLUG.fullmatch(slug)
        if found is not None:
            family, version, variant = found.group(1), found.group(2), found.group(3) or ''
            raw[slug] = {'family': family, 'version': version, 'variant': variant, 'efforts': supported}
    if not raw:
        raise ValueError('no listed model names a version')
    return normalize_models(raw)


def cached(harness: str) -> Catalog | None:
    """The whole catalog of ``harness``'s program; only ``load_adapter`` takes a harness's own models from it."""
    try:
        data: Catalog = json.loads(cache_path(harness).read_text())
        # Validate cached normalized models through the same strict parser.
        if data.get('protocol') in NAMED_CATALOGS:
            from kankan import devin_catalog, agy_catalog
            parser = agy_catalog if data.get("protocol") == "agy-tsv" else devin_catalog
            data['models'] = parser.validate(data['models'])
            data['colliding'] = parser.validate(data.get('colliding', {}), unique=False)
            data['unnamed'] = parser.validate(data.get('unnamed', {}), unique=False)
            skipped = data.get('skipped', [])
            if not isinstance(skipped, list) or not all(isinstance(item, list) and len(item) == 2 and
                                                        all(isinstance(part, str) for part in item) for item in skipped):
                return None
            if type(data.get('ok_at', 0)) is not int:
                return None
        else:
            data['models'] = normalize_models(data['models'])
        observed = data.get('observed_at', 0)
        return data if isinstance(data['version'], str) and data.get('source') in ('command', 'file', 'shipped') and type(observed) is int and observed >= 0 else None
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return None


def _shipped_models(harness: str) -> dict[str, ModelDefinition]:
    from importlib import resources
    shipped = json.loads(resources.files('kankan').joinpath('adapters_default.json').read_text())
    return normalize_models(shipped[harness]['models'])


def _protocol(adapter: Adapter) -> str:
    return adapter.models_from.get('protocol', 'json')


def _probe_version(adapter: Adapter, timeout: float) -> str:
    """The CLI version ``version_command`` prints, or ``''`` when it fails or there is no time for it."""
    if timeout <= 0 or not adapter.version_command:
        return ''
    try:
        proc = subprocess.run(adapter.version_command, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=timeout)
        return proc.stdout.strip() if proc.returncode == 0 else ''
    except (OSError, ValueError, subprocess.TimeoutExpired):  # ValueError: undecodable output
        return ''


def _probe_catalog(adapter: Adapter, harness: str, timeout: float) -> dict[str, ModelDefinition] | None:
    """The models the harness's catalog command reports, parsed by its protocol; ``None`` on any failure. Neither the
    raw output nor the command's stderr is ever printed (they may hold account details)."""
    if timeout <= 0:
        return None
    try:
        if _protocol(adapter) == 'claude-stream-json':
            # A fresh directory, so no project settings, memory or hooks apply; one initialization request, then EOF.
            with tempfile.TemporaryDirectory(prefix='kankan-catalog-') as work:
                proc = subprocess.run(expand(adapter.models_from['command']), capture_output=True, text=True, input=CLAUDE_INITIALIZE,
                                      cwd=work, timeout=timeout)
            return parse_claude_catalog(proc.stdout) if proc.returncode == 0 else None
        proc = subprocess.run(expand(adapter.models_from['command']), capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=timeout)
        return parse_catalog(json.loads(proc.stdout)) if proc.returncode == 0 else None
    except (OSError, ValueError, OverflowError, RecursionError, subprocess.TimeoutExpired):
        return None


def _read_catalog_file(adapter: Adapter) -> dict[str, ModelDefinition] | None:
    """The models of the harness's own catalog file (Codex's ``models_cache.json``), when it has one that parses."""
    location = adapter.models_from.get('file')
    if not location:
        return None
    try:
        path = location.format(CODEX_HOME=os.environ.get('CODEX_HOME', str(Path.home() / '.codex')), HOME=str(Path.home()))
        return parse_catalog(json.loads(Path(path).read_text()))
    except (OSError, ValueError, OverflowError, RecursionError):
        return None


def refresh(main_checkout: Path | None, harness: str, *, force: bool = False) -> Catalog:
    """Prepare the harness's catalog: its CLI's own list, else the CLI's cached file, else the shipped list, cached for the
    CLI version. A harness without a catalog, or whose models a user or project file lists, is not discovered. Only
    ``json`` catalogs are probed here (migration); another protocol is left to ``kankan doctor`` (doctor-model-refresh
    T§2): its cache, else the adapter's list, without starting a process or writing the cache. An inheriting harness
    takes the catalog its program last read (agy-quota-groups T§3)."""
    observed_at = time.time_ns()
    adapter = load_adapter(main_checkout, harness, names=False)
    if program(harness) != harness:
        return cached(harness) or {'version': '', 'source': 'shipped', 'models': {}, 'protocol': _protocol(adapter)}
    if not adapter.models_from or models_overridden(main_checkout, harness):
        return {'version': '', 'source': 'override', 'models': adapter.models}
    if _protocol(adapter) in NAMED_CATALOGS:
        return _refresh_named(adapter, harness, force, observed_at)
    if _protocol(adapter) != 'json':
        return cached(harness) or {'version': '', 'source': 'shipped', 'models': adapter.models}
    version = _probe_version(adapter, adapter.model_check_timeout_seconds)
    old = cached(harness)
    if old and version and old['version'] == version and not force:
        return old
    # No project or user lock is held while running discovery.
    source = 'command'
    models = _probe_catalog(adapter, harness, adapter.model_check_timeout_seconds)
    if models is None:
        source, models = 'file', _read_catalog_file(adapter)
    if models is None:
        source, models = 'shipped', _shipped_models(harness)
    return _save(harness, {'version': version, 'source': source, 'models': models, 'observed_at': observed_at})


def _probe_named(adapter: Adapter, timeout: float) -> _Named | None:
    """A named catalog's models, the models it leaves out and the definitions of those left out by a collision
    (devin-harness T§4, T§5), from its command run with standard
    input closed; ``None`` on any failure. The output is never printed."""
    if timeout <= 0:
        return None
    from kankan import devin_catalog, agy_catalog
    parser = agy_catalog if _protocol(adapter) == "agy-tsv" else devin_catalog
    try:
        proc = subprocess.run(expand(adapter.models_from['command']), capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=timeout)
        if proc.returncode != 0:
            return None
        models, skipped, colliding, unnamed = parser.parse_all(proc.stdout if _protocol(adapter) == "agy-tsv" else json.loads(proc.stdout))
        return parser.validate(models), [list(item) for item in skipped], \
            parser.validate(colliding, unique=False), parser.validate(unnamed, unique=False)
    except (OSError, ValueError, OverflowError, RecursionError, subprocess.TimeoutExpired):
        return None


def _named_entry(version: str, found: _Named, observed_at: int, protocol: str) -> Catalog:
    return {'version': version, 'source': 'command', 'models': found[0], 'observed_at': observed_at,
            'protocol': protocol, 'skipped': found[1], 'colliding': found[2], 'unnamed': found[3],
            'ok_at': time.time_ns()}


def _refresh_named(adapter: Adapter, harness: str, force: bool, observed_at: int) -> Catalog:
    """devin-harness T§4: a named catalog has no shipped list and no catalog file. A failed reading keeps the cache;
    without one the catalog is empty and nothing is saved."""
    version = _probe_version(adapter, adapter.model_check_timeout_seconds)
    old = cached(harness)
    if old and version and old['version'] == version and not force:
        return old
    found = _probe_named(adapter, adapter.model_check_timeout_seconds)
    if found is None:
        return old or {'version': '', 'source': 'shipped', 'models': {}, 'protocol': _protocol(adapter)}
    return _save(harness, _named_entry(version, found, observed_at, _protocol(adapter)))


def catalog_age_seconds(harness: str) -> float | None:
    """devin-harness T§4: the seconds since the last successful reading of a named catalog; ``None`` when never read."""
    old = cached(harness)
    if old is None or not old.get('ok_at'):
        return None
    return max(0.0, (time.time_ns() - old.get('ok_at', 0)) / 1e9)


# ---------------------------------------------------------------------- the refresh of kankan doctor

DOCTOR_CATALOG_SECONDS = 3.0  # for all the discovery commands of one harness (doctor-model-refresh F§3)


@dataclass(frozen=True)
class DoctorRefresh:
    """Where the catalog a doctor refresh left in force comes from: the harness's command, the catalog saved earlier
    (``kankan-cache``), the harness's catalog file or the shipped list (``defaults``); ``none`` for a named catalog
    never read (devin-harness T§4). Report-only values: the cache keeps its own ``source`` (``command``, ``file``,
    ``shipped``)."""
    source: Literal['command', 'kankan-cache', 'file', 'defaults', 'none']


def _now() -> float:
    return time.monotonic()


def refresh_for_doctor(main_checkout: Path, harness: str) -> DoctorRefresh | None:
    """Refresh the harness's catalog for ``kankan doctor`` (doctor-model-refresh T§2): ask the catalog command even when
    the CLI version is unchanged, within one deadline for the catalog and version commands, and fall back to the catalog
    saved earlier from the harness, its catalog file, then the shipped list. ``None`` for a harness whose models a file
    lists, that has no catalog command or that shares the catalog of another (agy-quota-groups T§3): nothing runs and
    the cache is untouched. Never call it under a lock."""
    if program(harness) != harness:
        return None
    adapter = load_adapter(main_checkout, harness, names=False)
    if not adapter.models_from.get('command') or models_overridden(main_checkout, harness):
        return None
    observed_at = time.time_ns()
    deadline = _now() + DOCTOR_CATALOG_SECONDS
    if _protocol(adapter) in NAMED_CATALOGS:
        found = _probe_named(adapter, deadline - _now())
        version = _probe_version(adapter, deadline - _now())
        if found is not None:
            _save(harness, _named_entry(version, found, observed_at, _protocol(adapter)))
            return DoctorRefresh('command')
        return DoctorRefresh('kankan-cache' if cached(harness) else 'none')
    models = _probe_catalog(adapter, harness, deadline - _now())
    version = _probe_version(adapter, deadline - _now())
    if models is not None:
        _save(harness, {'version': version, 'source': 'command', 'models': models, 'observed_at': observed_at})
        return DoctorRefresh('command')
    old = cached(harness)
    if old and old['source'] in ('command', 'file'):
        return DoctorRefresh('kankan-cache')
    models = _read_catalog_file(adapter)
    if models is not None:
        _save(harness, {'version': version, 'source': 'file', 'models': models, 'observed_at': observed_at})
        return DoctorRefresh('file')
    _save(harness, {'version': version, 'source': 'shipped', 'models': _shipped_models(harness), 'observed_at': observed_at})
    return DoctorRefresh('defaults')


# ---------------------------------------------------------------------- the Claude Code catalog

CLAUDE_INITIALIZE = '{"type":"control_request","request_id":"1","request":{"subtype":"initialize"}}\n'
CLAUDE_DEFAULT_EFFORTS = ['max', 'xhigh', 'high', 'medium', 'low']
_EFFORT_WORD = re.compile(r"[a-z]+")  # what ``normalize_models`` accepts as an effort
# ``claude-<family>-<major>[-<minor>][-<YYYYMMDD>]``: a minor of at most two digits is never read as a date.
_CLAUDE_ID = re.compile(r"claude-([a-z]+)-([0-9]+)(?:-([0-9]{1,2}))?(?:-([0-9]{8}))?")


def _claude_response(stdout: str) -> list[object]:
    for line in stdout.splitlines():
        if not line.strip():
            continue
        message = json.loads(line)  # a malformed line raises ValueError
        if not isinstance(message, dict) or message.get('type') != 'control_response':
            continue
        response = message.get('response')
        if not isinstance(response, dict) or response.get('request_id') != '1':
            continue
        body = response.get('response')
        models = body.get('models') if isinstance(body, dict) else None
        if response.get('subtype') != 'success' or not isinstance(models, list):
            raise ValueError('failed initialization response')
        return models
    raise ValueError('no initialization response')


def _claude_efforts(item: Mapping[str, object], slug: str) -> list[str] | None:
    """The efforts of one entry, highest first; for an entry without any, the shipped list's efforts of the same ID, else
    the five default efforts (doctor-model-refresh T§3). ``None`` for levels that are present but unusable."""
    levels = item.get('supportedEffortLevels')
    if item.get('supportsEffort') is False or levels is None or levels == []:
        shipped = _shipped_models('claude').get(slug)
        return list(shipped['efforts']) if shipped else list(CLAUDE_DEFAULT_EFFORTS)
    if not isinstance(levels, list) or not all(isinstance(level, str) and level.strip() for level in levels):
        return None
    efforts: list[str] = []
    for level in cast(list[str], levels):
        if level.strip().lower() not in efforts:
            efforts.append(level.strip().lower())
    if not all(_EFFORT_WORD.fullmatch(effort) for effort in efforts):
        return None
    return list(reversed(efforts))


def parse_claude_catalog(stdout: str) -> dict[str, ModelDefinition]:
    """The models of Claude Code's answer to the initialization request (doctor-model-refresh T§3): one per family and
    version, keyed by its concrete ID, in the order each version first appears. Raises ValueError for a malformed or
    failed answer and for one without any usable model."""
    chosen: dict[tuple[str, str], tuple[tuple[int, str, int], str, list[str]]] = {}
    for item in _claude_response(stdout):
        if not isinstance(item, dict):
            continue
        value, resolved = item.get('value'), item.get('resolvedModel')
        slug = resolved if isinstance(resolved, str) and resolved else value
        if not isinstance(slug, str):
            continue
        found = _CLAUDE_ID.fullmatch(slug)
        if found is None:
            continue
        efforts = _claude_efforts(item, slug)
        if efforts is None:
            continue
        family, major, minor, date = found.groups()
        version = f"{major}.{minor}" if minor else major
        # Undated over dated, then the latest date; for one ID its own entry, then a named alias, then `default`.
        rank = (0 if date else 1, date or '', 2 if value == slug else 0 if value == 'default' else 1)
        key = (family, version)
        if key not in chosen or rank > chosen[key][0]:
            chosen[key] = (rank, slug, efforts)
    raw: dict[str, object] = {slug: {'family': family, 'version': version, 'variant': '', 'efforts': efforts}
                              for (family, version), (_, slug, efforts) in chosen.items()}
    if not raw:
        raise ValueError('no usable Claude model')
    return normalize_models(raw)


def _save(harness: str, entry: Catalog) -> Catalog:
    target = cache_path(harness)
    with file_lock(target.with_suffix('.lock'), what='model catalog lock'):
        old = cached(harness)
        if old and old.get('observed_at', 0) > entry['observed_at']:
            return old
        atomic_write_json(target, entry, sort_keys=False)
        return entry
