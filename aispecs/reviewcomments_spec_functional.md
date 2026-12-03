# Comments for reviewers (not implemented) — functional specification

**Companion:** [`reviewcomments_spec_technical.md`](reviewcomments_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

An agent calls `block "<reason>"` for an obstacle that prevents completing the card ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)). Besides merge conflicts, a reviewer also blocks for objections about the card's content, such as a design it judges unsafe. Today the user can send the card back to review, but the next reviewer does not receive the card's comments: `kankan task` gives the comment thread to implementers only ([§22.4.1](spec_functional.md#2241-kankan-task---json)). The reviewer knows nothing of the earlier block or of the user's answer to it, finds the same objection and blocks again, as many times as the card is sent back.

Observed on 2026-12-03 with card `bAQBTTIi`: codex-1 blocked it over a security trade-off in the specification; the user commented "The security implications are accepted without any changes. Proceed with integration." and resolved the card; codex-1 reviewed it again and blocked it for the same reason, reworded.

This feature gives reviewers the comment thread, as implementers have it, and makes a board member's answer to a block binding for the reviewers that follow. Board membership already decides who can instruct the agents ([technical §17](spec_technical.md#17-security)): a member can also edit the card's description, which is the specification the reviewer checks, so a comment gives no member a power they do not already have.

## 2. Comments in review tasks

`kankan task --json` of a review task has `comments`: the card's comment thread, oldest first, with the same fields and the same filter as for implementation tasks (comments by people outside the board are omitted). `handoff` stays an implementation field.

For the reviewer the thread is context, as it is for the implementer: it shows what was discussed, asked, blocked and decided on the card. The card's description remains the specification the branch is checked against.

## 3. Overruling a block

To overrule a block, the user:
1. comments the decision on the card, for example "The security trade-off is accepted as specified. Integrate.";
2. sends the card back to review in one of two ways:
   - **drag it** from `Blocked` to the `Implemented` list of a seat (any seat's: the reviewer is chosen by type, not by list, [§9.2](spec_functional.md#92-eligibility)); this works for a card blocked without a merge in progress, and is unchanged behaviour: a card dragged this way while its merge is still unfinished gets "merge not completed" and waits, as today;
   - **`kankan resolve <shortLink> --done`**, unchanged ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)), which is needed after finishing a merge by hand.

A card dragged into a seat's `Review` list is not taken: that list holds the cards a reviewer is working on.

**What the reviewer does.** A comment by a board member written after kankan's comment announcing a block answers that block. The reviewer:
- follows it: the issue it settles is not a reason to `block`, `fail` or `ask` again, also when the reviewer would word the issue differently;
- when it still disagrees, says so once with `kankan note` and goes on with the review (`sync`, tests, `verify`, `integrate`, `done`);
- reviews everything the answer does not settle as usual, and may block for a new reason.

When several comments answer a block, or several blocks were answered, the newest answer prevails on the issue it settles. A comment that does not answer a block (a remark to the implementer, a discussion) is context: the reviewer never carries out on the branch the implementer's actions again ([§13.1](spec_functional.md#131-skill), item 3).

## 4. Hints on the board and in the terminal

- The `block` comment ([§12.4](spec_functional.md#124-unresolvable-conflicts-and-block)) adds, after `To resolve: kankan resolve <shortLink>`, the line: "To overrule: comment your decision on this card, then drag it to an `Implemented` list (or run `kankan resolve <shortLink> --done`)." For a block with a merge in progress the drag is not offered: "To overrule: comment your decision on this card, then finish the merge and run `kankan resolve <shortLink> --done`."
- `kankan resolve <shortLink>` on a card blocked without a merge in progress adds to its message: "To overrule the block, comment your decision on the card first: the next reviewer reads it."

## 5. Changes to the initial specification

- **[§12.4](spec_functional.md#124-unresolvable-conflicts-and-block) Unresolvable conflicts and `block`:** the `block` comment adds the `To overrule:` line, and a block is overruled as in [§3](#3-overruling-a-block).
- **[§13.1](spec_functional.md#131-skill) Skill:** item 1 gives the comments to reviewers too; item 3 adds that a board member's answer to a block is followed as in [§3](#3-overruling-a-block); item 5 adds that an issue settled by such an answer is never a reason for `ask`, `fail` or `block`.
- **[§14](spec_functional.md#14-communication-through-trello) and the user manual's blocked cards section:** the two ways of sending a blocked card back, with the comment first.
- **[§18.3](spec_functional.md#183-acceptance-tests) Acceptance tests:** the tests of [§7](#7-acceptance-tests).

## 6. Changes to the questions specification

- **[§22.4.1](spec_functional.md#2241-kankan-task---json) `kankan task --json`:** "For implementation tasks, `task` adds `comments` … and `handoff`" becomes: for implementation and review tasks `task` adds `comments`; for implementation tasks also `handoff`.

## 7. Acceptance tests

1. A review task's `task --json` has `comments`, oldest first, without comments by people outside the board; it has no `handoff`.
2. A card blocked by a reviewer without a merge in progress, dragged to a seat's `Implemented` list: claimed for review by a seat of a type other than the implementer's, with the earlier block comment and the user's answer in `comments`.
3. The same card sent back with `kankan resolve <sl> --done` instead: same result.
4. A card blocked with a merge in progress, dragged to `Implemented` before the merge is finished: "merge not completed" and no claim, as today.
5. The `block` comment carries the `To overrule:` line, with the drag only when no merge is in progress; `kankan resolve <sl>` on a card blocked without a merge shows the hint.
6. Live agents run: a reviewer that blocks for a design objection, answered by a comment accepting it and the card dragged to `Implemented`, integrates the card on the next review instead of blocking again.

## 8. Out of scope

- A decision given on the command line (`kankan resolve <shortLink> --done "<decision>"`) and recorded with the card: considered and dropped, since board members can already instruct the agents and the comment already reaches the reviewer.
- Checking mechanically that a new block reason differs from an answered one: the skill rule decides; the user can answer again more clearly.
- Merging a card with no further review: the reviewer still syncs, tests and integrates.
