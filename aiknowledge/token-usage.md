# Token usage per card

kankan counts the tokens agents, partners and team review teammates use on each card ([functional](../aispecs/card-cost_spec_functional.md), [technical](../aispecs/card-cost_spec_technical.md)). `kankan/tokenusage.py` reads the harness records and knows nothing of cards; `kankan/costs.py` keeps the ledger, settles it and posts the report.

## Which record holds what

- `<gcd>/kankan/costs/<card id>.json`: the card's ledger, with `holdings` (who worked on the card and when, in which folder and stores), `conversations` (partner attempts and team review loop conversations), `rounds` (other team reviews) and `finishes` (reports to post). `costs/pending/<card id>` exists while there is something to settle, delete or post.
- A holding is the agent's own work; its row is `question` for a question task, else the phase. It ends 120 seconds after the task, since the agent writes its last answer after `kankan done`, and at once for a reassigned agent.
- Partners and loop conversations are counted by session id before their sessions are deleted; rounds are counted from the sessions started in the snapshot folder within the round's window, then those of Claude Code and Codex are deleted.
- The counts are taken from the harness records, never from conversation text, and the file `card-cost.md` of kankan's account is not given to agents (`attachments.entries`).

## Traps of double counting

- Claude Code repeats a `message.id` on several entries and copies them into a forked session; count each id once per reading, and count only entries inside the window.
- The advisor model is only in `usage.iterations`; `cost-state` is not used.
- Codex `total_token_usage` is cumulative and includes the parent's requests in a fork: sum `last_token_usage` and skip events whose total did not change. `input_tokens` includes the cached tokens, and the written ones are subtracted from it too.
- Devin stores one `request_id` in several rows, and its sessions of subagents are rows of the same session.
- The lead's sessions exclude those of its partners and loop conversations, with their Codex descendants, or a partner is counted twice. A stopped Devin partner has no recorded session and may still be uncounted when the lead is settled, so the lead's reading looks for it by its prompt too.
- A team review snapshot folder is reused by the instance's next card: sessions started after the window are left out.
- A team review round owns the sessions by their start, not by their file time: a transcript of an earlier round can be written during the next. A Codex thread belongs to the round of its topmost ancestor, whose file may be older than the window (`Reading.ancestors`).
- A record that cannot be read, or an answer without usage in any copy, gives `unreadable`, never a silent zero.

## Rules of the program

- Counting never stops work: callers go through `costs.guard`, which logs `cost_failed`. A finish that cannot be written goes to `costs/finishes/` and the dispatcher adds it later.
- Reading leaves the harness stores unchanged. With `mode=ro` SQLite still creates a missing `-shm` or `-wal` of a WAL database and rewrites a stale `-shm`. `readonly_shm=1` prevents it but fails without a `-shm`, and `immutable=1` ignores the log, so `tokenusage` picks the way to open Devin's database from the files present.
- `Reading.failed` marks an input/output error, which is worth a retry; `unreadable` alone means unexpected content, which is not.
- The ledger lock is the last lock taken and held for one small write; records, board and log are read before it.

- Antigravity stores workspace associations in `conversation_summaries.db` and model response records in `conversations/<id>.db`. Protobuf metadata reports fresh input and cache reads separately. The earliest timestamp in a conversation supplies its creation time. [Antigravity technical §7](../aispecs/agy-harness_spec_technical.md#7-token-usage-per-card)
- `agy` and `agy3p` share this store: reading it once per harness would count a conversation twice, so readers group by `adapters.program` and store.
