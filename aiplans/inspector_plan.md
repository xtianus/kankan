# Inspector implementation plan

Implement the approved [functional specification](../aispecs/inspector_spec_functional.md) using the [technical specification](../aispecs/inspector_spec_technical.md).

## 1. Capture and reconcile workflow errors

Start with the `inspector_enabled` setting (inspector T§1): add it to `tune.SETTINGS` with its `messages` description, regenerate `kankan.tune/config.properties` and the user manual's configuration reference, and build everything below behind it. Test that with the default `no` an `Error` write touches no Inspector journal, makes no extra live card read and leaves status without an Inspector section, and that `yes` enables capture; test that switching to `no` keeps queued occurrences waiting with the `disabled` reason while an existing fix card still completes its publication.

The disposable-board probe of 2026-12-19 confirmed creation action provenance and list moves and found that Trello records no label actions, so the `Error` writer opens the occurrence itself (inspector T§1). Record the observed behaviour in the Kanban requirements in the commit that introduces the respective backend reads. Implement the typed journal in `kankan/inspectorstate.py` and the error entry points in `kankan/inspector.py`. Connect the label helper and direct heading-error writes with failure-time attribution and evidence acquisition. Keep existing failure reports operational if the Inspector journal is unavailable. Add tests for a failed label write, a hand removal followed by a kankan re-add, manually added labels, source-card exclusions and stale pane ownership. Use fake-screen fixtures to verify redaction before evidence is persisted.

## 2. Run an Inspector independently of phase dispatch

Add a bounded dispatcher step and use effective board settings, restricted adapter invocations, login and usage-limit state to select the candidate. For the usage-limit state reuse `dispatcher._limited`, which on `kankan-agents` returns the instance blocking a harness (devin-dispatch F§2), so a wait caused by a limit names that instance as phase dispatch does. Implement the diagnostic worker in `kankan/inspector_run.py`, with a disposable committed snapshot, registered process ownership, a sanitized transcript and a validated result. Wire recovery and stop handling without taking a source-card claim or a phase slot. Add tests for selection through all three tiers, the same-harness exclusion, pre-assignment errors, unavailable destination, HOLD, timeout, temporary harness unavailability, exit retry, dispatcher replacement and absence of board access from the worker.

## 3. Publish complete fix cards and track the cap

Journal the single-attempt card create, reconcile using the occurrence marker, and finish the screen attachment, direct-to-Analysis checklist overrides and source link. Use live reads to enforce the ten-card cap and paginate move history so a card that left and returned between polls is excluded. Integrate the readiness gate at the entrances to normalization and analysis/phase work. Test replay around each write, duplicate prevention under uncertain creation, both list configurations, the two unticked options with opposite defaults, screen evidence fallback, permanent departure, board read failures and cap recovery. Update the Kanban requirements for card creation, the description marker, attachments and checklists in the same commit as the backend changes.

## 4. Expose status and verify the feature

Add the Inspector's queue, active runs and publication waits to status and expose unresolved writes in reconciliation diagnostics. Integrate cleanup with the existing stop/destroy paths and document the new behavior in the user manual. Add regressions for status without writes, terminal comments, source deletion, cleanup and label or card races.

Read [developer manual §1](../docs/developer-manual.md#1-setup-and-tests), create the worktree's own environment as required and run `.venv/bin/mypy`. Run the implementation phase's selected test policy and use `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` for the full suite. Once the feature is implemented, remove the implementation markers from both feature specifications. Increment `kankan/VERSION` in each commit that changes the installed program.

The implementation keeps the dispatcher step in `kankan/inspector_dispatch.py` and the fix card publication in `kankan/inspector_publish.py`, beside the entry point `kankan/inspector.py`, the journal `kankan/inspectorstate.py` and the worker `kankan/inspector_run.py`. The readiness gate applies where a card can be dispatched (`dispatcher.decide`) and normalized; fast-poll acts on setting and control cards and on the commands of recorded work cards, which a gated fix card does not have yet.

## Affected files

- aiknowledge/trello.md
- aiknowledge/workflow.md
- aiplans/inspector_plan.md
- aispecs/inspector_spec_functional.md
- aispecs/inspector_spec_technical.md
- aispecs/kanban_requirements.md
- docs/user-manual.md
- kankan.tune/config.properties
- kankan/VERSION
- kankan/adapters.py
- kankan/adapters_default.json
- kankan/agentcmds.py
- kankan/boardreader.py
- kankan/cards.py
- kankan/cardsections_feedback.py
- kankan/cli.py
- kankan/codecheck.py
- kankan/destroy.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/inspector.py
- kankan/inspector_dispatch.py
- kankan/inspector_publish.py
- kankan/inspector_run.py
- kankan/inspectorstate.py
- kankan/integrate.py
- kankan/labels.py
- kankan/launcher.py
- kankan/messages.py
- kankan/modelcheck.py
- kankan/normalize.py
- kankan/qa_answer.py
- kankan/screenwatch.py
- kankan/stopall.py
- kankan/trello.py
- kankan/tune.py
- tests/fakes/fake_trello.py
- tests/test_acceptance_index.py
- tests/test_adapters_v2.py
- tests/test_dispatcher_cycle.py
- tests/test_inspector.py
- tests/test_inspector_dispatch.py
- tests/test_inspector_publish.py
- tests/test_inspector_run.py
- tests/test_tune_settings.py
