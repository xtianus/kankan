# kankan approval of harness prompts from the board — technical specification

**Status:** proposal, not planned. It is not to be implemented until a real need for it is found ([functional §1](harnessapproval_spec_functional.md#1-scope)), and not before the unknowns of [§1](#1-evidence-and-unknowns) are settled.
**Date:** 2026-12-06
**Base:** the v0.2 phase workflow, [`workflowagents_spec_technical.md`](../workflowagents_spec_technical.md) in particular.
**Companion:** [`harnessapproval_spec_functional.md`](harnessapproval_spec_functional.md) — the behaviour this file implements; read it first.
**Related documents:** [`kanban_requirements.md`](../kanban_requirements.md) (unchanged, [§8](#8-trello-usage)).

**Split rule.** The functional file describes what users observe; this file describes how kankan implements it. Section numbers are this feature's own.

## 1. Evidence and unknowns

kankan watches agents through their screens (`tmux capture-pane`, last 30 lines). The screen cannot support this feature:
- it shows Claude Code's rendering of the command, possibly shortened or wrapped, not the command itself;
- it does not show the folder the command starts in. The reported prompt exists precisely because Claude Code "can't follow the directory changes in this command";
- a key sent to answer it can land on a later prompt.

The feature therefore needs the harness to hand the request to kankan as data and to accept kankan's decision. Claude Code's **hooks** appear to do this: a hook command receives the tool call as JSON on its standard input (tool name, tool input with the command, `cwd`, session id) and can return a decision (allow or deny, with a reason). To confirm against Claude Code's documentation and a real session before anything else:

1. which hook event fires for the requests that would show a harness prompt, and only for those (a permission-request event if one exists; `PreToolUse` fires for every tool call and would need kankan to tell which ones the harness would question, which it cannot);
2. whether a hook's decision is honoured in `--dangerously-skip-permissions` mode, and whether the countdown of the prompt still runs while the hook waits;
3. the longest timeout a hook may have, which bounds `approval_wait_minutes`, and what Claude Code does when it runs out;
4. whether hooks given through `--settings` are merged with the project's own hooks or replace them.

Codex: no harness prompt has been observed in full-access mode and no equivalent mechanism is known; the feature is Claude-only until one is.

Transcripts (`~/.claude/projects/…/*.jsonl`) also hold the exact tool input and `cwd`, but their format is internal and undocumented, and they cannot carry a decision back: they are not used.

## 2. Installing the hook

The adapter gets an optional `approval_hook` entry: the settings fragment that registers kankan's hook, merged into the `--settings` JSON the adapter already passes at start (as for the probe's `autoMemoryEnabled` and the Q&A launcher's `statusLine`). The hook command is `kankan approval-request --instance <name>`, an internal command ([technical §16.3](https://github.com/xtianus/kankan/blob/fe91c0aaec239996f7a49a49daecb589f7180e29/aispecs/spec_technical.md#163-internal-commands)). It is installed only when `approvers` is not empty; changing `approvers` from empty to not empty, or back, takes effect when each instance next starts.

## 3. The request

`kankan approval-request` reads the hook JSON from standard input and writes a request file `<run dir>/approvals/<instance>.json` (`code`, `tool`, `command`, `cwd`, `reason` when the hook gives one, `created_at`), created with `O_EXCL` and mode 0600. It then waits for the decision file `<instance>.decision.json`, checking every second, until `approval_wait_minutes` (bounded by the hook timeout of [§1](#1-evidence-and-unknowns) minus a margin). It prints the decision in the hook's output format and deletes both files. On timeout, on a missing launcher, or on any error it prints **deny**: a failure never approves.

The code is four characters from an alphabet without look-alikes (no `0`, `O`, `1`, `I`), random, never reused on the same card.

## 4. The launcher

The launcher sees the request file at its next screen poll, logs `approval_request` (with the command masked as in [§6](#6-masking)), sets the instance's wait reason `approval`, suspends writes and the inactivity timer, and posts the comment of [functional §3](harnessapproval_spec_functional.md#3-the-approval-request) through the usual label and comment helpers (`Answer needed` with the cause `approval`, `op_id=f"approval-{task_id}-{code}"`).

Comments arriving on the card while a request waits go through the reader as usual. A comment whose first word is `approve` or `deny`:
- from a member whose username is in `approvers`, naming the waiting code: the launcher writes the decision file (`allow` or `deny`, with the text after the code as the reason for `deny`), removes the label, posts the outcome and logs `approval_decision` with the member id;
- otherwise: a comment saying it was ignored and why; the request keeps waiting.

Other comments are not delivered while a request waits; they are delivered after the decision, as today.

When the instance loses the card (stop, `HOLD`, move, archive), the launcher writes `deny` before releasing it. When the screen shows the harness prompt itself (the user answered in the session, or the hook did not fire), the classification of [workflowagents §9](../workflowagents_spec_functional.md#9-harness-prompts) applies unchanged.

## 5. What it would affect

Without running anything, the launcher:
- resolves `cwd` and states whether it is inside the instance's worktree (symbolic links resolved);
- splits the command with `shlex`; when it is a single `rm` (no `;`, `&&`, `|`, `cd`, subshell, variable or command substitution), expands its arguments with `glob` relative to `cwd` and lists at most 50 matches, then the count;
- otherwise writes the reason it cannot tell ("changes folder", "runs several commands", "uses variables").

A listing is a snapshot: the comment says when it was taken.

## 6. Masking

Before posting or logging, the command and the folder pass through `adapters.clean` and a mask for secrets: values of assignments and options whose name contains `TOKEN`, `KEY`, `SECRET`, `PASSWORD` or `AUTH` (case ignored), `Authorization:` headers, and runs of 32 or more base64 or hex characters. Each becomes `***`. The request file on disk keeps the unmasked command for the hook; it is deleted with the decision.

## 7. Configuration

`config.py`, project configuration: `approvers: list[str] = []` (Trello usernames, validated against the board's members at `kankan up` and by `doctor`, which reports unknown names), `approval_wait_minutes: int = 60` (positive, at most the hook timeout).

## 8. Trello usage

None new: comments, labels and member usernames are already read and written.

## 9. Tests

- **Unit:** request and decision file handling (exclusive creation, deny on timeout, on error and on a missing launcher); code alphabet; command analysis of [§5](#5-what-it-would-affect) for a plain `rm *`, `cd x && rm *`, `rm $DIR/*`, a pipeline; masking of [§6](#6-masking).
- **Launcher:** an approver's `approve` with the right code allows; a wrong code, an old code, or a non-approver's `approve` is ignored with a comment; `deny` with text forwards the text; the card leaving the instance denies; no other comment is delivered while a request waits.
- **Observation gate before release:** the answers to [§1](#1-evidence-and-unknowns) on a real Claude Code session, recorded in [`docs/adapter-notes.md`](../../docs/adapter-notes.md).
