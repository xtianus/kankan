# Deletion of obsolete labels by `kankan doctor` — functional specification

`kankan doctor` deletes from the board the labels kankan created on demand that no unarchived card carries any more. It changes [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and [workflow F§4.2](workflow_spec_functional.md#42-labels).

## 1. Problem

kankan creates an agent type label, such as `impl: claude-opus56-low`, for every agent type that works on a card. As models and efforts change, the board's label list fills with names that no card uses.

## 2. Which labels are deleted

A label is **obsolete** when it is a dynamic label of kankan and no unarchived card of an unarchived list carries it ([phase labels F§4](phase-labels_spec_functional.md#4-deletion-by-kankan-doctor)).

**Dynamic labels** are those whose name kankan composes when it needs them:

| Label | Example |
|---|---|
| agent type label of a phase ([phase labels F§1](phase-labels_spec_functional.md#1-the-labels)) | `impl: claude-opus56-low`, `review: devin-swe21-medium` |
| Claude or Codex implementer label set by an earlier version, without the prefix | `claude-opus55-medium` |
| `Resume` label | `Resume 2026-12-22 18:30` |

- Every label named `analysis:`, `impl:`, `review:` or `integ:` followed by `<harness>-<model>-<effort>`, with a harness kankan knows, is taken as an agent type label, also when kankan no longer offers that model or effort, or the harness is not installed: these are the labels most likely to be obsolete. The user removes by hand the labels of a harness that has been removed from kankan's configuration.
- A label that only resembles one of these names is the user's and stays, for example `impl: backend`, `Resume hiring` or `claude-code-review`. So is a label such as `devin-swe21-high`: kankan never set a Devin label without the prefix.
- The colour of the label does not matter.

**Cards that count.** Every unarchived card of an unarchived list counts, kankan's or the user's. Archived cards and the cards of archived lists do not count: when `doctor` deletes a label, they lose it and do not get it back when restored.

**Labels never deleted**, even when no card that counts carries them:
- `HOLD`, `question`, `Answer needed`, `Error` and `Review overflow`: their names are fixed;
- `integration:<branch>` labels: the user creates them too, possibly before the first card that needs them, and kankan cannot tell who created one;
- every other label of the user.

Deleting an obsolete label loses nothing: kankan creates it again when a card needs it.

## 3. What the user sees

`doctor` reports one finding, `obsolete-labels`, as the last of the board findings:

| Case | Finding |
|---|---|
| no obsolete label | `ok`, `none` |
| `doctor` may repair | the labels are deleted without a question: `fixed`, `deleted: ` and their names |
| `doctor` only reports (`--no-fix`) | nothing is deleted: `warn`, `on no unarchived card: ` and their names, with the suggestion to run `kankan doctor` without `--no-fix` |

- None of these cases makes `doctor` fail. The number of archived cards on the board does not matter.
- With `--offline` the board is skipped, so there is no such finding.
- When the board stops answering midway, the labels already deleted are reported, then the usual `board` finding.
- `doctor` may run while kankan and its agents work.

## 4. Limitation

If kankan or the user puts an unused label on a card in the moment `doctor` deletes it, the card loses that label. For an implementer label the effect is that of the user removing it ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)): later fixes may go to another agent type.

## 5. Changes to the current specification

- [Workflow F§4.2](workflow_spec_functional.md#42-labels): `kankan doctor` deletes agent type and `Resume` labels that no unarchived card of an unarchived list carries.
- [Operations F§4](workflowops_spec_functional.md#4-kankan-doctor), **Online**: gains the obsolete labels.

The deletion of unused or expired `Resume` labels while kankan runs and by `kankan reconcile --fix` does not change. `kankan destroy` deletes every agent type label ([phase labels F§5](phase-labels_spec_functional.md#5-deletion-by-kankan-destroy)).

## 6. Acceptance tests

1. The board has `impl: claude-opus56-low`, `claude-opus55-medium` and a `Resume` label, all on no card: `kankan doctor` deletes the three and its `obsolete-labels` finding is `fixed` and names them. A second run reports `ok`.
2. Implementer labels of a model kankan no longer offers and of a harness that is not installed, on no card, are deleted.
3. Dynamic labels carried by an unarchived card of an unarchived list, kankan's or the user's, stay. Those carried only by an archived card or by a card of an archived list are deleted.
4. On no card, `HOLD`, `question`, `Answer needed`, `Error`, `Review overflow`, `integration:cms-rework`, `impl: backend`, `Resume hiring`, `claude-code-review`, `devin-swe21-high` and a label without a name all stay. So does the `question` label renamed by the user to `impl: claude-opus56-low`.
5. With `--no-fix`, the obsolete labels are named in a `warn` finding with its suggestion, and none is deleted. With `--offline` there is no `obsolete-labels` finding.
6. With 1000 archived cards, `doctor` deletes the obsolete labels and gives no warning about them.
7. The board stops answering after the first of two deletions: the finding names the label deleted, and the `board` finding follows.

## 7. Out of scope

- Deleting these labels automatically while kankan runs, or with `kankan reconcile --fix`.
- Deleting `integration:` labels.
- Removing labels from cards, and renaming or merging labels.

## 8. Decisions

| Decision | Asked by |
|---|---|
| `doctor` deletes the dynamic labels created by kankan that are on no card; `question` and `HOLD` are not dynamic | user, 2026-12-22 (card description) |
| Archived cards and the cards of archived lists do not count ([phase labels F§8](phase-labels_spec_functional.md#8-decisions)) | user, 2026-12-23 |
| `integration:` labels stay: kankan cannot tell its own from the user's | analyst, 2026-12-22 |
| `Review overflow` stays: its name is fixed | analyst, 2026-12-22 |
| No question before deleting: the label is created again when needed | analyst, 2026-12-22 |
