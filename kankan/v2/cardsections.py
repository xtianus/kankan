"""Agent sections in a card's description (workflow technical §18). Copied from ``kankan/cardsections.py``; changed:
the heading line of §18.1 (``agent`` followed by a colon, a space, a tab or the end) and phase-aware targets.

Plan Task 12 brings what the dispatcher needs to refuse a card with invalid headings (``parse``, ``fingerprint``,
``problems_text``): targets are the notes synonyms, ``all``, a phase, a harness, a phase followed by a harness, and
an exact type name a harness's adapter offers. Task 14 completes §18.2 (partial type targets matched by family,
version and variant) and the delivery of §18.3. Pure functions only: no I/O.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Iterable

ALL = "all"
NOTES = "none"  # the notes target: its section reaches no agent
_NOTES_SYNONYMS = frozenset({"none", "no", "skip", "ignore"})
PHASE_WORDS = {"analysis": "analysis", "impl": "impl", "implementation": "impl", "review": "review",
               "integration": "integration"}

_CANDIDATE = re.compile(r"^ {0,3}#{1,6}[ \t]*agent(?::|(?=\s)|$)(.*?)[ \t]*#*[ \t]*$", re.IGNORECASE)
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_PHASE_HARNESS = re.compile(r"^(\S+)(?: | ?- ?)(\S+)$")  # spaces collapsed: `impl claude`, `impl-claude`, `impl - claude`
# Markdown line endings only: str.splitlines also splits on \v, \f, \x1c-\x1e, \x85, U+2028 and U+2029.
_LINE_END = re.compile(r"(?<=\n)|(?<=\r)(?!\n)")


@dataclass(frozen=True)
class Problem:
    line: int
    heading: str
    reason: str


@dataclass(frozen=True)
class Section:
    target: str  # normalized: `none`, `all`, `<phase>`, `<harness>`, `<phase>-<harness>` or a type name
    heading: str
    body: str
    line: int


@dataclass(frozen=True)
class Parsed:
    spec: str
    sections: tuple[Section, ...]
    problems: tuple[Problem, ...]

    @property
    def valid(self) -> bool:
        return not self.problems


def _render(heading: str, body_lines: list[str]) -> str:
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    while body_lines and not body_lines[-1].strip():
        body_lines.pop()
    return "\n".join([heading] + body_lines)


def _quote(word: str, limit: int = 40) -> str:
    """A token as quoted in a problem: problems stay short whatever the user wrote."""
    return f"`{word if len(word) <= limit else word[:limit - 1] + '…'}`"


def target_of(text: str, harnesses: set[str], types: set[str]) -> tuple[str | None, str | None]:
    """The normalized target of a heading's text after ``agent`` (workflow T§18.2), or the reason it is invalid."""
    words = text.strip().lstrip(":").strip().lower().split()
    if not words:
        return None, "no target after `agent`"
    joined = " ".join(words)
    if joined in _NOTES_SYNONYMS:
        return NOTES, None
    if joined == ALL:
        return ALL, None
    if joined in PHASE_WORDS:
        return PHASE_WORDS[joined], None
    if joined in harnesses:
        return joined, None
    if joined in types:
        return joined, None
    pair = _PHASE_HARNESS.match(joined)
    if pair and pair.group(1) in PHASE_WORDS:
        if pair.group(2) in harnesses:
            return f"{PHASE_WORDS[pair.group(1)]}-{pair.group(2)}", None
        return None, f"{_quote(pair.group(2))} is not a harness"
    if pair and pair.group(2) in PHASE_WORDS:
        return None, f"{_quote(joined)}: write the phase before the harness"
    harness = joined.split("-", 1)[0]
    if len(words) == 1 and harness in harnesses:
        return None, f"{_quote(joined)} is not an agent type {harness} offers"
    return None, f"{_quote(joined)} is not a target"


def parse(desc: str, harnesses: Iterable[str], types: Iterable[str]) -> Parsed:
    """The specification (the text before the first heading candidate), the agent sections and the problems of
    ``desc``; ``harnesses`` are the configured harnesses, ``types`` the type names their adapters offer."""
    known_harnesses = {name.lower() for name in harnesses}
    known_types = {name.lower() for name in types}
    spec_end = None
    offset = 0
    fence = None  # (character, length) of the open fenced code block
    sections: list[Section] = []
    problems: list[Problem] = []
    seen: dict[str, int] = {}
    current: tuple[str, str, list[str], int] | None = None  # target, heading, body lines, line

    def close() -> None:
        if current:
            sections.append(Section(current[0], current[1], _render(current[1], current[2]), current[3]))
    for number, raw in enumerate((part for part in _LINE_END.split(desc) if part), start=1):
        text = raw.rstrip("\r\n")
        start = offset
        offset += len(raw)
        if fence:
            if re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}[ \t]*$", text):
                fence = None
            if current:
                current[2].append(text)
            continue
        opening = _FENCE_OPEN.match(text)
        if opening and opening.group(1)[0] == "`" and "`" in text[opening.end():]:
            opening = None  # a backtick fence's info string has no backtick: this is an inline code span
        if opening:
            fence = (opening.group(1)[0], len(opening.group(1)))
            if current:
                current[2].append(text)
            continue
        candidate = _CANDIDATE.match(text)
        if not candidate:
            if current:
                current[2].append(text)
            continue
        if spec_end is None:
            spec_end = start
        close()
        current = None
        heading = text.rstrip()
        target, reason = target_of(candidate.group(1), known_harnesses, known_types)
        if target is not None and target in seen:
            reason = f"duplicate heading (first at line {seen[target]})"
        if reason:
            problems.append(Problem(number, heading.strip(), reason))
            continue
        assert target is not None
        seen[target] = number
        current = (target, heading, [], number)
    close()
    return Parsed(desc if spec_end is None else desc[:spec_end], tuple(sections), tuple(problems))


def fingerprint(desc: str, agent_types: Iterable[str]) -> str:
    """``sha1`` of the description and the offered types (workflow T§18.4): each wrong version is reported once."""
    normalized = desc.replace("\r\n", "\n").replace("\r", "\n")
    data = normalized + "\n\0" + ",".join(sorted(agent_types))
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def reaches(target: str, phase: str, agent_type: str) -> bool:
    """Whether a section with ``target`` reaches an instance of ``agent_type`` in ``phase`` (workflow T§18.3)."""
    agent_type = agent_type.lower()
    harness = agent_type.split("-", 1)[0]
    return target in (ALL, phase, harness, f"{phase}-{harness}", agent_type)


def for_instance(parsed: Parsed, phase: str, agent_type: str) -> str | None:
    """The sections reaching an instance of ``agent_type`` in ``phase``, each with its heading line, in description
    order, separated by a blank line; None when none does (workflow T§18.3)."""
    matching = [section.body for section in parsed.sections if reaches(section.target, phase, agent_type)]
    return "\n\n".join(matching) if matching else None


def problems_text(problems: Iterable[Problem]) -> str:
    return "; ".join(f"line {problem.line}: {problem.reason}" for problem in problems)
