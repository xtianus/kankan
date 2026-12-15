"""Helpers of the live agents run (tests/live/e2e_support.py), exercised on the fake Trello server."""

import os
import subprocess

import pytest

from kankan import tune
from kankan.config import registry_block, write_registry_block
from kankan.project import Project
from kankan.trello import TrelloClient
from tests.conftest import ROOT, git
from tests.fakes.fake_trello import KEY, TOKEN, FakeTrello
from tests.live import e2e_support as es

MARKER = "kankan-test-board"


@pytest.fixture
def board(fake_trello, monkeypatch, tmp_path):
    monkeypatch.setenv("KANKAN_TRELLO_URL", fake_trello.url)
    b = fake_trello.add_board("kankan test", f"Test board {MARKER}.")
    creds = tmp_path / "test.properties"
    creds.write_text(f"kankan.trello.key={KEY}\nkankan.trello.token={TOKEN}\n")
    return fake_trello, b, creds


def client(fake):
    return TrelloClient(KEY, TOKEN, base_url=fake.url, timeout=0.5)


def lists_named(fake, board_id, name):
    return [l for l in fake.state["lists"].values() if l["idBoard"] == board_id and l["name"] == name]


def test_scenario_flags():
    assert [c.key for c in es.scenario(ask=False, hold=False, attach=False, qa=False, instructions=False)] == [
        "hello", "word", "name"]
    full = es.scenario()
    assert [c.key for c in full] == ["hello", "word", "name", "ask", "hold", "attach", "instr", "instr2", "qa"]
    assert {c.key: c.interactive for c in full} == {"hello": None, "word": None, "name": None, "ask": "ask",
                                                     "hold": "hold", "attach": "attach", "instr": None, "instr2": None,
                                                     "qa": "qa"}
    assert all("never push `main`" in c.desc for c in full)
    qa = full[-1]
    assert "check.sh" in qa.desc and "Commit" not in qa.desc


def test_new_run_id():
    run_id = es.new_run_id()
    assert run_id.startswith("ke-") and run_id != es.new_run_id()


def test_make_repos(tmp_path):
    clone, origin = es.make_repos(tmp_path)
    assert git(origin, "rev-parse", "main") == git(clone, "rev-parse", "main")
    assert git(clone, "symbolic-ref", "--short", "HEAD") == "main"
    assert subprocess.run(["sh", "check.sh"], cwd=clone).returncode == 0
    (clone / "bad.txt").write_text("no final newline")
    assert subprocess.run(["sh", "check.sh"], cwd=clone, capture_output=True).returncode != 0


def test_bind_adopts_existing_lists(board, tmp_path, virtual_time):
    fake, b, creds = board
    existing = {name: fake.add_list(b["id"], name)["id"] for name in ("Analysis", "Done", "Blocked")}
    hold = fake.add_label(b["id"], "HOLD")["id"]
    clone, _ = es.make_repos(tmp_path)
    cfg = es.bind(clone, tmp_path, b["url"], creds, lambda s: None)
    assert (cfg.lists["analysis"], cfg.lists["done"], cfg.lists["blocked"]) == (existing["Analysis"], existing["Done"], existing["Blocked"])
    assert cfg.labels["hold"] == hold
    assert all(len(lists_named(fake, b["id"], name)) == 1 for name in existing)
    settings = tune.Settings.load(clone)
    assert settings.get("push_main") and settings.get("project_name") == "kankan-e2e"
    assert settings.get("worktree_root") == str(tmp_path / "worktrees") and settings.get("poll_seconds") == 10
    assert settings.get("doc_globs") == ["*.md", "docs/**", "user.txt"]
    assert cfg.integration_branch == "kankan-agents"


def test_bind_takes_over_foreign_registry(board, tmp_path, virtual_time):
    fake, b, creds = board
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(
        f"Test board {MARKER}.", {"registry-id": "abc", "host": "elsewhere", "clone": "/x", "board-version": "2"})
    said = []
    clone, _ = es.make_repos(tmp_path)
    cfg = es.bind(clone, tmp_path, b["url"], creds, said.append)
    desc = fake.state["boards"][b["id"]]["desc"]
    assert MARKER in desc and registry_block(desc)["registry-id"] == cfg.registry_id
    assert any("elsewhere:/x" in s for s in said)


def test_blocking_cards(board):
    fake, b, _ = board
    desc_before = fake.state["boards"][b["id"]]["desc"]
    lists = [fake.add_list(b["id"], name) for name in ("Analysis", "Done", "Review", "Implementation")]
    expected = {fake.add_card(lst["id"], "x")["id"] for lst in lists}
    fake.add_card(fake.add_list(b["id"], "Ideas")["id"], "y")
    assert {c.id for c in es.blocking_cards(client(fake), b["id"])} == expected
    assert fake.state["boards"][b["id"]]["desc"] == desc_before


def test_create_cards_order_and_names(board, tmp_path, virtual_time, monkeypatch):
    fake, b, creds = board
    clone, _ = es.make_repos(tmp_path)
    cfg = es.bind(clone, tmp_path, b["url"], creds, lambda s: None)
    project = Project.open(clone)
    c = client(fake)
    create = c.create_card
    scenario = es.scenario()
    expected_labels = {"qa": cfg.labels["question"], "attach": cfg.labels["hold"]}
    labels_by_name = {f"ke-1-abc {card.title}": expected_labels[card.interactive]
                      for card in scenario if card.interactive in expected_labels}

    def observe_creation(*args, **kwargs):
        card = create(*args, **kwargs)
        if card.name in labels_by_name and card.list_id == cfg.lists["analysis"]:
            assert labels_by_name[card.name] in card.label_ids, "card eligible before its label"
        return card

    # The dispatcher may route a labeled question immediately after its move. Its lock must cover the reread too.
    import fcntl
    move = c.move_card

    def observe_move(*args, **kwargs):
        with (project.paths.kankan_dir / "project.lock").open("a") as lock:
            with pytest.raises(BlockingIOError):
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return move(*args, **kwargs)

    monkeypatch.setattr(c, "create_card", observe_creation)
    monkeypatch.setattr(c, "move_card", observe_move)
    cards = es.create_cards(c, project, "ke-1-abc", scenario)
    assert list(cards) == ["hello", "word", "name", "ask", "hold", "attach", "instr", "instr2", "qa"]
    assert cards["hello"].name == "ke-1-abc Say hello" and "greetings.txt" in cards["hello"].desc
    order = sorted((c for c in fake.state["cards"].values() if c["idList"] == cfg.lists["analysis"]), key=lambda c: c["pos"])
    assert [c["id"] for c in order] == [c.id for c in cards.values()]
    assert cfg.labels["question"] in fake.state["cards"][cards["qa"].id]["idLabels"]
    assert cfg.labels["hold"] in fake.state["cards"][cards["attach"].id]["idLabels"]


def test_teardown_board(board):
    fake, b, _ = board
    lst = fake.add_list(b["id"], "Backlog")
    label = fake.add_label(b["id"], "HOLD")
    mine, other = fake.add_card(lst["id"], "ke-1 a"), fake.add_card(lst["id"], "ke-2 b")
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(f"Keep me {MARKER}.", {"registry-id": "mine"})
    actions = es.teardown_board(client(fake), b["id"], [mine["id"]], "mine")
    assert mine["id"] not in fake.state["cards"] and other["id"] in fake.state["cards"]
    desc = fake.state["boards"][b["id"]]["desc"]
    assert registry_block(desc) is None and "Keep me" in desc and MARKER in desc
    assert lst["id"] in fake.state["lists"] and label["id"] in fake.state["labels"] and actions
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(f"Keep me {MARKER}.", {"registry-id": "theirs"})
    es.teardown_board(client(fake), b["id"], [], "mine")
    assert registry_block(fake.state["boards"][b["id"]]["desc"])["registry-id"] == "theirs"


def test_cleanup_board(board):
    fake, b, _ = board
    lst = fake.add_list(b["id"], "Backlog")
    kt_list = fake.add_list(b["id"], "kt-1 A")
    kt_archived = fake.add_list(b["id"], "kt-2 B", closed=True)
    kt_used, kt_used_archived = fake.add_list(b["id"], "kt-3 C"), fake.add_list(b["id"], "kt-4 D", closed=True)
    other_work = fake.add_card(kt_used["id"], "real work in a kt- list")
    archived_work = fake.add_card(kt_used_archived["id"], "archived work")
    fake.state["cards"][archived_work["id"]]["closed"] = True
    boards = set(fake.state["boards"])
    ke, kt, keep = (fake.add_card(lst["id"], n) for n in ("ke-1 a", "kt-1 b", "real work"))
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(f"{MARKER}", {"registry-id": "any"})
    assert not es.cleanup_board(client(fake), b).errors
    assert ke["id"] not in fake.state["cards"] and kt["id"] not in fake.state["cards"]
    assert keep["id"] in fake.state["cards"]
    # Trello cannot delete a list: open and archived kt- lists leave through a purge board, which is deleted.
    assert kt_list["id"] not in fake.state["lists"] and kt_archived["id"] not in fake.state["lists"]
    assert lst["id"] in fake.state["lists"] and set(fake.state["boards"]) == boards
    # A kt- list holding a card that is not a test leftover, open or archived, stays with its card.
    assert kt_used["id"] in fake.state["lists"] and kt_used_archived["id"] in fake.state["lists"]
    assert other_work["id"] in fake.state["cards"] and archived_work["id"] in fake.state["cards"]
    desc = fake.state["boards"][b["id"]]["desc"]
    assert registry_block(desc) is None and MARKER in desc


# ---------------------------------------------------------------- final verification (Task 3)

@pytest.fixture
def run(git_repo, fake_trello, monkeypatch, tmp_path):
    """The live runner's postconditions, on a real integration merge and a local bare remote."""
    from tests.agent_helpers import Agents, configure
    from tests.helpers import bind_project
    origin = tmp_path / "origin.git"
    git(tmp_path, "init", "-q", "--bare", str(origin))
    git(git_repo, "remote", "add", "origin", str(origin))
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, push_main=True)
    configure(project, monkeypatch)
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = fake_trello.add_card(project.cfg.lists["integration"], "Word")
        agent = agents.activate(card, "integration")
        agent.commit("words.txt", "apple\n", "Add word")
        agent.ok("task")
        agent.ok("sync")
        tested = git(agent.worktree, "rev-parse", "HEAD")
        agent.ok("integrate", "--tested", tested)
        agent.ok("done")
        c = client(fake_trello)
        yield project, fake_trello, c, {"word": c.card(card["id"])}, origin, {"main": git(git_repo, "rev-parse", "main")}
    finally:
        agents.release_all()


def test_verify_run_passes_on_consistent_run(run):
    project, fake, c, cards, origin, refs = run
    assert es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs) == []


def test_verify_run_reports_missing_merge(run):
    project, fake, c, cards, origin, refs = run
    ghost = fake.add_card(project.cfg.lists["done"], "ke-1 ghost")
    cards = {**cards, "word2": c.card(ghost["id"])}
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    assert any("ghost" in p and "merge" in p for p in problems), problems


@pytest.mark.parametrize("doc_globs,trailer,valid", [
    ("*.md", "skipped-all", False),
    ("*.md", "docs-only", False),
    ("*.md", "second", True),
    ("*.txt", "docs-only", True),
    ("*.txt", "skipped-full-suite", False),
    ("*.txt", "no-changes", False),  # the merge changes a file
])
def test_verify_run_checks_tested_trailer_against_policy(run, doc_globs, trailer, valid):
    project, fake, c, cards, origin, refs = run
    repo, branch = project.paths.repo, project.cfg.integration_branch
    tune.write_value(repo / tune.TUNE_DIR / tune.LOCAL_FILE, "doc_globs", doc_globs)
    second = git(repo, "rev-parse", f"{branch}^2")
    tested = second if trailer == "second" else trailer
    message = f"Merge word\n\nKankan-Card: {cards['word'].short}\nKankan-Tested: {tested}"
    merge = git(repo, "commit-tree", f"{branch}^{{tree}}", "-p", f"{branch}^1", "-p", second, "-m", message)
    git(repo, "update-ref", f"refs/heads/{branch}", merge)
    git(repo, "push", "--force", "origin", branch)
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    if valid:
        assert problems == []
    else:
        assert any("Kankan-Tested" in problem for problem in problems), problems


@pytest.mark.parametrize("trailer,valid", [("no-changes", True), ("second", False), ("skipped-all", False)])
def test_verify_run_accepts_no_changes_on_a_merge_that_changes_no_file(run, trailer, valid):
    project, fake, c, cards, origin, refs = run
    repo, branch = project.paths.repo, project.cfg.integration_branch
    tree = f"{branch}^{{tree}}"
    # the card's merge loses its trailer, and a second merge of the card brings only an empty commit
    plain = git(repo, "commit-tree", tree, "-p", f"{branch}^1", "-p", f"{branch}^2", "-m", "Merge word")
    empty = git(repo, "commit-tree", tree, "-p", plain, "-m", "Nothing new to merge")
    tested = empty if trailer == "second" else trailer
    message = f"Merge word\n\nKankan-Card: {cards['word'].short}\nKankan-Tested: {tested}"
    merge = git(repo, "commit-tree", tree, "-p", plain, "-p", empty, "-m", message)
    git(repo, "update-ref", f"refs/heads/{branch}", merge)
    git(repo, "push", "--force", "origin", branch)
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    if valid:
        assert problems == []
    else:
        assert any("Kankan-Tested" in problem for problem in problems), problems


@pytest.mark.parametrize("trailer,valid", [("second", True), ("no-changes", False)])
def test_verify_run_counts_an_empty_subtree_as_a_change(run, trailer, valid):
    """Review 2: a merge that only adds an empty subtree lists no path but changes the tree: its trailer is the tested
    commit, never `no-changes`."""
    project, fake, c, cards, origin, refs = run
    repo, branch = project.paths.repo, project.cfg.integration_branch
    tree = f"{branch}^{{tree}}"
    plain = git(repo, "commit-tree", tree, "-p", f"{branch}^1", "-p", f"{branch}^2", "-m", "Merge word")
    empty = subprocess.run(["git", "-C", str(repo), "mktree"], input="", check=True, capture_output=True,
                           text=True).stdout.strip()
    listing = git(repo, "ls-tree", plain) + f"\n040000 tree {empty}\tempty\n"
    subtree = subprocess.run(["git", "-C", str(repo), "mktree"], input=listing, check=True, capture_output=True,
                             text=True).stdout.strip()
    second = git(repo, "commit-tree", subtree, "-p", plain, "-m", "Add an empty subtree")
    tested = second if trailer == "second" else trailer
    message = f"Merge word\n\nKankan-Card: {cards['word'].short}\nKankan-Tested: {tested}"
    merge = git(repo, "commit-tree", subtree, "-p", plain, "-p", second, "-m", message)
    git(repo, "update-ref", f"refs/heads/{branch}", merge)
    git(repo, "push", "--force", "origin", branch)
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    if valid:
        assert problems == []
    else:
        assert any("Kankan-Tested" in problem for problem in problems), problems


def test_verify_run_reports_origin_behind(run):
    project, fake, c, cards, origin, refs = run
    git(origin, "update-ref", "refs/heads/kankan-agents", refs["main"])
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    assert any("origin" in p for p in problems), problems


def test_verify_run_reports_moved_user_branch(run):
    project, fake, c, cards, origin, refs = run
    git(project.paths.repo, "commit", "--allow-empty", "-qm", "User work")
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    assert any("main moved" in p for p in problems), problems


def test_verify_run_ask_without_answer_fails(run):
    project, fake, c, cards, origin, refs = run
    problems = es.verify_run(project, c, cards, origin, ask_ran=True, hold_ran=False, user_refs=refs)
    assert any("answer" in p for p in problems), problems


def test_verify_run_attachment_dir_left(run):
    from kankan import attachments
    project, fake, c, cards, origin, refs = run
    attachments.card_dir(project.paths, cards["word"].short).mkdir(parents=True)
    cards = {"attach": cards["word"]}
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs,
                             attach_sha256="ab" * 32)
    assert any("attachment directory" in p for p in problems), problems


def test_verify_run_reports_a_left_conversation_directory(run):
    project, fake, c, cards, origin, refs = run
    assert es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs, qa_line=None) == []
    (project.paths.kankan_dir / "conversations" / "abc123").mkdir(parents=True)
    problems = es.verify_run(project, c, cards, origin, ask_ran=False, hold_ran=False, user_refs=refs)
    assert any("conversation directories left: abc123" in p for p in problems), problems


def test_user_answers_filters_member_and_marker(fake_trello):
    board_ = fake_trello.add_board("b")
    lst = fake_trello.add_list(board_["id"], "Backlog")
    card = fake_trello.add_card(lst["id"], "c")
    other = fake_trello.add_member("someone")
    fake_trello.user_comment(card["id"], "kankan: question\n\n`kankan:op1`", fake_trello.me["id"])
    fake_trello.user_comment(card["id"], "red", fake_trello.me["id"])  # kankan's own account: never an answer
    fake_trello.user_comment(card["id"], "blue", other["id"])
    fake_trello.user_comment(card["id"], "green")
    assert es.user_answers(client(fake_trello), card["id"], fake_trello.me["id"]) == ["blue", "green"]


def test_runner_prerequisites_missing_config(monkeypatch, isolated_home, capsys):
    from tests.live import agents_e2e
    monkeypatch.setenv("KANKAN_REAL_HOME", str(isolated_home))
    monkeypatch.delenv("KANKAN_TEST_BOARD_URL", raising=False)
    monkeypatch.delenv("KANKAN_TEST_CREDENTIALS", raising=False)
    assert agents_e2e.main([]) == 2
    assert "no test board configured" in capsys.readouterr().out


def test_ask_check_ignores_blank_answers():
    """M9: an empty comment is not an answer."""
    path, check, _ = es.EXPECTED_FILES["ask"]
    assert not check("red\n", {"answers": ["", "   "]})
    assert check("red\n", {"answers": ["", "Red"]})


def test_teardown_board_by_clone_path(board):
    """I3: before the configuration exists, the registry block is removed only if it names this run's clone."""
    fake, b, _ = board
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(f"{MARKER}", {"registry-id": "x", "path": "/run/clone"})
    es.teardown_board(client(fake), b["id"], [], None, clone_path="/other")
    assert registry_block(fake.state["boards"][b["id"]]["desc"])
    es.teardown_board(client(fake), b["id"], [], None, clone_path="/run/clone")
    assert registry_block(fake.state["boards"][b["id"]]["desc"]) is None


def test_runner_failure_after_bind_tears_down(board, tmp_path, monkeypatch, capsys, virtual_time):
    """I3: a manual project check after bind still removes the run's registry block."""
    from tests.live import agents_e2e
    from kankan import doctor as doctor_mod
    fake, b, creds = board
    monkeypatch.setattr(agents_e2e, "prerequisites", lambda: (b["url"], KEY, TOKEN, creds))
    monkeypatch.setattr(agents_e2e, "_tmux", lambda: type("T", (), {"sessions": lambda self: []})())
    real_client = TrelloClient

    def fake_client(key, token, **kw):
        return real_client(key, token, base_url=fake.url, timeout=0.5)
    monkeypatch.setattr(agents_e2e, "TrelloClient", fake_client)
    monkeypatch.setattr(doctor_mod, "run", lambda *a, **k: [doctor_mod.Check("hook", doctor_mod.MANUAL, "x", "y")])
    assert agents_e2e.main(["--base", str(tmp_path)]) == 2
    assert registry_block(fake.state["boards"][b["id"]]["desc"]) is None
    assert "run directory kept" in capsys.readouterr().out


def test_kept_run_cleanup_removes_its_merge_request(board, tmp_path, monkeypatch):
    from kankan import agents_up, doctor, prefix
    from tests.live import agents_e2e
    fake, b, creds = board
    tmux = type("Tmux", (), {"sessions": lambda self: []})()
    monkeypatch.setattr(agents_e2e, "prerequisites", lambda: (b["url"], KEY, TOKEN, creds))
    monkeypatch.setattr(agents_e2e, "_tmux", lambda: tmux)
    monkeypatch.setattr(agents_e2e, "TrelloClient", lambda key, token: client(fake))
    monkeypatch.setattr(doctor, "run", lambda *args, **kwargs: [])
    monkeypatch.setattr(agents_up, "up", lambda *args, **kwargs: None)
    args = agents_e2e._parser().parse_args(["--base", str(tmp_path), "--keep", "--no-settings", "--timeout", "0"])
    assert agents_e2e._main(args, {}) == 1
    merge = next(c for c in fake.state["cards"].values() if "kankan-merge-request-op:" in c["desc"])
    other = fake.add_card(merge["idList"], merge["name"], desc="A user's merge request.")
    owned = next(c for c in fake.state["cards"].values() if c["name"].startswith("ke-"))
    owned["name"] = prefix.PREFIXES["working"] + owned["name"]
    assert agents_e2e._main(agents_e2e._parser().parse_args(["--base", str(tmp_path), "--clean-only"]), {}) == 0
    assert merge["id"] not in fake.state["cards"] and owned["id"] not in fake.state["cards"]
    assert other["id"] in fake.state["cards"]


def test_clean_leftovers(board, tmp_path):
    """--clean kills leftover sessions, cleans the board and removes old run directories only."""
    from tests.live import agents_e2e
    fake, b, _ = board
    lst = fake.add_list(b["id"], "Backlog")
    leftover = fake.add_card(lst["id"], "ke-1 old")
    fake.state["boards"][b["id"]]["desc"] = write_registry_block(f"{MARKER}", {"registry-id": "old"})
    (tmp_path / "kankan-e2e-ke-1-abc").mkdir()
    (tmp_path / "unrelated").mkdir()

    class StubTmux:
        def __init__(self):
            self.names = ["kk-kankan-e2e-review-codex-1", "ai-other-claude-1"]

        def sessions(self):
            return list(self.names)

        def kill_session(self, name):
            self.names.remove(name)
    tmux = StubTmux()
    result = agents_e2e.clean_leftovers(tmux, client(fake), b, tmp_path)
    assert not result.errors
    assert tmux.names == ["ai-other-claude-1"]
    assert leftover["id"] not in fake.state["cards"] and registry_block(fake.state["boards"][b["id"]]["desc"]) is None
    assert not (tmp_path / "kankan-e2e-ke-1-abc").exists() and (tmp_path / "unrelated").exists()
    assert any("killed" in a for a in result.completed)



def test_kankan_link_created_and_removed(isolated_home, tmp_path, monkeypatch):
    """The runner puts this checkout's kankan on the login PATH (~/.local/bin) for the run and removes its own link."""
    import sys
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "kankan").write_text("#!/bin/sh\n")
    monkeypatch.setattr(sys, "executable", str(venv_bin / "python"))
    link = isolated_home / ".local" / "bin" / "kankan"
    created = es.ensure_kankan_link()
    assert created == link and os.readlink(link) == str(venv_bin / "kankan")
    assert es.ensure_kankan_link() is None  # already there: not ours to remove later
    es.remove_kankan_link(created)
    assert not link.exists() and not link.is_symlink()


def test_kankan_link_refuses_another_installation(isolated_home, tmp_path, monkeypatch):
    import sys
    venv_bin = tmp_path / "venv" / "bin"
    venv_bin.mkdir(parents=True)
    (venv_bin / "kankan").write_text("#!/bin/sh\n")
    monkeypatch.setattr(sys, "executable", str(venv_bin / "python"))
    link = isolated_home / ".local" / "bin" / "kankan"
    link.parent.mkdir(parents=True)
    link.write_text("#!/bin/sh\n# a pipx copy\n")
    with pytest.raises(es.LinkError) as exc:
        es.ensure_kankan_link()
    assert str(link) in str(exc.value)
    es.remove_kankan_link(link)  # never removes something that is not our link
    assert link.exists()


# ---------------------------------------------------------------- attachments and board settings

def test_attach_card_starts_on_hold(board, tmp_path, virtual_time):
    fake, b, creds = board
    clone, _ = es.make_repos(tmp_path)
    cfg = es.bind(clone, tmp_path, b["url"], creds, lambda text: None)
    cards = es.create_cards(client(fake), Project.open(clone), "ke-1", es.scenario(ask=False, hold=False))
    assert cfg.labels["hold"] in fake.state["cards"][cards["attach"].id]["idLabels"]
    assert cfg.labels["hold"] not in fake.state["cards"][cards["hello"].id]["idLabels"]


def test_user_upload_and_sha256(fake_trello):
    import hashlib
    b = fake_trello.add_board("b")
    card = fake_trello.add_card(fake_trello.add_list(b["id"], "Backlog")["id"], "c")
    person = fake_trello.add_member("person")
    c = client(fake_trello)
    fake_trello.upload(card["id"], "mine.txt", b"bot\n", member_id=fake_trello.me["id"])  # kankan's own upload is not a task input
    fake_trello.add_attachment(card["id"], "https://example.com/x", member_id=person["id"])
    assert es.user_upload(c, card["id"], fake_trello.me["id"]) is None
    fake_trello.upload(card["id"], "theirs.txt", b"from a person\n", "text/plain", member_id=person["id"])
    upload = es.user_upload(c, card["id"], fake_trello.me["id"])
    assert upload.file_name == "theirs.txt"
    assert es.attachment_sha256(c, card["id"], upload, 1024) == hashlib.sha256(b"from a person\n").hexdigest()


def test_attach_expected_file():
    path, check, _ = es.EXPECTED_FILES["attach"]
    assert path == "hashes.txt"
    assert check("ab" * 32 + "\n", {"sha256": "ab" * 32})
    assert not check("ab" * 32 + "  theirs.txt\n", {"sha256": "ab" * 32})
    assert not check("\n", {"sha256": ""})


def _qa_comment(fake, card_id, kind, conversation, turn, index, text):
    return fake._comment(card_id, f"{text}\n\n`kankan:{kind}-{conversation}-{turn}-{index}`", fake.me["id"])


def test_qa_turns_counts_answered_turns_and_handoffs(fake_trello):
    b = fake_trello.add_board("b")
    card = fake_trello.add_card(fake_trello.add_list(b["id"], "Q&A")["id"], "q")
    c = client(fake_trello)
    assert es.qa_turns(c, card["id"], fake_trello.me["id"]) == {"qa": 0, "qh": 0}
    _qa_comment(fake_trello, card["id"], "qa", "a" * 16, "b" * 16, 1, "1/2 first part")
    _qa_comment(fake_trello, card["id"], "qa", "a" * 16, "b" * 16, 2, "2/2 second part")
    _qa_comment(fake_trello, card["id"], "qa", "a" * 16, "c" * 16, 1, "another answer")
    fake_trello.user_comment(card["id"], "`kankan:qa-" + "a" * 16 + "-" + "d" * 16 + "-1` typed by a person")
    assert es.qa_turns(c, card["id"], fake_trello.me["id"]) == {"qa": 2, "qh": 0}
    _qa_comment(fake_trello, card["id"], "qh", "a" * 16, "e" * 16, 1, "the summary")
    assert es.qa_turns(c, card["id"], fake_trello.me["id"]) == {"qa": 2, "qh": 1}


def test_qa_expected_file():
    path, check, _ = es.EXPECTED_FILES["qa"]
    assert path == "qa.txt"
    assert check("blue sky\n", {"qa_line": "blue sky"})
    assert not check("blue sky\nmore\n", {"qa_line": "blue sky"})
    assert not check("\n", {"qa_line": ""})


def _card_in(list_id):
    from kankan.trello import Card
    return Card("id-" + list_id, "s", "b", "n", "", "u", list_id, 1.0, [], [], False, "")


def test_not_done_and_stray_cards():
    from types import SimpleNamespace
    cfg = SimpleNamespace(lists={"analysis": "B", "done": "D", "impl": "Q", "kankan": "K"})
    names = {"B": "Backlog", "D": "Done", "Q": "Q&A", "X": "archive"}
    cards = {k: _card_in("B") for k in ("hello", "qa", "ask", "gone")}
    state = {"hello": _card_in("D"), "qa": _card_in("X"), "ask": _card_in("Q")}
    assert es.not_done(cfg, cards, state, names) == ["qa (archive)", "ask (Q&A)", "gone (archived or deleted)"]
    assert es.stray_cards(cfg, cards, state, names) == {"qa": "in list 'archive', outside the workflow",
                                                        "gone": "archived or deleted"}


def test_instructions_card_and_check():
    from kankan.cardsections import for_instance, parse
    card = next(c for c in es.scenario() if c.key == "instr")
    parsed = parse(card.desc, ["claude", "codex"], [])
    assert parsed.valid and "never push `main`" in parsed.spec and "agent:" not in parsed.spec
    assert "advisor" in for_instance(parsed, "review", "claude-opus55-medium") and "advisor" not in for_instance(parsed, "review", "codex-gpt61sol-high")
    assert for_instance(parsed, "impl", "claude-opus55-medium") is None
    good = [("review-claude-1", "card-instructions: claude review, advisor consulted"), ("review-claude-1", "no teleport tool here")]
    assert es.instruction_problems(good, "review-claude-1") == []
    assert es.instruction_problems(good, None)  # never reviewed
    assert es.instruction_problems([("review-claude-1", "card-instructions: claude review"), ("review-claude-1", "teleport")], "review-claude-1")
    assert es.instruction_problems(good + [("review-codex-1", "card-instructions: codex review")], "review-claude-1")  # not the reviewer
    assert es.instruction_problems([("review-codex-1", "card-instructions: codex review")], "review-codex-1")  # no teleport note
    assert es.instruction_problems([("review-codex-1", "card-instructions: codex review"), ("review-codex-1", "teleport: no")], "review-codex-1") == []
    events = [{"event": "activated", "card": "c", "phase": "impl", "instance": "review-claude-1"},
              {"event": "activated", "card": "c", "phase": "review", "instance": "review-codex-1"}]
    assert es.reviewer_instance(events, "c") == "review-codex-1" and es.reviewer_instance(events, "d") is None


def make_abandoned(client, board_id, *, desc=None):
    return client._ok("POST", "/1/boards", body={
        "name": es.PURGE_BOARD_NAME, "defaultLists": False,
        "desc": f"{es.PURGE_SOURCE_MARKER} {board_id}" if desc is None else desc,
    }, retry=False)


def test_fixture_teardown_recovers_lost_creates_and_preserves_foreign_cards(board):
    fake, source, _ = board
    run = "kt-123-abcdef"
    owned = fake.add_list(source["id"], f"{run} archived", closed=True)
    lost = fake.add_card(owned["id"], f"{run} lost response")
    lost["closed"] = True
    occupied = fake.add_list(source["id"], f"{run} occupied")
    foreign = fake.add_card(occupied["id"], "kt-123-fedcba other run")
    foreign["closed"] = True
    other = fake.add_list(source["id"], f"{run}0 other")
    result = es.teardown_lists(client(fake), source, run, {"lists": [occupied["id"]], "cards": [], "labels": []})
    assert not result.errors
    assert result.preserved and foreign["id"] in result.preserved[0]
    assert set(fake.state["lists"]) == {occupied["id"], other["id"]}
    assert set(fake.state["cards"]) == {foreign["id"]}
    assert list(fake.state["boards"]) == [source["id"]]


@pytest.mark.parametrize("damage", [
    "missing", "name", "status", "board_omission", "off_source", "bad_candidate", "unneeded_fields",
])
def test_fixture_preserves_list_when_card_inventories_disagree(board, monkeypatch, damage):
    fake, source, _ = board
    run = "kt-123-abcdef"
    occupied = fake.add_list(source["id"], f"{run} occupied")
    independent = fake.add_list(source["id"], f"{run} empty")
    unrelated = fake.add_card(occupied["id"], "Unrelated work")
    other_list = fake.add_list(source["id"], "Backlog")
    other_card = fake.add_card(other_list["id"], "Another fixture's work")
    route = fake.route

    def conflicting(method, path, params):
        if damage == "off_source" and method == "GET" and path == f"/1/lists/{occupied['id']}":
            return 404, "list not found"
        status, payload = route(method, path, params)
        if method == "GET" and path == f"/1/lists/{occupied['id']}/cards":
            row, = payload
            payload = {
                "missing": [],
                "name": [dict(row, name=f"{run} apparently owned")],
                "status": [dict(row, closed=True)],
            }.get(damage, [row])
        if method == "GET" and path == f"/1/boards/{source['id']}" and params.get("cards") == "open":
            if damage == "board_omission":
                payload["cards"] = [row for row in payload["cards"] if row["id"] != unrelated["id"]]
            elif damage == "off_source":
                payload["lists"] = [row for row in payload["lists"] if row["id"] != occupied["id"]]
            elif damage == "bad_candidate":
                payload["cards"] = [dict(row, name=None) if row["id"] == unrelated["id"] else row
                                    for row in payload["cards"]]
            elif damage == "unneeded_fields":
                payload["cards"] = [dict(row, name=None, closed=None) if row["id"] == other_card["id"]
                                    else dict(row, desc=None) for row in payload["cards"]]
        return status, payload

    monkeypatch.setattr(fake, "route", conflicting)
    result = es.teardown_lists(client(fake), source, run, {"lists": [occupied["id"]], "cards": [], "labels": []})
    if damage == "unneeded_fields":
        assert not result.errors
        assert result.preserved == [f"kept list {occupied['id']}: it holds unrelated card {unrelated['id']}"]
    elif damage == "bad_candidate":
        assert result.errors == [f"invalid or conflicting open card inventory on list {occupied['id']}"]
    else:
        assert result.errors == [f"card inventories disagree on list {occupied['id']}"]
    assert not any("off the source" in line for line in result.completed)
    assert fake.state["lists"][occupied["id"]]["idBoard"] == source["id"]
    assert fake.state["cards"][unrelated["id"]]["idList"] == occupied["id"]
    assert ("DELETE", f"/1/cards/{unrelated['id']}") not in fake.requests
    assert ("PUT", f"/1/lists/{occupied['id']}/idBoard") not in fake.requests
    assert independent["id"] not in fake.state["lists"]
    assert list(fake.state["boards"]) == [source["id"]]


def test_recovery_frees_capacity_and_preserves_unverified_boards(board):
    fake, source, _ = board
    api = client(fake)
    abandoned = make_abandoned(api, source["id"])
    moved = fake.add_list(abandoned["id"], "kt-old moved", closed=True)
    eligible = fake.add_list(source["id"], "kt-old archived", closed=True)
    card = fake.add_card(eligible["id"], "kt-old archived card")
    card["closed"] = True
    legacy = make_abandoned(api, source["id"], desc="legacy")
    cross = make_abandoned(api, legacy["id"])
    foreign = fake.add_board(es.PURGE_BOARD_NAME, f"{es.PURGE_SOURCE_MARKER} {source['id']}")
    fake.workspace_board_limit = 3
    fake.board_list_limit = 1

    result = es.cleanup_board(api, source)
    assert not result.errors
    assert len(result.preserved) == 3
    assert set(fake.state["boards"]) == {source["id"], legacy["id"], cross["id"], foreign["id"]}
    assert moved["id"] not in fake.state["lists"] and eligible["id"] not in fake.state["lists"]
    assert api.create_list(source["id"], "available capacity")
    assert not es.cleanup_board(api, source).errors


@pytest.mark.parametrize("operation", ["create", "move", "delete"])
def test_purge_write_failure_can_be_recovered(board, operation):
    fake, source, _ = board
    api = client(fake)
    lst = fake.add_list(source["id"], "kt-old list")
    routes = {
        "create": ("POST", r"^/1/boards$"),
        "move": ("PUT", f"/1/lists/{lst['id']}/idBoard"),
        "delete": ("DELETE", r"^/1/boards/"),
    }
    method, route = routes[operation]
    fake.inject(method, route, "403")
    result = es.cleanup_board(api, source)
    assert any("HTTP 403" in error for error in result.errors)
    assert lst["id"] in fake.state["lists"]
    assert (fake.state["lists"][lst["id"]]["idBoard"] != source["id"]) == (operation == "delete")
    assert not es.cleanup_board(api, source).errors
    assert list(fake.state["boards"]) == [source["id"]]
    assert lst["id"] not in fake.state["lists"]


def test_purge_applied_writes_with_lost_replies(board):
    fake, source, _ = board
    api = client(fake)
    api.max_retries = 0  # exercise the confirming read after the move retry budget is exhausted
    lst = fake.add_list(source["id"], "kt-late list")
    fake.inject("POST", r"^/1/boards$", "late_success")
    first = es.CleanupResult()
    es.purge_lists(api, source, [lst["id"]], first)
    assert first.errors and len(fake.state["boards"]) == 2
    assert fake.state["lists"][lst["id"]]["idBoard"] == source["id"]
    fake.inject("PUT", f"/1/lists/{lst['id']}/idBoard", "late_success")
    assert not es.cleanup_board(api, source).errors
    assert list(fake.state["boards"]) == [source["id"]]
    assert lst["id"] not in fake.state["lists"]


def test_overlapping_purges_use_separate_destinations(board, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    fake, source, _ = board
    first = fake.add_list(source["id"], "kt-first")
    second = fake.add_list(source["id"], "kt-second")
    gate = Barrier(2, timeout=5)
    move = es._move_list

    def pause_first(api, list_id, destination, result):
        outcome = move(api, list_id, destination, result)
        if list_id == first["id"]:
            gate.wait()
            gate.wait()
        return outcome

    monkeypatch.setattr(es, "_move_list", pause_first)
    one, two = es.CleanupResult(), es.CleanupResult()
    with ThreadPoolExecutor(max_workers=1) as pool:
        running = pool.submit(es.purge_lists, client(fake), source, [first["id"]], one)
        gate.wait()
        try:
            destination = fake.state["lists"][first["id"]]["idBoard"]
            es.purge_lists(client(fake), source, [second["id"]], two)
            assert destination in fake.state["boards"]
            assert second["id"] not in fake.state["lists"]
        finally:
            gate.wait()
        running.result()
    assert not one.errors and not two.errors
    assert list(fake.state["boards"]) == [source["id"]]
    assert not fake.state["lists"]


def test_purge_bounds_work_and_joins_moves_before_deleting(board, monkeypatch):
    from threading import Barrier, Lock

    fake, source, _ = board
    ids = [fake.add_list(source["id"], f"kt-{i}")["id"] for i in range(5)]
    pair = Barrier(2, timeout=5)
    lock = Lock()
    started = set()
    finished = set()
    move = es._move_list
    delete = es._delete_purge_board
    wait = es.wait

    def synchronized_move(api, list_id, destination, result):
        with lock:
            started.add(list_id)
        if list_id in ids[:2]:
            pair.wait()
        outcome = move(api, list_id, destination, result)
        with lock:
            finished.add(list_id)
        return outcome

    def wait_for_moves(pending, *, return_when):
        assert len(pending) <= 2
        return wait(pending, return_when=return_when)

    def delete_after_workers(api, destination, result):
        assert started == finished == set(ids)
        return delete(api, destination, result)

    monkeypatch.setattr(es, "PURGE_WORKERS", 2)
    monkeypatch.setattr(es, "_move_list", synchronized_move)
    monkeypatch.setattr(es, "wait", wait_for_moves)
    monkeypatch.setattr(es, "_delete_purge_board", delete_after_workers)
    api = client(fake)
    result = es.CleanupResult()
    before = fake.request_count
    es.purge_lists(api, source, [], result)
    assert fake.request_count == before
    es.purge_lists(api, source, ids, result)
    assert not result.errors
    assert set(fake.state["boards"]) == {source["id"]}
    assert not fake.state["lists"]


@pytest.mark.parametrize(("ambiguous", "entry_point"),
                         [(False, "purge"), (True, "purge"), (True, "maintenance"), (False, "verification_failure")])
def test_purge_interrupt_distinguishes_unsent_and_unconfirmed_moves(
    board, monkeypatch, capsys, ambiguous, entry_point
):
    from queue import Queue
    from threading import get_ident

    from kankan import clock, trello
    from tests.live import cleanup

    fake, source, _ = board
    ids = [fake.add_list(source["id"], f"kt-{i}")["id"] for i in range(3)]
    if ambiguous:
        fake.inject("PUT", r"/1/lists/[^/]+/idBoard", "late_success")
    waiting = Queue()
    caller = get_ident()
    scope_wait = trello.PurgeRequests.wait
    now = [0.0]
    monkeypatch.setattr(clock, "monotonic", lambda: now[0])
    monkeypatch.setattr(clock, "sleep", lambda delay: now.__setitem__(0, now[0] + delay))
    monkeypatch.setattr(trello, "_BUCKET", trello._RateBucket(limit=2))
    monkeypatch.setattr(es, "PURGE_WORKERS", 2)
    interruption = KeyboardInterrupt()

    def signal_wait(scope, delay, *, admitted):
        if get_ident() != caller:
            waiting.put(admitted)
        scope_wait(scope, delay, admitted=admitted)

    def interrupt_with_pending_workers(pending, *, return_when):
        # Creation and one move fill the bucket. A second move and, after an
        # ambiguous result, the confirming read are waiting for admission.
        assert waiting.get(timeout=5) is False
        if ambiguous:
            assert waiting.get(timeout=5) is False
        raise interruption

    monkeypatch.setattr(trello.PurgeRequests, "wait", signal_wait)
    monkeypatch.setattr(es, "wait", interrupt_with_pending_workers)
    api = client(fake)
    api.max_retries = 0
    result = es.CleanupResult()
    if entry_point == "maintenance":
        original_ok = api._ok

        def start_with_empty_bucket(method, path, *args, **kwargs):
            if (method, path) == ("POST", "/1/boards"):
                trello._BUCKET.times.clear()
            return original_ok(method, path, *args, **kwargs)

        monkeypatch.setattr(api, "_ok", start_with_empty_bucket)
        monkeypatch.setattr(cleanup, "live_config", lambda: (source["url"], KEY, TOKEN))
        monkeypatch.setattr(cleanup, "TrelloClient", lambda *args: api)
    if entry_point == "verification_failure":
        fake.inject("GET", r"/1/boards/[^/]+", "403")
    with pytest.raises(KeyboardInterrupt) as raised:
        if entry_point == "maintenance":
            cleanup.main()
        else:
            es.purge_lists(api, source, ids, result)
    assert raised.value is interruption
    assert sum(row["idBoard"] == source["id"] for row in fake.state["lists"].values()) == 2
    stderr = capsys.readouterr().err
    if ambiguous:
        destination, = set(fake.state["boards"]) - {source["id"]}
        moved, = [row["id"] for row in fake.state["lists"].values() if row["idBoard"] == destination]
        assert destination in stderr and moved in stderr and "python -m tests.live.cleanup" in stderr
        if entry_point == "purge":
            assert not result.errors
            assert result.preserved == [stderr.strip()]
    elif entry_point == "verification_failure":
        destination, = set(fake.state["boards"]) - {source["id"]}
        assert any(f"verify purge board {destination}" in error for error in result.errors)
        assert f"could not confirm deletion of purge board {destination}" in stderr
    else:
        assert not result.errors and not stderr
        assert set(fake.state["boards"]) == {source["id"]}
        assert any(line.startswith("permanently removed 1 lists") for line in result.completed)


@pytest.mark.parametrize(("method", "suffix", "deleted"), [
    ("GET", "/cards/closed", False),
    ("DELETE", "", False),
    ("DELETE", "", True),
])
def test_maintenance_reports_interruption_during_purge_finalization(
    board, monkeypatch, capsys, method, suffix, deleted
):
    from tests.live import cleanup

    fake, source, _ = board
    list_id = fake.add_list(source["id"], "kt-finalization")["id"]
    api = client(fake)
    request = api._request
    interruption = KeyboardInterrupt()
    interrupted_destinations = []
    requests_after_interruption = []

    def interrupt_finalization(verb, path, *args, **kwargs):
        if interrupted_destinations:
            requests_after_interruption.append((verb, path))
        destination = fake.state["lists"].get(list_id, {}).get("idBoard")
        if destination and destination != source["id"] and (verb, path) == (
            method, f"/1/boards/{destination}{suffix}"
        ):
            interrupted_destinations.append(destination)
            if deleted:
                assert request(verb, path, *args, **kwargs).status == 200
            raise interruption
        return request(verb, path, *args, **kwargs)

    monkeypatch.setattr(api, "_request", interrupt_finalization)
    monkeypatch.setattr(cleanup, "live_config", lambda: (source["url"], KEY, TOKEN))
    monkeypatch.setattr(cleanup, "TrelloClient", lambda *args: api)
    with pytest.raises(KeyboardInterrupt) as raised:
        cleanup.main()

    assert raised.value is interruption
    destination, = interrupted_destinations
    assert not requests_after_interruption
    assert (destination not in fake.state["boards"]) == deleted
    if not deleted:
        assert fake.state["lists"][list_id]["idBoard"] == destination
    stderr = capsys.readouterr().err
    assert f"could not confirm deletion of purge board {destination}" in stderr
    assert "python -m tests.live.cleanup" in stderr


@pytest.fixture
def live_fixture_pytester(pytester, monkeypatch):
    # Collect a marked test with the real autouse fixture without opting the offline suite into live Trello.
    monkeypatch.setenv("PYTHONPATH", str(ROOT))
    pytester.makeini("[pytest]\nmarkers = trello_live: live Trello requests\n")
    pytester.makeconftest("from tests.conftest import isolated_home, fake_trello")
    return pytester


def test_live_fixture_teardown_uses_request_window(live_fixture_pytester):
    pytester = live_fixture_pytester
    pytester.makepyfile("""
        import pytest
        from kankan import clock, trello
        from tests.test_e2e_support import board, _check_live_fixture_request_window

        @pytest.fixture
        def fake_live_board(board, monkeypatch):
            yield from _check_live_fixture_request_window(board, monkeypatch)

        def test_offline_uses_its_own_bucket(monkeypatch):
            monkeypatch.setattr(clock, "monotonic", lambda: 0.0)
            trello._BUCKET.take()

        @pytest.mark.trello_live
        def test_live_fixture(fake_live_board):
            pass
    """)
    pytester.runpytest_subprocess("-q", timeout=30).assert_outcomes(passed=2)


def _check_live_fixture_request_window(board, monkeypatch):
    from kankan import clock, trello
    from tests.live import conftest

    fake, source, _ = board
    run = "kt-123-abcdef"
    for i in range(50):
        fake.add_list(source["id"], f"{run} list {i}")
    now = [0.0]
    sent = []
    opener = trello._OPENER.open

    def advance(delay):
        now[0] += delay

    def record(*args, **kwargs):
        sent.append(now[0])
        return opener(*args, **kwargs)

    monkeypatch.setattr(clock, "monotonic", lambda: now[0])
    monkeypatch.setattr(clock, "sleep", advance)
    monkeypatch.setattr(trello.PurgeRequests, "wait", lambda scope, delay, *, admitted: advance(delay))
    monkeypatch.setattr(trello._OPENER, "open", record)
    monkeypatch.setattr(conftest, "TrelloClient", lambda *args: client(fake))
    # Serial stub traffic keeps the test clock deterministic across admission and transport.
    monkeypatch.setattr(es, "PURGE_WORKERS", 1)
    yield from conftest._live_board(source["shortLink"], KEY, TOKEN, run)
    assert not fake.state["lists"]
    assert len(sent) > 90
    assert sent[:90] == [0] * 90
    assert all(later - earlier >= 10 for earlier, later in zip(sent, sent[90:]))


def test_live_fixture_renders_interruption_under_default_capture(live_fixture_pytester):
    pytester = live_fixture_pytester
    pytester.makepyfile("""
        import pytest
        from pathlib import Path
        from tests.test_e2e_support import _interrupt_live_fixture

        @pytest.fixture
        def fake_live_board(monkeypatch):
            yield from _interrupt_live_fixture(monkeypatch, Path("purge-ids"))

        @pytest.mark.trello_live
        def test_live_fixture(fake_live_board):
            pass
    """)
    result = pytester.runpytest_subprocess("-q", timeout=30)
    assert result.ret == pytest.ExitCode.INTERRUPTED
    list_id, destination = (pytester.path / "purge-ids").read_text().splitlines()
    result.stdout.fnmatch_lines([
        f"*kept purge board {destination}; could not confirm moves for lists: {list_id}.*python -m tests.live.cleanup*",
        "*KeyboardInterrupt*",
    ])


def _interrupt_live_fixture(monkeypatch, ids_file):
    from tests.live import conftest

    with FakeTrello() as fake:
        source = fake.add_board("kankan test", f"Test board {MARKER}.")
        run = "kt-123-abcdef"
        list_id = fake.add_list(source["id"], f"{run} list")["id"]
        api = client(fake)
        api.max_retries = 0
        fake.inject("PUT", f"/1/lists/{list_id}/idBoard", "late_success")
        original_ok = api._ok

        def interrupt_confirmation(method, path, *args, **kwargs):
            if (method, path) == ("GET", f"/1/lists/{list_id}"):
                destination = fake.state["lists"][list_id]["idBoard"]
                assert destination != source["id"]
                ids_file.write_text(f"{list_id}\n{destination}\n")
                raise KeyboardInterrupt
            return original_ok(method, path, *args, **kwargs)

        monkeypatch.setattr(api, "_ok", interrupt_confirmation)
        monkeypatch.setattr(conftest, "TrelloClient", lambda *args: api)
        yield from conftest._live_board(source["shortLink"], KEY, TOKEN, run)


@pytest.mark.skipif(os.environ.get("KANKAN_TEST_PURGE_THROUGHPUT") != "1", reason="opt-in 80-second throughput check")
def test_purge_lists_throughput(monkeypatch):
    import io
    import json
    import time
    from threading import Lock
    from urllib.parse import urlparse

    from kankan import trello

    source = "a" * 24
    destination = "b" * 24
    ids = [f"{i:024x}" for i in range(720)]
    completed = []
    lock = Lock()
    first_move = []

    def open_request(request, timeout):
        path = urlparse(request.full_url).path
        if request.method == "PUT":
            list_id = path.split("/")[3]
            with lock:
                if not first_move:
                    first_move.append(time.monotonic())
            time.sleep(1.5)
            with lock:
                completed.append((list_id, time.monotonic()))
            payload = {"idBoard": destination}
        elif request.method == "POST":
            assert path == "/1/boards"
            payload = {"id": destination}
        elif path.endswith("/cards/closed"):
            payload = []
        else:
            assert path == f"/1/boards/{destination}"
            payload = {"id": destination, "cards": [],
                       "lists": [{"id": list_id, "name": "kt-list", "closed": True} for list_id, _ in completed]}
        response = io.BytesIO(json.dumps(payload).encode())
        response.status = 200
        response.headers = {}
        return response

    monkeypatch.setattr(trello, "_BUCKET", trello._RateBucket())
    monkeypatch.setattr(trello._OPENER, "open", open_request)
    result = es.CleanupResult()
    es.purge_lists(TrelloClient(KEY, TOKEN), {"id": source}, ids, result)
    assert not result.errors
    assert any(line.startswith("permanently removed 720 lists") for line in result.completed)
    start = first_move[0] + 10
    steady = sum(start <= at < start + 60 for _, at in completed)
    print(f"{steady} moves in 60 seconds after a 10-second warm-up")
    assert steady >= 480


def test_fixture_unreadable_or_full_list_is_kept(board, monkeypatch):
    fake, source, _ = board
    monkeypatch.setattr(es, "CARD_PAGE_LIMIT", 1)
    run = "kt-123-abcdef"
    full, unreadable, empty = [fake.add_list(source["id"], f"{run} {n}") for n in ("full", "unreadable", "empty")]
    fake.add_card(full["id"], "unrelated")
    fake.inject("GET", f"/1/lists/{unreadable['id']}/cards", "403")
    result = es.teardown_lists(client(fake), source, run, {"lists": [], "cards": [], "labels": []})
    assert len(result.errors) == 2
    assert set(fake.state["lists"]) == {full["id"], unreadable["id"]}
    assert empty["id"] not in fake.state["lists"]


def test_maintenance_arc_page_falls_back_to_list_reads(board, monkeypatch):
    fake, source, _ = board
    monkeypatch.setattr(es, "CARD_PAGE_LIMIT", 2)
    eligible = fake.add_list(source["id"], "kt-old source")
    other = fake.add_list(source["id"], "Backlog")
    for lst in (eligible, other):
        fake.add_card(lst["id"], "ke-old archived")["closed"] = True
    result = es.cleanup_board(client(fake), source)
    assert not result.errors
    assert not fake.state["cards"]
    assert set(fake.state["lists"]) == {other["id"]}


def test_maintenance_removes_known_cards_on_full_list_without_moving_it(board, monkeypatch):
    fake, source, _ = board
    monkeypatch.setattr(es, "CARD_PAGE_LIMIT", 2)
    full = fake.add_list(source["id"], "kt-full")
    other = fake.add_list(source["id"], "Backlog")
    open_card = fake.add_card(full["id"], "ke-old open")
    archived_card = fake.add_card(full["id"], "ke-old archived")
    archived_card["closed"] = True
    fake.add_card(other["id"], "Archived filler")["closed"] = True
    result = es.cleanup_board(client(fake), source)
    assert any("list card inventory reached the page limit" in error for error in result.errors)
    assert open_card["id"] not in fake.state["cards"]
    assert archived_card["id"] not in fake.state["cards"]
    assert ("PUT", f"/1/lists/{full['id']}/idBoard") not in fake.requests


@pytest.mark.parametrize("damage", ["missing", "name", "status", "location", "extra_open", "duplicate_location"])
def test_maintenance_preserves_lists_when_fallback_disagrees(board, monkeypatch, damage):
    fake, source, _ = board
    monkeypatch.setattr(es, "CARD_PAGE_LIMIT", 4)
    occupied = fake.add_list(source["id"], "kt-occupied", closed=True)
    second = fake.add_list(source["id"], "kt-second")
    eligible = fake.add_list(source["id"], "kt-independent")
    other = fake.add_list(source["id"], "Backlog")
    unrelated = fake.add_card(occupied["id"], "Archived work")
    unrelated["closed"] = True
    owned = fake.add_card(occupied["id"], "kt-owned archived")
    owned["closed"] = True
    for _ in range(2):
        fake.add_card(other["id"], "Archived filler")["closed"] = True
    extra = dict(unrelated, id=fake.new_id())
    route = fake.route

    def conflicting(method, path, params):
        status, rows = route(method, path, params)
        if method != "GET":
            return status, rows
        if path == f"/1/lists/{occupied['id']}/cards":
            row, kept = rows
            return status, {
                "missing": [kept],
                "name": [dict(row, name="kt-treated-as-test-data"), kept],
                "status": [dict(row, closed=False), kept],
                "location": [kept],
                "extra_open": [*rows, dict(extra, closed=False)],
                "duplicate_location": [*rows, extra],
            }[damage]
        if path == f"/1/lists/{second['id']}/cards":
            if damage == "location":
                rows = [dict(unrelated, idList=second["id"])]
            elif damage == "duplicate_location":
                rows = [dict(extra, idList=second["id"])]
        return status, rows

    monkeypatch.setattr(fake, "route", conflicting)
    result = es.cleanup_board(client(fake), source)
    assert f"card inventories disagree on list {occupied['id']}" in result.errors
    assert fake.state["lists"][occupied["id"]]["idBoard"] == source["id"]
    assert fake.state["cards"][unrelated["id"]]["idList"] == occupied["id"]
    assert owned["id"] in fake.state["cards"]
    assert ("DELETE", f"/1/cards/{owned['id']}") not in fake.requests
    assert ("PUT", f"/1/lists/{occupied['id']}/idBoard") not in fake.requests
    if damage in ("location", "duplicate_location"):
        assert f"card inventories disagree on list {second['id']}" in result.errors
        assert ("PUT", f"/1/lists/{second['id']}/idBoard") not in fake.requests
    else:
        assert second["id"] not in fake.state["lists"]
    assert eligible["id"] not in fake.state["lists"]


@pytest.mark.parametrize("state", ["archived", "occupied", "gone", "moved", "refused", "malformed"])
def test_fixture_confirms_recorded_lists_omitted_from_board_read(board, monkeypatch, state):
    fake, source, _ = board
    run = "kt-123-abcdef"
    owner = fake.add_board("Another board") if state == "moved" else source
    recorded = fake.add_list(owner["id"], "Renamed list", closed=True)
    independent = fake.add_list(source["id"], f"{run} empty")
    if state == "gone":
        del fake.state["lists"][recorded["id"]]
    if state == "occupied":
        fake.add_card(recorded["id"], "Unrelated work")["closed"] = True
    route = fake.route

    def missing(method, path, params):
        if method == "GET" and path == f"/1/lists/{recorded['id']}":
            if state == "refused":
                return 403, "read refused"
            if state == "malformed":
                return 200, {"idBoard": source["id"]}
        status, payload = route(method, path, params)
        if method == "GET" and path == f"/1/boards/{source['id']}" and params.get("lists"):
            payload["lists"] = [row for row in payload["lists"] if row["id"] != recorded["id"]]
        return status, payload

    monkeypatch.setattr(fake, "route", missing)
    result = es.teardown_lists(client(fake), source, run, {"lists": [recorded["id"]], "cards": [], "labels": []})
    assert bool(result.errors) == (state in ("refused", "malformed"))
    assert bool(result.preserved) == (state == "occupied")
    assert independent["id"] not in fake.state["lists"]
    assert ("GET", f"/1/lists/{recorded['id']}") in fake.requests
    if state in ("archived", "gone"):
        assert recorded["id"] not in fake.state["lists"]
    else:
        assert fake.state["lists"][recorded["id"]]["idBoard"] == owner["id"]
        assert ("PUT", f"/1/lists/{recorded['id']}/idBoard") not in fake.requests


@pytest.mark.parametrize("target", ["source", "destination"])
@pytest.mark.parametrize("damage", [
    "non_boolean_closed", "full_non_boolean_closed", "invalid_label",
    "duplicate_name", "duplicate_board", "duplicate_closed", "duplicate_labels",
])
def test_invalid_archived_inventory_preserves_cards_and_lists(board, monkeypatch, target, damage):
    fake, source, _ = board
    api = client(fake)
    owner = source if target == "source" else make_abandoned(api, source["id"])
    owned = fake.add_list(owner["id"], "kt-old")
    card = fake.add_card(owned["id"], "kt-old archived")
    card["closed"] = True
    route = fake.route
    if damage == "full_non_boolean_closed":
        monkeypatch.setattr(es, "CARD_PAGE_LIMIT", 1)

    def malformed(method, path, params):
        status, rows = route(method, path, params)
        if method == "GET" and path == f"/1/boards/{owner['id']}/cards/closed":
            row, = rows
            if damage in ("non_boolean_closed", "full_non_boolean_closed"):
                rows = [dict(row, closed="true")]
            elif damage == "invalid_label":
                rows = [dict(row, idLabels=[1])]
            else:
                change = {
                    "duplicate_name": {"name": "Unrelated work"},
                    "duplicate_board": {"idBoard": "f" * 24},
                    "duplicate_closed": {"closed": False},
                    "duplicate_labels": {"idLabels": ["f" * 24]},
                }[damage]
                rows = [dict(row, **change), row]
        return status, rows

    monkeypatch.setattr(fake, "route", malformed)
    result = es.cleanup_board(api, source)
    assert any("invalid archived card inventory" in error for error in result.errors)
    assert owner["id"] in fake.state["boards"]
    assert owned["id"] in fake.state["lists"] and card["id"] in fake.state["cards"]
    assert all(method != "DELETE" for method, _ in fake.requests)


def test_purge_maintenance_refuses_an_unmarked_source_and_active_lock(board, monkeypatch, tmp_path, capsys):
    from tests.live import cleanup

    fake, source, _ = board
    monkeypatch.setattr(cleanup, "live_config", lambda: (source["url"], KEY, TOKEN))
    monkeypatch.setattr(cleanup, "TrelloClient", lambda key, token: client(fake))
    monkeypatch.setattr(es, "_LOCK_DIR", tmp_path)
    with es.live_board_lock(source["shortLink"]):
        assert cleanup.main() == 1
    source["desc"] = "untagged"
    leftover = fake.add_list(source["id"], "kt-old")
    assert cleanup.main() == 3
    assert leftover["id"] in fake.state["lists"]
    source["desc"] = MARKER
    fake.inject("POST", r"^/1/boards$", "403")
    assert cleanup.main() == 1
    assert "cleanup incomplete" in capsys.readouterr().out


def test_purge_recovery_preserves_a_contaminated_destination(board):
    fake, source, _ = board
    api = client(fake)
    abandoned = make_abandoned(api, source["id"])
    lst = fake.add_list(abandoned["id"], "kt-old")
    unrelated = fake.add_card(lst["id"], "Archived work")
    unrelated["closed"] = True
    result = es.cleanup_board(api, source)
    assert result.errors and result.preserved
    assert abandoned["id"] in fake.state["boards"]
    assert unrelated["id"] in fake.state["cards"]


def test_malformed_list_inventory_never_authorizes_purge(board, monkeypatch):
    fake, source, _ = board
    run = "kt-123-abcdef"
    owned = fake.add_list(source["id"], f"{run} list")
    route = fake.route

    def malformed(method, path, params):
        if method == "GET" and path == f"/1/lists/{owned['id']}/cards":
            return 200, [{"id": fake.new_id(), "name": f"{run} card", "idList": owned["id"]}]
        return route(method, path, params)

    monkeypatch.setattr(fake, "route", malformed)
    result = es.teardown_lists(client(fake), source, run, {"lists": [], "cards": [], "labels": []})
    assert result.errors and owned["id"] in fake.state["lists"]
    assert list(fake.state["boards"]) == [source["id"]]


@pytest.mark.parametrize("failed_item", ["card", "label"])
def test_fixture_reports_partial_teardown_and_runs_independent_cleanup(board, monkeypatch, failed_item):
    from tests.live import conftest

    fake, source, _ = board
    monkeypatch.setattr(conftest, "TrelloClient", lambda *args: client(fake))
    run = "kt-123-abcdef"
    fixture = conftest._live_board(source["shortLink"], KEY, TOKEN, run)
    _, _, created = next(fixture)
    blocked = fake.add_list(source["id"], f"{run} blocked")
    empty = fake.add_list(source["id"], f"{run} empty")
    card = fake.add_card(blocked["id"], f"{run} card")
    label = fake.add_label(source["id"], f"{run} label")
    created["cards"].append(card["id"])
    created["labels"].append(label["id"])
    failed_id = card["id"] if failed_item == "card" else label["id"]
    fake.inject("DELETE", f"/1/{failed_item}s/{failed_id}", "403")
    with pytest.raises(pytest.fail.Exception, match="cleanup incomplete") as failure:
        fixture.close()
    assert source["id"] in str(failure.value) and "python -m tests.live.cleanup" in str(failure.value)
    assert (blocked["id"] in fake.state["lists"]) == (failed_item == "card")
    assert (card["id"] in fake.state["cards"]) == (failed_item == "card")
    assert (label["id"] in fake.state["labels"]) == (failed_item == "label")
    assert empty["id"] not in fake.state["lists"]


def test_live_agent_clean_stops_before_new_run_when_incomplete(board, monkeypatch, tmp_path):
    from tests.live import agents_e2e

    fake, source, creds = board
    monkeypatch.setattr(agents_e2e, "prerequisites", lambda: (source["url"], KEY, TOKEN, creds))
    monkeypatch.setattr(agents_e2e, "TrelloClient", lambda key, token: client(fake))
    monkeypatch.setattr(es, "_LOCK_DIR", tmp_path)
    monkeypatch.setattr(agents_e2e, "_tmux", lambda: None)
    monkeypatch.setattr(agents_e2e, "run_sessions", lambda tmux: [])
    monkeypatch.setattr(es, "blocking_cards", lambda *args: pytest.fail("new run was started"))
    fake.add_list(source["id"], "kt-leftover")
    fake.inject("POST", r"^/1/boards$", "403")
    args = agents_e2e._parser().parse_args(["--clean", "--base", str(tmp_path)])
    with es.live_board_lock(source["shortLink"]):
        assert agents_e2e._main(args, {}) == 1
    assert ("POST", "/1/boards") not in fake.requests
    assert agents_e2e._main(args, {}) == 1
    assert ("POST", "/1/boards") in fake.requests


def test_unconfirmed_move_leaves_the_destination_for_maintenance(board):
    fake, source, _ = board
    api = client(fake)
    api.max_retries = 0
    archived = fake.add_list(source["id"], "kt-archived", closed=True)
    fake.inject("PUT", f"/1/lists/{archived['id']}/idBoard", "late_success")
    fake.inject("GET", f"^/1/lists/{archived['id']}$", "403")
    result = es.CleanupResult()
    es.purge_lists(api, source, [archived["id"]], result)
    assert any("confirm move" in err for err in result.errors)
    destination = fake.state["lists"][archived["id"]]["idBoard"]
    assert destination != source["id"] and destination in fake.state["boards"]
    assert not es.cleanup_board(api, source).errors
    assert destination not in fake.state["boards"]
    assert archived["id"] not in fake.state["lists"]


def test_recovery_confirms_archived_merge_request_ownership(board):
    fake, source, _ = board
    backlog = fake.add_list(source["id"], "Backlog")
    name = "Merge branch feature into main"
    owned = fake.add_card(backlog["id"], name, "kankan-merge-request-op: kankan-e2e-ke-123-012abc")
    other = fake.add_card(backlog["id"], name)
    owned["closed"] = other["closed"] = True
    result = es.cleanup_board(client(fake), source)
    assert not result.errors
    assert set(fake.state["cards"]) == {other["id"]}


@pytest.mark.parametrize("kind", ["lists", "cards", "member_boards"])
def test_malformed_board_inventories_do_not_authorize_purge(board, monkeypatch, kind):
    fake, source, _ = board
    eligible = fake.add_list(source["id"], "kt-old")
    route = fake.route

    def malformed(method, path, params):
        status, response = route(method, path, params)
        if method == "GET" and kind == "member_boards" and path == "/1/members/me/boards":
            return status, {"boards": response}
        if method == "GET" and path == f"/1/boards/{source['id']}" and kind in ("lists", "cards"):
            del response[kind]
        return status, response

    monkeypatch.setattr(fake, "route", malformed)
    result = es.cleanup_board(client(fake), source)
    assert result.errors
    assert ("POST", "/1/boards") not in fake.requests
    assert eligible["id"] in fake.state["lists"]


@pytest.mark.parametrize("verifiable", [True, False])
def test_recovery_checks_single_board_when_member_row_lacks_creator(board, monkeypatch, verifiable):
    fake, source, _ = board
    api = client(fake)
    abandoned = make_abandoned(api, source["id"])
    path = f"/1/boards/{abandoned['id']}"
    route = fake.route

    def hide_creator(method, address, params):
        status, payload = route(method, address, params)
        if method == "GET" and address == "/1/members/me/boards":
            for entry in payload:
                entry.pop("idMemberCreator", None)
        if method == "GET" and address == path and not verifiable:
            payload.pop("idMemberCreator", None)
        return status, payload

    monkeypatch.setattr(fake, "route", hide_creator)
    result = es.cleanup_board(api, source)
    assert ("GET", path) in fake.requests
    assert bool(result.errors) == (not verifiable)
    assert (abandoned["id"] in fake.state["boards"]) == (not verifiable)


@pytest.mark.parametrize("conflict", ["creator", "source_marker"])
def test_recovery_preserves_board_when_metadata_reads_disagree(board, monkeypatch, conflict):
    fake, source, _ = board
    api = client(fake)
    abandoned = make_abandoned(api, source["id"])
    route = fake.route

    def conflicting_listing(method, path, params):
        status, payload = route(method, path, params)
        if method == "GET" and path == "/1/members/me/boards":
            entry = next(row for row in payload if row["id"] == abandoned["id"])
            if conflict == "creator":
                entry.pop("desc")
                entry["idMemberCreator"] = "f" * 24
            else:
                entry.pop("idMemberCreator")
                entry["desc"] = f"{es.PURGE_SOURCE_MARKER} {'f' * 24}"
        return status, payload

    monkeypatch.setattr(fake, "route", conflicting_listing)
    result = es.cleanup_board(api, source)
    assert any("conflicting purge board identity" in error for error in result.errors)
    assert any(abandoned["id"] in line and "manual inspection" in line for line in result.preserved)
    assert abandoned["id"] in fake.state["boards"]
    assert ("DELETE", f"/1/boards/{abandoned['id']}") not in fake.requests


def test_purge_delete_with_lost_reply_is_confirmed_by_retry(board, virtual_time):
    fake, source, _ = board
    lst = fake.add_list(source["id"], "kt-old")
    fake.inject("DELETE", r"^/1/boards/", "late_success")
    result = es.cleanup_board(client(fake), source)
    assert not result.errors
    assert list(fake.state["boards"]) == [source["id"]]
    assert lst["id"] not in fake.state["lists"]


def test_recovery_keeps_archived_card_that_changed_lists(board, monkeypatch):
    fake, source, _ = board
    eligible = fake.add_list(source["id"], "kt-old")
    other = fake.add_list(source["id"], "Backlog")
    card = fake.add_card(eligible["id"], "kt-old archived")
    card["closed"] = True
    route = fake.route

    def change_list(method, path, params):
        if method == "GET" and path == f"/1/cards/{card['id']}":
            card["idList"] = other["id"]
        return route(method, path, params)

    monkeypatch.setattr(fake, "route", change_list)
    result = es.cleanup_board(client(fake), source)
    assert any("changed archived card location" in error for error in result.errors)
    assert card["id"] in fake.state["cards"]
    assert eligible["id"] in fake.state["lists"]
