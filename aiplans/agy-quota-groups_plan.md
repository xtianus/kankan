# Antigravity quota groups — implementation plan

Follow the [functional specification](../aispecs/agy-quota-groups_spec_functional.md) and the [technical specification](../aispecs/agy-quota-groups_spec_technical.md). Create the worktree's own `.venv` first ([developer manual §1](../docs/developer-manual.md#1-setup-and-tests)). In each step write the tests first and see them fail, then run the named test files and `.venv/bin/mypy`. Until step 7 the new harness can change the expected lists of tests that install the fake `agy`: correct them in the step that causes it.

1. **The adapter and its models** (T§2, T§3). Add `based_on`, `quota_group` and `model_families` to `Adapter` and to the shipped file, with the `agy3p` entry and its `yellow_dark` label, and record the dark label colour in the Kanban requirements in the same commit. Resolve the inheritance in `_merged`, and add `program`, `in_group` and `absent_reason`. Filter the catalog and the `names` entries in `load_adapter`, share the catalog file, and keep `refresh`, `refresh_for_doctor` and `catalog_refresh` from reading it twice. Use `absent_reason` in `parse_type` and `models_cmd`. Tests: the split of the fixture catalog, inheritance, separate overrides and `null` in an `agy3p` override, a refused `based_on`, an invalid `names` entry that stops one harness while the catalog is still read, the three refusals, an account with Gemini only, and one `agy models` run per refresh. Files: `kankan/adapters.py`, `kankan/adapters_default.json`, `kankan/model_catalog.py`, `kankan/models_cmd.py`, `kankan/dispatcher.py`, `kankan/messages.py`, `aispecs/kanban_requirements.md`; `tests/test_adapters_v2.py`, `tests/test_agy_catalog.py`, `tests/test_models_cmd.py`, `tests/fixtures/models/agy-gemini-models.tsv`, `tests/helpers.py`.
2. **The allowance** (T§5). Classify the groups in `parse_agy`, store them, and read each harness's part. Tests: both groups, unrecognized groups, a group not reported, an old cache entry, the reset of the less used group, one process for two harnesses, a failed reading that keeps the groups, and separate resets, reserves and pauses. Files: `kankan/usage.py`; `tests/test_usage.py`, `tests/test_reserve.py`, `tests/test_globalcommands.py`, `tests/fakes/fake_agent.py`.
3. **The login** (T§6). Map harnesses to programs in `login` and `boardsettings`, and move the consumers to `harnesses_out`. Tests: a sign-out found by an `agy3p` agent and by its model check, one entry on the `Login` card, `login agy3p`, waiting cards of both, a login that works with an invalid `names` entry, and no usage reading of either harness while signed out. Files: `kankan/login.py`, `kankan/boardsettings.py`, `kankan/dispatcher.py`, `kankan/usage.py`, `kankan/teamreview.py`, `kankan/partners.py`, `kankan/inspector_dispatch.py`; `tests/test_login.py`, `tests/test_usage.py`.
4. **Conversations, counting and Inspector** (T§7, T§8). Replace every comparison with the name `agy` listed in T§7, membership tests included, read a shared store once in `costs`, and compare programs in `inspector_dispatch.choose`. Tests: an `agy` lead with an `agy3p` partner and a round with both as teammates, each conversation counted once; a partner session and a team review conversation of `agy3p` found without a reported ID, continued and deleted; quota recovery of an `agy3p` agent through the launcher; an Inspector that skips both harnesses after an error or a sign-out, and only one after a usage limit. Files: `kankan/agy_quota_resume.py`, `kankan/costs.py`, `kankan/inspector_dispatch.py`, `kankan/inspector_run.py`, `kankan/inspectorstate.py`, `kankan/launcher.py`, `kankan/partners.py`, `kankan/reviewloop.py`, `kankan/teamreview.py`, `kankan/tokenusage.py`; `tests/test_agy_quota_resume.py`, `tests/test_costs.py`, `tests/test_tokenusage.py`, `tests/test_partners.py`, `tests/test_reviewloop.py`, `tests/test_teamreview.py`, `tests/test_teamreview_loop.py`, `tests/test_inspector_dispatch.py`, `tests/test_inspector_run.py`.
5. **Types that change harness, absent models and doctor** (T§2, T§4). Add `moved_type`, used by `parse_type` and `_sync_checklist`, with `TYPE_MOVED`, `SETTINGS_MOVED` and `SETTINGS_NO_MODELS`, and report the program once in `doctor`. Tests: F§8 test 9 with both kinds of seed, on a phase card and on an optional card, one comment after repeated runs, the `Error` when the models disappear and return, and the lines of `doctor`. Files: `kankan/model_catalog.py`, `kankan/settings_setup.py`, `kankan/boardsettings.py`, `kankan/doctor.py`, `kankan/messages.py`; `tests/test_agy_board.py`, `tests/test_doctor.py`.
6. **Both harnesses on a board.** Cover F§8 tests 1–6 with the fake board: checklists, `Workflow` and `Global Commands` items, `kankan up` with both, a used-up or stalled `agy` with a working `agy3p`, and the usage lines of `kankan status`. Correct only what these tests reveal. Files: `tests/test_agy_board.py`, `tests/test_limits.py`, `tests/test_limit_reassign.py`, `tests/test_status.py`, `tests/test_normalize.py`.
7. **Documents, version and full suite.** Describe the two harnesses in the user manual (installation, models, usage limits, login), and add the observed groups to the adapter notes. Link the new specification from the amended passages, correct [agy-harness F§7 and F§13](../aispecs/agy-harness_spec_functional.md#7-usage-allowance-reserve-and-global-pause), and remove "(not implemented)" from the two titles. Update the knowledge base with the difference between harness and program. Raise `kankan/VERSION`. Run mypy and the full suite as the task's `workflow` says.
8. **Check with the real Antigravity.** From the worktree's `.venv`, call `usage.read` with the shipped `agy` adapter and compare its `groups` with `agy usage --json`; it writes no cache and needs no board. Read the catalog with `HOME` set to a temporary folder that links the two Antigravity credential files, and list the models of both harnesses with `kankan adapter models`. None of this uses tokens. The usage lines of `kankan status` are checked on the project's board after the release.

## Affected files

- `aiknowledge/architecture.md`
- `aiknowledge/boardsettings.md`
- `aiknowledge/login.md`
- `aiknowledge/token-usage.md`
- `aispecs/agy-harness_spec_functional.md`
- `aispecs/agy-harness_spec_technical.md`
- `aispecs/agy-quota-groups_spec_functional.md`
- `aispecs/agy-quota-groups_spec_technical.md`
- `aispecs/card-cost_spec_technical.md`
- `aispecs/harness-enable_spec_functional.md`
- `aispecs/harness-usage_spec_functional.md`
- `aispecs/harness-usage_spec_technical.md`
- `aispecs/inspector_spec_functional.md`
- `aispecs/inspector_spec_technical.md`
- `aispecs/kanban_requirements.md`
- `aispecs/setting-tree_spec_functional.md`
- `aispecs/setting-tree_spec_technical.md`
- `aispecs/workflowagents_spec_functional.md`
- `aispecs/workflowagents_spec_technical.md`
- `docs/adapter-notes.md`
- `docs/user-manual.md`
- `kankan/VERSION`
- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/agy_quota_resume.py`
- `kankan/boardconfig.py`
- `kankan/boardsettings.py`
- `kankan/cli.py`
- `kankan/costs.py`
- `kankan/dispatcher.py`
- `kankan/doctor.py`
- `kankan/inspector_dispatch.py`
- `kankan/inspector_run.py`
- `kankan/inspectorstate.py`
- `kankan/launcher.py`
- `kankan/login.py`
- `kankan/messages.py`
- `kankan/model_catalog.py`
- `kankan/models_cmd.py`
- `kankan/partners.py`
- `kankan/reviewloop.py`
- `kankan/settings_setup.py`
- `kankan/teamreview.py`
- `kankan/tokenusage.py`
- `kankan/usage.py`
- `tests/fakes/fake_agent.py`
- `tests/fixtures/models/agy-gemini-models.tsv`
- `tests/helpers.py`
- `tests/test_*.py`
