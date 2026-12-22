# Overlap waits: a comment on the card and files left out of the check — functional specification

A card held back in `Implementation` because it overlaps an earlier card says so on the card, and files that almost every card changes, such as a version file, no longer make cards wait for each other.

Changes [workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards), [workflow F§6.4](workflow_spec_functional.md#64-affected-files), [workflow F§14.2](workflow_spec_functional.md#142-what-kankan-comments) and [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization).

## 1. Problem

A card in `Implementation` that overlaps an earlier started card waits without any trace on the board: only `kankan status` shows `overlaps <shortLink>`. The user who looks at the card sees it sitting at the top of the list while implementers are idle, and cannot tell why.

The overlap check also compares every file of the affected-files lists. Some files are changed by nearly every card: in kankan's own repository each card that changes the program raises `kankan/VERSION`. Two cards that only share such a file are held back one behind the other although their merge conflict, if any, is trivial and resolved at integration. Both problems showed on card `22pbAckq`, which waited without a word on the card for `iPnUvHut` while that card waited for an answer from the user; their plans shared `kankan/VERSION` among other files (`kankan/trello.py`, `tests/test_trello.py`), so in that case the wait itself was justified.

## 2. The comment on a waiting card

When a card in `Implementation` starts waiting for an earlier started card it overlaps ([workflow F§8](workflow_spec_functional.md#8-implementation-order-and-overlapping-cards)), kankan comments on the waiting card once:

> kankan: this card waits for https://trello.com/c/iPnUvHut (Fast purge of test lists within the Trello rate limit), started earlier, because both change `kankan/trello.py`, `tests/test_trello.py`. It will be taken once that card is put on `HOLD`, reaches Done or Blocked or leaves the workflow, or when the affected files of either plan no longer overlap.

- A card on `HOLD` holds back no other card ([hold-overlap F§2](hold-overlap_spec_functional.md#2-while-the-earlier-card-is-on-hold)), so no new comment names it while it has the label.
- The comment names the card it waits for, with its link and title, and the entries of the waiting card's affected-files list that overlap the other card's, in the order of the waiting card's plan. At most 10 entries are named, followed by "and 3 more" when there are more.
- Files left out of the check (§3) are never named.
- There is **one comment per card waited for**: if the card later waits for a different card (the first one finished, then another earlier card overlaps), kankan comments again, naming the new one. A card that waits again for a card it already waited for earlier gets no new comment.
- Nothing is commented when the card stops waiting: the claim comment of the implementer that takes it shows that it moved on.
- The comment is a routine comment ([workflow F§14.1](workflow_spec_functional.md#141-kankans-account-and-notifications)): it adds no label and no mention, and the card's members are notified as Trello does for every comment.
- kankan comments only when the overlap is the reason `kankan status` shows for the card. A card that also waits for `HOLD`, a description, valid agent headings, its `integration:` label, a dependency, a merge not completed or its card branch shows that reason instead and gets the comment once that reason is gone.
- `kankan status` still shows the waiting card with `overlaps <shortLink>`.

## 3. Files left out of the overlap check

Two ways leave a listed file out of the overlap check. Neither changes the plan: the affected-files list stays as the implementer wrote it, and only the comparison between cards ignores the file.

**Small files.** A path of the affected-files list that names a file of at most **100 bytes** on the card's integration branch is left out, whatever its name. This covers version files and one-line markers (`kankan/VERSION` is about 7 bytes). The limit is a setting of `kankan.tune` ([operations F§2.5](workflowops_spec_functional.md#25-workflow-customization)); 0 turns the size rule off. Only plain paths are measured: a glob, and a path that does not exist yet on the integration branch (a file the card creates), always take part in the check.

**Listed patterns.** A second setting of `kankan.tune` lists paths or globs to leave out, matched as the affected files are ([workflow F§6.4](workflow_spec_functional.md#64-affected-files)); empty by default. An entry of an affected-files list is left out when every file it can name is matched by one of these patterns: a listed `docs/**` leaves out `docs/user-manual.md` and `docs/*.md`, but not `**/*.md`.

The user may change both settings at any time, also while agents run; the next implementation assignment uses the new values. A card left waiting under the old values is taken at the next dispatch once the new values free it.

## 4. Acceptance tests

1. Card A is started with `kankan/trello.py` and `kankan/VERSION` in its affected files. Card B, below in `Implementation`, lists the same two files. B waits with `overlaps A` in `kankan status`, and B gets one comment naming A with its title and `kankan/trello.py`, but not `kankan/VERSION`.
2. Over many dispatcher cycles with nothing changed, B keeps exactly one such comment.
3. A reaches `Done`; B is taken, and no further overlap comment is added.
4. Card C waits for A, then A is blocked and C, still overlapping started card D (claimed after A but before C), waits for D: C has two comments, the first naming A, the second naming D.
5. Card A lists only `kankan/VERSION` (7 bytes on the integration branch) and `docs/a.md`; card B lists `kankan/VERSION` and `kankan/cli.py`. B does not wait for A.
6. With the size limit set to 0, the same B waits for A, and its comment names `kankan/VERSION`.
7. A card that creates `kankan/new_small.py` (not yet on the integration branch) overlaps another card that lists the same path.
8. With `docs/**` in the listed patterns, two cards sharing only `docs/user-manual.md` do not wait for each other; two cards sharing `**/*.md` still do.
9. A card on `HOLD` that overlaps a started card gets no overlap comment; once `HOLD` is removed and it waits only for the overlap, it gets the comment.

## 5. Out of scope

- Changing how plans list their affected files, or asking agents to leave small files out of the list.
- Lines as a size measure: the limit counts bytes, which kankan reads without opening the file.
- Comments or labels on the card that is waited for.
- Removing an overlap comment once the wait is over.

## 6. Decisions

| Decision | Asked by |
|---|---|
| A card held back by an overlap gets a comment, one per card it waits for, naming the shared files | the user, 2026-12-15, after card `22pbAckq` |
| Both a size rule and a list of patterns leave files out of the overlap check | the user, 2026-12-15 |
| The size rule counts bytes, 100 by default, and measures only plain paths that exist on the integration branch | the 100-byte proposal adopted by the approved implementation plan |
