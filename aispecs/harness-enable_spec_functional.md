# Enabling a harness from the setting cards — functional specification

Card [`YAShYnhP`](https://trello.com/c/YAShYnhP). The technical side is in [`harness-enable_spec_technical.md`](harness-enable_spec_technical.md).

## 1. Purpose and scope

Which harnesses serve a phase is decided today by `kankan up` alone. The setting cards only choose the model and effort of the harnesses `kankan up` named, and a harness it did not name has no checklist on a phase card. With this feature, every harness checklist of a setting card starts with an item `<harness> enabled`, for example `claude enabled` or `devin enabled`. By ticking or unticking it, the user adds the harness to that card's phase or removes it, without running `kankan up`.

This applies to the six cards that choose agent types: `Analysis Agents`, `Implementation Agents`, `Review Agents`, `Integration Agents`, `Team Review Agents` and `Partner Agents`. On the last two, "phase" below means team review and partner work.

It changes [agents F§4.1](workflowagents_spec_functional.md#41-the-cards) to [F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up), [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [agents F§7.1](workflowagents_spec_functional.md#71-kankan-up), [setting-tree F§3](setting-tree_spec_functional.md#3-what-a-checklist-shows), [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force) and [F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan), [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§11.4](workflow_spec_functional.md#114-errors) and [F§11.5](workflow_spec_functional.md#115-the-instructions-card). [§9](#9-changes-to-the-current-specification) lists the changes.

## 2. The checklists

- **Every card has one checklist per known harness**, whether or not `kankan up` named that harness for the phase. The known harnesses are those of [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters): `claude`, `codex`, `devin` where Devin is installed, and any harness added through an adapter. The two optional cards already work this way. On the phase cards it is new.
- **The first item of every checklist is `<harness> enabled`**, the **switch** of that harness on that card. It is always there. If the user deletes, renames or moves it, kankan puts it back in first place, by the rule for a missing switch in [§6](#6-validity).
- **Switch ticked:** the choice tree ([setting-tree F](setting-tree_spec_functional.md)) follows the switch and works as it does today.
- **Switch unticked:** the switch is the only item. The harness is **disabled** on that card. Once kankan has applied that, the harness has no type in force there.

For example, on a board started with `kankan up claude-opus55-medium`, the checklists of `Analysis Agents` show:

| Checklist | Items |
|---|---|
| `claude` | ☑ `claude enabled`, ☑ `opus`, ☑ `55`, ☑ `medium` |
| `codex` | ☐ `codex enabled` |
| `devin` | ☐ `devin enabled` |

The help text of every setting card explains the switch in one sentence.

## 3. Disabling a harness

The user unticks the switch.

1. kankan deletes the other items of the checklist, at the pace of the other steps of the tree: about 3 seconds after noticing the untick ([setting-tree F§5](setting-tree_spec_functional.md#5-reaction-times)). Ticks left on the other items do not count.
2. Once the card has been untouched for 10 seconds, the harness is removed from the phase and the card gets the usual comment, "applied: `claude-opus55-medium` → disabled, from the next task". On the optional cards the comment keeps the wording it has today for a harness without a type.

From then on, the harness takes no new card in that phase, or is no longer a teammate or a partner. **Nothing that is running is stopped:**

- An instance that holds a card, whether it is working, waiting for the user or stalled, keeps the card and finishes it with its type.
- A team review round or a partner attempt already started goes on.
- An idle instance of the harness in that phase, which holds no card, exits as it does today when its type changes ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), "Idle instances").
- A card that comes back to `Implementation` with the label of a disabled type loses the label and goes to any allowed implementer, as today for a type that no longer serves the phase ([workflow F§6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)).

The other cards are not affected: a harness disabled on `Review Agents` still serves the other phases.

**Disabling every harness of a phase** is allowed. The phase then takes no card: its cards wait in their list, `kankan status` shows the reason `no agent type enabled`, and the "applied" comment adds "no harness serves this phase now: its cards wait until one is enabled". `kankan up` still refuses a phase without a type ([agents F§7.1](workflowagents_spec_functional.md#71-kankan-up)).

## 4. Enabling a harness

The user ticks the switch, also for a harness that `kankan up` never named for the phase.

The `agy3p` harness is known only while Antigravity offers it a model; when its models disappear, a type of it in force gets `Error` with a comment of its own ([agy-quota-groups F§3](agy-quota-groups_spec_functional.md#3-the-two-harnesses)).

1. The options of the first shown level appear, unticked, at the pace of the tree. The type used before the harness was disabled is not restored: the user makes the choice again.
2. The user goes down the tree as today. Until the choice is complete, the harness does not serve the phase. The checklist is a choice in progress, without `Error` or comment. On the optional cards, a ticked switch with no option ticked means that the harness is no teammate or partner, as an empty checklist does today.
3. Once the choice is complete and the card has been untouched for 10 seconds, the card gets "applied: disabled → `devin-swe21-medium`, from the next task". The type is checked ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)) and then takes cards like any other type of the phase.

**Undoing an untick.** When the user unticks the switch and ticks it again before kankan has applied the untick, the harness was never removed. If kankan had already deleted the other items, the tree starts again from its first level, and the type in force stays until the new choice is complete, as for any choice in progress ([setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)).

**Maximum number of instances.** The setting cards have no maximum. A harness enabled on a phase card has the maximum that the saved `kankan up` configuration gives it for that phase. If `kankan up` did not name it there, the maximum is 5, the default of a type given to `kankan up` without one ([up-short-syntax F§1](up-short-syntax_spec_functional.md#1-shared-defaults-and-overrides)).

**Order.** Where the order of the types breaks a tie ([agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch)), the harnesses named to `kankan up` come first in its order, then those enabled only on the card, in kankan's harness order (`claude`, `codex`, `devin`, then the added ones).

**A harness that cannot run.** `kankan up` refuses a harness whose program is not installed, but a tick on a card does not go through that check. When a type in force on a setting card belongs to such a harness, the card gets `Error` and the comment "`<type>` cannot run: the program `<program>` is not installed on the machine that runs kankan; install it or untick `<harness> enabled`". The harness takes no card meanwhile, and the others go on. kankan removes the `Error` it set once the program is found, or the harness is disabled or gets another usable type. A harness that is logged out follows [agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card).

**A harness that offers no model** (for example Devin while its catalog has never been read) shows only its ticked switch. The options appear when the models are known.

## 5. `kankan up` and the switches

- **A list given to `kankan up` sets the switches of its card.** For each phase it names, directly or through the shared list, `kankan up` ticks the switch of every harness in the list and writes the complete path of its type. It unticks the switch of every other harness, also one the user had enabled on the card. `teamreview=` and `partners=` do the same on their cards, and an empty list unticks all the switches.
- **A card `kankan up` does not name keeps its switches and choices.** This holds for `kankan up` without arguments, `kankan start`, autostart and `kankan doctor`: between two `kankan up` with a list for the card, the card is the source of truth. A harness disabled on the card stays disabled after a restart, and one enabled on the card stays enabled.
- **New cards.** When kankan creates a missing card, the switches and the paths follow the values in force: on a first `kankan up`, the types it was given.
- `kankan up` prints the harnesses it disables on a card next to the types it ticks. The saved configuration it prints is the one given on the command line and does not follow the cards.

This replaces the removal of the checklist of a harness that `kankan up` leaves out of a phase ([agents F§7.1](workflowagents_spec_functional.md#71-kankan-up)): the checklist stays, with its switch unticked.

### 5.1 What the user manual says about card choices

[User manual §4.2](../docs/user-manual.md#42-model-effort-team-review-and-partners) tells the user that the choices made on the setting cards, switches included, are **temporary**: they count until something resets them, and for this reason kankan does not write them back into the saved `kankan up` configuration. The manual gives these examples.

What resets the choices of a card:

| Example | Cards reset |
|---|---|
| `kankan up claude-opus55-medium` (a shared list) | the four phase cards and `Team Review Agents`, apart from the cards given their own list on the same line. `Partner Agents` keeps its choices |
| `kankan up review=claude-opus55-high` | `Review Agents` only: every other harness enabled there on the card is disabled |
| `kankan up teamreview=` or `kankan up partners=claude-sonnet46-medium` | `Team Review Agents` or `Partner Agents` only |
| a harness stops offering the type chosen on a card | that harness on that card: its type goes back to the one saved by `kankan up`, when there is one and it is still offered. Otherwise the user has to choose again |
| `kankan destroy`, then `kankan init` and `kankan up` | all of them: the new cards show the types given to the new `kankan up` |

What does not reset them: `kankan up` without arguments, `kankan stop` followed by `kankan start`, a restart of the machine with autostart, `kankan doctor`, and a `kankan up` that names only other cards. A setting card the user deletes comes back with the values in force at the next `kankan doctor`.

The manual also says how to make the choices of a card permanent: pass to `kankan up` the line that `kankan status` prints for it, for example `review=claude-opus55-high:5`, which saves the types in force.

## 6. Validity

The table of [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force) applies while the switch is ticked. These rows come before it:

| What the checklist shows | Phase card | `Team Review Agents`, `Partner Agents` |
|---|---|---|
| switch unticked, whatever the other items | the harness is disabled | the harness is disabled: no teammate or partner |
| switch missing | read as ticked when another item is ticked or the harness has a type in force, otherwise as unticked | the same |

- In these rules a harness is **in use** on a card when it has a type in force there. A disabled harness has none, also while its instances finish their cards.
- A second item with the switch's name is deleted. The first one counts.
- A phase card that lacks the checklist of a harness not in use there is valid: the next `kankan up` or `kankan doctor` adds it. A missing checklist of a harness in use stays a problem, as today.
- The "unchanged; still using …" and "fixed; still using …" comments leave out disabled harnesses. On a phase card with every harness disabled they say "no agent type".

## 7. Where the enabled harnesses show

A harness serves a phase when it is enabled on the phase's card and has a type in force. Whatever today follows the harnesses named to `kankan up` for a phase follows these instead:

- **`kankan status`:** the line of each phase lists the types in force with their maximum, those enabled only on the card included. The setting card section also lists the disabled harnesses of each phase as `disabled`. A choice in progress of a harness without a type in force reads "`<harness>`: not in use, choice in progress on `<card>`". `kankan up` and `kankan doctor` list the values in the same way.
- **The `Workflow` checklist of newly normalized cards:** the `do not use <harness> for <phase>` items name every known harness for each phase, including disabled harnesses ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)). The items of cards already normalized stay. A ticked `do not use` item naming a disabled harness changes nothing; a ticked `only use` item of an earlier version naming one makes the card wait, as for a harness that does not serve the phase.
- **Agent headings** (`## agent: <target>`, [workflow F§11.4](workflow_spec_functional.md#114-errors)): every known harness and its types are valid targets, whether or not the harness serves a phase, so disabling a harness never makes a card's headings invalid. The `Instructions` card lists every known harness.
- **`kankan doctor`** runs its harness checks (installed, full access, logged in) also for the harnesses enabled only on a card.

## 8. Existing boards

The first `kankan up`, `kankan start` or `kankan doctor` after the upgrade adds the switches and the missing checklists. It changes no value in force and posts no comment. For each checklist, the first rule that applies counts:

- on the phase cards, a harness that the saved `kankan up` configuration does not name for the phase gets an unticked switch as its only item, also when an earlier `kankan up` had named it and its old checklist is still there with a ticked path;
- a harness with a type in force on a card gets a ticked switch, and its tree stays as it is, a choice in progress included;
- on the optional cards, a harness that is no teammate or partner but has items ticked gets a ticked switch and keeps its choice in progress;
- on the optional cards, a harness that is no teammate or partner and has no item ticked gets an unticked switch, and the options shown under it are deleted.

## 9. Changes to the current specification

- [agents F§4.1](workflowagents_spec_functional.md#41-the-cards): every setting card has one checklist per known harness, starting with the switch.
- [agents F§4.2](workflowagents_spec_functional.md#42-validity) and [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force): the rows of [§6](#6-validity).
- [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies): disabling and enabling apply from the next card, like a change of type.
- [agents F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up) and [setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan): the seeds include the switches ([§5](#5-kankan-up-and-the-switches)).
- [agents F§4.5](workflowagents_spec_functional.md#45-model-checks): a type whose program is not installed gets `Error` ([§4](#4-enabling-a-harness)).
- [agents F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch): the types of a phase are those of the enabled harnesses, with the maximum of [§4](#4-enabling-a-harness).
- [agents F§7.1](workflowagents_spec_functional.md#71-kankan-up): a harness left out of a phase is disabled on its card and its checklist stays.
- [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [F§11.4](workflow_spec_functional.md#114-errors), [F§11.5](workflow_spec_functional.md#115-the-instructions-card): see [§7](#7-where-the-enabled-harnesses-show).

## 10. Decisions

| Decision | Rejected alternative |
|---|---|
| Re-enabling starts from the first level, as the card asks | restoring the last type |
| A harness enabled only on the card has a maximum of 5 instances | 1; or an item on the card to choose it |
| A list given to `kankan up` sets every switch of its card | adding to the harnesses enabled on the card, which would leave no way to remove one from the command line |
| The choices made on the cards are temporary and are not saved in the `kankan up` configuration ([§5.1](#51-what-the-user-manual-says-about-card-choices)) | writing them back, which would change the configuration the user gave on the command line |
| Disabling every harness of a phase is allowed and pauses the phase | refusing the last untick with `Error` |
| An idle instance of a disabled harness exits, since it holds no work | keeping it alive without use |
| Devin has a checklist only where it is installed, as today on the optional cards | a `devin enabled` item that could never work |

## 11. Acceptance tests

The tests assume an instance running, so that kankan reads the setting cards, and Claude, Codex and Devin installed. "Applied" means after the judgement that follows 10 seconds without activity on the card.

1. A first `kankan up claude-opus55-medium:2,codex-gpt62sol-medium` on a new board: each phase card and `Team Review Agents` have three checklists. `claude` and `codex` start with their ticked switch followed by the complete path, and `devin` holds only the unticked `devin enabled`. On `Partner Agents` all three checklists hold only an unticked switch.
2. Unticking `codex enabled` on `Review Agents`: the other items of `codex` disappear within about 3 seconds of kankan noticing it. Then the card gets "applied: `codex-gpt62sol-medium` → disabled, from the next task". No Codex instance takes a new card in `Review`, and Codex goes on serving the other phases.
3. Test 2 while a Codex reviewer works on a card and another Codex reviewer waits for the user: both keep their cards and finish them. An idle Codex reviewer exits.
4. Ticking `codex enabled` again after test 2: the first shown level appears, unticked, and the harness takes no card. `kankan status` shows "codex: not in use, choice in progress on Review Agents". Completing the path gives "applied: disabled → `<type>`, from the next task", and a Codex reviewer takes the next card.
5. Ticking `devin enabled` on `Analysis Agents` after test 1 and completing a path: Devin analysts take cards, up to 5 instances, without a `kankan up`. `kankan status` shows the type on the `analysis` line with `max 5`.
6. Unticking and re-ticking `claude enabled` within 2 seconds, before kankan reads the card: the path is untouched, and the card gets "unchanged; still using …". The same inside an open fast-poll window, re-ticking as soon as kankan has deleted the other items and before the 10 seconds are over: the tree restarts from the first level, the type in force stays, and no "applied" comment is posted until a new choice is complete.
7. After tests 2 and 5, `kankan up` without arguments, `kankan stop` followed by `kankan start`, and `kankan doctor` leave every switch and path as they are.
8. After test 5, `kankan up analysis=claude-opus55-high` unticks `codex enabled` and `devin enabled` on `Analysis Agents`, deletes their other items, writes the path of `claude-opus55-high` and comments the changes. The other cards do not change.
9. `kankan up teamreview=` unticks every switch of `Team Review Agents`. `kankan up partners=claude-sonnet46-medium` ticks `claude enabled` with its path on `Partner Agents` and unticks the others.
10. On `Team Review Agents`, unticking `claude enabled` removes the teammate from the next team review. Ticking it shows the first level, and Claude is not a teammate until a path is complete.
11. Disabling every harness on `Integration Agents`: the comment says that no harness serves the phase, and a card in `Integration` waits with the reason `no agent type enabled`. Enabling one with a complete path lets the card be taken.
12. Deleting `claude enabled` on a card where Claude is in use: kankan recreates it ticked, in first place, and the value in force does not change. Deleting `devin enabled` where Devin is disabled: it is recreated unticked.
13. On a machine without the `codex` program, unlike the other tests, enabling Codex with a complete path: the card gets `Error` and the comment of [§4](#4-enabling-a-harness), and the other harnesses go on. Unticking `codex enabled` removes the `Error`.
14. A board created before this feature, with Claude alone configured, Codex named by an earlier `kankan up` and later left out, one teammate, and a choice in progress on one checklist: after `kankan up` without arguments, every checklist starts with its switch as in [§8](#8-existing-boards), Codex is disabled on the phase cards, no value in force changes and no comment is posted.
15. A card with `## agent: impl codex` waiting in `Implementation` while Codex is disabled everywhere: the heading is valid and Claude takes the card. A card normalized then gets `do not use codex …` items for each phase ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)).
16. The user manual says that card choices are temporary and not saved, with the examples of [§5.1](#51-what-the-user-manual-says-about-card-choices) of what resets them and what does not, and how to make them permanent.

## 12. Out of scope

- Choosing the maximum number of instances on a card.
- One switch for all the phases of a harness.
- Writing the choices made on the cards back into the saved `kankan up` configuration: those choices are temporary ([§5.1](#51-what-the-user-manual-says-about-card-choices)).
- Stopping the instances that hold a card when their harness is disabled: `kankan stop` and `HOLD` stay the ways to do it.
