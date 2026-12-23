# Agent type labels for every phase — functional specification (not implemented)

Extends the labels of [workflow F§4.2](workflow_spec_functional.md#42-labels). Today only the implementer's agent type is shown on a card, by the `impl: <type>` label ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). This feature shows the agent type of the other phases in the same way. It also changes which labels `kankan doctor` deletes ([obsolete labels F§2](obsolete-labels_spec_functional.md#2-which-labels-are-deleted)).

## 1. The labels

| Phase | Label | Example |
|---|---|---|
| Analysis | `analysis: <type>` | `analysis: claude-opus56-high` |
| Implementation | `impl: <type>` (unchanged) | `impl: claude-opus56-low` |
| Review | `review: <type>` | `review: devin-swe21-medium` |
| Integration | `integ: <type>` | `integ: claude-sonnet56-low` |

The integration label is `integ:` and not `integration:`, because a label starting with `integration:` names the branch the card integrates into ([workflow F§9.8.1](workflow_spec_functional.md#981-the-label)): `integration: claude-sonnet56-low` would send the card to a branch called `claude-sonnet56-low`.

Every label has the colour of its harness, the same as the harness's `impl:` labels. kankan creates a label on the board the first time it needs it, and uses one that already exists with that name. `kankan doctor` deletes the labels no longer in use ([§4](#4-deletion-by-kankan-doctor)).

## 2. When a label is added

- When kankan gives a card to an agent in Analysis, Review or Integration, it adds the label of that phase with the agent's type. This includes a card given again after `HOLD` or a reassignment, but not an agent that restarts while it holds the card.
- A card has **one** label per phase, that of the last agent type that started the phase. When a different type starts the same phase again (a second review, a new integration attempt, a reassignment), its label replaces the previous one. The labels of the other phases stay.
- Merge-request cards get these labels like task cards.
- A question card gets none, as it gets no `impl:` label. A card that the analyst finds to be a question keeps the `analysis:` label it got when the analyst started.
- The labels stay when the card changes list and when it reaches `Done`.
- If Trello does not accept the change, the agent works all the same and kankan tries again while the agent holds the card.

## 3. Only informative

The `analysis:`, `review:` and `integ:` labels never influence kankan: not which agent takes a card, not the choice of a reviewer, not the branch, not whether a card can start. The user may remove, rename or add them freely. A removed label comes back only when kankan next gives the card to an agent in that phase.

When it replaces a label, kankan removes only labels made of the phase's prefix and an agent type of a harness it knows, installed or not. A label of the user such as `review: needs-more-work` stays.

The `impl:` label keeps its present meaning and rules, including that fixes go back to the same type.

## 4. Deletion by `kankan doctor`

`kankan doctor` deletes from the board the `analysis:`, `review:` and `integ:` labels that are obsolete, together with the `impl:` and `Resume` labels it already deletes.

A label is obsolete when **no unarchived card** carries it. This applies to all these labels, `impl:` and `Resume` included, and replaces the present rule, by which a label carried only by archived cards stays:

- An unarchived card counts in any list, kankan's or the user's, also when the list itself is archived.
- An archived card does not count. When `doctor` deletes a label, the archived cards that carry it lose it, and do not get it back when they are restored. For an `impl:` label the effect is that of the user removing it: if the restored card goes back to `Implementation`, any agent type allowed by its workflow can take it.
- The warning that unused labels cannot be determined, given today on a board with 1000 or more archived cards, no longer exists: `doctor` finds the obsolete labels on such a board too.

A label is recognized by its name as `impl:` labels are today: the phase's prefix followed by an agent type of a harness kankan knows, also when the model is no longer offered or the harness is not installed. Labels of the user such as `review: needs-more-work` and all `integration:<branch>` labels stay. What `doctor` shows for deleted labels, and with `--no-fix` and `--offline`, does not change ([obsolete labels F§3](obsolete-labels_spec_functional.md#3-what-the-user-sees)).

`kankan destroy` keeps the new labels on the board, as it keeps the `impl:` labels.

## 5. Out of scope

- Labels for teammates of a team review and for partners.
- Labels for work done before the update: a card gets a label when kankan next gives it to an agent.
- An option to turn the labels off.
- Deleting obsolete labels while kankan runs, without `kankan doctor`.

## 6. Acceptance checks

1. A task card goes through the four phases. In `Done` it has one `analysis:`, one `impl:`, one `review:` and one `integ:` label, each with the type of the agent that worked in that phase and the colour of its harness.
2. A card reviewed by one type comes back to `Review` and is taken by another type. It has only the second type's `review:` label, and its `analysis:` and `impl:` labels are unchanged. Taken again by the same type, its labels do not change.
3. A card with the user's label `review: needs-more-work` is reviewed. The user's label stays beside `review: <type>`.
4. An `integ: <type>` label does not change the branch the card integrates into, and the card is integrated normally.
5. A card the user labelled `question` is answered by an agent and gets no agent type label.
6. The user removes the `analysis:` label from a card. It does not come back while the card goes through the later phases, and nothing else changes.
7. A card whose `impl:` label names a type that is no longer available reaches `Review` with an `analysis:` label. kankan still prefers a reviewer of another harness than the implementer's.
8. Trello refuses the label when an agent starts. The agent works normally and the label appears later, while the agent still holds the card.
9. `analysis:`, `impl:`, `review:` and `integ:` labels of an agent type are on no card: `kankan doctor` deletes them and names them. With `--no-fix` it only names them. On no card, `review: needs-more-work` and `integration:cms-rework` stay.
10. An `impl:` label and a `review:` label are carried only by archived cards: `kankan doctor` deletes both. The same labels on an unarchived card, in a list of kankan, in a list of the user or in an archived list, stay.
11. On a board with 1000 archived cards, `kankan doctor` deletes the obsolete labels and gives no warning about them.

## 7. Decisions

| Decision | Asked by |
|---|---|
| `kankan doctor` deletes a label that no unarchived card carries | user, 2026-12-23 (comment) |
| That rule also applies to `impl:` and `Resume` labels, replacing "archived cards count" of [obsolete labels F§8](obsolete-labels_spec_functional.md#8-decisions), so that all labels follow one rule | analyst, 2026-12-23 |
| The integration label is `integ:`, since `integration:` names a branch | analyst, 2026-12-23 |
| One label per phase, the last agent type's | analyst, 2026-12-23 |
