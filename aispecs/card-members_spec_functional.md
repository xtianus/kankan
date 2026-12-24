# Card members only when asked for — functional specification (not implemented)

kankan stops adding people to the members of the cards it works on, unless the user turns that on. Questions, errors and blocks still reach the user, through a mention in the comment.

Changes [workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications), test 23 of [workflow F§15](workflow_spec_functional.md#15-acceptance-tests), [agents F§8](workflowagents_spec_functional.md#8-logged-out-agents-the-login-card) and [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization). [Agents F§10](workflowagents_spec_functional.md#10-alerts) (the `Alerts` card) stays as it is.

In this document, **card members** are the people Trello shows on a card, and **board members** are the people invited to the board. kankan's own account never counts as either.

## 1. Problem

kankan adds the board's admins and normal members to every card that never had card members, at the moments listed in [workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications). Trello then notifies all of them of every comment on the card, including routine ones such as claims, moves, agents' notes and review reports. On a busy board these hide the few comments that need an answer.

## 2. The setting

A new setting of `kankan.tune`, `add_card_members`, says whether kankan adds card members. It is `no` by default, and `yes` turns it on, as for the other on/off settings of these files. It belongs to the repository's customization, and a clone can override it in its local file ([operations F§2.5](workflowops_spec_functional.md#25-workflow-customization)). Like the other settings, it can be edited at any time, also while agents run, and any other value (also `true` or `false`) is reported by `kankan status` and `kankan doctor` and counts as `no`.

| | `no` (default) | `yes` |
|---|---|---|
| Cards in the workflow lists | kankan adds nobody | card members added as in workflow F§14.1 |
| The `Alerts` card | card members added as in workflow F§14.1 | the same |
| The other cards of the `kankan` list (setting cards, `Instructions`, `Login`, control cards) | kankan adds nobody | card members added as in workflow F§14.1 |

With either value:

- card members the user adds are kept, and kankan never removes anyone from a card;
- a card whose card members were all removed never gets any back from kankan, and its comments mention nobody.

**Changing the setting.** Turning it off leaves the card members already on the cards, also those kankan added: Trello goes on notifying them until the user removes them. Turning it on adds nobody at once to the cards in the workflow lists: each gets them when an instance next takes it, or at another moment of workflow F§14.1 if that comes first. The cards of the `kankan` list that never had card members get them shortly after the change.

**Updating kankan.** A project that does not set the value gets the new default: from then on kankan adds nobody to its cards, except to the `Alerts` card.

## 3. Who is notified when the setting is off

**Cards with card members** work as today: Trello notifies them of every comment, and kankan mentions nobody.

**Cards that never had card members** get a mention on every notifying comment, and only there: the card's creator, or the board's admins when kankan created the card or its creator is unknown, as in workflow F§14.1. The notifying comments are those listed there: questions of agents, errors, blocks, answers to questions, handoff summaries, files waiting for approval, the comment that a card is normalized, invalid setting cards and invalid headings, and alerts.

Some comments that report a problem have no mention today, which goes unnoticed because the cards have card members. With this feature they too are notifying comments, so on a card that never had card members they carry the mention:

- every comment with which kankan explains an `Error` it puts on a card. Those without a mention today report an agent that did not start or gave no signal, a prompt or comment that could not be delivered, a worktree that prevents resuming a card, a card that cannot be moved, an integration branch that keeps moving, and a question agent that committed;
- the comment `kankan: tests failed (3/3)`, which goes with the move to `Blocked`. The first two failures send the card back to `Implementation` and stay routine;
- the comment that an integration is done locally but could not be pushed;
- on the `Login` card, the comments that a harness is logged out, that it was logged out again right after its login, that its login expires soon, and that a sign-in attempt failed or expired. kankan creates that card, so they mention the board's admins, the only people who can sign in from it. The sign-in link, kankan's immediate replies to a comment and the comments that a harness is logged in mention nobody.

**Routine comments** mention nobody, so on a card without card members they notify nobody: claims, moves, agents' notes, review reports, kankan's replies to something the user just did on the board, and the comments on [dependency waits](dependency-waits_spec_functional.md) and [overlap waits](overlap-wait_spec_functional.md#2-the-comment-on-a-waiting-card). A user who wants to follow a card closely joins it or watches it in Trello.

## 4. Acceptance tests

1. With the setting absent, a card the user created without card members goes through normalization, analysis, implementation, review and integration: it never gets a card member. The comment that it is normalized and the request to approve its specification mention its creator. The claim comments mention nobody.
2. With the setting absent, on another such card in `Implementation`, an agent asks a question, reports an error and blocks the card: each of the three comments mentions the creator.
3. With the setting at `yes`, a card that never had card members gets the board's admins and normal members before kankan's first comment, and no comment mentions anyone.
4. With either value, a card to which the user added one person keeps exactly that person, and no comment mentions anyone.
5. With either value, a card whose card members were all removed gets none back, and no comment mentions anyone.
6. With the setting absent, `kankan init` and `kankan up` create the `kankan` list's cards: `Alerts` has the board's admins and normal members, and the setting cards and `Instructions` have nobody. An `Alerts` card that kankan creates again for a due alert has them too. An `Integration <branch>` card created later has nobody.
7. With the setting absent, two choices ticked at the same level of a harness on a setting card give `Error` and a comment that mentions the board's admins.
8. With the setting absent, a harness is found logged out: the `Login` card has no card members, and its first comment mentions the board's admins. The reply to `login` with the sign-in link mentions nobody. When that attempt expires, the comment that says so mentions the admins.
9. With the setting absent, an agent that does not start gives the card `Error` with a comment that mentions the card's creator. So does the third test failure in a row, which moves the card to `Blocked`. The first failure mentions nobody. A failed push after an integration mentions the creator.
10. Changing the setting to `yes` while kankan runs gives card members to the setting cards that never had any, and to a card in a workflow list at its next assignment. Changing it back to `no` removes nobody, and later cards get nobody.
11. `add_card_members=true` is reported by `kankan doctor` as invalid, and kankan adds nobody.

## 5. Out of scope

- Removing the card members kankan added before the update or before the setting was turned off.
- Choosing which people are added or mentioned, a value per list or per card, and an item in the card's `Workflow` checklist.
- Having kankan or anyone else watch the card in Trello.
- Asking about the setting in `kankan init`.
- Mentions on routine comments.

## 6. Decisions

| Decision | Asked by |
|---|---|
| Adding card members is a setting, `add_card_members`, off by default | the card |
| The `Alerts` card always gets card members | the card |
| Cards that never had card members keep the mention on every notifying comment | the card |
| The other cards of the `kankan` list get nobody while the setting is off, and card members as today while it is on | the analyst's reading of the card, which says both "as it does today" for the setting turned on and that these cards should not get them; to be confirmed with the approval |
| The values are `yes` and `no`, as in the other settings, for the card's `true` and `false` | the analyst; to be confirmed with the approval |
| The `Error` comments, the third test failure, the failed push and the `Login` comments of §3 get the mention they lack today | the analyst, since with the setting off they would notify nobody; to be confirmed with the approval |
