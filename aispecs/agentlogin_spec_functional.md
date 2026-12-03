# Agent login and harness prompts (not implemented) — functional specification

**Companion:** [`agentlogin_spec_technical.md`](agentlogin_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks. It builds on [§31](spec_functional.md#31-unexpected-agent-dialogs-and-logged-out-agents-not-implemented) (not implemented either), and changes it as stated in [§10](#10-changes-to-chapter-31).

## 1. Scope

Two situations stop an agent in a way the board does not show today.

**Expired login.** An agent's login can end while agents run. Chapter 31 detects it and puts `Error` and a comment on every card a seat of that type holds. This feature makes it quieter and lets the user log in from the board:
1. cards stay as they are: no label, no comment, no move on the work and Q&A cards;
2. the whole project pauses until every agent type is logged in again;
3. one card, **`Login`** at the top of the `kankan` list, says what is paused and why, and lets the user run the login from Trello: kankan posts a fresh sign-in link and, when the agent asks for one, takes the authorization code from a reply;
4. after the login, kankan resumes the tasks by itself.

**Harness prompts.** Even in full-access mode an agent CLI can ask for a confirmation and answer it by itself after a countdown. Reported by the user (Claude Code, 2026-12):

> Dangerous rm operation on '*': Claude Code can't follow the directory changes in this command, so it can't tell what that would remove
> ⚠ Claude Code will automatically block this request in 0:27, to avoid holding up an unattended session
>
> Do you want to proceed?
> ❯ 1. Yes
>   2. No

Nobody can answer from the board within 30 seconds, and chapter 31 reports an unrecognized screen only after `screen_blocked_minutes`, when the prompt is long gone. After the block the agent usually ends its turn without a kankan signal, and the card waits for the inactivity time to get "agent stopped without a signal". This feature turns such a stop into a question on the card, in the usual question workflow ([§13](spec_functional.md#13-interaction-with-the-agent)), and lets the user's "yes" reach the prompt the next time the agent asks.

## 2. Terms

- **Logged-out type:** an agent type whose login kankan found ended ([§31.8](spec_functional.md#318-logged-out-agent), "Detection", unchanged).
- **Login pause:** the time during which at least one agent type of the project is logged out.
- **Login attempt:** a login run by kankan on the user's request from the `Login` card, in a terminal session of its own on the machine, never in an agent's session.
- **Harness prompt:** a confirmation that the agent CLI itself shows while it works and answers by itself after a countdown, recognized by the adapter ([§7.1](#71-recognition)).

## 3. Login pause

**Start.** When an agent type is found logged out, the project enters the login pause; further types found logged out join it.

**What pauses.** During the pause, for every agent type, not only the logged-out ones:
- no seat claims a card: implementation, review and merge-request cards stay in `Backlog` and in the review lists;
- the Q&A pool opens no new conversation; new comments on Q&A cards without a conversation wait, as they do when every agent is busy.

**What goes on.** A task or Q&A conversation held by an agent of a logged-in type goes on until it ends by itself: interrupting it would save nothing and would leave a half-done step. Its follow-ups (answers forwarded after `ask`, new turns of a conversation it holds) are delivered as usual.

**What waits.** A seat of a logged-out type that holds a task or a conversation keeps it: the card stays in its list with its labels; kankan adds no label and no comment, and the inactivity rule ("agent stopped without a signal") does not run while the seat waits. Comments the user adds to that card meanwhile are kept and delivered after the login, as answers or turns.

**Startup.** An agent that starts logged out ([§31.8](spec_functional.md#318-logged-out-agent), "Startup") is not a failed start: its launcher waits with the agent running and the project is in the login pause.

**End.** The pause ends when every type that was logged out is logged in again ([§5](#5-recovery)). The `Login` card is then archived and the seats claim cards again.

## 4. The `Login` card

### 4.1 Place and life

kankan creates a card named **`Login`** at the **top of the `kankan` list** when the login pause starts, or when an advance warning is first seen ([§6](#6-advance-warning)), and archives it when neither applies any more. kankan never moves it while it exists. Like every card kankan creates in the `kankan` list, it gets members ([notifications §3](notifications_spec_functional.md#3-when-kankan-adds-members)), so Trello notifies them of each comment kankan posts there. One card serves every agent type of the project. A user who archives or deletes it during the pause gets a new one at the next event that comments ([§4.3](#43-comments)).

### 4.2 Description

kankan keeps the description current, rewriting it on every change of the pause:
1. the state: "Agents paused: claude is logged out on `<host>` since 2026-12-03 10:15 UTC. No card is started until every agent type is logged in." (one line per logged-out type), or, with only an advance warning, "Nothing is paused: claude's login on `<host>` expires in 1 day (seen 2026-12-03 10:15 UTC).";
2. the tasks that wait, as links to their cards (none when no seat of a logged-out type held one);
3. how to log in, per logged-out type:
   - **from the board:** reply `login claude` on this card (`login` alone when only one type is concerned); kankan answers with a sign-in link ([§4.4](#44-login-from-the-board));
   - **in a terminal of `<host>`:** `claude auth login` (Codex: `codex login --device-auth`), or `/login` in an agent's session (`tmux attach -t ai-<project>-claude-1`);
4. the closing line "This card is maintained by kankan: it is archived after the login; edits to it are overwritten."

### 4.3 Comments

kankan comments on the card only at these moments, so a pause produces few notifications:
- the pause starts, or another type joins it: "kankan: claude is logged out on `<host>`; agents paused. Reply `login claude` to sign in from here.";
- a login attempt shows its sign-in link ([§4.4](#44-login-from-the-board)), and the attempt's outcome;
- the pause ends: "kankan: every agent type is logged in again; agents resumed." Then the card is archived;
- the advance warning, once per type and day ([§6](#6-advance-warning)).

### 4.4 Login from the board

**Who.** Only comments by board admins other than kankan's own account are commands: whoever opens the sign-in link logs the agents into the account they choose. A command by another member gets "kankan: only board admins can sign in the agents." and is not run. Each command comment is used once. The gate decides who starts an attempt, not who completes it: anyone who can read the card while an attempt runs can open the link and, for Codex, enter the code, signing the agents into their own account. On a board readable by people the user does not trust (a public board, or one with untrusted observers), sign in from a terminal instead.

**`login <type>`.** kankan starts a login attempt for that type: the type's login command ([technical §4](agentlogin_spec_technical.md#4-login-attempts)) runs on the machine in a session of its own, and kankan comments what it shows, with a link that is fresh because the attempt has just started:
- **Claude Code** (`claude auth login`): "kankan: open this link and sign in with the account for claude: `<link>`. If the page shows a code, reply here with `code: <the code>`. This attempt ends at 10:45 UTC."
- **Codex** (`codex login --device-auth`): "kankan: open `<link>`, sign in with the account for codex and enter the code `ABCD-EFGHI`. Nothing to reply here. The code expires at 10:45 UTC."

`login` with no type is accepted when exactly one type is logged out or warned about; otherwise kankan replies with the types to choose from. A type that is not configured, or logged in with no advance warning, gets a reply saying so. A new `login <type>` while an attempt of that type runs ends the old attempt and starts a new one.

**`code: <code>`.** Accepted while a Claude Code attempt waits for a code: kankan types the code into the attempt and presses Enter. With no attempt waiting, the reply says so. The code is single-use and works only for the attempt that showed the link; kankan does not delete the user's comment (it cannot delete other people's comments), so the code stays visible to the board's members, which is harmless once used or expired.

**Outcome.** One comment per attempt:
- success: "kankan: claude is logged in." Recovery follows ([§5](#5-recovery));
- failure (the command exits with an error, a wrong code): "kankan: claude's login failed: `<last line of the attempt>`. Reply `login claude` to try again.";
- expiry: an attempt with no outcome after `login_attempt_minutes` (project configuration, default 15, the lifetime of Codex's one-time code) is ended: "kankan: the sign-in link has expired. Reply `login claude` for a new one."

**What kankan never does.** It never types a password or chooses an account; it never opens a browser; it never types `/login` in an agent's session.

## 5. Recovery

A type is logged in again when one of these happens:
1. a login attempt of kankan's succeeds;
2. the type's login check passes, for agent types whose login check can confirm a logout (Claude Code; [technical §31.11](spec_technical.md#3111-logged-out-agent), "Confirmation"): the user logged in from a terminal or from an agent's session;
3. for the other types (Codex), its stored login changed since the pause started (the user logged in from a terminal) and an agent of that type then starts without the sign-in screen ([technical §5](agentlogin_spec_technical.md#5-recovery)).

kankan checks 2 and 3 every `login_poll_minutes` ([§31.8](spec_functional.md#318-logged-out-agent)), once for the project.

**The waiting seats.** Each seat of the type that was logged out restarts its agent, as for a change of model ([§21.3](spec_functional.md#213-model-and-effort)), so the new login is used whatever the agent CLI keeps in memory, and then sends the task prompt again in the new conversation (`Run the current kankan task`); the agent reads the task's state with `kankan task` as usual, so committed and uncommitted work on the branch is kept. A Q&A agent gets the conversation's thread again in the same way. The comments the user added meanwhile are delivered. Whether a running agent can go on without a restart is an observation gate ([technical §5](agentlogin_spec_technical.md#5-recovery)): when it can, the prompt is sent in the same conversation instead.

**No loop.** If a type is found logged out again within 5 minutes of its recovery, kankan does not restart its seats again by itself: the `Login` card's comment says "kankan: claude refused its login again right after signing in; reply `login claude` to sign in again, or `resume` to retry with the current login." A `resume` by a board admin restarts the waiting seats once more.

## 6. Advance warning

Claude Code's advance warning `⚠ Your login expires in 1 day · run /login to renew` ([§31.8](spec_functional.md#318-logged-out-agent), "Advance warning") pauses nothing and never changes the classification. Instead of a comment on the working card, kankan creates the `Login` card if needed and comments once per type and day: "kankan: claude's login on `<host>` expires in 1 day. Reply `login claude` to renew it now; nothing is paused until it expires." A login attempt started now replaces the login before it ends; no seat restarts, since none is logged out. The card is archived an hour after the warning was last seen on any screen, unless a pause keeps it.

## 7. Harness prompts

### 7.1 Recognition

A harness prompt is a new screen state of the adapter, recognized by its texts all together (Claude Code: `will automatically block this request` and `do you want to proceed`; known only from the user's report, to be confirmed on a captured screen). It comes after known dialogs and before usage limits in the precedence of [technical §8.6](spec_technical.md#86-pane-observation-and-writes). It is not an unrecognized screen: chapter 31's screen watch does not count it.

kankan never answers a harness prompt by itself. It writes to it only to deliver an answer the user gave for that same operation ([§7.3](#73-the-users-answer)).

Excluded: Claude Code's bypass-mode confirmation at start (`WARNING: Claude Code running in Bypass Permissions mode … No, exit / Yes, I accept`) has no countdown and appears only at startup; it stays an unrecognized screen of the startup ([§31.3.1](spec_functional.md#3131-startup)).

### 7.2 The agent stops

kankan records each harness prompt with its text (the operation and the choices) in the audit log. What happens next:
- **the agent goes on** after the CLI's answer (it chose another way) and later signals as usual (`done`, `ask`, …): nothing on the board;
- **the agent ends its turn without a kankan signal** after the prompt, usually after a short message about the blocked operation: once its screen has been ready for `harness_ready_seconds` (project configuration, default 30), without waiting for the inactivity time, kankan does what `kankan ask` does ([§13.2](spec_functional.md#132-signals)): the card gets `Question` and the comment

> kankan: claude-1's agent stopped after Claude Code blocked an operation that it asks to confirm, answering by itself after a countdown:
> ```
> Dangerous rm operation on '*': Claude Code can't follow the directory changes in this command, so it can't tell what that would remove
> Do you want to proceed? 1. Yes 2. No
> ```
> Reply `yes` to allow this operation: kankan tells the agent to run it again and confirms the prompt for it. Any other reply is passed to the agent as your instructions.

The mention follows [§14.2](spec_functional.md#142-notifications). On a Q&A card the comment is the same, without the label: the user's reply is the next turn.

### 7.3 The user's answer

The reply is forwarded as for any question ([§14.3](spec_functional.md#143-answers-through-comments)), and `Question` is removed. When its first word is `yes` (any case), kankan also:
- tells the agent, before the user's text: "The user allowed the blocked operation (`Dangerous rm operation on '*'`). Run it again; kankan confirms the CLI's prompt for it.";
- answers **Yes** to the next harness prompt of that seat with the same operation text, within 30 minutes and in the same task, once. A prompt with another operation text is not answered and follows [§7.2](#72-the-agent-stops) again.

### 7.4 Out of scope for harness prompts

- Answering harness prompts by rules configured in advance (an allow-list).
- Prompts with a countdown longer than the time a user needs to answer from the board: they are handled the same way.

## 8. Status and doctor

- `kankan status` shows `paused: login needed (claude)` for the project, `logged out since <time>` on the seats of a logged-out type, `waiting for login` on the other seats that would claim, and `login attempt running (claude, ends <time>)`.
- `kankan doctor` reports a logged-out type, as today, and an open `Login` card with no pause or warning behind it (archived with fixes).
- `kankan stop` ends a running login attempt too.

## 9. Changes to the initial specification

Once implemented, this feature changes chapters 1–20 as follows.

- **§13.2 Signals:** a harness prompt followed by the end of the agent's turn is treated as `ask` ([§7.2](#72-the-agent-stops)).
- **§14.3 Answers through comments:** a `yes` answering a harness-prompt question also confirms the next identical prompt ([§7.3](#73-the-users-answer)).
- **§15.2 Situations and behaviour:** new row "Agent logged out": the project pauses, cards stay as they are, the `Login` card explains how to sign in, kankan resumes after the login ([§3](#3-login-pause)). New row "Harness prompt blocks an operation and the agent stops": `Question` with the operation ([§7](#7-harness-prompts)).
- **§15.5 `kankan doctor`:** reports a `Login` card left without a reason.
- **§16.1 User commands:** `kankan stop` also ends a login attempt; `status` as in [§8](#8-status-and-doctor).
- **§18.3 Acceptance tests:** test 35 (known dialogs) is unchanged: harness prompts are not known dialogs.
- **Board settings §21.2:** the name `Login` is reserved, like `Instructions`, and never an unknown setting; two open `Login` cards get `Error` on both, and kankan uses the upper one.
- **Card instructions §23.6, "Keeping it current":** `doctor` moves the `Instructions` card back to the top of the `kankan` list when a card other than `Login` is above it; an open `Login` card stays above it, and `--no-fix` does not report it. **§23.9 test 8** adds: "a `Login` card above it stays there after `doctor`".
- **Alerts §30:** a `Login` card replaces alerts A8 and A9 (see [§10](#10-changes-to-chapter-31)); with the alerts feature, the `Alerts` card and the `Login` card both stay where kankan created them, the newer above.
- **Notifications §3 item 4:** the `Login` card is among the cards kankan creates in the `kankan` list.

## 10. Changes to chapter 31

Chapter 31 stays the base for detection, confirmation and the rest of its rules. This feature changes it as follows:

- **§31.1 item 6** becomes "pauses the project when an agent's login has ended, says so on one `Login` card, lets the user sign in from it, and resumes by itself after the login (login feature)".
- **§31.8 "Per agent type"** is replaced by [§3](#3-login-pause): all types pause, not only the logged-out one.
- **§31.8 "What the user sees"** is replaced by [§4](#4-the-login-card): no `Error` and no comment on work or Q&A cards; `status` and `doctor` as in [§8](#8-status-and-doctor); no alert A8.
- **§31.8 "Recovery"** is replaced by [§5](#5-recovery): no comment on the cards; the agents are restarted before the prompt is sent again.
- **§31.8 "No loop"** is replaced by [§5](#5-recovery), "No loop": the `Login` card, not an `Error` to remove, is where the user answers.
- **§31.8 "Startup"** stays; the start deadline applies again after the recovery.
- **§31.8 "Advance warning"**: the last two bullets (alert A9, comment on the working card) are replaced by [§6](#6-advance-warning).
- **§31.8, "kankan never types `/login` itself"** becomes "kankan never types `/login` in an agent's session; it runs the type's login command in a session of its own when a board admin asks ([§4.4](#44-login-from-the-board))".
- **§31.9:** the bullets on `Error` for a logged-out type are removed; the new §15.2 row is [§9](#9-changes-to-the-initial-specification)'s.
- **§31.10:** "a conversation an agent held gets `Error` and is resumed after the login" becomes "a conversation an agent held waits, unchanged, and is resumed after the login; the pool opens no conversation during the login pause, whatever the type".
- **§31.11:** alerts A8 and A9 are removed.
- **§31.12 tests 12–18** are replaced by tests 1–13 of [§11](#11-acceptance-tests): tests 14, 16 and 17 of chapter 31 are kept there as tests 11, 12 and 13; test 18 (the advance warning) becomes test 10.

## 11. Acceptance tests

1. A fake agent shows a login error after its prompt and its login check fails: no label and no comment on its card; a `Login` card appears at the top of the `kankan` list with the pause, the waiting card and the login steps; no seat, of any type, claims a card; a seat of another type holding a task finishes it.
2. During the pause a Q&A comment on a new card opens no conversation; after the login the pool opens it.
3. `login claude` by a board admin starts the attempt; kankan comments the link; `code: X` types `X` and Enter into the attempt; the attempt's success comments, the agents of the type restart, the prompt is sent once to each waiting seat, the pause ends and the `Login` card is archived.
4. `login codex` comments the link and the one-time code; the attempt's success ends the pause with no reply on the card.
5. `login claude` by a normal board member: refused with a reply, no attempt.
6. An attempt with no outcome after `login_attempt_minutes`: ended, the expiry comment is posted; a second `login claude` posts a new link.
7. The user logs Claude Code in from a terminal: the next login check passes and recovery runs without any comment from the user.
8. Codex logged in again from a terminal: the stored login changes, a probe start of a Codex agent shows no sign-in screen, recovery runs.
9. The same type logged out again within 5 minutes of a recovery: no second automatic restart; the comment asks for `login` or `resume`; `resume` restarts the waiting seats once.
10. The advance warning creates the `Login` card with one comment per type and day, pauses nothing, and the card is archived an hour after the warning disappears.
11. Login words on the screen while the login check passes: not logged out (chapter 31's test 14).
12. An agent that starts on a login screen: its launcher stays, the project is paused; after the login the start completes and the seat claims cards (chapter 31's test 16).
13. Two seats of a logged-out type, and a seat of another type: one login check per `login_poll_minutes` for the project, run by one launcher (chapter 31's test 17).
14. A harness prompt after which the agent goes on working and signals `done`: audit entry only, nothing on the card.
15. A harness prompt after which the agent prints a short message and ends its turn: `Question` and the comment with the operation after `harness_ready_seconds`, before the inactivity time; `yes` removes `Question`, forwards the reply with the "run it again" preface, and the next identical prompt of that seat is answered Yes once; a different prompt is not answered.
16. The bypass-mode confirmation at start is not a harness prompt.

## 12. Out of scope

- Logins that need a password or an account choice typed by kankan; logging into an API key.
- Sharing a login pause between projects on the same machine: each project detects, pauses and recovers on its own board; a login done from one project's `Login` card ends the other projects' pauses through their login check or stored-login change ([§5](#5-recovery)).
- Deleting the user's `code:` comments.
- Harness prompts of Codex: none observed in full-access mode; its adapter gets patterns when one is seen.
