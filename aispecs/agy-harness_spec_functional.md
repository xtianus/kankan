# The `agy` harness — functional specification

Card [`ltZj5taU`](https://trello.com/c/ltZj5taU). This feature adds Google Antigravity CLI (`agy`) as a fourth harness beside Claude Code, Codex and Devin. It amends [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters), [F§3](workflowagents_spec_functional.md#3-agent-types), [F§4.1](workflowagents_spec_functional.md#41-the-cards), [F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up), [F§4.5](workflowagents_spec_functional.md#45-model-checks), [F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations), [F§5.3](workflowagents_spec_functional.md#53-prompt-cache), [F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card), [skills F§4](workflowskills_spec_functional.md#4-team-review), [workflow F§6.6](workflow_spec_functional.md#66-review), [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness), [card-cost F§2.1](card-cost_spec_functional.md#21-the-four-kinds-of-tokens) and [strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off). The changes are listed in [§11](#11-changes-to-the-current-specification). The Claude and GPT models of Antigravity belong to a second harness, `agy3p`, which runs the same program: [agy-quota-groups F](agy-quota-groups_spec_functional.md) says which models and quota each has, and prevails over this file where they differ.

## 1. Scope and decisions

Antigravity CLI (`agy`) runs Google DeepMind's Gemini models and, on paid plans, partner-provider models such as Claude behind one command-line program. Its available model list depends on the signed-in account's plan: the free plan currently offers two models (Gemini Helium and Gemini Hydrogen, each in four effort levels), while paid plans add models such as Gemini Neon, Gemini Carbon, Claude Opus, Claude Sonnet and Orchestrator. Its model IDs carry the effort level (for example `gemini-helium-high` and `gemini-4-hydrogen-medium`), and some model IDs have no numeric version.

Design choices proposed for approval:
1. **Optional harness.** Like `devin`, `agy` is known only on a machine where the `agy` command is installed ([§2](#2-the-harness)).
2. **Live account catalog.** kankan reads the models offered by `agy models` for the signed-in account, caches the last reading across restarts, and refreshes it daily and on every `kankan doctor` ([§3](#3-the-offered-models)). Upgrading to a paid plan automatically exposes the new models without changing kankan.
3. **Type names and standard choice tree.** An `agy` type is `agy-<model-name>-<effort>`, derived from `agy`'s model IDs with optional user-given aliases in the adapter configuration ([§4](#4-type-names)). Setting cards use the standard four-level choice tree (`family`, `version`, `variant`, `effort`) after the `agy enabled` switch ([§5](#5-setting-cards)).
4. **Quota-bound allowance, not free types.** Even on Antigravity's free plan, `agy` models consume the account's shared quota (`agy usage`) and stop when it reaches 0%. `agy` types are therefore not marked `(free)` in kankan's Devin sense: they participate in usage allowance, usage precedence, usage reserve and `Global Commands` pause-until-reset like Claude Code and Codex ([§7](#7-usage-allowance-reserve-and-global-pause)).
5. **Board login supported.** Because `agy login --no-browser` uses a one-time OAuth authorization code rather than a permanent token, kankan supports logging in to `agy` from the `Login` card (`login agy` followed by `code: <code>`), in addition to terminal login ([§10](#10-login-usage-limits-and-the-agents-screen)).
6. **Distinct label colour.** Agent labels for `agy` types use the Trello colour `yellow`, distinct from Claude's `orange`, Codex's `green` and Devin's `purple`.

## 2. The harness

`agy` is a harness like `claude`, `codex` and `devin` ([agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters)), with an adapter shipped with kankan and overridable in the same layers (`~/.config/kankan/agents.json` and `kankan.tune/agents.json`). Its agents run with full access (`agy --dangerously-skip-permissions`), start a new conversation with `/clear` and exit with `/exit`. kankan installs its skills into Antigravity's personal skill folder (`~/.gemini/config/skills/`), as for the other harnesses.

**An optional harness.** kankan knows the `agy` harness only on a machine where the `agy` command is installed. Without it, nothing changes on the board: no `agy` checklist on any setting card, no `do not use agy…` items on newly normalized cards, no `agy` pause or reserve items on `Global Commands`, and no warning from `kankan doctor`. A `kankan up` naming an `agy-…` type there is refused with `config_error` and "the agy harness is not installed". Once installed, `kankan doctor` or the next `kankan up` adds the `agy` checklist to every setting card, the four phase cards included, with the switch `agy enabled` unticked unless `kankan up` assigns `agy` there ([harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists)).

**Labels.** The phase agent labels of `agy` types (`analysis: `, `impl: `, `review: `, `integ: `) have the colour `yellow`, distinct from Claude's `orange`, Codex's `green` and Devin's `purple`.

**What Antigravity reads.** An `agy` agent reads, besides kankan's skills, the instruction files and customizations Antigravity reads by itself, which include the project's `AGENTS.md`, `GEMINI.md` and `.agents/` folder and the user's `~/.gemini/AGENTS.md`, `~/.gemini/GEMINI.md` and `~/.gemini/config/` folder. kankan neither adds nor hides these files, as with the other harnesses.

## 3. The offered models

**Live catalog.** kankan offers every model listed by `agy models` for the signed-in account. A model that appears in `agy models` (for example after upgrading to a paid subscription or when Antigravity releases a new model) is offered from the next catalog reading, and a model that disappears from it is withdrawn ([agents F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations), [setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan)).

**Daily check.** kankan reads `agy`'s catalog at least once a day while an instance runs, and in every `kankan doctor`. When the catalog cannot be read, kankan keeps the last state it read, invalidates nothing, and retries at its next reading. `kankan doctor` warns when the last successful reading is older than two days.

**The catalog not read yet.** kankan keeps the last catalog it read, also across restarts. Until it has read the catalog once (for example on a first start with `agy` logged out), kankan offers no `agy` type. The `agy` harness takes no card, `kankan up` naming an `agy` type is refused with "agy's catalog has not been read yet", `kankan doctor` says so, and the `agy` checklists stay as they are until the first reading.

**The `names` list.** An optional `names` map in the `agy` adapter's configuration (`~/.config/kankan/agents.json` or `kankan.tune/agents.json`) gives a custom type name to an `agy` model ID ([§4](#4-type-names)) and may state its maker ([§6](#6-independent-review-team-review-partners-and-inspector)). It never limits what is offered. An entry whose model ID the catalog does not list has no effect, and `kankan doctor` names it.

**Listing models.** `kankan adapter models agy` prints every model currently in `agy`'s catalog, one model per line, with no header line. Each line starts with the model's kankan type name, padded to the width of the longest type shown so that the model IDs start in one column, followed by the `agy` model ID and its display name.

## 4. Type names

**Format.** An `agy` type is `agy-<model-name>-<effort>`, where `<model-name>` is made of lowercase letters and digits starting with a letter, as in [devin-harness F§4](devin-harness_spec_functional.md#4-type-names).

**Derived names.** kankan derives the type name from each model ID returned by `agy models`:
- A trailing effort word (`none`, `low`, `medium`, `high`, `xhigh`, `max`) becomes `<effort>`; a model ID with no effort suffix gets `default`.
- A leading `claude-` prefix is dropped (matching Claude Code and Devin), and the remaining parts without `-` or `.` form `<model-name>`.

Examples (current free-plan models and documented paid-plan models):

| `agy` model ID | Display name | Agent type |
|---|---|---|
| `gemini-helium-high` | `Gemini Helium (High)` | `agy-geminihelium-high` |
| `gemini-helium-xhigh` | `Gemini Helium (XHigh)` | `agy-geminihelium-xhigh` |
| `gemini-4-hydrogen-medium` | `Gemini Hydrogen (Medium)` | `agy-gemini4hydrogen-medium` |
| `gemini-4-neon-xhigh` | `Gemini Neon (XHigh)` | `agy-gemini4neon-xhigh` |
| `gemini-3-8-flash-medium` | `Gemini 3.8 Flash (Medium)` | `agy-gemini38flash-medium` |
| `claude-opus-5-5-high` | `Claude Opus 5.5 (High)` | `agy3p-opus55-high` |
| `claude-sonnet-5-5-medium` | `Claude Sonnet 5.5 (Medium)` | `agy3p-sonnet55-medium` |
| `orchestrator` | `Orchestrator` | `agy-orchestrator-default` |

A model that a future catalog brings and that kankan cannot name, or two models that would derive the same type name, are not offered until a `names` entry names them, and `kankan doctor` names them.

**Given names.** An entry in `names` gives a type name of the user's choice (and optionally an effort) to a model ID, replacing the derived name so each model has one type name. An invalid name, or a collision with another entry or another model's derived name, makes the `agy` adapter invalid: the `agy` harness stops with `config_error`, `kankan doctor` names the entry and the reason, and the other harnesses go on.

**Display.** Claim comments, `kankan status` and review headers show the model's display name from `agy models`, for example "with agy `Gemini Helium (High)`/`high`".

**Renaming and remapping.** Adding, changing or removing a `names` entry renames the type without changing the setting cards' paths; the values in force follow the model under its new name, and each affected setting card gets the comment "agy: `<old>` renamed `<new>`". An implementer label naming the old type is handled as a label whose type no longer serves the implementation phase ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). Pointing an existing name at another `agy` model keeps the type: running instances finish their current card with the model they started with, the next card uses the new model, and the new model is checked before its first use.

## 5. Setting cards

**The `agy` checklist.** On each of the six setting cards, the `agy` checklist starts with the switch `agy enabled` ([harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists)), followed when ticked by the standard four-level choice tree ([setting-tree F§2](setting-tree_spec_functional.md#2-the-levels)): `family`, `version`, `variant`, `effort`.

- Levels with a single option are chosen automatically and not shown.
- When a family contains both models with a numeric version and models without one, the `version` level shows `noversion` for the models without a version (for example, on the free plan all models share the `gemini` family, so `family` is chosen automatically; `version` shows `noversion` for Gemini Helium and `4` for Gemini Hydrogen; under each version there is only one variant, so `variant` is chosen automatically and leads directly to the efforts `xhigh`, `high`, `medium`, `low`).
- When a paid plan adds other families (such as `orchestrator`, or `opus` and `sonnet` on the `agy3p` checklist) or other versions and variants (such as `gemini-4-neon` and `gemini-4-carbon` under version `4`), those options appear in their respective levels at the next catalog reading.
- Efforts are ordered highest first (`max`, `xhigh`, `high`, `medium`, `low`, `none`, `default`).

**`kankan up`, `Workflow` checklist and card instructions.** `kankan up` accepts `agy` types like the other harnesses (for example `kankan up analysis=claude-opus55-medium:2,agy-geminihelium-high:1`), ticks `agy enabled` and writes the complete path. When `agy` is installed, normalization adds `do not use agy for <phase>` for each phase to the `Workflow` checklist of newly normalized cards, including phases where `agy` is disabled ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)). Agent headings (`## agent: agy`, `## agent: impl agy`, `## agent: agy-geminihelium-high`, and so on) are valid whenever `agy` is installed, and the `Instructions` card lists `agy`.

## 6. Independent review, team review, partners and Inspector

**Maker and independent review.** Because Antigravity can run both Google models and partner-provider models such as Claude on paid plans, kankan tracks each `agy` model's **maker** as in [devin-harness F§6](devin-harness_spec_functional.md#6-the-same-model-in-another-harness): `gemini` and `orchestrator` are Google's; `claude`, `opus`, `sonnet`, `haiku` and `fable` are Anthropic's; `gpt` is OpenAI's; any other family stands for its own maker unless a `names` entry states it. In `Review`, kankan prefers a reviewer whose model has another maker than the implementer's, then another harness, then the usual order ([workflow F§6.6](workflow_spec_functional.md#66-review)).

**Team review.** An `agy` type ticked on `Team Review Agents` is asked as a teammate like the other harnesses, both in analysis (single round) and in implementation (multi-round loop and single return round, continuing its conversation across rounds) ([skills F§4](workflowskills_spec_functional.md#4-team-review), [teamreview-loop F](teamreview-loop_spec_functional.md)).

**Partners.** An `agy` type may serve as a lead or as a partner on `Partner Agents`, and supports continuing a partner conversation ([partner-continue F](partner-continue_spec_functional.md)). Because `agy` has no command-line option to fork a conversation, an `agy` partner always starts in brief mode: it receives the written brief and context file, also when the lead is an `agy` agent ([strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off)).

**Inspector.** When `inspector_enabled` is `yes`, `agy` participates in Inspector candidate selection like Claude Code and Codex ([inspector F§1](inspector_spec_functional.md#1-when-kankan-inspects-an-error)), running with restricted read-only tools, a private home and a scratch directory ([inspector F§2](inspector_spec_functional.md#2-investigation)).

## 7. Usage allowance, reserve and global pause

**Allowance.** kankan reads `agy`'s quota with `agy usage` at the same intervals as the other harnesses (before dispatch when stale and at least every 15 minutes in the background), costing no tokens and leaving no conversation in history ([harness-usage F§3](harness-usage_spec_functional.md#3-when-the-allowance-is-read)).

| Harness | Short window | Long window |
|---|---|---|
| Antigravity (`agy`) | 5 hours (when reported) | week |

- On plans that report only the weekly window (such as the free plan), the short window counts as 100% left with no known reset, as [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness) specifies for an unreported window.
- When `agy usage` reports the groups `Gemini Models` and `Claude and GPT models`, the allowance of `agy` is the first group's and that of `agy3p` the second's ([agy-quota-groups F§4](agy-quota-groups_spec_functional.md#4-allowance-reserve-and-pauses)). A group that kankan does not recognize counts for both, with the lowest remaining percentage per window and its reset time.
- Because `agy` models consume quota even on the free plan, they are never treated as Devin-style free types: at 0% left in a reported window, `agy` stops taking new cards until that window resets, and `kankan status` shows `agy allowance used up, resets YYYY-MM-DD hh:mm`.

**Usage reserve and `Global Commands`.** When `agy` is installed, it participates in usage reserve ([usage-reserve F](usage-reserve_spec_functional.md)) and `Global Commands` ([global-pause F](global-pause_spec_functional.md)): `Global Commands` includes the pause, pause-until-reset and `reserve agy …` items for `agy`, and `usage_limits` in `kankan.tune/config.local.properties` accepts `agy`.

## 8. Token usage per card

kankan counts the tokens used by `agy` agents, `agy` team review teammates and `agy` partners from Antigravity's local conversation transcripts, and includes them in `card-cost.md`, the finished-card comment and `kankan card cost` ([card-cost F§2](card-cost_spec_functional.md#2-what-is-counted)).

Antigravity reports input tokens, output tokens and cache read tokens, and does not report cache write tokens separately. In token tables, the `cache write` column therefore shows `–` for `agy` rows, as it does for Codex ([card-cost F§2.1](card-cost_spec_functional.md#21-the-four-kinds-of-tokens), [F§3.2](card-cost_spec_functional.md#32-numbers)).

## 9. Model checks

kankan checks each effective `agy` model combination before its first use and whenever the installed `agy` version changes ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)), with a one-shot request that reads none of the user's instruction files, skills, rules, settings or MCP servers and cleans up or avoids leaving clutter in the user's conversation history.

## 10. Login, usage limits and the agent's screen

**Login.** kankan detects a logged-out `agy` with `agy login --status`, and stalls only the `agy` harness ([agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)). When `agy` is logged out, the `Login` card offers board login. Commenting `login agy` (or `login` when Antigravity is the only harness that needs it) starts `agy login --no-browser`, posts the sign-in URL, and accepts `code: <code>` to complete authentication. A login completed in a terminal (`agy login` or `agy login --no-browser`) is also noticed by the periodic check, and `agy` agents then resume automatically.

**Usage limits and unknown screens.** kankan recognizes Antigravity's quota and rate-limit messages as usage limits, continues a stalled card by itself once the quota resets ([agy-quota-resume F§2](agy-quota-resume_spec_functional.md#2-when-recovery-runs)), and handles workspace trust prompts automatically. Any other screen that stops an `agy` agent follows the handling of unrecognized screens ([agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens)), so the user is told and no work is lost.

**Prompt cache.** Antigravity does not report when its prompt cache expires. kankan estimates the expiry with a 5-minute lifetime ([agents F§5.3](workflowagents_spec_functional.md#53-prompt-cache)), and the expiry times shown on waiting cards and in `kankan status` for `agy` agents are marked as estimates.

## 11. Changes to the current specification

- [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters): `agy` joins the default harnesses as an optional one, known only where installed; its models come from `agy models` and its adapter supports the `names` map.
- [agents F§3](workflowagents_spec_functional.md#3-agent-types), [F§4.1](workflowagents_spec_functional.md#41-the-cards), [F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up): the `agy` checklist (standard four-level tree with `noversion` when mixed), `yellow` agent labels, and refusal before the first catalog reading.
- [agents F§4.5](workflowagents_spec_functional.md#45-model-checks), [F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations): `agy` model checks and daily catalog refresh.
- [agents F§5.3](workflowagents_spec_functional.md#53-prompt-cache): `agy` uses an estimated prompt cache lifetime of 5 minutes.
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [workflow F§6.6](workflow_spec_functional.md#66-review): `agy` models carry a maker for independent review.
- [agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card): `agy` login check and `login agy` + `code: <code>` board login.
- [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness): `agy` row in the allowance windows table (5-hour when reported, weekly).
- [card-cost F§2.1](card-cost_spec_functional.md#21-the-four-kinds-of-tokens): `agy` counted from local transcripts, with `cache write` shown as `–`.
- [strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off): `agy` partners always start in brief mode.

## 12. Acceptance tests

1. On a machine without `agy`, `kankan doctor` and `kankan up` change nothing on the board and print no `agy` warning, and `kankan up analysis=agy-geminihelium-high:1` is refused with "the agy harness is not installed".
2. After installing `agy` and a first catalog reading on a free-plan account, `kankan doctor` adds an `agy` checklist with `agy enabled` unticked to every setting card. `kankan up analysis=agy-geminihelium-high:1` ticks `agy enabled` and the path `noversion`, `high` on `Analysis Agents` (with `gemini` and `helium` chosen automatically), and the claim comment of the next analysis names `Gemini Helium (High)`/`high`.
3. On `Implementation Agents`, ticking `agy enabled` shows `noversion` and `4`; ticking `4` shows `xhigh`, `high`, `medium`, `low`; ticking `medium` completes `agy-gemini4hydrogen-medium` and comments "applied: disabled → `agy-gemini4hydrogen-medium`, from the next task".
4. When a later catalog reading adds `gemini-4-neon-high` and `orchestrator`, `family` appears with `gemini` and `orchestrator`, and under `gemini` → `4` the `variant` level shows `hydrogen` and `neon`. When a model disappears from `agy models`, it is withdrawn as in [setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan).
5. `kankan adapter models agy` prints every model in the cached catalog with its aligned type name, `agy` model ID and display name. Before any catalog reading, `kankan up analysis=agy-geminihelium-high:1` is refused with "agy's catalog has not been read yet".
6. A `names` entry naming `gemini-4-hydrogen-medium` as `hydrogen` with `agy-gemini4hydrogen-medium` in force renames it to `agy-hydrogen-medium` with the comment "agy: `agy-gemini4hydrogen-medium` renamed `agy-hydrogen-medium`", keeping the checklist path. An invalid or colliding `names` entry stops only the `agy` harness with `config_error`, and `kankan doctor` names it while other harnesses keep working.
7. A card implemented by `agy3p-opus55-high` waiting in `Review` prefers a Codex or Gemini reviewer over `claude-opus55-high`. A card implemented by `agy-geminihelium-high` prefers a Claude or Codex reviewer over another Google model.
8. With `agy-geminihelium-high` ticked on `Team Review Agents`, an analyst or implementer asks it as a teammate, the outcome comment includes its line, and in implementation the multi-round loop continues its conversation across rounds.
9. A Claude or `agy` implementer with partner `agy-gemini4hydrogen-medium` hands it a subtask: the partner receives the written brief and context file, and supports continuing its conversation.
10. `kankan status` shows `agy`'s weekly allowance percentage and reset time from `agy usage`. When `agy` has 0% left, it takes no new card and `kankan status` shows `agy allowance used up, resets …`. `Global Commands` includes pause, pause-until-reset and reserve items for `agy`.
11. After a card worked on by `agy` (as phase agent, teammate or partner) finishes, `card-cost.md` and the finished-card comment include its `agy` rows with input, output and cache read counts, and `–` for cache write.
12. With `agy` logged out, its instances stall, `Login` offers `login agy`, commenting `login agy` posts the sign-in URL and commenting `code: <code>` completes sign-in and resumes `agy` agents. Signing in from a terminal (`agy login`) also resumes them at the next periodic check.
13. An `agy` version change triggers one new model check per effective `agy` combination, and the check reads none of the user's instruction files or skills.

## 13. Out of scope

- Antigravity Remote Agents (`--remote-agent`), Remote Control (`--remote-control`), Web UI (`--hub`) and `--sandbox`: kankan runs the local CLI agent only.
- Gemini API key (`GEMINI_API_KEY`), Application Default Credentials (ADC) and enterprise BYOID/SSO authentication flows: kankan supports standard Google OAuth account sign-in (`agy login`).
- Choosing custom Orchestrator planner and executor pairings inside Antigravity: `orchestrator`, if listed by `agy models`, is treated as a single model using the user's Antigravity settings.
- Forking an `agy` conversation for a partner.
