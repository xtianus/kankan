# Progress messages of `kankan up` — functional specification (not implemented)

While `kankan up` works, it says what it is doing, so the user can tell that it is busy and not hung.

## 1. Problem

`kankan up` ([agents §7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up)) checks the harnesses, saves the agent configuration, creates or updates the phase setting cards on the board, starts the dispatcher and waits for its next cycle and for the agents it starts. This can take several minutes. Until now it prints a line only when it creates or changes a setting card and when it waits for agents, and its report at the end. The user who sees nothing for a minute cannot tell whether `up` is working or hung.

## 2. The messages

`kankan up` prints these lines, in this order, as it reaches each step. Each line says what `up` is about to do, so the last line shown names the step it is in.

1. At the very start: "kankan up: checking the agent configuration..."
2. Before the checks of the harnesses the configuration needs (their commands, and that this kankan installation starts): "checking harnesses (claude, codex)...", naming the harnesses of the configuration in the order they are configured.
3. Before saving: "saving the agent configuration"
4. Before reading the phase setting cards and the `Team Review Agents` card on the board: "reading the setting cards on the board..."
5. For each setting card `up` creates, before creating it: "creating card Implementation Agents in the kankan list..." (with the card's title). The line `up` already prints once the card is made stays after it, for example "Implementation Agents: created with claude-opus55-medium, codex-gpt61sol-high".
6. For each item `up` ticks on an existing card because the user named another type for a harness ([agents §4.4](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up)), before ticking it: "ticking codex-gpt61sol-high on Implementation Agents...". The line `up` already prints afterwards ("Implementation Agents: ticked codex-gpt61sol-high") stays.
7. Before starting the dispatcher: "starting the dispatcher..."; when one is already running: "dispatcher already running".
8. Before waiting for the dispatcher's next cycle: "waiting for the dispatcher's next cycle (up to 110 s)...", with the longest time `up` waits for it: the board polling interval plus 90 seconds (110 seconds with the default board polling interval of 20 seconds).
9. When the cycle started agents, the line `up` already prints: "Waiting for the agents of impl-claude-1, review-codex-1 to start..."

While `up` waits, for the dispatcher's cycle (line 8) or for the agents to start (line 9), it prints "still waiting (15 s)" every 15 seconds, with the seconds since that wait began ("still waiting (30 s)", "still waiting (45 s)"...). A wait that ends within 15 seconds prints no such line.

A step `up` does not take prints nothing: no "creating card" line when every card exists, no "ticking" line when the named types are already ticked, no "Waiting for the agents" line when the cycle started no agent.

When a step fails, its line is the last progress line, followed by the error as today.

## 3. Where the messages appear

- The progress lines go to the error output, as the setting card lines and the "Waiting for the agents" line already do. The report printed at the end and the output asked as JSON stay as they are, so scripts that read them see no change; the report's own line "dispatcher started" or "dispatcher already running" stays, even when the same words were shown as progress.
- `kankan start` runs `up` and shows the same lines, first among them "kankan up: checking the agent configuration...".
- When autostart runs `up` at boot, the lines go to the service's log, where the user reads them with the system's journal. The alert posted when `up` fails at boot (A6, [agents §10](v0.2/workflowagents_spec_functional.md#10-alerts)) keeps its text.
- `kankan doctor`, which also creates missing setting cards, does not print the new lines: its output stays as it is.

## 4. Changes to the current specification

- [agents F§7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up) gains a bullet: while it works, `up` prints a line before each step and, while it waits for the dispatcher or for agents, a line every 15 seconds ([§2](#2-the-messages), [§3](#3-where-the-messages-appear)).

## 5. Acceptance tests

1. The first `kankan up` on a board without setting cards prints, in order: "kankan up: checking the agent configuration...", "checking harnesses (claude, codex)...", "saving the agent configuration", "reading the setting cards on the board...", for each setting card (the four phase cards and `Team Review Agents`) "creating card <title> in the kankan list..." followed by "<title>: created with ...", "starting the dispatcher...", "waiting for the dispatcher's next cycle (up to 110 s)...", then the final report.
2. `kankan up impl=codex-gpt61sol-low` when `codex-gpt61sol-high` is ticked on `Implementation Agents` prints "ticking codex-gpt61sol-low on Implementation Agents..." before "Implementation Agents: ticked codex-gpt61sol-low", and no "creating card" line.
3. A second `kankan up` while the dispatcher runs prints "dispatcher already running" and no "starting the dispatcher...".
4. When the dispatcher's next cycle takes 40 seconds, `up` prints "still waiting (15 s)" and "still waiting (30 s)" and no "still waiting (45 s)"; the same holds while it waits for agents to start.
5. A configuration whose harness command is missing stops after "checking harnesses (...)..." with the error, and nothing after it is printed or saved.
6. `kankan up` asked for JSON prints the same progress lines on the error output, and on the standard output the same JSON as before.
7. `kankan start` after `kankan stop` prints the progress lines, starting with "kankan up: checking the agent configuration...".
8. At boot, autostart's `up` writes the progress lines to the service's log.
9. `kankan doctor` creating a missing setting card prints what it printed before, and no "creating card" line.

## 6. Out of scope

- Timestamps on the lines, and an option to silence them.
- Progress lines for commands other than `up` (`kankan stop`, `kankan doctor`, `kankan init`).
- A progress line while `up` waits for another kankan command holding the project's lock.

## 7. Decisions

| Decision | Asked by |
|---|---|
| Progress for the version 0.2 `up`, which creates the setting cards and starts the dispatcher; the card integrates into `kankan-agents`, now holding version 0.2 | user, 2026-12-13 (by merging `26-workflow_v0.2` into `kankan-agents`) |
| The lines of [§2](#2-the-messages), on the error output, also under `kankan start` and autostart | user, 2026-12-13 (card description) |
| "still waiting" also while `up` waits for agents to start, which can take up to two and a half minutes, not only for the dispatcher's cycle | analyst, 2026-12-13, so that `up` never looks hung |
| A line before reading the setting cards on the board, the first step that waits for Trello | analyst, 2026-12-13 |
| The lines end with three dots, as kankan's other messages ("Populating board...") | analyst, 2026-12-13 |
| `doctor` keeps its output | analyst, 2026-12-13 |
