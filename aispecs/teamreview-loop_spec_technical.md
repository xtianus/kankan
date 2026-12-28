# Team review loop before the Review phase — technical specification

Implements [teamreview-loop F§1–§9](teamreview-loop_spec_functional.md). It changes [skills T§4.3](workflowskills_spec_technical.md#43-kankan-implementation) step 3, [skills T§5.2](workflowskills_spec_technical.md#52-commands) (`teamreview`), [skills T§6](workflowskills_spec_technical.md#6-the-task) (`workflow`) and [skills T§9](workflowskills_spec_technical.md#9-team-review), and extends the session cleanup of [partner-continue T§6](partner-continue_spec_technical.md#6-session-cleanup-and-teardown-fencing). [devin-teamreview T§3](devin-teamreview_spec_technical.md#3-the-rounds-instruction) (the round's instruction) stays in force for analysis.

## 1. Evidence

Observed on 2026-12-27 with Claude Code 2.1.358 and Codex 0.180.0, in a detached Git worktree that was removed and created again at the same path, with another commit, between the two requests (as `_snapshot` does for every round):

- **Claude Code.** `claude -p --session-id <uuid> … --permission-mode plan --disallowedTools Edit,Write,NotebookEdit`, then `claude -p --resume <uuid>` with the same options, continues the conversation: it remembered the first request, read the file's new content and wrote nothing. The transcript is in the projects folder named after the worktree's path, as for partners.
- **Codex.** `codex exec resume` has no `--sandbox` option, but `codex exec --sandbox read-only resume <thread> …` is accepted and a `touch` is refused as read-only. The resumed thread was read-only also without the option, on a machine whose `config.toml` has `sandbox_mode = "danger-full-access"`. The option is given all the same, so that the protection does not depend on what the thread saved.
- **Codex, old content.** In its first continuation Codex answered with the file's old content without reading it again. The request of a check must therefore say that the files have changed (§5).
- **The wrapper of §4**, tried as a sketch under `timeout 1`: Bash without a trap ends on the `SIGTERM` that `timeout` sends to the process group, also when its child catches the signal and exits with 0. No `exit` file was written and no process was left.
- **Devin.** Its team review command is its partner command without `--export`, whose continuation with `-r` is already established ([partner-continue T§1](partner-continue_spec_technical.md#1-overview-and-observed-cli-evidence)). It was not run again.

## 2. Adapters

Two new command templates in `Adapter` and `adapters_default.json`, both empty when missing:

| Key | Use | Required placeholders | Optional, at most once each |
|---|---|---|---|
| `teamreview_keep` | the first request of a conversation that can be continued | `{model}`, `{effort}` | `{report}`, `{partner_session}`, `{export}` |
| `teamreview_continue` | a further request in it | `{model}`, `{effort}`, `{session}` | `{report}`, `{export}` |

`{effort}` is required as for the other templates (`_required`). The optional placeholders mean what they mean for partners. `teamreview_keep` needs a `teamreview` template and `teamreview_continue` needs a `teamreview_keep`. The placeholder checks share a helper with `_check_partner`; the full-access check of partners does not apply. Shipped values:

- **Claude Code:** `claude -p --session-id {partner_session} --model {model} --effort {effort} --permission-mode plan --disallowedTools Edit,Write,NotebookEdit`, and the same with `--resume {session}` in place of `--session-id {partner_session}`. `--disallowedTools` stays last, since it takes several values.
- **Codex:** `codex exec --sandbox read-only --skip-git-repo-check --color never --model {model} -c model_reasoning_effort="{effort}" --json --output-last-message {report} -`, and `codex exec --sandbox read-only resume {session} --skip-git-repo-check --model {model} -c model_reasoning_effort="{effort}" --json --output-last-message {report} -`.
- **Devin:** the values of `partner` and `partner_continue`.

`teamreview` keeps its values: analysis uses it, and so does an implementation round for a harness without `teamreview_keep`.

**Overrides.** In `_merged`, within one override layer: setting `teamreview` sets each of the two other keys that the layer does not give to `[]`, and setting `teamreview_keep` does the same to `teamreview_continue`. A layer that gives `teamreview` and `teamreview_continue` without `teamreview_keep` is therefore refused by the validation. The keys a layer does not touch keep the value of the layers below, as for every other key. So a user's own team review command is the one that runs in every round ([F§8](teamreview-loop_spec_functional.md#8-kept-conversations)).

## 3. The command

`kankan teamreview [--file <prompt>] [--round <n>] [--fixes <prompt>] [--check <conversation>=<prompt>]… --json`

`--check` can be repeated. In analysis the three new options are a `usage_error`, and the command is unchanged. In implementation, without `--file` in round 1, it also behaves as today: it lists bare commands and records nothing.

**Rounds allowed.** `reviewloop.max_rounds(record)` is 1 when `returns(record) > 0`, else 3 (`MAX_ROUNDS`). `returns` is `record.review_seq + max(record.test_failure_seq, record.test_failures)`. `test_failure_seq` is a new field of the card record ([workflow T§3.2](workflow_spec_technical.md#32-card-records)), 0 by default, that `integrate._return_card` raises together with `test_failures` and nothing resets, like `review_seq`: `test_failures` alone returns to 0 when a card leaves `Blocked`. The `max` covers records written before the field existed. `kankan task` gives the number of rounds allowed in implementation as `workflow.teamreview_rounds`, `null` when `workflow.teamreview` is false.

**Checks of the options**, before the snapshot is made:

| Condition | Result |
|---|---|
| `--round` above the rounds allowed | `needs_action`, `TEAMREVIEW_LIMIT` with the number of rounds |
| `--round` below 1, or more than one past the last recorded round | `usage_error` |
| `--file` with `--round` 2 or 3 | `usage_error`: a new look reuses the request of round 1 (§5) |
| `--check` in round 1; `--fixes` when three rounds are allowed, or without `--file` | `usage_error` |
| `--check` naming a conversation without a request in the previous round, or twice the same one | `usage_error` |
| a prompt that cannot be read | `needs_action`, as today, naming the path |

`--round` is 1 by default. Giving the number of a recorded round again repeats it, for example after an interrupted command: that round and the later ones are dropped from the record, while the conversations begun in them stay in it only to be deleted (§6). Every call in implementation that replaces the snapshot first withdraws all requests (§4, §5) and ends the teammates still running, so that a command of an earlier call does not run, whether the new call succeeds, fails or is skipped. When a request of a dropped round was not withdrawn by kankan, it had started, and its conversation may hold an exchange that is no longer part of the loop: it is marked `discarded` and not continued. A withdrawn request does not mark its conversation, so a repeat after a failure, a skip or a killed command can still continue it.

**Who is asked.** `available` below is the list `teammates()` computes today, in the order of `boardsettings.teammates`.

When `available` is empty in round 1, the round is skipped before any choice.

- **Round 1 without `--fixes`:** all of `available`, role `new`. This also holds for a card that comes back when the skill in use is an override that knows nothing of `--fixes`.
- **Round 1 with `--fixes`:** with `k = returns(record)` and `m = len(available)`, `available[(k - 1) % m]` gets the `--fixes` request, role `fixes`, and `available[k % m]` the `--file` request, role `new`.
- **Rounds 2 and 3:** each `--check` conversation that can be continued, role `check`, and one of `available`, role `new`: the minimum of (whether the teammate's last recorded request has no answer, its `new` requests from round 2 on, its position).

`unavailable()` looks for the executable of the command that a new conversation of the loop runs (`teamreview_keep`, else `teamreview`), and in analysis for that of `teamreview`. The executable is looked up with the template's first argument expanded (`adapters.template_program`), as it will be run. A conversation can be continued when its type is still selected on the card, with the same model and effort, `unavailable()` gives no reason, `teamreview_continue` is not empty and its executable is found, its last request was answered, its session is known (§4) and not marked `session_deleted`, and it is not `discarded`. Otherwise it goes in `not_continued` with the reason. `skipped` is set, as today, when nobody at all can be asked or the skip item is ticked.

**Result.** The fields of today, plus:

- `round` and `max_rounds` (both `null` in analysis and for a round 1 without `--file`);
- in each teammate, `role` and `conversation` (its number in the loop, `null` when nothing is recorded);
- `not_continued`: a list of `{conversation, type, reason}`.

The command logs `teamreview_round` with the round, and the types and roles asked. The round is already recorded then, so a log that cannot be written does not fail it.

## 4. The record and the wrapper

New module `kankan/reviewloop.py` holds the record, the choice of who is asked and the deletion. `teamreview.py` keeps the snapshot, the availability and `prepare`, which calls it.

**Where.** `<gcd>/kankan/partners/<instance>/<task_id>/teamreview/`: in the task's folder of the partners, whose functions look only at entries with a numeric name. It belongs to one task, so a new task starts a new loop.

- `loop.json`: `rounds` (for each, its requests: conversation, role and folder number; and, for round 1, `request`: the folder that holds `request.md`) and `conversations` (number, first request folder, `type`, `harness`, `model`, `effort`, `worktree` (the snapshot's path), `session`, `lead_session`, `session_store`, `store_set`: whether the store's variable was set, `session_deleted`, `discarded`, and `kept`: whether the command came from `teamreview_keep`; without it no session is looked for).
- `<k>/`: one request, numbered from 1 through the whole loop, with `prompt.md` (instruction and request, then for the first request of a Devin conversation a line that names the folder, [card-cost T§5.1](card-cost_spec_technical.md#51-the-loop-of-an-implementation)), `started` once it ran or was withdrawn, holding a folder `withdrawn` when kankan withdrew it, and, written when it runs, `output.log`, `report.md`, `export.json` and `exit`. One folder of round 1 also holds `request.md`, the `--file` request without the round's instruction: `loop.json` names that folder, so the round and its request are published by one write. Neither folder numbers nor conversation numbers are used again: a repeated round gets new ones, and the folders of the dropped one stay until the task ends.

kankan and the wrapper create files with mode `0o600` and folders with `0o700`; `report.md` and `export.json`, which the harness writes, are protected by their folder.

**The wrapper.** `kankan/scripts/teamreview-keep.sh <request folder> <answer file> -- <command> [argument …]` runs the command with `prompt.md` on its standard input and its output and errors in `output.log`. The answer file is `report.md` for a template with `{report}`, whose `output.log` holds events also without an answer, else `output.log`. The wrapper's code is the command's, or 1 when the command succeeded but the answer file is missing or blank. It prints the answer file when it is not empty, else `output.log`, then writes the code to `exit` and exits with it, which is therefore what tells the implementer whether the teammate answered. When the printing, or writing or renaming `exit`, fails, a code of 0 becomes 1 and the wrapper says on its standard error that there is no answer because it could not be delivered or recorded; another code is kept. So `exit` holds 0 only for an answer that was delivered. A directory at the path of `exit` makes the renaming fail (`mv -T`). The command keeps the caller's umask. It sets no trap, so a request that was stopped, also while its answer is printed, has no `exit` file (§1).

**A request runs once.** The wrapper first executes itself again with `KANKAN_TEAMREVIEW_DIR=<request folder>` in its environment, which marks its process and the teammate's (§6): `/proc/<pid>/environ` shows only the environment a process started with. It then creates the folder `started` in the request folder and refuses to run when it exists already, or when the task has its `.ended` fence. kankan withdraws a request by creating the same folder and then `started/withdrawn`, which the wrapper never creates; a withdrawal interrupted between the two counts as a start. Since the wrapper marks itself before it claims the request, and the deletion claims the requests before it looks for marked processes, a request that starts during the deletion is either refused or found. The agent runs it like today's commands, under `timeout`. `argv` is `["bash", <wrapper>, <folder>, <answer file>, "--", *template]`, with `env` before the template for Claude Code and Codex conversations that are kept (below). A harness without `teamreview_keep` uses the wrapper too, with its `teamreview` template, so that its answer is recorded.

A request is **answered** when `exit` holds 0.

**The session.** For a template with `{partner_session}` kankan generates the UUID and records it before the command is given out. Otherwise it is read from the conversation's first request, answered or not, when a check or the deletion needs it: from `export.json` (`session_id`) for a template with `{export}`, and from the `thread.started` event of `output.log` for Codex (`partners.extract_codex_thread_id`). It must match `partners.SESSION_ID` and differ from the caller's own conversation (the adapter's `session_env`, recorded as `lead_session`). Without a session the conversation is `not kept`. One whose request was not answered raised no findings, so it is never continued, but its session is still deleted. `session_store` comes from `partners.resolve_store` in the environment of the command. Every request of the conversation, the first included, uses that store whatever the environment it runs in: its command starts with `env <variable>=<store>`, or with `env -u <variable>` when the variable was not set, because Claude Code looks for its settings file elsewhere when the variable names the default folder. The helpers used by both modules lose their leading underscore.

## 5. Requests

- **New look and fixes:** `TEAMREVIEW_PREAMBLE`, unchanged, then the request.
- **Check:** `TEAMREVIEW_CHECK_PREAMBLE`, then the `--check` request. It says that this continues the teammate's own review, that the copy of the repository has been replaced by the current state of the change, that files read before may differ and must be read again before judging, and then the rules and time budget of `TEAMREVIEW_PREAMBLE`, through a shared text.
- **Rounds 2 and 3, new look:** kankan uses the `request.md` of round 1 (§4). The snapshot adds the new files it copies to its index, so that `git diff <integration_branch>`, which the request names, shows them also when the author has not committed them. The caller cannot change it, so it cannot reveal what was found. The branch's history can still show commits that name earlier fixes; that is accepted.

**Order in `prepare`** for an implementation call with a request, under the snapshot lock: card and lease check; options and prompts read; under the instance's partner lock, the withdrawal of every request of the loop and the end of the teammates still running, as in §6 (`needs_action` when a process survives, with the snapshot untouched; also for a round 1 without `--file`, which replaces the snapshot too); new snapshot; card and lease check, with the skip item; then, under the instance's partner lock, `partners.check_start_owner` (same task, no `.ended` fence), the marking of the `discarded` conversations, the choice, the request folders and, last, `loop.json` with `atomic_write_json`. An error removes the new folders and the snapshot and leaves `loop.json` as it was; the withdrawn requests stay withdrawn, and the way forward is to run the round again with the same `--round`. The partner lock is taken inside the snapshot lock, never the other way round, and no project lock is held then. A skipped round writes nothing. The combined prompt in the snapshot's Git directory is written only for the calls that behave as today.

## 6. Deleting the conversations

`partners.delete_task_sessions` also calls `reviewloop.delete_sessions(<task folder>)`. It first ends the teammates still running, because some callers, such as the launcher's `shutdown`, end the partners before the agent's process tree and a live teammate could write its conversation again. It withdraws every request (§4), and then, for each one, `procutil.drain` ends the processes that `procutil.pids_with_env` finds with its marker, those left by a finished teammate included. When one survives, nothing is deleted and the call reports a failure. Then it finds the sessions not yet known (§4) and runs `partners.delete_session` for every conversation of `loop.json` not yet marked, with the snapshot's path as `worktree`, and marks the deleted ones. A conversation without a session has nothing to delete and is marked too. When the file that would name the session exists but cannot be read, the session is not known to be missing: the conversation stays unmarked for a retry, and a check finds it `not kept`. The result is combined with that of the attempts, so a failed deletion is retried as today. After a login restart within a task, only a failed deletion of the attempts' sessions keeps the fence: a failed one of the loop's conversations is retried at the end of the task and does not stop team review, and a conversation that was not deleted can still be continued. `partners.instances_with_sessions` also counts tasks with conversations not yet marked.

**The snapshot at the end of a task.** `Launcher.end_task` removes the snapshot before it ends the partners. `Launcher.remove_teamreview` therefore first withdraws the task's requests and ends its teammates, under the snapshot lock, with the same function as a new round (§5). When one survives or a request cannot be withdrawn, the snapshot stays, `teamreview_removal_deferred` is logged and the task ends all the same; the next replacement, task end or repair of the worktrees removes it.

All the paths that end partners' sessions therefore cover the teammates' ones without new calls: the end of a task, a restarted launcher, an immediate stop, recovery, a login restart within a task (whose later checks find the conversation `not kept`), `reconcile --fix`, `destroy` and the retirement of a stalled agent. Devin's sessions are marked but stay in its store ([F§8](teamreview-loop_spec_functional.md#8-kept-conversations)).

## 7. Skills

**`kankan-teamreview`.** "One round per document" becomes the rule of analysis. The common steps (request, running the `argv` in parallel with `timeout`, judging) stay. A new section for implementation says:

1. Read `workflow.teamreview_rounds`. The request asks for the effects of each finding (`minor`, `moderate`, `serious`, `critical`) besides its place and suggested change, reviews the whole change (`git diff <integration_branch>`) and never mentions earlier reviews.
2. **3:** round 1 with `--file`. Judge and fix. While the round brought a new valid finding above minor and fewer than 3 rounds are done, write one request per conversation that raised findings (for each finding: its number, what was done and where, or the reason for refusing or leaving it) and run `kankan teamreview --round <n> --check <conversation>=<file> … --json`. The request asks the teammate to number each fix it finds wrong or incomplete, each refusal it contests and each other problem, with its effects.
3. **1:** when there are uncommitted changes, or commits made after the card came back (later than the reviewer's newest `Review passes:` comment, since `kankan changes` posts none, or than the comment about the test failure), one round with `--file` and `--fixes`. The `--fixes` request holds the text of the report or test failure, not its path (it is outside the teammate's folder, where Claude Code may not be allowed to read), and the answer to each objection, or, when none is waiting for an answer (a later merge request), what was changed and why. Otherwise post `Team review outcome: no round, nothing changed on the branch`.
4. Definitions of new and valid, the implementer's rating, the ends of the loop, and what each missing answer means, as [F§3](teamreview-loop_spec_functional.md#3-the-loop) and [F§5](teamreview-loop_spec_functional.md#5-when-something-goes-wrong).
5. One comment at the end in the format of [F§6](teamreview-loop_spec_functional.md#6-the-comment); on `HOLD`, the comment of the rounds done before `kankan yield`.

**`kankan-implementation`.** Step 7 says to run the team review loop, or the single round on a card that came back. Step 8 is unchanged: fixes need not be committed between rounds, because the snapshot includes uncommitted work, and the tests run once after the loop. When `workflow.partners` is true, no partner attempt is active when a round starts, as today, and fixes between rounds may be delegated.

**`kankan-workflow`.** `teamreview_rounds` joins the `workflow` row of the task table. `kankan-analysis` and `kankan-partners` do not change.

## 8. Documentation

- `docs/user-manual.md` §4.2: the loop, the single round of a returning card, its cost and time, the kept conversations; the two adapter keys where the adapter override is described.
- `docs/developer-manual.md` §3.5: a live check with each harness of the run that a round 2 continues a conversation, that Claude Code and Codex stay read-only, and that the sessions are gone after the task.
- `docs/adapter-notes.md`: the evidence of §1. `aiknowledge/architecture.md`: the `teamreview.prepare` note.
- `aispecs/kanban_requirements.md` does not change: there is no new board call. `kankan/VERSION` is incremented.

## 9. Test strategy

Local tests with fake harnesses, no live run:

- **Adapters:** the shipped templates (read-only options, `--disallowedTools` last, no `--ephemeral` or `--no-session-persistence` in the kept ones, analysis templates unchanged); validation of each placeholder rule and dependency; every combination of the three keys in one override layer, an empty `teamreview_keep` included, and a later layer that changes one of them.
- **Command:** every row of the table of §3; the default round; a repeated round; who is asked in rounds 1, 2 and 3 with one, two and three teammates, after a missing answer, and for a card that comes back once and twice, also after it left `Blocked`; nobody available, with and without `--fixes`; the result of a round 2, which has no `--file`; `not_continued` for each reason; the skip item ticked between rounds; analysis results and prompts as before.
- **Wrapper:** exit code, report or output printed, prompt bytes unchanged, stopped by `timeout` while its child runs and while its child catches the signal (no `exit` file, no process left), names with spaces, an empty report with a full `output.log` (code 1, not answered), a second run and a withdrawn request (refused), an `exit` that cannot be written and an output that cannot be printed (not answered, the command's own failure code kept), a directory at `exit`, the marker in the wrapper's own environment before the claim.
- **Requests:** files `0o600` and folders `0o700`; a new look of round 2 gets exactly the bytes of round 1; a check gets its instruction and its own request.
- **Sessions:** the id for each of the three ways; a Codex output without the event; the caller's own session refused; deletion after a loop of one round and after a request stopped at the time limit, at the task's end, by an immediate stop while a teammate runs and by `reconcile --fix`; a failed deletion retried; an identifier that cannot be read, retried; a conversation without a session not retried for ever; a dropped round's conversations deleted; a check asked after a login restart is `not kept`.
- **Repeated round:** a check already started makes its conversation `discarded`; one never started is withdrawn and its conversation continued, also after the record could not be written, a skipped repeat or a command killed after the withdrawal; an old command is refused while the new snapshot is prepared; a teammate still running is ended before it, and one that survives leaves the snapshot in place; the same two at the end of a task, through the launcher.
- **Failure:** an `OSError` while writing a request leaves `loop.json` and no new folder; a task ended meanwhile is refused; an audit entry that cannot be written leaves the round usable.
- **Task data and skills:** `teamreview_rounds` in each case; the skill texts hold the commands, the comment format and the ends of the loop.
- **Acceptance index:** the 12 tests of [F§9](teamreview-loop_spec_functional.md#9-acceptance-tests), added to `tests/test_acceptance_index.py`. Tests about what the implementer judges or writes are traced to the skill texts.
