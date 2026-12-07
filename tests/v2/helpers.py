"""Shared helpers of the v0.2 tests: a schema-2 project bound to a FakeTrello board."""

import secrets
import socket

from kankan import gitutil
from kankan.config import write_registry_block
from kankan.v2 import tune
from kankan.v2.config import LABEL_KEYS, LABEL_NAMES, LIST_KEYS, LIST_NAMES, Config, discover, save_config
from kankan.v2.project import Project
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


def bind_project_v2(repo, fake, monkeypatch=None, normalization=True, **settings) -> Project:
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
    lists = {key: fake.add_list(board["id"], LIST_NAMES[key])["id"] for key in keys}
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
