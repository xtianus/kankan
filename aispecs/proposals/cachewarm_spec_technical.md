# kankan keeping the prompt cache warm while waiting for the user — technical specification

**Status:** proposal, not planned. It is not to be implemented until a real need for it is found ([functional §1](cachewarm_spec_functional.md#1-scope)), and not before the unknowns of [§1](#1-evidence-and-unknowns) are settled.
**Date:** 2026-12-06
**Base:** the v0.2 phase workflow, [`workflowagents_spec_technical.md`](../v0.2/workflowagents_spec_technical.md) (from functional §5.3 and §5.6) in particular.
**Companion:** [`cachewarm_spec_functional.md`](cachewarm_spec_functional.md) — the behaviour this file implements; read it first.
**Related documents:** [`kanban_requirements.md`](../kanban_requirements.md) (unchanged, [§9](#9-trello-usage)).

**Split rule.** The functional file describes what users observe; this file describes how kankan implements it. Section numbers are this feature's own.

## 1. Evidence and unknowns

**Why a keep-alive turn works.** Anthropic's prompt cache is a prefix cache whose lifetime (5 minutes or 1 hour) restarts each time the cached prefix is read. A turn appended to a waiting conversation sends the same prefix plus a few new tokens, so it reads the whole conversation from the cache (billed at the cache-read price), writes only the new tokens, and restarts the lifetime. Claude Code already reports the resulting expiry to its status line, which kankan records ([workflowagents technical, from functional §5.3](../v0.2/workflowagents_spec_technical.md#from-functional-53)), so the effect of each turn can be checked.

To confirm against Claude Code and a real session before planning:

1. that a turn sent after a long wait is a cache hit for the whole conversation, i.e. Claude Code does not put content that changes over time (date, Git status, reminders) before the conversation in a way that breaks the prefix; checked by the reported expiry moving forward and, where available, the cache-read token count;
2. whether the status line's input gives the conversation's size (context tokens), which [functional §2](cachewarm_spec_functional.md#2-settings)'s `cache_warm_min_tokens` needs; transcripts (`~/.claude/projects/…/*.jsonl`) hold usage figures but their format is internal and undocumented, so they are not used ([`harnessapproval` technical §1](harnessapproval_spec_technical.md#1-evidence-and-unknowns) makes the same choice);
3. how many output tokens the reply costs on the models kankan runs: on models whose thinking cannot be disabled (Claude Opus 5.5), the turn includes some thinking at the instance's effort;
4. whether Claude Code compacts the conversation, or otherwise rewrites its history, on a turn that would not otherwise trigger it.

**Codex.** OpenAI's cache lifetime is not reported and not documented as restartable in the same way; kankan's expiry is already estimated (30 minutes after the last turn). Keep-alive turns there are best effort and cannot be checked ([functional §1](cachewarm_spec_functional.md#1-scope)); the adapter marks the harness `estimated` and the defaults leave it off.

## 2. Adapter

Each adapter gains:
- `keepalive_text`: the fixed text ([§4](#4-the-keep-alive-text)); overridable in `agents.json` like the rest of the adapter;
- `cache_size`: how the conversation's size is known (`status_line` or `none`, per [§1](#1-evidence-and-unknowns) item 2);
- `keepalive_lead_estimated`: for an `estimated` harness, the fraction of the lifetime before the estimated expiry at which the turn is sent (default 0.25, i.e. at 22 minutes of Codex's 30), since the real lifetime may be shorter than the estimate.

## 3. Scheduling

The **launcher** of the instance ([workflowagents technical, from functional §5.5](../v0.2/workflowagents_spec_technical.md#from-functional-55)) owns keeping warm, since it owns the screen and the writes:

- When the instance enters `waitinguser`, the launcher computes `keep_until = wait_start + cache_warm_hours[harness]`, unless the harness has `0`, or its size is known and below `cache_warm_min_tokens`; it stores `keep_until` in the instance record before the waiting comment is posted, so the comment's note ([functional §4](cachewarm_spec_functional.md#4-what-the-user-sees)) and the record agree.
- The next keep-alive is due at `expiry − lead`, where `lead` is `cache_warm_lead_minutes` for an exact expiry, and the larger of it and `keepalive_lead_estimated × lifetime` for an estimated one.
- A keep-alive is sent only when `expiry < keep_until`: once the current expiry reaches `keep_until`, no more turns are sent.
- The due time is checked at the launcher's screen cadence; a check that finds it past due (machine asleep, launcher restarted) sends the turn only if the cache is still warm by the record; otherwise keeping warm ends with reason `expired`.

## 4. The keep-alive text

`kankan keep-alive: reply with the single word ok, then wait. Run nothing and change nothing.`

The `kankan-workflow` skill, which every agent loads in every phase ([skills §3.1](../v0.2/workflowskills_spec_functional.md#31-kankan-workflow)), gains one rule: a message starting with `kankan keep-alive:` comes from kankan, not the user; the agent replies `ok`, runs no tool and no `kankan` command, and keeps waiting for the user. [§6](#6-an-agent-that-does-more) guards against an agent that ignores it, for example under a `kankan.tune` override.

## 5. Writes and their order

- **Lock.** The keep-alive is one more write kind under the launcher's per-instance write discipline ([workflowagents technical, from functional §5.6](../v0.2/workflowagents_spec_technical.md#from-functional-56)): ready screen, keyboard quiet for the settle time, no unrecognized screen.
- **Comments first.** Before writing, the launcher checks for comments awaiting delivery (from the board reader, data no older than `wait_poll_seconds`); with one pending it delivers the comment instead and the wait ends ([functional §5](cachewarm_spec_functional.md#5-when-kankan-stops-keeping-warm)). A comment that arrives while the keep-alive turn runs is queued and delivered on the next ready screen, through the existing delivery path; no new mechanism is needed, only that a keep-alive in flight counts as "the agent's turn" for that queue.
- **Confirmation.** The turn counts as taken by the existing confirmed-delivery rules (status channel `busy`, or the screen showing the agent working within the 15-second window). It counts as **successful** when the agent is ready again within `keepalive_turn_seconds` (default 120) and, for an exact harness, the recorded expiry moved forward. No retry: a failure ends keeping warm with reason `not_taken`, `too_long` or `expiry_unchanged`.
- **State.** The instance record gets `keepalive_in_flight` for the duration of the turn. The instance's state stays `waitinguser`; the title prefix and labels are not recomputed from the working screen; the inactivity timer, which applies only to `working` instances, is not started; and the check "the agent went back to work, so the user answered in the session" ([workflow §14.3](../v0.2/workflow_spec_functional.md#143-answers-through-comments)) ignores a working screen while `keepalive_in_flight` is set.

## 6. An agent that does more

While `keepalive_in_flight` is set, every agent command of the instance that would change the board, its records or the card branch (comment, ask, error, handover, done, attach) is refused with exit status `keepalive` and the message "this was a kankan keep-alive turn: reply ok and keep waiting"; read-only commands are allowed. The first such refusal ends keeping warm with reason `agent_acted` and is logged. Edits to the worktree cannot be refused; the turn's `too_long` limit bounds them, and the next task's start checks the worktree as it does today.

## 7. Records and status

Instance record, per wait: `keep_until`, `keepalive_count`, `keepalive_last` (time and outcome), `keepalive_stopped` (reason or null). They are reset when a new wait starts and kept until then, so `kankan status` can show the last stop reason ([functional §4](cachewarm_spec_functional.md#4-what-the-user-sees)). Audit log entries: `keepalive` (instance, card, new expiry) and `keepalive_stop` (instance, card, reason). Stop reasons: `until_reached`, `wait_ended`, `stalled`, `unrecognized_screen`, `restarted`, `expired`, `not_taken`, `too_long`, `expiry_unchanged`, `agent_acted`.

## 8. Configuration

Project configuration keys ([ops §2.4](../v0.2/workflowops_spec_functional.md#24-project-configuration)): `cache_warm_hours` (mapping harness → hours, default empty), `cache_warm_min_tokens` (default 30000), `cache_warm_lead_minutes` (default 3), and the internal `keepalive_turn_seconds` (default 120). A value that is not a non-negative number, or a harness that kankan has no adapter for, is reported by `kankan doctor` and treated as `0`.

## 9. Trello usage

No new endpoint and no new board behaviour: the only change on the board is the text of the note at the end of the waiting comment, posted with the existing comment call. `kanban_requirements.md` is unchanged.

## 10. Tests

Unit tests with a fake clock and a fake screen/status channel:
1. scheduling: due times for exact and estimated expiries; no turn once `expiry ≥ keep_until`; a past-due check after a simulated sleep sends nothing when the cache is presumed cold;
2. ordering: a pending comment pre-empts a due keep-alive; a comment arriving during the turn is delivered once, after it;
3. state: during `keepalive_in_flight` the instance stays `waitinguser`, no prefix or label change, no inactivity timer, no "answered in the session";
4. refusals: a board-changing agent command during the turn is refused with `keepalive`, keeping warm stops with `agent_acted`; a read-only command is allowed;
5. each stop reason of [§7](#7-records-and-status) is reached and recorded once, and a new wait resets the record;
6. the waiting comment's note matches `keep_until` and the harness's exact or estimated kind.

Manual check on a real Claude Code session for the unknowns of [§1](#1-evidence-and-unknowns): wait past the first expiry with keep-alive on, verify the expiry moves forward after each turn and the user's answer is a cache hit.
