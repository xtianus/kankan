# kankan board reads: fewer requests, more cached data — functional specification (not implemented)

This feature changes how kankan's board reader ([operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader)) chooses its Trello reads. Everything operations F§6 promises stays true; what changes is how many requests kankan sends to Trello for the same work.

## 1. Purpose

kankan shares what it reads from Trello between its processes and keeps it for a while, so a later read can often be answered without a new request. Each request counts against Trello's rate limits and adds to kankan's reaction time.

When kankan reads the board, it uses the read that:

1. needs the fewest requests for what kankan wants to know at that moment; and
2. among reads with the same number of requests, leaves the most data for later reads to reuse.

A read that returns more data is chosen only when kankan keeps that data for later reads. Extra data that would be thrown away is not worth fetching. A read that must show the board as it is right now always sends a request: kept data only spares a request to a later read that accepts data of a certain age.

## 2. What the user observes

The behaviour, messages and reaction times stay the same. kankan sends fewer requests to Trello in these situations:

### 2.1 A card and its comments

- When kankan needs both a card and its comments, it reads them in one request. This covers giving an agent its task (`kankan task`) and collecting the replies to a question card.
- Whenever kankan reads a card, it keeps the card's comments from the same request, and the other way round. A later read that accepts data of that age is answered without a request. The alerts' read of a card and its comments, already a single request, is kept for later reads too.
- What is kept is complete: all of the card's details, and the card's whole thread as it was at that moment.
- A card with 1000 comments or more still gets its whole thread when kankan needs it, at the cost of more requests. A read of the card alone never costs more requests than it does today.

### 2.2 The board after kankan's own changes

- After kankan changes cards (a move, a label, a checklist tick), the next board view needs those cards again. kankan reads the whole board once instead of reading each changed card separately. This also applies when only one card changed, because the board read refreshes every open card.

### 2.3 Comment threads

- A card's comments are read up to 1000 at a time, the most Trello allows. A thread of fewer than 1000 comments costs one request.
- When kankan starts watching the board's new comments, its first request keeps the board's most recent comments, up to 1000. Waiting agents whose last seen reply falls within that window get their new replies without a request of their own.

### 2.4 Board members and card members

- Each read of the whole board also brings the board's members with their roles and the people assigned to each open card.
- A later read of the board's members or of a card's assigned people that accepts data of that age needs no request of its own.
- When kankan needs the board's members and has none recent enough, it reads the whole board, which costs the same single request and also refreshes the board view.

### 2.5 When Trello refuses a combined read

- When Trello refuses one of these combined reads on a board, kankan goes back to the separate reads for that board. The user sees no error and no change in behaviour.
- The refused attempt costs one extra request the first time. After that, kankan goes straight to the separate reads.
- Errors of the separate reads (Trello unreachable, credentials refused) are reported as they are today.

## 3. What stays the same

- Every guarantee of [operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader) holds. Commands and decisions see the board as it is, and never older than kankan's own last change. kankan still reacts within about twice the configured interval: new cards 60 seconds, replies 20 seconds and setting cards 20 seconds by default. Edited comments are not delivered as new replies.
- The archived, deleted or moved state of a single card is still read from that card itself, because a read of the whole board lists only the open cards.
- Some reads stay as they are. The reads made before a project is set up (`kankan init`) and the checks during `kankan destroy` keep nothing. The card history reads stay separate: member changes, ticks and list moves are read when needed, and a card's creator stays kept once found.

## 4. Acceptance tests

Each test counts the requests kankan sends to Trello for the part of an action it names, on a project with a shared cache.

1. `kankan task` on a card with 10 comments, with neither the card nor its comments kept: reading the card and its comments costs one request, where it now costs two.
2. Collecting the replies to a question card, with neither kept: the card and its comments cost one request. With only one of them kept and recent enough, the other costs one request. With both kept and recent enough, no request is sent.
3. After a card read, a read of the same card's comments that accepts data of that age sends no request, and the other way round. A read that must be current sends a request.
4. A board view within its freshness, then kankan moves two of its cards: the next board view costs one request, where it now costs two. With one moved card it costs one request, as now.
5. A card with 120 comments: reading its whole thread costs one request, where it now costs three. With 999 comments it costs one request. With 1000 or 1001 comments it costs two.
6. A card with 1500 comments: `kankan task` still shows all of them.
7. Notifying the people of a card that never had members, right after a board view within its freshness and with no board members kept separately: no request is sent for the board members.
8. On a board where Trello refuses a combined read, every command and the dispatcher behave as before, and no error is shown. The first combined read costs one extra request; later ones cost none.
9. After kankan's own change to a card or to its comments (a move, a new comment, an edited or deleted comment), no command and no decision sees the card or its comments as they were before the change. This also holds when they came from a combined read that was under way during the change.
10. A waiting agent whose last seen reply is among the board's latest 1000 comments when kankan starts watching gets its new replies without a request of its own.

## 5. Out of scope

- Reads made only to recover from an uncertain write, such as finding a list, label, checklist item or comment after a request timed out, or checking a card after a move.
- The reads listed in [§3](#3-what-stays-the-same) that stay as they are.
- Merging the card history reads with the card read.
- Request accounting shown to the user (a counter or a report of requests).

## 6. Decisions

- The purpose is to send fewer requests, or to keep more data for later reads so that they find it cached and save a request (the user, 2026-12-14).
- Replacing a read with another one at the same number of requests is in scope only when kankan then keeps more data (the user, 2026-12-14).
- Only reads whose results kankan keeps for later are in scope. A rare read is in scope only if the change makes kankan keep more data (the user, 2026-12-14).
- Each request counts the same whatever its size, and a single card's archived or deleted state still comes from that card's own read (recommended in the scope questions, not contradicted).
- Combined reads that Trello has not yet been seen to accept are checked on a live board before they are relied on, with the separate reads as the fallback (recommended in the scope questions, not contradicted).
- The rule of [§1](#1-purpose) also applies to future reads. It moves into [operations F§6](v0.2/workflowops_spec_functional.md#6-board-reader) when the specifications are consolidated (recommended in the scope questions, not contradicted).
