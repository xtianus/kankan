# Devin teammates that answer — functional specification

This fix lets Devin teammates answer team reviews. It amends [skills F§4](workflowskills_spec_functional.md#4-team-review) (review requests) and [skills F§10](workflowskills_spec_functional.md#10-out-of-scope) (teammates changing files is no longer prevented for Devin, only forbidden) and [devin-harness F§1](devin-harness_spec_functional.md) (Devin agents run with full access), and it keeps [devin-harness F§13](devin-harness_spec_functional.md#13-out-of-scope) (no `--sandbox`, no `autonomous` mode) unchanged.

## 1. The problem

A Devin teammate always ends as `<type>: no answer` in the `Team review outcome:` comment, for example:

    Team review outcome:
    codex-gpt62sol-medium: 3 objections, 0 not valid
    devin-swe21-xhigh: no answer
    claude: own harness

Devin's team review command refuses most of the shell commands a reviewer runs. With `devin-swe21-xhigh`, a refused command makes the reviewer stop answering until the time limit ([technical §1](devin-teamreview_spec_technical.md#1-evidence)). A Devin review that explores the whole repository can also run long enough to reach the time limit.

## 2. Behaviour

1. **Devin teammates can run commands.** With the shipped configuration, a Devin teammate reviews with the same access as a Devin agent or partner: kankan asks for no approval of the commands it runs. Rules set by the user's Devin organization still apply, and a command they refuse can still end in `no answer`. Its answer reaches the calling agent like any other teammate's.
2. **Every teammate is told the rules of the round.** kankan puts the rules of the round before the calling agent's review request, for each teammate, whatever its harness. The rules say that:
   - it works in a disposable copy of the repository;
   - it must not change the repository: no file edits, commits, pushes, branch or configuration changes and no `kankan` commands. Running the tests the request asks for is allowed;
   - it should give its findings by a time budget of about two thirds of the team review time limit (10 minutes with the default 15, and never less than 1 minute);
   - it is stopped at the time limit itself, and an answer not given by then is lost;
   - it should read the files the request names rather than explore the whole repository.
3. **Read-only for Devin is an instruction.** The shipped Claude Code and Codex commands keep their harness's own read-only protections. A Devin teammate is held to the rules only by the instruction. It can do anything the user's account can: read and write files anywhere, use the network, credentials and configured tools. Its disposable copy shares branches, settings and remotes with the user's repository. Edits and untracked files left in the disposable copy are discarded with it. A commit to a shared branch, a branch change or a push would not be undone. Neither would any change outside the repository. Users who do not accept this untick Devin on `Team Review Agents`.
4. **No unattended Devin command without the rules.** When the calling agent asks for the teammates without a review request file, a Devin teammate with full access is skipped with a note that it needs a request file. The other teammates with their shipped commands are listed as before. Any teammate whose team review command uses full access is skipped in the same way. The `kankan-teamreview` skill always gives the request file.
5. **Outcomes are unchanged.** The outcome comment keeps its format ([skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes)). A Devin teammate that still fails or exceeds the time limit is `no answer`, as before.
6. **Own configurations win.** A user who has overridden Devin's team review command in their own adapter configuration keeps their command. Only the shipped default changes. The rules of the round apply to the overridden command too. The skip of §2.4 applies when the command contains the harness's full-access arguments, either as shipped (`--permission-mode dangerous` for Devin) or as configured in the user's adapter layer. Access granted through any other spelling remains the user's responsibility.

## 3. Acceptance tests

1. With `devin-swe21-xhigh` ticked on `Team Review Agents` and a Claude or Codex caller, the team review of a specification ends with a `devin-swe21-xhigh: <n> objections, <m> not valid` line, not `no answer`. The teammate's output shows that it ran `rg` or `git show`, with no refusal warning, and it ends before the time limit (live check).
2. Each teammate's request starts with the rules of §2.2, with a budget of 10 minutes and a limit of 15 minutes under the default settings. With a 30-minute limit it shows 20 and 30, and with a 1-minute limit 1 and 1.
3. The calling agent's own request text follows the rules unchanged.
4. The rules are not left in the card's worktree or in the reviewed files, and they disappear with the disposable copy.
5. Asking for the teammates without a request file lists Codex and Claude teammates as before and skips the Devin teammate with its note.
6. An adapter configuration that overrides Devin's team review command keeps it.

## 4. Out of scope

- Enforcing read-only access for Devin, or isolating the disposable copy from the user's branches, settings and remotes. Devin's sandboxed mode needs bubblewrap, which does not work on every host: see [devin-harness F§13](devin-harness_spec_functional.md#13-out-of-scope).
- Showing a partial answer of a teammate stopped at the time limit.
- Changing the time limit's default or making it per harness.
- Devin as a partner: partners already run with full access.
