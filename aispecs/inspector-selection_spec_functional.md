# Inspector selection — functional specification (not implemented)

Card [6J61cLsZ](https://trello.com/c/6J61cLsZ) revises selection in [inspector F§1](inspector_spec_functional.md#1-when-kankan-inspects-an-error), replaces the selection expectations in [inspector F§4, acceptance tests 1–2](inspector_spec_functional.md#4-acceptance-tests), and extends the Inspector output of [operations F§9.1](workflowops_spec_functional.md#91-user-commands). See the [technical specification](inspector-selection_spec_technical.md).

## 1. Choosing an Inspector

The Inspector first looks for eligible types using a different harness program from the agent that failed. It searches Analysis, then Implementation, then the remaining configured types. Within each group it uses the first eligible type by name and the model and effort of the setting card that supplied it.

If that search finds nobody, the Inspector searches the same groups for any eligible type of the failed harness, including the failed type or a different model. The same eligibility checks apply to both searches, including Inspector support, installation, login, pause, usage limits, model verification and cost. A harness with an instance stalled by a usage limit is ineligible. A block after an Inspector logout or usage limit lasts 15 minutes for that inspection. Logout blocks every harness of the program and a usage limit blocks only the affected harness.

The Antigravity quota harnesses share a program. When either fails, the other remains excluded under [agy-quota-groups F§6](agy-quota-groups_spec_functional.md#6-reviews-partners-token-usage-and-inspector). The fallback applies to the quota harness that actually failed.

Selection uses the harness attributed when kankan recorded the error. For errors independent of an agent attempt, the Inspector searches the groups once with every harness eligible for consideration. Attribution to an attempt with an unknown harness remains outside this change.

Every inspection runs in a separate non-interactive process with its own home and scratch directory and the restricted tools described in [inspector F§2](inspector_spec_functional.md#2-investigation). A same-harness run starts a fresh conversation even if the failed instance still holds the source card. Launch, stop and cleanup leave the original instance, its worktree and card claim alone. The inspection sends input only to its own process.

## 2. Explaining a queued inspection

When both searches find nobody, the text and JSON from `kankan status` show the same wait explanation for each harness. For an error independent of an agent attempt, the explanation follows the single search. The explanation covers every harness with an adapter, including project-defined adapters and those whose programs are absent. An adapter with no Inspector command reports missing support. An adapter that provides the command but cannot find its executable reports that the executable is missing. For a harness that could run an Inspector but has no usable type, status explains the settings in force, for example that the harness is disabled on the agent setting cards, has no type configured, or has no available model.

For configured candidates, status shows all applicable reasons that prevented selection, including pauses, logout, usage limits, unverified models, cost refusals, shared-program exclusion and a block after the last inspection run. Cost and model verification reasons name the affected type, with the setting card identified for a cost refusal. A block from a prior Inspector run names its cause and appears alongside reasons for the other harnesses. These explanations apply while selection is the reason for the wait. Other waits, such as a source card on `HOLD` or another inspection running, continue to show their applicable reason.

For example, one wait can report that Codex has reached its usage limit, Devin does not support inspections and Claude is disabled on the board. When an eligible type becomes available and the inspection starts, status shows the selected type in place of the wait.

## 3. Acceptance tests

1. A failure from Codex leaves an eligible Codex type in Analysis and two eligible types of other programs in Implementation. The Inspector picks the first eligible Implementation type by name and uses its Implementation model and effort. If neither Implementation type can run and another program remains eligible in the last group, it chooses that remaining type ahead of Codex.
2. With no eligible type of another program, an eligible Codex type using a different model starts an inspection in a separate process with its own home, scratch directory and fresh conversation. The failed Codex instance, its session files and its source card survive launch and cleanup. The failed type itself can also be selected when eligible.
3. Codex failed and is stalled by a usage limit, Devin lacks Inspector support, Claude is disabled and another harness has no type configured. Both text and JSON list those reasons alongside the missing executable of a harness that declares Inspector support. When the Codex usage limit clears and the inspection starts, both formats replace the wait with the selected type.
4. Analysis has a type refused for cost and Implementation has an unverified type of the same harness. Both formats show the respective reasons with the types and name the setting card whose cost check refused the first type. Pause, logout, a model-check usage limit and a recent Inspector block appear in both forms while they apply. During the block, changes to other harnesses' reasons still appear. When the block expires and an otherwise eligible candidate becomes available, the inspection starts.
5. After an Antigravity failure, a type of the sibling quota harness is available while no other program can run and the failed harness is ineligible. The inspection stays queued and both forms of status explain the sibling's shared program and the failed harness's obstruction. If the failed harness becomes eligible, it can take the inspection.
6. An error independent of an agent attempt can be inspected by the first eligible type in the normal group order.
