# Fast-poll window on setting and control cards — functional specification (revision of §3, §5, §6 and §9 not implemented)

## 1. Purpose

A board member who edits a setting card or a control card usually makes several changes in a row: unticking one item and ticking another, correcting a mistake, commenting. At the usual pace kankan reacts to each change about 20 to 30 seconds after it. The **fast-poll window** is a short, bounded period after a board member's activity on such a card during which kankan checks that card every few seconds, so that a run of changes gets quick feedback. The window ends by itself when the activity stops.

The revision of §3, §5, §6 and §9 fixes a window that closed before it could help: its duration was counted from the activity itself, so when kankan noticed the first activity at the usual pace, the window was already over, or nearly so, and the next change was handled at the usual pace again. The window now counts from the moment kankan notices the activity.

Extends [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies) (when a setting-card change applies), [workflow F§9.8.5](workflow_spec_functional.md#985-the-control-card) (the control card), [ops F§6](workflowops_spec_functional.md#6-board-reader) (reaction times) and [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization) (settings).

## 2. Cards with a window

A window can open on:
- the **setting cards** of the `kankan` list: `Analysis Agents`, `Implementation Agents`, `Review Agents`, `Integration Agents`, `Team Review Agents` ([agents F§4.1](workflowagents_spec_functional.md#41-the-cards)) and `Partner Agents` ([strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners));
- the **control cards** `Integration <branch>` of the `integration:` branches, while they are in the `kankan` list ([workflow F§9.8.5](workflow_spec_functional.md#985-the-control-card)).

Each card has its own window. Windows on several cards may be open at the same time. No other card has a window: task cards, question cards, merge requests and the `Alerts`, `Instructions` and `Login` cards keep their usual pace.

## 3. Opening and keeping the window open

**Activity.** A board member's activity on a card is one of:
- ticking or unticking an item of one of the card's checklists;
- posting a comment on the card.

Changes made through kankan's own Trello account never count: the ticks kankan sets when it creates or repairs a setting card, `kankan up` ticking a seed, `kankan doctor` replacing a withdrawn tick, kankan unticking a control-card item it has acted on, and every comment kankan posts (feedback such as "applied: …", refusals, errors). Other changes by a board member do not count either: editing the description or the title, adding or removing a label, moving, archiving or deleting the card, editing or deleting a comment.

**Opening.** The first activity on a card that has no window opens one. kankan notices that first activity at its usual pace, the pace at which it reads setting cards ([ops F§6](workflowops_spec_functional.md#6-board-reader)): about 20 to 30 seconds after it with the default settings, and longer when `settings_poll_seconds` is raised (about 40 to 50 seconds at 30 seconds, because the setting cards are read at the dispatcher's cycles). The window opens when kankan notices the activity, however long that took. That first change itself is handled at the usual pace. Only the checks after it are fast.

**Late activity.** An activity that kankan notices only after more than the window duration plus the usual pace (`fast_window_seconds` + `settings_poll_seconds` + `wait_poll_seconds`, 70 seconds with the defaults) opens no window: for example a tick made while kankan was stopped.

**Extending.** Every further activity on the card while its window is open restarts the window's inactivity period, from the moment kankan notices it. kankan sees activity within a window at the fast pace, so that moment is at most about 3 seconds after the activity.

## 4. What a window changes

While a card's window is open, kankan checks that card every **3 seconds** (the fast interval) instead of at its usual interval:
- **setting card:** kankan reads and judges the card at the fast interval. The rule that a card is judged only once its last change is at least 10 seconds old still applies ([agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies)), so a user still editing is not interrupted. The "applied" feedback, the `Error` of an invalid card and its removal arrive about 10 to 13 seconds after the last change, instead of 10 to 30 seconds;
- **control card:** kankan handles a ticked item, creating the merge-request card or commenting the refusal and then unticking the item ([workflow F§9.8.5](workflow_spec_functional.md#985-the-control-card)), within about 3 seconds of noticing the tick instead of at the next dispatcher cycle.

Everything else keeps its usual pace and its usual rules: dispatching cards, replies to waiting agents, the other setting and control cards without a window. Model checks, the applying of a type from the next card, `Error` and the 10-latest-comments rule of setting cards, and the handling of each control-card tick exactly once, are unchanged.

The window only speeds up checks that run anyway: a setting card's window has an effect only while kankan reads setting cards (while at least one instance runs, [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies)), and a control card's window only while the dispatcher runs.

## 5. Closing the window

A card's window closes:
- **30 seconds** after kankan noticed the last activity on it (the window duration), without any further activity. The window therefore stays open for 30 seconds after the first change is noticed, however late that was, and for about 30 to 33 seconds after each later change;
- when the card leaves the `kankan` list: moved to another list (by the user, or by kankan, such as a control card whose branch's work is all merged moving to `Done`), archived or deleted. A card that comes back to the `kankan` list has no window until a new activity opens one.

A closed window leaves no trace on the board: kankan posts no comment and sets no label when a window opens or closes.

## 6. Trello limits and errors

The fast checks are ordinary board reads and obey the same request limits, errors and retries as every other read ([ops F§6](workflowops_spec_functional.md#6-board-reader), [ops F§8](workflowops_spec_functional.md#8-errors-and-recovery)):
- when Trello asks kankan to slow down or cannot be reached, kankan waits as Trello asks, or retries at the usual pace, instead of checking every 3 seconds; it never sends more requests to keep a window's pace;
- retries and failed checks are not activity: they never extend a window, and a window still closes 30 seconds after kankan noticed the last activity even when no check succeeded meanwhile;
- several windows open at the same time cost about as much as one, so a user editing all setting cards at once does not multiply kankan's requests.

## 7. Settings

Two settings of `kankan.tune` ([ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)) control the window, listed with their description and default in both properties files like the other settings:
- `fast_poll_seconds`: the fast interval, in seconds, at least 1, default 3;
- `fast_window_seconds`: the window duration, in seconds, default 30. `0` turns the feature off: no window ever opens, and windows already open close at once.

A changed value applies from kankan's next check, without restarting kankan.

## 8. Visibility

`kankan status` lists the open windows, each with its card's name and the seconds left before it closes. When no window is open, it shows nothing about them. Nothing on the board shows a window.

## 9. Acceptance tests

1. With agents running, a board member unticks the ticked item of a harness on `Review Agents` and ticks another one. The first change is noticed at the usual pace and opens the window. The "applied" comment arrives about 10 to 13 seconds after the member's last change. A second change made 15 seconds later gets its "applied" comment about 10 to 13 seconds after it, and any change kankan makes to the card's checklist in answer to it (such as showing the efforts of a newly ticked model) appears within about 3 seconds of it.
2. A board member comments on `Analysis Agents`, or ticks an item on `Partner Agents`. A window opens on that card at the usual pace. A tick made 20 seconds after the comment is judged at the fast pace.
3. No activity follows a member's tick on a setting card for 30 seconds after kankan noticed it: the window closes, and a later tick is again noticed at the usual pace and opens a new window.
4. `kankan up` names another type for a harness and ticks it on the phase card. `kankan doctor` replaces a withdrawn ticked item. kankan posts its "applied" comment. None of these opens a window or extends an open one.
5. A board member ticks `Update from <default>` on a control card. kankan creates the merge request and unticks the item at the usual pace, and a window opens. The member ticks `Merge into <default>` 10 seconds later: kankan handles it within about 3 seconds of noticing it, then unticks it. kankan's untick does not extend the window, which closes about 30 seconds after the member's last tick.
6. A control card's branch has all its work merged while its window is open: kankan moves the card to `Done` and the window closes. A setting card the user moves out of the `kankan` list or archives during its window loses the window.
7. A member edits the description of a setting card, edits one of its comments, or adds a label: no window opens.
8. Activity on a task card, a question card or the `Alerts` card never opens a window, and those cards keep their usual pace.
9. Trello answers a fast check with a request to slow down: kankan waits as asked and sends no fast check meanwhile. The window closes 30 seconds after kankan noticed the last activity even if no check succeeded since.
10. Windows are open on all six setting cards and on two control cards at the same time. kankan stays within Trello's request limits.
11. `fast_window_seconds` set to `0`: activity on setting and control cards never opens a window and every reaction keeps its usual pace. Set back to `30`, the next activity opens a window again. `fast_poll_seconds` set to `5`: the checks within a window run every 5 seconds.
12. `kankan status` lists an open window with its card and the seconds left, and stops listing it once it closes.
13. With `settings_poll_seconds` set to `30`, a board member unticks an item of `Analysis Agents` and waits for kankan's reaction, which comes about 40 seconds later, when kankan notices the change and opens the window. Right after the reaction the member ticks another item: kankan notices it within about 3 seconds and reacts to it at the fast pace (its checklist change within about 3 seconds, its "applied" comment about 10 to 13 seconds after the tick). `kankan status` lists the window with about 30 seconds left right after it opens.
14. A board member ticks an item of a setting card while kankan is stopped and kankan starts 2 minutes later: kankan handles the tick at the usual pace and opens no window for it.

## 10. Out of scope

- Task cards, question cards and merge requests: their dispatch and the replies to their waiting agents keep their usual pace.
- A command that opens a window by hand.
- Opening a window on activity other than ticks, unticks and comments, such as moves, label changes, `HOLD` removal and description edits.
- Noticing the first activity faster than the usual pace.
