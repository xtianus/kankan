# Notifications through card members — functional specification

**Companion:** [`notifications_spec_technical.md`](notifications_spec_technical.md) — how kankan implements it. **Main specification:** [`spec_functional.md`](spec_functional.md); this file is consolidated into it only when the user asks.

## 1. Scope

Today kankan notifies people by writing `@username` mentions in its comments ([§14.2](spec_functional.md#142-notifications)): the card's creator, or the board's admins for the cards kankan created. A mention reaches only the people kankan chose, only on the comments kankan chose, and the user cannot opt out of one card.

This feature lets Trello notify instead. Trello notifies a card's **members** about the card's changes (comments, moves, archiving) without any mention. kankan gives the cards it works on members, when they have none, and stops writing mentions on cards that have members. A card's members are the people to notify about it: the user changes that list on Trello, and kankan respects it, including an empty one.

## 2. Terms

- **Members to add:** the board's admins and normal members, except kankan's own account. Board observers are not added.
- **Card without members:** a card whose members, ignoring kankan's own account, are none.
- **Card that has had members:** a card that had at least one member other than kankan's own account at any time, whoever added them (the user, another person, or kankan).

## 3. When kankan adds members

kankan adds the members to add to a card **without members that has never had members**, at these moments:

1. an implementer claims the card from `Backlog` ([§9](spec_functional.md#9-task-choice)), before kankan's "started implementing" comment;
2. an agent of the Q&A pool takes the card to start a conversation ([§22.3.1](spec_functional.md#2231-start)), including a card dragged back into `Q&A`, before the agent's first answer;
3. kankan does not start the card because its agent headings are invalid ([§23.4](spec_functional.md#234-errors)), before the `Error` comment;
4. the card first appears in the `kankan` list: when kankan creates it (setting cards and the `Instructions` card created by `init` or `doctor`, the `Alerts` card of [§30.2](spec_functional.md#302-the-alerts-card)), or when kankan first reads a card the user created in that list or moved into it.

A card that has members keeps them: kankan never adds members to it, never removes any, and never changes its members in any other way. A card that has had members and has none any more (the user removed them all, for example themselves to stop the card's notifications) never gets members from kankan again.

When adding the members fails (Trello unreachable or refusing), kankan goes on as if the card had no members: the work is not delayed, and the next moment of the list above tries again. When only some of them could be added, the card has members: the others are not added later.

## 4. Notifying

Every comment that notifies someone today (`Question`, `Error` and `Blocked`, Q&A answers, handoff summaries, invalid setting cards, invalid agent headings, alerts) is written according to the card's members at that moment:

| The card at the moment of the comment | Comment |
|---|---|
| has members | written without a mention; Trello notifies the card's members |
| is without members and has had members | written without a mention; nobody is notified, as the user chose by removing the members |
| is without members and has never had members (adding them failed, or the card reached a notifying moment by another path, for example moved by the user directly into a seat's list) | written with the mention of [§14.2](spec_functional.md#142-notifications): the card's creator, or the board's admins other than kankan's account when kankan created the card or Trello no longer knows the creator |

If Trello cannot report current or past membership, kankan uses the creator or board-admin fallback for a notifying comment. If it cannot identify a recipient, it still posts the comment.

No other kankan comment carries a mention.

## 5. What the user sees

- **One notification when added.** Each person added to a card receives Trello's own notification that kankan's account added them to the card, once per card.
- **Every comment notifies.** Trello notifies a card's members about every comment by someone else, so kankan's routine comments (for example "started implementing", the notes of agents, "forwarded to the agent") notify the members too, not only `Question`, `Error` and `Blocked`. The labels still tell which cards need the user.
- **Long Q&A answers.** An answer split into several comments ([§22.3.2](spec_functional.md#2232-answer)) notifies the members once per part.
- **Opting out of a card.** A person who does not want a card's notifications removes themselves from its members. When the last member leaves, the card stays silent: kankan neither adds members again nor mentions anyone on it.
- **Choosing who is notified.** A person who creates a card with members (for example only themselves) keeps that choice: kankan adds nobody.
- **Own changes.** Trello never notifies people about their own comments and changes; kankan writes with its own account ([§14.2](spec_functional.md#142-notifications)), so its comments notify every member.

## 6. Agents

Agents see no difference: the agent commands are unchanged, and the comments they cause are written with or without a mention as in [§4](#4-notifying).

## 7. Changes to the initial specification

This feature changes chapters 1–20 of the main specification as follows; the changes are folded into it when this file is consolidated, and they prevail over the text they replace until then.

**§6.2 Credentials.** Replace "so that kankan's mentions notify the user" with "so that Trello notifies the user about kankan's comments ([§14.2](spec_functional.md#142-notifications))".

**§13.2 Signals, table.** In the rows `ask`, `fail`, `answer` and `fail` in a Q&A task, replace "and mention" with "notifying the card's members ([§14.2](spec_functional.md#142-notifications))".

**§14.2 Notifications.** Replace the paragraph with: "kankan acts through its **own Trello account** (the token's owner), invited to the user's boards. Trello notifies a card's members about its comments and changes; kankan gives the cards it works on members when they have none and have never had any: the board's admins and normal members other than its own account ([§3](#3-when-kankan-adds-members)). Comments on a card with members carry no mention. A card whose members were all removed is not notified. A card that never had members gets a mention on every `Question`, `Error` and `Blocked`: the card's creator, or, when kankan's account created the card (or Trello no longer knows the creator), the board's admins other than kankan ([§4](#4-notifying)). Trello never notifies anyone about their own comments, which is why kankan must not use a person's token."

**§18.3 Acceptance tests, test 30.** Replace "`ask`: label and mention" with "`ask`: label, and the card's members notified (a mention only for a card that never had members)".

## 8. Changes to the board settings specification

**§21.2 Board settings, table, row "Invalid value".** Replace "with a mention ([14.2](spec_functional.md#142-notifications))" with "notifying the card's members ([14.2](spec_functional.md#142-notifications))". The same in the row "Card whose name is not a known setting".

**§21.5 Acceptance tests, test 2.** Replace "with one comment and a mention" with "with one comment that notifies the card's members".

## 9. Changes to the questions specification

**§22.3.2 Answer.** Replace "kankan posts the text as a comment and mentions the person behind the card ([14.2](spec_functional.md#142-notifications))" with "kankan posts the text as a comment, which notifies the card's members ([14.2](spec_functional.md#142-notifications))". Replace "only the last one mentions the user, so there is one notification" with "the card's members are notified about each part; a mention, when [§4](#4-notifying) requires one, is only on the last part".

**§22.3.4 Errors and §22.3.5 Handoff to implementation.** Replace "a mention" and "a comment mentioning the user" with a comment notifying the card's members ([14.2](spec_functional.md#142-notifications)).

**§22.8 Acceptance tests.** In test 1, replace "gets an answer as a comment mentioning its creator" with "gets the board's admins and normal members other than kankan as members, and an answer as a comment without mention". In test 4, replace "with a single mention on the last one" with "without mention when the card has members".

## 10. Changes to the card instructions specification

**§23.4 Errors.** Replace "with a mention ([14.2](spec_functional.md#142-notifications))" with "notifying the card's members; a card without members that never had any first gets them ([§3](#3-when-kankan-adds-members))".

## 11. Changes to the alerts specification

Whichever of the two features is implemented second applies this change: the alerts feature, whose chapter ([functional §30](spec_functional.md#30-alerts)) states it.

**§30.1 Scope and §30.3 Alerts, "Comment", item 5.** The `Alerts` card gets members when kankan creates it ([§3](#3-when-kankan-adds-members)); its alert comments notify the card's members and carry the mention of the board's admins other than kankan's account only when the card has never had members. A user who removes themselves from the `Alerts` card stops receiving alerts; when it is archived and kankan creates a new one, the new card gets members again.

**§30.3 Alerts, "Repeats".** "Each repeat mentions the board's admins again" becomes "each repeat notifies the card's members again"; deleting the previous comment still leaves one comment per problem.

## 12. Acceptance tests

1. A card without members claimed from `Backlog` gets the board's admins and normal members other than kankan's account as members, before the "started implementing" comment; observers are not added; a later `ask` comment carries no mention.
2. A card created with one member (the user) and claimed keeps exactly that member; its `Question` comment carries no mention.
3. A card whose members were all removed by the user after the claim gets `Question`, `Error` and `Blocked` comments without mention, and no members from kankan at any later moment, including a review claim and a drag into `Q&A`.
4. A card created in `Q&A` gets members when a pool agent takes it; its answers carry no mention, also when split into several parts.
5. A card with invalid agent headings and no members gets members before its `Error` comment; the comment carries no mention.
6. `kankan init` creates the setting cards and the `Instructions` card with members; a setting card the user creates in the `kankan` list gets members when kankan first reads it; an invalid value comment on it carries no mention.
7. With the request that adds members failing, the claim goes on, and the next `Question` on that card mentions the card's creator as today; the next moment of [§3](#3-when-kankan-adds-members) adds the members.
8. A card moved by the user directly into a seat's list, never having had members, gets a mention of its creator with its first notifying comment.
9. No kankan comment on a card with members, or on a card that has had members, mentions anyone.

## 13. Out of scope

- Removing members from cards, for example when a card reaches `Done`.
- Adding people who join the board after a card got its members.
- Choosing which board members to add (a setting or a list of people); the user edits each card's members on Trello.
- Adding members to cards kankan never works on (cards in `Done`, in other lists, or archived).
- Making Trello notify less: which changes notify a card's members is Trello's choice, configured by each person in Trello.
