# Agent type labels for every phase — functional specification (not implemented)

Extends the labels of [workflow F§4.2](workflow_spec_functional.md#42-labels). Today only the implementer's agent type is shown on a card, by the `impl: <type>` label ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). This feature shows the agent type of the other phases in the same way. It also changes which labels are deleted by `kankan doctor` ([obsolete labels F§2](obsolete-labels_spec_functional.md#2-which-labels-are-deleted)) and by `kankan destroy` ([operations F§7](workflowops_spec_functional.md#7-kankan-destroy)).

## 1. The labels

| Phase | Label | Example |
|---|---|---|
| Analysis | `analysis: <type>` | `analysis: claude-opus56-high` |
| Implementation | `impl: <type>` (unchanged) | `impl: claude-opus56-low` |
| Review | `review: <type>` | `review: devin-swe21-medium` |
| Integration | `integ: <type>` | `integ: claude-sonnet56-low` |

The integration label is `integ:` and not `integration:`, because a label starting with `integration:` names the branch the card integrates into ([workflow F§9.8.1](workflow_spec_functional.md#981-the-label)): `integration: claude-sonnet56-low` would send the card to a branch called `claude-sonnet56-low`.

Every label has the colour of its harness, the same as the harness's `impl:` labels. kankan creates a label on the board the first time it needs it, and uses one that already exists with that name. `kankan doctor` deletes the labels no longer in use ([§4](#4-deletion-by-kankan-doctor)), and `kankan destroy` deletes them all ([§5](#5-deletion-by-kankan-destroy)).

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

A label is obsolete when **no unarchived card of an unarchived list** carries it. This applies to all these labels, `impl:` and `Resume` included, and replaces the present rule, by which a label carried only by archived cards stays:

- A card counts in any unarchived list, kankan's or the user's.
- An archived card does not count, and neither does any card of an archived list. When `doctor` deletes a label, these cards lose it, and do not get it back when they or their list are restored. For an `impl:` label the effect is that of the user removing it: if the restored card goes back to `Implementation`, any agent type allowed by its workflow can take it.
- The warning that unused labels cannot be determined, given today on a board with 1000 or more archived cards, no longer exists: `doctor` finds the obsolete labels on such a board too.

A label is recognized by its name as `impl:` labels are today: the phase's prefix followed by an agent type of a harness kankan knows, also when the model is no longer offered or the harness is not installed. Labels of the user such as `review: needs-more-work` and all `integration:<branch>` labels stay. What `doctor` shows for deleted labels, and with `--no-fix` and `--offline`, does not change ([obsolete labels F§3](obsolete-labels_spec_functional.md#3-what-the-user-sees)).

## 5. Deletion by `kankan destroy`

`kankan destroy` deletes from the board **all** the agent type labels: `analysis:`, `impl:`, `review:` and `integ:`, and the implementer labels without prefix set by an earlier version. Today it keeps the implementer labels. They are recognized by name as in [§4](#4-deletion-by-kankan-doctor), so labels of the user such as `review: needs-more-work` stay.

- They are deleted also when a card outside kankan's lists carries them, for example a finished card the user moved to a list of their own: the card stays and loses the label. This differs from `Resume` labels, which `destroy` still keeps when such a card carries them.
- The inventory `destroy` shows before asking for confirmation names the labels it will delete, and its final report names those it deleted.
- An agent type label that appears after the inventory was shown stops the run with nothing changed, as a new `Resume` label does.
- The other labels are kept as today: `HOLD`, `question`, `Answer needed`, `Error`, `Review overflow` and `integration:<branch>`.

## 6. Out of scope

- Labels for teammates of a team review and for partners.
- Labels for work done before the update: a card gets a label when kankan next gives it to an agent.
- An option to turn the labels off.
- Deleting obsolete labels while kankan runs, without `kankan doctor`.

## 7. Acceptance checks

1. A task card goes through the four phases. In `Done` it has one `analysis:`, one `impl:`, one `review:` and one `integ:` label, each with the type of the agent that worked in that phase and the colour of its harness.
2. A card reviewed by one type comes back to `Review` and is taken by another type. It has only the second type's `review:` label, and its `analysis:` and `impl:` labels are unchanged. Taken again by the same type, its labels do not change.
3. A card with the user's label `review: needs-more-work` is reviewed. The user's label stays beside `review: <type>`.
4. An `integ: <type>` label does not change the branch the card integrates into, and the card is integrated normally.
5. A card the user labelled `question` is answered by an agent and gets no agent type label.
6. The user removes the `analysis:` label from a card. It does not come back while the card goes through the later phases, and nothing else changes.
7. A card whose `impl:` label names a type that is no longer available reaches `Review` with an `analysis:` label. kankan still prefers a reviewer of another harness than the implementer's.
8. Trello refuses the label when an agent starts. The agent works normally and the label appears later, while the agent still holds the card.
9. `analysis:`, `impl:`, `review:` and `integ:` labels of an agent type are on no card: `kankan doctor` deletes them and names them. With `--no-fix` it only names them. On no card, `review: needs-more-work` and `integration:cms-rework` stay.
10. An `impl:` label is carried only by an archived card and a `review:` label only by an unarchived card of an archived list: `kankan doctor` deletes both. The same labels on an unarchived card of an unarchived list, kankan's or the user's, stay.
11. On a board with 1000 archived cards, `kankan doctor` deletes the obsolete labels and gives no warning about them.
12. The board has `analysis:`, `impl:`, `review:` and `integ:` labels, some on cards of kankan's lists, one on a card in a list of the user and one on no card. `kankan destroy` names them in its inventory, deletes them all and names them in its report. The user's card stays without the label. `review: needs-more-work`, `Review overflow` and `integration:cms-rework` stay, and so does a `Resume` label carried by a card in a list of the user.

## 8. Decisions

| Decision | Asked by |
|---|---|
| `kankan doctor` deletes a label that no unarchived card carries, and the cards of an archived list are considered archived | user, 2026-12-23 (comments) |
| `kankan destroy` keeps no agent type label, `impl:` included | user, 2026-12-23 (comment) |
| `destroy` deletes them also from cards outside kankan's lists, and deletes the implementer labels without prefix too | analyst, 2026-12-23, from "must not keep any" |
| That rule also applies to `impl:` and `Resume` labels, replacing "archived cards count" of [obsolete labels F§8](obsolete-labels_spec_functional.md#8-decisions), so that all labels follow one rule | analyst, 2026-12-23 |
| The integration label is `integ:`, since `integration:` names a branch | user, 2026-12-23 (comment) |
| One label per phase, the last agent type's | analyst, 2026-12-23 |
