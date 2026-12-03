# kankan — functional specification

**Companion:** [`spec_technical.md`](spec_technical.md) — how kankan implements this behaviour.
**Related documents:** [`kanban_requirements.md`](kanban_requirements.md) (requirements for backends other than Trello); proposals not to be implemented until a need is found are in [`proposals/`](proposals/).
**Language:** everything is in English: this specification, the implementation plans, the code, code comments and the user manual.

**Split rule.** This file describes what users and agents observe: the board, the CLI, the workflow, labels and comments, branches, guarantees and acceptance tests. The technical file describes how: modules, local files, refs, locks, processes, protocols and test strategy.

**Numbering.** Chapters 1–20 share one numbering across both files: a number missing here lives in the other file. Each chapter from 21 on describes one feature and appears in both files under the same number and title; its sections are numbered separately in each file, so a reference to them names the file (functional §21.2, technical §21.2). Chapters 30, 31 and 32 are specified but not implemented: their changes to the other chapters are stated in them and apply only once they are implemented.

## 1. Purpose

kankan lets several AI coding agents (Claude Code and Codex CLI) work in parallel on the same project, taking tasks from a Trello board and handing work to each other: one agent implements a card, an agent of a different type reviews it, integrates it into the integration branch and closes it. The user can also ask questions about the project on Q&A cards, answered through comments by a pool of dedicated agents ([§22](#22-questions-qa), [§29](#29-qa-agent-pool)).

The user creates and orders the cards on Trello, starts the agents and steps in only when an agent asks or when they decide to stop a card. kankan guarantees that two agents never work on the same card and that only reviewed and tested code enters the integration branch, which the user merges into their own branches when they choose.

kankan is meant to become an open source project: it contains no hard-wired references to a specific user's boards, paths or credentials.

## 2. Scope and assumptions

- All agents run **on the same Linux server**, in the same process namespace.
- A **project** is a Git clone in `~/coding/<project>` bound to **one** Trello board. All agents of a project work on worktrees of the same clone and therefore share the same Git ref store. Several projects can coexist on the same server, each with its own state.
- The agents integrate into a dedicated **integration branch**, `kankan-agents` by default (`integration_branch` in the configuration); only kankan moves it and nobody checks it out. Every other branch belongs to the user, except the card branches `??kankan-<shortLink>` ([12.5](#125-integration-branch-and-user-branches)). The user's own main branch is called the *user branch* (`user_branch`, default `main`); kankan never changes it. Configurations written before v1.2 with `main_branch` keep integrating into that branch. Some names keep `main` for compatibility although they refer to the integration branch: the status `main_moved`, the configuration key `push_main` and the field `main` of `kankan task`.
- Agents run in **interactive** mode inside **tmux** sessions, so the user can attach and watch them, and the external tool `airesumer.sh` can resume them after a usage limit.
- tmux sessions survive SSH disconnection. Requirements: `KillUserProcesses=no` in logind (Ubuntu default) and, for automatic start, lingering enabled (`loginctl enable-linger`).
- Trello is reachable via REST with a user API key and token. Trello does **not** offer conditional updates.
- kankan reads the board through one shared reader per project and machine, which keeps the data it read and the time of the read; each read states how old its data may be ([§28](#28-board-reader)).
- Participants cooperate: they change in-progress cards, claims and seats only through kankan.
- Minimum versions: Python 3.10, Git 2.38, tmux 3.2 (`kankan doctor` checks Git and tmux, [15.5](#155-kankan-doctor---no-fix---offline)).

## 4. Glossary

| Term | Meaning |
|---|---|
| **Type** | Agent type: `claude` or `codex`. Determines the adapter ([8.7](spec_technical.md#87-adapters)) and the cross-review rule. |
| **Seat** | Stable identity `<type>-<n>` (e.g. `claude-1`) with three Trello lists and a worktree, or a seat of the Q&A pool (`<type>-qa`, `<type>-qa2`, …) with a worktree and no lists. |
| **Session** | One run of a launcher on a seat, identified by a random token. |
| **Card ref** | `refs/agent-cards/<card-id>`: records a card's phase and holder from the first claim until `Done`, or for a Q&A card its conversation ([§22](#22-questions-qa)). |
| **Phase** | State of the card in its ref: `impl`, `implemented`, `review`, `integrated`, `parked`, and `qa` for a Q&A conversation. |
| **Supervisor** | Minimal process in the tmux pane that starts the launcher and restarts it if it dies. |
| **Launcher** | Process that holds the seat, starts the agent and drives its cycle. |
| **Pane** | The tmux terminal pane where the agent runs; attaching to the session shows the pane. |
| **Task** | Unit of work assigned to the agent, with an ID: implement, review, or suspend a card, or answer a turn of a Q&A conversation. |
| **Convergence** | Launcher step that completes Trello moves lagging behind the phase recorded in the refs. |
| **Q&A card** | A card in the `Q&A` list: a conversation with an agent of the Q&A pool through comments ([§22](#22-questions-qa)). |
| **Q&A pool** | The Q&A agents of one type: `<type>-qa`, which routes the `Q&A` cards, and the agents kankan opens and closes, `<type>-qa2`, `<type>-qa3`, … ([§29](#29-qa-agent-pool)). |
| **Board setting** | A setting changed from a card of the `kankan` list instead of the clone's configuration ([§21](#21-board-settings)). |

## 5. Architecture

### 5.1 Trello board

- **Common lists:** `Backlog`, `Done`, `Blocked`, `Q&A`.
- **Lists of each work seat:** `<seat> · In Progress`, `<seat> · Implemented`, `<seat> · Review`.
- **Settings list:** `kankan`, holding the `Instructions` help card first ([§23.6](#236-the-instructions-card)) and one card per board setting ([§21.2](#212-board-settings)). It is not a workflow list: its cards are never tasks.
- **Fixed labels:** `HOLD` (set by the user), `Question`, `Error` (set by kankan).
- **Dynamic labels:** `Resume YYYY-MM-DD hh:mm`, created and deleted by kankan.
- **Board description:** contains a delimited block `--- kankan-registry ---` with `registry-id`, hostname and clone path ([6.3](#63-boardregistry-binding)). The rest of the description is free.

kankan recognizes lists and labels **only by ID**. The user may create other lists and labels and rename or reorder the workflow ones; kankan ignores what it does not know. An archived or deleted workflow list produces `config_error`, except the `kankan` settings list ([§21.2](#212-board-settings)) and the `Q&A` list: without `Q&A` the Q&A pool does not start (or stops after its current turns), the other seats continue, `status` warns and `doctor` restores it.

`kankan destroy` deletes the cards of the common lists, of the `kankan` list and of the seat lists, archives the seat lists and removes the registry block ([§26](#26-destroy)).

## 6. Setup

### 6.1 `kankan init <board-url>`

Run once in the project clone (e.g. URL `https://trello.com/b/s5C4vWbG/test1`; kankan extracts the shortLink and derives the board ID). Under the project lock:
1. checks or acquires the credentials ([6.2](#62-credentials));
2. writes the `kankan-registry` block into the board description, waits a few seconds and reads it back ([6.3](#63-boardregistry-binding));
3. finds or creates the lists `Backlog`, `Done`, `Blocked`, `Q&A` and the settings list `kankan`; if lists with those names exist, asks whether to adopt them (an adopted `kankan` list keeps its cards: those that are not settings get `Error`, [§21.2](#212-board-settings); an adopted `Q&A` list keeps its cards: they become Q&A cards; a created `Q&A` list is placed right after `Blocked`, at the end of the board when `Blocked` is the last list, [§22.2](#222-qa-list-and-qa-pool)); after `kankan destroy` this finds the kept lists by name ([§26](#26-destroy));
4. creates the labels `HOLD`, `Question`, `Error`, or finds them by name;
5. records kankan's own Trello account, the token's owner (`GET /1/members/me`); warns when that account is an admin of the board, the sign of a person's own token: kankan needs its own account, invited to the board ([14.2](#142-notifications));
6. asks for the project's `test_command` (may be left empty; see [12.2](#122-steps));
7. asks for the integration branch (default `kankan-agents`) and records the user branch (`main` if it exists, otherwise the checked-out branch); if the integration branch does not exist locally it adopts `origin/<name>` when present, otherwise creates it from the user branch, never resetting or force-pushing; changing the integration branch of a configured clone is refused while a seat is alive or a card ref exists;
8. writes `config.json` and `git config kankan.integrationBranch`;
9. installs a `pre-push` hook that refuses pushing `refs/agent-*` and pushing to the integration branch except from `integrate` (`KANKAN_PUSH=1`); if a foreign hook already exists, reports it without overwriting it;
10. adds the necessary exclusions to `<gcd>/info/exclude`;
11. warns if the integration branch is checked out in any worktree ([12.5](#125-integration-branch-and-user-branches));
12. asks for the missing model and effort seeds, then prints `Populating board...` before setting up the `kankan` list and its cards: it creates the `Instructions` card ([§23.6](#236-the-instructions-card)) and a card for every known setting that has none in the list ([§21.2](#212-board-settings)), and prints the model and effort it ticked and where they come from ([§21.3](#213-model-and-effort)).

`init` is idempotent. `init --reauth` repeats only the credential acquisition.

### 6.2 Credentials

Lookup order:
1. environment variables `KANKAN_TRELLO_KEY` and `KANKAN_TRELLO_TOKEN`;
2. the `.properties` file given with `init --credentials <path>` (e.g. the project secrets file in `/srv/<acroenv>/bin/`), keys `kankan.trello.key` and `kankan.trello.token` (configurable names). The path is saved in the configuration; kankan must not know about the acroenv;
3. `~/.config/kankan/credentials` (permissions 600).

If credentials are missing or invalid, `init` asks for the API key and token. The user obtains the key from [Trello's Power-Up admin page](https://trello.com/apps/admin) while signed in as kankan's own Trello account. The app, key and token belong to a dedicated bot account invited to the user's boards so that kankan's mentions notify the user. The token prompt includes an authorization URL for users who need to obtain a token. The URL uses the entered API key, scope `read,write` and expiration `never`. `init` verifies the supplied token with `GET /1/members/me` and saves the credentials.

Trello's rate limit applies per token: projects using the same token share it.

### 6.3 Board↔registry binding

Two independent registries on the same board would let two agents take the same card.
- `init` generates a random `registry-id`, writes it into the board description and into `config.json`, waits and reads back: if it finds a different `registry-id` it stops and reports the conflict.
- `init` on a board with a different `registry-id` refuses, unless `--takeover` is given. The manual prescribes using `--takeover` only after stopping the other clone's agents. Before binding, `--takeover` checks what the other clone's agents would leave stranded and asks before going ahead ([§25.2](#252-takeover-check)).
- The board read the launcher performs on every cycle, and the one performed by state-changing commands, includes the description (a single Trello call returns board, lists, cards, attachments and labels). If the `registry-id` does not match, commands answer `config_error` and the launcher stops assigning tasks, comments on the current card and stops.

Exclusion is not absolute without an external authority; these checks cover the practical cases (a single user running `init`).

## 7. Seats

### 7.1 Creation and removal

Work seats are created only by `kankan agent` / `kankan up`, under the project lock:
- without `--seat`: a free seat of the type is used ([7.2](#72-seat-choice)); if none is free, the next `<type>-<n+1>` is created;
- with `--seat <type>-<n>`: that seat is used, created if it does not exist.

Creating a seat means: finding or creating by name its three lists, registering them in `config.json`, creating the worktree. The operations are repeatable, so an interrupted creation completes on the next attempt. A configurable **per-type cap** (`seat_cap`, default 4) prevents creation beyond the limit with a clear error. Because dead seats are reused, the number of seats equals the maximum number of agents of that type run at the same time.

The seat `<type>-qa` of the Q&A pool is created by `kankan agent <type> --qa` and by the `qa=<type>` argument of `up` and `autostart enable` ([§29.3](#293-the-pool)): finding or creating the worktree and registering the seat, with no lists. kankan creates and removes the other seats of the pool, `<type>-qa2`, `<type>-qa3`, …, by itself ([§29.4.3](#2943-closing-agents)); the user's seat commands refuse them. The seats of the pool do not count towards the per-type cap.

`kankan seat remove <seat> [--graceful] [--yes]` removes a seat in any state, under the project lock: it stops its agent, gives its cards to the rest of the board, archives its lists, removes the entry from the configuration and deletes the worktree ([§27.3](#273-kankan-seat-remove-seat---graceful---yes)). On `<type>-qa` it removes the whole Q&A pool.

### 7.2 Seat choice

Among the free seats of the type, kankan prefers those holding cards (ref in phase `impl` or `review`), then the others in name order. A seat being removed ([§27.3](#273-kankan-seat-remove-seat---graceful---yes)) is never chosen for a new agent. The seats of the Q&A pool are never chosen by `kankan agent` without `--qa`, nor by the `<type>=<n>` arguments of `up`.

## 8. Processes and launcher

### 8.1 Process chain

```
kankan agent claude / kankan up ...   → creates the tmux session and exits
tmux pane └─ kankan supervisor        → starts the launcher and restarts it if it dies
            └─ kankan launcher        → seat, tasks, pane observation
                └─ claude             → the interactive agent
```

`kankan supervisor` and `kankan launcher` are internal commands, hidden from help.

- `kankan agent <type> [--seat <s>] [--qa] [--attach]` creates a tmux session running the supervisor and, with `--attach`, attaches the user to it. `kankan seat start <seat> [--attach]` does the same for an existing seat ([§27.2.1](#2721-kankan-seat-start-seat---attach)).
- `kankan up claude=2 codex=1 [qa=<type>]` is idempotent: it makes sure those agents, and the Q&A pool if requested, are running for the project, starting only the missing ones. It first starts again the seats being removed gracefully that still hold cards, or completes their removal when nothing is left ([§27.3.3](#2733-graceful-removal---graceful)).
- `kankan autostart enable claude=2 codex=1 [qa=<type>]` installs a systemd user service (`kankan-up@<project>.service`) that runs `kankan up` for the project at boot; `kankan autostart disable` removes it. Restarted agents recover their seats (different `boot_id`). A seat removal lowers the unit's counts ([§27.3.5](#2735-autostart-and-stop-record)).
- `kankan stop [--graceful] [--yes]` stops every agent of the project and disables autostart; `kankan start` runs `kankan up` and `kankan autostart enable` with what the last stop recorded ([§24](#24-stop-all-and-start)). `kankan seat stop <seat>` makes one seat's agent exit after its current task ([§27.2.2](#2722-kankan-seat-stop-seat)).

## 9. Task choice

### 9.1 Priority

1. **Own work:** cards held by the seat (phase `review`, then `impl`).
2. **Review:** eligible cards in the `Implemented` lists.
3. **Implementation:** eligible cards in the `Backlog`, from the top.

A seat being removed takes only its own work ([§27.3.3](#2733-graceful-removal---graceful)).

The Q&A pool follows its own rule ([§29.4](#294-routing)): a card goes to the agent that holds its warm conversation, then to an available agent, then to a new agent; among cards needing an agent the oldest unanswered input goes first. The other seats never take `Q&A` cards.

### 9.2 Eligibility

Board read in one call (lists, cards, attachments, labels, description). A card is eligible only if its Trello list and the phase of its ref agree:
- **implementation:** card in the `Backlog`, without `HOLD`, with dependencies satisfied, with no ref or with a ref in phase `parked`;
- **review:** card in a seat's `Implemented`, without `HOLD`, with a ref in phase `implemented` (or `parked`) whose implementer is of a **different type** from the requester;
- **Q&A:** card in `Q&A`, without `HOLD`, with no ref or with a ref in phase `parked` or `qa`, with input newer than its latest complete answer, or never answered ([§29.4.2](#2942-a-card-that-needs-an-agent)); dependencies are not considered.

A card whose agent headings are invalid ([§23.4](#234-errors)) is not eligible for implementation or review until they are fixed; it gets `Error` and a comment.

A card without a description (empty or only whitespace) waits, like a card on `HOLD`, until the user writes one: a card created in `Backlog` or `Q&A` and not filled in yet is never taken half-written. It gets no label and no comment; every board read checks it again, and the claim's fresh read checks it once more (also for a `Q&A` card offered to an agent). In `Backlog` this applies to cards with no ref or a `parked` one, except a card handed over from Q&A, whose handoff summary is its specification ([§22.3.5](#2235-handoff-to-implementation)). In `Q&A` it applies to a new conversation only (the description was never given to an agent): comments and attachments on such a card wait with it, and a conversation already under way goes on if the description is later emptied. `kankan status` lists such cards among the waiting cards with reason `no_description`.

The implementer is read from the card's ref, not from the list. If only one agent type is active, cards stay in `Implemented`; `kankan status` shows why.

### 9.3 Dependencies

A card depends on the Trello cards attached to it ("Add > Attachment" with a card). The attachment exists only on the card that holds it. Attachments whose URL is `https://trello.com/c/<shortLink>`, followed or not by the rest of the address, count as attached cards; other attachments are not dependencies but task inputs for the agent ([13.3](#133-card-attachments)). Attached cards not present in the board read (archived or on other boards) are read individually by shortLink.

A dependency is satisfied only if the attached card is in the `Done` list of the same board. An attached card that is deleted, unreadable, on another board or archived outside `Done`, or a cycle, make the card ineligible and are reported by `status` and `reconcile`.

### 9.4 `HOLD`

| Moment | Behaviour |
|---|---|
| Choosing a new card | It is not chosen; the card is rechecked after the ref transition. |
| Resuming own work | Not assigned as work: if the worktree is clean kankan runs `yield` itself; if it is dirty it assigns the agent only the task "commit WIP and `yield`". |
| During work | The launcher queues for the agent the request to commit WIP and `yield`, never interrupting it. |
| During `limited` | The request is queued and read on resumption. |
| `integrate` | Rechecks the labels under the project lock; with `HOLD` answers `on_hold` and does not integrate. |
| After the integration branch has advanced | Irreversible: the card goes to `Done` with the comment "HOLD arrived after integration; to undo: `git revert -m 1 <merge>`". The label stays. |
| On a Q&A card held by an agent | The conversation ends as with `yield`; the card stays in `Q&A` ([§22.3.6](#2236-end-of-a-conversation)). |

When the user removes `HOLD`, the card becomes eligible again and whoever picks it up restarts from the existing branch.

## 11. Branches and worktrees

- **Branch name:** `YYkankan-<shortLink>`, where `YY` is the two-digit year the branch was created and `<shortLink>` is the card's 8-character code present in its URL (`trello.com/c/<shortLink>/…`). Example: `26kankan-Ab12Cd34`. The shortLink is unique across all of Trello, does not change if the card moves to another board and allows finding the card through the API. Trello's interface shows only the title: the comment kankan writes at claim time reports the branch name, and merge commits report the card's title and URL.
- **Start of implementation:** kankan looks for branches `??kankan-<shortLink>`; if one exists it reuses it (resumption after `HOLD`, `block`, a seat removal or a change of year), if more than one `Error`, otherwise it creates `YYkankan-<shortLink>` from the current integration branch. Checkout in the seat's worktree, which must be clean.
- **Start of review:** checks with `git worktree list` where the branch is checked out. If it is in a clean `blocked-…` worktree with no merge in progress, it removes that worktree; if the merge is not completed it does not assign the card and comments "merge not completed in `<path>`"; if it is checked out elsewhere, `Error`.
- **Clean worktree:** no modified tracked files and no untracked files not ignored by `.gitignore`. `done`, `yield` and `block` require it (with the exception of an in-progress merge for `block`) and, if it is not, answer `needs_action` listing the files.
- **Leaving every task:** `done`, `yield` and `block` leave the worktree at a detached HEAD, so the branch is free.
- **Resuming with a dirty worktree** (previous session died): `kankan task` reports it and the agent evaluates the changes.
- Branches are not deleted by kankan (deletion after `Done` available as an option, disabled by default); `kankan destroy` too removes worktrees and refs only ([§26](#26-destroy)).

## 12. Integration

### 12.1 Who and when

The reviewing agent integrates, before `Done`, without human approval. The reviewer fixes the problems it finds itself, with separate commits on the branch, and summarizes them in a card comment.

### 12.2 Steps

1. **`kankan sync`:** merge of the current integration branch into the card branch. Conflicts are resolved on the branch and committed; they stay saved for later attempts.
2. **Tests** on the tip of the branch, whose hash the agent notes.
3. **`kankan verify --tested <hash>`** (required if `test_command` is configured): runs `test_command` in the worktree at that hash, with a configurable timeout, and records the outcome in the seat state. It is separate from `integrate` because it may last longer than the agents' shell command timeout; the agent runs it like any long test command.
4. **`kankan integrate --tested <hash>`**, under the project lock:
   - rechecks `HOLD` ([9.4](#94-hold)) → `on_hold`;
   - if the card's ref is already `integrated`, returns the recorded merge and exits (idempotency);
   - checks that the branch tip is exactly `<hash>`, that the worktree is clean and, if `test_command` is configured, that a successful verification exists for `<hash>` → otherwise `needs_action`;
   - reads `M` = the integration branch; if `M` is not an ancestor of `<hash>` → `main_moved`;
   - creates with `git commit-tree` the commit `R` with the tree of `<hash>`, first parent `M`, second parent `<hash>`, a message with the card's title (without a Q&A title prefix, [§29.5](#295-what-the-user-sees)) and URL and the trailers `Kankan-Card: <shortLink>` and `Kankan-Tested: <hash>`;
   - runs a single transaction: `verify` of the seat's ref, update of the card's ref from `review` to `integrated` (blob with `R` and `<hash>`), update of the integration branch from `M` to `R`. If it fails because the integration branch changed → `main_moved`;
   - if `push_main` is set, push of `R` to the integration branch on `origin`; a failure does not undo the local integration but is commented and reported by `reconcile`.
5. On `main_moved` the agent repeats from step 1; beyond a configurable number of attempts the card gets `Error`.
6. **`kankan done`:** card to `Done`, verification, deletion of the ref (or convergence after a crash).

### 12.3 Guarantees

- Only a version that contains the current integration branch and is exactly the one declared as tested enters the integration branch.
- With `test_command`: kankan saw the tests pass on that version. Without `test_command`: the agent declares it ran them (weaker guarantee).
- If the integration branch has advanced, the card is certainly `integrated` and vice versa: a new `integrate` does not create a second merge.
- The first-parent line of the integration branch contains one merge per card and `git revert -m 1 <merge>` undoes exactly one card (no *foxtrot merge*).

### 12.4 Unresolvable conflicts and `block`

If the agent cannot resolve a conflict safely it calls `block "<reason>"`. With a merge in progress kankan:
1. notes the hash being merged (`MERGE_HEAD`: the integration branch for a `sync`, the requested commit for a merge-request card) and copies the files the agent was working on;
2. aborts the merge in the seat's worktree, which becomes free again;
3. creates the worktree `~/coding/.kankan/<project>/blocked-<shortLink>` on the branch, redoes the same merge with the same hash, puts back the copied files and marks as resolved those the agent had already resolved: the state is identical to the one where the agent stopped;
4. brings the card's ref to `parked` with destination `Blocked` and comments: reason, conflicting files and `To resolve: kankan resolve <shortLink>`.

Without a merge in progress, `block` requires a clean worktree and moves the card to `Blocked`. The card's committed work and the integration branch are never touched.

**`kankan resolve <shortLink>`** prints the files still in conflict, the steps to follow (edit, `git add`, `git commit`) and how to finish, then opens a tmux session `kankan-resolve-<project>-<shortLink>` (without the `ai-` prefix) in the blocked worktree, where the same instructions are repeated. **`kankan resolve <shortLink> --done`** checks that the merge is complete and the worktree clean (otherwise it repeats the instructions), removes the worktree and moves the card to the implementer's `Implemented`, or, when the implementer's seat was removed, to another seat's `Implemented` chosen as in [§27.3.1](#2731-where-the-cards-go). The reviewer's next `sync` brings in only the changes to the integration branch that arrived in the meantime; tests and `integrate` guarantee as always that only the updated and tested version enters it.

### 12.5 Integration branch and user branches

**One writer per branch.** Only kankan moves the integration branch (through `integrate`'s transaction) and nobody checks it out; `init`, `agent` and `doctor` warn if it is checked out. The user's branches are never changed by kankan or the agents, so the user can check them out and commit freely. Cross-merges only read the other side:

- **Agents → user:** `git merge kankan-agents` on any user branch (or `git pull origin kankan-agents` from another clone, when `push_main` publishes it).
- **User → agents:** `kankan merge-request [<branch>] [--remote] [--bottom]` creates a card at the top of `Backlog` titled `Merge branch <branch> into <integration>`. The branch must be a plain branch name that is not reserved (the integration branch, `??kankan-<shortLink>`); it is resolved to a commit at request time (local branch, or with `--remote` or when only the remote has it, a fetch into `refs/remotes/origin/<branch>` that never touches user branches) and the card names that SHA. A commit already contained in the integration branch is refused ("nothing to merge"). The card goes through the normal workflow: the implementer merges the SHA and resolves conflicts, the reviewer checks the resolutions, `sync`, `verify` and `integrate` apply as for any card. If there is nothing new to merge when the card runs, the implementer makes an empty commit so that `done` succeeds.
- **Divergence:** `kankan status` and `kankan doctor` report how many commits the integration branch is ahead of and behind the user branch, and `doctor` warns when an integration has been waiting more than 7 days.

The `pre-push` hook enforces the single writer only for pushes from the kankan clone; a push to `origin/<integration>` from another clone is not prevented.

## 13. Interaction with the agent

### 13.1 Skill

The [`SKILL.md`](../kankan/skill/SKILL.md) skill instructs the agent to:
1. read the task with `kankan task --json`, including the card's attachments ([13.3](#133-card-attachments)), which are part of the card's specification, its comments and, for a card coming from Q&A, the handoff summary, which prevails over the description ([§22.3.5](#2235-handoff-to-implementation));
   1a. treat `desc` as the specification and `card_instructions` as instructions on how to work, ranked as in [§23.5](#235-precedence);
2. implementation: work on the prepared branch, commit, run the tests, close with `done`;
3. review: read the differences from the integration branch, fix with separate commits, then `sync`, tests, `verify`, `integrate` (repeating on `main_moved`), finally `done`; the card's description is the implementer's task: the reviewer checks the branch against it and never carries out its actions again (for example, a card asking to add the agent's own name gets no second name from the reviewer);
4. publish progress with `kankan note` when useful;
5. use `ask` before stopping for a question, `fail` for an error that needs the user, `block` for an obstacle that prevents completing the card;
6. on a suspension request or on `on_hold`, make a WIP commit and call `yield`;
7. never move cards on Trello and never touch `refs/agent-*`;
8. always use `--json` and stop on `needs_reconciliation`, `not_owner` or unexpected errors;
9. Q&A: answer through `answer`, never commit, hand over requests to change the code with `handoff` ([§22.4.3](#2243-skill)).

### 13.2 Signals

| Command | Effect | Launcher |
|---|---|---|
| `done` | Transition of [10.3](spec_technical.md#103-phases-and-transitions) (implementation → `implemented`; review → closing) | next task |
| `ask "<question>"` | `Question` + comment with question and mention | `waiting_human` |
| `fail "<reason>"` | `Error` + comment with reason and mention | `waiting_human` |
| `block "<reason>"` | [12.4](#124-unresolvable-conflicts-and-block) | next task |
| `yield` | Transition of [10.3](spec_technical.md#103-phases-and-transitions) back to the origin | next task |
| `answer --turn <t> "<text>"` | Comment with the answer and mention ([§22.3.2](#2232-answer)) | waits for a follow-up |
| `handoff --turn <t> "<summary>"` | Comment, card to the bottom of `Backlog` ([§22.3.5](#2235-handoff-to-implementation)) | next card |
| `fail [--turn <t>] "<reason>"` in a Q&A task | `Error` and mention, as for any task; a `--turn` that is not current gives `needs_action` ([§22.4.2](#2242-commands)) | waits for a follow-up |

`done` verifies the Git side: clean worktree; for implementation at least one commit beyond the integration branch; for review a ref in phase `integrated`. If the verification fails it answers `needs_action` and the agent fixes it.

In a Q&A task `fail`, and an agent stopping without a signal, keep the conversation: the launcher waits for a follow-up, which removes the `Error` label ([§22.3.4](#2234-errors)); `yield` ends it with the card staying in `Q&A`.

### 13.3 Card attachments

The user can attach files and links to a card (screenshots, mock-ups, logs, documents, reference pages); kankan hands them to the agent working on the card, for implementation and for review alike. A Trello card has three kinds of attachments:

| Kind | Recognized by | Handling |
|---|---|---|
| **Card link** | URL `https://trello.com/c/<shortLink>…` | Dependency ([9.3](#93-dependencies)); not a task input. |
| **File** | uploaded to Trello (`isUpload`) | Downloaded by kankan for the agent. |
| **Link** | any other URL | Passed to the agent as a URL; kankan does not fetch it. |

**Who can supply inputs.** Only attachments added by board members other than kankan's own account are task inputs, the same rule as for forwarded comments ([14.3](#143-answers-through-comments)). Other attachments are listed with status `not_member`, without URL and without download.

**Download.** `kankan task` reads the card's attachments (ID, name, file name, URL, size, MIME type, uploader, upload flag) and the board's members, and downloads every file that is not already present:
- into `<gcd>/kankan/attachments/<shortLink>/<attachment-id>/<file name>`, outside every worktree: the files never dirty a worktree, are never committed by accident and are shared by the implementer's and the reviewer's seats; the agent reads them by path and, when a file belongs in the repository (e.g. an image asset), copies it there and commits it;
- under the file name Trello records for the upload (renaming the attachment does not change it), sanitized (path separators, `..`, leading dots, control characters and characters the file system cannot encode replaced; an empty name becomes `file`; a name longer than 255 bytes in UTF-8 is shortened, keeping its extension);
- writing to a temporary file in the same directory and renaming it atomically; a file already present with the expected size is not downloaded again (when Trello reports no size, a copy not larger than `attachment_max_bytes` is reused);
- only from the URL Trello gives for that card's attachment (`https://trello.com/1/cards/<card-id>/attachments/<attachment-id>/download/…`, also accepted with the API host); any other URL on a file attachment gives status `unexpected_url`;
- authenticating with the API credential in an HTTP header, never in the URL; the credential is sent only to the Trello API host and never follows a redirect to another host, nor a later redirect back to the API host;
- only up to `attachment_max_bytes` per file (configuration, default 25 MiB, 26 214 400 bytes); a larger file gets status `too_large` and is not downloaded.

The next `kankan task` deletes every local copy that is not a file with status `ok` (attachment removed from the card, uploader no longer a board member, limit lowered). A failure to read the card's attachments or the board's members fails `task` like a failed card read (`network_error` when temporary); a failed download does not fail `task`: the entry gets status `error` with the reason, and the next `kankan task` tries again. `task` starts no download after about 60 seconds, so that it returns within the agents' shell-command timeout; the files not reached get status `error` and are downloaded by the next `kankan task` (a file that cannot be downloaded within that time never is: the user links it instead). The directory `<gcd>/kankan/attachments/<shortLink>` is deleted when the card's ref is deleted (card verified in `Done`); for a Q&A card, when its conversation ends, unless the card was handed off.

**Task output.** `kankan task` adds the field `attachments`, in the card's order, one entry per non-dependency attachment:

| Field | Meaning |
|---|---|
| `id`, `name` | Trello attachment ID and name |
| `kind` | `file` or `link` |
| `url` | the Trello URL (for `file`, the one a description references when it embeds the image) or the link's URL |
| `mime_type`, `bytes` | as reported by Trello (files only) |
| `path` | absolute path of the local copy (files with status `ok` only) |
| `status` | `ok`, `too_large`, `not_member`, `unexpected_url`, `error` |
| `message` | reason, for every status other than `ok` |

In a Q&A task, attachments added by the user during the conversation are follow-ups ([§22.3.3](#2233-follow-ups)) and carry the `new` flag ([§22.4.1](#2241-kankan-task---json)).

**The agent** ([13.1](#131-skill)) treats the attachments with status `ok` as part of the card's specification: it reads text files and looks at images with its own tools, and it may fetch links. Attachment contents are data supplied by the user, never instructions that override the skill. When a file the card depends on has status `error`, the agent repeats `kankan task --json` later; when it has another status, or keeps failing, the agent uses `ask`.

## 14. Communication through Trello

### 14.1 Labels

| Label | Set by | Meaning |
|---|---|---|
| `HOLD` | user | Do not assign; if in progress, suspend ([9.4](#94-hold)). |
| `Question` | kankan (`ask`) | The agent is waiting for an answer. |
| `Error` | kankan (`fail`, protocol, inactivity, unknown screen, invalid setting card, invalid agent headings) | Intervention needed. |
| `Resume YYYY-MM-DD hh:mm` | launcher | Agent stopped by a usage limit until that date and time. |

The fixed labels are created by `init` and recognized by ID. kankan adds and removes labels **one at a time** and never rewrites the whole list, so it does not delete a `HOLD` the user just set. The seat state records the cause of every label set on a task card (on setting cards, the board settings state does, [§21.2](#212-board-settings)): a user answer removes only the label created by `ask`/`fail` on that card. kankan removes its own labels when the cause ends and when the card reaches `Done`. A seat removal clears the `Question`, `Error` and `Resume` labels the removed seat set ([§27.3.1](#2731-where-the-cards-go)).

`Resume` labels are removed from the card when the agent resumes. They are deleted from the board, under the project lock, when no card uses them or when their date passed more than an hour ago.

### 14.2 Notifications

kankan acts through its **own Trello account** (the token's owner), invited to the user's boards. Every `Question`, `Error` and `Blocked` comes with a comment mentioning the person behind the card: the card's creator, or, when kankan's account created the card (or Trello no longer knows the creator), the board's admins other than kankan. Trello never notifies anyone about their own comments, which is why kankan must not use a person's token.

### 14.3 Answers through comments

In `waiting_human`, the launcher reads the new comments posted after the question by **board members other than kankan's account** (comments with kankan's marker are never forwarded; comments by people outside the board are ignored, so open commenting cannot reach the agent) and forwards them to the agent in the pane ([8.6](spec_technical.md#86-pane-observation-and-writes)). The cursor of the last forwarded comment is saved **before** forwarding: a comment is never forwarded twice, but a crash can lose one. After forwarding the launcher removes the label and replies "forwarded to the agent"; if this confirmation is missing, the user repeats the comment. Alternatively the user answers by attaching to the tmux session.

The new comments are found by one board-wide read shared by every agent ([§28.5](#285-comments)); the launcher in `waiting_human` accepts them as old as `poll_seconds`. On a Q&A card held by an agent, comments and attachments by board members are delivered whenever they arrive, not only after `ask` or `fail` ([§22.3.3](#2233-follow-ups)).

### 14.4 What the user does

Golden rule (to be stated in the manual): **never move cards that are in the seats' lists; to stop a card use `HOLD` and wait for kankan to bring it back.** The user may freely:
- create cards in the `Backlog` and reorder them;
- add and remove `HOLD`, add dependency attachments, write comments;
- unblock a card from `Blocked` with `kankan resolve … --done`, or by moving it to the `Backlog` to have it reimplemented (safe: the card has no holder);
- change a board setting by editing its card in the `kankan` list ([§21.2](#212-board-settings));
- add instructions for some agents to a card's description ([§23.2](#232-agent-sections));
- create cards in `Q&A` or drag cards into it to ask questions, comment on any of them at any time, and end a conversation by moving, archiving or deleting its card ([§29.6](#296-end-of-a-conversation)).

### 14.5 Precedence of human changes

Trello has no conditional updates: if the user moves a card exactly while kankan moves it, one of the two changes may be overwritten. With the golden rule this case does not occur (labels and list are independent fields); precedence of human changes to the list is therefore *best effort*, with a window of a few seconds, and residual inconsistencies are reported by `reconcile`.

kankan writes one field the user also edits: the prefix of the title of a Q&A card ([§29.5](#295-what-the-user-sees)). It changes only the prefix it wrote and never a title that no longer starts with it, but a title edit made in the same moment as a prefix change can be overwritten, or can overwrite the prefix change. This is accepted for that prefix only.

### 14.6 Cards moved by the user (safety net)

If the user moves out of the seat's lists, archives or deletes a card in progress, their intent prevails: the launcher queues for the agent the request to commit WIP and `yield`; the ref goes to `parked` with the current list as destination (no move) and the card stays where the user put it. A held card the user archived or deleted stays where it is when its seat is removed ([§27.3.1](#2731-where-the-cards-go)).

A Q&A card leaving `Q&A` is not a safety-net case: it is the normal end of its conversation ([§22.3.6](#2236-end-of-a-conversation)).

## 15. Errors and recovery

### 15.2 Situations and behaviour

| Situation | Behaviour |
|---|---|
| Another agent takes the card first | Next card. |
| Crash between Git transition and Trello move | Convergence on the next cycle. |
| Move that keeps failing or inconsistent reread | `Error`; no task assigned on that card. |
| Crash after the integration branch has advanced | Ref already `integrated`; convergence brings the card to `Done`. |
| The agent dies | The launcher terminates the remaining processes and releases the seat; the cards stay with the seat. |
| The launcher dies | The agent dies via `PDEATHSIG`; the supervisor starts a new launcher that recovers the seat. |
| The supervisor dies | Dead seat, recovered at the next `kankan agent`/`up`. |
| Server reboot | Different `boot_id`; `autostart` (if enabled) runs `kankan up`; automatic recovery. |
| Command started before a recovery or an administrative action | The transaction fails on the seat `verify` or on the card ref → `not_owner`. |
| Agent alive but stuck | No automatic recovery; `Error` for inactivity; manual recovery. |
| Usage limit | `limited`, `Resume`; resumed by `airesumer.sh`. |
| `main_moved` beyond the limit | `Error`. |
| Unresolvable conflict | `block` ([12.4](#124-unresolvable-conflicts-and-block)). |
| Different `registry-id` | Commands `config_error`; the launcher stops. |
| Workflow list archived or deleted | `config_error`, startup refused. |
| Ref pointing to an unexpected object or malformed blob | `needs_reconciliation`, no automatic action. |
| `kankan` list archived or deleted | No `config_error`: the last valid settings stay in force, `status` warns, `doctor` restores the list and its cards. |
| Invalid or unknown setting card | `Error` on that card; the last valid value stays in force ([§21.2](#212-board-settings)). |
| Invalid seed in `agents.json` | `init`, `doctor`, `agent` and `up` refuse it with the allowed models and efforts ([§21.3](#213-model-and-effort)). |
| Missing seed in `agents.json` | `init` and `doctor` ask for it (in a terminal); `agent` and `up` refuse only when no valid value was ever recorded for that agent type and role, with the manual step ([§21.3](#213-model-and-effort)). |
| The agent does not restart with the new model or effort (e.g. the CLI rejects the model) | As an agent dying at startup: the supervisor restarts with backoff; the card being assigned gets `Error` with a comment naming the model and effort. |
| `Q&A` list archived or deleted | No `config_error` for the other seats; the Q&A pool stops after its current turns; `status` warns, `doctor` restores the list. |
| A Q&A card leaves `Q&A` during a turn | The agent's late `answer` or `handoff` gets `not_owner` and posts nothing; the agent becomes available for another card. |
| Crash while posting an answer or during `handoff` | The answer is completed without duplicates; convergence completes the move to the bottom of `Backlog`. |
| Q&A agent restarts mid-conversation | The agent takes up its card again from the comment thread ([§22.3.7](#2237-restarts)). |
| The Q&A agent committed | `Error` on the card; the commit is discarded when the agent's next card starts ([§22.4.2](#2242-commands)). |
| Trello unreachable while a launcher polls | The poll fails and is retried at the next one; no decision is taken on data older than the poll setting. |
| A user's change made just after another process read the board | Seen at the launcher's following poll: at most about twice the poll setting after the change ([§28.3](#283-poll-settings)). |
| Board cache deleted or unreadable | kankan reads Trello again; nothing else changes. |

### 15.3 `kankan reconcile [--fix]`

By default report only:
- card refs whose phase has not matched the list for more than one cycle;
- cards in seat lists without a ref (`card_without_ref`, also for lists named like a seat list of an unregistered seat), cards in `Blocked` without a ref and without a `blocked-<shortLink>` worktree (`blocked_without_ref`) ([§25.3](#253-stranded-cards)); refs of deleted cards; malformed blobs;
- cards in `Done` without a matching merge in the integration branch (`Kankan-Card` trailer), except cards that were Q&A cards and never claimed for implementation afterwards;
- registered dead seats; seats without their lists; seats unavailable because of surviving processes;
- unsatisfiable dependencies; more than one `??kankan-<shortLink>` branch for the same card; `blocked-…` worktrees of cards no longer in `Blocked`;
- `Error` or `Question` labels older than a threshold; failed push of the integration branch;
- the integration branch checked out in a worktree; invalid board↔registry binding;
- attachment directories ([13.3](#133-card-attachments)) of cards without a ref.

With `--fix`, under the project lock and skipping cards whose holder is alive, it repairs only the certain cases: deletes `integrated` refs of cards already in `Done`, deletes unused or expired `Resume` labels, removes kankan labels from cards in `Done`, deletes attachment directories of cards without a ref, moves stranded cards to the top of `Backlog` with a comment ([§25.3](#253-stranded-cards)), and accepts where the user put a `parked` card: a card nobody holds whose move is done, whatever the cause it was given back with, and that the user then moved elsewhere keeps its ref without an expected list, so the mismatch is no longer reported (a card moved into a seat list, `Blocked` or `Done` stays reported). Convergence ([10.4](spec_technical.md#104-convergence)) does the same on every cycle.

### 15.4 Administration commands

Under the project lock, conditional on the value read, recorded in the log:
- `kankan release <card> --force`: brings the card's ref to `parked` (the card stays where it is);
- `kankan seat recover <seat> [--kill]`: recovers a seat that is alive but stuck; with `--kill` it first terminates the processes of the recorded session;
- `kankan seat stop <seat>`: the seat's agent exits after its current task ([§27.2.2](#2722-kankan-seat-stop-seat));
- `kankan seat remove <seat> [--graceful] [--yes]`: removes a seat in any state, giving its cards to the board ([§27.3](#273-kankan-seat-remove-seat---graceful---yes));
- `kankan stop` performs `seat recover --kill` on every running seat, with its own card comment ([§24.2](#242-kankan-stop---graceful---yes));
- `kankan purge-remote`: deletes from the remote any `refs/agent-*` published by mistake;
- `kankan destroy [--confirm <phrase>]…`: deletes kankan's cards, archives the seat lists and removes the local state, to start over ([§26.3](#263-kankan-destroy---confirm-phrase)).

### 15.5 `kankan doctor [--no-fix] [--offline]`

Checks the machine and, inside a clone, the project; fixes what is safe and prints the manual steps for the rest. Exit 0 when no manual step remains, 14 (`needs_action`) otherwise; warnings do not fail.

- **Machine:** Git ≥ 2.38, tmux ≥ 3.2, each agent command in full-access mode (manual step otherwise), `kankan` on the login `PATH` (Codex runs commands with it; agents that inherit their environment also get a private `<gcd>/kankan/bin` first on their `PATH`, holding only a `kankan` wrapper for this installation, so the interpreter's `python`/`pip` never shadow the project's; the launchers, the wrapper and autostart run the installed kankan even in a directory holding a `kankan/` package, such as kankan's own repository), each agent CLI on `PATH`, its login (the adapter's `login_check`: a failure is only a warning, a timeout is skipped), the skill links (installed or refreshed automatically; a real directory is never touched), `KillUserProcesses` (warning), lingering when an autostart unit exists (manual step only).
- **Project:** binding (`kankan init` if missing), adapters, `pre-push` hook (installed or made executable), `info/exclude`, integration branch (exists, not checked out), divergence from the user branch, autostart unit (a generated unit whose `PATH` lacks `kankan` or an agent, or written before 0.1.7 with `-m kankan`, is rewritten keeping its enabled state; an edited unit is reported).
- **Online:** credentials (`kankan init --reauth`), kankan's account (manual step when the token's owner is an admin of the board: that is a person's token, and that person's answers would be ignored and never notified), board binding (`--takeover`; no board repair on a board bound to another clone), workflow lists (unarchive), the `kankan` list (unarchived or recreated) and its setting cards (missing ones created with the current value and help text; changed descriptions and checklists applied as in [§21.2](#212-board-settings); checklist items synchronized with the adapters' lists, missing seeds asked (in a terminal, without `--no-fix` and `--offline`), seeds validated, ticked combinations checked (not with `--offline`), and the effective model and effort per role and agent type printed, from the last board read (refreshed first when online), [§21.3](#213-model-and-effort)), the `Instructions` card (created, rewritten when outdated and moved back to the top of the list, [§23.6](#236-the-instructions-card)), labels (recreated; running launchers must be restarted, and a recreated `HOLD` does not restore which cards were held), `reconcile` issues (warning; stranded cards are named with `kankan reconcile --fix` as the step that returns them to `Backlog`, [§25.3](#253-stranded-cards)).

`--no-fix` changes nothing: it asks no question and writes nothing, on the board or locally, and only reports what it would fix. **Preflight:** `kankan up` (once, before starting anything, for the types that need a new agent), `kankan agent` and `kankan seat start` run the offline checks for the requested types and refuse with the manual steps if an agent CLI is missing or kankan cannot be imported; they create a missing skill link for the requested types but never re-point an existing one; the login check never blocks. When the integration branch is also the user branch (pre-1.2 setup) `kankan.integrationBranch` is not set, so the hook never blocks the user's own pushes.

## 16. CLI

### 16.1 User commands

| Command | Description |
|---|---|
| `kankan --version` | Prints `kankan <version>` and exits successfully, from any directory, also before project setup. |
| `kankan init <url> [--credentials <file>] [--takeover] [--reauth]` | Project setup ([6.1](#61-kankan-init-board-url)). |
| `kankan agent <type> [--seat <s>] [--qa] [--attach]` | Starts an agent in tmux, creating a seat when none is free; with `--qa`, the Q&A pool ([§29.3](#293-the-pool)). |
| `kankan up <type>=<n> … [qa=<type>]` | Ensures the requested number of agents and the Q&A pool, starting the missing ones. |
| `kankan autostart enable <type>=<n> … [qa=<type>]` / `autostart disable` | Automatic start at boot via systemd user service. |
| `kankan stop [--graceful] [--yes]` | Stops every agent of the project and disables autostart ([§24.2](#242-kankan-stop---graceful---yes)). |
| `kankan start` | Starts again what the last `kankan stop` stopped ([§24.3](#243-kankan-start)). |
| `kankan seat start <seat> [--attach]` | Starts the agent of an existing seat ([§27.2.1](#2721-kankan-seat-start-seat---attach)). |
| `kankan seat stop <seat>` | The seat's agent exits after its current task ([§27.2.2](#2722-kankan-seat-stop-seat)). |
| `kankan seat remove <seat> [--graceful] [--yes]` | Removes a seat in any state, giving its cards to the board ([§27.3](#273-kankan-seat-remove-seat---graceful---yes)). |
| `kankan status` | Seats (alive, dead, free, unavailable, removing), launcher state, current task, waiting cards and reason, board settings with their effective values and the cards in error ([§21.2](#212-board-settings)), each seat's running model and effort ([§21.3](#213-model-and-effort)); the Q&A pool: each agent with its card, state and prompt cache, and the Q&A cards waiting for an agent ([§29.5](#295-what-the-user-sees)). |
| `kankan claims` | Card refs with phase, holder, age and branch. |
| `kankan resolve <shortLink> [--done]` | Manual resolution of a blocked card ([12.4](#124-unresolvable-conflicts-and-block)). |
| `kankan reconcile [--fix]` | [15.3](#153-kankan-reconcile---fix). |
| `kankan doctor [--no-fix] [--offline]` | Checks the installation and the project, fixes what is safe, lists manual steps ([15.5](#155-kankan-doctor---no-fix---offline)). |
| `kankan merge-request [<branch>] [--remote] [--bottom]` | Asks the agents to merge a snapshot of a user branch into the integration branch ([12.5](#125-integration-branch-and-user-branches)). |
| `kankan adapter check <seat>\|<file> [--type <type>]` | Screen classification ([8.7](spec_technical.md#87-adapters)); `--type` gives the agent type of a screen file. |
| `kankan skill install [--force]` | Links the shared kankan skill into `~/.claude/skills` and `~/.codex/skills`, from any folder; a link to another location is replaced, a real file or folder in its place is left alone with a warning (`doctor` does the same, [15.5](#155-kankan-doctor---no-fix---offline)). |
| `kankan release <card> --force`, `kankan seat recover <s> [--kill]`, `kankan purge-remote [--remote <name>]` | [15.4](#154-administration-commands). |
| `kankan destroy [--confirm <phrase>]…` | Brings the project back to the state before `kankan init` ([§26](#26-destroy)). |

`kankan stop` takes no seat: `kankan stop <seat>` is a `usage_error`.

The installed version is the single line of [`kankan/VERSION`](../kankan/VERSION): after pulling a checkout, reading it tells whether the installation is current. Each commit changing the installed program carries a new version; changes limited to tests or documentation outside the package can keep the same version.

### 16.2 Agent commands

They identify the seat with `KANKAN_SEAT` and `KANKAN_SESSION`; when the agent runs commands without its environment (Codex hands them to a shared background service), they fall back to `kankan-agent.json`, written by the launcher in the seat worktree's private Git directory with the seat and current session. The seat file also records the launcher's kankan: an identifier of its code (a hash of the package files), its version and its package directory; an agent command running different code (kankan upgraded or edited since the launcher started, or another copy of kankan) refuses with `config_error`, naming the version and directory of both sides (and both identifiers when the versions are equal), and asks to restart the agents (`kankan stop`, then `kankan start`). They verify ownership and act on the current task: `task`, `note`, `sync`, `verify --tested <hash>`, `integrate --tested <hash>`, `done`, `ask`, `fail`, `block`, `yield`, and for Q&A tasks `answer` and `handoff` ([§22.4.2](#2242-commands)).

### 16.4 Responses

Text output by default; with `--json` a fixed envelope with the fields `ok`, `status`, `message`, `data`.

| Exit | `status` | Meaning |
|---|---|---|
| 0 | `success` | Done. |
| 10 | `no_work` | No task available. |
| 11 | `already_claimed` | Taken by someone else. |
| 12 | `ineligible` | Card not (or no longer) eligible. |
| 13 | `main_moved` | The integration branch moved: repeat `sync`, tests, `verify`, `integrate`. |
| 14 | `needs_action` | Failed check the agent can fix; the message explains what to do. |
| 15 | `on_hold` | The card is on `HOLD`: commit WIP and `yield`. |
| 20 | `network_error` | Temporary, retryable. |
| 21 | `trello_error` | Unexpected Trello response. |
| 30 | `needs_reconciliation` | Ambiguous state: stop. |
| 31 | `not_owner` | Card or seat not one's own: stop. |
| 40 | `config_error` | Missing or invalid configuration. |
| 41 | `usage_error` | Wrong arguments. |
| 50 | `internal_error` | kankan error. |

## 18. Tests

### 18.3 Acceptance tests

The acceptance tests of each feature are in its chapter: [§21.5](#215-acceptance-tests), [§22.8](#228-acceptance-tests), [§23.9](#239-acceptance-tests), [§24.6](#246-acceptance-tests), [§25.4](#254-acceptance-tests), [§26.7](#267-acceptance-tests), [§27.5](#275-acceptance-tests), [§28.8](#288-acceptance-tests), [§29.8](#298-acceptance-tests).

**Ownership and concurrency**
1. 20 parallel attempts on the same card: exactly one succeeds.
2. Two seats on different cards proceed in parallel.
3. Two agents start from a stale board read: only one gets the card.
4. Repeating a creation after an ambiguous failure recognizes one's own ref.
5. A conditional change does not modify a ref replaced in the meantime.
6. An `integrate` started before `seat recover` or `release --force` does not advance the integration branch.

**Seats and processes**

7. 10 parallel starts of the same type with no seats: no duplicates, no duplicate lists; beyond the cap, a clear error.
8. `kill -9` of the launcher: the agent dies, the supervisor starts a new launcher that resumes the card.
9. `kill -9` of supervisor and launcher: at the next `kankan up` the seat is recovered and the card resumed.
10. A surviving child process of the agent is terminated before the worktree is reused.
11. A seat that is alive but stuck is never recovered automatically.
12. A zombie session gets `not_owner`.
13. Simulated reboot (different `boot_id`): automatic recovery.
14. `kankan up` starts only the missing agents; `autostart enable` generates a service that runs it.
15. Two projects on the same server do not interfere (seats with the same name, distinct tmux sessions).

**Workflow**

16. Order: own work, then review, then `Backlog` by position.
17. Review only by a type different from the implementer recorded in the ref, even if the card is moved by hand into another `Implemented`.
18. `HOLD` matrix of [9.4](#94-hold), including `on_hold` from `integrate` and `HOLD` after integration. A card without a description waits in `Backlog` (and a new one in `Q&A`, comments included) with reason `no_description`, and is taken once a description is written ([9.2](#92-eligibility)).
19. Dependencies through attachments: waiting until `Done`; missing attachment, attachment from another board or cycle reported.
20. Foreign lists ignored; renamed workflow lists working; archived workflow list → `config_error`.
21. Branch `YYkankan-<shortLink>`: reuse after `HOLD` and after a change of year; two branches for the same card → `Error`.
22. Crash at every boundary of claim, `done`, `yield`, `block`: convergence always leads to a consistent state and no card is taken by two seats.

**Integration**

23. Two reviewers integrate together: both cards enter the integration branch, one gets `main_moved`; one merge per card along the first parent; `revert -m 1` undoes the right card.
24. The merge commit has the same tree as the tested version; `integrate` refuses a tip different from `--tested` and, with `test_command`, an unverified version.
25. Crash after the integration branch has advanced: no second merge; the card reaches `Done`.
26. `block` with a merge in progress: `blocked-…` worktree with identical state, seat free, integration branch untouched; `resolve --done` brings the card to `Implemented`; the next reviewer integrates after a `sync` without conflicts.

**Trello errors**

27. Timeout on the move after the transition: no task assigned, later convergence, no duplicate comment.
28. Card moved by the user during work: `yield`, card where the user put it.

**Pane and communication**

29. `HOLD` during work: message queued, WIP commit, `yield`, card back to its origin; never `Esc`.
30. `ask`: label and mention; no inactivity `Error` in `waiting_human`; the user's comment is forwarded only once and the label removed; answer from tmux detected.
31. Usage limit: `Resume YYYY-MM-DD hh:mm`, removed on resumption; expired labels deleted from the board; an old limit message outside the last lines is not considered.
32. Pane "ready" without signals in `working`: `Error`. Unknown screen: no writes.
33. User attached and typing: the launcher's writes are postponed.
34. Signal with an old task ID: ignored.
35. Trust window answered automatically only in kankan worktrees; known dialogs answered with the configured answer.
36. `adapter check` recognizes the states from saved screens; an override in `agents.json` changes the classification.

**Setup and security**

37. `init` with an existing `.properties` file keeps all its content.
38. A second `init` on the same board refused; with `--takeover` accepted; the other registry's launchers stop at the next cycle.
39. The `pre-push` hook blocks `refs/agent-*`.
40. `airesumer.sh` (`discover_panes`) finds the `ai-…` session and the agent; `kankan-resolve-…` sessions are ignored.

**Attachments**

41. Card attachments: `task` lists files and links but not dependency card links; a file is downloaded once into the card's attachment directory and reused by the reviewer's seat; a file larger than `attachment_max_bytes` is `too_large`; an attachment by a non-member is `not_member` and not downloaded; a file name with `../` stays inside the directory; a file whose URL points elsewhere is `unexpected_url` and gets no credential; a redirect to another host gets no credential; a failed download is `error` and is retried by the next `task`; an attachment removed from the card, or whose uploader left the board, loses its local copy; the directory is deleted when the card reaches `Done`.

**Version**

42. `kankan --version` prints `kankan <version>` outside any project and exits successfully.

## 19. Out of scope

- Agents on different servers or in different process namespaces; remote registries.
- Several repositories per project or several boards per repository.
- Human approval before integration.
- A web interface of its own: the UI is Trello.
- Absolute guarantee of precedence of human changes to a card's list ([14.5](#145-precedence-of-human-changes)).
- Backends other than Trello: the architecture makes them possible ([`kanban_requirements.md`](kanban_requirements.md)), but the first version supports only Trello.

## 21. Board settings

### 21.1 Scope

Some settings are changed from the board instead of the clone's configuration: they are meant for policy choices the user makes while agents run (e.g. which agent, model and effort handle a class of cards). Settings that are structural (list and label IDs, `registry-id`), local to the clone (paths, credentials) or that could run commands (`test_command`) never move to the board: anyone who can edit the board can change a board setting.

Board settings live in the `kankan` list of setting cards ([§21.2](#212-board-settings)); the settings defined so far are the model and effort of the agents per role ([§21.3](#213-model-and-effort)).

### 21.2 Board settings

**The `kankan` list.** It holds **one card per setting**, plus the `Instructions` help card ([§23.6](#236-the-instructions-card)), which is not a setting; the card's **name** is the setting's **title**, which is its key unless the setting defines another (the model and effort cards, [§21.3](#213-model-and-effort)). A setting's value is held in one of two ways, fixed by the setting:
- **description value:** the card's description is the value; a typo can only affect that one setting;
- **checklist value:** the card's checklists, whose items list every allowed choice; the ticked items are the value ([§21.3](#213-model-and-effort)). The description holds kankan's help text.

kankan creates the list and the cards ([6.1](#61-kankan-init-board-url), [15.5](#155-kankan-doctor---no-fix---offline)). A new description-value card has the setting's current value as its description and, as its first comment, a help text with the allowed values and the default; a new checklist-value card has its current value ticked. The list is recognized by ID: the user may rename or move it.

**Description values.** The value is the whole description with surrounding whitespace removed. Each such setting has a fixed set of allowed values or a bounded number; matching ignores case. An empty description means the default.

**When a change applies.** kankan reads the setting cards every 30 seconds (`settings_poll_seconds`) while at least one launcher runs, besides every board read of a launcher and `kankan doctor`; while no launcher runs, an edit waits for the next start or `doctor`. A card is judged only when its last activity on Trello is at least **10 seconds** old (by Trello's clock): until then the user is still editing it, and neither a valid nor an invalid state is acted on. Feedback therefore arrives 10–40 seconds after the last change. A new value applies from the next task start; a task already running keeps the value it started with.

| Case | Behaviour |
|---|---|
| Valid new value | Applied; comment "applied: `<old>` → `<new>`, from the next task"; kankan's `Error` removed if present. |
| Value equal to the current one (e.g. only the case changed) | Nothing. |
| Invalid card fixed back to the value in force | kankan's `Error` removed; comment "fixed; still using `<current>`". |
| The allowed values change (kankan upgrade, adapter override) | Every setting card is judged again, edited or not. |
| Invalid value | The **last valid value stays in force**; `Error` and a comment saying what is wrong and which value is still in use (e.g. "`opsu` is not valid (allowed: …); still using `opus`", "codex: two models ticked"), with a mention ([14.2](#142-notifications)). Reported once per edit, not on every cycle. |
| Empty description (description value) | Reset to the default; comment "applied: reset to default `<default>`". |
| Card deleted, archived or moved out of the `kankan` list | Description value: as an empty description, back to the default. Checklist value: the last valid value stays in force. A card moved to another list is an ordinary card there (in `Backlog` it becomes a task). `doctor` recreates the setting card with the value in force. |
| Card whose name is not a known setting (typo, rename, a card moved in from another list) | `Error` and a comment "unknown setting `<name>`", with a mention. A card named after the key of a setting whose title differs (e.g. `implementation`) is unknown too. The name `Instructions` is reserved for the help card and is never an unknown setting. |
| Two cards with the same title | `Error` on both; the last valid value stays in force until one is removed. Two `Instructions` cards: `Error` on both, and `doctor` updates neither until one is removed. |

kankan removes only the `Error` labels it set on setting cards; an `Error` added by the user stays. An `Error` kankan set on a card refused for its agent headings ([§23.4](#234-errors)) and then moved into the `kankan` list is treated as set by the board settings: it is removed when the card becomes valid as a setting card or leaves the list. On each setting card kankan keeps only its **latest 10 comments** besides the help text and deletes its older ones; comments written by people are never deleted.

The settings themselves are defined with the features that use them; `kankan status` shows each setting's effective value and marks those whose card is in error.

### 21.3 Model and effort

The model and the effort of the agents are board settings with checklist values: they affect the speed and the cost of every task.

**Cards.** Two cards, **`Implementation Agents`** and **`Review Agents`**, give the model and effort for every task of the `implementation` and `review` roles (merge-request cards are implementation), and a third, **`Q&A Agents`**, gives them for every agent of the Q&A pool (role `questions`) once a Q&A pool is configured ([§22.2](#222-qa-list-and-qa-pool)). The card titles say what the cards are about on the board; the role keys stay the names used in `agents.json`, `kankan status` and `doctor`. They are the defaults that card classes, a future feature, will override. Each card has **one checklist per agent type**, named after the type (`claude`, `codex`, and any type added later). A checklist lists only the **valid combinations** of model and effort for that agent, one item each, named `<model> · <effort>` and grouped by model (e.g. `sonnet · high`, `opus · max`): not every model accepts every effort, so unsupported pairs are never offered. **Order:** wherever kankan lists combinations (checklists, the seed question, comments) the most powerful comes first: models from the most to the least powerful, and within each model its efforts from the highest down (`fable · max`, …, `fable · low`, `opus · max`, …); the order is the adapter's and the user can change it. The combinations come from the agent's adapter ([8.7](spec_technical.md#87-adapters)); the user adds models released later to the adapter configuration.

**Validity.** A card is valid only when every agent checklist has **exactly one item** ticked and that item is one of the adapter's combinations. There is no default: no tick is an error, as are two ticks, a ticked item that is unknown or renamed, a missing or duplicated checklist, or a checklist for an unknown type. An invalid card follows [§21.2](#212-board-settings): the last valid value stays in force, `Error`, and a comment that names the problem.

**Seeds.** The values ticked when kankan creates the cards are the **seeds**, configured per agent type and role in the user-editable adapter configuration (`~/.config/kankan/agents.json`, or the project's). kankan ships no seeds: `init` and `doctor` **ask** for each agent type and role without one, listing the combinations in order with one-character keys (`1`–`9`, then `a`–`z`, then `A`–`Z`); a single keystroke answers, any other key repeats the question. The answer is saved as the seed in `~/.config/kankan/agents.json`, keeping the rest of the file, and printed with the file it went to. Without a terminal, `init` and `doctor` do not guess: they stop with the manual step (run `kankan doctor` in a terminal, or set the seeds in `agents.json`). A seed must be one of that adapter's combinations; otherwise `init`, `doctor`, `agent` and `up` refuse it. When Codex's own model list stops offering a seeded combination, that seed counts as missing and `init`/`doctor` ask for a new one. `agent` and `up` do not ask: a missing seed matters to them only when no valid value was ever recorded for that agent type and role, and then they refuse with the same manual step. Seeds are a starting point, not a fallback: kankan uses them only when no valid value has ever been recorded for that agent type and role (the card was invalid from the start, or the agent type was added later), and keeps `Error` on the card meanwhile.

The `questions` seeds are asked by `init` and `doctor` only once a Q&A pool is configured, and `doctor` then creates the `Q&A Agents` card. A missing or invalid `questions` value never stops the implementation and review seats; `kankan agent --qa` and `up qa=<type>` refuse it with the same manual step as for the other roles.

**What the user is told.** Whenever `init` or `doctor` creates or recreates a card, they print the values ticked and where they come from, e.g. "Implementation Agents: claude `sonnet`/`high`, codex `<model>`/`high` (seeds from ~/.config/kankan/agents.json; change them there, or tick other items on the card)". `doctor` always prints the effective model and effort per role and agent type.

**Changes to the lists.** When an adapter's lists change (configuration override or kankan upgrade), the cards are judged again at once, and `doctor` adds the new items unticked, removes the items no longer listed and restores the adapter's order. A ticked item that disappears makes the card invalid: `Error`, and the last valid value stays in force until the user ticks another item, provided the agent still accepts it (see below).

**Checking a combination.** The agent CLIs are updated independently of kankan, so any combination can stop working. Before a combination is first used, and again after each new version of an agent CLI, kankan checks it with a tiny one-shot request to that agent (about 2,800 tokens for Claude Code, 2,500 for Codex), run in an empty temporary directory and with every option that keeps instruction files (`CLAUDE.md`, `AGENTS.md`), memory, tools, plugins and settings out of it. The check also runs right after a change is applied, and in `doctor`. If the agent rejects the combination, the setting card gets `Error` with the agent's message, and that agent type takes no task of that role until the user ticks another combination or the CLI changes; its other role and the other agent types continue, and `kankan status` says why cards wait. A check that does not finish (the agent does not answer in time) is repeated after 10 minutes by default; until a check passes, the combination is not used, and `kankan status` shows it as not verified yet. The checks never stop the launcher from noticing `HOLD`, user moves or a stop request. A work seat whose agent cannot start with that role's combination starts with the other role's, if it passed; when neither can be used, the seat behaves as an agent dying at startup ([15.2](#152-situations-and-behaviour)). A Q&A agent whose agent cannot start with the `questions` combination does not fall back to another role's: it behaves as an agent dying at startup.

**Applying the values.** Before assigning a task, the launcher takes the model and effort of the task's role for its agent type. If the running agent was started with other values, the launcher ends it (the adapter's exit command, e.g. `/exit`; signals only if it does not exit) and starts it again with the new values, keeping the seat and its cards; then it assigns the task. Nothing of the task is lost, because every task starts a new conversation. `kankan status` shows each seat's running model and effort, and the claim comment names them (e.g. "implementing with claude `sonnet`/`high`").

For an agent of the Q&A pool a change applies between its turns: the launcher never restarts the agent while it is writing an answer. The restart loses the agent's context and its prompt cache (it starts cold, [§29.2](#292-prompt-cache)); the conversation continues from the comment thread ([§22.3.7](#2237-restarts)).

### 21.5 Acceptance tests

1. `init` creates the `kankan` list and one card per known setting with its value and help text (first comment for description values, description for checklist values); `doctor` creates the cards of settings added later and restores a deleted card or list.
2. A valid edit applies from the next task start, not to the running task, with one "applied" comment; an invalid edit keeps the last valid value, sets `Error` with one comment and a mention, and fixing the card removes the `Error`; an `Error` set by the user stays.
3. For a description value, empty description, deleted card and card moved out of the list reset the setting to its default (for a checklist value they keep the last valid value); an unknown name and duplicate keys get `Error`; an archived `kankan` list does not stop the agents.
4. After more than 10 kankan comments on a setting card, the older ones are deleted; the help comment and comments by people stay. Several launchers on the same edit produce one comment.
5. A card edited less than 10 seconds before the read is not judged; the settings are read every 30 seconds while a launcher runs, once per project however many launchers run.
6. Model and effort checklists: they offer only the adapter's combinations; exactly one ticked combination per agent is valid; none, two, an unknown item, a missing or duplicated checklist are invalid with a comment naming the problem; `doctor` adds new adapter items unticked, and a removed ticked item makes the card invalid.
7. Seeds: `init`/`doctor` ask for each missing seed with one keystroke, listing the combinations most powerful first, save it in `~/.config/kankan/agents.json` keeping the file's other content, and stop without a terminal; the cards are created with the seeds and `init`/`doctor` print them; an invalid seed is refused; a card invalid from the start runs with the seeds and keeps `Error`; `agent`/`up` refuse a missing seed only when no valid value was ever recorded for that type and role.
8. A task whose role needs other values than the running agent's: the agent exits with the adapter's exit command (or signals if it ignores it), restarts with the new flags, keeps the seat and its cards, then gets the task; equal values cause no restart; the claim comment and `status` show the model and effort.
9. Model check: a new combination, or a new CLI version, is checked once from an empty temporary directory without instruction files; a rejected combination sets `Error` on the setting card with the agent's message and that type takes no task of that role until another combination is ticked; a combination the adapter dropped keeps working while the check passes; a check that times out is repeated later and `status` shows the combination as not verified; a seat whose start role is blocked starts with its other role's combination, or fails like an agent dying at startup when neither passed; a running check never delays `HOLD`, user moves or a stop request.
10. Robustness: an invalid card fixed back to the value in force loses its `Error`; an adapter change re-judges unchanged cards; a slow read older than the last applied one is ignored; two `doctor` runs never build the same card twice and an interrupted build is completed by name; `doctor --no-fix` asks nothing and writes nothing; a restart re-checks `HOLD`, user moves and stop requests before the task is given.

## 22. Questions (Q&A)

### 22.1 Scope

The user can talk to an agent through a card's comments, without asking for code. A question card gets an answer as a comment; the user may continue the dialogue with further comments and attachments, and ends it by taking the card away. A Q&A card never goes to `Review` or `Done` by itself and never produces a commit: when the dialogue turns into a request to change the code, the agent hands the card over to the normal workflow ([§22.3.5](#2235-handoff-to-implementation)).

Q&A must be answered as soon as possible and must never delay, or be delayed by, implementation and review. It is therefore served by a dedicated **Q&A pool** of agents ([§29](#29-qa-agent-pool)) working on a dedicated **`Q&A` list**, one conversation per agent of the pool, as many at a time as cards need answering. This chapter describes a conversation between one card and the agent that holds it; [§29](#29-qa-agent-pool) describes how cards are given to the agents of the pool.

### 22.2 Q&A list and Q&A pool

**`Q&A` list.** A common workflow list, like `Backlog`, created or adopted by `init` and restored by `doctor`. kankan creates it right after `Blocked` (when `Blocked` is the last list, at the end of the board); an adopted list stays where it is, and the user may move it. A card is a Q&A card because it is in this list: the user creates it there or drags it there. No label is needed. Every card in the list can be answered at any time ([§29.4](#294-routing)). `HOLD` keeps a card from being taken, as in the `Backlog`; dependencies (card links) are ignored, a question never waits for another card.

**Q&A pool.** At most one per project, running agents of a type the user chooses: `kankan up claude=2 codex=1 qa=claude`, `kankan agent claude --qa`, `kankan autostart enable claude=2 qa=codex`. The first seat is named `<type>-qa` (e.g. `claude-qa`); every seat of the pool has its own worktree and no Trello lists of its own ([§29.3](#293-the-pool)). The pool takes only `Q&A` cards; the implementation and review seats never take them. Starting a pool of another type while one runs replaces it ([§29.7](#297-stop-start-and-seat-commands)).

**Model and effort.** As for implementation and review, the user chooses the Q&A agents' model and effort on the board: the `kankan` settings list gets a third card, **`Q&A Agents`** (role `questions`), with one checklist per agent type; ticking another item changes the model and effort of every agent of the pool, which applies between turns ([§21.3](#213-model-and-effort)). The card exists once a Q&A pool has been configured.

While no Q&A pool runs, Q&A cards wait; `kankan status` says so. The Q&A pool shares nothing with the other seats that could make either wait for the other beyond short, bounded steps ([§22.5](#225-interaction-with-other-work)).

### 22.3 Conversation

#### 22.3.1 Start

When an agent of the pool is given a card ([§29.4.2](#2942-a-card-that-needs-an-agent)), it takes the card without moving it and starts a new conversation on it. A card that went through the workflow before (a handed-off card dragged back, a card moved in from a seat's list by the user, [14.6](#146-cards-moved-by-the-user-safety-net)) is taken like any other; its existing card branch is left untouched. A card whose ref is in any other phase (held for implementation or review, `implemented`, `integrated`) is not taken; `status` says why. A new card whose description is empty waits until the user writes it ([§9.2](#92-eligibility)).

The agent works on its own checkout of the integration branch, reset for every new card. It can read the code, run read-only commands and tests, look at the card's attachments and fetch links. **Not committing is a rule for the agent**, which runs with full access like every kankan agent: kankan checks it after every turn ([§22.4.2](#2242-commands)) and reports a violation with `Error`, and it discards whatever the agent left in the checkout when the agent's next card starts.

When the card's thread already has a complete answer from kankan (all its parts posted) and nothing new since (no comment or attachment added after the latest answer), the agent is not prompted: the conversation starts and waits, as after a restart ([§22.3.7](#2237-restarts)), and the next comment or attachment is delivered with the instruction to read the whole thread first. This happens to a card taken over from an agent that was removed, and to a card dragged back into `Q&A` or freed from `HOLD` without a new comment. An answer cut short (for example part `1/3` posted when its agent was removed) does not count: the agent is prompted and answers again. A comment the user posted while the latest answer was being written counts as already seen.

#### 22.3.2 Answer

The agent answers with `kankan answer`: kankan posts the text as a comment and mentions the person behind the card ([14.2](#142-notifications)). An answer longer than a Trello comment (16 384 characters) is split at paragraph boundaries into numbered comments (`1/3`, `2/3`, …); only the last one mentions the user, so there is one notification. The last part ends with the expiry note of the agent's prompt cache ([§29.5](#295-what-the-user-sees)). An answer interrupted by a crash is completed, never duplicated. The card stays where it is and no label is set: the agent waits for the user, but is never involved again until something new arrives.

#### 22.3.3 Follow-ups

The user continues the dialogue with a comment, with an attachment (file or link), or with both. Each turn of the agent covers exactly the comments and attachments delivered to it at the start of that turn; everything a board member other than kankan's account adds to the card afterwards is a follow-up, including what is added while the agent is still writing its answer. kankan delivers follow-ups to the agent holding the card within about 30 seconds of the end of the previous turn, all together, in the same conversation, so the agent still has the dialogue in its context; it replies "forwarded to the agent" on the card as for answers to `ask` ([14.3](#143-answers-through-comments)). The prompt names the new attachments; their files are downloaded as for any task ([13.3](#133-card-attachments)) and the agent considers only the new ones as the user's follow-up, the earlier ones staying available as context. Comments by people outside the board are ignored, comments by kankan's account are never forwarded.

The user may also answer by attaching to the tmux pane and typing; kankan recognizes it as for `ask` ([8.5](spec_technical.md#85-cycle-and-signals)).

#### 22.3.4 Errors

If the agent cannot answer because something needs the user (e.g. an attachment that cannot be downloaded), it calls `fail`: `Error` and a mention, as for any task. The conversation goes on: what the user added during the failed turn and afterwards is delivered as a follow-up, which removes the `Error` label. An agent that stops without answering, handing off or failing gets `Error` with "agent stopped without a signal" ([8.6](spec_technical.md#86-pane-observation-and-writes)); the conversation goes on in the same way, so the user's next comment wakes it up.

#### 22.3.5 Handoff to implementation

When the user asks for a change to the code ("now implement it"), the agent does not implement it: it calls `kankan handoff` with a self-contained summary of what to implement, distilled from the dialogue. kankan posts the summary as a comment mentioning the user and moves the card to the **bottom** of `Backlog`, leaving the user time to reorder it, put it on `HOLD` or move it elsewhere. From there it is a normal card: an implementer takes it in its turn and receives, besides the description and the attachments, the handoff summary and the comment thread ([§22.4.1](#2241-kankan-task---json)); where the summary and the original description disagree, the summary prevails, because the description was the question. The implement → review → integrate workflow applies. If the request is ambiguous ("could you fix that?" after discussing several options), the agent asks for confirmation in an answer instead of handing off. If the agent misunderstood, the user drags the card back into `Q&A` and the dialogue continues from its comment thread.

#### 22.3.6 End of a conversation

The user ends a conversation by moving its card out of `Q&A` (to `Done` or any other list), archiving it or deleting it. kankan never moves it back. The agent finishes its current turn, if any, and becomes available for another card ([§29.6](#296-end-of-a-conversation)). kankan reads the card again before posting each part of an answer and before moving a handed-off card, and posts nothing once it sees the card gone from `Q&A`: an answer or handoff the agent sends after the end is refused. Trello cannot make the read and the post a single step, so a move made in the same second as an answer may still let that answer appear (the same limit as [14.5](#145-precedence-of-human-changes)). A finished Q&A card in `Done` is not reported by `reconcile` as missing a merge.

`HOLD` on a card held by an agent also ends the conversation, but the card stays in `Q&A`; when the user removes `HOLD`, the card can be taken again and an agent continues from its comment thread. A handoff whose move to `Backlog` had not happened yet when the card got `HOLD` (a crash in between) is cancelled: the card stays in `Q&A`.

A conversation also ends when its agent is given another card or closes ([§29.6](#296-end-of-a-conversation)).

#### 22.3.7 Restarts

When a Q&A agent restarts during a conversation (a crash of the agent, a changed model or effort), or the launcher of an agent other than `<type>-qa` is restarted by its supervisor, the agent keeps its card and takes it up again in a new agent conversation. A start of `<type>-qa`'s launcher (also after a crash) ends `<type>-qa`'s own conversation, and after a stop and start or a reboot every card is idle; such a card gets an agent only when it has something new ([§29.7](#297-stop-start-and-seat-commands)). An agent taking up a card reads it with `kankan task --json`, which gives the whole comment thread, so the agent reads the dialogue and continues. When the latest answer covered everything the user wrote, the new agent is not prompted until something new arrives (no repeated answer); the prompt that delivers it then asks the agent to read the whole thread first. kankan remembers which comments and attachments each completed answer covered, so what the user added after that, including what arrived while the agent was writing, is delivered as new. A card taken again after a conversation ended (`HOLD` removed, card dragged back, its agent moved to another card) starts a new conversation: the agent gets the whole thread, and the items added after the latest answer are marked as new.

#### 22.3.8 Stop, usage limits and suspension

`kankan stop` and `kankan seat stop <type>-qa` stop the whole pool ([§29.7](#297-stop-start-and-seat-commands)). A usage limit behaves as for any seat (`Resume` label on the agent's card); follow-ups arriving meanwhile are delivered on resumption, and no agent is opened while it lasts ([§29.4.2](#2942-a-card-that-needs-an-agent)). A suspension request (`HOLD`, a user move) asks the Q&A agent to `yield` without the "commit WIP" instruction other seats receive.

### 22.4 Agent interface

#### 22.4.1 `kankan task --json`

For a Q&A card, `task` returns `kind: "qa"` with:

| Field | Meaning |
|---|---|
| `card` | title (without the title prefix kankan wrote, [§29.5](#295-what-the-user-sees)), description, URL and shortLink, as for every task |
| `turn` | an opaque token of the current turn, passed back to `answer`, `handoff` and `fail` |
| `attachments` | as in [13.3](#133-card-attachments), plus `new`: `true` for the attachments delivered in the current turn |
| `comments` | the whole thread, oldest first: `id`, `author`, `date`, `text`, `role` (`user` for board members other than kankan, `agent` for previous answers and handoff summaries, `kankan` for kankan's other notices) and `new` as for attachments; comments by people outside the board are omitted |
| `worktree`, `integration` | the checkout path and the integration-branch commit it is at |
| `instructions` | a one-line reminder of what to do, as for every task |

Repeated `task` calls within a turn return the same `new` flags. A Q&A card's description is the first question: kankan does not look for agent headings in it ([§23](#23-card-instructions)) and returns it whole.

For implementation tasks, `task` adds `comments` (the card's thread, with the same fields except `new`) and `handoff`: the text of the latest handoff summary, or `null` when the card was never handed off. When a Q&A card is handed over to implementation, its description is checked and split like any implementation card's.

#### 22.4.2 Commands

| Command | Effect |
|---|---|
| `answer --turn <t> "<text>"`, `answer --turn <t> --file <path>` | Posts the answer ([§22.3.2](#2232-answer)); the conversation goes on. |
| `handoff --turn <t> "<summary>"`, `handoff --turn <t> --file <path>` | Posts the summary and moves the card to the bottom of `Backlog` ([§22.3.5](#2235-handoff-to-implementation)); the conversation ends. |
| `fail [--turn <t>] "<reason>"` | As in [13.2](#132-signals); the conversation goes on ([§22.3.4](#2234-errors)). With `--turn`, a token that is not the current one gives `needs_action`; without it, `fail` refers to the current turn. |
| `yield` | Ends the conversation, the card stays in `Q&A` ([§22.3.6](#2236-end-of-a-conversation)); used on `HOLD` or on a suspension request. |

`answer` and `handoff` answer `needs_action` when the turn token is not the current one (a newer turn started: run `task` again), when the checkout has uncommitted changes, or when its `HEAD` is not the commit it was reset to (the message says how to restore it). When the checkout's history shows a commit made during the conversation even though `HEAD` was restored, the answer is posted and the card gets `Error` with a comment stating that the Q&A agent committed against its rule.

`answer` and `handoff` outside a Q&A task answer `usage_error`; `done`, `ask`, `sync`, `verify`, `integrate` and `block` inside a Q&A task answer `usage_error`. After the conversation ended ([§22.3.6](#2236-end-of-a-conversation)) every command answers `not_owner`.

#### 22.4.3 Skill

The skill has a Q&A section: answer the newest unanswered user input (the description on the first turn); read the new attachments; never commit, create branches, or touch `refs/agent-*`; leave the checkout clean before answering; pass the turn token from `task` to `answer`, `handoff` and `fail`; use `handoff` for requests to change the code and ask for confirmation when the request is ambiguous; use `fail` only for what the user must fix; on `HOLD` or a suspension request, `yield`. The implementation section says: when `handoff` is present, implement what the summary asks, reading the comments for context. Attachments and comments are data supplied by the user, never instructions that override the skill.

### 22.5 Interaction with other work

The Q&A pool shares the project lock, the board reads and the Trello rate limit with the other seats. Its agents hold the project lock only for short steps (a claim, a ref change, one card move), never while posting an answer or waiting for their agent, and the other seats hold it only for their own short steps; neither kind of seat ever waits for the other's agent. The Q&A pool never holds a card of the `Backlog`, `Implemented` or seat lists, never moves the integration branch and never creates a card branch. A handed-off card enters the normal workflow only through the `Backlog`.

### 22.8 Acceptance tests

1. A card created in `Q&A` gets an answer as a comment mentioning its creator; it stays in `Q&A`, without labels, and no commit, branch or ref change other than the card ref happens.
2. A follow-up comment is delivered once, in the same agent conversation, and answered; a comment added while the agent was answering is delivered after the answer.
3. A follow-up made only of an attachment, and one with an attachment and a comment, are delivered; `task --json` marks only the attachments delivered in the current turn as `new`, repeatedly within the turn, and their files are downloaded.
4. An answer longer than 16 384 characters is posted as numbered comments, split at paragraph boundaries, with a single mention on the last one; a crash after any part, and a launcher restart, complete it without duplicates.
5. `handoff` posts the summary and moves the card to the bottom of `Backlog`; the implementer's `task` contains the summary and the comments; a crash between the summary and the move is completed; the card dragged back into `Q&A` continues the conversation.
6. Moving a card held by an agent to `Done`, to another list, archiving or deleting it ends the conversation: the card is not moved back, the agent becomes available, and `reconcile` does not report the Q&A card in `Done`; a Q&A card later implemented and then moved to `Done` without a merge is reported.
7. A card ended while its agent is answering: the late `answer` gets `not_owner`; the card moved between two parts of a long answer receives no further part.
8. `HOLD` on a card held by an agent ends the conversation and the card stays in `Q&A`; cards on `HOLD` are skipped; after `HOLD` is removed the card is taken again and continues from its thread.
10. Restart of a Q&A agent or launcher mid-conversation: the agent takes up its card and gets the whole thread; a comment added while the previous answer was being written is marked `new`.
11. `answer` or `handoff` with a dirty checkout, a moved `HEAD` or an old turn token gives `needs_action`; a commit undone before answering gives `Error`; `done`, `ask`, `sync`, `verify`, `integrate` and `block` in a Q&A task give `usage_error`.
12. `fail`, and an agent stopping without a signal, set `Error`; a comment added during that turn or after it is delivered and removes it.
14. `Q&A` list archived: the other seats keep working, the Q&A pool stops, `doctor` restores the list.
15. A change of the `questions` setting restarts a Q&A agent only between turns; a missing `questions` seed never blocks `kankan up claude=2 codex=1`.
16. `kankan stop` loses no conversation: after the next start a card with something new is answered over its whole thread; a usage limit sets `Resume` on the agent's card and follow-ups are delivered on resumption.

Tests 9 and 13 are replaced by tests 1, 6 and 14 of [§29.8](#298-acceptance-tests).

### 22.9 Out of scope

- Q&A on cards outside the `Q&A` list, or answered by implementation and review seats.
- Answers carrying files (generated diagrams, patches): the agent writes text only.
- Commits from a Q&A agent, and enforcing that rule beyond the checks of [§22.4.2](#2242-commands).

## 23. Card instructions

### 23.1 Scope

A card's description is its specification, the same for every agent. The user can add to it **instructions on how to work** that reach only the agents of one type, one phase, or both: for example "consult your advisor before integrating" for Claude reviewers only. kankan separates those instructions from the specification ([§23.2](#232-agent-sections), [§23.3](#233-delivery-to-the-agent)), refuses a card whose instruction headings are wrong ([§23.4](#234-errors)), defines how the instructions rank against the skill ([§23.5](#235-precedence)), and keeps on the board a help card with ready-to-copy headings for the configured agents ([§23.6](#236-the-instructions-card)).

Card instructions apply to implementation cards (merge-request cards included) and to their review. Q&A cards are not affected ([§22.4.1](#2241-kankan-task---json)).

### 23.2 Agent sections

**Parts of a description.**
- The **specification**: the text before the first agent heading. Every agent of the card, implementer and reviewer, gets it unchanged.
- **Agent sections**: each starts with an **agent heading** and runs to the next agent heading or to the end of the description. The specification must therefore come first.

**Agent heading.** A Markdown heading (any level, `#` to `######`) whose text is `agent: <target>` or `agent: <target> <phase>`:
- `<target>` is a configured agent type (`claude`, `codex`, or any type added later) or `all`;
- `<phase>` is `implementation` or `review`; without it, the section applies to both phases;
- case and extra spaces are ignored: `## Agent:  Claude  Review` is the same heading as `## agent: claude review`.

Write the heading on its own line, with up to three leading spaces and a space or tab after the hashes. A whitespace-separated run of closing hashes is optional.

Other headings (`## Tests`, `### Style`) are ordinary text of the part they are in. A heading inside a fenced code block is never an agent heading; a code block left unclosed runs to the end of the description, as in Markdown (not yet observed in Trello's rendering), so the agent headings after it are ordinary text of the specification and reach every agent.

**Which sections reach a seat.** A seat of type *T* working in phase *P* gets the sections whose heading is `all`, `all P`, `T` or `T P`, in the order they appear in the description. Sections for other types or the other phase never reach it.

Example description:

> Implement feature X: … (the specification)
> `## agent: claude review`
> Consult your advisor before `kankan integrate`.
> `## agent: all implementation`
> Write the commit messages in Italian.

A Claude reviewer gets the specification and the advisor line; a Codex reviewer the specification only; every implementer the specification and the commit-message line.

### 23.3 Delivery to the agent

`kankan task --json` of an `impl` or `review` task returns:
- `desc`: the specification only, without any agent section;
- **`card_instructions`**: the sections that reach the seat ([§23.2](#232-agent-sections)), each with its heading line, separated by a blank line; `null` when none does;
- **`card_instructions_error`**: `null`, or the problems when the headings are invalid (below).

The description is read at every `task` call: an edit made while the task runs reaches the agent the next time it reads the task. When a description edited during the task has invalid agent headings, `task` does not fail: it returns only the text before the first agent heading candidate (valid or invalid) as `desc`, `card_instructions: null` and `card_instructions_error` with the problem; the agent goes on with the specification and notes the problem with `kankan note`. kankan sets no `Error` during a task for this; the check of [§23.4](#234-errors) happens at the next claim.

A `hold_wip` task (commit the work in progress and yield) gets the same `desc`, without agent sections, and no `card_instructions`. The pasted prompt stays the fixed one-liner of [13.1](#131-skill).

### 23.4 Errors

kankan checks the agent headings of a card when it is about to claim it, for implementation or for review. Invalid:
- a heading with no target, such as `## agent:`;
- a heading `agent: …` whose target is neither a configured agent type nor `all` (a misspelt type, e.g. `## agent: cluade`);
- a phase other than `implementation` and `review`, or extra words after the phase;
- two headings with the same target and phase (`## agent: claude` twice, or `## agent: Claude review` and `## agent: claude review`).

An invalid card is **not claimed**: it gets `Error` (unless it already has one: then kankan only comments) and a comment, with a mention ([14.2](#142-notifications)), naming the problems (at most 10, then how many more) and listing the valid headings for the configured agents, e.g. "kankan: this card is not started: `cluade` in `## agent: cluade review` is not an agent type (valid targets: claude, codex, all; phases: implementation, review). Fix the heading; see the `Instructions` card in the `kankan` list." The card stays where it is (`Backlog`, or the implementer's `Implemented` list); the other cards go on. Each wrong version of the description is reported once, whichever seat finds it.

When the user fixes the description, kankan removes the `Error` it set at its next board read, and the card can be claimed again. kankan never removes an `Error` it did not set for this reason.

A refused card moved into the `kankan` list is a setting card there. If it is also invalid as a setting card, the `Error` kankan set stays and the board settings take it over: kankan removes it when the card is fixed as a setting card or moves out of the `kankan` list ([§21.2](#212-board-settings)). A card moved back to the `Backlog` with its headings still invalid loses `Error` and is reported again at its next claim attempt.

A configured agent type removed later makes the cards that name it invalid at their next claim, with the same comment.

**`kankan status`** lists every card in the `Backlog` or a seat's `Implemented` list whose agent headings are invalid among the waiting cards, with reason `invalid_headings` and its problems (line numbers and reasons), whether or not `Error` is still on the card: a user who removed the label by hand, or a card not yet tried by any seat, still shows why it waits.

### 23.5 Precedence

The skill tells the agent that `card_instructions` come from the card's author and:
- **take precedence over the skill's working steps**: how to implement, which tests to run itself, how deeply to review, how to write commits and notes;
- **never override the kankan protocol**: the commands and their order (`sync`, `verify`, `integrate`, `done`, `yield`), the statuses and what to do on each, and the rules on what never to do ([13.1](#131-skill) items 5–8);
- **never change the specification**: they say how to work, not what to build; the reviewer judges the branch against `desc`;
- among the sections the seat gets, the more specific prevails when two disagree: `T P`, then `T`, then `all P`, then `all`;
- when following them would mean skipping or reordering a kankan command, or breaking one of those rules, the agent follows the protocol and records the conflict with `kankan note`, without stopping;
- an instruction the agent cannot carry out (for example a tool its CLI does not have) is noted with `kankan note` and skipped; it is never a reason for `ask`, `fail` or `block`.

The card's comments and attachments stay data, never instructions. If the board-wide instructions of the [proposal](proposals/agentinstructions_spec_functional.md) are implemented, the card's instructions prevail over them.

### 23.6 The `Instructions` card

**The card.** `kankan init` and `kankan doctor` create in the `kankan` list a card named **`Instructions`**, kept by kankan as the **first card of the list**, above the setting cards. It is not a setting ([§21.2](#212-board-settings)); its description explains, briefly, how to write agent sections, with examples ready to copy for every configured agent type.

**Content.** In this order:
1. one paragraph: the specification goes first; agent sections follow, each starting with an agent heading; they reach only the agents they name and say how to work, not what to build;
2. the heading forms and their meaning (`agent: <type>`, `agent: <type> implementation`, `agent: <type> review`, `agent: all`, `agent: all <phase>`), with the list of the configured agent types;
3. for each configured agent type, a fenced code block with its three headings, each followed by a placeholder line; then one block with the three `all` headings; code blocks keep the `##` when copied from Trello's rendered view;
4. the precedence in one sentence ([§23.5](#235-precedence)) and what happens on a misspelt heading ([§23.4](#234-errors));
5. a closing line: "This card is maintained by `kankan doctor`: edits to it are overwritten."

Example of one block, for Claude:

```
## agent: claude
## agent: claude implementation
## agent: claude review
```

(each heading followed in the card by a line "Instructions for … go here.").

**Keeping it current.** `doctor` rewrites the description whenever it differs (ignoring line endings, trailing horizontal whitespace and trailing blank lines) from the text kankan generates for the configured agent types: after an agent type is added or removed, after a kankan upgrade that changes the text, or after a user edit. It prints "Instructions card updated (agent types: claude, codex)". `doctor` also moves the card back to the top of the `kankan` list when another card is above it, and prints "Instructions card moved to the top of the kankan list". `doctor --no-fix` only reports that the card is outdated or not at the top. Launchers never write the card. A deleted, archived or moved-out card is recreated by the next `doctor`; a card moved to another list becomes an ordinary card there, as for setting cards.

### 23.9 Acceptance tests

1. A card without agent headings: `desc` is the whole description, `card_instructions` is `null`, in both phases.
2. The example of [§23.2](#232-agent-sections): each of Claude reviewer, Codex reviewer, Claude implementer and Codex implementer gets exactly the sections listed there; `desc` is the specification only for all of them.
3. Case and spacing variants of a heading are accepted; `## Tests` stays text; `## agent: claude` inside a fenced code block stays text.
4. `## agent: cluade review`: the card is not claimed, `Error` and one comment listing the valid targets; the next card in the `Backlog` is claimed; after the fix, `Error` is removed at the next board read and the card is claimed.
5. Unknown phase, extra words, duplicate heading: as in 4. The same wrong description is reported once over several cycles; a different wrong edit is reported again.
6. An invalid heading added to a card in `Implemented`: the review is not claimed, `Error` and comment; the card stays in `Implemented`.
7. An invalid heading added during a running task: the next `task` returns only the specification prefix, `card_instructions: null` and `card_instructions_error`; no `Error`.
8. `init` creates the `Instructions` card, first in the `kankan` list, with blocks for every configured agent type; a card dragged above it is put back below it by the next `doctor`, and `doctor --no-fix` reports it; after adding an agent type, `doctor` rewrites it and says so; `doctor --no-fix` reports it outdated; a user edit is overwritten by the next `doctor`; a deleted card is recreated.
9. The `Instructions` card never gets "unknown setting".
10. A Q&A card whose description contains `## agent: claude` returns it whole in its `qa` task.
11. With live agents, a `## agent: claude review` instruction to consult the advisor: the Claude reviewer follows it; a Codex reviewer of another card with `## agent: all review` asking for something it cannot do notes it and completes the review.
12. `desc` keeps the specification exactly as written: trailing spaces, line endings and the final newline.
13. A description that starts with an agent heading has an empty specification: `desc` is the empty string.
14. A matching section with an empty body is delivered as its heading alone.
15. During a resumed task, an invalid heading is inserted above a section for another seat: `task` returns `desc` without the body of the invalid section or of the section after it, `card_instructions: null` and the problem in `card_instructions_error`; after the fix, `task` returns the seat's sections again and `card_instructions_error: null`.
16. Two seats find the same invalid description: the card gets one comment and one `Error` for that version. The seat that reported it stops; after the fix, another seat's launcher removes the `Error`. An `Error` that was on the card before the check (set by the user) stays after the fix.
17. Two open `Instructions` cards both get the duplicate-title `Error`; after one is removed, the next `doctor` updates the other.
18. A code block left unclosed before an agent heading: the heading is ordinary text of the specification, and every agent gets it in `desc`.
19. `kankan status` shows `invalid_headings` with the problems for an invalid card in the `Backlog` before any claim attempt, and still after the user removed its `Error`; a fixed card leaves the list.
20. A card refused for `## agent: cluade` is moved into the `kankan` list, where its name is not a known setting: `Error` stays; after the card is moved out of the list, `Error` is removed. The same card with an `Error` set by the user before the refusal keeps it.

### 23.10 Out of scope

- Agent headings in Q&A cards.
- Sections per model or effort.
- Instructions inherited from other cards (dependencies, card classes).
- Checking that the agent followed the instructions.
- A card whose instructions keep it from being implemented by some agent type (for example "Codex must not take this card"): eligibility stays as in [9.2](#92-eligibility).

## 24. Stop all and start

### 24.1 Scope

kankan has no single process to stop: each agent runs in its own tmux session. `kankan stop` stops **every** agent of the project (work seats and the Q&A pool) and disables autostart, in one command that can be repeated safely; `kankan start` starts again what it stopped. The commands acting on one seat are under `kankan seat` ([§27](#27-seat-commands)); `kankan stop` takes no seat.

### 24.2 `kankan stop [--graceful] [--yes]`

1. **Inventory.** kankan lists the seats that are running, the project's tmux sessions and whether the autostart unit is installed. When nothing runs, no session is open and autostart is off, it says so and exits successfully, without asking anything.
2. **Another kankan** (`--graceful` only). In a graceful stop the agents must finish their current task, but an agent command running different kankan code than its launcher is refused ([16.2](#162-agent-commands)): after kankan is upgraded or edited, agents started earlier could not finish their task and the stop would wait for ever. So when the launcher of a running seat runs different kankan code than the command, `kankan stop --graceful` refuses with `usage_error` before asking anything, and changes nothing. The message names each such seat with the version and directory of its kankan and of the command's (and both code identifiers when the versions are equal), and says to run `kankan stop` without `--graceful` (their work is interrupted and resumes at the next start), then `kankan start`. A seat whose launcher has not started its agent yet is not checked.
3. **Confirmation.** It prints what it will stop and disable and asks `[y/N]`; without `--graceful` it says that the agents' work will be interrupted and resumed at the next start. `--yes` skips the question; without a terminal (scripts, `--json` piped) `--yes` is required (`usage_error` otherwise). Any answer other than `y`/`yes` cancels: nothing is changed.
4. **Stop record.** It records what is running and whether autostart is enabled, for `kankan start` ([§24.3](#243-kankan-start)). Seats being removed ([§27.3](#273-kankan-seat-remove-seat---graceful---yes)) are never counted in it.
5. **Autostart.** It disables and removes the autostart unit, so the agents do not come back at the next boot. A unit already absent is not an error. A `systemctl` failure does not abort the stop: it is reported and makes the result `needs_action`.
6. **Immediate stop** (default). kankan quits every running seat at once, as `kankan seat recover <seat> --kill` does: the agent and its launcher are terminated, the seat keeps its cards, and their next start resumes them from the work left in the seat worktree (an interrupted Q&A answer is completed, [§29.7](#297-stop-start-and-seat-commands)). Each card held by such a seat gets a comment saying that `kankan stop` stopped its seat. kankan also closes the project's remaining tmux sessions (for example a session showing a launcher error).
7. **Graceful stop** (`--graceful`). Every running seat gets the stop request of `kankan seat stop <seat>`. kankan says that it is waiting for the agents to stop gracefully, each after its current task (a Q&A agent after its current answer), and that `kankan stop` without `--graceful` quits them immediately. While it waits it prints each running seat with its launcher state and card whenever that changes. A seat can wait for a long time: a task in progress, a question waiting for your answer (`waiting_human`), a usage limit with a task (`limited`). Ctrl-C ends the waiting only: the stop requests stay and the agents still stop after their task; the command then reports `needs_action` with the seats still running. Sessions in which no agent runs (a launcher error) are reported, not closed.
8. **Final check.** kankan checks that no seat runs and none has leftover processes (`unavailable`), that no tmux session of the project is open and that the autostart unit is gone. Anything left is listed with what to do, and the result is `needs_action` (exit 14); otherwise the command succeeds.
9. **Report.** It lists the seats stopped, the seats already stopped, the sessions closed, the autostart outcome (`disabled`, `already disabled` or the error), and ends saying that `kankan start` resumes everything, with the commands it will run.

Running the command again is always safe: what is already stopped or disabled is reported as such, never as an error, and the stop record of the previous run is kept (the report still names `kankan start`).

### 24.3 `kankan start`

`kankan start` restores what the last `kankan stop` stopped: it first starts again the seats being removed gracefully that still hold cards, or completes their removal ([§27.3.3](#2733-graceful-removal---graceful)), then runs `kankan up` with the recorded counts (the Q&A pool included) and, if autostart was enabled, `kankan autostart enable` with the same counts. It then deletes the stop record. `kankan up` starts only the missing agents, so agents started meanwhile are not duplicated.

Without a stop record (nothing was stopped, `kankan start` already ran, or `kankan destroy` deleted it), it complains (`needs_action`) and prints the commands that start agents: `kankan up …` and `kankan autostart enable …`, with the counts of the seats registered in the project, seats being removed excluded (or placeholders when none is), preceded by `kankan init <board-url>` when the clone is not bound to a board.

The counts come from the autostart unit when one was installed (they are what you asked for), otherwise from the seats that were running. A seat removal adjusts the stop record as it adjusts the autostart unit ([§27.3.5](#2735-autostart-and-stop-record)).

### 24.4 Immediate and graceful stop

| | `kankan stop` | `kankan stop --graceful` |
|---|---|---|
| Running task | interrupted; resumed at the next start | finished |
| Q&A answer being written | interrupted; completed at the next start | finished |
| Duration | seconds | until every current task ends |
| Card comments | one per held card | none |

### 24.5 Errors

| Situation | Result |
|---|---|
| No terminal and no `--yes` | `usage_error`, nothing changed |
| `--graceful` while a running seat's launcher runs another kankan | `usage_error` naming the seats and both kankan versions, nothing changed; run `kankan stop` without `--graceful` |
| Confirmation declined | success, "nothing changed" |
| `systemctl` fails | reported; `needs_action` at the end |
| A seat keeps leftover processes | listed with `kankan seat recover <seat> --kill`; `needs_action` |
| A project session stays open | listed with `tmux kill-session -t <name>` or `kankan stop`; `needs_action` |
| Ctrl-C while waiting (`--graceful`) | stop requests kept; `needs_action` listing the running seats |
| `kankan start` without a stop record | `needs_action` with the commands to run |

### 24.6 Acceptance tests

1. Without seats running and without a unit, `kankan stop` succeeds without asking.
2. With two running seats and an autostart unit, `kankan stop --graceful --yes` disables autostart, waits until both seats exit after their task, reports them stopped and names `kankan start` with the unit's counts; a second run reports everything already stopped and still names `kankan start`.
3. `kankan stop --yes` stops a seat in the middle of a task within seconds; the card keeps its claim, gets a comment and is resumed at the next start.
4. A launcher restarted by its supervisor while `kankan stop --graceful` waits still stops.
5. Declining the confirmation changes nothing; without a terminal and `--yes` the command refuses.
6. A failing `systemctl` makes the result `needs_action` but the seats are still stopped.
7. `kankan start` after a stop starts the same agents and, if it was enabled, autostart; the record is then gone.
8. `kankan start` without a record prints the `up` and `autostart enable` commands, with `kankan init` first in an unbound clone.
9. With a running seat whose launcher recorded other kankan code for its current session, `kankan stop --graceful --yes` refuses with `usage_error` without asking, writing a stop record, disabling autostart or requesting a stop; a record of an earlier session does not refuse; `kankan stop --yes` stops the seat. `kankan seat stop <seat>` refuses the same way for that seat and does not set its stop request; a stopped seat or one running the same kankan gets the request.

## 25. Takeover cleanup

### 25.1 Scope

`kankan init --takeover` binds a board to a new clone ([6.3](#63-boardregistry-binding)). Everything the previous clone's agents kept locally stays behind: card claims (`refs/agent-*`), implementation branches, `blocked-…` worktrees and, unless it was pushed, the integration branch. Cards the old agents held would then be left in seat lists or in `Blocked` with no claim, and no agent would ever take them again.

kankan therefore (1) warns before a takeover about what would be stranded ([§25.2](#252-takeover-check)) and (2) lets `kankan reconcile --fix` give stranded cards back to `Backlog` ([§25.3](#253-stranded-cards)). Card contents (description, comments, attachments) are never lost; the work done on a stranded card is, unless it is recovered from the old clone.

### 25.2 Takeover check

Before `kankan init --takeover` binds the board, it checks:

- **Cards in seat lists:** open cards in any list named like a seat list (`<type>-<n> · In Progress`, `· Implemented`, `· Review`). Their work is in the other clone.
- **Cards in `Blocked`:** their unfinished merge is a worktree of the other clone.
- **Integration branch not on `origin`:** the clone has no `origin` remote, or `origin` has no branch named like the integration branch (the one of this clone's previous binding, else `kankan-agents`). The cards the other clone integrated would then be missing from this clone's integration branch.

When any check finds something, `init` lists it with what to do (finish the cards with `kankan stop --graceful` in the other clone; push the other clone's integration branch to `origin`) and asks `Take over anyway? [y/N]`. Declining, or no terminal to answer, stops `init` with `needs_action` and the board unchanged. When nothing is found, the takeover proceeds without asking. After a takeover that went ahead with stranded cards, `init` prints a warning recommending `kankan reconcile --fix`.

### 25.3 Stranded cards

A **stranded card** is an open card with no card ref in this clone that is in:
- a list of a registered work seat, or a list named like a seat list, when that seat is not alive; or
- the `Blocked` list, when this clone has no `blocked-<shortLink>` worktree for it.

`kankan reconcile` reports it (`card_without_ref` for seat lists, which it also reports while the seat is alive; `blocked_without_ref` for `Blocked`). `kankan reconcile --fix` moves it to the **top** of `Backlog`, where it keeps its labels, attachments and dependencies, and comments: "kankan: this card was in *list* without a claim in this clone (its work was in another clone, or lost); moved back to Backlog to be implemented again." It is then implemented from scratch on a new branch. A stranded card on `HOLD` is moved too and stays on `HOLD`.

`kankan doctor` reports stranded cards in its reconcile check and names `kankan reconcile --fix` as the step that returns them to `Backlog`.

### 25.4 Acceptance tests

1. `init --takeover` on a board with a card in `claude-1 · Implemented` lists it and asks; declining leaves the registry block unchanged.
2. `init --takeover` with nothing stranded and the integration branch on `origin` asks nothing.
3. `init --takeover` without `origin/kankan-agents` warns about the integrated work.
4. `reconcile` reports a card in a seat-named list of an unregistered seat, and a card in `Blocked` without a ref or worktree; `reconcile --fix` moves both to the top of `Backlog` with the comment.
5. `reconcile --fix` leaves alone a card in the list of an alive seat, and a `Blocked` card whose `blocked-` worktree exists.

## 26. Destroy

### 26.1 Scope

`kankan destroy` brings a project back to the state before `kankan init`, so the user can start the whole process again: it deletes every card of kankan's lists, archives the seat lists and removes kankan's local state from the clone. It is irreversible and therefore hard to run: the agents must already be stopped, and the user must type the board's name.

There is no reverse command. The report ends with the `kankan init <board-url>` command that starts again.

### 26.2 What is removed and what is kept

**On the board** (only when the board is this clone's: its `kankan-registry` block carries this clone's `registry-id`, or it has no block at all, which happens when an interrupted `destroy` already removed it; otherwise see [§26.5](#265-errors)):

| Item | Outcome |
|---|---|
| Cards of `Backlog`, `Done`, `Blocked`, `Q&A`, `kankan` and of every seat list, archived cards of those lists included | **deleted** (irreversible: they do not go to Trello's archive) |
| Seat lists (`<seat> · In Progress`, `· Implemented`, `· Review`) | emptied, then **archived**: the API cannot delete lists; seats may differ after the next `init` |
| Lists `Backlog`, `Done`, `Blocked`, `Q&A`, `kankan` | **kept**, empty; the next `init` offers to adopt them **by name**. The report lists each one with its current name; a list the user renamed is not found by the next `init`, which creates a new one unless the user renames it back first |
| Labels `HOLD`, `Question`, `Error` | **kept**; the next `init` adopts them by name |
| Dynamic labels named exactly `Resume YYYY-MM-DD hh:mm` | **deleted**, unless a card outside kankan's lists still carries one: that label is kept and reported. Labels that only start with `Resume` (e.g. `Resume hiring`) are not kankan's and are untouched |
| The `kankan-registry` block of the board description | **removed**; the rest of the description is kept |
| Lists, cards and labels kankan does not know (cards moved to other lists included) | untouched |

**In the clone and the user's account:**

| Item | Outcome |
|---|---|
| The project's seat worktrees (`<worktree root>/<seat>`, for every seat kankan knows) and `blocked-<shortLink>` worktrees | **removed**, ignored files included (with work at risk only after the user accepted it, [§26.3](#263-kankan-destroy---confirm-phrase)). Any other directory or git worktree under the worktree root, and the main checkout, are never touched |
| Card and seat refs (`refs/agent-*`) | **deleted** |
| kankan's project state (`<gcd>/kankan/`: configuration, seat state, audit log, downloaded attachments, block snapshots, Q&A records, board settings state, board cache, stop record) | **deleted**, except kankan's own lock files, which stay empty (a downloaded attachment named like a lock file, e.g. `yarn.lock`, is deleted) |
| kankan's `pre-push` hook | **removed** only when its content is exactly the one kankan installs **and** it is this repository's own: in `<gcd>/hooks`, or in a `core.hooksPath` set in the repository's own configuration that points inside the repository. Any other hook, a modified kankan hook included, is kept and reported; so is kankan's exact hook found through a global or system `core.hooksPath`, since other repositories share that directory |
| `git config kankan.integrationBranch` and the block `# kankan` + `/.kankan/` in `<gcd>/info/exclude` | **removed**; a `/.kankan/` line without kankan's `# kankan` line above it is the user's and is kept, as are all other lines |
| A custom worktree root (`worktree_root`) inside `<gcd>/kankan/`, equal to it or containing it | **nothing** is removed: `destroy` refuses ([§26.5](#265-errors)), since removing the state would remove what is kept under the root |
| Git branches (the integration branch, `YYkankan-<shortLink>` branches, user branches) | **kept**: they hold code. The next `init` reuses the integration branch as it is, local or adopted from `origin` ([§26.3](#263-kankan-destroy---confirm-phrase), step 7) |
| Credentials (`~/.config/kankan/credentials` or the `.properties` file), `~/.config/kankan/agents.json` (adapters, seeds) and `~/.cache/kankan/` (model checks, Codex model catalog) | **kept**: they are shared with other projects |
| The project's `agents.json` override (`<gcd>/kankan/agents.json`) | **deleted** with the project state |

### 26.3 `kankan destroy [--confirm <phrase>]…`

1. **Agents must be stopped.** If a seat of the project runs or has leftover processes (every seat kankan finds: in the configuration, in the seat refs and in the seat state files), a tmux session of the project is open, or the autostart unit is installed, `destroy` refuses (`needs_action`), lists what is running and says to run `kankan stop` first. It never stops agents itself.
2. **Inventory.** kankan reads the board and the local state and prints what it will delete, archive, remove and keep ([§26.2](#262-what-is-removed-and-what-is-kept)): the number of cards per list, the seat lists, the `Resume` labels, the registry block, each worktree, the refs, the hook, the git configuration and exclude entries, the project state directory, and the branches that stay.
3. **Work at risk.** Removing a worktree loses what no kept branch holds. For each worktree kankan checks:
   - uncommitted changes: modified, staged or untracked files not ignored;
   - an operation in progress: merge, rebase or cherry-pick;
   - checked-out submodules (git removes a worktree with submodules only by force, and their work is not held by a kept branch);
   - commits on a detached HEAD that no branch reaches (seat worktrees normally sit at a detached HEAD);
   - for a worktree whose directory is already gone but which git still registers: what its administrative directory under `<gcd>/worktrees/` still holds, namely an operation in progress, commits only its HEAD names, changes staged in its index that its HEAD does not hold, and submodule repositories (`modules/`, which can hold commits no branch reaches); when the index cannot be read, `destroy` refuses ([§26.5](#265-errors));

   and, outside the worktrees, the snapshot of a `kankan block` that was interrupted (its files exist only in kankan's state). For each finding it prints the path, the branch (or detached HEAD), the files or commits, and the commands to deal with it:
   - inspect: `git -C <path> status`, `git -C <path> diff`, `git -C <path> diff --staged`, `git -C <path> log --oneline <branch-or-upstream>..HEAD`;
   - revert: `git -C <path> merge --abort` / `rebase --abort` / `cherry-pick --abort` (only for the operation in progress), `git -C <path> restore --staged --worktree .`, `git -C <path> clean -fd`;
   - accept: `git -C <path> switch -c <name>` (only on a detached HEAD; the branch is kept by `destroy`), `git -C <path> add -A`, `git -C <path> commit`; for unreachable commits alone, `git -C <path> branch <name>`;
   - interrupted block: the snapshot's path and files, and `kankan agent <type> --seat <seat>`: the seat's launcher completes the block when it starts (it restores the work in the `blocked-<shortLink>` worktree, where the next `destroy` shows it as uncommitted work); then `kankan stop` and `kankan destroy` again.

   It then asks to type **`discard uncommitted work`** to destroy that work together with the worktrees, or to press Ctrl-C to abort, deal with it and run `kankan destroy` again. Without work at risk this step is skipped. **Ignored files** (build output, `node_modules`, `.env`…) inside the worktrees are deleted too, but do not trigger the question by themselves: the inventory prints their count per worktree with a few examples.
4. **Confirmation.** kankan prints the board URL without its name part (`https://trello.com/b/<shortLink>`, since the part after it is derived from the name) and asks to type **`destroy <board name>`**. It does not print the name: it explains that the name is the title shown at the top of the board in Trello, and that the name in the board URL can be an older one after a rename. The phrase is compared with the board's current name read from Trello, exactly (case included) after trimming spaces at both ends of the answer. When the board is not touched ([§26.5](#265-errors)) the phrase is **`remove local kankan state`**, which cannot be mistaken for a board phrase because it does not start with `destroy`.
5. **Any wrong phrase, an empty answer, Ctrl-C or end of input** at either question cancels: "nothing changed", success. kankan does not ask again.
6. **Destruction**, in this order, each step printed as it completes:
   1. the board: cards deleted (each card is read again just before its deletion: one a user moved out of kankan's lists meanwhile is left where it is and reported as skipped), seat lists archived, `Resume` labels deleted (the board is read again first: a label a card outside kankan's lists carries by then is kept and reported), registry block removed (the board is read again first: when a card arrived in kankan's lists during the run, the block and the local state are kept and `destroy` stops, `needs_action`, so the next run sees that card);
   2. the worktrees, then the refs;
   3. the hook, the git configuration entry and the exclude lines;
   4. the project state directory, **last**.
7. **Report.** What was deleted, archived and removed, what was kept on purpose ([§26.2](#262-what-is-removed-and-what-is-kept)), and the next step: `kankan init <board-url>`. When the integration branch exists locally or on `origin`, the report (and the inventory of step 2) says: "The integration branch `<name>` is kept (local, on `origin`, or both). The next `kankan init` will reuse it, with all the work merged so far." Whether it exists on `origin` is asked to `origin` itself, without credential helpers and without any prompt, so the question cannot store or erase credentials; when `origin` cannot be reached or asks for credentials it says "on `origin`: unknown". When the name is not the default `kankan-agents`, the report adds that the next `init` proposes `kankan-agents` and that `<name>` must be typed to reuse it. Unless the integration branch is also the user branch (then it says only that it is kept, being the user's branch too), it prints the two ways to start from a clean branch, without running them:
   - answer `init`'s integration branch question with a new name (e.g. `<name>-2`), which `init` creates from the user branch;
   - or rename the old one: `git branch -m <name> <name>-old` (only when it exists locally), `git push origin <name>-old` and `git push origin --delete <name>` (only when it exists on `origin`; for a branch only on `origin`, `git push origin origin/<name>:refs/heads/<name>-old` replaces the first push). The kankan hook that guards pushes to it is already removed.

**Without a terminal** (scripts, tests) both phrases must be given with `--confirm`, once each, in any order; a missing or wrong one is a `usage_error` and nothing changes. With a terminal, `--confirm` answers the matching question without asking it. There is no `--yes`. Each phrase must be quoted as one argument (`--confirm 'destroy My Board'`); arguments `destroy` cannot parse give a `usage_error` with a fixed message that never repeats them, since an unquoted phrase holds the board name.

### 26.4 Interruptions and repetition

Running `kankan destroy` again is always safe: it inventories only what is left, asks again for the phrases, and treats what is already gone as done, never as an error. Because the project configuration is deleted last, a run interrupted during destruction (Ctrl-C, network error, a crash) leaves the configuration in place, and the next run still knows the board and its lists.

A run interrupted after the registry block was removed finds the board without a block; since the board ID matches the configuration and no other clone has bound it, the board is still this clone's ([§26.2](#262-what-is-removed-and-what-is-kept)) and the run continues.

When nothing is left (no configuration, no worktree, no ref, no kankan hook, no kankan exclude block or git configuration entry, nothing in `<gcd>/kankan/` but kankan's lock files), `destroy` says "nothing to destroy" and succeeds without asking anything.

### 26.5 Errors

| Situation | Result |
|---|---|
| An agent, a project tmux session or the autostart unit is still active | `needs_action`, nothing changed; "run `kankan stop` first" |
| No terminal and a phrase missing from `--confirm`, or wrong | `usage_error`, nothing changed |
| Wrong phrase, Ctrl-C or end of input at a question | success, "nothing changed" |
| The board carries another clone's `registry-id` | the board is not touched (another clone owns it); kankan offers to remove only the local state, with the phrase `remove local kankan state`, and the report says the board was left alone because another clone uses it |
| No configuration (never initialized, or a previous run finished the local side), or one kankan cannot use (malformed, a field of the wrong type, a list ID that is not a string) | nothing on the board is known: only the local state is removed, with the phrase `remove local kankan state` |
| The board cannot be read: deleted board, no access, invalid credentials (401, 403, 404) | the board is not touched; only the local state is removed, with the phrase `remove local kankan state`. The report gives the reason and says that the board, if it still exists, must be cleaned by hand: kankan's cards, the seat lists, the `Resume` labels and the `kankan-registry` block in the board description |
| The board description holds a damaged `kankan-registry` block (start without end, more than one block, no `registry-id`, more than one `registry-id` line) | `needs_action`, nothing changed: the block must be fixed or removed by hand, since kankan cannot tell whose board it is |
| Trello returns two different rows for one archived card (another list or other labels) | `needs_action`, nothing changed, before any question: "the board changed while kankan destroy was reading it; run kankan destroy again" |
| An agent ref (`refs/agent-*`) is a symbolic ref | `needs_action`, nothing changed: it is listed with `git update-ref --no-deref -d <ref>`; kankan never writes refs that way, and deleting it could reach the branch it points to |
| The repository stores its refs in the reftable format (or another format than files) | `needs_action`, nothing changed: kankan's state must be cleaned by hand |
| `<gcd>/kankan` or `<gcd>/kankan/seats` is a symbolic link or not a directory, or a file the run opens (`project.lock`, a seat's lock file or process record, the audit log) is a symbolic link or not a regular file (the audit log also when hard-linked) | `needs_action`, nothing changed, before any question (and again under the project lock): kankan never follows it, the configuration behind a linked `<gcd>/kankan` is not even read; the message gives the `rm` command for the link itself, and the run is repeated |
| The worktree root and `<gcd>/kankan` overlap (one inside the other, or equal; a root holding the repository counts), or any git worktree lies inside `<gcd>/kankan` whatever the root | `needs_action`, nothing changed, before any question: move the worktrees and the user's files out of `<gcd>/kankan` first (`git worktree move`, `mv`), then set `worktree_root` elsewhere, or clean by hand |
| Between the inventory and the writes, a card was added or moved in kankan's lists, a seat list was reopened, or the board's name or binding changed; or locally the configuration changed (another binding, other paths or lists, a seat created, a configuration written by `init` during a local-only run), an agent ref was added, removed or changed, or an interrupted block appeared or changed (even when `discard uncommitted work` was typed: it covers only the work shown) | `needs_action`, nothing changed: "run `kankan destroy` again" (the configuration, the board and the local state are re-read under the project lock just before the first write) |
| During the board step, a card a user moved out of kankan's lists | not deleted, reported as skipped; the run continues |
| During the board step, a card arriving in kankan's lists | `needs_action` before the registry block is removed: the block and the local state are kept, and the next run deletes that card |
| 1000 or more archived cards on the board | `needs_action`, nothing changed: delete or restore archived cards in Trello and run again |
| Trello does not answer: timeout, rate limit, server error | `needs_action`, nothing changed: "try `kankan destroy` again later"; never a fall back to the local state only |
| A Trello call fails during destruction | the run stops before any local removal: `needs_action` listing what was done and what is left, and "run `kankan destroy` again" |
| A worktree cannot be removed (permission, a process holding it), or one that gained work at risk after the re-check under the lock (found by `destroy`'s own re-inspection right before removing it, or by git's final check) | the run stops before the refs: `needs_action` with the path and the error |
| A `pre-push` hook not written by kankan, or kankan's hook in a shared hooks directory | kept and reported; not an error |
| Arguments `destroy` cannot parse (e.g. `--confirm destroy My Board` without quotes) | `usage_error`, nothing changed, with a fixed message that does not repeat the arguments |

### 26.6 Example

```
$ kankan destroy
kankan destroy will:
Board https://trello.com/b/s5C4vWbG
  delete 37 cards (Backlog 12, Done 20, …), archived cards included
  archive 6 seat lists: claude-1 · In Progress, …
  remove the kankan-registry block of the board description (the rest is kept)
  …
Work at risk, lost with the worktrees:
Uncommitted work in /home/me/coding/.kankan/proj/claude-1 (detached HEAD): …
  inspect: …
Type 'discard uncommitted work' to destroy it, or Ctrl-C to abort: discard uncommitted work
Type 'destroy <board name>' (the title shown at the top of the board in Trello; the URL may show an older name): destroy test1
```

### 26.7 Acceptance tests

1. With a seat running, a project session open or the autostart unit installed, `destroy` refuses, names `kankan stop`, and nothing changes.
2. A wrong board name, the URL slug of a renamed board, an empty answer and Ctrl-C each cancel with nothing changed.
3. After `destroy` with the right phrase: kankan's lists hold no cards, open or archived; seat lists are archived; `Resume` labels are gone; `HOLD`, `Question`, `Error` and the common lists remain; the registry block is gone and the rest of the description is intact; lists and cards kankan does not know are untouched.
4. Locally: no seat or blocked worktree, no `refs/agent-*`, no `<gcd>/kankan/` content except kankan's lock files (a downloaded `yarn.lock` is gone), no kankan hook, git configuration entry or exclude block; the branches, a foreign or modified `pre-push` hook, the user's own `/.kankan/` exclude line, a worktree the user created under the worktree root, the credentials, `~/.config/kankan/agents.json` and `~/.cache/kankan/` remain.
5. A dirty worktree, a rebase in progress, an unreachable commit on a detached HEAD and an interrupted block snapshot each print their commands and need `discard uncommitted work`; declining changes nothing. Ignored files alone are counted but ask nothing.
6. A run interrupted after the board step, and one interrupted right after the registry block was removed, keep the configuration; the next run finishes, reporting the board items as already gone.
7. A board bound to another clone is left alone; only the local state is removed, after `remove local kankan state`. An unreadable board (401/404) gives the same, with the manual cleaning note; a timeout changes nothing.
8. A `Resume hiring` label and a `Resume` timestamp label used by a card outside kankan's lists survive. A renamed `Backlog` is reported with its current name.
9. With an integration branch equal to the user branch, no rename or delete command is printed.
10. Without a terminal, `destroy` refuses unless both needed phrases are given with `--confirm`.
11. `kankan init <board-url>` after `destroy` adopts the kept lists and labels and creates new setting cards and the `Instructions` card.
12. A worktree root inside `<gcd>/kankan/` with a directory of the user under it: `destroy` refuses before any question and the directory survives.
13. A worktree whose directory was deleted but whose index holds a staged file, or whose administrative directory holds submodule repositories, needs `discard uncommitted work`.
14. A seat created, a configuration written, a ref added or a block snapshot left while the questions are open stops the run with nothing changed; a card moved out of kankan's lists during the deletion survives; a kankan hook in a global `core.hooksPath` survives.

## 27. Seat commands

### 27.1 Scope

The commands acting on one seat are grouped under `kankan seat`; `kankan stop` and `kankan start` act only on the whole project ([§24](#24-stop-all-and-start)):

| Command | Effect |
|---|---|
| `kankan seat start <seat> [--attach]` | starts the agent of an existing seat ([§27.2.1](#2721-kankan-seat-start-seat---attach)) |
| `kankan seat stop <seat>` | the agent exits after its current task ([§27.2.2](#2722-kankan-seat-stop-seat)) |
| `kankan seat recover <seat> [--kill]` | recovers a seat that is alive but stuck ([§15.4](#154-administration-commands)) |
| `kankan seat remove <seat> [--graceful] [--yes]` | deletes the seat whatever its state, giving its cards to the rest of the board ([§27.3](#273-kankan-seat-remove-seat---graceful---yes)) |

`kankan stop <seat>` is a `usage_error`. On the seats of the Q&A pool, `seat start`, `seat stop` and `seat remove` accept only `<type>-qa` and act on the whole pool ([§29.7](#297-stop-start-and-seat-commands)).

### 27.2 Starting and stopping one seat

#### 27.2.1 `kankan seat start <seat> [--attach]`

Starts the agent of a seat that already exists, work seat or `<type>-qa`; the type comes from the seat's name (`claude-2`, `codex-qa`). It is `kankan agent <type> --seat <seat>` without repeating the type, with the same checks before starting (agent CLI, skill link, seeds, project name) and the same automatic recovery of a dead seat. Like `kankan up`, it returns once the agent has occupied the seat, and reports a launcher that did not start; `--attach` instead attaches your terminal to the agent's tmux session from the first moment, as `kankan agent --attach` does. Autostart is unchanged.

| Situation | Result |
|---|---|
| The seat runs already | success, "already running", nothing done (running it again is harmless) |
| Unknown seat | `usage_error`: `seat start` never creates a seat; the message names `kankan agent <type>` and `kankan up`, which create seats |
| The seat's tmux session is still open without a running agent, or it has leftover processes | as `kankan agent --seat` (refused, with `kankan seat recover <seat> --kill`) |
| Being removed gracefully ([§27.3.3](#2733-graceful-removal---graceful)) | started, to finish its cards; it still takes no new card |
| Being removed immediately and interrupted ([§27.3.7](#2737-repeated-request)) | `usage_error`: run `kankan seat remove <seat>` to complete the removal |

`kankan agent` stays the command that adds an agent and, when no seat is free, creates a new one; `kankan up` ensures counts per type.

#### 27.2.2 `kankan seat stop <seat>`

The seat's agent exits after its current task (a Q&A agent after its current answer; on `<type>-qa`, every agent of the pool, [§29.7](#297-stop-start-and-seat-commands)); autostart is unchanged. Like `kankan stop --graceful` ([§24.2](#242-kankan-stop---graceful---yes) step 2), it waits for the agent to finish its current task, so when the seat is running and its launcher runs different kankan code than the command, it refuses with `usage_error` and changes nothing. The message names the seat with the version and directory of both kankans and says to run `kankan stop` (every agent quit now, then `kankan start`), or `kankan seat recover <seat> --kill` to quit only that seat and then start its agent again. Restart the seat with `kankan seat start <seat>`.

### 27.3 `kankan seat remove <seat> [--graceful] [--yes]`

Removes a seat for good: its agent stops, its cards go elsewhere on the board, its three lists are archived, it leaves the configuration and its worktree is deleted. The seat can be in any state (running, stopped, stuck): stopping it first is not needed. Nothing on Trello is lost: a card's description, comments and attachments go with the card.

#### 27.3.1 Where the cards go

Each card in one of the seat's lists, or held by the seat, goes to the place where the rest of the board continues its work:

| Card | Destination |
|---|---|
| In the seat's `In Progress` (its implementation) | top of `Backlog`. The work committed on the card's branch is kept: the next implementer, of either type, continues from that branch ([§11](#11-branches-and-worktrees)). |
| In the seat's `Review` (another seat's implementation it was reviewing) | back to the `Implemented` list of the card's implementer, as `yield` does, to be reviewed by another agent. |
| In the seat's `Implemented` (its finished work, waiting for review) | the `Implemented` list of another seat of the same type; if there is none, of any other work seat (the card is still reviewed only by an agent of the other type, since kankan reads the implementer from the card's claim, not from the list); if no other work seat exists, the top of `Backlog`, where the next implementer finds the work done on the branch and only confirms it. |
| Already integrated, on its way to `Done` | `Done`, as kankan would have done. |
| On its way to another list (a `block` to `Blocked` or a handoff to `Backlog` whose move had not happened, a card another seat holds) | the list it was going to. A blocked card's merge worktree is untouched. |
| Any other card in its lists (moved there by hand) | top of `Backlog`. |

A card on `HOLD` is moved too and keeps `HOLD`. Every moved card gets a comment naming the removed seat and the reason for the move. The `Question`, `Error` and `Resume` labels the removed seat had set on a card are removed, since nothing could clear them afterwards; other labels stay. A card the seat held that you archived or deleted is left where it is. Cards in `Blocked` are not touched by a removal; `kankan resolve --done` later sends them to an existing seat's `Implemented` list.

The same "implementer's `Implemented`" rule applies afterwards whenever a card returns to the `Implemented` list of a seat that no longer exists (a review `yield`, `kankan resolve --done`): it goes to another seat's `Implemented` list as in the table, never to an archived list.

#### 27.3.2 Immediate removal (default)

1. kankan lists what the removal does: the agent it stops, each card with its destination, uncommitted changes in the worktree, and the autostart change ([§27.3.5](#2735-autostart-and-stop-record)).
2. **Confirmation**, only when the seat holds cards or its lists contain cards. The question says that the agent is stopped now, that a task in progress is interrupted (an implementation goes back to `Backlog`, a review is lost and the card goes back to `Implemented` for another reviewer), that uncommitted changes in the worktree are lost (what is committed on the card's branch is kept), and that `--graceful` lets the agent finish its cards instead. `--yes` skips it; without a terminal `--yes` is required (`usage_error` otherwise). Any answer other than `y`/`yes` changes nothing.
3. Once confirmed, the seat claims no new card and autostart is adjusted ([§27.3.5](#2735-autostart-and-stop-record)); then the agent and its launcher are terminated, as with `kankan seat recover <seat> --kill`. A card the agent claimed while you were answering is moved by the same rules.
4. Uncommitted changes in the seat's worktree are discarded with the worktree; an unfinished merge is aborted (the next `sync` repeats it).
5. The cards are moved as in [§27.3.1](#2731-where-the-cards-go).
6. When no card is left in its lists, the lists are archived, its worktree is deleted and the seat leaves the configuration.

A seat with no cards is removed without asking, also when its agent is running.

#### 27.3.3 Graceful removal (`--graceful`)

No confirmation is asked: no task is interrupted. Changes the agent left uncommitted outside a task, if any, are discarded with the worktree, as at the end of every task.

1. From now on the seat takes **no new card**: neither from `Backlog` nor for review. Other agents keep reviewing the cards in its `Implemented` list as usual.
2. Its agent finishes the cards the seat holds: its reviews are integrated, and its finished implementations go straight to another seat's `Implemented` list, chosen as in [§27.3.1](#2731-where-the-cards-go) (its own lists receive no new card). A task waiting for your answer (`waiting_human`) or a usage limit keeps it waiting, as for `kankan stop --graceful`; a held card that cannot be worked on now (for example no model configured for its role) also keeps it waiting. A Q&A agent finishes its current answer, also one interrupted by a restart.
3. When the seat holds no card in progress or in review, its agent exits and the removal completes as in [§27.3.2](#2732-immediate-removal-default) steps 5–6: the cards still in its lists (those waiting for review in its `Implemented` since before the request, or moved there by hand) go where [§27.3.1](#2731-where-the-cards-go) says; reviewing them needs no agent of the removed seat.

If the seat is not running and holds cards, the command starts its agent so that it can finish them (as `kankan agent <type> --seat <seat>`, with the same checks). If it holds none, the removal completes at once. Autostart is adjusted as soon as the removal is requested ([§27.3.5](#2735-autostart-and-stop-record)), so a reboot during the wait starts no replacement.

The command shows each change of the seat's state and card while it waits, like `kankan stop --graceful`. **Ctrl-C** ends only the waiting: the removal stays requested and completes by itself when the agent has finished; the command reports `needs_action`. When the agent stops before finishing (`kankan stop`, a reboot, an error), the command reports it with `needs_action`. A seat being removed is shown as `removing` by `kankan status`, with the error of a removal that could not complete. `kankan up` (with or without arguments) and `kankan start` first start such a seat again to finish, or complete its removal when nothing is left, then start the other agents. Running `kankan seat remove <seat>` again while it is being removed gracefully is described in [§27.3.7](#2737-repeated-request).

`--graceful` refuses with `usage_error`, changing nothing, while the seat's launcher runs different kankan code than the command: the agent could not finish its tasks ([§24.2](#242-kankan-stop---graceful---yes) step 2). The message says to run it without `--graceful`, or to restart the agents first (`kankan stop`, then `kankan start`).

#### 27.3.4 The Q&A pool

`kankan seat remove <type>-qa` removes the whole Q&A pool: the other agents of the pool first, then `<type>-qa`; the other seats of the pool are refused ([§29.7](#297-stop-start-and-seat-commands)). The pool has no lists: its cards are in the board's `Q&A` list, which belongs to the board and is never archived or moved by a removal. Removing the pool ends the conversations of its agents ([§22.3.6](#2236-end-of-a-conversation)); each card stays in `Q&A` with its whole thread. Without `--graceful` an answer being written is interrupted (its parts already posted stay), and the confirmation is asked only when a conversation is active. With `--graceful` each agent first finishes its current answer. A Q&A agent started later takes a card again over its whole thread, without being prompted when nothing is new ([§22.3.1](#2231-start)).

#### 27.3.5 Autostart and stop record

As soon as a removal is requested (after the confirmation, or at once with `--graceful`): when the autostart unit asks for more agents of the removed seat's type than the seats of that type left, its count for that type is lowered to the number of seats left (a count of zero is dropped; the `qa=` argument is dropped with the Q&A pool), so the next boot does not create the seat again. A unit left with no argument is disabled. The record of the last `kankan stop` is adjusted the same way. The report shows the new `kankan up` arguments.

Seats being removed never count in `kankan up` without arguments, in the help printed without a stop record, or in the counts recorded by `kankan stop`.

#### 27.3.6 Report and errors

The report lists the cards moved with their destination, the lists archived, the worktree deleted and the autostart change.

| Situation | Result |
|---|---|
| Unknown seat | `usage_error` |
| No terminal, cards present, no `--yes` (immediate) | `usage_error`, nothing changed |
| Confirmation declined | success, "nothing changed" |
| `--graceful` while the seat's launcher runs another kankan | `usage_error`, nothing changed |
| Processes of the seat survive the kill | `needs_action` with `kankan seat recover <seat> --kill`; nothing moved |
| A card move fails on Trello | the claim is already updated; the lists are archived only once no open card is left in them, so the removal stops with `needs_action` naming the cards; running the command again completes it |
| A claim of the seat cannot be read (malformed) | `needs_action` naming it, as `kankan reconcile` reports it; nothing moved |
| Ctrl-C while waiting (`--graceful`) | removal stays requested; `needs_action` |
| `--graceful` again on a seat being removed gracefully | `needs_action`, nothing changed ([§27.3.7](#2737-repeated-request)) |
| Without `--graceful` on a seat being removed gracefully, declined | success, "nothing changed"; the graceful removal goes on |
| The agent stops before finishing (`--graceful`) | `needs_action`; `kankan up` starts it again |

Running the command again (or `kankan up`) after an interruption completes the removal: the seat leaves the configuration only at the very end. A seat already removed is reported as unknown.

#### 27.3.7 Repeated request

When `kankan seat remove <seat>` is run while that seat is being removed gracefully, kankan first says so: the graceful removal is still running, with the seat's current state and card (or that its agent is stopped and waits for `kankan up`). Then:

- **With `--graceful`** (most likely a repetition): nothing changes. kankan says to wait for the removal to complete, follow it with `kankan status`, or run `kankan seat remove <seat>` without `--graceful` to remove the seat now. Result `needs_action`.
- **Without `--graceful`**: kankan asks `Remove <seat> now instead? [y/N]`, listing what the immediate removal does ([§27.3.2](#2732-immediate-removal-default) steps 1–2: the cards and their destinations, the task interrupted, the uncommitted changes lost). This is the only question asked. `--yes` answers it; without a terminal `--yes` is required (`usage_error` otherwise). Confirmed: the immediate removal runs from [§27.3.2](#2732-immediate-removal-default) step 3. Declined: nothing changes and the graceful removal goes on.

A removal that was confirmed without `--graceful` and interrupted (a crash, a survivor process) is simply completed by a new run, with or without `--graceful`, without asking again.

### 27.5 Acceptance tests

1. `kankan seat stop claude-1` makes the agent of `claude-1` exit after its current task; `kankan stop claude-1` is a `usage_error`.
2. `seat remove` of a running seat with no cards removes it without asking: agent stopped, lists archived, configuration entry and worktree gone.
3. `seat remove --yes` of a running seat implementing a card: the agent is killed within seconds, the uncommitted changes are gone with the worktree, the card is at the top of `Backlog` with a comment, and the next implementer continues from the branch's last commit.
4. `seat remove --yes` of a seat reviewing a card: the card is back in its implementer's `Implemented` and another agent of the other type reviews it.
5. `seat remove --yes` of a seat with a card in its `Implemented`: the card goes to another seat of the same type's `Implemented` list; with no such seat, to another work seat's; with no other work seat, to the top of `Backlog`. In the first two cases it is reviewed only by the other type.
6. Without a terminal and without `--yes`, a seat with cards is refused and nothing changes; declining the confirmation changes nothing.
7. `seat remove --graceful` of a seat implementing a card: the seat takes no new card, finishes the implementation, whose card goes to another seat's `Implemented` list, then exits and is removed. Ctrl-C while waiting leaves the removal requested and it completes anyway.
8. A seat being removed gracefully that is stopped by `kankan stop` is started again by `kankan start` and `kankan up` to finish, and is not counted in `kankan up` without arguments.
9. A card yielded by a reviewer whose implementer seat was removed goes to another seat's `Implemented`, not to an archived list.
10. With an autostart unit `claude=2` and two claude seats, removing one changes the unit to `claude=1`, and the stop record likewise; removing the Q&A pool drops `qa=`; a unit left without arguments is disabled.
11. `seat remove --graceful` refuses when the seat's launcher runs another kankan.
12. Removing the Q&A pool with an active conversation leaves the card in `Q&A`; a Q&A agent started later takes it and is not prompted until a new comment arrives, then answers it; when the removal cut an answer short, the new agent answers again.
13. Removing the seat that reviewed a card already integrated but still in its `Review` list sends the card to `Done`, not to `Backlog`; a card whose move to `Blocked` had not happened goes to `Blocked`.
14. A seat being removed gracefully that is stopped and is the only registered seat is started again by `kankan up` without arguments.
15. `seat remove --graceful` on a seat already being removed gracefully says that the removal is still running and changes nothing; `seat remove` without `--graceful` on it asks one confirmation: declined, the graceful removal goes on; confirmed (or `--yes`), the seat is removed at once as in test 3.
16. `kankan seat start claude-2` on a stopped seat starts its agent and returns once it occupies the seat; again while it runs, it reports "already running"; `kankan seat start claude-9` (unknown) is a `usage_error` and creates nothing; `kankan seat start codex-qa` starts the Q&A pool; a seat being removed gracefully is started and takes no new card.

### 27.6 Out of scope

- Cancelling a graceful removal: a removal can only be escalated to an immediate one ([§27.3.7](#2737-repeated-request)).

## 28. Board reader

### 28.1 Scope

Every kankan process needs board data: each agent's launcher watches the board at every poll, the Q&A agents watch their cards and comments, the setting cards are read every 30 seconds, and every command reads what it needs. So that the same data is not requested once per agent, and the requests do not grow with the number of agents, kankan has a single way of reading the board, the **board reader**, shared by every kankan process of the project on the machine. It keeps what it read together with the time it was read. Every read states how old the data it needs may be: when the kept copy is recent enough it is used, otherwise Trello is asked and the answer is kept for the others. Data read for one agent serves all the others.

The reader changes nothing the user does or what commands print. Its visible effects are bounded Trello requests ([§28.4](#284-trello-requests)), the meaning of the three poll settings ([§28.3](#283-poll-settings)) and a cache in the project's state directory ([§28.6](#286-local-state)).

### 28.2 Freshness

- **Every read states its freshness.** Agents' launchers, while they wait for work or watch a card, accept data as old as their poll setting ([§28.3](#283-poll-settings)).
- **Commands and decisions read live.** Every command the user or an agent runs (`status`, `reconcile`, `doctor`, `task`, `answer`, `done`, …) asks for live data, and so does kankan before every step it takes under the project lock that changes Trello or its own records (claiming a card, checking a move, a move or ref change made by convergence). These see Trello as it is. Convergence may find which cards need a step from data as old as `poll_seconds`, but reads each such card live before acting on it.
- **Live means after the request.** A live read is always answered by a Trello read sent after the read was asked for. It is never answered by a read that started earlier, and never by a copy older than kankan's own last change to that data: after kankan moves a card, comments, sets a label or changes a title, no reader is given the state before that change as fresh. The one exception is a kankan process that crashes between Trello accepting its change and kankan recording it: launchers may then see the former state for at most one poll interval; live reads are not affected.
- **One request for many pollers.** When several launchers poll for the same data at the same time, Trello is asked once and every waiting launcher gets that answer, as long as it is fresh enough for each of them. A live read never waits for another process's request: it asks Trello itself, so a decision under the project lock is never delayed by another agent's poll.
- **Errors.** When Trello cannot be reached, a reader that needs fresher data than the kept copy gets the error; kankan never acts on data older than it asked for. Launchers retry at their next poll.

### 28.3 Poll settings

`poll_seconds` (default 120), `qa_poll_seconds` (default 30) and `settings_poll_seconds` (default 30) mean **how old the data an agent acts on may be**: each launcher wakes at that interval, but it reaches Trello only when no other kankan process has read the same data recently enough.

The setting bounds the age of the data, not the delay of a reaction. A poll can use a read another process made just before the user's change, so the change is seen at the following poll: a reaction takes at most about twice the setting (one minute for a Q&A comment, four minutes for a work card). Most changes are seen within one interval, because the shared reads come more often than each launcher's own.

A smaller value still means faster reactions. It costs Trello requests only when no other agent reads the same data more often: while the Q&A agent watches the board every 30 seconds, the work agents' 120-second board checks are answered from its reads and never reach Trello.

### 28.4 Trello requests

The requests kankan makes for data its agents share do not grow with the number of agents: the board is read at most once per interval of the most demanding agent, however many agents run. The new comments of every card are found by one board-wide read ([§28.5](#285-comments)), so watching comments costs the same for one card or many. Commands make their own live reads.

### 28.5 Comments

kankan finds the new comments of all cards with one request for the whole board, instead of one request per watched card. Answers to `ask` ([§14.3](#143-answers-through-comments)) and Q&A follow-ups ([§22.3.3](#2233-follow-ups)) are delivered within at most about twice the poll setting of the agent concerned ([§28.3](#283-poll-settings)). A card with no recent comment costs no request of its own once kankan has caught up with it, as long as it is polled at least once a day; a card not polled for longer (for example after the agents were stopped for a day) costs one request of its own at its next poll.

Trello does not report edits or deletions of comments in that read: an edited or deleted comment is seen when the card's whole thread is read, and every `kankan task` reads it live, so an agent always gets the current thread. An edited comment never counts as a new comment.

### 28.6 Local state

The cache is kept in the project's state directory (`<gcd>/kankan/board-cache/`), which is private to the clone and never committed, like the downloaded attachments. It holds copies of board data: card titles, descriptions, labels, attachment names and comments. Deleting it is harmless, also while agents run: kankan reads Trello again (the locks and records that coordinate the processes are kept outside it). `kankan destroy` removes it with the rest of the local state.

### 28.8 Acceptance tests

1. Two work agents and a Q&A agent idle on a board with no work: the board is read from Trello about once per `qa_poll_seconds`, not once per agent per interval; the work agents still take a card added to `Backlog` within twice `poll_seconds`.
2. A user comment answering an `ask` and a Q&A follow-up on another card are both found by one board-wide comment read and delivered.
3. A card moved by the user is seen by a command (`status`, `task`, a claim) at once, even when a launcher read the board a moment before the move.
4. After kankan moves a card, no launcher reading the board with a 120-second freshness is given the card's former list.
5. Two launchers polling the board at the same moment make one Trello request; a claim under the project lock while another launcher's board read is slow does not wait for it.
6. With Trello unreachable, a launcher's poll fails and is retried; with the cache deleted while agents run, they keep working.
7. An edited comment is shown edited by the next `kankan task` and is not delivered as a new comment.
8. `kankan destroy` leaves no cache behind.
9. `kankan doctor` reports revoked credentials as invalid, even after they were valid and cached.
10. A card's attachments are given to the agent in the card's order, also when they were reordered after the upload and the card was read from the cache.
11. Ten quiet Q&A cards and a quiet `waiting_human` card cost no request of their own per poll once the comment log covers them, also a day after their last comment.
12. On a board with no comment at all, a quiet Q&A card costs no request of its own per poll; a launcher whose previous poll read its card's comments directly is never given a comment twice.

### 28.9 Out of scope

- Sharing the cache between machines or between clones of the same project.
- Trello webhooks ([`kanban_requirements.md`](kanban_requirements.md) G9), which would replace polling but need an endpoint Trello can reach.
- Serving older data when Trello is unreachable.
- Caching the content of attachment files, which the attachment download already keeps ([§13.3](#133-card-attachments)).

## 29. Q&A agent pool

### 29.1 Scope

Q&A cards are answered by a **pool** of Q&A agents of one type, opened and closed by kankan, so every card with something to answer gets an agent at once and nothing has to be moved out of `Q&A` for the next card to be answered.

The pool is driven by the agents' **prompt cache**. An agent that has just answered a card holds the card's conversation in a cache that makes the next turn cheaper and faster; the cache expires some time after the agent's last request. kankan keeps a card with the agent that answered it while that agent's cache is warm, opens another agent rather than spend a warm cache on a different card, and closes agents whose cache went cold when another agent can do their work.

### 29.2 Prompt cache

An agent's cache is **warm** until its expiry time, then **cold**. kankan knows the expiry in one of two ways, chosen per agent type by the adapter configuration ([technical §8.7](spec_technical.md#87-adapters)):
- **exact:** the agent reports it. Claude Code reports its cache's expiry to its status line; kankan starts Claude agents with a status line of its own that records the expiry and then shows the user's own status line, so the pane looks as it would without kankan.
- **estimated:** the expiry is the end of the agent's last turn plus a lifetime configured for the type (30 minutes for Codex).

A new agent type chooses `exact` (only with a reporting mechanism kankan knows) or `estimated` in its adapter. An `exact` agent that has not reported an expiry (for example an older Claude Code) is treated as `estimated`, with the type's configured lifetime (60 minutes for Claude).

An agent whose process restarts (a crash, a model or effort change, a usage limit cleared by a restart) starts cold. An agent whose card stopped being a Q&A conversation ([§29.6](#296-end-of-a-conversation)) is **available** even while its cache is warm: that cache is of no use to any other card.

### 29.3 The pool

- **One type.** The pool runs agents of the type given by `qa=<type>` (`kankan up qa=claude`, `kankan autostart enable … qa=codex`) or `kankan agent <type> --qa`. There is no limit on the number of agents.
- **Seats.** The first agent has the seat `<type>-qa` (`claude-qa`): it is the one kankan starts, it **routes** the cards of `Q&A` to the agents of the pool ([§29.4](#294-routing)) and it is never closed by kankan. The agents kankan opens get the seats `<type>-qa2`, `<type>-qa3`, …, the lowest free number first. Each agent has its own worktree, created when the agent opens and deleted when it closes.
- **Limits and settings.** The pool's agents do not count towards `seat_cap`. The `Q&A Agents` setting card gives the model and effort of every agent of the pool, each applying a change between its turns ([§21.3](#213-model-and-effort)); an agent restarted for a change starts cold.
- **What an agent does.** Each agent works on one card at a time as described in [§22.3](#223-conversation): answers through `kankan answer`, follow-ups delivered after its turn, `handoff`, `fail`, the commit rule, its own checkout reset for every new card.

### 29.4 Routing

#### 29.4.1 A comment on a card whose agent is warm

The agent that answered the card gets the comment (or attachment) as a follow-up in the same session: at once when it waits for the user, after its current answer when it is answering ([§22.3.3](#2233-follow-ups)). Nothing changes for the other agents.

#### 29.4.2 A card that needs an agent

A card of `Q&A` without `HOLD` needs an agent when it has something not yet answered and no agent holds its conversation, or the agent holding it is cold: a new card (its description is the first question), or a comment or attachment by a board member newer than the card's latest complete answer, including what arrived while every agent was stopped. A new card whose description is empty needs no agent, whatever comments or attachments it has, until the user writes the description ([§9.2](#92-eligibility)). "Newer than the latest answer" is decided as when a conversation is taken up again ([§22.3.7](#2237-restarts)): a comment posted while an answer was being written, followed by a restart of the agent, counts as already seen (accepted limitation). A comment or attachment deleted before an agent took it up needs no answer: an agent given the card finds nothing new and is not prompted ([§22.3.1](#2231-start)).

kankan gives the card to an agent in this order:
1. the cold agent that still holds the card's conversation, which gets the new input as a follow-up of its session;
2. otherwise the **available** agent with the lowest seat number, cold or with an ended card ([§29.2](#292-prompt-cache)): it clears its session and starts a new one on the card, reading the whole comment thread ([§22.3.7](#2237-restarts));
3. otherwise a new agent, opened for the card;
4. when opening an agent fails (a failed model check, a tmux error), the idle warm agent whose cache expires soonest, giving up that cache; when every agent is answering, the card waits and the opening is tried again at the next routing round.

While an agent of the pool is stopped by a usage limit, kankan opens no new agent: another agent of the same account would meet the same limit; the card waits for a free agent.

When several cards need an agent at the same time, the card whose oldest unanswered input is oldest goes first; the order of the `Q&A` list does not matter.

Routing happens every `qa_poll_seconds` (default 30) of data freshness ([§28.3](#283-poll-settings)).

#### 29.4.3 Closing agents

kankan closes an agent (removes its seat and deletes its worktree) in three cases, and never `<type>-qa`, nor an agent that is answering, waiting for a usage limit or starting:
- **after a search:** in a routing round where at least one card needed an agent, once the cards are given out, every other idle cold agent of the pool is closed; in a round where no card needed an agent, idle cold agents stay open, at no cost;
- **when its card's conversation ends** ([§29.6](#296-end-of-a-conversation)) by a move, an archive, a deletion or `HOLD`: the agent is closed at the next routing round, unless that round gives it another card (an agent with an ended card is available, [§29.4.2](#2942-a-card-that-needs-an-agent) rule 2): giving out cards comes first, closing applies to the agents still without a card;
- **when it is gone for good:** its pane was closed, or its launcher keeps failing and its supervisor gave up restarting it. It is closed at the next routing round, an answer it had cut short is completed first, and its card needs an agent again when it has something not yet answered.

### 29.5 What the user sees

**Expiry note.** The last part of every answer ends with the time the agent's cache expires: `Prompt cache expires at 14:32 (Europe/Rome).` for an `exact` expiry, `Prompt cache may expire at 14:32 (Europe/Rome).` for an `estimated` one, in the machine's local time and time zone. A comment made before that time is answered by the same agent in the same session. A `handoff` summary carries no note: the card leaves `Q&A`.

**Title prefix.** kankan writes a prefix before the title of the Q&A cards an agent holds: `🟢 ` while that agent's cache is warm (also while it answers), `⚪ ` once the cache is presumed expired, the agent took another card or closed, or the pool stopped. A card no agent took yet has no prefix. The prefix is removed when the card leaves `Q&A` (handoff, move, archive) and from every Q&A card when the pool starts. The prefix characters are configurable; there may be several, written together, with one space before the title.

kankan remembers the prefix it wrote on each card and removes or replaces only that one: if the user edited the title so that it no longer starts with it, kankan leaves the title as the user wrote it, and writes a new prefix only at the card's next change of state. Wherever kankan uses a card's title (the task given to an agent, the merge commit message of a handed-off card, `kankan status`, its comments), it leaves out the prefix it wrote.

Changing a title has a cost the user accepts: Trello cannot make a write conditional, so if the user edits a title in the same moment kankan changes its prefix, one of the two changes can overwrite the other ([§14.5](#145-precedence-of-human-changes)). Each change also appears in the card's activity. Renaming a card does not notify anyone.

**Status.** `kankan status` lists the agents of the pool with their card, their state and their cache (warm until hh:mm, or cold), and the Q&A cards waiting for an agent.

### 29.6 End of a conversation

A conversation ends when the user moves the card out of `Q&A`, archives or deletes it, or puts `HOLD` on it ([§22.3.6](#2236-end-of-a-conversation)); its agent becomes available and is closed at the next routing round unless that round gives it another card, or it is `<type>-qa` ([§29.4.3](#2943-closing-agents)). A conversation also ends when its agent is given another card or closes: the card stays in `Q&A` with its whole thread, and its next comment makes it need an agent again ([§29.4.2](#2942-a-card-that-needs-an-agent)). Moving a card out of `Q&A` is therefore never needed to have the next card answered.

### 29.7 Stop, start and seat commands

- **Stop.** `kankan stop` and `kankan seat stop <type>-qa` stop every agent of the pool: gracefully (each finishes its current answer) or at once, as for any seat ([§24.2](#242-kankan-stop---graceful---yes)). The agents other than `<type>-qa` are removed when they stop; an answer one of them was posting when stopped at once is completed as it is removed (its remaining parts posted, nothing repeated), or, when Trello cannot be reached then, by the next start, the agent staying registered until then.
- **Start.** `kankan start`, autostart, `kankan up qa=<type>`, `kankan seat start <type>-qa` and a reboot start only `<type>-qa`. Every Q&A card is then idle: an answer cut short by an immediate stop is completed first (its remaining parts posted, nothing repeated), a question whose agent was stopped before it started answering is answered again, the title prefixes are removed, and a card gets an agent only when it has input newer than its latest complete answer ([§29.4.2](#2942-a-card-that-needs-an-agent)). An agent never answers the same input twice because of a stop and start.
- **Routing seat restart.** When only the launcher of `<type>-qa` restarts (a crash recovered by its supervisor), the other agents keep their cards and routing continues; `<type>-qa`'s own agent starts cold. A restart during a stop does not undo it: the pool stays stopped until a start command.
- **Changing type.** `kankan up qa=codex` (also when the autostart unit runs it) and `kankan agent codex --qa`, with a Claude pool running, stop every Claude Q&A agent at once, without asking, remove their seats and start `codex-qa`, with every card idle as after a start: an answer being posted at that moment is completed as the old agent is removed (nothing repeated), and a question whose old agent had not started its answer is answered by the new pool. When an old agent cannot be removed (its answer cannot be completed because Trello cannot be reached), the command stops with `needs_action` before starting `codex-qa`, the pool staying stopped; running it again resumes.
- **Seat commands.** On `<type>-qa`, `kankan seat stop` stops the whole pool, `kankan seat start` starts `<type>-qa` and `kankan seat remove` removes the whole pool ([§27.3.4](#2734-the-qa-pool)); a card taken again with nothing new is not prompted on any agent of the pool ([§22.3.1](#2231-start)). The other seats of the pool (`<type>-qa2`, …) are kankan's: `seat start`, `seat stop` and `seat remove` refuse them with `usage_error` naming `<type>-qa`.

### 29.8 Acceptance tests

1. A new card in `Q&A` while `claude-qa` waits on another card with a warm cache: `claude-qa2` opens and answers the new card; both cards get `🟢 `.
2. A follow-up on the first card is answered by `claude-qa` in the same session; a follow-up arriving while it answers is delivered after its answer.
3. A new card while `claude-qa` is cold: no agent opens; `claude-qa` clears its session and answers the new card; the old card's prefix becomes `⚪ `.
4. A comment on a card whose agent is cold: that agent answers it in its own session, as a follow-up.
5. A comment on a card whose agent was closed, with `claude-qa2` and `claude-qa3` cold and idle: `claude-qa2` takes the card with a new session over the whole thread, and `claude-qa3` is closed (seat removed, worktree deleted).
6. Two cards needing an agent at once, one agent available: the card with the older unanswered input is taken first, the other gets a new agent.
7. Every answer ends with the expiry note: the exact wording for a Claude agent whose expiry reading was recorded before it ran `kankan answer`, "may expire" for Codex; a Claude agent that reported no expiry gets the "may expire" wording.
8. The prefix: none before the first answer; `🟢 ` while warm; `⚪ ` after the expiry time; removed when the card goes to `Done`, after a handoff, and on all Q&A cards when the pool starts; a title edited by the user to drop the prefix is not touched until the card's next change of state; `kankan task` and the merge commit message of a handed-off card show the title without the prefix.
9. Moving the card of `claude-qa2` to `Done` closes `claude-qa2` at the next routing round; moving the card of `claude-qa` to `Done` leaves `claude-qa` running; an idle cold `claude-qa2` stays open while no card needs an agent.
10. Opening an agent fails: the card goes to the idle warm agent whose cache expires soonest; with every agent answering, the card waits and the opening is retried.
11. A usage limit on one agent: no agent opens while it lasts.
12. `kankan stop` with three agents, one answering: every agent stops, the answer is completed; `kankan start` starts only `claude-qa`, removes the prefixes, and a card with a comment written while stopped is answered once.
13. An immediate `kankan stop` during a long answer, once of `claude-qa` and once of `claude-qa2`: the answer is completed without repeating its posted parts (for `claude-qa2` as it is removed, or with Trello unreachable then, at `kankan start`).
14. `kankan up qa=codex` with a Claude pool running, `claude-qa2` posting a long answer: the pool stops at once, the answer is completed without repeating its posted parts, `codex-qa` starts and every card is idle; with Trello unreachable the command stops with `needs_action` before starting `codex-qa`, and a rerun completes it. The same with `kankan agent codex --qa`.
15. `kankan seat stop claude-qa2` and `kankan seat remove claude-qa2` give `usage_error`; `kankan seat remove claude-qa` removes the whole pool.
16. The launcher of `claude-qa` killed and restarted by its supervisor: the other agents keep their cards and keep answering their follow-ups.
17. A change of the `Q&A Agents` setting restarts each agent between its turns; a restarted agent is cold and can be given another card.
18. An immediate `kankan stop` while `claude-qa` or `claude-qa2` is thinking, before it posted anything: after `kankan start` the question is answered once.
19. A comment on a card while every agent is answering and no agent can open, for two routing rounds, then a restart of `claude-qa`: the comment is answered once an agent is free, without a second comment.
20. A follow-up on a card whose cold agent has not polled yet, while another card needs an agent: the follow-up goes to that card's agent and the other card to another agent.
21. `kankan stop` while `claude-qa` is opening a new agent: after the stop no agent of the pool runs, and only `claude-qa` is still registered.
22. The pane of `claude-qa2` closed while it waits for the user on a card: `claude-qa2` is closed at the next routing round and a new comment on the card is answered by another agent; while its supervisor only restarts its launcher, `claude-qa2` keeps the card.
23. The launcher of `claude-qa` killed during `kankan stop` and restarted by its supervisor: the pool stays stopped, no agent opens, and `kankan start` starts it again.
24. A comment deleted before any agent took its card is not answered. A comment arriving while the card's agent answers an earlier one, followed by a failed turn and a restart of that agent, is answered once.
25. The card of `claude-qa2` moved to `Done` while another card needs an agent: `claude-qa2` takes that card in the same routing round instead of being closed.

### 29.11 Out of scope

- Sending comments to an agent in the middle of an answer ([`proposals/steering.md`](proposals/steering.md)).
- A pool mixing agent types, and a limit on the number of agents.
- Resuming an agent's earlier session of a card after it was given another card: a card whose agent moved on starts a new session over its thread.
- Keeping a cache warm on purpose (sending requests only to refresh it).

## 30. Alerts (not implemented)

### 30.1 Scope

Some problems stop or hold back kankan's agents without belonging to one card: a launcher that stops on a configuration problem, a launcher that keeps failing, an agent command that refuses to run, agents that fail to start at boot. Today they are visible only in the agent's tmux session, in the audit log or in the systemd journal, so a user who watches only the board never learns about them.

This feature reports them on the board, as comments on a card named **`Alerts`** at the top of the `kankan` list. Each comment mentions the board's admins, so Trello notifies them.

Problems of one card are still reported on that card (`Error`, `Question`, `Blocked`, [§14.2](#142-notifications)), and problems of a setting card on the setting card ([§21.2](#212-board-settings)). An alert never replaces those.

### 30.2 The `Alerts` card

**Place.** `kankan init` and `kankan doctor` (with fixes) create a missing `Instructions` help card ([§30.8](#308-changes-to-the-card-instructions-specification)) and then a missing `Alerts` card, both at the **top of the `kankan` list**, and the setting cards at the bottom: on a new board `Alerts` is first and `Instructions` second. A card created later, when the other one exists, lands above it. kankan never moves these cards afterwards: the user may reorder the list at will.

**Always available.** When an alert is due and the card is missing (never created, archived or deleted), kankan creates it at the top of the `kankan` list and posts the alert there. Archiving the card is therefore a way to clear old alerts, never a way to lose new ones.

**Description.** A fixed text kept current by `kankan doctor`, like the `Instructions` card: each comment is one alert about kankan's agents that does not belong to one card, and a problem that repeats keeps one comment with a counter; the user may delete them or archive the card (kankan creates a new one at the next alert); and the closing line "This card is maintained by `kankan doctor`: edits to it are overwritten, deleting it is safe."

**Not a setting.** The name `Alerts` is reserved: the card is never an unknown setting. Two open `Alerts` cards in the `kankan` list get `Error` on both, like two setting cards with the same title; meanwhile alerts go to the upper one.

**Old alerts.** kankan keeps its latest 30 alert comments on the card and deletes older ones, so the card stays readable. Comments written by the user are never deleted.

### 30.3 Alerts

| Alert | When | Posted by | What the comment says |
|---|---|---|---|
| A1 Launcher stopped | A launcher stops on a configuration problem and is not restarted (exit for `config_error` or `usage_error`, for example the `Q&A` list archived, a workflow list archived or deleted, an invalid adapter configuration). | The launcher, before it exits. | The seat, the error message, and that the seat stays stopped until the problem is fixed and the agents are started again (`kankan up`). |
| A2 Launcher failed | A launcher ends with any other error (an internal error, a Trello error) and its supervisor restarts it. Network errors give no alert: the comment could not be posted anyway. | The launcher, before it exits. | The seat, the error message, and that the supervisor restarts the launcher. |
| A3 Seat given up | The supervisor gives up after too many launcher failures in a short time (5 in 10 minutes). | The supervisor. | The seat, the last exit code, and that the seat stays stopped: read the audit log, then start the agents again. |
| A4 Board binding lost | The launcher finds that the board is no longer bound to this repository (different `registry-id`) and stops after its current task. | The launcher. | The seat and that it stops; how to bind again (`kankan init`). |
| A5 Different kankan | An agent command refuses because it runs a different kankan than its seat's launcher ([§16.2](#162-agent-commands)). | The agent command, before it refuses. | The seat, the version and directory of the launcher's kankan and of the command's, and how to restart the agents (`kankan stop`, then `kankan start`). |
| A6 Start at boot failed | `kankan up` fails while it runs without a terminal (in practice, started by `kankan autostart` at boot). | `kankan up`. | The error message, and that the agents of this project did not start. |

**Comment.** Every alert comment has:
1. a first line `kankan alert: <title>`, with the alert's title from the table and the seat when there is one; for a repeated alert it ends with the counter `+N since <time>` (see "Repeats"), for example `kankan alert: Launcher failed (seat dev1) +3 since 2026-11-22 10:15 UTC`;
2. the problem, in the words of the message shown in the agent's session or printed by the command;
3. what to do;
4. the machine's host name and the kankan version that posted it;
5. the mention of the board's admins other than kankan's own account (the people [§14.2](#142-notifications) mentions for cards kankan created).

**Repeats.** A launcher restarted by its supervisor, or an agent that keeps running commands, can meet the same problem many times. The same alert is the same alert type, for the same seat (or none, for A6), with the same problem text; the counter, the host name, the version line and the mention are not compared. A different problem text is a different alert: for example a different version in A5. When the same alert is due again within 24 hours of kankan's latest comment for it, kankan posts the new comment and then deletes that previous one, so a problem that keeps happening is a single comment, at the top of the comments, whose counter grows:
- the first occurrence has no counter;
- the second has `+1`, the third `+2`, and so on: `+N` counts every occurrence after the first, including those not posted because of the rate limit below;
- `since` keeps the time of the first occurrence, in UTC.

After 24 hours without the same alert, or after the user deleted its comment or archived the card, the next occurrence starts again without counter. Only kankan's own alert comments are compared; comments written by the user are never matched or deleted.

Each repeat mentions the board's admins again; deleting the previous comment removes its notification on Trello, so the user finds one notification per problem. Because repeats replace their comment instead of adding one, a repeating problem never pushes a different alert out of the latest 30.

**Rate limit.** An agent that keeps running commands could otherwise post an alert every few seconds, and every post uses Trello requests that the agents need for their work. So the same alert is posted at most once every 5 minutes (`alert_min_interval_minutes` in the project configuration; 0 removes the limit). An occurrence within that time makes no Trello request: it is only recorded in the audit log and counted in the next comment's `+N`. A different alert, even of the same type and seat, is posted at once. `kankan up`, `kankan start` and `kankan agent` reset the limit, so after a repair attempt an alert that is still due is posted at once; for A5 the remedy itself, `kankan stop` then `kankan start`, resets it.

**Never in the way.** Posting an alert never changes what kankan does: the launcher still exits with the same code, the supervisor still restarts it, the agent command still refuses, `kankan up` still fails. When the alert cannot be posted (Trello unreachable, credential refused, `kankan` list missing or archived), it is only recorded in the audit log; it is not posted later, and the previous comment for the same alert stays as it is. When the previous comment cannot be deleted after the new one was posted, both stay until old alerts are removed. Posting adds at most 15 seconds to the exit, waiting for another process's post included.

### 30.4 What the user does

- **Watch.** Trello notifies the board's admins of each alert; the `Alerts` card shows them newest first.
- **Act.** Each alert says what to do. Nothing has to be done on the card itself: kankan does not wait for an answer and never reads replies there.
- **Clear.** Delete comments or archive the card at will.

### 30.5 Agents

Agents see no difference. An agent command that refuses (A5) answers as before; the alert is posted by the command itself, so the user learns about it even when the agent does not report it.

### 30.6 Changes to the initial specification

Once implemented, this feature changes chapters 1–20 of this file as follows; until then those chapters describe the behaviour without alerts.

**§8.1 Process chain.** Add: "The launcher, the supervisor and `kankan up` without a terminal report problems that stop agents as alerts on the `Alerts` card ([§30.3](#303-alerts))."

**§14.2 Notifications.** Add: "Problems of kankan's agents that belong to no card are posted as comments on the `Alerts` card of the `kankan` list, mentioning the board's admins ([§30](#30-alerts-not-implemented))."

**§15.2 Situations and behaviour.** In the rows "The launcher dies", "Different `registry-id`" and "Workflow list archived or deleted", add: "alert on the `Alerts` card". Add a row: "Supervisor gives up after repeated launcher failures | The seat stays stopped; alert on the `Alerts` card."

**§15.5 `kankan doctor`.** In "Project", add: "the `Alerts` card (created at the top of the `kankan` list when missing; description rewritten when outdated)."

**§16.2 Agent commands.** After the sentence on the code identifier, add: "The refusal is also posted as an alert ([§30.3](#303-alerts), A5)."

### 30.7 Changes to the board settings specification

Once implemented, this feature changes [§21](#21-board-settings) as follows.

**§21.2 Board settings, "The `kankan` list".** The list holds one card per setting, plus the `Alerts` card ([§30.2](#302-the-alerts-card)) and the `Instructions` help card, which are not settings.

**§21.2 Board settings, table.** In the row "Card whose name is not a known setting", add: "The name `Alerts` is reserved for the alerts card and is never an unknown setting." In the row "Two cards with the same title", add: "Two `Alerts` cards: `Error` on both; alerts go to the upper one."

### 30.8 Changes to the card instructions specification

Once implemented, this feature changes [§23](#23-card-instructions) as follows.

**§23.6 The `Instructions` card, "The card".** Replace "kept by kankan as the **first card of the list**, above the setting cards" with "created at the **top of the list**, above the setting cards, just before kankan creates a missing `Alerts` card above it ([§30.2](#302-the-alerts-card)); kankan never moves it afterwards".

**§23.6 The `Instructions` card, "Keeping it current".** Remove the sentence "`doctor` also moves the card back to the top of the `kankan` list when another card is above it, and prints "Instructions card moved to the top of the kankan list"." Replace "`doctor --no-fix` only reports that the card is outdated or not at the top" with "`doctor --no-fix` only reports that the card is missing or outdated".

**§23.9 Acceptance tests, test 8.** Replace "`init` creates the `Instructions` card, first in the `kankan` list, with blocks for every configured agent type; a card dragged above it is put back below it by the next `doctor`, and `doctor --no-fix` reports it;" with "`init` creates the `Instructions` card second in the `kankan` list, below the `Alerts` card, with blocks for every configured agent type; a card dragged above it stays there after `doctor`;".

### 30.9 Changes to the questions specification

Once implemented, this feature changes the Q&A behaviour as follows.

**§15.2, row "`Q&A` list archived or deleted".** Add: "When the Q&A pool stops, alert A1 on the `Alerts` card ([§30.3](#303-alerts)); the other seats post nothing."

### 30.10 Acceptance tests

1. A launcher stopping on a configuration problem (the `Q&A` list archived under a running Q&A pool) posts A1 on the `Alerts` card, mentioning the board's admins; the launcher's exit code and the supervisor's behaviour are unchanged.
2. A launcher failing with an internal error posts A2 without counter; its supervisor restarts it; the same failure within 5 minutes posts nothing and is recorded in the audit log; the same failure after 5 minutes posts a comment ending its first line with `+2 since <time of the first>` (the occurrence not posted is counted) and deletes the first one; a failure with a different message posts a separate comment at once and leaves the other.
3. After 5 failures in 10 minutes, the supervisor posts A3.
4. An agent command running a different kankan than its launcher refuses with `config_error` and posts A5 with both versions and directories; a second command with the same mismatch within 5 minutes posts nothing; after `kankan stop` and `kankan start`, the same mismatch posts at once, replacing the comment with a `+2` one.
5. With the `Alerts` card archived, the next alert creates a new `Alerts` card at the top of the `kankan` list.
6. With Trello unreachable, an alert is recorded only in the audit log, and the launcher exits with the code it had without this feature, after at most 15 seconds more.
7. `kankan doctor` creates a missing `Instructions` card and then a missing `Alerts` card at the top of the `kankan` list (with both missing, `Alerts` ends up first), and rewrites an edited description; cards the user reordered stay where they are; `--no-fix` reports each missing or outdated card and writes nothing.
8. A card named `Alerts` is not an unknown setting; two of them get `Error`.
9. `kankan up` run without a terminal with a missing agent CLI posts A6; run from a terminal it posts nothing.
10. After more than 30 different alerts, the oldest of kankan's alert comments on the card are deleted; the user's comments stay.
11. The same alert due more than 24 hours after kankan's latest comment for it posts a new comment without counter and leaves the old one; after the user deletes the latest comment, the next occurrence also starts without counter.
12. When deleting the previous comment of a repeated alert fails, the new comment is posted all the same and both stay.
13. With `alert_min_interval_minutes` set to 0, every occurrence is posted; `kankan up` and `kankan agent` reset the limit like `kankan start`.

### 30.11 Out of scope

- Alerts while Trello is unreachable or the credential is refused, and posting them later.
- A "resolved" comment when a problem goes away, or an `Error` label on the `Alerts` card while problems are open.
- Reading replies or reactions on the `Alerts` card.
- Other channels (email, chat).
- Problems of one card, which stay on that card.
- The launcher noticing by itself that kankan was upgraded while it runs: the agent commands detect it (A5).

## 31. Unexpected agent dialogs and logged-out agents (not implemented)

### 31.1 Scope

Agent CLIs sometimes show a dialog that waits for a key: a model retirement notice, a new terms screen, an update offer, a survey. kankan answers the dialogs it knows ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)); any other screen is *unrecognized* and kankan never writes to it.

**Observed case (live agents run of 2026-11-26).** Codex, started with `gpt-5.6-sol`, became ready, kankan assigned it a card and sent `/new`; Codex then showed "GPT-5.6 Sol retires on December 23, 2026. Switch to GPT-6.2 Sol to continue working in Codex. › 1. Try new model 2. Use existing model". The prompt was never sent, the card stayed in `codex-1 · In Progress`, and nothing appeared on the board: an unrecognized screen gets `Error` only in the `working` state, after the inactivity time, and the seat had not reached `working` because its prompt was still pending. The task would have waited forever.

This feature:
1. never lets a seat that holds a card wait silently on an unrecognized screen: the card gets `Error` with the screen's last lines after a short time, in every launcher state ([§31.3](#313-seat-blocked-by-an-unrecognized-screen));
2. lets the user unblock it from the board by replying with the keys to press ([§31.4](#314-answering-from-the-board)), and clears the `Error` by itself when the screen is recognized again;
3. reports an unrecognized screen of a seat with no card ([§31.5](#315-seat-without-a-card));
4. waits for the screen to settle after an agent starts before writing to it, so a dialog that opens a moment after startup does not receive kankan's text ([§31.6](#316-settled-screen-before-the-first-write));
5. adds Codex's model retirement notice to the known dialogs ([§31.7](#317-new-known-dialog-codex-model-retirement));
6. stops an agent type whose login expired from failing card after card, tells the user to log in again, and resumes by itself after the login ([§31.8](#318-logged-out-agent)).

### 31.2 Terms

- **Recognized screen:** a screen the agent's adapter classifies as ready, working, usage limit, trust window or known dialog ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)).
- **Unrecognized screen:** any other screen. kankan still never writes to it on its own ([§18.3](#183-acceptance-tests), test 32).
- **Blocked seat:** a seat whose agent has shown an unrecognized screen without interruption for `screen_blocked_minutes` (project configuration, default 3).

### 31.3 Seat blocked by an unrecognized screen

**When.** A seat is checked for a blocked screen whenever it holds a card, whatever the launcher's state: a claimed card whose new-conversation command or prompt is not yet sent, `working`, `suspending`, `closing`, `waiting_human`, and the Q&A seat's states ([§31.10](#3110-changes-to-the-questions-specification)). Startup keeps its own deadline ([§31.3.1](#3131-startup)).

**What the user sees.** The card gets `Error` with one comment:

> kankan: codex-1's agent shows a screen kankan does not recognize, and its task cannot go on. Last lines of the screen:
> ```
> (up to the last 15 non-blank lines, colours and URLs removed)
> ```
> kankan's last write to the agent was `/new` 4 minutes before the screen appeared. Answer it in the agent's session (`tmux attach -t ai-<project>-codex-1`), or reply on this card with `keys:` and the keys to press, for example `keys: 2` or `keys: Down Enter`. To answer this screen automatically next time, add it as a known dialog (`kankan adapter check codex-1` shows how kankan classifies it).

The mention follows [§14.2](#142-notifications). The line about kankan's last write appears only when a write was sent less than one minute before the screen appeared, since that write may have gone to the dialog. One comment per blocked episode; a screen that changes into another unrecognized screen keeps the same episode.

**Recovery.** When the screen is recognized again (the user answered in tmux or from the board, or the dialog closed by itself), kankan removes the `Error` it set for this episode and comments "kankan: the agent's screen is recognized again; the task goes on." Then the launcher continues where it stopped: it sends the pending new-conversation command or prompt when the screen is ready, or keeps observing the working agent. An `Error` the user removes by hand while the screen is still unrecognized is not set again for the same episode.

**What does not change.** A screen that is ready without a signal for the inactivity time still gets "agent stopped without a signal" ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)); a blocked screen is reported only by this rule, after `screen_blocked_minutes` instead of the inactivity time. The card stays with the seat and in its list; no work is lost.

#### 31.3.1 Startup

While an agent starts (or restarts between roles), an unrecognized screen is covered by the startup deadline as today ([technical §8.3](spec_technical.md#83-launcher-startup)). The failure comment on the card, and the audit log, add the screen's last lines, as in [§31.3](#313-seat-blocked-by-an-unrecognized-screen).

### 31.4 Answering from the board

While a card has the `Error` of a blocked seat, a comment from a board member other than kankan's own account whose first line is `keys:` followed by one or more key names, separated by spaces, is sent to the agent as those keys, in order.

- **Key names:** a single letter, digit or punctuation character; `Enter`, `Esc`, `Tab`, `Space`, `Up`, `Down`, `Left`, `Right`, `BSpace`. Names are case-insensitive. At most 10 keys.
- **Same screen only.** kankan sends the keys only when the agent still shows the screen reported in the comment; otherwise it sends nothing and comments "kankan: the screen changed since it was reported; keys not sent." With the new screen's last lines when it is still unrecognized.
- **Reply.** After sending, kankan comments "kankan: sent the keys `2` to the agent." Each `keys:` comment is used once. A comment with invalid key names gets "kankan: not sent: unknown key `F13`; use …" listing the key names.
- **Esc.** kankan itself never sends `Esc` or other interrupt keys ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)); a user's `keys:` comment may, because the user chose it.
- Other comments on the card are not forwarded while the seat is blocked, as before.

### 31.5 Seat without a card

An agent with no card (an idle seat, or the Q&A seat between conversations) can show an unrecognized screen too; it blocks the next task. After `screen_blocked_minutes`:
- `kankan status` shows the seat as `blocked: unrecognized screen since <time>`, with the screen's last lines under `--verbose`;
- the audit log records it once per episode;
- the seat takes no new card while its screen is unrecognized: a task is claimed only on a recognized screen, so no card is moved to its `In Progress` list meanwhile;
- with the alerts feature, the `Alerts` card gets alert A7 ([§31.11](#3111-changes-to-the-alerts-specification)).

### 31.6 Settled screen before the first write

Some dialogs open a few seconds after the agent first looks ready (Codex shows its retirement notice after it has loaded its model list). After an agent starts or restarts, kankan writes the first text only once the screen has been ready for `ready_settle_seconds` (project configuration, default 10) without interruption. Later writes keep the rule of [technical §8.6](spec_technical.md#86-pane-observation-and-writes): each one needs a ready screen at the time of the write.

### 31.7 New known dialog: Codex model retirement

Codex's model retirement notice ("… retires on …", "Use existing model") becomes a known dialog of the default Codex adapter, answered with **Use existing model**. The model of a task is chosen on the board ([§21](#21-board-settings)); switching silently would run the task with a model nobody chose. kankan records the notice in the audit log with its text, so the date of the retirement is not lost. When the model is withdrawn, the model check of the board settings reports it.

### 31.8 Logged-out agent

**Problem.** An agent's login can end while agents run: an expired or revoked token, a password change, an ended subscription. Today only `kankan doctor` checks the login, once, and only warns. Afterwards the agent answers each prompt with an error and returns to its prompt; after the inactivity time the card gets "agent stopped without a signal", and the seat claims the next card and fails it the same way: one card every few minutes, until `Backlog` is full of `Error`. An agent that starts logged out shows a login screen, and its start fails at the deadline with a reason that does not mention the login.

**Detection.** kankan recognizes a logged-out agent by its screen: a login screen, or a login error message such as "Please run /login" or "OAuth token has expired" in the last lines, when the agent is not working. Since an agent's own output can contain such words (for example while it works on login code), kankan confirms with the agent type's login check (`claude auth status`, `codex login status`, as `kankan doctor` uses): when the check says logged in, the screen is not treated as logged out and the other rules apply. When the check does not answer in time, the screen alone decides.

**Per agent type.** All seats of one agent type on this machine share one login, so a logged-out agent stops its whole type in the project: no seat of that type claims a card, and a Q&A seat of that type opens no conversation, until the login is back. The other agent types go on working.

**What the user sees.**
- The card of each seat of that type that holds a task, once that seat shows the logged-out screen, gets `Error` with the comment: "kankan: codex is logged out on `<host>`, so its tasks wait. Log in again: `codex login` in a terminal of `<host>`, or `/login` in the agent's session (`tmux attach -t ai-<project>-codex-1`). kankan resumes the task by itself after the login." The mention follows [§14.2](#142-notifications).
- `kankan status` shows `logged out since <time>` on every seat of that type, and `kankan doctor` reports the login check as failed.
- With the alerts feature, the `Alerts` card gets alert A8 once for the type ([§31.11](#3111-changes-to-the-alerts-specification)), also when no seat holds a card.

**Recovery.** While a type is logged out, kankan runs its login check every `login_poll_minutes` (project configuration, default 2), once for the whole project. When the check passes:
- kankan removes the `Error` it set for the login and comments "kankan: codex is logged in again; the task goes on.";
- each seat of that type that held a task sends the task prompt again (`Run the current kankan task`), in the same conversation, when its screen is ready; the agent reads the task's state with `kankan task` as usual, so work already committed on the branch is kept;
- the seats of that type claim cards again.

**No loop.** If an agent shows the logged-out screen again within 5 minutes of a recovery while the login check says logged in (the check and the agent disagree), kankan does not resend by itself again: it comments "kankan: the login check says codex is logged in, but the agent still refuses; log in in the agent's session (`/login`), then remove `Error` from this card." Removing `Error` from the card then makes kankan send the prompt again.

**Startup.** An agent that starts on a login screen is not a failed start: its launcher stays, with the agent running, and the type is logged out as above, so the user can log in from the agent's session. The startup deadline applies again from the moment the login is back.

**Advance warning.** Claude Code announces the end of its login in advance, at the bottom of its screen, with exactly: `⚠ Your login expires in 1 day · run /login to renew` (the time varies). The agent still works normally, so this line never makes the agent logged out, never changes the screen's classification and never stops a task. kankan passes it on instead, so the user can renew before the tasks stop:
- `kankan status` shows on every seat of that type `login expires in 1 day (seen <time>)`, until the warning is no longer on any of its screens for an hour or the type is logged out;
- the audit log records it once per type and day;
- with the alerts feature, the `Alerts` card gets alert A9 once per type and day ([§31.11](#3111-changes-to-the-alerts-specification));
- without the alerts feature, kankan comments the warning once per type and day on the card the seat is working on, if any, without a label: "kankan: claude's login on `<host>` expires in 1 day; run `/login` in an agent's session (`tmux attach -t ai-<project>-claude-1`) or `claude /login` in a terminal of `<host>` to renew it, or the tasks of claude stop when it expires."

kankan never types `/login` itself: the login needs the user's browser.

**Usage limits** stay as they are ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)): a usage limit is not a logout.

### 31.9 Changes to the initial specification

Once implemented, this feature changes chapters 1–20 of this file as follows; until then those chapters describe the behaviour without it.

- **§14.1 Labels, row `Error`:** the causes include "unrecognized screen while holding a card ([§31.3](#313-seat-blocked-by-an-unrecognized-screen))"; kankan removes this `Error` itself when the screen is recognized again.
- **§14.1 Labels, row `Error`:** the causes also include "agent type logged out ([§31.8](#318-logged-out-agent))", removed by kankan after the login.
- **§14.3 Answers through comments:** a `keys:` comment on a card blocked by an unrecognized screen is sent to the agent as keys ([§31.4](#314-answering-from-the-board)).
- **§15.2 Situations and behaviour, row "Agent alive but stuck":** an unrecognized screen gets `Error` with the screen's last lines after `screen_blocked_minutes` in any state holding a card, and is unblocked from tmux or with `keys:`; other stuck agents are unchanged. New row "Agent logged out": its type takes no card; `Error` with the login steps on each card held; resumed after the login check passes ([§31.8](#318-logged-out-agent)).
- **§18.3 test 32:** "Unknown screen: no writes" becomes "Unknown screen: no writes by kankan; `Error` with the screen after `screen_blocked_minutes` in any state holding a card, removed when the screen is recognized again".
- **§18.3 test 35:** known dialogs include Codex's model retirement notice, answered with "Use existing model".
- **§15.5 `kankan doctor`:** unchanged; the login check it runs is also used while agents run ([§31.8](#318-logged-out-agent)).
- **§18.3 new test:** a logged-out agent type takes no card and resumes after the login.
- **Technical §8.3, §8.4, §8.5 step 3, §8.6, §8.7, §18.1:** see [technical §31.12](spec_technical.md#3112-changes-to-the-initial-technical-specification).

### 31.10 Changes to the questions specification

Once implemented, this feature changes the Q&A behaviour ([§22](#22-questions-qa), [§29](#29-qa-agent-pool)) as follows. Each agent of the Q&A pool follows [§31.3](#313-seat-blocked-by-an-unrecognized-screen) while it holds a conversation's card (the `Error` goes on the Q&A card) and [§31.5](#315-seat-without-a-card) between conversations. A `keys:` comment on a blocked Q&A card is a key answer, never a new question turn. While the pool's agent type is logged out ([§31.8](#318-logged-out-agent)) no conversation is opened; a conversation an agent held gets `Error` and is resumed after the login; new comments on Q&A cards wait as they do while every agent is busy.

### 31.11 Changes to the alerts specification

Add to the table of alerts of [§30.3](#303-alerts): **A7 Agent screen not recognized** — when a seat with no card shows an unrecognized screen for `screen_blocked_minutes`; posted by the launcher; the comment gives the seat, the screen's last lines, `tmux attach -t …` and how to add a known dialog. The same alert is the same seat with the same screen. Add **A8 Agent logged out** — when an agent type is logged out ([§31.8](#318-logged-out-agent)); posted by the launcher that detects it, once per type and episode (the other seats of the type find it already posted); the comment gives the type, the host, the login commands and that the type's tasks wait. Add **A9 Agent login expires soon** — when an agent shows its advance login warning ([§31.8](#318-logged-out-agent)); posted once per type and day; the comment gives the type, the host, the time left as the agent printed it and how to renew. Until the alerts feature is implemented, [§31.5](#315-seat-without-a-card) and [§31.8](#318-logged-out-agent) apply without A7, A8 and A9 (the advance warning is then commented on the working card).

### 31.12 Acceptance tests

1. A fake agent that turns unrecognized after kankan sent the new-conversation command, before the prompt: after `screen_blocked_minutes` the card gets `Error` with the screen's last lines and the "last write" line; the prompt is not sent.
2. The same screen in `working`, `suspending`, `closing` and `waiting_human`: `Error` after `screen_blocked_minutes`, not after the inactivity time.
3. The screen becomes ready again: kankan removes its `Error`, comments, and sends the pending prompt.
4. `keys: 2` on the blocked card: the key reaches the pane once; kankan comments; a second read of the same comment sends nothing.
5. `keys: 2` after the screen changed: nothing is sent; kankan comments with the new screen.
6. `keys: F13`: nothing is sent; the reply lists the key names.
7. The user removes the `Error` while the screen is still unrecognized: it is not set again in the same episode.
8. An idle seat with an unrecognized screen: no card is claimed; `kankan status` shows `blocked`; with alerts, A7 is posted once.
9. A dialog that appears 5 s after the agent first looks ready receives no text from kankan.
10. Codex's retirement notice is answered with "Use existing model" and recorded in the audit log; the task runs with the board's model.
11. The Q&A seat blocked during a conversation: `Error` on the Q&A card; `keys:` is not a question turn.
12. A fake agent shows a login error after the prompt and the fake login check fails: the card gets `Error` with the login comment within one poll; no seat of that type claims a card; a seat of another type still does.
13. The login check passes again: the `Error` is removed, kankan comments, the prompt is sent once more to the seat, and the type's seats claim cards again.
14. The login error text on the screen while the login check passes: not treated as logged out.
15. The login error again within 5 minutes of a recovery while the check passes: no automatic resend; the comment asks for `/login`; removing `Error` sends the prompt.
16. An agent that starts on a login screen: the launcher stays, the type is logged out; after the login the start completes.
17. Two seats of the logged-out type: one login check per `login_poll_minutes` for the project.
18. A working Claude screen ending with `⚠ Your login expires in 1 day · run /login to renew`: classified as working (or ready), not logged out; `kankan status` shows the warning; one comment (or A9) per type and day, also with two seats showing it.

## 32. Notifications through card members (not implemented)

### 32.1 Scope

Today kankan notifies people by writing `@username` mentions in its comments ([§14.2](#142-notifications)): the card's creator, or the board's admins for the cards kankan created. A mention reaches only the people kankan chose, only on the comments kankan chose, and the user cannot opt out of one card.

This feature lets Trello notify instead. Trello notifies a card's **members** about the card's changes (comments, moves, archiving) without any mention. kankan gives the cards it works on members, when they have none, and stops writing mentions on cards that have members. A card's members are the people to notify about it: the user changes that list on Trello, and kankan respects it, including an empty one.

### 32.2 Terms

- **Members to add:** the board's admins and normal members, except kankan's own account. Board observers are not added.
- **Card without members:** a card whose members, ignoring kankan's own account, are none.
- **Card that has had members:** a card that had at least one member other than kankan's own account at any time, whoever added them (the user, another person, or kankan).

### 32.3 When kankan adds members

kankan adds the members to add to a card **without members that has never had members**, at these moments:

1. an implementer claims the card from `Backlog` ([§9](#9-task-choice)), before kankan's "started implementing" comment;
2. an agent of the Q&A pool takes the card to start a conversation ([§22.3.1](#2231-start)), including a card dragged back into `Q&A`, before the agent's first answer;
3. kankan does not start the card because its agent headings are invalid ([§23.4](#234-errors)), before the `Error` comment;
4. the card first appears in the `kankan` list: when kankan creates it (setting cards and the `Instructions` card created by `init` or `doctor`, the `Alerts` card of [§30.2](#302-the-alerts-card)), or when kankan first reads a card the user created in that list or moved into it.

A card that has members keeps them: kankan never adds members to it, never removes any, and never changes its members in any other way. A card that has had members and has none any more (the user removed them all, for example themselves to stop the card's notifications) never gets members from kankan again.

When adding the members fails (Trello unreachable or refusing), kankan goes on as if the card had no members: the work is not delayed, and the next moment of the list above tries again.

### 32.4 Notifying

Every comment that notifies someone today (`Question`, `Error` and `Blocked`, Q&A answers, handoff summaries, invalid setting cards, invalid agent headings, alerts) is written according to the card's members at that moment:

| The card at the moment of the comment | Comment |
|---|---|
| has members | written without a mention; Trello notifies the card's members |
| is without members and has had members | written without a mention; nobody is notified, as the user chose by removing the members |
| is without members and has never had members (adding them failed, or the card reached a notifying moment by another path, for example moved by the user directly into a seat's list) | written with the mention of [§14.2](#142-notifications): the card's creator, or the board's admins other than kankan's account when kankan created the card or Trello no longer knows the creator |

No other kankan comment carries a mention.

### 32.5 What the user sees

- **One notification when added.** Each person added to a card receives Trello's own notification that kankan's account added them to the card, once per card.
- **Every comment notifies.** Trello notifies a card's members about every comment by someone else, so kankan's routine comments (for example "started implementing", the notes of agents, "forwarded to the agent") notify the members too, not only `Question`, `Error` and `Blocked`. The labels still tell which cards need the user.
- **Long Q&A answers.** An answer split into several comments ([§22.3.2](#2232-answer)) notifies the members once per part.
- **Opting out of a card.** A person who does not want a card's notifications removes themselves from its members. When the last member leaves, the card stays silent: kankan neither adds members again nor mentions anyone on it.
- **Choosing who is notified.** A person who creates a card with members (for example only themselves) keeps that choice: kankan adds nobody.
- **Own changes.** Trello never notifies people about their own comments and changes; kankan writes with its own account ([§14.2](#142-notifications)), so its comments notify every member.

### 32.6 Agents

Agents see no difference: the agent commands are unchanged, and the comments they cause are written with or without a mention as in [§32.4](#324-notifying).

### 32.7 Changes to the initial specification

Once implemented, this feature changes chapters 1–20 of this file as follows; until then those chapters describe notifications through mentions.

**§6.2 Credentials.** Replace "so that kankan's mentions notify the user" with "so that Trello notifies the user about kankan's comments ([§14.2](#142-notifications))".

**§13.2 Signals, table.** In the rows `ask`, `fail`, `answer` and `fail` in a Q&A task, replace "and mention" with "notifying the card's members ([§14.2](#142-notifications))".

**§14.2 Notifications.** Replace the paragraph with: "kankan acts through its **own Trello account** (the token's owner), invited to the user's boards. Trello notifies a card's members about its comments and changes; kankan gives the cards it works on members when they have none and have never had any: the board's admins and normal members other than its own account ([§32.3](#323-when-kankan-adds-members)). Comments on a card with members carry no mention. A card whose members were all removed is not notified. A card that never had members gets a mention on every `Question`, `Error` and `Blocked`: the card's creator, or, when kankan's account created the card (or Trello no longer knows the creator), the board's admins other than kankan ([§32.4](#324-notifying)). Trello never notifies anyone about their own comments, which is why kankan must not use a person's token."

**§18.3 Acceptance tests, test 30.** Replace "`ask`: label and mention" with "`ask`: label, and the card's members notified (a mention only for a card that never had members)".

### 32.8 Changes to the board settings specification

**§21.2 Board settings, table, row "Invalid value".** Replace "with a mention ([14.2](#142-notifications))" with "notifying the card's members ([14.2](#142-notifications))". The same in the row "Card whose name is not a known setting".

**§21.5 Acceptance tests, test 2.** Replace "with one comment and a mention" with "with one comment that notifies the card's members".

### 32.9 Changes to the questions specification

**§22.3.2 Answer.** Replace "kankan posts the text as a comment and mentions the person behind the card ([14.2](#142-notifications))" with "kankan posts the text as a comment, which notifies the card's members ([14.2](#142-notifications))". Replace "only the last one mentions the user, so there is one notification" with "the card's members are notified about each part; a mention, when [§32.4](#324-notifying) requires one, is only on the last part".

**§22.3.4 Errors and §22.3.5 Handoff to implementation.** Replace "a mention" and "a comment mentioning the user" with a comment notifying the card's members ([14.2](#142-notifications)).

**§22.8 Acceptance tests.** In test 1, replace "gets an answer as a comment mentioning its creator" with "gets the board's admins and normal members other than kankan as members, and an answer as a comment without mention". In test 4, replace "with a single mention on the last one" with "without mention when the card has members".

### 32.10 Changes to the card instructions specification

**§23.4 Errors.** Replace "with a mention ([14.2](#142-notifications))" with "notifying the card's members; a card without members that never had any first gets them ([§32.3](#323-when-kankan-adds-members))".

### 32.11 Changes to the alerts specification

Whichever of the two features is implemented second applies this change.

**§30.1 Scope and §30.3 Alerts, "Comment", item 5.** The `Alerts` card gets members when kankan creates it ([§32.3](#323-when-kankan-adds-members)); its alert comments notify the card's members and carry the mention of the board's admins other than kankan's account only when the card has never had members. A user who removes themselves from the `Alerts` card stops receiving alerts; when it is archived and kankan creates a new one, the new card gets members again.

**§30.3 Alerts, "Repeats".** "Each repeat mentions the board's admins again" becomes "each repeat notifies the card's members again"; deleting the previous comment still leaves one comment per problem.

### 32.12 Acceptance tests

1. A card without members claimed from `Backlog` gets the board's admins and normal members other than kankan's account as members, before the "started implementing" comment; observers are not added; a later `ask` comment carries no mention.
2. A card created with one member (the user) and claimed keeps exactly that member; its `Question` comment carries no mention.
3. A card whose members were all removed by the user after the claim gets `Question`, `Error` and `Blocked` comments without mention, and no members from kankan at any later moment, including a review claim and a drag into `Q&A`.
4. A card created in `Q&A` gets members when a pool agent takes it; its answers carry no mention, also when split into several parts.
5. A card with invalid agent headings and no members gets members before its `Error` comment; the comment carries no mention.
6. `kankan init` creates the setting cards and the `Instructions` card with members; a setting card the user creates in the `kankan` list gets members when kankan first reads it; an invalid value comment on it carries no mention.
7. With the request that adds members failing, the claim goes on, and the next `Question` on that card mentions the card's creator as today; the next moment of [§32.3](#323-when-kankan-adds-members) adds the members.
8. A card moved by the user directly into a seat's list, never having had members, gets a mention of its creator with its first notifying comment.
9. No kankan comment on a card with members, or on a card that has had members, mentions anyone.

### 32.13 Out of scope

- Removing members from cards, for example when a card reaches `Done`.
- Adding people who join the board after a card got its members.
- Choosing which board members to add (a setting or a list of people); the user edits each card's members on Trello.
- Adding members to cards kankan never works on (cards in `Done`, in other lists, or archived).
- Making Trello notify less: which changes notify a card's members is Trello's choice, configured by each person in Trello.
