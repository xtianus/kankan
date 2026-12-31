# Antigravity quota dialog — technical specification

This bug fix implements the [Inspector card](https://trello.com/c/7hfdDSA7) and amends [agy-harness T§1–2](agy-harness_spec_technical.md#1-evidence) and [agents T§5.8](workflowagents_spec_technical.md#58-usage-limits). The existing behavior is specified in [agy-harness F§10](agy-harness_spec_functional.md#10-login-usage-limits-and-the-agents-screen) and [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances).

## 1. Captured screen

The capture has a warning above the composer (`⚠ You've reached your Google AI Pro quota limit. Resets 10:16 PM.`), a `Quota limit reached  (Google AI Pro)` heading between the composer and the selected `> Upgrade to AI Ultra` row, and an indented `Wait until quota resets 10:16 PM` row below the menu options. Before the fix, `classify` returned `unknown` on the capture. The old prefix excluded the warning marker, and neither the heading nor the menu's reset row matched a limit pattern. The shipped adapter now returns `limit` with the next local 22:16 reset and zero prior resumes.

## 2. Shipped `agy` adapter

In `kankan/adapters_default.json`, extend the `agy` entry as follows.

- `limit_line_prefix` accepts leading horizontal whitespace and an optional U+26A0 warning sign, optionally followed by U+FE0F and horizontal whitespace. Keep the prefix on the diagnostic row and use the existing line anchoring from [limit-detection T§2](limit-detection_spec_technical.md#2-anchored-limit-patterns). This recognizes the warning when it remains visible without the menu.
- Add `quota` to both `(session|weekly|usage|rate)` alternatives around `reached|exceeded`, preserving the existing gaps and punctuation guards. The quota heading separates the composer from the selected menu row. `_resumes_above` sees at most one prompt-shaped line between any pair of these diagnostics and returns `0` for the recorded episode.
- Match `Wait until quota resets` at the start of the indented menu row, immediately followed by a clock time such as `10:16 PM` or by a date and time in the formats supported by `parse_resume`. Require a complete clock with valid hour and minute ranges, or a valid 12-hour clock without minutes when an AM/PM suffix is present. For a month date, accept recognized month abbreviations and full names. Keep the phrase and time on the same row. The pattern must also match when `limit_reset_text` searches the joined diagnostic and following rows. In particular, a line-end anchor that only works on the isolated row would drop the reset during extraction.

`_classify_limit` uses the latest matching row. The warning has two prompt-shaped lines below it in the capture, so the existing stale-limit rule would discard it on its own. The menu's reset row has neither prompt below it and gives `limit_reset_text` the reset directly. From the quota heading, the menu row falls outside the eight-row reset window. With the existing `agy.limit_reset` patterns, `parse_resume` interprets the stated reset in the supplied or server timezone and rolls an elapsed clock time to the next day.

The change is confined to the shipped `agy` rules. Reuse the shared freshness, reset and reassignment logic ([limit-reassign T§1](limit-reassign_spec_technical.md#1-state-and-offer)). Keep `known` empty for the quota menu so the launcher handles it through `track_limit` and the existing held-card poll without sending input to the selected upgrade option. The board effects use the existing `Resume` label and `User Commands` reassignment item.

## 3. Regression coverage

Use the Inspector attachment for `tests/fixtures/screens/limit__agy_quota_dialog.txt`. Omit the attachment wrapper and the `Error ID` row. Preserve the warning, composer, heading, all menu rows and footer in their captured order, including indentation and the selected option marker. Keep the menu-closed shape in a separate synthetic test until a live capture is available.

In `tests/test_adapters_v2.py`, use `load_adapter(None, "agy")` with the shipped defaults, `tail_lines=30`, a fixed `now` and an explicit timezone. Check `limit`, the next local `22:16` and `limit_resumes == 0` on the saved screen, before and after the day's reset time. Check the warning alone with one `>` composer row and `? for shortcuts`, including the variation selector form. Append `> resume` above the composer to check `ready`, and include `Generating...` below the old warning to check `working`. Cover mid-line quota prose and a `Wait until quota resets` line with prose in place of a reset time. Keep the existing Antigravity ready, working and trust cases and the other harnesses' limit cases.

In `tests/test_limit_reassign.py`, use an in-process `agy` launcher, fake tmux and fake board with an active analysis assignment outside closeout and without the board's `HOLD` label. Feed the same fixture through the real classifier and launcher polls with a fixed clock. Check the internal `limited` and published `stalled` states, the exact `Resume` label in server local time, one unticked `Reassign to another agent` item, and the absence of an `Error` label. Check both direct key sends and pastes, including raw `send-keys`. Keep the capture on screen until the reassignment poll has run and the unknown-screen timeout would have elapsed.
