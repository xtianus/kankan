# Re-ticking a withdrawn combination (not implemented) — functional specification

**Companion:** [`retick_spec_technical.md`](retick_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

A model and effort card ([§21.3](spec_functional.md#213-model-and-effort)) holds one ticked combination per agent checklist. When the agent's adapter stops offering the ticked combination (Codex withdrew a model from its catalog, or the user removed it from the adapter configuration), `doctor` deletes that item while synchronizing the checklist. Today it ticks nothing in its place: the checklist is left without a tick, the card stays invalid with `Error` until someone ticks another item, and the board no longer shows the value the agents use.

The value in force is unaffected in a long-lived clone, which keeps its last valid value. A new clone of the same board (another machine, the live agents runner, a lost state file) has no last valid value and runs with the seeds, which the board does not show either.

Observed on 2026-12-04 on the test board: the codex checklist of `Implementation Agents` had had `gpt-5.6-sol · medium` ticked since kankan created the card on 2026-11-18; Codex no longer offered that model, `doctor` deleted the item and the card stayed invalid ("codex: no models ticked") while the run's new clone used the codex seed `gpt-6-sol · low`.

This feature makes `doctor` put a tick back when it removes the ticked item itself: the board then shows the value in force again and the card becomes valid.

## 2. The rule

When `doctor` synchronizes an existing checklist of a model and effort card and the adapter no longer lists **every** item ticked in it, and no other ticked item of that checklist is one the adapter lists, `doctor` ticks one combination in the checklist instead of leaving it without a tick:

1. the **value in force** for that agent type and role, when the adapter still lists it: the last valid value, or the seed when no valid value was ever recorded in this clone. The agents keep the values they already use: nothing restarts;
2. otherwise the **seed** for that agent type and role (the value in force is a last valid value that the adapter no longer lists). The seed is always listed, since a seed the adapter no longer lists counts as missing and `doctor` asks for a new one first ([§21.3](spec_functional.md#213-model-and-effort)). The card then holds a new value, applied like a tick made by the user: "applied: … → …", and a seat restarts its agent before its next task of that role.

The withdrawn items are deleted as today.

**Never otherwise.** `doctor` ticks nothing when the checklist has no ticked withdrawn item: a checklist the user left without a tick, or with two ticks, stays invalid as today. When a ticked withdrawn item sits next to a ticked listed item, deleting the withdrawn one leaves exactly one tick: the card becomes valid with the user's other tick, and `doctor` adds nothing. When the seed is missing and cannot be asked (no terminal, `--no-fix`, `--offline`), `doctor` stops with the manual step as today, before touching the cards. `init` has nothing to re-tick: it creates new cards, with the value in force ticked.

## 3. What the user is told

`doctor` prints, and comments on the card once per replaced tick:

> codex: `gpt-5.6-sol · medium` is no longer offered; ticked `gpt-6-sol · low`, the value in force

or, in the second case of §2:

> codex: `gpt-5.6-sol · medium` is no longer offered; ticked the seed `gpt-6-sol · low` from ~/.config/kankan/agents.json

The comment mentions nobody: nothing is wrong any more, and the user can tick another item as on any valid card. The `Error` that kankan put on the card for the withdrawn tick goes away when the card is judged valid.

## 4. Changes to the main specification

- **[§21.3 Model and effort](spec_functional.md#213-model-and-effort), "Changes to the lists":** "A ticked item that disappears makes the card invalid: `Error`, and the last valid value stays in force until the user ticks another item" becomes: until the next `doctor`, which ticks the value in force (or the seed) in its place by the rule of §2, with the comment of §3; a card whose ticked item disappears stays invalid only until then.
- **[§15.5 `kankan doctor`](spec_functional.md#155-kankan-doctor---no-fix---offline):** the setting cards' "checklist items synchronized with the adapters' lists" adds "a ticked item no longer listed is replaced by the value in force".
- **[§21.5 Acceptance tests](spec_functional.md#215-acceptance-tests), test 6:** "a removed ticked item makes the card invalid" becomes "a removed ticked item makes the card invalid until `doctor` ticks the value in force in its place (or the seed when the value in force is withdrawn too), with a comment; `doctor` ticks nothing on a checklist the user left without a tick, or with a listed item still ticked".

## 5. Acceptance tests

1. A codex checklist whose only tick the adapter withdraws, with a last valid value still listed: `doctor` deletes the item, ticks the last valid value, prints and comments §3; the card is valid; no agent restarts.
2. The same in a new clone (no last valid value): `doctor` ticks the seed; the card is valid with the seed as its value.
3. The withdrawn tick is also the last valid value: `doctor` ticks the seed; the evaluation comments "applied: … → …"; a seat restarts its agent before its next task of that role.
4. A checklist with no tick, or with two listed ticks: `doctor` ticks nothing; the card stays invalid as today.
5. A withdrawn tick next to a listed tick: `doctor` deletes the withdrawn item and ticks nothing; the card is valid with the listed tick.
6. `doctor` interrupted between the tick and the deletion: the next `doctor` deletes the withdrawn item and ticks nothing more; the card is valid.
