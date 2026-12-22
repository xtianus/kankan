# Cards on `HOLD` hold back no other card — functional specification (not implemented)

While a started card is on `HOLD`, its affected files no longer make other cards wait in `Implementation`.

Changes [workflow F§5.1](workflow_spec_functional.md#51-normalization), [workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards), [workflow F§12](workflow_spec_functional.md#12-hold), [workflow F§15](workflow_spec_functional.md#15-acceptance-tests) and [overlap-wait F§2](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card).

## 1. Problem

A card in `Implementation` waits for every card started earlier whose affected files overlap its own ([workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards)). This is also true when the earlier card is on `HOLD`: nobody works on it, it may stay so for days, and the later card waits all that time. On the development board, [fDFl4jmn](https://trello.com/c/fDFl4jmn) waited for [dacAgsV2](https://trello.com/c/dacAgsV2) although the latter was on `HOLD`.

## 2. While the earlier card is on `HOLD`

A started card that carries the `HOLD` label makes no other card wait for its files.

- The label alone decides. It counts as soon as kankan next reads the board, even if the agent working on the card has not yet saved its work and given the card back.
- It counts in every list of the workflow: `Normalization`, `Analysis`, `Implementation`, `Review` and `Integration`. A started card moved to `Normalization` keeps its claim order but gets `HOLD` there from kankan ([workflow F§5.1](workflow_spec_functional.md#51-normalization)), so from then until the user removes the label it holds back no other card.
- It does not matter who set the label, the user or kankan.
- A waiting card that nothing else holds back becomes available to an implementer at kankan's next check of the board. If it also overlaps another started card that is earlier and not on `HOLD`, it waits for that one, and `kankan status` and the comment name that one.
- The card on `HOLD` loses nothing: it keeps its plan, its branch and its claim order, and once its agent has given it back `kankan status` shows it with reason `hold` in the phase lists, as before.

## 3. When `HOLD` is removed

The usual order applies again from the next time kankan gives out implementation work, with the claim order the card had before `HOLD`:

- Later cards that overlap it and are still waiting for an implementer wait for it again. So does a card just given to an implementer that has not begun to work on it: kankan checks the order once more before the work begins, and puts the card back to wait.
- A later card that an agent is already working on is not interrupted, in any phase. It finishes that phase. If it then returns to `Implementation` for fixes, it waits for the earlier card.
- The card taken off `HOLD` does not wait for later cards that started meanwhile, because its claim is earlier. Two overlapping cards can therefore be worked on at the same time. This is already possible when two started cards turn out to overlap, and conflicts are resolved at integration ([workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards)).

## 4. The comment on a waiting card

The comment of [overlap-wait F§2](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card) also names `HOLD` among the events that end the wait:

> kankan: this card waits for https://trello.com/c/iPnUvHut (Fast purge of test lists within the Trello rate limit), started earlier, because both change `kankan/trello.py`, `tests/test_trello.py`. It will be taken once that card is put on `HOLD`, reaches Done or Blocked or leaves the workflow, or when the affected files of either plan no longer overlap.

Comments already on the board keep their text. There is still one comment per card waited for: a card that waits again for the same card after its `HOLD` is removed gets no second comment.

## 5. What does not change

- **Dependencies.** A card that depends on another card through an attached Trello card keeps waiting for it, whether or not that card is on `HOLD` ([dependency-waits F§1](dependency-waits_spec_functional.md#1-which-attachments-block-work)).
- **The card on `HOLD` itself.** It is given to no agent, and an agent working on it is asked to save its work and give it back ([workflow F§12](workflow_spec_functional.md#12-hold)).
- **Cards not on `HOLD`.** A started card that waits for another reason, such as an answer or an approval from the user, a dependency or a usage limit, still holds back the later cards it overlaps.

## 6. Acceptance tests

In all tests card A is started, card B is not started at the beginning, both have the same integration branch and their affected files overlap. Nothing but the overlap holds B back, and an implementer is free for it unless the test says otherwise.

1. A and B are in `Implementation`. A waits for another reason, such as an approval, and B waits with `overlaps A`. The user puts A on `HOLD`: at the next check B is given to an implementer, and `kankan status` shows A with reason `hold`.
2. The same with A in `Review`, `Integration`, `Analysis` or `Normalization`: B waits with `overlaps A` while A has no `HOLD`, and is given to an implementer once A has it.
3. An agent is working on A and B waits with `overlaps A`. The user puts A on `HOLD`. B is given to an implementer at the next check, even while A's agent is still saving its work.
4. A was claimed first and is on `HOLD` from the beginning. Started card D was claimed second and is not on `HOLD`. B overlaps both and has no overlap comment yet. B waits with `overlaps D` and gets one comment, naming D.
5. B waited for A and got the comment. No implementer is free. A is put on `HOLD`, and at the next check `kankan status` shows B waiting for a free implementer instead of `overlaps A`. `HOLD` is then removed: B waits with `overlaps A` again, with no second comment.
6. B started while A was on `HOLD`, and `HOLD` is then removed. B's agent goes on with its phase, and A can be given to an agent at the same time. When B returns to `Implementation` for fixes while A is still in the workflow, B waits with `overlaps A`.
7. After `HOLD` is put on A and removed, A's plan, branch and claim order are the same as before.
8. B has A attached as a dependency and A is on `HOLD`: B waits with `dependency`.
9. The overlap comment has the text of [§4](#4-the-comment-on-a-waiting-card).

## 7. Out of scope

- Interrupting or reordering work in progress when `HOLD` is removed.
- Freeing the files of started cards that wait for reasons other than `HOLD`.
- A comment on the card on `HOLD`, or on the card that no longer waits.

## 8. Decisions

| Decision | Source |
|---|---|
| A started card on `HOLD` does not hold back other cards, in any workflow list, also while its agent is still giving it back | the card `pb3QjPEX` |
| The plan, the branch and the claim order are kept, and the usual rules apply again once `HOLD` is removed, without interrupting work in progress | the card `pb3QjPEX` |
| Dependencies and the treatment of the card on `HOLD` itself do not change | the card `pb3QjPEX` |
| The overlap comment names `HOLD` among the events that end the wait | proposed here, so that the comment stays true |
