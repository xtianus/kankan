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
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping, TypedDict, cast

from kankan.config import atomic_write_json, file_lock
from kankan.errors import KankanError, Status
from kankan.v2 import messages
from kankan.v2.adapters import (Adapter, ModelDefinition, compact, display, load_adapter, models_overridden, normalize_models,
                                version_key)

__all__ = ["AgentType", "Catalog", "cache_path", "cached", "compact", "display", "offered_types", "parse_catalog",
           "parse_type", "refresh", "resolve_alias"]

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
    shipped = json.loads(resources.files('kankan.v2').joinpath('adapters_default.json').read_text())
    return normalize_models(shipped[harness]['models'])


def refresh(main_checkout: Path | None, harness: str, *, force: bool = False) -> Catalog:
    """Prepare the harness's catalog: its CLI's own list, else the CLI's cached file, else the shipped list, cached for the
    CLI version. A harness without a catalog, or whose models a user or project file lists, is not discovered."""
    observed_at = time.time_ns()
    adapter = load_adapter(main_checkout, harness)
    if not adapter.models_from or models_overridden(main_checkout, harness):
        return {'version': '', 'source': 'override', 'models': adapter.models}
    try:
        proc = subprocess.run(adapter.version_command, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                              timeout=adapter.model_check_timeout_seconds)
        version = proc.stdout.strip() if proc.returncode == 0 else ''
    except (OSError, subprocess.TimeoutExpired):
        version = ''
    old = cached(harness)
    if old and version and old['version'] == version and not force:
        return old
    # No project or user lock is held while running discovery.
    models: dict[str, ModelDefinition] | None = None
    source = 'shipped'
    try:
        proc = subprocess.run(adapter.models_from['command'], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL, timeout=adapter.model_check_timeout_seconds)
        if proc.returncode == 0:
            models, source = parse_catalog(json.loads(proc.stdout)), 'command'
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    if models is None:
        try:
            location = adapter.models_from['file'].format(CODEX_HOME=os.environ.get('CODEX_HOME', str(Path.home() / '.codex')), HOME=str(Path.home()))
            models, source = parse_catalog(json.loads(Path(location).read_text())), 'file'
        except (OSError, ValueError):
            models = _shipped_models(harness)
    return _save(harness, {'version': version, 'source': source, 'models': models, 'observed_at': observed_at})


def _save(harness: str, entry: Catalog) -> Catalog:
    target = cache_path(harness)
    with file_lock(target.with_suffix('.lock'), what='model catalog lock'):
        old = cached(harness)
        if old and old.get('observed_at', 0) > entry['observed_at']:
            return old
        atomic_write_json(target, entry, sort_keys=False)
        return entry
