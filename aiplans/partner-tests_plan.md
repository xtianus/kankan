# Tests run and checked by partners — implementation plan

**Specification:** [functional](../aispecs/partner-tests_spec_functional.md) (approved) and [technical](../aispecs/partner-tests_spec_technical.md). References `F§n` and `T§n` point to them.

**Checked against `kankan-agents` f85259c** (merged into the card branch), which includes partner continuation ([partner-continue T](../aispecs/partner-continue_spec_technical.md)): `kankan partner continue`, `messages.PARTNER_RULES` and the one-retry rule of the `kankan-partners` skill.

Work in this order. Each step keeps the test suite green and mypy at exit 0 (`.venv/bin/mypy`). Use 4-space indentation, the standard library only, and the annotation rules of [developer manual §7](../docs/developer-manual.md#7-type-annotations). Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

## 1. The `Workflow` items (T§2)

- `kankan/checklists.py`: add `skip partner in review` and `skip partner in integration` to `WORKFLOW_ITEMS` right after `skip partner in implementation`.
- `kankan/messages.py`: `PARTNERS_SKIP_OPTION = "skip partner in {phase}"`; adapt every user (`agentcmds.partners_enabled`, `partners._enabled`, the skip messages) to format it with `PHASE_NAMES`.
- `kankan.tune/config.properties`: the two commented keys `workflow.skip-partner-in-review` and `workflow.skip-partner-in-integration`, with their comments, after the implementation key.

Tests: `tests/test_checklists.py` (order of the tuple), `tests/test_normalize.py` (the two items added with their defaults, also to a card normalized earlier), `tests/test_tune_settings.py` (the generated settings and the documented rows).

## 2. The task's choice and the command (T§3, T§4)

- `kankan/agentcmds.py`:
  - `PARTNER_PHASES = ("impl", "review", "integration")`;
  - `partners_enabled` returns `None` outside `PARTNER_PHASES`, and reads the phase's item;
  - `Command("partner", PARTNER_PHASES, TASK_KINDS)`;
  - `PARTNER_RELEASING` gains `changes`, `tests-failed`, `verify`, `integrate` and `sync`; `_partners_checked` applies in `PARTNER_PHASES`.
- `kankan/messages.py`: `PARTNER_SKIPPED` and `PARTNER_SKIPPED_REASON` name the phase's item; `PARTNER_HELP` without "of an implementation"; check that no other partner message says "implementer" or "implementation" where a reviewer or integrator may read it (`PARTNER_LIMIT`, the refusal of `start`).
- `kankan/partners.py`: the module docstring and any phase wording; no logic change is expected beyond the formatted item (T§1). Confirm by reading `availability`, `start`, `continue`, `wait`, `stop` and `end_attempts` that nothing tests the phase.

Tests:
- `tests/test_task_json.py`: `workflow.partners` true in review and integration for task and merge-request cards; false when the phase's item is ticked or its default is `yes`; one phase's item leaves the others alone; false for question cards and in analysis; frozen per task.
- `tests/test_partners.py`: `partner list|start|continue|wait|stop` accepted in review and integration; `start` refused with the phase's item named when skipped; each new releasing command refused while an attempt is active and accepted after it ended; `sync` of a merge request in implementation refused likewise.
- `tests/test_partner_ending.py` and `tests/test_limit_reassign.py`: an active attempt of a reviewer and of an integrator ended by an immediate stop and by `instance recover`; a stalled integrator's reassignment deferred while its attempt runs.

## 3. The partner's prompt (T§5)

- `kankan/messages.py`: `PARTNER_PREAMBLE` names the lead as the card's implementer, reviewer or integrator; `PARTNER_RULES` gains the test-run paragraph (no tracked change and only ignored files left; command, tested state, verdict, counts when shown, each failing test with error and likely cause; one isolated rerun of a failure suspected to come from load, both results reported, the verdict unchanged).

Tests: `tests/test_partners.py` (the prompt of a fresh and of a continued attempt holds the paragraph and the new lead wording).

## 4. Skills (T§6)

- `kankan/tune.py`: `PHASE_SKILLS["review"] = ("kankan-review", "kankan-partners")`, `PHASE_SKILLS["integration"] = ("kankan-integration", "kankan-partners")`; check the comment above it and `activation` (the task prompt names the first skill only).
- `kankan/skills/kankan-partners/SKILL.md`: the description covers partner test runs in every phase; the sections **Test runs** and **In review and integration** of T§6; the outcome-note step with the `test runs:` line, its counting, one note per task after the last run, and the cases without a note. Keep the existing continuation and one-retry rules and refer to them for test attempts.
- `kankan/skills/kankan-implementation/SKILL.md`: step 4 without the note before the commit; step 8 gives the tests to partners and posts the note before `done`; the merge-request section gives a plain merge's tests to a partner and posts the short note.
- `kankan/skills/kankan-review/SKILL.md`: step 3 through partners; no active attempt and the note before `done` or `changes`.
- `kankan/skills/kankan-integration/SKILL.md`: steps 2–4 through partners, the `tests-failed` summary from the report, the note before `tests-failed` or `done`, retesting after `main_moved` when the refreshed policy asks for tests.
- `kankan/skills/kankan-workflow/SKILL.md`: the Tests section points to `kankan-partners` when `workflow.partners` is true.
- The `LOADER.md` files need no change unless their description of `kankan-partners` names implementation only.

Tests: `tests/test_skill_files.py` (required phrases: `test runs:` in `kankan-partners`, `kankan-partners` in the review and integration skills), `tests/test_skill_texts.py` (adapt any assertion on the changed steps), `tests/test_effective_skills.py` (the skill notes of review and integration), `tests/test_packaging.py` if it lists skills per phase.

## 5. Acceptance (T§8)

`tests/test_partners_e2e.py`, indexed in `tests/test_acceptance_index.py`: F§7 items 4, 5, 6, 11, 12 and 13 through the agent command line with the fake partner (a reviewer's and an integrator's test attempt, refusal of `changes`/`integrate` while it runs, `HOLD` during a test attempt, the items ticked per phase). Items about the lead's decisions are covered by the skill-text tests.

## 6. Documentation and version (T§7)

- `docs/user-manual.md`: the `Partner Agents` paragraph of §4.2 (reviewers and integrators use partners for tests; every phase's tests go to a partner when one is usable; the two new items); the skills table row of `kankan-partners`; the settings reference rows for the two keys; the agent-commands sentence that names `kankan partner`.
- `aiknowledge/`: add to the most relevant file (or `workflow.md`) that partners serve implementation, review and integration, with one `Workflow` item per phase.
- `kankan/VERSION`: increment.
- No change to `aispecs/kanban_requirements.md`: the items use the checklist endpoints already listed (T§2).

Run the full suite in parallel and mypy at the end.

## 7. Close the specification

Drop "(not implemented)" from the titles of both specification files once implemented.

## Affected files

- `kankan/checklists.py`
- `kankan/messages.py`
- `kankan/agentcmds.py`
- `kankan/partners.py`
- `kankan/tune.py`
- `kankan/activation.py`
- `kankan/skills/kankan-partners/SKILL.md`
- `kankan/skills/kankan-partners/LOADER.md`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-review/SKILL.md`
- `kankan/skills/kankan-integration/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/VERSION`
- `kankan.tune/config.properties`
- `docs/user-manual.md`
- `aiknowledge/*.md`
- `aispecs/partner-tests_spec_functional.md`
- `aispecs/partner-tests_spec_technical.md`
- `aiplans/partner-tests_plan.md`
- `tests/test_checklists.py`
- `tests/test_normalize.py`
- `tests/test_tune_settings.py`
- `tests/test_task_json.py`
- `tests/test_partners.py`
- `tests/test_partner_ending.py`
- `tests/test_limit_reassign.py`
- `tests/test_skill_files.py`
- `tests/test_skill_texts.py`
- `tests/test_effective_skills.py`
- `tests/test_packaging.py`
- `tests/test_partners_e2e.py`
- `tests/test_acceptance_index.py`
