# Short syntax for `kankan up` — functional specification (not implemented)

## 1. Shared defaults and overrides

With `kankan up`, the user can supply a shared list of agent types. Types within an argument are separated by commas. The user can also spread the list across several arguments, with each argument containing one or more complete entries. The shared list allows one type per harness.

Each type in the shared list or a named phase list can specify a positive integer maximum for its instances in that phase. An omitted maximum defaults to 5.

Analysis, Implementation, Review and Integration each inherit the shared list and its maxima. A named phase override supplies that phase's entire list, including its maxima. The names “impl” and “implementation” both identify the Implementation phase. Normalization has no agent list. The order of types in each resulting phase list breaks dispatch ties under [Agents §6](v0.2/workflowagents_spec_functional.md#6-capacity-and-dispatch).

Team Review inherits the agent types in shared-list order. Its list contains agent types alone. The user can supply a separate Team Review list, including an empty one to clear the teammate selection. Phase and Team Review overrides take precedence wherever they appear in the command.

## 2. Saved configuration, setting cards and feedback

On the first run, one shared list supplies all four required phase lists and the Team Review list. The user can override individual phases or Team Review on that same run. Without a shared list, the first run needs an explicit list for every agent phase. If the user omits Team Review in that form, the Team Review Agents card starts with no teammates selected.

On subsequent runs, a shared list replaces all four saved phase lists and the saved Team Review list, with any overrides applied. When the user supplies explicit assignments alone, the command replaces the lists they name and keeps saved values for omitted lists. Running `kankan up` without configuration arguments, running `kankan start` or using autostart reuses the saved configuration, including its maxima.

Inherited and explicit phase lists follow the same setting-card seeding and harness removal rules as a phase assignment in [Agents §§4.4 and 7.1](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up). Whenever the command supplies a Team Review list, it selects those teammates on the Team Review Agents card and clears all other selections. Omitting Team Review when there is no shared list preserves existing teammate selections. Instances start on demand.

Invalid input is refused before the agent configuration or setting cards change and before instances start. An empty shared-list entry, including a comma at the start or end of an argument, is a usage error. So are an empty phase list, a duplicate phase or Team Review assignment, and any assignment key outside the four agent phases and Team Review. The command identifies the invalid argument, assignment key or conflicting harness. Old seat assignments retain their existing migration hints. Existing agent type and maximum validation applies.

The command's help shows how to supply a shared list, override a phase and clear Team Review. JSON output uses the existing format and reports the resulting saved phase lists with their maxima and the saved teammate list.

## 3. Changes to the v0.2 specification

- [Agents §7.1](v0.2/workflowagents_spec_functional.md#71-kankan-up) accepts a shared default list alongside the phase-by-phase input, including on the first run. It changes the default maximum for a newly supplied phase entry from 1 to 5.
- [Agents §4.4](v0.2/workflowagents_spec_functional.md#44-seeds-and-kankan-up) applies its phase seeding rules to inherited and explicit values and gains the Team Review selection rule in §2.
- [Agents §12](v0.2/workflowagents_spec_functional.md#12-acceptance-tests) gains the acceptance cases below.

## 4. Acceptance tests

1. On a fresh project, supply `claude-opus55-medium` and `codex-gpt62sol-medium` as a comma-separated shared list and supply `claude-opus55-low` as the Integration override. Analysis, Implementation and Review select both shared types with a maximum of 5 each. Integration has only the Claude checklist with `claude-opus55-low` selected and a maximum of 5. Team Review selects both shared types. Running the command again without configuration arguments reuses the saved lists and maxima.
2. Supply `claude-opus55-medium` with maximum 2 and `codex-gpt62sol-medium` with maximum 3 as separate shared-list arguments. Override Review with the Codex type at maximum 4 and Team Review with `claude-opus55-low` alone. Analysis, Implementation and Integration get both types in input order with maxima 2 and 3. Review has only Codex with maximum 4. Only Claude at low effort is selected for Team Review. Moving the overrides before the shared list yields the same lists.
3. On a configured project with Team Review selections, use the shared list and Integration override from case 1 with an empty Team Review assignment and JSON output. The JSON reports the four phase lists and maxima from case 1 and an empty teammate list. Every checklist on the Team Review Agents card has no selection.
4. On a configured project, assign one phase alone and omit its maximum. That phase uses a maximum of 5 for the supplied type. The other phases and Team Review retain their saved lists and the other phases retain their saved maxima. On a fresh project the same input reports the missing phases. Supplying all four phase lists without a shared list or Team Review assignment succeeds, with Team Review showing no teammate selected.
5. Try a duplicate harness in the shared list, a shared-list argument with a trailing comma, an invalid maximum, a maximum in a Team Review assignment, both aliases of Implementation in the same command, an empty Review assignment, and a Normalization assignment. Each invocation reports the error and leaves the existing configuration and setting cards intact.
6. On a fresh project, supply only one shared type and omit its maximum. All four phases are configured with that type at a maximum of 5, and Team Review selects that type.
