# Normalization for disabled harnesses — technical specification (not implemented)

Implements the [functional specification](disabled-harness-normalization_spec_functional.md). Supersedes the offer source in [workflow T§4.3](workflow_spec_technical.md#43-checklists), [harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force) and [harness-items T§1](harness-items_spec_technical.md#1-offering-the-items). Uses the existing [workflow T§6](workflow_spec_technical.md#6-normalization) reconciliation protocol.

## 1. Inventory and item names

In `normalize.offered_items`, take one inventory from `adapters.adapter_types(project.main_checkout)` with its default optional-program filter. Put the available shipped names first in `adapters.shipped_types()` order, then append the remaining names in merged inventory order. This also handles a shipped entry removed by one override and restored by another. The lookup needs neither adapter model discovery nor the phase values in force. Feed that same ordered inventory to `checklists.do_not_use_items` for `analysis`, `impl` and `review`, retaining its phase order and spelling. `Normalizer.offered` caches the result lazily for a dispatcher cycle.

## 2. Card reconciliation and assignment

Keep `normalize.wanted_items` and `checklists.ensure_items` as the writer path. The full phase and harness ordering applies when there are no existing exclusions. When exclusions are already present, preserve their positions and append missing exclusions in the defined order. A retry rereads the card before creating a missing item. The normalized-stay marker and prefix continue to govern completion, with no data migration or new normalization trigger. `workflow.agent_items` and existing assignment and activation checks consume the resulting ticks. Dispatch continues to use `boardsettings.serving` to determine which harnesses serve each phase.

The board interaction uses the existing C1, C7 and C8 contract in [Kanban requirements §5](kanban_requirements.md#5-cards). C8 records the use of item creation in the expanded exclusion matrix. The existing position-by-append behavior suffices. The required checklist capacity is the fixed options plus three entries per known harness, plus any other items already in the checklist. Trello's 200-item cap leaves room for 61 harnesses on a fresh checklist with the current 17 fixed options. If the board refuses a write at capacity, the existing normalization error and retry path applies and the stay remains incomplete.

## 3. Verification

Use the fake board and dispatcher cycle to compare the ordered, named items and their ticks with the expected inventory across phases. Exercise mixed and all-disabled settings, a missing settings checklist, an absent phase settings card, and an incomplete choice. Control optional-program presence in the test fixture and include a project adapter so the checks cover both filtering and inventory order. Include a shipped harness removed in the user override and restored in the project override.

Exercise the review assignment using the generated item while changing the applied review settings and reviewer availability. Simulate an earlier normalized card by removing the items the earlier rule would have omitted while retaining its stay record, prefix and a ticked item. Poll the held card to verify its checklist stays as it was, then re-enter normalization and check the appended items and retained tick and position. Repeat the stay check on a current card after adding a project adapter between polls.
