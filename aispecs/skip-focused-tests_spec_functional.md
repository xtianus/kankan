# Skip focused tests — functional specification (not implemented)

The `Workflow` item `skip all tests` becomes `skip focused tests`. Each of the two test items then skips its own kind of tests, and a card skips every test when both are ticked. The technical side is in the [technical specification](skip-focused-tests_spec_technical.md).

Changes [workflow F§4.3](workflow_spec_functional.md#43-card-checklists), [workflow F§9.1](workflow_spec_functional.md#91-steps-and-guarantees), [test-runs F§2](test-runs_spec_functional.md#2-tests-in-each-phase), [suite warden F§2](suitewarden_spec_functional.md#2-which-test-runs-take-a-ticket) (team review), [release F§2](release_spec_functional.md#2-full-suite-only-at-release) (the explanation of `kankan init`) and, for the former box only, [renormalize F§3](renormalize_spec_functional.md#3-boxes-and-ticks).

## 1. The two test items

- **`skip focused tests`** takes the place of `skip all tests`, in the same position of the `Workflow` checklist. Ticked, the agents make no focused test runs: the tests of what the card changes and of what depends on it.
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

- the teammates of a team review run no tests;
- when a full run fails, the implementer can still run the failing tests, and the tests needed to find the cause, on their own. These runs belong to the full run that failed.

Everything else stays as it is. Documentation-only changes and merges that change no file need no tests, whatever the items say. A card instruction can ask an agent for more tests. The merge records `Kankan-Tested: skipped-all` when both items are ticked, `skipped-full-suite` when only the second is, and the tested commit when the full suite ran.

## 2. The workflow default

The setting `workflow.skip-all-tests` becomes `workflow.skip-focused-tests`: `yes` or `no`, `no` by default. With `yes`, new cards get `skip focused tests` ticked. To have new cards skip every test, set both `workflow.skip-focused-tests` and `workflow.skip-full-test-suite-and-kankan-verify` to `yes`.

`kankan init` asks about `skip focused tests` where it asked about `skip all tests`. Its explanation before the next item becomes:

> With the next item ticked, cards never run the full suite, only focused tests unless you skip those too: use `kankan release` to run the full suite before their work reaches `main`.

## 3. Cards and settings of earlier versions

What the user already chose keeps its effect: nothing that skipped every test starts running some after the upgrade.

**Cards.** kankan does not rename or remove a `skip all tests` box already on a card, and no longer adds it.

- **Ticked**, it still skips every test, as if both items were ticked, until the user unticks it. This holds also when the card has the new item, for example after it returns to `Normalization`.
- **Unticked**, it counts as an unticked `skip focused tests` on a card that lacks the new item, and has no effect on a card that has it.

When such a card is normalized again, `skip focused tests` is added with the tick of the former box. `skip full test suite and kankan verify`, when the card lacks it, is added ticked if the former box is ticked.

**Settings.** The key `workflow.skip-all-tests` is still read, in the file where it is set:

- `yes` counts as `yes` for both `workflow.skip-focused-tests` and `workflow.skip-full-test-suite-and-kankan-verify`;
- `no` counts as `no` for `workflow.skip-focused-tests` only;
- a new key set in the same file wins over what the former one says for it.

While a file has the former key, `kankan doctor` and `kankan status` report it with its line, name the two keys that replace it and say what to write. kankan does not change the line itself.

## 4. Acceptance tests

1. A card newly normalized has `skip focused tests` between `skip review phase` and `skip full test suite and kankan verify`, unticked, and no `skip all tests`. With `workflow.skip-focused-tests=yes` it is ticked and the other test item is not.
2. A source card with only `skip focused tests` ticked, in a project with a test command: the implementer's task asks for the full suite, the reviewer's for no tests, and the integrator's for no tests with verification required. The merge's `Kankan-Tested` names the verified commit.
3. The same card in a project without a test command: the integrator's task asks for the full suite, without verification.
4. A source card with both items ticked: every phase's task asks for no tests, no verification is required, and the merge has `Kankan-Tested: skipped-all`.
5. A source card with only `skip full test suite and kankan verify` ticked behaves as before: focused tests in every phase, and `Kankan-Tested: skipped-full-suite`.
6. A documentation-only card with any combination of the two items needs no tests, and its merge has `Kankan-Tested: docs-only`.
7. The user ticks `skip focused tests` while the integrator of a full-suite card works: the integrator goes on and the card is merged, without being asked to read its task again.
8. A card of an earlier version has `skip all tests` ticked and `skip full test suite and kankan verify` unticked: its agents run no tests and kankan does not verify it. After the card is normalized again it has `skip focused tests` ticked, and still no test runs. When the user unticks `skip all tests`, the two other items decide.
9. A card of an earlier version has `skip all tests` unticked and lacks the new item, in a project with `workflow.skip-focused-tests=yes`: the reviewer's task asks for focused tests.
10. `config.properties` has `workflow.skip-all-tests=yes` and neither new key: new cards get both items ticked, and `kankan doctor` and `kankan status` name the two keys to set. With `workflow.skip-full-test-suite-and-kankan-verify=no` added to the same file, new cards get only `skip focused tests` ticked. With `workflow.skip-all-tests=no` in `config.local.properties` and `workflow.skip-full-test-suite-and-kankan-verify=yes` in `config.properties`, new cards get only the latter item ticked.
11. `kankan init` asks about `skip focused tests`, then shows the explanation of [§2](#2-the-workflow-default) and asks about `skip full test suite and kankan verify`. It does not ask about `skip all tests`.
12. The instructions of the team review tell an implementer whose card has only `skip focused tests` ticked to have its teammates run no tests.

## 5. Out of scope

- An item that skips only the full suite and keeps kankan's verification, or the reverse.
- Renaming boxes on existing cards, or rewriting the former key in the settings files.
- The card that `kankan release` creates when the suite fails: it follows the project's workflow defaults as before, so with `workflow.skip-focused-tests=yes` its agents are asked for no tests beyond those its description names.
