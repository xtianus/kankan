# Fewer full test suite runs per card (not implemented) — functional specification

## 1. Purpose

With the full test policy, the same card can run the project's whole test suite up to four times: the implementer runs it before declaring the card done, the reviewer runs it again, the integrator runs it on the synchronized tip, and kankan verification runs the test command on that same tip when the project has one. Only the runs in `Integration` protect the integration branch, since they test the tip that contains the other cards' integrated work. This change removes the reviewer's full suite run and the integrator's own run when kankan verifies the tip.

## 2. Tests in each phase

The card's test options ([workflow F§4.3](v0.2/workflow_spec_functional.md#43-card-checklists)) and the documentation-only rule ([workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees)) still decide the card's test policy. The policy tells each phase's agent which tests it runs itself:

| Card's policy | Implementer | Reviewer | Integrator | kankan verification |
|---|---|---|---|---|
| documentation only | none | none | none | not required |
| `skip all tests` | none | none | none | not required |
| `skip full test suite and kankan verify` | focused tests | focused tests | focused tests | not required |
| full, project with a test command | full suite | focused tests | none | the test command on the synchronized tip |
| full, project without a test command | full suite | focused tests | full suite | not required |

Focused tests are the tests of what the card changes and of what depends on it. The reviewer runs them only when it needs them to judge the implementation. The reviewer never runs the full suite.

With verification required, the integrator synchronizes the card branch and has kankan verify its tip, without running tests first. A verification failure is a test failure as before ([workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration)). With the full policy and no test command, the integrator runs the full suite itself as before, and the guarantee that the agent declares it ran the tests still applies ([workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees)).

The `Kankan-Tested` trailer of the merge keeps its values: the verified commit, or the commit the integrator tested when the project has no test command, and the values of documentation-only changes and test skips.

The meaning of the `Workflow` item `skip full test suite and kankan verify` does not change. On a full-policy card, `kankan task` reports `focused` as the reviewer's tests, and `none` as the integrator's tests when verification is required. Card instructions ([workflow F§11](v0.2/workflow_spec_functional.md#11-card-instructions)) can still ask a phase's agent to run more tests.

## 3. Scope

The change applies to the review and integration phases. The implementer's tests, team review, question cards, the test-failure counter and the conditions of verification are unchanged. Teammates in a team review follow the policy of the phase that asks them, as before.

This revises [workflow F§4.3](v0.2/workflow_spec_functional.md#43-card-checklists), [workflow F§6.6](v0.2/workflow_spec_functional.md#66-review), [workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration), [workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees), [skills F§3.1](v0.2/workflowskills_spec_functional.md#31-kankan-workflow), [skills F§3.4](v0.2/workflowskills_spec_functional.md#34-kankan-review), [skills F§3.5](v0.2/workflowskills_spec_functional.md#35-kankan-integration) and [skills F§9](v0.2/workflowskills_spec_functional.md#9-acceptance-tests).

## 4. Acceptance tests

1. A source card with no test option ticked, in a project with a test command: the implementer's task says `full`; the reviewer's says `focused`; the integrator's says `none` with verification required. The integrator synchronizes, has kankan verify and integrate the tip, and the merge's `Kankan-Tested` names the verified commit.
2. The same card in a project without a test command: the reviewer's task says `focused`; the integrator's says `full` without verification, and the merge's `Kankan-Tested` names the commit the integrator tested.
3. A card with `skip full test suite and kankan verify` ticked: every phase's task says `focused` and no verification is required.
4. A card with `skip all tests` ticked, and a documentation-only card: every phase's task says `none`, as before.
5. A failing test command at verification, on a card whose integrator ran no tests: the card goes back to `Implementation` with `kankan: tests failed (1/3)`.
6. `kankan skill show kankan-review` says the reviewer never runs the full suite and runs focused tests only when it needs them to judge the change.
