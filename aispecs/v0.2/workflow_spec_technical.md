# Phase workflow (not implemented) — technical specification draft: board, phases and cards

**Draft.** This file is not yet the technical specification of [`workflow_spec_functional.md`](workflow_spec_functional.md). It holds technical material, including passages moved out of that file when the set was limited to what the user observes ([functional §6.3](workflow_spec_functional.md#63-specification-files)): agent commands, the task an agent reads, statuses, exact command syntax and kankan's internal mechanics. They are material for writing the technical specification, which will reorganise them. Headings link the material to the corresponding functional requirements. The other drafts of the set are [`workflowagents_spec_technical.md`](workflowagents_spec_technical.md), [`workflowskills_spec_technical.md`](workflowskills_spec_technical.md) and [`workflowops_spec_technical.md`](workflowops_spec_technical.md).

## From functional §2

- Trello is reached through its REST API with an API key and token of a Trello account dedicated to kankan. Trello offers no conditional updates.


## From functional §4.1

There are no per-agent lists: a card moves only between phase lists, and agents work on cards where they are. kankan finds or creates the lists at setup ([ops §2](workflowops_spec_functional.md#2-setup)). It recognizes lists and labels **only by ID**, except the `integration:` labels, recognized by their name ([§4.2](workflow_spec_functional.md#42-labels)): the user may rename and reorder the workflow lists and create lists and labels of their own, which kankan ignores. An archived or deleted workflow list stops the agents with `config_error`, except the `kankan` list ([§4.4](workflow_spec_functional.md#44-the-kankan-list)); `kankan doctor` unarchives or recreates them.


## From functional §4.2

| `Error` | kankan | Intervention needed: a failed protocol step, a failed agent command, an agent stopped without a signal, an invalid setting card, invalid agent headings, a version mismatch, and the other causes listed with them. |

kankan adds and removes labels **one at a time** and never rewrites a card's label list, so it never removes a `HOLD` the user just set. kankan records the cause of every label it sets on a card: an answer of the user removes only the label kankan's question or failure set on that card.


## From functional §4.6

A queued card has no prefix. The prefix displays kankan's record of the holder, which is the source of truth for ownership. kankan removes the prefix when the instance releases the card. The dispatcher, recovery and [`kankan reconcile --fix`](workflowops_spec_functional.md#51-kankan-reconcile) also remove a stale prefix from a card with no live holder.


## Card-specific workflow (functional §4.3, §5.1 and §6.2)

Read option names and tick states from the card's `Workflow` checklist. Normalization uses the effective phase settings to generate agent selector names and adds missing items without rewriting existing ticks, ticking a new fixed-name item when its `workflow.<item with spaces as ->` key in `kankan.tune/config.properties` (read from the main checkout's working tree at that poll) is `yes` ([ops §2.5](workflowops_spec_functional.md#25-workflow-customization)). An item absent from the card's checklist takes the value of the same key, read when the option is evaluated; an absent key, an absent file or an invalid value is `no`. Evaluate route and claim options against the same card state used for eligibility. Agent selectors filter the phase's eligible types before normal dispatch preferences, including the review harness preference. The implementation label remains a separate eligibility filter.

Record the current analysis step and the artifact, if any, awaiting approval alongside card progress. On attach, check the corresponding item in `User Commands` before entering `waitinguser`. If it is already ticked, continue directly. Deliver comments and the matching tick through the existing waiting-user path. Repeated handover of the current file replaces its attachment. On resume, pick up the recorded step and retain completed approvals. Evaluate an artifact's workflow options when its step starts and keep those options while handling revisions or waiting for approval.

The revised-plan approval of implementation ([functional §6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)) uses the same mechanism: card progress records whether the card's first implementation has handed its checked plan over and whether `Revised plan accepted` was given. On `kankan done --plan <path>` in implementation, kankan replaces the plan's attachment, re-reads the affected files and, unless `automatically approve implementation plan in implementation` applies, adds the unticked `Revised plan accepted` item, comments and enters `waitinguser`. A card whose progress records the plan as handed over (a return from `Review`, `Integration` or `Blocked`) skips the step; implementation `done` is refused with `needs_action` while the step is pending on a card with a plan.

## From functional §6.1

`kankan question` classifies the card as a question. For a work task, the analyst proceeds through the selected artifact steps ([skills §3.2](workflowskills_spec_functional.md#32-kankan-analysis)).

## From functional §6.2

The analysis forms of `kankan done` accept the files for the current permitted step. A bare analysis `done` completes a task with no requested files. Reject an out-of-order submission or a request to finish with a required artifact or approval missing with `needs_action` and preserve progress. The final permitted submission or approval completes analysis, subject to the existing dependency check ([functional §9.3](workflow_spec_functional.md#93-dependencies)). See the [skill command table](workflowskills_spec_technical.md#5-agent-commands) for the accepted forms.

## From functional §6.5

commits, runs the tests allowed by the card ([functional §4.3](workflow_spec_functional.md#43-card-checklists)) and runs `kankan done`: the card goes to the bottom of `Review`, or of `Integration` when `skip review phase` is ticked.

**Final implementation comment.** Before running `kankan done`, the implementer posts a final comment on the card with `kankan note`. The comment lists


## From functional §6.6

- **No problems:** `kankan done`; the card goes to the bottom of `Integration`.
- **Problems:** the reviewer writes a report and runs `kankan changes --file <report>`. kankan attaches it


## From functional §6.7

1. **synchronizes** the card branch with the current integration branch (`kankan sync`); conflicts are resolved on the card branch and committed. The integrator may resolve merge conflicts itself; one it cannot resolve safely makes it run `kankan block` ([§9.4](workflow_spec_functional.md#94-unresolvable-conflicts)), which moves the card to `Blocked`;
2. runs any permitted tests and calls `kankan verify --tested <hash>` when required ([functional §9.1](workflow_spec_functional.md#91-steps-and-guarantees));
3. merges with `kankan integrate --tested <hash>`, repeating from step 1 when the integration branch moved meanwhile;
4. closes with `kankan done`: the card goes to the **top** of `Done`.

The integrator never edits code to make failing tests pass. **A test failure** (a failed `kankan verify`, or a failure the integrator reports with `kankan tests-failed --file <summary>`) sends


## From functional §7

**Conversation.** An implementer takes the question card where it is and answers through comments: its answer is posted with `kankan answer` ([skills §5](workflowskills_spec_technical.md)) and the instance

The question agent works at a detached HEAD at the tip of the card's integration branch

the agent hands the card over with `kankan handoff --file <summary>`: a self-contained summary

takes it up again from the comment thread, which `kankan task` returns whole.


## From functional §9.1

1. **`kankan sync`** merges the current integration branch into the card branch. Conflicts are resolved on the card branch and committed; they stay saved for later attempts.
2. **Tests** as permitted by the effective policy. The integrator notes the tip hash even when all tests are skipped.
3. **`kankan verify --tested <hash>`** (required when the project has a `test_command` and the effective policy requires verification): runs the test command in the worktree at that hash, with a configurable timeout, and records the outcome. When verification is waived, the command returns success with a skipped result and does not launch the test command. It is separate from `integrate` because it may last longer than the agents' shell-command timeout. A failure is a test failure ([§6.7](workflow_spec_functional.md#67-integration)).
4. **`kankan integrate --tested <hash>`**, under the project lock: rechecks `HOLD` (→ `on_hold`) and the `integration:` label against the recorded target ([§9.8.1](workflow_spec_functional.md#981-the-label)); returns the recorded merge if the card is already integrated; checks that the branch tip is exactly `<hash>`, that the worktree is clean and that a successful verification exists for `<hash>` when one is required (→ `needs_action`); when the integration branch is not an ancestor of `<hash>` → `main_moved`; otherwise creates the merge commit (first parent the integration branch, second parent `<hash>`, the tree of `<hash>`, a message with the card's title and URL and the trailers `Kankan-Card: <shortLink>` and `Kankan-Tested` set to the verified or agent-tested hash, or the applicable value for omitted tests from [functional §9.1](workflow_spec_functional.md#91-steps-and-guarantees)) and moves the integration branch to it in one atomic step (`main_moved` when it moved meanwhile). When `push_main` is set, the merge is pushed to `origin`; a failed push does not undo the integration and is reported by `reconcile`.
5. On `main_moved` the integrator repeats from step 1; beyond a configurable number of attempts the card gets `Error`.
6. **`kankan done`** moves the card to the top of `Done`.

**Documentation-only changes.** When every file changed by the card branch against the integration branch matches the project's `doc_globs` (default `*.md`, `*.txt`, `*.doc`, `*.docx`, `*.pdf`, `docs/**`, `aispecs/**`, `aiplans/**`, `aiknowledge/**`), `verify` is not required and `integrate` accepts the hash without it; the merge's `Kankan-Tested` trailer says `docs-only`.

**Verification policy.** Classify the synchronized diff against the target integration branch, with documentation-only taking precedence over either test skip and `skip all tests` taking precedence over the full-suite skip. Re-evaluate the card's workflow from fresh board state in `verify` and before `integrate`. If the effective policy changed since the integrator read it, return `needs_action` and ask the integrator to refresh the task and repeat the applicable test steps. For a full policy and a configured command, require a successful verification for the exact submitted tip. On all paths preserve the same ownership, tip, synchronization and clean-worktree checks.

- If the integration branch has advanced, the card is integrated and vice versa: a repeated `integrate` creates no second merge.


## From functional §9.3

since it has the card's context set up; when it runs `kankan done --technical … --plan …` while a dependency is unsatisfied, kankan attaches the files


## From functional §9.4

When the integrator (or an implementer merging a merge request) cannot resolve a conflict safely, it runs `kankan block "<reason>"`. With a merge in progress kankan:
1. notes the commit being merged and copies the files the agent was working on;
2. aborts the merge in the instance's worktree, which becomes free again;
3. creates the worktree `~/coding/.kankan/<project>/blocked-<shortLink>` on the card branch, redoes the same merge with the same commit, puts back the copied files and marks as resolved those the agent had resolved: the state is the one where the agent stopped;
4. moves the card to `Blocked` and comments the reason, the conflicting files and `To resolve: kankan resolve <shortLink>`.

Without a merge in progress, `block` needs a clean worktree and moves the card to `Blocked`. The card's committed work and the card's integration branch are never touched; the card keeps its integration branch, so whatever happens after the block (`resolve --done`, a move by the user) returns it to that branch's flow.

**`kankan resolve <shortLink>`** prints the files still in conflict, the steps (edit, `git add`, `git commit`) and how to finish, then opens a tmux session `<hidden><project>-resolve-<shortLink>` ([agents, tmux session names](workflowagents_spec_technical.md#tmux-session-names-functional-51-and-55)) in the blocked worktree. **`kankan resolve <shortLink> --done`** checks that the merge is complete and the worktree clean (otherwise it repeats the instructions), removes the blocked worktree and moves the card to the bottom of `Integration`.


## From functional §9.6

`kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` asks the agents to merge a snapshot of a branch into an integration branch. It creates a card labelled with no type at the bottom of `Normalization` when the board uses it (on leaving it, the card goes to the top, or with `--bottom` the bottom, of `Implementation`), otherwise directly there; it needs no analysis. The source is resolved to a commit at request time (the local branch, or with `--remote` or when only the remote has it, a fetch into `refs/remotes/origin/<source>` that never touches user branches), and the card's description names that commit. A source commit already in the target branch is refused ("nothing to merge").

| Form | Card title | Label | Source |
|---|---|---|---|
| `merge-request [<source>]` | `Merge branch <source> into <default integration branch>` | none: the card integrates into the default integration branch | default: the user branch; an `integration:` branch is accepted as a source, so its work can be brought into the default integration branch |
| `merge-request [<source>] --into <branch>` | `Merge branch <source> into <branch>` | `integration:<branch>`, created on the board when missing ([§4.2](workflow_spec_functional.md#42-labels)): the card integrates into `<branch>` | default: the default integration branch, accepted as a source with `--into` although it is reserved otherwise |

The source must be a plain branch name that is not a card branch `??kankan-<shortLink>`, not the target itself and, without `--into`, not the default integration branch. With `--into`, `<branch>` must be a valid, non-reserved `integration:` branch name ([§9.8.1](workflow_spec_functional.md#981-the-label)) and either a branch kankan created or a missing one, which kankan creates from the default integration branch ([§9.8.2](workflow_spec_functional.md#982-creation-and-ownership)); an existing branch kankan did not create is refused, naming the problem and the way to bring it in (`kankan merge-request <their-branch> --into <new-branch>`). With `--into`, kankan refuses an `integration:` branch as the source because its target is always the default integration branch. If the merge request is accepted and its target needs reopening, kankan reopens it before creating the card branch ([§9.8.6](workflow_spec_functional.md#986-reuse-after-the-merge)). `--remote` and `--bottom` keep their meaning in both forms.

so that `done` succeeds. The usual commit and test rules apply.

For a plain merge, the implementer skips `kankan-teamreview` and finishes with `kankan done --skip-review`. kankan sends it directly to the bottom of `Integration`, ticking `skip review phase` when the card has the item. If the implementer resolves conflicts or makes additional edits, it runs team review when enabled and finishes with `kankan done`.


## From functional §9.7

A `pre-push` hook installed by kankan refuses pushing `refs/agent-*` and pushing to the default integration branch or to an `integration:` branch kankan created except from `integrate`;


## From functional §9.8.2

or when `kankan merge-request --into <branch>` names it, and records that it created it, in the project's state, never on the board. If a branch with that name exists and kankan did not create it, the card gets `Error` ([§9.8.1](workflow_spec_functional.md#981-the-label)) and `merge-request --into` refuses it:

A user who started the work on a branch of their own brings it in with `kankan merge-request <their-branch> --into <new-branch>`, which creates `<new-branch>` and the merge card.

An `integration:` branch has the same protections as the default integration branch: only `integrate` (and the reopen merge of [§9.8.6](workflow_spec_functional.md#986-reuse-after-the-merge)) moves it, nobody checks it out, the `pre-push` hook refuses pushing it outside `integrate`, and `push_main` applies to it.


## From functional §9.8.3

In every phase (analysis, implementation, review, integration) the card branch of a labelled card is created from `<branch>`, and `sync`, `verify`, `integrate`, `main_moved`, the documentation-only check ([§9.1](workflow_spec_functional.md#91-steps-and-guarantees)) and the "no commit beyond the integration branch" check of `done` and of the integrator use `<branch>`. The task's `integration_branch` field names it ([skills §6](workflowskills_spec_technical.md)), so the agents' protocol does not change. A question card with the label is answered on a checkout of `<branch>` ([§7](workflow_spec_functional.md#7-question-cards)). The overlap rule compares only cards with the same integration branch ([§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards)). `integrate` gives the merge the usual message and trailers; the first-parent line of `<branch>` holds one merge per card ([§9.1](workflow_spec_functional.md#91-steps-and-guarantees)).


## From functional §9.8.4

For a card with the label, `kankan task --json` gives an `integration_context` field ([skills §6](workflowskills_spec_technical.md)) with:


## From functional §9.8.5

- `Update from <default integration branch>`: creates exactly the card `kankan merge-request --into <branch>` would create;
- `Merge into <default integration branch>`: creates exactly the card `kankan merge-request <branch>` would create.


## From functional §9.8.6

kankan merges the default integration branch into `<branch>` with a `--no-ff` merge "Reopen `<branch>`", which cannot conflict,


## From functional §10

- **Clean worktree:** no modified tracked files and no untracked files not ignored by `.gitignore`. `done`, `yield` and `block` require it (except an in-progress merge for `block`) and answer `needs_action` listing the files otherwise.
- **Leaving a task:** `done`, `yield` and `block` leave the worktree at a detached HEAD, so the branch is free for the next phase's instance.
- **Resuming with a dirty worktree** (the previous agent died): `kankan task` lists the files and the agent evaluates them.


## From functional §11.2

**Agent heading line.** A line made of, in order: up to three spaces; one to six `#`; optional spaces or tabs; the word `agent`; a colon, spaces or tabs, or both; the target; optional closing hashes. Case never matters anywhere in the line, and extra spaces and tabs between words are ignored. So `## agent: review`, `##agent:review`, `##agent: review`, `## AGENT: Review`, `## agent review` and `##agent review` are the same heading. A line without a space after its hashes (`##agent: review`) is not a heading for Trello, which shows it as plain text, but it is an agent heading for kankan. The word `agent` must be followed by a colon, a space or a tab, or end the line: `## Agents` and `## Agentic tools` are ordinary text, but `## Agent notes` is an agent heading with the invalid target `notes`, and `## agent` alone is an agent heading with no target ([functional §11.4](workflow_spec_functional.md#114-errors)). The same rule finds the heading candidates of §11.3.

**Phase and harness targets.** The phase and the harness are separated by a hyphen, by spaces or tabs, or by a hyphen with any number of spaces or tabs on either side: `impl claude`, `impl  claude`, `impl-claude`, `impl - claude` and `impl -claude` are the same target. A target is read as phase and harness when its first word is a phase name (`implementation` included) and as a type target when it is a harness name; phase and harness names never collide.

**Type targets.** kankan splits the compact model name of a type target (`gptsol`, `gpt61`, `opus55`) with the names the adapter uses for the harness's models: the family is the longest family name the text starts with, then come the version digits if any, then the variant if any, which must be a variant the adapter knows for that family. The target matches a type when harness and family are equal and each part it gives (version, variant, effort) is equal; a part it leaves out matches any value, including a model with no variant. A target that does not split this way, or matches no type the adapter offers for the harness, is invalid.


## From functional §11.3

`kankan task --json` returns `desc`, the specification only; `card_instructions`, the sections that reach the instance, each with its heading line, separated by a blank line, or `null`; and `card_instructions_error`, `null` or the problems when the headings are invalid. The description is read at every `task` call. When a description edited during the task has invalid headings, `task` does not fail: it returns as `desc` the text before the first heading candidate, `card_instructions: null` and the problem; the agent goes on and notes the problem with `kankan note`.


## From functional §11.6

never over the kankan protocol (the commands and their order, the statuses, the rules on what never to do), and never change the specification. Among the sections an agent gets, the more specific prevails: *P* *H*, then type targets (the one naming more of version, variant and effort first, the later in the description at a tie), then *H*, then *P*, then `all`. When following them would break the protocol, the agent follows the protocol and records the conflict with `kankan note`;


## From functional §12

| An instance holds the card | kankan queues for the agent the request to commit its work in progress and `yield`, never interrupting it;

| `integrate` | Rechecks the labels under the project lock; with `HOLD` answers `on_hold` and does not integrate. |


## From functional §13.1

Trello has no conditional updates: when the user moves


## From functional §14.2

and carries a marker so that a retried write never duplicates it. Among them: the claim of a card by an instance ("kankan: impl-claude-1 started implementing this card on branch `26kankan-Ab12Cd34`, with claude `opus 5.5`/`medium`"), notes of agents (`kankan note`),


## From functional §14.3

comments with kankan's marker are never delivered,


## From functional §15

3. A task card: the analyst commits the functional specification on `YYkankan-<shortLink>`, `done --spec` attaches it and adds

Its final comment contains one Markdown bullet for each of the two repository-relative paths. `done` sends the card to the bottom of `Review`,

the reviewer changes nothing on the branch; `changes` attaches `review_1.md` and sends

9. Integration: `sync`, `verify`, `integrate`, `done` put the card at the top of `Done`; a failed `verify` sends the card

10. A documentation-only card integrates without `verify`; its merge has `Kankan-Tested: docs-only`; a card touching one code file needs `verify` under the default policy when a test command is configured.

12. Two integrators integrate together: both cards enter the integration branch, one after `main_moved`; one merge per card

13. `block` with a merge in progress: `blocked-…` worktree with the same state, instance free, integration branch untouched; `resolve --done` moves the card

15. `HOLD` in each phase: not taken; when held, WIP commit and `yield`, the card stays in its list; `integrate` answers `on_hold`;

24. In each phase, a queued card has no prefix. Its title shows `👷 ` while a holder is working, `😴 ` while stalled, and `🟢 ` or `⚪ ` while waiting for the user, according to cache expiry. The expiry note ends every comment that makes an instance wait. Releasing the card removes the prefix. The dispatcher, recovery and `reconcile --fix` each remove a stale prefix when the card has no live holder. Manually removing the prefix leaves the holder's record intact and causes no error;

A plain merge does not invoke `kankan-teamreview`; `done --skip-review` sends it straight to `Integration`,

and records it; the card branch is created from `26-cmsfix`; `sync`, `verify`, `integrate` use `26-cmsfix`; the merge lands on `26-cmsfix` and the default integration branch does not move; `task` says `integration_branch: 26-cmsfix`.

a new card of the branch gets `integration_context` with the base,

32. `kankan merge-request my-work --into 26-cms` creates `26-cms` and the card `Merge branch my-work into 26-cms` labelled `integration:26-cms`; `merge-request --into 26-cms` uses the default integration branch as the source; `merge-request --into my-work` refuses a branch kankan did not create; `merge-request 26-cms --into 26-other` refuses to chain two `integration:` branches;


## From functional §17

| Agent commands for the new steps: `done --spec`, `done --technical --plan`, `question`, `changes`, `tests-failed` | default |

| A control card per `integration:` branch offers its merges in both directions through checklist items; reuse after the merge reopens the branch with a `--no-ff` merge; kankan deletes no `integration:` branch | card `CjCUkNA2` |

| Agents get the context of an `integration:` branch (base, cards integrated, files changed, no diff) in `kankan task`, computed from the branch alone | card `CjCUkNA2` |
