# Re-ticking a withdrawn combination (not implemented) — technical specification

**Companion:** [`retick_spec_functional.md`](retick_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

## 1. Where

`settings_setup` (`init` and online fixing `doctor`), in the per-checklist synchronization of an existing card, under the construction lock and with the card recorded as under construction, so that the evaluation skips it meanwhile ([technical §21.3](spec_technical.md#213-model-and-effort), "Creating and synchronizing"). New checklists and cards being created are unchanged: they already get the value in force ticked.

## 2. Deciding

For an existing checklist of type `t` on the card of role `r`, from the checklist as read at the start of the synchronization:
- `withdrawn`: ticked items whose collapsed name (`boardconfig.item_name`) is not among the adapter's combinations;
- `kept`: ticked items whose collapsed name is among them.

The re-tick applies when `withdrawn` is not empty and `kept` is empty. The target is `values[t]`, the value in force already computed for the card (`boardconfig._values`: last valid value, else seed), when `combinations(adapter)` lists it; otherwise the seed of `t` and `r` (`adapter.seed[r]`), which the seed validation guarantees is listed once the seed question has run. No target (no seed, which the seed question prevents before any card is touched) means no re-tick.

## 3. Order of the writes

Tick first, delete afterwards, so that every step is repeatable without new state:
1. tick the target: if the checklist has an item with the target's collapsed name, set its state to `complete` (`PUT /1/cards/{card}/checkItem/{item}` with `state=complete`, new use of C8); otherwise create it ticked at its adapter position (C8, as for a new checklist);
2. delete the `withdrawn` items (C8), as today;
3. the usual item creation and moves follow; the target is no longer created unticked by them.

A crash after step 1 leaves the withdrawn item and the target both ticked; the next `doctor` finds `kept` not empty, ticks nothing and deletes the withdrawn item (F§5 test 6). A target item ticked by a lost response is found by name like any item.

## 4. Message and comment

`messages.SETTINGS_RETICKED` (value in force) and `messages.SETTINGS_RETICKED_SEED` (seed, with its source file from `adapter.seed_sources`), texts of F§3, one per replaced tick: `doctor` prints it (and adds it to its reports) and posts it on the card with `comment_once`, op-id derived from card, checklist and withdrawn item IDs, so a repeated `doctor` does not post it twice. The comment is not a settings error comment: no mention, and it is not pruned as one.

## 5. Evaluation

No change. The final `apply_read` of `settings_setup` judges the card like any edit: valid with the target ticked; equal to the last valid value (first case, no "applied" comment, no restart) or a new value (seed case, "applied: … → …", planned restarts as for a user tick, [technical §21.3](spec_technical.md#213-model-and-effort)). `Error` owned by the board settings is removed as for any card that becomes valid.

A user ticking an item of the same checklist between `doctor`'s read and its tick produces two ticks; the card is invalid with the usual comment until the user removes one. This race is accepted.

## 6. Requirements

The implementation commit revises C8 in [`kanban_requirements.md`](kanban_requirements.md): kankan also ticks an existing item, `PUT /1/cards/{id}/checkItem/{idCheckItem}` (`state`), besides moving it (`pos`).

## 7. Changes to the main specification

- **[§21.3 Model and effort](spec_technical.md#213-model-and-effort), "Creating and synchronizing":** after "delete items no longer listed", add the re-tick of §2–§3 (tick the value in force, or the seed when the value in force is not listed, before deleting, only when every ticked item of the checklist is withdrawn), and its message (§4).
- **[§21.3](spec_technical.md#213-model-and-effort), "Checklist value":** "A ticked combination that the adapter no longer lists makes the card invalid, and the last valid value (possibly that same combination) stays in force" gains "until the next online fixing `doctor` re-ticks it (§2)".
- **[§21.5 Tests](spec_technical.md#215-tests), fake Trello server:** add the re-tick cases of F§5, the state `PUT` served by the fake server, the comment op-id deduplication across two `doctor` runs, and a crash between tick and deletion.
