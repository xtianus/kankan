# Faster slow tests

## 1. Scope

The six slowest tests of the local suite, each over 20 seconds in a full run, become faster and keep checking what they check today. The user of this feature is whoever runs the suite described in [developer manual §1](../docs/developer-manual.md#1-setup-and-tests): a developer, an agent or the suite warden. The installed kankan does not change. This specification extends the test strategy of [workflow T§21](workflow_spec_technical.md#21-test-strategy) and [release-install T§10](release-install_spec_technical.md#10-tests).

## 2. Why they are slow

Measured on 27 December 2026 at commit `45d2019`, on the 8-core machine of the card. Only the pipx installations are work that the tests need; the rest is waiting or repetition.

| Test | Where the time goes |
|---|---|
| Usage limit with a pending stop (`test_limits.py`) | 1,805 simulated launcher steps, each a full step, to let 30 simulated minutes pass |
| The two tests with the real pipx (`test_install_script.py`) | five installations in all; in each test pipx also creates its shared libraries (3 s), and each installation compiles kankan twice |
| Card from Analysis to Done (`test_e2e.py`) and question card (`test_qa_e2e.py`) | waiting for the next cycle of the dispatcher (5 s apart), for a pause of `kankan init` meant for the real Trello (3 s) and, in the question test, for kankan's own limit of requests to Trello, which the fake server does not need; and starting the status line command, which these tests do not check |
| Ten `kankan up` at once (`test_up.py`) | the test asks for a cycle every 2 seconds, which is below the minimum of 5, so kankan uses the default of 20. An `up` that begins to wait just after a cycle waits 20 seconds for the next |

The last row corrects the card: the test is not slow because the machine is loaded. A loaded machine only makes the long wait more likely, and it also happened on a quiet one.

## 3. What changes for who runs the suite

- The six tests take the times of §5. The command that runs the suite, its options and its markers stay the same.
- The two tests with the real pipx become four, with one real installation each: a first installation, a replacement of an installed version by hand, an update to the latest release, and an update to an older release named by the user. A failure therefore names the case that broke.
- The other tests that use the same preparation as the two card tests (`test_suite_e2e.py`) also become faster as a side effect. Their checks stay the same and no time is required of them.

## 4. What the tests keep checking

Every check that a test makes today stays, with the differences stated for the pipx tests and the card tests.

- **Usage limit:** everything up to the stop is unchanged. For the stop, the test checks more than today: no comment before the 30 minutes, exactly one comment when they have passed, and no second one afterwards. Time still passes in simulated steps, but in long ones until shortly before the 30 minutes.
- **Real pipx:** every test runs the real script and the real pipx with a wheel built from the checkout, and checks the version that answers afterwards and that nothing of the previous version is left aside. The replacement by hand installs the same version again, as today, and also checks that the previous files are gone. The update to the latest release shows `98.0.1 is installed`, and a second one, asked to the kankan that the real pipx has just installed, `already installed`. The update to an older release reports both versions.
- **Card tests:** the same journeys with real dispatcher, launchers, tmux and commands, and the same final checks. In the kankan processes that these tests start, the waits of §2 are shortened, as the suite already does in its own process. **Difference:** the fake agent does not run the status line command. Its own tests and other tests with a real launcher (`test_launcher_process.py`, `test_login_e2e.py`) still run it.
- **Ten `kankan up` at once:** unchanged; the test uses a cycle that kankan accepts.

### 4.1 Decision to approve: one installation per pipx test

Today one test installs, updates and goes back in sequence, and the other installs twice. With one installation per test, the previous version of the three replacing tests is laid out by the test, with its environment and its command link, instead of being installed by pipx.

- **What is lost:** no test replaces an installation that pipx or `kankan update` made.
- **Why it is acceptable:** the installation script moves the previous environment away before it calls pipx, so pipx meets only the command link. The test of the first installation checks that the real pipx still produces what the other tests lay out, so a change of pipx makes it fail.
- **Alternative:** keep two tests with two installations each, which loses almost nothing. By estimate, not measured, they would take about 9 seconds each on their own instead of the 5 to 6 of the trial (§5), and 30 to 35 in a full run instead of 11 to 28. The four tests as implemented take 7.6 to 10 seconds, so this estimate is probably too low as well.

## 5. Acceptance criteria

The time of a test in a full run depends on what else runs at that moment: with all cores busy, the same test takes two to five times its own time, and an unchanged test can vary by 40% between two runs. The main criterion is therefore the test's own time: only the tests of this table run, all at once, each in its own worker, with nothing else busy on the machine of §2. Times include setup and cleanup, and the median of three runs counts.

1. Own times:

   | Test | Today, own time | Today, full run | Own time at most | Own time seen in a trial | Own time after the implementation |
   |---|---|---|---|---|---|
   | Usage limit with a pending stop | 29 s | 91 s | 5 s | 2 s | 3.4 s |
   | First installation; replacement by hand | 18 s, one test | 43 s, one test | 10 s each | 5 and 6 s | 7.6 and 9.0 s |
   | Update to the latest; update to an older release | 25 s, one test | 64 s, one test | 10 s each | 6 s | 10.0 and 9.3 s |
   | Card from Analysis to Done | 25 s | 30 s | 16 s | 13 s | 14.6 s |
   | Question card | 19 s | 24 s | 16 s | 13 s | 14.0 s |
   | Ten `kankan up` at once | 3 to 22 s | 24 s | 12 s | 7 s | 8.2 s |

   The last column holds the medians of 28 December 2026, measured as this section prescribes and recorded in commit `563ca1e`, before the small corrections of the reviews. The trial ran four tests at a time, so its times are lower. [T§6](slow-tests_spec_technical.md#6-verification) has the details.

2. The test of the ten `kankan up`, run 20 times in a row on its own, never takes more than 12 seconds.
3. In one full run with the documented command and nothing else busy on the machine, all tests pass, none of the tests of the table takes more than 35 seconds, and together they take less than 200 (276 today).
4. The tests of the table and those of `test_suite_e2e.py` pass in five consecutive runs with 16 workers.
5. Each of these faults, introduced on purpose, makes a test fail: a pending stop reported after 20 minutes; one reported twice; a previous version whose files stay; a leftover of the previous version; an older release that is not installed; two dispatchers started by the ten `kankan up`.

**Not promised:** that each test stays under 20 seconds in a full run. In a trial with all cores busy, the usage limit test went from 80 to 13 seconds and the ten `kankan up` from 24 to 9, but the card tests took 20 to 25 seconds (from 28 and 35) and the pipx tests 11 to 28 (from 37 and 57). Going further would mean replacing the real pipx or the real processes, which is what these tests are for.

## 6. Out of scope

- The live Trello tests, and tests that take less than 20 seconds today.
- The number of parallel workers and the order in which tests start. Starting the slow tests in waves was tried: it did not shorten the run.
- Making kankan itself start or poll faster.
