# Normalization for disabled harnesses — functional specification (not implemented)

[Card w6i3aH6a](https://trello.com/c/w6i3aH6a). Changes the options offered in [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§5.1](workflow_spec_functional.md#51-normalization), [excluded-agents F§2–§3 and F§6](excluded-agents_spec_functional.md#2-the-items-kankan-offers) and [harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show).

## 1. Workflow options during normalization

When kankan normalizes a card, its `Workflow` checklist offers one `do not use <harness> for <phase>` item for each known harness in each of analysis, implementation and review, in that order. The known harnesses are those described in [harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists). The items in each group follow the harness order in [harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness), with Claude, Codex, Devin where installed, then harnesses added through adapters. The list includes disabled harnesses and harnesses whose type selection is in progress, even if a harness checklist or the phase settings card itself is missing. Each missing item is added unticked. Existing items keep their ticks and positions.

The user can tick the item before enabling that harness. If the harness later becomes eligible to take cards in that phase, the tick excludes it from this card at the next assignment, per [excluded-agents F§3](excluded-agents_spec_functional.md#3-what-a-tick-means).

## 2. Cards normalized under an earlier version

To get missing items on an existing card, the user can add them by hand or normalize the card again as described in [workflow F§5.1](workflow_spec_functional.md#51-normalization). This applies to cards normalized under an earlier version and to exclusions for a harness added to the project after the card was normalized. The update itself does not trigger a new normalization.

## 3. User manual

The user manual explains how to exclude a currently disabled harness before enabling it, and that an unticked or missing item allows the harness under the usual assignment rules.

## 4. Acceptance tests

1. Claude is disabled for analysis and implementation and enabled for review. Codex is enabled for all three phases. A newly normalized card has one unticked item per known harness in each of the three phase groups.
2. All harnesses offered for review are disabled on `Review Agents`. A newly normalized card still receives the full set of review exclusions, unticked.
3. Before removing `HOLD`, tick `do not use claude for review` while Claude is disabled for review. Enable Claude before the card reaches `Review`. When Claude is available and Codex is temporarily busy, the card waits and Claude cannot take it. When Codex is available, it can take the card. In a separate run, untick the item while the card waits and verify Claude can then take it.
4. A card normalized under the earlier rule remains on `HOLD` with missing exclusions after the update. Normalize it again. The missing exclusions appear unticked, and an existing tick stays set.
5. Normalize a card while the settings checklist for a known disabled harness is missing. Verify that the card still gets the harness's exclusion for that phase. Verify that an optional harness whose program is absent has no exclusion items.
6. Tick the enabled switch for a disabled harness and leave its type choice incomplete. A newly normalized card has that harness's exclusion for the phase, unticked.
