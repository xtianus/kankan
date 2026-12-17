# Phase lines of `kankan status` — technical specification (not implemented)

Implements [status-format F§1–§6](status-format_spec_functional.md), card `VTtlKApP`. It changes [ops T§9.1](workflowops_spec_technical.md#91-kankan-status) (the per-phase part of the text and JSON of `kankan status`). Nothing else changes: the dispatcher, `kankan up` and the saved configuration are read as today.

## 1. Data (`diag.status`)

**Implements F§2, F§3, F§4.** `diag.status` keeps how it finds the types and maxima of a phase:

- the types are `boardsettings.phase_types(project, phase)`: per harness configured for the phase, in the order of `up`, the effective type (the setting card's value in force, else the seed). A harness without a usable type is logged and left out, as today. An `adapter_error` gives no types;
- the maximum of each type is `dispatcher.maxima(cfg.agents)[(phase, harness)]`, whose fallback 1 for a saved entry without `max` is `agents_up.LEGACY_MAX`.

It adds two keys, additively:

- top level `"max_default"`: `agents_up.DEFAULT_MAX` (5), imported inside the function like `dispatcher`, so `diag` does not load `agents_up`'s imports at module load;
- per type `"effort"`: `agent_type.effort`, next to the existing `"type"`, `"display"` and `"max"`.

`status_v1` (a version-1 board) returns no phases and is unchanged.

## 2. Text (`diag.status_text`)

**Implements F§2, F§3.**

- After the dispatcher line, `messages.STATUS_MAX_DEFAULT = "max default: {max}"` formatted with `data["max_default"]`.
- Each phase line is built by a new helper `_phase_line(phase: str, types: list[dict[str, Any]], default: int) -> str`:
  - entries: `type` plus `":<max>"` when `max != default`, joined by `,`;
  - descriptions: `messages.STATUS_TYPE = "({display} {effort}, max {max})"` per type, joined by `,` with no space;
  - `messages.STATUS_PHASE = "{phase}={entries} {descriptions}"`; with no types `messages.STATUS_PHASE_EMPTY = "{phase}=-"`.
- The phase key is the existing `phase["phase"]` (`analysis`, `impl`, `review`, `integration`), which `agents_up.parse_wanted` accepts as an assignment key.
- The instance rows and everything after the phases are unchanged.

`agents_up.up_command` is not reused. It renders the saved configuration, while the status line renders the type in force with the saved maximum (F§3). The `:<max>` rule is the same in both (shown unless equal to `DEFAULT_MAX`, so a legacy 1 shows as `:1`).

## 3. Documentation

- [ops F§9.1](workflowops_spec_functional.md#91-user-commands) and [ops T§9.1](workflowops_spec_technical.md#91-kankan-status) stay as they are until the user asks for consolidation. This pair is the reference, and its "(not implemented)" mark is dropped when it is implemented.
- [user manual](../docs/user-manual.md): the sentence on `kankan status --verbose` in the troubleshooting list says that each phase line starts with the assignment `kankan up` accepts.

## 4. Test strategy

**Implements F§6.** All in `tests/test_status.py`, with the fake Trello and the configuration saved as `tests/test_phase_settings.py` does (`project.cfg.agents` then `config.save_config`, then the seeds applied with `settings_setup.apply_seeds`):

- **Test 1:** analysis, review and integration with both types at max 5 and impl at max 8. `status_text(diag.status(project))` has `max default: 5` right after the dispatcher line and exactly the four phase lines of the F§3 example.
- **Test 2 (round trip):** the first word of each phase line goes to `agents_up.parse_wanted`, and the resulting `phases` equal the saved `(type, max)` lists. Running `kankan up` is not needed, since `parse_wanted` is its parser.
- **Test 3:** the setting-card value in force for review's claude harness is set to `claude-opus55-high` in `board-settings.json` (as the setting-tree status test does), and the review line names it with `(opus 5.5 high, max 5)` while `project.cfg.agents` keeps the seed.
- **Test 4:** a saved entry without `max` shows `:1` and `max 1`.
- **Test 5:** `boardsettings.adapters_for` monkeypatched to raise `KankanError` gives `analysis=-` (and the other three).
- **Test 6:** `kankan status --json` has `max_default == 5` and an `effort` on every type.
- Existing status tests that read the old `<phase>: ` header are updated where they assert it.
