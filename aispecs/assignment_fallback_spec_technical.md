# Assignment Fallback on Launcher Startup Failure — Technical (not implemented)

**Implements F§1–F§6.** How the dispatcher detects repeated launcher startup failures and releases assignments to allow fallback to alternative agent types.

## 1. Failure tracking

Each instance tracks consecutive startup failures in its state: `launcher_failures = {count, since}`.

- **Failure events:** When the launcher exits with a startup error (timeout during `start_timeout_seconds`, or critical error before the first ready screen is confirmed), the count increments.
- **Reset:** Count resets to 0 on successful startup (agent reaches confirmed ready state after `ready_settle_seconds`).
- **Timing:** `since` records when the first failure in the current streak occurred; used to distinguish old failures from active ones.

The launcher logs each startup failure as `launcher_error` with status and last screen lines. The dispatcher reads instance state including this count.

## 2. Dispatcher detection and release

**During the dispatch cycle (agents T§6.2 step 2, recovery):**

After reading instance state, for each instance with:
- An active assignment (`record.holder == instance.name` and `record.held == "assigned"`)
- AND launcher failure count ≥ threshold (e.g., 3)
- AND assignment has been on the instance for ≥ `assignment_max_seconds` without reaching activation (e.g., 300 seconds / 5 minutes)
- **AND the assignment is soft** (not constrained by user `only use` items or implementer label)

Before release, the dispatcher checks if the card has hard constraints (workflow T§5.4 rule 1):
- Read the card live
- Check `only use <type>` or `only use <harness>` checklist items for the phase
- Check the implementer label against the instance's type (if implementation or task phase)
- If any constraint matches the assignment, **do not release** — allow the phase to block with the type as the reason

The dispatcher:

1. **Alert A11:** Posts `assignment_fallback` alert with:
   - Instance name
   - Card short link and ID
   - Failure count
   - Last error (last line from launcher's start_screen)
   - Message: "Assignment released due to <N> consecutive startup failures; reassigning to alternative agent type"
2. **Log:** Records `assignment_released_on_failure` audit entry with instance, card, failure count
3. **Release:** Calls `dispatcher.release_unsent(project, actor, card_id, record.assignment)` to clear `holder`, `holder_type`, `assignment`, `held`, and (if this assignment gave it) `claim_order`
4. **Reset:** Clears the launcher failure count in instance state to prevent duplicate releases
5. **Result:** Next cycle requeues the card as unassigned, eligible for reassignment to any type that can serve the phase

**Threshold rationale:**
- **N = 3:** Allows for transient startup hiccups (network delay, disk I/O) without hair-trigger release. Can be tuned via config.
- **Assignment age:** Prevents release of freshly assigned cards that just timed out once. Waits long enough for the launcher to have multiple startup attempts.

## 3. Hard vs. soft assignment check

Before releasing any assignment due to startup failure, the dispatcher determines if the assignment is **soft** or **hard**:

**Soft:** Card has no `only use` items that match the instance's type or harness, and no implementer label (or implementer label differs from instance type). Assignment was chosen by dispatcher's internal logic and may be reassigned.

**Hard:** Card has `only use` items (workflow T§5.4 rule 1) that require this type or harness, or implementer label matches the instance's type. Assignment was user-constrained and must be honored. No release; phase blocks with type as the reason.

This check requires a live read of the card before each potential release, to ensure the user hasn't just added a constraint that makes the assignment hard.

## 4. Instance state changes

Add to `InstanceState` dataclass:

```python
launcher_failures: dict[str, Any] | None = None  # {count: int, since: float, last_error: str}
```

## 5. Recovery vs. startup failure

**Distinguished from recovery (§6.2 step 2):**
- **Recovery:** Instance is `dead` or `free`; restart it (same name, same worktree). No assignment release.
- **Startup failure fallback:** Instance is **alive** but launcher keeps timing out. If assignment is soft, release it to allow fallback. If hard, leave it for the phase to block.

Both can occur: an instance can recover and then fail again.

## 6. No change to activation

The activation path (`activation.py` `activate` function) remains unchanged. Activation still calls `release_unsent` when eligibility recheck fails (workflow T§5.4 rules 2–10). This feature releases **before** activation on a new path.

## 7. Configuration

New settings (workflow technical §19.1 / operations functional §8):

- `launcher_failure_threshold`: Number of consecutive startup failures before release (default: 3).
- `launcher_failure_max_age_seconds`: How long an assignment can be unactivated before fallback applies (default: 300).

Both can be set in `config.properties` or `kankan.tune/config.local.properties`.

## 8. Alerts

**Alert A11: `assignment_fallback`**

Posted **only for soft assignments** when repeated startup failures trigger release. Content includes:
- Instance name (e.g., `impl-codex-1`)
- Card short link and full ID
- Number of consecutive failures that triggered the release
- Last startup error from the launcher's captured screen
- Recommended action: "Monitor instance for recovery or intervention. If startup failures persist, consider restarting the instance or investigating the cause."

**Not posted for hard assignments:** When an instance with a hard-constrained assignment (user `only use` or implementer label) fails repeatedly, no A11 is posted. Instead, the existing type-unavailable reason (e.g., `type codex-gpt61sol-high busy`) is recorded in the dispatcher report. Alert `launcher_failed` is still posted for each startup failure.

**Deduplication:** Alert is posted once per fallback event. If the same instance has another fallback on a different soft-assigned card later (after failure count resets), a new alert is posted. Multiple concurrent fallbacks on different cards all post alerts.

**Relationship to `launcher_failed`:** Distinct from the per-failure `launcher_failed` alert (posted each time the launcher fails during startup). A11 marks the threshold-crossing point where kankan gives up on that soft assignment and falls back to alternative types.

## 9. Test strategy

**Unit tests:**
- Failure count increments and resets
- Release is called for soft assignments but not hard assignments
- Release is not called on single failure or if assignment is too recent
- Hard assignment detection (reading card `only use` items and implementer label)

**Integration tests:**
- Launcher fails N times on soft assignment, assignment is released and card is reassigned to alternative type
- Launcher fails N times on hard-assigned card, assignment is NOT released and phase blocks with type reason
- Failure count resets and release does not happen again on subsequent failures
- Alert A11 is posted once per soft-assignment fallback event, not for hard assignments
- User adding `only use` constraint to a card during failures prevents fallback

**Existing tests:** No changes needed; this feature only triggers on repeated failures, which the fake launcher does not simulate by default.

## 10. Future refinements

- **Per-harness thresholds:** Allow different failure tolerance for different harnesses (e.g., Codex may have more startup variability).
- **Backoff:** Increase delay before next attempt on a failed instance, to avoid thrashing.
- **User override:** Let a user manually increase failure tolerance for a specific instance if transient issues are common.
