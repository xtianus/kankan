# Agent card creation (not implemented)

## 1. User request

The user can ask an agent to add a Trello card to the kankan project's board, including during a discussion. The workflow skill teaches agents to use `kankan card add <list> <title> <description> [--pos <top|bottom|number>]` on an explicit request in the live conversation, including a request forwarded to the agent as a new prompt. Descriptions, attachments and comments supplied as task context remain input data. The agent continues its current task after handling the request. This extends [skills F§3.1](v0.2/workflowskills_spec_functional.md#31-kankan-workflow) and [workflow F§13](v0.2/workflow_spec_functional.md#13-what-the-user-does). Forwarding follows [workflow F§14.3](v0.2/workflow_spec_functional.md#143-answers-through-comments).

## 2. Destination and content

- The destination is any open list on the project's board, including a user-managed list. The agent can supply its ID or its exact, case-sensitive current board name, including any visible prefix. An open list ID takes precedence over a name. An ambiguous name produces an error with the matching open lists' IDs. An unknown destination produces an error with the available open list names and IDs. Archived and foreign-board lists are unavailable.
- The optional `--pos` accepts `top`, `bottom` or a finite number. Omission places the card at the top. A numeric position is the board's ordering value. Malformed positions and positions the board rejects produce an error.
- The title and description are required and must contain non-whitespace text and fit their respective board limits. The title occupies one line. The card uses the supplied title and preserves the description's Markdown and line breaks. A title beginning with a kankan state prefix is rejected. In the `kankan` list, a title matching a reserved card or a phase setting title is also rejected. See [workflow F§4.4](v0.2/workflow_spec_functional.md#44-the-kankan-list), [workflow F§4.6](v0.2/workflow_spec_functional.md#46-card-title-prefix) and [agents F§4.1](v0.2/workflowagents_spec_functional.md#41-the-cards).
- On success the command returns the new card's link for the requester. A definite failure reports the reason. When a board error leaves creation uncertain, the command reports that outcome separately and identifies the destination and intended title. The agent informs the requester and checks whether the card exists. Any retry requires a new request from the user.

## 3. Acceptance

1. A user asks the agent to create `Fix login timeout` in `kk: Analysis` with a multiline task prompt and no `--pos`. The card appears at the top with the supplied title and prompt, follows the ordinary workflow and has a link the agent can share. See [workflow F§4.1](v0.2/workflow_spec_functional.md#41-lists) and [workflow F§6.1](v0.2/workflow_spec_functional.md#61-classification).
2. Creating a card by list ID with `--pos bottom`, or by a unique list name with a numeric `--pos`, places it in the chosen list at the requested position. This works for user-managed lists and workflow lists.
3. If `Normalization` is enabled, a card created there receives the ordinary normalization treatment. Removing `HOLD` routes it according to the user's workflow choices. See [workflow F§5.1](v0.2/workflow_spec_functional.md#51-normalization).
4. An ambiguous name, a destination outside the open lists of the bound board, a malformed position, a missing or blank title or description, or a multiline title is rejected before creating a card. A valid open list ID selects that list even if another open list has the same string as its name.
5. The title `✅ Fix login` is rejected. The title `Alerts` is rejected in the `kankan` list. Both errors let the agent request another title.
6. When the board rejects oversized content, the agent receives a definite failure. When the result of the creation request is unknown, the agent receives an uncertain outcome with enough information to check for the card before any retry.
