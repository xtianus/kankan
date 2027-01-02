# `kankan localrelease` and `publicrelease` — implementation plan

Follow the [functional specification](../aispecs/public-release_spec_functional.md) and the [technical specification](../aispecs/public-release_spec_technical.md). Before running anything, create the worktree's own `.venv` ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step, write the tests first and see them fail. Never run `deploy/bin/publicrelease` against the real repository: its tests use a temporary one.

1. **`kankan localrelease`** (T§1, T§2). Rename the command, move the answer of the former name to `removed_form`, and change every text that names it. `RELEASE_FOLDER_FAILED` splits the name over two lines, so a search for `kankan release` misses it. Change the comment in `kankan.tune/config.properties` and the configuration reference of the user manual in the same commit. Tests: F§6 tests 1 and 2, with a new assertion on the text of the fix card in `tests/test_release_card.py`. Files: `kankan/cli.py`, `kankan/messages.py`, `kankan/release.py`, `kankan/releasefind.py`, `kankan/suitewarden.py`, `kankan/destroy.py`, `kankan/doctor.py`, `kankan/init.py`, `kankan.tune/config.properties`, `docs/user-manual.md`; `tests/suite_helpers.py`, `tests/test_cli_entry.py`, `tests/test_admin.py`, `tests/test_board_version.py`, `tests/test_release.py`, `tests/test_release_card.py`, `tests/test_release_find.py`, `tests/test_release_suite.py`, `tests/test_init.py`, `tests/test_doctor.py`, `tests/test_destroy_local.py`, `tests/test_destroy_run.py`.
2. **`publicrelease`, the name** (T§1). `git mv` of the script and of its tests, the program's name in its messages, the packaging test, and the tests whose names contain the old one, with their entries in `ACCEPTANCE`. The existing tests pass before the next step. Tests: F§6 test 3. Files: `deploy/bin/kkghrelease`, `deploy/bin/publicrelease`, `deploy/ghrelease.py`; `tests/test_kkghrelease.py`, `tests/test_publicrelease.py`, `tests/test_packaging.py`, `tests/test_acceptance_index.py`.
3. **The version** (T§3–§5), in one commit: a question that accepts a higher number without the version commit and the steps after the push would publish a wrong tag. Work in this order: `Release` in two steps with the list of answers of `Run` (F§6 tests 4, 8 and 14 and the refusals of test 7), the version commit (tests 5, 7 and 9), the steps after the push and what remains (tests 5, 6 and 10–13). Files: `deploy/ghrelease.py`; `tests/test_publicrelease.py`.
4. **Documents** (T§6): the files of `aispecs/`, `aiknowledge/`, `docs/` and `AGENTS.md` in the list below. Change the headings and the links to them together. Remove "(not implemented)" from the titles of the two specifications and correct their links to renamed headings.
5. **Index, version and final checks.** Add `public-release` to `SECTIONS` (section 6) and its fourteen tests to `ACCEPTANCE` in `tests/test_acceptance_index.py`. Raise `kankan/VERSION` above that of the integration branch. Check that `git grep -n -e "kankan release" -e kkghrelease` finds only the former names described as such, this card's files, plans already carried out and sentences such as “kankan releases its former agent”. Run `.venv/bin/mypy` and the tests that the task's `workflow` asks for: the focused ones are the test files listed below.

## Affected files

- `AGENTS.md`
- `aiknowledge/architecture.md`
- `aiknowledge/project.md`
- `aiknowledge/workflow.md`
- `aiplans/public-release_plan.md`
- `aispecs/branch-check_spec_functional.md`
- `aispecs/kanban_requirements.md`
- `aispecs/public-release_spec_functional.md`
- `aispecs/public-release_spec_technical.md`
- `aispecs/release-install_spec_functional.md`
- `aispecs/release-install_spec_technical.md`
- `aispecs/release_spec_functional.md`
- `aispecs/release_spec_technical.md`
- `aispecs/skip-focused-tests_spec_functional.md`
- `aispecs/skip-focused-tests_spec_technical.md`
- `aispecs/suitewarden_spec_functional.md`
- `aispecs/turbo-mode_spec_functional.md`
- `aispecs/turbo-mode_spec_technical.md`
- `aispecs/usage-reserve_spec_functional.md`
- `aispecs/usage-reserve_spec_technical.md`
- `aispecs/workflow_spec_functional.md`
- `aispecs/workflow_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `deploy/bin/kkghrelease`
- `deploy/bin/publicrelease`
- `deploy/ghrelease.py`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/cli.py`
- `kankan/destroy.py`
- `kankan/doctor.py`
- `kankan/init.py`
- `kankan/messages.py`
- `kankan/release.py`
- `kankan/releasefind.py`
- `kankan/suitewarden.py`
- `tests/suite_helpers.py`
- `tests/test_acceptance_index.py`
- `tests/test_admin.py`
- `tests/test_board_version.py`
- `tests/test_cli_entry.py`
- `tests/test_destroy_local.py`
- `tests/test_destroy_run.py`
- `tests/test_doctor.py`
- `tests/test_init.py`
- `tests/test_kkghrelease.py`
- `tests/test_packaging.py`
- `tests/test_publicrelease.py`
- `tests/test_release.py`
- `tests/test_release_card.py`
- `tests/test_release_find.py`
- `tests/test_release_suite.py`
