# kankan keeping the prompt cache warm while waiting for the user — functional specification

**Status:** proposal, not planned. It is not to be implemented until a real need for it is found ([§1](#1-scope)); until then a cache simply expires while the agent waits, as in [workflowagents §5.3](../v0.2/workflowagents_spec_functional.md#53-prompt-cache), and keeping a cache warm on purpose stays out of scope ([workflowagents §13](../v0.2/workflowagents_spec_functional.md#13-out-of-scope)).
**Date:** 2026-12-06
**Base:** the v0.2 phase workflow, [`workflowagents_spec_functional.md`](../v0.2/workflowagents_spec_functional.md) §5.3 and [`workflow_spec_functional.md`](../v0.2/workflow_spec_functional.md) §14.4 in particular; this feature changes them as listed in [§8](#8-changes-to-the-v02-specification).
**Companion:** [`cachewarm_spec_technical.md`](cachewarm_spec_technical.md) — how kankan would implement this feature, and what must be confirmed first.
**Related documents:** [`kanban_requirements.md`](../kanban_requirements.md) (no new endpoint, [technical §9](cachewarm_spec_technical.md#9-trello-usage)).

**Split rule.** This file describes what users observe; the technical file describes how kankan implements it. Section numbers are this feature's own; references to the v0.2 files name the file.

## 1. Scope

While an instance is `waitinguser` ([workflowagents §5.2](../v0.2/workflowagents_spec_functional.md#52-states)), its agent's prompt cache expires some time after the agent's last turn ([workflowagents §5.3](../v0.2/workflowagents_spec_functional.md#53-prompt-cache)). A user who answers after the expiry gets an answer from the same agent, but its next turn reads the whole conversation again at full price and more slowly ([workflow §14.4](../v0.2/workflow_spec_functional.md#144-cards-waiting-for-the-user)).

This feature lets kankan **keep the cache warm** for a limited time: shortly before the cache would expire, kankan sends the waiting agent a tiny **keep-alive turn**, which the agent answers with one word. Each keep-alive turn rereads the conversation from the cache and so restarts the cache's lifetime. The user's later answer then finds the cache warm.

**When this is worth implementing.** A keep-alive turn costs a small fraction of the price of rereading a long conversation without cache (cache reads are priced at about a tenth of normal input, while writing the cache again costs more than normal input). For a 200,000-token conversation on a one-hour cache, one keep-alive turn per hour costs roughly 1/30 of one cold restart, so keeping it warm pays off for about a day of waiting and costs more after that. It is worth implementing when users often answer cards between one and several hours after the agent stopped, on long conversations; when answers usually come within the cache's lifetime, or after a night, it saves nothing.

**Harnesses.** Keeping warm is configured per harness ([§2](#2-settings)). For a harness whose expiry is **exact** (Claude Code), kankan knows whether each keep-alive turn worked. For one whose expiry is **estimated** (Codex), it is best effort: kankan cannot tell whether the cache was really kept, and says so ([§4](#4-what-the-user-sees)).

## 2. Settings

The project configuration ([ops §2.4](../v0.2/workflowops_spec_functional.md#24-project-configuration)) gets three keys:

- `cache_warm_hours`: per harness, how long after an instance starts waiting kankan keeps its cache warm; for example `claude: 8`. A harness not listed, or `0`, the default for every harness, is never kept warm: the feature is off.
- `cache_warm_min_tokens`: conversations smaller than this (default 30,000 tokens) are not kept warm, since rereading them cold costs little. It applies only when the harness tells kankan the conversation's size; otherwise every conversation is kept warm.
- `cache_warm_lead_minutes`: how long before the expiry kankan sends the keep-alive turn (default 3). For an estimated expiry kankan sends it earlier ([technical §3](cachewarm_spec_technical.md#3-scheduling)).

A change applies to instances that start waiting after it.

## 3. The keep-alive turn

**What is sent.** A fixed one-line text, the same every time, starting with `kankan keep-alive:` and asking the agent to reply with one word and do nothing else. It is typed in the instance's session like any kankan write ([workflowagents §5.6](../v0.2/workflowagents_spec_functional.md#56-the-agents-terminal)): only on a ready screen, and never while a user attached to the session is typing.

**What the agent does.** It replies `ok` and keeps waiting. It does not run commands, change files or comment on the card. If it does more, kankan stops keeping that wait warm ([§5](#5-when-kankan-stops-keeping-warm)), and nothing the agent tries to do on the board during the turn (a comment, a handover, a move) takes effect.

**What it changes.** Nothing the user sees on the board: the keep-alive turn is not a comment and does not move the card. The instance stays `waitinguser`, its card keeps its title prefix and labels, the inactivity time ([workflowagents §5.6](../v0.2/workflowagents_spec_functional.md#56-the-agents-terminal)) does not run, and kankan does not take the turn for an answer typed in the session ([workflow §14.3](../v0.2/workflow_spec_functional.md#143-answers-through-comments)). Each keep-alive turn adds two short lines to the agent's conversation, which a user attached to the session sees.

**Answers come first.** A comment arriving during a keep-alive turn is delivered as soon as that turn ends, as usual. A comment that is waiting to be delivered is never held back by a keep-alive turn: kankan does not start one then.

## 4. What the user sees

**On the card.** The comment that makes the instance wait ([workflow §14.4](../v0.2/workflow_spec_functional.md#144-cards-waiting-for-the-user)) ends, for a wait that will be kept warm, with `Prompt cache kept warm until 22:30 (Europe/Rome).`, the start of the wait plus `cache_warm_hours`; for an estimated harness, `Prompt cache kept warm, if possible, until 22:30 (Europe/Rome).` Otherwise it keeps the note of [workflow §14.4](../v0.2/workflow_spec_functional.md#144-cards-waiting-for-the-user). The title prefix ([workflow §4.6](../v0.2/workflow_spec_functional.md#46-card-title-prefix)) stays `🟢 ` while the cache is warm, and becomes `⚪ ` once it is presumed expired, also when kankan stopped keeping it warm before the time in the note ([§5](#5-when-kankan-stops-keeping-warm)). kankan posts no comment when keeping warm stops: the prefix tells.

**In `kankan status`.** The cache of a `waitinguser` instance is shown as `warm until 14:32, kept until 22:30 (3 keep-alive turns)`, or, after keeping warm stopped, `cold since 15:01, keep-alive stopped: <reason>`.

**In the audit log.** Each keep-alive turn and each stop with its reason.

## 5. When kankan stops keeping warm

Keeping warm covers one wait: it starts when the instance becomes `waitinguser` and ends at the first of:

- the time in the note: kankan sends no keep-alive turn that would only matter after it, and the cache then expires normally;
- the end of the wait: the user's comment is delivered, the user answers in the session, or the card is released (`Question done`, a move, archived, deleted, `HOLD`, a stop); a later wait starts its own time;
- the instance becoming `stalled` (usage limit, logout), its screen becoming unrecognized, or its agent restarting (which starts cold anyway);
- a keep-alive turn that failed: the agent did not take it, did more than reply ([§3](#3-the-keep-alive-turn)), or, for an exact harness, the expiry did not move forward.

A failed keep-alive turn is not repeated in that wait.

## 6. Examples

1. With `claude: 8`, an analyst attaches the functional specification at 14:30 and waits; the comment ends with `Prompt cache kept warm until 22:30 (Europe/Rome).` Claude Code reports an expiry of 15:30; at 15:27 kankan sends the keep-alive turn, the agent replies `ok`, the expiry becomes 16:27. The user comments at 18:10; the analyst answers with its cache warm.
2. Same card, no comment that day: the last keep-alive turn is sent at 21:2x, the cache expires shortly after 22:30, the card shows `⚪ `. The answer the next morning starts cold, as without this feature.
3. A user comments at 15:27 while the keep-alive turn runs: the comment is delivered a few seconds later, when the agent has replied `ok`.
4. A usage limit appears during a keep-alive turn: the instance becomes `stalled` as usual and kankan stops keeping that wait warm.
5. With `codex: 4`, the comment says `Prompt cache kept warm, if possible, until …`; `kankan status` counts the keep-alive turns but cannot confirm the cache was kept.

## 7. Acceptance tests

1. Off by default: with no `cache_warm_hours`, no keep-alive turn is ever sent and the notes are those of [workflow §14.4](../v0.2/workflow_spec_functional.md#144-cards-waiting-for-the-user).
2. With `claude: 2`, a waiting Claude instance gets a keep-alive turn `cache_warm_lead_minutes` before each reported expiry; after each one the reported expiry moves forward; no turn is sent whose effect would only begin after the time in the note; the card stays `🟢 ` until the cache expires after that time, then `⚪ `.
3. During a keep-alive turn the instance stays `waitinguser`, the card's prefix, labels and comments do not change, the inactivity time does not run and `Answer needed` is not removed.
4. A comment during a keep-alive turn is delivered once, right after it; with a comment awaiting delivery, no keep-alive turn starts.
5. A user typing in the attached session postpones the keep-alive turn; a user's own answer typed in the session ends keeping warm.
6. An agent that tries to comment on or hand over the card during a keep-alive turn changes nothing on the board; keeping warm stops for that wait with the reason shown in `kankan status`.
7. A conversation below `cache_warm_min_tokens`, for a harness that reports its size, is not kept warm and gets the usual note.
8. Releasing the card, a usage limit, a logout, an unrecognized screen or an agent restart stops keeping warm; a new wait of the same instance starts its own time.
9. A keep-alive turn after which an exact harness's expiry did not move forward stops keeping warm, without a retry.
10. The audit log records each keep-alive turn and each stop with its reason.

## 8. Changes to the v0.2 specification

- **[workflowagents §5.3](../v0.2/workflowagents_spec_functional.md#53-prompt-cache):** a waiting instance's cache can be kept warm ([§3](#3-the-keep-alive-turn)); its expiry then moves forward after each keep-alive turn.
- **[workflowagents §5.2](../v0.2/workflowagents_spec_functional.md#52-states):** a keep-alive turn leaves the instance `waitinguser`; `kankan status` shows the cache as in [§4](#4-what-the-user-sees).
- **[workflowagents §5.6](../v0.2/workflowagents_spec_functional.md#56-the-agents-terminal):** the keep-alive turn is a kankan write; it does not start the inactivity time.
- **[workflowagents §13](../v0.2/workflowagents_spec_functional.md#13-out-of-scope):** "keeping a cache warm on purpose" is removed from the out-of-scope list; "closing waiting instances to make room" stays.
- **[workflow §4.6](../v0.2/workflow_spec_functional.md#46-card-title-prefix) and [§14.4](../v0.2/workflow_spec_functional.md#144-cards-waiting-for-the-user):** the note for a wait kept warm ([§4](#4-what-the-user-sees)); `🟢 ` lasts while the cache is warm, including the time it is kept warm.
- **[workflow §14.3](../v0.2/workflow_spec_functional.md#143-answers-through-comments):** a keep-alive turn is not an answer typed in the session.
- **[skills §3.1](../v0.2/workflowskills_spec_functional.md#31-kankan-workflow):** every agent answers a keep-alive turn as in [§3](#3-the-keep-alive-turn).
- **[ops §2.4](../v0.2/workflowops_spec_functional.md#24-project-configuration):** new keys `cache_warm_hours`, `cache_warm_min_tokens`, `cache_warm_lead_minutes`.
- **[ops §9.1](../v0.2/workflowops_spec_functional.md#91-user-commands):** `kankan status` shows the keep-warm time, the number of keep-alive turns and the reason keeping warm stopped.

## 9. Out of scope

- Keeping warm a cache that has already expired, an idle instance's cache, or a working instance's cache (it is in use anyway).
- Keeping warm per card, or choosing the time from the card (for example a label); the time is per harness.
- Predicting when the user will answer, or stopping on cost: the time limit is the only bound.
- Hiding the keep-alive turns from the agent's conversation.
