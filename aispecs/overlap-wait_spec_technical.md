# Overlap waits: a comment on the card and files left out of the check — technical specification (not implemented)

Implements [overlap-wait F](overlap-wait_spec_functional.md). Changes [workflow T§12.2](workflow_spec_technical.md#122-affected-files), [workflow T§12.3](workflow_spec_technical.md#123-dispatch-rule) and [operations T§2.5](workflowops_spec_technical.md#25-settings). No new Trello endpoint: the comment uses the comment calls kankan already makes, so `kanban_requirements.md` is unchanged.

## 1. The dispatch rule returns the shared entries

**Implements F§2 (the files named).** `overlap.waits_for` returns `dict[str, Wait]` instead of `dict[str, str]`, where `Wait` is a frozen dataclass `(short_link: str, card_id: str, shared: tuple[str, ...])`. `shared` holds the entries of the waiting card's (already filtered, §3) files that overlap at least one entry of the card waited for, in plan order, without duplicates. `workflow.overlaps` and `WaitContext.overlaps` carry `Wait`; the `OVERLAPS` reason still formats `short_link`, so `kankan status`, the status JSON and the eligibility reasons are unchanged.

## 2. The comment

**Implements F§2.** A new dispatcher step `_overlap_reports(cycle)`, run each cycle after the waits are computed, beside `_branch_reports` ([workflow T§5.4 rule 8](workflow_spec_technical.md#54-eligibility)):

1. For each card of `Implementation` whose eligibility reason is `overlaps <short>` (the reason, not mere presence in `overlaps`: an earlier reason of [workflow T§5.4](workflow_spec_technical.md#54-eligibility) wins), let `key = <short of the card waited for>`.
2. If `dispatcher.state.json` `overlap_reported[card_id] == key`, skip. Otherwise post with `trello.comment_once(card_id, text, op_id)`, op-id `overlap-<cardId>-<short>`, then record `overlap_reported[card_id] = key`. The op-id makes the comment unique per card waited for, so a wait that ends and begins again for the same card finds the earlier comment and posts nothing (F§2, one comment per card waited for).
3. Entries of `overlap_reported` whose card no longer waits for an overlap are dropped (no Trello call).

The text is `messages.OVERLAP_WAIT`, formatted with the URL `https://trello.com/c/<short>`, the title of the card waited for (from the snapshot; the parenthesized title is omitted when that card is no longer on the board), and the shared entries in backticks joined by `, `, the first 10, then `messages.OVERLAP_WAIT_MORE` (`and {n} more`). No label, no `notify.mention` (a routine comment, [workflow T§20](workflow_spec_technical.md#20-communication-through-trello)). The post is not under the project lock; a failed post is logged (`overlap_comment_failed`) and retried next cycle since the state is not written.

`DispatcherState` gains `overlap_reported: dict[str, str]` (default empty; older state files load without it).

## 3. Exclusions

**Implements F§3.** Applied in `workflow.overlaps` to each card's affected files before building `OverlapInput`, so `waits_for` and the comment see the same lists. `overlap.exclude(files, ignore, small)` keeps an entry unless:

- **listed pattern:** some pattern `p` of `overlap_ignore` covers it, i.e. every path the entry matches is matched by `p`. Implemented as `covers(p, entry)`: the segment matcher of [workflow T§12.4](workflow_spec_technical.md#124-glob-intersection) run as inclusion instead of intersection (an entry segment's language is included in the pattern segment's: a literal is checked with `fnmatch` semantics against the pattern segment; a `*`/`?`/class atom of the entry is covered only by `*` or `**` in the pattern, or by an equal atom); `**` in the entry is covered only by `**` in the pattern. Conservative: when unsure it does not cover, so the entry stays in the check;
- **small file:** the entry has no glob character (`*`, `?`, `[`) and is in `small`, the set of paths of at most `overlap_small_bytes` bytes on the card's integration branch tip.

`small` is computed per integration branch tip with one `git ls-tree -r -l <tip>` filtered to blobs with size ≤ the limit (not run when the limit is 0), cached in memory per cycle and in `affected-files.json` beside the plan cache under the key `small:<tip>:<limit>` (keep only the latest entry per branch). The branch of a card is its `integration_branch` or label branch, as `waits_for` uses.

## 4. Settings

**Implements F§3 (settings).** Two keys in the settings table of `tune.py` ([operations T§2.5](workflowops_spec_technical.md#25-settings)), in a new section `Overlap`, committed or local:

| Key | Values | Default | Description (`messages.TUNE_DESCRIPTIONS`) |
|---|---|---|---|
| `overlap_ignore` | comma-separated paths or globs | empty | Paths or globs left out of the check of overlapping cards in Implementation. |
| `overlap_small_bytes` | whole number ≥ 0 | `100` | Files of at most this many bytes on the integration branch are left out of the check of overlapping cards; 0 turns this off. |

Both are read through `project.settings` at each dispatcher cycle, so an edit applies at the next cycle without a restart. An invalid value takes the default and is reported by `Settings.problems()`, as for the other settings. The user manual's configuration reference is regenerated; `kankan.tune` files get the new commented lines through the existing `tune` maintenance.

## 5. Specification updates on implementation

- [workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards): the comment and the exclusions; [workflow F§6.4](workflow_spec_functional.md#64-affected-files): files left out of the comparison; [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments): the overlap comment among routine comments.
- [workflow T§12.3](workflow_spec_technical.md#123-dispatch-rule): `Wait`, exclusions, `_overlap_reports`; [operations T§2.5](workflowops_spec_technical.md#25-settings): the two keys.

## 6. Tests

- `tests/test_overlap.py`: `exclude` (pattern cover cases of F§4 tests 5–8, conservative cases such as `**/*.md` not covered by `docs/**`), `waits_for` returning `shared` in plan order.
- Dispatcher tests with the fake Trello and a real Git repository: F§4 tests 1–6 and 9 (a `kankan/VERSION` of 7 bytes on the integration branch, limit 0, `HOLD`); repeated cycles post one comment; a new blocker posts a second; a post failure is retried.
- `tests/test_tune_settings.py`: the two keys, their defaults and validation; the configuration reference test is updated.
