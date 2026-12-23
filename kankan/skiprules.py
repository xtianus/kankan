"""The rules that say which review objections an implementer skips (review-skip T§2): the rating scales of the
objection summary, the rule type and the parser of the ``skip_objections_when`` setting. Imports nothing from kankan,
so ``tune`` can use it."""

from __future__ import annotations

import operator
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

# review-skip T§2: the ratings of each summary item (thorough-review F§3), lowest first.
SCALES: dict[str, tuple[str, ...]] = {
    "likelihood": ("very unlikely", "unlikely", "possible", "likely", "certain"),
    "effects": ("minor", "moderate", "serious", "critical"),
    "fix effort": ("trivial", "small", "medium", "large"),
}
_COMPARISONS: dict[str, Callable[[int, int], bool]] = {
    "<": operator.lt, "<=": operator.le, "=": operator.eq, ">=": operator.ge, ">": operator.gt}
_CONDITION = re.compile(rf"({'|'.join(SCALES)}) ?(<=|>=|<|>|=) ?(.+)")


@dataclass(frozen=True)
class Rule:
    """One skip rule (review-skip T§2): ``text`` is its canonical form, ``ratings`` maps each item the rule names to
    the ratings it accepts, lowest first."""
    text: str
    ratings: dict[str, tuple[str, ...]]

    def as_json(self) -> dict[str, Any]:
        """The form of the rule in ``workflow.skip_objections`` of ``kankan task`` (review-skip T§4)."""
        return {"rule": self.text, "ratings": {item: list(accepted) for item, accepted in self.ratings.items()}}


def parse(raw: str) -> list[Rule]:
    """The rules of the value ``raw``, in its order; ``[]`` for an empty value. ValueError when any part is invalid
    (review-skip T§2)."""
    text = " ".join(raw.lower().split())
    return [_rule(part.strip()) for part in text.split(";")] if text else []


def _rule(part: str) -> Rule:
    """The rule of one ``;``-separated part, already lower case with single spaces."""
    conditions: list[str] = []
    ratings: dict[str, tuple[str, ...]] = {}
    for condition in part.split(" and "):
        match = _CONDITION.fullmatch(condition)
        if match is None:
            raise ValueError(part)
        item, comparison, rating = match.groups()
        scale = SCALES[item]
        bound = scale.index(rating)  # ValueError for a rating of another scale
        compare = _COMPARISONS[comparison]
        accepted = tuple(value for position, value in enumerate(scale)
                         if compare(position, bound) and value in ratings.get(item, scale))
        if not accepted:
            raise ValueError(part)
        ratings[item] = accepted
        conditions.append(f"{item} {comparison} {rating}")
    return Rule(" and ".join(conditions), ratings)
