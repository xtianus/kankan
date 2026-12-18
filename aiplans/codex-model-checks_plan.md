# Codex model checks — implementation plan

Implements [codex-model-checks F](../aispecs/codex-model-checks_spec_functional.md) and [T](../aispecs/codex-model-checks_spec_technical.md). The classification code (`modelcheck.classify`, `boardsettings._probe`, `record_checks`, limit episodes, the rejection migration in `boardsettings._result`) already works for any adapter with `model_rejected`. The change is configuration, one test fake and tests. No new runtime code is expected. If a step shows that runtime code is needed, stop and say why in a card note before changing it.

Checked against `kankan-agents` at ae728c6 (2026-12-18): the integration branch has not moved since the analysis, the Codex entry still lacks `model_rejected`, `login_check_out` and `limit_causes`, and the fake answers only `claude auth status`. The plan stands unchanged.

Preparation: build the worktree's own `.venv` before running tests (the borrowed main venv breaks `tests/test_build.py`).

## Step 1 — Codex adapter entry (T§2)

In the `codex` entry of `kankan/adapters_default.json`:

- add `"model_rejected": ["model is not supported"]`;
- append `"not logged in\\. run .?codex login"` to `logged_out`;
- add `"login_check_out": ["^\\s*not logged in"]`;
- leave `limit_causes` unset and `login_check_confirms` `false`.

Increment `kankan/VERSION` (0.2.70 → 0.2.71, or the next free number after merging the integration branch). `aispecs/kanban_requirements.md` does not change.

Tests: `tests/test_adapters_v2.py` and the adapter validation tests still pass (the shipped adapter loads; the fixture screens of interactive Codex agents keep their classification).

## Step 2 — Fake `codex login status` (T§4)

In `tests/fakes/fake_agent.py`, before the one-shot (`-p`/`exec`) branch, answer the arguments `login` and `status`. Print `Logged in using ChatGPT` and exit 0 when the scenario's `logged_in` key is true (the default). Otherwise print `Not logged in` and exit 1. Record the call in `auth_calls` as the `claude auth status` branch does. Make sure `codex login --device-auth` and other `login` invocations are not caught by this branch.

## Step 3 — Classification unit tests (T§4, F§4 tests 1–3)

New file `tests/test_codex_model_checks.py`. It holds the three measured outputs of T§1 as constants (the usage limit printed twice, the unknown model with its metadata warning, and `Error: Not logged in. Run `codex login` or set CODEX_API_KEY.`). It loads the shipped adapter with `load_adapter(None, "codex")` and checks:

- the limit: `cause == "usage limit"`, `reset` on 2026-12-19 09:01 local time (fixed `now` before it), no auth and no rejection;
- the `ERROR:` label alone is not a word for `limit_line_prefix`: the raw line is not a limit line for the screen classifier, yet `classify` reads it as a limit (through `probe_text`);
- the unknown model: a rejection naming the model; the same output checked for another model gives no rejection; the metadata warning alone gives no rejection;
- the logout: `auth` is true;
- `partner_failure(codex, logout_output) == "logged_out"`;
- interactive screens: a Codex ready screen whose agent text contains "not logged in. run codex login" is not classified `logged_out` by `adapters.classify` (the `logged_out_layout` still decides).

## Step 4 — Probe-path and board tests (T§4, F§4 tests 1–5)

In the same file, reusing the helpers of `tests/test_model_check_limits.py` and `tests/test_phase_settings.py` (`up`, `judge`, `card`, `has_error`, `kankan_comments`, `write_user_adapters`, `retry_interval_passes`). The Codex user override sets only the fake's `version_command` and a `model_check` stand-in, and the scenario file is keyed `codex`:

The probe path calls `classify` with the real clock, and a reset that is not ahead is dropped. The probe-path limit output therefore builds its `try again at <date>` from the current time (for example tomorrow at 09:01, in Codex's `Dec 19th, 2026 9:01 AM` format). The literal measured date stays only in the fixed-`now` unit test of Step 3, compared in local time.

1. Limit: `run_checks` gives `limit` for the Codex type, Claude stays `ok`; `limit_blocks` holds Codex only; one `model_check_limit` alert on the Alerts card; no rejection comment and no `Error`; after the reset (`retry_interval_passes`) a passing check gives `ok` and the block clears; the ticks are unchanged.
2. Rejection: an unknown-model output gives `rejected`; after `judge`, the setting card has the rejection comment and `Error`.
3. Logout: the logout output, the fake `login status` failing (`logged_in: false`) → `logged_out` and `login.out` lists `codex`; with `logged_in: true` → `failed`, retried after the interval.
4. Other failure: an unrecognised output with exit 1 → `failed`, no comment and no `Error`, retried.
5. Migration: write a cache entry for the Codex type with status `rejected` and no `format` (as the old reading stored it), plus the `Error` label and pending comment kankan added for it. `check_status` reports `needed`; a passing check removes the label and cancels the comment; the ticks stay. A Codex `ok` entry without `format` stays valid.

The other tests that mention Codex results (`tests/test_phase_settings.py` with a Codex probe exiting 0, and `tests/test_teamreview.py` and `tests/test_partners.py`, which monkeypatch `check_status`) do not depend on the old reading. Remove `test_codex_keeps_its_reading_of_a_failed_check` from `tests/test_model_check_limits.py` (it asserts the old reading).

## Step 5 — Doctor (T§4)

Test that `doctor._check_lines` shows `model check: usage limit` (with "kankan checks again later: nothing to do") and `model check: logged out` for Codex results, with the existing messages. No message changes.

## Step 6 — Specification, notes and knowledge (T§3)

- Add a link to the Codex amendment next to the Claude amendment's in agents F§4.5 and T§3.6, the adapter-key table of agents T§1, operations F§4 and T§4.
- Add the four measured Codex outputs (codex-cli 0.178.0) to the "Model check outputs" section of `docs/adapter-notes.md`.
- `aiknowledge/boardsettings.md`: "for an adapter with `model_rejected` (Claude and Codex)", "a classified `rejected` without it is checked again".
- Drop "(not implemented)" from both titles of the Codex amendment.

## Step 7 — Verification

`.venv/bin/mypy` exits 0. Run the full suite in parallel (`setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`).

## Affected files

- `kankan/adapters_default.json`
- `kankan/boardsettings.py` (found in implementation: the op-id of a queued rejection comment did not survive the sorted save of `board-settings.json`, so F§3 could not cancel it; see technical §1)
- `kankan/VERSION`
- `tests/fakes/fake_agent.py`
- `tests/test_codex_model_checks.py`
- `tests/test_model_check_limits.py`
- `docs/adapter-notes.md`
- `aispecs/codex-model-checks_spec_functional.md`
- `aispecs/codex-model-checks_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `aiknowledge/boardsettings.md`
