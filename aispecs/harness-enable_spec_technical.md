# Enabling a harness from the setting cards — technical specification

Implements [harness-enable F§2–§8](harness-enable_spec_functional.md). It changes [agents T§3.1–§3.6](workflowagents_spec_technical.md#3-phase-setting-cards), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type), [agents T§6.6](workflowagents_spec_technical.md#66-idle-instances), [agents T§7.1](workflowagents_spec_technical.md#71-kankan-up), [agents T§7.2](workflowagents_spec_technical.md#72-kankan-autostart), [setting-tree T§2–§7](setting-tree_spec_technical.md#2-reading-a-checklist) and the [agent items](excluded-agents_spec_technical.md#2-reading-the-items) of [workflow T§4.3](workflow_spec_technical.md).

- Changed: `settingtree.py`, `boardconfig.py`, `boardsettings.py`, `settings_setup.py`, `dispatcher.py`, `workflow.py`, `agents_up.py`, `normalize.py`, `checklists.py`, `cardsections_feedback.py`, `diag.py`, `doctor.py`, `messages.py`, `trello.py`.
- No new module, setting or Trello endpoint. `DELETE /1/checklists/{id}` is no longer used.

## 1. Terms

- **Configured** harness of a phase: named for it in `config.json` (`boardsettings.configured`, unchanged).
- **Known** harness: one `adapter_types(main_checkout, installed_only=False)` returns. **Loaded**: a key of `boardsettings.adapters_for`. **Absent**: known and not loaded, that is Devin when it is not installed or its list is invalid.
- **Serving** harness of a phase: its value in force there is a type ([§5](#5-values-in-force)).

A value in force of `None` now means "disabled, or enabled with no type chosen yet" on the phase cards too. Whether the switch is ticked is never stored: it is read from the checklist.

## 2. The switch in the choice tree

**Implements F§2, F§6.** `settingtree.py` stays pure.

- `switch(harness)` gives the item name `<harness> enabled`. Items are compared with it after `_normal` on both sides, since `_normal` removes the space.
- `layout_of(harness, tree, path)` is the only builder of a complete layout: the ticked switch followed by `tree.layout(path)`, or the unticked switch alone when `path` is `None`. `Tree.layout` keeps describing the options only.
- `choice_items(items, harness)` gives the items without those named like the switch. `truncated`, `names_path` and the comparisons with the stored path in `settings_setup._sync_checklist` receive these items, so the stored paths (`SettingsState.paths`) keep their format.

`read(tree, items, harness, in_use)` gains `in_use`, true when the harness has a type in force on the card. Every caller passes it from the values in force: `_validate`, `_tree_plan`, `_remember_complete` and `_sync_checklist` (for `_construct` and `sync_catalog`). It decides in this order:

1. The switch is the first item of its name by position. When there is none, it counts as ticked if another item is ticked or `in_use` is true, otherwise as unticked.
2. Unticked: the new kind `disabled`, with the layout of the unticked switch alone, whatever the other items are, full-type (`flat`) items included.
3. Ticked: the current rules on `choice_items`. The kinds and problems do not change, and the layouts come from `layout_of`. An `invalid` checklist has no layout, so a missing switch is written there only once the user has fixed the choice.

`edits` creates a missing item with the tick its layout gives, also without `tick_path`. The only ticked entry a user's layout can lack is the switch, because its path entries come from ticked items that exist. Existing items are still never ticked or unticked without `tick_path`. Extra items with the switch's name are not matched by the layout and are deleted.

## 3. Card specifications

**Implements F§2.** `boardsettings.specs` builds each phase `CardSpec` as follows. A phase without any configured harness keeps today's empty specification.

- `harnesses`: the configured harnesses that are loaded, in the order of `up`, then the other loaded ones in the order of `adapters_for`. `parts` and `levels` cover all of them.
- `seeds`: the configured type, or `None` for a harness that is not configured.
- `absent` (new, also on the optional cards): the absent harnesses.
- `leaving` (new, phase cards only): the known harnesses that are not configured, absent ones included, while the card has not been converted ([§7](#7-existing-boards)). It replaces `retiring`.

`boardconfig._schema` includes `absent` and `leaving`, so a card is judged again when they change.

## 4. Judgement

**Implements F§3, F§4, F§6.** `boardconfig._validate` receives the values in force, to pass `in_use` to `read` and to decide on a missing checklist:

| Checklist | Result |
|---|---|
| `disabled` | `chosen[harness] = None` on every card |
| `empty` on a phase card, `incomplete` | in `progress`, no entry in `chosen` (as today) |
| missing, phase card, no type in force | nothing: valid, no entry in `chosen` |
| missing, otherwise | problem, as today |
| harness in `leaving` | not judged; its value in force is `None` |
| harness in `absent`, not in `leaving` | judged by its switch alone: unticked gives `None`, anything else leaves the value; never a problem, on any card, also when missing |

`evaluate` keeps merging `chosen` into the stored value, so the 10-second rule, the confirmations, `chosen_free` and the clearing of `probes` work for a disabled harness without other changes.

**Texts.** `display` takes the card key for its text without types: on a phase card `disabled` for one harness and `no agent type` for a list, and on the optional cards `SETTINGS_NONE` for both. `applied_text` uses the text for one harness. When a judgement changes a value of a phase card and leaves no type in force there, the applied comment ends with `SETTINGS_PHASE_EMPTY` (F§3).

## 5. Values in force

**Implements F§5, F§7.**

- `boardconfig.in_force` covers `harnesses` and those of `absent` whose stored value, or seed when nothing is stored, is a type. It gives `None` for a harness in `leaving`.
- `boardsettings.serving(project, phase)` lists the serving harnesses, from the state and the configuration only: configured ones in the order of `up`, then the others in the order of `adapter_types(installed_only=False)`, which is the shipped order `claude`, `codex`, `devin`, then the added ones. It follows `switched` ([§7](#7-existing-boards)) like `in_force`. It loads no adapter, so an invalid adapter never hides a harness from its callers.
- `_effective` uses the stored value whenever there is one: a stored `None` is `None`, no longer replaced by the seed. The seed still replaces a stored type that is no longer offered. Without a type it raises `SETTINGS_NO_SEED` as today. Only `effective_lines` and `phase_types` use it: neither calls it for a harness without a type, and an instance that holds a card never does.
- `phase_types` goes through `serving` instead of `configured`. Dispatch, model checks, usage-limit episodes, the Inspector, reassignment and the implementer labels already read `phase_types`, so they follow the switches unchanged.

The consumers that read `configured` directly change as follows:

| Consumer | New source |
|---|---|
| `dispatcher.context` `harnesses`, `offered`; `cardsections_feedback.targets`; `settings_setup.instructions_text` | every loaded harness |
| `normalize.offered_items` | project adapter inventory ([disabled-harness-normalization T§1](disabled-harness-normalization_spec_technical.md#1-inventory-and-item-names)) |
| `dispatcher._obsolete` | `phase_types` alone |
| `dispatcher.maxima`, used by `context` and `diag.status` | the saved maxima, plus `DEFAULT_MAX` for each serving harness that is not configured for the phase |
| `doctor.configured_harnesses` | `harnesses_of(agents)` plus the harnesses with a type in force in `board-settings.json`, on the six cards |
| `agents_up.unit_search_path` | every loaded harness whose command is found, so that one enabled on a card is still found after a boot |
| `agents_up.preflight`, `harnesses_of`, `autostart_enable`, and the checks that `up` has run once in `settings_setup` and `doctor` | `configured`, unchanged |

`DEFAULT_MAX` moves from `agents_up.py` to `boardsettings.py`, which the dispatcher already imports. After the upgrade, `doctor` may rewrite a generated autostart unit once, to add the directories of the other harnesses.

**Exclusion items.** Normalization offers an item for every known harness in each phase, including disabled harnesses ([disabled-harness-normalization T§1](disabled-harness-normalization_spec_technical.md#1-inventory-and-item-names)).

**Dispatch reason.** `Context` gains `unserved`, the phases for which `serving` is empty. `dispatcher._allowed` answers `no agent type enabled` (`NO_TYPE`) for them before any other rule. When a harness serves the phase but its type cannot be used, the reasons stay as they are.

## 6. Writing the checklists

**Implements F§2–§5.** The writers of a checklist now have three possible targets, given to `settingtree.layout_of`: a type (its path), the ticked switch with the first level (`()`), and disabled (`None`). `boardsettings.tree_layout` takes the harness and one of them.

| Writer | Disabled is written when | Ticked switch with the first level is written when |
|---|---|---|
| `_sync_checklist`, new checklist | the wanted value is `None` | the wanted type is not offered |
| `_sync_checklist`, existing | `read` gives `disabled`, or the harness is in `leaving` | a withdrawn type has no replacement |
| `_tick` | the wanted value is `None` | the wanted type is not offered |
| `_tree_plan`, flat checklist | the value in force is `None` and the ticks do not name one offered type | no item is ticked and a type is in force, or no type can replace the ticks |
| `_tree_plan`, other kinds | `read` gives `disabled`, or the harness is in `leaving` | `read` gives `empty` |

- `_construct`: a phase named by `up` wants the seed of each configured harness and `None` for every other one. The optional cards already work this way. A card that is not named wants its values in force. The tests "the phase is not configured yet" here and in `missing_titles` use `configured`, because `spec.harnesses` is no longer empty for them.
- `_build` reports `SETTINGS_DISABLED` ("`<title>`: disabled `<harness>`, …") for the existing checklists it brought to disabled because `up` named the card, next to `SETTINGS_TICKED` for the types. It stores `None` as their value and queues the applied comment as today.
- For an `absent` harness, `_build` creates nothing. It writes the disabled layout on an existing checklist when the harness is in `leaving` or `up` names the card, and `_tree_plan` does so when the harness is in `leaving` or its switch is unticked.
- `sync_catalog` needs no change of its own: `read` keeps a disabled checklist disabled, and an enabled one without options gets them when the catalog is first read.
- `_help` adds `SETTINGS_HELP_SWITCH` on the six cards. The help of the optional cards no longer says that an empty checklist means none: an unticked switch does, or a ticked one without a choice.

Removed: `remove_retired_checklists`, `_held_by`, their call in `dispatcher._settings`, `CardSpec.retiring`, `SettingsState.retiring` and `TrelloClient.delete_checklist`. `from_dict` already ignores unknown keys, so an old `retiring` in the file is dropped at the next save.

## 7. Existing boards

**Implements F§8.** Two leftovers of earlier versions would wrongly enable a harness that `up` left out of a phase: its type, still in `settings.<phase>.value`, and its old checklist, whose ticked path without a switch reads as enabled.

`SettingsState` gains `switched`, the list of phases whose card has been converted. While a phase is not in it, the harnesses not configured for it are in `leaving` ([§3](#3-card-specifications)): their stored values are ignored and their checklists are written as disabled. `tree_step` and `_build`, once every write on the card has succeeded, take the project lock, remove the stored values of the `leaving` harnesses and add the phase to `switched`, in one save. An interruption before that save repeats the conversion with the same result.

- The conversion of a phase needs its card. A phase whose card is missing is converted when `_build` creates it.
- Both writers hold the construction lock, so `kankan up` cannot change the configuration during a conversion.
- A new project follows the same path: its first `up` creates the cards and marks the phases.
- The optional cards need no marker: rule 1 of `read` ([§2](#2-the-switch-in-the-choice-tree)) gives the last three cases of F§8.
- `tree_step` converts the checklists that exist. `kankan up`, `kankan start` (which runs `up` without arguments) and `doctor` also create the missing ones, through `_construct`. A checklist that an earlier version had already deleted is one of these: the phase is converted without it, and `_construct` creates it disabled.
- `paths`, `models` and `chosen_free` of a `leaving` harness stay. They are harmless: each is used only while its type equals the type in force.
- An older kankan that saves the state drops `switched`, so returning to an older version and upgrading again disables the harnesses enabled only on a card. This is accepted.

## 8. A harness whose program is not installed

**Implements F§4 "A harness that cannot run".** `boardsettings.record_installed(project)` runs in `dispatcher._settings` after `poll`. Only the dispatcher runs it, because its `PATH` is the one the instances get. A judgement made by a launcher or a command in another shell keeps what the dispatcher recorded, so the `Error` does not alternate.

1. For each type in force on the six cards, the harness is missing when it is loaded and `adapters.installed(adapter)` is false, or when it is absent and `adapters.absent_harness` is true. An absent harness with an invalid list is not missing: `doctor` reports its error, as today.
2. The result (harness → type) is compared, without a lock, with `missing` in the card's record. When it differs, it is computed again and saved under the project lock, with the comment `SETTINGS_NOT_INSTALLED` for each new entry, and then the feedback is posted.
3. With `KANKAN_SKIP_PREFLIGHT=1` it does nothing, like `preflight`.

`missing` joins `structural`, `probes` and `costs` as a cause of `invalid`. The three places that compute it, `card_error` in `boardconfig.evaluate`, `_record_costs` and `_record_probes`, use one function, `boardconfig.card_invalid(record)`, so that an unrelated judgement of the card keeps the `Error`. `_record_costs` and the new writer share the code that saves the entries, queues the comments and calls `_converge_error`. No dispatch rule is added: without its program a harness has no observed version, so its check stays `needed` and its type waits as `not verified`.

## 9. `kankan status`, `up` and `doctor`

**Implements F§5, F§7.**

- `effective_lines` goes over every harness of each phase specification. With a type, the line is the current one. With `None`, it is `STATUS_NOT_IN_USE` ("`<harness>`: not in use, choice in progress on `<card>`") when the harness is in the judged record's `progress`, on the optional cards too. Otherwise it is `SETTINGS_EFFECTIVE_DISABLED` ("`<phase>`: `<harness>` disabled") on a phase card, and the current `none` line on an optional one.
- `status_text` leaves the entries without a value out of its choice-in-progress lines, since `effective_lines` shows them. The JSON field `settings_in_progress` keeps them, with `value` null.
- The report of `up` gains `effective`, printed by `up_text`.
- The phase lines need no change: they read `phase_types` and `maxima`, so a copied line saves the harnesses enabled on the card with their maximum (F§5.1).

## 10. Errors and races

| Case | Result |
|---|---|
| The user ticks the switch while `tree_step` deletes the other items | the next step reads the ticked switch and shows the first level; the value in force stays until the judgement |
| The user ticks an option in the moment before its deletion | the tick is lost, as in [setting-tree T§4](setting-tree_spec_technical.md#4-the-tree-step) |
| A write fails halfway | the next `tree_step` computes the rest from the board; ticked items are deleted last |
| A harness is disabled between the assignment of a card and its activation | the instance goes on with the card, as after a change of type |
| `board-settings.json` is lost | the values fall back to the seeds, as today, and the phases are converted again: a harness enabled only on a card becomes disabled |

## 11. Board requirements

[C7](kanban_requirements.md): the phase setting cards have a checklist per known harness. [C8](kanban_requirements.md): the first item of each setting checklist is the switch; kankan creates it with either state, moves it to first place, and deletes the other items when a member unticks it. C13 (delete a checklist) is removed, since kankan no longer deletes checklists.

## 12. Test strategy

- **Pure** (`test_settingtree.py`): the switch ticked, unticked, missing (with and without `in_use`, with and without another tick), duplicated and out of place; `flat` and orphan items under an unticked switch; a tree without types; `edits` creating the switch with either state and never ticking an existing item; a full-type checklist without any tick, with `in_use` (converted, enabled) and without (disabled).
- **Judgement** (`test_phase_settings.py`, `test_setting_confirmation.py`): each row of [§4](#4-judgement), the texts per key, `SETTINGS_PHASE_EMPTY`, the undo of an untick before and after the deletion of the items, and a deleted switch of a harness in use whose items are all unticked, which comes back ticked.
- **Board, with the fake Trello** (`test_settingtree_board.py`, `test_devin_settings.py`, `test_up.py`): the seeds of every card, `up` with a list, with an empty list and without arguments, the conversion of [§7](#7-existing-boards) including an interruption before its save, a stale type with an old checklist and with one already deleted, the first catalog reading of an enabled Devin, an absent Devin with a type in force.
- **Dispatch** (`test_choose_type.py`, `test_dispatcher_cycle.py`): `no agent type enabled`, the maximum of 5, the tie order (also with a harness added by an override), an idle instance of a disabled harness asked to exit while a holder stays, the implementer label removed.
- **The other consumers**: `test_normalize.py`, `test_checklists.py`, `test_cardsections.py`, `test_status.py`, `test_doctor.py`, `test_autostart.py`. The installation check unsets `KANKAN_SKIP_PREFLIGHT` and uses a `PATH` without the program; it includes an unrelated change of the card, after which the `Error` stays. `test_stop_start.py` checks that `kankan start` keeps the switches.
- F§11 gets its entry in `ACCEPTANCE` of `test_acceptance_index.py`. Test 16 checks the sentences of the manual by text.
