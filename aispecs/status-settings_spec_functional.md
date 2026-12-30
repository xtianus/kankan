# Optional agent settings in kankan status

[Card 184](https://trello.com/c/vojVQAq6) extends [operations F§9.1](workflowops_spec_functional.md#91-user-commands) and supersedes the exclusion of these two lines in [status-format F§5](status-format_spec_functional.md#5-out-of-scope).

## 1. Copying settings

After the integration phase, including its instances, waiting cards and dependency details, immediately before `Setting cards:`, both ordinary and verbose status show two lines in this order. Each assignment can be passed as one argument to `kankan up` in a configured project.

    teamreview=claude-opus55-max,codex-gpt61sol-high
    partners=claude-sonnet46-medium

Show the full types in force on Team Review Agents and Partner Agents in kankan’s harness order regardless of input order. Use the saved choice until a harness has a valid card choice. An applied deselection counts as a choice. Pending edits leave the last applied choice visible. Omit unselected harnesses. No spaces, maxima, cost marks or descriptions appear on these lines.

An empty list prints `teamreview=` or `partners=`. Copying it explicitly clears that list. If a list cannot be determined in full, show `teamreview unavailable` or `partners unavailable`. These diagnostics are deliberately invalid as up arguments.

An absent harness with a selection or a single unusable type makes the entire affected list unavailable. An applied deselection overrides a saved type even for an absent harness.

Reading status changes nothing. Passing a displayed type to `kankan up` accepts its cost if a cost refusal is active for that setting.

## 2. JSON

JSON reports `settings.teamreview` and `settings.partners` each as an array of type names in display order, an empty array for no selections or null for unavailable. Existing fields retain their meaning. If harness definitions fail to load entirely, both fields are null. The normal report includes these settings even when the board is unbound. The separate migration response gains neither lines nor fields.

## 3. Acceptance

1. Copy both populated lines into a subsequent up invocation. The same types are selected for each setting independently.
2. Apply a board override and clear the other card. After kankan applies both changes, status shows the override and an empty assignment even when the saved lists differ. With both empty, both assignments remain visible.
3. With unavailable harness definitions, neither line offers a clearing assignment. Existing diagnostics and phase and instance output remain unchanged. Retired: the migration notice check for older boards is no longer required (see [v1-board-tests F§1](v1-board-tests_spec_functional.md#1-goal-and-scope)).
4. Remove one of two selected types from the catalog. Only that setting shows unavailable and JSON null. Repeat with the only selected partner’s harness absent. Verify that an applied deselection instead yields an empty assignment and JSON array.
