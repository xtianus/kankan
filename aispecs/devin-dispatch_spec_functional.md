# Devin analysis dispatch (not implemented)

This specification extends [agents functional §5.4](workflowagents_spec_functional.md#54-stalled-instances), [agents functional §6](workflowagents_spec_functional.md#6-capacity-and-dispatch) and [operations functional §9.1](workflowops_spec_functional.md#91-user-commands), and builds on the recovery in [false usage limits functional §§1–3](false-usage-limits_spec_functional.md).

## 1. Devin readiness and limits

A Devin pane with a ready composer and quota remaining is ready when the previous task's transcript says another agent gave “no answer due to monthly spend limit.” That remains true when the terminal wraps the quota phrase onto a line of its own. The old report does not stall Devin or delay an eligible new analysis card. An active Devin quota notice still stalls the held card and pauses new work for the harness, including when another Devin instance is idle.

## 2. Waiting reason

When an instance’s usage limit is the reason an eligible card is waiting, `kankan status` shows `<harness> usage limit (<instance>)` in text and JSON. This also applies when the card's workflow restricts it to the affected harness or type. The reason remains only while that usage-limit state blocks dispatch. Eligible alternative harnesses can still take the card. Other waiting reasons keep their existing meaning, including regular work in progress, an unverified model, a model-check cooldown and reaching the configured maximum.

## 3. Acceptance

1. A saved Devin screen showing the wrapped Claude spend-limit summary, Devin's ready composer and `Pro · 60% remaining` is classified as ready. A separate screen with an active quota notice is classified as a limit, even with a composer visible when the harness presents both.
2. With two Devin analysis instances and an eligible Devin-only analysis card, a genuine active limit on one instance leaves the card waiting with the usage-limit reason and names the blocking instance. When that limit clears, status reflects the next dispatch decision. Once the first instance finishes its turn, an available instance can take the card.
3. On the test board, let a Devin analysis conversation finish with the reported summary visible and leave an available Devin analysis instance. Submit a second eligible card for Devin. Confirm the new card is claimed and its analysis starts on Devin. Capture the classification of the ready screen, the claim and the start as evidence.
