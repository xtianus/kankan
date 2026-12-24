# Agents use the kankan that runs them — technical specification

Implements [kankan-path F§§2–3](kankan-path_spec_functional.md#2-behaviour). Changes [agents T§11](workflowagents_spec_technical.md#11-version-mismatch) (version mismatch) and [skills T§5.1](workflowskills_spec_technical.md#51-identification-and-checks-common-to-all) (first check of an agent command). It adds a field to the code identity that launchers record ([agents T§4.4](workflowagents_spec_technical.md#44-agent-environment)).

## 1. Cause

The launcher puts `<gcd>/kankan/bin` first in the agent's `PATH`. Its `kankan` wrapper runs `build.command()` of the launcher's installation and drops the working directory from `sys.path`, so the bare name `kankan` is always right. An explicit path bypasses it. The worktree's `.venv` holds an editable install of the worktree, and [AGENTS.md](../AGENTS.md) tells agents to "always use" that `.venv` for the tests, so some also run `.venv/bin/kankan`.

The Devin session of `review-devin-1` shows it on 2026-12-23: three `.venv/bin/kankan skill show`, then `.venv/bin/kankan task --json` at 15:02:06 UTC. The audit log has `alert_posted` at 15:02:12, `inspector_occurrence` at 15:02:13 and `code_mismatch_reported` at 15:02:14. At 15:02:25 the agent ran `kankan task` by name and went on. The refusal of `impl-devin-1` at 13:50 names the package directory of its worktree too. The Codex sessions of 2026-12-19 and 2026-12-22 contain the same kind of call right before their alerts.

`agentcmds.check_code` compares the code hash of the command with the launcher's and treats every difference as an upgrade. The package directory, which both identities already hold, tells the two cases apart: an upgrade or an edit in place keeps the directory, another copy has another one. `kankan skill show`, `kankan card add`, `kankan card read` and `kankan card edit` have no check.

## 2. Handing the command to the launcher's kankan

An agent's `kankan suite` is handed over too ([suite warden T§6](suitewarden_spec_technical.md#6-the-kankan-suite-command)).

A new function of `agentcmds` runs in `cli.main` after parsing and before the command does anything. It applies to the commands of `AGENT_COMMANDS`, to `skill show`, to `card add`, to `card read` and to `card edit`. For `AGENT_COMMANDS` it comes after the refusal of partners (`partners.partner_of_this_process`) and before `check_code_first`.

`build.identity()` gains `python`, the interpreter of the installation (`sys.executable`). The launcher's process record and `kankan-agent.json` therefore hold it, and `_launcher_identity` returns it from both. Code comparisons keep using `code` alone.

1. It identifies the instance with `AgentEnv.from_environ` and reads the launcher's identity with `_launcher_identity`, as `check_code` does. Without an instance or an identity, the command goes on in this copy.
2. When the launcher's `package` is unknown or is this copy's `build.PACKAGE`, the command goes on, and `check_code` detects a real upgrade as before. The directories are compared, not the code hashes, because the hash leaves out the skill texts.
3. Otherwise it replaces this process (`os.execve`) with the launcher's `python` running `build.BOOTSTRAP`, as `build.command` does for this copy, passing the arguments `main` received, the working directory, the standard streams and the environment with the mark of [§3](#3-the-variable-kankan_own_code). The process ID and the exit code are those the agent expects, and nothing is printed before.

The started process writes the audit record `command_redirected` with the instance, the command, its own package directory and that of the copy that was called, which the mark carries. The record thus proves which kankan ran the command. A failure to write it is ignored.

The interpreter is used rather than the wrapper in `<gcd>/kankan/bin`: when the installation is gone the wrapper is still there and would end with the shell's exit code 127, and the last launcher or dispatcher started may have written it from another installation.

Any failure of these steps (a launcher started before this field existed, an interpreter that is absent or not executable, a recorded package directory without `__init__.py`, an `OSError` of the replacement) leaves the command in this copy, and the function says so to its caller. `check_code` then refuses and reports an agent command even when the two code hashes are equal, as they are for a copy that differs only in skill texts; the comment then names the same version and code twice. `skill show`, `card add`, `card read` and `card edit` run in this copy.

After the replacement, the launcher's installation runs its own `check_code`. If it was upgraded since the launcher started, `codecheck.report` receives the launcher's identity and the installed one, so the comment and the alert name the right versions ([F§3](kankan-path_spec_functional.md#3-real-upgrades)). `codecheck` and the messages do not change.

## 3. The variable `KANKAN_OWN_CODE`

| Value | Set by | Effect |
|---|---|---|
| `redirected:<package directory of the called copy>` | the replacement of [§2](#2-handing-the-command-to-the-launchers-kankan) | the started process never redirects again, so a recorded interpreter that leads to a package other than the recorded one cannot start itself for ever. It removes the variable from its environment at once, so that the processes it starts are unaffected |
| any other non-empty value | a developer, the test suite | the command runs in the copy that was called. `check_code` still applies to agent commands, with its reports. It compares program files ([agents F§11](workflowagents_spec_functional.md#11-version-mismatch)), so a copy that differs only in skill texts is no mismatch and its agent commands run |

`tests/conftest.py` sets it to `1` for every test. Otherwise a test that calls `cli.main` in the pytest process with an instance's identity could replace that process, and subprocesses started in an agent's worktree would test the installed kankan instead of the checkout.

## 4. Instructions of this repository

The `.venv` item of [AGENTS.md](../AGENTS.md) gains one sentence: the `.venv` is for tests, mypy and trying changes, and the commands of the agent's own task are run as `kankan`, never through a path. The skills do not change: only a repository that contains kankan has a second copy. [Developer manual §1](../docs/developer-manual.md#1-setup-and-tests) explains the redirection and `KANKAN_OWN_CODE=1`, with `skill show` as the example.

## 5. Known limitations

- The arguments are parsed by the copy first. An option that only one of the two versions knows gives a `usage_error`.
- An agent that sets `PYTHONPATH` to its worktree makes the installed kankan import that copy too, also when it is called by name. The command is then refused and reported as today. No session showed this.
- A recorded interpreter that starts but cannot import kankan, although the recorded package directory still has its `__init__.py` (an editable installation that was uninstalled), ends the command with Python's import error after the replacement, without a refusal or a report. Detecting it would need an import by that interpreter before every hand-over, or a way back to the called copy, for a case that a normal installation cannot produce: uninstalling it removes the interpreter or the package directory.
- An upgrade that also moves the package directory (`pipx` with another minor version of Python) counts as an installation that cannot be found while the old launcher runs: a call to another copy is refused and reported with the version of that copy.
- The redirection needs both sides: a branch that contains it and a launcher started by an installed kankan that records `python`.

## 6. Test strategy

The board contract does not change, so [Kanban requirements](kanban_requirements.md) stay as they are.

- **Real processes** (`tests/test_build.py`): a copy of the package in a temporary directory, with another version and another skill text, is run by a small bootstrap that puts the copy's parent directory first in `sys.path`, as an editable install does. The working directory is the agent's worktree, which the `card` commands need to find the project. The process record holds the identity of the checkout, whose interpreter runs the tests. These tests remove `KANKAN_OWN_CODE` and cover F§6 checks 2, 5, 6 and 7.
- **Fake board**: checks 1, 3 and 4 run the same copy as a subprocess against the fake Trello server, and compare comments, labels, cards and audit records. The audit record of each command must name the checkout's package directory.
- **In process** (`tests/test_agentcmds.py`): the function with `os.execve` replaced by a recorder covers each reason not to redirect, the order after the partner refusal, the interpreter, arguments and environment passed, and the removal of the mark.
