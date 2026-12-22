# Skipping low-value review objections — functional specification (not implemented)

When a card comes back from `Review` with a report, the implementer leaves out the objections whose ratings show that the fix costs more than the problem is worth, says so on the card, and the next reviewers do not raise them again. A setting says which combinations of ratings are left out.

This revises [skills F§4.1](workflowskills_spec_functional.md#41-review-outcomes) (the review outcome comment) and [thorough-review F§2](thorough-review_spec_functional.md#2-exhaustive-review) (which problems a later report may raise again), uses the ratings of [thorough-review F§3](thorough-review_spec_functional.md#3-the-summary-of-each-objection), and adds a setting to [operations F§2.5](workflowops_spec_functional.md#25-workflow-customization).

## 1. Problem

A reviewer reports every problem it finds, minor ones included. Each objection opens with a summary that rates its likelihood, its effects and the effort of its fix. The implementer still studies every objection, and often fixes problems that are improbable, harmless and expensive to fix. An objection it leaves unfixed can also come back in the next report, which uses another of the 4 reports of the review cycle ([review loops F§1](review-loops_spec_functional.md#1-review-routing)).

## 2. Which objections are skipped

Before judging a report, the implementer reads the summary of each objection and compares its three ratings with the **skip rules** of the project (§3). An objection that meets at least one rule is **skipped**: the implementer neither judges nor fixes it. All the others are judged and fixed or rejected as before.

With the default rules, an objection is skipped in two cases:

| Likelihood | Effects | Fix effort |
|---|---|---|
| less than `possible` (`very unlikely`, `unlikely`) | less than `serious` (`minor`, `moderate`) | more than `small` (`medium`, `large`) |
| less than `certain` (`very unlikely`, `unlikely`, `possible`, `likely`) | less than `serious` (`minor`, `moderate`) | more than `medium` (`large`) |

- The ratings the reviewer wrote decide. The implementer does not change them, whatever the subject of the objection. A reviewer who considers a problem important, for example a security problem, says so by rating its effects `serious` or `critical`, which the default rules never skip.
- An objection without a summary, or whose summary lacks a rating a rule needs or uses a word outside the scales, does not meet that rule.
- An objection that a board member asks to fix, in a comment on the card, is never skipped (§5).
- The rules apply to every report the implementer judges, including the last report of a cycle when the user moves the card back to `Implementation` to have it handled.

## 3. The setting

The setting `skip_objections_when`, in `kankan.tune/config.properties` or `config.local.properties`, holds the skip rules. Its default is:

```properties
skip_objections_when=likelihood < possible and effects < serious and fix effort > small; likelihood < certain and effects < serious and fix effort > medium
```

**Syntax.** Rules are separated by `;`, and an objection is skipped when it meets any of them. A rule is one or more conditions joined by `and`, all of which must hold. A condition is an item of the summary, a comparison and a rating:

| Part | Values |
|---|---|
| item | `likelihood`, `effects`, `fix effort` |
| comparison | `<` less than, `<=` at most, `=` exactly, `>=` at least, `>` more than |
| rating of `likelihood`, lowest first | `very unlikely`, `unlikely`, `possible`, `likely`, `certain` |
| rating of `effects`, lowest first | `minor`, `moderate`, `serious`, `critical` |
| rating of `fix effort`, lowest first | `trivial`, `small`, `medium`, `large` |

- An item a rule does not mention can have any rating: `effects = minor and fix effort >= medium` skips minor problems with at least a medium fix, however likely. An item may appear twice in a rule to give a range.
- Upper and lower case are the same, and the spaces around `;` and the comparisons are optional.
- An empty value (`skip_objections_when=`) means that no objection is skipped.
- A value that does not follow the syntax, or that contains a rule no objection can meet (such as `likelihood < very unlikely`), is invalid as a whole: `kankan status` and `kankan doctor` report it and the default rules apply, as for the other settings.
- Like the other settings, it is listed with its description and default in both files, and a saved change applies without restarting anything: from the next time an implementer reads its task.

Projects that do not set it get the default rules when kankan is updated.

## 4. What the implementer comments

The review outcome comment gains the number of skipped objections, always present, and lists them:

> Review outcome: review_2.md by codex-gpt62sol-high: 5 objections, 1 not valid, 2 skipped
>
> Not valid:
> - 3. Missing check on the card title: the title is checked before this point.
>
> Skipped (reviewers: do not raise these again):
> - 4. Duplicate comment after a crash: likelihood unlikely, effects moderate, fix effort medium; rule `likelihood < possible and effects < serious and fix effort > small`
> - 5. Repeated parsing of the settings: likelihood likely, effects minor, fix effort large; rule `likelihood < certain and effects < serious and fix effort > medium`

- Each skipped objection is listed with its number and title in the report, its three ratings as the reviewer wrote them, and the rule it met. These are the reason why it was skipped.
- The total counts every numbered objection, skipped ones included. A skipped objection is not counted as not valid.
- The list of skipped objections, with its request to the reviewers, is left out when none is skipped.

When every objection of a report is skipped, the implementer has nothing to fix: it posts the outcome comment and hands the card on as usual, and the card goes to `Review`.

## 5. What the next reviewers do

A reviewer reads the outcome comments of the card. It does not raise again a problem that one of them lists as skipped, not even in other words or with other ratings. When the skipped problems are the only ones left, the review finds no problems and the card goes to `Integration`.

A skipped problem may be raised again in two cases:

- **A board member asked to fix it.** The user who disagrees with a skip writes a comment on the card naming the objection (for example "fix objection 4 of review_2.md"). The next implementer that works on the card fixes it. If the next agent of the card is a reviewer, it raises the problem in its report, quoting the request, and the implementer then fixes it whatever its ratings.
- **Changes made after the skip made it more likely or its effects worse.** The reviewer says in the objection what changed, and the implementer compares the new ratings with the rules as for any objection.

A correct objection that the implementer judged and left unfixed for another reason may still be raised again, as before.

## 6. What does not change

- The reviewer reports every problem it finds, with the same summary and scales. It does not apply the skip rules itself, so the first report still shows the user everything that was found.
- kankan attaches the reports and moves the card as before. It does not read the ratings or check what was skipped.
- The rules work through the default implementation and review skills. A repository that overrides one of them ([skills F§7](workflowskills_spec_functional.md#7-kankantune-overriding-and-extending-skills)) gets the behaviour its own skill describes. Card instructions ([workflow F§11](workflow_spec_functional.md#11-card-instructions)) prevail over the rules, for example "fix every objection of the reviews" under `## agent: impl`.
- Team review findings are judged as before: they have no ratings.

## 7. The user manual

The user manual describes, where it explains the review of a card, that the implementer skips the objections that meet the project's rules, where they are listed, how to ask for a skipped one to be fixed and how to change the rules or turn them off. Its configuration reference lists the setting, and the syntax of §3 is explained with examples.

## 8. Acceptance tests

1. In a project that does not set `skip_objections_when`, the implementer of a card is given the two default rules.
2. Setting `skip_objections_when=effects = minor and fix effort >= medium` gives the implementer that rule only, from the next time it reads its task and without a restart. A value in `config.local.properties` wins over one in `config.properties`. With an empty value the implementer is given no rule.
3. Each of these values is reported by `kankan status` and `kankan doctor`, and the default rules apply: an unknown item, an unknown comparison, a rating of another item's scale, an empty rule between two `;`, a condition without a rating, and `likelihood < very unlikely`.
4. `kankan skill show kankan-implementation` prints a skill that tells the implementer to compare the ratings of each objection with the rules before judging the report, to skip those that meet one unless a board member asked for the fix, and to post the outcome comment of §4.
5. `kankan skill show kankan-review` prints a skill that tells the reviewer not to raise a skipped problem again, with the two exceptions of §5.
6. Live check: with the default rules, a card comes back to `Implementation` with a report of three objections rated `unlikely`/`moderate`/`medium`, `possible`/`minor`/`large` and `likely`/`serious`/`small`. The implementer fixes only the third, the outcome comment counts 3 objections and 2 skipped and lists the two with their ratings and rules, and the next review raises neither of them. After a board member comments asking to fix the first, and the card is moved back to `Implementation`, the implementer fixes it.
7. The user manual explains the skipped objections and the syntax of the setting, and its configuration reference lists the setting with its default.

## 9. Out of scope

- A check by kankan of the ratings, of the skipped objections or of the outcome comment.
- An option on the card's `Workflow` checklist: card instructions cover a single card.
- Sending a card directly to `Integration` when every objection of a report was skipped.
- Skip rules for team review findings.
