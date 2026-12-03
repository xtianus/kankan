# Adapter notes

An *adapter* tells kankan how to drive one type of coding agent (`claude`, `codex`) running in a tmux pane: the command that starts it, the regex patterns that classify its screen (ready, working, usage limit, trust window, known dialogs), and the keys and commands kankan sends (trust answer, new conversation, submit key, whether input may be queued while the agent works). See `kankan/adapters.py` and the user manual, [section 9.7](user-manual.md#97-adapters).

The observations below are the evidence behind the default adapters: the patterns, answers and flags in `kankan/adapters_default.json` were set from them, and the captured screens became the test fixtures that check the screen classification. The *Not verified* section lists what was not observed on a real agent and should be checked when it first happens.

Observations made on 2026-11-08 on the development server with Claude Code 2.1.319 and codex-cli 0.167.0, in a scratch tmux server (120×40). The saved screens are in `tests/fixtures/screens/` (paths and host names sanitized); the defaults are in `kankan/adapters_default.json`.

## Claude Code 2.1.319

- **Trust window:** "Accessing workspace … Quick safety check … ❯ No, exit / Yes, I trust this folder". The cursor starts on *No, exit*; digits do not select. Answer: `Down`, `Enter`.
- **Ready:** the input line starts with `❯` in column 0 (menus indent their `❯`).
- **Working:** a spinner line such as `✶ Proofing… (2s · ↓ 175 tokens · thinking with medium effort)`. This version does **not** print "esc to interrupt"; the default adapter matches the `… (<n>s` shape plus the airesumer busy patterns. When finished the line becomes `✻ Sautéed for 3s · done 7:43 PM` (not working).
- **New conversation:** `/new` is an alias shown as `/clear (new)`; the default sends `/clear` directly.
- **Queueing while working:** documented behaviour of Claude Code (messages typed while it works are queued); `queue_while_working: true`.

## Codex 0.167.0

- **Trust window:** "Folder access … Trust this folder? … › 1. Trust and continue". Digits do not select; the first option is preselected. Answer: `Enter`.
- **Ready:** `› Ask Codex to do anything` with the footer `? for shortcuts`. The same footer stays visible while Codex works, so *working* must take precedence over *ready* (it does, [spec §8.6](../aispecs/spec_technical.md#86-pane-observation-and-writes)).
- **Working:** `• Working (3s • esc to interrupt)`.
- **New conversation:** `/new` opens the dialog "Where should the new conversation run? › 1. Use current Git worktree / 2. Create new Git worktree"; it is a known dialog answered with `Enter` (keeps the seat worktree).
- **Queueing while working:** a message typed and submitted while Codex was working stayed in the composer and was not sent, so `queue_while_working: false`: the launcher waits for *ready* before sending a suspension request.

## Process chain with the real agents

Checked on 2026-11-08 with `kankan up` against a fake Trello board, a scratch repository and a private tmux server:

- Claude Code and Codex both reached *ready* through the kankan chain; the trust window was answered automatically (worktree under the kankan root).
- Ctrl-C typed in the pane reaches Claude Code ("Press Ctrl-C again to exit"); the launcher and the supervisor ignore it. A second Ctrl-C made Claude exit: the launcher released the seat and the tmux session closed.
- `kill -9` of the launcher: the agent (Claude Code, Codex) died through PDEATHSIG; the supervisor started a new launcher in the same pane that recovered the same seat (`seat_recovered`) and started a new agent.
- The installed `codex` is a native binary (no wrapper child process). With an npm wrapper, the native child would be terminated by the pane-session cleanup of the next launcher, not by PDEATHSIG.
- Ctrl-Z was not tried (it would stop the agent, which is the expected job-control behaviour).

## Not verified

- Real usage-limit screens of either agent (no limit was reached); the limit fixtures are synthetic, built from the airesumer patterns. Check them with `kankan adapter check <seat>` the first time a limit happens and add an override if needed.
- The Codex model-switch dialog (fixture built from the airesumer patterns).

## Login checks (`login_check`, used by `kankan doctor`)

- Claude Code 2.1.319: `claude auth status` prints a JSON object with `"loggedIn": true` and exits 0 when logged in, without starting a session.
- Codex CLI 0.167.0: `codex login status` prints `Logged in using ChatGPT` and exits 0 when logged in.
- The logged-out exit codes were not observed; doctor treats any non-zero exit as a warning, never as a blocking error.

## Codex runs commands outside the agent's environment

Observed on 2026-11-09 with codex-cli 0.167.0, in the first live run: `codex` hands shell commands to a shared, long-lived `codex app-server --listen unix:// --managed-daemon` (parent pid 1, started outside kankan). The commands get the daemon's environment: its own `PATH` (`…/codex-path:~/.local/bin:…`) and none of `KANKAN_SEAT`, `KANKAN_SESSION`, `KANKAN_PROJECT`. The agent reported `kankan: command not found` and stopped. kankan now requires `kankan` on the login `PATH` and the agent commands read seat and session from `<worktree git dir>/kankan-agent.json` when the variables are missing. Claude Code runs commands as its own children and inherits the environment.

## Full-access mode

Observed in the live run of 2026-11-09: Codex 0.167.0 with its default sandbox ran `kankan task --json` without network access, then stopped on an approval dialog ("May I let kankan access Trello outside the sandbox…") that kankan does not recognize; after 10 minutes the card got `Error`. kankan therefore starts every agent in full-access mode: `claude --dangerously-skip-permissions`, `codex --dangerously-bypass-approvals-and-sandbox` (both flags checked on Claude Code 2.1.319 and codex-cli 0.167.0). To verify on the next live run: the confirmation Claude Code may show the first time it starts with `--dangerously-skip-permissions` on an account that never accepted bypass mode.

## Model check without context files

Measured on 2026-11-10 with Claude Code 2.1.322 and codex-cli 0.167.0, from an empty temporary directory outside any Git repository, with a user-level `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md` present. Method: the prompt asks the agent whether it was given any `CLAUDE.md`, `AGENTS.md`, memory or user instruction files and to quote the first words of each, or to reply `NONE`; the token counts come from `claude -p --output-format json` (input plus cache tokens) and from the `tokens used` line of `codex exec`.

- **Claude Code:** `claude -p --no-session-persistence --model haiku --effort low` alone loads `~/.claude/CLAUDE.md` and the auto-memory instructions (about 23,700 input tokens). Adding `--setting-sources "" --tools "" --strict-mcp-config --disable-slash-commands --exclude-dynamic-system-prompt-sections` removes `CLAUDE.md` but keeps the auto-memory block (about 3,600). Adding also `--settings '{"autoMemoryEnabled":false}'` (or the variable `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`) removes it: the answer is `NONE`, about 2,800 input tokens. `--bare` would also skip `CLAUDE.md`, but it accepts only API-key authentication (`ANTHROPIC_API_KEY` or `apiKeyHelper`), not the subscription login.
- **Codex:** `codex exec --ephemeral --skip-git-repo-check` loads `~/.codex/AGENTS.md` even from an empty directory, and `--ignore-user-config --ignore-rules -c project_doc_max_bytes=0` does not stop it (about 5,800 tokens either way). With `CODEX_HOME` pointing to a temporary directory that holds only a symlink to `~/.codex/auth.json`, no `AGENTS.md` is loaded: about 2,450 tokens. Codex fills that directory with its state (SQLite files, `models_cache.json`, plugins); the symlink stays a symlink.
- **Codex model catalog:** `$CODEX_HOME/models_cache.json` lists the models (`slug`), their `supported_reasoning_levels` (e.g. `gpt-6-luna`: low…max; `gpt-6.1-sol`: low…ultra), `default_reasoning_level`, `priority` (the picker's order: `gpt-6.1-sol` 1, `gpt-6-astra` 2, …, `gpt-5.6-luna` 9) and `visibility` (`list` or `hide`). `codex debug models` prints the same catalog as JSON (`{"models": […]}`): same models, `priority`, `visibility` and levels, with the same field names plus `base_instructions`; it refreshes the catalog first. `codex debug models --bundled` prints the catalog built into the binary, which differs (it has `gpt-5.5`, not `gpt-reserve`).

## Board settings adapter evidence (2026-11-10)

Installed CLI help: Claude Code 2.1.322 supports `--model`, `--effort`, and the isolated one-shot options recorded above; codex-cli 0.167.0 supports `--model` and `-c model_reasoning_effort="…"`. Interactive starts retain their full-access flags. Both adapters use `/exit`; real confirmation dialogs remain an observation gate.

The [Claude model configuration documentation](https://code.claude.com/docs/en/model-config) lists the fable, opus, sonnet and haiku aliases and low/medium/high/xhigh/max for their current models. The [Codex configuration reference](https://developers.openai.com/codex/config-reference/) documents `model_reasoning_effort` as model-dependent. Codex's installed `debug models` supplied the ordered fallback and the sanitized [0.167.0 catalog fixture](../tests/fixtures/models/codex-0.167.0.json): only slug, visibility, priority and supported_reasoning_levels are retained. No instructions or account details are captured. Catalog order and efforts override the fallback when prepared; explicit local models override the catalog.

## Codex exit and daemon under a subreaper (2026-11-10)

Codex 0.167.0 reached ready in a private tmux server, in an empty temporary work directory, with `CODEX_HOME` pointing to a temporary directory containing only the credential symlink. No model request was submitted. `/exit` ended the CLI with status 0 and no confirmation dialog. The parent enabled `PR_SET_CHILD_SUBREAPER` before launching Codex. Its adopted child was `codex app-server --listen unix:// --analytics-default-enabled --managed-daemon`; the shipped `restart_keep` regular expression matches that command. The isolated daemon was terminated by its own PID after observation and no disposable server was retained.

The marker-gated live Trello suite passed its settings checklist/comment round trip, including board-level and list-level checklists, checked creation, item movement/deletion, comment deletion and list archive/unarchive. A UI-originated tick/untick and Claude's `/exit` behavior were observed later, in the live agents run below. No additional billable model-isolation measurements were made; the previously recorded measurements above remain the evidence for the shipped isolation flags.

Live agents run of 2026-11-15 (`tests/live/agents_e2e.py`, run `ke-1794762085-71d746`; Claude Code 2.1.325 and codex-cli 0.169.0, the versions installed when recorded). Before the agents started, the user unticked and ticked the `review` card's items in the Trello web UI; kankan saw the UI-originated checklist activity, applied it with an "applied: … → …" comment, and every review ran with the new values. Implementation and review used different values for both agent types, so each seat restarted its agent between roles: three restarts per seat, and every old agent, Claude and Codex, ended through `/exit` with no confirmation dialog and no signal (audit event `agent_restart`, `ended: exit_command`).

## Unexpected screens (live agents run of 2026-11-26)

- **Codex 0.172.0 model retirement notice:** after starting with a retiring model (`gpt-5.6-sol`), Codex shows a full-screen dialog a few seconds after first looking ready: "GPT-5.6 Sol retires on December 23, 2026. Switch to GPT-6.2 Sol to continue working in Codex. › 1. Try new model 2. Use existing model". kankan classifies it as unknown, so the seat waited with its prompt unsent and no `Error`. The key `2` alone selects and confirms "Use existing model"; Codex then returns to its prompt. Handling is specified in [the dialogs specification](../aispecs/spec_functional.md#31-unexpected-agent-dialogs-and-logged-out-agents-not-implemented).
- **Claude Code advance login warning:** before its login expires Claude Code prints, at the bottom of its screen, `⚠ Your login expires in 1 day · run /login to renew` (reported by the user); the agent keeps working.
