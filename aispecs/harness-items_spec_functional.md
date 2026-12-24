# Harness items in the `Workflow` checklist — functional specification (not implemented)

This feature changes the `only use` items that kankan adds to the `Workflow` checklist ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show)). The technical side is in the [technical specification](harness-items_spec_technical.md).

## 1. The items kankan offers

When kankan normalizes a card, the only agent restrictions it adds to `Workflow` are those naming a harness: `only use <harness> for <phase>`, for example `only use claude for analysis`. It adds one for each harness serving analysis, implementation and review at that moment, grouped by phase in that order, all unticked.

kankan no longer adds the items naming an agent type, such as `only use claude-opus56-high for analysis`. The model and effort of each harness are chosen on the setting cards ([agents F§4](workflowagents_spec_functional.md#4-phase-setting-cards)), and a ticked harness item follows them when they change.

The other `Workflow` items, their order and their defaults stay as they are.

## 2. Cards that already have items naming a type

kankan neither deletes nor changes the items of a card normalized earlier. A ticked item naming a type keeps its meaning wherever it is found: only an instance of exactly that type may take the card in that phase. When the type is not the one configured for its harness in the phase, the card is stuck and kankan reports it with `Error` and a comment ([unavailable-agents F§2–§3](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck)). To lift the restriction, the user unticks the item, and may tick the harness item instead.

When a card that has such items is normalized again, they stay with their ticks and kankan adds none.

## 3. The user manual

The user manual presents `only use <harness> for <phase>` as the way to restrict a card to an agent, and says in one sentence that an item naming a type, on a card normalized by an earlier version, still requires that exact type.

## 4. Out of scope

- Deleting the items naming a type from existing cards.
- The implementer label `impl: <type>`, which keeps binding a card to the exact type that implemented it ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)).
- Agent headings in card descriptions, which may still name a type ([workflow F§11](workflow_spec_functional.md#11-card-instructions)).

## 5. Acceptance tests

1. Claude and Codex serve analysis, implementation and review. A newly normalized card has six `only use` items: `claude` and `codex` for analysis, then for implementation, then for review. All are unticked and none names a model or an effort.
2. Codex serves only review, and Claude serves all three phases. A newly normalized card has `only use codex for review`, and no `codex` item for analysis or implementation.
3. A card has `only use <type> for analysis` ticked and `only use <type> for review` unticked from an earlier version. The user removes its `✅` prefix and kankan normalizes it again: both items are still there with the same ticks, and no other item naming a type is added.
4. A card waiting in `Implementation` has an item naming a type ticked from an earlier version. An instance of that type takes it. When the phase uses another model of the same harness instead, no agent takes it and kankan reports it as stuck ([unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees)), while a card with the harness item ticked is taken by the new type.
