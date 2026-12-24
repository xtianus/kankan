# Findings of `kankan doctor` shown as they are found — functional specification

`kankan doctor` shows each finding as soon as it has it, so the user sees it progress.

## 1. Problem

`kankan doctor` ([operations F§4](workflowops_spec_functional.md#4-kankan-doctor)) prints everything when it has finished. Checking the logins, asking each harness for its models, repairing the board and trying each model can take minutes, during which the user sees nothing and cannot tell whether `doctor` is working or hung.

## 2. What the user sees

1. **Each finding is a line, printed when its check ends.** The lines, their wording and their columns are today's, for example `  ok       git                    git 2.43`. Each harness, each login, each harness's model list, each setting card created or changed and each model tried gets its line without waiting for the next one. Findings of one quick check may appear together. A long finding takes more than one row ([doctor-width F§2](doctor-width_spec_functional.md#2-what-the-user-sees)).
2. **The order is today's**, with one exception: when `doctor` may repair, the lines of the models in use come in the order of the phases that use them, the order in which it tries them, not alphabetically. A model that needs no new try has its line at its place in that order.
3. **The lists come last.** After the last finding `doctor` prints "Manual steps:" and "Suggestions:" as today, each only when it has entries. No finding is printed twice.
4. **Manual steps remaining:** the last line, after the lists, is `needs_action: manual steps needed`. Today it comes first. The exit status does not change.
5. **The question about older caches** ([operations F§4](workflowops_spec_functional.md#4-kankan-doctor)) is asked when `doctor` reaches that check, below the findings already printed.
6. **When `doctor` cannot go on**, the findings already printed stay.
   - The board stops answering midway: `doctor` adds its `board` finding and the lists, as today. The board findings made before the failure, which today are lost, are kept.
   - An error that ends the command, such as "Too many lists in board": its message follows the findings and the lists are not printed.

This holds for every form of the command for people: the normal one, the one that only reports (`--no-fix`) and the one that skips the board (`--offline`).

## 3. Where the output goes

- Findings, and the lists when they are printed, go to the standard output, whatever the outcome. Today they go to the error output when manual steps remain. The line `needs_action: manual steps needed`, other errors and the question about older caches go to the error output.
- Findings also appear one by one when the output goes to a file or another program. If that program stops reading (for example `kankan doctor | head -3`), `doctor` still finishes its checks and repairs, with the same exit status.
- Asked for JSON, `doctor` prints only the JSON result, at the end, in today's form. Its findings are those of [§2](#2-what-the-user-sees), in the same order. An error that ends the command gives its JSON error without findings, as today.

## 4. Changes to the current specification

- [Operations F§4](workflowops_spec_functional.md#4-kankan-doctor) gains: `doctor` prints each finding as soon as it has it, then the manual steps and the suggestions.

[Up-progress F§3](up-progress_spec_functional.md#3-where-the-messages-appear) still holds: `doctor` prints none of the progress lines of `kankan up`.

## 5. Acceptance tests

1. While the login check of a harness is waiting for its answer, the lines for Git, tmux, the `kankan` path and that harness are already shown, and its login line is not.
2. With two models to try, the line of the first is shown before the second is tried.
3. With one manual step and one suggestion, the standard output holds each finding once, then "Manual steps:", then "Suggestions:"; the error output holds `needs_action: manual steps needed`; the exit status is 14.
4. With no manual step and no suggestion, the standard output holds only the findings, the error output is empty and the exit status is 0.
5. Asked for JSON, the standard output is one JSON result with every finding, and nothing else is printed, with and without manual steps. With "Too many lists in board" it is today's JSON error.
6. The board stops answering after the credentials were checked: the output keeps the `credentials` finding and ends with the `board` finding and its manual step.
7. A repair refused with "Too many lists in board": the findings made before it are shown, then the error.
8. With the output closed after the first line, a missing setting card is still created and the exit status is the usual one.
9. With older caches on a terminal, the findings that precede that check are shown before the question.

## 6. Out of scope

- Lines announcing a check before it starts, "still waiting" lines, timestamps, colours and a progress bar.
- Running checks in parallel or making them faster.
- Findings one by one in JSON.
- `kankan reconcile`, `kankan init` and the other commands.

## 7. Decisions

| Decision | Asked by |
|---|---|
| Findings are printed as soon as they are available | user, 2026-12-22 (card description) |
| Only findings, no line announcing a check: the card asks for findings, and the slow checks each give their own | analyst, 2026-12-22 |
| Findings always on the standard output: the outcome is not known when the first is printed | analyst, 2026-12-22 |
| JSON stays a single result at the end, so that programs reading it keep working | analyst, 2026-12-22 |
| Repairs go on when the output is closed, as today, when nothing is printed until they end | analyst, 2026-12-22 |
