"""Rehydrate a board, clone and refs captured from the schema-1 fixture before the swap."""

import itertools
import json
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from kankan import gitutil
from kankan.config import Paths, atomic_write_json
from kankan.refstore import RefStore
from kankan.trello import TrelloClient
from tests.fakes.fake_trello import KEY, TOKEN


class LegacyConfig(SimpleNamespace):
    def seat_lists(self):
        return [ident for seat in self.seats.values() for ident in (seat.in_progress, seat.implemented, seat.review)
                if ident]

    def to_dict(self):
        return {**vars(self), "seats": {name: vars(value) for name, value in self.seats.items()}}


@dataclass
class V1Board:
    project: SimpleNamespace
    fake_board: dict
    seats: dict
    cards: dict
    branches: dict


def build_v1_board(repo, fake, monkeypatch, *, seat_refs=True, held=True):
    snapshot = json.loads(Path(__file__).with_suffix(".json").read_text())
    monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
    monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    fake.state.update(snapshot["state"])
    # The captured server had already allocated IDs when it built its setting cards.
    fake._ids = itertools.count(1000)
    files = snapshot["files"]
    raw = files["config.json"]
    raw["trello_base_url"] = fake.url
    board = fake.state["boards"][raw["board_id"]]
    board["desc"] = board["desc"].replace("@REPO@", str(repo))
    paths = Paths.discover(repo)
    for name, contents in files.items():
        if seat_refs or not name.endswith(".proc.json"):
            atomic_write_json(paths.kankan_dir / name, contents)
    gitutil.out(repo, ["branch", "kankan-agents", "main"])
    for name, seat in raw["seats"].items():
        if seat["role"] == "work":
            gitutil.out(repo, ["worktree", "add", "--detach", str(paths.seat_worktree(name)), "main"])
    refs = RefStore(repo, "kankan-agents", schema=1)
    for ref, meta in snapshot["refs"].items():
        if ref.startswith("refs/agent-seats/") and not seat_refs or meta.get("owner") and not held:
            continue
        refs.create(ref, refs.write_blob(meta))
    base = gitutil.out(repo, ["rev-parse", "kankan-agents"])
    tree = gitutil.out(repo, ["rev-parse", "kankan-agents^{tree}"])
    for role, branch in snapshot["branches"].items():
        commit = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-m", f"{role} work"])
        gitutil.out(repo, ["branch", branch, commit])
    cfg = LegacyConfig(**{**raw, "seats": {k: SimpleNamespace(**v) for k, v in raw["seats"].items()}})
    project = SimpleNamespace(cfg=cfg, refs=refs, paths=paths, trello=TrelloClient(KEY, TOKEN, fake.url, 0.5))
    return V1Board(project, board, {name: value.type for name, value in cfg.seats.items()},
                   snapshot["cards"], snapshot["branches"])


def hold(project, seat, mode="obey"):
    """Run a separate process holding the schema-1 flock with its recorded PID and start time."""
    script = """
import fcntl, json, os, sys, time
from pathlib import Path
from kankan import procutil
from kankan.config import atomic_write_json
folder, name, mode = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
with (folder / (name + '.lock')).open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    path = folder / (name + '.state.json')
    atomic_write_json(path, {'stop_requested': False})
    pid = os.getpid()
    atomic_write_json(folder / (name + '.proc.json'), {'boot_id': procutil.boot_id(),
                      'supervisor': {'pid': pid, 'start': procutil.start_time(pid)}})
    print('held', flush=True)
    while mode != 'obey' or not json.loads(path.read_text()).get('stop_requested'):
        time.sleep(0.05)
"""
    proc = subprocess.Popen([sys.executable, "-c", script, str(project.paths.seats_dir), seat, mode],
                            start_new_session=True, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "held"
    return proc
def put_card_ref(project, card_id: str, short: str, **meta):
    """Create a card ref with the given blob fields (``phase`` required) and return its ``RefValue``."""
    from kankan.refstore import card_ref
    oid = project.refs.write_blob({"schema": 1, "card": card_id, "short": short, "created": "2026-11-17T00:00:00Z",
                                   **meta})
    project.refs.create(card_ref(card_id), oid)
    return project.refs.read(card_ref(card_id))
