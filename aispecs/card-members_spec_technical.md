# Card members only when asked for — technical specification

Implements [card-members F](card-members_spec_functional.md). Changes [workflow T§20.1](workflow_spec_technical.md#201-members-and-mentions), the control card's creation in [workflow T§15.6](workflow_spec_technical.md#156-control-cards), the `Login` card in agents T ([workflowagents_spec_technical.md](workflowagents_spec_technical.md)) and the settings table of [operations T§2.5](workflowops_spec_technical.md#25-settings).

## 1. The setting

**Implements F§2.** A row of `tune.SETTINGS`, in the section `Board` after `list_prefix`:

| Section | Key | Values | Default | Local |
|---|---|---|---|---|
| Board | `add_card_members` | `yes`, `no` | `no` | |

Kind `bool`, description in `messages.TUNE_DESCRIPTIONS`. Reading, invalid values, the lines `init` and `doctor` add to both files and the report of problems follow from the table, without new code. `Settings.get` is read at each use, so an edit applies from the next moment at which card members are due.

## 2. Adding card members

**Implements F§2.** `notify.ensure_members(project, card_id, *, always: bool = False)` first checks the setting: with `add_card_members` off and `always` false it returns `True` (nothing more is due) without any Trello request. Otherwise it works as today, including the member history check that keeps an emptied card empty.

| Caller | Card | Change |
|---|---|---|
| `activation.finish`, step `members` | assigned card | none: follows the setting. The step counts as done when the setting is off, so `claim` is not postponed |
| `normalize` | normalized card | none: follows the setting |
| `cardsections_feedback` | card with invalid headings | none: follows the setting |
| `settings_setup.ensure_alerts_card` | `Alerts` | passes `always=True` |
| `boardsettings.ensure_list_members` | cards of the `kankan` list | renamed `ensure_alerts_members`: only open cards named `messages.ALERTS_TITLE`, with `always=True` |
| `boardsettings.drain_actions` | setting cards | call removed |
| `login.Coordinator.ensure_card` | `Login` | call removed |
| `controlcards` (creation) | `Integration <branch>` | call removed |

`alerts._find_card` adds the card members of an `Alerts` card it creates by itself and does not change.

`ensure_alerts_members` keeps `members_done` in `board-settings.json`, now for `Alerts` cards only: a card is recorded when nothing more is due, a card on which nobody could be added is tried again at the next read (after a partial failure the people already added count as its card members, as today), and the IDs of other cards that an earlier version recorded are dropped at the first write. The file's format stays the same, so an earlier version can still read it. The card's name is compared directly: `Alerts` has no fast-poll window, hence no title indicator.

## 3. Mentions

**Implements F§3.** `notify.mention` does not change: it already gives nothing for a card that has or had card members and otherwise the creator or the admins, whatever the setting. What changes is which comments call it.

**One helper.** `notify.with_mention(project, card_id, text, room=None)` returns the text followed by a blank line and the mention, or the text alone when there is none. The mention is a paragraph of its own, because several of these texts end with an indented screen excerpt. With `room`, the text (never the mention) is cut so that the whole fits. `agentcmds._with_mention` is replaced by it, and the calls `fit(_with_mention(…))` of `agentcmds._label_and_wait` and `blocks` (two) pass the room instead: today a text cut at the limit loses its mention. `agentcmds.fit` and the helper share one cutting function and the marker `TRUNCATED`.

**Comments that gain it:**

| Comment | Where |
|---|---|
| every comment that goes with a label (`startup`, `inactivity`, `delivery`, uncertain forward, resume refusals, `main_moved`, `convergence`, `qa_commit`) | `labels.set_label`: with a `comment`, it applies `with_mention` with the room, unless called with the new keyword `mention=False` |
| `TESTS_FAILED` when the card goes to `Blocked` | `integrate._return_card`, with the room; not for the returns to `Implementation` |
| `PUSH_FAILED` | `integrate.publish` |
| `LOGIN_OUT`, `LOGIN_REFUSED_AGAIN`, `LOGIN_EXPIRING`, `LOGIN_ATTEMPT_FAILED`, `LOGIN_ATTEMPT_EXPIRED` | `login.Coordinator.post(text, op_id, mention=False)` with `mention=True`; `end_attempt` passes it for the operations `failed` and `expired` |

Doing it in `set_label` makes the mention the rule for any later `Error` with a comment. The callers whose text already has a mention pass `mention=False`: `dispatcher._label_reports`, `dispatcher._branch_reports` and `agentreports` (their text comes from `normalize.notifying`, computed before the project lock and also used by their branch without the label). `codecheck` and `screenwatch` call `set_label` without a comment and add the mention themselves: no change.

**Failures and cost.** `notify.mention` never raises a Trello error: a failed read falls back to the recipients, then to no mention, and the comment is still posted. The op-id marker stays last in the comment, so `comment_once` finds an earlier comment whatever its mention. A mention costs up to three reads (the card, its member history, its creator). `set_label`, `integrate.publish` and the `Login` card's `post` pay them once per comment: they give `comment_once` its text as a function, called only when the comment is not there yet. The other callers work out the mention first and pay for it again when they repeat a comment, which they do only after an interruption or a failed request. `_return_card`, `convergence` and the setting of the label may run them under the project lock, as `blocks` and `normalize` already do.

## 4. Board requirements

[kanban_requirements.md](kanban_requirements.md) changes in the same commit. No endpoint is added or dropped.

- **B6, M9:** card members are added to the cards in the workflow lists when `add_card_members` is on, and to `Alerts`.
- **M3:** mentions are the normal way to reach the user on cards without card members, no longer a fallback.
- **M8:** needed for cards with card members and for the `Alerts` card; dependency and overlap waits reach only card members.

## 5. Test strategy

Offline tests with the fake Trello server. `bind_project` keeps the default (`no`), so the whole suite runs with the setting off; the tests about adding card members pass `add_card_members=True`.

- `tests/test_tune_settings.py`: the row, its default, the number of settings; `true` is reported by `Settings.problems()`, which `status` and `doctor` print, and counts as `no`; the local file wins.
- `tests/test_notify.py`: `ensure_members` with the setting off makes no request, with `always` adds; `with_mention` for a card without, with and formerly with card members, and with a text longer than the room.
- `tests/test_labels.py`: a label's comment gets the mention once; `mention=False` leaves the text alone.
- Per caller: activation, normalization and invalid headings with both values; `kankan` list cards after `init`, a settings poll, a login and a control card's creation, with both values; `Alerts` in each case.
- Changing the setting while a project is open: off, a card is assigned and gets nobody; on, the same card gets card members at its next assignment and the setting cards still get nobody; off again, it keeps them and a later card gets nobody.
- Per comment of §3: the mention on a card that never had card members. For the third test failure also a summary longer than a comment.
- The [acceptance index](../tests/test_acceptance_index.py) gets the entry `card-members`, one entry per numbered test of F§4.
