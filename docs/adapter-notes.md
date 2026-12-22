# Adapter notes

An *adapter* tells kankan how to drive one type of coding agent (`claude`, `codex`, `devin`): the interactive agent in a tmux pane (how to start it, classify its screen, read any status channel and send keys and commands) and the non-interactive command templates used for model checks, team review and partners. See `kankan/adapters.py` and the user manual, [adapters and polling](user-manual.md#95-adapters-and-polling).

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
- **Ready:** `› Ask Codex to do anything` with the footer `? for shortcuts`. The same footer stays visible while Codex works, so *working* must take precedence over *ready* (it does, [agents T§5.4](../aispecs/workflowagents_spec_technical.md#54-screen-classification)).
- **Working:** `• Working (3s • esc to interrupt)`.
- **New conversation:** `/new` opens the dialog "Where should the new conversation run? › 1. Use current Git worktree / 2. Create new Git worktree"; it is a known dialog answered with `Enter` (keeps the seat worktree).
- **Queueing while working:** a message typed and submitted while Codex was working stayed in the composer and was not sent, so `queue_while_working: false`: the launcher waits for *ready* before sending a suspension request.

## Devin 3000.17.20

Observed on 2026-12-17 with `devin 3000.17.20 (5f23852263c1)`; see [devin-harness T§1](../aispecs/devin-harness_spec_technical.md#1-evidence).

- **Catalog:** `devin models list --format json` returns `families`, each with `family_label`, `slug`, `aliases` and `variants`; variants have `model_uid`, `label`, `cost_tier`, `cost_summary` and token limits. The catalog has 59 families and 1,375 models, including 1,030 fusion models; 12 models are `Free`, all single SWE models. Use only `cost_tier` for cost, never the text output: a paid fusion can show its free sidekick as `Free]`. One model lacks `cost_tier`; the command takes about 1 second and needs credentials.
- **Print and permissions:** `devin -p` reads a prompt on standard input, prints the answer and exits 0. `--permission-mode normal` rejects tool calls requiring confirmation; `--permission-mode dangerous` approves them.
- **Workspace trust and process:** `--respect-workspace-trust false` permits print mode in an untrusted workspace. `--process-model in-process` avoids the shared daemon, so the agent inherits the command's environment and dies with it.
- **Private-home model check:** With `HOME` set to a temporary directory containing only a link at `.local/share/devin/credentials.toml` to the user's credentials, Devin answers without reading the user's instruction files. `Reply OK` with `swe-2-1-low` took about 4 seconds and 12,544 input / 32 output tokens, measured with `--export`.
- **Login:** `devin auth status` prints `Logged in (via Devin)` and the credentials path, exiting 0. Logged out it prints `Not logged in.`, the credentials path and `Run devin auth login to authenticate.`, also exiting 0 (observed on 2026-12-18 with an empty `HOME`), so kankan's login check greps the output instead of reading the exit status. The interactive program then starts on a `How would you like to log in?` menu (browser, pasted token, Windsurf for Enterprise); `tests/fixtures/screens/logged_out__devin_login_method.txt` is that screen.
- **Ready and working:** Ready shows `❭ Ask Devin to build features, fix bugs, or work on your code` and a `<model label> · bypass` footer. Working shows `Thinking · 1s (esc twice to interrupt)` and `❭ Guide Devin while it works`; messages queue while working. A usage banner such as `Pro · 100% remaining (resets in 9h 24m)` is always present.
- **Conversation and input:** One `Enter` sent immediately after typed text was ignored. Observed on 2026-12-18 in a 160×45 tmux pane with `swe-2-1-medium` (free): a bracketed paste (`tmux paste-buffer -p`) followed at once by `Enter` submits on a ready screen. During the first second after the start the footer says `Starting session…` above the same composer: a paste then stays in the composer and its `Enter` is lost, and a later paste submits both texts joined; kankan's first write waits `ready_settle_seconds` (10 s by default) of ready screen. The submitted prompt is echoed on a line starting with `│ ` above the reply, and a summary of it appears in the composer's upper rule. Tool calls show as `✓ <summary>`. While `/clear` is typed a completion list opens below the composer; `Enter` runs it, printing `✓ New session` and the start screen. `/exit` ends the program at once. The interactive program reads the user's instruction files. `ready__devin_composer.txt` and `working__devin_thinking.txt` are captures of that run.
- **Skills:** User skills live in `~/.config/devin/skills`, one folder per skill.
- **Not observed:** Usage-limit and quota screens and the prompt-cache lifetime.

## Devin paste and submit (2026-12-20)

With Devin `3000.17.20 (5f23852263c1)`, the bench run used scratch directories and independent tmux servers with no attached client. It used the free `swe-2-1-medium` model and the reported `fusion-gemini-4-neon-medium-sidekick-swe-2-1-medium` model. For each model and pane size, a fresh agent reached the empty composer with no `Starting session…` footer, then waited 11 seconds before its first paste. Each trial loaded a buffer, applied bracketed paste via `paste-buffer -d -p`, and sent Enter after the configured pause (zero means no deliberate delay). The prompts were short, one or three lines long, uniquely marked and asked for an `OK` reply without tools. Later trials ran once the composer showed ready again. A submission was counted when the marked `│` echo appeared within three seconds.

| Model | Pane | Immediate submit | 50 ms | 250 ms |
| --- | --- | ---: | ---: | ---: |
| Free SWE-2.1 Medium | 160×45 | 3/4 | 2/2 | 2/2 |
| Free SWE-2.1 Medium | 80×24 | 2/4 | 2/2 | 2/2 |
| Fusion Gemini 4 Neon / SWE-2.1 Medium | 160×45 | 4/4 | 2/2 | 2/2 |
| Fusion Gemini 4 Neon / SWE-2.1 Medium | 80×24 | 3/4 | 2/2 | 2/2 |

The four missed submits left the marked prompt on Devin's `❭` composer row with no submitted echo or startup footer. Two were first prompts (both three lines, both 80×24). The others were later prompts on the free model, one single-line at 160×45 and one three-line at 80×24. In all four, one later Enter without another paste produced the submitted echo. A separate control on the free model at 160×45 deliberately omitted the first Enter. The three-line text stayed in the composer, and an Enter sent alone produced the echo.

The run confirms that a missed Enter can occur after startup and during an existing session. The trial order and the limited sample do not establish the effects of pane size, model or line count, the cause of the missed Enter, or the minimum reliable delay.

## Devin candidate submission (2026-12-21)

The disposable Trello board and clone used kankan 0.2.118, Devin `3000.17.27 (42de450d5a72)`, and the free `swe-2-1-medium` model at 200×50. The dispatcher identity and the agent's CLI wrapper both reported the candidate version. The first Devin login shell picked up the development CLI through its shell startup files. A scratch `BASH_ENV` put the candidate wrapper first on PATH in that shell, and the disposable instance was restarted.

The fresh pane showed one submitted echo of `Run the current kankan task (kankan-implementation skill).` and one of the unique forwarded member reply. Devin ran `kankan task --json`, posted the scratch question via `kankan ask`, and waited for the reply. The board recorded one forward acknowledgement and one Devin comment with the agreed confirmation marker. The successful run recorded two deliveries and zero submit retries. The scripted Devin tests cover the forced retry cases.

The 0.2.119 review fixes were checked in a separate 160×40 pane with the free `swe-2-1-medium` model. A one-line prompt and a two-line prompt each matched their draft and produced one fresh transcript echo after a single Enter. This pane check used no Trello board.

The 0.2.120 check used the same Devin build, model and pane size. The candidate's tmux paste and 50 ms delay produced a fresh attributable echo for each of two prompts, including a two-line second prompt. The earlier prompt did not match the second capture's baseline. Neither submission needed a retry. This check used a private tmux server and no Trello board.

The 0.2.121 check on commit `cc394e5` used Devin 3000.17.27 and the free `swe-2-1-medium` model in a private 160×40 pane. A one-line prompt and a two-line prompt each produced a fresh attributable echo without a retry. The captured 80-column transcript is covered by a regression that rejects both interpretations of an ambiguous line break.

## Codex 0.173.0 startup and status

Observed in tmux 3.4 on 2026-12-03. The loading splash shows `? for shortcuts` under the composer and can drop input submitted during startup. The full interface appears after two to four seconds and shows `← for agents · ? for shortcuts`. The shipped adapter uses the full hint as its *ready* pattern. A mouse selection in an attached tmux client (tmux `mouse on`) replaces the hint with `^c copy · enter copy & follow · esc clear` until the next key typed, which clears the selection and is taken as input; observed with Codex 0.177.4 on 2026-12-15, the adapter also accepts this footer as *ready*. Working and usage-limit patterns take precedence when the hint stays visible.

Codex writes OSC 7501 program-status sequences to the terminal. The value in `state=<value>:app=codex` is `idle` when the interface opens, `working` when a prompt is taken and `done` at the end of a turn. Codex 0.174 also reports `blocked` for dialogs that need input. Startup work can briefly switch `idle` to `working` and back before the agent settles. On exit Codex sends `state=clear`. tmux consumes OSC sequences in the rendered screen. kankan reads them through a temporary pane pipe during startup and prompt confirmation. [agents T§5.5](../aispecs/workflowagents_spec_technical.md#55-writes-and-confirmed-delivery), status channel

Codex states only changes. In 0.174, `/new` after a turn states `idle` (from `done`), and answering the location dialog states nothing; a `/new` sent to an idle agent states nothing at all. Codex 0.173 stated `working` then `idle` after the dialog; 0.174 does not, although it starts the new conversation (observed on seat `codex-1` and in a scratch session on 2026-12-05). The adapter therefore confirms only the prompt (`confirm: {"prompt": ["busy"]}`); see [developer manual §2.1](developer-manual.md#21-status-channel-osc-7501-what-it-can-and-cannot-tell).

## Process chain with the real agents

Checked on 2026-11-08 with `kankan up` against a fake Trello board, a scratch repository and a private tmux server:

- Claude Code and Codex both reached *ready* through the kankan chain; the trust window was answered automatically (worktree under the kankan root).
- Ctrl-C typed in the pane reaches Claude Code ("Press Ctrl-C again to exit"); the launcher and the supervisor ignore it. A second Ctrl-C made Claude exit: the launcher released the seat and the tmux session closed.
- `kill -9` of the launcher: the agent (Claude Code, Codex) died through PDEATHSIG; the supervisor started a new launcher in the same pane that recovered the same seat (`seat_recovered`) and started a new agent.
- The installed `codex` is a native binary (no wrapper child process). With an npm wrapper, the native child would be terminated by the pane-session cleanup of the next launcher, not by PDEATHSIG.
- Ctrl-Z was not tried (it would stop the agent, which is the expected job-control behaviour).

## Not verified

- Real Claude Code usage-limit screens: none has been captured, so its limit fixtures (`limit__claude_*.txt`) are synthetic, built from the airesumer patterns. Codex has one real capture (`limit__codex_limit_padded_composer.txt`, see [below](#codex-usage-limit-under-a-padded-composer-2026-12-13)); its other limit fixtures are synthetic. Check a new limit screen with `kankan adapter check <seat>` the first time it happens and add an override if needed, keeping in mind that the limit wording must start its line (see [Limit sentences in the agent's reply](#limit-sentences-in-the-agents-reply-2026-12-15)).
- The screens after a resumed limit (`ready__*_limit_resumed.txt`, `working__*_limit_resumed_working.txt`, `limit__*_limit_after_resume.txt`) are synthetic too, like `working__*_resume_while_waiting.txt` (a waiting agent that quotes a limit line in a tool output and then gets `resume`): they assume that both agents echo a submitted message with the same marker as their input line (`❯` for Claude Code, as in the working fixture; `›` for Codex, as in the limit fixture), which is what the `prompt_line` patterns match. On 2026-12-04 `codex-1` stayed `limited` after `airesumer.sh` resumed it because its old limit message was still in the last 30 lines; the pane was not captured.
- The Codex model-switch dialog (fixture built from the airesumer patterns).
- The Claude Code limit menu row `❯ 1. Stop and wait for limit to reset` alone is no limit since the line rule (the `1.` ends the prefix's words); a screen with the limit message above it still is. Whether Claude Code ever shows the menu without the message is unknown until a real limit screen is captured.

## Model check outputs (`model_rejected`, `limit_causes`, `login_check_out`)

Observed with Claude Code 2.1.348 and the shipped `model_check` template:

- Unknown model: exit 1 with `There's an issue with the selected model (<model>). It may not exist or you may not have access to it. Run --model to pick a different model.` It is preceded by `Claude Code doesn't recognize the model "<model>", so it assumes a context window of 1m tokens…`, a warning that gateway model ids also get: it is no rejection.
- Unknown effort: exit 0 and the answer, after `Warning: Unknown --effort value '<effort>' — ignoring it and using the default effort. Valid values: low, medium, high, xhigh, max.` The selection does not take effect, so it counts as a rejection.
- Usage limit (15 Dec 2026, copied onto the setting cards): `You've hit your monthly spend limit · raise it at https://claude.ai/settings/usage?from=cc_cli_limit_message · your 5-hour limit resets 12:10am (Europe/Rome)`, after an advance warning `Warning: this sign-in ends between 2026-12-22 and 2026-12-25 (in 7 days at the earliest). … Run claude auth login before then…`. The reset on that line belongs to the 5-hour limit, not the monthly one. `claude auth status` reported logged in.
- `claude auth status` prints `"loggedIn": false` and exits 1 when logged out (see below); a failed exit without it does not confirm a logout.
- Codex CLI 0.178.0 (observed on 2026-12-17 with the shipped `model_check` template; all failures exit 1, and `codex login status` reads only the local credentials):
  - Usage limit: `ERROR: You’ve hit your usage limit. Upgrade to Pro (…), visit … or try again at Dec 19th, 2026 9:01 AM.`, printed twice. It is a usage limit with a reset, not a rejection.
  - Unknown model: `warning: Model metadata for `<model>` not found. …`, then `ERROR: The '<model>' model is not supported when using Codex with a ChatGPT account.`, printed twice. The metadata warning alone is no rejection; the `ERROR:` line, which names the model, is.
  - Logged out (empty `CODEX_HOME`): `Error: Not logged in. Run `codex login` or set CODEX_API_KEY.`
  - `codex login status` when logged out: `Not logged in`.

## Login checks (`login_check`, used by `kankan doctor`)

- Claude Code 2.1.319: `claude auth status` prints a JSON object with `"loggedIn": true` and exits 0 when logged in, without starting a session.
- Codex CLI 0.167.0: `codex login status` prints `Logged in using ChatGPT` and exits 0 when logged in.
- Logged out (observed on 2026-12-03 with Claude Code 2.1.335 and codex-cli 0.173.0, see [Logged-out and expired login screens](#logged-out-and-expired-login-screens-2026-12-03)): `claude auth status` prints `"loggedIn": false` and exits 1; `codex login status` prints `Not logged in` and exits 1. Both checks read only the local credentials and never ask the server: a rejected or expired token still reports logged in until the CLI itself discards it. Doctor treats any non-zero exit as a warning, never as a blocking error.

## Codex runs commands outside the agent's environment

Observed on 2026-11-09 with codex-cli 0.167.0, in the first live run: `codex` hands shell commands to a shared, long-lived `codex app-server --listen unix:// --managed-daemon` (parent pid 1, started outside kankan). The commands get the daemon's environment: its own `PATH` (`…/codex-path:~/.local/bin:…`) and none of `KANKAN_SEAT`, `KANKAN_SESSION`, `KANKAN_PROJECT`. The agent reported `kankan: command not found` and stopped. kankan now requires `kankan` on the login `PATH` and the agent commands read seat and session from `<worktree git dir>/kankan-agent.json` when the variables are missing. Claude Code runs commands as its own children and inherits the environment.

## Full-access mode

Observed in the live run of 2026-11-09: Codex 0.167.0 with its default sandbox ran `kankan task --json` without network access, then stopped on an approval dialog ("May I let kankan access Trello outside the sandbox…") that kankan does not recognize; after 10 minutes the card got `Error`. kankan therefore starts every agent in full-access mode: `claude --dangerously-skip-permissions`, `codex --dangerously-bypass-approvals-and-sandbox` (both flags checked on Claude Code 2.1.319 and codex-cli 0.167.0). Claude Code shows a confirmation the first time it starts with `--dangerously-skip-permissions` on a configuration that never accepted bypass mode (observed on 2026-12-03, see [Logged-out and expired login screens](#logged-out-and-expired-login-screens-2026-12-03)).

## Model check without context files

Measured on 2026-11-10 with Claude Code 2.1.322 and codex-cli 0.167.0, from an empty temporary directory outside any Git repository, with a user-level `~/.claude/CLAUDE.md` and `~/.codex/AGENTS.md` present. Method: the prompt asks the agent whether it was given any `CLAUDE.md`, `AGENTS.md`, memory or user instruction files and to quote the first words of each, or to reply `NONE`; the token counts come from `claude -p --output-format json` (input plus cache tokens) and from the `tokens used` line of `codex exec`.

- **Claude Code:** `claude -p --no-session-persistence --model haiku --effort low` alone loads `~/.claude/CLAUDE.md` and the auto-memory instructions (about 23,700 input tokens). Adding `--setting-sources "" --tools "" --strict-mcp-config --disable-slash-commands --exclude-dynamic-system-prompt-sections` removes `CLAUDE.md` but keeps the auto-memory block (about 3,600). Adding also `--settings '{"autoMemoryEnabled":false}'` (or the variable `CLAUDE_CODE_DISABLE_AUTO_MEMORY=1`) removes it: the answer is `NONE`, about 2,800 input tokens. `--bare` would also skip `CLAUDE.md`, but it accepts only API-key authentication (`ANTHROPIC_API_KEY` or `apiKeyHelper`), not the subscription login.
- **Codex:** `codex exec --ephemeral --skip-git-repo-check` loads `~/.codex/AGENTS.md` even from an empty directory, and `--ignore-user-config --ignore-rules -c project_doc_max_bytes=0` does not stop it (about 5,800 tokens either way). With `CODEX_HOME` pointing to a temporary directory that holds only a symlink to `~/.codex/auth.json`, no `AGENTS.md` is loaded: about 2,450 tokens. Codex fills that directory with its state (SQLite files, `models_cache.json`, plugins); the symlink stays a symlink.
- **Codex model catalog:** `$CODEX_HOME/models_cache.json` lists the models (`slug`), their `supported_reasoning_levels` (e.g. `gpt-6-luna`: low…max; `gpt-6.1-sol`: low…ultra), `default_reasoning_level`, `priority` (the picker's order: `gpt-6.1-sol` 1, `gpt-6-astra` 2, …, `gpt-5.6-luna` 9) and `visibility` (`list` or `hide`). `codex debug models` prints the same catalog as JSON (`{"models": […]}`): same models, `priority`, `visibility` and levels, with the same field names plus `base_instructions`; it refreshes the catalog first. `codex debug models --bundled` prints the catalog built into the binary, which differs (it has `gpt-5.5`, not `gpt-reserve`).

## Board settings adapter evidence (2026-11-10)

Installed CLI help: Claude Code 2.1.322 supports `--model`, `--effort`, and the isolated one-shot options recorded above; codex-cli 0.167.0 supports `--model` and `-c model_reasoning_effort="…"`. Interactive starts retain their full-access flags. Both adapters use `/exit`; real confirmation dialogs remain an observation gate.

The [Claude model configuration documentation](https://code.claude.com/docs/en/model-config) lists the fable, opus, sonnet and haiku aliases and low/medium/high/xhigh/max for their current models. The [Codex configuration reference](https://developers.openai.com/codex/config-reference/) documents `model_reasoning_effort` as model-dependent. Codex's installed `debug models` supplied the ordered fallback and the sanitized [0.167.0 catalog fixture](../tests/fixtures/models/codex-0.167.0.json): only slug, visibility, priority and supported_reasoning_levels are retained. No instructions or account details are captured. Catalog order and efforts override the fallback when prepared; explicit local models override the catalog.

## Team review and model-check CLI flags (2026-12-08)

- `claude --help` on Claude Code 2.1.339 lists the team review options `-p`, `--no-session-persistence`, `--model`, `--effort`, `--permission-mode plan` and `--disallowedTools`. It describes print mode as suitable for pipes and accepts comma-separated tool names such as `Edit,Write,NotebookEdit`. The model check uses the shared print, model and effort flags plus `--setting-sources`, `--settings`, `--tools`, `--strict-mcp-config`, `--disable-slash-commands` and `--exclude-dynamic-system-prompt-sections`, all listed by this help.
- `codex exec --help` on Codex CLI 0.174.0 lists `--ephemeral`, `--sandbox read-only`, `--skip-git-repo-check`, `--color never`, `--model`, `-c key=value` and `-` for a prompt on stdin. The model check uses the shared ephemeral, repository, model and config flags with a positional prompt. Help mentions `model_reasoning_effort` and documents the generic config override syntax. Confirmation that `skills.bundled.enabled=false` has the intended runtime effect and that the harnesses complete team reviews belongs to the manual release check.

## Codex exit and daemon under a subreaper (2026-11-10)

Codex 0.167.0 reached ready in a private tmux server, in an empty temporary work directory, with `CODEX_HOME` pointing to a temporary directory containing only the credential symlink. No model request was submitted. `/exit` ended the CLI with status 0 and no confirmation dialog. The parent enabled `PR_SET_CHILD_SUBREAPER` before launching Codex. Its adopted child was `codex app-server --listen unix:// --analytics-default-enabled --managed-daemon`; the shipped `restart_keep` regular expression matches that command. The isolated daemon was terminated by its own PID after observation and no disposable server was retained.

The marker-gated live Trello suite passed its settings checklist/comment round trip, including board-level and list-level checklists, checked creation, item movement/deletion, comment deletion and list archive/unarchive. A UI-originated tick/untick and Claude's `/exit` behavior were observed later, in the live agents run below. No additional billable model-isolation measurements were made; the previously recorded measurements above remain the evidence for the shipped isolation flags.

Live agents run of 2026-11-15 (`tests/live/agents_e2e.py`, run `ke-1794762085-71d746`; Claude Code 2.1.325 and codex-cli 0.169.0, the versions installed when recorded). Before the agents started, the user unticked and ticked the `review` card's items in the Trello web UI; kankan saw the UI-originated checklist activity, applied it with an "applied: … → …" comment, and every review ran with the new values. Implementation and review used different values for both agent types, so each seat restarted its agent between roles: three restarts per seat, and every old agent, Claude and Codex, ended through `/exit` with no confirmation dialog and no signal (audit event `agent_restart`, `ended: exit_command`).

## Unexpected screens (live agents run of 2026-11-26)

- **Codex 0.172.0 model retirement notice:** after starting with a retiring model (`gpt-5.6-sol`), Codex shows a full-screen dialog a few seconds after first looking ready: "GPT-5.6 Sol retires on December 23, 2026. Switch to GPT-6.2 Sol to continue working in Codex. › 1. Try new model 2. Use existing model". kankan classifies it as unknown, so the seat waited with its prompt unsent and no `Error`. The key `2` alone selects and confirms "Use existing model"; Codex then returns to its prompt. Handling is specified in [the historical dialogs specification](https://github.com/xtianus/kankan/blob/fe91c0aaec239996f7a49a49daecb589f7180e29/aispecs/spec_technical.md#31-unexpected-agent-dialogs-and-logged-out-agents-not-implemented). The [current matching rules](../aispecs/workflowagents_spec_technical.md#54-screen-classification) treat the retirement notice as a known dialog.
- **Claude Code advance login warning:** before its login expires Claude Code prints, at the bottom of its screen, `⚠ Your login expires in 1 day · run /login to renew` (reported by the user); the agent keeps working.

## Logged-out and expired login screens (2026-12-03)

Observed with Claude Code 2.1.335 and codex-cli 0.173.0 for the logged-out agents of [the historical login detection design](https://github.com/xtianus/kankan/blob/fe91c0aaec239996f7a49a49daecb589f7180e29/aispecs/spec_technical.md#3111-logged-out-agent). The real login was never touched (logging out would have stopped every seat of the type, this one included): each CLI ran in a private tmux server (120×40), with its full-access start command, a clean environment (`env -i` with only `HOME`, `PATH`, `TERM`, `LANG`) and a temporary configuration home (`CLAUDE_CONFIG_DIR`, `CODEX_HOME`). Three cases: an empty home (never logged in); a home with no credentials but the onboarding done (what `/logout` leaves); a home with fabricated credentials whose tokens are garbage, either with a past expiry or with a future one (a token the server rejects, as after a revocation). No real token was copied, so the server always refused the refresh: this simulates an expiry whose refresh fails; a real server-side expiry has not been observed. The sanitized screens are in `tests/fixtures/screens/`, read by the classification test: file names start with the state that [technical §31.11](https://github.com/xtianus/kankan/blob/fe91c0aaec239996f7a49a49daecb589f7180e29/aispecs/spec_technical.md#3111-logged-out-agent) expects.

**Claude Code 2.1.335**
- Empty home: the first-run onboarding (theme picker), then `Select login method:` with `❯ 1. Claude account with subscription …`. An established user never sees it.
- No credentials, or an expired token whose refresh fails: after the trust window the agent shows its normal prompt `❯`; the only sign is the right end of the footer, `Not logged in · run /login`. kankan classifies this screen as *ready* today and would send its prompt.
- After a prompt: `⎿  Not logged in · Please run /login` (no credentials) or `● Login expired · Please run /login` (expired token whose refresh fails, and also a future-dated token that the server rejects); the input line becomes the placeholder `❯ Once fixed, resend your message`. Classified *ready* today.
- A rejected but not yet expired token looks logged in at start (header `Claude Max`, no footer warning) until the first prompt.
- After a failure Claude Code rewrites its credentials file, and `claude auth status` then reports logged out (exit 1); before the agent runs, the same fabricated file reports `"loggedIn": true`. `claude auth status` also has a `loginExpiresAt` field (`null` when logged out).
- None of the observed texts contains `OAuth token has expired` or `Invalid API key`; `please run /login`, `not logged in` and `login expired` match them, and none matches the advance warning `⚠ Your login expires in 1 day · run /login to renew`.
- Also seen on a home that never accepted bypass mode: after the trust window, the dialog `WARNING: Claude Code running in Bypass Permissions mode … ❯ No, exit / Yes, I accept` (fixture `unknown__claude_bypass_confirm.txt`); the cursor starts on *No, exit*, `Down`, `Enter` accepts. kankan classifies it as unknown.

**Codex 0.173.0**
- Empty home: `Welcome to Codex … Choose how you want to use Codex. > 1. Sign in with ChatGPT / 2. Sign in with Device Code / 3. Sign in another way … Press enter to continue` (the trust window does not come first).
- Expired token whose refresh fails: the normal prompt `› Ask Codex to do anything` with `? for shortcuts` for about 10 seconds, then the same sign-in screen, with no message about the expiry. During those seconds kankan sees *ready* and may send its prompt; the `Enter` of a prompt that reaches the sign-in screen selects *Sign in with ChatGPT* and opens `Finish signing in via your browser … Press esc to cancel`, which listens on `127.0.0.1:1455` (a second Codex doing the same would find the port taken).
- `auth.json` is left as it was, so `codex login status` keeps printing `Logged in using ChatGPT` with exit 0 while the agent shows the sign-in screen: for Codex the login check cannot confirm a logout.
- Like for the model checks, each isolated `CODEX_HOME` starts its own `codex app-server … --managed-daemon` and a `codex app-server daemon pid-update-loop`; they were terminated by PID afterwards.


## Login commands (2026-12-03)

Observed with Claude Code 2.1.336 and codex-cli 0.173.0 for the login from the board of the [historical agent login specification](https://github.com/xtianus/kankan/blob/fe91c0aaec239996f7a49a49daecb589f7180e29/aispecs/agentlogin_spec_technical.md), in the same isolated setup as above (private tmux server 120×40, clean environment, temporary `CLAUDE_CONFIG_DIR` and `CODEX_HOME`); each attempt was ended before signing in, so no account was touched.

- `claude auth login` (subcommands of `claude auth`: `login`, `logout`, `status`; `login` options `--claudeai` (default), `--console`, `--sso`, `--email`), with `BROWSER=/bin/false`: `Opening browser to sign in…`, `If the browser didn't open, visit:`, then `https://claude.ai/oauth/authorize?<one opaque parameter>` (about 80 characters) on one logical line, then the input `Paste code here if prompted > `. In a 60-column pane the URL wraps onto two lines with `tmux capture-pane -p`; `capture-pane -p -J` gives it whole on one line. The command keeps waiting and listens on a random `127.0.0.1` port (`ss -ltnp`), presumably the callback of a browser on the same machine; a browser elsewhere is expected to show the code to paste, which is not verified.
- `codex login --device-auth`: `Follow these steps to sign in with ChatGPT using device code authorization:`, `1. Open this link in your browser and sign in to your account` with `https://auth.openai.com/codex/device`, `2. Enter this one-time code (expires in 15 minutes)` with a code shaped `XXXX-XXXXX`, and a warning to continue only if the login was started by oneself. It polls without input. In a temporary `CODEX_HOME` under `/tmp` it also prints a warning that it does not create its helper binaries there. Unlike *Sign in with ChatGPT* (local callback on `127.0.0.1:1455`), it can be completed from another machine. Its other non-browser options are `--with-api-key` and `--with-access-token` (read from stdin).
- Not observed yet: the output of a completed or refused login of either command, and whether a running agent uses a login renewed by another process.

## Background shells (2026-12-14)

Observed with Claude Code 2.1.347 on a scratch tmux server (160×45, Haiku), an agent asked to start `sleep 150` and `sleep 160` with `run_in_background` and to end its turn, and in kankan's audit log of the incident on card `q4h57Kj8`:

- **Ready with background work:** the turn's closing line ends with `· 2 shells still running`, and the footer below the composer reads `⏵⏵ bypass permissions on · 2 shells · ↓ to manage` (one shell: `· 1 shell ·`; the first capture after the turn also showed `· ← for agents` before `↓ to manage`). The footer keeps the count in every permission mode: `⏵⏵ auto mode on`, `⏸ manual mode on`, `⏵⏵ accept edits on`, `⏸ plan mode on`, each followed by `· 2 shells · ↓ to manage`. A footer without a mode indicator was not observed.
- **Working with background work:** the footer reads `… · 1 shell · esc to interrupt · ↓ to manage`.
- **After the shells end:** Claude Code rewrites the closing line without the count, drops it from the footer, and wakes the agent with `● Background command "…" completed (exit code 0)`; the agent takes a turn by itself.
- **Running-command panel** (opened from `↓ to manage`): `Status: running`, `Runtime: …`, `Command: …`, `← to go back · x to stop · enter/space to close · esc to close`, without the `❯` composer line. It stays an unrecognized screen.

The default Claude adapter's `background` pattern matches a positive count of shells only on the lines below the last `prompt_line` match (the composer and its footer), so the closing line left in the conversation never counts. Codex is not observed showing background work: its `background` list is empty. Fixtures: `ready__claude_background_two_shells.txt` and `ready__claude_background_manual_mode.txt` (captured), the other `*background*` screens built from these observations.

## Harness prompts (reported 2026-12)

Even with `--dangerously-skip-permissions`, Claude Code can ask to confirm an operation it cannot analyse, and answers by itself after a countdown. Reported by the user on card `Km64egcX` (not captured as a screen):

```
Dangerous rm operation on '*': Claude Code can't follow the directory changes in this command, so it can't tell what that would remove
⚠ Claude Code will automatically block this request in 0:27, to avoid holding up an unattended session

Do you want to proceed?
❯ 1. Yes
  2. No
```

After the block the agent may end its turn without a kankan signal. The default Claude adapter recognizes the prompt as the state `harness_prompt` (patterns `will automatically block this request` and `do you want to proceed`, all required); the fixture `harness_prompt__claude_dangerous_rm.txt` is built from this report, not captured. The handling (a question on the card, and the user's reply forwarded as instructions) is specified in the [agents specification](../aispecs/workflowagents_spec_functional.md#9-harness-prompts). To be captured: the screen during the countdown and after the block, and the version of Claude Code that shows it.

## Codex usage limit under a padded composer (2026-12-13)

A real Codex 0.177.4 usage-limit screen, captured from `review-codex-1` and saved as `tests/fixtures/screens/limit__codex_limit_padded_composer.txt` (the pane was 158x48 at capture, 200x50 when the limit appeared). The limit came as the answer to the first prompt of a new conversation: `■ You’ve hit your usage limit. Upgrade to Pro (…), visit … to purchase more credits or try` / `again at 7:04 PM.`, wrapped over two lines. Codex keeps its composer and footer at the bottom of the pane, so the limit message stayed at the top with about 40 blank rows below it. A window of the last 30 rows *including blank rows* missed it, and the screen read `ready`, which led to the inactivity `Error`. Since then the classifier reads the last `tail_lines` non-blank lines. The same turn sent the OSC 7501 status value `error`, which the status channel does not map.

## Limit sentences in the agent's reply (2026-12-15)

`impl-claude-1` ended a turn with a summary saying "Codex stopped at once because its own usage limit was reached", in the middle of a wrapped line. The Claude Code pattern `(session|weekly|usage|rate)[ -]?limit.{0,30}(reached|exceeded)` matched it anywhere in the tail, only the composer was below it, and the idle instance stayed `stalled`, blocking every new Claude Code instance. The screen is saved as `tests/fixtures/screens/ready__claude_prose_mentions_limit.txt` (the status line's user, host and path replaced).

Since then every `limit` pattern is anchored at the start of a line after the adapter's `limit_line_prefix`: same-row leading whitespace, the optional message marker (`⎿` for Claude Code, `■` for Codex) and at most three words without sentence punctuation (`.:;!?`) for Claude Code and Codex; Devin uses `^[^\S\r\n]*` for same-row leading whitespace only. The Claude Code and Codex prefixes mean that "Claude usage limit reached" and "Your workspace is out of credits" still match. The gaps inside the default patterns stop at the same punctuation, so "We reached the end: Claude's usage limit was mentioned" does not match either. An override of `limit` is anchored the same way and keeps its own leading inline flags; an override may also set `limit_line_prefix` (omitting the key in an override of a shipped harness inherits its shipped prefix; an explicit empty string selects the `^\s*` fallback; the line start is enforced in any case). Use only non-capturing groups in a custom prefix: a capture there renumbers the numeric backreferences of the limit patterns. A reply line that itself starts with a limit sentence is still taken for a limit.

## Devin wrapped monthly spend reference (2026-12-18)

A Devin closing summary had a wrapped, indented continuation beginning `monthly spend limit` while Devin sat at its ready composer; the bare default pattern matched that prose and falsely stalled the cardless instance. The shipped defaults now omit the bare pattern and keep prefixes on the diagnostic row. Devin’s real quota screen remains unobserved, so its limit patterns are borrowed from Claude Code and Codex diagnostic wording. Prose starting a line with a complete diagnostic can still look like a limit. Explicit adapter overrides copied from the old defaults retain the bare wording until edited.

## Partners: session ids, forks and the cache (2026-12-16)

Observed on Claude Code 2.1.348 and Codex 0.177.4 for strong-weak collaboration ([technical §1](../aispecs/strong-weak_spec_technical.md#1-overview-evidence-and-unknowns)):

- **Session ids.** Claude Code exports `CLAUDE_CODE_SESSION_ID` to its tools' processes. In `impl-claude-1`, started with `/clear`, it named the conversation that followed the `/clear` (the transcript file of that id), so it follows a new conversation. Codex exports `CODEX_THREAD_ID`, equal to the `thread_id` of `codex exec --json`. The change of the Codex value on `/new` in the interactive TUI was not observed.
- **Unix sessions.** Both harnesses run each tool call in a new Unix session (the shell's session id equals its pid). A process started with `setsid -f` from a tool call is adopted by the instance's launcher, a child subreaper, once its parent exits.
- **Claude Code fork mid-turn.** `claude -p --no-session-persistence --dangerously-skip-permissions --model haiku --effort low --resume <id> --fork-session`, run from the lead's worktree while the lead's tool call was still running, answered from the lead's conversation (it named the card) and wrote no new session file. The lead's transcript did not receive the fork's reply. `--resume <id>` finds the session by working directory, so the partner runs from the lead's worktree. A sign-in expiry warning is printed before the reply.
- **Codex fork.** `codex exec fork <id> --ephemeral --dangerously-bypass-approvals-and-sandbox --skip-git-repo-check --model <model> -c model_reasoning_effort="<effort>" --output-last-message <file> -` answered from the forked thread and wrote the last message to the file. `codex exec fork` has no `--color` option (that option belongs to `codex exec`), so the fork template omits it; `-c` is marked deprecated for `fork` but still applied.
- **Partner tool calls.** `claude -p` (haiku, low) and `codex exec` (gpt-6-luna, low), each started in a session of its own and asked to run `sleep 397`, ran it in a further session (`bash` as the session leader, a child of the harness), with the partner's environment, `KANKAN_PARTNER` included. `SIGTERM` to the harness's session ended the tool too, since both harnesses end their tools on `SIGTERM`; a harness killed outright, or a tool started detached, would leave it. kankan therefore marks every process of an attempt with `KANKAN_PARTNER_DIR` and ends the marked processes as well as the runner's session.
- **Refused forks.** `codex exec fork <unknown id> …` exited 1 in 0.3 seconds printing `Error: thread/read: thread/read failed: thread not loaded: <id> (code -32600)`. `claude -p … --resume <unknown id> --fork-session` exited 1 in 0.8 seconds printing the sign-in warning and `No conversation found with session ID: <id>`. Neither output is empty, so the runner takes any fast non-zero fork exit that is not a usage limit or a logout for a refusal.
- **Cache within a turn.** The expiry Claude Code reports through `kankan statusline` moved forward on every request of a turn, one tool call to the next (TTL `1h`), so the request that follows a returned `kankan partner wait` refreshes the lead's cache.
- **Cache over waits spanning the expiry.** In `impl-claude-1` (Claude Code 2.1.348, Opus, TTL `1h`), the last request before the check read 157,754 cached tokens and the reported expiry was 1797431467. Eight back-to-back bounded waits of 470 seconds followed (each one tool call, as a `kankan partner wait` is), with one request between waits. Every request after a wait read the whole earlier prefix from the cache (cache-read 160,333 rising to 169,244, cache-creation 297 to 719 tokens: only the new tail), and the expiry reported through `kankan statusline` moved forward with each request (1797431990, then 1797432473 and so on, 3,124 seconds ahead at each wait's start). The first request after the original expiry, 254 seconds past it, read 169,541 cached tokens and wrote 392. Waits shorter than the cache lifetime therefore keep the lead's conversation cached beyond its original expiry (F§6).
- **Not observed.** A usage limit or a logged-out harness in `claude -p` or `codex exec` output. Both are expected to print their errors on a line of their own after a label such as `Error:`, `API Error:` or `ERROR:`. The screen's `limit_line_prefix` does not take such a label as a word, so `adapters.partner_failure` drops a leading label from each line and keeps the line anchoring. It applies the patterns only to a partner that exited non-zero.

## Partner session continuation (2026-12-18)

The installed help was checked without starting an agent prompt: Claude Code 2.1.352 lists `-p`/`--print`, `--session-id`, `--resume`, `--fork-session`, `--model` and `--effort`; codex-cli 0.179.0 lists `codex exec fork <id>`, `codex exec resume <id>`, `--json`, `--output-last-message`, `--skip-git-repo-check`, `--dangerously-bypass-approvals-and-sandbox`, `--model` and `-c`; devin 3000.17.20 lists `-p`, `--export`, `-r`/`--resume`, `-c`/`--continue`, `--process-model`, `--respect-workspace-trust`, `--permission-mode` and `--model`. The behaviour below is the isolated-home evidence verified on 2026-12-18 and recorded in [partner-continuation technical §1](../aispecs/partner-continue_spec_technical.md#1-overview-and-observed-cli-evidence).

- **Claude Code 2.1.352 — kept sessions.** Without `--no-session-persistence`, `claude -p --session-id <uuid>` persists the session as `$CLAUDE_CONFIG_DIR/projects/<encoded-worktree>/<uuid>.jsonl` (default `~/.claude/projects/...`). The encoded worktree path replaces every character outside `[A-Za-z0-9-]` with `-` (observed: `/tmp/claude-probe.dir_1-6XGMYK` → `-tmp-claude-probe-dir-1-6XGMYK`). Subagent transcripts, if any, live in the sibling directory `<uuid>/`.
- **Claude Code fork and continuation.** `--resume <lead-uuid> --fork-session --session-id <partner-uuid>` copies the lead's conversation into a new session under `<partner-uuid>.jsonl` without modifying `<lead-uuid>.jsonl`. `claude -p --resume <partner-uuid>`, without `--fork-session` or `--session-id`, resumes that partner session in place. An unknown id exits 1 quickly with `No conversation found with session ID: <uuid>`.
- **Codex 0.179.0 — kept sessions.** Without `--ephemeral` and with `--json`, `codex exec` and `codex exec fork <lead-id>` keep `--output-last-message <report>` writing only the clean final answer to `<report>`, while stdout is JSONL whose first startup line is `{"type":"thread.started","thread_id":"<uuid>"}` (for `fork`, a new id distinct from `<lead-id>`). The rollout file is `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-YYYY-MM-DDTHH-MM-SS-<thread_id>.jsonl` (default `~/.codex/sessions/`).
- **Codex continuation.** `codex exec resume <partner-id>` with the same full-access, repository-check, model, effort, `--json` and `--output-last-message` flags resumes the rollout in place. An unknown id exits 1 quickly with `Error: thread/resume: thread/resume failed: no rollout found for thread id <id> (code -32600)`.
- **Devin 3000.17.20 — export and continuation.** `devin --process-model in-process --respect-workspace-trust false --permission-mode dangerous --model <model> --export <file> -p` persists the session in `~/.local/share/devin/cli/sessions.db` with `hidden = 1` and, on normal exit, writes ATIF JSON to `<file>` with top-level `"session_id": "<slug>"`. Adding `-r <slug>` resumes that exact session and exports the id again on normal exit. An unknown id exits 1 quickly with `Error: No session found matching '<id>'`.
- **Devin limitations.** `-c`/`--continue` is unsafe for kankan because it resumes the most recent conversation in the worktree, which can be a parallel partner or the Devin lead. Devin's hidden print-mode sessions are omitted from `devin list`, and `devin rm --force <slug>` refuses them with `Error: no session found matching '<slug>'`; kankan does not edit `sessions.db` directly, so Devin partner sessions remain in Devin's local store. Because `--export` is written only when print mode finishes normally, a timed-out or stopped Devin attempt has no exported session id and cannot be continued.
