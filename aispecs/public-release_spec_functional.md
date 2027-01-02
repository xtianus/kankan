# `kankan localrelease` and `publicrelease` — functional specification (not implemented)

The two commands that release get names that say where the work goes: `kankan release` becomes `kankan localrelease`, and `kkghrelease` becomes `publicrelease`. `publicrelease` also asks which version to publish, and when the maintainer chooses a new number it raises the version of kankan and sends it to the agents. The technical side is in the [technical specification](public-release_spec_technical.md).

Changes [release F§3](release_spec_functional.md#3-kankan-release) (the name), [release F§6](release_spec_functional.md#6-kankan-reset) (the answer of the old name), [release-install F§2.1](release-install_spec_functional.md#21-kkghrelease) and its [acceptance tests](release-install_spec_functional.md#7-acceptance-tests) 14–17 (the name, the version and what follows the push), [ops F§9.1](workflowops_spec_functional.md#91-user-commands) (the command table), and every other mention of the two old names in the current specification.

## 1. The names

| Before | After | What it does |
|---|---|---|
| `kankan release` | `kankan localrelease` | runs the full test suite on the agents' branch and moves the user's local branch to the tested commit |
| `deploy/bin/kkghrelease` | `deploy/bin/publicrelease` | publishes a version of kankan on GitHub |

**`kankan localrelease`** behaves as `kankan release` does, with the same options, and takes no card. It is the only name in the help, the messages (those of `kankan init` and `kankan doctor` included), the card created when the suite fails and the manuals. The setting `release_prepare_command` and the folder `release` keep their names, so no project has to change its configuration.

**`kankan release`** releases nothing any more. Whatever follows it, it changes nothing and ends with an error:

> `kankan release` is now `kankan localrelease`. To free a stuck card from its agent, run `kankan reset <card>`.

It is not listed in the help. The second sentence is for those who remember the older `kankan release <card>`.

**`kkghrelease`** no longer exists under that name. Like before, `publicrelease` is run from the kankan repository and is not installed with kankan.

## 2. Choosing the version

`publicrelease` publishes what is committed on the local `main`, as today. After checking the clone, it shows the latest release and asks for the version, proposing the one in `kankan/VERSION` on `main`:

> Latest release: 0.3.100
> Version to release [0.3.106]:

- **Enter, or the same number,** releases the proposed version. No file changes, no commit is added and no merge request is created: everything goes on as today.
- **A higher number** is released with a new commit on `main` that writes it in `kankan/VERSION` ([§3](#3-a-new-version)).
- **A number that cannot be released** is refused with the reason, and the question is asked again. The number must be three numbers separated by dots, not lower than the one in `kankan/VERSION`, higher than the latest release, and without a tag on GitHub or in the clone. A leading `v` is accepted and dropped: `v0.4.0` is `0.4.0` everywhere.

The proposed number can be refused too, for example when it is already released: the maintainer then types a higher one, and no longer has to edit the file first. When its tag is on GitHub without a release, or only in the clone, the reason still gives today's remedy: start the failed publication again from its page, or delete the local tag.

The command then shows the version, the commit, the latest release, the notes and how many commits are still to be pushed, and asks for confirmation (`[y/N]`), as today. With a new number, the summary also says that `kankan/VERSION` will be raised and from which number. The commit shown is then the new one, titled `Raise kankan/VERSION to <version>`, and it is included in the notes and in the count.

Until the maintainer confirms, nothing changes: declining, and Ctrl-C or the end of the input at either question, leave `main`, its files and GitHub as they were and end the command. So does a GitHub that does not answer while a number is checked.

**`--yes`** asks nothing: it releases the version in `kankan/VERSION`. When that number cannot be released, it ends with the same reason and remedy, and says that a higher number can be chosen by raising the file on `main` or by running the command without `--yes`. Without a terminal, `--yes` is required, as today.

## 3. A new version

After the confirmation, with a number different from the one in `kankan/VERSION`, the command:

1. **pushes** the new commit of `main` and the version tag together. Either both reach GitHub or neither does. The tag starts the publication on GitHub, which therefore builds the new version;
2. **updates the local `main`** to the new commit. When `main` is checked out, `kankan/VERSION` changes there too. Other uncommitted changes stay as they are;
3. **runs `kankan merge-request`** in the clone for the `main` just pushed, and shows the link of the card, which brings the new version to the agents. The card follows the usual path of a merge request: on a board with `Normalization`, it waits there until the user removes its `HOLD` label;
4. **waits** for the publication, as today.

Until the card is in `Done`, `main` has a commit that the agents' branch lacks. `kankan localrelease` therefore refuses to release newer work and names `kankan merge-request`, as it does for any commit of the user.

**When `kankan/VERSION` has uncommitted changes** in the folder where `main` is checked out, a new number ends the command before the summary, with nothing changed. The message names the folder and asks to commit or undo them.

**When the push is refused or interrupted** before GitHub has the tag, the local `main`, its files and the tags are as before, no merge request is created, and the command can be repeated. When Ctrl-C comes too late to stop the push, the command goes on, as today. When it cannot find out whether GitHub has the tag, it says so, as today, and adds the two steps that remain if GitHub has it: updating the local `main` and creating the merge request.

**When a step fails after the push,** the command goes on with the others, since GitHub already has the release:

- The local `main` cannot be updated, for example because it got another commit in the meantime. It stays as it is, and the command says why and how to bring in GitHub's `main`. The merge request is created all the same.
- `kankan merge-request` fails, for example because the board cannot be reached. The command shows its error and gives the command to repeat.

After the waiting, whether the release was published or not, the command repeats the steps that remain and ends with an error, so that they are not missed.

**Ctrl-C after the push** ends the command, not the publication. The message says so and names the steps that remain, if any.

## 4. Out of scope

- Giving the version as an argument or with `--yes`: a script raises `kankan/VERSION` on `main` first.
- Releasing a version lower than the one in `kankan/VERSION`.
- Comparing the number with the version on the agents' branch, which may already be at the same number or above, with newer work. The agents' branch then keeps the higher number. When the two are equal, the published version and the agents' branch have the same number and different contents until the next card raises it.
- Removing the `HOLD` label of the merge request's card, or waiting for the card to be done.
- Running `kankan localrelease` or the tests from `publicrelease`.
- Renaming settings, folders and files other than the two commands.
- Changing the texts of cards already on a board that name `kankan release`: the message of [§1](#1-the-names) covers them.

## 5. Decisions

| Decision | Source |
|---|---|
| The names `kankan localrelease` and `publicrelease` | user, on the card |
| `publicrelease` asks for the version, proposing `kankan/VERSION`. A different number updates the file, commits and pushes it, runs `kankan merge-request` and is released | user, on the card |
| `kankan release` stays only as a message that gives the new name, because open cards and notes still use it | analyst, to be confirmed with this specification |
| The new commit and the tag are pushed together, and the merge request follows. In the order of the card (push, merge request, release), a failure in between would leave `main` raised on GitHub without a release | analyst, to be confirmed with this specification |
| The confirmation stays after the question about the version, because a published release cannot be changed | analyst, to be confirmed with this specification |
| A number lower than `kankan/VERSION` is refused: the agents' cards must always raise the version | analyst, to be confirmed with this specification |
| A failed merge request does not stop the release, but the command ends with an error | analyst, to be confirmed with this specification |

## 6. Acceptance tests

1. `kankan localrelease`, with each of its options, does what `kankan release` did. The help lists it and not `kankan release`. Its messages, the card of a failed suite, `kankan init` and `kankan doctor` name `kankan localrelease`.
2. `kankan release`, alone, with a card or with any of its former options, changes nothing, ends with an error and names `kankan localrelease` and `kankan reset`.
3. The repository has `deploy/bin/publicrelease` and no `kkghrelease`. The installed kankan has neither.
4. At the version question, Enter releases the version in `kankan/VERSION`. So does typing the same number. `main` gets no new commit and no merge request is created.
5. A higher number is typed and confirmed: the summary says from which number `kankan/VERSION` is raised and its notes include the new commit. Then GitHub's `main` and the tag are at one new commit that changes only `kankan/VERSION`, the local `main` is there too, `kankan merge-request` ran once for `main`, and the release of that number is published. The same number typed with a leading `v` gives the same result.
6. The same with `main` checked out and another file changed but not committed: `kankan/VERSION` has the new number, and the other change is still there. With another branch checked out, its files do not change.
7. Text that is not a version, a number lower than `kankan/VERSION`, one not higher than the latest release and one whose tag exists are each refused with the reason, and the question comes again. When `kankan/VERSION` is already released, a higher number can be typed and is released. When its tag is on GitHub without a release, the reason names the page from which to start the publication again.
8. Ctrl-C or the end of the input at the question about the version, and a new number followed by `n`, Ctrl-C or the end of the input, change nothing, locally or on GitHub.
9. `kankan/VERSION` has uncommitted changes in the checkout of `main`: a new number ends the command, naming the folder, and nothing changes.
10. The push of a new number is refused: `main`, its files and the tags are as before, no merge request is created, and the command can be repeated. When GitHub cannot be asked after the failed push, the command names the steps that remain if GitHub has the tag.
11. `kankan merge-request` fails, or kankan is not installed: the release is published all the same. The command ends with an error, the address of the release and the command to run. When the publication fails too, the command to run is still named.
12. The local `main` gets a commit during the push: it keeps it, the merge request is created, and the command ends with an error, the address of the release and how to bring in GitHub's `main`.
13. Ctrl-C during the waiting for a new number: the command says that the publication goes on. It names a step that remains only if one failed.
14. `--yes` asks nothing and releases the version in `kankan/VERSION`. When that one is already released, it changes nothing and says what to do. Without a terminal and without `--yes`, nothing changes.
