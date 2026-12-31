# Closed agy stream cleanup technical specification

This specifies the test in [agy-stream-cleanup F§2](agy-stream-cleanup_spec_functional.md#2-acceptance) and extends [agy-harness T§5](agy-harness_spec_technical.md#5-makers-team-review-partners-and-inspector) and [agy-harness T§11](agy-harness_spec_technical.md#11-test-strategy).

## 1. Diagnosis

The card reports that the ready file existed but the termination marker did not in verification run T-677c. Run T-fbff passed on the same tree. The test, bridge and process helper are identical on that tree and this card's analysis base.

A local probe on Linux and CPython 3.12.3 used the real bridge with its report-mode stdout reader closed, and the same child setup and signal handler as the test. A scratch libc interposer widened the interval at the entry to `pause()`, before the kernel wait. The trace showed the bridge send SIGTERM and the child receive it in that interval. The child then entered the `pause` syscall, failed to write the termination marker and was killed and reaped by the bridge after the grace period. The uninstrumented control wrote the marker and exited.

A separate probe blocked SIGTERM before the child emitted output and used the proposed synchronous wait. In the early case, the child confirmed that SIGTERM was pending before entering the wait. In the late case, the probe observed the child's main thread blocked in `sigtimedwait` before releasing an output gate on a worker thread. Both checks observed a nonzero bridge exit, the termination marker and the absence of the child process.

CPython's low-level signal handler records delivery for the Python handler to process when the interpreter next checks for signals. A call to `signal.pause()` can enter the kernel wait after delivery and keep the interpreter from reaching that check. The local trace confirms a race that produces the reported symptoms. The verification run has no signal trace identifying its exact ordering. The probe did not reproduce CPU starvation across the one-second grace period.

## 2. Child fixture and assertions

In `tests/test_agy_stream.py::test_closed_consumer_stops_the_stream_child`, keep the real report-mode subprocess invocation. Run it from the test's dedicated temporary directory, using the editable install in the worktree's virtual environment, with a unique per-launch environment marker (`KANKAN_TEST_STREAM_CLEANUP=<uuid4 hex>`) in the bridge environment. The child inherits that directory and environment marker. Close the bridge's stdout reader from the test before waiting for the bridge to exit. Continue to require a nonzero exit within the existing ten-second deadline.

The child blocks SIGTERM with `signal.pthread_sigmask` and restores the default SIGTERM disposition before publishing readiness or writing to stdout. Require an integer start time from `procutil.start_time` and atomically publish it with the PID in the ready file, then write and flush the output that triggers the bridge's broken pipe. Wait for SIGTERM synchronously with `signal.sigtimedwait`. A SIGTERM delivered before the wait remains pending. Write the PID and start time to the termination marker and close it only when the wait returns signal information with `si_signo == signal.SIGTERM`, then exit. Set the wait timeout to 20 seconds, beyond the parent wait and normal teardown. If the wait times out, the child exits with an error and leaves the marker absent.

Check readiness and the termination marker separately so a failure identifies the missing event. After the bridge returns, require a valid PID and start time from the ready file, require the termination marker to contain the same identity, and verify with `procutil.alive` that this child has exited. Independently scan for surviving fixture processes (requiring both the dedicated directory and the per-launch environment marker) before fallback cleanup. The assertions precede fallback cleanup so only the bridge can satisfy them.

On failure, send a running bridge SIGTERM and wait up to five seconds. On timeout, kill it and wait up to two more seconds. Put child cleanup in a nested `finally` so it runs even if bridge cleanup raises. Find subprocesses matching both the dedicated temporary directory (`procutil.pids_with_cwd_under`) and the per-launch environment marker (`procutil.pids_with_env`), excluding the test runner and its parent, regardless of the readiness record, and collect their start times. Recheck both directory membership and the environment marker after collecting start times to exclude a process whose PID was reused during the scan, and require a valid start time with `procutil.alive`. Both the pre-cleanup survivor check and the fallback cleanup use this scan so an unrelated process whose working directory is under the temporary directory is neither flagged as a survivor nor sent SIGKILL. Send SIGKILL with `procutil.signal_pinned` for fallback cleanup of live identities with valid start times, then check liveness with a bounded wait. If pinned signaling fails, allow the child’s synchronous wait to expire within a separate bound. Report surviving identities without replacing a primary failure. The fallback signal cannot produce a SIGTERM marker.

The reproduced fault is in the test fixture. A runtime change requires separate evidence that the bridge failed to signal or reap the child under supported conditions. Keep the existing bridge grace period for the proposed fix.

## 3. Verification

The permanent test exercises the real broken-pipe path and checks receipt and exit in a single run. For controlled verification, use a temporary copy of the child fixture outside the worktree with the same bridge launch and closed stdout reader.

- For early delivery, have the child flush output and poll `signal.sigpending()` until SIGTERM is pending before calling `signal.sigtimedwait`. Bound the polling below the parent deadline.
- For late delivery, start a worker thread after blocking SIGTERM and have the worker wait on a file gate before flushing output. The main thread enters `signal.sigtimedwait`. From the probe parent, wait up to five seconds for the child's `/proc/<pid>/wchan` to show `do_sigtimedwait`, then release the file gate. Bound the worker wait and release the gate on failure so normal fixture teardown can proceed.
- Check the same bridge exit, marker and process identity in both runs. Apply the same bounded cleanup as the permanent test.

If the synchronous wait ever fails to record SIGTERM, capture signal and exit ordering to distinguish missing SIGTERM from escalation before the child could record it.
