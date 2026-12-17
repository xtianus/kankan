# Setting cards as choice trees — technical specification (not implemented)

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

**Implements F§3, F§4, F§6.** `settingtree.read(tree, items)` takes the checklist's items as `(name, ticked, pos)`, sorts them by position and normalizes each name with `boardconfig.item_name`. It returns a `TreeRead`:

- `kind`:
  - `flat` when any item name contains `-` ([§6](#6-existing-boards));
  - `complete`, `incomplete` or `empty` from the ticked path;
  - `invalid` with a `problem`;
- `path`: the ticked path;
- `type`: the type name when `complete`;
- `layout`: the item list kankan wants for that path, as `(name, ticked)` pairs. It holds the path ticked, followed by `options(path)` unticked, in the tree's order. The item just unticked thus takes its place among its siblings.

The ticked items, in position order, are matched one level at a time:

- the next ticked item must be one of `options(path)`;
- a second ticked item that is also one of those options gives `invalid` with "two items ticked among `<level>` options" (`messages.SETTINGS_TREE_TWO_TICKS`);
- a ticked item that is none of them, or a ticked item after a complete path, gives `invalid` with the existing `SETTINGS_NOT_OFFERED`.

Unticked items never affect the path: they are the open level, leftovers of an earlier layout, or items added by the user.

## 3. Judgement

**Implements F§5, F§6.** `boardconfig._validate` calls `settingtree.read` for each required checklist:

| `kind` | Phase card | Optional card |
|---|---|---|
| `complete` | `chosen[harness] = type` | same |
| `incomplete` | no entry in `chosen`; the harness is listed in `progress` | same |
| `empty` | no entry; listed in `progress` | `chosen[harness] = None` |
| `invalid` | problem | problem |
| `flat` | the current one-tick rules, unchanged | same |

Since `evaluate` already merges `chosen` into the stored value (`value.update(new)`), a harness without an entry keeps its value in force. `applied_text` then compares only the harnesses in `chosen`. The judged record gains `progress`, the sorted list of harnesses with a choice in progress. It is written for valid cards and cleared on invalid or missing ones, and `diag.status` reads it ([§8](#8-kankan-status)).

**Settling despite kankan's own rewrites.** kankan's item writes move the card's `dateLastActivity`. Judged by that date alone, every rewrite would delay the judgement by 10 seconds. `SettingsState` gains `trees`, keyed by card ID, with three fields:

- `user_activity`: the card's `last_activity` seen in the read that triggered the rewrite;
- `own_activity`: the card's `last_activity` read back after kankan's last write;
- `own_fp`: `fingerprint(_inputs(card))` of that read-back.

In `evaluate`, a card whose `last_activity` is not later than `own_activity`, and whose `_inputs` fingerprint equals `own_fp`, is judged by `user_activity` instead of its own date. A card that differs in either way has changed since, and its own date stands. `from_dict` drops a malformed entry, and an entry whose card left the `kankan` list is removed with the card's other records.

## 4. The tree step

**Implements F§4, F§5.** `boardsettings.tree_step(project, read)` brings each checklist to its `layout`. It runs after `apply_read` in `boardsettings.poll`, the usual and the fast pace alike, since the fast step calls `poll` ([fast-poll T§5](fast-poll_spec_technical.md#5-the-fast-step)). It also runs at the end of `settings_setup._construct` (`up`, `doctor`). It never runs in `refresh`, so `kankan status` writes nothing.

1. It takes `settings-construction.lock` without waiting (a new `blocking=False` form of `settings_setup.construction_lock`). When `up` or `doctor` holds the lock, the step is skipped until the next poll.
2. For each setting card of `read` that is not under construction (`state.construction`), and each checklist of a harness in its spec, it computes `settingtree.read`. It acts on `incomplete`, `empty` and `complete` when the items differ from `layout`, for example an effort just ticked with its siblings still there. It leaves `invalid` alone. It leaves `flat` to [§6](#6-existing-boards). It also leaves alone a `complete` path whose type is no longer offered, which can only be `invalid` and is repaired by `doctor` ([§7](#7-paths-written-by-kankan)). No judgement is needed first: the 10-second rule applies only to the value, never to the rewrite.
3. Before writing, it reads the card live (`project.board.card(card_id, LIVE)`) and computes again from that read. When the fresh read is `invalid` or already at its layout, nothing is written. A tick the user makes during the writes is seen at the next step and rewritten from there. A sibling the user ticks between the live read and its deletion is lost: an accepted race.
4. `settingtree.edits(items, layout)` gives the writes, all existing C8 calls ([kanban requirements C8](kanban_requirements.md)):
   - match each layout entry to the first unused item with the same name, preferring one with the same tick state;
   - create the missing entries at their positions (`create_check_item`, unticked);
   - move the matched items whose position differs (`move_check_item`);
   - delete the other items (`delete_check_item`).
   Positions are `index * settings_setup.POS_STEP`. The tree step never ticks or unticks an item: the ticks are the user's. Any interruption converges at the next step, since the layout is recomputed from the board.
5. After writing, it reads the card live again and, under the project lock, stores `trees[card_id]` ([§3](#3-judgement)) with the `last_activity` of the triggering read as `user_activity`.

The writes are made with kankan's account, so the fast-poll activity read never counts them ([fast-poll T§4](fast-poll_spec_technical.md#4-observing-activity), step 6), and they never open or extend a window. Each step costs two live card reads and as many writes as items change, about 4–14 for one level (efforts are at most 6 items). That fits within the client's sliding window of 90 attempts per 10 seconds.

## 5. Help text

**Implements F§3.** `SETTINGS_HELP`, `SETTINGS_TEAMREVIEW_HELP` and `SETTINGS_PARTNERS_HELP` describe the tree:

- each ticked item is one level of the choice;
- untick an item to see its alternatives;
- tick one alternative per level;
- the type applies once the effort is ticked.

The optional cards add that an empty checklist means none. `settings_setup._build` rewrites the description of an existing card when it differs from `_help(key)`, so `doctor` and `up` update older boards.

## 6. Existing boards

**Implements F§7, "Existing boards".** A `flat` checklist is converted by the tree step, and by `_construct`, with the same writes:

- **one valid tick:** the layout is the complete path of the ticked type, kept ticked. The matched items keep their tick and every other item is deleted;
- **no tick:** the layout is the empty layout, the first shown level unticked;
- **several ticks, or a tick that is not offered:** the layout is the complete path of the value in force, or of the seed when there is none (`boardconfig.in_force`). The path items are created ticked, and the comment `SETTINGS_TREE_CONVERTED` ("codex: several items were ticked; the list became a choice tree showing `<type>`, the value in force") is posted with `comment_once`. Its op-id `tree-<card>-<checklist>` gives it the `retick-` treatment of `_prune`: the pattern becomes `retick-|tree-`, so it is never pruned. This is the only case where the conversion ticks items.

The judgement of a `flat` checklist keeps the earlier rules ([§3](#3-judgement)), and the converted checklist names the same value. The conversion therefore changes no value in force and posts no "applied" comment, since `applied_text` sees no change.

## 7. Paths written by kankan

**Implements F§7.** `settings_setup` replaces its flat-list helpers with tree writes that use `settingtree.edits`:

- `_build` on a new checklist: the items are `Tree.path_of(wanted)` ticked, or the empty layout for `None` on an optional card.
- `_tick` (seeds, F§7 "Seeds"): the layout of `path_of(target)` with every path item ticked, or the empty layout for `None`. Here the path items are created or ticked by kankan, and items outside the layout are deleted. It keeps its contract of reading the checklist again first and returning whether anything was written.
- `_sync_checklist` (withdrawn types, [agents T§3.6](workflowagents_spec_technical.md#36-model-checks)), for a `complete` path whose type is no longer offered: the path of the value in force when still offered, otherwise the seed, ticked. The comment is the existing `SETTINGS_RETICKED`/`SETTINGS_RETICKED_SEED`, with the withdrawn type's name in place of the item. The tick-before-delete order is kept: the new path's items are created ticked before the old ones are deleted. An `incomplete` or `empty` checklist is brought to its layout, with the path truncated before its first value that is no longer offered. New options appear in the open level by construction. An `invalid` checklist is left alone, as today.

After any of these writes, `trees[card_id]` is updated as in [§4](#4-the-tree-step), step 5.

## 8. `kankan status`

**Implements F§6.** `diag.status` reads `board-settings.json` (no Trello read) and adds `settings_in_progress` to its data: `[{card, harness, value}]` from each key's `progress`, with the value in force from `boardconfig.in_force`. The text has one line per entry, `<harness>: \`<value>\` in force, choice in progress on <card title>` (`messages.STATUS_SETTINGS_PROGRESS`).

## 9. Board requirements

[kanban requirements C8](kanban_requirements.md): the row's usage text adds the choice trees. kankan adds, moves and deletes items of a setting card's checklists in answer to a board member's ticks, and reads the card back to learn the `dateLastActivity` its own writes left. No new endpoint is used.

## 10. Test strategy

**Implements F§8.**

- **Unit** (`tests/test_settingtree.py`, pure):
  - automatic levels: Codex's single family, Claude without variants, a single-effort model;
  - `base` in a mixed version;
  - the order of options;
  - `read` for complete, incomplete, empty, two ticks at one level, a ticked item of the wrong level, a tick after a complete path, and flat items;
  - `layout` after unticking a middle item and the first item (F§8 tests 1, 2, 4, 5, 13);
  - `edits`: minimal writes, preserved ticks, no tick writes;
  - `path_of` for every shipped type;
  - adapter refusal of the variant `base`.
- **Evaluator** (`tests/test_phase_settings.py`, the pure `evaluate`):
  - incomplete and empty on a phase card keep the value in force, with no problem, no comment and `progress` set;
  - empty on an optional card gives "none" with an "applied" comment (F§8 tests 6, 7);
  - two ticks give `Error` (test 8);
  - the `trees` rule: a card whose only change is kankan's rewrite is judged by `user_activity`, and a user change after it by its own date.
- **Integration** (`tests/test_phase_settings.py`, fake Trello, controllable clock, with the fast-poll window):
  - untick, tick and tick an effort, each answered at the fast pace, with the "applied" comment 10–13 s after the last tick (tests 2, 3);
  - kankan's rewrites neither open nor extend a window (test 9);
  - `up` seeds and creation write complete paths, and an optional harness without a type gets an empty checklist (test 10);
  - `doctor` after a catalog withdrawal (test 11);
  - conversion of a flat board with one tick, no tick and two ticks, with no "applied" comment and no change of value (test 12);
  - the tree step skipped while `settings-construction.lock` is held;
  - a user tick between the step's live read and its writes converging at the next step;
  - `kankan status` (test 6).
- **Acceptance index:** `tests/test_acceptance_index.py` gains a `setting-tree` entry with section 8 and its 13 tests.
- **Live:** the release check ticks one level on a real setting card and sees the next level appear. Its results go to `aiknowledge/trello.md` when they show something new about the board.
