# Devin teammates that answer — functional specification (not implemented)

This fix lets Devin teammates answer team reviews. It amends [skills F§4](workflowskills_spec_functional.md#4-team-review) (review requests) and [devin-harness F§1](devin-harness_spec_functional.md) (Devin agents run with full access), and it keeps [devin-harness F§13](devin-harness_spec_functional.md#13-out-of-scope) (no `--sandbox`, no `autonomous` mode) unchanged.

## 1. The problem

A Devin teammate always ends as `<type>: no answer` in the `Team review outcome:` comment, for example:

    Team review outcome:
    codex-gpt62sol-medium: 3 objections, 0 not valid
    devin-swe21-xhigh: no answer
    claude: own harness

Devin's team review mode lets it read files but refuses shell commands that are not read-only Git and web fetches. A reviewer that tries one of them stops answering. It is then stopped at the team review time limit with no findings. A Devin review that explores the whole repository can also run past the time limit even when no command is refused.

## 2. Behaviour

1. **Devin teammates can run commands.** A Devin teammate reviews with the same access as a Devin agent or partner: no command it runs to inspect the work is refused. Its answer reaches the calling agent like any other teammate's.
2. **Every teammate is told the rules of the round.** Before the calling agent's review request, kankan tells each teammate, whatever its harness, that:
   - it works in a disposable copy of the repository;
   - it must only read: no file edits, commits, pushes, branch changes or `kankan` commands;
   - it has a time budget, about two thirds of the team review time limit (10 minutes with the default 15), after which it should give its findings;
   - it is stopped at the time limit itself (15 minutes by default), and an answer not given by then is lost;
   - it should read the files the request names rather than explore the whole repository.
3. **Read-only for Devin is an instruction.** For Claude Code and Codex teammates the harness itself still prevents edits. For a Devin teammate, staying read-only relies on the instruction above. What a teammate changes in the disposable copy is still discarded and never reaches the card's branch ([skills F§4](workflowskills_spec_functional.md#4-team-review)).
4. **Outcomes are unchanged.** The outcome comment keeps its format ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)). A Devin teammate that still fails or exceeds the time limit is `no answer`, as before.
5. **Own configurations win.** A user who has overridden Devin's team review command in their own adapter configuration keeps their command. Only the shipped default changes.

## 3. Acceptance tests

1. With `devin-swe21-xhigh` ticked on `Team Review Agents` and a Claude or Codex caller, the team review of a specification ends with a `devin-swe21-xhigh: <n> objections, <m> not valid` line, not `no answer` (live check).
2. A Devin teammate asked to review a change with `rg` and `git show` runs both commands without a refusal warning in its output (live check).
3. Each teammate's request starts with the rules of §2.2, with a budget of 10 minutes and a limit of 15 minutes under the default settings. With a 30-minute limit it shows 20 and 30.
4. The calling agent's own request text follows the rules unchanged.
5. The rules are not left behind in the card's worktree or the reviewed copy, and they disappear with the disposable copy.
6. An adapter configuration that overrides Devin's team review command keeps it.

## 4. Out of scope

- Enforcing read-only access for Devin (its sandboxed mode needs bubblewrap, which does not work on every host): [devin-harness F§13](devin-harness_spec_functional.md#13-out-of-scope).
- Showing a partial answer of a teammate stopped at the time limit.
- Changing the time limit's default or making it per harness.
- Devin as a partner: partners already run with full access.
