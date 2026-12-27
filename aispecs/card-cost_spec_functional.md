# Tokens used by a card — functional specification (not implemented)

kankan counts the tokens that the agents use on each card. When it finishes a card, it posts a comment with the totals and attaches a file with the details. A command shows the same details at any time. This feature adds a comment and an attachment to [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments), a command to [operations F§9.1](workflowops_spec_functional.md#91-user-commands) and the counting of teammates to [skills F§4](workflowskills_spec_functional.md#4-team-review) and of partners to [strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees). How it works is in the [technical specification](card-cost_spec_technical.md).

## 1. Decisions

Asked by the user:
1. Tokens are counted, with input, cache writes, cache reads and output kept separate.
2. The tokens of partners and of team review are included.
3. The counts are separate for each phase.
4. The tables are attached to the card as a Markdown file, and the comment states only the totals.

Proposed by the analyst, to be confirmed with the approval of this file:
1. The counts are also separate for each model, because the same number of tokens weighs differently on different models.
2. The comment and the file are added each time kankan finishes the card ([§4](#4-on-the-finished-card)), and `kankan cost` shows the tables at any time ([§5](#5-the-command)).
3. The work on a question card has a row of its own, `Question`, instead of being added to `Implementation`.
4. Usage that could not be read is named as not counted and never shown as zero ([§3.3](#33-what-could-not-be-counted)).
5. Counting has no setting: it is always on, uses no tokens itself and changes nothing in what the agents do.
6. The attached file is for the user only, not for the agents that work on the card later ([§4.1](#41-the-file)).

## 2. What is counted

### 2.1 The four kinds of tokens

| Column | Meaning |
|---|---|
| Input | text sent to the model that was neither read from nor written to its cache |
| Cache writes | text sent to the model and stored in its cache |
| Cache reads | text the model read again from its cache |
| Output | text the model wrote, its reasoning included |

The four columns never overlap. Their sum is not shown: cache reads are usually most of it and weigh far less than the rest.

A harness may not report one of the kinds: Devin does not report cache writes, which are part of its `Input`. A number in the tables is the sum of what was reported. When nothing in a row reported a kind, its cell shows `–`, not `0`. When only a part of the row did, the cell shows the sum of that part, and the row of the model in the second table shows the `–`.

### 2.2 Whose tokens

A card's count includes what its agents use, apart from the limits of [§7](#7-limits), from the moment an instance takes the card until it gives the card up, for whatever reason, and ends the answer it was writing then:
- the agent of the phase, with the subagents it starts and the advisor model it consults;
- its partners;
- its team review teammates, also when a teammate ran out of time and gave no answer.

What the agent does because the user writes to it, on the card or in its terminal, while it holds the card is part of the card. When a card is taken from an agent stalled by a usage limit and given to another ([limit-reassign F](limit-reassign_spec_functional.md)), the work of both is counted, each until it stops holding the card. What the stalled agent does afterwards is not.

Every request is counted once. A partner that starts from a copy of the agent's conversation, or continues an earlier one, adds only its own new requests, and not again those of the conversation it received.

The counts belong to the card for good. A card that leaves the workflow and comes back, also after it was archived, goes on from the counts it had.

### 2.3 Phases and rounds

Tokens are counted in the phase in which they were used: `Analysis`, `Implementation`, `Review` or `Integration`. A card that goes through a phase several times (after a review with objections, a test failure, a change of agent or a move by the user) has all its rounds added up in that phase. The work of answering a question card, the summary for its handoff included, is counted in `Question`. The work of the analyst who finds that a card is a question is counted in `Analysis`. When a question card becomes a task, the requests after that moment are counted in the phases of the task, also when the same agent goes on with it, and the `Question` row stays.

## 3. How the counts are shown

### 3.1 The tables

The attached file and the command show the same two tables:
1. **By phase.** One row for each phase that used tokens, in the order `Question`, `Analysis`, `Implementation`, `Review`, `Integration`, then `Total`. When partners or teammates used tokens in a phase, rows below it divide its tokens between `agent`, `partners` and `team review`, in this order and only for those that used some.
2. **By model.** One row for each model, with the name its harness gives it, from the one with the most output to the one with the least. A model used through two harnesses under the same name is one row. Usage without a model name is in the row `unknown`.

The two tables are separate totals of the same tokens: they do not say which model was used in which phase. The machine-readable form of the command does.

For example (the numbers are invented):

| Phase | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| **Analysis** | 310 k | 390 k | 9.80 M | 92.0 k |
| – agent | 1.20 k | 390 k | 9.10 M | 71.0 k |
| – team review | 309 k | 0 | 700 k | 21.0 k |
| **Implementation** | 2.10 k | 510 k | 12.4 M | 88.0 k |
| **Review** | 1.10 k | 260 k | 5.10 M | 44.0 k |
| **Integration** | 310 | 80.0 k | 610 k | 3.10 k |
| **Total** | 314 k | 1.24 M | 27.9 M | 227 k |

| Model | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| `claude-opus-5-6` | 4.71 k | 1.24 M | 27.2 M | 206 k |
| `gpt-6.2-sol` | 309 k | 0 | 700 k | 21.0 k |

### 3.2 Numbers

Numbers below 1,000 are exact. Larger ones have three significant digits followed by `k` (thousands) or `M` (millions), so the rows may not add up to the last digit. The machine-readable form of the command gives the exact numbers.

### 3.3 What could not be counted

When the counts may lack something, a list headed `Not counted:` follows the tables and the row `Total` is named `Total (incomplete)`. The list has one line for each case, which names the phase, the worker and the reason, for example:
- `implementation, partner codex-gpt62sol-high: no usage found`
- `analysis, team review devin-swe21-low: not run, or no usage found`
- `review, agent review-claude-1: its usage could not be read`

Something that is not counted adds nothing to the tables: a phase in which nothing could be counted has no row. When nothing at all could be counted, the list is shown without tables.

Teammates that kankan leaves out of a team review, for example because their harness is paused, are not listed.

A card that agents already worked on before this feature was installed is counted from then on, and the list says so: `work before 2026-12-28 10:15`. The numbers are then too low, and the list is how the user knows it.

## 4. On the finished card

When kankan finishes a card itself, after its integration or after the user ticks `Question done`, it adds two things to the card: the file with the details, then the comment with the totals.

### 4.1 The file

The file is named `card-cost.md`. It begins with a heading that names the card and the time of the counts, for example `# Tokens used by the card TYTAbcNf until 2026-12-28 10:15`, followed by the tables and the list of [§3](#3-how-the-counts-are-shown).

When kankan finishes the same card again, the new file replaces the earlier one. A file of the same name that a person attached is kept. Agents that work on the card later do not receive kankan's file.

### 4.2 The comment

The comment has the four totals of the card and names the file, without any division by phase or model:

> kankan: tokens used by this card: input 314 k, cache writes 1.24 M, cache reads 27.9 M, output 227 k. Details in `card-cost.md`.

When something could not be counted, the comment says that the totals are incomplete, and the file says what is missing:

> kankan: tokens used by this card (incomplete): input 314 k, cache writes 1.24 M, cache reads 27.9 M, output 227 k. Details in `card-cost.md`.

When nothing at all could be counted, there are no totals to state:

> kankan: the tokens used by this card could not be counted. Details in `card-cost.md`.

The numbers are written as in the row `Total` of the tables, with `–` for a kind that nothing reported.

### 4.3 When they appear

- They appear within a few minutes of the card's arrival in `Done`, because the last answer of the agent is counted too. While kankan is stopped they wait, and they appear after the next start. They appear also when the user has moved or archived the card in the meantime.
- They show the counts at that moment. When the card is worked on again, the command shows higher numbers.
- The comment is a routine one: it mentions nobody.
- A card that leaves the workflow in another way (moved to `Done` or to another list by the user, archived or deleted) gets neither. The command still shows its counts.
- A finished card that the user sends back to a phase and that kankan finishes again gets a new comment and a new file, whose totals include the work already counted in the earlier ones.
- A finished card for which nothing was counted and nothing is known to be missing gets neither.
- When the file cannot be attached or the comment cannot be posted, kankan tries again. The comment appears only after its file, and neither appears twice. If the card was deleted, kankan gives up.

## 5. The command

`kankan cost` shows the counts of one card, given by its ID, its short link or its link, like the other card commands ([card-edit F§2](card-edit_spec_functional.md#2-which-card)).
- It works from every worktree of the project, at any time and for every card with counts, also when the card is finished, archived, deleted or on another board, and when kankan is stopped. It does not need the board.
- While an agent works on the card, the command includes the requests completed so far and adds `Work in progress: only completed requests are counted.` The tokens of a partner or teammate that is still running may be missing until it ends.
- When it knows only that something is missing, it shows the list of [§3.3](#33-what-could-not-be-counted).
- For a card without counts and with nothing known to be missing, one that does not exist included, it answers `no token usage is recorded for the card <card>`.
- A value that is none of the three forms is refused with the message of the other card commands.
- It changes nothing, on the board or elsewhere.
- Like the other commands, it can answer in a machine-readable form, with the exact numbers for each combination of phase, worker (agent, partners, team review) and model.

## 6. What stays the same

- What agents, partners and teammates do, the answers they give and the time they take.
- No conversation of a Claude Code or Codex teammate is left on the computer after the work on the card in that phase is over. Devin keeps its own, as it does today.
- Only numbers, names (instances, agent types, models) and times are kept for the counts, never the content of a conversation.

## 7. Limits

- **Requests Claude Code makes for itself.** Claude Code makes a few requests of its own in the background, such as the one that gives a conversation its title. They are not counted, and the list of [§3.3](#33-what-could-not-be-counted) does not repeat this on every card. They are about 7% of the cache reads and 3% of the output.
- **Conversations the user starts by hand** in an instance's working folder, outside the instance's terminal, while the instance holds a card are counted as the card's.
- **Deleted conversations.** What a harness deleted before kankan counted it, for example during a long stop of kankan, is listed as not counted.

## 8. Acceptance tests

1. A card goes through analysis, implementation, review and integration with one agent per phase. Within a few minutes of its arrival in `Done` it has one comment with only the four totals, and the attachment `card-cost.md` with a row for each of the four phases, the total and a row for each model. The totals of the comment are those of the file, and `kankan cost` shows the same numbers.
2. A card is reviewed twice, with a new implementation in between. Its `Implementation` and `Review` rows contain both rounds.
3. An implementer uses two partners, one of them continued with a second request. The `Implementation` row is divided into `agent` and `partners`. The numbers of the `partners` row are the sum of the requests the partners made themselves, each counted once, without those of a conversation copied from the agent.
4. An analyst asks teammates of three harnesses. `Analysis` has a `team review` row, and the models of all three are in the second table. No conversation of the Claude Code and Codex teammates is left on the computer afterwards.
5. A teammate is stopped when its time is over. The tokens it used until then are counted.
6. A card the user labelled `question` is answered and closed with `Question done`. The first table of its file has only the row `Question` and the total. Another question card is turned into a task and integrated: its file has the `Question` row and the rows of its phases.
7. `kankan cost` on a card that an agent is working on shows the work done so far. Run again after the agent has gone on, for example after its next note on the card, it shows more.
8. The usage of the only partner of an implementation cannot be found. The file lists it under `Not counted:`, the `Implementation` row has no `partners` row below it, and the last row is `Total (incomplete)`, and the comment says `(incomplete)`. When nothing else was counted either, the file has the list and no tables, and the comment says that the tokens could not be counted.
9. The user moves a card from `Review` to `Done`. The card gets no comment and no file, and `kankan cost` shows its counts.
10. kankan is stopped right after an integration and started again an hour later. The file and the comment appear once, after the start.
11. `kankan cost` on a card that no agent ever worked on answers that no token usage is recorded.
12. A card is implemented by Claude Code and reviewed by Devin. The cache writes show `–` in the `Review` row and in the row of the Devin model, and the number of Claude Code in the `Total` row.
13. An implementer stalled by a usage limit gives its card to another agent. The `Implementation` row has the work of both, and does not grow when the first one resumes.
14. A finished card is sent back to `Implementation` and integrated again. It has two comments, the second with higher totals, and one `card-cost.md`, with the numbers of the second. The agents of the second round did not receive the file of the first.

## 9. Out of scope

- Money: no price or cost in dollars.
- The percentage of a usage limit that a card used. The [usage allowances](harness-usage_spec_functional.md) belong to the whole account and cannot be divided exactly between cards.
- Cards finished before this feature is installed, and the earlier work of cards in progress.
- What kankan asks models outside the work on a card: model checks, usage readings, the search for the test command of a release, and the [Inspector](inspector_spec_functional.md).
- Totals over several cards, limits on the tokens of a card and warnings.
