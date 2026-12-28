# Team review loop before the Review phase — functional specification

Before a card goes to `Review`, the implementer repeats the team review of its changes up to three times: it fixes what the teammates found, has the fixes checked by the teammates that asked for them, and has the whole change looked at again by a teammate that starts afresh.

This changes [skills F§3.3](workflowskills_spec_functional.md#33-kankan-implementation) step 3, [skills F§4](workflowskills_spec_functional.md#4-team-review) ("One round per document" holds only for the analyst), [skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes) (the team review outcome of an implementer), with test 12 of [skills F§9](workflowskills_spec_functional.md#9-acceptance-tests) and test 34 of [workflow F§15](workflow_spec_functional.md#15-acceptance-tests), and [skills F§10](workflowskills_spec_functional.md#10-out-of-scope) (more than one round per document is in scope for the implementer). The technical side is in the [technical specification](teamreview-loop_spec_technical.md).

## 1. Problem

The implementer runs one team review round, fixes what it judges right and hands the card to `Review`. Nobody checks those fixes before the reviewer does, and nobody looks at the whole change again. A problem that remains costs a full trip: a review report, a new implementation task and another review.

The card `KRuawUPk` looked at six cards that reached four or more reports. Of the 66 objections in their reports 2 to 4, about 39 were already in the code at the first review and about 27 were caused, or left incomplete, by a fix (approximate counts). The two groups need different reviewers:

- a teammate that **continues its conversation** knows what it asked for, and is suited to checking a fix;
- a teammate that **starts afresh** finds problems that were there all along: reviews that ended with "nothing more found" were followed by new conversations of the same model that found more in the same code.

## 2. Words used here

- **Teammate:** a harness selected on `Team Review Agents`, with its model and effort, as today.
- **Conversation:** one teammate's exchange with the implementer. A teammate can have several conversations in the same loop; none of them knows about the others.
- **Round:** the teammates asked at the same time, the implementer's judgment of their findings and its fixes.
- **Check:** a teammate is told, for each earlier finding, how it was fixed or why it was not, and judges the answers. In the loop it does so in the conversation in which it raised those findings; on a card that comes back (§4), in a new one.
- **New look:** a teammate reviews the whole change in a new conversation. It is not told that there were earlier rounds, nor what anyone found.
- **Finding:** one numbered point of a teammate's answer, with its effects. In a check, each fix the teammate finds wrong or incomplete and each refusal it contests is a finding, like any other problem it raises; a fix or a refusal it accepts is not.
- **Above minor:** a finding whose effects are `moderate`, `serious` or `critical` on the scale of the review reports ([thorough-review F§3](thorough-review_spec_functional.md#3-the-summary-of-each-objection)).

## 3. The loop

It applies to every implementation that has team review today, merge requests with conflicts or additional edits included, until the card has had its first review report or test failure. After that, §4 applies.

1. **Round 1.** Every teammate takes a new look at the whole change, as today.
2. The implementer judges each finding against the code and the specification, as today, and fixes the ones it judges right and worth fixing.
3. **Rounds 2 and 3**, each on the change as it is after the fixes. At the same time:
   - each conversation that raised findings in the previous round makes a check, whether the findings were fixed, refused or left unfixed;
   - one teammate takes a new look. It can be one that also makes a check, in a separate conversation. A teammate that answered its last request is preferred to one that did not, then the one that has taken fewer new looks after round 1, then the order of the harnesses on `Team Review Agents`.
4. **The end.** The loop ends after the first round that brings no new valid finding above minor, and in any case after round 3: kankan refuses a fourth. Round 1 can therefore be the only one, and its refusals and minor fixes are then not checked by a teammate. The findings of the last round are still judged and fixed; only the reviewer sees those fixes.

A finding is **new and valid** when the implementer judges it right for the first time in that round. That includes a fix that turns out to be incomplete, a problem caused by a fix, a refusal that the teammate contests successfully, and a right finding that the implementer leaves unfixed because of its cost. A finding already settled in an earlier round, or contested without convincing the implementer, does not prolong the loop. The teammate gives the effects of each finding; the implementer's own rating decides, also when the teammate gave none, and the comment gives the reason when the two differ.

Each round has the time limit of a team review round today (15 minutes by default), so a full loop can take about 45 minutes of reviews, besides the fixes. Rounds 2 and 3 each use the allowance of one full review and of one shorter request for each conversation that raised findings.

## 4. A card that comes back

When a card returns to `Implementation` after a review report or a test failure, the implementer fixes it and then runs **one round only**:

- one teammate checks the fixes, in a new conversation: it is given the report or the test failure, and the implementer's answers;
- one teammate takes a new look at the whole change.

They are two consecutive teammates in the order of `Team Review Agents`, starting one further at each return of the card, so that all of them take part over time. A single teammate does both, in two conversations.

The implementer judges and fixes the findings of this round, and hands the card on without another round. When it changed nothing on the branch, for example because it refused every objection, there is no team review and the comment says so.

## 5. When something goes wrong

Nothing waits for a teammate beyond the time limit, and none of these cases stops the card. They apply to the round of §4 too:

- **A teammate fails or does not answer in time:** its line in the comment says `no answer`. It made no findings, so it has nothing to check in the next round.
- **A conversation cannot be continued:** the check is not made and its line says `not continued` with the reason. This happens when the teammate has become unavailable (paused, at its usage limit, logged out, no longer selected with the same model and effort), when its conversation was not kept, when its harness is configured without continuing, or when the round is run again after an interruption and the conversation had already received its check. The other conversations and the new look go on.
- **The new look of a round gives no answer** (in round 1, no teammate answers): it is not repeated. When the round brings no new valid finding above minor either, the loop ends, and the comment gives the missing answer as the reason, never that nothing was found.
- **No teammate is available for a further round:** the loop ends there and the comment says why.
- **The card gets `HOLD`, is moved or is suspended:** the implementer stops the round as today and, when it can still comment, posts the outcome of the rounds done.
- **The implementer stops for a question to the user:** it goes on with the same loop after the answer. When the work on the card starts again as a new task (after `HOLD`, a restart or a reassignment), team review starts again as §3 or §4 says.
- **`skip teamreview in implementation` is ticked during the loop:** no further round starts, and the comment says so.

## 6. The comment

The implementer posts one team review comment for the whole loop, after the last round. It begins with the number of rounds and why the loop ended, then gives the counts of each round, one line per conversation:

    Team review outcome: 2 rounds, no new valid objection above minor in round 2

    Round 1
    codex-gpt62sol-medium: 5 objections, 1 not valid, 2 above minor
    claude-opus55-high: no answer

    Round 2
    codex-gpt62sol-medium (check): 1 objections, 1 not valid, 0 above minor
    claude-opus55-high (new look): 2 objections, 0 not valid, 0 above minor

- `objections` counts the findings of that answer, and `not valid` those judged wrong or unsound, a contested refusal that did not convince the implementer included. `above minor` counts the new valid ones above minor. The same problem raised in two conversations counts in both lines.
- The other ends are `3 rounds, limit reached` (round 3 still brought a new valid finding above minor), `1 round, card back from review`, `1 round, card back from a test failure`, `0 rounds, stopped: <reason>` (no teammate could be asked in the first round) and `<n> rounds, stopped: <reason>`, for example `2 rounds, stopped: the new look gave no answer`.
- When the last round led to fixes, the comment says that no teammate checked them.
- Then come, for the whole loop and with the round of each, the findings applied, rejected with the reason, and logged without a fix, and the notes about teammates that could not be asked, as today.

The implementer's `Review outcome:` comments and the analyst's team review comment keep their format.

## 7. What does not change

- **Analysis:** the analyst asks for one round per document, with the same teammates, rules and comment as today.
- **`skip teamreview in implementation`** skips the whole loop and the single round of §4. Plain merges have no team review.
- Who the teammates are, the reasons to leave one out, the rules they are given and the time limit. As today, Claude Code and Codex teammates cannot change files, also when they continue a conversation, and for Devin this is an instruction.
- The implementer's judgment of the findings: a finding is not a source of truth, a security finding is judged with extra care, and the user is asked when a risk cannot be settled.
- The `Review` phase, its reports and their limit.

## 8. Kept conversations

To be continued, the teammates' conversations of an implementation are kept on the machine that runs the agents until the implementer's task ends, and are then deleted. Devin offers no way to delete them: they stay in Devin's own history, hidden from its list, as partners' conversations do ([partner-continue F§5](partner-continue_spec_functional.md)). In analysis nothing is kept, as today.

A user who has configured their own team review command for a harness keeps it. That teammate works as today in every new look, and its conversations are continued only if the user also configures how.

## 9. Acceptance tests

1. Two teammates are selected. In round 1 one raises a serious finding that the implementer judges right, and the other raises none. In round 2 the first continues its conversation and refers to its own finding, and exactly one new look takes place. When round 2 brings nothing above minor, the loop ends and the comment has the counts of both rounds.
2. Round 1 brings only minor findings: there is no round 2, and the comment begins `Team review outcome: 1 round`.
3. Every round brings a new valid finding above minor: the loop ends after round 3 with `limit reached`, and kankan refuses a fourth round.
4. The implementer refuses one finding and fixes another one above minor. In the next round the teammate that raised it is given the reason, in the same conversation. When it contests the refusal without convincing the implementer, that does not prolong the loop.
5. Only one teammate is selected: from round 2 it makes the check and the new look in two conversations.
6. The request of a new look mentions no earlier round and no finding.
7. A teammate times out in round 1 and another one's harness is paused before round 2: the comment says `no answer` and `not continued` with the reason, and the card goes on to `Review`. When the new look of round 2 times out and the checks bring nothing, the comment ends the loop with `stopped: the new look gave no answer`.
8. A card comes back from `Review` with two valid objections: one check of the fixes and one new look take place, by two teammates when two are selected, and no second round. The same holds after a test failure. When the implementer changed nothing, there is no round.
9. An analyst's team review has one round, keeps no conversation and has the same comment as before.
10. With `skip teamreview in implementation` ticked, no teammate is asked in any round.
11. After the implementer's task ends, the conversations of its Claude Code and Codex teammates are no longer on the machine.
12. A continued Codex or Claude Code teammate that is asked to write a file cannot do so.

## 10. Out of scope

- Repeating the review inside the `Review` phase in one kept conversation, as the card `WFVa9qO5` proposes. It is an alternative to this feature: the two are not implemented together without the user's decision.
- Continuing the conversation of the reviewer that wrote a report: the check of §4 is made by a teammate.
- A setting for the number of rounds or of new looks.
- Checks by kankan that the implementer ran the loop or that the counts in its comment are right.

## 11. Decisions

| Decision | Source |
|---|---|
| Three rounds at most; the end when a round brings no new valid finding above minor; one round on a card back from `Review`; no change in analysis | the card `q8cU5WCC` |
| One new look per round from round 2, not one per teammate | proposed here: the card asks for at least one, and each costs a full review |
| One new look and one check on a returning card, also with three teammates | proposed here, for the same reason |
| A card back from a test failure is treated like one back from `Review` | proposed here: the change was already through a loop |
| No round when a returning card's branch did not change | proposed here: the card asks for a round on the fixes, and the next reviewer judges the refusals |
| A new look without an answer is not repeated with another teammate | proposed here: a second wait of up to 15 minutes for a rare case |
| A check that cannot continue its conversation is not replaced by a new one | proposed here: the new look covers the whole change, fixes included |
| One comment for the whole loop, not one per round | proposed here: the card asks for a summary, and a single comment notifies once |
| The implementer's rating of the effects decides when the loop ends | proposed here: it already decides which findings are valid |
