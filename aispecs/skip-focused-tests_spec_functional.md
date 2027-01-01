# Skip focused tests — functional specification

The `Workflow` item `skip all tests` becomes `skip focused tests`. Each of the two test items then skips its own kind of tests, and a card skips every test when both are ticked. The technical side is in the [technical specification](skip-focused-tests_spec_technical.md).

Changes [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees) and [workflow F§15](workflow_spec_functional.md#15-acceptance-tests) test 43, [test-runs F§2–§3](test-runs_spec_functional.md#2-tests-in-each-phase), [suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket) (team review), [ops F§2.1](workflowops_spec_functional.md#21-kankan-init) and [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization) (the workflow default), [release F§2](release_spec_functional.md#2-full-suite-only-at-release) (the explanation of `kankan init`) and, as one more renamed option, [renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks).

## 1. The two test items

- **`skip focused tests`** takes the place of `skip all tests`, in the same position of the `Workflow` checklist. Ticked, the agents make no focused test runs, that is no separate runs of the tests of what the card changes and of what depends on it.
- **`skip full test suite and kankan verify`** keeps its name and meaning. Ticked, no agent runs the full suite and kankan does not verify the card before merging it.

The items are independent: neither takes precedence over the other. On a card that changes source:

| `skip focused tests` | `skip full test suite and kankan verify` | Implementer | Reviewer | Integration |
|---|---|---|---|---|
| unticked | unticked | full suite | focused tests, when needed | full suite |
| **ticked** | unticked | full suite | none | full suite |
| unticked | ticked | focused tests | focused tests, when needed | focused tests |
| **ticked** | **ticked** | none | none | none |

"Full suite" in integration is kankan's verification when the project has a test command, and otherwise the integrator's own run, as today. Only the second row is new. The fourth is what `skip all tests` alone did.

With only `skip focused tests` ticked:

- the implementer makes no focused runs while it works: its full run is the test of the change;
- the teammates of a team review run no tests, in analysis and in implementation;
- after a full run or kankan's verification fails, the implementer can still run the failing tests and those it needs to find the cause and check the fix, without the rest of the suite. These runs are part of repairing that failure. If `skip full test suite and kankan verify` is ticked too in the meantime, the card skips every test and the repair runs none;
- after a full run fails, its agent can run a failing test again on its own to judge whether the load of the machine made it fail.

**A change during integration.** kankan asks the integrator to read its task again when a tick changes the tests it must run or whether kankan must verify, for example `skip focused tests` ticked on a card that already skips the full suite. Ticking or unticking `skip focused tests` on a card that runs the full suite changes neither, so the integration goes on.

Everything else stays as it is. Documentation-only changes and merges that change no file need no tests, whatever the items say. A card instruction can ask an agent for more tests. On a source change, the merge records `Kankan-Tested: skipped-all` when both items are ticked, `skipped-full-suite` when only the second is, and the tested commit when the full suite ran.

## 2. The workflow default

The setting `workflow.skip-all-tests` becomes `workflow.skip-focused-tests`: `yes` or `no`, `no` by default. With `yes`, new cards get `skip focused tests` ticked. To have new cards skip every test, set both `workflow.skip-focused-tests` and `workflow.skip-full-test-suite-and-kankan-verify` to `yes`.

`kankan init` asks about `skip focused tests` where it asked about `skip all tests`. Its explanation before the next item becomes:

> With the next item ticked, cards never run the full suite, only focused tests unless you skip those too: use `kankan release` to run the full suite before their work reaches `main`.

`main` stands for the project's user branch.

## 3. Cards and settings of earlier versions

`skip focused tests` is the new name of `skip all tests`, and the former name is read as the new one, as for the option renamed earlier ([renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks)). It therefore skips only the focused tests: a card or a project that used it alone to skip every test now runs the full suite, until `skip full test suite and kankan verify` is ticked too.

**Cards.** A `skip all tests` box already on a card counts as `skip focused tests`, ticked or not, while the card lacks the new item. When the card is normalized again, `skip focused tests` is added with the tick the former box has at that moment. The former box stays on the card and no longer has any effect. `skip full test suite and kankan verify` never depends on the former box.

**Settings.** In each settings file, the key `workflow.skip-all-tests` counts as `workflow.skip-focused-tests` when the file does not set the new key. `kankan doctor` and `kankan status` report the former key with its line and ask to rename it. kankan does not change the line itself.

## 4. Acceptance tests

1. A card newly normalized has `skip focused tests` between `skip review phase` and `skip full test suite and kankan verify`, unticked, and no `skip all tests`. With `workflow.skip-focused-tests=yes` it is ticked and the other test item is not.
2. A source card with only `skip focused tests` ticked, in a project with a test command: the implementer's task asks for the full suite, the reviewer's for no tests, and the integrator's for no tests with verification required. The merge's `Kankan-Tested` names the verified commit. The instructions of the implementer exclude focused runs, except to repair a failed full run or verification, or to judge load after a full run.
3. The same card in a project without a test command: the integrator's task asks for the full suite, without verification, and `Kankan-Tested` names the commit it tested.
4. A source card with both items ticked: every phase's task asks for no tests, no verification is required, and the merge has `Kankan-Tested: skipped-all`.
5. A source card with only `skip full test suite and kankan verify` ticked behaves as before: focused tests in every phase, and `Kankan-Tested: skipped-full-suite`.
6. A documentation-only card with any combination of the two items needs no tests, and its merge has `Kankan-Tested: docs-only`. A merge that changes no file needs none either and has `no-changes`.
7. The user ticks `skip focused tests` while the integrator of a full-suite card works: the integrator goes on and the card is merged, without being asked to read its task again. On a card with `skip full test suite and kankan verify` ticked, the same tick makes kankan ask for it before the merge.
8. A card of an earlier version has `skip all tests` ticked, `skip full test suite and kankan verify` unticked and no new item: it behaves as the card of test 2 or 3. With both boxes ticked it behaves as the card of test 4. After it is normalized again it has `skip focused tests` ticked, and the tick of its `skip full test suite and kankan verify` is unchanged. A change of the former box while kankan normalizes the card counts until the new item is added. Unticking `skip focused tests` then makes the reviewer's task ask for focused tests when the card runs the full suite, although `skip all tests` is still ticked.
9. A card of an earlier version has `skip all tests` unticked and lacks the new item, in a project with `workflow.skip-focused-tests=yes`: the reviewer's task asks for focused tests.
10. `config.properties` has `workflow.skip-all-tests=yes` and no other key of the two test items: new cards get `skip focused tests` ticked and `skip full test suite and kankan verify` unticked, and `kankan doctor` and `kankan status` ask to rename the key to `workflow.skip-focused-tests`. With `workflow.skip-focused-tests=no` added to the same file, or `workflow.skip-all-tests=no` in `config.local.properties`, new cards get neither ticked.
11. `kankan init` asks about `skip focused tests`, then shows the explanation of [§2](#2-the-workflow-default) and asks about `skip full test suite and kankan verify`. It does not ask about `skip all tests`. With only `workflow.skip-all-tests=yes` in `config.properties`, the first question offers yes and the second no.
12. The instructions of the team review say that the teammates run no tests when the card skips focused tests, whether its own box or the workflow default says so, and with the suite warden on or off.

## 5. Out of scope

- An item that skips only the full suite and keeps kankan's verification, or the reverse.
- Renaming boxes on existing cards, or rewriting the former key in the settings files.
- The card that `kankan release` creates when the suite fails: it always has `skip full test suite and kankan verify` ticked and otherwise follows the workflow defaults, so with `workflow.skip-focused-tests=yes` its agents run no tests beyond the failing ones its description names.
