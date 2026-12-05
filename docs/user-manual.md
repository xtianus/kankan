# kankan user manual

kankan lets several AI coding agents (Claude Code and Codex CLI) work in parallel on one Git repository, taking tasks from a Trello board. One agent implements a card; an agent of the **other** type reviews it, integrates it into the agents' branch `kankan-agents` and closes it. Your `main` and your other branches stay yours ([section 6](#6-merging-agent-work)). You create and order the cards, start the agents and step in only when an agent asks or when you want to stop a card. You can also ask an agent questions about the code on `Q&A` cards and talk with it through their comments ([section 5.3](#53-questions-qa-cards)).
One installation of kankan can be used on many different projects, provided that each project has its own git clone and Trello board.

## 1. Requirements

- Linux, Python ≥ 3.10, Git ≥ 2.38, tmux ≥ 3.2 and pipx; Claude Code and/or Codex CLI installed and logged in. Install both agent CLIs for the workflow where an agent of the other type reviews each implementation.
- A Trello account, an API key and a token (see [section 3](#3-binding-a-project-to-a-board)).
- On systems using systemd, `KillUserProcesses=no` in logind lets tmux sessions survive logout. Enable lingering if agents must start at boot before you log in (see [section 9.1](#91-keeping-agents-running-after-logout-and-reboot)).

### 1.1 Install the required software

On **Ubuntu 24.04 LTS**, install the system packages below. `python3-venv` supports pipx's isolated environments; `curl` and CA certificates are used to download the agent CLIs. Other Linux distributions need equivalent packages meeting the minimum versions above; older Ubuntu releases may ship an older Git.

```bash
sudo apt update
sudo apt install python3 python3-venv git tmux pipx curl ca-certificates
pipx ensurepath
```

Log out and back in so the login environment picks up the PATH change ([pipx installation guide](https://pipx.pypa.io/latest/how-to/install-pipx.html)). Install the agent CLIs as your normal user, using their official installers ([Claude Code setup](https://code.claude.com/docs/en/setup), [OpenAI Codex CLI documentation](https://learn.chatgpt.com/docs/codex/cli)):

```bash
curl -fsSL https://claude.ai/install.sh | bash
curl -fsSL https://chatgpt.com/codex/install.sh | sh
```

Open a new terminal, then check the installed system tools:

```bash
python3 --version
git --version
tmux -V
pipx --version
```

Compare the output with the minimum versions in section 1. If a tool is too old, upgrade it using your distribution's packages or upgrade the distribution before continuing. Check the agent CLIs and sign in when needed:

```bash
claude --version
codex --version
claude auth status
codex login status
```

Run the corresponding login command to sign in or change accounts.

```bash
claude auth login
codex login
```

### 1.2 Check and configure the login PATH

For the default per-user installers, `~/.local/bin` must be on your login PATH. After installing kankan in section 2, check it from a login shell:

```bash
bash -lc 'command -v claude; command -v codex'
```

Each installed command should print a path. If one is missing, run `pipx ensurepath` again. For a Bash login shell, you can also add the following line to `~/.profile` (or `~/.bash_profile` if that is the startup file you use):

```bash
export PATH="$HOME/.local/bin:$PATH"
```

Log out and back in, then repeat the check. Restart any running Codex background service after changing the login PATH so it inherits the updated environment. A PATH change only in the current terminal or in `~/.bashrc` may not reach that service.

### 1.3 A Trello account for kankan

Give kankan its own Trello account that it will use to operate on the boards:

1. Create a new Trello account for kankan. It needs its own email address; a plus-address such as `you+kankan@example.com` works with most providers. Trello gives it a workspace of its own.
   - Give it an **uncommon username**, for example `kankan-<your username>-<a few random letters>` (`kankan-xtian-q7wz`), not a generic `kankanbot`. Board invitations go by username or email: a distinctive name keeps other people from inviting your bot to their boards by mistake, and keeps you from inviting someone else's bot to yours.
2. From your account, invite the bot to the project's board as a normal member, checking the username before you confirm. The boards stay yours.
3. Log in **as the bot** (a private browser window is simplest) and create the Trello app that gives kankan its API key:
   1. Open `https://trello.com/apps/admin` and press **New** under *Your Apps*.
   2. Fill the form: *App specifications*: **My app doesn't use Power-up capabilities** (kankan adds nothing to the Trello UI; this cannot be changed later); *App name* (for example "kankan"); *Workspace*: the bot's own workspace; *Email*, *Support contact*, *Author*. Press **Create**. The page opens on the *OAuth 2.0* tab, which kankan does not use.
   3. Open the **Trello Auth** tab, press **Generate a new Trello Auth API key for this app** and confirm with **Generate API key**. Copy the **API key** (kankan does not need the *Secret*).
4. Still logged in as the bot, get the token: on the same **Trello Auth** tab click the **Token** link next to the API key, check that the page names your app, press **Allow** and copy the token. Key, app and token all belong to the bot; your own account only owns the boards.
   - This token also has the `account` scope (it could change the bot's own profile), which kankan does not need; for a dedicated bot account that is harmless. For the minimal scope, open instead the URL that `kankan init` prints when it asks for the token (`scope=read,write`).
5. Keep the key and the token at hand: `kankan init` asks for them ([section 3.1](#31-kankan-init)), or put them in a `.properties` file and pass it with `--credentials`.

Trello does not let you reset an API key, so keep the key and the token private; the token stays valid until it is revoked from the bot's account settings.

To change the token use `kankan init --reauth`.

Who gets notified: the card's members, whom Trello notifies about every comment on the card. When kankan starts working on a card without members (an agent takes it from `Backlog` or `Q&A`, kankan refuses its agent headings, or the card appears in the `kankan` list), it adds the board's admins and normal members, except its own account and observers; a card created with members keeps them. To stop the notifications of one card, remove yourself from its members: kankan never adds members again to a card that had some. Only a card that never had members gets a mention instead: of the person who created it, or, for cards kankan created itself, of the board's admins. Who can answer: any member of the board except kankan's own account; comments and attachments by people outside the board are ignored.

## 2. Installation

If you already have kankan installed, see [section 8, Updating kankan](#8-updating-kankan) to get the latest version.

First clone the kankan repository. You can put the clone in any writable folder; no specific location or folder name is required. For example, to use `~/tools/kankan`:

```bash
mkdir -p ~/tools
git clone https://github.com/xtianus/kankan.git ~/tools/kankan
```

Install from that clone, then install the bundled agent skills and check the setup:

```bash
pipx install ~/tools/kankan            # puts kankan in ~/.local/bin; then `pipx ensurepath` if needed
kankan skill install                   # links kankan-workflow into ~/.claude/skills and ~/.codex/skills
kankan doctor                          # checks git, tmux, the agents and their login, skill links and PATH
```

Replace `~/tools/kankan` with your chosen clone path if different. This is the source of the kankan tool, separate from the project repository you want the agents to work on. That project can also live anywhere; run `kankan init` inside its clone (for example `~/work/myproject`, as in [section 3.1](#31-kankan-init)).

`kankan doctor` is the first thing to run when something does not start. It fixes what is safe (skill links, the `pre-push` hook, missing labels, the PATH of a generated autostart unit) and prints numbered manual steps for the rest (exit 14 while any remain). `kankan up` and `kankan agent` refuse to start an agent type whose CLI is missing. They create missing skill links and keep existing entries. A failed login check is only a warning.

## 3. Binding a project to a board

kankan works on Trello with its own Trello account ([section 1.3](#13-a-trello-account-for-kankan)); then `kankan init` binds the project clone to the board ([section 3.1](#31-kankan-init)).

### 3.1 `kankan init`

Run once in the project clone (for example `~/work/myproject`):

```bash
kankan init <trelloBoard>
```

- connects to the Trello board specified by `<trelloBoard>`. This is the board that you use to interact with the agents. The parameter is a URL in the format `https://trello.com/b/<shortLink>/<name>`. Just copy it from the browser address bar when you open the board. Example: `https://trello.com/b/Vz4CZ6ZS/myprojectboard`. 
- checks the Trello credentials and asks for the bot's API key and token if credentials are missing or invalid. The token prompt includes an authorization URL with the minimal scope for users who need to obtain a token ([section 1.3](#13-a-trello-account-for-kankan)).
- writes a `kankan-registry` block into the board description (the rest of the description is yours);
- finds or creates the lists `Backlog`, `Done`, `Blocked`, `Q&A` and `kankan` (asking before adopting existing ones; an adopted `Q&A` list keeps its cards, which become questions; a new `Q&A` list is placed right after `Blocked`; `kankan` holds the setting cards, see below) and the labels `HOLD`, `Question`, `Error`;
- asks for the project's **test command**, the optional shell command that kankan runs on every card before integrating it, as an extra quality check ([section 9.4](#94-the-test-command));
- asks for the **branch where the agents integrate** (default `kankan-agents`) and creates it from `main` (or adopts `origin/kankan-agents` if it exists);
- asks for the default model and effort per agent type and role if you have not chosen them yet (one keystroke each), then creates the setting cards in the `kankan` list: `Implementation Agents` and `Review Agents` (and `Q&A Agents` once a Q&A agent is configured, [section 5.3](#53-questions-qa-cards)), and prints the model and effort it ticked on them for each agent type, with the file they come from ([section 4.2](#42-model-and-effort), [section 9.3](#93-model-and-effort-in-depth)). Check them: they decide the speed and the cost of every task.
Note: for claude models, the version number is not shown and the latest one will always be used. For example, "opus" may mean "opus 5.5" or a later version.

`init` is idempotent. `kankan init --reauth` only replaces the credentials. A board already bound to another git clone (of this project or any other repository) is refused; to move a board to another clone, see [section 9.5](#95-moving-a-board-to-another-clone).

Managed lists have a `kk: ` prefix by default, for example `kk: Backlog` and `kk: Q&A`. You may rename and reorder the workflow lists and create your own lists and labels. kankan recognizes its lists and labels by ID. Archiving a workflow list stops kankan with `config_error`, except the `Q&A` list. Without it only the Q&A agent stops (after its current turn), `kankan status` warns and `kankan doctor` restores it.

## 4. Controlling agents

This chapter covers starting the agents, choosing their model and effort, pausing them and giving them instructions on a card.

### 4.1 Starting agents

After the board has been initialized, agent **seats** can be added. A seat is an instance of an agent that works in a tmux session and communicates via three dedicated lists on the board: "In progress", "Implemented", "Review". There can be multiple seats for any agents of the supported type. With more than one agent type, implementation and review are always done by different types.

```bash
kankan up claude=2 codex=1 qa=codex        # make sure these agents run; starts only the missing ones
kankan up                                  # make sure every seat registered in the project runs
kankan agent claude [--seat claude-1] [--attach]
kankan seat start claude-1 [--attach]      # start one existing seat
kankan autostart enable claude=2 codex=1   # systemd user service kankan-up@<project>.service
kankan autostart disable
```

The three commands differ in when they act:

- **`kankan up <type>=<n>...`** makes sure that `<n>` agents of each type run: it counts the agents already running and starts only the missing ones, waiting until each has started. It never stops an agent, so running it again is harmless. Use it to start work: after `kankan init`, after a reboot without autostart, or to add agents (`kankan up claude=3` while two run starts one more). To run fewer agents, stop the extra seats ([section 4.3](#43-pausing-work)). Without arguments, `kankan up` uses the seats registered in the project (every seat started at least once and not removed with `kankan seat remove`, the Q&A seat included) and prints the counts it used, for example `kankan up claude=2 codex=1 qa=codex`. When no seat is registered yet it starts nothing and prints the commands to run instead (exit 14): `kankan up …` and `kankan autostart enable …`, preceded by `kankan init` when the clone is not bound to a board yet. To remove a seat for good, so that `kankan up` no longer starts it, use `kankan seat remove <seat>` ([section 9.2](#92-manual-administration)).
- **`kankan agent <type>`** starts one more agent, whatever is already running. `--seat` chooses its seat (it refuses a seat that is already running) and `--attach` attaches your terminal to its tmux session from the first moment. Use it to start one particular seat, or to follow an agent from its first moment.
- **`kankan autostart enable <type>=<n>...`** starts nothing now: it installs a systemd user service that runs `kankan up` with the same arguments at boot, and warns when lingering is off, since the agents then start only after you log in ([section 9.1](#91-keeping-agents-running-after-logout-and-reboot)). Use it together with `kankan up` when the agents should come back by themselves after a reboot. Running it again with other counts replaces them. `kankan autostart disable` removes the service and leaves the running agents alone.

Each agent gets a seat and a worktree in `~/coding/.kankan/<project>/<seat>`. Seats are reused; at most 4 per type by default (`seat_cap` in `<git dir>/kankan/config.json`).

The **Q&A agent** ([section 5.3](#53-questions-qa-cards)) is started by adding `qa=<type>` to `kankan up` or `kankan autostart enable` (for example `kankan up claude=2 codex=1 qa=claude`), or alone with `kankan agent <type> --qa`. It gets the seat `<type>-qa` (`claude-qa`, `codex-qa`), with its own worktree and no lists, and it does not count towards `seat_cap`. It answers the cards of the `Q&A` list, opening more Q&A agents of its type (`claude-qa2`, …) when cards wait while it is busy, and the other agents never take them. Starting a Q&A agent of the other type stops the running Q&A agents at once, without asking, completes the answer they were posting, removes their seats and starts the new one: every `Q&A` card is then idle until you comment on it. `kankan seat stop claude-qa` stops all the Q&A agents after their current answer; `kankan seat remove claude-qa` removes them all.

The agent runs in the tmux session `ai-<project>-<seat>`; attach with `tmux attach -t ai-<project>-<seat>` to watch. Ctrl-C typed there reaches the agent (the launcher and supervisor ignore Ctrl-C, Ctrl-Z and Ctrl-\\). kankan never types while you are typing (it waits `write_quiet_seconds`, default 20 s) and never sends Esc or Ctrl-C. `airesumer.sh` finds these sessions and resumes agents after a usage limit.

### 4.2 Model and effort

The model and the reasoning effort the agents use decide how fast and how expensive each task is. You choose them on the board, in the `kankan` list, which holds two or three cards:

- **`Implementation Agents`**: the model and effort for implementing a card (merge requests included);
- **`Review Agents`**: the model and effort for reviewing and integrating a card;
- **`Q&A Agents`**: the model and effort of the Q&A agent, once one is configured ([section 5.3](#53-questions-qa-cards)). The first `kankan up qa=<type>` or `kankan agent <type> --qa` registers the Q&A seat; without a `questions` seed for that type it then stops and asks you to run `kankan doctor`, which asks for the seed like the others and creates the `Q&A Agents` card; run the start command again. The other agents never need it. A change applies to every Q&A agent between two answers: kankan never restarts a Q&A agent while it is answering. A restarted agent has lost its prompt cache, so its next card may go to another agent.

In `agents.json` (the seeds), `kankan status` and `kankan doctor` the three roles are called `implementation`, `review` and `questions`.

Each card has one checklist per agent type (`claude`, `codex`) listing every **combination** of model and effort that agent accepts, for example `sonnet · high` or `opus · max` (not every model accepts every effort, so only valid pairs are listed). **Tick exactly one item in each checklist.** There is no default: no tick, two ticks or an unknown item is an error. Trello does not untick the old item for you, so switch by ticking the new item and unticking the old one.

kankan waits until a card has not been touched for 10 seconds and responds within about 10–30 seconds while agents run (otherwise at the next `kankan up` or `kankan doctor`):

- **valid:** it comments "applied: …" and the new values are used from the **next task**; a task already running keeps its values. When a task needs other values than the agent was started with, kankan restarts the agent with them before giving it the task; nothing of the task is lost.
- **invalid:** the card gets `Error` and a comment saying what is wrong; the **previous values stay in use** until you fix the card, then kankan removes the `Error` it set. An `Error` that you added stays.

You may change the model and effort at any time by ticking items on the setting cards. How kankan checks each combination before using it, which values it ticks when it creates the cards (the seeds) and how it looks after the setting cards are described in [section 9.3](#93-model-and-effort-in-depth).

### 4.3 Pausing work

```bash
kankan stop             # immediately quit all agents and disable autostart
kankan stop --graceful  # wait for the agents to finish their current task, then stop
kankan seat stop claude-1    # the agent exits after its current task
kankan seat start claude-1   # start it again
kankan start            # start again what the last `kankan stop` stopped
kankan up               # start every seat registered in the project
```

`kankan seat stop <seat>` stops one agent after its current task, without changing autostart; `kankan seat start <seat>` starts it again. If kankan was upgraded or changed after that agent started, `seat stop` refuses and changes nothing, because the agent could not finish its task: run `kankan stop` to quit all agents now, or `kankan seat recover <seat> --kill` for that one. To stop a single card instead of an agent, put `HOLD` on it ([section 5.2](#52-task-cards)).

`kankan stop` without a seat stops **all** the project's agents, the Q&A agent included, and disables autostart. It shows what it will stop and asks for confirmation (`--yes` skips the question and is required from a script). By default it quits the agents **immediately**, as `kankan seat recover --kill` would: each interrupted card stays with its seat, gets a comment and is resumed at the next start. With `--graceful` it instead waits for each agent to finish its current task (a Q&A agent its current answer), showing what each one is doing; that can take long, and Ctrl-C only stops the waiting (the agents still stop after their task). If kankan was upgraded or changed after the running agents started, `--graceful` refuses and changes nothing: those agents could not finish their task, because kankan would refuse their commands. Run `kankan stop` without it. At the end kankan checks that no agent runs, no tmux session of the project is open and autostart is off, and lists anything left with what to do (exit 14). Running `kankan stop` again is harmless: what is already stopped or disabled is reported as such.

`kankan start` resumes everything that `kankan stop` stopped: the same agents (`kankan up` with the same counts) and autostart if it was enabled. Without a stop record it prints the commands to run instead: `kankan up …` and `kankan autostart enable …`, preceded by `kankan init` when the clone is not bound to a board yet.

`kankan start` restores only the agents that were running when `kankan stop` ran (or the counts of the autostart service, when it was enabled): agents you had stopped before with `kankan seat stop <seat>` stay stopped. To start every agent of the project, whatever was stopped and how, run `kankan up` without arguments; it starts only the missing ones, so it can follow `kankan start` safely.

### 4.4 Card instructions

A card's description is its specification: every agent working on the card, the implementer and the reviewer, gets it unchanged. After it you can add **agent sections** that tell some agents **how** to work, for example to consult a second opinion before integrating:

```
Implement feature X: …

## agent: claude review
Consult your advisor before `kankan integrate`.

## agent: all implementation
Write the commit messages in Italian.
```

- Each section starts with an agent heading and runs to the next one or to the end of the description, so write the specification first.
- `## agent: <type>` reaches the agents of that type (`claude`, `codex`, …) in both phases; `## agent: <type> implementation` and `## agent: <type> review` only in that phase; `all` instead of a type reaches every agent. Any heading level works, and case and extra spaces are ignored.
- An agent gets only the sections that name it; when two disagree, the more specific wins. Sections say how to work: they never change what to build and never make an agent skip kankan's steps.
- A misspelt heading (`## agent: cluade`) stops the card from being started: it gets `Error` and a comment listing the problems, and `kankan status` shows it waiting with reason `invalid_headings`. Fix the heading: kankan removes its `Error` and the card is picked up. The other cards go on meanwhile.
- The `Instructions` card, near the top of the `kankan` list, has ready-to-copy headings for the agent types configured in your project; copy the lines from its grey blocks. kankan keeps that card up to date: `kankan doctor` overwrites edits to it. kankan never moves it, so you may reorder the list as you like.

Agent sections are not read on `Q&A` cards.

## 5. Using the board

### 5.1 Task cards and question cards

You give the agents work through two kinds of cards:

- **Task cards** ask for a change to the code. You create them in `Backlog`, and `kankan merge-request` creates one for you ([section 6](#6-merging-agent-work)). One agent implements the card on its own branch, an agent of the other type reviews it and integrates it into `kankan-agents`, and the card ends in `Done` ([section 5.2](#52-task-cards)).
- **Question cards** ask about the code without changing it. You create them in the `Q&A` list. The Q&A agent answers with comments, you continue the dialogue with comments of your own, and nothing is committed ([section 5.3](#53-questions-qa-cards)). When you ask the agent to implement what you discussed, it moves the card to `Backlog`, where it becomes a task card.

The `Question` label is something else: it marks a task card on which an agent asked you something ([section 5.4](#54-talking-to-the-agents)). The cards of the `kankan` list are neither tasks nor questions: they are the setting cards ([section 4.2](#42-model-and-effort)), the `Instructions` card ([section 4.4](#44-card-instructions)), the `Alerts` card ([section 5.7](#57-problems-of-the-agents-the-alerts-card)) and, while agents are logged out, the `Login` card ([section 5.6](#56-logged-out-agents-the-login-card)).

### 5.2 Task cards

1. An idle agent takes, in this order: its own unfinished cards; cards in an `Implemented` list implemented by an agent of the other type (review); the top eligible card of `Backlog` (implementation).
2. Implementation happens on the branch `YYkankan-<shortLink>`; the card moves to the seat's `In Progress`, then to its `Implemented` list.
3. A reviewer of the other type moves it to its `Review` list, fixes problems with separate commits, merges `kankan-agents` into the branch, runs the tests (`kankan verify`) and integrates: `kankan-agents` gets one merge commit per card, whose message holds the card title, URL and the trailers `Kankan-Card` and `Kankan-Tested`. To undo a card: `git revert -m 1 <merge>`.
4. The card goes to `Done`.

With only one agent type running, implemented cards wait in `Implemented`; `kankan status` says why.

**The golden rule.**

> **Never move cards that are in the seats' lists; to stop a card use `HOLD` and wait for kankan to bring it back.**

You may freely:

- create cards in `Backlog` and reorder them (the top card is taken first); a card with an empty description waits until you write one, so you can create it first and fill it in afterwards (`kankan status` shows it with reason `no_description`);
- add and remove `HOLD`, add attachments (files, links, dependency cards), write comments;
- unblock a card in `Blocked` with `kankan resolve <shortLink> --done`, or, when it was blocked without a merge in progress, by moving it to a seat's `Implemented` list ([section 5.5](#55-blocked-cards)); or move it to `Backlog` to have it reimplemented.

If you move, archive or delete a card that is in progress anyway, kankan asks the agent to commit its work in progress and give the card back, and leaves the card where you put it. This is best effort.

**Dependencies:** attach the cards a card depends on (Trello "Attachment → Trello card"). The card waits until every attached card is in `Done`. Missing cards, cards on other boards, archived cards outside `Done` and cycles make it ineligible (shown by `kankan status` and `kankan reconcile`).

**Attachments:** files and links attached to a card by board members reach the agent, for implementation and review alike; card links stay dependencies. Files are downloaded to `<git dir>/kankan/attachments/<card>/` and removed when the card reaches `Done`. A file that cannot be downloaded within about a minute is reported as an error each time, so attach very large files elsewhere and link them. Files larger than `attachment_max_bytes` (default 25 MiB, in `<git dir>/kankan/config.json`) are listed but not downloaded; attachments added by people outside the board or by kankan's own account are listed but neither downloaded nor passed on as links. `kankan reconcile --fix` removes attachment directories left behind, for example for cards that left their seat without reaching `Done`.

### 5.3 Questions: `Q&A` cards

Ask the agents about the code without asking for a change: create a card in the `Q&A` list (or drag one there) with your question in the description. No label is needed. A new card with an empty description waits until you write the question, comments included. A Q&A agent ([section 4.1](#41-starting-agents)) takes the card, reads the code and answers with a comment, which Trello notifies to the card's members (kankan adds the board's members to a card without members when it takes it). The card stays in `Q&A`, without labels, and nothing is committed.

- **A pool of Q&A agents.** `kankan up qa=claude` (or `kankan agent claude --qa`) starts the Q&A agent `claude-qa`. Every card in `Q&A` that has something to answer gets an agent at once: when every running Q&A agent is busy with another card, kankan opens another one (`claude-qa2`, `claude-qa3`, …) and closes it later when it is no longer useful. The order of the `Q&A` list does not matter: among cards waiting for an agent, the one waiting longest goes first. These extra agents are kankan's: `kankan seat start`, `seat stop` and `seat remove` refuse them, and they do not count towards `seat_cap`. While a Q&A agent is stopped by a usage limit, kankan opens no new one. While no Q&A agent runs, `Q&A` cards wait and `kankan status` says so.
- **Which agent answers.** An agent that has just answered a card keeps that conversation in a prompt cache that makes its next answer faster and cheaper; the cache expires some time after the agent's last answer (about one hour for Claude, 30 minutes for Codex). While it is warm, your comments on the card go to that same agent, in the same conversation. Once it is cold, a comment still goes to that agent if it holds the card; otherwise the card goes to an idle agent whose cache is cold (it clears its conversation and reads the card's whole comment thread), or to a new agent. kankan closes idle agents with a cold cache when it looks for an agent for a card, and an agent whose card left `Q&A`; it never closes `claude-qa`.
- **The expiry note.** Every answer ends with the time its agent's cache expires, for example `Prompt cache expires at 14:32 (Europe/Rome).` A comment written before that time is answered by the same agent in the same conversation. With "may expire", the time is an estimate (Codex, or a Claude version that does not report it).
- **The title prefix.** kankan writes 🟢 before the title of a card whose agent's cache is warm (also while it answers) and ⚪ once the cache is presumed expired, the agent took another card or closed. A card no agent took has no prefix. The prefix goes when the card leaves `Q&A` and from every `Q&A` card when the Q&A agents start. kankan removes or replaces only the prefix it wrote: if you edit the title so that it no longer starts with it, kankan leaves your title alone until the card's next change of state. The task given to agents, merge commit messages and `kankan status` show the title without the prefix. The prefixes can be changed with `qa_prefix_warm` and `qa_prefix_cold` ([Appendix B](#appendix-b-configuration-reference)). A title edit made in the same second as a prefix change can overwrite it, or be overwritten.
- **Follow-ups.** Continue the dialogue with a comment, an attachment (file or link), or both. What you add is forwarded to the card's agent within about 20 seconds after it finished its previous answer, all together, in the same agent conversation; kankan replies "forwarded to the agent". What you add while the agent is still answering is forwarded after that answer. You can also type in the agent's tmux session.
- **Long answers** are split into numbered comments (`1/3`, `2/3`, …); each one notifies the card's members.
- **Errors.** When the agent cannot answer because something needs you (for example an attachment it cannot download), the card gets `Error` with a comment; so does an agent that stops without answering. Add a comment (or fix the attachment): the next follow-up removes the `Error` label and the conversation goes on.
- **Asking for a change.** Write "now implement it" (or similar): the agent does not change the code itself. It posts a summary of what to implement as a comment and moves the card to the **bottom** of `Backlog`, where you can still reorder it, put it on `HOLD` or move it elsewhere. From there it is a normal card: an agent implements it following the summary (which prevails over the description, since the description was a question) and the comments, another reviews and integrates it. When your request is ambiguous, the agent asks you to confirm first. If the summary is wrong, drag the card back into `Q&A` and continue the dialogue.
- **Ending a conversation.** Move the card out of `Q&A` (to `Done` or any other list), archive it or delete it: kankan never moves it back. `HOLD` also ends the conversation, but the card stays in `Q&A`; remove `HOLD` and comment to have it answered again. You never need to move a card out of `Q&A` for the next one to be answered. A card taken again later (after `HOLD`, dragged back, or after its agent took another card or closed) gets the whole comment thread, with what you added since the last answer marked as new. When its latest answer is complete and you added nothing since, the agent is not prompted: it waits for your next comment or attachment. A comment you deleted before an agent took the card is not answered.
- **Stops and restarts.** `kankan stop` stops every Q&A agent; `kankan start` (or `kankan up qa=<type>`) starts only `claude-qa`. After a start every card is idle: an answer cut short by the stop is completed (its missing parts posted, nothing repeated), a question whose agent had not started answering is answered, and a card gets an agent again only when you add something newer than its latest complete answer. A comment written while the answer was being written, followed by a restart, counts as already seen: comment again if it needs an answer. `kankan up qa=codex` with Claude Q&A agents running stops them at once, completes the answer they were posting and starts `codex-qa`. A usage limit puts `Resume` on the card, and what you add meanwhile is forwarded on resumption.
- **The Q&A agents never commit.** Each works on its own checkout of the agents' branch, reset for every card. If one commits anyway, its answer is still posted but the card gets `Error` with a comment saying so; the commit is discarded when its next card starts.

`Q&A` cards never enter the seats' lists, so on them you may freely:

- create cards in `Q&A`, reorder them, and move, archive or delete the card under discussion to end its conversation;
- add and remove `HOLD`, add attachments (files, links), write comments.

Attachments of a `Q&A` card are downloaded as for any task and removed when the conversation ends, unless the card was handed over for implementation.

### 5.4 Talking to the agents

| Label | Meaning | What you do |
|---|---|---|
| `HOLD` (you) | do not assign; if in progress, suspend | remove it to make the card eligible again |
| `Question` | the agent asked something (a comment, notified to the card's members) | answer with a **comment** on the card, or in the tmux session |
| `Error` | the agent or kankan needs help | read the comment; fix, then remove the label |
| `Resume YYYY-MM-DD hh:mm` | usage limit until then | nothing |

**kankan upgraded while an agent works.** When kankan is upgraded (for example with `pipx`) while an agent is running, the agent's commands are refused, because its launcher still runs the old kankan. kankan puts `Error` on the card the agent holds with a comment giving both versions and the two commands that restart that agent on the installed kankan: `kankan seat recover <seat> --kill`, then `kankan seat start <seat>`. Nothing is lost: the card stays with the seat and resumes from the work left in its worktree, staged and uncommitted changes included, and kankan removes that `Error` once the agent has restarted.

**Usage limits.** `airesumer.sh` resumes an agent after its usage limit resets. kankan sees the agent working or ready again even while the old limit message is still on screen, as long as a newer prompt or new activity appears below it. A seat you asked to stop (`kankan seat stop`, `kankan stop --graceful`) while its agent waits for a usage limit stops only after its current task; after 30 minutes kankan comments on the card, and `kankan status` shows, the command that stops it now without losing work: `kankan seat recover <seat> --kill`.

**A prompt the agent did not take.** For agents with a status channel, kankan tries to send the prompt or start a new conversation twice. If both attempts go unconfirmed, it keeps the card at the seat and comments with the last lines of the agent's screen. Remove the delivery `Error` label to retry, or follow the comment's instructions to send the prompt from the agent's tmux session. kankan clears the delivery error when it sees the agent working.

Your comment is forwarded to the waiting agent once, and kankan replies "forwarded to the agent". If that reply does not appear, repeat the comment. Comments by any board member are forwarded, except kankan's own and those of people outside the board. On the `Q&A` card under discussion, every comment and attachment you add is forwarded, without waiting for a question ([section 5.3](#53-questions-qa-cards)).

`HOLD` on a card that was already integrated cannot stop it: the card goes to `Done` with a comment telling how to revert it.

**A blocked command.** Even in full-access mode, Claude Code sometimes asks to confirm a dangerous operation (for example `rm` on `*`) and refuses it by itself after a countdown of about 30 seconds, too short to answer from the board. When the agent then stops, kankan puts `Question` on the card with the operation and the prompt's text. Reply with instructions for continuing (for example "do it without `rm`"); your reply is forwarded like any answer. kankan never confirms such an operation itself: to approve one, inspect it in the agent's session (`tmux attach -t ai-<project>-<seat>`) and answer the prompt there.

### 5.5 Blocked cards

When a reviewer cannot resolve a merge conflict safely, it blocks the card: kankan moves the unfinished merge, with exactly the agent's partial resolution, to `~/coding/.kankan/<project>/blocked-<shortLink>` and the card to `Blocked`.

```bash
kankan resolve <shortLink>          # lists the conflicts and opens tmux session kankan-resolve-<project>-<shortLink>
# edit the files, git add, git commit (in the blocked worktree)
kankan resolve <shortLink> --done   # checks the merge, removes the worktree, sends the card back to review
```

A reviewer also blocks a card for an objection about its content, for example a design it judges unsafe; then there is no merge in progress, and `kankan resolve <shortLink>` only says so. The block comment on the card tells how to resolve and how to overrule it.

To overrule a block, first comment your decision on the card, for example "The security trade-off is accepted as specified. Integrate.": the next reviewer reads the card's comments, follows a board member's answer to a block and does not block again for the issue it settles (it may still block for a new reason). Then send the card back to review:

- **drag it** from `Blocked` to any seat's `Implemented` list, when it was blocked without a merge in progress (a card whose merge is unfinished gets "merge not completed" and waits); a reviewer of the other type takes it;
- or run **`kankan resolve <shortLink> --done`**, which is the only way after finishing a merge by hand.

Do not drag it to a `Review` list: that list holds the cards a reviewer is working on.

### 5.6 Logged-out agents: the `Login` card

When an agent's login ends (an expired token, a changed password, an ended subscription), kankan pauses the whole project: no seat of any type starts a card, no `Q&A` conversation opens, and agents working on a task are suspended where they are. Cards keep their labels and lists, and your comments wait in order. A card named **`Login`** appears at the top of the `kankan` list: it says which agent type is logged out since when, which tasks wait, and how to sign in. Trello notifies its members of each comment kankan posts there.

Sign in in one of these ways:
- **From the board** (board admins only): reply `login` on the `Login` card (`login claude` or `login codex` when more than one type is concerned). kankan runs the agent's login command on the machine and replies with a fresh sign-in link. For Claude Code, open the link, sign in, and if the page shows a code reply `code: <the code>`. For Codex, open the link and enter the code kankan shows; nothing to reply. A link is valid for `login_attempt_minutes` (15); reply `login` again for a new one. Whoever opens the link chooses the account the agents use, so on a board readable by people you do not trust, sign in from a terminal instead.
- **In a terminal of the machine:** `claude auth login` (or `codex login --device-auth`), or `/login` in an agent's session (`tmux attach -t ai-<project>-<seat>`). kankan notices the new login within `login_poll_minutes` (2).

After the login kankan restarts the agents of that type, sends each its task again (the work already done on the branch is kept), resumes the others, comments "agents resumed" and archives the `Login` card. If the agent refuses the login again right after signing in, kankan does not restart it by itself again: reply `login` to sign in again, or `resume` to retry with the current login.

Claude Code warns a day ahead (`Your login expires in 1 day`): kankan then opens the `Login` card without pausing anything, so you can renew the login with `login claude` before the tasks stop. `kankan status` shows `paused: login needed (claude)` and, per seat, `logged out since …`, `waiting for login` or `login expires in …`.

### 5.7 Problems of the agents: the `Alerts` card

Some problems stop agents without belonging to one card. kankan posts each of them as a comment on the `Alerts` card at the top of the `kankan` list:

- a launcher stopped by a configuration problem (for example the `Q&A` list or a workflow list archived, an invalid `agents.json`): the seat stays stopped until you fix the problem and run `kankan up`;
- a launcher that failed and is restarted, and a seat given up after 5 failures in 10 minutes;
- the board bound to another clone (the seat stops after its task; run `kankan init` to bind it again);
- an agent command that refused to run because the agents run a different kankan than the one installed, for example after an update (run `kankan stop`, then `kankan start`);
- `kankan up` failing at boot (`kankan autostart`).

Each comment names the seat, the problem in the words of the message in the agent's session, what to do, the machine and the kankan version. kankan makes the board's admins and normal members members of the card when it creates it, so Trello notifies them of each alert; leave the card to stop receiving alerts. A problem that repeats keeps a single comment whose first line counts the occurrences (`+3 since 2026-11-22 10:15 UTC`); the same alert is posted at most once every `alert_min_interval_minutes` (5), and again at once after `kankan up`, `kankan start` or `kankan agent`. kankan keeps its latest 30 alerts.

You never have to answer on the card: kankan does not read replies there. Delete comments or archive the card at will: the next alert creates a new card. Problems of one card stay on that card (`Error`, `Question`, `Blocked`). When Trello is unreachable, an alert is only written to the audit log.

## 6. Merging agent work

The agents integrate into `kankan-agents`; only kankan moves it, so never check it out (`init`, `up` and `doctor` warn if you do). `main` and all your other branches are yours: check them out, commit and pull as usual.

- **Take the agents' work:** on your branch, `git merge kankan-agents`. From another clone (with `push_main` on): `git pull origin kankan-agents`. Never push to `kankan-agents` yourself: the `pre-push` hook blocks it in the kankan clone only.
- **Give the agents your work:** `kankan merge-request [<mergeFrom>]` (default: your `main`) creates a card at the top of `Backlog`, "Merge branch `<mergeFrom>` into kankan-agents", naming the exact commit to merge. An agent merges it and resolves conflicts, an agent of the other type reviews and integrates it. If you work in another clone, push `<mergeFrom>` first and use `--remote`. `--bottom` queues it after the other cards.
- **See how far apart they are:** `kankan status` prints `kankan-agents is N commits ahead / M behind main`; `kankan doctor` warns when an integration has waited more than 7 days for you to merge it.

If you want agents to integrate straight into `main`, answer `main` at `kankan init`; then keep `main` **not** checked out while they work, because kankan advances it directly.

### Per-card integration branches in the phase workflow

This feature is planned for the phase workflow. The current seat-based workflow uses the commands above.

To keep a piece of work on its own branch, add `integration:<branch>` to each card before kankan creates its card branch. kankan creates a missing integration branch from the default integration branch (`kankan-agents` unless you configured another name). Unlabelled cards keep integrating into the default branch.

- `kankan merge-request [<source>]` creates a card that merges the source into the default integration branch. The source defaults to your user branch. To bring work back from a per-card integration branch, run `kankan merge-request <branch>`.
- `kankan merge-request [<source>] --into <branch>` creates a card labelled `integration:<branch>` that merges the source into `<branch>`. The source defaults to the default integration branch. kankan creates a missing target and refuses an existing target it did not create. If you started the work on your own branch, run `kankan merge-request <your-branch> --into <new-branch>` and use `integration:<new-branch>` on the follow-up cards.

Both forms record the exact source commit when you make the request. `--remote` uses the source on `origin`, and `--bottom` queues the card at the bottom of `Implementation`. The `Integration <branch>` card in the `kankan` list also lets you request either direction of the merge between that branch and the default integration branch.

## 7. Diagnostics

```bash
kankan status             # seats (alive, free, dead, unavailable), launcher state, current task, waiting cards, the Q&A agent
kankan claims             # card refs: phase, holder, age, branch
kankan doctor             # installation and project checks, fixes and manual steps; --no-fix, --offline
kankan reconcile          # report inconsistencies, including attachment directories of cards no longer in progress
kankan reconcile --fix    # repair only the certain cases; also removes those attachment directories
kankan adapter check codex-1          # screen classification, status channel settings and last event
kankan adapter check saved-screen.txt --type codex
```

For a seat with a status channel, `kankan status` shows the last status and its age, for example `(status: busy 12s ago)`. It shows `(status: silent)` when the seat has fallen back to reading the screen for this agent process. In JSON, the seat row includes `status_last` (the status, the agent's raw value and a Unix timestamp, or `null`) and `status_silent`. Use a seat name with `kankan adapter check` to see the last status event alongside the screen classification and channel settings.

`kankan status` shows the Q&A agents: each with its card, its state and its prompt cache (warm until a time, exact or estimated, or cold), and the `Q&A` cards waiting for an agent, with a warning when the `Q&A` list is missing or when cards wait and no Q&A agent runs. In `kankan status --json` this is the `qa` object (`null` when neither a Q&A agent nor a `Q&A` list is configured): `seat`, `liveness`, `launcher_state`, `card`, `short` and `turn` describe `<type>-qa`, `queue` is the number of other open cards in `Q&A`, `warning` a message or `null`, `pool` lists every Q&A agent (`seat`, `liveness`, `launcher_state`, `card`, `short`, `title`, `cache`, `until`, `exact`) and `waiting_cards` the cards waiting for an agent (`card`, `short`, `title`, `wait_key`).

`kankan reconcile` does not report a Q&A card in `Done` as missing a merge, unless it was handed over for implementation afterwards.

When you move a card that an agent gave back (to `Backlog`, or `Blocked` for a conflict) to another list, for example `Ideas`, kankan accepts it: the running agents stop expecting the card in its old list within a cycle, and `kankan reconcile --fix` does the same while none runs. A card you move this way into an agent's list, `Blocked` or `Done` stays reported, because it is not where kankan's workflow puts a card that nobody holds.

Every agent command answers with `--json` an envelope `{"ok", "status", "message", "data"}` and an exit code (0 success, 10 no_work, 11 already_claimed, 12 ineligible, 13 main_moved, 14 needs_action, 15 on_hold, 20 network_error, 21 trello_error, 30 needs_reconciliation, 31 not_owner, 40 config_error, 41 usage_error, 50 internal_error). The audit log is `<git dir>/kankan/log.jsonl`.

### 7.1 Troubleshooting

To see what kankan has been doing, read the **audit log** `<git dir>/kankan/log.jsonl` (`.git/kankan/log.jsonl` in an ordinary clone). It is the history of the whole project: the launchers write it, and so do the agent commands, seat recoveries and administration commands. Each line is a JSON object with the time (`ts`), the event name (`event`), the process (`pid`), the seat (`seat`) and the event's own details. The launchers record, for example, their state changes (`launcher_state`), what they type in the agent's pane (`pane_write`) and the dialogs they answer (`dialog_answered`, `trust_answered`), the suspension requests and signals they receive (`suspend_requested`, `signal_received`), their stops (`stop_honoured`, `stop_yield`, `idle_exit`), the loss of their seat or of the board binding (`lease_revoked`, `registry_lost`) and their failures (`tick_failed`, `label_failed`, `settings_refresh_failed`). The Q&A agent's launcher adds `qa_…` events. Reading the log changes nothing.

Run these commands from the project's clone ([jq](https://jqlang.org/) formats and filters the JSON lines):

```bash
tail -f .git/kankan/log.jsonl | jq -c .                       # follow live
jq -c 'select(.seat=="claude-1")' .git/kankan/log.jsonl         # one seat
jq -c 'select(.event=="launcher_state")' .git/kankan/log.jsonl  # state changes only
```

Some information is not in the audit log:

- **The tmux session.** When a launcher stops because of an error, or the supervisor restarts it ("the launcher exited with code N; restarting…"), the message appears in the session `ai-<project>-<seat>`: watch it with `tmux attach -t ai-<project>-<seat>`; the message is lost when the session closes. The same message is posted on the `Alerts` card ([section 5.7](#57-problems-of-the-agents-the-alerts-card)), except for network errors.
- **`kankan status`** shows each seat's current launcher state and task.
- **Autostart.** When the agents were started at boot by `kankan autostart`, the output of that `kankan up` is in the systemd journal: `journalctl --user -u kankan-up@<project>.service`.

## 8. Updating kankan

1. **Pull the latest code and compare versions.** Use the kankan source clone you installed from. Pulling updates that clone while your agents continue using the copy installed by pipx.

   ```bash
   git -C ~/tools/kankan pull --ff-only
   cat ~/tools/kankan/kankan/VERSION
   kankan --version
   ```

   After the pull succeeds, compare the number in the `VERSION` file with the number printed by the installed command. **If they match, you’re done.** If they differ, continue below.

2. **Pause each project that has running agents or autostart enabled.** In each such project clone, run the following commands, substituting its path. Confirm the stop and wait for it to finish before reinstalling. Agents finish their current work, and kankan records the settings it needs to restart them.

   ```bash
   cd ~/work/myproject
   kankan stop --graceful
   ```

3. **Reinstall once and verify the installed version.** Run these commands from any directory. Plain `pipx install` skips an existing installation, so use `--force` to install the copy you just pulled.

   ```bash
   pipx install --force ~/tools/kankan
   kankan --version
   ```

   Check that the installed version now matches the file from step 1.

4. **Resume each project you paused in step 2.** Return to its project clone and run the commands below. `kankan start` restores the agents and re-enables autostart if it was enabled. Check that the expected agents appear in the status output.

   ```bash
   cd ~/work/myproject
   kankan start
   kankan status
   ```

## 9. Advanced usage

### 9.1 Keeping agents running after logout and reboot

The agents run in tmux sessions of your user. On systemd systems, two settings decide whether they outlive your login session: `KillUserProcesses=no` keeps the sessions alive when you log out, and lingering lets `kankan autostart` start the agents at boot, before you log in.

On systemd systems, check the **running** logind setting and your user's lingering status:

```bash
busctl get-property org.freedesktop.login1 /org/freedesktop/login1 org.freedesktop.login1.Manager KillUserProcesses
loginctl show-user "$USER" -p Linger
```

The first command should print `b false`, meaning `KillUserProcesses=no`. If it prints `b true`, create a logind configuration override:

```bash
sudo mkdir -p /etc/systemd/logind.conf.d
printf '[Login]\nKillUserProcesses=no\n' | sudo tee /etc/systemd/logind.conf.d/99-kankan.conf
```

Reboot at a convenient time to apply the setting, then repeat the `busctl` check. To inspect the main configuration and overrides together, run `systemd-analyze cat-config systemd/logind.conf` ([logind configuration reference](https://www.freedesktop.org/software/systemd/man/latest/logind.conf.html)).

`Linger=yes` is needed only for starting agents at boot before login. Enable it for your user and check the result:

```bash
sudo loginctl enable-linger "$USER"
loginctl show-user "$USER" -p Linger
```

To turn lingering off, run `sudo loginctl disable-linger "$USER"` ([loginctl reference](https://www.freedesktop.org/software/systemd/man/latest/loginctl.html)). Lingering keeps the user service manager available; after binding your project, use `kankan autostart enable` to configure the agents to start ([section 4.1](#41-starting-agents)).

### 9.2 Manual administration

These commands repair situations that kankan does not resolve by itself. You rarely need them: `kankan status`, `kankan claims` and `kankan reconcile` ([section 7](#7-diagnostics)) tell you when you do.

```bash
kankan release <card> --force        # park a card's ref; the card stays where it is
kankan seat recover <seat> [--kill]  # a seat that is alive but stuck; --kill terminates its pane session first
kankan seat remove <seat> [--graceful] [--yes]   # in any state; its cards go to the rest of the board
kankan purge-remote [--remote origin]  # delete refs/agent-* pushed by mistake
```

- **`kankan release <card> --force`** takes a card away from the seat that holds it (its ref is parked) and leaves the card where it is, with a comment. Use it when `kankan claims` shows a card held by a seat that will not finish it, for example a seat you cannot bring back, and you want other agents to take the card. Nothing moves a released card for you, and since no seat holds it any more the golden rule ([section 5.2](#52-task-cards)) no longer applies to it: move it yourself to `Backlog` to have it implemented again. A released card in an `Implemented` list stays there and can be reviewed again by an agent of the other type.
- **`kankan seat recover <seat> [--kill]`** frees a seat whose agent is alive but stuck: kankan does not recover such a seat by itself, and the card shows it with `Error` after `idle_ready_minutes` of inactivity. Look at its tmux session first; when the agent cannot be brought back there, recover the seat. Its session loses the seat and the cards it held get a comment; start the agent again (`kankan up` or `kankan seat start <seat>`) and it continues them. `--kill` first terminates the seat's tmux session and its processes; use it unless you have closed that session yourself, since `kankan agent --seat` refuses a seat whose tmux session is still open. A dead seat (its tmux session is gone) needs none of this: the next `kankan up` or `kankan agent` recovers it.
- **`kankan seat remove <seat> [--graceful] [--yes]`** deletes a seat you no longer need, for example after reducing the number of agents of a type for good, whatever its state: there is no need to stop it first. Its cards go to the rest of the board: a card it was implementing to the top of `Backlog`, where the next implementer continues from the work committed on its branch; a card it was reviewing back to its implementer's `Implemented` list; its finished work waiting for review to the `Implemented` list of another seat of the same type (else of any other work seat, still reviewed only by the other type; else to `Backlog`); a card already integrated to `Done`; a card on its way to `Blocked` or another list to that list; anything else in its lists to the top of `Backlog`. Each moved card gets a comment, keeps `HOLD`, and loses the `Question`, `Error` and `Resume` labels the seat had set. Then its lists are archived, its worktree deleted and it leaves the configuration; autostart is lowered so that the next boot does not create it again. By default the agent is stopped **now**: when the seat holds cards, kankan lists them with their destination and asks for confirmation, because a task in progress is interrupted and uncommitted changes in its worktree are lost (`--yes` answers, and is required from a script). With **`--graceful`** nothing is asked: the seat takes no new card, finishes the ones it holds (starting its agent if it is stopped), then exits and the removal completes; the command shows the agent's progress, Ctrl-C only stops the waiting, and `kankan up` restarts such a seat after a reboot until it has finished. Running `seat remove` again while a graceful removal runs tells you so: with `--graceful` nothing changes, without it kankan asks whether to remove the seat now instead. For the Q&A seat (`<type>-qa`) no card moves: the `Q&A` list belongs to the board, and the active conversation ends (with `--graceful`, after the current answer); the card stays in `Q&A` with its whole thread.
- **`kankan purge-remote [--remote origin]`** deletes the card claims (`refs/agent-*`) from a remote after they were pushed there by mistake, for example with `git push --mirror` or a push of all refs. They belong only in the clone ([section 9.5](#95-moving-a-board-to-another-clone)).

All of these are recorded in the audit log. A command started before them (for example an `integrate`) can no longer change anything (`not_owner`).

### 9.3 Model and effort in depth

This section completes [section 4.2](#42-model-and-effort).

**Checking a combination.** The agents are updated independently of kankan, so a combination can stop working. Before a combination is first used, and after each update of an agent, kankan checks it with a tiny request to that agent (a few thousand tokens), run without your `CLAUDE.md`/`AGENTS.md` files, memory, tools or plugins. If the agent rejects it, the setting card gets `Error` with the agent's message, and that agent type takes no task of that role until you tick another combination or the CLI version changes; its other role and other agent types continue. A timed-out check stays unverified and is retried after 10 minutes by default. `kankan status` distinguishes rejected and unverified pairs. Checks run in the background, so HOLD and stop requests remain responsive.

kankan keeps only its latest 10 comments on each setting card; yours stay. Do not move the setting cards out of the `kankan` list: a card moved to `Backlog` becomes a task. If you delete a setting card, the last values stay in use and `kankan doctor` recreates it.

**Seeds.** When kankan creates the cards it ticks the **seed** values, one per agent type and role. The first time, `kankan init` (or `kankan doctor`) asks you for each of them, listing the combinations with the most powerful first:

```
Default model and effort for claude, implementation (affects speed and cost):
  1 fable · max     2 fable · xhigh   3 fable · high   …
  9 opus · max      a opus · xhigh    b opus · high    …
Press a key:
```

Press the key of your choice. kankan saves it in `~/.config/kankan/agents.json` ([section 9.7](#97-adapters)), where you can change it later:

```json
{"claude": {"seed": {"implementation": {"model": "sonnet", "effort": "high"}, "review": {"model": "opus", "effort": "high"}}}}
```

Run `init` and `doctor` in a terminal the first time: from a script they cannot ask, and they stop with the manual step for setting seeds. `agent` and `up` never ask: they need a seed only for a type and role with no recorded valid board value. Seeds never replace a valid board selection. Invalid seeds are refused even when board values exist. If Codex's model list stops offering a seeded combination, the seed counts as missing: `kankan doctor` says so and asks for a new one.

`doctor --offline` reads cached selections and checks; `doctor --no-fix` asks nothing, starts no model checks, and changes no files or board data. Online fixing `doctor` refreshes catalogs, repairs missing setting cards and synchronizes their items without choosing a replacement for an invalid existing selection.

`kankan init` and `kankan doctor` print the values they tick and where they come from, and `doctor` always prints the model and effort in use per role and agent type. `kankan status` shows the model and effort each running agent was started with, and the comment kankan writes when it takes a card names them.

### 9.4 The test command

The test command is an optional quality step: it ensures that all tests are run before a change is integrated. If you omit it, agents will run the tests of their choice with no deterministic assurance that any test actually run. If you use it, the test will always be run.
When not sure, don't provide a test command at initialization time: it can easily be provided later (see below).

- **Without a test command**, the agents choose. kankan tells the implementer and the reviewer to run the project's tests, but each agent picks which tests to run and how. kankan does not check that they ran or that they passed.
- **With a test command**, the run is deterministic. kankan itself runs the same command on the exact commit it is about to integrate, and refuses to integrate unless it passes. The agents still run tests of their own as well.

The test command is the shell command that runs your project's automated tests, for example `pytest -q`, `npm test`, `./gradlew test` or `make test`. `kankan init` saves it as `test_command` in `<git dir>/kankan/config.json`. It stays in your clone and cannot be set from the board.

Leave it empty if the project has no automated tests, or if they cannot run unattended, or if running them is too expensive. Setting it has a cost: the whole command runs on every card, whatever the card changed. A long suite makes every integration wait for it, even after a one-line change, and the agents may already have run some of the same tests.

**How to write it.**

- It runs unattended: no prompts, no watch mode (for example `vitest run`, not `vitest`), no GUI.
- Its exit code must be non-zero when any test fails. Chain steps with `&&`, not `;`, so an earlier failure is not hidden.
- It runs from the root of a fresh worktree: use relative paths, and do not rely on untracked files in your main checkout (such as a local `.env`). Install dependencies in the command if needed (for example `npm ci && npm test`).
- Any file it writes (build output, coverage, caches) must be ignored by `.gitignore`. Otherwise the worktree is no longer clean and the result is not recorded.
- It must finish within `test_timeout`, and it must not rely on background services outliving it: start and stop them inside the command.
- For anything complex, put the steps in a script in the repository and use that as the command (for example `sh check.sh`).

**Changing it later.** Run `kankan init` again: it shows the current command in brackets. Press Enter to keep it, or type a new one. An empty answer keeps the old value, so to clear the command, set `test_command` to `""` in `<git dir>/kankan/config.json`.

### 9.5 Moving a board to another clone

A board is bound to one clone at a time ([section 3.1](#31-kankan-init)). `kankan init --takeover` binds it to the clone where you run it instead. The other clone's agents notice it at their next cycle and stop, interrupted wherever they are.

kankan keeps part of its state only in the clone, never on Trello or on `origin`: the card claims (`refs/agent-*`), the implementation branches, the `blocked-…` worktrees of [section 5.5](#55-blocked-cards) and, unless `push_main` is on, the agents' integration branch. A takeover leaves all of that behind. To move a board without losing work:

1. In the old clone, run `kankan stop --graceful` and wait: each agent finishes its current task ([section 4.3](#43-pausing-work)). A plain `kankan stop` would interrupt them mid-task.
2. Let the cards in the seats' `Implemented` lists be reviewed and reach `Done` before stopping, or accept that they are implemented again; resolve the cards in `Blocked` with `kankan resolve` in the old clone, or accept the same.
3. Push the old clone's integration branch to `origin`: `KANKAN_PUSH=1 git push origin kankan-agents` in the old clone (the variable lets this one push past its `pre-push` hook, which otherwise refuses pushes to the agents' branch). The new clone adopts `origin/kankan-agents` when it creates its integration branch; if the new clone already has its own `kankan-agents` (it was bound before the push), hand the old work to the agents in the new clone instead: `git fetch origin`, `git branch old-agents origin/kankan-agents`, `kankan merge-request old-agents`.
4. In the new clone, run `kankan init <board-url> --takeover`.

Before binding, `--takeover` checks the board and the remote. When cards are still in seat lists or in `Blocked`, or `origin` has no integration branch, it lists them with what to do and asks `Take over anyway? [y/N]`; declining leaves the board unchanged. When nothing is found it proceeds without asking.

After a takeover that left cards behind, run `kankan reconcile --fix` in the new clone (`kankan doctor` points to it). It moves each card left without a claim, in a seat list whose agent is not running or in `Blocked` without its worktree, back to the **top** of `Backlog` with a comment. The card keeps its description, comments, attachments, labels and dependencies, and is implemented again from scratch: the work done on it in the old clone is lost unless you recover it from there yourself.

### 9.6 Starting over: kankan destroy

`kankan destroy` brings the project back to the state before `kankan init`, so that you can start again from scratch. It is irreversible: use it only when you really want to throw away everything kankan created for this project.

**What it removes**

- On the board: every card of `Backlog`, `Done`, `Blocked`, `Q&A`, `kankan` and of the seats' lists, archived cards included (they are deleted, not archived); the seats' lists, which are archived because Trello cannot delete lists; the `Resume YYYY-MM-DD hh:mm` labels, except one that a card outside kankan's lists still carries; and the `kankan-registry` block of the board description (the rest of the description stays; a newline that ended the text just before the block is not restored).
- In the clone: the seats' worktrees and the `blocked-…` worktrees (ignored files in them included), the `refs/agent-*` refs, kankan's project state in `<git dir>/kankan/` (configuration, seat state, audit log, downloaded attachments, Q&A records), kankan's `pre-push` hook (only when it is exactly the one kankan installed and sits in this repository's own hooks directory), the `kankan.integrationBranch` git setting and kankan's lines in `<git dir>/info/exclude`.

**What it keeps**

- the default agents (seed) in `~/.config/kankan/agents.json` and everything else in the kankan user config folder because these are shared by all user projects. You can delete the folder manually if nothing else uses it.
- The lists `Backlog`, `Done`, `Blocked`, `Q&A` and `kankan` (empty, with their current names) and the labels `HOLD`, `Question` and `Error`. The next `kankan init` looks for the standard names with the configured prefix or without a prefix. If you customized those names, rename them back first for `init` to find them.
- Everything on the board that kankan does not know: your own lists, cards and labels, and `Resume…` labels that are not kankan's.
- A `pre-push` hook in a hooks directory shared with other repositories (a global `core.hooksPath`), even kankan's own: the other repositories may still use it.
- Every git branch, including the agents' integration branch, which holds the work merged so far; other worktrees you created; your credentials, `~/.config/kankan/` and `~/.cache/kankan/`; kankan's empty lock files in `<git dir>/kankan/`, which a finished cleanup leaves there.

**How to run it**

1. Stop the agents first: `kankan stop`. `destroy` refuses, and lists what is still active, while an agent runs, a tmux session of the project is open or autostart is installed. It never stops agents itself.
2. Run `kankan destroy` in a terminal. It prints what it will delete, archive, remove and keep.
3. If a worktree holds work that no branch keeps (uncommitted changes, a merge, rebase or cherry-pick in progress, commits on a detached HEAD that no branch reaches, checked-out submodules, or the files of an interrupted `kankan block`; for a worktree whose directory you already deleted, the changes still staged in its index and the submodule repositories git keeps for it), it prints where, and the commands to inspect, revert or keep that work: for example `git -C <path> status`, `git -C <path> restore --staged --worktree .` or `git -C <path> switch -c <name>` followed by `git -C <path> add -A` and `git -C <path> commit`. Then it asks you to type `discard uncommitted work`; press Ctrl-C instead to deal with the work first and run `kankan destroy` again. Ignored files (build output, `node_modules`, `.env`) are deleted with the worktrees without this question; the inventory counts them.
4. It asks you to type `destroy <board name>`. The board name is the title shown at the top of the board in Trello, not the name in the board URL, which can be an older name after a rename. The comparison is exact, case included; spaces at both ends are ignored. A wrong answer, an empty answer, Ctrl-C or the end of the input cancels: nothing changes.
5. It deletes cards and cleans up the board, then the rest, in this order, printing each step: the board, the worktrees and refs, the hook, the git setting and the exclude lines, and the project state last. The report ends with the command to start again: `kankan init <board-url>`.

From a script, pass each phrase with `--confirm`, once each and in any order: `kankan destroy --confirm "discard uncommitted work" --confirm "destroy My Board"`. Quote each phrase as one argument: without quotes, `destroy` stops with a usage error that does not repeat what you typed. A phrase that is missing or wrong stops with a usage error and nothing changes. There is no `--yes`.

**The integration branch.** The branch `kankan-agents` (or the name you chose) is kept, and the next `kankan init` reuses it with all the work merged so far. The report says whether it exists locally, on `origin`, or both; it asks `origin` without using your saved credentials, so a remote that needs a password shows "on `origin`: unknown". If you chose another name, the next `init` proposes `kankan-agents`: type your name there to reuse the branch. To start from a clean branch instead, run the commands that `destroy` prints for your repository (it prints none when the integration branch is also your own branch); they never run automatically.

**Interruptions.** Running `kankan destroy` again is always safe: it handles what is left and treats what is already gone as done. The project configuration is deleted last, so a run interrupted during the destruction (Ctrl-C, a network error) can be completed by running the command again. When nothing is left it says "nothing to destroy".

**When it cannot touch the board.** If the board is bound to another clone, if the board cannot be read (it was deleted, you lost access, or the credentials are invalid), or if there is no usable configuration, `destroy` removes only the local state, after you type `remove local kankan state`. For a board that cannot be read, clean it by hand if it still exists: delete kankan's cards, archive the seats' lists, delete only the labels named exactly `Resume YYYY-MM-DD hh:mm` that no card outside kankan's lists carries (archived cards included), and remove the `kankan-registry` block from the board description.

**When it refuses.** Nothing is changed in these cases, and the message says what to do: Trello does not answer while the board is being read (try again later; if it stops answering during the deletion, the deletions already made stay done, nothing local is removed and running the command again finishes the job); the board description holds a damaged `kankan-registry` block, for example two `registry-id` lines (fix or remove it by hand); Trello returns contradictory data for an archived card, or the board has 1000 or more archived cards (delete or restore some in Trello); an agent ref (`refs/agent-*`) is a symbolic ref (the report gives the `git update-ref --no-deref -d <ref>` command); `<git dir>/kankan`, its `seats` folder, its `project.lock`, a seat's lock or process file or the audit log is a symbolic link or not a plain file or folder, or the audit log has a second hard link (remove the link itself with `rm`, without a trailing slash); the worktree root you configured is inside `<git dir>/kankan`, or the other way round, or a git worktree lies inside `<git dir>/kankan` (first move your worktrees and files out of it with `git worktree move` or `mv`, then set `worktree_root` elsewhere, or clean by hand); the index of a worktree whose directory is gone cannot be read; the repository stores its refs in the reftable format (clean kankan's state by hand). While the questions are open, other commands can still run; just before the first change `destroy` checks everything again, and stops with nothing changed (run the command again) when the board was renamed or rebound, a card was added to or moved between kankan's lists, a `Resume` label appeared, a seat list was reopened, the configuration changed (a seat was created, `kankan init` ran), an agent ref changed, an interrupted `kankan block` left new files, or a worktree was added or removed. Typing `discard uncommitted work` covers only the work that was shown: new work elsewhere stops the run the same way, while edits inside a worktree you confirmed for discard are discarded with it. A worktree that becomes dirty only after that check is caught when it is removed, after the board cleanup, either by `destroy`, which inspects each worktree again just before removing it, or by git's own final check: `destroy` then stops, the worktree and the local state are kept, and running `destroy` again finishes. During the board cleanup, each card is read again just before it is deleted: a card someone moves out of kankan's lists meanwhile is left where it is and reported as skipped; a `Resume` label that a card outside kankan's lists starts carrying is kept; a card that someone adds to kankan's lists stops the run before the registry block and the local state are removed, so that running `destroy` again deletes it.

### 9.7 Adapters

How kankan reads each agent's screen (ready, working, usage limit, trust window, known dialogs) is defined by adapters. Override only what changes in `~/.config/kankan/agents.json` (user) or `<git dir>/kankan/agents.json` (project), for example:

```json
{"codex": {"queue_while_working": true}}
```

`full_access` lists the arguments the agent's `command` must contain: kankan runs every agent in **full-access mode** (Claude Code with `--dangerously-skip-permissions`, Codex with `--dangerously-bypass-approvals-and-sandbox`), because a permission prompt or a sandbox stops the agent in the middle of a task (Codex's sandbox, for example, blocks the network kankan needs to reach Trello). If you override `command`, keep those arguments: otherwise `kankan up` refuses to start the agent and `kankan doctor` reports it.

`models` **replaces** the inherited model list, preserving the order you write. It lists each model with the efforts it accepts, the most powerful first (this order is used wherever kankan lists the combinations), which make the items of the setting cards' checklists ([section 4.2](#42-model-and-effort)); `seed` is the combination ticked when the cards are created, and `exit_command` the command kankan types to end the agent before restarting it with another model or effort. When a new model comes out, add it with its efforts to `models` in your `agents.json`; `kankan doctor` then adds it, unticked, to the checklists.

Codex normally discovers its account model catalog through the installed CLI, cached per CLI version; an explicit `models` override takes precedence. Claude uses its shipped list or your override. Each model has an `efforts` array. At most 61 combinations fit the one-key seed picker. Startup and shutdown timeouts are configured locally with `start_timeout_seconds` (120) and `exit_timeout_seconds` (20); probe timeouts and retry intervals use `model_check_timeout_seconds` (90) and `model_check_retry_seconds` (600).

The Codex adapter's `status` setting gives kankan the agent's own startup and prompt-delivery events. Its `settle_seconds` (2) is the wait after the last ready event, `confirm_seconds` (15) is the time allowed for each write, and `silent_seconds` (20) is the time kankan waits for a first event once the screen looks ready. Set `"status": null` in the Codex override to rely on the screen.

`login_check` is the command `kankan doctor` runs to see whether an agent is logged in (exit 0 = logged in): `claude auth status` and `codex login status` by default; set it to `[]` to skip the check.

The login keys ([section 5.6](#56-logged-out-agents-the-login-card)): `logged_out` (patterns of a logged-out screen; for Codex, whose `login_check_confirms` is `false` because `codex login status` reads only the stored login, they count only on a screen that also matches every `logged_out_layout` pattern), `login_expiring` (the advance warning, with a group `left`), `login_command` (run for `login` from the board; `["claude", "auth", "login", "--claudeai"]` and `["codex", "login", "--device-auth"]`), `login_url` (the sign-in link in its output), `login_user_code` (a code the user enters in the browser, group `code`; Codex), `login_code_prompt` (the request for a code pasted back; Claude Code), `login_files` (the stored login, `${VAR:-default}` and `~` allowed; a change lets kankan try Codex again), `login_restart` (`true`: restart the agents after the login). `prompt_line` lists the patterns of a prompt line in the agent's screen (a submitted message or the input line): a usage-limit message with two such lines below it, or with work shown below it, is old and no longer counts. `harness_prompt` lists the patterns that all match on a confirmation the agent CLI answers by itself after a countdown, and `harness_operation` extracts the operation (group `op`) shown in the card's question ([section 5.4](#54-talking-to-the-agents)).

See [`docs/adapter-notes.md`](adapter-notes.md) for what was observed on the installed agent versions.

### 9.8 Board polling

While agents run, kankan checks the board at regular intervals. Three settings in `config.json` ([Appendix B](#appendix-b-configuration-reference)) set how often:

| Setting | Default | What it checks |
|---|---|---|
| `poll_seconds` | 60 s | New cards for the implementation and review agents; cards you moved, archived or put on `HOLD` while an agent works on them; your answer comments on a card waiting for you. |
| `qa_poll_seconds` | 20 s | New `Q&A` cards to give to a Q&A agent; your follow-up comments and attachments on a `Q&A` card. |
| `settings_poll_seconds` | 20 s | Changes to the model and effort setting cards ([section 4.2](#42-model-and-effort)). |

**Changing the values.** `kankan init` writes the three values into the clone's `<git dir>/kankan/config.json`, and kankan uses what the file says: a new default does not reach a clone set up earlier (a clone made before kankan 0.1.28 has 120, 30 and 30 seconds). To change them:

1. Stop the agents: `kankan stop`.
2. Edit `<git dir>/kankan/config.json` (usually `.git/kankan/config.json` in the project clone) and set the values as whole numbers of seconds, for example `"poll_seconds": 60`, `"qa_poll_seconds": 20`, `"settings_poll_seconds": 20`. Removing a key gives it the default.
3. Start the agents again: `kankan start`. Each agent reads the file when it starts; a malformed value stops every command with `config_error` and the reason.

**Reads are shared.** A setting says how old the board data an agent acts on may be, not how often Trello is asked. kankan keeps what it reads in a cache shared by all the agents of the project. When an agent checks the board and another agent read the same data recently enough, the cache answers and no request is sent to Trello. The new comments of every card come from a single read of the whole board, so watching comments costs the same for one card or many. In practice, the board is read about as often as the shortest setting in use, however many agents run. Commands (`status`, `task`, a claim, …) always ask Trello directly.

**Shorter intervals:**

- Faster reactions: kankan sees a change within one to two intervals, so a reply to an agent's question arrives within about two minutes with the 60-second default and a `Q&A` follow-up within about 40 seconds.
- More Trello requests, but only when the new value is the shortest in use; a shorter `poll_seconds` costs nothing while a Q&A agent already reads the board every 20 seconds. Each board read downloads the whole board, which matters on a large board or a slow link.
- More work on your machine: an agent with nothing to do checks the board at every interval.
- Trello allows about 100 requests every 10 seconds per account token, shared by every project that uses that token. At the defaults kankan uses a small part of it; intervals of a few seconds, with several projects on the same account, can reach it, and Trello then refuses requests for a while.

**Longer intervals** save requests and work, but only if no other agent reads more often, and every reaction is slower: new cards wait longer to be taken, and your answers to agents arrive later.

## 10. Limits

- The agents run in full-access mode: no permission prompts and no sandbox, with all the rights of the user running kankan. Use a dedicated user or machine (a VM or a container) if that is too much for your environment.

- Daemons that detach from the agent's terminal session (for example the Gradle daemon) are not terminated when a dead seat is recovered; processes still running in the seat worktree are reported in the audit log (`seat_escapees`).
- Human changes to a card's list are honoured on a best-effort basis; `reconcile` reports leftovers.
- If the agents integrate into a branch you have checked out (the old `main` setup), your files fall behind when it advances.
- Exclusion between two clones bound to the same board relies on the registry check; it is not absolute.

## Appendix A. Command reference

The commands you run yourself, in the project clone unless stated otherwise. Agents learn their commands (`task`, `done`, `sync`, `verify`, `integrate`, `note`, `ask`, `fail`, `block`, `yield` and the Q&A answer commands) from the `kankan-workflow` skill.

Every command accepts `--json`, which prints the result as the envelope `{"ok", "status", "message", "data"}` instead of text; the exit codes are listed in [section 7](#7-diagnostics). `kankan --help` and `kankan <command> --help` print the same options.

### Setup

**`kankan skill install [--force]`** links each bundled skill by name into `~/.claude/skills` and `~/.codex/skills`. Run it from any folder. It replaces stale links and warns about real files or directories occupying a destination. After upgrading, run it to install `kankan-workflow` and remove an old `kankan` symlink pointing to this installation's former skill directory. See [section 2](#2-installation).
- `--force`: recreate the links even when they are already correct.

**`kankan init [<board-url>] [--credentials <file>] [--reauth] [--takeover]`**: binds this clone to a Trello board ([section 3.1](#31-kankan-init)). Safe to run again: it keeps what is already set up and offers to change the test command ([section 9.4](#94-the-test-command)).
- `<board-url>`: the board's URL, `https://trello.com/b/<shortLink>/<name>`. Required the first time; afterwards it defaults to the board already bound. A different board is refused.
- `--credentials <file>`: a `.properties` file holding the Trello key and token (`kankan.trello.key`, `kankan.trello.token`).
Credentials are looked up in this order:
  - `KANKAN_TRELLO_KEY`/`KANKAN_TRELLO_TOKEN`
  - the `<file>`
  - the `~/.config/kankan/credentials` file (mode 600) 
When credentials are not found, kankan asks for them and stores them in the relevant file. The `<file>` contents are preserved and only the required values are edited or added.
- `--reauth`: only ask for new credentials, changing nothing else.
- `--takeover`: bind a board that is bound to another clone; the other clone's agents stop ([section 9.5](#95-moving-a-board-to-another-clone)).

**`kankan doctor [--no-fix] [--offline]`**: checks the installation and the project, fixes what is safe and prints numbered manual steps for the rest (exit 14 while any remain) ([section 2](#2-installation)).
- `--no-fix`: only report, change nothing.
- `--offline`: skip the checks that need Trello.

### Agents

In these commands `<type>` is `claude` or `codex`.

**`kankan up [<type>=<n>... [qa=<type>]]`**: makes sure that `<n>` agents of each type run, starting only the missing ones ([section 4.1](#41-starting-agents)). For example `kankan up claude=2 codex=1 qa=claude`. Without arguments, every seat registered in the project.
- `qa=<type>`: also run the Q&A agent, of that type ([section 5.3](#53-questions-qa-cards)).

**`kankan agent <type> [--seat <seat>] [--qa] [--attach]`**: starts one agent in its own tmux session.
- `--seat <seat>`: the seat to use (for example `claude-2`); by default kankan picks one.
- `--qa`: start the Q&A agent, in the seat `<type>-qa`.
- `--attach`: attach your terminal to the agent's tmux session.

**`kankan autostart enable <type>=<n>... [qa=<type>]`**: installs and enables the systemd user service `kankan-up@<project>.service`, which runs `kankan up` with these arguments at boot.

**`kankan autostart disable`**: disables that service.

**`kankan stop [--graceful] [--yes]`**: stops every agent of the project, the Q&A agent included, and disables autostart, after showing what it will stop and asking for confirmation ([section 4.3](#43-pausing-work)). One agent is stopped with `kankan seat stop <seat>`.
- `--graceful`: wait for each agent to finish its current task instead of quitting it immediately.
- `--yes`: do not ask for confirmation (required in scripts).

**`kankan start`**: starts again the agents and the autostart that the last `kankan stop` stopped.

**`kankan seat start <seat> [--attach]`**: starts the agent of an existing seat; the type comes from its name (`claude-2`, `codex-qa`). It never creates a seat (`kankan agent` and `kankan up` do) and reports a seat already running.
- `--attach`: attach your terminal to the agent's tmux session.

**`kankan seat stop <seat>`**: the agent exits after its current task; autostart is not changed.

### Working with the agents

**`kankan merge-request [<branch>] [--remote] [--bottom]`**: creates a card asking the agents to merge one of your branches into their integration branch ([section 6](#6-merging-agent-work)). The planned phase workflow adds [`--into <branch>`](#per-card-integration-branches-in-the-phase-workflow).
- `<branch>`: your branch; default `user_branch` from the configuration (normally `main`).
- `--remote`: take the branch from `origin`, fetched now (for work pushed from another clone).
- `--bottom`: put the card at the bottom of `Backlog` instead of the top.

**`kankan resolve <shortLink> [--done]`**: resolves a card in `Blocked` by hand ([section 5.5](#55-blocked-cards)); to overrule a block, comment your decision on the card before `--done`. `<shortLink>` is the card's short link from its URL.
- without `--done`: lists the conflicts and opens the tmux session `kankan-resolve-<project>-<shortLink>` in the blocked worktree;
- `--done`: checks the merge, removes the worktree and sends the card back to review.

### Diagnostics

**`kankan status`**: seats (alive, free, dead, unavailable), launcher states, current tasks, waiting cards and the Q&A agent ([section 7](#7-diagnostics)).

**`kankan claims`**: card refs with their phase, holder, age and branch.

**`kankan reconcile [--fix]`**: reports inconsistencies between the board, the refs and the worktrees.
- `--fix`: also repair the cases where the fix is certain, including moving stranded cards back to `Backlog` and removing leftover attachment directories.

**`kankan adapter check <seat> | <file> [--type <type>]`**: shows screen classification and status channel diagnostics ([section 7](#7-diagnostics)).
- `<seat>`: a running agent's seat, for example `claude-1`;
- `<file>`: a file holding a saved screen;
- `--type <type>`: the agent type for a screen file (by default `codex` if the file name contains `codex`, else `claude`).

### Administration

These are recorded in the audit log ([section 9.2](#92-manual-administration)).

**`kankan destroy [--confirm <phrase>]…`**: removes everything kankan created for the project, on the board and in the clone, so that you can start again with `kankan init` ([section 9.6](#96-starting-over-kankan-destroy)). Irreversible; the agents must be stopped first.
- `--confirm <phrase>`: answers a question without a terminal; repeat it for each question (`discard uncommitted work` when work is at risk, then `destroy <board name>` or `remove local kankan state`).

**`kankan release <card> --force`**: parks a card's ref, overriding its holder; the card stays where it is on the board. `--force` is required.

**`kankan seat recover <seat> [--kill]`**: frees a seat that is alive but stuck: its session loses the seat, and the cards it held get a comment.
- `--kill`: first terminate the seat's tmux session and its processes.

**`kankan seat remove <seat> [--graceful] [--yes]`**: deletes a seat in any state, giving its cards to the rest of the board ([section 9.2](#92-manual-administration)).
- `--graceful`: let the agent finish its cards first; nothing is asked.
- `--yes`: do not ask for confirmation (required in scripts).

**`kankan purge-remote [--remote <name>]`**: deletes the `refs/agent-*` refs pushed to a remote by mistake.
- `--remote <name>`: the remote, default `origin`.

## Appendix B. Configuration reference

kankan keeps each clone's configuration in `<git dir>/kankan/config.json`; `kankan init` creates it. `<git dir>` is usually `.git` in the project clone. The file stays in the clone and is never on the board or on `origin`. Policy settings that can change while agents run (agent, model and effort) are set on the board instead ([section 4.2](#42-model-and-effort)).

Edit the file only with no agent running (`kankan stop`, edit, `kankan start`): every agent reads it when it starts. Keep the JSON valid, and give numbers as numbers, not strings. A malformed file or value stops every command with `config_error` and the reason. A key you leave out takes its default value.

### Settings you may edit

**Tests** ([section 9.4](#94-the-test-command))

- `test_command` (text, default `""`): the shell command run before each integration; `""` means none.
- `test_timeout` (seconds, default `1800`): the longest a test run may last before it counts as failed.

**Agents and seats**

- `seat_cap` (number, default `4`): the maximum number of seats per agent type ([section 4.1](#41-starting-agents)).
- `idle_ready_minutes` (minutes, default `10`): how long an agent may sit idle with a task, or show a screen kankan cannot read, before kankan puts the `Error` label on the card. A Q&A agent that sits idle this long gets a fresh session; the card's conversation continues later from its comments.
- `idle_exit_minutes` (minutes, default none): if set, an agent with nothing to do exits after this long, freeing its seat. Leave unset to keep agents waiting for work.
- `write_quiet_seconds` (seconds, default `20`): how long you must have stopped typing in an agent's pane before kankan types into it.
- `tail_lines` (number, default `30`): how many lines at the bottom of an agent's screen kankan reads to tell its state. Raise it only if `kankan adapter check` shows it misreads the screen ([section 9.7](#97-adapters)).

- `login_poll_minutes` (minutes, default `2`): how often kankan checks whether a logged-out agent type is logged in again ([section 5.6](#56-logged-out-agents-the-login-card)).
- `login_attempt_minutes` (minutes, default `15`): how long a sign-in started with `login` on the `Login` card stays open.
- `login_probe_seconds` (seconds, default `20`): how long kankan watches a trial start of Codex after its stored login changed.
- `harness_ready_seconds` (seconds, default `30`): how long an agent must sit idle after a blocked operation before kankan asks you on the card ([section 5.4](#54-talking-to-the-agents)).
- `ready_settle_seconds` (seconds, default `10`): how long a restarted agent must look ready before kankan sends it its task again.
- `alert_min_interval_minutes` (minutes, default `5`): the same alert is posted on the `Alerts` card at most once in this time; `0` posts every occurrence ([section 5.7](#57-problems-of-the-agents-the-alerts-card)).

**Board**

- `list_prefix` (text, default `"kk: "`): the prefix for all managed lists. Use `""` for no prefix. Run `kankan doctor` or `kankan init` to apply a changed prefix to the existing lists. kankan keeps the list IDs and the rest of each title.

**Board polling**

- `poll_seconds` (seconds, default `60`): how old the board data an idle or waiting agent acts on may be, when it checks the board for work and comments. Lower means faster reactions; it costs Trello requests only when no other agent reads the same data more often, since the agents of a project share their reads.
- `qa_poll_seconds` (seconds, default `20`): the same for the Q&A agents, and how often kankan looks for an agent for the `Q&A` cards ([section 5.3](#53-questions-qa-cards)).
- `qa_prefix_warm` and `qa_prefix_cold` (default `🟢` and `⚪`): the title prefixes of `Q&A` cards whose agent's prompt cache is warm or presumed expired; one or more characters, no spaces ([section 5.3](#53-questions-qa-cards)).
- `settings_poll_seconds` (seconds, default `20`): how old the board's setting cards may be when they are read ([section 4.2](#42-model-and-effort)).

A reaction to your change can take up to about twice the setting: an agent may use a read another agent made just before your change, and sees it at its following check. Commands (`status`, `task`, a claim, …) always read Trello as it is. kankan keeps the data it read in `.git/kankan/board-cache/`, private to the clone; deleting it is harmless. What each setting checks, and what changing it costs: [section 9.8](#98-board-polling).
- `trello_timeout` (seconds, default `5.0`): how long one Trello request may take before it counts as a network error.

**Branches and integration**

- `push_main` (`true`/`false`, default `false`): push the integration branch to `origin` after each integration, so other clones can pull it ([section 6](#6-merging-agent-work)).
- `user_branch` (text, default `main`): your own main branch, used as the default branch of `kankan merge-request`. kankan never changes it.
- `main_moved_retries` (number, default `5`): how many times a reviewer may find the integration branch moved during an integration before kankan puts the `Error` label on the card; the reviewer keeps retrying, but you are told.

Change `integration_branch` (default `kankan-agents`) with `kankan init`, never in the file: `init` creates the new branch and refuses while seats hold cards.

**Attachments**

- `attachment_max_bytes` (bytes, default `26214400`, 25 MiB): card attachments larger than this are listed but not downloaded ([section 5.2](#52-task-cards)).

**Names and paths**

- `project_name` (text, default the clone's folder name): the name used in tmux session names (`ai-<project>-<seat>`) and in the worktree path. Set it when two clones share a folder name: `kankan up` and `kankan agent` refuse to start and tell you to set it. Change it only when the project has no seats in use: existing worktrees are not moved.
- `worktree_root` (path, default `~/coding/.kankan/<project>`): where the seats' worktrees are created. The same caution applies.

**Credentials** ([section 1.3](#13-a-trello-account-for-kankan))

- `credentials_path` (path, default `~/.config/kankan/credentials`): the `.properties` file holding the Trello key and token; `kankan init --credentials <file>` sets it.
- `credentials_keys` (two texts, default `["kankan.trello.key", "kankan.trello.token"]`): the property names of the key and the token in that file. Change them only if the file already uses other names.

### Settings not to edit

kankan writes the rest itself, and a wrong value breaks the binding to the board: `board_id`, `board_short` and `registry_id`; the list and label IDs (`backlog`, `done`, `blocked`, `qa_list`, `settings_list`, `label_hold`, `label_question`, `label_error`); `seats`; `kankan_member_id` and `kankan_username`; `new_conversation`; and the test settings `trello_base_url` and `settle_seconds`. To repair them run `kankan doctor`, or `kankan init` again.
