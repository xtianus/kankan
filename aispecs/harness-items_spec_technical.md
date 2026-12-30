# Harness items in the `Workflow` checklist — technical specification

Implements [harness-items F§1–§5](harness-items_spec_functional.md). It changes [workflow T§4.3](workflow_spec_technical.md#43-checklists) and builds on [harness-enable T§5](harness-enable_spec_technical.md#5-values-in-force).

## 1. Offering the items

**Implements F§1.**

- `checklists.do_not_use_items` takes only the harnesses of each phase and returns one `do not use <harness> for <phase>` item per harness ([excluded-agents T§1](excluded-agents_spec_technical.md#1-offering-the-items)), with the phases in the order of `_PHASES` and the harnesses in the order received. It has no parameter with types and no check for repeated names, since the adapter inventory contains unique harnesses ([disabled-harness-normalization T§1](disabled-harness-normalization_spec_technical.md#1-inventory-and-item-names)).
- `normalize.offered_items` passes the ordered project adapter inventory for all three phases ([disabled-harness-normalization T§1](disabled-harness-normalization_spec_technical.md#1-inventory-and-item-names)).
- `Normalizer.offered`, `normalize.wanted_items` and `checklists.ensure_items` are unchanged. [Agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) have no workflow default.

## 2. Reading the items

**Implements F§2.** `workflow.agent_items` returns the ticked `do not use` and `only use` items, types and harnesses alike ([excluded-agents T§2](excluded-agents_spec_technical.md#2-reading-the-items)), and `dispatcher.static_types` ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type)), `activation.type_match` ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)) and `limit_reassign.other_types` ([limit-reassign T§2](limit-reassign_spec_technical.md)) tell a type from a harness by its `-`. `agentreports` ([unavailable-agents T§1](unavailable-agents_spec_technical.md)) reads the same ticks, so a ticked item naming a type that is not configured is reported as before. `ensure_items` adds only the items a card lacks and never changes or deletes one, so normalizing a card again keeps its items naming a type.

The reading code cannot tell an item kankan added from one added by hand, so a hand-written item naming a type keeps working too. The documents do not present it as an option.

## 3. Documents

The implementation updates the texts that describe the items naming a type as offered: [workflow F§4.3](workflow_spec_functional.md#43-card-checklists) (its table, and the paragraph after it) and test 44 of [workflow F§15](workflow_spec_functional.md#15-acceptance-tests), [workflow T§4.3](workflow_spec_technical.md#43-checklists), [harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show), [devin-harness F](devin-harness_spec_functional.md) (the items of a phase Devin serves), [ops F§2.2](workflowops_spec_functional.md) (why `kankan init` does not ask about these items), the user manual's section on the card options and the knowledge base's [workflow notes](../aiknowledge/workflow.md). [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) describes the reading and stays.

[The board requirements](kanban_requirements.md) stay as they are: creating checklist items (C8) is used as before, with fewer items for each card.

## 4. Test strategy

- `tests/test_checklists.py`: the order of the harness items, the name `implementation`, and no item for a phase without harnesses.
- `tests/test_normalize.py`, on the fake board: the exact list of agent items of a new card with two harnesses in every phase (F§5 test 1) and with one harness serving a single phase (test 2), and a card with items naming a type normalized again (test 3).
- `tests/test_choose_type.py`: an item naming a type against the type in force and against a later one, beside an `only use` harness item (test 4); the report of the stuck card is covered by the existing `tests/test_agent_reports.py`. The existing cases on items naming a type stay, here, there and in `tests/test_limit_reassign.py`, as the regression tests of §2.
- `tests/test_acceptance_index.py`: the entries of F§5.
