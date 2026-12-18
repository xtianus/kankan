"""Agent sections in a card's description (workflow technical §18): the heading line of §18.1 (``agent`` followed by a
colon, a space, a tab or the end) and phase-aware targets.

Targets are the notes synonyms, ``all``, a phase, a harness, a phase followed by a harness, and a type target: the
harness and family, then optionally the version, the variant and the effort, matching every offered type whose given
parts are equal (§18.2). The families, versions, variants and efforts are those of the offered type names, so ``parse``
keeps the same inputs as before. ``for_instance`` delivers the sections reaching an instance (§18.3), ``help_text`` is
the description of the `Instructions` card (§18.5). Pure functions only: no I/O.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Collection, Iterable

from kankan.model_catalog import MODEL_PARTS, TYPE_PATTERN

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


# harness, family, version digits, variant, effort; "" for a part left out. For a harness whose adapter names its models
# (devin-harness T§4) the parts are the harness, the model name, "", "" and the effort: the model name stands for family
# and version and is matched exactly.
TypeKey = tuple[str, str, str, str, str]


@dataclass(frozen=True)
class Section:
    target: str  # normalized: `none`, `all`, `<phase>`, `<harness>`, `<phase>-<harness>` or a type target
    heading: str
    body: str
    line: int
    type_key: TypeKey | None = None  # the parts of a type target
    exact: bool = False  # the target names a model of a named catalog: its model name is matched exactly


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


def type_key(name: str, named: Collection[str] = ()) -> TypeKey | None:
    """The parts of a full type name (``codex-gpt61sol-high``), or None when it is not one. A type of a harness in
    ``named`` keeps its whole model name (``devin-fopus55swe21medium-medium``); a model name that is not
    ``<family><digits><variant>`` keeps it too."""
    found = TYPE_PATTERN.fullmatch(name.lower())
    if found is None:
        return None
    harness, model, effort = found.groups()
    split = None if harness in named else MODEL_PARTS.fullmatch(model)
    if split is None:
        return (harness, model, "", "", effort)
    return (harness, split.group(1), split.group(2), split.group(3), effort)


def matches(key: TypeKey, agent_type: TypeKey) -> bool:
    """A type target matches a type when the harnesses and families are equal and each given part is equal."""
    return key[:2] == agent_type[:2] and all(not part or part == theirs for part, theirs in zip(key[2:], agent_type[2:]))


def type_target(harness: str, rest: str, types: set[str], named: Collection[str] = ()) -> tuple[TypeKey | None, str | None]:
    """``<harness>-<rest>`` as a type target (workflow T§18.2 step 4): ``rest`` is the compact model, optionally
    followed by ``-<effort>``; the family is the longest of the harness's families it starts with, then the version
    digits, then the variant, which must be one the harness has for that family. The reason when it is none, or when it
    matches no type the harness offers."""
    offered = [key for key in (type_key(name, named) for name in types) if key is not None and key[0] == harness]
    invalid = f"{_quote(harness + '-' + rest)} is not an agent type {harness} offers"
    parts = rest.split("-")
    if len(parts) > 2 or not all(parts):
        return None, invalid
    compact_model, effort = parts[0], parts[1] if len(parts) == 2 else ""
    if harness in named:  # devin-harness T§4: a full type or ``<harness>-<model name>``, matched exactly
        exact: TypeKey = (harness, compact_model, "", "", effort)
        return (exact, None) if any(matches(exact, other) for other in offered) else (None, invalid)
    families = sorted({key[1] for key in offered if compact_model.startswith(key[1])}, key=len, reverse=True)
    if not families:
        return None, invalid
    family = families[0]
    tail = re.fullmatch(r"(\d*)([a-z]*)", compact_model[len(family):])
    if tail is None:
        return None, invalid
    digits, variant = tail.groups()
    if variant and variant not in {key[3] for key in offered if key[1] == family}:
        return None, invalid
    key: TypeKey = (harness, family, digits, variant, effort)
    if not any(matches(key, other) for other in offered):
        return None, invalid
    return key, None


def _normalized(key: TypeKey) -> str:
    return f"{key[0]}-{key[1]}{key[2]}{key[3]}" + (f"-{key[4]}" if key[4] else "")


def target_of(text: str, harnesses: set[str], types: set[str],
              named: Collection[str] = ()) -> tuple[str | None, str | None]:
    """The normalized target of a heading's text after ``agent`` (workflow T§18.2), or the reason it is invalid."""
    target, _, reason = _target(text, harnesses, types, named)
    return target, reason


def _target(text: str, harnesses: set[str], types: set[str],
            named: Collection[str] = ()) -> tuple[str | None, TypeKey | None, str | None]:
    words = text.strip().lstrip(":").strip().lower().split()
    if not words:
        return None, None, "no target after `agent`"
    joined = " ".join(words)
    if joined in _NOTES_SYNONYMS:
        return NOTES, None, None
    if joined == ALL:
        return ALL, None, None
    if joined in PHASE_WORDS:
        return PHASE_WORDS[joined], None, None
    if joined in harnesses:
        return joined, None, None
    pair = _PHASE_HARNESS.match(joined)
    if pair and pair.group(1) in PHASE_WORDS:
        if pair.group(2) in harnesses:
            return f"{PHASE_WORDS[pair.group(1)]}-{pair.group(2)}", None, None
        return None, None, f"{_quote(pair.group(2))} is not a harness"
    if pair and pair.group(2) in PHASE_WORDS and pair.group(1) in harnesses:
        return None, None, f"{_quote(joined)}: write the phase before the harness"
    harness, _, rest = joined.partition("-")
    if len(words) == 1 and harness in harnesses and rest:
        key, reason = type_target(harness, rest, types, named)
        return (None, None, reason) if key is None else (_normalized(key), key, None)
    return None, None, f"{_quote(joined)} is not a target"


def parse(desc: str, harnesses: Iterable[str], types: Iterable[str], named: Collection[str] = ()) -> Parsed:
    """The specification (the text before the first heading candidate), the agent sections and the problems of
    ``desc``; ``harnesses`` are the configured harnesses, ``types`` the type names their adapters offer, ``named`` the
    harnesses whose adapter names its models (their type targets are matched exactly, devin-harness T§4)."""
    known_harnesses = {name.lower() for name in harnesses}
    known_types = {name.lower() for name in types}
    spec_end = None
    offset = 0
    fence = None  # (character, length) of the open fenced code block
    sections: list[Section] = []
    problems: list[Problem] = []
    seen: dict[str, int] = {}
    current: tuple[str, str, list[str], int, TypeKey | None] | None = None  # target, heading, body, line, type key

    def close() -> None:
        if current:
            key = current[4]
            sections.append(Section(current[0], current[1], _render(current[1], current[2]), current[3], key,
                                    key is not None and key[0] in named))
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
        target, key, reason = _target(candidate.group(1), known_harnesses, known_types, named)
        if target is not None and target in seen:
            reason = f"duplicate heading (first at line {seen[target]})"
        if reason:
            problems.append(Problem(number, heading.strip(), reason))
            continue
        assert target is not None
        seen[target] = number
        current = (target, heading, [], number, key)
    close()
    return Parsed(desc if spec_end is None else desc[:spec_end], tuple(sections), tuple(problems))


def fingerprint(desc: str, agent_types: Iterable[str]) -> str:
    """``sha1`` of the description and the offered types (workflow T§18.4): each wrong version is reported once."""
    normalized = desc.replace("\r\n", "\n").replace("\r", "\n")
    data = normalized + "\n\0" + ",".join(sorted(agent_types))
    return hashlib.sha1(data.encode()).hexdigest()[:12]


def reaches(section: Section, phase: str, agent_type: str) -> bool:
    """Whether ``section`` reaches an instance of ``agent_type`` in ``phase`` (workflow T§18.3): its target is `all`,
    the phase, the harness, the phase and harness, or a type target matching the type."""
    agent_type = agent_type.lower()
    harness = agent_type.split("-", 1)[0]
    if section.type_key is not None:
        mine = type_key(agent_type, {harness} if section.exact else ())
        return mine is not None and matches(section.type_key, mine)
    return section.target in (ALL, phase, harness, f"{phase}-{harness}")


def for_instance(parsed: Parsed, phase: str, agent_type: str) -> str | None:
    """The sections reaching an instance of ``agent_type`` in ``phase``, each with its heading line, in description
    order, separated by a blank line; None when none does (workflow T§18.3)."""
    matching = [section.body for section in parsed.sections if reaches(section, phase, agent_type)]
    return "\n\n".join(matching) if matching else None


def problems_text(problems: Iterable[Problem]) -> str:
    return "; ".join(f"line {problem.line}: {problem.reason}" for problem in problems)


# ---------------------------------------------------------------------- the `Instructions` card (workflow T§18.5)

DESCRIPTION_LIMIT = 16384
PHASE_TARGETS = ("analysis", "impl", "review", "integration")


def _block(targets: Iterable[str], placeholders: bool) -> str:
    from kankan import messages
    lines = []
    for target in targets:
        lines.append(f"## agent: {target}")
        if placeholders:
            lines.append(messages.INSTRUCTIONS_HELP_PLACEHOLDER.format(target=target))
    return "```\n" + "\n".join(lines) + "\n```"


def help_text(harnesses: Iterable[str], types: Iterable[str]) -> str:
    """The description of the `Instructions` card (workflow F§11.5), deterministic for the configured harnesses and
    the effective types: one block of example headings per harness, one with `all`, the phases and `none`. Without
    the placeholder lines when it would not fit in a card description."""
    from kankan import messages
    harness_names = sorted({name.lower() for name in harnesses})
    type_names = sorted({name.lower() for name in types})
    example = f"`{type_names[0]}`" if type_names else "`codex-gpt61sol-high`"

    def build(placeholders: bool) -> str:
        parts = [messages.INSTRUCTIONS_HELP_INTRO,
                 messages.INSTRUCTIONS_HELP_TARGETS.format(
                     harnesses=", ".join(f"`{name}`" for name in harness_names) or "none",
                     types=", ".join(f"`{name}`" for name in type_names) or "none", example=example),
                 messages.INSTRUCTIONS_HELP_COPY]
        parts += [_block([harness, *(f"{phase} {harness}" for phase in PHASE_TARGETS)], placeholders)
                  for harness in harness_names]
        parts.append(_block([ALL, *PHASE_TARGETS, NOTES], placeholders))
        parts += [messages.INSTRUCTIONS_HELP_RULES, messages.INSTRUCTIONS_HELP_FOOTER]
        return "\n\n".join(parts) + "\n"
    text = build(True)
    return text if len(text.encode("utf-16-le")) // 2 <= DESCRIPTION_LIMIT else build(False)


def normalize_help(text: str) -> str:
    """Line endings, trailing horizontal whitespace and trailing blank lines do not count as a difference."""
    lines = [line.rstrip(" \t") for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return "\n".join(lines).rstrip("\n")
