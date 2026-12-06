# Phase workflow (not implemented) — technical specification draft: agents

**Draft.** This file is not yet the technical specification of [`workflowagents_spec_functional.md`](workflowagents_spec_functional.md). It holds, verbatim, the passages moved out of that file when the set was limited to what the user observes ([workflow §6.3](workflow_spec_functional.md#63-specification-files)), as material for writing the technical specification; see [`workflow_spec_technical.md`](workflow_spec_technical.md) for how the drafts are organised.

## From functional §2

- the login check command (exit 0 = logged in), the new-conversation command (`/clear`, `/new`), the exit command, the submit key;

- the screen indicators that tell kankan what the agent is doing ([§5.6](workflowagents_spec_functional.md#56-the-agents-terminal)), the known dialogs with their automatic answer, and the agent's **status channel** when it has one.

`kankan adapter check <instance>|<file> [--harness <harness>]` shows how kankan classifies an instance's screen (or a saved screen) and which indicator fired, and whether the harness has a status channel and the last status heard.


## From functional §4.5

kankan checks it with a tiny one-shot request to that harness (about 2,300–2,800 tokens), run in an empty temporary directory with every option that keeps skills, instruction files, memory, tools, plugins and settings out of it.

The request is the adapter's `model_check` argument template, so its options can be changed by an override without a kankan release. The shipped templates are:

- Claude Code: `claude -p --no-session-persistence --model <model> --effort <effort> --setting-sources "" --settings '{"autoMemoryEnabled":false}' --tools "" --strict-mcp-config --disable-slash-commands --exclude-dynamic-system-prompt-sections "Reply OK"`; `--disable-slash-commands` keeps skills out (about 2,800 tokens);
- Codex: `codex exec --ephemeral --skip-git-repo-check -c skills.bundled.enabled=false --model <model> -c model_reasoning_effort="<effort>" "Reply OK"`, with `CODEX_HOME` pointing to a temporary directory holding only a symlink to `auth.json`, so the user's `AGENTS.md` and skills are not found. Without `-c skills.bundled.enabled=false`, Codex copies its bundled skills (`imagegen`, `openai-docs`, `skill-creator`, `skill-installer`, …) into `CODEX_HOME/skills/.system/` and puts them in the request's context; with it, no `skills` directory is created and the request takes about 2,300 tokens instead of 2,900 (measured with codex-cli 0.174.0).


## From functional §5.3

- **exact:** the agent reports it. Claude Code reports its cache's expiry to its status line; kankan starts Claude Code with a status line of its own that records the expiry and then shows the user's own status line, so the pane looks as it would without kankan.


## From functional §5.5

Each instance runs as a chain inside its tmux session: a **supervisor** that restarts the **launcher** if it dies, and the launcher, which starts the agent, observes its screen and drives its tasks. `kankan supervisor` and `kankan launcher` are internal commands hidden from help.

| A command started before a recovery | Refused with `not_owner`. |


## tmux session names (functional §5.1 and §5.5)

**Prefix.** Every tmux session kankan creates starts with the prefix in the setting `session_prefix` of `kankan.tune/config.properties` (default `kk-`). The value ends with `-`, and the characters before it are letters, digits or `_`, at least one; `doctor` and every command that reads the configuration refuse another value with `config_error`. kankan derives the **hidden prefix** from it by putting `x` before the final `-`: `kk-` gives `kkx-`, `ai-` gives `aix-`.

**Which prefix.** Only sessions whose pane runs an agent instance use the prefix; every other session kankan creates uses the hidden prefix, so that `airesumer.sh`, which acts on the sessions whose name starts with `ai-` or `kk-` and whose pane has an agent among its descendants, never writes to a session kankan drives in another way:

| Session | Name |
|---|---|
| Agent instance | `<prefix><project>-<instance>` (e.g. `kk-myapp-impl-claude-2`) |
| Instance starting, before its launcher renames the session | `<hidden><project>-<instance>-starting-<hex>` |
| Login attempt | `<hidden><project>-login-<harness>` |
| Login probe | `<hidden><project>-probe-<harness>` |
| `kankan resolve` | `<hidden><project>-resolve-<shortLink>` |

`<project>` is the configured project name and every part is sanitized as in [functional §5.1](workflowagents_spec_functional.md#51-instances-names-and-worktrees). The launcher renames its starting session to the instance's name before it starts the agent, so an agent never runs in a session under the hidden prefix. The probe runs a real agent, so it must not be visible to `airesumer.sh`: the hidden prefix is what keeps it out. Because the hidden prefix is the prefix with one more character before the `-`, a name under it never starts with the prefix itself.

**Finding sessions.** kankan never recognizes its sessions by name. Each session gets the tmux option `@kankan_repo` set to the clone's path when it is created, and `stop`, `status`, `destroy` and recovery find the project's sessions by that option. Changing `session_prefix` therefore loses no session: the running ones keep their names until they end, and an instance gets the new name at its next start. Two instances of the same project can never have the same name, whatever the prefix. If a session with the wanted name exists and belongs to another clone or to nobody, the launcher stops with `config_error` naming the session and its owner and suggesting `project_name`.


## From functional §5.6

kankan reads the instance's screen periodically, considering only its last lines (default 30), and classifies it with the adapter, in this order: known dialogs with an automatic answer; harness prompts ([§9](workflowagents_spec_functional.md#9-harness-prompts)); usage limit; logged out; working; ready; anything else is **unrecognized**.

While a user attached to the session has typed recently, kankan's writes wait until the keyboard has been quiet for a few seconds. Multi-line texts arrive whole. Each task

**Inactivity.** When a `working` instance's screen is ready without a kankan signal for the inactivity time

**Status channel at startup.** A harness such as Codex (0.173 and later) can report that it is ready, busy or exiting. Before the first write after a start, kankan waits for a ready screen and for the latest statement to be ready for the settle time (default 2 seconds). When Codex's trust window closes, its channel can briefly report `clear`, which kankan reads as `exited`. The launcher keeps waiting for the ready statement and applies the usual settle time when it arrives. A channel that reports an unknown value or stays quiet for 20 seconds after the first ready screen is **silent** until the next start. kankan then relies on the screen. For Codex this requires the real interface's hint line (`← for agents · ? for shortcuts`). `kankan status` shows the last status heard and its age, or `silent`.

**Confirmed delivery.** With a usable status channel, kankan confirms task prompts and question turn prompts. A new-conversation command is confirmed only when its adapter declares a sequence of statuses that shows it was taken. Codex reports changes of condition, and `/new` can leave it idle, so the Codex adapter confirms prompts using `busy` and relies on the screen after `/new`. kankan answers the location dialog if it appears and sends the task prompt on the next ready screen. If Codex drops the prompt while the dialog is open, prompt confirmation can trigger a retry. If Codex ignores `/new`, the task runs in the previous conversation without a delivery error for the command.

A confirmed write also counts as taken when, within the 15-second confirmation window, the screen shows the agent working or the agent runs a kankan command for the task. If the time runs out, kankan sends the text once more when the screen is ready. A second failure puts `Error` on the card with the last lines of the screen and instructions for manual delivery. kankan removes the delivery error when the agent starts working. Removing the label while the agent is idle gives kankan two more attempts.

From the moment a task prompt is sent, the task counts as started even before confirmation. A stop, `HOLD` or a move then suspends it as a started task and cancels any retry. A stop arriving after the new-conversation command but before the prompt gives the card back as an unstarted task. On a question card kankan confirms the turn's prompt before commenting "forwarded to the agent". While a delivery awaits confirmation, the instance takes no other card and keeps its type.


## From functional §5.7

**An instance without a card** (idle, or a question agent between conversations) can be blocked too, which would block its next task. Once blocked: `kankan status` shows it as `blocked: unrecognized screen since <time>`, with the screen's last lines under `--verbose`; the audit log records it once per episode; it takes no card while its screen is unrecognized; alert A7 is posted ([§10](workflowagents_spec_functional.md#10-alerts)).


## From functional §7.1

```
kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 \
          review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium:1 \
          teamreview=codex-gpt61sol-high,claude-opus55-max
```

- One argument per phase, `<phase>=<type>[:<max>]` with types separated by commas; `<max>` defaults to 1. Phase keys: `analysis`, `impl` (or `implementation`), `review`, `integration`; `teamreview` takes types without a maximum and seeds the `Team Review Agents` card ([§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up)).
- Every phase needs at least one type: `up` refuses


## From functional §7.2

`kankan autostart enable` installs a systemd user service (`kankan-up@<project>.service`) that runs `kankan up` with the saved configuration at boot; `kankan autostart disable` removes it.


## From functional §7.3

#### 7.3 `kankan stop [--graceful] [--yes]`

Stops **every** instance of the project and disables autostart, in one command that can be repeated safely:
1. **Inventory:** the running instances, the project's tmux sessions, whether autostart is installed. When nothing runs, it says so and succeeds without asking.
2. **Another kankan** (`--graceful` only): when an instance's launcher runs different kankan code than the command (kankan was upgraded or edited since it started), a graceful stop would wait for ever, since its agent's commands are refused ([§11](workflowagents_spec_functional.md#11-version-mismatch)); it refuses with `usage_error`, naming each such instance with both versions and directories, and says to run `kankan stop` without `--graceful`.
3. **Confirmation** `[y/N]`, stating what is stopped and, without `--graceful`, that work in progress is interrupted and resumed at the next start. `--yes` skips it; without a terminal `--yes` is required (`usage_error`).
4. **Stop record:** whether autostart was enabled, for `kankan start`.
5. **Autostart** is disabled and removed; a `systemctl` failure is reported and makes the result `needs_action`.

Ctrl-C ends only the waiting: the stop requests stay; the result is `needs_action`.
8. **Final check and report:** anything left running is listed with what to do (`needs_action`); otherwise


## From functional §7.4

then deletes the stop record. Without a stop record it answers `needs_action` and prints the commands that start the agents


## From functional §7.5

#### 7.5 `kankan instance recover <instance> [--kill]`

Recovers an instance that is alive but stuck: with `--kill` it first ends the processes of its session.


## From functional §8

Since an agent's own output can contain such words, kankan confirms with the harness's login check when it can (`claude auth status`); when the check says logged in,


## From functional §10

| A5 Different kankan | an agent command refuses because it runs a different kankan than its instance's launcher ([§11](workflowagents_spec_functional.md#11-version-mismatch)) | the agent command |


## From functional §11

Each instance's launcher records the kankan it runs (version, package directory and an identifier of its code). An agent command that runs different code (kankan upgraded with `pipx` or edited since the launcher started) refuses with `config_error`, naming both versions and directories and asking the agent to stop and wait. kankan also notices when the kankan installed on disk is no longer the code the launcher runs.


## From functional §12

1. `kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium:1` creates the four phase cards


## From functional §12

15. Status channel: a Codex instance restarted for a task gets the prompt only after its ready statement, without `/new`; a prompt dropped twice sets `Error` within about 30 seconds.

21. A warm Codex instance receives `/new`. With a location dialog followed by no status, kankan answers the dialog and sends the prompt on the next ready screen. With `/new` ignored, the prompt is delivered in the existing conversation. In both cases the prompt is confirmed and `/new` causes neither a retry nor `Error`.
22. Codex startup with a trust window: after the answer, Codex sends `clear` and then ready. The launcher continues and sends the first prompt after the ready screen and the settle time.
