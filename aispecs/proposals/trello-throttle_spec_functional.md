# kankan staying within Trello's rate limit — functional specification (not implemented)

**Status:** proposal, not implemented. Its technical specification is to be written when the feature is planned.
**Date:** 2026-12-14
**Base:** the v0.2 specification, [operations F§6](../v0.2/workflowops_spec_functional.md#6-board-reader), [operations F§8](../v0.2/workflowops_spec_functional.md#8-errors-and-recovery), [operations F§9.1](../v0.2/workflowops_spec_functional.md#91-user-commands) and [agents F§10](../v0.2/workflowagents_spec_functional.md#10-alerts) in particular; this feature changes them as listed in [§9](#9-changes-to-the-v02-specification). It builds on the [board reads](../board-reads_spec_functional.md) feature, which lowers the number of requests kankan sends.
**Origin:** the card "Poll multiplier", which first proposed a `poll_multiplier` setting scaling the four polling intervals. Its purpose is to keep kankan working when Trello refuses requests for exceeding its limit of 100 requests per 10 seconds per token; [§2](#2-why-not-a-multiplier-setting) explains why this proposal replaces the setting with an automatic behaviour.

**Split rule.** This file describes what users observe; the technical file will describe how kankan implements it. Section numbers are this feature's own; references to the v0.2 files name the file.

## 1. Scope

Trello limits each token to 100 requests per 10 seconds, and each API key to 300 requests per 10 seconds across its tokens ([operations F§2.2](../v0.2/workflowops_spec_functional.md#22-credentials): projects sharing a token share its limit). Above a limit, Trello refuses requests until the window has passed. Today each kankan process limits only itself: the dispatcher, every instance's launcher and every command an agent runs each stay under the limit alone, but together they can exceed it, and so can other projects or other programs using the same token. A refused request is retried, and a command that keeps being refused fails with a network error.

With this feature kankan **stays within the limit as a whole**, and when Trello refuses anyway, **slows down as a whole** and then recovers by itself. The user configures nothing.

1. **Prevention:** the kankan processes on the machine that use the same token share one request budget, below Trello's limit ([§3](#3-one-budget-per-token)).
2. **Reaction:** a refusal by Trello pauses those processes, lowers their budget and slows their background polling for a while ([§4](#4-when-trello-refuses)).
3. **Priority:** commands and changes to the board go before background polling, which still makes progress ([§5](#5-what-goes-first)).
4. **Visibility:** `kankan status`, the audit log and, when the slow-down lasts, an alert show it ([§6](#6-what-the-user-sees)).

## 2. Why not a multiplier setting

A fixed `poll_multiplier` would make the user choose between reaction time and safety in advance, for the busiest moment: it would slow kankan all the time to avoid refusals that happen only during bursts (many agents finishing turns, an integration, many comments), and it would not help when the requests come from agent commands or from another program sharing the token, which polling intervals do not control. The refusals themselves are the reliable signal, and the requests of all kankan processes on the machine can be counted together. So the slow-down is **automatic and shared by every kankan process using the token**, rather than a setting owned by one component. The four existing intervals (`poll_seconds`, `wait_poll_seconds`, `settings_poll_seconds`, `login_poll_minutes`, [operations F§2.5](../v0.2/workflowops_spec_functional.md#25-workflow-customization)) stay the way to choose the normal reaction times; this feature adds no setting.

## 3. One budget per token

- Every kankan process on the machine (dispatcher, launchers, supervisors, the commands agents and users run, in every project of the machine) counts its Trello requests in the budget of the token it uses. Together they send at most **90 requests per 10 seconds** per token, leaving room for other programs. Projects using different tokens have separate budgets; tokens of the same API key also share, together, at most 270 requests per 10 seconds.
- A request that would exceed the budget waits until the budget has room. kankan does not refuse it and does not count it as an error.
- Waiting changes when a read is sent, never what it may return: a command, and every decision that changes Trello or kankan's records (taking a card, a move), still sees the board as it is when its read is sent ([operations F§6](../v0.2/workflowops_spec_functional.md#6-board-reader)), including changes the user made while it waited.
- A request that cannot get its turn within its caller's time limit is **never sent**, so it changed nothing on the board. The command ends with `network_error`, whose message says that Trello's rate limit was reached and that nothing was changed, and the agent retries it later as the protocol says; `kankan card add` reports that no card was created. A request that was sent and whose answer is lost keeps its current outcome (for example `needs_reconciliation` for `kankan card add`).
- kankan cannot count requests sent from another machine or by another program using the same token. Those are covered by the reaction of [§4](#4-when-trello-refuses).

## 4. When Trello refuses

When Trello refuses a request for its rate limit (of the token, or of the API key for every token of that key):

1. **Pause.** Every kankan process using that token sends no new request until the refusal's window has passed: the time Trello asks for when it gives one, otherwise 10 seconds. Requests already sent finish normally. A later refusal during the pause can extend it, never shorten it. Requests waiting at that moment are sent after the pause, in the order of [§5](#5-what-goes-first).
2. **Slow-down.** kankan doubles the **slow-down factor** of that token, from 1 up to at most 8. While it is above 1:
   - the budget is lower, so that kankan's own requests leave more room for the others: 60 requests per 10 seconds at factor 2, 45 at 4 and 30 at 8;
   - the recurring background checks run that many times less often: the dispatcher's cycle (which sees new cards), the launchers' checks for replies and held cards, the checks of the setting cards and the login rechecks.
   Commands are not slowed by the factor, only by the budget and the pause.
3. **Recovery.** After 2 minutes without a refusal, the factor halves, and again after each further 2 minutes, until it is back to 1 and the budget back to 90. A new refusal doubles it again.

The pause and the factor are shared by every kankan process using the token, also those started after the refusal, and survive a restart of the dispatcher or of a launcher.

**Reaction times while slowed.** The reaction times of [operations F§6](../v0.2/workflowops_spec_functional.md#6-board-reader) are multiplied by the factor, plus the time spent in pauses. With the defaults and a factor of 8, a reply to a waiting agent is seen within about 5 minutes instead of 40 seconds, and a new card, which the dispatcher sees at the start of each cycle, within about 5 minutes. A board where refusals keep coming stays at factor 8 and keeps those times; once the refusals stop, reaction times are back to normal within about 6 minutes.

## 5. What goes first

When requests wait for the budget or for the end of a pause, they are sent in this order:

1. the requests of commands (those agents run, such as `kankan task` or `kankan done`, and those users run, such as `kankan status` or `kankan card add`);
2. changes to the board by the dispatcher and the launchers (moves, labels, comments, checklist ticks) and the reads those changes need;
3. background polling.

Background polling is never starved: at least one request in ten of the budget is left to it whenever it has one waiting, so new cards and replies are still seen when commands keep the budget full. A background check that would wait more than its own interval is skipped and runs at its next turn, rather than piling up.

## 6. What the user sees

**In `kankan status`.** A `Trello` line for the token of the project: the requests of the last 10 seconds against the current budget, and while slowed, `throttled since 21:30, polling 4x slower, 3 refusals in the last 10 minutes`, or, after recovery, `last refusal at 21:34`. While the budget is full but nothing was refused, `budget full, requests waiting`. The line comes from what kankan knows on the machine, so `status` shows it also when its read of the board fails or times out.

**In the audit log.** Each refusal with the process, the kind of request and which limit Trello named (token or API key), each change of the slow-down factor, and each request that was not sent because its time limit ran out while waiting.

**On the board.** Nothing while the slow-down is short. When the factor stays above 1 for 15 minutes in a row, alert **A10 Trello rate limit** is posted on the `Alerts` card ([agents F§10](../v0.2/workflowagents_spec_functional.md#10-alerts)) of each project of the machine using the token, by its dispatcher, at most once per episode. It says how long kankan has been slowed and how many requests kankan itself sent in the last 10 seconds against Trello's limit, and suggests longer polling intervals or a separate token. Posting it is a change to the board and goes before polling ([§5](#5-what-goes-first)); when Trello refuses it too, it follows the existing alert rules (time limit, retry at the next occasion) and the episode stays visible in `kankan status`.

**Agents.** An agent sees slower answers to its commands while the budget is full, and a `network_error` naming the rate limit only when a command could not get its turn within its time limit.

## 7. Examples

1. **Burst on one machine.** Six instances finish their turns at the same moment while the dispatcher integrates a card. Their commands and the dispatcher's changes together would send 140 requests in 10 seconds. kankan sends 90 in the first 10 seconds and the rest just after, commands first; Trello refuses nothing and nothing is slowed.
2. **Shared token.** Another program sends 60 requests per 10 seconds with the same token, and kankan is busy. Trello refuses one of kankan's requests: every kankan process pauses for 10 seconds, its budget drops to 60 and polling becomes 2 times slower. Refusals continue, so the factor rises to 4 (budget 45), at which point kankan and the program fit together and refusals stop. After 2 minutes without refusals the factor goes back to 2, and refusals resume only if the program is still that busy. Had the slow-down lasted more than 15 minutes, alert A10 would have been posted once.
3. **A waiting agent.** During a slow-down with factor 4, a user answers a question card; the launcher sees the comment within about 2 minutes 40 seconds instead of 40 seconds. A `kankan status` run by the user at the same time is not slowed by the factor and shows `polling 4x slower`.

## 8. Acceptance tests

1. Many kankan processes on one machine sending requests at once with the same token never exceed the current budget in any 10-second window; every request is either sent once or, when its time limit runs out while waiting, not sent and reported as such.
2. Two projects of the machine using the same token share the budget; projects using different tokens do not, except for the shared limit of their API key.
3. After a refusal, no kankan process using that token sends a new request before the window has passed (the time Trello asks for, or 10 seconds), including a process started during the pause; a later refusal extends the pause and never shortens it.
4. Each refusal doubles the factor up to 8 and lowers the budget (60, 45, 30); each 2 minutes without a refusal halves the factor down to 1 and raises the budget back; the dispatcher's cycle, the launchers' reply and held-card checks, the setting-card checks and the login rechecks follow the factor, and commands do not.
5. While requests wait, a command's request is sent before a change by the dispatcher, and that before background polling; with commands keeping the budget full, background polling still gets at least one request in ten; a background check that would wait longer than its interval is skipped.
6. A command whose request cannot get its turn within its time limit ends with `network_error` naming the rate limit and saying nothing was changed; a command or a state-changing decision that waited sees a change the user made on the board while it waited.
7. `kankan status` shows the budget's use, a full budget without refusals and, while slowed, the factor, its start and the recent refusals, also when its board read fails; the audit log records refusals, the limit named, factor changes and requests not sent.
8. A factor above 1 for 15 minutes in a row posts alert A10 once per episode on the board of each project using the token; a shorter slow-down posts nothing on the board; a refused alert is retried under the existing alert rules.
9. With no refusal and the budget never full, kankan's behaviour and reaction times are those of the v0.2 specification.

## 9. Changes to the v0.2 specification

- [operations F§6](../v0.2/workflowops_spec_functional.md#6-board-reader): reaction times are multiplied by the slow-down factor, plus pauses, while kankan is slowed ([§4](#4-when-trello-refuses)); commands and decisions still see the board as it is when their read is sent; errors include waiting for Trello's rate limit.
- [operations F§8](../v0.2/workflowops_spec_functional.md#8-errors-and-recovery): a new row, "Trello refuses requests for its rate limit: every kankan process using the token pauses, polling slows down and recovers by itself; alert A10 if it lasts".
- [operations F§9.1](../v0.2/workflowops_spec_functional.md#91-user-commands): `kankan status` shows the `Trello` line of [§6](#6-what-the-user-sees).
- [agents F§10](../v0.2/workflowagents_spec_functional.md#10-alerts): alert A10 Trello rate limit.
- [operations F§10](../v0.2/workflowops_spec_functional.md#10-acceptance-tests): the acceptance tests of [§8](#8-acceptance-tests).
- [`kanban_requirements.md`](../kanban_requirements.md) G5 and G6: kankan relies on the rate-limit refusal being distinguishable and naming the limit that fired, does not rely on the board saying how long to wait, and coordinates its own processes to stay within the documented per-token and per-key limits. To confirm on the live service: the limits, how a refusal names the limit, and whether it carries the time to wait.

## 10. Out of scope

- A setting that scales the polling intervals (`poll_multiplier`): replaced by the automatic factor ([§2](#2-why-not-a-multiplier-setting)).
- Faster polling while a user is actively writing on the board: a separate card, the fast-poll window.
- Coordinating with kankan running on another machine with the same token, other than through Trello's refusals.
- A setting for the budget of 90 requests per 10 seconds; it can be added if a shared token needs a smaller share.
