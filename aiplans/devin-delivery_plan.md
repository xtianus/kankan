# Devin prompt delivery and graceful stop implementation plan

Implement the [approved functional specification](../aispecs/devin-delivery_spec_functional.md) and [technical specification](../aispecs/devin-delivery_spec_technical.md).

Checked against `kankan-agents` at `80b980e` (0.2.114). The card branch already contains that revision. Reuse the current `procutil.freeze_tree` and `activation.release_active` interfaces for unsent release. Keep the existing Devin dialog and dispatch patterns when adding the composer parser. Run the developer-checklist scenario with an isolated candidate install, since the current dispatcher uses 0.2.80.

1. Add the adapter timing field and the Devin pane-evidence parser. Update `kankan/adapters.py`, `kankan/adapters_default.json` and `kankan/tmux.py`. Add representative Devin screen fixtures and extend the adapter and tmux tests for config/defaults, paste ordering, zero and paste-only cases, and draft versus transcript parsing at different widths.
2. Update launcher delivery and the forward journal in `kankan/launcher.py`, `kankan/instancestate.py`, `kankan/forward.py`, `kankan/screenwatch.py` and `kankan/messages.py`. Extend the scripted fake and launcher fake to exercise key-only retries and manual submit. Cover two failures, label removal, late confirmation, repeated and scrolled echoes, edited drafts, keyboard quiet, genuine screen blocks and recovery after a launcher restart. Verify the existing forwarding, question and non-Devin delivery paths.
3. Add the release and graceful-stop handling in the launcher and `kankan/stopall.py`, reusing the existing process-tree and activation safeguards. Cover `HOLD`, a move, a stop before retry and a stop after terminal failure. Exercise manual submit during the release decision, a dirty checkout or failed release, a started forward draft during suspension, a blocked started task, a cardless block, and recovery before stop. Verify cause-specific stop reporting and restart of a retained card. Record suspension logs only on new requests and verify the same pending or delivered request across polls and launcher restart.
4. Document the adapter setting and the stop and delivery behavior in the user manual. Extend the Devin checklist in the developer manual. Number the acceptance scenarios without changing their meaning and map them in `tests/test_acceptance_index.py`. Increment `kankan/VERSION` for the runtime commit. In this worktree, use the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests) setup command if `.venv` is missing. Run the relevant focused tests, `.venv/bin/mypy`, and the repository's full parallel suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
5. Run the live release observation with the validated candidate on a disposable board and clone with a real Devin agent. Use a separate candidate install on the dispatcher and agent PATH, and a scratch card asking Devin to wait for a member reply and act on it. Verify the stock prompt and the unique forwarded reply once each in the pane, one board acknowledgement, and the two expected card actions. Record the candidate version, Devin build and model, and whether a retry occurred in the adapter notes. Complete the scripted forced-retry coverage independently. After the candidate passes the live check, drop the implementation markers and verify the affected-files list against the final implementation before handoff.

## Affected files

- `aiknowledge/architecture.md`
- `aiplans/devin-delivery_plan.md`
- `aispecs/devin-delivery_spec_functional.md`
- `aispecs/devin-delivery_spec_technical.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/devindelivery.py`
- `kankan/forward.py`
- `kankan/instancestate.py`
- `kankan/launcher.py`
- `kankan/messages.py`
- `kankan/screenwatch.py`
- `kankan/stopall.py`
- `kankan/tmux.py`
- `tests/fakes/fake_agent.py`
- `tests/fixtures/screens/ready__devin_delivery_baseline.txt`
- `tests/fixtures/screens/ready__devin_delivery_narrow_baseline.txt`
- `tests/fixtures/screens/unknown__devin_delivery_draft.txt`
- `tests/fixtures/screens/unknown__devin_delivery_wrapped_draft.txt`
- `tests/fixtures/screens/working__devin_delivery_echo.txt`
- `tests/fixtures/screens/working__devin_delivery_wrapped_echo.txt`
- `tests/launcher_fakes.py`
- `tests/test_acceptance_index.py`
- `tests/test_adapters_v2.py`
- `tests/test_fake_agent.py`
- `tests/test_instances.py`
- `tests/test_launcher_delivery.py`
- `tests/test_launcher_resume.py`
- `tests/test_launcher_stop.py`
- `tests/test_qa_e2e.py`
- `tests/test_stop_start.py`
- `tests/test_suspension.py`
- `tests/test_tmux.py`
- `tests/test_unrecognized_screen.py`
