# Question cards take any free agent slot — technical specification

Implements [question-slots F](question-slots_spec_functional.md). Changes [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) rule 2 and [workflow T§11.1](workflow_spec_technical.md#111-assignment).

## 1. The type rules

**Implements F§2, F§3.** Rule 2 of [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) contains the one-working condition: no instance of the type's harness in the phase is `working`. The condition is tested in one place, `dispatcher._takers`, after the obstacles (`_obstacle`) and the usage reserve (`_held`). For a question card it is skipped, so every type that reaches it is a taker. Rule 3 (room) then decides which takers remain, and `choose_type` chooses among them as for any card. A free type takes the question at once; without one, the usage allowance of the paid types is checked: `READING_USAGE` while a reading is stale, and used-up harnesses left out.

- **Which cards.** A new helper of `dispatcher` tells whether a card is a question for the type rules: the phase is `impl` and `Context.kind` (the record's kind, else the label) is `question`. `_allowed` uses the same helper for its existing exception, the implementer label that does not bind a question. `_takers` calls it once per card.
- **Known limitation.** The record's kind comes before the label, as everywhere in the dispatcher. A card that already has a `task` record and gets the `question` label while it waits unheld in `Implementation` is still assigned and activated as a task, so it keeps the rule of task cards. This is so before the change too, and converting such a card is not part of this feature.
- **Room does not change.** `idle_instance` comes first, then `_counted` against `Context.maxima`. `InstanceView.working`, the maxima and the idle management (`_obsolete`, `_idle`) do not change either: an extra idle instance left by an answered question is stopped as today ([agents T§6.6](workflowagents_spec_technical.md#66-idle-instances)).
- **Force start.** The second pass of a ticked card ([force-start T§2](force-start_spec_technical.md#2-choosing-the-type-of-a-forced-card)) already ignores both the one-working condition and the room, for questions too, and does not change. Where only the slots decide, a question with a free slot is taken by the regular pass without the item, and one that waits with `max reached` gets it. The rest of [force-start T§3](force-start_spec_technical.md#3-when-the-item-is-offered) holds as for any card: a usage reserve alone can bring the item despite a free slot, and a full type that is not free and whose harness has used up its allowance does not bring it.
- **Reasons.** For a question, a type stopped by nothing else is always a taker, so `_takers` returns `MAX_REACHED` where it returned `BUSY` or, with a ticked agent item, `UNAVAILABLE`. The existing order of the reasons stays: a held type's reserve before `MAX_REACHED`, `MAX_REACHED` before the obstacles of other types. `UNAVAILABLE` remains for a question whose items leave no type, or whose first obstacle is a type that is not starting while an item is ticked.

## 2. What follows without a change

| Function | Effect for a question |
|---|---|
| `choose_type`, `prefer` | the preference runs over more types. `balance` counts instances in any state, so a working one matters only in a tie |
| `roomy_types`, `stale_for` | a harness with a working instance and room is now read before a paid type is chosen. The reading and `READING_USAGE` are the usual ones |
| `reserve_wait` | a type without an obstacle that is not known to be used up already counts as one that may still take the card, whether working or full: no comment, as before |
| `assign` | `decide` is evaluated again under the project lock with fresh records and instances, so ordinary dispatch stays within the maximum. Only a ticked `Force start` goes above it ([force-start T§2](force-start_spec_technical.md#2-choosing-the-type-of-a-forced-card)). A change of the label between the two reads changes `dependency_input`, and the card is skipped for that cycle |
| `dispatch` | the context is built again after each assignment, so several questions of one walk take one slot each. An instance with an `assigned` record counts as working, so a task card lower in the list waits (F§3, order of the list) |
| `activation` | it checks eligibility, agent items and label, never the one-working condition: no change |

Several question instances can be active in one clone. Each has its own worktree with a detached `HEAD`, its own conversation directory and its own lock ([workflow T§11.2](workflow_spec_technical.md#112-checkout), [§11.3](workflow_spec_technical.md#113-turns)), and an `integration:` branch is created under the project lock. This already happens today with two harnesses, and when a waiting instance resumes beside a working one.

No record, state file, setting or message changes, and no Trello read or write is added: [Kanban requirements](kanban_requirements.md) stay as they are. A dispatcher of the earlier version and one of the new version read each other's state. The rule applies from the first cycle of the new dispatcher, also to questions already waiting.

## 3. Specification and documentation updates on implementation

- [agents F§5.2](workflowagents_spec_functional.md#52-states): the one-working rule applies to taking new cards, except question cards. [Agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch): a link to this feature, "Taking a card" step 1, and "Why the maximum matters", which says that extra instances exist only because others wait for the user. [Agents F§12](workflowagents_spec_functional.md#12-acceptance-tests) test 3: its five cards are task cards.
- [workflow F§7](workflow_spec_functional.md#7-question-cards): when a question is taken.
- [harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card): the one-working condition, the sentence on free types and the example "Devin cannot take a second card" concern task cards.
- [excluded-agents F§3](excluded-agents_spec_functional.md#3-what-a-tick-means): for a question, a full type gives `max reached`, not `workflow agent unavailable`.
- [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) rule 2 and [workflow T§11.1](workflow_spec_technical.md#111-assignment): §1 above in short, with a link.
- [force-start F§7](force-start_spec_functional.md#7-acceptance-tests) test 14: the question waits for an implementer at its maximum.
- The user manual, in the paragraph on `Force start`, in the paragraph on the instances of a type and in the section on questions, without references to technical documents.
- `aiknowledge/questions.md`.
- The mark "(not implemented)" is dropped from the titles of this pair.

## 4. Tests

All offline, with the fake Trello. No live test is needed.

- `tests/test_choose_type.py`: the choice for a question and for a task card on the same instances (F§4 tests 1, 2, 3, 8, 9 and 10), including the reason with and without a ticked agent item.
- `tests/test_dispatcher_cycle.py`: full cycles with real records and instance refs, for several questions in one walk, the idle instance, the order of the list, the task card after an answer (F§4 tests 2 to 7) and a question given back by its agent, reassigned and answered included (F§2).
- `tests/test_force_start.py`: where only the slots decide, a question with a free slot is not offered `Force start`, one without is.
- `tests/test_acceptance_index.py`: the feature's entry.
