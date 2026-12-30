"""Evaluation of qualifying attached card dependencies."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Collection, Iterator, Literal, Optional

from kankan import fastpoll_titles, prefix
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.trello import Card, Snapshot

if TYPE_CHECKING:
    from kankan.project import Project

_CARD_URL = re.compile(r"^https://trello\.com/c/([A-Za-z0-9]{8})(/.*)?$")
_MANAGED = ("normalization", "analysis", "kankan", "blocked", "impl", "review", "integration")
TargetState = Literal["waiting", "satisfied", "pending", "problem"]
Placement = Literal["waiting", "satisfied", "pending", "missing", "unreadable", "other_board", "archived_not_done"]


def attachment_short(url: str) -> Optional[str]:
    match = _CARD_URL.match(url or "")
    return match.group(1) if match else None


def dependencies(card: Card, members: Optional[Collection[str]] = None) -> list[str]:
    urls = ([item.url for item in card.attachment_items if item.member_id in members]
            if members is not None else card.attachments)
    return sorted({short for url in urls if (short := attachment_short(url)) and short != card.short})


@dataclass(frozen=True)
class Target:
    short: str
    title: Optional[str] = None
    state: TargetState = "pending"
    problems: tuple[str, ...] = ()
    cycle: tuple[str, ...] = ()
    cycle_pending: bool = False

    def as_dict(self) -> dict[str, str | list[str] | bool | None]:
        return {"short": self.short, "title": self.title, "state": self.state,
                "problems": list(self.problems), "cycle": list(self.cycle),
                "cycle_pending": self.cycle_pending}


@dataclass(frozen=True)
class DepStatus:
    targets: tuple[Target, ...] = ()

    @property
    def ok(self) -> bool:
        return all(target.state == "satisfied" for target in self.targets)

    @property
    def waiting(self) -> list[str]:
        return [target.short for target in self.targets if target.state == "waiting"]

    @property
    def problems(self) -> list[tuple[str, str]]:
        return [(target.short, code) for target in self.targets for code in target.problems]


class Evaluator:
    """A graph view for one pass, sharing decoded target placements and qualifying edges."""

    def __init__(self, project: Project, snap: Snapshot, members: Optional[Collection[str]] = None, *,
                 applies: Optional[Callable[[Card], bool]] = None,
                 fetch: Optional[Callable[[str], Optional[Card]]] = None) -> None:
        self.project = project
        self.board_id, self.members = snap.board_id, members
        self.applies = applies or (lambda card: True)
        self.fetch = fetch or (lambda short: project.board.card(short, LIVE))
        self.cards = {card.short: card for card in snap.cards.values() if not card.closed}
        self.placements: dict[str, tuple[Optional[Card], Placement]] = {}
        self.edges: dict[str, list[str]] = {}
        self.managed = {project.cfg.lists[key] for key in _MANAGED if project.cfg.lists.get(key)}
        self._journal: Optional[fastpoll_titles.JournalView] = None
        self._titles: dict[str, Optional[str]] = {}

    def _title(self, short: str, target: Optional[Card]) -> Optional[str]:
        if target is None or not isinstance(target.name, str):
            return None
        if getattr(self.project, "paths", None) is None:
            return prefix.plain_title(target.name)
        if short in self._titles:
            return self._titles[short]
        if short in self.cards:
            if self._journal is None:
                self._journal = fastpoll_titles.view(self.project)
            return fastpoll_titles.effective_title(self.project, target, journal=self._journal)
        return fastpoll_titles.effective_title(self.project, target)

    def _placement(self, short: str, card: Optional[Card]) -> tuple[Optional[Card], Placement]:
        if card is None:
            return None, "missing"
        if (not all(isinstance(value, str) and value for value in (card.id, card.board_id, card.list_id))
                or card.short != short or not isinstance(card.closed, bool)):
            return None, "pending"
        if card.board_id != self.board_id:
            return None, "other_board"
        if card.list_id not in self.managed:
            return card, "satisfied"
        if card.closed:
            return card, "archived_not_done"
        return card, "waiting"

    def _lookup(self, short: str) -> tuple[Optional[Card], Placement]:
        if short not in self.placements:
            try:
                target = self.cards.get(short) or self.fetch(short)
                self.placements[short] = self._placement(short, target)
                resolved, _ = self.placements[short]
                if (short not in self.cards and resolved is not None and isinstance(resolved.name, str)
                        and getattr(self.project, "paths", None) is not None):
                    self._titles[short] = fastpoll_titles.effective_title(self.project, resolved)
            except KankanError as err:
                refused = err.status == Status.CONFIG_ERROR and (err.data or {}).get("status") in (401, 403)
                self.placements[short] = (None, "unreadable" if refused else "pending")
            except (TypeError, ValueError, KeyError, AttributeError):
                # The linked card could not be decoded. Wait for a conclusive read.
                self.placements[short] = (None, "pending")
        return self.placements[short]

    def _edges(self, card: Card) -> Iterator[str]:
        if card.short not in self.edges:
            self.edges[card.short] = dependencies(card, self.members) if self.applies(card) else []
        return iter(self.edges[card.short])

    def _cycle(self, source: Card, target: Card) -> tuple[tuple[str, ...], bool]:
        root_open = self._placement(source.short, source)[1] == "waiting"
        path = [source.short, target.short] if root_open else [target.short]
        active = {short: index for index, short in enumerate(path)}
        finished: set[str] = set()
        stack = [self._edges(target)]
        pending = False
        while stack:
            edge = next(stack[-1], None)
            if edge is None:
                short = path.pop()
                finished.add(short)
                del active[short]
                stack.pop()
                continue
            if edge in active:
                cycle = path[active[edge]:]
                smallest = cycle.index(min(cycle))
                return tuple(cycle[smallest:] + cycle[:smallest]), pending
            if edge == source.short or edge in finished:
                continue
            child, state = self._lookup(edge)
            if state == "pending":
                pending = True
            if state == "waiting" and child is not None:
                active[edge] = len(path)
                path.append(edge)
                stack.append(self._edges(child))
        return (), pending

    def evaluate(self, card: Card) -> DepStatus:
        if not self.applies(card):
            return DepStatus()
        targets = []
        for short in dependencies(card, self.members):
            target, state = self._lookup(short)
            cycle: tuple[str, ...] = ()
            pending = False
            if state == "waiting" and target is not None:
                cycle, pending = self._cycle(card, target)
            codes: tuple[str, ...] = () if state in ("waiting", "satisfied", "pending") else (state,)
            if cycle:
                codes += ("cycle",)
            effective: TargetState = state if not codes and state in ("waiting", "satisfied", "pending") else "problem"
            title = self._title(short, target)
            targets.append(Target(short, title, effective, codes, cycle, pending))
        return DepStatus(tuple(targets))
