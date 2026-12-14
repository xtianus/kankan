# kankan board reads: fewer requests, more cached data — functional specification (not implemented)

This feature changes how kankan's board reader ([operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader)) chooses its Trello reads. Everything operations F§6 promises stays true; what changes is how many requests kankan sends to Trello for the same work.

## 1. Purpose

kankan shares what it reads from Trello between its processes and keeps it for a while, so a later read can often be answered without a new request. Each request counts against Trello's rate limits and adds to kankan's reaction time.

When kankan reads the board, it uses the read that:

1. needs the fewest requests for what kankan wants to know at that moment; and
2. among reads with the same number of requests, leaves the most data for later reads to reuse.

A read that returns more data is chosen only when kankan keeps that data for later reads. Extra data that would be thrown away is not worth fetching.

## 2. What the user observes

The behaviour, messages and reaction times stay the same. kankan sends fewer requests to Trello in these situations:

### 2.1 A card and its comments

- When kankan needs both a card and its comments, it reads them in one request. This covers giving an agent its task (`kankan task`) and collecting the replies to a question card.
- Whenever kankan reads a card, the same request brings the card's comments, and the other way round. A later read of the other part within its freshness is answered without a new request. This also applies to the card read of the alerts.
- A card with a very long thread (more than 1000 comments) still gets its whole thread, at the cost of more requests.

### 2.2 The board after kankan's own changes

- After kankan changes cards (a move, a label, a checklist tick), the next view of the board needs those cards again. kankan reads the whole board once instead of reading each changed card separately. Today it reads up to three changed cards one at a time.

### 2.3 Long comment threads

- A card's comments are read up to 1000 at a time, the most Trello allows, instead of 50 at a time. A thread of up to 1000 comments costs one request.

### 2.4 Board members

- The board members and their roles (used to notify the people of a card) come with each read of the whole board. kankan no longer asks for them separately while its board view is fresh enough.

### 2.5 When Trello refuses a combined read

- When Trello refuses one of these combined reads on a board, kankan goes back to the separate reads for that board. The user sees no error and no change in behaviour, only the earlier number of requests.

## 3. What stays the same

- Every guarantee of [operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader): commands and decisions see the board as it is, and never older than kankan's own last change. Reaction times stay as configured: new cards 60 seconds, replies 20 seconds and setting cards 20 seconds by default. Edited comments are not delivered as new replies.
- The archived, deleted or moved state of a single card is still read from that card itself, because a read of the whole board lists only the open cards.
- Reads kankan does not keep for later stay as they are: the reads made before a project is set up (`kankan init`), the checks during `kankan destroy`, and the card history reads (who created a card, member changes, ticks, list moves).

## 4. Acceptance tests

Each test counts the requests kankan sends to Trello for one action on a project with a shared cache.

1. `kankan task` on a card with 10 comments reads the card and its comments in one request, where it now takes two.
2. Collecting the replies to a question card reads the card and its comments in one request.
3. After a card read, a read of the same card's comments within its freshness sends no request, and the other way round.
4. After kankan moved two cards, the next board view costs one request, where it now takes two.
5. A card with 120 comments: reading its whole thread costs one request, where it now takes three.
6. A card with 1500 comments: `kankan task` still shows all 1500 comments.
7. Notifying the people of a card that never had members, right after a board view within its freshness, sends no request for the board members.
8. On a board where Trello refuses a combined read, every command and the dispatcher behave as before. No error is shown.
9. Freshness: after kankan's own change to a card, no command and no decision sees that card or its comments as they were before the change, also when they came from a combined read.

## 5. Out of scope

- Reads made only to recover from an uncertain write, such as finding a list, label, checklist item or comment after a request timed out, or checking a card after a move.
- Reads kankan never keeps for later: listed in [§3](#3-what-stays-the-same).
- Merging the card history reads with the card read.
- Request accounting shown to the user (a counter or a report of requests).

## 6. Decisions

- The purpose is to send fewer requests, or to keep more data for later reads so that they find it cached and save a request (the user, 2026-12-14).
- Replacing a read with another one at the same number of requests is in scope only when kankan then keeps more data (the user, 2026-12-14).
- Only reads whose results kankan keeps for later are in scope. A rare read is in scope only if the change makes kankan keep more data (the user, 2026-12-14).
- Each request counts the same whatever its size, and a single card's archived or deleted state still comes from that card's own read (recommended in the scope questions, not contradicted).
- Combined reads that Trello has not yet been seen to accept are checked on a live board before they are relied on, with the separate reads as the fallback (recommended in the scope questions, not contradicted).
- The rule of [§1](#1-purpose) also applies to future reads. It moves into [operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader) when the specifications are consolidated (recommended in the scope questions, not contradicted).
