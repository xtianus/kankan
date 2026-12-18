# Codex model checks — technical specification

Implements the [functional specification](codex-model-checks_spec_functional.md). It amends [agents T§3.6](workflowagents_spec_technical.md#36-model-checks) and [operations T§4](workflowops_spec_technical.md#4-kankan-doctor). It reuses the [Claude model-check amendment](claude-model-checks_spec_technical.md) without changing it.

## 1. Why the change is mostly configuration

**Implements F§1, F§2.** The sorting of check results in [claude-model-checks T§1–T§3](claude-model-checks_spec_technical.md) already works for any harness: `modelcheck.classify`, `boardsettings._probe` and `record_checks`, `limit_episodes`, `limit_blocks`, and the messages `MODEL_CHECK_LIMIT_ALERT` and `STATUS_MODEL_CHECK_LIMIT`. Whether it applies depends only on the adapter. `_probe` uses it when `model_rejected` is not empty. The Codex entry in `kankan/adapters_default.json` has no `model_rejected`, so it falls back to the old reading: any failed exit counts as `rejected`, and its message is the output tail. The old rejection check in `boardsettings.py`, which looks for `adapter.model_rejected`, `status == "rejected"` and a format other than `RESULT_FORMAT`, also covers Codex once the key is set. So F§3 needs no new code for the fresh check. One fix was needed to cancel a rejection comment that is still queued: `boardsettings._record_probes` derived the comment's op-id from the probe in insertion order, while `board-settings.json` is saved with sorted keys, so a probe read back never matched the queued comment. `_rejection_id` derives the id from the probe with sorted keys (it holds for Claude too).

Measured on 2026-12-17 with codex-cli 0.178.0 and the shipped `model_check` template:

| Case | Last lines of the output | Exit |
|---|---|---|
| usage limit | `ERROR: You’ve hit your usage limit. Upgrade to Pro (…), visit … or try again at Dec 19th, 2026 9:01 AM.` (twice) | 1 |
| unknown model | `warning: Model metadata for `<m>` not found. …`, then `ERROR: The '<m>' model is not supported when using Codex with a ChatGPT account.` (twice) | 1 |
| logged out (empty `CODEX_HOME`) | `Error: Not logged in. Run `codex login` or set CODEX_API_KEY.` | 1 |
| `codex login status`, logged out | `Not logged in` | 1 |

The usage-limit case was checked with the current `classify` and a Codex adapter given a `model_rejected` pattern. `probe_text` strips the `ERROR:` label, and the existing Codex `limit` patterns match the line through `limit_line_prefix`. `parse_resume` reads the reset as 2026-12-19 09:01 local time. The result is a `limit` with cause `usage limit`, not `rejected`. The unknown-model line gives a rejection because it names the model.

## 2. Adapter changes

**Implements F§2.1–F§2.3.** In the Codex entry of `kankan/adapters_default.json`:

- `model_rejected`: `["model is not supported"]`. The current rule still applies: a rejection line must also name the selected model or effort, which this line does (`'<m>'`). No effort pattern until an observed form exists (F§5).
- `limit_causes`: leave empty. Codex states no more specific cause than the generic usage limit, so `classify` uses its default label `usage limit`. Add pairs only for wordings that have been observed.
- `logged_out`: add `not logged in\. run .?codex login`. Keep it this specific, because `logged_out` also runs on the screens of interactive Codex agents, and a bare `not logged in` could match ordinary text there. `classify` reports an auth diagnostic only when `confirm_logged_out` agrees (claude-model-checks T§1).
- `login_check_out`: `["^\\s*not logged in"]`. This matches the failed `codex login status` output above, so that only a definite logout leads to `login.mark_out`, as for Claude.

`login_check_confirms` stays `false`. It governs only the screens of interactive agents, where the `logged_out_layout` decides. The probe path calls `confirm_logged_out` whenever `classify` reports an auth diagnostic, whatever that flag says, and runs `codex login status` in the check's sandbox (`CODEX_HOME` holds only the linked `auth.json`). `codex login status` reads only the local credentials ([adapter notes](../docs/adapter-notes.md#login-checks-login_check-used-by-kankan-doctor)), so a revoked or expired token that Codex reports with one of its existing `logged_out` patterns is not confirmed. That check gives `failed` and is retried. This is an accepted limitation: such a logout is still detected on the screens of the interactive agents.

The new `logged_out` pattern also reaches `adapters.partner_failure`. `partner_failure` is consulted only for a failed exit: a fast refused fork and the final `failed` result in `partners.py`. A Codex partner run that fails with `Not logged in. Run codex login …` is recorded with failure `logged_out` rather than `exit`, so `FAILURES_EXCLUDING` leaves that type out for the rest of the task as `logged out` (F§2, last paragraph). A fast fork failure with that message is no longer retried as a brief, as for the other logout messages. The interactive classifier (`adapters._logged_out`) still needs every `logged_out_layout` pattern for Codex, so the new pattern cannot turn an agent's ordinary screen into a logout.

Users with an adapter override in `.kankan/adapters.json` pick up these defaults through the usual merge. An override that sets one of these keys keeps its own value.

Increment `kankan/VERSION`. The board's requirements do not change, so `aispecs/kanban_requirements.md` stays as it is.

## 3. Specification and knowledge updates

**Implements F§2.** Once this is implemented, add a link to this amendment next to the Claude amendment's in agents F§4.5 and T§3.6 (and the T§1 adapter-key table), operations F§4 and T§4. Add the four measured outputs of §1 to the "Model check outputs" section of `docs/adapter-notes.md`. Rewrite the references to "Claude" in the agents T§3.6 / F§4.5 cross-reference and in `aiknowledge/boardsettings.md` ("for an adapter with `model_rejected` (Claude)") so that they cover both harnesses. Then drop the "(not implemented)" mark.

## 4. Tests

**Implements F§4.**

- Unit tests for `modelcheck.classify` with the shipped Codex adapter (load it with `load_adapter(None, "codex")`) on the three measured outputs: a limit with a reset on 2026-12-19 09:01 local time (fixed `now`); a rejection naming the model; and an auth diagnostic. Also check that the limit line counts as a limit even though `limit_line_prefix` does not accept `ERROR:` on its own.
- Probe-path tests through `boardsettings._probe`, with the fake Codex harness printing each output and exiting with 1. Expect `limit`, `rejected`, `logged_out` (fake `login_check` failing with `Not logged in`) and `failed` (unrecognised output). These cover F§4 tests 1–4.
- Migration test: a cache entry for Codex with status `rejected` and no `format` marker, plus an `Error` label owned by kankan on the card. Expect a fresh check, the label removed and the ticks kept (F§4 test 5).
- Doctor: `_check_lines` shows `usage limit` and `logged out` for Codex results, without any new message.
- A check that interactive Codex screens with "not logged in" in ordinary text are not read as logged out by the new `logged_out` pattern.
- `tests/fakes/fake_agent.py` answers `codex login status` (the arguments `login` and `status`): it prints `Logged in using ChatGPT` and exits 0, or prints `Not logged in` and exits 1, following the scenario's `logged_in` key. Its `auth_calls` counter records the call as it does for `claude auth status`.
- `test_codex_keeps_its_reading_of_a_failed_check` in `tests/test_model_check_limits.py` asserts the old reading. It is replaced by the probe-path tests above.
- `partner_failure` with the Codex adapter reads `Error: Not logged in. Run `codex login` …` as `logged_out`.
- No live account and no paid probe.
