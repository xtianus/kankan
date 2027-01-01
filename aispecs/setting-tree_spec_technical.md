# Setting cards as choice trees — technical specification

Implements [setting-tree F§1–§9](setting-tree_spec_functional.md). It changes [agents T§2.2](workflowagents_spec_technical.md#22-keys) (adapter validation), [agents T§3.1–§3.4](workflowagents_spec_technical.md#3-phase-setting-cards) (items, judgement, construction, seeds), [agents T§3.6](workflowagents_spec_technical.md#36-model-checks) (withdrawn combinations) and [ops T§9.1](workflowops_spec_technical.md#91-kankan-status) (`kankan status`). It builds on the fast-poll window ([fast-poll T§1–§7](fast-poll_spec_technical.md), card `7XnIwKPz`, implemented first).

- New: `kankan/settingtree.py`, a pure module with no I/O.
- Changed: `boardconfig.py`, `boardsettings.py`, `settings_setup.py`, `adapters.py`, `diag.py`, `messages.py`.

## 1. The tree of a harness

**Implements F§2.** `settingtree.Tree.of(offered)` builds the tree of one checklist from the `offered` type names of its `CardSpec` (`boardconfig.CardSpec.harnesses[harness]`, already in the adapter's order). Each name is split with the regex of [agents T§2.3](workflowagents_spec_technical.md#23-types) into family, version digits, variant and effort. The tree keeps the order of first appearance at every level, so the adapter's order carries over without a separate sort.

- `Tree.options(path)` gives the options of the next **shown** level after `path`. Starting from `path`, it descends the levels family → version → variant → effort. A level whose options, among the offered types that match `path` and the levels chosen automatically so far, have a single value is chosen automatically and skipped. The first level with two or more values is returned, with its name. The result is `None` when the remaining levels identify one type.
- The variant level of a version whose models all have an empty variant is a single value (`""`) and is always skipped. When a version mixes an empty variant with others, the empty variant is shown as the item `base` (`settingtree.BASE`).
- `Tree.complete(path)` gives the type name when `options(path)` is `None`, otherwise `None`. `Tree.path_of(type_name)` gives the shown path of a type: its values at the levels that are not chosen automatically.
- A path is a tuple of `(level, value)` pairs. Only the values are item names, so a value never contains `-`. That is what tells tree items from the full-type items of the earlier layout ([§6](#6-existing-boards)).

`adapters.py` refuses a model whose variant is `base` (the reserved item), with the message of the other variant checks. The shipped lists have none.

## 2. Reading a checklist

**Implements F§3, F§4, F§6.** `settingtree.read(tree, items, harness, in_use)` takes the checklist's items as `(name, ticked, pos)`, sorts them by position and normalizes each name with `boardconfig.item_name`. It reads the switch first: an unticked one gives the kind `disabled`, and the rules below apply to the other items only when it is ticked ([harness-enable T§2](harness-enable_spec_technical.md#2-the-switch-in-the-choice-tree)). It returns a `TreeRead`:

- `kind`:
  - `flat` when any item name contains `-` ([§6](#6-existing-boards));
  - `disabled` when the switch is unticked;
  - `complete`, `incomplete` or `empty` from the ticked path;
  - `invalid` with a `problem`;
- `path`: the ticked path;
- `type`: the type name when `complete`;
- `layout`: the item list kankan wants for that path, as `(name, ticked)` pairs. It holds the ticked switch, the path ticked and `options(path)` unticked, in the tree's order (`disabled`: the unticked switch alone), built by `settingtree.layout_of` ([harness-enable T§2](harness-enable_spec_technical.md#2-the-switch-in-the-choice-tree)). The item just unticked thus takes its place among its siblings.

The ticked items, in position order, are matched one level at a time:

- the next ticked item must be one of `options(path)`;
- a second ticked item that is also one of those options gives `invalid` with "two items ticked among `<level>` options" (`messages.SETTINGS_TREE_TWO_TICKS`);
- **the path ends at an untick:** when an unticked item that is one of `options(path)` comes before the next ticked item, the user unticked that level. The path ends there. The ticked items after it are **orphans** when each of them is a value that `Tree` offers at some deeper level below one of `options(path)`. For example, `62`✓ `sol`☐ `medium`✓ reads as the path `62`, open at the variant level, with `medium` an orphan. Likewise, `62`☐ `sol`✓ `medium`✓ reads as the empty path, with `sol` and `medium` orphans. Orphans are not in the `layout`, so the tree step deletes them;
- a ticked item that is none of the above, or a ticked item after a complete path, gives `invalid` with the existing `SETTINGS_NOT_OFFERED`. An example is a name the tree never offers below the path, such as an item the user added by hand.

Unticked items never extend the path: they are the open level, leftovers of an earlier layout, or items added by the user, and the layout drops those that are not options.

## 3. Judgement

**Implements F§5, F§6.** `boardconfig._validate` calls `settingtree.read` for each required checklist. A `disabled` one chooses `None` on every card, and the cases of a missing, `leaving` or `absent` checklist are those of [harness-enable T§4](harness-enable_spec_technical.md#4-judgement). For the others:

| `kind` | Phase card | Optional card |
|---|---|---|
| `complete` | `chosen[harness] = type` | same |
| `incomplete` | no entry in `chosen`; the harness is listed in `progress` | same |
| `empty` | no entry; listed in `progress` | `chosen[harness] = None` |
| `invalid` | problem | problem |
| `flat` | the current one-tick rules, unchanged | same |

Since `evaluate` already merges `chosen` into the stored value (`value.update(new)`), a harness without an entry keeps its value in force. `applied_text` then compares only the harnesses in `chosen`. The judged record gains `progress`, the sorted list of harnesses with a choice in progress. It is written for valid cards and cleared on invalid or missing ones, and `diag.status` reads it ([§8](#8-kankan-status)).

**Settling despite kankan's own rewrites.** kankan's item writes may move the card's `dateLastActivity`. Ticking does on the live service ([trello.md](../aiknowledge/trello.md)); creating, moving and deleting an item are not observed. Judged by that date alone, every rewrite would delay the judgement by 10 seconds. `SettingsState` gains `trees`, keyed by card ID, with three fields:

- `user_activity`: the card's `last_activity` in the live read made just before the writes ([§4](#4-the-tree-step), step 3);
- `own_activity`: the card's `last_activity` read back after kankan's last write;
- `own_fp`: `fingerprint(_inputs(card))` of that read-back.

In `evaluate`, a card whose `last_activity` is not later than `own_activity`, and whose `_inputs` fingerprint equals `own_fp`, is judged by `user_activity` instead of its own date. A card that differs in either way has changed since, and its own date stands. `from_dict` drops a malformed entry, and an entry whose card left the `kankan` list is removed with the card's other records.

## 4. The tree step

**Implements F§4, F§5.** `boardsettings.tree_step(project, read)` brings each checklist to its `layout`; for a `disabled` checklist that deletes every item but the switch ([harness-enable T§6](harness-enable_spec_technical.md#6-writing-the-checklists)). It runs after `apply_read` in `boardsettings.poll`, the usual and the fast pace alike, since the fast step calls `poll` ([fast-poll T§5](fast-poll_spec_technical.md#5-the-fast-step)). It also runs at the end of `settings_setup._construct` (`up`, `doctor`). It never runs in `refresh`, so `kankan status` writes nothing.

1. It takes `settings-construction.lock` without waiting (a new `blocking=False` form of `settings_setup.construction_lock`). When `up` or `doctor` holds the lock, the step is skipped until the next poll.
2. For each setting card of `read` that is not under construction (`state.construction`), and each checklist of a harness in its spec, it computes `settingtree.read`. It acts on `incomplete`, `empty` and `complete` when the items differ from `layout`, for example an effort just ticked with its siblings still there. It leaves `invalid` alone. It leaves `flat` to [§6](#6-existing-boards). It also leaves alone a `complete` path whose type is no longer offered, which can only be `invalid` and is repaired by `doctor` ([§7](#7-paths-written-by-kankan)). No judgement is needed first: the 10-second rule applies only to the value, never to the rewrite.
3. Before writing, it reads the card live (`project.board.card(card_id, LIVE)`) and computes again from that read. When the fresh read is `invalid` or already at its layout, nothing is written. This live read's `last_activity` is the `user_activity` stored in step 5, so a tick made between the triggering read and this one is not judged early. A tick the user makes during the writes is seen at the next step and rewritten from there. A sibling the user ticks between the live read and its deletion is lost: an accepted race.
4. `settingtree.edits(items, layout)` gives the writes, all existing C8 calls ([kanban requirements C8](kanban_requirements.md)); a missing switch is created with the tick of its layout:
   - match each layout entry to the first unused item with the same name, preferring one with the same tick state;
   - create the missing entries at their positions (`create_check_item`, unticked);
   - move the matched items whose position differs (`move_check_item`);
   - delete the other items (`delete_check_item`).
   Positions are `index * settings_setup.POS_STEP`. The tree step never ticks or unticks an existing item: the ticks are the user's. Any interruption converges at the next step, since the layout is recomputed from the board.
5. After writing, it reads the card live again and, under the project lock, stores `trees[card_id]` ([§3](#3-judgement)) with the `last_activity` of step 3's live read as `user_activity`.

The writes are made with kankan's account, so the fast-poll activity read never counts them ([fast-poll T§4](fast-poll_spec_technical.md#4-observing-activity), step 6), and they never open or extend a window. Each step costs two live card reads and as many writes as items change, about 4–14 for one level (efforts are at most 6 items). That fits within the client's sliding window of 90 attempts per 10 seconds.

## 5. Help text

**Implements F§3.** `SETTINGS_HELP`, `SETTINGS_TEAMREVIEW_HELP` and `SETTINGS_PARTNERS_HELP` describe the tree:

- each ticked item is one level of the choice;
- untick an item to see its alternatives;
- tick one alternative per level;
- the type applies once the effort is ticked.

The six cards add one sentence on the switch (`SETTINGS_HELP_SWITCH`); on the optional cards, an unticked switch, or a ticked one without a choice, means none ([harness-enable T§6](harness-enable_spec_technical.md#6-writing-the-checklists)). `settings_setup._build` rewrites the description of an existing card when it differs from `_help(key)`, so `doctor` and `up` update older boards.

## 6. Existing boards

**Implements F§7, "Existing boards".** The switches of an existing board are added as in [harness-enable T§7](harness-enable_spec_technical.md#7-existing-boards); an unticked switch disables a `flat` checklist too. A `flat` checklist is one with any item whose name contains `-`: the full-type items of the earlier layout, and of `kankan migrate`, which keeps writing them ([ops T§3](workflowops_spec_technical.md#3-board-version-and-kankan-migrate)). The tree step and `_construct` convert it. The conversion is the one rewrite that ticks items, using `settingtree.edits(..., tick_path=True)`:

- **one valid tick (on the full-type items):** the target is the complete path of the ticked type;
- **no tick:** the target is the empty layout, the first shown level unticked;
- **several ticks, or a tick that is not offered:** the target is the complete path of the value in force, or of the seed when there is none (`boardconfig.in_force`). The comment `SETTINGS_TREE_CONVERTED` ("codex: several items were ticked; the list became a choice tree showing `<type>`, the value in force") is posted with `comment_once`. Its op-id `tree-<card>-<checklist>` gives it the `retick-` treatment of `_prune`: the pattern becomes `retick-|tree-`, so it is never pruned.

**Order and interruption.** The path items are created, or ticked when already present, first. They are positioned before the full-type items. Every full-type item is then deleted, ticked items last. While any full-type item remains, the checklist is still `flat`: its judgement and the choice of target count only the full-type items, and ignore the tree items beside them. An interrupted conversion is therefore read exactly as before it started. The next step matches the tree items already created, and finishes.

The judgement of a `flat` checklist keeps the earlier one-tick rules on its full-type items ([§3](#3-judgement)), and the converted checklist names the same value. The conversion therefore changes no value in force and posts no "applied" comment, since `applied_text` sees no change. On an optional card, a flat checklist with one tick becomes that type's ticked path and never the empty tree, so teammates and partners are kept.

## 7. Paths written by kankan

**Implements F§7.** `settings_setup` replaces its flat-list helpers with tree writes that use `settingtree.edits`:

- `_build` on a new checklist: the items are the layout of `settingtree.layout_of`: the ticked switch and `Tree.path_of(wanted)` ticked, or the unticked switch alone for `None` ([harness-enable T§6](harness-enable_spec_technical.md#6-writing-the-checklists)).
- `_tick` (seeds, F§7 "Seeds"): the layout of the ticked switch and `path_of(target)` with every path item ticked, or the unticked switch alone for `None`. Here the path items are created or ticked by kankan, and items outside the layout are deleted. It keeps its contract of reading the checklist again first and returning whether anything was written.
- `_sync_checklist` (withdrawn types, [agents T§3.6](workflowagents_spec_technical.md#36-model-checks)), for a `complete` path whose type is no longer offered: the path of the value in force when still offered, otherwise the seed, ticked. The comment is the existing `SETTINGS_RETICKED`/`SETTINGS_RETICKED_SEED`, with the withdrawn type's name in place of the item, or `SETTINGS_MOVED` for a type that changed harness ([agy-quota-groups T§4](agy-quota-groups_spec_technical.md#4-types-that-change-harness)). The tick-before-delete order is kept: the new path's items are created ticked before the old ones are deleted. An `incomplete` or `empty` checklist is brought to its layout. New options appear in the open level by construction. A path whose ticked items are a complete path of the value in force or the seed that is no longer offered is recognized by `settingtree.names_path`, since its tree is gone. When neither the value in force nor the seed is offered, the checklist becomes the empty tree, which leaves the choice to the user. Any other `invalid` checklist is cut before its first ticked item that is not an option of its position (`settingtree.truncated`): a withdrawn version, variant or effort of an incomplete path, and also an item added by hand. Two ticked options of one level are left alone, for the user to fix.

After any of these writes, `trees[card_id]` is updated as in [§4](#4-the-tree-step), step 5.

## 8. `kankan status`

**Implements F§6.** `diag.status` reads `board-settings.json` (no Trello read) and adds `settings_in_progress` to its data: `[{card, harness, value}]` from each key's `progress`, with the value in force from `boardconfig.in_force`. The text has one line per entry, `<harness>: \`<value>\` in force, choice in progress on <card title>` (`messages.STATUS_SETTINGS_PROGRESS`).

## 9. Board requirements

[kanban requirements C8](kanban_requirements.md): the row's usage text adds the choice trees. kankan adds, moves and deletes items of a setting card's checklists in answer to a board member's ticks, and reads the card back to learn the `dateLastActivity` its own writes left. kankan relies on a member's tick moving the card's last activity, as already observed. It does not rely on whether its own creates, moves and deletes move it: the read-back covers both cases. No new endpoint is used.

## 10. Test strategy

**Implements F§8.**

- **Unit** (`tests/test_settingtree.py`, pure):
  - automatic levels: Codex's single family, Claude without variants, a single-effort model;
  - `base` in a mixed version;
  - the order of options;
  - `read` for complete, incomplete, empty, two ticks at one level, a ticked item of the wrong level, a tick after a complete path, and flat items;
  - `layout` after unticking a middle item and the first item (F§8 tests 1, 2, 4, 5, 13);
  - the orphans below an unticked path item (`62`✓ `sol`☐ `medium`✓ and `62`☐ `sol`✓ `medium`✓) against a genuinely wrong tick (a hand-made ticked item), which is `invalid`;
  - `edits`: minimal writes, preserved ticks, no tick writes without `tick_path`;
  - `path_of` for every shipped type;
  - adapter refusal of the variant `base`.
- **Evaluator** (`tests/test_settingtree.py`, the pure `evaluate`):
  - incomplete and empty on a phase card keep the value in force, with no problem, no comment and `progress` set;
  - empty on an optional card gives "none" with an "applied" comment (F§8 tests 6, 7);
  - two ticks give `Error` (test 8);
  - the `trees` rule: a card whose only change is kankan's rewrite is judged by `user_activity`, and a user change after it by its own date.
- **Integration** (`tests/test_settingtree_board.py`, `tests/test_phase_settings.py`, `tests/test_doctor.py`, `tests/test_status.py`, fake Trello, controllable clock, with the fast-poll window):
  - untick, tick and tick an effort, each answered at the fast pace, with the "applied" comment 10–13 s after the last tick (tests 2, 3);
  - kankan's rewrites neither open nor extend a window (test 9);
  - `up` seeds and creation write complete paths, and an optional harness without a type gets an unticked switch (test 10, [harness-enable T§6](harness-enable_spec_technical.md#6-writing-the-checklists));
  - `doctor` after a catalog withdrawal (test 11);
  - conversion of a flat board with one tick, no tick and two ticks, with no "applied" comment and no change of value (test 12). The same on `Team Review Agents` with one tick, which keeps the teammate. An interrupted conversion, with tree items beside the full-type items, is judged by the full-type items and completed by the next step;
  - the tree step skipped while `settings-construction.lock` is held;
  - a user tick between the step's live read and its writes converging at the next step;
  - `kankan status` (test 6).
- **Acceptance index:** `tests/test_acceptance_index.py` gains a `setting-tree` entry with section 8 and its 13 tests.
- **Fake Trello:** deleting a check item moves the card's `dateLastActivity`, as creating, moving and ticking one already do. The tests then cover the worst case of the read-back rule in §3.
