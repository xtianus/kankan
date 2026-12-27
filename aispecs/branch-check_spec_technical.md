# Phase check, and the version increment of this repository — technical specification (not implemented)

Implements the [functional specification](branch-check_spec_functional.md) (`F§`). It has two independent parts: the phase check, which is kankan's and serves any project (§1–§6), and the script of this repository (§7).

## 1. Overview

A new module, `kankan/phasecheck.py`, runs the project's command and turns its result into an answer for the agent. The commands that end a phase call it: `kankan done` in analysis, implementation and review, `kankan sync` and `kankan integrate` in integration. A refusal is an ordinary `needs_action` ([skills T§7](workflowskills_spec_technical.md#7-statuses)): the command changes nothing on the card and the agent acts on the message. There is no new agent command, no new status and no new state.

`phasecheck` imports `agentcmds` and `integrate` at its top. These two import `phasecheck` inside the functions that use it, as `agentcmds.done` already does with `integrate`, because `integrate` imports `agentcmds`.

## 2. The setting

`phase_check_command`, in the section `Tests` after `release_prepare_command`: text, `shell command; empty: none`, default empty, not local. Its description in `messages.TUNE_DESCRIPTIONS` says that the command runs at the end of every phase of a card and stops the card when it fails. No code is needed for reading it: `project.settings` reads the files of the main checkout when the agent's command starts, so a change applies to the next command (F§2.1).

The time limit is the constant `phasecheck.TIME_LIMIT`, 120 seconds.

## 3. Running the command

`phasecheck.run(ctx)` does the following, without the project lock ([workflow T§3.4](workflow_spec_technical.md#34-locks)):

1. returns at once when the setting is empty or blank, or when `ctx.rerun` is true. A rerun means that the first run of the same agent command already moved the card: its phase ended with the check passed, and the worktree may be detached;
2. requires a clean worktree (`agentcmds.require_clean`) and records the activity (`agentcmds.record_activity`);
3. runs the command with `integrate.run_command` in the agent's worktree: `bash -c`, its own process group, input from `/dev/null`, output to a file, the group killed at the end, the last 4,000 characters kept;
4. logs `phase_check` with the phase, `ok`, `timed_out` and the exit code;
5. raises the refusal of [§5](#5-the-refusal) when the command failed or ran out of time;
6. requires a clean worktree again. What a passing command left behind gives the existing message that names the files.

**Environment.** `integrate.run_command` gets an optional `env` parameter, passed to `Popen`; without it the environment is inherited, as now, so its other callers do not change. The phase check passes the agent's environment plus:

| Variable | Value |
|---|---|
| `KANKAN_PHASE` | `ctx.phase`: `analysis`, `impl`, `review` or `integration` |
| `KANKAN_INTEGRATION_BRANCH` | `integrate.integration_branch(ctx)`, the branch name without `refs/heads/` |
| `KANKAN_MAIN_CHECKOUT` | `project.main_checkout`, an absolute path |

These names and the working directory are the contract with the projects' commands. The user manual documents them.

## 4. Where it is called

| Agent command | Place | Condition |
|---|---|---|
| `done` in analysis (`analysis_done`) | after the preview of the outcome and before the dependencies are read, so before the lock and the upload | the hand-over ends the analysis, see below |
| `done` in implementation (`impl_done`) | after the checks for commits and for a pending plan step, before the lock | always, `--skip-review` included; `done --plan` never reaches it |
| `done` in review (`review_done`) | after `_check_review_head`, which is repeated after the command; before the lock | always; `changes` never calls it |
| `sync` | after `synced_with` is recorded | `ctx.phase == "integration"`; not for a merge request in implementation, whose phase has not ended |
| `integrate` | before the board snapshot and the lock | see below |

`tests-failed`, `verify`, `block`, `yield`, `fail`, `question` and the commands of question cards do not call it. Neither does `kankan done` in integration, which only closes a merge already made.

**Analysis.** The pure function `analysis.ends_analysis(before, result, options)` says whether a hand-over is the last one. `before` is the step before the command, and `result` is what `hand_over` or `bare_done` answered.

- A hand-over whose last effect is `Complete` ends the analysis.
- A hand-over whose last effect is `RequestApproval` ends it when `on_tick` on the resulting progress gives `Complete`, which means that no other file is selected. A revision handed over again at this step gives the same answer, so it is checked again.
- A bare `done` ends it at `classify`, when every file is skipped. At `complete` the check does not run: the last file already passed it.

The approval's tick, handled by the launcher or the dispatcher, does not call the check (F§2.2). The answer is computed once, before the lock. A skip item ticked while the command runs can therefore complete an analysis without a check, like one ticked during an approval; this is accepted.

**Synchronization.** The check runs at every successful `sync`, also when there was nothing to merge. After conflicts, the integrator commits the resolution and runs `kankan sync` again ([§6](#6-skills)): this merges nothing unless the integration branch moved, and runs the check. The merge commit and `synced_with` stay after a refusal.

**Merge.** `integrate` runs the check only when the merge can go ahead: the record's stage is not `done`, `<hash>` is the tip of the card branch, no merge is in progress, the tip of the integration branch is an ancestor of `<hash>`, and `<hash>` is not already in the integration branch. In all other cases it goes on to the existing code, which returns the merge already made, repairs a crash, or refuses with its own message. When the integration branch moves while the command runs, the existing check under the lock answers `main_moved`, so a merge is always made onto the tip that was checked.

The checks under the lock do not change. A `HOLD`, a user move or a lost lease during the command is found there.

## 5. The refusal

`KankanError(Status.NEEDS_ACTION)` with the message `PHASE_CHECK_REFUSED`: the phase, how the command ended (exit code, or stopped after 120 seconds), its output, and what to do. The data has `phase_check` (`phase`, `exit_code`, `timed_out`) and `output_tail`, as other command failures do. When the command printed nothing, the message says so.

What to do is one text for each phase, in `messages.PHASE_CHECK_NEXT`:

| Phase | Text |
|---|---|
| `analysis`, `impl` | correct the branch with a new commit, without rewriting the earlier ones, and run the same command again |
| `review` | change nothing on the branch: report the refusal as an objection with `kankan changes --file <report>` |
| `integration` | make a small and safe correction in a new commit and start again from `kankan sync`; when it is implementation work, return the card with `kankan tests-failed --file <summary>` |

Every text ends by saying that `kankan fail` is for a command that is itself broken.

An answer from `sync` with the data key `conflicts` still means a conflict. A refusal never has that key.

## 6. Skills

- **`kankan-workflow`:** a short section "Phase check". `done`, `sync` and `integrate` can run the project's own check for up to 2 minutes, so they need a command time limit of at least 3 minutes. A refusal is a `needs_action` whose message gives the reason. `kankan fail` is for a broken check, in integration too.
- **`kankan-analysis`:** the last hand-over can be refused; correct, commit and hand over again.
- **`kankan-implementation`:** step 8 says that a refusal is answered with a new commit and the same `done`. The merge-request section says that a merge stays plain when the only commit added satisfies the check, so it is declared again with `--skip-review`. A commit that only satisfies the check, such as a version increment, needs no new team review or test run.
- **`kankan-review`:** a refused `done` becomes an objection of the report, with the check's output. It is rated `Likelihood: certain` and `Effects: serious`, because the implementer skips low-rated objections by rule ([review-skip F](review-skip_spec_functional.md)) and the card could not go on without the correction.
- **`kankan-integration`:** in step 1, after committing resolved conflicts, run `kankan sync` again. A refusal of `sync` or `integrate` is answered as in [§5](#5-the-refusal), with every correction followed by a new start from step 1. The sentence that allows `kankan fail` in one case names the broken check as a second one.

## 7. The script of this repository

`kankan.tune/check-version.py`, standard library only, in no package: kankan's checks of `kankan.tune` ignore it, and it changes nothing in the installed program. The setting in `kankan.tune/config.properties`:

```
phase_check_command=python3 -I "$KANKAN_MAIN_CHECKOUT/kankan.tune/check-version.py"
```

`-I` keeps Python from importing modules out of the card's worktree. The integration branch comes from the first argument or, without one, from `KANKAN_INTEGRATION_BRANCH`, so an agent or the user can run the script by hand. It exits 0 at once when `KANKAN_PHASE` is `analysis` or `review`.

**Terms.** The *program* is the pathspecs `kankan` and `pyproject.toml`. The *version* of a commit is `kankan/VERSION` in it, three decimal numbers separated by dots, compared as integers. A missing or invalid version is lower than any valid one. Versions are read once for each commit.

**Steps**, on the current directory's `HEAD`:

1. `start` is `git merge-base refs/heads/<integration branch> HEAD`.
2. When `git diff --quiet <start> HEAD -- <program>` finds no difference, exit 0 (rule 1).
3. An invalid version at `HEAD` gives the message about the version and exits 1.
4. The commits of `git rev-list --topo-order --parents refs/heads/<integration branch>..HEAD` are visited, children before parents. A commit that is covered, or whose version is higher than those of all its parents, makes its parents covered. Any other commit is at fault when it has fewer than two parents and `git diff-tree --root` finds that it changes the program (rule 3).
5. When a commit is at fault, or the version at `HEAD` is not higher than at `start` (rule 2), it prints the message of F§3.2 and exits 1. The commits are listed oldest first. The remedy comes last, because kankan keeps the end of a long output.

A Git command that fails prints its error and exits 2, which kankan reports as a refusal like any other.

The rule was tried as a prototype on the last 80 merges of `kankan-agents`: it refused 10, and the run took a few seconds.

## 8. Changes to the current specification

- [workflow F§6.2, F§6.5, F§6.6, F§6.7 and F§9.1](workflow_spec_functional.md): a sentence each with the reference to F§2.2.
- [workflow T§7.3, T§8.3, T§9, T§10.1 and T§10.4](workflow_spec_technical.md): the reference to [§4](#4-where-it-is-called).
- [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization) and [ops T§2.5](workflowops_spec_technical.md): the key. [ops F§9.2](workflowops_spec_functional.md#92-version): the version is checked by the phase check of this repository.
- [skills F§3.1–§3.5](workflowskills_spec_functional.md#3-skill-contents) and [skills T§4.1–T§4.5](workflowskills_spec_technical.md#4-skill-contents): the reference to [§6](#6-skills).
- `AGENTS.md`, last rule: the wording of F§3.1, that kankan checks it, that reviewers and teammates do not report a missing increment, and how to run the script by hand. `aiknowledge/project.md` repeats the rule and follows it.
- `docs/user-manual.md`: §9.3 describes the check, its three variables and what a refusal does; Appendix B gets the row of the setting. `docs/developer-manual.md` §4 names the script.
- The board requirements do not change: there is no new call to Trello.

## 9. Test strategy

**`tests/test_phase_check.py`**, with the fake board and the agent helpers of the other phase tests. The command writes the three variables to a file or fails while a file exists, so one project can go from refusal to pass.

- Each row of the table of [§4](#4-where-it-is-called) with a passing and a refusing command: the card's list, comments, labels, attachments, holder and counters after a refusal are those before it, and the same command succeeds after a new commit.
- The places where it must not run: `done --plan`, `changes`, `tests-failed`, question cards, a hand-over that is not the last, an approval's tick, `sync` of a merge request in implementation, a rerun after a crash, `integrate` repeated after its merge and its repair after a crash.
- Several synchronizations in one task, each checked; a merge request that changes no file; a card that changes only documentation.
- The integration branch moved by the command itself while `integrate` runs: `main_moved` and no merge.
- The time limit, with the constant lowered: the refusal says so and no process is left.
- A command that leaves a file; one that prints nothing; one changed between two agent commands.

**`tests/test_analysis_steps.py`**: `ends_analysis` for every combination of selected files and approvals.

**`tests/test_check_version.py`** runs the script on small repositories, one for each case of F§5 tests 15 to 23, plus: a merge that takes over the higher version, a merge that raises above both sides, `0.3.10` after `0.3.9`, an invalid version on the integration branch, and a failing Git command. One test reads the setting in this repository's `config.properties` and runs that very command from a path with a space.

**Existing tests:** `test_tune_settings.py` (the key, its default and the number of keys), `test_acceptance_index.py` (the 23 scenarios of F§5 and the manual's table), `test_skill_texts.py` (the passages of [§6](#6-skills), the ratings in review among them), `test_integrate.py` (`run_command` with and without `env`).
