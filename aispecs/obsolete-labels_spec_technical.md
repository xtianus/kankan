# Deletion of obsolete labels by `kankan doctor` — technical specification

Implements the [functional specification](obsolete-labels_spec_functional.md) (cited `F§`). It changes [operations T§4](workflowops_spec_technical.md#4-kankan-doctor) and [workflow T§4.2](workflow_spec_technical.md#42-labels).

## 1. Recognizing a dynamic label

**Implements F§2 (dynamic labels).** `labels.py` gains `is_dynamic(name: str, harnesses: Collection[str]) -> bool`, a pure function of the name. It is true for:
- a `Resume` label: `resume_time(name)` is not `None`;
- `impl: <type>`: the name starts with `IMPL_LABEL_PREFIX` and the rest, unstripped, fully matches `model_catalog.TYPE_PATTERN` with its harness in `harnesses`;
- a bare `<type>`: the whole name fully matches `TYPE_PATTERN`, its harness is in `harnesses` and in `labels.BARE_TYPE_HARNESSES` (`claude`, `codex`), its model fully matches `MODEL_PARTS` with a non-empty version, and its effort is in `labels.BARE_TYPE_EFFORTS` (`ultra`, `max`, `xhigh`, `high`, `medium`, `low`). The stricter test keeps user labels such as `claude-code-review`. Bare labels were set only up to version 0.2.72: the two constants hold the harnesses and efforts it shipped, which exclude Devin and its `minimal` and `none` efforts. A bare label of a harness or effort the user had added to the configuration stays, since kankan cannot tell it from the user's.

`harnesses` is `adapters.adapter_types(project.main_checkout, installed_only=False)`, so an optional harness that is not installed counts. `model_catalog.parse_type`, which binds a card to a type, is not used: it refuses models and efforts the catalog has withdrawn and reads the catalogs.

## 2. Finding the obsolete labels

**Implements F§2 (cards that count), F§4.** `labels.obsolete_labels(project) -> list[Label]`, sorted by name:
1. `project.board.snapshot(LIVE)`: the dynamic labels on none of its cards are the candidates, except the labels of `config.json` (`cfg.labels`), excluded by ID in case the user renamed one to a dynamic name. Without candidates it returns an empty list and reads nothing more. The snapshot holds every open card, those of archived lists included (observed 2026-12-15, [live-list-purge T](live-list-purge_spec_technical.md)).
2. `project.board.closed_cards()` (C10): candidates on an archived card are dropped. A full page raises `NEEDS_ACTION`, see [§3](#3-the-doctor-check).
3. `project.board.snapshot(LIVE)` again: candidates that are gone, that the user renamed to a name that is not dynamic, or that an open card carries now are dropped.

The two snapshots around the archived-cards read cover a card archived or restored between the reads.

**Concurrency.** The deletions follow the last read at once. Activation adds the implementer label outside the project lock ([workflow T§3.4](workflow_spec_technical.md#34-locks)), so no lock closes the window between the read and the deletion:
- a label deleted before activation adds it to the card makes `add_label` fail; the `label` after-lock step stays pending and its retry creates the label again;
- a `Resume` label deleted before the launcher adds it to the card makes `launcher.refresh_resume_label` fail before it records the window, so its next refresh creates the label again. The dispatcher's `Resume` collection already has the same race;
- `kankan make-task` logs a failed implementer label without retrying: the card stays without it, as if the user had removed it;
- a label added in the window is lost from the card, as F§4 accepts.

## 3. The doctor check

**Implements F§3.** `doctor._obsolete_labels(project, fix, found)` runs last in `online_checks`, after the reconcile finding, so that a failure in it hides no other finding. All its findings are named `obsolete-labels`:
- the list is empty: `OK`;
- `fix` is false: `WARN` with the names and `DOCTOR_RUN_FIX`;
- `fix` is true: under the project lock, `trello.delete_label` for each label (404 counts as deleted) and `project.log("obsolete_label_deleted", label=<name>)`. The `FIXED` finding is reported in a `finally` when at least one label was deleted; the error then propagates and `project_checks` adds the `board` finding.

`TrelloClient.closed_cards` raises `NEEDS_ACTION` with a text written for `destroy`. Its error gains the data `{"reason": TOO_MANY_ARCHIVED}`, a new constant beside `BOARD_TOO_MANY_LISTS`, with the text unchanged. The check turns exactly this reason into a `WARN` with its own text and suggestion; every other error propagates.

New texts in `messages.py`: `DOCTOR_OBSOLETE_LABELS_NONE`, `DOCTOR_OBSOLETE_LABELS_FOUND`, `DOCTOR_OBSOLETE_LABELS_DELETED`, `DOCTOR_OBSOLETE_LABELS_UNKNOWN` and `DOCTOR_OBSOLETE_LABELS_UNKNOWN_STEP`. Names are shown in backticks, separated by commas.

`labels.gc_resume_labels`, used by the dispatcher and `reconcile --fix`, is unchanged.

## 4. Board requirements

No new endpoint. [`kanban_requirements.md`](kanban_requirements.md) changes in the implementing commit:
- **T2:** also used by `kankan doctor` for the obsolete implementer and `Resume` labels;
- **C10:** also used by `kankan doctor` to find the labels that archived cards carry; a full page makes it delete none.

## 5. Test strategy

- `tests/test_labels.py`: a table of names for `is_dynamic` (F§6 tests 2 and 4); `obsolete_labels` with labels on the four kinds of card of F§6 test 3; no archived-cards read without candidates; a card labelled and archived just before the archived-cards read, and one restored just before it, keeps its label, and so does an open card that receives the label during that read; a candidate renamed by the user during that read stays; a label of `cfg.labels` renamed to a dynamic name stays.
- `tests/test_doctor.py`, with `doctor.run` on the fake board: F§6 tests 1, 5, 6 and 7. Test 6 lowers the `limit` of `closed_cards` as `tests/test_destroy_board.py` does; test 7 makes the second `delete_label` fail by patching `TrelloClient`, as `tests/test_destroy_run.py` does. The fake board needs no change.
- `tests/test_destroy_trello.py`: the full page error carries the reason.

The seven acceptance tests are registered in `tests/test_acceptance_index.py` under `obsolete-labels`. No live test: the endpoints are already covered by `tests/live/`.

## 6. Changes to the current specification

- [Workflow T§4.2](workflow_spec_technical.md#42-labels): implementer labels are deleted only by `kankan doctor`, when no card carries them.
- [Operations T§4](workflowops_spec_technical.md#4-kankan-doctor), **Online**: gains the obsolete labels, checked last.
