"""An instance's prompt cache (agents technical §5.7, workflow technical §20.4): its expiry, exact when the agent
reports it (``kankan statusline`` writes ``instances/<instance>.cache.json`` for Claude Code) or estimated from the end
of the agent's last turn plus the adapter's ``lifetime_minutes``, and the cache note ending the comments that make an
instance wait. Copied from the expiry part of ``kankan/qapool.py``."""

from __future__ import annotations

import os
import time
from typing import TYPE_CHECKING, Any, Optional, Tuple

from kankan.config import read_json
from kankan.v2 import instances, messages
from kankan.v2.adapters import Adapter
from kankan.v2.instancestate import instances_dir, load_state

if TYPE_CHECKING:
    from kankan.v2.project import Project


def lifetime_seconds(adapter: Adapter) -> float:
    return float(adapter.prompt_cache.get("lifetime_minutes") or 30) * 60


def reading(project: Project, instance: str, adapter: Adapter) -> Optional[dict[str, Any]]:
    """The instance's cache reading when it belongs to its current agent process (same pid and start time) and the
    harness's expiry is ``exact``; None otherwise (a restarted agent is cold until it reports)."""
    if adapter.prompt_cache.get("expiry") != "exact":
        return None
    try:
        data = read_json(instances_dir(project.paths) / f"{instance}.cache.json", None)
    except ValueError:
        return None
    agent = (instances.read_proc(project, instance) or {}).get("agent")
    if not isinstance(data, dict) or not isinstance(agent, dict) or not isinstance(data.get("agent"), dict):
        return None
    if (data["agent"].get("pid"), data["agent"].get("start")) != (agent.get("pid"), agent.get("start")) \
            or agent.get("start") is None:
        return None
    return data


def expiry(project: Project, instance: str, adapter: Adapter) -> Tuple[Optional[float], bool]:
    """``(time, exact)``: the exact expiry reported for the current agent process, else the estimate
    ``turn_ended_at + lifetime``; ``(None, False)`` without a finished turn since the agent started."""
    data = reading(project, instance, adapter)
    if data is not None and data.get("expires_at") is not None:
        return float(data["expires_at"]), True
    try:
        ended = load_state(project.paths, instance).turn_ended_at
    except ValueError:
        ended = None
    if ended is None:
        return None, False
    return float(ended) + lifetime_seconds(adapter), False


def warm(project: Project, instance: str, adapter: Adapter, now: Optional[float] = None) -> bool:
    when, _ = expiry(project, instance, adapter)
    return when is not None and when > (time.time() if now is None else now)


_ZONE_FILES = ("/etc/timezone", "/etc/localtime")


def zone_name() -> str:
    """The local zone's IANA name from ``TZ``, ``/etc/timezone`` or the target of ``/etc/localtime``, else the
    abbreviation of ``time.strftime('%Z')`` (workflow T§20.4)."""
    tz = os.environ.get("TZ", "").lstrip(":")
    if "/" in tz and not tz.startswith("/"):
        return tz
    timezone_file, localtime = _ZONE_FILES
    try:
        with open(timezone_file) as handle:
            name = handle.read().strip()
        if name:
            return name
    except OSError:
        pass
    try:
        target = os.readlink(localtime)
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return time.strftime("%Z")


def note_text(project: Project, instance: str, adapter: Adapter, *, mid_turn: bool,
              now: Optional[float] = None) -> str:
    """The cache note (workflow T§20.4): the exact expiry when the agent reported one in the future; otherwise the
    estimate, ``now + lifetime`` for a comment posted mid-turn by an agent command, ``turn_ended_at + lifetime`` for a
    comment the launcher posts once the turn ended (falling back to ``now + lifetime`` without a turn end)."""
    now = time.time() if now is None else now
    data = reading(project, instance, adapter)
    expires = data.get("expires_at") if data else None
    if expires is not None and float(expires) > now:
        when, template = float(expires), messages.CACHE_EXACT
    else:
        when = now + lifetime_seconds(adapter)
        if not mid_turn:
            estimate, _ = expiry(project, instance, adapter)
            when = estimate if estimate is not None else when
        template = messages.CACHE_ESTIMATED
    return template.format(time=time.strftime("%H:%M", time.localtime(when)), zone=zone_name())
