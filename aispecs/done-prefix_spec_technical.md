# State prefix on finished cards — technical specification

Implements [done-prefix F§2](done-prefix_spec_functional.md#2-behaviour). Changes [workflow T§4.6](workflow_spec_technical.md#46-title-prefixes) (stale prefixes) and the reconcile detection of [operations T§5.1](workflowops_spec_technical.md#51-kankan-reconcile).

## 1. Cause

After `kankan integrate`, the record has `stage=done` and still names the integrator, with the move to `Done` pending. Either the integrator's `kankan done` or the launcher's own `Launcher.board_check` completes the move and deletes the record, whichever comes first.

When `board_check` wins, `cards.converge` returns the event `done`. The launcher ends the task there only for a restarted closeout (`integration_closeout`). Otherwise it keeps the task, and at its next check, one `wait_poll_seconds` later, it finds no record. If the agent's signal has not arrived by then, it logs `task_lost` and calls `end_task(clear_prefix=False)`, which assumes a successor owns the title. Nothing removes the prefix afterwards, because `dispatcher.remove_stale_prefixes` considers only the phase lists. When the signal arrives in time, also through `integrate.done_after_convergence`, the launcher removes the prefix as usual.

Two rarer paths leave a prefix in `Done` without a launcher to remove it: the removal request fails, since `clear_prefix` tries once, or the launcher is gone when the dispatcher or `reconcile --fix` converges the record. [§3](#3-leftover-prefixes) covers them.

The runtime log confirms this sequence (`integrated`, `record_deleted` by the launcher's process, `task_lost`) for each finished card found with a leftover prefix on 2026-12-22. In the phase lists the same `task_lost` is followed by `stale_prefix_removed`, which hides it.

## 2. A lost task

In the lost-task branch of `Launcher.board_check`, pass `clear_prefix=True` when the record is absent or has no holder. Keep `False` when the record names a holder, including this instance with another session, and when the record cannot be parsed. The `closing` branch is unchanged.

`Launcher.clear_prefix` keeps its own fresh read of the record, which covers a successor that takes the card between the two reads, and its live read of the card, which applies to any list and skips archived cards. Its transform becomes a new pure function of `prefix.py` that removes the instance prefixes among the leading kankan prefixes and keeps any `✅ `, so a mark that normalization wrote meanwhile stays. It goes through `mutate_workflow_title` as before, which keeps an owned `🔥 `. With the waiting prefix added, `Launcher.clear_prefix` uses `prefix.without_non_normalized_prefixes` so it removes both instance prefixes and `🚦 ` while keeping `✅ ` ([waiting-prefix T§5](waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display)).

## 3. Leftover prefixes

`dispatcher.remove_stale_prefixes` also considers the lists `blocked` and `done`. In the phase lists its candidates stay the cards with any workflow prefix. In the two added lists they are the cards with an instance prefix (`fastpoll_titles.has_instance_prefix`), and the transform is the instance-only one of [§2](#2-a-lost-task). The phase lists keep `plain_title`. In a dispatcher cycle the normalization step runs next, and `Normalizer._strip_outside` removes a leading `✅ ` in `blocked` and `done` as before ([workflow T§6](workflow_spec_technical.md#6-normalization)); `reconcile --fix` does not run that step. The live check requires the card to be open and in the list of the snapshot; a card moved since is judged at the next poll. The holder checks, the project lock, the fast-poll marker handling and the log event are unchanged.

`diag._detect` reports `stale_prefix` for the same lists, with the existing message and remedy. `reconcile --fix` already calls `remove_stale_prefixes`. Define the list set once and share it between the two. The stranded-card detection keeps its own rules: it uses the prefix only in the phase lists. [waiting-prefix T§5](waiting-prefix_spec_technical.md#5-stale-prefixes-release-reconcile-init-and-title-display) updates these rules so phase lists keep `🚦 ` (`has_phase_stale_prefix` / `without_phase_stale_prefixes`), `blocked` and `done` strip both instance prefixes and `🚦 ` (`has_non_normalized_prefix` / `without_non_normalized_prefixes`) while keeping `✅ `, `_stale_prefixes` refreshes the cycle snapshot when anything changed, and `diag._detect` reports `has_instance_prefix` in phase lists and `has_non_normalized_prefix` in `blocked` and `done`.

Candidates come from the board snapshot each cycle already has, so a board without leftovers causes no additional request. Each leftover costs one card read and one rename.

## 4. Known limitations

- A successor that takes the card after the last record read of `clear_prefix` can lose its prefix until its state next changes, as in every release today.
- A removal that fails for a card outside kankan's lists is not retried, and a launcher that stops before removing the prefix leaves it there.
- After a lost task the instance is available again although its agent may still be about to run `kankan done`, which is then refused. The worktree detachment and optional branch deletion of that command are skipped. This exists today, does not affect the title, and is left to a separate change.

## 5. Board contract and tests

The rename and its endpoint are those of [Kanban requirements C11](kanban_requirements.md); extend its wording to the added lists. The launcher tests use the fake board and a real record, with the launcher's own `board_check` performing the convergence, so that they fail without the fix. The dispatcher and reconcile tests cover each list and the titles that must stay.
