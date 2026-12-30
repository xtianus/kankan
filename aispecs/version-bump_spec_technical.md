# Version 0.3 — technical specification

Implements [version-bump F](version-bump_spec_functional.md). Refines [operations T§9.2](workflowops_spec_technical.md#92-version).

## 1. The number

**Implements F§1.** `kankan/VERSION` becomes `0.3.0`. It is the only place to change: `kankan.__version__` reads it, `pyproject.toml` takes the package version from it, and `--version`, the alert footer, `build.identity()` and the signature of the materialized skills (`tune._skill_signature`, which rebuilds them after any version change) use `__version__`.

Nothing parses or orders kankan's version. Running and installed copies are compared by code hash (`build.code_id()`, `codecheck.py`), and the recorded version only explains a difference, so a process started before the update keeps its own. `config.BOARD_VERSION` (2), the ref and configuration schemas and the `v2` cache folder are independent of it and stay as they are, hence no migration.

**Concurrent cards.** Every card that changes the program edits this one line. If `kankan-agents` has moved to a later `0.2.x` when this card synchronizes, the conflict resolves to `0.3.0`. A card integrated after this one resolves to the next `0.3.x`, never back to `0.2.x`.

## 2. The texts

**Implements F§2.**

- `messages.V2_DESCRIPTION` gets a `{version}` placeholder, filled with `__version__` in `cli.build_parser`, which already imports it for `--version`.
- `messages.STOP_V1_RESTART` and `messages.DOCTOR_FIX_ADAPTER` lose the version. The `{files}` placeholder of the second stays.
- The `_comment` of `adapters_default.json` changes only its first sentence. `adapter_types` ignores the key, so no adapter changes.

No other string shown to users names version 0.2. Docstrings, code comments and test descriptions that name it stay ([F§3](version-bump_spec_functional.md#3-out-of-scope)).

## 3. Test strategy

No test pins the literal `0.3.0`, which the next commit would break: tests compare with `__version__`.

- F§4 check 1: the existing `--version` test of `test_board_version.py` and the wheel test of `test_packaging.py`, which also compares the installed metadata. The implementer runs `kankan --version` of the worktree's `.venv` once, to see the number itself.
- Check 2: the help text contains the description with `__version__`.
- Check 3: the invalid-adapter test of `test_doctor.py` compares the complete new text. Retired: the version-1 stop test is no longer required (see [v1-board-tests F§3](v1-board-tests_spec_functional.md#3-changes-to-existing-acceptance-tests)).
- Check 4: no new test. Schemas and `BOARD_VERSION` are unchanged, and `test_config.py` pins the latter to 2.
