"""Per-agent-type adapters and screen classification (spec §8.6, §8.7)."""

from __future__ import annotations

import copy
import json
import os
import re
import math
import string
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone, tzinfo
from importlib import resources
from pathlib import Path
from typing import TYPE_CHECKING, Any, Collection, Iterable, List, Optional, TypedDict, cast

from kankan.agentstatus import STATUSES, Status as AgentStatus, StatusConfig
from kankan.config import Paths
from kankan.errors import KankanError, Status

_CSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_OSC = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)")
_URL = re.compile(r"https?://\S*")
_FLAGS = re.I | re.M


WORK_ROLES = ("implementation", "review")
CACHE_REPORTERS = ("claude_status_line",)  # the mechanisms kankan knows for an exact cache expiry (qapool T§29.3)
DEFAULT_PROMPT_CACHE = {"expiry": "estimated", "lifetime_minutes": 30, "reporter": None}
ROLES = WORK_ROLES + ("questions",)


@dataclass(frozen=True)
class ModelEffort:
    model: str
    effort: str

    def to_dict(self) -> dict[str, str]:
        return {"model": self.model, "effort": self.effort}

    @property
    def name(self) -> str:
        return f"{self.model} · {self.effort}"


class ModelDefinition(TypedDict):
    efforts: list[str]


class _CatalogSource(TypedDict, total=False):
    command: list[str]
    file: str


class _ModelCheckHome(TypedDict, total=False):
    env: str
    files: list[str]


@dataclass
class Adapter:
    type: str
    command: List[str]
    new_conversation: str
    submit_key: str
    queue_while_working: bool
    ready: List[str]
    working: List[str]
    limit: List[str]
    limit_reset: List[str]
    trust: List[str]
    trust_answer: List[str]
    known: list[dict[str, Any]] = field(default_factory=list)
    login_check: List[str] = field(default_factory=list)
    full_access: List[str] = field(default_factory=list)  # arguments that must be in `command` (spec §8.7)
    models: dict[str, ModelDefinition] = field(default_factory=dict)
    seed: dict[str, dict[str, str]] = field(default_factory=dict)
    model_args: List[str] = field(default_factory=list)
    effort_args: List[str] = field(default_factory=list)
    exit_command: str = "/exit"
    exit_timeout_seconds: float = 20
    start_timeout_seconds: float = 120
    models_from: _CatalogSource = field(default_factory=_CatalogSource)
    version_command: List[str] = field(default_factory=list)
    model_check: List[str] = field(default_factory=list)
    model_check_home: _ModelCheckHome = field(default_factory=_ModelCheckHome)
    model_check_timeout_seconds: float = 90
    model_check_retry_seconds: float = 600
    restart_keep: List[str] = field(default_factory=list)
    seed_sources: dict[str, str] = field(default_factory=dict)
    # Seeds the agent's catalog no longer lists count as missing.
    stale_seeds: dict[str, dict[str, str]] = field(default_factory=dict)
    # how the prompt cache's expiry is known (qapool T§29.2): exact with a reporter, or estimated from the last turn's end
    prompt_cache: dict[str, Any] = field(default_factory=lambda: dict(DEFAULT_PROMPT_CACHE))
    # Logged-out agents (T§31.11) and the login pause (agentlogin T§4, T§13)
    logged_out: List[str] = field(default_factory=list)
    logged_out_layout: List[str] = field(default_factory=list)  # all must match too, unless the login check confirms
    login_expiring: List[str] = field(default_factory=list)
    login_check_confirms: bool = True
    login_command: List[str] = field(default_factory=list)
    login_url: str = ""
    login_user_code: str = ""
    login_code_prompt: str = ""
    login_files: List[str] = field(default_factory=list)
    login_restart: bool = True
    # Harness prompts (agentlogin T§7): every pattern must match; ``harness_operation`` extracts the group ``op``
    harness_prompt: List[str] = field(default_factory=list)
    harness_operation: str = ""
    status: StatusConfig | None = None
    # stuckseat T§2.1: a prompt line, submitted message or composer; two below a limit message make it stale
    prompt_line: List[str] = field(default_factory=list)

    if TYPE_CHECKING:
        # A model version probe attaches this observation only after it has finished.
        _check_version: str = field(init=False)


@dataclass
class Classification:
    state: str  # known, harness_prompt, trust, limit, working, logged_out, ready, unknown
    pattern: Optional[str] = None
    answer: Optional[List[str]] = None
    resume_at: Optional[datetime] = None


# ``all`` names every agent type in card agent headings (card instructions T§23.2).
RESERVED_TYPE = "all"
RESERVED_MESSAGE = "the adapter type `all` is reserved"


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if key != "models" and isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _read(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text())
        if not isinstance(data, dict):
            raise ValueError("expected an object")
        return data
    except ValueError as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter overrides in {path}: {err}")


def _sources(paths: Paths | None) -> list[Path]:
    return [Path(os.path.expanduser("~")) / ".config" / "kankan" / "agents.json"] + (
        [paths.kankan_dir / "agents.json"] if paths is not None else [])


def adapter_types(paths: Paths | None = None) -> list[str]:
    data: dict[str, Any] = json.loads(resources.files("kankan").joinpath("adapters_default.json").read_text())
    for path in _sources(paths):
        data.update(_read(path))
    if any(key.lower() == RESERVED_TYPE for key in data):  # headings ignore case
        raise KankanError(Status.CONFIG_ERROR, RESERVED_MESSAGE)
    return [key for key in data if not key.startswith("_")]


def combinations(adapter: Adapter) -> list[ModelEffort]:
    return [ModelEffort(model, effort) for model, value in adapter.models.items() for effort in value["efforts"]]


def expand(template: list[str], **values: str) -> list[str]:
    return [arg.format_map(values) for arg in template]


def start_command(adapter: Adapter, pair: ModelEffort) -> list[str]:
    return list(adapter.command) + expand(adapter.model_args, model=pair.model) + expand(adapter.effort_args, effort=pair.effort)


def _name(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not any(char in value for char in "\r\n\x00")


def _template(argv: object, allowed: Collection[str], required: Iterable[str] = ()) -> None:
    if not isinstance(argv, list) or not all(isinstance(arg, str) and "\x00" not in arg for arg in argv):
        raise ValueError("argument template must be a string list")
    fields = []
    for arg in argv:
        for _, name, spec, conversion in string.Formatter().parse(arg):
            if name is not None:
                if name not in allowed or spec or conversion:
                    raise ValueError(f"invalid placeholder {name!r}")
                fields.append(name)
    if any(fields.count(name) != 1 for name in required):
        raise ValueError(f"template must contain each of {required} exactly once")


def load_adapter(paths: Paths | None, agent_type: str, *, read_only: bool = False) -> Adapter:
    """Load local configuration and an already prepared catalog; never run discovery here."""
    if agent_type.lower() == RESERVED_TYPE:
        raise KankanError(Status.CONFIG_ERROR, RESERVED_MESSAGE)
    data = json.loads(resources.files("kankan").joinpath("adapters_default.json").read_text())
    merged = data.get(agent_type, {})
    explicit_models = False
    sources = {}
    try:
        for path in _sources(paths):
            override = _read(path).get(agent_type, {})
            if not isinstance(override, dict):
                raise ValueError(f"{path}: adapter must be an object")
            explicit_models |= "models" in override
            sources.update({role: str(path) for role in override.get("seed", {})})
            merged = _deep_merge(merged, override)
        if not merged:
            raise ValueError("no adapter defined")
        # Models from the agent's catalog (or the shipped list standing in for a missing one) follow the account.
        from_catalog = not explicit_models and bool(merged.get("models_from"))
        if from_catalog:
            from kankan.model_catalog import cached
            catalog = cached(agent_type)
            if catalog:
                merged["models"] = catalog["models"]
        merged["status"] = _status_config(merged.get("status"))
        adapter = Adapter(type=agent_type, **{k: v for k, v in merged.items() if not k.startswith("_")})
        adapter.seed_sources = sources
        if not isinstance(adapter.models, dict) or not adapter.models:
            raise ValueError("models must be a nonempty object")
        for model, value in adapter.models.items():
            if not _name(model) or not isinstance(value, dict):
                raise ValueError("invalid model")
            efforts = value.get("efforts")
            if not isinstance(efforts, list) or not efforts or not all(_name(effort) for effort in efforts) or len(efforts) != len(set(efforts)):
                raise ValueError(f"{model}: efforts must be a nonempty unique list")
        pairs = combinations(adapter)
        if len(pairs) > 61:
            raise ValueError("at most 61 model/effort combinations are supported")
        if not isinstance(adapter.seed, dict):
            raise ValueError("seeds must be an object")
        adapter.stale_seeds = {}
        if from_catalog:
            # The account or CLI can drop a seeded pair: it then counts as a missing seed, never a config error.
            for role, seed in list(adapter.seed.items()):
                if role in ROLES and isinstance(seed, dict) and set(seed) == {"model", "effort"} \
                        and all(isinstance(v, str) for v in seed.values()) and ModelEffort(**seed) not in pairs:
                    adapter.stale_seeds[role] = adapter.seed.pop(role)
        for role, seed in adapter.seed.items():
            if role not in ROLES or not isinstance(seed, dict) or ModelEffort(**seed) not in pairs:
                raise ValueError(f"invalid seed for {role}; allowed: {', '.join(p.name for p in pairs)}")
        _template(adapter.model_args, {"model"}, ["model"])
        _template(adapter.effort_args, {"effort"}, ["effort"])
        _template(adapter.model_check, {"model", "effort"}, ["model", "effort"])
        _template(adapter.version_command, set())
        _template(adapter.models_from.get("command", []), set())
        _template([adapter.models_from.get("file", "")], {"CODEX_HOME", "HOME"})
        if adapter.model_check_home:
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", adapter.model_check_home["env"]):
                raise ValueError("invalid model_check_home variable")
            for target in adapter.model_check_home.get("files", []):
                if Path(target).is_absolute() or ".." in Path(target).parts or not _name(target):
                    raise ValueError("model_check_home files must be relative names")
        for key in ("exit_timeout_seconds", "start_timeout_seconds", "model_check_timeout_seconds", "model_check_retry_seconds"):
            value = getattr(adapter, key)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0:
                raise ValueError(f"{key} must be positive")
        _check_prompt_cache(adapter)
        if not _name(adapter.exit_command):
            raise ValueError("invalid exit command")
        _check_login(adapter)
        for group in (adapter.ready, adapter.working, adapter.limit, adapter.limit_reset, adapter.trust, adapter.restart_keep,
                      adapter.logged_out, adapter.logged_out_layout, adapter.login_expiring, adapter.harness_prompt,
                      adapter.prompt_line):
            for pattern in group:
                _compile(pattern)
        for pattern in (adapter.login_url, adapter.login_user_code, adapter.login_code_prompt, adapter.harness_operation):
            if pattern:
                _compile(pattern)
        return adapter
    except (TypeError, ValueError, KeyError) as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter for {agent_type}: {err}")


def _status_config(raw: object) -> StatusConfig | None:
    """Validate the adapter's status channel (agentstatus T§2.3)."""
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("status must be an object or null")
    durations = {"settle_seconds": 2.0, "confirm_seconds": 15.0, "silent_seconds": 20.0}
    for name in raw:
        if name not in ("channel", "osc", "key", "require", "values", "confirm") and name not in durations:
            raise ValueError(f"status.{name} is unknown")
    if raw.get("channel") != "osc":
        raise ValueError("status.channel must be osc")
    osc = raw.get("osc")
    if isinstance(osc, bool) or not isinstance(osc, int) or osc < 0:
        raise ValueError("status.osc must be a nonnegative integer")
    key = raw.get("key", "state")
    if not _name(key) or not isinstance(key, str):
        raise ValueError("status.key must be a nonempty string")
    require = raw.get("require", {})
    if not isinstance(require, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in require.items()):
        raise ValueError("status.require must be an object of strings")
    values = raw.get("values")
    if not isinstance(values, dict) or not all(isinstance(k, str) and v in STATUSES for k, v in values.items()):
        raise ValueError("status.values must map strings to ready, busy or exited")
    confirm = raw.get("confirm", {})
    if not isinstance(confirm, dict):
        raise ValueError("status.confirm must be an object")
    sequences: dict[str, tuple[AgentStatus, ...]] = {}
    for kind, sequence in confirm.items():
        if kind not in ("new_conversation", "prompt"):
            raise ValueError(f"status.confirm.{kind} is unknown")
        if not isinstance(sequence, list) or not all(status in STATUSES for status in sequence):
            raise ValueError(f"status.confirm.{kind} must be a list of ready, busy or exited")
        sequences[kind] = tuple(cast(list[AgentStatus], sequence))
    for name, default in durations.items():
        value = raw.get(name, default)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"status.{name} must be a finite number")
        try:
            seconds = float(value)
        except OverflowError:
            raise ValueError(f"status.{name} must be a finite number") from None
        if not math.isfinite(seconds) or seconds < 0 or name == "confirm_seconds" and seconds == 0:
            raise ValueError(f"status.{name} is outside its allowed range")
        durations[name] = seconds
    return StatusConfig("osc", osc, values, key=key, require=require, confirm=sequences, **durations)


def _check_login(adapter: Adapter) -> None:
    """The login and harness keys (agentlogin T§4, T§7): string lists, strings and booleans of the right shape."""
    for key in ("logged_out", "logged_out_layout", "login_expiring", "login_command", "login_files", "harness_prompt"):
        value = getattr(adapter, key)
        if not isinstance(value, list) or not all(isinstance(item, str) and item for item in value):
            raise ValueError(f"{key} must be a list of non-empty strings")
    for key in ("login_url", "login_user_code", "login_code_prompt", "harness_operation"):
        if not isinstance(getattr(adapter, key), str):
            raise ValueError(f"{key} must be a string")
    for key in ("login_check_confirms", "login_restart"):
        if not isinstance(getattr(adapter, key), bool):
            raise ValueError(f"{key} must be true or false")
    if adapter.login_user_code and "(?P<code>" not in adapter.login_user_code:
        raise ValueError("login_user_code must have a group named code")
    if adapter.harness_operation and "(?P<op>" not in adapter.harness_operation:
        raise ValueError("harness_operation must have a group named op")
    _template(adapter.login_command, set())


def _check_prompt_cache(adapter: Adapter) -> None:
    """``prompt_cache`` (qapool T§29.2): ``expiry`` exact (with a known reporter) or estimated, a positive lifetime."""
    cache = adapter.prompt_cache
    if not isinstance(cache, dict):
        raise ValueError("prompt_cache must be an object")
    cache = dict(DEFAULT_PROMPT_CACHE, **cache)
    lifetime = cache["lifetime_minutes"]
    if cache["expiry"] not in ("exact", "estimated"):
        raise ValueError("prompt_cache.expiry must be exact or estimated")
    if isinstance(lifetime, bool) or not isinstance(lifetime, (int, float)) or not math.isfinite(lifetime) \
            or lifetime <= 0:
        raise ValueError("prompt_cache.lifetime_minutes must be positive")
    if cache["reporter"] is not None and cache["reporter"] not in CACHE_REPORTERS:
        raise ValueError(f"prompt_cache.reporter must be one of {', '.join(CACHE_REPORTERS)} or null")
    if cache["expiry"] == "exact" and cache["reporter"] is None:
        raise ValueError("prompt_cache.expiry exact needs a reporter")
    adapter.prompt_cache = cache


def _compile(pattern: str) -> re.Pattern[str]:
    try:
        return re.compile(pattern, _FLAGS)
    except re.error as err:
        raise KankanError(Status.CONFIG_ERROR, f"invalid adapter pattern {pattern!r}: {err}")


def clean(screen: str) -> str:
    return _URL.sub("", _CSI.sub("", _OSC.sub("", screen)))


def tail(screen: str, lines: int) -> str:
    """The last ``lines`` lines ending at the last non-blank line."""
    rows = clean(screen).split("\n")
    end = len(rows)
    while end > 0 and not rows[end - 1].strip():
        end -= 1
    return "\n".join(rows[max(0, end - lines):end])


def _first(patterns: List[str], text: str) -> Optional[str]:
    for pattern in patterns:
        if _compile(pattern).search(text):
            return pattern
    return None


def classify(adapter: Adapter, screen: str, tail_lines: int = 30, now: Optional[datetime] = None,
             tz: Optional[tzinfo] = None) -> Classification:
    text = tail(screen, tail_lines)
    for dialog in adapter.known:
        patterns = dialog.get("patterns", [])
        hits = [p for p in patterns if _compile(p).search(text)]
        if patterns and ((dialog.get("all") and len(hits) == len(patterns)) or (not dialog.get("all") and hits)):
            return Classification("known", dialog.get("name") or hits[0], list(dialog.get("answer") or []))
    if adapter.harness_prompt and all(_compile(p).search(text) for p in adapter.harness_prompt):
        return Classification("harness_prompt", adapter.harness_prompt[0])  # agentlogin T§7: before limits
    pattern = _first(adapter.trust, text)
    if pattern:
        return Classification("trust", pattern, list(adapter.trust_answer))
    pattern = _first(adapter.limit, text)
    if pattern and not _limit_stale(adapter, text):
        resume_at = None
        lines = text.split("\n")
        for index, line in enumerate(lines):
            if _compile(pattern).search(line):
                window = " ".join(lines[index:index + 8])
                if _first(adapter.limit_reset, window):
                    resume_at = parse_resume(window, now or datetime.now(timezone.utc), tz)
                break
        return Classification("limit", pattern, None, resume_at)
    pattern = _first(adapter.working, text)
    if pattern:
        return Classification("working", pattern)
    pattern = _logged_out(adapter, text)
    if pattern:
        return Classification("logged_out", pattern)
    pattern = _first(adapter.ready, text)
    if pattern:
        return Classification("ready", pattern)
    return Classification("unknown")


def _limit_stale(adapter: Adapter, text: str) -> bool:
    """stuckseat T§2.2: the last limit message of the tail is followed by a submitted prompt (two prompt lines: the
    message and the composer) or by work, so the agent went on after it. A match spanning lines stays current."""
    lines = text.split("\n")
    last = max((index for index, line in enumerate(lines) if _first(adapter.limit, line)), default=None)
    if last is None:
        return False
    below = lines[last + 1:]
    prompts = sum(1 for line in below if _first(adapter.prompt_line, line))
    return prompts >= 2 or _first(adapter.working, "\n".join(below)) is not None


def _logged_out(adapter: Adapter, text: str) -> Optional[str]:
    """A ``logged_out`` pattern (T§31.11). For a type whose login check cannot confirm a logout, the match counts only on
    its standalone authentication dialog: every ``logged_out_layout`` pattern matches and the normal prompt does not."""
    pattern = _first(adapter.logged_out, text)
    if pattern is None or adapter.login_check_confirms:
        return pattern
    if not adapter.logged_out_layout or not all(_compile(p).search(text) for p in adapter.logged_out_layout):
        return None
    return None if _first(adapter.ready, text) else pattern


def expiring(adapter: Adapter, screen: str, tail_lines: int = 30) -> Optional[str]:
    """The time left of an advance login warning (T§31.11 "Advance warning"), never part of the classification."""
    text = tail(screen, tail_lines)
    for pattern in adapter.login_expiring:
        match = _compile(pattern).search(text)
        if match:
            return (match.groupdict().get("left") or match.group(0)).strip()
    return None


def harness_excerpt(adapter: Adapter, screen: str, lines: int = 15) -> tuple[str, str]:
    """A harness prompt's operation line and excerpt (agentlogin T§7): at most ``lines`` lines, the countdown removed
    so two captures of one prompt compare equal."""
    rows = [row for row in tail(screen, 30).split("\n") if not re.search(r"automatically block this request", row, re.I)]
    excerpt = "\n".join(rows[-lines:]).strip("\n")
    op = ""
    if adapter.harness_operation:
        match = _compile(adapter.harness_operation).search(excerpt)
        if match:
            op = match.group("op").strip()
    return op, excerpt


_DURATION = re.compile(r"(\d+)\s*(weeks?|w|days?|d|hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", re.I)
_UNITS = {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}


def _zone(text: str) -> Optional[tzinfo]:
    match = re.search(r"\((UTC|GMT|[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)+)\)", text)
    if not match:
        return None
    name = match.group(1)
    if name in ("UTC", "GMT"):
        return timezone.utc
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:
        return None


def parse_resume(text: str, now: datetime, tz: Optional[tzinfo] = None) -> Optional[datetime]:
    """Resume time stated by a limit message (§8.6): the message's zone, else the server's;
    a time already passed means the next day. Returns an aware datetime or None."""
    text = _URL.sub("", text)
    if re.search(r"(resets?|try\s+again|retry|wait)\s+in[:\s]+", text, re.I):
        total = 0
        for number, unit in _DURATION.findall(text):
            total += int(number) * _UNITS[unit[0].lower()]
        if total:
            return now + timedelta(seconds=total)
    zone = _zone(text) or tz or datetime.now().astimezone().tzinfo
    local_now = now.astimezone(zone)
    match = re.search(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", text, re.I)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2) or 0)
        ampm = match.group(3).lower()
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    else:
        match = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
        if not match:
            return None
        hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        return None
    months = "jan feb mar apr may jun jul aug sep oct nov dec".split()
    date_match = re.search(r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(\d{1,2})(?:st|nd|rd|th)?,?(?:\s+(\d{4}))?",
                           text, re.I)
    if date_match:
        year = int(date_match.group(3) or local_now.year)
        try:
            return local_now.replace(year=year, month=months.index(date_match.group(1).lower()) + 1,
                                     day=int(date_match.group(2)), hour=hour, minute=minute, second=0, microsecond=0)
        except ValueError:
            return None
    candidate = local_now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    day_match = re.search(r"\b(mon|tue|wed|thu|fri|sat|sun)[a-z]*\b", text, re.I)
    if day_match:
        target = "mon tue wed thu fri sat sun".split().index(day_match.group(1).lower())
        candidate += timedelta(days=(target - local_now.weekday()) % 7)
        if candidate <= local_now:
            candidate += timedelta(days=7)
        return candidate
    if candidate <= local_now:
        candidate += timedelta(days=1)
    return candidate
