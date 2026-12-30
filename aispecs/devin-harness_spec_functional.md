# The `devin` harness — functional specification

This feature adds Devin CLI as a third harness beside Claude Code and Codex. It amends [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters), [F§3](workflowagents_spec_functional.md#3-agent-types), [F§4.1](workflowagents_spec_functional.md#41-the-cards), [F§4.2](workflowagents_spec_functional.md#42-validity), [F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up), [F§4.5](workflowagents_spec_functional.md#45-model-checks), [F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations), [F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card), [skills F§4](workflowskills_spec_functional.md#4-team-review), [workflow F§6.6](workflow_spec_functional.md#66-review), [strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners) and [setting-tree F§2](setting-tree_spec_functional.md#2-the-levels) and [F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan). The changes are listed in [§11](#11-changes-to-the-current-specification).

## 1. Scope and decisions

Devin CLI (`devin`) runs models of many makers (Anthropic, OpenAI, Google, Cognition's own SWE models and others) behind one program, and adds two concepts that kankan has not met before: **fusion** models, which pair a lead model with a cheaper sidekick model inside one Devin conversation, and **free** models, which cost nothing for the time being. Its catalog lists about 1,400 models, about 1,000 of them fusion pairs, and its model names carry the effort and the speed (`claude-opus-5-5-high-fast`).

The card's author accepted these decisions:
1. kankan offers Devin's whole catalog. Each setting card shows it as a choice tree ([setting-tree F](setting-tree_spec_functional.md)), so the size of the catalog never lengthens a checklist ([§3](#3-the-offered-models), [§8](#8-setting-cards)). This replaces the first draft's list of offered models, at the author's request once choice trees were implemented.
2. A Devin type is `devin-<name>-<effort>`. kankan derives the name of every model, fusion models included, from Devin's catalog, and the user may give shorter names ([§4](#4-type-names)).
3. The rules about harnesses stay rules about harnesses. Where they exist to obtain an independent opinion, they also look at the model's **maker** ([§6](#6-the-same-model-in-another-harness)).
4. To kankan a fusion model is one model: kankan's partners keep their meaning, and a Devin partner always receives a brief ([§5](#5-fusion-models-and-kankan-partners)).
5. kankan marks free models, checks their status daily, and refuses a type chosen while free once it stops being free, until the user chooses again ([§7](#7-free-models)).

## 2. The harness

`devin` is a harness like `claude` and `codex` ([agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters)), with an adapter shipped with kankan and overridable in the same layers. Its agents run with full access (`devin --permission-mode dangerous`), start a new conversation with `/clear` and exit with `/exit`. kankan installs its skills into Devin's user skill folder, as for the other harnesses.

**An optional harness.** kankan knows the `devin` harness only on a machine where the `devin` command is installed. Without it, nothing changes on the board: no `devin` checklist on any setting card, no `do not use devin…` items, and no warning from `kankan doctor`. A `kankan up` naming a `devin-…` type there is refused with `config_error` and "the devin harness is not installed". Once installed, `kankan doctor` or the next `kankan up` adds the `devin` checklist to every setting card, the four phase cards included, with the switch `devin enabled` unticked unless `kankan up` assigns `devin` there ([harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists)).

**Labels.** The implementer labels of Devin types have a colour of their own (purple), distinct from Claude's orange and Codex's green.

**What Devin reads.** A Devin agent reads, besides kankan's skills, the instruction files Devin reads by itself, which include the project's `AGENTS.md` and `CLAUDE.md` and the user's `~/.claude/CLAUDE.md`. kankan neither adds nor hides these files, as with the other harnesses.

## 3. The offered models

**The whole catalog.** kankan offers every model of Devin's catalog as `devin models` lists it, fusion pairs included: about 1,400 types at the time of writing. The setting cards show them as choice trees ([§8](#8-setting-cards)), so the user never scrolls through the catalog. A model that appears in the catalog is offered from the next reading, and a model that leaves it is withdrawn ([§7](#7-free-models)).

**The catalog not read yet.** kankan keeps the last catalog it read, also across restarts. Until it has read the catalog once (for example on a first start with Devin logged out), kankan offers no Devin type. The Devin harness takes no card, `kankan up` naming a Devin type is refused with "devin's catalog has not been read yet", `kankan doctor` says so, and the `devin` checklists stay as they are until the first reading.

**The Devin list.** An optional list in the adapter's configuration, user (`~/.config/kankan/agents.json`) or project (`kankan.tune/agents.json`), gives a type name to a Devin model ([§4](#4-type-names)) and may state its maker ([§6](#6-the-same-model-in-another-harness)). It never limits what is offered. An entry whose model the catalog does not list has no effect, and `kankan doctor` names it.

**Choosing models.** `kankan adapter models devin` prints Devin's whole catalog, one model per line, with no header line. Each line starts with the model's kankan type name, padded to the width of the longest type shown, so that the model IDs start in one column; then come the model ID, `free` or `paid`, and the cost details as Devin states them. A model that needs a name is listed as `<id>  needs a name: <reason>` without a type: its line starts with blanks as wide as the type column, so its ID stays in the ID column (with no leading blanks when no typed line is shown). `--free` keeps the free models only, omits the models that need a name, and pads to the longest type it shows. `--json` prints the same data, unchanged. The command needs no board and changes nothing. It helps to find the type name to give `kankan up`, which takes types as arguments.

## 4. Type names

**Format.** The middle part of a type ([agents F§3](workflowagents_spec_functional.md#3-agent-types)) becomes, for every harness, a **model name** of lowercase letters and digits that starts with a letter. The Claude and Codex names are unchanged (`opus55`, `gpt61sol`). For Devin the model name may hold digits anywhere, so that `fopus55swe21medium` is valid.

**Derived names.** kankan names every Devin model from the catalog, which groups the models into families such as `SWE-2.1 (swe-2.1)` or `Claude Opus 5.5 (claude-opus-5.5)`. The family's name without the `claude-` prefix and without separators, the other words of the model's name, and its speed word (`fast`, `lightning`, `priority`) make the model name. The model's effort word becomes the effort, and `default` stands in when there is none. A fusion model is named `f`, then its lead's model name, then its sidekick's model name and effort, and its effort is the lead's. Examples:

| Devin model | Agent type |
|---|---|
| `swe-2-1-medium` | `devin-swe21-medium` |
| `swe-2-1` | `devin-swe21-default` |
| `claude-opus-5-5-high-fast` | `devin-opus55fast-high` |
| `swe-2-1-medium-lightning` | `devin-swe21lightning-medium` |
| `nemotron-3-ultra-high` (family `nemotron-3-ultra`) | `devin-nemotron3ultra-high` |
| `glm-5-2-max-1m` (family `glm-5.2`) | `devin-glm521m-max` |
| `fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium` | `devin-fopus55swe21medium-medium` |
| `fusion-gpt-6-3-astra-xhigh-fast-sidekick-swe-2-1-medium` | `devin-fgpt63astrafastswe21medium-xhigh` |

Every model of the catalog attached to the card gets a distinct name this way. A model that a later catalog brings and that kankan cannot name, or two models that would get the same name, are not offered until a list entry names them, and `kankan doctor` names them.

**Given names.** A list entry gives a type name of the user's choice to a model, and the effort when needed. The name follows only the format above: lowercase letters and digits starting with a letter, without `-`, so `jackmodel` is valid and gives `devin-jackmodel-<effort>` with the model's effort. For example, `fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium` named `fopus55swe21` gives `devin-fopus55swe21-medium` instead of the derived name. The effort of an entry defaults to the derived one. A given name replaces the derived one: the model has one type name.

**Errors.** An invalid name in the list, and two entries or an entry and another model's derived name giving the same type, make the Devin adapter invalid. As with any invalid adapter, the Devin harness stops with `config_error`, and `kankan doctor` names the entry and the reason. The other harnesses go on.

**Display.** Claim comments, `kankan status` and review headers show the Devin model's display name from the catalog, for example "with devin `Fusion (Claude Opus 5.5 Medium + SWE-2.1 Medium)`/`medium`".

**Renaming and remapping.** A name given, changed or removed in the list renames the type and changes nothing else: the setting cards keep their paths, which show the model and not its name, the values in force follow the model under its new name, and each setting card concerned gets the comment "devin: `<old>` renamed `<new>`". An implementer label naming the old type is handled as a label whose type no longer serves the implementation phase ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). Pointing an existing name at another Devin model keeps the type. Instances that hold a card go on with the model they started with, the next card uses the new model, and the new model is checked before its first use.

## 5. Fusion models and kankan partners

**One model.** kankan treats a fusion model as one model: one type, one model check, one implementer label. The lead and the sidekick work inside Devin, out of kankan's sight.

**Partners keep their meaning.** kankan's partners ([strong-weak F](strong-weak_spec_functional.md)) hand subtasks to other agents in their own processes, of any harness, and the lead judges their work. A fusion type may serve as a phase type, a teammate or a partner. A Claude or Codex lead may hand subtasks to a Devin partner, and a Devin lead, fusion or not, may hand subtasks to partners of any harness.

**Briefs.** Devin offers no way to start a copy of a conversation from the command line, so a Devin partner always starts in brief mode: it receives the written brief and the context file, also when the lead is a Devin agent ([strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off)).

## 6. The same model in another harness

Devin can run the models Claude Code and Codex run. kankan's rules that compare harnesses are judged as follows.

| Rule | With Devin |
|---|---|
| One type per harness in a phase ([agents F§3](workflowagents_spec_functional.md#3-agent-types)) | unchanged: it says which program runs a card. A phase may have `claude-opus55-high` and `devin-opus55fast-medium` together |
| One working instance per type, fewest instances first ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)) | unchanged |
| Review prefers another harness than the implementer's ([workflow F§6.6](workflow_spec_functional.md#66-review)) | first prefers a reviewer whose model has **another maker** than the implementer's, then one of another harness, then the usual order |
| Team review asks every ticked harness, the caller's own included ([skills F§4](workflowskills_spec_functional.md#4-team-review)) | unchanged: a teammate running the **same model** as the caller is asked too ([own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)) |
| Partners include the lead's own harness, at most one partner type per harness ([strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners)) | unchanged |
| A partner of the lead's harness starts from a copy of the lead's conversation | not for Devin ([§5](#5-fusion-models-and-kankan-partners)) |

**Maker.** kankan knows a model's maker from its family: Claude Code's models and Devin's `claude`, `opus`, `sonnet`, `haiku` and `fable` families are Anthropic's; Codex's models and Devin's `gpt` family are OpenAI's; `gemini` is Google's; `swe` is Cognition's; `kimi`, `glm`, `grok`, `deepseek` and `nemotron` are those of their makers. A Devin list entry may state the maker. For a model of unknown maker, its family stands for the maker. A fusion model's maker is its lead's. A card whose implementer label names a type no longer offered falls back to the harness rule.

**Same model.** Two types run the same model when their models have the same maker, family and version, whatever their effort and speed. A fusion model counts as its lead. For example, `claude-opus55-high` and `devin-fopus55swe21medium-medium` run the same model, while `claude-opus55-high` and `devin-opus5-high` do not. No rule skips an agent for running the same model: team review asks such a teammate ([own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)).

## 7. Free models

**Marking.** A model is **free** when Devin's catalog says so. kankan shows ` (free)` after a free Devin type in the output of `kankan up`, `kankan doctor`, `kankan status` and `kankan adapter models devin`, and the setting cards offer free models under `free` ([§8](#8-setting-cards)). A fusion model counts as free only when the catalog says so for the pair: a free sidekick alone does not make it free.

**Daily check.** kankan reads Devin's catalog at least once a day while an instance runs, and in every `kankan doctor`. A model that disappears from the catalog is withdrawn ([agents F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations), [setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan)), and a new model appears in the open levels where it belongs. A model that becomes free or stops being free gains or loses the ` (free)` mark of its options at the next rewrite of each checklist. When the catalog cannot be read, kankan keeps the last state it read, invalidates nothing, and retries at its next reading. `kankan doctor` warns when the last successful reading is older than two days.

**Chosen while free.** A Devin type in force was **chosen while free** when its model was free when kankan applied it: a path completed under `free`, or a seed naming a free model. When such a model stops being free, the type is refused like a rejected model check ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)). The setting card gets `Error` and the comment "devin: `<type>` is no longer free; choose another type, or name it again in `kankan up` to accept its cost", a notifying comment as [workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications) says. The Devin harness takes no new card in that phase (no new teammate or partner attempt on the optional cards). Instances holding a card finish it with the type they started with. `kankan status` shows `no longer free` as the reason cards wait. The refusal ends when the user completes the path of another type, or when `kankan up` names the same type for that phase, which records that the user accepts the cost: kankan then removes the `Error` it set and comments "applied: `<type>`, cost accepted, from the next task". A model that becomes free again ends the refusal by itself. A type chosen while it was not free is never refused for its cost.

## 8. Setting cards

**The `devin` checklist.** On each setting card the `devin` checklist is a choice tree ([setting-tree F](setting-tree_spec_functional.md)) with the validity, change, seed, withdrawal and reaction-time rules of the other harnesses. Its levels extend the four levels of [setting-tree F§2](setting-tree_spec_functional.md#2-the-levels), in this order:

| Level | Items | Example |
|---|---|---|
| cost | `free`, `paid` | |
| kind | `single` for a model alone, `fusion` for a lead with a sidekick | |
| family | the families of the catalog's models, without `claude-`; for `fusion`, the lead's | `swe`, `opus`, `gpt`, `gemini`, `fable`, `kimi`, … (15 in the attached catalog) |
| version | the version digits | `21`, `2`, `17` |
| variant | the other words of the model's name; `base` for none when the version has both | `astra`, `sol`, `flash`, `pro`, `1m` |
| speed | `standard` for none, `fast`, `lightning`, `priority` | |
| effort | the efforts, `default` for a model without one | `max`, `xhigh`, `high`, `medium`, `low`, `default` |
| sidekick | under `fusion` only: `+<sidekick>` for each sidekick the catalog pairs with the chosen lead at the chosen cost | `+swe21medium`, `+gpt62solhigh` |

- The first two levels sort the catalog: the user first chooses between free and paid models, then between single and fusion models, then the model itself. A fusion lead is chosen along the same levels as a single model, and the sidekick last.
- Levels with a single option are chosen automatically and not shown, as for the other harnesses. For example, the only free models of the attached catalog are 12 single SWE models, so under `free` the kind and the family are chosen automatically: `free` leads directly to the SWE versions `21` and `2`, and the path of `devin-swe21-medium` shows `free`, `21` and `medium`. A fusion model whose sidekick alone is free is paid ([§7](#7-free-models)).
- With the catalog attached to the card, no open level shows more than 15 options, and a path has at most eight items.
- The type names of [§4](#4-type-names), given ones included, name the paths; they never appear as items.
- When a model stops being free or becomes free, its place in the tree changes. kankan rewrites a checklist whose path leads to it so that the path names it under its new cost, and an incomplete path or an open level that changes is rewritten from the first level that changed ([setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan)). A type in force that stops being free is also refused ([§7](#7-free-models)).

The help text of a card with a `devin` checklist explains the first two levels in one line.

**`kankan up` and the `Workflow` checklist.** `kankan up` accepts Devin types like the others, for example `kankan up analysis=claude-opus55-medium:2,devin-swe21-high:1`, and writes their complete paths ([setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan)). When Devin is installed, normalization adds `do not use devin for <phase>` for each phase, including phases where it is disabled ([excluded-agents F§2](excluded-agents_spec_functional.md#2-the-items-kankan-offers)) to the `Workflow` checklist of newly normalized cards, like the other harnesses' items ([workflow F§4.3](workflow_spec_functional.md#43-card-checklists)).

## 9. Model checks

kankan checks each Devin combination before its first use, as for the other harnesses ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)), with a one-shot request that reads none of the user's instruction files, skills, rules, settings or MCP servers. Devin updates itself by default, often several times a week, and every new version is checked again. A check of a paid model costs one small request, so each update costs one small request per effective paid Devin combination. A check of a free model costs nothing. The size of the request is stated in the technical specification once measured.

## 10. Login, usage limits and the agent's screen

**Login.** kankan detects a logged-out Devin with Devin's own login check (`devin auth status`), and stalls only the Devin harness ([agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)). Devin's login opens a browser or asks the user to paste a token that does not expire. Pasting such a token in a comment would leave it readable by everyone who can read the board, so kankan offers **no login from the board** for Devin. The `Login` card tells the user to run `devin auth login` (`--force-manual-token-flow` on a machine without a browser) in a terminal of the host. A `login devin` comment gets a reply that says so. A login done in a terminal is noticed by the periodic check, and the Devin agents then resume as for the other harnesses.

**Usage limits and unknown screens.** Devin's documentation does not show its usage-limit and quota messages. kankan recognizes those it was taught from observed screens. Any other message that stops a Devin agent follows the handling of unrecognized screens ([agents F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens)), so the user is told and nothing is lost.

**Prompt cache.** Devin does not report when its prompt cache expires. kankan estimates the expiry ([agents F§5.3](workflowagents_spec_functional.md#53-prompt-cache)), and the expiry times it shows for Devin agents are marked as estimates.

## 11. Changes to the current specification

- [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters): `devin` joins the default harnesses as an optional one, known only where installed; it offers the whole catalog, and its adapter may have the Devin list of names.
- [agents F§3](workflowagents_spec_functional.md#3-agent-types): the middle part of a type is a model name of lowercase letters and digits; Devin names are derived from the catalog or given ([§4](#4-type-names)).
- [agents F§4.1](workflowagents_spec_functional.md#41-the-cards), [F§4.2](workflowagents_spec_functional.md#42-validity), [F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up): the `devin` checklist; a type refused as no longer free; `kankan up` accepting the cost; no Devin type before the first catalog reading.
- [setting-tree F§2](setting-tree_spec_functional.md#2-the-levels): the `devin` tree adds the cost, kind, speed and sidekick levels, and a model that changes cost moves in the tree; [F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan): a renamed Devin type keeps its paths.
- [agents F§4.5](workflowagents_spec_functional.md#45-model-checks), [F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations): Devin checks and their cost; the daily catalog reading.
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [workflow F§6.6](workflow_spec_functional.md#66-review): the reviewer preference looks at the maker first.
- [agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card): no board login for Devin.
- [skills F§4](workflowskills_spec_functional.md#4-team-review): a Devin type is a teammate like the others, whichever model the caller runs ([own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)).
- [strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners), [F§5](strong-weak_spec_functional.md#5-the-hand-off): Devin partners always receive a brief.

## 12. Acceptance tests

1. On a machine without `devin`, `kankan doctor` and `kankan up` change nothing on the board and print no Devin warning, and `kankan up review=devin-swe21-high:1` is refused with "the devin harness is not installed".
2. After installing `devin` and a first catalog reading, `kankan doctor` adds a `devin` checklist to `Team Review Agents` and `Partner Agents` showing `free` and `paid`, unticked. `kankan up analysis=devin-swe21-medium:1` adds a `devin` checklist to `Analysis Agents` with its path `free`, `21`, `medium` ticked, and the claim comment of the next analysis names the SWE-2.1 Medium model.
3. On `Implementation Agents`, unticking `free` in that path shows `free` and `paid`; ticking `paid`, `fusion`, `opus`, `55`, `standard`, `medium` and `+swe21medium` completes `devin-fopus55swe21medium-medium`, and the card gets "applied: … → `devin-fopus55swe21medium-medium`, from the next task". Unticking `fusion` instead and ticking `single`, `opus`, `55`, `standard` and `medium` completes `devin-opus55-medium`. A single path never shows a sidekick level.
4. A project list naming `fusion-claude-opus-5-5-medium-sidekick-swe-2-1-medium` as `fopus55swe21`, with `devin-fopus55swe21medium-medium` in force: the next reading of the list comments "devin: `devin-fopus55swe21medium-medium` renamed `devin-fopus55swe21-medium`", leaves the path as it is, and the value in force is the new name. A list giving an invalid name, or a name already used, stops the Devin harness with `config_error`, and `kankan doctor` names the entry while Claude and Codex keep working.
5. `kankan adapter models devin --free` prints only the free models, each with its type name. With the catalog never read (Devin logged out on the first start), `kankan up review=devin-swe21-high:1` is refused with "devin's catalog has not been read yet".
6. Under `paid`, `single`, `swe`, `21`, the speed level shows `lightning` and `priority`, and never `standard`, whose models are free. When the catalog reading finds SWE-2.1 Medium no longer free, a checklist with `devin-swe21-medium` in force is rewritten to `paid`, `single`, `swe`, `21`, `standard` (its only effort, not shown), besides the refusal of test 10. A model new in the catalog appears in its open level, and a model gone from it is withdrawn as in setting-tree F§7.
7. A card implemented by `claude-opus55-medium` waits in `Review`, and both `devin-gpt63astra-high` and `codex-gpt62sol-medium` can take it: the reviewer is chosen by the usual order between them, and `devin-opus55fast-high` is chosen only when neither can take it.
8. With `Team Review Agents` ticking `devin-fopus55swe21medium-medium` and `codex-gpt62sol-medium`, an analyst of type `claude-opus55-medium` asks both teammates, and the outcome comment has a line for each ([own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)).
9. A Claude implementer with the partner `devin-swe21-medium` hands it a subtask; the partner receives the brief and the context file, and a Devin lead's Devin partner does too.
10. `devin-swe21-medium` is ticked on `Implementation Agents` while free. The daily reading finds it no longer free: the card gets `Error` and the "no longer free" comment, the Devin instance holding a card finishes it, and no new card goes to Devin in implementation. `kankan up impl=devin-swe21-medium:1` ends the refusal with the "cost accepted" comment and removes the `Error`.
11. A catalog reading that fails leaves every Devin type as it was. After two days without a successful reading, `kankan doctor` warns.
12. With Devin logged out, its instances are `stalled`, the `Login` card tells the user to run `devin auth login` in a terminal, a `login devin` comment gets that answer and starts nothing, and after a terminal login the Devin agents resume.
13. A Devin version change triggers one new model check per effective Devin combination, and the check reads none of the user's instruction files (a rule in `~/.claude/CLAUDE.md` that asks every agent to print a sentence leaves the check's answer unchanged).

## 13. Out of scope

- Devin Cloud sessions, `--sandbox` and the `autonomous` permission mode: kankan runs the local agent only.
- Fusion pairs that Devin's catalog does not list: the sidekick level offers only the catalog's pairs.
- Hiding models of the catalog from the setting cards.
- Budgets, spending caps or cost reports for paid models.
- Logging in to Devin from the board.
- Starting a copy of a Devin conversation for a partner.
- A Devin status channel beyond what its screen shows.
