# Doctor model catalog refresh

This extends [operations T§4](v0.2/workflowops_spec_technical.md#4-kankan-doctor), [agents T§2.2](v0.2/workflowagents_spec_technical.md#22-keys), [agents T§2.3](v0.2/workflowagents_spec_technical.md#23-types) and [agents T§3.1](v0.2/workflowagents_spec_technical.md#31-cards). It implements the [functional specification](doctor-model-refresh_spec_functional.md), cited below as F§n.

## 1. Doctor integration (F§1, F§2, F§3)

In `doctor.online_checks`, when `fix` is true, call `_refresh_model_catalogs(project: Project) -> List[Check]` after `_repair_lists_and_labels` and before `_setting_cards`. Both early returns of `online_checks` (board version and binding errors) come earlier, so an unconfirmed binding never refreshes. `--no-fix` and `--offline` never reach it. The call holds no project lock, settings construction lock or catalog lock while a harness runs.

`_refresh_model_catalogs` iterates `adapter_types(project.main_checkout)` and calls `model_catalog.refresh_for_doctor(project.main_checkout, harness)` for each. Every harness with an adapter is refreshed, so harnesses offered only on Team Review Agents are covered. A `None` result adds no check. Otherwise it adds one check named `catalog:<harness>`: `OK` with `DOCTOR_CATALOG_REFRESHED` for source `command`, `WARN` with `DOCTOR_CATALOG_FALLBACK` for any other source. A `KankanError` or `ValueError` from loading the adapter, or an `OSError` from the cache writer, gives a `WARN` check for that harness with `DOCTOR_CATALOG_ERROR` and the loop continues. An invalid adapter is already reported as `MANUAL` by the machine checks (`adapter:<harness>`). `WARN` does not affect the exit status, which only `MANUAL` checks change.

`load_adapter` reads the override files and the cache on every call, and the setting card code gets its adapters through `boardsettings.adapters_for`, which calls it each time, so `_setting_cards` sees the refreshed cache. The existing withdrawal and retick rules of [agents T§3.1](v0.2/workflowagents_spec_technical.md#31-cards) then apply unchanged.

Add `models_override_source(main_checkout: Path | None, harness: str) -> Path | None` in `adapters.py`. It walks the same layers as `_models_overridden` (`sources(main_checkout)` in order) and returns the file of the last layer that sets a list, or `None` when the effective entry is not explicit (no layer sets `models`, or a later layer sets `"models": null` or deletes the harness). `models_overridden` becomes `models_override_source(...) is not None`.

In `doctor.project_checks`, after `Project.open` succeeds and before the offline return, add one `WARN` check named `catalog:<harness>` with `DOCTOR_CATALOG_OVERRIDE` for each harness of `adapter_types(main_checkout)` whose override source is not `None`, including adapters without a catalog source. A `KankanError` or `ValueError` while resolving the layers adds no check; the machine checks report the invalid file. Since `refresh_for_doctor` returns `None` for an overridden harness, each harness gets at most one `catalog:<harness>` check per run. The texts and JSON reports use the existing `Check` shape.

Messages in `messages.py`, with the text of F§2 and F§3: `DOCTOR_CATALOG_OVERRIDE` (`{path}`, `{harness}`), `DOCTOR_CATALOG_REFRESHED` (`{harness}`), `DOCTOR_CATALOG_FALLBACK` (`{harness}`, `{fallback}`), `DOCTOR_CATALOG_ERROR` (`{harness}`, `{error}`) and the three fallback phrases `DOCTOR_CATALOG_FROM_CACHE`, `DOCTOR_CATALOG_FROM_FILE` and `DOCTOR_CATALOG_FROM_DEFAULTS`.

## 2. Discovery and publication (F§3)

Add `refresh_for_doctor(main_checkout: Path, harness: str) -> DoctorRefresh | None` to `model_catalog.py`. `DoctorRefresh` is a frozen dataclass with one field, `source: Literal['command', 'kankan-cache', 'file', 'defaults']`. These source values are report-only: the cache keeps its existing `source` values `command`, `file` and `shipped`.

It returns `None`, before starting any process or touching the cache, when `models_overridden(main_checkout, harness)` is true or the adapter has no `models_from.command`. Otherwise:

1. Start one `time.monotonic()` deadline of three seconds (`DOCTOR_CATALOG_SECONDS = 3.0`) for the harness.
2. Run the catalog command with the remaining time, regardless of the cached CLI version, and parse its output with the parser of its protocol (§3).
3. Run `version_command` with the time left. When it is empty, fails, prints undecodable output or no time is left, the version is `''`. An empty version never matches in `refresh`'s same-version shortcut, so the next migration probes again.
4. On a usable command result, publish `{'source': 'command', ...}` and report `command`.
5. Otherwise, when `cached(harness)` is valid with source `command` or `file`, leave it untouched and report `kankan-cache`. A `shipped` entry does not count.
6. Otherwise, when `models_from.file` is set and parses, publish it with source `file` and report `file`.
7. Otherwise publish the shipped list (`_shipped_models`) with source `shipped`, as `refresh` does, and report `defaults`.

Publishing uses the existing `_save`, which writes `~/.cache/kankan/v2/<harness>-models.json` atomically under its lock and keeps a newer observation (`observed_at`) that won a race. Every discovery process has exited before `_save` takes the lock. The probe, parse and file-read helpers are extracted from `refresh` and shared by both functions.

Probe and file failures include `OverflowError` and `RecursionError` from pathological JSON. Make `models_from.file` optional in `_CatalogSource` handling and add an optional `protocol` (`json` by default, or `claude-stream-json`), validated by `load_adapter`. `refresh`, used by migration, keeps its policy (version first, same-version shortcut, its own timeout) but probes only `json` sources and skips a missing `file`. For any other protocol it returns `cached(harness)` when valid, else `{'version': '', 'source': 'shipped', 'models': adapter.models}`, without starting a process or writing the cache. Migration therefore never sends the Claude initialization request: it uses the Claude cache an earlier doctor run left, or the shipped list.

## 3. Claude Code catalog (F§1)

Set Claude's `models_from` in `adapters_default.json` to the protocol `claude-stream-json` and the command below, with no `file`. The first element is the executable, so a user override can name another one. Argument templates are validated with `str.format`, so the JSON of `--settings` is written with doubled braces and every catalog command runs through `adapters.expand`.

Run the command from a new temporary directory, removed afterwards, with stdin, stdout and stderr piped and the user's environment, so it uses the local Claude Code login: `claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence --strict-mcp-config --setting-sources "" --settings '{"disableAllHooks":true}' --tools "" --disable-slash-commands`. Write exactly one newline-terminated line and close stdin:

```json
{"type":"control_request","request_id":"1","request":{"subtype":"initialize"}}
```

Kill the process when the deadline of §2 expires. Never print or log its raw stdout or stderr.

Add `parse_claude_catalog(stdout: str) -> dict[str, ModelDefinition]`. It reads stdout line by line as JSON and takes the first line with `type` `control_response` whose `response.request_id` is `"1"`; `response.subtype` must be `success` and `response.response.models` a list (as captured from Claude Code 2.1.341 in `tests/fixtures/models/claude-2.1.341-init.jsonl`, redacted to those fields). A malformed line before it, a failed or missing matching response, or `models` that is not a list raises `ValueError`, which is a discovery failure. Each entry of `models` gives:

- the ID: `resolvedModel` when present, else `value`. It must fully match `claude-(?P<family>[a-z]+)-(?P<major>\d+)(?:-(?P<minor>\d{1,2}))?(?:-(?P<date>\d{8}))?`; other IDs (such as bare aliases) are skipped. The minor part has at most two digits, so a date is never read as a minor version.
- the model: family, version `major[.minor]`, empty variant and the derived display name. The launch slug is the ID.
- the efforts: `supportedEffortLevels`, lowercased, deduplicated and reversed from Claude Code's low-to-high order. An entry with `supportsEffort: false`, or with missing or empty levels, takes the `efforts` of the same ID in the shipped Claude list (`_shipped_models('claude')`), else `CLAUDE_DEFAULT_EFFORTS = ['max', 'xhigh', 'high', 'medium', 'low']`. An entry with levels that are present but invalid (not strings, blank, or not lowercase letters once lowercased) is skipped. A rejected effort shows up through the existing model checks of [agents T§3.6](v0.2/workflowagents_spec_technical.md#36-model-checks).

When several entries give the same family and version, one is kept: an undated ID over a dated one, else the latest date; for the same ID, an entry whose `value` is the ID itself over an alias, and a named alias over `default`. The result keeps the order of each version's first usable entry. An empty result raises `ValueError`. The result passes through `normalize_models`, which rejects duplicate compact names.

With the shipped Claude list, discovered IDs give the same type names (`claude-opus55-max` for `claude-opus-5-5`), so a selection survives the first refresh whenever Claude Code reports its model and effort.

Claude Code 2.1.341 answered the initialization request and exited in two local trials (0.93 s and 0.65 s). Both responses listed aliases and concrete IDs, and one versioned Haiku entry had no effort metadata. The stream protocol depends on the CLI version, so a changed response shape falls back as in §2.

## 4. Tests

- `tests/test_adapters_v2.py`: `refresh_for_doctor` sources and fallback order with fake subprocesses and a fake monotonic clock, including the deadline shared by the catalog and version commands and a `shipped` cache entry that does not count as `kankan-cache`; override precedence across the three layers (project list, user list, populated cache), an omitted project `models` key and an explicit `null`; `models_override_source`; `parse_claude_catalog` fixtures; the Claude command line and its single input line.
- `tests/test_adapters_v2.py` also covers migration's only catalog call, `refresh` (`migrate.py`): with the shipped Claude adapter (stream protocol, no `file`) it starts no Claude process, raises no `KeyError`, and returns an existing Claude cache.
- `tests/test_doctor.py`: the integration cases of F§3 to F§5 on the fake board.
- `tests/conftest.py`: the test `agents.json` sets Claude's `models_from` to `null`, so no test reaches the real Claude Code; discovery tests opt in with a stub command. Codex keeps its existing stub, which falls back quickly.
