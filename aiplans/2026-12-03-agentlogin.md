# Plan: expired login and harness prompts (agentlogin)

Specification: [`agentlogin_spec_functional.md`](../aispecs/agentlogin_spec_functional.md) and [`agentlogin_spec_technical.md`](../aispecs/agentlogin_spec_technical.md), built on the logged-out half of [chapter 31](../aispecs/spec_technical.md#3111-logged-out-agent). Scope and the decisions on the open mechanisms: [technical §13](../aispecs/agentlogin_spec_technical.md#13-implementation-scope-and-decisions). Card `bAQBTTIi`.

## Layers

Each layer leaves the suite green.

1. **Adapters, configuration, messages.**
   - `adapters.py`: new fields `logged_out`, `login_expiring`, `login_check_confirms`, `login_command`, `login_url`, `login_user_code`, `login_code_prompt`, `login_files`, `login_restart`, `harness_prompt`, `harness_operation`, with validation of every pattern.
   - `classify()`: the state `harness_prompt` after known dialogs and before trust and limits, `logged_out` between working and ready. A Codex `logged_out` match counts only on its standalone sign-in dialog (`login_check_confirms` false). `expiring()` is matched separately.
   - `adapters_default.json`: the defaults of technical §31.11, §4 and §7.
   - `config.py`: `login_poll_minutes`, `login_attempt_minutes`, `login_probe_seconds`, `harness_ready_seconds`, `ready_settle_seconds`.
   - `messages.py`: the `LOGIN_*` texts, `LOGIN_CARD_DESC` and `HARNESS_QUESTION`.
   - Fixtures: move `tests/fixtures/screens/login/*` up one level and add a harness-prompt screen built from the user's report.
2. **`kankan/login.py`.**
   - The record `agent-login.json` under `agent-login.lock`, with `paused()`.
   - `mark_out`, taken under the project lock, which drains running transitions.
   - `recover`, the no-loop rule, `expiring` and the coordinator election by PID liveness.
3. **Launcher.**
   - The state `logged_out` and its confirmation by a non-blocking login check (`subprocess.Popen` polled, counted in `own_children`).
   - Startup on a login screen without the start deadline.
   - The pause gate in `step()` (both launchers) and the freeze/thaw of the agent tree.
   - Timers moved forward after the pause, and the restart at final recovery (planned restart with the running pair, then `PROMPT` after the settle; a Q&A seat takes up its conversation as after a pair change).
   - Agent commands wait while paused, and `procutil` wakes stopped processes it terminates.
4. **Coordinator and `Login` card.**
   - `login.Coordinator`, run by the elected launcher on every pass:
     - login checks every `login_poll_minutes`;
     - the Codex probe on a changed `login_files` mtime;
     - the card: create on top with members, keep its description, comment on events, archive at the end;
     - command polling (`login`, `code:`, `resume`, admins only, each action ID used once);
     - attempts in `kk-<project>-login-<type>` sessions with an exit-status file;
     - expiry;
     - the advance warning once per type and day, and archiving an hour after it.
   - Board settings: `Login` reserved and never a setting; two `Login` cards are reported.
   - `Instructions` placement leaves a `Login` card above it.
5. **Q&A.** The router's round waits during the pause. `QaLauncher` gets the same gate and `logged_out` state, and restarts through `plan_restart`.
6. **Harness prompts.** A launcher episode `harness`. A ready screen without a signal for `harness_ready_seconds` gets the effects of `ask` (`Question` with cause `harness`, `waiting_human`, comment cursor), or, on a Q&A card, the comment and the end of the turn. The episode is cleared by a signal or the task's end.
7. **Commands.**
   - `status`: pause, logged-out seats, waiting seats, attempts and warnings.
   - `doctor`: a `Login` card without a reason is archived by fixes.
   - `stop` and `destroy`: kill the `kk-<project>-login-*` and `kk-<project>-probe-*` sessions.

## Tests

- **Unit:**
  - classification of the login fixtures and of the harness fixture;
  - the advance warning matches no `logged_out` pattern;
  - the bypass confirmation is not a harness prompt;
  - command parsing on the `Login` card;
  - link and code extraction;
  - record transitions (episode, partial and final recovery, no loop);
  - coordinator election;
  - the card's description;
  - configuration validation.
- **Coordinator with fake Trello and a private tmux server:**
  - the card's life;
  - `login` by an admin and by a normal member;
  - `code:`;
  - success, failure and expiry with a fake login command driven by a file;
  - `resume`;
  - the advance warning;
  - the check recovering a type.
- **Integration (real launchers):**
  - a fake agent that shows a login error after its prompt with a failing fake login check: no label, `Login` card, no claim of any type, prompt sent again after the check passes;
  - the agent that starts logged out;
  - a harness prompt followed by a stop gives `Question`.

## Documentation and release

- User manual: the login pause, the `Login` card, harness questions, the new adapter keys and configuration keys.
- Adapter notes: what is still to observe.
- Technical §20: the observation gates of technical §10.
- `kanban_requirements.md`: C6, C9 and card archiving.
- AGENTS.md: the feature list.
- Knowledge base: a `login.md` topic.
- `kankan/VERSION`.
