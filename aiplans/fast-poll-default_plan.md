# Set the default fast-poll window to 60 seconds

[Card MENb85yf](https://trello.com/c/MENb85yf) changes the fallback value of `fast_window_seconds`. The current behavior is specified in [fast-poll F§3, F§5–§7 and F§9](../aispecs/fast-poll_spec_functional.md) and [fast-poll T§1, T§3–§4 and T§7](../aispecs/fast-poll_spec_technical.md).

1. Set the built-in default to `60` in [the settings registry](../kankan/tune.py) and update the commented default in [the checked-in properties file](../kankan.tune/config.properties). Keep settings resolution as local file, then committed file, then built-in default. Explicit values such as `30` and `0` still shorten or disable the window. The existing `fastpoll` consumers use the resolved value for expiry after the last notice and for the opening horizon. With the default settings the horizon becomes 100 seconds (60 + 20 + 20). Increment [the package version](../kankan/VERSION).
2. Update the default timing in [the user manual](../docs/user-manual.md) and the two fast-poll specification files, including the horizon and expiry acceptance checks. In [setting-tree F§8, acceptance check 9](../aispecs/setting-tree_spec_functional.md#8-acceptance-tests), refer to the configured duration after kankan notices the last activity. Give fast-poll F§9 check 13 and [its manual release check](../docs/developer-manual.md#35-live-run-with-real-agents) an explicit 30-second window so the 40-second late-notice scenario still exercises activity older than the window. Keep the automated live scenario's existing explicit short durations.
3. Update [the settings tests](../tests/test_tune_settings.py) to expect the registry default string `"60"` and the resolved integer `60`, and cover explicit committed and local values, including zero. Update [the fast-poll tests](../tests/test_fastpoll.py) to cover the 60-second default expiry and ages on both sides of the 100-second horizon. Keep late-notice cases that rely on the 40-second-old activity exceeding the window at an explicit 30 seconds. Adjust clock advances that are meant to expire a default window and retain advances that model the ordinary polling cadence. Prepare these assertions for future suite runs. The card skips automated test execution.

## Integration check

Checked against `kankan-agents` at `6dbacf2`. The timing implementation already derives both expiry and the opening horizon from resolved settings. Keep the tests of response-date age close to the new horizon with a margin for the response header's whole-second precision.

## Affected files

- `aispecs/fast-poll_spec_functional.md`
- `aispecs/fast-poll_spec_technical.md`
- `aispecs/setting-tree_spec_functional.md`
- `docs/developer-manual.md`
- `docs/user-manual.md`
- `kankan.tune/config.properties`
- `kankan/VERSION`
- `kankan/tune.py`
- `tests/test_fastpoll.py`
- `tests/test_status.py`
- `tests/test_tune_settings.py`
