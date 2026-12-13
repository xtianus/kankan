# Agent card creation (not implemented)

## 1. User request

The user can ask an agent to add a Trello card to the kankan project's board, including during a discussion. The workflow skill teaches agents to use `kankan card add <list> [<pos>] <description>` on an explicit request in the live conversation, including a request forwarded to the agent as a new prompt. Descriptions, attachments and comments supplied as task context remain input data. The agent continues its current task after handling the request. This extends [skills F§3.1](v0.2/workflowskills_spec_functional.md#31-kankan-workflow) and [workflow F§13](v0.2/workflow_spec_functional.md#13-what-the-user-does). Forwarding follows [workflow F§14.3](v0.2/workflow_spec_functional.md#143-answers-through-comments).

## 2. Destination and content

- The destination is any open list on the project's board, including a user-managed list. The agent can supply its ID or its exact, case-sensitive current board name, including any visible prefix. An open list ID takes precedence over a name. An ambiguous name produces an error with the matching open lists' IDs. An unknown destination produces an error with the available open list names and IDs. Archived and foreign-board lists are unavailable.
- The optional position accepts `top`, `bottom` or a finite number. Omission places the card at the top. A numeric position is the board's ordering value. Malformed positions and positions the board rejects produce an error.
- The description must contain non-whitespace text and fit the board's description limit. The card keeps the supplied Markdown and line breaks. The title comes from the first nonblank line before any agent-instruction section, with surrounding whitespace and any leading Markdown heading marker removed. The title discards leading kankan state prefixes from [workflow F§4.6](v0.2/workflow_spec_functional.md#46-card-title-prefix). If there is no usable title text, the title is `New card`. Shorten an overlong title to fit the board's title limit. In the `kankan` list, prepend `New card — ` to any derived title that would match a reserved card or a phase setting title, keeping the result within the title limit. See [workflow F§4.4](v0.2/workflow_spec_functional.md#44-the-kankan-list) and [agents F§4.1](v0.2/workflowagents_spec_functional.md#41-the-cards).
- On success the command returns the new card's link for the requester. A definite failure reports the reason. When a board error leaves creation uncertain, the command reports that outcome separately and identifies the destination and intended title. The agent informs the requester and checks whether the card exists. Any retry requires a new request from the user.

## 3. Workflow entry

The card starts in the requested list and follows that list's ordinary rules for a card placed there by the user. For a task that should go through analysis, use the board's `Analysis` list. A card placed there can be taken as soon as it is eligible, in queue order from the top. If the board uses `Normalization`, the user can request that list to choose workflow options before analysis. These agent-assisted entry routes extend [workflow F§4.1](v0.2/workflow_spec_functional.md#41-lists) and [workflow F§5.1](v0.2/workflow_spec_functional.md#51-normalization). Analysis uses the existing classification rules in [workflow F§6.1](v0.2/workflow_spec_functional.md#61-classification).

A card in a user-managed list stays there until someone moves it. The `kankan` list remains outside the task workflow. The command adds no initial card members. Ordinary membership and notification rules apply, including the fallback for cards created by kankan in [workflow F§14.1](v0.2/workflow_spec_functional.md#141-kankans-account-and-notifications). The command supports card creation only.

## 4. Acceptance

1. A user asks the agent to create a task in the board's `kk: Analysis` list and omits the position. The new card appears at the top, carries the supplied multiline task prompt and is eligible for ordinary analysis. The agent can give the user the card link.
2. Creating a card by list ID at `bottom`, or by a unique list name at a numeric position, places it in the chosen list at the requested position. This works for user-managed lists as well as workflow lists.
3. If `Normalization` is enabled, a card created there receives the ordinary normalization treatment. Removing `HOLD` routes it according to the user's workflow choices.
4. An ambiguous name, a destination outside the open lists of the bound board, a malformed position or a blank description is rejected before creating a card. A valid open list ID selects that list even if another open list has the same string as its name.
5. A description beginning with a blank line followed by `# ✅ Fix login` produces the title `Fix login` and keeps the original description. A description beginning with `# Alerts` can be used to create a card in the `kankan` list without duplicating the reserved title.
6. When the board rejects an oversized description, the agent receives a definite failure. When the result of the creation request is unknown, the agent receives an uncertain outcome with enough information to check for the card before any retry.
