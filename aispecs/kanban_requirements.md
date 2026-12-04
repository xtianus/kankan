# Kanban backend requirements for kankan

**Status:** v1.5 — Q&A pool: card title update (C11) and the creation time in card IDs (C1)
**Date:** 2026-11-27
**Related:** [`spec_functional.md`](spec_functional.md), [`spec_technical.md`](spec_technical.md)

## 1. Purpose

kankan coordinates AI coding agents through a Kanban board. Its reference backend is Trello, isolated in the `trello` module. This document lists the capabilities that any other Kanban product must expose through its API to replace Trello without changing kankan's workflow. It also maps each capability to the Trello REST endpoint kankan uses today, so an adapter author can see the exact semantics required.

Requirement levels:
- **MUST**: kankan cannot work without it.
- **SHOULD**: kankan works without it, but with a degraded experience or a documented workaround.
- **MAY**: an improvement kankan could use if available.

## 2. General API properties

| ID | Level | Requirement |
|---|---|---|
| G1 | MUST | HTTP/JSON API usable from a headless server with a long-lived, per-user credential (API key + token, personal access token or equivalent). No interactive OAuth on every run. |
| G2 | MUST | Credentials can be scoped to read and write boards, lists, cards, labels and comments. |
| G3 | MUST | Every object (board, list, card, label, comment, member) has a stable, immutable ID that survives renames and moves. |
| G4 | MUST | Successful writes return the updated object, and a subsequent read returns the written state (read-your-writes consistency for the same credential). |
| G5 | MUST | Distinguishable error classes: authentication, not found, validation, rate limiting (with a retry hint such as HTTP 429 and `Retry-After`) and server errors. |
| G6 | MUST | A documented rate limit high enough for the polls of ~10 agents plus bursts of a few dozen requests (Trello: about 100 requests per 10 seconds per token). The agents of a project share their reads ([board reader functional §28.4](spec_functional.md#284-trello-requests)): with the default settings, at most a board read, a board-wide comment read and a settings list read every 20 seconds, plus a card read every 20 seconds per open Q&A conversation, fewer than 10 requests per 10 seconds for ten agents in the worst case. |
| G7 | SHOULD | Writes are idempotent or can carry a client-supplied idempotency key, so a retry after a timeout cannot duplicate a comment or a label. kankan's workaround: read back before retrying and embed an operation marker in comment text. |
| G8 | MAY | Conditional updates (ETag/`If-Match`, a version number or "move only if still in list X"). Trello lacks them; with them, kankan could guarantee that a human's concurrent move is never overwritten (see [spec §14.5](spec_functional.md#145-precedence-of-human-changes)). |
| G9 | MAY | Webhooks or an event stream for card moves, label changes and new comments, to replace polling. |

## 3. Boards

| ID | Level | Capability | Trello endpoint used by kankan |
|---|---|---|---|
| B1 | MUST | Resolve a board from the URL the user pastes (short code or slug) to its stable ID. | `GET /1/boards/{shortLink}` |
| B2 | MUST | Read and update a free-text board description, preserving the content outside kankan's delimited block (removing the block also drops the newlines that separated it, so a description that ended with a newline before the block comes back without it). Used for the board↔registry binding; `kankan destroy` writes the description back without the block, keeping the rest. | read through the nested board read of B3; `PUT /1/boards/{id}` (`desc`) |
| B3 | MUST | Read in **one request** the board description, all lists, all open cards (list ID, position, labels, attachments with their full fields and position, title, description, URL, archived state) and all labels. kankan's board reader shares this read between its processes: launchers accept it as old as their poll setting, and every state-changing step reads live ([board reader technical §28.8](spec_technical.md#288-callers-and-their-freshness)); the full attachment fields let one board read refresh every open card completely. `kankan destroy` relies on its `name`, `desc`, the lists' `closed`, the cards' `idList` and `idLabels` and the labels' `name` (the board name is the phrase the user types), and reads it again during destruction, before deleting the `Resume` labels and before removing the registry block. | `GET /1/boards/{id}?fields=name,desc&lists=all&cards=open&card_attachments=true&card_attachment_fields=id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date&labels=all&labels_limit=1000&...` (nested resources); `checklists=all` for the setting cards ([board settings §21.3](spec_functional.md#213-model-and-effort)) |
| B4 | MUST | Read all lists of a board with ID, name, position and archived state. | part of the B3 read (`lists=all&list_fields=name,closed,pos`); `GET /1/boards/{id}?lists=open` to find a list by name after a create that timed out |
| B5 | MUST | Read all labels defined on a board, more than 50 included. | part of the B3 read (`labels_limit=1000`); `GET /1/boards/{id}/labels?limit=1000[&before=...]` when 1000 labels come back, and to find a label by name after a create that timed out |
| B6 | MUST | Read a board's members with their role (admin, normal, observer). Only comments by board members other than kankan's own account are forwarded to an agent; the admins and normal members (not observers) are the members kankan adds to a card without members (M9); the board's admins are mentioned for cards kankan created that never had members. The alerts read it at most once a day, or after `up`, `start` or `agent`, for the members and mentions of the `Alerts` card ([alerts technical §30.2](spec_technical.md#302-posting)). | `GET /1/boards/{id}/memberships?member=true&member_fields=username` |
| B7 | SHOULD | Read who created a card, to mention that person about it when the card never had members (M3). Without it, kankan mentions the board's admins. | `GET /1/cards/{id}/actions?filter=createCard,copyCard,convertToCardFromCheckItem` (`idMemberCreator`, `memberCreator`) |
| B8 | MAY | Resolve a username to a member. Used only by the live test suite. | `GET /1/members/{username}` |
| B9 | MAY | Create a board with no default lists (name, description) and delete it; list the account's boards (`name`, `shortUrl`) to recover after an uncertain creation; archive a card (`closed=true`) to seed archived cards. Used only by the live `destroy` check, which runs on a disposable board; that test also reads `GET /1/checklists/{id}` and `GET /1/labels/{id}` to see that a deleted card's checklist and a deleted label are gone. | `POST /1/boards` (`name`, `desc`, `defaultLists=false`), `DELETE /1/boards/{id}`, `GET /1/members/me/boards` (`fields=name,shortUrl`), `PUT /1/cards/{id}` (`closed=true`), `GET /1/checklists/{id}`, `GET /1/labels/{id}` |

## 4. Lists (columns)

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| L1 | MUST | Create a list with a given name on a board. Used by `init` (Backlog, Done, Blocked), by automatic seat creation (three lists per seat) and by `init` and `doctor` for the `kankan` settings list ([board settings §21.2](spec_functional.md#212-board-settings)). The name includes the configured prefix. Candidates for adoption come from the B3 read and can also have the previous prefix or the bare name (after confirmation in `init`). The `Q&A` list is created right after `Blocked`, at a numeric `pos` halfway to the next open list, or at `bottom` when `Blocked` is the last one ([questions technical §22.8](spec_technical.md#228-trello-usage)); every other list at `bottom`. After a failed creation the lists are read again to find one that the call itself created; when the user declined to adopt an existing list, the lists that existed before the call are never taken for it. | `POST /1/lists` (`name`, `idBoard`, `pos`) |
| L2 | MUST | Archive or unarchive a list. Used by `seat remove`, by `kankan destroy` (it archives the seat lists) and by test cleanup; `init` and `doctor` unarchive an archived `Q&A` list. | `PUT /1/lists/{id}/closed` |
| L3 | MUST | Detect that a configured list was archived or deleted. | `GET /1/lists/{id}` (`closed`, or 404) |
| L4 | MUST | Unlimited, or at least several dozen, lists per board, and lists created by humans that kankan ignores. | — |
| L5 | MUST | Ordered cards within a list, readable as a position value. kankan treats the top card of Backlog as highest priority. | card `pos` field |
| L6 | SHOULD | Read the open cards of one list with name, description, labels, last activity and checklists (items, their state and position), and the server's time of the response. The settings list is read every 20 seconds ([board settings §21.2](spec_functional.md#212-board-settings)). Required, with C7 and C8, for the model and effort settings; without them the agents run with the seeds and `doctor` reports it. | `GET /1/lists/{id}/cards?fields=name,desc,idLabels,dateLastActivity&checklists=all`, `Date` response header |
| L7 | MUST | Rename an existing list by ID while preserving its cards, position and archived state. Used when applying the cosmetic prefix to existing managed lists and when adopting seat lists. | [`PUT /1/lists/{id}/name`](https://developer.atlassian.com/cloud/trello/rest/api-group-lists/#api-lists-id-field-put) (`value`) |

## 5. Cards

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| C1 | MUST | Read one card by ID with list, labels, attachments, title, description, URL, archived state, last activity and members (the IDs of the card's members: kankan decides from them whether a comment needs a mention, [notifications technical §2](notifications_spec_technical.md#2-module-notify)). The attachments carry ID, name, file name, URL, size, MIME type, the member who added them, the upload flag, the creation date (`date`) and the position (`pos`), which gives the card's order without a separate attachment read (observed 2026-11-26 in the nested board read too); the Q&A seat uses them to detect follow-up attachments. Used for the reread after a claim and for verification after every move, and before each pending feedback action on a card refused for its agent headings, which also tells archived and deleted cards apart ([card instructions technical §23.3](spec_technical.md#233-check-at-claim)). Assumption: a card's creation time is the first 8 hexadecimal digits of its ID (a Trello object ID starts with its creation time in seconds); the Q&A pool orders a new card by it in its wait key ([Q&A pool technical §29.5](spec_technical.md#295-routing-round)). `kankan destroy` reads each card's list and archived state right before deleting it (a 404 means already gone; a card no longer in kankan's lists is skipped). Optional form: the card with its comments nested (the same comment data as M2, newest first, at most 1000), one request where an alert would otherwise make two ([alerts technical §30.2](spec_technical.md#302-posting), checked on Trello 2026-12-04); workaround when the board refuses it or answers without the comments: the card, then M2. | `GET /1/cards/{id}?attachments=true&attachment_fields=id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date` with `idMembers` among the fields; `GET /1/cards/{id}?fields=idList,closed` (`destroy`); `GET /1/cards/{id}?fields=name,closed,idList,idMembers,pos&actions=commentCard&actions_limit=1000&action_fields=idMemberCreator,data,date,type&action_memberCreator_fields=username` (alerts) |
| C2 | MUST | Resolve a card from a short, URL-safe, globally unique code that is stable across board moves. kankan puts this code in branch names. | `shortLink`; `GET /1/cards/{shortLink}` |
| C3 | MUST | Move a card to another list of the same board and place it at the top, or at the bottom (the Q&A `handoff` moves the card to the bottom of `Backlog`). kankan never moves a card within the `kankan` list ([alerts §30.2](spec_functional.md#302-the-alerts-card)). kankan verifies every move with a C1 reread. | `PUT /1/cards/{id}` (`idList`, `pos=top` or `pos=bottom`) then `GET /1/cards/{id}` |
| C4 | MUST | Report whether a card is archived or deleted. | `closed` field, or 404 |
| C5 | MUST | A canonical human-readable card URL, used in merge commit messages and comments. | `url` field |
| C6 | SHOULD | Card creation (title, description, top or bottom of a list) and deletion through the API. `kankan merge-request` creates a card at the top of `Backlog`; `init` and `doctor` create the setting cards of the `kankan` list ([board settings §21.2](spec_functional.md#212-board-settings)) at the bottom and the `Instructions` help card and then the `Alerts` card at the top; an alert due while the `Alerts` card is missing creates it at the top ([alerts §30.2](spec_functional.md#302-the-alerts-card)); the launchers create the `Login` card at the top of the `kankan` list when an agent's login has ended ([agentlogin §4.1](agentlogin_spec_functional.md#41-place-and-life)). Deletion is also used by `kankan destroy` for every card of kankan's lists (a 404 counts as done) and by the live test suites. Without creation, merge requests and setting cards are created by hand. | `POST /1/cards` (`idList`, `name`, `desc`, `pos`), `DELETE /1/cards/{id}` |
| C9 | SHOULD | Update a card's description. Used by `doctor` to keep the `Instructions` help card and the `Alerts` card of the `kankan` list current ([card instructions §23.6](spec_functional.md#236-the-instructions-card), [alerts §30.2](spec_functional.md#302-the-alerts-card)), and by the launchers to keep the `Login` card's description current ([agentlogin §4.2](agentlogin_spec_functional.md#42-description)). Without it, the user deletes the card and `doctor` recreates it. | `PUT /1/cards/{id}` (`desc`) |
| C12 | SHOULD | Archive a card (`closed=true`). Used for the `Login` card of the `kankan` list once no agent type is logged out and no login warning is recent ([agentlogin §4.1](agentlogin_spec_functional.md#41-place-and-life)), and by `doctor` for a `Login` card left without a reason. Without it, the user archives the card; kankan creates a new one at the next login pause. | `PUT /1/cards/{id}` (`closed=true`) |
| C11 | SHOULD | Update a card's title. Used for the warm/cold prefix of the Q&A cards an agent of the pool holds ([Q&A pool technical §29.8](spec_technical.md#298-title-prefixes)). There is no conditional update: a title edit made by the user in the same moment can be overwritten, or overwrite the prefix (G8). Renaming a card does not notify its watchers (checked by the user on 2026-11-25). Without it, the Q&A cards carry no prefix. | `PUT /1/cards/{id}` (`name`) |
| C7 | SHOULD | Create a named checklist on a card. The model and effort setting cards have one checklist per agent type ([board settings §21.3](spec_functional.md#213-model-and-effort)). Without checklists, those settings cannot be held on the board. | `POST /1/cards/{id}/checklists` (`name`) |
| C10 | SHOULD | Read the archived cards of a board in one request (ID, name, list, labels), used by `kankan destroy` to find the archived cards of kankan's lists. The read is never paged: `before=<id>` paging of this endpoint loses cards (observed 2026-11-21: three archived cards A<B<C, `limit=1` gives [C], `limit=1, before=C` gives [A], `limit=2, before=C` gives [A]), so a response of 1000 cards (a full page) makes `destroy` refuse, as do two rows for one card that differ in list or labels (identical rows count once). Without it, archived cards stay in Trello's archive. | `GET /1/boards/{id}/cards/closed?filter=closed&limit=1000&fields=name,idBoard,idList,idLabels,closed` |
| C8 | SHOULD | Add a checklist item with either tick state, tick an existing item, move it and delete it; ticking from the UI updates the card's last activity. Used for creating the setting cards and keeping their items in sync with the adapters, in the adapters' order. | `POST /1/checklists/{id}/checkItems` (`name`, `checked`), `PUT /1/cards/{id}/checkItem/{idCheckItem}` (`pos`, `state`), `DELETE /1/checklists/{id}/checkItems/{idCheckItem}` |

## 6. Labels

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| T1 | MUST | Create a board label with a name and colour. Used for HOLD, Question, Error and the dynamic `Resume YYYY-MM-DD hh:mm` labels; labels with those names already on the board are adopted. | `POST /1/labels` (`idBoard`, `name`, `color`) |
| T2 | MUST | Delete a board label. Used to remove unused or expired `Resume` labels and, by `kankan destroy`, every `Resume YYYY-MM-DD hh:mm` label no card outside kankan's lists carries. | `DELETE /1/labels/{id}` |
| T3 | MUST | Add and remove a label on a card by label ID. kankan uses both operations to replace a card's `Resume` label when a limited seat reports a different resume time ([technical §8.6](spec_technical.md#86-pane-observation-and-writes)). | `POST /1/cards/{id}/idLabels`, `DELETE /1/cards/{id}/idLabels/{idLabel}` |
| T4 | MUST | Labels keep their ID when the user renames or recolours them. | — |
| T5 | MUST | Users can add and remove labels on cards from the UI. They use HOLD to suspend a task and remove a delivery Error to request another attempt ([agentstatus §4](agentstatus_spec_functional.md#4-confirmed-delivery)). | — |

## 7. Comments and notifications

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| M1 | MUST | Add a plain-text or Markdown comment to a card. A comment has a maximum length (Trello: 16 384 characters, longer texts are rejected with HTTP 400); kankan splits longer texts into several comments. Alerts are comments on the `Alerts` card, found again by their marker after a timeout ([alerts technical §30.2](spec_technical.md#302-posting)). | `POST /1/cards/{id}/actions/comments` |
| M2 | MUST | List a card's comments with ID, author ID, author username, creation timestamp and text, newest first, and fetch only comments after a given point (a timestamp with milliseconds; an action ID works too but kankan uses dates, since IDs of one second are not ordered), ordered by date, with pagination. Used to forward the user's answers to a waiting agent, to find kankan's own comment (by its `kankan:<op-id>` marker) after a comment post timed out, by `kankan task` to give the agent of a Q&A, implementation or review task the card's whole comment thread (and the handoff summary), and to check that the comment on a card refused for its agent headings was not already posted ([card instructions technical §23.3](spec_technical.md#233-check-at-claim)). | `GET /1/cards/{id}/actions?filter=commentCard&since=<date>&before=<date>&limit=50` |
| M3 | MUST | Mentioning a user in a comment (e.g. `@username`) sends that user a notification (app, push or email). kankan mentions people only on cards that never had members ([notifications functional §4](notifications_spec_functional.md#4-notifying)), the `Alerts` card included. Deleting the comment removes the notification its mention created (checked by hand on 2026-11-22); a repeated alert relies on it to leave one notification per problem ([alerts §30.3](spec_functional.md#303-alerts)). | Trello `@mention` behaviour |
| M8 | MUST | A card's members are notified (app, push or email) of every comment on the card by someone else, without any mention. This is how kankan alerts the user about Question, Error, Blocked and answers on cards with members, and about the alerts of the `Alerts` card. Expected, not yet observed: deleting the comment removes that notification ([technical §20](spec_technical.md#20-behaviour-not-yet-observed)). Without it, every comment that notifies would need a mention. | Trello card members' notifications |
| M9 | MUST | Add a board member to a card's members; adding one already there is recognizable (Trello: 400 "member is already on the card") and treated as success. kankan gives members to cards without members that never had any (observed 2026-12-03), and to the `Alerts` card it creates when an alert is due ([alerts technical §30.2](spec_technical.md#302-posting)). | `POST /1/cards/{id}/idMembers` (`value`) |
| M10 | SHOULD | Read who was ever added to or removed from a card's members, including members set when the card was created (observed 2026-12-03: each leaves an action naming the member). kankan uses it to tell a card whose members the user removed, which stays silent, from one that never had members, the `Alerts` card included. Without it, kankan would have to remember the members it saw itself and would add members back to a card the user emptied before kankan saw it. | `GET /1/cards/{id}/actions?filter=addMemberToCard,removeMemberFromCard` (`data.idMember`, paged with `limit` and `before` by action ID) |
| M4 | SHOULD | React to a comment or reply to it, to acknowledge that a comment was forwarded. Workaround: post a new comment. | `POST /1/actions/{id}/reactions` |
| M5 | MUST | Identify the authenticated user (ID and username). | `GET /1/members/me` |
| M6 | SHOULD | Delete a comment written by kankan's own account. kankan keeps only its latest 10 comments on each setting card ([board settings §21.2](spec_functional.md#212-board-settings)), and deletes the previous comment of a repeated alert and all but its latest 30 alerts on the `Alerts` card ([alerts §30.2](spec_functional.md#302-the-alerts-card)). Without it, setting cards and the `Alerts` card accumulate kankan's comments. | `DELETE /1/cards/{id}/actions/{idAction}/comments` |
| M7 | SHOULD | Read the new comments of a whole board after a point in one request, newest first, with pagination, so watching comments costs the same for one card or many ([board reader technical §28.7](spec_technical.md#287-comment-log)). Comments are ordered by their date: kankan relies on the read being ordered newest first by action date, on `since` and `before` accepting an ISO 8601 date with milliseconds and excluding it (in this read and in M2), and on an edit keeping the action's date; it never compares action IDs, which within one second are not ordered by creation (observed 2026-11-26). Edits and deletions are not reported by this read; kankan reads a card's whole thread (M2) for its current text. Without it kankan reads each watched card's comments (M2). | `GET /1/boards/{id}/actions?filter=commentCard&since=<date>&before=<date>&limit=1000` (at most 1000 per page) |

## 8. Card-to-card links (dependencies)

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| D1 | MUST | A user can link a card to another existing card from the UI. kankan treats every linked card as a dependency. | Trello "Add > Attachment > Trello card" |
| D2 | MUST | The link is stored only on the card that declares it. It must not create an automatic reverse link, which kankan would read as a dependency cycle. | — |
| D3 | MUST | The API returns the links with the target card resolvable to its ID or short code, including targets on other boards and archived targets. | attachments with `url` = `https://trello.com/c/{shortLink}/...` |
| D4 | MAY | Native typed relations ("blocks", "is blocked by"). An adapter can map them to D1–D3. | — |

## 9. Card attachments

Files and links the user attaches to a card are task inputs for the agent ([spec §13.3](spec_functional.md#133-card-attachments)). Card-to-card links are dependencies ([section 8](#8-card-to-card-links-dependencies)), not task inputs.

| ID | Level | Capability | Trello endpoint |
|---|---|---|---|
| F1 | SHOULD | A user can attach files and links to a card from the UI. Without it, the user puts text in the description or links it there. | Trello "Add > Attachment" (computer upload or link); live test suite only: `POST /1/cards/{id}/attachments` (multipart `file`, or `url` + `name`) |
| F2 | SHOULD | List a card's attachments with ID, name, file name (stable when the attachment is renamed), URL, size, MIME type, the member who added it, and whether it is an uploaded file or a link, and its creation date. kankan passes to the agent only attachments added by board members other than its own account. | `GET /1/cards/{id}/attachments?fields=id,name,fileName,url,bytes,mimeType,idMember,isUpload,pos,date`, plus [B6](#3-boards) for membership |
| F3 | SHOULD | Download the content of an uploaded file with the API credential, from a URL on the API host, without sending the credential to another host. Without it, the agent sees only the attachments' names and URLs. | `GET /1/cards/{id}/attachments/{idAttachment}/download/{fileName}` on the API host with the `Authorization` header. The path is taken from the attachment's `url` after validation; a redirect to another origin is followed without the credential, https only, and no later hop carries the credential, even back on the API host. |

## 10. Authentication bootstrap

| ID | Level | Capability | Trello |
|---|---|---|---|
| A1 | MUST | A documented manual procedure through which a user obtains a non-expiring (or long-lived, renewable) token, which kankan stores in a properties file. | API key from `trello.com/apps/admin`; token from `trello.com/1/authorize?expiration=never&scope=read,write&response_type=token&key=...` |
| A2 | MUST | A cheap endpoint that validates the credential. | `GET /1/members/me` |

## 11. Requirements outside the API

- **UI:** users create and reorder cards, create extra lists, add and remove labels, link cards, attach files and links, and write comments from a web or mobile UI. kankan provides no UI of its own.
- **Visibility:** the UI shows labels, comments and list membership on the card front or in the card detail.
- **Data model:** each card is in exactly one list at a time.
- **Description editor:** a Markdown heading typed or pasted in a card's description editor is stored as Markdown source (`## agent: claude review`) in the description the API returns, and lines copied from a rendered code block keep their `#` characters. kankan reads agent sections from the description this way ([card instructions §23.2](spec_functional.md#232-agent-sections), observed on Trello: [technical §23.12](spec_technical.md#2312-observed-trello-behaviour)).
- **Empty description:** a card created from the UI with only a title, or whose description the user cleared, has an empty (or whitespace-only) description in the API. kankan leaves such a card in `Backlog` or `Q&A` until the user writes one ([functional §9.2](spec_functional.md#92-eligibility)).
- **Free tier:** the use case (one board per project, a few dozen lists, low thousands of cards) should fit a free or low-cost plan, as it does on Trello.

## 12. Adapter checklist

An adapter for a new backend is complete when it implements every MUST above behind the interface of kankan's `trello` module, and the `trello_live` tests ([spec §18.2](spec_technical.md#182-test-board)) pass against a dedicated test board of that product.

## Board-settings transport implementation

Each due alert checks the `kankan` list’s archived state and the position of its open `Alerts` cards in the live B3 board read before selecting the uppermost card. The settings transport reads each list's `closed` field with L3 before L6, whose fields also include `idBoard,idList,pos,closed,url,shortLink`. B3 returns all checklists at board level with `idCard`; C1 requests nested `checklists=all` for construction recovery. Checklist creation recovers by C1/name, item creation by `GET /1/checklists/{id}?checkItems=all`/name. C8 creation also supplies `pos`. L2 supports restoration with `value=false`. M6 deletion treats 404 as success. All read dates belong to their individual response. Init and online fixing doctor use L1/C6–C8 to build/repair settings; settings feedback uses T3/M1/M2/M6.
