# Fewer full test suite runs per card — functional specification

## 1. Purpose

With the full test policy, the same card can run the project's whole test suite up to four times: the implementer runs it before declaring the card done, the reviewer runs it again, the integrator runs it on the synchronized tip, and kankan verification runs the test command on that same tip when the project has one. Only the runs in `Integration` protect the integration branch, since they test the tip that contains the other cards' integrated work. This change removes the reviewer's full suite run and the integrator's own run when kankan verifies the tip.

## 2. Tests in each phase

With the suite warden on, every full suite below is executed by it ([suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket)); the policies are unchanged.

The card's test options ([workflow F§4.3](v0.2/workflow_spec_functional.md#43-card-checklists)), the rule of merges that change no file and the documentation-only rule ([workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees)) still decide the card's test policy. The policy tells each phase's agent which tests it runs itself:

| Card's policy | Implementer | Reviewer | Integrator | kankan verification |
|---|---|---|---|---|
| merge that changes no file | none | none | none | not required |
| documentation only | none | none | none | not required |
| both test options ticked | none | none | none | not required |
| only `skip full test suite and kankan verify` | focused tests | focused tests | focused tests | not required |
| full, project with a test command | full suite | focused tests, or none when `skip focused tests` is ticked | none | the test command on the synchronized tip |
| full, project without a test command | full suite | focused tests, or none when `skip focused tests` is ticked | full suite | not required |

Focused tests are the tests of what the card changes and of what depends on it. The reviewer runs them only when it needs them to judge the implementation, and by default never runs the full suite. A card instruction ([workflow F§11](v0.2/workflow_spec_functional.md#11-card-instructions)) can still ask the reviewer or the integrator to run more tests, as for any working step.

With verification required, the integrator synchronizes the card branch and has kankan verify its tip, without running tests first. The project's test command is then the only full run on the synchronized tip, so it must run the whole suite, as the user manual already asks. A verification failure is a test failure as before ([workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration)). With the full policy and no test command, the integrator runs the full suite itself as before.

Each integration attempt follows the table: after the integration branch moved, the integrator synchronizes again and repeats the tests and verification that apply to the new tip. When a change of the test command or of the card's test options changes the tests the integrator must run or whether kankan must verify, between the integrator's reading of its task and the merge, kankan refuses to verify or merge and asks the integrator to read its task again and repeat the applicable steps, as it does today for a change of the card's options. A tip that kankan was required to verify is never merged without a passing verification of that exact tip.

The guarantees of [workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees) are unchanged. The `Kankan-Tested` trailer of the merge keeps its values: the verified commit, or the commit the integrator tested when the project has no test command, and the values of merges that change no file (`no-changes`), documentation-only changes and test skips.

The meaning of the `Workflow` item `skip full test suite and kankan verify` does not change. In `kankan task`, the `tests` field says which tests the phase's agent runs itself, and `verify` says whether kankan must verify the tip; both follow the table. On a full-policy card, the reviewer's task says `focused` unless `skip focused tests` is ticked, when it says `none`, and the integrator's says `none` with `verify` true when the project has a test command.

## 3. Scope

The change applies to the review and integration phases, for task cards and merge-request cards alike, whatever their integration branch; a plain merge that skips review is tested in integration by the same rules. The implementer's tests (except that a merge that changes no file needs none), question cards, the test-failure counter and the conditions of verification are unchanged. Team review teammates run no tests when the card skips focused tests; otherwise they get `focused` when the suite warden is on and the phase asks for `full`, and the phase's tests in other cases.

This revises [workflow F§4.3](v0.2/workflow_spec_functional.md#43-card-checklists), [workflow F§6.6](v0.2/workflow_spec_functional.md#66-review), [workflow F§6.7](v0.2/workflow_spec_functional.md#67-integration), [workflow F§9.1](v0.2/workflow_spec_functional.md#91-steps-and-guarantees), [skills F§3.1](v0.2/workflowskills_spec_functional.md#31-kankan-workflow), [skills F§3.4](v0.2/workflowskills_spec_functional.md#34-kankan-review), [skills F§3.5](v0.2/workflowskills_spec_functional.md#35-kankan-integration) and [skills F§9](v0.2/workflowskills_spec_functional.md#9-acceptance-tests).

## 4. Acceptance tests

1. A source card with no test option ticked, in a project with a test command: the implementer's task says `full`; the reviewer's says `focused`; the integrator's says `none` with verification required. The integrator synchronizes, has kankan verify and integrate the tip, and the merge's `Kankan-Tested` names the verified commit.
2. The same card in a project without a test command: the reviewer's task says `focused`; the integrator's says `full` without verification, and the merge's `Kankan-Tested` names the commit the integrator tested.
3. A card with only `skip full test suite and kankan verify` ticked: every phase's task says `focused` and no verification is required.
4. A card with both test options ticked, and a documentation-only card: every phase's task says `none`.
5. A failing test command at verification, on a card whose integrator ran no tests: the card goes back to `Implementation` with `kankan: tests failed (1/3)`.
6. A card whose integrator read `tests: none` with verification required: clear the project's test command before the integrator verifies. `verify` and `integrate` refuse and ask the integrator to read its task again; the new task says `full` without verification, and the integrator runs the full suite before kankan merges.
7. Attempt `kankan integrate` on a tip that has no passing verification while verification is required: kankan refuses and the integration branch is unchanged.
8. The integration branch moves while the integrator waits for verification: `integrate` reports it, and the integrator synchronizes again and has kankan verify the new tip before merging.
9. `kankan skill show kankan-review` says the reviewer never runs the full suite and runs focused tests only when it needs them to judge the change.
