# Normalizing a card again — functional specification

Every card that enters `Normalization` is normalized, also when it was normalized before. The `Workflow` boxes it lacks are added, and the boxes it has keep their ticks.

Changes [workflow F§5.1](workflow_spec_functional.md#51-normalization) (Normalizing, Leaving, Prefix removed by hand, A card removed from `HOLD` before it is normalized), the glossary entry "Normalized card" of [workflow F§3](workflow_spec_functional.md#3-glossary) and, for a renamed option, [strong-weak F§3](strong-weak_spec_functional.md#3-the-workflow-item). The technical side is in the [technical specification](renormalize_spec_technical.md).

## 1. Problem

kankan recognizes a normalized card by the `✅ ` at the start of its title. The mark stays on a card that the user moves from `Normalization` to a list of their own. When the card comes back, kankan takes it as already normalized:

- boxes missing from its `Workflow` checklist, for example options added by a newer version of kankan or harnesses added to the project since, are not added;
- if its `HOLD` label was removed in the meantime, kankan sends it on at once, before the user can review its options.

A card that comes back without `✅ ` is normalized again, but sometimes without the comment that tells the user to review the options and remove `HOLD`.

## 2. Entering `Normalization`

Each time a card enters `Normalization`, kankan normalizes it within one poll of the board, whatever its title, labels and checklists say. This applies when the user creates the card there, moves or restores it there from any list, or copies a normalized card, and when kankan puts it there (a merge request, or a question that became a task). kankan:

1. adds the `HOLD` label, unless the card has it;
2. adds the `Workflow` checklist, if it is missing;
3. adds the missing `Workflow` boxes, as [§3](#3-boxes-and-ticks) says;
4. prefixes the title with `✅ `, unless it has it, and writes the usual comment "kankan: this card is normalized. …", once for each stay in `Normalization`, also when the card has the comment of an earlier stay.

Everything else about normalizing stays as it is, including the card members and the wait for an agent that still holds the card.

A card is **normalized** once kankan has completed these steps in the card's current stay. The `✅ ` alone does not show it on a card that has just come back with the mark: the new comment does. A normalized card is sent on when the user removes `HOLD`. If `HOLD` is missing before the card is normalized, kankan adds it again, also when the title has `✅ `.

## 3. Boxes and ticks

The rule is the same for a first and for a later normalization:

- **A box already on the card is never changed**: not its tick, not its name, not its position. This holds whoever added or ticked it, and also when the project's workflow defaults have changed since.
- **A missing box is added** with the tick the workflow defaults give it at that moment ([ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)). As today, `skip analysis phase` and `skip review phase` are added ticked on a merge request, and the `do not use <harness> for <phase>` boxes are added unticked. A box the user deleted is a missing box and is added again.
- **A renamed option keeps the user's choice.** If the card has the box under its former name (`skip strong-weak collaboration in implementation`, now `skip partner in implementation`, or `skip all tests`, now `skip focused tests`), the box with the new name is added with the tick the former one has at that moment instead of the default. The former box stays on the card and has no effect as long as the new one is there.

## 4. During a stay

A normalized card that waits in `Normalization` is left alone, as today: kankan does not add boxes that become available later or that the user deletes, and does not change ticks. Removing the `✅ ` by hand makes kankan complete the card again without a second comment.

When kankan is updated to this version, the cards it normalized in their current stay are left alone. A card that had come back with `✅ ` and was skipped is normalized at the first poll.

## 5. Limits

- kankan notices that a card left `Normalization` when it reads the board. A card that the user moves out and back between two reads, or while kankan is stopped, counts as never having left: it gets no missing boxes and no new comment, and if `HOLD` was removed meanwhile, kankan sends it on at once. To have such a card normalized, remove the `✅ ` from its title before or while moving it back: it gets `HOLD` and the missing boxes, without a new comment. While the `Normalization` list is archived or deleted, kankan still notices the cards it sees in other lists.
- If kankan loses its memory of the current stays, it normalizes the cards in `Normalization` once more: they get `HOLD` and the missing boxes, and a new comment. Existing ticks are kept in this case too.

## 6. Acceptance tests

1. A normalized card is moved to a list of the user and keeps `✅ ` and `HOLD`. Two of its boxes are deleted, one of them ticked by the workflow defaults, and the tick of another is changed. Back in `Normalization`, the card gets the two missing boxes, with the ticks of the workflow defaults, and a new comment. Every other box keeps its tick, and the title has one `✅ `.
2. The same card comes back with `✅ ` but without `HOLD`: it gets `HOLD` and stays in `Normalization`. When the user then removes `HOLD`, it goes on as its boxes say.
3. The workflow defaults change between two stays: no box already on the card changes, ticked or not.
4. A card normalized earlier comes back from a phase list or from `Done`, or comes back from a list of the user with the `✅ ` removed: it is normalized and gets a new comment.
5. A card normalized under the earlier offering rule comes back with a harness exclusion missing: the missing boxes are added unticked, and the existing boxes keep their ticks ([disabled-harness-normalization F§2](disabled-harness-normalization_spec_functional.md#2-cards-normalized-under-an-earlier-version)).
6. A copy of a normalized card, with `✅ ` in its title, is normalized like any new card and keeps the ticks it already has.
7. A card has `skip strong-weak collaboration in implementation` ticked and lacks `skip partner in implementation`, whose default is unticked: the new box is added ticked. With the former box unticked and the default ticked, the new box is added unticked.
8. A normalized card waits in `Normalization` with a box deleted by the user: later polls change nothing and write no comment. Without `✅ ` it is completed, with no second comment.
9. kankan is interrupted while it normalizes a card that came back with `✅ `: at the next poll it finishes, adds nothing twice and writes one comment for the stay.

## 7. Out of scope

- Adding boxes to cards that are not in `Normalization`.
- Removing boxes, for example those of a harness no longer enabled or the former name of a renamed option.
- Setting the boxes of a card back to the workflow defaults.
