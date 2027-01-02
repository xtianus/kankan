# Hold before implementation — functional specification (not implemented)

Adds the `hold before implementation` option to the `Workflow` checklist so that a card is placed on `HOLD` when analysis finishes or is skipped and kankan moves the card to `Implementation`.

Changes [workflow F§4.2](workflow_spec_functional.md#42-labels), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§5](workflow_spec_functional.md#5-phases), [workflow F§5.1](workflow_spec_functional.md#51-normalization), [workflow F§6.2](workflow_spec_functional.md#62-acceptance), [workflow F§7](workflow_spec_functional.md#7-question-cards), [workflow F§9.3](workflow_spec_functional.md#93-dependencies), [workflow F§9.6](workflow_spec_functional.md#96-merge-requests), [workflow F§12](workflow_spec_functional.md#12-hold), [dependency-waits F§2](dependency-waits_spec_functional.md#2-when-the-card-waits-and-what-the-board-shows), [operations F§2.1](workflowops_spec_functional.md#21-kankan-init) and [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization).

## 1. Purpose

Users sometimes want to analyse a batch of cards interactively (refining specifications and approving artifacts) before any of those cards enters implementation, review and integration, and then release the batch together once analysis is finished. Putting each card on `HOLD` automatically as it enters `Implementation` prevents implementers from picking it up immediately and ensures the waiting card takes no agent slot.

The batch can contain cards that depend on each other. Every card of the batch is on `HOLD` in `Implementation` once its own analysis is finished, so the user can remove `HOLD` from all of them at the same moment. kankan then respects the dependencies by itself.

## 2. The `Workflow` option

Normalization adds the fixed-name item `hold before implementation` (placed right after `skip analysis phase`) to the `Workflow` checklist of every card entering `Normalization` ([workflow F§5.1](workflow_spec_functional.md#51-normalization)), including `question` cards. The option takes effect on task cards and merge-request cards when kankan moves them into `Implementation` after analysis finishes or is skipped ([§3](#3-when-kankan-adds-hold)).

- **Default:** unticked. The project's workflow defaults can set it to ticked on new cards ([operations F§2.5](workflowops_spec_functional.md#25-workflow-customization)), and `kankan init` asks for its default under `Workflow customization` alongside the other workflow options ([operations F§2.1](workflowops_spec_functional.md#21-kankan-init)).
- **Missing item or checklist:** follows the usual rule of [workflow F§4.3](workflow_spec_functional.md#43-card-checklists). On a card without the item or without a `Workflow` checklist (for example a card normalized before this option existed, a card created directly in `Analysis`, or a card on a board with normalization disabled), kankan reads the current workflow default for `hold before implementation`. The user can add `hold before implementation` to `Workflow` by hand on such a card at any time before kankan moves the card to `Implementation`.
- **Re-normalization:** moving a card back to `Normalization` keeps an existing `hold before implementation` tick and adds the item with the current workflow default only when missing ([workflow F§5.1](workflow_spec_functional.md#51-normalization)).
- **When read:** kankan reads the option when analysis finishes, when it routes the card out of `Normalization`, and at each poll of the board while a fully analysed card waits in `Analysis` for its dependencies. Ticking the item on such a waiting card moves it to `Implementation` on `HOLD` within one poll ([§3](#3-when-kankan-adds-hold)). Ticking or unticking the item on a card already in `Implementation`, `Review` or `Integration` has no immediate effect and does not add or remove `HOLD`; it matters again only if the card later returns to `Analysis` or `Normalization`.

## 3. When kankan adds `HOLD`

When `hold before implementation` is on, kankan adds the `HOLD` label to the card as it moves the card to `Implementation`, preserving the usual placement in `Implementation` (bottom for task cards; top or bottom as requested for merge-request cards):

1. **Analysis completes:** when the analysis of a task card finishes, kankan moves the card from `Analysis` to `Implementation` with `HOLD`, **whether or not its dependencies are satisfied**. This covers every way analysis can finish: the analyst hands over the last file and all selected files are auto-approved, pre-ticked by hand or skipped (none selected), or the user ticks the last approval item, with or without an analyst holding the card ([workflow F§6.2](workflow_spec_functional.md#62-acceptance)). If a project's phase check refuses the hand-over that ends analysis, the card stays in `Analysis` without `HOLD` until a later hand-over succeeds.
   - **Open dependencies:** without this option, a fully analysed card waits in `Analysis` until its dependencies are satisfied ([dependency-waits F§2](dependency-waits_spec_functional.md#2-when-the-card-waits-and-what-the-board-shows)). With it, the card does not wait there: it goes to `Implementation` on `HOLD` at once, also when a dependency is open, has a problem or cannot be checked at that moment. Its dependencies are checked in `Implementation` before an implementer takes it, as for any card there ([§4](#4-releasing-the-card-and-subsequent-phases)).
   - **Cards already waiting:** a fully analysed card that waits in `Analysis` for its dependencies (because the option was off, or because its analysis finished before this option existed) moves to `Implementation` on `HOLD` in the same way as soon as the option is on for it. With the option off it keeps waiting in `Analysis` as today.
2. **Analysis skipped in `Normalization`:** when the user removes `HOLD` from a normalized task card or merge-request card in `Normalization` and kankan routes it directly to `Implementation` (because `skip analysis phase` is ticked, or because the card is a merge request — which routes to `Implementation` even if `skip analysis phase` is unticked; [workflow F§5.1](workflow_spec_functional.md#51-normalization), [workflow F§9.6](workflow_spec_functional.md#96-merge-requests)). kankan removes the `✅ ` prefix, moves the card to `Implementation` and ensures `HOLD` is on it. A task card leaving `Normalization` for `Analysis` (with `skip analysis phase` unticked) does **not** receive `HOLD`, even when `hold before implementation` is ticked.

**Existing `HOLD`:** a card not held by an instance in `Analysis` may already carry `HOLD`, set by the user, when its last approval item is ticked. kankan still moves it to `Implementation` and keeps `HOLD` on it; with `hold before implementation` unticked and an open dependency, it first waits in `Analysis` as today, keeping `HOLD`. kankan never removes an existing `HOLD` on this move ([workflow F§4.2](workflow_spec_functional.md#42-labels)), and one removal by the user is enough to release the card.

**Arrival and recovery invariant:** a card held by this option arrives in `Implementation` already on `HOLD` and is never briefly eligible for an implementer. If a write fails or kankan is interrupted during the transition, recovery preserves this invariant: the card is never left in `Implementation` without `HOLD`, and a card whose `HOLD` was removed in `Normalization` is not silently left stuck on `HOLD` in `Normalization` requiring the user to remove `HOLD` a second time.

**Comments:** kankan posts no extra comment for adding `HOLD` before implementation (the usual analysis summary comment is still posted when analysis finishes).

## 4. Releasing the card and subsequent phases

Once the card is in `Implementation` with `HOLD`, all existing `HOLD` rules apply unchanged ([workflow F§12](workflow_spec_functional.md#12-hold)):

- No implementer takes the card, and the card takes no agent slot.
- `kankan status` shows the card waiting with reason `hold`.
- While `HOLD` is on, the card gets no comment about its dependencies, and `kankan status` gives `hold` as its reason even when a dependency is open.
- The card receives no waiting prefix (`🚦 `) — any `🚦 ` prefix it had while waiting in `Analysis` is cleared — and no `Force start` item.
- Its affected files hold back no other card: an unstarted card holds back nothing ([workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards)), and if the card was already started before returning through `Analysis` or `Normalization`, it holds back nothing while `HOLD` is on it ([hold-overlap F§2](hold-overlap_spec_functional.md#2-while-the-earlier-card-is-on-hold)).

To release the card for implementation, the user removes the `HOLD` label from the card. Unticking `hold before implementation` while `HOLD` is on the card does not remove `HOLD`, and the user does **not** need to untick `hold before implementation` when removing `HOLD`: once `HOLD` is removed, the card becomes eligible for `Implementation` and follows its normal workflow options and eligibility rules through `Implementation`, `Review` and `Integration` without `hold before implementation` holding it again. (Other workflow stops — such as waiting for `Revised plan accepted` when `automatically approve implementation plan in implementation` is unticked, questions to the user, or `Blocked` — still apply as usual; users who want an unattended run after releasing `HOLD` tick `automatically approve implementation plan in implementation` as well.)

**Batches with dependencies:** suppose card B depends on card A and both have `hold before implementation` ticked. When both analyses are finished, A and B are both in `Implementation` on `HOLD`, and the user removes `HOLD` from both at the same moment, in any order. A is implemented. B waits in `Implementation` with reason `dependency`, the prefix `🚦 ` and the usual comment that names A ([dependency-waits F§2](dependency-waits_spec_functional.md#2-when-the-card-waits-and-what-the-board-shows)), and takes no agent slot. When A reaches `Done`, B can be taken by an implementer without any further action of the user: kankan does not put `HOLD` on it again. If the user releases only A, B stays on `HOLD` also after A reaches `Done`; if the user releases only B, B waits for A, which stays on `HOLD`.

While B waits for A in `Implementation`, other cards below it can be taken, and B holds back no other card, because it is not started yet. The implementer that takes B first checks its plan against the work of A, as today ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)).

**Merge-request cards with the default on:** if the project's workflow default for `hold before implementation` is ticked, a normalized merge-request card (including one created from a control card) gets `hold before implementation` ticked during normalization. Removing `HOLD` in `Normalization` moves it to `Implementation` with `HOLD` set again unless the user unticks `hold before implementation` first. When normalization is disabled, merge-request cards are created directly in `Implementation` without `HOLD` ([§5](#5-when-kankan-does-not-add-hold)).

If the user later moves a card back to `Analysis` or `Normalization` and it subsequently moves to `Implementation` again through one of the transitions in [§3](#3-when-kankan-adds-hold), kankan applies `hold before implementation` again according to its tick state at that time.

## 5. When kankan does not add `HOLD`

`hold before implementation` does **not** add `HOLD` in any of the following cases:

- **Question cards:** any card carrying the `question` label moving to `Implementation` is never held by this option — whether routed from `Normalization` with `skip analysis phase` ticked, already labelled `question` in `Analysis` (routed without an analyst), classified as a question by an analyst, or labelled `question` while an analyst holds it ([workflow F§6.1](workflow_spec_functional.md#61-classification), [workflow F§7](workflow_spec_functional.md#7-question-cards)). Non-code deliverables created in `Implementation` during a question conversation stay in `Implementation` and are not held either. If a question card is handed over as a code task to `Normalization` or `Analysis`, its `Workflow` checklist is kept ([workflow F§7](workflow_spec_functional.md#7-question-cards)) and `hold before implementation` applies normally when that task later moves to `Implementation`.
- **Returning to `Implementation`:** a card sent back to `Implementation` from `Review` (changes requested) or from `Integration` (test failures).
- **Direct placement or manual move:** a card created directly in `Implementation` (for example on a board with normalization disabled, including merge-request cards created directly in `Implementation` when normalization is disabled) or moved to `Implementation` by the user.

## 6. Acceptance tests

1. **Normalization and `kankan init` defaults.** `kankan init` prompts for `hold before implementation` under `Workflow customization` (default unticked) and saves the chosen default. A new card entering `Normalization` receives `hold before implementation` in `Workflow` right after `skip analysis phase`, unticked or ticked according to the project default. Re-normalizing a card preserves an existing tick on the item.
2. **Analysis completes with item ticked (analyst finishes, auto-approved or all files skipped).** A task card in `Analysis` has `hold before implementation` ticked and either all selected artifacts auto-approved (or pre-ticked) or all three analysis files skipped. When analysis finishes, the card moves to the bottom of `Implementation` carrying `HOLD`, no implementer is assigned, and `kankan status` shows reason `hold`. If a project's phase check refuses the hand-over, the card stays in `Analysis` without `HOLD` until a later hand-over succeeds.
3. **Analysis completes with item ticked (user approval).** A task card in `Analysis` waits for approval of its last selected artifact and has `hold before implementation` ticked. The user ticks the approval item (tested both while an analyst still holds the card and while no agent holds it). The card moves to the bottom of `Implementation` carrying `HOLD` and no implementer is assigned.
4. **Analysis completes with item unticked.** The same as tests 2 and 3 with `hold before implementation` unticked: the card moves to `Implementation` without `HOLD` and is eligible for an implementer as usual.
5. **Card already on `HOLD` in `Analysis`.** A task card not held by an instance in `Analysis` carries `HOLD` when its last approval item is ticked (or, with the item unticked, when the open dependency it waits for in `Analysis` reaches `Done`). Both with `hold before implementation` ticked and with it unticked, the card moves to `Implementation` keeping `HOLD`, no implementer takes it, and removing `HOLD` makes it eligible as usual.
6. **Batch with a dependency.** Cards A and B have `hold before implementation` ticked and B depends on A.
   - B's analysis finishes while A is still open: B moves at once to the bottom of `Implementation` carrying `HOLD`, and `kankan status` shows reason `hold`. The same happens when the user ticks B's last approval item, and when the dependency has a problem (for example a deleted card) or its check is pending.
   - With A and B on `HOLD` in `Implementation`, the user removes `HOLD` from both. A is taken. B waits with reason `dependency`, gets `🚦 ` and one comment naming A, and is not taken. When A reaches `Done`, B is taken without `HOLD` having been added again.
   - The user removes `HOLD` from A only: when A reaches `Done`, B is still on `HOLD` and is not taken.
   - With `hold before implementation` unticked, a fully analysed B waits in `Analysis` without `HOLD` and moves to `Implementation` without `HOLD` when A reaches `Done`. Ticking the item while B waits in `Analysis` moves it to `Implementation` on `HOLD` within one poll.
7. **Analysis skipped in `Normalization`.**
   - A normalized task card has both `skip analysis phase` and `hold before implementation` ticked. The user removes `HOLD` in `Normalization`: kankan strips `✅ ` and moves the card to the bottom of `Implementation` with `HOLD` set; no implementer takes it.
   - A normalized task card has `skip analysis phase` unticked and `hold before implementation` ticked. Removing `HOLD` moves it to `Analysis` without `HOLD`.
   - A normalized merge-request card with `hold before implementation` ticked (tested both with `skip analysis phase` ticked and with it unticked) moves to its requested position (top or bottom) in `Implementation` with `HOLD` set when the user removes `HOLD` in `Normalization`.
8. **Interruption recovery.** If the move from `Analysis` or `Normalization` to `Implementation` is interrupted or fails transiently after being triggered, recovery finishes the move with `HOLD` set, never leaving the card in `Implementation` without `HOLD` and never stranding a released `Normalization` card on `HOLD` in `Normalization`.
9. **Releasing the card and subsequent phases.** On a card held in `Implementation` from test 2 or 7, unticking `hold before implementation` alone does not remove `HOLD`. Removing `HOLD` while leaving `hold before implementation` ticked makes the card eligible for an implementer; later approvals (such as `Revised plan accepted` when not auto-approved) still apply, and if `Review` requests changes or `Integration` reports test failures and sends the card back to `Implementation`, kankan does not re-add `HOLD`. If the user later moves the card back to `Analysis` or `Normalization` and it moves to `Implementation` again, `hold before implementation` applies again.
10. **Question cards are not held.** With the workflow default for `hold before implementation` ticked (or the item ticked on the card), a `question` card leaving `Normalization` with `skip analysis phase` ticked, already labelled `question` in `Analysis`, classified as a question by an analyst, or labelled `question` while held by an analyst moves to `Implementation` without `HOLD`.
11. **Direct placement and manual moves are not held.** With the workflow default for `hold before implementation` ticked: (a) a merge-request card created directly in `Implementation` when normalization is disabled gets no `HOLD`; (b) a card moved manually by the user into `Implementation` gets no `HOLD`.
12. **Card without the item uses project default.** A task card in `Analysis` lacks `hold before implementation` in `Workflow` (or has no `Workflow` checklist). It follows the current workflow default (held when ticked, not held when unticked). Adding the item by hand on the card overrides the default in either direction before analysis finishes.

## 7. Out of scope

- A command or board control to remove `HOLD` from multiple cards at once (the user removes `HOLD` on Trello as usual).
- Posting a dedicated comment when `HOLD` is added before implementation.
- Holding cards before `Review` or `Integration`.
- Changing where a dependent card waits when `hold before implementation` is off.

## 8. Decisions

| Decision | Source |
|---|---|
| Item named `hold before implementation` (all lowercase), matching the convention of every other fixed-name `Workflow` item | project convention ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)) |
| Applies when analysis completes (`Analysis` to `Implementation`) and when analysis is skipped (`Normalization` to `Implementation`) | card `4fJmDJVD` |
| Normalized merge-request cards follow `hold before implementation` like task cards leaving `Normalization` (so with the default ticked they require unticking or removing `HOLD` a second time) | proposed here |
| Does not apply to `question` cards (any route), cards returning from `Review` or `Integration`, or cards placed in `Implementation` directly or manually | proposed here |
| With the option on, a fully analysed card goes to `Implementation` on `HOLD` even when its dependencies are open, so that the whole batch can be released at once | need stated by the user in a comment on card `4fJmDJVD` (2027-01-01); the move to `Implementation`, instead of adding `HOLD` in `Analysis`, is proposed here: the whole batch is in one list, and a card on `HOLD` in `Analysis` still means that its analysis is suspended |
| Ticking the option on a fully analysed card that waits in `Analysis` for its dependencies moves it to `Implementation` on `HOLD` | proposed here |
| No extra comment posted when `HOLD` is added | card `4fJmDJVD` ("just add the HOLD label when moving a card to implementation") |
