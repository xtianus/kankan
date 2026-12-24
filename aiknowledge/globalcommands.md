# Global Commands

See the [global-pause functional specification](../aispecs/global-pause_spec_functional.md) and [technical specification](../aispecs/global-pause_spec_technical.md).

- `settings_setup.ensure_global_card` creates the reserved `Global Commands` card immediately below `Alerts`, or at the top without `Alerts`, and keeps its description current for `init` and `doctor`. The dispatcher step `global_commands`, after `control_cards`, owns its `Commands` checklist, command items and pause state. Duplicate cards get `Error` and their ticks are not followed; timed pauses still expire.
- `globalcommands` mirrors recognized ticks into `<gcd>/kankan/global-commands.json`, written atomically only by the dispatcher. `paused(project)` is the common read API: it maps each paused harness to its latest end, or `None` for a pause without an end, and compares ends with the clock so expiry needs no board write.
- `usage.resets` supplies the cached reset names, times and percentages for the timed items. `usage.refresh_due` reads every known harness that is installed, logged in and supports usage readings, including one that serves no phase. Unticked timed items disappear while their reset is unknown; a ticked item keeps its pause and end.
- `Context.paused` carries the cycle's pauses. `dispatcher._takers` removes paused types before capacity and usage choices, and `_implementer_labels` removes the implementer label from unheld Implementation cards whose labelled harness is paused. Team review, partner availability and Inspector candidate selection exclude paused harnesses; assignments and work already started continue.
- `diag.status` exposes `paused` in JSON, with an ISO end or `null`, and `status_text` prints the `Paused:` line before `Usage:`.
