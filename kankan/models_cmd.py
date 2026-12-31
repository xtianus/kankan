"""Offline listing of the models offered by an adapter."""
from pathlib import Path
from typing import Any

from kankan import adapters, messages, model_catalog
from kankan.errors import KankanError, Status


def models(main_checkout: Path | None, harness: str, free: bool) -> tuple[list[dict[str, Any]], str]:
    """List the cached catalog in its setting-tree order."""
    if harness not in adapters.adapter_types(main_checkout, installed_only=False):
        raise KankanError(Status.USAGE_ERROR, f"unknown harness: {harness}")
    if adapters.program(harness) != harness:
        reason = adapters.absent_reason(main_checkout, harness)
        if reason is not None:
            raise KankanError(Status.CONFIG_ERROR, reason)
    adapter = adapters.load_adapter(main_checkout, harness)
    if adapters.named_catalog(adapter) and not adapter.models and not adapter.catalog_skipped:
        raise KankanError(Status.CONFIG_ERROR, messages.DEVIN_CATALOG_UNREAD.format(harness=harness))
    rows: list[dict[str, Any]] = []
    offered: list[tuple[str, list[str]]] = []
    missing = None if adapter.models_from.get("protocol") == "agy-tsv" else "-"
    for item in model_catalog.offered_types(adapter):
        definition = adapter.models[item.model]
        cost = definition.get("cost", missing)
        if free and cost != "free":
            continue
        rows.append({"uid": item.model, "type": item.name, "display": item.display,
                     "cost": cost, "kind": definition.get("kind", missing),
                     "cost_tier": definition.get("cost_tier"), "cost_summary": definition.get("cost_summary")})
        if cost is None:
            columns = [item.model, item.display]
        else:
            columns = [item.model, cost]
            columns.extend(definition[key] for key in ("cost_tier", "cost_summary") if key in definition)
        offered.append((item.name, columns))
    width = max((len(name) for name, _ in offered), default=0)
    lines = [f"{name:<{width}}  " + "  ".join(rest) for name, rest in offered]
    if not free:
        for uid, reason in adapter.catalog_skipped:
            rows.append({"uid": uid, "type": None, "display": None, "cost": None, "kind": None, "cost_tier": None,
                         "cost_summary": None, "reason": reason})
            prefix = f"{'':<{width}}  " if width else ""
            lines.append(prefix + f"{uid}  needs a name: {reason}")
    return rows, "\n".join(lines)
