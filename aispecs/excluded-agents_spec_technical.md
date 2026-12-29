# Excluded agents in the `Workflow` checklist — technical specification

Implements [excluded-agents F§2–§6](excluded-agents_spec_functional.md). Changes [harness-items T§1–§2](harness-items_spec_technical.md#1-offering-the-items), [workflow T§4.3](workflow_spec_technical.md#43-checklists), rule 1 of [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type), the activation match of [agents T§6.4](workflowagents_spec_technical.md#64-assignment) and [unavailable-agents T§1](unavailable-agents_spec_technical.md#1-deciding-that-a-card-is-stuck). "Agent items" has the meaning given there: both wordings.

## 1. Offering the items

**Implements F§2.** `checklists.only_use_items` becomes `checklists.do_not_use_items`, with the same parameter and order, and returns `do not use <harness> for <phase>`. `normalize.offered_items` calls it. `Normalizer.offered`, `normalize.wanted_items` and `checklists.ensure_items` do not change, so the items are added unticked, have no workflow default, and are added beside the `only use` items of a card normalized again (F§5).

## 2. Reading the items

**Implements F§3 and F§5.** `workflow.only_use` is replaced by `workflow.agent_items(card, phase)`, the only reader of both wordings. It returns the ticked agent items of the phase in board order, each a frozen dataclass `AgentItem`:

| Member | Meaning |
|---|---|
| `name` | the item's name, trimmed, as shown in comments |
| `who` | the harness or type it names; a type is told from a harness by its `-`, as before |
| `excludes` | true for `do not use`, false for `only use` |
| `accepts(type_name)` | whether an agent of that type satisfies the item: `who` equals the type or its harness, negated when `excludes` |

The names are matched exactly after trimming, as `only_use` does, and integration still has no items. `only_use` is removed rather than kept beside it, so that no caller can go on reading one wording only.

## 3. The consumers

**Implements F§3 and F§4.**

- **`dispatcher.static_types`.** The `only use` items keep their conflict rule: more than one type, more than one harness, or a type of another harness → `CONFLICT`. Exclusions never conflict with each other or with an `only use` item. When an implementer label is given and any agent item does not accept its type → `CONFLICT`; this replaces the comparison with the wanted type and harness and gives the same result for `only use` items. The allowed types are those every item accepts, and the label's when there is one; none → `UNAVAILABLE`.
- **`dispatcher._takers`.** The two places that answer `UNAVAILABLE` instead of `type <type> not starting` or `type <type> busy` when the card is restricted test `workflow.agent_items`, so any ticked agent item counts, as before.
- **`activation.type_match`.** An item that does not accept `holder_type` → `CONFLICT`, which releases an assignment that has not begun.
- **`agentreports._restricted`.** Tests `workflow.agent_items`. This filter runs before the decision, so a wording it did not know would leave a stuck card without a report.
- **Unchanged callers.** `limit_reassign.other_types` and the start fallback (`dispatcher._other_type`) go through `static_types` and `_allowed` and apply the exclusions without changes.

## 4. The report of a stuck card

**Implements F§4.** `agentreports.stuck` gains the case `items_excluded`, and `Stuck.items` holds the items the comment names. In this table `alone` is `static_types` without the label, as in unavailable-agents T§1:

| `case`, in order | Condition | `items` |
|---|---|---|
| `items_conflict` | `alone == CONFLICT` | the `only use` items |
| `items_unavailable` | `alone == UNAVAILABLE`, and the card has `only use` items that by themselves accept none of the phase's types | the `only use` items |
| `items_excluded` | `alone == UNAVAILABLE`, and the card has agent items | all the agent items |
| `labels_conflict` | as today | all the agent items (they are in the key only) |
| `label_items` | as today | the items that do not accept the label's type |
| `label_unavailable` | as today | all the agent items (they are in the key only) |

**`UNKNOWN`.** The rule for a serving harness without a resolved type also covers `items_excluded`. There, such a harness matters when no `do not use` item names it and, if the card has `only use` items, one of them names it or one of its types. An excluded harness is excluded whatever its type, so it never delays the report. In the other cases the rule stays as it is, with the `only use` items as "the items": the harnesses it looks at are the ones they name and, as today, the ones the implementer labels name.

**Keys.** `Stuck.key` keeps its form. For a card with `only use` items alone, the case and the items are the ones of today, so the upgrade does not repeat a comment already posted, except in the rare `label_items` case of §7.

## 5. Texts

**Implements F§4.** In `messages.py`:

- `AGENTS_WHY_ITEMS_EXCLUDED`, `AGENTS_FIX_ITEMS_EXCLUDED` (one item) and `AGENTS_FIX_ITEMS_EXCLUDED_MANY`, used by `why_text` and `fix_text`;
- `LIMIT_REASSIGN_NO_OTHER_TYPE` names the `do not use` and `only use` items of the card's `Workflow` checklist instead of its `only use` items alone;
- `AGENTS_FIX_ITEMS_UNAVAILABLE` and `AGENTS_FIX_ITEMS_UNAVAILABLE_MANY` ask to untick the items and, to choose another agent, tick an `only use` item that names a configured one; `AGENTS_FIX_ITEMS_CONFLICT` asks to keep only `only use` items that name the same configured agent.

The docstrings that mention the `only use` items (`tune.workflow_default`, `limit_reassign.other_types`, `dispatcher`, `activation`, `agentreports`, `normalize`) say agent items.

## 6. Documents

These texts describe the current behaviour and are updated with the code, each with a link to this feature where the wording changes:

- workflow F§4.3 (the sentence on stuck cards, the two table rows and the paragraph after the table) and test 44 of F§15; workflow T§4.3 (the bullet on the items, "Reading an option" and the table row);
- agents F§6 (taking a card), agents T§6.3 rule 1 and T§6.4 activation step 3; ops F§2.2 (`kankan init`) and the waiting reasons of `kankan status`;
- harness-items F§1–§3 and tests 1 to 3 of F§5, harness-items T§1, T§2 and T§4 (the names of the functions and tests);
- unavailable-agents F§1–§3 (with the new row of the table) and T§1; limit-reassign F§2; assignment fallback F§3, F§4 and F§8–§9, and T; global-pause F§3; harness-enable F§7 and test 15 of F§11, and T§5; harness-usage F§4 (which types are allowed); devin-harness F§2 and its paragraph on the `Workflow` checklist, and T; setting-tree F (the items that stay as they are);
- the user manual (F§6), and the knowledge base's [workflow notes](../aiknowledge/workflow.md).

Acceptance tests of other features that use a ticked `only use` item as their setting stay valid, since the item keeps its meaning, and are not rewritten. [The board requirements](kanban_requirements.md) do not change: the same calls create and read the items.

## 7. Known limits

- A misspelled name in an item added by hand excludes nothing and is not reported (F§3). A check would have to tell a mistake from a harness that is not installed or does not serve the phase, which is legitimate.
- An older card or a card normalized before a harness was added may lack its exclusion item ([disabled-harness-normalization F§2](disabled-harness-normalization_spec_functional.md#2-cards-normalized-under-an-earlier-version)).
- A card stuck before the upgrade because its implementer label contradicts only some of its ticked `only use` items gets one more comment after it: `label_items` names fewer items than before, so its key changes.
- With `only use claude` and `do not use claude` ticked together, while the type of Claude cannot be resolved, the card is reported only once it is.

## 8. Test strategy

Offline, with the fake board; the existing `only use` cases of each file stay as the regression tests of F§5.

- `tests/test_checklists.py`: order and names of the offered items, no item for a phase without harnesses.
- `tests/test_normalize.py`: the exact list of agent items of a new card (F§8 tests 1 and 2), and a card with `only use` items normalized again (test 8).
- `tests/test_choose_type.py`: one and several exclusions, another phase's item, an unknown harness, a type item against the type in force and a later one, both wordings together, the label conflict, and the waiting reason when the remaining agent is busy (tests 3, 4, 7, 9 and 12).
- `tests/test_agent_reports.py`: `items_excluded` with its texts for one and several items, its precedence and the items named in every case (tests 5, 6, 7 and 13), `UNKNOWN` for an unresolved harness that is or is not excluded, and one full cycle from the report to the assignment after an untick.
- `tests/test_launcher_activation.py` and `tests/test_dispatcher_cycle.py`: an exclusion ticked before and after the agent begins the card (test 11).
- `tests/test_limit_reassign.py`: a reassignment refused and then accepted (test 10).
- `tests/test_acceptance_index.py`: the entries of F§8, and the renamed tests.
