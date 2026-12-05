# Phase workflow (not implemented) — functional specification: board, phases and cards

**Set.** The phase workflow is specified by four functional files, which together describe the whole of kankan once it is implemented and replace every earlier functional specification:
- this file: the board, the workflow phases and the life of a card;
- [`workflowagents_spec_functional.md`](workflowagents_spec_functional.md): agent types, agent instances, capacity, the phase setting cards, and the commands that run the agents;
- [`workflowskills_spec_functional.md`](workflowskills_spec_functional.md): the skills given to the agents, the task interface, the agent commands, team review and the `kankan.tune` folder;
- [`workflowops_spec_functional.md`](workflowops_spec_functional.md): setup, board version and `kankan migrate`, `doctor`, `reconcile`, `destroy`, the board reader, errors, the command reference.

**Self-contained.** These files do not rely on the earlier specification files: they repeat what stays true and state what changes. When the set is implemented, the earlier functional files are deleted. A technical specification will follow; this set says what users and agents observe, never how kankan implements it.

**Language.** Everything is in English: the specification, the plans, the code, code comments and the user manual.

## 1. Purpose

kankan lets several AI coding agents (Claude Code, Codex CLI, and any harness added later) work in parallel on the same project, taking work from a Trello board. The board is organised by **workflow phases**: a card is analysed (a question is told apart from a work task; a work task gets a functional specification, then, once the user accepts it, a technical specification and an implementation plan), implemented, reviewed, tested and integrated into the integration branch, each phase by agents chosen for it. The user creates cards, answers the agents through comments and checkboxes, and merges the default integration branch into their own branches when they choose. A long piece of work (a new section of an application, a long bugfix) can be developed on an integration branch of its own, chosen per card with a label, while the other cards keep integrating into the default integration branch ([§9.8](#98-integration-branches-per-card)).

kankan guarantees that two agents never work on the same card at the same time and that only tested code enters the integration branch. When assigning implementation work, kankan checks the affected files listed in the plans of cards targeting the same integration branch. A card waits for an earlier claim that overlaps its plan. If an implementer discovers an overlap after both cards have started, it updates its plan and both cards may finish their current phase. The earlier claim has priority at the next implementation assignment ([§8](#8-implementation-order-and-overlapping-cards)).

kankan is meant to be an open source project: it holds no hard-wired reference to a specific user's boards, paths or credentials.

## 2. Scope and assumptions

- All agents of a project run **on the same Linux server**, in the same process namespace.
- A **project** is a Git clone (for example `~/coding/<project>`) bound to **one** Trello board. All agents of a project work in worktrees of the same clone and share its Git ref store. Several projects can coexist on the same server, each with its own state.
- The agents integrate into a dedicated **default integration branch**, `kankan-agents` by default, or, for a card labelled `integration:<branch>`, into `<branch>` ([§9.8](#98-integration-branches-per-card)); only kankan moves these branches and nobody checks them out. Every other branch belongs to the user, except the card branches `YYkankan-<shortLink>` ([§10](#10-branches-and-worktrees)). The user's own main branch is the **user branch** (default `main`); kankan never changes it.
- Agents run in **interactive** mode inside **tmux** sessions, so the user can attach and watch them, and the external tool `airesumer.sh` can resume them after a usage limit. tmux sessions survive SSH disconnection; automatic start at boot needs lingering enabled (`loginctl enable-linger`) and `KillUserProcesses=no` (Ubuntu's default).
- Trello is reached through its REST API with an API key and token of a Trello account dedicated to kankan. Trello offers no conditional updates.
- Participants cooperate: they change cards through the board as described in [§13](#13-what-the-user-does), and kankan's state only through kankan's commands.
- Minimum versions: Python 3.10, Git 2.38, tmux 3.2.

## 3. Glossary

| Term | Meaning |
|---|---|
| **Harness** | An agent program kankan can drive: `claude` (Claude Code), `codex` (Codex CLI), or any harness added later through its adapter ([agents §2](workflowagents_spec_functional.md#2-harnesses-and-adapters)). |
| **Model family** | A group of model versions offered by a harness, such as Claude Opus or GPT Sol. |
| **Agent type** | Harness + versioned model + effort, written `<harness>-<family><version>-<effort>`, for example `claude-opus55-medium` or `codex-gpt61sol-high` ([agents §3](workflowagents_spec_functional.md#3-agent-types)). |
| **Agent instance** | One agent of some type running in a tmux session for one phase, named `<phase>-<harness>-<n>` (e.g. `impl-claude-2`). Its state is `working`, `waitinguser`, `idle` or `stalled` ([agents §5](workflowagents_spec_functional.md#5-agent-instances)). |
| **Phase** | A step of the workflow, and the board list holding the cards in that step: analysis, implementation, review, integration ([§5](#5-phases)). The phase keys are `analysis`, `impl`, `review`, `integration`. |
| **Task card** | A card that asks for work producing a change to the repository. |
| **Question card** | A card that asks a question, labelled `question`; it is answered through comments and produces no commit unless it turns into a task ([§7](#7-question-cards)). |
| **Holding** | An instance holds a card from the time it takes it until it releases it, including while it waits for the user or stalls. A card has at most one holder. |
| **Started card** | A task card taken for implementation at least once and not yet in `Done` or `Blocked` nor out of the workflow ([§8](#8-implementation-order-and-overlapping-cards)). |
| **Affected files** | The list of repository paths a task card's change will touch, written at the end of its implementation plan ([§6.4](#64-affected-files)). |
| **Dispatcher** | The kankan process of a project that watches the board and starts, reuses and stops instances ([agents §7.1](workflowagents_spec_functional.md#71-kankan-up)). |
| **Task** | One unit of work given to an instance on one card, with an ID. |
| **Skill** | The instructions kankan gives to the agents: `kankan-workflow` for every phase plus one skill per phase ([skills §2](workflowskills_spec_functional.md#2-skills)). |
| **Board setting** | A setting changed from a card of the `kankan` list instead of the clone's configuration ([agents §4](workflowagents_spec_functional.md#4-phase-setting-cards)). |
| **Default integration branch** | The branch the agents integrate into when a card names no other, `kankan-agents` by default ([§9.7](#97-integration-branch-and-user-branches)). |
| **`integration:` branch** | A branch named by an `integration:<branch>` label, created and moved only by kankan, whose cards integrate into it instead of the default integration branch; its own target is always the default integration branch ([§9.8](#98-integration-branches-per-card)). |
| **A card's integration branch** | The `integration:` branch of the card's label, otherwise the default integration branch. Unless a section says "default integration branch", "the integration branch" means the card's integration branch. |
| **Control card** | The card `Integration <branch>` in the `kankan` list that shows an `integration:` branch's divergence and offers its merges ([§9.8.5](#985-the-control-card)). |
| **Board version** | The version of the board layout, recorded in the board description; it changes only when kankan's board layout changes drastically ([ops §3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)). |

## 4. The board

### 4.1 Lists

| List | Holds |
|---|---|
| `Analysis` | New cards, created there by the user (tasks and questions), and task cards being analysed or waiting for the user to accept their functional specification. |
| `Implementation` | Task cards ready to implement or being implemented, question cards being answered, cards sent back by review or by failed tests. |
| `Review` | Task cards waiting for a review or being reviewed. |
| `Integration` | Task cards waiting to be tested and merged, or being merged. |
| `Done` | Integrated cards (at the top, newest first), finished questions, cards the user closed, control cards whose branch's work is entirely in the default integration branch ([§9.8.5](#985-the-control-card)). |
| `Blocked` | Cards that need the user: an unresolvable merge conflict, tests that kept failing, and every other obstacle an agent reports with `block`. |
| `kankan` | Not a workflow list: the `Alerts` card, the `Instructions` help card, the `Login` card while needed, the control cards of the `integration:` branches, and the setting cards ([§4.4](#44-the-kankan-list)). Its cards are never tasks. |

There are no per-agent lists: a card moves only between phase lists, and agents work on cards where they are. kankan finds or creates the lists at setup ([ops §2](workflowops_spec_functional.md#2-setup)). It recognizes lists and labels **only by ID**, except the `integration:` labels, recognized by their name ([§4.2](#42-labels)): the user may rename and reorder the workflow lists and create lists and labels of their own, which kankan ignores. An archived or deleted workflow list stops the agents with `config_error`, except the `kankan` list ([§4.4](#44-the-kankan-list)); `kankan doctor` unarchives or recreates them.

### 4.2 Labels

| Label | Set by | Meaning |
|---|---|---|
| `HOLD` | user | Do not take the card; if an agent holds it, suspend the work ([§12](#12-hold)). |
| `question` | user or kankan | The card is a question ([§7](#7-question-cards)). kankan sets it when the analyst classifies a card as a question and removes it when the card becomes a task. |
| `Answer needed` | kankan | An agent asked the user something on this card with `ask` and waits for the answer ([§14.3](#143-answers-through-comments)). |
| `Error` | kankan | Intervention needed: a failed protocol step, a failed agent command, an agent stopped without a signal, an invalid setting card, invalid agent headings, a version mismatch, and the other causes listed with them. |
| `Resume YYYY-MM-DD hh:mm` | kankan | The instance holding the card is stopped by a usage limit until that time ([agents §5.4](workflowagents_spec_functional.md#54-stalled-instances)). Created and deleted by kankan. |
| `integration:<branch>`, e.g. `integration:26-cmsfix` | user, or kankan for the merge requests it creates | The card integrates into `<branch>` instead of the default integration branch ([§9.8](#98-integration-branches-per-card)). |
| Agent type labels, e.g. `claude-opus55-medium` | kankan | The agent type that implemented the card; later fixes go to the same type ([§6.5](#65-implementation-and-the-implementer-label)). One colour per harness. |

kankan adds and removes labels **one at a time** and never rewrites a card's label list, so it never removes a `HOLD` the user just set. kankan records the cause of every label it sets on a card: an answer of the user removes only the label kankan's question or failure set on that card. kankan removes its own `Answer needed`, `Error` and `Resume` labels when their cause ends and when the card reaches `Done`; the agent type label stays. `Resume` labels unused by any card, or whose time passed more than an hour ago, are deleted from the board.

**`integration:` labels.** A label is an `integration:` label when its name starts with `integration:` (the prefix compared without case, spaces around the name ignored); the rest of the name is the branch name, compared exactly. kankan reads these labels by name, so renaming one changes the branch of every card that carries it, and the cards whose card branch already exists then get `Error` as for a changed label ([§9.8.1](#981-the-label)). kankan creates an `integration:` label when a merge request needs one and none exists, all in one colour, and never deletes one.

The label names `question` and `Answer needed` differ because Trello label names are compared without case by users: the old `Question` label of `ask` is renamed by `kankan migrate` ([ops §3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)).

### 4.3 Card checklist

kankan gives a card a checklist named **`kankan`** with these items:

| Item | On | Meaning when ticked |
|---|---|---|
| `Functional spec accepted` | task cards, from the moment the analyst attaches the functional specification | the user accepts the functional specification: the analyst goes on with the technical specification and the plan ([§6.2](#62-acceptance)) |
| `Skip review` | task cards, with the item above, and merge-request cards, from creation | the card skips the review phase ([§6.6](#66-review)); the implementer can tick it for a plain merge ([§9.6](#96-merge-requests)) |
| `Question done` | question cards, from the moment they enter `Implementation` | the question is answered: the card goes to the top of `Done` ([§7](#7-question-cards)) |
| `Update from <default integration branch>` | control cards | creates the merge-request card that brings the default integration branch into the control card's branch, then kankan unticks the item ([§9.8.5](#985-the-control-card)) |
| `Merge into <default integration branch>` | control cards | creates the merge-request card that brings the control card's branch into the default integration branch, then kankan unticks the item |

kankan adds an item only when the card does not already have it, unticked; the user may add the items before kankan does. A tick is acted on within one poll of the board ([ops §6](workflowops_spec_functional.md#6-board-reader)). The user's other checklists and items are ignored.

### 4.4 The `kankan` list

The `kankan` list holds, at the top, the cards kankan maintains and that are not settings: **`Alerts`** ([agents §10](workflowagents_spec_functional.md#10-alerts)), **`Instructions`** ([§11.5](#115-the-instructions-card)), and **`Login`** while an agent login is needed ([agents §8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)); then the **setting cards** ([agents §4](workflowagents_spec_functional.md#4-phase-setting-cards)) and the **control cards** `Integration <branch>` ([§9.8.5](#985-the-control-card)), which kankan creates at the bottom of the list. kankan creates a missing card of the first three at the top of the list and never moves them afterwards: the user may reorder the list at will. The names `Alerts`, `Instructions` and `Login`, and `Integration <branch>` for a branch kankan created ([§9.8.2](#982-creation-and-ownership)), are reserved: they are never unknown settings. Two open cards with the same reserved name or setting title get `Error` on both. A card moved out of the `kankan` list into a phase list is an ordinary card there, except a control card. A control card never becomes a task, and `doctor` returns it to `kankan` or `Done` according to its branch. `doctor` recreates a missing kankan card.

When the `kankan` list is archived or deleted, the agents keep working with the last valid settings; `kankan status` warns and `kankan doctor` restores the list and its cards.

### 4.5 Board description

The board description holds a delimited block `--- kankan-registry ---` with the `registry-id` binding the board to one clone ([ops §2.3](workflowops_spec_functional.md#23-board-binding)), the host name, the clone path and the line `board-version: 2` ([ops §3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)). The rest of the description is the user's.

### 4.6 Card title prefix

In every phase, kankan prefixes the card's title with the state of the instance that holds it ([agents §5.2](workflowagents_spec_functional.md#52-states)). Each icon is followed by a space.

| Instance state | Title icon |
|---|---|
| `working` | 👷 |
| `stalled` | 😴 |
| `waitinguser` | 🟢 while the prompt cache is warm, ⚪ once it is presumed expired ([§14.4](#144-cards-waiting-for-the-user)) |
| `idle` | None. An idle instance holds no card. |

A queued card has no prefix. The prefix displays kankan's record of the holder, which is the source of truth for ownership. kankan removes the prefix when the instance releases the card. The dispatcher, recovery and [`kankan reconcile --fix`](workflowops_spec_functional.md#51-kankan-reconcile---fix) also remove a stale prefix from a card with no live holder.

kankan changes only the prefix it wrote. The prefix is not enforced: if the user edits the title to remove it, kankan neither complains nor restores it at once. The title stays as the user left it until kankan next has a prefix to write (the holder's state changes, or its prompt cache turns cold), when kankan adds the current prefix again; when the prefix is to be removed and is already gone, kankan leaves the title as it is. Wherever kankan uses the title (tasks, commit messages, comments, status), it omits its prefix. A title edit made at the same moment as a prefix change can overwrite it or be overwritten. This is accepted for the prefix only.

## 5. Phases

| Phase | List | Agents | What happens | Next |
|---|---|---|---|---|
| analysis | `Analysis` | analysts ([§6.1](#61-classification)) | the card is classified; a task card gets its functional specification, then after acceptance its technical specification and plan; a question card is labelled | task → `Implementation` (bottom); question → `Implementation` |
| implementation | `Implementation` | implementers | a task card is implemented from its plan, or fixed from a review report or a test failure; a question card is answered | task → `Review` (or `Integration` with `Skip review`); question → `Done` when the user ticks `Question done` |
| review | `Review` | reviewers | the implementation is reviewed; problems give a review report | no problems → `Integration`; problems → `Implementation`, or `Integration` after the third report |
| integration | `Integration` | integrators | the card branch is synchronized, tested and merged into the integration branch | merged → top of `Done`; test failure → `Implementation`, or `Blocked` after the third; unresolvable conflict → `Blocked` |
| — | `Done` | none | finished cards | — |
| — | `Blocked` | none | cards that need the user ([§9.5](#95-blocked-cards)) | wherever the user moves them |

Each phase is served by the agent types the user assigns to it, each with a maximum number of instances ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). Every phase works the same way: a card waiting in a phase list is given to an instance of that phase, which works on it where it is, and kankan moves it to the next list when the instance's work is finished. An instance that needs the user (a question, an acceptance, an answer) keeps the card and waits in state `waitinguser`, while other instances take the other cards.

**Order.** Within a phase list, cards are taken from the top, except that a card waits while it is on `HOLD`, has no description ([§9.2](#92-cards-without-a-description)), has invalid agent headings ([§11.4](#114-errors)), has an unsatisfied dependency after completing Analysis or before dispatch in Implementation ([§9.3](#93-dependencies)), has an invalid `integration:` label ([§9.8.1](#981-the-label)) or, in `Implementation`, overlaps a started card ([§8](#8-implementation-order-and-overlapping-cards)). Cards returning to `Implementation` (fixes after a review or a test failure) are put at its top.

**Comments as context.** Every agent that takes a card receives the card's whole comment thread. Comments written on a card that no instance holds are context for the next agent; only comments on a card held by a `waitinguser` instance are delivered to that instance as prompts ([§14.3](#143-answers-through-comments)).

## 6. Task cards

### 6.1 Classification

A card created in `Analysis` (or moved there by the user) is taken by an analyst, unless it is labelled `question`: kankan moves a `question` card from `Analysis` to `Implementation` at once, without an analyst, adding the unticked `Question done` item ([§7](#7-question-cards)).

The analyst reads the card (description, attachments, comments) and decides whether it is a **question** or a **work task**. When it cannot tell, it asks the user ([§14](#14-communication-through-trello)). A user who adds the `question` label while the analyst holds the card ends the analysis: the card goes to `Implementation` as a question, with its thread.

- **Question:** the analyst says so with `kankan question` ([skills §5](workflowskills_spec_functional.md#5-agent-commands)); kankan adds the `question` label, adds the unticked `Question done` item and moves the card to the bottom of `Implementation`. No file is written.
- **Work task:** the analyst writes the functional specification ([§6.3](#63-specification-files)), refined with the user through comments when needed (the `kankan-analysis` skill tells it to use a grilling skill when the harness has one), has it reviewed by teammates ([skills §4](workflowskills_spec_functional.md#4-team-review)), commits it on the card branch and hands it to kankan with `kankan done --spec <path>`. kankan attaches the file to the card, adds the unticked items `Functional spec accepted` and `Skip review`, and comments that the specification waits for acceptance. The instance keeps the card and becomes `waitinguser`.

### 6.2 Acceptance

While the analyst waits for the acceptance:
- a **comment** by a board member is delivered to the analyst as a prompt, like any answer ([§14.3](#143-answers-through-comments)): the user can ask for changes; the analyst revises the specification, commits it and runs `kankan done --spec` again, which replaces the attachment of the same name;
- **ticking `Functional spec accepted`** makes kankan prompt the analyst to go on. The analyst writes the technical specification and the implementation plan ([§6.3](#63-specification-files)), has them reviewed by teammates, commits them and runs `kankan done --technical <path> --plan <path>`. kankan attaches both files, comments a summary (the affected files it read, [§6.4](#64-affected-files)), and moves the card to the **bottom** of `Implementation`, leaving the user time to reorder it; a card whose dependencies are not satisfied stays in `Analysis` until they are ([§9.3](#93-dependencies)). The analyst instance becomes `idle`.

`Skip review` is not awaited: the user may tick it at any time before the card reaches the review phase. Unticking `Functional spec accepted` after the technical work has started changes nothing. A tick made before the first functional specification is attached counts once it is attached. Returning the card to `Analysis` preserves acceptance of the current revision. Publishing a revised functional specification clears `Functional spec accepted` and the analyst waits for a fresh tick on that revision. Repeating delivery of the same revision preserves its acceptance.

### 6.3 Specification files

A task card's analysis produces three files, committed on the card branch ([§10](#10-branches-and-worktrees)) and attached to the card:

| File | Default path | Content |
|---|---|---|
| Functional specification | `aispecs/<topic>_spec_functional.md` | what users and agents observe: behaviour, interface, messages, errors, acceptance tests, out of scope |
| Technical specification | `aispecs/<topic>_spec_technical.md` | how the project implements it: modules, data, protocols, test strategy |
| Implementation plan | `aiplans/<topic>_plan.md` | the steps to implement the technical specification, with the tests and files of each step; ends with the affected files ([§6.4](#64-affected-files)) |

`<topic>` is one to three lowercase words joined by `-`, chosen by the analyst from the card so that the user recognises the files (for example `login-pause`). A file name does not contain the card's short link: when a later card revises the same feature, the analyst reuses the existing files and overwrites them, and kankan replaces the attachments of the same name on the new card. A new topic whose name is already used by an unrelated feature gets a different name. The folders are configurable per repository (`spec_dir`, `plan_dir` in the project configuration, defaults `aispecs` and `aiplans`).

The `kankan-analysis` skill says what belongs in each file ([skills §3.2](workflowskills_spec_functional.md#32-kankan-analysis)).

### 6.4 Affected files

The implementation plan ends with a section headed exactly `## Affected files`, followed by one Markdown bullet per repository-relative path or glob, optionally in backticks:

```
## Affected files
- kankan/launcher.py
- `tests/test_*.py`
```

kankan reads this list from the plan committed on the card branch whenever it decides the implementation order ([§8](#8-implementation-order-and-overlapping-cards)). A missing or empty section means no files: the card overlaps no other card. A glob matches as in Git pathspecs (`*` does not cross `/`, `**` does). The list lives in the plan, not in the technical specification, because it is a fact of the work rather than of the design: the plan already names the files of each step, and the implementer revises the plan (and so the list) before implementing and whenever the implementation touches files the plan did not foresee.

### 6.5 Implementation and the implementer label

An implementer takes the card where it is in `Implementation`, on the card branch. When implementation starts for the first time, the implementer merges the current tip of the card’s target integration branch into the card branch. It then revises and commits the plan, including the affected files, and implements and tests against the merged state. A migrated or manually advanced card can lack a plan. The implementer uses the description, handoff summary when present, thread and available files. When the card carries a review report ([§6.6](#66-review)) or a test failure ([§6.7](#67-integration)), the implementer fixes what the newest one says. It has its work reviewed by teammates ([skills §4](workflowskills_spec_functional.md#4-team-review)), commits, runs the tests (not for documentation-only changes, [skills §3.1](workflowskills_spec_functional.md#31-kankan-workflow)) and runs `kankan done`: the card goes to the bottom of `Review`, or of `Integration` when `Skip review` is ticked.

**Final implementation comment.** Before running `kankan done`, the implementer posts a final comment on the card with `kankan note`. The comment lists the files it created or modified for the implementation, with one Markdown bullet per repository-relative path ([skills §3.3](workflowskills_spec_functional.md#33-kankan-implementation)).

**Review outcomes.** The implementer reports the outcome of every review it judges in a comment ([skills §4.1](workflowskills_spec_functional.md#41-review-outcomes)): each teammate's review and each review report that sent the card back to `Implementation`. The comment names the reviewer's agent type and gives the number of objections the review made and how many of them the implementer judged not valid, so that the user can compare the reviewers over time.

**The implementer label.** When kankan gives a task card to an implementer for the first time, it adds the instance's agent type as a label (`claude-opus55-medium`), coloured by harness. A card coming back to `Implementation` with such a label is given only to an instance of that type, and waits for one under the usual rules ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). When that type no longer serves the implementation phase (the user changed the `Implementation Agents` card or the phase's configuration), kankan removes the label when the card comes back, and the card is served by any implementer, as a new card, getting the new implementer's label. The label is never changed in any other case, even when it no longer names a running type. A user who removes the label frees the card for any type.

### 6.6 Review

A card arriving in `Review` with `Skip review` ticked is moved by kankan to the bottom of `Integration` without starting a review. If any configured review type differs from the implementer’s full type (harness, versioned model and effort), only different types qualify and the card waits if they are all busy. Among available qualified types, kankan prefers one whose harness and model both differ. A different effort alone qualifies. The implementer’s exact type qualifies when it is the only configured review type ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)).

The reviewer reads the card's specification files, the plan, the comment thread and the differences between the card branch and the integration branch, and judges the implementation against the card's specification. **It changes nothing on the branch.**
- **No problems:** `kankan done`; the card goes to the bottom of `Integration`.
- **Problems:** the reviewer writes a report and runs `kankan changes --file <report>`. kankan attaches it to the card as `review_<n>.md`, where `<n>` is one more than the highest review number attached (starting at 1), beginning with a header line that names the reviewer's agent type and model version (`# Review 2 by codex-gpt62sol-high (GPT 6.2 Sol)`) above the reviewer's text, and moves the card to the top of `Implementation`, where the implementer of the label fixes what it says and comments the outcome of the review ([§6.5](#65-implementation-and-the-implementer-label)).
- **Third report.** When the report is the third of the current cycle (`review_3.md` in the card’s first cycle), kankan attaches it, comments "kankan: the review cycle reached its maximum of 3 reports; the card goes to integration without further fixes", and moves the card to the bottom of `Integration`. The user can read the report and act on it with a new card; no implementer judges it, so it has no outcome comment.

The reviewer does not use team review. Each cycle allows three reports. A new cycle starts when a fix for an integration test failure is submitted or the user moves the card out of `Blocked` ([§9.5](#95-blocked-cards)). Earlier reports stay attached and numbering continues across cycles.

**Blocks answered by the user.** A comment by a board member written after kankan's comment announcing a block (`kankan: <instance> blocked this card: …`) answers that block. Every later agent of the card follows it: the issue it settles is never a reason to block, fail or ask again, also when the agent would word the issue differently; an agent that still disagrees says so once with `kankan note` and goes on. When several comments answer a block, or several blocks were answered, the newest answer prevails on the issue it settles. Everything the answer does not settle is reviewed as usual.

### 6.7 Integration

An integrator takes the card in `Integration`. It:
1. **synchronizes** the card branch with the current integration branch (`kankan sync`); conflicts are resolved on the card branch and committed. The integrator may resolve merge conflicts itself; one it cannot resolve safely makes it run `kankan block` ([§9.4](#94-unresolvable-conflicts)), which moves the card to `Blocked`;
2. runs the tests and has kankan run the project's test command on the branch tip (`kankan verify --tested <hash>`), unless the change is documentation only ([§9.1](#91-steps-and-guarantees));
3. merges with `kankan integrate --tested <hash>`, repeating from step 1 when the integration branch moved meanwhile;
4. closes with `kankan done`: the card goes to the **top** of `Done`.

The integrator never edits code to make failing tests pass. **A test failure** (a failed `kankan verify`, or a failure the integrator reports with `kankan tests-failed --file <summary>`) sends the card to the top of `Implementation` with the comment `kankan: tests failed (<n>/3)` and the failure summary; the fix then goes again through review (unless `Skip review` is ticked) and integration. The third failure sends the card to `Blocked` instead, with the same comment. The fix starts a fresh review cycle. The test-failure count carries forward until the user moves the card out of `Blocked`.

A card that reaches `Integration` with no commit beyond the integration branch (for example moved there by the user) is blocked by the integrator with that reason.

## 7. Question cards

A question card is a card labelled `question`. The user creates it in `Analysis`, labelled or not: an unlabelled one is classified by an analyst ([§6.1](#61-classification)); a labelled one goes to `Implementation` at once. Before kankan routes either kind to `Implementation`, it adds the unticked `Question done` item.

**Conversation.** An implementer takes the question card where it is and answers through comments: its answer is posted with `kankan answer` ([skills §5](workflowskills_spec_functional.md#5-agent-commands)) and the instance becomes `waitinguser`, keeping the card. The user continues the dialogue with comments and attachments; each is delivered to the same instance as the next turn ([§14.3](#143-answers-through-comments)). The card stays in `Implementation` until the user ticks `Question done` (kankan moves it to the top of `Done` and releases the instance, also when it is queued and nobody holds it), moves it away, archives it or deletes it. A question never produces a commit unless it becomes a task.

The question agent works at a detached HEAD at the tip of the card's integration branch (for a card labelled `integration:<branch>`, of `<branch>`, created if needed as in [§9.8.2](#982-creation-and-ownership)), reset for every new card: it may read code, run read-only commands and tests, look at attachments and fetch links. **Not committing is a rule for the agent**: kankan checks it after every turn and sets `Error` when it is broken; whatever the agent left in the checkout is discarded when its next card starts.

**Long answers.** An answer longer than a Trello comment (16 384 characters) is split at paragraph boundaries into numbered comments (`1/3`, `2/3`, …). An answer interrupted by a crash is completed, never duplicated. kankan reads the card again before posting each part and posts nothing once the card left `Implementation` or got `HOLD`.

**Becoming a task.**
- When the user **removes the `question` label**, or **asks for a change to the code**, the agent hands the card over with `kankan handoff --file <summary>`: a self-contained summary of what to implement, distilled from the dialogue. kankan posts the summary, removes the `question` label and the `Question done` item (an `integration:` label stays, so the task integrates into the same branch), and moves the card to the bottom of `Analysis`, where an analyst treats it as a work task whose specification is the summary (the summary prevails over the description, which was the question). When the request is ambiguous ("could you fix that?" after several options), the agent asks for confirmation in an answer instead of handing off. A user who removes the label while no agent holds the card makes kankan move it to `Analysis` with a comment, the analyst reading the thread.
- When the user asks for a **file that is not code** (for example a report), the question becomes a task in `Implementation`. The same agent keeps the conversation and switches to the card branch before writing the file. kankan removes the `question` label and the `Question done` item and adds the implementer's type label. The agent commits the file and sends the card through the usual review and integration flow. The request in the conversation tells the reviewer what the file should contain.

**Restarts.** An instance that restarts during a conversation keeps its card and takes it up again from the comment thread, which `kankan task` returns whole. When the latest answer covered everything the user wrote, the agent is not prompted until something new arrives.

## 8. Implementation order and overlapping cards

There is no orchestration agent: kankan decides the implementation order itself, deterministically, without moving cards or storing anything on the board.

**Started cards.** A task card is *started* from the moment it is first given to an implementer until it reaches `Done` or `Blocked`, is archived or deleted, or leaves the phase lists. Each started card keeps its **claim order**: the time it was first given to an implementer.

**Overlap.** Two task cards overlap when a path or glob of one card's affected files ([§6.4](#64-affected-files)) matches a path or glob of the other's. Question cards and cards without affected files overlap nothing; merge-request cards ([§9.6](#96-merge-requests)) overlap nothing. **Only cards with the same integration branch can overlap** ([§9.8](#98-integration-branches-per-card)): a card can't be held back until a card done on another branch has its work merged into the default integration branch, which could never happen, since that merge is the user's decision.

**Dispatch rule.** When an implementer looks for a card, kankan goes down `Implementation` from the top and gives it the first eligible card ([§5](#5-phases)) that overlaps no started card with an earlier claim order. A card that is not started yet counts as claimed now, so it waits for every started card it overlaps. A card returning for fixes keeps its original claim order and can therefore resume ahead of any later card it overlaps. When an updated affected-files list makes two started cards overlap, the earlier claim takes precedence for their next dispatch; a card already being worked on in some phase finishes that phase. A card that reaches `Done` or `Blocked`, or leaves the workflow, frees its files at once. `kankan status` shows a waiting card with `overlaps <shortLink>`.

The rule only orders work to make merge conflicts rare: conflicts that happen anyway are resolved at integration.

## 9. Integration and branches

### 9.1 Steps and guarantees

1. **`kankan sync`** merges the current integration branch into the card branch. Conflicts are resolved on the card branch and committed; they stay saved for later attempts.
2. **Tests** on the tip of the branch, whose hash the integrator notes.
3. **`kankan verify --tested <hash>`** (required when the project has a `test_command` and the change is not documentation only): runs the test command in the worktree at that hash, with a configurable timeout, and records the outcome. It is separate from `integrate` because it may last longer than the agents' shell-command timeout. A failure is a test failure ([§6.7](#67-integration)).
4. **`kankan integrate --tested <hash>`**, under the project lock: rechecks `HOLD` (→ `on_hold`) and the `integration:` label against the recorded target ([§9.8.1](#981-the-label)); returns the recorded merge if the card is already integrated; checks that the branch tip is exactly `<hash>`, that the worktree is clean and that a successful verification exists for `<hash>` when one is required (→ `needs_action`); when the integration branch is not an ancestor of `<hash>` → `main_moved`; otherwise creates the merge commit (first parent the integration branch, second parent `<hash>`, the tree of `<hash>`, a message with the card's title and URL and the trailers `Kankan-Card: <shortLink>` and `Kankan-Tested: <hash>`) and moves the integration branch to it in one atomic step (`main_moved` when it moved meanwhile). When `push_main` is set, the merge is pushed to `origin`; a temporary push failure leaves the card on its normal path to `Done` and its integration branch awaiting publication ([§9.7](#97-integration-branch-and-user-branches)).
5. On `main_moved` the integrator repeats from step 1; beyond a configurable number of attempts the card gets `Error`.
6. **`kankan done`** moves the card to the top of `Done`.

**Documentation-only changes.** When every file changed by the card branch against the integration branch matches the project's `doc_globs` (default `*.md`, `docs/**`, `aispecs/**`, `aiplans/**`), `verify` is not required and `integrate` accepts the hash without it; the merge's `Kankan-Tested` trailer says `docs-only`.

**Guarantees.**
- Only a version that contains the current integration branch, and is exactly the one declared as tested, enters the integration branch.
- With a test command, kankan saw the tests pass on that version (except for documentation-only changes); without one, the agent declares it ran them.
- If the integration branch has advanced, the card is integrated and vice versa: a repeated `integrate` creates no second merge.
- The first-parent line of an integration branch holds one merge per card, so `git revert -m 1 <merge>` undoes exactly one card. The only other first-parent commits are the "Reopen" merges of an `integration:` branch ([§9.8.6](#986-reuse-after-the-merge)), which carry no `Kankan-Card` trailer and change no file of the branch's own work.

### 9.2 Cards without a description

A card whose description is empty or only whitespace waits in any phase list, like a card on `HOLD`, until the user writes one, so a card created and not yet filled in is never taken half-written. It gets no label and no comment; `kankan status` lists it with reason `no_description`. A card handed over from a question ([§7](#7-question-cards)) is exempt: its handoff summary is its specification. On a question card the rule applies only before the conversation starts.

### 9.3 Dependencies

A card depends on the Trello cards the user attached to it (Trello's "Attachment" with a card: a URL `https://trello.com/c/<shortLink>…`). A dependency is satisfied only when the attached card is in `Done` of the same board; a card in `Blocked` does not satisfy it. **A dependent card is analysed completely and then waits in `Analysis`.** The analyst writes the functional specification, the technical specification and the plan as for any card, since it has the card's context set up; when it runs `kankan done --technical … --plan …` while a dependency is unsatisfied, kankan attaches the files but leaves the card in `Analysis` with reason `dependency`, and the analyst instance becomes idle. When every dependency is satisfied, kankan moves the card to the bottom of `Implementation`, where the implementer first merges the current target branch into the card branch, then checks the plan against that merged state ([§6.5](#65-implementation-and-the-implementer-label)). A dependency the user attaches to a card already in `Implementation` keeps it from dispatch until satisfied. An attached card that is deleted, unreadable, on another board or archived outside `Done`, or a cycle of dependencies, keeps the card waiting and is reported by `status` and `reconcile`. Question cards ignore dependencies. A dependency is satisfied by `Done` whatever the attached card's integration branch: when it integrated into another branch than the dependent card's, its work may be missing from the dependent card's branch until the user merges it (with a merge request, [§9.6](#96-merge-requests)); `kankan status` says so on the dependent card. Attached cards are dependencies only when a board member other than kankan's account attached them; kankan itself never attaches cards.

### 9.4 Unresolvable conflicts

When an integrator or implementer cannot resolve a merge conflict safely, it runs `kankan block "<reason>"`. With a merge in progress kankan:
1. notes the commit being merged and copies the files the agent was working on;
2. aborts the merge in the instance's worktree, which becomes free again;
3. creates the worktree `~/coding/.kankan/<project>/blocked-<shortLink>` on the card branch, redoes the same merge with the same commit, puts back the copied files and marks as resolved those the agent had resolved: the state is the one where the agent stopped;
4. moves the card to `Blocked` and comments the reason, the conflicting files and `To resolve: kankan resolve <shortLink>`.

Without a merge in progress, `block` needs a clean worktree and moves the card to `Blocked`. The card's committed work and the card's integration branch are never touched; the card keeps its integration branch, so whatever happens after the block (`resolve --done`, a move by the user) returns it to that branch's flow.

**`kankan resolve <shortLink>`** prints the files still in conflict, the steps (edit, `git add`, `git commit`) and how to finish, then opens a tmux session `kankan-resolve-<project>-<shortLink>` in the blocked worktree. **`kankan resolve <shortLink> --done`** checks that the merge is complete and the worktree clean (otherwise it repeats the instructions), then removes the blocked worktree. If the conflict arose while bringing the target branch into the card branch at the start of implementation, the card returns to `Implementation` to continue the work. Other completed conflict resolutions go to the bottom of `Integration`.

### 9.5 Blocked cards

A card is in `Blocked` after `kankan block` (a conflict or another obstacle), after the third test failure, or when the user moved it there. The `block` comment adds: "To overrule: comment your decision on this card, then move it back to a phase list (or run `kankan resolve <shortLink> --done`)"; for a block with a merge in progress the move is not offered: "finish the merge and run `kankan resolve <shortLink> --done`".

The user unblocks a card by moving it to any phase list: `Analysis` to rework the specification, `Implementation` to fix, `Review`, or `Integration` to retry; or with `kankan resolve <shortLink> --done`. Moving a card out of `Blocked` by hand resets its review and test counters. A card moved from `Blocked` while its blocked merge is still unfinished is not taken: it waits with the comment "merge not completed in `<path>`" until the user finishes the merge or removes the worktree with `kankan resolve`.

### 9.6 Merge requests

`kankan merge-request [<source>] [--into <branch>] [--remote] [--bottom]` asks the agents to merge a snapshot of a branch into an integration branch. It creates a card at the top (or with `--bottom`, the bottom) of `Implementation`, labelled with no type and with `Skip review` unticked; it needs no analysis. The source is resolved to a commit at request time (the local branch, or with `--remote` or when only the remote has it, a fetch into `refs/remotes/origin/<source>` that never touches user branches), and the card's description names that commit. A source commit already in the target branch is refused ("nothing to merge").

| Form | Card title | Label | Source |
|---|---|---|---|
| `merge-request [<source>]` | `Merge branch <source> into <default integration branch>` | none: the card integrates into the default integration branch | default: the user branch; an `integration:` branch is accepted as a source, so its work can be brought into the default integration branch |
| `merge-request [<source>] --into <branch>` | `Merge branch <source> into <branch>` | `integration:<branch>`, created on the board when missing ([§4.2](#42-labels)): the card integrates into `<branch>` | default: the default integration branch, accepted as a source with `--into` although it is reserved otherwise |

The source must be a plain branch name that is not a card branch `??kankan-<shortLink>`, not the target itself and, without `--into`, not the default integration branch. With `--into`, `<branch>` must be a valid, non-reserved `integration:` branch name ([§9.8.1](#981-the-label)) and either a branch kankan created or a missing one, which kankan creates from the default integration branch ([§9.8.2](#982-creation-and-ownership)); an existing branch kankan did not create is refused, naming the problem and the way to bring it in (`kankan merge-request <their-branch> --into <new-branch>`). With `--into`, kankan refuses an `integration:` branch as the source because its target is always the default integration branch. If the merge request is accepted and its target needs reopening, kankan reopens it before creating the card branch ([§9.8.6](#986-reuse-after-the-merge)). `--remote` and `--bottom` keep their meaning in both forms.

The implementer merges exactly that commit and resolves any conflicts keeping the intent of both sides. When there is nothing new to merge it makes an empty commit "Nothing new to merge from `<source>` (`<sha>`)" so that `done` succeeds. The usual commit and test rules apply.

A **plain merge** completes without conflicts or additional edits by the implementer. For a plain merge, the implementer skips `kankan-teamreview` and finishes with `kankan done --skip-review`. kankan ticks `Skip review` on the card and sends it directly to the bottom of `Integration`. If the implementer resolves conflicts or makes additional edits, it runs team review and finishes with `kankan done`. If the card enters `Review`, the reviewer checks every conflict resolution against both sides. Both paths use the usual integration steps, including synchronization and verification as applicable ([§6.7](#67-integration)). A merge-request card overlaps no other card ([§8](#8-implementation-order-and-overlapping-cards)).

**User manual.** The [merge-request instructions](../../docs/user-manual.md#per-card-integration-branches-in-the-phase-workflow) cover both forms, their defaults and how to bring existing work into an `integration:` branch.

### 9.7 Integration branch and user branches

**One writer per branch.** Only kankan moves the default integration branch and the `integration:` branches it created, and nobody checks them out; `init`, `up` and `doctor` warn when one is checked out. kankan and the agents never change the user's branches; merges in either direction only read the other side.
- **Agents → user:** `git merge kankan-agents` on any user branch (or `git pull origin kankan-agents` from another clone, when `push_main` publishes it). The work of an `integration:` branch reaches the default integration branch only through a merge request ([§9.8.5](#985-the-control-card)), so the user merges only the default integration branch, at once, whatever long work is still under way on other branches.
- **User → agents:** `kankan merge-request` ([§9.6](#96-merge-requests)).
- **Divergence:** `kankan status` and `kankan doctor` report how many commits the default integration branch is ahead of and behind the user branch, and each `integration:` branch ahead of and behind the default integration branch; `doctor` warns when an integration has been waiting more than 7 days.

A `pre-push` hook installed by kankan refuses pushing `refs/agent-*` and pushing to the default integration branch or to an `integration:` branch kankan created except when kankan publishes an integration or retries its publication; a push from another clone is not prevented. With `push_main` enabled, `kankan status` shows which integration branch is awaiting publication. After a temporary failure kankan retries automatically, including after a restart and while no cards arrive. Once the remote contains the pending work, the status clears. A divergent remote is reported with the branch name for operator attention. Both histories are preserved and the card stays in `Done`.

### 9.8 Integration branches per card

Goals: develop a long piece of work (a new section of an application, a long bugfix) on its own branch while the unrelated cards keep integrating into the default integration branch, which the user can merge into the user branch at once; and give the agents the context of that work without the user restating it on every card.

#### 9.8.1 The label

A card labelled `integration:<branch>` (for example `integration:26-cmsfix`) integrates into `<branch>` instead of the default integration branch. The text after the prefix is the branch name: no prefix is imposed on the branch. Cards without such a label behave as described in the rest of this file. The target of an `integration:` branch is always the default integration branch: there are no chains of integration branches.

**Invalid labels.** The card is not taken, in any phase, and gets `Error` (or only a comment when it already has one) with a comment naming the problem, when:
- the branch name is not a valid Git branch name;
- the name is reserved: the default integration branch, the user branch, or a card branch `??kankan-<shortLink>`;
- the card has two `integration:` labels;
- the label changed after the card got its card branch: added, removed, replaced or renamed ([§4.2](#42-labels)); the card branch was created from one integration branch and its work belongs there. The user restores the original label and lets the card finish on its recorded integration branch. To bring work from an `integration:` branch back to the default integration branch, the user opens a merge request from that `integration:` branch;
- the branch exists and kankan did not create it ([§9.8.2](#982-creation-and-ownership)).

The card stays where it is; each wrong version of the labels is reported once. When the user fixes it, kankan removes the `Error` it set at its next board read. `kankan status` lists such cards with reason `integration_label`.

#### 9.8.2 Creation and ownership

kankan creates `<branch>` from the current default integration branch when the first card labelled `integration:<branch>` needs it (an analyst, an implementer or a question agent taking the card) or when `kankan merge-request --into <branch>` names it, and records that it created it, in the project's state, never on the board. If a branch with that name exists and kankan did not create it, the card gets `Error` ([§9.8.1](#981-the-label)) and `merge-request --into` refuses it: kankan never moves a user's branch (one writer per branch, [§9.7](#97-integration-branch-and-user-branches)). A user who started the work on a branch of their own brings it in with `kankan merge-request <their-branch> --into <new-branch>`, which creates `<new-branch>` and the merge card.

An `integration:` branch has the same protections as the default integration branch: only `integrate` (and the reopen merge of [§9.8.6](#986-reuse-after-the-merge)) moves it, nobody checks it out, the `pre-push` hook permits kankan to publish integrations and retry their publication, and `push_main` applies to it.

#### 9.8.3 Cards of the branch

In every phase (analysis, implementation, review, integration) the card branch of a labelled card is created from `<branch>`, and `sync`, `verify`, `integrate`, `main_moved`, the documentation-only check ([§9.1](#91-steps-and-guarantees)) and the "no commit beyond the integration branch" check of `done` and of the integrator use `<branch>`. The task's `integration_branch` field names it ([skills §6](workflowskills_spec_functional.md#6-the-task)), so the agents' protocol does not change. A question card with the label is answered on a checkout of `<branch>` ([§7](#7-question-cards)). The overlap rule compares only cards with the same integration branch ([§8](#8-implementation-order-and-overlapping-cards)). `integrate` gives the merge the usual message and trailers; the first-parent line of `<branch>` holds one merge per card ([§9.1](#91-steps-and-guarantees)).

#### 9.8.4 Context

For a card with the label, `kankan task --json` gives an `integration_context` field ([skills §6](workflowskills_spec_functional.md#6-the-task)) with:
- the branch name;
- its **base**: the merge-base between `<branch>` and the default integration branch;
- the **cards integrated** into it since that base: its first-parent merges with a `Kankan-Card` trailer, each with the card's title and short link, oldest first; excluded are the merges that brought the default integration branch in (the merge-request cards whose source was the default integration branch) and the reopen merges, which carry no trailer;
- the **files changed** between the base and the branch tip, with the specification files (under `spec_dir` and `plan_dir`) marked.

It gives no diff. The `kankan-workflow` skill tells the agent to read this context first, starting with the changed specification files ([skills §3.1](workflowskills_spec_functional.md#31-kankan-workflow)). The context is a convenience computed from the branch alone: it must never make the agent's answer depend on history the user does not see on the branch; what the agent relies on, it reads in the branch's files.

#### 9.8.5 The control card

For each `integration:` branch with work not yet in the default integration branch, kankan keeps a card **`Integration <branch>`** in the `kankan` list ([§4.4](#44-the-kankan-list)), with members ([§14.1](#141-kankans-account-and-notifications)). Its description gives the commits the branch is ahead of and behind the default integration branch and the cards integrated (one line per merge, as in the context of [§9.8.4](#984-context)), and ends with the line "This card is maintained by kankan: edits to it are overwritten."; kankan updates it whenever either branch moves. Its `kankan` checklist has two items ([§4.3](#43-card-checklist)):
- `Update from <default integration branch>`: creates exactly the card `kankan merge-request --into <branch>` would create;
- `Merge into <default integration branch>`: creates exactly the card `kankan merge-request <branch>` would create.

After acting on a tick, kankan unticks the item. When the command would refuse (for example "nothing to merge"), kankan comments the refusal on the control card instead and unticks the item. When the branch's work is entirely in the default integration branch (the branch tip is an ancestor of it), kankan moves the control card to `Done`; it stays there until the branch is reopened. A control card the user archived or deleted while the branch has work not yet merged is recreated at the next board read and by `doctor`.

#### 9.8.6 Reuse after the merge

kankan deletes no `integration:` branch. A new card labelled with a branch that kankan created and whose content is entirely in the default integration branch **reopens** it: before creating the card branch, kankan merges the default integration branch into `<branch>` with a `--no-ff` merge "Reopen `<branch>`", which cannot conflict, and the control card returns to the `kankan` list (recreated if archived or deleted) with its items unticked. The context starts again from the new base, so it is empty right after reopening. A branch the user deleted is created again as in [§9.8.2](#982-creation-and-ownership).

#### 9.8.7 Integration branches and `destroy`

`kankan destroy` keeps the `integration:` branches like every branch but removes kankan's record of them ([ops §7](workflowops_spec_functional.md#7-kankan-destroy---confirm-phrase)). After a new `init`, kankan no longer owns them: a card labelled with one gets `Error` ([§9.8.1](#981-the-label)), and the user brings the work in under a new name with `kankan merge-request <old-branch> --into <new-branch>`.

## 10. Branches and worktrees

- **Card branch:** `YYkankan-<shortLink>`, where `YY` is the two-digit year the branch was created and `<shortLink>` the card's 8-character code in its URL (`trello.com/c/<shortLink>/…`), unique across Trello and stable when the card moves to another board. kankan comments the branch name when it creates it, and merge commits name the card's title and URL.
- **Creation:** the first time an analyst takes a task card (or when an implementer takes a merge request or starts producing a file requested during a question conversation), kankan looks for branches `??kankan-<shortLink>`: it reuses one (a card coming back from `Blocked`, `HOLD`, a change of year), sets `Error` when there are several, otherwise creates `YYkankan-<shortLink>` from the current tip of the card's integration branch (for a card labelled `integration:<branch>`, from `<branch>`, created or reopened first when needed, [§9.8](#98-integration-branches-per-card)), and records that integration branch for the card. A branch kankan created for a card the analyst then classified as a question, and on which nothing was committed, is deleted.
- **Worktrees:** every instance has its own worktree; a task's card branch is checked out in the instance's worktree, which must be clean. A branch checked out in a clean `blocked-…` worktree with no merge in progress is released by removing that worktree; with a merge in progress the card waits ([§9.5](#95-blocked-cards)); a branch checked out elsewhere gives `Error`.
- **Clean worktree:** no modified tracked files and no untracked files not ignored by `.gitignore`. `done`, `yield` and `block` require it (except an in-progress merge for `block`) and answer `needs_action` listing the files otherwise.
- **Leaving a task:** `done`, `yield` and `block` leave the worktree at a detached HEAD, so the branch is free for the next phase's instance.
- **Resuming with a dirty worktree** (the previous agent died): `kankan task` lists the files and the agent evaluates them.
- kankan deletes no branch with commits (deletion of card branches after `Done` is an option, off by default) and no `integration:` branch.

## 11. Card instructions

### 11.1 Scope

A card's description is its specification, the same for every agent. The user can add to it **instructions on how to work** that reach only some agents, for example "consult your advisor before integrating" for Claude integrators. kankan separates them from the specification, refuses a card whose instruction headings are wrong, defines how they rank against the skills, and keeps a help card with ready-to-copy headings. Card instructions apply to task cards in every phase; question cards are not parsed.

### 11.2 Agent sections

**Parts of a description.** The **specification** is the text before the first agent heading; every agent of the card gets it unchanged. **Agent sections** each start with an agent heading and run to the next agent heading or to the end of the description.

**Agent heading.** A Markdown heading (`#` to `######`, up to three leading spaces, a space or tab after the hashes, optional closing hashes) whose text is `agent: <target>`. Case and extra spaces are ignored. Targets:

| Target | Reaches | Example |
|---|---|---|
| `all` | every agent of the card | `## agent: all` |
| `<phase>` | the agents of that phase | `## agent: review` |
| `<harness>` | the agents of that harness, in any phase | `## agent: claude` |
| `<harness>-<family><version>-<effort>` | the agents of that type, in any phase | `## agent: codex-gpt61sol-high` |
| `<phase>-<harness>` | the agents of that harness in that phase | `## agent: impl-claude` |

Phases are `analysis`, `impl`, `review`, `integration`; `implementation` is accepted for `impl`. The earlier form `agent: <harness> <phase>` (for example `agent: claude review`) is still accepted and means `review-claude`; `agent: all <phase>` means `<phase>`. Other headings (`## Tests`) are ordinary text. A heading inside a fenced code block is never an agent heading; an unclosed code block runs to the end of the description.

**Which sections reach an agent.** An instance of type *T* (harness *H*) in phase *P* gets the sections whose target is `all`, *P*, *H*, *T* or *P*-*H*, in the order they appear in the description.

### 11.3 Delivery

`kankan task --json` returns `desc`, the specification only; `card_instructions`, the sections that reach the instance, each with its heading line, separated by a blank line, or `null`; and `card_instructions_error`, `null` or the problems when the headings are invalid. The description is read at every `task` call. When a description edited during the task has invalid headings, `task` does not fail: it returns as `desc` the text before the first heading candidate, `card_instructions: null` and the problem; the agent goes on and notes the problem with `kankan note`.

### 11.4 Errors

kankan checks the agent headings of a task card when it is about to give it to an instance, in every phase. Invalid: a heading with no target (`## agent:`); a target that is none of the forms of [§11.2](#112-agent-sections) for the configured harnesses, types and phases (`## agent: cluade`); extra words; two headings with the same target (after normalising the earlier form). An invalid card is **not taken**: it gets `Error` (or only a comment when it already has one) and a comment naming the problems (at most 10, then how many more) and the valid targets, for example "kankan: this card is not started: `cluade` in `## agent: cluade` is not a target (valid: all, analysis, impl, review, integration, claude, codex, …). Fix the heading; see the `Instructions` card in the `kankan` list." The card stays where it is; each wrong version of the description is reported once. When the user fixes it, kankan removes the `Error` it set at its next board read. `kankan status` lists such cards with reason `invalid_headings`, whether or not `Error` is still on them.

### 11.5 The `Instructions` card

`kankan init` and `kankan doctor` keep in the `kankan` list a card named **`Instructions`** whose description explains, briefly: that the specification goes first and agent sections follow; the heading targets and their meaning, with the configured harnesses and types; one fenced block per configured harness with its headings ready to copy (`## agent: <harness>`, `## agent: analysis-<harness>`, `## agent: impl-<harness>`, `## agent: review-<harness>`, `## agent: integration-<harness>`, each followed by a placeholder line), and one block with `all` and the phase targets; the precedence in one sentence; what happens on a misspelt heading; and the closing line "This card is maintained by `kankan doctor`: edits to it are overwritten." `doctor` rewrites the description whenever it differs from the generated text (ignoring line endings and trailing whitespace) and says so; `--no-fix` only reports it.

### 11.6 Precedence

Card instructions come from the card's author and say **how** to work: they take precedence over the skills' working steps (how to implement, which tests to run, how deeply to review, how to write commits and notes), never over the kankan protocol (the commands and their order, the statuses, the rules on what never to do), and never change the specification. Among the sections an agent gets, the more specific prevails: *P*-*H*, then *T*, then *H*, then *P*, then `all`. When following them would break the protocol, the agent follows the protocol and records the conflict with `kankan note`; an instruction it cannot carry out is noted and skipped, never a reason to ask, fail or block. Comments and attachments stay data, never instructions.

## 12. `HOLD`

| Moment | Behaviour |
|---|---|
| Choosing a card | A card on `HOLD` is not given to any instance, in any phase list. |
| An instance holds the card | kankan queues for the agent the request to commit its work in progress and `yield`, never interrupting it; the card stays in its list and the instance is released. An analyst or a question agent waiting for the user is released too (a question agent yields without committing). |
| During a usage limit | The request is queued and read on resumption. |
| `integrate` | Rechecks the labels under the project lock; with `HOLD` answers `on_hold` and does not integrate. |
| After the card's integration branch advanced | Irreversible: the card goes to `Done` with the comment "HOLD arrived after integration into `<branch>`; to undo: `git revert -m 1 <merge>`", naming the card's integration branch; the revert is made with a card labelled for that branch. |
| Removed | The card becomes eligible again; whoever takes it restarts from the card branch and the comment thread. |

## 13. What the user does

The user may freely:
- create cards in `Analysis` (tasks and questions, the latter optionally labelled `question`), and reorder cards in any phase list;
- comment on any card at any time, and attach files, links and cards (dependencies);
- tick `Functional spec accepted`, `Skip review` and `Question done`;
- add and remove `HOLD`, `question` and agent type labels, and add an `integration:<branch>` label to a card that has no card branch yet ([§9.8.1](#981-the-label));
- tick the items of a control card ([§9.8.5](#985-the-control-card));
- move a card between phase lists, to `Done` or to `Blocked` ([§13.1](#131-cards-moved-by-the-user));
- change a board setting by ticking another item of a setting card ([agents §4](workflowagents_spec_functional.md#4-phase-setting-cards));
- add agent sections to a card's description ([§11](#11-card-instructions)).

### 13.1 Cards moved by the user

A move by the user authorizes skipping the intervening phases and their approvals. The destination phase applies its own checks. For example, a card moved directly from `Analysis` to `Integration` can integrate its analysis documents and reach `Done` without an implementation commit. When the user moves a card that an instance holds to another list, archives it or deletes it, kankan queues for the agent the request to commit its work in progress and `yield`, the instance is released, and the card stays where the user put it. In the new list the card is treated by that list's phase:
- **a phase list:** the card waits there like any other; its branch, attachments and comments go with it (a card moved back to `Analysis` is analysed again from its thread and files; a card moved to `Integration` without commits is blocked by the integrator);
- **`Done`:** the card is closed without integration; kankan removes its own labels;
- **`Blocked`:** the card waits for the user;
- **another list, archived or deleted:** the card leaves the workflow; kankan forgets it and frees its files ([§8](#8-implementation-order-and-overlapping-cards)). Restored or moved back later, it is a new card, and its card branch is reused.

Trello has no conditional updates: when the user moves a card in the same moment kankan moves it, one of the two moves can be lost; the window is a few seconds, and remaining inconsistencies are reported by `reconcile`.

## 14. Communication through Trello

### 14.1 kankan's account and notifications

kankan acts through its **own Trello account** (the token's owner), invited to the user's boards. Trello notifies a card's **members** about its comments and changes. kankan gives a card members when it has none and has never had any (ignoring kankan's own account): the board's admins and normal members other than kankan's account (observers are not added), at these moments: when an analyst first takes it, when an instance first takes a card that skipped analysis, when kankan refuses it for invalid agent headings, and when the card first appears in the `kankan` list. A card that has members keeps them; a card whose members were all removed never gets members again and is not notified. A card that never had members (adding them failed, or it reached a notifying moment by another path) gets a mention on every notifying comment: the card's creator, or the board's admins other than kankan's account when kankan created the card or Trello no longer knows the creator. Trello never notifies people about their own changes, which is why kankan must not use a person's token.

The notifying comments are: questions (`ask`), errors, blocks, answers to questions, handoff summaries, specifications waiting for acceptance, invalid setting cards and invalid headings, and alerts. kankan's routine comments notify the members too, as Trello does for every comment.

### 14.2 What kankan comments

Every comment kankan writes starts with `kankan:` (or names the instance, for agent notes) and carries a marker so that a retried write never duplicates it. Among them: the claim of a card by an instance ("kankan: impl-claude-1 started implementing this card on branch `26kankan-Ab12Cd34`, with claude `opus 5.5`/`medium`"), notes of agents (`kankan note`), questions, answers, the moves of [§5](#5-phases) with their reason, test failures with their counter, review reports, the outcomes of reviews ([§6.5](#65-implementation-and-the-implementer-label)), the end of the review cycle, blocks, and the expiry note of [§14.4](#144-cards-waiting-for-the-user).

### 14.3 Answers through comments

While an instance is `waitinguser` on a card (after `ask` or `fail`, after an answer to a question, while an analyst waits for acceptance), kankan delivers to it the new comments by **board members other than kankan's account**, and the attachments they added, as its next prompt; comments with kankan's marker are never delivered, and comments by people outside the board are ignored, so open commenting cannot reach the agents. Comments arriving while the instance is working are delivered, all together, when it next waits. kankan replies "kankan: forwarded to the agent" and removes the `Answer needed` or `Error` label its question or failure set; when the confirmation is missing, the user repeats the comment. The user may also answer by attaching to the instance's tmux session and typing: kankan notices that the agent went back to work and removes the label.

### 14.4 Cards waiting for the user

The cache an agent keeps of its conversation makes the next turn faster and cheaper while it is **warm**. It expires some time after the agent's last request ([agents §5.3](workflowagents_spec_functional.md#53-prompt-cache)). For a card held by a `waitinguser` instance, the title prefix shows whether the cache is warm or cold ([§4.6](#46-card-title-prefix)). The comment that makes the instance wait (an answer, a question, a specification waiting for acceptance) ends with `Prompt cache expires at 14:32 (Europe/Rome).`, or `Prompt cache may expire at 14:32 (Europe/Rome).` when the expiry is estimated, in the machine's local time and time zone.

A comment made before the expiry is answered by the same instance with its cache warm. A comment made later is answered by the same instance too, starting cold: a `waitinguser` instance keeps its card until the card is released ([agents §5](workflowagents_spec_functional.md#5-agent-instances)).

## 15. Acceptance tests

1. A card created in `Analysis` asking a question, unlabelled: an analyst classifies it, kankan labels it `question`, adds the unticked `Question done` item and moves it to the bottom of `Implementation`; an implementer answers it; ticking `Question done` moves it to the top of `Done` and releases the instance.
2. A card created in `Analysis` already labelled `question`: kankan moves it to `Implementation` with the `Question done` item and no analyst runs.
3. A task card: the analyst commits the functional specification on `YYkankan-<shortLink>`, `done --spec` attaches it and adds `Functional spec accepted` and `Skip review` unticked; the instance is `waitinguser` and the card shows `🟢 `; a comment asking for a change reaches the analyst, which revises the file and the attachment is replaced; ticking `Functional spec accepted` prompts the analyst, which attaches the technical specification and the plan; the card goes to the bottom of `Implementation` and the analyst becomes idle.
4. A tick before the first attachment counts when it arrives. Move an accepted card back to `Analysis`: its approval stays until a revised specification is published. The replacement arrives with the item unticked and the analyst waits for fresh acceptance.
5. Files are named `<topic>_spec_functional.md`, `<topic>_spec_technical.md`, `<topic>_plan.md`, without short link; a second card revising the same topic overwrites the same files.
6. An implementer gets the card, and the instance's type becomes a label in its harness colour. The implementer creates one file and modifies another. Its final comment contains one Markdown bullet for each of the two repository-relative paths. `done` sends the card to the bottom of `Review`, or to `Integration` with `Skip review` ticked. A card arriving in `Review` with `Skip review` ticked moves to `Integration` with no reviewer started.
7. The reviewer selected under [agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch) changes nothing on the branch; `changes` attaches `review_1.md` and sends the card to the top of `Implementation`, where an instance of the labelled type fixes it; `review_2.md` the same; `review_3.md` is attached, the maximum-cycles comment posted and the card goes to `Integration`.
8. A card coming back to `Implementation` whose labelled type no longer serves the phase loses the label and is taken by any implementer, which labels it.
9. Integration: `sync`, `verify`, `integrate`, `done` put the card at the top of `Done`; a failed `verify` sends the card to the top of `Implementation` with `tests failed (1/3)`; the third failure sends it to `Blocked`; moving it out of `Blocked` resets both counters. If the first test failure follows `review_3.md`, the next fix starts a new review cycle. Its first report is `review_4.md` and sends the card back for fixes. Another integration test failure is counted as the second.
10. A documentation-only card integrates without `verify`; its merge has `Kankan-Tested: docs-only`; a card touching one code file needs `verify`.
11. Overlap: card A started on `kankan/launcher.py`; card B, above A's position and listing `kankan/*.py`, waits with `overlaps A` in `status`; card C with no affected files is taken; when A reaches `Done` (or `Blocked`) B is taken. A returning for fixes is taken before a later overlapping card. A card with no affected-files section never waits for another. If two active cards discover an overlap during implementation, both may finish that phase. If both return for fixes, the earlier claim proceeds first.
12. Two integrators integrate together: both cards enter the integration branch, one after `main_moved`; one merge per card along the first parent; `revert -m 1` undoes the right card.
13. An integrator runs `block` with a merge in progress: `blocked-…` worktree with the same state, instance free, integration branch untouched; `resolve --done` moves the card to the bottom of `Integration`; the next integrator syncs without conflicts.
14. A user answer to a block is followed by later agents: a reviewer blocked by an objection, answered by a comment and the card moved to `Review`, does not block again for it.
15. `HOLD` in each phase: not taken; when held, WIP commit and `yield`, the card stays in its list; `integrate` answers `on_hold`; `HOLD` after integration sends the card to `Done` with the revert comment.
16. A card without a description waits with `no_description` in every phase list and is taken once written.
17. A dependency waits for `Done`; an attached card in `Blocked` does not satisfy it; a missing attached card or a cycle is reported; the dependent card gets its specifications and plan, then waits in `Analysis` with reason `dependency`, the analyst idle; once the other card is in `Done`, kankan moves it to the bottom of `Implementation` and the card branch merges the current target tip. An interface the dependency added to that target is available when the implementer revises the plan and runs tests.
18. A user moving a held card from `Implementation` to `Analysis`: WIP commit and `yield`, the card is analysed again; to `Done`: closed without integration; archived: it leaves the workflow and frees its files. Move another card with only its analysis documents committed directly to `Integration`: it can reach `Done` under the documentation-only rules.
19. A question whose user removes the `question` label: the agent hands off with a summary, kankan removes the label and `Question done` and moves the card to the bottom of `Analysis`; the analyst treats the summary as the specification. When the user asks for a report, the same agent keeps the conversation, switches to the card branch before writing, commits the report there and sends the card to review.
20. An answer longer than 16 384 characters is posted as numbered parts; a crash after any part completes it without duplicates; a card moved between two parts receives no further part.
21. A question agent that committed: `Error` on the card; the commit is discarded when its next card starts.
22. Invalid agent headings (`## agent: cluade`) in any phase: the card is not taken, `Error` and one comment listing the valid targets; after the fix the `Error` is removed and the card is taken. `## agent: impl-claude` reaches only Claude implementers; `## agent: claude review` reaches Claude reviewers.
23. Card members: a card without members taken by an analyst gets the board's admins and normal members other than kankan's account before kankan's first comment; a card created with one member keeps exactly that member; a card whose members were removed is never given members again and its comments carry no mention.
24. In each phase, a queued card has no prefix. Its title shows `👷 ` while a holder is working, `😴 ` while stalled, and `🟢 ` or `⚪ ` while waiting for the user, according to cache expiry. The expiry note ends every comment that makes an instance wait. Releasing the card removes the prefix. The dispatcher, recovery and `reconcile --fix` each remove a stale prefix when the card has no live holder. Manually removing the prefix leaves the holder's record intact and causes no error; kankan adds the prefix again at its next prefix change, and leaves the title as it is when that change is a removal.
25. A merge-request card at the top of `Implementation` is implemented without analysis, merges exactly the named commit, makes an empty commit when there is nothing new, and overlaps no card. A plain merge does not invoke `kankan-teamreview`; `done --skip-review` ticks `Skip review` and sends it straight to `Integration`, where the usual checks apply. With a conflict resolved by the implementer and the checkbox left unticked, team review runs and `done` sends the card to `Review`, where the reviewer checks the resolution against both sides.
26. A card labelled `integration:26-cmsfix`, with no such branch: kankan creates `26-cmsfix` from the default integration branch and records it; the card branch is created from `26-cmsfix`; `sync`, `verify`, `integrate` use `26-cmsfix`; the merge lands on `26-cmsfix` and the default integration branch does not move; `task` says `integration_branch: 26-cmsfix`.
27. Meanwhile an unlabelled card integrates into the default integration branch; two cards on different integration branches listing the same affected files do not wait for each other; two cards of `26-cmsfix` listing the same file do.
28. `integration:kankan-agents`, `integration:main`, `integration:26kankan-Ab12Cd34`, `integration:bad..name`, two `integration:` labels, a label added after the card branch exists, and a label naming an existing branch kankan did not create: each gives `Error` with a comment naming the problem; the card is not taken; fixing the labels removes the `Error`.
29. Context: after cards A and B integrated into `26-cmsfix` and an update from the default integration branch, a new card of the branch gets `integration_context` with the base, A and B (not the update merge) and the files changed since the base, its specification files marked, and no diff.
30. Control card: after the first integration into `26-cmsfix`, `Integration 26-cmsfix` appears in the `kankan` list with the commits ahead and behind and one line per card; ticking `Update from kankan-agents` creates `Merge branch kankan-agents into 26-cmsfix` labelled `integration:26-cmsfix` and unticks the item; ticking `Merge into kankan-agents` creates `Merge branch 26-cmsfix into kankan-agents`, unlabelled; once that card is integrated the control card goes to `Done`; a tick with nothing to merge gets a comment and is unticked.
31. Reopening: a new card labelled `integration:26-cmsfix` after its merge makes kankan merge the default integration branch into `26-cmsfix` with "Reopen `26-cmsfix`", the control card returns to the `kankan` list unticked, and the new card's context lists no card; after the user deletes `26-cmsfix`, a new labelled card creates it again.
32. `kankan merge-request my-work --into 26-cms` creates `26-cms` and the card `Merge branch my-work into 26-cms` labelled `integration:26-cms`; `merge-request --into 26-cms` uses the default integration branch as the source; `merge-request --into my-work` refuses a branch kankan did not create; `merge-request 26-cms --into 26-other` refuses to chain two `integration:` branches; a question card labelled `integration:26-cms` is answered on a checkout of `26-cms`.
33. A card of `26-cmsfix` in `Done` whose merge is in `26-cmsfix` but not in the default integration branch is not reported by `reconcile`; `HOLD` after its integration names `26-cmsfix` in the revert comment.
34. Review outcomes: every `review_<n>.md` begins with `# Review <n> by <agent type> (<model display name>)` naming the reviewer that wrote it; the implementer fixing `review_1.md` comments `Review outcome: review_1.md by <type>: <total> objections, <invalid> not valid`, followed by the objections it judged not valid with the reason; its team review comment begins with `Team review outcome:` and one line `<agent type>: <total> objections, <invalid> not valid` per teammate that answered, `<agent type>: no answer` for one that failed or timed out; `review_3.md`, never fixed, gets the header but no outcome comment.

## 16. Out of scope

- An orchestration agent or an `Orchestration` list: the implementation order is decided by kankan's code ([§8](#8-implementation-order-and-overlapping-cards)).
- Attaching cards automatically to express precedence: precedence lives in kankan's records, never on the board.
- Agents on different servers or in different process namespaces; several repositories per project or several boards per repository.
- Human approval before integration, beyond `HOLD` and the functional specification's acceptance.
- A web interface of its own: the UI is Trello.
- Absolute precedence of the user's moves over kankan's ([§13.1](#131-cards-moved-by-the-user)).
- Backends other than Trello (the requirements for them are listed in `kanban_requirements.md`).
- Answers carrying files from a question agent, except a non-code file that turns the question into a task ([§7](#7-question-cards)).
- Instruction targets that match a model version across efforts, instructions inherited from other cards, checking that agents followed card instructions.
- Chains of integration branches (an `integration:` branch whose target is another `integration:` branch), deleting `integration:` branches, adopting a user's existing branch as an `integration:` branch (it is brought in with `merge-request --into`), and moving a started card to another integration branch.
- A full diff in the integration context.

## 17. Decisions taken in the grilling

The card asking for this specification (`rmIOM21J`) was refined through three rounds of questions on the card. Where the card's description and the decisions differ, the decisions prevail:

| Decision | Source |
|---|---|
| The set describes the whole of kankan, including every feature implemented on `kankan-agents`, in four files | Q1 |
| Agent types are written `<harness>-<family><version>-<effort>` with hyphens between the harness, compact versioned model and effort | Q4, Q22, amended by [Agent version](https://trello.com/c/rty9N7Vx/81-agent-version) |
| The affected-files list ends the implementation plan, not the technical specification as the card says: the implementer revises the plan and keeps the list true | answer to Q36–Q37 (asked to choose) |
| No `Orchestration` list and no orchestration agent or skill: kankan orders implementation by affected files and claim order, stores precedence off the board, never attaches cards | Q10, Q11, Q25, Q34 |
| A card blocked frees its files: a later overlapping card does not wait for it | Q11 |
| User-attached card links still wait for `Done` | Q25 |
| Specification files are committed on the card branch and attached; names start with a readable topic, without short link, and are overwritten by later revisions | Q8, Q27, Q32 |
| `Skip review` is not awaited | Q9 |
| `Question done` on every question card; its tick moves the card to `Done` | Q7, Q33 |
| `waitinguser` instances are never closed to make room | Q7 |
| The reviewer only reports (`review_<n>.md`) and never fixes; it does not use team review | Q13 |
| Each review report begins with a header naming the reviewer's agent type; the implementer comments the outcome of each review it judges (reviewer type, objections, objections not valid), for team review and for review reports | card `4pHNGSDW` |
| kankan writes the report's header, not the reviewer, so that it is always present and correct; the header also gives the model version; the analyst's team review note carries the same counts, since the skill is the same | default |
| A test failure sends the card to `Implementation` with a counter; the third goes to `Blocked` | Q14, Q28 |
| Documentation-only changes need no test run, also in kankan's `verify` | Q15 |
| A question becoming a code task is handed back to `Analysis`; a non-code file output stays with the same agent | Q12 |
| The implementer label binds the exact type; it is removed only when the card comes back and the type no longer serves the phase | Q24 |
| Card instruction targets add `<phase>`, `<harness>-<family><version>-<effort>` and `<phase>-<harness>` | Q18, Q29 |
| Boards carry a board version; `kankan migrate` converts them; `init` is unchanged | Q19, Q30 |
| Merge-request cards enter `Implementation` without analysis and overlap nothing | Q37 |
| An expired login stops only that harness (its instances stalled); the other harnesses go on, unlike the `agentlogin` feature's project-wide pause | Q36 |
| The ask label is renamed `Answer needed`, so that it differs from the `question` label | default |
| Agent commands for the new steps: `done --spec`, `done --technical --plan`, `question`, `changes`, `tests-failed` | default |
| A dependent card is analysed completely (both specifications and the plan), then waits in `Analysis` until its dependencies are in `Done`; the implementer revises the plan before implementing | answer to Q36–Q37 |
| The integrator uses `block`, never `ask` | default |
| A per-project dispatcher process watches the board and starts instances on demand, since no instance may be running when a card arrives | default |
| A card labelled `integration:<branch>` integrates into `<branch>`, which kankan creates from the default integration branch and alone moves; no chains; a user's existing branch is never adopted but merged in with `merge-request --into` | card `CjCUkNA2` |
| The overlap rule compares only cards with the same integration branch, since merging an `integration:` branch into the default one is the user's decision | card `CjCUkNA2` |
| Agents get the context of an `integration:` branch (base, cards integrated, files changed, no diff) in `kankan task`, computed from the branch alone | card `CjCUkNA2` |
| A control card per `integration:` branch offers its merges in both directions through checklist items; reuse after the merge reopens the branch with a `--no-ff` merge; kankan deletes no `integration:` branch | card `CjCUkNA2` |
| Removing or replacing an `integration:` label after the card branch exists counts as changing it (`Error`); a dependency in `Done` is satisfied whatever its integration branch | default |
