# Assignment fallback when an agent does not start — functional specification

When the agent of an instance repeatedly fails to start, the card kankan gave it but that it never began goes back to the queue, and the instance's agent type takes no card until the instance starts again, so the card goes to another agent type of its phase.

## 1. Problem

kankan gives a card to an instance before the instance's agent has started. When the agent cannot start (for example, it stops on a prompt kankan does not recognize), kankan restarts the instance again and again. The card stays with that instance: it shows no label and no comment, and no other instance takes it. kankan stops restarting only after 5 failures in 10 minutes ([agents §5.5](workflowagents_spec_functional.md#55-processes-and-recovery)). An agent that fails by reaching its startup deadline needs about 2 minutes per attempt, so this limit may never be reached.

**Example.** A card in `Implementation` goes to `impl-codex-1`. The Codex agent stops on a prompt kankan does not recognize, and its startup deadline passes again and again. The card stays with `impl-codex-1`, although `claude-opus55-medium` also serves the phase and has nothing to do.

## 2. Agents that do not start

An instance's agent **fails to start** when it exits before it is ready, or when it is not ready before its startup deadline (2 minutes by default). Each failure works as it does today: kankan restarts the instance and posts alert A2.

kankan counts an instance's failed starts in a row. When the agent starts, the count goes back to zero. After a configurable number of failed starts in a row (3 by default, [§6](#6-setting)), the instance **is not starting**. It stays in that state until its agent starts.

The following are not failed starts:
- an agent that starts logged out ([agents §8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)): its instance waits for the login, as it does today;
- an agent that started and later shows a screen kankan does not recognize ([agents §5.6](workflowagents_spec_functional.md#56-the-agents-terminal)): that case keeps its own rules.

## 3. The card goes back

When an instance is not starting and holds a card it has not begun, kankan gives the card back if another agent type of the card's phase may take it. A type may take the card when it satisfies the card's [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) for that phase and, in `Implementation`, the card's implementer label ([workflow §4.3](workflow_spec_functional.md#43-card-checklists), [workflow §6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). The card gets no label and no comment. It keeps its place in its list and is dispatched again under the usual rules ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). Because the instance's type is paused ([§4](#4-the-paused-agent-type)), the card goes to another type.

When no other type may take the card, the card stays with the instance and waits for its agent to start. kankan honours the restriction the card carries. The user lifts it by unticking the agent item or removing the implementer label. kankan then gives the card back the next time it looks at the instance.

A card the instance has already begun keeps today's behaviour. It gets `Error` with the screen's last lines, which kankan removes when the agent starts ([agents §5.6](workflowagents_spec_functional.md#56-the-agents-terminal)). It stays with the instance, which resumes it from its worktree.

A card on `HOLD` is given back like any other and then waits for `HOLD` to be removed.

## 4. The paused agent type

While an instance is not starting, its agent type takes no card in the instance's phase. This is the same as when the type's harness is stalled ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). The phase's other types take the waiting cards. A card that only the paused type may take waits with the reason `type <type> not starting`, or with `workflow agent unavailable` when the card's agent items are what restrict it, as for any type that cannot take the card.

kankan keeps the instance and keeps restarting it, now without a card. The first time its agent starts, the instance becomes idle, the pause ends, and the type takes cards again. If the supervisor gives up restarting it (alert A3), the instance stays stopped and the type stays paused. For rapid startup failures, the supervisor makes enough attempts to reach the configured threshold before giving up.

`kankan up`, `kankan start` and `kankan instance recover` on the instance end the pause at once. The user uses them after fixing what stopped the agent. When recovering a paused instance whose supervisor has given up, `instance recover` closes the supervisor's session and clears its give-up state. A stopped instance without a card is then removed as usual. The type takes cards again and starts a new instance for the next one. If the agent still does not start, the card goes back again after the configured number of failed starts.

`kankan status` shows the instance as `blocked: agent not starting since <time>`.

## 5. Alert

A new alert is added to [agents §10](workflowagents_spec_functional.md#10-alerts):

| Alert | When | Posted by |
|---|---|---|
| A9 Agent not starting | an instance's agent failed to start the configured number of times in a row; once per episode, when that number is reached | the dispatcher |

The problem text, with an example instance and card, depends on what the instance holds when the number is reached:
- a card given back: "the agent of impl-codex-1 failed to start 3 times in a row: it was not ready before its startup deadline. Card Ab12Cd34 was given back to the queue; codex-gpt61sol-high takes no card in implementation until impl-codex-1 starts its agent."
- a card kept: "the agent of impl-codex-1 failed to start 3 times in a row: it was not ready before its startup deadline. Card Ab12Cd34 stays with it because only codex-gpt61sol-high may take it; codex-gpt61sol-high takes no card in implementation until impl-codex-1 starts its agent."
- a card it had begun: the same text, with "Card Ab12Cd34, which it had begun, stays with it;" before the part about the type.
- no card: the same text without the sentence about the card.

A kept card that is given back later, once the user lifts its restriction, posts no further alert.

What to do, for example: "Look at the screen of the instance impl-codex-1 in its tmux session and fix what stops the agent; kankan keeps restarting it. Once fixed, `kankan instance recover impl-codex-1` lets its agent type take cards again."

The A2 alert of each failed start goes on as today.

## 6. Setting

The user can change the number of failed starts in a row after which an instance is not starting (3 by default). It is a workflow customization ([ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), and the local configuration may override it.

## 7. Acceptance tests

1. A card goes to an instance whose agent never becomes ready. After three failed starts, the card has no holder and no label or comment from this episode, alert A9 names the instance and the card, and the card goes to an instance of the phase's other type.
2. While the instance keeps failing, a new card in the same phase never goes to its type, even when that type has room. A card whose implementer label names that type waits with `type <type> not starting`. A card whose ticked agent items restrict it to that type waits with `workflow agent unavailable`.
3. The failing agent starts at last: `kankan status` no longer shows it as blocked, and the type takes cards again.
4. A card in `Implementation` whose implementer label names the failing type stays with the instance after three failed starts, and A9 says so. Removing the label gives the card back, and another type takes it, with no second A9.
5. An instance whose agent fails to start twice, then starts, then fails twice more is never shown as not starting, and no A9 is posted.
6. An agent that starts logged out is not counted as a failed start.
7. A card the instance had already begun gets `Error` at each failed start and stays with the instance. After three failures, A9 says so and the type is paused.
8. The setting changed to 1: the card goes back after the first failed start.
9. While the type is paused, `kankan instance recover` on the instance ends the pause: the instance is removed, and the next card of the phase may go to the type again.
10. After kankan gives up restarting the instance (alert A3), its type stays paused until the user runs `kankan up`, `kankan start` or `kankan instance recover`. Plain `instance recover` frees the slot held by a cardless given-up instance.
11. A newly created implementer label or newly ticked agent items that leave no type other than the holder's, applied before the live recheck, keep the card with its holder.
12. A startup or recovery that clears the pause before the release transaction keeps the assignment.
13. With the threshold set to 7, a rapid startup failure still triggers fallback on the seventh failure.

## 8. Out of scope

- Giving back a card the instance has already begun: its work is in the instance's worktree.
- Repairing the agent's startup. Prompts kankan should answer are added to the harness's adapter ([agents §9](workflowagents_spec_functional.md#9-harness-prompts)).
- Different thresholds for different harnesses, and a growing delay between restarts.
- Instances that started but later stop on a screen kankan does not recognize.

## 9. Decisions

| Decision | Asked by |
|---|---|
| A card whose agent items or implementer label leave no other type is never given back; it waits for the instance | user, 2026-12-12 |
| The failing type is paused in its phase until its instance starts, or until `kankan up`, `kankan start` or `kankan instance recover`, rather than the released card alone remembering the type | user, 2026-12-12 |
| No label or comment on a card given back; the alert reports it | carried over from how kankan gives back cards it has not begun |

## 10. Specification sections changed

- [agents F§5.5](workflowagents_spec_functional.md#55-processes-and-recovery): a row for an agent that does not start, and the ending of the pause by `kankan up`, `kankan start` and `kankan instance recover`.
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) rule 1: a paused type cannot take a card.
- [agents F§10](workflowagents_spec_functional.md#10-alerts): alert A9.
- [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests): the tests of [§7](#7-acceptance-tests).
- [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization): the setting.
