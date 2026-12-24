# Agents use the kankan that runs them — implementation plan

Implements the [functional specification](../aispecs/kankan-path_spec_functional.md) and the [technical specification](../aispecs/kankan-path_spec_technical.md). Write the tests of each step first and see them fail.

Checked against `kankan-agents` bcb5e31.

1. **Redirection** ([T§2](../aispecs/kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan), [T§3](../aispecs/kankan-path_spec_technical.md#3-the-variable-kankan_own_code)).
   - `tests/conftest.py`: set `KANKAN_OWN_CODE=1` in the autouse `isolated_home` fixture, before any other change of this step.
   - `kankan/build.py`: add `python` to `identity()`, and let `command` be built for a given interpreter so that the bootstrap stays in one place.
   - `kankan/agentcmds.py`: return `python` from the `kankan-agent.json` branch of `_launcher_identity` too. Add the function next to `check_code_first`, reusing `AgentEnv.from_environ` and `_launcher_identity`, and update the module docstring. Import nothing new at module level that `skill show` does not need.
   - `kankan/cli.py`: call it in `main` with the received `argv`, for `AGENT_COMMANDS` between the partner refusal and `check_code_first`, and for `skill show` and `card add`.
   - `tests/test_agentcmds.py`, with `os.execve` recorded: another package directory redirects once, with the recorded interpreter, the arguments (including `--json` before the command), and `KANKAN_OWN_CODE=redirected:<this package>`. It also redirects when the code hashes are equal, and when the identity comes from `kankan-agent.json` alone. It does not redirect without an instance, without an identity, with the same package directory, without a recorded interpreter, with one that is absent, with a recorded package directory that is absent, or with `KANKAN_OWN_CODE=1`. With the `redirected:` mark it does not redirect, the variable is gone and `command_redirected` is recorded. With `KANKAN_OWN_CODE=1` and equal code hashes, an agent command runs. A failing `os.execve` leaves the refusal of `check_code`, also when the code hashes are equal. A partner's command is refused first. `status` never redirects. `test_code_mismatch_refused_first_with_alert` stays unchanged and passes.
2. **Real processes** ([T§6](../aispecs/kankan-path_spec_technical.md#6-test-strategy)). In `tests/test_build.py`, add a fixture that copies the package without `__pycache__`, changes `VERSION` and one bundled skill text, and runs the copy from the agent's worktree with a bootstrap that puts the copy's parent first in `sys.path` and with the environment of the agent instance. Use the existing `Agents` helper and fake Trello server for the checks that need a card.
   - Check 1: `task` and `note` succeed, one note, no `Error`, no alert, no inspection record. The audit log has exactly two `command_redirected`, one per command, with the instance and the checkout's package directory.
   - Check 2: `skill show` gives the checkout's text, also with an unchanged `VERSION`.
   - Check 3: `card add` creates one card, and the audit log has one `command_redirected`.
   - Check 4: with a process record holding the checkout's package directory and another code and version, `note` through the copy is refused, and the comment names the recorded and the checkout's versions, not the copy's.
   - Check 5: with a recorded interpreter that does not exist, with a recorded package directory that does not exist, and with an interpreter that leads to a package other than the recorded one, `note` ends with `config_error`, `Error` and one comment. The first two also with a copy that differs only in a skill text. Give each a timeout.
   - Checks 6 and 7: `--version` runs the copy; with `KANKAN_OWN_CODE=1`, `skill show` gives the copy's text, `card add` creates a card, neither has a `command_redirected`, and `note` is refused with `Error` and one comment; without an instance, `skill show` gives the copy's text.
3. **Documents.**
   - `AGENTS.md`: the sentence of [T§4](../aispecs/kankan-path_spec_technical.md#4-instructions-of-this-repository).
   - `docs/developer-manual.md` §1: the redirection and `KANKAN_OWN_CODE=1`.
   - `aispecs/workflowagents_spec_functional.md` §11, `aispecs/workflowagents_spec_technical.md` §11 and `aispecs/workflowskills_spec_technical.md` §5.1: one link each to the new specification.
   - `aiknowledge/architecture.md`: the redirection, next to `build.identity`. `aiknowledge/testing.md`: the variable set by `tests/conftest.py`.
   - `tests/test_acceptance_index.py`: map the seven acceptance tests. Remove "(not implemented)" from both specification titles.
4. **Finish.** Increment `kankan/VERSION` in the same commit, above the versions already used by `kankan-agents`. Run the focused test files, `.venv/bin/mypy`, then the full suite as in the [developer manual §1](../docs/developer-manual.md#1-setup-and-tests).

## Affected files

- `AGENTS.md`
- `aiknowledge/architecture.md`
- `aiknowledge/testing.md`
- `aispecs/kankan-path_spec_functional.md`
- `aispecs/kankan-path_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `aispecs/workflowskills_spec_technical.md`
- `docs/developer-manual.md`
- `kankan/VERSION`
- `kankan/agentcmds.py`
- `kankan/build.py`
- `kankan/cli.py`
- `tests/conftest.py`
- `tests/test_acceptance_index.py`
- `tests/test_agentcmds.py`
- `tests/test_build.py`
