# Phase workflow — functional specification: board, phases and cards

**Set.** The phase workflow is specified by four functional files, which together describe kankan v0.3 and supersede the earlier functional specification set:
- this file: the board, the workflow phases and the life of a card;
- [`workflowagents_spec_functional.md`](workflowagents_spec_functional.md): agent types, agent instances, capacity, the phase setting cards, and the commands that run the agents;
- [`workflowskills_spec_functional.md`](workflowskills_spec_functional.md): the skills given to the agents, what the agents do, team review and the `kankan.tune` folder;
- [`workflowops_spec_functional.md`](workflowops_spec_functional.md): setup, board version and `kankan migrate`, `doctor`, `reconcile`, `destroy`, the board reader, errors, the command reference.

**Self-contained.** The earlier specification files are available in Git history. Unimplemented proposals remain in [the proposals directory](proposals/).

**Functional only.** This set describes kankan as the **user** observes it: the person working on the board and at the terminal ([§6.3](#63-specification-files) defines the distinction). The agents are part of kankan's implementation: these files say what an agent does as the user sees it (an analyst writes a specification and asks through comments, a card moves), never the interface it uses to talk to kankan. The agent commands, the task an agent reads, the statuses and exit codes, exact command syntax, and kankan's storage, locks and timings belong to the technical specification. It is the set of four files `workflow*_spec_technical.md` next to these, one per functional file.

**Language.** Everything is in English: the specification, the plans, the code, code comments and the user manual.

## 1. Purpose

kankan lets several AI coding agents (Claude Code, Codex CLI, and any harness added later) work in parallel on the same project, taking work from a Trello board. The board is organised by **workflow phases**: a card follows its selected workflow for analysis, implementation, review and testing, and is integrated into the integration branch, each phase by agents chosen for it. The user creates cards, optionally has them normalized first (kankan adds the items the user can tick to choose how the card goes through the workflow, [§5.1](#51-normalization)), answers the agents through comments and checkboxes, and merges the default integration branch into their own branches when they choose. A long piece of work (a new section of an application, a long bugfix) can be developed on an integration branch of its own, chosen per card with a label, while the other cards keep integrating into the default integration branch ([§9.8](#98-integration-branches-per-card)).

kankan guarantees that two agents never work on the same card at the same time and that the exact synchronized revision is what enters the integration branch, with testing governed by the card's workflow. When assigning implementation work, kankan checks the affected files listed in the plans of cards targeting the same integration branch. A card waits for an earlier claim that overlaps its plan, unless the earlier card is on `HOLD`. If an implementer discovers an overlap after both cards have started, it updates its plan and both cards may finish their current phase. The earlier claim has priority at the next implementation assignment ([§8](#8-implementation-order-and-overlapping-cards)).

kankan is meant to be an open source project: it holds no hard-wired reference to a specific user's boards, paths or credentials.

## 2. Scope and assumptions

- All agents of a project run **on the same Linux server**, in the same process namespace.
- A **project** is a Git clone (for example `~/coding/<project>`) bound to **one** Trello board. All agents of a project work in worktrees of the same clone and share its Git ref store. Several projects can coexist on the same server, each with its own state.
- The agents integrate into a dedicated **default integration branch**, `kankan-agents` by default, or, for a card labelled `integration:<branch>`, into `<branch>` ([§9.8](#98-integration-branches-per-card)); only kankan moves these branches and nobody checks them out. Every other branch belongs to the user, except the card branches `YYkankan-<shortLink>` ([§10](#10-branches-and-worktrees)). The user's own main branch is the **user branch** (default `main`); kankan never changes it, except through `kankan release`, which only the user can start and which only moves it forward to a commit of the integration branch ([release F§3](release_spec_functional.md)).
- Agents run in **interactive** mode inside **tmux** sessions, so the user can attach and watch them. kankan itself resumes a Codex, Devin or Antigravity agent that a usage limit stalled, and a Codex agent that a temporary error of its model service stopped ([auto-resume F§1](auto-resume_spec_functional.md#1-what-kankan-does-for-each-harness)); Claude Code resumes by itself. tmux sessions survive SSH disconnection; automatic start at boot needs lingering enabled (`loginctl enable-linger`) and `KillUserProcesses=no` (Ubuntu's default).
- kankan works on Trello through a Trello account dedicated to kankan, whose API key and token the user provides at setup ([ops §2.2](workflowops_spec_functional.md#22-credentials)).
- Participants cooperate: they change cards through the board as described in [§13](#13-what-the-user-does), and kankan's state only through kankan's commands.
- Minimum versions: Python 3.10, Git 2.38, tmux 3.2.

## 3. Glossary

| Term | Meaning |
|---|---|
| **Harness** | An agent program kankan can drive: `claude` (Claude Code), `codex` (Codex CLI), or any harness added later through its adapter ([agents §2](workflowagents_spec_functional.md#2-harnesses-and-adapters)). |
| **Model family** | A group of model versions offered by a harness, such as Claude Opus or GPT Sol. |
| **Agent type** | Harness + versioned model + effort, written `<harness>-<family><version>-<effort>`, for example `claude-opus55-medium` or `codex-gpt61sol-high` ([agents §3](workflowagents_spec_functional.md#3-agent-types)). |
| **Agent instance** | One agent of some type running in a tmux session for one phase, named `<phase>-<harness>-<n>` (e.g. `impl-claude-2`). Its state is `working`, `waitinguser`, `idle` or `stalled` ([agents §5](workflowagents_spec_functional.md#5-agent-instances)). |
| **Phase** | A step of the workflow, and the board list holding the cards in that step: analysis, implementation, review, integration ([§5](#5-phases)). The phase keys are `analysis`, `impl`, `review`, `integration`. Normalization, before analysis, is an optional step run by kankan alone, without agents ([§5.1](#51-normalization)). |
| **Normalized card** | A card in `Normalization` that kankan has prepared in its current stay there: `HOLD` set, the `Workflow` checklist added, the title prefixed with `✅ ` ([§5.1](#51-normalization)). |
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
| `Normalization` | Optional: present only when the user chose to use normalization at `kankan init` ([ops §2.1](workflowops_spec_functional.md#21-kankan-init)). Cards the user moved or created there so that kankan prepares them before analysis ([§5.1](#51-normalization)). kankan moves only two kinds of card into it: the merge-request cards it creates and the question cards handed over as tasks ([§7](#7-question-cards)). |
| `Analysis` | New cards, created there by the user (tasks and questions) or arriving from `Normalization`, and task cards being analysed or waiting for the user to accept their specifications or plan. |
| `Blocked` | Cards that need the user: an unresolvable merge conflict, tests that kept failing, and every other obstacle for which an agent blocks a card. |
| `kankan` | Not a workflow list: the `Alerts` card, the `Global Commands` card ([global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card)), the `Instructions` help card, the `Login` card while needed, the control cards of the `integration:` branches, and the setting cards ([§4.4](#44-the-kankan-list)). Its cards are never tasks. |
| `Implementation` | Task cards ready to implement or being implemented, question cards being answered, cards sent back by review or by failed tests. |
| `Review` | Task cards waiting for a review or being reviewed. |
| `Integration` | Task cards waiting to be tested and merged, or being merged. |
| `Done` | Integrated cards (at the top, newest first), finished questions, cards the user closed, control cards whose branch's work is entirely in the default integration branch ([§9.8.5](#985-the-control-card)). |

There are no per-agent lists: a card moves only between phase lists, and agents work on cards where they are. kankan finds or creates the lists at setup ([ops §2](workflowops_spec_functional.md#2-setup)), creating them from left to right in the order of the table above, the **default order**: the lists that need the user (`Normalization`, `Analysis`, `Blocked`) and the `kankan` list come first, then the phases the agents run on their own, up to `Done`. kankan never moves a list that exists: an adopted list keeps its place, and a list kankan creates later (`Normalization` turned on, a list `doctor` recreates) goes next to its neighbour in the default order: right after the nearest list that precedes it there, or right before the nearest one that follows it when none precedes it (so `Normalization` goes right before `Analysis`). **List prefix.** kankan names each list it creates with a prefix, one space and the list's name, so that the user can tell kankan's lists from their own: `kk: Analysis`, `kk: kankan` and so on with the default prefix `kk:`. The prefix is informative only. The user chooses it when setting up the board ([ops §2.1](workflowops_spec_functional.md#21-kankan-init)), and may choose none. This specification names the lists without their prefix. The user may rename and reorder the workflow lists and rename kankan's labels: kankan still recognizes them, except the `integration:` labels, which are recognized by their name ([§4.2](#42-labels)). Lists and labels the user creates are ignored. An archived or deleted workflow list stops the agents (alert A1, [agents §10](workflowagents_spec_functional.md#10-alerts)), except the `kankan` list ([§4.4](#44-the-kankan-list)) and the optional `Normalization` list ([§5.1](#51-normalization)); `kankan doctor` unarchives or recreates them.

### 4.2 Labels

[unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees) adds a card whose agent restrictions rule out every configured agent of its phase to the causes of `Error`; kankan removes the `Error` it set for this once the card stops being stuck ([unavailable-agents F§4](unavailable-agents_spec_functional.md#4-how-it-ends)).

| Label | Set by | Meaning |
|---|---|---|
| `HOLD` | user, or kankan when it normalizes a card | Do not take the card; if an agent holds it, suspend the work ([§12](#12-hold)). On a normalized card, removing it sends the card to analysis ([§5.1](#51-normalization)). |
| `question` | user or kankan | The card is a question ([§7](#7-question-cards)). kankan sets it when the analyst classifies a card as a question and removes it when the card becomes a task. |
| `Answer needed` | kankan | An agent asked the user something on this card and waits for the answer ([§14.3](#143-answers-through-comments)). |
| `Error` | kankan | Intervention needed: an agent reported an error or failed a step of its work, an agent stopped without saying it had finished, an invalid setting card, invalid agent headings, a version mismatch, and the other causes listed with them. |
| `Resume YYYY-MM-DD hh:mm` | kankan | The instance holding the card is stopped by a usage limit until that time ([agents §5.4](workflowagents_spec_functional.md#54-stalled-instances)). Created and deleted by kankan. |
| `integration:<branch>`, e.g. `integration:cms-rework` | user, or kankan for the merge requests it creates | The card integrates into `<branch>` instead of the default integration branch ([§9.8](#98-integration-branches-per-card)). |
| `impl: <type>`, e.g. `impl: claude-opus55-medium` | kankan | The agent type that implemented the card; later fixes go to the same type ([§6.5](#65-implementation-and-the-implementer-label)). One colour per harness. A label carrying the bare type (`claude-opus55-medium`), set by an earlier version, is still honoured as the same binding. |
| `analysis: <type>`, `review: <type>`, `integ: <type>` | kankan | The agent type that last started Analysis, Review or Integration on the card. Only informative: kankan never reads them to decide anything ([phase labels F§1–§3](phase-labels_spec_functional.md#1-the-labels)). One colour per harness. |
| `Review overflow` (red) | kankan | The review cycle reached its maximum of reports and the card went to `Integration` with the last report not applied ([review-loops F§1](review-loops_spec_functional.md#1-review-routing)). The user removes it once they have dealt with that report. |

kankan never removes a label the user just set, such as `HOLD`, while changing its own. An answer of the user removes only the label that the question or failure it answers set on that card. kankan removes its own `Answer needed`, `Error` and `Resume` labels when their cause ends and when the card reaches `Done`; the agent type labels and `Review overflow` stay. `Resume` labels unused by any card, or whose time passed more than an hour ago, are deleted from the board.

`kankan doctor` deletes the agent type and `Resume` labels that no unarchived card of an unarchived list carries ([obsolete labels F§2](obsolete-labels_spec_functional.md#2-which-labels-are-deleted)); kankan creates them again when a card needs them. `kankan destroy` deletes every agent type label ([phase labels F§5](phase-labels_spec_functional.md#5-deletion-by-kankan-destroy)).

**`integration:` labels.** A label is an `integration:` label when its name starts with `integration:` (the prefix compared without case, spaces around the name ignored); the rest of the name is the branch name, compared exactly. kankan reads these labels by name, so renaming one changes the branch of every card that carries it, and the cards whose card branch already exists then get `Error` as for a changed label ([§9.8.1](#981-the-label)). kankan creates an `integration:` label when a merge request needs one and none exists, all in one colour, and never deletes one.

The label names `question` and `Answer needed` differ because Trello label names are compared without case by users: the old `Question` label of agents' questions is renamed by `kankan migrate` ([ops §3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)).

### 4.3 Card checklists

[suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result) adds the item `Stop test suite` to `User Commands`, on task and merge-request cards whose agent waits for a full test run.

[unavailable-agents F§2](unavailable-agents_spec_functional.md#2-when-a-card-is-stuck) defines when ticked [agent items](excluded-agents_spec_functional.md#3-what-a-tick-means) (`do not use` items, and the `only use` items of earlier versions) leave a card stuck because they rule out every configured agent of the phase, rather than merely waiting for one that is temporarily unavailable.

[force-start F§2](force-start_spec_functional.md#2-when-the-item-appears) adds the item `Force start` to `User Commands`, on a card that waits only for a free agent or because of a usage reserve.

kankan uses three checklists on cards, each with its own purpose:

| Checklist | Holds | Added by |
|---|---|---|
| **`Workflow`** | the options that customize how the card goes through the workflow | kankan only when it normalizes the card ([§5.1](#51-normalization)); the user at any time |
| **`User Commands`** | the commands the user gives to the agent of a phase | the phase that uses them, when it needs them |
| **`kankan`** | the merges offered by a control card | kankan, on control cards only ([§9.8.5](#985-the-control-card)) |

Their items:

| Checklist | Item | On | Meaning when ticked |
|---|---|---|---|
| `Workflow` | `skip functional specification` | task cards | analysis omits the functional specification and its approval |
| `Workflow` | `skip technical specification` | task cards | analysis omits the technical specification and its approval |
| `Workflow` | `skip implementation plan` | task cards | analysis omits the plan and its approval |
| `Workflow` | `skip analysis phase` | normalized cards (ticked by kankan on merge requests) | the card leaves `Normalization` for `Implementation` and produces no analysis files ([§5.1](#51-normalization)) |
| `Workflow` | `skip review phase` | task and merge-request cards (ticked by kankan on normalized merge requests) | implementation sends the card straight to `Integration` |
| `Workflow` | `skip focused tests` | cards that change source | agents skip separate focused test runs; the full suite and verification still run when required |
| `Workflow` | `skip full test suite and kankan verify` | cards that change source | agents may run focused tests but omit the full suite, and kankan skips verification; `kankan release` runs the full suite before the work reaches the user branch ([release F§2](release_spec_functional.md)) |
| `Workflow` | `skip teamreview in analysis` | task cards | the analyst skips all team review rounds for the card |
| `Workflow` | `skip teamreview in implementation` | task and merge-request cards | the implementer skips team review |
| `Workflow` | `automatically approve functional specifications` | task cards | kankan attaches the functional specification and analysis continues without waiting for approval |
| `Workflow` | `automatically approve technical specification` | task cards | kankan attaches the technical specification and analysis continues without waiting for approval |
| `Workflow` | `automatically approve implementation plan in analysis` | task cards | kankan attaches the plan and analysis continues without waiting for approval |
| `Workflow` | `automatically approve implementation plan in implementation` | task cards with a plan | the implementer implements after revising the plan, without waiting for approval of the revised plan ([§6.5](#65-implementation-and-the-implementer-label)) |
| `Workflow` | `do not use <harness> for <phase>` | cards dispatched in analysis, implementation or review | no instance of that harness may take the card in that phase ([excluded-agents F§3](excluded-agents_spec_functional.md#3-what-a-tick-means)) |
| `Workflow` | `only use <harness> for <phase>` | cards normalized by an earlier version | only an instance of the type in force for that harness in the phase may take the card; normalization does not add this item ([excluded-agents F§5](excluded-agents_spec_functional.md#5-cards-that-already-have-only-use-items)) |
| `Workflow` | `only use <type> for <phase>` | cards normalized by an earlier version | only an instance of the named agent type may take the card in that phase; normalization does not add this item ([harness-items F§2](harness-items_spec_functional.md#2-cards-that-already-have-items-naming-a-type)) |
| `User Commands` | `Functional spec accepted` | task cards awaiting approval of the attached functional specification | the user approves the functional specification |
| `User Commands` | `Technical spec accepted` | task cards awaiting approval of the attached technical specification | the user approves the technical specification |
| `User Commands` | `Implementation plan accepted` | task cards awaiting approval of the attached plan | the user approves the implementation plan |
| `User Commands` | `Revised plan accepted` | task cards in `Implementation` awaiting approval of the plan the implementer revised | the user approves the revised plan and the implementer implements it |
| `User Commands` | `Question done` | question cards, from the moment they enter `Implementation` | the question is answered: the card goes to the top of `Done` ([§7](#7-question-cards)) |
| `User Commands` | `Force start` | task, question and merge-request cards that wait only for a free agent or because of a usage reserve in `Analysis`, `Implementation` or `Review`, or only because of a reserve in `Integration` | the card is taken without the usage reserve and, outside `Integration`, the two limits on agents, an extra agent starting when needed ([force-start F§3](force-start_spec_functional.md#3-when-the-user-ticks-it)) |
| `kankan` | `Update from <default integration branch>` | control cards | creates the merge-request card that brings the default integration branch into the control card's branch, then kankan unticks the item ([§9.8.5](#985-the-control-card)) |
| `kankan` | `Merge into <default integration branch>` | control cards | creates the merge-request card that brings the control card's branch into the default integration branch, then kankan unticks the item |

Normalization offers one `do not use` item per known harness in each phase, including disabled harnesses, grouped by analysis, implementation and review ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)). Several `do not use` ticks for a phase add up: the card goes to a harness that none of them names. An `only use` item, on a card normalized by an earlier version, keeps its meaning: a harness item follows the model and effort in force for that harness, and an item naming a full type keeps requiring that exact type even if the phase configuration changes. Multiple `only use` ticks in a phase must all match the same instance, and that instance must not be excluded by a `do not use` item. The items of cards already normalized stay. If the requirements conflict, or a matching instance cannot take the card, the card stays queued and other eligible cards can proceed ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)).

**Defaults.** An unticked item means the default behaviour: the step runs, the tests run, team review runs, the user approves each artifact. The project's **workflow defaults** say which items are ticked on a new card ([ops §2.5](workflowops_spec_functional.md#25-workflow-customization)); without customization none is. kankan adds the checklist during normalization, with the items ticked as the workflow defaults say, and the user may also add it and its named items by hand. **A card without `Workflow`** follows the workflow defaults, and so does a card whose `Workflow` checklist lacks an item, for that item; the defaults in force when the option is read apply. `skip analysis phase` acts only when a card leaves `Normalization`: a card created in `Analysis` is analysed whatever the defaults say. Options apply at the step they control. A phase skip is read when kankan routes the card, an agent restriction when kankan assigns it, and an analysis option when the corresponding artifact or review step begins. A later edit does not undo a completed step or change the holder of a card. Approval items apply only to the artifact they name. A skipped artifact needs no approval even if its automatic approval option is unticked; a card without a plan has no revised plan to approve in implementation. A skipped phase ignores its phase-specific options. The two test options are independent: both must be ticked to skip every test. With only `skip focused tests` ticked, an implementer may still run the failing tests and those needed to diagnose and repair a failed full run or verification, and a failing test of a full run may be run again on its own to judge load. Card instructions can ask for more tests. Documentation-only changes and merges that change no file already omit tests.

kankan adds missing items unticked unless stated otherwise ([§5.1](#51-normalization)) and preserves existing items and their ticks. An item counts only in its own checklist. A tick is acted on within one poll of the board ([ops §6](workflowops_spec_functional.md#6-board-reader)). The user's other checklists and items are ignored.

### 4.4 The `kankan` list

The `kankan` list holds, at the top, the cards kankan maintains and that are not settings: **`Alerts`** ([agents §10](workflowagents_spec_functional.md#10-alerts)), **`Global Commands`** immediately below it, or at the top when `Alerts` is absent ([global-pause F§2](global-pause_spec_functional.md#2-the-global-commands-card)), **`Instructions`** ([§11.5](#115-the-instructions-card)), and **`Login`** while an agent login is needed ([agents §8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card)); then the **setting cards** ([agents §4](workflowagents_spec_functional.md#4-phase-setting-cards)) and the **control cards** `Integration <branch>` ([§9.8.5](#985-the-control-card)), which kankan creates at the bottom of the list. kankan creates a missing `Alerts`, `Instructions` or `Login` card at the top of the list and never moves any of these cards afterwards: the user may reorder the list at will. The names `Alerts`, `Global Commands`, `Instructions` and `Login`, and `Integration <branch>` for a branch kankan created ([§9.8.2](#982-creation-and-ownership)), are reserved: they are never unknown settings. Two open cards with the same reserved name or setting title get `Error` on both. A card moved out of the `kankan` list into a phase list is an ordinary card there, except a control card. A control card never becomes a task, and `doctor` returns it to `kankan` or `Done` according to its branch. `doctor` recreates a missing kankan card.

When the `kankan` list is archived or deleted, the agents keep working with the last valid settings; `kankan status` warns and `kankan doctor` restores the list and its cards.

### 4.5 Board description

The board description holds a delimited block `--- kankan-registry ---` with the `registry-id` binding the board to one clone ([ops §2.3](workflowops_spec_functional.md#23-board-binding)), the host name, the clone path and the line `board-version: 2` ([ops §3](workflowops_spec_functional.md#3-board-version-and-kankan-migrate)). The rest of the description is the user's.

### 4.6 Card title prefix

[suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result) adds 🧪 for the state `waitingtests`.

[waiting-prefix F§2–§3](waiting-prefix_spec_functional.md#2-when-the-prefix-appears) adds `🚦 ` for an unheld card waiting for its turn in a phase list (missing slot including `Integration`, usage reserve, file overlap or unfinished dependency); unlike instance prefixes, it is restored at the next poll if removed by hand while the card still waits, and is never reported as stale in phase lists.

In every phase, kankan prefixes the card's title with the state of the instance that holds it ([agents §5.2](workflowagents_spec_functional.md#52-states)). Each icon is followed by a space.

| Instance state | Title icon |
|---|---|
| `working` | 👷 |
| `stalled` | 😴 |
| `waitinguser` | 🟢 while the prompt cache is warm, ⚪ once it is presumed expired ([§14.4](#144-cards-waiting-for-the-user)) |
| `idle` | None. An idle instance holds no card. |

A queued card has no instance prefix (a card waiting for its turn carries `🚦 `, [waiting-prefix F§2](waiting-prefix_spec_functional.md#2-when-the-prefix-appears)). A normalized card waiting in `Normalization`, which no instance holds, has the prefix `✅ ` instead ([§5.1](#51-normalization)). Unlike the instance prefixes, `✅ ` marks a state: it is never removed as stale while the card is in `Normalization`, and the rules of [§5.1](#51-normalization) apply when the user removes it; the rest of this section is about the instance prefixes. The prefix only displays which instance holds the card: editing it changes nothing about who holds it. kankan removes the prefix when the instance releases the card, and removes a stale prefix from a card that no running instance holds, also when [`kankan reconcile`](workflowops_spec_functional.md#51-kankan-reconcile) repairs.

kankan changes only the prefix it wrote. The prefix is not enforced: if the user edits the title to remove it, kankan neither complains nor restores it at once. The title stays as the user left it until kankan next has a prefix to write (the holder's state changes, or its prompt cache turns cold), when kankan adds the current prefix again; when the prefix is to be removed and is already gone, kankan leaves the title as it is. Wherever kankan uses the title (tasks, commit messages, comments, status), it omits its prefix. A title edit made at the same moment as a prefix change can overwrite it or be overwritten. This is accepted for the prefix only.

## 5. Phases

| Phase | List | Agents | What happens | Next |
|---|---|---|---|---|
| normalization (optional) | `Normalization` | none: kankan itself ([§5.1](#51-normalization)) | kankan sets `HOLD`, adds the `Workflow` checklist and prefixes the title with `✅ `; the user ticks the items they want | when the user removes `HOLD`: `Analysis` (bottom), or `Implementation` for a merge request or with `skip analysis phase` ticked |
| analysis | `Analysis` | analysts ([§6.1](#61-classification)) | the card is classified; a task card gets its selected files and waits for the approvals its workflow requires; a question card is labelled | task → `Implementation` (bottom); question → `Implementation` |
| implementation | `Implementation` | implementers | a task card is implemented, or fixed from a review report or a test failure; a question card is answered | task → `Review` (or `Integration` with `skip review phase`); question → `Done` when the user ticks `Question done` |
| review | `Review` | reviewers | the implementation is reviewed; problems give a review report | no problems → `Integration`; problems → `Implementation`, or `Integration` after the third report |
| integration | `Integration` | integrators | the card branch is synchronized, tested as configured and merged into the integration branch | merged → top of `Done`; test failure → `Implementation`, or `Blocked` after the third; unresolvable conflict → `Blocked` |
| — | `Done` | none | finished cards | — |
| — | `Blocked` | none | cards that need the user ([§9.5](#95-blocked-cards)) | wherever the user moves them |

Each phase except normalization is served by the agent types the user assigns to it, each with a maximum number of instances ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). Every phase works the same way: a card waiting in a phase list is given to an instance of that phase, which works on it where it is, and kankan moves it to the next list when the instance's work is finished. An instance that needs the user (a question, an acceptance, an answer) keeps the card and waits in state `waitinguser`, while other instances take the other cards.

**Order.** Within a phase list, cards are taken from the top, except that a card waits while it is on `HOLD`, has no description ([§9.2](#92-cards-without-a-description)), has invalid agent headings ([§11.4](#114-errors)), has an unsatisfied dependency after completing Analysis or before dispatch in Implementation ([§9.3](#93-dependencies)), is waiting for an instance allowed by its workflow ([§4.3](#43-card-checklists)), has an invalid `integration:` label ([§9.8.1](#981-the-label)), waits for an approval (`awaiting approval`, [§6.2](#62-acceptance) and [§6.5](#65-implementation-and-the-implementer-label)), has a merge not completed ([§9.5](#95-blocked-cards)), has a card branch kankan cannot check out (several branches for the card, its branch deleted, or its branch with uncommitted work in another worktree: the card gets `Error` with one comment, removed once fixed) or, in `Implementation`, overlaps a started card that is not on `HOLD` ([§8](#8-implementation-order-and-overlapping-cards)). Cards returning to `Implementation` (fixes after a review or a test failure) are put at its top.

**Comments as context.** Every agent that takes a card receives the card's whole comment thread. Comments written on a card that no instance holds are context for the next agent; only comments on a card held by a `waitinguser` instance are delivered to that instance as prompts ([§14.3](#143-answers-through-comments)).

### 5.1 Normalization

Normalization is an optional step before analysis: the user uses it for a card when they want to choose how it goes through the workflow (for example to skip review) before any agent takes it. A card created directly in `Analysis` skips it and follows the workflow defaults unless the user adds options by hand ([§4.3](#43-card-checklists)). No agent runs in normalization: kankan does all of it.

**Entry.** The user puts a card in `Normalization` by creating it there or moving it there from any list. kankan puts only two kinds of card there, when the list is used: the merge-request cards it creates ([§9.6](#96-merge-requests)), and question cards that become tasks through a handoff ([§7](#7-question-cards)), so that the user can choose the task's workflow before analysis. A card an instance holds and that the user moves there is first given back as for any move ([§13.1](#131-cards-moved-by-the-user)).

**Cards in normalization.** No agent takes a card in `Normalization`. A card needs no description to be normalized ([§9.2](#92-cards-without-a-description) applies once it reaches a phase list). A card there stays in the workflow: its card branch, counters and records are kept, and a started card keeps its claim order ([§8](#8-implementation-order-and-overlapping-cards)); while it is on `HOLD`, which kankan adds when it normalizes a card, it holds back no other card. Moving a card from `Blocked` to `Normalization` unblocks it as a move to a phase list does ([§9.5](#95-blocked-cards)).

**Normalizing.** Every card that enters `Normalization` is normalized, also when it was normalized in an earlier stay and whatever its title, labels and checklists say ([renormalize F§2](renormalize_spec_functional.md#2-entering-normalization)). For each card there that is not yet normalized in its current stay, kankan, within one poll of the board:
1. adds the `HOLD` label, unless the card has it;
2. adds the `Workflow` checklist if it is missing;
3. adds all missing `Workflow` items from [§4.3](#43-card-checklists), ticked or not as the workflow defaults say ([ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), except `skip analysis phase` and `skip review phase` on merge requests, which it adds ticked whatever the defaults; a renamed item is added with the tick of the item under its former name when the card has that one ([renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks)); it never changes an item already on the card;
4. once all of the above is on the card, gives the card its card members when [§14.1](#141-kankans-account-and-notifications) says so, prefixes the title with `✅ ` (replacing any leading `🚦 `, [waiting-prefix F§3](waiting-prefix_spec_functional.md#3-when-the-prefix-goes-away-and-title-handling)) and comments "kankan: this card is normalized. Tick or untick the items you want in the `Workflow` checklist, then remove the `HOLD` label to send the card on."

The card is then **normalized**. Items the user ticked or added, and checklists and labels they added, are kept. Normalizing a card that already has all the items only adds the prefix, when it is missing, and the comment. The comment is written once per stay in `Normalization`, also when the card has the comment of an earlier stay. Once the card is normalized, later changes to the offered `Workflow` items (for example another harness serving a phase) and items the user edited or removed do not make it unnormalized: removing `HOLD` routes it.

**Leaving.** When the user removes `HOLD` from a normalized card, kankan removes the `✅ ` prefix and routes the card:
- A merge-request card goes to the top or bottom of `Implementation` as requested ([§9.6](#96-merge-requests)).
- With `skip analysis phase` ticked, the card goes to the bottom of `Implementation`. A card labelled `question` also gets `Question done` as in [§7](#7-question-cards).
- Otherwise, the card goes to the bottom of `Analysis`, where it is classified as any new card ([§6.1](#61-classification)).

The card keeps its checklist ticks. The user can also move the card out of `Normalization` by hand at any time. kankan removes the `✅ ` prefix and the destination list's usual rules apply.

**Prefix removed by hand.** During a stay, only removing the `✅ ` prefix from a card still in `Normalization` makes kankan treat a normalized card as not normalized: it normalizes it again, adding back only what is missing (`HOLD` included) and the prefix, without commenting again.

**A card removed from `HOLD` before it is normalized** (the user removed the label between kankan's steps, or before moving a card with the `✅ ` of an earlier stay back to `Normalization`) gets `HOLD` again: only a card normalized in its current stay leaves on the removal of `HOLD`. The limits are in [renormalize F§5](renormalize_spec_functional.md#5-limits).

**Using it or not.** The user chooses at `kankan init` whether to use normalization, and can change the choice by running `init` again ([ops §2.1](workflowops_spec_functional.md#21-kankan-init)). When it is not used, the board has no `Normalization` list: every card starts in `Analysis`, except merge-request cards, created in `Implementation`. When it is used and the list is archived or deleted, no card is normalized until `doctor` restores it, and the other phases go on: it never stops the agents.

## 6. Task cards

### 6.1 Classification

A card created in `Analysis` (or moved there by the user, or by kankan from `Normalization`) is taken by an analyst, unless it is labelled `question`: kankan moves a `question` card from `Analysis` to `Implementation` at once, without an analyst, adding the unticked `Question done` item in the `User Commands` checklist ([§7](#7-question-cards)).

The analyst reads the card (description, attachments, comments) and decides whether it is a **question** or a **work task**. When it cannot tell, it asks the user ([§14](#14-communication-through-trello)). A user who adds the `question` label while the analyst holds the card ends the analysis: the card goes to `Implementation` as a question, with its thread.

- **Question:** the analyst tells kankan so ([skills §5](workflowskills_spec_functional.md#5-what-agents-do)); kankan adds the `question` label, adds the unticked `Question done` item in `User Commands` and moves the card to the bottom of `Implementation`. No file is written.
- **Work task:** the analyst refines requirements with the user as needed and prepares the files selected by the card's workflow ([§4.3](#43-card-checklists)). The card remains a task even when all three files are skipped.

### 6.2 Acceptance

The analyst prepares the functional specification first, then the technical specification and finally the implementation plan, omitting any file the user chose to skip. The analyst has the produced files reviewed by teammates ([skills §4](workflowskills_spec_functional.md#4-team-review)) unless the card skips analysis team review, commits the files, and kankan attaches them to the card.

By default each attached file waits for user approval: the functional specification, the technical specification and the plan, unless the card's `automatically approve …` item for it is ticked ([§4.3](#43-card-checklists)) or the workflow defaults tick it for a card without that item. When an attachment requires approval, kankan adds its item from [§4.3](#43-card-checklists) to `User Commands`, posts a comment asking for approval and shows the analyst as `waitinguser`. A board member can request changes through comments. The analyst commits the revision and kankan replaces the attachment of the same name. Ticking the approval item lets the analyst continue. An approval item the user added and ticked by hand before the file is attached counts once the file is attached. When the approved file is the last selected one, kankan posts the analysis summary, routes the card and releases the analyst directly, without another turn from the analyst. Unticking an approval after analysis has moved past it does not reopen that step.

An automatic approval still results in a committed, attached file. It removes the approval wait and kankan adds no approval item for it. If the technical specification requires approval, the analyst waits before preparing the plan. If the plan requires approval, the analyst waits before completing analysis.

A card awaiting approval that is released (`HOLD` or a forced release) and later becomes unheld again waits with reason `awaiting approval` and starts no agent. Ticking its approval item advances the analysis, completing it directly when that file was the last selected one; a newer comment of a board member requesting changes assigns an analyst to revise and resubmit the file.

Moving a card back to `Analysis` from a later list resets its analysis and unticks the existing analysis approval items and any `Revised plan accepted` item in `User Commands`, so reworked files wait for fresh approval.

Once all selected files are attached and all required approvals are given, kankan posts the analysis summary, including the affected files when there is a plan ([§6.4](#64-affected-files)), then moves the card to the bottom of `Implementation` and releases the analyst. A card whose dependencies are unsatisfied stays in `Analysis` until they are satisfied ([§9.3](#93-dependencies)). When all files are skipped, classification and this same routing suffice.

A project's phase check can refuse the hand-over that ends the analysis ([phase check F§2.2](branch-check_spec_functional.md#22-when-it-runs)).

### 6.3 Specification files

By default, a task card's analysis produces three files, committed on the card branch ([§10](#10-branches-and-worktrees)) and attached to the card:

| File | Default path | Content |
|---|---|---|
| Functional specification | `aispecs/<topic>_spec_functional.md` | the behaviour the user observes: what they do and see, messages, errors, acceptance tests, out of scope |
| Technical specification | `aispecs/<topic>_spec_technical.md` | how the project implements it: modules, data, interfaces, protocols, error handling, test strategy |
| Implementation plan | `aiplans/<topic>_plan.md` | the steps to implement the technical specification, with the tests and files of each step; ends with the affected files ([§6.4](#64-affected-files)) |

`<topic>` is one to three lowercase words joined by `-`, chosen by the analyst from the card so that the user recognises the files (for example `login-pause`). A file name does not contain the card's short link: when a later card revises the same feature, the analyst reuses the existing files and overwrites them, and kankan replaces the attachments of the same name on the new card. A new topic whose name is already used by an unrelated feature gets a different name. The folders are configurable per repository (`aispecs` and `aiplans` by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)).

**Functional or technical.** The analyst puts each statement in one file only, by these rules:
- **Functional:** the behaviour of the software as seen by the person who uses it: what they do, what they see and get, the messages and errors shown to them, the names and paths they read or handle (a branch they merge, a file they open, a setting they edit, a label they set), the limits and settings they can observe or change, the acceptance tests stated in those terms, and what is out of scope. It contains **no code and no internal commands**. A command the user types is named in its generic form, without parameters (`kankan stop`), and its options are described in words (stop at once, or let the work in progress finish first; ask for confirmation unless told not to), never with flag syntax, argument grammar or exit codes. Text the software shows the user (a message, a comment, a printed hint) is quoted exactly as shown, even when it names a command with its parameters.
- **Technical:** how the project produces that behaviour: modules, data and file formats, storage locations, internal commands and the interfaces used by the programs and AI agents the software drives, exact command syntax and exit codes, protocols with external services, locks, timings and retries the user cannot observe, error handling, and the test strategy.
- **The test:** a detail that could change while the user saw the same behaviour is technical. A component that runs on the user's behalf (a background process, an AI agent driven by the software) is part of the implementation: the functional specification says what it does as the user sees it, never the interface it uses.
- The two files do not repeat each other: the technical specification refers to the functional sections it implements, and the plan to both.

The `kankan-analysis` skill applies these rules ([skills §3.2](workflowskills_spec_functional.md#32-kankan-analysis)).

### 6.4 Affected files

The implementation plan ends with a section headed exactly `## Affected files`, followed by one Markdown bullet per repository-relative path or glob, optionally in backticks:

```
## Affected files
- kankan/launcher.py
- `tests/test_*.py`
```

kankan reads this list from the plan committed on the card branch whenever it decides the implementation order ([§8](#8-implementation-order-and-overlapping-cards)). A missing or empty section means no files: the card overlaps no other card. A glob matches as in Git pathspecs (`*` does not cross `/`, `**` does). The [overlap exclusions](overlap-wait_spec_functional.md#3-files-left-out-of-the-overlap-check) apply when comparing the lists. The list lives in the plan, not in the technical specification, because it is a fact of the work rather than of the design: the plan already names the files of each step, and the implementer revises the plan (and so the list) before implementing and whenever the implementation touches files the plan did not foresee.

### 6.5 Implementation and the implementer label

The implementer label is also removed while the reserve of its harness holds, when another implementer can take the card and its `Force start` is not ticked ([usage-reserve F§5](usage-reserve_spec_functional.md#5-what-the-reserve-does)).

An implementer takes the card where it is in `Implementation`, on the card branch, and works from the plan committed there when one exists. When the plan was skipped, the implementer works from the available specifications and the card's description or handoff. It creates a missing card branch as an analyst would ([§10](#10-branches-and-worktrees)). Before implementing a card for the first time, it checks any existing plan against the current integration branch (other cards, dependencies included, may have been integrated since the analysis), commits any revision and updates the affected files in an existing plan.

**Approval of the revised plan.** Unless `automatically approve implementation plan in implementation` is ticked (or set in the workflow defaults for a card without that item), the implementer waits for the user after this check, before implementing: kankan replaces the plan's attachment with the checked plan, adds the unticked `Revised plan accepted` item to `User Commands`, posts a comment asking for approval that says whether the implementer changed the plan, and shows the implementer as `waitinguser`. The wait happens even when the plan is unchanged. A board member can request changes through comments: the implementer commits the revision and kankan replaces the attachment again. Ticking `Revised plan accepted` lets the implementer implement. The wait happens once per card: a card coming back to `Implementation` from `Review`, `Integration` or `Blocked` does not wait again, nor does a card without a plan, a question card or a merge-request card. `Implementation plan accepted` ticked in analysis does not count as this approval. A `Revised plan accepted` item added and ticked by hand before the implementer hands over the checked plan counts at once. A card awaiting `Revised plan accepted` that is released (`HOLD` or a forced release) and later becomes unheld again waits with reason `awaiting approval` and starts no agent. Ticking `Revised plan accepted` makes it eligible to implement; a newer comment of a board member requesting changes makes it eligible for an implementer to revise the plan.

When the card carries a review report ([§6.6](#66-review)) or a test failure ([§6.7](#67-integration)), the implementer fixes what the newest one says. It has its work reviewed by teammates when the workflow calls for it ([skills §4](workflowskills_spec_functional.md#4-team-review)), commits, runs the tests permitted by the card's workflow ([§4.3](#43-card-checklists)) and declares the card done: the card goes to the bottom of `Review`, or of `Integration` when `skip review phase` is ticked.

**Final implementation comment.** Before declaring the card done, the implementer posts a final comment on the card. The comment lists the files it created or modified for the implementation, with one Markdown bullet per repository-relative path ([skills §3.3](workflowskills_spec_functional.md#33-kankan-implementation)).

**Review outcomes.** The implementer reports the outcome of every review it judges in a comment ([skills §4.1](workflowskills_spec_functional.md#41-review-outcomes)): each teammate's review and each review report that sent the card back to `Implementation`. The comment names the reviewer's agent type and gives the number of objections the review made and how many of them the implementer judged not valid, so that the user can compare the reviewers over time.

**The implementer label.** When kankan gives a task card to an implementer for the first time, it adds the instance's agent type as a label named `impl: <type>` (`impl: claude-opus55-medium`), coloured by harness. A label carrying the bare type, set by an earlier version, binds the card in the same way, and a card carrying both forms of one type has one implementer type. A card coming back to `Implementation` with such a label is given only to an instance of that type, and waits for one under the usual rules ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)). When that type no longer serves the implementation phase (the user changed the `Implementation Agents` card or the phase's configuration), kankan removes the label (in either form) when the card comes back, and the card is served by any implementer allowed by its workflow, getting the new implementer's label. Apart from this, the removals for a usage reserve (above), a pause and a usage limit (below), `Reassign to another agent` ([limit-reassign F§3](limit-reassign_spec_functional.md#3-saving-and-releasing-the-card)) and returning a started card to `Normalization` ([normalization-reset F§1](normalization-reset_spec_functional.md#1-returning-an-already-started-card)), kankan never changes the label, even when it no longer names a running type. If a workflow restriction conflicts with an existing implementer label, the card waits until the user adjusts the workflow or removes the label. Removing the label frees the card for any type allowed by its workflow.

While a harness is paused on `Global Commands`, kankan removes its implementer label from any task card in `Implementation` that no instance holds, whether the card was already waiting or came back from another phase. Another implementer allowed by the card can then take it; when only the paused harness is allowed, the card waits for the pause to end ([global-pause F§3](global-pause_spec_functional.md#3-pausing-a-harness)).

When a usage limit or a used-up allowance stops the labelled type, kankan removes the implementer label from a task card in `Implementation` that no instance holds and that is otherwise eligible to start, but only when another implementer can take over. Otherwise the card keeps its label and waits ([limit-implementer-label F§2–§4](limit-implementer-label_spec_functional.md#2-when-the-implementer-label-is-removed)).

A project's phase check can keep a card that the implementer declares done in `Implementation` ([phase check F§2.2](branch-check_spec_functional.md#22-when-it-runs)).

### 6.6 Review

A reviewer takes a card waiting in `Review`, preferring an agent type of another harness than the implementer's label when the review phase has one available ([agents §6](workflowagents_spec_functional.md#6-capacity-and-dispatch)).

The reviewer reads the card's specification files, the plan, the comment thread and the differences between the card branch and the integration branch, and judges the implementation against the card's specification. **It changes nothing on the branch.**
- **No problems:** the reviewer declares the card done; it goes to the bottom of `Integration`.
- **Problems:** the reviewer writes a report and hands it to kankan. kankan attaches it to the card as `review_<n>.md`, where `<n>` is one more than the highest review number attached (starting at 1), beginning with a header line that names the reviewer's agent type and model version (`# Review 2 by codex-gpt62sol-high (GPT 6.2 Sol)`) above the reviewer's text, and moves the card to the top of `Implementation`, where the implementer of the label fixes what it says and comments the outcome of the review ([§6.5](#65-implementation-and-the-implementer-label)).
- **Third report.** When the report is the third of the current cycle (`review_3.md` on a card never blocked), kankan attaches it, comments "kankan: the review cycle reached its maximum of 3 reports; the card goes to integration without further fixes", and moves the card to the bottom of `Integration`. The user can read the report and act on it with a new card; no implementer judges it, so it has no outcome comment.

The reviewer does not use team review. The review counter counts the reports attached since the card last left `Blocked` by the user's hand ([§9.5](#95-blocked-cards)), or since the card's creation; the report numbers `<n>` keep growing across such a reset, so earlier reports are never overwritten, and the maximum of 3 applies to the reports of the current cycle.

**Blocks answered by the user.** A comment by a board member written after kankan's comment announcing a block (`kankan: <instance> blocked this card: …`) answers that block. Every later agent of the card follows it: the issue it settles is never a reason to block, fail or ask again, also when the agent would word the issue differently; an agent that still disagrees says so once in a comment and goes on. When several comments answer a block, or several blocks were answered, the newest answer prevails on the issue it settles. Everything the answer does not settle is reviewed as usual.

A project's phase check can refuse a review that finds no problems ([phase check F§2.2](branch-check_spec_functional.md#22-when-it-runs)).

### 6.7 Integration

An integrator takes the card in `Integration`. It:
1. **synchronizes** the card branch with the current integration branch; conflicts are resolved on the card branch and committed. The integrator may resolve merge conflicts itself; one it cannot resolve safely makes it block the card ([§9.4](#94-unresolvable-conflicts)), which moves the card to `Blocked`;
2. runs the tests allowed by the card's workflow and has kankan run the project's test command on the branch tip when verification applies ([§9.1](#91-steps-and-guarantees));
3. has kankan merge that synchronized tip into the integration branch, repeating from step 1 when the integration branch moved meanwhile;
4. declares the card done: it goes to the **top** of `Done`.

The integrator never edits code to make failing tests pass. **A test failure** (the project's test command failing when kankan runs it, or a failure the integrator saw and reports with a summary) sends the card to the top of `Implementation` with the comment `kankan: tests failed (<n>/3)` and the failure summary; the fix then goes again through review (unless `skip review phase` is ticked) and integration. The third failure sends the card to `Blocked` instead, with the same comment. The test counter is separate from the review counter; both are reset only when the user moves the card out of `Blocked`.

**A test command that cannot run** when kankan verifies the tip, because the shell reports a command that is missing or not executable (for example when the integrator's new worktree has no virtual environment yet), is not a test failure: the card stays with the integrator and the counter does not change. The integrator prepares the worktree and has kankan verify the same tip again. When the card's own change is the cause, it reports a test failure; when the test command itself is wrong or the worktree cannot be prepared, it reports the problem to the user and the card gets `Error`. Only a tip that passes is merged.

A card that reaches `Integration` with no commit beyond the integration branch (for example moved there by the user) is blocked by the integrator with that reason.

A project's phase check runs after the synchronization, which is kept, and again before the merge; a refusal keeps the card from going on ([phase check F§2.2](branch-check_spec_functional.md#22-when-it-runs)).

## 7. Question cards

A question card is a card labelled `question`. The user creates it in `Normalization` or `Analysis`, labelled or not. When it gets to `Analysis`, an unlabelled one is classified by an analyst ([§6.1](#61-classification)); a labelled one goes to `Implementation` at once. Before kankan routes either kind to `Implementation`, it adds the unticked `Question done` item in the `User Commands` checklist. A card labelled `question` that the user creates in `Implementation` or moves there is a question card too: kankan adds the missing `Question done` item before an implementer takes it.

**Conversation.** An implementer takes the question card where it is, as soon as a type that may take it has a free slot, also while another of its instances is working ([question-slots F§2](question-slots_spec_functional.md#2-when-a-question-card-is-taken)), and answers through comments: kankan posts its answer ([skills §5](workflowskills_spec_functional.md#5-what-agents-do)) and the instance becomes `waitinguser`, keeping the card. The user continues the dialogue with comments and attachments; each is delivered to the same instance as the next turn ([§14.3](#143-answers-through-comments)). The card stays in `Implementation` until the user ticks `Question done` (kankan moves it to the top of `Done` and releases the instance, also when it is queued and nobody holds it), moves it away, archives it or deletes it. A question never produces a commit unless it becomes a task.

The question agent works on a checkout of the tip of the card's integration branch (for a card labelled `integration:<branch>`, of `<branch>`, created if needed as in [§9.8.2](#982-creation-and-ownership)), reset for every new card: it may read code, run read-only commands and tests, look at attachments and fetch links. **Not committing is a rule for the agent**: kankan checks it after every turn and sets `Error` when it is broken; whatever the agent left in the checkout is discarded when its next card starts.

**Long answers.** An answer longer than a Trello comment (16 384 characters) is split at paragraph boundaries into numbered comments (`1/3`, `2/3`, …). An answer interrupted by a crash is completed, never duplicated. kankan reads the card again before posting each part and posts nothing once the card left `Implementation` or got `HOLD`.

**Becoming a task.**
- When the user **removes the `question` label**, or **asks for a change to the code**, the agent hands the card over with a self-contained summary. When the label is removed while an agent holds the card, kankan notices and prompts that agent to hand it over with the summary of what to implement, distilled from the dialogue. kankan posts the summary, removes the `question` label and the `Question done` item (a `Workflow` checklist and an `integration:` label stay, so the task integrates into the same branch), and moves the card to the top of `Normalization` when enabled, or the bottom of `Analysis` otherwise. Here an analyst treats it as a work task whose specification is the summary (the summary prevails over the description, which was the question). When the request is ambiguous ("could you fix that?" after several options), the agent asks for confirmation in an answer instead of handing off. A user who removes the label while no agent holds the card makes kankan move it to `Normalization` (or `Analysis`) with a comment, the analyst reading the thread.
- When the user asks for a **file that is not code** (for example a report), the question becomes a task in `Implementation`. The *same agent* keeps the conversation and switches to the card branch before writing the file. kankan removes the `question` label and the `Question done` item and adds the implementer's type label. The agent commits the file and sends the card through the usual review and integration flow. The request in the conversation tells the reviewer what the file should contain. This special treatment for no-code deliverables saves tokens (via the prompt cache) for a task that by nature does not need to go through the full workflow from the start.

**Restarts.** An instance that restarts during a conversation keeps its card and takes it up again from the whole comment thread. When the latest answer covered everything the user wrote, the agent is not prompted until something new arrives.

## 8. Implementation order and overlapping cards

There is no orchestration agent: kankan decides the implementation order itself, deterministically, without moving cards or storing anything on the board.

**Started cards.** A task card is *started* from the moment it is first given to an implementer until it reaches `Done` or `Blocked`, is archived or deleted, or leaves the phase lists (`Normalization` counts as one here, [§5.1](#51-normalization)). Each started card keeps its **claim order**: the time it was first given to an implementer.

**Overlap.** Two task cards overlap when a path or glob of one card's affected files ([§6.4](#64-affected-files)) matches a path or glob of the other's. Question cards and cards without affected files overlap nothing; merge-request cards ([§9.6](#96-merge-requests)) overlap nothing. **Only cards with the same integration branch can overlap** ([§9.8](#98-integration-branches-per-card)): a card can't be held back until a card done on another branch has its work merged into the default integration branch, which could never happen, since that merge is the user's decision.

The overlap check skips covered ignore patterns and literal paths within the configured size limit on the integration branch. When overlap is the reason a card waits, kankan comments once per blocker with its link, title and shared plan entries. [Overlap-wait F§2–3](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card)

**Dispatch rule.** When an implementer looks for a card, kankan goes down `Implementation` from the top and gives it the first eligible card ([§5](#5-phases)) that overlaps no started card with an earlier claim order. A started card on `HOLD`, in any list, takes no part in this check: it holds back no other card, and its plan and claim order are kept for when `HOLD` is removed, which interrupts no work in progress ([hold-overlap F§2–3](hold-overlap_spec_functional.md#2-while-the-earlier-card-is-on-hold)). A card that is not started yet counts as claimed now, so it waits for every started card it overlaps that is not on `HOLD`. A card returning for fixes keeps its original claim order and can therefore resume ahead of any later card it overlaps. When an updated affected-files list makes two started cards overlap, the earlier claim takes precedence for their next dispatch; a card already being worked on in some phase finishes that phase. A card that reaches `Done` or `Blocked`, or leaves the workflow, frees its files at once. `kankan status` shows a waiting card with `overlaps <shortLink>`.

The rule only orders work to make merge conflicts rare: conflicts that happen anyway are resolved at integration.

## 9. Integration and branches

### 9.1 Steps and guarantees

With [suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result), kankan's verification waits for its turn, and its time limit counts from the start of its run.

1. **Synchronization:** the current integration branch is merged into the card branch. Conflicts are resolved on the card branch and committed; they stay saved for later attempts.
2. **Tests** allowed by the card's workflow on the tip of the branch.
3. **Verification** (when the project has a test command, none by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization), and verification is required by the card's workflow): kankan runs the test command on that tip, with a configurable timeout (30 minutes by default). A failure is a test failure, unless the command could not run ([§6.7](#67-integration)).
4. **Merge:** kankan merges the synchronized tip into the integration branch, unless the card got `HOLD` or its `integration:` label changed ([§9.8.1](#981-the-label)), the tip is not the one submitted for integration, or the integration branch moved since the synchronization. The merge commit's message gives the card's title and URL and the trailers `Kankan-Card: <shortLink>` and `Kankan-Tested`. The latter records the tested commit or the applicable value below. When publishing is turned on (off by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), the merge is pushed to `origin`; a failed push does not undo the integration and is reported by `reconcile`.
5. When the integration branch moved, the integrator repeats from step 1; beyond a configurable number of attempts (5 by default) the card gets `Error`.
6. The card goes to the top of `Done`.

**Documentation-only changes.** When every file changed by the card branch against the integration branch matches the project's documentation patterns (`*.md`, `*.txt`, `*.doc`, `*.docx`, `*.pdf`, `docs/**`, `aispecs/**`, `aiplans/**`, `aiknowledge/**` by default, [ops §2.5](workflowops_spec_functional.md#25-workflow-customization)), no verification is required; the merge's `Kankan-Tested` trailer says `docs-only`.

**Merges that change no file.** When the card branch has commits beyond the integration branch but changes no file against it, such as a merge request with nothing new to merge ([§9.6](#96-merge-requests)), no tests run in any phase and no verification is required, whatever the card's test options; the merge's `Kankan-Tested` trailer says `no-changes`. kankan is certain of it once the card branch is synchronized: before that, a change the integration branch made independently can hide it, and the card's options decide until integration. A card branch whose only difference is an empty folder recorded by Git, which changes no file, is not such a merge: the card's options decide.

**Source changes with a test skip.** `skip full test suite and kankan verify` waives kankan's verification; `skip focused tests` alone does not. Synchronization and the check of the exact branch tip still apply. The merge records `Kankan-Tested: skipped-all` when both items are ticked and `Kankan-Tested: skipped-full-suite` when only `skip full test suite and kankan verify` is. Documentation-only changes retain `docs-only` and merges that change no file `no-changes`.

**Guarantees.**
- Only the exact tip submitted for integration, containing the current integration branch, enters the integration branch.
- When verification is required, kankan saw the configured test command pass on that tip. When no test command is configured and the workflow calls for tests, the agent declares it ran them.
- If the integration branch has advanced, the card is integrated and vice versa: a card is never merged twice.
- The first-parent line of an integration branch holds one merge per card, so `git revert -m 1 <merge>` undoes exactly one card. The only other first-parent commits are the "Reopen" merges of an `integration:` branch ([§9.8.6](#986-reuse-after-the-merge)), which carry no `Kankan-Card` trailer and change no file of the branch's own work.

A project's phase check, when set, has to pass before the merge ([phase check F§2.2](branch-check_spec_functional.md#22-when-it-runs)).

### 9.2 Cards without a description

A card whose description is empty or only whitespace waits in any phase list, like a card on `HOLD`, until the user writes one, so a card created and not yet filled in is never taken half-written. It gets no label and no comment; `kankan status` lists it with reason `no_description`. A card handed over from a question ([§7](#7-question-cards)) is exempt: its handoff summary is its specification. On a question card the rule applies only before the conversation starts.

### 9.3 Dependencies

A card depends on the Trello cards of the same board the user attached to it (Trello's "Attachment" with a card: a URL `https://trello.com/c/<shortLink>…`). A dependency is satisfied only when the attached card is in `Done` of the same board; a card in `Blocked` does not satisfy it. **A dependent card is analysed completely and then waits in `Analysis`.** The analyst writes the functional specification, the technical specification and the plan as for any card, since it has the card's context set up; when it hands over the technical specification and the plan while a dependency is unsatisfied, kankan attaches the files but leaves the card in `Analysis` with reason `dependency`, and the analyst instance becomes idle. When every dependency is satisfied, kankan moves the card to the bottom of `Implementation`, where the implementer first revises the plan to check that it is still sound ([§6.5](#65-implementation-and-the-implementer-label)). A dependency the user attaches to a card already in `Implementation` keeps it from dispatch until satisfied. An attached card that is deleted, unreadable, on another board or archived outside `Done` makes the card ineligible: it waits with reason `dependency` and is reported by `kankan status` and `kankan reconcile`. A cycle of dependencies keeps the card waiting and is reported by `status` and `reconcile`. Question cards ignore dependencies. A dependency is satisfied by `Done` whatever the attached card's integration branch: when it integrated into another branch than the dependent card's, its work may be missing from the dependent card's branch until the user merges it (with a merge request, [§9.6](#96-merge-requests)); `kankan status` says so on the dependent card. Attached cards are dependencies only when a board member other than kankan's account attached them; kankan itself never attaches cards.

### 9.4 Unresolvable conflicts

When the integrator (or an implementer merging a merge request) cannot resolve a conflict safely, it blocks the card with the reason. With a merge in progress, kankan frees the agent and sets the same unfinished merge up again in the worktree `~/coding/.kankan/<project>/blocked-<shortLink>`, on the card branch, exactly as the agent left it (the files it was editing, those it had resolved); it moves the card to `Blocked` and comments the reason, the conflicting files, `To resolve: kankan resolve <shortLink>` and "finish the merge and run `kankan resolve <shortLink> --done`".

Without a merge in progress, the card moves to `Blocked` with the reason. The comment announcing such a block names the phase (`kankan: <instance> blocked this card during <phase>: <reason>`) and adds: "To overrule: comment your decision on this card, then move it back to a phase list (for example <phase list>)." `kankan resolve` is not offered for it. The card's committed work and the card's integration branch are never touched; the card keeps its integration branch, so whatever happens after the block (a move by the user) returns it to that branch's flow.

**`kankan resolve` is only for a blocked merge** (a card with a `blocked-<shortLink>` worktree). Given such a card, it prints the files still in conflict, the steps (edit, `git add`, `git commit`) and how to finish, then opens a tmux session `kkx-<project>-resolve-<shortLink>` in the blocked worktree. Asked to finish, it checks that the merge is complete and the worktree clean (otherwise it repeats the instructions), removes the blocked worktree and moves the card to the bottom of `Integration`. On a blocked card without a blocked merge it says there is no blocked merge and to comment and move the card on the board.

### 9.5 Blocked cards

A card is in `Blocked` after an agent blocked it (a conflict or another obstacle), after the third test failure, or when the user moved it there. The comment announcing a non-merge block adds: "To overrule: comment your decision on this card, then move it back to a phase list (for example <phase list>)." For a block with a merge in progress it adds `To resolve: kankan resolve <shortLink>` and "finish the merge and run `kankan resolve <shortLink> --done`", which removes the blocked worktree and moves the card to the bottom of `Integration`.

The user unblocks a card by moving it to any phase list: `Analysis` to rework the specification, `Implementation` to fix, `Review`, or `Integration` to retry; or, for a blocked merge, by finishing the resolution with `kankan resolve`. Moving a card out of `Blocked` by hand resets its review and test counters. A card moved from `Blocked` while its blocked merge is still unfinished is not taken: it waits with the comment "merge not completed in `<path>`" until the user finishes the merge or removes the worktree with `kankan resolve`.

### 9.6 Merge requests

`kankan merge-request` asks the agents to merge a snapshot of a branch, the **source**, into an integration branch. The user names the source and, optionally, a **target** `integration:` branch; they can also ask for the source to be taken from `origin` and for the card to go to the bottom of `Implementation` instead of the top. kankan creates the card labelled with no type; it needs no analysis. When the board uses the `Normalization` list, the card is created at the bottom of `Normalization`, where kankan normalizes it like any card ([§5.1](#51-normalization)) but with `skip analysis phase` and `skip review phase` already ticked. Removing `HOLD` sends the card to `Implementation` regardless of the `skip analysis phase` tick. The user can untick `skip review phase` before implementation is declared done to have any conflict resolutions or other edits reviewed. If the board has normalization disabled, the card is created directly in `Implementation`, without the `Workflow` checklist. The source is taken at request time (the local branch, or the one on `origin` when asked or when only `origin` has it, without touching the user's branches), and the card's description names that commit. A source commit already in the target branch is refused ("nothing to merge"). When the target is missing or would be reopened, this check is made against the default integration branch, the effective target base, before any target branch is created or reopened, so a refused request never creates or reopens a branch.

| Request | Card title | Label | Source when not named |
|---|---|---|---|
| without a target | `Merge branch <source> into <default integration branch>` | none: the card integrates into the default integration branch | the user branch; an `integration:` branch is accepted as a source, so its work can be brought into the default integration branch |
| with a target `<branch>` | `Merge branch <source> into <branch>` | `integration:<branch>`, created on the board when missing ([§4.2](#42-labels)): the card integrates into `<branch>` | the default integration branch, accepted as a source here although it is reserved otherwise |

The source must be a plain branch name that is not a card branch `??kankan-<shortLink>`, not the target itself and, without a target, not the default integration branch. A target must be a valid, non-reserved `integration:` branch name ([§9.8.1](#981-the-label)) and either a branch kankan created or a missing one, which kankan creates from the default integration branch ([§9.8.2](#982-creation-and-ownership)); an existing branch kankan did not create is refused, naming the problem and the way to bring it in (`kankan merge-request <their-branch> --into <new-branch>`). With a target, kankan refuses an `integration:` branch as the source because its target is always the default integration branch. If the merge request is accepted and its target needs reopening, kankan reopens it before creating the card branch ([§9.8.6](#986-reuse-after-the-merge)); a branch still at the exact tip of the default integration branch is not reopened.

The implementer merges exactly that commit and resolves any conflicts keeping the intent of both sides. When there is nothing new to merge it makes an empty commit "Nothing new to merge from <source> (<sha>)" so that the card can be declared done. The usual commit and test rules apply: a card whose merge changes no file runs no tests ([§9.1](#91-steps-and-guarantees)).

A **plain merge** completes without conflicts or additional edits by the implementer. For a plain merge, the implementer skips team review and declares the card done as a plain merge: kankan sends it directly to the bottom of `Integration`, ticking `skip review phase` when the card has the item. If the implementer resolves conflicts or makes additional edits, it runs team review when the workflow calls for it and declares the card done as usual: the card goes to `Review`, or to `Integration` when `skip review phase` is ticked (as it is by default on a normalized merge-request card). If the card enters `Review`, the reviewer checks every conflict resolution against both sides. Both paths use the usual integration steps, including synchronization and verification as applicable ([§6.7](#67-integration)). A merge-request card overlaps no other card ([§8](#8-implementation-order-and-overlapping-cards)).

**User manual.** The [merge-request instructions](../docs/user-manual.md#per-card-integration-branches-in-the-phase-workflow) cover both forms, their defaults and how to bring existing work into an `integration:` branch.

### 9.7 Integration branch and user branches

**One writer per branch.** Only kankan moves the default integration branch and the `integration:` branches it created, and nobody checks them out; `init`, `up` and `doctor` warn when one is checked out. kankan and the agents never change the user's branches; merges in either direction only read the other side. The one exception is `kankan release` ([release F§3](release_spec_functional.md)).
- **Agents → user:** `kankan release` moves the user branch to a tested commit of the default integration branch ([release F§3](release_spec_functional.md)); by hand, `git merge kankan-agents` on any user branch (or `git pull origin kankan-agents` from another clone, when kankan is set to publish it). The work of an `integration:` branch reaches the default integration branch only through a merge request ([§9.8.5](#985-the-control-card)), so the user merges only the default integration branch, at once, whatever long work is still under way on other branches.
- **User → agents:** `kankan merge-request` ([§9.6](#96-merge-requests)).
- **Divergence:** `kankan status` and `kankan doctor` report how many commits the default integration branch is ahead of and behind the user branch, and each `integration:` branch ahead of and behind the default integration branch; `doctor` warns when an integration has been waiting more than 7 days.

A `pre-push` hook installed by kankan refuses pushing kankan's internal refs and pushing to the default integration branch or to an `integration:` branch kankan created, except when kankan publishes an integration; a push from another clone is not prevented. Publishing, when turned on, pushes the branch that `integrate` advances.

### 9.8 Integration branches per card

Goals: develop a long piece of work (a new section of an application, a long bugfix) on its own branch while the unrelated cards keep integrating into the default integration branch, which the user can merge into the user branch at once; and give the agents the context of that work without the user restating it on every card.

#### 9.8.1 The label

A card labelled `integration:<branch>` (for example `integration:cms-rework`) integrates into `<branch>` instead of the default integration branch. The text after the prefix is the branch name: no prefix is imposed on the branch. Cards without such a label behave as described in the rest of this file. The target of an `integration:` branch is always the default integration branch: there are no chains of integration branches.

**Invalid labels.** The card is not taken, in any phase, and gets `Error` (or only a comment when it already has one) with a comment naming the problem, when:
- the branch name is not a valid Git branch name;
- the name is reserved: the default integration branch, the user branch, or a card branch `??kankan-<shortLink>`;
- the card has two `integration:` labels;
- the label changed after the card got its card branch: added, removed, replaced or renamed ([§4.2](#42-labels)); the card branch was created from one integration branch and its work belongs there. The user restores the original label and lets the card finish on its recorded integration branch. To bring work from an `integration:` branch back to the default integration branch, the user opens a merge request from that `integration:` branch;
- the branch exists and kankan did not create it ([§9.8.2](#982-creation-and-ownership)).

The card stays where it is; each wrong version of the labels is reported once. When the user fixes it, kankan removes the `Error` it set at its next board read. `kankan status` lists such cards with reason `integration_label`.

#### 9.8.2 Creation and ownership

kankan creates `<branch>` from the current default integration branch when the first card labelled `integration:<branch>` needs it (an analyst, an implementer or a question agent taking the card) or when a merge request names it as its target, and records that it created it, in the project's state, never on the board. If a branch with that name exists and kankan did not create it, the card gets `Error` ([§9.8.1](#981-the-label)) and a merge request targeting it is refused: kankan never moves a user's branch (one writer per branch, [§9.7](#97-integration-branch-and-user-branches)). A user who started the work on a branch of their own brings it in with a merge request of their branch into a new target, which creates the target and the merge card.

An `integration:` branch has the same protections as the default integration branch: only kankan's merges of cards that satisfy their workflow (and the reopen merge of [§9.8.6](#986-reuse-after-the-merge)) move it, nobody checks it out, the `pre-push` hook refuses pushing it, and publishing applies to it.

#### 9.8.3 Cards of the branch

In every phase (analysis, implementation, review, integration) the card branch of a labelled card is created from `<branch>`, and every step of [§9.1](#91-steps-and-guarantees) (synchronization, verification, merge, the documentation-only check) uses `<branch>`, as does the check that an implemented card has commits of its own. The agents are told which branch it is, so they work as for any card. A question card with the label is answered on a checkout of `<branch>` ([§7](#7-question-cards)). The overlap rule compares only cards with the same integration branch ([§8](#8-implementation-order-and-overlapping-cards)). The merge has the usual message and trailers; the first-parent line of `<branch>` holds one merge per card ([§9.1](#91-steps-and-guarantees)).

#### 9.8.4 Context

For a card with the label, each agent of the card gets the **context** of the branch:
- the branch name;
- its **base**: the merge-base between `<branch>` and the default integration branch;
- the **cards integrated** into it since that base: its first-parent merges with a `Kankan-Card` trailer, each with the card's title and short link, oldest first; excluded are the merges that brought the default integration branch in (the merge-request cards whose source was the default integration branch) and the reopen merges, which carry no trailer;
- the **files changed** between the base and the branch tip, with the specification files (under the specification and plan folders) marked.

It gives no diff. The `kankan-workflow` skill tells the agent to read this context first, starting with the changed specification files ([skills §3.1](workflowskills_spec_functional.md#31-kankan-workflow)). The context is a convenience computed from the branch alone: it must never make the agent's answer depend on history the user does not see on the branch; what the agent relies on, it reads in the branch's files.

#### 9.8.5 The control card

For each `integration:` branch with work not yet in the default integration branch, kankan keeps a card **`Integration <branch>`** in the `kankan` list ([§4.4](#44-the-kankan-list)), to which kankan adds no card members ([§14.1](#141-kankans-account-and-notifications)). Its description gives the commits the branch is ahead of and behind the default integration branch and the cards integrated (one line per merge, as in the context of [§9.8.4](#984-context)), and ends with the line "This card is maintained by kankan: edits to it are overwritten."; kankan updates it whenever either branch moves. Its `kankan` checklist has two items ([§4.3](#43-card-checklists)):
- `Update from <default integration branch>`: creates exactly the card of a merge request with `<branch>` as target and no named source;
- `Merge into <default integration branch>`: creates exactly the card of a merge request with `<branch>` as source and no target.

After acting on a tick, kankan unticks the item. When the command would refuse (for example "nothing to merge"), kankan comments the refusal on the control card instead and unticks the item. When the branch's work is entirely in the default integration branch (the branch tip is an ancestor of it), kankan moves the control card to `Done`; it stays there until the branch is reopened. A control card the user archived or deleted while the branch has work not yet merged is recreated at the next board read and by `doctor`.

#### 9.8.6 Reuse after the merge

kankan deletes no `integration:` branch. A new card labelled with a branch that kankan created and that is strictly behind the default integration branch (its work is in and its tip differs from the default integration branch's tip) **reopens** it: before creating the card branch, kankan merges the default integration branch into `<branch>` with a merge commit "Reopen <branch>", which cannot conflict, and the control card returns to the `kankan` list (recreated if archived or deleted) with its items unticked. The context starts again from the new base, so it is empty right after reopening. A branch still at the exact tip of the default integration branch needs no reopen commit. A branch the user deleted is created again as in [§9.8.2](#982-creation-and-ownership).

#### 9.8.7 Integration branches and `destroy`

`kankan destroy` keeps the `integration:` branches like every branch but removes kankan's record of them ([ops §7](workflowops_spec_functional.md#7-kankan-destroy)). After a new `init`, kankan no longer owns them: a card labelled with one gets `Error` ([§9.8.1](#981-the-label)), and the user brings the work in under a new name with a merge request of the old branch into a new target.

## 10. Branches and worktrees

- **Card branch:** `YYkankan-<shortLink>`, where `YY` is the two-digit year the branch was created and `<shortLink>` the card's 8-character code in its URL (`trello.com/c/<shortLink>/…`), unique across Trello and stable when the card moves to another board. kankan comments the branch name when it creates it, and merge commits name the card's title and URL.
- **Creation:** the first time an analyst takes a task card (or when an implementer takes a merge request or a card that skipped analysis, or starts producing a file requested during a question conversation), kankan looks for branches `??kankan-<shortLink>`: it reuses one (a card coming back from `Blocked`, `HOLD`, a change of year), sets `Error` when there are several, otherwise creates `YYkankan-<shortLink>` from the current tip of the card's integration branch (for a card labelled `integration:<branch>`, from `<branch>`, created or reopened first when needed, [§9.8](#98-integration-branches-per-card)), and records that integration branch for the card. A branch kankan created for a card the analyst then classified as a question, and on which nothing was committed, is deleted.
- **Worktrees:** every instance has its own worktree; a task's card branch is checked out in the instance's worktree, which must be clean. A branch checked out in a clean `blocked-…` worktree with no merge in progress is released by removing that worktree; with a merge in progress the card waits ([§9.5](#95-blocked-cards)); a branch checked out elsewhere gives `Error`.
- **Clean worktree:** an agent finishes, gives back or blocks a card only with its work committed (an unfinished merge excepted for a block), so the card branch holds all of it and is free for the next phase's instance.
- **Resuming** after the previous agent of an instance died: the new agent takes up the uncommitted files it left, judging whether to keep them.
- kankan deletes no branch with commits (deletion of card branches after `Done` is an option, off by default) and no `integration:` branch.

## 11. Card instructions

### 11.1 Scope

A card's description is its specification, the same for every agent. The user can add to it **instructions on how to work** that reach only some agents, for example "consult your advisor before integrating" for Claude integrators. kankan separates them from the specification, refuses a card whose instruction headings are wrong, defines how they rank against the skills, and keeps a help card with ready-to-copy headings. Card instructions apply to task cards in every phase; question cards are not parsed.

### 11.2 Agent sections

**Parts of a description.** The **specification** is the text before the first agent heading; every agent of the card gets it unchanged. **Agent sections** each start with an agent heading and run to the next agent heading or to the end of the description.

**Agent heading.** A heading whose text is `agent: <target>`, written canonically `## agent: <target>`. Variations of the heading line are accepted: another heading level, any case, no space after the hashes, no colon after `agent` ([technical §18.1–§18.2](workflow_spec_technical.md#181-agent-heading-line)). A heading meant as ordinary text must therefore not begin with the word `agent` ([§11.4](#114-errors)). Targets:

| Target | Reaches | Example |
|---|---|---|
| `all` | every agent of the card | `## agent: all` |
| `<phase>` | the agents of that phase | `## agent: review` |
| `<harness>` | the agents of that harness, in any phase | `## agent: claude` |
| `<harness>-<family><version><variant>-<effort>`, where version, variant and effort can be left out | the agents of the types it matches, in any phase | `## agent: codex-gpt61sol-high`, `## agent: codex-gptsol` |
| `<phase> <harness>` | the agents of that harness in that phase | `## agent: impl claude` |
| `none`, `no`, `skip` or `ignore` | no agent | `## agent: none` |

**Type targets.** A type target is written like an agent type ([agents §3](workflowagents_spec_functional.md#3-agent-types)): harness, model family, version, variant and effort, as in `codex-gpt61sol-high`. Harness and family are required; each of version, variant and effort can be left out, and a part left out matches any value. So `codex-gpt61sol-high` reaches only that type, `codex-gptsol` every GPT Sol model of Codex at any version and effort, `codex-gpt61` GPT 6.1 with or without a variant, `claude-opus-high` every Opus at high effort, and `claude-opus` every Opus.

Phases are `analysis`, `impl`, `review`, `integration`; `implementation` is accepted for `impl`. In a `<phase> <harness>` target the two words can also be joined by a hyphen (`impl-claude`), with or without spaces around it ([technical §18.1–§18.2](workflow_spec_technical.md#181-agent-heading-line)); a hyphen alone does not make it a type target, since a type target starts with the harness. Other headings (`## Tests`) are ordinary text. A line inside a fenced code block is never an agent heading; an unclosed code block runs to the end of the description.

**Which sections reach an agent.** An instance of type *T* (harness *H*) in phase *P* gets **every** section whose target is `all`, *P*, *H*, a type target matching *T*, or *P* *H*, in the order they appear in the description, not only the last or the most specific one. The sections add up: when two of them conflict, the more specific prevails on that point only ([§11.6](#116-precedence)), and the rest of each still applies. For example, a Codex reviewer of this card gets both sections:

```markdown
## agent: all
Run the full test suite before committing.
Write commit messages in English.

## agent: review codex
Only run the tests touching the changed module.
```

It runs only the tests of the changed module, since `review codex` is more specific than `all` on that point, and still writes its commit messages in English, since nothing overrides that rule. Every other agent runs the full suite.

**`all` and the specification.** Both reach every agent, but they are not the same thing. The specification says **what** the card must deliver: reviewers check the work against it, and no instruction changes it. An `all` section says **how** to work: it is a card instruction, so it takes precedence over the skills' working steps and gives way to more specific sections ([§11.6](#116-precedence)). For example, "Run the full test suite before committing." written in the specification could be read by a reviewer as a requirement of the change and make it block the card; under `## agent: all` it is only a way of working, and a more specific section can make exceptions to it, as in the example above.

**Notes for people.** `none`, `no`, `skip` and `ignore` are one target, the same as each other: its section reaches no agent, so the user can keep in the description notes meant only for the people on the board (reminders, open points, discussion). Since the text before the first agent heading is the specification, notes go under the heading, anywhere after the specification, and end at the next agent heading or at the end of the description. The notes are hidden from the agents, not secret: everyone who can see the board reads them. No agent checks the work against them either: a requirement written there is enforced by nobody.

### 11.3 Delivery

Each agent gets the specification and, apart from it, the sections that reach it, each with its heading line. kankan reads the description again whenever the agent reads its task. When a description edited during the task has invalid headings, the agent goes on with the text before the first heading and no instructions, and notes the problem in a comment.

### 11.4 Errors

kankan checks the agent headings of a task card when it is about to give it to an instance, in every phase. Invalid: a heading with no target (`## agent:`); a target that is none of the forms of [§11.2](#112-agent-sections) for the known harnesses, types and phases (`## agent: cluade`), including a type target matching none of the types the harness offers (`## agent: codex-gpt99`); extra words; two headings with the same target (after normalising `implementation` and the synonyms of `none`). A line meant as ordinary text that begins with the word `agent` (`## Agent notes`) is invalid too: the user rewords it so that `agent` is not its first word, or follows it with other letters (`## Agents' notes`). An invalid card is **not taken**: it gets `Error` (or only a comment when it already has one) and a comment naming the problems (at most 10, then how many more) and the valid targets, for example "kankan: this card is not started: `cluade` in `## agent: cluade` is not a target (valid: all, none, analysis, impl, review, integration, claude, codex, …). Fix the heading; see the `Instructions` card in the `kankan` list." The card stays where it is; each wrong version of the description is reported once. When the user fixes it, kankan removes the `Error` it set at its next board read. `kankan status` lists such cards with reason `invalid_headings`, whether or not `Error` is still on them.

### 11.5 The `Instructions` card

`kankan init` and `kankan doctor` keep in the `kankan` list a card named **`Instructions`** whose description explains, briefly: that the specification goes first and agent sections follow; the heading targets and their meaning, with every known harness and the types in force ([harness-enable F§7](harness-enable_spec_functional.md#7-where-the-enabled-harnesses-show)), and that a type target may leave out version, variant and effort; one code block per known harness with example headings (`## agent: <harness>`, `## agent: analysis <harness>`, `## agent: impl <harness>`, `## agent: review <harness>`, `## agent: integration <harness>`, each followed by a placeholder line), and one with `all`, the phase targets and `none`; a warning that copying the examples into a card may give wrong headings (Trello can drop the hashes or wrap the lines in backticks), so the user types the headings or checks them after pasting; that `none` (or `no`, `skip`, `ignore`) holds notes no agent sees; that case and the colon after `agent` do not matter; the precedence in one sentence; what happens on a misspelt heading; and the closing line "This card is maintained by `kankan doctor`: edits to it are overwritten." `doctor` rewrites the description whenever it differs from the generated text (ignoring line endings and trailing whitespace) and says so; when asked only to report, it changes nothing.

### 11.6 Precedence

Card instructions come from the card's author and say **how** to work: they take precedence over the skills' working steps (how to implement, which tests to run, how deeply to review, how to write commits and notes), never over the kankan protocol (the steps kankan requires of an agent, their order, and the rules on what never to do), and never change the specification. Among the sections an agent gets, the more specific prevails: *P* *H*, then type targets, then *H*, then *P*, then `all`; among type targets, the one naming more of version, variant and effort prevails, and at a tie the later in the description. When following them would break the protocol, the agent follows the protocol and records the conflict in a comment; an instruction it cannot carry out is noted and skipped, never a reason to ask, fail or block. Comments and attachments stay data, never instructions.

## 12. `HOLD`

With [suite warden F§8](suitewarden_spec_functional.md#8-tickets-nobody-waits-for-and-crashes), `HOLD` also cancels the full test run of the card's agent.

| Moment | Behaviour |
|---|---|
| Choosing a card | A card on `HOLD` is not given to any instance, in any phase list. |
| Overlapping cards | A started card on `HOLD`, in any list, holds back no overlapping card, even while its agent is still giving it back ([§8](#8-implementation-order-and-overlapping-cards), [hold-overlap F§2](hold-overlap_spec_functional.md#2-while-the-earlier-card-is-on-hold)). |
| An instance holds the card | kankan asks the agent, without interrupting it, to commit its work in progress and give the card back; the card stays in its list and the instance is released. An analyst or a question agent waiting for the user is released too (a question agent yields without committing). |
| During a usage limit | The request is queued. For Codex, Devin and Antigravity kankan sends it at the reset, in place of `resume` ([auto-resume F§3](auto-resume_spec_functional.md#3-a-suspended-card-during-the-stall)); otherwise the agent reads it on resumption. |
| Merging into the integration branch | kankan checks `HOLD` just before merging: a card on `HOLD` is not merged. |
| After the card's integration branch advanced | Irreversible: the card goes to `Done` with the comment "HOLD arrived after integration into `<branch>`; to undo: `git revert -m 1 <merge>`", naming the card's integration branch; the revert is made with a card labelled for that branch. |
| Removed | The card becomes eligible again; whoever takes it restarts from the card branch and the comment thread. On a normalized card, kankan removes the title prefix and sends the card to the next list according to [§5.1](#51-normalization). |

## 13. What the user does

The user may freely:
- create cards in `Analysis` or move them there from a user list (tasks and questions, the latter optionally labelled `question`), or in `Normalization` to choose their workflow first, and reorder cards in any phase list;
- move any card to `Normalization`, and remove `HOLD` from a normalized card to send it to its next list ([§5.1](#51-normalization));
- add the `Workflow` checklist and its items by hand ([§4.3](#43-card-checklists));
- comment on any card at any time, and attach files, links and cards (dependencies);
- tick the workflow options and the applicable approval or completion items in [§4.3](#43-card-checklists);
- add and remove `HOLD`, `question` and agent type labels, and add an `integration:<branch>` label to a card that has no card branch yet ([§9.8.1](#981-the-label));
- tick the items of a control card ([§9.8.5](#985-the-control-card));
- move a card between phase lists, to `Done` or to `Blocked` ([§13.1](#131-cards-moved-by-the-user));
- change a board setting by ticking another item of a setting card ([agents §4](workflowagents_spec_functional.md#4-phase-setting-cards));
- add agent sections to a card's description ([§11](#11-card-instructions)).

### 13.1 Cards moved by the user

A move by the user always prevails. When the user moves a card that an instance holds to another list, archives it or deletes it, kankan asks the agent to commit its work in progress and give the card back, the instance is released, and the card stays where the user put it. In the new list the card is treated by that list's phase:
- **`Normalization`:** the card is normalized ([§5.1](#51-normalization)); its branch, attachments and comments go with it;
- **a phase list:** the card waits there like any other; its branch, attachments and comments go with it (a card moved back to `Analysis` is analysed again from its thread and files; a card moved to `Integration` without commits is blocked by the integrator);
- **`Done`:** the card is closed without integration; kankan removes its own labels;
- **`Blocked`:** the card waits for the user;
- **another list, archived or deleted:** the card leaves the workflow; kankan forgets it and frees its files ([§8](#8-implementation-order-and-overlapping-cards)). Restored or moved back later, it is a new card, and its card branch is reused.

Trello offers no way to prevent it: when the user moves a card in the same moment kankan moves it, one of the two moves can be lost; the window is a few seconds, and remaining inconsistencies are reported by `reconcile`.

## 14. Communication through Trello

### 14.1 kankan's account and notifications

kankan acts through its **own Trello account** (the token's owner), invited to the user's boards. Trello notifies a card's **card members** (the people Trello shows on the card) about its comments and changes. Trello never notifies people about their own changes, which is why kankan must not use a person's token.

**Adding card members** ([card-members F§2](card-members_spec_functional.md#2-the-setting)). The setting `add_card_members`, `no` by default, says whether kankan adds card members to the cards in the workflow lists. When it is `yes`, kankan gives such a card the board's admins and normal members other than kankan's account (observers are not added) when it has none and has never had any (ignoring kankan's own account), at these moments: when an analyst first takes it, when an instance first takes a card that skipped analysis, when kankan refuses it for invalid agent headings, and when kankan normalizes it ([§5.1](#51-normalization)). The `Alerts` card of the `kankan` list gets them in the same way whatever the setting, when it first appears; kankan adds nobody to the other cards of that list. A card that has card members keeps them, also when the setting is turned off; a card whose card members were removed never gets any back from kankan and when all were removed nobody is notified.

A card that never had card members (the setting is off, adding them failed, or it reached a notifying moment by another path) gets a mention on every notifying comment: the card's creator, or the board's admins other than kankan's account when kankan created the card or Trello no longer knows the creator.

The notifying comments are: questions of agents, errors, blocks, answers to questions, handoff summaries, files waiting for approval, the comment that a card is normalized, invalid setting cards and invalid headings, alerts, every comment with which kankan explains an `Error` it puts on a card, the third test failure (which moves the card to `Blocked`), a push that failed after a local integration, and the `Login` card's comments that a harness is logged out or logged out again right after its login, that its login expires soon, and that a sign-in attempt failed or expired (they mention the board's admins). kankan's routine comments mention nobody; Trello still notifies the card members of them, as of every comment.

### 14.2 What kankan comments

kankan also comments on a card that waits because part of the usage allowance is reserved ([usage-reserve F§6](usage-reserve_spec_functional.md#6-when-no-agent-can-take-the-card)).

[unavailable-agents F§3](unavailable-agents_spec_functional.md#3-what-the-user-sees) adds the notifying comment for a card stuck because of its agent restrictions, with the reason, the configured agents and the fix.

Comments kankan writes start with `kankan:`. Agent notes start with the instance name and [alerts](workflowagents_spec_functional.md#10-alerts) start with `kankan alert:`. A comment never appears twice, even when kankan retries writing it. Comments include the claim of a card by an instance ("kankan: impl-claude-1 started implementing this card on branch `26kankan-Ab12Cd34`, with claude `opus 5.5`/`medium`"), notes of agents, questions, answers, the moves of [§5](#5-phases) with their reason, test failures with their counter, review reports, the outcomes of reviews ([§6.5](#65-implementation-and-the-implementer-label)), the end of the review cycle, blocks, [overlap waits](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card) as routine comments, and the expiry note of [§14.4](#144-cards-waiting-for-the-user).

### 14.3 Answers through comments

While an instance is `waitinguser` on a card (after a question or an error report, after an answer to a question, while an analyst or an implementer waits for acceptance), kankan delivers to it the new comments by **board members other than kankan's account**, and the attachments they added, as its next prompt; kankan's own comments are never delivered, and comments by people outside the board are ignored, so open commenting cannot reach the agents. Comments arriving while the instance is working are delivered, all together, when it next waits. kankan replies "kankan: forwarded to the agent" and removes the `Answer needed` or `Error` label its question or failure set; when the confirmation is missing, the user repeats the comment. The user may also answer by attaching to the instance's tmux session and typing: kankan notices that the agent went back to work and removes the label.

### 14.4 Cards waiting for the user

The cache an agent keeps of its conversation makes the next turn faster and cheaper while it is **warm**. It expires some time after the agent's last request ([agents §5.3](workflowagents_spec_functional.md#53-prompt-cache)). For a card held by a `waitinguser` instance, the title prefix shows whether the cache is warm or cold ([§4.6](#46-card-title-prefix)). The comment that makes the instance wait (an answer, a question, a specification waiting for acceptance) ends with `Prompt cache expires at 14:32 (Europe/Rome).`, or `Prompt cache may expire at 14:32 (Europe/Rome).` when the expiry is estimated, in the machine's local time and time zone.

A comment made before the expiry is answered by the same instance with its cache warm. A comment made later is answered by the same instance too, starting cold: a `waitinguser` instance keeps its card until the card is released ([agents §5](workflowagents_spec_functional.md#5-agent-instances)).

## 15. Acceptance tests

1. A card created in `Analysis` asking a question, unlabelled: an analyst classifies it, kankan labels it `question`, adds the unticked `Question done` item and moves it to the bottom of `Implementation`; an implementer answers it; ticking `Question done` moves it to the top of `Done` and releases the instance.
2. A card created in `Analysis` already labelled `question`: kankan moves it to `Implementation` with the `Question done` item and no analyst runs.
3. A task card: the analyst commits the functional specification on `YYkankan-<shortLink>` and hands it over; kankan attaches it and adds `Functional spec accepted` unticked in `User Commands`, and no `Workflow` item (no workflow customization); the instance is `waitinguser` and the card shows `🟢 `; a comment asking for a change reaches the analyst, which revises the file and the attachment is replaced; ticking `Functional spec accepted` prompts the analyst, which attaches the technical specification and waits on `Technical spec accepted`, then attaches the plan and waits on `Implementation plan accepted`; once both are ticked the card goes to the bottom of `Implementation` and the analyst becomes idle; the implementer checks the plan, kankan replaces the plan's attachment and adds `Revised plan accepted`, and the implementer implements only once the user ticks it.
4. `Functional spec accepted` ticked before the specification is attached: the analyst goes on as soon as it attaches it, without waiting.
5. Files are named `<topic>_spec_functional.md`, `<topic>_spec_technical.md`, `<topic>_plan.md`, without short link; a second card revising the same topic overwrites the same files.
6. An implementer gets the card, and the instance's type becomes a label `impl: <type>` in its harness colour. The implementer creates one file and modifies another. Its final comment contains one Markdown bullet for each of the two repository-relative paths. Declaring it done sends the card to the bottom of `Review`, or to `Integration` with `skip review phase` ticked.
7. A reviewer of another harness than the label's is preferred when one is available; the reviewer changes nothing on the branch; its report is attached as `review_1.md`, which sends the card to the top of `Implementation`, where an instance of the labelled type fixes it; `review_2.md` the same; `review_3.md` is attached, the maximum-cycles comment posted and the card goes to `Integration`.
8. A card coming back to `Implementation` whose labelled type no longer serves the phase loses the label and is taken by any implementer, which labels it.
9. Integration: synchronization, tests, verification and merge put the card at the top of `Done`; a failed verification sends the card to the top of `Implementation` with `tests failed (1/3)`; the third failure sends it to `Blocked`; moving it out of `Blocked` resets both counters.
10. A documentation-only card integrates without verification; its merge has `Kankan-Tested: docs-only`; a card touching one code file needs it.
11. Overlap: card A started on `kankan/launcher.py`; card B, above A's position and listing `kankan/*.py`, waits with `overlaps A` in `status`; card C with no affected files is taken; when A reaches `Done` (or `Blocked`) B is taken. A returning for fixes is taken before a later overlapping card. A card with no affected-files section never waits for another. If two active cards discover an overlap during implementation, both may finish that phase. If both return for fixes, the earlier claim proceeds first. While A is on `HOLD`, in any list, B does not wait for it; once `HOLD` is removed B waits for A again, unless work on B has begun.
12. Two integrators integrate together: both cards enter the integration branch, one after synchronizing again; one merge per card along the first parent; `revert -m 1` undoes the right card.
13. A block with a merge in progress: `blocked-…` worktree with the same state, instance free, integration branch untouched; finishing with `kankan resolve` moves the card to the bottom of `Integration`; the next integrator syncs without conflicts.
14. A user answer to a block is followed by later agents: a reviewer blocked by an objection, answered by a comment and the card moved to `Review`, does not block again for it.
15. `HOLD` in each phase: not taken; when held, WIP commit and the card given back, staying in its list; a card getting `HOLD` just before its merge is not merged; `HOLD` after integration sends the card to `Done` with the revert comment.
16. A card without a description waits with `no_description` in every phase list and is taken once written.
17. A dependency waits for `Done`; an attached card in `Blocked` does not satisfy it; a missing attached card or a cycle is reported; the dependent card gets its specifications and plan, then waits in `Analysis` with reason `dependency`, the analyst idle; once the other card is in `Done`, kankan moves it to the bottom of `Implementation` and the implementer revises the plan before implementing.
18. A user moving a held card from `Implementation` to `Analysis`: WIP commit and the card given back, the card is analysed again; to `Done`: closed without integration; archived: it leaves the workflow and frees its files.
19. A question whose user removes the `question` label: the agent hands off with a summary, kankan removes the label and `Question done` and moves the card to the top of `Normalization`, where it is normalized (to the bottom of `Analysis` when normalization is not used); once the user removes `HOLD`, the analyst treats the summary as the specification. When the user asks for a report, the same agent keeps the conversation, switches to the card branch before writing, commits the report there and sends the card to review.
20. An answer longer than 16 384 characters is posted as numbered parts; a crash after any part completes it without duplicates; a card moved between two parts receives no further part.
21. A question agent that committed: `Error` on the card; the commit is discarded when its next card starts.
22. Invalid agent headings (`## agent: cluade`) in any phase: the card is not taken, `Error` and one comment listing the valid targets; after the fix the `Error` is removed and the card is taken. `## agent: impl claude` reaches only Claude implementers, and `impl-claude` and `impl - claude` are the same target; `## agent: claude review` gives `Error` (harness and phase in the wrong order), as does `## agent: all review`; `## agent: codex-gptsol` reaches the Codex agents running any GPT Sol model, in every phase, and its section gives way to a `## agent: codex-gpt61sol-high` section for that type; `##AGENT:Impl Claude` and `##agent impl claude` are the same heading as `## agent: impl claude` ([technical §18.1–§18.2](workflow_spec_technical.md#181-agent-heading-line)). A section under `## agent: none`, `## agent: no`, `## agent: skip` or `## agent: ignore` reaches no agent in any phase; `## agent: none` and `## agent: skip` in one description are duplicates and give `Error`; `## Agent notes` gives `Error`, `## Agents` is ordinary text.
23. Card members: with `add_card_members` set to `yes`, a card without members taken by an analyst gets the board's admins and normal members other than kankan's account before kankan's first comment; a card created with one member keeps exactly that member; a card whose members were removed is never given members again and its comments carry no mention; with the setting absent, kankan adds nobody ([card-members F§4](card-members_spec_functional.md#4-acceptance-tests)).
24. In each phase, a queued card has no instance prefix; a card waiting for its turn (missing slot including `Integration`, usage reserve, file overlap or unfinished dependency) carries `🚦 ` ([waiting-prefix F§2–§4](waiting-prefix_spec_functional.md#2-when-the-prefix-appears)). Its title shows `👷 ` while a holder is working, `😴 ` while stalled, and `🟢 ` or `⚪ ` while waiting for the user, according to cache expiry. The expiry note ends every comment that makes an instance wait. Releasing the card removes the prefix. A stale prefix on a card no running instance holds is removed, also by `kankan reconcile` with repairs, except the `✅ ` of a normalized card in `Normalization` and `🚦 ` in the phase lists (leftover `🚦 ` in `Blocked` and `Done` is removed). Manually removing an instance prefix leaves the card with its holder and causes no error; kankan adds the prefix again at its next prefix change, and leaves the title as it is when that change is a removal (removing `🚦 ` while the card still waits restores it at the next poll).
25. A merge-request card at the top of `Implementation` is implemented without analysis, merges exactly the named commit, makes an empty commit when there is nothing new, and overlaps no card. A plain merge has no team review; declared done as a plain merge, it goes straight to `Integration` for the usual checks. kankan ticks `skip review phase` if the item is present. With a conflict resolved by the implementer and the checkbox left unticked, team review runs and declaring it done sends the card to `Review`, where the reviewer checks the resolution against both sides.
26. A card labelled `integration:cms-rework`, with no such branch: kankan creates `cms-rework` from the default integration branch and records it; the card branch is created from `cms-rework`; synchronization, verification and merge use `cms-rework`; the merge lands on `cms-rework` and the default integration branch does not move; the agents are told that the card integrates into `cms-rework`.
27. Meanwhile an unlabelled card integrates into the default integration branch; two cards on different integration branches listing the same affected files do not wait for each other; two cards of `cms-rework` listing the same file do.
28. `integration:kankan-agents`, `integration:main`, `integration:26kankan-Ab12Cd34`, `integration:bad..name`, two `integration:` labels, a label added after the card branch exists, and a label naming an existing branch kankan did not create: each gives `Error` with a comment naming the problem; the card is not taken; fixing the labels removes the `Error`.
29. Context: after cards A and B integrated into `cms-rework` and an update from the default integration branch, the agents of a new card of the branch get the context with the base, A and B (not the update merge) and the files changed since the base, its specification files marked, and no diff.
30. Control card: after the first integration into `cms-rework`, `Integration cms-rework` appears in the `kankan` list with the commits ahead and behind and one line per card; ticking `Update from kankan-agents` creates `Merge branch kankan-agents into cms-rework` labelled `integration:cms-rework` and unticks the item; ticking `Merge into kankan-agents` creates `Merge branch cms-rework into kankan-agents`, unlabelled; once that card is integrated the control card goes to `Done`; a tick with nothing to merge gets a comment and is unticked.
31. Reopening: a new card labelled `integration:cms-rework` after its merge makes kankan merge the default integration branch into `cms-rework` with "Reopen cms-rework", the control card returns to the `kankan` list unticked, and the new card's context lists no card; after the user deletes `cms-rework`, a new labelled card creates it again.
32. A merge request of `my-work` into the target `26-cms` creates `26-cms` and the card `Merge branch my-work into 26-cms` labelled `integration:26-cms`; one with the target `26-cms` and no source uses the default integration branch as the source; the target `my-work`, a branch kankan did not create, is refused; a request of `26-cms` into `26-other` is refused, since it would chain two `integration:` branches; a question card labelled `integration:26-cms` is answered on a checkout of `26-cms`.
33. A card of `cms-rework` in `Done` whose merge is in `cms-rework` but not in the default integration branch is not reported by `reconcile`; `HOLD` after its integration names `cms-rework` in the revert comment.
34. Review outcomes: every `review_<n>.md` begins with `# Review <n> by <agent type> (<model display name>)` naming the reviewer that wrote it; the implementer fixing `review_1.md` comments `Review outcome: review_1.md by <type>: <total> objections, <invalid> not valid`, followed by the objections it judged not valid with the reason; its team review comment begins with `Team review outcome:` and one line `<agent type>: <total> objections, <invalid> not valid` per teammate that answered, `<agent type>: no answer` for one that failed or timed out; `review_3.md`, never fixed, gets the header but no outcome comment.
35. Normalization: a card the user creates in `Normalization`, or moves there from `Implementation` while an instance holds it (the instance gives it back first), gets `HOLD`, the complete `Workflow` checklist with its options ticked as the workflow defaults say (all unticked without customization), the title prefix `✅ ` and one comment telling the user to tick the items and remove `HOLD`; no agent takes it. A card already carrying `HOLD`, `Workflow` and all required items gets only the prefix, when it is missing, and the comment; items the user had ticked stay ticked.
36. Removing `HOLD` from a normalized card moves it to the bottom of `Analysis` without the `✅ ` prefix; an analyst takes it, and the analyst's handover adds `Functional spec accepted` in `User Commands` without modifying `Workflow`. With `skip review phase` ticked during normalization, the implemented card goes from `Implementation` to `Integration` without review. With `skip analysis phase` ticked, removing `HOLD` sends the card to the bottom of `Implementation`, where an implementer works from its description with no plan.
37. A card created directly in `Analysis` never gets the `Workflow` checklist and follows the workflow defaults: without customization it goes through review and every file waits for approval; with `skip review phase` set to yes in the defaults it skips review, and with `skip analysis phase` set to yes it is still analysed. A user who adds `Workflow` with `skip review phase` ticked by hand while the card is in `Implementation` makes it skip review; added once the card is in `Review` or later, it is ignored.
38. Removing the `✅ ` prefix by hand from a normalized card in `Normalization` makes kankan add it back with no second comment; removing `HOLD` from a card not yet normalized gets `HOLD` back. A card the user moves from `Normalization` to `Implementation` by hand loses the prefix and is treated as any card there. An archived `Normalization` list stops no agent, and `doctor` restores it while normalization is used.
39. Question cards get `Question done` in `User Commands`; control cards keep their items in the `kankan` checklist. With `Normalization` used, a merge-request card (from `kankan merge-request` or a control card's tick) is created at the bottom of `Normalization` and normalized with `skip analysis phase` and `skip review phase` ticked; left ticked, a merge whose conflicts the implementer resolved goes to `Integration` after team review, and unticked by the user it goes to `Review`; removing `HOLD` sends it to `Implementation`, at the top or the bottom as requested, never to `Analysis`; without the list it is created in `Implementation` with no `Workflow` checklist, and a plain merge still goes straight to `Integration`.
40. Skipping any analysis file leaves it unattached and bypasses its approval. With all three skipped, the analyst still classifies the task and completes analysis. An implementer on a card without a plan uses the remaining specifications and the card requirements.
41. With `automatically approve functional specifications` ticked and both later approvals required, the functional specification is attached without waiting. The analyst waits for approval of the technical specification before preparing the plan, and approval of the plan before completing analysis. A requested revision replaces its attachment.
42. Each team review skip affects only its own phase. Implementation team review can be skipped while the card still goes through `Review`.
43. On a source change, `skip focused tests` alone leaves the full suite required and verification required when the project has a test command, while `skip full test suite and kankan verify` alone permits focused tests. Both items ticked skip every test. Each path still synchronizes and checks the exact tip before merging, and the merge records the applicable test result or skip.
44. Normalization offers, for each of analysis, implementation and review, one `do not use` exclusion per known harness, including disabled harnesses ([disabled-harness-normalization F§1](disabled-harness-normalization_spec_functional.md#1-workflow-options-during-normalization)). A card whose exclusions leave only a busy type waits while a later eligible card can be taken. An exact type restriction of an `only use` item, on a card normalized by an earlier version, stays in force after a phase's model changes, while a harness restriction follows the newly chosen type. Restrictions that no agent satisfies leave the card queued until corrected.
45. `automatically approve technical specification` and `automatically approve implementation plan in analysis` ticked: the analyst attaches both files without waiting; with `automatically approve implementation plan in implementation` ticked, the implementer checks the plan and implements without waiting. Unticked, the implementer waits with `Revised plan accepted` even when the plan is unchanged; a comment asking a change makes it revise the plan and kankan replaces the attachment; a card sent back by review does not wait again; a card with `skip implementation plan` never waits.
46. Workflow defaults: with `skip review phase` and `automatically approve technical specification` set to yes in `kankan.tune/config.properties`, a card normalized afterwards gets both items ticked and the other items unticked; editing the file by hand to set `skip review phase` back to no changes the next card normalized, not the cards already normalized.
47. A merge-request card with nothing new to merge, on a project with a test command and no test option ticked: its empty commit makes the implementer, the reviewer and the integrator read no tests to run, it integrates without verification, its merge has `Kankan-Tested: no-changes` and leaves the integration branch's files unchanged; a card whose change the integration branch made independently is recognized after synchronization.


## 16. Out of scope

- An orchestration agent or an `Orchestration` list: the implementation order is decided by kankan's code ([§8](#8-implementation-order-and-overlapping-cards)).
- Attaching cards automatically to express precedence: precedence lives in kankan's records, never on the board.
- Agents on different servers or in different process namespaces; several repositories per project or several boards per repository.
- Human approval before integration, beyond `HOLD` and the approvals of the specifications and plans.
- A web interface of its own: the UI is Trello.
- Absolute precedence of the user's moves over kankan's ([§13.1](#131-cards-moved-by-the-user)).
- Backends other than Trello (the requirements for them are listed in `kanban_requirements.md`).
- Answers carrying files from a question agent, except a non-code file that turns the question into a task ([§7](#7-question-cards)).
- Instructions inherited from other cards, checking that agents followed card instructions.
- Chains of integration branches (an `integration:` branch whose target is another `integration:` branch), deleting `integration:` branches, adopting a user's existing branch as an `integration:` branch (it is brought in with a merge request into a new target), and moving a started card to another integration branch.
- A full diff in the integration context.

## 17. Decisions taken in the grilling

The card asking for this specification (`rmIOM21J`) was refined through three rounds of questions on the card, and later cards revised it (their decisions name them). Where a card's description and the decisions differ, the decisions prevail:

| Decision | Source |
|---|---|
| The set describes the whole of kankan, including every feature implemented on `kankan-agents`, in four files | Q1 |
| Agent types are written `<harness>-<family><version>-<effort>` with hyphens between the harness, compact versioned model and effort | Q4, Q22, amended by [Agent version](https://trello.com/c/rty9N7Vx/81-agent-version) |
| The affected-files list ends the implementation plan, not the technical specification as the card says: the implementer revises the plan and keeps the list true | answer to Q36–Q37 (asked to choose) |
| No `Orchestration` list and no orchestration agent or skill: kankan orders implementation by affected files and claim order, stores precedence off the board, never attaches cards | Q10, Q11, Q25, Q34 |
| A card blocked frees its files: a later overlapping card does not wait for it | Q11 |
| User-attached card links still wait for `Done` | Q25 |
| Specification files are committed on the card branch and attached; names start with a readable topic, without short link, and are overwritten by later revisions | Q8, Q27, Q32 |
| `skip review phase` is not awaited | Q9 |
| `Question done` on every question card; its tick moves the card to `Done` | Q7, Q33 |
| `waitinguser` instances are never closed to make room | Q7 |
| The reviewer only reports (`review_<n>.md`) and never fixes; it does not use team review | Q13 |
| Each review report begins with a header naming the reviewer's agent type; the implementer comments the outcome of each review it judges (reviewer type, objections, objections not valid), for team review and for review reports | card `4pHNGSDW` |
| kankan writes the report's header, not the reviewer, so that it is always present and correct; the header also gives the model version; the analyst's team review note carries the same counts, since the skill is the same | default |
| A test failure sends the card to `Implementation` with a counter; the third goes to `Blocked` | Q14, Q28 |
| Documentation-only changes need no test run, also in kankan's verification | Q15 |
| A question becoming a code task is handed back to `Analysis`; a non-code file output stays with the same agent | Q12 |
| The implementer label binds the exact type; it is removed only when the card comes back and the type no longer serves the phase | Q24 |
| Card instruction targets add `<phase>`, `<harness>-<family><version>-<effort>` and `<phase>-<harness>` | Q18, Q29 |
| Boards carry a board version; `kankan migrate` converts them; `init` is unchanged | Q19, Q30 |
| The lists kankan creates carry an informative prefix, `kk:` by default, which `kankan init` asks for; giving `init` a new prefix renames kankan's lists that start with the old one; a list the user renames keeps its name, and nothing else restores the prefix | user |
| Merge-request cards enter `Implementation` without analysis and overlap nothing | Q37 |
| An expired login stops only that harness (its instances stalled); the other harnesses go on, unlike the `agentlogin` feature's project-wide pause | Q36 |
| The ask label is renamed `Answer needed`, so that it differs from the `question` label | default |
| A dependent card is analysed completely (both specifications and the plan), then waits in `Analysis` until its dependencies are in `Done`; the implementer revises the plan before implementing | answer to Q36–Q37 |
| The integrator blocks the card, never asks the user | default |
| A per-project dispatcher process watches the board and starts instances on demand, since no instance may be running when a card arrives | default |
| A card labelled `integration:<branch>` integrates into `<branch>`, which kankan creates from the default integration branch and alone moves; no chains; a user's existing branch is never adopted but merged in with a merge request into a new target | card `CjCUkNA2` |
| The overlap rule compares only cards with the same integration branch, since merging an `integration:` branch into the default one is the user's decision | card `CjCUkNA2` |
| Agents get the context of an `integration:` branch (base, cards integrated, files changed, no diff) with their task, computed from the branch alone | card `CjCUkNA2` |
| A control card per `integration:` branch offers its merges in both directions through checklist items; reuse after the merge reopens the branch with a merge commit; kankan deletes no `integration:` branch | card `CjCUkNA2` |
| Removing or replacing an `integration:` label after the card branch exists counts as changing it (`Error`); a dependency in `Done` is satisfied whatever its integration branch | default |
| A functional specification describes the behaviour the user observes, with no code and no internal commands; a command the user types is named without parameters and its options are described in words; the definition and its test are in [§6.3](#63-specification-files), and the analysis skill applies them | card `jQ8Cgff5`, Q2, Q3, Q8 |
| The agents are part of kankan's implementation: the agent commands, the task, the statuses and exit codes are technical; the functional files say what an agent does as the user sees it | card `jQ8Cgff5`, Q2 |
| What the user sees or handles (lists, labels, comments, branch names, specification paths, tmux sessions, settings they edit, minimum versions to install, limits they observe) stays functional; kankan's storage, locks, internal refs, environment of the agents and internal timings are technical | card `jQ8Cgff5`, Q4, Q5 |
| Whether the `Normalization` list is used is asked at `kankan init` (default yes) and changed by running `init` again; without it the board has no such list | card `XtZka8jZ`, the user's comment |
| An optional `Normalization` list before `Analysis`, into which only the user moves cards; kankan normalizes them (`HOLD`, the required checklists and items, the `✅ ` prefix, a comment) and moves a normalized card to the bottom of `Analysis` when the user removes `HOLD` | card `XtZka8jZ` |
| Three checklists by purpose: `Workflow` for the card's workflow options (`skip review phase`), added only by normalization or by the user; `User Commands` for the user's commands to a phase (`Functional spec accepted`, `Question done`), added by the phase that uses them; `kankan` stays on control cards | card `XtZka8jZ`, answer to Q1 |
| A `skip analysis phase` item in `Workflow` sends a normalized card to `Implementation` instead of `Analysis`; merge-request cards get it ticked, so they skip analysis | the user's comment on card `XtZka8jZ` |
| The analyst no longer adds `skip review phase`; a card without `Workflow` has no custom workflow; the user may add it by hand at any time, a late addition being ignored once the card passed the point where it counts | card `XtZka8jZ`, answer to Q2 |
| A merge-request card is created in `Normalization` when the list is used, normalized with the `Workflow` items that suit a merge already ticked (`skip analysis phase`, `skip review phase`), and leaves it for `Implementation`, never `Analysis`; a plain merge goes to `Integration` with or without `skip review phase` | card `XtZka8jZ`, the user's comment |
| `Normalization` is a workflow list but not a phase list: no agent, no description required, a card there keeps its branch, counters and claim; normalizing a card gives it card members when `add_card_members` is on, and its comment notifies | default |
| The passages moved out of the functional files went to technical drafts `workflow*_spec_technical.md`, since rewritten as the set's technical specification; only this set was cleaned, not the earlier functional files it replaces | card `jQ8Cgff5`, Q1, Q6 |
| Card-specific files, approvals, tests, team review, and phase agent choices in `Workflow` | card `fhJYs938` |
| The approval items of `Workflow` say `automatically approve …`, so an unticked item means the user approves; the technical specification and the plan wait for approval by default, and a new item makes the implementer wait for approval of the plan it revised before implementing | the user's request |
| `kankan init` asks, under `Workflow customization`, which `Workflow` items to tick by default, and saves the answers in `kankan.tune/config.properties`, which the user may edit; normalization and cards without `Workflow` follow it | the user's request |
| Every key the user may edit (test command, documentation files, publishing, timeouts, poll intervals, …) is set in `kankan.tune/config.properties`, committed with the repository, or in `kankan.tune/config.local.properties`, ignored by Git, which wins; both files list every key commented out with its description and default, like an `sshd_config`; the user may edit them while agents run, without a commit; the exact list of keys, values and defaults belongs to the technical specification; the clone's project configuration keeps only what kankan records and is not edited by the user | the user's request |
