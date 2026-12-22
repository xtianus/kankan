# Confirmation of setting choices — technical specification

Implements [setting-confirmation F§§2–4](setting-confirmation_spec_functional.md#2-the-confirmation-comment). Extends [agents T§3.2](workflowagents_spec_technical.md#32-reading-and-judging), [setting-tree T§3](setting-tree_spec_technical.md#3-judgement) and [setting-tree T§5](setting-tree_spec_technical.md#5-help-text).

## 1. Evidence for a judgement

The evidence is the card's own history of check-item state changes ([M11](kanban_requirements.md)). A checklist fingerprint misses a round trip, `dateLastActivity` also moves for comments and labels, and the fast-poll read (M13) can be disabled, expires during downtime and runs after the judgement.

`TrelloClient.check_item_history(card_id, since)`, with its live `BoardReader` delegate, returns every `updateCheckItemStateOnCard` action from the date `since` inclusive, newest first. It asks for one millisecond before `since`, because Trello's bound is exclusive. It reads pages of 1000 and continues with `before` set one millisecond after the oldest date of the page, so that actions with the same date are not lost, and drops repeated IDs. A malformed answer or a page that brings nothing new is a `TRELLO_ERROR`: a history is complete or unknown, never partial. `check_item_actions` and its callers do not change.

`boardsettings.apply_read`, when it writes, collects the evidence before it takes the project lock, for each open setting card that has a cursor (§2), is settled (`boardconfig.settled_activity`) and has a `last_activity` other than the one last covered. This holds for `poll`, `refresh` and both reads of a construction. A preview (`write=False`) makes no request. The evidence is the list of actions of members other than kankan's account (`notify.kankan_member_id`), each with its ID, date and `data.checklist.id`, or "unknown" when the read failed. An action without a checklist ID still counts as the user's: only `replaced` (§2) cannot apply to it. A failure is logged (`settings_history_failed`) and never stops the ordinary judgement.

Dates of actions and of `dateLastActivity` are never compared with each other: they differ by some milliseconds in either direction. An action less than 10 seconds older than the read's response `Date`, or newer than it, makes the card unsettled for this judgement. This covers a tick made between a cached read of the cards and the read of the history.

## 2. State

`SettingsState.cards[<id>].confirm` holds:

- `key`: the card key it belongs to;
- `since` and `seen`: the cursor, which is the date up to which the user's actions were answered and the IDs of the answered actions with exactly that date;
- `covered`: the `last_activity` of the last judgement made with a known history;
- `replaced`: per checklist ID, the activity left by kankan's last replacement of its path (§3).

A malformed record is dropped, which only starts a new baseline.

**Baseline.** A card without a `confirm` record, or with one of another key, gets `since` from the response `Date` of the first trusted read, settled or not, so an upgrade answers no earlier edit. A card kankan creates gets it from its creation. The record is dropped when the card leaves the list or is closed.

**The cursor advances only when the user's actions are answered.** An action is outstanding when it is later than `since`, or has that date and is not in `seen`, and is not covered by `replaced`. Actions that leave a choice in progress stay outstanding without being stored: they are read again when the card's activity changes. The filter runs under the project lock against the current cursor, so two concurrent readers never answer the same action twice.

When the history is unknown, `covered` stays, so the next read tries again also when the card did not change. When that judgement is answered by another comment (§3), the cursor moves to the response `Date`, so the later history does not confirm it a second time.

## 3. Evaluation and feedback

`boardconfig.evaluate` takes the evidence as an optional argument and stays free of I/O. For each settled card key, after the ordinary judgement and also when the fingerprint is the same as before (with the saved `invalid` and `progress`):

| Result of the judgement | Outstanding actions |
|---|---|
| structural problems, also a duplicate card | answered, no comment added |
| "applied" or "fixed" | answered, no comment added |
| no value changed, a checklist in progress | stay outstanding |
| no value changed, none in progress | answered with one "unchanged" comment, when there is at least one |

- The op-id of the comment is the fingerprint of the card ID, `unchanged` and the sorted IDs of the outstanding actions: a second identical round trip has its own comment and a replay after a crash does not.
- The comment lists the values in force in the `pos` order of the card's checklists.
- `SettingsAction.mention` is false for it, so `_drain_one` mentions nobody, also while a model check or a cost refusal keeps the card in `Error`. It touches no label.
- A rejected model check (`probes`) stays while its type is in force, also while its harness is a choice in progress. Before, the untick dropped it.

**Replacements by kankan.** When `_tick` or `_sync_checklist` writes the path of a target (seeds, withdrawn types, moved paths), `record_tree` stores in `replaced` the activity it reads back after the writes. The user's actions on that checklist up to then are no longer outstanding. Layout-only writes, such as those of the tree step, and the flat conversion store nothing.

**Help.** `settings_setup._help` appends `SETTINGS_HELP_CONFIRM` once to the help of every setting card, before the Devin line.

## 4. Accepted limitations

- A user's tick on a checklist during the few seconds in which kankan replaces its path gets no "unchanged" comment.
- A crash, or a stall of more than 10 seconds, between that replacement and `record_tree` can leave one "unchanged" comment for ticks made before it.
- An edit of an existing card before the first read after the upgrade is not confirmed.
- While Trello refuses the history, each read of the list repeats the request for the cards whose activity changed, without a longer pause.

## 5. Verification

The [functional acceptance tests](setting-confirmation_spec_functional.md#4-acceptance-tests) map to fake-board tests listed in `tests/test_acceptance_index.py`. Pure evaluation tests cover identical fingerprints, repeated round trips, equal dates, progress on another checklist, answered and unknown evidence, baseline, duplicate cards, probes and costs. Board tests cover a crash after posting, history failure and recovery, a comment by the user, seeds and withdrawals with outstanding ticks, disabled fast polling and silence over two settled reads. The live test `test_live_check_item_history_of_a_card` checks M11 on the test board.
