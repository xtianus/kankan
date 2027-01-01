# Stalled agents resume by themselves — functional specification

kankan itself types `resume` into an agent that a usage limit or a temporary error of its model service stopped.

It extends to Codex and Devin the recovery that Antigravity already has, and adds the recovery from temporary errors. It changes:

- [agy-quota-resume F§1–2](agy-quota-resume_spec_functional.md#1-scope): the recovery is no longer Antigravity's alone, and a suspended card no longer waits for the user (§3);
- [agents F§5.1](workflowagents_spec_functional.md#51-instances-names-and-worktrees), [F§5.4](workflowagents_spec_functional.md#54-stalled-instances), [F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal), [F§5.7](workflowagents_spec_functional.md#57-unrecognized-screens), [F§7.3](workflowagents_spec_functional.md#73-kankan-stop) and [F§7.6](workflowagents_spec_functional.md#76-stop-requests-and-usage-limits);
- [workflow F§2](workflow_spec_functional.md#2-scope-and-assumptions) and [F§12](workflow_spec_functional.md#12-hold), [operations F§8](workflowops_spec_functional.md#8-errors-and-recovery) and [F§9.1](workflowops_spec_functional.md#91-user-commands);
- [limit-reassign F§1–3](limit-reassign_spec_functional.md#1-offer-and-withdrawal), where it makes an exception for Antigravity or lets a suspension wait for the agent to resume;
- [resume-prompt F§1, F§2 and F§4](resume-prompt_spec_functional.md#2-resume-prompts): who types the resume prompt, and when it ends a stall;
- [agent-stops F§3 and F§5](agent-stops_spec_functional.md#3-the-reminder): a Codex agent stopped by a temporary error gets `resume` under §4 instead of the reminder, and is not shown as `stopped` meanwhile.

## 1. What kankan does for each harness

| Harness | After a usage limit | After a temporary error of the model service |
|---|---|---|
| Codex | kankan types `resume` (§2) | kankan types `resume` (§4) |
| Devin | kankan types `resume` (§2) | as today |
| Antigravity, both harnesses | as today, except for a suspended card (§3) | as today |
| Claude Code | kankan types nothing: Claude Code resumes by itself | as today |

"As today" after a temporary error means that an agent that stopped without a signal gets one reminder after 2 minutes and, when it stops again, `Error` on its card after a configurable time (10 minutes by default) ([agent-stops F§3–4](agent-stops_spec_functional.md#3-the-reminder)). Claude Code's stall is recorded and ends as today, when its agent is seen to work again.

kankan acts only on its own instances, and only while they hold a card. It needs no setting and no extra process.

## 2. After a usage limit

When a usage limit stops a Codex or Devin agent in the middle of a turn, kankan continues it after the limit has ended, following the rules Antigravity has in [agy-quota-resume F§2](agy-quota-resume_spec_functional.md#2-when-recovery-runs). All of them apply except what they say about the quota menu, which only Antigravity has, and about suspensions (§3). The main ones, with what differs:

- **When.** kankan types `resume` once the reset time that the agent's own limit message gives has passed. A time shown to the minute has passed when that minute has ended. Devin does not write its reset in the message: kankan asks Devin for its usage report, as today, and takes the reset of the allowance that the report shows as used up. It asks again when the limit is still there after a `resume`.
- **Unknown reset.** When no reset is known, for example for a workspace out of credits, the instance stays `stalled` for the user, with the usual offer to reassign the card. A reset that the agent reports later starts the recovery.
- **Never over the user.** kankan types nothing, the question to Devin included, while anyone is attached to the agent's tmux session or while the agent's input line holds a draft. It waits and then goes on by itself.
- **Once per reset.** kankan types `resume` at most once for each reset. The instance leaves `stalled`, and the card loses its `Resume` label and its reassignment offer, when the agent is seen to go on with its work, not when the word appears on its screen. If the limit is still there and the agent reports a new reset, kankan tries again after that one. The same clock time repeated within an hour is the old estimate, later it is the next day's reset. When it is uncertain whether the agent received the word, kankan leaves the instance to the user.
- **A question stays open.** If the agent was already waiting for the user, the question or the approval stays open ([resume-prompt F§3](resume-prompt_spec_functional.md#3-what-the-agent-does)).
- **Restart.** An agent that dies or is restarted during the stall is replaced at once. The new one waits for the reset and then gets its task again, not `resume`. With an unknown reset it waits for the user.
- **Graceful stop.** A graceful `kankan stop` ends a Codex or Devin instance stalled by a usage limit at once, also when its reset is unknown, and the card stays with it. It no longer waits for the limit. kankan's comment about a stop that has waited 30 minutes for a usage limit remains for Claude Code only.
- **Reassigned card.** After `Reassign to another agent` is accepted, kankan closes the old conversation at its known reset and types nothing into it. With an unknown reset the old conversation stays `stalled`, as today, until the user types `resume` in it or recovers the instance.

When Codex offers to switch to a cheaper model, kankan chooses to keep the current model and not to be asked again, as today, and the recovery goes on afterwards.

## 3. A suspended card during the stall

A card can be put on `HOLD`, moved, archived or given the `question` label while its agent is stalled. In this section "suspended" means any of these. Today the agent learns of it only after someone has continued its conversation by hand. With this feature, for Codex, Devin and Antigravity alike, kankan sends the suspension request by itself once the reset has passed, in place of `resume` and under the same conditions (§2). The agent then commits its work and gives the card back as in any suspension.

If the limit is still there, the instance stays `stalled` and the request is sent again after the new reset. Undoing the change while the instance is `stalled` restores the normal recovery. If kankan had already pasted the request, clear the unsent draft in the terminal so recovery can continue. With an unknown reset the user continues the agent by hand, as today.

## 4. After a temporary error of the model service

This applies to Codex working on a card, also while it carries out a suspension request. Codex retries by itself when its service is overloaded or the connection breaks. When it gives up, its turn ends with an error message and the agent sits idle with its work unfinished.

- **Recognition.** kankan recognizes the messages that say that the service is overloaded, at capacity or in high demand, that it answered with a server error, that the connection was lost before the answer was complete, or that the retries were used up. As for usage limits, the message counts only when it starts its own line, is the last thing the agent showed and the agent's turn is over. An agent that mentions such an error in its reply is not affected, unless the last lines of the reply begin with the complete message: then the agent gets a needless `resume`, which is harmless. A usage-limit message prevails over an error.
- **Retry.** kankan waits 10 minutes, then types `resume` under the conditions of §2 (nobody attached, no draft). If the agent stops again on such an error, kankan tries again 10 minutes later. If the agent goes on meanwhile, for example because the user typed `resume`, kankan types nothing. An uncertain delivery counts as an attempt.
- **End of the retries.** After 6 attempts in a row, kankan stops trying. The card, a question card included, gets `Error` and the comment "kankan: the agent keeps stopping on a temporary error of its model service, also after 6 attempts to resume it: `<the error>`. Type `resume` in its tmux session `<session>` to go on." The instance keeps the card, and no second `Error` for inactivity follows. When the agent works again, kankan removes the `Error`. The attempts are counted anew when the agent has worked for 10 minutes without such an error, when it has run a kankan command for its card (a comment, a question, a hand-over), and after a restart.
- **Meanwhile.** The instance stays `working`, and the time without a signal does not count towards the `Error` for inactivity. The agent gets no reminder to go on, which would only be an earlier attempt outside the count, and `kankan status` does not show it as `stopped`. Both also hold after the last attempt. The card gets no `Resume` label and no reassignment offer, and the error does not keep kankan from giving other cards to Codex, as a stall does. A suspension is sent at once, without waiting for the 10 minutes. An agent restarted in the meantime gets its task again at once. A graceful `kankan stop` ends the instance at once with its card, both while kankan waits for the next attempt and after the last one.
- **Nothing to resume.** kankan types nothing when the agent had already asked the user, reported an error, handed over a file for approval, answered a question card, asked for a full test run or finished its card before the error.

## 5. What the user sees

`kankan status` shows one line under an instance that kankan is going to resume.

- During a usage limit it shows the `quota:` lines that Antigravity has today, now also for Codex and Devin. For a suspended card (§3) with a known reset, the line is ``quota: the card was put on `HOLD` or moved, its agent is asked to suspend it after <time>``. When something else holds the request back, or the reset is unknown, the line gives that reason as for `resume`.
- During a temporary error it shows `overload: resumes by itself after <time>`, or the same `resumes by itself once …` texts when an attached user or a draft holds it back. After the last attempt it shows `overload: gave up after 6 attempts, resume it in its terminal`.

If the terminal refuses guarded input, for example when it is left in tmux copy mode, the status line gives the reason. A persistent refusal counts toward the six attempts after a temporary error.

The user manual describes the recovery once for all harnesses, in place of the section about Antigravity alone.

## 6. Documentation

kankan's documentation describes only kankan's own recovery. No document mentions an external tool that resumes agents: every such reference is deleted from the user manual, the developer manual, the adapter notes, the knowledge base, all the specifications, the comments in the code and the tests. Where a reference explained a behaviour that stays, such as the names of kankan's tmux sessions or the rule that `resume` is not an answer, the behaviour remains described without it.

## 7. Acceptance tests

1. A Codex agent working on a card hits a usage limit that says `try again at 7:04 PM`. The instance is `stalled`, the card has the `Resume` label and `kankan status` says after which time it resumes. Nothing is typed before 7:05 PM. Then `resume` is typed once, the agent goes on with the same conversation, and the stall, the label and the reassignment offer end.
2. The same with a Devin agent whose quota is used up, where the time comes from Devin's own usage report. With a user attached, the report is not asked for until the user detaches. Repeat in a terminal so low that the report pushes the quota notice off the screen. What Devin shows after a `resume` with its quota still used up has never been observed: the first such case verifies it.
3. As test 1 with a user attached to the session at 7:05 PM: nothing is typed until the user detaches, and `kankan status` says so. As test 1 with a draft in the agent's input line: the draft is left as it is, and the agent is resumed once it is sent or cleared.
4. As test 1, but the limit is still there after `resume` and the agent reports a new time: the instance stays `stalled`, the label shows the new time and `resume` is typed once more after it. With the same time reported again within the hour, or none, nothing more is typed. With Devin, kankan asks for the usage report again after the failed `resume`.
5. A Codex limit without a reset time: nothing is typed, the card has no `Resume` label and the reassignment offer is there.
6. A Codex agent asks a question and then hits a limit before its turn ends: after the reset `resume` is typed, and the card keeps `Answer needed`.
7. A graceful stop during a Codex or Devin stall ends the instance at once with its card. After `kankan start`, before the reset, the new agent is `stalled`. After the reset it gets its task again. A graceful stop also ends at once an instance whose reset is unknown, one that waits after a temporary error and one that used up its 6 attempts.
8. A card whose agent is stalled is put on `HOLD`, for Codex, Devin and Antigravity: after the reset the agent gets the suspension request, not `resume`, commits its work and the card is given back. With `HOLD` removed before the reset, the agent gets `resume`. Repeat with a moved card, and with a limit that is still there after the request: the request is sent again after the new reset.
9. A reassigned card with a known reset: nothing is typed into the old Codex or Devin conversation, and the instance is `idle` after the reset.
10. A Codex agent's turn ends with an overload error: 10 minutes later `resume` is typed and the agent goes on. The card never gets `Error`, also with an inactivity time shorter than 10 minutes, the agent gets no reminder after 2 minutes, and `kankan status` shows the `overload:` line while it waits. Repeat with a user attached and with a draft, which hold the `resume` back, with `HOLD`, which sends the suspension request at once, and with a restart, which sends the task at once.
11. The error comes back after every `resume`: after 6 attempts the card gets `Error` with the comment of §4, and nothing more is typed. `resume` typed by hand makes the agent go on and the `Error` goes away. If the agent works for more than 10 minutes between two errors, the attempts are counted anew.
12. A Codex agent that quotes an overload error in the middle of its final summary, and one that had asked the user before the error: nothing is typed.
13. A Claude Code agent stalled by a usage limit, and one stopped by an overload error: kankan types nothing into either.
14. Codex shows its offer of a cheaper model during a stall: kankan keeps the current model, and the agent is resumed after the reset.
15. A screen that kankan does not know appears during a Codex or Devin stall: the card gets no `Error` for it, and `kankan status` says that the screen is not recognized.
16. A search for the name of the script that the card asks to integrate finds nothing in the repository's files.

## 8. Out of scope

- Agents and sessions that kankan did not start.
- Partners, team reviews, model checks and the Inspector, which run without a terminal and have their own handling of limits.
- Temporary errors of Devin and Antigravity: no such screen has been observed. They can be added once one is captured.
- Finding an unknown reset from the account's usage reading. That reading cannot say which limit blocked the conversation ([agy-quota-resume F§2](agy-quota-resume_spec_functional.md#2-when-recovery-runs)).

## 9. Decisions

| Decision | Asked by |
|---|---|
| kankan itself recognizes when to type `resume` into an agent's terminal | the card |
| Nothing is typed into Claude Code, which resumes by itself | the card |
| Devin is included besides Codex: the card excludes only Claude Code | proposed, for approval |
| Codex and Devin follow Antigravity's rules, the immediate graceful stop included, so that there is one behaviour to learn | proposed, for approval |
| A suspended card is unblocked at the reset, for Antigravity too (§3) | proposed, for approval |
| `resume` is typed as soon as the displayed minute has ended, as for Antigravity | proposed, for approval |
| Temporary errors: 10 minutes between attempts, at most 6 attempts in a row | proposed, for approval |
| Every reference to the external script is deleted from documentation of any type (§6) | the user's comment on the card |
| The deletion includes the comments in the code and the tests, and is made together with the implementation, because until then the documents describe what kankan does today | proposed, for approval |
