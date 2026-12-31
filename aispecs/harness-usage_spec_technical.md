# Harness usage and precedence — technical specification

Implements [harness-usage F§2–§5](harness-usage_spec_functional.md). It changes [agents T§2.2](workflowagents_spec_technical.md#22-keys) (one adapter key), [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type), [agents T§7.1](workflowagents_spec_technical.md#71-kankan-up) and [operations T§9.1](workflowops_spec_technical.md#91-kankan-status).

- New: `kankan/usage.py`. Changed: `adapters.py`, `adapters_default.json`, `tmux.py`, `model_catalog.py`, `workflow.py`, `dispatcher.py`, `agents_up.py`, `diag.py`, `messages.py`.
- No new setting, Trello endpoint or board requirement.

## 1. Evidence

Observed on 2026-12-23 with Claude Code 2.1.357, codex-cli 0.180.0 and Devin 3000.18.2, outside any agent.

| Harness | Source | Time | Answer |
|---|---|---|---|
| Claude Code | `claude -p "/usage" --output-format json --no-session-persistence --setting-sources "" --strict-mcp-config --tools ""` | 1.3–1.7 s | one JSON object with `local_command: "usage"`, `num_turns: 0`, `total_cost_usd: 0`; `result` has the lines `Current session: 59% used · 4h of 5h · resets Dec 24, 12:10am (Europe/Rome)` and `Current week (all models): 49% used · day 7 of 7 · resets Dec 24, 11am (Europe/Rome)` |
| Codex | JSON lines to `codex app-server`: `initialize`, `initialized`, `account/rateLimits/read` | 0.7–1.3 s | `result.rateLimits` with `primary` and `secondary`, each `{usedPercent, windowDurationMins, resetsAt}` (300 and 10080 minutes, epoch seconds) |
| Devin | `/usage` typed in the interactive program | 6 s | the rows `Daily   ■■■  0% used · resets in 9h 48m` and `Weekly  ■■■  51% used · resets in 3d 9h` |

- Codex answers also with a private `CODEX_HOME` that holds only the link to `auth.json`. When its standard input is closed right after the requests, it exits 0 **without** answering the third one: the input must stay open until the answer arrives.
- A rehearsal of the Devin protocol of [§3](#3-reading), on its own tmux socket and with a private home, gave the rows in 3.8 and 3.9 seconds and left no process.
- Devin has no other source. `devin usage` does not exist, `devin auth status` does not show the quota, and the ACP server answers `Unknown command: /usage`. The interactive program works with a private `HOME` that holds only the link to its credentials, and it reports `No usage yet in this session.` after the command.
- `adapters.parse_resume` gives a date without a year the current year: `resets Jan 2, 11am` read in December becomes a date in the past.

That Devin's free models work with nothing left is the user's statement (card comment of 2026-12-23). If Devin refuses one, its agent stalls and is handled as a limit met by a free type ([§6](#6-choosing-a-type)).

**Readings against the screens.** On 2026-12-24 (Claude Code 2.1.358, codex-cli 0.180.0, Devin 3000.18.2) `usage.read` ran next to each harness's interactive screen: `/usage` in Claude Code and Devin, `/status` in Codex, which shows what is left.

| Harness | Screen | `usage.read` |
|---|---|---|
| Claude Code | session 4% used, resets 5:30pm; week 4% used, resets Dec 31, 11am | 4% used, 17:30; 4% used, December 31, 11:00 |
| Codex | 5h 100% left, resets 14:01; weekly 2% left, resets 00:01 on 27 Dec | 0% used, 14:01:11; 98% used, December 27, 00:01:19 |
| Devin | daily 0% used, resets in 19h 5m; weekly 51% used, resets in 2d 19h (read at 13:54) | 0% used, December 25, 08:59; 51% used, December 27, 08:54 |

Two seconds before the Claude Code screen, a reading still gave 2% for the session; the next one gave 4%. Devin gives a reset that is more than a day away in days and hours only, so its weekly reset is known to within one hour.

Not observed: the Claude Code text when no session window is open, a plan without one of the windows, and an account paid per request. A line that is missing is a window that is not reported (F§2).

## 2. The adapter key `usage`

`usage` is an object `{"protocol", "command"}`, empty by default. `load_adapter` checks that `protocol` is one of `USAGE_PROTOCOLS` (`claude-usage`, `codex-app-server`, `devin-screen`) and that `command` is a non-empty list of strings without placeholders; anything else is an invalid adapter ([agents T§2.1](workflowagents_spec_technical.md#21-layers)). The shipped adapters use the commands of [§1](#1-evidence); Devin's is its interactive command with `--permission-mode normal`. An adapter without the key, or with `"usage": null` in an override, has an unknown allowance and is never read.

## 3. Reading

**Implements F§2, F§3.** `usage.read(adapter)` returns `{"short", "week"}`, each a window `{"name", "used", "resets_at"}` or null, or raises `UsageError` with a short reason. It runs in `modelcheck.check_sandbox(adapter.model_check_home)`: an empty work directory and, for Codex and Devin, the private home. The harness's history, settings and running agents are therefore not involved. The whole reading has a deadline of `READ_SECONDS` (30). Its output is never logged, because it may name the account.

- **One helper for the two pipe protocols.** `_converse(argv, lines, accept, env, cwd, deadline)` starts the command in its own session, writes `lines` and keeps the input open (without lines the command gets no standard input, so that it does not wait for it), and returns the first output line that `accept` recognizes. It always ends the process group and reaps the child, also at the deadline.
- **`claude-usage`:** no input lines. The answer is accepted only when `local_command` is `usage`, `num_turns` is 0 and `is_error` is false. An answer without `local_command: "usage"` means that this version treated the text as a prompt, which spends tokens: the reading is **disabled**: the attempt is recorded as failed, and the process does not read that harness again until it restarts (event `usage_disabled`). A disabled harness is never stale or due, so its allowance becomes unknown and its types keep taking cards. The two windows are matched by the start of their line: `Current session:` and `Current week (all models):`. Lines for a single model are ignored (F§7).
- **`codex-app-server`:** the response with the id of the third request. A window of at most 1440 minutes is the short one, a window of at least 10080 minutes is the week, whichever of `primary` and `secondary` holds it.
- **`devin-screen`:** a tmux server of its own, on the socket `kankan-usage-<hash of the cache directory and the cache key>` ([§4](#4-cache-and-scheduling)), started with an empty configuration file (`Tmux` gains an optional `config` path) and a pane of 160×45. Any server left on that socket is ended first; readings with another command or home have another key, hence their own server, and are not touched. The pane runs `timeout -k 5 60 env -u <each XDG root> HOME=<private home> <command>`, so Devin ends by itself if the dispatcher dies. When the captured pane matches the adapter's `ready` patterns and does not show `Starting session`, it types `/usage` and sends the submit key after `submit_delay_seconds`; when the text is still in the composer after 2 seconds, it sends the key once more. It reads the rows below the last `Usage` heading, then ends the server. A heading that shows no row for 5 seconds is a reading with both windows empty; a `Daily` or `Weekly` row in an unexpected format is a failure, also when only the text after the percentage is unexpected. The row pattern is shared with `adapters._devin_usage_reset`.

**Values.** `used` is a number; one above 100 counts as 100. `resets_at` is in epoch seconds, or null when the text has no reset. A reset text that cannot be read is a failure, never an unknown reset. Texts are read with `adapters.parse_resume`. That function is corrected: a month and day without a year that would be more than 180 days in the past belong to the next year. This also corrects the `Resume` labels of a limit that crosses the end of the year. `name` is `5h` for 300 minutes and for Claude Code, `day` for 1440 minutes and for Devin, `week` for the long window.

## 4. Cache and scheduling

The two Antigravity harnesses share one entry, whose `groups` hold the windows of each: [agy-quota-groups T§5](agy-quota-groups_spec_technical.md#5-the-allowance).

**Implements F§3.** The readings are kept in `boardsettings.checks_dir()/usage.json` (`~/.cache/kankan/v2`), shared by the projects of the machine, like the model checks. Each key is the hash of the harness, its `usage` object and the value of its home variable. An entry holds `short`, `week` and `at` of the last successful reading, and `tried_at` and `error` of the last attempt. The file is written atomically under `usage.lock`; an unreadable file is an empty one.

`usage.refresh(project, harnesses)` starts one daemon thread per harness that has none running in this process. The thread takes the file lock `usage-locks/<key>.lock`, waiting at most `READ_SECONDS`. When another process has tried after the request was made, it uses that result; otherwise it reads. It writes the entry, logs `usage_read` (harness, windows, duration) or `usage_failed` (harness, reason), and never raises.

| Constant | Value | Use |
|---|---|---|
| `FRESH_SECONDS` | 120 | age of `tried_at` beyond which a reading is repeated before handing over a card |
| `BACKGROUND_SECONDS` | 900 | age of `tried_at` beyond which the background reading repeats it |
| `KEEP_SECONDS` | 1800 | age of `at` beyond which the allowance is unknown |

- **Background.** The dispatcher's `_settings` step calls `usage.refresh_due`. A harness is due when `tried_at` is missing or older than `BACKGROUND_SECONDS`, or when a window reset after `tried_at`. It considers every harness of `boardsettings.adapters_for` whose adapter supports usage readings, is installed and is not logged out, including one that serves no phase, so `Global Commands` can show its resets ([global-pause T§6](global-pause_spec_technical.md#6-background-readings)).
- **Tests.** With `KANKAN_SKIP_PREFLIGHT=1` nothing is read and nothing is stale, as for `record_installed`. The existing tests therefore keep today's choice.

## 5. The facts of a cycle

`Context` gains `usage: UsageView`, by default an empty one: `now`, `allowances` (harness → `Allowance`) and `stale` (a set of harnesses). `context()` builds it once per cycle with `usage.view(project)`. `_fresh_context` keeps it, so the recheck under the project lock compares the same values at the same time and gives the same answer as the walk. A reading that ends in between counts from the next cycle.

`Context` also gains the facts on free types (F§4), which come from the model's `cost` in the catalog kankan already reads ([devin-harness T§8](devin-harness_spec_technical.md#8-free-models)), never from a new reading:
- `free(type name) -> bool`, by default always false. It is true when the name parses to a model whose `cost` is `free`. A name that no longer parses, or a model without `cost`, is paid. The lookup of `diag._cost` moves to `model_catalog.cost(adapters, agent_type)`, so that `kankan status` and the dispatcher agree on what is free.
- `limit_types` (harness → type names): the `contributors` of each model-check episode in `boardsettings.limit_blocks`, next to today's `check_limits`.

`Allowance` has `short_left`, `short_reset`, `week_left` and `week_reset`. `usage.allowance(entry, now)` builds it by the rules of F§2, or returns `None` for unknown. A window with `resets_at <= now` has 100 left and no reset.

Whether a harness is stale does not depend on the types; [§6](#6-choosing-a-type) asks it only for those of paid types. A harness is **stale** when its adapter has `usage`, it is not logged out, and `tried_at` is missing or older than `FRESH_SECONDS`, with these exceptions:
- its allowance is known and used up: it is read by the background schedule only (F§3);
- its reading is disabled ([§3](#3-reading));
- a reading requested by the dispatch step just before this one has ended, with or without success. The exception holds for this one step, which uses that reading. A later step finds the harness stale again when the reading is old. Without the exception, a project whose cycle lasts longer than `FRESH_SECONDS` would ask for ever.

## 6. Choosing a type

Types of a harness whose reserve holds are left out before the choice ([usage-reserve T§5](usage-reserve_spec_technical.md#5-choosing-a-type)).

**Implements F§4.** `choose_type` keeps rules 1 to 3 of [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) and the order of their reasons, with one change to rule 2, "can take". For a free type:
- `ctx.check_limits` of its harness blocks it only when one of `ctx.limit_types` is free;
- an instance in state `limited` blocks it only when the type of that instance (`InstanceView.type`) is free.

For a paid type, both block as today. The test is made in `choose_type`; `_limited`, which the Inspector also uses, takes an optional filter on the instances and keeps its result without it. The type's own model check must still be `ok`.

The rest applies to the types with room (`roomy`):

1. **Free type without readings.** Let `f` be the free type of `roomy` that comes first by the maker and harness values of today's `preference`, then by its last two. When no paid type of `roomy` has lower maker and harness values than `f`, the answer is `f`. Outside the review phase those values are equal for every type, so a free type with room is always the answer.
2. When a harness of a paid type of `roomy` is stale, the answer is `READING_USAGE` (`reading harness usage`).
3. Paid types whose allowance has 0 left in a window are removed. When no type is left, the answer is the "used up" reason of the type that could take the card first: the one whose used-up windows have all reset earliest. The reason shows that time, and no time when one of them has no known reset.
4. `prefer(types, …)` applies the seven steps of F§4 as successive filters. Step 1 never removes a free type, and a free type that remains after step 2 leaves only the free ones, which go to step 7. "Within one hour" is `0 < short_reset − now <= 3600`. "Less than 20 points" is `best − left < 20`, where `best` is the highest value among the types compared. An unknown reset sorts last. Step 2 uses the two maker and harness values of today's `preference`, and step 7 its last two.

`choose_type` stays pure. When `dispatch` gets `READING_USAGE` for a card, it collects the stale harnesses of the card's paid types with room (`stale_for`, which shares the code that computes `roomy`), calls `usage.refresh` with them at once, records the reason and goes on with the walk.

**Waking up.** When the last dispatch step requested at least one reading, the dispatcher's wait before the next cycle ends as soon as all of them have ended. A step that requested none leaves the wait as it is. The extra delay is thus the reading (1 to 6 seconds measured, 30 at most), the one-second step of the wait and the work of one cycle. On this project's board a cycle takes about 23 seconds, 20 of them the wait, so its work takes about 3. The bound of F§3 holds while a cycle's work stays under 25 seconds. Meanwhile `HOLD`, user moves and stop requests are handled as usual.

The `assigned` event gains `usage`: for each type of `roomy`, whether it is free, what was left in both windows and their resets, with null for an unknown allowance. `inspector_dispatch.choose`, `teamreview` and `partners` do not use the allowance.

## 7. `kankan up`

`up` waits for the dispatcher's next completed cycle and reports the instances that cycle started. The first cycle after a start normally asks for readings, so `wait_started` goes on while the last cycle's reasons contain `READING_USAGE`, and collects `started` from every cycle it sees after `before`. Its deadline grows once by `READ_SECONDS` when it sees that reason. When the deadline passes and at least one cycle was completed, it goes on with what it collected, and `up` says that some cards still wait for the harness usage and that the dispatcher starts their instances next (`UP_READING_USAGE`).

## 8. `kankan status`

**Implements F§5.** `diag.status` adds `usage`, a list with one entry per harness that serves a phase, in harness order: `harness`, `short` and `week` (`name`, `left`, `resets_at` as an ISO date, or null), `read_at`, `failed` (the last attempt failed) and `reason` (null when the allowance is known). It reads the cache only. The reasons are `not read yet`, `reading failed`, `not reported by the harness` and `not supported`. `status_text` prints the section after the `Logged out` and `Usage limit` lines, with percentages rounded down to whole numbers and `<1%` for less than one. The texts are in `messages.py`.

## 9. Errors

| Situation | Effect |
|---|---|
| Program missing, deadline, exit without an answer, unexpected text or screen | the attempt failed: `tried_at` and `error` written, the last successful reading kept (F§3) |
| Neither window in a valid answer | a successful reading with both windows null: unknown allowance |
| Harness logged out | not read; the types cannot take cards anyway |
| `usage.json` unreadable or not writable | no known allowance; `usage_failed` logged; the requested reading counts as ended |
| Dispatcher killed during a reading | the Codex command ends when its input closes, Claude Code's ends by itself after answering, Devin within its `timeout`; the next reading with the same key ends a leftover tmux server |

## 10. Test strategy

- **`tests/test_usage.py`** (new). Parsers on fixtures in `tests/fixtures/usage/`, taken from real answers of the sources in [§1](#1-evidence) (not always the readings quoted there) with account names, IDs and the activity report removed: percentages, resets, missing windows, a value above 100, a changed text, text after a complete row, a reset that cannot be read. `_converse` with small scripts: an answer that needs the input kept open, no answer, a child process that outlives the deadline. The Devin protocol on a private tmux server with a script that draws the saved screens, including a lost submit key and two simultaneous readings with different commands. Cache and scheduling with a fake reader and the virtual clock: ages, the end of a window, two processes, a failure that keeps the last reading, a disabled reading that is neither stale nor due.
- **`tests/test_adapters_v2.py`:** the key's validation, `null`; `parse_resume` across the end of the year.
- **`tests/test_choose_type.py`:** every row of F§4's two tables, the two cases of F§6 test 4, unknown allowances, the "used up" reasons, exact limits (10, 20, one hour), and stale harnesses before the allowance. For free types: chosen with a stale, unknown or used-up allowance; chosen with a stale paid candidate, except when that candidate is a more independent reviewer; not blocked by a `limited` instance or a model-check episode of a paid type, blocked by those of a free type, also when both kinds are present; blocked by a logout, a failed check, a working instance and the maximum. `free` for a free model, a fusion with a paid lead and free sidekick, a model without `cost` and a name that does not parse. The existing tests pass unchanged.
- **`tests/test_dispatcher_cycle.py`:** a card waits with `reading harness usage` and is assigned in the next cycle; a card that a free type takes is assigned in its first cycle, and no reading is requested for it; with the virtual clock and a reading that lasts 30 seconds, it is assigned within one minute; the wait ends early after a request and lasts `wait_poll_seconds` without one; a harness whose reading is disabled still takes cards; a cycle longer than `FRESH_SECONDS` does not ask again in the next step, and asks again in a later one; a reading that ends between the walk and the recheck does not skip the card; a used-up harness takes the card after its reset.
- **`tests/test_inspector_dispatch.py`:** the existing tests pass unchanged: a `limited` instance of any type still excludes its harness.
- **`tests/test_up.py`, `tests/test_status.py`:** §7 and §8.
- **By hand, once, before integration:** `usage.read` for the three installed harnesses against their own screens (F§6 tests 1 and 8).
