# Progress messages of `kankan up` — functional specification (not implemented)

While `kankan up` works, it says what it is doing, so the user can tell that it is busy and not hung.

## 1. Problem

`kankan up` ([agents §7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up)) checks the harnesses, saves the agent configuration, creates or updates the phase setting cards on the board, starts the dispatcher and waits for its next cycle and for the agents it starts. This can take several minutes. Until now it prints a line only when it creates or changes a setting card and when it waits for agents, and its report at the end. The user who sees nothing for a minute cannot tell whether `up` is working or hung.

## 2. The messages

`kankan up` prints these lines, in this order, as it reaches each step. Each line says what `up` is about to do, so the last line shown names the step it is in.

1. At the very start, before anything else, also before `up` reads the board to check its version: "kankan up: checking the agent configuration..."
2. Before checking that this kankan installation starts as the agents will run it (a check that can take up to a minute): "checking this kankan installation..."
3. Before checking that the command of each harness the configuration needs is installed: "checking harnesses (claude, codex)...", naming each harness once, in the order of the phases (analysis, implementation, review, integration, then team review) and, within a phase, in the order its types were given.
4. Before saving: "saving the agent configuration"
5. Before `up` reads and updates the phase setting cards and the `Team Review Agents` card on the board: "updating the setting cards on the board..." This line covers the whole board step, including the reads and updates that follow the cards' lines below.
6. For each setting card `up` creates, before creating it: "creating card Implementation Agents in the kankan list..." (with the card's title). The line `up` already prints once the card is made stays after it, for example "Implementation Agents: created with claude-opus55-medium, codex-gpt61sol-high".
7. For each harness `up` adds to an existing card (a harness newly assigned to the phase, [agents §4.4](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up)), before adding its checklist: "adding checklist codex to Implementation Agents...".
8. For each item `up` ticks on an existing card because the user named another type for a harness ([agents §4.4](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up)), before ticking it: "ticking codex-gpt61sol-high on Implementation Agents...". The line is shown exactly when the line `up` already prints afterwards ("Implementation Agents: ticked codex-gpt61sol-high") is, and that line stays. When the user clears the teammates of team review, the line for each harness whose tick is removed is "unticking codex on Team Review Agents...".
9. Before starting the dispatcher: "starting the dispatcher..."; when one is already running: "dispatcher already running".
10. Before waiting for the dispatcher's next cycle: "waiting for the dispatcher's next cycle (up to 110 s)...", with the longest time `up` waits for it: the board polling interval plus 90 seconds (110 seconds with the default board polling interval of 20 seconds).
11. When the cycle started agents, the line `up` already prints: "Waiting for the agents of impl-claude-1, review-codex-1 to start..."

While `up` waits, for the dispatcher's cycle (line 10) or for the agents to start (line 11), it prints "still waiting (15 s)" every 15 seconds, with the seconds since that wait began ("still waiting (30 s)", "still waiting (45 s)"...); the count starts again at the second wait. A wait that ends within 15 seconds prints no such line.

A step `up` does not take prints nothing: no "creating card" line when every card exists, no "ticking" line when the named types are already ticked, no "Waiting for the agents" line when the cycle started no agent.

When a step fails, its line is the last progress line: no later step is announced, and the error is shown as today.

## 3. Where the messages appear

- The progress lines go to the error output, as the setting card lines and the "Waiting for the agents" line already do. The report printed at the end and the output asked as JSON stay as they are, so scripts that read them see no change; the report's own line "dispatcher started" or "dispatcher already running" stays, even when the same words were shown as progress.
- `kankan start`, when it restores what `kankan stop` stopped, runs `up` and shows the same lines from "kankan up: checking the agent configuration..." on; what `start` does before and after `up` (such as enabling autostart again) prints nothing new.
- When autostart runs `up` at boot, the lines go to the service's log, where the user reads them with the system's journal. The alert posted when `up` fails at boot (A6, [agents §10](v0.2/workflowagents_spec_functional.md#10-alerts)) keeps its text.
- `kankan doctor`, which also creates missing setting cards, does not print the new lines: its output stays as it is.

## 4. Changes to the current specification

- [agents F§7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up) gains a bullet: while it works, `up` prints a line before each step and, while it waits for the dispatcher or for agents, a line every 15 seconds ([§2](#2-the-messages), [§3](#3-where-the-messages-appear)).

## 5. Acceptance tests

1. The first `kankan up`, naming the four phases with Claude and Codex types, on an initialized board without setting cards, with no dispatcher running and no card waiting, prints on the error output, in order: "kankan up: checking the agent configuration...", "checking this kankan installation...", "checking harnesses (claude, codex)...", "saving the agent configuration", "updating the setting cards on the board...", for each setting card (the four phase cards and `Team Review Agents`) "creating card <title> in the kankan list..." followed by "<title>: created with ...", "starting the dispatcher...", "waiting for the dispatcher's next cycle (up to 110 s)...", then the final report on the standard output.
2. `kankan up impl=codex-gpt61sol-low` when `codex-gpt61sol-high` is the Codex type in force on `Implementation Agents` prints "ticking codex-gpt61sol-low on Implementation Agents..." before "Implementation Agents: ticked codex-gpt61sol-low", and no "creating card" line.
3. A second `kankan up` while the dispatcher runs prints "dispatcher already running" and no "starting the dispatcher...".
4. When the dispatcher's next cycle takes 40 seconds, `up` prints "still waiting (15 s)" and "still waiting (30 s)" and no "still waiting (45 s)"; the same holds while it waits for agents to start.
5. A configuration whose harness command is missing stops after "checking harnesses (...)..." with the error; no later line is printed, and neither the saved configuration nor the board changes.
6. `kankan up` asked for JSON prints the same progress lines on the error output, and on the standard output the same JSON as before.
7. `kankan start` after `kankan stop` prints the progress lines, starting with "kankan up: checking the agent configuration...".
8. At boot, autostart's `up` writes the progress lines to the service's log.
9. `kankan doctor` creating a missing setting card prints "<title>: created with ..." as before, and no "creating card" line.
10. `kankan up impl=claude-opus55-medium,codex-gpt61sol-high` when `Implementation Agents` has only a Claude checklist prints "adding checklist codex to Implementation Agents..." before the card's Codex checklist appears.
11. When the board answers slowly, "kankan up: checking the agent configuration..." is shown before `up` waits for it.

## 6. Out of scope

- Timestamps on the lines, and an option to silence them.
- Progress lines for commands other than `up` (`kankan stop`, `kankan doctor`, `kankan init`).
- A progress line while `up` waits for another kankan command to release a lock it needs: the line of the step `up` is in stays on screen.
- Progress lines for the quick local steps between the board and the dispatcher (forgetting earlier stop requests and give-ups).

## 7. Decisions

| Decision | Asked by |
|---|---|
| Progress for the version 0.2 `up`, which creates the setting cards and starts the dispatcher; the card integrates into `kankan-agents`, now holding version 0.2 | user, 2026-12-13 (by merging `26-workflow_v0.2` into `kankan-agents`) |
| The lines of [§2](#2-the-messages), on the error output, also under `kankan start` and autostart | user, 2026-12-13 (card description) |
| A line for the check of this kankan installation, separate from the harnesses, and a line for a checklist added to an existing card | analyst, 2026-12-13, after team review |
| "still waiting" also while `up` waits for agents to start, which can take up to two and a half minutes, not only for the dispatcher's cycle | analyst, 2026-12-13, so that `up` never looks hung |
| A line before the board step ("updating the setting cards on the board..."), which waits for Trello | analyst, 2026-12-13 |
| The lines end with three dots, as kankan's other messages ("Populating board...") | analyst, 2026-12-13 |
| `doctor` keeps its output | analyst, 2026-12-13 |
