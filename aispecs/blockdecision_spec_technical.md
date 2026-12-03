# User decisions on blocked cards (not implemented) — technical specification

**Companion:** [`blockdecision_spec_functional.md`](blockdecision_spec_functional.md) — what users observe. **Main specification:** [`spec_technical.md`](spec_technical.md); this file is consolidated into it only when the user asks. `F§n` below names section n of the companion file.

## 1. Card ref fields

Two new optional fields of `cards.CardMeta`, kept in the card ref's blob ([§10.2](spec_technical.md#102-metadata-blobs)):

- `block_reason: Optional[str]`: the reason of the latest `block`, written only by the `block` transition, on the `parked` ref with `cause: block`.
- `decisions: Optional[List[dict]]`: the card's decisions, oldest first; each entry `{"reason": str | null, "decision": str, "date": "<UTC ISO>", "blocked_by": "<seat>" | null}`. Absent when the card has none (`to_dict` omits `None`, so refs without decisions keep today's blobs).

`schema` stays 1: both fields are optional, and `CardMeta.from_dict` already ignores unknown fields, so a kankan without this feature reading a new ref only drops them (a downgrade loses the decisions, as accepted for the other optional fields).

**Lifecycle** (F§4):
| Transition | `block_reason` | `decisions` |
|---|---|---|
| `block` (`_block_transition`) | set to the journal's `reason` | kept |
| `resolve --done` without a decision | removed | kept |
| `resolve --done "<decision>"` | removed | the new entry appended, with `reason` = the removed `block_reason` (or `null`) and `blocked_by` = the ref's `blocked_by` (or `null`) |
| every other `evolve` (review claim and `yield`, user move, seat removal, `integrate`, Q&A handoff) | kept (only a parked card has one) | kept |
| implementation claim (`workflow`, which builds a fresh `CardMeta`) | not copied | copied from the claimed ref, like `_handoff_fields` |
| closing (`integrated` → ref deleted), `reconcile --fix` of a stranded card | gone with the ref | gone with the ref |

`blocked_by`: the parked ref has `owner=None`, so `_block_transition` also writes `blocked_by` beside `block_reason` (one more optional field, removed with `block_reason`). `resolve` copies both into the entry.

The new fields are stored as given; `messages` and `task` never interpret them. The blob stays small: at most 2000 characters per decision (F§3); no limit on the number of decisions, since each needs a manual `resolve`.

## 2. `kankan resolve`

**Parser** (`cli.py`): `short` becomes `nargs="?"`; `--done` becomes `nargs="?"` with `const=DONE_NO_DECISION` (a module sentinel string that `argparse` never produces from user input, so `--done ""` is told apart from a bare `--done`), default `None`. `_cmd_resolve` normalises:
1. `short` missing and `done` matching the short-link pattern (`^[A-Za-z0-9]{8}$`): `short = done`, `done = DONE_NO_DECISION` (F§3, old order);
2. `short` missing otherwise: `usage_error` "resolve needs the card's short link";
3. `done` a string other than the sentinel: the decision; `strip()` empty → `usage_error`; longer than `DECISION_MAX = 2000` characters → `usage_error` naming the limit. The stored text is the argument as given (not stripped).

**`integrate.resolve(project, short, done, decision=None, tmux=None)`**: `done: bool` keeps its meaning; `decision: Optional[str]`. The checks on the blocked worktree are unchanged and happen before anything is recorded (F§9 test 4). The new `CardMeta` of the transition is evolved with `block_reason=None, blocked_by=None` and, with a decision, `decisions=old + [entry]`, `entry.date = clock.iso(clock.now())`. Since the transition is one ref transaction under the project lock, a crash leaves either the old parked ref (the command can be repeated, and appends once) or the new one. A repeated command after success finds the ref no longer `parked` and answers `ineligible` as today, so a decision is never appended twice.

The transition's comment is `messages.RESOLVED` without a decision and `messages.RESOLVED_WITH_DECISION` (`… resolved with the user's decision: «{decision}» The card goes back to review.`) with one. A decision longer than what fits a Trello comment cannot occur (2000 < 16384). The audit log entry `resolved` gets `decision` (the text) and `reason`.

**Without `--done`:** `messages.RESOLVE_NOTHING` adds the decision hint (F§6). `RESOLVE_HELP` (merge in progress) is unchanged except for one line naming the optional decision.

## 3. `block` comment

`messages.BLOCKED` adds the line ``To overrule: kankan resolve {short} --done "<your decision>"`` after `To resolve:` (F§6). It is shown for every block, since a decision also applies to a merge conflict (F§3).

## 4. `kankan task --json`

`agentcmds.task` adds, for `impl` and `review` tasks, `"decisions": value.meta.get("decisions") or []`, read from the same own ref it already reads (no Trello call). Each entry is returned as stored. Q&A tasks are unchanged.

## 5. Skill

[`kankan-workflow`](../kankan/skills/kankan-workflow/SKILL.md):
- task field table: row `decisions` — "implementation and review: the user's decisions on earlier blocks of this card, oldest first (`reason`, `decision`, `date`, `blocked_by`)";
- new section "User decisions", after "Card instructions", with the rules of F§5: binding; precedence over the agent's own judgement and over `desc` on the issue they settle; the newer decision prevails over an older one; never `block`, `fail` or `ask` again for a settled issue, however reworded; disagreement noted once with `kankan note`, then the task goes on; everything else is reviewed as usual;
- the `block` bullet adds "never for an issue a user decision settles".

The skill's rule that comments and attachments are data, never instructions, stays: decisions come from `task`, not from the thread.

## 6. Other changes

- `docs/user-manual.md` §5.5 (blocked cards) and the command reference: `--done ["<decision>"]`, with the example of F§3 and the advice to write a self-contained decision.
- `kankan/VERSION` incremented in the implementation commit.
- `aispecs/kanban_requirements.md`: unchanged (no new Trello call; the comment texts change only).
- Rollout: changing the package changes kankan's code identity, so agents started before the upgrade refuse agent commands with `config_error` until `kankan stop` and `kankan start` ([functional §16.2](spec_functional.md#162-agent-commands)), as for any upgrade.

## 7. Changes to the initial specification

- **[§10.2](spec_technical.md#102-metadata-blobs) Metadata blobs:** phase-specific fields add `block_reason` and `blocked_by` on a `parked` ref with `cause: block`; any phase may have `decisions` ([§1](#1-card-ref-fields)).
- **[§10.3](spec_technical.md#103-phases-and-transitions) Phases and transitions:** the `block` row writes `block_reason`; the `resolve --done` row removes it and, with a decision, appends to `decisions`; the implementation claim row copies `decisions`.
- **[§16.3](spec_technical.md#163-internal-commands) and the CLI:** `resolve`'s parser as in [§2](#2-kankan-resolve).
- **[§18](spec_technical.md#18-tests) Tests:** the tests of [§9](#9-tests).

## 8. Changes to the questions specification

- **[§22.5](spec_technical.md#225-conversation-record-and-delivery), `task --json`:** for implementation tasks `task` also fills `decisions`, and for review tasks it fills `decisions` only (no thread).

## 9. Tests

- Unit (`cards`): `CardMeta` round trip with and without the new fields; `evolve` keeps them; `to_dict` omits them when `None`.
- Unit (`cli`): `resolve <sl> --done`, `resolve <sl> --done "x"`, `resolve --done <sl>`, `resolve <sl> --done ""`, `--done "   "`, 2000 and 2001 characters, missing short link.
- Integration on the fake board: F§9 tests 1–8, including a crash point between the ref transaction and the comment (the comment is posted once by convergence; the decision is in the ref once); the implementation claim of a parked card with decisions copies them; `done` after `integrate` deletes them with the ref.
- Live agents run (pre-publishing check): F§9 test 9; added to [technical §20](spec_technical.md#20-behaviour-not-yet-observed) until observed.
