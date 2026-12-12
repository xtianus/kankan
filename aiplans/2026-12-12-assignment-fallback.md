# Assignment Fallback When an Agent Does Not Start Implementation Plan

> Use the executing-plans skill to implement the tasks below.

**Goal**: when an instance's agent fails to start the configured number of times in a row, give back the unbegun card it holds if another type may take it, pause the instance's type in its phase until the instance starts (or until `up`, `start` or `instance recover`), and post alert A9.

**Architecture**: the launcher counts failed starts in `InstanceState.start_failures`. The dispatcher reads the count in each cycle. A new recovery sub-step in `dispatcher.py` releases soft `assigned` records with `release_unsent` and posts A9. `choose_type` treats the type as unable to take cards, `_idle` keeps the instance and `recover` restarts it. `agents_up` and `admin.instance_recover` clear the count.

**Tech stack**: Python ≥ 3.10, standard library at runtime, pytest and mypy for verification.

**Spec**: [functional](../aispecs/v0.2/assignment_fallback_spec_functional.md) (F§) and [technical](../aispecs/v0.2/assignment_fallback_spec_technical.md) (T§).

## Global constraints

- Setting key `start_failure_threshold`, section `Agents`, integer ≥ 1, default `3`, local override allowed (T§6).
- Waiting reason `type <type> not starting` (constant `NOT_STARTING`), or `workflow agent unavailable` when the `only use` items restrict the card (T§4).
- Alert kind `start_failing`, title `Agent not starting`, texts exactly as F§5. The problem text carries no time.
- Status line kind `agent not starting`, shown as `blocked: agent not starting since <since>` (F§4).
- A card given back gets no label and no comment. An `active` record is never released (F§3).
- 4-space indentation, `.venv/bin/mypy` exits 0, and messages live in `kankan/messages.py`.
- Increment `kankan/VERSION` in the implementation commit. Update `aispecs/kanban_requirements.md` for fallback's use of the existing live board and card reads. Reuse the `release_unsent` transaction.
- `release_unsent` verifies any actor's lease (`cards._verify`), so the dispatcher passes `cycle.actor`. Today only the launcher and activation call it; this is its first dispatcher-side caller.
- `tests/test_acceptance_index.py` checks the user manual's config reference table against `tune.SETTINGS`, so the new setting needs its generated row in `docs/user-manual.md` (Task 2). It also checks the v0.2 acceptance lists, which this plan leaves untouched because the specification is not consolidated.

## Review focus

- **A dispatcher restart during an episode** must not post A9 twice. The `reported` stamp is written under the state lock before posting (Task 3 test).
- **The race with activation.** A launcher that activates the card between the snapshot and the release wins, and `release_unsent` returns False (Task 3 test).
- **An instance that is `dead` between two supervisor restarts** is not removed while its count is at or above the threshold. Without this rule the pause silently ends (Task 2 test).
- **The threshold lowered while a count already exceeds it:** the next cycle acts. Raised above the count: the pause ends with no alert (Task 2 test).
- **A kept card whose restriction is lifted on the board** is released at the next cycle with no second A9. One ticked meanwhile is kept after the live read (Task 3 test).

### Task 1: Counting failed starts and clearing the count

Files: `kankan/instancestate.py`, `kankan/launcher.py`, `kankan/agents_up.py`, `kankan/admin.py`, `tests/test_start_fallback.py` (new).

Produces:
- `InstanceState.start_failures: dict[str, Any] | None`, holding `{"count": int, "since": str (ISO), "reason": str, "reported": str | None}`. An increment keeps `since` and `reported`, so that a failed start between two dispatcher cycles does not start a new episode.
- `instancestate.clear_start_failures(paths, instance: str) -> None`.

- [ ] In `tests/test_start_fallback.py`, with the launcher helpers of `tests/launcher_helpers.py`, add these tests:
  - `test_failed_start_counts_and_keeps_since`: two `failed_start` calls give count 2, the first call's `since` and `reported`, and the second call's `reason`;
  - `test_agent_ready_clears_the_count`;
  - `test_logged_out_deadline_is_no_failure`: `login.harness_out` true at the deadline leaves the count unchanged;
  - `test_count_survives_a_new_launcher`: a new `Launcher` over the same state file reads count 2;
  - `test_up_start_and_recover_clear_the_count`: the code path shared by `kankan up` and `kankan start` that clears `gave_up`, and `admin.instance_recover` with and without `kill`, set `start_failures` to `None`. Check in `agents_up.py` whether `start` reaches the same function, and test both entry points if it does not.
- [ ] Run `.venv/bin/python -m pytest -q tests/test_start_fallback.py` and confirm the tests fail.
- [ ] Add the field with its comment (T§2). Add `clear_start_failures` through `update_state`.
- [ ] Increment the count in `Launcher.failed_start`, through `self.update`, before the label and the raise. Clear it in `agent_ready`, in the same update that sets the state, so no window exists where the instance is ready but still counts as not starting.
- [ ] Call `clear_start_failures` in `agents_up`, next to `write_proc(..., gave_up=False)`. Note that `up` and `start` clear it for every instance with a count, not only for given-up ones (F§4). Call it in `admin.instance_recover` after `_recover_instance` succeeds.
- [ ] Rerun the file and confirm it passes.

### Task 2: Setting, paused type, kept instance and status

Files: `kankan/tune.py`, `kankan/messages.py` (setting description), `docs/user-manual.md` (config reference row), `kankan/workflow.py` (`InstanceView`), `kankan/dispatcher.py`, `kankan/diag.py`, `tests/test_start_fallback.py`, `tests/test_tune_settings.py`, `tests/test_choose_type.py`.

Consumes: `start_failures` (Task 1). Produces:
- `InstanceView.not_starting: bool`;
- `dispatcher.NOT_STARTING = "type {type} not starting"`;
- `dispatcher.not_starting(state: InstanceState, threshold: int) -> bool`;
- `dispatcher.not_starting_instances(project: Project, records: Mapping[str, cards.Record]) -> frozenset[str]`: the instances whose ref exists, that hold no record and that are not starting. Refs are listed as `instance_views` lists them, and states are read with `instancestate.load_state`;
- `recover(project, records, start, cardless: frozenset[str] = frozenset()) -> frozenset[str]`. `_recovery` passes `not_starting_instances(...)`; `instance_views` cannot be used here, since it needs `recover`'s result.

- [ ] Add tests:
  - in `test_tune_settings.py`: the key's default is 3; `0` and `x` are invalid and fall back to 3;
  - in `test_choose_type.py`:
    - `test_paused_type_cannot_take`: a not-starting view of the type in the phase makes the card go to the other type;
    - `test_card_restricted_by_label_waits_not_starting`: the reason is `type codex-… not starting`;
    - `test_card_restricted_by_only_use_waits_unavailable`;
    - `test_not_starting_instance_counts_toward_max`;
  - in `test_start_fallback.py`:
    - `test_idle_step_keeps_a_dead_not_starting_instance` and its counterpart, removal once the count is cleared;
    - `test_recovery_restarts_a_cardless_not_starting_instance_unless_gave_up`;
    - `test_threshold_changes_apply_next_cycle`: lowered, the pause applies; raised above the count, the pause ends; set to 1, a single failed start pauses the type (F§7 test 8);
    - `test_type_takes_cards_again_after_a_successful_start` (F§7 test 3): once `agent_ready` has cleared the count, the next card goes to the type;
    - `test_status_row_shows_agent_not_starting`, with `diag` giving `{"kind": "agent not starting", "since": …}`.
- [ ] Run the three files and confirm the new tests fail.
- [ ] Add `_setting("Agents", "start_failure_threshold", "integer, >= 1", "3", True, kind="int", minimum=1)` beside `ready_settle_seconds`, and its description in `messages.py`: "Failed starts in a row after which an instance's card goes to another agent type and its type takes no card until it starts." Add the matching row, in `config_reference_rows()` format, between the BEGIN and END CONFIG REFERENCE markers of `docs/user-manual.md`.
- [ ] Add `not_starting` to `InstanceView` and fill it in `instance_views` from `start_failures` and the setting. OR it into `blocked`, so that `idle()` stays false (T§4).
- [ ] In `choose_type` rule 2, skip a type that has a `not_starting` view in `_in_phase`. When no taker is left and a not-starting type was the cause, return `NOT_STARTING` after `NOT_VERIFIED`, or `UNAVAILABLE` when `workflow.only_use(card, phase)` is set, mirroring the `BUSY` line.
- [ ] In `_idle`, skip removal of a `not_starting` view. In `recover`, also restart the `cardless` instances that are `dead` or `free` and not `gave_up`, with the same liveness and `gave_up` checks as record holders.
- [ ] In `diag`, append the `agent not starting` blocked entry. Check that the status renderer prints it the way it prints `worktree dirty`.
- [ ] Rerun the three files plus `tests/test_dispatcher_cycle.py` and `tests/test_dirty_worktree.py`, and confirm they pass.

### Task 3: Giving back cards and alert A9

Files: `kankan/dispatcher.py`, `kankan/messages.py`, `kankan/alerts.py`, `tests/test_start_fallback.py`, `tests/test_alerts.py`.

Consumes: `_allowed`, `release_unsent`, `not_starting` (Task 2) and `alerts.post`. Produces: `dispatcher.fall_back(cycle: Cycle) -> list[str]`, which returns the released card IDs and is called in `_recovery` after `recover`.

- [ ] Add tests on the fake board with two types serving `impl`:
  - `test_soft_assigned_card_is_released_and_a9_says_given_back`: the record has no holder, the card gets no new comment or label, and the A9 text equals the F§5 "given back" text for `impl-codex-1` and its short link;
  - `test_label_restricted_card_is_kept_and_a9_says_stays`;
  - `test_kept_card_released_after_label_removed_without_second_a9`;
  - `test_item_ticked_meanwhile_keeps_the_card`: the snapshot shows the card unrestricted, the live read shows it restricted;
  - `test_activation_race_leaves_the_record`: the record changes to `active` between the snapshot and the release;
  - `test_active_record_untouched_and_a9_says_begun`;
  - `test_cardless_instance_posts_a9_without_card_sentence`;
  - `test_a9_once_per_episode_across_cycles_and_a_restart`, using a new `Cycle` over the same files, with one more `failed_start` between the two cycles;
  - in `test_alerts.py`, `test_action_may_name_the_instance`: an action with `{instance}` is formatted with the alert's instance.
- [ ] Run the file and confirm the new tests fail.
- [ ] Add the messages:
  - `ALERT_START_FAILING`: "the agent of {instance} failed to start {count} times in a row: {reason}." Then `{card}` and "{type} takes no card in {phase} until {instance} starts its agent.";
  - `ALERT_START_FAILING_CARD_RELEASED`: "Card {short} was given back to the queue; ";
  - `ALERT_START_FAILING_CARD_KEPT`: "Card {short} stays with it because only {type} may take it; ";
  - `ALERT_START_FAILING_CARD_BEGUN`: "Card {short}, which it had begun, stays with it; ";
  - the `ALERT_TITLES` entry `start_failing: "Agent not starting"`;
  - the `ALERT_ACTIONS` entry: "Look at the screen of {subject} in its tmux session and fix what stops the agent; kankan keeps restarting it. Once fixed, `kankan instance recover {instance}` lets its agent type take cards again." In `alerts.post`, format actions with `subject=` and `instance=instance or ""` (the existing entries ignore the extra name). The dispatcher does not know the instance's tmux session name, so the text does not name it.

  Check that the assembled sentences match F§5 word for word. The phase name is the lower-case phase list name of workflow F§5.
- [ ] Implement `fall_back` as in T§3 and T§5:
  - per not-starting instance, handle each of its `assigned` records. Allowed set from the snapshot with `_allowed`. A soft record gets a live board read in Implementation and a live card read in other phases, then an episode-guarded `release_unsent`, and is logged as `assignment_released_not_starting`. A hard one is logged as `assignment_kept_not_starting` once per episode;
  - then, when `start_failures.reported != since`, stamp `reported` under the state lock and post the variant matching the instance's records.
  - Let the dispatch step see the released card in the same cycle by calling `cycle.refresh()` when something was released.
- [ ] Rerun `tests/test_start_fallback.py` and confirm it passes.

### Task 4: End to end, documentation and the commit

Files: `tests/test_start_fallback.py`, `docs/user-manual.md`, `aiknowledge/alerts.md`, `aiknowledge/workflow.md`, both feature specifications, `kankan/VERSION`.

- [ ] Add the integration test `test_never_ready_agent_falls_back_to_other_type`, using the existing tmux, fake-agent and fake-Trello fixtures (as in `test_launcher_process.py::test_dispatcher_starts_an_instance_that_activates_and_delivers`):
  - Codex scenario `{"start_screen": "unknown"}`, `start_timeout_seconds` lowered to about 2 in the test `agents.json`, `start_failure_threshold` 2;
  - the Codex type given first to `up` and Claude second, so the card goes to Codex first under the preference order;
  - the card ends activated by the Claude instance, the Codex instance is shown `blocked: agent not starting`, and exactly one A9 is posted.

  Mark it like the other tmux tests.
- [ ] Run it, then `.venv/bin/mypy`, then `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`. All must exit 0.
- [ ] Update the documentation:
  - the user manual's `Alerts` paragraph (about line 207), and the settings list if it enumerates `Agents` keys: what happens when an agent does not start, A9, and how to end the pause;
  - `aiknowledge/alerts.md`: add `start_failing` to the kinds;
  - `aiknowledge/workflow.md`: one line on the not-starting pause in dispatch.
- [ ] Remove "(not implemented)" from both feature specification titles. Do not consolidate them into `aispecs/v0.2/`: AGENTS.md reserves that for the user's request. Increment `kankan/VERSION`.
- [ ] Optionally, reproduce the original case live (developer manual §3.5): a Codex adapter whose start screen kankan cannot answer, then confirm the fallback to Claude and A9 on the real board.
- [ ] Check the documentation against the implementation and make one implementation commit, then push.

### Task 5: Address implementation review findings

Files involved include `dispatcher.py`, `instancestate.py`, `admin.py`, `launcher.py`, `supervisor.py`, `tests/test_start_fallback.py` and `tests/test_launcher_process.py`.

- [x] Reproduce a newly created implementer label between the cycle snapshot and release. In Implementation confirm the card against a live board view with current label names. Defer the decision when the view lacks an applied label. For other phases confirm the checklist with the existing live card read. Record both reads in the board requirements.
- [x] Reproduce `agent_ready` or `instance recover` clearing the streak while the dispatcher reads live board data. Recheck the same qualifying episode under the instance state lock inside the project-locked release transaction. Preserve the existing assignment and dispatcher lease checks.
- [x] Reproduce plain `instance recover` against a paused, given-up supervisor with the only slot in its phase. Use the existing process cleanup path for that supervisor, clear its give-up state, and verify a queued card can take the freed slot.
- [x] Simulate seven rapid failures with `start_failure_threshold = 7`. Keep A2 and distinguish startup failures in the launcher exit code. At the supervisor restart limit, let a qualifying startup streak reach the configured threshold before giving up. Cover ordinary launcher failures with the existing give-up test.
- [x] Increment `kankan/VERSION`, run the targeted tests, then run mypy and the full parallel suite.
