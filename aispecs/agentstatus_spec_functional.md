# Agent status channel — functional specification

**Companion:** [`agentstatus_spec_technical.md`](agentstatus_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

kankan decides when it may type into an agent's session, and whether the agent took what it typed, only from what the agent's screen looks like ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)). A screen that looks ready is not always an agent that accepts input, and kankan never checks that a text it sent was taken.

**Observed case (2026-12-03, card `J3SCbSTr`, seat `codex-1`).** The seat claimed a review card whose role needed another model, so kankan restarted Codex 0.173 ([§21.3](spec_functional.md#213-model-and-effort)). About a second later kankan saw a ready screen and sent `/new`, then two seconds later the task prompt. Both went to Codex's loading splash, which shows the same prompt line and `? for shortcuts` as the real interface but appeared about three seconds before Codex could take input. Both texts were lost: no conversation started, the agent sat at an empty prompt, and the card got `Error` ("agent stopped without a signal") only after the 10-minute inactivity time. The same loss was reproduced outside kankan by sending `/new` and a prompt during the splash.

Some agents state their own condition while they run. Codex 0.173 does: it reports, through its terminal output, when it is idle, when it is working on a turn, when a turn is done and when it exits ([technical §1](agentstatus_spec_technical.md#1-observed-agent-behaviour)). This feature lets kankan use such statements, which it calls the agent's **status channel**:

1. kankan types the first text into an agent that has just started only after the agent has said it is ready, never on a screen that only looks ready ([§3](#3-first-write-after-a-start));
2. kankan checks that each text it sends to start a turn (and a new conversation, for an agent type that states one) was taken, sends it again once when it was not, and puts `Error` on the card when it still was not, at once instead of after the inactivity time ([§4](#4-confirmed-delivery));
3. an agent started or restarted for a task is not sent the new-conversation command, which has nothing to clear ([§5](#5-no-new-conversation-command-after-a-start));
4. the approach is general: an agent type declares its status channel in its adapter, and other agent types use the same rules once they offer one ([§6](#6-agent-types));
5. without a usable status channel, kankan no longer mistakes Codex's loading splash for a ready agent ([§3.1](#31-without-a-status-channel)).

## 2. Terms

- **Status channel:** a way in which an agent states its own condition to kankan, as opposed to kankan's reading of the agent's screen. Each agent type has at most one; Codex has one, Claude Code currently has none ([§6](#6-agent-types)).
- **Status:** what the channel last said, reduced to one of three: **ready** (the agent accepts input), **busy** (the agent works on a turn), **exited** (the agent is closing).
- **Listening:** kankan reads the status channel only during short periods around its own actions: from an agent's start until the agent is ready, and from each confirmed write until it is confirmed or the time for it runs out. Outside them it does not listen ([technical §3](agentstatus_spec_technical.md#3-why-kankan-listens-only-briefly)).
- **Confirmed write:** a text kankan sends to start a turn or a new conversation: the task prompt, the prompt of a Q&A turn, and the new-conversation command for an agent type whose channel states that a new conversation started (Codex's does not, [§4](#4-confirmed-delivery)). Answers to known dialogs and the trust window, the exit command, answers forwarded after `ask` and texts queued while the agent works are not confirmed writes (forwarded answers may become confirmed writes later, [technical §7](agentstatus_spec_technical.md#7-later-uses)).
- **Silent channel:** an agent whose type declares a status channel but which says nothing while it starts (for example an older version of the agent).

## 3. First write after a start

After an agent starts or restarts, and its type has a status channel, kankan sends its first text only when both are true:
- the screen is ready, as today;
- the channel has said ready, and has said nothing else for a short settle time (default 2 seconds), since the agent started.

The settle time covers the agent's own startup work: Codex says ready, then busy for about a second while it prepares its first conversation, then ready again.

When the channel says nothing although the screen has been ready for the silent time (default 20 seconds), the channel is silent: kankan records it in the audit log, writes as it does without a status channel, and does not listen to that agent again until it next starts. A silent channel never fails a start; the startup deadline ([technical §8.3](spec_technical.md#83-launcher-startup)) is unchanged. A channel that states a value kankan does not know (for example after an update of the agent) is treated as silent for that agent until it next starts.

### 3.1 Without a status channel

When the channel is silent, disabled, or unusable for a write (the user has their own pipe on the pane, [technical §4.2](agentstatus_spec_technical.md#42-pipe-command-and-its-bounds)), kankan relies on the screen as today, with one change for Codex: a Codex screen is ready only when it shows the real interface's hint line (`← for agents · ? for shortcuts`), which the loading splash does not show. This removes the case of [§1](#1-scope) but not every startup race: the real interface briefly shows ready before its own startup work. The settle time of chapter 31 covers the rest when it is implemented ([§8.1](#81-changes-to-chapter-31-not-implemented)).

## 4. Confirmed delivery

For an agent whose type has a status channel that is not silent, each confirmed write is followed by a check:

| Write | Taken when the channel says, after the write | Time allowed (default) |
|---|---|---|
| New-conversation command | only for an agent type that states a new conversation; Codex does not | 15 seconds |
| Task prompt, Q&A turn prompt | busy | 15 seconds |

Codex's channel says nothing reliable about `/new`: starting a new conversation leaves the agent idle, and Codex states only changes of its condition, so a `/new` it took is often followed by no statement at all ([technical §1.1](agentstatus_spec_technical.md#11-codex-01730)). Waiting for one would put `Error` on cards whose agent is fine, which happened on 2026-12-04 with Codex 0.174.0 (card `ta7bhbgv`, seat `codex-1`). kankan therefore sends `/new` as it does without a status channel: it answers the location dialog that follows and sends the task prompt on the next ready screen. The prompt itself is confirmed, so a prompt lost to that dialog is sent again; a `/new` that Codex ignores goes unnoticed, and the task then runs in the previous conversation.

A write also counts as taken when, within the same time, the screen shows the agent working or the agent sends a kankan command for the task (`kankan task`, `note`, a signal), so a status kankan missed never makes it send a prompt twice.

- **Taken:** kankan goes on (the prompt follows the new-conversation command; the seat is `working` once the prompt is taken).
- **Not taken, first time:** kankan records `write_unconfirmed` in the audit log and sends the same text again when the screen is ready again (an agent that dropped a text says nothing, so a ready statement is not awaited; a known dialog that appeared meanwhile is answered first, as today).
- **Not taken, second time:** the card gets `Error` with the comment below; kankan types nothing more for this task by itself. The seat keeps the card.

> kankan: codex-1's agent did not take the task prompt twice; the task has not started. Last lines of the screen:
> ```
> (up to the last 15 non-blank lines, colours and URLs removed)
> ```
> Type `Run the current kankan task (kankan-workflow skill).` in the agent's session (`tmux attach -t ai-<project>-codex-1`), or remove `Error` from this card to have kankan try again.

The mention follows [§14.2](spec_functional.md#142-notifications). For the new-conversation command the comment names that command instead of the prompt.

**Recovery.** After such an `Error`, kankan watches the agent's screen as it does in `working`: when the agent starts working (the user typed the prompt in the session), the task counts as delivered, kankan removes its `Error` and comments "kankan: the agent took the task; it goes on." When the user removes the `Error` while the agent is still idle, kankan tries the delivery again from the start (two attempts).

**Stop, hold or move while a prompt awaits confirmation.** A task prompt that was sent may have started the task even when it is not confirmed yet, so from that moment kankan treats the task as started: a stop, `HOLD` or a move of the card no longer gives back the claim as an unstarted task; the prompt is not sent again, and the task is suspended or resumed later as a started one. A stop that arrives after the new-conversation command but before the prompt still gives back the claim, as today.

**Q&A.** A Q&A turn's prompt is confirmed before kankan comments `Forwarded` and removes the conversation's previous `Error`; a retry sends the same prompt with the same turn. While a delivery awaits confirmation or has failed, the Q&A seat is not offered another card and does not restart for another model. The new-conversation command kankan sends after a conversation ends belongs to no card: when it is not taken, kankan only records it, and the next conversation of that seat starts with the command again.

**What does not change.** "Agent stopped without a signal" after the inactivity time still applies once a task is running. Without a status channel, or with a silent one, writes are not confirmed, as today.

## 5. No new-conversation command after a start

When an agent was started or restarted for a task (the first task after `kankan up`, a restart for another model or effort, a Q&A agent opened for a card), it has no conversation yet: kankan sends the task prompt directly, without the new-conversation command (`/clear`, `/new`). This applies to every agent type, with or without a status channel. A task given to an agent that already ran a task keeps the new-conversation command.

## 6. Agent types

| Agent type | Status channel | Behaviour |
|---|---|---|
| Codex (0.173 and later) | yes | [§3](#3-first-write-after-a-start), [§4](#4-confirmed-delivery), [§5](#5-no-new-conversation-command-after-a-start) |
| Codex 0.172 | contains the same status sequences (not observed running) | as 0.173 if it states them; otherwise silent |
| a Codex version that states nothing | declared, silent | [§3.1](#31-without-a-status-channel), [§5](#5-no-new-conversation-command-after-a-start) |
| Claude Code (2.1.336) | none | as today, plus [§5](#5-no-new-conversation-command-after-a-start) |

[§5](#5-no-new-conversation-command-after-a-start) is the only change for Claude Code seats.

Claude Code can state its condition in the same way as Codex, but only when the terminal answers its question about that support, and tmux does not answer it ([technical §1.2](agentstatus_spec_technical.md#12-claude-code)). When Claude Code, or another agent type, offers a status channel kankan can read, enabling it is a change of that type's adapter, without new rules ([technical §2](agentstatus_spec_technical.md#2-general-model)); the user can also enable or disable a status channel in the adapter overrides (`~/.config/kankan/agents.json`, `<gcd>/kankan/agents.json`).

## 7. What the user sees

- **Fewer silent stalls:** an agent restarted for another model no longer loses its task during startup ([§1](#1-scope) case).
- **Faster failure:** a task the agent did not take gets `Error` within about half a minute, with the screen's last lines, instead of after the inactivity time.
- **Slightly slower first write:** after an agent starts, the first text waits for the agent's own ready statement and the settle time, about 3 to 5 seconds for Codex.
- **`kankan status`:** for a seat whose type has a status channel, the line shows the last status heard and its age, for example `codex-1  alive  working  review J3SCbSTr  (status: busy 12s ago)`, or `status: silent`.
- **`kankan adapter check <seat>`:** shows whether the type has a status channel and the last status the seat heard.

## 8. Changes to the main specification

Once implemented, this feature changes chapters of the main pair as follows; until then those chapters describe the behaviour without it.

- **§8 Processes and launcher:** no functional text changes; the technical changes are in [technical §8](agentstatus_spec_technical.md#8-changes-to-the-main-technical-specification).
- **§14.1 Labels, row `Error`:** the causes include "task not taken by the agent ([§4](#4-confirmed-delivery))", removed by kankan when the agent starts working.
- **§15.2 Situations and behaviour:** new row "Agent does not take the task": `Error` with the screen's last lines after two unconfirmed deliveries; resumed when the agent starts working or the user removes `Error`.
- **§16.1 User commands, `kankan status`:** the status of the seat's channel ([§7](#7-what-the-user-sees)).
- **§18.3 Acceptance tests:** the tests of [§9](#9-acceptance-tests) are added.
- **§21.3 Model and effort:** an agent restarted for another model or effort gets its task without the new-conversation command ([§5](#5-no-new-conversation-command-after-a-start)) and only once it has said it is ready ([§3](#3-first-write-after-a-start)).

### 8.1 Changes to chapter 31 (not implemented)

[§31.6](spec_functional.md#316-settled-screen-before-the-first-write) waits `ready_settle_seconds` (default 10) of ready screen before the first write after a start. For an agent type whose status channel is not silent, [§3](#3-first-write-after-a-start) of this file replaces that wait: the agent's ready statement is a stronger proof than a still screen, and a dialog that opens after the agent said ready is still caught by the screen classification before each write. [§31.3](spec_functional.md#313-seat-blocked-by-an-unrecognized-screen)'s line about kankan's last write is unchanged; with a status channel the delivery check of [§4](#4-confirmed-delivery) usually reports first.

## 9. Acceptance tests

1. Codex restarted for another model while a review card waits, with a startup splash that shows the ready prompt for 3 seconds before the agent takes input: the task prompt is sent only after the agent said ready, no `/new` is sent, the agent starts working and the card is reviewed.
2. The same with a status channel that says ready, busy for one second, ready: the prompt is sent after the second ready and the settle time, never during the busy second.
3. An agent that drops the first task prompt: kankan sends it again once; the agent works; the audit log has `write_unconfirmed`; no `Error`.
4. An agent that drops every prompt: the card gets `Error` with the comment of [§4](#4-confirmed-delivery) about 30 seconds after the first prompt, not after the inactivity time; typing the prompt in the session removes the `Error` with the "took the task" comment; removing the `Error` instead makes kankan try twice again.
5. Codex ignoring `/new` on a seat that ran a task: no `Error`, nothing is sent again; the task prompt follows, is confirmed and the task runs.
6. A Codex version without a status channel (the fake agent with the channel off): after the silent time the audit log has `status_channel_silent`, the task is delivered as today, and `kankan status` shows `status: silent`.
7. Claude Code seat: unchanged behaviour, except that a task right after the start gets no `/clear`.
8. A Q&A agent opened for a card, and a follow-up turn of a warm agent: the first prompt follows [§3](#3-first-write-after-a-start) and [§5](#5-no-new-conversation-command-after-a-start); each turn prompt is confirmed as in [§4](#4-confirmed-delivery).
9. A known dialog appearing right after `/new` (Codex's new-conversation location dialog), followed by no status: answered as today; the prompt follows on the next ready screen and is confirmed; the audit log has no `write_unconfirmed`.
10. The adapter override disabling Codex's status channel: behaviour as today, plus [§3.1](#31-without-a-status-channel) and [§5](#5-no-new-conversation-command-after-a-start); the splash of test 1 is not taken for a ready screen.
11. A channel that misses the `busy` of a prompt the agent did take (the fake agent works without stating it): the screen shows it working, the write counts as taken, the prompt is not sent again and no `Error` is set.
12. A channel stating an unknown value: the audit log has `status_value_unknown` and `status_channel_silent`; the rest follows test 6.
