# Question cards take any free agent slot — functional specification

A question card waiting in `Implementation` is given to an agent as soon as an agent type that may take it has a [free slot](#2-when-a-question-card-is-taken), even while another instance of that type is working.

Changes [agents F§5.2](workflowagents_spec_functional.md#52-states), [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests), [workflow F§7](workflow_spec_functional.md#7-question-cards), [harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card) and [excluded-agents F§3](excluded-agents_spec_functional.md#3-what-a-tick-means).

## 1. Problem

An agent type takes a new card only when none of its instances is working in that phase ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). Before this feature the rule also applied to question cards, although a question usually needs a short answer and changes no code. A question could therefore wait for hours behind a long implementation.

Example: `claude-opus56-low` was the only implementer type, with a maximum of 5. One instance waited for the user and one worked on a task card. A question card waited with reason `type claude-opus56-low busy`, although three more instances were allowed.

## 2. When a question card is taken

For a question card in `Implementation`, an agent type that has a working instance can take the card like one that has none.

- **A free slot is enough.** The type has a free slot when it has an idle instance that can take a card (one that `kankan status` shows as `blocked`, because of an unrecognized screen or a dirty worktree, cannot), or when its harness has fewer instances in the phase than its maximum. As today, instances count against the maximum whatever they do: those working, those waiting for the user or for a test run, those stopped by a usage limit and the idle ones, blocked or not. Only an instance that kankan has asked to exit and that holds no card no longer counts, even before it has exited.
- **What the other instances do does not matter.** They may be working on task cards or answering other questions. Several waiting questions can be given out at the same check, one per free slot.
- **The maximum stays the limit.** When no type that may take the question has a free slot, the question waits, and `kankan status` shows the reason `max reached` where it showed `type <type> busy` or, on a card with a ticked agent item, `workflow agent unavailable`. It is taken at a later check, once an instance is free or the maximum is raised. The one exception is `Force start`: a question whose item is ticked can start above the maximum ([force-start F§3](force-start_spec_functional.md#3-when-the-user-ticks-it)).
- **Free types too.** For a task card, a free type already working on a card of the phase cannot take another one ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)). For a question it can, up to its maximum, and it is preferred to paid types as usual.
- **"At once"** means at kankan's next check of the board for new cards, as for any card that does not have to wait.

This also holds for a question that its agent gave back and that waits in `Implementation` for another one, for example after `HOLD` or a reassignment. A reassigned question whose messages are all answered still waits for a new one first ([limit-reassign F](limit-reassign_spec_functional.md)).

## 3. What does not change

- **Task cards and merge requests.** They still wait for a type with no working instance. An instance answering a question is a working instance for this rule, as today: until it has answered, its type takes no new task card. Once it has answered it waits for the user and no longer counts as working, until a follow-up question makes it work again. A task card is then taken if no other instance of the type is working and the maximum is not reached.
- **How long a question keeps its slot.** The instance keeps the card until the user ticks `Question done` or the card leaves it in another way ([workflow F§7](workflow_spec_functional.md#7-question-cards)). Open questions therefore use up the maximum, and enough of them make every other card of the phase wait, as today. No slot is reserved for task cards.
- **A question that becomes a task in place.** When the user asks for a file that is not code, the same instance goes on with the card as a task ([workflow F§7](workflow_spec_functional.md#7-question-cards)), also while another instance of its type works on a task card.
- **The order of the list.** kankan goes down `Implementation` from the top and gives out each card that can be taken when it is reached. The order therefore matters in two cases, when no instance of the type is working:
  - with one free slot, the higher of a task card and a question takes it, and the other waits;
  - with more free slots, both are taken at the same check when the task card is higher. When the question is higher, the task card waits until the question is answered, because the type is then working.
- **Which type takes the question.** The usual order of preference applies ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)), among all the types with a free slot. A working instance does not set its type aside. It only counts, like every other instance, when a tie is settled by the fewest instances. When that order of preference needs the usage allowance of a harness to be read first, the question waits for the reading.
- **Everything else that keeps a card waiting.** `HOLD`, an empty description, the card's agent items, a harness that is logged out, paused, stopped by a usage limit or held by its usage reserve, a model that is not checked and agents that do not start have the same effect on a question as before.
- **Other phases.** An unlabelled card in `Analysis` that turns out to be a question is a task card for this rule until the analyst has classified it.

## 4. Acceptance tests

In all tests the cards are in `Implementation`. Nothing but the capacity holds them back, unless the test names another constraint.

1. One type with a maximum of 5 has one instance waiting for the user and one working on a task card. A question card is given to a third instance at the next check. A task card in its place waits with `type <type> busy`.
2. One type with a maximum of 2 has two instances, one working and one waiting for the user. A question card waits with `max reached`. When the instance waiting for the user releases its card, the question is taken, while the other instance is still working.
3. One type with a maximum of 1 is working on a task card. A question card waits with `max reached` and is taken when that instance has finished.
4. One type with a maximum of 3 is working on a task card and three questions wait. Two are given out at the same check, the two higher in the list. The third waits with `max reached`.
5. One type has a working instance and an idle one. A question card goes to the idle instance and no new instance starts.
6. One type with a maximum of 2 has one instance, which is answering a question. A task card waits with `type <type> busy`. Once the answer is posted, the task card is given to a second instance while the question is still open.
7. One type with a maximum of 2 has one instance waiting for the user. A task card and, below it, a question wait. The task card takes the last slot and the question waits with `max reached`. With the question above the task card, the question takes it and the task card waits with `type <type> busy`. With a maximum of 3 and the task card above, both are taken at the same check.
8. The only type is logged out, paused, stopped by a usage limit or held by its usage reserve, and has free slots: the question waits with the same reason as before.
9. Two types serve the phase and both have a working instance and a free slot. A question goes to the one the usual preference chooses. With `do not use <harness> for implementation` ticked for that one, it goes to the other. When the other has no free slot either, the question waits with `max reached`.
10. A free type with a maximum of 2 is working on a task card, and a paid type is idle. A question goes to a second instance of the free type. A task card goes to the paid type.

## 5. Out of scope

- Moving questions ahead of task cards in the list, or reserving slots for questions or for task cards.
- Letting task cards start while an instance of their type is answering a question.
- A separate maximum for questions.
- Closing an answered question by itself to free its slot.

## 6. Decisions

| Decision | Source |
|---|---|
| A question takes a free slot at once, also while another instance of the type is working | the card `eUhcflpq` |
| The configured maximum stays the limit, and the question waits when no slot is free | the card `eUhcflpq` |
| Task cards keep the current rule, so an instance answering a question still holds them back | the card `eUhcflpq` |
| Questions do not overtake task cards: with one free slot, the higher card in the list takes it | proposed here: the card asks that a question not wait for a working instance, not that it be taken before other cards |
| The choice among the types follows the usual preference | proposed here |
