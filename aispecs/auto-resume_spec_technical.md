# Stalled agents resume by themselves — technical specification

Implements [auto-resume F](auto-resume_spec_functional.md). It generalizes [agy-quota-resume T](agy-quota-resume_spec_technical.md) from Antigravity to every harness with a known input line, and adds the recovery from temporary errors. It amends [agents T§2.2](workflowagents_spec_technical.md#22-keys), [T§4.6](workflowagents_spec_technical.md#46-instance-state), [T§5.2](workflowagents_spec_technical.md#52-the-step), [T§5.5](workflowagents_spec_technical.md#55-writes-and-confirmed-delivery), [T§5.6](workflowagents_spec_technical.md#56-suspension), [T§5.8](workflowagents_spec_technical.md#58-usage-limits), [T§5.9](workflowagents_spec_technical.md#59-unrecognized-screens), [T§7.3](workflowagents_spec_technical.md#73-kankan-stop) and [T§7.6](workflowagents_spec_technical.md#76-stop-requests-during-limits-and-logouts), [operations T§9.1](workflowops_spec_technical.md#91-kankan-status), [limit-reassign T§1 and T§4](limit-reassign_spec_technical.md#1-state-and-offer), [approval-wait T](approval-wait_spec_technical.md), [resume-prompt T§4](resume-prompt_spec_technical.md#4-usage-limits) and [agent-stops T§3.3–3.6](agent-stops_spec_technical.md#33-what-resets-the-reminder-allowance-note_kankan_message).

The card names the dispatcher. The instance's launcher does the work instead: it alone reads the agent's screen at every poll, owns the pane and the held card, and already hosts the Antigravity recovery. The dispatcher is unchanged.

## 1. Evidence

Observed on 2027-01-01 with codex-cli 0.180.0, Devin 3000.18.13 and tmux 3.4, in private tmux servers and without a model call. Codex ran with a throwaway `CODEX_HOME`, `--no-daemon` and a model provider pointing at a local HTTP server that answered with each error, so its error rows are real and only the cause is simulated.

| Subject | Observation |
|---|---|
| Codex input line | A `›` row between two rules, then one or more status rows and the footer `← for agents · ? for shortcuts`, which can end with a warning count. The footer shows only while the input line is empty; any draft hides it. A long text wraps into rows indented by two spaces. |
| Devin input line | A `❭` row between two rules, then the `<model> · bypass` row, which stays with a draft. An empty line shows `Ask Devin to build features, fix bugs, or work on your code` at rest and `Guide Devin while it works` during a turn. Wrapping as in Codex. |
| Both | The cursor is at column 2 of an empty line and behind the text of a pasted one. `session_activity` does not change on `send-keys` or `paste-buffer`. |
| Devin `/usage` | Typed, it opens a one-row suggestion below the status row. Submitted with the quota used up, it is echoed as `┃ /usage … 19:53` and answered within 5 s by `Daily` and `Weekly` rows such as `100% used · resets in 1d 13h`. No model is called. |
| Devin quota stop | In a real kankan session: ` ▲ Quota exhausted` and two indented rows that name the used-up allowance but no reset, above an empty input line. In its pane of 79x19, the 12-row report then pushed the notice off the visible screen. |
| Codex usage limit | The server's `usage_limit_reached` is drawn as `■ You’ve hit your usage limit. … or try again at 9:58 PM.`, wrapped anywhere, also between `9:58` and `PM.`. The displayed minute is the server's reset with its seconds cut off. |
| `resume` in Codex | Echoed as `› resume`; the turn shows `• Working (0s • esc to interrupt)` and continues the conversation. A repeated limit or error is drawn below the echo. |
| Codex without a network | Codex stays in its turn with `• Reconnecting... waiting for network (13s • esc to interrupt)`. It is a working screen and needs nothing. |

After its own retries Codex ends the turn with one of these rows, always marked `■`, as the last thing above the input line. Today each of these screens is classified `ready`.

| Cause | Row |
|---|---|
| HTTP 503, 529 | `■ unexpected status 503 Service Unavailable: <message>, url: <url>` |
| HTTP 500 | `■ We’re currently experiencing high demand, which may cause temporary errors.` |
| HTTP 429 that is no usage limit | `■ exceeded retry limit, last status: 429 Too Many Requests. …` |
| `server_is_overloaded` | `■ Selected model is at capacity. Please try a different model.` |
| The answer ends early | `■ stream disconnected before completion: stream closed before response.completed` |
| A failure reported in the answer | `■ stream disconnected before completion: <message>` |
| Content filter, **not temporary** | `■ stream disconnected before completion: Incomplete response returned, reason: content_filter` |

Not observed: what Devin shows after a `resume` with its quota used up, and a real quota stop of either harness followed by this recovery. Both are verified at the first occurrence from the launcher log (§9).

## 2. Modules and state

| Module | Content |
|---|---|
| `kankan/resume_input.py` (new) | The screen layouts (§3) and the guarded typing of one text (§4), moved out of `agy_quota_resume.py` and extended. |
| `kankan/auto_resume.py` (renamed from `agy_quota_resume.py`) | The recovery from usage limits (§5) and the suspension at the reset (§6). |
| `kankan/overload_resume.py` (new) | The recovery from temporary errors (§7). |

`resume_input.LAYOUTS` maps a program (`adapters.program`) to its layout: `agy`, `codex` and `devin`. Every test on the Antigravity program in the recovery, in `Launcher.track_limit` and in `Launcher.leave_limit` becomes `resume_input.layout(harness) is not None`. Claude Code has no layout, so nothing of this specification runs for it (F§1).

`InstanceState.agy_recovery` becomes `limit_recovery`, with the same fields. `InstanceState.from_dict` reads a saved `agy_recovery` into it when `limit_recovery` is absent, so a stall survives the update. A new field `overload` holds what `kankan status` shows of a temporary error: card, assignment, the error's text, `next_at`, `attempts`, the time of the give-up and `reason`. Both are cleared wherever `agy_recovery` is today; `overload` also when the agent process changes, which restarts the count (F§4).

`Launcher.agy` becomes `Launcher.recovery`. Its `Attempt` keeps the evidence of work and the held prompt, and delegates phase, activity baseline, waiting times and failure to one `resume_input.Typing` object. `Launcher.overload` has its own `Typing`.

## 3. Screen layouts

A layout parses a fresh visible capture into one `Screen`: the rows, the composer (its first row and its text rows), `idle` (empty input line of an agent at rest), `working`, the rows where a given submitted text is echoed, and Antigravity's menu selection.

| Layout | `idle` | `working` | Echo of a submitted text |
|---|---|---|---|
| Antigravity | as today: an empty `>` row and `? for shortcuts` | footer `esc to cancel` | `> <text>` below a rule |
| Codex | one composer row, and the footer `← for agents · ? for shortcuts` below the lower rule | a `•` or `◦` progress row named `Working` or beginning with `Reconnecting…`, followed by the timer and `esc to interrupt` and an optional background terminal suffix, above the composer | a `›` row above the composer |
| Devin | `devin_composer` is `empty` with the resting placeholder | `devin_working_composer` | a `│` or `┃` block, read with `_devin_echo_text` |

The composer is the last one between two rules; without it nothing is typed (reason `screen`). For Codex, only a progress row immediately above the composer, ignoring blank rows, counts as work. Earlier transcript rows do not prevent recovery. An echo is matched by the beginning of the text, so that a wrapped suspension request is found too. It is new when more echoes show than before the paste, or, since an older one can scroll off a low pane, when other rows follow the last echo than before the paste.

The composer *holds* a text when its rows, without marker, indentation and whitespace, equal the text without whitespace, and the layout is not `idle`. This accepts any wrapping and rejects any addition.

## 4. Typing a text

`resume_input` offers one sequence for `resume`, for the suspension request and for Devin's `/usage`. It keeps the rules of [agy-quota-resume T§3–4](agy-quota-resume_spec_technical.md#3-launcher-ordering-and-write-guards): no client attached, a quiet session, an input line empty for 2 s, the live board check, a new capture, then a guarded paste, and the submit key only once the composer holds exactly the text. Only one input is sent per step, and an input that may have arrived is never sent twice. A failed tmux guard, including a pane left in copy mode, shows a waiting reason and retries every 5 s. For temporary errors, a guard that still withholds input after `confirm_seconds` counts as a failed attempt. Antigravity's menu remains a stage before the paste.

The fixed patterns used by `Tmux.guarded_input` per layout are:

| Layout | Before the paste | Before the submit key |
|---|---|---|
| Codex | the `← for agents` footer at its row | that footer absent |
| Devin | the resting placeholder at its row, with `.` for each comma | that placeholder absent |
| Antigravity | as today | `? for shortcuts` absent |

The cursor is also checked: at the start of the composer before the paste, behind the text before the submit key. The one-row patterns `› resume`, `❭ resume`, `❭ /usage` and `> resume` are pinned as today. A suspension request is checked row by row inside tmux against the captured composer and the position of its lower rule or following status row, in addition to the session activity. The tmux guard escapes commas, closing braces and hashes in its format. If the draft cannot be located unambiguously, the guard leaves it in the composer for the user to clear. A layout with no distinct lower rule or status row uses the cursor position at the end of the draft. A suspension request whose earlier echo is still visible with the same composer marker uses wider spacing between words, so tmux can distinguish the new draft from the echo. tmux 3.4 evaluates these patterns with their non-ASCII characters correctly, also without a UTF-8 locale in the environment.

A typed `resume` continues the interrupted turn, so it no longer calls `forget_turn`: the marker of a forwarded comment's turn survives ([approval-wait T§2](approval-wait_spec_technical.md#2-recognizing-an-abandoned-forwarded-turn)), and an agent that then answers without a signal returns to its approval wait instead of getting `Error`. The suspension request still discards the marker. Every submitted `resume` or suspension request calls `note_kankan_message`, as today's `resume` does; `/usage` does not.

The board check `_allowed` moves here as `allowed(launcher, suspension)`. With `suspension` it requires that the card still asks for it (on `HOLD`, moved, gone, or given the `question` label); without, that it does not. The reassignment poll and the test for the state `limited` stay with the caller in `auto_resume`. kankan types nothing while the delivery of an earlier input is unresolved.

## 5. Usage limits

**Implements F§2.** The engine of [agy-quota-resume T§1–3](agy-quota-resume_spec_technical.md#1-observation-and-deadline) applies to all layouts: the pinned deadline, the repeated estimate, restart, login, reassignment and retirement, graceful stop, outage, and the proof that the turn goes on. What differs:

- **Reset text.** Antigravity's token still comes from `limit_row`. For Codex and Devin it comes from `Classification.resume_window`, which already joins the wrapped rows: the text after `try again` or `reset(s)`, up to the end of its sentence. This keeps the rest of the capture, which `resume_window` can contain, out of the token.
- **Devin's report.** When the blocking row is `DEVIN_QUOTA_BANNER` and states no reset, the sequence of §4 types `/usage` once for that report, before the deadline rules apply and without a board check. It replaces the paste in `Launcher.track_limit` and `devin_usage_requested`. While it cannot be typed, the status gives the blocking reason. If a user interrupts the sequence before submission, kankan starts it again once the session is unattended and the composer is empty. An exhausted row then supplies the token. In a low pane the report pushes the notice off the visible screen, which then classifies as `ready`: while the report kankan asked for is the last thing above an empty input line, `auto_resume.current_notice` reads it as the limit itself. A limit repeated after `resume` is a new report without a reset, so `/usage` is typed again. Without a usable answer the reset stays unknown. The classification is ignored while the suggestion row is open.
- **Countdowns.** Devin shows `1d 13h` without minutes, so the computed reset can be up to an hour early. The `resume` then meets the limit again, and the new report, now with minutes, gives the next attempt. No margin is added.
- **The task prompt met the limit.** `complete_write` for a prompt answered by a limit applies to all layouts. For Devin it also requires the prompt's echo (`devin_new_echo`), for which `devindelivery.evidence` accepts a `limit` screen.
- **Dialogs.** `answer_dialogs` already answers Codex's `model_switch` with `3` before limit tracking, so no change is needed.

**A notice older than the card.** A limit met right after an agent finished its card stays on the idle instance's screen. When the instance then takes a card, today the notice stalls it before its prompt is sent, and nothing would ever end that stall. The launcher therefore reads such a screen as `ready` when the card's first prompt is unsent and the layout is `idle`. The new conversation and the prompt are sent; if the limit still holds, the harness answers with a new notice and the rules above apply. An open Antigravity menu is not `idle` and behaves as today.

## 6. Suspension at the reset

**Implements F§3.** A pending `suspend_requested` no longer stops `act` with the reason `suspension`. Once the deadline is due, the sequence types `SUSPEND_REQUEST` instead of `resume`. A held replacement still releases its prompt, as today.

`suspend_cause` is recorded before the submit key, as `send_suspension` does, so that an agent that gives the card back at once is not refused ([agent-stops T§1.2](agent-stops_spec_technical.md#12-delivery-protocol-partners-suite-tickets-and-pending-suspensions)); it is removed when the input was withheld or the limit answers. `suspend_requested` stays until the turn is proved to go on. Then the request is cleared and the instance leaves `limited` for `suspending`; if it waited for the user before the stall, the waiting labels are cleared as `forward.step` does. A `resume` already pasted when the card is suspended is still submitted, and the request follows once the turn goes on, as if the change had come a second later; withholding the key would leave a draft that blocks both. If the limit answers instead, the request is still pending and is typed after the new reset. `board_check` withdraws it, as today, when the user undoes the change. A change undone between the submission and a repeated limit leaves the request in the conversation: the agent may then give the card back, and the card is taken again.

## 7. Temporary errors

**Implements F§4.**

**Recognition.** A new adapter key `temporary_error` lists regular expressions. It is empty by default and shipped for Codex only, each pattern starting with the `■` marker:

| Recognized | Not recognized |
|---|---|
| `unexpected status 5xx` | other status codes |
| `exceeded retry limit, last status:` 429 or 5xx | other status codes |
| `We’re currently experiencing high demand` | |
| `Selected model is at capacity` | |
| `stream disconnected before completion:` | the same followed by `Incomplete response returned` |

`overload_resume.message(adapter, screen)` joins the last block of non-blank rows above the composer and returns it when `adapters.temporary_error` finds that it starts with a match. The marker makes it stricter than F§4 requires: text of the agent's own reply is marked `•` and never matches. `load_adapter` validates the key like `limit`, and overrides in `agents.json` apply.

**Opening.** `overload_resume.observe` runs in every step next to `auto_resume.observe`, before the board check, so that an error is also seen during an outage. It opens a record with `next_at` 10 minutes later when it finds an error in `working` or `suspending`, with a held card, no queued or unconfirmed write, no unread signal, no full test run of the task that is open or whose result the agent has not got, and no usage limit. This uses the composer and final transcript block, which work even when a draft hides Codex's footer or earlier prose matches the adapter's working patterns. Such a test run is left to `suitewait.forgotten`, which puts the instance into its wait.

**While it is open** and the error is the last thing shown, `screenwatch` is skipped, also in `outage_step`, and `working` returns after the signal and the suspension, before the harness question, the approval wait and the inactivity rule, each of which would misread the idle screen. So neither the reminder nor the `Error` of [agent-stops T§3.6](agent-stops_spec_technical.md#36-check_inactivity-step-logic) is reached, also after the give-up; `clear_stopped` is called in every such step, and `outage_step` skips `outage_stop`, so that the agent is not shown as `stopped`.

**Retry.** From `next_at` on, the sequence of §4 types `resume`. Each sequence adds 1 to `attempts`, whether it was submitted or failed on the way, and gives the `Typing` a fresh start. When the draft was pasted and only its guarded submit was withheld, the next attempt checks the same draft. The withheld reason stays visible during the backoff. The next one is due 10 minutes after the error is seen again or the sequence failed. After a submission, an error shown with an empty input line counts as new once 3 s have passed, and one above a `resume` that is still in the input line once `confirm_seconds` have; no echo is counted, because Codex can fail within one poll. A `resume` left in the input line by a failed sequence shows as `draft`.

**End.** A new error, or a failed sequence, with `attempts` at 6 sets `gave_up` instead of `next_at`, and `Error` with cause `overload`, the comment of F§4 and the usual attribution. The comment's operation ID is `overload-<task id>-<time of the give-up>`, with the time kept in the record, so that a retried call posts it once and a later give-up posts its own. The quoted error has its rows joined, backticks replaced and at most 300 characters. A failed board call is retried every `wait_poll_seconds`.

**Progress.** `observe` updates an existing record in every step and launcher state, whatever the classification:

- When the error is no longer the last thing shown, the record is inactive: `screenwatch`, `working`, status and stop behave as without it. It keeps `attempts`, so that an error that appears later, also after the echo of `resume` was seen alone, continues the count.
- `attempts` return to 0 when `task_activity` is newer than the last submission (or than the give-up, which starts new attempts at the next error), or when working screens since the last error add up to 10 minutes. Screens without a current progress row in between add nothing and take nothing away.
- Any signal, and any state other than `working` and `suspending`, closes the record. So does a usage limit, and a full test run asked for since the error.
- `Error` is removed when its recorded cause is `overload` and the agent has worked for 10 s or has given any signal. The cause is persisted, so this also holds after a restart.

**Stop and suspension.** With an active record, also after the give-up, and no completion signal, a stop request ends the launcher at once with the card, in `step` and in `outage_step`. A pending suspension is sent by the existing path as soon as the input line is free, without waiting for `next_at`. If a retry was already pasted, its exact draft is submitted first and the suspension follows once the input line is free. A reversal of the suspension leaves the retry to continue. If a withheld submit leaves the draft in the input line, clearing it lets the normal suspension path run, including after give-up.

## 8. Order of a step

1. Screen; `auto_resume.observe` and `overload_resume.observe`; board check, or `outage_step`.
2. Login; delivery; dialogs; stopping and starting.
3. `screenwatch`, unless either recovery is open.
4. Turn and limit tracking. In `limited`: reassignment poll, board check, graceful stop, `auto_resume.act`.
5. Board check; graceful stop with an open temporary error; writes; `working` with `overload_resume.act` after the signal and the suspension.

`report_limit_stop` remains for a stall without a recovery, hence for Claude Code (F§2).

## 9. Status and log

**Implements F§5.** `quota_recovery` keeps its form `{reason, reset_at}`. The reason `suspension` is no longer stored: `status_entry` derives it from a pending `suspend_requested` of the held task, when the reset is known and no other reason is stored. Its text gets the time. A new optional object `overload_recovery` has `{reason, next_at, attempts, gave_up}`; `reason` is `attached`, `draft`, `screen`, `delivery` or `null`, with the texts of `QUOTA_RECOVERY_REASONS`, except that `screen` mentions no reassignment offer. The texts are in `messages.py`.

The launcher logs `auto_resume_*` in place of `agy_quota_*` (`reported`, `waiting`, `input`, `repeated`, `stopped`, `released`, `check_failed`, and `usage_asked`), and `overload_*` (`seen`, `input`, `gave_up`, `ended`). Apart from the error's own text, no screen content is logged.

## 10. Documentation

**Implements F§6.** The references are found by searching for the script's name, without its extension and ignoring case, in all tracked files. On 2027-01-01 these were 8 specifications, 2 documents, 3 modules and 3 test files. Explanations that stay:

- agents' sessions have the configured prefix, so that users and tools tell them from kankan's own sessions, which are hidden behind `<prefix>x-`;
- the resume word is a constant that whoever types it uses, by hand or kankan itself;
- the busy and limit patterns in the adapter notes were not taken from a captured screen.

[Operations F§10](workflowops_spec_functional.md#10-acceptance-tests) test 19 then checks the two kinds of names, and its two tests are renamed, also in `tests/test_acceptance_index.py`.

The specifications named in F and above are amended. The [Kanban requirements](kanban_requirements.md) extend the live card read before a recovery input from Antigravity to Codex and Devin, and to temporary errors.

## 11. Tests

| Level | Content |
|---|---|
| Parsers | Every layout on captured screens: idle, draft, draft with the cursor at its start, pasted `resume`, wrapped suspension request at 80 and 200 columns, working, echo, Devin's suggestion row. The token from the wrapped Codex rows. |
| Classification | One fixture per row of the error table in §1, the content filter as the negative case, an error quoted in a reply, and an error followed by other output. |
| Launcher, virtual time | F§7 tests 1–15 with fake Codex and Devin panes next to `AgyTmux`, sharing its guard. The Antigravity tests stay and prove that the move changes nothing but the suspension. |
| tmux | The guard with the Codex and Devin patterns on an isolated server: sent, and withheld after a typed character. |
| State | A saved `agy_recovery` is read as `limit_recovery`. |

`test_other_harnesses_get_no_automatic_quota_recovery` remains for Claude Code. Existing tests that end a Codex or Devin stall with a single ready screen must show work for 10 s or an answer below the echo. F§7 test 16 is a search made once, not a permanent test.

## 12. Known limitations

- A temporary error whose text contains a blank line, or that Codex follows with another row, is not recognized. The agent then gets `Error` for inactivity, as today.
- A Codex or Devin update that changes the input line stops the typing with the reason `screen`; nothing wrong is typed.
- kankan sees a user who is attached with a tmux client. A tool that types into the pane from outside leaves no trace, except in the text of the input line.
- In a pane so low that the echo of an earlier `resume` scrolls off as the new one appears, a limit that answers with exactly the same text as before is not told from the earlier one. The instance then waits for the user with the reason `delivery`.
- If the user withdraws or changes a suspension between the paste and the submit key during quota recovery, the unsent draft may need to be cleared in the terminal before recovery can continue.
