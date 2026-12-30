# Version 0.3 — functional specification

Applies [operations F§9.2](workflowops_spec_functional.md#92-version) to a new minor version and corrects the texts that still name version 0.2.

## 1. The new version

kankan's version becomes `0.3.0`, in the three-part form of every earlier version (`0.1.106` was followed by `0.2.0`). Later changes continue with `0.3.1`, `0.3.2` and so on. `kankan --version` prints `kankan 0.3.0`, and every other place where the updated kankan shows its own version, such as the footer of the alerts, shows the same number. Where kankan names the version of an agent or dispatcher still running from before the update, as `kankan doctor` does, it keeps showing that older version.

The new number marks the state kankan has reached. It brings no new feature and removes none. The board version stays 2: a board used with version 0.2 works unchanged, without `kankan migrate`, and kankan is updated in the usual way.

## 2. Texts that name version 0.2

These texts must stay correct under this version and the following ones:

| Where | Text today | New text |
|---|---|---|
| the description in `kankan --help` | ``kankan v0.2, the phase workflow.`` | ``kankan 0.3.0, the phase workflow.``, always with the installed version |
| `kankan stop` on a version-1 board | ``the board is of version 1: run `kankan migrate`, then `kankan up` to start the agents of version 0.2`` | ``the board is of version 1: run `kankan migrate`, then `kankan up` to start the agents`` |
| the remedy of `kankan doctor` for an invalid adapter | ``fix <files> (version 0.2 keys models by slug: see kankan/adapters_default.json)`` | ``fix <files> (kankan keys models by slug: see kankan/adapters_default.json)`` |
| the opening comment of the default adapters file, to which that remedy sends the user | ``Default adapters of version 0.2.`` | ``Default adapters.`` |

## 3. Out of scope

- A Git tag, a release page or a changelog. The user can tag the integrated commit.
- Mentions of version 0.2 in code comments, tests and specifications that say when something was introduced. They stay true.

## 4. Acceptance checks

1. After the update, `kankan --version` prints `kankan 0.3.0`.
2. `kankan --help` describes the program as `kankan 0.3.0, the phase workflow.`
3. `kankan doctor` with an invalid adapter shows the new text of [§2](#2-texts-that-name-version-02), without a kankan version number. Retired: the version-1 board check of `kankan stop` is no longer required (see [v1-board-tests F§3](v1-board-tests_spec_functional.md#3-changes-to-existing-acceptance-tests)).
4. A project set up with version 0.2 runs after the update without `kankan migrate`.
