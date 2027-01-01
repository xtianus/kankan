"""The input lines of the harnesses kankan resumes, parsed from captured screens (auto-resume technical §3 and §11).
The typing itself runs through a launcher in ``test_auto_resume.py`` and through a real pane in ``test_tmux.py``."""
from datetime import datetime
from pathlib import Path

import pytest

from kankan import adapters, auto_resume as recovery, messages, resume_input

SCREENS = Path(__file__).parent / "fixtures" / "screens"
NOW = datetime(2026, 12, 31, 20, 0).astimezone()
SUSPEND = messages.SUSPEND_REQUEST.format(reason=messages.SUSPEND_REASONS["hold"])
TEXTS = (resume_input.PROMPT, resume_input.USAGE, SUSPEND, "fix it")

# name: (idle, working, the text the input line holds, the echoes of `resume` or, for Devin's report, of `/usage`)
CODEX = {
    "ready__codex_ruled_idle": (True, False, None, 0),
    "limit__codex_limit_padded_composer": (True, False, None, 0),
    "limit__codex_usage_limit_ruled": (True, False, None, 0),
    "limit__codex_usage_limit_ruled_narrow": (True, False, None, 0),
    "ready__codex_error_429": (True, False, None, 0),
    "ready__codex_error_500": (True, False, None, 0),
    "ready__codex_error_503": (True, False, None, 0),
    "ready__codex_error_529": (True, False, None, 0),
    "ready__codex_error_capacity": (True, False, None, 0),
    "ready__codex_error_content_filter": (True, False, None, 0),
    "ready__codex_error_stream_closed": (True, False, None, 0),
    "ready__codex_error_stream_failed": (True, False, None, 0),
    "ready__codex_error_after_resume": (True, False, None, 1),
    "ready__codex_error_then_answer": (True, False, None, 1),
    "unknown__codex_draft_resume": (False, False, resume_input.PROMPT, 0),
    "unknown__codex_draft_home": (False, False, "fix it", 0),  # the cursor at the start of the draft
    "unknown__codex_draft_suspend_80": (False, False, SUSPEND, 0),
    "unknown__codex_draft_suspend_200": (False, False, SUSPEND, 0),
    "working__codex_resume_echo": (False, True, None, 1),
}
DEVIN = {
    "ready__devin_ruled_idle": (True, False, None, 0),
    "ready__devin_usage_report": (True, False, None, 1),
    "ready__devin_usage_exhausted": (True, False, None, 1),  # the quota notice scrolled off
    "limit__devin_quota_exhausted": (True, False, None, 0),
    "unknown__devin_draft_resume": (False, False, resume_input.PROMPT, 0),
    "unknown__devin_usage_typed": (False, False, resume_input.USAGE, 0),  # with the suggestion row
    "working__devin_thinking": (False, True, None, 1),
}
CASES = [("codex", name, *expected) for name, expected in CODEX.items()] \
    + [("devin", name, *expected) for name, expected in DEVIN.items()]


def read(name):
    return (SCREENS / f"{name}.txt").read_text(encoding="utf-8")


def parse(harness, name):
    return resume_input.LAYOUTS[harness].parse(read(name))


def classify(git_repo, harness, name):
    adapter = adapters.load_adapter(git_repo, harness, names=False)
    return adapters.classify(adapter, read(name), 30, NOW)


@pytest.mark.parametrize("harness,name,idle,working,held,echoes", CASES, ids=[case[1] for case in CASES])
def test_parse_the_captured_screens(git_repo, harness, name, idle, working, held, echoes):
    """auto-resume F§7 tests 1-4 rely on these: the idle, draft, working and echo states of each input line, and the
    state the adapter gives the screen, which is the prefix of its file's name."""
    screen = parse(harness, name)
    assert screen.composer is not None and screen.selected is None
    assert (screen.idle, screen.working) == (idle, working)
    assert [text for text in TEXTS if screen.holds(text)] == ([] if held is None else [held])
    assert screen.blank() == (held is None)
    sent = resume_input.USAGE if name.startswith("ready__devin_usage") else resume_input.PROMPT
    assert len(screen.echoes(sent)) == echoes
    assert classify(git_repo, harness, name).state == name.split("__")[0]


def test_every_new_captured_screen_is_covered():
    patterns = ("*codex_error*", "*codex_ruled*", "*codex_draft*", "*codex_resume_echo*", "*codex_usage_limit_ruled*",
                "*devin_ruled*", "*devin_usage*", "*devin_quota*", "*devin_draft_resume*")
    found = {path.stem for pattern in patterns for path in SCREENS.glob(f"{pattern}.txt")}
    assert found and found <= {*CODEX, *DEVIN}


@pytest.mark.parametrize("harness,name,below", [
    ("codex", "ready__codex_error_after_resume", "■ unexpected status 503"),
    ("codex", "ready__codex_error_then_answer", "• All done."),
    ("devin", "ready__devin_usage_report", " Usage"),
])
def test_the_rows_below_an_echo_are_the_answer(harness, name, below):
    """auto-resume F§7 test 1: what follows the submitted text, its own row apart, proves the turn."""
    text = resume_input.USAGE if harness == "devin" else resume_input.PROMPT
    assert parse(harness, name).below_echo(text)[0].startswith(below)


@pytest.mark.parametrize("harness,rows", [
    ("codex", ["› kankan: commit your work in progress and run", "  `kankan yield`; the card was put on HOLD.", "",
               "• Done."]),
    ("devin", ["┃ kankan: commit your work in progress and run        20:43",
               "┃ `kankan yield`; the card was put on HOLD.", "", "● a hint", " Done."]),
    ("agy", ["─" * 40, "> kankan: commit your work in progress and run", "└ a hint", " Done."]),
])
def test_a_wrapped_echo_of_the_request_is_found_and_skipped(harness, rows):
    """auto-resume F§7 test 8: the request's echo wraps; neither its rows nor a hint of the harness is an answer."""
    screen = resume_input.Screen(resume_input.LAYOUTS[harness], tuple([*rows, "", "─" * 40]),
                                 resume_input.Composer(len(rows) + 1, ("x",)))
    assert len(screen.echoes(SUSPEND)) == 1
    assert [row.strip() for row in screen.below_echo(SUSPEND)][-1].endswith("Done.")
    assert len(screen.below_echo(SUSPEND)) == 1
    assert screen.echoes(resume_input.PROMPT) == []


@pytest.mark.parametrize("harness,name", [("codex", "ready__codex_ready"), ("devin", "logged_out__devin_login_method")])
def test_a_screen_without_the_input_line_has_no_composer(harness, name):
    """auto-resume F§7 test 15: nothing is typed into a screen that is not recognized."""
    screen = parse(harness, name)
    assert screen.composer is None and not screen.blank() and not screen.holds(resume_input.PROMPT)


def test_a_transcript_rule_is_no_composer_of_codex():
    text = read("ready__codex_ruled_idle").replace("› Ask Codex", "  Ask Codex")
    assert resume_input.LAYOUTS["codex"].parse(text).composer is None


@pytest.mark.parametrize("harness,idle,draft", [
    ("codex", "ready__codex_ruled_idle", "unknown__codex_draft_resume"),
    ("devin", "ready__devin_ruled_idle", "unknown__devin_draft_resume"),
])
def test_the_guard_patterns_match_the_captured_screens(harness, idle, draft):
    """auto-resume T§4: before the paste the idle row is at its place; before the submit key it is gone and the row of
    a short text is pinned. The cursor is at the input line's start, then behind the text."""
    layout = resume_input.LAYOUTS[harness]
    paste = resume_input.make_step("paste", layout.parse(read(idle)))
    assert [row > 0 for _, row in paste.checks] == [True]
    assert paste.cursor is not None and paste.cursor[0] == 2
    submit = resume_input.make_step("submit", layout.parse(read(draft)))
    assert submit.checks[0][0].startswith(f"^{layout.marker} {resume_input.PROMPT}")
    assert [row > 0 for _, row in submit.checks] == [True, False]  # the pinned row, then no empty input line
    assert submit.cursor == (2 + len(resume_input.PROMPT), paste.cursor[1])


def test_wrapped_suspension_checks_the_footer_when_the_rules_match():
    screen = parse("codex", "unknown__codex_draft_suspend_80")
    step = resume_input.make_step("submit", screen, SUSPEND)
    assert step.valid
    assert len(step.checks) == 2 + len(screen.composer.text)


@pytest.mark.parametrize("progress,working", [
    ("• It shows Working (0s • esc to interrupt)", False),
    ("• Reconnecting... waiting for network (13s • esc to interrupt)", True),
    ("• Working (13s • esc to interrupt) · 1 background terminal running · /ps to view · /stop to close", True),
    ("• Working (13s • esc to interrupt) · 1 background te", True),
])
def test_codex_recognizes_current_progress(progress, working):
    text = read("working__codex_resume_echo").replace("• Working (0s • esc to interrupt)", progress)
    screen = resume_input.LAYOUTS["codex"].parse(text)
    assert screen.working is working
    assert screen.idle is not working


@pytest.mark.parametrize("character", [",", "#", "}"])
def test_suspension_guard_accepts_special_characters_in_status(character):
    text = read("unknown__codex_draft_suspend_80").replace("fixture-model default", "fixture" + character + "model")
    screen = resume_input.LAYOUTS["codex"].parse(text)
    step = resume_input.make_step("submit", screen, SUSPEND)
    assert step.valid
    assert any(character in pattern and row > 0 for pattern, row in step.checks)


def test_devin_wrapped_suspension_checks_the_footer_when_the_rules_match():
    text = read("unknown__devin_draft_resume")
    first, second = SUSPEND.split(" run ", 1)
    text = text.replace("❭ resume", "❭ " + first + " run\n  " + second)
    screen = resume_input.LAYOUTS["devin"].parse(text)
    assert screen.holds(SUSPEND)
    step = resume_input.make_step("submit", screen, SUSPEND)
    assert step.valid
    assert len(step.checks) == 2 + len(screen.composer.text)


@pytest.mark.parametrize("name,token", [
    ("limit__codex_usage_limit", "7:05 PM"),
    ("limit__codex_limit_padded_composer", "7:04 PM"),
    ("limit__codex_usage_limit_ruled", "9:49 PM"),
    ("limit__codex_usage_limit_ruled_narrow", "9:49 PM"),
])
def test_the_token_of_a_codex_limit(git_repo, name, token):
    """auto-resume F§7 test 1: the reset of a wrapped row, without the rest of the screen."""
    assert recovery.window_token(classify(git_repo, "codex", name).resume_window) == token


@pytest.mark.parametrize("window,token", [
    ("■ You’ve hit your usage limit. Try again at 9:45 PM.", "9:45 PM"),
    ("or try again at 7:04 PM. › Ask Codex to do anything · 5h 10% left", "7:04 PM"),
    ("resets in 1d 13h", "in 1d 13h"),
    ("Your limit resets Jan 6 at 3:16 AM (UTC).", "Jan 6 at 3:16 AM (UTC)"),
    ("■ You’ve hit your usage limit. Ask your workspace owner for more credits.", None),
    (None, None),
])
def test_window_token(window, token):
    assert recovery.window_token(window) == token


@pytest.mark.parametrize("harness,layout", [("agy", "agy"), ("agy3p", "agy"), ("codex", "codex"), ("devin", "devin"),
                                            ("claude", None)])
def test_layouts_go_by_program(harness, layout):
    """auto-resume F§7 test 13: Claude Code has no layout, so nothing is typed into it."""
    assert resume_input.layout(harness) is resume_input.LAYOUTS.get(layout)
