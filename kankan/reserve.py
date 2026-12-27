"""The usage reserve of the harnesses (usage-reserve T§4): whether the reserve that the user turned on holds, with which
windows and until when. Every reader of a reserve comes through here. It reads only files (the state of the `Global
Commands` card, the settings, the usage cache), so that agent commands can ask."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional

from kankan import globalcommands, messages, usage

if TYPE_CHECKING:
    from kankan.project import Project
    from kankan.tune import Settings

DEFAULT_LIMIT = 80  # of a harness that `usage_limits` does not list
NO_RESERVE = 100  # the limit that means no reserve and no item


@dataclass(frozen=True)
class Reserve:
    """A reserve that is on. It holds when ``windows`` is not empty."""
    limit: int
    windows: tuple[tuple[str, float], ...] = ()  # the windows that hold it: name, percentage used
    until: Optional[float] = None  # when it ends; None when it does not hold or the end is not known
    used_up: bool = False  # nothing left in a window: the harness is used up, not reserved
    back_at: Optional[float] = None  # when a used-up harness is back, None when not known

    @property
    def holds(self) -> bool:
        return bool(self.windows)


def limit(settings: Settings, harness: str) -> int:
    limits: dict[str, int] = settings.get("usage_limits")
    return limits.get(harness, DEFAULT_LIMIT)


def _reserve(above: int, allowance: Optional[usage.Allowance], now: float, short: float, week: float) -> Reserve:
    if allowance is None:  # an unknown usage never stops the work
        return Reserve(above)
    if allowance.used_up():
        return Reserve(above, used_up=True, back_at=allowance.back_at())
    windows: list[tuple[str, float]] = []
    ends: list[Optional[float]] = []
    for name, left, reset, margin in (
            (allowance.short_name, allowance.short_left, allowance.short_reset, short),
            (allowance.week_name, allowance.week_left, allowance.week_reset, week)):
        if 100 - left >= above and (reset is None or reset - now > margin):
            windows.append((name, 100 - left))
            ends.append(None if reset is None else reset - margin)
    known = [end for end in ends if end is not None]
    return Reserve(above, tuple(windows), max(known) if known and len(known) == len(ends) else None)


def in_force(project: Project, view: Optional[usage.UsageView] = None) -> dict[str, Reserve]:
    """Harness -> its reserve, for the reserves that are on: ticked, of an offered harness whose usage kankan can read
    and whose limit is below 100."""
    from kankan import boardsettings
    ticked = globalcommands.load_reserves(project.paths)
    if not ticked:
        return {}
    settings = project.settings
    found = {harness: limit(settings, harness) for harness, adapter in boardsettings.adapters_for(project).items()
             if harness in ticked and adapter.usage}
    facts = usage.view(project) if view is None else view
    short, week = settings.get("usage_reserve_short_minutes") * 60, settings.get("usage_reserve_week_minutes") * 60
    return {harness: _reserve(above, facts.allowances.get(harness), facts.now, short, week)
            for harness, above in found.items() if above < NO_RESERVE}


def left_out(project: Project) -> dict[str, str]:
    """Harness -> why its paid types are not asked for team reviews or partners, without its name."""
    return {harness: messages.used_up_reason(found.back_at) if found.used_up
            else messages.reserved_reason(found.limit, found.until)
            for harness, found in in_force(project).items() if found.holds or found.used_up}
