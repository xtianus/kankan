# Agents' background work — functional specification

An agent never ends its turn, and never tells kankan that it finished, asks or gives a card back, while a process it started is still running. kankan reminds an agent that does, once while it holds the card, before it reports the card as stopped.

It changes the general skill ([skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow)) and the inactivity rule of the agent's terminal ([agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal)).

## 1. Problem

On card `q4h57Kj8`, the implementer `impl-claude-1` (Claude Code) started a purge of the live test board as a background command at about 21:14 UTC on 2026-12-14. At 21:17 it ended its turn with "I'm waiting for the board purge to finish before running the full suite", without telling kankan anything. Its screen then showed the agent ready, with "1 shell still running" in the line that closed its turn.

- At 21:27:58, after the inactivity time of 10 minutes, kankan put `Error` on the card with "agent stopped without a signal".
- From 21:41 to 21:45 the agent's screen showed Claude Code's panel describing the running command ("Status: running", "Runtime: 27m 8s", "x to stop"), which the harness opens from its "↓ to manage" hint. kankan reported it as an unrecognized screen. kankan had written nothing to the agent since 21:12.
- The user found the session unresponsive and ran `kankan instance recover impl-claude-1 --kill` at 21:47, which also ended the purge before it finished.

An agent that ends its turn while its own work runs in the background loses track of it. Nothing in kankan guarantees that it is woken when the work ends (whether it is depends on the harness), kankan reads its ready screen as a stop, and any restart of the agent ends the work.

## 2. What the agent does

With the suite warden on, a full test run is not a process of the agent, which ends its turn while it waits ([suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result)).

The general skill tells every agent, in every phase and on every kind of card:

1. **Keep the turn.** While a process the agent started is still running, the agent does not end its turn: it waits for the process within its turn, collects its outcome, and only then goes on with its task. The agent does not rely on its harness to wake it when background work ends, even when the harness offers that, and does not leave a message such as "I'm waiting for …" as the end of its turn.
2. **Foreground first.** The agent runs a command in the foreground, unless it needs to run several at once (such as the teammates of a team review, [skills F§4](workflowskills_spec_functional.md#4-team-review)), to do other work while it runs, or the command may last longer than its harness lets one command run. A command started in the background is then waited for in the same turn, in repeated waits each within that limit, until it ends.
3. **Suspension between waits.** Between two waits for a long command, the agent checks whether its card was suspended (`HOLD`, a suspension request), so that a long command does not delay a suspension by more than one wait.
4. **Nothing left running at a step.** Before any step it tells kankan about that ends its work for now or gives the card back (every step of [skills F§5](workflowskills_spec_functional.md#5-what-agents-do) except a progress note and a team review), the agent waits for each process it started, or stops the ones it no longer needs (a server started for a check, for example). A process that must outlive the agent's turn does not belong to an agent: the agent asks the user instead.
5. **Suspension is prompt.** On a suspension request or `HOLD`, the agent stops the processes it started instead of waiting for them, then gives the card back as today (committing its work in progress first, except on a question card); when stopping one leaves something half done (a board half purged, a file half written), it says so in a progress note on the card.

## 3. What kankan does

kankan recognizes, for the harnesses whose screen shows it, that an agent shows its ready screen while processes it started are still running (**background work**). It relies only on what the screen shows as current at that moment, never on a line left in the conversation from earlier (Claude Code's "1 shell still running" at the end of a turn stays visible after the shell ends). Claude Code shows it; for Codex kankan recognizes none, and the inactivity rule stays as it is today.

The rule applies where the inactivity rule of [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal) applies today: an instance `working` on a task or merge-request card, after its task prompt was sent.

| Situation | What kankan does |
|---|---|
| ready without a signal for the inactivity time, no background work shown | as today: `Error` with "agent stopped without a signal" |
| ready without a signal for the inactivity time, background work shown, no reminder yet while the instance holds the card | writes to the agent the **reminder** below; the inactivity time starts again when the reminder is submitted |
| ready without a signal for the inactivity time, background work shown, reminder already written while the instance holds the card | `Error` with the comment below |

The reminder:

> kankan: your turn ended without a signal while a process you started is still running. Wait for it to finish, or stop it if you no longer need it, then go on with your task or signal kankan. Do not end your turn while it runs.

The comment of the `Error` when the agent stops again with background work shown:

> kankan: agent stopped without a signal while a process it started is still running. Attach to its session to look (`tmux attach -t <the instance's session>`); `kankan instance recover <instance> --kill` also ends that process.

- **Writing the reminder.** It is an ordinary write: it follows the rules of [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal) (a ready screen only, waiting while a user attached to the session types), and is recorded in the audit log. When the write is due, kankan checks again that the screen is ready, still shows background work, that no signal arrived and that no suspension is pending; otherwise it writes nothing. An agent that wakes up by itself before the inactivity time gets no reminder.
- **Once per holding.** The reminder is written at most once while the instance holds the card: a restart of the agent, a new task on the same card or a wait for the user do not allow a second one. A card released and taken again (by this or another instance) can get one again.
- **An agent that does not take it.** When the agent stays ready after the reminder, the next inactivity time ends with the `Error` above (or with "agent stopped without a signal" if background work is no longer shown).
- **Suspension first.** A pending suspension request is written before any reminder, and no reminder is written while `suspending`; the inactivity time while `suspending` is three times longer, as today, and ends with `Error`.
- **Harness prompts first.** An agent that stops after a harness prompt is handled as a question as today ([agents F§9](workflowagents_spec_functional.md#9-harness-prompts)), before the inactivity time.
- **The panel of a running command.** Claude Code's panel describing a running command (opened from its "↓ to manage" hint) is not a ready screen: it falls under the rule of unrecognized screens ([agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens)) as today.
- **Unchanged.** A question card's agent gets neither reminder nor `Error` when its turn ends, and the skill's rules still apply to it. A `waitinguser`, `idle` or `stalled` instance is not watched for background work.
- `kankan adapter check` shows whether the screen it classifies shows background work.

When the agent keeps its turn for a long command, as the skill asks, a suspension written to the agent's terminal waits as today for a moment when kankan can write: Claude Code receives it queued during its turn, Codex at the end of its turn. The skill's check between waits ([§2](#2-what-the-agent-does)) bounds that delay for an agent that follows it.

## 4. Decisions

- **Both, with the skill as the fix.** The rule in the skill prevents the situation; kankan's reminder recovers an agent that forgets it, without the user, and its `Error` reports an agent that ignores it. kankan never stops the agent's processes itself.
- **Not chosen:** pausing the inactivity time while background work is shown (a process that hangs or a server left running would keep the card silent for ever); `Error` at once, without a reminder (the incident's outcome, avoidable without the user); a reminder at every inactivity time (an agent that ignores it would loop, spending tokens, without the user ever learning of it).
- The reminder is written at the inactivity time, not earlier: an agent whose harness wakes it when the work ends may resume by itself in that time, and no new setting is needed.

## 5. Acceptance tests

1. A working Claude Code agent on a task card ends its turn without a signal while its screen shows a running shell: after the inactivity time kankan writes the reminder once and puts no `Error` on the card.
2. The same agent, after the reminder, ends its turn again without a signal while a shell still runs: after a further inactivity time the card gets `Error` with the comment saying a process it started is still running; no second reminder is written.
3. A ready screen without background work gets "agent stopped without a signal" after the inactivity time, as today, also after a reminder earlier while the instance holds the card.
4. A Claude Code screen whose conversation still shows "1 shell still running" from an earlier turn, while no shell runs any more, counts as without background work.
5. A Codex agent ready without a signal gets the `Error` of today after the inactivity time, never a reminder.
6. A Claude Code agent whose background work ends and that resumes by itself before the inactivity time gets no reminder and no `Error`.
7. An agent restarted after a reminder, still holding the same card, gets `Error`, not a second reminder, when it stops again with background work shown; a card released and taken again can get a new reminder.
8. A reminder that is due when a signal arrives, a suspension is pending, or the screen stopped showing background work, is not written.
9. A question card's agent that ends its turn with background work shown gets neither reminder nor `Error`.
10. While a user attached to the session types, the reminder waits until the keyboard is quiet.
11. The panel of a running command left open on the screen is reported as an unrecognized screen, as today.
12. `kankan skill show kankan-workflow` shows the rules of [§2](#2-what-the-agent-does).

## 6. Out of scope

- Why the Claude Code session of the incident stopped answering the user's input: the audit log shows only the panel of the running command on its screen, and nothing written by kankan after 21:12.
- Recognizing the panel of a running command as a known screen: kankan does not open it and does not close it; the user who opened it closes it.
- Background work of an agent waiting for the user, or of an idle instance, and processes that outlive their agent's session (kankan's recovery ends them as today).
- Recognizing background work on Codex's screen, until its screen is observed showing it.
