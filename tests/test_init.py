"""`kankan init` of version 0.2 (operations functional §2.1–§2.3, technical §2.1–§2.3; operations functional §10 tests 1,
2 and 10; skills functional §9 test 4)."""
import json
import os
import stat
import subprocess
from pathlib import Path

import pytest

from kankan import cli, gitutil, messages
from kankan.config import registry_block, write_registry_block
from kankan.errors import KankanError, Status
from kankan import ibranches, init, tune
from kankan.config import discover, load_config
from kankan.project import Project
from tests.conftest import git
from tests.fakes.fake_trello import KEY, TOKEN

BARE = ["Normalization", "Analysis", "Blocked", "kankan", "Implementation", "Review", "Integration", "Done"]
ORDER = ["kk: " + name for name in BARE]


class Answers:
    """A terminal: each question is answered by the first entry whose text the question contains ("" otherwise);
    every question asked is recorded."""

    def __init__(self, answers=None):
        self.answers = dict(answers or {})
        self.asked = []

    def __call__(self, question):
        self.asked.append(question)
        for needle, answer in self.answers.items():
            if needle in question:
                return answer
        return ""


@pytest.fixture
def env(fake_trello, monkeypatch):
    monkeypatch.setenv("KANKAN_TRELLO_URL", fake_trello.url)
    monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
    monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    return fake_trello, fake_trello.add_board("proj", "Our board.")


def run(repo, board, answers=None, *, interactive=True, said=None, **kwargs):
    prompt = answers if isinstance(answers, Answers) else Answers(answers)
    cfg, warnings = init.init(repo, board["url"] if board else None, prompt=prompt, interactive=interactive,
                              say=(said.append if said is not None else lambda text: None), **kwargs)
    return cfg, warnings, prompt


def open_lists(fake, board):
    return sorted((lst for lst in fake.state["lists"].values() if lst["idBoard"] == board["id"] and not lst["closed"]),
                  key=lambda lst: lst["pos"])


def kankan_cards(fake, cfg):
    return sorted(card["name"] for card in fake.state["cards"].values()
                  if card["idList"] == cfg.lists["kankan"] and not card["closed"])


def props(repo, name=tune.COMMITTED_FILE):
    return (repo / tune.TUNE_DIR / name).read_text()


def test_init_board_list_limit_reuses_first_created_list(git_repo, env, monkeypatch, capsys):
    fake, board = env
    monkeypatch.chdir(git_repo)
    fake.inject("POST", "^/1/lists$", "too_many_lists", skip=1)
    assert cli.main(["init", board["url"], "--json"]) == 14
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "needs_action"
    assert error["message"].startswith("Too many lists in board:")
    assert "`kk: Analysis`" in error["message"] and "archived lists" in error["message"]
    assert "credentials" not in error["message"] and "--reauth" not in error["message"]
    [first] = open_lists(fake, board)
    registry = registry_block(board["desc"])["registry-id"]
    paths = discover(git_repo)
    assert not (paths.kankan_dir / "config.json").exists()

    assert cli.main(["init", board["url"], "--json"]) == 0
    lists = open_lists(fake, board)
    assert [lst["name"] for lst in lists] == ORDER
    assert lists[0]["id"] == first["id"]
    assert load_config(paths).registry_id == registry
    assert not (paths.kankan_dir / init.PENDING_BINDING).exists()


@pytest.mark.parametrize(("method", "path", "status"), [
    ("GET", r"^/1/boards/[^/]+$", 401),
    ("POST", "^/1/lists$", 403),
])
def test_init_other_trello_refusals_keep_credentials_error(git_repo, env, monkeypatch, capsys, method, path, status):
    fake, board = env
    monkeypatch.chdir(git_repo)
    fake.inject(method, path, str(status))
    assert cli.main(["init", board["url"], "--json"]) == 40
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "config_error"
    assert error["message"].startswith(f"Trello refused the credentials ({status}) on {method} ")


def test_init_creates_eight_lists_in_order_and_tune_folder(git_repo, env):
    """Operations F§10 test 1 and skills F§9 test 4: the eight lists in the default order, the four labels, the
    `Instructions` and `Alerts` cards, `board-version: 2`, the `kankan.tune` structure, the answers saved; a second
    `init` after the user reordered the lists moves none, offers the saved answers and, accepting them, changes
    nothing."""
    fake, board = env
    said = []
    cfg, warnings, asked = run(git_repo, board, {"Test command": "make test", "skip review phase": "y"}, said=said)
    assert [lst["name"] for lst in open_lists(fake, board)] == ORDER
    assert set(cfg.lists) == {"normalization", "analysis", "blocked", "kankan", "impl", "review", "integration", "done"}
    assert {fake.state["labels"][label]["name"] for label in cfg.labels.values()} == {
        "HOLD", "question", "Answer needed", "Error"}
    assert {fake.state["labels"][cfg.labels["question"]]["color"],
            fake.state["labels"][cfg.labels["answer_needed"]]["color"]} == {"sky", "blue"}
    assert kankan_cards(fake, cfg) == ["Alerts", "Global Commands", "Instructions"]
    assert "Populating board..." in said
    desc = fake.state["boards"][board["id"]]["desc"]
    block = registry_block(desc)
    assert desc.startswith("Our board.") and block["board-version"] == "2" and block["clone"] == str(git_repo)
    assert block["registry-id"] == cfg.registry_id and len(cfg.registry_id) == 32
    assert cfg.kankan_member_id == fake.me["id"] and cfg.normalization is True
    assert cfg.integration_branch == "kankan-agents" and cfg.user_branch == "main"
    assert git(git_repo, "rev-parse", "kankan-agents") == git(git_repo, "rev-parse", "main")
    assert git(git_repo, "config", "kankan.integrationBranch") == "kankan-agents"
    assert (git_repo / ".git" / "hooks" / "pre-push").read_text() == init.hook_content()
    assert "/.kankan/" in (git_repo / ".git" / "info" / "exclude").read_text()
    for path in ("readme.md", ".gitignore", tune.COMMITTED_FILE, tune.LOCAL_FILE, "skills-override/readme.md",
                 "skills-extend/kankan-review/readme.md"):
        assert (git_repo / tune.TUNE_DIR / path).is_file(), path
    text = props(git_repo)
    assert "test_command=make test\n" in text.splitlines(keepends=True)
    assert "workflow.skip-review-phase=yes\n" in text.splitlines(keepends=True)
    assert "\nworkflow.skip-analysis-phase=" not in text and "\ndoc_globs=" not in text  # defaults stay commented
    assert any("Use the Normalization list? [Y/n]" in q for q in asked.asked)
    assert any("skip review phase [y/N]" in q for q in asked.asked)
    assert not any("only use" in q or "do not use" in q for q in asked.asked)
    assert load_config(discover(git_repo)) == cfg
    from kankan import settings_setup
    project = Project.open(git_repo)
    assert settings_setup.ensure_instructions_card(project, write=False) is None  # doctor finds it up to date
    assert settings_setup.ensure_alerts_card(project, write=False) is None
    assert settings_setup.ensure_global_card(project, write=False) is None

    # the user reorders two lists and writes a comment line in the file
    lists = {lst["name"]: lst for lst in open_lists(fake, board)}
    lists["kk: Review"]["pos"], lists["kk: Implementation"]["pos"] = (lists["kk: Implementation"]["pos"],
                                                                 lists["kk: Review"]["pos"])
    positions = {lst["id"]: lst["pos"] for lst in open_lists(fake, board)}
    path = git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE
    path.write_text("# a note of mine\n" + path.read_text())
    before = path.read_bytes()
    cards_before = dict(fake.state["cards"])
    again, _, asked = run(git_repo, board)
    assert {lst["id"]: lst["pos"] for lst in open_lists(fake, board)} == positions
    assert again == cfg
    assert path.read_bytes() == before
    assert fake.state["cards"].keys() == cards_before.keys()
    assert fake.state["boards"][board["id"]]["desc"] == desc
    assert any("skip review phase [Y/n]" in q for q in asked.asked)
    assert any("[make test]" in q for q in asked.asked)


@pytest.mark.parametrize("add", ["no", "yes"])
def test_init_gives_card_members_to_alerts_only(git_repo, env, add):
    fake, board = env
    tune.ensure_structure(git_repo)
    tune.write_value(git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE, "add_card_members", add)
    cfg, _, _ = run(git_repo, board, interactive=False)
    members = {card["name"]: card["idMembers"] for card in fake.state["cards"].values()
               if card["idList"] == cfg.lists["kankan"]}
    assert sorted(members) == ["Alerts", "Global Commands", "Instructions"]
    assert members.pop("Alerts") == [fake.owner["id"]]
    assert set(map(len, members.values())) == {0}


def test_init_without_terminal_asks_nothing_and_keeps_values(git_repo, env):
    fake, board = env
    cfg, _, asked = run(git_repo, board, interactive=False)
    assert asked.asked == []
    assert [lst["name"] for lst in open_lists(fake, board)] == ORDER
    assert "\ntest_command=" not in props(git_repo) and "\nworkflow." not in props(git_repo)
    tune.write_value(git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE, "test_command", "pytest")
    before = props(git_repo)
    run(git_repo, board, interactive=False)
    assert props(git_repo) == before


def test_init_adopts_lists_by_name_and_keeps_their_cards(git_repo, env):
    fake, board = env
    review = fake.add_list(board["id"], "Review")
    card = fake.add_card(review["id"], "Already there")
    cfg, _, asked = run(git_repo, board)
    assert cfg.lists["review"] == review["id"]
    assert fake.state["cards"][card["id"]]["idList"] == review["id"]
    assert any('Adopt the existing list "Review"? [Y/n]' in q for q in asked.asked)
    names = [lst["name"] for lst in open_lists(fake, board)]
    assert names.count("Review") == 1 and "kk: Review" not in names  # adopted lists keep their name


def test_init_adopts_prefixed_list_before_bare(git_repo, env):
    fake, board = env
    bare = fake.add_list(board["id"], "Review")  # pos 1024
    prefixed = fake.add_list(board["id"], "kk: Review")  # pos 2048
    cfg, _, asked = run(git_repo, board)
    assert cfg.lists["review"] == prefixed["id"]
    assert any('Adopt the existing list "kk: Review"? [Y/n]' in q for q in asked.asked)
    assert fake.state["lists"][bare["id"]]["name"] == "Review"
    assert fake.state["lists"][prefixed["id"]]["name"] == "kk: Review"


def test_init_toggles_normalization(git_repo, env):
    """Declining normalization makes seven lists; turning it on creates `Normalization` before `Analysis`; turning
    it off archives the empty list and is refused while the list holds a card, naming it."""
    fake, board = env
    cfg, _, _ = run(git_repo, board, {"Normalization list": "n"})
    assert [lst["name"] for lst in open_lists(fake, board)] == ORDER[1:]
    assert cfg.normalization is False and "normalization" not in cfg.lists
    cfg, _, asked = run(git_repo, board, {"Normalization list": "y"})
    assert any("Use the Normalization list? [y/N]" in q for q in asked.asked)  # the saved answer is the default
    assert [lst["name"] for lst in open_lists(fake, board)] == ORDER
    card = fake.add_card(cfg.lists["normalization"], "Being normalized")
    with pytest.raises(KankanError) as err:
        run(git_repo, board, {"Normalization list": "n"})
    assert err.value.status == Status.NEEDS_ACTION and card["shortLink"] in err.value.message
    assert load_config(discover(git_repo)).normalization is True
    assert not fake.state["lists"][cfg.lists["normalization"]]["closed"]
    fake.state["cards"][card["id"]]["idList"] = cfg.lists["analysis"]
    cfg, _, _ = run(git_repo, board, {"Normalization list": "n"})
    assert cfg.normalization is False and "normalization" not in cfg.lists
    assert [lst["name"] for lst in open_lists(fake, board)] == ORDER[1:]


def names_of(fake, cfg):
    return {key: fake.state["lists"][list_id]["name"] for key, list_id in cfg.lists.items()}


PREFIX_Q = "Prefix of kankan's lists"


@pytest.mark.parametrize(("answer", "prefix"), [("ai:", "ai: "), ("-", "")])
def test_init_board_list_limit_retry_defaults_to_pending_prefix(git_repo, env, answer, prefix):
    fake, board = env
    fake.inject("POST", "^/1/lists$", "too_many_lists", skip=1)
    with pytest.raises(KankanError) as err:
        run(git_repo, board, {PREFIX_Q: answer})
    assert err.value.status == Status.NEEDS_ACTION
    [first] = open_lists(fake, board)
    assert first["name"] == prefix + "Normalization"

    cfg, _, asked = run(git_repo, board)
    assert any(q.endswith(f"[{answer}]: ") for q in asked.asked if PREFIX_Q in q)
    assert any(f'Adopt the existing list "{first["name"]}"?' in q for q in asked.asked)
    assert cfg.lists["normalization"] == first["id"]
    assert [lst["name"] for lst in open_lists(fake, board)] == [prefix + name for name in BARE]
    assert tune.file_value(git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE, "list_prefix") == prefix.strip()


def test_init_board_list_limit_retry_without_terminal_reuses_pending_choices(git_repo, env):
    fake, board = env
    fake.inject("POST", "^/1/lists$", "too_many_lists", skip=1)
    with pytest.raises(KankanError) as err:
        run(git_repo, board, {PREFIX_Q: "ai:", "Use the Normalization list?": "n"})
    assert err.value.status == Status.NEEDS_ACTION
    [first] = open_lists(fake, board)
    assert first["name"] == "ai: Analysis"

    cfg, _, asked = run(git_repo, board, interactive=False)
    assert asked.asked == []
    assert not cfg.normalization
    assert cfg.lists["analysis"] == first["id"]
    assert [lst["name"] for lst in open_lists(fake, board)] == ["ai: " + name for name in BARE[1:]]


def test_init_asks_list_prefix_with_default(git_repo, env):
    fake, board = env
    cfg, _, asked = run(git_repo, board)
    assert any("Prefix of kankan's lists (- for none) [kk:]: " in q for q in asked.asked)
    assert set(names_of(fake, cfg).values()) == set(ORDER)
    assert "\nlist_prefix=" not in props(git_repo) and "\nlist_prefix =" not in props(git_repo)


def test_init_prefix_change_renames_matching_lists(git_repo, env):
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    fake.state["lists"][cfg.lists["review"]]["name"] = "Revisione"
    ideas = fake.add_list(board["id"], "kk: Ideas")
    card = fake.add_card(cfg.lists["analysis"], "Work")
    positions = {lst["id"]: lst["pos"] for lst in open_lists(fake, board)}
    again, _, _ = run(git_repo, board, {PREFIX_Q: "ai:"})
    assert again.lists == cfg.lists
    names = names_of(fake, again)
    assert names.pop("review") == "Revisione"
    assert names == {key: "ai: " + name for key, name in zip(
        ("normalization", "analysis", "blocked", "kankan", "impl", "integration", "done"),
        ("Normalization", "Analysis", "Blocked", "kankan", "Implementation", "Integration", "Done"))}
    assert fake.state["lists"][ideas["id"]]["name"] == "kk: Ideas"
    assert fake.state["cards"][card["id"]]["idList"] == cfg.lists["analysis"]
    assert {lst["id"]: lst["pos"] for lst in open_lists(fake, board)} == positions
    assert tune.file_value(git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE, "list_prefix") == "ai:"
    _, _, asked = run(git_repo, board)
    assert any("[ai:]: " in q for q in asked.asked if PREFIX_Q in q)


def test_init_prefix_answer_spacing_is_normalised(git_repo, env):
    fake, board = env
    cfg, _, _ = run(git_repo, board, {PREFIX_Q: "ai:   "})
    assert names_of(fake, cfg)["review"] == "ai: Review"
    path = git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE
    assert tune.file_value(path, "list_prefix") == "ai:"
    before = path.read_bytes()
    fake.inject("PUT", r"/1/lists/[^/]+/name$", "400", times=100)  # any rename would fail the run
    run(git_repo, board, {PREFIX_Q: "ai: "})
    assert path.read_bytes() == before
    fake.faults.clear()


def test_init_prefix_none_and_back(git_repo, env):
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    run(git_repo, board, {PREFIX_Q: "-"})
    assert names_of(fake, cfg)["review"] == "Review" and names_of(fake, cfg)["kankan"] == "kankan"
    _, _, asked = run(git_repo, board)
    assert any("[-]: " in q for q in asked.asked if PREFIX_Q in q)
    run(git_repo, board, {PREFIX_Q: "kk:"})
    assert set(names_of(fake, cfg).values()) == set(ORDER)


def test_init_prefix_change_resumes_after_a_failed_rename(git_repo, env):
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    path = git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE
    fake.inject("PUT", r"/1/lists/[^/]+/name$", "400", times=1)
    with pytest.raises(KankanError):
        run(git_repo, board, {PREFIX_Q: "ai:"})
    assert tune.file_value(path, "list_prefix") is None
    assert any(name.startswith("kk: ") for name in names_of(fake, cfg).values())
    run(git_repo, board, {PREFIX_Q: "ai:"})
    assert set(names_of(fake, cfg).values()) == {"ai: " + name for name in BARE}
    assert tune.file_value(path, "list_prefix") == "ai:"


def test_init_prefix_change_adopts_old_titles(git_repo, env):
    """A board whose kankan lists carry the old prefix but no saved ID (after `destroy`): adopted, then renamed."""
    fake, board = env
    old = {name: fake.add_list(board["id"], "kk: " + name)["id"] for name in BARE}
    cfg, _, _ = run(git_repo, board, {PREFIX_Q: "ai:"})
    assert set(cfg.lists.values()) == set(old.values())
    assert set(names_of(fake, cfg).values()) == {"ai: " + name for name in BARE}


def test_list_placement_follows_the_default_order(git_repo, env):
    """Workflow T§4.1: a created list goes right after the nearest preceding list of the default order (halfway to
    the next open list, or +65536 when last), or right before the nearest following one; existing lists stay."""
    fake, board = env
    user = fake.add_list(board["id"], "Ideas")  # pos 1024
    done = fake.add_list(board["id"], "Done")  # pos 2048
    cfg, _, _ = run(git_repo, board, {"Normalization list": "n"})
    lists = {lst["name"]: lst for lst in open_lists(fake, board)}
    assert lists["Done"]["id"] == done["id"] and lists["Done"]["pos"] == 2048 and lists["Ideas"]["pos"] == 1024
    assert [lst["name"] for lst in open_lists(fake, board)] == [
        "Ideas", "kk: Analysis", "kk: Blocked", "kk: kankan", "kk: Implementation", "kk: Review", "kk: Integration",
        "Done"]  # the adopted list keeps its name
    assert lists["kk: Analysis"]["pos"] == 1536  # before Done, halfway to Ideas
    assert lists["kk: Blocked"]["pos"] == (1536 + 2048) / 2  # after Analysis, halfway to Done
    cfg, _, _ = run(git_repo, board, {"Normalization list": "y"})
    lists = {lst["name"]: lst for lst in open_lists(fake, board)}
    assert lists["kk: Normalization"]["pos"] == (1024 + 1536) / 2  # before Analysis, halfway to Ideas


def test_list_pos_rule():
    from kankan.trello import TList
    first = TList("a", "Analysis", False, 4000.0)
    assert init.list_pos(["analysis", "done"], "done", {"analysis": first}, [first]) == 4000.0 + 65536
    assert init.list_pos(["normalization", "analysis"], "normalization", {"analysis": first}, [first]) == 2000.0
    assert init.list_pos(["analysis"], "analysis", {}, []) == "bottom"


def test_init_refuses_newer_board(git_repo, env):
    """A board of a newer version asks to upgrade; nothing is written, on the board or in the clone."""
    fake, board = env
    stored = fake.state["boards"][board["id"]]
    fields = {"registry-id": "a" * 32, "host": "h", "clone": str(git_repo), "board-version": "3"}
    stored["desc"] = write_registry_block("Our board.", fields)
    desc = stored["desc"]
    with pytest.raises(KankanError) as err:
        run(git_repo, board, takeover=True)
    assert err.value.status == Status.CONFIG_ERROR and "upgrade kankan" in err.value.message
    assert stored["desc"] == desc and not fake.state["lists"]
    assert not (git_repo / ".git" / "kankan" / "config.json").exists()


def test_init_credentials_file_and_reauth(git_repo, env, monkeypatch, tmp_path):
    """Operations T§2.2: a credentials file given to `init` is read with its own key names and kept as it is; its
    path and key names are saved. `--reauth` runs only the credentials step: it asks for the key and token, prints
    the authorization URL and saves them in ``~/.config/kankan/credentials`` (mode 600)."""
    fake, board = env
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    secrets_file = tmp_path / "secrets.properties"
    content = ("# my secrets\nkankan.trello.key.name=my.key\nkankan.trello.token.name=my.token\n"
               f"my.key={KEY}\nmy.token={TOKEN}\nother=value\n")
    secrets_file.write_text(content)
    cfg, _, _ = run(git_repo, board, credentials=secrets_file)
    assert secrets_file.read_text() == content
    assert cfg.credentials_path == str(secrets_file) and cfg.credentials_keys == ("my.key", "my.token")
    assert Project.open(git_repo).cfg == cfg
    lists = dict(fake.state["lists"])
    said = []
    _, _, asked = run(git_repo, None, {"API key": KEY, "Trello token": TOKEN}, reauth=True, said=said)
    assert any("API key" in q for q in asked.asked) and any("Trello token" in q for q in asked.asked)
    assert any(f"expiration=never&scope=read,write&response_type=token&key={KEY}" in q for q in asked.asked)
    saved = tmp_path / "home" / ".config" / "kankan" / "credentials"
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600 and f"={TOKEN}" in saved.read_text()
    assert fake.state["lists"] == lists


def test_init_without_credentials_and_terminal_is_a_config_error(git_repo, env, monkeypatch):
    _, board = env
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    with pytest.raises(KankanError) as err:
        run(git_repo, board, interactive=False)
    assert err.value.status == Status.CONFIG_ERROR


def test_init_changing_the_integration_branch(git_repo, env):
    """Operations T§2.1 step 7: a missing integration branch is created from the user branch; changing it is refused
    while kankan records an `integration:` branch it created, and allowed otherwise."""
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    project = Project.open(git_repo)
    tip = git(git_repo, "rev-parse", "kankan-agents")
    assert ibranches.create(project.refs, "26-cms", tip, [])
    with pytest.raises(KankanError) as err:
        run(git_repo, board, {"integration branch": "agents-2"})
    assert err.value.status == Status.NEEDS_ACTION and "`kankan reset <card>`" in err.value.message
    assert load_config(discover(git_repo)).integration_branch == "kankan-agents"
    project.refs.delete("refs/agent-integration/26-cms", project.refs.read("refs/agent-integration/26-cms").oid)
    cfg, _, _ = run(git_repo, board, {"integration branch": "agents-2"})
    assert cfg.integration_branch == "agents-2" and gitutil.rev(git_repo, "refs/heads/agents-2")
    assert git(git_repo, "config", "kankan.integrationBranch") == "agents-2"


def test_init_hook_with_core_hooks_path_or_foreign_hook(git_repo, env, tmp_path):
    """Operations T§2.1 step 9: a foreign hook is reported, never overwritten; with ``core.hooksPath`` set the hook is a
    manual step; an older kankan hook is replaced by this version's."""
    fake, board = env
    hook = git_repo / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(exist_ok=True)
    hook.write_text("#!/bin/sh\nexit 0\n")
    _, warnings, _ = run(git_repo, board)
    assert hook.read_text() == "#!/bin/sh\nexit 0\n" and any("pre-push" in w for w in warnings)
    hook.write_text("#!/bin/sh\n# kankan pre-push hook\nexit 1\n")
    _, warnings, _ = run(git_repo, board)
    assert hook.read_text() == init.hook_content() and not any("pre-push" in w for w in warnings)
    git(git_repo, "config", "core.hooksPath", str(tmp_path / "hooks"))
    _, warnings, _ = run(git_repo, board)
    assert any("core.hooksPath" in w for w in warnings) and not (tmp_path / "hooks").exists()


def test_init_warns_when_the_integration_branch_is_checked_out(git_repo, env):
    fake, board = env
    run(git_repo, board)
    git(git_repo, "checkout", "-q", "kankan-agents")
    _, warnings, _ = run(git_repo, board)
    assert any("kankan-agents" in w and "checked out" in w for w in warnings)


def test_init_warns_when_the_token_is_a_board_admin(git_repo, env):
    fake, board = env
    for member in fake.state["boards"][board["id"]]["memberships"]:
        if member["idMember"] == fake.me["id"]:
            member["memberType"] = "admin"
    _, warnings, _ = run(git_repo, board)
    assert any("admin" in w for w in warnings)


# ---------------------------------------------------------------------- takeover (operations F§2.3, tests 2, 10)

def _second_clone(git_repo, tmp_path):
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(git_repo), str(other)], check=True, capture_output=True)
    return other


def test_init_takeover_lists_stranded(git_repo, env, tmp_path):
    """Operations F§10 tests 2 and 10: a second clone's `init` is refused; with a takeover it lists a card held by
    the other clone in a phase list, a `Blocked` card whose merge worktree is not here and an `integration:` branch of
    a card in the workflow missing from `origin`, then asks; declining (or no terminal) leaves the board unchanged;
    accepting binds the board to the second clone, and the first clone's commands are refused."""
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    first = Project.open(git_repo)
    held = fake.add_card(cfg.lists["impl"], "\U0001F477 Being implemented")
    blocked = fake.add_card(cfg.lists["blocked"], "Blocked one")
    label = fake.add_label(board["id"], "integration:26-cmsfix", "green")
    labelled = fake.add_card(cfg.lists["analysis"], "Labelled")
    fake.state["cards"][labelled["id"]]["idLabels"].append(label["id"])
    fake.add_card(cfg.lists["analysis"], "Plain card")
    other = _second_clone(git_repo, tmp_path)
    desc = fake.state["boards"][board["id"]]["desc"]
    with pytest.raises(KankanError) as err:
        run(other, board)
    assert err.value.status == Status.CONFIG_ERROR
    for answers, interactive in (({"Take over anyway": "n"}, True), ({}, False)):
        said = []
        with pytest.raises(KankanError) as err:
            run(other, board, answers, interactive=interactive, said=said, takeover=True)
        assert err.value.status == Status.NEEDS_ACTION
        assert fake.state["boards"][board["id"]]["desc"] == desc
        text = "\n".join(said)
        assert held["shortLink"] in text and blocked["shortLink"] in text and "26-cmsfix" in text
        assert "Plain card" not in text and "kankan-agents" not in text  # on origin already
    said = []
    cfg2, _, asked = run(other, board, {"Take over anyway": "y"}, said=said, takeover=True)
    assert any("Take over anyway? [y/N]" in q for q in asked.asked)
    assert registry_block(fake.state["boards"][board["id"]]["desc"])["registry-id"] == cfg2.registry_id
    assert cfg2.registry_id != cfg.registry_id and cfg2.lists == cfg.lists
    from kankan.boardreader import LIVE
    from kankan.config import check_registry
    with pytest.raises(KankanError) as err:
        check_registry(first.cfg, first.board.snapshot(LIVE).desc)
    assert err.value.status == Status.CONFIG_ERROR


def test_takeover_with_nothing_stranded_asks_nothing(git_repo, env, tmp_path):
    fake, board = env
    run(git_repo, board)
    other = _second_clone(git_repo, tmp_path)
    _, _, asked = run(other, board, takeover=True)
    assert not any("Take over" in q for q in asked.asked)


def test_stranded_ignores_waiting_prefix_and_reports_instance_prefixes(git_repo, env):
    from kankan.boardreader import LIVE
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    waiting = fake.add_card(cfg.lists["analysis"], "\U0001F6A6 Waiting card")
    waiting_norm = fake.add_card(cfg.lists["impl"], "\u2705 \U0001F6A6 Waiting normalized")
    held = fake.add_card(cfg.lists["impl"], "\U0001F477 Being implemented")
    held_waiting = fake.add_card(cfg.lists["review"], "\U0001F477 \U0001F6A6 Both")
    project = Project.open(git_repo)
    text = "\n".join(init.stranded(project.paths, cfg, project.board.snapshot(LIVE)))
    assert waiting["shortLink"] not in text
    assert waiting_norm["shortLink"] not in text
    assert held["shortLink"] in text
    assert held_waiting["shortLink"] in text


def test_cli_init_needs_a_url_and_reports(git_repo, env, monkeypatch, capsys):
    from kankan import cli
    fake, board = env
    monkeypatch.chdir(git_repo)
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert cli.main(["init"]) == Status.USAGE_ERROR.exit_code
    assert "kankan init <board-url>" in capsys.readouterr().err
    assert cli.main(["init", board["url"]]) == 0
    assert "kankan initialized for board" in capsys.readouterr().out
    assert cli.main(["init"]) == 0  # a bound clone: the saved board
    assert "kankan initialized for board" in capsys.readouterr().out
    assert os.path.exists(git_repo / ".git" / "kankan" / "config.json")


def test_init_fetch_of_the_integration_branch_has_a_timeout(git_repo, env, monkeypatch):
    """Operations T§2.1 step 7 runs under the project lock: the fetch of ``origin/<branch>`` has a timeout, and one
    that times out counts as an origin without the branch (created from the user branch)."""
    fake, board = env
    git(git_repo, "remote", "add", "origin", str(git_repo.parent / "unreachable.git"))
    real = init.gitutil.run
    fetches = []

    def git_run(repo, args, *rest, **kwargs):
        if args and args[0] == "fetch":
            fetches.append(kwargs.get("timeout"))
            raise subprocess.TimeoutExpired(args, kwargs.get("timeout") or 0)
        return real(repo, args, *rest, **kwargs)
    monkeypatch.setattr(init.gitutil, "run", git_run)
    run(git_repo, board)
    assert fetches == [30]
    assert git(git_repo, "rev-parse", "kankan-agents") == git(git_repo, "rev-parse", "main")


def suite_values(repo):
    settings = tune.Settings.load(repo)
    return settings.get("suite_warden"), settings.get("suite_turn_folder")


def test_init_asks_the_suite_warden_after_the_test_command(git_repo, env):
    """Suite warden F§7.1: the intro, the two questions in order, the answers saved in the committed file."""
    fake, board = env
    said: list[str] = []
    cfg, _, prompt = run(git_repo, board, {"Use the suite warden?": "y", "Turn folder": "~/turns"}, said=said)
    asked = prompt.asked
    command = next(i for i, q in enumerate(asked) if q.startswith("Test command"))
    assert asked[command + 1] == "Use the suite warden? [Y/n] "
    assert asked[command + 2] == "Turn folder [~/.config/kankan/suitewarden]: "
    assert messages.INIT_SUITE_WARDEN_INTRO in said and messages.INIT_SUITE_FOLDER_INTRO in said
    assert suite_values(git_repo) == (True, "~/turns")
    # the default is not written as a value of the project
    assert "\nsuite_warden=" not in props(git_repo) and "suite_turn_folder=~/turns" in props(git_repo)
    # a missing folder other than the default is reported with the commands, and not created
    assert any("cannot be used (it does not exist)" in line for line in said)
    assert any(line.startswith("  mkdir -p ") for line in said) and any("chmod 1777" in line for line in said)
    assert not (git_repo / "turns").exists() and not (Path.home() / "turns").exists()


def test_init_suite_warden_keeps_the_values_in_force_and_skips_the_folder_when_off(git_repo, env):
    fake, board = env
    run(git_repo, board, {"Use the suite warden?": "y", "Turn folder": "/nowhere/turns"})
    before = props(git_repo)
    _, _, prompt = run(git_repo, board)
    assert "Use the suite warden? [Y/n] " in prompt.asked and "Turn folder [/nowhere/turns]: " in prompt.asked
    assert props(git_repo) == before
    _, _, prompt = run(git_repo, board, {"Use the suite warden?": "n"})
    assert not any(q.startswith("Turn folder") for q in prompt.asked)
    assert suite_values(git_repo) == (False, "/nowhere/turns")


def test_init_suite_warden_writes_the_local_file_that_sets_the_value(git_repo, env):
    fake, board = env
    run(git_repo, board)
    tune.write_value(git_repo / tune.TUNE_DIR / tune.LOCAL_FILE, "suite_turn_folder", "/local/turns")
    run(git_repo, board, {"Use the suite warden?": "y", "Turn folder": "/other/turns"})
    assert "suite_turn_folder=/other/turns" in props(git_repo, tune.LOCAL_FILE)
    assert "\nsuite_turn_folder=/other/turns" not in props(git_repo)
    assert suite_values(git_repo) == (True, "/other/turns")


def test_init_asks_again_for_a_folder_that_is_not_a_full_path(git_repo, env):
    fake, board = env
    answers = iter(["relative", "~/a/../b", "~/turns"])
    said: list[str] = []
    prompt = Answers({"Use the suite warden?": "y"})

    def ask(question):
        if question.startswith("Turn folder"):
            prompt.asked.append(question)
            return next(answers)
        return prompt(question)

    init.init(git_repo, board["url"], prompt=ask, interactive=True, say=said.append)
    assert sum(q.startswith("Turn folder") for q in prompt.asked) == 3
    assert messages.INIT_BAD_SUITE_FOLDER.format(folder="relative") in said
    assert suite_values(git_repo) == (True, "~/turns")


def test_init_without_terminal_asks_nothing_about_the_suite_warden(git_repo, env):
    fake, board = env
    _, _, prompt = run(git_repo, board, interactive=False)
    assert prompt.asked == []
    assert "\nsuite_warden=" not in props(git_repo) and "\nsuite_turn_folder=" not in props(git_repo)


def test_init_updates_outdated_global_commands(git_repo, env):
    from kankan import messages

    fake, board = env
    cfg, _, _ = run(git_repo, board)
    [card] = [c for c in fake.state["cards"].values() if c["idList"] == cfg.lists["kankan"]
              and c["name"] == "Global Commands"]
    card["desc"] = "old instructions"
    said = []
    run(git_repo, board, said=said)
    assert card["desc"] == messages.GLOBAL_DESC
    assert messages.GLOBAL_CARD_UPDATED in said
    assert "reserve <harness> usage above" in card["desc"]
    assert "#usage_limits=claude: 80, codex: 80, devin: 80\n" in props(git_repo).splitlines(keepends=True)
    assert "#usage_reserve_week_minutes=60\n" in props(git_repo).splitlines(keepends=True)


def test_init_explains_release_before_the_skip_full_question(git_repo, env):
    """Release F§8 test 21: the text of F§2 comes right before the question of the item, with the user branch's name.
    Skip-focused-tests F§4 test 11: it follows the question on `skip focused tests`, and nothing asks about
    `skip all tests`."""
    fake, board = env
    events: list[str] = []
    prompt = Answers({"skip full test suite and kankan verify": "y"})

    def ask(question):
        events.append(question)
        return prompt(question)

    init.init(git_repo, board["url"], prompt=ask, interactive=True, say=events.append)
    hint = messages.INIT_SKIP_FULL_HINT.format(user="main")
    assert hint == ("With the next item ticked, cards never run the full suite, only focused tests unless you skip "
                    "those too: use `kankan release` to run the full suite before their work reaches `main`.")
    index = events.index(hint)
    assert events[index - 1] == "skip focused tests [y/N] "
    assert not any("skip all tests" in event for event in events)
    assert events[index + 1] == "skip full test suite and kankan verify [y/N] "
    assert events.count(hint) == 1
    assert tune.Settings.load(git_repo).workflow_default("skip full test suite and kankan verify")


def test_init_offers_the_former_key_as_the_default_of_skip_focused_tests(git_repo, env):
    """Skip-focused-tests F§4 test 11: `workflow.skip-all-tests=yes` alone is the default of `skip focused tests`
    only."""
    fake, board = env
    committed = git_repo / tune.TUNE_DIR / tune.COMMITTED_FILE
    committed.parent.mkdir(exist_ok=True)
    committed.write_text("workflow.skip-all-tests=yes\n")
    _, _, prompt = run(git_repo, board)
    assert "skip focused tests [Y/n] " in prompt.asked
    assert "skip full test suite and kankan verify [y/N] " in prompt.asked
    assert not any("skip all tests" in question for question in prompt.asked)
    settings = tune.Settings.load(git_repo)
    assert settings.workflow_default("skip focused tests")
    assert not settings.workflow_default("skip full test suite and kankan verify")


def test_init_without_terminal_does_not_explain_release(git_repo, env):
    fake, board = env
    said: list[str] = []
    run(git_repo, board, interactive=False, said=said)
    assert not any("kankan release" in line for line in said)


def test_init_creates_global_commands_with_the_turbo_description_and_no_items(git_repo, env):
    """turbo-mode F§3, T§7: `init` creates `Global Commands` with the updated description and no checklist items."""
    fake, board = env
    cfg, _, _ = run(git_repo, board)
    [card] = [c for c in fake.state["cards"].values() if c["idList"] == cfg.lists["kankan"]
              and c["name"] == "Global Commands"]
    assert card["desc"] == messages.GLOBAL_DESC
    assert "within one polling cycle" in card["desc"] and "within about half a minute" not in card["desc"]
    assert "Enable turbo mode 🟢" in card["desc"] and "Enable turbo mode 🔴" in card["desc"]
    assert not [c for c in fake.state["checklists"].values() if c["idCard"] == card["id"]]


def test_init_does_not_disable_turbo_on_a_429_during_board_setup(git_repo, env, virtual_time):
    """turbo-mode T§4.2: a 429 during step 13 board setup does not disable turbo mode."""
    fake, board = env
    fake.inject("POST", "^/1/cards$", "429", times=1)
    cfg, _, _ = run(git_repo, board)
    paths = discover(git_repo)
    assert not (paths.kankan_dir / "turbo.json").exists()
    from kankan import turbo
    assert turbo.is_active(Project.open(git_repo))
    assert kankan_cards(fake, cfg) == ["Alerts", "Global Commands", "Instructions"]

