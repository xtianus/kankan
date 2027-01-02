# `kankan localrelease` and `publicrelease` — technical specification (not implemented)

Implements [public-release F](public-release_spec_functional.md) (F below; T is this file). It amends [release T§2](release_spec_technical.md#2-commands), [release-install T§4](release-install_spec_technical.md#4-kkghrelease) and [T§10](release-install_spec_technical.md#10-tests), and the command table of [ops T](workflowops_spec_technical.md).

## 1. What is renamed and what is not

| Renamed | Kept |
|---|---|
| the command `release` → `localrelease`, in `kankan/cli.py` and in every text that names it | the modules `kankan/release.py`, `releasecard.py` and `releasefind.py`, and the `RELEASE_*` constants of `kankan/messages.py` |
| the reflog message of `_Release.move` in `kankan/release.py` | the setting `release_prepare_command`, the folder and marker of `kankan/release.py`, `<gcd>/kankan/release/`, the ticket kind `release` and the audit event `release`: they are stored in users' projects |
| `deploy/bin/kkghrelease` → `deploy/bin/publicrelease`, with `git mv`, which keeps its mode | `deploy/ghrelease.py`, called by the release workflow |
| `tests/test_kkghrelease.py` → `tests/test_publicrelease.py`, and its keys in `tests/test_acceptance_index.py` | `tests/test_release*.py` |

The description of `release_prepare_command` in `messages.py` names the command, so the comment in `kankan.tune/config.properties` and the configuration reference of the user manual change with it. `tests/test_acceptance_index.py` compares the manual with the settings.

## 2. The former name

**Implements F§1.** `removed_form` in `kankan/cli.py` already answers the removed commands before the arguments are parsed. It gains `release`, answered with `REMOVED_RELEASE` (the text of F§1) whatever follows it, unknown options and `--help` included. The answer is a `usage_error`, is the same outside a project, on a board of another version and for an agent, and leaves nothing of the former command in the parser, in `COMMANDS` or in `SELF_CHECKING_COMMANDS`.

`localrelease` takes the two options and nothing else: the hidden card and `--force` go away, with `RELEASE_NO_CARD`. It takes the place of `release` in `COMMANDS` and, for the reason given in [release T§2](release_spec_technical.md#2-commands), in `SELF_CHECKING_COMMANDS`.

## 3. Choosing the version

**Implements F§2.** All in `deploy/ghrelease.py`. `Release` is prepared in two steps, because the clone is checked before the question and the version after it:

- `Release(root)` does what does not depend on the version: the clone, the remote, the local `main` (kept as `main`), the fetch, the workflow file, `file_version` (`kankan/VERSION` at `main`) and the latest release.
- `choose(version)` checks the number, then sets `version`, `tag`, `commit`, `unpushed` and `notes`; a refused number leaves them as they were. With `file_version`, `commit` is `main`. With another number, it refuses a changed `kankan/VERSION` ([§4](#4-the-version-commit)) and makes the version commit, so the summary, the notes and the count need no special case.

A number that cannot be released raises `WrongVersion`, a subclass of `Refused`. In order: lower than `file_version`; the tag on GitHub or in the clone (`_check_tag`, which takes the number and the tag as arguments); not higher than the latest release. The messages keep the remedies for a tag without a release and for a local tag, and lose the advice to raise `kankan/VERSION`, which step 2 adds where it applies. Every other refusal (Git, GitHub, a changed `kankan/VERSION`) stays a plain `Refused` and ends the command.

`release()` then goes on as follows:

1. It prepares `Release(root)`. Without a terminal and without `yes`, it refuses, naming `publicrelease --yes`.
2. With `yes`, it calls `choose(file_version)`. A `WrongVersion` gets the additional sentence of F§2 on how to choose a higher number.
3. Otherwise it shows the latest release once (`none, this is the first release` without one, as in the summary) and repeats the question until `choose` accepts. The answer is taken without the spaces around it. An empty one is `file_version`. Any other goes through `releases.parse`, which accepts a leading `v`, and `releases.text_of` writes it back without. Text that does not parse is a `WrongVersion`. The end of the input is "nothing was changed".
4. The summary and the `[y/N]` question, as today. With a raised version, the `Version:` line adds the number in `kankan/VERSION`.

## 4. The version commit

**Implements F§2 and F§3.** The commit is made without touching the index, the files or the branch, so declining needs no undoing:

- a temporary index (`GIT_INDEX_FILE` in a temporary folder) is filled with `git read-tree <main>`;
- `git hash-object -w --stdin` stores the version followed by a line break, and `git update-index --cacheinfo 100644,<blob>,kankan/VERSION` puts it in that index;
- `git write-tree`, then `git commit-tree -p <main> -m "Raise kankan/VERSION to <version>"`.

Until the push, no ref names this commit, and Git removes it in time if the maintainer declines. A missing Git identity makes `commit-tree` fail, and the command ends with Git's message before the summary. Like the tag, the commit is not signed: `git commit-tree` ignores `commit.gpgSign`. `run_git` and `git` gain an optional standard input and optional variables, added to the environment of the command.

**Uncommitted version.** `where_checked_out(root, "main")` of `kankan/worktrees.py`, imported from the clone like `kankan.releases`, finds the folder of `main`, if any. There, a non-empty `git status --porcelain -- kankan/VERSION` refuses the new number, naming the folder.

## 5. After the confirmation

**Implements F§3.** `tag_and_push` does not change: it already tags `release.commit` and pushes it to `refs/heads/main` with the tag, atomically. The local `main` has not moved yet, so a refused push has only the tag to remove.

`release()` then runs the steps below. The first two are only for a raised version. Each tells its own failure and returns whether it succeeded, without raising `Refused`, so that the next one always runs.

1. **`update_main(release)`.** When the local `main` contains the commit already, there is nothing to do. When `main` is checked out, `git merge --ff-only <commit>` runs in that folder: it keeps other uncommitted changes and refuses by itself when `main` has another commit. Otherwise, `git update-ref refs/heads/main <commit> <former main>`, which fails if the branch moved.
2. **`request(release)`** runs `kankan merge-request main --remote` in the clone, with its output on the terminal. `--remote` takes the source from `origin`, so the request does not depend on the local `main`. It succeeds with exit status 0. A missing `kankan` (`shutil.which`) is a failure with its own message. The installed `kankan` is used, not the code of the clone, because it is the one that runs the project's agents. `release()` takes the function that runs the command as a parameter, as it does for `api`, so the tests can replace it.
3. **`wait`**, unchanged.

`kankan merge-request` knows no remote but `origin`. When `find_remote` found GitHub under another name, `--remote` is left out of the command, run or printed, and the command does not run if the first step failed, because it would take a `main` without the new commit: it then remains to be done, after the first step.

`release.remaining()` gives the steps not done, in order, from two marks set when each step succeeds. A release without a raised version has none.

| Step not done | Text |
|---|---|
| local `main` | run `git pull --no-rebase --ff <remote> main` in a checkout of `main`. The options make it work also when `main` has another commit, whatever `pull.rebase` and `pull.ff` say |
| merge request | run `kankan merge-request main --remote` in the clone. Repeating it is safe: `merge_request` finds the card of the same commit |

The remaining steps are printed last at every end after the push: published, failed publication, time limit and Ctrl-C. Ctrl-C during any of the three steps gives one message, which says that the command stopped and that GitHub goes on publishing. When it is not known whether GitHub has the tag, `unknown_push`, which becomes a method of `Release`, adds the steps of a raised version, to be done if GitHub has it.

Exit codes: 0 published with nothing remaining; 1 refused, failed, or published with steps remaining; 130 when Ctrl-C ends the command after the push.

The release workflow does not change: the tag's commit is on `main` and its `kankan/VERSION` names the tag.

## 6. Documents

- **Current specifications:** the new names wherever the old ones appear as current behaviour. In `release_spec_functional.md`, §6 and test 20 describe the former name as [§2](#2-the-former-name) does, and decision 1 says that this specification renamed the command. Some lines give the command's name alone, as `release`: [release T§2](release_spec_technical.md#2-commands) (the board gate) and [T§11](release_spec_technical.md#11-changes-to-the-current-specification). In `release-install`, F§2.1 and tests 14–17 and T§4 describe the question and the steps of this file. The headings with a command's name change, and with them the links to their anchors.
- **Manuals:** the user manual's section 6, its command table, its configuration reference and the other mentions, such as the one on the usage reserve. Developer manual §9: the question about the version, what a new number does, and the card that follows.
- **Instructions and knowledge base:** `AGENTS.md`, `aiknowledge/architecture.md`, `aiknowledge/project.md`, `aiknowledge/workflow.md`.
- **Board requirements:** only the command's name in [`kanban_requirements.md`](kanban_requirements.md). No new call to the board: the merge request is made by the existing command.
- Plans already carried out keep the old names.

## 7. Tests

| File | Tests of F§6 |
|---|---|
| `tests/test_cli_entry.py`, `tests/test_admin.py`, `tests/test_board_version.py` | 1, 2: the help; `release` alone, with a card, with its former options, with an unknown one and with `--help`, also outside a project; a held card left as it was |
| `tests/test_release*.py`, `tests/suite_helpers.py`, `tests/test_init.py`, `tests/test_doctor.py`, `tests/test_destroy_*.py` | 1: the existing tests run `localrelease` |
| `tests/test_release_card.py` | 1: the instructions of the fix card name `kankan localrelease` |
| `tests/test_packaging.py` | 3: neither script in the wheel or among the installed commands; in the repository, only `publicrelease` |
| `tests/test_publicrelease.py` | 4–14, with the existing bare repository as GitHub |

In `tests/test_publicrelease.py`, `Run` takes a list of answers, since the version question comes before `[y/N]`, and fails when the list is exhausted, so that a wrong refusal cannot repeat the question forever. It records the calls of the merge request step. The real step is tested with a stand-in `kankan` first in `PATH`, for its arguments and its folder, and with no `kankan` at all. Besides F§6, the tests cover `commit.gpgSign`, a missing Git identity, a remote with another name when `main` cannot be updated, and a push whose outcome is unknown with and without a raised version. The stand-in of `run_git` in `interrupt_git` passes on the new optional arguments. A hook on the remote plays the local commit made during the push (test 12). No test reaches GitHub or a board.

## 8. Accepted limits

- A `main` with a merge in progress in its checkout cannot be updated: it is a step that remains, with Git's message.
- A raised version that equals the one on the agents' branch (F§4).
- The notes of a first release are one fixed line, which does not list the version commit. kankan already has releases.
