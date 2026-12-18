# The `devin` harness — technical specification

Implements [devin-harness F§1–§13](devin-harness_spec_functional.md). It changes [agents T§2](workflowagents_spec_technical.md#2-adapters) (adapter keys, types), [agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards) (setting cards, model checks, withdrawn combinations), [agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) (preference and the reason `no longer free`), [agents T§8](workflowagents_spec_technical.md#8-logged-out-harnesses) (login without a board command), [setting-tree T§1–§7](setting-tree_spec_technical.md) (levels per harness, entries with explicit parts), [strong-weak T§10](strong-weak_spec_technical.md#10-adapters) (templates without `{effort}`), [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview) (same-model teammates) and [workflow T§18.2](workflow_spec_technical.md#182-targets) (card instruction targets).

- New: the `devin` entry of `adapters_default.json`; `kankan/devin_catalog.py` (parsing and naming, pure); `kankan/models_cmd.py` (`kankan adapter models`).
- Changed: `adapters.py`, `model_catalog.py`, `settingtree.py`, `boardconfig.py`, `boardsettings.py`, `settings_setup.py`, `dispatcher.py`, `teamreview.py`, `partners.py`, `login.py`, `cardsections.py`, `agents_up.py`, `doctor.py`, `diag.py`, `cli.py`, `messages.py`, `docs/adapter-notes.md`, `aispecs/kanban_requirements.md`.

## 1. Evidence

Observed on 2026-12-17 with `devin 3000.17.20 (5f23852263c1)`, recorded in [adapter notes](../docs/adapter-notes.md) by the implementation:

- **Catalog.** `devin models list --format json` prints `{"families": [...]}`: each family has `family_label`, `slug` (`swe-2.1`, `claude-opus-5.5`, `fusion`), `aliases` and `variants`; each variant has `model_uid`, `label`, `cost_tier` (`Free`, `Low cost`, `Med cost`, `High cost`; missing on one model), `cost_summary` and token limits. 59 families, 1,375 models, 1,030 of them in `fusion`. Only 12 models have `cost_tier` `Free`, all single SWE models. A fusion pair whose sidekick is free has its own `cost_tier` (`High cost`) and `Sidekick: Free` in its `cost_summary`, which the text output shows as `Free]`; the text output must never be parsed for cost. The command takes about 1 second and needs the user's credentials.
- **Print mode.** `devin -p` reads the prompt from standard input, prints the answer on standard output and exits 0. `--permission-mode normal` rejects every tool call that needs confirmation ("rejected a tool call that requires confirmation"), so edits fail; `--permission-mode dangerous` approves all.
- **Workspace trust.** In a directory never opened interactively, `devin -p` exits 1 with "Refusing to run in an untrusted workspace"; `--respect-workspace-trust false` lifts it. Every kankan command passes it.
- **Process model.** By default Devin runs agents in a shared background daemon. `--process-model in-process` keeps the agent inside the command, so it inherits the command's environment (`HOME`) and dies with it. Every kankan command passes it.
- **Private home.** With `HOME` set to a temporary directory holding only a symbolic link `.local/share/devin/credentials.toml` to the user's credentials, `devin -p` answers, logged in, and reads none of the user's instruction files; it creates `.config/devin` and `.cache/devin` in that home. The check `Reply OK` with `swe-2-1-low` takes about 4 seconds and costs 12,544 input and 32 output tokens (from `--export`), most of it tool definitions.
- **Login.** `devin auth status` prints "Logged in (via Devin)" and the credentials file `~/.local/share/devin/credentials.toml`, exit 0.
- **Screen.** Ready: a composer line `❭ Ask Devin to build features, fix bugs, or work on your code` between two rules, and a footer `<model label> · bypass`. Working: `<spinner> Thinking · 1s (esc twice to interrupt)` and the composer `❭ Guide Devin while it works` (messages queue while working). A banner line `Pro · 100% remaining (resets in 9h 24m)` is always on screen. `/clear` empties the conversation and `/exit` ends the program. One `Enter` sent right after typed text was ignored; kankan pastes with bracketed paste, whose confirmation and resend ([agents T§5.5](workflowagents_spec_technical.md#55-writes-and-confirmed-delivery)) cover it, to be verified in the live run.
- **Skills.** `~/.config/devin/skills` holds the user's skills (one folder per skill).
- **Not observed:** usage-limit and quota screens, the logged-out screen, the logged-out output of `devin auth status`, the prompt-cache lifetime, the echo of a submitted prompt (assumed to start with the composer's `❭`, which [resume-prompt T§2](resume-prompt_spec_technical.md#2-reading-the-submitted-prompt-from-the-screen)'s `adapters.last_submitted_prompt` reads through `prompt_line`). The adapter ships what [§2](#2-the-adapter) says; the live run and later observations fill the adapter notes.

## 2. The adapter

**Implements F§2, F§9, F§10.** A `devin` entry in `adapters_default.json`:

| Key | Value |
|---|---|
| `optional` | `true` (new key, [§3](#3-an-optional-harness)) |
| `command` | `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous` |
| `full_access` | `--permission-mode dangerous` |
| `model_args`, `effort_args` | `--model {model}`; `[]` (the effort is part of the model UID, [§4](#4-models-and-types)) |
| `new_conversation`, `exit_command`, `submit_key`, `queue_while_working` | `/clear`, `/exit`, `Enter`, `true` |
| `ready`, `working`, `prompt_line` | `^❭\s` with the composer's ready text; `esc twice to interrupt`, `guide devin while it works`; `^\s*❭(\s|$)` |
| `limit`, `limit_reset`, `limit_line_prefix`, `limit_causes` | the generic patterns shared by the other adapters; no Devin-specific pattern until one is observed. The banner `… remaining (resets in …)` never matches a `limit` pattern (a unit test pins it) |
| `prompt_cache` | `estimated`, `lifetime_minutes` 5, `reporter` null |
| `version_command` | `devin --version` |
| `models_from` | `{"protocol": "devin-json", "command": ["devin", "--process-model", "in-process", "models", "list", "--format", "json"]}` |
| `model_check` | `devin --process-model in-process --respect-workspace-trust false --permission-mode normal --model {model} -p "Reply OK"` |
| `model_check_home` | `{"env": "HOME", "files": [".local/share/devin/credentials.toml"], "from": "~"}` ([§9](#9-model-checks)) |
| `login_check`, `login_check_confirms`, `login_check_out` | `devin auth status`; `true`; `[]` (any failure confirms) |
| `login_command`, `login_terminal` | `[]` (no board login); `devin auth login` (new key, [§10](#10-login)) |
| `logged_out` | `not logged in`, `devin auth login` (to be checked in the live run) |
| `label_color` | `purple` |
| `skills_dir` | `~/.config/devin/skills` |
| `teamreview` | `devin --process-model in-process --respect-workspace-trust false --permission-mode normal --model {model} -p` (prompt on standard input) |
| `partner`, `partner_fork`, `session_env` | `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model {model} -p`, report = end of standard output; `[]`; `""` |
| `makers` | the family-to-maker map of [§7](#7-makers-and-the-same-model) (new key) |
| `names` | `{}` (new key: the Devin list, [§5](#5-the-devin-list)) |

Validation changes in `adapters.py`:
- `effort_args` may be empty. When it is, the adapter is **effort-in-model**: `model_check`, `teamreview`, `partner` and `partner_fork` require `{model}` only and may omit `{effort}` (`_template(..., required=["model"])`); `{effort}` stays allowed.
- `CATALOG_PROTOCOLS` gains `devin-json`. A `devin-json` adapter takes its models only from the catalog ([§4](#4-models-and-types)); a `models` key in any layer is refused ("devin models come from its catalog; name them with `names`").
- `label_color` accepts `purple` (already matched by `_COLOR`).
- `MAX_COMBINATIONS` (200, the flat checklist's cap) applies to adapters with a `models` list only. A catalog adapter has no cap: its setting checklists are trees ([§6](#6-setting-trees)).

## 3. An optional harness

**Implements F§2 "An optional harness".** An optional adapter that fails to load (an invalid Devin list) is left out of `boardsettings.adapters_for`, as if not installed, so the other harnesses go on; `parse_type` of its types raises its `config_error`, and `doctor` names it. `adapters.installed(adapter)` is `shutil.which(adapter.command[0]) is not None`. `adapter_types(main_checkout)` gains `installed_only=True` (the default): an adapter with `optional: true` that is not installed is left out. Every caller listed by `rg adapter_types` keeps the default, so the `devin` checklists, the `only use devin…` items, `doctor`'s checks and the login checks ignore an absent Devin. `kankan adapter check` and the type parser use `installed_only=False`. `model_catalog.parse_type` on a type of a known but absent harness raises `config_error` with `HARNESS_NOT_INSTALLED` ("the devin harness is not installed"); `agents_up` passes it through. An adapter that is not optional and not installed keeps today's behaviour.

## 4. Models and types

**Implements F§3, F§4.** `ModelDefinition` gains optional keys, all absent for Claude Code and Codex: `name` (the model name of the type), `levels` (the eight tree values of [§6](#6-setting-trees)), `cost` (`free` or `paid`), `kind` (`single` or `fusion`), `maker`, `version_key` (the numbers of the version, for tree order). A fusion model's `family` and `version` are its lead's, which is what [§7](#7-team-review-and-review-preference) compares. `AgentType` gains `model_name`; `AgentType.name` is `<harness>-<model_name>-<effort>`, where `model_name` is `name` when present and the compact name otherwise, so Claude and Codex names are unchanged.

**The type format** ([agents T§2.3](workflowagents_spec_technical.md#23-types)) becomes `^([a-z][a-z0-9]*)-([a-z][a-z0-9]*)-([a-z]+)$`: harness, model name, effort. `parse_type` finds the adapter, then:
- for a catalog adapter with names (Devin), looks the name and effort up in a map built once per adapter load, `(model_name, effort) → slug`; an unknown name gives `TYPE_UNKNOWN_MODEL` with a hint to run `kankan adapter models devin`;
- otherwise splits the model name with today's `([a-z]+)(\d*)([a-z]*)` and applies today's checks and messages.
The same regex replaces the private copies in `settingtree.py` and `cardsections.py` (`cardsections.type_key` returns `(harness, model_name, effort)` for a Devin type and today's five parts otherwise; a Devin heading target is a full type or `devin-<model name>`, matched exactly, and its specificity counts the model name as family and version).

**Parsing the catalog** (`devin_catalog.parse(data) -> dict[str, ModelDefinition]`, pure, in the catalog's order):
1. Tokens of a slug or UID: split on `-` and `.`, with a leading `claude` dropped.
2. A single model of family slug *F* and UID *U*: the **rest** is *U*'s tokens minus *F*'s tokens (each token of *F* removes one occurrence; order kept). From *F*: `family` = its first token; `version` = the following tokens that contain a digit, up to the first letters-only token, joined (`55`, `v41`, `k31`, or empty), with its sort key the numbers of those tokens (`(5, 5)`, `(4, 1)`); the remaining tokens of *F* start the `variant`. From the rest: the speed word (`fast`, `lightning`, `priority`), the effort word (`none`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `ultra`; `default` when absent), and the other tokens appended to the `variant`. Two speed or two effort words, or a rest that does not contain *F*'s first token in *U*, make the model **unnamed**. `name` = `family + version + variant + speed`.
3. A fusion model `fusion-<lead>-sidekick-<sidekick>`: the lead's family slug is the longest single family slug whose tokens are all in the lead's tokens with the first in place; the lead is parsed as in step 2 (a lead need not be a listed single model); the sidekick must be a listed single model. `name` = `f + lead name + sidekick name + sidekick effort` (the effort omitted when `default`); `effort` = the lead's; `lead` = the lead's family and version.
4. `cost` = `free` when `cost_tier` is `Free`, otherwise `paid`. `display` = `label`. `efforts` = `[effort]`: one model per UID, so a type is one UID. A model whose `variant` is `base` or whose `version` is `noversion` (the shown words of [§6](#6-setting-trees)) is skipped like an unnamed one.
5. Unnamed models, and models whose `(name, effort)` another model also has, are left out and returned in `skipped` with the reason, for `doctor`. With the catalog of [§1](#1-evidence), every one of the 1,375 models is named, no two alike, the longest type has 51 characters.
6. A malformed answer (not the documented shape, no family, a non-string UID) raises `ValueError`, as `parse_catalog` does.

**Validation.** Devin definitions do not go through `normalize_models`, whose rules (version of digits and dots, variant of letters, one compact name per model, a nonempty list) fit model lists with several efforts. `devin_catalog.validate` checks them instead, both after parsing and when the cache is read: `family` `[a-z]+`; `version` and `variant` `[a-z0-9]*`; `name` `[a-z][a-z0-9]*`; one effort `[a-z]+`; `levels` holding the eight levels; `cost`, `kind` from their two values; `(name, effort)` unique. An empty model list is valid for a `devin-json` adapter (the catalog not read). `model_catalog._ordered` and `version_key` are not used for it: `offered_types` lists its models in tree order ([§6](#6-setting-trees)).

**Reading and caching.** `model_catalog._probe_catalog` handles `devin-json` by running the command with standard input closed and parsing its standard output. The cache `~/.cache/kankan/v2/devin-models.json` keeps the models with `observed_at` and the Devin version, like the others, plus `ok_at`, the time of the last successful reading. There is no shipped list: a `devin-json` adapter whose catalog was never read has no models, so `offered_types` is empty and `parse_type` raises `config_error` `DEVIN_CATALOG_UNREAD`. `refresh` and `refresh_for_doctor` probe `devin-json` (the guard that leaves non-`json` protocols to doctor admits it); with `--process-model in-process` the command took 0.7 seconds, within doctor's 3 seconds. A failed reading keeps the cache; with no cache, `refresh_for_doctor` falls back to nothing (no file, no shipped list), saves nothing and reports `DEVIN_CATALOG_UNREAD`. `load_adapter` applies the names of [§5](#5-the-devin-list) to the cached models.

**The daily reading** (F§7). The dispatcher's other duties ([agents T§6.7](workflowagents_spec_technical.md#67-other-duties)) gain `catalog_refresh`: for each installed adapter with a `devin-json` catalog whose `ok_at` is older than 24 hours, and at most once an hour per harness after a failure, it calls `refresh(force=True)` in its background thread, outside every lock. `doctor` refreshes it in each run ([doctor-model-refresh T§2](doctor-model-refresh_spec_technical.md#2-discovery-and-publication-f3)) and warns with `DEVIN_CATALOG_STALE` when `ok_at` is older than 48 hours. A refresh that changes the models hash is handled as in [§6](#6-setting-trees), "Catalog changes".

## 5. The Devin list

**Implements F§3 "The Devin list", F§4 "Given names", "Errors", "Renaming".** The adapter key `names` maps a Devin model UID to `{"name": str, "effort": str, "maker": str}`, every field optional (`effort` defaults to the derived effort). `load_adapter` validates it: `name` must match `[a-z][a-z0-9]*`, `effort` `[a-z]+`, `maker` `[a-z][a-z0-9]*`; a given `(name, effort)` equal to another entry's or to another model's derived pair is a `config_error` naming the entry. An entry whose UID the catalog does not list has no effect and is returned for `doctor` (`DEVIN_NAME_UNLISTED`). A given name or maker replaces the derived one in the model's `ModelDefinition`; the tree levels are unchanged.

**Renames.** The value in force and the seed of a Devin harness are stored with the model UID beside the type name: `board-settings.json` gains `models[<card key>][<harness>] = <uid>`, and the seeds in `config.json` keep their type names. When a settings judgement or `record_checks` (in the dispatcher or `doctor`) finds a type in force that no longer parses but whose stored UID is still offered under another name, it replaces the type by the new name in the value in force, in the type chosen while free and in the saved `kankan up` types of `config.json`, under the project lock and before the judgement reads the checklist, and posts `SETTINGS_RENAMED` ("devin: `<old>` renamed `<new>`") with `comment_once` (op-id `rename-<card>-<uid>-<new>`). The checklist is untouched, since its path is the same. Implementer labels naming the old type follow [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label)'s handling of a type that no longer serves the phase. A name pointed at another UID keeps the type. Instances holding a card keep the UID they started with: today the launcher parses its lease's type at each start ([agents T§5.2](workflowagents_spec_technical.md#52-the-step)), so the activation stores the model UID in the instance state (`task.model`), and `launcher` starts the agent with it while the task lasts and with the type's current UID for the next task. The model check of the new UID runs before its first use ([§9](#9-model-checks)).

## 6. Setting trees

**Implements F§8.** `settingtree` generalizes from four fixed levels to the levels of an adapter:

- `Tree.of(offered, parts=None, levels=LEVELS)`: with `parts`, each offered name comes with its level values; without, today's split of the name. `LEVELS` stays the default; `DEVIN_LEVELS = ("cost", "kind", "family", "version", "variant", "speed", "effort", "sidekick")`.
- `_shown(level, value)` maps an empty value to `base` (variant), `standard` (speed) and `noversion` (version; `none` is an effort); the sidekick of a single model is empty and, with only single models below, is a single value and never shown. A fusion sidekick value starts with `+`, so it never equals an item of another level.
- **Order.** For a tree with parts, each level has its own order instead of first appearance: `cost` free, paid; `kind` single, fusion; `family`, `variant` and `sidekick` the catalog's first appearance; `version` newest first by its sort key ([§4](#4-models-and-types)), `noversion` last; `speed` standard, then the catalog's order; `effort` `max`, `xhigh`, `high`, `medium`, `low`, `minimal`, `none`, then `default`. The catalog's own order is not usable there: it lists Opus versions as 5.5, 4.7, 4.8, 5, 4.6 and SWE-2.1 efforts as low, medium, none, high. `offered_types` of a catalog adapter returns the types in that order, so setting-tree F§2's order holds.
- `path_of`, `deeper`, `names_path` and `truncated` walk `self.levels`. `names_path(type_name, ticked)` takes the tree's entry for the type when present, and the type's stored path otherwise ([below](#catalog-changes)).
- `boardconfig.CardSpec.harnesses[harness]` carries the offered names and, for a catalog adapter, their parts and the levels (built from `ModelDefinition.levels`). The help text ([setting-tree T§5](setting-tree_spec_technical.md#5-help-text)) adds `SETTINGS_HELP_DEVIN` ("devin: choose free or paid models first, then a single model or a fusion of a lead and a sidekick") on a card with a `devin` checklist.
- Item names hold no `-` (the `flat` test is unchanged) and the tree reads them through `boardconfig.item_name` as today.

**Sizes.** With the catalog of [§1](#1-evidence), the open level has at most 15 items (families) and a path at most 8, so a tree step writes at most about 25 items and stays within the client's 90 attempts per 10 seconds ([setting-tree T§4](setting-tree_spec_technical.md#4-the-tree-step)). A unit test on a fixture copy of that catalog pins both numbers.

### Catalog changes

`SettingsState` gains `paths[card_id][harness] = {"type", "path"}`: the value in force and its shown path as kankan last wrote it or the judgement read it complete (`boardsettings.stored_path`, `remember_path`). In each cycle the dispatcher's `catalog_refresh` compares the cached models hash with the one this project's checklists were last brought to (in memory, per project and harness, so once after the dispatcher starts and after another project's reading too) and, when they differ, calls `settings_setup.sync_catalog(project, harness)` in its background thread. It takes `settings-construction.lock` without waiting and returns False when busy or when the board cannot be read, and the next cycle tries again. It does not judge the cards first (their checklists still show the old catalog's paths) and, per checklist of that harness, uses `_sync_checklist`, which `kankan up` and `doctor` also run:
1. **moved path:** the ticked items equal the stored path of the value in force, which is still offered at another path (its cost changed, or a level appeared and the old path reads incomplete or invalid): write `path_of(value)` with `_tick`'s tick-before-delete order, no comment (the refusal of [§8](#8-free-models) comments when the change matters);
2. **withdrawn:** the value in force is no longer offered: today's `_sync_checklist` handling (the value in force, else the seed, else the empty tree, with `SETTINGS_RETICKED`);
3. **open levels:** an incomplete or empty checklist is brought to its new layout by the next tree step, as today.
Rules 1 and 2 update `paths`.

## 7. Makers and the same model

**Implements F§6.** `adapters.maker(adapter, model)`: the model's `maker` when set (from `names`); else `adapter.makers[family]` (Devin: `claude`, `opus`, `sonnet`, `haiku`, `fable` → `anthropic`; `gpt` → `openai`; `gemini` → `google`; `swe` → `cognition`; `kimi` → `moonshot`; `glm` → `zhipu`; `grok` → `xai`; `deepseek` → `deepseek`; `nemotron` → `nvidia`); else `adapter.maker` (new key: `anthropic` for `claude`, `openai` for `codex`); else the family. For a fusion model, the lead's family.

`adapters.model_identity(agent_type) -> (maker, family, version digits)`, the lead's for a fusion model. Two types run the **same model** when their identities are equal.

- **Review preference** ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type) rule 4): `dispatcher.preference` becomes `(same maker, same harness, fewest instances, order of up)`, where *same maker* compares `maker` of the candidate with that of the implementer label's type (read through `labels.implementer_label_type`, so `impl: <type>` and a bare type label of an earlier version both count, [workflow T§8.1](workflow_spec_technical.md#81-the-implementer-label)); a label whose type is no longer offered contributes its harness only (same maker = 0 for all).
- **Team review** ([skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview)): `teamreview.py` skips, after the own-harness rule, a teammate whose `model_identity` equals the caller's type's, with the note `TEAMREVIEW_SAME_MODEL` ("`<type>`: same model as the caller").
- The other harness rules are unchanged.

## 8. Free models

**Implements F§7.** `board-settings.json` gains, beside the value in force, `chosen_free[<card key>][<harness>]`: `true` when kankan applied the value (a judged complete path, a seed, a conversion) while its model's `cost` was `free`; `false` otherwise, and after an acceptance.

- **Refusal.** `boardsettings.cost_refused(key, harness)` is true when `chosen_free` is true and the current model's `cost` is `paid`. The judgement of each card adds the problem `SETTINGS_NO_LONGER_FREE` with a new `Error` cause `cost`, posted once per (card, type) with members notified (`notify.members`), and removed when the refusal ends. The dispatcher's rule 2 ([agents T§6.3](workflowagents_spec_technical.md#63-choosing-a-type)) gains the reason `no longer free`, after `not verified`; `teamreview` skips such a teammate with `TEAMREVIEW_NOT_FREE`, and `partner start` refuses such a partner type with the same text. Holders are not touched.
- **Skills.** `skill_install` already installs into every adapter's `skills_dir` among the adapters it is given; its callers pass the installed ones ([§3](#3-an-optional-harness)), so Devin gets kankan's skills in `~/.config/devin/skills` once installed.
- **End.** A new complete path recomputes `chosen_free`. `agents_up` naming, for a phase, the type in force whose refusal is active sets `chosen_free` to `false`, removes the `cost` `Error` and posts `SETTINGS_COST_ACCEPTED` ("applied: `<type>`, cost accepted, from the next task"). Its report gains `cost_accepted` (`<card key>=<type>` per acceptance) and `free` (the free types it names), printed as `cost accepted: …` and `free models: <type> (free), …` after the assignment, which stays copyable. A model that is free again ends the refusal at the next judgement.
- **Marks.** `diag.status`, `agents_up` and `doctor` append ` (free)` to a Devin type whose `cost` is `free` (`messages.FREE_MARK`). In `kankan status` the phase line starts with the `kankan up` assignment, which stays copyable ([status-format T§2](status-format_spec_technical.md#2-text-diagstatus_text)): the mark follows the type's description, `({display} {effort}, max {max}) (free)`, and `kankan status --json` gives each type a `cost` next to `effort`.

## 9. Model checks

**Implements F§9.** `model_check_home` gains `from` (default: the harness's home variable's own value, today `CODEX_HOME`): each `files` entry is a relative path linked from `<from>/<path>` to `<private home>/<path>`, parents created. For Devin, `HOME` is the private home and `~/.local/share/devin/credentials.toml` is its only link. The private home is the probe's only root: the inherited `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_STATE_HOME` and `XDG_CACHE_HOME` are removed, and each quoted value of the TOML credentials file is redacted from the probe's output. Devin's checks are classified (`boardsettings.classified`: a named catalog, even without `model_rejected` patterns), so an unrecognized failure is `failed` and retried rather than a lasting rejection. Otherwise the check's result is read as today ([Claude model-check amendment](claude-model-checks_spec_technical.md#1-probe-classification)): `model_rejected` gets Devin's unknown-model message once observed. The cache key already includes the harness version, so each Devin update checks the effective combinations again. The template has no `{effort}`, and the key's effort is the type's.

## 10. Login

**Implements F§10 "Login".** `login.py`: an adapter with an empty `login_command` and a `login_terminal` gets, on the `Login` card, `LOGIN_DESC_TERMINAL_ONLY` ("run `devin auth login` in a terminal of `<host>`; add `--force-manual-token-flow` on a machine without a browser; kankan offers no login from the board for devin, since its token would be readable on the board") instead of `LOGIN_DESC_BOARD`. A `login devin` comment gets the same text through the existing `LOGIN_NO_COMMAND` branch, which is reworded to use it. Detection and recovery are unchanged: `login_check` passing after a terminal login ends the logout.

## 11. Other surfaces

- **`kankan adapter models <harness> [--free] [--json]`** (`models_cmd.py`, wired in `cli.py`): reads the cached catalog (no board, no lock, no refresh); one line per model: UID, type name (or `needs a name: <reason>` for a skipped model), `free` or `paid` (Devin's `cost_summary` is not cached). `--json` prints `[{uid, type, display, cost, kind}]`. For a harness without a catalog it lists the adapter's types.
- **Display** of claim comments, `status` and review headers uses `ModelDefinition.display`, the catalog's label, unchanged code.
- **Prompt cache** `estimated` with 5 minutes; the expiry text of an `estimated` harness is already marked as an estimate.
- **`Workflow` items** (`only use …`) and implementer labels use type names unchanged.
- **Messages** in `messages.py`: `HARNESS_NOT_INSTALLED`, `DEVIN_CATALOG_UNREAD`, `DEVIN_CATALOG_STALE`, `DEVIN_NAME_UNLISTED`, `DEVIN_MODEL_SKIPPED`, `SETTINGS_RENAMED`, `SETTINGS_NO_LONGER_FREE`, `SETTINGS_COST_ACCEPTED`, `SETTINGS_HELP_DEVIN`, `TEAMREVIEW_SAME_MODEL`, `TEAMREVIEW_NOT_FREE`, `LOGIN_DESC_TERMINAL_ONLY`, `FREE_MARK`.
- **Board requirements:** [kanban requirements](kanban_requirements.md) T1's usage notes that the `impl: <type>` implementer labels of Devin types are `purple`; C8's usage notes that a Devin open level has up to about 15 items. No new endpoint.

## 12. Test strategy

Unit tests (no Devin needed), with a fixture `tests/fixtures/devin-models.json` trimmed from the observed catalog (all families, a few dozen models including fusion pairs, free models, `claude-5-fable-*`, `nemotron-3-ultra-*`, `glm-5-2-*-1m`, `deepseek-v4-1-flash-1017-*`, `muse-wonder-1-0-*`, `adaptive`) and one full copy for the size test:
- `devin_catalog.parse`: the examples of F§4, fusion names, `cost`, skipped and duplicate models, malformed input; the full copy names all 1,375 models uniquely, open levels ≤ 15, paths ≤ 8.
- Types: the new regex; `parse_type` for Claude, Codex (unchanged messages) and Devin; `cardsections` targets.
- Adapters: effort-in-model templates; `optional` and `installed`; `models` refused for `devin-json`; `names` validation and conflicts; `model_check_home.from`.
- `settingtree` with `DEVIN_LEVELS`: automatic levels (`free` → `21`, `medium`), `base`/`standard`/`noversion` items, the per-level order, sidekick level, reads and edits; today's four-level tests unchanged.
- `boardsettings`: `chosen_free`, refusal, acceptance through `up`, recovery when free again; renames of value in force and seeds; `sync_catalog` moved and withdrawn paths.
- Dispatcher preference by maker; `teamreview` same-model and not-free skips; partner brief mode for Devin.
- Login card text without a board command; the limit patterns do not match the usage banner; `last_submitted_prompt` on a Devin working screen returns the echoed prompt.
- Board tests with `FakeTrello`: F§12 tests 1–13 (test 12 as a login board test, test 13 with a changed `--version`) with a fake `devin` on `PATH`: `tests.helpers.enable_devin` writes a `devin` script running `tests/fakes/fake_agent.py --type=devin` (the fixture catalog for `models list`, `auth status`, `-p` answers) and saves the parsed catalog. `tests/conftest.py` takes every directory holding a real `devin` off `PATH`.

The [live release check](../docs/developer-manual.md#35-live-run-with-real-agents) gains a Devin agent on a free model, which confirms the screen patterns, delivery, the echo of a submitted prompt, `/clear`, `/exit` and the logged-out output, recorded in the adapter notes.
