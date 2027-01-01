"""Harness usage (harness-usage T§2-§5, T§9): the parsers, the two reading protocols, the cache and its scheduling."""
import json
import os
import subprocess
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kankan import boardsettings, clock, login, usage
from kankan.adapters import load_adapter
from kankan.tmux import Tmux
from tests.helpers import bind_project, enable_devin

usage_read = usage.read

FIXTURES = Path(__file__).parent / "fixtures" / "usage"
NOW = datetime(2026, 12, 24, 10, 36, tzinfo=timezone.utc)


def stamp(*args: int) -> float:
    return datetime(*args, tzinfo=timezone.utc).timestamp()


# ---------------------------------------------------------------------- parsers

def claude_answer(result=None, **changes):
    data = json.loads((FIXTURES / "claude.json").read_text())
    if result is not None:
        data["result"] = result
    data.update(changes)
    return json.dumps(data)


def test_claude_answer_gives_both_windows():
    windows = usage.parse_claude(claude_answer(), NOW)
    assert windows == {"short": {"name": "5h", "used": 32.0, "resets_at": stamp(2026, 12, 24, 11, 30)},
                       "week": {"name": "week", "used": 2.0, "resets_at": stamp(2026, 12, 31, 10)}}


def test_claude_missing_lines_other_models_high_values_and_resets_of_the_next_year():
    result = "Current week (all models): 130% used · resets Jan 2, 11am (Europe/Rome)\nCurrent week (Opus): 5% used"
    assert usage.parse_claude(claude_answer(result), NOW) == {
        "short": None, "week": {"name": "week", "used": 100.0, "resets_at": stamp(2027, 1, 2, 10)}}
    assert usage.parse_claude(claude_answer("Current session: 0% used"), NOW)["short"]["resets_at"] is None
    assert usage.parse_claude(claude_answer("nothing here"), NOW) == {"short": None, "week": None}


@pytest.mark.parametrize("answer", ["not json", "[]", claude_answer("Current session: lots"),
                                    claude_answer("Current session: 100% used · resets soon"),
                                    claude_answer(num_turns=1), claude_answer(is_error=True)])
def test_claude_changed_text_is_a_failure(answer):
    with pytest.raises(usage.UsageError) as raised:
        usage.parse_claude(answer, NOW)
    assert not isinstance(raised.value, usage.UsageDisabled)


def test_claude_answer_without_the_local_command_disables():
    with pytest.raises(usage.UsageDisabled):
        usage.parse_claude(claude_answer(local_command=None), NOW)


def codex_answer(**limits):
    data = json.loads((FIXTURES / "codex.jsonl").read_text().splitlines()[-1])
    data["result"]["rateLimits"].update(limits)
    return json.dumps(data)


def test_codex_windows_go_by_their_duration():
    short = {"name": "5h", "used": 0.0, "resets_at": 1798117271.0}
    week = {"name": "week", "used": 98.0, "resets_at": 1798326080.0}
    assert usage.parse_codex(codex_answer(), NOW) == {"short": short, "week": week}
    swapped = json.loads(codex_answer())["result"]["rateLimits"]
    assert usage.parse_codex(codex_answer(primary=swapped["secondary"], secondary=swapped["primary"]), NOW) == \
        {"short": short, "week": week}
    assert usage.parse_codex(codex_answer(primary=None), NOW) == {"short": None, "week": week}
    day = {"usedPercent": 140, "windowDurationMins": 1440, "resetsAt": None}
    assert usage.parse_codex(codex_answer(primary=day, secondary=None), NOW)["short"] == \
        {"name": "day", "used": 100.0, "resets_at": None}


@pytest.mark.parametrize("answer", ['{"id": 3, "error": {}}', '{"id": 3, "result": {"rateLimits": null}}', "x",
                                    codex_answer(primary={"usedPercent": "1", "windowDurationMins": 300})])
def test_codex_unexpected_answer(answer):
    with pytest.raises(usage.UsageError):
        usage.parse_codex(answer, NOW)


def test_devin_screen_gives_both_windows():
    screen = (FIXTURES / "devin_usage.txt").read_text()
    assert usage.parse_devin(screen, NOW) == {
        "short": {"name": "day", "used": 0.0, "resets_at": (NOW + timedelta(hours=21, minutes=24)).timestamp()},
        "week": {"name": "week", "used": 51.0, "resets_at": (NOW + timedelta(days=2, hours=21)).timestamp()}}


def test_devin_missing_row_no_reset_and_changed_text():
    assert usage.parse_devin(" Usage\n Weekly  ■■  101% used\n\n more", NOW) == {
        "short": None, "week": {"name": "week", "used": 100.0, "resets_at": None}}
    assert usage.parse_devin(" Usage\n\n Paid per request", NOW) == {"short": None, "week": None}
    for screen in ((FIXTURES / "devin_ready.txt").read_text(), " Usage\n Daily  ■■ half used"):
        with pytest.raises(usage.UsageError):
            usage.parse_devin(screen, NOW)


@pytest.mark.parametrize("row", ["Daily  ■■ 0% used trailing-garbage", "Daily  ■■ 100% used · resets in nonsense",
                                 "Daily  ■■ 100% used · resets in 9h 48m or later", "Daily  ■■ 100% used · resets in",
                                 "Daily  ■■ 100% used · resets tomorrow"])
def test_devin_malformed_row_is_a_failure(row):
    with pytest.raises(usage.UsageError):
        usage.parse_devin(f" Usage\n {row}\n Weekly  ■■  51% used · resets in 2d 21h", NOW)


# ---------------------------------------------------------------------- the pipe protocols

def converse(tmp_path, script, lines=("go",), seconds=10.0):
    return usage._converse([sys.executable, "-c", script], list(lines), lambda line: line.startswith("answer"),
                           {"PATH": ""}, str(tmp_path), time.monotonic() + seconds)


def test_converse_keeps_the_input_open(tmp_path):
    # answers only while the input is open: end of file first would end it without an answer
    script = ("import select,sys\nsys.stdin.readline()\nprint('noise', flush=True)\n"
              "if not select.select([sys.stdin], [], [], 0.3)[0]: print('answer 1', flush=True)")
    assert converse(tmp_path, script) == "answer 1"


def test_converse_without_lines_gives_no_input(tmp_path):
    assert converse(tmp_path, "import sys; sys.stdin.read(); print('answer')", lines=()) == "answer"


def test_converse_without_an_answer(tmp_path):
    with pytest.raises(usage.UsageError, match="no answer"):
        converse(tmp_path, "print('nothing')")
    with pytest.raises(usage.UsageError, match="cannot run"):
        usage._converse([str(tmp_path / "absent")], [], bool, {}, str(tmp_path), time.monotonic() + 1)


def test_converse_ends_the_whole_group_at_the_deadline(tmp_path):
    marker = tmp_path / "alive"
    child = f"import time; time.sleep(1.5); open({str(marker)!r}, 'w').close()"
    script = f"import subprocess,sys,time; subprocess.Popen([sys.executable, '-c', {child!r}]); time.sleep(30)"
    started = time.monotonic()
    with pytest.raises(usage.UsageError, match="timed out"):
        converse(tmp_path, script, seconds=0.5)
    assert time.monotonic() - started < 5
    time.sleep(1.8)
    assert not marker.exists()


def test_read_runs_the_two_pipe_protocols(tmp_path):
    claude = tmp_path / "claude.py"
    claude.write_text(f"print(open({str(FIXTURES / 'claude.json')!r}).read())")
    codex = tmp_path / "codex.py"
    codex.write_text("import sys,json\nfor line in sys.stdin:\n if json.loads(line).get('id') == 3:\n"
                     f"  print(open({str(FIXTURES / 'codex.jsonl')!r}).read(), flush=True)")
    for harness, script in (("claude", claude), ("codex", codex)):
        adapter = load_adapter(None, harness)
        adapter.usage = {**adapter.usage, "command": [sys.executable, str(script)]}
        windows = usage.read(adapter)
        assert windows["short"]["name"] == "5h" and windows["week"]["name"] == "week"


def test_read_without_the_key_is_not_supported():
    adapter = load_adapter(None, "claude")
    adapter.usage = {}
    with pytest.raises(usage.UsageError, match="not supported"):
        usage.read(adapter)


# ---------------------------------------------------------------------- the Devin screen

FAKE_DEVIN = '''import os, sys, tty
ready, report, lost = sys.argv[1], sys.argv[2], int(sys.argv[3])
def draw(text):
    sys.stdout.write("\\x1b[2J\\x1b[H" + text.replace("\\n", "\\r\\n"))
    sys.stdout.flush()
tty.setraw(0)
draw(open(ready).read())
typed = ""
while True:
    char = os.read(0, 1).decode()
    if not char:
        break
    if char != "\\r":
        typed += char
        draw("\\u276d " + typed)
    elif lost:
        lost -= 1
    else:
        draw(open(report).read())
'''


def fake_devin(tmp_path, lost):
    """Devin's adapter with a program that draws the saved screens and ignores the first ``lost`` submit keys."""
    script = tmp_path / "devin.py"
    script.write_text(FAKE_DEVIN)
    (tmp_path / "bin").mkdir(exist_ok=True)
    enable_devin(tmp_path / "bin")
    adapter = load_adapter(None, "devin")
    adapter.usage = {"protocol": "devin-screen", "command": [
        sys.executable, str(script), str(FIXTURES / "devin_ready.txt"), str(FIXTURES / "devin_usage.txt"), str(lost)]}
    return adapter


@pytest.mark.tmux
@pytest.mark.parametrize("lost", [0, 1])
def test_devin_screen_protocol(tmp_path, lost):
    adapter = fake_devin(tmp_path, lost)
    windows = usage.read(adapter)
    assert windows["week"]["used"] == 51.0 and windows["short"]["name"] == "day"
    assert Tmux(usage._devin_socket(adapter)).sessions() == []


@pytest.mark.tmux
def test_devin_readings_with_different_commands_do_not_end_each_other(tmp_path):
    slow, quick = fake_devin(tmp_path, 1), fake_devin(tmp_path, 0)  # the lost key keeps the first one busy for 2 s
    results = []

    def first():
        try:
            results.append(usage.read(slow))
        except usage.UsageError as err:
            results.append(err)

    thread = threading.Thread(target=first)
    thread.start()
    deadline = time.monotonic() + 20
    while not Tmux(usage._devin_socket(slow)).sessions():
        assert thread.is_alive() and time.monotonic() < deadline
        time.sleep(0.02)
    second = usage.read(quick)
    thread.join(40)
    assert second["week"]["used"] == 51.0
    assert isinstance(results[0], dict), results[0]
    assert results[0]["week"]["used"] == 51.0


# ---------------------------------------------------------------------- cache and scheduling

class Reader:
    """Stands in for ``usage.read``: answers by harness, and can be held back."""

    def __init__(self):
        self.calls = []
        self.results = {}
        self.gate = threading.Event()
        self.gate.set()

    def __call__(self, adapter):
        self.calls.append(adapter.type)
        assert self.gate.wait(10)
        result = self.results.get(adapter.type)
        if isinstance(result, Exception):
            raise result
        return result if result is not None else windows(clock.now().timestamp())


def windows(now, short=10.0, week=20.0, short_reset=3600.0):
    return {"short": {"name": "5h", "used": short, "resets_at": now + short_reset},
            "week": {"name": "week", "used": week, "resets_at": now + 86400}}


@pytest.fixture
def now(monkeypatch):
    offset = [timedelta()]
    monkeypatch.setattr(clock, "now", lambda: NOW + offset[0])

    def advance(seconds=0.0):
        offset[0] += timedelta(seconds=seconds)
        return clock.now().timestamp()
    return advance


@pytest.fixture
def reader(monkeypatch):
    fake = Reader()
    monkeypatch.setattr(usage, "read", fake)
    for name in ("_RUNNING", "_STEPS"):
        monkeypatch.setattr(usage, name, {})
    monkeypatch.setattr(usage, "_DISABLED", set())
    return fake


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch, reader):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.delenv("KANKAN_SKIP_PREFLIGHT", raising=False)
    return project


def finish():
    for thread in list(usage._RUNNING.values()):
        thread.join(10)
        assert not thread.is_alive()


def step(project, *harnesses):
    """A dispatch step: the view, then the readings it asks for."""
    usage.begin_step(project)
    found = usage.view(project)
    usage.refresh(project, harnesses)
    return found


def cached():
    return json.loads((boardsettings.checks_dir() / "usage.json").read_text())


def test_ages_of_a_reading(project, reader, now):
    assert usage.view(project).stale >= {"claude", "codex"}
    step(project, "claude")
    finish()
    found = usage.view(project)
    assert "claude" not in found.stale and found.allowances["claude"].short_left == 90.0
    assert found.now == now()
    now(usage.FRESH_SECONDS + 1)
    assert "claude" in usage.view(project).stale
    now(usage.KEEP_SECONDS)
    assert "claude" not in usage.view(project).allowances


def test_a_window_that_ended_is_whole_and_an_old_reading_unknown():
    entry = {**windows(1000.0, short=100.0, short_reset=60), "at": 1000.0}
    assert usage.allowance(entry, 1001.0).used_up() and usage.allowance(entry, 1001.0).back_at() == 1060.0
    after = usage.allowance(entry, 1060.0)
    assert (after.short_left, after.short_reset, after.week_left) == (100.0, None, 80.0)
    assert usage.allowance(entry, 1001.0 + usage.KEEP_SECONDS) is None
    assert usage.allowance({"at": 1000.0, "short": None, "week": None}, 1001.0) is None


def test_a_failure_keeps_the_last_reading(project, reader, now):
    step(project, "claude")
    finish()
    reader.results["claude"] = usage.UsageError("timed out")
    now(usage.FRESH_SECONDS + 1)
    step(project, "claude")
    finish()
    entry = next(iter(cached().values()))
    assert entry["error"] == "timed out" and entry["short"]["used"] == 10.0 and entry["tried_at"] > entry["at"]
    assert usage.view(project).allowances["claude"].week_left == 80.0


def test_the_requested_reading_exempts_one_step(project, reader, now):
    reader.results["claude"] = usage.UsageError("no answer")
    assert "claude" in step(project, "claude").stale
    assert usage.requested(project)
    finish()
    assert not usage.pending(project)
    now(usage.FRESH_SECONDS + 1)  # a cycle longer than the freshness: the step after still uses the reading
    assert "claude" not in step(project).stale
    assert not usage.requested(project)
    assert "claude" in step(project).stale


def test_a_running_reading_stays_stale_and_is_not_started_twice(project, reader, now):
    reader.gate.clear()
    try:
        step(project, "claude")
        assert usage.pending(project)
        assert "claude" in step(project, "claude").stale
        assert usage.pending(project)
    finally:
        reader.gate.set()
    finish()
    assert reader.calls == ["claude"]
    assert "claude" not in step(project).stale


# A second kankan process running one reading. It stops at ``hold`` ("reading": inside the harness read, under the key's
# lock; "writing": between loading and replacing the cache, under the cache's lock) until the release file appears.
CHILD = """
import sys, time, types
from datetime import datetime, timezone
from pathlib import Path
from kankan import clock, usage
from kankan.adapters import load_adapter

hold, checkout, harness, moment, work = sys.argv[1:]
work = Path(work)
clock.now = lambda: datetime.fromtimestamp(float(moment), timezone.utc)


def wait():
    (work / "held").touch()
    deadline = time.monotonic() + 20
    while not (work / "release").exists():
        if time.monotonic() > deadline:
            sys.exit("never released")
        time.sleep(0.01)


def read(adapter):
    if hold == "reading":
        wait()
    return {"short": {"name": "5h", "used": 37.0, "resets_at": float(moment) + 3600},
            "week": {"name": "week", "used": 63.0, "resets_at": float(moment) + 86400}}


write = usage.atomic_write_json


def held_write(path, data):
    wait()
    write(path, data)


usage.read = read
if hold == "writing":
    usage.atomic_write_json = held_write
adapter = load_adapter(Path(checkout), harness)
project = types.SimpleNamespace(log=lambda *args, **fields: None)
usage._reading(project, adapter, usage.cache_key(adapter), float(moment) - 1)
"""


@contextmanager
def other_process(project, tmp_path, hold, harness, moment):
    """Run CHILD until it holds its lock; yields the function that lets it finish and checks that it did."""
    script, errors = tmp_path / "child.py", tmp_path / "child.err"
    script.write_text(CHILD)
    env = {**os.environ, "PYTHONPATH": str(Path(usage.__file__).parents[1])}
    with errors.open("w") as stderr:
        child = subprocess.Popen([sys.executable, str(script), hold, str(project.main_checkout), harness, str(moment),
                                  str(tmp_path)], env=env, stderr=stderr)

    def release():
        (tmp_path / "release").touch()
        assert child.wait(20) == 0, errors.read_text()

    try:
        deadline = time.monotonic() + 20
        while not (tmp_path / "held").exists():
            assert child.poll() is None and time.monotonic() < deadline, errors.read_text()
            time.sleep(0.01)
        yield release
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def still_waiting(harness):
    """Whether this process's reading of ``harness`` is still blocked after a while."""
    thread = next(thread for thread in usage._RUNNING.values() if thread.name == f"usage-{harness}")
    thread.join(0.5)
    return thread.is_alive()


def test_a_reading_of_another_process_is_waited_for_and_used(project, reader, now, tmp_path):
    with other_process(project, tmp_path, "reading", "claude", now() + 5) as release:
        step(project, "claude")
        assert still_waiting("claude") and reader.calls == []
        release()
        finish()
    assert reader.calls == []
    now(5)
    found = usage.view(project)
    assert "claude" not in found.stale
    assert (found.allowances["claude"].short_left, found.allowances["claude"].week_left) == (63.0, 37.0)


def test_two_processes_writing_the_cache_keep_both_entries(project, reader, now, tmp_path):
    with other_process(project, tmp_path, "writing", "codex", now()) as release:
        step(project, "claude")
        # The other process has loaded the cache and not yet replaced it: this one must not write in between.
        assert still_waiting("claude")
        release()
        finish()
    assert reader.calls == ["claude"]
    found = usage.view(project).allowances
    assert (found["claude"].short_left, found["codex"].short_left) == (90.0, 63.0)


def test_a_disabled_harness_is_neither_stale_nor_due(project, reader, now):
    reader.results["claude"] = usage.UsageDisabled("a prompt")
    step(project, "claude")
    finish()
    now(usage.KEEP_SECONDS)
    assert "claude" not in usage.view(project).stale
    step(project, "claude")
    usage.refresh_due(project)
    finish()
    assert reader.calls.count("claude") == 1


def test_used_up_is_left_to_the_background_until_the_reset(project, reader, now):
    reader.results["claude"] = windows(now(), short=100.0, short_reset=600)
    step(project, "claude")
    finish()
    now(usage.FRESH_SECONDS + 1)
    found = usage.view(project)
    assert "claude" not in found.stale and found.allowances["claude"].used_up()
    now(600)
    assert "claude" in usage.view(project).stale


def test_a_logged_out_harness_is_not_read(project, reader, monkeypatch):
    monkeypatch.setattr(login, "out", lambda paths, data=None: ["claude"])
    assert "claude" not in usage.view(project).stale
    usage.refresh(project, ["claude"])
    finish()
    assert reader.calls == []


def test_background_reading_is_due_by_age_and_reset(project, reader, now, monkeypatch):
    monkeypatch.setattr(boardsettings, "serving", lambda project, phase: ["claude"] if phase == "impl" else [])
    monkeypatch.setattr(usage, "installed", lambda adapter: True)

    def run():
        usage.refresh_due(project)
        finish()
        return reader.calls.count("claude")
    reader.results["claude"] = windows(now(), short_reset=300)
    assert run() == 1
    now(200)
    assert run() == 1
    now(101)  # a window has reset since the last attempt
    assert run() == 2
    now(usage.BACKGROUND_SECONDS + 1)
    assert run() == 3
    assert not usage.requested(project)


def test_skip_preflight_reads_nothing(project, reader, monkeypatch):
    monkeypatch.setenv("KANKAN_SKIP_PREFLIGHT", "1")
    assert not usage.view(project).stale
    usage.refresh(project, ["claude"])
    usage.refresh_due(project)
    assert reader.calls == [] and not usage.requested(project)


def test_an_unreadable_cache_is_empty_and_an_unwritable_one_ends_the_reading(project, reader, monkeypatch):
    boardsettings.checks_dir().mkdir(parents=True, exist_ok=True)
    (boardsettings.checks_dir() / "usage.json").write_text("{")
    assert "claude" in usage.view(project).stale
    (boardsettings.checks_dir() / "usage.json").unlink()
    (boardsettings.checks_dir() / "usage.json").mkdir()
    logged = []
    monkeypatch.setattr(type(project), "log", lambda self, event, /, **fields: logged.append((event, fields)))
    step(project, "claude")
    finish()
    assert logged == [("usage_failed", {"harness": "claude", "reason": "IsADirectoryError"})]
    assert not usage.pending(project) and "claude" not in step(project).stale


def test_status_entries(project, reader, now, monkeypatch):
    monkeypatch.setattr(boardsettings, "serving", lambda project, phase: ["claude", "codex"])
    assert [(e["harness"], e["reason"], e["short"]) for e in usage.status_entries(project)] == \
        [("claude", usage.NOT_READ, None), ("codex", usage.NOT_READ, None)]
    reader.results["claude"] = windows(now(), short_reset=60)
    reader.results["codex"] = usage.UsageError("no answer")
    step(project, "claude", "codex")
    finish()
    now(61)
    claude, codex = usage.status_entries(project)
    assert claude["short"] == {"name": "5h", "left": 100.0, "resets_at": None}
    assert claude["week"]["left"] == 80.0 and claude["week"]["resets_at"] == "2026-12-25T10:36:00Z"
    assert (claude["read_at"], claude["failed"], claude["reason"]) == ("2026-12-24T10:36:00Z", False, None)
    assert (codex["failed"], codex["reason"], codex["read_at"]) == (True, usage.FAILED, None)
    reader.results["claude"] = {"short": None, "week": None}
    now(usage.FRESH_SECONDS)
    step(project, "claude")
    finish()
    assert usage.status_entries(project)[0]["reason"] == usage.NOT_REPORTED


# ---------------------------------------------------------------------- global pause (global-pause T§2, T§6)

def test_background_reading_covers_a_harness_that_serves_no_phase(project, reader, now, monkeypatch):
    """global-pause T§6: every known, installed harness is read, a logged-out or missing one is not."""
    monkeypatch.setattr(boardsettings, "serving", lambda project, phase: [])
    monkeypatch.setattr(usage, "installed", lambda adapter: adapter.type != "devin")
    monkeypatch.setattr(login, "out", lambda paths, data=None: ["codex"])
    usage.refresh_due(project)
    finish()
    assert reader.calls == ["claude"]


def test_resets_gives_rounded_known_windows_ahead(project, reader, now):
    """global-pause T§2: the name, the reset rounded to the minute and what is left, only for a known reset ahead."""
    start = now()
    minute = (start // 60 + 10) * 60
    reader.results["claude"] = {"short": {"name": "5h", "used": 40.0, "resets_at": minute + 29},
                                "week": {"name": "week", "used": 20.0, "resets_at": minute + 31}}
    reader.results["codex"] = {"short": {"name": "3h", "used": 0.0, "resets_at": minute},
                               "week": {"name": "week", "used": 1.0, "resets_at": None}}
    usage.refresh(project, ["claude", "codex"])
    finish()
    assert usage.resets(project) == {
        "claude": {"short": ("5h", minute, 60.0), "week": ("week", minute + 60, 80.0)},
        "codex": {"short": ("3h", minute, 100.0)}}
    now(minute + 30 - start)  # both short windows have reset
    assert usage.resets(project) == {"claude": {"week": ("week", minute + 60, 80.0)}}
    now(usage.KEEP_SECONDS)  # the allowance is unknown
    assert usage.resets(project) == {}


def test_allowance_carries_the_names_of_its_windows():
    entry = {"at": 0.0, "short": {"name": "2h", "used": 10.0, "resets_at": None},
             "week": {"name": "week", "used": 20.0, "resets_at": None}}
    found = usage.allowance(entry, 1.0)
    assert (found.short_name, found.week_name) == ("2h", "week")


@pytest.mark.parametrize("window", [None, {"used": 10.0, "resets_at": None}, {"name": "", "used": 10.0, "resets_at": None}])
def test_a_window_without_a_name_is_called_by_its_usual_one(window):
    other = {"name": "day", "used": 5.0, "resets_at": None}
    found = usage.allowance({"at": 0.0, "short": window, "week": other}, 1.0)
    assert (found.short_name, found.week_name) == ("5h", "day")
    found = usage.allowance({"at": 0.0, "short": other, "week": window}, 1.0)
    assert (found.short_name, found.week_name) == ("day", "week")


def test_the_names_of_the_windows_are_left_out_of_comparisons():
    assert usage.Allowance(1, None, 2, None, "2h", "w") == usage.Allowance(1, None, 2, None)


def test_codex_window_of_another_length_is_named_by_its_hours():
    two = {"usedPercent": 1, "windowDurationMins": 120, "resetsAt": None}
    assert usage.parse_codex(codex_answer(primary=two, secondary=None), NOW)["short"]["name"] == "2h"


def agy_answer(*groups):
    return json.dumps({"status": "SUCCESS", "command": {
        "data": {"groups": [{"buckets": buckets} for buckets in groups]}}}, indent=2)


def test_agy_weekly_allowance_with_no_short_window():
    windows = usage.parse_agy(agy_answer([{"window": "weekly", "remaining_fraction": 0.75,
                                         "reset_time": "2027-01-05T21:30:10Z"}]), NOW)
    expected = {"short": None, "week": {"name": "week", "used": 25.0,
                                        "resets_at": stamp(2027, 1, 5, 21, 30, 10)}}
    assert windows == {**expected, "groups": {"gemini": expected, "3p": expected}}


@pytest.mark.parametrize("reset_time, expected", [
    ("2027-01-05T21:30:10.5Z", datetime(2027, 1, 5, 21, 30, 10, 500000, tzinfo=timezone.utc).timestamp()),
    ("2027-01-05T21:30:10.123456789Z", datetime(2027, 1, 5, 21, 30, 10, 123456, tzinfo=timezone.utc).timestamp()),
])
def test_agy_reset_accepts_fractional_seconds_of_any_length(reset_time, expected):
    windows = usage.parse_agy(agy_answer([{"window": "weekly", "remaining_fraction": 0.5,
                                         "reset_time": reset_time}]), NOW)
    assert windows["week"]["resets_at"] == expected


def test_agy_chooses_lowest_allowance_and_latest_tied_reset():
    windows = usage.parse_agy(agy_answer(
        [{"window": "weekly", "remaining_fraction": 0.5},
         {"window": "session", "remaining_fraction": 0.75, "reset_time": "2026-12-24T11:00:00Z"}],
        [{"window": "weekly", "remaining_fraction": 0.25},
         {"window": "five_hour", "remaining_fraction": 0.75, "reset_time": "2026-12-24T12:00:00Z"},
         {"window": "monthly", "remaining_fraction": "unrecognized"}]), NOW)
    expected = {"short": {"name": "5h", "used": 25.0, "resets_at": stamp(2026, 12, 24, 12)},
                "week": {"name": "week", "used": 75.0, "resets_at": None}}
    assert windows == {**expected, "groups": {"gemini": expected, "3p": expected}}


@pytest.mark.parametrize("changes", [{"remaining_fraction": value} for value in [
    True, None, "0.5", float("nan"), float("inf"), -0.5, 1.5,
]] + [{"reset_time": value} for value in [False, "tomorrow", "2026-12-24T10:00:00"]])
def test_agy_rejects_malformed_recognized_bucket_even_with_a_valid_group(changes):
    bucket = {"window": "weekly", "remaining_fraction": 0.5}
    with pytest.raises(usage.UsageError):
        usage.parse_agy(agy_answer([bucket], [bucket | changes]), NOW)


def test_agy_read_collects_all_lines():
    from dataclasses import replace

    answer = agy_answer([{"window": "weekly", "remaining_fraction": 0.5}])
    script = f"import sys; assert not sys.stdin.read(); print({answer!r})"
    adapter = replace(load_adapter(None, "agy"), model_check_home={},
                      usage={"protocol": "agy-json", "command": [sys.executable, "-c", script]})
    assert usage.read(adapter) == usage.parse_agy(answer, NOW)


def test_agy_groups_real_ids_names_and_unknown():
    groups = [
        {"name": "Claude", "buckets": [{"id": "gemini-5h", "remaining_fraction": 0.4},
                                        {"id": "gemini-weekly", "remaining_fraction": 0.3}]},
        {"name": "Gemini", "buckets": [{"id": "3p-5h", "remaining_fraction": 1},
                                        {"id": "3p-weekly", "remaining_fraction": 0.8}]},
        {"name": "other", "buckets": [{"window": "5h", "remaining_fraction": 0.6}]},
    ]
    answer = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": groups}}})
    result = usage.parse_agy(answer, NOW)
    assert result["groups"]["gemini"]["short"]["used"] == 60
    assert result["groups"]["3p"]["short"]["used"] == 40
    assert result["groups"]["3p"]["week"]["used"] == pytest.approx(20)
    assert result["week"]["used"] == 70


def test_agy_group_names_missing_groups_and_old_cache():
    answer = json.dumps({"status": "SUCCESS", "command": {"data": {"groups": [
        {"name": "CLAUDE and GPT", "buckets": [{"window": "weekly", "remaining_fraction": 0.5}]}]}}})
    parsed = usage.parse_agy(answer, NOW)
    agy, third = load_adapter(None, "agy"), load_adapter(None, "agy3p")
    data = {usage.cache_key(agy): {**parsed, "at": NOW.timestamp()}}
    assert usage.entry_of(data, agy)["week"] is None
    assert usage.entry_of(data, third)["week"]["used"] == 50
    data[usage.cache_key(agy)].pop("groups")
    assert usage.entry_of(data, agy)["week"]["used"] == 50
    assert usage.entry_of(data, third)["week"]["used"] == 50
    data[usage.cache_key(agy)]["groups"] = {}
    assert usage.entry_of(data, third)["week"] is None


def test_agy_shared_reading_failure_resets_and_staleness(project, reader, now, monkeypatch):
    agy, third = load_adapter(None, "agy"), load_adapter(None, "agy3p")
    monkeypatch.setattr(usage, "_adapters", lambda project: {"agy": agy, "agy3p": third})
    monkeypatch.setattr(usage, "_logged_out", lambda project: set())
    monkeypatch.setattr(usage, "installed", lambda adapter: True)
    monkeypatch.setattr(usage, "_serving", lambda project: {"agy", "agy3p"})
    monkeypatch.setattr(usage, "adapter_types", lambda *args, **kwargs: ["agy", "agy3p"])
    start = now()
    gemini = windows(start, short=90, short_reset=600)
    third_windows = windows(start, short=10, short_reset=300)
    reader.results["agy"] = reader.results["agy3p"] = {
        **gemini, "groups": {"gemini": gemini, "3p": third_windows}}
    assert usage.cache_key(agy) == usage.cache_key(third)
    reader.gate.clear()
    usage.refresh(project, ["agy", "agy3p"])
    assert len(usage._RUNNING) == 1
    reader.gate.set()
    finish()
    assert reader.calls == ["agy"]
    found = usage.view(project)
    assert found.allowances["agy"].short_left == 10
    assert found.allowances["agy3p"].short_left == 90
    assert usage.resets(project)["agy3p"]["short"][1] != usage.resets(project)["agy"]["short"][1]
    now(301)
    usage.refresh_due(project)
    finish()
    assert len(reader.calls) == 2
    reader.results[reader.calls[-1]] = usage.UsageError("failed")
    now(usage.FRESH_SECONDS + 1)
    usage.refresh(project, [reader.calls[-1]])
    finish()
    assert usage.view(project).allowances["agy3p"].short_left == 100
    assert next(iter(cached().values()))["groups"]["3p"]["short"]["used"] == 10


def test_agy_empty_group_is_not_reported(project, now, monkeypatch):
    agy = load_adapter(None, "agy")
    monkeypatch.setattr(usage, "_adapters", lambda project: {"agy": agy})
    monkeypatch.setattr(usage, "_serving", lambda project: {"agy"})
    monkeypatch.setattr(usage, "adapter_types", lambda *args, **kwargs: ["agy"])
    usage._store(usage.cache_key(agy), {**windows(now()), "at": now(), "groups": {}})
    assert usage.status_entries(project)[0]["reason"] == usage.NOT_REPORTED


def test_agy_a_reading_requested_by_either_exempts_both_next_step(project, reader, now, monkeypatch):
    agy, third = load_adapter(None, "agy"), load_adapter(None, "agy3p")
    monkeypatch.setattr(usage, "_adapters", lambda project: {"agy": agy, "agy3p": third})
    monkeypatch.setattr(usage, "_logged_out", lambda project: set())
    reader.results["agy3p"] = usage.UsageError("failed")
    usage.refresh(project, ["agy3p"])
    finish()
    now(usage.FRESH_SECONDS + 1)
    usage.begin_step(project)
    assert not usage.view(project).stale
    usage.begin_step(project)
    assert usage.view(project).stale == {"agy", "agy3p"}


def test_agy_other_process_shares_reading(project, reader, now, tmp_path, monkeypatch):
    agy, third = load_adapter(None, "agy"), load_adapter(None, "agy3p")
    monkeypatch.setattr(usage, "_adapters", lambda project: {"agy": agy, "agy3p": third})
    monkeypatch.setattr(usage, "_logged_out", lambda project: set())
    with other_process(project, tmp_path, "reading", "agy", now() + 5) as release:
        usage.refresh(project, ["agy3p"])
        assert still_waiting("agy3p") and reader.calls == []
        release()
        finish()
    assert reader.calls == []
    assert usage.view(project).allowances["agy3p"].short_left == 63


def test_agy_usage_override_has_separate_cache_key():
    from dataclasses import replace
    agy, third = load_adapter(None, "agy"), load_adapter(None, "agy3p")
    assert usage.cache_key(agy) != usage.cache_key(replace(third, usage={"command": ["other"]}))


@pytest.mark.parametrize("change", [{"files": [".gemini/other-token"]}, {"files": []}, {"from": "~/elsewhere"}])
def test_agy_cache_key_counts_a_changed_sandbox(isolated_home, change):
    def keys(overrides=None):
        if overrides is not None:
            path = isolated_home / ".config/kankan/agents.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(overrides))
        return tuple(usage.cache_key(load_adapter(None, harness)) for harness in ("agy", "agy3p"))

    shipped, third_shipped = keys()
    assert shipped == third_shipped
    both, third_both = keys({"agy": {"model_check_home": change}})
    assert both == third_both != shipped
    parent, third = keys({"agy3p": {"model_check_home": change}})
    assert parent == shipped and third != shipped


def test_agy_cache_key_counts_the_name_of_the_sandbox_variable(isolated_home, monkeypatch):
    shipped = usage.cache_key(load_adapter(None, "agy"))
    monkeypatch.setenv("KANKAN_OTHER_HOME", os.environ["HOME"])
    path = isolated_home / ".config/kankan/agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"agy3p": {"model_check_home": {"env": "KANKAN_OTHER_HOME"}}}))
    assert usage.cache_key(load_adapter(None, "agy")) == shipped
    assert usage.cache_key(load_adapter(None, "agy3p")) != shipped


def test_agy_two_harnesses_start_one_usage_process(project, reader, tmp_path, monkeypatch):
    from dataclasses import replace
    count = tmp_path / "calls"
    answer = agy_answer([{"window": "weekly", "remaining_fraction": 0.5}])
    script = f"from pathlib import Path; p=Path({str(count)!r}); p.open('a').write('x'); print({answer!r})"
    agy = replace(load_adapter(None, "agy"), model_check_home={},
                  usage={"protocol": "agy-json", "command": [sys.executable, "-c", script]})
    third = replace(load_adapter(None, "agy3p"), model_check_home={}, usage=agy.usage)
    monkeypatch.setattr(usage, "_adapters", lambda project: {"agy": agy, "agy3p": third})
    monkeypatch.setattr(usage, "_logged_out", lambda project: set())
    monkeypatch.setattr(usage, "read", usage_read)
    usage.refresh(project, ["agy", "agy3p"])
    finish()
    assert count.read_text() == "x"
    assert usage.view(project).allowances["agy3p"].week_left == 50


def test_agy_unknown_group_name_is_not_a_partial_word_match():
    groups = [{"name": "supergemini", "buckets": [{"window": "weekly", "remaining_fraction": 0.25}]}]
    result = usage.parse_agy(json.dumps({"status": "SUCCESS", "command": {"data": {"groups": groups}}}), NOW)
    assert result["groups"]["gemini"]["week"]["used"] == 75
    assert result["groups"]["3p"]["week"]["used"] == 75


def test_agy_cache_key_is_unchanged():
    import hashlib
    adapter = load_adapter(None, "agy")
    variable = adapter.model_check_home.get("env")
    old = [adapter.type, adapter.usage, os.environ.get(variable) if variable else None]
    assert usage.cache_key(adapter) == hashlib.sha256(json.dumps(old, sort_keys=True).encode()).hexdigest()


def test_agy_invalid_cached_group_window_is_empty():
    adapter = load_adapter(None, "agy")
    data = {usage.cache_key(adapter): {"at": NOW.timestamp(), "short": windows(0)["short"],
                                       "groups": {"gemini": {"short": {"used": "bad"}}}}}
    entry = usage.entry_of(data, adapter)
    assert entry["short"] is None and entry["week"] is None
    assert usage.allowance(entry, NOW.timestamp()) is None


@pytest.mark.parametrize("groups, gemini, third", [
    ([{"name": "Gemini and Claude", "buckets": [{"window": "5h", "remaining_fraction": 0.4}]}], 60, 60),
    ([{"buckets": [{"id": "gemini_5h", "remaining_fraction": 0.4}]},
      {"buckets": [{"id": "3P 5h", "remaining_fraction": 0.9}]}], 60, 10),
])
def test_agy_groups_naming_both_quotas_or_with_other_separators(groups, gemini, third):
    result = usage.parse_agy(json.dumps({"status": "SUCCESS", "command": {"data": {"groups": groups}}}), NOW)
    assert result["groups"]["gemini"]["short"]["used"] == pytest.approx(gemini)
    assert result["groups"]["3p"]["short"]["used"] == pytest.approx(third)
