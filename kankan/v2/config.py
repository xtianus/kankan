"""The project configuration of version 0.2 (operations technical §2.4): ``<gcd>/kankan/config.json`` with schema 2,
the paths of the project, and the Trello credentials (operations technical §2.2).

A minimal schema-2 module (plan Task 7, ruling R5); plan Task 8 adds the board-version gate and ``read_v1``. The
settings that version 1 kept in ``config.json`` (``project_name``, ``worktree_root``, ``trello_timeout``...) are
``kankan.tune`` settings now (operations technical §2.5)."""

from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Tuple

from kankan import gitutil
from kankan.config import CredentialsNotFound, Paths, atomic_write_json, read_json, user_credentials_path
from kankan.errors import KankanError, Status
from kankan.properties import PropertiesFile
from kankan.v2 import messages, tune

SCHEMA = 2
DEFAULT_CREDENTIALS_KEYS = ("kankan.trello.key", "kankan.trello.token")

# workflow technical §4.1: the keys of ``config.json`` ``lists``, in the default order of the lists, and the names
# kankan gives the lists it creates. ``normalization`` is present only while the Normalization list is used.
LIST_KEYS = ("normalization", "analysis", "blocked", "kankan", "impl", "review", "integration", "done")
LIST_NAMES = {"normalization": "Normalization", "analysis": "Analysis", "blocked": "Blocked", "kankan": "kankan",
              "impl": "Implementation", "review": "Review", "integration": "Integration", "done": "Done"}
# workflow technical §4.2: the keys of ``config.json`` ``labels`` and the names of kankan's own labels
LABEL_KEYS = ("hold", "question", "answer_needed", "error")
LABEL_NAMES = {"hold": "HOLD", "question": "question", "answer_needed": "Answer needed", "error": "Error"}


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

    def to_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["credentials_keys"] = list(self.credentials_keys) if self.credentials_keys is not None else None
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        """The configuration in ``data``; ValueError (or TypeError) when it is not a valid schema-2 configuration.
        Keys outside operations technical §2.4 are ignored."""
        if not isinstance(data, dict):
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="config.json"))
        if data.get("schema") != SCHEMA:
            raise ValueError(messages.CONFIG_SCHEMA.format(schema=data.get("schema")))
        known = {f.name for f in dataclasses.fields(cls)}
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
        _check_ids("lists", self.lists, LIST_KEYS, optional=("normalization",))
        _check_ids("labels", self.labels, LABEL_KEYS, optional=())
        if self.normalization != ("normalization" in self.lists):
            # the list is used exactly when normalization is on (operations technical §2.1 step 3)
            raise ValueError(messages.CONFIG_FIELD_INVALID.format(field="lists.normalization"))

    def list_names(self) -> dict[str, str]:
        """The workflow lists, list ID -> name, in the default order (workflow technical §4.1)."""
        return {self.lists[key]: LIST_NAMES[key] for key in LIST_KEYS if key in self.lists}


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


def load_config(paths: Paths) -> Config:
    """``config.json`` of schema 2; ``config_error`` when it is missing, malformed or of another schema."""
    path = config_path(paths)
    try:
        raw = read_json(path, None)
    except (ValueError, OSError) as err:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_INVALID.format(path=path, error=err))
    if raw is None:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_NOT_INITIALIZED)
    try:
        return Config.from_dict(raw)
    except (TypeError, ValueError) as err:
        raise KankanError(Status.CONFIG_ERROR, messages.CONFIG_INVALID.format(path=path, error=err))


def save_config(paths: Paths, cfg: Config) -> None:
    """Write ``config.json`` atomically (callers hold the project lock, operations technical §2.4)."""
    atomic_write_json(config_path(paths), cfg.to_dict())


def load_credentials(cfg: Optional[Config]) -> Tuple[str, str]:
    """The Trello credentials (operations technical §2.2): the environment, then the ``.properties`` file given to
    ``init``, then ``~/.config/kankan/credentials``. ``config_error`` when no complete pair is found."""
    key, token = os.environ.get("KANKAN_TRELLO_KEY"), os.environ.get("KANKAN_TRELLO_TOKEN")
    if key and token:
        return key, token
    key_name, token_name = (cfg.credentials_keys if cfg else None) or DEFAULT_CREDENTIALS_KEYS
    sources = [Path(cfg.credentials_path)] if cfg and cfg.credentials_path else []
    sources.append(user_credentials_path())
    for source in sources:
        if source.exists():
            props = PropertiesFile.load(source)
            key, token = props.get(key_name), props.get(token_name)
            if key and token:
                return key, token
    raise CredentialsNotFound(Status.CONFIG_ERROR, messages.CREDENTIALS_NOT_FOUND)
