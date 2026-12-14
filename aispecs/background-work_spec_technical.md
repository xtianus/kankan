# Agents' background work — technical specification

How kankan and its agents implement [background work F§1–F§6](background-work_spec_functional.md). It changes the adapter keys ([agents T§2.2](v0.2/workflowagents_spec_technical.md#22-keys)), screen classification ([agents T§5.4](v0.2/workflowagents_spec_technical.md#54-screen-classification)), inactivity ([agents T§5.10](v0.2/workflowagents_spec_technical.md#510-inactivity)), the instance state ([agents T§4.6](v0.2/workflowagents_spec_technical.md#46-instance-state)), `kankan adapter check`, the checks of `kankan note` ([skills T§5.1](v0.2/workflowskills_spec_technical.md#51-identification-and-checks-common-to-all)) and the `kankan-workflow` skill ([skills T§4.1](v0.2/workflowskills_spec_technical.md#41-kankan-workflow)).

## 1. Evidence

Observed with Claude Code 2.1.347 on 2026-12-14, on a scratch tmux server (a Haiku agent asked to run `sleep 240` with `run_in_background` and end its turn), and in kankan's audit log of the incident (`screen_unrecognized`, 21:41:05Z):

| Moment | What the screen shows |
|---|---|
| ready, one background shell running | the closing line of the turn `✻ Sautéed for 2s · done 11:22 PM · 1 shell still running`; below the composer line `❯`, the footer `⏵⏵ bypass permissions on · 1 shell · ← for agents · ↓ to manage` |
| working, one background shell running | the footer `⏵⏵ bypass permissions on · 1 shell · esc to interrupt · ↓ to manage` |
| after the shell ended | Claude Code rewrote the closing line to `✻ Sautéed for 2s · done 11:22 PM` and dropped `· 1 shell` from the footer; it woke the agent with `● Background command "…" completed (exit code 0)` and the agent took a turn by itself |
| the panel opened from `↓ to manage` | `Status: running`, `Runtime: 27m 8s`, `Command: …`, `← to go back · x to stop · enter/space to close · esc to close`; no `❯` composer line (classified `unknown`) |

The footer is the current indication: it is redrawn with the screen, and it is below the composer. The closing line of a turn is part of the conversation; it was rewritten here, but kankan does not rely on that. The plural (`· 2 shells ·`) and the footer in the other permission modes (`⏵⏵ auto mode on`, `⏸ manual mode on`, `⏵⏵ accept edits on`, `⏸ plan mode on`, each followed by the count) were observed on a live screen at implementation, recorded in [`docs/adapter-notes.md`](../docs/adapter-notes.md#background-shells-2026-12-14); a footer without a mode indicator was not, and the pattern below also accepts a footer starting with the count. Codex is not observed showing background work: its `background` list is empty.

## 2. Adapter key `background`

**Implements F§3 (recognition).** A new optional adapter key, a list of case-insensitive regular expressions like the other screen keys ([agents T§2.2](v0.2/workflowagents_spec_technical.md#22-keys)), default `[]`.

- `Adapter.background: List[str]`, validated explicitly in `adapters.py`: a JSON list (a bare string is refused, not iterated), of non-empty strings, each compiling; otherwise a `config_error` naming the key, alert A1, as for any invalid adapter.
- Shipped value for `claude`: `["(^|·)\\s*[1-9]\\d*\\s+shells?\\s*(·|$)"]` (a positive count only; at the start of the footer or after a `·`). For `codex`: `[]`.
- **Region.** The patterns are matched only on the lines of the tail **below the last `prompt_line` match** (the composer and what follows it: status line, footer). A tail without a `prompt_line` match has no background work. This keeps the conversation's lines, such as a closing line still ending in `1 shell still running` or an earlier submitted prompt (`❯ …`, which also matches `prompt_line`), out of the match ([F§5](background-work_spec_functional.md#5-acceptance-tests) test 4): on a ready screen the last `prompt_line` match is the composer, and a screen without its composer (the running-command panel) is not `ready`.
- **Function.** `adapters.background(adapter, text) -> Optional[str]` returns the first matching pattern on that region, or `None`. `classify` calls it only when the result is `ready` and stores it in a new field `Classification.background: Optional[str]` (always `None` for other states). The classification order and the other states are unchanged.

## 3. The launcher

**Implements F§3 (what kankan does).** Changes `Launcher.check_inactivity` ([agents T§5.10](v0.2/workflowagents_spec_technical.md#510-inactivity)). It still runs only from `working()`, after the signal, the pending suspension and the harness prompt step, so a signal, a pending suspension request and a harness prompt keep their precedence. When the ready time reaches the limit (`idle_ready_minutes`, ×3 while `suspending`):

1. **Reminder.** When all hold: the launcher state is `working` (not `suspending`); the task's kind is not `question`; the current classification has `background`; and `InstanceState.background_reminder` differs from the task's `assignment`, then:
   - if `can_write(cls)` (ready screen, settled, no recent typing; never queued) is false, return without reporting: the check repeats at the next step, still past the limit;
   - otherwise, immediately before writing, capture and classify the pane again and re-read the instance state: write nothing (and report nothing in this step) when the new classification is not `ready` with `background`, a signal of the task is present, or a suspension request is pending; the next step decides again;
   - then record `background_reminder = task["assignment"]` in the instance state (one `update`) **before** pasting, so a launcher that dies between the two never writes a second reminder (a reminder recorded and not written ends with the `Error` at the next limit); paste `messages.BACKGROUND_REMINDER`, log `background_reminder` with the card and the matching pattern, and set `ready_since = None` so the inactivity time starts again from the next ready step (one screen poll later).
2. **Error.** Otherwise, as today: `inactivity_reported = True`; nothing on a question card; `Error` (cause `inactivity`, op-id `inactive-<task>`) with `messages.NO_SIGNAL_BACKGROUND` (formatted with the instance's session name, as `harness_question` builds it) when `cls.background` is set, else `messages.NO_SIGNAL`.

- **Persistence.** `background_reminder: Optional[str]` is a new field of `InstanceState` (default `None`, read with unknown-key tolerance like the other fields). It holds the assignment ID, which stays the same across launcher restarts and new task IDs of one holding (`task_id = <assignment>-<restarts>`) and changes when the card is assigned again. No reset is needed when a task ends; the comparison does it.
- **Delivery.** The reminder is not a confirmed delivery: no `delivery` record, no retry. An agent that does not take it stays ready and gets the `Error` at the next limit.
- **Texts.** `messages.BACKGROUND_REMINDER` and `messages.NO_SIGNAL_BACKGROUND` are the texts of [F§3](background-work_spec_functional.md#3-what-kankan-does), the latter with `{session}` and `{instance}` fields (`kankan instance recover <instance> --kill`).
- **Harness prompts.** Unchanged: a harness prompt is not a ready screen, so it restarts the ready time, and its question after `harness_ready_seconds` comes long before the inactivity time.

## 3a. `kankan note` while suspended

**Implements F§2.5 (the progress note before giving the card back).** `agentcmds.note` reads the card with `locked_card(ctx, check=False)`: like `yield`, it is exempt from the list and `HOLD` checks ([skills T§5.1](v0.2/workflowskills_spec_technical.md#51-identification-and-checks-common-to-all)), so the holder can comment on a card on `HOLD` or moved by the user until it yields. The ownership checks (instance session, holder, assignment) are unchanged, so a released card refuses it with `not_owner`.

## 4. `kankan adapter check`

**Implements F§3 (adapter check).** `diag.adapter_check` adds `background` (the matching pattern or `null`) to its JSON data, and a line `background work: <pattern>` to its text when set. A saved screen is checked the same way.

## 5. The `kankan-workflow` skill

**Implements F§2.** A new section `## Processes you start` in `kankan/skills/kankan-workflow/SKILL.md`, before `## Suspension`, in the skill's imperative style:

- While a process you started is running, keep your turn: wait for it and read its outcome before you go on. Never end your turn to wait for it, and do not rely on your harness to wake you when background work ends, even when it offers to.
- Run commands in the foreground. Start one in the background only to run several at once (such as team review teammates), to work while it runs, or when it may last longer than your harness lets one command run. Then wait for it in the same turn with repeated bounded waits, each shorter than that limit, and read its exit status, for example: start it with `nohup sh -c '<command>; echo "exit $?"' > <log> 2>&1 &`, keep its PID, wait with `timeout 540 tail --pid=<pid> -f /dev/null` until it has exited, then read the log's last line.
- Between two waits, run `kankan task --json`: on `hold: true` or `kind: hold_wip`, follow Suspension.
- Before any agent command other than `task`, `note`, `teamreview` and `card add` (they end your work for now, give the card back, or let kankan synchronize, verify or integrate your branch), wait for every process you started or stop the ones you no longer need. If a process must outlive your turn, ask the user (`kankan ask`; `kankan fail` in a phase without `ask`) instead.

`## Suspension` gains one sentence: stop the processes you started instead of waiting for them, and when stopping one leaves something half done, say so with `kankan note` before `kankan yield` (accepted while suspended, [§3a](#3a-kankan-note-while-suspended)).

[Skills T§4.1](v0.2/workflowskills_spec_technical.md#41-kankan-workflow) gains a corresponding item 12 when the specification is consolidated.

## 6. Documentation

- [`docs/user-manual.md`](../docs/user-manual.md): where the inactivity `Error` and `idle_ready_minutes` are described, the reminder and the `Error` that names running background work; that `kankan instance recover --kill` ends the agent's processes.
- [`docs/adapter-notes.md`](../docs/adapter-notes.md): the screens of [§1](#1-evidence), with the harness version and date.
- [`aispecs/kanban_requirements.md`](kanban_requirements.md) is unchanged: the `Error` label and comment use the existing calls.

## 7. Test strategy

- `tests/test_adapters_v2.py`: `background` validation (a bare string, an empty string, an invalid regex); `classify` on saved screens: the observed ready screen with `· 1 shell` → `ready` with `background`; the same screen after the shell ended → `ready` without; a screen whose conversation still shows `1 shell still running` above the composer but whose footer has none → without; a plural `· 2 shells ·` → with; `· 0 shells` → without; a footer starting with `1 shell ·` → with; `· 1 shell ·` in a conversation line above the composer only → without; a working screen with `· 1 shell` → `working`, `background` `None`; the running-command panel → `unknown`; a Codex ready screen → without.
- `tests/test_limits.py` (launcher with fake screens, `idle_ready_minutes=1`): reminder once then `Error` with `NO_SIGNAL_BACKGROUND` (F§5 tests 1–2); no background → `NO_SIGNAL` after a reminder earlier in the holding (test 3); Codex adapter → `NO_SIGNAL`, no write (test 5); the agent working before the limit → nothing (test 6); a new launcher on the same assignment → `Error`, no second reminder, and a new assignment → a reminder (test 7); a due reminder with a signal, a pending suspension, or a screen no longer showing background work → not written (test 8); a question card → nothing (test 9); recent client activity → the reminder waits and no `Error` is set meanwhile (test 10), and the shell ending while it waits → no reminder; the state recorded before the paste (a failing paste after the record → no second reminder); a merge-request card → reminder; a `waitinguser` round trip on the same holding → no second reminder; `suspending` → `Error` at ×3, no reminder, with `NO_SIGNAL_BACKGROUND` when the screen shows background work (step 2 of [§3](#3-the-launcher)).
- `tests/test_agentcmds.py`: `kankan note` succeeds on a held card with `HOLD` and on a card the user moved, and is refused with `not_owner` after the release.
- `tests/test_unrecognized_screen.py`: the panel of a running command opens an unrecognized-screen episode as today (test 11).
- `tests/test_skill_texts.py`: the shipped `kankan-workflow` contains the section `Processes you start` and the suspension sentence (test 12).
- `tests/test_status.py`: `diag.adapter_check` on a saved screen reports `background` in its data and text.
- The live agents run ([developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)) is not extended; the agent's own waiting behaviour is observed there and in the audit log, not asserted.
