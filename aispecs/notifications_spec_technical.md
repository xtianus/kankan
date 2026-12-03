# Notifications through card members — technical specification

**Companion:** [`notifications_spec_functional.md`](notifications_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

## 1. Trello behaviour relied on

Observed on the live test board on 2026-12-03 (bot account as a normal member, the user as admin):

- `POST /1/cards/{id}/idMembers` with `value=<member id>` adds one member and returns the card's members; adding a member already on the card answers 400 "member is already on the card"; a member not on the board answers 400 "member not found".
- `DELETE /1/cards/{id}/idMembers/{member}` removes one; a second removal answers 400 "member is not on the card".
- Every addition and removal leaves an action on the card, `addMemberToCard` or `removeMemberFromCard`, whose `data.idMember` is the member added or removed; a card created with members (`idMembers` in the create) has an `addMemberToCard` action too. `GET /1/cards/{id}/actions?filter=addMemberToCard,removeMemberFromCard` reads them.
- `idMembers` is a card field of C1 (`GET /1/cards/{id}`) and of the nested board read.
- Not observed by the probe, relied on as documented Trello behaviour: Trello notifies a card's members about comments by others (M8 in the requirements). Outstanding check: on the live test board, confirm by hand that a comment by kankan's account on a card whose member is the user reaches the user as a notification.

## 2. Module `notify`

All decisions live in [`kankan/notify.py`](../kankan/notify.py); the callers keep calling `notify.mention` and handling `''`, so no mention site changes.

- **`members(project, card_id) -> list[str] | None`:** the card's member IDs other than kankan's account, from one live card read (C1, `idMembers` added to `_CARD_PARAMS`). `None` when the card is gone. A payload without `idMembers` raises `TRELLO_ERROR`: a missing field never reads as "no members".
- **`had_members(project, card_id) -> bool`:** whether the card's member actions (`BoardReader.member_history`, always live, never stored) name any member other than kankan's account.
- **`ensure_members(project, card_id) -> bool`:** F§3. With members, or without members but with member history: nothing is written. Otherwise each board member of type `admin` or `normal` other than kankan's account (`BoardReader.members`, cached up to `poll_seconds`) is added with `TrelloClient.add_card_member`, one request each, every one tried even after a refusal (`card_member_failed`); "already on the card" is success. Logs `card_members_added`. Returns True when nothing more is due (members present, history found, or all added); False when a read failed (`card_members_failed`) or a member was refused; the caller goes on. A member refused while others were added is not added later: the card has members.
- **`mention(project, card_id)`:** F§4. Reads `members`: some → `''`; none and `had_members` → `''`, logging `mention_silenced`; otherwise the existing recipients (creator, or the admins other than kankan). A failing read (members or history) falls back to the recipients: an error never silences a notification.

## 3. Moments (F§3)

1. **Implementation claim** ([`workflow`](../kankan/workflow.py)'s claim loop): `ensure_members` for a `Backlog` choice right before the loop takes the project lock, under which `claim_impl` runs and posts the "started implementing" comment; the network writes stay outside the lock (the Q&A lock-bound test, F§22.8 9 of the main specification, measures it). A claim that then fails (ref changed, `HOLD`, invalid headings) leaves the members: harmless.
2. **Q&A claim** ([`qa.claim`](../kankan/qa.py)): `ensure_members` after the claim's transaction, outside the lock, before the seat task is stored; the agent's first answer comes later. A takeover after a restart (`qa.take_over`) is not a new conversation and adds nothing.
3. **Invalid agent headings** ([`cardsections_feedback`](../kankan/cardsections_feedback.py)): when a pending `comment` action is performed and not yet posted, `ensure_members` runs before the mention is read, outside the lock, with the other reads.
4. **`kankan` list** ([`boardsettings.ensure_list_members`](../kankan/boardsettings.py)): every open card of a settings read not yet in `members_done` of `board-settings.json` gets `ensure_members`; on True its ID is added to `members_done` under the project lock (a failure retries at the next read). Called by `boardsettings.poll` after each read, and by `settings_setup.ensure` (`init`, `doctor`) on its final read, after the setting cards and the `Instructions` card are created. IDs of cards that left the list are dropped from `members_done` at each read. Because `drain_actions` has several callers (the claim path, the launchers, `doctor`), it also calls `ensure_members` for the card of every pending `comment` action before performing the actions, outside the project lock, so an invalid-setting comment never gets a mention because another caller drained first.

## 4. Trello client and board reader

- `TrelloClient.add_card_member(card_id, member_id)`: `POST /1/cards/{id}/idMembers`, write effect on the card (`@_reports("card")`); 400 "member is already on the card" is success.
- `TrelloClient.card_member_history(card_id) -> list[str]`: the `idMember` of every `addMemberToCard`/`removeMemberFromCard` action of the card (pages of 1,000, using the oldest action ID as the exclusive `before` cursor).
- `BoardReader.member_history(card_id)`: delegates to the client, never stored.
- `Card.member_ids: Optional[List[str]]`: `idMembers` of the payload, `None` when the payload lacks it (older cached payloads, the nested board read, which does not request it).

## 5. Other changes

- `doctor`'s "notifications" check says that kankan notifies each card's members and mentions the creator or the admins only on cards that never had members.
- [`aispecs/kanban_requirements.md`](kanban_requirements.md): C1 reads `idMembers`; new requirements for adding a card member, reading a card's member actions and the board behaviour "a card's members are notified of others' comments"; M3 is the fallback.

## 6. Tests

The fake Trello server stores `idMembers` per card, serves `POST`/`DELETE /cards/{id}/idMembers` with Trello's 400 answers, records `addMemberToCard`/`removeMemberFromCard` actions and serves them through the card actions read; its board memberships gain observers when a test adds them.

`tests/test_notify_members.py`: members added to a card without members (observers and kankan excluded) and no mention afterwards; a card with one member kept as it is; members removed by the user → no members added again and no mention; kankan as the only member counts as none; the add failing → the mention falls back to the creator; a failing history read → mention; one refused member does not stop the others; invalid headings add members before the comment; `kankan` list cards get members once (recorded), with a failure retried at the next read and cards that left the list forgotten; a setting-card comment drained first by another caller has members and no mention. The moments are covered where they run: `test_ask` (implementation claim: the owner is the card's member, the question has no mention), `test_qa_answer` (Q&A claim), `test_init` (`kankan` list cards created by `init`).
