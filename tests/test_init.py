import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kankan import cli, seats, seeds, workflow
from kankan.config import Paths, load_config, registry_block, save_config
from kankan.errors import KankanError, Status
from kankan.init import init, parse_board_url
from kankan.project import Project
from kankan.properties import PropertiesFile
from tests.conftest import git
from tests.fakes.fake_trello import KEY, TOKEN

FIXTURE = Path(__file__).parent / "fixtures" / "messy.properties"


@pytest.fixture
def env(fake_trello, monkeypatch):
    monkeypatch.setenv("KANKAN_TRELLO_URL", fake_trello.url)
    monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
    monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    board = fake_trello.add_board("proj", "Our board.")
    return fake_trello, board


def answers(*values, default=""):
    queue = list(values)
    return lambda question: queue.pop(0) if queue else default


def quiet(_):
    pass


def run_init(repo, board, **kw):
    kw.setdefault("prompt", answers())
    kw.setdefault("say", quiet)
    cfg, warnings = init(repo, board["url"], **kw)
    load_config(Paths.discover(repo)).settle_seconds  # config saved
    return cfg, warnings


def test_parse_board_url():
    assert parse_board_url("https://trello.com/b/s5C4vWbG/test1") == "s5C4vWbG"
    assert parse_board_url("s5C4vWbG") == "s5C4vWbG"
    with pytest.raises(KankanError):
        parse_board_url("https://example.com/b/x")


def test_init_without_board_url_prints_usage_before_prompting(git_repo, monkeypatch, capsys):
    monkeypatch.chdir(git_repo)

    code = cli.main(["init"])

    output = capsys.readouterr()
    assert output.out == ""
    assert code == Status.USAGE_ERROR.exit_code
    assert "usage: kankan init <board-url>" in output.err


def test_init_idempotent(git_repo, env, monkeypatch):
    fake, board = env
    monkeypatch.setattr("kankan.config.Config.settle_seconds", 0, raising=False)
    cfg1, _ = run_init(git_repo, board, prompt=answers("make test"))
    cfg2, _ = init(git_repo, None, prompt=answers(), say=quiet)
    for attr in ("backlog", "done", "blocked", "label_hold", "label_question", "label_error", "registry_id"):
        assert getattr(cfg1, attr) == getattr(cfg2, attr)
    assert cfg2.test_command == "make test"
    desc = fake.state["boards"][board["id"]]["desc"]
    assert desc.count("--- kankan-registry ---") == 1 and desc.startswith("Our board.")
    assert registry_block(desc)["registry-id"] == cfg1.registry_id
    assert {l["name"] for l in fake.state["lists"].values()} == {
        "kk: Backlog", "kk: Done", "kk: Blocked", "kk: Q&A", "kk: kankan",
    }
    assert cfg1.kankan_username == "kankanbot" and cfg1.kankan_member_id == fake.me["id"]
    kankan_cards = [c for c in fake.state["cards"].values() if c["idList"] == cfg1.settings_list]
    # notifications F§3 4: the kankan list's cards (settings, Instructions) get the board's members, not kankan
    assert kankan_cards and all(c["idMembers"] == [fake.owner["id"]] for c in kankan_cards)
    assert (git_repo / ".git" / "hooks" / "pre-push").exists()
    assert "/.kankan/" in (git_repo / ".git" / "info" / "exclude").read_text()


def test_second_registry_refused_takeover_accepted(git_repo, tmp_path, env, monkeypatch):
    fake, board = env
    run_init(git_repo, board)
    project = Project.open(git_repo)
    fake.add_card(project.cfg.backlog, "c")
    lease = seats.acquire(project, "claude")
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(git_repo), str(other))
    with pytest.raises(KankanError) as exc:
        run_init(other, board)
    assert exc.value.status == Status.CONFIG_ERROR
    run_init(other, board, takeover=True)
    with pytest.raises(KankanError) as exc:
        workflow.tick(project, lease)
    assert exc.value.status == Status.CONFIG_ERROR


def test_init_adopts_existing_lists_when_confirmed(git_repo, env):
    fake, board = env
    backlog = fake.add_list(board["id"], "Backlog")
    done = fake.add_list(board["id"], "Done")
    cfg, _ = run_init(git_repo, board, prompt=answers("y", "n", "", ""))
    assert cfg.backlog == backlog["id"]
    assert cfg.done != done["id"]
    assert backlog["name"] == "kk: Backlog"
    assert done["name"] == "Done"


def test_init_changes_list_prefix_and_resumes_after_partial_rename(git_repo, env, monkeypatch):
    fake, board = env
    cfg, _ = run_init(git_repo, board)
    project = Project.open(git_repo)
    seat = seats.ensure_created(project, "codex-1", "codex")
    custom = fake.state["lists"][cfg.backlog]
    custom["name"] = "kk: k: Incoming"
    card = fake.add_card(cfg.backlog, "work")
    unrelated = fake.add_list(board["id"], "kk: Personal")
    cfg = project.reload_config()
    cfg.list_prefix = "kk: k: "
    save_config(project.paths, cfg)

    rename = type(project.trello).rename_list

    def interrupt(client, list_id, name):
        rename(client, list_id, name)
        raise RuntimeError("interrupted rename")

    with monkeypatch.context() as patched:
        patched.setattr(type(project.trello), "rename_list", interrupt)
        with pytest.raises(RuntimeError, match="interrupted rename"):
            run_init(git_repo, board)

    cfg, _ = run_init(git_repo, board)
    assert fake.state["cards"][card["id"]]["idList"] == cfg.backlog == custom["id"]
    assert custom["name"] == "kk: k: k: Incoming"
    assert unrelated["name"] == "kk: Personal"
    assert fake.state["lists"][cfg.done]["name"] == "kk: k: Done"
    assert fake.state["lists"][cfg.qa_list]["name"] == "kk: k: Q&A"
    assert fake.state["lists"][cfg.settings_list]["name"] == "kk: k: kankan"
    assert fake.state["lists"][seat.review]["name"] == "kk: k: codex-1 · Review"

    cfg.list_prefix = ""
    save_config(project.paths, cfg)
    cfg, _ = run_init(git_repo, board)
    assert custom["name"] == "k: Incoming"
    assert fake.state["lists"][cfg.done]["name"] == "Done"
    assert unrelated["name"] == "kk: Personal"


def test_init_accepts_a_corrected_prefix_after_a_rename_is_refused(git_repo, env, monkeypatch):
    fake, board = env
    cfg, _ = run_init(git_repo, board)
    project = Project.open(git_repo)
    cfg.list_prefix = "rejected: "
    save_config(project.paths, cfg)
    rename = type(project.trello).rename_list

    def reject_one_list(client, list_id, name):
        if list_id == cfg.done and name.startswith("rejected: "):
            raise KankanError(Status.TRELLO_ERROR, "rejected list name")
        rename(client, list_id, name)

    monkeypatch.setattr(type(project.trello), "rename_list", reject_one_list)
    with pytest.raises(KankanError, match="rejected list name"):
        run_init(git_repo, board)
    assert fake.state["lists"][cfg.backlog]["name"] == "rejected: Backlog"
    assert fake.state["lists"][cfg.done]["name"] == "kk: Done"

    cfg = project.reload_config()
    cfg.list_prefix = "project: "
    save_config(project.paths, cfg)
    cfg, _ = run_init(git_repo, board)
    assert fake.state["lists"][cfg.backlog]["name"] == "project: Backlog"
    assert fake.state["lists"][cfg.done]["name"] == "project: Done"


def test_init_announces_board_population_after_seed_selection(git_repo, env, isolated_home, monkeypatch):
    fake, board = env
    overrides = isolated_home / ".config/kankan/agents.json"
    data = json.loads(overrides.read_text())
    del data["claude"]["seed"]["review"]
    overrides.write_text(json.dumps(data))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(seeds, "read_key", lambda: "1")
    said = []

    def say(message):
        if message == "Populating board...":
            assert any("seed saved in" in line for line in said)
            assert not fake.list_by_name(board["id"], "kk: kankan")
        said.append(message)

    run_init(git_repo, board, say=say)

    assert said.count("Populating board...") == 1
    assert fake.list_by_name(board["id"], "kk: kankan")


def test_pre_push_blocks_agent_refs(git_repo, tmp_path, env):
    fake, board = env
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    git(git_repo, "remote", "add", "origin", str(remote))
    run_init(git_repo, board)
    head = git(git_repo, "rev-parse", "HEAD")
    git(git_repo, "update-ref", "refs/agent-cards/x", head)
    proc = subprocess.run(["git", "-C", str(git_repo), "push", "origin", "refs/agent-cards/x:refs/agent-cards/x"],
                          capture_output=True, text=True)
    assert proc.returncode != 0 and "kankan" in proc.stderr
    assert subprocess.run(["git", "-C", str(git_repo), "push", "-q", "origin", "main"]).returncode == 0


def test_existing_hook_not_overwritten(git_repo, env):
    fake, board = env
    hook = git_repo / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\nexit 0\n")
    _, warnings = run_init(git_repo, board)
    assert hook.read_text() == "#!/bin/sh\nexit 0\n"
    assert any("pre-push" in w for w in warnings)


def test_archived_workflow_list_config_error(git_repo, env):
    fake, board = env
    cfg, _ = run_init(git_repo, board)
    fake.state["lists"][cfg.blocked]["closed"] = True
    with pytest.raises(KankanError) as exc:
        run_init(git_repo, board)
    assert exc.value.status == Status.CONFIG_ERROR


def test_init_prompts_directly_when_credentials_are_missing(git_repo, env, monkeypatch):
    _, board = env
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    events = []
    respond = answers(KEY, TOKEN)

    def prompt(question):
        events.append(question)
        return respond(question)

    run_init(git_repo, board, prompt=prompt, say=events.append)

    assert events[0].startswith("Trello API key")
    assert events[1] == (
        "Trello Token (if needed, get it from https://trello.com/1/authorize?"
        f"expiration=never&scope=read,write&response_type=token&name=kankan&key={KEY}): "
    )


def test_init_preserves_properties(git_repo, tmp_path, env, monkeypatch):
    fake, board = env
    monkeypatch.delenv("KANKAN_TRELLO_KEY")
    monkeypatch.delenv("KANKAN_TRELLO_TOKEN")
    secrets_file = tmp_path / "secrets.properties"
    shutil.copy(FIXTURE, secrets_file)
    os.chmod(secrets_file, 0o600)
    run_init(git_repo, board, credentials=secrets_file, prompt=answers(KEY, TOKEN))
    original = FIXTURE.read_bytes().split(b"\r\n")
    updated = secrets_file.read_bytes().split(b"\r\n")
    assert updated[:8] == original[:8] and updated[9:13] == original[9:13]
    props = PropertiesFile.load(secrets_file)
    assert props.get("kankan.trello.key") == KEY and props.get("kankan.trello.token") == TOKEN
    assert props.get("db.password") == "s3crét"
    assert Project.open(git_repo).trello.me()["username"] == "kankanbot"
    assert KEY not in (git_repo / ".git" / "kankan" / "config.json").read_text()


def test_init_records_kankan_account_and_accepts_a_bot_member(git_repo, env):
    fake, board = env
    cfg, warnings = run_init(git_repo, board)
    assert (cfg.kankan_member_id, cfg.kankan_username) == (fake.me["id"], "kankanbot")
    assert not any("admin" in w for w in warnings)


def test_main_checked_out_warning(git_repo, env):
    fake, board = env
    _, warnings = run_init(git_repo, board)
    assert not any("checked out" in w for w in warnings)  # main is the user's branch now
    _, warnings = run_init(git_repo, board, prompt=answers("", "main"))
    assert any("main is checked out" in w for w in warnings)


def test_init_warns_when_the_token_is_a_board_admin(git_repo, env):
    """Using a person's own token: kankan would take that person's answers for its own comments."""
    fake, board = env
    fake.state["boards"][board["id"]]["memberships"] = [{"idMember": fake.me["id"], "memberType": "admin"}]
    _, warnings = run_init(git_repo, board)
    assert any("an admin of this board" in w and "own Trello account" in w for w in warnings)


def test_init_creates_qa_list_once(git_repo, env):
    fake, board = env
    cfg1, _ = run_init(git_repo, board)
    assert cfg1.qa_list and fake.state["lists"][cfg1.qa_list]["name"] == "kk: Q&A"
    cfg2, _ = run_init(git_repo, board)
    assert cfg2.qa_list == cfg1.qa_list
    assert len([l for l in fake.state["lists"].values() if l["name"] == "kk: Q&A"]) == 1


def test_init_adopts_existing_qa_list_with_its_cards(git_repo, env):
    fake, board = env
    qa = fake.add_list(board["id"], "Q&A")
    card = fake.add_card(qa["id"], "question")
    asked = []
    def prompt(question):
        asked.append(question)
        return ""
    cfg, _ = run_init(git_repo, board, prompt=prompt)
    assert cfg.qa_list == qa["id"] and fake.state["cards"][card["id"]]["idList"] == qa["id"]
    assert any("'Q&A'" in q and "adopt" in q for q in asked)


def test_init_declined_qa_list_creates_another(git_repo, env):
    fake, board = env
    qa = fake.add_list(board["id"], "Q&A")
    cfg, _ = run_init(git_repo, board, prompt=answers("n"))
    assert cfg.qa_list != qa["id"] and fake.state["lists"][cfg.qa_list]["name"] == "kk: Q&A"


def test_init_archived_qa_list_is_not_a_config_error(git_repo, env):
    fake, board = env
    cfg, _ = run_init(git_repo, board)
    fake.state["lists"][cfg.qa_list]["closed"] = True
    again, _ = run_init(git_repo, board)
    assert again.qa_list == cfg.qa_list and not fake.state["lists"][cfg.qa_list]["closed"]


def test_init_archived_workflow_list_is_still_a_config_error(git_repo, env):
    fake, board = env
    cfg, _ = run_init(git_repo, board)
    fake.state["lists"][cfg.blocked]["closed"] = True
    with pytest.raises(KankanError) as exc:
        run_init(git_repo, board)
    assert exc.value.status == Status.CONFIG_ERROR


def test_init_asks_for_the_questions_seed_only_with_a_qa_seat(git_repo, env, monkeypatch):
    from tests.helpers import add_questions_seed
    fake, board = env
    run_init(git_repo, board)
    # No qa seat: the missing `questions` seed is never asked for.
    run_init(git_repo, board)
    project = Project.open(git_repo)
    seats.ensure_created(project, "claude-qa", "claude")
    with pytest.raises(KankanError) as error:
        run_init(git_repo, board)
    assert error.value.status == Status.NEEDS_ACTION and "questions" in error.value.message
    add_questions_seed()
    run_init(git_repo, board)
    cfg = load_config(Paths.discover(git_repo))
    names = [c["name"] for c in fake.state["cards"].values() if c["idList"] == cfg.settings_list]
    assert "Q&A Agents" in names


def test_init_creates_the_qa_list_right_after_blocked(git_repo, env):
    fake, board = env
    for name in ("Backlog", "Done", "Blocked", "Ideas"):
        fake.add_list(board["id"], name)
    run_init(git_repo, board)
    lists = sorted((l for l in fake.state["lists"].values() if l["idBoard"] == board["id"] and not l["closed"]),
                   key=lambda l: l["pos"])
    names = [l["name"] for l in lists]
    assert names[names.index("kk: Blocked") + 1] == "kk: Q&A" and names.index("Ideas") > names.index("kk: Q&A")


# ---------------------------------------------------------------------- takeover check (takeover F§25.2)
def _bound_twice(git_repo, tmp_path, board):
    run_init(git_repo, board)
    other = tmp_path / "other"
    git(tmp_path, "clone", "-q", str(git_repo), str(other))
    git(git_repo, "branch", "-f", "kankan-agents", "main")  # origin (git_repo) has the integration branch
    return Project.open(git_repo), other


def test_takeover_lists_stranded_cards_and_can_be_declined(git_repo, tmp_path, env):
    fake, board = env
    project, other = _bound_twice(git_repo, tmp_path, board)
    implemented = fake.add_list(board["id"], "claude-1 · Implemented")
    card = fake.add_card(implemented["id"], "half done")
    desc = fake.state["boards"][board["id"]]["desc"]
    said = []
    with pytest.raises(KankanError) as exc:
        run_init(other, board, takeover=True, prompt=answers("n"), say=said.append)
    assert exc.value.status == Status.NEEDS_ACTION
    assert fake.state["boards"][board["id"]]["desc"] == desc
    assert card["shortLink"] in "\n".join(said) and "claude-1 · Implemented" in "\n".join(said)
    _, warnings = run_init(other, board, takeover=True, prompt=answers("y"))
    assert any("reconcile --fix" in w for w in warnings)


def test_takeover_with_nothing_stranded_asks_nothing(git_repo, tmp_path, env):
    fake, board = env
    _, other = _bound_twice(git_repo, tmp_path, board)
    asked = []
    run_init(other, board, takeover=True, prompt=lambda q: asked.append(q) or "")
    assert not [q for q in asked if "Take over" in q]


def test_takeover_warns_when_origin_lacks_the_integration_branch(git_repo, tmp_path, env):
    fake, board = env
    _, other = _bound_twice(git_repo, tmp_path, board)
    git(other, "remote", "remove", "origin")
    said = []
    run_init(other, board, takeover=True, prompt=answers("y"), say=said.append)
    assert any("origin has no branch kankan-agents" in line for line in said)


def test_init_uses_unbound_reader(git_repo, env, monkeypatch):
    """Before the binding exists, init reads through a reader without a cache (board reader technical §28.1): every
    read live, nothing stored."""
    from kankan import boardreader
    fake, board = env
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE")
    unbound = []
    real = boardreader.BoardReader.unbound.__func__

    def recording(cls, client, board_id=None):
        reader = real(cls, client, board_id)
        unbound.append(reader)
        return reader
    monkeypatch.setattr(boardreader.BoardReader, "unbound", classmethod(recording))
    cfg, _ = run_init(git_repo, board, prompt=answers("make test"))
    # the credentials check, the board lookup and the reads before the binding: no cache, nothing stored
    assert len(unbound) >= 3 and all(reader.state_dir is None for reader in unbound)
    assert any(reader.board_id is None for reader in unbound) and any(reader.board_id == board["id"] for reader in unbound)
