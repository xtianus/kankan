"""The shipped skills of version 0.2 (skills technical §2, §4): their files, front matter, loaders and the texts the
``kankan.tune`` readmes take from their descriptions. The texts are drafts until the swap; these tests pin their shape."""
import re
from pathlib import Path

import pytest

from kankan.errors import Status
from kankan import messages, tune

ROOT = Path(tune.__file__).parent / "skills"
SKILLS = tune.SKILLS


def split(text):
    lines = text.splitlines(keepends=True)
    assert lines[0] == "---\n", "front matter expected"
    end = next(i for i in range(1, len(lines)) if lines[i] == "---\n")
    fields = {}
    for line in lines[1:end]:
        key, _, value = line.rstrip("\n").partition(": ")
        fields[key] = value
    return fields, "".join(lines[:end + 1]), "".join(lines[end + 1:])


def skill_text(skill):
    return (ROOT / skill / "SKILL.md").read_text(encoding="utf-8")


def test_every_skill_has_a_skill_file_and_a_loader_and_nothing_else():
    assert sorted(path.name for path in ROOT.iterdir() if path.is_dir()) == sorted(SKILLS)
    for skill in SKILLS:
        assert sorted(path.name for path in (ROOT / skill).iterdir()) == ["LOADER.md", "SKILL.md"]


@pytest.mark.parametrize("skill", SKILLS)
def test_front_matter_names_the_skill_and_says_what_it_covers_and_when_to_use_it(skill):
    fields, _, body = split(skill_text(skill))
    assert list(fields) == ["name", "description"] and fields["name"] == skill
    description = fields["description"]
    # one line of plain YAML: no `: ` (a mapping) and no ` #` (a comment) inside, and no quoting needed
    assert ": " not in description and " #" not in description and not description.startswith(("'", '"', "`"))
    assert re.fullmatch(r"Covers (.+?)\. Use when (.+)\.", description), description
    assert body.startswith("\n# ")  # the title follows the front matter


@pytest.mark.parametrize("skill", SKILLS)
def test_loader_has_the_front_matter_of_the_skill_and_runs_skill_show(skill):
    _, front, _ = split(skill_text(skill))
    loader = (ROOT / skill / "LOADER.md").read_text(encoding="utf-8")
    fields, loader_front, body = split(loader)
    assert loader_front == front
    assert body == (f"\nRun `kankan skill show {skill}` in your working directory and follow the text it prints: it is "
                    f"this skill for the current project. If the command fails, stop and report the error.\n")


def test_readme_texts_take_what_a_skill_covers_from_its_description():
    assert not hasattr(messages, "TUNE_SKILL_COVERS")  # the description is the only source
    for skill in SKILLS:
        description = split(skill_text(skill))[0]["description"]
        covers = re.fullmatch(r"Covers (.+?)\. Use when (.+)\.", description).group(1)
        assert tune.skill_covers(skill) == covers
        for kind in ("skills-override", "skills-extend"):
            assert f"covers {covers}." in tune.readme_text(kind, skill)


@pytest.mark.parametrize("skill", SKILLS)
def test_text_is_not_hard_wrapped_and_ends_with_one_newline(skill):
    for name in ("SKILL.md", "LOADER.md"):
        text = (ROOT / skill / name).read_text(encoding="utf-8")
        assert text.endswith("\n") and not text.endswith("\n\n") and "\r" not in text
        in_code = False
        previous_prose = False
        for line in split(text)[2].splitlines():  # the front matter is one `key: value` per line
            if line.startswith("```"):
                in_code = not in_code
                previous_prose = False
                continue
            prose = bool(line) and not in_code and not line.startswith(("#", "|", "-", "<!--", "---")) \
                and not re.match(r"\d+\. ", line) and not line.startswith("   ")
            assert not (prose and previous_prose), f"{skill}/{name}: a wrapped paragraph at {line!r}"
            previous_prose = prose


def test_workflow_skill_says_what_to_do_on_every_status():
    text = skill_text("kankan-workflow")
    section = text[text.index("## Statuses"):]
    for status in Status:
        if status is Status.SUCCESS:
            continue
        assert f"`{status.value}`" in section, status
    assert "`success`" in section
    for field in ("card_instructions", "answers_block", "integration_context", "integration_branch", "hold",
                  "attachments", "comments", "workflow"):
        assert f"`{field}`" in text, field


# What each draft must tell the agent to run (skills technical §4); Task 20 checks the commands against the CLI.
COMMANDS = {
    "kankan-workflow": ["kankan task --json", "kankan note", "kankan ask", "kankan fail", "kankan block", "kankan yield",
                        "kankan wait"],
    "kankan-analysis": ["kankan question", "kankan done --spec", "kankan done --technical", "kankan done --plan",
                        "kankan teamreview", "kankan ask", "## Affected files", "kankan wait --json"],
    "kankan-implementation": ["kankan done --plan", "kankan done --skip-review", "kankan answer --turn",
                              "kankan handoff --turn", "kankan make-task --turn", "kankan yield", "Review outcome:",
                              "git merge --no-ff", "kankan wait --json", "kankan ask"],
    "kankan-review": ["kankan-partners", "git diff", "kankan changes --file", "kankan done"],
    "kankan-integration": ["kankan-partners", "kankan sync", "kankan verify --tested", "kankan integrate --tested", "kankan tests-failed --file",
                           "kankan block", "kankan done", "main_moved"],
    "kankan-teamreview": ["kankan teamreview --file", "kankan note", "Team review outcome:", "kankan ask", "timeout"],
    "kankan-partners": ["kankan partner list", "kankan partner start --type", "--brief", "kankan partner wait",
                        "kankan partner stop --all", "Partner outcome:", "no partner available",
                        "no subtask delegated", "taken over:", "test runs:", "git diff", "usage_limit", "attention"],
}


@pytest.mark.parametrize("skill", SKILLS)
def test_each_draft_names_the_commands_of_its_phase(skill):
    text = skill_text(skill)
    for needle in COMMANDS[skill]:
        assert needle in text, f"{skill}: {needle}"
    assert "kankan v2" not in text  # the texts are written for the command after the swap


def test_review_and_integration_skills_keep_to_their_rules():
    review = skill_text("kankan-review")
    assert re.search(r"[Cc]hange nothing", review) and "team review" in review
    integration = skill_text("kankan-integration")
    assert "never `ask`" in integration.lower() or "never ask" in integration.lower()
