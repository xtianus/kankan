# Phase lines of `kankan status` — functional specification (not implemented)

Card `VTtlKApP`. It changes [ops F§9.1](workflowops_spec_functional.md#91-user-commands) (what `kankan status` shows per phase), [agents F§3](workflowagents_spec_functional.md#3-agent-types) ("the version in use is shown by `kankan status`") and [agents F§5.2](workflowagents_spec_functional.md#52-states) (each instance with its type and running model version): the phase lines show the agent types as `kankan up` accepts them, with the effort in the spelled-out model description.

## 1. Purpose

Today `kankan status` heads each phase with `analysis: claude-opus55-medium (opus 5.5, max 5), codex-gpt62sol-medium (gpt 6.2 sol, max 5)`. The user cannot paste this into `kankan up`, and the description in brackets leaves out the effort. After the change the start of each phase line is an assignment `kankan up` accepts, and the spelled-out descriptions follow it, each with its effort.

## 2. The default maximum line

Right after the `Dispatcher:` line, `kankan status` prints `max default: 5`. It is the maximum `kankan up` gives an entry written without one ([up-short-syntax F§1](up-short-syntax_spec_functional.md#1-shared-defaults-and-overrides)). The line is printed in every project, whatever maxima the phases use.

## 3. The phase lines

Each of the four phases (`analysis`, `impl`, `review`, `integration`) gets one line, followed as today by its instances and waiting cards:

`<phase>=<entry>,<entry>,… <description>,<description>,…`

- **Entries.** One entry per agent type of the phase, in the order of `kankan up`. The type is the one in force for that harness in that phase, the same type `kankan status` showed before this change: the one ticked on the phase setting card, or the `kankan up` type while the card was never valid. An entry is the full type name, followed by `:<max>` when the phase's maximum for that harness differs from the default maximum of §2. An entry at the default maximum carries no `:<max>`. A maximum of 1 that `kankan up` saved without an explicit value is shown as `:1`.
- **Descriptions.** After one space come the descriptions, one per entry in the same order, joined by a comma without spaces: `(<model> <effort>, max <max>)`. `<model>` is the model's spelled-out name as shown today (`opus 5.5`, `gpt 6.2 sol`). `<effort>` is the type's effort. `<max>` is always written, also when it equals the default.
- **No type.** A phase without any usable type (for example when the harness definitions cannot be loaded) shows `<phase>=-` with no descriptions.

Example, with Implementation started at maximum 8 and the other phases at the default:

```
Board: version 2
Dispatcher: not running
max default: 5
analysis=claude-opus55-medium,codex-gpt62sol-medium (opus 5.5 medium, max 5),(gpt 6.2 sol medium, max 5)
    analysis-claude-1      dead        -            ZawrH484 cache cold (stop requested)
impl=claude-opus55-medium:8,codex-gpt62sol-medium:8 (opus 5.5 medium, max 8),(gpt 6.2 sol medium, max 8)
    impl-codex-1           dead        -            - cache cold (status: busy 32355s ago) (stop requested)
review=claude-opus55-medium,codex-gpt62sol-medium (opus 5.5 medium, max 5),(gpt 6.2 sol medium, max 5)
integration=claude-opus55-medium,codex-gpt62sol-medium (opus 5.5 medium, max 5),(gpt 6.2 sol medium, max 5)
```

Copying the first word of a phase line as an argument of `kankan up` assigns that phase the types in force and the maxima shown. A harness configured for the phase whose type cannot be determined is left out of the line, as it is left out today, so in that case the copied word assigns fewer types than `kankan up` saved.

## 4. JSON output

`kankan status --json` reports the default maximum of §2 and, for each type of a phase, its effort, next to the type name, model name and maximum it already reports. Nothing already reported changes.

## 5. Out of scope

- The instance rows, waiting cards, `Setting cards:` section and everything below it are unchanged.
- No line is added for Team Review or partners.
- The default maximum stays 5 and cannot be configured.
- Claim comments and review headers keep naming the model as today.

## 6. Acceptance tests

1. A project started with `kankan up claude-opus55-medium,codex-gpt62sol-medium impl=claude-opus55-medium:8,codex-gpt62sol-medium:8`: `kankan status` prints `max default: 5` after the dispatcher line and the four phase lines of the §3 example, `analysis`, `review` and `integration` without `:<max>` and `impl` with `:8` on both entries.
2. Round trip: passing the first word of each phase line of test 1 to `kankan up` saves the same phase lists and maxima as before, and `kankan status` prints the same phase lines.
3. A board member ticks `claude-opus55-high` on `Review Agents` and kankan applies it: the review line shows `claude-opus55-high` with `(opus 5.5 high, max 5)`, while `kankan up` keeps `claude-opus55-medium` saved.
4. A configuration saved before maxima existed (an entry without a maximum, read as 1): the entry shows `:1` and the description `max 1`.
5. A phase whose harness definitions cannot be loaded shows `<phase>=-`.
6. `kankan status --json` reports the default maximum 5 and, for every type, its effort.
