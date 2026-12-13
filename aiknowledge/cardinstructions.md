# Card instructions

- `cardsections` parses the card description into shared text, agent sections and heading problems. `for_instance` selects sections for a phase and type. The targets include all agents, a phase, a harness, a full or partial type, and supported phase-target combinations. [Workflow technical §18](../aispecs/v0.2/workflow_spec_technical.md#18-card-instructions)
- A dispatcher detects invalid headings in phase cards before assignment. `cardsections_feedback` stores its pending actions and label ownership in `card-sections.json`; `sweep` and `drain` schedule and apply the actions against the live card. Only the `Error` label that kankan set for the heading problem is cleared by fixing the description.
- `settings_setup.ensure_instructions_card` builds the `Instructions` card for `init` and `doctor` using the current heading syntax and supported targets. `boardconfig` recognizes it as a control card.
