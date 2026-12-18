# Three review loops — functional specification

## 1. Review routing

The first three reports of a review cycle each send the card to the top of `Implementation` for fixes. Each report is attached to the card, and the implementer posts the usual review outcome after judging it.

The fourth report of the cycle is attached and sends the card to the bottom of `Integration`. kankan posts “kankan: the review cycle reached its maximum of 4 reports; the card goes to integration without further fixes.” kankan also adds the red `Review overflow` label to the card, so that the board shows that the last report was not applied; kankan never removes it, and the user removes it once they have dealt with that report. The fourth report has no implementer outcome comment.

A review that finds no problems sends the card directly to `Integration` at any point in the cycle and adds no `Review overflow` label. The limit applies to reports within the current cycle. When a board member moves a card out of `Blocked`, the count for the cycle starts again and the attachment numbers continue from the previous reports.

## 2. Scope

This change applies to the card's `Review` phase. Team review and the integration test-failure limit are out of scope.

This revises [workflow F§5](workflow_spec_functional.md#5-phases), [workflow F§6.6](workflow_spec_functional.md#66-review), [workflow F§15](workflow_spec_functional.md#15-acceptance-tests), [skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes), [skills F§5](workflowskills_spec_functional.md#5-what-agents-do) and [operations F§8](workflowops_spec_functional.md#8-errors-and-recovery).

## 3. Acceptance tests

1. On a card in its first cycle, submit three successive reviews with findings. Check that `review_1.md`, `review_2.md` and `review_3.md` each send the card to the top of `Implementation` and have an outcome comment after the implementer judges them.
2. Submit a fourth review with findings. Check that `review_4.md` is attached, the card goes to the bottom of `Integration`, the limit comment appears once, the card has the red `Review overflow` label (created when the board has none, adopted when it has one), and the fourth report has no outcome comment.
3. After three reports on another card, complete a review that finds no problems. Check that the card goes to `Integration` with no fourth attachment and no limit comment. The card has no `Review overflow` label.
4. Move a card with existing reports out of `Blocked` and resume review. Check that attachment numbering continues and that the fourth report of the new cycle is the one that sends the card to `Integration`.
