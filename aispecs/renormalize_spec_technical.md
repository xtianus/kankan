# Normalizing a card again — technical specification

Implements the [functional specification](renormalize_spec_functional.md) (`F§`). Changes [workflow T§6](workflow_spec_technical.md#6-normalization) (Normalized, Each poll, Stays). The code is `kankan/normalize.py`, run by the dispatcher.

**Boxes of earlier versions.** The `only use <harness> for <phase>` boxes of older cards are boxes already on the card: they stay with their ticks. They are not a former name of the `do not use` boxes, whose meaning is the opposite, and must not be added to `checklists.FORMER_NAMES`.

## 1. When a card is normalized

**Implements F§2, F§4.** `normalization.json` has one entry for each card kankan has seen in `Normalization`, removed when kankan routes the card out (`route`) or sees it elsewhere, also while normalization is paused because the list is archived or missing; in that case a card absent from the board read keeps its entry, because the read may leave out the cards of an archived list. The entry, not the title, tells the current stay from an earlier one. A card is normalized when both hold:

- its effective title starts with `✅ ` (`Normalizer._normalized`, as today);
- its entry has `commented` true, which is written after the last step.

A new method of `Normalizer` makes this check, and takes the place of the check of the title alone in two places: `_one`, which decides between waiting, routing and normalizing, and the check of the live card at the start of `normalize`. `route` and `_strip_outside` keep the check of the title: `route` is reached only from `_one`.

The steps of `normalize` and their order do not change. Each one already leaves alone what is there: the label, each box, the members, the title (`mutate_workflow_title` writes nothing when the title does not change) and the comment. An interruption, or a refused request, at any step leaves `commented` false, so the next poll runs the steps again without adding anything twice (F§6 test 9). The card members are the exception, as today: `notify.ensure_members` only logs a refusal, and the card is normalized without them. For a card that comes back with `✅ `, the mark no longer comes last, and only the entry shows that the work is complete. Nothing else depends on the mark meaning that the work is complete: `kankan init` reads it in `Normalization` only to tell it from the prefix of an instance.

`commented` false with a `✅ ` title also exists today, when the comment failed after the title was written. Such a card now gets its comment at the next poll.

**After an update** (F§4). The entries of the earlier version are read as they are. A card normalized in its current stay has an entry with `commented` true and is left alone. A card that had come back with `✅ ` has no entry and is normalized. An entry with `commented` false, of either version, means that the work is not complete: the card is normalized with the identifier the entry has.

## 2. The identifier of a stay

**Implements F§2 step 4.** The comment is posted with `comment_once` under the op-id `normalized-<cardId>-<stay>`. The stay is a counter kept in the card's record. A card without a record, such as one that returns from `Done` or from a list of the user, starts again from 1, and `comment_once` finds the comment of the first stay and posts nothing.

`_stay` instead gives a new entry a random identifier (`secrets.token_hex(4)`), saved in `normalization.json` before the first write to the board, as today. A repeated attempt in the same stay finds the identifier in the entry, so it finds its own comment. An entry of the earlier version keeps its number until the card leaves: both forms are accepted.

`Record.normalization_stay` has no other use and is removed, with the ref transaction in `_stay`. `Record.from_blob` ignores unknown keys, so records that still have the field are read normally and lose it at their next change.

That transaction also checked the dispatcher's lease, only for a card with a record and once for each stay. The check is not replaced: `dispatcher.lock` keeps a second dispatcher of the clone from running, the board writes of normalization run under the project lock and can be repeated without harm, and `route`, which changes the record, still verifies the lease in its transition.

## 3. The ticks of the added boxes

**Implements F§3.** `checklists.ensure_items` adds only the boxes the card lacks, with the tick it is given, and never writes to an existing one. It does not change.

`normalize.wanted_items` takes the tick of each fixed box from `checklists.option(card, item, settings)` instead of `settings.workflow_default(item)`. For a missing box, `option` answers with the tick of the box under its former name, when the card has it, and otherwise with the workflow default. Adding a box therefore never changes the value of an option. For a box already on the card, the answer is not used. `skip analysis phase` and `skip review phase` stay ticked on merge requests, and the agent boxes stay unticked.

## 4. Known limitations

- A move out of `Normalization` and back between two board reads, or while the dispatcher is stopped, leaves the entry in place (F§5). Finding it would need the card's move history at every poll.
- While Trello refuses the comment, the card is not normalized: `HOLD` is added again if the user removes it.
- If `normalization.json` is lost or malformed, `load` returns no entries and every card in the list is normalized once more (F§5).

## 5. Board contract

No endpoint and no new board behaviour: [`kanban_requirements.md`](kanban_requirements.md) does not change. A new stay costs the same requests as a first normalization, less the boxes already there.

## 6. Test strategy

In `tests/test_normalize.py`, on the fake board, with whole dispatcher cycles:

- F§6 tests 1 and 2: a card that goes to a list of the user and back with `✅ `, with and without `HOLD`, up to the routing when `HOLD` is removed;
- test 3: a card that comes back with `✅ ` after the defaults changed in both directions, with unchanged ticks;
- test 4: returns from a phase list, from `Done` without a record, and from a list of the user without `✅ `, each with a second comment;
- test 5: a card normalized under the earlier rule returns with missing harness exclusions and `✅ ` ([disabled-harness-normalization T§3](disabled-harness-normalization_spec_technical.md#3-verification));
- test 6: a new card whose title already has `✅ `, with ticked boxes;
- test 7: the former box ticked and unticked, against the opposite default;
- test 8: a card waiting with a deleted box, over more than one poll, then without `✅ `;
- test 9: a refused request at the label, at a box in the middle of the list and at the comment, on a card that comes back with `✅ ` and lacks `HOLD` and some boxes. Each case checks that the refused request was made. The title is not among them, since a title that has the mark is not written.

Also a card that comes back right after kankan routed it, before another board read, and one seen elsewhere while the list is archived (§1). Also a merge request that comes back with `✅ ` and without its `skip analysis phase` box, which is added ticked, while its `skip review phase` box, unticked by the user, stays unticked (F§3). Also an entry of the earlier version (`{"stay": 1, "commented": true}`) with a `✅ ` title, which is left alone, and the same title without an entry, which is normalized (F§4).

`tests/test_records.py` loses the removed field, and a record that still has it is read (this passes before the change too). The nine acceptance tests are registered in `tests/test_acceptance_index.py` under `renormalize`, section 6.

## 7. Changes to the current specification

- [Workflow F§3](workflow_spec_functional.md#3-glossary), "Normalized card": prepared in its current stay.
- [Workflow F§5.1](workflow_spec_functional.md#51-normalization): every card that enters is normalized; a box added to a card that has it under a former name takes its tick; the paragraphs on the comment, on later changes, "Prefix removed by hand" and "A card removed from `HOLD` before it is normalized" follow F§2 to F§4, with a link to them.
- [Workflow T§6](workflow_spec_technical.md#6-normalization): "Normalized", steps 2 to 4 of "Each poll", "A `HOLD` removed before normalization" and "Stays" follow §1 to §3.
- [Strong-weak F§3](strong-weak_spec_functional.md#3-the-workflow-item) and [T§4](strong-weak_spec_technical.md#4-the-workflow-item-and-the-task): normalization adds the new name with the tick of the former one.
- [Partner-tests T§2](partner-tests_spec_technical.md#2-the-workflow-items): a card that comes back gets the missing items also with the `✅ ` prefix; a card normalized in its current stay is left alone.
