# Remove normalization mention — implementation plan

[Card ZV17hWs6](https://trello.com/c/ZV17hWs6) removes the `@mention` that kankan currently adds to normalization comments on cards without card members. Checked against `kankan-agents` at `57bf101` (`kankan/VERSION` `0.3.115`). The airesumer integration changed other passages in the workflow specifications and user manual. Apply the edits below to the named passages and preserve the surrounding updates.

## Scope and boundaries

- Normalization comments become routine comments: kankan posts them with plain `project.trello.comment_once` instead of prepending `notify.mention(...)`. This covers all three normalization comment sites:
  1. Ordinary normalization (`messages.NORMALIZED` in `kankan/normalize.py`).
  2. Fresh normalization after a destructive reset (`messages.NORMALIZED` in `kankan/normalization_controller.py`).
  3. The reset offer comment on a returning started card (`normalize.reset_offer_text(...)` in `kankan/normalization_controller.py`), which takes the place of `messages.NORMALIZED` for that stay and is already specified in [normalization-reset T§3](../aispecs/normalization-reset_spec_technical.md#3-setup-checked-command-and-preserve-path) as a `comment_once` post.
- `notify.ensure_members(project, card.id)` stays in `normalize.Normalizer.normalize` and `normalize.prepare_card`: when `add_card_members=yes`, normalizing a card that never had card members still adds the board's admins and normal members, and Trello notifies card members as usual.
- `normalize.notifying(project, card_id, text)` stays unchanged in `kankan/normalize.py`: `kankan/dispatcher.py` (`_label_reports`, `_branch_reports`) and `kankan/agentreports.py` (unavailable-agents report) still use it for error and stuck-card notifying comments, and `tests/test_agent_reports.py` monkeypatches it.
- Other notifying comments of [workflow F§14.1](../aispecs/workflow_spec_functional.md#141-kankans-account-and-notifications) are unchanged.
- [aispecs/kanban_requirements.md](../aispecs/kanban_requirements.md) does not change: no Trello endpoint or board behaviour requirement is added, changed or removed.

## Steps

1. **Remove mentions from normalization comments, update docstring, and raise the version.**
   - In [`kankan/normalize.py`](../kankan/normalize.py):
     - In `Normalizer.normalize`, replace `comment_notifying_once(project, card.id, messages.NORMALIZED, stay_op_id(card.id, stay))` with `project.trello.comment_once(card.id, messages.NORMALIZED, stay_op_id(card.id, stay))`.
     - Remove `comment_notifying_once` (confirming no other callers remain) and remove the now-unused `Comment` import from `kankan.trello`.
     - Keep `notifying` and `notify.ensure_members` unchanged.
   - In [`kankan/normalization_controller.py`](../kankan/normalization_controller.py):
     - In `_setup`, replace `normalize.comment_notifying_once(project, card.id, normalize.reset_offer_text(operation.data.get("integration_labels", [])), f"reset-offer-{operation.operation_id}")` with `project.trello.comment_once(card.id, normalize.reset_offer_text(operation.data.get("integration_labels", [])), f"reset-offer-{operation.operation_id}")`.
     - In `_complete` (`fresh_start=True`), replace `normalize.comment_notifying_once(project, card.id, messages.NORMALIZED, normalize.stay_op_id(card.id, operation.stay_id))` with `project.trello.comment_once(card.id, messages.NORMALIZED, normalize.stay_op_id(card.id, operation.stay_id))`.
   - In [`kankan/notify.py`](../kankan/notify.py):
     - In `ensure_members`'s docstring, qualify "the comment that follows falls back to a mention" to "a following notifying comment falls back to a mention" (since a failed add during normalization no longer falls back to a mention).
   - In [`kankan/VERSION`](../kankan/VERSION): raise the version above the tip of `kankan-agents` (at the checked tip, `0.3.115` → `0.3.116`).

2. **Update specifications and user documentation.**
   - [`aispecs/workflow_spec_functional.md`](../aispecs/workflow_spec_functional.md):
     - In §14.1 (`kankan's account and notifications`), remove "the comment that a card is normalized" from the list of notifying comments and note that normalization comments (including the reset offer) are routine comments that mention nobody.
     - In §17 (`Decisions taken in the grilling`), update the normalization row to state that its comment mentions nobody and record the amendment in the source column (`default, amended by card ZV17hWs6`).
   - [`aispecs/workflow_spec_technical.md`](../aispecs/workflow_spec_technical.md):
     - In §6 (`Normalization`, step 4), clarify that the normalization message is commented without a mention (plain `comment_once`).
   - [`aispecs/card-members_spec_functional.md`](../aispecs/card-members_spec_functional.md):
     - In §3 (`Who is notified`), remove "the comment that a card is normalized" from the notifying comments list and list normalization comments (including the reset offer) among routine comments.
     - In §4 (`Acceptance tests`, test 1), update the sentence so the normalization comment and claim comments mention nobody while the specification approval request still mentions the creator (keeping test 1's number and `tests/test_acceptance_index.py` mapping unchanged).
   - [`aispecs/card-members_spec_technical.md`](../aispecs/card-members_spec_technical.md):
     - In §3 ("Failures and cost", final sentence), remove `and normalize` from "as `blocks` and `normalize` already do" so it reads "as `blocks` already does", because normalization no longer runs mention reads.
   - [`docs/user-manual.md`](../docs/user-manual.md):
     - In §5.3 (`Who is notified`), remove "the comment that a card is normalized" from the list of comments that mention someone and include normalization comments (including the reset offer) among routine comments that mention nobody.

3. **Update and extend tests.**
   - [`tests/test_normalize.py`](../tests/test_normalize.py):
     - In `test_normalization_steps_and_stays`, add the `monkeypatch` fixture and assert for both `add=False` and `add=True` that `notify.mention` is never called during normalization, that the normalization comment starts with `messages.NORMALIZED` and contains no `@` mention (while keeping the existing card-members assertion `(member["id"] in card["idMembers"]) is add`), and that the second stay's normalization comment also contains no `@` mention.
   - [`tests/test_normalization_reset.py`](../tests/test_normalization_reset.py):
     - In `test_authorized_reset_restores_defaults_and_removes_comments`, assert right after `offer(...)` (before authorization/cleanup deletes all comments) that the reset offer comment contains no `@` mention, and assert after the reset settles that the fresh `this card is normalized` comment starts with `messages.NORMALIZED` and contains no `@` mention.
     - In `test_preserve_offer_names_removed_integration_label`, assert that the reset offer comment (with the removed integration label note) contains no `@` mention.

4. **Verify.**
   - Ensure the worktree's own `.venv` exists ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)).
   - Run `.venv/bin/mypy` and confirm exit code 0.
   - Run the focused test suite covering normalization, reset, preserved `notifying` callers in dispatcher and agent reports, and acceptance index:
     `.venv/bin/python -m pytest -q tests/test_normalize.py tests/test_normalization_reset.py tests/test_dispatcher_cycle.py tests/test_agent_reports.py tests/test_acceptance_index.py`
   - Commit the changes and then run `python3 -I kankan.tune/check-version.py kankan-agents` (which checks committed `HEAD` against `kankan-agents`) and confirm exit code 0.
   - Re-read `kankan task --json` after committing the implementation to get the test policy for the code diff. The plan-only diff has policy `none`. With `skip full test suite and kankan verify` ticked, the implementation is expected to take focused tests through a partner.

## Affected files

- `aispecs/card-members_spec_functional.md`
- `aispecs/card-members_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/normalization_controller.py`
- `kankan/normalize.py`
- `kankan/notify.py`
- `tests/test_normalization_reset.py`
- `tests/test_normalize.py`
