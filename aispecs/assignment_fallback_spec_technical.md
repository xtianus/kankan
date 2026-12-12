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

## 3. Instance state changes

Add to `InstanceState` dataclass:

```python
launcher_failures: dict[str, Any] | None = None  # {count: int, since: float, last_error: str}
```

## 4. Recovery vs. startup failure

**Distinguished from recovery (§6.2 step 2):**
- **Recovery:** Instance is `dead` or `free`; restart it (same name, same worktree). No assignment release.
- **Startup failure fallback:** Instance is **alive** but launcher keeps timing out. Release assignment to allow fallback.

Both can occur: an instance can recover and then fail again.

## 5. No change to activation

The activation path (`activation.py` `activate` function) remains unchanged. Activation still calls `release_unsent` when eligibility recheck fails (workflow T§5.4 rules 2–10). This feature releases **before** activation on a new path.

## 6. Configuration

New settings (workflow technical §19.1 / operations functional §8):

- `launcher_failure_threshold`: Number of consecutive startup failures before release (default: 3).
- `launcher_failure_max_age_seconds`: How long an assignment can be unactivated before fallback applies (default: 300).

Both can be set in `config.properties` or `kankan.tune/config.local.properties`.

## 7. Alerts

**Alert A11: `assignment_fallback`**

Posted when an assignment is released due to repeated startup failures. Content includes:
- Instance name (e.g., `impl-codex-1`)
- Card short link and full ID
- Number of consecutive failures that triggered the release
- Last startup error from the launcher's captured screen
- Recommended action: "Monitor instance for recovery or intervention. If startup failures persist, consider restarting the instance or investigating the cause."

**Deduplication:** Alert is posted once per fallback event. If the same instance has another fallback on a different card later (after failure count resets), a new alert is posted. Multiple concurrent fallbacks on different cards all post alerts.

**Relationship to `launcher_failed`:** Distinct from the per-failure `launcher_failed` alert (posted each time the launcher fails during startup). This alert marks the threshold-crossing point where kankan gives up on that instance and fallsback.

## 8. Test strategy

**Unit tests:**
- Failure count increments and resets
- Release is called with correct parameters
- Release is not called on single failure or if assignment is too recent

**Integration tests:**
- Launcher fails N times, assignment is released
- Card is reassigned to alternative type in next cycle
- Failure count resets and release does not happen again on subsequent failures
- Alert is posted once per episode

**Existing tests:** No changes needed; this feature only triggers on repeated failures, which the fake launcher does not simulate by default.

## 9. Future refinements

- **Per-harness thresholds:** Allow different failure tolerance for different harnesses (e.g., Codex may have more startup variability).
- **Backoff:** Increase delay before next attempt on a failed instance, to avoid thrashing.
- **User override:** Let a user manually increase failure tolerance for a specific instance if transient issues are common.
