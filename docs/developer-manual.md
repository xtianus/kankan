# kankan developer manual

For using kankan, see the [user manual](user-manual.md). The functional and technical specifications cover the [workflow](../aispecs/workflow_spec_functional.md), [agents](../aispecs/workflowagents_spec_functional.md), [skills](../aispecs/workflowskills_spec_functional.md) and [operations](../aispecs/workflowops_spec_functional.md). Each functional file links to its technical companion.

## 1. Setup and tests

```bash
python -m venv .venv && .venv/bin/pip install -e '.[dev]'
setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal -m 'not trello_live'
.venv/bin/python -m pytest -q -m trello_live  # live Trello tests only (§3)
.venv/bin/mypy                                # type check of the kankan package (section 7)
```

An agent working on this repository can call the worktree's copy of kankan (`.venv/bin/kankan`) by path. Its agent commands, `skill show`, `card add`, `card read` and `card edit` are then handed to the kankan that runs the agent, so they act as if called as `kankan` ([kankan-path technical §2](../aispecs/kankan-path_spec_technical.md#2-handing-the-command-to-the-launchers-kankan)); every other command, such as `status`, runs in the copy. Set `KANKAN_OWN_CODE=1` to run the copy instead, for example `KANKAN_OWN_CODE=1 .venv/bin/kankan skill show kankan-review` to see a skill text you have just edited. With the variable, `card add` creates a real card and `card edit` changes a real one, and an agent command is refused when the copy's program files differ from those of the kankan that runs the agent: it is reported with `Error`, one comment on the card and alert A5 ([agents functional §11](../aispecs/workflowagents_spec_functional.md#11-version-mismatch)).

Runtime code uses the Python standard library only (Python ≥ 3.10); pytest is a dev dependency. Test markers (`pyproject.toml`):

- `tmux`: needs a real tmux server;
- `slow`: slow tests (the tmux process-chain tests and the mypy check in `tests/test_typecheck.py`);
- `trello_live`: runs against a real Trello test board; part of the default run when a test board is configured ([section 3.3](#33-configure-the-tests)), skipped otherwise. `-m 'not trello_live'` leaves them out, `-m trello_live` runs only them.

The local tests use a fake Trello server, real Git in temporary directories, real tmux and a fake agent ([workflow technical §21](../aispecs/workflow_spec_technical.md#21-test-strategy)).

The process tests (marker `tmux`, and the `slow` tests other than the mypy check) wait for launchers running as real processes, so the full run uses more workers than cores (`-n 16`) and `--dist worksteal` to spread the long tests; a single file runs quickly without `-n`. Most of the full run is limited by the CPU: more workers do not shorten it, and two full runs at the same time each take about twice as long. Mark a test that takes more than about 20 seconds as `slow`: every worker of a parallel run starts with the `slow` tests ([`tests/suite_speed.py`](../tests/suite_speed.py)), so that none is left running alone at the end.

The temporary files of the tests go to `/dev/shm` when it has 2 GB free and 4 GB of memory are available, otherwise to the system temporary directory. Set `PYTEST_DEBUG_TEMPROOT=<directory>` or pass `--basetemp` to choose another place. The directory of a passed test is deleted at once; those of failed tests stay under `pytest-of-<user>` there, and those in `/dev/shm` are lost at a restart. Change the working directory in a test only with `monkeypatch.chdir`, never `os.chdir`: a worker left in a deleted directory makes its next tests fail. For speed, the tests set `KANKAN_SCREEN_POLL=0.5`, which makes launchers read the screen every 0.5 s instead of every second (values from 0.05 to 1 are accepted, anything else is ignored). In the pytest process `os.fsync` does nothing, and each test copies one session-wide template Git repository instead of creating its own.

Every Trello read goes through the board reader (`kankan/boardreader.py`); `tests/test_static_reads.py` fails when another module calls a read method of `TrelloClient`. Tests change the fake board directly, which sets no write mark, so an autouse fixture sets `KANKAN_TEST_NO_CACHE=1` (every polling read live). Wait for the observable effect of a poll (board state, audit log entries, instance state), not for Trello request counts, which another process's shared read may answer. Tests of the cache itself unset `KANKAN_TEST_NO_CACHE`; tests of comment order set `FakeTrello.shuffled_comment_ids` so that comment IDs of one second come out of creation order, as on Trello.

Tests keep a real `devin` off PATH using the filter in [`tests/conftest.py`](../tests/conftest.py). Call `enable_devin(agent_path)` from [`tests/helpers.py`](../tests/helpers.py) to install the fake `devin`, built on [`tests/fakes/fake_agent.py`](../tests/fakes/fake_agent.py); catalog fixtures are [`devin-models.json`](../tests/fixtures/models/devin-models.json) and [`devin-models-full.json`](../tests/fixtures/models/devin-models-full.json).

The test environment also filters real Antigravity CLI installations out of PATH. Use `enable_agy(agent_path)` to install the fake Antigravity CLI and [agy-models.tsv](../tests/fixtures/models/agy-models.tsv) for catalog tests.

## 2. Agent adapters

The default adapters are in `kankan/adapters_default.json`; the screens they were built from are in `tests/fixtures/screens/` and described in [`adapter-notes.md`](adapter-notes.md).

The fake agent's Codex scenarios can set `status: true` to emit OSC 7501 for `idle`, `working`, `done` and `clear`. Use `startup_blip: true` for one second of busy status after the first idle event, or pass its duration in seconds. Use `splash: <seconds>` to show the loading screen and discard input before the first ready event. The `status_values` object maps the source values to replacements for tests of unsupported statuses. A step with `drop_prompt: true` consumes one prompt without a screen or status change. A step with `silent_work: true` changes the screen to working and omits the corresponding busy event. The scenario option `drop_new_conversation: true` makes the agent discard `/new`.

Status-channel tests can shorten the adapter's `settle_seconds`, `confirm_seconds` and `silent_seconds` in the project override. Use a private tmux server for pipe lifecycle assertions.

### 2.1 Status channel (OSC 7501): what it can and cannot tell

Codex writes `ESC ] 7501 ; state=<value>:app=codex BEL` to its terminal whenever its own condition changes (`idle`, `working`, `blocked`, `done`, `clear`). The launcher reads these sequences only during short listening periods around its own actions ([agents T§5.5](../aispecs/workflowagents_spec_technical.md#55-writes-and-confirmed-delivery), status channel). Two properties decide where the channel helps:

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

The `trello_live` tests (`tests/live/`) create, move and delete lists, cards and labels on a real board ([workflow T§21](../aispecs/workflow_spec_technical.md#21-test-strategy), live tests). Use a **dedicated** board: never point them at a board with real work.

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

Because the bot, a member of your test board ([section 3.1](#31-create-the-board)), owns the token, kankan's comments that mention you, and all comments on the cards you are a card member of, reach you as notifications, and in the live run of [section 3.5](#35-live-run-with-real-agents) you answer questions as a real user would. Trello does not let you reset an API key, so keep the token private; it stays valid until you revoke it from your Trello account settings.

For the optional workspace app that reports open card details, see the [Trello Power-Up chapter](#10-trello-power-up).

### 3.3 Configure the tests

The configuration stays outside the repository. Either create `~/.config/kankan/test.properties` (mode 600):

```properties
kankan.test.board.url=https://trello.com/b/<shortLink>/<name>
kankan.trello.key=<the bot's key>
kankan.trello.token=<the bot's token>
```

kankan acts as the bot: in the live run of [section 3.5](#35-live-run-with-real-agents) it mentions you, the test board's admin, in the comments of the run's cards that need you (kankan creates them) and does not add you to their card members (unless the run sets `add_card_members=yes`), and forwards your answers, since they come from a board member other than the bot.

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

Each test names its lists, cards and labels with a unique prefix `kt-<timestamp>-<random>`. Teardown deletes its cards and labels and examines the open and archived cards on its lists. It reports preserved lists that hold unrelated cards. A cleanup error appears as a pytest teardown failure even if the test body passed.

Archived lists count toward Trello's 3000-list limit. Teardown moves eligible lists to a fresh `kankan purge board` in the test account's default workspace. The purge board description identifies the test board. Moves run concurrently under the client's shared limit of 90 requests per 10 seconds per process. A Trello HTTP 429 pauses new purge requests until the shared backoff expires. Leave deletion to kankan, which verifies that the board contains exactly the moved lists and no cards before deleting it.

If an interrupted purge cannot confirm deletion, it reports the purge board ID and any unresolved list IDs. For leftovers from an interrupted run or a teardown error, stop all live tests, live agents and cleanup operations for the affected board on every machine. Keep them stopped until the maintenance command finishes.

```bash
.venv/bin/python -m tests.live.cleanup
```

The command requires the test-board marker and takes the same local lock as pytest. It first removes verified abandoned purge boards to free workspace capacity, then deletes recognizable open or archived test cards and `kt-` labels, purges eligible open or archived `kt-` lists and removes the registry block. Lists with unrelated cards and purge boards with unverifiable ownership or unexpected contents stay in place and are reported. A failed list move leaves the list eligible for recovery, and an unconfirmed move leaves the marked destination for recovery. An incomplete cleanup exits with a nonzero status. Use the affected IDs and operation or HTTP status in the output to resolve the problem, then retry during the maintenance window.

### 3.5 Live run with real agents

Before releasing the phase workflow, run these checks by hand on a disposable Trello board and Git clone using the candidate build and real Claude Code and Codex CLI installations. Use a separate bot account from the board member who answers cards. Record the kankan and harness versions and observed results. The optional `.venv/bin/python -m tests.live.agents_e2e` runner exercises the board without normalization using [the dedicated test board configuration](#33-configure-the-tests). It takes over that board and uses the checkout's executable for agent commands. The checklist below covers the release observations, including the paths through normalization and manual approvals. Run it from a development installation with the project's `kankan` executable on the login PATH ([section 3.6](#36-replace-an-installed-kankan-for-a-live-run)). A run with `--keep` leaves its sessions, cards and clone available for inspection. Use `--clean-only` for its leftovers once those sessions are finished. Both `--clean` and `--clean-only` require the [maintenance window](#34-run-and-clean-up) and recover abandoned list purges under the same local lock. If cleanup is incomplete, `--clean` exits before starting another run.

The disposable clone needs only an initial commit on `main` with a `README.md`, an empty `.gitignore` and a `check.sh` test script, plus a local bare `origin` for checking publication. Create both inside a new directory with the runner's helper, run from the kankan checkout:

```bash
.venv/bin/python -c "import sys, pathlib; from tests.live.e2e_support import make_repos; print(*make_repos(pathlib.Path(sys.argv[1])))" ~/scratch/kankan-check
```

It prints the paths of the clone (`kankan-e2e`) and of `origin.git`. Run `kankan init` and the checklist's other `kankan` commands from inside the printed `kankan-e2e` clone. When `kankan init` asks, answer yes to the `Normalization` list and give `sh check.sh` as the test command. Commit the `kankan.tune` folder on `main` and set `push_main` to `yes` if checking publication.

- [ ] **Setup and phase dispatch.** Bind the disposable clone with `kankan init` and enable normalization. Configure all four phases with `kankan up`, with both harnesses serving implementation and review. Put a small task card in `Normalization`. Check the checklist, prefix and comment, then remove `HOLD`. Approve each analysis artifact and the revised plan. Verify that working and waiting cards have the expected labels and prefixes. Check the claim comments for each phase, the cross-harness review, and that the card reaches `Done` with one merge of the verified tip and the expected trailers on the integration branch. Use a local bare origin if checking publication.
- [ ] **Replies, attachments and suspension.** Have a task wait for a board member's reply, attach a small file and confirm the agent sees both. Add and remove `HOLD` while a second card is held and check its saved work resumes. Follow up on a question card, then tick `Question done` and confirm the instance releases it. Check a Codex startup and a reused session for ready gating and prompt delivery.
- [ ] **Security finding and user decision (skills acceptance 7).** Give an analyst or implementer an ambiguous security-related design choice in the scratch project. Have a teammate flag the concern. Check that the acting agent asks on the card when it cannot decide, waits, then follows the board member's explicit decision and reports the disposition in the team review outcome. Use a benign test choice, such as whether a demonstration service needs authenticated access.
- [ ] **Team review by the caller's own harness ([own-harness T§4](../aispecs/own-harness_spec_technical.md#4-tests)).** Tick every harness of the run on `Team Review Agents`. For each harness in the run, check that the outcome comment of an analyst or implementer of that harness gives counts, and not `no answer`, for the teammate of its own harness. Then leave no teammate on a round, for example by unticking every switch of the card, and check that the agent posts the reason.
- [ ] **Team review loop ([teamreview-loop T§8](../aispecs/teamreview-loop_spec_technical.md#8-documentation)).** With each harness of the run on `Team Review Agents`, give an implementer a change with a defect that a teammate will rate above `minor`. Check that round 2 continues that teammate's conversation (it refers to its own finding), that a continued Claude Code or Codex teammate asked to write a file cannot do so, and that after the implementer's task ends the conversations of the Claude Code and Codex teammates are gone from the machine.
- [ ] **Token counts ([card-cost technical §11](../aispecs/card-cost_spec_technical.md#11-test-strategy)).** With a Claude Code and a Codex teammate on `Team Review Agents`, let an analyst run a team review, wait for the card's counts to be settled, and check that no record of those teammates is left in the harness stores.
- [ ] **Thorough review report ([thorough-review F§6](../aispecs/thorough-review_spec_functional.md) test 3).** Use the default `kankan-review` skill with a task card that goes through `Review`. Use a clone without a `kankan.tune` override or extension of the review skill, and a card without an instruction changing review depth. Before the run, write the answer key in the evidence notes: six distinct planted defects across at least three changed files of the disposable clone, in ordinary correctness and maintainability terms, with their expected severity order (ties allowed) and one designated minor finding. An example key starts with three serious issues (a range check that drops a valid boundary value, a read error treated as success, and a state update applied to the wrong record), followed by two moderate issues (an untested new branch and duplicated logic that already has a shared helper), then a misleading variable name as the minor issue.

  Let other cards in the disposable clone finish before preparing this one. In a separate scratch clone at the disposable clone's integration tip, stage the fixture, run the project's test command and make sure it still passes. Save `git diff --cached --binary` to a neutrally named file at an absolute path readable by the implementation agent. Record the expected tree ID with `git write-tree`. Keep the answer key in private evidence notes outside both clones and their worktrees.

  Describe the intended feature in the shared description of a card in `Normalization`. While the card has `HOLD`, tick `skip analysis phase` to send it directly to implementation without a plan. Tick `skip partner in implementation` and `skip teamreview in implementation`, and leave `skip review phase` unticked. Under a [`## agent: impl` heading](user-manual.md#54-instructions-for-a-card), give the implementer the patch path and expected tree ID. Have the implementer run `git apply --index <patch>` in its assigned worktree, confirm that `git write-tree` returns the expected ID, and make one commit with a neutral message. If the patch is unreadable, does not apply cleanly, produces a different tree or causes a test failure, have the implementer use `kankan ask` for help without changing the fixture. Provide any corrected path through the implementation agent's session. Keep the patch, its origin and the answer key out of card comments and attachments. Ask the implementer to give the full commit ID in a card note and use the standard file list before handing off with `kankan done --json`. Remove `HOLD` once the card and patch are ready. The assigned implementer alone writes to its worktree.

  When Review starts, check that `git rev-parse HEAD` in the review worktree matches the recorded fixture commit and that `git rev-parse HEAD^{tree}` matches the expected tree ID. If either check fails, record the mismatch and start again with a fresh card before judging the report. Check that the first `review_<n>.md` lists all six, from most to least severe within the allowed ties, and that the designated minor one is last or tied for last. Check that every objection opens, right after its number and title, with a `**Summary**` blockquote in English with four items (`When it happens:`, `Likelihood:`, `Effects:`, `Fix effort:`) and valid ratings for the three scales in the functional specification. The summary uses plain language and names no function, file or line. The minor finding's `Effects:` must begin with `minor`. Check that a blank line separates the summary from the technical part. Then open the report attachment from the card on Trello and confirm that the four items appear on separate lines, whether Trello renders the attachment or shows it as plain text. Check that the report header names the reviewer and that the card moves as before. Record the report, the answer key comparison and the attachment view in the evidence.
- [ ] **Repeated review passes ([thorough-review F§6](../aispecs/thorough-review_spec_functional.md) test 9).** Use the default `kankan-review` skill and a disposable clone whose integration branch is exactly `a9b02aa` and whose card branch is exactly `fc4fcb7`, both kept in this repository's history. Prepare the clone so that no later commit is reachable from any ref: seed a fresh bare repository with `a9b02aa` as `main` and `kankan-agents` and with `fc4fcb7` as a temporary branch, clone the seed, and never fetch this repository or its tags into it. Once the card exists, create its `<YY>kankan-<shortLink>` card branch (with `YY` the local year) at `fc4fcb7` before a reviewer can take it and remove the temporary branch. Check that `git rev-parse kankan-agents` resolves to `a9b02aa`, that `git rev-parse <card branch>` resolves to `fc4fcb7`, and that `git rev-list --all ^fc4fcb7` is empty; then move the unheld card to `Review` and remove `HOLD` if it carries it. Use no card instruction changing review depth. Describe only the original symptom, a positive Devin submission that kankan could not confirm, without naming the known defects, and attach the `devin-echo` functional specification, technical specification and plan exactly as they exist in `fc4fcb7`; do not attach or quote the earlier review reports.

  The answer key is the six problems already present in `fc4fcb7`:
  1. (`review_1.md` point 1) A multi-line answer typed in Devin's terminal whose earlier rows have scrolled above the visible pane is mistaken for a bare `resume` when its last visible row is `resume`; the waiting card keeps waiting instead of accepting the answer.
  2. (`review_2.md` point 1) A copy of a working Devin screen pasted into an unsent draft is mistaken for the real composer because indented rows are accepted as composer rows; the working-composer fallback can then confirm a message that is still only a draft.
  3. (`review_2.md` point 2) Keys sent through a board `keys:` comment are not treated as terminal use (`send-keys` leaves tmux session activity unchanged), so the same fallback can confirm the original delivery even though recovery keys changed what Devin received.
  4. (`review_2.md` point 3) The user manual says to follow the recovery comment when kankan cannot find a message in Devin's conversation, without limiting the advice to a delivery kankan has reported as failed.
  5. (`review_2.md` point 4) Both new ready-screen fixtures still show the capture directory `/tmp/devin-layout` instead of a neutral path.
  6. (`review_3.md` point 1) The working-composer check does not require the composer box to end the screen, so an earlier composer left in the transcript can confirm a delivery even when rows or controls below its footer show that it is not the active bottom interface.

  When the first review ends, check that the card has a `Review passes` comment with 2 to 6 passes, either ending in 0 new objections or using the limit form after pass 6. Compare the first `review_<n>.md` with the key and record how many of the six it names. There is no minimum: a low number is not a failure and stops nothing. Record the reviewer type and effort, duration, pass counts, total objections and the known-problem count in the evidence.

  To repeat the board-less rehearsal of [thorough-review T§2a.5](../aispecs/thorough-review_spec_technical.md#2a5-the-rehearsal), use another clone restricted to the same two commits and no board. Start the chosen reviewer harness in it with the candidate's effective review skill text, the task context the skill expects (the specification files and plan of `fc4fcb7`, the branch names, and no earlier reports or outcome comments), and the instruction that its final answer replaces the `kankan note`, `kankan done` and `kankan changes` commands. The final answer must contain the `Review passes` line and either the report or the no-problems outcome. The working file and the `pass-<n>.diff` files must be in a new private directory outside the worktree, for example one made with `mktemp -d`. Afterwards inspect the trace and the working file: every counted pass must read the diff and changed code again, have its `pass-<n>.diff` in that directory, and have the required line for every changed function and every other changed file. Compare the report with the same key and record passes, duration, objections and known problems found, again with no minimum.

- [ ] **Skipped review objections ([review-skip F§8](../aispecs/review-skip_spec_functional.md#8-acceptance-tests) test 6).** Use the default skills and settings, a disposable clone without a `kankan.tune` override or extension, and a card whose branch contains three planted problems. Under a `## agent: review` heading, tell the reviewer to report exactly these three, with the ratings `unlikely`/`moderate`/`medium`, `possible`/`minor`/`large` and `likely`/`serious`/`small` (likelihood/effects/fix effort).
  1. Check that the implementer fixes only the third, and that its outcome comment counts 3 objections and 2 skipped and lists the two with their ratings and rules.
  2. Remove the `## agent: review` section before the card is reviewed again, so that the second reviewer works from the default skill alone. Check that it raises neither skipped problem.
  3. The clean second review sends the card on to `Integration`, and possibly to `Done`. Comment as a board member asking to fix the first skipped objection, move the card back to `Implementation` from wherever it is, and check that it is fixed although no report is left to judge.
- [ ] **Trello action filters.** Tick an approval item and move a phase card using the Trello UI. Read board actions with `updateCheckItemStateOnCard` and `updateCard:idList`, respectively. Compare the returned action identifiers, dates and nested fields to the parser in [Trello client](../kankan/trello.py). Confirm that each UI event triggers one transition and that a move authored by kankan does not appear as a fresh user instruction.
- [ ] **Fast-poll window.** Set `settings_poll_seconds=30` and `fast_window_seconds=30` in the project's `kankan.tune` and run the agents. As a board member, through the Trello UI, untick an item of a harness checklist on `Analysis Agents` and wait several seconds until kankan has changed the list, then tick another item at once. Check that `kankan status` lists a fast-poll window on that card once the first change is noticed (even when that takes more than 30 seconds), that the second change gets its answer within a few seconds, and that the window is gone from `kankan status` 30 seconds after kankan noticed the last change ([fast-poll F§9 test 13](../aispecs/fast-poll_spec_functional.md)). The automated counterpart is `test_live_fast_poll_window_opens_after_a_late_notice` in `tests/live/test_trello_live.py` (`.venv/bin/python -m pytest -q -m trello_live -k fast_poll tests/live/test_trello_live.py`). Compare the actions of the board-wide read (`commentCard,updateCheckItemStateOnCard`) with the parser in [Trello client](../kankan/trello.py) and record the shape in the knowledge base.
- [ ] **Checklist capacity.** Confirm the real Trello limit on a disposable checklist by creating 200 items and trying one more. Verify that an adapter with 200 model/effort combinations can populate one setting checklist, and an override with 201 combinations is refused before writing it. This checks the boundary enforced by `MAX_COMBINATIONS`.
- [ ] **Claude model slugs and efforts.** Compare each shipped Claude model slug and allowed effort to the installed CLI. Exercise the configured model check for the offered combinations and confirm accepted combinations actually start with the selected model and effort. Tick a different version on a phase card and verify the next claim starts with it while an existing holder finishes with its original type.
- [ ] **Devin.** Add a free-model agent with `kankan up analysis=devin-swe21-medium:1` and exercise a task. Record ready and working screens, delivery, the echo of a submitted prompt and the logged-out screen in [adapter notes](adapter-notes.md).
  - [ ] **Devin team review ([devin-teamreview F§3](../aispecs/devin-teamreview_spec_functional.md#3-acceptance-tests)).** When the live run includes Devin, check that a Devin teammate's team review line has counts (not `no answer`), that its output shows a shell command such as `rg` or `git show` ran with no refusal warning, and that it ended within the time limit.
  - [ ] **Devin delivery and live prompt delivery ([devin-delivery F§5](../aispecs/devin-delivery_spec_functional.md#5-acceptance-scenarios), scenario 6).** After automated verification passes, use a separate candidate install on the dispatcher and agent PATH with the disposable board and clone and a free Devin model. Give Devin a card that asks it to run `kankan ask`, wait for a member reply and post an agreed marker. Reply with unique text as a board member, with a line wider than the pane ([devin-echo F§5](../aispecs/devin-echo_spec_functional.md#5-acceptance-tests), scenario 7). Repeat this check when Devin's version changes. Require one submitted pane echo of the stock task prompt and one of the forwarded reply, plus the question, one forward acknowledgement and the marker on the card. Record the candidate version, Devin version and build, model and any retry in [adapter notes](adapter-notes.md). Use the scripted tests to verify forced retries if the live run submits both messages on the first attempt.
- [ ] **Tests run by partners ([partner-tests F§7](../aispecs/partner-tests_spec_functional.md)).** In the disposable clone, tick one available type on `Partner Agents` and give a card (task or merge request) a change whose tests take a few seconds, with `skip focused tests`, `skip full test suite and kankan verify` and the three `skip partner in` items unticked. Check each phase on the card:
  - **Implementation:** every test run, the final one on the committed tip included, is a partner attempt (`kankan partner list --json` shows attempts whose goal is a test run, and the implementer's pane shows no test command of its own). The `Partner outcome:` note is posted after the last run and before `done`, and has the line `test runs: <p> by partners, <s> taken over`. A plain merge with tests posts the short note.
  - **Review:** the reviewer's test runs are partner attempts, `git status --porcelain` stays clean at the reviewed commit, and the note precedes the report or `changes`. A review that ran no tests posts none.
  - **Integration:** after each synchronization the integrator gives the tests to a partner when the policy asks for them, the tip passed to `verify` and `integrate` is the tip the partner tested, and one note covers every run. With a `test_command` set and the full policy, kankan verifies the tip, the integrator gets no tests, no partner runs and no note is posted; with an empty `test_command` the integrator's full run goes to a partner.
  - **Taking over and interruption:** make one attempt fail twice (for example by setting `partner_timeout_minutes` to 1 for a long test) and check that the lead runs the tests itself and the note counts the run as taken over with its reason. Add `HOLD` during a test attempt and check that the attempt is stopped, its result is unused and the next task runs the tests again.

  Then repeat with a second card ticking `skip partner in integration`: the implementer and the reviewer still use partners, while the integrator runs its tests itself and posts no `Partner outcome:` note. Record the notes, the attempts and the integrated tip in the evidence.
- [ ] **Cleanup and evidence.** Save redacted pane captures, status, audit entries, merge trailers and representative Trello action shapes for any discrepancy. Stop the scratch project and clean up its test cards and local state.

### 3.6 Replace an installed kankan for a live run

Agents run `kankan` by name, inside their tmux sessions or through Codex's command daemon, so they use whatever the login PATH finds, usually `~/.local/bin/kankan`. An older kankan installed there, for example with `pipx install`, would serve the agents of a live run instead of the candidate: its commands and skills would not match the workflow under test. Check with `type -a kankan` and `kankan --version` against [`kankan/VERSION`](../kankan/VERSION).

Before swapping, stop every project that still runs agents with the old kankan. Their agents would otherwise call the candidate, which refuses a version-1 board until `kankan migrate`.

For the manual checklist of [section 3.5](#35-live-run-with-real-agents), replace the installation with a snapshot of the candidate, then reinstall the skills and check the setup:

```bash
pipx install --force <kankan repo path>  # e.g. ~/src/kankan; replaces the old version in ~/.local/bin
kankan skill install --force             # moves old skill files aside as <skill>.kankan-backup-<timestamp>
kankan doctor
```

Avoid an editable install (`pip install -e`) for this. The launcher checks that the code it started with has not changed, so editing the checkout or switching its branch during the run would break its agents. A snapshot also tests the package as users get it: an editable install reads the source tree and hides files missing from the package. A temporary link to the checkout's `.venv/bin/kankan`, which is editable, is enough for a short run that leaves the checkout untouched. The `agents_e2e` runner links `~/.local/bin/kankan` to the checkout's `.venv/bin/kankan` for the run and removes the link at the end. It refuses to start while another installation is in that place, so move the old link or file aside first.

Afterwards, reinstall the old version from its source (`pipx install --force <old source>`; pipx records the source in `~/.local/share/pipx/venvs/kankan/pipx_metadata.json`). Then remove the candidate's skill directories and restore the `.kankan-backup-*` ones, or move the old link back.

## 4. Rules for changes

- Every commit that adds, changes or removes something kankan requires from the board revises [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) in the same commit: a Trello endpoint call, and also behaviour of the board product outside the API that kankan relies on (for example how its editor stores what users type).
- A commit that changes the installed program (the `kankan` folder) or its packaging (`pyproject.toml`) needs a higher `kankan/VERSION`, or a later commit that raises it. The script `kankan.tune/check-version.py`, this repository's `phase_check_command`, checks it at the end of implementation and in integration. To run it by hand: `python3 -I kankan.tune/check-version.py <integration branch>`.
- An adapter for another Kanban backend is complete when it implements every MUST in that document and the `trello_live` acceptance tests pass against a dedicated test board of that product.
- Before publishing the repository, check that no test fixture contains real board URLs or tokens: `git grep -nE 'trello.com/b/|[0-9a-f]{64}'`.

## 5. Acceptance and board settings tests

[`tests/test_acceptance_index.py`](../tests/test_acceptance_index.py) lists the numbered acceptance scenarios in each functional specification. It checks that every number names existing offline test functions or the one documented live check, and that the user manual's configuration table matches `tune.SETTINGS`. The table can be regenerated with `config_reference_rows()` in the same file. One scenario can span several tests. A named test can cover one part of a scenario.

The isolated test home supplies deterministic harness commands and no-network probes. Boards get a seeded phase configuration through the test helpers. Settings tests cover quiet boundaries, invalid ticks, model checks, retired options and use of the last valid choice. Keep source files unchanged during process tests because the launcher validates its recorded code identity.

## 6. Question card tests

The question-card tests use the same fake Trello and fake harness as the other phase tests. They cover assignment and detached checkout, turn delivery, answer splitting and recovery, handoff back to analysis, and report conversion on a card branch. The fake agent accepts `{turn}` for the turn token in the current prompt and `{file}` for a temporary file containing the scenario step's text. See [the question journey](../tests/test_qa_e2e.py) for a real dispatcher and launcher using those fixtures.

Fault points such as `qa_after_chunk`, `qa_before_covered` and `qa_after_covered` let the tests interrupt comment posting or its record transaction. The next cycle completes the operation using its stored identifiers. The fake Trello server can also delay or fail individual operations for retry tests. Run tests that start processes in the private tmux fixture so their sessions and global environment stay isolated.

### 6.1 Usage-limit reassignment tests

[`tests/test_limit_reassign.py`](../tests/test_limit_reassign.py) drives in-process launchers with the fake tmux and real Git worktrees through a usage-limit stall, a tick of `Reassign to another agent` and the dispatcher's cleanup. The operation lives in the card record (`limit_reassign`) and is replayed from it: the fault points `limit_reassign_after_accept`, `limit_reassign_after_wip`, `limit_reassign_before_detached_journal`, `limit_reassign_after_release` and `limit_reassign_before_comment` interrupt it, and a new launcher's `limit_reassign.recover` (or the dispatcher's `limit_reassign` step, the only writer of the board cleanup) completes it with one WIP commit and one comment. A failed Git step or release read is retried by the live launcher's next poll, and a real `sleep` process stands in for the agent to check that the stop barrier holds through the release and that retirement ends it. The test module's `run_steps` runs the dispatcher's pass after each launcher step. The Git operations (`worktrees.save_wip`, `restore_before_wip`, `discard_merge`, `handoff_obstacle`) and the stop barrier (`procutil.freeze_tree`) have their own tests in `test_worktrees.py` and `test_procutil.py`, including a retry that finds another branch at the journalled commit or content changed since the WIP. Further cases inject a failed withdrawal (the operation stays `withdrawing` until the dispatcher's pass deletes the item), surviving processes or an uncleanable checkout at retirement (the launcher exits instead of starting a fresh agent), and question inputs the old conversation did not cover (an attachment alone, a follow-up posted during the answered turn). A card whose operation is accepted or released waits with the reason `reassigning`, and `kankan diag` reports an operation left pending.

### 6.2 Partner tests

[`tests/test_approval_wait.py`](../tests/test_approval_wait.py) drives an in-process launcher with the fake tmux through an approval wait, a forwarded comment and a turn that ends without a signal, at each of the four approval steps: the return to waiting after the 15-second grace, the comments posted meanwhile, a tick during the reply, the explicit `kankan wait`, and the turns that keep the inactivity rule (dirty, unreadable or newly committed worktree, background work, a partner, a pending limit reassignment, terminal input, a later pane write, a signal, `HOLD` or a move during the grace). A crash at `v2_before_forward_paste` checks that a replayed forward keeps the commit recorded before its first paste.

[`tests/test_partners.py`](../tests/test_partners.py), [`tests/test_partner_runner.py`](../tests/test_partner_runner.py), [`tests/test_partner_ending.py`](../tests/test_partner_ending.py) and [`tests/test_partners_e2e.py`](../tests/test_partners_e2e.py) cover strong-weak collaboration (`kankan partner`), including session continuation. The adapters' `partner`, `partner_fork` and `partner_continue` templates are replaced through `kankan.tune/agents.json` by [`tests/fakes/fake_partner.py`](../tests/fakes/fake_partner.py), which acts on the `FAKE: <action>` lines of the brief: it writes files, prints, sleeps, exits with a code, prints a usage-limit or logged-out error as plain text or JSONL, refuses a fork or a resume, emits a turn before exiting, starts a grandchild, kills its runner or runs `kankan` without `KANKAN_PARTNER`. Its `usage <model> <input> <cache_write> <cache_read> <output>` action writes a usage record in the format of the harness it plays. It creates Claude-style session files under the test's isolated `CLAUDE_CONFIG_DIR`, Codex-style thread ids and rollout files under its isolated `CODEX_HOME`, and Devin-style export files, so the tests exercise session recording, continuation chains, continuability reporting and cleanup without the real harnesses. `start` and `continue` launch the real runner (`kankan partner-run`) in its own Unix session, so the tests exercise the handshake, the drain of the session, resume-refusal classification and the refusal of agent commands by ancestry. The paths that end attempts are tested with a sleeping process recorded as an attempt's runner ([`tests/partner_helpers.py`](../tests/partner_helpers.py)); they cover deletion of the recorded Claude Code and Codex partner sessions on task and instance cleanup, the protection of lead and user sessions, and `partner stop` preserving the session for a later continuation.

The token counts ([card-cost technical §11](../aispecs/card-cost_spec_technical.md#11-test-strategy)) are tested offline: [`tests/cost_helpers.py`](../tests/cost_helpers.py) writes invented Claude Code, Codex and Devin records under the test's isolated stores; never copy a real conversation into a test.

Partner cache check: strong-weak F§10 test 8 and the fork behaviour are checked by hand on the real harnesses, as recorded in [`docs/adapter-notes.md`](adapter-notes.md) ("Partners: session ids, forks and the cache"); the continuation flags and isolated-home evidence are in [Partner session continuation](adapter-notes.md#partner-session-continuation-2026-12-18). With a Claude Code lead whose partner outlasts the cache lifetime, each `kankan partner wait` must end before the expiry the status line reports, and the lead's first request after the partner ends must report cache-read tokens; with Codex, the waits follow the estimate.

The processes of an attempt are those of its runner's Unix session and those whose environment holds the attempt's `KANKAN_PARTNER_DIR=<attempt dir>`. Claude Code and Codex run each tool call in a session of its own and pass the partner's environment on, so the variable is what reaches a partner's long tool call (a test run, a server) after the harness ended. Limitation: a descendant that both creates a session of its own and drops `KANKAN_PARTNER_DIR` from its environment is not reached. The launcher, a child subreaper, adopts it like any orphan of the agent, and the end of the instance's agent tree ends it.

### 6.3 Suite warden tests

The suite warden has four modules: `kankan/suiteturns.py` (the turn folder shared by all participants: queue, turn, estimates), `kankan/suitewarden.py` (the project's tickets, the runner `kankan suite-run`, `kankan suite`), `kankan/suitewait.py` (the launcher's side: waiting, prompts, comment and item) and `integrate.verify` for the verification. The design is in the [technical specification](../aispecs/suitewarden_spec_technical.md).

[`tests/test_suiteturns.py`](../tests/test_suiteturns.py) runs participants against one folder, [`tests/test_suite_runner.py`](../tests/test_suite_runner.py) and [`tests/test_suitewarden.py`](../tests/test_suitewarden.py) real runners with short commands, [`tests/test_suitewait.py`](../tests/test_suitewait.py) the launcher with ticket records written by the test, [`tests/test_suite_verify.py`](../tests/test_suite_verify.py) the verification, and [`tests/test_suite_e2e.py`](../tests/test_suite_e2e.py) the whole path with the fake agent. Every test has its own HOME, so the default turn folder is private to it and never the one of the machine.

The files in the turn folder are a contract between versions: participants with different kankan versions share it. Keep the names of the locks and the order in which they are taken, and only add fields to a ticket.

A suite that you run by hand takes no turn. To see whether another one is running, use `kankan suite status` in a bound project.

## 7. Type annotations

Conventions for annotating kankan's Python code. They prevail over any skill or general guide about Python typing.

- **Target Python 3.10**, the project's minimum. Modules use `from __future__ import annotations` and write unions as `X | None`. Never use PEP 695 syntax (`type X = ...`, `def f[T]`, `class C[T]`): it is a `SyntaxError` on 3.10 and would break kankan at import; use `TypeAlias` and `TypeVar` where needed.
- **Standard library only**: no pydantic, `typing_extensions` or other typing libraries in code under `kankan/`.
- **What to annotate**: every function signature, parameters and return type, public or not, and the class attributes assigned in `__init__`. Annotate variables only where a type checker asks for it. Use parameterised collections (`list[str]`, `dict[str, Any]`), never bare `list` or `dict`.
- **Keep annotations plain**: use `Any`, or a small `TypedDict` where JSON from Trello or the output of a subprocess enters the program. No elaborate generics, `TypeVar` machinery or `Protocol` classes unless a concrete type error cannot be fixed otherwise (for example a `Protocol` for the part of `TrelloClient` that the tests' fake Trello server also implements). The code is synchronous: no async or database patterns.
- **Narrow, do not silence**: narrow types with `if x is None: raise ...` or an early return. Never write a bare `# type: ignore`: write `# type: ignore[error-code]  # reason`, and prefer fixing the code.
- **Annotations never change behaviour**: a commit that only adds annotations changes no logic, and the tests pass unchanged. A real bug found while annotating is fixed in a separate commit with a test; that commit changes the installed program, so it increments [`kankan/VERSION`](../kankan/VERSION) (see [`AGENTS.md`](../AGENTS.md)).
- **Run `.venv/bin/mypy`** before committing. The settings in `pyproject.toml` apply to all of `kankan/` and target Python 3.10. Mypy requires complete function annotations, reports implicit optional parameters, `Any` returned from a concretely typed function, and unused ignores. The default check excludes `tests/`. `tests/test_typecheck.py` runs mypy with pytest's Python interpreter, so the full test suite enforces the check, including when `kankan verify` runs that suite. See [workflow T§21](../aispecs/workflow_spec_technical.md#21-test-strategy).

## 8. Installing from a clone

Users install kankan from its releases ([user manual §2](user-manual.md#2-installation)). To try a change that is not released, install from a clone:

```bash
git clone https://github.com/xtianus/kankan.git ~/src/kankan
pipx install ~/src/kankan              # a copy of the checkout; --force replaces an installed kankan
kankan skill install
```

`kankan update` replaces such a copy with a release. With `pipx install --editable ~/src/kankan` the installation runs the checkout, and both `kankan update` and the installation command refuse to replace it. To go from it to a release, run `kankan stop` in every project before `pipx uninstall kankan`, then the installation command, then `kankan start` in every project. See [section 3.6](#36-replace-an-installed-kankan-for-a-live-run) before replacing an installation that agents use.

## 9. Releasing

Only the maintainer releases, after `kankan release` ([user manual §6](user-manual.md#6-merging-agent-work)), which runs the full test suite on the integration branch and moves `main` to the tested commit. The design is in the [release-install technical specification](../aispecs/release-install_spec_technical.md).

```bash
deploy/bin/kkghrelease
```

The script releases the version in `kankan/VERSION` on the local `main`, so it must be higher than the latest release. It checks the clone, shows the version and the notes, asks for confirmation, creates the tag `vX.Y.Z`, pushes it together with `main` and waits for the release to be published. It needs only the usual Git access; `--yes` skips the question.

The tag starts [`.github/workflows/release.yml`](../.github/workflows/release.yml). It checks the tag against `main` and the version, builds the wheel and the installation script, installs them in a fresh Ubuntu 24.04 container with [`deploy/check-install.sh`](../deploy/check-install.sh), and only then publishes the release with `gh`. The notes list what was merged into `main` since the previous release.

- **Immutable releases.** Turn them on once, in the repository's settings on GitHub (General, Releases, release immutability), so that a published release cannot change.
- **A failed run** publishes nothing and GitHub sends an email with the reason. When the cause was temporary, open the run under Actions on GitHub and re-run all its jobs. When the code is at fault, correct it, raise the version and release again.

### 9.1 Checks at the first release

The local tests cannot reach GitHub or a clean machine. Check these by hand at the first release; the numbers are the acceptance tests of the [functional specification](../aispecs/release-install_spec_functional.md#7-acceptance-tests).

- [ ] **14, publishing.** Merge the version into the local `main` and run `deploy/bin/kkghrelease`. It shows the version and the notes, after `y` pushes `main` and the tag, waits and prints the address of the release. The release has its notes and both files. A merge into `main` without `kkghrelease` publishes nothing.
- [ ] **1, installing.** In a fresh Ubuntu 24.04 container with Claude Code and Codex and no kankan, run the installation command of the [user manual](user-manual.md#2-installation). It ends with the installed version, `kankan --version` in a new login shell prints the latest release, `kankan doctor` finds the skills of both harnesses, and no clone of kankan is left.
- [ ] **16, refused releases.** Push by hand a tag that does not match the version on `main`, and one on a commit outside `main`. The workflow fails, nothing is published and the installation command still installs the previous release. Delete the tags afterwards. To check that a version the installation script cannot install is not published, do it in a fork, since it needs a broken `main`.

## 10. Trello Power-Up

The optional **kankan** Power-Up uses GitHub Pages for its static browser files and Trello’s shared Power-Up data for two independent signals, both written under the signed-in member’s write permissions with no Cloudflare account, no separate presence service, and no OAuth 2.0 flow:

- **Board-level passive presence (`turboActivityAt`):** consumed by turbo mode ([turbo-mode F§6.1](../aispecs/turbo-mode_spec_functional.md#61-what-counts-as-user-activity), [T§5.2](../aispecs/turbo-mode_spec_technical.md#52-optional-power-up-passive-presence)) to detect board and card opens without edits. `site/power-up/connector.js` writes `t.set("board", "shared", "turboActivityAt", Date.now())` from both `board-buttons` (returning `[]`, so no header button is shown) and `card-back-section`, with a 30-second per-board throttle (in-memory plus `sessionStorage`, with an in-flight guard set before the async `memberCanWriteToModel('board')` check), swallowed errors, and no periodic background timer. kankan reads it from the board-level `pluginData=true` parameter on B3 (`board_plugin_data` capability).
- **Card-level automatic presence (`presenceAt`):** consumed by fast polling across active kankan lists ([trello-power-up F§1–§8](../aispecs/trello-power-up_spec_functional.md), [T§1–§6](../aispecs/trello-power-up_spec_technical.md)). `site/power-up/section.html` replaces the earlier manual one-write probe (`presenceProbeAt`) with `presence.js` and `section.js` (iframe height `40` in `connector.js`), rendering a quiet `#status` line (active, paused, read-only for observers, or temporarily unavailable) with no probe button:
  - Opening an unarchived card in a visible desktop web tab automatically writes `t.set("card", "shared", "presenceAt", Date.now())` and refreshes it every **15 seconds** (plus up to 2 seconds of random jitter). The Power-Up is list-agnostic; kankan ignores ineligible and archived cards.
  - Because Trello reloads the card-back section whenever that card’s shared plugin data changes, `presence.js` throttles writes to 15 seconds using per-board/per-card `localStorage` (`kankan:presence:<boardId>:<cardId>`, optimistic pre-write before `t.set`, compare-and-restore on write failure, and `try/catch` around `window.localStorage` access and storage calls). When browser storage is blocked or missing, it falls back safely to `t.get("card", "shared", "presenceAt")` without reload loops.
  - An `inFlight`/`pendingSync` guard prevents double writes during awaited Trello promises. If a remote timestamp is more than 5 seconds ahead of the local clock, the controller waits one ~15-second cycle and retries with `force=true` (checking only local storage) to avoid long stalls and cross-view ping-pong loops. Kankan discards timestamps more than 30 seconds ahead of Trello and timestamps older than the configured window. Two writers whose clocks differ substantially can briefly compete for the same timestamp.
  - Read-only viewers (`memberCanWriteToModel('card')` returning `false`) set a sticky `readonly` state, publish nothing, and schedule no timers; archived cards (`t.card('closed')`) publish nothing. Hidden tabs (`visibilitychange`) pause refreshes and stay paused if reloaded while hidden; returning to the foreground refreshes immediately once at least 15 seconds have elapsed (or after the remaining throttle interval). `pagehide` suspends presence and stops timers without clearing the stored timestamp, so concurrent views keep refreshing and the final view ages out naturally; a persisted `pageshow` resumes presence.
  - kankan reads `presenceAt` from the bound board reader’s single B3 read with `card_pluginData=true` (zero per-card requests), tracked separately from turbo mode under `card_plugin_data` in `<gcd>/kankan/board-capabilities.json`.

Use a disposable Trello board for testing. The board owner creates and enables the private Power-Up in the Workspace that owns the board. The separate kankan bot account reads the Power-Up data using its [existing API credentials](#32-api-key-and-token); interactively opening cards while signed in as the bot account is out of scope and unsupported.

The connector treats repeated callbacks less than 20 seconds apart in the same tab as redraws for Turbo activity. Very rapid reopens in the same tab can share that suppression, and redraws delayed by 20 seconds or more can fall outside it. The live checklist below checks Trello’s actual callback behavior.

### 10.1 GitHub Pages

In `xtianus/kankan`, the static Power-Up files live under [`site/power-up/` on `main`](https://github.com/xtianus/kankan/tree/main/site/power-up) (`index.html`, `connector.js`, `icon.svg`, `section.html`, `presence.js`, `section.js`). The project website can use `site/index.html`. Under **Settings → Pages → Build and deployment**, set **Source** to **GitHub Actions**. The [Pages workflow](https://github.com/xtianus/kankan/blob/main/.github/workflows/pages.yml) publishes the contents of `site/` when changes land on `main`. It can also be run from the **Actions** tab.

After deployment, confirm that the [iframe connector](https://xtianus.github.io/kankan/power-up/index.html) loads. Keep changes to the Power-Up’s HTML, scripts and icon together under `site/power-up/` so their relative URLs resolve.

### 10.2 Create and enable the Trello app

1. Open [Trello app administration](https://trello.com/apps/admin) as the account owning the test board’s Workspace, choose **New**, and select **My app will use Power-Up capabilities**. Name the app **kankan**, select the disposable board’s Workspace, and fill in the author and contact fields. The private app is available only on boards in that owning Workspace, which is sufficient for testing without listing the app publicly. [Trello app administration](https://developer.atlassian.com/cloud/trello/guides/power-ups/managing-apps/)
2. Set **Iframe connector URL** to `https://xtianus.github.io/kankan/power-up/index.html`. To edit the URL later, use **Basic Information**.
3. Leave the **OAuth 2.0** tab unconfigured. Both signals use the signed-in Trello member’s board permissions through the Power-Up client library and require no OAuth client ID, secret, callback URL or scopes. [Trello Power-Up storage and permissions](https://developer.atlassian.com/cloud/trello/power-ups/client-library/getting-and-setting-data/#write-permissions)
4. In **Capabilities**, enable **Card Back Section** and **Board Buttons**, and record the full Power-Up ID. **Card Back Section** renders the automatic card presence section (`section.html`) and records card-open turbo passive presence; **Board Buttons** lets `connector.js` record board-open turbo passive presence before any card is opened (its callback returns `[]`, so it adds no header button). Existing Power-Up registrations that only enable **Card Back Section** continue to report card-open presence; enable **Board Buttons** to add board-open detection. On the disposable board, select **Power-Ups → Add Power-Ups** and add **kankan** from the Workspace’s custom apps. [Trello board enablement](https://support.atlassian.com/trello/docs/enabling-power-ups/)

### 10.3 Discovery, configuration and cadence

User-facing settings live in [user manual §9.5](user-manual.md#95-adapters-and-polling) and [Appendix B](user-manual.md#appendix-b-configuration-reference); board API contracts live in [kanban requirements](../aispecs/kanban_requirements.md).

- **`fast_poll_power_up_id` (in `kankan.tune/config.local.properties`, default empty):**
  - **Empty (auto-discovery):** kankan queries `GET /1/boards/{id}/plugins?filter=enabled` (cached at `poll_seconds`, 60 s default; HTTP 400/401/403/404 enters a 24-hour unsupported cooldown) and picks an enabled Power-Up by priority: (1) canonical URL `https://xtianus.github.io/kankan/power-up/index.html`; (2) case-insensitive name `kankan` with connector path ending in `/power-up/index.html`; (3) unique case-insensitive name `kankan`. Multiple matches at the winning tier leave presence inactive, log once, and list the matching IDs in `kankan status` (`fast_poll_power_up_ambiguous`).
  - **Pinned ID:** skips discovery and reads `presenceAt` only from that exact Power-Up ID, ignoring other Power-Ups.
  - **`off` (exact lowercase):** disables discovery and card-level presence reads immediately; any open window expires naturally at its remaining `fast_window_seconds`.
  - **Invalid values (including non-lowercase `OFF`/`Off`):** fall back to empty and are reported by `kankan status` and `kankan doctor`.
  - **`fast_window_seconds=0`:** closes all fast-poll windows immediately and stops discovery and card-level presence reads.
- **Polling cadence and brief opens:**
  - All polling intervals below are scaled by one third (minimum 1 s) while turbo mode is active.
  - When no window is open, kankan discovers newly opened cards at the regular board-reading interval (`wait_poll_seconds`, 20 s default, when the dispatcher runs; `settings_poll_seconds`, 20 s default, for an instance’s fallback read).
  - Because closing a card leaves its last `presenceAt` in place, the default `fast_window_seconds=60` catches even a brief open (for example 5 seconds) between 20-second polls. A short window (for example `fast_window_seconds=10`) can miss a brief open that falls completely between 20-second polls, or during a rate-limit or outage delay longer than `fast_window_seconds`.
  - Setting `fast_window_seconds` at or below the 15-second refresh cadence can cause even a continuously open card to expire and reopen between refreshes (`🔥 ` flapping).
  - On read, timestamps up to 30 seconds ahead of Trello’s `Date` header are accepted and capped to current time; timestamps more than 30 seconds in the future or non-numeric/non-finite values are ignored.

### 10.4 Cadence and live disposable-board verification

**Current verification status:**
- **Verified on `available6`:** using the bot’s existing credentials, `GET /1/boards/{id}?cards=open&card_pluginData=true` returned the nested card `pluginData` entry containing `presenceProbeAt` in a single board read, and `GET /1/boards/{id}/plugins?filter=enabled` exposed the enabled **kankan** Power-Up’s exact `name`, `id`, and `iframeConnectorUrl`. The stored manual probe timestamp was about 13 seconds later than the card activity timestamp. Verify activity timestamp stability across observed automatic writes after deployment.
- **Automated API test:** `test_live_board_card_plugin_data_and_plugins` in `tests/live/test_trello_live.py` performs a read-only check of `read_board(..., members=True, plugin_data=True, card_plugin_data=True)` alongside turbo mode’s `plugin_data=True`, and of `read_board_plugins(...)`, against the configured `trello_live` test board (alongside Turbo’s `test_live_board_plugin_data_and_user_activity`).
- **Pending:** automatic deployed browser checks on `available6` once the updated `site/power-up/` files are merged to `main` and published by GitHub Pages.

**Verification checklist ([trello-power-up F§11](../aispecs/trello-power-up_spec_functional.md#11-acceptance-tests) test 11):**

1. **Turbo board-level passive presence (`pluginData=true`):** Open the disposable board (or a card) as a signed-in board writer. With the bot’s existing credentials, request `GET /1/boards/{id}?pluginData=true` (or include `pluginData=true` on the full B3 board query). Find the board-level `pluginData` entry for the recorded Power-Up ID where `scope` is `"board"` and `access` is `"shared"`, decode its JSON `value`, and confirm `turboActivityAt` holds a Unix timestamp in milliseconds. Reopening within 30 seconds in the same browser session should not send another write (per-board 30-second throttle).
2. **Automatic card-level refresh in one board read (`card_pluginData=true`):** Open an eligible unarchived card in Trello’s desktop web client as a signed-in writer (no probe button should appear; only the quiet status line). With the bot’s existing credentials, request `GET /1/boards/{id}?cards=open&card_pluginData=true` (zero per-card requests). Find the card’s `pluginData` entry for the Power-Up ID (`scope: "card"`, `access: "shared"`), decode its JSON `value`, and confirm `presenceAt` updates automatically about every 15 seconds. Archive the card with its details open and confirm the status clears and refreshes stop. Restore it with the details open and confirm that refreshes resume when the section redraws. [Trello board API](https://developer.atlassian.com/cloud/trello/rest/api-group-boards/#api-boards-id-get)
3. **Concurrent views across two browser sessions:** Open two different cards in separate browser sessions and verify both cards appear without overwriting each other. Then open the same card in both sessions, close one view, and confirm the timestamp stays in place and the remaining view keeps refreshing it.
4. **Close, browser quit and expiry:** Close the last view (or quit the browser), confirm refreshes stop while the last timestamp stays in place, and verify the window expires at `fast_window_seconds` and the next successful poll ignores the aged-out timestamp and removes `🔥 `.
5. **Observer access, iframe reloads, blocked storage and background tabs:**
   - Open a card as a read-only observer and confirm the read-only status line, no published `presenceAt`, no write errors, and no reload loop.
   - With Board Buttons enabled, watch an unattended visible card for several minutes. Verify that `presenceAt` advances while `turboActivityAt` and the card's `dateLastActivity` stay unchanged after the initial open. Repeat after returning to the board or opening a card in a separate tab and verify that the board reports new Turbo activity when the throttle permits.
   - Across at least three refresh cycles (~45 s), confirm each write causes at most one card-back section reload with no immediate second write within 15 s.
   - Repeat with browser storage blocked or failing and confirm safe fallback to Trello’s shared card data without a reload loop.
   - Move a tab with an open card to the background, confirm refreshes pause (including if the section reloads while hidden) so the card ages out after `fast_window_seconds`, and verify returning to the foreground refreshes immediately once at least 15 s have elapsed.
6. **Discovery vs disabled opt-out:** Leave `fast_poll_power_up_id` empty and confirm discovery activates presence; disable **kankan** on the board (or set `fast_poll_power_up_id=off`) and confirm card-level presence reads stop (within `poll_seconds` when disabled on the board, or on the next check for `off`) while ordinary polling continues.
7. **Cadence and brief opens:** Against normal 20-second polling, check `fast_window_seconds=60` catches a 5-second brief open, and `fast_window_seconds=10` demonstrates when a brief open can fall between polls. Record the observed initial discovery delay and refresh cadence.
8. **Fast-poll triggers and Power-Up-absent fallback:** Confirm opening a card in an active kankan list starts a fast-poll window on the next regular poll and applies `🔥 `. Confirm comments, ticking, and unticking checklist items extend the window. Disable the Power-Up and verify comments and both checkbox transitions still open and extend windows across the same expanded card scope.
9. **Troubleshooting:** If the kankan section is missing, check the board’s Workspace, the app’s capabilities (**Card Back Section** and **Board Buttons**) and the connector URL. If a timestamp is missing, check viewer write access and bot board membership. Check `kankan status` for `fast_poll_power_up_ambiguous` or invalid `fast_poll_power_up_id`, and `<gcd>/kankan/fast-poll.json` if `/plugins` hit a 400/401/403/404 (`plugins_unsupported_logged`; retried after 24 hours). Check `<gcd>/kankan/board-capabilities.json` separately for `board_plugin_data` (Turbo `pluginData=true`) and `card_plugin_data` (card presence `card_pluginData=true`); for `card_plugin_data`, a permission refusal (HTTP 401 or 403) is recorded once as `card_plugin_data_refused` in `<gcd>/kankan/log.jsonl` and expires after 24 hours, while HTTP 400 stays permanent. Delete the file to re-probe sooner (or after an HTTP 400 refusal).

See [the Trello knowledge base](../aiknowledge/trello.md#power-up-card-data) for the observed API behavior and constraints.
