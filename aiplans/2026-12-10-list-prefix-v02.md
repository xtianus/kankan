# `list_prefix` for kankan's lists (v0.2) implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** kankan names the lists it creates `<list_prefix> <name>` (default `kk: Analysis`, `kk: kankan`, …), so users can tell kankan's lists from their own. `kankan init` asks for the prefix every time it runs. When the user gives a different prefix, `init` renames kankan's lists that carry the old one.

**Architecture:** A committed setting `list_prefix` in `kankan.tune/config.properties`, default `kk:`. kankan joins the prefix and the list name with one space. `kankan/listnames.py` builds titles and computes renames. `init` asks for the prefix after the Normalization question, renames the lists that match the old prefix, creates missing lists with the new one, then saves the answer. The old prefix is simply the setting's value before the answer: no registry of old names is kept. Nothing else renames lists: `doctor` only creates missing lists with the current prefix, and a name the user gives a list stays.

**Tech Stack:** Python ≥ 3.10, standard library only; pytest with the fake Trello in `tests/fakes/fake_trello.py`.

**Spec:** none. The user asked to skip the specification for this change, overriding the AGENTS.md "spec before plan" rule. Background: v0.1 on branch `main` (`kankan/listnames.py`) and `aiplans/2026-12-03-list-prefix.md`. Known spec drift, left as the user asked: ops T§2.5 (`workflowops_spec_technical.md:102`) still says `list_prefix` is dropped by `migrate`. Workflow F§4 and ops F§2, F§10 show bare list names and `init`'s questions without this one.

## Decisions

- **The question.** `Prefix of kankan's lists (- for none) [kk:]: `. The default shown is the value in force. Enter keeps it. `-` means no prefix: `_Asker.text` maps an empty answer to the default, so an empty answer cannot mean "none". The answer is stripped. Without a terminal, nothing is asked and nothing changes.
- **Exactly one space, always.** The user may type the prefix with or without trailing spaces (`ai:`, `ai: `, `ai:   `). Every form gives `ai: Review`. kankan strips the answer (and any value in `config.properties`, which may be hand-written with spaces) and always joins with exactly one space: `prefix + " " + name`. The value is stored stripped (`list_prefix = ai:`), because editors strip trailing whitespace from `.properties` lines anyway. An empty value means no prefix. The same stripped form is compared to decide whether the prefix changed, so `kk: ` against a saved `kk:` is no change and renames nothing.
- **Which lists match.** Only kankan's lists, by the IDs in `config.json` `lists`; the user's own lists are never renamed. With an old prefix `P`, a list matches when its name starts with `P + " "`. The rest of the name is kept, so `kk: Revisione` becomes `ai: Revisione`. With an empty old prefix, every kankan list matches and gets the new prefix in front. A list the user stripped or renamed differently does not match, and stays as it is.
- **Order.** Rename, then write the setting. If a rename fails part-way, the setting still holds the old prefix, so the next `init` renames the remaining matches. The lists already renamed no longer match and are skipped. No journal is needed. Pathological pairs where the new prefix starts with the old one plus a space (`kk:` → `kk: x`) can double-prefix on a retry: an accepted limitation.
- **Adoption.** A list without a saved ID (new binding, after `destroy`, or recreated by `doctor`) is adopted by the new title first, then the old title, then the bare name. In the same run it is then renamed if it matches the old prefix.
- **Hand edits of the setting rename nothing.** Only `init`'s question renames. A hand-edited value is just the default `init` offers next time.
- **v1 carry-over.** `migrate.carry_properties` already copies any v1 `config.json` key that is in `tune.SETTINGS`, so v1's `list_prefix` (`kk: `) carries over and is normalised to `kk:`. A v1 prefix without a separator (`kk-`) becomes `kk- Done`: an accepted limitation.

## Global Constraints

- Default `kk:`. Created titles: `kk: Normalization`, `kk: Analysis`, `kk: Blocked`, `kk: kankan`, `kk: Implementation`, `kk: Review`, `kk: Integration`, `kk: Done`.
- `LIST_NAMES` stays bare. It is the logical name used in messages and comments ("moved to Analysis").
- Lists are identified by ID. Names matter only for adoption and for the prefix match.
- Runtime code uses the standard library only. `.venv/bin/mypy` must exit 0. Python code uses 4-space indentation.
- Revise `aispecs/kanban_requirements.md` L7 (line 54): `init` now renames lists too (a prefix change). Increment `kankan/VERSION`.
- Commit once, at the end (global rule), on branch `26-workflow_v0.2`, then push. Do not stage the unrelated `docs/developer-manual.md` change.

## Review Focus

1. **The user renamed one list and then changes the prefix** (`kk: Review` → `Revisione`, then `kk:` → `ai:`): `Revisione` stays, and the others become `ai: …`. Covered in Task 2.
2. **The user's own list starts with `kk: `** (`kk: Ideas`, not in `config.json`): a prefix change leaves it alone. Covered in Task 2.
3. **A rename fails part-way:** `init` reports the Trello error, `config.properties` still says the old prefix, and the next `init` with the same answer finishes the job without double prefixes. Covered in Task 2.
4. **`-` then a prefix again** (`kk:` → none → `kk:`): the lists go `kk: Review` → `Review` → `kk: Review`. Covered in Task 2.
5. **`destroy` then `init`:** the kept `kk: …` lists are adopted by name, and `destroy` does not report them as renamed. Covered in Task 3.

---

### Task 1: The setting and titles used for creating and adopting lists

**Files:**
- Modify: `kankan/tune.py:77-110` (the setting, and a `list_prefix` kind in `_parse`, line 120), `kankan/messages.py:~108` (`TUNE_DESCRIPTIONS["list_prefix"]`)
- Create: `kankan/listnames.py`
- Modify: `kankan/init.py:205` (`stranded`), `kankan/init.py:295-333` (`ensure_lists`), `kankan/doctor.py:555`
- Modify: `tests/helpers.py:58` (the fixture board gets `listnames.title(key, "kk:")` names)
- Test: `tests/test_listnames.py`, `tests/test_init.py`, `tests/test_doctor.py`, the tune parsing tests (`rg -l session_prefix tests`)

**Interfaces:**
- Produces, in `tune.py`: `_setting("Board", "list_prefix", "text; empty: no prefix", "kk:", kind="list_prefix")`. `_parse` returns `raw.strip()` for this kind, and `Settings.get("list_prefix") -> str`.
- Produces, in `kankan/listnames.py`:
  - `def title(key: str, prefix: str) -> str`: returns `f"{prefix} {LIST_NAMES[key]}"`, or `LIST_NAMES[key]` when `prefix == ""`.
  - `def adoption_names(key: str, prefix: str, old_prefix: str) -> tuple[str, ...]`: returns `(title(key, prefix), title(key, old_prefix), LIST_NAMES[key])` without duplicates, in that order.
  - `def current(repo: Path) -> str`: returns `tune.Settings.load(repo).get("list_prefix")`.
- Produces, in `init.py`: `ensure_lists(cfg, client, snap, ask, *, list_prefix: str, old_list_prefix: str, exclude_adopt=...)`. Both are keyword-only and required, so a missed caller fails mypy. `doctor`, `stranded` and `migrate` pass the current prefix as both.

- [x] **Step 1: Write the failing tests**

`tests/test_listnames.py`:
```python
def test_title():
    assert listnames.title("impl", "kk:") == "kk: Implementation"
    assert listnames.title("impl", "") == "Implementation"

def test_adoption_names():
    assert listnames.adoption_names("kankan", "ai:", "kk:") == ("ai: kankan", "kk: kankan", "kankan")
    assert listnames.adoption_names("kankan", "", "") == ("kankan",)
```
Tune parsing: `list_prefix = kk: ` gives `"kk:"`, an empty value gives `""`, and with no file the default is `"kk:"`. A new properties file lists the key commented out with its description.

In `tests/test_init.py` (non-interactive or default answers):
- Change `ORDER` and the names in `test_init_creates_eight_lists_in_order_and_tune_folder`, `test_init_toggles_normalization` and `test_list_placement_follows_the_default_order` to the `kk: ` titles. A pre-existing bare `Done` is adopted and keeps the name `Done`, because it does not match `kk:`. The user's `Ideas` stays.
- `test_init_adopts_lists_by_name_and_keeps_their_cards`: the adopted bare `Review` keeps its name, and its card stays.
- `test_init_adopts_prefixed_list_before_bare`: with a bare `Review` (pos 1024) and `kk: Review` (pos 2048), the `kk: Review` ID is adopted, the question names `"kk: Review"`, and both names are unchanged.
- `test_init_takeover_lists_stranded`: the other clone's lists are `kk: Blocked` and so on, and the held card is still reported.

In `tests/test_doctor.py`:
- At line 142, the recreated list is named `kk: Review`.
- `test_doctor_leaves_list_names_alone`: two fixture lists renamed (to bare `Review` and to `Revisione`) stay as they are under `fix=False` and `fix=True`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest -q tests/test_listnames.py tests/test_init.py tests/test_doctor.py`
Expected: the listnames tests fail on import, and the others fail on names.

- [x] **Step 3: Implement**

- Add the setting, its parse kind, the description and `kankan/listnames.py`.
- In `ensure_lists`, match open, untaken lists whose name is in `adoption_names(...)`. Sort by preference index, then by `pos`. Ask `INIT_ADOPT_LIST` with the list's actual name. Create new lists with `title(key, prefix)`. `ensure_lists` itself never renames.
- In `stranded`, use `cfg.lists.get(key)`, then `by_name` over `adoption_names(key, p, p)` with `p = listnames.current(paths.repo)`.
- In `doctor`, pass `list_prefix=old_list_prefix=listnames.current(project.paths.repo)`. For now `init` does the same; Task 2 replaces that.

- [x] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest -q tests/test_listnames.py tests/test_init.py tests/test_doctor.py`
Expected: PASS.

### Task 2: `init` asks for the prefix and renames on a change

**Files:**
- Modify: `kankan/listnames.py` (add `renames`), `kankan/init.py:558-566` (the main flow), `kankan/messages.py:~856` (the question)
- Test: `tests/test_listnames.py`, `tests/test_init.py`

**Interfaces:**
- Consumes: Task 1's `title`, `current` and `ensure_lists(list_prefix=, old_list_prefix=)`.
- Produces:
  - `def renames(cfg: Config, snap: Snapshot, old: str, new: str) -> list[tuple[str, str]]`: returns `(list_id, new_name)` for each open list in `cfg.lists`, in `LIST_KEYS` order. With `old != ""`, a name `old + " " + rest` gives `join(new, rest)`. With `old == ""`, a name `n` gives `join(new, n)`, unless `n` already starts with `new + " "`. `join(p, s)` is `f"{p} {s}"`, or `s` when `p` is empty. It returns `[]` when `old == new`.
  - `def ask_list_prefix(paths: Paths, ask: _Asker) -> tuple[str, str]` in `init.py`: returns `(old, new)`. `old` is `listnames.current(paths.repo)`. The question is `INIT_ASK_LIST_PREFIX = "Prefix of kankan's lists (- for none) [{current}]: "`, with `current` shown as `-` when it is empty. An answer of `-` gives `""`. Without a terminal it returns `(old, old)`.
  - The flow, after the Normalization question: `tune.ensure_structure(paths.repo)` (moved up) → `old, new = ask_list_prefix(...)` → `ensure_lists(..., list_prefix=new, old_list_prefix=old)` → when `new != old`, for each `(id, name)` in `renames(cfg, fresh_snapshot, old, new)`, `client.rename_list(id, name)`, then `tune.write_value(_committed(paths), "list_prefix", new)`.

- [x] **Step 1: Write the failing tests**

`tests/test_listnames.py`, `test_renames` using a minimal `Config`/`Snapshot` from the fake:
- `kk:` → `ai:` maps `kk: Review` to `ai: Review` and `kk: Revisione` to `ai: Revisione`. It leaves `Review` and a list outside `cfg.lists` named `kk: Ideas` alone.
- `kk:` → `""` maps `kk: Review` to `Review`.
- `""` → `kk:` maps `Review` to `kk: Review` and leaves `kk: Done` alone.
- Equal prefixes give `[]`.

`tests/test_init.py` (scripted answers, as in `run(git_repo, board, {"Normalization list": "y", "Prefix of kankan's lists": "ai:"})`):
- `test_init_asks_list_prefix_with_default`: the first `init` asks `Prefix of kankan's lists (- for none) [kk:]: `, Enter creates `kk: …`, and `config.properties` gets no `list_prefix` line.
- `test_init_prefix_change_renames_matching_lists`: after a first `init`, rename `kk: Review` to `Revisione`, add a user list `kk: Ideas` and a card in `kk: Analysis`, then run `init` with `ai:`. The kankan lists become `ai: …` with the same IDs, positions and cards. `Revisione` and `kk: Ideas` are unchanged, `config.properties` says `list_prefix = ai:`, and the next `init` offers `[ai:]`.
- `test_init_prefix_answer_spacing_is_normalised`: answering `ai:` and answering `ai:   ` give the same result: `ai: Review` (exactly one space) and `list_prefix = ai:`. A further `init` answering `ai: ` renames nothing (no Trello `PUT`) and leaves the file unchanged.
- `test_init_prefix_none_and_back`: `-` gives bare names and `[-]` is offered next time. Then `kk:` gives `kk: …` again.
- `test_init_prefix_change_resumes_after_a_failed_rename`: `fake.inject("PUT", r"/1/lists/[^/]+/name", "500")`, then `init` with `ai:` raises the Trello error. `config.properties` still has no `ai:`, and at least one list still starts with `kk: `. `init` with `ai:` again then leaves every kankan list as `ai: …` exactly once.
- `test_init_prefix_change_adopts_old_titles_after_destroy`: on an unbound board with lists `kk: Analysis` … and `config.properties` saying `kk:`, `init` with `ai:` adopts them by the old title and renames them to `ai: …`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest -q tests/test_listnames.py tests/test_init.py`
Expected: FAIL. There is no question and no renames yet.

- [x] **Step 3: Implement** `renames`, `ask_list_prefix`, the message and the flow described in Interfaces.

- [x] **Step 4: Run the tests to verify they pass**

Run: `.venv/bin/python -m pytest -q tests/test_listnames.py tests/test_init.py`
Expected: PASS.

### Task 3: `migrate`, `destroy`, documentation, version

**Files:**
- Modify: `kankan/migrate.py:197-201` (`lists()` renames the reused lists to `listnames.title(key, prefix)`, and passes `list_prefix=old_list_prefix=prefix` to `ensure_lists`), `kankan/destroy.py:79` (`_binding_v2` default names are `listnames.title(key, listnames.current(repo))`)
- Modify: `aispecs/kanban_requirements.md:54` (L7: "`init` renames kankan's lists when the user changes the list prefix"), `docs/user-manual.md` (the `init` questions, the settings table, and the list names `kk: <name>`: a change through `init` renames the matching lists, while hand-renamed lists and the user's own lists are left alone), `kankan/VERSION` (+1)
- Test: `tests/test_migrate.py`, `tests/test_destroy_board.py`, `tests/test_destroy.py`

**Interfaces:**
- Consumes: `listnames.title` and `listnames.current`, from Task 1.

`migrate.lists()` runs before `carry_properties()` (called from `cleanup()`, line 367). It therefore takes the prefix from `str(self.old["list_prefix"]).strip()` when the v1 config set one, and from `listnames.current(self.paths.repo)` otherwise.

- [x] **Step 1: Write the failing tests**

- `tests/test_migrate.py`, main migration test: the reused `kk: Blocked`, `kk: Done` and `kk: kankan` lists (from `tests/fixtures/v1_board.json`) keep those names, and the new phase lists are `kk: Analysis` and so on. A v1 config with `"list_prefix": "ai: "` gives `ai: …` lists and `list_prefix = ai:` in `config.properties`. A second run renames nothing.
- `tests/test_destroy_board.py` (`test_board_plan_renamed_list` and the bare-name fixtures): a kept `kk: Review` is not reported as renamed. A list named `Revisione` is reported with its current name and default `kk: Review`.
- `tests/test_destroy.py:444` (the v1 path, `applied_list_prefix`) is unchanged and still passes.

- [x] **Step 2: Run the tests to verify they fail**

Run: `.venv/bin/python -m pytest -q tests/test_migrate.py tests/test_destroy_board.py tests/test_destroy.py`
Expected: FAIL on the list names.

- [x] **Step 3: Implement** the `migrate` and `destroy` changes, then the requirements, documentation and version edits.

- [x] **Step 4: Full verification**

Run: `.venv/bin/mypy` and expect exit 0.
Run: `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal` and expect all tests to pass. Fix the remaining tests that assert bare names on boards kankan creates (`rg -l '"Analysis"|"Implementation"|"Done"' tests`), and the tests that script `init`'s questions in order (the new question follows the Normalization one). Change only board names, never logical names in message text.

- [x] **Step 5: Commit and push**

```bash
git add kankan/ tests/ aispecs/kanban_requirements.md docs/user-manual.md aiplans/2026-12-10-list-prefix-v02.md
git commit -m "v0.2: init asks for the list prefix and renames kankan's lists on a change"
git push
```

## Execution notes

Decisions taken while carrying out the plan:

- The keyword arguments of `ensure_lists` are `list_prefix` and `old_list_prefix`: `prefix` would shadow the `kankan.prefix` module that the function uses.
- `list_prefix` lives in a new settings section `Board`, placed after `Documents`.
- A single commit at the end, instead of one per task (the user's global rule).
- `destroy` does not report a kept list as renamed when it has its bare name (a board set up before the prefix): the next `init` adopts it as it is (`test_bare_list_names_are_not_reported_renamed`).
- The live run's `blocking_cards` (`tests/live/e2e_support.py`) finds workflow lists by their bare or `kk: ` names.
- Known effect on boards set up before the prefix: their lists stay bare, and answering `kk:` renames nothing, because the old prefix is already `kk:` (the default) and no list matches it. To prefix them, answer `-` once and then `kk:`, or rename them by hand.
- The v0.2 specification was updated afterwards (workflow F§4.1 and T§4.1, ops F§2.1, §2.5, §3, §7, §10 test 25, ops T§2.1, §2.3, §2.5, §3, §4, §7), so the "known spec drift" above is resolved.
