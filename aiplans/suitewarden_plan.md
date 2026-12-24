# Suite warden: full test runs one at a time — implementation plan

**Specification:** [functional](../aispecs/suitewarden_spec_functional.md) (approved) and [technical](../aispecs/suitewarden_spec_technical.md). References `F§n` and `T§n` point to them.

**Checked against `kankan-agents` e24358f** (0.2.155), which is merged into this branch. The first version of the plan was checked against bcb5e31 (0.2.147). What changed since, and its effect:

- **Agent commands are handed to the launcher's kankan** ([kankan-path T§2](../aispecs/kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan)), for the commands of `cli.AGENT_COMMANDS`. `suite` is not one of them, because the user runs it too, so `cli.main` must treat an agent's `kankan suite` like them: partner refusal, `run_as_launcher`, code check (step 6). Otherwise an agent that calls `.venv/bin/kankan suite submit` would start a runner of the worktree's own code.
- **Harness switches, phase labels and the version check of `doctor`** changed `dispatcher.py`, `doctor.py`, `workflow.py`, `checklists.py` and `trello.py`. They do not touch `InstanceView.working`, the item functions or the project checks this plan extends.
- **Review passes and skip rules** changed the implementation and review skills. The passages on test runs are unchanged. The rule of `kankan-partners` on repeating a run once for load is carried over in step 9.
- **The local suite** marks slow tests and keeps its files in `/dev/shm`. New tests that take more than about 20 seconds get the marker `slow`.

Work in this order. The suite warden stays off by default until step 10, so each step leaves the program working as before. Each step keeps mypy at exit 0 (`.venv/bin/mypy`) and the tests green, and increments `kankan/VERSION` in its commit. Use 4-space indentation, the standard library only, and the annotation rules of [developer manual §7](../docs/developer-manual.md#7-type-annotations). Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).

## 1. Settings (T§2)

- `kankan/tune.py`: the kind `user_path` in `_parse`, the four rows after `test_timeout`, `Settings.source`. `suite_warden` has the default `no` until step 10.
- `kankan/messages.py`: their `TUNE_DESCRIPTIONS`.
- `kankan.tune/config.properties`: the documentation lines, as `doctor` writes them.
- `docs/user-manual.md`: the rows of the settings reference, which `tests/test_acceptance_index.py` checks.

Tests: `tests/test_tune_settings.py` (valid and invalid paths, `source` for the local file, the committed file, the default and an invalid value).

## 2. The turn folder (T§3)

- New `kankan/suiteturns.py`: `folder`, `TurnFolder`, shared tickets, `Snapshot`, the heartbeat, `decide`, `estimate`, `check`, the network filesystem test and the commands for a shared folder. No import of `kankan.project`, no use of `/proc` except `/proc/self/mountinfo` in `check`.

Tests: new `tests/test_suiteturns.py`, first the pure functions and the simulation of T§13, then files, locks and processes, then two PID namespaces (T§13).

## 3. Private tickets and the runner (T§4, T§5)

- New `kankan/suitewarden.py`: record, `worktree_state`, history, reuse, retention, `submit`, `run` (the runner), `settle`, `end_tickets`, `enabled`, `latest`.
- `kankan/cli.py`: the hidden `suite-run`, also in `EXEMPT_COMMANDS`.
- Share, do not copy, what `kankan/partners.py` already does for a detached runner: move the generic parts of `members` and `end_members` (session and environment marker, pinned by start time and boot ID) to `kankan/procutil.py`, and use them from both modules.

Tests: new `tests/test_suite_runner.py` and `tests/test_suitewarden.py`; `tests/test_partner_runner.py` and `tests/test_partner_ending.py` unchanged and green.

## 4. The board (T§8)

- `kankan/trello.py`: `update_comment`.
- `kankan/checklists.py`: `STOP_TEST_SUITE`.
- New `kankan/suitewait.py`: `comment_text` and `sync_board`.
- `tests/fakes/fake_trello.py`: `PUT /1/actions/{id}`.
- `aispecs/kanban_requirements.md`: the row for the comment edit and the item in C8, in the same commit.

Tests: `tests/test_trello.py`, new `tests/test_suitewait.py` (every text of F§5.2, stale items, deleted comment and item, outage and later repair), `tests/live/test_trello_live.py` (edit a comment on the test board).

## 5. The launcher (T§7)

- `kankan/instancestate.py`: the signal and the comment on the states.
- `kankan/suitewait.py`: `enter`, `step`, `resume`, `forgotten`.
- `kankan/launcher.py`: `DERIVED`, `TURN_STATES`, `handle_signal`, the branch of `step`, `working`, the tick in `board_check`, `user_action` (which releases an instance in `waiting_tests`), and `end_tickets` in `start`, `shutdown`, `after_login`, `restart_for_model` and `end_task`, each time before the process tree is ended.
- `kankan/instances.py`, `kankan/stopall.py`, `kankan/limit_reassign.py`, `kankan/diag.py` (`reconcile --fix`), `kankan/destroy.py`: `end_tickets` where T§5 says; `stopall._state_line`.
- `kankan/prefix.py`: the prefix.

Tests: `tests/test_suitewait.py`, `tests/test_launcher_stop.py`, `tests/test_launcher_resume.py`, `tests/test_suspension.py`, `tests/test_limits.py`, `tests/test_limit_reassign.py`, `tests/test_login.py`, `tests/test_stop_start.py`, `tests/test_reconcile.py`, `tests/test_destroy_run.py`, `tests/test_prefix.py`.

## 6. The `kankan suite` command (T§6)

After the launcher, which must know the signal `waitingtests` before a command can write it.

- `kankan/agentcmds.py`: `Command("suite", …)`, the check of releasing commands with an open ticket next to `_partners_checked`.
- `kankan/cli.py`: the parser with its four actions, `_cmd_suite` with the agent's and the user's path, and in `main` the refusal of partners, the hand-over to the launcher's kankan and the code check for the agent's path.
- `kankan/messages.py`: help, answers and refusals.

Tests: `tests/test_suitewarden.py` (both paths, every refusal, replacement, `--again`), `tests/test_agentcmds.py` (releasing commands, the hand-over of an agent's `suite` and none for the user's), `tests/test_cli_entry.py`, `tests/test_partners.py` (a partner's `kankan suite` is refused).

## 7. The dispatcher and the status (T§7, T§8)

- `kankan/workflow.py`: `InstanceView.short_test_wait` and `working()`.
- `kankan/dispatcher.py`: `instance_views`, the step `suite_tickets`.
- `kankan/diag.py`: the ticket in `kankan status`.

Tests: `tests/test_choose_type.py` (long and short waits, delayed run, integration, maximum, restarted instance), `tests/test_dispatcher_cycle.py`, `tests/test_status.py`.

## 8. Verification (T§9)

- `kankan/integrate.py`: the ticket path of `verify`; `_run_tests` stays for the suite warden off.
- `kankan/cli.py`: `--timeout` of `verify`, and its message when it answers `waiting`.

Tests: `tests/test_integrate.py`, each row of T§9's table and the unchanged path; `integrate` refuses a tip whose verification waits, was stopped or changed.

## 9. Task and skills (T§12)

- `kankan/agentcmds.py`: `workflow.suite_warden` and `test_ticket` in `task_data`, a line in `task_text`.
- `kankan/skills/kankan-workflow/SKILL.md`, `kankan-implementation`, `kankan-review`, `kankan-integration`, `kankan-partners`, `kankan-teamreview`: the passages of T§12.
- `kankan/partners.py`: nothing, unless a message names full runs.

Tests: `tests/test_task_json.py`, `tests/test_skill_texts.py` (commands, options and fields named by the skills exist; every passage names its condition).

## 10. `init`, `doctor` and the default (T§10)

- `kankan/init.py`: the two questions and `_save`.
- `kankan/doctor.py`: `check_suite_warden`.
- `kankan/messages.py`: the texts of F§7.1 and F§7.3, word for word.
- `kankan/tune.py`: `suite_warden` defaults to `yes`; adapt `kankan.tune/config.properties`, the settings reference and the tests that assert the default. Tests of the paths without the suite warden set it to `no` themselves.

Tests: `tests/test_init.py`, `tests/test_doctor.py`.

## 11. End to end (T§13)

- New `tests/test_suite_e2e.py`; entries for F§11 tests 1–30 in `tests/test_acceptance_index.py`.
- By hand, before the card is declared done, F§11 tests 3 and 4 between two containers with a subfolder of `/data/exchange`. When you cannot reach a second container, say so in the final comment and ask the user to run the commands, which you list there.

## 12. Documentation

- `docs/user-manual.md`: tickets and `waitingtests`, `Stop test suite`, the two settings and how to prepare a shared folder (F§7.2), `kankan suite status` and `cancel`, the two questions of `init`, the lines of `doctor`.
- `docs/developer-manual.md`: the three modules, running a suite by hand next to the suite warden.
- `AGENTS.md`: how an agent asks for a full run of this repository when the suite warden is on.
- `aiknowledge/architecture.md` and `aiknowledge/testing.md`: the runner, the locks and their contract between versions.
- The current specifications listed in F§13 and T§14: a link to the new files where a rule changes, as earlier features did.
- Remove "(not implemented)" from the titles of both specification files.

Then run `.venv/bin/mypy` and the full test suite in parallel.

## Affected files

- `kankan/suiteturns.py`
- `kankan/suitewarden.py`
- `kankan/suitewait.py`
- `kankan/agentcmds.py`
- `kankan/checklists.py`
- `kankan/cli.py`
- `kankan/destroy.py`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/doctor.py`
- `kankan/init.py`
- `kankan/instances.py`
- `kankan/instancestate.py`
- `kankan/integrate.py`
- `kankan/launcher.py`
- `kankan/limit_reassign.py`
- `kankan/messages.py`
- `kankan/partners.py`
- `kankan/prefix.py`
- `kankan/procutil.py`
- `kankan/stopall.py`
- `kankan/trello.py`
- `kankan/tune.py`
- `kankan/workflow.py`
- `kankan/VERSION`
- `kankan/skills/*/SKILL.md`
- `kankan.tune/config.properties`
- `AGENTS.md`
- `docs/user-manual.md`
- `docs/developer-manual.md`
- `aiknowledge/*.md`
- `aispecs/suitewarden_spec_functional.md`
- `aispecs/suitewarden_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/test-runs_spec_functional.md`
- `aispecs/test-runs_spec_technical.md`
- `aispecs/partner-tests_spec_functional.md`
- `aispecs/partner-tests_spec_technical.md`
- `aispecs/background-work_spec_functional.md`
- `aispecs/limit-reassign_spec_technical.md`
- `aispecs/kankan-path_spec_technical.md`
- `aispecs/workflow*_spec_functional.md`
- `aispecs/workflow*_spec_technical.md`
- `aiplans/suitewarden_plan.md`
- `tests/fakes/fake_trello.py`
- `tests/live/test_trello_live.py`
- `tests/test_suite*.py`
- `tests/test_acceptance_index.py`
- `tests/test_agentcmds.py`
- `tests/test_choose_type.py`
- `tests/test_cli_entry.py`
- `tests/test_destroy_run.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_doctor.py`
- `tests/test_init.py`
- `tests/test_integrate.py`
- `tests/test_launcher_resume.py`
- `tests/test_launcher_stop.py`
- `tests/test_limit_reassign.py`
- `tests/test_limits.py`
- `tests/test_login.py`
- `tests/conftest.py`
- `tests/test_partners.py`
- `tests/test_prefix.py`
- `tests/test_reconcile.py`
- `tests/test_skill_texts.py`
- `tests/test_status.py`
- `tests/test_stop_start.py`
- `tests/test_suspension.py`
- `tests/test_task_json.py`
- `tests/test_trello.py`
- `tests/test_tune_settings.py`
- `tests/suite_helpers.py`
- `tests/journeys.py`
- `tests/test_checklists.py`
- `tests/test_partners_e2e.py`
