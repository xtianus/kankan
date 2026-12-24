# Team review by the caller's own harness — technical specification (not implemented)

Implements [own-harness F§1–§6](own-harness_spec_functional.md). It changes [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview), [devin-harness T§7](devin-harness_spec_technical.md#7-makers-and-the-same-model) and the order of checks in [devin-teamreview T](devin-teamreview_spec_technical.md) ("Without `--file`").

## 1. Selecting the teammates

**Implements F§2.** In `kankan/teamreview.py`:

- `teammates()` loses the own-harness check and the same-model check. The remaining checks keep their order and notes: paused on the `Global Commands` card, no longer free, full access without `--file`, no command, not installed, logged out, usage limit, rejected model.
- The selection no longer depends on who asks, so the parameters `caller_harness` and `caller_type` go, and `prepare` no longer passes the lease's harness and type. The signature becomes `teammates(project, prompt_file=None, *, cwd=None, skip_reason=None, timeout_minutes=None)`.
- `_caller_identity` and `_same_model` go, with the imports only they use (`Adapter`, `model_identity`, `parse_type`) and the sentence of the docstring about the caller's type.

`adapters.model_identity` has no other caller and is deleted. `adapters.maker` stays: the reviewer preference of the dispatcher uses it.

In `kankan/messages.py`, `TEAMREVIEW_OWN_HARNESS` and `TEAMREVIEW_SAME_MODEL` go.

The answer of `kankan teamreview --json` keeps its fields. `boardsettings.teammates`, the seeds of `kankan up`, the model checks and the saved settings do not change, so existing boards need no migration (F§4).

## 2. A teammate started inside its own harness

The caller runs the teammates' commands itself ([skills T§9.2](workflowskills_spec_technical.md#92-the-skills-procedure)), so a teammate of its harness inherits the environment of the caller's session. The shipped templates need no change. Observed on 2026-12-24 with small requests, through `teamreview-run.sh`:

- Claude Code: the shipped template, run by a tool call of a Claude Code session with `CLAUDECODE` and `CLAUDE_CODE_SESSION_ID` set, read a file, ran `git status --short` and exited 0.
- Codex: the shipped template, run by a tool call of a `codex exec` session with full access and `CODEX_THREAD_ID` set, did the same and exited 0.
- Devin: **not verified**, since the account's weekly quota was exhausted. The implementer repeats the same small request from inside Devin when the quota allows, and otherwise says in the final note that it is still open for the live check of [§4](#4-tests). A Devin lead already starts Devin partners with a similar one-shot command ([strong-weak T](strong-weak_spec_technical.md)).

The shipped Claude Code and Codex templates keep no session (`--no-session-persistence`, `--ephemeral`) and none resumes the caller's, so the teammate knows only the request, the rules of the round and what the harness reads by itself, such as the project's instruction files.

## 3. Texts

**Implements F§3.**

- `messages.SETTINGS_TEAMREVIEW_HELP`: its second part begins "The types are the teammates team review asks, also when the agent asking runs on the same harness." The rest stays. `settings_setup._build` already rewrites the description of an existing card that differs, in `kankan doctor` and `kankan up`, so nothing else changes.
- `kankan/skills/kankan-teamreview/SKILL.md` and `LOADER.md`: the common description reads "Covers team review (the second opinions of the teammates selected on the board on a specification, a plan or an implementation)." and keeps its "Use when" sentence. The first sentence of `SKILL.md` becomes "You ask the teammates selected on the board to review what you just produced, within your own session. A teammate can run on your own harness and model: ask it like the others." The steps do not change.
- The other skills name no harness for team review and stay as they are. An existing `kankan.tune` readme that quotes the old description is not rewritten by kankan ([skills F§7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)). The two of this repository are edited by hand.

## 4. Tests

- **Machine independence.** With the caller's harness no longer left out, the result of a team review depends on whether `claude` is on `PATH`. The autouse fixture of `tests/conftest.py` removes the folders that hold `devin`, which hides `claude` on some machines and not on others: with a `claude` visible, `test_skip_option_per_phase` and `test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code` fail as they are written today. `fake_codex` of `tests/test_teamreview.py` therefore becomes a helper that installs a fake `claude` and a fake `codex`, and the tests that select from the fixture's card expect both teammates.
- **Selection** (`tests/test_teamreview.py`): the ticked types for a Claude and a Codex caller through `kankan teamreview --json`, an identical type, another type of the caller's harness, a fusion and a single Devin model with the caller's model, a harness that is not enabled, and every skip reason applied to the caller's own harness. Each compares the whole list of notes, which shows that the two dropped notes are gone.
- **Existing board** (`tests/test_settingtree_board.py`): a `Team Review Agents` card with three ticked types and an older description. The first selection lists the three types. After `settings_setup.ensure` the description is the new one, the ticks are the same and the card has no new comment.
- **Usage limit** (`tests/test_model_check_limits.py`): the round that names Claude's limit drops the caller argument and does not depend on `codex` being on `PATH`.
- **Comments:** kankan does not write or check the outcome comment ([skills T§9.3](workflowskills_spec_technical.md#93-outcome-comments)), so its lines and the skip reasons are covered by the skill text test `test_teamreview_outcome_format`, extended to the skip reason, and by the live check.
- **Acceptance index:** `own-harness` joins `ACCEPTANCE` and `SECTIONS`. The entries of agents test 9, skills test 6 and devin-harness test 8 follow the renamed tests.
- **Live:** [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents) gains a check that, for each harness in the run, the outcome comment gives counts, and not `no answer`, for a teammate of the caller's harness, and that a round with no teammate left posts the reason.

## 5. Existing documents

Updated in the commit that implements this feature, each with a link to this specification:

- [skills F](workflowskills_spec_functional.md): the `kankan-teamreview` row of §2, the first sentence and "Teammates" of §4, and test 6 of §9, where the Claude analyst gets a review from both teammates.
- [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview): `teammates` without "other than the caller's harness", `notes` without "own harness".
- [agents F§12](workflowagents_spec_functional.md#12-acceptance-tests) test 9: a Claude analyst and a Codex implementer both ask Codex only.
- [devin-harness F](devin-harness_spec_functional.md): the team review row and the "Same model" paragraph of §6, the skills F§4 line of §11, and test 8 of §12, where the analyst asks both teammates.
- [devin-harness T](devin-harness_spec_technical.md): `model_identity` and the team review item of §7, `TEAMREVIEW_SAME_MODEL` in the list of messages, and the same-model skip in the list of tests. The section titles stay, since other files link to them.
- [global-pause T§5](global-pause_spec_technical.md): the `teamreview.teammates` row without "checked after the caller's own harness".
- [strong-weak F§2](strong-weak_spec_functional.md#2-choosing-the-partners): the lead's own harness is allowed for partners as it is for teammates.
- [devin-teamreview T](devin-teamreview_spec_technical.md): the order of checks "after the own-harness, same-model and not-free checks" becomes "after the not-free check". The example in [devin-teamreview F§1](devin-teamreview_spec_functional.md#1-the-problem) describes a past problem and stays.
- `docs/user-manual.md`: "Team review skips a teammate running the caller's model" in §4.1, and the `Team Review Agents` paragraph of §4.2, which says that a teammate can have the harness and model of the agent asking, that its reviews use the same account's allowance, and how to avoid it.
- `aiknowledge/architecture.md`: the sentence on `model_identity`.

`aispecs/kanban_requirements.md` does not change: kankan asks nothing new of the board.
