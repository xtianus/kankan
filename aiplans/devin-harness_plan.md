# The `devin` harness — implementation plan

Implements [devin-harness functional](../aispecs/devin-harness_spec_functional.md) and [technical](../aispecs/devin-harness_spec_technical.md).

**Prerequisite:** choice trees (card `lwGPgUPU`) are integrated into `kankan-agents` and merged into the card branch (merge `2fe3225`). The plan was checked against `kankan-agents` 0.2.73, merged into the card branch: implementer labels are `impl: <type>`, `kankan status` phase lines start with the `kankan up` assignment, and the resume prompt reads the echo of the last submitted prompt through `prompt_line`. Steps 4 and 6 extend `settingtree.py` and `settings_setup.py` from that card.

Run the tests of each step serially while working, and the full suite once at the end, in parallel. Keep `.venv/bin/mypy` at exit 0 after every step. Increment `kankan/VERSION` in the commit: 0.2.73 → 0.2.74. A real `devin` is needed only for step 10.

## Step 1 — catalog fixtures and the pure parser

- New `tests/fixtures/models/devin-models-full.json`: a copy of `devin models list --format json` (3000.17.20), and `devin-models.json` trimmed to the models listed in [T§12](../aispecs/devin-harness_spec_technical.md#12-test-strategy).
- New `kankan/devin_catalog.py` ([T§4](../aispecs/devin-harness_spec_technical.md#4-models-and-types) "Parsing the catalog"): tokens, single and fusion naming, levels, `cost`, `display`, `skipped`, `ValueError` on malformed input.
- `devin_catalog.validate` ([T§4](../aispecs/devin-harness_spec_technical.md#4-models-and-types) "Validation").
- Tests: new `tests/test_devin_catalog.py`: the F§4 examples, `validate`, fusion names, the 12 free models, skipped and duplicates, malformed input; on the full copy, 1,375 models named uniquely, open levels ≤ 15, paths ≤ 8.

## Step 2 — types and model definitions

- `kankan/adapters.py`: `ModelDefinition` optional keys (`name`, `levels`, `cost`, `kind`, `maker`, `lead`); Devin definitions validated by `devin_catalog.validate`, never by `normalize_models`; empty list allowed for `devin-json`; `MAX_COMBINATIONS` only for `models` lists.
- `kankan/model_catalog.py`: `AgentType.model_name`; the new type regex; `parse_type` by name map for catalog adapters with names, today's path otherwise; `offered_types` from per-UID models.
- `kankan/settingtree.py`, `kankan/cardsections.py`: drop their regex copies for the shared one; `cardsections.type_key` and Devin targets ([T§4](../aispecs/devin-harness_spec_technical.md#4-models-and-types)).
- `kankan/messages.py`: `DEVIN_CATALOG_UNREAD`, `HARNESS_NOT_INSTALLED`.
- Tests: `tests/test_adapters_v2.py` (type parsing for all three harnesses, unchanged Claude and Codex messages), `tests/test_cardsections.py` (Devin targets).

## Step 3 — the adapter, its catalog and the optional harness

- `kankan/adapters_default.json`: the `devin` entry of [T§2](../aispecs/devin-harness_spec_technical.md#2-the-adapter); `maker` for `claude` and `codex`.
- `kankan/adapters.py`: effort-in-model templates, `devin-json` protocol, `models` refused for it, `optional` and `installed`, `adapter_types(installed_only=True)`, `names` validation ([T§5](../aispecs/devin-harness_spec_technical.md#5-the-devin-list)), `model_check_home.from`, `makers` and `maker`, `model_identity`.
- `kankan/model_catalog.py`: `devin-json` probe and cache (`ok_at`), no shipped list, `refresh` and `refresh_for_doctor` admit it; names applied in `load_adapter`.
- `kankan/modelcheck.py`: private home with relative links ([T§9](../aispecs/devin-harness_spec_technical.md#9-model-checks)).
- Tests: `tests/test_adapters_v2.py` (validation cases), new `tests/fakes/devin` (a fake `devin` script: `models list --format json` prints the fixture, `auth status`, `--version`, `-p` answers `OK` and records `HOME` and its arguments), catalog refresh and cache in a new `tests/test_devin_adapter.py`, model check home in `tests/test_model_check_limits.py`.

## Step 4 — setting trees with adapter levels

- `kankan/settingtree.py`: `Tree.of(offered, parts, levels)`, `DEVIN_LEVELS`, the per-level order, the shown values `base`, `standard`, `noversion`, the sidekick level, `path_of`, `deeper`, `names_path`, `truncated` over `self.levels` ([T§6](../aispecs/devin-harness_spec_technical.md#6-setting-trees)).
- `kankan/boardconfig.py`: `CardSpec` carries parts and levels; `SettingsState.trees[...].paths`.
- `kankan/settings_setup.py`, `kankan/messages.py`: `SETTINGS_HELP_DEVIN` in the help text.
- Tests: `tests/test_settingtree.py` (Devin trees: the per-level order (Opus versions 55, 5, 48, 47, 46; efforts highest first), `free` → `21` → `medium`, paid single and fusion paths, reads, edits; the four-level cases unchanged).

## Step 5 — renames, catalog changes and the daily reading

- `kankan/boardsettings.py`, `kankan/boardconfig.py`, `kankan/config.py` (seeds): stored model UIDs, renames with `SETTINGS_RENAMED` ([T§5](../aispecs/devin-harness_spec_technical.md#5-the-devin-list)).
- `kankan/settings_setup.py`: `sync_catalog` (moved path, withdrawn, open levels; non-blocking construction lock) ([T§6](../aispecs/devin-harness_spec_technical.md#catalog-changes)).
- `kankan/dispatcher.py`: the `catalog_refresh` duty and the call to `sync_catalog` after a hash change.
- `kankan/instancestate.py`, `kankan/launcher.py`: the model UID stored at activation and used for restarts during the task.
- `kankan/doctor.py`: Devin catalog refresh, `DEVIN_CATALOG_STALE`, `DEVIN_NAME_UNLISTED`, `DEVIN_MODEL_SKIPPED`, `sync_catalog` for every harness.
- Tests: `tests/test_phase_settings.py` (renames of value in force and seed), `tests/test_launcher_activation.py` (a remapped name keeps the started UID until the task ends), `tests/test_settingtree_board.py` (moved and withdrawn paths, new models in open levels), `tests/test_dispatcher_cycle.py` (daily refresh cadence, failure backoff), `tests/test_doctor.py`.

## Step 6 — free models

- `kankan/boardsettings.py`: `chosen_free`, `cost_refused`, the `cost` `Error` cause with members notified, the end of the refusal ([T§8](../aispecs/devin-harness_spec_technical.md#8-free-models)).
- `kankan/agents_up.py`: accepting the cost; ` (free)` marks; `HARNESS_NOT_INSTALLED` and `DEVIN_CATALOG_UNREAD` passed through.
- `kankan/dispatcher.py`: reason `no longer free`. `kankan/teamreview.py`, `kankan/partners.py`: not-free skips. `kankan/diag.py`, `kankan/doctor.py`: marks and reason; in `diag.status_text` the mark follows the type's description (`STATUS_TYPE`), never the `kankan up` assignment, and `status --json` gains `cost` per type ([T§8](../aispecs/devin-harness_spec_technical.md#8-free-models)).
- `kankan/messages.py`: `SETTINGS_NO_LONGER_FREE`, `SETTINGS_COST_ACCEPTED`, `TEAMREVIEW_NOT_FREE`, `FREE_MARK`.
- Tests: `tests/test_phase_settings.py`, `tests/test_up.py`, `tests/test_status.py`, `tests/test_teamreview.py`, `tests/test_partners.py`.

## Step 7 — makers and the same model

- `kankan/dispatcher.py`: preference `(same maker, same harness, fewest, order)`, the implementer's type read from its label through `labels.implementer_label_type` (both label forms) ([T§7](../aispecs/devin-harness_spec_technical.md#7-makers-and-the-same-model)).
- `kankan/teamreview.py`, `kankan/messages.py`: `TEAMREVIEW_SAME_MODEL`.
- `kankan/partners.py`: Devin partners in brief mode (no fork template); check only.
- Tests: `tests/test_dispatcher_cycle.py` (F§12 test 7), `tests/test_teamreview.py` (test 8), `tests/test_partners.py` (test 9).

## Step 8 — login, screen and the models command

- `kankan/login.py`, `kankan/messages.py`: `login_terminal`, `LOGIN_DESC_TERMINAL_ONLY`, the reworded `LOGIN_NO_COMMAND` branch ([T§10](../aispecs/devin-harness_spec_technical.md#10-login)).
- New `kankan/models_cmd.py`, `kankan/cli.py`: `kankan adapter models <harness> [--free] [--json]`.
- Screen fixtures `tests/fixtures/screens/devin-ready.txt`, `devin-working.txt` from [T§1](../aispecs/devin-harness_spec_technical.md#1-evidence).
- Tests: `tests/test_login.py` (card text, `login devin` reply), `tests/test_agentstatus.py` or the classifier tests in `tests/test_adapters_v2.py` (ready, working, the banner never a limit, `last_submitted_prompt` on `devin-working.txt` returns the echoed prompt), new `tests/test_models_cmd.py`.

## Step 9 — board scenarios and documents

- Board tests with `FakeTrello` and the fake `devin` on `PATH`: F§12 tests 1–6, 10, 11 and 13 in new `tests/test_devin_board.py`, test 12 in `tests/test_login.py`; `tests/test_acceptance_index.py` lists them.
- `aispecs/kanban_requirements.md`: T1 (the `impl: <type>` labels of Devin types are purple), C8 (Devin open levels up to about 15 items).
- `docs/user-manual.md`: the Devin harness, the tree's first levels, free models, the Devin list, `kankan adapter models`, terminal login. `docs/developer-manual.md`: the fake `devin` and the live check with Devin. `docs/adapter-notes.md`: the evidence of T§1. `aiknowledge/boardsettings.md`, `aiknowledge/architecture.md`, `aiknowledge/login.md`: Devin catalog, trees with adapter levels, terminal-only login.
- `kankan/VERSION`: 0.2.73 → 0.2.74.

## Step 10 — live check

- With a real `devin` logged in on a free model: `kankan doctor`, `kankan up analysis=devin-swe21-medium:1`, one analysis card, a `/clear` between tasks, `/exit` on stop. Send `resume` to the waiting agent once to see the echo of a submitted prompt. Record the ready, working, delivery, echo and logged-out observations in `docs/adapter-notes.md`, and fix the adapter patterns they contradict. The scratch-pane observations were made on 2026-12-18; the run through kankan on a test board is deferred to the release live check (user decision of 2026-12-18).

## Affected files

- aiknowledge/architecture.md
- aiknowledge/boardsettings.md
- aiknowledge/login.md
- aiknowledge/testing.md
- aispecs/devin-harness_spec_functional.md
- aispecs/devin-harness_spec_technical.md
- aispecs/kanban_requirements.md
- docs/adapter-notes.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/activation.py
- kankan/adapters.py
- kankan/adapters_default.json
- kankan/agentcmds.py
- kankan/agents_up.py
- kankan/boardconfig.py
- kankan/boardsettings.py
- kankan/cardsections.py
- kankan/cardsections_feedback.py
- kankan/cli.py
- kankan/devin_catalog.py
- kankan/diag.py
- kankan/dispatcher.py
- kankan/doctor.py
- kankan/launcher.py
- kankan/login.py
- kankan/messages.py
- kankan/model_catalog.py
- kankan/modelcheck.py
- kankan/models_cmd.py
- kankan/partners.py
- kankan/settings_setup.py
- kankan/settingtree.py
- kankan/teamreview.py
- kankan/workflow.py
- tests/conftest.py
- tests/fakes/fake_agent.py
- tests/fixtures/models/devin-models-full.json
- tests/fixtures/models/devin-models.json
- tests/fixtures/screens/logged_out__devin_login_method.txt
- tests/fixtures/screens/ready__devin_composer.txt
- tests/fixtures/screens/working__devin_thinking.txt
- tests/helpers.py
- tests/test_acceptance_index.py
- tests/test_adapters_v2.py
- tests/test_cardsections.py
- tests/test_devin_board.py
- tests/test_devin_catalog.py
- tests/test_devin_catalog_refresh.py
- tests/test_devin_collisions.py
- tests/test_devin_model_check.py
- tests/test_devin_settings.py
- tests/test_doctor.py
- tests/test_launcher_activation.py
- tests/test_launcher_model_switch.py
- tests/test_login.py
- tests/test_models_cmd.py
- tests/test_partners.py
- tests/test_settingtree.py
- tests/test_settingtree_board.py
- tests/test_status.py
- tests/test_teamreview.py
- tests/test_up.py
