"""Card instructions of version 0.2 (workflow functional §11, technical §18): the heading line, the targets (phases,
phase and harness, partial type targets), duplicates, fenced code blocks, the delivery to an instance and the
`Instructions` card's text."""
import pytest

from kankan import cardsections
from kankan.cardsections import for_instance, help_text, normalize_help, parse

HARNESSES = ["claude", "codex"]
TYPES = ["claude-opus55-high", "claude-opus55-medium", "claude-opus46-high", "claude-sonnet46-medium",
         "codex-gpt61sol-high", "codex-gpt61sol-low", "codex-gpt61-high", "codex-gpt6astra-high", "codex-gpt7sol-high"]


def targets(desc):
    parsed = parse(desc, HARNESSES, TYPES)
    assert parsed.valid, parsed.problems
    return [section.target for section in parsed.sections]


def problems(desc):
    parsed = parse(desc, HARNESSES, TYPES)
    assert not parsed.valid
    return cardsections.problems_text(parsed.problems)


def reached(desc, phase, agent_type):
    parsed = parse(desc, HARNESSES, TYPES)
    return [section.target for section in parsed.sections if cardsections.reaches(section, phase, agent_type)]


# ---------------------------------------------------------------------- targets (T§18.2)

@pytest.mark.parametrize("heading, target", [
    ("## agent: all", "all"),
    ("## agent: review", "review"),
    ("## agent: implementation", "impl"),
    ("## agent: claude", "claude"),
    ("## agent: impl claude", "impl-claude"),
    ("## agent: impl-claude", "impl-claude"),
    ("## agent: impl - claude", "impl-claude"),
    ("##AGENT:Impl Claude", "impl-claude"),
    ("##agent impl claude", "impl-claude"),
    ("### Agent:   Integration\tCodex  ##", "integration-codex"),
    ("## agent: codex-gpt61sol-high", "codex-gpt61sol-high"),
    ("## agent: codex-gptsol", "codex-gptsol"),
    ("## agent: codex-gpt61", "codex-gpt61"),
    ("## agent: claude-opus-high", "claude-opus-high"),
    ("## agent: claude-opus", "claude-opus"),
    ("## agent: none", "none"), ("## agent: no", "none"), ("## agent: skip", "none"), ("## agent: ignore", "none"),
])
def test_valid_targets(heading, target):
    assert targets(f"Spec.\n\n{heading}\nbody") == [target]


@pytest.mark.parametrize("heading, reason", [
    ("## agent: cluade", "`cluade` is not a target"),
    ("## agent: all review", "`all review` is not a target"),
    ("## agent: claude review", "write the phase before the harness"),
    ("## agent: claude-review", "write the phase before the harness"),
    ("## agent: impl cluade", "`cluade` is not a harness"),
    ("## agent: codex-gpt99", "`codex-gpt99` is not an agent type codex offers"),
    ("## agent: codex-gptluna", "is not an agent type codex offers"),  # an unknown variant
    ("## agent: claude-opus-ultra", "is not an agent type claude offers"),  # no Opus at that effort
    ("## agent: claude-opus55-high-x", "is not an agent type claude offers"),
    ("## agent: codex-gpt7astra", "is not an agent type codex offers"),  # parts each known, no such type
    ("## agent: impl claude please", "is not a target"),
    ("## Agent notes", "`notes` is not a target"),
    ("## agent", "no target after `agent`"),
    ("## agent:", "no target after `agent`"),
])
def test_invalid_targets(heading, reason):
    assert reason in problems(f"Spec.\n\n{heading}\nbody")


def test_ordinary_headings():
    desc = "Spec.\n## Agents\n## Agentic tools\n## Tests\n`## agent: all` in a code span"
    parsed = parse(desc, HARNESSES, TYPES)
    assert parsed.valid and parsed.sections == () and parsed.spec == desc


def test_duplicates_after_normalization():
    text = problems("Spec.\n## agent: none\na\n## agent: skip\nb\n## agent: ignore\nc")
    assert text == "line 4: duplicate heading (first at line 2); line 6: duplicate heading (first at line 2)"
    assert "duplicate heading" in problems("## agent: impl\na\n## agent: Implementation\nb")
    assert "duplicate heading" in problems("## agent: impl claude\na\n## agent: impl-claude\nb")
    assert "duplicate heading" in problems("## agent: codex-gptsol\na\n## agent: CODEX-GPTSOL\nb")
    assert targets("## agent: codex-gptsol\na\n## agent: codex-gpt61sol-high\nb") == ["codex-gptsol",
                                                                                      "codex-gpt61sol-high"]


def test_fenced_blocks():
    desc = ("Spec.\n```\n## agent: cluade\n```\n~~~~\n## agent: all\n~~~\nstill fenced\n~~~~\n"
            "## agent: review\nbody\n```python\n## agent: claude\n```\nafter")
    parsed = parse(desc, HARNESSES, TYPES)
    assert parsed.valid and [s.target for s in parsed.sections] == ["review"]
    assert parsed.sections[0].body == "## agent: review\nbody\n```python\n## agent: claude\n```\nafter"
    assert parsed.spec.startswith("Spec.\n```\n## agent: cluade")
    unclosed = parse("Spec.\n## agent: all\nx\n```\n## agent: cluade\n## agent: all\n", HARNESSES, TYPES)
    assert unclosed.valid and [s.target for s in unclosed.sections] == ["all"]
    assert unclosed.sections[0].body.endswith("## agent: all")


# ---------------------------------------------------------------------- delivery (T§18.3)

def test_partial_type_targets_reach_matching_types():
    desc = ("Spec.\n## agent: codex-gptsol\nsol\n## agent: codex-gpt61\nsix one\n## agent: claude-opus-high\nopus high\n"
            "## agent: claude-opus\nopus\n## agent: codex-gpt61sol-high\nexact")
    assert reached(desc, "review", "codex-gpt61sol-high") == ["codex-gptsol", "codex-gpt61", "codex-gpt61sol-high"]
    assert reached(desc, "impl", "codex-gpt61sol-low") == ["codex-gptsol", "codex-gpt61"]
    assert reached(desc, "impl", "codex-gpt7sol-high") == ["codex-gptsol"]
    assert reached(desc, "impl", "codex-gpt61-high") == ["codex-gpt61"]
    assert reached(desc, "impl", "codex-gpt6astra-high") == []
    assert reached(desc, "analysis", "claude-opus55-high") == ["claude-opus-high", "claude-opus"]
    assert reached(desc, "analysis", "claude-opus46-high") == ["claude-opus-high", "claude-opus"]
    assert reached(desc, "analysis", "claude-opus55-medium") == ["claude-opus"]
    assert reached(desc, "analysis", "claude-sonnet46-medium") == []


def test_workflow_examples_delivery():
    """Workflow F§11.2 and F§15 test 22: every reaching section, in description order, with its heading line; `none`
    reaches nobody."""
    desc = ("Build it.\n\n## agent: all\nRun the full test suite before committing.\nWrite commit messages in English.\n\n"
            "## agent: review codex\nOnly run the tests touching the changed module.\n\n## agent: impl claude\nAdvisor.\n"
            "\n## agent: codex-gptsol\nSol.\n\n## agent: codex-gpt61sol-high\nExact.\n\n## agent: none\nFor people.")
    parsed = parse(desc, HARNESSES, TYPES)
    assert parsed.spec == "Build it.\n\n"
    assert for_instance(parsed, "review", "codex-gpt61sol-high") == (
        "## agent: all\nRun the full test suite before committing.\nWrite commit messages in English.\n\n"
        "## agent: review codex\nOnly run the tests touching the changed module.\n\n"
        "## agent: codex-gptsol\nSol.\n\n## agent: codex-gpt61sol-high\nExact.")
    assert for_instance(parsed, "impl", "claude-opus55-high") == (
        "## agent: all\nRun the full test suite before committing.\nWrite commit messages in English.\n\n"
        "## agent: impl claude\nAdvisor.")
    assert reached(desc, "review", "claude-opus55-high") == ["all"]  # impl claude reaches only Claude implementers
    assert all("For people." not in (for_instance(parsed, phase, agent_type) or "")
               for phase in ("analysis", "impl", "review", "integration") for agent_type in TYPES)
    assert for_instance(parse("Spec only.", HARNESSES, TYPES), "impl", "claude-opus55-high") is None
    phases = parse("## agent: analysis\na\n## agent: integration\ni\n## agent: claude\nc", HARNESSES, TYPES)
    assert for_instance(phases, "integration", "codex-gpt7sol-high") == "## agent: integration\ni"
    assert for_instance(phases, "analysis", "claude-opus55-high") == "## agent: analysis\na\n\n## agent: claude\nc"


def test_invalid_description_keeps_spec_and_lists_problems():
    parsed = parse("Spec.\n## agent: cluade\nx\n## agent: claude review\ny\n## agent: all\nz", HARNESSES, TYPES)
    assert parsed.spec == "Spec.\n" and len(parsed.problems) == 2
    assert [problem.line for problem in parsed.problems] == [2, 4]


# ---------------------------------------------------------------------- Devin targets (devin-harness T§4)

DEVIN_TYPES = ["devin-swe21-medium", "devin-swe21-default", "devin-swe21lightning-medium", "devin-opus55fast-high",
               "devin-opus55-high", "devin-fopus55swe21medium-medium", "devin-fopus55swe21medium-high"]
ALL_TYPES = TYPES + DEVIN_TYPES


def devin_parse(desc):
    return parse(desc, HARNESSES + ["devin"], ALL_TYPES, named=["devin"])


def devin_reached(desc, phase, agent_type):
    parsed = devin_parse(desc)
    assert parsed.valid, parsed.problems
    return [section.target for section in parsed.sections if cardsections.reaches(section, phase, agent_type)]


def test_type_key_keeps_the_whole_model_name_of_a_named_harness():
    assert cardsections.type_key("codex-gpt61sol-high") == ("codex", "gpt", "61", "sol", "high")
    assert cardsections.type_key("devin-opus55fast-high", ["devin"]) == ("devin", "opus55fast", "", "", "high")
    # a model name that is not <family><digits><variant> keeps it whatever the harness
    assert cardsections.type_key("devin-fopus55swe21medium-medium") == ("devin", "fopus55swe21medium", "", "", "medium")
    assert cardsections.type_key("devin-fopus55swe21medium") is None


@pytest.mark.parametrize("heading, target", [
    ("## agent: devin-swe21-medium", "devin-swe21-medium"),
    ("## agent: devin-swe21", "devin-swe21"),
    ("## agent: devin-opus55fast", "devin-opus55fast"),
    ("## agent: devin-fopus55swe21medium-medium", "devin-fopus55swe21medium-medium"),
    ("## agent: devin-fopus55swe21medium", "devin-fopus55swe21medium"),
    ("## agent: devin", "devin"),
    ("## agent: impl devin", "impl-devin"),
])
def test_devin_targets(heading, target):
    parsed = devin_parse(heading + "\nText.")
    assert parsed.valid, parsed.problems
    assert [section.target for section in parsed.sections] == [target]


def test_a_devin_model_name_is_matched_exactly_not_as_a_prefix():
    desc = "## agent: devin-opus55\nExact.\n\n## agent: devin-fopus55swe21medium\nFusion."
    assert devin_reached(desc, "impl", "devin-opus55-high") == ["devin-opus55"]
    assert devin_reached(desc, "impl", "devin-opus55fast-high") == []  # not the model opus55fast
    assert devin_reached(desc, "impl", "devin-fopus55swe21medium-high") == ["devin-fopus55swe21medium"]
    assert devin_reached(desc, "impl", "devin-swe21-medium") == []
    with_effort = "## agent: devin-fopus55swe21medium-medium\nOne type."
    assert devin_reached(with_effort, "review", "devin-fopus55swe21medium-medium") == [
        "devin-fopus55swe21medium-medium"]
    assert devin_reached(with_effort, "review", "devin-fopus55swe21medium-high") == []


@pytest.mark.parametrize("heading", ["## agent: devin-swe99", "## agent: devin-swe21-ultra", "## agent: devin-opus5"])
def test_an_unoffered_devin_model_is_not_a_target(heading):
    parsed = devin_parse(heading + "\nx")
    assert not parsed.valid and "is not an agent type devin offers" in cardsections.problems_text(parsed.problems)


def test_without_named_harnesses_devin_names_are_read_like_the_others():
    """The compatibility default: nothing changes for a caller that passes no ``named``."""
    parsed = parse("## agent: devin-opus55\nx", HARNESSES + ["devin"], ALL_TYPES)
    assert parsed.valid
    assert cardsections.reaches(parsed.sections[0], "impl", "devin-opus55fast-high")  # a prefix match: family and digits


# ---------------------------------------------------------------------- the `Instructions` card (T§18.5)

def test_help_text():
    text = help_text(["codex", "claude"], ["codex-gpt61sol-high", "claude-opus55-high"])
    assert text == help_text(["claude", "codex"], ["claude-opus55-high", "codex-gpt61sol-high", "claude-opus55-high"])
    assert "`claude`, `codex`" in text and "`claude-opus55-high`, `codex-gpt61sol-high`" in text
    assert "left out" in text and "`none`, `no`, `skip` or `ignore`" in text
    assert "## agent: claude\nInstructions for claude go here.\n## agent: analysis claude\n" in text
    for phase in ("analysis", "impl", "review", "integration"):
        assert f"## agent: {phase} codex\nInstructions for {phase} codex go here." in text
    assert "```\n## agent: all\nInstructions for all go here.\n## agent: analysis\n" in text
    assert "## agent: none\nInstructions for none go here.\n```" in text
    assert "type the headings" in text and "more specific prevails" in text and "`## agent: cluade`" in text
    assert text.rstrip().endswith("This card is maintained by `kankan doctor`: edits to it are overwritten.")
    # the examples of the help card are valid headings for the configured harnesses
    blocks = "\n".join(line for line in text.splitlines() if line.startswith("## agent: "))
    assert parse(blocks.replace("\n", "\nx\n"), ["claude", "codex"], ["codex-gpt61sol-high", "claude-opus55-high"]).valid
    many = help_text(["claude", "codex"], [f"codex-gpt{n}sol-high" for n in range(1, 2000)])
    assert "go here" not in many  # too long with the placeholder lines: the headings only
    assert normalize_help(text.replace("\n", "\r\n") + "  \n\n") == normalize_help(text)
    assert normalize_help(text + "x") != normalize_help(text)


def test_agent_headings_and_instructions_accept_a_harness_disabled_everywhere(git_repo, fake_trello, monkeypatch):
    """harness-enable F§7 and F§11 test 15: `## agent: impl codex` stays valid while Codex serves no phase, and the
    Instructions card still documents every known harness."""
    from kankan import cardsections_feedback, settings_setup
    from kankan.config import save_config
    from tests.helpers import bind_project
    from tests.test_choose_type import write_card_values
    project = bind_project(git_repo, fake_trello, monkeypatch)
    project.cfg.agents = {"phases": {phase: [{"type": "claude-opus55-medium", "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    for phase in ("analysis", "impl", "review", "integration"):
        write_card_values(project, phase, {"codex": None})
    harnesses, types = cardsections_feedback.targets(project)
    assert "codex" in harnesses and "codex-gpt61sol-high" in types
    assert parse("Spec.\n## agent: impl codex\nbody", harnesses, types).valid
    assert "## agent: impl codex" in settings_setup.instructions_text(project)
