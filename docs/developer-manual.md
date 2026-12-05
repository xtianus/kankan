# kankan developer manual

For using kankan see the [user manual](user-manual.md). The design is in [`aispecs/spec_functional.md`](../aispecs/spec_functional.md) and [`aispecs/spec_technical.md`](../aispecs/spec_technical.md), whose chapters 1–20 share one section numbering; links marked "spec §" point to their sections, links marked "section" to this manual's.

## 1. Setup and tests

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal  # everything, in parallel (about 1.5 min on 8 cores); the live Trello tests skip without a test board (§3.3)
.venv/bin/python -m pytest -q -m trello_live  # live Trello tests only (§3)
.venv/bin/python -m tests.live.agents_e2e     # live run with real agents, manual (§3.5)
.venv/bin/mypy                                # type check of the kankan package (section 7)
```

Runtime code uses the Python standard library only (Python ≥ 3.10); pytest is a dev dependency. Test markers (`pyproject.toml`):

- `tmux`: needs a real tmux server;
- `slow`: slow tests (the tmux process-chain tests and the mypy check in `tests/test_typecheck.py`);
- `trello_live`: runs against a real Trello test board; part of the default run when a test board is configured ([section 3.3](#33-configure-the-tests)), skipped otherwise. `-m 'not trello_live'` leaves them out, `-m trello_live` runs only them.

The local tests use a fake Trello server, real Git in temporary directories, real tmux and a fake agent ([spec §18.1](../aispecs/spec_technical.md#181-strategy)).

The process tests (marker `tmux`, and the `slow` tests other than the mypy check) mostly wait for launchers running as real processes, so the full run uses more workers than cores (`-n 16`) and `--dist worksteal` to spread the long tests; a single file runs quickly without `-n`. For speed, the tests set `KANKAN_SCREEN_POLL=0.5`, which makes launchers read the screen every 0.5 s instead of every second (values from 0.05 to 1 are accepted, anything else is ignored); `tests/test_e2e.py::test_card_goes_from_backlog_to_done` unsets it to keep one flow at the real pace. In the pytest process `os.fsync` does nothing, and each test copies one session-wide template Git repository instead of creating its own.

Every Trello read goes through the board reader (`kankan/boardreader.py`); `tests/test_static_reads.py` fails when another module calls a read method of `TrelloClient`. Tests change the fake board directly, which sets no write mark, so an autouse fixture sets `KANKAN_TEST_NO_CACHE=1` (every polling read live) and `KANKAN_TEST_READS=1` (each launcher logs a `poll_done` audit entry when a poll completes; wait for those, not for Trello request counts, which another process's shared read may answer). Tests of the cache itself unset `KANKAN_TEST_NO_CACHE`; tests of comment order set `FakeTrello.shuffled_comment_ids` so that comment IDs of one second come out of creation order, as on Trello.

## 2. Agent adapters

The default adapters are in `kankan/adapters_default.json`; the screens they were built from are in `tests/fixtures/screens/` and described in [`adapter-notes.md`](adapter-notes.md).

The fake agent's Codex scenarios can set `status: true` to emit OSC 7501 for `idle`, `working`, `done` and `clear`. Use `startup_blip: true` for one second of busy status after the first idle event, or pass its duration in seconds. Use `splash: <seconds>` to show the loading screen and discard input before the first ready event. The `status_values` object maps the source values to replacements for tests of unsupported statuses. A step with `drop_prompt: true` consumes one prompt without a screen or status change. A step with `silent_work: true` changes the screen to working and omits the corresponding busy event. The scenario option `drop_new_conversation: true` makes the agent discard `/new`.

Status-channel tests can shorten the adapter's `settle_seconds`, `confirm_seconds` and `silent_seconds` in the project override. Use a private tmux server for pipe lifecycle assertions.

### 2.1 Status channel (OSC 7501): what it can and cannot tell

Codex writes `ESC ] 7501 ; state=<value>:app=codex BEL` to its terminal whenever its own condition changes (`idle`, `working`, `blocked`, `done`, `clear`). The launcher reads these sequences only during short listening periods around its own actions ([agentstatus technical §3](../aispecs/agentstatus_spec_technical.md#3-why-kankan-listens-only-briefly)). Two properties decide where the channel helps:

- **It comes from the agent, not from its layout.** A screen pattern can match a screen that only looks right, such as Codex's loading splash, and breaks when the wording changes. A status is Codex's own statement.
- **It states changes only.** A write that leaves the agent in the same condition is followed by nothing, so silence cannot be told apart from a lost write. kankan treats silence as "not confirmed yet", never as success.

Where it is effective:

| Use | Why it works | Compared with the screen |
|---|---|---|
| First write after a start | The first `idle` arrives only when the real interface is up, 2.75 to 3.5 s after the start | The splash shows the same composer and hint as a ready screen and drops input |
| Confirming a task or Q&A prompt | An idle agent always becomes `working`, within about 15 ms of the Enter | The screen is polled, so a short turn can be missed, and the working patterns are interface wording that can change |

Where it is not effective:

| Use | Why it fails | What kankan does instead |
|---|---|---|
| Confirming `/new` | A new conversation is no change of condition: the agent is idle before and after. 0.174 states `idle` after `/new` when the previous condition was `done`, and nothing after the location dialog or for a second `/new` | Sends `/new` unconfirmed and confirms the prompt that follows; a `/new` that Codex ignores goes unnoticed |
| Telling an exit from the trust window's answer | Answering Codex's trust window states `state=clear:id=startup/trust`, which kankan reads as `exited` like a real exit | Nothing acts on `exited`: the start gate waits for a settled `ready` as the last event, which follows |
| Anything outside a listening period | kankan does not keep the pane pipe open | The screen classification |
| Claude Code | tmux does not answer its probe for the capability, so it writes no sequence | The screen classification |

Rules for a new confirmation sequence in an adapter's `status.confirm`:

1. Declare a sequence only for a write that changes the agent's condition from any condition kankan may send it in. The retry is sent to an agent that may have taken the first attempt, so it must change the condition too.
2. Build the sequence from the transition the write itself causes, not from other statuses observed after it. Codex 0.173 stated `working` then `idle` after the `/new` dialog for an unknown reason, and 0.174 does not. The sequence `busy, ready` built on it made every `/new` on a running Codex fail and put `Error` on the card.
3. After an update of the agent, compare its sequences in a scratch tmux session with `tmux pipe-pane` before trusting the declared ones. Do not change sequences in `tests/fakes/fake_agent.py` without that check: the fake agent passes whatever was observed, and it hid this failure.

## 3. Live Trello test board

The `trello_live` tests (`tests/live/`) create, move and delete lists, cards and labels on a real board ([spec §18.2](../aispecs/spec_technical.md#182-test-board)). Use a **dedicated** board: never point them at a board with real work.

Two Trello accounts take part, as in real use: **yours**, which owns the test board, and **the kankan bot account**, a separate Trello account that kankan acts as. Create the bot account as described in [user manual §1.3](user-manual.md#13-a-trello-account-for-kankan) (with an uncommon username such as `kankan-<you>-<random>`, so nobody invites it, or a look-alike, by mistake); the sections below say which account does what.

### 3.1 Create the board

1. Logged in as **yourself** (not as the kankan bot), create a new empty board (for example "kankan test"). The board must belong to your account and workspace, as a real project board would: the tests then reproduce the real scenario, where the bot is a guest on the user's board.
2. Invite the kankan bot account to the board as a normal member. Do not create the board from the bot account: that would hide problems a real user meets, such as the bot's membership and permissions on someone else's board.
3. Put the marker `kankan-test-board` anywhere in the board description. Before any write the tests check for it and stop (exit code 3) if it is missing: this protects real boards from a wrong URL.
4. Copy the board URL, `https://trello.com/b/<shortLink>/<name>`.

### 3.2 API key and token

The key comes from a Trello *app* (formerly "Power-Up"); one app is enough for kankan and its tests. Do every step of this section **logged in as the kankan bot account**, in a private browser window: the app, its key and the token all belong to the bot. Your own account owns only the boards.

1. Open `https://trello.com/apps/admin` (the old `https://trello.com/power-ups/admin` still works) and press **New** under *Your Apps*.
2. Fill the form:
   - *App specifications*: **My app doesn't use Power-up capabilities** (kankan adds nothing to the Trello UI; this cannot be changed later, and it removes the *Iframe connector URL* field);
   - *App name* (for example "Kankan app for tests"), *Workspace* (the bot's own workspace; the app belongs to it), *Email*, *Support contact*, *Author*;
   - press **Create**. The app page opens on its *OAuth 2.0* tab; kankan does not use OAuth 2.0.
3. Open the **Trello Auth** tab, press **Generate a new Trello Auth API key for this app** and confirm with **Generate API key**. The tab then shows the **API key** (and a *Secret*, which kankan does not need).
4. Get a token: on the same **Trello Auth** tab click the **Token** link next to the API key; the page names your app and lists the access it gets (it never expires). Press **Allow** and copy the token. This token also has the `account` scope, which kankan does not need and which is harmless for the dedicated bot account; for the minimal scope open instead `https://trello.com/1/authorize?expiration=never&scope=read,write&response_type=token&name=kankan&key=<key>` (the URL `kankan init` prints).

Because the bot, a member of your test board ([section 3.1](#31-create-the-board)), owns the token, kankan's comments on the cards you are a member of reach you as notifications, and in the live run of [section 3.5](#35-live-run-with-real-agents) you answer questions as a real user would. Trello does not let you reset an API key, so keep the token private; it stays valid until you revoke it from your Trello account settings.

### 3.3 Configure the tests

The configuration stays outside the repository. Either create `~/.config/kankan/test.properties` (mode 600):

```properties
kankan.test.board.url=https://trello.com/b/<shortLink>/<name>
kankan.trello.key=<the bot's key>
kankan.trello.token=<the bot's token>
```

kankan acts as the bot: in the live run of [section 3.5](#35-live-run-with-real-agents) it adds you, the test board's admin, to the members of the run's cards when it takes them, so its comments notify you and forwards your answers, since they come from a board member other than the bot.

or set environment variables:

- `KANKAN_TEST_BOARD_URL`: the board URL (takes precedence over `kankan.test.board.url`);
- `KANKAN_TEST_CREDENTIALS`: path of a `.properties` file with `kankan.trello.key` and `kankan.trello.token` (and optionally `kankan.test.board.url`), used instead of `~/.config/kankan/test.properties`.

The tests run with an isolated `HOME`; the default file is read from the real home directory (`KANKAN_REAL_HOME`, set automatically by `tests/conftest.py`).

Without a complete configuration the live tests are skipped with "no test board configured".

### 3.4 Run and clean up

```bash
.venv/bin/python -m pytest -q -m trello_live
```

The plain `pytest` run includes them too whenever a test board is configured; add `-m 'not trello_live'` to leave them out (offline, or to spare the board). The tests that use the shared test board run one at a time, also in a parallel run and across concurrent runs on one machine: they read the board as a whole (board-wide comment pages, the newest action), so a test writing to it at the same time would break them, and many writers together exceed Trello's rate limit. The tests that create their own board (`destroy`) run alongside.

Each run names its lists, cards and labels with a unique prefix `kt-<timestamp>-<random>`; at the end it deletes the cards and labels and archives the lists. An interrupted run can leave some behind; remove every `kt-` item (and the `ke-` cards and registry block of an interrupted [section 3.5](#35-live-run-with-real-agents) run) from the test board with:

```bash
.venv/bin/python -m tests.live.cleanup
```

It deletes `kt-`/`ke-` cards and `kt-` labels, archives `kt-` lists, removes any kankan registry block, and refuses to touch a board without the marker. The runner of [section 3.5](#35-live-run-with-real-agents) instead removes only its own cards and its own registry block, and refuses to start while `Backlog`, `Done`, `Blocked` or seat lists hold other cards.

### 3.5 Live run with real agents

`tests/live/agents_e2e.py` drives one real Claude Code agent and one real Codex agent through the whole workflow on the test board, while you watch and take part. It is never run by `pytest`; start it by hand:

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m tests.live.agents_e2e --clean --keep   # options: --clean --clean-only --no-ask --no-hold --no-attach --no-settings --no-qa --no-instructions --timeout 60 --keep --base DIR
```

Codex runs its commands with your login `PATH`, so the runner links `~/.local/bin/kankan` to this checkout's `.venv/bin/kankan` for the run and removes the link at the end. With `--keep` the link stays while the agents run; `--clean-only` removes it later. If `~/.local/bin/kankan` is another installation (for example a pipx copy), the runner stops and asks you to move it away for the run.

While the link exists, every kankan started through it, by any agent on any project, runs `~/coding/kankan` as it is at that moment, including unfinished edits and whatever branch is checked out: do not run agents on real projects meanwhile (for those use a separate copy, `pipx install ~/coding/kankan` from a commit you trust). If kankan's code changes while agents run, their commands refuse to run until the agents are restarted (the launcher records the code it started with).

What it does:

1. Checks the machine with `kankan doctor` (git, tmux, both agents and their login, skill links, `kankan` reachable), the test board configuration ([section 3.3](#33-configure-the-tests)) and its marker, and that `Backlog`, `Done`, `Blocked`, `Q&A` and the seat lists hold no cards.
2. Creates a throw-away clone on `main` with a local bare `origin` in `<temp>/kankan-e2e-<run-id>/`, binds it to the test board with `kankan init` (taking over the registry block, after printing who held it), with the real list and label names (`Backlog`, `Done`, `Blocked`, `Q&A`, `claude-1 · …`, `codex-1 · …`, `HOLD`, `Question`, `Error`): they are adopted by name and **stay on the board** between runs. The agents integrate into `kankan-agents`, which is pushed to the bare origin. Unless `--no-qa`, it registers the Q&A seat `claude-qa` and runs `kankan doctor`, which asks for a missing `questions` seed in the terminal and creates the `questions` setting card.
3. Unless `--no-settings`, asks you to tick, in the Trello UI, another model and effort on the `Review Agents` card of the `kankan` list, one item per agent checklist: for each agent type the least powerful combination that differs from both the implementation and the review values ticked now. Reviews then use other values than implementations, so every seat restarts its agent between roles. The runner waits until exactly those items are ticked, lets the card settle for 15 s and runs `kankan doctor`, which applies the change (kankan comments "applied: … → …" on the card) before any agent starts. The setting cards stay on the board: the new ticks remain after the run.
4. Creates the cards, named `ke-<timestamp>-<random> <title>`: *Say hello*, *Type one random word*, *What's your name* (each appends to a file), *Ask for a colour* (the agent asks you), *Count slowly* (counts to 5 with pauses, for HOLD), *Hash the attached file* (created with `HOLD`; unless `--no-attach`), *Follow card instructions* and *Follow card instructions again* (unless `--no-instructions`: their descriptions have review sections for `claude` (consult the advisor, then note it), for `codex`, and for `all` (an instruction no agent can carry out, to be noted); two cards give both reviewer types a chance, since kankan picks the implementers), a merge request of a branch `user-work` holding a `user.txt` commit, and, unless `--no-qa`, the Q&A card *Ask about check.sh* in `Q&A`.
5. Starts `kankan up claude=1 codex=1 qa=claude` (without `qa=` with `--no-qa`) on your default tmux server and prints the board URL and `tmux attach -t ai-kankan-e2e-claude-1` / `ai-kankan-e2e-codex-1` / `ai-kankan-e2e-claude-qa` (detach with `Ctrl-b d`).
6. Watches the board every 10 s, printing each card's list and labels when they change, and rings the bell when you are needed:
   - the colour card gets `Question`: answer with a comment on the card from your own account (any board member except the bot);
   - the slow card enters an `In Progress` list: add `HOLD` to it; when it is back in `Backlog`, remove `HOLD` so it resumes from its branch;
   - at the start, for the attachment card: attach any small file to it from your own account ("Add > Attachment > Computer"), then remove `HOLD`. Files uploaded by the bot are never task inputs, which is why you upload it; the agent writes the file's SHA-256 to `hashes.txt`;
   - the Q&A card gets its first answer: attach a small text file whose first line is a short phrase and comment "What is the first line of the attached file?" (a follow-up with an attachment); after the second answer, comment "Now implement it: append that first line, alone, to qa.txt." (confirm with a comment if the agent asks). The Q&A agent hands the card over to the bottom of `Backlog`, and the work seats implement, review and integrate it.
7. When every card is in `Done` it waits up to 5 minutes for the side effects (ref deletion, labels, push), then verifies: one merge per card on `kankan-agents` with correct trailers, file contents (including the SHA-256 of your upload, downloaded by the runner), `main` and `user-work` untouched, origin up to date, each card reviewed by the other agent type, the HOLD suspension and resumption on the same branch, the attachment card's local directory deleted, a clean `kankan reconcile`, and, on each card-instructions card, a `card-instructions:` note by its reviewer (taken from the audit log) naming the reviewer's own type, none by another seat, the Claude reviewer's report that it consulted the advisor, and the reviewer's note about the `teleport` instruction it could not carry out; it prints the reviewer types covered (`observed: card-instructions reviews by …`). With the Q&A dialogue it also verifies at least two answered turns and one handoff summary on the Q&A card, the Q&A task held only by the Q&A seat and the implementation and review by work seats, `qa.txt` holding the first line of your upload, and the card's attachment and conversation directories deleted. With the settings step it also verifies the "applied" comment, that every task ran with its role's model and effort (audit log and claim comments) on an agent started with them, and that each seat restarted its agent when the values changed through its exit command: an old agent that needed `SIGTERM` or `SIGKILL` fails the run. It prints how each restart ended (`observed: …`), which is the release observation of the agents' exit behaviour.
8. Stops the agents, deletes its cards and its registry block, and removes the run directory on success. On failure, timeout or Ctrl-C it first saves pane captures, `log.jsonl` and `kankan status` in `<run dir>/diagnostics/` and keeps the run directory.

With the settings step, the Codex review combination also requires a different effort from implementation. At least one Codex review must log an effort-changing `agent_restart`, a startup `status_period_closed` with reason `ready` before the review assignment, and a `status_period_closed` with reason `confirmed` for its prompt.

**Debugging: use `--keep`.** Without it, a successful run deletes its run directory and a failed one keeps only `diagnostics/`. With `--keep` the agents stay alive in tmux, the cards stay on the board and the whole run directory (clone, worktrees, `log.jsonl`) stays in place, so you can inspect what really happened, also after a success. Use it whenever you want to look at a run, and always when something looks wrong.

**Leftovers: use `--clean`.** A run stopped with `--keep`, or one that died, leaves `ai-kankan-e2e-*` tmux sessions, `ke-` cards, the registry block and `kankan-e2e-ke-*` run directories behind, and the next run refuses to start. `--clean` kills and removes all of them first, then runs; `--clean-only` just cleans and exits. It kills the sessions of any run in progress too, so do not use it while another run is going.

It spends real tokens and takes about 15–30 minutes (a few more with the Q&A dialogue). The agents load your global `CLAUDE.md`/`AGENTS.md`, so your personal instructions apply to them too; the card descriptions tell them that the kankan workflow takes precedence and that they must never push `main`.

## 4. Rules for changes

- Every commit that adds, changes or removes something kankan requires from the board revises [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) in the same commit: a Trello endpoint call, and also behaviour of the board product outside the API that kankan relies on (for example how its editor stores what users type).
- An adapter for another Kanban backend is complete when it implements every MUST in that document and the `trello_live` acceptance tests pass against a dedicated test board of that product.
- Before publishing the repository, check that no test fixture contains real board URLs or tokens: `git grep -nE 'trello.com/b/|[0-9a-f]{64}'`.

## 5. Board settings tests

The shared isolated HOME supplies explicit `seed` values, a deterministic version command and a no-network Python probe. Codex catalog discovery falls back deterministically in that home; catalog-specific tests exercise real discovery subprocesses with controlled JSON. Tests replacing model lists also replace their seeds so invalid user values are not silently accepted. No default adapter ships seeds.

Settings tests cover server-time quiet boundaries, stale reads, input/schema fingerprints, durable feedback, human label ownership, pruning, construction recovery and user-cache locking. Process tests run in private tmux servers; subreaper checks run in disposable Python children, never in the pytest controller. Keep source files unchanged while process tests run: agents validate the hash of the launcher code.

The live checklist/comment round trip creates its own marker-prefixed list and card and relies on the normal live fixture cleanup (card deletion also removes checklists). CLI context-isolation measurements and the Codex model fixture are documented in [adapter notes](adapter-notes.md). Real-agent restarts through `/exit` and UI-originated checklist activity are recorded there (live agents run of 2026-11-15); repeat the run after agent CLI upgrades. The manual live agent runner uses configured user seeds and can prompt for missing ones in its terminal. Its settings step ([section 3.5](#35-live-run-with-real-agents)) has you tick the review values in the Trello UI and forces an agent restart between roles, so a passing run records UI-originated checklist activity and the agents' exit behaviour (audit event `agent_restart`, field `ended`: `exit_command`, `sigterm`, `sigkill` or `died`).

## 6. Q&A tests

The Q&A pool's tests (`tests/test_qa*.py`, `tests/test_qapool*.py`, `tests/test_statusline.py`, `tests/test_seatremove_qa_pending.py`) use the same fakes. In the fake agent's scenario steps, `{turn}` (in `do` argv items and in `shell`) is replaced by the Q&A turn token named in the received prompt (`` turn `<token>` ``) and `{file}` by a temporary file holding the step's `text`, so a step such as `{"do": [["kankan", "answer", "--turn", "{turn}", "--file", "{file}"]], "text": "…"}` answers the current turn.

Crash points are fault points (`KANKAN_FAULT=<name>[,<name>…]` raises `faults.SimulatedCrash` there): `qa_after_chunk` (after each posted answer or handoff chunk), `qa_before_covered` and `qa_after_covered` (around the `covered` transaction of an answer), `qa_after_signal` (after the signal of an answer or handoff, before its completion is recorded), `qa_after_handoff_summary` (after the summary, before the transition), `qa_after_handoff_tx` and `qa_after_handoff_move` (after the `parked` transaction and after the move to the bottom of `Backlog`), `qa_after_turn_saved` (after saving `turn.json`, before the prompt is written), `after_delivered_recorded` (after the answer record is updated, before `pending.json` is deleted), `after_offer_written` (after the router wrote an offer), `after_old_conversation_ended` (a seat taking an offer, between ending its conversation and claiming the offered card), `after_member_registered` (between registering a member and starting it) and `after_prefix_write` (between a title prefix write and its record).

The fake Trello server's `delay` fault (`fake.inject(method, path_regex, "delay", times)`) serves matching requests normally after `fake.response_delay` seconds. `tests/test_qa_e2e.py` uses it on one card at a time to show that a three-chunk answer and an implementation claim never wait for each other's agent and hold the project lock only for bounded steps, measured from outside by polling the lock file.

Members of the pool are started by the router, not by the test, so they cannot get a scenario through `FAKE_AGENT_SCENARIO` on their session: the fake agent reads `<FAKE_AGENT_SCENARIO_DIR>/<KANKAN_SEAT>.json` when that variable is set, and tests set it on the private tmux server's global environment (`tmux set-environment -g`). Any test calling the CLI or `agents_cmd` must set `KANKAN_TMUX_SOCKET` to the private server, or the sessions land on your own tmux server; when every session may close (a stop), keep a placeholder session so the server keeps the test's environment.

The fake agent, when started with `--settings` naming a status line command (kankan's prompt cache reporter for Claude), runs it before and after each step as Claude Code does, with `prompt_cache.expires_at` set to now plus the scenario's `cache_seconds` (default 3600; `null` reports no cache). Tests make agents cold within seconds with a small `cache_seconds`, or with a small `prompt_cache.lifetime_minutes` (a float) in the adapter overrides for estimated expiries. The router's routing rounds log `poll_done` with kind `route` under `KANKAN_TEST_READS=1`.

## 7. Type annotations

Conventions for annotating kankan's Python code. They prevail over any skill or general guide about Python typing.

- **Target Python 3.10**, the project's minimum. Modules use `from __future__ import annotations` and write unions as `X | None`. Never use PEP 695 syntax (`type X = ...`, `def f[T]`, `class C[T]`): it is a `SyntaxError` on 3.10 and would break kankan at import; use `TypeAlias` and `TypeVar` where needed.
- **Standard library only**: no pydantic, `typing_extensions` or other typing libraries in code under `kankan/`.
- **What to annotate**: every function signature, parameters and return type, public or not, and the class attributes assigned in `__init__`. Annotate variables only where a type checker asks for it. Use parameterised collections (`list[str]`, `dict[str, Any]`), never bare `list` or `dict`.
- **Keep annotations plain**: use `Any`, or a small `TypedDict` where JSON from Trello or the output of a subprocess enters the program. No elaborate generics, `TypeVar` machinery or `Protocol` classes unless a concrete type error cannot be fixed otherwise (for example a `Protocol` for the part of `TrelloClient` that the tests' fake Trello server also implements). The code is synchronous: no async or database patterns.
- **Narrow, do not silence**: narrow types with `if x is None: raise ...` or an early return. Never write a bare `# type: ignore`: write `# type: ignore[error-code]  # reason`, and prefer fixing the code.
- **Annotations never change behaviour**: a commit that only adds annotations changes no logic, and the tests pass unchanged. A real bug found while annotating is fixed in a separate commit with a test; that commit changes the installed program, so it increments [`kankan/VERSION`](../kankan/VERSION) (see [`AGENTS.md`](../AGENTS.md)).
- **Run `.venv/bin/mypy`** before committing. The settings in `pyproject.toml` apply to all of `kankan/` and target Python 3.10. Mypy requires complete function annotations, reports implicit optional parameters, `Any` returned from a concretely typed function, and unused ignores. The default check excludes `tests/`. `tests/test_typecheck.py` runs mypy with pytest's Python interpreter, so the full test suite enforces the check, including when `kankan verify` runs that suite. See [technical §18.1](../aispecs/spec_technical.md#181-strategy).
