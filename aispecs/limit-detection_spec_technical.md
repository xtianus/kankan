# Usage limits recognized only from the harness's own message — technical specification

Implements [limit-detection F](limit-detection_spec_functional.md). Changes [agents T§5.8](workflowagents_spec_technical.md#58-usage-limits).

## 1. Cause

`adapters.classify` searches each `limit` pattern anywhere in the last `tail_lines` non-blank lines. The Claude Code pattern `(session|weekly|usage|rate)[ -]?limit.{0,30}(reached|exceeded)` matched "its own usage limit was reached" in the agent's prose. `_classify_limit` then found only one `prompt_line` below the match (the composer), fewer than the two that end a stale limit, so the launcher set `limited` (`launcher.track_limit`), and `stalled` was derived from it. The screen was captured on 2026-12-15; the implementation saves it as `tests/fixtures/screens/ready__claude_prose_mentions_limit.txt` (the parametrized fixture test of `tests/test_adapters_v2.py` checks the file name's state, so it is added together with the fix).

## 2. Anchored limit patterns

[false-usage-limits T§1](false-usage-limits_spec_technical.md#1-require-diagnostic-wording) removes the bare monthly spend pattern and keeps shipped prefixes on the diagnostic row.

**Implements F§2.** Each adapter gains `limit_line_prefix`, a regular expression matched at the start of a line; defaults in `adapters_default.json`:

- Claude Code: `^[^\S\r\n]*(?:⎿[^\S\r\n]*)?(?:[^\s.:;!?]+[^\S\r\n]+){0,3}?`
- Codex: `^[^\S\r\n]*(?:■[^\S\r\n]*)?(?:[^\s.:;!?]+[^\S\r\n]+){0,3}?`
- Devin: `^[^\S\r\n]*` (same-row leading whitespace only)
- Antigravity: `^[^\S\r\n]*(?:⚠\uFE0F?[^\S\r\n]*)?` allows same-line whitespace and an optional warning sign with or without U+FE0F. See [agy-quota-notice T§1](agy-quota-notice_spec_technical.md#1-diagnosis-and-existing-fix).

The Claude Code and Codex prefixes allow the harness marker and up to three words without sentence punctuation before the limit wording, so lead-ins such as "Claude usage limit reached" and "Your workspace is out of credits" still match. When the adapter is loaded (`adapters._anchored_limits`), each `limit` pattern `p` is used as `"^" + group(limit_line_prefix) + group(p)`, where a group keeps its expression's meaning: its leading global inline flags such as `(?i)` become the group's scoped flags (`(?i:…)`), so they apply to it alone, and a verbose group ends with a newline so that a trailing comment cannot swallow its closing parenthesis. The leading `^` enforces the line start also for a prefix without its own. A prefix should use only non-capturing groups, since a capture in it would renumber the pattern's numeric backreferences. The gaps of the default patterns (`[^.:;!?\n]{0,N}`, formerly `.{0,N}`) stop at sentence punctuation, so a lead-in word cannot reach a limit wording after a colon; `_FLAGS` already include `re.M`, so `^` anchors at each line. The anchored list is kept in `Adapter.limit_lines` (an ordinary field, so `dataclasses.replace` copies it), while `Adapter.limit` stays the configured list; `classify` and `_classify_limit` look for limits with `_limit_match`, which matches `limit_lines` and returns the configured pattern. Nothing else changes: the stale rule and `limit_reset` in the 8-line window stay. Checked with `classify` on 2026-12-15: every `limit__*` fixture stays `limit`, and the captured screen becomes `ready`. A user override of `limit` in the adapter override file keeps working, since the prefix wraps it; an override may also set `limit_line_prefix` (omitting the key in an override of a shipped harness inherits its shipped prefix; an explicit empty string selects the `^\s*` fallback).

`kankan adapter check` reports the configured pattern that matched, as today (`adapters._limit_match` maps the anchored form back to it).

## 3. Recovery of a false limit

[false-usage-limits T§2](false-usage-limits_spec_technical.md#2-separate-cardless-recovery-from-held-card-and-retirement-tracking) recovers cardless stalls even when limit text remains visible, except when retirement is pending.

**Implements F§2 (last item).** A running launcher returns a cardless `limited` instance to `idle` at its next screen check, clearing an unmarked episode even if the screen still matches a limit; a retirement-marked episode remains stalled until its conversation resumes.

## 4. Tests

- `tests/test_adapters_v2.py` (or the screen-fixture test that walks `tests/fixtures/screens/`): the new fixture classifies as `ready` for Claude Code; all `limit__*` fixtures stay `limit` with unchanged `resume_at`.
- Unit cases of the line rule: `⎿  You've hit your session limit` and `■ You’ve hit your usage limit` match; `  Team review: … its own usage limit was reached` and `● Codex said its usage limit was reached` do not.
- `tests/test_limits.py`: an idle launcher in `limited` from the old rule returns to `idle` on the fixture screen.
- [agents T§5.8](workflowagents_spec_technical.md#58-usage-limits) and `docs/adapter-notes.md` are updated with the line rule on implementation; `kankan/VERSION` is raised.
