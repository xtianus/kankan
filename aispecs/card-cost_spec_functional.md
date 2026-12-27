# Tokens used by a card — functional specification (not implemented)

kankan counts the tokens that the agents use on each card, posts the totals on the card when it is finished, and shows them at any time with a command. This feature adds a comment to [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments), a command to [operations F§9.1](workflowops_spec_functional.md#91-user-commands) and the counting of teammates to [skills F§4](workflowskills_spec_functional.md#4-team-review) and of partners to [strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees). How it works is in the [technical specification](card-cost_spec_technical.md).

## 1. Decisions

Asked by the user:
1. Tokens are counted, with input, cache writes, cache reads and output kept separate.
2. The tokens of partners and of team review are included.
3. The counts are separate for each phase.

Proposed by the analyst, to be confirmed with the approval of this file:
1. The counts are also separate for each model, because the same number of tokens weighs differently on different models.
2. The totals are posted on the card once, when kankan finishes it ([§4](#4-the-comment)), and `kankan cost` shows them at any time ([§5](#5-the-command)).
3. The work on a question card has a row of its own, `Question`, instead of being added to `Implementation`.
4. Usage that could not be read is named as not counted and never shown as zero ([§3.3](#33-what-could-not-be-counted)).
5. Counting has no setting: it is always on, uses no tokens itself and changes nothing in what the agents do.

## 2. What is counted

### 2.1 The four kinds of tokens

| Column | Meaning |
|---|---|
| Input | text sent to the model that was neither read from nor written to its cache |
| Cache writes | text sent to the model and stored in its cache |
| Cache reads | text the model read again from its cache |
| Output | text the model wrote, its reasoning included |

The four columns never overlap, so their sum is everything the card used. The sum is not shown: cache reads are usually most of it and weigh far less than the rest.

A harness may not report one of the kinds. Its column then shows `–`, not `0`. Devin does not report cache writes: they are part of its `Input`.

### 2.2 Whose tokens

A card's count includes everything its agents use from the moment an instance takes the card until the instance has finished its last answer about it:
- the agent of the phase, with the subagents it starts and the advisor model it consults;
- its partners;
- its team review teammates, also when a teammate ran out of time and gave no answer.

What the agent does because the user writes to it, on the card or in its terminal, while it holds the card is part of the card.

### 2.3 Phases and rounds

Tokens are counted in the phase in which they were used: `Analysis`, `Implementation`, `Review` or `Integration`. A card that goes through a phase several times (after a review with objections, a test failure, a change of agent or a move by the user) has all its rounds added up in that phase. The work of answering a question card is counted in `Question`. When a question card becomes a task, what follows is counted in the phases of the task, and the `Question` row stays.

## 3. How the counts are shown

### 3.1 The tables

The comment and the command show the same two tables:
1. **By phase.** One row for each phase that used tokens, in the order `Question`, `Analysis`, `Implementation`, `Review`, `Integration`, then `Total`. When partners or teammates worked in a phase, rows below it divide its tokens between `agent`, `partners` and `team review`.
2. **By model.** One row for each model, with the name its harness gives it, from the one with the most output to the one with the least.

For example (the numbers are invented):

| Phase | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| **Analysis** | 310 k | 420 k | 9.80 M | 92.0 k |
| – agent | 1.20 k | 390 k | 9.10 M | 71.0 k |
| – team review | 309 k | 30.0 k | 700 k | 21.0 k |
| **Implementation** | 2.10 k | 510 k | 12.4 M | 88.0 k |
| **Review** | 1.10 k | 260 k | 5.10 M | 44.0 k |
| **Integration** | 310 | 80.0 k | 610 k | 3.10 k |
| **Total** | 314 k | 1.27 M | 27.9 M | 227 k |

| Model | Input | Cache writes | Cache reads | Output |
|---|---|---|---|---|
| `claude-opus-5-6` | 4.71 k | 1.27 M | 27.2 M | 206 k |
| `gpt-6.2-sol` | 309 k | 0 | 700 k | 21.0 k |

### 3.2 Numbers

Numbers below 1,000 are exact. Larger ones have three significant digits followed by `k` (thousands) or `M` (millions), so the rows may not add up to the last digit. The machine-readable form of the command gives the exact numbers.

### 3.3 What could not be counted

When kankan knows that something worked on the card and could not read its usage, a list headed `Not counted:` follows the tables, with one line for each case that names the phase, who worked and the reason, for example:
- `implementation, partner codex-gpt62sol-high: no usage found`
- `analysis, team review devin-swe21-low: no usage found`
- `review, agent review-claude-1: its usage could not be read`

A teammate the agent was given and did not run is also listed as `no usage found`, because kankan cannot tell the two apart.

A card that agents already worked on before this feature was installed is counted from then on, and the list says so: `work before 2026-12-28 10:15`. The numbers are then too low, and the list is how the user knows it.

## 4. The comment

- kankan posts the comment when it finishes a card itself: after its integration, or after the user ticks `Question done`. It begins with `kankan: tokens used by this card`, followed by the tables and the list of [§3](#3-how-the-counts-are-shown).
- It appears within a few minutes of the card's arrival in `Done`, because the last answer of the agent is counted too. While kankan is stopped it waits, and it appears after the next start.
- It is a routine comment: it mentions nobody.
- A card that leaves the workflow in another way (moved to `Done` or to another list by the user, archived or deleted) gets no comment. The command still shows its counts.
- A finished card that the user sends back to a phase and that kankan finishes again gets a new comment, whose totals include the work already counted in the earlier one.
- A finished card for which nothing was counted and nothing is known to be missing gets no comment.
- When the comment cannot be posted, kankan tries again. It never appears twice. If the card was deleted, kankan gives up.

## 5. The command

`kankan cost` shows the counts of one card, given by its ID, its short link or its link, like the other card commands ([card-edit F§2](card-edit_spec_functional.md#2-which-card)).
- It works at any time and for every card counted in this copy of the project, also when the card is finished, archived or no longer on the board, and when kankan is stopped.
- While an agent works on the card, the counts include its work up to that moment, and the command adds `Work in progress is counted up to now.` The tokens of a partner or teammate that is still running may be missing until it ends.
- For a card with no counts it answers `no token usage is recorded for the card <card>`.
- A value that is not a card is refused with the message of the other card commands.
- It changes nothing, on the board or elsewhere.
- Like the other commands, it can answer in a machine-readable form, with the exact numbers for each phase, worker (agent, partners, team review) and model.

## 6. What stays the same

- What agents, partners and teammates do, the answers they give and the time they take.
- Conversations of teammates are not left behind on the computer: kankan keeps them only until it has counted them. Devin keeps its own, as it does today.
- Only numbers, names (instances, agent types, models) and times are kept for the counts, never the content of a conversation.

## 7. Limits

- **Requests Claude Code makes for itself.** Claude Code makes a few requests of its own in the background, such as the one that gives a conversation its title. It does not record them one by one, so they are not counted. In 336 past conversations of kankan's agents they were about 7% of the cache reads and 3% of the output.
- **Conversations the user starts by hand** in an instance's working folder, outside the instance's terminal, while the instance holds a card are counted as the card's.
- **Deleted conversations.** What a harness deleted before kankan counted it, for example during a long stop of kankan, is listed as not counted.

## 8. Acceptance tests

1. A card goes through analysis, implementation, review and integration with one agent per phase. Within a few minutes of its arrival in `Done` it has one comment with a row for each of the four phases, the total and a row for each model. `kankan cost` shows the same numbers.
2. A card is reviewed twice, with a new implementation in between. Its `Implementation` and `Review` rows contain both rounds.
3. An implementer uses two partners, one of them continued with a second request. The `Implementation` row is divided into `agent` and `partners`. The conversation the partner copied from the agent is not counted a second time, and neither is the partner's first request.
4. An analyst asks teammates of three harnesses. `Analysis` has a `team review` row, and the models of all three are in the second table. No conversation of the Claude Code and Codex teammates is left on the computer afterwards.
5. A teammate is stopped when its time is over. The tokens it used until then are counted.
6. A question card is answered and closed with `Question done`. Its comment has only the row `Question` and the total. Another question card is turned into a task and integrated: its comment has the `Question` row and the rows of its phases.
7. `kankan cost` on a card that an agent is working on shows the work done so far. Run again later, it shows more.
8. The usage of a partner cannot be found. The comment lists it under `Not counted:`, and no row shows a zero for it.
9. The user moves a card from `Review` to `Done`. The card gets no comment, and `kankan cost` shows its counts.
10. kankan is stopped right after an integration and started again an hour later. The comment appears once, after the start.
11. `kankan cost` on a card that no agent ever worked on answers that no token usage is recorded.
12. A card that uses Devin shows `–` for the cache writes of its Devin models, and the number of tokens does not include any request twice.

## 9. Out of scope

- Money: no price or cost in dollars.
- The percentage of a usage limit that a card used. The [usage allowances](harness-usage_spec_functional.md) belong to the whole account and cannot be divided exactly between cards.
- Cards finished before this feature is installed, and the earlier work of cards in progress.
- What kankan asks models outside the work on a card: model checks, usage readings, the search for the test command of a release, and the [Inspector](inspector_spec_functional.md).
- Totals over several cards, limits on the tokens of a card and warnings.
