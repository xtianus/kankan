# Strong-weak collaboration in implementation — implementation plan

**Specification:** [functional](../aispecs/strong-weak_spec_functional.md) (approved) and [technical](../aispecs/strong-weak_spec_technical.md). References `F§n` and `T§n` are to them.

**Checked against `kankan-agents` 2304528** (merged into the card branch). The integration branch gained the reassignment of usage-limited cards ([limit-reassign T](../aispecs/limit-reassign_spec_technical.md)), the test policy that follows the committed diff, line-anchored limit patterns and a renumbered implementation skill. The plan covers them in steps 1, 5, 7, 8, 10 and 11. Observed: an orphaned runner is adopted by the launcher (a child subreaper) and recognized as a busy kankan command by the stop barrier (T§1).

Work in this order. Each step keeps the test suite green and mypy at exit 0. Use 4-space indentation, the standard library only, and the annotation rules of [developer manual §7](../docs/developer-manual.md#7-type-annotations). User-facing texts go in `kankan/messages.py`. Run single test files serially while working; at the end, run the full suite in parallel (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`).

## 1. Confirm the unknowns on the real harnesses (T§1)

Check by hand, in a scratch directory outside the repository:
1. `CLAUDE_CODE_SESSION_ID` and `CODEX_THREAD_ID` are set in a tool's environment, and change with every `/clear` or `/new`.
2. A fork works mid-tool-call, with another model and effort, and leaves the lead's session unchanged.
3. `codex exec fork` accepts the options in T§10.
4. The session and process group that each harness gives a tool's process.
5. Over several returned waits that span the original expiry, the lead's requests read the cache.
6. What a usage limit and a logged-out harness print in `claude -p` and `codex exec` output, and whether the line-anchored limit patterns match it (T§1 item 5).

Record the results in `docs/adapter-notes.md`, and correct the templates of T§10 where a result contradicts them. If item 5 fails for Claude Code, or any result would change a behaviour of F, `kankan ask` before going on.

Tests: none, since these are manual observations.

## 2. `Partner Agents` setting card (T§2)

- `kankan/boardconfig.py`: add `PARTNERS`, `KEYS`, `TITLES` and `OPTIONAL_KEYS`.
- `kankan/boardsettings.py`:
  - add `saved_partners`, the `specs` entry and `partners()`;
  - include partners in `effective_types()` and `effective_lines()`;
  - replace each `TEAMREVIEW`-only special case with `OPTIONAL_KEYS`.
- `kankan/agents_up.py`: add partners to `harnesses_of()`.
- `kankan/settings_setup.py`: add the `partners` parameter to `apply_seeds` and `_construct`, and the help text.
- `kankan/messages.py`: add `SETTINGS_PARTNERS_HELP`.
- `kankan/diag.py`, `kankan/doctor.py` and `kankan/cli.py` (`PHASE_KEYS`): handle the new key.

Tests:
- `tests/test_phase_settings.py`, parametrized over both optional keys:
  - creation, seeding, zero or one tick per harness, an invalid card keeping the value in force, and feedback comments;
  - model checks and withdrawn combinations;
  - `effective_types` and `effective_lines`;
  - a test that every function naming `TEAMREVIEW` also covers `PARTNERS`.
- `tests/test_doctor.py`: `doctor` recreates a missing `Partner Agents` card.
- `tests/test_up.py`: update the exact assertion on the set of cards in this step.

## 3. `kankan up partners=` (T§3)

- `kankan/agents_up.py`: add `Wanted.partners`, and update `parse_wanted`, `validate`, `merged`, the argument reconstruction and the JSON output. Partners are not inherited from the shared list. Pass them to `apply_seeds`.
- `kankan/messages.py`: update the usage text and add `UP_PARTNERS_MAX`.
- `kankan/cli.py`: update the `up` docstring and help.

Tests:
- `tests/test_up.py`:
  - F§10 test 1: seeding, clearing, a maximum or two types of one harness refused with nothing changed, a shared list that seeds no partner, and an omitted assignment that keeps the ticks;
  - argument replay;
  - partners' harnesses included in preflight.
- `tests/test_board_version.py`: add a `partners=` argument vector.

## 4. `Workflow` item, task field and settings (T§4, T§11)

- `kankan/checklists.py`: add the item to `WORKFLOW_ITEMS`.
- `kankan/messages.py`: add `PARTNERS_SKIP_OPTION` and the descriptions of the two settings.
- `kankan/instancestate.py`: add `partners_enabled` and `partner_command_at` to the task state.
- `kankan/agentcmds.py`: freeze `partners_enabled` at the first read in a task, and add `workflow.partners` to the task.
- `kankan/tune.py`: add `partner_timeout_minutes` (20) and `partner_max_parallel` (4) to the `Agents` group.
- `kankan.tune/config.properties`: regenerate its documentation lines, as `doctor` does.

Tests:
- `tests/test_checklists.py`, `tests/test_normalize.py`: the item is added with its default.
- `tests/test_task_json.py`: `workflow.partners` by phase and kind; frozen within a task after an edit to the item; recomputed at the next task.
- `tests/test_tune_settings.py`: both settings, with their defaults and bounds.

## 5. Adapter keys (T§10)

- `kankan/adapters.py`: add `partner`, `partner_fork` and `session_env`. Validate their placeholders, refuse shell syntax, and require the full-access arguments in both templates.
- `kankan/adapters_default.json`: add the shipped values, as confirmed in step 1.

- `kankan/adapters.py`: a public helper classifying a partner's output as `usage_limit` or `logged_out`, built on the line-anchored limit matcher and the logged-out matcher, adapted to the non-interactive output as found in step 1 (T§6.3 step 7).

Tests in `tests/test_adapters_v2.py`: placeholder validation; a template without its full-access arguments refused; overrides by layer; the new keys kept in adapter copies; the shipped values parsed; the output helper on usage-limit, logged-out and ordinary output.

## 6. Refusing agent commands from partners (T§9)

Land this before any partner can be started.
- `kankan/cli.py`: check for a partner before `agentcmds.check_code_first()`, by the `KANKAN_PARTNER` variable or by a runner among the command's ancestors. Return `not_owner` with `PARTNER_COMMAND_REFUSED` and write the audit entry.
- `kankan/partners.py` (new): the record reading that the ancestry check needs.
- `kankan/statusline.py`: record nothing when `KANKAN_PARTNER` is set.

Tests (written in `tests/test_partners.py`, beside the partners that run them):
- every agent command, `task` and `note` included, is refused by the variable, and also by ancestry with the variable removed (a real partner running `kankan`);
- this holds even in a worktree with `kankan-agent.json`;
- nothing changes on the fake board, and the refusals are audited;
- user commands are unaffected.
- `tests/test_statusline.py`: the guard.

## 7. Partner records, modes and prompts (T§6.1, T§6.2, T§8)

`kankan/partners.py`:
- the directory layout and the atomic transitions of `attempt.json`, where a final status never moves back;
- liveness by recorded session, with protection against a reused id;
- the per-instance partner lock;
- the choice of mode and its reason;
- `prompt.md`, from the preamble, the context path and the brief;
- `context.md`, from `kankan task`'s data without downloads and without the test policy (the brief names the tests, T§6.2);
- the audit entries.

`kankan/messages.py`: the partner preamble and the context file headings.

Tests in the new `tests/test_partners.py`:
- each mode and reason;
- the rules in the preamble;
- the context file, with an undownloaded report listed, the data marked as data and no test policy;
- the record transitions;
- `lost` detection.

## 8. The runner (T§6.3, T§6.4)

- `kankan/partners.py`:
  - `run(attempt_dir)`, which builds the command from the template and the environment (instance variables removed, `KANKAN_PARTNER` set);
  - the deadline;
  - draining the attempt's session before recording a final status or starting a replacement;
  - the fallback from a refused fork to brief mode;
  - the report copy;
  - failure classification with the helper of step 5;
  - `SIGTERM` handling;
  - `end_attempts(project, instance, task_id=None)`.
- `kankan/cli.py`: the hidden `partner-run` entry, exempt from the board version check, which validates the managed attempt directory and its `starting` record.
- `tests/fakes/fake_partner.py` (new): succeeds, fails, sleeps, prints a usage-limit message, starts grandchildren, and kills its runner.

Tests in the new `tests/test_partner_runner.py`:
- each status and failure;
- the runner in its own session, with grandchildren gone after a normal exit and after a timeout;
- a refused fork, then brief mode;
- both ways of producing the report;
- the environment;
- `end_attempts` after the runner was killed.

## 9. `kankan partner` command (T§5, T§7)

- `kankan/agentcmds.py`:
  - register `partner` for `impl` with the task and merge-request kinds;
  - add the check for active attempts, under the partner lock, to `done` (every form), `yield`, `block`, `handoff`, `make-task`, `ask`, `fail` and `teamreview`.
- `kankan/partners.py`:
  - availability: model check passed, and types that failed with a usage limit or a logout excluded;
  - `list`;
  - `start`, which checks the live card, `partners_enabled`, the type, the brief and the limit on active attempts under the lock, launches through `build.command` and waits for the handshake;
  - `wait`, with `wait_seconds` from `promptcache.expiry`, the estimated base advanced by `partner_command_at`, a poll every second, an ownership check, and an early return with `attention` on `HOLD` or a suspension request;
  - `stop`.
- `kankan/cli.py`: the parser and dispatch of the `partner` subcommands.
- `kankan/messages.py`: help, results and refusals.

Tests:
- `tests/test_partners.py`:
  - each subcommand's results and refusals (`on_hold` for `start`; `list`, `wait` and `stop` allowed under `HOLD`);
  - a model not yet verified, which leaves the type unavailable;
  - the limit with two concurrent `start` calls and attempts still `starting`;
  - the handshake timing out;
  - `wait` returning on the first attempt to end, and its bounds from an exact expiry, an advanced estimate, a missing expiry and an expiry near;
  - `wait` returning `attention` for `HOLD` and for a suspension request;
  - every releasing and turn-ending command refused while an attempt is active and accepted after `stop`;
  - `partner` refused in other phases and on question cards (`usage_error`).
- `tests/test_board_version.py`: add `partner` argument vectors.

## 10. Ending attempts with the task, stops and recovery (T§6.4)

- `kankan/launcher.py`:
  - `end_task` calls `end_attempts` for the task and deletes the task's directory;
  - at start, the launcher ends the attempts of other tasks;
  - wherever it ends its agent, it calls `end_attempts` **before** `terminate_agent_tree`, so the adopted runner drains its session and records `stopped`, and before the worktree is reused;
  - `partner_command_at` is reset where `turn_ended_at` is.
- `kankan/partners.py`: liveness ignores zombies (an ended adopted runner waits for `procutil.reap_adopted`).
- `kankan/limit_reassign.py`: `retire` calls `end_attempts` beside `remove_teamreview` and deletes the retired task's attempt directory. Acceptance needs no new code: the stop barrier already defers while a runner is alive (T§6.4).
- `kankan/instances.py` (`recover_recorded`, used by `instance recover --kill` and the dispatcher's reaping) and `kankan/stopall.py` (immediate stop): call `end_attempts` for the instance.
- `kankan/diag.py` (`reconcile --fix`) and `kankan/destroy.py`: end the processes and remove the attempt directories of instances that no longer exist.
- `docs/developer-manual.md`: the limitation that a descendant which creates its own session escapes.

Tests (as implemented: the hooks are one call each, so a sleeping process recorded as an attempt's runner stands in for a partner, `tests/partner_helpers.py`):
- `tests/test_partner_ending.py`: `end_task` (only the ended task's attempts), `shutdown` (before the tree kill), `recover_recorded`, and `remove_orphans` as `reconcile --fix` and `destroy` call it, with the `reconcile --fix` report.
- `tests/test_launcher_resume.py`: the restart ends the earlier agent's partners and deletes their directories; the partners' changes stay in the worktree.
- `tests/test_partner_runner.py`: a live runner counts as a busy kankan command, so the limit-reassign stop barrier defers acceptance while it runs.
- `tests/test_stop_start.py`: an immediate stop ends the partners of a held and of a free instance.
- `tests/test_limit_reassign.py`: `retire` ends the stalled conversation's attempts and deletes their directory.
- `tests/test_partner_runner.py`: the stop barrier (`procutil.freeze_tree`) defers on a live runner; a record of another boot is `lost` without any signal.

## 11. Skills (T§12)

- New `kankan/skills/kankan-partners/SKILL.md` and `kankan/skills/kankan-partners/LOADER.md`, with the procedure of T§12, including where delegation begins in each branch.
- `kankan/skills/kankan-implementation/SKILL.md`: the step that names the new skill, between judging the newest review or test failure (step 3) and the commit before team review (step 5), and the line for a lead continuing a reassigned card (T§12).
- `kankan/skills/kankan-workflow/SKILL.md`: `partner` in the process rule; partners end only through `kankan partner stop`.
- `kankan/tune.py`: `SKILLS` and `PHASE_SKILLS["impl"]`.
- `kankan/messages.py`: the readme texts for the new folders.
- `kankan.tune/skills-override/kankan-partners/readme.md` and `kankan.tune/skills-extend/kankan-partners/readme.md`: created as `doctor` creates them.

Tests:
- `tests/test_skill_texts.py`: the commands and options the skill names exist.
- `tests/test_effective_skills.py`, `tests/test_skill_files.py`, `tests/test_skill_install.py`: the new skill is resolved, installed and given its folders.
- `tests/test_packaging.py`: the skill's files are in the wheel.

## 12. End-to-end acceptance (F§10)

New `tests/test_partners_e2e.py`, with the agent commands run in-process as an activated agent runs them (`tests/agent_helpers.py`), real runners and `tests/fakes/fake_partner.py`. Cover F§10 tests 3–7 and 9–12:
- delegation with partners of the same harness and of another, and the outcome note before `done`;
- a parallel timeout, then a retry, then a takeover;
- a refused `kankan done` from a partner;
- `HOLD` with partners running;
- a partner's usage limit (a second `start` refused; the lead and the `Login` card unchanged);
- a skipped item;
- plain merges and question cards.

Add the entries to `tests/test_acceptance_index.py`. F§10 test 8 (the cache) and the fork behaviour are the manual checks of step 1.

## 13. Documentation, requirements and version

- `docs/user-manual.md`:
  - §4.1 and Appendix A: `kankan up partners=` and `kankan partner`;
  - §4.2: the `Partner Agents` card;
  - §5.1: the `Workflow` item;
  - Appendix B: the two settings;
  - §9.2: the `kankan-partners` skill.
- `aispecs/kanban_requirements.md`: the line for the partner reads (T§13).
- `aiknowledge/boardsettings.md`: the two optional cards.
- `aiknowledge/architecture.md`: partner attempts in their own sessions, and the ways they are ended.
- `aispecs/strong-weak_spec_functional.md` and `aispecs/strong-weak_spec_technical.md`: remove the "(not implemented)" mark.
- `kankan/VERSION`: increment.

Then run `.venv/bin/mypy` (exit 0) and the full test suite in parallel.

## Affected files

- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/agentcmds.py`
- `kankan/agents_up.py`
- `kankan/attachments.py`
- `kankan/boardconfig.py`
- `kankan/boardsettings.py`
- `kankan/checklists.py`
- `kankan/cli.py`
- `kankan/destroy.py`
- `kankan/diag.py`
- `kankan/instances.py`
- `kankan/instancestate.py`
- `kankan/launcher.py`
- `kankan/limit_reassign.py`
- `kankan/messages.py`
- `kankan/partners.py`
- `kankan/procutil.py`
- `kankan/settings_setup.py`
- `kankan/skills/kankan-implementation/SKILL.md`
- `kankan/skills/kankan-partners/LOADER.md`
- `kankan/skills/kankan-partners/SKILL.md`
- `kankan/skills/kankan-workflow/SKILL.md`
- `kankan/statusline.py`
- `kankan/stopall.py`
- `kankan/tune.py`
- `kankan.tune/config.properties`
- `kankan.tune/readme.md`
- `kankan.tune/skills-extend/kankan-partners/readme.md`
- `kankan.tune/skills-override/kankan-partners/readme.md`
- `tests/fakes/fake_partner.py`
- `tests/partner_helpers.py`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_board_version.py`
- `tests/test_checklists.py`
- `tests/test_doctor.py`
- `tests/test_effective_skills.py`
- `tests/test_instances.py`
- `tests/test_launcher_resume.py`
- `tests/test_normalize.py`
- `tests/test_packaging.py`
- `tests/test_partner_ending.py`
- `tests/test_partner_runner.py`
- `tests/test_partners.py`
- `tests/test_partners_e2e.py`
- `tests/test_phase_settings.py`
- `tests/test_skill_files.py`
- `tests/test_statusline.py`
- `tests/test_task_json.py`
- `tests/test_tune_settings.py`
- `tests/test_up.py`
- `tests/test_limit_reassign.py`
- `tests/test_stop_start.py`
- `aiknowledge/architecture.md`
- `aiknowledge/boardsettings.md`
- `aispecs/kanban_requirements.md`
- `aispecs/strong-weak_spec_functional.md`
- `aispecs/strong-weak_spec_technical.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
