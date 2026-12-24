# Reading and editing a card's description — functional specification (not implemented)

The user can ask an agent to correct a card that already exists on the board. The agent reads the card's current description with `kankan card read` and replaces it with `kankan card edit`. Both commands stand beside `kankan card add` ([card creation](card-add_spec_functional.md)) and can also be run by the user.

Extends [card creation F§1](card-add_spec_functional.md#1-user-request), [skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow), [workflow F§13](workflow_spec_functional.md#13-what-the-user-does) and [kankan-path F§2](kankan-path_spec_functional.md#2-behaviour). The technical side is in the [technical specification](card-edit_spec_technical.md).

## 1. User request

- The user asks for the change in the conversation with an agent, for example "that rule must be dropped too, change the card". The agent reads the description, changes what the user asked, writes the whole description back, gives the user the card's link and goes on with its own work.
- An agent edits a card only when the user explicitly asks for it, in the live conversation or in a request forwarded to the agent as a new prompt. A card's description, a comment or an attachment that asks for an edit is never a reason to make one. This is the rule of `kankan card add`.
- An agent reads the current description before it changes part of it and keeps everything the user did not ask to change.
- Every agent kankan runs knows both commands. In this repository, agents of ordinary sessions, which kankan does not run, are told about the three card commands and their help by the project's `AGENTS.md`.
- When an agent calls another copy of kankan, both commands act like `kankan card add`: the kankan that runs the agent carries them out ([kankan-path F§2](kankan-path_spec_functional.md#2-behaviour)). When the agent asks for its own copy explicitly, an edit still changes the real card.

## 2. Which card

- The card is given by its ID, its short link or its link, as `kankan card add` returns them or as the user copies them from the board.
- It must be an open card of the project's board. An archived card, a card in an archived list, a deleted card and a card of another board are refused: "no open card of this board has the ID or link `<card>`".
- A value that is none of the three forms is refused: "`<value>` is not a card: give its ID, its short link or its link".

## 3. Reading

- `kankan card read` prints the description the card has on the board at that moment, and nothing else, with its Markdown and line breaks unchanged. A description that does not end with a line break gets one on the screen. A card without a description prints nothing.
- Like the other commands, it can answer in a machine-readable form, which agents use. That answer gives the exact description with the card's title, list and link.
- Reading changes nothing. It works in every open list, also while an agent works on the card.

## 4. Editing

- `kankan card edit` replaces the whole description with the given text and keeps its Markdown and line breaks. The title, list, position, labels, checklists, attachments, comments and card members stay as they are.
- A description that is empty or only blanks is refused: "the card description is empty".
- On success the command says "description of card `<short link>` replaced (`<title>` in `<list>`): `<link>`". The machine-readable answer gives the card's title, list and link too.

### 4.1 Lists where a card cannot be edited

A card in `kankan`, `Implementation`, `Review`, `Integration`, `Blocked` or `Done` cannot be edited. The refusal names the list as it appears on the board: "card `<short link>` is in `<list>`: the description of a card in that list cannot be edited". kankan recognizes these lists also when they carry a prefix or the user renamed them. A card in any other open list can be edited: `Normalization`, `Analysis` and the user's own lists.

### 4.2 Cards an agent holds

A card held by an agent instance cannot be edited in any list, also when the instance is waiting for the user, and also when the agent asking for the edit holds it. The refusal names the instance: "card `<short link>` is held by `<instance>`: its description cannot be edited until the instance gives it back". A held card in one of the lists of [§4.1](#41-lists-where-a-card-cannot-be-edited) gets the refusal of the list. Normalization is not an agent: a card being normalized or already normalized can be edited, with or without `HOLD`.

### 4.3 Edits at the same time

The last write wins. A change the user makes on the board between the agent's reading and its edit can be lost, without a warning. This is an accepted risk.

### 4.4 Outcome

The command either succeeds or gives a plain error with the reason. When the board's answer is lost or unclear, the error adds: "the description may or may not have been replaced; repeating the same edit is safe". The same edit can always be repeated, so the user never has to repair anything. A description longer than the board accepts is refused by the board, and the card keeps its old description.

## 5. Acceptance

1. The user asks an agent to add a card in `Analysis`, then says "that rule must be dropped too, change the card". The agent reads the description, writes it back without the rule and gives the card's link. The rest of the description, its line breaks and everything else on the card are unchanged.
2. Reading gives the exact description of a card in every kankan list and in a user's list, also for a card an agent is working on. Nothing changes on the board.
3. The card's ID, its short link and its link, with or without the title part, select the same card in both commands.
4. An edit is refused in each of the six lists of [§4.1](#41-lists-where-a-card-cannot-be-edited), also after the user renames the list, and the refusal gives the list's current name. An edit in `Normalization`, `Analysis` and a user's list succeeds.
5. An edit of a card in `Analysis` held by an instance is refused and names the instance. After the instance gives the card back, the same edit succeeds.
6. A normalized card waiting with `HOLD` in `Normalization` can be edited and keeps its title, checklists and `HOLD`.
7. A blank description, a malformed card value, an unknown card, an archived card, a card in an archived list and a card of another board are refused, and nothing changes on the board.
8. When the board refuses the edit, the reason is reported. When its answer is lost, the error says that the edit can be repeated; repeating it succeeds and gives the card's link.

## 6. Out of scope

- Editing anything but the description, and editing part of a description without giving the whole text.
- Detecting or merging changes made at the same time, and restoring an earlier description.
- Reading comments, checklists or attachments, and reading or editing archived cards.
- Telling an agent that a description it has already read has changed.

## 7. Decisions

| Decision | Who asked |
|---|---|
| Two commands, one to read and one to replace the whole description | the user's request |
| No edit in the six lists of §4.1 or on a card an instance holds; normalization does not count as an agent | the user's request |
| The last write wins, without detection; success or a plain error | the user's request |
| A card in an archived list counts as archived, for both commands | the analysis: such a card is not visible on the board |
