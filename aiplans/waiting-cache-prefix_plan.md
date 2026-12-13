# Waiting Cache Prefix Fix Implementation Plan

Implement the [technical specification](../aispecs/waiting-cache-prefix_spec_technical.md). The card’s behavior is already covered by the [v0.2 title-prefix specification](../aispecs/v0.2/workflow_spec_functional.md#46-card-title-prefix).

Plan check against `kankan-agents` at `d9fae9a`: the integration branch gained `kankan up` progress and short syntax (`agents_up.py`, `cli.py`, `settings_setup.py`, `messages.py`). It does not change `kankan/launcher.py`, the tests below, `aiknowledge/architecture.md` or the prompt-cache sections, so the steps stand. Its `kankan/VERSION` is `0.2.13`: synchronize with the integration branch before implementing, and increment from that value.

## 1. Reproduce the waiting and expiry sequence

- In `tests/test_suspension.py`, configure a Codex type in the project and create a launcher with `harness="codex"` and that `agent_type`. Use the type from the launcher’s lease in the existing card setup helper. Give the launcher a fake `status_channel` that successfully opens a period and drains queued `agentstatus.Event` objects stamped with `clock.monotonic()`. Assert that the status configuration is present and the prompt confirmation period opens and closes before signaling `waiting`.
- Extend `virtual_time` locally by patching `time.time` with the same offset used by the monotonic fixture. Drive `Launcher.step` with a working screen. Write a task-scoped `waiting` signal, keep the screen working for that poll, and assert `waiting_human`, a null `turn_ended_at` and a white prefix. On a poll before the next scheduled board check, show ready and assert that the timestamp and green prefix appear. Keep the screen ready, advance time by the configured cache lifetime plus `wait_poll_seconds`, and run a single normal step. Assert that the prefix becomes white and the recorded turn end stays fixed.
- Cover a `ready` event in `waiting_human` with an active status period and a working screen. Verify that it persists the event’s wall timestamp and immediately refreshes the prefix. Cover delivery closing a listener in a poll that sees working-to-ready, using an event timestamp earlier than the poll time to distinguish the two. Verify that the same poll uses the screen when the listener closes without a ready event. Demonstrate that the Codex regressions fail before the launcher change.
- In the existing Claude Code prefix test in `tests/test_suspension.py`, assert the no-channel screen path records the turn end and produces green after waiting without an exact reading. Add a case with a current-process exact reading whose expiry is earlier than the estimate. Assert green before the reported expiry and white after it on a scheduled board check while the estimate would still be warm. In `tests/test_question_cards.py`, check that an existing answer-and-wait scenario records the turn end when the screen becomes ready.

## 2. Implement turn recording

- In `kankan/launcher.py`, route the status and screen paths through a single turn-end recorder with the state eligibility, per-step precedence flag and post-update refresh specified in [technical §2–3](../aispecs/waiting-cache-prefix_spec_technical.md#2-turn-completion). Use `status_listening` for the screen fallback. Keep the existing question-card screen check independent of that condition and ahead of the screen recorder. Reset `last_cls` in `spawn_agent` alongside the restart bookkeeping.
- Keep the existing `board_check` expiry cadence. Use the regression to verify that it runs during a steady wait without member input.

## 3. Document and verify

- Add a short prompt-cache entry to `aiknowledge/architecture.md` explaining `turn_ended_at`, the sources of turn completion and the waiting-card expiry refresh. The knowledge base currently describes Codex’s bounded status periods and has no `turn_ended_at` entry. The implemented v0.2 sections and the existing board requirements already cover the behavior this fix restores.
- Increment `kankan/VERSION` in the implementation commit.
- Run `.venv/bin/python -m pytest -q tests/test_suspension.py tests/test_cache_note.py tests/test_launcher_delivery.py tests/test_launcher_process.py tests/test_question_cards.py`. Run `.venv/bin/mypy`, then `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- `kankan/launcher.py`
- `tests/test_suspension.py`
- `tests/test_question_cards.py`
- `aiknowledge/architecture.md`
- `kankan/VERSION`
- `aispecs/waiting-cache-prefix_spec_technical.md`
