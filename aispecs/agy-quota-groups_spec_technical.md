# Antigravity quota groups — technical specification

Implements [agy-quota-groups F](agy-quota-groups_spec_functional.md). It amends [agy-harness T](agy-harness_spec_technical.md), [harness-usage T§2–§4](harness-usage_spec_technical.md), [agents T§2.1–§2.3 and T§8](workflowagents_spec_technical.md), [setting-tree T](setting-tree_spec_technical.md), [card-cost T§4–§6](card-cost_spec_technical.md) and [inspector T§2](inspector_spec_technical.md).

## 1. Approach

`agy3p` is a shipped adapter that inherits `agy`'s, so every mechanism keyed by harness (setting cards, dispatch, capacity, pauses, reserves, usage limits, instance names) works without a change. Two notions are separated where the code uses the harness name for both:

- the **harness**: what the user chooses and what has a quota;
- the **program**: what is installed, signed in and keeps conversations. `adapters.program(harness)` gives it: `agy` for `agy` and `agy3p`, the harness itself for any other.

Observed on 2026-12-31 with Antigravity 1.6.7 on a Google AI Pro account: `agy usage --json` reports the group `Gemini Models` with the bucket IDs `gemini-weekly` and `gemini-5h`, and `Claude and GPT models` with `3p-weekly` and `3p-5h`. The description of the first lists Neon, Carbon, Helium, Hydrogen and both Orchestrators, that of the second Claude Opus 5.5 and Claude Sonnet 5.5. A full bucket has no `reset_time`. `agy models` gives no group, so the group of a model comes from its ID; its Orchestrator IDs are `gemini-pro-orchestrator` and `gemini-pro-orchestrator-neon`.

## 2. The adapters

New keys of `adapters_default.json`, all fields of `Adapter`:

| Key | `agy` | `agy3p` | Meaning |
|---|---|---|---|
| `based_on` | – | `agy` | the harness whose merged entry this one inherits |
| `quota_group` | `gemini` | `3p` | its group in `agy usage` |
| `model_families` | `gemini`, `gemma`, `orchestrator` | inherited | first words of the model IDs that belong to the parent; the others belong to the inheriting harness |
| `label_color` | `yellow` | `yellow_dark` | |

- **Inheritance.** `adapters._merged` layers the files as today for every other harness. The entry of an inheriting harness starts from the finished entry of its parent, then takes its own shipped entry and its own entry of each file, in order, with `_deep_merge`. An `agy` override therefore reaches both, an `agy3p` override only the second, and a `null` in an `agy3p` entry still deletes an inherited key. When the parent is missing or `null`, the inheriting harness is dropped. `based_on` is accepted only as shipped, so that `program` needs no checkout: an override that sets it is a `config_error`. `optional_harness` and `has_shipped_full_access` read the shipped entries after the same resolution.
- **Group of a model.** `adapters.in_group(adapter, uid)` takes the first word of the ID (split at `-` and `.`, lower case) and tests it against `model_families`; the result is inverted for an inheriting harness. An adapter without `model_families` takes every model.
- **`load_adapter`** filters the cached `models`, `colliding`, `unnamed` and `skipped` with `in_group`, and `_apply_names` skips the `names` entries whose model is not in the group before validating them. An invalid entry thus stops one harness only. What the harnesses share must survive it: `load_adapter(…, names=False)` leaves `names` out, and the catalog reading, the login, the installation of the skills and `doctor`'s checks of the program and its login use it.
- **Known or not.** `adapter_types(installed_only=True)` lists an inheriting harness only when the commands of its parent's entry and of its own are both on `PATH` (either can have a command of its own), whether or not the entries are `optional`, and the program's cached catalog has a model of its group (offered, colliding or unnamed). The answer is kept in memory for the modification time and size of the catalog file, since `adapter_types` runs many times per cycle. An invalid `model_families` counts as the shipped one here, so that loading the adapter reports it. `absent_harness` follows from it, so the setting cards treat the harness as they treat one that is not installed. `adapters.absent_reason(main_checkout, harness)` returns the message of [F§3](agy-quota-groups_spec_functional.md#3-the-two-harnesses) for its three cases; `parse_type`, which looks only at the user's file as it does for `absent_harness`, and `models_cmd` use it.
- **Order of the checklists.** `settings_setup._build` creates them in the order of the card's harnesses, except that a parent comes before the harnesses that inherit it, so `agy3p` follows `agy` on a new card also when the phase names only `agy3p` or names it first. When `agy` is missing on a card that already has `agy3p`, as after the correction of an invalid Gemini entry of `agy.names`, its checklist is created directly above it (`checklists.position_above`); existing checklists are never moved.
- **`Error` on a setting card.** `boardsettings.record_installed` uses a new message, `SETTINGS_NO_MODELS` with the text of F§3, when the commands of the parent and of the harness are installed (`adapters.lacks_models`), the program's catalog has been read and the harness is absent. Before the first reading it reports nothing for the harness. `_program` names the parent's command when that one is missing, otherwise the harness's own, and falls back to `program(harness)`.

## 3. The catalog

There is one catalog file per program: `model_catalog.cache_path` maps the harness with `program`. `cached` returns the whole catalog and only `load_adapter` filters it.

- `refresh`, `refresh_for_doctor` and the `due` list of `dispatcher.catalog_refresh` never run `agy models` for an inheriting harness: `refresh` returns the cached catalog and `refresh_for_doctor` returns `None`. The synchronization of the checklists (`_CATALOG_SYNCED`) stays per harness. A reading that makes `agy3p` known creates no checklist: as for any new harness, `kankan doctor` or the next `kankan up` does.
- `doctor._named_catalog_checks("agy")` joins the skipped models and the unlisted `names` entries of all harnesses of the program, under `catalog:agy`. `doctor.check_harnesses` filters by the programs of the configured harnesses. It loads the adapter of an inheriting harness, reports it when invalid, and skips its program and login lines. `_overrides_harness` also counts a file that changes the parent.

## 4. Types that change harness

`model_catalog.moved_type(name, adapters)` returns the type of another harness of the same program with the same model name and effort, or `None`, also when that harness is not known.

- `parse_type` raises `TYPE_MOVED`, which names it, instead of the unknown-model message.
- `settings_setup._sync_checklist` posts `SETTINGS_MOVED` instead of `SETTINGS_RETICKED` or `SETTINGS_RETICKED_SEED` when the withdrawn type has moved, and also when no target is left, where today it posts nothing. The text is the one of [F§7](agy-quota-groups_spec_functional.md#7-existing-boards). `_sync_checklist` receives the adapters its callers have already loaded. This comment is posted before the checklist is rewritten: the old ticks, which show that the type moved, stay until it exists, so an interrupted run is repeated in full. The operation ID stays `retick-…`, so the comment is posted once. When `moved_type` finds nothing, today's behaviour stays. `CardSpec.moved` holds the types in force that moved, with their recorded path: a card judged before the synchronization, as after an upgrade, counts such a path as a choice in progress, so it gets neither `Error` nor the comment that the item is not offered. The dispatcher runs this for each harness after it starts, so an upgrade needs no migration step.

A running agent of a moved type keeps its instance name, its adapter and the model UID stored in its task, as for any withdrawn type.

## 5. The allowance

- **Reading.** `usage.parse_agy` classifies each group: `gemini` or `3p` by the prefix of its bucket IDs (`gemini` or `3p` followed by a hyphen, an underscore or a space), else by the word `gemini`, or `claude` or `gpt`, in the group's `name`, ignoring case; a group with the signs of both quotas counts for both, and so does anything else, also a group without a name. It returns the windows of each quota under `groups`, `{"gemini": {short, week}, "3p": {short, week}}`, each with today's most restrictive rule, and the merged windows under `short` and `week` as today. The validation of the buckets does not change.
- **Cache.** `usage.cache_key` hashes the program instead of the harness, so both harnesses share one entry, one lock, one thread and one reading; an `agy3p` entry with a `usage` of its own gets its own. The `env`, `files` and `from` of `model_check_home`, which decide the reading's environment and what it can see, are part of the key only when they differ from the shipped ones: a change for `agy3p` alone separates the readings, one for `agy` reaches both. With the shipped settings the keys do not change. `_entry` keeps `groups`, checking its windows like the others, also when a later reading fails. `usage.entry_of(data, adapter)` gives an adapter the windows of its `quota_group`. `view`, `resets`, `status_entries` and `refresh_due` (whose `_due` looks at the resets) read through it. It decides by the presence of `groups`, not by its content: with `groups`, a quota without windows is empty. An entry without `groups`, written by an earlier version, gives its merged windows to both until the next reading. An earlier version that shares the cache still finds `short` and `week`.
- An empty quota gives an unknown allowance with the reason `NOT_REPORTED`.

## 6. The login

`agent-login.json` holds programs. `mark_out`, `recover`, `note_expiring` and `harness_out` map their argument with `program`, and so do `boardsettings._login_entry` and `_mark_logged_out`. `login.out` keeps returning programs for the `Login` card and `kankan status`. The new `login.harnesses_out(paths)` returns every harness of those programs, found among the shipped adapters, and replaces it in the consumers that ask about a harness: `dispatcher`, `usage`, `teamreview`, `partners` and `inspector_dispatch`.

`login._instances` and `waiting_cards` compare programs. `Coordinator.run_command` maps the named harness before its checks, and `project_harnesses` leaves inheriting harnesses out.

## 7. Conversations and token counting

- Every comparison with the name `agy` in `launcher`, `inspector_run`, `teamreview`, `reviewloop`, `partners`, `costs` and `tokenusage` uses `adapters.program(harness)`, as do the screen layouts of the recovery, keyed by program in `resume_input.LAYOUTS` ([auto-resume T§2](auto-resume_spec_technical.md#2-modules-and-state)): equalities, inequalities, and also the membership tests in `partners.instances_with_sessions`, `reviewloop._Writer.add`, `costs._read_round` and `tokenusage._read`, with the table of readers in the last one. The records keep the harness, so `agy3p` conversations are found, continued and deleted like those of `agy`.
- **Shared store.** `costs._read_round` reads each distinct pair of program and store once and matches the sessions with the teammates of all its harnesses. `costs._read_lead` looks for a partner's sessions in the lead's stores when both have the same program. Otherwise a session would be counted once per harness, or as the lead's and the partner's.
- With a lead of the other harness, a partner starts in brief mode, as every `agy` partner does.
- The attribution of a session does not use its model: it follows the recorded conversation ID, the prompt marker and the folder, as today.

## 8. The Inspector

`inspector_dispatch.choose` compares programs for `exclude_harness`. A run blocked by a sign-out sets the new field `blocked_login` of its `Occurrence`, and then `blocked` covers the program too. Otherwise the retries would alternate between the two harnesses, since an Inspector's sign-out is not recorded in `agent-login.json`, and never reach another candidate. A run blocked by a usage limit blocks its harness only, as pauses do. An `inspector` state file without the field reads as `False`.

## 9. Compatibility and limits

- The board layout version does not change. An earlier kankan ignores a checklist whose name is not one of its harnesses.
- `yellow_dark` is one of Trello's label colours; [kanban_requirements T1](kanban_requirements.md) records the requirement that a label can have a dark variant.
- A new Google family whose ID starts with none of the `model_families` appears under `agy3p` until the list is extended, in kankan or in `agents.json`.
- The Antigravity limit screens do not say which quota is finished. This is not needed: an agent runs the models of one quota only.
- Accepted: an agent that finishes a card with a moved type counts as `agy`, also for usage limits.

## 10. Tests

The fake catalog already has Gemini, Claude and Orchestrator models, so the tests that install the fake `agy` know both harnesses. A second catalog with Gemini models only covers the account without `agy3p`, and the fake's `agy_usage` scenario covers the groups. The unit tests are per section above; the board tests follow the acceptance tests of [F§8](agy-quota-groups_spec_functional.md#8-acceptance-tests). F§8 test 5 combines the launcher's quota fixture with a second harness in the dispatcher tests. The two real groups are checked by hand with `kankan status` against `agy usage`.
