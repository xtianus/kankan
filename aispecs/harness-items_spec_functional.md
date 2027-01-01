# Harness items in the `Workflow` checklist — functional specification

This feature defines the harness items that kankan adds to the `Workflow` checklist ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show)). The technical side is in the [technical specification](harness-items_spec_technical.md).

## 1. The items kankan offers

When kankan normalizes a card, the only agent restrictions it adds to `Workflow` are those naming a harness: `do not use <harness> for <phase>`, for example `do not use claude for analysis` ([excluded-agents F§2](excluded-agents_spec_functional.md#2-the-items-kankan-offers)). It adds one for each known harness in each of analysis, implementation and review ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)), grouped by phase in that order, all unticked.

kankan does not add items naming an agent type, such as `do not use claude-opus56-high for analysis`. The model and effort of each harness are chosen on the setting cards ([agents F§4](workflowagents_spec_functional.md#4-phase-setting-cards)), and a ticked harness item applies whatever they are.

The other `Workflow` items, their order and their defaults stay as they are.

## 2. Cards that already have items naming a type

kankan neither deletes nor changes the items of a card normalized earlier. A ticked `only use` item naming a type keeps its meaning wherever it is found: only an instance of exactly that type may take the card in that phase ([excluded-agents F§5](excluded-agents_spec_functional.md#5-cards-that-already-have-only-use-items)). When the type is not the one configured for its harness in the phase, the card is stuck and kankan reports it with `Error` and a comment ([unavailable-agents F§2–§3](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck)). To lift the restriction, the user unticks the item, and may tick the `do not use` items of the other harnesses instead.

When a card that has such items is normalized again, they stay with their ticks and kankan adds no item naming a type.

## 3. The user manual

The user manual presents `do not use <harness> for <phase>` as the way to choose the agents of a card, and says in one sentence that a ticked `only use` item of an earlier version keeps requiring the agent it names ([excluded-agents F§6](excluded-agents_spec_functional.md#6-the-user-manual)).

## 4. Out of scope

- Deleting the items naming a type from existing cards.
- The implementer label `impl: <type>`, which keeps binding a card to the exact type that implemented it ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)).
- Agent headings in card descriptions, which may still name a type ([workflow F§11](workflow_spec_functional.md#11-card-instructions)).

## 5. Acceptance tests

1. Claude and Codex serve analysis, implementation and review. A newly normalized card has six `do not use` items: `claude` and `codex` for analysis, then for implementation, then for review. All are unticked and none names a model or an effort.
2. Codex serves only review, and Claude serves all three phases. A newly normalized card has `do not use codex` items for all three phases ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)).
3. A card has `only use <type> for analysis` ticked and `only use <type> for review` unticked from an earlier version. The user removes its `✅` prefix and kankan normalizes it again: both items are still there with the same ticks, the `do not use` items are added unticked and no other item naming a type is added.
4. A card waiting in `Implementation` has an item naming a type ticked from an earlier version. An instance of that type takes it. When the phase uses another model of the same harness instead, no agent takes it and kankan reports it as stuck ([unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees)), while a card with an `only use <harness>` item of an earlier version ticked is taken by the new type.
