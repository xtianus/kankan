# Agents that stop before finishing — functional specification

An agent gives a card back only when the card is suspended. An agent that ends its turn without telling kankan anything is told to go on after two minutes, and the user hears about it only when it stops again. `kankan status` shows that an agent is stopped, and since when.

It changes [agents F§5.2](workflowagents_spec_functional.md#52-states) (what `kankan status` shows), the inactivity rule of [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), and the skills of [skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow) and of the reviewer.

Of [background work](background-work_spec_functional.md#3-what-kankan-does) it replaces the time of the reminder, its limit of once per holding of the card, the rule that it waits while the user types, and the exclusion of question cards and of agents asked to give their card back; also acceptance tests 1, 2, 5, 7, 9 and 10 there. Everything else in it stays.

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
- kankan asked the agent, in its terminal, to give the card back, also when the reason has gone since (for example `HOLD` was removed a moment later). This lasts until the card is given back or the agent's task on it ends.

It holds for every phase and every kind of card, question cards included. In these cases giving back works as today, and it does not matter whether kankan's request reached the agent before the agent noticed the suspension by itself. When `HOLD` was removed before kankan asked, there is nothing to give back for: kankan refuses and the agent goes on.

In every other case kankan refuses. The agent keeps the card, a full test run it asked for goes on, nothing changes on the card, the refusal is recorded in the audit log, and the agent reads:

> this card is not suspended (no `HOLD`, no move by the user, no request from kankan), so it cannot be given back. Unfinished work is no reason to stop: go on with the task until it is finished. \<way out\>

\<way out\> names what the agent can use in its phase:

| Agent | \<way out\> |
|---|---|
| analyst | If you need an answer from the user, run `kankan ask`. If something prevents you from going on, run `kankan fail`. |
| implementer, reviewer | If you need an answer from the user, run `kankan ask`. If something prevents you from going on, run `kankan block` or `kankan fail`. |
| integrator | If something prevents you from going on, run `kankan block` or `kankan fail`. |
| question card | If something prevents you from going on, run `kankan fail`. |

Each of these tells the user on the card, so an agent can no longer drop a card in silence.

**No repeated assignment.** Every time a card is given back, an action of the user caused it. The same agent may take the card again, but it cannot give it back again on its own. The loop of [§1](#1-problem) cannot happen, so kankan needs no limit on the number of times a card is given back and no preference for another agent type afterwards.

A user who wants to take a card away from its agent puts `HOLD` on it, as today. Telling the agent in its terminal to give the card back is not enough.

## 3. The reminder

An agent has **stopped** when its turn ended, its screen is ready for input, and it told kankan neither that it finished nor that it waits.

Two minutes after an agent stopped, kankan writes one reminder in its terminal. The two minutes cannot be configured. When the user set the inactivity time (10 minutes by default) below two minutes, the reminder comes at the inactivity time. For an agent that stopped while the board could not be reached, these times and those of [§4](#4-when-it-stops-again) count from when the board answers again.

| The stopped agent | The reminder |
|---|---|
| was asked to give the card back | the same request again |
| holds a card with a file that waits for the user's approval | text C |
| has a process still running, on a harness whose screen shows it (today Claude Code only) | text B, the one of today |
| any other | text A |

The first row that applies counts.

Text A:

> kankan: you stopped without telling kankan that your task is finished, or why you cannot finish it. Go on with the task now, in this turn, until it is finished, then run the command that ends your phase. Unfinished work is no reason to stop. If a process you started is still running, wait for it. \<way out\> If a kankan command told you to stop, stay stopped: kankan tells the user.

\<way out\> is that of [§2](#2-giving-a-card-back). On a question card, "run the command that ends your phase" reads "answer with `kankan answer`, or run `kankan handoff` when the card is to be implemented".

Text B:

> kankan: your turn ended without a signal while a process you started is still running. Wait for it to finish, or stop it if you no longer need it, then go on with your task or signal kankan. Do not end your turn while it runs.

Text C:

> kankan: you stopped without telling kankan why, while a file of this card waits for the user's approval. Do not go past the approval. If you changed the file, commit it and hand it over again. If you only answered a comment, run `kankan wait`. If you need an answer from the user, run `kankan ask`.

**Once per message.** An agent gets at most one reminder, of whatever text, after each message kankan writes to set it to work: the start of its task, the user's answer or comment, an approval, the result of a full test run, a request to give the card back, a `resume` after a usage limit or a temporary error. When it stops again without a new message, [§4](#4-when-it-stops-again) applies. An agent restarted on its card gets the start of its task again, so it can be reminded again.

**When the user is at the terminal.** kankan writes no reminder when the user is dealing with the agent directly, that is when the user:

- opened the agent's terminal, typed in it or left it less than a minute before the agent stopped, or at any time since (the user may have interrupted it on purpose); or
- set the agent to work with a message typed in its terminal, after the last message of kankan (the user may have told it to wait).

`Error` then follows as today ([§4](#4-when-it-stops-again)). Having the terminal open while the agent works changes nothing, and neither does leaving it with Ctrl-B then D more than a minute before the agent stops. kankan cannot tell a message from another key, so any other key pressed in the open terminal counts as one, scrolling included. A message typed in about a second by a user who leaves the terminal within the next five seconds can be taken for leaving: the agent can then be reminded when it stops.

**Who gets none.** No reminder goes to an agent that:

- waits for the user, for an approval or for a full test run, including one that kankan itself puts back to waiting because it forgot to say so;
- is stopped by a usage limit or logged out;
- is a Codex agent that kankan is resuming after a temporary error of its model service, also after the last attempt ([auto-resume F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service));
- shows an unrecognized screen or a question of its harness, or stopped just after such a question: that stop becomes a question to the user, as today, however long the user set the wait for it;
- holds no card.

A Codex agent stopped by a temporary error of its model service that kankan recognizes gets `resume` instead of the reminder ([auto-resume F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)). Any other agent stopped by a temporary error of its service, such as an overload, does get the reminder, which sets it to work again like a `resume` typed by the user.

The reminder is otherwise an ordinary message of kankan: it is written only while the screen is still ready, only if the agent has told kankan nothing in the meantime, and it is recorded in the audit log.

## 4. When it stops again

An agent that is still stopped, or stops again later, is reported to the user with `Error` on the card. The time is always the inactivity time (10 minutes by default), counted:

- from the reminder, when the agent never went on after it;
- from the new stop, when it went on and stopped again without a new message of kankan;
- from the stop, when it got no reminder because the user was at the terminal.

The comment is:

> kankan: agent stopped without a signal, also after a reminder; it needs a look. Attach to its session (`tmux attach -t <the instance's session>`) and tell it to go on.

- "also after a reminder" is left out when kankan wrote none since its last message.
- When the agent's screen shows a process still running, the comment is the one of today, which says so.
- For an agent asked to give the card back, the time is three times longer, as today.
- On a **question card** there is no `Error` and no comment. The agent gets the reminder, and if it stops again the user's next comment wakes it, as today.

**After the `Error`.** When the agent works again, for example because the user told it to go on, and then stops again, the card gets a new `Error` comment after the inactivity time. Today a second stop after an `Error` is never reported. The `Error` label stays until the user removes it or the card moves on, as today.

## 5. `kankan status`

An agent stopped for at least one minute is shown as `stopped` instead of `working`, with the time it stopped and, once kankan reminded it, the time of the reminder:

```
    review-codex-2         alive       stopped      jl3nhqhZ cache warm until 20:37 (stopped since 2026-12-27 20:07, reminded at 2026-12-27 20:09)
```

- The time is that of the first stop: an agent that ignores the reminder keeps it. It is shown until the agent works again or tells kankan something, also after the `Error` and while the board cannot be reached.
- It is shown for question cards and for an agent asked to give its card back too.
- Shorter stops are not shown, since kankan resolves most of them by itself within a minute.
- A stopped agent still counts as working when kankan looks for an agent for another card, and its card keeps the title prefix of a working one, as today.
- The machine-readable output adds the two times and keeps the state `working`.
- A Codex agent that kankan is resuming after a temporary error is not shown as `stopped` ([auto-resume F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)).

## 6. What the agents are told

- The general skill tells every agent, in every phase: unfinished work is never a reason to end the turn or to give the card back; a turn of work on a card ends only after the command that finishes the phase, asks the user, reports a problem, hands over a file for approval or starts a wait succeeded (an agent that was already waiting and gets a resume prompt still runs no command, and one that kankan told to stop still stops); giving the card back is refused without a suspension; and what a reminder of kankan asks for.
- The reviewer's skill adds that an incomplete review is never a reason to stop, to give the card back or to ask the user whether to go on: the reviewer makes the remaining passes in the same turn. The general rule covers it, but the incident happened between two passes, where the skill asks for a long repeated effort.

## 7. Decisions

The card left the first three to the analysis. The user can change any of them in a comment.

- **Two minutes.** Long enough for the stops that kankan resolves by itself (the longest takes one minute), short against the 10 minutes of the inactivity time. It is not a setting, since no reason to change it is known.
- **One reminder per message**, not one per card. An implementer can hold a card for hours and through several answers, so one for the whole time would leave most of it uncovered. It cannot loop: an ignored reminder is never repeated, and ends in `Error`.
- **The reviewer's skill repeats the rule** ([§6](#6-what-the-agents-are-told)).
- **No reminder while the user is at the terminal.** A reminder could set to work an agent that the user has just stopped. The `Error` of today still follows, so nothing is lost but time.
- **A running process no longer delays the reminder.** [Background work F§4](background-work_spec_functional.md#4-decisions) waited for the whole inactivity time because the agent might wake up by itself. Early text B costs little: the agent waits for the process within its turn, as its skill already asks.
- **Question cards get the reminder**, which today they do not. A question agent that stops without answering leaves the user waiting for an answer that does not come. The conversation still goes on without `Error`.
- **An agent asked to give its card back is reminded too**, so that a suspension is not held up for half an hour by an agent that saved its work and forgot the last step.

## 8. Acceptance tests

Giving back:

1. A reviewer gives its card back in the middle of the review, on a card without `HOLD`: kankan refuses with the message of [§2](#2-giving-a-card-back), the card stays with the same agent, nothing changes on it, and the audit log records the refusal.
2. The same for an analyst, an implementer, an integrator and a question agent, each with the text of its row.
3. The refusal does not end a full test run the agent asked for.
4. The user puts `HOLD` on the card: the agent gives it back, also when it noticed `HOLD` before kankan's request arrived. The same after the user moved or archived the card, and for an analyst after the user added `question`.
5. kankan asked for the card, then the user removes `HOLD` before the agent gives it back: giving back is accepted. When the same agent takes the card again and tries to give it back, kankan refuses.

Reminder and `Error`, with the default times:

6. A reviewer ends its turn without a signal: after two minutes text A appears in its terminal, once, and in the audit log. The card has no `Error`. The agent finishes the review, and nothing appears on the card about the stop.
7. The agent does not react to the reminder: 10 minutes after the reminder the card gets `Error` with the comment of [§4](#4-when-it-stops-again), which names the session.
8. The agent works for half an hour after the reminder, then stops again: no second reminder, and `Error` 10 minutes after the new stop.
9. An implementer is reminded, asks the user a question, gets the answer, and stops again: it gets a new reminder. The same for an agent restarted on its card.
10. A Claude Code agent stops while its screen shows a process it started: it gets text B after two minutes. When it stops again with the process running, the `Error` comment is the one that mentions the process.
11. An agent asked to give its card back stops without doing it: after two minutes the request is repeated once, and `Error` comes 30 minutes after the repeated request.
12. A question agent stops without answering: it gets the reminder, and the card never gets `Error`.
13. The user interrupts a working agent in its terminal: no reminder, and `Error` 10 minutes after the stop, without "also after a reminder". The same when the user types in the terminal after the agent stopped, and when the agent stops after a turn of several minutes that the user started from the terminal.
14. Agents waiting for the user, for an approval or for a full test run get no reminder, however long they wait. The same for agents stopped by a usage limit, logged out or without a card.
15. An agent that stops after a question of its harness gets no reminder: the card gets the question, as today.
16. With an inactivity time of 1 minute, the reminder comes one minute after the stop and `Error` one minute after the reminder.
17. After an `Error`, the user tells the agent in its terminal to go on. It works, then stops again: 10 minutes later the card gets a new `Error` comment.
18. A file waits for approval, the user comments, and the agent changes the file and stops without handing it over: it gets text C. When it changed nothing, kankan puts it back to waiting after a few seconds, as today, without a reminder.
19. An agent finishes its task just before the two minutes end: no reminder is written.

Status and skills:

20. An agent stopped for more than a minute is shown as `stopped` with the time it stopped, then also with the time of the reminder, and stays so after the `Error`. When it works again it is shown as `working`. The machine-readable output has both times, and the state `working`.
21. An agent that never stops for a minute is never shown as `stopped`.
22. The general skill and the reviewer's skill contain the rules of [§6](#6-what-the-agents-are-told).

## 9. Out of scope

- Giving a card that ended in `Error` to another agent or agent type. The user can do it with `HOLD`, or by unticking agents on the card.
- Delivering the user's comments to an agent stopped with `Error`: they reach it at its next wait, as today. The comment of [§4](#4-when-it-stops-again) therefore asks for the terminal.
- Agents that keep working without progress, or that report a finished review that is not.
- The effect of a stopped card on the overlapping cards that wait for it.
