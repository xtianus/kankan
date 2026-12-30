# Turbo mode — functional specification (not implemented)

Card [`U2hD3ZtS`](https://trello.com/c/U2hD3ZtS). The companion technical specification (`turbo-mode_spec_technical.md`) follows once this functional specification is approved.

## 1. Purpose and scope

With the default polling intervals, kankan notices new cards within about a minute and replies or card changes within about 20 seconds. **Turbo mode** reduces all four Trello board polling intervals to one third (rounded down to whole seconds, minimum 1 second) so kankan reacts roughly three times as fast while a user is actively working on the board, without shortening timeouts (such as the fast-poll window) or local harness checks.

Turbo mode is on by default. To stay within Trello's rate limits without manual tuning:
- as soon as Trello returns a rate limit on any request, kankan turns turbo mode off automatically and comments the reason on the `Global Commands` card;
- after a configurable period of user inactivity on the board (30 minutes by default), kankan pauses turbo mode automatically and resumes it at the next user interaction, detected through Trello board actions and, when enabled, a passive presence signal from the optional kankan Trello Power-Up.

It changes:
- [global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card): a new item on `Global Commands` and its description (updating its default reaction-time wording);
- [operations F§2.1](workflowops_spec_functional.md#21-kankan-init), [F§2.5](workflowops_spec_functional.md#25-workflow-customization), [F§4](workflowops_spec_functional.md#4-kankan-doctor), [F§6](workflowops_spec_functional.md#6-board-reader), [F§8](workflowops_spec_functional.md#8-errors-and-recovery) and [F§9.1](workflowops_spec_functional.md#91-user-commands): two new settings under `Board polling`, `Global Commands` card description in `init`/`doctor`, effective reaction times while turbo mode is active, HTTP 429 handling, and what `kankan status` shows;
- [fast-poll F§3, F§4, F§6 and F§7](fast-poll_spec_functional.md#4-what-a-window-changes): effective fast-poll interval while turbo mode is active (default 1 s instead of 3 s);
- [trello-power-up F§2–§3](trello-power-up_spec_functional.md#2-one-write-probe): optional passive board-presence signal from the kankan Power-Up;
- [`aispecs/kanban_requirements.md`](kanban_requirements.md) (updated with the implementation for board-level Power-Up data and activity reads);
- the [user manual](../docs/user-manual.md) and [developer manual](../docs/developer-manual.md#10-trello-power-up).

## 2. Settings

Two settings are added to the `Board polling` section of `kankan.tune` ([operations F§2.5](workflowops_spec_functional.md#25-workflow-customization)), both marked as usually set in `config.local.properties` (accepted in either properties file; `config.local.properties` wins) and listed with their descriptions and defaults in both properties files:

| Setting | Values | Default | Meaning |
|---|---|---|---|
| `turbo_mode` | `yes`, `no` | `yes` | Whether turbo mode is allowed on this board. |
| `turbo_idle_minutes` | whole number of minutes, `>= 0` | `30` | Minutes of user inactivity on the board after which turbo mode pauses; `0` turns inactivity pausing off. |

**How `turbo_mode` interacts with `Global Commands`.** kankan keeps a remembered board choice (default: enabled, changed to disabled by a user untick or a Trello rate limit) separately from the `turbo_mode` ceiling:
- When `turbo_mode=yes` (the default), turbo mode is permitted and the `Enable turbo mode` item on `Global Commands` controls the board choice. When kankan first creates the item (on a new board or after an upgrade), it is created ticked.
- When `turbo_mode=no`, turbo mode is disabled even on an existing board: kankan immediately returns polling intervals to their configured values and keeps `Enable turbo mode` unticked and inactive (`🔴`), preserving the remembered board choice. If a board is first initialized while `turbo_mode=no`, the item is created unticked (`🔴`) and the initial remembered board choice is enabled.
- While `turbo_mode=no`, if a board member ticks `Enable turbo mode`, kankan unticks it and posts at most **one** plain comment (no mention) on `Global Commands` per distinct user tick, naming the properties file that sets `turbo_mode=no`. Retries of a failed untick, subsequent polls before the untick lands, and restarts never post a duplicate comment for the same tick; a later deliberate tick after kankan unticked the item receives a new comment. A rejected tick while `turbo_mode=no` does not change the remembered board choice (changing a disabled board choice to enabled requires switching `turbo_mode` to `yes` first).
- When `turbo_mode` changes from `no` back to `yes`, kankan restores the remembered board choice onto the checkbox:
  - if the remembered choice is disabled (manually unticked or disabled by a Trello rate limit), the item stays unticked (`🔴`);
  - if the remembered choice is enabled, the item is ticked again and its live active/paused state (`🟢` vs. `🔴`) is evaluated against the persisted last user activity time and `turbo_idle_minutes` ([§6.2](#62-pausing-resuming-and-lifecycle)) — so a board that was idle longer than `turbo_idle_minutes` restores ticked and paused (`☑ Enable turbo mode 🔴`), ready to wake on the next interaction.

A change to either setting applies from kankan's next cycle without restarting kankan. An invalid value falls back to its default and is reported by `kankan doctor` and `kankan status`, like other non-strict settings.

## 3. The `Global Commands` item

`kankan init` creates the `Global Commands` card with its updated description, and the `Commands` checklist gets the new item once kankan runs (just as for the other `Global Commands` items, [global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card)). The item is created **first** in `Commands`, before the per-harness `pause` and `reserve` items. Its text carries a coloured indicator showing whether turbo mode is **currently active**:

- ☑ `Enable turbo mode 🟢` — enabled and currently active (board polling intervals are reduced to one third);
- ☑ `Enable turbo mode 🔴` — enabled by the user, currently paused due to user inactivity (board polling is at normal intervals and resumes automatically on the next user interaction);
- ☐ `Enable turbo mode 🔴` — disabled (unticked by the user, automatically disabled by a Trello rate limit, or disabled by `turbo_mode=no`).

**Recognition, user edits and edge cases.**
- An item matches the turbo command when its trimmed text is `Enable turbo mode`, case-insensitively, with or without a trailing `🟢` or `🔴` indicator.
- Ticking `Enable turbo mode` (while `turbo_mode=yes` and no rate-limit untick is pending) enables turbo mode and counts as user activity, so it becomes active (`🟢`) within one cycle. Unticking it disables turbo mode (`🔴`) whether it was active or paused for inactivity; later user activity does not re-enable it.
- Editing only the indicator (`🟢` / `🔴`) without changing the tick never toggles turbo mode; kankan restores the true indicator on the next cycle. Updating the indicator text never overwrites a concurrent user tick or untick.
- Moving the item to another position in `Commands` is left alone; recreating a deleted item places it first.
- If a user adds a second matching item to `Commands`: when no untick is pending, turbo mode counts as enabled if any matching item is ticked; kankan keeps the indicator normalized on every matching item and unticks all matching items when enforcing `turbo_mode=no` or a Trello rate limit.
- As with the other `Global Commands` items, deleting or renaming the item, deleting the `Commands` checklist, or archiving the card never changes the turbo mode state: kankan recreates the item with its current tick and indicator (including keeping a paused item ticked as `☑ Enable turbo mode 🔴`).
- When duplicate open `Global Commands` cards exist, both get `Error` as today and kankan does not follow ticks on either; turbo mode keeps its current state and still obeys `turbo_mode=no`, Trello rate limits and the inactivity timeout. Any pending untick or rate-limit comment waits until only one open `Global Commands` card remains.
- If Trello temporarily refuses a rename or untick, kankan retries on subsequent cycles under its usual error-handling rules ([operations F§8](workflowops_spec_functional.md#8-errors-and-recovery)) until the displayed indicator and tick match the true state.
- kankan's own updates to the item (creating it, renaming between `🟢` and `🔴`, unticking on a rate limit or `turbo_mode=no`, or posting comments) never count as user activity.

**Card description.** The description of `Global Commands` (created by `kankan init` and updated by `kankan doctor`) replaces "within about half a minute" with "within one polling cycle" and adds an explanation of `Enable turbo mode`, including what `🟢` and `🔴` mean, that inactivity pauses it and user interaction resumes it, and that Trello rate limits disable it automatically with a comment on the card. On an existing board, the item appears automatically once kankan runs, while `kankan doctor` updates the description (and changes nothing in report-only mode).

## 4. What turbo mode changes

While turbo mode is **active** (`Enable turbo mode 🟢`), kankan reduces the four Trello **Board polling** intervals to **one third of their configured value, rounded down to whole seconds, with a 1-second minimum**:

| Setting | Default | Effective in turbo mode (default) | Effective minimum |
|---|---|---|---|
| `poll_seconds` | 60 s | 20 s | 1 s (setting min 5 s) |
| `wait_poll_seconds` | 20 s | 6 s | 1 s (setting min 5 s) |
| `settings_poll_seconds` | 20 s | 6 s | 1 s (setting min 5 s) |
| `fast_poll_seconds` | 3 s | 1 s | 1 s (setting min 1 s) |

For any configured value `V` of these four settings, the effective polling interval while turbo mode is active is `max(1, floor(V / 3))` seconds (for example `20` s becomes `6` s, `10` s becomes `3` s, `5` s becomes `1` s, and `1` s stays `1` s). Both the polling schedules (new cards, waiting-agent replies, held-card checks, setting-card checks, fast-poll checks, dispatcher cycles) and the corresponding board reaction freshness windows use the reduced values.

**Interaction with open fast-poll windows.**
- The fast-poll window duration (`fast_window_seconds`, 60 s default) and the fast-poll late-activity threshold (`fast_window_seconds + settings_poll_seconds + wait_poll_seconds`, using the configured values, [fast-poll F§3](fast-poll_spec_functional.md#3-opening-and-keeping-the-window-open)) are **not** reduced.
- If turbo mode activates, pauses or disables while a fast-poll window is already open, the window keeps its remaining duration while its check interval switches between the reduced and configured `fast_poll_seconds`.

**Not affected by turbo mode:**
- all timeouts and durations, including `fast_window_seconds`, `trello_timeout`, the 10-second setting-card settle delay, `idle_ready_minutes`, `idle_exit_minutes`, `screen_blocked_minutes`, `ready_settle_seconds`, `harness_ready_seconds`, `write_quiet_seconds`, `teamreview_timeout_minutes`, `partner_timeout_minutes`, `login_attempt_minutes`, `login_probe_seconds`, `alert_min_interval_minutes`, `test_timeout`, and the suite-warden turn durations;
- local harness checks that do not poll Trello (`login_poll_minutes` and the 15-minute background usage refresh);
- error back-offs (such as the fast-poll error back-off) and startup/shutdown wait slack timeouts.

State changes take effect across all running processes of the project (dispatcher, launchers and commands) without restarting kankan.

## 5. Automatic disable on Trello rate limit

**Trigger.** As soon as Trello returns a rate-limit response (HTTP 429) to **any** request made by kankan for the project (from the dispatcher, any launcher, or any kankan command other than `kankan destroy`) — even if kankan's subsequent retry succeeds — and the remembered board choice is enabled (whether turbo mode is currently active `🟢` or paused for inactivity `🔴`, with `turbo_mode=yes`):
1. kankan disables turbo mode immediately across all processes of the project, returning all polling intervals to their configured values right away, and durably records the disable event with a pending board untick and notification.
2. Once the dispatcher runs (and after waiting out any `Retry-After` requested by Trello), kankan unticks `Enable turbo mode`, updates its text to `Enable turbo mode 🔴`, and posts **one** notifying comment on `Global Commands` explaining why turbo mode was disabled.

**Comment content and security.** The comment includes:
- that turbo mode was automatically disabled because Trello returned a rate limit (HTTP 429);
- the reason details: the HTTP method and sanitized Trello endpoint path (never API keys, tokens, credential headers or raw query secrets), when it happened in the machine's local time zone, and Trello's requested wait (`Retry-After`) if Trello supplied one;
- that turbo mode will stay off until the user ticks `Enable turbo mode` again, and that if this happens often, the user should leave it off or set `turbo_mode=no` in `kankan.tune/config.local.properties`.

Because `Global Commands` has no card members by default, the comment mentions the board's administrators (or notifies the card's members if a user joined `Global Commands`), following kankan's usual notification rules.

**Ordering, recovery and edge cases.**
- **Pending untick vs. user ticks:** While the rate-limit untick is still pending on the board (for example during `Retry-After` backoff, transient write failures, or a restart), kankan ignores the item's pre-existing tick and never treats it as a fresh user re-tick. Only a user tick made *after* kankan's untick has been applied counts as re-enabling turbo mode.
- **No lost or duplicate comments:** The pending notification survives crashes and restarts, and recovery checks whether the comment was already posted before posting again (so a lost response never produces duplicate comments). Concurrent HTTP 429 responses across processes while disabling produce at most one disable event and one comment.
- **Stopped kankan and read-only commands:** If a command such as `kankan status`, report-only `kankan doctor`, `kankan reconcile` or `kankan release` hits HTTP 429 while the dispatcher is stopped, it records the disable locally without writing to Trello itself; the next time the dispatcher runs, it applies the untick and posts the comment.
- **`kankan destroy`:** A rate limit during `kankan destroy` never recreates `Global Commands` or posts a comment onto a board being destroyed.
- **Missing or ambiguous card / missing list:** If `Global Commands` was archived or deleted when a 429 occurs, kankan recreates it with `Enable turbo mode 🔴` unticked and posts the pending comment there. If duplicate open `Global Commands` cards exist, or if the `kankan` list itself is archived or deleted, the disable takes effect locally at once and the board untick and comment wait until a single open `Global Commands` card is available again (after the user removes the duplicate or `kankan doctor` restores the list).
- **Re-triggering:** After the user re-ticks `Enable turbo mode`, a later HTTP 429 starts a new disable event and posts a new comment.
- **Per-project scope:** Each project tracks its own turbo state. When multiple projects share one Trello bot token ([operations F§2.2](workflowops_spec_functional.md#22-credentials)), they share Trello's rate limit, and each project disables its own turbo mode when it receives an HTTP 429.

**What does not trigger this:**
- kankan's own built-in request pacing never disables turbo mode; only an actual HTTP 429 response returned by Trello does.
- If turbo mode is already disabled (unticked by the user, already disabled by a previous rate limit, or `turbo_mode=no`), a Trello rate limit does not post another comment.

**Persistence.** A rate-limit disable survives `kankan stop`, `kankan start`, `kankan up` and machine restarts. Subsequent user activity on the board never re-enables a rate-limit-disabled turbo mode; only the user ticking `Enable turbo mode` again (while `turbo_mode=yes`) does.

## 6. User inactivity pause and automatic resume

When `turbo_mode=yes`, `Enable turbo mode` is ticked, and `turbo_idle_minutes > 0`, kankan tracks user activity on the board and pauses turbo mode during inactivity.

### 6.1 What counts as user activity

kankan combines two sources of user activity and uses the most recent qualifying event timestamp:

1. **Board actions (always active, no Power-Up needed).** Any Trello action recorded on the board by a board member other than kankan's own Trello account — such as creating, moving, editing or archiving a card, commenting, ticking or unticking a checklist item, editing checklists, adding attachments, or changing card members (on any list of the board, including non-kankan user lists).
   - Actions sent under kankan's own Trello account — including kankan's automated writes and commands a user runs through kankan's CLI under that token — never count as user activity. As documented in [operations F§2.2](workflowops_spec_functional.md#22-credentials), kankan requires a dedicated Trello account rather than a personal token; actions performed by a human signed in as kankan's bot account are ignored.
   - Detection covers actions that Trello records in the board's action feed (for example, label changes made through the API emit no Trello action and therefore cannot be observed).
   - Works from any Trello client (web, mobile, desktop) and reliably detects inactivity even when the browser is closed.
2. **Optional kankan Trello Power-Up passive presence signal.** When the kankan Power-Up is enabled on the board, opening the board or opening a card as a signed-in board member with write access records a shared board-level timestamp without requiring OAuth authorization. This signal is stored separately from the existing per-card one-write probe ([trello-power-up F§2](trello-power-up_spec_functional.md#2-one-write-probe)), which continues to work unchanged.
   - kankan reads this board-level timestamp during its normal board reads and treats a newer or freshly updated timestamp as user activity. Opening the Trello board or opening a card therefore wakes a paused turbo mode (or extends the active window) even without editing any card.
   - **Throttling guarantee:** To avoid spamming Trello writes during rapid navigation, the Power-Up throttles board-level presence writes to at most once every **30 seconds** per browser session. Because 30 seconds is shorter than the smallest positive `turbo_idle_minutes` (1 minute), an active user navigating cards or reopening a paused board is never suppressed past an idle window.
   - **No background timer:** Leaving a browser tab open and untouched does **not** keep turbo mode awake — the Power-Up updates the timestamp only on user-driven board loads or card opens, never on an unattended periodic timer. (A browser that discards and later reloads a background tab looks like a new board load.)
   - **Clock skew handling:** A Power-Up timestamp ahead of kankan's clock is capped at kankan's current time so a fast browser clock cannot pin turbo mode active indefinitely. While kankan is running, if a slower browser clock writes a new timestamp value that differs from the previously observed Power-Up value, kankan recognizes that fresh write as current user activity (while an unchanged old value never wakes turbo mode across restarts).
   - **Optional and resilient:** Without the Power-Up installed — or for a read-only observer who cannot write shared Power-Up data, or if a presence write fails or the board omits Power-Up data — kankan falls back silently to board actions alone with no error or warning.

### 6.2 Pausing, resuming and lifecycle

- **Start and enabling:** When `Enable turbo mode` is first created ticked (when kankan runs on a new board or after an upgrade) or when the user ticks it, the last activity time is set to that moment, so turbo mode starts active (`🟢`) for a full `turbo_idle_minutes` window.
- **Event time vs. observation time:** Board-action recency is judged by the action's own timestamp, not merely when kankan happened to notice it. An old action posted while kankan was stopped that is already at least `turbo_idle_minutes` old never briefly wakes turbo mode.
- **Pausing on inactivity:** Once `turbo_idle_minutes` have elapsed since the latest qualifying user activity, turbo mode pauses automatically:
  - board polling returns to the configured (normal) intervals;
  - `Enable turbo mode` remains **ticked**, and its text changes to `Enable turbo mode 🔴`;
  - no comment is posted.
- **Resuming on user interaction:** When kankan observes a qualifying user activity younger than `turbo_idle_minutes` (a non-kankan board action or a fresh Power-Up board/card-open timestamp), within one normal poll:
  - turbo mode becomes active again (polling intervals are reduced to one third);
  - `Enable turbo mode` text changes back to `Enable turbo mode 🟢`;
  - no comment is posted.
- **Restarts and startup reconciliation:** The last activity time persists across restarts. When kankan starts again, it reconciles against the latest available board activity (including recent actions or Power-Up opens that occurred while kankan was stopped):
  - if the newest activity is younger than `turbo_idle_minutes`, turbo mode starts active (`Enable turbo mode 🟢`) for the remaining time;
  - if it is at least `turbo_idle_minutes` old (or if activity history is temporarily unavailable and the persisted timestamp is at least `turbo_idle_minutes` old), turbo mode starts paused (`Enable turbo mode 🔴`, ticked) until new user activity occurs.
- **Changing `turbo_idle_minutes`:** Setting `turbo_idle_minutes=0` turns inactivity pausing off and immediately resumes a paused turbo mode (`🟢`) without enabling a disabled one. Setting or changing `turbo_idle_minutes` to a positive value less than or equal to the current inactivity age (including changing from `0` to a positive value) pauses an active turbo mode on the next cycle (`🔴`); setting it strictly above the current inactivity age resumes a paused turbo mode on the next cycle (`🟢`).
- **Unticking while paused:** If the user unticks `Enable turbo mode 🔴` while it is paused for inactivity, turbo mode becomes disabled and does not resume on later activity.

## 7. Visibility (`kankan status` and `kankan doctor`)

**`kankan status`.** Displays a `Turbo:` line in the board summary, placed after `Usage reserve:` (or `Paused:` when no reserve is shown) and before `Usage:`. Precedence when multiple reasons apply: `turbo_mode=no` first, then Trello rate-limit disable, then user-off, then idle pause, then active. Timestamps use the machine's local time zone.
- Active (inactivity timeout off): `Turbo: on`
- Active (inactivity timeout on): `Turbo: on (pauses in 24m if idle)` — remaining minutes rounded up, at least `1m`
- Paused for inactivity: `Turbo: paused (idle for 35m)` — elapsed minutes rounded down (so at the 30-minute boundary it displays at least `30m`)
- Disabled by Trello rate limit: `Turbo: off (disabled by Trello rate limit at YYYY-MM-DD hh:mm)` — also shown again if `turbo_mode` was temporarily set to `no` and later restored to `yes` while still rate-limit-disabled
- Disabled by user on `Global Commands`: `Turbo: off`
- Disabled by `kankan.tune`: `Turbo: off (disabled by turbo_mode=no in kankan.tune/config.local.properties)` (naming the properties file in force)

When kankan is stopped, `kankan status` recomputes active vs. idle-paused elapsed/remaining time from the saved last activity time and current settings (without writing to Trello). The machine-readable output (`kankan status --json`) exposes both the `turbo_mode` ceiling and the board/idle/rate-limit state.

**`kankan doctor`.** Keeps the `Global Commands` description current and reports invalid `turbo_mode` or `turbo_idle_minutes` values in `kankan.tune`, like other settings. It does not treat a user-disabled or rate-limit-disabled turbo mode as an error. In report-only mode it makes no writes.

## 8. Documentation

- **User manual** ([docs/user-manual.md](../docs/user-manual.md)):
  - Documents turbo mode alongside `Global Commands` and board polling, and adds `turbo_mode` and `turbo_idle_minutes` to the Configuration reference table.
  - Explicitly recommends keeping turbo mode on unless it gets automatically disabled often (noting that projects sharing one Trello bot token share Trello's rate limit).
  - Explains the `🟢` / `🔴` indicator, automatic rate-limit disabling, inactivity pausing, and the optional Power-Up passive presence signal.
- **Developer manual** ([docs/developer-manual.md#10-trello-power-up](../docs/developer-manual.md#10-trello-power-up)):
  - Documents the updated kankan Power-Up capabilities (including any Trello app capability required for existing Power-Up registrations, board-level passive presence timestamp alongside the unchanged card-back-section one-write probe, and how to verify it).

## 9. Acceptance tests

1. **Default enabled on new board and upgrade:** On a fresh `kankan init`, `Global Commands` is created with the updated description (and no items yet); once kankan starts (`kankan up`), `Enable turbo mode 🟢` appears ticked at the top of `Commands` and effective polling intervals are reduced to one third, floored with a 1 s minimum (`poll_seconds` 20 s, `wait_poll_seconds` 6 s, `settings_poll_seconds` 6 s, `fast_poll_seconds` 1 s), while `fast_window_seconds` stays 60 s and `login_poll_minutes` stays 2 min. Upgrading an existing board and starting kankan adds the ticked item automatically; `kankan doctor` updates the card description and both properties files (and writes nothing in report-only mode). Invalid values of `turbo_mode` or `turbo_idle_minutes` fall back to defaults and are reported by `kankan doctor` and `kankan status`.
2. **Minimum floor, timeouts and open fast-poll windows:** With `fast_poll_seconds=1` or `fast_poll_seconds=2` and turbo mode active, the fast-poll interval stays 1 s; with `poll_seconds=5`, it becomes 1 s; with `poll_seconds=10`, it becomes 3 s. With `fast_window_seconds=60`, a fast-poll window still lasts 60 s after noticed activity, and its late-activity threshold still uses the configured polling intervals. If turbo mode pauses or disables while a fast-poll window is open, the window keeps its remaining duration while its check interval returns to the configured `fast_poll_seconds`.
3. **Manual toggle on `Global Commands`:** Unticking `Enable turbo mode 🟢` turns turbo mode off within one cycle (`Enable turbo mode 🔴`, unticked; normal polling intervals restored; survives restart). Ticking it again turns turbo mode back on (`Enable turbo mode 🟢`, active).
4. **Config live ceiling (`turbo_mode=no`) and restoration:** With `Enable turbo mode 🟢` ticked and recent user activity, setting `turbo_mode=no` in `kankan.tune/config.local.properties` disables turbo mode on the next cycle and unticks the item (`Enable turbo mode 🔴`). Ticking the item on the board while `turbo_mode=no` causes kankan to untick it and post one plain comment (no mention) naming `kankan.tune/config.local.properties`; failed untick retries, subsequent polls and restarts do not duplicate that comment, while a second deliberate tick after unticking posts one new comment. Changing `turbo_mode` back to `yes` (or removing the line) while still within `turbo_idle_minutes` restores `☑ Enable turbo mode 🟢`; changing it back after more than `turbo_idle_minutes` of inactivity restores `☑ Enable turbo mode 🔴` (ticked and paused).
5. **Config ceiling respects prior user untick / rate-limit disable and fresh boards:** If the user had manually unticked `Enable turbo mode` (or a rate limit had disabled it), setting `turbo_mode=no` and later back to `yes` leaves `Enable turbo mode 🔴` unticked (and a rejected tick while `turbo_mode=no` does not change that remembered disabled choice). On a board started with `turbo_mode=no`, the item is created unticked (`🔴`), and later changing `turbo_mode` to `yes` enables it.
6. **Automatic disable on Trello HTTP 429 (active and paused):** While turbo mode is active (`🟢`) — and in a separate check while paused for inactivity (`🔴`, ticked) — Trello returns HTTP 429 to a request (even if a retry succeeds). Turbo mode disables immediately across all processes; after respecting `Retry-After`, `Enable turbo mode` is unticked and renamed to `Enable turbo mode 🔴`, and one notifying comment (mentioning admins when `Global Commands` has no card members, with sanitized method/path and no API key or token, local timestamp, `Retry-After` when present, and re-enable instructions) is posted on `Global Commands`. Further 429 responses while already disabled post no additional comment. Restarting kankan or performing board activity does not re-enable turbo mode; ticking `Enable turbo mode` again re-enables it, and a later 429 triggers a new disable and comment.
7. **HTTP 429 races, concurrency, stopped kankan and card/list unavailability:**
   - Concurrent HTTP 429 responses from multiple processes produce at most one disable event and one comment.
   - If the board still shows `Enable turbo mode` ticked while the rate-limit untick is pending (during backoff, write failure or restart), kankan does not treat that pre-existing tick as a user re-tick; if a comment write succeeds with a lost response, recovery does not post a second comment.
   - An HTTP 429 during `kankan status` or report-only `kankan doctor` while the dispatcher is stopped records the disable locally without writing to Trello, and the next dispatcher start unticks the item and posts the comment. An HTTP 429 during `kankan destroy` neither recreates `Global Commands` nor comments.
   - If `Global Commands` is archived or deleted during a 429, kankan recreates it unticked (`🔴`) and posts the comment. If duplicate open `Global Commands` cards exist or the `kankan` list is archived, the disable takes effect locally at once and the untick/comment complete once a single open card is restored.
8. **Local pacing does not disable turbo mode:** Hitting kankan's own built-in request pacing without any HTTP 429 from Trello leaves turbo mode active.
9. **Inactivity pause and resume via board actions:** With `turbo_idle_minutes=30` and no Power-Up, after 30 minutes without non-kankan board actions — even while kankan itself writes comments, moves cards, updates checklists, or renames the `🟢`/`🔴` indicator — turbo mode pauses: polling returns to normal intervals, `Enable turbo mode` remains **ticked**, its text changes to `Enable turbo mode 🔴`, no comment is posted, and `kankan status` reports `Turbo: paused (idle for 30m)` (floored). Actions by a non-kankan board member on any list (including a user list) wake turbo mode within one normal poll (`Enable turbo mode 🟢`), while actions made under kankan's own Trello account do not.
10. **Restarts and activity while stopped:** Restarting kankan after more than `turbo_idle_minutes` without recent activity starts paused (`☑ Enable turbo mode 🔴`), even if an older action occurred while kankan was stopped (no brief wake). If a non-kankan board action occurred while kankan was stopped less than `turbo_idle_minutes` ago, startup reconciles it and starts active (`☑ Enable turbo mode 🟢`) for the remaining time.
11. **Passive resume via optional Power-Up:** With the kankan Power-Up enabled and turbo mode paused for inactivity, a signed-in board member opens the board (or opens a card) without making any edit. The Power-Up writes a board-level shared timestamp (throttled to at most once per 30 s, so rapid opens do not spam writes and `turbo_idle_minutes=1` stays awake during active browsing); within one normal poll, kankan reads it and resumes turbo mode (`Enable turbo mode 🟢`). Leaving the browser tab open and untouched for `turbo_idle_minutes` still lets turbo mode pause (`Enable turbo mode 🔴`). A browser clock ahead of kankan's clock is clamped and cannot keep turbo active indefinitely; a fresh write from a lagging clock while kankan runs still wakes turbo mode. The existing card-back-section one-write probe continues to work independently.
12. **Graceful fallback without Power-Up:** Without the Power-Up installed, for a read-only observer who cannot write shared Power-Up data, or when the board omits Power-Up data, inactivity pausing and resuming work cleanly via board actions alone with no errors or warnings.
13. **`turbo_idle_minutes` live tuning and `0`:** Setting `turbo_idle_minutes=0` while paused immediately resumes turbo mode (`Enable turbo mode 🟢`, without enabling a disabled one) and keeps it active indefinitely. Changing `turbo_idle_minutes` from `0` to `30` after 2 hours of inactivity pauses turbo mode on the next cycle (`🔴`). Lowering it to or below the current inactivity age pauses turbo mode; raising it strictly above resumes a paused turbo mode.
14. **Unticking while paused for inactivity:** Unticking `Enable turbo mode 🔴` while paused disables turbo mode; subsequent user activity or Power-Up opens do not re-enable it.
15. **Item deletion, renaming, duplicates and write recovery:** Deleting `Enable turbo mode 🟢`, deleting a paused `☑ Enable turbo mode 🔴`, deleting the `Commands` checklist, renaming the item, editing only the `🟢`/`🔴` emoji, or archiving `Global Commands` never changes turbo state; kankan restores the item with its true tick and indicator. Adding a duplicate `Enable turbo mode` item follows the matching rule without error. When duplicate open `Global Commands` cards exist, both get `Error` and ticks on neither are followed while turbo keeps obeying `turbo_mode=no`, 429s and inactivity. After a transient Trello write failure during an indicator update, a later cycle brings the displayed indicator back in sync.
16. **`kankan status` visibility:** `kankan status` (in the summary after `Usage reserve:` and before `Usage:`) and `kankan status --json` accurately report each state, precedence (`turbo_mode=no` over rate-limit over user-off), rounding (ceiling for remaining minutes, floor for elapsed idle minutes), local timestamps, and recomputed idle state while kankan is stopped.

## 10. Out of scope

- Allowing the Power-Up to tick or untick `Enable turbo mode` directly via Trello OAuth / REST API authorization.
- Tracking arbitrary mouse or keyboard events on `trello.com` (impossible from a cross-origin Power-Up iframe).
- Automatically re-enabling turbo mode after a Trello rate limit without user action.
- Shortening non-Trello intervals (`login_poll_minutes`, background harness usage refresh) or any timeouts (`fast_window_seconds`, `trello_timeout`, etc.).
- Per-phase or per-card turbo mode settings.

## 11. Decisions

| Decision | Source |
|---|---|
| Turbo mode (default true) configurable and set in `Global Commands` as `Enable turbo mode`, halving polling periods without affecting timeouts like the fast-poll window | Card description |
| Automatic disable on Trello rate limit with a reason comment on `Global Commands` | Card description |
| User manual recommends keeping turbo mode on unless automatically disabled often | Card description |
| Configurable inactivity timeout (default 30 min) pausing turbo mode and resuming at first user interaction | Card description |
| Both kankan-side inactivity detection (board actions) and optional Power-Up passive board/card-open presence signal (shared board-level timestamp without OAuth, read by kankan) | Investigation & User, 2026-12-30 (Q1) |
| Keep `Enable turbo mode` ticked during inactivity pause, and show live active/inactive state via `🟢` / `🔴` icon on the item text (and in `kankan status`) | User, 2026-12-30 (Q2) |
| `turbo_mode` in `kankan.tune` acts as a live ceiling/override (`no` disables even on an existing board; `yes` lets `Global Commands` control it, defaulting to ticked) | User, 2026-12-30 (Q3) |
| Reduce the four Trello `Board polling` settings (`poll_seconds`, `wait_poll_seconds`, `settings_poll_seconds`, `fast_poll_seconds`) to one third, floored to whole seconds with a 1 s minimum (`max(1, floor(V / 3))`); leave local harness checks and all timeouts unchanged | User, 2026-12-30 (Q4 & functional review) |
| Trigger auto-disable on the first HTTP 429 response from Trello (even if a retry succeeds), stay disabled until user re-ticks, and post a notifying comment mentioning admins | User, 2026-12-30 (Q5) |
| Place `Enable turbo mode` first in `Commands` on `Global Commands`, and preserve remembered board choice separately from `turbo_mode=no` → `yes` config flips (evaluating inactivity on restore) | Proposed in this specification |
| Power-Up updates timestamp only on user-driven board/card opens (throttled to at most once per 30 s, never on an unattended background timer), with clock-skew clamping | Proposed in this specification |
