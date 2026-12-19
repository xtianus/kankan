# Confirmation of setting choices — functional specification (not implemented)

This feature changes [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies), [setting-tree F§5](setting-tree_spec_functional.md#5-reaction-times), [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force) and [devin-harness F§8](devin-harness_spec_functional.md#8-setting-cards). The changes are listed in [§5](#5-changes-to-the-current-specification).

## 1. Scope and decisions

On a setting card, the user can complete a choice that names the type already in force. For example, they untick `+swe21medium` on the `devin` checklist of `Analysis Agents` and tick it again. kankan posts no comment, so the user cannot tell whether the choice was seen. The checklist does not name the model in full either. A level with a single option is chosen automatically and not shown ([setting-tree F§2](setting-tree_spec_functional.md#2-the-levels)). For example, every paid Gemini fusion lead in Devin's catalog is version `4`, variant `neon`, so the path of `devin-fgemini4neonswe21medium-medium` reads `paid`, `fusion`, `gemini`, `standard`, `medium`, `+swe21medium`, without `4` and without `neon`.

Decisions:

1. **The checklist stays as it is.** Levels with a single option stay hidden, for every harness.
   - Rejected: always showing the model levels as ticked items.
   - Rejected: adding a line that names the full type.
2. **A comment names the full types after every tick or untick of the user.** When the user's ticks and unticks on a setting card leave every type as it was, kankan now comments "unchanged; still using …" with the full type of every harness on the card ([§2](#2-the-confirmation-comment)). A change keeps its current "applied" comment, which already names the new type in full.
3. **The comment names every harness of the card, not only the one the user touched.** This matches the existing "fixed; still using …" comment, and it reads the same whichever checklist was edited.
4. **Other feedback stays as it is:** an invalid card, a repair, a model check, a cost refusal, and kankan's own writes ([§3](#3-what-stays-as-it-is)).

## 2. The confirmation comment

kankan judges a setting card as it does today ([agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies)): once the card has been untouched for 10 seconds, it reads the card while at least one instance runs, or at `kankan doctor`. A judgement now covers every tick and untick the user made on the card's checklists since the previous judgement, including several on different checklists. If there was at least one, and the card is valid ([agents F§4.2](workflowagents_spec_functional.md#42-validity), [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)), kankan posts exactly one comment:

| After the judgement | Comment |
|---|---|
| at least one harness has a new value in force | "applied: `<old>` → `<new>`, from the next task", as today, one change per harness whose value changed |
| every value in force is the same as before, and no checklist of the card is a choice in progress | "unchanged; still using `<type>`, `<type>`, …" |
| every value in force is the same as before, and a checklist is a choice in progress | nothing, as today |

- "Unchanged" lists the value in force of every harness on the card, each written in full and in the order of the card's checklists, for example "kankan: unchanged; still using `devin-fgemini4neonswe21medium-medium`, `claude-opus55-medium`, `codex-gpt62sol-medium`". The full name shows the levels that the checklist hides.
- On `Team Review Agents` and `Partner Agents` a harness whose value is none is left out of the list. When every harness is none, the comment is "unchanged; still using no teammate", the wording kankan uses for none today.
- While any checklist of the card is a choice in progress ([setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)), "unchanged" waits. kankan posts it at the first judgement after the user completes the choice, or empties it on an optional card, as long as no value changed. A choice in progress on a checklist the user did not touch delays the confirmation of the others in the same way.
- The comment is posted also when the checklists end exactly as they were, for example when the user unticks and re-ticks the same item before kankan reads the card.
- "Unchanged" changes nothing else. The values in force, the `Error` label and the instances stay as they are.
- The help text of every setting card adds one sentence: "kankan answers every completed choice with a comment naming the full types, also when nothing changed."

## 3. What stays as it is

- **An edit that leaves only choices in progress:** for example, an untick with no tick after it. Each harness keeps its value in force, and kankan posts nothing, as today ([setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force)). The tick that completes the path is confirmed at a later judgement.
- **An invalid card** gets the comment naming the problem and `Error`, as today. This includes edits the user makes together with kankan's rewrites, for example a renamed checklist.
- **A repair of an invalid card** gets the same comment as today. If a value changes, the card gets "applied: …". If no value changes, it gets "fixed; still using …", which already names every type in full. kankan posts no second comment.
- **Model checks and cost refusals.** An `Error` set because a type was rejected by its model check ([agents F§4.5](workflowagents_spec_functional.md#45-model-checks)) or refused for its cost ([devin-harness F§7](devin-harness_spec_functional.md#7-free-models)) follows its own rules.
  - Re-ticking the same type gets "unchanged; still using …" and does not remove that `Error`.
  - The cost acceptance comment is unchanged.
- **kankan's own writes post no "unchanged" comment.** These are:
  - creating cards and checklists;
  - seeds;
  - withdrawn types;
  - rewrites after a cost change;
  - the conversion of earlier boards;
  - the rewrites that answer each user step.

  They post the comments they post today. A `kankan up` naming the type already ticked still changes nothing and posts nothing ([agents F§4.4](workflowagents_spec_functional.md#44-seeds-and-kankan-up)).
- **A user edit that only touches other things on the card posts nothing:** a comment, a label, the description, the card's name, or an unticked item added by hand. kankan deletes such an item at its next rewrite ([setting-tree F§4](setting-tree_spec_functional.md#4-changing-the-choice)).

## 4. Acceptance tests

Each test runs with an instance running, so that kankan reads the setting cards. "Then" means after the next judgement that follows 10 seconds without activity on the card. A test of silence checks that judgement and the next one. `kankan status` shows the values in force.

1. `Analysis Agents` has `devin-fgemini4neonswe21medium-medium`, `claude-opus55-medium` and `codex-gpt62sol-medium` in force. The user unticks `+swe21medium` on the `devin` checklist and waits for the sidekick options to appear. Then they tick `+swe21medium` again. The card then gets "kankan: unchanged; still using `devin-fgemini4neonswe21medium-medium`, `claude-opus55-medium`, `codex-gpt62sol-medium`". The values in force and the running instances are unchanged, and the card gets no `Error`.
2. On the same card, the user unticks and re-ticks `medium` on the `claude` checklist within 2 seconds. The card then gets the same "unchanged" comment as in test 1.
3. The user moves `codex` from `codex-gpt62sol-medium` to `codex-gpt62terra-high`. Before the next judgement, they also untick and re-tick `+swe21medium` on `devin`. The card then gets one comment: "kankan: applied: `codex-gpt62sol-medium` → `codex-gpt62terra-high`, from the next task".
4. The user unticks `sol` on `codex` and stops there. No comment is posted, and `kankan status` shows the choice in progress, as today. Later the user ticks `sol` and `medium` again, and the card then gets "unchanged; still using …".
5. The user ticks two efforts on `claude`. The card gets the invalid-checklist comment and `Error`. The user then unticks the effort that is not in force, and the card gets "kankan: fixed; still using …" and no "unchanged" comment.
6. `kankan up` naming the types already ticked posts no comment on the setting cards. When an offered type is withdrawn, the rewrite of its checklist ([agents F§4.6](workflowagents_spec_functional.md#46-withdrawn-combinations)) posts its usual comment and no "unchanged" comment.
7. The user writes a comment on `Analysis Agents`. kankan posts nothing.
8. On `Team Review Agents`, `claude` and `codex` have a type each and the `devin` checklist is empty. The user ticks `paid` on `devin` and then unticks it, so the checklist is empty again. The card then gets "unchanged; still using …" naming the `claude` and `codex` types only.

## 5. Changes to the current specification

- [agents F§4.3](workflowagents_spec_functional.md#43-when-a-change-applies): a judgement that follows the user's ticks or unticks and leaves every value in force as it was is commented "unchanged; still using …" ([§2](#2-the-confirmation-comment)).
- [setting-tree F§5](setting-tree_spec_functional.md#5-reaction-times): a step that completes a type, or empties an optional checklist, gets a comment also when the type is unchanged.
- [setting-tree F§6](setting-tree_spec_functional.md#6-validity-and-the-value-in-force): two rows of the table add the "unchanged" comment of [§2](#2-the-confirmation-comment) when the value in force stays the same. They are "a complete path naming an offered type" and the optional cards' "empty".
- [devin-harness F§8](devin-harness_spec_functional.md#8-setting-cards): the path still hides levels with a single option, and the comments on the card name the full type.

## 6. Out of scope

- Showing single-option levels on the checklists, or a separate line naming the type.
- Comments on choices in progress.
- Changing the wording of the existing "applied", "fixed", invalid, model-check and cost comments.
