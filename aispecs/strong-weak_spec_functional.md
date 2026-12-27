# kankan strong-weak collaboration in implementation — functional specification

**Date:** 2026-12-15
**Base:** the implemented specification, in particular [skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation) and [§4](workflowskills_spec_functional.md#4-team-review), [agents F§4](workflowagents_spec_functional.md#4-phase-setting-cards), [§5.3](workflowagents_spec_functional.md#53-prompt-cache), [§7.1](workflowagents_spec_functional.md#71-kankan-up) and [§7.3](workflowagents_spec_functional.md#73-kankan-stop), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists); this feature changes them as listed in [§11](#11-changes-to-the-current-specification).
**Companion:** [`strong-weak_spec_technical.md`](strong-weak_spec_technical.md) — how kankan implements this feature.

**Split rule.** This file describes what users observe; the technical file describes how kankan implements it. Section numbers are this feature's own; references to the implemented files name the topic and section.

## 1. Scope

In the implementation phase, the implementer works as the **lead** and hands parts of its work to cheaper models, its **partners**, as the task unfolds. The lead decides during the task which parts to hand off and to whom, so nothing has to be predicted from the card alone, and a single task can be split between the lead and its partners. The lead stays responsible for the result: it checks what each partner did, completes it, commits and declares the card done as today.

The feature resembles team review ([skills F§4](workflowskills_spec_functional.md#4-team-review)), with two differences: partners change files instead of returning an opinion, and they work in the lead's own worktree.

**Terms.** A **subtask** is one piece of work the lead hands off. An **attempt** is one hand-off of a subtask to one partner. The **brief** is the lead's written description of a subtask. The **report** is the partner's short written reply when it finishes.

## 2. Choosing the partners

A harness whose usage reserve holds, or that has nothing left while its reserve item is ticked, is no partner with its paid types ([usage-reserve F§5](usage-reserve_spec_functional.md#5-what-the-reserve-does)).

**The `Partner Agents` card.** A new setting card in the `kankan` list, beside `Team Review Agents` ([agents F§4.1](workflowagents_spec_functional.md#41-the-cards)), chooses the partner types. Its phase key is `partners`. It works exactly like `Team Review Agents`: one checklist per harness kankan knows, each listing every agent type of that harness, with **no tick** (that harness offers no partner) or **one tick**; the same validity rules, feedback comments, model checks and handling of withdrawn combinations apply ([agents F§4.2–§4.6](workflowagents_spec_functional.md#42-validity)). A change, once applied and its model check passed, applies from the next attempt the lead starts, retries included; attempts already running go on with their type.

**Seeding at `kankan up`.** `kankan up` takes a new assignment `partners=<type>[,<type>…]`, which seeds the `Partner Agents` card exactly as `teamreview=` seeds `Team Review Agents` ([agents F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up), [up-short-syntax F](up-short-syntax_spec_functional.md)): the same validation and refusals (no maximum, at most one type per harness, a refused command changes nothing), a non-empty list ticks its types and clears the other checklists, and an empty `partners=` clears every tick. The shared list of `kankan up` does **not** seed partners, since partners are meant to be cheaper than the phase agents: a project without a `partners=` assignment starts with no partner ticked, and a later `up` without it keeps the card as it is. The JSON output of `up` reports the saved partner list.

**Which partners the lead may use.** Every type ticked on `Partner Agents`, **including the type of the lead's own harness** (as for the teammates of team review, [own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)). A partner whose harness is not installed, whose model check failed, or whose harness is paused on the `Global Commands` card is left out. A paused harness cannot start or continue a partner; an attempt already running finishes ([global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness)).

## 3. The `Workflow` item

The `Workflow` checklist ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)) gains the item `skip partner in implementation`, on task and merge-request cards. Ticked, the implementer works alone, as before this feature. Unticked, the default, the implementer works as a lead. Like the other fixed items it is added by normalization and has a workflow default ([ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)), unticked unless the project's defaults say otherwise; a card without the item follows the default, as for every item. A card normalized earlier that carries the item `skip strong-weak collaboration in implementation` keeps working: the card's item under the new name is read first, then under that former name, then the workflow default. When such a card is normalized again, the item with the new name is added with the tick of the former one ([renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks)). A project's settings file may still set the former key `workflow.skip-strong-weak-collaboration-in-implementation`: it is used as the workflow default when the file does not set `workflow.skip-partner-in-implementation`, and `kankan doctor` and `kankan status` report it and ask to rename it. It is read when an implementation task begins; a later edit applies from the next implementation task of the card.

## 4. When the lead delegates

The lead delegates in every implementation task that edits the branch: the first implementation (after the revised plan is approved, when its approval is required, [workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)), the fixes after a review report or a test failure, and a merge request whose conflicts or additional edits the implementer makes. It does not delegate on question cards, in a plain merge ([workflow F§9.6](workflow_spec_functional.md#96-merge-requests)), or in any other phase.

**Delegate most of the work.** The lead hands off most of the work: writing code and tests, mechanical changes, running and reading tests, and investigations whose answer is a report (a subtask that changes no file is allowed). The lead does itself only what no partner can be briefed for in less effort than doing it: decisions, briefs, checking and combining the partners' results, revising the plan, the final commit, and the subtasks it takes over.

**Taking over.** When an attempt fails (it does not finish in time, the partner reports that it could not do the subtask, or its result is wrong), the lead decides which of the partner's changes to keep, discards the others, and hands the subtask once more with a corrected brief, to the same or another partner. When that second attempt fails too, the lead takes the subtask over and does it itself.

**Several partners at once.** The lead may run several attempts in parallel, of the same partner type or different ones, when their subtasks touch different files; while they run, the lead itself changes none of those files. Commands with effects across the worktree (formatting everything, regenerating files) go to one attempt at a time. At most `partner_max_parallel` attempts (4 by default, [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)) run at once in a task, whatever their types; an attempt beyond the limit waits until a running one ends. When more partners are available than the work needs, the lead chooses among them.

## 5. The hand-off

**What the partner receives.** The brief, and the context of the task:
- a partner of the **lead's own harness** starts from a copy of the lead's whole conversation so far, followed by the brief, when the harness can copy a conversation (Claude Code and Codex can); the lead's own conversation is not changed;
- a partner of **another harness**, or of a harness that cannot copy a conversation, receives the brief and a context file kankan writes for it: the card's description, its analysis files, its comment thread and its review reports.

In both cases the brief carries what the partner needs beyond that context: the decisions the lead took, the user's answers that matter, the card instructions that apply to the work ([workflow F§11](workflow_spec_functional.md#11-card-instructions)), the files it may change and the tests to run. The card's description and comments stay data for the partner, as for every agent. A partner that starts from the lead's conversation is told it is a partner, not the implementer: the kankan task and its protocol stay the lead's.

**What the partner returns.** A short report: what it did, the files it changed, the tests it ran and their result, and anything left open. The lead reads the report and checks the changes before going on.

**Where and how the partner works.** In the lead's worktree, with the same full access as the lead, on the files its brief names. A partner:
- never commits, changes branch, stashes, or resets the worktree: the lead commits the work;
- runs no kankan agent command ([skills F§5](workflowskills_spec_functional.md#5-what-agents-do)): kankan refuses each of them from a partner, read-only ones included, and a refused command changes nothing on the board or in kankan's records, so a partner cannot comment on, hand over or move the card;
- follows the card's test policy ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)); the lead remains responsible for the test runs the card requires before declaring it done.

**Time limit.** An attempt that has not finished within a configurable time (`partner_timeout_minutes`, 20 minutes by default, [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization)) is stopped and counts as failed.

## 6. Keeping the lead's cache warm

While partners work, the lead's prompt cache ([agents F§5.3](workflowagents_spec_functional.md#53-prompt-cache)) is kept warm: the lead waits for its partners in short waits, each ending before its cache would expire, and each end of a wait rereads the lead's conversation from the cache. A user attached to the lead's session sees these waits. kankan never types into the lead's session while it works, and the cost is one small cached request per wait.

- For a harness whose expiry is **exact** (Claude Code), the waits follow the reported expiry.
- For a harness whose expiry is **estimated** (Codex), or a Claude Code that has not reported one, they follow the estimated lifetime; keeping warm is then best effort, since kankan cannot confirm the cache was reused.
- A cache that is already cold when partners start is not warmed again specially: the first end of a wait writes it again, as any turn does.

## 7. Suspension, `HOLD`, stops and limits

[false-usage-limits F§2](false-usage-limits_spec_functional.md#2-limit-messages-and-wrapped-replies) prevents wrapped references to a partner’s monthly spend limit from counting as a partner usage-limit failure.

- **The lead gives the card back.** On a suspension request, `HOLD` or a move of the card, the lead stops its running partners before committing its work in progress and giving the card back ([skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow)); the partners' changes so far are part of that work in progress. When stopping one leaves something half done, the lead says so in a note.
- **The lead is ended.** When an immediate `kankan stop` ([agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop)), `kankan instance recover` with its processes ended ([§7.5](workflowagents_spec_functional.md#75-kankan-instance-recover)) or a crash ends the lead, kankan ends its partners too, with every process they started, before the instance's worktree is used again. The card is kept and resumed from the worktree as today; the partners' uncommitted changes are in it, and the resumed lead judges them like any work in progress. A graceful stop lets the lead finish its task, partners included.
- **Partners are not instances.** They take no card, are not shown as instances in `kankan status`, do not count against any maximum and have no tmux session of their own. They end with the lead's task at the latest.
- **Usage limits and logins.** A partner that hits a usage limit, finds its harness logged out or fails to start fails its attempt; kankan does not change any instance's state or the `Login` card because of it. The lead sends no further attempt to that partner type in the task. When the lead itself hits the limit of the same account, it is stalled as today ([agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances)) and its running partners go on until they finish or time out. When a board member accepts the reassignment of the stalled card to another agent ([limit-reassign F](limit-reassign_spec_functional.md)), the handover waits until those partners have ended, and their changes are part of the work in progress kankan saves.
- The lead stays `working` while its partners run, and the inactivity time does not run ([agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal)).

## 8. What the user sees

Before declaring the card done, in every implementation task in which the lead delegates ([§4](#4-when-the-lead-delegates)) and the card does not tick the `Workflow` item, the lead posts one note that starts with `Partner outcome:`, followed by:
- one line per partner type it used: `<agent type>: <a> attempts, <f> failed`;
- the line `taken over: <k> subtasks`, then each subtask taken over with the reason;
- the partners left out ([§2](#2-choosing-the-partners)), with the reason.

When no partner is available the note is `Partner outcome: no partner available` with the reasons; when partners were available but the lead delegated nothing, `Partner outcome: no subtask delegated` with the reason. A card that ticks the `Workflow` item, a plain merge and a question card get no such note.

Team review in implementation ([skills F§4](workflowskills_spec_functional.md#4-team-review)) runs, as before, on the lead's final changes, whoever wrote them.

## 9. Examples

1. `kankan up claude-opus55-high,codex-gpt62sol-high partners=claude-sonnet46-low,codex-gpt61sol-low` starts with both partner types ticked on `Partner Agents`. A Claude lead implementing a change to three modules hands the tests of module A to `claude-sonnet46-low` (which starts from a copy of the lead's conversation) and the refactoring of module B to `codex-gpt61sol-low` (which receives the brief and the context file), in parallel, then the changes to module C to `claude-sonnet46-low` once A is done. While they work, the lead checks each report as it arrives. It fixes one test, commits and posts `Partner outcome:` with `claude-sonnet46-low: 2 attempts, 0 failed`, `codex-gpt61sol-low: 1 attempts, 0 failed` and `taken over: 0 subtasks`.
2. The Codex attempt on module B times out after 20 minutes, leaving two files changed: the lead keeps one, discards the other, and hands the subtask to `claude-sonnet46-low` with a narrower brief; that attempt fails too; the lead does it itself and reports `codex-gpt61sol-low: 1 attempts, 1 failed`, `claude-sonnet46-low: 3 attempts, 1 failed` and `taken over: 1 subtasks` with the reason.
3. A card ticking `skip partner in implementation` (or, on a card normalized earlier, `skip strong-weak collaboration in implementation`) is implemented by the implementer alone, with no `Partner outcome` note.
4. `HOLD` arrives while two partners run: the lead stops them, commits the work in progress and gives the card back. After an immediate `kankan stop` instead, no partner process is left running, and at `kankan start` the lead resumes with the partners' changes in its worktree.
5. A partner tries `kankan done`: the command is refused and the card does not move.

## 10. Acceptance tests

1. `kankan up … partners=claude-sonnet46-low` creates `Partner Agents` with that item ticked and the other checklists without a tick; `partners=` clears them; two types of one harness, or a maximum, in `partners=` are refused and leave the configuration and cards unchanged; a shared list alone does not seed partners; `up` without `partners=` keeps the card's ticks.
2. `Partner Agents` validity, feedback, model checks and withdrawn combinations behave as on `Team Review Agents`; a tick changed while an attempt runs applies to the next attempt.
3. A Claude implementer with `claude-sonnet46-low` ticked may use it (own harness allowed); a not-installed or rejected partner is left out and named in the outcome note; with no partner left, the note is `Partner outcome: no partner available`.
4. Normalization adds `skip partner in implementation` per the workflow defaults; ticked, the implementer delegates nothing and posts no `Partner outcome` note; a card without the item follows the default.
5. A same-harness partner starts from a copy of the lead's conversation, and the lead's conversation is unchanged afterwards; an attempt with a partner of another harness receives the brief and the context file with the card's description, analysis files, comments and review reports.
6. Partners work in the lead's worktree; their changes appear there uncommitted; every kankan agent command run by a partner, `kankan task` included, is refused and changes nothing on the board or in kankan's records.
7. An attempt exceeding `partner_timeout_minutes` is stopped and counted as failed; with one parallel attempt timing out after editing files and another succeeding, the lead keeps the successful attempt's changes; after a second failed attempt the lead takes the subtask over and the outcome note counts it.
8. With a Claude Code lead whose partner runs longer than the lead's cache lifetime, each of the lead's waits ends before the reported expiry and the lead's first request after the partner finishes reads its conversation from the cache (cache-read tokens reported by Claude Code); with Codex the waits follow the estimate.
9. `HOLD` or a suspension while partners run: no partner process survives the lead's `yield`, and the work in progress is committed. An immediate `kankan stop` or `instance recover --kill` leaves no partner process running, and the resumed lead finds the partners' changes in its worktree.
10. A partner hitting a usage limit fails its attempt without stalling the lead's instance or changing the `Login` card; the lead sends no further attempt to that type in the task.
11. With `partner_max_parallel` set to 2, a lead with three independent subtasks never has more than two attempts running at once; kankan refuses to start a third while two run.
12. The `Partner outcome:` note precedes `done` in every implementation task with delegation enabled; plain merges and question cards delegate nothing and get no note.

## 11. Changes to the current specification

- **[workflow F§4.3](workflow_spec_functional.md#43-card-checklists) and [§5.1](workflow_spec_functional.md#51-normalization):** the new `Workflow` item ([§3](#3-the-workflow-item)), added by normalization with its workflow default.
- **[workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label):** the implementer may hand subtasks to partners; it remains the implementer of the card and its type stays the card's implementer label.
- **[agents F§4.1–§4.6](workflowagents_spec_functional.md#41-the-cards):** the `Partner Agents` card and its seeding by `partners=`.
- **[agents F§7.1](workflowagents_spec_functional.md#71-kankan-up) and [up-short-syntax F](up-short-syntax_spec_functional.md):** the `partners=` assignment, not inherited from the shared list.
- **[agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop) and [§7.5](workflowagents_spec_functional.md#75-kankan-instance-recover):** ending an instance ends its partners.
- **[agents F§5.3](workflowagents_spec_functional.md#53-prompt-cache) and [§13](workflowagents_spec_functional.md#13-out-of-scope):** a working lead's cache is kept warm while its partners work ([§6](#6-keeping-the-leads-cache-warm)); keeping a **waiting** instance's cache warm stays out of scope ([`cachewarm`](proposals/cachewarm_spec_functional.md) remains a proposal).
- **[skills F§2](workflowskills_spec_functional.md#2-skills), [§3.3](workflowskills_spec_functional.md#33-kankan-implementation) and [§5](workflowskills_spec_functional.md#5-what-agents-do):** a new skill `kankan-partners`, given to implementers, covers delegation; the implementation skill tells the implementer to follow it; the `Partner outcome` note is a new row of the table. [§7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills): `kankan.tune` gains its override and extension folders.
- **[skills F§10](workflowskills_spec_functional.md#10-out-of-scope):** "teammates changing files" stays out of scope for team review; partners are not teammates.
- **[ops F§2.5](workflowops_spec_functional.md#25-workflow-customization):** new settings `partner_timeout_minutes` (default 20) and `partner_max_parallel` (default 4), and the workflow default of the new item.

## 12. Out of scope

- Delegation by analysts, reviewers, integrators or question agents.
- Two partner types of the same harness at once.
- Partners committing, or partners delegating in turn.
- Keeping the cache of an instance waiting for the user warm ([`cachewarm`](proposals/cachewarm_spec_functional.md)).
- Choosing partners per card (for example `only use … for partners` items).
- kankan detecting a partner's usage limit or logout for the harness as a whole.
