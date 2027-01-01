# Skip focused tests — functional specification (not implemented)

The `Workflow` item `skip all tests` becomes `skip focused tests`. Each of the two test items then skips its own kind of tests, and a card skips every test when both are ticked. The technical side is in the [technical specification](skip-focused-tests_spec_technical.md).

Changes [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees) and [workflow F§15](workflow_spec_functional.md#15-acceptance-tests) test 43, [test-runs F§2–§3](test-runs_spec_functional.md#2-tests-in-each-phase), [suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket) (team review), [ops F§2.1](workflowops_spec_functional.md#21-kankan-init) and [ops F§2.5](workflowops_spec_functional.md#25-workflow-customization) (the workflow default), [release F§2](release_spec_functional.md#2-full-suite-only-at-release) (the explanation of `kankan init`) and, for the former box only, [renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks).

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
- after a full run or kankan's verification fails, the implementer can still run the failing tests and those it needs to find the cause and check the fix, without the rest of the suite. These runs are part of repairing that failure.

**A change during integration.** kankan asks the integrator to read its task again when a tick changes the tests it must run or whether kankan must verify, for example `skip focused tests` ticked on a card that already skips the full suite. Ticking or unticking `skip focused tests` on a card that runs the full suite changes neither, so the integration goes on.

Everything else stays as it is. Documentation-only changes and merges that change no file need no tests, whatever the items say. A card instruction can ask an agent for more tests. On a source change, the merge records `Kankan-Tested: skipped-all` when both items are ticked, `skipped-full-suite` when only the second is, and the tested commit when the full suite ran.

## 2. The workflow default

The setting `workflow.skip-all-tests` becomes `workflow.skip-focused-tests`: `yes` or `no`, `no` by default. With `yes`, new cards get `skip focused tests` ticked. To have new cards skip every test, set both `workflow.skip-focused-tests` and `workflow.skip-full-test-suite-and-kankan-verify` to `yes`.

`kankan init` asks about `skip focused tests` where it asked about `skip all tests`. Its explanation before the next item becomes:

> With the next item ticked, cards never run the full suite, only focused tests unless you skip those too: use `kankan release` to run the full suite before their work reaches `main`.

`main` stands for the project's user branch.

## 3. Cards and settings of earlier versions

What the user already chose with the former name keeps its effect until the user changes it.

**Cards.** kankan does not rename or remove a `skip all tests` box already on a card, and no longer adds it.

- **Ticked**, it still skips every test, as if both items were ticked, until the user unticks it. This holds also when the card has the new item, for example after it returns to `Normalization`.
- **On `Reset card`**, it is unticked, like every box without a workflow default ([normalization-reset F§3](normalization-reset_spec_functional.md)), and the two items take their defaults.
- **Unticked**, it counts as an unticked `skip focused tests` on a card that lacks the new item, and has no effect on a card that has it.

When such a card is normalized again, `skip focused tests` is added with the tick of the former box. `skip full test suite and kankan verify`, when the card lacks it, is added ticked if the former box is ticked, and otherwise with its default.

**Settings.** The key `workflow.skip-all-tests` is still read. As for every key, `config.local.properties` wins over `config.properties`: when both set the former key, only the local value counts.

- `yes` counts as `yes` for both `workflow.skip-focused-tests` and `workflow.skip-full-test-suite-and-kankan-verify`, in the file where it is written;
- `no` counts as `no` for `workflow.skip-focused-tests` only, in the file where it is written;
- a new key set in the same file wins over what the former one says for it;
- another value is invalid: it is reported, and the default of `workflow.skip-focused-tests` applies.

`kankan init` offers as default answers the values that result from these rules in `config.properties`.

While a file has the former key, `kankan doctor` and `kankan status` report it with its line, name the two keys that replace it and ask to set them and delete the line. kankan does not change the line itself.

## 4. Acceptance tests

1. A card newly normalized has `skip focused tests` between `skip review phase` and `skip full test suite and kankan verify`, unticked, and no `skip all tests`. With `workflow.skip-focused-tests=yes` it is ticked and the other test item is not.
2. A source card with only `skip focused tests` ticked, in a project with a test command: the implementer's task asks for the full suite, the reviewer's for no tests, and the integrator's for no tests with verification required. The merge's `Kankan-Tested` names the verified commit. The instructions of the implementer exclude focused runs, except to repair a failed full run or verification.
3. The same card in a project without a test command: the integrator's task asks for the full suite, without verification, and `Kankan-Tested` names the commit it tested.
4. A source card with both items ticked: every phase's task asks for no tests, no verification is required, and the merge has `Kankan-Tested: skipped-all`.
5. A source card with only `skip full test suite and kankan verify` ticked behaves as before: focused tests in every phase, and `Kankan-Tested: skipped-full-suite`.
6. A documentation-only card with any combination of the two items needs no tests, and its merge has `Kankan-Tested: docs-only`. A merge that changes no file needs none either and has `no-changes`.
7. The user ticks `skip focused tests` while the integrator of a full-suite card works: the integrator goes on and the card is merged, without being asked to read its task again. On a card with `skip full test suite and kankan verify` ticked, the same tick makes kankan ask for it before the merge.
8. A card of an earlier version has `skip all tests` ticked and `skip full test suite and kankan verify` unticked: its agents run no tests, kankan does not verify it and its merge has `Kankan-Tested: skipped-all`. After the card is normalized again it has `skip focused tests` ticked, and still no test runs. When the user unticks `skip all tests`, the card runs the full suite and no focused tests, as its two other boxes say.
9. A card of an earlier version has `skip all tests` unticked and lacks the new item, in a project with `workflow.skip-focused-tests=yes`: the reviewer's task asks for focused tests.
10. `config.properties` has `workflow.skip-all-tests=yes` and neither new key: new cards get both items ticked, and `kankan doctor` and `kankan status` name the two keys to set. With `workflow.skip-full-test-suite-and-kankan-verify=no` added to the same file, new cards get only `skip focused tests` ticked. With `workflow.skip-all-tests=no` in `config.local.properties` and `workflow.skip-full-test-suite-and-kankan-verify=yes` in `config.properties`, new cards get only the latter item ticked. With `workflow.skip-all-tests=yes` in `config.properties` and `no` in `config.local.properties`, new cards get neither.
11. `kankan init` asks about `skip focused tests`, then shows the explanation of [§2](#2-the-workflow-default) and asks about `skip full test suite and kankan verify`. It does not ask about `skip all tests`. With `workflow.skip-all-tests=yes` in `config.properties`, both questions offer yes.
12. The instructions of the team review say that the teammates run no tests when the card skips focused tests, whether its own box or the workflow default says so, and with the suite warden on or off.

## 5. Out of scope

- An item that skips only the full suite and keeps kankan's verification, or the reverse.
- Renaming boxes on existing cards, or rewriting the former key in the settings files.
- The card that `kankan release` creates when the suite fails: it always has `skip full test suite and kankan verify` ticked and otherwise follows the workflow defaults, so with `workflow.skip-focused-tests=yes` its agents run no tests beyond the failing ones its description names.
