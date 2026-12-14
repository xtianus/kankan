# Position of the `User Commands` checklist (not implemented) — functional specification

kankan places the `User Commands` checklist directly above the `Workflow` checklist of a card, although it adds `User Commands` later. It changes where kankan adds `User Commands` ([workflow F§4.3](v0.2/workflow_spec_functional.md#43-card-checklists)).

## 1. Problem

kankan adds `Workflow` when it normalizes a card ([workflow F§5.1](v0.2/workflow_spec_functional.md#51-normalization)) and `User Commands` later, when a phase first needs one of its items: an approval request in analysis, `Revised plan accepted` in implementation, `Question done` on a question card. Each new checklist goes to the bottom of the card, so `User Commands` ends up below the long `Workflow` checklist. The items the user is asked to tick are the ones they look for, and they sit at the end of the card, below options that were set at normalization and rarely change.

## 2. Where kankan adds `User Commands`

When kankan adds the `User Commands` checklist to a card:

- If the card has a `Workflow` checklist, `User Commands` goes directly above it: between `Workflow` and the checklist just above `Workflow`, if there is one. The user's own checklists keep their places: those above `Workflow` stay above both, those below stay below.
- If the card has several `Workflow` checklists, `User Commands` goes directly above the uppermost one.
- If the card has no `Workflow` checklist, `User Commands` goes at the bottom of the card, as today.

The position matters only when kankan adds the checklist. kankan never moves a checklist afterwards:

- A card that already has `User Commands` keeps it where it is, also below `Workflow` (cards from before this change, or cards where the user moved it). kankan adds new items to it where it stands.
- A `Workflow` checklist the user adds by hand after `User Commands` stays where Trello puts it.
- The user may move either checklist on the board; kankan reads the items by checklist name, wherever the checklists are.

The items in `User Commands`, their order, their ticks and what they mean do not change.

## 3. Acceptance tests

1. A normalized card enters analysis and its functional specification waits for approval: the card shows `User Commands`, with `Functional spec accepted`, directly above `Workflow`.
2. A card with a checklist of the user's own above `Workflow` and another below it: `User Commands` is added between the user's upper checklist and `Workflow`, and the user's lower checklist stays below `Workflow`.
3. A card without `Workflow` (created in `Analysis`, not normalized) that needs an approval: `User Commands` is added at the bottom of the card.
4. A card that already has `User Commands` below `Workflow`: a new approval item is added to that checklist, and neither checklist moves.
5. A question card routed from `Normalization` with `skip analysis phase` gets `Question done` in a `User Commands` checklist directly above `Workflow`.

## 4. Out of scope

- Moving existing `User Commands` checklists, on any card.
- The position of the `Workflow` checklist and of the `kankan` checklist of control cards.
- The order of the items inside any checklist.
