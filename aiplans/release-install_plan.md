# Installing and updating kankan from its releases — implementation plan

Implements the [functional specification](../aispecs/release-install_spec_functional.md) (F) and the [technical specification](../aispecs/release-install_spec_technical.md) (T). Written against `kankan-agents` at `dd6cc43`, where `kankan/VERSION` is `0.3.12`. The card branch contains that commit, and the plan was checked against the merged code before implementing: the code it builds on (`stop.json` and its `at`, `codecheck.running_identities`, `build.BOOTSTRAP`, `cli.EXEMPT_COMMANDS`, `doctor.check_kankan_path`) is as the specification describes it.

Each step writes its tests first, sees them fail, then writes the code. Commit once, at the end, unless coordination needs more.

## Steps

1. **Releases.** `kankan/releases.py`: addresses, versions, `latest()`, `updatable()` (T§2, T§6.1) and the cached notice (T§7). A small HTTP server for the tests and the isolation helper (T§10) go in `tests/release_helpers.py`, since steps 2 to 4 use them too. `tests/conftest.py` sets `KANKAN_RELEASES` to a closed local address for every test, because the tests that start `kankan up` in a `tmux` terminal would otherwise look for a release on GitHub. Tests: `tests/test_releases.py`.
2. **The installation script.** `deploy/bin/install.sh` (T§3). Write the restore of the previous version first and test it with the stand-in `pipx` that damages the environment, before the messages. Tests: `tests/test_install_script.py`. Check the script with `bash -n`, and with `shellcheck` when it is installed.
3. **`kankan update`.** `kankan/update.py` (T§6), the parser, `EXEMPT_COMMANDS` and handler in `kankan/cli.py`, the notice call in `cli.main` (T§7), the texts in `kankan/messages.py`. The commands that stop, install and start are passed to the function as parameters, so that the order and the failures are tested without real projects. Then the `SIGINT` test and the `tmux` test with real processes. Tests: `tests/test_update.py`, and the notice in `tests/test_releases.py`.
4. **Releasing.** `deploy/ghrelease.py` and `deploy/bin/kkghrelease` (T§4), then `.github/workflows/release.yml` (T§5). Look up the current version of `actions/checkout` and pin its commit. Then `deploy/check-install.sh`. Run steps 1 and 2 of the workflow by hand in the worktree, and the built `install.sh` against a local server with the isolation helper of T§10. The container of step 3 needs Docker: when the machine has none, say in the final note that this step runs for the first time on GitHub. Never push a tag. Tests: `tests/test_kkghrelease.py`, `tests/test_packaging.py`.
5. **`doctor`.** The two manual steps of `check_kankan_path` (T§8). Tests: `tests/test_doctor.py`.
6. **Acceptance index.** `tests/test_acceptance_index.py`: `release-install`, tests 1 to 17 of F§7. For tests 1, 14 and 16, index the local tests of the same rules; the parts that need GitHub are in the manual checklist of step 7.
7. **Documents.** The changes of T§9. The user manual's update section keeps the manual sequence for users of a version without `kankan update`. Drop "(not implemented)" from the titles of both specifications.
8. **Version and checks.** Increment `kankan/VERSION` in the commit of the code. Search the repository for `git clone https://github.com/xtianus/kankan` and `pipx install`: only the developer manual, the specifications and the tests may still describe an installation from a clone. Run `.venv/bin/mypy`, then the full suite as [developer manual §1](../docs/developer-manual.md#1-setup-and-tests) says.

After the card is integrated, the maintainer merges into `main`, turns on immutable releases on GitHub, runs `deploy/bin/kkghrelease` and goes through the manual checklist. Until this first release exists, the installation command of the README does not work: the final note of the implementation says so.

## Risks

- **The machine that runs the tests also runs kankan's agents.** Every test and trial of `install.sh` and `kankan update` uses the isolation helper of T§10. Without it, `kankan skill install` would point the skills of the running agents to a temporary folder. Write the helper in step 1, before the script exists.
- **The workflow can only run on GitHub after the merge into `main`.** Its logic is therefore in `ghrelease.py`, which is tested locally, and the YAML file only calls it.

## Affected files

- `.github/workflows/release.yml`
- `AGENTS.md`
- `README.md`
- `aiknowledge/architecture.md`
- `aiknowledge/project.md`
- `aiknowledge/testing.md`
- `aispecs/release-install_spec_functional.md`
- `aispecs/release-install_spec_technical.md`
- `aispecs/workflowops_spec_functional.md`
- `aispecs/workflowops_spec_technical.md`
- `deploy/bin/install.sh`
- `deploy/bin/kkghrelease`
- `deploy/check-install.sh`
- `deploy/ghrelease.py`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/cli.py`
- `kankan/config_io.py`
- `kankan/doctor.py`
- `kankan/messages.py`
- `kankan/releases.py`
- `kankan/tmux.py`
- `kankan/update.py`
- `tests/conftest.py`
- `tests/release_helpers.py`
- `tests/test_acceptance_index.py`
- `tests/test_admin.py`
- `tests/test_doctor.py`
- `tests/test_install_script.py`
- `tests/test_kkghrelease.py`
- `tests/test_packaging.py`
- `tests/test_releases.py`
- `tests/test_tmux.py`
- `tests/test_update.py`
