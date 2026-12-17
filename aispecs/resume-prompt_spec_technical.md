# Resume prompts while waiting for the user — technical specification (not implemented)

Implements [resume-prompt F](resume-prompt_spec_functional.md). Changes [workflow T§20.3](workflow_spec_technical.md#203-forwarding-comments) (the working screen of a `waitinguser` instance), [agents T§5.3](workflowagents_spec_technical.md#53-signals-and-states), [agents T§5.4](workflowagents_spec_technical.md#54-screen-classification), [agents T§5.8](workflowagents_spec_technical.md#58-usage-limits) and [skills T§4.1](workflowskills_spec_technical.md#41-kankan-workflow).

## 1. The resume word

**Implements F§2.** `forward.RESUME_PROMPT = "resume"`, the text `airesumer.sh` sends (its `RESUME_TEXT`) and the word of the user manual. A submitted prompt is a resume prompt when its text, stripped, equals it with `str.casefold`. The word is a constant, not a setting: kankan does not configure `airesumer.sh`.

## 2. Reading the submitted prompt from the screen

**Implements F§4.** A new `adapters.last_submitted_prompt(adapter, text) -> Optional[str]` returns the text of the agent's last submitted prompt on a captured screen: the lines matching `prompt_line` are found; the bottom-most one is the composer (empty, a placeholder such as Codex's `› Ask Codex to do anything`, or text typed ahead) and is skipped; the next one up is the echo of the last submitted prompt, returned with the match of the `prompt_line` pattern removed and stripped. With fewer than two matches it returns `None`. Only the first line of the echo is read: a pasted multi-line prompt (a forwarded comment) never equals the one-word resume prompt.

Both harnesses echo a submitted prompt with the marker of their input line (`❯` for Claude Code, `›` for Codex), which is what the existing `*_limit_resumed*` fixtures assume; those fixtures are synthetic ([adapter notes](../docs/adapter-notes.md)). The live release check confirms the echo on a real screen with `kankan adapter check` the first time; until then the client-input rule of §3 covers a screen whose echo the function cannot read.

## 3. The working screen of a waiting instance

**Implements F§4.** In `forward.step`, the branch "an answer typed in the terminal" (`cls.state == "working"` after `launcher.waiting_saw_ready`) first calls a new `forward.resume_not_answer(launcher, cls) -> Optional[str]`, which returns the reason the turn is not an answer, or `None`:

- `resume_prompt`: `last_submitted_prompt(adapter, launcher.last_screen)` is a resume prompt (§1);
- `no_client_input`: no client attached to the session typed after the instance entered the wait, read with the `client_activity` check `approvalwait._client_input_since` uses, which moves to the launcher as `Launcher.client_input_since(wall)` and is shared by both modules. `tmux send-keys`, which `airesumer.sh` uses, updates no client's activity.

The wall time the wait began is `Launcher.waiting_since_wall`, set by `set_state` whenever the state becomes `waiting_human` (an explicit signal, the approval-wait recovery, the restore after a usage limit or a login, a question card's wait) and kept in memory only: after a launcher restart it is the time the recovered instance entered the wait, which can only turn an earlier typed answer into `no_client_input`, the safe side.

With a reason, the launcher logs `resume_not_answer` (`card`, `task`, `reason`), sets `waiting_saw_ready` to false (the next ready screen arms the check again) and `ready_since` to `None`, and changes nothing else: no label cleared, no `RESUMED` comment, state still `waiting_human`, prefix unchanged, cursors and `pending_forward` untouched. Without a reason the existing behaviour stays (labels cleared, `RESUMED` comment, `working`). The check runs after `approvalwait.reverted`, which keeps its precedence for a recovered approval wait.

Because the instance stays `waiting_human`, the inactivity rule ([agents T§5.10](workflowagents_spec_technical.md#510-inactivity)) does not apply to the resume turn, and comments that arrive meanwhile are delivered by the existing pending-forward path once the screen is ready (F§5 test 9). The resume turn's prompt-cache report updates the expiry as any turn does; the expiry note of the earlier waiting comment is not rewritten.

## 4. Usage limits

**Implements F§4, last paragraph.** `track_limit` is unchanged: a stale limit ends `limited` and restores `prev_state`, `waiting_human` included, through `set_state`, which sets `waiting_since_wall` (§3). The working screen that follows the resume then goes through §3. A limit that arrived before the waiting signal was consumed restores `working`; the signal is consumed afterwards and `waiting_saw_ready` starts false as today, so the turn the agent finishes is not mistaken for an answer.

## 5. Skills

**Implements F§3.** In [kankan-workflow](../kankan/skills/kankan-workflow/SKILL.md), a new bullet under "Progress and trouble": a prompt that is only `resume` comes from a resumer after a usage limit or an error, or from the user doing the same by hand; it is never an answer (no reply, acceptance, refusal or silence). Go on with the interrupted turn if there is one, finishing it without treating the word as an answer; when you were already waiting for the user (after `ask`, `fail`, a hand-over waiting for acceptance, `wait`, or a question card's answer), end the turn with one line saying you still wait, with no command; with no card, do nothing.

In [kankan-analysis](../kankan/skills/kankan-analysis/SKILL.md) step 3 and [kankan-implementation](../kankan/skills/kankan-implementation/SKILL.md) step 1, "Resumed at an approval step with nothing to reply, run `kankan wait --json`" becomes "Given the task again at an approval step with nothing to reply (a new conversation or the task prompt, not a resume prompt), run `kankan wait --json`", so the two rules do not compete. The skills' functional summary ([skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow)) is consolidated only when the user asks.

## 6. Documentation

The [user manual](../docs/user-manual.md), next to the usage-limit paragraph and the answers typed in the terminal, says that `resume` typed into a waiting agent is not an answer and that the card keeps waiting. The [knowledge base](../aiknowledge/workflow.md) records how a waiting instance tells a resume prompt from a terminal answer.

## 7. Test strategy

- **Unit** ([test_adapters_v2.py](../tests/test_adapters_v2.py)): `last_submitted_prompt` on the `working__*_limit_resumed_working.txt` fixtures returns `resume` for both harnesses; on new synthetic fixtures `working__claude_resume_while_waiting.txt` and `working__codex_resume_while_waiting.txt` (a waiting agent's last reply, then `resume`, then the working indicator, no limit message) it returns `resume`; on a working screen after a forwarded paste it returns the paste's first line; with a single prompt line it returns `None`. [test_fixtures.py](../tests/test_fixtures.py) classifies the new fixtures `working`.
- **Launcher** (fake board, fake tmux with settable `client_activity`; [test_resume_prompt.py](../tests/test_resume_prompt.py), new): F§5 tests 1 and 2 (`resume` with no client activity, and with client activity after the wait), 3 (another prompt with client activity: today's path), 4 (approval wait: item unticked, no hand-over, a later tick and a later comment still handled), 5 (limit after the `ask` signal and before the turn ended, then the resumed screen), 6 (limit before any signal: `working` restored, no `resume_not_answer` log), 7 (question card), 8 (`fail`) and 9 (a comment posted during the resume turn forwarded at the next ready screen). Each asserts labels, comments, the derived state and the audit log.
- **Regression**: the `terminal` case of [test_approval_wait.py](../tests/test_approval_wait.py) sets client activity after the wait so it keeps exercising the terminal-answer path; [test_skill_texts.py](../tests/test_skill_texts.py) and [test_skill_files.py](../tests/test_skill_files.py) pin the new skill sentences; [test_acceptance_index.py](../tests/test_acceptance_index.py) traces F§5 to its tests.
- **Live** (agents on the test board, [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents)): F§5 test 1 with `tmux send-keys -t <session> resume Enter` for both harnesses, capturing the screen once to confirm the echo of §2.
