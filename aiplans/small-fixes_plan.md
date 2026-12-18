# Small fixes — implementation plan

Card [Ex3DgKuY "Small fixes"](https://trello.com/c/Ex3DgKuY/167-%F0%9F%91%B7-small-fixes). Three independent changes:

1. the `Workflow` item `skip strong-weak collaboration in implementation` is renamed `skip partner in implementation`;
2. the implementer label is named `impl: <type>`, for example `impl: claude-opus55-medium`, instead of the bare type;
3. a red `Review overflow` label is added to a card when its review cycle reaches the maximum of reports ([review-loops F§1](../aispecs/review-loops_spec_functional.md#1-review-routing)) and the card goes to `Integration` without further fixes.

The card ticks `skip functional specification` and `skip technical specification`, while the project's AGENTS.md asks to update the specification before planning. The card's workflow prevails for the analysis artifacts: the revisions of the existing specification files are the first step of the implementation (step 1), in the same commit as the code.

The phrase "strong-weak collaboration" stays as the name of the feature (strong-weak specification titles, skill descriptions, docstrings, `PARTNER_SKIPPED`'s wording "is off"); only the item's name and what derives from it change.

## Decisions

- **Old item on existing cards.** Cards normalized before the change (this one included) carry `skip strong-weak collaboration in implementation`. `checklists.option` reads, for an item that has a former name, the card's item under the new name first, then under the former name, then the workflow default. Normalization adds only the new name; a card carrying both follows the new one. No board rewrite.
- **Former settings key.** The workflow default's key becomes `workflow.skip-partner-in-implementation`. The former key `workflow.skip-strong-weak-collaboration-in-implementation` stays accepted as an alias of the new one in both properties files: its value is used when the file does not set the new key, and `Settings.problems()` (shown by `doctor` and `status`) reports it with a new message asking to rename it. Without the alias a user's file would report an unknown key and silently lose the value.
- **Frozen task options.** The options a task freezes (`agentcmds` around line 1245, `partners.py` around line 407) are keyed by item name; `agentcmds` around line 1086 reads `PARTNERS_SKIP_OPTION`. A task frozen before the upgrade holds the former name: the reader falls back to the former name when the new one is absent from the frozen options.
- **Implementer label: read both, write the new form.** kankan creates and adds only `impl: <type>` labels (harness colour as today). On read, a label is an implementer label when its name is `impl: <type>` or, for cards labelled before the change, the bare `<type>`; both bind the card to `<type>`, and a card with one of each naming the same type has one implementer type. Two different types still give `workflow agents conflict`. Removals (dispatcher when the type no longer serves the phase, limit reassignment in Implementation) remove both forms of the bound type. The prefix never leaks into `implementer_type` (record, `kankan task` JSON), which stays the bare type. Existing bare labels are neither renamed nor deleted.
- **`Review overflow`: on-demand label by exact name.** Like the agent type labels, kankan finds the board label named exactly `Review overflow` (adopting an existing one, whatever its colour), else creates it with colour `red`. It is not added to `config.LABEL_KEYS`/`config.json`, so `init`, `doctor` and `migrate` need no change.
- **`Review overflow` lifecycle.** Added in `agentcmds.changes` when `limit_reached`, inside the project lock and before `cards.transition`, so a repeated `changes` (same assignment) adds it again idempotently (`add_label` treats "already" as success) and a Trello failure fails the command before the card moves. kankan never removes it: `labels.clear_kankan_labels` leaves it when the card reaches `Done`, a new review cycle (card out of `Blocked`, back from `Integration` or `Done`) keeps it, and the user removes it when they have dealt with the last report. A clean review never adds it. `kankan destroy` keeps it like the other non-`Resume` labels.

## Steps

### 1. Specification and board requirements

Revise the implemented specification so it describes the three changes, linking nothing new:

- [strong-weak F§3](../aispecs/strong-weak_spec_functional.md#3-the-workflow-item) and its acceptance items (lines with the item name): the item is `skip partner in implementation`; a card with the former name keeps working; the former settings key is accepted and reported.
- [strong-weak T§4](../aispecs/strong-weak_spec_technical.md): the tuple entry, the key `workflow.skip-partner-in-implementation`, the former-name fallback in `checklists.option` and in the frozen options, the tune alias and its problem message.
- [workflow F§4.2](../aispecs/workflow_spec_functional.md#42-labels): the agent type label row becomes `impl: <type>` (e.g. `impl: claude-opus55-medium`), noting that a bare type label set by an earlier version is still honoured; a new row `Review overflow` (kankan, red): the review cycle reached its maximum and the card went to integration with the last report not applied; the paragraph below says it stays like the implementer label.
- [workflow F§6.5](../aispecs/workflow_spec_functional.md#65-implementation-and-the-implementer-label) (the implementer label paragraph) and F§15 acceptance items 6 and 8: the label is `impl: <type>`.
- [workflow T§4.2](../aispecs/workflow_spec_technical.md#42-labels): implementer labels recognized by `impl: <type>` or a bare type name; `Review overflow` recognized and created by exact name, red; closing leaves it.
- [workflow T§8.1](../aispecs/workflow_spec_technical.md#81-the-implementer-label): name form, the helper pair, both forms read and removed, `implementer_type` bare.
- [review-loops F§1](../aispecs/review-loops_spec_functional.md#1-review-routing) and acceptance test 2 (the fourth report adds `Review overflow`; test 3: a clean review after three reports adds none); [review-loops T§1](../aispecs/review-loops_spec_technical.md#1-review-transition): where and when the label is added.
- [operations F](../aispecs/workflowops_spec_functional.md) `kankan destroy` "What is removed and kept": the kept labels include `Review overflow` and the implementer labels.
- [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) T1: implementer labels named `impl: <type>`, and the `Review overflow` label (red); T3: labels also mark a review overflow. Same commit as the code (project rule).

### 2. Item rename

- `kankan/checklists.py`: rename the entry in `WORKFLOW_ITEMS`; add a mapping of former names (`FORMER_NAMES`: new name → former name); `option` falls back to the former name before the default.
- `kankan/messages.py`: `PARTNERS_SKIP_OPTION`, the item quoted in `PARTNER_SKIPPED` and `PARTNER_SKIPPED_REASON`; a new message for the renamed settings key (e.g. `TUNE_RENAMED_KEY`).
- `kankan/tune.py`: the alias of the former key (read as the new key when the new one is unset, in each file, before the committed/local precedence); not counted as unknown; reported by `problems()`. Check `_maintain` (the file-layout maintenance): it adds the new key's documentation; the former key's commented documentation line, when present, is left or replaced, whichever `_maintain` already does for obsolete documentation, without failing.
- `kankan/agentcmds.py` (around line 1086, the partners option of a frozen task): fall back to the former name.
- `kankan.tune/config.properties`: the comment and commented default line use the new item and key.
- Tests: `tests/test_checklists.py` (the tuple; former-name fallback: card with only the former item ticked → option on; card with both → the new item wins; card with neither → default), `tests/test_partners.py` lines 185 and 200 (message wording), `tests/test_normalize.py` (the new item is added), `tests/test_tune_settings.py` (former key accepted as the new one and reported; new key wins when both are set), `tests/test_task_json.py` (lines 277 and 297: the item and the settings key; a task frozen with the former item name still reads it), a frozen-options test where one exists for the partners option.

### 3. `impl: <type>` implementer label

- `kankan/labels.py`: `IMPL_LABEL_PREFIX = "impl: "`; `implementer_label_name(type) -> str`; `implementer_label_type(name) -> str | None` (the text after the prefix, stripped, or the bare name; the caller still validates it with `parse_type`). Update the `kankan_label_ids` docstring.
- `kankan/activation.py` `implementer_label`: look up and create the label named `implementer_label_name(holder_type)`; colour from the harness of the bare type. Also covers `migrate.py:287` and `qa_answer.py:581`, which call it.
- `kankan/dispatcher.py`: the `label_type` closure in `context` maps the label name through `implementer_label_type` before the harness check and `parse_type`; `_implementer_labels` removes the card's labels whose parsed type equals the bound type (both forms), not labels whose name equals the type name.
- `kankan/limit_reassign.py` `_type_label`: through `implementer_label_type`.
- `kankan/agentcmds.py` `_implementer_type`: through `implementer_label_type`, returning the bare type; deduplicate so a card with both forms of one type returns that type.
- Fakes that supply `label_type` (`workflow.Context` default and test contexts) keep working with bare names and gain the prefixed form.
- Tests: `tests/test_launcher_activation.py` (the label created and added is `impl: <type>`, colour by harness; an existing `impl: <type>` label is adopted), `tests/test_dispatcher_cycle.py` (a card with `impl: <type>` is bound; a legacy bare label is still bound; one of each, same type, is not a conflict; removal when the type no longer serves removes both forms), `tests/test_choose_type.py`, `tests/test_task_json.py` (`implementer_type` without prefix), `tests/test_migrate.py`, `tests/test_launcher_resume.py`, `tests/test_transitions.py` and the limit-reassignment tests that name type labels; update their label names.

### 4. `Review overflow` label

- `kankan/labels.py`: `REVIEW_OVERFLOW = "Review overflow"` and a helper that finds a board label by exact name in a live snapshot or creates it with a colour (factor out of `activation.implementer_label`, which then uses it too), plus `add_review_overflow(project, card_id)` (find or create red, add when absent, log `label_set`).
- `kankan/agentcmds.py` `changes`: when `limit_reached`, call it inside the lock before `cards.transition`.
- `labels.clear_kankan_labels` unchanged (the label stays); confirm `destroy` keeps it (it deletes only `Resume` labels).
- Tests: the fake-board `changes` test of the review-loops boundary (`tests/test_agentcmds.py`, or `tests/test_transitions.py` where it lives): the fourth report adds `Review overflow` (created red when absent, adopted when present, once on a repeated `changes`); the first three reports and a clean review add none; the label stays when the card reaches `Done`.

### 5. User manual and knowledge

- `docs/user-manual.md`: line 172 and the settings table at line 353 (item and key, mention of the former key); line 196 (the label reads `impl: <type>`; the `Review overflow` label after the fourth report, which you remove once you have handled the report).
- `aiknowledge/workflow.md` (or `trello.md`) only if it names the label forms.
- `kankan/VERSION`: 0.2.72 → 0.2.73.

### 6. Tests and type check

Focused tests of the files above, then `.venv/bin/mypy` (exit 0). The card ticks `skip full test suite and kankan verify`.

## Affected files

- aispecs/strong-weak_spec_functional.md
- aispecs/strong-weak_spec_technical.md
- aispecs/workflow_spec_functional.md
- aispecs/workflow_spec_technical.md
- aispecs/review-loops_spec_functional.md
- aispecs/review-loops_spec_technical.md
- aispecs/workflowops_spec_functional.md
- aispecs/kanban_requirements.md
- kankan/checklists.py
- kankan/messages.py
- kankan/tune.py
- kankan/agentcmds.py
- kankan/labels.py
- kankan/activation.py
- kankan/dispatcher.py
- kankan/limit_reassign.py
- kankan/workflow.py
- kankan/VERSION
- kankan.tune/config.properties
- docs/user-manual.md
- aiknowledge/workflow.md
- tests/test_checklists.py
- tests/test_partners.py
- tests/test_normalize.py
- tests/test_tune_settings.py
- tests/test_launcher_activation.py
- tests/test_dispatcher_cycle.py
- tests/test_choose_type.py
- tests/test_task_json.py
- tests/test_migrate.py
- tests/test_launcher_resume.py
- tests/test_transitions.py
- tests/test_limit_reassign.py
- tests/test_agentcmds.py
