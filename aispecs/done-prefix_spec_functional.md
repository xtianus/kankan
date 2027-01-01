# State prefix on finished cards — functional specification

This fix makes [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix) hold for cards that leave the phase lists. The state prefixes are `👷 `, `😴 `, `🟢 ` and `⚪ `.

## 1. Problem

An integrated card sometimes reaches `Done` with `👷 ` still in its title. The prefix then stays, also after the user moves the card to a list of their own.

## 2. Behaviour

When an instance's work on an open card ends and no other instance holds the card, kankan removes the state prefix from its title, wherever the card is on the board. This includes a card kankan has just moved to `Done` and a card the user moved out of kankan's lists while an instance held it. A card that another instance has taken keeps the prefix of its new holder.

If that removal fails, for example because Trello is unreachable or the instance stopped, kankan removes the leftover prefix later from a card in a phase list, `Blocked` or `Done` that no running instance holds. It does so at its regular board polling. This also cleans the cards that are in `Done` or `Blocked` with a leftover prefix when kankan is updated. `kankan reconcile` reports such a prefix in these lists and removes it when asked to repair.

The rest of the title is preserved. `✅ ` is not a state prefix: removing a state prefix leaves it in place, also when it stands beside the state prefix. The separate rule of [workflow F§5.1](workflow_spec_functional.md#51-normalization) is unchanged: at its regular polls kankan removes a leading `✅ ` from a card in `Done` or `Blocked`, whoever wrote it. As in the phase lists, kankan cannot tell a state prefix from the same icon typed by the user at the start of a title, and removes it. In `Blocked` and `Done`, a leftover `🚦 ` waiting prefix on a card held by no running instance is also removed at regular polls and by `kankan reconcile` (leaving `✅ ` in place), while in the phase lists `🚦 ` marks queued waiting cards and is not removed as stale ([waiting-prefix F§4](waiting-prefix_spec_functional.md#4-stale-prefixes-and-kankan-reconcile)).

## 3. Out of scope

- kankan does not search the user's own lists for leftover prefixes. A card that already left `Done` with a prefix is corrected by editing its title, or by moving it to `Done` until the prefix disappears.
- Archived cards keep the title they were archived with.

## 4. Acceptance checks

1. An integrator completes a card and kankan moves it to `Done` before the integrator reports the end of its work. The title loses `👷 ` without any action of the user.
2. The same happens, and the user moves the card from `Done` to a list of their own before the instance's work on it ends. The title loses `👷 ` there.
3. An instance loses a card that another instance has taken. The title keeps the prefix of the new holder.
4. Cards titled `👷 A` in `Done` and `⚪ B` in `Blocked`, held by no running instance, become `A` and `B` at a regular poll. `kankan reconcile` reports both beforehand and removes both prefixes when asked to repair.
5. A card titled `👷 D` in a list of the user keeps its title at regular polls and when `kankan reconcile` repairs. When `kankan reconcile` repairs, `✅ C` in `Done` keeps its title and `✅ 👷 E` in `Done` becomes `✅ E`. A regular poll turns them into `C` and `E`, by the normalization rule.
6. A card in `Done` still held by a running instance keeps its prefix until that instance finishes with it.
