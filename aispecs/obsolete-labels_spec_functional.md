# Deletion of obsolete labels by `kankan doctor` — functional specification

`kankan doctor` deletes from the board the labels kankan created on demand that no card carries any more. It changes [operations F§4](workflowops_spec_functional.md#4-kankan-doctor) and [workflow F§4.2](workflow_spec_functional.md#42-labels).

## 1. Problem

kankan creates an implementer label, such as `impl: claude-opus56-low`, for every agent type that implements a card, and never deletes it. As models and efforts change, the board's label list fills with names that no card uses.

## 2. Which labels are deleted

A label is **obsolete** when it is a dynamic label of kankan and no card carries it.

**Dynamic labels** are those whose name kankan composes when it needs them:

| Label | Example |
|---|---|
| implementer label | `impl: claude-opus56-low` |
| Claude or Codex implementer label set by an earlier version, without the prefix | `claude-opus55-medium` |
| `Resume` label | `Resume 2026-12-22 18:30` |

- Every label named `impl: <harness>-<model>-<effort>` with a harness kankan knows is taken as an implementer label, also when kankan no longer offers that model or effort, or the harness is not installed: these are the labels most likely to be obsolete. The user removes by hand the labels of a harness that has been removed from kankan's configuration.
- A label that only resembles one of these names is the user's and stays, for example `impl: backend`, `Resume hiring` or `claude-code-review`. So is a label such as `devin-swe21-high`: kankan never set a Devin label without the prefix.
- The colour of the label does not matter.

**Cards that count.** Every card of the board counts, in any list, kankan's or the user's, archived cards and cards of archived lists included. An implementer label carried only by archived cards therefore stays until those cards are deleted.

**Labels never deleted**, even when no card carries them:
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
| `doctor` only reports (`--no-fix`) | nothing is deleted: `warn`, `on no card: ` and their names, with the suggestion to run `kankan doctor` without `--no-fix` |
| the board has 1000 or more archived cards, so kankan cannot see them all | nothing is deleted: `warn`, saying that the unused labels cannot be determined, with the suggestion to delete archived cards that are no longer needed |

- The last case arises only when at least one dynamic label is on no open card; otherwise the finding is `ok`. It replaces the two cases above it, with and without `--no-fix`.
- None of these cases makes `doctor` fail.
- With `--offline` the board is skipped, so there is no such finding.
- When the board stops answering midway, the labels already deleted are reported, then the usual `board` finding.
- `doctor` may run while kankan and its agents work.

## 4. Limitation

If kankan or the user puts an unused label on a card in the moment `doctor` deletes it, the card loses that label. For an implementer label the effect is that of the user removing it ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)): later fixes may go to another agent type.

## 5. Changes to the current specification

- [Workflow F§4.2](workflow_spec_functional.md#42-labels): `kankan doctor` deletes implementer and `Resume` labels that no card carries, archived cards included.
- [Operations F§4](workflowops_spec_functional.md#4-kankan-doctor), **Online**: gains the obsolete labels.

The deletion of unused or expired `Resume` labels while kankan runs and by `kankan reconcile --fix`, and what `kankan destroy` keeps, do not change.

## 6. Acceptance tests

1. The board has `impl: claude-opus56-low`, `claude-opus55-medium` and a `Resume` label, all on no card: `kankan doctor` deletes the three and its `obsolete-labels` finding is `fixed` and names them. A second run reports `ok`.
2. Implementer labels of a model kankan no longer offers and of a harness that is not installed, on no card, are deleted.
3. Dynamic labels carried by a card in a kankan list, by a card in a list of the user, by a card in an archived list and by an archived card all stay.
4. On no card, `HOLD`, `question`, `Answer needed`, `Error`, `Review overflow`, `integration:cms-rework`, `impl: backend`, `Resume hiring`, `claude-code-review`, `devin-swe21-high` and a label without a name all stay. So does the `question` label renamed by the user to `impl: claude-opus56-low`.
5. With `--no-fix`, the obsolete labels are named in a `warn` finding with its suggestion, and none is deleted. With `--offline` there is no `obsolete-labels` finding.
6. With 1000 archived cards and an implementer label on no open card, nothing is deleted and the finding is a `warn` with its suggestion; `doctor` does not fail because of it. The same holds with `--no-fix`.
7. The board stops answering after the first of two deletions: the finding names the label deleted, and the `board` finding follows.

## 7. Out of scope

- Deleting these labels automatically while kankan runs, or with `kankan reconcile --fix`.
- Deleting `integration:` labels.
- Removing labels from cards, and renaming or merging labels.

## 8. Decisions

| Decision | Asked by |
|---|---|
| `doctor` deletes the dynamic labels created by kankan that are on no card; `question` and `HOLD` are not dynamic | user, 2026-12-22 (card description) |
| Archived cards count: the card says "any card", and an archived card can be restored | analyst, 2026-12-22 |
| `integration:` labels stay: kankan cannot tell its own from the user's | analyst, 2026-12-22 |
| `Review overflow` stays: its name is fixed | analyst, 2026-12-22 |
| No question before deleting: the label is created again when needed | analyst, 2026-12-22 |
