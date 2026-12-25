# kankan

kankan coordinates Claude Code and Codex CLI agents through a Trello board. Write a task as a card and let the agents analyse, implement, review and integrate it. Order the work on the board, approve the specifications and plan, and answer questions in the card's comments.

## Install

On Linux, with Python, Git, tmux and pipx ([requirements](docs/user-manual.md#1-requirements)):

```bash
curl -fsSL https://github.com/xtianus/kankan/releases/latest/download/install.sh | bash
```

Update later with `kankan update`.

## How it works

1. **Prepare the card.** Start in `Analysis`, or use the optional `Normalization` list to choose the workflow for this card.
2. **Approve the plan.** An analyst attaches the specifications and plan. Approve them with checkboxes or request changes in a comment.
3. **Implement and review.** An implementer makes the change. A reviewer checks it, with a different harness preferred when available.
4. **Integrate.** An integrator synchronizes, verifies and merges the exact tested tip, then moves the card to `Done`. You choose when to merge the integration branch into your own branch.

Add `HOLD` to pause a card. Reply on the card when it has `Answer needed`. Attach another card to make it a dependency. Set model and effort for each phase on the cards in the `kankan` list, and use `integration:<branch>` labels to develop related work on a branch of its own.

## Ask about your code

Add the lowercase `question` label to a card and an implementer answers it from the repository. Continue in the comments, or tick `Question done` to close it. A question can turn into a task after the agent summarizes the conversation.

## Learn more

- [User manual](docs/user-manual.md) for installing, starting and using kankan.
- [Developer manual](docs/developer-manual.md) for testing and releases.
- [Phase workflow specifications](aispecs/workflow_spec_functional.md) for the full behaviour, with links to the agents, skills and operations specifications.

## License

Apache License 2.0, see [LICENSE](LICENSE) and [NOTICE](NOTICE).

Copyright 2026-* Cristian Ghezzi
