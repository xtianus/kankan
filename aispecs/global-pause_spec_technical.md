# Global pause by harness — technical specification

Implements [global-pause F](global-pause_spec_functional.md). It builds on [harness-usage T](harness-usage_spec_technical.md) (`kankan/usage.py`), which must be integrated first, and changes [workflow T§4.4](workflow_spec_technical.md#44-the-kankan-list), [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label), [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type), [harness-usage T§4](harness-usage_spec_technical.md#4-cache-and-scheduling) and [operations T§9.1](workflowops_spec_technical.md#91-kankan-status).

- New: `kankan/globalcommands.py`. Changed: `boardconfig.py`, `settings_setup.py`, `init.py`, `doctor.py`, `trello.py`, `usage.py`, `workflow.py`, `dispatcher.py`, `inspector_dispatch.py`, `teamreview.py`, `partners.py`, `diag.py`, `messages.py`.
- No new setting.

## 1. State

`global-commands.json` also holds `reserves`, the harnesses whose usage reserve is on ([usage-reserve T§3](usage-reserve_spec_technical.md#3-the-items-and-their-state)).

`<gcd>/kankan/global-commands.json`, written atomically and only by the dispatcher; a missing or malformed file is empty, and `doctor._state_files` lists it:

- `pauses`: harness → window → `{"until", "name"}`, with an entry for each ticked item only. The window is `always` (both null), `short` or `week`; `until` is in epoch seconds and `name` is the window's name in the item (such as `5h`, `day` or `week`), needed to create the item again while the usage is unknown. A timed entry whose time has passed and that waits for its untick also has `"ended": true`.

`globalcommands.paused(project, now=None)` returns harness → end: null when `always` is present, otherwise the latest `until` that is after `now`. A harness whose `until` values have all passed is left out, so a pause ends on time also when the untick cannot be written. It reads only this file, so the agent commands use it without a board read. Every reader of a pause goes through this function.

## 2. The items

The `reserve <harness> usage above N%` items are recognized and kept with the pause items ([usage-reserve T§3](usage-reserve_spec_technical.md#3-the-items-and-their-state)).

**Implements F§2.** An item is recognized by its trimmed name: `pause <harness>`, optionally followed by ` until <window> reset` and a parenthesis with `YYYY-MM-DD hh:mm`. `week` is the `week` window; `day` and any number of hours (`5h`, and the other names `usage.parse_codex` gives a shorter window) are the `short` one. An `until` item without a readable time, which only a user can write, takes the reset of `usage.resets` and counts once that is known. Only names of a known harness count: every harness with an adapter, installed or not (`adapters.adapter_types(…, installed_only=False)`), and every harness that still has an entry in the state; every other item is left alone. Items are created only for the offered harnesses (`boardsettings.adapters_for`); a known harness that is not offered has only the items of its pauses in force, and its other items are neither renamed nor deleted. The items are read with `checklists.items(card, "Commands")`. When several items stand for one window, the window is ticked if any of them is, and an untick applies to all of them.

When a pause starts from ticked items of one window that show different times, the latest counts; once in force it follows the readings only, and every item of the window is renamed to its end. A renamed checklist is no longer `Commands`: it is left alone and its items are missing.

Resets are rounded to the nearest minute as soon as they are read, and the rounded value is both displayed (in local time) and stored in `until`, so a pause ends at the minute shown. Claude Code's resets vary by some seconds between readings, and rounding avoids a rename for each of them. `usage.py` gains `resets(project)`: harness → window → `(name, reset, left)`, with only the windows whose reset is known and ahead under the rules of `usage.allowance`.

## 3. The dispatcher step

The same step follows the ticks of the reserve items ([usage-reserve T§3](usage-reserve_spec_technical.md#3-the-items-and-their-state)).

**Implements F§2–§4.** The step `global_commands` runs `globalcommands.run(project, snapshot)` after `control_cards`, thus before `implementer_labels`, `inspector` and `dispatch`. It works on the cycle's live snapshot, in this order:

1. **Find** the open cards titled `Global Commands` (effective name) in the `kankan` list. List unavailable, or more than one card: nothing is done, and the pauses with an end still end at their time, because `paused` compares it with the clock. None: `ensure_global_card` ([§4](#4-the-card)) creates the card, and the step goes on with it.
2. **Mirror the ticks.** For each window with an item on the card: ticked → an entry in `pauses`, kept when it exists; unticked → no entry. A new `until` entry takes the time in the item's name, which is what the user saw; when that is, as displayed, the reset `resets` has for the window, it takes the reset itself, which also tells the two passes of a repeated hour apart. A window without an item keeps its entry.
3. **Expire.** The ticked items of entries whose `until` has passed become due for an untick; such an entry is dropped when no item of it is ticked, otherwise it is marked `ended` and dropped once the untick has succeeded (step 6). This comes before the new readings, which may already describe the next window.
4. **Follow the readings.** For the remaining `until` entries, `resets` replaces `until`, except when the window is unused (`left` is 100) or the present `until` is less than 60 seconds away: in both cases the reading may describe the next window.
5. **Save** the state when it changed, before any board write, and log `harness_paused` and `harness_resumed` (harness, end; null without one), once for each start and end: for the log a harness is paused while it has an entry that is not marked `ended`, whatever the clock says.
6. **Write the card.** The wanted items are, per offered harness, `pause <harness>`, then `short` and `week` when `resets` knows them or `pauses` has them; a harness that is not offered has only those of its pauses in force ([§2](#2-the-items)). The writes are:
   - an expired item unticked;
   - an item whose name differs renamed, keeping its state;
   - the checklist `Commands` created, at the end of the card, when the live reread shows no checklist with that exact name; with several of them, missing items go to the first in board order;
   - a missing item created with the tick of its entry, positioned after the previous wanted item and before the next item on the card;
   - an unwanted `until` item deleted after a live reread of the card shows it still unticked. If it is ticked, the next cycle mirrors it.

A failed write is logged (`global_commands_write_failed`) and tried again by the next cycle, since every write is derived from the state and the card. When the board does not answer, the remaining writes wait for the next cycle. An untick that failed cannot restart the pause: the entry with the past `until` stays, so the item stays due whatever time its name shows. An expired item is unticked before it is renamed, and a rename waits for the untick to succeed, so that also with a lost state file step 2 finds the past time in the name.

When `global-commands.json` is lost, step 2 rebuilds the pauses from the names.

**Accepted limits.** With a second item for one window, which only a user can add, kankan cannot tell the deletion of the ticked item from an untick, so the pause ends; and a second item ticked in the moment its window's pause ends can become a pause until the next reset. A window that the provider resets early and that is already in use again moves the end of a ticked pause to the next reset, as F§4 asks for every reading. Between two cycles (about 20 seconds), an untick followed by a tick is not noticed, and an untick followed by the deletion of the item or by the archiving of the card is lost: the item comes back ticked, and the user removes the tick again. Also within one cycle, a pause that ends while the user ticks another item of the harness is logged as one pause that goes on. A reset in the second pass of a repeated hour is taken for the first one when its reading is lost before kankan notices the tick.

## 4. The card

**Implements F§2.** `boardconfig.GLOBAL_TITLE = "Global Commands"` joins `RESERVED` (key `global_commands`): the evaluation of the `kankan` list then reports duplicates, and `kankan card add` refuses the title, without other changes. The card gets no fast-poll window. It is given no card members, neither at its creation nor later, like the other cards of the list except `Alerts` ([workflow T§20.1](workflow_spec_technical.md#201-members-and-mentions)).

`settings_setup.ensure_global_card(project, write)` follows `ensure_alerts_card`: it creates the card or rewrites a description that differs. The position is the midpoint between the uppermost `Alerts` card and the next open card of the list, `Alerts` + 65536 when no card follows, `top` without `Alerts`. `init` calls it after `ensure_alerts_card`, `doctor` as the check `global-commands-card`, and the dispatcher step only when the card is missing. All three hold `settings_setup.construction_lock` and look for the card again live before creating it, so they never create two; the dispatcher does not wait for the lock and tries again in its next cycle. Only the dispatcher step writes the checklist, its items and the state.

## 5. The consumers

**Implements F§3.**

| Place | Change |
|---|---|
| `workflow.Context` | `paused`: harness → end, from `globalcommands.paused`; `_fresh_context` keeps the cycle's value |
| `dispatcher._takers` | after rule 1, thus for `choose_type`, `roomy_types` and `stale_for` alike, the types of paused harnesses are removed from `allowed`. When none is left, the answer is the paused reason: the harness whose pause ends first, one without an end last, then the order of the types. Otherwise rules 2 to 4 and the usage rules see only the others, whose reasons are unchanged and whose usage alone is read before handing over a card |
| `dispatcher._implementer_labels` | the label also goes when the harness of its type is in `ctx.paused`; the rest of the procedure is unchanged ([workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label)) |
| `inspector_dispatch.choose`, `light_context` | a paused harness is skipped with its reason |
| `teamreview.teammates` | a paused harness is left out with the note `<harness>: paused on the Global Commands card`, also for the caller's own harness ([own-harness T§1](own-harness_spec_technical.md#1-selecting-the-teammates)) |
| `partners.availability` | the type is left out with the reason `paused`, so `partner start` and `partner continue` refuse it |

`activation` does not check the pause: an assignment already made counts as started (F§3). `fall_back`, `limit_reassign` and `static_types` do not check it either: a card they release goes through `choose_type`.

The reasons are built by one function in `messages.py`, with local time as in [harness-usage T§6](harness-usage_spec_technical.md#6-choosing-a-type).

## 6. Background readings

**Implements F§4.** `usage.refresh_due` considers every harness of `boardsettings.adapters_for` that is installed and not logged out, instead of those that serve a phase. The intervals, the cache and the reading at the end of a window do not change. `kankan status` still lists under `Usage:` the harnesses that serve a phase.

## 7. `kankan status`

**Implements F§5.** `diag.status` adds `paused`: harness → end as an ISO date, or null. `status_text` prints the line before the `Usage:` section, only when a harness is paused.

## 8. Board requirements

[kanban requirements](kanban_requirements.md), revised in the commit that adds the behaviour:
- **C8:** rename a check item, keeping its state and position. New client method `rename_check_item(card_id, item_id, name)`: `PUT /1/cards/{id}/checkItem/{idCheckItem}` with `name`. The live Trello test checks that the state and the position stay.
- **C6:** the dispatcher creates a card at a numeric position between two cards. **C9:** the description of `Global Commands`.
- No new read: the ticks come from the board snapshot (B3).

A reset that moves at every reading costs one rename per window and reading, thus at most one every 15 minutes in the background.

## 9. Test strategy

- **`tests/test_globalcommands.py`** (new), with the fake Trello, a fake `usage.resets` and the virtual clock. Item names: parsing, rounding, `day`, unknown harness, a user's item. The step: creation below `Alerts`, without `Alerts`, as last card; tick and untick; several ticks; expiry before a reading of the next window; an unused window and the 60-second margin; rename with the tick kept; unknown reset with the item ticked and unticked; a tick made just before the deletion; an item, the checklist and the card deleted while ticked, and the checklist renamed; two checklists; two items of one window with different times; two cards, with a pause that ends meanwhile; a failed untick followed by a later cycle; a harness that is missing while it is paused; a board that does not answer and a refused write; the log events; a reset in a repeated hour; the state file lost; a second run that writes nothing.
- **`tests/test_choose_type.py`:** paused alone, with another free type, with another busy type (its reason), all paused (which end is shown), a paused harness with a stale usage reading.
- **`tests/test_dispatcher_cycle.py`:** the order of the steps, the label removed from a waiting card and from a returning one, the card taken in the cycle that sees the untick, a held card that goes on.
- **`tests/test_teamreview.py`, `tests/test_partners.py`, `tests/test_inspector_dispatch.py`, `tests/test_usage.py`, `tests/test_status.py`, `tests/test_init.py`, `tests/test_doctor.py`, `tests/test_card_add.py`:** §4 to §7.
- **`tests/live/test_trello_live.py`:** `rename_check_item`.
- **By hand, before integration:** two readings of an unused Codex window some minutes apart show whether its reset moves. The rule for unused windows holds in both cases.
