# kankan user manual

kankan coordinates Claude Code and Codex agents on a shared Trello board. An analyst prepares specifications and a plan, an implementer makes the change, a reviewer checks it, and an integrator tests and merges it. You approve the analysis files, answer questions in Trello, order the work and decide when to bring the integrated changes into your branch. Each project uses its own Git clone and Trello board.

## 1. Requirements

- Linux, Python ≥ 3.10 with virtual environments, Git ≥ 2.38, tmux ≥ 3.2 and pipx ≥ 1.1; Claude Code and/or Codex CLI installed and logged in. Install both agent CLIs for the workflow where an agent of the other type reviews each implementation.
- A Trello account, an API key and a token (see [section 3](#3-binding-a-project-to-a-board)).
- On systems using systemd, `KillUserProcesses=no` in logind lets tmux sessions survive logout. Enable lingering if agents must start at boot before you log in (see [section 9.1](#91-starting-at-boot)).

### 1.1 Install the required software

On **Ubuntu 24.04 LTS**, install the system packages below. kankan is installed with pipx, which keeps it in an isolated environment of its own, separate from your other Python programs; `python3-venv` supports those environments. `curl` and CA certificates are used to install kankan and to download the agent CLIs. Other Linux distributions need equivalent packages meeting the minimum versions above; older Ubuntu releases may ship an older Git.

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

Antigravity CLI is an optional harness. Install `agy` and sign in with `agy login` to use it with kankan. Antigravity has one quota for its Gemini models and another for its Claude and GPT models, so kankan treats them as two harnesses: `agy` for Gemini and `agy3p` for Claude and GPT. `agy3p` appears only when your account offers such models.

Devin CLI is an optional harness: install and sign in to `devin` if you want to use it. kankan knows the Devin harness only on machines where the command is installed.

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

For the default per-user installers, `~/.local/bin` must be on your login PATH. The installation command of [section 2](#2-installation) adds it when `kankan` is not found, and then you need a new login. Check the agent CLIs from a login shell:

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

## 2. Installation

If you already have kankan installed, see [section 8, Updating kankan](#8-updating-kankan) to get the latest version.

Install the software of [section 1](#1-requirements), then run this command as your normal user, in any folder:

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash
```

It installs the latest [release](https://github.com/xtianus/kankan/releases) of kankan. To install a particular version, use the address of its release, for example for `v0.3.7`:

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/download/v0.3.7/install.sh | bash
```

The script asks nothing. It first checks your system tools and lists everything missing or too old, with the `apt` command that installs what is missing; it installs none of them itself and never uses `sudo`. It then installs kankan with pipx, installs the bundled agent skills, adds `~/.local/bin` to your PATH if `kankan` is not found, and prints the installed version and the next steps. Claude Code, Codex and Devin are not installed by it. If it fails or you interrupt it, a kankan that was already installed keeps working. It refuses while projects are running, and it does not replace an editable installation of a developer's checkout: run `kankan stop` in each project, remove that installation with `pipx uninstall kankan`, run the command again, then `kankan start` in each. If another `kankan` comes first in your PATH, it installs the release and warns you where the other one is.

Log out and back in if the script says so, then check the setup:

```bash
kankan doctor                          # checks git, tmux, the agents and their login, skill links and PATH
```

kankan is installed for your user, separate from the project repository you want the agents to work on. That project can live anywhere; run `kankan init` inside its clone (for example `~/work/myproject`, as in [section 3.1](#31-kankan-init)).

`kankan doctor` is the first thing to run when something does not start. It fixes what is safe (skill links, the `pre-push` hook, missing labels, the PATH of a generated autostart unit) and reports the rest. Findings appear as they are found. Numbered manual steps and suggestions come last (exit 14 while any manual step remains). `kankan up` refuses to start an agent type whose CLI is missing. `kankan skill install` and `kankan doctor` create missing skill loaders and replace kankan's own outdated links; any other file or folder in the way is reported and left alone, unless you run `kankan skill install --force`, which renames it to `<skill>.kankan-backup-<timestamp>`. A failed login check is only a warning.

## 3. Binding a project to a board

### 3.1 `kankan init`

Run this in the clone where the agents will work. Invite kankan's Trello account to the board first.

```bash
cd ~/work/myproject
kankan init 'https://trello.com/b/<shortLink>/<name>'
```

`init` asks whether to use the optional `Normalization` list, the prefix of kankan's lists (default `kk:`, `-` for none), your test command and documentation patterns, whether to run full test suites one at a time and in which turn folder ([section 5.8](#58-full-test-runs-one-at-a-time)), the branch where agents integrate (default `kankan-agents`), and which `Workflow` options new cards get ticked (under `Workflow customization`). It records your own branch as `main` when it exists, otherwise the checked-out branch. It creates the lists, labels, `Instructions`, `Alerts` and `Global Commands` cards, and the `kankan.tune` folder; the phase setting cards appear at the first `kankan up`. It warns when kankan's Trello account is an admin of the board, the sign of a personal token. Commit the shared settings with your project. Run `kankan init` again to change your choices. Existing lists keep their positions. Each list kankan creates is named with the prefix and one space, for example `kk: Analysis`, so that you can tell kankan's lists from yours; whether you type the prefix with a trailing space or not, one space separates it from the name. kankan finds its lists by their IDs, so you may rename them: a renamed list keeps its name. Giving `init` a different prefix renames kankan's lists whose name starts with the old prefix, keeping the rest of their name; your own lists and the lists you renamed otherwise are left alone. To disable normalization, empty that list first. Use `--credentials <file>` to supply a properties file with `kankan.trello.key` and `kankan.trello.token`, or `--reauth` to replace the saved credentials. The environment variables `KANKAN_TRELLO_KEY` and `KANKAN_TRELLO_TOKEN`, when set, take precedence over both; renew or unset them there. The default integration branch cannot be changed while an instance runs, a card is held or kankan owns an `integration:` branch.

A board belongs to one clone. To move it, stop kankan in the old clone and run `kankan init --takeover <board-url>` in the new one. Review the cards and branch warnings it prints before confirming. Run `kankan reconcile --fix` in the new clone to return stranded work to `Analysis`.

### 3.2 Board layout

| List | What happens there |
|---|---|
| `Normalization` | Optional intake. kankan prepares the card's `Workflow` checklist so you can choose its options. |
| `Analysis` | An analyst classifies the request and prepares the specifications and plan. |
| `Blocked` | Work that requires your intervention, with a comment explaining the problem. |
| `kankan` | Phase settings, `Instructions`, `Alerts`, `Global Commands`, `Login` when needed, and per-branch control cards. |
| `Implementation` | An implementer makes the change or answers a question. |
| `Review` | A reviewer checks the implementation and may send it back for fixes. |
| `Integration` | An integrator synchronizes, verifies and merges the card. |
| `Done` | Integrated work and closed questions. |

## 4. Controlling agents

### 4.1 Starting agents

A type includes the harness, model version and reasoning effort, for example `claude-opus55-medium`. Separate multiple types with commas, one type per harness in a list, and add `:N` for the maximum number of instances of that type, including those waiting for you. A type given without a maximum gets 5.

The quickest start is a shared list of types: every phase (analysis, implementation, review and integration) uses it, and its types become the team review teammates. Name a phase to override its list, and give `teamreview=` to choose other teammates:

```bash
kankan up claude-opus55-medium,codex-gpt61sol-high integration=claude-opus55-low
```

Here analysis, implementation and review use both types with a maximum of 5 each, integration uses only `claude-opus55-low`, and both shared types are teammates. The shared list can also be spread over several arguments (`kankan up claude-opus55-medium:2 codex-gpt61sol-high:3`), and overrides take effect wherever they stand on the line.

You can instead configure every phase separately. At the first `up` without a shared list, name all four phases; without `teamreview=`, no teammate is selected:

```bash
kankan up analysis=claude-opus55-high:2 impl=claude-opus55-medium:3,codex-gpt61sol-high:3 \
    review=codex-gpt61sol-high:2 integration=claude-sonnet46-medium teamreview=codex-gpt61sol-high,claude-opus55-max
```

Later, a shared list replaces all four phases and the teammates (apart from what you override), while named phases alone replace only those phases and keep the saved teammates. An empty `teamreview=` clears every teammate. `partners=<type>[,<type>]` chooses the cheaper partner agents that implementers, reviewers and integrators may use, at most one per harness and without a maximum; the shared list never seeds them, and an empty `partners=` clears them. `kankan up` without arguments, `kankan start` and autostart reuse the saved configuration with its maxima. A type you supply without a maximum gets 5; every maximum already saved is reused as it is, and an entry saved by an older kankan without a maximum keeps 1. A `Normalization` list has no agents, so `normalization=` is refused.

Use combinations offered by your installed harness adapters. The dispatcher watches the board and starts instances as needed. In each phase, a type takes a new task card only when none of its instances is working, while a question card in `Implementation` takes any free slot, also beside a working instance. The configured maximum limits all the instances, including those waiting for you. Instances that already hold cards can work at the same time, for example when you answer one that was waiting while another works. Other eligible cards can proceed while a card waits for a busy type. A card that waits only because every agent is taken, or because a usage reserve holds, can be started anyway with its `Force start` item ([Approving, reviewing and integrating work](#52-approving-reviewing-and-integrating-work)). Idle instances spend no tokens: kankan keeps at most one per type in each phase and stops the others, and `idle_exit_minutes` stops them after a set time. A list given to `kankan up` sets the harness switches of the setting card it names ([Model, effort, team review and partners](#42-model-effort-team-review-and-partners)): it enables the harnesses in the list and disables every other one, also one you enabled on the card. Lowering a maximum, or disabling a harness for a phase (with its switch on the card or by leaving it out of the list), stops its idle instances at once; instances holding cards finish them first.

When more than one type can take a card, kankan looks at how much usage allowance each harness has left. Claude Code and Codex count a 5-hour and a weekly window, Devin a daily and a weekly one. Types marked `(free)` cost nothing: they are preferred to paid types, work also when their harness has nothing left, and are not stopped by a usage limit that a paid type of the same harness met. To choose among the types, kankan applies these steps in order:

1. sets aside a paid type with less than 10% of its week left, unless all are in that situation;
2. in review, prefers a model from a different maker than the implementer's, then a different harness (so an independent reviewer comes before a free type);
3. prefers a free type;
4. prefers a type whose allowance is known;
5. prefers the most left in the short window, or in the week when any short window resets within one hour; differences under 20 points count as equal;
6. among equals, prefers the one that resets first;
7. breaks remaining ties by the fewest instances in the phase, then the order you gave the types in.

A harness with nothing left in one of its windows takes no new card with its paid types until the window resets; cards it already holds are not affected. You can also keep part of each allowance for yourself with a [usage reserve](#43-pausing-and-resuming), which stops new cards before the allowance is finished. kankan reads the allowances before handing a card to a paid type (usually adding less than half a minute, never more than one) and in the background at least every 15 minutes. Reading them costs no tokens and leaves no conversation in the harness. If a reading fails, kankan keeps using the last one for 30 minutes and then treats the allowance as unknown; a failure never stops the work. Team review and partners look at the allowances only while a usage reserve is ticked, and the Inspector never does.

A task card in `Implementation` that no agent holds does not have to wait for a reset. When a usage limit or a used-up allowance stops the type on its `impl: <type>` label and another allowed implementer can take over, kankan removes the label without commenting, and that implementer takes the card, as soon as it is free if it is busy. An unknown allowance does not count as used up, and a free type is stopped only by a usage limit that a free type of its harness met. An implementer of another harness can take over when the card's `do not use` and `only use` items allow it and its harness is not paused, reserved, used up, stopped by a usage limit, logged out or otherwise unable to start it; a reserved one counts when the card's [`Force start`](#52-approving-reviewing-and-integrating-work) is ticked, and a free alternative counts even when its harness's paid types are reserved, used up or stopped by a paid type's usage limit. If none can, the card keeps its label and waits. A card that also waits for something else, such as `HOLD`, a dependency, an overlap or `Revised plan accepted`, keeps the label until that clears, unless an obsolete type, a pause or a usage reserve removes it.

`kankan up` prints its progress on stderr, including a line every 15 seconds while it waits for the dispatcher or agents.

Devin offers its catalog as types `devin-<name>-<effort>`, for example `devin-swe21-medium`, `devin-opus55fast-high` and the fusion type `devin-fopus55swe21medium-medium`. Run `kankan adapter models devin [--free] [--json]` to see the catalog, costs and type names: in plain text, each line starts with the type name to pass to `kankan up` (blank for models that need a name), with the model IDs aligned in the next column. No Devin type is offered until the catalog has been read successfully.

You can give models shorter names in the Devin `names` list in `~/.config/kankan/agents.json` or `kankan.tune/agents.json`. Entries have the form `{ "<model UID>": {"name": "jackmodel", "effort": "medium", "maker": "cognition"} }`; effort and maker are optional. Names start with a lowercase letter and contain only lowercase letters and digits. A given name replaces the derived name.

Run `kankan adapter models agy` to list the Antigravity models and their kankan types, such as `agy-geminihelium-low`, and `kankan adapter models agy3p` for its Claude and GPT models, such as `agy3p-opus55-high`. Each has its own checklist on the setting cards; `agy3p` starts disabled, so tick `agy3p enabled` to use it. Antigravity setting cards ask for family, version, variant and effort. The `agy` adapter's `names` map in `~/.config/kankan/agents.json` or `kankan.tune/agents.json` can rename a model by its Antigravity model ID; it applies to both harnesses, while an `agy3p` entry changes only `agy3p`. Each harness uses the weekly allowance of its own quota and the 5-hour allowance when the account reports it: when one is used up, the other goes on. Pauses, reserves, `do not use …` items and agent headings that name `agy` concern only the Gemini models; name `agy3p` too to cover all of Antigravity. Both free and paid plans consume quota. kankan estimates prompt-cache expiry at five minutes.

If a setting card used a Claude or GPT model under `agy`, for example `agy-opus55-high`, kankan comments its new name, `agy3p-opus55-high`. To keep using it, tick `agy3p enabled` and choose the model on the `agy3p` checklist.

The Devin checklist first asks for `free` or `paid`, then `single` or `fusion`, then the model; fusion chooses the sidekick last. Single-option levels are chosen automatically. Free types carry ` (free)` in `kankan up`, `doctor` and `status` (and `free` in `adapter models`). kankan reads the catalog daily. If a type chosen while free stops being free, its setting card gets an error and Devin takes no new work in that phase until you choose another type or name the same type again in `kankan up` to accept its cost. Work already started can finish.

Review prefers a model from a different maker, then a different harness ([which type takes a card](#41-starting-agents)). A Devin partner always receives a brief. Devin prompt-cache expiry is estimated.

### 4.2 Model, effort, team review and partners

In the `kankan` list, the four phase setting cards, `Team Review Agents` and `Partner Agents` have one checklist for every harness kankan knows. The first item of each checklist is the switch `<harness> enabled`, for example `claude enabled`. When it is unticked, it is the only item and the harness is not used on that card. When it is ticked, the rest of the checklist is a choice tree: its ticked items are the levels of the agent type, family, version, variant and effort, and a level with a single option is chosen for you and not shown (Codex starts at the version, and Claude never shows a variant). For example, when every paid Gemini fusion lead in Devin's catalog has version `4` and variant `neon`, both levels are hidden and the checklist path does not spell the model in full. To change the type, untick one item: the items below it disappear and its alternatives appear. Tick one alternative per level; within a few seconds kankan shows the options of the next level. A version that mixes a model without a variant with variants shows `base` for the former. While a choice is incomplete, or nothing below the switch is ticked, the harness keeps the type in force without `Error` (a harness with no type in force is not used until the choice is complete), and `kankan status` shows `choice in progress on <card>`. Ticking two options of one level before kankan answers is an error: untick one. A board created by an earlier kankan, whose checklists list every type, is converted to choice trees the first time kankan reads it, keeping the ticked types. The type applies once its effort is ticked: kankan judges the card once you have left it untouched for about 10 seconds and comments `kankan: applied: <old> → <new>, from the next task`. When your ticks and unticks leave every type as it was, kankan comments `kankan: unchanged; still using <type>, <type>, …`, listing the full type in force of every harness of the card that has one, in checklist order. When no value changes, nothing is posted while any checklist of the card is a choice in progress. The unchanged confirmation appears at the first judgement after the choice is complete or an optional checklist has no choice below its switch. Disabled harnesses are left out of these comments. These comments name the types in full, so they show the levels the checklist hides; the unchanged comment is the complete list of types in force on the card. The new value applies to the next card. Instances holding cards finish with the type they started with. An invalid selection gets `Error` and a comment. If the harness rejects a combination, that type pauses until the selection is fixed. If the check meets a usage limit instead, kankan keeps your selection, posts one `Usage limit` alert, gives that harness no new work in the project (its free models still work, unless one of them met the limit) and checks again until the limit ends; other harnesses keep working. A check that finds the harness logged out uses the `Login` card. `kankan status` shows the effective type, the model-check state and any such usage limit.

**Disabling and enabling a harness.** Untick `<harness> enabled` to remove the harness from that card: within a few seconds kankan deletes the other items of its checklist and, after the card has been untouched for about 10 seconds, comments that it is disabled. From then on the harness takes no new card of that phase (or is no longer a teammate or partner), but nothing running is stopped: instances holding cards finish them, and only idle instances exit. Tick the switch again to enable it: the first level of choices appears unticked, and the harness is used once you complete the choice. The previous type is not restored. You can enable any harness, also one `kankan up` never named; on a phase card its maximum number of instances is the one `kankan up` saved for it in that phase, or 5 when there is none. Disabling every harness of a phase pauses the phase: its cards wait with the reason `no agent type enabled` until one is enabled, while `kankan up` still refuses a phase without a type. If the program of an enabled harness is not installed on the machine that runs kankan, the card gets `Error` and a comment: install it or untick the switch.

**Choices on the cards are temporary.** What you choose on a setting card, switches included, counts until something resets it, so kankan does not write it back into the saved `kankan up` configuration.

These reset the choices of a card:

- `kankan up claude-opus55-medium` (a shared list) resets the four phase cards and `Team Review Agents`, except those given their own list on the same line; `Partner Agents` keeps its choices.
- `kankan up review=claude-opus55-high` resets `Review Agents` only: every other harness you enabled there on the card is disabled.
- `kankan up teamreview=` or `kankan up partners=claude-sonnet46-medium` resets `Team Review Agents` or `Partner Agents` only.
- A harness that stops offering the type chosen on a card resets that harness on that card: its type goes back to the one saved by `kankan up` when there is one and it is still offered; otherwise choose again.
- `kankan destroy`, then `kankan init` and `kankan up`, resets all of them: the new cards show the types given to the new `kankan up`.

These do not reset them: `kankan up` without arguments, `kankan stop` followed by `kankan start`, a restart of the machine with autostart, `kankan doctor`, and a `kankan up` that names only other cards. A setting card you delete comes back with the types in force at the next `kankan doctor`.

To make the choices of a card permanent, pass to `kankan up` the line that `kankan status` prints for it, for example `review=claude-opus55-high:5`: it saves the types in force.

`Team Review Agents` allows one type or none per harness: an unticked switch, or a ticked one without a complete choice, means that harness is not a teammate. Analysts and implementers ask the selected teammates for independent feedback before handing over their work: an analyst asks for one round per document, and an implementer repeats the review of its changes as described below. Every selected teammate is asked, whichever harness the agent asking runs on, so a teammate can have that agent's harness and model, and its reviews use the allowance of the same account. To avoid them, untick the harness on `Team Review Agents`, which removes that teammate for all agents, or tick `skip teamreview in analysis` or `skip teamreview in implementation` on a card. Their card comment reports the outcome for each teammate. kankan prefixes every teammate's review request with the round's rules and time budget. For Devin, read-only is an instruction: Devin can do anything your account can, including on your branches, settings and remotes, so untick `devin enabled` on `Team Review Agents` if you do not accept that. Use the phase's `skip teamreview` option on a card to skip that consultation. The later `Review` phase has its own option. While a harness's [usage reserve](#43-pausing-and-resuming) is ticked, and it holds or the harness has nothing left, its paid types are not asked as teammates and the card comment says why.

**The review loop of an implementation.** Before a card goes to `Review`, the implementer runs up to three rounds. In round 1 every selected teammate reviews the whole change. The implementer judges each finding and fixes the ones it judges right and worth fixing. In rounds 2 and 3, each teammate that raised findings checks the fixes, or the reasons for refusing, in the same conversation, and one teammate reviews the whole change again in a new conversation without being told what anyone found. The loop ends after the first round that brings no new valid finding with effects above `minor`, and in any case after three rounds. A card that comes back after a review report or a test failure gets one round only: one teammate checks the fixes and one reviews the whole change; when nothing changed on the branch there is no review and the comment says so. A teammate that does not answer in time, or whose conversation cannot be continued, never stops the card, and the comment says so. The implementer posts one comment for the whole loop, with the counts of each round. Each round can take up to `teamreview_timeout_minutes` (15 by default), so a full loop can take about 45 minutes of reviews besides the fixes, and each further round uses the allowance of one full review and of one shorter request for each conversation that raised findings. To skip the whole loop, tick `skip teamreview in implementation`.

To be continued, the teammates' conversations of an implementation are kept on the machine that runs the agents until the implementer's task ends, and are then counted ([tokens used by a card](#tokens-used-by-a-card)) and deleted. In analysis they are kept only until their tokens are counted, a few minutes after the analyst's work on the card ends. Devin offers no way to delete them: they stay in Devin's own history, hidden from its list, as partners' conversations do.

`Partner Agents` also allows one type or none per harness, chosen in the same way. An implementer can hand subtasks to the selected partners and stays responsible for the card. Reviewers and integrators use the same partners only to run tests. Partners work in the agent's worktree without committing or running kankan commands. Claude Code and Codex partners can start from a copy of the lead's conversation (the implementer, reviewer or integrator that started them) when they share its harness and kankan knows the session id. Otherwise the partner gets a written brief and the card's context. While a harness's [usage reserve](#43-pausing-and-resuming) is ticked, and it holds or the harness has nothing left, its paid types cannot be started or continued as partners; a partner already at work finishes, and the agent uses the others or does the work itself.

Claude Code, Codex and Devin partner attempts keep their own session while the lead's task runs. When a partner's result is wrong, inaccurate or incomplete, the lead may continue a finished attempt with a short follow-up brief instead of briefing a new partner from scratch. The continuation is a new attempt on the same partner type, model, effort and harness; it has its own report and time limit, uses a parallel slot while running, and counts as an attempt in `Partner outcome:`. Only the most recent attempt in a series of continuations can be continued next; the partner list and wait results show whether each attempt can be continued and the reason when it cannot. If the harness refuses to resume the session, the continuation fails clearly and never silently starts a fresh conversation; the lead can then fall back to a fresh attempt.

Claude Code and Codex partner sessions can appear in the harness's own session list while the task runs. When the task or its instance is cleaned up, kankan deletes only the partner sessions it recorded, never the lead's conversation or your unrelated sessions. Devin's print-mode sessions are hidden from its own session list. Devin records the session identity in an export written as the process finishes, so a timed-out or stopped Devin attempt cannot be continued; because Devin refuses to remove those hidden sessions, kankan leaves them in Devin's local session store.

Every test run of the implementation, review and integration phases, the last run before the card leaves the phase included, goes to a partner when one can be used, except full test runs while the [suite warden](#58-full-test-runs-one-at-a-time) is on: the partner runs the tests, reads their whole output and reports the command, the tested state, the verdict, the counts when the test runner shows them, and each failing test with its likely cause and whether its error is about time or about unexpected state, or that the output does not tell. A failed run is repeated because of load only once and only when the errors are about time. The agent that asked for the run does not run the tests again to confirm the report. It runs them itself only when no partner can be used or when two attempts at the same run have failed, and says so in its note. A plain merge also gives its tests to a partner. kankan's own verification of the tip before integration is unchanged.

Before `done`, and before it sends a review report back or reports a test failure, the agent comments `Partner outcome:` with the attempts per partner type, the failures, the subtasks it took over, a line `test runs: <p> by partners, <s> taken over` when the task ran tests (with `<w> by the suite warden` when the suite warden is on), and the partners left out. A reviewer that ran no tests, an integrator that had no tests to run, a plain merge without tests and a phase whose `skip partner in` item is ticked post no note; a plain merge with tests posts a short note with the partner types used, the `test runs:` line and the partners left out. When no partner could be used, the note is `Partner outcome: no partner available` with the reasons, and the `test runs:` line when tests ran. An integrator posts its note before kankan verifies the branch; if it then has to synchronize or read the task again and runs more tests, it posts one more note, `Partner outcome (replaces the earlier note):`, counting every run of its task. A test attempt that changes a tracked file or leaves a file the repository does not ignore counts as failed, even when its tests passed. Every continuation counts as an attempt; wrong, inaccurate or incomplete results and resume refusals count as failures. A partner's usage limit fails that attempt and makes the type unavailable for the rest of the task, without failing the card. `partner_timeout_minutes` and `partner_max_parallel` bound every attempt, continuations included. Tick `skip partner in implementation`, `skip partner in review` or `skip partner in integration` in a card's `Workflow` checklist to keep the agent of that phase working alone, tests included; each item applies from the next task of its phase; a card that carries the former item `skip strong-weak collaboration in implementation` keeps working with it.

### 4.3 Pausing and resuming

Use the `Global Commands` card in the `kankan` list to pause a whole harness rather than one card. Tick `pause <harness>` in its `Commands` checklist: that harness takes no new card in any phase and is not used for team reviews, partner attempts or continuations, or inspections. Work already started finishes. Another eligible harness can take new work; a card that only the paused harness may take waits. An unheld card in `Implementation` labelled for the paused harness loses its implementer label so another allowed implementer can take it. Remove the tick to let the harness work again. Changes take effect within about half a minute while kankan is running and pauses survive `kankan stop`, `kankan start` and machine restarts.

To pause only until a usage allowance resets, tick the harness's `pause <harness> until … reset` item instead. It shows the reset date and time in your machine's time zone and follows new readings; kankan removes the tick when that time arrives, or at the next start if kankan was stopped then. When several items of one harness are ticked, the longest pause counts. Unticked reset items disappear while their reset time is unknown; a ticked one keeps its tick and end time. Deleting or renaming an item, the checklist or the card does not end a pause: kankan restores it with the pauses in force, so remove a tick to end a pause by hand.

**Keeping a usage reserve.** To keep part of a harness's allowance for your own work, tick its `reserve <harness> usage above 80%` item on `Global Commands`. The items are created unticked, one for each harness whose usage kankan can read; the number is the harness's limit. Once the harness has used that percentage of a window, it takes no new card with its paid types and is not used for team reviews or partners, while free models and work already started go on. The reserve holds in the short window until 30 minutes before its reset, and in the week until 1 hour before its reset; a harness with nothing left counts as used up, not as reserved. An unheld card in `Implementation` labelled for a reserved harness loses its implementer label when another allowed implementer can take it, unless its `Force start` is ticked (a [usage limit or used-up allowance](#41-starting-agents) still removes it), and the Inspector and `kankan release` ignore the reserve. Ticking [`Force start`](#52-approving-reviewing-and-integrating-work) on a waiting card starts that one card despite the reserve. Untick the `reserve` item to let kankan use the reserved part too.

The settings `usage_limits` (the limit of each harness, 80 when it is not listed; 100 removes the item), `usage_reserve_short_minutes` (30) and `usage_reserve_week_minutes` (60) change these numbers, within about half a minute and without restarting kankan ([configuration reference](#appendix-b-configuration-reference)). When a reserve is why a card waits and no other harness that may take it is only busy, kankan comments on the card once, naming the reserved harnesses, until when they are reserved, and where to change the settings; when the card has the `Force start` item, the comment mentions it.

**Turbo mode.** At the top of `Commands` on `Global Commands`, `Enable turbo mode` is ticked and active by default (`turbo_mode=yes`). While active, it reduces all four Trello board polling intervals (`poll_seconds`, `wait_poll_seconds`, `settings_poll_seconds`, `fast_poll_seconds`) to **one third of their configured value, rounded down to whole seconds, with a 1-second minimum** (`max(1, floor(V / 3))`: defaults 60 s → 20 s, 20 s → 6 s, 20 s → 6 s, 3 s → 1 s). Timeouts (such as `fast_window_seconds`, `trello_timeout`, and the 10-second settle delay), error back-offs, and local harness checks (`login_poll_minutes`, the 15-minute background usage refresh) are unchanged. If turbo mode turns on, pauses, or turns off while a fast-poll window is open, the window keeps its remaining duration while its check interval switches between the reduced and configured `fast_poll_seconds`. Changes apply across all running processes of the project within one polling cycle without restarting kankan.

The indicator in the item text shows whether turbo mode is currently active:
- ☑ `Enable turbo mode 🟢` — enabled and active (polling intervals reduced to one third);
- ☑ `Enable turbo mode 🔴` — enabled, currently paused for user inactivity (normal polling intervals; resumes automatically on the next user interaction);
- ☐ `Enable turbo mode 🔴` — disabled (unticked by you, automatically disabled by a Trello rate limit, or turned off by `turbo_mode=no`).

Keep turbo mode on unless it gets automatically disabled often. Projects that share one Trello bot token share Trello's rate limit, so traffic from other projects can trigger a rate limit too. If turbo mode is disabled often, leave it unticked or set `turbo_mode=no` in `kankan.tune/config.local.properties`.

- **Config ceiling (`turbo_mode`):** `turbo_mode=no` turns turbo mode off even on an existing board, restores normal polling intervals, and keeps the item unticked (`🔴`). Ticking it while `turbo_mode=no` causes kankan to untick it again and post one plain comment (no mention) naming the properties file that sets `turbo_mode=no`. Switching `turbo_mode` back to `yes` restores your remembered board choice (evaluating elapsed inactivity, so a board idle longer than `turbo_idle_minutes` restores ticked and paused as `☑ Enable turbo mode 🔴`).
- **Inactivity pause and resume (`turbo_idle_minutes`, default `30`):** While `turbo_mode=yes`, the item is ticked, and `turbo_idle_minutes > 0`, kankan pauses turbo mode (`☑ Enable turbo mode 🔴`, no comment) after that many minutes without user activity and resumes it (`☑ Enable turbo mode 🟢`) on the next interaction. Set `turbo_idle_minutes=0` to turn inactivity pausing off (immediately resuming a paused turbo mode without enabling a disabled one). Activity comes from non-kankan board actions on any list (actions under kankan's own dedicated bot account never count) and, when enabled, the optional kankan Trello Power-Up's passive presence signal: opening the board or a card as a signed-in board writer records a board-level shared timestamp (throttled to at most once every 30 seconds, with no OAuth and no background timer — an untouched open tab still lets turbo mode pause). Without the Power-Up or for read-only observers, kankan falls back silently to board actions alone.
- **Automatic disable on Trello rate limit:** On the first HTTP 429 response returned by Trello to any request for the project (even if a retry succeeds, whether turbo mode is active or paused; kankan's own local request pacing never triggers it), kankan disables turbo mode immediately across all processes of the project. After waiting out any `Retry-After`, it unticks `Enable turbo mode` as `🔴` and posts one notifying comment on `Global Commands` (mentioning board admins when the card has no members) with the HTTP method, sanitized endpoint path, local timestamp, `Retry-After` if supplied, and re-enable instructions. Turbo mode stays off across restarts and user activity until you tick `Enable turbo mode` again.

Deleting or renaming the item, editing only its `🟢`/`🔴` emoji, deleting the `Commands` checklist, or archiving `Global Commands` never changes the turbo mode state: kankan recreates the item with its true tick and indicator. `kankan doctor` keeps the `Global Commands` description current and reports invalid `turbo_mode` or `turbo_idle_minutes` values; it never treats a disabled or rate-limit-disabled turbo mode as an error.

Add `HOLD` to pause one card. Its instance saves work in progress and gives the card back in its current list. A card on `HOLD` holds back no other card with overlapping paths. Removing `HOLD` makes it eligible again. Moving a held card yourself also makes the instance give it back. An agent stalled by a usage limit does so once the limit has ended. This includes a Devin card whose first prompt is still unsent in the composer, which kankan gives back once the draft can no longer run and the worktree is clean. Moving it to `Done` closes the card, and moving it to `Analysis` starts analysis again. kankan checks `HOLD` just before merging, so a held card is not merged. If `HOLD` arrives after the merge, the card goes to `Done` with a comment naming its integration branch and the `git revert -m 1 <merge>` command that undoes it. An agent can give a card back only when it is suspended (by `HOLD`, a move, archive or deletion by you, `question` on an analysis card, or a request from kankan); otherwise `kankan yield` is refused, so telling an agent in its terminal to give a card back is not enough.

`kankan stop` stops the project immediately after confirmation, keeping held cards and disabling autostart. `--yes` supplies the confirmation. `kankan stop --graceful` lets working instances finish their tasks and stops the dispatcher from starting more. Instances waiting for you keep their cards. A graceful stop may wait for a full test run, or for the usage limit of a Claude Code agent, to end; an immediate one stops the test runs. A Codex, Devin or Antigravity instance stalled by a usage limit, and a Codex instance waiting after a temporary error, do not make a graceful stop wait: they stop at once and keep their cards. A graceful stop also ends an instance once its screen is blocked or Devin delivery needs manual recovery. It reports the cause and posts one comment on the retained card. If kankan can retire a provably unsent initial Devin draft and the worktree is clean, it gives the card back. `kankan start` resumes the saved configuration and restores autostart if the stop disabled it.

## 5. Using the board

### 5.1 Preparing a task

Give the card a descriptive title and a description with the desired result and any constraints. A card with an empty description waits in its list, without a label or comment, until you write one, so you can create a card and fill it in later.

Attach another Trello card from your board account to declare a dependency. Analysis can finish while dependencies are outstanding. Before moving a completed analysis to Implementation, or starting or resuming work there, kankan checks the attached cards. A card in `Done` or a user list such as `Released` satisfies the dependency, even if archived. A card in any other kankan list keeps the task waiting, as does a deleted, inaccessible or foreign-board card. kankan comments when a wait starts and when the confirmed blockers change. `kankan status` shows blockers and pending checks, and `kankan reconcile` reports dependency problems and cycles.

In implementation, an earlier started card with overlapping paths on the same integration branch can make yours wait. An earlier card on `HOLD` does not make yours wait, but another earlier card still can. When `HOLD` is removed, the usual order applies again the next time implementation work is given out, and an agent already working on your card is not interrupted. `kankan status` shows the reason. The waiting card gets a comment naming the earlier card and the shared entries from your plan. Tick `skip affected files check` in `Workflow` to let a card proceed in Implementation despite overlapping affected files with an earlier card; if an existing card's `Workflow` checklist lacks the item, add it by hand. The project default key is `workflow.skip-affected-files-check` (`no` by default). Changing the tick while the card is queued takes effect on the next regular board poll: unticking makes overlaps apply again before assignment, while changing it on an already assigned card leaves that assignment in place. Once the card has started, its affected files still count when checking whether later cards must wait. Set `overlap_ignore` to skip paths or globs, or adjust `overlap_small_bytes` to control which files are skipped by size. The size check applies to literal paths on the integration branch, with a default of 100 bytes. Set it to 0 to turn off the size check.

In `Normalization`, kankan adds `HOLD`, a `Workflow` checklist and `✅` to the title. Choose the options, then remove `HOLD`. The card goes to `Analysis`, or to `Implementation` when you ticked `skip analysis phase`. Create a card directly in `Analysis` to use the project defaults without preparing a checklist. You can also add a `Workflow` checklist by hand. A missing item uses the project default in force when that step reads it.

A card that you move back to `Normalization` is prepared again, also when its title still has `✅`: kankan sets `HOLD`, adds the items its checklist lacks, for example options added by a newer version, and comments again. The items already on the card keep their ticks. kankan notices the return only if it read the board while the card was elsewhere (once a minute by default, see `poll_seconds`). If you moved the card out and back faster, or while kankan was stopped, remove the `✅` from its title: kankan then adds `HOLD` and the missing items, without a new comment.

When a started card returns to `Normalization`, kankan releases its former agent and puts the card on `HOLD` with a `Reset card` checkbox in `User Commands`. Remove `HOLD` with the box unticked to keep the comments, attachments, branches and checklist choices. The card starts a new workflow run. If you want to keep a branch with a custom integration target, restore the label named in the reset comment.

Tick `Reset card` and leave `HOLD` on to start over. This deletes the previous comments, kankan’s attachments and the card’s branches, and restores the checkboxes to their defaults. User attachments stay on the card. If Trello refuses to delete a comment, its author must remove it before the reset can finish. Wait for the fresh normalization comment before removing `HOLD`.

You can ask an agent to add a card for you while you talk with it, for example "add a card in Analysis titled Fix login timeout, asking to investigate why login expires after 30 seconds". The agent runs `kankan card add "kk: Analysis" "Fix login timeout" "Investigate why login expires after 30 seconds."`, gives you the card's link and goes on with its work. The card goes to the top of the list unless the request names another position (`--pos bottom` or a number), and then follows the workflow like any card you create.

You can also ask an agent to change a card that already exists, for example "that rule must be dropped too, change the card". The agent reads the description with `kankan card read <card>`, changes what you asked and replaces the whole description with `kankan card edit <card> <description>`, then gives you the card's link. `<card>` is the card's ID, short link or link. Only the description changes. A card in `kankan`, `Implementation`, `Review`, `Integration`, `Blocked` or `Done` cannot be edited, also after you rename the list, and neither can a card that an agent instance holds. The last write wins: a change you make on the board between the agent's reading and its edit can be lost without a warning. When the error says that repeating the edit is safe, the description may or may not have been replaced.

The options let you skip individual analysis files, approve them automatically, skip review, or change which tests and team reviews run. `skip focused tests` skips separate focused runs; when it alone is ticked, the implementer and integration still run the full suite. `skip full test suite and kankan verify` skips the full suite and verification while allowing focused tests. The options are independent: tick both to skip every test. With only `skip focused tests` ticked, the implementer can still run the failing tests of a failed full run or verification and those needed to diagnose and repair it, and an agent can run a failing test again on its own to judge whether the load of the machine made it fail. Card instructions can ask for more tests. Integration still synchronizes and checks the exact commit it will merge. Use `do not use <harness> for <phase>` to choose the agents of a card: a ticked item keeps that harness, whatever its model and effort, from taking the card in that phase. You can tick several of them; the card then goes to a harness that none names. To keep a card on a single harness, tick the items of all the others. Normalization offers an item for every known harness in every phase, including disabled harnesses. Tick an item before enabling its harness to exclude it from the card. An unticked or missing item allows the harness under the usual assignment rules. If an item is missing on an older card or for a harness added later, add it by hand or normalize the card again. A ticked `only use` item on a card from an earlier version still requires the agent it names. The phase names for these options are `analysis`, `implementation` and `review`. When the phase has configured agents but the card's ticked items (or, in implementation, its implementer label) allow none of them, kankan adds `Error` and comments with the reason and the fix. If `do not use` items rule out every agent, untick one of them or enable another agent on the phase's setting card. Otherwise untick or change the conflicting items, remove an incorrect implementer label, or choose the agent that the item or label requires on the phase's setting card when it is still offered. Once an agent matches, the card goes on and kankan removes the `Error` it set. A card whose matching agent is only busy or unavailable for a while waits instead.

### 5.2 Approving, reviewing and integrating work

The analyst attaches the functional specification, technical specification and implementation plan in order. Review each file and tick its acceptance item under `User Commands` to proceed, or comment on the card to request changes. When the analyst resubmits a file, kankan replaces its attachment. The implementer checks the plan and asks for `Revised plan accepted` unless the card skips the plan or auto-approves the implementer's check.

When a card in `Analysis`, `Implementation` or `Review` waits only because every agent is taken (each harness that could take it is already working in that phase, or has reached its maximum number of instances; for a question card, only the maximum counts), because a [usage reserve](#43-pausing-and-resuming) holds, or both, kankan adds the unticked item `Force start` to its `User Commands` checklist, within one poll of the board. The item itself brings no comment, but a card that waits because of a reserve can get the comment about the reserve. A card that is taken at once, or that waits for anything else (for example `HOLD`, a dependency, an overlap or an approval), does not get it. The same holds when every harness that could take it is logged out, paused or out of usage allowance; if at least one of them is only busy, at its maximum or reserved, the card gets the item. `Integration` offers it only when the reserve alone keeps the card waiting, never for a missing agent. Tick the item and kankan gives the card to an agent within one poll, ignoring both limits and the reserve and starting an extra agent if needed (in `Integration` it ignores only the reserve). A free unreserved agent is still used first, and every other rule holds, such as the `do not use` items and the implementer label. A paused or used-up harness still takes no card. The reserve stays on for the other cards, the next phases of the same card, and the team reviews and partners of the agent started. The agents already at work go on, and other cards wait until their harness is within its limits again. Each forced card can start one more agent, which uses your machine and your usage allowance. You can untick the item until kankan has given the card to an agent. A tick is good for one start: the item disappears when an agent starts the card, and a later wait for a free agent or for a reserve gets a new, unticked one. If something else holds back a ticked card, the tick stays and the card starts once the obstacle is gone.

The implementer's type appears as a label named `impl: <type>` (for example `impl: claude-opus55-medium`; a label with the bare type, set by an earlier version, still counts), and later fixes go to the same type. If that type no longer serves the implementation phase when the card comes back, kankan removes the label and any implementer can take it; removing the label yourself has the same effect. kankan also removes the label when a pause, a usage reserve, a usage limit or a used-up allowance stops that type, under the conditions of [§4.1](#41-starting-agents) and [§4.3](#43-pausing-and-resuming). A reviewer from a different harness is preferred when available. The other phases show the agent type too, with `analysis: <type>`, `review: <type>` and `integ: <type>` labels: each card keeps one label per phase, that of the last agent type that started it. A card that already has the `question` label when an agent takes it gets no agent type label, while a card that the analyst finds to be a question keeps the `analysis:` label it got when the analyst started. Only `impl:` has an effect; the others are informative, so you can remove or add them freely. Each of the first three reports in a review cycle sends the card back to `Implementation` for fixes. Read the report and the implementer's outcome comment to see which objections were applied or rejected. A fourth report sends the card to `Integration` without further fixes or an implementer outcome, and kankan adds the red `Review overflow` label to the card; kankan never removes it, so remove it yourself once you have handled the last report. With the default review skill, a reviewer reports every problem it finds in the change in one report, minor ones included. Each objection opens with a plain-language summary covering when it happens, likelihood, effects and fix effort, so you can weigh the report without reading the code. The reviewer reads the whole change again until a complete pass finds nothing new (2 to 6 passes) and aims for many problems without having to reach a number; fewer problems, or none, can be a normal result. Just before the card leaves `Review`, a comment such as `Review passes: 3 (4, 2, 0 new objections)` shows how many new problems each pass found. Apart from a board member's request, a problem that the implementer answered with a reason is not raised again unless the reviewer finds that reason wrong or outdated, and then only once. A request reopens only answers given before it. Once the implementer refuses the requested problem with a reason, that request no longer reopens it; an answer given after the request can be contested at most once, and after the implementer answers that contest the problem is settled unless you write a new request or the code changes so that the answer no longer holds. The exception is that a requested problem judged correct but left unfixed is raised again while it is still present. When you ask for such a fix, the implementer fixes a problem it judges correct rather than leaving it out because of cost. When the implementer refuses a requested fix, a comment on the card gives the reason. A repository's own review skill or the card's instructions may ask for something else. Moving a card back from `Integration` or `Done` for fixes starts a new review cycle. The implementer judges the last report if it is still unjudged, and new reports continue numbering after the existing reports. A review that finds no problems sends the card directly to `Integration` at any point in the cycle. The integrator synchronizes with the target branch, verifies the resulting commit where required, merges the work and moves the card to `Done`. A failed test sends the card back to implementation and the third failure blocks it.

With the default implementation skill, the implementer leaves out the review objections whose ratings show that the fix costs more than the problem is worth. By default it skips an objection when its likelihood is below `possible`, its effects are below `serious` and its fix effort is above `small`, or when its likelihood is below `certain`, its effects are below `serious` and its fix effort is above `medium`. The implementer neither judges nor fixes a skipped objection. Its outcome comment counts the skipped objections and lists each one with its ratings and the rule it met, and later reviewers do not raise them again. To have a skipped objection fixed, comment on the card naming it, for example "fix objection 4 of review_2.md"; the same kind of comment asks for the fix of an objection answered as not valid or as correct but left unfixed. Until the implementer answers, a reviewer may raise it again quoting your request and the implementer does not skip it. The implementer judges it: a correct problem is fixed even when costly, while a wrong or unsound one is refused with the reason in a comment on the card. After that answer the same request does not reopen the problem indefinitely; the later-review rules above apply. On a card already in `Integration` or `Done`, move the card back to `Implementation` so that an agent acts on it. A reviewer may also raise a skipped problem again when later changes made it more likely or its effects worse. A skip lasts for the whole life of the card: changing the rules later does not reopen it. The setting `skip_objections_when` changes the rules, and an empty value turns them off ([configuration reference](#appendix-b-configuration-reference)).

Reviewers run focused tests when they need them to judge a change and the card allows focused tests. Team review teammates run no tests when the card skips focused tests; otherwise, with the full policy and the suite warden on, they may run focused tests, and in other cases follow the phase's test policy. When the full suite is required in integration, `kankan verify` runs it on the synchronized commit if the project has a test command. With a blank command, the integrator runs the full suite, through a partner when one can be used. Card instructions can ask reviewers or integrators to run more tests. A card whose merge would change no file, such as a merge request with nothing new to merge, runs no tests and no verification in any phase, and its merge says `Kankan-Tested: no-changes`.

#### Tokens used by a card

kankan counts the tokens that agents, their partners and their team review teammates use on each card, with input, cache writes, cache reads and output kept separate. It is always on, needs no setting and uses no tokens itself. When kankan finishes a card itself, after its integration or after you tick `Question done`, it attaches `card-cost.md` and then posts a comment with the totals, for example:

> kankan: tokens used by this card: input 314 k, cache writes 1.24 M, cache reads 27.9 M, output 227 k. Details in `card-cost.md`.

The comment mentions nobody.

The file has two tables: one by phase (`Question`, `Analysis`, `Implementation`, `Review`, `Integration` and `Total`, divided into the agent, partners and team review when those used tokens) and one by model. A card that goes through a phase several times has all its rounds added up. The four columns never overlap and are not summed together. A kind that a harness does not report shows `–`: Devin reports no cache writes, which are part of its input. Numbers of 1,000 and more are shortened to three significant digits with `k` or `M`.

Anything that could not be counted is listed under `Not counted:`, the last row is `Total (incomplete)` and the comment says `(incomplete)`. A card that agents had already worked on before this feature was installed is counted only from then on, and the list says so. When nothing could be counted, the comment says so instead of stating totals.

Both appear within a few minutes of the card's arrival in `Done`, also when you have moved or archived it meanwhile, and after the next start if kankan was stopped. When kankan finishes the same card again, a new comment is posted and the new file replaces the earlier one; a file of the same name that you attached is kept. A card that leaves the workflow another way (you move or archive or delete it) gets neither. Agents do not receive the file. `kankan cost <card>` shows the same tables at any time, also while an agent is working, when it says that only completed requests are counted.

The counts have these limits:

- The few requests Claude Code makes for itself in the background, such as the one that titles a conversation, are not counted (about 7% of cache reads and 3% of output).
- Conversations you start by hand in an instance's working folder while it holds a card are counted as the card's.
- What a harness deleted before kankan counted it, for example during a long stop, is listed as not counted.

### 5.3 Questions and replies

Add the lowercase `question` label to a card in `Analysis` or `Implementation` to ask about the code. An unlabelled card in `Analysis` can also be classified as a question by the analyst. An implementer answers in a comment without merging code. A question does not wait for a busy agent: it takes any free slot within the maximum. An answered question keeps its slot while its agent still holds the card. Comment again to continue the conversation. Tick `Question done` under `User Commands` to close the question and free the slot. To turn the discussion into a task, remove `question` or ask for a code change; if your request is ambiguous, the agent asks you to confirm first. The agent posts a summary of what to implement and the card goes to the top of `Normalization`, where you choose its options and remove `HOLD`, or to the bottom of `Analysis` when normalization is not used. The analyst then treats the summary as the specification. To ask for a report as part of the same exchange, say what should be written and committed.

When an agent adds `Answer needed`, reply in a comment on that card from your board account. kankan confirms with `kankan: forwarded to the agent.`; if that reply does not appear, repeat your comment. Comments from people who are not board members never reach the agents. The same applies to a harness prompt summarized on the card: a harness confirmation (such as a dangerous `rm`) cannot be approved from the board, so reply with instructions, or attach to the agent's session to confirm it there yourself. Agents can read attachments you upload to the card, subject to the size limit in the [configuration reference](#appendix-b-configuration-reference). An instance waiting for input shows `🟢` while its prompt cache is warm and `⚪` after expiry. `👷` denotes work and `😴` a stall.

**Card title prefixes.** kankan places an emoji and a space at the front of a card's title to show its state (and omits these prefixes from `kankan status`, commit messages and comments):

| Prefix | Meaning |
|---|---|
| `👷 ` | An agent is working on the card. |
| `😴 ` | The agent holding the card is stalled (for example on a usage limit or an unrecognized screen). |
| `🟢 ` | An agent holds the card and waits for you, with its prompt cache warm. |
| `⚪ ` | An agent holds the card and waits for you, after its prompt cache has expired. |
| `🧪 ` | The agent holding the card is waiting for a full test run in the suite warden queue. |
| `✅ ` | The card is normalized and waiting in `Normalization`. |
| `🚦 ` | The card is unheld in `Analysis`, `Implementation`, `Review` or `Integration` and waiting for its turn. |
| `🔥 ` | The card's fast-poll window is open (placed in front of any other kankan prefix, including `🚦 `). |

`🚦 ` appears within one poll when an open card in `Analysis`, `Implementation`, `Review` or `Integration` waits for a free agent slot (including waiting for the integrator in `Integration`, or while an instance waits on a full test run or blocked agents fill the maximum), a usage reserve, a file overlap in `Implementation`, or an unfinished dependency (in `Implementation`, or in `Analysis` after analysis is complete). It applies to task, question and merge-request cards, never to control cards. A card does not show `🚦 ` while it waits for `HOLD`, a missing description or other errors, user approvals or input, agent restrictions or a disabled phase, or because every harness that could take it is unavailable (for example paused, logged out, stopped by a usage limit, out of usage allowance, repeatedly failing to start, or without a valid model check) — except that a card already waiting on a file overlap or an unfinished dependency keeps `🚦 ` even when harnesses are paused or unavailable. When an agent starts the card, `👷 ` replaces `🚦 `; while a newly assigned agent is still starting up, `🚦 ` stays until `👷 ` replaces it. kankan removes `🚦 ` within one poll when the card stops waiting for a qualifying reason or moves to `Blocked` or `Done` (unless an active instance holds it there), and normalizing a card in `Normalization` replaces a leading `🚦 ` with `✅ `. Removing `🚦 ` by hand while the card still waits does not keep it off: kankan puts `🚦 ` back at the next poll. If both appear, kankan's own `🔥 ` fast-poll indicator precedes `🚦 ` (`🔥 🚦 ...`); a `🔥` you wrote yourself in the title stays after `🚦 ` (`🚦 🔥 ...`).

**Who is notified.** Trello notifies the people shown on a card (its card members) of every comment on it. By default kankan adds nobody to your cards, and on a card that never had card members it mentions someone only in the comments that need you: questions, errors, blocks, answers, summaries of what to implement, files waiting for your approval, the comment that a card is normalized, invalid settings and headings, alerts, the third failed test run, a push that failed, and on the `Login` card what needs someone to sign in. The mention goes to the card's creator, or to the board's admins when kankan created the card or its creator is unknown (always the admins on the `Login` card). Routine comments, such as claims, moves, notes, review reports and waits for other cards, mention nobody: to follow a card closely, join it or watch it in Trello.

Set `add_card_members=yes` to have kankan add the board's admins and ordinary members (excluding its own account) to the cards in the workflow lists that never had card members, so that Trello notifies them of every comment. Turning it on adds nobody at once: each card gets them when an agent next takes it, or when it is normalized or has invalid headings. Turning it off removes nobody: to stop notifications, leave the card. The `Alerts` card gets card members whatever the setting, the other cards of the `kankan` list get none, and a card whose card members were all removed gets none back and mentions nobody.

### 5.4 Instructions for a card

Use level-two headings in the card description to give different agents specific instructions. Write a phase before a harness or type when using both. More specific sections take precedence. Keep the requirements shared by all agents in the main description.

```markdown
## agent: all
Use the existing test fixtures.
## agent: review codex
Check the fallback on a second review pass.
```

Targets can be `all`, a phase (`analysis`, `impl`, `review`, `integration`), a harness, a phase and a harness, or an agent type, which may leave out the version and effort (`codex-gptsol` reaches every GPT Sol model of Codex). A section under `## agent: none` (or `no`, `skip`, `ignore`) reaches no agent: use it for notes meant for the people on the board, who can all still read them. A heading meant as ordinary text must not begin with the word `agent`. The board's `Instructions` card lists the accepted targets. Fix the heading if kankan adds `Error` and comments that a target is invalid.

### 5.5 Blocked work

Read the block comment. For a decision, reply on the card and move it to the phase that should continue. Moving it out of `Blocked` resets its test and review counters. For a blocked merge, run `kankan resolve <shortLink>` to open the blocked worktree, finish and commit the resolution there, then run `kankan resolve <shortLink> --done` to return the card to `Integration`.

### 5.6 Logins, alerts, unrecognized screens and usage limits

For Antigravity, comment `login agy` on the Login card. Follow the posted sign-in link and reply with `code: <code>`. You can also sign in on the host with `agy login` or `agy login --no-browser`. The two Antigravity harnesses share this login: signing in resumes the agents of both `agy` and `agy3p`.

For Devin, log in on the host terminal with `devin auth login`; on a machine without a browser use `devin auth login --force-manual-token-flow`. Devin login cannot be completed through the board.

When a harness loses its login, its instances retain their cards and wait. Other harnesses can keep working. On the `Login` card, reply `login claude` or `login codex` (or `login` alone when only one harness is concerned) from a board administrator account and follow the sign-in instructions. Anyone who can read the card while the attempt runs could complete it with their own account, so on a board that people you do not trust can read, sign in from a terminal instead. For Claude Code, reply `code: <code>` if the login page displays one. You can sign in directly on the machine with the harness's login command instead. After a successful login kankan restarts the affected instances and archives the `Login` card. Reply `resume` if kankan asks you to retry the current login.

The `Alerts` card reports project and instance problems that belong to no work card. Its comments give the problem and the command or action to take. For instance failures that repeat, the alert counts the occurrences. When an instance's agent fails to start several times in a row (3 by default, setting `start_failure_threshold`), kankan gives the card the instance has not begun back to the queue, unless the card's ticked `do not use` or `only use` items or implementer label leave no other agent type, and the instance's agent type takes no card in that phase until the instance starts. The `Agent not starting` alert says which card went back or stayed, and `kankan status` shows the instance as `blocked: agent not starting`. kankan lets consecutive startup failures reach the configured threshold before the supervisor gives up. Once you have fixed what stopped the agent, `kankan instance recover <instance>`, `kankan up` or `kankan start` lets the agent type take cards again. Recovering a paused instance whose supervisor gave up also closes its session.

When a harness shows a screen kankan does not recognize, such as a new terms notice or an update offer, the instance is blocked after a few minutes (`screen_blocked_minutes`). If it holds a card, the card gets `Error` and a comment with the last lines of the screen. An instance that kankan is going to resume by itself is not reported this way; see [below](#kankan-resumes-agents-by-itself). For any other such screen, answer it in the agent's tmux session, or reply on the card with `keys:` followed by the keys to press, for example `keys: 2` or `keys: Down Enter` (at most 10 keys). kankan sends them only if the screen is still the one reported, then removes the `Error` once the screen is recognized again. An instance without a card shows as blocked in `kankan status` and posts an alert instead.

When a usage limit stops an agent, its instance stalls and no new instance of that harness starts; if the limit was met by a paid type, the harness's free types keep taking cards. A harness whose allowance is used up also stops taking new cards with its paid types, before any agent stalls (see [which type takes a card](#41-starting-agents)). If kankan knows when the blocking limit ends, the card gets a `Resume YYYY-MM-DD hh:mm` label with that time; a limit without a known reset gets no label. kankan resumes a Codex, Devin or Antigravity agent by itself ([below](#kankan-resumes-agents-by-itself)), and Claude Code resumes by itself too. The label goes away when the agent works again, and follows the estimate if it appears, changes or becomes unknown during the same stall. If a stop has been waiting on the limit of a Claude Code agent for 30 minutes, kankan comments on the card with the `kankan instance recover <instance> --kill` command that stops the instance now without losing work.

#### kankan resumes agents by itself

kankan types `resume` itself into an agent that a usage limit or a temporary error of its model service stopped, so you need to do nothing. What it does depends on the harness:

| Harness | After a usage limit | After a temporary error of the model service |
|---|---|---|
| Codex | kankan types `resume` | kankan types `resume` |
| Devin | kankan types `resume` | no special handling |
| Antigravity (`agy`, `agy3p`) | kankan types `resume` | no special handling |
| Claude Code | kankan types nothing: Claude Code resumes by itself | no special handling |

No special handling means that an agent that stops with its work unfinished gets the usual reminder and, if it stays stopped, `Error` on its card ([diagnostics](#7-diagnostics)). kankan resumes only its own agents, and only while they hold a card.

**After a usage limit.** kankan types `resume` after the reset that the agent reports, once for each reset. A time shown to the minute has passed when that minute has ended. Devin does not write the reset in its limit message, so kankan asks it for its usage report with `/usage`. On Antigravity kankan first closes the quota menu through `Not now`, never confirming the upgrade option. The instance stays `stalled` until the agent is seen to go on with its work. If the limit is still there and the agent reports a new reset, kankan tries again after that one. If no reset is known, for example for a workspace out of credits, the instance stays stalled for you, and you can reassign the card. kankan types nothing while anyone is attached to the agent's tmux session or while the agent's input line holds a draft: it waits and then goes on by itself. A question or an approval the agent was waiting for stays open. An agent that dies or is restarted during the stall is replaced at once; the new one waits for the reset and then gets its task again.

**A card you put on `HOLD` or move during the stall.** If you put the card on `HOLD`, move it, archive it or give it the `question` label while its Codex, Devin or Antigravity agent is stalled, kankan waits for the reset and then asks the agent to give the card back, instead of typing `resume`. The agent commits its work and gives the card back. If you undo the change before the reset, the agent gets `resume`. With an unknown reset, continue the agent in its terminal.

If you withdraw or change a suspension while kankan is typing its request after a limit, clear the unsent request in the terminal if it remains in the input line.

**After a temporary error of the model service** (Codex only). Codex retries by itself when its service is overloaded or the connection breaks. When it gives up, it stops with an error message. kankan then waits 10 minutes and types `resume`, again only while nobody is attached and the input line holds no draft. It tries every 10 minutes, at most 6 times in a row. Then it puts `Error` on the card, with a comment that quotes the error and names the tmux session: type `resume` there to go on. kankan removes the `Error` when the agent works again. The attempts are counted anew when the agent has worked for 10 minutes without such an error, when it has run a kankan command for its card, and after a restart. Meanwhile the instance stays `working`: it gets no reminder, no `Error` for inactivity and no `Resume` label, Codex still takes other cards, and `kankan status` does not show the agent as `stopped`. If you put the card on `HOLD` or move it, the agent is asked at once to give it back. kankan types nothing when the agent had already asked you, reported a problem, handed over a file for approval, answered a question card, asked for a full test run or finished its card before the error.

While kankan is going to resume an agent, `kankan status` shows one of these lines under the instance:

| Line | What it means and what you can do |
|---|---|
| `quota: resumes by itself after <time>` | Nothing to do. |
| `quota: resumes by itself once every user detached from its terminal` | kankan types nothing while anyone is attached to the agent's tmux session: detach. |
| `quota: input was withheld, leave scroll mode or continue it in its terminal` | Leave tmux copy mode if it is active, then detach. |
| `quota: resumes by itself once the text in its composer is sent or cleared` | Send or clear the draft in the agent's input line. |
| ``quota: the card was put on `HOLD` or moved, its agent is asked to suspend it after <time>`` | Nothing to do. Removing `HOLD`, or moving the card back, lets the agent get `resume` instead. |
| `quota: the reset time is unknown, resume it in its terminal or reassign the card when offered` | Type `resume` in the agent's session once the limit has ended, or tick `Reassign to another agent`. kankan resumes the agent itself if it reports a reset later. |
| `quota: its screen is not recognized, resume it in its terminal or reassign the card when offered` | Look at the agent's session and continue there, or tick `Reassign to another agent`. |
| ``quota: the quota menu did not react as expected, close it in its terminal with `Not now` `` | Antigravity only: choose `Not now` in the agent's session; kankan then continues. |
| ``quota: it is uncertain whether `resume` was received, continue it in its terminal`` | Check the agent's session and type `resume` if it has not continued. kankan does not send it a second time. |
| `overload: resumes by itself after <time>` | Nothing to do. |
| `overload: resumes by itself once every user detached from its terminal` | Detach from the agent's tmux session. |
| `overload: input was withheld, leave scroll mode or continue it in its terminal` | Leave tmux copy mode if it is active, then detach. |
| `overload: resumes by itself once the text in its composer is sent or cleared` | Send or clear the draft in the agent's input line. |
| `overload: its screen is not recognized, resume it in its terminal` | Look at the agent's session and type `resume` there. |
| `overload: gave up after 6 attempts, resume it in its terminal` | Type `resume` in the agent's session once the service works again. |

#### Keeping allowance and reassigning

To keep a harness's remaining allowance for your own work, tick its usage reserve or pause it on `Global Commands` before the allowance runs out ([pausing and resuming](#43-pausing-and-resuming)). A pause without an end lasts until you remove its tick; a pause until a usage reset ends at the reset shown on its item. Unlike a usage-limit stall, a pause also keeps the harness out of team reviews, partners and inspections; a reserve does not stop inspections or free models.

Typing `resume` into an agent that is waiting for your reply is not an answer, whether you or kankan itself types it: the card keeps waiting, keeps its `Answer needed` or `Error` label, gets no "resumed" comment, and an approval item stays unticked. Only other text typed in the agent's session by someone attached to it answers from the terminal; an answer that is the single word `resume` goes in a comment with more words.

To avoid waiting for the limit, tick `Reassign to another agent`, which kankan adds to the card's `User Commands` checklist once the stall is confirmed, whether or not a `Resume` label exists. The checkbox and the label are separate board effects: the checkbox offers reassignment, while the label only shows a known reset estimate. kankan saves the agent's uncommitted work in a commit named `WIP: reassign <card>` on the card branch (an unfinished merge is discarded instead, and a question's checkout is simply reset), frees the card at its place in the list and comments on what it did; in Implementation it also removes the implementer label. Another agent then takes the card in a fresh conversation and continues from the branch, the workflow step and the comments. In Review and Integration a second commit restores the branch contents from before the WIP, so the change under review is not altered. If no agent type other than the stalled one may take the card (the phase has a single type, or the card's ticked `do not use` or `only use` items allow no other), kankan unticks the item and comments why: change the agents or the items and tick again. The item disappears when the agent works again; a tick read after that, or after you moved the card or set `HOLD`, does nothing. The stalled instance stays stalled without a card; when its limit ends, kankan closes its old conversation and it becomes idle. It types nothing into that conversation.

### 5.7 Inspector fix cards

The Inspector is off by default. Set `inspector_enabled=yes` in `kankan.tune/config.properties` to turn it on. From then on, when kankan puts `Error` on a card in Analysis, Implementation, Review or Integration, it queues an inspection. An agent studies the error and prepares a fix card, preferring a different harness program and using the failed harness only as a last resort. A label you add by hand, a repeated report while the card already has `Error`, and errors on setting cards, control cards and Inspector fix cards start no inspection.

The Inspector runs as your account with restricted tools and a private home and scratch directory. The built-in Inspector profiles cover Claude Code, Codex and both Antigravity quota harnesses (`agy` and `agy3p`). It receives a copy of the committed files and a brief with known secrets redacted. It always starts a new, separate process with a fresh conversation, even when it uses the failed harness and the failed instance still holds the source card. Its tools may also read files elsewhere on the machine that your account can access. Such content may reach the model provider, the Inspector's logs or the diagnosis it returns.

The Inspector first searches eligible types using a different harness program from the agent that failed: `Analysis Agents`, then `Implementation Agents`, then the remaining configured types (other phases, `Team Review Agents` and `Partner Agents`). Within each group it picks the first eligible type by name and uses the model and effort of the setting card that supplied it. Only when no type of another program is eligible across all three groups does it search the same groups for an eligible type of the exact failed harness (including the failed type or a different model). Both searches apply the same checks: Inspector support, installed executable, login, pause, usage limits (including an instance stalled by a usage limit), model verification, cost and any 15-minute block after a prior Inspector logout or usage limit (logout blocks every harness sharing that program; a usage limit blocks only the affected harness). Because `agy` and `agy3p` share one program, when either fails the other remains excluded; only the quota harness that actually failed is eligible for the fallback. For an error independent of an agent attempt, every harness is considered in a single search through the same groups.

One inspection runs at a time per project, independently of the phases' capacity, and the source card keeps following its usual workflow. If a stopped fallback run is restarted, kankan selects again so a newly available harness takes priority and a newly blocked one waits.

`kankan status` (text and JSON) lists the queued and running inspections and the reason one waits. When no type can run, it explains every harness with an adapter (including project-defined adapters and those whose programs are missing): missing Inspector support versus a missing executable (or an unavailable model group), setting-card absence (disabled, no type configured, choice in progress or unavailable model) and all applicable candidate reasons (pause, logout, usage limit, unverified model, cost refusal naming the setting card, shared-program exclusion and any active block from a prior inspection run with its cause), updated even during backoff and replaced by the selected type once the inspection starts. Other waits, such as `HOLD` on the source card, a closed destination list, another inspection running or the ten-card cap, still show their own reason.

For a cause it can act on, kankan creates one card at the bottom of `Normalization`, or of `Analysis` when normalization is off. In `Analysis` the card has `automatically approve functional specifications` and `skip analysis phase` unticked whatever the defaults say. The card describes the symptom, the cause and its evidence, the requested fix (naming who must act when it is a person or a provider) and how to verify it. It carries the failed agent's screen as a text attachment, or the Inspector's own screen when there is none. The source card gets one comment linking to it. When the evidence is not enough, the source card gets a `kankan: inspection inconclusive` comment saying what was checked and what is missing. A run that fails twice or gives an unusable answer gets `kankan: inspection failed`.

Removing `Error` or moving the source card out of those lists before the fix card exists ends the inspection. A fix card that already exists is always completed. At most ten fix cards wait in the list where they were created. Moving one out of that list, archiving or deleting it frees a slot; a card moved back later does not count again. While ten wait, new fix cards wait too, and status says so. If kankan cannot tell whether the board created a fix card, status and `kankan reconcile` show the card's marker; `kankan reconcile --fix` adopts the card that carries it.

Turning the Inspector off again leaves queued inspections waiting; a fix card already created is still completed and linked.

### 5.8 Full test runs one at a time

Two full test suites that run at the same time compete for the same cores: both take longer, and tests can fail because of the load. The **suite warden**, on by default, runs full suites one at a time, in the order they were asked for, among all your projects on the machine. It covers the full runs of implementers, reviewers and integrators, and the verification that kankan makes before it merges a card. Runs of single files or tests do not wait.

An agent that needs a full run gets a **ticket** and ends its turn. While it waits:
- the card's title starts with 🧪 and the state of its instance is `waitingtests`;
- one comment tells the place in the queue, when the run should start and end, and until when the agent waits. When the run is over, the same comment says how it ended;
- `User Commands` has the unticked item `Stop test suite`. Tick it to stop the run, or to take it out of the queue. The agent is told that you stopped it, and asks you how to go on when the log shows nothing to fix. A verification that you stop is neither a pass nor a failure: the card is not merged and not sent back.

Your comments on the card do not interrupt the wait: the agent reads them when it next waits for you. `HOLD` or moving the card cancels the run. While an instance waits for a run that should end in 5 minutes or later (`suite_short_wait_minutes`), another instance of the same type may start on another card.

Estimates come from the last ten complete runs of the same command. Without any, kankan assumes 30 seconds, so in a project with a long suite the agent checks its first ticket a few times.

- `kankan suite status` shows the queue. The runs of other projects appear without details.
- `kankan suite cancel <ticket>` stops a run, like the item on the card.
- Set `suite_warden` to `no` in `kankan.tune/config.properties` to turn the suite warden off: agents and kankan then run full suites as soon as they need them. The change applies from the next full run.

**Turns among containers or users.** Projects take turns with each other when they use the same turn folder. By default it is `~/.config/kankan/suitewarden`, which covers one user on one machine or in one container. When several containers of a host, or several users of a machine, share the same cores, prepare a common folder on a local disk of the host, not on a network filesystem, and mount it in every container. Every participant must be able to create files in it:

```bash
mkdir -p /data/exchange/kankan-suite && chmod 1777 /data/exchange/kankan-suite
```

Then set `suite_turn_folder` to its full path in each project, in `kankan.tune/config.local.properties` because the path belongs to the machine, or give it to `kankan init`. kankan never creates a folder that you named: a disk that is not mounted would otherwise be replaced silently by a private folder. A project that does not name the folder does not take turns with the others.

The queue never prevents the tests from running. When the folder cannot be used, or another participant keeps its turn too long, the run starts without waiting, and the answer to the agent, the comment and `kankan suite status` carry a warning. `kankan doctor` always says whether the suite warden is on and which folder it uses, and checks that the folder can be written and locked.

## 6. Merging agent work

kankan writes the default integration branch, `kankan-agents` by default, and its own per-card integration branches. To bring the agents' work into your branch (`main` in the examples), run `kankan release` in the project, in a terminal. The agents may keep working meanwhile; agents cannot run it. Keep the integration branches available for kankan to update by leaving them unchecked out.

`kankan release` first checks, in this order, that no other release of the project runs, that `kankan-agents` has work that `main` lacks, that `main` has no commit that `kankan-agents` lacks (otherwise run `kankan merge-request` and let its card reach `Done` first), that a checkout of `main` has no uncommitted changes and no file that would be overwritten by the release, and that a test command is set. It then runs the full suite on the commit `kankan-agents` has at that moment, in a folder named `release` beside the agents' worktrees. Your checkout stays free. When the suite passes, `main` moves to exactly that commit as a fast-forward, with the files of its checkout, and the command lists the cards released. Nothing is pushed, and no commit is created. When `main` changed meanwhile, it stays as it is and the command says what to do.

The release folder is kept between releases, so files that Git ignores, such as installed packages, stay; everything else is brought to the commit under test. You can delete it to start from a clean one. A new folder has none of the ignored files: set `release_prepare_command` to a command that prepares it, such as creating a virtual environment and installing the dependencies. It runs at each release before the tests, with the same time limit. Both that command and the test command run with the environment of your terminal, so name what they use in the folder (`.venv/bin/python`) rather than relying on an activated virtual environment. When the preparation fails, nothing is merged.

The full suite always runs, also after a documentation-only change or on a commit that already passed. With the [suite warden](#58-full-test-runs-one-at-a-time) on, it waits for its turn like the agents' runs, and `kankan suite status` lists it as a release. Ctrl-C, closing the terminal or `kankan suite cancel` stops it, and nothing is merged. Start it with `nohup kankan release` to let it survive the closing of the terminal.

When the suite fails or exceeds the time limit, `main` does not move. The command shows the end of the output and the path of the complete log, and creates a card at the top of `Analysis` titled "Fix the full test suite at `<commit>`", with the log attached and `skip full test suite and kankan verify` ticked. Its agents run the failing tests and, unless the card skips focused tests, those of what they change, never the full suite; when the fix is integrated, run `kankan release` again. While that card is still open, a new failure comments on it instead of creating a second one.

`kankan release --skip-tests` moves `main` without running the suite, after the other checks. When the project has no test command, `kankan release --find-test-command` has an agent of the `Analysis` phase look for the command that runs the full suite, and the one that prepares a fresh folder. It shows the proposal; you accept, edit or decline it. Accepted commands are saved in `kankan.tune/config.local.properties`, for this clone only; move the lines to `kankan.tune/config.properties` to share them. kankan has not tried the commands, and setting a test command also makes kankan verify, in integration, the cards that do not skip the full suite.

To merge by hand instead, stay on your branch and run `git merge kankan-agents`. From another clone you can fetch and merge the published branch when `push_main` is enabled.

To have only `kankan release` run the full suite, tick `skip full test suite and kankan verify` in the workflow defaults ([section 9.3](#93-tests-and-configuration)).

### Per-card integration branches in the phase workflow

Label a group of cards `integration:cms-rework` to integrate them into `cms-rework`. kankan creates the branch from the default integration branch and shows the work it contains on the `Integration cms-rework` control card. Use `Update from kankan-agents` there to bring default-branch updates in, and `Merge into kankan-agents` to bring the group's work back. Each tick creates a merge-request card and is cleared by kankan. The control card goes to `Done` once the group's work is merged. Keep a card's label stable once its work branch is created.

Use `kankan merge-request my-work` to bring a snapshot of your branch into the default integration branch. If you omit the source, kankan uses the configured user branch. Use `kankan merge-request my-work --into cms-rework` to bring existing work into an integration branch kankan owns or create a missing one. With `--into cms-rework` and no source, the snapshot comes from the default integration branch. An existing branch owned by you cannot be a target. Choose a new target name to bring that existing branch in as the source.

The request pins the source commit when it creates the card. Use `--remote` to take the source from `origin`, or `--bottom` to put the card at the bottom of `Implementation`. When normalization is enabled the card starts there with `skip analysis phase` and `skip review phase` ticked. Remove `HOLD` to send it to implementation. Untick the review skip if you want conflict resolution or other changes reviewed. A plain merge goes directly to integration.

## 7. Diagnostics

- Run `kankan status --verbose` to see the dispatcher, phase settings, instances, held cards, waiting reasons and branch divergence. Each phase line starts with the assignment `kankan up` accepts (for example `impl=claude-opus55-medium:8,codex-gpt62sol-medium:8`), so you can copy it to restart that phase with the types and maxima it runs, the harnesses you enabled on the card included; `max default:` shows the maximum given to an entry written without one.
- While a harness is paused on `Global Commands`, `kankan status` shows `Paused:` before `Usage:`, for example `Paused: claude until 2026-12-24 11:00, codex`. A harness without a timed end is named without `until`. The JSON output has the same information.
- While a usage reserve is ticked, `kankan status` shows a line such as `Usage reserve: claude above 80% (in force until 2026-12-29 10:00), codex above 80%` after `Paused:` and before `Usage:`. The part in parentheses appears only while the reserve holds, and is `(in force)` when its end is not known. The JSON output has the same information.
- `kankan status` shows a `Turbo:` line after `Usage reserve:` (or `Paused:` when no reserve is shown) and before `Usage:`, such as `Turbo: on` (inactivity pausing off), `Turbo: on (pauses in 24m if idle)`, `Turbo: paused (idle for 35m)`, `Turbo: off (disabled by Trello rate limit at 2026-12-30 14:20)`, `Turbo: off`, or `Turbo: off (disabled by turbo_mode=no in kankan.tune/config.local.properties)`. Times are in your machine's time zone; remaining minutes round up (at least `1m`) and elapsed idle minutes round down, and idle state is recomputed from the saved last activity time even while kankan is stopped. The JSON output includes the same state under `turbo`.
- Under `Usage:`, `kankan status` shows one line for each harness that serves a phase, for example `claude: 5h 41% left, resets 2026-12-24 00:10; week 51% left, resets 2026-12-24 11:00 (read 1 min ago)`. Times are in your machine's time zone, percentages are rounded down (`<1%` when less than one percent is left) and a window the harness does not report is left out. A line ending with `last reading failed` shows an earlier reading still in use; `codex: unknown (not read yet)` and the like show that there is no usable reading.
- A waiting card can show `reading harness usage`, while kankan reads the allowances; `<harness> allowance used up, resets 2026-12-24 11:00` (without the time when the reset is not known); `claude usage reserved above 80% until 2026-12-24 11:00`, naming the reserved harness whose reserve ends first (without the time when the end is not known), a wait that `Force start` can end in all four phases; or `<harness> paused` and `<harness> paused until 2026-12-24 11:00` when only paused harnesses may take it.
- A card waiting for a free agent shows reasons such as `type claude-opus56-high busy` or `max reached`; in `Analysis`, `Implementation` and `Review` you can start it anyway with `Force start` ([Approving, reviewing and integrating work](#52-approving-reviewing-and-integrating-work)). A ticked card that still waits shows what keeps it waiting apart from what the tick ignores. A phase can show more agents than its maximum while forced cards are at work.
- `workflow agent unavailable` means that no agent type the card accepts can take it at that moment; by itself it does not tell a card that cannot match any configured agent from one that is only waiting. When the phase has configured agents but the card's ticked items or, in implementation, its implementer label allow none of them, kankan puts `Error` on the card and comments with the reason and the fix. When a matching agent is only busy or unavailable for a while, the card waits without that report.
- Under `Setting cards:`, a harness switched off on a phase card is listed as `disabled`, and one whose choice is not complete and that has no type yet reads `<harness>: not in use, choice in progress on <card>`. A phase whose card has every harness disabled keeps its cards waiting with the reason `no agent type enabled`. A setting card gets `Error` and a comment when the program of an enabled harness is not installed.
- Just before `Setting cards:`, `kankan status` also prints `teamreview=...` and `partners=...` with the types in force on `Team Review Agents` and `Partner Agents`. You can pass each line as one argument to `kankan up`. An empty `teamreview=` or `partners=` means none is selected, and passing it to `kankan up` clears that list. If kankan stopped using a displayed type because it is no longer free, passing it to `kankan up` accepts its cost.
- `teamreview unavailable` or `partners unavailable` means kankan cannot determine the whole list, for example because a harness no longer offers one of its types or a harness with a selected type is not installed. These lines are not arguments for `kankan up`. To clear a choice kept for a harness that is no longer installed, you may need to reinstall the harness and untick its switch on `Team Review Agents` or `Partner Agents`.
- Run `kankan claims` to see the state kankan recorded for individual cards.
- Run `kankan doctor` to check installed tools and repair missing board items and skill loaders. Use `--no-fix` for a report or `--offline` to check the machine without reading Trello. It also deletes the labels kankan created for agent types and usage limits, such as `impl: claude-opus56-low`, `review: claude-opus56-low` and `Resume 2026-12-22 18:30`, when no unarchived card of an unarchived list carries them. Labels of yours that only resemble them, such as `impl: backend`, stay. Archived cards and the cards of archived lists do not count: they lose such a label and do not get it back when restored. With `--no-fix` it only lists them. It also reports a manual step when the dispatcher or an agent is running a different kankan from the one you called, as after an update ([Updating kankan](#8-updating-kankan)).
- **Too many lists in board** means Trello has reached its list limit, which includes archived lists. To free room, use lists outside kankan's workflow. Use the board menu → **Archived items** → **Switch to lists** → **Delete** on an archived list whose cards you can discard. Deleting a list permanently deletes all its cards, including archived cards. To keep the cards, move the list to another board. Once there is room, run the command again.
- When `kankan doctor` repairs a project, it first asks Codex and Claude Code which models and efforts they offer, then updates the setting cards in the same run. Each harness has three seconds to answer. When it cannot answer, doctor warns and uses the list saved by an earlier refresh, then the harness's own model file (Codex only), then kankan's default list. A Claude model reported without efforts keeps the efforts of kankan's default list, or max to low when that list does not have it. Combinations that disappear are withdrawn from the setting cards as usual.
- Run `kankan reconcile` to compare the board with local card and merge records. Add `--fix` to repair inconsistencies it can resolve: it lists each repair, then only the issues that remain. Every issue it prints is followed by an indented `→` line saying why it is still there and what resolves it, for example `kankan up` when kankan is not running and only a running kankan restarts its instances. When kankan is not running, `kankan doctor` suggests starting it before running `kankan reconcile`.
- Use `tmux attach -t kk-<project>-<instance>` to see an agent's terminal with the default prefix. Detach with Ctrl-B then D. kankan postpones terminal writes while you are typing.
- When an agent ends its turn on a ready screen without a signal, kankan writes one reminder in its terminal after two minutes (or after `idle_ready_minutes` when that is set to 1). It repeats a suspension request when kankan asked the agent to give the card back; otherwise it sends a reminder for a file waiting for approval, the running-process reminder when the screen shows a process the agent started (Claude Code counts its background shells below the input line), or the general reminder telling the agent to finish and signal kankan (with `kankan answer` or `kankan handoff` on a question card). kankan sends at most one reminder per message it writes to set the agent to work (task start, user reply or comment, approval, full test run result, or suspension request; a restarted agent gets its task start again), and sends none while you are at the terminal (you opened it, typed in it or left it less than a minute before the stop or since, started the turn from the terminal, or typed in it while the agent was working: any key counts, scrolling included, except leaving with Ctrl-B then D), while the agent waits for you, an approval or a full test run, while it is stopped by a usage limit or logged out, while kankan is [resuming it after a temporary error](#kankan-resumes-agents-by-itself), or after a harness prompt. If the agent stays stopped, or stops again without a new message from kankan, its card gets `Error` after `idle_ready_minutes` (counted from the reminder when the agent never went on, from the new stop when it did, or from the stop when no reminder was sent; three times longer after a suspension request), with a comment naming its session (`tmux attach -t <session>`) and saying "also after a reminder" when kankan sent one (or the running-process message when a process is still running). If the agent works again after an `Error` and stops again, the card gets a new `Error` comment. Question cards get the reminder, never `Error`. One minute after the stop, `kankan status` shows `stopped` with the stop time and, once sent, the reminder time, until the agent works again or signals kankan (including after `Error`); the JSON output keeps `state` as `working` and adds both times. A Codex agent that kankan is resuming after a temporary error is not shown as `stopped`. `kankan yield` is accepted only when the card is suspended (`HOLD`, a move, archive or deletion by you, `question` on an analysis card, or a suspension request from kankan) and is refused otherwise.
- An agent waiting for the approval of a file returns to that wait after answering a forwarded comment. When it stops without saying so, and its turn changed nothing (a clean worktree, no new commit, no process still running), kankan puts it back to waiting after 15 seconds instead of setting `Error`, and comments posted meanwhile reach it as usual.
- Use `kankan instance recover <instance> --kill` after checking that an instance is stuck. It also ends the processes the agent started, such as a long command left running in the background. The dispatcher resumes its held card. If an upgrade left an instance running old kankan code, use an immediate stop and restart, or recover the affected instance.
- Use `kankan adapter check <instance>` to see how kankan reads an instance's screen, or `kankan adapter check <file> --harness codex` for a saved capture. A line `background work:` shows that the screen shows a running process the agent started.

## 8. Updating kankan

Run, in any folder:

```bash
kankan update
```

It installs the latest release. `kankan update 0.3.7` installs that version, also when it is older than the installed one. All your projects share one kankan, so the update concerns the whole machine. When projects are running, the command lists them and asks before stopping them, updating and starting them again:

```text
kankan 0.3.6 → 0.3.9
These projects are running and will be stopped, then started again:
  /home/me/coding/shop (3 agents)
  /home/me/coding/blog (1 agent)
Work in progress is interrupted and resumes after the update. Go on? [y/N]
```

Cards stay with their agents and resume. If another project was started while the question was open, the command asks again with the new list. If you decline, nothing changes. To let the agents finish first, run `kankan stop --graceful` in each project, then `kankan update`, then `kankan start` in each. Without a terminal, `kankan update` changes nothing while a project is running, unless you pass `--yes`. A project that is only set to start at boot is left as it is. Finish an open `kankan resolve` by hand, as after any `kankan stop`.

When a stop or the installation fails, you interrupt it, or someone starts a project while the others are being stopped, the previous kankan stays and the stopped projects are started again with it. When the installation succeeds but a project cannot start with the new version, the new version stays and the project is named with the reason and the command to run; `kankan update` without a version goes back to the latest release. If the update is cut off, for example by a reboot, run `kankan update` again. Agents cannot run `kankan update`, and it does not update a developer's checkout.

If you installed kankan with `PIPX_HOME` or `PIPX_BIN_DIR` set, set them to the same values when you update. With another `PIPX_HOME`, pipx would install a second copy elsewhere, so `kankan update` changes nothing and names both folders.

When a newer release exists, `kankan up`, `kankan start`, `kankan status` and `kankan doctor` end with a notice in your terminal, such as:

```text
kankan 0.3.9 is available (installed: 0.3.6). Update with `kankan update`. Changes: https://github.com/xtianus/kankan/releases/tag/v0.3.9
```

kankan looks for a new release at most once a day, `kankan doctor` every time (not with `--offline`), and it never updates itself.

**Updating from a version without `kankan update`** (installed from a clone): run `kankan stop` in each project, then the installation command, then `kankan start` in each. The clone is no longer needed.

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash
```

After an update, a board already on the phase workflow needs nothing else: `kankan update` starts again the projects it stopped, and you run `kankan start` in any project you stopped yourself. To upgrade a seat-based board, finish or stop the old work with `kankan stop --graceful` and run `kankan migrate` in its bound clone after installing the update. Migration converts the old list and label layout, preserves blocked work and moves the configured test command into `kankan.tune`. Rerun `migrate` if it is interrupted. Then run [`kankan up` with a shared list of types or the four phase configurations](#41-starting-agents). `kankan status` reports the board version independently of the installed version.

If you are not sure that everything was stopped before the update, run `kankan doctor` in the project: it says whether an old kankan is still running. To restart it, run `kankan stop` without `--graceful` and then `kankan start`, with the same kankan that ran `doctor`; the agents resume their work with it.

## 9. Advanced usage

### 9.1 Starting at boot

After saving the agent configuration with `kankan up`, run `kankan autostart enable` to install the systemd user unit and start kankan at boot. Enable user lingering with `loginctl enable-linger "$(id -un)"` if your user services need to run without an active login. `kankan autostart disable` removes the unit.

### 9.2 Customising the agents' skills

| Skill | What it covers |
|---|---|
| `kankan-workflow` | Shared card context, agent commands and how to communicate. |
| `kankan-analysis` | Classification, specifications, plans and approvals. |
| `kankan-implementation` | Revising the plan, coding, question cards and merge requests. |
| `kankan-review` | Reviewing the changes and writing review reports. |
| `kankan-integration` | Synchronizing, verifying and merging the exact tested tip. |
| `kankan-teamreview` | Consulting teammates and reporting how findings were handled. |
| `kankan-partners` | Delegating subtasks to partner agents, giving them every test run of the implementation, review and integration phases, and reporting the outcome. |

`kankan init` and `kankan doctor` create `kankan.tune` and its skill directories with readmes. To replace a skill, copy the output of `kankan skill show kankan-review` into `kankan.tune/skills-override/kankan-review/SKILL.md` and edit it. Use `kankan.tune/skills-extend/<skill>/SKILL.md` for additions to the shipped text or to your override. The effective text is the replacement or default followed by the extension. Companion files in the same skill directory can hold references or scripts.

Save changes in the main checkout. They apply from the next task and the claim comment names customised skills. Run `kankan skill show <skill>` again to inspect the effective text. kankan continues to enforce its workflow and Git checks. [Card instructions](#54-instructions-for-a-card) apply to one card. Skill customisations apply across the project.

`kankan.tune/config.properties` holds shared workflow defaults and settings. `kankan.tune/config.local.properties` holds local overrides and is ignored by Git. `kankan.tune/agents.json` can override the project's harness adapter. See the [configuration reference](#appendix-b-configuration-reference).

### 9.3 Tests and configuration

Set `test_command` to a shell command that runs your project's full suite from the card worktree. By default this verification is the only full run in integration. Setting or clearing the command during integration of a card that requires the full suite prompts the integrator to read its task again and follow the updated test instructions. `doc_globs` defines documentation-only changes. A card that changes no file at all needs no tests either, whatever the test command and the card's options. Set a test timeout long enough for a full run: it counts from the start of the run, not from the time it was asked for. A new agent worktree has none of the files Git ignores, such as installed packages: say in your project's agent instructions how to prepare it. When the command ends with exit code 126 or 127 (a program is missing or cannot be executed), kankan does not count a test failure: the integrator prepares the worktree and verifies again. Change shared or local settings in the main checkout. The next operation reads saved changes even before you commit them. A change to a workflow default applies to the next card normalized and to missing checklist items when read.

To run the full suite once, at release, instead of on every card, set `workflow.skip-full-test-suite-and-kankan-verify=yes`: cards then run only focused tests unless `workflow.skip-focused-tests=yes` also skips those, and [`kankan release`](#6-merging-agent-work) runs the full suite before their work reaches your branch. Untick the item on a card that deserves the full suite.

Set `phase_check_command` to a shell command of your own that kankan runs at the end of every phase of a card, before the card goes on, for quick rules of your project. It is empty by default, which checks nothing. It runs with `bash -c` in the card's worktree, on the card branch with everything committed, with three variables: `KANKAN_PHASE` is the phase that is ending (`analysis`, `impl`, `review` or `integration`), `KANKAN_INTEGRATION_BRANCH` is the name of the card's integration branch, and `KANKAN_MAIN_CHECKOUT` is the full path of your checkout, so a script that you keep there checks every card with the same copy. A command that concerns only some phases ends successfully in the others.

The command runs when the analyst hands over the last selected file (or completes an analysis whose files are all skipped), when the implementer declares a card done, when the reviewer finds no problems, and in integration twice: after the card branch is synchronized with its integration branch and before the merge. It runs for task cards and merge requests, also when they change only documentation. It does not run when a card is sent back, blocked or on `HOLD`, when a revised plan is handed over, for question cards, or in a skipped phase.

The command passes by ending successfully. Any other ending is a refusal, and what it printed is the reason. A command that runs for more than 2 minutes is stopped and counts as a refusal. The command only checks: the card does not go on while the changes it leaves stay in the worktree, or when it commits or checks out another branch. A refusal moves no card and adds no label or comment. The analyst or implementer corrects the branch and tries again, the reviewer reports the refusal as a problem in a review, and the integrator makes a small correction or sends the card back to `Implementation`. For example, to require a change to `CHANGELOG.md` before a card leaves implementation:

```
phase_check_command=test "$KANKAN_PHASE" != impl || git diff --name-only "$KANKAN_INTEGRATION_BRANCH"...HEAD | grep -Fxq CHANGELOG.md || { echo "add an entry to CHANGELOG.md"; exit 1; }
```

### 9.4 Starting over with `kankan destroy`

Stop kankan first. `kankan destroy` shows the inventory, asks you to confirm any work at risk with `discard uncommitted work`, then asks for `destroy <board name>` using the exact current Trello title. It deletes cards from kankan's lists, including archived ones, removes its registry entry, all the agent type labels (`analysis:`, `impl:`, `review:`, `integ:`, and the Claude or Codex ones without prefix set by earlier versions, such as `claude-opus55-medium`; also when a card of yours carries them) and the `Resume` labels no card outside kankan's lists carries, and removes its worktrees, refs and project state. The lists, Git branches, `kankan.tune`, credentials and unrelated board content are kept. With only local cleanup available, the phrase is `remove local kankan state`. Rerun the command after an interruption to complete cleanup.

From a script, supply each required phrase as a separate `--confirm "phrase"` argument. After a new `init`, the retained default integration branch can be reused. An old `integration:` label requires a branch that the new project state owns. Use a new target and merge from the retained branch to bring its work back.

### 9.5 Adapters and polling

kankan merges adapter settings from the installed defaults, `~/.config/kankan/agents.json`, then `kankan.tune/agents.json`. The project file can name supported models and efforts or customize terminal screen patterns. A model list in either file replaces the whole list for that harness (the project's wins over yours), and doctor then stops asking that harness for its models and shows a warning naming the file. Check a saved screen with `kankan adapter check` after making changes. The team review commands are the adapter fields `teamreview` (one round), `teamreview_keep` (the first request of a conversation that can be continued) and `teamreview_continue` (a further request in it). Another field, `teamreview_unsaved`, lists the arguments of `teamreview` that stop the harness from saving the conversation (`--no-session-persistence` for Claude Code, `--ephemeral` for Codex): kankan leaves them out of an analysis teammate's command so that its tokens can be counted, and deletes the conversation afterwards. If your own `teamreview` command has none of these arguments you need to change nothing. When a file sets `teamreview` without giving the other two, they are cleared for that harness, and when it sets `teamreview_keep` without `teamreview_continue`, the latter is cleared. So your own `teamreview` command is the one that runs in every round, and its conversations are continued only if you also give the other two commands. The adapter field `submit_delay_seconds` sets the pause between pasting and pressing the submit key. The default is zero seconds, and Devin uses 0.05 seconds. The accepted range is 0 through 2,147,483,647 seconds. If the composer still shows the pending message, kankan retries by pressing Enter alone. A failed delivery sets `Error` and posts hand-delivery instructions. A confirmed manual submission clears that delivery error. A reply that Devin wraps over several lines is confirmed like a short one. When kankan reports a failed delivery to Devin, follow the instructions in its comment to check what Devin received and continue the task. Removing `Error` while the same draft is still visible gives kankan a fresh pair of submit attempts.

Use `poll_seconds` for new board activity, `wait_poll_seconds` for replies to a waiting agent, and `settings_poll_seconds` for phase setting cards. The defaults are listed below.

While [turbo mode](#43-pausing-and-resuming) is active (`Enable turbo mode 🟢`, on by default), all four Trello board polling intervals (`poll_seconds`, `wait_poll_seconds`, `settings_poll_seconds`, `fast_poll_seconds`) are reduced to one third, rounded down to whole seconds with a 1-second minimum (`max(1, floor(V / 3))`), without changing timeouts (such as `fast_window_seconds` or `trello_timeout`), error back-offs, or local harness checks (`login_poll_minutes`, 15-minute background usage refresh). Turbo mode pauses after `turbo_idle_minutes` (default `30`, `0` turns pausing off) of inactivity detected from non-kankan board actions and, when enabled, the optional kankan Power-Up's passive presence signal, and disables itself automatically with a comment on `Global Commands` on the first Trello HTTP 429 rate limit. Keep turbo mode on unless it gets automatically disabled often; note that projects sharing one Trello bot token share Trello's rate limit.

A board member’s comment, checklist tick or untick opens or extends fast polling on cards in active workflow lists and on setting cards, control cards, `Global Commands`, and `Login`. Kankan checks them every `fast_poll_seconds` (3 by default, before Turbo scaling) while a window is open. The first action is noticed at the usual pace. Actions older than the window duration plus `settings_poll_seconds` and `wait_poll_seconds` are ignored, as are kankan’s own actions.

With the optional kankan Power-Up enabled, opening an eligible card in a visible desktop Trello tab can also start a window on the next regular poll. Visible views refresh the signal about every 15 seconds. Hidden tabs pause and observers publish no signal. A brief open can fall between polls if its signal ages out before the next poll. A device clock far ahead of or behind Trello can also keep its signal from opening or extending a window. Leave `fast_poll_power_up_id` empty to discover the enabled app, provide its ID to select it explicitly, or set it to `off` to disable the open-card signal. Comments and checklist actions still work when presence is disabled.

A window expires `fast_window_seconds` (60 by default) after the last open-card signal or noticed member action, whichever is later. It also closes when the card leaves its eligible scope. Set `fast_window_seconds=0` to turn off all fast-poll windows. `kankan status` lists the open windows and their remaining time.

While a card's fast-poll window is open, kankan puts `🔥 ` at the front of that card's title, before any other kankan prefix. It removes it when the window closes: on expiry, when fast polling is disabled, or when the card is moved or archived. Your title edits are preserved, as is any `🔥` you had already written in the title. Editing or removing the `🔥` by hand does not affect fast polling.

## Appendix A. Command reference

| Command | Use |
|---|---|
| `kankan --version` | Print the installed version. |
| `kankan init [<board-url>] [--credentials <file>] [--takeover] [--reauth]` | Bind or configure a project. |
| `kankan update [<version>] [--yes]` | Install the latest release, or a given one ([section 8](#8-updating-kankan)). |
| `kankan migrate` | Convert a stopped version-1 board. |
| `kankan up [<type>[:<max>][,...] ...] [<phase>=<type>[:<max>][,...] ...] [teamreview=[<type>,...]] [partners=[<type>,...]]` | Save the phase configuration (a shared list for all phases, phase overrides, teammates, partners) and start the dispatcher. |
| `kankan stop [--graceful] [--yes]` and `kankan start` | Stop or resume the project. |
| `kankan autostart enable\|disable` | Manage startup at boot. |
| `kankan instance recover <instance> [--kill]` | Recover a stuck instance. |
| `kankan status [--verbose]` and `kankan claims` | Inspect settings, instances and cards. |
| `kankan suite status` and `kankan suite cancel <ticket>` | Show the queue of full test runs, or stop one ([section 5.8](#58-full-test-runs-one-at-a-time)). |
| `kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` | Create a merge request. |
| `kankan card add <list> <title> <description> [--pos <top\|bottom\|number>]` | Add a card to an open list, by its ID or exact name. |
| `kankan card read <card>` | Print the description of an open card, by its ID, short link or link. |
| `kankan card edit <card> <description>` | Replace the whole description of an open card, except in the lists and held cards [section 5.1](#51-preparing-a-task) names. |
| `kankan cost <card> [--json]` | Show the [tokens used by a card](#tokens-used-by-a-card), by its ID, short link or link; it works offline and also for finished, archived or deleted cards, and `--json` gives the exact numbers for each phase, worker and model. |
| `kankan resolve <shortLink> [--done]` | Resolve a blocked merge. |
| `kankan doctor [--no-fix] [--offline]` and `kankan reconcile [--fix]` | Diagnose and repair a project. |
| `kankan adapter check <instance-or-file> [--harness <name>]` | Classify a terminal screen. |
| `kankan skill install [--force]` and `kankan skill show <skill>` | Install or read effective skills. |
| `kankan release [--skip-tests \| --find-test-command]` | Run the full test suite and move your branch to the tested commit ([section 6](#6-merging-agent-work)). |
| `kankan reset <card>` | Free a stuck card from its agent; the card stays where it is. |
| `kankan purge-remote [--remote <name>]` | Delete kankan's internal refs accidentally pushed to a remote. |
| `kankan destroy [--confirm <phrase> ...]` | Remove the project's kankan state and board cards. |

Agents run their own commands, which you never need: among them, `kankan partner list|start|continue|wait|stop` is how implementers, reviewers and integrators use partners (reviewers and integrators for tests only) and steer finished partner sessions, and `kankan suite submit|wait` asks for a full test run.

Most commands also accept `--json` to print their result as JSON for scripts.

- `kankan adapter models agy [--json]` lists Antigravity's Gemini models, and `kankan adapter models agy3p [--json]` its Claude and GPT models, with their kankan types, model IDs and display names.
- `kankan adapter models devin [--free] [--json]` — list Devin catalog models, optionally only free models or as JSON; in plain text, each line starts with the type name to pass to `kankan up` (blank for models that need a name), with the model IDs aligned in the next column.

## Appendix B. Configuration reference

Set values as `key=value` in `kankan.tune/config.properties` or `kankan.tune/config.local.properties`. The file column indicates the usual location. Both files accept the same keys, and the local one wins. Commented lines begin with `#`. Most invalid settings take their defaults and appear in `kankan doctor`. Invalid `project_name`, `worktree_root` and `session_prefix` must be corrected before the commands that use them can proceed.

<!-- BEGIN CONFIG REFERENCE -->
| Section | Key | Values | Default | Usual file | Effect |
|---|---|---|---|---|---|
| Workflow | `workflow.skip-functional-specification` | yes, no | `no` | `config.properties` | Tick `skip functional specification` on new cards. |
| Workflow | `workflow.skip-technical-specification` | yes, no | `no` | `config.properties` | Tick `skip technical specification` on new cards. |
| Workflow | `workflow.skip-implementation-plan` | yes, no | `no` | `config.properties` | Tick `skip implementation plan` on new cards. |
| Workflow | `workflow.skip-analysis-phase` | yes, no | `no` | `config.properties` | Tick `skip analysis phase` on new cards. |
| Workflow | `workflow.skip-review-phase` | yes, no | `no` | `config.properties` | Tick `skip review phase` on new cards. |
| Workflow | `workflow.skip-focused-tests` | yes, no | `no` | `config.properties` | Tick `skip focused tests` on new cards. |
| Workflow | `workflow.skip-full-test-suite-and-kankan-verify` | yes, no | `no` | `config.properties` | Tick `skip full test suite and kankan verify` on new cards. |
| Workflow | `workflow.skip-affected-files-check` | yes, no | `no` | `config.properties` | Tick `skip affected files check` on new cards. |
| Workflow | `workflow.skip-teamreview-in-analysis` | yes, no | `no` | `config.properties` | Tick `skip teamreview in analysis` on new cards. |
| Workflow | `workflow.skip-teamreview-in-implementation` | yes, no | `no` | `config.properties` | Tick `skip teamreview in implementation` on new cards. |
| Workflow | `workflow.skip-partner-in-implementation` | yes, no | `no` | `config.properties` | Tick `skip partner in implementation` on new cards. |
| Workflow | `workflow.skip-partner-in-review` | yes, no | `no` | `config.properties` | Tick `skip partner in review` on new cards. |
| Workflow | `workflow.skip-partner-in-integration` | yes, no | `no` | `config.properties` | Tick `skip partner in integration` on new cards. |
| Workflow | `workflow.automatically-approve-functional-specifications` | yes, no | `no` | `config.properties` | Tick `automatically approve functional specifications` on new cards. |
| Workflow | `workflow.automatically-approve-technical-specification` | yes, no | `no` | `config.properties` | Tick `automatically approve technical specification` on new cards. |
| Workflow | `workflow.automatically-approve-implementation-plan-in-analysis` | yes, no | `no` | `config.properties` | Tick `automatically approve implementation plan in analysis` on new cards. |
| Workflow | `workflow.automatically-approve-implementation-plan-in-implementation` | yes, no | `no` | `config.properties` | Tick `automatically approve implementation plan in implementation` on new cards. |
| Tests | `test_command` | shell command; empty: no tests | Empty | `config.properties` | Shell command that runs the project's tests, run by `bash -c` in the worktree; empty: no tests. |
| Tests | `test_timeout` | seconds, >= 1 | `1800` | `config.properties` | Seconds after which a test run is stopped. |
| Tests | `release_prepare_command` | shell command; empty: none | Empty | `config.properties` | Shell command that prepares the folder where `kankan release` runs the tests; empty: none. |
| Tests | `phase_check_command` | shell command; empty: none | Empty | `config.properties` | Shell command that runs at the end of every phase of a card, in the agent's worktree: the card does not go on while it fails; empty: none. |
| Tests | `suite_warden` | yes, no | `yes` | `config.properties` | Run full test suites one at a time, among all the projects that use the same turn folder. |
| Tests | `suite_turn_folder` | path starting with `/` or `~/`, without `..` | `~/.config/kankan/suitewarden` | `config.local.properties` | Folder through which projects take turns at full test runs: a full path or `~/...`. |
| Tests | `suite_longest_turn_minutes` | minutes, >= 1 | `120` | `config.properties` | Minutes after which a participant that keeps its turn is passed over. |
| Tests | `suite_short_wait_minutes` | minutes, >= 0 | `5` | `config.properties` | Minutes: while a waited test run is expected to end sooner, no other agent starts. |
| Documents | `doc_globs` | comma-separated Git pathspec globs | `*.md, *.txt, *.doc, *.docx, *.pdf, docs/**, aispecs/**, aiplans/**, aiknowledge/**` | `config.properties` | Git pathspec globs of the documentation files: a change that touches only them runs no tests. |
| Documents | `spec_dir` | path relative to the repository root, inside it (no absolute path or `..`) | `aispecs` | `config.properties` | Directory of the specifications, relative to the repository root. |
| Documents | `plan_dir` | path relative to the repository root, inside it (no absolute path or `..`) | `aiplans` | `config.properties` | Directory of the implementation plans, relative to the repository root. |
| Board | `list_prefix` | text before the name of each list kankan creates; empty: none | `kk:` | `config.properties` | Prefix of the names of the lists kankan creates, followed by one space; `kankan init` asks for it and renames kankan's lists that carry the old one. |
| Board | `add_card_members` | yes, no | `no` | `config.properties` | Add the board's admins and normal members to the cards in the workflow lists that never had members, so that Trello notifies them of every comment; without it, only the comments that need the user mention someone. |
| Integration | `push_main` | yes, no | `no` | `config.local.properties` | Push the integration branch to origin after each integration. |
| Integration | `main_moved_retries` | count, >= 1 | `5` | `config.properties` | How many times an integration is retried when the integration branch moved meanwhile. |
| Integration | `delete_card_branches` | yes, no | `no` | `config.properties` | Delete a card's branch once it is integrated and the card is in Done. |
| Overlap | `overlap_ignore` | comma-separated paths or globs | Empty | `config.properties` | Paths or globs left out of the check of overlapping cards in Implementation. |
| Overlap | `overlap_small_bytes` | bytes, >= 0 (0 turns this off) | `100` | `config.properties` | Files of at most this many bytes on the integration branch are left out of the check of overlapping cards; 0 turns this off. |
| Review | `skip_objections_when` | rules separated by `;`, each one or more conditions joined by `and`; empty: skip none | `likelihood < possible and effects < serious and fix effort > small; likelihood < certain and effects < serious and fix effort > medium` | `config.properties` | Rules on the likelihood, effects and fix effort of a review objection: the implementer skips the objections that meet one. |
| Agents | `project_name` | letters, digits, `_`, `-`; empty: the clone directory's name | Empty | `config.local.properties` | Name of the project in session and worktree names; empty: the name of the clone directory. |
| Agents | `worktree_root` | absolute path or `~/...`, outside &lt;git common dir>/kankan | `~/coding/.kankan` | `config.local.properties` | Directory of the agents' worktrees: an absolute path or `~/...`, outside &lt;git common dir>/kankan. |
| Agents | `session_prefix` | letters, digits or `_`, then `-` | `kk-` | `config.local.properties` | Prefix of kankan's tmux session names: letters, digits or `_`, then `-`. |
| Agents | `idle_ready_minutes` | minutes, >= 1 | `10` | `config.properties` | Minutes a stopped agent may stay without a signal, counted from kankan's reminder if it got one, before its card gets an Error label; with 1, the reminder also comes after one minute instead of two. |
| Agents | `idle_exit_minutes` | minutes, >= 1, or empty: never | Empty | `config.local.properties` | Minutes an idle agent instance lives before it is asked to exit; empty: never. |
| Agents | `screen_blocked_minutes` | minutes, >= 1 | `3` | `config.local.properties` | Minutes an unrecognized screen may last before the agent counts as blocked and its card is reported. |
| Agents | `ready_settle_seconds` | seconds, >= 0 | `10` | `config.local.properties` | Seconds a ready screen must last without interruption before kankan's first write to an agent without a status channel. |
| Agents | `start_failure_threshold` | integer, >= 1 | `3` | `config.local.properties` | Failed starts in a row after which an instance's card goes to another agent type and its type takes no card until it starts. |
| Agents | `harness_ready_seconds` | seconds, >= 1 | `30` | `config.local.properties` | Seconds a ready screen held without a signal after a harness prompt turns into a question for the user. |
| Agents | `write_quiet_seconds` | seconds, >= 0 | `20` | `config.local.properties` | Seconds of typing pause in an attached pane before kankan writes to it. |
| Agents | `tail_lines` | count, >= 5 | `30` | `config.local.properties` | Number of non-blank screen lines read to tell an agent's state. |
| Agents | `teamreview_timeout_minutes` | minutes, >= 1 | `15` | `config.properties` | Minutes a team review round may take before it is stopped. |
| Agents | `inspector_enabled` | yes, no | `no` | `config.properties` | Let an Inspector agent diagnose each new card Error and create a fix card for it, preferring another harness program and using the failed harness only as a last resort. |
| Agents | `partner_timeout_minutes` | minutes, >= 1 | `20` | `config.properties` | Minutes a partner's attempt may take before it is stopped and counts as failed. |
| Agents | `partner_max_parallel` | count, >= 1 | `4` | `config.properties` | Partner attempts an agent of implementation, review or integration may run at once in one task. |
| Usage | `usage_limits` | comma-separated `&lt;harness>: &lt;limit>`, limits from 1 to 100 | `claude: 80, codex: 80, devin: 80` | `config.local.properties` | Percentage of its usage allowance that kankan may use, for each harness. It applies only while the `reserve &lt;harness> usage` item is ticked on the `Global Commands` card: from this percentage on, the harness takes no new card and is not used for team reviews or partners. A harness not listed has 80. 100: no reserve, and no item on the card. |
| Usage | `usage_reserve_short_minutes` | minutes, >= 0 | `30` | `config.local.properties` | Minutes before the reset of the short usage window (5 hours, a day for Devin) at which its reserve ends; 0: at the reset. As long as the window or longer: that window never holds a reserve. |
| Usage | `usage_reserve_week_minutes` | minutes, >= 0 | `60` | `config.local.properties` | Minutes before the weekly reset of the usage at which its reserve ends; 0: at the reset. As long as the week or longer: the week never holds a reserve. |
| Login | `login_poll_minutes` | minutes, >= 1 | `2` | `config.local.properties` | Minutes between the checks of the harnesses' logins. |
| Login | `login_attempt_minutes` | minutes, >= 1 | `15` | `config.local.properties` | Minutes a sign-in attempt started from the Login card waits for the user. |
| Login | `login_probe_seconds` | seconds, >= 1 | `20` | `config.local.properties` | Seconds a probe of a harness that was logged out may take to show it works again. |
| Board polling | `poll_seconds` | seconds, >= 5 | `60` | `config.local.properties` | Seconds between polls of the board for new cards. |
| Board polling | `wait_poll_seconds` | seconds, >= 5 | `20` | `config.local.properties` | Seconds between polls of the cards that agents hold and of the replies to waiting agents. |
| Board polling | `settings_poll_seconds` | seconds, >= 5 | `20` | `config.local.properties` | Seconds between polls of the setting cards. |
| Board polling | `fast_poll_seconds` | seconds, >= 1 | `3` | `config.local.properties` | Seconds between checks of a card of kankan's active lists, setting and control cards included, while its fast-poll window is open. |
| Board polling | `fast_window_seconds` | seconds, >= 0; 0 turns the fast-poll window off | `60` | `config.local.properties` | Seconds after the last activity kankan noticed on a card, or the last time the Power-Up reported it open, at which its fast-poll window closes; 0 turns the window off. |
| Board polling | `turbo_mode` | yes, no | `yes` | `config.local.properties` | Allow turbo mode on this board, reducing the four board polling intervals to one third (rounded down, minimum 1 second) while active; `no` turns turbo mode off even on an existing board. |
| Board polling | `turbo_idle_minutes` | minutes, >= 0; 0 turns inactivity pausing off | `30` | `config.local.properties` | Minutes of user inactivity on the board after which turbo mode pauses; 0 turns inactivity pausing off. |
| Board polling | `trello_timeout` | seconds, decimal, > 0 | `5.0` | `config.local.properties` | Seconds before a request to Trello times out (decimal). |
| Board polling | `fast_poll_power_up_id` | Trello Power-Up ID, `off` to disable, or empty to discover the enabled kankan Power-Up | Empty | `config.local.properties` | ID of the kankan Trello Power-Up whose report of open cards opens fast-poll windows; `off` ignores it; empty: kankan looks for it among the board's enabled Power-Ups. |
| Alerts | `alert_min_interval_minutes` | minutes, >= 0; 0 posts every occurrence | `5` | `config.local.properties` | Minutes between two alerts of the same kind; 0 posts every occurrence. |
| Attachments | `attachment_max_bytes` | bytes, >= 0 | `26214400` | `config.properties` | Largest attachment kankan downloads for an agent, in bytes; a larger file is not downloaded. |
<!-- END CONFIG REFERENCE -->

**Skip rules (`skip_objections_when`).** Rules are separated by `;`, and an objection is skipped when it meets any of them. A rule is one or more conditions joined by `and`, all of which must hold. A condition is an item of the objection's summary (`likelihood`, `effects` or `fix effort`), a comparison and a rating of that item. The comparisons are `<` (less than), `<=` (at most), `=` (exactly), `>=` (at least) and `>` (more than). The ratings, from lowest to highest, are:

- `likelihood`: `very unlikely`, `unlikely`, `possible`, `likely`, `certain`
- `effects`: `minor`, `moderate`, `serious`, `critical`
- `fix effort`: `trivial`, `small`, `medium`, `large`

An item a rule does not mention can have any rating, and an item may appear twice in a rule to give a range. Upper and lower case are the same, the spaces around `;` and the comparisons are optional, and several spaces inside `fix effort` or `very unlikely` count as one. For example, `skip_objections_when=effects = minor and fix effort >= medium` skips minor problems with at least a medium fix, however likely, and `skip_objections_when=likelihood <= unlikely and effects < serious; likelihood >= possible and effects = minor and fix effort > small` adds a second case. An empty value (`skip_objections_when=`) skips nothing. A value that does not follow this syntax, has an empty rule (also from a leading or trailing `;`) or has conditions that no rating meets is invalid as a whole: `kankan status` and `kankan doctor` report it and the default rules apply.

The former keys `workflow.skip-strong-weak-collaboration-in-implementation` and `workflow.skip-all-tests` are still read when their respective new keys, `workflow.skip-partner-in-implementation` and `workflow.skip-focused-tests`, are unset in the same file. `kankan doctor` and `kankan status` ask you to rename them. An older card's `skip all tests` item also counts as `skip focused tests` until the new item is present. A project or card that used `skip all tests` alone to skip every test must now also set or tick `skip full test suite and kankan verify`.
