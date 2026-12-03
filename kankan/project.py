"""Everything a command needs about one project, bundled."""

from __future__ import annotations

from dataclasses import dataclass
from os import PathLike
from pathlib import Path
from typing import Any

from kankan import auditlog
from kankan.boardreader import BoardReader
from kankan.config import Config, Paths, load_config, load_credentials
from kankan.refstore import RefStore
from kankan.trello import TrelloClient


@dataclass
class Project:
    paths: Paths
    cfg: Config
    refs: RefStore
    trello: TrelloClient
    board: BoardReader  # every Trello read goes through it (board reader technical §28.1)

    @classmethod
    def open(cls, cwd: str | PathLike[str]) -> "Project":
        paths = Paths.discover(Path(cwd))
        cfg = load_config(paths)
        key, token = load_credentials(paths, cfg)
        trello = TrelloClient(key, token, base_url=cfg.trello_base_url, timeout=cfg.trello_timeout)
        board = BoardReader(paths.kankan_dir, trello, cfg.board_id)
        trello.on_write = board.on_write
        return cls(paths=paths, cfg=cfg, refs=RefStore(paths.repo, cfg.integration_branch), trello=trello, board=board)

    def reload_config(self) -> Config:
        self.cfg = load_config(self.paths)
        return self.cfg

    def log(self, event: str, /, **fields: Any) -> None:
        auditlog.append(self.paths, event, **fields)
