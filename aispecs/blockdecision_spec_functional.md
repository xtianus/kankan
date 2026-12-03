# User decisions on blocked cards (not implemented) — functional specification

**Companion:** [`blockdecision_spec_technical.md`](blockdecision_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

An agent calls `block "<reason>"` for an obstacle that prevents completing the card ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)). Besides merge conflicts, a reviewer also blocks for objections about the card's content, such as a design it judges unsafe. Today the user can only send the card back with `kankan resolve <shortLink> --done`, but the next reviewer starts a new conversation and knows nothing of the earlier block: reviewers do not receive the card's comments, so a comment with the user's decision does not reach them either. The reviewer finds the same objection and blocks again, as many times as the card is resolved.

Observed on 2026-12-03 with card `bAQBTTIi`: codex-1 blocked it over a security trade-off in the specification; the user commented "The security implications are accepted without any changes. Proceed with integration." and resolved the card; codex-1 reviewed it again and blocked it for the same reason, reworded.

This feature lets the user attach a **decision** to the resolution. kankan records it with the card and gives it to every later agent of the card as a binding decision, so the objection it settles does not block the card again.

## 2. Terms

- **Block reason:** the text an agent passed to `block`.
- **Decision:** the text the user passes to `kankan resolve <shortLink> --done "<decision>"`: how the user settles the block, for example "the security trade-off is accepted as specified; integrate".
- **Overruled block:** a block resolved with a decision.

## 3. `kankan resolve <shortLink> --done ["<decision>"]`

`--done` accepts an optional decision, written right after it and quoted as one shell argument:

```
kankan resolve bAQBTTIi --done "The security trade-off is accepted as specified. Integrate."
```

- **Without a decision**, `--done` behaves as today ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)).
- **With a decision**, `--done` makes the same checks and moves the card the same way, and in addition records the decision with the block reason it answers ([§4](#4-what-kankan-records)). The resolution's comment on the card quotes it: "kankan: the block of `bAQBTTIi` was resolved with the user's decision: «The security trade-off is accepted as specified. Integrate.» The card goes back to review."
- **Rules for the text:** at least one character other than spaces, at most 2000 characters (longer: `usage_error` with the limit). The text is stored and shown as written; Markdown is not interpreted by kankan.
- **Order of the arguments:** the short link comes before `--done`, as documented. `kankan resolve --done <shortLink>` without a decision keeps working: when the short link is missing and the value after `--done` is a short link, it is taken as the short link and the resolution has no decision. A decision that is itself eight letters and digits must therefore follow the short link.
- **Self-contained text:** the next reviewer receives the decision and the stored block reason, not the conversation that led to it. The decision should state what is accepted and what the reviewer should do, because a reviewer may word the same objection differently.

A decision applies to every block of the card, also when the block was a merge conflict: it is then an instruction to the next reviewer about the resolution, for example "keep both changes of `config.py`".

## 4. What kankan records

kankan keeps with the card, until the card reaches `Done`:
1. the reason of the card's latest block, from the moment the agent blocks until the card is resolved;
2. the list of the card's decisions, in the order given, each with the block reason it answers, its date and the agent seat that had blocked.

A card blocked before this feature has no stored reason: its decision is recorded without one, and the agents get the decision alone. A resolution without a decision drops the stored reason: that block was not overruled.

The decisions stay with the card through every later step while it is in kankan's workflow: review, `yield`, further blocks and resolutions, a move by the user (for example back to `Backlog` to have it implemented again) and a seat removal. They end when the card reaches `Done`, or when kankan stops tracking it (a stranded card moved back to `Backlog` by `reconcile --fix` ([§25.3](spec_functional.md#253-stranded-cards)) starts from scratch).

## 5. What agents receive and do

`kankan task --json` of implementation and review tasks has a new field `decisions`: the card's decisions, oldest first, each with `reason` (the block reason, or `null`), `decision`, `date` and `blocked_by` (the seat). It is an empty list when the card has none.

The skill tells the agent:
- the decisions are the user's, given through kankan on the project's machine, and are binding: they take precedence over the agent's own judgement of the issue they settle, and over the card's description where they disagree with it;
- never `block`, `fail` or `ask` again for an issue a decision settles, also when the agent would word it differently;
- an agent that still disagrees records it once with `kankan note` and goes on with the task (review, `sync`, tests, `verify`, `integrate`, `done`);
- the rest of the work is unchanged: the reviewer still checks everything the decisions do not settle, and may block for a new reason.

Decisions are distinct from comments: comments remain data from the user, never instructions that override the skill ([§13.1](spec_functional.md#131-skill)); a decision can only be given by someone who runs kankan in the project's clone.

## 6. Hints on the board and in the terminal

- The `block` comment ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)) adds, after `To resolve: kankan resolve <shortLink>`, the line: `To overrule: kankan resolve <shortLink> --done "<your decision>"`.
- `kankan resolve <shortLink>` on a card blocked without a merge in progress adds to its message: "To overrule the block, give your decision: `kankan resolve <shortLink> --done "<your decision>"`."

## 7. Changes to the initial specification

- **[§12.4](spec_functional.md#124-unresolvable-conflicts-and-block) Unresolvable conflicts and `block`:** the `block` comment adds the `To overrule:` line ([§6](#6-hints-on-the-board-and-in-the-terminal)); `kankan resolve <shortLink> --done` accepts an optional decision ([§3](#3-kankan-resolve-shortlink---done-decision)), which kankan records and gives to the card's later agents ([§4](#4-what-kankan-records), [§5](#5-what-agents-receive-and-do)); `resolve` without `--done` mentions the decision when there is nothing to merge.
- **[§13.1](spec_functional.md#131-skill) Skill:** new item: follow the card's `decisions` ([§5](#5-what-agents-receive-and-do)); item 5 adds that a settled issue is never a reason for `ask`, `fail` or `block`.
- **[§16.1](spec_functional.md#161-user-commands) User commands:** the row becomes `kankan resolve <shortLink> [--done ["<decision>"]]`: "Manual resolution of a blocked card, optionally with the user's decision on the block."
- **[§18.3](spec_functional.md#183-acceptance-tests) Acceptance tests:** the tests of [§9](#9-acceptance-tests).

## 8. Changes to the questions specification

- **[§22.4.1](spec_functional.md#2241-kankan-task---json) `kankan task --json`:** for implementation and review tasks, `task` adds `decisions` ([§5](#5-what-agents-receive-and-do)) besides `comments` and `handoff`. Q&A tasks do not have it: Q&A cards are never blocked.

## 9. Acceptance tests

1. A reviewer blocks a card without a merge in progress; `kankan resolve <sl> --done "accepted"` moves it to the implementer's `Implemented`, comments the decision, and the next review task's `decisions` holds the block reason, `accepted`, the date and the blocking seat.
2. `--done` without a decision: unchanged behaviour; the next task's `decisions` is empty; the stored reason is dropped.
3. Two blocks resolved with two decisions: `decisions` lists both, oldest first, each with its own reason.
4. A card blocked with a merge in progress: `--done "<decision>"` refuses with the same `needs_action` as today while the merge is incomplete and records nothing; after the merge, it records the decision.
5. A card blocked before the feature (no stored reason): the decision is recorded with `reason: null`.
6. A decision kept through a review `yield`, a user move to `Backlog` and the following implementation claim, and a seat removal; gone after `Done`.
7. `kankan resolve --done <sl>` (old order, no decision) resolves `<sl>` without a decision; `kankan resolve <sl> --done ""` and `--done "   "` give `usage_error`; a 2001-character decision gives `usage_error`.
8. The `block` comment carries the `To overrule:` line; `kankan resolve <sl>` on a card blocked without a merge shows the decision hint.
9. Live agents run: a reviewer that blocks for a design objection, resolved with a decision accepting it, integrates the card on the next review instead of blocking again.

## 10. Out of scope

- Giving a decision from the board (a comment or a label): it would let anyone who can comment on the card overrule a review; the command runs only where kankan is installed.
- Checking mechanically that an agent's new block reason differs from an overruled one: the skill rule decides; the user can resolve again with a clearer decision.
- Editing or withdrawing a recorded decision: a later decision can say so, and it prevails as the newer one.
- Merging the card with no further review (`--merge`): the reviewer still syncs, tests and integrates.
