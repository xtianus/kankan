# Antigravity quota groups — functional specification (not implemented)

Card [`jIKjZwXc`](https://trello.com/c/jIKjZwXc). Antigravity gives an account two separate quotas: one for the Gemini models and one for the Claude and GPT models. This feature makes kankan treat them as two harnesses that run the same program. It amends [agy-harness F§2–F§7, F§10 and F§13](agy-harness_spec_functional.md#2-the-harness), [harness-usage F§2](harness-usage_spec_functional.md#2-the-allowance-of-a-harness), [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters), [agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card), [harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness), [setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan) and [inspector F§1](inspector_spec_functional.md#1-when-kankan-inspects-an-error). Everything not mentioned here works for both harnesses as it works for `agy` today. The technical side is in the [technical specification](agy-quota-groups_spec_technical.md).

## 1. Problem

`agy usage` reports each quota with its own 5-hour and weekly windows. For example, on 2026-12-31 a Google AI Pro account had 39% (5 hours) and 32% (week) left for Gemini, and 100% of both for Claude and GPT. kankan has a single `agy` harness, so:

- it takes the lowest percentage of the two groups as the allowance of all Antigravity models. When Gemini is used up, the Claude models stop too, although their quota is intact;
- an agent stalled by the limit of one group stops new agents of the other;
- a setting card holds one type per harness, so a phase cannot use a Gemini model and a Claude model of Antigravity side by side;
- pauses and usage reserves cannot tell the two quotas apart.

## 2. Decisions proposed for approval

1. **Two harnesses.** The Gemini quota and the Claude and GPT quota each get a harness, as the card suggests. The alternative, one `agy` harness that keeps two quotas inside, would still allow only one Antigravity model per phase and would need new kinds of pauses and reserves.
2. **Names: `agy` and `agy3p`.** `agy` stays, for the Gemini models, so the boards, types and running agents that use Gemini do not change. The new harness is `agy3p` ("third party"), after the name Antigravity gives that quota (`3p-weekly`, `3p-5h`). Another name made of lowercase letters and digits, such as `agyclaude`, works equally well, but that group also covers GPT models.
3. **`agy3p` starts disabled.** Nobody starts using the second quota without choosing to.
4. **A Claude or GPT model already chosen under `agy` is not moved automatically.** kankan says on the card what to tick ([§7](#7-existing-boards)). Until the user does, that card has no Antigravity type in force, or the Gemini type given to `kankan up`.

## 3. The two harnesses

| | `agy` | `agy3p` |
|---|---|---|
| Models | those whose Antigravity model ID begins with `gemini`, `gemma` or `orchestrator`. Orchestrator belongs here because Antigravity counts it in the Gemini quota | every other model: today Claude Opus and Claude Sonnet, and GPT when offered |
| Example type | `agy-gemini4neon-high` | `agy3p-opus55-high` |
| Quota | "Gemini Models" | "Claude and GPT models" |
| Agents | `impl-agy-1` | `impl-agy3p-1` |
| Label colour | yellow | dark yellow |

- **When `agy3p` is known.** kankan knows `agy3p` where `agy` is installed and the last list of models read from Antigravity has at least one model for it. On an account without such models, for example on the free plan, nothing about `agy3p` appears on the board or in `kankan doctor`.
- **Naming `agy3p` where it is not known**, in `kankan up` or `kankan adapter models agy3p`, is refused with the reason: "the agy3p harness is not installed" without `agy`, "agy's catalog has not been read yet" before the first reading, otherwise "the agy3p harness is not available: Antigravity offers no Claude or GPT model to this account".
- **When its models disappear later**, `agy3p` follows the rules of a harness that cannot run ([harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness)): it takes no new card, its choices stay on the setting cards, and a card with an `agy3p` type in force gets `Error` and the comment "`<type>` cannot run: Antigravity offers no Claude or GPT model to this account; untick `agy3p enabled` or wait until it does". The `Error` goes when the models come back.
- **Where it appears.** Once known, `agy3p` has everything a harness has: its checklist after the one of `agy` on the six setting cards, its `do not use agy3p for <phase>` items on newly normalized cards, its items on `Global Commands`, its own number of agents per phase in `kankan up`, its agent headings in card descriptions (`## agent: agy3p`) and its rows in `kankan status`. `kankan doctor` or the next `kankan up` adds the checklists, with `agy3p enabled` unticked unless `kankan up` assigns it.
- **The name `agy` means Gemini only.** Pausing `agy`, `do not use agy for review` or `## agent: agy` do not concern `agy3p`. To exclude Antigravity altogether, name both.
- **Listing models.** `kankan adapter models agy` lists the models of `agy`, and `kankan adapter models agy3p` those of `agy3p`.
- **Configuration.** What the user configures for `agy` in `agents.json`, the `names` list included, applies to both harnesses. An `agy3p` entry there changes `agy3p` only. A name given to a Claude model makes a type such as `agy3p-<name>-high`. An invalid `names` entry stops only the harness of the model it is about, and stating a model's maker does not move it to the other harness.

## 4. Allowance, reserve and pauses

- **Each harness has the allowance of its own group.** `kankan status` shows one usage line for each that serves a phase, for example `agy: 5h 39% left, …` and `agy3p: 5h 100% left, …`, from the same reading. At 0% only the harness of that quota stops taking new cards.
- **A group kankan does not recognize** as either quota, for example after Antigravity renames them, counts for both harnesses: each uses the lowest percentage among its own group and the unrecognized ones. A harness with no group at all has an allowance shown as not reported, which does not stop it.
- **Usage limits.** An agent stopped by the quota of one harness stops new agents of that harness only. Automatic recovery after the reset ([agy-quota-resume F](agy-quota-resume_spec_functional.md)) works for both, each agent with the reset shown on its own screen. A card reassigned from a stalled `agy` agent can go to `agy3p`, and the other way round.
- **Reserve and pauses.** `Global Commands` has separate pause, pause-until-reset and `reserve …` items for `agy3p`, and `usage_limits` accepts it. Without a value it has the usual limit of 80%.

## 5. What the two harnesses share

- **The login.** There is one Antigravity account. A sign-out noticed by an agent or a check of either harness stops both. The `Login` card and `kankan status` show it once, as `agy`, also when only `agy3p` is enabled. `login agy` signs both back in, and `login agy3p` does the same. The cards waiting for either harness are listed together.
- **The program.** The skills, the list of models and the user's Antigravity settings are the same for both. `kankan doctor` reports the program, the login and the reading of the models once, under `agy`.

## 6. Reviews, partners, token usage and Inspector

- **Reviewer choice, team review and partners** treat them as two harnesses. With both enabled on `Team Review Agents`, both are asked, so a team review can have a Gemini and a Claude teammate from Antigravity.
- **Token usage.** Each conversation is counted once, under its model, also when both harnesses worked on the same card.
- **Inspector.** An error of an agent of one of the two harnesses is not inspected by the other, since both run the same program.

## 7. Existing boards

- Gemini types, their agents, labels, pauses and reserves go on unchanged. From the first reading after the update, the allowance of `agy` is Gemini's alone.
- A setting card on which `agy` has a Claude or GPT type in force can no longer offer it under `agy`. As for any withdrawn model ([setting-tree F§7](setting-tree_spec_functional.md#7-paths-written-by-kankan)), its `agy` checklist shows the type given to `kankan up` when that is a Gemini one, otherwise the first choice to make, and then `agy` takes no card there until the user chooses. If no other harness serves the phase, its cards wait. In both cases the card gets one comment, in place of the usual one: "kankan: agy: `agy-opus55-high` is now `agy3p-opus55-high`; to use it, tick `agy3p enabled` and choose it on the `agy3p` checklist".
- An agent of such a type that holds a card finishes it. Until then it still counts as an `agy` agent.
- `kankan up` refuses such a type with a message that names the new one. In a card's agent heading or implementer label it is handled as any type that is no longer offered.
- Items about `agy` that were meant for all of Antigravity (pauses, reserves, `do not use agy …`, `## agent: agy`) concern only Gemini from the update on. This matters once the user enables `agy3p`.
- Cards normalized before `agy3p` was known do not have the `do not use agy3p …` items. As for any new harness, the user adds them by hand or normalizes the card again ([disabled-harness-normalization F§2](disabled-harness-normalization_spec_functional.md#2-cards-normalized-under-an-earlier-version)).

## 8. Acceptance tests

1. With an account that offers Gemini and Claude models, `kankan doctor` adds an `agy3p` checklist with `agy3p enabled` unticked after `agy` on the six setting cards. The `agy` checklists offer no Claude model, and those of `agy3p` no Gemini model.
2. On an account with Gemini models only, no card, `Workflow` checklist, `Global Commands` item or `kankan doctor` line mentions `agy3p`, and `kankan up impl=agy3p-opus55-high:1` is refused with the third message of [§3](#3-the-two-harnesses). When the Claude models of an account disappear while an `agy3p` type is in force, its setting card gets the `Error` of §3, which goes when they come back.
3. `kankan up impl=agy-gemini4neon-medium:1,agy3p-opus55-high:1` enables both on `Implementation Agents`, and two cards are implemented at the same time by `impl-agy-1` and `impl-agy3p-1`.
4. With 0% left for Gemini and quota left for Claude and GPT, new cards go to `agy3p` and not to `agy`, and `kankan status` shows `0% left` for `agy` and the percentages of `agy3p`. A card that only `agy` may take waits with `agy allowance used up, resets …`. The opposite case works in the same way.
5. While an `agy` agent is stalled by its quota, `agy3p` takes new cards, and a card reassigned from the stalled agent can go to `agy3p`. The stalled agent resumes by itself after its reset.
6. `Global Commands` shows separate items for the two harnesses. `pause agy` leaves `agy3p` working, and `reserve agy3p usage above 80%` holds back `agy3p` only.
7. With Antigravity signed out, agents of both harnesses stall, the `Login` card asks once for `agy`, and one completed `login agy` resumes both.
8. A card implemented by `agy` with an `agy3p` partner, and one with both as teammates, count every conversation once in `card-cost.md`, under its model.
9. A board with `agy-opus55-high` in force on `Review Agents` gets the comment of [§7](#7-existing-boards) once, both when `kankan up` had named that type and when it had named a Gemini one, and the checklist ends as described there. An agent of that type that holds a card finishes it. `kankan up review=agy-opus55-high:1` is refused with a message naming `agy3p-opus55-high`.
10. When `agy usage` reports only groups that kankan does not recognize, both harnesses have the lowest percentages reported. When it reports only the Claude and GPT group, the allowance of `agy` is shown as not reported.

## 9. Out of scope

- Moving a card or an agent by itself from one quota to the other when one is used up, beyond the usual choice among the enabled types.
- More than one Antigravity account.
- Splitting the quotas of other harnesses, such as Claude Code's separate limits for a single model.
- Paid credits that Antigravity can use after a quota is finished.
