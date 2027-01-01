# Usage reserve — functional specification

Card [`09D6w8LB`](https://trello.com/c/09D6w8LB). The technical side is in [`usage-reserve_spec_technical.md`](usage-reserve_spec_technical.md).

## 1. Purpose and scope

kankan gives cards to a harness until its usage allowance is finished, and the user is left with nothing for their own work. With this feature the user ticks an item on the [`Global Commands`](https://trello.com/c/rt2k01Zu) card to keep a **reserve**: once the harness has used a given percentage of its allowance, 80% by default, kankan gives it no new card and chooses another harness, and agents do not use it for team reviews or as a partner. Shortly before the allowance resets, what is left would be lost anyway, so the reserve is released.

It changes:
- [global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card): a new item for each harness;
- [harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card): which types take a card;
- [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label): when the implementer label is removed;
- [skills F§4](workflowskills_spec_functional.md#4-team-review) and [strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners): a harness whose reserve holds is no teammate or partner;
- [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments): a new comment;
- [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization): three new settings;
- [operations F§9.1](workflowops_spec_functional.md#91-user-commands): what `kankan status` shows.

## 2. Turning the reserve on

The checklist `Commands` of the `Global Commands` card gets one more item for each harness, after its `pause` items. The number is the harness's limit ([§3](#3-the-settings)):

- ☐ `reserve claude usage above 80%`
- ☐ `reserve codex usage above 80%`
- ☐ `reserve devin usage above 80%`

The items are created unticked, so nothing changes until the user ticks one. The reserve is on while the item is ticked. A tick, or its removal, takes effect within about half a minute while kankan is running, and survives a stop, a restart and an upgrade of kankan.

- A harness whose limit is 100 has no item, and neither has a harness for which kankan has no way to read the usage. A reading that fails, or a harness that is logged out, does not remove the item.
- When the limit changes, the item shows the new number and keeps its tick. When the limit becomes 100, the item is removed, also if it is ticked. If the limit is lowered again later, the item comes back unticked.
- As for the pauses, an item that the user deletes or renames comes back with its tick: only removing the tick turns the reserve off.
- The card's description explains the new item, also that once the percentage shown is reached the harness takes no new card and is not used for team reviews or partners. On an existing board the description is updated by `kankan doctor`, while the items appear by themselves.

## 3. The settings

**The limit of each harness.** The new setting `usage_limits` of `kankan.tune` gives, for each harness, the percentage of its allowance that kankan may use. Its default is `claude: 80, codex: 80, devin: 80`.

- A limit is a whole number from 1 to 100. A harness that is not listed has 80. Names of harnesses that kankan does not know have no effect.
- The comment above the setting in the properties files explains what the limit is, that it applies only while the item on `Global Commands` is ticked, that 80 is the value of a harness not listed, and that 100 means no reserve and no item.

**When the reserve is released.** Two more settings of `kankan.tune` give how long before a reset the reserve ends. They are the same for every harness:

| Setting | Default | Meaning |
|---|---|---|
| `usage_reserve_short_minutes` | 30 | minutes before the reset of the short window |
| `usage_reserve_week_minutes` | 60 | minutes before the reset of the week |

- A value is a whole number of minutes, 0 or more. With 0 the reserve lasts until the reset. A value as long as the window itself, for example 300 for a window of 5 hours, means that this window never holds a reserve.
- The comment above each setting explains this.

A change of any of the three settings applies within about half a minute, without restarting kankan. An invalid value is reported like that of any other setting, and the default is used.

The settings belong to the project. Other projects on the same machine have their own card and settings, even when they use the same account.

## 4. When the reserve holds

The two windows of a harness are those of [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness): the short one (5 hours, a day for Devin) and the week. With the item ticked, the reserve **holds** when at least one of these is true, where 30 minutes and 1 hour are the defaults of the settings of [§3](#3-the-settings):

- the short window is used at or above the limit, and it resets in more than **30 minutes**;
- the week is used at or above the limit, and it resets in more than **1 hour**.

Each window counts by itself. Examples with a limit of 80% and the default times:

| Short window | Week | Reserve |
|---|---|---|
| 85% used, resets in 2 h | 40% used, resets in 3 days | holds, until 30 minutes before the short reset |
| 85% used, resets in 25 min | 40% used, resets in 3 days | does not hold |
| 85% used, resets in 25 min | 82% used, resets in 3 days | holds, until 1 hour before the weekly reset |
| 50% used, resets in 2 h | 90% used, resets in 45 min | does not hold |
| 85% used, resets in 25 min | 95% used, resets in 40 min | does not hold |

- The reserve **ends** at the configured time before the reset, by default 30 minutes for the short window and 1 hour for the week; when both windows hold it, at the later of these two times. This is the time that kankan shows wherever it says until when a harness is reserved.
- A window at or above the limit whose reset time is not known holds the reserve, and the end of the reserve is then not known.
- When the usage of the harness is unknown ([harness-usage F§3](harness-usage_spec_functional.md#3-when-the-allowance-is-read)), the reserve does not hold: a failed reading never stops the work.
- A harness with nothing left in a window is **used up**, not reserved: it takes no new card until that window resets, as today, also shortly before the reset, and removing the tick does not change this.

## 5. What the reserve does

While the reserve of a harness holds, its paid types take **no new card** in any phase, question cards and merge requests included. A card goes to another type that can take it, chosen by the usual rules.

- **Types with a free model** ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)) go on taking cards, because they do not use the allowance.
- **Cards already given to an agent go on to their end**, also above the limit. The usage can therefore end higher than the limit: the reserve decides who starts a card and does not stop anyone.
- **The implementer label.** A task card that no instance holds in `Implementation`, with the implementer label of a paid type whose reserve holds, loses the label, as for a paused harness ([global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness)), but only when the card allows another implementer whose harness is not reserved, used up or paused. An implementer stopped by a usage limit or by another obstacle of its harness or model (logged out, model check not verified, model no longer free, agent type not starting) does not count, while a busy one does. That implementer can then take it, for example after a review that asks for fixes. Otherwise the card keeps its label and waits. A usage limit or a used-up allowance also removes the label from an otherwise eligible card when another implementer can take over, even when the card's `Force start` is ticked ([limit-implementer-label F§4](limit-implementer-label_spec_functional.md#4-interaction-with-force-start-usage-reserves-and-other-rules)).
- **A pause prevails:** a harness that is paused takes no card, whatever its reserve.

When the reserve no longer holds, the waiting cards are taken by the usual rules within about two minutes.

**Team reviews and partners.** While the reserve of a harness holds, its paid types are not asked for team reviews, and an agent cannot start or continue a partner of these types. Types with a free model are used as before.

- What already started goes on to its end: a team review in progress or a partner at work.
- The agent says in its comment on the card which teammates or partners it left out and why, for example `claude: usage reserved above 80% until 2026-12-26 18:50`. Without any teammate the team review is skipped, and without any partner the agent does the work itself, as when those harnesses are paused. The card goes on in both cases, without the comment of [§6](#6-when-no-agent-can-take-the-card).
- With the item ticked, a harness that is used up ([§4](#4-when-the-reserve-holds)) is left out in the same way until its window resets. With the item unticked, teammates and partners are chosen as today.
- kankan decides from its last reading of the usage, which can be up to 15 minutes old.

**`Force start`.** The item [`Force start`](force-start_spec_functional.md), which starts an extra agent for a card when every agent is taken, also ignores the reserve, in all four phases. [Its specification](force-start_spec_functional.md) says in full when the item appears and what a tick does. For the reserve:

- In `Analysis`, `Implementation` and `Review` the item appears also on a card that waits because of a reserve, alone or together with a lack of free agents. A tick ignores both.
- In `Integration` the item appears only when the reserve alone keeps the card waiting: without it, an integrator would take the card now. A tick there ignores the reserve, but never starts a second integrator of a harness that is already at work.
- A ticked card goes to a harness that is free and not reserved, if there is one. Otherwise it is given to an agent as if no reserve were on. The reserve does not remove its implementer label.
- A harness that is paused or used up still takes no card.
- As for any forced card, a tick is good for one start. The reserve stays on for the other cards, for the next phases of the same card, and for the team reviews and partners of the agent that was started.

**What else ignores the reserve.** The Inspector does, and so does the agent that `kankan release` starts, when the user asks for it, to find the test command ([release F§4](release_spec_functional.md#4-the-test-command)).

## 6. When no agent can take the card

**The waiting reason.** When the reserve is why a card waits, `kankan status` shows for it `claude usage reserved above 80% until 2026-12-26 18:50`, with the end of the reserve ([§4](#4-when-the-reserve-holds)). The time is left out when it is not known. With more than one reserved harness, the reason names the one whose reserve ends first. This reason comes before `<harness> allowance used up` when some harnesses are reserved and others used up.

**The comment.** When that is the reason shown, and no other harness that may take the card is only busy, kankan comments on the card. For example:

> kankan: no agent can take this card now, because part of the usage allowance is reserved:
> - `claude`: reserved above 80%, week 83% used; takes new cards again from 2026-12-30 10:00
> - `codex`: reserved above 80%, 5h 91% used; takes new cards again from 2026-12-26 18:50
>
> To let a harness use its reserve, untick its `reserve …` item on [Global Commands](https://trello.com/c/rt2k01Zu), or change `usage_limits` in `kankan.tune/config.local.properties`. To start only this card, tick `Force start` in its `User Commands`.

- The last sentence is there only when the card has the item `Force start` at the moment of the comment ([§5](#5-what-the-reserve-does)).
- The comment names only the harnesses that are reserved, each with the windows that hold the reserve and the end of the reserve. A paused or used-up harness is not named, because removing the tick would not free it. The file is the one that sets `usage_limits`, or `config.local.properties` when none does.
- There is no comment while another harness that may take the card is only busy with other cards, or while kankan is still checking its model or reading its usage: the card waits for it as today. A harness that is logged out, stalled by a usage limit, not able to start or refused by the model check does not prevent the comment.
- There is no comment while the card waits for something else, such as `HOLD`, a dependency or an overlap.
- The comment is posted **once per wait**, which lasts until an agent takes the card or the card leaves the list. During the same wait there is another comment only when a harness not named before becomes reserved too.
- It adds no label and no mention. Nothing is commented when the wait ends.

## 7. `kankan status`

While at least one reserve is on, `kankan status` shows, after `Paused:` and before `Usage:`, a line such as `Usage reserve: claude above 80% (in force until 2026-12-29 10:00), codex above 80%`. The part in parentheses is there only while the reserve holds, and is `(in force)` when the end is not known. The machine-readable output has the same information.

## 8. Acceptance tests

1. On a board of an earlier version, kankan is upgraded and started: `Global Commands` gets one unticked `reserve <harness> usage above 80%` item for each harness whose usage kankan can read, and cards are assigned as before. After `kankan doctor`, the card's description and the properties files explain the feature.
2. Claude and Codex serve `Implementation`. Claude has used 85% of its short window, which resets in 2 hours, and Codex 90% of its own, which resets in 3 hours. Both have used 20% of the week. A new card goes to Claude, whose window resets first. With only Claude's item ticked, it goes to Codex.
3. Each row of the table in [§4](#4-when-the-reserve-holds), with Claude as the only harness of the phase and its item ticked: the card waits when the reserve holds and is taken when it does not.
4. Claude, the only harness of the phase, has its item ticked, 85% of its short window used and 20% of the week: a card waits, `kankan status` shows the reason with the time, and the card gets one comment with the limit, the use, the link to `Global Commands` and the properties file. Many cycles and a restart later there is still one comment. The user removes the tick: Claude takes the card without other actions.
5. As in test 4, but nobody touches the item: Claude takes the card within about two minutes of 30 minutes before the reset. With `usage_reserve_short_minutes` set to 60, it takes it an hour before the reset, and `kankan status` shows that time; with 0, only after the reset.
6. The reserve of Claude holds and Codex is working on another card of the phase: a second card waits without a comment, and Codex takes it when it is free.
7. The card of test 6 waits. Then Codex, still busy, also goes over its limit with its item ticked: the card gets one comment that names both harnesses.
8. A reviewer sends back to `Implementation` a card with the label of a Claude type while the reserve of Claude holds: the label is removed and a Codex implementer takes the card. With `only use claude for implementation` ticked on the card, it keeps the label, waits and gets the comment.
9. The reserve of Devin holds, and a free Devin type serves the phase: it takes the card.
10. The user sets `usage_limits` to `claude: 90, codex: 100` while the items of both are ticked: the item of Claude shows 90% and stays ticked, the item of Codex disappears, and the item of Devin still shows 80%. With `codex: 70` later, the item of Codex comes back unticked.
11. The user deletes the ticked item of Claude: it comes back ticked, and the reserve stays on all the time.
12. A Claude agent is working when Claude goes over the limit: it finishes its card, including the answers to the user, and takes no other one.
13. The readings of Claude fail for more than 30 minutes with the item ticked: the item stays ticked, and Claude takes cards as if it were not.
14. Claude, the only harness of the phase, has its item ticked and has used 100% of its short window: the card waits with `claude allowance used up, resets …` and gets no comment.
15. The reserve of Claude holds, and `Team Review Agents` has a Claude, a Codex and a free Devin type: a Codex analyst asks Codex and Devin only, and its comment says that Claude is left out because of the reserve. With only the Claude type ticked, the team review is skipped with that reason and the card goes on. The same happens when Claude has used 100% and its item is ticked.
16. The reserve of Claude begins while a Claude partner is at work for a Codex implementer: the partner finishes. The implementer cannot start or continue another Claude partner, uses the other partners or does the work itself, and says so in its comment. After the reserve ends, it can use Claude partners again.
17. The reserve of Claude holds, and the Inspector runs on Claude: an inspection starts as before. `kankan release` can also still ask a Claude type for the test command.
18. Claude, the only harness of `Implementation`, is idle and its reserve holds: a waiting card gets the unticked item `Force start`, and the comment mentions it. The user ticks it: a Claude agent begins the card, the item disappears, and a second waiting card goes on waiting. When the first card reaches `Review`, served only by Claude, it waits for the reserve again with a new unticked item.
19. As in test 18, with Claude also working on another card: a tick starts a second Claude agent. With Claude paused, or with 100% of a window used, a ticked card waits.
20. Claude, the only harness of `Integration`, is idle and its reserve holds: a waiting card gets the item `Force start` and the comment that mentions it, and a tick starts the integration. With a Claude integrator already at work, a card that arrives gets no item, and its comment does not mention it. When that integrator has finished and the reserve still holds, the card gets the item.

## 9. Out of scope

- Stopping or pausing an agent that is already working when the limit is reached.
- Different limits for the short window and for the week, for a phase or for a single type.
- Different release times for each harness.
- Applying the reserve to inspections: a pause keeps a harness out of those too.

## 10. Decisions

| Decision | Source |
|---|---|
| A checkbox per harness on `Global Commands`; 80% by default, configurable per harness; no item at 100, as the setting's comment explains | Card description |
| The dispatcher chooses another harness; without one, a comment says what is reserved and where to change it | Card description |
| 30 minutes for the short window, 1 hour for the week, each window by itself; no reserve when both are nearer | Card description |
| The 30 minutes and the hour are configurable | User, 2026-12-26 |
| Team reviews and partners respect the reserve; the Inspector does not | User, 2026-12-26 |
| The items are created unticked | Proposed in this specification |
| One setting with all the limits, `usage_limits`; the limit counts as reached at exactly that percentage | Proposed in this specification |
| Free models ignore the reserve, as they ignore a used-up allowance | Proposed in this specification |
| The implementer label is removed when another implementer can take the card; otherwise a card returned by a review could wait for days for the weekly reset | Proposed in this specification |
| No comment while another harness is only busy; one comment per wait | Proposed in this specification, to avoid a comment on every card of the queue |
| A harness with nothing left counts as used up, not as reserved | Proposed in this specification |
| With an unknown usage the reserve does not hold | Proposed in this specification, from the rule that a failed reading never stops the work |
| `Force start` ignores the reserve | User, 2026-12-26 |
| It does so in `Integration` too, where it is offered only when the reserve alone keeps the card waiting | User, 2026-12-27, and on card `mEX9ezvX` |
| `Force start` appears also on a card that waits only because of a reserve; otherwise there would be nothing to tick | Proposed in this specification |
| A forced card's agent still respects the reserve in its team reviews and partners | Proposed in this specification: a tick is about starting the card |
| Two settings in minutes, the same for every harness; 0 keeps the reserve until the reset | Proposed in this specification |
| With the item ticked, a used-up harness is left out of team reviews and partners too; otherwise it would be skipped at 85% and asked at 100% | Proposed in this specification |
| `kankan release` ignores the reserve when it looks for the test command, because the user asks for it at the terminal | Proposed in this specification |
