# Faster slow tests: technical specification

Companion of [slow-tests functional](slow-tests_spec_functional.md) (F§). Only files under `tests/` and documentation change: no kankan module, no `kankan/VERSION`, no [board requirement](kanban_requirements.md). It extends [workflow T§21](workflow_spec_technical.md#21-test-strategy) and replaces the last sentence on `tests/test_install_script.py` in [release-install T§10](release-install_spec_technical.md#10-tests).

## 1. The pace of the processes a test starts

**Implements F§3, F§4 (card tests).** `tests/conftest.py` removes the pause of `kankan init` (`init.SETTLE_SECONDS`) and the request limit (`trello._BUCKET`, 90 requests in 10 seconds) with `monkeypatch`, which acts only in the pytest process. The commands, dispatcher and launchers of a journey are other processes and keep both. In addition, `wait_poll_seconds` accepts no less than 5.

- **`tests/process_speed.py`**, `apply(set_=setattr)`: sets `init.SETTLE_SECONDS` to 0 and `trello._BUCKET` to a bucket without a practical limit, and replaces `tune.SETTINGS` and `tune.BY_KEY` with copies in which `wait_poll_seconds` has a minimum of 1. Both names are needed: values are parsed by walking `SETTINGS`, while `BY_KEY` serves the writer. `Setting` is frozen, so the changed one is made with `dataclasses.replace`.
- **`tests/process_hooks/sitecustomize.py`**: Python imports it at the start of every process that has the folder on `PYTHONPATH`. It calls `apply()` only in a kankan process, recognised by how the interpreter was started, the first two arguments of `sys.orig_argv`: `-c` with code that starts as `build.BOOTSTRAP` does, up to the import of `kankan.cli` (the text is written out in the hook, which must import nothing to decide), or `-m kankan` (the command of `agent_path`). Later arguments do not count, so a process that merely receives the word `kankan` stays as it is. Other Python processes, such as the fake agent and the version commands, import nothing more. The folder holds only this file, so nothing else becomes importable. With `KANKAN_TEST_HOOK_LOG` set (`initialize` sets it), it appends the arguments of every kankan process to that file, and the card journey checks that the dispatcher and a launcher are among them.
- **`tests/journeys.py`**, `initialize`: calls `apply(monkeypatch.setattr)`, so that the test process judges the settings as its children do; puts the hook folder before the checkout in `PYTHONPATH`; writes `wait_poll_seconds` 1 instead of 5. The dispatcher and the launchers inherit the variable through the private tmux server.
- `poll_seconds` and `settings_poll_seconds` stay 5 and `KANKAN_SCREEN_POLL` stays 0.2: lower values brought nothing in the trial.

An error in `sitecustomize` is printed and ignored by Python, and a refused setting falls back to its default of 20 seconds, so a broken hook would only make the journeys slow. `tests/test_process_speed.py` therefore checks the values, the minimum in both `SETTINGS` and `BY_KEY`, in processes of its own:

- Python itself loads the hook: a process started with `build.BOOTSTRAP`, in which printing the values replaces `sys.exit(main())`, since nothing after that call would run.
- The rule: a child process sets `sys.orig_argv`, runs the hook file with `runpy` and prints the values. They are changed for `build.command(...)` and `-m kankan`, and unchanged for a script with the argument `kankan`, for other code with that import as an argument, for code that only names `kankan.cli` or holds its import or the whole bootstrap in a string or a comment, and for an interpreter without arguments.

**Alternative rejected:** variables read by kankan, like `KANKAN_SCREEN_POLL`. They would add to the installed program a way to switch off the request limit that protects the user's Trello token.

## 2. The status line of the fake agent

**Implements F§4 (card tests).** `status_line` of `tests/fakes/fake_agent.py` returns at once when the scenario has `"status_line": false`; the default stays true, and the module's description of the scenario names the key. `initialize` writes the key in the scenarios of the journeys. It saves eight processes in the card journey.

## 3. The usage limit

**Implements F§4 (usage limit).** In `test_limit_sets_resume_label_and_stale_limit_ignored`, the 1,805 steps of one second become:

1. 6 steps of 290 seconds, then one at 1,740 seconds and one at 1,799. No comment yet;
2. one step at 1,800 seconds (`LIMIT_STOP_REPORT_SECONDS`): exactly one comment, with the text for 30 minutes;
3. 3 more steps of 290 seconds: still the same one.

Every call of `run_steps` still has to return False. `virtual_time` adds the real time to the simulated one, so the test freezes the real part before the stop is requested, on a whole number of seconds: from then on only the simulated waits advance the clock, and the load of the machine cannot move the boundary.

## 4. The real pipx

**Implements F§3, F§4 and F§4.1.** Four `slow` tests replace the two at the end of `tests/test_install_script.py`:

| Test | Before | Run | Also checked |
|---|---|---|---|
| `test_the_real_pipx_installs_the_wheel_of_a_release` | nothing | the script | |
| `test_the_real_pipx_replaces_an_installed_version` | the version of the checkout | the script of the same version | |
| `test_an_installed_kankan_updates_itself_to_the_latest_release` | 98.0.0 | `kankan update` | `98.0.1 is installed`; after the common end, a second `kankan update` says `already installed` |
| `test_an_installed_kankan_updates_itself_to_an_older_release` | 98.0.1 | `kankan update 98.0.0 --json` | `data` as today |

- **Common end:** exit code 0, `kankan --version`, no `kankan-previous*` in `PIPX_HOME`, and `assert_laid_out_as_pipx_does`.
- **`installed_before(env, wheel, version)`** lays out the previous version: `python3 -m venv --without-pip` in `$PIPX_HOME/venvs/kankan`, the wheel extracted into its `site-packages` with `kankan/VERSION` set to `version`, `bin/kankan` run by the environment's Python, `pipx_metadata.json` (its presence is what `releases.updatable` reads), the link in `PIPX_BIN_DIR`, and a marker file inside the package. The test of the replacement first checks that this copy answers `kankan --version`: the script treats a kankan that does not start as an old one and goes on, so the test would pass with a broken copy. The updating tests need no such check, because they run the copy.
- **`assert_laid_out_as_pipx_does(env)`** checks on the real result what `installed_before` imitates: the link and its target, `pipx_metadata.json`, a `bin/kankan` that names the environment's Python anywhere in its text (for a long path pip writes a `/bin/sh` wrapper instead of a first line with the interpreter), one `site-packages/kankan`; and that the marker is gone.
- **One wheel per test**, built by `build_wheel` with the version that the test installs. It calls the build backend of `pyproject.toml` (`setuptools.build_meta`) directly: the wheel is the one `pip wheel` makes, half a second sooner, which pays for the check of the copied pip below. For the version to install, the releases server has the wheel and `install.sh`; `kankan update` downloads the script of its target. For the previous version of the updating tests it has only `install.sh`, which makes it a release without a second wheel to build.
- **`PIP_COMPILE=0`** in the environment of the four tests: pip does not compile the package, which it does twice per `pipx install`. `PIP_NO_COMPILE` is not used because pip reads its value inverted.
- **pipx's shared libraries.** A fixture of the four tests requests `real_pipx` (which skips), starts the releases server and makes the environment. It then prepares `shared` in the `PIPX_HOME` of that environment, which pipx otherwise creates with `ensurepip` in 3 seconds: `python3 -m venv --without-pip`, a copy of the `pip` package and its `dist-info` found with `importlib.metadata` in the test environment, and an executable `bin/pip`, whose presence pipx checks. This command and the one of `installed_before` come from `console_script`, which quotes the interpreter's path for the shell, so the temporary folder may contain `$`, quotes and spaces. A backslash may still fail, because Python reads the same line as a string, as in pip's own wrapper. When the test environment has no pip, one older than 23.1 or one whose version is not a plain release number (`24.0rc1`, `25.2+local`), it prepares nothing and pipx creates the libraries as today. pipx accepts a pip that Python merely finds, without running it, so the fixture runs the copy with the `python3` of the libraries (`pip install --help`, isolated, which also loads the code that installs). When the copy cannot be made or does not run, for example because that `python3` is too old for it, the fixture deletes `shared` and pipx creates the libraries as today. Should another pipx reject what it finds, it creates them again. Every test has its own copy, so nothing is shared between workers.
- `run_isolated` and `isolated_env` stay the only way to run the script and kankan.

## 5. Ten `kankan up` at once

**Implements F§4.** `test_ten_parallel_up_one_dispatcher_no_duplicate_instance` writes 5 instead of 2 for `wait_poll_seconds` and `poll_seconds`, and checks that the project reports 5, since an invalid value is replaced by the default without an error. It does not use T§1: in this test an `up` that waits for the second cycle is a case worth keeping, and it now costs 5 seconds.

## 6. Verification

- The tests of the table of F§5 and `tests/test_process_speed.py` are the tests of this feature. [`tests/test_acceptance_index.py`](../tests/test_acceptance_index.py) names the new pipx tests in case 1 of release-install.
- **Own times (F§5.1):** the eight tests with `-n 8 --dist worksteal --durations=0`, three times. A test's time is the sum of its setup, call and teardown. Before each run no other suite may be running: during a full run of another agent the pipx tests of the trial took twice as long. Medians measured this way, in the trial of the analysis and after the implementation (28 December 2026, recorded in commit `563ca1e`, before the corrections of the reviews), more exact than the trial column of F§5.1, which came from four tests at a time:

  | Test | Trial | Implementation | Limit |
  |---|---|---|---|
  | Usage limit | 3.3 s | 3.4 s | 5 s |
  | First installation; replacement by hand | 6.9 s; 7.9 s | 7.6 s; 9.0 s | 10 s |
  | Update to the latest; to an older release | 9.9 s; 9.1 s | 10.0 s; 9.3 s | 10 s |
  | Card from Analysis to Done | 15.4 s | 14.6 s | 16 s |
  | Question card | 13.9 s | 14.0 s | 16 s |
  | Ten `kankan up` | 7.9 s | 8.2 s | 12 s |

  The margin is small for the update to the latest release and for the card journey. If a limit is exceeded on a quiet machine, look for avoidable work first and report the figures on the card; the limits are the user's.
- **Faults (F§5.5),** each introduced in the working copy, seen to fail and reverted:

| Fault | Where |
|---|---|
| reported after 20 minutes | `LIMIT_STOP_REPORT_SECONDS` 1,200 |
| reported twice | `report_limit_stop` without `limit_stop_reported` and with a different marker each time (`comment_once` hides a repeat with the same one) |
| previous files stay | `DONE=0` instead of `DONE=1` in `install_release` of `install.sh`: the previous environment is put back and the script still ends with 0 |
| leftover of the previous version | no `rm` of `$ASIDE` at the end of `finish_installation` |
| older release not installed | the version `kankan update` passes on |
| two dispatchers | `start_dispatcher` without its lock and its check for a running one, and `acquire_singleton` without the flock |

Each of them makes the named test fail.

## 7. Accepted limitations

- A test that needs the real pause, request limit or 5-second cycle in kankan's processes must not use `journeys.initialize`. Tests that start launchers without it keep the real values.
- Only one `sitecustomize` is imported, so in the journeys' kankan processes the distribution's own (Ubuntu's crash reporter) is not.
- The hook imports `kankan.init`, `kankan.trello` and `kankan.tune` before `kankan.cli`, and the journeys no longer slow down when kankan sends too many requests. An import problem that depends on the order, or an excess of requests, shows in the process tests that do not use `journeys.initialize`, not in the journeys.
