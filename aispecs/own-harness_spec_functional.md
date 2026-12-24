# Team review by the caller's own harness — functional specification (not implemented)

Every harness ticked on `Team Review Agents` is asked for a review, including the harness and the model of the agent that asks. In this file the **caller** is the analyst or implementer that asks for the team review.

Changes [skills F§2](workflowskills_spec_functional.md#2-skills), [skills F§4](workflowskills_spec_functional.md#4-team-review), [skills F§9](workflowskills_spec_functional.md#9-acceptance-tests) test 6, [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests) test 9, and [devin-harness F§6, F§11 and F§12](devin-harness_spec_functional.md#6-the-same-model-in-another-harness) test 8. The technical side is in the [technical specification](own-harness_spec_technical.md).

## 1. Problem

Two rules leave out teammates the user has ticked:

- the caller never asks its own harness. The teammate is skipped with the note "`<harness>`: own harness";
- the caller never asks a teammate that runs its own model in another harness. The teammate is skipped with the note "`<type>`: same model as the caller".

With only the caller's harness ticked, the whole team review is skipped, so a user with a single harness never gets one.

## 2. Who is asked

- Every harness with a type in force on `Team Review Agents` is a teammate, whichever harness the caller runs on, with the model and effort of that type. Which type is in force, also while a choice is incomplete or invalid, follows the existing rules ([setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)).
- The caller's model does not matter. A teammate is asked when it runs the caller's model in the same harness or in another one, and also when its type is identical to the caller's.
- The user decides through the card: a harness that is not enabled there is not asked. The card applies to every caller, so disabling `claude` removes the Claude teammate for Claude, Codex and Devin callers alike.
- The other reasons to skip a teammate, and their notes, stay as they are: for example a harness that is not installed, logged out or at its usage limit, a rejected model, or a type that is no longer free. When no teammate is left, the team review is skipped and the agent says so in a comment, as before.

A teammate of the caller's harness works like any other teammate. It receives the rules of the round and the caller's review request, works in the disposable copy, and does not see the caller's conversation.

## 3. What the user sees

- The `Team review outcome:` comment has one line for each teammate asked, the caller's own harness included, for example `claude-opus55-high: 3 objections, 1 not valid` in the comment of a `claude-opus55-high` analyst.
- The notes "own harness" and "same model as the caller" no longer appear.
- The description of the `Team Review Agents` card says that a ticked harness is also asked by its own agents. On an existing board the description is updated when kankan next repairs the setting cards, as for any other change of these descriptions.

## 4. Existing boards

The change applies from the first team review after kankan is updated, with the choices already on the card. kankan changes no tick and posts no comment about it. These setups get teammates they did not have before, without any action of the user:

- a card with several harnesses enabled: each caller also asks its own harness, and any harness that was left out because it runs the caller's model;
- a shared list given to `kankan up`, which also fills `Team Review Agents`: with a single type, such as `kankan up claude-opus55-medium`, analysts and implementers now get a team review from that same type.

The additional reviews use the allowance of the harness's account, which for the caller's own harness is the one the caller works with. To avoid them, disable the harness on `Team Review Agents`, or tick `skip teamreview in analysis` or `skip teamreview in implementation` on a card.

## 5. What does not change

- When team review runs, its single round per document, its time limit and how the findings are judged. Reviewers still do not use it.
- The review phase still prefers a reviewer whose model has another maker than the implementer's, then one of another harness ([devin-harness F§6](devin-harness_spec_functional.md#6-the-same-model-in-another-harness)).
- Partners and the Inspector choose their agents as before.

## 6. Acceptance tests

Unless a test says otherwise, the ticked types are installed, logged in and accepted by their model check.

1. `Team Review Agents` has `claude-opus55-high` and `codex-gpt61sol-high`. A Claude caller and a Codex caller each ask both teammates, with the ticked models and efforts.
2. Only `claude-opus55-high` is ticked and the caller is a `claude-opus55-high` analyst. It asks that teammate, and its comment has the line of `claude-opus55-high`.
3. `devin-fopus55swe21medium-medium`, whose lead is Opus 5.5, and `codex-gpt62sol-medium` are ticked. A `claude-opus55-medium` analyst asks both.
4. `codex` is enabled and `claude` is not. A Claude analyst and a Codex implementer each ask Codex only.
5. Only the caller's harness is ticked, and its type is rejected by the model check. The team review is skipped, and the comment gives the rejection as the reason. The same holds when the harness is logged out, at its usage limit or not installed, or when its type is no longer free, each with its own note.
6. `claude-sonnet46-medium` is ticked and the caller is a `claude-opus55-high` implementer. The teammate runs with Sonnet 4.6 at medium effort, not with the caller's model and effort.
7. A board used before the update has `claude-opus55-high`, `codex-gpt61sol-high` and `devin-opus55fast-high` ticked. In the first team review after the update, a `claude-opus55-high` caller asks all three, where it asked only Codex before. The ticks are unchanged and no comment announces the change.
8. After `kankan doctor` repairs the setting cards of that board, the description of `Team Review Agents` says that a ticked harness is also asked by its own agents.
9. No teammate is skipped with the note "own harness" or "same model as the caller" in any of these tests.

## 7. Out of scope

- Choosing different teammates for different callers.
- More than one teammate per harness.
- A warning when a teammate has the caller's type or model.

## 8. Decisions

| Decision | Source |
|---|---|
| Every ticked harness is a teammate, the caller's own included, with its ticked model and effort | the card `xzFq18Eg` |
| The same-model rule is dropped, also for an identical type | the card `xzFq18Eg` |
| An unticked harness is not asked, and the other reasons to skip a teammate are unchanged | the card `xzFq18Eg` |
| The change applies at once to the choices already on the card, without a comment or a migration | proposed here: the ticks are the user's choice |
| The description of `Team Review Agents` says that the caller's own harness is asked too | proposed here, as `Partner Agents` already says it for partners |
