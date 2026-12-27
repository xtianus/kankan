# Agents that stop before finishing — functional specification (not implemented)

An agent gives a card back only when the card is suspended. An agent that ends its turn without telling kankan anything is told to go on after two minutes, and the user hears about it only when it stops again. `kankan status` shows that an agent is stopped, and since when.

It changes [agents F§5.2](workflowagents_spec_functional.md#52-states) (what `kankan status` shows), the inactivity rule of [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [background work F§3](background-work_spec_functional.md#3-what-kankan-does) (when and how often an agent is reminded), and the skills of [skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow) and the reviewer.

## 1. Problem

On 2026-12-27 the reviewer `review-codex-2` held card `jl3nhqhZ`. Nothing prevented it from working: no crash, no usage limit, no question of its harness. Times are local, one hour ahead of UTC.

- At 20:04 and at 20:05 it gave the card back in the middle of the review, saying that the review was not complete. kankan accepted both times and gave the card to the same agent again within 17 seconds, with nothing on the card.
- At 20:07, on its third start, it wrote "The review is not complete" and ended its turn without telling kankan anything. At 20:17 the card got `Error`. It stayed there for almost four hours and held back three overlapping cards, while `kankan status` showed the agent as `working`.
- At 00:03 the user told it in its terminal to continue. It resumed the review, then gave the card back once more within seconds.

It was not a single case. The audit log of that day records a card given back without a suspension five times, by two Codex reviewers and on two cards.

## 2. Giving a card back

An agent can give a card back only when the card is suspended, that is when at least one of these is true:

- the card has `HOLD`;
- the user moved the card to another list, archived it or deleted it;
- an analyst holds the card and the user gave it the `question` label;
- kankan asked the agent to give the card back, also when the reason has gone since (for example `HOLD` was removed a moment later).

It holds for every phase and every kind of card, question cards included. In these cases giving back works as today, and it does not matter whether kankan's request reached the agent before the agent noticed the suspension by itself.

In every other case kankan refuses. The agent keeps the card, a full test run it asked for goes on, nothing changes on the card, and the agent reads:

> this card is not suspended (no `HOLD`, no move by the user, no request from kankan), so it cannot be given back. Unfinished work is no reason to stop: go on with the task until it is finished. If something prevents you from going on, run \<commands\>.

\<commands\> names what the agent can use in its phase:

| Agent | \<commands\> |
|---|---|
| analyst | `kankan ask` or `kankan fail` |
| implementer, reviewer | `kankan ask`, `kankan block` or `kankan fail` |
| integrator | `kankan block` or `kankan fail` |
| question card | `kankan fail` |

Each of these tells the user on the card, so an agent can no longer drop a card in silence.

**No repeated assignment.** Because only a suspension gives a card back, a card returns to the queue only after an action of the user, and is taken again only when the user ends the suspension. The loop of [§1](#1-problem) cannot happen, so kankan needs no limit on the number of times a card is given back and no preference for another agent type afterwards.

A user who wants to take a card away from its agent puts `HOLD` on it, as today. Telling the agent in its terminal to give the card back is not enough.

## 3. The reminder

An agent has **stopped** when its turn ended, its screen is ready for input, and it told kankan neither that it finished nor that it waits.

Two minutes after an agent stopped, kankan writes one reminder in its terminal. The two minutes cannot be configured. When the user set an inactivity time shorter than that (10 minutes by default), the reminder comes at the inactivity time.

| The stopped agent | The reminder |
|---|---|
| works on a card | text A |
| works on a card, and its screen shows that a process it started is still running | text B, the one of today |
| was asked to give the card back | the same request again |

Text A:

> kankan: you stopped without telling kankan that your task is finished, or why you cannot finish it. Go on with the task now, in this turn, until it is finished, then run the command that ends your phase. Unfinished work is no reason to stop. If something prevents you from going on, run \<commands\>.

- \<commands\> is that of [§2](#2-giving-a-card-back).
- While a file of the card waits for the user's approval, text A ends with: "If you only answered a comment about the file waiting for approval and changed nothing, run `kankan wait`."
- On a question card, "run the command that ends your phase" reads "answer with `kankan answer`".

Text B:

> kankan: your turn ended without a signal while a process you started is still running. Wait for it to finish, or stop it if you no longer need it, then go on with your task or signal kankan. Do not end your turn while it runs.

**Once per message.** An agent gets at most one reminder, of whatever text, after each message that sets it to work: the start of its task, the user's answer or comment, an approval, the result of a full test run, a request to give the card back, or something the user typed in its terminal. An agent that needs a second reminder for the same message gets none: [§4](#4-when-it-stops-again) applies. An agent restarted on its card begins its task again, so it can be reminded again.

**When the user is at the terminal.** kankan writes no reminder when the user typed in the agent's terminal less than a minute before the agent stopped, or at any time after. The user may have interrupted the agent on purpose, or be talking to it. [§4](#4-when-it-stops-again) then applies as if the reminder had been written.

**Who gets none.** No reminder goes to an agent that:

- waits for the user, for an approval or for a full test run, including one that kankan itself puts back to waiting because it forgot to say so;
- is stopped by a usage limit or logged out;
- shows an unrecognized screen or a question of its harness, or stopped just after such a question: that stop becomes a question to the user, as today;
- holds no card.

The reminder is otherwise an ordinary message of kankan: it is written only while the screen is still ready, only if the agent has told kankan nothing in the meantime, and it is recorded in the audit log.

## 4. When it stops again

An agent that stays stopped for the inactivity time (10 minutes by default) after the reminder, or stops again later for that time without a new message, is reported to the user. The card gets `Error` with this comment:

> kankan: agent stopped without a signal, also after a reminder; it needs a look. Attach to its session (`tmux attach -t <the instance's session>`) and tell it to go on.

- When no reminder was written because the user was at the terminal, "also after a reminder" is left out and the time counts from the stop.
- When a process of the agent is still running, the comment is the one of today, which says so.
- For an agent asked to give the card back, the time is three times longer, as today.
- On a **question card** there is no `Error` and no comment. The agent gets the reminder, and if it stops again the user's next comment wakes it, as today.

**After the `Error`.** When the agent works again and then stops again, the rules start over: the card can get another reminder, when there was a new message, and another `Error` comment. Today a second stop after an `Error` is never reported. The `Error` label stays until the user removes it or the card moves on, as today.

## 5. `kankan status`

An agent stopped for at least one minute is shown as `stopped` instead of `working`, with the time it stopped and, once kankan reminded it, the time of the reminder:

```
    review-codex-2         alive       stopped      jl3nhqhZ cache warm until 20:37 (stopped since 2026-12-27 20:07, reminded at 2026-12-27 20:09)
```

- The time is that of the first stop: an agent that ignores the reminder keeps it. It is shown until the agent works again or tells kankan something, also after the `Error`.
- It is shown for question cards and for an agent asked to give its card back too.
- Shorter stops are not shown, since kankan resolves most of them by itself within a minute.
- A stopped agent still counts as working when kankan looks for an agent for another card, and its card keeps the title prefix of a working one, as today.
- The machine-readable output adds the two times and keeps the state `working`.

## 6. What the agents are told

- The general skill tells every agent, in every phase: unfinished work is never a reason to end the turn or to give the card back; a turn ends only after the command that finishes the phase, asks the user, reports a problem or starts a wait succeeded; giving the card back is refused without a suspension; and what a reminder of kankan asks for.
- The reviewer's skill adds that an incomplete review is never a reason to stop, to give the card back or to ask the user whether to go on: the reviewer makes the remaining passes in the same turn. The general rule covers it, but the incident happened between two passes, where the skill asks for a long repeated effort.

## 7. Decisions

The card left the first three to the analysis. The user can change any of them in a comment.

- **Two minutes.** Long enough for the stops that kankan resolves by itself (the longest takes one minute), short against the 10 minutes of the inactivity time. It is not a setting, since no reason to change it is known.
- **One reminder per message**, not one per card. An implementer can hold a card for hours and through several answers, so one for the whole time would leave most of it uncovered. It cannot loop: after a reminder only the user, a test result or a restart gives the right to another one.
- **The reviewer's skill repeats the rule** ([§6](#6-what-the-agents-are-told)).
- **A running process no longer delays the reminder.** [Background work F§4](background-work_spec_functional.md#4-decisions) waited for the whole inactivity time because the agent might wake up by itself. Early text B costs little: the agent waits for the process within its turn, as its skill already asks.
- **Question cards get the reminder**, which today they do not. A question agent that stops without answering leaves the user waiting for an answer that does not come. The conversation still goes on without `Error`.
- **An agent asked to give its card back is reminded too**, so that a suspension is not held up for half an hour by an agent that saved its work and forgot the last step.

## 8. Acceptance tests

Giving back:

1. A reviewer gives its card back in the middle of the review, on a card without `HOLD`: kankan refuses with the message of [§2](#2-giving-a-card-back), the card stays with the same agent and nothing changes on it.
2. The same for an analyst, an implementer, an integrator and a question agent, each with the commands of its row.
3. The refusal does not end a full test run the agent asked for.
4. The user puts `HOLD` on the card: the agent gives it back, also when it noticed `HOLD` before kankan's request arrived. The same after the user moved or archived the card, and for an analyst after the user added `question`.
5. kankan asked for the card, then the user removes `HOLD` before the agent gives it back: giving back is accepted.

Reminder and `Error`:

6. A reviewer ends its turn without a signal: after two minutes text A appears in its terminal, once, and the card has no `Error`. It finishes the review, and nothing appears on the card about the stop.
7. The same agent stops again without a new message: no second reminder. After 10 minutes the card gets `Error` with the comment of [§4](#4-when-it-stops-again), which names the session.
8. An implementer is reminded, asks the user a question, gets the answer, and stops again: it gets a new reminder.
9. An agent stops while a process it started is running: it gets text B after two minutes. When it stops again with the process running, the `Error` comment is the one that mentions the process.
10. An agent asked to give its card back stops without doing it: after two minutes the request is repeated once. `Error` comes after three times the inactivity time.
11. A question agent stops without answering: it gets the reminder and the card never gets `Error`.
12. The user interrupts a working agent in its terminal, or types in it after it stopped: no reminder. After 10 minutes the card gets `Error` without "also after a reminder".
13. Agents waiting for the user, for an approval or for a full test run get no reminder, however long they wait.
14. An agent that stops after a question of its harness gets no reminder: the card gets the question, as today.
15. With an inactivity time of 1 minute, the reminder comes after one minute and `Error` one minute after the reminder.
16. After an `Error`, the user tells the agent in its terminal to go on. It works, then stops again: it gets a reminder, and if it stops again the card gets a new `Error` comment.
17. A file waits for approval and the agent stops after changing something in reply to a comment: the reminder ends with the sentence about `kankan wait`.

Status and skills:

18. An agent stopped for more than a minute is shown as `stopped` with the time it stopped, then also with the time of the reminder. When it works again it is shown as `working`.
19. An agent that never stops for a minute is never shown as `stopped`.
20. The general skill and the reviewer's skill contain the rules of [§6](#6-what-the-agents-are-told).

## 9. Out of scope

- Giving a card that ended in `Error` to another agent or agent type. The user can do it with `HOLD`, or by unticking agents on the card.
- Delivering the user's comments to an agent stopped with `Error`: they reach it at its next wait, as today. The comment of [§4](#4-when-it-stops-again) therefore asks for the terminal.
- Agents that keep working without progress, or that report a finished review that is not.
- The effect of a stopped card on the overlapping cards that wait for it.
