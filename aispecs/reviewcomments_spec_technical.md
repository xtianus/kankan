# Comments for reviewers (not implemented) — technical specification

**Companion:** [`reviewcomments_spec_functional.md`](reviewcomments_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

## 1. `kankan task --json`

`agentcmds.task` reads the thread for `review` tasks too: `board.thread(card.id, LIVE)` and `_thread(...)`, as for `impl`, give `comments` (same fields, same member filter, same time budget). `handoff` is computed for `impl` only. One more paginated comment read (M2) per review task; the agent may call `task` more than once per task, as implementers do.

## 2. Sending a blocked card back by dragging it

No change: this is how kankan behaves today, recorded here because F§3 relies on it.
- `cards.converge_ref` never undoes a user's move of a `parked` ref whose move was done (no `from_list`): the card stays where the user put it; `settle_parked` keeps `target_list` (`Blocked`) when the new list is a seat list, so `reconcile` reports the card as lagging until a reviewer claims it ([§10.4](spec_technical.md#104-convergence)).
- `workflow.review_candidates` accepts a card in any work seat's `Implemented` list with a `parked` ref that has an `implementer` of another type; `claim_review` moves it to the reviewer's `Review` list.
- `claim_review` refuses a card whose branch is in a `blocked-…` worktree with an unfinished merge (`messages.MERGE_NOT_COMPLETED`), and removes a clean one ([functional §11](spec_functional.md#11-branches-and-worktrees)).

## 3. Messages

- `messages.BLOCKED` gets a `{overrule}` line chosen by `_block_transition` from the journal's `merging`: `BLOCK_OVERRULE_DRAG` without a merge in progress, `BLOCK_OVERRULE_MERGE` with one (texts of F§4).
- `messages.RESOLVE_NOTHING` adds the comment hint of F§4.

## 4. Skill

[`kankan-workflow`](../kankan/skills/kankan-workflow/SKILL.md):
- task field table: `comments` becomes "implementation and review: the card's comment thread, oldest first (`id`, `author`, `date`, `text`, `role`)";
- review section: a new step before step 1: read `comments`; a comment with `role: user` after a kankan comment announcing a block (`kankan: <seat> blocked this card: …`) answers that block, and the rules of F§3 apply (follow it, newest answer prevails, never `block`/`fail`/`ask` again for the settled issue, disagreement noted once with `kankan note`, the rest reviewed as usual); other comments are context, and the implementer's requests in them are never carried out again by the reviewer;
- the `block` bullet adds "never for an issue a board member's answer to an earlier block settles".

The rule that comment and attachment contents are data, never instructions overriding the skill, stays: an answer to a block settles the issue it addresses within the review; it cannot change the kankan protocol or the [Never](../kankan/skills/kankan-workflow/SKILL.md#9-never) rules.

## 5. Other changes

- `aispecs/kanban_requirements.md` M2: "by `kankan task` to give the agent of a Q&A or implementation task the card's whole comment thread" becomes "of a Q&A, implementation or review task", in the implementation commit.
- `docs/user-manual.md` §5.5 (blocked cards) and the `kankan resolve` reference: the two ways of F§3, with the comment first.
- `kankan/VERSION` incremented in the implementation commit. Changing the package changes kankan's code identity: agents started before the upgrade refuse agent commands with `config_error` until `kankan stop` and `kankan start` ([functional §16.2](spec_functional.md#162-agent-commands)).

## 6. Changes to the initial specification

- **[§17](spec_technical.md#17-security) Security:** unchanged; F§1 relies on its rule that board membership decides who can instruct the agents.
- **[§18](spec_technical.md#18-tests) Tests:** the tests of [§8](#8-tests).

## 7. Changes to the questions specification

- **[§22.5](spec_technical.md#225-conversation-record-and-delivery), `task --json`:** "For implementation tasks `task` also reads the thread and fills `comments` and `handoff`" becomes: for implementation and review tasks `task` also reads the thread and fills `comments`; for implementation tasks also `handoff`.

## 8. Tests

- Unit (`agentcmds.task`): a review task has `comments` (members only, oldest first) and no `handoff`; an implementation task is unchanged.
- Unit (`messages`/`_block_transition`): the overrule line with and without a merge in progress.
- Integration on the fake board: F§7 tests 2–5, including the drag of a parked `block` card to another seat's `Implemented` list (not undone by convergence, claimed by a reviewer of the other type) and `reconcile` reporting it until then.
- Live agents run (pre-publishing check): F§7 test 6; listed in [technical §20](spec_technical.md#20-behaviour-not-yet-observed) until observed.
