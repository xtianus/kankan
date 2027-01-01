# Tokens used by a card — technical specification

Implements the [functional specification](card-cost_spec_functional.md). Extends [agents T§5 (the launcher)](workflowagents_spec_technical.md#5-the-launcher), [agents T§6.2 (the dispatch cycle)](workflowagents_spec_technical.md#62-the-dispatch-cycle), [workflow T§5.1 (stages and transitions)](workflow_spec_technical.md#51-stages-and-transitions), [skills T§8 (attachments)](workflowskills_spec_technical.md#8-attachments), [skills T§9.1 (`kankan teamreview`)](workflowskills_spec_technical.md#91-kankan-teamreview), [teamreview-loop T§6 (deleting the conversations)](teamreview-loop_spec_technical.md#6-deleting-the-conversations), [strong-weak T§6 (partner attempts)](strong-weak_spec_technical.md#61-files) and [operations T§9 (commands)](workflowops_spec_technical.md#9-command-reference).

## 1. Overview

The harnesses already write the usage of every request in their own local records. kankan notes who worked on which card and when, and joins the two:

| Part | Module | Role |
|---|---|---|
| Readers | `kankan/tokenusage.py` (new) | read the records of one harness, without knowing cards |
| Ledger, settling, report | `kankan/costs.py` (new) | one file per card: who worked when, the counts once read, the finishes to report |
| Holdings | `launcher.py`, `qa_answer.py` | begin and end the periods in which an agent works on a card |
| Partners | `partners.py` | count an attempt before its session is deleted |
| Teammates of the team review loop (implementation) | `reviewloop.py` | count a conversation before it is deleted |
| Other teammates (analysis) | `teamreview.py`, `adapters.py` | note each round, and let teammates keep their conversation until it is counted |
| Finish | `cards.py`, `unheld.py` | mark a finished card as due for a report |
| Settling and posting | `dispatcher.py` | the step `costs` |
| Command | `cli.py` | `kankan cost` |

Counting never stops or delays the work on a card. Every call from the launcher, a partner's runner, an agent command or a transition goes through `costs.guard`, which catches every `Exception`, logs `cost_failed` with the operation and the error, and returns whether the call succeeded. The dispatcher step does the same for each ledger, since a cycle survives only a `KankanError` or an `OSError`.

## 2. Reading the harness records

### 2.1 Interface

`tokenusage.py` returns values and writes nothing:

- `Counts`: `input`, `cache_write`, `cache_read`, `output`, each `int` or `None` (not reported). `add` treats `None` as absent: `None + None` is `None`, `None + n` is `n`. This gives the sums and `–` of F§2.1.
- `Session`: `id`, `parent` (Codex subagent threads), `created_at`, `models: dict[str, Counts]` for the requests in the asked window, `requests` (their number) and `uncounted` (the model's messages in the window for which no copy has usage, `<synthetic>` ones excluded).
- `Reading`: `sessions` (a list of `Session`) and `unreadable`, true when something that may belong to the answer could not be read, `failed`, true when the reason was an input/output error, which may pass, and `ancestors`, the Codex threads the sessions descend from that were last written before `since`: they tell whose a session is and carry no counts.
- `sessions(harness, store, cwd, since, until, leave_out=()) -> Reading`: every session started in `cwd` before `until` that was written at or after `since`, also with `requests == 0`. The limit on the start matters for the snapshot folder of a team review, which the instance's next card uses again: a session of that card must be neither matched to an earlier round nor deleted with it.
  With `leave_out`, the named sessions are skipped before requests are counted: the transcript of a forked partner repeats the entries of the agent's, which must stay the agent's.
- `by_id(harness, store, cwd, ids, since, until) -> Reading`: the named sessions and the Codex threads that descend from them.
- `store(harness, env, worktree) -> Path`: for Claude and Codex, `partners.resolve_store`, moved here with `SESSION_STORES`. `partners` exports both again, for its own use and that of `reviewloop`. For Devin, `<XDG_DATA_HOME or ~/.local/share>/devin/cli`.

A request belongs to the window when `since <= time < until`. Times are aware UTC. Devin writes nanoseconds, which Python 3.10 cannot parse: the fraction is cut to six digits first.

A last line that is not complete JSON is ignored, since the harness may be writing it. Anything else that cannot be read, a record of an unexpected shape included, sets `unreadable` and leaves the other sessions in the answer: the sessions of a teammate can then still be deleted (§5). A Codex rollout whose first line cannot be read is ignored, because it may belong to any folder, unless its name has an ID asked for or that of an ancestor of a session found. A model without a name becomes `unknown`.

The facts of the following three sections were checked on this project's own records in December 2026 (376 Claude transcripts, 11,359 Codex token events, 23,281 Devin rows).

### 2.2 Claude Code

- Files: `<store>/projects/<slug>/*.jsonl` and `<slug>/<session>/subagents/agent-*.jsonl`, with the slug that `partners.delete_session` computes from the working folder. A file last modified before `since` is skipped without being opened. A subagent file counts in its session.
- A request is an entry of type `assistant` with `message.usage`. **The same `message.id` is repeated** on several entries with identical usage: each id counts once per call of the reader, also across files, because `--fork-session` copies earlier entries into the new file. Copied entries keep their original `timestamp`, so the window excludes them too.
- Mapping: `input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`.
- **The advisor model is only in `usage.iterations`:** entries of type `advisor_message` have a `model` and usage of their own, which the top-level numbers leave out. When `iterations` is a non-empty list, each entry is counted under its own `model`, or under `message.model` when it has none. The other iterations add up to the top-level usage. Without `iterations`, the top-level usage is counted.
- Entries of model `<synthetic>` are skipped.
- The `cost-state` entry is not used: it appears only when a session closes, and a fork's includes its parent's requests. The difference from it is the limit of F§7 (over 336 sessions, about 7% of the cache reads and 3% of the output).

### 2.3 Codex

- Files: `<store>/sessions/**/rollout-*.jsonl` modified at or after `since`. The working folder, the thread ID and the parent (`source.subagent.thread_spawn.parent_thread_id`) are in the first line, `session_meta`: any other rollout is closed after that line. An ancestor of a session found is looked up by the ID in its file name also when it was last modified before `since`, because a thread can outlive the last write of its parent. When the first line of that file cannot be read, the answer is `unreadable`.
- A request is an `event_msg` whose payload is a `token_count`, with `info.last_token_usage`. **`total_token_usage` is never summed:** it is cumulative, and in a fork it includes the parent's requests. An event whose `total_token_usage` equals the previous one's is a repetition and is skipped.
- Mapping: `cache_read` = `cached_input_tokens`; `cache_write` = `cache_write_input_tokens`, `None` when the key is missing; `input` = `input_tokens` less both, never below 0; `output` = `output_tokens`, which includes the reasoning.
- The model is that of the last `turn_context` before the event.
- Only lines containing `"token_count"` or `"turn_context"` are parsed.

### 2.4 Devin

- Database `<store>/sessions.db`, opened with the URI `mode=ro` and a busy timeout of 5 seconds. For a database with a write-ahead log, SQLite also with `mode=ro` creates a missing `sessions.db-shm` or `sessions.db-wal` and rebuilds a stale `sessions.db-shm`. When both files exist, kankan therefore adds `readonly_shm=1`, with which SQLite rebuilds a stale index in memory only. Otherwise it adds `immutable=1` when there is no log content, and reads a temporary copy of the database and its log when there is, because `immutable` ignores the log and `readonly_shm` needs `sessions.db-shm`. When `sessions.db-shm` disappears before SQLite opens it, the choice is made once more. When Devin closes the database in that instant and removes both files, SQLite can leave an empty `sessions.db-wal`, which is accepted: no data is lost. Sessions are those whose `working_directory` equals the folder and whose `last_activity_at` is not before `since`. The requests of a session's subagents are rows of the same session.
- A request is a `message_nodes` row whose `chat_message` has `role` `assistant` and `metadata.metrics`. **The same `metadata.request_id` is stored in two to six rows** of a session: each counts once. The time is `metadata.created_at`, not the row's.
- Mapping: `input_tokens`, `cache_creation_tokens` (always null so far, hence `None`), `cache_read_tokens`, `output_tokens`. `input_tokens` already excludes the cache reads.
- The model is `metadata.generation_model`, else `sessions.model`.

## 3. The ledger

### 3.1 Files

- `<gcd>/kankan/costs/<card id>.json`, mode 0600, written with `atomic_write_json` under `file_lock(<card id>.lock, timeout=2)` in the same folder. The ledger is never deleted, except by `kankan destroy` with the rest of the state (F§2.2, last paragraph).
- `<gcd>/kankan/costs/pending/<card id>`: an empty file, present while the ledger has something to settle, delete or post. It is created before the ledger is written, and removed under the ledger's lock. The dispatcher and `begin` read only these ledgers. The dispatcher removes the file of a card without a ledger under the lock too, after looking for the ledger again: a writer may be about to publish it.
- `<gcd>/kankan/costs/finishes/<card id>-<key>.json` (the keys are those of §7.1): a finish that could not be written to the ledger (§7.1).

The ledger lock is always the last lock taken: no other lock, board call or harness record read happens under it. Only one ledger is locked at a time, for the time of one small write. Readers take no lock.

### 3.2 Contents

| Key | Content |
|---|---|
| `version`, `card`, `short` | `1`, the card ID and its short link |
| `earlier_work` | the time from which the card is counted when agents worked on it before the ledger existed, else null (§3.4) |
| `holdings` | list of the periods of F§2.2: `id`, `assignment`, `instance`, `harness`, `type`, `row`, `worktree`, `stores`, `started_at`, `ended_at`, `until`, `worked`, `state` (`open`, `ended`, `settled`), `usage`, `missing`, `first_error_at` |
| `conversations` | the conversations kankan can name: `<instance>/<task id>/<n>` for a partner's attempt (§4), `<instance>/<task id>/teamreview/<conversation>` for one of the team review loop (§5.1) → `worker` (`partners`, `teamreview`), `row`, `type`, `harness`, `state` (`started`, `counted`), `sessions`, `usage`, `missing` |
| `rounds` | list of team reviews outside the loop (§5.2): `holding`, `row`, `at`, `cwd`, `stores`, `teammates` (`type`, `harness`, `model`), `state`, `usage`, `missing` (list), `delete` (sessions still to delete) |
| `finishes` | list of `key`, `at`, `state` (`due`, `attached`, `posted`, `skipped`, `dropped`), `comment` |

`usage` is a map from model to the four counts. `row` is `question` when the task's `kind` is `question`, else the task's phase (`analysis`, `impl`, `review`, `integration`). `missing` holds a reason code: `unreadable`, `not_found` or `not_run`.

A ledger that cannot be parsed, of a higher `version`, or whose keys above are missing or have values of another type, or that is JSON `null`, is left untouched. The same holds for the values inside the lists: counts, states, workers and reason codes that are not those above, keys of `conversations` of another form, a round without its holding, times that are not finite or cannot be shown as a date. The file is kept as it is: writers fail through `guard`, and `kankan cost` refuses with `needs_reconciliation`, naming the file.

### 3.3 Holdings

`costs.begin(paths, task, instance, harness, env)`:
1. The pending ledgers are read without a lock, and only those with an unsettled holding of this instance, normally one at most, are locked and changed. The other holdings of the instance stop here: an `open` one is ended now, and `until` of one not yet settled becomes at most now.
2. In the card's ledger, an `open` holding with the same assignment and row is kept, and a store not yet in `stores` is added. Otherwise a new `open` holding is added, with `started_at` now. An `open` holding with the same assignment and another row is ended by step 1.

`costs.end(paths, task, instance, *, tail=TAIL_SECONDS, worked=True)` sets `ended_at` to now, `until` to `ended_at + tail` and the state to `ended`. `TAIL_SECONDS` is 120: the agent writes its last answer after its `kankan done`, and the launcher waits for it at most `CLOSING_SECONDS` (60). When the task has no `open` holding, because `begin` failed, `end` adds one already `settled` and `missing: unreadable`, so that the loss is visible.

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

The one function that creates a ledger sets `earlier_work`, whoever calls it: at the first start after an update, `partners.end_other_tasks` runs before `resume_held` and can be the first to need it. It looks in the audit log for the `activated` events of the card. `earlier_work` is the current time when there is one, except when the caller is `begin_task` and the only one is the task's own. The log is scanned line by line for the card ID before parsing, once per card.

## 4. Partners

- `partners._new_record` adds `row` to `attempt.json`, computed as in §3.2. An attempt recorded by an earlier version has none: its row is the phase in the name of its instance.
- **At the start.** After writing `attempt.json`, `start` and `continue_attempt` add the attempt to the ledger as `started`. A count that is lost later, for whatever reason, is then still known to be missing.
- **The count.** `costs.count_attempt(paths, directory, record)` reads `by_id` for `partners._session_ids(directory, record)`, with `session_store`, from `started_at` until `ended_at`, or now when the attempt has not ended. It writes the attempt's entry as `counted`, replacing the earlier one.
- **When.** `partners.run` calls it after `_run_partner` and before it records the final status, with `attempt.json` read again inside the guarded call (the export of Devin is written only there) and merged with the outcome, which has the `failure`. `delete_task_sessions` calls it for each attempt that is not `counted`, before it deletes any session. This covers a runner that was killed and, through `_remove_task`, every harness.
- A session is deleted also when its count failed: the attempt is then `unreadable`, or stays `started`, which settling turns into `unreadable`.
- A continued attempt shares its session with its parent: the windows of the two do not overlap, since a session has one active attempt at a time. A fork is counted by the rules of §2, without the requests it received.
- **Devin** gives the session ID only in the export of a completed run. For an attempt without one, the session is that of the worktree whose first user messages contain the path of the attempt's `context.md`, which the prompt of a brief names (`PARTNER_CONTEXT_POINTER`). A continued attempt starts from a known ID.
- `missing` is `unreadable` when the reading is, and `not_found` when no session was found. It stays empty when the attempt ended before it could ask anything: no session, and a `failure` among `launch_failed`, `logged_out`, `usage_limit` and `resume_refused`.
- Known limit: a fork refused within its first 10 seconds is deleted at once by the runner, and is not counted. It normally failed before any request.

## 5. Team review

Harnesses of the same program share a conversation store, which is read once and matched with the teammates of all of them; the same holds for a lead and its partners ([agy-quota-groups T§7](agy-quota-groups_spec_technical.md#7-conversations-and-token-counting)).

### 5.1 The loop of an implementation

A round of the [team review loop](teamreview-loop_spec_technical.md#4-the-record-and-the-wrapper) already keeps its conversations, knows their sessions and deletes them at the end of the task. Its conversations are counted like the attempts of partners, by session and before the deletion.

- Each conversation of `loop.json` gets `card`, `short` and `created_at`. After the round is published, `reviewloop.record_round` adds its new conversations to the ledger as `started`, with `row` `impl`.
- `reviewloop.delete_sessions` takes `paths`. For each conversation not yet deleted, once its session is known and its teammates have ended, it calls `costs.count_conversation` before `partners.delete_session`. The count reads `by_id` with the recorded store and the snapshot's path, from `created_at` until now, so all the rounds of a continued conversation are in one entry. A repeated count replaces the earlier one only when it is not lower: a deletion that failed half way must not empty the entry.
- The threads that a Codex teammate started are deleted with its own, each before the one that started it, so that a retry finds the rest again.
- **Devin** gives the session ID only in the export of a completed run. The first prompt of a Devin conversation therefore ends with a line that names the request's folder, kept as `prompt_id` in `loop.json`. Without an export, the count uses the session whose first user messages contain it, as for partners (§4).
- A conversation whose session cannot be read yet keeps its state `started`, as it keeps its session, and is counted at the retry. The same holds when its records cannot be read because of an input/output error (`failed`, §2.1): `unread_since` in `loop.json` is the time of the first failure. From 10 minutes after it, a cleanup that still cannot read them records `unreadable` and deletes the conversation. Records of an unexpected shape, a changed Devin schema included, are not tried again. No timer repeats a cleanup: the conversation stays until the next one of the instance ([teamreview-loop T§6](teamreview-loop_spec_technical.md#6-deleting-the-conversations)). Its count does not wait for that (§6).
- `missing` is `unreadable` when the reading is, and `not_run` when there is no session or it has no record. It stays empty for a conversation of a round that was dropped (it is in no round of `loop.json`) and left no record: kankan withdrew the request and asked it again.
- A teammate whose harness has no `teamreview_keep` (a team review command of the user's own) has no known session: its entry is `not_run`, whose text is `not run, or no usage found`.

### 5.2 The other rounds

These are the rounds of analysis, and an implementation round 1 without `--file`, which only lists the commands. For them this replaces the rule of [teamreview-loop F§8](teamreview-loop_spec_functional.md#8-kept-conversations) that nothing is kept: a conversation is kept until it is counted.

- **Conversations are kept until counted.** The shipped `teamreview` commands tell Claude Code and Codex to save nothing. The new adapter key `teamreview_unsaved` lists the arguments with this effect: `["--no-session-persistence"]` for Claude Code, `["--ephemeral"]` for Codex, empty for Devin. `releasefind`, which uses the same template, keeps them, so nothing changes for it. The key is validated as a list of non-empty strings, and an override of `teamreview` without these arguments needs no change. The commands of the loop never contain them.
- **The round.** `teamreview.prepare` calls `costs.record_round` with the teammates of `teammates()`, the snapshot's path and the stores of the environment, which teammates inherit from the agent. It needs an `open` holding of the task. Only when the round is recorded are the unsaved arguments removed from the commands returned: when recording fails, the commands save nothing, as today, so that no conversation is left behind. Such a round cannot be counted, and only the log says so. A skipped round is not recorded.
- **The sessions** of a round are those of `sessions(harness, store, cwd, …)` started from its `at` until the next round of the same holding (one of the loop included), or until the holding's `until`, with their Codex descendants. Limits are compared in whole seconds for Devin, which stores no fraction. The requests of these sessions count until the holding's `until`. The start decides, not the time of the file: a teammate of an earlier round may still be writing its own. The snapshot folder is used only by teammates. Sessions of the ledger's `conversations` are left out: they belong to the loop.
- **Missing teammates.** For each harness, sessions without a parent are matched to the round's teammates: first those whose models include the teammate's model, then the others in the order of creation. A teammate left without a session is `not_run`. One whose session has no requests is not missing.
- **Deletion** (F§6). When a round is settled, also as `unreadable`, the Claude and Codex sessions found, with their Codex descendants, are listed in `delete` in the same write, and then deleted with `partners.delete_session` for the folder `cwd` and their store. Those deleted leave the list. The rest are tried again in later cycles, for 10 minutes; then `cost_session_left` is logged with the session ID.
- `kankan destroy` settles the pending rounds and deletes their sessions before it removes the state, best effort, next to `partners.remove_orphans`.

## 6. Settling

The dispatcher step `costs`, after `reserve_reports` and before `idle`, first adds the finishes that could not be written before (§7.1), then does this for each pending ledger:

1. End the holdings that nobody ended (§3.3).
2. Settle each `ended` holding whose `until` has passed, with its rounds. The lead's sessions are `sessions(harness, store, worktree, started_at, until)` for each store, without the sessions of the attempts and their descendants. The attempts are those of the ledger and those still in the instance's partner folder. A stopped Devin attempt that nobody counted yet has no known session: it is looked for here too, by its prompt as in §4, in the stores of the holding, or the agent would be given its requests as well. When that search cannot read the records, the reading of the holding is `unreadable`. If an attempt of the holding is still active, the holding waits for the next cycle. An entry of `conversations` belongs to the holding whose instance and assignment are in its key.
3. Delete sessions (§5) and post reports (§7).
4. Remove the pending file when nothing is left to do.

The records are read before the ledger is locked. The result is written only when the holding is still `ended` with the same `until`.

An `unreadable` reading leaves the holding `ended` and sets `first_error_at`. After 10 minutes the holding is settled with what could be read and `missing: unreadable`. Entries of `conversations` still `started` 10 minutes after the holding's `until`, or without a holding in the ledger and with no folder of their task left, are read once more, when no process of theirs is left: they get what their records still say, or `unreadable`, also when kankan's own record of a teammate cannot be read or is damaged: the others and the report do not wait for it. An attempt of a partner whose `attempt.json` cannot be read because of an input/output error may still be running: everything waits until it can be read. This covers the teammates of a stalled agent, whose conversations are counted and deleted only when it resumes. When everything was readable and there is no session, `missing` is `not_found` if `worked`, else empty.

An error in one ledger is logged as `cost_failed` and does not stop the others.

## 7. The report

### 7.1 Finishing

`costs.finish(paths, card_id, short, key)` adds a `due` finish, unless the ledger has one with the same key or the card has no ledger. It is called in two places:
- `cards._complete`, for a record in stage `done`, just before `_delete`. At this point the card is already in `Done`, moved there by kankan, so what the user does next does not matter. The key is the object ID of the record, which a rerun after a crash finds again. This is the only way in which kankan finishes a card that has a record: integration, merge requests, `Question done` and their crash repairs.
- `unheld._question_impl`, after it moved a question card without a record. The key is `question-<time of the finish>`, set before the first attempt to write it, so that a finish added later keeps it and two finishes stay two. A crash between the move and this call loses the comment of this rare case; the command still has the counts.

The card goes on when the ledger cannot be written. `finish` then leaves the finish, with its time, in `costs/finishes/`, and the step `costs` adds it to the ledger in a later cycle, also when the card was archived in the meantime.

A card the user moves is handled by `cards._follow`, which does not call it (F§4.3).

### 7.2 Posting

A `due` finish is posted when the card's ref no longer has the object ID of the key, and every holding that began before the finish is settled. Finishes are posted in order:

1. Without usage and without anything missing, it becomes `skipped`.
2. The card is read live. When it no longer exists, the finish becomes `dropped`. An archived card, or one on another board, goes on.
3. The file `card-cost.md` is uploaded. `agentcmds.upload` is split so that its body, `agentcmds.replace_upload(project, card, name, content)`, can be used without an agent's context: it deletes kankan's own attachments of that name and uploads the new one ([workflow T§7.4](workflow_spec_technical.md#74-attachments-of-analysis-files)).
4. The state becomes `attached`, with the text of the comment stored in `comment`: the comment then has the totals of the file, also if it is posted later.
5. The comment is posted with `comment_once` and the op id `cost-<first 16 characters of the SHA-256 of card and key>`, and the state becomes `posted`.

A crash after step 3 uploads the file again in place of the first. A crash after step 5 finds the comment by its op id. A Trello or network error is logged as `cost_report_failed`, and the step is repeated in the next cycle, whose live read makes the finish `dropped` when the card was deleted meanwhile.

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

- What is not settled is read in memory, as in §§4–6 with now as the end of the window. Nothing is written, no lock file included, also in the harness stores (§2.4).
- For work still in progress (an `open` holding with its rounds, an active attempt, a loop conversation not deleted yet) only `unreadable` is reported. `not_found` and `not_run` may just mean that nothing was written yet, and the line `Work in progress` already says so.
- `in_progress` is true when a holding is `open`.
- Data of the JSON form: `card`, `short`, `in_progress`, `complete`, `rows` (list of `phase`, `worker`, `model`, `input`, `cache_write`, `cache_read`, `output`; null for a kind not reported) and `missing` (list of `phase`, `worker`, `name`, `reason`, `since`). `phase` has the values of `row`, `worker` is `agent`, `partners` or `teamreview`.
- A card without a ledger, or with neither rows nor missing entries, is a success with empty lists and `COST_NONE`.

## 9. Board requirements

No new Trello endpoint. [`kanban_requirements.md`](kanban_requirements.md) changes in the same commit: F4 and F5 also serve the usage file, and F4, F5, M1 and M2 are needed on archived cards too, which Trello allows (`test_live_archived_card_takes_the_usage_file_and_comment`).

## 10. Audit events

`cost_settled` (card, instance, row, requests), `cost_reported` (card, key), `cost_failed` (operation, card, error), `cost_report_failed` (card, error), `cost_session_left` (harness, session). None has any text of a conversation.

## 11. Test strategy

All tests are offline. Harness records are written under a temporary `CLAUDE_CONFIG_DIR`, `CODEX_HOME` and `XDG_DATA_HOME`; none is copied from real conversations.

| Level | Covers |
|---|---|
| `tests/test_tokenusage.py` | each trap of §2 with its own case: repeated ids, copied fork entries, advisor iterations, synthetic entries, subagent files, cumulative totals, repeated events, model changes, repeated Devin rows, null kinds, nanoseconds, a partial last line, unexpected shapes, an answer without usage next to others, a Devin database with a log and no `-shm` left as it is, an unreadable file next to readable ones, the window's limits, another folder's sessions, a session started after the window |
| `tests/test_costs.py` | the ledger: `begin` and `end` twice, change of row, the next activation cutting the tail, a missing `begin`, settling with retries and giving up, exclusion of partner sessions, matching of teammates, deletion and its retries, `earlier_work` for each function that can create the ledger, a busy lock, a damaged or incomplete file, a pending file seen before its ledger, a transcript of an earlier round written during the next; `report`, `short_number` and the texts, compared with the example of F§3.1 |
| `tests/test_costs_report.py` | the dispatcher step with the fake Trello: file then comment, crash points after each step, archived, moved and deleted cards, two finishes, a finish that could not be written, a person's file of the same name, nothing counted, only missing entries |
| Existing tests extended | launcher (begin, resume, end, give back, reassignment), partner runner and ending (count before deletion, a killed runner, an attempt that failed to start, a Devin export, a Devin run that was stopped, an attempt of an earlier version, a failing count that leaves the final status and the cleanup alone), team review (commands without the unsaved arguments, with them when the round cannot be recorded or for `releasefind`; the loop: a conversation of two rounds counted once before its deletion, a deletion retried, nested threads, records that cannot be read for a while, a Devin teammate without an export, a dropped round, a harness without `teamreview_keep`, a count that fails and leaves the deletion alone), make-task, attachments, CLI, destroy |
| `tests/test_acceptance_index.py` | the 14 tests of F§8 |

`tests/fakes/fake_partner.py` gains an action that writes usage records. The live run with real agents ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) checks the saved teammate sessions with the installed harness versions.

The readers depend on undocumented formats, which a harness update can change. A changed format would show itself as an empty count. To prevent this, a holding, attempt, conversation or round with an answer that has no usage in any copy is `unreadable`, and the requests with usage are still counted. `docs/adapter-notes.md` records the versions checked.
