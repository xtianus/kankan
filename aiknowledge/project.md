# Project: specification, documents, conventions

## Specification and documents

- The implemented specifications live in [`aispecs/v0.2/`](../aispecs/v0.2/), with four functional and technical pairs for workflow, agents, skills and operations. A reference names the topic, the file side and section, such as `workflow T§5.1`. The functional side describes what the user observes. Earlier root-level functional files are available in Git history. The legacy technical files explain v1 and the requirements migration has to preserve.
- New features get their own functional and technical file pair with locally numbered sections and links to the sections they change. Consolidation is on request. The rules are in [`AGENTS.md`](../AGENTS.md) and outstanding proposals are in [`aispecs/proposals/`](../aispecs/proposals/).
- [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) lists the Kanban API capabilities kankan needs, mapped to the Trello endpoints it uses. It is the reference for anyone writing an adapter for a Trello alternative.
- Implementation plans live in `aiplans/`. The user manual is [`docs/user-manual.md`](../docs/user-manual.md), the developer manual (tests, live Trello test board) is [`docs/developer-manual.md`](../docs/developer-manual.md); observed agent screens and behaviours are in [`docs/adapter-notes.md`](../docs/adapter-notes.md).

## Conventions

- Python code uses 4-space indentation (PEP 8), overriding the global tabs rule.
- Everything is in English: code, comments, specs, plans, user manual and user-facing messages. User-facing texts live in `kankan/messages.py`.
- Runtime code is standard library only, Python ≥ 3.10 (no `datetime.UTC`, `StrEnum`, `tomllib`...).

## Rules

- Every commit that adds, changes or removes something kankan requires from the board (a Trello endpoint call, or behaviour of the board product outside the API that kankan relies on, such as how its editor stores what users type) revises [`aispecs/kanban_requirements.md`](../aispecs/kanban_requirements.md) in the same commit, so that its capability tables and endpoint mappings match the code.
- [`kankan/VERSION`](../kankan/VERSION) is incremented in each commit that changes the installed program or its packaging ([operations functional §9.2](../aispecs/v0.2/workflowops_spec_functional.md#92-version)).
