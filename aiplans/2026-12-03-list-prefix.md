# Managed list prefix implementation plan

[Trello card](https://trello.com/c/v2gya7J7/41-kk-prefix-on-lists)

kankan gives each list it manages the `list_prefix` configured in `config.json`, defaulting to `kk: `. Keep the current list titles as suffixes, including capitalization and custom names. Workflow identity remains the configured Trello ID.

- [x] Update the fake-board tests to cover the default prefix, adopting a legacy list, changing the prefix on a bound board, and retrying after one rename succeeds. Check that card locations and unrelated lists stay as they were.
- [x] Add the string setting and use the same name lookup for `init`, settings setup, Q&A repair, and seat provisioning. Prefer the configured spelling, then the previously applied spelling and the legacy bare name. Keep the existing adoption prompts and list positions.
- [x] Apply the prefix to configured workflow and settings list IDs in `init` and `doctor`. Save the source and target names and the title suffix before a batch rename so retries can resume safely, including when two prefixes overlap or the user corrects a rejected prefix. Have `doctor --no-fix` report pending work without writes.
- [x] Document the setting and the Trello rename operation. Update the version and run mypy and the full test suite.

After verification, commit the work on the assigned branch and report completion with `kankan done --json`.
