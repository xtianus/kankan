# Devin teammates that answer — technical specification (not implemented)

Implements [devin-teamreview F§1–§4](devin-teamreview_spec_functional.md). It changes [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview) (the prompt given to the teammates, the shipped Devin template, the "read-only" wording of the shipped templates) and [devin-harness T§1](devin-harness_spec_technical.md#1-evidence) and [T§2](devin-harness_spec_technical.md#2-the-adapter) (the `teamreview` row).

## 1. Evidence

Observed on Devin CLI 3000.17.20 with `swe-2-1-xhigh` on 2026-12-19, in print mode (`-p`, prompt on standard input):

- `--permission-mode normal` auto-approves Devin's built-in read and search tools and read-only Git. It rejects every other `exec` (`rg`, `sed -n`, pipes) and `webfetch` call with `warning: rejected a tool call that requires confirmation`. After the first rejection the front end prints nothing more, and the run reaches the teammate timeout with only its preamble. This was reproduced and matches four earlier team-review logs. With Devin's default model a rejection does not stop the output, so the behaviour depends on the model.
- The same review prompt with `--permission-mode dangerous` printed numbered findings and exited 0 after 437 s.
- Without a budget in the prompt, `swe-2-1-xhigh` in `smart` mode made 67 tool calls and had not answered after 600 s.
- `--permission-mode smart` approved `rm -f` and `git push --force`, so it is no safer than `dangerous`. `--permission-mode autonomous --sandbox` fails at every `exec` on this host with `bwrap: Can't mount proc on /newroot/proc: Operation not permitted`.

## 2. The shipped Devin template

In `kankan/adapters_default.json`, the `devin.teamreview` template becomes:

    devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model {model} -p

Only `normal` changes to `dangerous`. The adapter validation in `adapters.load_adapter` stays as it is: `teamreview` is not required to contain or to exclude `full_access`. Adapter layers keep their precedence, so a user layer that sets `devin.teamreview` keeps its own value. In [skills T§9.1](workflowskills_spec_technical.md#91-kankan-teamreview), "Shipped templates (read-only, …)" becomes "read-only by harness enforcement for Claude Code and Codex, by the round's instruction (§3) for Devin". The Devin template joins that list.

## 3. The round's instruction

- **Text.** `messages.TEAMREVIEW_PREAMBLE`, with `{budget}` and `{minutes}`, states the rules of [F§2.2](devin-teamreview_spec_functional.md#2-behaviour) in a few sentences, followed by a blank line. `minutes` is `teamreview_timeout_minutes`. `budget` is `max(1, minutes * 2 // 3)`: 10 for 15 and 20 for 30.
- **Combined prompt.** When `--file` is given, `teamreview.prepare` reads the caller's prompt file as bytes before it creates the snapshot. Once the snapshot exists, it writes the encoded preamble followed by those bytes to `kankan-teamreview-prompt.md` in the snapshot's Git administrative directory (the directory `_registration` returns, beside the `MARKER` file). The file is opened with `O_CREAT | O_EXCL | O_NOFOLLOW` and mode `0600`.
- **Where it points.** `teammates()` receives the combined file's path in place of the caller's, so `argv` keeps its shape: `["bash", WRAPPER, "<combined prompt>", "--", …]`. `teamreview-run.sh` is unchanged. `teammates()` keeps no side effects, and a call without `prompt_file` is unchanged.
- **Lifetime.** The file lives and dies with the snapshot. It sits outside the reviewed tree and outside `git status`. `git worktree remove --force`, used by `_remove_snapshot` at task end, at instance removal, by `reconcile --fix` and by `destroy`, deletes the administrative directory and the file with it. A new round replaces the snapshot, and with it the file.
- **Errors.** A prompt file that cannot be read (missing, a directory, unreadable) fails `kankan teamreview` with `needs_action` and `messages.TEAMREVIEW_PROMPT_UNREADABLE`, naming the path and the OS error. Before this change the error came only when the wrapper ran. A write failure follows the snapshot's existing `OSError` path: the snapshot is removed and `TEAMREVIEW_COPY_FAILED` is reported.
- **Skipped rounds.** When the round is skipped (`skipped` set), the combined file is still written but no `argv` points to it. It goes with the snapshot.

## 4. Documentation

- `docs/adapter-notes.md` (Devin print and permissions): add the evidence of §1 and the reason the team review template uses `dangerous`.
- `docs/user-manual.md` §4.2 (team review): add that kankan gives every teammate the rules of the round and its time budget, and that for Devin, read-only is an instruction.
- `aispecs/kanban_requirements.md` is unchanged: no board call or behaviour changes.
- `kankan/VERSION` is incremented.

## 5. Test strategy

Local tests, with no live harness:

- `tests/test_teamreview.py`:
  - **Wrapper test:** the existing test is updated. `argv[2]` is the combined file inside the snapshot's administrative directory. Running `argv` prints the snapshot `cwd` followed by the preamble (budget 10, limit 15) and the caller's prompt, unchanged byte for byte, including quotes and non-ASCII text.
  - **Budget:** with `teamreview_timeout_minutes` 30 the preamble shows 20 and 30, and with 1 it shows 1 and 1.
  - **Unreadable prompt:** a missing prompt path and a directory both give `needs_action` with the message and leave no snapshot.
  - **Cleanup:** after `remove_snapshot` the combined file is gone. The card worktree's `git status` is clean, and the file is not in the snapshot tree.
  - **No `--file`:** `teammates()` without `prompt_file` produces the bare template `argv` as before.
- `tests/test_adapters_v2.py`: the default `devin.teamreview` contains `--permission-mode dangerous` and not `normal`, and a user layer that overrides `devin.teamreview` keeps its value.
- Live: [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents) covers a Devin teammate answering ([F§3](devin-teamreview_spec_functional.md#3-acceptance-tests) tests 1–2) when the live run includes Devin. Nothing is added to the automated live suite.
