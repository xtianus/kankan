# Long findings of `kankan doctor` continue on the next row — technical specification

Implements the [functional specification](doctor-width_spec_functional.md) (cited `F§`). It changes [doctor-output T§4](doctor-output_spec_technical.md#4-command-line) ([§4](#4-changes-to-the-current-specification)). No Trello call is added, removed or changed: [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 1. Wrapping a finding

**Implements F§2.** `doctor.py` gains the constants `REPORT_WIDTH = 120` and `DETAIL_INDENT = 34` (the width of the first two columns with their spaces) and the function `finding_rows(check) -> str`, the text of one finding with its rows joined by line breaks. The start of the line (label and name) moves from `check_line` to a private helper that both use, so the columns are defined once.

`finding_rows` calls `textwrap.fill` on the detail with:
- `width=REPORT_WIDTH`, the start of the line as `initial_indent` and `DETAIL_INDENT` spaces as `subsequent_indent`. As the start of the line is an indent and not part of the text, the first word stays beside the name (F§2 item 4);
- `break_long_words=False` and `break_on_hyphens=False` (F§2 items 3 and 5).

The default `replace_whitespace` turns line breaks into spaces (F§2 item 6). The spaces and line breaks at the start of the detail are removed first: otherwise `textwrap.fill` keeps them on the first row and can move a long first word to the next one, against F§2 item 4. `Check.detail` is optional: `None` counts as an empty text. `textwrap.fill` returns an empty string for a text that is empty or only spaces: when its result is empty, `finding_rows` returns the start of the line without its trailing spaces, so the finding is not lost.

## 2. Where it is used

**Implements F§3.** In `_cmd_doctor`, the `found` callback of the output for people prints `finding_rows(check)` instead of `check_line(check)`. One finding stays one call of `_doctor_print`, so a closed output is handled as today.

The results of `check_line`, `closing_lines`, `report_text` and `checks_data` are unchanged. `report_text` keeps one line per finding: it makes the text of the JSON message and of the live agents run.

Characters that the output encoding cannot represent are escaped by `_doctor_print` after the wrapping, so such a row can exceed the width. This is accepted.

## 3. Test strategy

In `tests/test_doctor.py`:
- F§4 tests 1 to 5: `finding_rows` on built `Check` values, compared with the exact expected text. Test 1 builds the detail from `DOCTOR_SUITE_WARDEN_ON` and also runs through `cli.main(["doctor"])` with `install_doctor_findings` and `capsys`, which proves that the command uses the wrapping.
- F§4 tests 6 and 7: `cli.main` with `install_doctor_findings` and `capsys`. Test 7 expects the message to end with `report_text(findings)`, with the long finding on one line, and `data.checks` to equal `checks_data(findings)`.
- A text with a line break, a long word after a line break at the start, an empty text, a text of only spaces, and `None`.

The existing tests that compare the output with `check_line` use short findings and stay as they are.

The seven acceptance tests are registered in `tests/test_acceptance_index.py` under `doctor-width`, section 4.

## 4. Changes to the current specification

- [Operations F§4](workflowops_spec_functional.md#4-kankan-doctor): after "`doctor` prints each finding as soon as it has it", a long finding continues on the next rows, of at most 120 characters ([doctor-width F§2](doctor-width_spec_functional.md#2-what-the-user-sees)).
- [Operations T§4](workflowops_spec_technical.md#4-kankan-doctor), last item: findings are printed on stdout wrapped by `finding_rows`; the JSON envelope is not wrapped.
- [Doctor-output F§2](doctor-output_spec_functional.md#2-what-the-user-sees) item 1: a long finding takes more than one row, with a link to doctor-width F§2.
- [Doctor-output T§4](doctor-output_spec_technical.md#4-command-line), "Without `--json`": `found` prints `finding_rows` instead of `check_line`, with a link to [§2](#2-where-it-is-used).
