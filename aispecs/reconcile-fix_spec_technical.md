# Reconcile remedies — technical specification (not implemented)

Implements [reconcile-fix F§1–§6](reconcile-fix_spec_functional.md). Changes [ops T§5.1](workflowops_spec_technical.md#51-kankan-reconcile) (`diag.reconcile`, `issues_text`, `issues_data`) and [ops T§4](workflowops_spec_technical.md#4-kankan-doctor) (the `reconcile` check of `doctor`). No Trello call is added or changed: [`kanban_requirements.md`](kanban_requirements.md) is unchanged.

## 1. `Issue`

`diag.Issue` gains two fields with defaults, after `fixed`, so every existing constructor call stays valid:
- `remedy: Optional[str]`: the remedy line of [F§2](reconcile-fix_spec_functional.md#2-the-remedy-of-an-issue), set by `_remedies` (§3) on every issue that is not `fixed`; `None` on `fixed` issues.
- `instance: Optional[str]`: the instance the remedy concerns: the holder for `holder_not_alive`, `record_list_mismatch`, `record_of_gone_card` and `reassignment_pending` (the reassigning instance), the subject for `instance_<state>`; `None` otherwise.

`issues_data` stays `asdict`, so the JSON objects gain `remedy` and `instance` and keep `kind`, `subject`, `detail` and `fixed` ([F§3](reconcile-fix_spec_functional.md#3-the-output-of---fix)).

## 2. `reconcile(project, fix)`

The detection body becomes `_detect(project) -> List[Issue]`, unchanged in what it finds, plus the holder recorded in `instance` (§1). `reconcile`:
- without `fix`: `_remedies(project, _detect(project), fix=False, failures={})`;
- with `fix`: reads what `_fix` needs (`reload_config`, a live snapshot, `cards.parse_records`, the instance refs and their liveness, as `_detect` reads them today), runs `_fix`, then `_detect` once more and `_remedies(…, fix=True, failures=…)` on the result. It returns the `fixed` issues followed by the remaining ones. The detection is therefore made once per run, after the repairs, and an issue a repair resolved is absent from the remaining ones ([F§3](reconcile-fix_spec_functional.md#3-the-output-of---fix) step 3).

**Failures of the repairs.** `_fix` also returns `failures: Dict[str, str]`, subject (card ID) to the reason a repair of that card was skipped or failed, so the remaining issue can say it ([F§2](reconcile-fix_spec_functional.md#2-the-remedy-of-an-issue), last row):
- `_fix_stranded`: the live re-check finds the holder `alive` → `REASON_TAKEN` ("a running instance took the card meanwhile"); the card closed or in another list → `REASON_MOVED` ("the card moved meanwhile"); a `KankanError` from Trello → `REASON_REFUSED` with its message (the `stranded_move_failed` log stays);
- `cards.converge`: a `read_failed` event → `REASON_UNREAD` ("kankan could not read the card");
- prefix removal and attachment directories record no reason: their remaining issues say "see the audit log".

## 3. `_remedies(project, issues, fix, failures)`

Reads, once per call:
- `running = login.dispatcher_alive(project.paths)`;
- `start = "kankan start"` when `stopall.load_record(project.paths)` is not `None`, else `"kankan up"`;
- per instance named in an issue: whether it exists (an instance name, `instances.NAME_RE`, with an instance ref, as the dispatcher requires before restarting a holder, `dispatcher.py` `holder_unknown`), `instances.liveness` and `instances.read_proc(...).get("gave_up")`;
- the cards with a `stranded_card` issue.

and sets each issue's `remedy` from a message constant (`messages.RECONCILE_REMEDY_*`), by kind:

| Kind | Remedy |
|---|---|
| `holder_not_alive` of a card that also has `stranded_card` | the remedy of `stranded_card` (below) |
| `holder_not_alive` naming an instance that does not exist | `REMEDY_RELEASE` with the card's short link (`kankan release <short> --force`) |
| `holder_not_alive` naming a `dead` or `free` instance, `instance_dead` | not `running`: `REMEDY_START` with `start` only (no instance name, so all such issues form one group); `running` and `gave_up`: `REMEDY_GAVE_UP` (`kankan up`); `running`: `REMEDY_DISPATCHER_RESTARTS` |
| `holder_not_alive` naming an `unavailable` instance, `instance_unavailable` | `REMEDY_RECOVER` (`kankan instance recover <instance> --kill`), with `REMEDY_AND_START` (`start`) appended when not `running` |
| `reassignment_pending` | `running`: `REMEDY_REASSIGN_RUNNING`; else `REMEDY_START` |
| `record_list_mismatch`, `record_of_gone_card` | holder `alive`: `REMEDY_HELD_RUNNING`; holder dead, free or unavailable: the holder's remedy above; no holder: the fixable remedy below |
| `stale_prefix`, `stranded_card`, `attachment_dir_without_record`, and `record_list_mismatch`, `record_of_gone_card` without holder | not `fix`: `REMEDY_FIX`; `fix`: `REMEDY_FIX_FAILED` with `failures[subject]` when present, else with "see the audit log"; it ends with "run `kankan reconcile --fix` again" |
| `done_without_merge` | `REMEDY_DONE_WITHOUT_MERGE` |
| `unsatisfiable_dependency` | `REMEDY_DEPENDENCY` |
| `several_branches` | `REMEDY_SEVERAL_BRANCHES` |
| `stale_blocked_worktree` | `REMEDY_STALE_BLOCKED` |
| `old_label` | `REMEDY_OLD_LABEL` |
| `push_failed` | `REMEDY_PUSH_FAILED` with the branch |
| `integration_branch_checked_out` | `REMEDY_CHECKED_OUT` with the path |
| `foreign_commit` | `REMEDY_FOREIGN_COMMIT` |
| `binding_invalid` | `REMEDY_DOCTOR` |
| `malformed_record` | `REMEDY_MALFORMED` |
| any other kind | `REMEDY_UNKNOWN` ("no automatic repair: see `kankan reconcile` in the user manual") |

The texts are those of [F§2](reconcile-fix_spec_functional.md#2-the-remedy-of-an-issue). Grouping is by identical text: `REMEDY_START` names no instance, so after a `kankan stop` every stopped instance and its cards fall in one group; the other instance remedies name the instance, so the issues of one instance (its `instance_<state>` and the `holder_not_alive` of its cards) form its group. A test asserts that every kind `_detect` can emit has an explicit row (no kind falls to `REMEDY_UNKNOWN`).

## 4. `issues_text(issues, fix=False)`

- No issue at all: `RECONCILE_NONE` ("No issues found.").
- The `fixed` lines first, in their order, formatted as today.
- With `fix` and no `fixed` issue but remaining ones: `RECONCILE_NOTHING_REPAIRED` ("Nothing was repaired.").
- The remaining issues grouped by `remedy`, groups in the order of their first issue, issues in their order inside a group: each issue line as today (`<kind>: <subject> — <detail>`), then the remedy once, indented by two spaces and prefixed with `→ `.
- With `fix`, `fixed` issues and no remaining one: `RECONCILE_NONE_REMAIN` ("No issues remain.").

`cli._cmd_reconcile` passes `fix=args.fix`.

## 5. `doctor`

The `reconcile` check (`doctor.py`, after `_control_cards_in_phases`) keeps `WARN` and `DOCTOR_RECONCILE`. Its step is `DOCTOR_RECONCILE_START_STEP` ("start kankan with `{start}`, then run kankan reconcile to see what remains") when `login.dispatcher_alive` is false, with `start` chosen as in §3, and `DOCTOR_RECONCILE_STEP` otherwise. `doctor` reads the issues with `diag.reconcile(project)` (report mode), as today.

## 6. Test strategy

In `tests/test_reconcile.py`, with the fake Trello and the instance fixtures already used there (a dispatcher flock held or not to stand for kankan running, a `stop.json` written or not, a process record with `gave_up`):
- the remedy of dead holders and their instances, two instances grouped under one remedy line when kankan is not running, for: not running without and with a stop record (`kankan up`, `kankan start`), running, running and given up ([F§5](reconcile-fix_spec_functional.md#5-acceptance-tests) tests 1–2); a second `--fix` repeats the same text and repairs nothing;
- an `unavailable` instance (a recorded surviving process) names `kankan instance recover <instance> --kill`; a holder with no instance ref gets `kankan release <short> --force`; a dead holder whose worktree is missing gets `REMEDY_FIX` on both `holder_not_alive` and `stranded_card` (test 3);
- a `_fix_stranded` skip (holder made alive between detection and repair, with a monkeypatched liveness) and a Trello refusal (the fake Trello failing the move) give `REMEDY_FIX_FAILED` with their reasons;
- `--fix` removing a stale prefix: one `fixed` line, no `stale_prefix` line after it, "No issues remain."; `--fix` with nothing to repair: "Nothing was repaired." (test 4);
- report mode: `REMEDY_FIX` under `stale_prefix`; `REMEDY_DONE_WITHOUT_MERGE` under a `Done` card without merge (test 5);
- `kankan reconcile --json`: every issue has `remedy` and the four existing keys (test 6);
- every kind `_detect` can emit maps to an explicit remedy (a table test over the kinds listed in `_remedies`, checked against the `Issue("…"` kinds in `diag.py`).

In `tests/test_doctor.py`: the `reconcile` step with and without a running dispatcher (test 7).

The acceptance tests are indexed in `tests/test_acceptance_index.py` (`"reconcile-fix": 5` in `SECTIONS`). Existing reconcile tests that assert on the issues of a `fix=True` run keep passing, since `fixed` issues are returned as before; a test that expected the pre-repair issues in a `fix=True` result is adapted.
