"""slow-tests technical §1: imported by Python at the start of every process that has this folder on PYTHONPATH.
In a kankan process the pace changes of ``tests/process_speed`` are applied; every other Python process (the fake
agent, the version commands) imports nothing more. The folder holds only this file, so nothing else becomes
importable from it. A process is kankan's by the first two arguments of ``sys.orig_argv`` after the interpreter:
``-c`` with code that imports from ``kankan.cli`` (``build.BOOTSTRAP``), or ``-m kankan``. Later arguments do not
count: a process that merely receives the word ``kankan`` stays as it is. Only these two forms need support —
they are how kankan's own processes start the interpreter; interpreter options before them are not used. With
``KANKAN_TEST_HOOK_LOG`` set, the arguments of every kankan process are appended to that file, so that a test sees
which processes the hook reached."""

import os
import sys

argv = sys.orig_argv
is_kankan = len(argv) >= 3 and (argv[1] == "-c" and "from kankan.cli import" in argv[2]
                                or argv[1] == "-m" and argv[2] == "kankan")
if is_kankan:
    from tests.process_speed import apply
    apply()
    if os.environ.get("KANKAN_TEST_HOOK_LOG"):
        with open(os.environ["KANKAN_TEST_HOOK_LOG"], "a", encoding="utf-8") as log:
            log.write(" ".join(argv[3:]) + "\n")
