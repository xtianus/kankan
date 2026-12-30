# Waiting card title prefix — functional specification (not implemented)

Card [`TufFZJQF`](https://trello.com/c/TufFZJQF). A card waiting for its turn in a phase list gets the title prefix `🚦 ` until an agent starts it or it stops waiting.

It changes [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix) (a prefix for queued cards waiting for their turn), [workflow F§5.1](workflow_spec_functional.md#51-normalization) (normalizing a card removes a leading `🚦 ` before adding `✅ `), [workflow F§15](workflow_spec_functional.md#15-acceptance-tests) (acceptance test 24, where queued cards previously had no prefix), [done-prefix F§2](done-prefix_spec_functional.md#2-behaviour) (leftover waiting prefixes in `Blocked` and `Done`) and [operations F§5.1](workflowops_spec_functional.md#51-kankan-reconcile) (how `kankan reconcile` treats the waiting prefix).

## 1. Problem and prefix

In `Analysis`, `Implementation`, `Review` and `Integration`, a card that no agent holds carries no title prefix ([workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix)). On the board it looks the same whether it is queued and ready to run next, waiting for an overlapping card or an unfinished dependency, paused on `HOLD`, waiting for user approval, missing a description, or unable to start because every harness is paused or logged out.

This feature adds the waiting prefix **`🚦 `** (the traffic-light icon followed by one space) at the front of the title of a card waiting for its turn. If the card also carries kankan's own fast-poll indicator `🔥 ` (which can only happen transiently when a setting card with an open fast-poll window is moved into a phase list before indicator cleanup finishes), kankan's `🔥 ` stays in front of `🚦 ` as [fast-poll-indicator F§2](fast-poll-indicator_spec_functional.md#2-title-indicator) says; a user-authored `🔥` is part of the title and comes after `🚦 `.

## 2. When the prefix appears

kankan adds `🚦 ` to the title of an open card in `Analysis`, `Implementation`, `Review` or `Integration` that no agent holds when the card is waiting for its turn for any of the following reasons. It does so within one poll of the board.

- **Missing slot or usage reserve:** the card is ready for dispatch (passes every check before agent selection), no agent took it, and if the two slot limits (one working agent per harness in the phase, and the harness's maximum, [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)) and the usage reserve ([usage-reserve F§4–§5](usage-reserve_spec_functional.md#4-when-the-reserve-holds)) were ignored, at least one agent type could take it and is either free or belongs to a harness whose last known usage allowance is not used up (an unknown allowance, or a window whose reset time has passed, counts as available, [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness) and [F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)).
  - Unlike `Force start` ([force-start F§2](force-start_spec_functional.md#2-when-the-item-appears)), this includes a **missing slot in `Integration`**: a card waiting in `Integration` while the integrator works on another card gets `🚦 `.
  - A card waiting because an instance of the phase is in `waitingtests` and blocks the slot ([suitewarden F§6](suitewarden_spec_functional.md#6-other-cards-meanwhile)), or because blocked idle instances fill the harness maximum ([agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens)), counts as a missing slot and gets `🚦 `.
  - When one harness cannot take the card only because of a missing slot or a usage reserve, and another harness cannot work for another reason (for example logged out, paused, stopped by a usage limit or out of allowance), the card still gets `🚦 `: the first harness could start once its slot or reserve clears.
- **File overlap:** in `Implementation`, the card's waiting reason is an overlap with an earlier started card ([overlap-wait F§2](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card)).
- **Unfinished dependencies:** the card's waiting reason is `dependency` ([dependency-waits F§2](dependency-waits_spec_functional.md#2-when-the-card-waits-and-what-the-board-shows)), either in `Implementation` before dispatch or in `Analysis` after analysis is complete and the analyst has been released. This includes a dependency wait whose check is temporarily pending or whose attachment has a dependency problem, until the problem is resolved or the attachment is removed.

Further rules:

- It applies to task cards, question cards and merge-request cards. Control cards never get `🚦 `.
- A card taken at once by an agent never gets `🚦 `.
- A card actively held by an agent does not get `🚦 `; it carries its instance prefix (`👷 `, `😴 `, `🟢 `, `⚪ ` or `🧪 `). While a newly assigned agent is still starting up and has not yet started the card (see [§3](#3-when-the-prefix-goes-away-and-title-handling)), an existing `🚦 ` stays in place until `👷 ` replaces it.
- A card waiting for something else does not get `🚦 `. This covers `HOLD`, a missing description, invalid agent headings, an invalid `integration:` label, an uncompleted merge, a card branch problem, reassignment in progress, waiting unheld for user approval or for new user input on a reassigned answered question ([limit-reassign F§4](limit-reassign_spec_functional.md#4-continuing-the-work)), agent restrictions or an implementer label that leave no eligible agent ([unavailable-agents F§2](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck)), and a phase with every harness disabled. When a higher-precedence reason such as `HOLD`, a missing description, invalid headings or an invalid `integration:` label takes precedence over a dependency or an overlap, the card does not get `🚦 `.
- When the card reaches agent selection (that is, its waiting reason is not `dependency` or an overlap), it does not get `🚦 ` if its only possible agents cannot work because they are logged out, paused on `Global Commands`, stopped by a usage limit, out of usage allowance, repeatedly failing to start, or without a valid model check. A card already waiting on `dependency` or an overlap keeps `🚦 ` even when the phase's harnesses are paused or otherwise unavailable, because that wait precedes agent selection.
- **While reading harness usage:** while kankan is reading usage allowances before choosing a paid agent (up to a minute), it leaves `🚦 ` as it is — neither adding nor removing it — so the title does not flicker until the reading settles.
- **With `Force start` ticked:** a forced card that an agent takes gets no `🚦 `. A forced card that still waits for a qualifying reason (a missing slot in `Integration`, an unfinished dependency, or a file overlap) gets or keeps `🚦 `. A forced card that waits for a non-qualifying obstacle (such as `HOLD`, a paused harness, or a fresh usage reading showing the allowance is used up) loses `🚦 ` once that state is known.
- Cards outside the four phase lists (`Normalization`, `Blocked`, `Done`, `kankan`, and the user's own lists) never get `🚦 `.

kankan posts no comment about `🚦 `, and notifies nobody.

## 3. When the prefix goes away and title handling

- **Assigned to an agent:** when an agent starts the card, its working prefix `👷 ` replaces `🚦 `. While an assignment is starting up and before the agent has started the card, `🚦 ` stays in place so it does not flicker if startup fails and returns the card to the queue. If startup fails and returns the card to the queue, `🚦 ` stays if the card still qualifies and is removed within one poll if it no longer does (for example if the harness can no longer start). If `HOLD` is added or the card is moved to `Blocked` or `Done` while startup is in progress, startup gives the card back and `🚦 ` is removed within one poll once the card is unheld.
- **No longer waiting for a qualifying reason:** when a card in a phase list stops waiting for a reason in [§2](#2-when-the-prefix-appears) without being taken by an agent (for example `HOLD` is added, every possible harness is paused or logged out while waiting for a slot, an error appears, or an approval is awaited), kankan removes `🚦 ` within one poll.
- **Leaves the phase lists:** when a card moves to `Blocked` or `Done` (moved by kankan, such as a question card finished with `Question done`, or moved by the user), kankan removes `🚦 ` within one poll, unless an active instance still holds the card there (in which case the instance keeps its own prefix until it finishes, [done-prefix F§2](done-prefix_spec_functional.md#2-behaviour)). When a card moves to `Normalization` while normalization is enabled, normalizing the card removes any leading `🚦 ` before adding `✅ `. When the user moves a waiting card with `🚦 ` directly from a phase list to a user's own list, kankan does not modify it there.
- **User edits, manual removal and stacked prefixes:**
  - Unlike the instance prefixes of [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix), if the user removes `🚦 ` from the title while the card still waits for a qualifying reason, kankan puts `🚦 ` back at the next poll.
  - When adding `🚦 ` to a waiting card in a phase list that carries stale workflow prefixes (such as a leftover `👷 ` with no live holder or a leftover `✅ `), kankan replaces those leading workflow prefixes with `🚦 ` (preserving any owned outer `🔥 `), so prefixes never stack as `👷 🚦 ` or `✅ 🚦 `.
  - If the user replaces an active holder's instance prefix (such as `👷 `) with `🚦 ` while the agent still holds the card, kankan follows [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix): it leaves the title alone until the holder's state next changes (when the new instance prefix replaces `🚦 `) or the holder releases the card.
  - As for the other workflow prefixes ([done-prefix F§2](done-prefix_spec_functional.md#2-behaviour)), kankan cannot tell `🚦 ` from the same icon typed by the user at the start of a title in the four phase lists, `Normalization`, `Blocked` and `Done` (cards in the `kankan` list and in the user's own lists are never stripped of a user-typed `🚦 `). In those lists kankan removes `🚦 ` (including after an owned `🔥 `) when the card does not qualify, and does not duplicate an existing `🚦 ` when adding it. The rest of the title is preserved. The existing title edit race of [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix) applies.
- **Omitted in kankan's text:** wherever kankan uses a card's title (`kankan status`, commit messages, dependency and overlap comments, and other comments), it omits `🚦 `, as it omits every other kankan title prefix ([workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix)).
- **Trello errors:** if Trello cannot be reached or refuses a title update on one card, kankan continues with the other cards and brings the title into line at a later poll.

## 4. Stale prefixes and `kankan reconcile`

Unlike the instance prefixes (`👷 `, `😴 `, `🟢 `, `⚪ `, `🧪 `), `🚦 ` marks a queued card's waiting state and does not indicate that an instance holds the card:

- In `Analysis`, `Implementation`, `Review` and `Integration`, `🚦 ` is never reported by `kankan reconcile` as a stale prefix or as a stranded card, including when kankan is stopped or the card has no local record yet, and `kankan reconcile` in repair mode leaves `🚦 ` alone there.
- In `Normalization`, `kankan reconcile` ignores `🚦 ` (leaving cards there to normalization, as it does for `✅ `).
- In `Blocked` and `Done`, `🚦 ` appearing anywhere among a card's leading workflow prefixes (alone, before or after `✅ ` or an instance prefix, and after any owned `🔥 `) is a leftover prefix when no running instance holds the card: kankan removes it at regular polls, `kankan reconcile` reports it as a stale prefix, and `kankan reconcile` in repair mode removes it (along with any stale instance prefix). As in [done-prefix F§2](done-prefix_spec_functional.md#2-behaviour), removing a leftover `🚦 ` in `Blocked` or `Done` leaves `✅ ` in place; normalization's separate rule still removes a leading `✅ ` in `Blocked` and `Done` at regular polls.

## 5. User manual

The user manual lists `🚦 ` alongside the other card title prefixes (`👷 `, `😴 `, `🟢 `, `⚪ `, `🧪 `, `✅ `, `🔥 `) and explains:
- when it appears (waiting for a slot, usage reserve, file overlap or unfinished dependency in a phase list, including waiting for the integrator in `Integration`);
- what does not show it (`HOLD`, errors, user approvals, or unavailable harnesses such as paused or logged-out harnesses);
- when it is removed (replaced by `👷 ` when an agent starts the card, or removed when the card stops waiting or moves to `Blocked` or `Done`);
- that removing `🚦 ` by hand while the card still waits puts it back at the next poll, and that kankan's `🔥 ` indicator precedes `🚦 ` if both appear.

## 6. Acceptance tests

1. Claude is the only harness configured for `Implementation` and works on card A; eligible card B arrives: within one poll B's title gets `🚦 `. When an agent starts B, `🚦 ` is replaced by `👷 `. The same holds in `Analysis` and `Review`, when a harness has reached its maximum because its agents wait for the user, and when a `waitingtests` instance holds the slot.
2. One integrator works in `Integration` (no other harness is free) and eligible card B arrives: within one poll B gets `🚦 ` (and no `Force start`). When the integrator finishes the first card and starts B, `🚦 ` is replaced by `👷 `.
3. Claude, the only harness of a phase (including `Integration`), is idle and its usage reserve holds: a waiting card gets `🚦 `. When the user ticks `Force start` and an agent starts the card, `🚦 ` is replaced by `👷 `.
4. In `Integration`, the integrator is busy and a waiting card has `Force start` ticked: the card gets or keeps `🚦 ` until the integrator starts it. A forced card in `Implementation` that still waits for an unfinished dependency or a file overlap also gets or keeps `🚦 `; one whose fresh usage reading shows the allowance is used up loses `🚦 ` once the reading settles.
5. In `Implementation`, card B overlaps started card A (even when an implementer is idle): B gets `🚦 `. Once A finishes and an implementer starts B, `🚦 ` is replaced by `👷 `.
6. A task card with an unfinished dependency completes `Analysis` (analyst released) and waits in `Analysis`: it gets `🚦 `. A queued task card in `Implementation` waiting on an unfinished dependency (including a dependency problem or a pending check) also gets `🚦 `. Once dependencies are satisfied, the card in `Analysis` moves to `Implementation`: it loses `🚦 ` when taken (or keeps `🚦 ` if it waits again for a qualifying reason in `Implementation`, and loses `🚦 ` within one poll if it waits there for a non-qualifying reason).
7. A card that finds a free agent on arrival is taken without ever getting `🚦 `.
8. Every agent is busy. None of these cards gets `🚦 `: a card on `HOLD`, a card without a description, a card with invalid agent headings, a card with an invalid `integration:` label, a card with an uncompleted merge or branch problem, a card whose reassignment is in progress, an unheld card awaiting user approval, a reassigned answered question waiting for new user input, a card whose `do not use` items or implementer label leave no eligible agent, or a card in a phase with every harness disabled. Adding `HOLD` to a card that has `🚦 ` (whether waiting on a slot, reserve, overlap or dependency) removes `🚦 ` within one poll; removing `HOLD` while it still waits restores `🚦 `. A card with both a missing description (or invalid headings) and an unfinished dependency or overlap does not get `🚦 `.
9. The only harness of a phase is paused on `Global Commands`, logged out, stopped by a usage limit, out of usage allowance, repeatedly failing to start, or without a valid model check: cards waiting at agent selection get no `🚦 `. Pausing a busy harness removes `🚦 ` from cards waiting for a slot or reserve within one poll, while a card waiting on a dependency or file overlap keeps `🚦 `. When Claude is busy (or reserved) and Codex is logged out or paused, the waiting card still gets `🚦 `.
10. While kankan is reading harness usage allowances for a card, a card without `🚦 ` does not get it and a card with `🚦 ` keeps it until the reading finishes.
11. A question card waiting for an implementer at its maximum and a merge-request card waiting for a busy implementer get `🚦 `, replaced by `👷 ` when taken. Ticking `Question done` on a waiting question card moves it to `Done` and removes `🚦 `. A control card moved into a phase list never gets `🚦 `.
12. The user edits a waiting card's title to remove `🚦 ` while it still waits: within one poll `🚦 ` is back, preserving the rest of the title edit. A card that already starts with `🚦 ` does not get a second `🚦 `. A user-typed leading `🚦 ` on a non-qualifying card in a phase list (for example on `HOLD`) is removed within one poll. A waiting card in a phase list carrying a stale `👷 ` or leftover `✅ ` becomes `🚦 <title>` without stacking prefixes.
13. A card with `🚦 ` is moved to `Blocked` or `Done`: at a regular poll `🚦 ` is removed. `kankan reconcile` reports `🚦 A` in `Blocked` and `🚦 B`, `✅ 🚦 E`, `🚦 ✅ F`, and `👷 🚦 G` in `Done` as stale prefixes, and when `kankan reconcile` repairs they become `A`, `B`, `✅ E`, `✅ F`, and `G` (a regular poll turns `✅ E` and `✅ F` into `E` and `F` by the normalization rule). A card with `🚦 ` moved to `Normalization` (when enabled) gets `✅ ` in place of `🚦 `.
14. A card titled `🚦 A` in `Analysis` (with or without a local record, and while kankan is stopped) is reported by `kankan reconcile` as neither a stale prefix nor a stranded card, and when `kankan reconcile` repairs its title is left alone.
15. A card titled `🚦 D` in a user's own list (including one dragged there directly from a phase list) or in the `kankan` list keeps its title at regular polls and when `kankan reconcile` repairs. An archived card keeps the title it was archived with.
16. A waiting card with `🚦 ` is assigned to an agent that is starting up: `🚦 ` stays in place until the agent starts the card and replaces it with `👷 `. If startup fails and returns the card to the queue, `🚦 ` stays if the card still qualifies and is removed within one poll if it no longer does (for example because the harness is now unable to start or `HOLD` was added during startup).
17. A waiting card with `🚦 ` is moved by the user from one phase list to another (for example `Implementation` to `Review`): it loses `🚦 ` (replaced by `👷 `) if taken there, keeps `🚦 ` if it waits for a qualifying reason there, and loses `🚦 ` within one poll if it waits for a non-qualifying reason there (such as a paused harness).
18. A card waiting in a phase list whose title starts with a user-authored `🔥` becomes `🚦 🔥 <title>`, preserving the user's `🔥`. If a setting card carrying kankan's own `🔥 ` indicator is transiently in a phase list and qualifies as waiting, `🔥 ` stays in front (`🔥 🚦 <title>`) and `🚦 ` is removed beneath `🔥 ` when it stops qualifying.
19. Wherever kankan uses the title of a waiting card (`kankan status`, commit messages, dependency and overlap comments, and other comments), `🚦 ` is omitted.
20. If Trello refuses a title rename for one waiting card, other waiting cards still get or lose `🚦 `, and a later poll brings the failed card into line.

## 7. Decisions

Taken by the user on card `TufFZJQF` on 2026-12-30:
- `🚦 ` also appears in `Integration` when a card waits for a busy integrator (missing slot), unlike `Force start`;
- `🚦 ` appears for missing slots, usage reserves, file overlaps and unfinished dependencies, and not for unavailable harnesses (paused, logged out, usage limit, used-up allowance, unverified model), `HOLD`, errors or awaiting user approval/input;
- if the user manually removes `🚦 ` while the card still waits, kankan puts `🚦 ` back at the next poll.

Refinements proposed by this specification (for approval with it):
- while an assigned agent is starting up and has not yet started the card, `🚦 ` stays in place until `👷 ` replaces it, avoiding flicker if startup fails and returns the card to the queue;
- while kankan is reading harness usage allowances, `🚦 ` is left unchanged until the reading settles;
- a `dependency` wait includes pending dependency checks and dependency problems until resolved or removed, and `dependency` / overlap waits keep `🚦 ` even when the phase's harnesses are unavailable because those waits precede agent selection.

## 8. Out of scope

- Searching the user's own lists for leftover `🚦 ` prefixes, or renaming archived cards.
- Distinguishing a user-typed leading `🚦 ` in the four phase lists, `Normalization`, `Blocked` and `Done` from kankan's own waiting prefix.
- Showing `🚦 ` for unavailable harnesses (paused, logged out, usage limit, allowance used up, unverified model) or for `HOLD`, errors or user approvals.
- Changing when `Force start` is offered (in particular, `Integration` still offers `Force start` only for a usage reserve, not for a missing slot).
- Showing queue position or the waiting reason inside the card's title.
