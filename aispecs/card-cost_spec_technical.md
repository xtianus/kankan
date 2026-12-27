# Tokens used by a card — technical specification (not implemented)

Implements the [functional specification](card-cost_spec_functional.md). Extends [agents T§5 (the launcher)](workflowagents_spec_technical.md#5-the-launcher), [agents T§6.2 (the dispatch cycle)](workflowagents_spec_technical.md#62-the-dispatch-cycle), [workflow T§5.1 (stages and transitions)](workflow_spec_technical.md#51-stages-and-transitions), [skills T§8 (attachments)](workflowskills_spec_technical.md#8-attachments), [skills T§9.1 (`kankan teamreview`)](workflowskills_spec_technical.md#91-kankan-teamreview), [strong-weak T§6 (partner attempts)](strong-weak_spec_technical.md#61-files) and [operations T§9 (commands)](workflowops_spec_technical.md#9-command-reference).

## 1. Overview

The harnesses already write the usage of every request in their own local records. kankan notes who worked on which card and when, and joins the two:

| Part | Module | Role |
|---|---|---|
| Readers | `kankan/tokenusage.py` (new) | read the records of one harness, without knowing cards |
| Ledger, settling, report | `kankan/costs.py` (new) | one file per card: who worked when, the counts once read, the finishes to report |
| Holdings | `launcher.py`, `qa_answer.py` | begin and end the periods in which an agent works on a card |
| Partners | `partners.py` | count an attempt before its session is deleted |
| Teammates | `cli.py`, `teamreview.py`, `adapters.py` | note each round, and let teammates keep their conversation until it is counted |
| Finish | `cards.py`, `unheld.py` | mark a finished card as due for a report |
| Settling and posting | `dispatcher.py` | the step `costs` |
| Command | `cli.py` | `kankan cost` |

Counting never stops or delays the work on a card. Every call from the launcher, a partner's runner, an agent command or a transition goes through `costs.guard`, which logs `cost_failed` with the operation and the error for a `KankanError`, `OSError`, `ValueError` or `sqlite3.Error`, and returns.

## 2. Reading the harness records

### 2.1 Interface

`tokenusage.py` returns values and writes nothing:

- `Counts`: `input`, `cache_write`, `cache_read`, `output`, each `int` or `None` (not reported). `add` treats `None` as absent: `None + None` is `None`, `None + n` is `n`. This gives the sums and `–` of F§2.1.
- `Session`: `id`, `parent` (Codex subagent threads), `created_at`, `models: dict[str, Counts]` for the requests in the asked window, `requests` (their number) and `answers` (the model's messages in the window, with or without usage, `<synthetic>` ones excluded).
- `sessions(harness, store, cwd, since, until) -> list[Session]`: every session started in `cwd` that was written at or after `since`, also with `requests == 0`.
- `by_id(harness, store, cwd, ids, since, until) -> list[Session]`: the named sessions and the Codex threads that descend from them.
- `store(harness, env, worktree) -> Path`: for Claude and Codex, `partners._resolve_store`, moved here and imported by `partners`. For Devin, `<XDG_DATA_HOME or ~/.local/share>/devin/cli`.

A request belongs to the window when `since <= time < until`. Times are aware UTC. Devin writes nanoseconds, which Python 3.10 cannot parse: the fraction is cut to six digits first.

A last line that is not complete JSON is ignored, since the harness may be writing it. An unreadable file or database raises `OSError` or `sqlite3.Error`. A model without a name becomes `unknown`.

The facts of the following three sections were checked on this project's own records in December 2026 (376 Claude transcripts, 11,359 Codex token events, 23,281 Devin rows).

### 2.2 Claude Code

- Files: `<store>/projects/<slug>/*.jsonl` and `<slug>/<session>/subagents/agent-*.jsonl`, with the slug that `partners.delete_session` computes from the working folder. A file last modified before `since` is skipped without being opened. A subagent file counts in its session.
- A request is an entry of type `assistant` with `message.usage`. **The same `message.id` is repeated** on several entries with identical usage: each id counts once per call of the reader, also across files, because `--fork-session` copies earlier entries into the new file. Copied entries keep their original `timestamp`, so the window excludes them too.
- Mapping: `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`.
- **The advisor model is only in `usage.iterations`:** entries of type `advisor_message` have a `model` and usage of their own, which the top-level numbers leave out. When `iterations` is a non-empty list, each entry is counted under its own `model`, or under `message.model` when it has none. The other iterations add up to the top-level usage. Without `iterations`, the top-level usage is counted.
- Entries of model `<synthetic>` are skipped.
- The `cost-state` entry is not used: it appears only when a session closes, and a fork's includes its parent's requests. The difference from it is the limit of F§7 (over 336 sessions, about 7% of the cache reads and 3% of the output).

### 2.3 Codex

- Files: `<store>/sessions/**/rollout-*.jsonl` modified at or after `since`. The working folder, the thread ID and the parent (`source.subagent.thread_spawn.parent_thread_id`) are in the first line, `session_meta`: any other rollout is closed after that line.
- A request is an `event_msg` whose payload is a `token_count`, with `info.last_token_usage`. **`total_token_usage` is never summed:** it is cumulative, and in a fork it includes the parent's requests. An event whose `total_token_usage` equals the previous one's is a repetition and is skipped.
- Mapping: `cache_read` = `cached_input_tokens`; `cache_write` = `cache_write_input_tokens`, `None` when the key is missing; `input` = `input_tokens` less both, never below 0; `output` = `output_tokens`, which includes the reasoning.
- The model is that of the last `turn_context` before the event.
- Only lines containing `"token_count"` or `"turn_context"` are parsed.

### 2.4 Devin

- Database `<store>/sessions.db`, opened with the URI `mode=ro` and a busy timeout of 5 seconds. Sessions are those whose `working_directory` equals the folder and whose `last_activity_at` is not before `since`. The requests of a session's subagents are rows of the same session.
- A request is a `message_nodes` row whose `chat_message` has `role` `assistant` and `metadata.metrics`. **The same `metadata.request_id` is stored in two to six rows** of a session: each counts once. The time is `metadata.created_at`, not the row's.
- Mapping: `input_tokens`, `cache_creation_tokens` (always null so far, hence `None`), `cache_read_tokens`, `output_tokens`. `input_tokens` already excludes the cache reads.
- The model is `metadata.generation_model`, else `sessions.model`.

## 3. The ledger

### 3.1 Files

- `<gcd>/kankan/costs/<card id>.json`, mode 0600, written with `atomic_write_json` under `file_lock(<card id>.lock, timeout=5)` in the same folder. The ledger is never deleted, except by `kankan destroy` with the rest of the state (F§2.2, last paragraph).
- `<gcd>/kankan/costs/pending/<card id>`: an empty file, present while the ledger has something to settle, delete or post. It is created before the ledger is written, and removed under the ledger's lock. The dispatcher and `begin` read only these ledgers.

The ledger lock is always the last lock taken: no other lock, board call or harness record read happens under it. Only one ledger is locked at a time. Readers take no lock.

### 3.2 Contents

| Key | Content |
|---|---|
| `version`, `card`, `short` | `1`, the card ID and its short link |
| `earlier_work` | the time from which the card is counted when agents worked on it before the ledger existed, else null (§3.4) |
| `holdings` | list of the periods of F§2.2: `id`, `assignment`, `instance`, `harness`, `type`, `row`, `worktree`, `stores`, `started_at`, `ended_at`, `until`, `worked`, `state` (`open`, `ended`, `settled`), `usage`, `missing`, `first_error_at` |
| `partners` | `<instance>/<task id>/<n>` → `row`, `type`, `harness`, `sessions`, `usage`, `missing` |
| `rounds` | list of team reviews: `holding`, `row`, `at`, `cwd`, `stores`, `teammates` (`type`, `harness`, `model`), `state`, `usage`, `missing` (list), `delete` (sessions still to delete) |
| `finishes` | list of `key`, `at`, `state` (`due`, `attached`, `posted`, `skipped`, `dropped`), `comment` |

`usage` is a map from model to the four counts. `row` is `question` when the task's `kind` is `question`, else the task's phase (`analysis`, `impl`, `review`, `integration`). `missing` holds a reason code: `unreadable`, `not_found` or `not_run`.

A ledger that cannot be parsed, or of a higher `version`, is left untouched: writers fail through `guard`, and `kankan cost` refuses with `needs_reconciliation`, naming the file.

### 3.3 Holdings

`costs.begin(paths, task, instance, harness, env)`:
1. For every pending ledger, the other holdings of this instance stop here: an `open` one is ended now, and `until` of one not yet settled becomes at most now.
2. In the card's ledger, an `open` holding with the same assignment and row is kept, and a store not yet in `stores` is added. Otherwise a new `open` holding is added, with `started_at` now. An `open` holding with the same assignment and another row is ended by step 1.

`costs.end(paths, task, instance, *, tail=TAIL_SECONDS, worked=True)` sets `ended_at` to now, `until` to `ended_at + tail` and the state to `ended`. `TAIL_SECONDS` is 120: the agent writes its last answer after its `kankan done`, and the launcher waits for it at most `CLOSING_SECONDS` (60). When the ledger has no such holding, because `begin` failed, `end` adds one already `settled` and `missing: unreadable`, so that the loss is visible.

| Event | Call |
|---|---|
| `Launcher.begin_task`, before the first write | `begin` |
| `Launcher.resume_held` with a card held | `begin`: the same assignment goes on in the same holding |
| `Launcher.resume_held` without a card | step 1 of `begin` alone (`costs.stop_others`) |
| `Launcher.end_task` | `end`; `worked=False` from `give_back` and from the release of a task its agent never got |
| `Launcher.drop_reassigned_task` | `end` with `tail=0` (F§2.2: nothing afterwards) |
| `qa_answer.make_task`, after the record's transaction | `begin` with `kind: task` |

A crash between the transaction and the last call is repaired by the next `resume_held`, which reads the kind from the record.

A holding that nobody ends (an instance that never starts again) is ended by the dispatcher (§6) when the card's record no longer names its assignment and either the instance is not alive or its state no longer names that task.

### 3.4 Work before the ledger

When `begin` creates a ledger, it looks in the audit log for an `activated` event of the card whose assignment is not the task's own. If there is one, or if the call comes from `resume_held`, `earlier_work` is the current time. The log is scanned line by line for the card ID before parsing, once per card.

## 4. Partners

- `partners._new_record` adds `row` to `attempt.json`, computed as in §3.2.
- `costs.count_attempt(paths, directory, record)` reads `by_id` for `partners._session_ids(directory, record)`, with `session_store`, from `started_at` until `ended_at`, or now when the attempt has not ended. It writes the entry of the attempt in the ledger, replacing an earlier one with the same key.
- It is called by `partners.run` after `_run_partner` and before the final status is recorded, and by `delete_task_sessions` for each attempt that has no ledger entry, before any session is deleted. The second call covers a runner that was killed. `_remove_task` therefore covers every harness, Devin included.
- A continued attempt shares its session with its parent: the windows of the two do not overlap, since a session has one active attempt at a time. A fork is counted by the rules of §2, without the requests it received.
- **Devin** gives the session ID only in the export of a completed run. For an attempt without one, the session is the earliest one created in the worktree between `started_at` and `started_at + 60 s` that no other attempt of the ledger claims.
- `missing` is `unreadable` after a reader error and `not_found` when no session was found. It stays empty when the attempt ended before it could ask anything: no session, and a `failure` among `launch_failed`, `logged_out`, `usage_limit` and `resume_refused`.

## 5. Team review

- **Conversations are kept until counted.** The shipped `teamreview` commands tell Claude Code and Codex to save nothing. The new adapter key `teamreview_unsaved` lists the arguments with this effect: `["--no-session-persistence"]` for Claude Code, `["--ephemeral"]` for Codex, empty for Devin. `teamreview.teammates` leaves them out of the command. `releasefind`, which uses the same template, keeps them, so nothing changes for it. The key is validated as a list of non-empty strings, and an override of `teamreview` without these arguments needs no change.
- **The round.** After `teamreview.prepare`, `_cmd_teamreview` calls `costs.record_round` with the teammates of the answer, its `cwd` and the stores of the environment, which teammates inherit from the agent. A skipped round is not recorded.
- **The sessions** of a round are those of `sessions(harness, store, cwd, …)` from its `at` until the next round of the same holding, or until the holding's `until`. The snapshot folder is used only by teammates.
- **Missing teammates.** For each harness, sessions without a parent are matched to the round's teammates: first those whose models include the teammate's model, then the others in the order of creation. A teammate left without a session is `not_run`. One whose session has no requests is not missing.
- **Deletion** (F§6). When a round is settled, also as `unreadable`, its Claude and Codex sessions, with their Codex descendants, are listed in `delete` in the same write, and then deleted with `partners.delete_session` for the folder `cwd` and their store. Those deleted leave the list. The rest are tried again in later cycles, for 10 minutes; then `cost_session_left` is logged with the session ID.
- `kankan destroy` settles the pending rounds and deletes their sessions before it removes the state, best effort, next to `partners.remove_orphans`.

## 6. Settling

The dispatcher step `costs`, after `dependency_reports` and before `idle`, does this for each pending ledger:

1. End the holdings that nobody ended (§3.3).
2. Settle each `ended` holding whose `until` has passed, with its rounds. The lead's sessions are `sessions(harness, store, worktree, started_at, until)` for each store, without the sessions of the attempts and their descendants. The attempts are those of the ledger and those still in the instance's partner folder. If an attempt of the holding is still active, the holding waits for the next cycle.
3. Delete sessions (§5) and post reports (§7).
4. Remove the pending file when nothing is left to do.

The records are read before the ledger is locked. The result is written only when the holding is still `ended` with the same `until`.

A reader error leaves the holding `ended` and sets `first_error_at`. After 10 minutes of errors the holding is settled as `unreadable`. When there is no error and no session, `missing` is `not_found` if `worked`, else empty.

An error in one ledger is logged as `cost_failed` and does not stop the others.

## 7. The report

### 7.1 Finishing

`costs.finish(paths, card_id, short, key)` adds a `due` finish, unless the ledger has one with the same key or the card has no ledger. It is called in two places:
- `cards._complete`, for a record in stage `done`, just before `_delete`. The key is the object ID of the record, which a rerun after a crash finds again. This is the only way in which kankan finishes a card that has a record: integration, merge requests, `Question done` and their crash repairs.
- `unheld._question_impl`, for a question card without a record. The key is `question-<id of the last holding>`.

A card the user moves is handled by `cards._follow`, which does not call it (F§4.3).

### 7.2 Posting

A `due` finish is posted when the card's ref no longer has the object ID of the key, and every holding that began before the finish is settled. Finishes are posted in order:

1. Without usage and without anything missing, it becomes `skipped`.
2. The card is read live. When it no longer exists, the finish becomes `dropped`. An archived card, or one on another board, goes on.
3. The file `card-cost.md` is uploaded. `agentcmds.upload` is split so that its body, `agentcmds.replace_upload(project, card, name, content)`, can be used without an agent's context: it deletes kankan's own attachments of that name and uploads the new one ([workflow T§7.4](workflow_spec_technical.md#74-attachments-of-analysis-files)).
4. The state becomes `attached`, with the text of the comment stored in `comment`: the comment then has the totals of the file, also if it is posted later.
5. The comment is posted with `comment_once` and the op id `cost-<first 16 characters of the SHA-256 of card and key>`, and the state becomes `posted`.

A crash after step 3 uploads the file again in place of the first. A crash after step 5 finds the comment by its op id. A Trello or network error is logged as `cost_report_failed`, and the step is repeated in the next cycle; a 404 on a write becomes `dropped`.

### 7.3 Rendering

`costs.report(ledger)` is a pure function that gives the rows, the totals and the missing list to three users: the file, the comment and the command.

- Texts are in `messages.py`: the names of the rows, columns and workers, the reasons, the heading and the three comments of F§4.2. Times in texts are in the computer's time zone.
- The tables are Markdown with padded columns, so that the command can print them as they are.
- `short_number`: below 1,000 the integer; else the value rounded to three significant digits, in `k` or `M`. The unit is chosen after rounding (999,950 is `1.00 M`). From 1,000 M on, the number has no decimals and is rounded to three digits (`1310 M`).
- The order of the missing list is that of the rows, then `earlier_work`.

### 7.4 Agents do not receive the file

`attachments.entries` leaves out an upload of kankan's account whose `file_name` is `messages.COST_FILE`. `for_task`, `serve` and `cached_entries` use it, so the file is neither listed in `kankan task` nor downloaded, for agents and partners. A file of that name uploaded by a person is passed on as usual.

## 8. The command

`kankan cost <card> [--json]`, in `COMMANDS` and `EXEMPT_COMMANDS`: it finds the project with `Paths.discover(cwd, raw={})` and reads neither the configuration nor the board. The argument is read by `cardedit.parse_card` (`usage_error`, `CARD_REF_INVALID`). A 24-digit ID names the ledger file; a short link is looked for in the `short` of each ledger.

- What is not settled is read in memory, as in §§4–6 with now as the end of the window. Nothing is written, no lock file included. A reader error becomes `unreadable` in the answer.
- `in_progress` is true when a holding is `open`.
- Data of the JSON form: `card`, `short`, `in_progress`, `complete`, `rows` (list of `phase`, `worker`, `model`, `input`, `cache_write`, `cache_read`, `output`; null for a kind not reported) and `missing` (list of `phase`, `worker`, `name`, `reason`, `since`). `phase` has the values of `row`, `worker` is `agent`, `partners` or `teamreview`.
- A card without a ledger, or with neither rows nor missing entries, is a success with empty lists and `COST_NONE`.

## 9. Board requirements

No new Trello endpoint. [`kanban_requirements.md`](kanban_requirements.md) changes in the same commit: F4 and F5 also serve the usage file, and F4, F5 and M2 are needed on archived cards too, which the implementer confirms on the live test board. If Trello refuses an upload to an archived card, the finish stays `due` until the card is opened again, and F§4.3 is corrected.

## 10. Audit events

`cost_settled` (card, instance, row, requests), `cost_reported` (card, key), `cost_failed` (operation, card, error), `cost_report_failed` (card, error), `cost_session_left` (harness, session). None has any text of a conversation.

## 11. Test strategy

All tests are offline. Harness records are written under a temporary `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `XDG_DATA_HOME`; none is copied from real conversations.

| Level | Covers |
|---|---|
| `tests/test_tokenusage.py` | each trap of §2 with its own case: repeated ids, copied fork entries, advisor iterations, synthetic entries, subagent files, cumulative totals, repeated events, model changes, repeated Devin rows, null kinds, nanoseconds, a partial last line, the window's limits, another folder's sessions |
| `tests/test_costs.py` | the ledger: `begin` and `end` twice, change of row, the next activation cutting the tail, a missing `begin`, settling with retries and giving up, exclusion of partner sessions, matching of teammates, deletion and its retries, `earlier_work`, a damaged file; `report`, `short_number` and the texts, compared with the example of F§3.1 |
| `tests/test_costs_report.py` | the dispatcher step with the fake Trello: file then comment, crash points after each step, archived, moved and deleted cards, two finishes, a person's file of the same name, nothing counted, only missing entries |
| Existing tests extended | launcher (begin, resume, end, give back, reassignment), partner runner and ending (count before deletion, a killed runner), team review (commands without the unsaved arguments, `releasefind` with them), make-task, attachments, CLI, destroy |
| `tests/test_acceptance_index.py` | the 14 tests of F§8 |

`tests/fakes/fake_partner.py` gains an action that writes usage records. The live run with real agents ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) checks the saved teammate sessions with the installed harness versions, and the archived card of §9.

The readers depend on undocumented formats, which a harness update can change. A changed format would show itself as an empty count. To prevent this, a holding, attempt or round whose sessions have `answers` but no `requests` is `unreadable`. `docs/adapter-notes.md` records the versions checked.
