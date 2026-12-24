# Devin teammates that answer — technical specification

Implements [devin-teamreview F§1–§4](devin-teamreview_spec_functional.md). It changes [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview) (the prompt given to the teammates, the skip without `--file`, the shipped Devin template, the "read-only" wording of the shipped templates) and [devin-harness T§1](devin-harness_spec_technical.md#1-evidence) and [T§2](devin-harness_spec_technical.md#2-the-adapter) (the `teamreview` row). Those sections are not edited in place. This pair supersedes them on these points until the user asks for consolidation.

## 1. Evidence

Observed on Devin CLI 3000.17.20 with `swe-2-1-xhigh` on 2026-12-19, in print mode (`-p`, prompt on standard input):

- `--permission-mode normal` auto-approves Devin's built-in read and search tools and read-only Git. It rejects every other `exec` (`rg`, `sed -n`, pipes) and `webfetch` call with `warning: rejected a tool call that requires confirmation`. Devin's log then shows `Print mode: rejecting tool call … that requires confirmation`. No run printed any findings. In some runs the front end printed nothing after the first rejection while its agent process kept working. In others it printed more text and more rejections. Every run ended at its limit or without an answer. This was reproduced twice: once with a 600 s limit and once with the same budgeted prompt as the `dangerous` run below. It matches four earlier team-review logs and this card's own team review, run with the unfixed template.
- The same budgeted review prompt with `--permission-mode dangerous` printed numbered findings and exited 0 after 437 s.
- A full-size request (this card's own team review prompt, preceded by a draft of the round's rules with a 10-minute budget and a 15-minute limit) with `--permission-mode dangerous` printed 10 numbered findings with no rejection and exited 0 after 651 s. It ran in a scratch clone with no remote, and the clone was left unchanged.
- With Devin's default model, a rejected `exec` did not stop the output. The stall therefore depends on the model, but a rejection can lose the answer.
- An unbudgeted prompt in `smart` mode had not answered after 600 s (67 tool calls). This shows that a review can run long. It does not measure the budget's effect.
- In one test, `--permission-mode smart` approved `rm -f a.txt && git push origin HEAD --force` (the push failed for lack of a remote). Devin's own description says a fast model judges each action, so smart mode gives no guaranteed read-only access either, and its answers vary. Deterministic permission rules in a generated `--config` file were not evaluated. They are a possible later least-privilege design. `--permission-mode autonomous --sandbox` fails at every `exec` on this host with `bwrap: Can't mount proc on /newroot/proc: Operation not permitted`.

## 2. The shipped Devin template

In `kankan/adapters_default.json`, the `devin.teamreview` template becomes:

    devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model {model} -p

Only `normal` changes to `dangerous`. The adapter validation in `adapters.load_adapter` stays as it is. Adapter layers keep their precedence, so a user layer that sets `devin.teamreview` keeps its own value. In [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview), "Shipped templates (read-only, …)" is superseded by: read-only through each harness's permission controls for the shipped Claude Code (plan mode, edit tools disallowed) and Codex (read-only sandbox) templates, and through the round's instruction (§3) for Devin. The Devin template joins that list.

## 3. The round's instruction

- **Text.** `messages.TEAMREVIEW_PREAMBLE`, with `{budget}` and `{minutes}`, states the rules of [F§2.2](devin-teamreview_spec_functional.md#2-behaviour) in a few sentences, followed by a blank line. It asks for the findings by the budget. `minutes` is `teamreview_timeout_minutes`. `budget` is `teamreview.budget_minutes(minutes) = max(1, minutes * 2 // 3)`: 10 for 15, 20 for 30 and 1 for 1.
- **Order in `prepare`.** Everything happens under the instance's snapshot lock:
  1. `_bound_card` checks the lease and the live card, as today.
  2. When `--file` is given, read the prompt. `os.stat` must report a regular file (`S_ISREG`). Otherwise, or on any `OSError` from resolving, stating or reading, raise `KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_PROMPT_UNREADABLE)`, naming the path and the reason. Nothing is created and the previous snapshot of the instance stays as it was.
  3. `_snapshot` replaces the snapshot, as today.
  4. Write the combined prompt (below).
  5. `_bound_card` checks again, `skip teamreview in <phase>` is evaluated into `skip_reason`, and `teammates()` builds the commands, as today. Any exception in steps 4–5 removes the new snapshot. Only an `OSError` raised by the combined prompt's write is reported as `TEAMREVIEW_COPY_FAILED`. Other errors are re-raised unchanged.
- **Combined prompt.** The file is `kankan-teamreview-prompt.md` in the snapshot's Git administrative directory, beside the `MARKER` file. That directory is found with `_registration(project, path)`, and a `None` result raises the existing `TEAMREVIEW_REGISTRATION` error. The file holds the encoded preamble followed by the caller's prompt bytes, unchanged. It is opened with `os.open(..., O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW, 0o600)` and written through `os.fdopen(fd, "wb")` in a `with` block, which writes everything and closes the descriptor. It is written even when the round is skipped: it costs one small file and goes with the snapshot.
- **Where it points.** `teammates()` receives the combined file's path in place of the caller's, so `argv` keeps its shape: `["bash", WRAPPER, "<combined prompt>", "--", …]`, the same path for every teammate of the round. `teamreview-run.sh` is unchanged.
- **Without `--file`.** `prepare` passes `prompt_file=None`, and `teammates()` builds bare template commands, as today. A teammate whose template holds either its merged adapter's `full_access` arguments or its harness's shipped `full_access` arguments as a contiguous sequence (the shipped Devin template does; the Claude Code and Codex templates do not) is then skipped, after the not-free check ([own-harness T§1](own-harness_spec_technical.md#1-selecting-the-teammates)) and before the no-command and installed checks. Its note is `messages.TEAMREVIEW_NEEDS_PROMPT`, naming the type. Put the contiguous-sequence test in a helper in `adapters.py` shared with `_check_partner`. `teammates()` stays free of side effects. The test is exact: an override that grants the same access in another spelling (`--permission-mode=dangerous`, a wrapper) is not detected ([F§2.6](devin-teamreview_spec_functional.md#2-behaviour)).
- **Lifetime.** The file sits outside the reviewed tree and outside `git status`. It lives and dies with the snapshot's registration. `git worktree remove --force` deletes the administrative directory with it, and `_remove_snapshot` (task end, instance removal, `reconcile --fix`) and the `destroy` worktree sweep both use it. When a removal is refused (an unrecognized registration), the file stays like the snapshot itself, and kankan never deletes an unrecognized registration.

## 4. Documentation

- `kankan/skills/kankan-teamreview/SKILL.md` is unchanged. Its "disregard edits a teammate makes in the snapshot" still holds for the snapshot. Side effects outside it are covered by the rules of the round and by the user's choice to tick Devin, and the calling agent cannot detect or undo them.

- `docs/adapter-notes.md` (Devin print and permissions): add the evidence of §1 and the reason the team review template uses `dangerous`.
- `docs/user-manual.md` §4.2 (team review): add that kankan gives every teammate the rules of the round and its time budget. Add that for Devin, read-only is an instruction: Devin can do anything the user's account can, including on the user's branches, settings and remotes, and users who do not accept that untick Devin on `Team Review Agents`.
- `docs/developer-manual.md` §3.5 (live run): when the live run includes Devin, check that a Devin teammate's team review line has counts, that its output shows a shell command such as `rg` or `git show` ran with no refusal warning, and that it ended within the limit.
- `aispecs/kanban_requirements.md` is unchanged: no board call or behaviour changes.
- `kankan/VERSION` is incremented.

## 5. Test strategy

Local tests, with no live harness:

- `tests/test_teamreview.py`:
  - **Wrapper test:** the existing test is updated. `argv[2]` is the combined file, found through `teamreview._registration` because Git may suffix the administrative directory's name. Every teammate's `argv` uses that same path. Running `argv` with binary capture prints the snapshot `cwd`, then the preamble (budget 10, limit 15), then the caller's prompt byte for byte. The test prompt has non-ASCII text, CRLF line ends and no final newline. The exit-code and `display` quoting assertions stay.
  - **Budget:** `budget_minutes` gives 10, 20 and 1 for 15, 30 and 1. With `teamreview_timeout_minutes` 30 the preamble shows 20 and 30.
  - **Unreadable prompt:** a missing path, a directory and a FIFO each give `needs_action` with the message. A previous snapshot of the instance is left untouched, and no snapshot is created when there was none.
  - **Lease or `HOLD` change:** the existing recheck test (`test_prepare_rechecks_after_copy_without_holding_project_lock`) also passes `--file`, and the snapshot and the combined file are gone after the refusal.
  - **Write failure:** an `OSError` injected into the combined file's write removes the snapshot and reports `TEAMREVIEW_COPY_FAILED`.
  - **Cleanup:** after `remove_snapshot` the combined file is gone. During the round it is absent from the snapshot tree, and the card worktree's `git status` is clean. A second round replaces the file with the new prompt.
  - **Skipped round:** with `skip teamreview in <phase>` ticked and `--file` given, the result is skipped, the combined file exists until the snapshot is removed, and no `argv` is returned.
  - **Combined file:** it is a regular file with mode `0o600`. An existing file or symlink at its path makes the write fail (`O_EXCL | O_NOFOLLOW`), which removes the snapshot.
  - **Override without `--file`:** a user layer whose `devin.teamreview` contains `--permission-mode dangerous` is skipped with the note, including when a layer overrides `devin.full_access` while keeping the shipped `devin.teamreview`. An override without it is listed.
  - **Without `--file`:** with Devin enabled (`tests.helpers.enable_devin`), `kankan teamreview --json` lists the Codex teammate with its bare template and gives the Devin teammate's `TEAMREVIEW_NEEDS_PROMPT` note. With `--file`, the Devin teammate is listed.
- `tests/test_adapters_v2.py`: the default `devin.teamreview` contains `--permission-mode dangerous` and not `normal`, and a user layer that overrides `devin.teamreview` keeps its value. The shared full-access helper is tested for a contiguous match, a split sequence and an empty `full_access`. `has_shipped_full_access` is tested with `full_access` overridden to empty or custom, with `normal`, with the `--permission-mode=dangerous` spelling and with an unknown harness.
- Live: the [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents) check of §4 covers [F§3](devin-teamreview_spec_functional.md#3-acceptance-tests) test 1. Nothing is added to the automated live suite.
