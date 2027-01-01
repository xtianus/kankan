# Question cards take any free agent slot — implementation plan

Implements [question-slots F](../aispecs/question-slots_spec_functional.md) and [question-slots T](../aispecs/question-slots_spec_technical.md). Runtime code stays standard library only.

During the analysis, at `45d2019`, a throwaway prototype of step 2 passed mypy and the existing tests of `test_choose_type.py`, `test_dispatcher_crash.py`, `test_dispatcher_cycle.py`, `test_question_cards.py`, `test_limit_reassign.py`, `test_qa_e2e.py`, `test_eligibility.py` and `test_dirty_worktree.py`, together with drafts of the tests of step 1. Without the prototype the drafts on a question beside a working instance failed. Not tried: some parameters (a paused harness, a limited instance, a type not starting, an unfinished model check, a stale reading).

The plan was checked against `kankan-agents` at `575ed4a` (0.3.52), merged into the card branch. The rule is still tested in one place, `_takers`. [Force start](../aispecs/force-start_spec_technical.md#2-choosing-the-type-of-a-forced-card) is new there: its second pass already skips the one-working condition and the room, and stays as it is. Where only the slots decide, a question with a free slot is taken by the regular pass without the item, and one that waits with `max reached` still gets it.

## 1. Tests first

In `tests/test_choose_type.py`, with its helpers (`card(..., question=True)`, `view`, `choose`, `usage_choose`, `reserve_waits`):

- `test_a_question_takes_a_free_slot_beside_a_working_instance` (F§4 tests 1 and 3): `CLAUDE` alone, one instance `waitinguser` and one `working`. With a maximum of 5 the question gets `CLAUDE` and a task card gets `type <type> busy`. With a single working instance and a maximum of 1 the question gets `MAX_REACHED`. The same for an instance that only holds an `assigned` record.
- `test_a_question_waits_with_max_reached_when_no_slot_is_free` (test 2): a maximum of 2 with both instances taken gives `MAX_REACHED`, also with `do not use codex for implementation` ticked, where a task card gets `UNAVAILABLE`.
- `test_a_question_waits_for_the_same_obstacles_beside_a_working_instance` (test 8), parametrized: logged out, paused, a `limited` instance, a type not starting, a model check not finished, a reserve that holds. The reason is the same as for a task card.
- `test_a_question_goes_to_the_preferred_of_two_working_types` (test 9): `CLAUDE` and `CODEX` both working with room, and allowances that prefer one. The question goes to that one, and to the other with `do not use <harness> for implementation` ticked. When the other type has no free slot either, the ticked question gets `MAX_REACHED`. With the preferred harness's reading stale (`stale`), the question without the item waits with `READING_USAGE`.
- `test_a_question_goes_to_a_working_free_type` (test 10): `FREE` working with room and `CLAUDE` idle. The question goes to `FREE`, a task card to `CLAUDE`.

In `tests/test_dispatcher_cycle.py`, with full cycles and a small helper that adds a question or a task card to `Implementation`:

- `test_waiting_questions_take_one_free_slot_each` (test 4): maximum 3, a task card held by a working instance and three questions. One cycle assigns the two higher questions to two new instances, and the third has `max reached`.
- `test_a_question_goes_to_the_idle_instance_before_a_new_one` (test 5): one instance working, one idle. The idle one gets the question and no instance is created.
- `test_the_order_of_the_list_decides_between_a_task_card_and_a_question` (test 7), parametrized over the order and the free slots: the assigned cards and the reason of the one that waits (`max reached` for the question, `type <type> busy` for the task card).
- `test_a_question_takes_the_slot_of_a_released_instance` (tests 2 and 3), parametrized. Maximum 2, one instance working and one `waitinguser`: the question has `max reached`, and once the second record is released and its instance is idle, the next cycle gives it the question while the first still works. Maximum 1, the only instance working: the question has `max reached` and gets that instance once it is released. Put `HOLD` on the released card, so that it does not compete for the slot.
- `test_a_task_card_waits_only_until_the_question_is_answered` (test 6): maximum 2, one instance `working` on a question: the task card has `type <type> busy`. With that instance `waitinguser` the next cycle gives the task card to a second instance.
- `test_a_question_given_back_takes_a_free_slot` (F§2), parametrized: an unheld record of kind `question` beside a working instance, maximum 2. Without `qa_reassigned` it is assigned to a second instance at once. With an answered `qa_reassigned` marker (its `at` in the past) it has `awaiting question input`, and is assigned in the cycle after a new comment of a board member.

In `tests/test_force_start.py`: `test_only_a_question_without_a_free_slot_is_offered_the_item_when_slots_decide`: a busy implementer and a maximum of 2. The question is assigned without the item, and a second question, which waits with `max reached`, gets it. The existing test of question cards has a maximum of 1 and does not change.

Run them and see that the tests on a question beside a working instance fail with `type <type> busy`, `workflow agent unavailable` or another type. The tests of the obstacles, of the task card after an answer and the cases of the list order with nothing working and the task card waiting describe behaviour that must not change, and pass already.

## 2. The rule

- `kankan/dispatcher.py`: a helper `_question(card, phase, ctx)`, used by `_allowed` for the implementer label and by `_takers` to skip the one-working condition (T§1). Update the docstrings of `_takers` and `choose_type` (rule 2).
- `kankan/workflow.py`: the docstring of `InstanceView.working` says that question cards do not wait for it.
- `kankan/VERSION`: the next patch number after the one on the integration branch at the time of the commit (`0.3.53`, after `0.3.52` at `575ed4a`).

## 3. Specifications and documents

- The updates listed in [T§3](../aispecs/question-slots_spec_technical.md#3-specification-and-documentation-updates-on-implementation).
- `docs/user-manual.md`: in the paragraph that begins "Use combinations offered by your installed harness adapters", that question cards do not wait for a working instance and use any free slot within the maximum; in "Questions and replies", the same in one sentence, with the fact that an answered question keeps its slot while its agent still holds the card.
- `docs/user-manual.md`, on `Force start`: a working harness keeps a question card waiting only when it has reached its maximum. [Force-start F§7](../aispecs/force-start_spec_functional.md#7-acceptance-tests) test 14: the question waits for an implementer at its maximum.
- Drop "(not implemented)" from the titles of the `question-slots` pair.
- `tests/test_acceptance_index.py`: the entry `question-slots` in `ACCEPTANCE` (tests 1 to 10) and in `SECTIONS` (section 4).
- `aispecs/kanban_requirements.md` does not change: nothing new is required from the board.

## 4. Checks

- Create the worktree's `.venv` when missing (developer manual §1).
- `.venv/bin/mypy` exits 0.
- The changed test files, then the full suite through the suite warden.
- `python3 -I kankan.tune/check-version.py`, the phase check of this repository.
- All in one commit with the version.

## Affected files

- `kankan/dispatcher.py`
- `kankan/workflow.py`
- `kankan/VERSION`
- `tests/test_choose_type.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_force_start.py`
- `tests/test_acceptance_index.py`
- `aispecs/force-start_spec_functional.md`
- `aispecs/question-slots_spec_functional.md`
- `aispecs/question-slots_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/excluded-agents_spec_functional.md`
- `aiplans/question-slots_plan.md`
- `aiknowledge/questions.md`
- `docs/user-manual.md`
