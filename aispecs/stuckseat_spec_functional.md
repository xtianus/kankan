# Stuck seats: version mismatch and stale usage limits — functional specification

**Companion:** [`stuckseat_spec_technical.md`](stuckseat_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

On 2026-12-04 card `H7i8xh1j` stayed held by seat `codex-1` for hours with nothing on the board saying why. Two causes combined:

- the seat's launcher had started on kankan 0.1.31; `pipx` then installed 0.1.36. The agent's commands (`kankan done`, `kankan note`, …) were refused with `config_error` for running different code than the launcher. The agent said so only in its own terminal and waited. The old launcher also loaded the new package data with its old code and only logged `settings_refresh_failed`;
- the agent had hit its usage limit. `airesumer.sh` resumed it after the reset and the agent finished its turn, but the old limit message stayed in the last lines of the pane. The launcher kept classifying the screen as a usage limit, stayed `limited` and never honoured the pending stop request: `kankan status` showed `(stop requested)` indefinitely.

This feature makes both visible on the card and makes the launcher judge only the latest limit message.

## 2. Version mismatch

**When.** The launcher of a seat and the installed kankan differ: an agent command of the seat is refused because it runs different code than the seat's launcher ([§13](spec_functional.md#13-interaction-with-the-agent)), or the launcher finds that the kankan installed on disk is no longer the code it is running (a `pipx` upgrade, an edit of an editable install).

**What kankan does.** On the card the seat holds (its current task's card, implementation, review or Q&A):
- it applies the `Error` label;
- it adds one comment, with a mention as for every `Error` ([§14.2](spec_functional.md#142-notifications)), saying that the seat's launcher runs a different kankan than the one installed, with both versions, and giving the commands that fix it without losing work:
  `kankan seat recover <seat> --kill` then `kankan seat start <seat>`;
  the comment says that the card stays with the seat and resumes from the work left in the seat's worktree (commits, staged and uncommitted changes).

The comment is posted once per pair of codes (launcher, installed) and card: further refused commands of the same agent and the launcher's own later checks add nothing. When the card already has `Error` for another reason, only the comment is added.

**What kankan does not do.** Nothing else changes: the seat keeps its claim on the card, the card stays in its list, the card's branch and the seat's worktree (staged and uncommitted changes included) are left as they are. The refused command still fails with `config_error`. A seat without a task reports nothing on the board (the launcher logs it).

**After the restart.** When the seat's new launcher has started its agent, kankan removes the `Error` label it set for the mismatch. The card resumes as after any seat restart ([§15.4](spec_functional.md#154-administration-commands)).

**What the agent is told.** The refusal message names the two versions and the same two seat commands, says that the card has been reported and that nothing is lost, and asks the agent to stop and wait.

## 3. Usage limit: only the latest message counts

A usage-limit message in the last lines of the pane counts only when it is the latest thing the agent did. It no longer counts when, below the last limit message:
- a submitted prompt appears (such as `› resume` typed by `airesumer.sh`, or a prompt sent by the launcher or the user) followed by the agent's prompt line, or
- the agent shows that it is working.

The launcher then classifies the screen as it would without the message: it leaves `limited` and removes the `Resume` label when the agent is working or ready again, also when the agent already finished its turn. A new limit message below the resumed prompt counts again.

Resuming remains `airesumer.sh`'s job; the launcher never writes to the agent because a limit ended. `airesumer.sh` applies the same rule (a limit message followed by a submitted `resume` was already answered); it is outside this repository.

## 4. A stop request pending in `limited`

A stop request (`kankan seat stop`, `kankan stop --graceful`) to an implementation or review seat waits for the current task to end, also in `limited` ([§8.5](spec_technical.md#85-cycle-and-signals)). When it has been pending for 30 minutes while the seat is `limited` with a task:
- the launcher comments once on the card that the seat's stop request is waiting for the agent's usage limit to end, and gives the command that stops the seat now without losing work: `kankan seat recover <seat> --kill` (the card stays with the seat and resumes from its worktree at the next `kankan seat start <seat>` or `kankan start`);
- `kankan status` shows the same command beside `(stop requested)` for a `limited` seat.

## 5. Changes to the initial specification

- [§14.1](spec_functional.md#141-labels): `Error` is also set for a version mismatch between a seat's launcher and the installed kankan (§2).
- [§15.2](spec_functional.md#152-situations-and-behaviour): new situation "a seat's launcher runs a different kankan than the installed one": `Error` and a comment with the recovery commands on the seat's card; nothing else changes (§2). The row "Usage limit" adds: a limit message followed by a submitted prompt or by work is over (§3); a stop pending for 30 minutes in `limited` is reported (§4).
- [§18.3](spec_functional.md#183-acceptance-tests) test 31 adds: a limit message followed by a submitted prompt and the agent's prompt line is not considered; a new limit message below it is.

## 6. Acceptance tests

1. An agent command refused for a code mismatch puts `Error` and one comment with both versions and the two seat commands on the seat's card; a second refused command adds nothing; the card ref, the seat's claim, the branch and a staged change in the worktree are unchanged; the command exits `config_error`.
2. A launcher whose installed package changes on disk while it holds a card reports it the same way, once; with the mismatch already reported by an agent command, it adds nothing.
3. A new launcher of the seat that starts its agent removes the `Error` it set for the mismatch.
4. Screens, for Codex and Claude Code: a limit message followed by a submitted `resume` and the prompt line → ready; followed by a submitted prompt and working → working; limit, resume, then a second limit → limit; the existing limit fixtures stay limit.
5. A `limited` launcher whose screen becomes "limit, then resumed and ready" leaves `limited` and removes `Resume`.
6. A stop request pending for 30 minutes in `limited` with a task produces one comment with `kankan seat recover <seat> --kill`.

## 7. Out of scope

- Restarting the launcher automatically on a version mismatch: the user decides when to restart the seat.
- Reading the resume time from the last limit message (card `vzrKHpam`): the resume time is still read as before.
- Leaving `limited` once the `Resume` time has passed with the message still current: a real limit screen also shows the prompt, so the time alone cannot tell a resumed agent from a waiting one.
- Changes to `airesumer.sh`.
