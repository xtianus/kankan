# Implementation plan: tokens used by a card

**Specifications:**
- Functional: [`aispecs/card-cost_spec_functional.md`](../aispecs/card-cost_spec_functional.md)
- Technical: [`aispecs/card-cost_spec_technical.md`](../aispecs/card-cost_spec_technical.md)

F§ and T§ below refer to these two files.

## Integration branch check

Checked against `kankan-agents` at `943b0a8` (version 0.3.44), which is merged into the card branch. The call points of T§3.3 and the single deletion of finished records in `cards._complete` (T§7.1) are as described. What changed since the first check:

- **Team review loop.** Implementation rounds keep their conversations under known sessions, in `loop.json`, and `partners.delete_task_sessions` deletes them. They are counted there (T§5.1). The recording of rounds by folder and time (T§5.2) remains for analysis.
- **Renamed helpers.** `resolve_store`, `owned_session`, `has_placeholder` and `extract_codex_thread_id` are public in `partners`, and `reviewloop` uses them.
- **Dispatcher.** `force_start` and `reserve_reports` follow `dependency_reports`. The step `costs` comes after them, before `idle`.
- **Found while checking.** The snapshot folder is the same for the next card of an instance, so the readers leave out sessions started after the window (T§2.1).
- **Version check.** `kankan done` runs `kankan.tune/check-version.py`, which requires a version above that of the integration branch.

## Order

Steps 1 to 3 do not depend on each other. Step 4 needs 1 and 2, step 5 needs 3 and 4, step 6 needs 4. Write the tests of each step with it. Commit after each step, and increment `kankan/VERSION` in each commit that changes the installed program.

## Steps

### 1. Readers

- Add `kankan/tokenusage.py` with `Counts`, `Session`, `store`, `sessions` and `by_id` (T§2). Move `SESSION_STORES` and `_resolve_store` there from `kankan/partners.py`, which imports them.
- Check the result once, read-only, against the real records of one finished holding of each harness on this computer: the totals must equal those of a separate count that follows T§2. Do not commit any of these records.
- **Files:** `kankan/tokenusage.py`, `kankan/partners.py`, `kankan/VERSION` (in every step from here on), `tests/test_tokenusage.py`.

### 2. Ledger and report

- Add `kankan/costs.py`: the ledger with its lock and pending files, `guard`, `begin`, `end`, `stop_others`, `finish`, `record_round`, `count_attempt`, `earlier_work` (T§3, §4, §5), and the pure `report`, `short_number` and rendering (T§7.3).
- Add the texts to `kankan/messages.py`, with `COST_FILE = "card-cost.md"`.
- **Files:** `kankan/costs.py`, `kankan/messages.py`, `tests/test_costs.py`.

### 3. Teammates keep their conversation until it is counted

- Add `teamreview_unsaved` to `Adapter`, its validation and the shipped values, and the function that removes these arguments from a command. `releasefind` keeps them, and so do the commands of the team review until step 4, which removes them when the round is recorded (T§5.2).
- Before relying on it, run one minimal read-only teammate of Claude Code and one of Codex without the arguments, check that the records appear for the working folder, and delete these two sessions.
- **Files:** `kankan/adapters.py`, `kankan/adapters_default.json`, `kankan/teamreview.py`, `tests/test_adapters_v2.py`, `tests/test_teamreview.py`, `tests/test_release_find.py`.

### 4. Record the work and settle it

- Launcher: the calls of the table in T§3.3. `give_back` passes `worked=False` through `end_task`.
- `qa_answer.make_task`: the change of row after the transaction.
- Partners: `row` in the attempt, its entry at the start, the count at the end of the runner and before deletion (T§4).
- `reviewloop`: the new fields of `loop.json`, the entries at the start of a round and the count before the deletion (T§5.1).
- `teamreview.prepare`: the round outside the loop, then the commands without the unsaved arguments (T§5.2). The deletion of the sessions belongs in the same commit: without it, conversations would be left behind.
- `cards._complete` and `unheld._question_impl`: the finish (T§7.1).
- Dispatcher: the step `costs`, with settling and deletion (T§6).
- `kankan destroy`: the pending rounds (T§5.2).
- **Files:** `kankan/launcher.py`, `kankan/qa_answer.py`, `kankan/partners.py`, `kankan/reviewloop.py`, `kankan/teamreview.py`, `kankan/cards.py`, `kankan/unheld.py`, `kankan/dispatcher.py`, `kankan/destroy.py`, `kankan/costs.py`, `tests/fakes/fake_partner.py`, `tests/partner_helpers.py`, `tests/test_costs.py`, `tests/test_launcher_activation.py`, `tests/test_launcher_resume.py`, `tests/test_launcher_stop.py`, `tests/test_limit_reassign.py`, `tests/test_partner_runner.py`, `tests/test_partner_ending.py`, `tests/test_teamreview.py`, `tests/test_teamreview_loop.py`, `tests/test_qa_answer.py`, `tests/test_question_cards.py`, `tests/test_dispatcher_cycle.py`, `tests/test_destroy_final.py`.

### 5. File and comment on the finished card

- Split `agentcmds.upload` into the part that needs an agent's context and `replace_upload` (T§7.2).
- Post the file and the comment in the step `costs`, with the crash points of T§11.
- Leave the file out of what agents receive (T§7.4).
- **Files:** `kankan/agentcmds.py`, `kankan/costs.py`, `kankan/attachments.py`, `tests/test_costs_report.py`, `tests/test_agentcmds.py`, `tests/test_attachments.py`.

### 6. `kankan cost`

- Add the command, its help and its JSON form (T§8), with the reading in memory of work in progress.
- **Files:** `kankan/cli.py`, `kankan/costs.py`, `kankan/messages.py`, `tests/test_cost_command.py`, `tests/test_cli_entry.py`.

### 7. Documentation, board requirements and version

- User manual: the comment and the file in section 5.2, the command in Appendix A, the limits of F§7 in short. No references to specifications.
- `docs/adapter-notes.md`: the record formats of T§2 with the harness versions checked. `docs/developer-manual.md`: where the fake records of the tests are.
- `aispecs/kanban_requirements.md` (T§9), in the same commit as the behaviour it describes. Confirm the upload and the comment on an archived card on the live test board; if the board is not available, say so in the handoff.
- `aiknowledge/token-usage.md` (new, listed in the index): which record holds what, and the traps of double counting.
- Drop "(not implemented)" from both specifications. Add the 14 tests of F§8 to `tests/test_acceptance_index.py`.
- **Files:** `docs/user-manual.md`, `docs/adapter-notes.md`, `docs/developer-manual.md`, `aispecs/kanban_requirements.md`, `aispecs/card-cost_spec_functional.md`, `aispecs/card-cost_spec_technical.md`, `aiknowledge/token-usage.md`, `aiknowledge/index.md`, `tests/test_acceptance_index.py`.

### 8. Verification

- Create the worktree's own `.venv` when it is missing, then run `.venv/bin/mypy`.
- Run the tests that the card's workflow allows. For `full`, the whole suite through the suite warden (`kankan suite submit`).
- With a copy of a real ledger folder, or one card on the test board, compare `kankan cost` with the attached file.

## Risks

- **Undocumented formats.** A harness update can change its records. The readers then give `unreadable`, never a silent zero (T§11).
- **Load on the launcher.** Reading long partner records before deletion takes time in `end_task`. The runner has normally counted already, so this happens only after a runner was killed.
- **Unfinished teammates.** A teammate still running when its round is settled is counted only up to that moment. The agent is told to run teammates within its turn, so this should be rare.

## Affected files
- `aiknowledge/index.md`
- `aiknowledge/token-usage.md`
- `aiplans/card-cost_plan.md`
- `aispecs/card-cost_spec_functional.md`
- `aispecs/card-cost_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/agentcmds.py`
- `kankan/attachments.py`
- `kankan/cards.py`
- `kankan/cli.py`
- `kankan/costs.py`
- `kankan/destroy.py`
- `kankan/dispatcher.py`
- `kankan/launcher.py`
- `kankan/messages.py`
- `kankan/partners.py`
- `kankan/qa_answer.py`
- `kankan/reviewloop.py`
- `kankan/teamreview.py`
- `kankan/tokenusage.py`
- `kankan/unheld.py`
- `tests/cost_helpers.py`
- `tests/fakes/fake_partner.py`
- `tests/live/test_trello_live.py`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_agentcmds.py`
- `tests/test_attachments.py`
- `tests/test_cli_entry.py`
- `tests/test_cost_command.py`
- `tests/test_costs.py`
- `tests/test_costs_report.py`
- `tests/test_destroy_final.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_launcher_activation.py`
- `tests/test_launcher_resume.py`
- `tests/test_launcher_stop.py`
- `tests/test_limit_reassign.py`
- `tests/test_partner_ending.py`
- `tests/test_partner_runner.py`
- `tests/test_qa_answer.py`
- `tests/test_question_cards.py`
- `tests/test_release_find.py`
- `tests/test_teamreview.py`
- `tests/test_teamreview_loop.py`
- `tests/test_tokenusage.py`
