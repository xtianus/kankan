"""Agent sections in a card's description (card instructions F§23.2, T§23.2).

A description is the card's specification, followed by agent sections that each start with an agent heading
(``## agent: <target> [<phase>]``). Pure functions only: no I/O.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Iterable

PHASES = ("implementation", "review")
RESERVED = "all"

_CANDIDATE = re.compile(r"^ {0,3}#{1,6}[ \t]+agent:(.*)$", re.IGNORECASE)
_CLOSING_HASHES = re.compile(r"(?:^|[ \t]+)#+$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})")
# Markdown line endings only: str.splitlines also splits on \v, \f, \x1c-\x1e, \x85, U+2028 and U+2029.
_LINE_END = re.compile(r"(?<=\n)|(?<=\r)(?!\n)")


@dataclass(frozen=True)
class Problem:
    line: int
    heading: str
    reason: str


@dataclass(frozen=True)
class Section:
    target: str
    phase: str | None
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


def _target_phase(rest: str, types: set[str]) -> tuple[tuple[str, str | None] | None, str | None]:
    """The (target, phase) of a candidate's text after ``agent:``, or the reason it is invalid."""
    rest = _CLOSING_HASHES.sub("", rest.rstrip())
    words = rest.lower().split()
    if not words:
        return None, "no target after `agent:`"
    if words[0] not in types | {RESERVED}:
        return None, f"{_quote(words[0])} is not an agent type"
    if len(words) > 1 and words[1] not in PHASES:
        return None, f"{_quote(words[1])} is not a phase"
    if len(words) > 2:
        return None, "unexpected words after the phase"
    return (words[0], words[1] if len(words) > 1 else None), None


def parse(desc: str, agent_types: Iterable[str]) -> Parsed:
    types = {name.lower() for name in agent_types}
    spec_end = None
    offset = 0
    fence = None  # (character, length) of the open fenced code block
    sections: list[Section] = []
    problems: list[Problem] = []
    seen: dict[tuple[str, str | None], int] = {}
    current: tuple[str, str | None, str, list[str], int] | None = None  # target, phase, heading, body lines, line
    def close() -> None:
        if current:
            sections.append(Section(current[0], current[1], current[2], _render(current[2], current[3]), current[4]))
    for number, raw in enumerate((part for part in _LINE_END.split(desc) if part), start=1):
        text = raw.rstrip("\r\n")
        start = offset
        offset += len(raw)
        if fence:
            if re.match(r"^ {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",}[ \t]*$", text):
                fence = None
            if current:
                current[3].append(text)
            continue
        opening = _FENCE_OPEN.match(text)
        if opening and opening.group(1)[0] == "`" and "`" in text[opening.end():]:
            opening = None  # a backtick fence's info string has no backtick: this is an inline code span
        if opening:
            fence = (opening.group(1)[0], len(opening.group(1)))
            if current:
                current[3].append(text)
            continue
        candidate = _CANDIDATE.match(text)
        if not candidate:
            if current:
                current[3].append(text)
            continue
        if spec_end is None:
            spec_end = start
        close()
        current = None
        heading = text.rstrip()
        scope, reason = _target_phase(candidate.group(1), types)
        if scope and scope in seen:
            reason = f"duplicate heading (first at line {seen[scope]})"
        if reason:
            problems.append(Problem(number, heading.strip(), reason))
            continue
        assert scope is not None
        seen[scope] = number
        current = (scope[0], scope[1], heading, [], number)
    close()
    return Parsed(desc if spec_end is None else desc[:spec_end], tuple(sections), tuple(problems))


def for_seat(parsed: Parsed, agent_type: str, phase: str) -> str | None:
    """The sections for a seat of ``agent_type`` in ``phase``, in description order; None when none matches."""
    agent_type = agent_type.lower()  # targets are lowercased by ``parse``
    matching = [section.body for section in parsed.sections
                if section.target in (agent_type, RESERVED) and section.phase in (None, phase)]
    return "\n\n".join(matching) if matching else None


def fingerprint(desc: str, agent_types: Iterable[str]) -> str:
    normalized = desc.replace("\r\n", "\n").replace("\r", "\n")
    data = normalized + "\n\0" + ",".join(sorted(agent_types))
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def problems_text(problems: Iterable[Problem]) -> str:
    return "; ".join(f"line {problem.line}: {problem.reason}" for problem in problems)


# ---------------------------------------------------------------- the `Instructions` card (F§23.6, T§23.6)

INSTRUCTIONS_TITLE = "Instructions"
DESCRIPTION_LIMIT = 16384


def _block(target: str, placeholders: bool) -> str:
    lines = []
    for suffix in ("", " implementation", " review"):
        lines.append(f"## agent: {target}{suffix}")
        if placeholders:
            lines.append(f"Instructions for {target}{suffix} go here.")
    return "```\n" + "\n".join(lines) + "\n```"


def help_text(agent_types: Iterable[str]) -> str:
    """The description of the `Instructions` card: deterministic for a set of agent types."""
    from kankan import messages
    types = sorted(set(agent_types))
    def build(placeholders: bool) -> str:
        parts = [messages.INSTRUCTIONS_HELP_INTRO,
                 messages.INSTRUCTIONS_HELP_FORMS.format(types=", ".join(f"`{name}`" for name in types)),
                 messages.INSTRUCTIONS_HELP_COPY]
        parts += [_block(name, placeholders) for name in types + [RESERVED]]
        parts += [messages.INSTRUCTIONS_HELP_RULES, messages.INSTRUCTIONS_HELP_FOOTER]
        return "\n\n".join(parts) + "\n"
    text = build(True)
    return text if len(text.encode("utf-16-le")) // 2 <= DESCRIPTION_LIMIT else build(False)


def normalize_help(text: str) -> str:
    """Line endings, trailing horizontal whitespace and trailing blank lines do not count as a difference."""
    lines = [line.rstrip(" \t") for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).rstrip("\n")
