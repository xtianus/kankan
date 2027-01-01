# Force start — functional specification

Card [`mEX9ezvX`](https://trello.com/c/mEX9ezvX). A card that waits only because every agent is taken, or because the usage allowance of a harness is reserved, gets a `Force start` checkbox. Ticking it makes kankan give the card to an agent all the same, starting an extra one when needed.

It changes [workflow F§4.3](workflow_spec_functional.md#43-card-checklists) (a new item of `User Commands`) and [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) (when a card is taken).

## 1. Problem and terms

In each phase, kankan limits the agents at work in two ways ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)):
- **one working agent per harness:** while a Claude agent works in `Implementation`, no other Claude agent takes a card there, except a question card ([question-slots F§2](question-slots_spec_functional.md#2-when-a-question-card-is-taken));
- **the harness's maximum:** a harness has at most the configured number of agents in that phase, including those that wait for the user.

In this file, a **slot** is the room these two limits leave for one more agent. A card that finds no slot waits, even when it is urgent or needs only a short answer. Today the user can only raise the maximum, which does not lift the first limit, or wait.

**The usage reserve** is a [feature of its own](usage-reserve_spec_functional.md): while the user reserves part of the usage allowance of a harness, its paid agents take no new card. `Force start` ignores the reserve too.

## 2. When the item appears

kankan adds the unticked item **`Force start`** to the card's `User Commands` checklist when the card waits in `Analysis`, `Implementation` or `Review` (for `Integration`, see below) and only a missing slot, a usage reserve or both keep it from starting: with one more slot and no reserve, an agent would take it now. It does so within one poll of the board, and adds the checklist when the card has none.

- It applies to task cards, question cards and merge-request cards.
- A card that is taken at once never gets the item.
- A card that waits for something else does not get it, since a tick could not start it. This covers `HOLD`, a missing description, an unfinished dependency, an overlap with a started card, an approval, and any other reason that comes before the choice of an agent. It also covers a card whose only possible agents are logged out, paused on `Global Commands`, stopped by a usage limit, out of usage allowance, not starting, or without a valid model check.
- When one harness has no slot and another cannot work for one of those reasons, the card gets the item: the first one could start. The same holds when one harness is reserved.
- Whether a harness has usage allowance left is judged by its last known reading, and an unknown allowance counts as available. After the tick, a new reading can therefore still show that the allowance is used up, and the card waits for that.
- **In `Integration`** the card gets the item only when the usage reserve alone keeps it waiting: without the reserve, an integrator would take it now, within the two limits. A card that waits for a slot there does not get it, also when a reserve holds as well. A second integrator would make the first one's synchronization and tests useless, or have its own made useless.

kankan posts no comment about the item, and notifies nobody.

## 3. When the user ticks it

Within one poll of the board, kankan gives the card to an agent without looking at the two limits or at the usage reserve. In `Integration` it ignores only the reserve, and the two limits hold as for any card.

- **The other rules hold.** The agent is chosen as for any card: the ticked `do not use` items, the implementer label, the login, the pauses, the usage limits, the used-up allowances, and the preference among the agents that remain ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)). Before kankan chooses a paid agent it may have to read the usage allowance, which delays the card by up to a minute, as today.
- **A free slot comes first.** kankan first applies the usual rules, with the limits and the reserve. Only when they give the card to nobody does it choose again, among all the agents that could take the card with one more slot and no reserve (in `Integration`, with no reserve only). In `Review`, for example, a Codex agent with a free slot takes the card even when a busy Claude agent would be the more independent reviewer.
- **The reserve stays on for everything else:** for the other cards, for the next phases of the same card, and for the team reviews and partners of the agent that was started. Under a usage reserve alone, a forced card keeps its implementer label. It does not keep it under a usage limit or a used-up allowance, which a tick does not override: the label is still removed when another implementer can take over, a reserved one included ([limit-implementer-label F§4](limit-implementer-label_spec_functional.md#4-interaction-with-force-start-usage-reserves-and-other-rules)).
- **Several ticked cards** each get an agent, unless one makes another wait for a different reason, such as an overlap of their affected files. Nothing limits how many the user can force. Each one uses its share of the machine and of the usage allowance.
- **When something else gets in the way after the tick**, for example a new dependency, `HOLD`, a usage limit or, in `Integration`, another card that took the slot, the card waits for that, and `kankan status` shows the reason. The tick stays, and the card starts as soon as the obstacle is gone.
- **Unticking** the item takes the command back until kankan has given the card to an agent. After that it changes nothing: the agent begins the card, usually within a minute or two, even if the item is still there.

**The agents already at work are not disturbed**, and no card is taken from them. The extra agent counts like any other: while it works, its harness is busy in that phase, and while it holds its card it counts towards the maximum. The other cards therefore wait until the harness is within its limits again. When the extra agent has finished its card it is closed if it is not needed, by the usual rule on idle agents.

## 4. When the item goes away

- **The card starts.** kankan deletes the item, ticked or not, when it posts the comment saying that an agent started the card. While an agent holds the card, any item with this name is deleted, also one added by hand. A tick is good for one start: when the card later waits for a slot or a reserve again, in the next phase or for a fix, it gets a new unticked item.
- **Something else keeps the card waiting**, and no agent has it. kankan deletes an unticked item. A ticked one stays until the card starts or the user unticks it, as [§3](#3-when-the-user-ticks-it) says.
- **The card leaves the lists of the four phases**, for example for `Blocked`, `Done` or `Normalization`. kankan deletes the item, ticked or not. A card that the user moves from one phase to another keeps a ticked item, which counts there.

When an agent that was given the card cannot begin it, the card goes back to its place in the list with its tick, and kankan tries again.

If the user deletes the item while the card still waits for a slot or a reserve, kankan adds it again, unticked. An item with this name that the user adds by hand to `User Commands` works like kankan's own and is deleted in the same cases. The checklist itself stays on the card when its last item is deleted, as it does today.

When Trello cannot be reached, kankan adds or deletes the item at a later poll.

## 5. `kankan status`

A waiting card keeps the reasons it shows today, such as `type claude-opus56-high busy` or `max reached`, or the reason of the usage reserve. A ticked card that still waits shows what keeps it waiting apart from what the tick ignores. A phase can show more agents than its maximum while forced cards are at work.

## 6. The user manual

The user manual explains when `Force start` appears, that a tick is good for one start, that it ignores only the two limits and the usage reserve, that `Integration` offers it only for the usage reserve and never for a missing slot, and that each forced card can start one more agent, which uses the machine and the usage allowance.

## 7. Acceptance tests

1. One Claude type serves `Implementation` and works on card A. Card B arrives and can be taken: within one poll it has the unticked item `Force start` in `User Commands`. The user ticks it: a second Claude agent begins B while the first goes on with A, and the item disappears from B.
2. As in test 1, with a maximum of 1 for Claude: B starts, and the phase shows two Claude agents. A third card gets the item. Left unticked, it waits until the agents of A and B have both finished their cards.
3. A harness has reached its maximum because all its agents wait for the user: a new card gets the item, and starts when it is ticked. The waiting agents keep their cards.
4. A card that finds a free agent is taken without ever having the item.
5. Every agent is taken. Each of these cards gets no item: one on `HOLD`, one with an unfinished dependency, one that overlaps a started card, one without a description. When the obstacle is removed and the agents are still taken, the card gets the item.
6. The only harness of the phase is logged out, or paused on `Global Commands`: the waiting cards get no item.
7. Claude is busy and Codex is logged out: the waiting card gets the item, and a tick starts a Claude agent.
8. Claude is busy and Codex is free, and the card has `do not use codex for review` ticked: in `Review` the card gets the item, and a tick starts a second Claude reviewer, never a Codex one.
9. The implementer label names a busy Claude type and Codex is free: a card back in `Implementation` for a fix gets the item, and a tick starts an agent of the label's type.
10. A card has the unticked item when the user adds `HOLD`: the item disappears. With the item ticked, it stays, the card does not start, and it starts after `HOLD` is removed.
11. The user ticks the item and unticks it before the next poll: the card does not start.
12. A forced card finishes `Analysis` and finds the implementers busy: it waits in `Implementation` with a new unticked item.
13. A card waits in `Integration` while the integrator works: it gets no item. An item that the user adds by hand and ticks does not start a second integrator: the card is taken when the first one is free.
14. A question card that waits for an implementer at its maximum and a merge-request card that waits for a busy implementer get the item, and a tick starts them.
15. The forced card is finished and no card waits: within a few polls the phase keeps at most one idle agent of that type.
16. Two waiting cards without files in common are ticked together: both start.
17. In `Review`, Claude is busy and Codex is free and may take the card: Codex takes it at once, and the card never has the item.
18. The user moves a waiting card with a ticked item from `Analysis` to `Implementation`, where every implementer is busy: the card starts there.
19. The user deletes the item while the card still waits for a slot: it is back, unticked, within one poll.
20. A card created in `Analysis` without any checklist waits for a slot: it gets `User Commands` with the item.

With the usage reserve:

21. Claude, the only harness of `Implementation`, is idle and its reserve holds: a waiting card gets the item. The user ticks it: Claude begins the card, and a second waiting card goes on waiting with an unticked item.
22. As in test 21, with Claude also at work on another card: a tick starts a second Claude agent.
23. The reserve of Claude holds and Codex is free: Codex takes the card at once, without the item.
24. The reserve of Claude holds and Claude is also paused, or has used up its allowance: the card gets no item, and a tick made before that does not start it.
25. Claude, the only harness of `Integration`, is idle and its reserve holds: a waiting card gets the item, and a tick starts it.
26. As in test 25, with a Claude integrator at work: the waiting card gets no item. When the integrator has finished and the reserve still holds, the card gets it.
27. Two cards wait in `Integration` as in test 25, and both are ticked: they are integrated one after the other, never at the same time.

## 8. Decisions

Taken by the user on the card on 2026-12-26:
- the item appears only when a tick would start the card, instead of on every queued card;
- `Integration` does not offer it for a missing slot, but only when the usage reserve alone keeps the card waiting (the second part added in a later comment);
- of the other uses considered in the first answers, none is included;
- `Force start` also ignores the usage reserve, added in a later comment. The item therefore appears also on a card that waits because of a reserve, since otherwise there would be nothing to tick.

## 9. Out of scope

- A second integrator of the same harness at work in `Integration`.
- A `Workflow` item that forces every phase of a card.
- Starting a card in spite of a used-up usage allowance or a paused harness.
- The usage reserve itself and its comment on waiting cards, which belong to the [usage reserve](usage-reserve_spec_functional.md).
- Starting a card in spite of an overlap, which `skip affected files check` already allows, or of an unfinished dependency, whose link the user can remove.
- Moving a full test run to the front of the suite warden's queue.
- A limit on the number of forced cards.
- Changing the order of the cards in a list.
