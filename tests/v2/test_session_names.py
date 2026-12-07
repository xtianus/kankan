"""tmux session names and the hidden prefix (agents technical §4.3; operations functional §10 tests 15 and 19)."""
import re
import shutil

import pytest

from kankan.errors import KankanError, Status
from kankan.v2 import instances, tmux_names
from kankan.v2.instancestate import load_state, update_state
from tests.v2.helpers import bind_project_v2, write_settings

# `airesumer.sh` monitors a session when its name starts with one of its `SESSION_PREFIXES` (`session_monitored`);
# it then looks for an agent among the processes of the session's panes (`agent_running`)
AIRESUMER_PREFIXES = ("ai-", "kk-")


def monitored(session: str) -> bool:
    return session.startswith(AIRESUMER_PREFIXES)


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return bind_project_v2(git_repo, fake_trello, monkeypatch)


def settings_with(project, prefix):
    write_settings(project.main_checkout, {"session_prefix": prefix})
    return project.settings


# ---------------------------------------------------------------- names

def test_session_names(project):
    settings = project.settings
    assert settings.get("session_prefix") == "kk-"
    assert tmux_names.session_name(settings, "proj", "impl-claude-1") == "kk-proj-impl-claude-1"
    assert tmux_names.dispatcher_session("proj") == "kankan-proj"
    assert tmux_names.login_session(settings, "proj", "claude") == "kkx-proj-login-claude"
    assert tmux_names.probe_session(settings, "proj", "codex") == "kkx-proj-probe-codex"
    assert tmux_names.resolve_session(settings, "proj", "Ab12Cd34") == "kkx-proj-resolve-Ab12Cd34"
    starting = tmux_names.session_name(settings, "proj", "review-claude-2", starting=True)
    assert re.fullmatch(r"kkx-proj-review-claude-2-starting-[0-9a-f]{6}", starting)
    assert starting != tmux_names.session_name(settings, "proj", "review-claude-2", starting=True)  # random suffix


def test_project_name_is_sanitized(project):
    assert tmux_names.sanitize_project("my proj.v2:x") == "my_proj_v2_x"
    assert tmux_names.sanitize_project("kept_1-ok") == "kept_1-ok"
    settings = project.settings
    assert tmux_names.session_name(settings, "studio.ghezzi.net", "impl-claude-1") == "kk-studio_ghezzi_net-impl-claude-1"
    assert tmux_names.dispatcher_session("studio.ghezzi.net") == "kankan-studio_ghezzi_net"
    assert tmux_names.login_session(settings, "a b", "claude") == "kkx-a_b-login-claude"


def test_the_prefix_is_a_setting(project):
    settings = settings_with(project, "ai-")
    assert tmux_names.session_name(settings, "proj", "impl-claude-1") == "ai-proj-impl-claude-1"
    assert tmux_names.login_session(settings, "proj", "claude") == "aix-proj-login-claude"
    assert tmux_names.probe_session(settings, "proj", "claude") == "aix-proj-probe-claude"
    assert tmux_names.resolve_session(settings, "proj", "Ab12Cd34") == "aix-proj-resolve-Ab12Cd34"
    assert tmux_names.session_name(settings, "proj", "impl-claude-1", starting=True).startswith("aix-proj-")


def test_an_invalid_prefix_is_a_config_error(project):
    settings = settings_with(project, "kk")  # no `-`
    for call in (lambda: tmux_names.session_name(settings, "proj", "impl-claude-1"),
                 lambda: tmux_names.login_session(settings, "proj", "claude"),
                 lambda: tmux_names.resolve_session(settings, "proj", "Ab12Cd34")):
        with pytest.raises(KankanError) as exc:
            call()
        assert exc.value.status == Status.CONFIG_ERROR
    assert tmux_names.dispatcher_session("proj") == "kankan-proj"  # does not use the prefix


def test_an_instance_name_that_is_no_instance_makes_no_session_name(project):
    with pytest.raises(KankanError) as exc:
        tmux_names.session_name(project.settings, "proj", "claude-1")  # a version-1 seat
    assert exc.value.status == Status.USAGE_ERROR


PREFIXES = ["kk-", "ai-", "x-", "_-", "K-", "a1-", "kkx-", "kk_x-", "xx-", "A_b9-", "0-", "kk_-"]


@pytest.mark.parametrize("prefix", PREFIXES)
def test_hidden_prefix_never_starts_with_prefix(prefix):
    hidden = tmux_names.hidden_prefix(prefix)
    assert hidden == prefix[:-1] + "x-"
    assert not hidden.startswith(prefix)
    assert re.fullmatch(r"[A-Za-z0-9_]+-", hidden)  # still a valid prefix, so it hides again consistently
    assert not tmux_names.hidden_prefix(hidden).startswith(hidden)


def test_hidden_prefix_examples():
    assert tmux_names.hidden_prefix("kk-") == "kkx-"
    assert tmux_names.hidden_prefix("ai-") == "aix-"


@pytest.mark.parametrize("prefix", ["", "-", "kk", "k-k-", "k k-", "kk--", "kk-\n", "kk.-", "é-"])
def test_hidden_prefix_refuses_an_invalid_prefix(prefix):
    with pytest.raises(KankanError) as exc:
        tmux_names.hidden_prefix(prefix)
    assert exc.value.status == Status.CONFIG_ERROR


# ---------------------------------------------------------------- airesumer.sh (operations functional §10 test 19)

@pytest.mark.parametrize("prefix", ["kk-", "ai-"])
def test_airesumer_session_matching_both_prefixes(project, prefix):
    """The sessions `airesumer.sh` monitors are the agents' (`kk-…`, or `ai-…` with that prefix set); kankan's other
    sessions are not: those that run an agent (starting, login, probe, resolve) hide behind `<prefix>x-`, and the
    dispatcher's pane runs no agent. Tested on the names, so it does not depend on the installed script."""
    settings = settings_with(project, prefix)
    instance = tmux_names.session_name(settings, "proj", "impl-claude-1")
    assert instance == f"{prefix}proj-impl-claude-1" and monitored(instance)
    hidden = [tmux_names.session_name(settings, "proj", "impl-claude-1", starting=True),
              tmux_names.login_session(settings, "proj", "claude"), tmux_names.probe_session(settings, "proj", "codex"),
              tmux_names.resolve_session(settings, "proj", "Ab12Cd34")]
    assert all(name.startswith(prefix[:-1] + "x-") for name in hidden)
    assert not any(monitored(name) for name in hidden)
    assert not monitored(tmux_names.dispatcher_session("proj"))
    for project_name in ("proj", "kk", "ai", "x", "a b"):  # no project name makes a hidden session monitored
        assert not monitored(tmux_names.login_session(settings, project_name, "claude"))
        assert not monitored(tmux_names.dispatcher_session(project_name))
    assert monitored(tmux_names.session_name(settings, "kk", "impl-claude-1"))


def test_airesumer_monitors_kankan_agents_even_when_the_prefix_changed(project):
    """A session keeps its name when the prefix setting changes (the next session started uses the new one): both
    spellings are monitored as long as they are `ai-` or `kk-`, and neither hidden spelling is."""
    old = tmux_names.session_name(settings_with(project, "kk-"), "proj", "impl-claude-1")
    new = tmux_names.session_name(settings_with(project, "ai-"), "proj", "impl-claude-1")
    assert old != new and monitored(old) and monitored(new)


# ---------------------------------------------------------------- finding sessions, names taken (§4.3)

@pytest.mark.tmux
def test_name_taken_by_other_clone_is_config_error(project, tmux_server, tmp_path):
    wanted = tmux_names.session_name(project.settings, project.paths.project, "impl-claude-1")
    tmux_names.check_name_free(tmux_server, wanted, project.paths.repo)  # nobody has it
    tmux_server.new_session(wanted, str(tmp_path), ["sleep", "60"])
    tmux_server.set_option(wanted, tmux_names.REPO_OPTION, "/somewhere/else/proj")
    with pytest.raises(KankanError) as exc:
        tmux_names.check_name_free(tmux_server, wanted, project.paths.repo)
    assert exc.value.status == Status.CONFIG_ERROR  # the supervisor does not restart a launcher refused like this
    assert wanted in exc.value.message and "/somewhere/else/proj" in exc.value.message
    assert "project_name" in exc.value.message
    # this clone's own session of that name is not a collision (the launcher renames its own pane's session)
    tmux_server.set_option(wanted, tmux_names.REPO_OPTION, str(project.paths.repo))
    tmux_names.check_name_free(tmux_server, wanted, project.paths.repo)


@pytest.mark.tmux
def test_name_taken_by_nobody_is_config_error(project, tmux_server, tmp_path):
    wanted = tmux_names.session_name(project.settings, project.paths.project, "impl-claude-1")
    tmux_server.new_session(wanted, str(tmp_path), ["sleep", "60"])  # the user's own session: no @kankan_repo
    with pytest.raises(KankanError) as exc:
        tmux_names.check_name_free(tmux_server, wanted, project.paths.repo)
    assert exc.value.status == Status.CONFIG_ERROR
    assert wanted in exc.value.message and "project_name" in exc.value.message


@pytest.mark.tmux
def test_sessions_are_found_by_their_option_not_by_name(project, tmux_server, tmp_path):
    repo = str(project.paths.repo)
    mine = {tmux_names.session_name(project.settings, "proj", "impl-claude-1"),
            tmux_names.login_session(project.settings, "proj", "claude"),
            "renamed-by-an-old-prefix-impl-claude-2"}  # a prefix change loses no session
    for name in mine:
        tmux_server.new_session(name, str(tmp_path), ["sleep", "60"])
        tmux_server.set_option(name, tmux_names.REPO_OPTION, repo)
    tmux_server.new_session("kk-proj-impl-claude-9", str(tmp_path), ["sleep", "60"])  # same name pattern, not ours
    tmux_server.set_option("kk-proj-impl-claude-9", tmux_names.REPO_OPTION, "/other/clone")
    tmux_server.new_session("kk-proj-impl-claude-8", str(tmp_path), ["sleep", "60"])  # no option at all
    assert set(tmux_names.project_sessions(tmux_server, repo)) == mine


# ---------------------------------------------------------------- two projects (operations functional §10 test 15)

@pytest.fixture
def two_projects(git_repo, fake_trello, tmp_path, monkeypatch):
    other = tmp_path / "coding" / "other"
    shutil.copytree(git_repo, other, symlinks=True)  # before either is bound
    first = bind_project_v2(git_repo, fake_trello, monkeypatch)
    second = bind_project_v2(other, fake_trello, monkeypatch)
    assert first.paths.project == "proj" and second.paths.project == "other"
    return first, second


@pytest.mark.tmux
def test_same_instance_names_in_two_projects_do_not_interfere(two_projects, tmux_server, tmp_path, monkeypatch):
    monkeypatch.setattr(instances, "KILL_GRACE", 0.5)
    first, second = two_projects
    name = "impl-claude-1"
    leases = {}
    for project in (first, second):
        instances.create(project, name, "claude-opus55-high")
        leases[project.paths.project] = instances.occupy(project, name)
    # each project has its own lease, flock, state and worktree: the same instance name never collides
    assert leases["proj"].session != leases["other"].session
    assert first.paths.kankan_dir != second.paths.kankan_dir
    assert instances.liveness(first, name) == instances.liveness(second, name) == "alive"
    instances.release(first, leases["proj"])
    assert instances.liveness(first, name) == "free" and instances.liveness(second, name) == "alive"
    assert instances.verify_owner(second, name, leases["other"].session).oid == leases["other"].ref_oid
    update_state(first.paths, name, lambda state: setattr(state, "launcher_state", "idle"))
    assert load_state(first.paths, name).launcher_state == "idle"
    assert load_state(second.paths, name).launcher_state is None
    assert instances.ensure_worktree(first, name) != instances.ensure_worktree(second, name)
    # and their tmux sessions differ, each found by its own clone
    sessions = {}
    for project in (first, second):
        session = tmux_names.session_name(project.settings, project.paths.project, name)
        sessions[project.paths.project] = session
        tmux_server.new_session(session, str(tmp_path), ["sleep", "60"])
        tmux_server.set_option(session, tmux_names.REPO_OPTION, str(project.paths.repo))
    assert sessions == {"proj": "kk-proj-impl-claude-1", "other": "kk-other-impl-claude-1"}
    assert tmux_names.project_sessions(tmux_server, first.paths.repo) == ["kk-proj-impl-claude-1"]
    assert tmux_names.project_sessions(tmux_server, second.paths.repo) == ["kk-other-impl-claude-1"]
    for project in (first, second):  # each launcher finds its own name free of any collision
        tmux_server.kill_session(sessions[project.paths.project])
        tmux_names.check_name_free(tmux_server, sessions[project.paths.project], project.paths.repo)
