# Board with too many lists — functional specification (not implemented)

kankan reports a board that has reached Trello's limit of lists with its own error, instead of saying that Trello refused the credentials.

## 1. Problem

A Trello board holds at most a fixed number of lists (3000), and archived lists count toward that limit. Trello's REST API cannot delete a list, so a board whose lists are archived again and again (for example a board used for tests) reaches the limit. From then on Trello refuses to create any list on that board with the reason `BOARD_TOO_MANY_LISTS`.

kankan reports that refusal as `Trello refused the credentials (403) …`, the same message it gives for an invalid token or for a board the account cannot read. The user is sent to renew credentials that are valid, and is not told what is wrong with the board.

## 2. The error

When Trello refuses to create a list because the board has too many lists, the command stops with:

- the exit status `needs_action` (14), not `config_error`;
- a message that starts with `Too many lists in board`, names the list kankan was creating, says that the board reached Trello's limit of lists and that archived lists count toward it, and tells the user to delete archived lists they no longer need (in Trello: board menu, `Archived items`, `Lists`) and to run the command again.

The message does not mention credentials and does not suggest `kankan init --reauth`.

Every other refusal of the credentials or of access to the board (401 or 403 for any other reason) keeps its current message, `Trello refused the credentials …`, and its current status `config_error`.

## 3. Where the user meets it

kankan creates lists only in these commands, which therefore are the ones that can report the error:

- `kankan init`, when it creates a missing workflow list ([operations F§2.1](v0.2/workflowops_spec_functional.md#21-kankan-init));
- `kankan doctor`, when it recreates a deleted workflow list ([operations F§4](v0.2/workflowops_spec_functional.md#4-kankan-doctor));
- `kankan migrate`, when it creates the lists of the new layout ([operations F§3](v0.2/workflowops_spec_functional.md#3-board-version-and-kankan-migrate)).

The lists created before the refusal stay on the board. After the user frees room and runs the same command again, it finds them, creates only the lists still missing and completes as usual, as it does today after any interruption. Nothing else about these commands changes.

Agents and running instances never create lists, so they are not affected.

## 4. Changes to the current specification

- [Operations F§8](v0.2/workflowops_spec_functional.md#8-errors-and-recovery) gains the row: "Board at Trello's limit of lists when kankan creates one | The command stops with `needs_action` and `Too many lists in board …`; credentials are not questioned; running it again after deleting archived lists completes it."

## 5. Acceptance tests

1. `kankan init` on a board where Trello refuses to create a list with `BOARD_TOO_MANY_LISTS` exits with status 14 and a message starting with `Too many lists in board` that names the list and mentions archived lists; the message contains neither `refused the credentials` nor `--reauth`. Once the board accepts new lists, running `init` again creates the missing lists without duplicating the ones created before.
2. `kankan doctor` repairing a deleted workflow list on such a board gives the same error.
3. An invalid token still gives `Trello refused the credentials (401) …` with status `config_error`; a 403 for any other reason still gives `Trello refused the credentials (403) …`.

## 6. Out of scope

- Freeing room on the board for the user: kankan never deletes or moves the user's lists.
- Warning before the limit is reached, or counting the board's lists.
- Other Trello limits (cards per board or per list, labels, checklists): they keep the current treatment.
