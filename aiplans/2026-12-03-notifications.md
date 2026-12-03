# Plan: notifications through card members

Specification: [functional](../aispecs/notifications_spec_functional.md), [technical](../aispecs/notifications_spec_technical.md).

1. Trello client: `Card.member_ids` decoded from `idMembers`; `idMembers` in `_CARD_PARAMS`; `add_card_member` (write effect on the card, "already on the card" is success); `card_member_history`. Board reader: `member_history`, live.
2. `notify`: `members`, `had_members`, `ensure_members`, and the three-case `mention` with fallback to the recipients on any read error (technical §2).
3. Moments: `workflow.claim_impl` before the lock; `qa.claim` after the transaction; `cardsections_feedback` before the mention of a pending comment; `boardsettings.ensure_list_members` with `members_done` in `SettingsState`, called by `poll` (before `drain_actions`) and by `settings_setup.ensure`.
4. `doctor` notifications text; `kanban_requirements.md`; `aiknowledge/trello.md`; user manual if it describes mentions.
5. Fake Trello: card members, add/remove routes with Trello's 400 answers, member actions. Tests in `tests/test_notify_members.py`; adjust tests that expect a mention after an implementation claim.
6. mypy, full suite, `kankan/VERSION`, drop "(not implemented)" from the feature files and update `AGENTS.md`.
