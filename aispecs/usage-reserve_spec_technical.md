# Usage reserve — technical specification

Implements [usage-reserve F](usage-reserve_spec_functional.md). It builds on [global-pause T](global-pause_spec_technical.md) (the card, its items and its state) and [harness-usage T](harness-usage_spec_technical.md) (the allowances), and changes [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type), [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label), [operations T§2.5](workflowops_spec_technical.md#25-settings) (the settings) and [operations T§9.1](workflowops_spec_technical.md#91-kankan-status).

`Force start` has its own [functional](force-start_spec_functional.md) and [technical](force-start_spec_technical.md) specifications; "force-start T" is the latter. [§8](#8-force-start) connects it with the reserve.

## 1. Overview

| Part | Where |
|---|---|
| Settings `usage_limits`, `usage_reserve_short_minutes`, `usage_reserve_week_minutes` | `kankan/tune.py`, `kankan/messages.py` |
| The items `reserve <harness> usage above N%` and which of them are ticked | `kankan/globalcommands.py` |
| Whether a reserve holds, with which windows and until when | new module `kankan/reserve.py` |
| The choice of a type, the waiting reason, the implementer label, the comment | `kankan/dispatcher.py`, `kankan/workflow.py`, `kankan/dispatcherstate.py` |
| Teammates and partners | `kankan/teamreview.py`, `kankan/partners.py`, `kankan/releasefind.py` |
| `kankan status` | `kankan/diag.py` |

Every reader of a reserve goes through `reserve.py`, as every reader of a pause goes through `globalcommands.paused`. It reads files only: the state of [§3](#3-the-items-and-their-state), the settings and the usage cache. Agent commands can therefore call it.

## 2. The settings

**Implements F§3.** A new section `Usage` of `tune.SETTINGS`, after `Agents`, with three settings whose usual file is `config.local.properties`:

| Key | Default | Kind |
|---|---|---|
| `usage_limits` | `claude: 80, codex: 80, devin: 80` | new kind `usage_limits`, parsed to harness → limit |
| `usage_reserve_short_minutes` | `30` | `int`, minimum 0 |
| `usage_reserve_week_minutes` | `60` | `int`, minimum 0 |

- `usage_limits` is a comma-separated list of `<harness>: <limit>`. Spaces around the names, the colons and the commas are ignored. A name has letters, digits, `_` and `-`, and a limit is a whole number from 1 to 100. An empty value is valid and gives every harness the default. A name given twice, a missing part or a limit out of range makes the whole value invalid, and the usual handling applies (the default, and an entry of `Settings.problems`).
- `reserve.limit(settings, harness)` returns the limit of a harness, 80 when it is not listed. Nothing checks the names against the adapters.
- `Settings.get` returns the parsed mapping, and its documentation names the new type.
- The descriptions in `messages.TUNE_DESCRIPTIONS` say what F§3 asks for. The files of a project get the new lines from `init` and `doctor`, as for every setting. `project.settings` reads the files again when they change, so no restart is needed.

## 3. The items and their state

**Implements F§2.** `globalcommands.py` recognizes `reserve <harness> usage above <digits>%` beside the `pause` items, with the key `(harness, RESERVE)`. The number in the name is not read: the limit always comes from the settings. The harnesses whose items are recognized are those of the pauses, plus those in the new state.

**State.** `global-commands.json` gets the key `reserves`, the sorted list of the harnesses whose reserve is on. `load_reserves(paths)` reads it, and a missing or malformed value is empty. `load`, which returns the pauses, does not change. `save` takes the pauses and the reserves and writes both keys, and `_save` writes when either differs from what was loaded: a tick on a reserve alone is saved too, and neither kind of change loses the other. A file of an earlier version has only `pauses`, thus no reserve.

**The step `global_commands`.** `mirror`, `expire` and `follow` keep working on pauses only, so `run` gives them the items without the key `RESERVE`. For the reserves it then does this, before the state is saved:

1. An offered harness whose limit is 100, or whose adapter has no `usage`, leaves the state, whatever its items show.
2. For any other harness with an item on the card, the harness is in the state exactly when one of its items is ticked.
3. A harness without an item on the card keeps its state. This brings back a deleted item with its tick.

Rules 2 and 3 hold also for a harness that is not offered, for example because its program is missing for a while: as with `pause <harness>`, its state waits until it is offered again or the user removes the tick. **Offered** has here and in [§4](#4-whether-a-reserve-holds) the meaning of global-pause T§2: a harness of `boardsettings.adapters_for`.

A lost state file is rebuilt by rule 2.

`wanted` adds one entry per offered harness with a limit below 100 and an adapter with `usage`, after the harness's `week` item, or after its last `pause` item when that one is missing. Its name has the limit in force and its tick is the state. A change of the limit is therefore a rename, which keeps the tick. `_write` and `_position` handle the entry like the others, with one difference: an unwanted `reserve` item is deleted also when it is ticked, because F§2 removes it at limit 100. The items of a harness that is not offered are left alone, as for the pauses.

`usage_reserve_on` and `usage_reserve_off` (harness, limit) are logged when a harness enters or leaves the state. `messages.GLOBAL_DESC` gets the paragraph of F§2, and `ensure_global_card` brings it to existing boards through `doctor`.

## 4. Whether a reserve holds

**Implements F§4.** `reserve.in_force(project, view=None)` returns harness → `Reserve` for every harness that is in the state, is offered, has an adapter with `usage` and has a limit below 100. `view` is a `UsageView`, by default `usage.view(project)`.

| Field of `Reserve` | Meaning |
|---|---|
| `limit` | the limit in force |
| `windows` | the windows that hold the reserve, each with its name and the percentage used; empty when the reserve does not hold |
| `until` | when the reserve ends, in epoch seconds; `None` when it does not hold or the end is not known |
| `used_up` | whether the harness has nothing left in a window |

- A window holds when `100 - left >= limit` and its reset is unknown or more than the margin of its kind after `view.now`. The margin is the setting of [§2](#2-the-settings) in seconds.
- `until` is the latest `reset - margin` of the windows that hold, or `None` when one of their resets is unknown.
- A harness without a known allowance has no holding window, and neither has one that is used up.

`Allowance` gets the names of its two windows as the cache entry has them (`5h`, `day`, `week`, and other hours that Codex can report, such as `2h`). The defaults `5h` and `week` serve only an entry without a name. The names are left out of comparisons.

The background readings do not change. A harness whose reserve holds is no candidate ([§5](#5-choosing-a-type)), so nothing asks for a fresh reading of it: it is read every 15 minutes and after a reset. When the reserve ends, or the user removes the tick, the harness is a candidate again. If its last reading is older than two minutes, it is read before it gets a card, by the existing rule. This gives the two minutes of F§5.

## 5. Choosing a type

**Implements F§5 and the reason of F§6.** `workflow.Context` gets `reserved`: harness → `Reserve`, only for the reserves that hold. `context()` fills it from the cycle's `UsageView`, and `_fresh_context` keeps the cycle's value. A type is **held** when its harness is in `ctx.reserved` and the type is not free.

In `_takers`, the test for held types comes after the obstacles of a type (login, usage limits, model check, cost, not starting, stalled instance) and before the two about room (a `working` instance, the maximum). This order decides which harnesses the reason and the comment name:
- A harness that is logged out or refused is not held, because removing the tick would not free it.
- A harness that is both reserved and busy is held (F§8 tests 7 and 20).

The obstacles of one type move from the loop of `_takers` to a helper that returns the first one: its kind, its text and, for a model check, the status of the check. `_takers` and [§9](#9-the-comment) then judge a type in the same way. The order of the existing reasons does not change.

In the regular pass, held types are never takers. Therefore `roomy_types`, `stale_for`, the free-type shortcut, the review independence and `prefer` see the other types only, as if the held ones did not serve the phase. In the second pass of `Force start` ([§8](#8-force-start)), all of them consider the held types like any other.

**The reason.** In the regular pass, when there is no taker with room, or every taker is used up, and at least one type is held, the reason is that of the reserve. It comes before every other reason of rules 2 to 4, `harness logged out` and `max reached` included. `READING_USAGE` still wins, because a type with room may yet take the card. The harness named is the held one whose reserve ends first, one with an unknown end last, then the order of the types. `messages.py` builds the text `usage reserved above N%[ until <local time>]` in one function. The waiting reason puts `<harness> ` before it.

`assign` rechecks the choice through `decide`, as today. `activation`, `fall_back`, `limit_reassign` and `agentreports` do not look at reserves: an assignment already made counts as started, and a card they release goes through `choose_type`.

## 6. The implementer label

**Implements F§5 "The implementer label".** `_implementer_labels` also removes the label when its type is held and another type can take over. Another type can take over when all of these are true:
- `static_types` accepts it for the card without the implementer label;
- it has another harness than the label's type;
- its harness is not paused;
- it is not held;
- it is free, or its harness is not used up as far as is known;
- no other obstacle of its harness or model stops it (`_obstacle`: logged out, a usage limit from a stalled instance or a model check, model check not verified, model no longer free, agent type not starting). Being busy or at its maximum is no obstacle.

The last condition, and removal for a usage limit or a used-up allowance, are specified in [limit-implementer-label T§1](limit-implementer-label_spec_technical.md#1-predicates-in-kankandispatcherpy).

F§5 speaks of the harness of the other implementer. A free type of a harness that is reserved or used up counts as able to take over, because it takes cards anyway.

The test runs once on the snapshot and again on the card read live under the project lock. The reserve also leaves the label of a held type when the card's `Force start` is ticked; a usage limit or a used-up allowance of that type can still remove it. The rest of the procedure is that of a paused harness.

## 7. Teammates and partners

**Implements F§5 "Team reviews and partners" and "What ignores the reserve".** `reserve.left_out(project)` returns harness → reason for the harnesses of `in_force` that hold or are used up. The reason is the text of [§5](#5-choosing-a-type), or for a used-up harness the existing `allowance used up[, resets …]` text. Both come without the harness name.

| Place | Change |
|---|---|
| `teamreview.facts`, `unavailable` | `facts` takes a required keyword `reserve: bool` and reads `left_out` only when it is true. `unavailable` tests it last, for types that are not free, and returns `<harness>: <reason>` |
| `teamreview.teammates` | passes `reserve=True`. Without a teammate left, `skipped` and `notes` work as today |
| `releasefind._choose` | passes `reserve=False`: `kankan release` ignores the reserve. The keyword is required so that no new caller chooses by accident |
| `partners.availability` | the last test: a type that is not free is left out with the reason. `partner start` and `partner continue` then refuse it, because they take the types from there |
| `inspector_dispatch` | none |

Whether a type is free is decided by one function on the adapters, extracted from `dispatcher.context` and used in the three places. The skills need no change: `kankan-teamreview` already asks for the `notes`, and `kankan-partners` for the partners left out with their reasons.

## 8. `Force start`

**Implements F§5 "`Force start`"**, and [force-start T§6](force-start_spec_technical.md#6-the-usage-reserve) with the functional tests 21 to 27 of `Force start`.

- `forcestart` gets the limit `RESERVE`. `IGNORED` becomes `{SLOTS, RESERVE}` in `analysis`, `impl` and `review`, and `{RESERVE}` in `integration`.
- With `RESERVE` in `ignored`, `_takers` skips the test for held types and goes on with the tests about room. In `integration` a reserved and busy harness therefore has no room: the card is not offered the item, and a tick does not start a second integrator.
- `offered`, `stale_for` and the second pass of `decide` need no other change. The regular pass comes first, so a free harness that is not reserved takes the card (F§5). The second pass can meet an old reading of the reserved harness, and then the card waits for one reading before it starts.
- A ticked card never gets the reason of the reserve, because the second pass gives its reason. So it gets no comment either.

## 9. The comment

**Implements F§6 "The comment".**

**Which cards.** In the walk of `dispatch`, a card whose reason is that of the reserve is recorded in `CycleReport.reserve_waits`, with its phase and its held harnesses, unless another allowed type may still take it. A type may still take it when its harness is not paused, it is not held, and one of these is true:
- its first obstacle is a model check that is not finished (`needed`, `timeout` or `failed`; not `rejected`). A harness that is logged out or stopped by a usage limit does not count, whatever the state of its check;
- it has no obstacle and is free or not known to be used up. It is then only busy or at its maximum, and it counts however long that lasts: the time at which it becomes free is not compared with the end of the reserve.

**The journal.** `DispatcherState.reserve_reported`: card → `{"phase", "op", "named", "posted"}`. `named` has the harnesses of the comments of this wait.

**The step `reserve_reports`** runs after `force_start`, itself after `dependency_reports`, and before `idle`. Like `_dependency_reports`, it does nothing when `dispatch` is in the cycle's errors or when the dispatcher's lease is no longer its own:

1. An entry is dropped when its card was assigned in this cycle, is held by an instance, is closed or gone, or is not in the list of the entry's phase. This ends the wait.
2. For each card of `reserve_waits` without an entry, or whose entry, posted or not, lacks one of the held harnesses in `named`, the step writes an entry with a new operation ID, the held harnesses added to `named` and `posted` false.
3. For each card of `reserve_waits` whose entry is not posted, the comment is posted with `trello.comment_once` under the entry's operation ID, with the text of this cycle, and the entry is marked `posted`. A failure is logged as `reserve_comment_failed`, and the next cycle in which the card is in `reserve_waits` tries again.

Nothing is posted for a card that is not in `reserve_waits` in this cycle, also when its entry is not posted: it waits for something else, or another harness may take it.

An entry stays when the card waits for another reason in between, such as a harness that is only busy: the wait goes on, and the same harnesses are not commented twice.

**The text.** One line for each held harness, from its `Reserve`: the limit, the windows that hold with the percentage used, rounded down, and the end when it is known. Then:
- the link of the open `Global Commands` card of the snapshot; the name without a link when there is none, or two;
- the file of `settings.source("usage_limits")`, or `kankan.tune/config.local.properties`;
- the sentence about `Force start` when the card, read live just before the comment is posted, has the item. The snapshot was read before the step `force_start` added it, and the user may have deleted it since.

## 10. `kankan status`

**Implements F§7.** `diag.status` adds `usage_reserve`, a list with one entry per harness of `reserve.in_force`: `harness`, `limit`, `holds` and `until` (ISO date or null). It is empty when the adapters cannot be loaded. `status_text` prints the line after `Paused:` and before `Usage:`, only when the list has entries. The waiting reasons come from the dispatcher's state, as today.

## 11. Board requirements

No new endpoint. [kanban requirements](kanban_requirements.md), revised in the commit that adds the behaviour:
- **C8:** the `reserve` items are created, renamed when a limit changes and deleted at limit 100.
- **C9:** the new paragraph in the description of `Global Commands`.
- **M1:** the comment on a card that waits because of a reserve.

## 12. Known limits

- The dispatcher reads a harness again before giving it a card when the last reading is older than two minutes, so cards given within those two minutes can start above the limit. Teammates and partners rely on a reading up to 15 minutes old (F§5).
- An agent whose environment gives its harness another home than the dispatcher's finds no reading in the cache. The usage is then unknown to it, and its teammates and partners ignore the reserve. The model checks have the same limit.
- As for the pauses, an untick followed by a tick between two cycles is not noticed. An untick followed by the deletion of the item in the same interval is lost, and the item comes back ticked.
- A card that leaves its list and comes back between two cycles stays in the same wait. An assignment given back because the agent did not start ends the wait, so another comment can follow.
- When the comment was posted but the dispatcher ended before it recorded that, the next cycle finds the comment by its operation ID and does not post another. If another harness became reserved in that moment, a second comment names it, as F§6 asks.

## 13. Test strategy

All offline, with the fake board, the virtual clock and the fixtures already in these files.

- `tests/test_tune_settings.py`: the kind `usage_limits` (valid, spaces, empty, unlisted, 0, 100, 101, a name twice, a missing part, not a number), the new section added to an existing file, 0 minutes.
- `tests/test_usage.py`: the names of the windows; an entry without a name; a short window of another length.
- `tests/test_reserve.py` (new): each row of the table of F§4; exactly at the limit and exactly at the margin; both windows; unknown reset, alone and with a known one; unknown usage; used up; margins 0 and longer than the window; the limit of an unlisted harness; a harness in the state that is not offered; `left_out`.
- `tests/test_globalcommands.py`: parsing; the items created unticked in their place, on a card that already has the pause items; tick, untick, restart; rename with the tick; 100 while ticked and unticked, then lower again; an adapter without `usage`; a failed reading; a deleted, a renamed and a moved item; a lost state file; a state file of an earlier version, with only `pauses`; a reserve ticked without any change of the pauses, and the reverse; a harness without a `week` item; a harness that is not offered for a while, with its item ticked; the log events; a second run that writes nothing.
- `tests/test_choose_type.py`: F§8 test 2 with the reserve on and off; held alone, with a free type, with a more independent reviewer held, with a busy type, with a logged-out type, with a used-up type, with a type at its maximum, with a stale one, all paused; the other type's model check in each state; which harness the reason names; `stale_for` without the held harness; the second pass and `offered` with `RESERVE`, in `Integration` with an idle and with a busy integrator.
- `tests/test_dispatcher_cycle.py`: the order of the steps; the implementer label removed, kept without another type, kept with a used-up or paused other type, kept with a ticked `Force start`; the comment, its text with one and two windows, without a known end, with each properties file, with and without the `Force start` sentence; one comment over many cycles and a restart; a second one for a new harness only; a new wait; a failed post followed by a retry, by `HOLD`, by a harness that becomes only busy and by one more reserved harness; a stop between the post and its record; the item `Force start` that could not be created; a dispatcher without its lease; no comment with a busy, unchecked or unread other harness, and a comment with a logged-out harness whose check is `needed`; a Claude agent at work when the reserve begins, which goes on after the user's answer and takes no other card (F§8 test 12).
- `tests/test_teamreview.py`, `tests/test_partners.py`, `tests/test_release_find.py`, `tests/test_inspector_dispatch.py`: [§7](#7-teammates-and-partners), with a free type, a used-up harness and the item unticked; a partner already running goes on.
- `tests/test_status.py`: [§10](#10-kankan-status). `tests/test_init.py`, `tests/test_doctor.py`: the description and the properties files.
- `tests/test_force_start.py`: tests 21 to 27 of `Force start` and 18 to 20 of F§8.
- `tests/test_acceptance_index.py`: the tests of F§8.
