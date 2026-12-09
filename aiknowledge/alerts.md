# Alerts

See [agents functional §10](../aispecs/v0.2/workflowagents_spec_functional.md#10-alerts) and [technical §10](../aispecs/v0.2/workflowagents_spec_technical.md#10-alerts).

- `alerts.post(project, kind, text, *, instance=None)` names an instance, `dispatcher` or nothing; kinds `launcher_stopped`, `launcher_failed`, `instance_given_up`, `registry_lost`, `code_mismatch`, `up_failed` (never an instance), `screen_unrecognized`. `reset(project)` takes the project.
- The card is on the `kankan` list (`cfg.lists["kankan"]`); the interval is the `alert_min_interval_minutes` setting. `settings_setup.ensure_alerts_card(project, write=...)` creates it (with members) or rewrites its description for `init` and `doctor`.
- Alert comments keep the `kankan alert: <title>` first line.
- Key: `sha1(kind \0 instance \0 text)[:16]`; the problem text must be the same at every occurrence (no PIDs, times, temp paths): `alerts.problem_of(err)` turns an unexpected exception into its type and message without object addresses. `TrelloClient.redact` removes the key and token before hashing.
- The rate limit stamps `at` before any request, so a failed attempt also counts; a suppressed or failed occurrence increments `pending`, which the next posted counter includes (`+N` = previous counter + 1 + pending). Comments carry the marker `kankan:alert-<key>-<N>-<epoch>`; `N` in the op id keeps a repeat in the same second from matching the previous comment.
- Each due alert first reads the live board to verify that the `kankan` list is open and find its uppermost `Alerts` card. The card read is one request (`BoardReader.card_with_comments`, live, never stored), with `idMembers`: a card with members gets no mention and costs no extra request; otherwise the member history decides (removed members: silence; never had any: mention the admins). A card created by `post` gets the admins and normal members from `people` right away.
- Budget: `TrelloClient.deadline(at)` (context manager) bounds `_request` retries, `_write_once` rereads, the per-process `_RateBucket` wait and each socket timeout; `post` wraps all its Trello work in it (15 s, `alerts.TIMEOUT`).
