# Resume prompts while waiting for the user — functional specification

## 1. Scope

When a usage limit or a temporary error of its model service stops an agent, kankan types `resume` into it later, for the harnesses of [auto-resume F§1](auto-resume_spec_functional.md#1-what-kankan-does-for-each-harness), and the [user manual](../docs/user-manual.md) tells users to type the same word by hand. When that word reaches an agent that is waiting for the user, kankan and the agent both take it as the user's answer today: kankan clears `Answer needed` (or `Error`), comments "kankan: resumed (answered from the terminal)." and treats the instance as working, and the agent goes on as if the user had replied, for example reading the word as "no corrections, so the recommendations are accepted". This feature makes a resume prompt what it is: a request to go on with interrupted work, never a reply.

It changes [workflow F§14.3](workflow_spec_functional.md#143-answers-through-comments) (answers typed in the terminal), [agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances) and [agents F§5.6](workflowagents_spec_functional.md#56-the-agents-terminal) (what the agent's terminal receives), [skills F§3.1](workflowskills_spec_functional.md#31-kankan-workflow) (the protocol of every agent), and the approval replies of [skills F§3.2](workflowskills_spec_functional.md#32-kankan-analysis) and [skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation) as [approval-wait F§1](approval-wait_spec_functional.md#1-replying-during-approval) defines them.

## 2. Resume prompts

A **resume prompt** is a prompt whose whole text is the word `resume`, in any letter case and with surrounding spaces ignored. It is what kankan types after a usage limit ends or after a temporary error ([auto-resume F§1](auto-resume_spec_functional.md#1-what-kankan-does-for-each-harness)), and what the user manual tells users to type by hand. It is the same whoever types it and whatever the agent shows when it arrives, including no limit at all.

The waits it concerns are those in which an instance is `waitinguser` ([agents F§5.2](workflowagents_spec_functional.md#52-states)): after a question (`kankan ask`), after an error report (`kankan fail`), while an analyst or an implementer waits for the acceptance of a file, after a return to an approval wait, and on a question card after an answer.

## 3. What the agent does

A resume prompt is never an answer from the user: not a reply, not an acceptance, not a refusal and not the user's silence. The agent never draws a decision from it.

- When its turn had been interrupted before it finished (by a usage limit or an error), the agent goes on with that turn where it stopped, as today. If that turn had already asked the user, reported an error or handed a file over for acceptance, the agent only finishes the turn and keeps waiting: the question or the acceptance stays open.
- When it was already waiting for the user, the agent keeps waiting: it ends its turn with one short line saying that it still waits for the user, and does nothing else (no command, no change to files, no comment on the card).
- When it holds no card, it does nothing.

## 4. What kankan does

While an instance is `waitinguser`, a turn started by a resume prompt is not an answer typed in the terminal. kankan keeps the `Answer needed` or `Error` label its question or failure set, posts no "kankan: resumed (answered from the terminal)." comment, and the instance stays `waitinguser` on its card with its waiting title prefix ([workflow F§4.6](workflow_spec_functional.md#46-card-title-prefix)). The pending acceptance stays as it is: its item stays unticked until the user ticks it. Comments the user posts while the agent handles the resume prompt are delivered once the agent is ready again, as at any wait.

kankan also treats as a resume prompt any turn that starts while nobody attached to the instance's tmux session has typed since the wait began: only a person typing in an attached session can answer from the terminal. Text typed by a user attached to the session, other than `resume`, still answers as [workflow F§14.3](workflow_spec_functional.md#143-answers-through-comments) says.

A resume prompt below a limit message ends the stall of a Claude Code agent and removes the `Resume` label ([agents F§5.4](workflowagents_spec_functional.md#54-stalled-instances)). For a Codex, Devin or Antigravity agent kankan types the resume prompt itself, and the stall ends once the turn is seen to continue, not on the echo alone, also when the user types the word ([auto-resume F§2](auto-resume_spec_functional.md#2-after-a-usage-limit)). The instance then returns to the state it had before the limit, `waitinguser` included.

## 5. Acceptance tests

1. An analyst asks a question: the card has `Answer needed` and the instance is `waitinguser`. `resume` arrives with no user attached (for example through `tmux send-keys`). The agent replies with one line and stops. The card keeps `Answer needed`, gets no "resumed" comment and keeps its waiting prefix; `kankan status` shows the instance `waitinguser`. A comment posted afterwards is forwarded and the agent answers it.
2. As test 1, but a user attached to the session types `Resume `: same outcome.
3. As test 1, but a user attached to the session types an answer: kankan clears `Answer needed`, comments "kankan: resumed (answered from the terminal)." and the agent goes on with the answer, as today.
4. A functional specification waits for acceptance and the agent gets `resume`: the specification is not accepted, the agent hands nothing over and runs no command, `Functional spec accepted` stays unticked and the instance stays `waitinguser`. Ticking the item later sends the agent on, and a comment asking for a change still reaches it.
5. An agent runs `kankan ask`, and a usage limit stops it before it ends its turn: the instance is `stalled` with the `Resume` label. `resume` is typed after the reset: once the agent is seen to go on, the `Resume` label goes, the agent finishes its turn without reading the word as an answer, and the card keeps `Answer needed` with the instance `waitinguser`.
6. A usage limit stops an agent in the middle of its work, before any question: `resume` makes it go on with that work, as today.
7. A question card whose agent answered and waits for the next comment gets `resume`: the agent starts no new answer, the card gets no comment and the next user comment starts the next turn.
8. An agent waits after `kankan fail`: `resume` leaves the `Error` label and the instance `waitinguser`.
9. A comment the user posts while the agent handles a resume prompt is forwarded once the agent is ready again.

## 6. Out of scope

- A user whose real answer is the word `resume`: it is taken as a resume prompt. Such an answer goes in a comment with more words.
- A prompt with other words that reaches a waiting agent while no attached user has typed: kankan keeps waiting (§4), but the agent judges such a prompt by its content.
