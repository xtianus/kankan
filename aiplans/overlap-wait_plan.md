# Overlap waits: a comment on the card and files left out of the check — implementation plan

Implements [overlap-wait F](../aispecs/overlap-wait_spec_functional.md) and [overlap-wait T](../aispecs/overlap-wait_spec_technical.md). Runtime code stays standard library only; `.venv/bin/mypy` must exit 0 at the end; `kankan/VERSION` goes from `0.2.38` to `0.2.39` in the commit.

## 0. Decisions taken while planning

Checked against `kankan-agents` at `da34064`. Eligibility and dispatch are separate, and the latest settings are available through `Project.settings`.

- **Where the comment step runs.** Overlap T§2 places `_overlap_reports` "beside `_branch_reports`", but the eligibility reason `overlaps <short>` only exists inside `dispatcher.dispatch()`, whose context is local and replaced by `_fresh_context` after each assignment. The step therefore runs right **after** the `dispatch` step (before `idle`), and `dispatch` records the `Wait` of each card it gives the `overlaps …` reason. This also catches a card that starts waiting because of an assignment made earlier in the same cycle. The technical specification is corrected in step 6 (overlap T§2 and [agents T§6.2](../aispecs/workflowagents_spec_technical.md#62-the-dispatch-cycle) step 4).
- **Cache key of the small files.** Overlap T§3 names the key `small:<tip>:<limit>` and asks to keep only the latest entry per branch, which the key alone cannot do. The entry is stored as `small:<branch>` with the value `{"tip": …, "limit": …, "paths": [...]}`; a different tip or limit recomputes and overwrites it. The key prefix keeps it apart from the blob-keyed lists that `overlap.affected_files` reads (those keys are 40/64-hex oids, never `small:`).
- **Pattern cover.** A literal entry (no `*`, `?`, `[`) is covered when `overlap.path_matches(pattern, entry)`; only glob entries need the new inclusion matcher.

## 1. `overlap.py`: `Wait`, shared entries and exclusions

- Add the frozen dataclass `Wait(short_link: str, card_id: str, shared: tuple[str, ...])`.
- `waits_for` returns `dict[str, Wait]`. For the chosen card *D* (still the earliest claim), `shared` is the waiting card's entries that overlap at least one entry of *D*, in plan order, without duplicates. Docstring updated.
- Add `has_glob(entry) -> bool` (`*`, `?` or `[` present).
- Add `covers(pattern, entry) -> bool`: literal entry → `path_matches(pattern, entry)`; glob entry → an inclusion variant of `_match` over `_segments(pattern)` and `_segments(entry)`: a `**` of the entry is covered only by a `**` of the pattern; a `**` of the pattern absorbs zero or more entry segments (including entry `**`); two atom segments are compared by `_segment_covers(pattern_atoms, entry_atoms)`. A pattern star can absorb whole entry atoms, equal atoms align, and a pattern character atom can absorb one entry character atom when inclusion is established. This handles `src/*.py` covering `src/[ab].py`. Memoize like `_match`.
- Add `exclude(files, ignore, small) -> list[str]`: keeps an entry unless some `p` in `ignore` covers it, or it has no glob and is in `small`. Order preserved.
- Add `small_files(repo, branch, limit, cache_path) -> frozenset[str]`: empty when `limit == 0` or the branch has no tip; otherwise read the `small:<branch>` entry of `affected-files.json` and reuse it when its tip and limit match, else run `git ls-tree -r -l -z <tip>` once (via `gitutil.run_bytes`), keep the `blob` rows whose size is ≤ `limit`, store the entry with `atomic_write_json` and return the set. A failed `ls-tree` returns an empty set and is not cached. Serialize cache updates with a sidecar lock and re-read under that lock to preserve entries written by different processes.

Tests (`tests/test_overlap.py`):
- Update the existing `waits_for(...) == {"u": "sls"}` asserts (about 15) to compare short links through a helper, e.g. `{k: w.short_link for k, w in result.items()}`.
- New: `shared` in plan order and without duplicates (two entries of the waiting card matching one entry of *D*, and an entry of *D* matching two of the waiting card's).
- New `covers` cases: `docs/**` covers `docs/user-manual.md`, `docs/*.md`, `docs/a/**`, `docs/**/x.md`; does not cover `**/*.md`, `doc/a.md`, `*.md`; `*.md` covers `README.md` but not `docs/a.md`; `kankan/VERSION` covers itself only; `src/[ab].py` is not covered by `src/a.py` (conservative) but is by `src/*.py`.
- New `exclude` cases: small set drops a literal path but never a glob; ignore drops covered entries; order preserved.
- New `small_files` cases with a real Git repository: a 7-byte file in, a 101-byte file out, limit 0 gives the empty set, the cache entry is reused for the same tip and replaced after a new commit, a missing branch gives the empty set.

## 2. `workflow.py`: filtered inputs and `Wait` in the context

- `Context.overlaps: dict[str, overlap.Wait]`; `decide` formats `OVERLAPS` with `ctx.overlaps[card.id].short_link`, so reasons, `kankan status` and its JSON are unchanged.
- `workflow.overlaps(...) -> dict[str, overlap.Wait]`: read `project.settings` once per call (`overlap_ignore` as a list, `overlap_small_bytes` as an int); compute each card's branch exactly as today (`label_branch(...) or cfg.integration_branch` for cards of `Implementation`, `cfg.integration_branch` for the others, overridden by `record.integration_branch` as `overlap._branch` does) **before** filtering, take the small set of that branch from a per-call dict (`overlap.small_files` called once per distinct branch), and pass `overlap.exclude(files(record), ignore, small)` into `OverlapInput`. `waits_for` and the comment thus see the same filtered lists.

Tests (`tests/test_eligibility.py`): the existing fixture builds a real overlap context and keeps the reason assertion.

## 3. Settings: `overlap_ignore`, `overlap_small_bytes`

- `kankan/tune.py`: two rows in a new section `Overlap`, placed after `Integration` in `SETTINGS`: `overlap_ignore` (`comma-separated paths or globs`, default empty, committed file, `kind="list"`) and `overlap_small_bytes` (`bytes, >= 0; 0 turns this off`, default `100`, committed file, `kind="int"`, minimum 0).
- `kankan/messages.py`: the two `TUNE_DESCRIPTIONS` texts of overlap T§4.
- `kankan.tune/config.properties` of this repository: add the commented lines in the layout the `tune` maintenance writes (check with the existing completion code rather than by hand).
- `docs/user-manual.md`: regenerate the configuration table between `BEGIN/END CONFIG REFERENCE` with `config_reference_rows()` of `tests/test_acceptance_index.py`.

Tests: `tests/test_tune_settings.py` — the `expected` defaults dict gains the two keys; an invalid `overlap_small_bytes` (`-1`, `abc`) takes the default and is reported by `problems()`; `overlap_ignore=docs/**, *.lock` parses to two entries. `test_config_reference_matches_settings` passes with the regenerated table.

## 4. Dispatcher: recording the waits and `_overlap_reports`

- `CycleReport.waits: dict[str, overlap.Wait]` (default empty).
- `dispatch(...)` returns `(assignments, reasons, waits)`: when `decide` returns a reason that starts with the `OVERLAPS` prefix (compare with `workflow.OVERLAPS.format(short=ctx.overlaps[card.id].short_link)` when `card.id in ctx.overlaps`), store `ctx.overlaps[card.id]` in `waits`. `_dispatch` stores it in `cycle.report.waits`.
- `DispatcherState.overlap_reported: dict[str, str]` (card ID → short link of the card waited for), default empty; older files load without it (`from_dict` already ignores missing keys). Module docstring lists the field.
- New step `("overlap_reports", _overlap_reports)` in `STEPS` after `dispatch`, before `idle`. For each `card_id, wait` in `cycle.report.waits`: skip when `overlap_reported.get(card_id) == wait.short_link`; else build the text and call `project.trello.comment_once(card_id, text, f"overlap-{card_id}-{wait.short_link}")` outside the project lock, then `dispatcherstate.update(...)` to record it. A `KankanError` of one post is caught per card, logged as `overlap_comment_failed` (card, error) and the loop goes on; the state stays unwritten so the next cycle retries. Finally, drop from `overlap_reported` (one `update`) the cards not in `cycle.report.waits`, without any Trello call.
- Text: `messages.OVERLAP_WAIT` ("kankan: this card waits for {url}{title}, started earlier, because both change {files}. It will be taken once that card reaches Done or Blocked or leaves the workflow, or when the affected files of either plan no longer overlap."), `url` = `https://trello.com/c/<short>`, `title` = ` (<name>)` from `cycle.snapshot.cards[wait.card_id].name` or empty when that card is not in the snapshot; `files` = the first 10 shared entries in backticks joined by `, `, followed by ` ` + `messages.OVERLAP_WAIT_MORE.format(n=…)` (`and {n} more`) when more. No label, no `notify.mention`.

Tests (dispatcher, with the fake Trello and the real fixture repository; put them in `tests/test_dispatcher_crash.py` next to the existing overlap tests,; a helper commits a 7-byte `kankan/VERSION` onto `kankan-agents` with `hash-object`/`mktree`/`commit-tree`/`update-ref`):
- F§4 test 1: A started with `kankan/trello.py`, `kankan/VERSION`; B unstarted with the same: `report.reasons[B] == "overlaps <A>"` and exactly one comment on B naming A's URL and title and `` `kankan/trello.py` `` but not `kankan/VERSION`.
- Test 2: three more cycles, still one comment.
- Test 3: A moved to `Done`; B is assigned, no new overlap comment, `overlap_reported` no longer holds B.
- Test 4: C waits for A, A moved to `Blocked`, C then waits for D (claim order between A's and C's): two comments, the first naming A, the second D.
- Test 5: A lists `kankan/VERSION`, `docs/a.md`; B lists `kankan/VERSION`, `kankan/cli.py`: B is assigned.
- Test 6: same with `overlap_small_bytes=0` in `kankan.tune/config.properties`: B waits and its comment names `kankan/VERSION`.
- Test 7: both list `kankan/new_small.py`, absent from `kankan-agents`: B waits.
- Test 8: `overlap_ignore=docs/**`: sharing only `docs/user-manual.md` → no wait; sharing `**/*.md` → wait.
- Test 9: B with `HOLD` gets no overlap comment; HOLD removed, B gets it.
- More than 10 shared entries: the comment names 10 and `and N more`.
- A failing post (fake Trello raising on the comment once) is logged, `overlap_reported` stays without B, and the next cycle posts.
- `tests/test_dispatcher_cycle.py::test_cycle_runs_the_steps_in_order`: insert `"overlap_reports"` between `"dispatch"` and `"idle"`.

## 5. Knowledge and manuals

- `aiknowledge/workflow.md`: the overlap section states the exclusions (small files on the integration branch tip, `overlap_ignore`), the `Wait` with shared entries, and the `overlap_reports` step after dispatch with `overlap_reported` and the op-id per card waited for.
- `docs/user-manual.md`: besides the regenerated table, the paragraph on overlapping cards mentions the comment and the two settings (no reference to specifications or plans).

## 6. Specification updates

- Drop "(not implemented)" from both overlap-wait titles.
- Overlap T§2: the step runs after `dispatch` from `CycleReport.waits` (decision of §0), posts outside the lock with per-card error handling. Overlap T§3: the `small:<branch>` cache entry.
- [workflow F§8](../aispecs/workflow_spec_functional.md#8-implementation-order-and-overlapping-cards), [workflow F§6.4](../aispecs/workflow_spec_functional.md#64-affected-files), [workflow F§14.2](../aispecs/workflow_spec_functional.md#142-what-kankan-comments): the comment and the files left out, linking overlap-wait F.
- [workflow T§12.3](../aispecs/workflow_spec_technical.md#123-dispatch-rule): `Wait`, the exclusions before the rule, `_overlap_reports`; [agents T§6.2](../aispecs/workflowagents_spec_technical.md#62-the-dispatch-cycle) step 4: after the walk, the overlap comments; [operations F§2.5](../aispecs/workflowops_spec_functional.md#25-workflow-customization) and [operations T§2.5](../aispecs/workflowops_spec_technical.md#25-settings): the two keys.
- Extend M1, M2 and M8 in `aispecs/kanban_requirements.md` to cover the additional comment, marker lookup and member notification.

## 7. Verification

- `.venv/bin/mypy` exits 0.
- Run the test scope reported by `kankan task --json` after the implementation commit. For full scope, use: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.

## Affected files

- kankan/overlap.py
- kankan/workflow.py
- kankan/dispatcher.py
- kankan/dispatcherstate.py
- kankan/tune.py
- kankan/messages.py
- kankan/VERSION
- kankan.tune/config.properties
- tests/test_overlap.py
- tests/test_dispatcher_crash.py
- tests/test_dispatcher_cycle.py
- tests/test_tune_settings.py
- docs/user-manual.md
- aiknowledge/workflow.md
- aispecs/overlap-wait_spec_functional.md
- aispecs/overlap-wait_spec_technical.md
- aispecs/workflow_spec_functional.md
- aispecs/workflow_spec_technical.md
- aispecs/workflowagents_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/workflowops_spec_technical.md
- aispecs/kanban_requirements.md
- aiplans/overlap-wait_plan.md
