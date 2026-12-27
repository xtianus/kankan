# Global pause by harness — functional specification

Card [`BcxlXYbR`](https://trello.com/c/BcxlXYbR). The technical side is in [`global-pause_spec_technical.md`](global-pause_spec_technical.md).

## 1. Purpose and scope

When the usage allowance of a harness is nearly finished, the user may want to keep the rest for their own work. Today this takes a `HOLD` on every card, or a change on six setting cards. With this feature, one tick on a new card, **`Global Commands`**, stops kankan from giving new work to a harness, and removing the tick lets it work again. A second kind of tick ends by itself when the harness's usage allowance resets.

It builds on [harness usage and precedence](harness-usage_spec_functional.md) (card [`u6XemDxr`](https://trello.com/c/u6XemDxr)), which reads the reset times, and must be implemented after it. It changes:
- [workflow F§4.4](workflow_spec_functional.md#44-the-kankan-list): a new card in the `kankan` list;
- [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label): when the implementer label is removed;
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), "Taking a card": a paused harness takes no card;
- [skills F§4](workflowskills_spec_functional.md#4-team-review), [strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners) and [inspector F§1](inspector_spec_functional.md#1-when-kankan-inspects-an-error): a paused harness is no teammate, partner or Inspector;
- [harness-usage F§3](harness-usage_spec_functional.md#3-when-the-allowance-is-read): which harnesses are read in the background;
- [operations F§9.1](workflowops_spec_functional.md#91-user-commands): what `kankan status` shows.

## 2. The `Global Commands` card

The same checklist also has a `reserve <harness> usage above N%` item for each harness whose usage kankan can read, and the card's description explains it ([usage-reserve F§2](usage-reserve_spec_functional.md#2-turning-the-reserve-on)).

kankan creates the card in the `kankan` list, just below `Alerts`, or at the top when there is no `Alerts` card. After an upgrade it appears by itself once kankan runs again. kankan never moves it afterwards. `Global Commands` becomes a reserved name of the `kankan` list, like `Alerts`: two open cards with this name get `Error` on both, and until one of them is gone kankan does not follow the ticks of either. The pauses in force go on, and those with an end still end at their time.

The description explains how to use the card:

> Tick an item of the `Commands` checklist to give a command to kankan. It takes effect within about half a minute, while kankan is running.
>
> `pause <harness>`: the harness takes no new card and is not used for team reviews, partners or inspections, until you remove the tick. Work already started goes on to its end.
>
> `pause <harness> until … reset`: the same, but kankan removes the tick at the time shown, when that usage allowance resets. The time follows what the harness reports. The item is missing while the reset time is not known.
>
> If you tick more than one item of a harness, the longest pause counts.

The checklist **`Commands`** has up to three items for each harness kankan knows (`claude`, `codex`, `devin` where Devin is installed, and any harness added through an adapter), all unticked at first. For example:

- ☐ `pause claude`
- ☐ `pause claude until 5h reset (2026-12-24 00:10)`
- ☐ `pause claude until week reset (2026-12-24 11:00)`
- ☐ `pause devin`
- ☐ `pause devin until day reset (2026-12-24 08:59)`
- ☐ `pause devin until week reset (2026-12-27 08:11)`

The `until` items stand for the two windows of [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness): `5h` (`day` for Devin) and `week`. Times are in the time zone of the machine that runs kankan.

**What the user changes on the card.** A `pause` item, the checklist or the whole card that the user deletes, renames or archives comes back within about half a minute, with the ticks of the pauses in force: only removing a tick ends a pause by hand. Items the user adds are left alone and have no effect, unless they repeat the text of a command: then they count as that command.

## 3. Pausing a harness

A harness is **paused** while at least one of its items is ticked. When several are ticked, the longest pause counts: each `until` item loses its tick at its own time, and the harness works again when no tick is left. This is not an error and gets no comment.

While a harness is paused:
- it takes no new card in any phase, question cards and merge requests included;
- it is not asked for team reviews, and an agent cannot start or continue a partner of that harness;
- it runs no Inspector.

**What already started goes on:** a card held by an instance, whether the instance works, waits for the user or is stalled, including the answers to the user's comments; a team review, a partner or an inspection in progress. kankan still makes its small model checks when they are due ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)).

**Cards that another harness may take** go to that harness, as if the paused one did not serve the phase. **Cards that only paused harnesses may take** wait, without comments or labels, and `kankan status` shows the reason `claude paused`, or `claude paused until 2026-12-24 00:10`. When more than one harness is paused, the reason names the one whose pause ends first.

**The implementer label.** A task card that no instance holds in `Implementation`, with the implementer label of a paused harness, loses the label, as when the type no longer serves the phase. This applies to a card that comes back from a review and to one already waiting there. Any implementer allowed by the card can then take it, and gives it its own label. When the card's [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) leave only the paused harness, the card waits for the end of the pause.

**The end of a pause.** Once the tick is removed, by the user or by kankan, the harness is used as before, and the waiting cards are taken by the usual rules. Labels removed meanwhile do not come back.

The effect of a tick, or of its removal, starts when kankan notices it: within about half a minute with the default settings. A card given to an agent just before that counts as started. Pauses survive `kankan stop`, `kankan start`, `kankan up` and a restart of the machine.

## 4. Pausing until the usage reset

- **The time shown is updated** every time kankan reads the harness's usage, at least every 15 minutes while kankan runs ([harness-usage F§3](harness-usage_spec_functional.md#3-when-the-allowance-is-read)). This includes the ticked items: a pause ends at the newest time shown. kankan therefore reads in the background every harness it knows, also one that serves no phase, unless it is logged out.
- **At that time** kankan removes the tick, within about half a minute. If kankan was stopped then, it does so when it starts again.
- **A window that was not used yet.** Some harnesses report for such a window a reset that moves ahead at every reading. A ticked item does not follow it and keeps the time it shows, otherwise the pause would never end.
- **Unknown reset time.** When the reset of a window is not known, its item is removed, and it comes back unticked when the time is known again. This is the case when the harness does not report the window or its reset, when its usage cannot be read ([harness-usage F§3](harness-usage_spec_functional.md#3-when-the-allowance-is-read)), and right after a reset until the next reading. **A ticked item is never removed:** it keeps the last time it showed, and ends then.

## 5. `kankan status`

While a harness is paused, `kankan status` shows `Paused: claude until 2026-12-24 11:00, codex`. The machine-readable output has the same information.

## 6. Acceptance tests

1. On a board of an earlier version, kankan is upgraded and started: `Global Commands` appears just below `Alerts`, with the description of [§2](#2-the-global-commands-card) and, for each known harness, its items unticked and the reset times that `kankan status` shows under `Usage:`. A new `kankan init` creates the card too, and its items appear once `kankan up` has started kankan.
2. Claude and Codex serve `Implementation` and the user ticks `pause claude`. After half a minute a new card goes to Codex, although Claude would have been preferred. A card with `only use claude for implementation` waits, and `kankan status` shows `claude paused`. When the user removes the tick, Claude takes it within about half a minute.
3. While Claude is paused, a Claude instance that was working finishes its card, and one that was waiting for the user goes on after the answer. Neither takes another card.
4. While Codex is paused, the team review asked by a Claude agent leaves Codex out and says that it is paused, `codex` is not among the partners, and no inspection uses it. A Codex partner already running goes on to its end.
5. A reviewer sends back to `Implementation` a card with the label `impl: claude-opus56-low` while Claude is paused: the label is removed, and a Codex implementer takes the card and adds its own label.
6. The user ticks `pause claude until 5h reset (…)`: at the time shown the tick disappears within about half a minute and Claude takes cards again. The same happens at the next start when kankan was stopped at that time.
7. The user ticks both `until` items of Claude, then also `pause claude`: Claude stays paused after both ticks have disappeared at their times, until the user removes the last one. No comment or `Error` appears.
8. A new reading gives another reset time: the items show the new time, and a ticked one keeps its tick and ends at the new time. A reading that shows the window unused does not change a ticked item.
9. The usage of Codex becomes unknown: its unticked `until` items disappear and `pause codex` stays. When the usage is known again, the items come back unticked. An item that was ticked stays and ends at the time it showed.
10. The user deletes the ticked item `pause codex`, then archives the card: each comes back with the tick, and Codex stays paused all the time.

## 7. Out of scope

- Stopping or suspending work in progress: `HOLD` and `kankan stop` do that.
- Pausing a harness for a single phase: the switches of the setting cards do that ([harness-enable F§3](harness-enable_spec_functional.md#3-disabling-a-harness)).
- A pause that starts by itself when little allowance is left.
- Other global commands. The card and its checklist are made to receive them.
- A faster reaction after a tick, like the fast-poll window of the setting cards.

## 8. Decisions

| Decision | Source |
|---|---|
| The card, its place below `Alerts`, the checklist `Commands`, the effects on cards, team review and partners | Card description |
| Two `until` items per harness, one per window, showing the date and time of the reset, which follows every reading | User, 2026-12-23 (Q1) |
| The longest pause counts when several items are ticked, without an error | User, 2026-12-23 (Q1) |
| The implementer label of a paused harness is removed from a card that comes back to `Implementation` | User, 2026-12-23 |
| The `until` items disappear while the reset is not known and come back when it is | User, 2026-12-23 |
| Work already started goes on; a paused harness runs no Inspector | Proposed with the questions, no objection from the user, 2026-12-23 |
| A ticked item stays when the reset becomes unknown, since the last time shown is still a valid end; an unused window does not move a ticked item | Proposed in this specification |
| Deleting an item or the card does not end a pause | Proposed in this specification, as for the setting cards |
