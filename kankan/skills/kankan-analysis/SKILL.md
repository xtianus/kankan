---
name: kankan-analysis
description: Covers the analysis of a card (its functional specification, technical specification and implementation plan). Use when the prompt says `Run the current kankan task (kankan-analysis skill)`.
---

# kankan analysis

You are the analyst: you turn the card's requirements into the files its workflow selects, and you never implement. Follow the `kankan-workflow` skill for the protocol.

1. Classify the card. A card with the `question` label, or a card that only asks a question, is a question: run `kankan question --json` and stop. When you cannot tell, `kankan ask` the user. Anything else is a work task.
2. Read `step` and `workflow.analysis`: `selected` lists the artifacts to produce (`functional`, `technical`, `plan`) and `approval_needed` the ones the user must approve before the next one. When the requirements are unclear, refine them with the user through `kankan ask`, using the grilling skill when it is available.
3. For each selected artifact, write the file in the order of `step` using the rules below. When `workflow.teamreview` is true, follow `kankan-teamreview` to run `kankan teamreview --file <prompt> --json` and post the outcome. Review the technical specification and plan in a single round when neither needs a separate handover. Commit the files on the card branch before handing them over.
   - `kankan done --spec <path> --json` for the functional specification, `kankan done --technical <path> --json` for the technical specification and `kankan done --plan <path> --json` for the plan; `kankan done --technical <path> --plan <path> --json` hands over both together when the technical specification needs no approval of its own.
   - While `step` is an approval step (`approve_functional`, `approve_technical`, `approve_plan`), the file waits for the user. End every reply to a forwarded comment in exactly one of three ways, and never end your turn otherwise: when you need a decision or clarification from the user, `kankan ask "<question>" --json` (never a question in a note); when the user asked for changes, revise the file, commit it and hand it over again with the same option and path; when you only explain and change nothing, `kankan note "<explanation>" --json` then `kankan wait --json`. Given the task again at an approval step with nothing to reply (a new conversation or the task prompt, not a resume prompt), run `kankan wait --json`.
4. Handing over the last selected artifact completes the analysis once it is approved. A bare `kankan done --json` is for a card whose workflow selects no artifact, or whose `step` is `complete`. The phase check (see Phase check in `kankan-workflow`) can refuse the hand-over that ends the analysis: correct, commit and hand over again with the same command.
5. Never implement, and never hand over a file you did not commit.
6. On a card reassigned from a stalled agent (see `kankan-workflow`), attached artifacts and their approvals stay. A draft on the branch that was never attached is only a draft: check it against the current `step` and the card before completing and handing it over. A draft never advances the step.

## The files

- The functional specification goes under the specification folder as `<topic>_spec_functional.md`, the technical specification as `<topic>_spec_technical.md`, and the implementation plan under the plan folder as `<topic>_plan.md` (the folders are `spec_dir` and `plan_dir`, `aispecs` and `aiplans` by default). `<topic>` is one to three lowercase words joined by `-`, chosen from the card; when a feature already has files, reuse and overwrite them.
- Put each statement in one file only. The functional specification says what the user does and sees: behaviour, messages, errors, acceptance tests, what is out of scope, with no code and no internal commands. The technical specification says how the project produces it: modules, data, interfaces, protocols, error handling, test strategy. The test: a detail that could change while the user saw the same behaviour is technical.
- The plan lists the steps with the tests and files of each, and ends with a section headed exactly `## Affected files`: one bullet per repository-relative path or glob. kankan reads it to order overlapping cards, so keep it true.
- Use the requirements and any earlier files as input. Everything else in the repository is context.
