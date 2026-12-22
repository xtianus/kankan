# Confirming what Devin received: technical specification

Implements [devin-echo F§§2–5](devin-echo_spec_functional.md). It replaces, in [devin-delivery T§2](devin-delivery_spec_technical.md#2-delivery-state-and-retry-ordering), the rule that an echo needs attributable line breaks and the rule that later writes require a matching submitted echo. The rest of devin-delivery stays in force, in particular the attribution of an unsent draft (T§1), the retry and the release of an unsent assignment (T§3).

## 1. Evidence

**Incident.** `review-devin-1`, card `VDwzDFBZ`, 2026-12-22, UTC: `pane_write` 10:21:48, `write_unconfirmed` and `delivery_failed` 10:22:04, `prompt_delivered` 10:22:15, label cleared 10:22:16. At 10:22:04 the composer was empty and showed the working placeholder, so `devindelivery.check` failed the delivery with the "inspect" text. The confirmation at 10:22:15 came from task activity, the fallback that `evidence` allows only for a fresh initial prompt. `impl-devin-1` failed in the same way at 09:53:17 and recovered at 09:53:20.

**Cause.** `_DEVIN_ECHO` accepts only `│` (U+2502), and `_matches_devin_echo` requires the rows to equal the text. Devin updated itself from `3000.17.27` to `3000.18.2 (b22fc24837bd)` on 2026-12-21. The new build marks each row with `┃` (U+2503) and ends the first row with the local time:

    ┃ Reply with OK and do not use tools.                                     11:34
    ┃ Second line marker.
    ┃
    ┃     indented line

**Bench.** Private tmux servers, free model `swe-2-1-medium`, 143×44 and 80×24, seven prompts each (one line, several lines with a blank and an indented one, wrapped, wrapped with an unbroken run wider than the pane, two near the right margin, one ending in a time). Devin took all 14 and the current code confirmed none. Reading the new mark and removing the time confirms 7 of them. Comparing without whitespace as well confirms all 14.

- The time is on the first row only, right-aligned, and that row ends one column before the pane's edge. The first row therefore wraps earlier than the others: at 143 columns a text of 135 characters wrapped and one of 131 did not. A long run without spaces is broken with no separator.
- A blank line is a row with the mark alone.
- The binary contains only the time format `%H:%M`.
- The composer, its placeholders, the rules and the footer still match `devin_composer`: a one-line and a multi-line unsent draft are both `draft`. After `/clear` the transcript stays in the scrollback and the new echo is appended to it.
- `last_submitted_prompt` returns `None` on a working 3000.18.2 screen, so a typed `resume` is not recognized.
- `paste-buffer` and `send-keys` leave tmux `session_activity` unchanged, so it shows only what a person does in an attached terminal.

## 2. Reading the echo

In `kankan/adapters.py`:

- `_DEVIN_ECHO` accepts `│` or `┃` followed by a space or the end of the row.
- A helper returns the text of an echo row without the mark. From the first row of a block marked `┃` it also removes one trailing time when present: at least two spaces, one or two digits, a colon, two digits, end of row. Only one is removed, so a text that itself ends in a time keeps its own. Rows marked `│` never lose anything.
- `_matches_devin_echo` joins the consecutive echo rows and compares them with the expected text after removing all whitespace from both. The displayed time is never compared, so it cannot stand in for a time that a member deleted from the text. An expected text with no visible character never matches. It no longer needs the pane width.
- `devin_new_echo` keeps the geometry check, the overlap with the previous capture, the unique anchor and the restriction to the appended region. These establish that the echo is new.
- `_devin_hard_breaks` and `_devin_display_width` stay for `devin_composer` only. A draft match authorizes a key press or the release of the card, so it keeps the strict rule. An echo match authorizes neither (`retire_unsent` uses it only to refuse a release): the worst outcome is confirming the same words with other spacing.

`forward.uncertain_echo` uses the same function and gets both changes. It does not get the rule of §3: after a restart the ordinary resume prompt makes the new pane work, so work says nothing about the held forward.

## 3. Confirmation from a working composer

Add `devin_working_composer(screen)` to `adapters.py`: true when the bottom composer, recognized with the checks of `devin_composer`, is empty, shows the working placeholder `guide devin while it works` and ends the screen: below its footer there are only empty rows and at most one row of remaining usage (`Pro · 60% remaining`). Any other row there means that the box is an old one above controls kankan does not know, so it confirms nothing. The input mark and both rules of the composer are recognized only at column 0: Devin indents the continuation rows of a draft by two spaces, so a screen excerpt pasted into a draft is never taken for the composer around it. `devin_composer` and the transcript of `devin_new_echo` use the same patterns. `devin_composer` keeps its results and does not check what follows the footer: its callers compare them with `empty`, and an `unknown` here would leave an unconfirmed delivery without its report.

`devindelivery.evidence` returns `confirmed` also when all of these hold:

- the existing guards pass (same task, pane and process, delivery not retired, screen state in the accepted list);
- `devin_working_composer(launcher.last_screen)` is true;
- `operator_input(launcher, delivery["sent_at"])` is false. An unavailable activity reading counts as input, as today;
- the delivery has no `board_keys`. `Launcher.send_user_key` records it on the pending Devin delivery before it sends a key of a `keys:` comment, because `send-keys` leaves the session activity unchanged. It blocks only this rule: the echo still confirms, and the retry and the release of a draft keep their own checks.

`send` pastes only on a `ready` screen with an empty composer. A working composer afterwards, with no terminal use, means that the text left the composer as a turn. The placeholder is read inside the composer, so working text left in the transcript cannot confirm. The rule applies to every prompt kind and after a retry, whose `sent_at` stays that of the first send. The order is: new echo, working composer, then the existing task activity rule for a fresh initial prompt. The confirmed write goes through the unchanged `complete_write` path.

## 4. The last submitted prompt

- The shipped `prompt_line` of Devin becomes `^\s*❭(\s|$)` and `^[│┃]\s`. This also restores the count of prompt lines in `_classify_limit` and `_resumes_above`. That count leaves out a one-row echo of `/usage`: kankan submits it itself below Devin's quota banner to read the reset ([agents T§5.8](workflowagents_spec_technical.md#58-usage-limits)), so it does not show that work resumed and must not end the limit. The same holds for a `/usage` typed by a person, which the screen cannot tell apart. The reset is read below either echo mark.
- Devin marks every row of a prompt, so the first match above the composer is the last row of the block, not the first. For the Devin adapter only (by its type, not by the row's first character: a Claude composer can be drawn inside a `│` frame), `last_submitted_prompt` reads the whole block of consecutive marked rows with the helper of §2 and returns its rows joined by newlines. The walk uses `_DEVIN_ECHO`, not `prompt_line`: a blank line is the mark alone, which `^[│┃]\s` does not match, and must not end the block. `is_resume_prompt` then accepts `resume` only when it is the entire prompt. The pane can hide the first rows of a long answer, or a whole `resume` above long output, so for Devin `forward.step` reads the block from the bounded history of `capture_history`. If the history shows no submitted prompt, it reads the visible pane. If the history cannot be captured, the step ends without deciding and the next poll decides: the visible pane alone could show an answer as `resume`, and the error must not stop the launcher. Only a poll that sees Devin working decides, so a turn that ends before that next poll is missed; and a block that starts at the first captured row is taken as whole (both are accepted limits, [devin-echo F§4](devin-echo_spec_functional.md#4-accepted-limits)). The other adapters are read as before.

An override of `prompt_line` in a user or project file still replaces the shipped list.

## 5. Tests

- **Fixtures.** Add 3000.18.2 captures to `tests/fixtures/screens/`: a ready baseline, a working screen with a one-line echo, and a working 80-column screen with a wrapped multi-line echo. Keep the 3000.17 captures as the old layout.
- **Matcher** (`tests/test_adapters_v2.py`): both marks; time present, absent, a text ending in a time, and a text whose own final time was deleted and equals the displayed one (refused); wrapped lines, an unbroken run and a blank line; edited words, an old echo and a redrawn head refused; a text of whitespace refused; the working composer against the ready one, a draft, working text above a ready composer, a working composer followed by the usage row or by unknown controls, and a draft holding an excerpt of a working screen; `last_submitted_prompt` for `resume` alone and as the last line of a longer prompt, with and without a blank line before it, in both layouts, and a framed Claude composer read as before.
- **Waiting agent** (`tests/test_resume_prompt.py`): `resume` alone and as the last line of an answer, with the whole block visible and with its first rows above the pane, and `resume` entirely above the pane, in both layouts; a history capture that fails once after a successful visible capture, with the decision taken at the next poll.
- **Limit** (`tests/test_adapters_v2.py`): a quota banner followed by the `/usage` echo, with either mark, and its response stays a limit with its reset; a later prompt, or a longer prompt ending in `/usage`, ends it.
- **Tests whose expectation changes**, because spacing no longer matters for an echo: `test_devin_echo_confirms_only_attributable_hard_rows`, `test_devin_echo_uses_conservative_unicode_widths` (its width cases move to `devin_composer`), the two wrapped assertions of `test_devin_delivery_captures_preserve_complete_urls_and_reject_ambiguous_wraps`, and `test_an_edited_devin_forward_with_an_ambiguous_echo_is_not_acknowledged` in `tests/test_launcher_delivery.py`, which becomes an acknowledged forward. A new test with changed words takes its place in the acceptance index.
- **Launcher** (`tests/test_launcher_delivery.py`, `tests/test_launcher_resume.py`): `DraftTmux` draws the 3000.18 layout by default and the old or an unknown one on request. Cover the initial prompt, the resumed prompt and the forward in both known layouts, the unknown layout with and without terminal activity or board keys, and an unsent draft holding an excerpt of a working screen. `DraftTmux.type` and `user_enter` stand for a person, so they update the session activity; otherwise an edited reply would be confirmed by §3 in the test. In the known layouts, one case per prompt kind ends the turn before the next poll, which proves that the echo alone is enough. After a restart with an uncertain forward, a working resume prompt does not acknowledge it, and its own wrapped echo does. `tests/fakes/fake_agent.py` draws the new layout, so the end-to-end tests use it.
- **Live.** Repeat [devin-delivery F§5](devin-delivery_spec_functional.md#5-acceptance-scenarios) scenario 6 with a member reply wider than the pane.
