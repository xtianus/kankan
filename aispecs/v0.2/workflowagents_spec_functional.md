# Phase workflow (not implemented) — functional specification: agents

**Set.** Part of the phase workflow specification; the board, the phases and the cards are in [`workflow_spec_functional.md`](workflow_spec_functional.md), which lists the other files. This file describes the harnesses, agent types and agent instances, how many instances serve each phase, the setting cards that choose models and efforts, how kankan drives an agent's terminal, the commands that run the agents, and the problems of agents that belong to no card.

## 1. Scope

There are no seats: the user does not create, start or remove individual agents. For each phase the user says which agent types serve it and how many instances of each may run at most; kankan starts, reuses and stops instances by itself as cards arrive and as instances start or stop waiting for the user. The user chooses the model version and effort of each harness per phase on a setting card of the board.

## 2. Harnesses and adapters

A **harness** is an agent program kankan drives: `claude` (Claude Code) and `codex` (Codex CLI) by default. Its **adapter**, shipped with kankan and overridable per user (`~/.config/kankan/agents.json`) and per project (`<git common dir>/kankan/agents.json`) only for the parts that change, defines:
- the start command with its **full-access** arguments (agents run without permission prompts or sandbox, since they need Git, the network and Trello: `claude --dangerously-skip-permissions`, `codex --dangerously-bypass-approvals-and-sandbox`); kankan refuses a command without them;
- the login check command (exit 0 = logged in), the new-conversation command (`/clear`, `/new`), the exit command, the submit key;
- the **available model versions**, from the harness's catalog when it has one (for example Codex's model catalog) or the adapter's list otherwise, with each version's supported efforts and the arguments to select the model and effort ([§3](#3-agent-types));
- how the expiry of the agent's prompt cache is known ([§5.3](#53-prompt-cache));
- the screen indicators that tell kankan what the agent is doing ([§5.6](#56-the-agents-terminal)), the known dialogs with their automatic answer, and the agent's **status channel** when it has one.

`kankan adapter check <instance>|<file> [--harness <harness>]` shows how kankan classifies an instance's screen (or a saved screen) and which indicator fired, and whether the harness has a status channel and the last status heard.

## 3. Agent types

An **agent type** identifies a harness, a specific model version and an effort. Its three hyphen-separated parts are lowercase and follow the format `<harness>-<family><version>-<effort>`. The adapter maps each available model to a compact name using the version digits without dots. The digits follow the family name and precede the variant suffix when present. For example, Opus 5.5 becomes `opus55`, GPT 6.1 Sol becomes `gpt61sol`, and GPT 6.2 Sol becomes `gpt62sol`.

kankan runs the exact model version named by the type. For example, `claude-opus55-medium` runs Opus 5.5 with medium effort in Claude Code even when a newer Opus is offered. The version in use is shown by `kankan status` and in the claim comments ("with claude `opus 5.5`/`medium`").

The adapter lists the valid efforts for each model version. In one phase a harness runs **one type at a time**: two types of the same harness in the same phase (for example `claude-opus55-high` and `claude-sonnet46-low`) are refused, since nothing would tell which one to use for a card.

## 4. Phase setting cards

### 4.1 The cards

The model version and effort of each harness are **board settings**: the user changes them while agents run by ticking items on cards of the `kankan` list. There is one card per phase, and one for team review:

| Card | Chooses the type of each harness for |
|---|---|
| `Analysis Agents` | the analysis phase |
| `Implementation Agents` | the implementation phase (question cards and merge requests included) |
| `Review Agents` | the review phase |
| `Integration Agents` | the integration phase |
| `Team Review Agents` | the teammates asked by team review ([skills §4](workflowskills_spec_functional.md#4-team-review)) |

A phase card has **one checklist per harness serving the phase** ([§7.1](#71-kankan-up)), named after the harness; the `Team Review Agents` card has one checklist per harness kankan knows, whether or not it serves a phase. Each checklist lists every available model version for its harness, with one item per supported effort. The item name is the full agent type, for example `codex-gpt61sol-high`. Families appear from most to least powerful, versions from newest to oldest within each family, and efforts from highest to lowest within each version. The card's description holds kankan's help text. The card titles say what the cards are about; the phase keys (`analysis`, `impl`, `review`, `integration`, `teamreview`) are the names used in commands and in `kankan status`.

### 4.2 Validity

A phase card is valid when every checklist has **exactly one** ticked item and that item is one of the adapter's combinations. On the `Team Review Agents` card a checklist may have **no tick** (that harness is not a teammate) or one. Invalid: two ticks, a ticked unknown item, a missing or duplicated checklist, a checklist for an unknown harness, and, on a phase card, a checklist with no tick. An invalid card keeps the **last valid value in force**, gets `Error` and a comment naming the problem and the value still used (for example "codex: two items ticked; still using `codex-gpt61sol-high`"), notifying the card's members. Fixing the card removes the `Error` kankan set; an `Error` set by the user stays.

### 4.3 When a change applies

kankan reads the setting cards every 20 seconds (`settings_poll_seconds`) while at least one instance runs, besides every board read and `kankan doctor`; while no instance runs, an edit waits for the next start or `doctor`. A card is judged only when its last activity is at least **10 seconds** old, so a user still editing it is not interrupted; feedback arrives 10–30 seconds after the last change. A valid change is commented "applied: `<old>` → `<new>`, from the next task". On each setting card kankan keeps its latest 10 comments besides the help text; comments by people are never deleted.

A changed type applies to the **next card** an instance of that phase and harness takes. Instances that hold a card (working, waiting for the user or stalled) keep their type until they release it and count against the harness's maximum meanwhile; an idle instance of the old type is stopped, and a new card gets an instance of the new type. The one-working rule of [§6](#6-capacity-and-dispatch) applies to the harness within the phase across the change. A change of the `Team Review Agents` card applies to the next team review.

A card deleted, archived or moved out of the `kankan` list keeps the last valid value in force; `doctor` recreates it with that value ticked. A card in the `kankan` list whose name is not a known setting or reserved card (`Alerts`, `Instructions`, `Login`, or the control card `Integration <branch>` of an `integration:` branch kankan created, [workflow §4.4](workflow_spec_functional.md#44-the-kankan-list)) gets `Error` and "unknown setting `<name>`".

### 4.4 Seeds and `kankan up`

The type given to `kankan up` for a phase ([§7.1](#71-kankan-up)) is the **seed** of that harness on the phase card: `kankan up` creates the card when it is missing, with the seeds ticked, and adds the checklist of a harness newly assigned to the phase, ticked with its seed. A later `kankan up` naming another model version or effort for a harness ticks that item on the card (a change applied as in [§4.3](#43-when-a-change-applies)); a `kankan up` naming the type already ticked changes nothing. Between two `up`, the card is the source of truth: the type an instance runs is the ticked one, whatever `up` said. `kankan up teamreview=<type>,…` seeds the `Team Review Agents` card in the same way. When a phase card was invalid from the start, the seeds are in force and the card keeps `Error` until fixed.

kankan prints, whenever it creates or ticks a card, the values ticked and where they come from, and `kankan doctor` always prints the effective type of each harness per phase.

### 4.5 Model checks

The harnesses are updated independently of kankan, so any combination can stop working. Before a combination is first used, after each new version of a harness, right after a change is applied, and in `doctor`, kankan checks it with a tiny one-shot request to that harness (about 2,500–2,800 tokens), run in an empty temporary directory with every option that keeps instruction files, memory, tools, plugins and settings out of it. A rejected combination gets `Error` on the setting card with the harness's message, and that harness takes no new card in that phase until the user ticks another item or the harness changes; the other harnesses and phases go on and `kankan status` says why cards wait. A check that does not finish is repeated after 10 minutes; until a check passes, the combination is shown as not verified and not used. Checks never delay `HOLD`, user moves or stop requests.

### 4.6 Withdrawn combinations

When an adapter's list changes (an override, a kankan upgrade, a harness withdrawing a model), the cards are judged again at once, and `doctor` adds new items unticked, deletes the items no longer listed and restores the adapter's order. When `doctor` deletes a ticked item and no other listed item of that checklist is ticked, it ticks in its place the value in force when still listed, otherwise the seed, and prints and comments (without notifying anyone) "codex: `codex-gpt61sol-medium` is no longer offered; ticked `codex-gpt61sol-low`, the value in force" (or "the seed `…`"). A checklist the user left without a tick or with two ticks is not repaired.

### 4.7 Applying the values

An instance is started with its type's model version and effort. When the instance's type changes while it is idle, it is stopped and a new one started when needed ([§4.3](#43-when-a-change-applies)). Every task starts a new conversation, so nothing of a task is lost by a restart.

## 5. Agent instances

### 5.1 Instances, names and worktrees

An **instance** is one agent of one type running in a tmux session for one phase, for its whole life: its skills are those of its phase. It holds at most one card at a time. Instances are named `<phase>-<harness>-<n>` (`analysis-claude-1`, `impl-codex-2`, `review-claude-1`, `integration-claude-1`), the lowest free number first; the tmux session is `ai-<project>-<instance>`, visible to `airesumer.sh`. Each instance has its own worktree under `~/coding/.kankan/<project>/`, created when the instance starts and deleted when it is removed. The user can attach to its session to watch or type.

### 5.2 States

| State | Meaning |
|---|---|
| `working` | executing a task on a card: starting the agent for it, working, being asked to suspend, closing the task |
| `waitinguser` | holding a card and waiting for the user: after `ask` or `fail`, after an answer to a question, while an analyst waits for the acceptance of a specification |
| `idle` | holding no card |
| `stalled` | waiting for a usage limit to reset ([§5.4](#54-stalled-instances)) or for a login ([§8](#8-logged-out-agents-the-login-card)), with or without a card |

`kankan status` shows whether the dispatcher runs, and each instance with its type and running model version, its state, its card and, when `waitinguser`, its cache (warm until hh:mm, or cold).

A `waitinguser` instance is **never closed to make room**: it stays until its card is released (the user ticks `Question done`, moves, archives or deletes the card, puts `HOLD` on it, or the instance finishes the card after the user's answer). A `waitinguser` instance that gets the user's answer resumes working on its card even when another instance of its type and phase is working: the one-working rule of [§6](#6-capacity-and-dispatch) applies to taking new cards only.

### 5.3 Prompt cache

An agent's prompt cache is **warm** until its expiry time, then **cold**. kankan knows the expiry in one of two ways, per harness:
- **exact:** the agent reports it. Claude Code reports its cache's expiry to its status line; kankan starts Claude Code with a status line of its own that records the expiry and then shows the user's own status line, so the pane looks as it would without kankan.
- **estimated:** the end of the agent's last turn plus a lifetime configured per harness (30 minutes for Codex; 60 minutes for a Claude Code that reported nothing).

An instance whose agent restarts starts cold. The expiry is shown on the cards waiting for the user ([workflow §14.4](workflow_spec_functional.md#144-cards-waiting-for-the-user)).

### 5.4 Stalled instances

**Usage limit.** When the agent shows a usage-limit message, the instance is `stalled` and the card it holds gets the label `Resume YYYY-MM-DD hh:mm`, read from the last limit message (in its time zone, or the server's; a time already passed means the next day; a later message with another time replaces the label). Resuming is the job of `airesumer.sh`; kankan never writes to an agent because a limit ended. A limit message counts only while it is the latest thing the agent did: once a submitted prompt (such as `resume` typed by `airesumer.sh`) followed by the agent's prompt line, or the agent working, appears below it, the instance leaves `stalled` and the `Resume` label is removed. While an instance of a harness is stalled by a usage limit, kankan starts no new instance of that harness: another agent of the same account would meet the same limit ([§6](#6-capacity-and-dispatch)).

A stop request pending for 30 minutes while an instance is stalled with a card makes kankan comment once on the card that the stop waits for the usage limit, with the command that stops it now without losing work: `kankan instance recover <instance> --kill`.

**Login.** An instance whose harness is logged out is `stalled` ([§8](#8-logged-out-agents-the-login-card)).

### 5.5 Processes and recovery

Each instance runs as a chain inside its tmux session: a **supervisor** that restarts the **launcher** if it dies, and the launcher, which starts the agent, observes its screen and drives its tasks. `kankan supervisor` and `kankan launcher` are internal commands hidden from help.

| Situation | Behaviour |
|---|---|
| The agent dies | The launcher ends the remaining processes and starts the agent again; the card stays with the instance and is taken up from its worktree and thread. |
| The launcher dies | The agent dies with it; the supervisor starts a new launcher, which recovers the instance and its card. |
| The supervisor dies | The instance is dead; the dispatcher starts it again at its next poll, and it takes up its card. |
| The supervisor gives up (5 launcher failures in 10 minutes) | The instance stays stopped with its card until the next `kankan up` or `kankan start`; alert A3 ([§10](#10-alerts)). |
| The dispatcher dies | Its own supervisor restarts it; meanwhile running instances go on, but no instance starts. When that supervisor gives up, alert A3 names the dispatcher and no instance starts until `kankan up`. |
| Server reboot | Autostart, when enabled, runs `kankan up`; the dispatcher recovers the instances holding cards first. |
| The agent is alive but stuck | No automatic recovery; `Error` for inactivity ([§5.6](#56-the-agents-terminal)); `kankan instance recover <instance> [--kill]`. |
| A command started before a recovery | Refused with `not_owner`. |

After a recovery, an instance that held a card resumes the same card in the same phase from the saved commits, staged and uncommitted changes, and comment thread. Reconciliation leaves recoverable work in that phase even while the holder is down. Only a card whose work cannot be recovered goes back to `Analysis`, with a comment explaining the loss. Recovery sets the title prefix of each card it takes up to its instance's state and removes kankan's prefix from cards that no live instance holds ([workflow §4.6](workflow_spec_functional.md#46-card-title-prefix)).

### 5.6 The agent's terminal

kankan reads the instance's screen periodically, considering only its last lines (default 30), and classifies it with the adapter, in this order: known dialogs with an automatic answer; harness prompts ([§9](#9-harness-prompts)); usage limit; logged out; working; ready; anything else is **unrecognized**.

**Writes.** kankan types into the agent only on a ready screen, or to queue a message for after the agent's turn (a suspension request, a delivered comment), and never `Esc` or other interrupt keys. While a user attached to the session has typed recently, kankan's writes wait until the keyboard has been quiet for a few seconds. Multi-line texts arrive whole. Each task starts with the harness's new-conversation command and a one-line prompt naming the phase skill, for example `Run the current kankan task (kankan-implementation skill).`; an agent just started or restarted for a task gets the prompt without the new-conversation command, which would have nothing to clear.

**Trust window.** The harness's question whether to trust a folder is answered automatically only when the instance's worktree (symbolic links resolved) is under kankan's worktree root; otherwise kankan logs a warning and waits for the user.

**Inactivity.** When a `working` instance's screen is ready without a kankan signal for the inactivity time (configurable, default 10 minutes), the card gets `Error` with "agent stopped without a signal"; on a question card the conversation goes on and the user's next comment wakes the agent.

**Status channel at startup.** A harness such as Codex (0.173 and later) can report that it is ready, busy or exiting. Before the first write after a start, kankan waits for a ready screen and for the latest statement to be ready for the settle time (default 2 seconds). When Codex's trust window closes, its channel can briefly report `clear`, which kankan reads as `exited`. The launcher keeps waiting for the ready statement and applies the usual settle time when it arrives. A channel that reports an unknown value or stays quiet for 20 seconds after the first ready screen is **silent** until the next start. kankan then relies on the screen. For Codex this requires the real interface's hint line (`← for agents · ? for shortcuts`). `kankan status` shows the last status heard and its age, or `silent`.

**Confirmed delivery.** With a usable status channel, kankan confirms task prompts and question turn prompts. A new-conversation command is confirmed only when its adapter declares a sequence of statuses that shows it was taken. Codex reports changes of condition, and `/new` can leave it idle, so the Codex adapter confirms prompts using `busy` and relies on the screen after `/new`. kankan answers the location dialog if it appears and sends the task prompt on the next ready screen. If Codex drops the prompt while the dialog is open, prompt confirmation can trigger a retry. If Codex ignores `/new`, the task runs in the previous conversation without a delivery error for the command.

A confirmed write also counts as taken when, within the 15-second confirmation window, the screen shows the agent working or the agent runs a kankan command for the task. If the time runs out, kankan sends the text once more when the screen is ready. A second failure puts `Error` on the card with the last lines of the screen and instructions for manual delivery. kankan removes the delivery error when the agent starts working. Removing the label while the agent is idle gives kankan two more attempts.

From the moment a task prompt is sent, the task counts as started even before confirmation. A stop, `HOLD` or a move then suspends it as a started task and cancels any retry. A stop arriving after the new-conversation command but before the prompt gives the card back as an unstarted task. On a question card kankan confirms the turn's prompt before commenting "forwarded to the agent". While a delivery awaits confirmation, the instance takes no other card and keeps its type.

**Unrecognized screens.** kankan never writes to an unrecognized screen by itself; [§5.7](#57-unrecognized-screens) says how the user learns about one and unblocks it.

### 5.7 Unrecognized screens

Harnesses sometimes show a dialog that waits for a key: a model retirement notice, a new terms screen, an update offer, a survey. kankan answers the dialogs it knows; any other screen is **unrecognized** (it is none of: known dialog, harness prompt, usage limit, logged out, working, ready, trust window). An instance is **blocked** when its screen has been unrecognized without interruption for `screen_blocked_minutes` (project configuration, default 3).

**An instance holding a card.** The check runs whatever the instance does with the card: a task whose new-conversation command or prompt is not sent yet, working, being asked to suspend, closing, waiting for the user, a question conversation. Once blocked, the card gets `Error` and one comment per blocked episode (a screen changing into another unrecognized screen keeps the episode), notifying the card's members:

> kankan: impl-codex-1's agent shows a screen kankan does not recognize, and its task cannot go on. Last lines of the screen:
> ```
> (up to the last 15 non-blank lines, colours and URLs removed)
> ```
> kankan's last write to the agent was `/new` 4 minutes before the screen appeared. Answer it in the agent's session (`tmux attach -t ai-<project>-impl-codex-1`), or reply on this card with `keys:` and the keys to press, for example `keys: 2` or `keys: Down Enter`. To answer this screen automatically next time, add it as a known dialog (`kankan adapter check impl-codex-1` shows how kankan classifies it).

The line about kankan's last write appears only when a write was sent less than one minute before the screen appeared, since that write may have gone to the dialog.

**Recovery.** When the screen is recognized again (the user answered in tmux or from the board, or the dialog closed by itself), kankan removes the `Error` it set for this episode, comments "kankan: the agent's screen is recognized again; the task goes on.", and continues where it stopped: it sends the pending new-conversation command or prompt when the screen is ready, or keeps observing the working agent. An `Error` the user removes by hand while the screen is still unrecognized is not set again in the same episode.

**What does not change.** A ready screen without a signal still gets "agent stopped without a signal" after the inactivity time; a blocked screen is reported only by this rule, after `screen_blocked_minutes`. The card stays with the instance and in its list; no work is lost. While an agent starts, an unrecognized screen is covered by the startup deadline; the failure comment and the audit log add the screen's last lines.

**Answering from the board.** While a card has the `Error` of a blocked instance, a comment by a board member other than kankan's account whose first line is `keys:` followed by one or more key names separated by spaces is sent to the agent as those keys, in order:
- key names: a single letter, digit or punctuation character; `Enter`, `Esc`, `Tab`, `Space`, `Up`, `Down`, `Left`, `Right`, `BSpace`; case-insensitive; at most 10 keys;
- kankan sends them only while the agent still shows the screen reported in the comment; otherwise it sends nothing and comments "kankan: the screen changed since it was reported; keys not sent.", with the new screen's last lines when it is still unrecognized;
- after sending, kankan comments "kankan: sent the keys `2` to the agent."; each `keys:` comment is used once; invalid key names get "kankan: not sent: unknown key `F13`; use …" with the key names;
- kankan itself never sends `Esc` or other interrupt keys; a user's `keys:` comment may, because the user chose it;
- other comments on the card are not delivered while the instance is blocked; on a question card a `keys:` comment is a key answer, never a new turn.

**An instance without a card** (idle, or a question agent between conversations) can be blocked too, which would block its next task. Once blocked: `kankan status` shows it as `blocked: unrecognized screen since <time>`, with the screen's last lines under `--verbose`; the audit log records it once per episode; it takes no card while its screen is unrecognized; alert A7 is posted ([§10](#10-alerts)).

**Settled screen before the first write.** Some dialogs open a few seconds after the agent first looks ready. After an agent starts or restarts, for a harness without a working status channel, kankan writes its first text only once the screen has been ready for `ready_settle_seconds` (project configuration, default 10) without interruption; later writes need a ready screen at the time of the write.

**Codex model retirement.** Codex's notice ("… retires on …", "Use existing model") is a known dialog answered with **Use existing model**: the model is chosen on the board, and switching silently would run the task with a model nobody chose. kankan records the notice's text in the audit log; when the model is withdrawn, the model check reports it ([§4.5](#45-model-checks)).

## 6. Capacity and dispatch

**Assignment.** Each phase is served by one or more agent types, at most one per harness, each with a **maximum number of instances** ([§7.1](#71-kankan-up)). The analysis, implementation, review and integration phases all follow the same rules.

**Taking a card.** When a card waits in a phase list and is eligible ([workflow §5](workflow_spec_functional.md#5-phases)):
1. a type of the phase **can take** the card when it has **no `working` instance** in that phase, is not stalled (no instance of its harness waits for a usage limit, and its harness is logged in), and its model check passed; and, when the card carries an implementer label in `Implementation`, the type is that label's ([workflow §6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label));
2. in `Review`, compare the implementer’s full type with **all configured review types** before considering capacity. If any type differs in harness, versioned model or effort, the exact implementer type is ineligible. If every different type is unavailable, the card waits. If the implementer’s type is the sole configured type, it is eligible. When the implementer’s type is unknown, all configured review types are eligible;
3. consider eligible types with an idle instance or room to start one. In `Review`, first prefer an available type whose harness **and** model differ from the known implementer’s. Among the remaining candidates at equal preference, choose the type with the fewest instances in the phase, then the order given to `kankan up`;
4. give the card to an idle instance of the chosen type and start a new conversation, or start a new instance when that type has no idle instance. With no available eligible type, the card waits.

**Why the maximum matters.** Since a type has at most one working instance, extra instances of a type exist only because others wait for the user. Example: a phase served by `claude-opus55-medium:3` and `codex-gpt61sol-high:3` works on two cards at once, one per harness. When the Claude instance asks a question and becomes `waitinguser`, a second Claude instance can start on another card, up to three Claude instances; the phase can thus hold up to six cards at once, counting those waiting for the user.

**Idle instances.** In each phase, at most one idle instance per type is kept; when there are more, the extra ones are stopped and removed (worktree deleted). An idle instance whose type changed is stopped too. An idle instance spends no tokens: kankan does not involve its agent. After `idle_exit_minutes` (project configuration, default: never) an idle instance is stopped as well.

**Order between phases.** Each phase dispatches independently. Within a phase, cards are taken in the order of [workflow §5](workflow_spec_functional.md#5-phases), with the implementation rule of [workflow §8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards).

**Delivery to waiting instances.** A comment on a card held by a `waitinguser` instance goes to that instance, warm or cold ([workflow §14.3](workflow_spec_functional.md#143-answers-through-comments)); a ticked checkbox the instance waits for ([workflow §4.3](workflow_spec_functional.md#43-card-checklist)) is delivered the same way. Dispatch happens every `poll_seconds` of board freshness for new cards and every `wait_poll_seconds` (default 20) for the cards of waiting instances ([ops §6](workflowops_spec_functional.md#6-board-reader)).

## 7. Running the agents

### 7.1 `kankan up`

```
kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 \
          review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium:1 \
          teamreview=codex-gpt61sol-high,claude-opus55-max
```

- One argument per phase, `<phase>=<type>[:<max>]` with types separated by commas; `<max>` defaults to 1. Phase keys: `analysis`, `impl` (or `implementation`), `review`, `integration`; `teamreview` takes types without a maximum and seeds the `Team Review Agents` card ([§4.4](#44-seeds-and-kankan-up)).
- Every phase needs at least one type: `up` refuses a configuration with a phase left without one (the first `up` must name all four), two types of one harness in a phase, an unknown harness, an unavailable or missing model version, an unsupported effort, and a type whose harness is not installed or not in full-access mode (with the manual steps, as `doctor` gives them).
- The configuration is **saved** in the project. `kankan up` with arguments for some phases changes only those phases; `kankan up` without arguments, `kankan start` and autostart use the saved configuration.
- `up` is idempotent: it creates or updates the phase setting cards, recovers dead instances that hold cards, and starts the instances the waiting cards need ([§6](#6-capacity-and-dispatch)); when no card waits it starts no instance, since instances start on demand, but it starts the project's **dispatcher**, the kankan process that watches the board and starts instances as cards arrive (kept in a tmux session `kankan-<project>`, restarted like a launcher when it dies). It returns once the instances it started have their agent ready, and reports an instance that did not start.
- Lowering a maximum below the running count stops idle instances at once; instances holding cards finish them first.
- A harness removed from a phase: its idle instances stop; instances holding cards finish them; its checklist is removed from the phase card once no instance of it holds a card in that phase.
- Before starting anything, `up` runs the offline checks of `doctor` for the harnesses it needs ([ops §4](workflowops_spec_functional.md#4-kankan-doctor---no-fix---offline)) and refuses with the manual steps when a harness is missing or kankan cannot be imported.

### 7.2 `kankan autostart`

`kankan autostart enable` installs a systemd user service (`kankan-up@<project>.service`) that runs `kankan up` with the saved configuration at boot; `kankan autostart disable` removes it.

### 7.3 `kankan stop [--graceful] [--yes]`

Stops **every** instance of the project and disables autostart, in one command that can be repeated safely:
1. **Inventory:** the running instances, the project's tmux sessions, whether autostart is installed. When nothing runs, it says so and succeeds without asking.
2. **Another kankan** (`--graceful` only): when an instance's launcher runs different kankan code than the command (kankan was upgraded or edited since it started), a graceful stop would wait for ever, since its agent's commands are refused ([§11](#11-version-mismatch)); it refuses with `usage_error`, naming each such instance with both versions and directories, and says to run `kankan stop` without `--graceful`.
3. **Confirmation** `[y/N]`, stating what is stopped and, without `--graceful`, that work in progress is interrupted and resumed at the next start. `--yes` skips it; without a terminal `--yes` is required (`usage_error`).
4. **Stop record:** whether autostart was enabled, for `kankan start`.
5. **Autostart** is disabled and removed; a `systemctl` failure is reported and makes the result `needs_action`.
6. **Immediate stop** (default): every instance is ended at once; instances keep their cards, which are resumed at the next start from their worktrees; each held card gets a comment saying that `kankan stop` stopped its instance; an answer being posted is completed at the next start without repeating posted parts. The dispatcher and the project's remaining tmux sessions are closed, and a running login attempt is ended.
7. **Graceful stop** (`--graceful`): every working instance finishes its current task (a question agent its current answer) and exits; instances waiting for the user and idle instances exit at once, keeping their cards; an instance stalled by a usage limit with a task waits for the limit to end and then finishes, as in [§5.4](#54-stalled-instances); the dispatcher exits first, so no instance starts meanwhile. The command shows each instance's state while it waits. Ctrl-C ends only the waiting: the stop requests stay; the result is `needs_action`.
8. **Final check and report:** anything left running is listed with what to do (`needs_action`); otherwise the report lists what was stopped and names `kankan start`.

### 7.4 `kankan start`

Restores what the last `kankan stop` stopped: runs `kankan up` with the saved configuration and, when autostart was enabled, `kankan autostart enable`, then deletes the stop record. Without a stop record it answers `needs_action` and prints the commands that start the agents (preceded by `kankan init <board-url>` in an unbound clone).

### 7.5 `kankan instance recover <instance> [--kill]`

Recovers an instance that is alive but stuck: with `--kill` it first ends the processes of its session. The instance keeps its card; the dispatcher starts it again at its next poll and it resumes the card from its worktree. It is the only command acting on one instance; instances are otherwise started and stopped by kankan.

### 7.6 Stop requests and usage limits

A graceful stop waits for each working instance's current task, also while it is stalled by a usage limit ([§5.4](#54-stalled-instances)). An instance stalled by a logout exits at once with its card. When an instance's launcher runs different kankan code than the command, `--graceful` refuses, since that instance's agent could not finish ([§11](#11-version-mismatch)).

## 8. Logged-out agents: the `Login` card

**Detection.** kankan recognizes a logged-out agent by its screen: a sign-in screen (Codex: "Sign in with ChatGPT"), or a login message ("Login expired · Please run /login", "Not logged in · run /login") in the last lines when the agent is not working. Since an agent's own output can contain such words, kankan confirms with the harness's login check when it can (`claude auth status`); when the check says logged in, the screen is not treated as logged out. Codex's stored-login check cannot confirm a refusal, so for Codex the layout of the sign-in screen decides.

**Logged-out harness.** When a harness is found logged out, **only that harness stops**: its instances are `stalled`, keep their cards, worktrees and conversations, and take no new card, and no new instance of it starts. The other harnesses go on: dispatch skips stalled types ([§6](#6-capacity-and-dispatch)), so a waiting card goes to another type of its phase, except a card whose implementer label names the logged-out harness, which waits for it. Comments on cards held by stalled instances are delivered after the login. Inactivity deadlines exclude the time logged out. An agent that starts logged out is not a failed start: its launcher waits with the agent running.

**The `Login` card.** kankan creates a card **`Login`** at the top of the `kankan` list when a harness is found logged out (or when an advance warning is first seen), gives it members, and archives it when neither applies. Its description says which harnesses are logged out and since when, the cards that wait, and how to log in per harness: from the board, by replying `login <harness>` (`login` alone when only one harness is concerned); in a terminal of the host (`claude auth login`, `codex login --device-auth`); or `/login` in an agent's session. kankan comments only when a harness is found logged out, when a login attempt shows its link and ends, when a harness is logged in again ("codex is logged in again; its agents resumed"), and for the advance warning. No label or comment is put on work or question cards.

**Login from the board.** Only comments by **board admins** other than kankan's account start a login; another member's `login` is refused with a reply. `login <harness>` starts the harness's login command in a session of its own on the machine (never in an agent's session) and kankan comments its fresh sign-in link: for Claude Code, "open this link and sign in…; if the page shows a code, reply `code: <the code>`"; for Codex, the link and the one-time code to enter there. `code: <code>` is typed into a waiting Claude Code attempt. Each command comment is used once; a new `login <harness>` replaces a running attempt; an attempt with no outcome after `login_attempt_minutes` (default 15) ends with a comment. Anyone who can read the card while an attempt runs can complete it with their own account: on a board readable by people the user does not trust, sign in from a terminal instead. kankan never types a password, chooses an account, opens a browser or types `/login` in an agent's session.

**Recovery.** A harness is logged in again when a login attempt succeeds, when its login check passes (the user logged in from a terminal or an agent's session), or, for Codex, when its stored login changed and an agent of that harness starts without the sign-in screen. kankan checks every `login_poll_minutes` (default 2), once for the project. When a harness recovers, each of its instances restarts its agent, so the new login is used, and receives its task prompt again; the work on the branch is kept and the comments added meanwhile are delivered. When a harness is found logged out again within 5 minutes of its recovery, kankan does not restart it by itself: the `Login` card says so and a board admin's `resume` retries once.

**Advance warning.** Claude Code's `⚠ Your login expires in 1 day · run /login to renew` pauses nothing: kankan creates the `Login` card if needed and comments once per harness and day that the login expires soon and how to renew it from the card; the card is archived an hour after the warning was last seen, unless a logged-out harness keeps it. `kankan status` shows `logged out since <time>` on the harness and its instances, `waiting for login` on cards labelled for it and `login attempt running (<harness>, ends <time>)`; `kankan doctor` reports a logged-out harness and a `Login` card left without a reason.

## 9. Harness prompts

A harness can ask for a confirmation even in full-access mode and answer it by itself after a countdown (Claude Code: "… will automatically block this request in 0:27 … Do you want to proceed? 1. Yes 2. No"). kankan never answers such a prompt and records it with its text in the audit log. When the agent goes on and later signals as usual, nothing is shown on the board. When the agent ends its turn without a kankan signal after the prompt, kankan does, after the screen has been ready for `harness_ready_seconds` (default 30) and without waiting for the inactivity time, what `kankan ask` does: the card gets `Answer needed` (no label on a question card, where the reply is the next turn) and a comment with the blocked operation and its choices, asking for instructions to continue or for an answer in the live terminal. The user's reply is delivered as instructions. Claude Code's bypass-mode confirmation at start is not a harness prompt.

## 10. Alerts

Problems that stop or hold back kankan's agents without belonging to one card are posted as comments on a card named **`Alerts`** at the top of the `kankan` list. kankan creates the card when it is missing and an alert is due (and in `init` and `doctor`), giving it members so that Trello notifies them; archiving it clears old alerts, and the next alert creates a new card. Its description is a fixed text kept current by `doctor`. Problems of one card stay on that card.

| Alert | When | Posted by |
|---|---|---|
| A1 Launcher stopped | a launcher stops on a configuration problem and is not restarted (an archived workflow list, an invalid adapter configuration) | the launcher |
| A2 Launcher failed | a launcher ends with another error and its supervisor restarts it (not for network errors) | the launcher |
| A3 Instance given up | the supervisor gives up after 5 launcher failures in 10 minutes | the supervisor |
| A4 Board binding lost | the board is no longer bound to this clone; the instance stops after its task | the launcher |
| A5 Different kankan | an agent command refuses because it runs a different kankan than its instance's launcher ([§11](#11-version-mismatch)) | the agent command |
| A6 Start at boot failed | `kankan up` fails while it runs without a terminal (autostart) | `kankan up` |
| A7 Agent screen not recognized | an instance without a card shows an unrecognized screen for `screen_blocked_minutes` | the launcher |

Each alert comment starts with `kankan alert: <title>` (with the instance when there is one), then the problem in the words of the message shown in the session or printed by the command, what to do, the host name and the kankan version. When the same alert (same type, same instance, same problem text) is due again within 24 hours of kankan's latest comment for it, kankan posts a new comment ending its first line with `+N since <time of the first, UTC>` and deletes the previous one, so a repeating problem is one comment whose counter grows; the same alert is posted at most once every 5 minutes (`alert_min_interval_minutes`, 0 removes the limit), occurrences in between being only counted; `kankan up`, `kankan start` and `kankan stop` reset the limit. kankan keeps its latest 30 alert comments; the user's comments are never deleted. Posting an alert never changes what kankan does, adds at most 15 seconds to an exit, and, when it cannot be posted, is only recorded in the audit log. kankan never reads replies on the `Alerts` card.

## 11. Version mismatch

Each instance's launcher records the kankan it runs (version, package directory and an identifier of its code). An agent command that runs different code (kankan upgraded with `pipx` or edited since the launcher started) refuses with `config_error`, naming both versions and directories and asking the agent to stop and wait. kankan also notices when the kankan installed on disk is no longer the code the launcher runs. In both cases, on the card the instance holds, kankan sets `Error` with one comment (once per pair of versions and card) saying that the instance runs a different kankan than the one installed and giving the commands that fix it without losing work: `kankan instance recover <instance> --kill` (the dispatcher then starts the instance again with the installed kankan); the card stays with the instance and resumes from its worktree. Nothing else changes. When the new launcher has started its agent, kankan removes that `Error`. Alert A5 is posted as well.

## 12. Acceptance tests

1. `kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium:1` creates the four phase cards with one checklist per serving harness and the seeds ticked; `kankan up` without arguments reuses the saved configuration; a phase without a type, two Claude types in one phase, `claude-opus-medium`, or `claude+opus55-medium` are refused.
2. Selecting an older version: when Opus 5.4 and 5.5 both support medium effort, the checklist offers `claude-opus54-medium` and `claude-opus55-medium`. Ticking `claude-opus54-medium` runs Opus 5.4 on the next card. The claim comment and `status` show 5.4.
3. Capacity: with `impl=claude-opus55-medium:3,codex-gpt61sol-high:3` and five cards in `Implementation`, one Claude and one Codex instance work; when the Claude instance asks a question, a second Claude instance starts on the next card; with three Claude instances waiting for the user, no fourth starts; the waiting instances are never closed.
4. Balance: with three harnesses in a phase and three cards, one instance of each harness works.
5. A `waitinguser` instance receiving the user's answer resumes working while another instance of its type works.
6. Idle instances: two cards finished by two Claude instances in a phase leave one idle Claude instance; the other is stopped and its worktree deleted. An idle instance whose type changed on the card is stopped.
7. For a `claude-opus55-medium` implementation, offer `claude-opus55-high` and a Codex reviewer. When both can take the card, choose Codex. When only `claude-opus55-high` can take it, choose that reviewer. Configure the exact implementer type and a busy Codex reviewer instead: the card waits even if the exact type is idle. With only the exact type configured, it may review.
8. Changing the tick on `Implementation Agents` from `claude-opus55-medium` to `claude-opus54-medium` applies to the next card. An instance holding a card keeps Opus 5.5 until it releases the card and counts against the maximum. An invalid card (two ticks) keeps the last valid value with `Error` and one comment.
9. `Team Review Agents` with codex ticked and claude unticked: a Claude analyst asks Codex only; a Codex implementer asks nobody (its own harness is never asked) and the team review step is skipped with a note.
10. Model check: a rejected combination sets `Error` on the card and that harness takes no new card in that phase; a check that times out is repeated and `status` shows "not verified"; `doctor` replaces a withdrawn tick with the value in force and comments it.
11. Usage limit: the instance becomes `stalled`, the card gets `Resume …`, no new instance of that harness starts; a limit message followed by `resume` and the prompt line clears the state and the label; a stop pending 30 minutes in that state gets one comment with `kankan instance recover`.
12. Logged-out harness: a logged-out Codex stops only the Codex instances (stalled, cards kept), Claude instances keep taking cards, a card labelled `codex-…` waits, no label or comment on cards, a `Login` card appears with the waiting cards; `login codex` by an admin posts the link and code, `login` by a normal member is refused; after the login the Codex instances restart, the prompts are sent again and the card is archived.
13. Harness prompt followed by the end of the agent's turn: `Answer needed` and the comment with the operation after `harness_ready_seconds`; the reply reaches the agent.
14. Unrecognized screen with a card: `Error` with the last lines after `screen_blocked_minutes`; `keys: 2` sends `2` once; the screen recognized again removes the `Error`. Without a card: no card taken, `status` shows `blocked`, A7 posted.
15. Status channel: a Codex instance restarted for a task gets the prompt only after its ready statement, without `/new`; a prompt dropped twice sets `Error` within about 30 seconds.
16. `kankan stop --yes` ends every instance within seconds, keeps their cards with a comment, disables autostart; `kankan start` brings them back and the cards resume; `kankan stop --graceful` refuses when an instance runs another kankan.
17. A launcher killed during implementation: even if reconciliation runs before restart, the card stays in `Implementation`. The supervisor restarts the launcher and the instance resumes with its staged and unstaged edits intact; after 5 failures in 10 minutes A3 is posted and the next `kankan up` recovers the instance.
18. Version mismatch: an agent command refused for different code puts `Error` and one comment with both versions and `kankan instance recover … --kill` on the card; the restarted instance removes the `Error`.
19. Alerts: repeats within 24 hours replace their comment with a growing `+N`; the same alert within 5 minutes posts nothing; an archived `Alerts` card is recreated at the next alert.
20. Trust window answered only for worktrees under kankan's root; Codex's retirement notice answered with "Use existing model".
21. A warm Codex instance receives `/new`. With a location dialog followed by no status, kankan answers the dialog and sends the prompt on the next ready screen. With `/new` ignored, the prompt is delivered in the existing conversation. In both cases the prompt is confirmed and `/new` causes neither a retry nor `Error`.
22. Codex startup with a trust window: after the answer, Codex sends `clear` and then ready. The launcher continues and sends the first prompt after the ready screen and the settle time.

## 13. Out of scope

- Seats, per-agent lists and the commands that managed them (`kankan agent`, `kankan seat start|stop|remove|recover`, the Q&A pool and its `qa=` option): replaced by phases, instances and `kankan instance recover`.
- Two types of the same harness in one phase. A later improvement may let the analyst choose a card's effort level per card; it is kept as a separate line of thought.
- Closing waiting instances to make room, and keeping a cache warm on purpose.
- Instances moving between phases.
- Answering harness prompts by rules configured in advance; logins needing a password or account choice typed by kankan.
- Alerts while Trello is unreachable, posting them later, or reading replies on the `Alerts` card.
- Restarting a launcher automatically on a version mismatch.
