"""Team review's CLI, detached snapshot and local teammate commands."""

import os
import shlex
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from kankan import gitutil
from kankan.config import project_lock
from kankan.refstore import instance_ref
from kankan import boardconfig, boardsettings, checklists, dispatcher, instances, launcher, teamreview, tune, worktrees
from kankan.config import save_config
from tests.agent_helpers import CLAUDE, CODEX, Agents, configure
from tests.helpers import bind_project


@pytest.fixture
def agents(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    project.cfg.agents["teamreview"] = [CLAUDE, "codex-gpt61sol-medium"]
    save_config(project.paths, project.cfg)
    # A settled selection supersedes its seed. Under these settings only either harness's peer can be asked.
    boardsettings._save(project, boardconfig.SettingsState(settings={"teamreview": {
        "value": {"claude": CLAUDE, "codex": CODEX},
    }}))
    found = Agents(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def activate(agents, phase="impl", *, kind="task"):
    card = agents.fake.add_card(agents.project.cfg.lists[phase], "Team review")
    return card, agents.activate(card, phase, kind=kind)


def fake_codex(tmp_path, monkeypatch):
    (tmp_path / "codex").write_text(f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                                   "print(Path.cwd())\nprint(sys.stdin.read(), end='')\nsys.exit(23)\n")
    (tmp_path / "codex").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def test_snapshot_has_uncommitted_work_and_author_untouched(agents, tmp_path):
    _, agent = activate(agents)
    author = agent.worktree
    (author / "tracked").mkdir()
    for name in ("staged", "mixed", "unstaged", "deleted"):
        (author / "tracked" / name).write_bytes(b"old\r\n")
    (author / ".gitignore").write_text("*.ignored\n")
    gitutil.run(author, ["add", "tracked", ".gitignore"])
    gitutil.run(author, ["commit", "-qm", "tracked files"])
    head = gitutil.out(author, ["rev-parse", "HEAD"])
    (author / "tracked/staged").write_bytes(b"new\x00staged\r\n")
    (author / "tracked/mixed").write_bytes(b"in the index\n")
    gitutil.run(author, ["add", "tracked/staged", "tracked/mixed"])
    (author / "tracked/mixed").write_bytes(b"working file\n")
    (author / "tracked/unstaged").write_bytes(b"unstaged\r\n")
    (author / "tracked/deleted").unlink()
    (author / "nested/work").mkdir(parents=True)
    untracked = "nested/work/a file\r\nwith a quote'"
    (author / untracked).write_bytes(b"untracked\x00\xff")
    (author / "nested/work/test.ignored").write_bytes(b"keep private")
    outside = tmp_path / "outside"
    outside.write_bytes(b"outside the checkout")
    (author / "nested/link").symlink_to(outside)
    index = Path(gitutil.out(author, ["rev-parse", "--path-format=absolute", "--git-path", "index"]))
    before_bytes, before_mtime = index.read_bytes(), index.stat().st_mtime_ns
    status_args = ["--no-optional-locks", "status", "--porcelain=v1", "-z"]
    before_status = gitutil.run_bytes(author, status_args).stdout

    result = agent.ok("teamreview")
    snapshot = Path(result["cwd"])
    assert snapshot == author.parent / f"teamreview-{agent.instance}"
    assert gitutil.out(snapshot, ["rev-parse", "HEAD"]) == head
    assert worktrees.current_branch(snapshot) is None
    for name in ("staged", "mixed", "unstaged"):
        assert (snapshot / "tracked" / name).read_bytes() == (author / "tracked" / name).read_bytes()
    assert not (snapshot / "tracked/deleted").exists()
    assert (snapshot / untracked).read_bytes() == b"untracked\x00\xff"
    assert not (snapshot / "nested/work/test.ignored").exists()
    assert (snapshot / "nested/link").readlink() == outside
    assert (index.read_bytes(), index.stat().st_mtime_ns) == (before_bytes, before_mtime)
    assert gitutil.run_bytes(author, status_args).stdout == before_status

    (snapshot / "tracked/staged").write_bytes(b"reviewer change")
    (snapshot / "extra-review-file").touch()
    assert (author / "tracked/staged").read_bytes() == b"new\x00staged\r\n"
    assert not (author / "extra-review-file").exists()
    assert agent.ok("teamreview")["cwd"] == str(snapshot)
    assert (snapshot / "tracked/staged").read_bytes() == b"new\x00staged\r\n"
    assert not (snapshot / "extra-review-file").exists()


def test_teammates_exclude_own_harness_missing_and_rejected(agents, tmp_path, monkeypatch):
    fake_codex(tmp_path, monkeypatch)
    project = agents.project
    result = teamreview.teammates(project, "claude")
    assert result.skipped is None
    [codex] = result.teammates
    assert (codex.type, codex.harness, codex.model, codex.effort) == (CODEX, "codex", "gpt-6.1-sol", "high")
    assert codex.argv[:2] == ["codex", "exec"]
    assert codex.argv[codex.argv.index("--color") + 1] == "never"
    assert shlex.split(codex.display) == codex.argv
    assert any("claude" in note and "own harness" in note for note in result.notes)

    # claude-model-checks T§2: a model check's usage limit and a logout skip the teammate with their reason
    monkeypatch.setattr(boardsettings, "limit_blocks",
                        lambda project: {"codex": {"id": "codex-1", "cause": "weekly limit"}})
    limited = teamreview.teammates(project, "claude")
    assert limited.skipped and any(note == "codex: Codex weekly limit" for note in limited.notes)
    monkeypatch.setattr(boardsettings, "limit_blocks", lambda project: {})
    monkeypatch.setattr(boardsettings, "check_status", lambda *_: "logged_out")
    assert any(note == "codex: logged out" for note in teamreview.teammates(project, "claude").notes)

    monkeypatch.setattr(boardsettings, "check_status", lambda *_: "rejected")
    rejected = teamreview.teammates(project, "claude")
    assert rejected.skipped and rejected.teammates == []
    assert any("codex" in note and "model rejected" in note for note in rejected.notes)

    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    absent = teamreview.teammates(project, "claude")
    assert absent.skipped and absent.teammates == []
    assert any("codex" in note and "not installed" in note for note in absent.notes)


def test_a_teammate_running_the_callers_model_is_skipped_with_a_note(agents, agent_path, tmp_path, monkeypatch):
    """devin-harness F§12 test 8: same model (maker, family, version; a fusion model's is its lead's) in another
    harness is skipped; a different model is asked."""
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    fake_codex(tmp_path, monkeypatch)
    enable_devin(agent_path)
    project = agents.project
    adapters = boardsettings.adapters_for(project)
    fusion = parse_type("devin-fopus55swe21medium-medium", adapters)
    other = parse_type("devin-gpt63astra-medium", adapters)
    codex = parse_type("codex-gpt61sol-high", adapters)
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [fusion, other, codex])
    result = teamreview.teammates(project, "claude", caller_type=CLAUDE)
    assert [t.type for t in result.teammates] == ["devin-gpt63astra-medium", "codex-gpt61sol-high"]
    assert "`devin-fopus55swe21medium-medium`: same model as the caller" in result.notes
    # the single Opus 5.5 model of Devin (fast) is the same model too; without a caller type nothing is skipped
    single = parse_type("devin-opus55fast-high", adapters)
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [single])
    assert teamreview.teammates(project, "claude", caller_type=CLAUDE).teammates == []
    assert [t.type for t in teamreview.teammates(project, "claude").teammates] == ["devin-opus55fast-high"]


def test_a_teammate_no_longer_free_is_skipped_with_a_note(agents, agent_path, tmp_path, monkeypatch):
    """devin-harness F§6: a teammate whose type was accepted as free and no longer is, is skipped with a note."""
    from kankan import messages
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    fake_codex(tmp_path, monkeypatch)
    enable_devin(agent_path)
    project = agents.project
    adapters = boardsettings.adapters_for(project)
    refused = parse_type("devin-gpt63astra-medium", adapters)
    codex = parse_type("codex-gpt61sol-high", adapters)
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [refused, codex])
    asked: list[tuple[str, str]] = []

    def cost_refused(project, key, agent_type):
        asked.append((key, agent_type.name))
        return agent_type.name == refused.name

    monkeypatch.setattr(boardsettings, "cost_refused", cost_refused)
    result = teamreview.teammates(project, "claude", caller_type=CLAUDE)
    assert [t.type for t in result.teammates] == ["codex-gpt61sol-high"]
    assert messages.TEAMREVIEW_NOT_FREE.format(type="devin-gpt63astra-medium") in result.notes
    assert (boardsettings.TEAMREVIEW, "devin-gpt63astra-medium") in asked


@pytest.mark.parametrize("skipped_phase", ["analysis", "impl"])
@pytest.mark.parametrize("use_default", [True, False])
def test_skip_option_per_phase(agents, skipped_phase, use_default, tmp_path, monkeypatch):
    fake_codex(tmp_path, monkeypatch)
    item = "skip teamreview in " + ("implementation" if skipped_phase == "impl" else "analysis")
    project = agents.project
    if use_default:
        tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE,
                         "workflow." + item.replace(" ", "-"), "yes")
    for phase in ("analysis", "impl"):
        card, agent = activate(agents, phase)
        if not use_default:
            checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.WORKFLOW, [(item, True)])
        result = agent.ok("teamreview")
        assert Path(result["cwd"]).is_dir()
        if phase == skipped_phase:
            assert item in result["skipped"] and result["teammates"] == []
        else:
            assert result["skipped"] is None and [entry["type"] for entry in result["teammates"]] == [CODEX]


def test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code(agents, tmp_path, monkeypatch):
    fake_codex(tmp_path, monkeypatch)
    tune.write_value(agents.project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE,
                     "teamreview_timeout_minutes", "3")
    _, agent = activate(agents, kind="merge_request")
    prompt = tmp_path / "a prompt with 'single' and \"double\" quotes.md"
    prompt.write_text("Review the diff, please.\n")
    result = agent.ok("teamreview", "--file", os.path.relpath(prompt, agent.worktree))
    assert result["skipped"] is None and result["timeout_seconds"] == 180
    [codex] = result["teammates"]
    argv = codex["argv"]
    assert argv[:1] == ["bash"] and argv[2:6] == [str(prompt), "--", "codex", "exec"]
    assert shlex.split(codex["display"]) == argv
    run = subprocess.run(argv, cwd=result["cwd"], capture_output=True, text=True, timeout=5)
    assert run.returncode == 23 and run.stdout == f"{result['cwd']}\n{prompt.read_text()}"


@pytest.mark.parametrize("foreign", ["directory", "symlink", "branch", "detached", "registered_then_replaced"])
def test_foreign_snapshot_path_is_neither_replaced_nor_reaped(agents, tmp_path, foreign):
    _, agent = activate(agents)
    target = agent.worktree.parent / f"teamreview-{agent.instance}"
    if foreign == "branch":
        gitutil.run(agent.worktree, ["worktree", "add", "-qb", "foreign-work", str(target)])
    elif foreign == "detached":
        gitutil.run(agent.worktree, ["worktree", "add", "-q", "--detach", str(target)])
    elif foreign == "symlink":
        outside = tmp_path / "outside"
        outside.mkdir()
        target.symlink_to(outside, target_is_directory=True)
    else:
        if foreign == "registered_then_replaced":
            gitutil.run(agent.worktree, ["worktree", "add", "-q", "--detach", str(target)])
            target.rename(tmp_path / "moved-snapshot")
        target.mkdir()
    (target / "keep").write_text("foreign work")
    assert agent.run("teamreview")[1]["status"] == "needs_action"
    agents.release_all()
    assert dispatcher.repair_teamreview_worktrees(agents.project) == []
    assert (target / "keep").read_text() == "foreign work"


def test_teamreview_rejects_review_phase_and_hold(agents):
    card, agent = activate(agents)
    agents.fake.user_label(card["id"], agents.project.cfg.labels["hold"])
    assert agent.run("teamreview")[1]["status"] == "on_hold"
    _, reviewer = activate(agents, "review")
    assert reviewer.run("teamreview")[1]["status"] == "usage_error"
    assert not list(agent.worktree.parent.glob("teamreview-*"))


def rotate_session(agent):
    ref = instance_ref(agent.instance)
    value = agent.project.refs.read(ref)
    updated = agent.project.refs.write_blob({**value.meta, "session": "replacement-session"})
    assert agent.project.refs.update(ref, updated, value.oid)


@pytest.mark.parametrize("change, status", [("lease", "not_owner"), ("hold", "on_hold")])
def test_prepare_rechecks_after_copy_without_holding_project_lock(agents, monkeypatch, change, status):
    card, agent = activate(agents)
    (agent.worktree / "untracked").write_text("author's data")
    copy = teamreview.shutil.copy2

    def interrupt():
        with project_lock(agent.project.paths, timeout=0):
            if change == "lease":
                # Only rotate the instance ref. The record and task can still describe the earlier session.
                rotate_session(agent)
            else:
                agents.fake.user_label(card["id"], agent.project.cfg.labels["hold"])

    def copy_and_interrupt(*args, **kwargs):
        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(interrupt).result(timeout=5)
        return copy(*args, **kwargs)

    monkeypatch.setattr(teamreview.shutil, "copy2", copy_and_interrupt)
    assert agent.run("teamreview")[1]["status"] == status
    assert not list(agent.worktree.parent.glob("teamreview-*"))
    assert (agent.worktree / "untracked").read_text() == "author's data"


def test_stale_launcher_cannot_remove_replacement_sessions_snapshot(agents):
    _, agent = activate(agents)
    old_launcher = launcher.Launcher(agent.project, None, agent.instance)
    old_launcher.lease = agent.lease
    rotate_session(agent)
    snapshot = teamreview.snapshot(agent.project, agent.instance)
    (snapshot / "replacement").touch()
    old_launcher.remove_teamreview()
    assert (snapshot / "replacement").exists()


def test_reconcile_rechecks_owner_after_entering_snapshot_lock(agents, monkeypatch):
    _, agent = activate(agents)
    original = teamreview.snapshot(agent.project, agent.instance)
    instances.release(agent.project, agents.leases.pop())
    liveness = instances.liveness
    observed = []

    def restart_after_first_read(project, name):
        value = liveness(project, name)
        observed.append(value)
        if len(observed) == 1:
            assert value == "free"
            agents.occupy(name)
            replacement = teamreview.snapshot(project, name)
            (replacement / "replacement").touch()
        return value

    monkeypatch.setattr(instances, "liveness", restart_after_first_read)
    assert dispatcher.repair_teamreview_worktrees(agent.project) == []
    assert observed == ["free", "alive"]
    assert (original / "replacement").exists()
