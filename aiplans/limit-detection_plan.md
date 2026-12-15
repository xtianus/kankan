# Usage-limit detection — implementation plan

[Limit detection functional specification](../aispecs/limit-detection_spec_functional.md) · [Limit detection technical specification](../aispecs/limit-detection_spec_technical.md) · Card `ij4OU0Bi`

Based on `kankan-agents` at `e1e25a9` (revised from `da34064`: the overlap-wait changes merged since do not touch adapters, limits or the launcher; `kankan/VERSION` is `0.2.39` there).

## 1. Capture the regression

- Add the December 15 Claude Code capture as `tests/fixtures/screens/ready__claude_prose_mentions_limit.txt`. The saved file is `/tmp/claude-1001/s/459193986139/scratchpad/ready__claude_prose_mentions_limit.txt`. Review it before committing and redact unrelated conversation details while preserving the trigger's position on the line, screen layout and single composer below it. The fixture sweep in `tests/test_adapters_v2.py` infers the expected classification and harness from the filename. Confirm the fixture exposes the false limit before applying the fix.
- With a fixed clock and timezone, record the current `resume_at` for every `limit__*` fixture and assert those values after the change. Include the real Codex capture with a wrapped reset time above the padded composer. Keep the existing stale-limit cases for a ready or working screen and the fresh second limit after a resume.

## 2. Anchor the patterns when loading an adapter

- Add the two `limit_line_prefix` defaults from [limit detection T§2](../aispecs/limit-detection_spec_technical.md#2-anchored-limit-patterns) to `kankan/adapters_default.json`. In `kankan/adapters.py`, use the merged prefix to wrap each merged `limit` pattern once in `load_adapter`, before pattern validation. Use the whitespace-only anchor for an empty prefix or an adapter with the key absent. Validate the prefix as a regex string and route malformed regexes through the existing configuration-error handling. Preserve alternation precedence and compatibility with leading global inline flags in a valid override when composing the expressions.
- Reuse the resulting list in the initial tail scan and the search for the latest matching row. Leave the existing freshness checks and eight-line reset window in place. The existing `adapter check` path uses the same loader and still reports the matching pattern.
- In `tests/test_adapters_v2.py`, cover both harness markers, bare wording, and lead-ins of up to three words. Reject a four-word lead-in, prose after sentence punctuation and the agent bullet example in limit detection T§4. Exercise a custom `limit` through the real override loader, including an alternate branch, a custom prefix, the empty prefix and invalid configuration.

## 3. Verify recovery through the launcher and dispatcher

- In `tests/test_limits.py`, use the fake tmux launcher with no task, seeded in `limited` with `prev_state = "idle"`. Show the captured screen and run one normal launcher poll. Assert that the public and launcher states both return to `idle` and that the poll sends neither a prompt nor keys.
- Queue a card in another phase where the dispatcher can start Claude Code. Verify it stays queued while the idle launcher is marked `limited` and the dispatcher can start a Claude Code instance for it after recovery. Keep the existing genuine-limit coverage for the `Resume` label, stale messages and harness-wide blocking. The existing launcher and dispatcher paths handle this recovery.

## 4. Document and verify

- Update [agents T§5.8](../aispecs/workflowagents_spec_technical.md#58-usage-limits) and [adapter notes](../docs/adapter-notes.md) with the line rule. Describe the prefix override and distinguish the real Codex limit capture from the synthetic Claude Code limit fixtures. Remove “(not implemented)” from the feature specification titles once implemented and increment `kankan/VERSION` in the runtime commit.
- Check the saved regression screen with `kankan adapter check tests/fixtures/screens/ready__claude_prose_mentions_limit.txt --harness claude --json` using the updated checkout. Expect `ready` and no reset time. Run `.venv/bin/mypy` and the full suite with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- `aiplans/limit-detection_plan.md`
- `aispecs/limit-detection_spec_functional.md`
- `aispecs/limit-detection_spec_technical.md`
- `aispecs/workflowagents_spec_technical.md`
- `docs/adapter-notes.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `tests/fixtures/screens/ready__claude_prose_mentions_limit.txt`
- `tests/test_adapters_v2.py`
- `tests/test_limits.py`
