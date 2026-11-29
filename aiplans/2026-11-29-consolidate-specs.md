# Consolidation of the specification files

Card: [Consolidate specs](https://trello.com/c/9rvgZHav). All `aispecs/*_spec_functional.md` files are consolidated into [`aispecs/spec_functional.md`](../aispecs/spec_functional.md) and all `aispecs/*_spec_technical.md` files into [`aispecs/spec_technical.md`](../aispecs/spec_technical.md), with no duplication and no history. The original files stay for the reviewer, who checks the new pair against them and then deletes them. `aispecs/kanban_requirements.md` and `aispecs/proposals/` are not specification pairs and stay as they are.

## Numbering

- Chapters 1–20 keep the initial pair's numbering, so every `spec §n` reference in the code stays valid. As before, the two files share that numbering: a number missing in one file lives in the other.
- Each feature's "Changes to the initial specification" chapter is folded into the initial sections it changed, and its "Changes to other feature specifications" chapter into the chapters of those features; then those chapters are dropped.
- Each feature keeps its body as a chapter from 21 onwards, in both files under the same number and title. Its sections keep the feature's own numbers, numbered separately in each file, so a reference to them names the file: functional §21.2, technical §21.2. Dropped chapters leave gaps in the numbering.
- Status lines, dates, plan and review links, "Base", "Companion" and "Split rule" headers are dropped. The outstanding release observations are kept once, in §20 of the technical file.

| Chapter | Feature (old pair) | Functional sections dropped | Technical sections dropped |
|---|---|---|---|
| 21 Board settings | `boardsettings_spec_*` | §4 (folded) | §4 (folded); its test strategy bullets became the new technical §21.5 Tests |
| 22 Questions (Q&A) | `questions_spec_*` | §6, §7 (folded); tests 9 and 13 removed (replaced by pool tests 1, 6, 14); its single-seat text rewritten for the pool | §10, §11 (folded); "Replacement" replaced by the pool's type change |
| 23 Card instructions | `cardinstructions_spec_*` | §7, §8 (folded) | §9, §10 (folded) |
| 24 Stop all and start | `stopall_spec_*` | §7 (folded) | §7 (folded); §6 kept as "Supporting code", in present tense |
| 25 Takeover cleanup | `takeover_spec_*` | §5 (folded) | §5 (folded) |
| 26 Destroy | `destroy_spec_*` | §8 (folded) | §9 (folded); §7 kept as "Supporting code", in present tense, without its history bullets |
| 27 Seat commands | `seat_spec_*` | §7 (folded); §4 moved to functional §22.3.1 | §10 (folded) |
| 28 Board reader | `boardreader_spec_*` | §7 (folded) | §12, §13 (folded) |
| 29 Q&A agent pool | `qapool_spec_*` | §9, §10 (folded) | §13, §14 (folded) |
| 30 Alerts (not implemented) | `alerts_spec_*` | none: its changes stay stated as future changes | none |
| 31 Unexpected dialogs and logged-out agents (not implemented) | `dialogs_spec_*` | none: its changes stay stated as future changes | none |
| — | `version_spec_*` | folded into functional §16.1 | folded into technical §16.3 |

Acceptance tests of a feature stay in its chapter, at their original section number; §18.3 points to them and gains test 42 (`kankan --version`).

## Checks done

- Every markdown link and anchor of the new pair, `AGENTS.md`, `README.md`, `docs/`, `aiknowledge/`, `kanban_requirements.md` and the proposals resolves (except five links of `proposals/agentinstructions_spec_*` that were already broken).
- Every `§` reference in `kankan/`, `tests/` and the documents resolves to a heading of the new pair, except step and test numbers written after a section (`F§26.3.7` is step 7 of functional §26.3), as before.
- Against the code: CLI commands and flags (`cli.py`: `skill install`, `adapter check --type`, `purge-remote --remote` and the hidden `tick` were missing and were added), configuration keys (`config.py`), exit codes (`errors.py`), state files under `<gcd>/kankan/` (`up.lock`, `qa-lifecycle.lock`, `reconcile.json`, `blocks/`, `bin/` were missing and were added), the board reader's use by `destroy` and the settings read, stale `file.py:line` references removed from the seat chapter.

- Content: the backticked tokens of the old files missing from the new pair are only superseded forms (`kankan stop <seat>`, the single-seat pattern `^[a-z]+-([0-9]+|qa)$`, `qa.replace_seat`), history and stale `file.py:line` references.
- The full test suite passes except four tests that fail for environmental reasons: three `tests/test_build.py` tests fail identically on an untouched checkout of the base commit with the shared venv, and `tests/test_seats.py::test_agent_env_missing` fails only inside a live seat worktree, whose `kankan-agent.json` it finds.

## Left for the reviewer

- Delete `aispecs/initial_spec_*`, `aispecs/<feature>_spec_*` and `aispecs/version_spec_*` after checking the new pair against them, and drop the sentence of `AGENTS.md` that mentions them.

## Reference rewriting

| Old reference | New reference |
|---|---|
| initial §n, spec §n (initial numbering) | §n (unchanged) |
| `<feature>` F§n / functional §n | functional §(chapter).n |
| `<feature>` T§n / technical §n | technical §(chapter).n |

References in `kankan/`, `tests/`, `docs/`, `README.md`, `aiknowledge/`, `AGENTS.md` and `aispecs/kanban_requirements.md` are rewritten to the new numbering; `user manual §` and `developer manual §` references are not touched. `aiplans/` are historical and keep their references.
