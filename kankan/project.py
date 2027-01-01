"""Everything a command needs about one project, bundled (operations technical §1).

It checks the schema-2 configuration only: the board version is checked by the
command line before each command (``kankan.cli.check_board_version``), from the registry block of the board."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial
from os import PathLike
from pathlib import Path
from typing import Any

from kankan import auditlog, fastpoll, turbo
from kankan.boardreader import BoardReader
from kankan.config import Paths
from kankan.refstore import RefStore
from kankan.trello import TrelloClient
from kankan import tune
from kankan.config import Config, discover, load_config, load_credentials


@dataclass
class Project:
    paths: Paths
    cfg: Config
    main_checkout: Path  # the first entry of `git worktree list --porcelain`: where the settings are read
    refs: RefStore  # reads and writes schema-2 records only
    trello: TrelloClient
    board: BoardReader  # every Trello read goes through it (operations technical §6)

    @classmethod
    def open(cls, cwd: str | PathLike[str]) -> "Project":
        """The project of the repository holding ``cwd`` (any of its worktrees). ``config_error`` when it is not
        initialized with a schema-2 configuration, has no credentials, or has an invalid ``project_name`` or
        ``worktree_root`` setting."""
        paths = discover(Path(cwd))
        cfg = load_config(paths)
        key, token = load_credentials(cfg)
        settings = tune.Settings.load(paths.repo)
        trello = TrelloClient(key, token, base_url=cfg.trello_base_url, timeout=settings.get("trello_timeout"))
        board = BoardReader(paths.kankan_dir, trello, cfg.board_id)
        trello.on_write = board.on_write
        project = cls(paths=paths, cfg=cfg, main_checkout=paths.repo,
                      refs=RefStore(paths.repo, cfg.integration_branch, schema=2), trello=trello, board=board)
        board.wants_plugin_data = partial(fastpoll.plugin_data_wanted, project)
        board.on_card_plugin_data_refusal = lambda status: project.log("card_plugin_data_refused", status=status)
        trello.on_rate_limit = partial(turbo.on_rate_limit, project)
        return project

    @property
    def settings(self) -> tune.Settings:
        """The settings in force, read from the main checkout's ``kankan.tune`` at each use (cached per process until
        a file changes), so a saved edit applies at kankan's next read (operations technical §2.5)."""
        return tune.Settings.load(self.main_checkout)

    def reload_config(self) -> Config:
        self.cfg = load_config(self.paths)
        return self.cfg

    def log(self, event: str, /, **fields: Any) -> None:
        auditlog.append(self.paths, event, **fields)
