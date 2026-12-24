# Card members only when asked for — implementation plan

Implements [card-members F](../aispecs/card-members_spec_functional.md) and [card-members T](../aispecs/card-members_spec_technical.md). Each step starts with its tests. Commit once at the end, with the version incremented.

Checked against `kankan-agents` at version 0.3.1, merged into the card branch. The [global pause](../aispecs/global-pause_spec_technical.md) integrated meanwhile adds the `Global Commands` card to the `kankan` list and relies on `ensure_list_members` for its card members: it is one of "the other cards of the `kankan` list", so it gets none, and no code of its own changes.

## Step 1: the setting

- `kankan/tune.py`: the row `add_card_members` in `Board` after `list_prefix` (T§1). `kankan/messages.py`: its text in `TUNE_DESCRIPTIONS`, saying that it concerns the cards in the workflow lists and that without it only comments that need the user mention someone.
- `kankan.tune/config.properties`: the description and default lines of the new key, as `doctor` writes them, without a value.
- `docs/user-manual.md`: regenerate the table between `BEGIN/END CONFIG REFERENCE` with `config_reference_rows()` of `tests/test_acceptance_index.py`.
- Tests: `tests/test_tune_settings.py` (43 other rows, the default, `true` reported and read as `no`).

## Step 2: who gets card members

- `kankan/notify.py`: the check of the setting and `always` in `ensure_members`; the module's docstring (T§2).
- `kankan/boardsettings.py`: `ensure_list_members` becomes `ensure_alerts_members`; its call in `_judge` and the comment there; the loop of `drain_actions` removed. `kankan/settings_setup.py`: the renamed call, and `always=True` in `ensure_alerts_card`.
- `kankan/login.py`, `kankan/controlcards.py`: the calls removed, with the docstring of `ensure_card` and any import left unused. `kankan/boardconfig.py`: the comment on `members_done`.
- Tests with `add_card_members=True` where they expect card members: `tests/test_notify.py` (its fixture), `tests/test_normalize.py`, `tests/test_launcher_activation.py`, `tests/test_dispatcher_cycle.py`. New cases in the same files with the setting off: nobody added, and the claim comment still posted. In `tests/test_launcher_activation.py`, the change from off to on to off on one open project (T§5, F§4 test 10).
- New tests on the `kankan` list with both values: `tests/test_init.py` (`Alerts` against the setting cards, `Global Commands` and `Instructions`), `tests/test_phase_settings.py` (a settings poll gives card members to `Alerts` only, retries after a failure and drops old `members_done` IDs), `tests/test_login.py`, `tests/test_controlcards.py`. `tests/test_alerts.py` must pass unchanged.

## Step 3: mentions

- `kankan/notify.py`: `with_mention`, with the cutting function shared with `agentcmds.fit`. `kankan/agentcmds.py`, `kankan/blocks.py`: use it in place of `_with_mention` and `fit(_with_mention(…))` (T§3).
- `kankan/labels.py`: `set_label` adds the mention to its comment, keyword `mention`. `kankan/dispatcher.py` (two calls) and `kankan/agentreports.py`: `mention=False`.
- `kankan/integrate.py`: `_return_card` for the move to `Blocked`, and `publish`. `kankan/login.py`: `post`, `card_step` and `end_attempt`.
- Tests: `tests/test_notify.py`, `tests/test_labels.py`, `tests/test_integrate.py` (first and third failure, a long summary, a failed push), `tests/test_login.py` (logged out, expiring, attempt failed and expired mention the admins; link, replies and recovery do not), `tests/test_agentcmds.py` (a question longer than a comment keeps its mention), `tests/test_launcher_delivery.py`, `tests/test_start_fallback.py` and `tests/test_limits.py` (failed delivery, failed start, inactivity), `tests/test_agent_reports.py` and `tests/test_dispatcher_cycle.py` (exactly one mention).
- Correct any existing test that compares the whole text of one of these comments. Do not turn the setting on just to keep such a test passing.

## Step 4: specifications and documents

- Drop "(not implemented)" from both `card-members` titles.
- `aispecs/workflow_spec_functional.md`: §14.1 (the setting, the exception of `Alerts`, the notifying comments added), §9.8.5 (the control card has no card members), test 23 of §15, and the normalization row of the decisions. §5.1 refers to §14.1 and stays.
- `aispecs/card-members_spec_functional.md` §2: `Global Commands` among the other cards of the `kankan` list. `aispecs/global-pause_spec_technical.md`, the paragraph on the card's creation: the card gets no card members.
- `aispecs/workflow_spec_technical.md`: §20.1 and the control card's **Existence** paragraph in §15.6.
- `aispecs/workflowagents_spec_functional.md`: §8, and the comments on an invalid setting card (§4) and on an unrecognized screen (§5), which say they notify "the card's members": they notify as workflow F§14.1 says. The refusal of a type that is no longer free, in `aispecs/devin-harness_spec_functional.md`, likewise. Also `aispecs/workflowagents_spec_technical.md` §8 (the `Login` card is not given card members).
- `aispecs/workflowops_spec_technical.md` §2.5: the row. `aispecs/kanban_requirements.md`: B6, M3, M8, M9 (T§4).
- `docs/user-manual.md` §5.3: who is notified, the setting, and how to follow a card without it. `docs/developer-manual.md`, the passages on the test board's notifications: in the live run the board's admin is mentioned, since the bot creates the cards, and is not added to them.
- `aiknowledge/trello.md` (the paragraph on notifications) and `aiknowledge/boardsettings.md` (`members_done`).
- `tests/test_acceptance_index.py`: `card-members` in `ACCEPTANCE` (11 numbers) and in `SECTIONS` (4).

## Step 5: checks

- Increment `kankan/VERSION` (0.3.2).
- In the worktree's own `.venv`: `.venv/bin/mypy` exits 0, and the full suite passes as the task's `workflow.tests` and `workflow.suite_warden` say.
- `rg -n 'ensure_list_members|_with_mention' kankan tests aispecs aiknowledge` finds nothing outside `aispecs/card-members_spec_technical.md`.

## Affected files

- `kankan/tune.py`
- `kankan/messages.py`
- `kankan/notify.py`
- `kankan/trello.py`
- `kankan/boardsettings.py`
- `kankan/boardconfig.py`
- `kankan/settings_setup.py`
- `kankan/login.py`
- `kankan/controlcards.py`
- `kankan/agentcmds.py`
- `kankan/blocks.py`
- `kankan/labels.py`
- `kankan/dispatcher.py`
- `kankan/agentreports.py`
- `kankan/integrate.py`
- `kankan/VERSION`
- `kankan.tune/config.properties`
- `tests/test_tune_settings.py`
- `tests/test_notify.py`
- `tests/test_normalize.py`
- `tests/test_launcher_activation.py`
- `tests/test_launcher_delivery.py`
- `tests/test_dispatcher_cycle.py`
- `tests/test_init.py`
- `tests/test_phase_settings.py`
- `tests/test_login.py`
- `tests/test_controlcards.py`
- `tests/test_labels.py`
- `tests/test_integrate.py`
- `tests/test_agentcmds.py`
- `tests/test_limits.py`
- `tests/test_start_fallback.py`
- `tests/test_agent_reports.py`
- `tests/test_qa_answer.py`
- `tests/test_convergence.py`
- `tests/test_launcher_resume.py`
- `tests/test_question_cards.py`
- `tests/test_acceptance_index.py`
- `aispecs/card-members_spec_functional.md`
- `aispecs/card-members_spec_technical.md`
- `aispecs/devin-harness_spec_functional.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/global-pause_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowops_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `docs/user-manual.md`
- `docs/developer-manual.md`
- `aiknowledge/trello.md`
- `aiknowledge/boardsettings.md`
- `aiplans/card-members_plan.md`
