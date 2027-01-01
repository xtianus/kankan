"""Team review's CLI, detached snapshot and local teammate commands."""

import errno
import json
import os
import shlex
import stat
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from kankan import adapters, clock, gitutil, globalcommands, messages, usage
from kankan.config import atomic_write_json, project_lock
from kankan.refstore import instance_ref
from kankan import boardconfig, boardsettings, checklists, costs, dispatcher, instances, launcher, teamreview, tune, worktrees
from kankan.config import save_config
from tests.agent_helpers import CLAUDE, CODEX, Agents, configure
from tests.helpers import bind_project


@pytest.fixture
def agents(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    project.cfg.agents["teamreview"] = [CLAUDE, "codex-gpt61sol-medium"]
    save_config(project.paths, project.cfg)
    # A settled selection supersedes its seed. Both harnesses are teammates, whoever asks.
    boardsettings._save(project, boardconfig.SettingsState(settings={"teamreview": {
        "value": {"claude": CLAUDE, "codex": CODEX},
    }}))
    found = Agents(project, fake_trello, monkeypatch)
    yield found
    found.release_all()


def activate(agents, phase="impl", *, kind="task"):
    card = agents.fake.add_card(agents.project.cfg.lists[phase], "Team review")
    return card, agents.activate(card, phase, kind=kind)


def fake_harnesses(tmp_path, monkeypatch):
    """The same stand-in as ``claude`` and as ``codex``, so that no result depends on the machine's own."""
    for name in ("claude", "codex"):
        (tmp_path / name).write_text(f"#!{sys.executable}\nimport sys\nfrom pathlib import Path\n"
                                     "sys.stdout.buffer.write(bytes(str(Path.cwd()), 'utf-8') + b'\\n' + sys.stdin.buffer.read())\nsys.exit(23)\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")


def select(project, *names):
    """Tick ``names`` on `Team Review Agents` (the value in force); the harnesses of no name are not enabled."""
    project.cfg.agents["teamreview"] = list(names)
    save_config(project.paths, project.cfg)
    boardsettings._save(project, boardconfig.SettingsState(settings={"teamreview": {
        "value": {name.split("-", 1)[0]: name for name in names},
    }}))


def round_of(agent, tmp_path):
    """``kankan teamreview --file``: what the caller is told to ask."""
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    return agent.ok("teamreview", "--file", str(prompt))


def mates(result):
    return [(mate["type"], mate["harness"], mate["model"], mate["effort"]) for mate in result["teammates"]]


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


def test_snapshot_diff_shows_the_untracked_files_and_the_author_keeps_its_index(agents):
    _, agent = activate(agents)
    author = agent.worktree
    head = gitutil.out(author, ["rev-parse", "HEAD"])
    (author / "new file").write_text("new content\n")
    (author / "sub/dir").mkdir(parents=True)
    (author / "sub/dir/other").write_text("other content\n")
    index = Path(gitutil.out(author, ["rev-parse", "--path-format=absolute", "--git-path", "index"]))
    before = index.read_bytes()

    snapshot = Path(agent.ok("teamreview")["cwd"])

    diff = gitutil.out(snapshot, ["diff", head])
    assert "+new content" in diff and "+other content" in diff
    assert gitutil.out(snapshot, ["diff", "--name-only", head]).splitlines() == ["new file", "sub/dir/other"]
    assert index.read_bytes() == before
    assert gitutil.out(author, ["diff", "--name-only", "--cached"]) == ""


CLAUDE_MATE = ("claude-opus55-high", "claude", "claude-opus-5-5", "high")
CODEX_MATE = (CODEX, "codex", "gpt-6.1-sol", "high")


@pytest.mark.parametrize("caller", [CLAUDE, CODEX])
def test_every_ticked_harness_is_asked_whoever_asks(agents, tmp_path, monkeypatch, caller):
    """own-harness F§6 tests 1 and 9."""
    fake_harnesses(tmp_path, monkeypatch)
    select(agents.project, CLAUDE_MATE[0], CODEX)
    card = agents.fake.add_card(agents.project.cfg.lists["impl"], "Team review")
    agent = agents.activate(card, "impl", agent_type=caller)
    result = round_of(agent, tmp_path)
    assert result["skipped"] is None and result["notes"] == []
    assert mates(result) == [CLAUDE_MATE, CODEX_MATE]
    codex = result["teammates"][1]
    assert codex["argv"][codex["argv"].index("codex"):][:2] == ["codex", "exec"]
    assert codex["argv"][codex["argv"].index("--color") + 1] == "never"
    assert shlex.split(codex["display"]) == codex["argv"]


@pytest.mark.parametrize("caller", [CLAUDE, CODEX])
@pytest.mark.parametrize("reason", ["limit", "logged_out", "paused", "rejected", "not_free", "not_installed"])
def test_the_callers_own_harness_is_skipped_for_the_other_reasons(agents, tmp_path, monkeypatch, caller, reason):
    """own-harness F§6 tests 5 and 9: only the caller's harness is ticked, and each reason has its own note."""
    fake_harnesses(tmp_path, monkeypatch)
    project = agents.project
    harness = caller.split("-", 1)[0]
    select(project, caller)
    card = agents.fake.add_card(project.cfg.lists["impl"], "Team review")
    agent = agents.activate(card, "impl", agent_type=caller)
    episode = {"id": f"{harness}-1", "cause": "weekly limit"}
    if reason == "limit":
        monkeypatch.setattr(boardsettings, "limit_blocks", lambda project: {harness: episode})
        note = messages.TEAMREVIEW_LIMITED.format(harness=harness, reason=boardsettings.limit_text(episode, harness))
    elif reason == "logged_out":
        monkeypatch.setattr(boardsettings, "check_status", lambda *_: "logged_out")
        note = f"{harness}: logged out"
    elif reason == "paused":
        globalcommands.save(project.paths, {harness: {"always": {"until": None, "name": None}}})
        note = f"{harness}: paused on the Global Commands card"
    elif reason == "rejected":
        monkeypatch.setattr(boardsettings, "check_status", lambda *_: "rejected")
        note = f"{harness}: model rejected"
    elif reason == "not_free":
        monkeypatch.setattr(boardsettings, "cost_refused", lambda *_: True)
        note = messages.TEAMREVIEW_NOT_FREE.format(type=caller)
    else:
        which = teamreview.shutil.which
        monkeypatch.setattr(teamreview.shutil, "which", lambda name: None if name == harness else which(name))
        note = f"{harness}: not installed"
    result = round_of(agent, tmp_path)
    assert result["teammates"] == [] and result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE
    assert result["notes"] == [note]


@pytest.mark.parametrize("phase, ticked, expected", [
    ("analysis", "claude-opus55-high", ("claude-opus-5-5", "high")),
    ("impl", "claude-sonnet46-medium", ("claude-sonnet-4-6", "medium")),
])
def test_a_teammate_of_the_callers_harness_runs_its_ticked_type(agents, tmp_path, monkeypatch, phase, ticked,
                                                               expected):
    """own-harness F§6 tests 2, 6 and 9."""
    fake_harnesses(tmp_path, monkeypatch)
    select(agents.project, ticked)
    card = agents.fake.add_card(agents.project.cfg.lists[phase], "Team review")
    agent = agents.activate(card, phase, agent_type="claude-opus55-high")
    result = round_of(agent, tmp_path)
    assert result["skipped"] is None and result["notes"] == []
    assert mates(result) == [(ticked, "claude", *expected)]
    argv = result["teammates"][0]["argv"]
    assert argv[argv.index("--model") + 1] == expected[0]
    assert argv[argv.index("--effort") + 1] == expected[1]


@pytest.mark.parametrize("phase, caller", [("analysis", CLAUDE), ("impl", CODEX)])
def test_a_harness_not_enabled_is_not_asked(agents, tmp_path, monkeypatch, phase, caller):
    """own-harness F§6 test 4."""
    fake_harnesses(tmp_path, monkeypatch)
    select(agents.project, CODEX)
    card = agents.fake.add_card(agents.project.cfg.lists[phase], "Team review")
    agent = agents.activate(card, phase, agent_type=caller)
    result = round_of(agent, tmp_path)
    assert result["skipped"] is None and result["notes"] == []
    assert mates(result) == [CODEX_MATE]


@pytest.mark.parametrize("caller, ticked", [
    (CLAUDE, ["devin-fopus55swe21medium-medium", "codex-gpt61sol-medium"]),
    ("claude-opus55-high", ["claude-opus55-high", "codex-gpt61sol-high", "devin-opus55fast-high"]),
])
def test_a_teammate_running_the_callers_model_is_asked(agents, agent_path, tmp_path, monkeypatch, caller, ticked):
    """own-harness F§6 tests 3, 7 and 9: a fusion model whose lead is the caller's model, and Devin's single model of
    it beside the caller's own type."""
    from tests.helpers import enable_devin
    fake_harnesses(tmp_path, monkeypatch)
    enable_devin(agent_path)
    select(agents.project, *ticked)
    card = agents.fake.add_card(agents.project.cfg.lists["analysis"], "Team review")
    agent = agents.activate(card, "analysis", agent_type=caller)
    result = round_of(agent, tmp_path)
    assert result["skipped"] is None and result["notes"] == []
    assert sorted(mate["type"] for mate in result["teammates"]) == sorted(ticked)


def test_a_teammate_no_longer_free_is_skipped_with_a_note(agents, agent_path, tmp_path, monkeypatch):
    """devin-harness F§6: a teammate whose type was accepted as free and no longer is, is skipped with a note."""
    from kankan import messages
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    fake_harnesses(tmp_path, monkeypatch)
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
    result = teamreview.teammates(project, tmp_path / "prompt")
    assert [t.type for t in result.teammates] == ["codex-gpt61sol-high"]
    assert messages.TEAMREVIEW_NOT_FREE.format(type="devin-gpt63astra-medium") in result.notes
    assert (boardsettings.TEAMREVIEW, "devin-gpt63astra-medium") in asked


@pytest.mark.parametrize("reason", [None, "paused", "not_free", "logged_out", "limit", "rejected"])
def test_unavailable_gives_the_reason_of_one_type(agents, tmp_path, monkeypatch, reason):
    """Release T§7: the filter of ``teammates`` for one type, with what is read once in ``Facts``."""
    fake_harnesses(tmp_path, monkeypatch)
    project = agents.project
    agent_type = boardsettings.teammates(project)[0]
    harness = agent_type.harness
    expected = None
    if reason == "paused":
        globalcommands.save(project.paths, {harness: {"always": {"until": None, "name": None}}})
        expected = messages.TEAMREVIEW_PAUSED.format(harness=harness)
    elif reason == "not_free":
        monkeypatch.setattr(boardsettings, "cost_refused", lambda *_: True)
        expected = messages.TEAMREVIEW_NOT_FREE.format(type=agent_type.name)
    elif reason == "logged_out":
        monkeypatch.setattr(boardsettings, "check_status", lambda *_: "logged_out")
        expected = messages.TEAMREVIEW_LOGGED_OUT.format(harness=harness)
    elif reason == "limit":
        episode = {"id": f"{harness}-1", "cause": "weekly limit"}
        monkeypatch.setattr(boardsettings, "limit_blocks", lambda project: {harness: episode})
        expected = messages.TEAMREVIEW_LIMITED.format(harness=harness,
                                                      reason=boardsettings.limit_text(episode, harness))
    elif reason == "rejected":
        monkeypatch.setattr(boardsettings, "check_status", lambda *_: "rejected")
        expected = messages.TEAMREVIEW_MODEL_REJECTED.format(harness=harness)
    facts = teamreview.facts(project, boardsettings.TEAMREVIEW, True, reserve=True)
    assert teamreview.unavailable(project, agent_type, facts) == expected


def test_with_prompt_wraps_the_command(tmp_path):
    argv = teamreview.with_prompt(["codex", "-x"], tmp_path / "prompt")
    assert argv == ["bash", str(teamreview.WRAPPER), str((tmp_path / "prompt").resolve()), "--", "codex", "-x"]


@pytest.mark.parametrize("skipped_phase", ["analysis", "impl"])
@pytest.mark.parametrize("use_default", [True, False])
def test_skip_option_per_phase(agents, skipped_phase, use_default, tmp_path, monkeypatch):
    fake_harnesses(tmp_path, monkeypatch)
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
            assert result["skipped"] is None and [entry["type"] for entry in result["teammates"]] == [CLAUDE, CODEX]


def test_teamreview_wrapper_redirects_prompt_to_stdin_and_preserves_exit_code(agents, tmp_path, monkeypatch):
    fake_harnesses(tmp_path, monkeypatch)
    _, agent = activate(agents, "analysis", kind="merge_request")
    prompt = tmp_path / "a prompt with 'single' and \"double\" quotes.md"
    data = "Review café.\r\nSecond line".encode()
    prompt.write_bytes(data)
    result = agent.ok("teamreview", "--file", os.path.relpath(prompt, agent.worktree))
    assert result["skipped"] is None and result["timeout_seconds"] == 900
    admin = teamreview._registration(agents.project, Path(result["cwd"]))
    assert admin is not None
    combined = admin / teamreview.PROMPT_NAME
    [_, codex] = result["teammates"]
    argv = codex["argv"]
    assert argv[:1] == ["bash"] and argv[2:6] == [str(combined), "--", "codex", "exec"]
    assert all(teammate["argv"][2] == str(combined) for teammate in result["teammates"])
    assert shlex.split(codex["display"]) == argv
    run = subprocess.run(argv, cwd=result["cwd"], capture_output=True, timeout=5)
    preamble = messages.TEAMREVIEW_PREAMBLE.format(budget=10, minutes=15)
    for rule in ("disposable copy", "no file edits", "commits", "pushes", "no kankan commands",
                 "run the tests", "within 10 minute(s) of starting", "review is incomplete",
                 "15-minute time limit", "answer not given by then is lost", "files the request names"):
        assert rule in preamble
    assert preamble.endswith("\n\n")
    expected = preamble.encode() + data
    assert run.returncode == 23 and run.stdout == os.fsencode(result["cwd"]) + b"\n" + expected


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
def test_prepare_rechecks_after_copy_without_holding_project_lock(agents, monkeypatch, tmp_path, change, status):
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

    prompt = tmp_path / "prompt"
    prompt.write_text("review")
    monkeypatch.setattr(teamreview.shutil, "copy2", copy_and_interrupt)
    assert agent.run("teamreview", "--file", str(prompt))[1]["status"] == status
    assert not list(agent.worktree.parent.glob("teamreview-*"))
    assert not list((agent.project.paths.gcd / "worktrees").glob("*/" + teamreview.PROMPT_NAME))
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


def combined_path(project, result):
    admin = teamreview._registration(project, Path(result["cwd"]))
    assert admin is not None
    return admin / teamreview.PROMPT_NAME


def test_prompt_budget(agents, tmp_path):
    assert [teamreview.budget_minutes(n) for n in (15, 30, 1)] == [10, 20, 1]
    tune.write_value(agents.project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE,
                     "teamreview_timeout_minutes", "30")
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_bytes(b"request")
    result = agent.ok("teamreview", "--file", str(prompt))
    assert result["timeout_seconds"] == 1800
    assert "within 20 minute(s)" in messages.TEAMREVIEW_PREAMBLE.format(budget=20, minutes=30)
    assert "30-minute time limit" in messages.TEAMREVIEW_PREAMBLE.format(budget=20, minutes=30)
    assert combined_path(agents.project, result).read_bytes() == (
        messages.TEAMREVIEW_PREAMBLE.format(budget=20, minutes=30).encode() + b"request")


def test_prompt_and_result_share_one_timeout_read(agents, tmp_path, monkeypatch):
    setting = agents.project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    tune.write_value(setting, "teamreview_timeout_minutes", "30")
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_bytes(b"request")
    original = teamreview._write_prompt

    def write_then_retune(project, path, data, minutes):
        target = original(project, path, data, minutes)
        tune.write_value(setting, "teamreview_timeout_minutes", "45")
        return target

    monkeypatch.setattr(teamreview, "_write_prompt", write_then_retune)
    result = agent.ok("teamreview", "--file", str(prompt))
    assert result["timeout_seconds"] == 1800
    assert combined_path(agents.project, result).read_bytes() == (
        messages.TEAMREVIEW_PREAMBLE.format(budget=20, minutes=30).encode() + b"request")


@pytest.mark.parametrize("kind", ["missing", "directory", "fifo", "symlink_loop"])
@pytest.mark.parametrize("previous", [False, True])
def test_unreadable_prompt_preserves_snapshot(agents, tmp_path, monkeypatch, kind, previous):
    _, agent = activate(agents)
    snapshot = agent.worktree.parent / (teamreview.PREFIX + agent.instance)
    if previous:
        teamreview.snapshot(agents.project, agent.instance)
        (snapshot / "sentinel").write_text("keep")
    prompt = tmp_path / "prompt"
    if kind == "directory":
        prompt.mkdir()
    elif kind == "fifo":
        os.mkfifo(prompt)
    elif kind == "symlink_loop":
        other = tmp_path / "other"
        prompt.symlink_to(other)
        other.symlink_to(prompt)
    original_open = os.open
    opened = []

    def record_open(path, *args, **kwargs):
        opened.append(os.fspath(path))
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(teamreview.os, "open", record_open)
    _, result = agent.run("teamreview", "--file", str(prompt))
    assert str(prompt) not in opened
    assert result["status"] == "needs_action"
    assert str(prompt) in result["message"]
    if kind in ("directory", "fifo"):
        assert result["message"] == messages.TEAMREVIEW_PROMPT_UNREADABLE.format(
            path=prompt, error="not a regular file")
    if previous:
        assert (snapshot / "sentinel").read_text() == "keep"
    else:
        assert not snapshot.exists()


@pytest.mark.parametrize("failure", ["open", "write"])
def test_prompt_write_failure_removes_snapshot(agents, tmp_path, monkeypatch, failure):
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    original_open = os.open
    original_fdopen = os.fdopen
    opened = []

    def fail_prompt(path, flags, *args, **kwargs):
        if Path(path).name == teamreview.PROMPT_NAME:
            if failure == "open":
                raise OSError("injected write failure")
            fd = original_open(path, flags, *args, **kwargs)
            opened.append(fd)
            return fd
        return original_open(path, flags, *args, **kwargs)

    class FailingHandle:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def write(self, data):
            raise OSError("injected write failure")

    def fail_write(fd, *args, **kwargs):
        if opened and fd == opened[-1]:
            return FailingHandle()
        return original_fdopen(fd, *args, **kwargs)

    monkeypatch.setattr(teamreview.os, "open", fail_prompt)
    monkeypatch.setattr(teamreview.os, "fdopen", fail_write)
    _, result = agent.run("teamreview", "--file", str(prompt))
    assert result["status"] == "internal_error"
    assert result["message"] == messages.TEAMREVIEW_COPY_FAILED.format(error="injected write failure")
    assert not (agent.worktree.parent / (teamreview.PREFIX + agent.instance)).exists()
    if failure == "write":
        assert opened
        with pytest.raises(OSError) as exc:
            os.fstat(opened[0])
        assert exc.value.errno == errno.EBADF


def test_prompt_cleanup_and_replacement(agents, tmp_path):
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_text("first")
    first = agent.ok("teamreview", "--file", str(prompt))
    combined = combined_path(agents.project, first)
    assert combined.read_bytes().endswith(b"first")
    assert not list(Path(first["cwd"]).rglob(teamreview.PROMPT_NAME))
    assert gitutil.out(agent.worktree, ["status", "--porcelain"]) == ""
    prompt.write_text("second")
    second = agent.ok("teamreview", "--file", str(prompt))
    replacement = combined_path(agents.project, second)
    assert replacement.read_bytes().endswith(b"second")
    assert teamreview.remove_snapshot(agents.project, agent.instance)
    assert not replacement.exists()


def test_skipped_round_keeps_prompt_until_cleanup(agents, tmp_path):
    card, agent = activate(agents, "analysis")
    item = "skip teamreview in analysis"
    checklists.ensure_items(agents.project.board, agents.project.trello.card(card["id"]),
                            checklists.WORKFLOW, [(item, True)])
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    result = agent.ok("teamreview", "--file", str(prompt))
    combined = combined_path(agents.project, result)
    assert result["skipped"] == item and result["teammates"] == []
    assert combined.is_file()
    assert teamreview.remove_snapshot(agents.project, agent.instance)
    assert not combined.exists()


@pytest.mark.parametrize("kind", ["file", "symlink"])
def test_prompt_mode_and_existing_target_refused(agents, tmp_path, monkeypatch, kind):
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    first = agent.ok("teamreview", "--file", str(prompt))
    combined = combined_path(agents.project, first)
    assert stat.S_ISREG(combined.stat().st_mode)
    assert stat.S_IMODE(combined.stat().st_mode) == 0o600
    original = teamreview._write_prompt

    def occupied(project, path, data, minutes):
        admin = teamreview._registration(project, path)
        assert admin is not None
        target = admin / teamreview.PROMPT_NAME
        if kind == "symlink":
            target.symlink_to(prompt)
        else:
            target.write_text("occupied")
        return original(project, path, data, minutes)

    monkeypatch.setattr(teamreview, "_write_prompt", occupied)
    _, result = agent.run("teamreview", "--file", str(prompt))
    assert result["status"] == "internal_error"
    assert result["message"].startswith(messages.TEAMREVIEW_COPY_FAILED.format(error=""))
    assert not Path(first["cwd"]).exists()
    assert prompt.read_text() == "request"


def test_devin_needs_prompt(agents, agent_path, tmp_path, monkeypatch):
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    fake_harnesses(tmp_path, monkeypatch)
    enable_devin(agent_path)
    adapters = boardsettings.adapters_for(agents.project)
    devin = parse_type("devin-gpt63astra-medium", adapters)
    codex = parse_type("codex-gpt61sol-high", adapters)
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [devin, codex])
    _, agent = activate(agents, "analysis")
    result = agent.ok("teamreview")
    assert [t["type"] for t in result["teammates"]] == [codex.name]
    assert result["teammates"][0]["argv"][:2] == ["codex", "exec"]
    assert messages.TEAMREVIEW_NEEDS_PROMPT.format(type=devin.name) in result["notes"]
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    result = agent.ok("teamreview", "--file", str(prompt))
    assert [t["type"] for t in result["teammates"]] == [devin.name, codex.name]
    assert all(t["argv"][2] == str(combined_path(agents.project, result)) for t in result["teammates"])


@pytest.mark.parametrize("dangerous", [True, False])
def test_devin_override_without_prompt(agents, agent_path, tmp_path, monkeypatch, dangerous):
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    project = agents.project
    tune_dir = project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    command = ["devin", "--permission-mode", "dangerous" if dangerous else "normal", "--model", "{model}", "-p"]
    (tune_dir / "agents.json").write_text(json.dumps({"devin": {"teamreview": command}}))
    devin = parse_type("devin-gpt63astra-medium", boardsettings.adapters_for(project))
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [devin])
    result = teamreview.teammates(project)
    if dangerous:
        assert result.teammates == []
        assert messages.TEAMREVIEW_NEEDS_PROMPT.format(type=devin.name) in result.notes
    else:
        assert [t.argv for t in result.teammates] == [["devin", "--permission-mode", "normal",
                                                     "--model", devin.model, "-p"]]


@pytest.mark.parametrize("access", [[], ["--custom-full"]])
def test_devin_full_access_override_keeps_the_shipped_command_skipped(agents, agent_path, tmp_path, monkeypatch, access):
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    project = agents.project
    shipped = adapters.load_adapter(project.main_checkout, "devin")
    override = {"full_access": access, **{key: [*getattr(shipped, key), *access]
                                         for key in ("command", "partner", "partner_continue")}}
    tune_dir = project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"devin": override}))
    adapter = adapters.load_adapter(project.main_checkout, "devin")
    assert adapter.teamreview == shipped.teamreview
    assert not adapters.has_full_access(adapter, adapter.teamreview)
    devin = parse_type("devin-gpt63astra-medium", boardsettings.adapters_for(project))
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [devin])

    result = teamreview.teammates(project)
    assert result.teammates == []
    assert messages.TEAMREVIEW_NEEDS_PROMPT.format(type=devin.name) in result.notes

    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    result = teamreview.teammates(project, prompt)
    assert [t.type for t in result.teammates] == [devin.name]


def test_devin_custom_full_access_override_skips_custom_teamreview_without_prompt(agents, agent_path, tmp_path,
                                                                                  monkeypatch):
    from kankan.model_catalog import parse_type
    from tests.helpers import enable_devin
    enable_devin(agent_path)
    project = agents.project
    shipped = adapters.load_adapter(project.main_checkout, "devin")
    access = ["--custom-full"]
    override = {"full_access": access, **{key: [*getattr(shipped, key), *access]
                                         for key in ("command", "partner", "partner_continue")},
                "teamreview": ["devin", *access, "--model", "{model}", "-p"]}
    tune_dir = project.main_checkout / "kankan.tune"
    tune_dir.mkdir(exist_ok=True)
    (tune_dir / "agents.json").write_text(json.dumps({"devin": override}))
    adapter = adapters.load_adapter(project.main_checkout, "devin")
    assert not adapters.has_shipped_full_access("devin", adapter.teamreview)
    assert adapters.has_full_access(adapter, adapter.teamreview)
    devin = parse_type("devin-gpt63astra-medium", boardsettings.adapters_for(project))
    monkeypatch.setattr(boardsettings, "teammates", lambda project: [devin])

    result = teamreview.teammates(project)
    assert result.teammates == []
    assert messages.TEAMREVIEW_NEEDS_PROMPT.format(type=devin.name) in result.notes

    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    result = teamreview.teammates(project, prompt)
    assert [t.type for t in result.teammates] == [devin.name]


@pytest.mark.parametrize("error_type", [RuntimeError, OSError])
def test_prepare_cleans_snapshot_on_unexpected_exception(agents, tmp_path, monkeypatch, error_type):
    _, agent = activate(agents, "analysis")
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    error = error_type("injected teammate failure")

    def fail(*args, **kwargs):
        raise error

    from kankan import agentcmds
    agent.env()
    ctx = agentcmds.context("teamreview", project=agents.project)
    monkeypatch.setattr(teamreview, "teammates", fail)
    with pytest.raises(error_type) as exc:
        teamreview.prepare(ctx, prompt)
    assert exc.value is error
    assert not (agent.worktree.parent / (teamreview.PREFIX + agent.instance)).exists()


def test_a_paused_harness_is_no_teammate(agents, tmp_path, monkeypatch):
    """global-pause T§5: left out with its note, whoever asks, until the pause ends."""
    fake_harnesses(tmp_path, monkeypatch)
    project = agents.project
    always = {"always": {"until": None, "name": None}}
    globalcommands.save(project.paths, {"claude": always, "codex": always})
    callers = []
    for caller in (CLAUDE, CODEX):
        card = agents.fake.add_card(project.cfg.lists["impl"], "Team review")
        callers.append(agents.activate(card, "impl", agent_type=caller))
    for agent in callers:
        result = round_of(agent, tmp_path)
        assert result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE and result["teammates"] == []
        assert result["notes"] == ["claude: paused on the Global Commands card",
                                   "codex: paused on the Global Commands card"]
    globalcommands.save(project.paths, {})
    for agent in callers:
        result = round_of(agent, tmp_path)
        assert result["notes"] == [] and [mate["type"] for mate in result["teammates"]] == [CLAUDE, CODEX]


# ---------------------------------------------------------------------- the usage reserve (usage-reserve F§5, T§7)

DEVIN_FREE = "devin-swe21-medium"


def reserve_on(project, *harnesses):
    """The `reserve ...` items of ``harnesses`` ticked, as the dispatcher records it."""
    atomic_write_json(globalcommands.state_path(project.paths), {"pauses": {}, "reserves": sorted(harnesses)})


def reading(project, harness, used, resets_in=7200):
    """A fresh reading of ``harness``: ``used`` percent of the short window; returns the window's reset."""
    at = clock.now().timestamp()
    reset = int(at) + resets_in
    adapter = boardsettings.adapters_for(project)[harness]
    usage._store(usage.cache_key(adapter), {"short": {"name": "5h", "used": used, "resets_at": reset},
                                            "week": {"name": "week", "used": 20, "resets_at": reset + 86400},
                                            "at": at, "tried_at": at, "error": None})
    return reset


def reserve_setup(agents, tmp_path, monkeypatch, agent_path, *ticked):
    from tests.helpers import enable_devin
    fake_harnesses(tmp_path, monkeypatch)
    enable_devin(agent_path)
    select(agents.project, *ticked)
    card = agents.fake.add_card(agents.project.cfg.lists["analysis"], "Team review")
    return agents.activate(card, "analysis", agent_type=CODEX)


def test_a_reserved_harness_is_no_teammate_and_the_note_says_why_but_a_free_type_is_asked(
        agents, agent_path, tmp_path, monkeypatch):
    """usage-reserve F§8 test 15: a Codex analyst asks Codex and the free Devin type only."""
    agent = reserve_setup(agents, tmp_path, monkeypatch, agent_path, CLAUDE_MATE[0], CODEX, DEVIN_FREE)
    reset = reading(agents.project, "claude", 85)
    reading(agents.project, "devin", 85)  # a free type does not use the allowance
    reserve_on(agents.project, "claude", "devin")
    result = round_of(agent, tmp_path)
    assert result["skipped"] is None
    assert sorted(mate["type"] for mate in result["teammates"]) == sorted([CODEX, DEVIN_FREE])
    assert result["notes"] == [messages.TEAMREVIEW_LIMITED.format(
        harness="claude", reason=messages.reserved_reason(80, reset - 1800))]


@pytest.mark.parametrize("used", [85, 100])
def test_team_review_is_skipped_when_the_only_teammate_is_reserved_or_used_up(
        agents, agent_path, tmp_path, monkeypatch, used):
    """usage-reserve F§8 test 15, also with the harness used up and its item ticked."""
    agent = reserve_setup(agents, tmp_path, monkeypatch, agent_path, CLAUDE_MATE[0])
    reset = reading(agents.project, "claude", used)
    reserve_on(agents.project, "claude")
    result = round_of(agent, tmp_path)
    reason = messages.used_up_reason(reset) if used == 100 else messages.reserved_reason(80, reset - 1800)
    assert result["teammates"] == [] and result["skipped"] == messages.TEAMREVIEW_NO_TEAMMATE
    assert result["notes"] == [f"claude: {reason}"]


@pytest.mark.parametrize("used", [85, 100])
def test_with_the_reserve_item_unticked_teammates_are_chosen_as_before(agents, agent_path, tmp_path, monkeypatch, used):
    """usage-reserve F§5: neither a reserve nor a used-up harness leaves a teammate out."""
    agent = reserve_setup(agents, tmp_path, monkeypatch, agent_path, CLAUDE_MATE[0])
    reading(agents.project, "claude", used)
    result = round_of(agent, tmp_path)
    assert result["notes"] == [] and [mate["type"] for mate in result["teammates"]] == [CLAUDE_MATE[0]]


def analysis_round(agents, tmp_path, monkeypatch, *, held):
    fake_harnesses(tmp_path, monkeypatch)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude-store"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / "codex-store"))
    card, agent = activate(agents, "analysis")
    if held:  # what the launcher does when it gives the task
        costs.begin(agents.project.paths, agent.state().task, agent.instance, "claude", os.environ)
    prompt = tmp_path / "prompt"
    prompt.write_text("request")
    return card, agent, agent.ok("teamreview", "--file", str(prompt))


def test_a_recorded_round_lets_the_teammates_save_their_conversations(agents, tmp_path, monkeypatch):
    """card-cost T§5.2: without the unsaved arguments, the prompt wrapper kept."""
    card, _, result = analysis_round(agents, tmp_path, monkeypatch, held=True)
    claude, codex = result["teammates"]
    assert claude["argv"][:2] == ["bash", str(teamreview.WRAPPER)] and codex["argv"][:2] == claude["argv"][:2]
    assert "--no-session-persistence" not in claude["argv"] and "--ephemeral" not in codex["argv"]
    assert shlex.split(claude["display"]) == claude["argv"]
    ledger = costs.load(agents.project.paths, card["id"])
    [entry] = ledger["rounds"]
    assert [mate["harness"] for mate in entry["teammates"]] == ["claude", "codex"] and entry["cwd"] == result["cwd"]


def test_a_round_that_cannot_be_recorded_keeps_the_unsaved_arguments(agents, tmp_path, monkeypatch):
    _, _, result = analysis_round(agents, tmp_path, monkeypatch, held=False)
    claude, codex = result["teammates"]
    assert "--no-session-persistence" in claude["argv"] and "--ephemeral" in codex["argv"]


@pytest.mark.parametrize("name", ["agy-geminihelium-high", "agy3p-opus55-high"])
def test_analysis_teamreview_reads_the_agy_response(agents, agent_path, tmp_path, monkeypatch, name):
    from tests.helpers import enable_agy

    enable_agy(agent_path)
    select(agents.project, name)
    captured = tmp_path / "captured-prompt.json"
    scenario = tmp_path / "agy-teamreview.json"
    scenario.write_text(json.dumps({"agy": {"stream_response": "review response", "stream_prompt": str(captured)}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))
    _, agent = activate(agents, "analysis")
    result = round_of(agent, tmp_path)
    [teammate] = result["teammates"]
    assert teammate["type"] == name
    answer = subprocess.run(teammate["argv"], cwd=result["cwd"], capture_output=True, timeout=30, text=True)
    assert answer.returncode == 0 and answer.stdout == "review response"
    assert "request" in json.loads(captured.read_text())["message"]["content"]
