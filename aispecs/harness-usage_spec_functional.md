# Harness usage and precedence — functional specification (not implemented)

Card [`u6XemDxr`](https://trello.com/c/u6XemDxr). The technical side is in [`harness-usage_spec_technical.md`](harness-usage_spec_technical.md).

## 1. Purpose and scope

kankan knows that a harness has reached a usage limit only when one of its agents has already stalled on it. With this feature, kankan also knows how much of its usage allowance each harness has left and when the allowance renews. It uses this to decide which agent type takes a card, and shows it in `kankan status`.

The feature covers the assignment of cards in the four phases: `Analysis`, `Implementation`, `Review` and `Integration`. It changes:
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), "Taking a card": which types can take a card (step 1) and which one is preferred (step 2);
- [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances): a harness can stop taking new cards before any of its agents stalls;
- [operations F§9.1](workflowops_spec_functional.md#91-user-commands): what `kankan status` shows.

## 2. The allowance of a harness

Each harness reports two **windows**. For each one, it says what percentage is used and when the window resets. What is **left** is 100% minus what is used.

| Harness | Short window | Long window |
|---|---|---|
| Claude Code | 5 hours | week |
| Codex | 5 hours | week |
| Devin | day | week |

- Devin has no 5-hour window. Its daily window is used wherever this specification says "short window".
- The percentages are the ones the harness reports, also when the type in use is a free Devin model. Work done with free models does not seem to consume Devin's allowance, so Devin with a free model is usually among the harnesses with the most left.
- A window that a harness does not report, while it reports the other one, does not limit it: it counts as 100% left, with no known reset.
- A window whose reset time has passed since the last reading counts as 100% left, with no known reset, until the next reading.
- The allowance is **unknown** when the harness reports neither window, for example because it is paid per request instead of by subscription, or when it cannot be read ([§3](#3-when-the-allowance-is-read)).

## 3. When the allowance is read

- **Before handing over a card.** When a card is waiting and an agent type could take it, kankan first takes the types that could take the card by the rules that exist today, without looking at the allowance. It reads each of their harnesses that was never read or whose reading is more than 2 minutes old, and only then applies the rules of [§4](#4-which-type-takes-a-card). This also applies when a single type could take the card. It normally delays the card by less than half a minute, and never by more than one minute. Meanwhile `kankan status` shows the card's waiting reason as `reading harness usage`.
- **In the background.** While the project's dispatcher runs, the allowance of every harness that serves a phase is read at least every 15 minutes, so that `kankan status` is up to date also when no card is waiting. A harness that is used up and keeps a card waiting is read at this pace too, and again when its window resets.

Reading the allowance costs no tokens, does not touch the running agents and leaves no conversation in the harness's history. Harnesses that are logged out are not read.

**A reading that fails never stops the work.** kankan goes on using the last successful reading of that harness until it is 30 minutes old. After that, the allowance is unknown. Failed readings put no comment or label on any card.

## 4. Which type takes a card

The rules on which types are allowed and can take a card stay as they are (the `only use` items, the implementer label, one working instance per type and phase, the login, the model check, a stalled instance, the maximum). This feature adds one rule to them and changes the preference among the types that remain.

**Used up.** A harness with 0% left in either window takes no new card until that window resets, or until a new reading shows that something is left. A waiting card is taken within two minutes of a known reset. When that is why a card waits, `kankan status` shows the reason `<harness> allowance used up, resets YYYY-MM-DD hh:mm`, or `<harness> allowance used up` when the reset is not known. Cards that its agents already hold are not affected.

**Preference.** Among the types that can take the card and have room for it, kankan applies these steps in order, until one type is left:

1. **Nearly finished week.** A type whose harness has less than 10% left in its week is set aside, unless every type is in this situation. This comes before the next step: a reviewer that would stall soon is not chosen for its independence.
2. **Independent review.** In the review phase, as today, a type whose model has another maker than the implementer's is preferred, then a type of another harness.
3. **Known allowance.** Types with a known allowance are preferred to those with an unknown one.
4. **Most left.** The types are compared on the short window. If the short window of **any** of them resets within one hour, all of them are compared on the week instead. The type with the most left is chosen, together with those whose difference from it is less than 20 percentage points.
5. **First to reset.** Among those, the type whose compared window resets first is chosen. A window with no known reset comes last.
6. **Ties.** As today, the type with the fewest instances in the phase, then the order of the types.

When the allowance of every type is unknown, the choice is therefore the same as today.

**Examples.** Two or three types can take an implementation card. The percentages are what is **left**:

| Claude | Codex | Devin | Chosen | Why |
|---|---|---|---|---|
| short 70%, resets in 4 h; week 50% | short 40%, resets in 2 h; week 80% | – | Claude | 30 points more in the short window |
| short 70%, resets in 4 h; week 50% | short 55%, resets in 2 h; week 80% | – | Codex | 15 points of difference: Codex resets first |
| short 10%, resets in 30 min; week 60% | – | short 60%, resets in 4 h; week 30% | Claude | Claude resets within one hour: the week decides, 60% against 30% |
| short 41%, resets in 3 h; week 51% | short 100%, resets in 5 h; week 2% | – | Claude | Codex has less than 10% left in its week |
| short 90%, resets in 5 h; week 50% | short 75%, resets in 2 h; week 50% | short 60%, resets in 90 min; week 50% | Codex | Devin is 30 points below Claude; Codex is 15 below and resets before Claude |
| short 0%, resets in 3 h; week 50% | short 15%, resets in 4 h; week 5% | – | Codex | Claude is used up; Codex is the only one left |

## 5. `kankan status`

`kankan status` shows one line for each harness that serves a phase, under the heading `Usage:`. For example:

- `claude: 5h 41% left, resets 2026-12-24 00:10; week 51% left, resets 2026-12-24 11:00 (read 1 min ago)`
- `codex: 5h 100% left, resets 2026-12-24 04:10; week 2% left, resets 2026-12-27 00:01 (read 1 min ago)`
- `devin: day 100% left, resets 2026-12-24 08:59; week 49% left, resets 2026-12-27 08:11 (read 4 min ago)`
- `codex: unknown (<reason>)`, for example `codex: unknown (not read yet)` or `codex: unknown (reading failed)`

Times are in the machine's time zone. A window without a known reset is shown without the `resets` part, and a window that the harness does not report is left out. When the last attempt failed and an earlier reading is still in use, the line ends with `(read 12 min ago, last reading failed)`. The machine-readable output of `kankan status` has the same information.

## 6. Acceptance tests

1. With Claude Code, Codex and Devin logged in and each serving a phase, `kankan status` agrees for each one with the harness's own `/usage` screen (`/status` for Codex): the percentage left is 100% minus the percentage used, and the resets are the same moments in the machine's time zone, apart from what was used and the minutes that passed in between.
2. A card enters `Implementation` when the last readings are older than 2 minutes: the readings shown by `kankan status` right after the claim are newer than the card's arrival, and the card is claimed within one minute of the time it would have been claimed without this feature.
3. Each row of the table in [§4](#4-which-type-takes-a-card), with those allowances: the card goes to the type in the "Chosen" column.
4. In review, the implementation was made by a Claude type. All the short windows reset in 3 hours. Claude has 90% left in the short window and 60% in the week.
   - Codex has 30% left in the short window and 40% in the week: the Codex type takes the card, because it is independent.
   - Codex has 30% left in the short window and 5% in the week: the Claude type takes the card.
5. The only harness allowed for a card has 0% left in its short window: the card waits, and `kankan status` shows the "used up" reason with the reset time. Within two minutes of the reset, the card is taken without the user doing anything.
6. The reading of one harness fails for more than 30 minutes: `kankan status` shows it as unknown, a card that this harness and another one with plenty left could take goes to the other one, and a card that only this harness may take is taken by it. No card gets a comment or a label about the failure.
7. No harness has a successful reading in the last 30 minutes: the cards are assigned as before this feature.
8. After a day of readings, the harness's lists of past conversations contain none made by them, and the running agents' screens show no trace of them.

## 7. Out of scope

- Team review, partners and the Inspector choose their types as today.
- An agent that already holds a card is never stopped or replaced because its allowance is low. `Resume` labels, stalls and `Reassign to another agent` stay as they are.
- Choosing a cheaper model or a lower effort when little is left.
- Limits that a harness applies to a single model, paid credits and spending caps. An agent that meets one of them stalls as today.
- Settings for the thresholds and the reading times of this feature.

## 8. Decisions

| Decision | Source |
|---|---|
| The most allowance left wins; under 20 points of difference, the first to reset; the week is compared when the 5-hour reset is within one hour | Card description |
| A window at 0% stops new cards; under 10% of the week, a type takes a card only when no other type can, also in review | User, 2026-12-23 (Q1) |
| One candidate that resets within one hour is enough to compare all of them on the week | User, 2026-12-23 (Q2) |
| The allowance comes after the preference for an independent review (except for a nearly finished week, see the row on 10%) and before the number of instances and the order of the types | User, 2026-12-23 (Q3) |
| Devin's daily window stands for the 5-hour one, with the percentages Devin reports | User, 2026-12-23 (Q4) |
| Shown in `kankan status`; a failed reading never stops the work; only the four phases change | Proposed with the questions, accepted by the user, 2026-12-23 |
| The reading times (2, 15 and 30 minutes), and reading also when a single type could take the card | Proposed in this specification |
