"""Blocks and ``kankan resolve`` (workflow technical §13): a block with a merge in progress moves the unfinished merge to
the card's ``blocked-<shortLink>`` worktree through the block journal (resumed after a crash at any step, by the agent's
repeated command or the launcher's ``resume_block``), and ``kankan resolve`` finishes it; without a blocked merge,
``resolve`` says to comment and move the card on the board."""
import os

import pytest

from kankan import faults
from kankan import blocks, cli, instances, instancestate, integrate, tmux_names
from tests.conftest import git
from tests.agent_helpers import CODEX, Agents, configure, record_of
from tests.helpers import bind_project, comments_with

BRANCH_FILES = {"shared.txt": "branch\n", "other.txt": "branch other\n", "keep.txt": "keep\n", "tool.sh": "echo\n"}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def advance(project, branch, changes, message="integration change"):
    """Commit ``changes`` on ``branch`` (an integration branch nobody has checked out) through a temporary worktree."""
    where = project.paths.worktree_root / f"editor-{branch}"
    git(project.paths.repo, "worktree", "add", "-q", str(where), branch)
    for name, text in changes.items():
        (where / name).write_text(text)
    git(where, "add", ".")
    git(where, "commit", "-qm", message)
    git(project.paths.repo, "worktree", "remove", str(where))
    return git(project.paths.repo, "rev-parse", branch)


def conflicted(project, fake, agents, stage="integration"):
    """An integrator whose merge of the integration branch into the card branch stopped on two conflicts."""
    card = fake.add_card(project.cfg.lists[stage], "Card")
    agent = agents.activate(card, stage, name=f"{stage}-codex-1", agent_type=CODEX)
    for name, text in BRANCH_FILES.items():
        (agent.worktree / name).write_text(text)
    git(agent.worktree, "add", ".")
    git(agent.worktree, "commit", "-qm", "card work")
    advance(project, "kankan-agents", {"shared.txt": "main\n", "other.txt": "main other\n"})
    code, envelope = agent.run("sync")  # workflow T§10.1: the conflicts answered, the merge left in progress
    assert code == 14 and sorted(envelope["data"]["conflicts"]) == ["other.txt", "shared.txt"]
    assert sorted(blocks.conflicts(agent.worktree)) == ["other.txt", "shared.txt"]
    return card, agent


def state_of(worktree):
    status = git(worktree, "status", "--porcelain=v1", "--untracked-files=all")
    files = {}
    for path in sorted(p for p in os.listdir(worktree) if p != ".git"):
        full = worktree / path
        if full.is_symlink():
            files[path] = ("link", os.readlink(full))
        elif full.is_file():
            files[path] = (full.read_text(), os.stat(full).st_mode & 0o777)
    return status, files, git(worktree, "diff", "--cached", "--binary"), git(worktree, "diff", "--binary")


def partly_resolved(worktree):
    """Staged and unstaged resolutions, a deletion, an untracked symlink and file, an executable bit."""
    (worktree / "shared.txt").write_text("resolved\n")
    git(worktree, "add", "shared.txt")
    (worktree / "shared.txt").write_text("resolved, then edited\n")
    git(worktree, "rm", "-q", "keep.txt")
    (worktree / "link").symlink_to("tool.sh")
    (worktree / "new.txt").write_text("untracked\n")
    os.chmod(worktree / "tool.sh", 0o755)


def assert_blocked_merge(project, fake, card, agent, before, tip_before):
    short = card["shortLink"]
    blocked = blocks.blocked_worktree(project.paths, short)
    assert state_of(blocked) == before  # the same unfinished merge, exactly as the agent left it
    assert git(agent.worktree, "status", "--porcelain") == ""  # the instance is free: clean and detached
    assert git(agent.worktree, "symbolic-ref", "-q", "HEAD", check=False) == ""
    assert git(project.paths.repo, "rev-parse", "kankan-agents") == tip_before  # the integration branch untouched
    record = record_of(project, card["id"])
    assert record.stage == "blocked" and record.holder is None and record.target_list is None
    assert record.block["merge"] is True and record.block["phase"] == "integration" and record.block["comment"]
    assert fake.card_list(card["id"]) == project.cfg.lists["blocked"]
    announced = comments_with(fake, card["id"], "To resolve: kankan resolve")
    assert len(announced) == 1 and f"kankan resolve {short} --done" in announced[0]
    assert "Conflicting files: other.txt\n" in announced[0]
    assert instancestate.load_state(project.paths, agent.instance).block_journal is None
    assert not (instancestate.instances_dir(project.paths) / f"{agent.instance}.block").exists()


@pytest.mark.parametrize("interrupt", [False, True])
def test_block_with_merge_creates_blocked_worktree_and_resolve_done(project, fake, agents, tmux_server, monkeypatch,
                                                                    interrupt):
    """Workflow F§15 test 13: a block with a merge in progress leaves the same state in `blocked-<shortLink>`, the
    instance free and the integration branch untouched; `kankan resolve` shows the conflicts and opens the session
    ``<hidden><project>-resolve-<shortLink>``; `--done` refuses an unfinished merge, then removes the worktree and
    moves the card to the bottom of `Integration` with its counters reset, both with the blocked worktree still
    present and after a crash just after it is removed."""
    card, agent = conflicted(project, fake, agents)
    partly_resolved(agent.worktree)
    before = state_of(agent.worktree)
    tip_before = git(project.paths.repo, "rev-parse", "kankan-agents")
    data = agent.ok("block", "cannot merge shared.txt safely")
    assert data["merge"] is True and data["conflicts"] == ["other.txt"]  # shared.txt was resolved and staged
    assert agent.signal() == "done"
    assert_blocked_merge(project, fake, card, agent, before, tip_before)

    short = card["shortLink"]
    blocked = blocks.blocked_worktree(project.paths, short)
    data, message = integrate.resolve(project, short, False, tmux=tmux_server)
    session = f"kkx-{project.paths.project}-resolve-{short}"
    assert data["tmux_session"] == session == tmux_names.resolve_session(project.settings, project.paths.project,
                                                                          short)
    assert data["conflicts"] == ["other.txt"] and "--done" in message
    assert tmux_server.has_session(session)
    assert tmux_server.get_option(session, tmux_names.REPO_OPTION) == str(project.paths.repo)
    assert integrate.resolve(project, short, False, tmux=tmux_server)[0]["tmux_session"] == session  # kept
    code, envelope = agent.run("resolve", short, "--done")
    assert code == 14 and "the merge is not committed yet" in envelope["message"]
    (blocked / "shared.txt").write_text("merged\n")
    (blocked / "other.txt").write_text("merged other\n")
    os.unlink(blocked / "link")
    os.unlink(blocked / "new.txt")
    git(blocked, "add", "-A")
    git(blocked, "commit", "-qm", "resolve conflicts")
    record = record_of(project, card["id"])
    from tests.agent_helpers import write_record
    write_record(project, card["id"], record.evolve(review_cycle=2, test_failures=1))
    monkeypatch.chdir(project.paths.repo)
    if interrupt:
        def crash_before_resolved(*args):
            raise faults.SimulatedCrash("blocked worktree removed")

        with monkeypatch.context() as interrupted:
            interrupted.setattr(integrate, "_resolved", crash_before_resolved)
            with pytest.raises(faults.SimulatedCrash, match="blocked worktree removed"):
                cli.main(["resolve", short, "--done"])
        assert not blocked.exists()
        assert fake.card_list(card["id"]) == project.cfg.lists["blocked"]
    data = cli_ok(["resolve", short, "--done"])
    assert data["stage"] == "integration" and not blocked.exists()
    record = record_of(project, card["id"])
    assert record.stage == "integration" and record.block is None and record.review_cycle == 0 \
        and record.test_failures == 0 and record.target_list is None
    assert fake.card_list(card["id"]) == project.cfg.lists["integration"]
    assert bottom_of(fake, project.cfg.lists["integration"]) == card["id"]
    assert len(comments_with(fake, card["id"], "was finished with `kankan resolve`")) == 1
    # the next integrator syncs without conflicts: the resolution is on the card branch
    nxt = agents.activate(fake.state["cards"][card["id"]], "integration", name="integration-claude-1")
    nxt.ok("sync")
    assert blocks.conflicts(nxt.worktree) == [] and git(nxt.worktree, "status", "--porcelain") == ""
    assert (nxt.worktree / "shared.txt").read_text() == "merged\n"


def bottom_of(fake, list_id):
    found = sorted((c for c in fake.state["cards"].values() if c["idList"] == list_id and not c.get("closed")),
                   key=lambda c: c["pos"])
    return found[-1]["id"]


def cli_ok(argv):
    import contextlib
    import io
    import json
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main([*argv, "--json"])
    envelope = json.loads(out.getvalue().strip().splitlines()[-1])
    assert code == 0, envelope
    return envelope["data"]


@pytest.mark.parametrize("step", [*(f"block_{name}" for name in blocks.BLOCK_STEPS), "v2_transition_after_tx"])
@pytest.mark.parametrize("by", ["agent", "launcher"])
def test_block_crash_at_each_step_resumes(project, fake, agents, monkeypatch, step, by):
    """``BLOCK_STEPS`` crash recovery (workflow T§13.1): a crash after any step is finished by the agent's repeated
    ``kankan block`` or by the restarted launcher's ``resume_block`` (whose ``occupy`` rewrote the held record's
    session), with the same state in the blocked worktree, one move and one comment."""
    card, agent = conflicted(project, fake, agents)
    partly_resolved(agent.worktree)
    before = state_of(agent.worktree)
    tip_before = git(project.paths.repo, "rev-parse", "kankan-agents")
    monkeypatch.setenv("KANKAN_FAULT", step)
    with pytest.raises(faults.SimulatedCrash):
        agent.run("block", "stuck")
    monkeypatch.delenv("KANKAN_FAULT")
    assert instancestate.load_state(project.paths, agent.instance).block_journal is not None
    if by == "agent":
        assert agent.ok("block", "stuck")["merge"] is True
    else:
        instances.release(project, agent.lease)
        lease = agents.occupy(agent.instance, CODEX)
        assert blocks.resume_block(project, lease)["merge"] is True
        assert blocks.resume_block(project, lease) is None
    assert_blocked_merge(project, fake, card, agent, before, tip_before)
    moves = [a for a in fake.state.get("card_actions", {}).get(card["id"], []) if a["type"] == "updateCard"]
    assert len(moves) == 1


def test_resolve_without_blocked_merge_says_comment_and_move(project, fake, agents):
    """Workflow T§13.2: a card blocked without a merge in progress has no blocked-merge worktree; both `resolve` and
    `resolve --done` say so and point to a comment and a move on the board, changing nothing."""
    card = fake.add_card(project.cfg.lists["review"], "Card")
    agent = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
    assert agent.ok("block", "the API is wrong")["merge"] is False
    before = project.refs.read(f"refs/agent-cards/{card['id']}").oid
    for argv in (["resolve", card["shortLink"]], ["resolve", card["shortLink"], "--done"]):
        code, envelope = agent.run(*argv)
        assert code == 14 and envelope["status"] == "needs_action"
        assert "no blocked merge worktree" in envelope["message"] and "comment your decision" in envelope["message"] \
            and "move it to a phase list" in envelope["message"]
    assert project.refs.read(f"refs/agent-cards/{card['id']}").oid == before
    assert fake.card_list(card["id"]) == project.cfg.lists["blocked"]


def test_block_on_hold_refused_before_the_worktree_is_touched(project, fake, agents):
    """Review r1 finding 1: `HOLD`, the list and the lease are checked before the snapshot: a refused block leaves the
    merge in the instance worktree and no journal."""
    card, agent = conflicted(project, fake, agents)
    project.trello.add_label(card["id"], project.cfg.labels["hold"])
    code, envelope = agent.run("block", "stuck")
    assert envelope["status"] == "on_hold", envelope
    assert instancestate.load_state(project.paths, agent.instance).block_journal is None
    assert git(agent.worktree, "rev-parse", "-q", "--verify", "MERGE_HEAD", check=False) != ""
    assert not blocks.blocked_worktree(project.paths, card["shortLink"]).exists()


def _user_moves(project, fake, card):
    """The user moved the card to `Implementation` and convergence released its holder."""
    from tests.agent_helpers import write_record
    record = record_of(project, card["id"])
    project.trello.move_card(card["id"], project.cfg.lists["impl"], pos="top")
    write_record(project, card["id"], record.evolve(stage="impl", holder=None, holder_type=None, assignment=None,
                                                    held=None, session=None))


@pytest.mark.parametrize("by", ["agent", "launcher"])
def test_block_journal_dropped_when_the_card_is_no_longer_held(project, fake, agents, monkeypatch, by):
    """Review r1 finding 1: a card the instance no longer holds when the journal reaches its transition (a user move
    racing the block, or found by the launcher's resume) drops the journal: the unfinished merge stays in the
    blocked worktree, the journal and its snapshot are gone, so later blocks work."""
    card, agent = conflicted(project, fake, agents)
    before = state_of(agent.worktree)
    if by == "agent":
        real = faults.point

        def racing(name):
            if name == "block_restore":
                _user_moves(project, fake, card)
            real(name)
        monkeypatch.setattr(faults, "point", racing)
        code, envelope = agent.run("block", "stuck")
        assert code != 0 and "blocked-" in envelope["message"], envelope
    else:
        monkeypatch.setenv("KANKAN_FAULT", "block_restore")
        with pytest.raises(faults.SimulatedCrash):
            agent.run("block", "stuck")
        monkeypatch.delenv("KANKAN_FAULT")
        _user_moves(project, fake, card)
        instances.release(project, agent.lease)
        lease = agents.occupy(agent.instance, CODEX)
        assert blocks.resume_block(project, lease)["dropped"] is True
    blocked = blocks.blocked_worktree(project.paths, card["shortLink"])
    assert state_of(blocked) == before
    assert instancestate.load_state(project.paths, agent.instance).block_journal is None
    assert not (instancestate.instances_dir(project.paths) / f"{agent.instance}.block").exists()
    assert fake.card_list(card["id"]) == project.cfg.lists["impl"]
    assert record_of(project, card["id"]).stage == "impl"


def test_resolve_attaches_on_a_terminal(project, fake, agents, tmux_server, monkeypatch, capsys):
    """Review r1 finding 8 (WT§13.2): `kankan resolve <shortLink>` on a terminal without `--json` prints the help and
    attaches to the resolve session (``exec tmux attach-session``); with `--json` it only answers."""
    card, agent = conflicted(project, fake, agents)
    agent.ok("block", "stuck")
    short = card["shortLink"]
    monkeypatch.setattr(integrate, "resolve", lambda project, short, done, tmux=None: (
        {"tmux_session": f"kkx-p-resolve-{short}"}, "HELP"))
    execs = []

    class Attached(BaseException):
        pass

    def fake_exec(program, argv):
        execs.append(argv)
        raise Attached()
    monkeypatch.setattr(os, "execvp", fake_exec)
    monkeypatch.setattr("sys.stdout.isatty", lambda: True)
    monkeypatch.setenv("KANKAN_TMUX_SOCKET", "kktest")
    monkeypatch.delenv("TMUX", raising=False)
    monkeypatch.chdir(project.paths.repo)
    with pytest.raises(Attached):
        cli.main(["resolve", short])
    assert execs == [["tmux", "-L", "kktest", "attach-session", "-t", f"kkx-p-resolve-{short}"]]
    assert "HELP" in capsys.readouterr().out
    monkeypatch.setenv("TMUX", "/tmp/tmux-1/default,1,0")  # inside tmux: switch the client instead
    with pytest.raises(Attached):
        cli.main(["resolve", short])
    assert execs[-1] == ["tmux", "-L", "kktest", "switch-client", "-t", f"kkx-p-resolve-{short}"]
    assert cli.main(["resolve", short, "--json"]) == 0 and len(execs) == 2
