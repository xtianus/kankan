# Error on unavailable agents — functional specification

A card that no configured agent may ever take, because of its own agent restrictions, gets `Error` and a comment that says why it is stuck and how to fix it.

Changes [workflow F§4.2](workflow_spec_functional.md#42-labels) (causes of `Error`), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists) (the [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means)), [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments) and [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch).

## 1. Problem

The [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) of the `Workflow` checklist, `do not use <harness> for <phase>` and, from earlier versions, `only use <type> for <phase>` and `only use <harness> for <phase>`, restrict who may take a card. The items stay on the card as they were when it was normalized, while the agents of a phase change: the user chooses another model or effort, or disables a harness. A ticked `only use` item can then name an agent that no longer serves the phase, two ticked `only use` items can contradict each other, and the ticked items together can exclude every agent of the phase. The card waits forever at its place in the list and shows nothing. Only `kankan status` gives a reason, and it words it like the reason of a card whose agent is merely busy.

## 2. When a card is stuck

A card waiting in `Analysis`, `Implementation` or `Review` is **stuck** when none of the agents configured for that phase satisfies the card's restrictions. The agents configured for a phase are the types in force on its setting card, for example `Implementation Agents`. The restrictions are:

- the ticked [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) for that phase;
- in `Implementation`, except on question cards, also the implementer label `impl: <type>`.

A card is **not** stuck, and only waits as today, when:

- an agent it accepts is configured but cannot take it now: busy, at its maximum number of instances, logged out, stopped by a usage limit, not starting, or with a model that is not checked, was rejected or is no longer free. These end by themselves or are reported on the setting cards, the `Login` card or the `Alerts` card;
- the phase has no agent at all because every harness is disabled. The setting card already says so ([harness-enable F§3](harness-enable_spec_functional.md#3-disabling-a-harness)), and no change to the card would help.

An agent already working on the card, or holding it, is not affected by a later change of the restrictions.

## 3. What the user sees

When the restrictions are what keeps the card waiting, kankan adds `Error` and one comment. The card stays where it is, and the other cards of the list go on. The comment notifies like the other errors ([workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications)).

The comment has this form:

> kankan: this card is stuck: no agent can take it for implementation. `<why>` Agents configured for implementation: `claude-opus56-high`, `devin-swe21-high`. To fix it, `<how>`. Once an agent matches, the card goes on and kankan removes the `Error` it set.

A harness that serves the phase but whose agent kankan cannot determine at that moment is listed as `<harness>` (no usable type).

The reason and the fix depend on the case. When several apply, the comment gives the first one of the table; if fixing it leaves the card stuck for another reason, kankan comments again.

| Case | Why | How |
|---|---|---|
| ticked `only use` items contradict each other | "Its `Workflow` checklist has `only use claude for implementation`, `only use codex for implementation` ticked, and no agent can match them all." | "leave ticked only items that match one of the configured agents" |
| no configured agent matches the ticked `only use` items | "Its `Workflow` checklist has `only use claude-opus56-low for implementation` ticked, and no configured agent matches." | "untick it to accept any configured agent, tick an `only use` item that names a configured agent instead (add it by hand if it is missing), or, if the agent it names is still offered, choose it on the `Implementation Agents` card in the `kankan` list" |
| the `do not use` items exclude every configured agent, or every one that the `only use` items accept ([excluded-agents F§4](excluded-agents_spec_functional.md#4-when-the-items-leave-no-agent)) | "Its `Workflow` checklist has `do not use claude for implementation`, `do not use codex for implementation` ticked, which rules out every configured agent." | "untick one or more of them, or enable an agent they do not exclude on the `Implementation Agents` card in the `kankan` list" |
| several implementer labels | "Its labels `impl: claude-opus56-high`, `impl: devin-swe21-high` name different agents." | "keep at most one of these labels" |
| the implementer label contradicts a ticked item | "Its label `impl: devin-swe21-high` reserves it for that agent, but its `Workflow` checklist has `only use claude for implementation` ticked." | "remove the label or untick the item" |
| the implementer label names an agent that does not serve the phase | "Its label `impl: codex-gpt61sol-high` reserves it for an agent that is not configured." | "remove the label or, if that agent is still offered, choose it on the `Implementation Agents` card in the `kankan` list" |

The first two cases name only the `only use` items, the `do not use` case all the ticked agent items of the phase, and the label case only the items that contradict the label. With several ticked items the second case says "untick them" and "the agent they name", and the label case "untick the items"; with a single ticked item the `do not use` case says "untick it" and "it does not exclude". When a card carries both forms of the label of one agent, `impl: <type>` and the older `<type>`, the last two cases name both labels and say "remove these labels". The last case concerns merge-request cards: on a task card kankan already removes such a label ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)).

**Other reasons come first.** A card on `HOLD`, waiting for a dependency, an overlap, an approval or any other reason that `kankan status` shows before the agents, is not reported until that reason is gone. The user can therefore correct a card on `HOLD` without being interrupted.

**`Error` already there.** A card that already has `Error` gets only the comment, and kankan does not remove a label it did not set for this.

**One comment per problem.** While nothing changes the comment is not repeated, and an `Error` the user removes by hand without fixing the card is not set again. kankan comments again when the card is still stuck but its restrictions or the configured agents changed, and when a card that was fixed becomes stuck again, even for the same reason.

## 4. How it ends

kankan removes the `Error` it set for this, without a comment, the next time it reads the board (every 20 seconds by default) after the card stops being stuck. This happens when the user corrects the items or labels, when a matching agent is configured for the phase, or when the card leaves the list. The card keeps its place and is taken as usual. Adding `HOLD` to a stuck card does not remove its `Error`.

`kankan status` keeps showing the waiting reasons it shows today. With the Inspector on, this `Error` is inspected like any other ([inspector F§1](inspector_spec_functional.md#1-when-kankan-inspects-an-error)). Cards that are already stuck when kankan is upgraded are reported at the first board read.

## 5. Acceptance tests

1. `only use codex for review` is ticked and Codex is disabled on `Review Agents`. In `Review` the card gets `Error` and one comment naming the item, the configured agents and the ways to fix it. The next card of the list is taken.
2. `only use claude-opus56-low for implementation` is ticked and Claude serves the phase with `claude-opus56-high`: the card is reported in the same way.
3. Over many board reads with nothing changed there is still one comment. `Error` removed by hand does not come back. When the agents of the phase change and none matches yet, a new comment lists the new ones.
4. The user unticks the item: `Error` goes away and an agent takes the card. The same happens when, instead, the user chooses the named agent on the setting card.
5. `only use claude for implementation` and `only use codex for implementation` are both ticked: the comment says that no agent can match them all.
6. In `Implementation`, an implementer label that contradicts a ticked item, two different implementer labels, and a merge-request card whose label names an agent not configured each give the comment of their case. A question card with such labels is not reported for them.
7. The only agent matching the ticked item is busy, at its maximum, logged out, stopped by a usage limit or waiting for its model check: the card waits with no `Error` and no comment.
8. A stuck card on `HOLD` or waiting for a dependency is not reported; it is reported once that reason is gone. `HOLD` added to a reported card leaves `Error` in place.
9. Every harness of the phase is disabled: the card waits with no `Error`, whatever its ticked items.
10. A stuck card on which the user had set `Error` gets the comment, and keeps `Error` after it is fixed.
11. A reported card is fixed, then the same item is ticked again: `Error` returns with a new comment.
12. A reported card moved to `Done`, or to a phase where an agent can take it, loses the `Error`.

## 6. Out of scope

- Choosing another agent or changing the card's items on the user's behalf.
- Warning in `Normalization`, or before the card reaches the phase whose restriction cannot be met.
- An `Error` on cards whose matching agent is configured but unusable, such as a rejected model or a logged-out harness.
- New waiting reasons in `kankan status`.

## 7. Decisions

| Decision | Asked by |
|---|---|
| A card that would never move because of its agent restrictions gets `Error` and a comment with the reason and the fix | the user, card `MJgdVyhK` |
| The implementer label counts as a restriction, since it blocks a card in the same way and can contradict the checklist | the analyst |
| Temporary unavailability and a phase with every harness disabled are not reported on the card | the analyst, from "no other agents defined for that phase so that the card would never move" |
| kankan removes its own `Error` once the card is fixed | existing rule of [workflow F§4.2](workflow_spec_functional.md#42-labels) |
