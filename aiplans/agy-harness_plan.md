# The `agy` harness — implementation plan

Implements [agy-harness functional](../aispecs/agy-harness_spec_functional.md) and [technical](../aispecs/agy-harness_spec_technical.md).

Run each step's focused tests serially while working, keep `.venv/bin/mypy` at exit 0 after every step, and run the full test suite in parallel once at the end (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`, or `kankan suite submit` if `workflow.suite_warden` is true). Increment `kankan/VERSION` in the commit touching `kankan/`: `0.3.60` → `0.3.61`. No real `agy` binary is required until the optional live check in Step 9.

## Integration branch check

Checked against `kankan-agents` at `d8ba32e`. Changes since the branch point publish the Trello Power-Up site and leave the harness implementation paths and version baseline at `0.3.60`.

## Step 1 — catalog fixture and pure `agy_catalog` parser

- New `tests/fixtures/models/agy-models.tsv`: free-plan models (`gemini-helium-*`, `gemini-4-hydrogen-*`) plus paid-plan examples (`gemini-4-neon-xhigh`, `gemini-3-8-flash-medium`, `claude-opus-5-5-high`, `claude-sonnet-5-5-medium`, `orchestrator`).
- New `kankan/agy_catalog.py` ([T§3](../aispecs/agy-harness_spec_technical.md#3-live-catalog-naming-and-names)): `LEVELS`, `EFFORTS`, `parse_all`, `validate`.
- Tests: new `tests/test_agy_catalog.py` covering all F§4 examples, effort suffix extraction, `claude-` stripping, `noversion`/`base` handling, duplicate IDs, empty tokens, mixed alphanumeric tokens (`gemini-4a-flash-high`), colliding and unnamed models, `validate`, and malformed TSV.

## Step 2 — generalize named catalogs and wire the `agy` adapter

- `kankan/adapters_default.json`: add the `agy` entry ([T§2](../aispecs/agy-harness_spec_technical.md#2-the-adapter)).
- `kankan/adapters.py`: generalize `NAMED_CATALOG` → `NAMED_CATALOGS = frozenset({"devin-json", "agy-tsv"})`, add `agy-tsv` to `CATALOG_PROTOCOLS`, add `agy-json` to `USAGE_PROTOCOLS`, format `NAMED_MODELS_REFUSED` with `{harness}`, add `catalog_levels(adapter)`, and dispatch `agy-tsv` validation and `names` application in `load_adapter`.
- `kankan/model_catalog.py`: dispatch `devin-json` vs `agy-tsv` across `cached()`, `_probe_named()`, `_named_entry()`, `refresh()`, and `refresh_for_doctor()` (including failed first read and restart recovery), and handle 4-level models in `_tree_ordered()`.
- `kankan/boardsettings.py`: use `adapters.catalog_levels(adapter)` instead of hardcoding `settingtree.DEVIN_LEVELS`.
- `kankan/models_cmd.py`: check `"cost" in definition` (default `None`), format `agy` text lines as `<type>  <uid>  <display>`, emit `null` for absent cost/kind in JSON, and exclude `agy` models under `--free`.
- `kankan/modelcheck.py`: check `GEMINI.md` in `_isolated_directory`.
- Tests: `tests/test_adapters_v2.py`, `tests/test_settingtree.py`, `tests/test_models_cmd.py`, `tests/test_agy_catalog.py` (`names` renaming/rescuing/conflicts, protocol dispatch & cache persistence across restarts, 4-level `agy` trees, `kankan adapter models agy`).

## Step 3 — `agy-json` usage allowance

- `kankan/usage.py`: add `parse_agy` and `"agy-json"` handling in `read` (collecting full stdout to EOF, returning `_window_value`-shaped `5h`/`week` dicts, Python 3.10-safe RFC 3339 `Z` reset parsing, strict validation rejecting non-finite/out-of-range/malformed recognized buckets, and lowest-remaining selection across multiple model groups) ([T§6](../aispecs/agy-harness_spec_technical.md#6-usage-allowance-reserve-and-global-commands)).
- Tests: `tests/test_usage.py` covering free-plan weekly-only JSON, multi-line JSON, multi-group paid-plan JSON with both windows, RFC 3339 `Z` resets, and partial/malformed bucket rejection.

## Step 4 — `agy` token usage reader and card cost integration

- `kankan/tokenusage.py`: add `"agy"` to `store` and `_read`, generalize `_devin_open`/`_devin_connect` into `_sqlite_open`, add pure-Python protobuf wire decoder `_pb_fields`, and add `_agy` reading `conversation_summaries.db` and `conversations/<id>.db` with nanosecond timestamps, earliest-step `created_at`, non-overlapping `input` and `cache_read` with `cache_write = None`, and tolerance for missing per-conversation DBs ([T§7](../aispecs/agy-harness_spec_technical.md#7-token-usage-per-card)).
- `kankan/costs.py`: include `"agy"` alongside `"devin"` for partner and teamreview session counting.
- Tests: `tests/test_tokenusage.py` and `tests/test_costs.py` with synthetic `agy` SQLite + protobuf databases (boundary seconds, delayed first response, nonzero cache reads with `cache_write` rendered as `–`, missing DBs, malformed blobs, overlapping rounds, partner/teamreview counting).

## Step 5 — stream-JSON bridge for team review, partners and Inspector

- New `kankan/agy_stream.py` ([T§5](../aispecs/agy-harness_spec_technical.md#5-makers-team-review-partners-and-inspector)): `is_agy_stream`, `encode_prompt`, `extract_conversation_id`, `extract_result`, `extract_error`, and CLI entrypoint `python3 -m kankan.agy_stream` (response-only stdout without `--report`; live NDJSON stdout + report file with `--report`; non-`SUCCESS` failure and `SIGTERM` process-group cleanup).
- `kankan/teamreview.py`, `kankan/reviewloop.py`: keep `teamreview-run.sh` / `teamreview-keep.sh` wrappers, wrap `agy` stream-JSON commands via `agy_stream`, and extract `conversation_id` in `_find_session`.
- `kankan/partners.py`: handle `agy` stream-JSON stdin encoding (`use_agy_stream`), live `conversation_id` + `session_store` capture, `report.md` extraction, `partner_failure` on non-`SUCCESS` / non-zero exit, `RESUME_REFUSALS`, immediate-stop inventory in `instances_with_sessions`, and `delete_session` via `agy conversations clean --yes <session>` against the recorded store's `HOME`.
- `kankan/inspector_run.py`: encode `prompt.txt` at the supervisor spawn site when `is_agy_stream(argv)` and extract `result.response` before calling `extract_report`.
- Tests: new `tests/test_agy_stream.py`, plus `tests/test_teamreview.py`, `tests/test_reviewloop.py`, `tests/test_partners.py`, `tests/test_inspector_run.py`.

## Step 6 — screen fixtures, fake `agy`, and login tests

- Screen fixtures: `tests/fixtures/screens/ready__agy_composer.txt`, `tests/fixtures/screens/working__agy_generating.txt`, `tests/fixtures/screens/trust__agy_workspace.txt`.
- `tests/conftest.py`: strip real `agy` from `PATH`.
- `tests/fakes/fake_agent.py`, `tests/helpers.py`: add `--type=agy` fake behavior and `enable_agy`.
- Tests: `tests/test_adapters_v2.py` (screen classification, trust precedence, and `last_submitted_prompt` on `agy` fixtures), `tests/test_login.py` (`agy login --status` detection, `login agy` + `code: <code>` board login, and terminal login recovery).

## Step 7 — board acceptance scenarios

- New `tests/test_agy_board.py`: FakeTrello board tests covering F§12 acceptance tests 1–13 (optional harness, catalog unread/refresh/withdrawal, 4-level trees, `names` rename/error, maker-based review preference, teamreview loop, partner brief + continue, `agy usage` + `Global Commands`, card cost, login, version-triggered model check).
- `tests/test_acceptance_index.py`: register `agy-harness` acceptance tests.

## Step 8 — documentation, knowledge base and version bump

- `aispecs/kanban_requirements.md`: note `yellow` label colour for `agy` types under T1.
- `aispecs/agy-harness_spec_functional.md`, `aispecs/agy-harness_spec_technical.md`: drop `(not implemented)` from titles once implemented.
- `docs/adapter-notes.md`: record the `agy 1.6.6` evidence from T§1.
- `docs/user-manual.md`, `docs/developer-manual.md`: document `agy` setup, models, usage, login and fake `agy` in tests.
- `aiknowledge/architecture.md`, `aiknowledge/boardsettings.md`, `aiknowledge/token-usage.md`, `aiknowledge/login.md`: record durable `agy` architecture facts.
- `kankan/VERSION`: `0.3.60` → `0.3.61`.

## Step 9 — optional live check

- With real `agy 1.6.6` on a test board: verify `kankan doctor`, `kankan up analysis=agy-geminihelium-low:1`, one analysis turn, `/clear`, `/exit`, `kankan status` allowance, and token counting from the resulting conversation DB; update `docs/adapter-notes.md` with any new observations.

## Affected files

- aiknowledge/architecture.md
- aiknowledge/boardsettings.md
- aiknowledge/login.md
- aiknowledge/token-usage.md
- aiplans/agy-harness_plan.md
- aispecs/agy-harness_spec_functional.md
- aispecs/agy-harness_spec_technical.md
- aispecs/kanban_requirements.md
- docs/adapter-notes.md
- docs/developer-manual.md
- docs/user-manual.md
- kankan/VERSION
- kankan/adapters.py
- kankan/adapters_default.json
- kankan/agy_catalog.py
- kankan/agy_stream.py
- kankan/boardsettings.py
- kankan/costs.py
- kankan/inspector_run.py
- kankan/model_catalog.py
- kankan/modelcheck.py
- kankan/models_cmd.py
- kankan/partners.py
- kankan/releasefind.py
- kankan/reviewloop.py
- kankan/teamreview.py
- kankan/tokenusage.py
- kankan/usage.py
- tests/conftest.py
- tests/fakes/fake_agent.py
- tests/fixtures/models/agy-models.tsv
- tests/fixtures/screens/ready__agy_composer.txt
- tests/fixtures/screens/trust__agy_workspace.txt
- tests/fixtures/screens/working__agy_generating.txt
- tests/helpers.py
- tests/test_acceptance_index.py
- tests/test_adapters_v2.py
- tests/test_agy_board.py
- tests/test_agy_catalog.py
- tests/test_agy_stream.py
- tests/test_costs.py
- tests/test_costs_report.py
- tests/test_inspector_run.py
- tests/test_login.py
- tests/test_models_cmd.py
- tests/test_partners.py
- tests/test_release_find.py
- tests/test_reviewloop.py
- tests/test_settingtree.py
- tests/test_teamreview.py
- tests/test_teamreview_loop.py
- tests/test_tokenusage.py
- tests/test_usage.py
