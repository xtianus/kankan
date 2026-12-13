# Short syntax for `kankan up` — functional specification (not implemented)

## 1. Command

```text
kankan up [--json] [<type>[:<max>][,<type>[:<max>]…] …] [<phase>=<type>[:<max>][,<type>[:<max>]…] …] [teamreview=[<type>[,<type>]…]]
```

An argument without `=` contributes to a shared list of agent types. The user can separate types with commas, spaces, or both. The command keeps their order. A maximum is a positive integer and defaults to 1. A list can contain one type per harness.

Each of the four agent phases (`analysis`, `impl` or `implementation`, `review`, and `integration`) gets the shared list unless the user supplies a list for that phase. A phase assignment replaces the whole list for that phase, including its maxima. `Normalization` has no agent list.

Team review gets the types from the shared list in the same order. Instance maxima apply only to the four phases. An explicit `teamreview=` assignment replaces the inherited team review list, accepts types without maxima, and can be empty to clear the team review selection. The position of an assignment relative to the shared list does not change which list wins.

```sh
kankan up claude-opus55-medium,codex-gpt62sol-medium integration=claude-opus55-low
```

This configures Analysis, Implementation, Review and Team Review with `claude-opus55-medium` and `codex-gpt62sol-medium`. Integration gets `claude-opus55-low` alone. Each phase maximum is 1.

## 2. Saved configuration and feedback

Supplying the shared list updates all four phases and team review according to §1, even if they already have saved values. The resulting phase lists and teammates are saved and seed the settings cards by the same rules as explicit assignments. `kankan up` without configuration arguments, `kankan start` and autostart use the saved configuration.

Without a shared list, explicit assignments update the entries they name. Omitted entries keep their saved values. A first run still needs a list for each of the four phases. Startup remains demand-driven.

An invalid shared list or assignment is refused before the agent configuration or settings cards change and before any instances start. The command identifies the invalid argument or conflicting harness. Existing type and maximum validation applies. An empty shared-list entry or repeated assignment to the same phase or to `teamreview` is a usage error. `kankan up --help` shows how to supply a shared list, override a phase and clear team review. `--json` uses the existing JSON output format with the same configuration behavior as the text command.

## 3. Changes to the v0.2 specification

- [Agents §7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up) accepts a shared default list in addition to the phase-by-phase input. With a shared list, a first run can configure all four phases in one argument.
- [Agents §4.4](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up) applies its existing seeding rules to both inherited and explicitly supplied types.
- [Agents §12](v0.2/workflowagents_spec_functional.md#12-acceptance-tests) gains the acceptance cases below.

## 4. Acceptance tests

1. On a fresh project, run the example in §1. The five settings cards get the specified seeds and each phase has the specified maxima. A subsequent `kankan up` without configuration arguments reuses the saved phase lists and teammates.
2. Run `kankan up claude-opus55-medium:2 codex-gpt62sol-medium:3 review=codex-gpt62sol-medium:4 teamreview=claude-opus55-low`. Analysis, Implementation and Integration get both types in input order with maxima 2 and 3. Review has only Codex with maximum 4. Team Review has only Claude at low effort. Moving the overrides before the shared list yields the same lists.
3. On a configured project, run the example from §1 with `--json` and `teamreview=`. The JSON command succeeds, the new lists replace the old phase lists, and the Team Review card has no teammate selected.
4. With a saved configuration, run a phase-only assignment. It changes that phase and retains the other phases and team review. On a fresh project the same command reports missing phases.
5. Supply a shared list containing a duplicate harness, an empty entry, or an invalid maximum. Also try `teamreview` with a maximum, or both `impl=` and `implementation=` assignments. Each invocation reports the error and leaves the existing configuration and settings cards intact.
