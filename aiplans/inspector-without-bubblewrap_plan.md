# Inspector without bubblewrap — implementation plan

Implement [the technical specification](../aispecs/inspector-without-bubblewrap_spec_technical.md) and verify the removal against the card.

Checked against integration commit `dc1ea4e` (0.3.56). The Inspector runner and dispatch entry points are unchanged. Keep the integrated CLI commands and adapter profiles when editing those shared files. The existing functional specification needs only a correction to its isolation description.

## 1. Launch the harness directly

In `kankan/inspector_run.py`, remove the external wrapper and probe. In `kankan/adapters_default.json`, set the verified profile flags. Reuse the private directory setup in `kankan/modelcheck.py` and add Inspector-specific credential copies. Restrict redirected settings roots and preserve evidence preparation, sanitization and report validation. Replace wrapper tests with direct argv, environment, credential, and report checks in `tests/test_inspector_run.py`. Use the real harnesses with disposable files to confirm authenticating, reading, rejecting writes, and ignoring repository instruction files as specified in technical §2.

## 2. Preserve stop and crash recovery

Add the Inspector supervisor and connect it to `kankan/inspector_run.py` using the existing Linux helpers in `kankan/procutil.py`. Give the supervisor a private module entry point. Require durable launch authorization, revocation and cleanup confirmation. Verify completion, stop, timeout and worker death, including a restart after the supervisor has finished, descendant reparenting, a concurrent stop during startup, incomplete cleanup records, PID reuse and unrelated processes. Exercise stop and destroy through the common Inspector stop path. Verify that both preserve the attempt when cleanup is unconfirmed and that a changed boot ID makes recovery possible.

## 3. Recover waiting inspections

Remove the extra selection and resume gates from `kankan/inspector_dispatch.py` and retire persisted wait messages as specified in technical §1. Update `tests/test_inspector_dispatch.py` to cover both exact legacy messages, a current wait that should be kept, a disabled pass, an unavailable live read, an ended error, and a suspended attempt whose executable disappeared. Verify that current waits explain the current obstacle, that fallback candidate selection preserves retry accounting, and that eligible legacy attempts can run without a manual board edit.

## 4. Update the Inspector documentation and run verification

Update [inspector F§2](../aispecs/inspector_spec_functional.md#2-investigation), [inspector T§2 and §5](../aispecs/inspector_spec_technical.md#2-scheduling-and-isolated-runs), the user manual requirements and Inspector section, and the workflow knowledge base. Remove setup commands for bubblewrap and document the host-file read boundary where the Inspector is enabled. Search the repository for remaining mentions and retain only accurate third-party context or explicit legacy compatibility checks. Keep the new technical specification and remove its implementation marker once the change is implemented. Raise `kankan/VERSION` as required for installed changes.

Use the current worktree’s environment per [developer manual §1](../docs/developer-manual.md#1-setup-and-tests). Run `.venv/bin/mypy`, the focused Inspector runner and dispatch suites, and follow the implementation phase’s workflow test selection for the full suite. Record the two live profile checks using synthetic data, including an observed failed Codex write.

## Affected files

- aiknowledge/workflow.md
- aispecs/inspector_spec_functional.md
- aispecs/inspector_spec_technical.md
- aispecs/inspector-without-bubblewrap_spec_technical.md
- docs/user-manual.md
- kankan/VERSION
- kankan/adapters_default.json
- kankan/destroy.py
- kankan/inspector_dispatch.py
- kankan/inspector_run.py
- kankan/inspector_supervisor.py
- kankan/modelcheck.py
- tests/test_adapters_v2.py
- tests/test_inspector_dispatch.py
- tests/test_inspector_run.py
- tests/test_inspector_supervisor.py
