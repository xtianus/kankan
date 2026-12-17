# Reconcile remedies — functional specification (not implemented)

## 1. Purpose

`kankan reconcile --fix` repairs only the certain cases ([ops F§5.1](workflowops_spec_functional.md#51-kankan-reconcile)) and lists the issues it found. Today an issue it does not repair is printed exactly as in report mode, with no word on why it was left or what would resolve it, and an issue it did repair is printed twice: once as found and once as `fixed`. A user who runs `--fix` again sees the same lines forever. The commonest case is a project whose agents are not running: an instance that died, or was stopped by `kankan stop`, keeps its card, and only a running kankan restarts it:

```
holder_not_alive: 6b23aeda3eb375d29f01dc4f — 1Ll28ayM: held by impl-claude-1, which is dead
instance_dead: impl-claude-1 — impl-claude-1 is dead
```

This feature makes `reconcile` say, for every issue it leaves, why it was not repaired and what resolves it (here: start kankan), lists after a repair only the issues that remain, and makes `kankan doctor` suggest starting kankan before suggesting `reconcile` when kankan is not running.

Changes [ops F§5.1](workflowops_spec_functional.md#51-kankan-reconcile) (`kankan reconcile`) and [ops F§4](workflowops_spec_functional.md#4-kankan-doctor) (the `reconcile` line of `doctor`). What `reconcile` detects and what `--fix` repairs do not change.

## 2. The remedy of an issue

Every issue `reconcile` prints is followed by its **remedy**: one indented line saying why the issue is still there and what resolves it. A remedy names a command when one resolves the issue, says "nothing to do" when kankan resolves it by itself, and says what the person has to decide otherwise. Issues that share one remedy (an instance and the cards it holds) are printed together, followed by their remedy once.

**Kankan running.** kankan is *running* when the project's dispatcher runs ([agents F§7.1](workflowagents_spec_functional.md#71-kankan-up)). When it is not, *start kankan* below means: "run `kankan start`" when the last `kankan stop` is still recorded (it also restores autostart, [agents F§7.4](workflowagents_spec_functional.md#74-kankan-start)), and "run `kankan up`" otherwise.

The remedies:

| Issue | Remedy |
|---|---|
| An instance that is dead, or a card held by an instance that is dead or not started (`holder_not_alive`, `instance_dead`) | kankan not running: "kankan is not running, and only a running kankan restarts its instances; they keep their cards and worktrees", then *start kankan*, which restarts each instance so that it resumes its card (an instance holding no card is removed). This remedy names no instance, so after a `kankan stop` all the stopped instances and their cards share it. kankan running: "nothing to do: the dispatcher restarts it at its next cycle" (or removes it when it holds no card). kankan running but the instance given up after repeated failed starts: "kankan gave up restarting <instance>", then "run `kankan up`", which clears the give-up. |
| A card held by an instance that no longer exists (`holder_not_alive` naming it) | "no instance <instance> exists, so nothing restarts it": run `kankan release <card> --force`; the card stays in its list and is taken again. |
| A card held by a dead instance whose worktree is gone (both `holder_not_alive` and `stranded_card`) | the remedy of a stranded card below, for both lines: restarting the instance would not bring its work back. |
| An instance whose processes survive outside its launcher, or a card it holds (`instance_unavailable`, `holder_not_alive` naming it) | "processes of the instance still run, so kankan does not restart it": run `kankan instance recover <instance> --kill`, and *start kankan* when it is not running. |
| A pending reassignment from a usage-limited instance | kankan running: "nothing to do: the launcher or the dispatcher completes it". Not running: *start kankan*. |
| A record whose card is in another list, or whose card is archived, deleted or on another board, while its holder is running | "a running instance holds it: the dispatcher's record update follows the card once the instance lets it go"; nothing to do. With its holder dead or unavailable, the remedy of that holder. |
| A card in `Done` without its merge | "kankan never merges or moves a card on its own": move the card back to `Integration` to integrate it, or, when it needs no merge, move it into `Done` yourself, and `reconcile` no longer reports it. |
| A dependency that cannot be satisfied | "edit the card's dependencies": the card waits until then. |
| Several branches for one card | "kankan cannot tell which branch is the card's": delete the ones that are not. |
| A `blocked-…` worktree whose card left `Blocked` | "it may hold unsaved work": remove it with Git once its work is saved or no longer needed. |
| An old `Answer needed` or `Error` label | answer the question or deal with the error on the card, as its comments say. |
| A failed push of an integration branch | "kankan pushes it again with the next card it integrates"; to publish it now, push it with Git. |
| An integration branch checked out | check out another branch in the worktree named. |
| A commit on an `integration:` branch that kankan did not make | "kankan never rewrites it": check that the commit belongs there. |
| An invalid binding | run `kankan doctor`, which gives the manual step. |
| A record kankan cannot read | "kankan never changes a record it cannot read": report it with the audit log. |
| An issue `--fix` repairs (a stale title prefix, a stranded card, a record held by no instance whose card the user moved or that is archived, deleted or on another board, an orphan attachment directory) | In report mode: "`kankan reconcile --fix` repairs it". After `--fix`, still there: "the repair was skipped" or "the repair failed", with the reason when kankan knows it (a running instance took the card meanwhile, the card moved meanwhile, Trello refused with its message, kankan could not read the card) and otherwise "see the audit log", then "run `kankan reconcile --fix` again". |

## 3. The output of `--fix`

`kankan reconcile --fix`:
1. repairs the certain cases, as today;
2. prints one `fixed` line per repair, as today;
3. looks again at what remains and prints each remaining issue with its remedy (§2). An issue that a repair resolved is not printed again;
4. ends with "No issues remain." when it repaired something and nothing remains; prints "Nothing was repaired." before the remaining issues when it repaired nothing; prints "No issues found." as today when there was nothing to repair or report.

Report mode (without `--fix`) prints the same issues and remedies, and only reports.

The `--json` output gives each issue its remedy as well, so that a script can show it; the fields it has today keep their names and meanings.

## 4. `kankan doctor`

The `reconcile` line of `doctor` ([ops F§4](workflowops_spec_functional.md#4-kankan-doctor)) stays a warning with the number of issues. Its step:
- when kankan is not running: *start kankan* (§2) first, then `kankan reconcile` to see what remains;
- when kankan is running: `kankan reconcile`, then `kankan reconcile --fix` if appropriate, as today.

## 5. Acceptance tests

1. With kankan not running and two instances stopped by `kankan stop`, each holding a card, `kankan reconcile --fix` prints both instances and their cards together, followed once by a remedy saying kankan is not running and to run `kankan start`; without a recorded stop it says to run `kankan up`. Running `--fix` again repeats the same remedy and changes nothing.
2. With the dispatcher running and a dead instance holding a card, the remedy says there is nothing to do; with the instance given up, it says to run `kankan up`.
3. An `unavailable` instance's remedy names `kankan instance recover <instance> --kill`; a card held by an instance that no longer exists gets `kankan release <card> --force`; a card held by a dead instance whose worktree is gone gets "`kankan reconcile --fix` repairs it" on both its lines in report mode.
4. `--fix` that removes a stale title prefix prints the `fixed` line and does not list the stale prefix again; when nothing remains it ends with "No issues remain."; when it repaired nothing it says "Nothing was repaired.".
5. Report mode prints "`kankan reconcile --fix` repairs it" under a stale title prefix, and a `Done` card without a merge gets the remedy that tells to move it back to `Integration` or into `Done` by hand.
6. `--json` gives every issue a remedy and keeps the fields `kind`, `subject`, `detail` and `fixed`.
7. `kankan doctor` with reconcile issues and kankan not running gives a step that starts with starting kankan; with kankan running, the step names `kankan reconcile` as today.

## 6. Out of scope

- `reconcile` never starts, restarts or recovers anything: it only says what to run. `--fix` repairs the same cases as today.
- What `reconcile` detects, and the dispatcher's automatic repairs, do not change.
- `kankan status` and the other `doctor` lines do not change.
