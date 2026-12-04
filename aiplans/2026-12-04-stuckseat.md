# Stuck seats implementation plan

Specification: [functional](../aispecs/stuckseat_spec_functional.md), [technical](../aispecs/stuckseat_spec_technical.md). Card `mT7B8ZWK`.

1. `build.disk_code_id()` (uncached hash of the package on disk); new module `kankan/codecheck.py` with `installed_identity()` and `report()` (technical §1.1); messages `CODE_MISMATCH_CARD`, revised `CODE_MISMATCH`.
2. `agentcmds.context`: report the mismatch before re-raising `config_error` (technical §1.2).
3. Launcher: capture the start identity, `check_code()` every poll interval and after a failed settings refresh, clear the `code_mismatch` cause in `agent_ready` (technical §1.3).
4. Adapter group `prompt` (defaults for Claude Code and Codex) and the stale-limit rule in `adapters.classify` (technical §2.1–§2.2); synthetic screen fixtures.
5. Stop request pending in `limited`: comment after 30 minutes, `kankan status` hint (technical §2.3).
6. Tests as in technical §4; mypy; full suite. Docs: user manual, adapter notes, AGENTS.md feature list, knowledge base, VERSION.
