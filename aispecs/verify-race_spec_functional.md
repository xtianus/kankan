# Suite warden tests that depend on timing — functional specification (not implemented)

The automated tests of the [suite warden](suitewarden_spec_functional.md) sometimes fail although kankan works as specified. This feature makes their result independent of how fast the machine is. The reader it concerns is whoever runs kankan's own tests: a developer, an agent, or kankan verifying a card of this repository. Users of kankan in other projects see no difference.

How the tests achieve it is in the [technical specification](verify-race_spec_technical.md).

## 1. What happens today

On a busy machine, tests of kankan's verification fail now and then with `KeyError: 'waiting'` or a similar error, and pass when they are run again. The first report was `test_ended_without_result_submits_a_new_one[crashed]`, in a full run.

These tests ask kankan to verify a commit and expect the answer "the run is not over: wait for it". They use a run that ends almost at once, so on a busy machine it can be over before kankan begins to wait. kankan then gives the result directly, which is correct and which the tests do not expect.

## 2. What changes

1. A test that needs a run that is not over keeps it going until the test itself lets it end. How fast the machine is no longer decides the result, and nothing is left to a chosen duration or to a repeated attempt. This holds for every test of the suite warden, not only for those of the verification: one test of two agents asking at the same time has the same weakness.
2. Every test keeps checking what it checks today, as strictly.
3. The other order has a test of its own ([§3](#3-the-behaviour-of-kankan-verify-unchanged), second row).

## 3. The behaviour of `kankan verify` (unchanged)

With the suite warden on, `kankan verify` starts a full test run when the commit has no usable one ([suite warden F§5](suitewarden_spec_functional.md#5-waiting-for-the-result)). Its answer depends on the run:

| The run, when kankan begins to wait for it | Answer of `kankan verify` |
|---|---|
| is not over | the agent has to wait; the outcome comes from a later `kankan verify` |
| has passed in the meantime | the pass is recorded by the same command: the answer is that of a pass, it does not ask the agent to wait, and the commit can be integrated |

Both answers are correct. This feature changes neither.

## 4. Acceptance tests

1. The tests of kankan's verification pass every time when they are run repeatedly, alone and while the machine is busy with other tests.
2. When kankan is made to pause for a few seconds between starting a run and beginning to wait for it, so that a short run is over by then, the suite warden tests still pass: the runs they need are still going after the pause. Without the held runs, nine of them fail.
3. A run that ends before kankan begins to wait for it: one `kankan verify` records the pass and does not ask the agent to wait. The pass counts once: another `kankan verify` would run the tests again.
4. A first verification asks the agent to wait. After its run has passed, the next one records the pass, and a further one starts a new run and asks to wait again.
5. A verification whose earlier run was not executed, was stopped, was cancelled or crashed starts a new run and asks to wait.
6. While the run of a verification is not over, `kankan integrate` refuses and the card stays in `Integration`.
7. Two agents that ask for a full run at the same time, in one project or in two, run one after the other, and the second is told that it is second.
8. The full test suite passes.

## 5. Out of scope

- Any change of kankan itself: its commands, answers, messages and version stay as they are.
- Tests that fail on a busy machine for another reason, such as a time limit that is too short.
