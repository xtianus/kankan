"""The project configuration of version 0.2 (operations technical §2.4): ``<gcd>/kankan/config.json`` with schema 2,
the paths of the project, and the Trello credentials (operations technical §2.2).

The board version (operations technical §3) is ``BOARD_VERSION``: a ``config.json`` without ``schema`` is a version-1
project, which only ``migrate``, ``doctor``, ``destroy``, ``status`` and ``stop`` read, through ``read_v1``. The
settings that version 1 kept in ``config.json`` (``project_name``, ``worktree_root``, ``trello_timeout``...) are
``kankan.tune`` settings now (operations technical §2.5)."""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Tuple

from kankan import gitutil
from kankan.config_io import (REGISTRY_END, REGISTRY_START, CredentialsNotFound, FileLockTimeout, Paths,
                              atomic_write_json, file_lock, open_nofollow, project_lock, read_json, registry_block, registry_state,
                              remove_registry_block, user_credentials_path, write_registry_block)
from kankan.errors import KankanError, Status
from kankan.properties import PropertiesFile
from kankan import messages, tune

SCHEMA = 2
BOARD_VERSION = 2  # the board layout of the phase workflow; a board without the line in its registry block is 1
DEFAULT_CREDENTIALS_KEYS = ("kankan.trello.key", "kankan.trello.token")

# workflow technical §4.1: the keys of ``config.json`` ``lists``, in the default order of the lists, and the names
# kankan gives the lists it creates. ``normalization`` is present only while the Normalization list is used.
LIST_KEYS = ("normalization", "analysis", "blocked", "kankan", "impl", "review", "integration", "done")
LIST_NAMES = {"normalization": "Normalization", "analysis": "Analysis", "blocked": "Blocked", "kankan": "kankan",
              "impl": "Implementation", "review": "Review", "integration": "Integration", "done": "Done"}
# workflow technical §4.2: the keys of ``config.json`` ``labels`` and the names of kankan's own labels
LABEL_KEYS = ("hold", "question", "answer_needed", "error")
LABEL_NAMES = {"hold": "HOLD", "question": "question", "answer_needed": "Answer needed", "error": "Error"}


class BoardVersionError(KankanError):
    """The board, or the project configuration that goes with it, is of another version than this kankan's
    (``config_error``, operations technical §3): older, run ``migrate``; newer, upgrade kankan. ``board_version`` is
    the version found. The dispatcher and the launchers tell this refusal (alert A1) from a binding mismatch (A4)."""

    def __init__(self, board_version: int) -> None:
        text = messages.BOARD_VERSION_OLD if board_version < BOARD_VERSION else messages.BOARD_VERSION_NEWER
        super().__init__(Status.CONFIG_ERROR, text.format(version=board_version, needed=BOARD_VERSION),
                         {"board_version": board_version})
        self.board_version = board_version


@dataclass
class Config:
    """``config.json`` of schema 2: exactly the keys of operations technical §2.4."""
    board_id: str
    board_short: str
    registry_id: str
    lists: dict[str, str]  # LIST_KEYS -> list ID
    labels: dict[str, str]  # LABEL_KEYS -> label ID
    kankan_member_id: str = ""
    integration_branch: str = "kankan-agents"  # the default integration branch
    user_branch: str = "main"
    normalization: bool = True
    agents: dict[str, Any] = field(default_factory=dict)  # saved by `kankan up` (agents technical §7.1)
    credentials_path: Optional[str] = None
    credentials_keys: Optional[Tuple[str, str]] = None  # null: DEFAULT_CREDENTIALS_KEYS
    trello_base_url: str = "https://api.trello.com"
    schema: int = SCHEMA
    migration: dict[str, Any] = field(default_factory=dict)  # operations technical §3

    def to_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["credentials_keys"] = list(self.credentials_keys) if self.credentials_keys is not None else None
        if not self.migration:
            data.pop("migration")
        return data

    @classmethod
    def v1_binding(cls, raw: dict[str, Any]) -> "Config":
        """The binding retained by migration and used to renew a v1 clone's credentials."""
        keys = raw.get("credentials_keys")
        if keys is not None and not (isinstance(keys, (list, tuple)) and len(keys) == 2
                                     and all(isinstance(key, str) for key in keys)):
            raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field="credentials_keys"))
        values: dict[str, Any] = {key: raw[key] for key in ("board_id", "board_short", "registry_id", "kankan_member_id",
                                                            "user_branch", "trello_base_url", "credentials_path")
                                  if key in raw}
        values["integration_branch"] = raw.get("integration_branch", raw.get("main_branch", "kankan-agents"))
        for key in ("board_id", "board_short", "registry_id"):
            if not isinstance(values.get(key), str) or not values[key]:
                raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field=key))
        for key, value in values.items():
            if not isinstance(value, str) and not (key == "credentials_path" and value is None):
                raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field=key))
        return cls(**values, lists={}, labels={}, credentials_keys=tuple(keys) if keys is not None else None)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        """The configuration in ``data``; ValueError (or TypeError) when it is not a valid schema-2 configuration.
        Keys outside operations technical §2.4 are ignored."""
        if not isinstance(data, dict):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="config.json"))
        if data.get("schema") != SCHEMA:
            raise ValueError(messages.CONFIG_SCHEMA.format(schema=data.get("schema")))
        fields = dataclasses.fields(cls)
        for item in fields:
            if item.default is dataclasses.MISSING and item.default_factory is dataclasses.MISSING \
                    and item.name not in data:
                raise ValueError(messages.CONFIG_FIELD_MISSING.format(field=item.name))
        known = {item.name for item in fields}
        values = {key: value for key, value in data.items() if key in known}
        keys = values.get("credentials_keys")
        if keys is not None:
            if not isinstance(keys, (list, tuple)) or len(keys) != 2 or not all(isinstance(k, str) for k in keys):
                raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="credentials_keys"))
            values["credentials_keys"] = (keys[0], keys[1])
        cfg = cls(**values)
        cfg._check()
        return cfg

    def _check(self) -> None:
        for name in ("board_id", "board_short", "registry_id", "kankan_member_id", "integration_branch",
                     "user_branch", "trello_base_url"):
            if not isinstance(getattr(self, name), str):
                raise ValueError(messages.CONFIG_FIELD_INVALID.format(field=name))
        if not isinstance(self.normalization, bool):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="normalization"))
        if self.credentials_path is not None and not isinstance(self.credentials_path, str):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="credentials_path"))
        if not isinstance(self.agents, dict):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="agents"))
        if not isinstance(self.migration, dict):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="migration"))
        _check_ids("lists", self.lists, LIST_KEYS, optional=("normalization",))
        _check_ids("labels", self.labels, LABEL_KEYS, optional=())
        if self.normalization != ("normalization" in self.lists):
            # the list is used exactly when normalization is on (operations technical §2.1 step 3)
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="lists.normalization"))


def _check_ids(name: str, ids: object, keys: tuple[str, ...], optional: tuple[str, ...]) -> None:
    if not isinstance(ids, dict):
        raise ValueError(messages.CONFIG_FIELD_INVALID.format(field=name))
    for key in keys:
        if key not in ids:
            if key in optional:
                continue
            raise ValueError(messages.CONFIG_FIELD_MISSING.format(field=f"{name}.{key}"))
        if not isinstance(ids[key], str) or not ids[key]:
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field=f"{name}.{key}"))
    for key in ids:
        if key not in keys:
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field=f"{name}.{key}"))


def discover(cwd: gitutil.PathLike) -> Paths:
    """The paths of the project whose repository holds ``cwd``: the Git common directory and the main checkout (the
    first entry of ``git worktree list --porcelain``, operations technical §1), with the project name and the
    worktree root of the settings (operations technical §2.5): ``<worktree_root>/<project>`` holds the instances'
    worktrees (workflow technical §3.1). ``config_error`` for an invalid ``project_name`` or ``worktree_root``."""
    base = Paths.discover(cwd, raw={})  # no version-1 keys: config.json holds none of them in schema 2
    settings = tune.Settings.load(base.repo)
    project = settings.get("project_name") or base.repo.name
    root = Path(os.path.expanduser(settings.get("worktree_root")))
    return dataclasses.replace(base, project=project, worktree_root=root / project)


def config_path(paths: Paths) -> Path:
    return paths.kankan_dir / "config.json"


def _read_raw(paths: Paths) -> dict[str, Any]:
    """The parsed ``config.json``; ``config_error`` when it is missing, unreadable or not a JSON object."""
    path = config_path(paths)
    try:
        raw = read_json(path, None)
    except (ValueError, OSError) as err:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_INVALID.format(path=path, error=err))
    if raw is None:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_NOT_INITIALIZED)
    if not isinstance(raw, dict):
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_INVALID.format(path=path, error=messages.CONFIG_NOT_OBJECT))
    return raw


def _schema(raw: dict[str, Any]) -> Optional[int]:
    """The schema of a parsed ``config.json``: 1 for a file without ``schema`` (version 1 wrote none), the number
    when it is an integer of 1 or more, otherwise None (invalid)."""
    schema = raw.get("schema", 1)
    return schema if isinstance(schema, int) and not isinstance(schema, bool) and schema >= 1 else None


def load_config(paths: Paths) -> Config:
    """``config.json`` of schema 2. ``config_error`` when it is missing, malformed or invalid; ``BoardVersionError``
    (also ``config_error``) when it was written by version 1 or by a newer kankan (operations technical §3)."""
    raw = _read_raw(paths)
    schema = _schema(raw)
    if schema is not None and schema != SCHEMA:
        raise BoardVersionError(schema)
    try:
        return Config.from_dict(raw)
    except (TypeError, ValueError) as err:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_INVALID.format(path=config_path(paths), error=err))


def read_v1(paths: Paths) -> dict[str, Any]:
    """The ``config.json`` of a version-1 project (no ``schema``), as the file holds it: every key, the ones version 2
    does not know included. Read only by ``migrate``, ``doctor``, ``destroy``, ``status`` and ``stop``, which handle a
    board that has not been migrated (operations technical §2.4, agents technical §7.3); ``kankan.config.Paths.discover
    (cwd, raw=...)`` gives such a project's version-1 paths. ``config_error`` when the file is missing, malformed or
    not version 1."""
    raw = _read_raw(paths)
    if _schema(raw) != 1:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_NOT_V1.format(path=config_path(paths),
                                                                             schema=raw.get("schema")))
    return raw


def v1_trello_timeout(raw: dict[str, Any]) -> float:
    timeout = raw.get("trello_timeout", 5.0)
    if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_FIELD_INVALID.format(field="trello_timeout"))
    return float(timeout)


def save_config(paths: Paths, cfg: Config) -> None:
    """Write ``config.json`` atomically (callers hold the project lock, operations technical §2.4)."""
    atomic_write_json(config_path(paths), cfg.to_dict())


def check_registry(cfg: Config, desc: str) -> None:
    """The binding and the board version, from the registry block of the board description (workflow technical §4.5):
    ``config_error`` when the block is missing, names another registry (another clone took the board over), or has a
    ``board-version`` other than ``BOARD_VERSION`` (``BoardVersionError``; a block without the line is version 1)."""
    block = registry_block(desc)
    if block is None:
        raise KankanError(Status.CONFIG_ERROR, messages.REGISTRY_MISSING)
    if block.get("registry-id") != cfg.registry_id:
        raise KankanError(Status.CONFIG_ERROR, messages.REGISTRY_OTHER_CLONE, {"board_registry": block.get("registry-id")})
    text = block.get("board-version")
    if text is None:
        raise BoardVersionError(1)
    if not (text.isascii() and text.isdigit()):
        raise KankanError(Status.CONFIG_ERROR, messages.BOARD_VERSION_INVALID.format(value=text))
    if int(text) != BOARD_VERSION:
        raise BoardVersionError(int(text))


def load_credentials(cfg: Optional[Config]) -> Tuple[str, str]:
    """The Trello credentials (operations technical §2.2): the environment, then the ``.properties`` file given to
    ``init``, then ``~/.config/kankan/credentials``. ``config_error`` when no complete pair is found."""
    return credentials_from(cfg.credentials_path if cfg else None, cfg.credentials_keys if cfg else None)


def credentials_from(path: Optional[str], keys: Optional[Tuple[str, str]]) -> Tuple[str, str]:
    """``load_credentials`` from the ``credentials_path`` and ``credentials_keys`` of a configuration (``destroy``
    passes those of a version-1 ``config.json``)."""
    key, token = os.environ.get("KANKAN_TRELLO_KEY"), os.environ.get("KANKAN_TRELLO_TOKEN")
    if key and token:
        return key, token
    key_name, token_name = keys or DEFAULT_CREDENTIALS_KEYS
    sources = [Path(path)] if path else []
    sources.append(user_credentials_path())
    for source in sources:
        if source.exists():
            props = PropertiesFile.load(source)
            key, token = props.get(key_name), props.get(token_name)
            if key and token:
                return key, token
    raise CredentialsNotFound(Status.CONFIG_ERROR, messages.CREDENTIALS_NOT_FOUND)
