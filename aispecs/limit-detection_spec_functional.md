# Usage limits recognized only from the harness's own message — functional specification

An agent that writes about a usage limit in its own reply is no longer taken for an agent that has hit one.

Changes [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances).

## 1. Problem

kankan recognizes a usage limit when the agent's screen shows a usage-limit message ([agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances)). It also recognizes one in text the agent itself writes. On 2026-12-15 at 01:55 (local time), `impl-claude-1` ended its turn on a card with a summary saying "Codex stopped at once because its own usage limit was reached", about a team review it had run. kankan took that sentence for Claude Code's limit message:

- the instance showed `stalled` while still holding its card, until its task ended at 02:49; 31 seconds later, idle with no card, it was `stalled` again, and still is, although its agent is ready;
- while an instance of a harness is stalled by a usage limit, kankan starts no new instance of that harness, so no new Claude Code instance could start in any phase;
- the false limit lasts until two prompts are submitted below the sentence, which does not happen to an idle instance.

A real Claude Code limit, a few hours earlier, stalled two instances at once and ended on its own; it is not affected.

## 2. Behaviour

[false-usage-limits F§2](false-usage-limits_spec_functional.md#2-limit-messages-and-wrapped-replies) excludes wrapped monthly spend references while retaining complete diagnostics.

- kankan recognizes a usage limit only from the message the harness shows, which starts its own line on the screen, possibly after the harness's marker for a message (`⎿` for Claude Code, `■` for Codex) and at most three words before the limit wording (as in "Claude usage limit reached" or "Your workspace is out of credits"). A limit sentence that comes later in a line of the agent's reply, after other words or after a period, colon or other sentence punctuation, never counts.
- Everything else in [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances) is unchanged here: the `Resume` label, its time, the end of a limit when a prompt and the ready screen or the agent working appear below it, and the rule that stops new instances of a stalled harness. [false-usage-limits F§3](false-usage-limits_spec_functional.md#3-finishing-and-recovering-without-a-card) later adds that a finishing or idle instance opens no limit and that a limit also ends when the agent finishes its card.
- An instance wrongly `stalled` by the old recognition, as `impl-claude-1` is, leaves `stalled` at its next screen check once kankan is updated, without any action by the user.

## 3. Acceptance tests

[false-usage-limits F§2](false-usage-limits_spec_functional.md#2-limit-messages-and-wrapped-replies) adds wrapped-reference and explicit-diagnostic coverage for screens, partners and model checks.

1. The saved screen of `impl-claude-1` from 2026-12-15, whose agent summary mentions "usage limit was reached" in the middle of a line, is read as ready, not as a usage limit, by `kankan adapter check` with the Claude Code adapter.
2. Every saved real or synthetic usage-limit screen of Claude Code and Codex is still read as a usage limit, with the same reset time.
3. An idle instance on the first screen is `idle`, not `stalled`, and kankan starts new Claude Code instances as the board needs them.

## 4. Out of scope

[false-usage-limits F§2](false-usage-limits_spec_functional.md#2-limit-messages-and-wrapped-replies) addresses wrapped bare monthly spend references, although prose beginning with a complete diagnostic can still match.

- Real Claude Code limit screens: none has been captured yet; the Claude Code patterns stay synthetic until one is ([adapter notes](../docs/adapter-notes.md)).
- A line of the agent's reply that starts with a limit sentence, or wraps so that one does ("Codex usage limit reached earlier"): improbable, accepted as a limitation.

## 5. Decisions

| Decision | Asked by |
|---|---|
| Fix the false usage-limit recognition in its own specification, separate from the overlap changes | the user, 2026-12-15 |
