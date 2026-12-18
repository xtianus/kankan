# kankan partner session continuation — functional specification (not implemented)

**Date:** 2026-12-18
**Base:** the implemented specification, in particular [strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates), [F§5](strong-weak_spec_functional.md#5-the-hand-off), [F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits) and [F§8](strong-weak_spec_functional.md#8-what-the-user-sees), [devin-harness F§5](devin-harness_spec_functional.md#5-fusion-models-and-kankan-partners), [agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters), [F§7.3](workflowagents_spec_functional.md#73-kankan-stop) and [F§7.5](workflowagents_spec_functional.md#75-kankan-instance-recover), and [skills F§2](workflowskills_spec_functional.md#2-skills) and [F§3.3](workflowskills_spec_functional.md#33-kankan-implementation); this feature changes them as listed in [§8](#8-changes-to-the-current-specification).
**Companion:** [`partner-continue_spec_technical.md`](partner-continue_spec_technical.md) — how kankan implements this feature (to be written after this file is approved).

**Split rule.** This file describes what users observe; the technical file describes how kankan implements it. Section numbers are this feature's own; references to the implemented files name the topic and section.

## 1. Scope

When a partner finishes a subtask with a result that is wrong, inaccurate or incomplete, starting a brand-new attempt forces the new partner to rebuild the subtask's context from scratch. This feature lets the lead **continue** a finished partner's own session to steer it — telling it only what to correct, add or check again — so the partner keeps its conversation and its prompt cache, on its own model and harness, while kankan keeps all of its limits, command refusals and process ending.

**Terms.** A partner's **session** is its saved conversation in its harness. A **continuation** is a new attempt that resumes a finished attempt's kept session on the same partner type, model and harness. A **chain** is an initial attempt together with any continuations made on its session; the **latest attempt** of a chain is the most recent attempt created on that session.

## 2. Keeping and continuing a partner's session

**Kept sessions.** On harnesses that support continuing a partner's session — Claude Code, Codex and Devin — kankan keeps each partner attempt's own session for the duration of the lead's task (on Claude Code and Codex whether the attempt started from a brief or from a copy of the lead's conversation, [strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off); on Devin from a brief, since Devin cannot copy a conversation, [devin-harness F§5](devin-harness_spec_functional.md#5-fusion-models-and-kankan-partners)). A partner's kept session always has its own verified identity separate from the lead's conversation and never modifies it. While the task runs, kept partner sessions of Claude Code and Codex live in the harness's session store for the worktree and may therefore appear in the harness's own session list until the task ends; Devin's non-interactive partner sessions are hidden from Devin's session list.

**Devin caveats.** On Devin, a partner attempt's session identity is exported when the attempt finishes normally, so a Devin attempt that times out or is stopped before exiting has no recorded session and cannot be continued. In addition, Devin's session-removal command refuses hidden non-interactive sessions, so kankan does not delete Devin partner sessions from Devin's local session store (a known limitation, [§5](#5-session-cleanup)).

**Continuation as a new attempt.** Continuing a finished attempt creates a new attempt linked to the attempt it continues, rather than rewriting the earlier attempt. Each continuation has its own identity, report, start time, time limit (`partner_timeout_minutes`), parallel slot (`partner_max_parallel`) and final status, while the earlier attempt keeps its own report and final status unchanged. Every continuation is counted as an attempt in the `Partner outcome:` note ([strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees)). It runs on the same partner type, model, effort and harness as the continued attempt so the partner's prompt cache can be reused when the continuation arrives within the cache lifetime.

**What the partner receives and returns.** On a continuation, the partner receives the new brief as the next message in its existing session, without repeating the task context or full initial briefing. It works in the lead's worktree under the same rules as any partner — never committing, changing branch, stashing or resetting, and with every kankan agent command refused ([strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off)) — and returns a short report for the continuation.

**Chained continuations.** Once a continuation finishes, it may itself be continued in turn, forming a single linear chain on the same partner session. Because a session is resumed in place rather than branched, only the latest attempt of a chain can be continued. Concurrent continuation requests for the same session are serialized so at most one starts and any competing request is refused because an attempt on that session is active.

## 3. When continuing is allowed or refused

**Continuable final statuses.** A finished attempt whose session was kept and whose processes have ended can be continued when it ended as done, failed by non-zero exit, timed out, or stopped (on Devin, only when the attempt exported its session identity before exiting). An attempt that was lost, failed with a type-excluding failure (usage limit, logout or launch failure), or failed with a refused resume cannot be continued.

**Visibility.** When the lead lists the task's attempts or waits for them, kankan shows for each attempt whether it can be continued, the reason when it cannot (active, superseded by a newer attempt in its chain, session not kept, resume refused, lost, or partner type unavailable), and, for a continuation, which attempt it continues. This indicator reflects the attempt's own eligibility and its partner type's availability, not temporary task-wide conditions such as `HOLD` or `partner_max_parallel`, and does not probe the harness live on every listing.

**Refusals.** Continuing an attempt applies the same card, task, brief and parallel-limit checks as starting a new attempt. In addition, kankan refuses to continue an attempt when:
- **Invalid usage:** the attempt does not exist in the current task (including an attempt belonging to another task, or an attempt from before a restart whose task records were removed), or the brief is invalid. Attempts are scoped to the current task.
- **State refusals:**
  - the attempt is still active, or another attempt in its chain is active;
  - a newer continuation already exists in the same chain (kankan names the latest attempt);
  - the attempt's session was not kept (the harness does not support partner continuation, the attempt ended before producing or exporting a session, the attempt was lost, or an earlier continuation on that session was refused by the harness);
  - the attempt's partner type is no longer available for the task (excluded after a usage limit, logout or launch failure, removed from `Partner Agents`, rejected by a model check, or no longer free);
  - the card has `HOLD`, has left its list, disables partner delegation, or the task already has `partner_max_parallel` active attempts.

A refused continuation request creates no attempt and does not consume the lead's retry budget.

**Resume failure.** When a continuation starts and the harness fails:
1. Usage limit and logout are classified first (even if the harness rejects the resume before running the brief): the continuation fails as a usage limit or logout, excludes that partner type for the rest of the task ([strong-weak F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits)), and does not blame the session.
2. A launch failure (the harness process could not be started or never completed its startup handshake) fails as a launch failure and excludes that partner type for the rest of the task.
3. Otherwise, a harness refusal to resume the session (for example because the session is missing, expired or tied to another directory) is reported as a clear resume-refusal failure. kankan **never** silently starts a fresh conversation or falls back to brief mode. The resume-refusal failure marks the session as no longer continuable, leaves the partner type available so the lead can fall back to starting a fresh attempt, and counts as a failed attempt in `Partner outcome:`.

## 4. How the lead steers partners

This feature amends the retry guidance of [strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates) ("Taking over"):
- **Continue instead of restarting.** When a partner's result is wrong, inaccurate or incomplete, the lead continues that partner's session instead of starting a new attempt. Continuing promptly after judging the result helps reuse the partner's prompt cache, though even a later continuation avoids rebuilding context.
- **Focused continuation brief.** The continuation brief states only what to correct, add or check again, without repeating the task context the partner already has. If the lead discarded or edited any of the partner's changes between attempts, the brief says so, because the resumed session still remembers its own earlier edits.
- **When to start a fresh attempt.** The lead starts a fresh attempt only when continuing is refused (resume failure, session not kept, or partner type no longer available) or when the subtask is different.
- **Retry budget and outcome counts.** A continuation that fixes a wrong, inaccurate or incomplete result is the one retry allowed by [strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates): if it fails too, the lead takes the subtask over itself. An attempt whose result was incomplete or wrong still counts as failed in `Partner outcome:` even if its process exited 0, and every continuation (including one that fails with a resume refusal) is counted as an attempt in `<agent type>: <a> attempts, <f> failed` ([strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees)). A continuation that fails with a resume refusal did no work on the subtask and does not consume the retry: the lead may fall back to one fresh attempt, and takes the subtask over if that fresh attempt fails. Chaining further continuations remains available when the lead intentionally steers a finished subtask in a follow-up step.
- **Unchanged discipline.** The lead still judges every result, stays within the time and parallel limits, and waits in bounded waits that keep its own prompt cache warm ([strong-weak F§6](strong-weak_spec_functional.md#6-keeping-the-leads-cache-warm)).

## 5. Session cleanup

Partner sessions are kept only while the lead's task is alive. On Claude Code and Codex, kankan deletes the recorded partner sessions of a task after ending its partner processes and preventing any new continuation, on every path that ends the task or an instance's work:
- normal task completion, giving the card back (`HOLD`/yield, suspension, card move, `fail`, `block`, `ask`) and a graceful `kankan stop` (when the task finishes);
- an immediate `kankan stop`, `kankan instance recover`, a restarted launcher, dead-launcher recovery after a crash, `kankan reconcile --fix`, `kankan destroy`, and retiring a stalled lead on reassignment ([strong-weak F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits)).

Deleting recorded partner sessions on immediate stop, recovery and orphan cleanup as well as on task end guarantees that Claude Code and Codex partner sessions do not linger even if the project is never restarted.

kankan deletes **only** the partner-owned sessions it recorded for its own partner attempts. It never deletes the user's sessions and never deletes the lead's own conversation (including when a partner started from a copy of the lead's conversation). Sessions that are already absent are ignored without error.

**Devin cleanup limitation.** Devin hides non-interactive partner sessions from its session list and its session-removal command refuses them. kankan does not edit Devin's internal session database directly, so Devin partner sessions remain hidden in Devin's local store rather than being deleted by kankan.

## 6. Examples

1. A Claude lead delegates tests for module A to `codex-gpt61sol-low` (attempt 1). Attempt 1 exits 0, but misses one edge case. Seeing that attempt 1 can be continued, the lead continues attempt 1 with a short brief asking only for the missing edge-case test (attempt 2, linked to attempt 1). The partner adds the test using its existing session and cache, and returns its report. The lead verifies the diff and posts `Partner outcome:` with `codex-gpt61sol-low: 2 attempts, 1 failed` (attempt 1 was incomplete, attempt 2 succeeded) and `taken over: 0 subtasks`.
2. Attempt 1's session was removed or expired before the lead continues it. Attempt 2 fails with a resume-refusal failure instead of silently starting a fresh session; attempts 1 and 2 are no longer shown as continuable (reason: resume refused), `codex-gpt61sol-low` remains available, and because attempt 2 did no work the lead falls back to a fresh attempt (attempt 3) with the full brief.
3. While attempt 2 (a continuation of attempt 1) is still running, the lead tries to continue attempt 1 or attempt 2: kankan refuses both because an attempt on that session is active. Once attempt 2 finishes, continuing attempt 1 is refused with a message naming attempt 2 as the latest attempt in the chain.
4. A Claude lead delegates a subtask to a Devin partner (`devin-swe21-medium`, attempt 1). When attempt 1 finishes normally, kankan shows that it can be continued, and the lead continues it (attempt 2) with a focused brief. By contrast, a Devin attempt that timed out before exiting has no exported session: kankan shows it cannot be continued (reason: session not kept), and continuing it is refused so the lead starts a fresh attempt.
5. Attempt 1 on `codex-gpt61sol-low` finishes. Attempt 2 on `codex-gpt61sol-low` hits a usage limit, excluding that type for the rest of the task. Attempt 1 is now shown as not continuable (reason: type unavailable), and continuing attempt 1 is refused.
6. A Claude lead starts a Claude partner from a copy of its own conversation (attempt 1) and later continues it (attempt 2). When the task ends — or an immediate `kankan stop` or `kankan destroy` runs — kankan deletes the partner's recorded session together with the task's attempt records; the lead's own conversation and any unrelated user sessions remain untouched.

## 7. Acceptance tests

1. On Claude Code, Codex and Devin, a finished partner attempt (on Claude Code and Codex started from either a brief or a copy of the lead's conversation; on Devin from a brief) is shown as continuable; continuing it creates a new attempt linked to it, on the same type, model and harness, receiving the new brief in the same session and returning its own report, while inspecting or waiting on the original attempt still returns the original attempt's report.
2. Continuing a continuation chains onto the same session; once a continuation exists in a chain, only the latest attempt is shown as continuable, earlier attempts show they are superseded by the latest attempt, and trying to continue an earlier attempt is refused while naming the latest one.
3. On Claude Code and Codex, a timed-out, stopped or exit-failed attempt whose session was kept can be continued once its processes have ended; a lost attempt cannot.
4. Continuing an active attempt, or any attempt whose chain has an active attempt (including two concurrent continuation requests for the same attempt), refuses the competing request so at most one continuation runs on a session at a time.
5. Continuing an attempt whose session was not kept (for example a timed-out Devin attempt, an attempt that failed to launch, or a harness without continuation support) is refused, and listing shows it as not continuable with the reason.
6. Continuing an attempt whose partner type is now excluded (usage limit, logout, launch failure) or no longer allowed by `Partner Agents` is refused, and listing shows it as not continuable with the reason.
7. Continuing an attempt that does not exist in the current task — including an attempt from another task or from before an immediate stop and restart — is refused as invalid usage.
8. A continuation obeys `partner_max_parallel`, `partner_timeout_minutes`, `HOLD`, partner command refusals (every kankan agent command run by the continued partner is refused) and stopping a running continuation.
9. When the harness refuses to resume the session (missing, expired or wrong directory), the continuation fails with a clear resume-refusal failure, never silently starts a fresh session or falls back to brief mode, marks the session as no longer continuable, and leaves the partner type available; if instead the harness reports a usage limit or logout on the resume, that failure is classified first and excludes the partner type.
10. Every continuation is counted in the `Partner outcome:` note (an incomplete attempt continues to count as failed, and a resume-refusal failure counts as failed without consuming the retry budget); the lead's partner skill instructs it to continue a partner's session with a focused brief (noting any partner changes the lead discarded or edited) and to start a fresh attempt only when continuing is refused or the subtask differs.
11. On Claude Code and Codex, every path that ends a task or cleans up an instance — normal completion, giving the card back (`HOLD`/yield, suspension, card move, `fail`, `block`, `ask`), graceful and immediate `kankan stop`, `kankan instance recover`, launcher restart, dead-launcher recovery after a crash, `kankan reconcile --fix`, `kankan destroy` and reassignment retirement — ends partner processes and deletes all recorded partner sessions of that task (even if the project is never restarted). In a test containing a lead conversation, a forked partner session, a continuation of that fork and an unrelated user session, only the partner's session is deleted while the lead's and user's sessions remain untouched.

## 8. Changes to the current specification

- **[strong-weak F§4](strong-weak_spec_functional.md#4-when-the-lead-delegates):** retrying a partner whose result is wrong, inaccurate or incomplete uses continuation with a focused brief (noting any partner changes the lead discarded or edited) before falling back to a fresh attempt or taking over; a resume refusal does not consume the retry.
- **[strong-weak F§5](strong-weak_spec_functional.md#5-the-hand-off):** partner attempts on Claude Code, Codex and Devin keep their own session for the life of the task and may be continued with a new brief as a new linked attempt; the lead sees which attempts can be continued and why not; refused resumes fail clearly without starting a fresh session.
- **[strong-weak F§7](strong-weak_spec_functional.md#7-suspension-hold-stops-and-limits), [agents F§7.3](workflowagents_spec_functional.md#73-kankan-stop), [F§7.5](workflowagents_spec_functional.md#75-kankan-instance-recover) and [reconcile-fix F](reconcile-fix_spec_functional.md):** ending a task or cleaning up an instance also deletes its recorded Claude Code and Codex partner sessions, and only those.
- **[strong-weak F§8](strong-weak_spec_functional.md#8-what-the-user-sees):** continuations are counted as attempts in the `Partner outcome:` note, with incomplete attempts and resume refusals counting as failed.
- **[agents F§2](workflowagents_spec_functional.md#2-harnesses-and-adapters):** harnesses declare whether they support continuing a partner's session (Claude Code, Codex and Devin do).
- **[devin-harness F§5](devin-harness_spec_functional.md#5-fusion-models-and-kankan-partners):** Devin partners still start in brief mode, and finished attempts whose session was exported can be continued (with the timeout and cleanup limitations of [§2](#2-keeping-and-continuing-a-partners-session) and [§5](#5-session-cleanup)).
- **[skills F§2](workflowskills_spec_functional.md#2-skills) and [F§3.3](workflowskills_spec_functional.md#33-kankan-implementation) (`kankan-partners`):** the skill instructs the lead to continue a partner's session with a focused brief when a result needs correction, and to start a fresh attempt only when continuing is refused or the subtask differs.

## 9. Out of scope

- Branching (forking) a partner's session from an earlier turn instead of resuming in place.
- Continuing a partner's session across different tasks, across an immediate stop and restart, or after a lead reassignment.
- Continuing a Devin partner attempt that timed out or was stopped before exporting its session identity.
- Cleaning up Devin's hidden non-interactive sessions from Devin's local session store (Devin's session-removal command refuses them, and kankan does not edit Devin's internal database directly).
- Changing the model, effort or harness when continuing an existing partner session.
