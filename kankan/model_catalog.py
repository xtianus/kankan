"""Agent types and the ordered, versioned CLI model catalogs (agents technical §2.3, §3.1, §3.6): the version 0.2 copy of
``kankan.model_catalog`` until the swap. Preparation is explicit and outside project locks; the catalog cache lives in the
versioned directory ``~/.cache/kankan/v2/``, which isolates this version from older or newer installations sharing the
machine. v1's polled refresh (``PendingCatalog``, which reads the model check cache) comes with the version 0.2 model
checks."""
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
from kankan.adapters import (Adapter, ModelDefinition, compact, display, expand, load_adapter, models_overridden, normalize_models,
                                version_key)

__all__ = ["AgentType", "Catalog", "DoctorRefresh", "cache_path", "cached", "compact", "display", "offered_types",
           "parse_catalog", "parse_claude_catalog", "parse_type", "refresh", "refresh_for_doctor", "resolve_alias"]

# ``<harness>-<family><version digits>-<effort>`` (agents T§2.3); empty digits parse but are never a type.
_TYPE = re.compile(r"([a-z][a-z0-9]*)-([a-z]+)(\d*)([a-z]*)-([a-z]+)")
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

    @property
    def name(self) -> str:
        """The full type name, as ticked on a setting card and written to ``kankan up``."""
        return f"{self.harness}-{self.family}{self.version.replace('.', '')}{self.variant}-{self.effort}"


def _type_of(harness: str, slug: str, model: ModelDefinition, effort: str) -> AgentType:
    return AgentType(harness, model["family"], model["version"], model["variant"], effort, slug, display(model))


def parse_type(text: str, adapters: Mapping[str, Adapter]) -> AgentType:
    """The agent type named by ``text``, or a ``usage_error`` that says why it is not one. ``adapters`` maps each known
    harness to its adapter. A model alias without a version (``claude-sonnet-medium``) is never a type."""
    found = _TYPE.fullmatch(text)
    if found is None:
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_FORMAT.format(text=text))
    harness, family, digits, variant, effort = found.groups()
    adapter = adapters.get(harness)
    if adapter is None:
        raise KankanError(Status.USAGE_ERROR, messages.TYPE_UNKNOWN_HARNESS.format(
            text=text, harness=harness, known=", ".join(sorted(adapters)) or "none"))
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


def offered_types(adapter: Adapter) -> list[AgentType]:
    """Every type the adapter offers, in the order of a setting card's checklist (agents T§3.1): family order, then
    version descending, then effort in the adapter's order (highest first)."""
    return [_type_of(adapter.type, slug, model, effort) for slug, model in _ordered(adapter) for effort in model["efforts"]]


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


class Catalog(_CatalogObservation):
    version: str
    source: str
    models: dict[str, ModelDefinition]


def cache_path(harness: str) -> Path:
    return Path.home() / '.cache' / 'kankan' / 'v2' / f'{harness}-models.json'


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
    try:
        data: Catalog = json.loads(cache_path(harness).read_text())
        # Validate cached normalized models through the same strict parser.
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
    T§2): its cache, else the adapter's list, without starting a process or writing the cache."""
    observed_at = time.time_ns()
    adapter = load_adapter(main_checkout, harness)
    if not adapter.models_from or models_overridden(main_checkout, harness):
        return {'version': '', 'source': 'override', 'models': adapter.models}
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


# ---------------------------------------------------------------------- the refresh of kankan doctor

DOCTOR_CATALOG_SECONDS = 3.0  # for all the discovery commands of one harness (doctor-model-refresh F§3)


@dataclass(frozen=True)
class DoctorRefresh:
    """Where the catalog a doctor refresh left in force comes from: the harness's command, the catalog saved earlier
    (``kankan-cache``), the harness's catalog file or the shipped list (``defaults``). Report-only values: the cache keeps
    its own ``source`` (``command``, ``file``, ``shipped``)."""
    source: Literal['command', 'kankan-cache', 'file', 'defaults']


def _now() -> float:
    return time.monotonic()


def refresh_for_doctor(main_checkout: Path, harness: str) -> DoctorRefresh | None:
    """Refresh the harness's catalog for ``kankan doctor`` (doctor-model-refresh T§2): ask the catalog command even when
    the CLI version is unchanged, within one deadline for the catalog and version commands, and fall back to the catalog
    saved earlier from the harness, its catalog file, then the shipped list. ``None`` for a harness whose models a file
    lists or that has no catalog command: nothing runs and the cache is untouched. Never call it under a lock."""
    adapter = load_adapter(main_checkout, harness)
    if not adapter.models_from.get('command') or models_overridden(main_checkout, harness):
        return None
    observed_at = time.time_ns()
    deadline = _now() + DOCTOR_CATALOG_SECONDS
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
