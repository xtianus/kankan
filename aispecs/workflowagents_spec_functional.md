# Phase workflow — functional specification: agents

**Set.** Part of the phase workflow specification; the board, the phases and the cards are in [`workflow_spec_functional.md`](workflow_spec_functional.md), which lists the other files. This file describes the harnesses, agent types and agent instances, how many instances serve each phase, the setting cards that choose models and efforts, how kankan drives an agent's terminal, the commands that run the agents, and the problems of agents that belong to no card.

## 1. Scope

There are no seats: the user does not create, start or remove individual agents. For each phase the user says which agent types serve it and how many instances of each may run at most; kankan starts, reuses and stops instances by itself as cards arrive and as instances start or stop waiting for the user. The user chooses the model version and effort of each harness per phase on a setting card of the board.

## 2. Harnesses and adapters

A **harness** is an agent program kankan drives: `claude` (Claude Code) and `codex` (Codex CLI) by default. Its **adapter**, shipped with kankan and overridable per user (`~/.config/kankan/agents.json`) and per project (`kankan.tune/agents.json`, committed with the repository) only for the parts that change, defines:
- the start command with its **full-access** arguments (agents run without permission prompts or sandbox, since they need Git, the network and Trello: `claude --dangerously-skip-permissions`, `codex --dangerously-bypass-approvals-and-sandbox`); kankan refuses a command without them;
- how to check that the harness is logged in, start a new conversation (`/clear`, `/new`) and exit;
- the **available model versions**, from the harness's catalog when it has one (for example Codex's model catalog) or the adapter's list otherwise, with each version's supported efforts and the arguments to select the model and effort ([§3](#3-agent-types));
- the one-shot request that checks a model and effort, with the options that keep skills and the user's files out of it ([§4.5](#45-model-checks));
- how the expiry of the agent's prompt cache is known ([§5.3](#53-prompt-cache));
- how to recognize what the agent's screen shows ([§5.6](#56-the-agents-terminal)), and the known dialogs with their automatic answer.

Antigravity's Gemini models are the harness `agy` and its Claude and GPT models the harness `agy3p`: two harnesses with their own models and quota that run one program with one login ([agy-quota-groups F](agy-quota-groups_spec_functional.md)).

`kankan adapter check`, given an instance or a saved screen, shows how kankan classifies the screen and why, and the last status the agent reported when its harness reports one.

## 3. Agent types

An **agent type** identifies a harness, a specific model version and an effort. Its three hyphen-separated parts are lowercase and follow the format `<harness>-<family><version>-<effort>`. The adapter maps each available model to a compact name using the version digits without dots. The digits follow the family name and precede the variant suffix when present. For example, Opus 5.5 becomes `opus55`, GPT 6.1 Sol becomes `gpt61sol`, and GPT 6.2 Sol becomes `gpt62sol`.

kankan runs the exact model version named by the type. For example, `claude-opus55-medium` runs Opus 5.5 with medium effort in Claude Code even when a newer Opus is offered. The version in use is shown by `kankan status` and in the claim comments ("with claude `opus 5.5`/`medium`").

The adapter lists the valid efforts for each model version. In one phase a harness runs **one type at a time**: two types of the same harness in the same phase (for example `claude-opus55-high` and `claude-sonnet46-low`) are refused, since nothing would tell which one to use for a card.

## 4. Phase setting cards

### 4.1 The cards

The model version and effort of each harness are **board settings**: the user changes them while agents run by ticking items on cards of the `kankan` list. There is one card per phase, one for team review and one for partners (`Partner Agents`):

| Card | Chooses the type of each harness for |
|---|---|
| `Analysis Agents` | the analysis phase |
| `Implementation Agents` | the implementation phase (question cards and merge requests included) |
| `Review Agents` | the review phase |
| `Integration Agents` | the integration phase |
| `Team Review Agents` | the teammates asked by team review ([skills §4](workflowskills_spec_functional.md#4-team-review)) |
| `Partner Agents` | the partners an agent may hand subtasks to |

Every card has **one checklist per harness kankan knows**, named after the harness, whether or not `kankan up` named it; its first item is the switch `<harness> enabled`, which adds the harness to that card's phase or removes it ([harness-enable F§2](harness-enable_spec_functional.md#2-the-checklists)). Each ticked checklist lists every available model version for its harness, with one item per supported effort. The item name is the full agent type, for example `codex-gpt61sol-high`. Families appear from most to least powerful, versions from newest to oldest within each family, and efforts from highest to lowest within each version. The card's description holds kankan's help text. The card titles say what the cards are about; the phase keys (`analysis`, `impl`, `review`, `integration`, `teamreview`) are the names used in commands and in `kankan status`.

### 4.2 Validity

A checklist whose switch is unticked is valid and disables the harness. While the switch is ticked, a phase card is valid when every checklist has **exactly one** ticked type and that type is one of the adapter's combinations; a choice in progress is not an error ([setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)). On the `Team Review Agents` and `Partner Agents` cards a checklist may name no type (that harness is not a teammate or partner) or one. Invalid: two ticks at one level, a ticked unknown item, a duplicated checklist, a checklist for an unknown harness, and a missing checklist of a harness in use ([harness-enable F§6](harness-enable_spec_functional.md#6-validity)). An invalid card keeps the **last valid value in force**, gets `Error` and a comment naming the problem and the value still used (for example "codex: two items ticked; still using `codex-gpt61sol-high`"), a notifying comment as [workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications) says. Fixing the card removes the `Error` kankan set; an `Error` set by the user stays.

### 4.3 When a change applies

kankan reads the setting cards at a configurable interval (every 20 seconds by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)) while at least one instance runs, besides every board read and `kankan doctor`; while no instance runs, an edit waits for the next start or `doctor`. A card is judged only when its last activity is at least **10 seconds** old, so a user still editing it is not interrupted; feedback arrives 10–30 seconds after the last change. A valid change is commented "applied: `<old>` → `<new>`, from the next task". On each setting card kankan keeps its latest 10 comments besides the help text; comments by people are never deleted.

A changed type applies to the **next card** an instance of that phase and harness takes. Instances that hold a card (working, waiting for the user or stalled) keep their type until they release it and count against the harness's maximum meanwhile; an idle instance of the old type is stopped, and a new card gets an instance of the new type. The one-working rule of [§6](#6-capacity-and-dispatch) applies to the harness within the phase across the change. A change of the `Team Review Agents` card applies to the next team review. Disabling and enabling a harness with its switch apply from the next card in the same way, without stopping anything that is running ([harness-enable F§3](harness-enable_spec_functional.md#3-disabling-a-harness), [harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness)).

A card deleted, archived or moved out of the `kankan` list keeps the last valid value in force; `doctor` recreates it with that value ticked. A card in the `kankan` list whose name is not a known setting or reserved card (`Alerts`, `Global Commands`, `Instructions`, `Login`, or the control card `Integration <branch>` of an `integration:` branch kankan created, [workflow §4.4](workflow_spec_functional.md#44-the-kankan-list)) gets `Error` and "unknown setting `<name>`".

### 4.4 Seeds and `kankan up`

The type given to `kankan up` for a phase ([§7.1](#71-kankan-up)) is the **seed** of that harness on the phase card: `kankan up` creates the card when it is missing, with the switches of the harnesses it names ticked and their seeds ticked, and every other switch unticked. A later list for a phase sets every switch of its card: it enables the harnesses it names with their types and disables every other one (a change applied as in [§4.3](#43-when-a-change-applies)); a `kankan up` that does not name the card leaves it alone ([harness-enable F§5](harness-enable_spec_functional.md#5-kankan-up-and-the-switches)). Between two `up`, the card is the source of truth: the type an instance runs is the ticked one, whatever `up` said. The teammates named to `kankan up` seed the `Team Review Agents` card in the same way. When a phase card was invalid from the start, the seeds are in force and the card keeps `Error` until fixed.

kankan prints, whenever it creates or ticks a card, the values ticked and where they come from, and `kankan doctor` always prints the effective type of each harness per phase.

### 4.5 Model checks

[false-usage-limits F§2](false-usage-limits_spec_functional.md#2-limit-messages-and-wrapped-replies) excludes wrapped monthly spend references from model-check limit results.

See the [Claude model-check amendment](claude-model-checks_spec_functional.md) and the [Codex model-check amendment](codex-model-checks_spec_functional.md) for how model checks handle usage limits, confirmed logouts and explicit rejections.

The harnesses are updated independently of kankan, so any combination can stop working. Before a combination is first used, after each new version of a harness, right after a change is applied, and in `doctor`, kankan checks it with a tiny one-shot request to that harness (about 2,300–2,800 tokens), which reads no skills, neither the user's nor those bundled with the harness, and none of the user's instruction files, memory, tools, plugins or settings. A rejected combination gets `Error` on the setting card with the harness's message, and that harness takes no new card in that phase until the user ticks another item or the harness changes; the other harnesses and phases go on and `kankan status` says why cards wait. A type in force whose harness program is not installed also gets `Error` on its card ([harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness)). A check that does not finish is repeated after 10 minutes; until a check passes, the combination is shown as not verified and not used. Checks never delay `HOLD`, user moves or stop requests.

### 4.6 Withdrawn combinations

When an adapter's list changes (an override, a kankan upgrade, a harness withdrawing a model), the cards are judged again at once, and, on the checklists with a ticked switch, `doctor` adds new items unticked, deletes the items no longer listed and restores the adapter's order. When `doctor` deletes a ticked item and no other listed item of that checklist is ticked, it ticks in its place the value in force when still listed, otherwise the seed, and prints and comments (without notifying anyone) "codex: `codex-gpt61sol-medium` is no longer offered; ticked `codex-gpt61sol-low`, the value in force" (or "the seed `…`"). A checklist the user left without a tick or with two ticks is not repaired.

### 4.7 Applying the values

An instance is started with its type's model version and effort. When the instance's type changes while it is idle, it is stopped and a new one started when needed ([§4.3](#43-when-a-change-applies)). Every task starts a new conversation, so nothing of a task is lost by a restart.

## 5. Agent instances

### 5.1 Instances, names and worktrees

An **instance** is one agent of one type running in a tmux session for one phase, for its whole life: its skills are those of its phase. It holds at most one card at a time. Instances are named `<phase>-<harness>-<n>` (`analysis-claude-1`, `impl-codex-2`, `review-claude-1`, `integration-claude-1`), the lowest free number first; the tmux session is `kk-<project>-<instance>` (the prefix `kk-` can be changed, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), so that users and tools tell it from kankan's other sessions, which start with `kkx-` (the prefix with `x` before its `-`). Each instance has its own worktree under `~/coding/.kankan/<project>/`, created when the instance starts and deleted when it is removed. The user can attach to its session to watch or type.

### 5.2 States

[suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result) adds the state `waitingtests`: the instance holds a card and waits for a full test run.

[false-usage-limits F§3](false-usage-limits_spec_functional.md#3-finishing-and-recovering-without-a-card) returns a cardless usage-limit stall to idle at the next screen check unless it awaits retirement.

| State | Meaning |
|---|---|
| `working` | executing a task on a card: starting the agent for it, working, being asked to suspend, closing the task |
| `waitinguser` | holding a card and waiting for the user: after a question or an error report, after an answer to a question, while an analyst waits for the acceptance of a specification or plan, while an implementer waits for the acceptance of the plan it revised |
| `idle` | holding no card |
| `stalled` | waiting for a usage limit to reset ([§5.4](#54-stalled-instances)) or for a login ([§8](#8-logged-out-agents-the-login-card)), with or without a card |

`kankan status` shows whether the dispatcher runs, and each instance with its type and running model version, its state, its card and, when `waitinguser`, its cache (warm until hh:mm, or cold).

A `waitinguser` instance is **never closed to make room** and its type is never changed, its session never reset: it stays until its card is released (the user ticks `Question done`, moves, archives or deletes the card, puts `HOLD` on it, or the instance finishes the card after the user's answer). A `waitinguser` instance that gets the user's answer resumes working on its card even when another instance of its type and phase is working: the one-working rule of [§6](#6-capacity-and-dispatch) applies to taking new cards only, and not to question cards ([question-slots F§2](question-slots_spec_functional.md#2-when-a-question-card-is-taken)).

### 5.3 Prompt cache

An agent's prompt cache is **warm** until its expiry time, then **cold**. kankan knows the expiry in one of two ways, per harness:
- **exact:** the agent reports it, as Claude Code does; the user's own Claude Code status line is still shown.
- **estimated:** the end of the agent's last turn plus a lifetime configured per harness (30 minutes for Codex; 60 minutes for a Claude Code that reported nothing).

An instance whose agent restarts starts cold. The expiry is shown on the cards waiting for the user ([workflow §14.4](workflow_spec_functional.md#144-cards-waiting-for-the-user)).

### 5.4 Stalled instances

[false-usage-limits F§3](false-usage-limits_spec_functional.md#3-finishing-and-recovering-without-a-card) prevents closing and idle instances from opening a limit and preserves retirement after reassignment.

**Usage limit.** When the agent shows a usage-limit message, the instance is `stalled`, unless it is finishing a card its agent has released or is idle without a card ([false-usage-limits F§3](false-usage-limits_spec_functional.md#3-finishing-and-recovering-without-a-card)), and the card it holds gets the label `Resume YYYY-MM-DD hh:mm` if the last limit message gives a reset for the limit blocking the agent (in its time zone, or the server's; a time already passed means the next day; a later message with another time replaces the label). If the blocking limit has no known reset, the card gets no `Resume` label; if the estimate appears, changes or becomes unknown during the same confirmed stall, the label follows that estimate. The label is independent of the separate `Reassign to another agent` offer, which is available whenever the confirmed stall qualifies ([limit-reassign F§1](limit-reassign_spec_functional.md#1-offer-and-withdrawal)); estimate changes do not alter the offer or its tick state. kankan itself resumes a Codex, Devin or Antigravity agent after the reset, and the stall then lasts until the agent is seen to go on with its work ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit)); Claude Code resumes by itself and kankan types nothing into it. Outside that recovery, a limit message counts only while it is the latest thing the agent did: once a submitted prompt (such as `resume`) followed by the agent's prompt line, or the agent working, appears below it, or the agent finishes the card it holds (unless the card was already given to another agent and the stalled conversation awaits retirement, [limit-reassign F§3](limit-reassign_spec_functional.md#3-saving-and-releasing-the-card)), the instance leaves `stalled` and the `Resume` label is removed. While an instance of a harness is stalled by a usage limit, kankan starts no new instance of that harness: another agent of the same account would meet the same limit ([§6](#6-capacity-and-dispatch)). A free type of the same harness is not stopped by a limit that a paid type met, and a harness can stop taking new cards with its paid types before any agent stalls, when its usage allowance is used up ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)).

A stop request pending for 30 minutes while a Claude Code instance is stalled with a card makes kankan comment once on the card that the stop waits for the usage limit, with the command that stops it now without losing work: `kankan instance recover <instance> --kill`. A Codex, Devin or Antigravity instance stalled by a usage limit needs no such comment, since a graceful stop ends it at once with its card ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit)).

**Login.** An instance whose harness is logged out is `stalled` ([§8](#8-logged-out-agents-the-login-card)).

### 5.5 Processes and recovery

Each instance runs inside its tmux session as a **launcher**, which starts the agent, watches its screen and gives it its tasks, kept alive by a **supervisor** that restarts the launcher if it dies.

| Situation | Behaviour |
|---|---|
| The agent dies | The launcher ends the remaining processes and starts the agent again; the card stays with the instance and is taken up from its worktree and thread. |
| The launcher dies | The agent dies with it; the supervisor starts a new launcher, which recovers the instance and its card. |
| The supervisor dies | The instance is dead; the dispatcher starts it again at its next poll, and it takes up its card. |
| The supervisor gives up (5 launcher failures in 10 minutes) | The instance stays stopped with its card until the next `kankan up` or `kankan start`; alert A3 ([§10](#10-alerts)). |
| The dispatcher dies | Its own supervisor restarts it; meanwhile running instances go on, but no instance starts. When that supervisor gives up, alert A3 names the dispatcher and no instance starts until `kankan up`. |
| Server reboot | Autostart, when enabled, runs `kankan up`; the dispatcher recovers the instances holding cards first. |
| The agent is alive but stuck | No automatic recovery; `Error` for inactivity ([§5.6](#56-the-agents-terminal)); `kankan instance recover`. |
| A step the agent started before a recovery | Has no effect on the card. |

After a recovery, an instance that held a card resumes it from the work left in its worktree (commits, staged and uncommitted changes) and from the comment thread. Recovery sets the title prefix of each card it takes up to its instance's state and removes kankan's prefix from cards that no live instance holds ([workflow §4.6](workflow_spec_functional.md#46-card-title-prefix)).

### 5.6 The agent's terminal

[suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result) keeps the inactivity rule away from an instance in `waitingtests`, and from a working agent that forgot to say that it waits for a full test run.

kankan watches the instance's screen and tells, with the adapter, whether it shows a known dialog (which kankan answers), a harness prompt ([§9](#9-harness-prompts)), a usage limit, a logged-out agent, the agent working, or the agent ready; anything else is **unrecognized**.

**Writes.** kankan types into the agent only on a ready screen, or to queue a message for after the agent's turn (a suspension request, a delivered comment), and never `Esc` or other interrupt keys. The one screen that is not ready and still gets keys from the quota recovery is the Antigravity quota menu, which kankan closes through `Not now` after the reset ([agy-quota-resume F§2](agy-quota-resume_spec_functional.md#2-when-recovery-runs)). The recovery from a usage limit or a temporary error also types on a screen with an empty input line that is not classified ready ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit), [F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)). While a user attached to the session has typed recently, kankan's writes wait until the keyboard has been quiet for a few seconds. Each task starts with the harness's new-conversation command and a one-line prompt naming the phase skill, for example `Run the current kankan task (kankan-implementation skill).`; an agent just started or restarted for a task gets the prompt without the new-conversation command, which would have nothing to clear. An idle Codex agent in which a user attached to the session has selected text is still ready: kankan's typing clears the selection.

**Trust window.** The harness's question whether to trust a folder is answered automatically only when the instance's worktree (symbolic links resolved) is under kankan's worktree root; otherwise kankan logs a warning and waits for the user.

**Inactivity.** When a `working` instance's agent is ready without having told kankan that it finished or waits for the user, for the inactivity time (configurable, default 10 minutes), the card gets `Error` with "agent stopped without a signal"; on a question card the conversation goes on and the user's next comment wakes the agent. A Codex agent that kankan is resuming after a temporary error of its model service gets no such `Error` ([auto-resume F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)).

**Startup.** After an agent starts, kankan writes its first text only once the agent is really ready, relying on the agent's own status reports when its harness makes them (Codex does). `kankan status` shows the last status an agent reported and its age, or `silent` when its harness reports nothing usable.

**Confirmed delivery.** kankan checks that the agent took each task prompt and each question turn. When it did not, kankan sends the text once more; a second failure puts `Error` on the card with the last lines of the screen and instructions for delivering it by hand. kankan removes that `Error` when the agent starts working; removing the label while the agent is idle gives kankan two more attempts. Once a task prompt is sent, a stop, `HOLD` or a move suspends the task as a started one. On a question card, kankan comments "forwarded to the agent" only once the turn was taken.

**Unrecognized screens.** kankan never writes to an unrecognized screen by itself; [§5.7](#57-unrecognized-screens) says how the user learns about one and unblocks it.

### 5.7 Unrecognized screens

Harnesses sometimes show a dialog that waits for a key: a model retirement notice, a new terms screen, an update offer, a survey. kankan answers the dialogs it knows; any other screen is **unrecognized** (it is none of: known dialog, harness prompt, usage limit, logged out, working, ready, trust window). An instance is **blocked** when its screen has been unrecognized without interruption for a configurable time (3 minutes by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)). An instance whose recovery from a usage limit or a temporary error is in progress is not reported as blocked ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit), [F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)).

**An instance holding a card.** The check runs whatever the instance does with the card: a task whose new-conversation command or prompt is not sent yet, working, being asked to suspend, closing, waiting for the user, a question conversation. Once blocked, the card gets `Error` and one comment per blocked episode (a screen changing into another unrecognized screen keeps the episode), a notifying comment as [workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications) says:

> kankan: impl-codex-1's agent shows a screen kankan does not recognize, and its task cannot go on. Last lines of the screen:
> ```
> (up to the last 15 non-blank lines, colours and URLs removed)
> ```
> kankan's last write to the agent was `/new` 4 minutes before the screen appeared. Answer it in the agent's session (`tmux attach -t kk-<project>-impl-codex-1`), or reply on this card with `keys:` and the keys to press, for example `keys: 2` or `keys: Down Enter`. To answer this screen automatically next time, add it as a known dialog (`kankan adapter check impl-codex-1` shows how kankan classifies it).

The line about kankan's last write appears only when a write was sent less than one minute before the screen appeared, since that write may have gone to the dialog.

**Recovery.** When the screen is recognized again (the user answered in tmux or from the board, or the dialog closed by itself), kankan removes the `Error` it set for this episode, comments "kankan: the agent's screen is recognized again; the task goes on.", and continues where it stopped: it sends the pending new-conversation command or prompt when the screen is ready, or keeps observing the working agent. An `Error` the user removes by hand while the screen is still unrecognized is not set again in the same episode.

**What does not change.** A ready screen without a signal still gets "agent stopped without a signal" after the inactivity time; a blocked screen is reported only by this rule, after that time. The card stays with the instance and in its list; no work is lost. While an agent starts, an unrecognized screen is covered by the startup deadline; the failure comment and the audit log add the screen's last lines.

**Answering from the board.** While a card has the `Error` of a blocked instance, a comment by a board member other than kankan's account whose first line is `keys:` followed by one or more key names separated by spaces is sent to the agent as those keys, in order:
- key names: a single letter, digit or punctuation character; `Enter`, `Esc`, `Tab`, `Space`, `Up`, `Down`, `Left`, `Right`, `BSpace`; case-insensitive; at most 10 keys;
- kankan sends them only while the agent still shows the screen reported in the comment; otherwise it sends nothing and comments "kankan: the screen changed since it was reported; keys not sent.", with the new screen's last lines when it is still unrecognized;
- after sending, kankan comments "kankan: sent the keys `2` to the agent."; each `keys:` comment is used once; invalid key names get "kankan: not sent: unknown key `F13`; use …" with the key names;
- kankan itself never sends `Esc` or other interrupt keys; a user's `keys:` comment may, because the user chose it;
- other comments on the card are not delivered while the instance is blocked; on a question card a `keys:` comment is a key answer, never a new turn.

**An instance without a card** (idle, or a question agent between conversations) can be blocked too, which would block its next task. Once blocked: `kankan status` shows it as `blocked: unrecognized screen since <time>`, with the screen's last lines in verbose output; the audit log records it once per episode; it takes no card while its screen is unrecognized; alert A7 is posted ([§10](#10-alerts)).

**A dirty worktree.** An instance without a card whose worktree has uncommitted changes takes no card until the worktree is clean: its cards go to other instances or wait (`max reached`), nothing is put on them, alert A8 names the worktree and its files once, and `kankan status` shows `blocked: worktree dirty since <time>`. It takes cards again by itself once the changes are committed or discarded. What a question conversation left in the worktree is no such block: kankan discards it when the instance starts its next card.

**Settled screen before the first write.** Some dialogs open a few seconds after the agent first looks ready. After an agent starts or restarts, for a harness that does not report its status, kankan writes its first text only once the screen has been ready for a configurable time (10 seconds by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)) without interruption; later writes need a ready screen at the time of the write.

**Codex model retirement.** Codex's notice ("… retires on …", "Use existing model") is a known dialog answered with **Use existing model**: the model is chosen on the board, and switching silently would run the task with a model nobody chose. kankan records the notice's text in the audit log; when the model is withdrawn, the model check reports it ([§4.5](#45-model-checks)).

## 6. Capacity and dispatch

A harness whose usage reserve holds takes no new card with its paid types ([usage-reserve F§5](usage-reserve_spec_functional.md#5-what-the-reserve-does)).

[suite warden F§6](suitewarden_spec_functional.md#6-other-cards-meanwhile) says when an instance in `waitingtests` counts as working.

[false-usage-limits F§3](false-usage-limits_spec_functional.md#3-finishing-and-recovering-without-a-card) restores cross-phase dispatch after a cardless false stall recovers while preserving the retirement block.

[unavailable-agents F§2](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck) distinguishes a card whose matching agents are only unavailable for a while from one that no configured agent of the phase may take, which [unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees) reports with `Error` and a comment giving the fix.

[global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness) excludes a paused harness from every new assignment while work it already holds continues.

[force-start F§3](force-start_spec_functional.md#3-when-the-user-ticks-it) lets a card with a ticked `Force start` item be taken despite a usage reserve and, outside `Integration`, beyond the two limits on agents below.

[question-slots F§2](question-slots_spec_functional.md#2-when-a-question-card-is-taken) lets a question card be taken by a type that has a working instance and a free slot.

**Assignment.** Each phase is served by the agent types in force of the harnesses enabled on its card, at most one per harness, each with a **maximum number of instances** ([§7.1](#71-kankan-up)): the one `kankan up` saved, or 5 for a harness enabled only on the card ([harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness)). A phase with no enabled harness takes no card ([harness-enable F§3](harness-enable_spec_functional.md#3-disabling-a-harness)). The analysis, implementation, review and integration phases all follow the same rules.

**Taking a card.** When a card waits in a phase list and is eligible ([workflow §5](workflow_spec_functional.md#5-phases)):
1. a type of the phase **can take** the card when it has **no `working` instance** in that phase (a question card does not ask for this), is not stalled (no instance of its harness waits for a usage limit, except that a free type is stopped only by a limit that a free type met ([harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card))), its harness is logged in and is not paused on the `Global Commands` card ([global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness)), and its model check passed; and, when the card carries an implementer label in `Implementation`, the type is that label's ([workflow §6.5](workflow_spec_functional.md#65-implementation-and-the-implementer-label)). It must also satisfy the card's [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) for that phase: no `do not use` item names its harness or type, and every `only use` item does ([workflow §4.3](workflow_spec_functional.md#43-card-checklists));
2. among the types that can take it and have room (an idle instance that is not blocked, or fewer instances than their maximum), kankan leaves out the paid types of harnesses whose usage allowance is used up and sets aside those with a nearly finished week; then it prefers, in the review phase, a type with another maker's model, then of another harness than the card's implementer label; then a free type, and among paid types the allowance left and the first reset; the ties are settled by the type with the **fewest instances** in the phase (so that one Claude, one Codex and one other harness run rather than three Claude), then the order the types were given to `kankan up`, followed by the harnesses enabled only on the card ([harness-enable F§4](harness-enable_spec_functional.md#4-enabling-a-harness)). The full order, and when the allowances are read, are in [harness-usage F§3–§4](harness-usage_spec_functional.md#3-when-the-allowance-is-read);
3. the card goes to an **idle** instance of the chosen type when there is one, which starts a new conversation; otherwise a **new instance** is started; when no permitted type can take it or every available type has reached its maximum, the card **waits**. kankan reports the restriction in status and proceeds to consider other queued cards.

**Why the maximum matters.** Since a type takes a new task card only when none of its instances is working, an extra instance starts on a task card only while the others are not working, for example because they wait for the user; a question card can start one beside a working instance. The rule limits only the taking of new cards: instances that already hold cards can work at the same time, for example when a waiting one gets its answer or a question becomes a task in place. Example: a phase served by `claude-opus55-medium:3` and `codex-gpt61sol-high:3` works on two task cards at once, one per harness. When the Claude instance asks a question and becomes `waitinguser`, a second Claude instance can start on another card, up to three Claude instances; the phase can thus hold up to six cards at once, counting those waiting for the user.

**Idle instances.** In each phase, at most one idle instance per type is kept; when there are more, the extra ones are stopped and removed (worktree deleted). An idle instance whose type changed is stopped too. An idle instance spends no tokens: kankan does not involve its agent. When the user sets an idle time (none by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), an idle instance is stopped after it as well.

**Order between phases.** Each phase dispatches independently. Within a phase, cards are taken in the order of [workflow §5](workflow_spec_functional.md#5-phases), with the implementation rule of [workflow §8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards).

**Delivery to waiting instances.** A comment on a card held by a `waitinguser` instance goes to that instance, warm or cold ([workflow §14.3](workflow_spec_functional.md#143-answers-through-comments)); a ticked checkbox the instance waits for ([workflow §4.3](workflow_spec_functional.md#43-card-checklists)) is delivered the same way. Dispatch happens at the configured board freshness, set separately for new cards (60 seconds by default) and for the cards of waiting instances (20 seconds by default) ([ops §6](workflowops_spec_functional.md#6-board-reader)).

## 7. Running the agents

### 7.1 `kankan up`

- The user names, for each phase (`analysis`, `impl`, `review`, `integration`), the agent types that serve it, each with the maximum number of its instances (1 when not given), and the teammates of team review, which seed the `Team Review Agents` card ([§4.4](#44-seeds-and-kankan-up)).
- Every phase needs at least one type: `up` refuses a configuration with a phase left without one (the first `up` must name all four), two types of one harness in a phase, an unknown harness, an unavailable or missing model version, an unsupported effort, and a type whose harness is not installed or not in full-access mode (with the manual steps, as `doctor` gives them).
- The configuration is **saved** in the project. `kankan up` with arguments for some phases changes only those phases; `kankan up` without arguments, `kankan start` and autostart use the saved configuration.
- `up` is idempotent: it creates or updates the phase setting cards, recovers dead instances that hold cards, and starts the instances the waiting cards need ([§6](#6-capacity-and-dispatch)); when no card waits it starts no instance, since instances start on demand, but it starts the project's **dispatcher**, the kankan process that watches the board and starts instances as cards arrive (kept in a tmux session `kankan-<project>`, restarted like a launcher when it dies). It returns once the instances it started have their agent ready, and reports an instance that did not start.
- Lowering a maximum below the running count stops idle instances at once; instances holding cards finish them first.
- A harness left out of a phase's list: its switch on the phase card is unticked and its checklist stays; its idle instances stop and instances holding cards finish them ([harness-enable F§5](harness-enable_spec_functional.md#5-kankan-up-and-the-switches)).
- Before starting anything, `up` runs the offline checks of `doctor` for the harnesses it needs ([ops §4](workflowops_spec_functional.md#4-kankan-doctor)) and refuses with the manual steps when a harness is missing or kankan cannot be imported.
- `up` prints a line on stderr before each step and every 15 seconds while waiting for the dispatcher or agents. See [up-progress F§2–§3](up-progress_spec_functional.md#2-the-messages).

### 7.2 `kankan autostart`

`kankan autostart`, enabled, installs a systemd user service (`kankan-up@<project>.service`) that runs `kankan up` with the saved configuration at boot; disabled, it removes it.

### 7.3 `kankan stop`

With [suite warden F§8](suitewarden_spec_functional.md#8-tickets-nobody-waits-for-and-crashes), a graceful stop also waits for instances in `waitingtests`, and an immediate one ends their test runs.

Stops **every** instance of the project and disables autostart, in one command that can be repeated safely. The stop is **immediate** by default, or **graceful** when asked:
1. **Inventory:** the running instances, the project's tmux sessions, whether autostart is installed. When nothing runs, it says so and succeeds without asking.
2. **Another kankan** (graceful only): when an instance runs different kankan code than the command (kankan was upgraded or edited since it started), a graceful stop would wait for ever, since its agent cannot finish ([§11](#11-version-mismatch)); it refuses, naming each such instance with both versions and directories, and says to stop immediately instead.
3. **Confirmation**, stating what is stopped and, for an immediate stop, that work in progress is interrupted and resumed at the next start. The user can skip it by saying so on the command line; without a terminal, skipping it is required.
4. kankan remembers whether autostart was enabled, for `kankan start`.
5. **Autostart** is disabled and removed; a failure is reported and the command ends asking for action.
6. **Immediate stop**: every instance is ended at once; instances keep their cards, which are resumed at the next start from their worktrees; each held card gets a comment saying that `kankan stop` stopped its instance; an answer being posted is completed at the next start without repeating posted parts. The dispatcher and the project's remaining tmux sessions are closed, and a running login attempt is ended.
7. **Graceful stop**: every working instance finishes its current task (a question agent its current answer) and exits; instances waiting for the user and idle instances exit at once, keeping their cards; a Claude Code instance stalled by a usage limit with a task waits for the limit to end and then finishes, as in [§5.4](#54-stalled-instances); a Codex, Devin or Antigravity instance stalled by a usage limit, and a Codex instance that waits after a temporary error or after its last attempt, exit at once with their cards ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit), [F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)); the dispatcher exits first, so no instance starts meanwhile. The command shows each instance's state while it waits. Ctrl-C ends only the waiting: the stop requests stay, and the command ends asking for action.
8. **Final check and report:** anything left running is listed with what to do; otherwise the report lists what was stopped and names `kankan start`.

### 7.4 `kankan start`

Restores what the last `kankan stop` stopped: runs `kankan up` with the saved configuration and, when autostart was enabled, `kankan autostart enable`, then forgets that stop. When nothing was stopped, it says so and prints the commands that start the agents (preceded by `kankan init <board-url>` in an unbound clone).

### 7.5 `kankan instance recover`

Recovers an instance, named by the user, that is alive but stuck; asked to, it first ends the processes of its session. The instance keeps its card; the dispatcher starts it again at its next poll and it resumes the card from its worktree. It is the only command acting on one instance; instances are otherwise started and stopped by kankan.

### 7.6 Stop requests and usage limits

A graceful stop waits for each working instance's current task, also while a Claude Code instance is stalled by a usage limit ([§5.4](#54-stalled-instances)). A Codex, Devin or Antigravity instance stalled by a usage limit, and a Codex instance that waits after a temporary error or after its last attempt, exit at once with their cards ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit), [F§4](auto-resume_spec_functional.md#4-after-a-temporary-error-of-the-model-service)). An instance stalled by a logout exits at once with its card. When an instance runs different kankan code than the command, a graceful stop is refused, since that instance's agent could not finish ([§11](#11-version-mismatch)).

## 8. Logged-out agents: the `Login` card

**Detection.** kankan recognizes a logged-out agent by its screen: a sign-in screen (Codex: "Sign in with ChatGPT"), or a login message ("Login expired · Please run /login", "Not logged in · run /login") in the last lines when the agent is not working. Since an agent's own output can contain such words, kankan confirms with the harness's own login check when it has one (Claude Code); when the check says logged in, the screen is not treated as logged out. Codex's stored-login check cannot confirm a refusal, so for Codex the layout of the sign-in screen decides.

**Logged-out harness.** When a harness is found logged out, **only that harness stops**: its instances are `stalled`, keep their cards, worktrees and conversations, and take no new card, and no new instance of it starts. The two Antigravity harnesses share one login, so they stop and resume together ([agy-quota-groups F§5](agy-quota-groups_spec_functional.md#5-what-the-two-harnesses-share)). The other harnesses go on: dispatch skips stalled types ([§6](#6-capacity-and-dispatch)), so a waiting card goes to another type of its phase, except a card whose implementer label names the logged-out harness, which waits for it. Comments on cards held by stalled instances are delivered after the login. Inactivity deadlines exclude the time logged out. An agent that starts logged out is not a failed start: its launcher waits with the agent running.

**The `Login` card.** kankan creates a card **`Login`** at the top of the `kankan` list when a harness is found logged out (or when an advance warning is first seen), adds no card members to it (its comments that need someone to sign in mention the board's admins), and archives it when neither applies. Its description says which harnesses are logged out and since when, the cards that wait, and how to log in per harness: from the board, by replying `login <harness>` (`login` alone when only one harness is concerned); in a terminal of the host (`claude auth login`, `codex login --device-auth`); or `/login` in an agent's session. kankan comments only when a harness is found logged out, when a login attempt shows its link and ends, when a harness is logged in again ("codex is logged in again; its agents resumed"), and for the advance warning. No label or comment is put on work or question cards.

**Login from the board.** Only comments by **board admins** other than kankan's account start a login; another member's `login` is refused with a reply. `login <harness>` starts the harness's login command in a session of its own on the machine (never in an agent's session) and kankan comments its fresh sign-in link: for Claude Code, "open this link and sign in…; if the page shows a code, reply `code: <the code>`"; for Codex, the link and the one-time code to enter there. `code: <code>` is typed into a waiting Claude Code attempt. Each command comment is used once; a new `login <harness>` replaces a running attempt; an attempt with no outcome after a configurable time (15 minutes by default) ends with a comment. Anyone who can read the card while an attempt runs can complete it with their own account: on a board readable by people the user does not trust, sign in from a terminal instead. kankan never types a password, chooses an account, opens a browser or types `/login` in an agent's session.

**Recovery.** A harness is logged in again when a login attempt succeeds, when its login check passes (the user logged in from a terminal or an agent's session), or, for Codex, when its stored login changed and an agent of that harness starts without the sign-in screen. kankan checks at a configurable interval (every 2 minutes by default), once for the project. When a harness recovers, each of its instances restarts its agent, so the new login is used, and receives its task prompt again; the work on the branch is kept and the comments added meanwhile are delivered. When a harness is found logged out again within 5 minutes of its recovery, kankan does not restart it by itself: the `Login` card says so and a board admin's `resume` retries once.

**Advance warning.** Claude Code's `⚠ Your login expires in 1 day · run /login to renew` pauses nothing: kankan creates the `Login` card if needed and comments once per harness and day that the login expires soon and how to renew it from the card; the card is archived an hour after the warning was last seen, unless a logged-out harness keeps it. `kankan status` shows `logged out since <time>` on the harness and its instances, `harness logged out` on cards labelled for it and `login attempt running (<harness>, ends <time>)`; `kankan doctor` reports a logged-out harness and a `Login` card left without a reason.

## 9. Harness prompts

A **harness prompt** is a confirmation that the harness itself shows while the agent works, even in full-access mode, and answers by itself when a countdown runs out, by blocking the operation. Claude Code shows, for example: "Dangerous rm operation on '\*' … will automatically block this request in 0:27 … Do you want to proceed? 1. Yes 2. No". Claude Code's bypass-mode confirmation at start has no countdown and is not a harness prompt.

**The user cannot answer a harness prompt from the board.** kankan never presses a key on it, and a comment on the card never becomes a "Yes". The prompt is gone before the board could show it: it has blocked the operation before the agent stops and kankan reports anything. Even with a longer countdown, an answer from the board would be unsafe: the prompt may not show what would be affected (the example names only `*`, not the folder or the files), and any board member could approve, by a comment, a command they never saw. A user who wants an operation done replies with instructions; when the agent then tries the operation again, the harness shows a new prompt, which only someone in the agent's session (`tmux attach`) can answer.

What happens:

1. **The prompt appears.** kankan recognizes it, records it with its text in the audit log, does not type into the agent while it shows, and waits.
2. **The countdown runs out** and the harness blocks the operation. The agent sees the refusal and either goes on or stops.
3. **The agent goes on** (it found another way) and later tells kankan it finished, asks a question, and so on: nothing is shown on the board; the prompt stays only in the audit log.
4. **The agent stops without telling kankan**, usually after a short message about the blocked operation. Normally a silent stop becomes `Error` after the inactivity time ([§5.6](#56-the-agents-terminal)). After a harness prompt, kankan instead treats the stop as a question from the agent once the screen has been ready for a configurable time (30 seconds by default, so a short pause between two steps of the agent does not count): the card gets `Answer needed` and a comment quoting the blocked operation and its choices, and the instance waits for the user, keeping the card. On a question card there is no label: the user's reply is simply the next turn.
5. **The user replies with a comment**, for example "use another command", "skip that step" or "try again, I will confirm in the terminal". The reply reaches the agent as instructions and `Answer needed` is removed.

Until the agent's next signal or the end of the task, any stop without a signal is handled as in step 4, even if the agent worked for a long time after the prompt.

## 10. Alerts

Problems that stop or hold back kankan's agents without belonging to one card are posted as comments on a card named **`Alerts`** at the top of the `kankan` list. kankan creates the card when it is missing and an alert is due (and in `init` and `doctor`), giving it card members so that Trello notifies them; archiving it clears old alerts, and the next alert creates a new card. Its description is a fixed text kept current by `doctor`. Problems of one card stay on that card.

| Alert | When | Posted by |
|---|---|---|
| A1 Launcher stopped | a launcher stops on a configuration problem and is not restarted (an archived workflow list, an invalid adapter configuration) | the launcher |
| A2 Launcher failed | a launcher ends with another error and its supervisor restarts it (not for network errors) | the launcher |
| A3 Instance given up | the supervisor gives up after 5 launcher failures in 10 minutes | the supervisor |
| A4 Board binding lost | the board is no longer bound to this clone; the instance stops after its task | the launcher |
| A5 Different kankan | an agent is refused because it runs a different kankan than its instance ([§11](#11-version-mismatch)) | the instance |
| A6 Start at boot failed | `kankan up` fails while it runs without a terminal (autostart) | `kankan up` |
| A7 Agent screen not recognized | an instance without a card shows an unrecognized screen for the configured time | the launcher |
| A8 Instance worktree dirty | an instance without a card has uncommitted changes in its worktree (named with its files), or kankan keeps such a worktree instead of removing the instance | the launcher, the dispatcher |

Each alert comment starts with `kankan alert: <title>` (with the instance when there is one), then the problem in the words of the message shown in the session or printed by the command, what to do, the host name and the kankan version. When the same alert (same type, same instance, same problem text) is due again within 24 hours of kankan's latest comment for it, kankan posts a new comment ending its first line with `+N since <time of the first, UTC>` and deletes the previous one, so a repeating problem is one comment whose counter grows; the same alert is posted at most once per configurable interval (5 minutes by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization); the limit can be removed), occurrences in between being only counted; `kankan up`, `kankan start` and `kankan stop` reset the limit. kankan keeps its latest 30 alert comments; the user's comments are never deleted. Posting an alert never changes what kankan does, adds at most 15 seconds to an exit, and, when it cannot be posted, is only recorded in the audit log. kankan never reads replies on the `Alerts` card.

## 11. Version mismatch

When kankan is upgraded (for example with `pipx`) or edited while an instance runs, the instance's agent can no longer work through kankan: it is told so, with both versions and directories, and stops and waits. kankan also notices when the kankan installed on disk is no longer the code the instance runs. In both cases, on the card the instance holds, kankan sets `Error` with one comment (once per pair of versions and card) saying that the instance runs a different kankan than the one installed and giving the commands that fix it without losing work: `kankan instance recover <instance> --kill` (the dispatcher then starts the instance again with the installed kankan); the card stays with the instance and resumes from its worktree. Nothing else changes. When the new launcher has started its agent, kankan removes that `Error`. Alert A5 is posted as well. An agent that calls another copy of kankan than the one that runs it is not a version mismatch: the command is carried out by the kankan that runs the agent ([kankan-path functional §2](kankan-path_spec_functional.md#2-behaviour)). `kankan doctor` also reports a running instance or dispatcher that uses a kankan different from its own ([doctor version F](doctor-version_spec_functional.md)).

## 12. Acceptance tests

1. `kankan up` naming `claude-opus55-high` (at most 2) for analysis, `claude-opus55-medium` and `codex-gpt61sol-high` (at most 3 each) for implementation, `codex-gpt61sol-high` (at most 2) for review and `claude-sonnet46-medium` (1) for integration creates the four phase cards with one checklist per serving harness and the seeds ticked; `kankan up` without arguments reuses the saved configuration; a phase without a type, two Claude types in one phase, `claude-opus-medium`, or `claude+opus55-medium` are refused.
2. Selecting an older version: when Opus 5.4 and 5.5 both support medium effort, the checklist offers `claude-opus54-medium` and `claude-opus55-medium`. Ticking `claude-opus54-medium` runs Opus 5.4 on the next card. The claim comment and `status` show 5.4.
3. Capacity: with `claude-opus55-medium` and `codex-gpt61sol-high`, at most 3 each, serving implementation and five task cards in `Implementation`, one Claude and one Codex instance work; when the Claude instance asks a question, a second Claude instance starts on the next card; with three Claude instances waiting for the user, no fourth starts; the waiting instances are never closed.
4. Balance: with three harnesses in a phase and three cards, one instance of each harness works.
5. A `waitinguser` instance receiving the user's answer resumes working while another instance of its type works.
6. Idle instances: two cards finished by two Claude instances in a phase leave one idle Claude instance; the other is stopped and its worktree deleted. An idle instance whose type changed on the card is stopped.
7. Review preference: a card labelled `claude-opus55-medium` goes to a Codex reviewer when the review phase has one that can take it, otherwise to a Claude reviewer.
8. Changing the tick on `Implementation Agents` from `claude-opus55-medium` to `claude-opus54-medium` applies to the next card. An instance holding a card keeps Opus 5.5 until it releases the card and counts against the maximum. An invalid card (two ticks) keeps the last valid value with `Error` and one comment.
9. `Team Review Agents` with codex ticked and claude unticked: a Claude analyst asks Codex only; a Codex implementer asks Codex only too, since the caller's own harness is a teammate ([own-harness F§2](own-harness_spec_functional.md#2-who-is-asked)).
10. Model check: a rejected combination sets `Error` on the card and that harness takes no new card in that phase; a check that times out is repeated and `status` shows "not verified"; `doctor` replaces a withdrawn tick with the value in force and comments it.
11. Usage limit: the instance becomes `stalled`, the card gets `Resume …` when the blocking limit has a known reset, no new instance of that harness starts (of its free types, only when a free type met the limit, [harness-usage F§4](harness-usage_spec_functional.md#4-which-type-takes-a-card)); with no known reset the card gets no `Resume` label while the reassignment offer still appears; a limit message followed by `resume` and the prompt line (Claude Code), or by the agent seen to go on (Codex, Devin, Antigravity), clears the state and the label; a stop pending 30 minutes in that state on Claude Code gets one comment with `kankan instance recover`.
12. Logged-out harness: a logged-out Codex stops only the Codex instances (stalled, cards kept), Claude instances keep taking cards, a card labelled `codex-…` waits, no label or comment on cards, a `Login` card appears with the waiting cards; `login codex` by an admin posts the link and code, `login` by a normal member is refused; after the login the Codex instances restart, the prompts are sent again and the card is archived.
13. Harness prompt followed by the end of the agent's turn: `Answer needed` and the comment with the operation after the configured time; the reply reaches the agent.
14. Unrecognized screen with a card: `Error` with the last lines after the configured time; `keys: 2` sends `2` once; the screen recognized again removes the `Error`. Without a card: no card taken, `status` shows `blocked`, A7 posted.
15. Startup and delivery: a Codex instance restarted for a task gets the prompt only once ready, without `/new`; a prompt not taken twice sets `Error` within about 30 seconds.
16. An immediate `kankan stop` without confirmation ends every instance within seconds, keeps their cards with a comment, disables autostart; `kankan start` brings them back and the cards resume; a graceful `kankan stop` refuses when an instance runs another kankan.
17. A launcher killed: the supervisor restarts it and the instance resumes its card; after 5 failures in 10 minutes A3 is posted and the next `kankan up` recovers the instance.
18. Version mismatch: an agent refused for different code puts `Error` and one comment with both versions and `kankan instance recover … --kill` on the card; the restarted instance removes the `Error`.
19. Alerts: repeats within 24 hours replace their comment with a growing `+N`; the same alert within 5 minutes posts nothing; an archived `Alerts` card is recreated at the next alert.
20. Trust window answered only for worktrees under kankan's root; Codex's retirement notice answered with "Use existing model".
21. A Codex instance that shows a location dialog after `/new`, or ignores `/new`, still gets its task prompt once, with no `Error` on the card.
22. A Codex instance started in a folder it is asked to trust gets its first prompt once the trust window is answered and Codex is ready.

## 13. Out of scope

- Seats, per-agent lists and the commands that managed them (`kankan agent`, `kankan seat start|stop|remove|recover`, the Q&A pool and its option of `kankan up`): replaced by phases, instances and `kankan instance recover`.
- Two types of the same harness in one phase. A later improvement may let the analyst choose a card's effort level per card; it is kept as a separate line of thought.
- Closing waiting instances to make room, and keeping a cache warm on purpose.
- Instances moving between phases.
- Answering harness prompts by rules configured in advance; logins needing a password or account choice typed by kankan.
- Alerts while Trello is unreachable, posting them later, or reading replies on the `Alerts` card.
- Restarting a launcher automatically on a version mismatch.
