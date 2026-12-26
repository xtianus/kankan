# `kankan doctor`: login `PATH` check without startup-file output — technical specification

Changes the `kankan` on the login `PATH` check of [operations T§4](workflowops_spec_technical.md#4-kankan-doctor) (machine checks). No functional specification: the user-visible change is that the `kankan-path` row of `kankan doctor` shows only the path of `kankan`.

## 1. Problem

`doctor.check_kankan_path` runs `bash -lc 'command -v kankan'` through `doctor._run`, which captures stdout. A login shell reads `~/.profile` (or `~/.bash_profile`, `~/.bash_login`) first, so whatever those files print (a login banner, hints, `fortune`) lands in the captured stdout before the path. The check uses the whole stripped stdout as the detail of the `kankan-path` row, and `kankan doctor` prints that banner as part of the row. A startup file that prints something also makes any non-empty stdout count as "found", even when `command -v` finds nothing.

## 2. Design

### 2.1 Keep the login shell

The check stays a login shell (`bash -l`): it exists because Codex runs commands with the login `PATH`, and only a login shell reads the files that build that `PATH`. Dropping `-l` would check a different `PATH`.

### 2.2 Sentinel line

The shell command prints the result of `type -P kankan` (a search for files only, so that a shell function named `kankan` in the startup files is not taken for the command) on a line of its own after a fixed sentinel, for example `printf '\n%s%s\n' "$SENTINEL" "$(type -P kankan)"`, with the sentinel a constant of `doctor.py` (such as `KANKAN_PATH_SENTINEL = "kankan-doctor-path:"`). The check scans stdout for the last line that starts with the sentinel and takes the rest of that line, stripped, as the path. The leading newline keeps the sentinel at the start of a line when a startup file leaves its last line unterminated.

- A sentinel line with a non-empty path: `OK`, detail the path alone.
- A sentinel line with an empty path, no sentinel line (the startup files called `exit`, or the shell failed), a timeout or a failure to start `bash`: `MANUAL` with the current `DOCTOR_KANKAN_NOT_ON_PATH` detail and `DOCTOR_KANKAN_INSTALL` action.
- The exit status of the shell is no longer the criterion: the presence of a non-empty path after the sentinel is.

Everything else on stdout, and all of stderr (already captured and never shown), is discarded. `doctor._run` decodes what it captures with `errors="replace"`, so bytes that are not valid text in the locale's encoding (a banner in another encoding, on either stream) are replaced instead of raising `UnicodeDecodeError` before the sentinel is read.

### 2.3 No controlling terminal

The login shell runs in a new session (`start_new_session=True` on `subprocess.run`), so it has no controlling terminal: a startup file that writes to `/dev/tty` (instead of stdout) fails to open it and cannot print on the user's terminal while `kankan doctor` runs. `doctor._run` gains a keyword `new_session: bool = False` passed through to `subprocess.run`; only `check_kankan_path` sets it. stdin stays `/dev/null` and the timeout stays 10 s.

### 2.4 Out of scope

`.bash_logout` (not read by a non-interactive login shell that does not run `exit`), the harness `login_check` commands (they run the harness directly, without a shell) and the user manual's own `bash -lc` hint in [user manual](../docs/user-manual.md) are unchanged.

## 3. Test strategy

In `tests/test_doctor.py`:

- A fake `doctor._run` returning a banner followed by the sentinel line and a path: `check_kankan_path` returns `OK` with the path alone as detail, and the call asks for a new session.
- A fake returning only banner text (no sentinel line), and one returning the sentinel with an empty path: both `MANUAL`.
- A real-shell test whose `.profile` prints a byte that is not valid UTF-8, on stdout and on stderr: `OK` with the stub's path.
- One test with the real `bash`: a temporary `HOME` whose `.profile` echoes a banner and prepends a temporary directory holding an executable `kankan` stub to `PATH`; the detail is the stub's path alone. Skipped when `bash` is not available.
