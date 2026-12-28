"""slow-tests technical §1: Python loads the hook in every kankan process the tests start (through PYTHONPATH), and
only there: the settle wait of ``kankan init`` is off, the request limit has no practical effect and
``wait_poll_seconds`` accepts 1. Other Python processes, even ones that receive the word ``kankan``, are unchanged."""

import json
import os
import subprocess
import sys
from pathlib import Path

from kankan import build

ROOT = Path(__file__).resolve().parent.parent
HOOKS = Path(__file__).resolve().parent / "process_hooks"
HOOK = HOOKS / "sitecustomize.py"

PRINT_VALUES = ("import json; from kankan import init, trello, tune; "
                "print(json.dumps({'settle': init.SETTLE_SECONDS, 'limit': trello._BUCKET.limit, "
                "'minimum': tune.BY_KEY['wait_poll_seconds'].minimum, "
                "'parsed': [s.minimum for s in tune.SETTINGS if s.key == 'wait_poll_seconds']}))")
FAST = {"settle": 0.0, "limit": 10 ** 9, "minimum": 1, "parsed": [1]}

# Sets sys.orig_argv to the simulated invocation (a JSON array in argv[1]) and runs the hook file by hand, so one
# harness process checks the rule for every way to start the interpreter. The child runs without the hook folder on
# PYTHONPATH, or the real hook of its own startup would have acted first.
HARNESS = ("import json, runpy, sys; sys.orig_argv[:] = json.loads(sys.argv[1]); "
           f"runpy.run_path({str(HOOK)!r}); ") + PRINT_VALUES


def run_python(args, pythonpath, cwd):
    """The values printed by a Python process: PYTHONPATH is exactly ``pythonpath``, never what the environment of
    the test run happens to hold."""
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(str(part) for part in pythonpath)}
    proc = subprocess.run([sys.executable, *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          timeout=30, env=env, cwd=str(cwd))
    assert proc.returncode == 0, (args, proc.stdout, proc.stderr)
    return json.loads(proc.stdout.strip().splitlines()[-1])


def test_python_loads_the_hook_in_a_kankan_process(tmp_path):
    """A process started as kankan's own are (``build.BOOTSTRAP``): the hook is in force before the bootstrap runs,
    with the print of the values in place of ``sys.exit(main())``."""
    code = build.BOOTSTRAP.replace("sys.exit(main())", PRINT_VALUES)
    assert code != build.BOOTSTRAP
    assert run_python(["-c", code, "up"], [HOOKS, ROOT], tmp_path) == FAST


def test_kankan_processes_get_the_fast_values(tmp_path):
    assert run_python(["-c", HARNESS, json.dumps(["python", "-c", build.BOOTSTRAP, "up"])], [ROOT], tmp_path) == FAST
    assert run_python(["-c", HARNESS, json.dumps(["python", "-m", "kankan", "up"])], [ROOT], tmp_path) == FAST


def test_other_processes_keep_the_real_values(tmp_path):
    real = run_python(["-c", PRINT_VALUES], [ROOT], tmp_path)  # no hook folder: the values every process starts with
    assert real != FAST
    for argv in (["python", "script.py", "kankan"], ["python", "-c", "print(1)", "from kankan.cli import main"],
                 ["python", "-c", "print('kankan.cli')"],
                 ["python", "-c", "print('from kankan.cli import main')"],
                 ["python", "-c", "print(1)  # from kankan.cli import main"],
                 ["python", "-c", f"print({build.BOOTSTRAP!r})"], ["python"]):
        assert run_python(["-c", HARNESS, json.dumps(argv)], [ROOT], tmp_path) == real, argv
