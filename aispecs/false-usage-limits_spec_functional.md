# False usage-limit stalls — functional specification

This specification changes [agents F§4.5](workflowagents_spec_functional.md#45-model-checks), [agents F§5.2](workflowagents_spec_functional.md#52-states), [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances), [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [strong-weak F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits) and the treatment of wrapped monthly spend references in [limit-detection F§2–§4](limit-detection_spec_functional.md#2-behaviour).

## 1. Incident

On 2026-12-18, `analysis-devin-1` finished a card with a summary that mentioned another agent's limit. The indented continuation began with “monthly spend limit”. When Devin returned to its ready composer, kankan marked the instance `stalled` even though it held no card. This made Devin unavailable for new work in every phase.

## 2. Limit messages and wrapped replies

A reference to a teammate's or partner's monthly spend limit in an agent's reply does not count as a usage-limit message, including when wrapping moves “monthly spend limit” to the start of an indented line. This applies to live agents, partner results, and model checks for Claude Code, Codex, and Devin. An explicit usage-limit diagnostic such as “You've hit your monthly spend limit” still counts. Existing real usage-limit screens keep their reset times.

A reply that starts a line with a complete diagnostic can still look like a limit. Devin's actual quota message remains unobserved, so its support is based on the known diagnostic wording in the other harnesses. [Devin harness F§10](devin-harness_spec_functional.md#10-login-usage-limits-and-the-agents-screen).

## 3. Finishing and recovering without a card

After releasing its card, an instance returns to `idle` as soon as the agent stops working, even if the closing output is read as a usage limit. An idle instance without a card does not become `stalled` because its old conversation shows a limit. An instance already `stalled` while its agent finishes and releases its card leaves `stalled` and closes out the same way.

An instance stalled by a usage limit that holds no card returns to `idle` on its next screen check while its launcher is running, even if the limit text is still visible. No user action is required. The exception is a former conversation awaiting retirement after a limit reassignment. It remains stalled until kankan sees the agent resume and retires it. [Limit-reassign F§3](limit-reassign_spec_functional.md#3-saving-and-releasing-the-card).

The usage-limit dispatch block applies across all phases when an instance holding a card is stalled by a usage limit or the former conversation after a reassignment still waits for retirement. If the screen still matches a usage limit after the next card is assigned, the held-card limit rules apply. [Agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances).

## 4. Acceptance

1. A sanitized reproduction of the December 18 Devin closing summary, with an indented “monthly spend limit” continuation and a ready composer, reads as ready. For each of Claude Code, Codex and Devin, the same kind of wrapped reference does not trigger a screen stall, exclude the partner type as limited, or produce a usage-limit result from a model check.
2. Existing limit screens keep their reset times. For each harness, an explicit monthly spend diagnostic still counts as a limit on the screen, in a failed partner's output, and in a model probe.
3. After a task completes, the closing instance shows `working` while its agent works. Once the agent stops, the instance shows `idle` even if the screen shows a limit message. Later polls leave the instance idle. The reported Devin summary permits a new conversation and prompt for the next task once its composer is ready.
4. A legacy instance stalled by a usage limit with no card and no conversation awaiting retirement recovers to `idle` on its first normal screen poll, with the old text still visible. Dispatch for the harness becomes available again when this was its only stall.
5. An accepted reassignment continues to release its card. After release, the still-limited former conversation remains stalled without a card and blocks the harness pending retirement. Once kankan sees the former conversation resume, it retires it, including when the agent has already encountered a newer limit.
