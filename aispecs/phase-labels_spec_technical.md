# Agent type labels for every phase — technical specification (not implemented)

Implements the [functional specification](phase-labels_spec_functional.md) (cited `F§`). Changes [workflow T§4.2](workflow_spec_technical.md#42-labels) and [T§8.1](workflow_spec_technical.md#81-the-implementer-label), [agents T§6.4](workflowagents_spec_technical.md#64-assignment), [devin-harness T§7](devin-harness_spec_technical.md) (review preference), [obsolete labels T§1–§3](obsolete-labels_spec_technical.md) and [operations T§7](workflowops_spec_technical.md#7-kankan-destroy).

## 1. Names and recognition

**Implements F§1, F§3, F§4 (recognition).** In `labels.py`:
- `AGENT_LABEL_PREFIXES` maps each phase key to its prefix: `analysis: `, `impl: ` (`IMPL_LABEL_PREFIX`), `review: ` and `integ: `. `agent_label_name(phase, agent_type)` composes a name.
- `is_agent_label(name, harnesses, phase=None)` takes over the part of `is_dynamic` that recognizes agent types: a prefix followed by a full match of `model_catalog.TYPE_PATTERN` whose harness is in `harnesses`, or a bare type under the present stricter test (`BARE_TYPE_HARNESSES`, `BARE_TYPE_EFFORTS`). With `phase`, only that phase's prefix counts, and a bare type only for `impl`, since earlier versions set it as the implementer label.
- `is_dynamic(name, harnesses)` becomes `resume_time(name) is not None or is_agent_label(name, harnesses)`.

Callers pass `adapters.adapter_types(main_checkout, installed_only=False)`, so an optional harness that is not installed counts.

`integ: ` does not collide with `ibranches.is_integration_label`, which needs the literal `integration:`. The new names are not implementer labels either: `implementer_label_type` returns them whole, and `parse_type` and the harness checks of `dispatcher.context`, `agentcmds._implementer_type` and `limit_reassign._type_label` refuse them. Those three stay unchanged. The one reader that does not validate is [§3](#3-the-reviewer-preference).

## 2. Adding and replacing a label

**Implements F§2.** The existing `label` after-lock step does it:
- `activation.activate` lists `label` when the activation sets `implementer_type` (unchanged) or when the phase is not `impl` and the record's kind is not `question`. So merge requests, which enter the workflow in Implementation, get the label in Review and Integration only.
- `activation.finish` chooses by the task's `phase`: `implementer_label` in `impl`, the new `phase_label(project, card_id, phase, holder_type)` otherwise. A `label` step pending when kankan is updated belongs to an implementation task and keeps its meaning.
- Failures and restarts keep the present rules ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)): the step stays in `after_lock`, `board_check` retries it, and a restart without that list never adds a label.

`phase_label` works from one `snapshot(LIVE)`, which holds the card and the board's labels. The card missing from it ends the step.
1. The card's labels that `is_agent_label` recognizes for the phase are the current ones.
2. Without one named exactly like the wanted label, it finds or creates that label and adds it to the card.
3. It then removes the other current ones.

Adding first means that a failure in between leaves two labels, never none, and the retry finishes the replacement. The same type again writes nothing. Finding, creating and colouring the label is extracted from `implementer_label` and shared by both.

No state is recorded: the labels on the card are the only state, and nothing reads them back.

## 3. The reviewer preference

**Implements F§3 and F§7 check 7.** When the implementer label's type is no longer offered, `dispatcher.choose_type` takes the harness from the text of the card's first label, whatever that label is. An `analysis:` label usually comes first, and would hide the implementer's harness. The fallback instead takes the harness of the first label for which `is_agent_label(name, harnesses, "impl")` holds, with the harnesses of the phase's configured types: only a candidate's harness matters to the comparison. Phase labels and labels of the user such as `claude-related` no longer count. The offered type and the maker comparison are unchanged.

## 4. `kankan doctor`

**Implements F§4.** `labels.obsolete_labels` needs one `snapshot(LIVE)`: a label is used when a card of the snapshot carries it and the card's list is not closed (`TList.closed`). A card whose list is missing from the snapshot counts, so that nothing is deleted on doubt. The labels of `config.json` stay excluded by ID.

The archived-cards read and the second snapshot, which only covered changes during that read, are removed. With them go the `TOO_MANY_ARCHIVED` reason of `TrelloClient.closed_cards`, its branch in `doctor._obsolete_labels` and the two `DOCTOR_OBSOLETE_LABELS_UNKNOWN*` texts. `closed_cards` itself, its full-page refusal and its message stay for `destroy`. `DOCTOR_OBSOLETE_LABELS_FOUND` says `on no unarchived card: ` in place of `on no card: `.

The race between the read and the deletions remains as described in [obsolete labels T§2](obsolete-labels_spec_technical.md#2-finding-the-obsolete-labels). A phase label deleted before activation adds it is recovered by the retry of the `label` step, like an implementer label.

## 5. `kankan destroy`

**Implements F§5.** `destroy.board_plan` puts in `BoardPlan.labels` every label that `is_agent_label` recognizes, whoever carries it, besides the `Resume` labels no outside card carries. `kept_labels` stays for `Resume` labels alone.

What follows works on `BoardPlan.labels` and needs no new logic: the inventory, the recheck under the lock, which refuses a label absent from the confirmed plan, the new read before the deletions, the list of what an interrupted run left, and `labels_deleted` in the report.

- **Harnesses.** `Ctx.paths.repo` is the main checkout. `destroy` must also work with an unreadable adapter file, so on a `KankanError` of `adapter_types` it uses the harnesses of the shipped adapters (a new `adapters.shipped_types()`).
- **Texts.** `DESTROY_BOARD_LABELS`, `DESTROY_STEP_BOARD`, `DESTROY_REPORT_BOARD`, `DESTROY_LEFT_LABELS` and `DESTROY_REPORT_LABELS_KEPT` say "labels" instead of "Resume labels". The last one covers a `Resume` label an outside card carries now and a label that is gone or renamed. `DESTROY_REPORT_MANUAL` also names the agent type labels to delete by hand.

A configured label such as `HOLD` that the user renamed to an agent type name would be deleted: accepted, because `destroy`'s binding holds no label IDs and the next `init` creates the label again.

## 6. Board requirements

No new endpoint. In the implementing commit [`kanban_requirements.md`](kanban_requirements.md) changes:
- **T1, T3:** the agent type labels of the four phases, and the replacement of a phase's label.
- **T2:** `doctor` deletes the agent type and `Resume` labels on no unarchived card of an unarchived list. `destroy` deletes every agent type label.
- **C10:** `doctor` no longer uses it.
- **B3:** `doctor` relies on it returning the open cards of archived lists and each list's archived state.

## 7. Test strategy

Offline tests with the fake board; no live test, since every endpoint is already covered.
- **`tests/test_labels.py`:** the `is_dynamic` table gains the three prefixes, `review: needs-more-work` and `integration: claude-opus56-low` (not dynamic); `is_agent_label` with a phase; `obsolete_labels` for open and archived cards in open and archived lists, with no archived-cards request.
- **`tests/test_launcher_activation.py`:** the label per phase with its colour; replacement, repetition and the user's similar label; merge request and question cards; a refused write retried by `finish`, also between adding and removing; a label removed by the user not restored by later phases or a restart; the card's integration branch unchanged by `integ:`.
- **`tests/test_choose_type.py`, `tests/test_devin_catalog_refresh.py`:** the preference with an `analysis:` label before an `impl:` label of a type no longer offered, with the `impl:` label alone, and with a user label such as `claude-related` before it.
- **`tests/test_doctor.py`, `tests/test_destroy.py`, `tests/test_destroy_board.py`, `tests/test_destroy_run.py`:** F§7 checks 9–12, a label that appears after the inventory, and an unreadable adapter file.

The twelve checks are registered in `tests/test_acceptance_index.py` under `phase-labels`. The entries of `obsolete-labels` for tests 3 and 6 follow the new rule.

## 8. Changes to the current specification

- [Workflow F§4.2](workflow_spec_functional.md#42-labels) and [T§4.2](workflow_spec_technical.md#42-labels): the new labels and the deletion rules. [T§8.1](workflow_spec_technical.md#81-the-implementer-label): a link to §2.
- [Agents T§6.4](workflowagents_spec_technical.md#64-assignment) step 6: when the `label` step is listed. [Devin-harness T§7](devin-harness_spec_technical.md): the harness fallback of §3.
- [Operations F§7](workflowops_spec_functional.md#7-kankan-destroy), its F§10 test 8 and [T§7](workflowops_spec_technical.md#7-kankan-destroy): the agent type labels are deleted.
- [Obsolete labels F](obsolete-labels_spec_functional.md) §2, §3, §5, §6 (tests 3 and 6) and §8, and [T](obsolete-labels_spec_technical.md) §1–§5: rewritten to the new rule, so that they do not contradict F§4.
