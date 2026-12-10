# Doctor model catalog refresh

This extends [operations F§4](v0.2/workflowops_spec_functional.md#4-kankan-doctor) and [agents F§3](v0.2/workflowagents_spec_functional.md#3-agent-types). The [technical specification](doctor-model-refresh_spec_technical.md) describes how it is done.

## 1. When catalogs refresh

When `kankan doctor` repairs a project bound to a version 0.2 board, it refreshes the model list of each harness that can report one, then synchronizes the phase setting cards and Team Review Agents with the refreshed lists. It refreshes even when the harness version has not changed, since a harness can offer new models without a new version. The refresh needs no extra option, question or interactive terminal.

The shipped Codex and Claude Code adapters can both report their models. For Claude Code, doctor asks the Claude Code installation and login of the user running it. It offers each concrete model version once, with the effort levels Claude Code reports for it, from highest to lowest. Several names for the same version (such as `opus` and the default model) give one choice per effort. A model reported without effort levels keeps the effort levels kankan's default list gives it. When the default list does not have that model, it is offered with max, xhigh, high, medium and low. The usual model checks then mark any combination Claude Code rejects.

The report-only run uses the lists saved by earlier runs and changes nothing. The offline run and a run whose board binding cannot be confirmed do not refresh.

## 2. Model lists set by hand

A model list written for a harness in the project's `kankan.tune/agents.json` (in the main checkout) replaces that harness's whole list. It wins over a list in the user's `~/.config/kankan/agents.json` and over any refreshed list. When the project file sets no list, a list in the user's file wins over the refreshed list. Doctor does not refresh a harness whose list is set by hand and leaves the list it saved earlier unchanged.

For each harness whose list is set by hand, every doctor run in a bound project (normal, report-only or offline) shows one warning naming the file in force:

> Using the model list in {path}. Automatic catalog discovery is disabled for {harness}.

The warning does not change doctor's exit status.

## 3. Results and fallback

Each harness has three seconds in total to report its models. Doctor shows one line per refreshed harness:

> Model list of {harness} refreshed.

When the harness fails, is too slow or reports nothing usable, doctor warns and uses, in this order, the list saved by an earlier refresh from the harness or its model file, the harness's own model file (Codex keeps one; Claude Code has none), then kankan's default list:

> Could not read the model list from {harness}; using {fallback}.

where `{fallback}` is "the list saved earlier", "the model file of {harness}" or "kankan's default list". When the model list cannot even be saved, or the adapter cannot be read, doctor warns instead:

> Could not refresh the model list of {harness}: {error}

A failed refresh never changes doctor's exit status, and a failure for one harness does not stop the refresh of the others or the rest of the repair.

## 4. Effect on the setting cards

The same run uses the resulting lists for the setting card checklists and the model checks. Combinations that are no longer offered are withdrawn as in [agents F§4.6](v0.2/workflowagents_spec_functional.md#46-withdrawn-combinations). When neither the value in force nor the seed of a phase is still offered, the checklist waits for the user to tick a new combination.

The first refresh of Claude Code can withdraw combinations kankan's default list offered: an effort Claude Code does not report for a model, or a model it no longer offers. A model reported without effort levels (one Haiku version in trials) keeps its choices, as described in §1.

## 5. Acceptance

- After Codex starts offering a new model without changing its version, one doctor run adds the new combinations to the setting cards without ticking them.
- With Claude Code logged in, one doctor run shows the reported Claude models and efforts on the setting cards, each version once, highest effort first.
- A Claude model reported without effort levels (Haiku in trials) stays on the setting cards with the efforts kankan's default list gives it.
- With Claude Code unable to answer, doctor shows the fallback warning, keeps the previously offered combinations and exits as it would without the warning.
- With a model list in `kankan.tune/agents.json`, every doctor run shows the warning naming that file, the cards offer exactly that list and nothing is asked of the harness.
- A report-only or offline doctor run shows no refresh line.

## 6. Out of scope

- Refreshing outside doctor (at `kankan up`, at dispatch or periodically).
- A model file for Claude Code.
