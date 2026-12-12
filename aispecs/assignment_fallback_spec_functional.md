# Assignment Fallback on Launcher Startup Failure (not implemented)

Prevents phases from blocking when an assigned agent instance fails to start repeatedly, by releasing the assignment so the dispatcher can reassign to an alternative agent type.

## 1. Problem

When a launcher fails to start an agent repeatedly (e.g., stuck on an unexpected startup prompt), the card assignment remains on the failed instance indefinitely. The phase becomes blocked waiting for that instance, even though alternative agent types are available.

**Example:** A card is assigned to `impl-codex-1`. The Codex launcher fails to start (blocked by an unhandled prompt). The card stays assigned to `impl-codex-1`, which continues failing. The implementation phase waits indefinitely with `max reached`, unable to assign the card to `impl-claude-1` or other available agents.

## 2. Assignment release on repeated startup failure

When an instance with an active assignment fails to start the agent multiple times consecutively:

1. **Soft assignment check:** Only if the assignment is **soft** (made by kankan internally, not constrained by user `only use` items or implementer label). Hard-assigned cards are never fallback candidates.
2. **Failure detection:** The dispatcher detects N consecutive startup failures (launcher timeout or critical error) on the instance.
3. **Assignment release:** The dispatcher calls `release_unsent` to clear the assignment from the record, with no label or comment on the card.
4. **Requeue:** The card becomes unassigned and immediately becomes eligible for dispatch in the next cycle.
5. **Alternative assignment:** The dispatcher can then assign it to a different agent type (e.g., from Codex to Claude) if one is available and can serve the phase.

The failure count resets on successful startup, so transient issues do not trigger release.

**Hard assignment respect:** If a card has `only use <type>` items or an implementer label that constrains it to the failed instance's type, the assignment is **never** released. The card waits with `type <type> busy` or `type unavailable`, and the phase blocks until the instance recovers or the user removes the constraint.

## 3. Alert on release

When an assignment is released due to repeated startup failures:

- **Alert A11 (new):** `assignment_fallback` posted with the instance name, card short link, and failure count
- **Message:** "Assignment of <card> released from <instance> after <N> consecutive startup failures; reassigning to alternative agent type"
- **Card comment:** Optional; depends on whether the card is reassigned immediately or remains unassigned

The alert notifies operators that an instance is experiencing startup issues and that kankan is working around it. If reassignment fails (no alternative available), the phase will still block, and a separate alert is posted for that condition.

## 4. Hard vs. soft assignments

This feature only applies to **soft assignments** made by kankan's internal logic.

**Soft assignments** (fallback eligible):
- Chosen by the dispatcher using its type-selection rules (phase capacity, harness availability, preference)
- No user constraint on agent type
- When target instance fails repeatedly, fallback to alternative type is allowed

**Hard assignments** (fallback ineligible):
- User-specified via `only use <type>` or `only use <harness>` checklist items
- Implementer label that restricts to a specific type
- These constraints are **always honored**, even if the instance fails repeatedly
- Card waits with the reason (e.g., `type codex-gpt61sol-high busy`) until instance recovers or constraint is removed

This design respects user intent: when a user explicitly pins a card to an agent type, that choice is not overridden by automatic fallback. The phase blocks, alerting the user to the problem.

## 5. Interaction with other features

**With harness-specific handlers:** If a startup prompt is caught by an adapter handler (e.g., `update_available`), the launcher succeeds and release is not triggered. This is the preferred path.

**With unrecognized screens:** If the agent starts but shows an unrecognized screen, that is a separate `screen_blocked` episode. This feature releases only on launcher startup failures, not on screen blocking.

**With dirty worktrees:** Assignment remains on the instance when its worktree is dirty, since the issue is local to that instance. This feature also does not apply.

**With `HOLD`:** If a card is `HOLD` before startup fails, the assignment stays; `HOLD` prevents requeue. Removing `HOLD` allows the next cycle to reassign.

## 6. User impact

- **Phase unblocking:** Phases are no longer stuck waiting for a single failed instance when alternatives exist.
- **Graceful degradation:** A startup issue on one harness (e.g., Codex) automatically falls back to another (e.g., Claude), maintaining workflow throughput.
- **Operational visibility:** Alert A11 informs operators of startup issues and automatic fallback actions.
- **Lower operational burden:** Reduces manual intervention to restart instances or move cards by hand.

## 7. References

- Workflow agents technical §6.2: dispatch cycle recovery step  
- Workflow agents technical §6.4: assignment and activation, `release_unsent`
- Related fix: `adapters_default.json` update_available handler (prevents this scenario for Codex update prompts)
