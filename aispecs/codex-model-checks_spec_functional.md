# Codex model checks — functional specification (not implemented)

This change extends the [Claude model-check amendment](claude-model-checks_spec_functional.md) to Codex. It amends [agents F§4.5](workflowagents_spec_functional.md#45-model-checks) and [operations F§4](workflowops_spec_functional.md#4-kankan-doctor).

## 1. The problem

kankan reports any failed Codex model check as a rejection of the selected model or effort, whatever the reason. On 17 December 2026, a Codex account reached its usage limit. The check of a model and effort that work (`gpt-6.2-sol`, low) failed with Codex's message "You’ve hit your usage limit. … try again at Dec 19th, 2026 9:01 AM." `kankan doctor` then reported `model check: rejected` and the step "tick another model or effort on the setting card". That advice is wrong: another model or effort hits the same limit, and the selected combination works again after the reset. A rejection is also final, so kankan does not check the combination again after the limit resets. Claude checks already tell these outcomes apart; Codex checks do not.

## 2. Check outcomes

A Codex model check gives the same outcomes as a Claude one, with the same effects:

1. **Usage limit.** The combination stays unverified and kankan gives Codex agents no new work while the limit lasts. Claude work continues. kankan checks the combination again at the reset Codex states, otherwise after the usual retry interval (10 minutes by default). The Alerts card gets one alert for each limit episode, as for Claude. `kankan doctor` shows `model check: usage limit` with "kankan checks again later: nothing to do", and `kankan status` shows the limit.
2. **Logged out.** When Codex says it is not logged in and its login status confirms it, kankan starts the usual login recovery with the `Login` card. `kankan doctor` shows `model check: logged out`.
3. **Rejected.** Only Codex's explicit refusal of the selected model or effort is a rejection. One example is "The '…' model is not supported when using Codex with a ChatGPT account." In that case the setting card gets its rejection comment and the `Error` label, and `kankan doctor` keeps its advice to tick another model or effort.
4. **Other failures.** Any other failed check, for example a network error, is temporary. The combination stays unverified, kankan checks it again later, and `kankan doctor` shows `model check: failed, retried later`.

A passing check and a check that gets no answer behave as they do today.

The same message also counts outside model checks. When a Codex partner run fails with Codex's "Not logged in" message, kankan reports the failure as logged out, as it already does for Codex's other logout messages. That partner type is then left out for the rest of the task. A partner run that succeeds is not affected.

## 3. Earlier results

kankan checks again any Codex rejection it recorded before this change, because the old reading cannot tell a real rejection from a limit or a failure. When that new check passes, kankan clears the `Error` label and the pending comment it had added for the old rejection. Labels and ticks that someone set by hand stay as they are. Codex results that passed stay valid.

## 4. Acceptance tests

1. A Codex check fails with the usage-limit message above. `kankan doctor` shows `model check: usage limit`, not `rejected`. Codex takes no new cards, Claude still does, and Alerts has one alert. After the stated reset, kankan checks again, the check passes and Codex takes work again. No tick changes at any point.
2. A Codex check of a model Codex does not support fails with "The '…' model is not supported …". The setting card gets the rejection comment and `Error`, and doctor advises ticking another model or effort.
3. A Codex check fails with "Not logged in". Codex's login status confirms it, so the `Login` card asks for the login.
4. A Codex check fails with an unrecognised error. Doctor shows `failed, retried later`, and the setting card gets no comment and no `Error`.
5. The cache holds a Codex `rejected` result from before the change, and its card carries the `Error` label kankan added. After the upgrade kankan checks again; the check passes, the label is removed, and the ticks stay the same.

## 5. Out of scope

- Codex's own wording for a rejected effort has not been observed. Until it is, an unsupported effort counts as a temporary failure (§2.4), not as a rejection.
- How interactive Codex agents recognise limits and logouts on their screen does not change.
- Usage-limit alerts keep their current wording, which already names the harness.
