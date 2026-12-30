"""Shared helpers of the v0.2 tests: a schema-2 project bound to a FakeTrello board."""

import secrets
import socket

from kankan import gitutil
from kankan.config import write_registry_block
from kankan import tune
from kankan.config import LABEL_KEYS, LABEL_NAMES, LIST_KEYS, LIST_NAMES, Config, discover, save_config
from kankan.project import Project
from tests.fakes.fake_trello import KEY, TOKEN

# operations technical §2.1 step 4: `HOLD` black, `Error` red, `Answer needed` blue, `question` sky
LABEL_COLORS = {"hold": "black", "question": "sky", "answer_needed": "blue", "error": "red"}
# the fixture's defaults: a short Trello timeout, as version 1's ``bind_project`` set, so fault tests stay fast
DEFAULT_SETTINGS = {"trello_timeout": "0.5"}


def setting_text(value) -> str:
    """A value as the properties files spell it: ``yes``/``no`` for booleans, lists comma-separated."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (list, tuple)):
        return ", ".join(str(item) for item in value)
    return "" if value is None else str(value)


def write_settings(main_checkout, settings) -> None:
    """Save ``settings`` (setting key -> value) with ``kankan.tune``'s writer, each key in the file its row of
    operations technical §2.5 suggests: ``config.local.properties`` for the keys marked local."""
    folder = main_checkout / tune.TUNE_DIR
    for key, value in settings.items():
        setting = tune.BY_KEY.get(key)
        if setting is None:
            raise ValueError(f"unknown setting {key}")
        name = tune.LOCAL_FILE if setting.local else tune.COMMITTED_FILE
        tune.write_value(folder / name, key, setting_text(value))


def bind_project(repo, fake, monkeypatch=None, normalization=True, **settings) -> Project:
    """Bind ``repo`` to a new schema-2 board on ``fake`` and open it with ``Project.open``.

    The board has the lists of workflow technical §4.1 in their default order (``Normalization`` only with
    ``normalization``), the four labels of §4.2 and the registry block of §4.5 with ``board-version: 2``. The
    default integration branch ``kankan-agents`` is created from ``main`` (the user branch) and named in
    ``git config kankan.integrationBranch``. ``kankan.tune`` is created as ``init`` does, with ``settings`` (setting
    key -> value, ``workflow.<item>`` keys passed as ``**{...}``) saved into it, and committed on ``main``, as a user
    does after ``init``; the clone's local file stays ignored. ``project.fake_board`` is the fake board dict."""
    if monkeypatch is not None:
        monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
        monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    values = {**DEFAULT_SETTINGS, **settings}
    unknown = sorted(key for key in values if key not in tune.BY_KEY)
    if unknown:
        raise ValueError(f"unknown settings {unknown}")
    board = fake.add_board("test")
    keys = [key for key in LIST_KEYS if normalization or key != "normalization"]
    lists = {key: fake.add_list(board["id"], "kk: " + LIST_NAMES[key])["id"] for key in keys}
    labels = {key: fake.add_label(board["id"], LABEL_NAMES[key], LABEL_COLORS[key])["id"] for key in LABEL_KEYS}
    board["kankan"] = {"lists": lists, "labels": labels}
    registry = secrets.token_hex(16)
    fake.state["boards"][board["id"]]["desc"] = write_registry_block("test board", {
        "registry-id": registry, "host": socket.gethostname(), "clone": str(repo), "board-version": "2"})

    tune.ensure_structure(repo)
    write_settings(repo, values)
    gitutil.out(repo, ["add", tune.TUNE_DIR])
    gitutil.out(repo, ["commit", "-q", "-m", "kankan.tune"])
    gitutil.out(repo, ["branch", "kankan-agents", "main"])
    gitutil.out(repo, ["config", "kankan.integrationBranch", "kankan-agents"])

    cfg = Config(board_id=board["id"], board_short=board["shortLink"], registry_id=registry, lists=lists,
                 labels=labels, kankan_member_id=fake.me["id"], integration_branch="kankan-agents",
                 user_branch="main", normalization=normalization, trello_base_url=fake.url)
    save_config(discover(repo), cfg)
    project = Project.open(repo)
    project.fake_board = board  # the fake board dict; ``project.board`` is the board reader
    return project


def lease_ref(project, ref: str) -> str:
    """Write a new lease blob for ``ref`` (an instance ref or the dispatcher's) and return its oid, as an occupation
    does: the earlier holder of the ref is fenced out from then on."""
    from kankan.refstore import Create, Update
    oid = project.refs.write_blob({"schema": 2, "session": secrets.token_hex(16)})
    current = project.refs.read(ref)
    assert project.refs.transaction([Update(ref, oid, current.oid) if current else Create(ref, oid)])
    return oid


def instance_actor(project, name="impl-claude-1"):
    from kankan.refstore import instance_ref
    from kankan.cards import InstanceActor
    return InstanceActor(name, lease_ref(project, instance_ref(name)))


def dispatcher_actor(project):
    from kankan.refstore import dispatcher_ref
    from kankan.cards import DispatcherActor
    return DispatcherActor(lease_ref(project, dispatcher_ref()))


class MemoryState:
    """An actor's state in memory (label causes and convergence failure counts), as ``cards.ActorState`` asks."""

    def __init__(self):
        self.label_causes = {}
        self.convergence_failures = {}

    def record_cause(self, card_id, label_id, cause, details=None):
        from kankan import labels
        labels.note_cause(self.label_causes, card_id, label_id, cause, details)

    def cause(self, card_id, label_id):
        from kankan import labels
        return labels.cause_in(self.label_causes, card_id, label_id)

    def forget_cause(self, card_id, label_id):
        from kankan import labels
        labels.drop_cause(self.label_causes, card_id, label_id)

    def count_failure(self, card_id):
        self.convergence_failures[card_id] = self.convergence_failures.get(card_id, 0) + 1
        return self.convergence_failures[card_id]

    def reset_failures(self, card_id):
        self.convergence_failures.pop(card_id, None)


def kankan_moves(fake, card_id) -> list:
    """The moves between lists that kankan's account made on the card."""
    return [action for action in fake.state.get("card_actions", {}).get(card_id, [])
            if action["type"] == "updateCard" and action["idMemberCreator"] == fake.me["id"]]


def comments_with(fake, card_id, text) -> list:
    return [comment for comment in fake.card_comments(card_id) if text in comment]


class NoTmux:
    def sessions_with_option(self, option):
        return {}

    def kill_session(self, name):
        pass


def checklist_types(checklist):
    """The ticked "types" of a fake setting-card checklist (setting-tree F§3): ``[type]`` for a complete path,
    ``[]`` for a disabled, empty or incomplete one, otherwise the ticked item names (a flat or invalid checklist). The tree is
    the adapter's offered types of the checklist's harness."""
    from kankan import settingtree
    from kankan.adapters import load_adapter
    from kankan.model_catalog import offered_types
    try:
        tree = settingtree.Tree.of(t.name for t in offered_types(load_adapter(None, checklist["name"])))
    except Exception:  # not a harness: the checklist of another card
        return [i["name"] for i in sorted(checklist["checkItems"], key=lambda i: i["pos"]) if i["state"] == "complete"]
    read = settingtree.read(tree, [(i["name"], i["state"] == "complete", i["pos"]) for i in checklist["checkItems"]],
                            checklist["name"], False)
    if read.kind == "complete":
        return [read.type]
    if read.kind in ("empty", "incomplete", "disabled"):
        return []
    return [i["name"] for i in sorted(checklist["checkItems"], key=lambda i: i["pos"]) if i["state"] == "complete"]


DEVIN_FIXTURE = "tests/fixtures/models/devin-models.json"
DEVIN_FULL_FIXTURE = "tests/fixtures/models/devin-models-full.json"


def enable_devin(bindir, *, catalog: str | None = DEVIN_FIXTURE) -> None:
    """Install the fake ``devin`` (tests/fakes/fake_agent.py as Devin) in ``bindir`` (the ``agent_path`` directory, on
    PATH), so the optional harness is installed (devin-harness T§3), and save ``catalog`` (a fixture path relative to
    the checkout; None: never read) as the catalog kankan read last, as ``model_catalog.refresh`` does."""
    import json
    import sys
    import time
    from pathlib import Path
    from kankan import devin_catalog, model_catalog
    root = Path(__file__).resolve().parent.parent
    script = Path(bindir) / "devin"
    script.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv.insert(1, '--type=devin')\n"
                      f"runpy.run_path({str(root / 'tests' / 'fakes' / 'fake_agent.py')!r}, run_name='__main__')\n")
    script.chmod(0o755)
    if catalog is not None:
        models, skipped = devin_catalog.parse(json.loads((root / catalog).read_text()))
        model_catalog._save("devin", {"version": "fake-v1", "source": "command", "models": models,
                                      "observed_at": time.time_ns(), "protocol": "devin-json",
                                      "skipped": [list(item) for item in skipped], "ok_at": time.time_ns()})


AGY_FIXTURE = "tests/fixtures/models/agy-models.tsv"


def enable_agy(bindir, *, catalog: str | None = AGY_FIXTURE) -> None:
    """Install a fake Antigravity CLI and optionally seed its last catalog."""
    import sys
    import time
    from pathlib import Path
    from kankan import agy_catalog, model_catalog

    root = Path(__file__).resolve().parent.parent
    script = Path(bindir) / "agy"
    script.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv.insert(1, '--type=agy')\n"
                      f"runpy.run_path({str(root / 'tests' / 'fakes' / 'fake_agent.py')!r}, run_name='__main__')\n")
    script.chmod(0o755)
    if catalog is not None:
        models, skipped, colliding, unnamed = agy_catalog.parse_all((root / catalog).read_text())
        model_catalog._save("agy", {"version": "fake-v1", "source": "command", "models": models,
                                   "observed_at": time.time_ns(), "protocol": "agy-tsv",
                                   "skipped": [list(item) for item in skipped], "colliding": colliding,
                                   "unnamed": unnamed, "ok_at": time.time_ns()})
