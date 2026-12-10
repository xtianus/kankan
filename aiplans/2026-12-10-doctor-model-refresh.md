# Doctor Model Catalog Refresh Implementation Plan

> Use the executing-plans skill to implement the tasks below.

**Goal**: refresh the model lists of Codex and Claude Code whenever `kankan doctor` repairs a v0.2 project.

**Architecture**: add `refresh_for_doctor` beside `refresh` in `model_catalog.py`, sharing its probes and cache writer, and call it from `doctor.online_checks` between list repair and setting card synchronization. Claude Code is read through one stream-json initialization request.

**Tech stack**: Python ≥ 3.10, standard library at runtime, pytest and mypy for verification.

**Spec**: [functional](../aispecs/doctor-model-refresh_spec_functional.md) (F§) and [technical](../aispecs/doctor-model-refresh_spec_technical.md) (T§).

## Global constraints

- Keep harness processes outside project, settings construction and catalog locks.
- Preserve the existing command options and the JSON check shape.
- Put user-facing messages in `kankan/messages.py`, with the texts of F§2 and F§3.
- Keep migration's `refresh` policy: version first, same-version shortcut, no Claude process.
- Increment `kankan/VERSION` in the implementation commit.

## Review focus

- An unchanged CLI version can expose new models (T§2 step 2).
- A failed probe must not replace a usable catalog and withdraw board selections (T§2 steps 5 to 7).
- The version probe runs after the catalog command, so it cannot consume the catalog's time.
- A project model list wins even when the user list and a populated cache disagree.
- Migration with the new Claude adapter (no `file`, stream protocol) must neither spawn Claude nor raise `KeyError`.
- Withdrawn selections follow the existing retick and validation rules. A Claude model reported without efforts (Haiku) keeps its shipped efforts, or gets the five default efforts, rather than being withdrawn (F§1).

### Task 1: Bounded catalog refresh and the Claude parser

Files: `kankan/model_catalog.py`, `kankan/adapters.py`, `kankan/adapters_default.json`, `tests/conftest.py`, `tests/test_adapters_v2.py`, `tests/test_migrate.py`.

- [ ] First, set Claude's `models_from` to `null` in the test `agents.json` of `tests/conftest.py`, so that no existing fix-mode doctor test starts the real Claude Code once the shipped adapter has a catalog command. Discovery tests opt in with stub commands.

- [ ] Add `refresh_for_doctor` cases: a same-version catalog changing from fixture A to fixture B loads B; an overridden harness and an adapter without a catalog command return `None` without starting a process.
- [ ] Add a precedence case with three different lists in the cache, the user file and the project's `kankan.tune/agents.json`: the project list wins in full, no process starts, and the cache stays byte for byte unchanged. Cover an omitted project `models` key and an explicit `null`. Test `models_override_source` for the project, user and cleared cases.
- [ ] Add fallback cases with a fake monotonic clock and subprocess: the catalog command gets the full three seconds and the version command only the remainder, with `''` stamped when none is left; a timeout or invalid output keeps a valid `command`/`file` cache byte for byte (`kankan-cache`); a `shipped` cache entry is not kept and the Codex file is published instead (`file`); with both unusable, a `shipped` entry is written (`defaults`).
- [ ] Add Claude stream fixtures for `parse_claude_catalog`: `default` and `opus` resolving to `claude-opus-5-5` give one Opus 5.5 entry, `max` first and `low` last, named `claude-opus55-max` like the shipped list, with field paths taken from a captured real initialization response; explicit entries over aliases, named aliases over `default`; dated and undated IDs; a two-digit minor against a date; non-matching IDs skipped; missing effort metadata and `supportsEffort: false` taking the shipped list's efforts for a known ID (Haiku 5.5) and the five default efforts for an unknown one; malformed lines, a mismatched or failed response and an empty usable result.
- [ ] Stub the Claude subprocess to assert the flags of T§3, a fresh temporary working directory, exactly one input line, no user message and the remaining deadline; valid output populates the Claude cache.
- [ ] In `tests/test_migrate.py`, assert a version-1 migration with the shipped Claude adapter starts no Claude process, raises no `KeyError` and uses an existing Claude cache. Update the existing static-Claude adapter test to use a static adapter fixture.
- [ ] Run `.venv/bin/python -m pytest -q tests/test_adapters_v2.py tests/test_migrate.py` and confirm the new cases fail.
- [ ] Extract the subprocess, parse and file helpers from `refresh`. Add the `protocol` field and the optional `file` to the catalog source and its validation. Restrict `refresh` to `json` sources as in T§2.
- [ ] Implement `models_override_source` and reduce `models_overridden` to it.
- [ ] Implement `refresh_for_doctor` and `DoctorRefresh` as in T§2, and `parse_claude_catalog` with the command runner as in T§3. Set Claude's `models_from` in `adapters_default.json`.
- [ ] Rerun the two test files and confirm that all cases pass, including the existing migration cache and fallback cases.

### Task 2: Doctor wiring and the board result

Files: `kankan/doctor.py`, `kankan/messages.py`, `tests/test_doctor.py`, `docs/user-manual.md`, `aiknowledge/boardsettings.md`, both feature specifications, `kankan/VERSION`.

- [ ] Add a fake-board doctor test with a catalog adapter and a stub subprocess: starting from an old selection and a still-offered seed, the same run adds the new combination, reticks the seed, deletes the withdrawn item and reports `catalog:<harness>`. Cover both the selection and the seed withdrawn, leaving the checklist without a tick.
- [ ] Add cases: no refresh under `--no-fix`, `--offline` and an unconfirmed binding; a fallback warning or a cache write error for one harness leaves the other harnesses and the remaining repairs running and the exit status unchanged; a harness offered only on Team Review Agents is refreshed.
- [ ] Test that a project list gives exactly one `catalog:<harness>` warning with the project path, in text and JSON, in normal, report-only and offline runs. Cover a user-only list and an adapter without a catalog command. Assert the exit status and the cache are unchanged.
- [ ] Run `.venv/bin/python -m pytest -q tests/test_doctor.py` and confirm the new cases fail.
- [ ] Implement `_refresh_model_catalogs`, its call in `online_checks` and the override warning in `project_checks` as in T§1, with the messages.
- [ ] Update the user manual's doctor and adapter sections (both catalog sources, the hand-set list warning, the fallback order). Add the doctor refresh and the Claude source to `aiknowledge/boardsettings.md`. Increment `kankan/VERSION` and remove the "(not implemented)" marks from both feature specifications.
- [ ] Rerun `tests/test_doctor.py` and `tests/test_phase_settings.py`, then `.venv/bin/mypy` and `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`; both must exit 0.
- [ ] With the candidate installed as in [developer manual §3.6](../docs/developer-manual.md#36-replace-an-installed-kankan-for-a-live-run), run `kankan doctor` once in a bound scratch project with real Claude Code and Codex. Record the Claude Code version, the `catalog:` lines and the resulting checklists; a parse failure here means the fixtures no longer match the CLI.
- [ ] Check the documentation against the implementation and make one implementation commit.
