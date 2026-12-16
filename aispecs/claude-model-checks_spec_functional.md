# Claude model checks — functional specification (not implemented)

This change amends [agents F§4.5](workflowagents_spec_functional.md#45-model-checks), [F§6](workflowagents_spec_functional.md#6-capacity-and-dispatch), [F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card) and [F§10](workflowagents_spec_functional.md#10-alerts), and [operations F§4](workflowops_spec_functional.md#4-kankan-doctor), [F§8](workflowops_spec_functional.md#8-errors-and-recovery) and [F§9.1](workflowops_spec_functional.md#91-user-commands).

## 1. Check outcomes

Claude Code still checks each distinct effective model and effort combination after a CLI version change, including combinations used for Team Review and partners. The four phase settings, Team Review Agents and Partner Agents share the result when they select the same combination.

An account usage limit leaves the affected combination awaiting verification and pauses new Claude work for the project while the limit is active. The project keeps dispatching eligible Codex work. A warning that sign-in will expire in the future leaves login state unchanged. A confirmed sign-in problem uses the existing Login card and login recovery. A temporary or unrecognized check failure leaves the combination awaiting verification and is eligible for another check.

The setting cards use `Error` and selection guidance for invalid selections and explicit model or effort rejections. A phase card explains the impact on new work for that phase. Team Review Agents explains that the selected teammate is skipped, and Partner Agents that the selected partner is unavailable. When the old false rejection is superseded, kankan clears the Error label it added for that cause. Invalid selections, other outstanding rejections, manually applied Error labels, unrelated labels and the selected items are preserved.

## 2. Alert, status and recovery

Post one project alert on Alerts for a Claude model-check usage-limit episode, even when several settings or repeated checks encounter the limit. The alert names the cause and says that kankan will retry. For the reported incident the cause is “Claude Code monthly spend limit.” Show a reset time only when Claude explicitly associates it with that limit. Keep raw command output off the board for usage-limit and temporary outcomes.

Both text and JSON forms of `kankan status` show the Claude limit even when there is no waiting task. When it prevents assigning a waiting card, report the usage-limit cause in the card's reason. Team review reports why a Claude teammate is unavailable, and `kankan partner list` why a Claude partner is. Doctor reports the classified check outcome.

Kankan retries the same selection on the same CLI version after a reliable reset or at a bounded interval when no applicable reset is available. Successful verification clears the limit for that combination automatically. When the episode ends, eligible Claude work can resume under the normal dispatch and running-instance rules. A later usage-limit episode gets its own alert.

## 3. Acceptance

1. After Claude Code moves from 2.1.347 to 2.1.348, a failed probe reports an advance sign-in warning, a monthly spend limit and a separate five-hour reset. Authentication reports signed in. All five settings select the same Claude combination. The project has one alert naming the monthly spend limit, status shows that cause without the five-hour reset, and the Login workflow does not start. All five ticks are retained and Codex remains eligible.
2. Start with the affected result cached as a rejection and its kankan-owned Error labels already applied. On recheck, the false rejection is cleared on all affected cards without dropping independent Error causes or unrelated labels. A repeated limit response leaves one alert. A successful retry on 2.1.348 clears the verification block with the same ticks.
3. After another CLI version change, an explicit unsupported-model or unsupported-effort response sets Error and gives selection guidance. The phase settings, Team Review Agents and Partner Agents describe their respective impacts. A confirmed logout instead follows the normal login flow and retries after recovery.
