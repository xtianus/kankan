# Assignment fallback when an agent does not start — technical specification (not implemented)

**Implements [F](assignment_fallback_spec_functional.md).** The launcher counts its failed starts in the instance state. The dispatcher reads that count in its cycle: it gives back soft assignments, pauses the type in its phase and posts A9. Reused: `launcher.failed_start` and `agent_ready`, `instancestate.update_state`, `dispatcher.release_unsent`, the type rules of [agents T§6.3](v0.2/workflowagents_spec_technical.md#63-choosing-a-type), and `alerts.post`.

## 1. Problem

No technical content: see [F§1](assignment_fallback_spec_functional.md#1-problem). The facts behind it are these. `failed_start` raises `KankanError(NEEDS_ACTION)`, so the launcher exits and posts A2 (`launcher_failed`), and the supervisor restarts it (`MAX_RESTARTS` = 5 in `WINDOW_SECONDS` = 600). The card was assigned but never activated (`held=assigned`, `self.task is None`), so `failed_start` puts no `Error` on it. Under agents T§6.3 rule 2, the instance's type can take cards again as soon as its `assigned` record is gone.

## 2. Counting failed starts

**Implements F§2.**

- New `InstanceState` field `start_failures: dict[str, Any] | None = None`, holding `{count, since, reason}`. It is documented in [agents T§4.6](v0.2/workflowagents_spec_technical.md#46-instance-state). The state file outlives launcher restarts, so the count spans the supervisor's restarts.
- `failed_start`, before it raises: `update_state` increments `count`, sets `since` on the first failure of the streak (wall clock, ISO), and stores `reason`, the text passed to `failed_start` (for example "it was not ready before its startup deadline"). It covers both callers in `startup_step`: the agent exited, and the deadline passed. The deadline is not checked while `login.harness_out` is true, so a logged-out start never reaches `failed_start`.
- `agent_ready` sets `start_failures` to `None` in the same update that sets the state to `working` or `idle`.
- The instance's removal ([agents T§6.6](v0.2/workflowagents_spec_technical.md#66-idle-instances)) deletes the state file and the count with it.

The launcher does not release anything itself. The dispatcher already holds the live card, the effective types and the dispatch lock it needs to decide (§3).

## 3. Giving back the card

**Implements F§3.** A new step in the dispatch cycle, [agents T§6.2](v0.2/workflowagents_spec_technical.md#62-the-dispatch-cycle) step 2, runs after recovery. An instance is **not starting** when `start_failures.count >= start_failure_threshold`. This holds whether the instance is alive, restarting or `gave_up`. For each such instance and each record it holds with `held=assigned`:

1. compute the allowed types of the card's phase with agents T§6.3 rule 1 (`only use` items read live, the implementer label in `Implementation`), ignoring rule 2. This is the same function the dispatch step uses;
2. when the allowed set contains a type other than the instance's (`holder_type`), call `release_unsent(project, dispatcher_actor, card_id, record.assignment)`. The call takes the project lock and returns False when the record no longer holds this assignment, so an activation that won the race is left alone. A release logs `assignment_released_not_starting` with instance, card, assignment and count;
3. otherwise keep the record, and log `assignment_kept_not_starting` once per episode (the key is `start_failures.since` and the card).

The step runs every cycle, so a record kept in step 3 is released at the first cycle after the user unticks the item or removes the label. A record with `held=active` is never touched: it keeps the `Error` (cause `startup`) path of `failed_start`. `HOLD` makes no difference to the step. The released card's eligibility is computed in step 4 as usual.

## 4. The paused type

**Implements F§4.**

- **Can take.** [agents T§6.3](v0.2/workflowagents_spec_technical.md#63-choosing-a-type) rule 2 gains a condition: no instance of the type in *P* is not starting. A not-starting instance still counts toward `max` in rule 3 (it exists, like a `gave_up` one). The reason, placed in order after `not verified`, is `type <type> not starting` (constant `NOT_STARTING` in `dispatcher.py`, next to `BUSY`).
- **InstanceView.** `instance_views` reads `start_failures` and exposes `not_starting: bool`. The dispatcher assigns nothing to such an instance even when it is idle. This cannot normally happen, because `agent_ready` clears the count.
- **Restarts.** Nothing changes: the supervisor keeps restarting the launcher, which has no card. `up` and `start` clear `gave_up` and leave `start_failures` alone, so the pause ends only with a successful start.
- **Status.** `kankan status` prints `blocked: agent not starting since <since>` for an instance whose `start_failures.count` reaches the threshold. The same `blocked` flag the dispatcher uses for `screen_blocked` and `worktree_blocked` is set.

## 5. Alert A9

**Implements F§5.** New kind `start_failing` for `alerts.post`, with `instance=<instance>`. It is posted by the dispatcher in the §3 step, once per episode. The episode key is `start_failures.since`, stored as `start_failures.reported` under the state lock before posting, so a dispatcher restart does not post again. The problem text is built in `messages.py` (`ALERT_START_FAILING`, plus `_CARD_RELEASED`, `_CARD_KEPT` and `_HINT`) from the instance, the count, `reason`, the card's short link (`shortLink`), the type and the phase name of [workflow F§5](v0.2/workflow_spec_functional.md#5-phases). The text carries no time, so repeats share the alert key ([agents T§10](v0.2/workflowagents_spec_technical.md#10-alerts)). When an instance holds several assigned records, which does not happen under the one-assignment rule, the text names the first and the log names all. The A9 row is added to the agents T§10 table: `A9 Agent not starting | dispatcher | an instance's start_failures.count reaches start_failure_threshold, once per episode (§3)`.

## 6. Setting

**Implements F§6.** A new row in the [ops T§2.5](v0.2/workflowops_spec_technical.md#25-settings) table: `| Agents | start_failure_threshold | integer, ≥ 1 | 3 | yes |`. The dispatcher reads it every cycle with the other settings. An invalid value follows the table's existing rule for invalid integers. A threshold above `MAX_RESTARTS` still works: a `gave_up` instance keeps its count, and the dispatcher handles it once `up` lets it reach the threshold. The default stays below `MAX_RESTARTS`, so fast failures are handled before the supervisor gives up.

## 7. Acceptance tests

**Implements F§7.** See §8 for how they are checked.

## 8. Test strategy

- **Unit (launcher):** `failed_start` increments the count and keeps `since`. `agent_ready` clears it. A logged-out start leaves it unchanged. The count survives a new `Launcher` object over the same state file.
- **Unit (dispatcher):**
  - A not-starting instance with a soft assigned record: `release_unsent` is called and A9 carries the "given back" text. With a hard record (only the failing type allowed by `only use` or by the implementer label), the record is kept and A9 carries the "stays" text.
  - The kept record is released at the cycle after the label or item goes away.
  - An `active` record is untouched.
  - Rule 2 excludes the paused type and records `type <type> not starting` for a card restricted to it.
  - A9 is posted once per episode across two cycles and a dispatcher restart.
- **Integration (fake launcher and fake board):** a fake agent that never becomes ready, with a phase served by two types, covers F§7 tests 1 to 5, 7 and 8. A fake logged-out start covers test 6. The fake launcher needs a "never ready" mode and a lowered `start_timeout_seconds` to keep the tests fast.
- **Existing tests:** dispatch tests that build `InstanceState` keep passing (the new field defaults to `None`). The table test of ops T§2.5, if any, gains the new key.

## 9. Specification sections changed

- [agents T§4.6](v0.2/workflowagents_spec_technical.md#46-instance-state): `start_failures`.
- [agents T§5.9](v0.2/workflowagents_spec_technical.md#59-unrecognized-screens) "Startup": the count and its reset.
- [agents T§6.2](v0.2/workflowagents_spec_technical.md#62-the-dispatch-cycle) step 2: the §3 step.
- [agents T§6.3](v0.2/workflowagents_spec_technical.md#63-choosing-a-type) rule 2: the paused type and its reason.
- [agents T§10](v0.2/workflowagents_spec_technical.md#10-alerts): A9.
- [agents T§12](v0.2/workflowagents_spec_technical.md#12-test-strategy): the tests of §8.
- [ops T§2.5](v0.2/workflowops_spec_technical.md#25-settings): `start_failure_threshold`.
