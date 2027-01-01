# Waiting card title prefix — implementation plan

Implements the [functional specification](../aispecs/waiting-prefix_spec_functional.md) and the [technical specification](../aispecs/waiting-prefix_spec_technical.md). Checked against `kankan-agents` at `7668b14`, where `kankan/VERSION` is `0.3.68`.

Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). Steps 1 to 5 each start with their tests, seen failing before the code is written.

## Steps

1. **Prefix table and helpers** ([T§2](../aispecs/waiting-prefix_spec_technical.md#2-prefix-helpers-and-classification)).
   - Tests: update `tests/test_prefix.py` for `PREFIXES["waiting"]`, `WAITING`, `plain_title`, `has_instance_prefix` (excluding `🚦`), `has_waiting_prefix`, `has_non_normalized_prefix`, `has_phase_stale_prefix`, `with_waiting_prefix`, `without_instance_prefixes`, `without_non_normalized_prefixes`, `without_phase_stale_prefixes`, `without_waiting_prefixes`, and `🔥 ` composition (`leading_fires`, `remove_one_fire`); add `🚦 ` to the refused-prefix case in `tests/test_card_add.py`.
   - Code: `kankan/prefix.py` and the ownership-aware wrappers in `kankan/fastpoll_titles.py`.
2. **Qualifying wait predicate and observation** ([T§3](../aispecs/waiting-prefix_spec_technical.md#3-deciding-which-cards-wait)).
   - Tests: in `tests/test_choose_type.py`, cover `waiting_for_turn` across all four phases (missing slots including `Integration`, `waitingtests`, blocked idle instances, usage reserves, file overlaps, dependencies in `Analysis` and `Implementation`, `Force start` ticked cases, unavailable harnesses, mixed busy + unavailable, higher-precedence eligibility reasons, `READING_USAGE`, agent restrictions, disabled phases).
   - Code: new `kankan/waitingprefix.py` (`Watch`), `kankan/dispatcher.py` (`ALL_IGNORED`, `_could_take_ignoring`, `offered`, `waiting_for_turn`, `CycleReport.waiting_watch`, `waiting` parameter and observation in `dispatch`).
3. **Dispatcher step `waiting_prefix`** ([T§4](../aispecs/waiting-prefix_spec_technical.md#4-the-dispatcher-step-waiting_prefix)).
   - Tests: new `tests/test_waiting_prefix.py` with full dispatcher cycles covering [F§6](../aispecs/waiting-prefix_spec_functional.md#6-acceptance-tests) tests 1–20, steady-state zero extra renames, `dispatch` error / lost lease no-op, and concurrent claim under `project_lock`; update expected `report.steps` order in `tests/test_dispatcher_cycle.py`.
   - Code: `waitingprefix.run` in `kankan/waitingprefix.py`, `_waiting_prefix` and `STEPS` entry in `kankan/dispatcher.py`.
4. **Stale prefixes, release, reconcile and init** ([T§5](../aispecs/waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display)).
   - Tests: update `tests/test_reconcile.py` (`🚦 A` in `Analysis` not reported and left alone by `--fix`; `🚦 A` in `Blocked` and `🚦 B`, `✅ 🚦 E`, `🚦 ✅ F`, `👷 🚦 G` in `Done` reported and repaired keeping `✅ `; user list and `kankan` list untouched), `tests/test_dispatcher_cycle.py` (`_stale_prefixes` preserving `🚦 ` in phase lists and refreshing snapshot so `🚦 ✅ F` in `Done` becomes `F` in one cycle), `tests/test_launcher_delivery.py` (`clear_prefix` removing `🚦 ` while keeping `✅ `), and `tests/test_init.py` (`init.stranded` ignoring `🚦 `).
   - Code: `kankan/dispatcher.py` (`remove_stale_prefixes`, `_stale_prefixes`), `kankan/diag.py` (`_detect`), `kankan/launcher.py` (`clear_prefix`), `kankan/init.py` (`stranded`).
5. **Title display in dependency and overlap comments** ([T§5](../aispecs/waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display)).
   - Tests: in `tests/test_deps.py`, verify dependency target titles omit `🚦 ` (and other kankan prefixes) for both snapshot targets and lazily fetched targets (including with an owned `🔥 ` fast-poll indicator and with a minimal `project` stub lacking `paths`); in `tests/test_waiting_prefix.py`, verify dependency comments/status and `_overlap_reports` comments omit `🚦 ` from target and blocker titles.
   - Code: `kankan/deps.py` (`Evaluator` storing `self.project`, projecting snapshot targets with a lazily read per-pass `JournalView`, lazily fetched targets with a fresh `fastpoll_titles.view` read after `fetch`, and falling back to `prefix.plain_title` when `project` has no `paths`), `kankan/dispatcher.py` (`_overlap_reports` projecting `blocker` title via `fastpoll_titles.effective_title`).
6. **Acceptance index.** In `tests/test_acceptance_index.py`, add `'waiting-prefix': 6` to `SECTIONS` and map all 20 scenarios of [F§6](../aispecs/waiting-prefix_spec_functional.md#6-acceptance-tests) in `ACCEPTANCE`.
7. **Documents.**
   - `docs/user-manual.md`: document `🚦 ` alongside the other card title prefixes as specified in [F§5](../aispecs/waiting-prefix_spec_functional.md#5-user-manual) (no links to specifications).
   - `aispecs/workflow_spec_functional.md` §4.6, §5.1 and §15 (test 24), `aispecs/done-prefix_spec_functional.md` §2 and `aispecs/workflowops_spec_functional.md` §5.1: brief cross-references to `waiting-prefix_spec_functional.md`.
   - `aispecs/workflow_spec_technical.md` §1.3 (new module `waitingprefix.py`) and §4.6, `aispecs/done-prefix_spec_technical.md` §2–§3, `aispecs/workflowagents_spec_technical.md` §6.2 (`waiting_prefix` step) and `aispecs/workflowops_spec_technical.md` §5.1: brief cross-references to `waiting-prefix_spec_technical.md`.
   - `aispecs/kanban_requirements.md`: extend C11 to mention the `🚦 ` waiting prefix.
   - `aiknowledge/workflow.md`: note that `🚦 ` is a non-instance workflow prefix owned by `waitingprefix.py`, excluded from `has_instance_prefix` and phase-list `remove_stale_prefixes`.
   - Drop "(not implemented)" from the titles of `aispecs/waiting-prefix_spec_functional.md` and `aispecs/waiting-prefix_spec_technical.md`.
8. **Version and checks.** Raise `kankan/VERSION` by one patch increment from the integration branch value. Run `.venv/bin/mypy`, the changed test files, and the full test suite as required by `workflow.tests`. Existing tests that run full dispatcher cycles with waiting cards and assert raw `card.name` may now see `🚦 ` prefixed on those cards: update those test expectations where the card genuinely waits for a qualifying reason rather than weakening the behaviour.

## Affected files

- `aiknowledge/workflow.md`
- `aispecs/done-prefix_spec_functional.md`
- `aispecs/done-prefix_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/waiting-prefix_spec_functional.md`
- `aispecs/waiting-prefix_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/deps.py`
- `kankan/diag.py`
- `kankan/dispatcher.py`
- `kankan/fastpoll_titles.py`
- `kankan/init.py`
- `kankan/launcher.py`
- `kankan/prefix.py`
- `kankan/waitingprefix.py`
- `tests/test_acceptance_index.py`
- `tests/test_card_add.py`
- `tests/test_choose_type.py`
- `tests/test_deps.py`
- `tests/test_dispatcher_crash.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_init.py`
- `tests/test_launcher_delivery.py`
- `tests/test_prefix.py`
- `tests/test_reconcile.py`
- `tests/test_waiting_prefix.py`
