# Stalled agents resume by themselves — implementation plan

Card [c7GHyNdy](https://trello.com/c/c7GHyNdy). Follow the [functional specification](../aispecs/auto-resume_spec_functional.md) (F) and the [technical specification](../aispecs/auto-resume_spec_technical.md) (T). T§1 holds the observed screens; build the fixtures from its rows. Commit after each step. Run the focused tests named in each step while working.

Checked against `kankan-agents` at 6b4b238. What changed since the analysis: the [reminder of a stopped agent](../aispecs/agent-stops_spec_functional.md) after 2 minutes, which the recovery of step 5 must hold back, the record of a delivered suspension (`suspend_cause`) without which `kankan yield` is refused (step 4), and one more document that names the script (step 6).

## 1. Move the Antigravity recovery without changing it

Rename `kankan/agy_quota_resume.py` to `kankan/auto_resume.py` and its test file to `tests/test_auto_resume.py`. Move the parser, the guard steps and the typing sequence to `kankan/resume_input.py` behind a layout for `agy` (T§2–4). Rename `Launcher.agy`, the state field (with the migration) and the log events. Only `agy` has a layout at the end of this step.

- **Files:** `kankan/auto_resume.py`, `kankan/resume_input.py`, `kankan/launcher.py`, `kankan/limit_reassign.py`, `kankan/diag.py`, `kankan/instancestate.py`, `kankan/messages.py`.
- **Tests:** the moved tests pass with changed names only; a saved `agy_recovery` is read as `limit_recovery`. `tests/test_auto_resume.py`, `tests/test_tmux.py`, `tests/test_status.py`, `tests/test_instances.py`, `tests/test_limits.py`, `tests/test_limit_reassign.py`.

## 2. Add the Codex and Devin layouts

Add both layouts and their guard patterns (T§3–4), reusing the Devin helpers of `kankan/adapters.py`. Do not enable them in the launcher yet: `LAYOUTS` gets them in step 3.

- **Files:** `kankan/resume_input.py`, `kankan/adapters.py`, `tests/fixtures/screens/`, `tests/launcher_fakes.py`.
- **Tests:** parser tests over the fixtures; the guard on an isolated tmux server; fake Codex and Devin panes derived from a base shared with `AgyTmux`, whose class keeps its behaviour. Give `FakeTmux` a `watchers` and a `guarded_input` that withholds.

## 3. Resume Codex and Devin after a usage limit

Enable the layouts. Add the token from `resume_window`, Devin's `/usage` through the sequence, the delivery answered by a limit and the rule for a notice older than the card (T§5). Keep the approval turn when `resume` is typed (T§4). Extend the live card read before a recovery input to both harnesses in `aispecs/kanban_requirements.md`, in the same commit.

- **Files:** `kankan/auto_resume.py`, `kankan/launcher.py`, `kankan/devindelivery.py`, `kankan/limit_reassign.py`.
- **Tests:** F§7 tests 1–6, 9, 14 and 15, and the usage-limit parts of 7 and 13; an approval turn interrupted by a limit; a card taken by an idle instance that still shows a limit. Write each new test first. Reduce `test_other_harnesses_get_no_automatic_quota_recovery` to Claude Code. Adapt the tests that end a Codex or Devin stall with one ready screen (T§11): run `tests/test_limits.py`, `tests/test_limit_reassign.py`, `tests/test_resume_prompt.py`, `tests/test_adapters_v2.py` and the `test_launcher*`, `test_devin*` and `test_login*` files to find them. Change what such a test shows on the screen, never what it asserts about the card.

## 4. Suspend a card at the reset

Type the suspension request in place of `resume` for all three harnesses, keep it pending until the turn goes on, record `suspend_cause` before the submit key, and derive the status reason (T§6, T§9).

- **Files:** `kankan/auto_resume.py`, `kankan/resume_input.py`, `kankan/launcher.py`, `kankan/messages.py`.
- **Tests:** F§7 test 8 for each harness, with `HOLD`, a move and the `question` label; `HOLD` removed before the reset; the limit still there after the request; an instance that waited for the user; `kankan yield` accepted right after the request, also with `HOLD` removed meanwhile. The Antigravity tests that expect the reason `suspension` and no input change accordingly.

## 5. Recover from temporary errors

Add the adapter key, the recognition and `kankan/overload_resume.py`, and place it in the step (T§7–8). Add the status object and its texts. Add this recovery's card read to `aispecs/kanban_requirements.md`, in the same commit.

- **Files:** `kankan/overload_resume.py`, `kankan/adapters.py`, `kankan/adapters_default.json`, `kankan/launcher.py`, `kankan/instancestate.py`, `kankan/diag.py`, `kankan/messages.py`, `tests/fixtures/screens/`.
- **Tests:** classification tests for every row of T§1, with the content filter as the negative case. F§7 tests 10–12 and the remaining parts of 7 and 13 in `tests/test_overload_resume.py`. One test for each way out of the record: a paste that never appears, or a user attaching between paste and submission, six times; an error that returns a poll after the echo, also at the sixth attempt; a signal, also from a question card's answer; a second give-up, which posts its own comment; 10 minutes of idle screen between two errors, which do not reset the count. Also: no reminder after 2 minutes and no `stopped` status while an error is open, in an outage and after the give-up, and the ordinary reminder once the agent went on and stopped without an error; an open full test run, for which nothing is typed; an approval turn; a graceful stop during a board outage that began before the error; `Error` removed after a restart; `Error` of another cause left alone.

## 6. Documents and the references to the script

Delete every reference to the script that the card names, in documents, comments and tests, keeping the explanations of T§10. Rename the two tests in `tests/test_session_names.py` and their entries in `tests/test_acceptance_index.py`. Describe the recovery once in the user manual, in place of the section on Antigravity, and correct the links to it. Amend the specifications named in F and T, mark both titles of this feature as implemented and add the observations of T§1 to the adapter notes, with the method of the local server. Raise `kankan/VERSION`.

- **Check:** `git grep -i` for the script's name without its extension prints nothing. No link to a renamed heading, module or test is left: search for `agy_quota_resume`, `agy_recovery` and `antigravity-resumes-by-itself`; the only allowed hit is the migration of step 1 and its test.

## 7. Verify

Create the worktree's `.venv` if it is missing. Run `.venv/bin/mypy`, then the tests as the card's workflow selects them: the full suite, or the files named above. Then check one live Codex conversation against the local server of T§1, in a private tmux server with `--no-daemon`: an error, a typed `resume`, the recovery. State in the hand-over that a real quota stop has not been observed for Codex and Devin.

## Affected files

- `aiplans/agent-stops_plan.md`
- `aiplans/agy-quota-groups_plan.md`
- `aiplans/trello-power-up_plan.md`

- `kankan/agy_quota_resume.py`
- `kankan/auto_resume.py`
- `kankan/resume_input.py`
- `kankan/overload_resume.py`
- `kankan/launcher.py`
- `kankan/limit_reassign.py`
- `kankan/devindelivery.py`
- `kankan/diag.py`
- `kankan/instancestate.py`
- `kankan/messages.py`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/approvalwait.py`
- `kankan/forward.py`
- `kankan/suitewait.py`
- `kankan/supervisor.py`
- `kankan/tmux_names.py`
- `kankan/tmux.py`
- `kankan/VERSION`
- `tests/fixtures/screens/*`
- `tests/launcher_fakes.py`
- `tests/test_agy_quota_resume.py`
- `tests/test_auto_resume.py`
- `tests/test_resume_input.py`
- `tests/test_overload_resume.py`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_approval_wait*.py`
- `tests/test_devin*.py`
- `tests/test_instances.py`
- `tests/test_launcher*.py`
- `tests/test_limit_reassign.py`
- `tests/test_limits.py`
- `tests/test_login*.py`
- `tests/test_resume_prompt.py`
- `tests/test_session_names.py`
- `tests/test_status.py`
- `tests/test_tmux.py`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `aiknowledge/architecture.md`
- `aiknowledge/workflow.md`
- `aiplans/auto-resume_plan.md`
- `aispecs/auto-resume_spec_functional.md`
- `aispecs/auto-resume_spec_technical.md`
- `aispecs/agent-stops_spec_*.md`
- `aispecs/agy-quota-*.md`
- `aispecs/approval-wait_spec_*.md`
- `aispecs/devin-*.md`
- `aispecs/false-usage-limits_spec_*.md`
- `aispecs/kanban_requirements.md`
- `aispecs/limit-reassign_spec_*.md`
- `aispecs/resume-prompt_spec_*.md`
- `aispecs/workflow_spec_*.md`
- `aispecs/workflowagents_spec_*.md`
- `aispecs/workflowops_spec_*.md`
