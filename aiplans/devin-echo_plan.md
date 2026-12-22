# Plan: confirming what Devin received

Implements [devin-echo functional](../aispecs/devin-echo_spec_functional.md) and [technical](../aispecs/devin-echo_spec_technical.md). Each step starts with its failing tests. Commit once, after step 5. Run mypy and the focused tests during the steps, and the full suite once at the end.

Checked against `kankan-agents` at `fdbf2ff` (kankan 0.2.124): the devin-teamreview change merged there touches neither the echo and composer code nor `prompt_line`, and the tests and manual sections named below are unchanged. The installed Devin is still 3000.18.2 (b22fc24837bd).

## 1. Fixtures and fakes

- Capture the three 3000.18.2 screens of technical §5 from a real Devin in a private tmux server (`tmux -L <name>`, scratch folder, free model `swe-2-1-medium`), with the prompt of the existing `*devin_delivery*` fixtures. Remove the folder path from the captures. If the installed build is newer, record its version and compare its layout with technical §1 before going on. If Devin is unavailable, build the screens from the excerpts of technical §1 and say so in the handoff.
- `tests/launcher_fakes.py`: give `DraftTmux` a layout option: 3000.18 (default), 3000.17 and unknown (no mark kankan knows). Its `type` and `user_enter` update the session activity (technical §5), while kankan's own `paste` and `send_keys` do not, so `paste` must not go through the public `type`. Check that each caller of `type` means a person. `tests/test_launcher_resume.py` has its own transcript rows: use the new layout there and keep one old-layout case.
- `tests/fakes/fake_agent.py`: draw the 3000.18 layout and update its docstring and `tests/test_fake_agent.py`.

## 2. Read the echo in both layouts

- Tests in `tests/test_adapters_v2.py`: the matcher cases of technical §5 and the changed expectations it lists.
- `kankan/adapters.py`: the mark, the row helper and the whitespace-free comparison of technical §2. Leave `devin_composer` and its strict line breaks alone.

## 3. Confirm from a working composer

- Tests in `tests/test_adapters_v2.py` for `devin_working_composer`, and in `tests/test_launcher_delivery.py` for the unknown layout with and without terminal activity. `test_forward_activity_without_an_attributable_echo_does_not_confirm` uses a stand-in launcher: give it a ready screen and keep its meaning.
- `kankan/adapters.py` and `kankan/devindelivery.py`: technical §3.
- Cover the initial prompt, the resumed prompt and the forward in both known layouts, with a turn that ends before the next poll, a wrapped forward, and a forward with edited words. In `tests/test_launcher_resume.py`, cover the uncertain forward after a restart: not acknowledged by the working resume prompt, acknowledged by its own wrapped echo. Run `tests/test_unrecognized_screen.py` too, since it uses the same fake, and the Devin cases of `tests/test_launcher_stop.py` and `tests/test_suspension.py`. Check that the retry, manual-submit, give-back and stop tests pass without changes to their expectations, apart from those listed in technical §5.

## 4. Recognize a typed `resume`

- Tests: `last_submitted_prompt` in `tests/test_adapters_v2.py`, and a waiting Devin instance in `tests/test_resume_prompt.py`, for both layouts, with `resume` alone and as the last line of an answer, also after a blank line and with the first rows of the answer above the visible pane.
- `kankan/adapters_default.json`, `kankan/adapters.py` and `kankan/forward.py`: technical §4.

## 5. Documents, index and version

- `tests/test_acceptance_index.py`: add `devin-echo` (section 5; scenario 7 is a live check) and replace the renamed test in `devin-delivery` scenario 2.
- `docs/user-manual.md` §9.5: replace the two sentences on wrapped lines and the recovery comment. A wrapped reply is confirmed, and the recovery comment is for a delivery kankan reports as failed.
- `docs/adapter-notes.md`: add a "Devin 3000.18.2" section with the layout and bench results of technical §1. `docs/developer-manual.md` §3.5: the live check uses a reply wider than the pane, names devin-echo scenario 7 and is repeated when Devin's version changes.
- `aispecs/devin-delivery_spec_functional.md` §1 and `aispecs/devin-delivery_spec_technical.md` §2: add one line linking to devin-echo as the current rule. `aispecs/devin-harness_spec_technical.md` §2: update the `prompt_line` row. `aispecs/resume-prompt_spec_technical.md` §2: say that for Devin the whole marked block is read. Drop "(not implemented)" from the devin-echo titles.
- `aiknowledge/architecture.md`: update the `devindelivery` entry. Devin updates itself, so its screen layout can change without a kankan release.
- `kankan/VERSION`: the next free version. No board requirement changes.

## 6. Verification

- `.venv/bin/mypy` exits 0. The full suite passes with `setsid -w .venv/bin/python -m pytest -q -n 16 --dist worksteal`.
- Live check of functional test 7 on a disposable board, following [developer manual §3.5](../docs/developer-manual.md#35-live-run-with-real-agents) with the candidate build isolated from the development board. Record in the adapter notes the Devin version, the number of submissions and acknowledgements, and the time from `pane_write` to `prompt_delivered` in the log. On 2026-12-22 the user accepted the recorded run, in which the bot stood in for the board member, as sufficient for this card.

## Affected files

- `kankan/adapters.py`
- `kankan/adapters_default.json`
- `kankan/devindelivery.py`
- `kankan/forward.py`
- `kankan/instancestate.py`
- `kankan/launcher.py`
- `kankan/VERSION`
- `tests/launcher_fakes.py`
- `tests/fakes/fake_agent.py`
- `tests/fixtures/screens/*devin*`
- `tests/test_adapters_v2.py`
- `tests/test_launcher_delivery.py`
- `tests/test_launcher_resume.py`
- `tests/test_resume_prompt.py`
- `tests/test_fake_agent.py`
- `tests/test_acceptance_index.py`
- `docs/user-manual.md`
- `docs/adapter-notes.md`
- `docs/developer-manual.md`
- `aispecs/devin-echo_spec_functional.md`
- `aispecs/devin-echo_spec_technical.md`
- `aispecs/devin-delivery_spec_functional.md`
- `aispecs/devin-delivery_spec_technical.md`
- `aispecs/devin-harness_spec_technical.md`
- `aispecs/resume-prompt_spec_technical.md`
- `aispecs/workflowagents_spec_technical.md`
- `aiknowledge/architecture.md`
