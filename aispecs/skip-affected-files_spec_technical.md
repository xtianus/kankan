# Skip affected files check — technical specification (not implemented)

Implements [skip-affected-files F§1–3](skip-affected-files_spec_functional.md). Extends [workflow T§4.3](workflow_spec_technical.md#43-checklists), [workflow T§12.3](workflow_spec_technical.md#123-dispatch-rule) and [overlap-wait T§2](overlap-wait_spec_technical.md#2-the-comment).

## 1. Checklist and default

Define the fixed item name in `checklists.py` and add it to `WORKFLOW_ITEMS` after `skip full test suite and kankan verify`. Normalization, the `init` prompts and the generated configuration use that list. The existing `tune.SETTINGS` derivation exposes `workflow.skip-affected-files-check` with the standard Boolean default `no` ([operations T§2.5](workflowops_spec_technical.md#25-settings)). Read it with `checklists.option`, which uses the explicit checklist state before falling back to the setting and applies the usual checklist and item matching rules. The checklist and configuration are the only sources of the value. Already normalized cards use the standard missing-item lookup.

## 2. Overlap calculation

Add a default-false `skip_affected_files_check` field to `overlap.OverlapInput`. In `workflow.overlaps`, populate it from each open task card's `Workflow` checklist in the snapshot when building inputs for `Implementation`. The inputs for cards outside `Implementation` serve only as potential blockers and need no option value.

In `overlap.waits_for`, consult the field when selecting which cards can wait. The existing sorted list of started blockers derives from files, kind and claim order, so an opted-in card still supplies its files as a blocker even when it returns to `Implementation`. The resulting wait map continues to feed the overlap eligibility rule alongside the other eligibility checks.

## 3. Polling, assignment and reporting

The regular `dispatcher.cycle` calls `Cycle.refresh` before dispatch. It uses the board snapshot with `poll_seconds` freshness, including each open card's check-item states. The dispatcher loop schedules cycles with `wait_poll_seconds`. Each refreshed context rebuilds the overlap map, so a change made on the board takes effect on the first successful dispatch cycle whose snapshot includes it, subject to the existing board cache and retry behavior. The regular cycle needs no additional request or fast-poll window for this item.

Assignment already rebuilds the overlap map from the candidate's live card and current records in `dispatcher._fresh_context` under the project lock. Activation uses the same eligibility recheck ([agents T§6.4](workflowagents_spec_technical.md#64-assignment)). A tick removed after queue evaluation can still prevent an overlapping candidate from being claimed. Before activation, a newly effective overlap causes the launcher to release the reservation through `release_unsent`. Activation establishes the assignment described in [skip-affected-files F§2](skip-affected-files_spec_functional.md#2-changing-the-option-while-queued) and posts the claim comment. On an active assignment the new tick state matters at the card's next dispatch.

`kankan status` reads the dispatcher cycle's saved reasons. When the override drops a card from the cycle's waits, the existing stale-entry cleanup in `_overlap_reports` removes its current report. Add a sentence to `messages.OVERLAP_WAIT` telling users to tick the item in `Workflow` and to add it first if missing. The existing comment marker keeps previously posted text and suppresses repeat comments for the same waiter and blocker.

## 4. Board contract and tests

The existing board snapshot (B3) supplies polling data, the live card read (C1) supplies assignment and activation rechecks, and checklist item creation (C8) supplies normalization. Record these uses in [the board backend contract](kanban_requirements.md).

Use checklist tests for default fallback, pure overlap tests for waiter and blocker behavior, and fake-board dispatcher tests for changes across cycles and during assignment. Exercise live revalidation of a reservation in the launcher activation tests. The [implementation plan](../aiplans/skip-affected-files_plan.md) lists the regression cases.
