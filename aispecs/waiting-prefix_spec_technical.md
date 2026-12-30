# Waiting card title prefix — technical specification (not implemented)

Implements [waiting-prefix F](waiting-prefix_spec_functional.md). Changes [workflow T§4.6](workflow_spec_technical.md#46-title-prefixes) (prefix table, stale-prefix rules and title display), [done-prefix T§2–§3](done-prefix_spec_technical.md#2-a-lost-task) (`Launcher.clear_prefix` and leftover prefixes in `Blocked` and `Done`), [agents T§6.2](workflowagents_spec_technical.md#62-the-dispatch-cycle) (a new step `waiting_prefix` and snapshot refresh after `stale_prefixes`), [operations T§5.1](workflowops_spec_technical.md#51-kankan-reconcile) (reconcile reporting of `stale_prefix` in `Blocked` and `Done` vs phase lists) and [operations T§2.3](workflowops_spec_technical.md#23-board-binding) (takeover warning). It adds no setting, no CLI command, no record field and no state file: the card's title on Trello is the whole state. It reuses the existing title rename and live card read endpoints of [Kanban requirements C11](kanban_requirements.md); extend C11's wording to include the `🚦 ` waiting prefix.

## 1. Overview

| Part | Where |
|---|---|
| `PREFIXES["waiting"] = "\U0001F6A6 "`, `WAITING`, prefix classification and stripping helpers | `kankan/prefix.py` |
| Ownership-aware wrappers `has_waiting_prefix`, `has_non_normalized_prefix`, `has_phase_stale_prefix` | `kankan/fastpoll_titles.py` |
| `Watch` and the dispatcher step `run` that adds and removes `🚦 ` | new module `kankan/waitingprefix.py`, which does not import `dispatcher` |
| `waiting_for_turn`, observation in `dispatch`, `_waiting_prefix` in `STEPS`, updated `remove_stale_prefixes` and `_overlap_reports` | `kankan/dispatcher.py` |
| Reconcile `stale_prefix` detection split between phase lists and `Blocked`/`Done` | `kankan/diag.py` |
| `clear_prefix` stripping both instance prefixes and `🚦 ` while keeping `✅ ` | `kankan/launcher.py` |
| Takeover warning (`init.stranded`) checking `has_instance_prefix` rather than any workflow prefix | `kankan/init.py` |
| Dependency target titles projected with `fastpoll_titles.effective_title` | `kankan/deps.py` |

## 2. Prefix helpers and classification

**Implements F§1, F§3, F§4.**

In `kankan/prefix.py`:
- Add `"waiting": "\U0001F6A6 "` to `PREFIXES` and expose `WAITING: str = PREFIXES["waiting"]`. `_EMOJI` is built from `PREFIXES.values()`, so `plain_title_once`, `plain_title`, `leading_fires` and `remove_one_fire` automatically recognize `🚦` (with or without its space and with an optional emoji variation selector `U+FE0F`).
- Partition the prefix emojis explicitly so future non-instance prefixes cannot be misclassified as instance prefixes:
  - `_INSTANCE_EMOJI`: the five instance states (`working`, `stalled`, `waitinguser_warm`, `waitinguser_cold`, `waitingtests`);
  - `_WAITING_EMOJI`: `PREFIXES["waiting"][:-1]`;
  - `_NORMALIZED_EMOJI`: `PREFIXES["normalized"][:-1]`.
- Update and add pure helpers:
  - `has_instance_prefix(name) -> bool`: true iff any leading kankan prefix of `name` is in `_INSTANCE_EMOJI` (returns `False` for `✅` and `🚦`).
  - `has_waiting_prefix(name) -> bool`: true iff any leading kankan prefix of `name` is `_WAITING_EMOJI`.
  - `has_non_normalized_prefix(name) -> bool`: true iff any leading kankan prefix of `name` is not `_NORMALIZED_EMOJI` (an instance prefix or `🚦`).
  - `has_phase_stale_prefix(name) -> bool`: true iff any leading kankan prefix of `name` is not `_WAITING_EMOJI` (an instance prefix or `✅`).
  - `with_waiting_prefix(name) -> str`: returns `WAITING + plain_title(name)`. Replaces any stacked or stale leading workflow prefixes with one `🚦 ` and avoids duplication; when `name` already equals `WAITING + plain_title(name)` it returns `name` unchanged.
  - `without_instance_prefixes(name) -> str`: removes leading prefixes in `_INSTANCE_EMOJI` only, keeping `_NORMALIZED_EMOJI` and `_WAITING_EMOJI` as written.
  - `without_non_normalized_prefixes(name) -> str`: removes leading prefixes other than `_NORMALIZED_EMOJI` (strips instance prefixes and `🚦`, keeps `✅` as written).
  - `without_phase_stale_prefixes(name) -> str`: removes leading prefixes other than `_WAITING_EMOJI` (strips instance prefixes and `✅`, keeps `🚦` as written).
  - `without_waiting_prefixes(name) -> str`: removes leading `_WAITING_EMOJI` prefixes only, keeping any other leading prefix as written.

In `kankan/fastpoll_titles.py`, add three thin ownership-aware wrappers alongside `has_workflow_prefix` and `has_instance_prefix`:
- `has_waiting_prefix(card, journal) -> bool`
- `has_non_normalized_prefix(card, journal) -> bool`
- `has_phase_stale_prefix(card, journal) -> bool`

Each projects `effective_name(card, journal)` first so kankan's owned fast-poll indicator `🔥 ` is peeled before inspecting workflow prefixes, while a user-authored `🔥` stays part of the inner title. Because `mutate_workflow_title`, `leading_fires` and `remove_one_fire` already delegate to `plain_title_once`, an owned outer `🔥 ` composes with `🚦 ` (`🔥 🚦 <title>`) and keeps the title journal updated; a user-authored `🔥` stays after `🚦 ` (`🚦 🔥 <title>`).

Unchanged callers that automatically adopt `🚦 `:
- `cardadd.check_title` uses `prefix.plain_title_once`, so `kankan card add` refuses titles starting with `🚦 ` like any other kankan prefix.
- `normalize.Normalizer.normalize` uses `NORMALIZED + prefix.plain_title(eff)`, so a card moved to `Normalization` loses `🚦 ` and gets `✅ ` without changing `normalize.py`.
- `Launcher.refresh_prefix` uses `want + prefix.plain_title(name)`, so activation replaces `🚦 ` with `👷 ` in a single rename.

## 3. Deciding which cards wait

**Implements F§2.**

`kankan/waitingprefix.py` defines:

```python
@dataclass
class Watch:
    """What one dispatch walk observed for the `🚦 ` prefix: unheld cards that qualify for it, and unheld cards that
    definitely do not."""
    waiting: set[str] = field(default_factory=set)
    others: set[str] = field(default_factory=set)
```

`CycleReport` gains `waiting_watch: waitingprefix.Watch = field(default_factory=waitingprefix.Watch)`.

In `kankan/dispatcher.py`:
- Define `ALL_IGNORED: frozenset[str] = frozenset({forcestart.SLOTS, forcestart.RESERVE})`.
- Extract `_could_take_ignoring(card: Card, phase: str, ctx: Context, decision: Decision, ignored: frozenset[str]) -> bool` from `offered`: true when `decision.eligible`, `isinstance(decision.result, str)`, `decision.result != READING_USAGE`, `ignored` is non-empty, and `roomy_types(card, phase, ctx, ignored)` contains at least one type that is free or whose harness has no known allowance or `not allowance.used_up()`. (`usage._window` already turns a window whose reset time has passed into 100% left.)
- `offered(card, phase, ctx, decision)` delegates to `_could_take_ignoring(card, phase, ctx, decision, forcestart.IGNORED.get(phase, frozenset()))`, preserving `Force start`'s rule unchanged (in particular, `integration` still ignores `{RESERVE}` only for `Force start`).
- `waiting_for_turn(card: Card, phase: str, ctx: Context, decision: Decision) -> bool` returns `True` when any of:
  1. `decision.result == workflow.DEPENDENCY` (covers both `impl` dependency waits and post-analysis `analysis` dependency waits, including pending checks and dependency problems, after higher-precedence eligibility rules);
  2. `phase == "impl"` and `card.id in ctx.overlaps` and `decision.result == workflow.OVERLAPS.format(short=ctx.overlaps[card.id].short_link)` (after higher-precedence eligibility rules);
  3. `_could_take_ignoring(card, phase, ctx, decision, ALL_IGNORED)` (covers missing slots — including `integration` slots, `waitingtests` and blocked idle instances filling the maximum — and usage reserves in all four phases, while excluding unavailable harnesses, agent restrictions, disabled phases, `HOLD`, errors, approvals, and `READING_USAGE`).

Note on `Force start` ticked:
- In `integration` while the integrator is busy, `decide`'s second pass ignores `{RESERVE}` only and still returns a slot reason (`decision.eligible` is `True`); `_could_take_ignoring(..., ALL_IGNORED)` finds the integrator type and returns `True`.
- In `impl` with a dependency or overlap wait, `decide` stops before agent selection and returns `DEPENDENCY` or `OVERLAPS`, which branches 1 and 2 match.
- When a fresh usage reading shows the allowance is used up, `_could_take_ignoring(..., ALL_IGNORED)` returns `False` and `waiting_for_turn` returns `False`.

**The observation in `dispatch`.** `dispatch` takes one more optional parameter, `waiting: Optional[waitingprefix.Watch] = None`, passed `cycle.report.waiting_watch` by `_dispatch`. For each card in the walk that is not held (`not (record is not None and record.held)`):

| The walk found | Recorded as |
|---|---|
| `waiting_for_turn(card, phase, ctx, decision)` is `True` | `waiting.waiting` |
| any other string reason except `READING_USAGE` and `workflow.CONTROL_CARD` | `waiting.others` |
| `READING_USAGE`, `workflow.CONTROL_CARD`, or an `AgentType` (whether or not `assign` succeeds) | nothing: the title is left as it is in this cycle |

## 4. The dispatcher step `waiting_prefix`

**Implements F§2 and F§3.**

Add `("waiting_prefix", _waiting_prefix)` to `dispatcher.STEPS` right after `("force_start", _force_start)` and before `("reserve_reports", _reserve_reports)`.

`_waiting_prefix(cycle)` does nothing when `"dispatch" in cycle.report.errors`, `cycle.dispatch_ctx is None`, or the dispatcher's lease (`dispatcher_ref()`) no longer matches `cycle.actor.ref_oid`. Otherwise it calls `waitingprefix.run(cycle.project, cycle.snapshot, cycle.records, ctx.control_cards, cycle.report.waiting_watch, cycle.holder_alive)`.

`waitingprefix.run` reads `journal = fastpoll_titles.view(project)` once and computes `phase_lists = {lists[phase] for phase in instances.PHASES}` and `rest_lists = {lists["blocked"], lists["done"]}` (using the same list definition as `dispatcher.stale_prefix_lists`). It performs two passes, always taking `project_lock(project.paths)` before `fastpoll_titles.mutate_workflow_title` (which acquires the card title lock, preserving the `project_lock` → `title_lock` order of `fast-poll-indicator T§2` and `remove_stale_prefixes`):

**1. Adding (`card_id` in `sorted(watch.waiting)`):**
- Look up `card = snapshot.cards.get(card_id)`; skip if absent, closed, in `control_cards`, or not in `phase_lists`.
- Fast path: compute `eff = fastpoll_titles.effective_name(card, journal)`. If `eff == prefix.with_waiting_prefix(eff)` (already cleanly `🚦 <plain>`), skip with zero Trello requests.
- Under `project_lock(project.paths)`:
  - Read `card_ref(card_id)` fresh. If `value is not None and (value.meta.get("held") or value.meta.get("holder"))`, skip (an instance just claimed or activated the card).
  - Call `fastpoll_titles.mutate_workflow_title(project, card_id, transform, live_check=...)`, where `live_check` requires `not fresh.closed and fresh.list_id == card.list_id and hold not in fresh.label_ids`, and `transform(inner)` computes `target = prefix.with_waiting_prefix(inner)`, returns `None` when `target == inner`, and otherwise appends to a local list (matching the `stripped: list[str] = []` pattern in `dispatcher.remove_stale_prefixes`) and returns `target`.
  - Log `project.log("waiting_prefix_added", card=card_id)` only when that local list is non-empty (since `mutate_workflow_title` also returns a truthy `Card` when `transform` returns `None` or the raw title is unchanged).

**2. Removing (each open card in `list(snapshot.cards.values())` not in `control_cards` with `fastpoll_titles.has_waiting_prefix(card, journal)`):**
- **In `phase_lists`:** skip if `records.get(card.id)` has `held` set, or if `card.id not in watch.others`. Under `project_lock(project.paths)`: read `card_ref(card.id)` fresh and skip if `value is not None and (value.meta.get("held") or value.meta.get("holder"))`; call `mutate_workflow_title` with a wrapper around `prefix.without_waiting_prefixes` (recording in a local list when the title changed) and `live_check=lambda fresh: not fresh.closed and fresh.list_id == card.list_id`.
- **In `rest_lists` (`Blocked`, `Done`):** skip if `holder_alive(card.id)`. Under `project_lock(project.paths)`: read `card_ref(card.id)` fresh and skip if `holder` is a string with `instances.liveness(project, holder) == "alive"`; call `mutate_workflow_title` with a wrapper around `prefix.without_non_normalized_prefixes` (recording in a local list when the title changed) and `live_check=lambda fresh: not fresh.closed and fresh.list_id == card.list_id`. This cleans cards moved to `Done` or `Blocked` after step 5 (`stale_prefixes`) in the same cycle (for example `unheld._question_impl` moving a waiting question card to `Done` on `Question done`). Cards already cleaned by step 5 no longer carry `🚦 ` in `cycle.snapshot` because `_dispatch` calls `cycle.refresh()`.
- **Other lists (`Normalization`, `kankan`, user lists):** skipped.
- Log `project.log("waiting_prefix_removed", card=card.id)` only when the local change list is non-empty.

In both passes, a per-card `try ... except KankanError` wraps the `with project_lock(project.paths):` block (covering `project.refs.read(card_ref(...))` as well as `mutate_workflow_title`). `Status.CONFIG_ERROR` is re-raised so fatal configuration errors still reach `dispatcher.cycle`; any other `KankanError` is logged as `waiting_prefix_failed` (`card`, `error`) and the pass continues with the remaining cards. No retry state is stored: the next cycle compares the snapshot against the facts again.

## 5. Stale prefixes, release, reconcile, init and title display

**Implements F§3 and F§4.**

- **`dispatcher.remove_stale_prefixes` and `_stale_prefixes`:**
  - In `phase_lists`: candidate becomes `fastpoll_titles.has_phase_stale_prefix(card, journal)` and transform becomes `prefix.without_phase_stale_prefixes`. Leftover instance prefixes and `✅ ` are removed while `🚦 ` is left untouched, so `stale_prefixes` (step 5, before `dispatch`) never strips `🚦 ` from waiting cards and `kankan reconcile --fix` leaves `🚦 ` alone in phase lists.
  - In `rest_lists` (`Blocked`, `Done`): candidate becomes `fastpoll_titles.has_non_normalized_prefix(card, journal)` and transform becomes `prefix.without_non_normalized_prefixes`. Both stale instance prefixes and `🚦 ` are removed (including stacked forms like `✅ 🚦 E`, `🚦 ✅ F`, `👷 🚦 G`), keeping `✅ ` for normalization.
  - In `_stale_prefixes(cycle)`: call `cycle.refresh()` when `remove_stale_prefixes(...)` returns a non-empty list, so that a card starting the cycle as `🚦 ✅ F` in `Done` is seen as `✅ F` by step 7 (`Normalizer._strip_outside`) and becomes `F` in the same cycle.
- **`Launcher.clear_prefix` (`kankan/launcher.py`):** use `prefix.without_non_normalized_prefixes` instead of `prefix.without_instance_prefixes`, so a `🚦 ` left on a held card (for example a user replacing `👷 ` with `🚦 `) is also cleared when the holder releases the card, while `✅ ` stays.
- **`diag._detect` and `diag._stranded` (`kankan/diag.py`):**
  - `diag._stranded` keeps calling `fastpoll_titles.has_instance_prefix`, which now returns `False` for `🚦 ` (no false `stranded_card`).
  - `diag._detect` splits `phase_lists, rest_lists = dispatcher.stale_prefix_lists(project)`: in `phase_lists` it reports `stale_prefix` iff `fastpoll_titles.has_instance_prefix(card, journal) and not holder_alive`; in `rest_lists` it reports `stale_prefix` iff `fastpoll_titles.has_non_normalized_prefix(card, journal) and not holder_alive`. Existing messages (`RECONCILE_STALE_PREFIX`, `RECONCILE_PREFIX_REMOVED`) and remedy (`RECONCILE_REMEDY_FIX`) stay unchanged.
- **`init.stranded` (`kankan/init.py`):** replace the inline check `prefix.plain_title(effective[card.id]) != effective[card.id] and not effective[card.id].startswith(...)` with `prefix.has_instance_prefix(effective[card.id])`, so waiting cards with `🚦 ` are not reported as cards held by another clone.
- **Title display (`kankan/deps.py`, `kankan/dispatcher.py`):**
  - In `deps.Evaluator`: store `self.project = project` and project `Target.title` when `target is not None and isinstance(target.name, str)` using a helper that preserves the journal-after-read invariant ([fast-poll-indicator T§4](fast-poll-indicator_spec_technical.md#4-effective-names-and-activity)): when `getattr(self.project, "paths", None)` is present, snapshot targets (`short in self.cards`) use a lazily read per-pass `JournalView` (read after `snap`), while lazily fetched targets (`short not in self.cards`) read a fresh `fastpoll_titles.view(self.project)` after `self.fetch(short)` (via `fastpoll_titles.effective_title(self.project, target)`); when `project` is a minimal unit-test stub without `paths`, fall back to `prefix.plain_title(target.name)`.
  - In `dispatcher._overlap_reports`: format the blocker's title with `fastpoll_titles.effective_title(project, blocker)` (omitting the parenthesized title if empty) instead of raw `blocker.name`.
  - All other display sites (`diag.py` status, `integrate.py` commit messages, `agentcmds.py` task JSON, `inspector_dispatch.py`) already go through `fastpoll_titles.effective_title` / `prefix.plain_title`.

## 6. Known limits

- A user title edit made between the live read and the rename can be overwritten, as accepted by [workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix).
- A card given `HOLD` or moved to `Blocked` or `Done` while a starting instance holds `held=assigned` keeps `🚦 ` until the launcher rejects/releases the assignment (or dies), and the next poll removes it.
- A card assigned in a cycle whose `assign` call returns `None` or raises a `KankanError` is left untouched in that cycle and judged in the next one.

## 7. Board contract and test strategy

No new Trello endpoint is added; extend [Kanban requirements C11](kanban_requirements.md) to mention the `🚦 ` waiting prefix alongside the instance and normalized prefixes.

All tests are offline with the fake board:
- `tests/test_prefix.py`: `PREFIXES["waiting"]`, `WAITING`, `plain_title`, `has_instance_prefix`, `has_waiting_prefix`, `has_non_normalized_prefix`, `has_phase_stale_prefix`, `with_waiting_prefix`, `without_instance_prefixes`, `without_non_normalized_prefixes`, `without_phase_stale_prefixes`, `without_waiting_prefixes`, and `🔥 ` helpers (`leading_fires`, `remove_one_fire`) with `🚦 `.
- `tests/test_choose_type.py`: `waiting_for_turn` across all four phases (missing slot in all four including `Integration`, `waitingtests` and blocked idle instances, usage reserve, file overlap, dependency in `Analysis` and `Implementation`, `Force start` ticked in `Integration` / with overlap or dependency / with used-up reading, unavailable harnesses, mixed busy + logged-out/paused, higher-precedence eligibility reasons, `READING_USAGE`, agent restrictions and disabled phase).
- `tests/test_waiting_prefix.py` (new): full dispatcher cycles covering [F§6](waiting-prefix_spec_functional.md#6-acceptance-tests) tests 1–20, plus steady-state zero extra renames, `dispatch` error / lost lease no-op, and concurrent claim under `project_lock` preventing an overwrite.
- `tests/test_reconcile.py`: `🚦 A` in `Analysis` (no `stale_prefix`, no `stranded_card`, untouched by `--fix`), `🚦 A` in `Blocked` and `🚦 B`, `✅ 🚦 E`, `🚦 ✅ F`, `👷 🚦 G` in `Done` (reported and repaired keeping `✅ `), user list and `kankan` list untouched.
- `tests/test_dispatcher_cycle.py`: updated `STEPS` order (`waiting_prefix` after `force_start`), `_stale_prefixes` preserving `🚦 ` in phase lists and refreshing snapshot so `🚦 ✅ F` in `Done` becomes `F` in one cycle.
- `tests/test_deps.py`, `tests/test_init.py`, `tests/test_launcher_delivery.py`, `tests/test_card_add.py`: prefix stripping in dependency titles (both snapshot and lazily fetched targets, including `🔥 `), `init.stranded` ignoring `🚦 `, `clear_prefix` removing `🚦 ` while keeping `✅ `, `kankan card add` refusing `🚦 `. (Overlap-comment prefix omission is covered in `tests/test_waiting_prefix.py`, which runs full dispatcher cycles.)
- `tests/test_acceptance_index.py`: add `'waiting-prefix': 6` to `SECTIONS` and map all 20 scenarios of F§6 in `ACCEPTANCE`.
