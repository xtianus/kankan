# Short syntax for `kankan up` — technical specification

This specification implements the [functional specification](up-short-syntax_spec_functional.md) on the v0.2 phase-based `kankan up` in the card's integration branch. The analysis worktree may predate that implementation.

## 1. CLI entry point

```text
kankan up [--json] [<type>[:<max>][,<type>[:<max>]…] …]
          [<phase>=<type>[:<max>][,<type>[:<max>]…] …]
          [teamreview=[<type>[,<type>]…]]
```

For example, `kankan up claude-opus55-medium,codex-gpt62sol-medium integration=claude-opus55-low`. Bare type arguments can be interleaved with assignments. Keep `cli.build_parser`'s positional `wanted` list, and pass it through `_cmd_up` to `agents_up.up`. Use the synopsis and a shared-list example in subcommand help, and use a shared-list example in `messages.UP_EXAMPLE`. Keep the `messages.REMOVED_*` diagnostics and `cli.removed_form` handling for old commands and seat arguments. Reuse the board-version gate and the text and JSON renderers. JSON carries the saved configuration under `data.agents`.

## 2. Parse, expand and validate

Use `agents_up.parse_wanted` to collect the ordered shared entries, explicit assignments, and whether Team Review was named. Use the same entry parser for a shared token and a phase assignment's value. Each entry is a type followed by an optional colon and an ASCII decimal integer greater than zero. A count the interpreter cannot convert (too many digits) is the same usage error. Use a single constant for the new argument default. Leading, trailing, and consecutive commas in a shared token or phase value are empty entries. Normalize aliases through `PHASE_ALIASES` before checking for duplicate phase assignments. The existing Team Review comma-list parser can keep its empty-list behavior. A colon maximum there is invalid. Syntax errors use `Status.USAGE_ERROR` and name the argument or assignment key.

After collecting all tokens and before calling `validate`, populate only the absent phase assignments from the shared list and derive Team Review from its type names when Team Review was omitted. Give each inherited phase its own list. Keep explicit phases in command order, followed by inherited phases in `PHASES` order, for the existing saved `order` field. This field controls reconstruction of explicit phase arguments. The order of entries within each phase controls dispatch tie-breaking.

Use `agents_up.validate` and `model_catalog.parse_type` for the type catalog and one-type-per-harness checks. Retain the original shared entries through validation, including when every destination is overridden. Share the list-validation logic with the phase and Team Review checks, and identify the shared list and harness in its duplicate-harness diagnostic. Only the expanded configuration feeds harness preflight. Run the syntax and type checks before any configuration save, settings update or dispatcher start.

## 3. Persistence, setting cards and command reconstruction

Feed the expanded `Wanted` into the existing `agents_up.merged` flow. Use `None` for an omitted Team Review list with no shared types, and an empty list for an explicit clear. The first-run completeness check operates on the expanded phase map. Both the initial merge used for preflight and the merge under the save lock use the same normalized input. Continue to merge against the configuration reloaded under the lock before writing.

Save the existing `agents.phases`, `agents.teamreview` and `agents.order` schema. Maxima materialized at parse time are stored as explicit integers. Keep the historical fallback of 1 in `dispatcher.maxima` and the status renderer in `diag.py` for old saved entries with no maximum. In `up_command`, omit the maximum only when its saved value equals the new parse default. Render both a saved 1 and the legacy fallback 1 as an explicit `:1` so that replay preserves capacity.

Call `settings_setup.apply_seeds` with the effective named phase keys and the validated Team Review list. The existing settings construction code applies inherited seeds, clears or replaces teammates, and handles removed phase harnesses. For the keys this `up` supplies, the construction compares the supplied values with the checklists' actual ticks rather than with the value in force, which falls back to the newly saved seed on a card not judged yet; keys it omits keep the settling rule. Reuse its settings lock, feedback, and board calls. `up` holds `settings-construction.lock` (reentrant) from the save of its configuration to the end of the construction, so an overlapping `up` saves and ticks wholly before or after it and the cards never return to a configuration saved earlier. Dispatch, stop/start and autostart continue to consume the saved expanded configuration through the existing startup flow.

## 4. Changes to the v0.2 technical specification

- [Agents §7.1](v0.2/workflowagents_spec_technical.md) gains the synopsis, pre-save expansion and command reconstruction rules in §§1–3. Its previous argument default of 1 becomes 5 for newly supplied entries, with the historical fallback in §3 for saved entries.
- [Agents §3.4](v0.2/workflowagents_spec_technical.md) applies its existing seed rules to the expanded set of named phases and teammates, including inherited selections.
- [Operations §9.1](v0.2/workflowops_spec_technical.md) uses the synopsis in §1. The existing board capabilities cover all setting-card and checklist operations.

## 5. Verification

Extend the fake-board `up` tests to cover the approved acceptance cases, inspect the saved configuration and card ticks, and use the dispatcher start/wait seams. Use model types from the test adapter catalog. Assert that an invalid shared list leaves the saved configuration, setting-card state and startup seams untouched. Cover a saved legacy entry with a missing maximum, an explicit saved 1, and an explicit empty teammate selection. Add CLI help and JSON coverage in `tests/test_cli_entry.py` and run the existing migration-hint assertions in `tests/test_board_version.py`. Reuse the settings and stop/start/autostart tests for the downstream paths.
