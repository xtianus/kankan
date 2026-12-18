# `kankan adapter models` output format — implementation plan

Card `ePooTUaV`: reorder the plain-text output of `kankan adapter models <harness>` so the kankan type name comes first, padded to the width of the longest type shown, and every harness model ID starts in the same column.

## Step 1. Tests first

In [`tests/test_models_cmd.py`](../tests/test_models_cmd.py), update the existing listing assertions and add tests covering every requirement before editing [`kankan/models_cmd.py`](../kankan/models_cmd.py):

- Update `test_cost_details_in_text_and_json` to expect the padded `<type>  <uid>  <cost>  <cost_tier>  <cost_summary>` line format instead of `<uid>  <type>  …`.
- Add a test verifying plain-text alignment on the full Devin catalog: no header line (number of output lines equals the number of returned rows), every offered line starts with `row["type"]` left-padded to `max(len(r["type"]))` followed by two spaces and `row["uid"]`, so every model ID starts at the same column (`width + 2`).
- Add a test with skipped models (`needs a name: <reason>`) alongside offered models: each skipped line starts with `width` spaces plus the two-space separator (`" " * (width + 2)`), so its UID starts at the exact same column as the offered lines' UIDs, followed by `  needs a name: <reason>`.
- Add a test for a catalog with skipped models only (no offered models, `width == 0`): skipped lines start directly with `<uid>  needs a name: <reason>` with no leading spaces.
- Add a test for `--free`: verify that the type column width is computed from the longest *free* type shown (strictly narrower than the full catalog's longest type, using the fixture where fusion models are paid and longer than free models), that every free model ID aligns at that narrower column, and that skipped models are omitted.
- Verify `--json` output (via `models_cmd.models` rows and `cli.main(['adapter', 'models', 'devin', '--json'])`) keeps the exact existing keys and values (`uid`, `type`, `display`, `cost`, `kind`, `cost_tier`, `cost_summary`, and `reason` on skipped rows).
- Add a test for a non-catalog harness (for example `claude`) confirming its plain-text lines also put `<type>` first, padded to the longest type, followed by `  <uid>  -`.

Run `.venv/bin/python -m pytest -q tests/test_models_cmd.py` and confirm the new/updated tests fail before Step 2.

## Step 2. Reorder and align plain-text lines in `kankan/models_cmd.py`

In [`kankan/models_cmd.py`](../kankan/models_cmd.py) (`models`):

- Build the offered `rows` and a list of `(type_name, rest_fields)` entries first (applying the `free` filter before collecting), keeping the `rows` dictionary structure for `--json` completely unchanged.
- Compute `width = max((len(name) for name, _ in offered), default=0)` over only the offered types that will be printed (so `--free` automatically pads to the longest free type shown).
- Format each offered line as `f"{name:<{width}}  " + "  ".join(rest)` where `rest` is `[uid, cost]` plus the values of `"cost_tier"` and `"cost_summary"` when present in `definition`. Do not emit a header line.
- When `not free`, append the skipped `rows` as before and format each skipped line with `prefix = f"{'':<{width}}  " if width else ""` followed by `f"{uid}  needs a name: {reason}"`, so every skipped model's UID starts in the same column as the offered models' UIDs when typed lines are present (and at column 0 when no typed lines are shown).

Run `.venv/bin/python -m pytest -q tests/test_models_cmd.py` and `.venv/bin/mypy` (must exit 0).

## Step 3. Specifications, user manual, and version

- [`aispecs/devin-harness_spec_functional.md`](../aispecs/devin-harness_spec_functional.md) ([§3 "Choosing models"](../aispecs/devin-harness_spec_functional.md#3-the-offered-models)): describe the plain-text format — no header line; each line starts with the kankan type name padded to the width of the longest type shown, followed by the model ID aligned in one column, its cost (`free` or `paid`), and cost details; lines for models that need a name start with blanks as wide as the type column so their ID stays in the ID column; `--free` pads to the longest type it shows; `--json` is unchanged.
- [`aispecs/devin-harness_spec_technical.md`](../aispecs/devin-harness_spec_technical.md) ([§11 "Other surfaces"](../aispecs/devin-harness_spec_technical.md#11-other-surfaces)): update the `kankan adapter models <harness> [--free] [--json]` bullet to specify the `<type>  <uid>  <cost>  [<cost_tier>]  [<cost_summary>]` order, type-column right-padding to the longest shown type, no header line, blank type-column padding for skipped (`needs a name: <reason>`) lines, `--free` width scoping, and unchanged `--json` schema.
- [`aispecs/workflowops_spec_functional.md`](../aispecs/workflowops_spec_functional.md) ([§9.1](../aispecs/workflowops_spec_functional.md#91-user-commands)) and [`aispecs/workflowops_spec_technical.md`](../aispecs/workflowops_spec_technical.md) ([§9](../aispecs/workflowops_spec_technical.md#9-command-reference)): add `kankan adapter models <harness> [--free] [--json]` to the user command tables, noting the type-first plain-text listing (no header, model IDs aligned) and linking to `devin-harness` F§3 / T§11.
- [`docs/user-manual.md`](../docs/user-manual.md): there is no formatted example line today; update the `kankan adapter models devin [--free] [--json]` description in §4.1 and Appendix A to mention that each line starts with the type name to pass to `kankan up`, with model IDs aligned in the next column (without referencing technical documents or specs).
- [`kankan/VERSION`](../kankan/VERSION): increment from `0.2.80` to `0.2.81`. No board requirement changes (`aispecs/kanban_requirements.md` unchanged).

## Step 4. Verification

- Run focused tests: `.venv/bin/python -m pytest -q tests/test_models_cmd.py tests/test_cli_v2.py` (or any test file referencing `models_cmd` / `adapter models`).
- Run `.venv/bin/mypy` and confirm exit code 0.

## Affected files

- kankan/models_cmd.py
- kankan/VERSION
- tests/test_models_cmd.py
- aispecs/devin-harness_spec_functional.md
- aispecs/devin-harness_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- docs/user-manual.md
