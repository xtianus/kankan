# The `agy` harness — technical specification

Implements [agy-harness F§1–§13](agy-harness_spec_functional.md). It amends [agents T§2](workflowagents_spec_technical.md#2-adapters) (adapter keys, protocols, types), [agents T§3](workflowagents_spec_technical.md#3-phase-setting-cards) (setting cards, model checks, withdrawn combinations), [agents T§5.7](workflowagents_spec_technical.md#57-prompt-cache) (5-minute estimated cache), [agents T§8](workflowagents_spec_technical.md#8-logged-out-harnesses) (board login for `agy`), [harness-usage T§3](harness-usage_spec_technical.md#3-reading) (`agy-json` usage protocol), [card-cost T§2](card-cost_spec_technical.md#2-reading-the-harness-records) (`agy` SQLite/protobuf transcript reader), [strong-weak T§10](strong-weak_spec_technical.md#10-adapters) and [teamreview-loop T§4](teamreview-loop_spec_technical.md#4-the-record-and-the-wrapper) (`agy` stream-JSON bridge), and [inspector T§2](inspector_spec_technical.md#2-scheduling-and-isolated-runs) (`agy` read-only Inspector invocation).

- New: the `agy` entry of `kankan/adapters_default.json`; `kankan/agy_catalog.py` (TSV parsing, naming and validation, pure); `kankan/agy_stream.py` (stream-JSON stdin encoder, NDJSON `conversation_id`/response/error extractor, and CLI bridge for `teamreview`/`reviewloop`).
- Changed: `kankan/adapters.py`, `kankan/model_catalog.py`, `kankan/boardsettings.py`, `kankan/models_cmd.py`, `kankan/usage.py`, `kankan/tokenusage.py`, `kankan/costs.py`, `kankan/partners.py`, `kankan/teamreview.py`, `kankan/reviewloop.py`, `kankan/inspector_run.py`, `kankan/modelcheck.py`, `docs/adapter-notes.md`, `aispecs/kanban_requirements.md`.

## 1. Evidence

Observed on 2026-12-30 with `agy 1.6.6`. See also [adapter notes](../docs/adapter-notes.md#antigravity-cli-166-2026-12-30).

- **Version.** `agy --version` prints `1.6.6` on standard output, exit 0.
- **Catalog.** `agy models` prints `Fetching available models...` on standard error and one tab-separated line `<model_id>\t<display_name>` per model on standard output, exit 0 (on the free plan, 8 lines: `gemini-helium-{high,xhigh,medium,low}` and `gemini-4-hydrogen-{high,xhigh,medium,low}`).
- **Usage.** `agy usage --json` prints one JSON object on standard output with `status: "SUCCESS"` and `command.data.groups[]`, each group having `name` and `buckets[]`, each bucket having `id`, `name`, `window` (e.g. `"weekly"`), `remaining_fraction` (`0.0`–`1.0`, e.g. `0.974484`) and `reset_time` (RFC 3339 UTC, e.g. `"2027-01-05T21:30:10Z"`). It costs 0 tokens and creates no conversation.
- **Login.** `agy login --status` prints `Signed in as <email> (Google OAuth).` with exit 0 when signed in, and `Error: not signed in; run 'agy login' to sign in` on standard error with exit 1 when logged out. `agy login --no-browser` prints an `https://accounts.google.com/o/oauth2/auth?...` URL followed by `Paste the authorization code (or full callback URL) and press Enter:`. Credentials live at `~/.gemini/antigravity-cli/antigravity-oauth-token-unified` (JSON text) and `~/.gemini/antigravity-cli/antigravity-oauth-token-unified-session`.
- **Private home and model check.** With `HOME` set to a temporary directory holding symlinks to those two credential files and `XDG_*` variables unset, `agy login --status`, `agy usage --json`, and `agy --no-server --disable-slash-commands --output-format json --model gemini-helium-low -p "Reply OK"` all succeed (`status: "SUCCESS"`, `response: "OK\n"`, ~2.4 s) without reading user instruction files or writing to the user's `~/.gemini/antigravity-cli/conversations/`. An unknown model exits 1 with `error: invalid model selection (--model "..." --effort ""): model ... is not recognized as a known model or custom model in settings`.
- **Headless print and streaming JSON.** `-p` requires its prompt as a command-line argument and does not read standard input (`-p -` sends literal `-`; `-p ""` fails with `empty prompt`). `--input-format stream-json --output-format stream-json` reads NDJSON lines of the form `{"event":"user","message":{"content":"<prompt>"}}` on standard input (avoiding Linux's 128 KiB `MAX_ARG_STRLEN` limit), emits `{"event":"init","conversation_id":"<uuid>",...}` on line 1, `step_update` events during the turn, and `{"event":"result","result":{"conversation_id":"<uuid>","status":"SUCCESS","response":"<text>","usage":{...}}}` at the end. Passing `--resume <conversation_id>` continues the conversation and reuses its prompt cache.
- **Read-only headless permissions.** Tested on `agy 1.6.6` in a temporary workspace containing `hello.txt`: `--settings '{"agentMode":"","toolPermission":"request-review","permissions":{"deny":["write_file(*)","edit_file(*)","command(*)"]}}'` allowed `read_file` to read `hello.txt`, while `write_file` (`pwned.txt`) and `run_command` (`touch pwned2.txt`) were both denied (`Permission denied ... Matches user-configured deny rule.`), leaving the workspace untouched. (By contrast, `"toolPermission": "strict"` without `action(*)` wildcards auto-denied `read_file`.)
- **Conversations and transcripts.** Saved conversations live under `~/.gemini/antigravity-cli/`: `conversation_summaries.db` (`conversation_summaries` table with `conversation_id`, `workspace_uris` JSON array of `file://` URIs, `last_modified_time` as timezone-aware ISO text, with up to nine fractional digits) and `conversations/<id>.db` (`steps` table with `step_payload` holding the serialized prompt for user input, `step_type = 14`). In `steps`, every step has protobuf `metadata` field 1 `Timestamp(f1=seconds, f2=nanos)`, and `step_type = 15` model responses also have field 9 usage: `f1` model enum, `f2` fresh input tokens, `f3` output tokens including thinking, `f5` cache read tokens, `f9` thinking tokens, `f10` text output tokens; model identifiers may be opaque in the metadata fields. Observed across 4 turns of a real conversation (`f2` vs `f5`: turn 1 `11422 / 0`, turn 2 `3872 / 11423`, turn 3 `2296 / 15293`, turn 4 `3438 / 15540`): `f2` is strictly smaller than `f5` on turns 2–4, confirming that `f2` reports non-cached fresh input tokens and does not include `f5`. `agy conversations clean --yes <id>` deletes a saved conversation.
- **Interactive screen (tmux, 120×35).** Workspace trust prompt: `Do you trust the contents of this project?` with `> Yes, I trust this folder` pre-selected and footer `↑/↓ Navigate · enter Confirm` (no `? for shortcuts`; `Enter` confirms). Ready screen: composer line `>` between two horizontal rules and footer `? for shortcuts` on the left, model label on the right. Working screen: composer `>` stays visible while the footer changes to `esc to cancel` and a spinner line shows `Generating...`; the submitted prompt is echoed above as `> <prompt>`. Skills are read from `~/.gemini/config/skills/`.
- **Quota dialog.** The captured Google AI Pro quota screen shows a warning with the reset time above the composer, a quota heading, the selected `> Upgrade to AI Ultra` option, and `Wait until quota resets 10:16 PM` below the options. See the [captured screen](../tests/fixtures/screens/limit__agy_quota_dialog.txt) and [agy-quota-dialog T§1–2](agy-quota-dialog_spec_technical.md#1-captured-screen).
- **Quota notice without a menu.** The Inspector captured `⚠ You've reached your Google AI Pro quota limit. Resets 3:16 AM.` with two upgrade lines and an Error ID above an empty composer. The [fixture](../tests/fixtures/screens/limit__agy_quota_limit.txt) preserves the warning, both upgrade lines, the composer and the footer. Its Error ID is an invented placeholder.
- **Not observed yet.** The transition after pressing Esc in the quota menu and multi-group / 5-hour bucket `agy usage --json` output on a paid plan.

## 2. The adapter

The shipped adapter `agy3p` inherits this one for the Claude and GPT models; [agy-quota-groups T§2](agy-quota-groups_spec_technical.md#2-the-adapters) defines the inheritance and the keys `based_on`, `quota_group` and `model_families`.

**Implements F§2, F§9, F§10.** An `agy` entry in `kankan/adapters_default.json`:

| Key | Value |
|---|---|
| `optional` | `true` |
| `command` | `["agy", "--dangerously-skip-permissions"]` |
| `full_access` | `["--dangerously-skip-permissions"]` |
| `model_args`, `effort_args` | `["--model", "{model}"]`; `[]` (effort-in-model, like Devin) |
| `new_conversation`, `exit_command`, `submit_key`, `queue_while_working` | `/clear`, `/exit`, `Enter`, `true` |
| `ready` | `["^\\? for shortcuts\\b"]` (must not match `^>` alone because the composer stays visible while working; trust dialogs are also classified before `ready`) |
| `working` | `["^esc to cancel\\b", "generating\\.\\.\\.", "thinking\\.\\.\\.", "retrying in", "attempt\\s+\\d+/\\d+"]` |
| `prompt_line` | `["^\\s*>(\\s|$)"]` (matches both the composer and the echoed submitted prompt) |
| `trust`, `trust_answer` | `["do you trust the contents of this project\\?", "yes, i trust this folder"]`; `["Enter"]` |
| `limit`, `limit_reset`, `limit_line_prefix`, `limit_causes` | quota and rate-limit patterns, including the warning and quota menu described in [agy-quota-dialog T§2](agy-quota-dialog_spec_technical.md#2-shipped-agy-adapter) |
| `prompt_cache` | `{"expiry": "estimated", "lifetime_minutes": 5, "reporter": null}` |
| `version_command` | `["agy", "--version"]` |
| `models_from` | `{"protocol": "agy-tsv", "command": ["agy", "models"]}` |
| `model_check` | `["agy", "--no-server", "--disable-slash-commands", "--output-format", "json", "--model", "{model}", "-p", "Reply OK"]` |
| `model_check_home` | `{"env": "HOME", "files": [".gemini/antigravity-cli/antigravity-oauth-token-unified", ".gemini/antigravity-cli/antigravity-oauth-token-unified-session"], "from": "~"}` |
| `model_rejected` | `["invalid model selection", "is not recognized as a known model"]` |
| `usage` | `{"protocol": "agy-json", "command": ["agy", "usage", "--json"]}` |
| `login_check`, `login_check_confirms`, `login_check_out` | `["agy", "login", "--status"]`; `true`; `["not signed in"]` |
| `login_command`, `login_url`, `login_code_prompt` | `["agy", "login", "--no-browser"]`; `"https://accounts\\.google\\.com/o/oauth2/auth\\S*"`; `"paste the authorization code"` |
| `login_files` | `["~/.gemini/antigravity-cli/antigravity-oauth-token-unified", "~/.gemini/antigravity-cli/antigravity-oauth-token-unified-session"]` |
| `logged_out` | `["not signed in", "run .?agy login", "authentication required"]` |
| `label_color` | `"yellow"` |
| `skills_dir` | `"~/.gemini/config/skills"` |
| `inspector` | `["agy", "--no-server", "--disable-slash-commands", "--input-format", "stream-json", "--output-format", "stream-json", "--settings", "{{\"agentMode\":\"\",\"toolPermission\":\"request-review\",\"permissions\":{{\"deny\":[\"write_file(*)\",\"edit_file(*)\",\"command(*)\"]}}}}", "--model", "{model}"]` |
| `teamreview`, `teamreview_keep` | same read-only stream-JSON invocation as `inspector`; `teamreview_unsaved: []` |
| `teamreview_continue` | same as `teamreview_keep` with `"--resume", "{session}"` |
| `partner` | `["agy", "--no-server", "--dangerously-skip-permissions", "--input-format", "stream-json", "--output-format", "stream-json", "--model", "{model}"]` |
| `partner_fork` | `[]` (always brief mode) |
| `partner_continue` | same as `partner` with `"--resume", "{session}"` |
| `session_env` | `""` |
| `maker`, `makers`, `names` | `""`; `{"gemini": "google", "orchestrator": "google", "claude": "anthropic", "opus": "anthropic", "sonnet": "anthropic", "haiku": "anthropic", "fable": "anthropic", "gpt": "openai"}`; `{}` |

Validation and generalization changes in `kankan/adapters.py`:
- `CATALOG_PROTOCOLS` becomes `("json", "claude-stream-json", "devin-json", "agy-tsv")`.
- Replace the single constant `NAMED_CATALOG = "devin-json"` with `NAMED_CATALOGS = frozenset({"devin-json", "agy-tsv"})`. `named_catalog(adapter)` returns `adapter.models_from.get("protocol") in NAMED_CATALOGS`.
- `NAMED_MODELS_REFUSED` is formatted with `{harness}` (`"{harness} models come from its catalog; name them with `names`"`).
- `USAGE_PROTOCOLS` becomes `("claude-usage", "codex-app-server", "devin-screen", "agy-json")`.
- Add `catalog_levels(adapter) -> tuple[str, ...]`: returns `devin_catalog.LEVELS` for `devin-json`, `settingtree.LEVELS` (`("family", "version", "variant", "effort")`) for `agy-tsv`, and `settingtree.LEVELS` otherwise.
- In `load_adapter`, dispatch model validation on `merged["models_from"]["protocol"]` (`devin_catalog.validate` vs `agy_catalog.validate`), and apply `names` against `catalog_levels(adapter)` (4 levels for `agy`, 8 for `devin`).

## 3. Live catalog, naming and `names`

**Implements F§3, F§4.** New pure module `kankan/agy_catalog.py`, parallel to `kankan/devin_catalog.py`:

- `LEVELS = ("family", "version", "variant", "effort")`.
- `EFFORTS = ("max", "xhigh", "high", "medium", "low", "none", "default")`.
- `parse_all(text: str)` parses standard output of `agy models`:
  1. Split into non-empty lines. Each non-empty line must split on `\t` into two non-empty stripped strings `(model_id, display_name)` (ignore blank lines; raise `ValueError` on malformed lines or when no models are parsed). Duplicate `model_id` rows are skipped with reason `"duplicate model id"` without discarding the catalog.
  2. Split `model_id.lower()` on `-` and `.`; reject empty tokens (e.g. leading/trailing/repeated separators) as unnamed rather than raising. If the last token is in `("none", "low", "medium", "high", "xhigh", "max")` and at least one token remains before it, pop it as `effort`; otherwise `effort = "default"`.
  3. Drop a leading `claude` token when followed by another token.
  4. `family` = first remaining token (must match `[a-z]+`, else unnamed); `version` = consecutive following all-digit tokens (`token.isdigit()`), joined (e.g. `4`, `38`, `55`, or `""`), with `version_key` = tuple of `int(token)` for each version token; `variant` = remaining tokens joined (e.g. `helium`, `hydrogen`, `neon`, `flash`, `4aflash`, or `""`, must match `[a-z0-9]*`, else unnamed).
  5. `name = family + version + variant` (must match `[a-z][a-z0-9]*`). Models whose `variant` is `base` or `version` is `noversion` are treated as unnamed.
  6. `ModelDefinition` holds `family`, `version`, `variant`, `display`, `efforts: [effort]`, `name`, `levels: [family, version, variant, effort]`, and `version_key`. No `cost` or `kind` key is set, so `is_free` is always false and Devin's free/paid refusal logic never triggers for `agy`.
  7. Unnamed models and `(name, effort)` collisions are separated into `skipped`, `colliding` and `unnamed` identically to `devin_catalog.parse_all`, so `names` entries can rename or rescue them without discarding valid models.
- `validate(models, *, unique=True)` checks `family` (`[a-z]+`), `version` and `variant` (`[a-z0-9]*`), `name` (`[a-z][a-z0-9]*`), single effort (`[a-z]+`), 4-element `levels`, and uniqueness of `(name, effort)` when `unique=True`.
- `kankan/model_catalog.py` — generalize every named-catalog dispatch site from `== NAMED_CATALOG` to `in NAMED_CATALOGS` with protocol dispatch:
  - `cached()`: when `data.get('protocol') in NAMED_CATALOGS`, validate `models`, `colliding`, and `unnamed` with `devin_catalog.validate` (`devin-json`) or `agy_catalog.validate` (`agy-tsv`).
  - `_probe_named(adapter)`: dispatch on `protocol` — `devin-json` parses `json.loads(proc.stdout)` with `devin_catalog.parse_all` and validates with `devin_catalog.validate`; `agy-tsv` parses `proc.stdout` with `agy_catalog.parse_all` and validates with `agy_catalog.validate`.
  - `_named_entry(adapter, found)`: record `'protocol': _protocol(adapter)` (not hardcoded `NAMED_CATALOG`) in `~/.cache/kankan/v2/<harness>-models.json`.
  - `refresh()` and `refresh_for_doctor()`: check `_protocol(adapter) in NAMED_CATALOGS`; on a failed first read with no cache, return an empty entry carrying `'protocol': _protocol(adapter)` and save nothing, so restart recovery and unread-catalog errors work identically to Devin.
  - `_tree_ordered(adapter)`: handle both 8-level (`devin-json`) and 4-level (`agy-tsv`) `levels` tuples without assuming an 8-element unpack (missing `cost`/`kind`/`speed`/`sidekick` default to 0 / empty; `family` in catalog first-appearance order, `version_key` newest-first with `noversion` last, `variant` in first-appearance order, `effort` highest-first).
  - Existing `dispatcher.catalog_refresh` (daily refresh, 1-hour failure backoff), `doctor._named_catalog_checks` (stale after 48h, skipped, unlisted `names`), `boardsettings` renames (`SETTINGS_RENAMED`, `task.model` pinned across a remapping), and `settings_setup.sync_catalog` already gate on `named_catalog(adapter)` and apply automatically to `agy`.
- `kankan/models_cmd.py`: check `"cost" in definition` (default `None`, not `"-"`); when `cost is None` (`agy`), format each text line as `<type>  <uid>  <display>` (type right-padded to the longest type width) and emit `null` for `cost`/`kind` in `--json`. `--free` excludes all `agy` models since none have `cost == "free"`.

## 4. Setting trees and card instructions

**Implements F§5.**

- `kankan/boardsettings.py`: replace the hardcoded `settingtree.DEVIN_LEVELS` in `_tree_spec` with `adapters.catalog_levels(adapter)` so `agy` uses the standard four-level tree `("family", "version", "variant", "effort")` while `devin` keeps its eight-level tree.
- `kankan/settingtree.py`: already maps empty `version` to `noversion` and empty `variant` to `base`, omits single-option levels automatically, and orders versions newest-first (`noversion` last) and efforts highest-first. No new help paragraph is needed for `agy` because it uses the standard four levels.
- `agents_up.py`, `normalize.py`, `cardsections.py`, `cardsections_feedback.py`: because `agy` is an optional adapter in `adapters_default.json` and `named_catalog(adapter)` is true, `kankan up`, `do not use agy for <phase>` normalization items, `## agent: agy…` card instructions, and `Instructions` card listing work through the existing `adapter_types` and `named_catalog` paths.

## 5. Makers, team review, partners and Inspector

**Implements F§6.**

- **Makers.** `adapters.maker(adapter, model)` already resolves `model.maker` (from `names`) → `adapter.makers[family]` → `adapter.maker` → `family`. With `agy`'s `makers` map in `adapters_default.json`, `dispatcher.preference` prefers another maker, then another harness, without changes to `dispatcher.py`.
- **Stream-JSON bridge (`kankan/agy_stream.py`).** Because `agy -p` does not read standard input and passes prompts via argv, non-interactive kankan invocations use `--input-format stream-json --output-format stream-json`:
  - `is_agy_stream(argv: Sequence[str]) -> bool`: true when `"--input-format"` is followed by `"stream-json"` in `argv`.
  - `encode_prompt(text: str) -> bytes`: encodes `{"event": "user", "message": {"content": text}}\n`.
  - `extract_conversation_id(output: Path, *, strict: bool = False) -> Optional[str]`: returns the UUID `conversation_id` from the first `init` (or `result`) NDJSON event in `output` (ignoring incomplete trailing lines while the child is running; `strict=True` validates UUID shape).
  - `extract_result(output: Path) -> tuple[Optional[str], Optional[str], Optional[str]]`: parses NDJSON lines and returns `(status, response, error)` from the last `result` event (falling back to joined `agent_response` `text_delta`s if `response` is absent on a `SUCCESS` result).
  - `extract_error(output: Path) -> tuple[str, bool]`: returns `(diagnostic, turn_started)` from `result.error` or non-JSON diagnostic lines.
  - CLI entrypoint (`python3 -m kankan.agy_stream [--report <path>] -- <argv...>`):
    - Reads plain-text prompt from stdin, spawns `<argv...>` in a new process group (`start_new_session=True`), passes a temporary file containing `encode_prompt(prompt)` as the child's stdin, forwards child `stderr` to its own `stderr`, and on `SIGTERM`/`SIGINT` terminates the child process group (`procutil.terminate_session`) before exiting non-zero.
    - **With `--report <path>` (multi-round `reviewloop`):** streams each raw NDJSON line from child stdout through to its own stdout live (so `teamreview-keep.sh`'s `output.log` captures `init` / `conversation_id` immediately), then writes the extracted `result.response` to `<path>`.
    - **Without `--report` (single-round `teamreview`):** buffers child stdout to a temp file, extracts `result.response`, and writes **only** the final response text to stdout (never mixing NDJSON events into the review answer).
    - Exits non-zero if the child exits non-zero, if no valid `result` event was emitted, or if `result.status != "SUCCESS"` (even when the child exited 0), printing the `result.error` or diagnostic to stderr.
- **`kankan/teamreview.py` and `kankan/reviewloop.py`:**
  - Single-round `teamreview.with_prompt`: keep `teamreview-run.sh` (which redirects `prompt_file` onto stdin); when `is_agy_stream(argv)`, wrap `argv` inside it as `["bash", str(WRAPPER), str(prompt_file), "--", sys.executable, "-m", "kankan.agy_stream", "--", *argv]` so stdout receives only the review response.
  - Multi-round `reviewloop`: when `is_agy_stream(argv)`, wrap `argv` inside `teamreview-keep.sh` as `[sys.executable, "-m", "kankan.agy_stream", "--report", str(directory / "report.md"), "--", *argv]` and set `answer = "report.md"`. `reviewloop._find_session` falls back to `agy_stream.extract_conversation_id(directory / "output.log", strict=True)` when `conversation["harness"] == "agy"`.
- **`kankan/partners.py`:**
  - `_run_partner` detects `use_agy_stream = harness == "agy" and agy_stream.is_agy_stream(template)` (without shadowing the `agy_stream` module): writes `agy_stream.encode_prompt(prompt_text)` to the child's stdin (via a temp file or pipe), polls `agy_stream.extract_conversation_id(output)` while running (like `capture_codex`) to record `partner_session` and `session_store = str(tokenusage.store("agy", env, worktree))` live.
  - On child exit, parse `status, response, error = agy_stream.extract_result(output)`: if `code != 0` or `status != "SUCCESS"` or not `response`, treat the attempt as failed and pass `agy_stream.extract_error(output)` (including `error`) to `partner_failure` for limit/logout detection; otherwise write `response` directly to `report.md` (bypassing `_copy_report`'s raw-stdout tail copy).
  - **Session inventory and deletion:** include `"agy"` in `instances_with_sessions` (alongside `SESSION_STORES`) without adding `"agy"` to `SESSION_STORES` (since `HOME` must never be pointed at `~/.gemini/antigravity-cli`). In `delete_session` for `harness == "agy"`, resolve `store = Path(session_store) if session_store else tokenusage.store("agy", os.environ, worktree)`, verify `owned_session` and symlink containment, derive `home = store.parent.parent` when `store.parts[-2:] == (".gemini", "antigravity-cli")`, and run `["agy", "conversations", "clean", "--yes", partner_session]` with that `HOME` (timeout 15 s). Return `True` only when the command exits 0 and `store / "conversations" / f"{partner_session}.db"` no longer exists (returning `False` on failure or incomplete cleanup so kankan does not mark the session deleted).
  - `RESUME_REFUSALS` adds `"conversation not found"`.
- **`kankan/inspector_run.py`:**
  - At the supervisor spawn site where `prompt.txt` is piped to `Popen(..., stdin=...)`: when `agy_stream.is_agy_stream(argv)`, write `agy_stream.encode_prompt(prompt_text)` to a stdin file (`prompt.ndjson`) and pass that as `stdin`.
  - After the child exits, when `agy_stream.is_agy_stream(argv)`, extract `status, response, error = agy_stream.extract_result(...)` from the captured transcript and pass `response` (not the raw NDJSON) to `extract_report`; treat non-`SUCCESS` status or missing response as unusable/exited with `error` included in diagnostics.
  - `ENV_PREFIXES` already includes `"GOOGLE_"` and `"VERTEX_"`, and `home_spec(adapter)` falls back to `adapter.model_check_home`.

## 6. Usage allowance, reserve and `Global Commands`

`parse_agy` also returns the windows of each quota group, and `agy` and `agy3p` share one cache entry: [agy-quota-groups T§5](agy-quota-groups_spec_technical.md#5-the-allowance).

**Implements F§7.**

- `kankan/usage.py`:
  - Add `parse_agy(answer: str, now: datetime) -> dict[str, Any]` for protocol `"agy-json"`:
    - Parse JSON; require `status == "SUCCESS"` and `command.data.groups` list (else raise `UsageError`).
    - Walk every bucket in every group. Classify each bucket's window: `"short"` when `window` (or `id`/`name`) indicates a 5-hour / session window (`"5h"`, `"5_hour"`, `"five_hour"`, `"session"`), `"week"` when it indicates weekly (`"weekly"`, `"week"`). Ignore unknown window kinds only if at least one recognized bucket is present; raise `UsageError` if none is valid.
    - For every recognized bucket, validate `remaining_fraction` strictly: must be a real `int`/`float` (not `bool`), finite (`math.isfinite`), and within `[0.0, 1.0]`; otherwise raise `UsageError` (never clamp or skip a malformed recognized bucket, so a corrupt restrictive group cannot overstate quota and the last good cached reading is preserved). Parse `reset_time` (when non-empty) as RFC 3339 UTC by converting trailing `"Z"` to `"+00:00"` for Python 3.10 `datetime.fromisoformat` compatibility, raising `UsageError` on invalid reset strings.
    - Convert to `_window_value(name, (1.0 - float(remaining_fraction)) * 100.0, resets_at)` with `name = "5h"` for `"short"` and `"week"` for `"week"`.
    - Across multiple groups, keep per window (`"short"`, `"week"`) the bucket with the highest `used` (lowest remaining percentage), breaking ties by latest known `resets_at`.
    - Return `{"short": short_or_none, "week": week_or_none}` (an unreported window is `None`, which `usage._window` already treats as 100% left with no known reset).
  - `usage.read` handles `protocol == "agy-json"` by running `command` with `subprocess.run` (stdin closed, capturing full stdout to EOF within `READ_SECONDS`, not first-line `_converse`, so pretty-printed multi-line JSON works) in `sandbox.work.name` with `sandbox.env` (using `check_sandbox(adapter.model_check_home)`), passing stdout to `parse_agy`.
- Because `agy` has `usage` configured and none of its models have `cost == "free"`, `usage.refresh_due`, `usage.view`, `usage.resets`, `usage.status_entries`, `reserve.py`, `globalcommands.py` (`pause agy`, `reserve agy …`) and `properties.py` (`usage_limits`) include `agy` automatically whenever `agy` is installed.

## 7. Token usage per card

`agy` and `agy3p` share the conversation store, so comparisons use the program of a harness: [agy-quota-groups T§7](agy-quota-groups_spec_technical.md#7-conversations-and-token-counting).

**Implements F§8.**

- `kankan/tokenusage.py`:
  - `store("agy", env, worktree)` returns `(Path(worktree) / Path(env.get("HOME") or Path.home()) / ".gemini" / "antigravity-cli").resolve()`.
  - Dispatch `"agy"` in `_read`: `elif harness == "agy": _agy(reading, folder, cwd, ids, since, until)` (followed by `leave_out` filtering and `created_at < until` filtering when `ids is None`).
  - Generalize `_devin_open` / `_devin_connect` into `_sqlite_open(path: Path)` so both Devin and `agy` read WAL-mode SQLite databases without creating or modifying `-wal`/`-shm` files.
  - Add a small pure-Python protobuf wire decoder (`_pb_fields(buf: bytes)`) supporting varint (wire type 0) and length-delimited (wire type 2) fields (skipping 64-bit and 32-bit fields) with strict bounds checks so malformed blobs set `reading.unreadable = True` without raising.
  - Add `_agy(reading, folder, cwd, ids, since, until)`:
    1. Open `folder / "conversation_summaries.db"` via `_sqlite_open`. Query `conversation_id, workspace_uris, last_modified_time` from `conversation_summaries`.
    2. Match rows where `workspace_uris` (JSON list) contains `Path(cwd).resolve().as_uri()` (normalizing trailing slashes); when `ids` is given, match `conversation_id in ids`; otherwise skip rows whose `last_modified_time < since`.
    3. For each matching `conversation_id`, open `folder / "conversations" / f"{conversation_id}.db"` via `_sqlite_open`. If the file is missing (e.g. after `agy conversations clean` left a summary row), skip it without marking `reading.unreadable`.
    4. Read model identifiers when the metadata or usage fields expose a textual ID. Use `UNKNOWN_MODEL` for opaque IDs and unmapped enums.
    5. Scan all `steps` ordered by `idx`: decode `metadata` field 1 (`Timestamp(f1=seconds, f2=nanos)`) as fractional epoch seconds `seconds + nanos / 1e9`. Record the earliest step timestamp (typically `idx = 0`, user input) as `session.created_at` so round ownership does not drift on delayed first responses or truncate to whole seconds. For `step_type = 15` (model response) steps whose fractional timestamp satisfies `since <= at < until`, decode field 9 usage: `f2` → `input` (non-cached fresh input tokens, verified not to include `f5` in [§1](#1-evidence)), `f3` → `output` (total output including thinking), `f5` → `cache_read` (defaulting to `0`), `cache_write = None`. Increment `session.requests` and call `session.count(model, Counts(input, None, cache_read, output))`.
- `kankan/costs.py`:
  - Treat `"agy"` alongside `"devin"` for partner and teamreview session counting (lookup by `conversation_id`, falling back to a scan for the attempt’s unique prompt marker if stopped before `init`). Because `cache_write` is `None`, existing table formatting renders `–` automatically, and because `session.created_at` preserves fractional timestamps, `costs._owned` needs no whole-second truncation hack for `agy`.

## 8. Model checks

**Implements F§9.**

- `kankan/modelcheck.py`: add `(parent / 'GEMINI.md').exists()` to `_isolated_directory` so model checks never run under a directory with an ancestor `GEMINI.md`.
- `model_check_home` links `.gemini/antigravity-cli/antigravity-oauth-token-unified` and `.gemini/antigravity-cli/antigravity-oauth-token-unified-session` from `~` into a temporary private `HOME` and unsets `XDG_*` roots. Because `antigravity-oauth-token-unified` is JSON, `modelcheck._file_secrets` automatically collects and redacts all token strings from failure diagnostics.
- `boardsettings.classified` is already true for every `named_catalog(adapter)` and whenever `model_rejected` is non-empty, so unknown-model errors mark the combination `rejected` while transient errors are retried.

## 9. Login, screen and prompt cache

**Implements F§10.**

- **Login.** `login.py` already implements the complete board-login flow for adapters with `login_command`, `login_url`, `login_code_prompt` and `login_files` (used by Claude Code). No protocol changes are required: `agy`'s adapter entry wires `agy login --status`, `agy login --no-browser`, the Google OAuth URL regex, `paste the authorization code`, and the two token files.
- **Screen and prompt cache.** `adapters_default.json` sets `ready`, `working`, `prompt_line`, `trust`, `trust_answer` from [§1](#1-evidence), and `prompt_cache: {"expiry": "estimated", "lifetime_minutes": 5, "reporter": null}`. Existing `promptcache.py`, `agentstatus.py` and `diag.py` mark estimated expiries automatically on waiting cards and in `kankan status`.

## 10. Other surfaces

- **Messages** (`kankan/messages.py`): existing `HARNESS_NOT_INSTALLED`, `DEVIN_CATALOG_UNREAD`, `DEVIN_CATALOG_STALE`, `DEVIN_NAME_UNLISTED`, `DEVIN_MODEL_SKIPPED`, and `SETTINGS_RENAMED` already format `{harness}` and require no new keys.
- **Release test-command discovery** (`kankan/releasefind.py`): use the same stream bridge as single-round team review when the selected analyst is an Antigravity type.
- **Board requirements** (`aispecs/kanban_requirements.md`): T1 notes that `agy` phase/implementer labels use `yellow`. No new Trello endpoint.
- **Docs and knowledge base:** update `docs/adapter-notes.md` (evidence of [§1](#1-evidence)), `docs/user-manual.md`, `docs/developer-manual.md`, and `aiknowledge/` (`architecture.md`, `boardsettings.md`, `token-usage.md`, `login.md`).

## 11. Test strategy

Unit and board tests run without a real `agy` binary:

- **Fixtures:**
  - `tests/fixtures/models/agy-models.tsv`: free-plan models plus documented paid-plan models (`gemini-4-neon-xhigh`, `gemini-3-8-flash-medium`, `claude-opus-5-5-high`, `claude-sonnet-5-5-medium`, `orchestrator`).
  - `tests/fixtures/screens/`: `ready__agy_composer.txt`, `working__agy_generating.txt`, `trust__agy_workspace.txt` captured from [§1](#1-evidence).
- **Fake `agy` and test isolation:**
  - `tests/conftest.py` strips every directory holding a real `agy` off `PATH` (as it does for `devin`).
  - `tests/fakes/fake_agent.py` gains `--type=agy` handling `models`, `usage --json`, `login --status`, `login --no-browser`, `--version`, `conversations clean --yes`, `-p`, and `--input-format stream-json --output-format stream-json` (including `--resume`).
  - `tests/helpers.py` gains `enable_agy` (mirrors `enable_devin`).
- **Unit tests:**
  - `tests/test_agy_catalog.py`: F§4 examples, `validate`, duplicate IDs, empty tokens, mixed alphanumeric tokens (`gemini-4a-flash-high`), colliding/unnamed models, malformed TSV, `names` renaming and rescuing, `cached()`/`_probe_named`/`refresh()`/`refresh_for_doctor()` protocol dispatch and failed first read recovery, `kankan adapter models agy` formatting and `--free`.
  - `tests/test_agy_stream.py`: `encode_prompt`, `extract_conversation_id`, `extract_result`, `extract_error`, CLI bridge single-round (response-only stdout) vs loop (`--report` + live NDJSON stdout), non-`SUCCESS` with exit 0, missing/malformed result, broken-pipe stdin, large prompts, and `SIGTERM` process-group cleanup.
  - `tests/test_usage.py`: `parse_agy` with weekly-only free plan, multi-line JSON, 5h + weekly paid plan, multi-group lowest-remaining selection, RFC 3339 `Z` resets, and rejection of non-finite/out-of-range/malformed recognized buckets.
  - `tests/test_tokenusage.py` and `tests/test_costs.py`: `_agy` reading synthetic `conversation_summaries.db` + `conversations/<id>.db` with protobuf steps, fractional nanosecond timestamps, boundary seconds, delayed first response, nonzero cache reads verifying non-overlapping `input` and `cache_read` with `cache_write = None` (`–`), missing per-conversation DB tolerated, malformed blobs, and overlapping rounds.
  - `tests/test_adapters_v2.py`: `agy` adapter validation, screen fixtures (`ready`, `working`, `trust`, `prompt_line`, trust precedence over `ready`), `NAMED_CATALOGS`, `catalog_levels`, `makers`.
  - `tests/test_settingtree.py`: 4-level `agy` tree on free-plan (automatic `family`/`variant`, `noversion` + `4`) and paid-plan catalogs.
  - `tests/test_teamreview.py`, `tests/test_reviewloop.py`, `tests/test_partners.py`, `tests/test_inspector_run.py`, `tests/test_login.py`: end-to-end generated commands for single-round `teamreview` and `reviewloop` continuation/session recovery, partner brief mode + continuation + `partner_failure` on non-`SUCCESS` + `delete_session` cleanup/failure handling, read-only Inspector prompt encoding & report extraction, and `login agy` + `code: <code>` board login.
- **Board tests (`FakeTrello`):** `tests/test_agy_board.py` covering F§12 acceptance tests 1–13, registered in `tests/test_acceptance_index.py`.
- **Live check:** with real `agy 1.6.6` on a test board, verify interactive TUI delivery, `/clear`, `/exit`, `kankan doctor`, `kankan status` allowance, token counting from a real conversation DB, and record observations in `docs/adapter-notes.md`.
