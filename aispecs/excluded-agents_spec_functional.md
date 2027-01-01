# Excluded agents in the `Workflow` checklist — functional specification

The items of the `Workflow` checklist that choose the agents of a card say which harness must **not** take it, `do not use <harness> for <phase>`, instead of which one must. The technical side is in the [technical specification](excluded-agents_spec_technical.md).

Changes [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [harness-items F§1–§3](harness-items_spec_functional.md#1-the-items-kankan-offers) and [unavailable-agents F§2–§3](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck). In this file the **agent items** of a card are its `do not use … for …` items and its `only use … for …` items, the form of earlier versions. Where [limit-reassign F§2](limit-reassign_spec_functional.md), [assignment fallback F](assignment_fallback_spec_functional.md), [global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness) and [harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show) speak of the `only use` items, they apply to all the agent items.

## 1. Problem

Each ticked `only use <harness> for <phase>` item requires one harness. Two of them ticked for the same phase, such as `only use claude for review` and `only use codex for review`, contradict each other: no agent satisfies both and the card is stuck, although the user probably meant that either may take it.

Exclusions do not have this problem: two ticks exclude two harnesses, and every other harness may still take the card.

## 2. The items kankan offers

When kankan normalizes a card, it adds to `Workflow` one item `do not use <harness> for <phase>` for each known harness in each of analysis, implementation and review ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)), for example `do not use claude for analysis`. The items are grouped by phase in that order and are all unticked. kankan no longer adds `only use` items. The other `Workflow` items, their order and their defaults stay as they are.

As before, `kankan init` does not ask about these items and they have no workflow default.

## 3. What a tick means

- A ticked `do not use <harness> for <phase>` keeps every agent of that harness, whatever its model and effort, from taking the card in that phase. The other harnesses serving the phase may take it, by the usual rules of choice ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)).
- Several ticks for a phase add up: the card goes to a harness that none of them names.
- An item acts only on its own phase. `do not use codex for review` leaves Codex free to implement the card.
- An item naming a harness that does not serve the phase changes nothing. Names are compared exactly, so an item added by hand with a misspelled name also excludes nothing, and kankan does not report it.
- An unticked item, like a missing one, excludes nothing.
- The user may add an item by hand, for example for a harness added to the project after the card was normalized: that harness may have no item on the card, so it may take the card until the user excludes it. An item added by hand may also name an agent type, `do not use claude-opus56-low for review`, and then excludes only that type.

To have a card taken by one harness only, the user ticks the items of all the others.

The items are read when kankan assigns the card and, as before, once more just before the agent begins it: a card whose assigned agent was excluded in between goes back to its place in the list. Once the agent has begun the card, ticking an item for its harness does not take the card away from it. The items do not concern the teammates of team review or the partners, which are chosen on their own setting cards.

## 4. When the items leave no agent

A card whose ticked items exclude every agent configured for the phase is stuck. kankan reports it with `Error` and one comment, as for the other stuck cards ([unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees)). The comment gives this reason and fix:

| Case | Why | How |
|---|---|---|
| the `do not use` items exclude every configured agent, or every one that the `only use` items accept | "Its `Workflow` checklist has `do not use claude for implementation`, `do not use codex for implementation` ticked, which rules out every configured agent." | "untick one or more of them, or enable an agent they do not exclude on the `Implementation Agents` card in the `kankan` list" |

With a single ticked item the fix says "untick it, or enable an agent it does not exclude" instead of "untick one or more of them, or enable an agent they do not exclude". In the table of unavailable-agents F§3 this case comes after "no configured agent matches the ticked `only use` items". The two earlier cases concern the `only use` items alone, and their comments name only those. The new case names all the ticked agent items of the phase. The fix of the case "no configured agent matches the ticked `only use` items" asks to untick the item and, to choose another agent, tick an `only use` item, since a `do not use` item would exclude the agent it names. The fix of contradicting `only use` items asks to leave ticked only those that name the same configured agent.

In `Implementation`, an implementer label naming an agent that a ticked item excludes contradicts that item. The card is reported with the existing reason and fix of that case, "remove the label or untick the item", and the comment names only the items that contradict the label.

When the agents the items leave are only busy, paused, logged out or otherwise unavailable for a while, the card waits without a report, as before. `kankan status` keeps its waiting reasons: `workflow agent unavailable` when the items leave no agent, or when the phase has a ticked agent item and the agents left are busy or not starting (a question card whose agents are only full shows `max reached` instead, [question-slots F§2](question-slots_spec_functional.md#2-when-a-question-card-is-taken)); `workflow agents conflict` when `only use` items contradict each other or an agent item contradicts the implementer label.

A card held by an agent stalled by a usage limit is reassigned only to an agent its items do not exclude ([limit-reassign F](limit-reassign_spec_functional.md)). When there is none, the card stays with its holder and the comment asks to change the agents of the phase or the `do not use` and `only use` items of the card's `Workflow` checklist.

## 5. Cards that already have `only use` items

kankan neither renames, deletes nor unticks the `only use` items of cards normalized by an earlier version, and a ticked one keeps its meaning: only the harness or the type it names may take the card in that phase. A restriction the user already chose is therefore neither reversed nor lost with the upgrade. kankan cannot tell who added an item, so an `only use` item added by hand works in the same way.

- Two contradicting `only use` ticks still leave such a card stuck, with the existing comment.
- When such a card is normalized again, its `only use` items stay with their ticks and kankan adds the missing `do not use` items, unticked.
- When both kinds are ticked, the agent must satisfy both: it is one the `only use` items require and no `do not use` item excludes.

## 6. The user manual

The user manual presents `do not use <harness> for <phase>` as the way to choose the agents of a card, says that several ticks can be combined, explains how to keep a card to a single harness and that a disabled harness can be excluded before it is enabled, and says in one sentence that a ticked `only use` item of an earlier version keeps requiring the agent it names.

## 7. Out of scope

- Converting or removing the `only use` items of existing cards.
- Preventing the user from excluding every harness of a phase: the report of §4 covers it.
- Items for integration, which has none today.
- The implementer label and the agent headings in card descriptions, which keep their meaning.

## 8. Acceptance tests

1. Claude and Codex serve analysis, implementation and review. A newly normalized card has six agent items, all unticked: `do not use claude for analysis`, `do not use codex for analysis`, then the two for implementation, then the two for review. It has no `only use` item.
2. Codex serves only review, and Claude serves all three phases. A newly normalized card has `do not use codex` items for all three phases ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)).
3. Claude and Codex serve implementation and review. A card with `do not use codex for review` ticked can be implemented by Codex. In `Review` only Claude takes it: while Claude is busy the card waits without `Error`, even if Codex is free.
4. Claude, Codex and Devin serve implementation. A card with `do not use claude for implementation` and `do not use codex for implementation` ticked is taken by Devin.
5. Claude and Codex serve implementation and both are excluded: the card gets `Error` and one comment naming the two items, the configured agents and the fix of §4. The user unticks one: `Error` goes away and that harness takes the card.
6. A card in `Implementation` has the implementer label of a Codex type and `do not use codex for implementation` ticked: it is reported as stuck with the label and the item, and goes on when either is removed or unticked.
7. A card normalized by an earlier version has `only use claude for implementation` ticked: Claude takes it and Codex never does. With `do not use claude for implementation` ticked too, it is reported as stuck with the reason and fix of §4, naming both items.
8. A card with one ticked and one unticked `only use` item from an earlier version is normalized again: both are still there with the same ticks, and the `do not use` items are added unticked.
9. `do not use claude for implementation` is ticked and the model of Claude is changed on `Implementation Agents`: Claude still does not take the card. With an item added by hand that names the Claude type in force instead, Claude does not take the card until the phase uses another Claude model.
10. An implementer stalled by a usage limit holds a card on which every other harness of the phase is excluded. The user ticks `Reassign to another agent`: the item is unticked, a comment explains why and the card stays. After unticking one exclusion and ticking again, that harness takes the card.
11. A card has `do not use codex for implementation` ticked and Codex has been assigned the card but has not begun it: the card is given back and Claude takes it. When Codex has begun the card before the tick, it keeps it.
12. Only Claude and Codex serve implementation. A card with `do not use devin for implementation` ticked is taken as if the item were not there.
13. A card has `only use claude-opus56-low for implementation` ticked, from an earlier version, and `do not use codex for implementation`, while Claude serves the phase with `claude-opus56-high`: the comment gives the case "no configured agent matches the ticked `only use` items" and names only the first item.

## 9. Decisions

| Decision | Asked by |
|---|---|
| The items say `do not use` and exclude the harness they name | the user, card `cOfc28uc` |
| `only use` items on existing cards keep their meaning instead of being reversed, renamed or ignored | the analyst: any of the three would silently change who takes a card the user has already restricted; it continues the rule of [harness-items F§2](harness-items_spec_functional.md#2-cards-that-already-have-items-naming-a-type) |
| Excluding every agent is reported as stuck rather than ignored | the analyst, from the existing rule of [unavailable-agents F§2](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck) |
