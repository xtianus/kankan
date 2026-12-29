# kankan Trello Power-Up — implementation plan

## 1. Document the probe

Use the [functional specification](../aispecs/trello-power-up_spec_functional.md) and [technical specification](../aispecs/trello-power-up_spec_technical.md) as the acceptance contract. Incorporate the Power-Up guide into [developer manual §10](../docs/developer-manual.md#10-trello-power-up), including GitHub Pages setup, app registration, the probe and how to repeat the board read. Reference the existing `site/power-up/` files published on main. Keep the installed CLI unchanged.

## 2. Record durable knowledge and hand off

Record the confirmed Trello behavior in the project knowledge base and align the board requirements. Remove the superseded standalone guide and example files. Check links and the staged diff. Automatic presence refresh, expiration, concurrent views and board-reader integration are assigned to the [follow-up card](https://trello.com/c/yecoQbdR).

## Affected files

- aiplans/trello-power-up_plan.md
- aiknowledge/trello.md
- aispecs/kanban_requirements.md
- aispecs/trello-power-up_spec_functional.md
- aispecs/trello-power-up_spec_technical.md
- docs/developer-manual.md
- docs/trello-power-up.md (removed)
- docs/examples/** (removed)
