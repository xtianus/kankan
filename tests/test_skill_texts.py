"""Check the shipped instructions against the agent CLI and workflow protocol."""

import inspect
import re
from pathlib import Path
from textwrap import dedent

import pytest

from kankan.errors import Status
from kankan import activation, agentcmds, cli, suitewarden
from tests.test_skill_files import ROOT, SKILLS, skill_text


def test_every_command_named_in_skills_exists_with_options():
    named = set()
    parser = cli.build_parser()
    subcommands = next(action.choices for action in parser._actions if action.dest == "command")
    for skill in SKILLS:
        for command, arguments in re.findall(r"`kankan ([a-z-]+)([^`\n]*)`", skill_text(skill)):
            named.add(command)
            assert command in subcommands and command in cli.COMMANDS, (skill, command)
            target = subcommands[command]
            actions = next((action.choices for action in target._actions if action.dest == "action"), None)
            if actions is not None:  # a command with actions (`card add`): the options are the action's
                words = arguments.split()
                assert words and words[0] in actions, (skill, command, arguments)
                target = actions[words[0]]
            options = {option for action in target._actions for option in action.option_strings}
            assert set(re.findall(r"--[a-z][a-z-]*", arguments)) <= options, (skill, command, arguments)
    # the agent commands, and `card add`, `card read` and `card edit`, which any agent runs on a user's request (card
    # creation F§1, card reading and editing F§1)
    assert named == agentcmds.NAMES | {"card"}
    assert parser.parse_args(["teamreview", "--file", "prompt.md", "--json"]).file == Path("prompt.md")
    assert parser.parse_args(["teamreview", "--json"]).file is None


def test_workflow_skill_covers_every_status():
    statuses = skill_text("kankan-workflow").split("## Statuses\n", 1)[1]
    actual = {name: int(code) for code, name, action in re.findall(r"^\| (\d+) \| `([^`]+)` \| (.+) \|$",
                                                                 statuses, re.MULTILINE) if action.strip()}
    assert actual == {status.value: status.exit_code for status in Status}


def test_each_phase_prompt_names_its_skill():
    expected = {"analysis": "kankan-analysis", "impl": "kankan-implementation",
                "review": "kankan-review", "integration": "kankan-integration"}
    for phase, skill in expected.items():
        assert f"({skill} skill)" in activation.task_prompt(phase)


def test_implementation_skill_requires_a_file_bullet_per_change():
    text = skill_text("kankan-implementation")
    assert "post the final comment with `kankan note`" in text
    assert "one Markdown bullet per file created or modified, each a repository-relative path" in text


def test_merge_requests_delegate_before_the_lead_resolves_or_commits():
    """Strong-weak T§12: in a merge request, delegation comes right after `git merge`, before any resolution or
    commit."""
    text = skill_text("kankan-implementation")
    merge = text.index("## Merge requests")
    delegate = text.index("Right after `git merge`, when conflicts or edits remain and `workflow.partners` is true")
    assert merge < delegate < text.index("Resolve any conflicts", merge) < text.index("Once the merge or the empty")


def test_partner_skill_continues_a_session_for_corrections():
    """partner-continue T§7: correction steering resumes the partner's session, keeps the one-retry budget and counts
    every continuation as an attempt."""
    text = skill_text("kankan-partners")
    assert "`can_continue`" in text and "`continue_reason`" in text
    assert "run `kankan partner continue --id <n> --brief <file> --json` instead of starting a new attempt" in text
    assert "only what to correct, add or check again" in text
    assert "without repeating the original context" in text
    assert "discarded or edited any partner changes" in text
    assert "continue the latest attempt of that chain, never an earlier one" in text
    assert "If the one retry, continuation or fresh, fails too, take the subtask over" in text
    assert "does not consume the one-retry budget" in text
    assert "If it cannot start because the session was not kept or the partner type is unavailable" in text
    assert "or if it ends with `resume_refused`" in text
    assert "Start a fresh attempt directly when the subtask is different, and never otherwise" in text
    assert "Every continuation counts as an attempt" in text
    assert "`resume_refused` continuation counts in `<f> failed`" in text


def test_skills_read_the_task_again_for_merges_that_change_no_file():
    """Workflow T§10.2: the test policy follows the committed diff, so the implementer reads the task after committing
    (also after a merge request's merge), and the protocol names `no_changes`."""
    text = skill_text("kankan-implementation")
    assert "Commit, then run `kankan task --json` again before team review and tests" in text
    assert "Once the merge or the empty commit is committed, run `kankan task --json` again" in text
    assert "Commit any further changes and, when you did, run `kankan task --json` again" in text
    workflow = skill_text("kankan-workflow")
    assert "`no_changes`" in workflow and "merges that change no file" in workflow


def test_implementation_skill_judges_last_review_when_reopened():
    text = skill_text("kankan-implementation")
    assert "If the user moves the card back to `Implementation`, judge that report like any other" in text


def test_reviewer_skill_requires_following_the_users_block_answer():
    text = skill_text("kankan-review")
    assert "answers_block" in text
    assert "do not report it again" in text
    assert "never `block`, `fail` or `ask` again for it" in skill_text("kankan-workflow")


def test_reviewer_skill_limits_testing():
    text = skill_text("kankan-review")
    assert "Run only the tests `workflow.tests` allows" in text
    assert "Run the full suite only if a card instruction asks for it" in text


def test_reviewer_skill_reports_every_problem():
    text = skill_text("kankan-review")
    assert "The review covers the whole change." in text
    assert ("List every problem you find in the change, minor ones included, in this report: "
            "never stop after a few objections to leave the others for a later review.") in text
    assert "Number the objections from most severe to least severe" in text
    assert "do not report it again" in text


def test_reviewer_skill_opens_each_objection_with_a_summary():
    text = skill_text("kankan-review")
    step = text.split("\n5. ", 1)[1].split("\n6. ", 1)[0]
    before, template, after = step.split("```", 2)
    assert "Write the report in English." in before
    assert "Write the summary in plain English" in after
    lines = dedent(template.split("\n", 1)[1]).rstrip().splitlines()
    assert re.match(r"^\d+\. \S", lines[0])
    assert lines[1] == "> **Summary**"
    for line, label in zip(lines[2:6], ("When it happens", "Likelihood", "Effects", "Fix effort")):
        assert line.startswith(f"> - {label}:")
    assert lines[6] == ""
    assert len(lines) > 7 and lines[7] and not lines[7].startswith(">")
    guidance = before + after
    for label, values in (("Likelihood:", ("very unlikely", "unlikely", "possible", "likely", "certain")),
                          ("Effects:", ("minor", "moderate", "serious", "critical")),
                          ("Fix effort:", ("trivial", "small", "medium", "large"))):
        line = next(line for line in guidance.splitlines() if f"- `{label}`" in line)
        assert tuple(re.findall(r"`([^`]+)`", line)[1:1 + len(values)]) == values


def test_reviewer_skill_repeats_complete_passes():
    """Thorough-review F§6 test 6: the passes, their limits, the aim and the single report."""
    text = skill_text("kankan-review")
    step = text.split("\n2. ", 1)[1].split("\n3. ", 1)[0]
    for sentence in (
            "Finding some problems is the start of the review, not its end. Work in complete passes. For every "
            "review, make a new private directory outside the worktree, for example with `mktemp -d`, to hold the "
            "working file and the `pass-<n>.diff` files:",
            "A pass is a new reading of the whole change.",
            "Start every pass by saving the whole diff to a new file `pass-<n>.diff` in that directory and "
            "reading it to the end, then print the changed code of every changed file, with the surrounding code needed "
            "to judge it, even when you remember it.",
            "Output or memory from an earlier pass never counts, and probes are in addition to this reading, never "
            "instead of it.",
            "A pass that covers only selected files is not a pass.",
            "At the end of every pass, before you start the next one or post the `Review passes` note, write a line "
            "in the working file for every changed function and every other changed file: what you checked in this "
            "pass, and the problem found or `none`.",
            "Never write the lines of two passes together.",
            "A pass without these lines does not count.",
            "A problem is new in a pass when this review has not listed it yet, even when an earlier report raised it.",
            "Repeat until a complete pass finds no new problem. Make at least 2 passes, even if the first finds "
            "nothing, and at most 6. Do not report your findings before the last pass.",
            "A review resumed after a suspension or a reassignment starts again from pass 1 with a new private "
            "directory and working file.",
            "Aim for at least 10 different problems. This is a target to keep you looking, not a quota: fewer, or "
            "none, is a good result when the passes find no more. Never report a doubtful or invented problem to "
            "reach it."):
        assert sentence in step, sentence
    bullets = [line.strip() for line in step.splitlines()]
    positions = [next((number for number, line in enumerate(bullets) if line.startswith(f"- In {name},")), None)
                 for name in ("pass 1", "pass 2", "every later pass")]
    assert None not in positions and positions == sorted(positions), positions


def test_reviewer_skill_follows_related_problems_and_earlier_answers():
    """Thorough-review F§6 test 7: related problems, fixes, earlier reports and unfixed objections."""
    text = skill_text("kankan-review")
    reading = text.split("\n1. ", 1)[1].split("\n2. ", 1)[0]
    assert "`Review outcome:` comments" in reading
    assert "which you review as new code." in reading
    assert "When a command's output is cut, read the missing part." in reading
    step = text.split("\n2. ", 1)[1].split("\n3. ", 1)[0]
    for sentence in (
            "When you find a problem, look for the same kind of mistake elsewhere in the change and for other "
            "circumstances in which the same code goes wrong. Report them now, and make the requested change cover "
            "them all.",
            "Name the report that raised it.",
            "Raise again a problem that should have been fixed and is still present, or that has no answer.",
            "When only settled or skipped problems remain, you have found no problems."):
        assert sentence in step, sentence
    earlier = step.split("Problems from earlier reports follow", 1)[1]
    bullets = [line.strip() for line in earlier.splitlines() if line.strip().startswith("- ")]
    assert len(bullets) >= 2
    for bullet, sentences in zip(bullets, (
            ("Do not raise again a problem that it answers with a reason (not valid, or correct but left unfixed), "
             "unless a board member asked in `comments` after that answer to fix it (quote the request), or the "
             "reason is wrong or no longer holds because the code has changed (say why).",
             "Contest an answer only once if it is wrong or no longer holds.",
             "After the implementer answers that contest, the problem is settled unless a board member writes a new "
             "request or the code changes so that the answer no longer holds.",
             "This once-only limit does not settle a requested problem that the implementer judges correct but "
             "leaves unfixed; the next bullet governs it."),
            ("A board member's request reopens only answers given before that request.",
             "Once the implementer refuses the requested problem with a reason, the old request no longer reopens it.",
             "A requested problem that the implementer judges correct but leaves unfixed should have been fixed: "
             "raise it again while it is still present."))):
        for sentence in sentences:
            assert sentence in bullet, sentence
    assert "You may raise a problem from an earlier report if it is still present" not in text
    assert "Without a board member's request, do this only once per problem" not in text
    implementation = skill_text("kankan-implementation")
    outcome = implementation.split("\n## Outcome comments\n", 1)[1].split("\n## ", 1)[0]
    for words in ("`Not valid:`", "`Correct, left unfixed:`", "`- <n>. <title>: <reason>`"):
        assert words in outcome, words
    assert outcome.index("`Not valid:`") < outcome.index("`Correct, left unfixed:`")
    assert outcome.index("`Correct, left unfixed:`") < outcome.index("`Skipped (reviewers: do not raise these again):")
    for sentence in (
            "The same holds for an objection of an earlier report that was answered as invalid or left unfixed",
            "if it is correct and still unfixed, fix it, also when no report is left to judge",
            "never leave it unfixed because the fix costs too much",
            "The request does not make a wrong or unsound objection valid.",
            "For a skipped objection of an earlier report that a board member asked to fix, judge it, also when no "
            "report is left to judge",
            "If it is correct and still unfixed, fix it; if it is wrong or unsound, refuse it as Outcome comments "
            "says.",
            "When a board member asked for the fix of a review objection and you judge the objection wrong or "
            "unsound, post a note with `kankan note --json` beginning with `Review outcome: requested fixes` before "
            "you hand the card on.",
            "Name each refused objection's report, number, title and reason, one line each: "
            "`- review_<n>.md <m>. <title>: <reason>`.",
            "When the refused objection is also in a report you judge, list it in that report's outcome too. Post "
            "that outcome first, then the requested-fix outcome. In the requested-fix outcome, name the report and "
            "number the board member's request names; when it names none, use the report and number you judged.",
            "Once a fix or a refusal has answered a board member's request, do not judge that request again merely "
            "because it is still in `comments`, unless the request or the code it names has changed; judge a later "
            "review objection that contests the answer as part of its report."):
        assert sentence in implementation, sentence
    assert "Also fix a skipped objection of an earlier report" not in implementation


def test_reviewer_skill_reports_its_passes():
    """Thorough-review F§6 test 8: the three forms of the note, posted before the card leaves `Review`."""
    text = skill_text("kankan-review")
    step = text.split("\n4. ", 1)[1].split("\n5. ", 1)[0]
    assert step.startswith("After the last pass, whether or not you found problems, post the number of new "
                           "problems of each pass with `kankan note --json`")
    for form in ("`Review passes: 3 (4, 2, 0 new objections)`",
                 "`Review passes: 2 (0, 0 new objections)` when you found none",
                 "`Review passes: 6, limit reached (5, 3, 2, 2, 1, 1 new objections)` when pass 6 still found some"):
        assert form in step, form
    assert "Count only passes you really made." in step
    note = text.index("`kankan note --json`, in one of these forms")
    assert note < text.index("`kankan done --json`", note)
    assert note < text.index("`kankan changes --file <path> --json`", note)
    assert step.index("Count only passes you really made.") < step.index("`kankan done --json`")


def test_user_manual_describes_thorough_review_reports():
    text = (Path(__file__).resolve().parents[1] / "docs/user-manual.md").read_text(encoding="utf-8")
    paragraph = next(part for part in text.split("\n\n") if "Review overflow" in part)
    assert "reports every problem it finds in the change in one report, minor ones included" in paragraph
    for item in ("when it happens", "likelihood", "effects", "fix effort"):
        assert item in paragraph


def test_user_manual_describes_repeated_review_passes():
    """Thorough-review F§6 test 10: the passes, their note and the answered problems."""
    text = (Path(__file__).resolve().parents[1] / "docs/user-manual.md").read_text(encoding="utf-8")
    paragraph = next(part for part in text.split("\n\n") if "Review overflow" in part)
    for words in ("until a complete pass finds nothing new", "2 to 6 passes",
                  "Review passes: 3 (4, 2, 0 new objections)", "answered with a reason", "only once",
                  "fixes a problem it judges correct rather than leaving it out because of cost",
                  "A request reopens only answers given before it",
                  "an answer given after the request can be contested at most once",
                  "When the implementer refuses a requested fix, a comment on the card gives the reason",
                  "a requested problem judged correct but left unfixed is raised again while it is still present"):
        assert words in paragraph, words


def test_teamreview_outcome_format():
    implementation = skill_text("kankan-implementation")
    assert "`Review outcome: review_<n>.md by <type>: <total> objections, <invalid> not valid, <skipped> skipped`" in implementation
    assert "`reviews[].type`" in implementation and "`unknown`" in implementation
    team = skill_text("kankan-teamreview")
    assert "`Team review outcome:`" in team
    assert "`<type>: <total> objections, <invalid> not valid`" in team
    assert "`<type>: no answer`" in team
    assert team.index("Team review outcome:") < team.index("findings applied, rejected")
    assert "If `skipped` contains a reason, post it and any `notes` with `kankan note --json`" in team


def test_teamreview_skill_describes_the_implementation_loop():
    """Teamreview-loop F§3–§6: the commands, the comment formats, the ends and what counts as new and valid."""
    team = skill_text("kankan-teamreview")
    analysis, loop = team.split("## Team review in implementation", 1)
    assert "In analysis there is one round per document" in analysis
    assert "`<type>: <total> objections, <invalid> not valid`" in analysis and "--round" not in analysis
    for words in ("`kankan teamreview --file <prompt> --json`",
                  "`kankan teamreview --round <n> --check <conversation>=<file> … --json`",
                  "`kankan teamreview --round <n> --json`",
                  "`kankan teamreview --file <prompt> --fixes <fixes prompt> --json`",
                  "`workflow.teamreview_rounds`", "`not_continued`", "never mentions earlier reviews",
                  "A finding is **new and valid** when you judge it right for the first time in that round",
                  "a refusal that the teammate contests successfully", "Your rating of the effects decides",
                  "brings no new valid finding above minor", "in any case after round 3",
                  "Team review outcome: 2 rounds, no new valid objection above minor in round 2",
                  "(check): 1 objections, 1 not valid, 0 above minor", "(new look): 2 objections",
                  "`3 rounds, limit reached`", "`1 round, card back from review`",
                  "`1 round, card back from a test failure`", "`<n> rounds, stopped: <reason>`",
                  "`Team review outcome: 0 rounds, stopped: <reason>`", "ended with an error",
                  "the commands of earlier calls no longer run",
                  "`stopped: the new look gave no answer`", "`not continued`", "no teammate checked them",
                  "`Team review outcome: no round, nothing changed on the branch`"):
        assert words in loop, words
    implementation = skill_text("kankan-implementation")
    assert "`workflow.teamreview_rounds`" in implementation
    assert "No partner attempt is active when a round starts" in implementation
    assert "`teamreview_rounds`" in skill_text("kankan-workflow")


def test_teamreview_skill_asks_the_teammates_selected_on_the_board():
    """own-harness T§3: every selected teammate, the caller's own harness included."""
    team = skill_text("kankan-teamreview")
    assert "the second opinions of the teammates selected on the board" in team
    assert "You ask the teammates selected on the board to review" in team
    assert "A teammate can run on your own harness and model: ask it like the others." in team
    assert "other harnesses" not in team
    loader = (ROOT / "kankan-teamreview" / "LOADER.md").read_text(encoding="utf-8")
    assert "teammates selected on the board" in loader and "other harnesses" not in loader


def test_implementation_skill_skips_low_value_objections_before_judging():
    """Review-skip F§8 test 4: compare with the rules before judging, and report what was skipped."""
    text = skill_text("kankan-implementation")
    assert "first compare every numbered objection with the rules in `workflow.skip_objections`" in text
    assert text.index("first compare every numbered objection") < text.index("Then judge the other objections")
    assert "Skip an objection that meets a rule: neither judge it nor fix it, and never change its ratings." in text
    assert "a board member (`role` `user`) asked in `comments` to fix" in text
    assert "For a skipped objection of an earlier report that a board member asked to fix, judge it" in text
    assert "also when no report is left to judge" in text
    assert "In any case, with or without a report to judge, look in `comments` for requests to fix skipped" in text
    assert "on task cards and merge requests alike" in text
    assert ("When you fixed objections on request, precede the file list with one line for each, with its number "
            "and report, as step 8 says.") in text
    assert "`- <n>. <title>: likelihood <rating>, effects <rating>, fix effort <rating>; rule <rule>`" in text
    assert "`0 skipped`" in text and "`Skipped (reviewers: do not raise these again):`" in text
    assert "A skipped objection counts in the total and never as invalid." in text
    assert "`skip_objections`" in skill_text("kankan-workflow")


def test_reviewer_skill_does_not_raise_skipped_problems_again():
    """Review-skip F§8 test 5: the rule and its two exceptions."""
    text = skill_text("kankan-review")
    assert ("Never raise again a problem that a `Review outcome:` comment lists as skipped, not even in other words "
            "or with other ratings") in text
    step = text.split("\n2. ", 1)[1].split("\n3. ", 1)[0]
    for sentence in (
            "There are two exceptions: a board member asked in `comments` to fix it and the implementer has not "
            "answered that request yet (quote the request in the objection), or changes made after the skip made it "
            "more likely or its effects worse (say what changed).",
            "When the implementer answers the request, follow the rules for earlier reports below instead of the "
            "skip."):
        assert sentence in step, sentence


def test_user_manual_describes_skipped_objections():
    """Review-skip F§8 test 7: the behaviour, the request for a fix and the syntax of the setting."""
    text = (Path(__file__).resolve().parents[1] / "docs/user-manual.md").read_text(encoding="utf-8")
    assert "leaves out the review objections" in text and "fix objection 4 of review_2.md" in text
    assert "an objection answered as not valid or as correct but left unfixed" in text
    assert "changing the rules later does not reopen it" in text
    syntax = text.split("**Skip rules (`skip_objections_when`).**", 1)[1]
    for words in ("`very unlikely`, `unlikely`, `possible`, `likely`, `certain`",
                  "`minor`, `moderate`, `serious`, `critical`", "`trivial`, `small`, `medium`, `large`",
                  "joined by `and`", "separated by `;`", "effects = minor and fix effort >= medium"):
        assert words in syntax, words


def test_workflow_skill_keeps_the_turn_while_processes_run():
    """Background work F§5 test 12: the rules of F§2 are in the general skill, before Suspension."""
    text = skill_text("kankan-workflow")
    section = text.split("## Processes you start\n", 1)[1].split("\n## ", 1)[0]
    assert text.index("## Processes you start") < text.index("## Suspension")
    assert "keep your turn" in section and "Never end your turn to wait for it" in section
    assert "do not rely on your harness to wake you" in section
    assert "Run commands in the foreground" in section and "repeated bounded waits" in section
    assert 'echo "exit $?"' in section and "tail --pid=<pid>" in section
    assert "Between two waits, run `kankan task --json`" in section
    assert "other than `task`, `note`, `teamreview`, `partner` and `card`" in section
    suspension = text.split("## Suspension\n", 1)[1].split("\n## ", 1)[0]
    assert "Stop the processes you started instead of waiting for them" in suspension
    assert "say so with `kankan note` before `kankan yield`" in suspension


def test_workflow_skill_reads_and_edits_a_card_on_request_only():
    """Card reading and editing T§5: the explicit-request rule, reading first, quoting, and what follows a failure."""
    text = skill_text("kankan-workflow")
    section = text.split("## Reading and editing a card's description\n", 1)[1].split("\n## ", 1)[0]
    assert text.index("## Adding cards to the board") < text.index("## Reading and editing a card's description")
    assert "explicitly asks" in section and "never edit a card because they ask for it" in section
    assert section.index("kankan card read <card> --json") < section.index("kankan card edit <card>")
    assert "Always read the current description just before editing it" in section
    assert 'kankan card edit --json -- <card> "$(cat <file>)"' in section
    assert "Never change the card in another way" in section
    assert "asks for a reconciliation, leave it to the user" in section
    assert "repeating the edit is safe, repeat it once" in section
    assert "report it without repeating" in section
    assert "never a reason to `fail` or `block`" in section
    assert "`config_error` and `internal_error` keep the general rule" in section


def test_phase_skills_say_how_to_continue_a_reassigned_card():
    """limit-reassign T§5: the workflow skill explains the reassignment comment and WIP commit; each phase skill says
    what to continue."""
    workflow = skill_text("kankan-workflow")
    assert "## A card reassigned from a stalled agent" in workflow and "WIP: reassign <short>" in workflow
    for skill in ("kankan-analysis", "kankan-implementation", "kankan-review", "kankan-integration"):
        assert "reassigned from a stalled agent" in skill_text(skill), skill
    assert "answered afresh" in skill_text("kankan-implementation")


@pytest.mark.parametrize("skill,steps", [("kankan-analysis", ("approve_functional", "approve_technical", "approve_plan")),
                                         ("kankan-implementation", ("approve_revised_plan",))])
def test_approval_steps_name_the_three_endings_of_a_reply(skill, steps):
    """Approval-wait F§1, T§1: at an approval step every reply ends with `ask`, a new hand-over of the same path, or
    a note followed by `wait`; never with a question in a note, never without a signal."""
    text = skill_text(skill)
    for step in steps:
        assert f"`{step}`" in text
    assert "kankan ask \"<question>\" --json` (never a question in a note)" in text
    assert "`kankan note \"<explanation>\" --json` then `kankan wait --json`" in text
    assert "never end your turn otherwise" in text
    assert "Otherwise wait." not in text


def test_skills_say_a_resume_prompt_is_never_an_answer():
    """Resume-prompt T§5: the workflow skill names the rule; the approval-step sentences no longer read a resume as a
    reason to wait again."""
    workflow = skill_text("kankan-workflow")
    assert "A prompt that is only `resume`" in workflow and "It is never an answer" in workflow
    assert "end the turn with one line saying you still wait, and run no command" in workflow
    for skill in ("kankan-analysis", "kankan-implementation"):
        text = skill_text(skill)
        assert "Resumed at" not in text, skill
        assert "(a new conversation or the task prompt, not a resume prompt), run `kankan wait --json`" in text, skill


def test_partner_skill_judges_load_on_evidence():
    """partner-tests F§4.2, F§7.14-15: load is judged from the error kind, never from an isolated pass."""
    section = skill_text("kankan-partners").split("## Test runs\n", 1)[1].split("\n## ", 1)[0].strip()
    report, outcome = section.split("\n\n")[:2]
    assert "each failing test with its error and likely cause" in report
    assert "whether the error is about time or about unexpected state, or that the output does not tell" in report
    assert "quoting the values that show it" in report
    assert "A failing test whose isolated rerun passed still makes the run fail." in outcome
    assert "If you judge from the report that a failure comes from load" not in outcome
    for sentence in (
        "A pass in isolation alone is not evidence of load: a test that depends on what ran before it also passes alone.",
        "Judge load only when the error is about time: an expired wait or timeout, a passed deadline, or an event that had not happened yet when the test checked.",
        "When every failing test has such an error, you may give the same run on the same state to a partner once more as a new run, whose verdict replaces the older one.",
        "A run is repeated for load only once.",
        "An error showing unexpected state (an extra or missing process, file, record or value that waiting would not change) is not load, and the run is not repeated just to see whether it fails again.",
        "When the output does not show whether waiting would have changed what the test found, the error does not tell.",
        "A test that fails in the same way in the repeated run is not load, whatever its error says.",
        "For a failure that is not load, or whose error does not tell, the implementer finds the cause before the next full run; when the report is not enough, it asks a partner for a run that records what earlier tests leave behind (processes, files, environment), on the smallest group of tests that reproduces the failure, or on the full suite when no smaller group does.",
        "A reviewer or integrator reports the failure as usual and includes the evidence from the partner's report.",
    ):
        assert sentence in outcome


def test_partner_test_runs_and_outcome_order():
    partners = skill_text("kankan-partners")
    assert "## Test runs" in partners and "## In review and integration" in partners
    assert "test runs: <p> by partners, <s> taken over" in partners
    assert "After the last test run and before the command giving the card on" in partners
    assert "A report of failing tests is a result" in partners
    implementation = skill_text("kankan-implementation")
    assert "post the `Partner outcome:` note after the last run" in implementation
    assert "short plain-merge note" in implementation
    integration = skill_text("kankan-integration")
    assert "counts the runs of every path of the task together" in integration
    assert "Partner outcome (replaces the earlier note):" in integration
    assert "--untracked-files=all" in partners
    assert "git rev-parse HEAD" in partners and "git diff --cached" in partners  # review 2: commit and index too
    assert "git ls-files --stage -z" in partners and "literal,exclude" in partners and "joined by `&&`" in partners  # review 3: literal paths, symlinks, failures
    assert "the report's commit is the one recorded" in partners


def test_user_manual_says_card_choices_are_temporary():
    """harness-enable F§5.1, F§11 test 16: what resets the choices of a setting card, what does not, and how to keep
    them."""
    manual = (Path(__file__).resolve().parents[1] / "docs/user-manual.md").read_text(encoding="utf-8")
    section = manual[manual.index("### 4.2"):]
    section = section[:section.index("\n### ", 1)]
    for text in ("**Choices on the cards are temporary.**", "does not write it back into the saved `kankan up` configuration",
                 "`kankan up claude-opus55-medium` (a shared list)", "`kankan up review=claude-opus55-high`",
                 "`kankan up teamreview=`", "A harness that stops offering the type", "`kankan destroy`",
                 "These do not reset them: `kankan up` without arguments, `kankan stop` followed by `kankan start`",
                 "To make the choices of a card permanent"):
        assert text in section, text


SUITE_SECTION = "### Full test runs with the suite warden\n"
SUITE_WORDS = ("kankan suite ", "suite warden", "waiting: true", "test_ticket", "<w>")


def _suite_section() -> str:
    text = skill_text("kankan-workflow")
    return SUITE_SECTION + text.split(SUITE_SECTION, 1)[1].split("\n## ", 1)[0]


def test_suite_warden_passages_name_their_condition():
    """Suite warden T§12: the same skills serve a project with the suite warden off."""
    section = _suite_section()
    assert section.split("\n\n")[1].startswith("This section holds only when `workflow.suite_warden` is true.")
    for skill in SKILLS:
        text = skill_text(skill).replace(section, "")
        for line in text.splitlines():
            if any(word in line for word in SUITE_WORDS):
                assert "workflow.suite_warden" in line, (skill, line)


def test_suite_warden_procedure_is_said_once_and_referred_to():
    section = _suite_section()
    for command in ("`kankan suite submit --json`", "`kankan suite submit --json -- <command>`",
                    "`kankan suite wait --timeout <seconds> --json`", "`kankan suite status --json`",
                    "`kankan suite cancel --json`"):
        assert command in section, command
    for words in ("never `kankan suite submit` again", "Leave the worktree unchanged", "`reused: true`",
                  "Never run the full suite yourself", "in integration, report with `kankan fail`",
                  "Otherwise ask the user with `kankan ask`"):
        assert words in section, words
    for skill in ("kankan-implementation", "kankan-review", "kankan-integration", "kankan-partners"):
        text = skill_text(skill)
        assert "Full test runs with the suite warden in `kankan-workflow`" in text, skill
        assert "`kankan suite wait --timeout" not in text, skill


def test_suite_warden_fields_named_by_the_skills_exist():
    task_source = inspect.getsource(agentcmds.task_data)
    assert '"test_ticket": test_ticket' in task_source and 'workflow["suite_warden"]' in task_source
    answers = inspect.getsource(suitewarden)
    for field in ("reused", "waiting", "suggested_timeout_seconds", "log", "warnings"):
        assert f'"{field}"' in answers, field
    workflow = skill_text("kankan-workflow")
    assert "`suite_warden`" in workflow and "| `test_ticket` |" in workflow


def test_suite_warden_integration_partners_and_teamreview():
    integration = skill_text("kankan-integration")
    assert "on `waiting: true`, end your turn" in integration
    assert "run the same `kankan verify` command again" in integration
    assert ("Three obstacles are a `kankan fail` instead: a broken phase check (see Phase check), a test command that "
            "cannot run (step 3) and, when `workflow.suite_warden` is true, a test run the user stopped (step 3).") in integration
    partners = skill_text("kankan-partners")
    assert "`test runs: <p> by partners, <w> by the suite warden, <s> taken over`" in partners
    assert "Such a run needs no snapshot." in partners
    assert "applies to a new `kankan suite submit` of the same state" in partners
    assert ("Otherwise it is `focused` when `workflow.suite_warden` is true and `workflow.tests` is `full` "
            "(teammates then never run the full suite)") in skill_text("kankan-teamreview")
    assert "a full test run's ticket is not such a process" in skill_text("kankan-workflow")


def test_skills_exclude_focused_runs_except_to_repair_a_failed_run():
    """Skip-focused-tests F§4 test 2: a card that skips focused tests makes no focused runs, except to repair a failed
    full run or verification, to judge load after a full run, or when a card instruction asks for more."""
    workflow = skill_text("kankan-workflow")
    assert "`skip_focused_tests` (whether the card skips focused tests, see Tests)" in workflow
    assert '"skip_focused_tests": options[' in inspect.getsource(agentcmds.task_data)
    tests = workflow.split("\n## Tests\n", 1)[1].split("\n### ", 1)[0]
    for words in (
            "The full policy gives reviewers `focused`, or `none` when `workflow.skip_focused_tests` is true",
            "When `workflow.skip_focused_tests` is true, make no focused runs, neither yourself nor through partners "
            "or teammates",
            "To repair a failed full run or a failed `kankan verify`, while `workflow.tests` is `full`, the implementer "
            "runs the failing tests and those needed to find the cause and check the fix, without the rest of the suite.",
            "When the card skips the full suite too, `workflow.tests` is `none` and the repair runs no tests.",
            "After a full run, a failing test can be run again on its own to judge load, in any phase, also by a "
            "partner.",
            "A card instruction that asks for more tests prevails.",
            "Full runs are unchanged"):
        assert words in tests, words
    assert ("the tests to run: no focused runs when `workflow.skip_focused_tests` is true, except to repair a failed full "
            "run or `kankan verify` while `workflow.tests` is `full`, to run a failing test of a full run again on its "
            "own to judge load, or when a card instruction asks for them (a full run that Test runs gives to a "
            "partner is unchanged);") in skill_text("kankan-partners")


def test_team_review_teammates_run_no_tests_when_the_card_skips_focused_tests():
    """Skip-focused-tests F§4 test 12: `skip_focused_tests` decides before the suite warden does, so the teammates run
    no tests with it on or off; the implementer gives them the policy of that step, not `workflow.tests` itself."""
    team = skill_text("kankan-teamreview")
    assert ("The teammates' test policy is `none` when `workflow.skip_focused_tests` is true. Otherwise it is "
            "`focused` when `workflow.suite_warden` is true and `workflow.tests` is `full` (teammates then never run "
            "the full suite), and `workflow.tests` in the other cases.") in team
    implementation = skill_text("kankan-implementation")
    assert ("Give teammates the test policy that step 1 of `kankan-teamreview` derives from the refreshed "
            "task.") in implementation
    assert "Give teammates the refreshed `workflow.tests`" not in implementation


def test_phase_check_section_says_the_time_limit_and_the_broken_check():
    """Phase check T§6: the commands that run the check need a longer limit, and only a broken check is a failure."""
    section = skill_text("kankan-workflow").split("## Phase check\n", 1)[1].split("\n## ", 1)[0]
    assert "`done`, `sync` and `integrate`" in section
    assert "for up to 2 minutes" in section and "at least 3 minutes" in section
    assert "A refusal is a `needs_action`" in section
    assert "`kankan fail` is for a check that is itself broken" in section
    assert "in integration too" in section


def test_each_phase_skill_answers_a_refused_phase_check():
    """Phase check T§6: every phase skill says what its agent does with a refusal."""
    for skill in ("kankan-analysis", "kankan-implementation", "kankan-review", "kankan-integration"):
        assert "Phase check in `kankan-workflow`" in skill_text(skill), skill
    assert "correct, commit and hand over again" in skill_text("kankan-analysis")
    assert "answer with a new commit and the same `done`" in skill_text("kankan-implementation")


def test_a_commit_only_for_the_phase_check_leaves_a_merge_plain():
    text = skill_text("kankan-implementation")
    assert "without additional edits other than a commit made only to satisfy the phase check, is plain" in text
    assert "made additional edits other than such a commit, follow `kankan-teamreview`" in text
    assert "declare the merge again in the same way" in text
    assert "needs no new team review or test run" in text


def test_review_turns_a_refused_done_into_a_highly_rated_objection():
    """Phase check T§6: a low rating would let the implementer skip the only correction that lets the card go on."""
    text = skill_text("kankan-review")
    assert "change nothing on the branch: the refusal is an objection" in text
    assert "rated `Likelihood: certain` and `Effects: serious`" in text


def test_integration_synchronizes_again_and_returns_implementation_work():
    text = skill_text("kankan-integration")
    assert "commit, and run `kankan sync --json` again" in text
    for words in ("prepare the worktree for the project's tests as its instructions say", "If it reports `cannot_run: true`",
                  "prepare the worktree without changing tracked files and run the same `kankan verify` command again"):
        assert words in text, words
    section = text.split("## Phase check\n", 1)[1].split("\n## ", 1)[0]
    for words in ("in a new commit and start again from step 1", "`kankan tests-failed --file <path> --json`",
                  "`kankan fail \"<reason>\" --json`"):
        assert words in section, words


def test_agent_stops_22_skills_forbid_stopping_or_yielding_early():
    """Agent-stops F§8 test 22: general turn-ending, refusal and reminder rules, and the reviewer rule."""
    workflow = skill_text("kankan-workflow")
    assert workflow.index("## Your phase") < workflow.index("## Finishing your turn") < workflow.index("## Progress and trouble")
    finishing = workflow.split("## Finishing your turn\n", 1)[1].split("\n## ", 1)[0]
    assert "Unfinished work is never a reason to end your turn or to run `kankan yield --json`." in finishing
    for words in ("the command that finishes your phase",
                  "`kankan done` with a file that waits for the user's approval",
                  "`kankan yield --json` for a suspension",
                  "`kankan ask --json`",
                  "`kankan block --json`",
                  "`kankan fail --json`",
                  "`kankan wait --json`",
                  "`workflow.suite_warden` is true, `kankan suite wait --json` or `kankan verify --json` with `waiting: true`",
                  "`kankan answer --json` or `kankan handoff --json` on a question card",
                  "only `resume`, end the turn with one line saying you still wait and run no command",
                  "`no_work`, `ineligible`, `not_owner`, `needs_reconciliation`, `config_error` or `internal_error`",
                  "stay stopped",
                  "`kankan yield --json` is accepted only when the card is suspended",
                  "Otherwise kankan refuses it.",
                  "When kankan writes a reminder in your terminal because your turn ended without a signal",
                  "go on with the task in that turn until it is finished, then signal kankan",
                  "Wait for any process you started",
                  "keep any pending approval in place",
                  "obey a suspension request",
                  "stay stopped if a kankan command told you to stop"):
        assert words in finishing, words
    suite_section = _suite_section()
    assert "while `block`, `fail` and an accepted `yield` cancel it." in suite_section
    assert "while `yield`, `block` and `fail` cancel it." not in suite_section
    suspension = workflow.split("## Suspension\n", 1)[1].split("\n## ", 1)[0]
    assert "Without a suspension, `kankan yield --json` is refused." in suspension

    review = skill_text("kankan-review")
    step = review.split("\n2. ", 1)[1].split("\n3. ", 1)[0]
    rule = ("An incomplete review is never a reason to stop, to run `kankan yield --json` or to ask the user "
            "whether to go on: make the remaining passes in the same turn and finish with `kankan done --json` or "
            "`kankan changes --file <path> --json`.")
    assert rule in step
    assert step.index("Aim for at least 10 different problems.") < step.index(rule)
    assert step.index(rule) < step.index("Problems from earlier reports follow")
