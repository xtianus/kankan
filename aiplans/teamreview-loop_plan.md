# Implementation plan: team review loop before the Review phase

**Specifications:** [functional](../aispecs/teamreview-loop_spec_functional.md), [technical](../aispecs/teamreview-loop_spec_technical.md). Section numbers below refer to them as F§ and T§.

Checked against `75f529a` (kankan 0.3.36), merged into the card branch. Since `45d2019`, where the plan was written, only the phase check was added: it changes `kankan/agentcmds.py`, `kankan/integrate.py`, `kankan/messages.py` and other steps of the skills, not `kankan/teamreview.py`, `kankan/partners.py`, the adapters or the card record, so the steps below hold as they are. The card `WFVa9qO5` (the review repeated inside `Review`) is not implemented. The version of the phase check of this repository refuses a branch that changes the program without a new version: the first commit that changes the program goes to 0.3.37.

The steps are in order; only steps 1 and 2 are independent of each other. They form one commit of the program, with one increment of `kankan/VERSION`; when intermediate commits are needed, each one that changes the program increments it. Write the tests of a step with it, and run only the files it names; the full suite runs once, at the end.

## 1. Adapter templates

- In `kankan/adapters.py`, add `teamreview_keep` and `teamreview_continue` to `Adapter`, validate them as in T§2 and share the placeholder checks with `_check_partner`. In `_merged`, clear the dependent keys that a layer does not give.
- Add the shipped values for Claude Code, Codex and Devin to `kankan/adapters_default.json`. `teamreview` does not change.
- **Files:** `kankan/adapters.py`, `kankan/adapters_default.json`, `tests/test_adapters_v2.py`.
- **Tests:** the Adapters item of T§9.

## 2. The wrapper

- Add `kankan/scripts/teamreview-keep.sh` (T§4). `teamreview-run.sh` stays for analysis. The scripts folder is packaged already; add the new file to the packaging test.
- **Files:** `kankan/scripts/teamreview-keep.sh`, `tests/test_teamreview_loop.py` (new), `tests/test_packaging.py`.
- **Tests:** the Wrapper item of T§9, with a stand-in command and a short `timeout`.

## 3. The loop's record and the command

- In `kankan/cards.py`, add `test_failure_seq` to `Record`; in `kankan/integrate.py`, raise it in `_return_card`.
- Add `kankan/reviewloop.py`: `MAX_ROUNDS`, `returns`, `max_rounds`, the record and its folders, whether a request was answered, a conversation's session, whether it can be continued, and who is asked in each round.
- In `kankan/partners.py`, make the helpers it shares public (`resolve_store`, `extract_codex_thread_id`, `owned_session`, `check_start_owner`, `has_placeholder`) and update their callers. Behaviour does not change.
- In `kankan/teamreview.py`, extend `prepare`, `Teammate` and `TeamReview` as in T§3, in the order of T§5. The calls that behave as today keep their code path.
- In `kankan/cli.py`, add `--round`, `--fixes` and `--check`, and the new fields in the text output. In `kankan/messages.py`, add the help texts, `TEAMREVIEW_LIMIT`, `TEAMREVIEW_CHECK_PREAMBLE` (with the text it shares with `TEAMREVIEW_PREAMBLE`) and the refusals and reasons.
- In `kankan/agentcmds.py`, add `workflow.teamreview_rounds` to `task_data`.
- **Files:** `kankan/cards.py`, `kankan/integrate.py`, `kankan/reviewloop.py`, `kankan/partners.py`, `kankan/teamreview.py`, `kankan/cli.py`, `kankan/messages.py`, `kankan/agentcmds.py`, `tests/test_records.py`, `tests/test_integrate.py`, `tests/test_teamreview_loop.py`, `tests/test_teamreview.py`, `tests/test_task_json.py`, `tests/test_cli_entry.py`, `tests/test_partner_runner.py`.
- **Tests:** the Command, Requests, Sessions (finding the id), Failure and Task data items of T§9. In `tests/test_teamreview.py`, `activate` prepares an implementation card by default. The tests of the combined prompt in the snapshot's Git directory and of the `teamreview-run.sh` command line (wrapper, budget, write failure, cleanup and replacement, skipped round, prompt mode) go to the analysis phase, where that behaviour stays; `tests/test_teamreview_loop.py` covers the same points for implementation. The other tests hold for both and change only where they compare the whole result.

## 4. Deleting the conversations

- Add `reviewloop.delete_sessions`, which first ends the teammates still running, and call it from `partners.delete_task_sessions`; count its conversations in `partners.instances_with_sessions` (T§6). No other cleanup path changes.
- **Files:** `kankan/reviewloop.py`, `kankan/partners.py`, `tests/test_teamreview_loop.py`, `tests/test_partner_ending.py`.
- **Tests:** the deletion part of the Sessions item of T§9, with transcripts written by the test in a temporary store and a stand-in teammate that is still running.

## 5. Skills

- Change `kankan-teamreview`, `kankan-implementation` and `kankan-workflow` as in T§7. Keep the analysis procedure and its comment format word for word where possible: `tests/test_skill_texts.py` checks it.
- **Files:** `kankan/skills/kankan-teamreview/SKILL.md`, `kankan/skills/kankan-implementation/SKILL.md`, `kankan/skills/kankan-workflow/SKILL.md`, `tests/test_skill_texts.py`, `tests/test_skill_files.py`.
- **Tests:** the commands with their options, the three outcome formats (analysis, loop, no round), the ends of the loop, the definition of a new valid finding, and that a new look mentions no earlier review.

## 6. Documentation, version and specification

- Update the manuals, the adapter notes and the knowledge base (T§8), and increment `kankan/VERSION`.
- Remove "(not implemented)" from the two specification titles. Leave `workflowskills_spec_*.md` alone: consolidation happens only when the user asks.
- Add the 12 tests of F§9 to `tests/test_acceptance_index.py`.
- **Files:** `docs/user-manual.md`, `docs/developer-manual.md`, `docs/adapter-notes.md`, `aiknowledge/architecture.md`, `kankan/VERSION`, the two specification files, `tests/test_acceptance_index.py`.

## 7. Final checks

- `.venv/bin/mypy` exits 0.
- The full test suite, as `workflow.tests` and the project's instructions say.
- One short real round 1 and round 2 with each installed harness on a small model. `kankan teamreview` needs a card, so a script fills the shipped templates with `adapters.expand` and runs them through the wrapper in a temporary Git worktree that is recreated between the rounds: the second request remembers the first, reads the changed file again and, for Claude Code and Codex, cannot write; the answers printed by the wrapper are plain text. Delete the conversations it leaves. When a harness cannot be used, say so in the final note.

## Affected files

- `aiknowledge/architecture.md`
- `aiplans/teamreview-loop_plan.md`
- `aispecs/teamreview-loop_spec_functional.md`
- `aispecs/teamreview-loop_spec_technical.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/agentcmds.py`
- `kankan/cards.py`
- `kankan/cli.py`
- `kankan/integrate.py`
- `kankan/messages.py`
- `kankan/partners.py`
- `kankan/reviewloop.py`
- `kankan/scripts/teamreview-keep.sh`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-teamreview/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/teamreview.py`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_cli_entry.py`
- `tests/test_integrate.py`
- `tests/test_packaging.py`
- `tests/test_partner_ending.py`
- `tests/test_partner_runner.py`
- `tests/test_records.py`
- `tests/test_skill_files.py`
- `tests/test_skill_texts.py`
- `tests/test_task_json.py`
- `tests/test_teamreview.py`
- `tests/test_teamreview_loop.py`
