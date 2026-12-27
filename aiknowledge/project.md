# Project: specification, documents, conventions

## Specification and documents

- The implemented specifications live in [`aispecs/`](../aispecs/), with four functional and technical pairs for workflow, agents, skills and operations. A reference names the topic, the file side and section, such as `workflow T§5.1`. The functional side describes what the user observes. Features implemented after the phase workflow keep their own specification files beside the four pairs until the user asks to consolidate them. The earlier v1 functional and technical files, and the per-feature technical files implemented before the phase workflow, are deleted and available in Git history.
- New features get their own functional and technical file pair with locally numbered sections and links to the sections they change. Consolidation is on request. The rules are in [`AGENTS.md`](../AGENTS.md) and outstanding proposals are in [`aispecs/proposals/`](../aispecs/proposals/).
- [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) lists the Kanban API capabilities kankan needs, mapped to the Trello endpoints it uses. It is the reference for anyone writing an adapter for a Trello alternative.
- Implementation plans live in `aiplans/`. The user manual is [`docs/user-manual.md`](../docs/user-manual.md), the developer manual (tests, live Trello test board) is [`docs/developer-manual.md`](../docs/developer-manual.md); observed agent screens and behaviours are in [`docs/adapter-notes.md`](../docs/adapter-notes.md).

## Conventions

- Python code uses 4-space indentation (PEP 8), overriding the global tabs rule.
- Everything is in English: code, comments, specs, plans, user manual and user-facing messages. User-facing texts live in `kankan/messages.py`.
- Runtime code is standard library only, Python ≥ 3.10 (no `datetime.UTC`, `StrEnum`, `tomllib`...).
- `deploy/` holds the installation script, `kkghrelease`, `ghrelease.py` and `check-install.sh`; it is not packaged. Releases are GitHub releases tagged `v<version>`, published by `.github/workflows/release.yml` when the maintainer runs `deploy/bin/kkghrelease` ([developer manual §9](../docs/developer-manual.md#9-releasing)). No one else runs it or pushes tags.

## Rules

- Every commit that adds, changes or removes something kankan requires from the board (a Trello endpoint call, or behaviour of the board product outside the API that kankan relies on, such as how its editor stores what users type) revises [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) in the same commit, so that its capability tables and endpoint mappings match the code.
- Raise [`kankan/VERSION`](../kankan/VERSION) when a change touches the installed program (the `kankan` folder, documentation in it included, such as the agents' skills) or its packaging (`pyproject.toml`): every commit that changes them raises it, or has a later commit built on it that does. Changes only to tests, `deploy`, `kankan.tune` or documents outside the `kankan` folder need no increment. kankan checks this with `kankan.tune/check-version.py`, so reviewers and teammates do not report a missing increment. To check by hand, run `python3 -I kankan.tune/check-version.py <integration branch>`. See [the phase check](../aispecs/branch-check_spec_functional.md#3-the-check-of-this-repository) and [operations functional §9.2](../aispecs/workflowops_spec_functional.md#92-version) (`kankan --version`).
