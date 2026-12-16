# kankan.tune

This folder customizes kankan for this repository. Commit it with the rest of the repository.

- `config.properties`: the repository's workflow defaults and settings, committed.
- `config.local.properties`: the settings of this clone only. Git ignores it (see `.gitignore`), and what it sets wins over `config.properties`.
- `agents.json`: optional, the project's override of the harness adapters.
- `skills-override/<skill>/SKILL.md` replaces the default skill of that name entirely.
- `skills-extend/<skill>/SKILL.md` is appended to the skill of that name (the default, or the override when both exist), after a separating line naming its origin.

Only folders named after a kankan skill count: `kankan-workflow`, `kankan-analysis`, `kankan-implementation`, `kankan-review`, `kankan-integration`, `kankan-teamreview` and `kankan-partners`. `readme.md` files are never part of a skill.

kankan reads this folder from the working tree of the main checkout, so an edit you save applies from the next task or poll, without being committed.
