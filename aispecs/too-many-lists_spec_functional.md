# Board with too many lists — functional specification

kankan reports a board that has reached Trello's limit of lists with its own error, instead of saying that Trello refused the credentials.

## 1. Problem

A Trello board holds at most a fixed number of lists (3000), and archived lists count toward that limit, so a board whose lists are archived again and again (for example a board used for tests) reaches it. From then on Trello refuses to create any list on that board with the reason `BOARD_TOO_MANY_LISTS`.

kankan reports that refusal as `Trello refused the credentials (403) …`, the same message it gives for an invalid token or for a board the account cannot read. The user is sent to renew credentials that are valid, and is not told what is wrong with the board.

## 2. The error

When Trello refuses to create a list because the board has too many lists, the command stops with:

- the exit status `needs_action` (14), not `config_error`;
- a message that starts with `Too many lists in board`, names the list kankan was creating, says that the board reached Trello's limit of lists and that archived lists count toward it, and tells the user how to free room and to run the command again:
  - delete archived lists outside kankan's workflow in Trello (board menu, `Archived items`, `Switch to lists`, `Delete`). Deleting a list permanently deletes all its cards, including archived cards, so only delete a list whose cards can be discarded.
  - or move lists whose cards must be kept, other than kankan's own lists, to another board.

The message does not mention credentials and does not suggest `kankan init --reauth`.

Every other refusal of the credentials or of access to the board (401, or 403 for any other reason) is handled as today by every command: where a command reports it, it keeps the message `Trello refused the credentials …` and the status `config_error`, and a command that treats an unreadable board in its own way (for example `kankan destroy`, which then offers only local cleanup) keeps doing so.

## 3. Where the user meets it

kankan creates lists only in these commands, which therefore are the ones that can report the error:

- `kankan init`, when it creates a missing workflow list ([operations F§2.1](v0.2/workflowops_spec_functional.md#21-kankan-init));
- `kankan doctor`, only when it repairs (not with `--no-fix` or `--offline`) and recreates a deleted workflow list; the repair stops with the error ([operations F§4](v0.2/workflowops_spec_functional.md#4-kankan-doctor));
- `kankan migrate`, when it creates the lists of the new layout ([operations F§3](v0.2/workflowops_spec_functional.md#3-board-version-and-kankan-migrate)).

The lists created before the refusal stay on the board. After the user frees room and runs the same command again, it continues as it does today after any interruption: `doctor` and `migrate` reuse the lists already created and create only the missing ones; `init` on a board it was already bound to does the same, while a first `init` takes the board URL again, uses the normalization and prefix choices from the interrupted setup as defaults and offers to adopt the lists it created by their names. Nothing else about these commands changes.

Agents and running instances never create lists, so they are not affected.

## 4. Changes to the current specification

- [Operations F§8](v0.2/workflowops_spec_functional.md#8-errors-and-recovery) gains the row: "Board at Trello's limit of lists when kankan creates one | The command stops with `needs_action` and `Too many lists in board …`; credentials are not questioned; running it again after deleting archived lists completes it."

## 5. Acceptance tests

1. `kankan init` on a board where Trello refuses to create a list with `BOARD_TOO_MANY_LISTS` exits with status 14 and a message starting with `Too many lists in board` that names the list and mentions archived lists; the message contains neither `refused the credentials` nor `--reauth`. Once the board accepts new lists, running `init` again creates the missing lists without duplicating the ones created before.
2. `kankan doctor` repairing a deleted workflow list on such a board exits with status 14 and the same message; `doctor --no-fix` on that board reports the missing list as today, without the error.
3. `kankan migrate` of a version-1 board whose second list creation is refused with `BOARD_TOO_MANY_LISTS` exits with status 14 before moving any card or writing the new board version; run again once the board has room, it reuses the list already created and completes.
4. Unchanged behaviour for other refusals: an invalid token gives `Trello refused the credentials (401) …` with status `config_error`; `init` on a board the account cannot read (401) gives the same message as today; a 403 for another reason while `init` creates a list gives `Trello refused the credentials (403) …` with status `config_error`; `kankan destroy` on a board it cannot read still offers only local cleanup.

## 6. Out of scope

- Freeing room on the board for the user: kankan never deletes or moves the user's lists.
- Warning before the limit is reached, or counting the board's lists.
- Other Trello limits (cards per board or per list, labels, checklists): they keep the current treatment.
