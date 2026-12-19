# Skip affected files check — functional specification (not implemented)

This feature extends [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards) and [overlap-wait F§2](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card).

## 1. Workflow option

The `Workflow` checklist offers `skip affected files check` for task cards entering or returning to `Implementation`. Its standard default is unticked. The usual workflow defaults apply, including on cards missing the item or checklist. The user can add the item by hand on a card that already passed normalization or on a board that skips normalization.

When the option is ticked, an earlier card's affected files cannot hold this card back from assignment. The card still follows its other eligibility and assignment rules, including `HOLD`, dependencies, agent capacity and queue order. Its plan still lists the files it expects to change. Once the card has started, those files still count when checking whether another card needs to wait. Review, verification and integration use their usual rules.

## 2. Changing the option while queued

kankan rechecks the option during regular board polling ([operations F§6](workflowops_spec_functional.md#6-board-reader)). If the user ticks it on a card already waiting for an overlap, the next successful regular dispatch poll that sees the tick considers the card for assignment under the other dispatch rules. The user can leave the card in place while waiting for the poll. If the user unticks the item while the card is queued, its current overlaps can hold it back again. Changing the item on an assigned card leaves its assignment in place.

While the override applies, status stops reporting an overlap as the reason this card is waiting. The overlap-wait comment tells users they can tick `skip affected files check` to remove that reason. The normal assignment comment shows when an implementer takes the card.

## 3. Acceptance scenarios

1. An earlier card is active. A later card lists the same affected file on the same integration branch, is otherwise eligible and has an implementer available. With the new item unticked, the later card waits and shows the earlier card as its blocker. Tick the item in place. The next successful regular dispatch poll that sees the tick can assign it while the earlier card is still active.
2. With the item ticked, a card that also has an unresolved dependency stays queued for that dependency. If the user unticks the item before assignment and the overlap remains when the dependency is resolved, the card waits for the overlap again.
3. After a card uses the option to start, another task on the same integration branch with the option unticked and an overlapping plan still waits for an earlier overlapping card. If the only overlapping earlier card is the card that used the option, status names it.
4. An existing overlapping task without the item uses the workflow default. Add the named item to its `Workflow` checklist and tick it. kankan applies the override on its regular poll.
