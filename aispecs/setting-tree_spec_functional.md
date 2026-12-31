# Setting cards as choice trees — functional specification

## 1. Purpose and scope

Each checklist of a setting card lists every agent type its harness offers, one item per model version and effort ([agents F§4.1](workflowagents_spec_functional.md#41-the-cards)). With several families, versions, variants and efforts the list is long, and the user must find one name among dozens. With this feature, each checklist becomes a **choice tree**. It shows the current choice as a short path of ticked items: family, version, variant and effort. Unticking one item of the path shows the alternatives at that point. Ticking an alternative leads, one step at a time, to a complete agent type.

This applies to the six setting cards of the `kankan` list: `Analysis Agents`, `Implementation Agents`, `Review Agents`, `Integration Agents`, `Team Review Agents` and `Partner Agents` ([strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners)). Each card keeps one checklist per harness, named after the harness. The harness is therefore never an item: it is the checklist.

**Prerequisite.** This feature relies on the [fast-poll window](https://trello.com/c/7XnIwKPz) (card `7XnIwKPz`, [fast-poll functional](fast-poll_spec_functional.md)), which is implemented. While a card's window is open, kankan checks it every 3 seconds, so each step of a choice gets an answer within seconds rather than within half a minute ([§5](#5-reaction-times)).

It changes [agents F§4.1](workflowagents_spec_functional.md#41-the-cards) (the items of the checklists), [agents F§4.2](workflowagents_spec_functional.md#42-validity) (validity), [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies) (when a change applies), [agents F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up) (seeds and `kankan up`), [agents F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations) (withdrawn combinations), [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests) (acceptance tests 8–10), [ops F§4](workflowops_spec_functional.md#4-kankan-doctor) (`doctor` synchronizing the checklists) and [ops F§9.1](workflowops_spec_functional.md#91-user-commands) (`kankan status`).

## 2. The levels

An agent type is chosen in four **levels**, in this order:

| Level | Items | Example (Codex) | Example (Claude) |
|---|---|---|---|
| family | the families of the harness | `gpt` | `fable`, `opus`, `sonnet`, `haiku` |
| version | the versions of the chosen family, as the digits of the type name | `61`, `6`, `56` | `55`, `5`, `48` |
| variant | the variants of the chosen version, only when the version has any | `sol`, `terra` | (none) |
| effort | the efforts of the chosen model | `ultra`, `max`, `xhigh`, `high`, `medium`, `low` | `max`, `xhigh`, `high`, `medium`, `low` |

- The order of the items within a level is the adapter's order ([agents F§4.1](workflowagents_spec_functional.md#41-the-cards)): families from most to least powerful, versions from newest to oldest, variants in the adapter's order, efforts from highest to lowest.
- **A level with a single option is chosen automatically and not shown.** For example, Codex offers only the family `gpt`, so a Codex checklist never shows `gpt` and starts at the version. A Claude version has no variant, so a Claude checklist never shows a variant level. A model with a single effort completes the type as soon as it is reached.
- When a version offers both a model without a variant and models with variants, the variant level shows the item `base` for the model without one.
- Only types the adapter offers appear. A level never shows an option that leads to no offered type.

## 3. What a checklist shows

A checklist starts with its switch item `<harness> enabled` ([harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists)). Unticked, it is the only item. Ticked, the checklist shows after it the **path** chosen so far, from the first shown level down: one ticked item per level. When the path is not complete, it also shows the **open level**, the unticked options of the first level not yet chosen, placed after the path.

- **Complete:** the path reaches the effort level and names one offered type. Only the ticked path is shown. For example, the Codex checklist for `codex-gpt62sol-medium` shows `62`, `sol` and `medium`, all ticked.
- **Incomplete:** the path stops before the effort level. For example, the Codex checklist shows `62` ticked, then `astra`, `sol`, `terra` and `luna` unticked.
- **Empty:** nothing is ticked, and the checklist shows the options of the first shown level, unticked.

The checklist's help text in the card's description explains the tree in a few lines: untick an item to see its alternatives, tick one alternative per level, and the type applies once the effort is ticked.

## 4. Changing the choice

The user changes the choice only by ticking and unticking items. kankan answers each step by rewriting the checklist:

1. **Unticking an item of the path** deletes the items of the levels below it. The unticked item then becomes one of the options of its level, shown in the adapter's order with its siblings. For example, unticking `sol` on `62`, `sol`, `medium` shows `62`, `astra`, `sol`, `terra`, `luna`. Unticking `62` instead shows `62` and the other versions (`61`, `6`, …), all unticked.
2. **Ticking an option of the open level** adds it to the path and deletes its unticked siblings. The options of the next shown level then appear after it. Levels with a single option are chosen automatically along the way. Ticking an effort completes the type.
3. **Ticking two options of the open level** before kankan has answered is ambiguous. The checklist is invalid ([§6](#6-validity-and-the-value-in-force)) and kankan does not rewrite it until the user unticks one of them.

A user can stop at any level and come back to it later. The steps can be done in any rhythm: kankan always answers from what the checklist shows when it reads it.

Items that the user adds by hand are not part of the tree. A ticked item that is not an option of its position makes the checklist invalid, with the message of [agents F§4.2](workflowagents_spec_functional.md#42-validity) naming the item. An unticked one is deleted at the next rewrite.

## 5. Reaction times

- The first tick or untick on a card is noticed at the usual pace of the setting cards, within about 20 seconds ([agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies)). It opens the card's fast-poll window.
- While the window is open, kankan answers a step that does not complete a type, an untick or a tick at a level above the effort, about **3 seconds** after noticing it. It does not wait for the card to be untouched for 10 seconds.
- kankan judges a step that completes a type, or that empties the checklist of an optional card ([§6](#6-validity-and-the-value-in-force)), as it judges a change today. It waits until the card has been untouched for 10 seconds and then comments "applied: `<old>` → `<new>`, from the next task" ([agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies)). Within a window, that comment arrives about 10 to 13 seconds after the user's last step.
- kankan's own rewrites of a checklist (items added and deleted, automatic choices) are not the user's activity. They neither open nor extend a window, and they never delay the judgement of the user's choice.
- While no instance runs, kankan does not read the setting cards. A step waits for the next start or `kankan doctor`, as any change does today.

## 6. Validity and the value in force

The rules of [agents F§4.2](workflowagents_spec_functional.md#42-validity) change as follows for each checklist whose switch is ticked (an unticked or missing switch comes first, [harness-enable F§6](harness-enable_spec_functional.md#6-validity)):

| What the checklist shows | Phase card | `Team Review Agents`, `Partner Agents` |
|---|---|---|
| a complete path naming an offered type | that type applies | that type applies |
| an incomplete path | the value in force stays; no `Error`, no comment | the value in force stays; no `Error`, no comment |
| empty (no option ticked) | the value in force stays; no `Error`, no comment; a harness without a type in force does not serve the phase | **none**: the harness is not a teammate or a partner; applied like a change |
| two ticked options at one level, or a ticked item that is not an option of its position | invalid | invalid |

- An incomplete or empty checklist on a phase card is a **choice in progress**, not an error. The harness keeps running the value in force until the choice is complete, however long that takes.
- An invalid checklist keeps the value in force, gets `Error` and one comment naming the problem, as today. The other problems of a card (duplicated or unknown checklists, and a missing checklist of a harness in use) are unchanged; a missing checklist of a harness not in use is no problem ([harness-enable F§6](harness-enable_spec_functional.md#6-validity)).
- A complete type rejected by its model check gets `Error` as today ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)). The path stays as the user ticked it, and unticking one of its items starts a new choice.

`kankan status` shows, for each harness whose checklist is a choice in progress, the value in force followed by `choice in progress on <card>`, or `not in use, choice in progress on <card>` when it has none ([harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show)).

## 7. Paths written by kankan

Wherever kankan ticks a type today, it writes the ticked switch followed by the complete path of that type instead; a harness without a type gets the unticked switch alone, or the ticked switch with the first level ([harness-enable F§5](harness-enable_spec_functional.md#5-kankan-up-and-the-switches)):

- **Creation:** `kankan up` creating a card, and `doctor` recreating a missing one with the value in force ([agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies), [agents F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up)). A harness with no type gets an unticked switch.
- **Seeds:** a `kankan up` list for a card writes the complete path of each named type under a ticked switch and unticks the switch of every other harness. This also applies when the user had a choice in progress ([harness-enable F§5](harness-enable_spec_functional.md#5-kankan-up-and-the-switches)).
- **Withdrawn types** ([agents F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations)): when the adapter stops offering the type of a complete path, `doctor` writes the complete path of the value in force if it is still offered, otherwise the seed's, with the comment of agents F§4.6. An Antigravity type that moved to the other Antigravity harness gets a comment naming its new type, also when no type is left to write ([agy-quota-groups F§7](agy-quota-groups_spec_functional.md#7-existing-boards)). When an item of an incomplete path, or an option of the open level, is no longer offered, kankan rewrites the checklist from the first level that changed. The path above that level stays, and the options are shown again in the adapter's order. A new option offered by the adapter appears in the open level where it belongs.
- **Existing boards:** the switches are added as in [harness-enable F§8](harness-enable_spec_functional.md#8-existing-boards). The first time kankan reads a setting card that still has the full list of types, it rewrites each checklist whose switch is ticked. A checklist with one ticked type becomes the complete path of that type. A checklist with no tick becomes the empty tree, which on an optional card keeps the meaning "none". A checklist with several ticks becomes the complete path of the value in force, with one comment like the one of agents F§4.6. The rewrite posts no "applied" comment and changes no value in force.

## 8. Acceptance tests

1. A Codex checklist offering `gpt` 6.2 with `astra`, `sol`, `terra` and `luna`, and older versions, with `codex-gpt62sol-medium` in force: the checklist shows `62`, `sol` and `medium`, ticked, and no `gpt` item.
2. Unticking `sol` in test 1: within about 3 seconds of kankan noticing it (with the window open), the checklist shows `62` ticked, then `astra`, `sol`, `terra` and `luna` unticked, and `medium` is gone. The value in force stays `codex-gpt62sol-medium`, with no comment and no `Error`.
3. Ticking `terra` in test 2: the variants other than `terra` disappear and the efforts of `gpt-6.2-terra` appear, unticked. Ticking `high` completes the type. About 10 to 13 seconds after that tick, the card gets "applied: `codex-gpt62sol-medium` → `codex-gpt62terra-high`, from the next task", and the checklist shows `62`, `terra` and `high`.
4. Unticking `62` in test 1 removes `sol` and `medium` and shows `62`, `61`, … unticked. Ticking `61` shows the variants of 6.1.
5. A Claude checklist shows family, version and effort only, never a variant level. Unticking the family shows `fable`, `opus`, `sonnet` and `haiku`.
6. A phase card left with an incomplete or empty checklist keeps the value in force for that harness indefinitely, without `Error` or comment. `kankan status` shows the value in force with `choice in progress on <card>`.
7. On `Team Review Agents`, unticking the first shown item of the Codex path and leaving the checklist empty: after 10 seconds untouched, the card gets the "applied" comment with Codex no longer a teammate. Ticking a path again makes Codex a teammate.
8. Ticking two variants at once before kankan answers: the card gets `Error` and one comment, the value in force stays, and unticking one of the two removes the `Error` and continues the tree.
9. kankan's own rewrites neither open nor extend a fast-poll window. Without user activity, the window closes after the configured duration from when kankan noticed the user's last activity.
10. `kankan up` naming `claude-opus5-high` for a harness writes the complete path `opus`, `5`, `high` and comments the change. A newly created card holds the complete paths of the seeds. On an optional card, a harness that is not a teammate has an unticked switch ([harness-enable F§5](harness-enable_spec_functional.md#5-kankan-up-and-the-switches)).
11. The adapter withdraws the type in force: `doctor` writes the complete path of the seed and comments it as in agents F§4.6. A withdrawn variant in an open level disappears from it. A newly offered version appears in its place in the open level.
12. A board created before this feature, with one ticked type per checklist: after the first read, each checklist shows the complete path of its ticked type, and no "applied" comment and no change of the value in force follow.
13. A version offering a model without a variant and models with variants shows `base` among its variants. Ticking `base` leads to the efforts of the model without a variant.

## 9. Out of scope

- A terminal picker for agent types. No terminal step asks the user to choose among agent types: `kankan init` asks for none, and `kankan up` takes them as arguments ([agents F§7.1](workflowagents_spec_functional.md#71-kankan-up)).
- The `do not use <harness> for <phase>` and `only use <type or harness> for <phase>` items ([excluded-agents F§3](excluded-agents_spec_functional.md#3-what-a-tick-means)) of the `Workflow` checklist of work cards ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)), which stay as they are.
- Faster noticing of the first step on a card, which belongs to the fast-poll window.
