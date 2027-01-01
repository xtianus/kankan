"""`kankan doctor` of version 0.2 (operations technical §4): the board repairs (lists, setting cards, `Instructions`
and `Alerts`), the `kankan.tune` checks, the integration branches, the older caches, the autostart unit, and the
promise of `--no-fix`, `--offline` and a board of another version: nothing written."""

import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from kankan import cli, gitutil
from kankan import adapters, agents_up, boardsettings, build, config, dispatcher, doctor, instances, messages
from kankan import settings_setup, suiteturns, tune
from kankan.config import save_config
from kankan.errors import KankanError, Status
from kankan.trello import TrelloClient
from tests.helpers import bind_project, checklist_types, enable_agy, enable_devin

OPUS = "claude-opus55-medium"
CODEX = "codex-gpt61sol-high"
AGENTS = {"phases": {"analysis": [{"type": OPUS, "max": 1}],
                     "impl": [{"type": OPUS, "max": 2}, {"type": CODEX, "max": 1}],
                     "review": [{"type": CODEX, "max": 1}], "integration": [{"type": OPUS, "max": 1}]},
          "teamreview": [], "order": ["analysis", "impl", "review", "integration"]}


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    cfg = json.loads(json.dumps(AGENTS))
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    settings_setup.apply_seeds(project, cfg, None, named=("analysis", "impl", "review", "integration"))
    # the machine's checks run real programs (`claude auth status`, `loginctl`): tested on their own
    monkeypatch.setattr(doctor, "machine_checks", lambda *args: [])
    checks = []
    monkeypatch.setattr(boardsettings, "run_checks",
                        lambda project, force=False, checked=None: checks.append(force) or {})
    project.model_checks = checks
    return project


def collected(function, *args):
    """The findings ``function`` reports through its last argument."""
    checks = []
    function(*args, checks.append)
    return checks


def by_name(checks, name):
    return [check for check in checks if check.name == name]


def statuses(checks, name):
    return [check.status for check in by_name(checks, name)]


def writes(requests):
    return [request for request in requests if request[0] != "GET"]


def board_cards(fake, project, name):
    return [card for card in fake.state["cards"].values()
            if card["idBoard"] == project.cfg.board_id and card["name"] == name and not card["closed"]]


def tune_files(project):
    folder = project.main_checkout / tune.TUNE_DIR
    return {str(path): path.read_bytes() for path in sorted(folder.rglob("*")) if path.is_file()}


def local_state(project):
    """The refs and kankan's state files (not its caches nor its log)."""
    refs = gitutil.out(project.paths.repo, ["for-each-ref", "--format=%(refname) %(objectname)"])
    root = project.paths.kankan_dir
    files = {path.name: path.read_bytes() for path in sorted(root.glob("*.json")) if path.is_file()
             and "cache" not in path.name}
    return refs, files


def merged_days_ago(project, days):
    """A first-parent merge on the default integration branch, committed ``days`` ago and not in the user branch."""
    repo = project.paths.repo
    stamp = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S+00:00")
    env = {**os.environ, "GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}
    tree = gitutil.out(repo, ["rev-parse", "main^{tree}"])
    side = subprocess.run(["git", "commit-tree", tree, "-p", "main", "-m", "card work"], cwd=repo, env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    merge = subprocess.run(["git", "commit-tree", tree, "-p", "kankan-agents", "-p", side, "-m", "merge card"],
                           cwd=repo, env=env, capture_output=True, text=True, check=True).stdout.strip()
    gitutil.out(repo, ["update-ref", "refs/heads/kankan-agents", merge])


def test_doctor_recreates_archived_list_setting_card_instructions(project, fake_trello):
    """Operations F§10 test 5: an archived workflow list is restored under its ID, a deleted setting card recreated
    with the value in force, the `Instructions` and `Alerts` cards created, the hook and the excludes installed,
    `config.local.properties` ignored again; the model checks run outside the locks."""
    analysis = project.cfg.lists["analysis"]
    fake_trello.state["lists"][analysis]["closed"] = True
    [impl] = board_cards(fake_trello, project, "Implementation Agents")
    fake_trello.user_delete(impl["id"])
    ignore = project.main_checkout / tune.TUNE_DIR / ".gitignore"
    ignore.write_text("")
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    manual = [check for check in checks if check.status == doctor.MANUAL]
    assert manual == [], manual
    assert fake_trello.state["lists"][analysis]["closed"] is False
    assert config.load_config(project.paths).lists["analysis"] == analysis
    assert statuses(checks, "lists") == [doctor.FIXED]
    assert len(board_cards(fake_trello, project, "Implementation Agents")) == 1
    assert len(board_cards(fake_trello, project, "Instructions")) == 1
    assert len(board_cards(fake_trello, project, messages.ALERTS_TITLE)) == 1
    assert statuses(checks, "instructions-card") == [doctor.FIXED]
    assert statuses(checks, "hook") == [doctor.FIXED] and statuses(checks, "exclude") == [doctor.FIXED]
    assert statuses(checks, "local-ignored") == [doctor.FIXED]
    assert gitutil.run(project.main_checkout, ["check-ignore", "-q", "kankan.tune/config.local.properties"],
                       check=False).returncode == 0
    assert project.model_checks == [False]
    # a second run finds nothing to repair
    again = doctor.run(project.paths.repo, fix=True, online=True)
    assert not [check for check in again if check.status in (doctor.FIXED, doctor.MANUAL)], again


def ticked(fake, card_id):
    """The ticked items of a card, by checklist name."""
    return {checklist["name"]: sorted(checklist_types(checklist))
            for checklist in fake.state["checklists"].values() if checklist["idCard"] == card_id}


def test_doctor_recreates_a_setting_card_with_the_values_in_force(project, fake_trello):
    """Operations F§10 test 5: the recreated setting card has the values in force ticked, not only the card."""
    [impl] = board_cards(fake_trello, project, "Implementation Agents")
    before = ticked(fake_trello, impl["id"])
    assert any(before.values())
    fake_trello.user_delete(impl["id"])
    doctor.run(project.paths.repo, fix=True, online=True)
    [again] = board_cards(fake_trello, project, "Implementation Agents")
    assert ticked(fake_trello, again["id"]) == before


def test_doctor_recreates_a_missing_partner_agents_card(project, fake_trello):
    """strong-weak T§2: a configured project without `Partner Agents` (created before the feature, or deleted) gets
    it from `doctor`, with the saved partners ticked."""
    cfg = dict(project.cfg.agents, partners=[CODEX])
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    [partners] = board_cards(fake_trello, project, "Partner Agents")
    fake_trello.user_delete(partners["id"])
    doctor.run(project.paths.repo, fix=True, online=True)
    [again] = board_cards(fake_trello, project, "Partner Agents")
    assert ticked(fake_trello, again["id"]) == {"claude": [], "codex": [CODEX]}


def test_doctor_recreates_a_deleted_list_and_label_with_new_ids_in_the_config(project, fake_trello):
    """Operations F§10 test 5, T§4: a deleted workflow list and a deleted kankan label are recreated, and their new
    IDs are saved in ``config.json``."""
    review = project.cfg.lists["review"]
    error = project.cfg.labels["error"]
    del fake_trello.state["lists"][review]
    del fake_trello.state["labels"][error]
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert statuses(checks, "lists") == [doctor.FIXED] and statuses(checks, "labels") == [doctor.FIXED]
    saved = config.load_config(project.paths)
    assert saved.lists["review"] not in (review, None) and saved.labels["error"] not in (error, None)
    assert fake_trello.state["lists"][saved.lists["review"]]["name"] == "kk: Review"
    assert fake_trello.state["lists"][saved.lists["review"]]["idBoard"] == project.cfg.board_id
    assert fake_trello.state["labels"][saved.labels["error"]]["name"] == config.LABEL_NAMES["error"]


def test_doctor_board_list_limit_only_during_repair(project, fake_trello, monkeypatch, capsys):
    monkeypatch.chdir(project.paths.repo)
    del fake_trello.state["lists"][project.cfg.lists["review"]]
    fake_trello.inject("POST", "^/1/lists$", "too_many_lists")
    assert cli.main(["doctor", "--no-fix", "--json"]) == 14
    report = json.loads(capsys.readouterr().out)
    [check] = [check for check in report["data"]["checks"] if check["name"] == "lists"]
    assert check["status"] == doctor.MANUAL and "Review" in check["detail"]

    assert cli.main(["doctor", "--json"]) == 14
    error = json.loads(capsys.readouterr().out)
    assert error["status"] == "needs_action"
    assert error["message"].startswith("Too many lists in board:") and "`kk: Review`" in error["message"]
    assert "checks" not in error["data"]


def test_doctor_leaves_list_names_alone(project, fake_trello):
    """The prefix only names the lists kankan creates: a list the user renamed keeps its name."""
    review, analysis = project.cfg.lists["review"], project.cfg.lists["analysis"]
    fake_trello.state["lists"][review]["name"] = "Review"
    fake_trello.state["lists"][analysis]["name"] = "Revisione"
    for fix in (False, True):
        checks = doctor.run(project.paths.repo, fix=fix, online=True)
        assert statuses(checks, "lists") == [doctor.OK]
        assert fake_trello.state["lists"][review]["name"] == "Review"
        assert fake_trello.state["lists"][analysis]["name"] == "Revisione"


def test_doctor_archives_a_login_card_left_without_reason(project, fake_trello):
    """Operations F§10 test 5: a `Login` card with no logged-out harness, no warning and no attempt is archived;
    `--no-fix` only reports it."""
    card = fake_trello.add_card(project.cfg.lists["kankan"], messages.LOGIN_TITLE)
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    assert statuses(checks, "login-card") == [doctor.WARN] and not fake_trello.state["cards"][card["id"]]["closed"]
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert statuses(checks, "login-card") == [doctor.FIXED] and fake_trello.state["cards"][card["id"]]["closed"]


def test_doctor_no_fix_reports_a_missing_setting_card(project, fake_trello):
    """Operations T§4: `--no-fix` reports a missing setting card as a repair to make, and creates nothing."""
    [impl] = board_cards(fake_trello, project, "Implementation Agents")
    fake_trello.user_delete(impl["id"])
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    missing = [check for check in by_name(checks, "setting-cards") if "Implementation Agents" in check.detail]
    assert [check.status for check in missing] == [doctor.MANUAL]
    assert not board_cards(fake_trello, project, "Implementation Agents")


def test_doctor_checks_only_the_configured_harnesses(project, monkeypatch):
    """Operations T§4: "each configured harness": a clone whose phases use Claude only does not check Codex."""
    monkeypatch.undo()  # the fixture's stub of the machine's checks
    monkeypatch.setattr(doctor, "_run", lambda *args, **kwargs: None)
    claude_only = json.loads(json.dumps(AGENTS))
    for phase in claude_only["phases"].values():
        phase[:] = [entry for entry in phase if entry["type"] == OPUS]
    project.cfg.agents = claude_only
    save_config(project.paths, project.cfg)
    names = {check.name for check in doctor.run(project.paths.repo, fix=False, online=False)}
    assert "harness:claude" in names or "adapter:claude" in names
    assert not [name for name in names if name.endswith(":codex")], names
    outside = {check.name for check in collected(doctor.machine_checks, None, False, lambda _q: False, False)}
    assert {"harness:codex", "harness:claude"} <= outside | {name.replace("adapter:", "harness:") for name in outside}


def test_doctor_no_fix_offline_and_another_board_version_write_nothing(project, fake_trello):
    """Operations T§4: `--no-fix` reports the repairs as manual steps and writes neither the board nor a file;
    `--offline` does not call Trello; a board of a newer version is reported with the upgrade step and never
    repaired."""
    analysis = project.cfg.lists["analysis"]
    fake_trello.state["lists"][analysis]["closed"] = True
    (project.main_checkout / tune.TUNE_DIR / "skills-extend" / "readme.md").unlink()
    before = tune_files(project), local_state(project)
    start = len(fake_trello.requests)
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    assert writes(fake_trello.requests[start:]) == []
    assert (tune_files(project), local_state(project)) == before
    assert statuses(checks, "lists") == [doctor.MANUAL]
    assert statuses(checks, "hook") == [doctor.MANUAL]
    assert statuses(checks, "kankan.tune") == [doctor.WARN]
    assert project.model_checks == []

    start = len(fake_trello.requests)
    checks = doctor.run(project.paths.repo, fix=True, online=False)
    assert fake_trello.requests[start:] == []
    assert statuses(checks, "board") == [doctor.SKIPPED]

    desc = fake_trello.state["boards"][project.cfg.board_id]["desc"]
    fake_trello.state["boards"][project.cfg.board_id]["desc"] = desc.replace("board-version: 2\n", "board-version: 3\n")
    start = len(fake_trello.requests)
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert writes(fake_trello.requests[start:]) == []
    [version] = by_name(checks, "board-version")
    assert version.status == doctor.MANUAL and version.action == messages.DOCTOR_UPGRADE
    assert fake_trello.state["lists"][analysis]["closed"] is True


def test_doctor_reports_tune_problems_and_stale_integration(project, fake_trello):
    """Skills F§7 and workflow T§16: unknown folders of `kankan.tune` and an empty `SKILL.md` are reported (and
    ignored), a project's own file there is not; the default integration branch with a merge 7 days old not yet in the
    user branch is a warning with the step `git merge <default> on <user>`; a fresh one is not."""
    folder = project.main_checkout / tune.TUNE_DIR
    (folder / "notes").mkdir()
    (folder / "check-version.py").write_text("")
    (folder / "skills-extend" / "kankan-nonsense").mkdir()
    empty = folder / "skills-override" / tune.SKILLS[0] / tune.SKILL_FILE
    empty.write_text("---\nname: x\ndescription: y\n---\n\n")
    merged_days_ago(project, 1)
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    [unknown] = by_name(checks, "kankan.tune-unknown")
    assert "kankan.tune/notes" in unknown.detail and "kankan.tune/skills-extend/kankan-nonsense" in unknown.detail
    assert "check-version.py" not in unknown.detail
    [blank] = by_name(checks, "kankan.tune-empty")
    assert f"skills-override/{tune.SKILLS[0]}/SKILL.md" in blank.detail
    assert statuses(checks, "divergence") == [doctor.OK]
    merged_days_ago(project, 8)
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    [stale] = by_name(checks, "divergence")
    assert stale.status == doctor.WARN and stale.action == "kankan release"
    assert "4 commits ahead of and 0 behind main" in stale.detail and "8 days old" in stale.detail


def test_doctor_reports_invalid_skip_rules_as_a_settings_check(project, fake_trello):
    """review-skip F§8 test 3."""
    path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    path.parent.mkdir(exist_ok=True)
    tune.write_value(path, "skip_objections_when", "likelihood < very unlikely")
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    [problem] = by_name(checks, "settings")
    assert problem.status == doctor.MANUAL
    assert "skip_objections_when" in problem.detail and "likelihood < very unlikely" in problem.detail


def test_doctor_asks_to_rename_the_former_skip_all_tests_key(project, monkeypatch, capsys):
    """Skip-focused-tests F§4 test 10: the former key is reported with its line and the new key, and stays as
    written."""
    path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    path.write_text(path.read_text() + "workflow.skip-all-tests=yes\n")
    line = len(path.read_text().splitlines())
    problem = messages.TUNE_RENAMED_KEY.format(file=f"{tune.TUNE_DIR}/{tune.COMMITTED_FILE}", line=line,
                                               key="workflow.skip-all-tests", new="workflow.skip-focused-tests")
    [check] = by_name(doctor.run(project.paths.repo, fix=True, online=False), "settings")
    assert check.status == doctor.MANUAL and check.detail == problem
    assert path.read_text().splitlines()[line - 1] == "workflow.skip-all-tests=yes"
    monkeypatch.chdir(project.paths.repo)
    assert cli.main(["doctor", "--offline"]) == 14
    assert problem in " ".join(capsys.readouterr().out.split())  # the report wraps a long finding


def test_doctor_offers_to_delete_older_caches_and_never_touches_newer(tmp_path):
    """Operations T§4: version 1's loose cache files and `v1/` are offered for deletion; `v2/` (this kankan's) is
    kept and a newer `v3/` never touched; with `--no-fix` or without a terminal they are only reported."""
    root = tmp_path / "cache"
    for folder in ("v1", "v2", "v3"):
        (root / folder).mkdir(parents=True)
        (root / folder / "model-checks.json").write_text("{}")
    (root / "model-checks.json").write_text("{}")
    (root / "claude-models.json").write_text("{}")
    (root / "notes.txt").write_text("mine")
    old = [root / "claude-models.json", root / "model-checks.json", root / "v1"]
    assert doctor.older_caches(root) == old
    asked = []

    def ask(question):
        asked.append(question)
        return answer

    answer = True
    assert doctor.check_caches(False, ask, True, root).status == doctor.WARN
    assert doctor.check_caches(True, ask, False, root).status == doctor.WARN
    assert asked == [] and all(path.exists() for path in old)
    answer = False
    assert doctor.check_caches(True, ask, True, root).status == doctor.WARN
    assert len(asked) == 1 and all(path.exists() for path in old)
    answer = True
    check = doctor.check_caches(True, ask, True, root)
    assert check.status == doctor.FIXED
    assert not any(path.exists() for path in old)
    assert (root / "v2" / "model-checks.json").exists() and (root / "v3" / "model-checks.json").exists()
    assert (root / "notes.txt").exists()
    assert doctor.check_caches(True, ask, True, root).status == doctor.OK


def test_doctor_rewrites_properties_default_lines_keeps_user_lines(project):
    """Operations T§2.5: `doctor` adds a missing key's documentation and rewrites an outdated default line, and never
    changes a value line or a line the user wrote; with `--no-fix` it only reports."""
    path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    text = path.read_text()
    assert "#test_timeout=1800\n" in text
    text = text.replace("#test_timeout=1800\n", "#test_timeout=900\ntest_timeout=60\n# my own note\n")
    lines = text.splitlines(keepends=True)
    removed = next(line for line in lines if line.startswith("#poll_seconds="))
    text = text.replace(removed, "")
    path.write_text(text)
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    assert statuses(checks, f"properties:{tune.COMMITTED_FILE}") == [doctor.WARN]
    assert path.read_text() == text
    checks = doctor.run(project.paths.repo, fix=True, online=False)
    assert statuses(checks, "kankan.tune") == [doctor.FIXED]
    after = path.read_text()
    assert "#test_timeout=1800\ntest_timeout=60\n# my own note\n" in after and "#test_timeout=900" not in after
    assert removed in after
    assert tune.Settings.load(project.main_checkout).get("test_timeout") == 60


@pytest.fixture
def systemctl(monkeypatch):
    calls = []
    monkeypatch.setattr(agents_up, "systemctl", lambda *args: calls.append(args))
    return calls


@pytest.mark.parametrize("interpreter,old_command", [
    ("/old/venv/bin/python", "up"),
    ("/old/venv/bin/python", "v2 up"),
    ("/old/bin/python3.13t", "v2 up"),
    ("/old/bin/pypy3", "v2 up"),
    ("/old=x/bin/python", "v2 up"),
])
def test_autostart_unit_path_rewritten_by_doctor(project, systemctl, agent_path, interpreter, old_command):
    """Agents T§7.2 (carry R10): a generated unit whose `PATH` lacks `kankan` or a harness, or that runs another
    installation's kankan (`up` or the pre-swap `v2 up`), is rewritten keeping its enabled state; an edited unit is a
    manual step and left alone; with `--no-fix` nothing changes."""
    unit = agents_up.unit_path(project.paths)
    unit.parent.mkdir(parents=True)
    wanted = agents_up.unit_content(project)
    stale = wanted.replace(f"Environment=PATH={agents_up.unit_search_path(project)}",
                           "Environment=PATH=/usr/local/bin:/usr/bin:/bin")
    stale = stale.replace(f"ExecStart={agents_up.unit_exec()}",
                          f'ExecStart={interpreter} -c "{build.BOOTSTRAP}" {old_command}')
    unit.write_text(stale)
    [check] = by_name(doctor.run(project.paths.repo, fix=False, online=False), "autostart")
    assert check.status == doctor.MANUAL and unit.read_text() == stale and systemctl == []
    [check] = by_name(doctor.run(project.paths.repo, fix=True, online=False), "autostart")
    assert check.status == doctor.FIXED and unit.read_text() == wanted
    assert systemctl == [("daemon-reload",)]  # never enabled nor disabled
    [check] = by_name(doctor.run(project.paths.repo, fix=True, online=False), "autostart")
    assert check.status == doctor.OK
    edited = stale.replace("[Service]\n", "[Service]\nNice=5\n")
    unit.write_text(edited)
    [check] = by_name(doctor.run(project.paths.repo, fix=True, online=False), "autostart")
    assert check.status == doctor.MANUAL and unit.read_text() == edited


def test_autostart_repairs_generated_command_of_a_custom_named_interpreter(project, monkeypatch, systemctl):
    monkeypatch.setattr(agents_up.sys, "executable", "/old/bin/project-runtime")
    unit = agents_up.unit_path(project.paths)
    unit.parent.mkdir(parents=True)
    wanted = agents_up.unit_content(project)
    old = wanted.replace(agents_up.unit_exec(), agents_up.unit_exec().removesuffix(" up") + " v2 up")
    unit.write_text(old)
    assert doctor.check_autostart(project, fix=True).status == doctor.FIXED
    assert unit.read_text() == wanted and systemctl == [("daemon-reload",)]


@pytest.mark.parametrize("command", [
    '/old/venv/bin/python -c "print(42)" up',
    f'/bin/sh -c "{build.BOOTSTRAP}" v2 up',
    f'python -c "{build.BOOTSTRAP}" up',
    "kankan up",
])
def test_autostart_keeps_an_edited_command(project, systemctl, agent_path, command):
    unit = agents_up.unit_path(project.paths)
    unit.parent.mkdir(parents=True)
    edited = agents_up.unit_content(project).replace(agents_up.unit_exec(), command)
    unit.write_text(edited)
    check = doctor.check_autostart(project, fix=True)
    assert check.status == doctor.MANUAL and unit.read_text() == edited
    assert systemctl == []


def test_doctor_names_the_agents_file_of_a_version_1_models_list(isolated_home):
    """Agents T§2.1: a version-1 `models` list in `~/.config/kankan/agents.json` is a `config_error`; `doctor`'s step
    names the file."""
    path = isolated_home / ".config" / "kankan" / "agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"claude": {"models": ["opus", "sonnet"]}}))
    checks = collected(doctor.check_harnesses, None, None)
    [claude] = by_name(checks, "adapter:claude")
    assert claude.status == doctor.MANUAL and str(path) in claude.detail
    assert claude.action == f"fix {path} (kankan keys models by slug: see kankan/adapters_default.json)"


def test_doctor_moves_a_control_card_back_from_a_phase_list(project, fake_trello):
    """Workflow T§15.6: a control card found in a phase list is never dispatched and `doctor` moves it back to the
    `kankan` list (with `--no-fix` it only warns)."""
    from tests.test_status import owned_branch
    owned_branch(project, "26-cmsfix", ahead=1)
    doctor.run(project.paths.repo, fix=True, online=True)
    [card] = board_cards(fake_trello, project, "Integration 26-cmsfix")
    assert card["idList"] == project.cfg.lists["kankan"]
    fake_trello.user_move(card["id"], project.cfg.lists["analysis"])
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    assert statuses(checks, "control-card") == [doctor.WARN]
    assert fake_trello.state["cards"][card["id"]]["idList"] == project.cfg.lists["analysis"]
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert doctor.FIXED in statuses(checks, "control-card")
    assert fake_trello.state["cards"][card["id"]]["idList"] == project.cfg.lists["kankan"]


def test_doctor_recreates_an_archived_control_card(project, fake_trello, monkeypatch, capsys):
    from kankan import cli, controlcards
    from tests.test_status import owned_branch

    branch = "26-cmsfix"
    title = f"Integration {branch}"
    owned_branch(project, branch, ahead=1)
    doctor.run(project.paths.repo, fix=True, online=True)
    [original] = board_cards(fake_trello, project, title)
    fake_trello.user_archive(original["id"])
    assert not board_cards(fake_trello, project, title)

    monkeypatch.chdir(project.paths.repo)
    assert cli.main(["doctor", "--no-fix", "--json"]) == 0
    capsys.readouterr()
    assert not board_cards(fake_trello, project, title)
    assert cli.main(["doctor", "--json"]) == 0
    [replacement] = board_cards(fake_trello, project, title)
    assert replacement["id"] != original["id"]
    assert replacement["idList"] == project.cfg.lists["kankan"]
    assert ticked(fake_trello, replacement["id"]) == {"kankan": []}
    assert controlcards.load(project.paths)["cards"][branch] == replacement["id"]
    assert fake_trello.state["cards"][original["id"]]["closed"]


def test_doctor_restores_lists_without_normalization(git_repo, fake_trello, monkeypatch):
    """A project without the `Normalization` list gets its archived list back and no `Normalization` list."""
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    monkeypatch.setattr(doctor, "machine_checks", lambda *args: [])
    review = project.cfg.lists["review"]
    fake_trello.state["lists"][review]["closed"] = True
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert statuses(checks, "lists") == [doctor.FIXED]
    assert fake_trello.state["lists"][review]["closed"] is False
    names = [lst["name"] for lst in fake_trello.state["lists"].values() if lst["idBoard"] == project.cfg.board_id]
    assert "Normalization" not in names


# ---------------------------------------------------------------------- model catalog refresh (doctor-model-refresh)

def stub_catalog(tmp_path, isolated_home, harness, *slugs, fail=False):
    """Point ``harness``'s catalog command at a script that records each run and lists ``slugs`` (or fails)."""
    import sys
    marker = tmp_path / f"{harness}-catalog-runs"
    script = tmp_path / f"{harness}-catalog.py"
    listing = {"models": [{"slug": slug, "visibility": "list", "priority": n, "supported_reasoning_levels": ["low", "high"]}
                          for n, slug in enumerate(slugs)]}
    script.write_text(f"import json, pathlib, sys\np = pathlib.Path({str(marker)!r})\np.write_text(p.read_text() + 'x' "
                      f"if p.exists() else 'x')\nsys.exit(1) if {fail} else print(json.dumps({listing!r}))\n")
    path = isolated_home / ".config/kankan/agents.json"
    user = json.loads(path.read_text())
    user[harness]["models_from"] = {"command": [sys.executable, str(script)]}
    path.write_text(json.dumps(user))
    return marker


def age_cards(fake):
    fake.pass_time(60)


def checklist_items(fake, card_id, name):
    [checklist] = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == name]
    return {item["name"]: item["state"] == "complete" for item in checklist["checkItems"]}


def tick_only(fake, card_id, name, type_name):
    """The user chooses the complete path of ``type_name`` (setting-tree F§4), its effort ticked last."""
    from kankan import settingtree
    from kankan.adapters import load_adapter
    from kankan.model_catalog import offered_types
    [checklist] = [c for c in fake.state["checklists"].values() if c["idCard"] == card_id and c["name"] == name]
    tree = settingtree.Tree.of(t.name for t in offered_types(load_adapter(None, name)))
    checklist["checkItems"] = [{"id": fake.new_id(), "name": value, "state": "complete", "pos": (i + 1) * 1024}
                               for i, (_, value) in enumerate(tree.path_of(type_name))]
    checklist["checkItems"][-1]["state"] = "incomplete"
    fake.user_tick_check_item(card_id, checklist["checkItems"][-1]["id"])


def test_doctor_refresh_updates_the_setting_cards_in_the_same_run(project, fake_trello, tmp_path, isolated_home):
    [review] = board_cards(fake_trello, project, "Review Agents")
    tick_only(fake_trello, review["id"], "codex", "codex-gpt6astra-high")
    age_cards(fake_trello)
    boardsettings.refresh(project)  # in force: gpt 6 astra; the seed is gpt 6.1 sol
    stub_catalog(tmp_path, isolated_home, "codex", "gpt-6.1-sol", "gpt-9-sol")
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert [(c.status, c.detail) for c in by_name(checks, "catalog:codex")] == [
        (doctor.OK, messages.DOCTOR_CATALOG_REFRESHED.format(harness="codex"))]
    assert {"name": "catalog:codex", "status": doctor.OK} .items() <= doctor.checks_data(by_name(checks, "catalog:codex"))[0].items()
    [checklist] = [c for c in fake_trello.state["checklists"].values()
                   if c["idCard"] == review["id"] and c["name"] == "codex"]
    assert checklist_types(checklist) == ["codex-gpt61sol-high"]  # the seed's complete path
    assert checklist_items(fake_trello, review["id"], "codex") == {"codex enabled": True, "61": True, "high": True}
    assert not [check for check in checks if check.status == doctor.MANUAL]


def test_doctor_refresh_withdrawing_the_value_and_the_seed_leaves_the_choice_to_the_user(project, fake_trello, tmp_path,
                                                                                         isolated_home):
    [review] = board_cards(fake_trello, project, "Review Agents")
    stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    doctor.run(project.paths.repo, fix=True, online=True)
    items = checklist_items(fake_trello, review["id"], "codex")
    assert items == {"codex enabled": True, "high": False, "low": False}  # the empty tree of the only model left


@pytest.mark.parametrize("fix, online", [(False, True), (True, False), (False, False)])
def test_doctor_refreshes_only_when_repairing_online(project, fake_trello, tmp_path, isolated_home, fix, online):
    marker = stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    checks = doctor.run(project.paths.repo, fix=fix, online=online)
    assert not marker.exists() and not by_name(checks, "catalog:codex")


def test_doctor_does_not_refresh_for_an_unconfirmed_binding(project, fake_trello, tmp_path, isolated_home):
    marker = stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    fake_trello.state["boards"][project.cfg.board_id]["desc"] = ""
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert not marker.exists() and not by_name(checks, "catalog:codex")
    assert [c for c in checks if c.status == doctor.MANUAL]


def test_a_failed_refresh_warns_and_the_rest_of_the_repair_runs(project, fake_trello, tmp_path, isolated_home, monkeypatch):
    from kankan import model_catalog
    stub_catalog(tmp_path, isolated_home, "codex", fail=True)
    analysis = project.cfg.lists["analysis"]
    fake_trello.state["lists"][analysis]["closed"] = True
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    fallback = messages.DOCTOR_CATALOG_FALLBACK.format(harness="codex", fallback=messages.DOCTOR_CATALOG_FROM_DEFAULTS)
    assert [(c.status, c.detail) for c in by_name(checks, "catalog:codex")] == [(doctor.WARN, fallback)]
    assert fake_trello.state["lists"][analysis]["closed"] is False
    assert not [check for check in checks if check.status == doctor.MANUAL]
    # a cache that cannot be written: a warning for that harness, the others still refreshed
    stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    import sys
    from pathlib import Path
    fixture = Path(__file__).parent / "fixtures" / "models" / "claude-2.1.341-init.jsonl"
    user = json.loads((isolated_home / ".config/kankan/agents.json").read_text())
    user["claude"]["models_from"] = {"protocol": "claude-stream-json",
                                     "command": [sys.executable, "-c", f"print(open({str(fixture)!r}).read(), end='')"]}
    (isolated_home / ".config/kankan/agents.json").write_text(json.dumps(user))
    real = model_catalog._save

    def save(harness, entry):
        if harness == "codex":
            raise OSError("disk full")
        return real(harness, entry)
    monkeypatch.setattr(model_catalog, "_save", save)
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    [codex] = by_name(checks, "catalog:codex")
    assert codex.status == doctor.WARN and "disk full" in codex.detail
    assert statuses(checks, "catalog:claude") == [doctor.OK]
    assert not [check for check in checks if check.status == doctor.MANUAL]


def test_a_harness_offered_only_on_team_review_is_refreshed(project, fake_trello, tmp_path, isolated_home):
    cfg = json.loads(json.dumps(AGENTS))
    cfg["phases"] = {"analysis": [{"type": OPUS, "max": 1}], "impl": [{"type": OPUS, "max": 1}],
                     "review": [{"type": OPUS, "max": 1}], "integration": [{"type": OPUS, "max": 1}]}
    project.cfg.agents = cfg
    save_config(project.paths, project.cfg)
    [team] = board_cards(fake_trello, project, "Team Review Agents")
    [checklist] = [c for c in fake_trello.state["checklists"].values()
                   if c["idCard"] == team["id"] and c["name"] == "codex"]
    [switch] = checklist["checkItems"]  # harness-enable F§5: no teammate, the unticked switch alone
    fake_trello.user_tick_check_item(team["id"], switch["id"], True)
    age_cards(fake_trello)
    stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    assert statuses(checks, "catalog:codex") == [doctor.OK]
    [team] = board_cards(fake_trello, project, "Team Review Agents")
    assert checklist_items(fake_trello, team["id"], "codex") == {
        "codex enabled": True, "high": False, "low": False}


@pytest.mark.parametrize("fix, online", [(True, True), (False, True), (True, False)])
def test_a_project_model_list_gives_one_warning_naming_its_file(project, fake_trello, tmp_path, isolated_home, fix, online):
    from kankan import model_catalog
    marker = stub_catalog(tmp_path, isolated_home, "codex", "gpt-9-sol")
    agents = project.main_checkout / tune.TUNE_DIR / "agents.json"
    agents.write_text(json.dumps({"codex": {"models": {"gpt-6.1-sol": {"family": "gpt", "version": "6.1", "variant": "sol",
                                                                        "efforts": ["high"]}}}}))
    checks = doctor.run(project.paths.repo, fix=fix, online=online)
    warning = messages.DOCTOR_CATALOG_OVERRIDE.format(path=agents, harness="codex")
    assert [(c.status, c.detail) for c in by_name(checks, "catalog:codex")] == [(doctor.WARN, warning)]
    assert [d["detail"] for d in doctor.checks_data(checks) if d["name"] == "catalog:codex"] == [warning]
    assert warning in doctor.report_text(checks)
    assert not marker.exists() and not model_catalog.cache_path("codex").exists()
    assert not [check for check in checks if check.status == doctor.MANUAL and check.name.startswith("catalog")]


def test_a_user_model_list_warns_even_for_an_adapter_without_a_catalog(project, fake_trello, isolated_home):
    path = isolated_home / ".config/kankan/agents.json"
    user = json.loads(path.read_text())
    user["claude"]["models"] = {"claude-opus-5-5": {"family": "opus", "version": "5.5", "variant": "", "efforts": ["medium"]}}
    path.write_text(json.dumps(user))
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    assert [c.detail for c in by_name(checks, "catalog:claude")] == [
        messages.DOCTOR_CATALOG_OVERRIDE.format(path=path, harness="claude")]
    assert statuses(checks, "catalog:claude") == [doctor.WARN] and not by_name(checks, "catalog:codex")


def _fake_login_shell(monkeypatch, stdout):
    """Replaces `doctor._run` with a fake returning `stdout`; returns the list of keyword arguments of its calls."""
    calls = []

    def fake(argv, *args, **kwargs):
        calls.append(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(doctor, "_run", fake)
    return calls


def test_kankan_path_ignores_what_the_startup_files_print(monkeypatch):
    """doctor-profile T§2.2-2.3: only the path after the sentinel is the detail, in a shell without a terminal."""
    calls = _fake_login_shell(monkeypatch, "Welcome!\nlogin banner\n%s/opt/bin/kankan\n" % doctor.KANKAN_PATH_SENTINEL)
    check = doctor.check_kankan_path()
    assert (check.status, check.detail) == (doctor.OK, "/opt/bin/kankan")
    assert calls and calls[0].get("new_session") is True


@pytest.mark.parametrize("stdout", ["Welcome!\nkankan is great\n", "banner\n%s\n" % doctor.KANKAN_PATH_SENTINEL])
def test_kankan_path_without_a_path_after_the_sentinel_is_manual(monkeypatch, stdout):
    """doctor-profile T§2.2: a banner alone, or the sentinel with an empty path, is not a `kankan` found."""
    _fake_login_shell(monkeypatch, stdout)
    check = doctor.check_kankan_path()
    assert (check.status, check.detail) == (doctor.MANUAL, messages.DOCTOR_KANKAN_NOT_ON_PATH)


@pytest.mark.parametrize("installed", [True, False])
def test_kankan_path_step_depends_on_pipx_having_kankan(monkeypatch, tmp_path, installed):
    """release-install F§6: `pipx ensurepath` when pipx has kankan, otherwise the installation command."""
    if installed:
        (tmp_path / "kankan").mkdir()

    def run(argv, *args, **kwargs):
        return subprocess.CompletedProcess(argv, 0, f"{tmp_path}\n" if argv[0] == "pipx" else "", "")

    monkeypatch.setattr(doctor, "_run", run)
    check = doctor.check_kankan_path()
    assert check.action == (messages.DOCTOR_KANKAN_ENSUREPATH if installed else messages.DOCTOR_KANKAN_INSTALL)
    assert ("pipx ensurepath" in check.action) is installed
    assert (messages.INSTALL_COMMAND in check.action) is not installed


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
def test_kankan_path_with_a_real_login_shell_whose_profile_prints(monkeypatch, tmp_path):
    """doctor-profile T§3: a real `bash -l` reading a `.profile` that prints a banner reports the path alone."""
    home, bindir = tmp_path / "login-home", tmp_path / "login-bin"
    home.mkdir()
    bindir.mkdir()
    stub = bindir / "kankan"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    (home / ".profile").write_text('echo "Welcome to this machine"\nprintf "no newline"\nexport PATH="%s:$PATH"\n' % bindir)
    monkeypatch.setenv("HOME", str(home))
    check = doctor.check_kankan_path()
    assert (check.status, check.detail) == (doctor.OK, str(stub))


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("on_path", [True, False])
def test_kankan_path_with_a_login_shell_function_of_that_name(monkeypatch, tmp_path, on_path):
    """doctor-profile T§2.2: a function of the login files is not a `kankan`, only a file on the `PATH` is."""
    home, bindir = tmp_path / "login-home", tmp_path / "login-bin"
    home.mkdir()
    bindir.mkdir()
    stub = bindir / "kankan"
    if on_path:
        stub.write_text("#!/bin/sh\nexit 0\n")
        stub.chmod(0o755)
    (home / ".profile").write_text('export PATH="%s"\nkankan() { command kankan "$@"; }\n' % bindir)
    monkeypatch.setenv("HOME", str(home))
    check = doctor.check_kankan_path()
    if on_path:
        assert (check.status, check.detail) == (doctor.OK, str(stub))
    else:
        assert (check.status, check.detail) == (doctor.MANUAL, messages.DOCTOR_KANKAN_NOT_ON_PATH)


@pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")
@pytest.mark.parametrize("redirect", ["", " >&2"])
def test_kankan_path_survives_undecodable_startup_output(monkeypatch, tmp_path, redirect):
    """doctor-profile T§2.2: bytes that are not valid text, on stdout or stderr, do not hide the path."""
    home, bindir = tmp_path / "login-home", tmp_path / "login-bin"
    home.mkdir()
    bindir.mkdir()
    stub = bindir / "kankan"
    stub.write_text("#!/bin/sh\nexit 0\n")
    stub.chmod(0o755)
    (home / ".profile").write_text("printf 'Ol\\341\\n'%s\nexport PATH=\"%s:$PATH\"\n" % (redirect, bindir))
    monkeypatch.setenv("HOME", str(home))
    check = doctor.check_kankan_path()
    assert (check.status, check.detail) == (doctor.OK, str(stub))


@pytest.mark.parametrize("state", ["not_running", "stopped", "running"])
def test_reconcile_step_starts_kankan_first_when_it_is_not_running(project, monkeypatch, state):
    """Reconcile-fix F§5 test 7, T§5: with reconcile issues, the step of the `reconcile` check starts with starting
    kankan (`kankan up`, or `kankan start` while the last `kankan stop` is recorded) when no dispatcher runs, and
    names `kankan reconcile` as before when one runs."""
    import fcntl

    from kankan import diag, stopall
    monkeypatch.setattr(diag, "reconcile", lambda project, fix=False: [diag.Issue("stale_prefix", "c1", "x")])
    paths = project.paths
    if state == "stopped":
        config.atomic_write_json(stopall.record_path(paths), {"autostart": False})
    lock = os.open(paths.kankan_dir / "dispatcher.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        if state == "running":
            fcntl.flock(lock, fcntl.LOCK_EX)
        checks = collected(doctor.online_checks, project, False)
    finally:
        os.close(lock)
    [check] = by_name(checks, "reconcile")
    assert check.status == doctor.WARN
    if state == "running":
        assert check.action == messages.DOCTOR_RECONCILE_STEP
    else:
        start = "kankan start" if state == "stopped" else "kankan up"
        assert check.action == messages.DOCTOR_RECONCILE_START_STEP.format(start=start)
        assert check.action.startswith(f"start kankan with {start}, then")


# ---------------------------------------------------------------------- findings as they are found (doctor-output)

def test_doctor_shows_a_harness_before_its_login_check_answers(monkeypatch):
    """Doctor-output F§5 test 1: while the login check of a harness waits, the lines for Git, tmux, the `kankan` path
    and that harness are reported, and its login line is not."""
    login = list(adapters.load_adapter(None, "claude").login_check)
    reported, at_login = [], []

    def run(argv, *args, **kwargs):
        if argv == login:
            at_login.append([check.name for check in reported])

    monkeypatch.setattr(doctor, "_run", run)
    monkeypatch.setattr(shutil, "which", lambda command, *args, **kwargs: f"/usr/bin/{command}")
    checks = doctor.run(None, fix=False, found=reported.append)
    [names] = at_login
    assert {"git", "tmux", "kankan-path", "harness:claude"} <= set(names)
    assert "login:claude" not in names
    assert checks == reported and by_name(checks, "login:claude")


def test_doctor_reports_the_first_model_before_the_second_is_tried(project, monkeypatch):
    """Doctor-output F§5 test 2, the `doctor` half: each model line is reported from `checked`."""
    reported, seen = [], []

    def run_checks(project, *, force=False, checked=None):
        checked(OPUS, "ok")
        seen.append([check.name for check in reported if check.name.startswith("model:")])
        checked(CODEX, "rejected")
        return {OPUS: "ok", CODEX: "rejected"}

    monkeypatch.setattr(boardsettings, "run_checks", run_checks)
    checks = doctor.run(project.paths.repo, fix=True, online=True, found=reported.append)
    assert seen == [[f"model:{OPUS}"]]
    assert checks == reported
    assert [check.name for check in checks if check.name.startswith("model:")] == [f"model:{OPUS}", f"model:{CODEX}"]


def test_doctor_keeps_the_credentials_finding_when_the_board_stops_answering(project, fake_trello):
    """Doctor-output F§5 test 6: the board fails after the credentials check; the findings keep `credentials` and end
    with the `board` finding and its manual step."""
    fake_trello.inject("GET", r"/1/boards/", "401", times=100)
    reported = []
    checks = doctor.run(project.paths.repo, fix=True, online=True, found=reported.append)
    assert checks == reported
    assert statuses(checks, "credentials") == [doctor.OK]
    assert (checks[-1].name, checks[-1].status, checks[-1].action) == ("board", doctor.MANUAL,
                                                                     messages.DOCTOR_BOARD_STEP)


def test_doctor_shows_the_earlier_findings_before_asking_about_older_caches(isolated_home, monkeypatch):
    """Doctor-output F§5 test 9: the findings that precede the caches check are reported when the question is asked."""
    old = isolated_home / ".cache" / "kankan" / "model-checks.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    monkeypatch.setattr(doctor, "_run", lambda *args, **kwargs: None)
    reported, at_question = [], []

    def ask(_question):
        at_question.append([check.name for check in reported])
        return False

    doctor.run(None, fix=True, ask=ask, interactive=True, found=reported.append)
    [names] = at_question
    assert {"git", "tmux", "kankan-path", "skills", "logind", "linger"} <= set(names)
    assert "caches" not in names and reported[-1].name == "caches"


# ---------------------------------------------------------------------- long findings continue (doctor-width)

WIDTH_START = f"  {'ok':<8} {'suite-warden':<22} "
NEXT = " " * 34


def test_doctor_wraps_the_suite_warden_finding(monkeypatch, capsys):
    """Doctor-width F§4 test 1: the `suite-warden` finding is printed as in F§2."""
    detail = messages.DOCTOR_SUITE_WARDEN_ON.format(
        warden="default", folder="/data/exchange/kankan-shared/suitewarden",
        source=messages.DOCTOR_SUITE_SET_IN.format(file="kankan.tune/config.local.properties"), turn="2 hours")
    check = doctor.Check("suite-warden", doctor.OK, detail)
    expected = [
        "  ok       suite-warden           suite warden: on (default), turn folder "
        "`/data/exchange/kankan-shared/suitewarden`",
        "                                  (set in `kankan.tune/config.local.properties`), longest turn 2 hours. "
        "It takes turns",
        "                                  with the projects that use the same folder.",
    ]
    assert doctor.finding_rows(check).split("\n") == expected

    install_doctor_findings(monkeypatch, [check])
    assert cli.main(["doctor", "--offline"]) == 0
    assert capsys.readouterr().out.splitlines() == expected


def test_finding_rows_wraps_after_exactly_120_characters():
    """Doctor-width F§4 test 2."""
    exact = doctor.Check("suite-warden", doctor.OK, "x" * 80 + " " + "y" * 5)
    assert doctor.finding_rows(exact) == WIDTH_START + "x" * 80 + " " + "y" * 5
    assert len(doctor.finding_rows(exact)) == 120
    longer = doctor.Check("suite-warden", doctor.OK, "x" * 80 + " " + "y" * 6)
    assert doctor.finding_rows(longer) == WIDTH_START + "x" * 80 + "\n" + NEXT + "y" * 6


def test_finding_rows_keeps_a_long_path_whole():
    """Doctor-width F§4 test 3."""
    path = "/" + "p" * 99
    middle = doctor.Check("suite-warden", doctor.OK, f"see {path} for details")
    assert doctor.finding_rows(middle).split("\n") == [WIDTH_START + "see", NEXT + path, NEXT + "for details"]
    first = doctor.Check("suite-warden", doctor.OK, f"{path} is missing")
    assert doctor.finding_rows(first).split("\n") == [WIDTH_START + path, NEXT + "is missing"]


def test_finding_rows_never_splits_a_hyphenated_word():
    """Doctor-width F§4 test 4."""
    check = doctor.Check("suite-warden", doctor.OK, "x" * 75 + " well-known-hyphenated-word")
    assert doctor.finding_rows(check).split("\n") == [WIDTH_START + "x" * 75, NEXT + "well-known-hyphenated-word"]


def test_finding_rows_with_a_name_longer_than_its_column():
    """Doctor-width F§4 test 5."""
    name = "properties:config.local.properties"
    check = doctor.Check(name, doctor.OK, " ".join(["word"] * 35))
    assert doctor.finding_rows(check).split("\n") == [
        f"  {'ok':<8} {name} " + " ".join(["word"] * 15),
        NEXT + " ".join(["word"] * 17),
        NEXT + " ".join(["word"] * 3),
    ]


def test_doctor_cli_keeps_manual_steps_and_suggestions_on_one_line(monkeypatch, capsys):
    """Doctor-width F§4 test 6."""
    step, suggestion = "repair " + "this " * 30, "consider " + "that " * 30
    install_doctor_findings(monkeypatch, [doctor.Check("manual", doctor.MANUAL, "needs repair", step),
                                          doctor.Check("warning", doctor.WARN, "attention", suggestion)])
    assert cli.main(["doctor", "--offline"]) == 14
    lines = capsys.readouterr().out.splitlines()
    assert f"  1. {step}" in lines and f"  - {suggestion}" in lines


def test_doctor_cli_json_keeps_each_finding_on_one_line(monkeypatch, capsys):
    """Doctor-width F§4 test 7."""
    findings = [doctor.Check("manual", doctor.MANUAL, "needs " + "repair " * 30, "repair this")]
    install_doctor_findings(monkeypatch, findings)
    assert cli.main(["doctor", "--json"]) == 14
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["message"].endswith(doctor.report_text(findings))
    assert doctor.check_line(findings[0]) in envelope["message"].split("\n")
    assert envelope["data"]["checks"] == doctor.checks_data(findings)


@pytest.mark.parametrize("detail, rows", [
    ("first\nsecond", [WIDTH_START + "first second"]),
    ("\n" + "x" * 100, [WIDTH_START + "x" * 100]),
    ("x" * 80 + "\n" + "y" * 6, [WIDTH_START + "x" * 80, NEXT + "y" * 6]),
    ("", [WIDTH_START.rstrip()]),
    ("   ", [WIDTH_START.rstrip()]),
    (None, [WIDTH_START.rstrip()]),
])
def test_finding_rows_line_breaks_and_empty_texts(detail, rows):
    check = doctor.Check("suite-warden", doctor.OK, detail)
    assert doctor.finding_rows(check).split("\n") == rows


# ---------------------------------------------------------------------- the Devin catalog (devin-harness T§4, T§5)

def devin_list(isolated_home, names):
    """The Devin list (``names``) of the user's adapter file, beside the test overrides already there."""
    path = isolated_home / ".config/kankan/agents.json"
    data = json.loads(path.read_text())
    data["devin"] = {"names": names}
    path.write_text(json.dumps(data))


def devin_cache(**changes):
    from kankan import model_catalog
    path = model_catalog.cache_path("devin")
    data = json.loads(path.read_text())
    data.update(changes)
    path.write_text(json.dumps(data))


def failing_devin(tmp_path, monkeypatch):
    """The fake ``devin`` cannot read its catalog (logged out)."""
    scenario = tmp_path / "devin-scenario.json"
    scenario.write_text(json.dumps({"devin": {"catalog_fail": True}}))
    monkeypatch.setenv("FAKE_AGENT_SCENARIO", str(scenario))


def test_doctor_warns_when_devin_s_catalog_was_never_read(project, agent_path, tmp_path, monkeypatch):
    enable_devin(agent_path, catalog=None)
    failing_devin(tmp_path, monkeypatch)
    checks = collected(doctor._refresh_model_catalogs, project)
    assert [(c.status, c.detail) for c in by_name(checks, "catalog:devin")] == [
        (doctor.WARN, messages.DEVIN_CATALOG_UNREAD.format(harness="devin"))]


def test_doctor_reads_devin_s_catalog_and_reports_it(project, agent_path):
    enable_devin(agent_path, catalog=None)
    checks = collected(doctor._refresh_model_catalogs, project)
    assert [(c.status, c.detail) for c in by_name(checks, "catalog:devin")] == [
        (doctor.OK, messages.DOCTOR_CATALOG_REFRESHED.format(harness="devin"))]
    assert doctor._named_catalog_checks(project.main_checkout, "devin") == []


def test_doctor_warns_when_the_last_reading_is_older_than_two_days(project, agent_path, tmp_path, monkeypatch):
    enable_devin(agent_path)
    failing_devin(tmp_path, monkeypatch)
    devin_cache(ok_at=time.time_ns() - 49 * 3600 * 10 ** 9)
    checks = collected(doctor._refresh_model_catalogs, project)
    stale = [c for c in by_name(checks, "catalog:devin") if "last read" in c.detail]
    assert [(c.status, c.detail) for c in stale] == [
        (doctor.WARN, messages.DEVIN_CATALOG_STALE.format(harness="devin", age="2 days"))]
    devin_cache(ok_at=time.time_ns() - 47 * 3600 * 10 ** 9)
    assert not [c for c in doctor._named_catalog_checks(project.main_checkout, "devin") if "last read" in c.detail]


def test_doctor_names_a_list_entry_the_catalog_does_not_list(project, agent_path, isolated_home):
    enable_devin(agent_path)
    devin_list(isolated_home, {"no-such-model": {"name": "ghost"}, "swe-2-1-medium": {"name": "jackmodel"}})
    checks = doctor._named_catalog_checks(project.main_checkout, "devin")
    assert [(c.name, c.status, c.detail) for c in checks] == [
        ("catalog:devin", doctor.WARN, messages.DEVIN_NAME_UNLISTED.format(harness="devin", uid="no-such-model"))]


def test_doctor_names_each_model_it_cannot_name(project, agent_path):
    enable_devin(agent_path)
    devin_cache(skipped=[["adaptive-x", "the model names two efforts"], ["other", "no name"]])
    checks = doctor._named_catalog_checks(project.main_checkout, "devin")
    assert [c.detail for c in checks] == [
        messages.DEVIN_MODEL_SKIPPED.format(harness="devin", uid="adaptive-x", reason="the model names two efforts"),
        messages.DEVIN_MODEL_SKIPPED.format(harness="devin", uid="other", reason="no name")]
    assert {c.status for c in checks} == {doctor.WARN}


def agy_overrides(isolated_home, data):
    path = isolated_home / ".config" / "kankan" / "agents.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))
    return path


@pytest.mark.parametrize("configured", [None, {"agy3p"}, {"agy"}, {"agy", "agy3p"}])
def test_doctor_reports_the_antigravity_program_and_login_once(project, agent_path, configured):
    """agy-quota-groups T§3: the harnesses of one program share its program and login lines, under `agy`."""
    enable_agy(agent_path)
    names = [check.name for check in collected(doctor.check_harnesses, project.main_checkout, configured)]
    assert names.count("harness:agy") == 1 and names.count("login:agy") == 1
    assert not [name for name in names if name.endswith(":agy3p")]


@pytest.mark.parametrize("changed", ["agy", "agy3p"])
def test_doctor_reports_an_invalid_agy3p_adapter_and_the_file(project, agent_path, isolated_home, changed):
    enable_agy(agent_path)
    entry = {"names": {"claude-opus-5-5-high": {"name": "Not A Name"}}}
    path = agy_overrides(isolated_home, {changed: entry})
    checks = collected(doctor.check_harnesses, project.main_checkout, {"agy"})
    [invalid] = by_name(checks, "adapter:agy3p")
    assert invalid.status == doctor.MANUAL and str(path) in invalid.detail
    assert by_name(checks, "login:agy") and not by_name(checks, "adapter:agy")


def test_doctor_checks_the_shared_login_despite_an_invalid_gemini_name(project, agent_path, isolated_home):
    """agy-quota-groups T§3: `agy3p` still works, so its program and login are still reported."""
    enable_agy(agent_path)
    agy_overrides(isolated_home, {"agy": {"names": {"gemini-helium-low": {"name": "Not A Name"}}}})
    checks = collected(doctor.check_harnesses, project.main_checkout, {"agy3p"})
    assert [c.status for c in by_name(checks, "adapter:agy")] == [doctor.MANUAL]
    assert by_name(checks, "harness:agy") and by_name(checks, "login:agy")
    assert not by_name(checks, "adapter:agy3p")


def test_doctor_joins_the_unlisted_names_of_antigravity_under_agy(project, agent_path, isolated_home):
    """agy-quota-groups T§3: one catalog check, under `catalog:agy`, for the names of both harnesses."""
    enable_agy(agent_path)
    agy_overrides(isolated_home, {"agy": {"names": {"gemini-no-such": {"name": "ghost"},
                                                    "claude-no-such": {"name": "phantom"}}}})
    checks = collected(doctor._refresh_model_catalogs, project)
    assert {c.detail for c in by_name(checks, "catalog:agy") if c.status == doctor.WARN} == {
        messages.DEVIN_NAME_UNLISTED.format(harness="agy", uid=uid) for uid in ("claude-no-such", "gemini-no-such")}
    assert not by_name(checks, "catalog:agy3p")


def test_doctor_has_no_devin_catalog_check_where_devin_is_not_installed(project):
    assert not by_name(collected(doctor._refresh_model_catalogs, project), "catalog:devin")
    assert doctor._named_catalog_checks(project.main_checkout, "claude") == []


def test_doctor_cli_manual_steps_and_suggestions(monkeypatch, capsys):
    findings = [
        doctor.Check("manual", doctor.MANUAL, "needs repair", "repair this"),
        doctor.Check("warning", doctor.WARN, "attention requested", "consider this"),
    ]
    install_doctor_findings(monkeypatch, findings)

    assert cli.main(["doctor", "--offline"]) == 14
    output = capsys.readouterr()
    assert output.out.splitlines() == [
        *(doctor.check_line(check) for check in findings),
        "Manual steps:",
        "  1. repair this",
        "Suggestions:",
        "  - consider this",
    ]
    assert output.err == "needs_action: manual steps needed\n"


def install_doctor_findings(monkeypatch, findings):
    def run(cwd, *, found=None, **options):
        if found is not None:
            for check in findings:
                found(check)
        return findings

    monkeypatch.setattr(doctor, "run", run)


@pytest.mark.parametrize("flags", [[], ["--j"]])
def test_doctor_cli_plain_success(monkeypatch, capsys, flags):
    findings = [doctor.Check("git", doctor.OK, "git is available")]
    install_doctor_findings(monkeypatch, findings)

    assert cli.main(["doctor", "--offline", *flags]) == 0
    output = capsys.readouterr()
    assert output.out.splitlines() == [doctor.check_line(findings[0])]
    assert output.err == ""


@pytest.mark.parametrize("manual", [False, True])
def test_doctor_cli_json_is_one_envelope(monkeypatch, capsys, manual):
    findings = [doctor.Check("git", doctor.OK, "git is available")]
    if manual:
        findings.append(doctor.Check("manual", doctor.MANUAL, "needs repair", "repair this"))
    install_doctor_findings(monkeypatch, findings)

    assert cli.main(["doctor", "--json"]) == (14 if manual else 0)
    output = capsys.readouterr()
    envelope = json.loads(output.out)
    assert envelope["status"] == ("needs_action" if manual else "success")
    assert envelope["data"]["checks"] == doctor.checks_data(findings)
    assert output.err == ""


def test_doctor_cli_keeps_findings_on_fatal_board_error(project, fake_trello, monkeypatch, capsys):
    import sys

    monkeypatch.chdir(project.paths.repo)
    monkeypatch.setattr(sys, "stderr", sys.stdout)
    del fake_trello.state["lists"][project.cfg.lists["review"]]
    fake_trello.inject("POST", "^/1/lists$", "too_many_lists")

    assert cli.main(["doctor"]) == 14
    lines = capsys.readouterr().out.splitlines()
    board_checks = {"credentials", "account", "binding", "labels"}
    assert [fields[1] for line in lines[:-1] if len(fields := line.split()) > 1 and fields[1] in board_checks] == [
        "credentials", "account", "binding", "labels",
    ]
    assert "Manual steps:" not in lines and "Suggestions:" not in lines
    assert lines[-1].startswith("needs_action: Too many lists in board:")


@pytest.mark.parametrize("merge_streams", [False, True])
def test_doctor_cli_repairs_after_stdout_reader_closes(project, fake_trello, monkeypatch, capsys, merge_streams):
    import sys

    monkeypatch.chdir(project.paths.repo)
    [card] = board_cards(fake_trello, project, "Implementation Agents")
    fake_trello.user_delete(card["id"])

    read_fd, write_fd = os.pipe()
    os.set_blocking(read_fd, False)
    with os.fdopen(read_fd) as reader, os.fdopen(write_fd, "w") as writer, monkeypatch.context() as patch:
        def machine_checks(main_checkout, fix, ask, interactive, found):
            first = doctor.Check("git", doctor.OK, "git is available")
            found(first)
            assert reader.readline().rstrip("\n") == doctor.check_line(first)
            reader.close()
            found(doctor.Check("tmux", doctor.MANUAL, "needs repair", "repair tmux"))

        patch.setattr(sys, "stdout", writer)
        if merge_streams:
            patch.setattr(sys, "stderr", os.fdopen(os.dup(writer.fileno()), "w"))
        patch.setattr(doctor, "machine_checks", machine_checks)
        try:
            assert cli.main(["doctor"]) == 14
        finally:
            if merge_streams:
                sys.stderr.close()

    assert len(board_cards(fake_trello, project, "Implementation Agents")) == 1
    assert capsys.readouterr().err == ("" if merge_streams else "needs_action: manual steps needed\n")


def test_doctor_cli_escapes_findings_that_stdout_cannot_encode(monkeypatch, capsys):
    import io
    import sys

    first = doctor.Check("git", doctor.OK, "Git → installed")
    second = doctor.Check("tmux", doctor.OK, "tmux is available")
    install_doctor_findings(monkeypatch, [first, second])
    data = io.BytesIO()
    with io.TextIOWrapper(data, encoding="ascii") as output, monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", output)
        assert cli.main(["doctor"]) == 0
        assert data.getvalue().decode("ascii").splitlines() == [
            doctor.check_line(first).replace("→", r"\u2192"),
            doctor.check_line(second),
        ]
    assert capsys.readouterr().err == ""


def test_doctor_reports_each_setting_card_before_the_next_is_repaired(project, monkeypatch):
    reported = []

    def ensure(project, *, say):
        say("first card repaired")
        assert [check.detail for check in by_name(reported, "setting-cards")] == ["first card repaired"]
        say("second card repaired")
        return ["first card repaired", "second card repaired"]

    monkeypatch.setattr(settings_setup, "ensure", ensure)
    doctor._setting_cards(project, True, reported.append)
    assert [check.detail for check in by_name(reported, "setting-cards")] == [
        "first card repaired", "second card repaired",
    ]


def add_labels(fake, project, *label_names):
    return [fake.add_label(project.cfg.board_id, name)["id"] for name in label_names]


def label_names(fake, project):
    return {label["name"] for label in fake.state["labels"].values() if label["idBoard"] == project.cfg.board_id}


def obsolete(checks):
    [check] = by_name(checks, "obsolete-labels")
    return check


def label_deletions(requests):
    return [path for method, path in requests if method == "DELETE" and path.startswith("/1/labels/")]


OBSOLETE = ("Resume 2026-12-22 18:30", "claude-opus55-medium", "impl: claude-opus56-low")


def test_doctor_deletes_the_obsolete_labels(project, fake_trello):
    """Obsolete labels F§6 test 1."""
    add_labels(fake_trello, project, *OBSOLETE)
    checks = doctor.run(project.paths.repo)
    assert obsolete(checks).status == doctor.FIXED
    assert obsolete(checks).detail == "deleted: " + ", ".join(f"`{name}`" for name in OBSOLETE)
    assert not set(OBSOLETE) & label_names(fake_trello, project)
    board_checks = [check.name for check in checks]
    assert board_checks.index("obsolete-labels") > board_checks.index("reconcile")
    fake_trello.requests.clear()
    again = doctor.run(project.paths.repo)
    assert (obsolete(again).status, obsolete(again).detail) == (doctor.OK, "none")
    assert label_deletions(fake_trello.requests) == []


def test_doctor_deletes_labels_of_withdrawn_models_and_absent_harnesses(project, fake_trello, monkeypatch):
    """Obsolete labels F§6 test 2."""
    monkeypatch.setattr(adapters, "_entry_installed", lambda entry: not entry.get("optional"))
    assert "devin" not in adapters.adapter_types(project.main_checkout)
    added = ("impl: claude-opus1-max", "impl: devin-swe21-high")
    add_labels(fake_trello, project, *added)
    assert obsolete(doctor.run(project.paths.repo)).status == doctor.FIXED
    assert not set(added) & label_names(fake_trello, project)


def test_doctor_keeps_labels_that_unarchived_cards_carry(project, fake_trello):
    """Obsolete labels F§6 test 3, phase labels F§7 check 10: on an unarchived card of an unarchived list, kankan's or
    the user's, a label stays."""
    board = project.cfg.board_id
    lists = [project.cfg.lists["impl"], fake_trello.add_list(board, "Ideas")["id"], project.cfg.lists["done"]]
    added = ["impl: claude-opus56-low", "review: claude-opus56-high", "Resume 2026-12-22 18:30"]
    for list_id, label_id in zip(lists, add_labels(fake_trello, project, *added)):
        fake_trello.user_label(fake_trello.add_card(list_id, "card")["id"], label_id)
    assert obsolete(doctor.run(project.paths.repo)).status == doctor.OK
    assert set(added) <= label_names(fake_trello, project)


def test_doctor_deletes_labels_of_archived_cards_and_lists(project, fake_trello):
    """Phase labels F§7 check 10."""
    board = project.cfg.board_id
    old = fake_trello.add_list(board, "Old", closed=True)["id"]
    impl, review = add_labels(fake_trello, project, "impl: claude-opus56-low", "review: claude-opus56-low")
    archived = fake_trello.add_card(project.cfg.lists["done"], "archived")["id"]
    fake_trello.user_label(archived, impl)
    fake_trello.state["cards"][archived]["closed"] = True
    fake_trello.user_label(fake_trello.add_card(old, "in an archived list")["id"], review)
    check = obsolete(doctor.run(project.paths.repo))
    assert (check.status, check.detail) == (
        doctor.FIXED, "deleted: `impl: claude-opus56-low`, `review: claude-opus56-low`")


@pytest.mark.parametrize("fix", [True, False])
def test_doctor_names_the_obsolete_agent_type_labels(project, fake_trello, fix):
    """Phase labels F§7 check 9."""
    added = ("analysis: claude-opus56-low", "impl: claude-opus56-low", "integ: claude-opus56-low",
             "review: claude-opus56-low")
    kept = ("review: needs-more-work", "integration:cms-rework")
    add_labels(fake_trello, project, *added, *kept)
    check = obsolete(doctor.run(project.paths.repo, fix=fix))
    listed = ", ".join(f"`{name}`" for name in added)
    assert (check.status, check.detail) == ((doctor.FIXED, "deleted: " + listed) if fix
                                            else (doctor.WARN, "on no unarchived card: " + listed))
    assert bool(set(added) & label_names(fake_trello, project)) is not fix
    assert set(kept) <= label_names(fake_trello, project)


def test_doctor_keeps_labels_that_are_not_dynamic(project, fake_trello):
    """Obsolete labels F§6 test 4."""
    added = ("Review overflow", "integration:cms-rework", "impl: backend", "Resume hiring", "claude-code-review",
             "devin-swe21-high", "")
    add_labels(fake_trello, project, *added)
    fake_trello.state["labels"][project.cfg.labels["question"]]["name"] = "impl: claude-opus56-low"
    before = label_names(fake_trello, project)
    assert {"HOLD", "Answer needed", "Error"} <= before
    fake_trello.requests.clear()
    assert obsolete(doctor.run(project.paths.repo)).status == doctor.OK
    assert label_names(fake_trello, project) == before
    assert label_deletions(fake_trello.requests) == []


def test_doctor_no_fix_and_offline_delete_no_label(project, fake_trello):
    """Obsolete labels F§6 test 5."""
    add_labels(fake_trello, project, *OBSOLETE)
    fake_trello.requests.clear()
    check = obsolete(doctor.run(project.paths.repo, fix=False))
    assert (check.status, check.action) == (doctor.WARN, messages.DOCTOR_RUN_FIX)
    assert check.detail == "on no unarchived card: " + ", ".join(f"`{name}`" for name in OBSOLETE)
    assert set(OBSOLETE) <= label_names(fake_trello, project)
    assert writes(fake_trello.requests) == []
    assert by_name(doctor.run(project.paths.repo, online=False), "obsolete-labels") == []
    assert set(OBSOLETE) <= label_names(fake_trello, project)


def test_doctor_deletes_labels_on_a_board_with_many_archived_cards(project, fake_trello):
    """Obsolete labels F§6 test 6, phase labels F§7 check 11."""
    add_labels(fake_trello, project, "impl: claude-opus56-low")
    for index in range(1000):
        fake_trello.add_card(project.cfg.lists["done"], f"old {index}")["closed"] = True
    fake_trello.requests.clear()
    check = obsolete(doctor.run(project.paths.repo))
    assert (check.status, check.detail) == (doctor.FIXED, "deleted: `impl: claude-opus56-low`")
    assert [path for _, path in fake_trello.requests if path.endswith("/cards/closed")] == []


def test_doctor_reports_the_labels_deleted_before_the_board_stops_answering(project, fake_trello, monkeypatch):
    """Obsolete labels F§6 test 7."""
    add_labels(fake_trello, project, "impl: claude-opus56-high", "impl: claude-opus56-low")
    original = TrelloClient.delete_label
    calls = []

    def delete(self, label_id):
        calls.append(label_id)
        if len(calls) > 1:
            raise KankanError(Status.NETWORK_ERROR, "Trello stopped answering")
        original(self, label_id)

    monkeypatch.setattr(TrelloClient, "delete_label", delete)
    checks = doctor.run(project.paths.repo)
    assert [(c.name, c.status, c.detail) for c in checks[-2:]] == [
        ("obsolete-labels", doctor.FIXED, "deleted: `impl: claude-opus56-high`"),
        ("board", doctor.MANUAL, "Trello stopped answering"),
    ]
    assert "impl: claude-opus56-low" in label_names(fake_trello, project)


def test_configured_harnesses_include_one_enabled_only_on_a_card(project):
    """harness-enable F§7 and T§5: doctor's harness checks cover a harness whose type is in force only because the
    user enabled it on a setting card; a stored `None` does not count."""
    assert "devin" not in doctor.configured_harnesses(project.main_checkout)
    path = project.paths.kankan_dir / "board-settings.json"
    state = json.loads(path.read_text())
    state["settings"].setdefault("analysis", {}).setdefault("value", {})["devin"] = "devin-swe21-medium"
    state["settings"]["analysis"]["value"]["claude"] = None
    if "analysis" not in state.setdefault("switched", []):
        state["switched"].append("analysis")
    path.write_text(json.dumps(state))
    assert "devin" in doctor.configured_harnesses(project.main_checkout)
    assert doctor.configured_harnesses(project.main_checkout).count("claude") == 1  # configured in the other phases
# ---------------------------------------------------------------------- running version (doctor version F§5)

OLD = {"code": "a4b822d05540", "version": "0.2.141", "package": "/old/kankan"}
RUNNING_STEP = ("with the kankan that ran this check, run `kankan stop` without --graceful, then `kankan start`: the "
                "agents resume their work with it")


def run_dispatcher(project, identity):
    dispatcher.write_proc(project)
    path = project.paths.kankan_dir / "dispatcher.proc.json"
    data = json.loads(path.read_text())
    data["identity"] = identity
    path.write_text(json.dumps(data))


def run_instance(project, name, identity):
    instances.write_proc(project, name, identity=identity, launcher=os.getpid())


def proc_records(project):
    return {path.name: path.read_bytes() for path in sorted(project.paths.kankan_dir.rglob("*.proc.json"))}


def side(identity):
    return f"{identity['version']} from {identity['package']} (code {identity['code']})"


def other_text(*groups):
    return (f"this command runs kankan {side(build.identity())}, but another kankan is running: "
            + "; ".join(f"{side(identity)}: {names}" for identity, names in groups))


def running_check(project):
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    found = by_name(checks, "running-version")
    assert len(found) == 1
    return found[0]


@pytest.mark.parametrize("fix", [True, False])
@pytest.mark.parametrize("online", [True, False])
def test_running_version_names_the_dispatcher_and_the_instances_on_an_older_kankan(
        project, monkeypatch, capsys, fix, online):
    run_dispatcher(project, OLD)
    run_instance(project, "impl-claude-2", OLD)
    run_instance(project, "analysis-claude-1", OLD)
    before = proc_records(project)
    checks = doctor.run(project.paths.repo, fix=fix, online=online)
    names = [check.name for check in checks]
    assert names.index("running-version") == names.index("project") + 1
    assert by_name(checks, "running-version") == [doctor.Check(
        "running-version", doctor.MANUAL, other_text((OLD, "dispatcher, analysis-claude-1, impl-claude-2")),
        RUNNING_STEP)]
    monkeypatch.chdir(project.paths.repo)
    flags = ([] if fix else ["--no-fix"]) + ([] if online else ["--offline"])
    assert cli.main(["doctor", *flags]) == Status.NEEDS_ACTION.exit_code
    output = capsys.readouterr()
    lines = output.out.splitlines()
    steps = lines[lines.index(messages.DOCTOR_MANUAL_STEPS):]
    assert any(line.endswith(f". {RUNNING_STEP}") and line.strip()[0].isdigit() for line in steps)
    assert "needs_action" in output.err
    assert proc_records(project) == before


def test_running_version_of_the_dispatcher_alone(project):
    run_dispatcher(project, OLD)
    check = running_check(project)
    assert (check.status, check.detail) == (doctor.MANUAL, other_text((OLD, "dispatcher")))


def test_running_version_with_the_same_version_and_different_files(project):
    edited = {**build.identity(), "code": "0" * 12}
    run_dispatcher(project, build.identity())
    run_instance(project, "impl-claude-1", edited)
    check = running_check(project)
    assert (check.status, check.detail) == (doctor.MANUAL, other_text((edited, "impl-claude-1")))
    assert build.identity()["code"] != edited["code"]


def test_running_version_ok_when_everything_runs_this_kankan(project):
    assert (running_check(project).status, running_check(project).detail) == (doctor.SKIPPED, "kankan is not running")
    run_dispatcher(project, build.identity())
    run_instance(project, "impl-claude-1", {**build.identity(), "package": "/an/identical/copy"})
    check = running_check(project)
    assert check == doctor.Check("running-version", doctor.OK,
                                 f"the running kankan is this one ({build.identity()['version']})")


def test_running_version_groups_the_different_kankan(project):
    older = {"code": "b" * 12, "version": "0.2.100", "package": "/old/kankan"}
    edited = {**OLD, "code": "c" * 12}
    run_instance(project, "analysis-claude-1", OLD)
    run_instance(project, "impl-claude-1", older)
    run_instance(project, "impl-claude-2", edited)
    run_instance(project, "review-claude-1", OLD)
    run_instance(project, "review-claude-2", build.identity())
    assert running_check(project).detail == other_text(
        (OLD, "analysis-claude-1, review-claude-1"), (older, "impl-claude-1"), (edited, "impl-claude-2"))


def test_running_version_shows_a_question_mark_for_what_a_record_lacks(project):
    run_instance(project, "impl-claude-1", {"code": "d" * 12})
    assert f"? from ? (code {'d' * 12}): impl-claude-1" in running_check(project).detail


# ---------------------------------------------------------------------- the suite warden (suite warden F§7.3, T§10)

def committed_setting(project, key, value, name=tune.COMMITTED_FILE):
    tune.write_value(project.main_checkout / tune.TUNE_DIR / name, key, value)


def suite_checks(project, fix=False):
    return doctor.check_suite_warden(project, fix)


def test_doctor_reports_the_suite_warden_off(project):
    committed_setting(project, "suite_warden", "no")
    [check] = suite_checks(project)
    assert check.status == doctor.OK and check.name == "suite-warden"
    assert check.detail == ("suite warden: off (set in `kankan.tune/config.properties`). "
                            "Test runs can overlap those of other projects.")


def test_doctor_reports_the_suite_warden_on_with_the_default_folder(project):
    committed_setting(project, "suite_warden", "yes")
    warden, folder = suite_checks(project)
    assert warden.status == doctor.OK
    assert warden.detail == ("suite warden: on (set in `kankan.tune/config.properties`), turn folder "
                             "`~/.config/kankan/suitewarden` (default), longest turn 2 hours. "
                             "It takes turns with the projects that use the same folder.")
    assert folder.status == doctor.WARN and folder.action == messages.DOCTOR_RUN_FIX
    assert not (Path.home() / ".config" / "kankan" / "suitewarden").exists()
    assert statuses(suite_checks(project, fix=True), "suite-folder") == [doctor.FIXED]
    assert (Path.home() / ".config" / "kankan" / "suitewarden").is_dir()
    assert statuses(suite_checks(project), "suite-folder") == [doctor.OK]


def test_doctor_never_creates_a_named_turn_folder(project, tmp_path):
    folder = tmp_path / "shared turns"
    committed_setting(project, "suite_warden", "yes")
    committed_setting(project, "suite_turn_folder", str(folder), tune.LOCAL_FILE)
    committed_setting(project, "suite_longest_turn_minutes", "90")
    warden, check = suite_checks(project, fix=True)
    assert f"`{folder}` (set in `kankan.tune/config.local.properties`), longest turn 1 hour 30 minutes." in warden.detail
    assert check.status == doctor.MANUAL and "it does not exist" in check.detail
    assert f"mkdir -p '{folder}'" in check.action and f"chmod 1777 '{folder}'" in check.action
    assert not folder.exists()
    folder.mkdir()
    assert statuses(suite_checks(project), "suite-folder") == [doctor.OK]


def test_doctor_warns_about_a_turn_folder_on_a_network_filesystem(project, tmp_path, monkeypatch):
    committed_setting(project, "suite_warden", "yes")
    committed_setting(project, "suite_turn_folder", str(tmp_path))
    monkeypatch.setattr(suiteturns, "check", lambda folder, create=False: suiteturns.Check(None, "nfs"))
    _, check = suite_checks(project)
    assert check.status == doctor.WARN and "nfs" in check.detail


def test_doctor_run_includes_the_suite_warden_after_the_properties(project):
    committed_setting(project, "suite_warden", "no")
    names = [check.name for check in doctor.run(project.main_checkout, fix=False, online=False)]
    assert names.index("suite-warden") > names.index(f"properties:{tune.LOCAL_FILE}")
    assert "suite-folder" not in names


def test_doctor_global_commands_missing_and_outdated(project, fake_trello):
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.WARN and check.detail == messages.GLOBAL_CARD_MISSING
    assert not board_cards(fake_trello, project, "Global Commands")
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.FIXED and check.detail == messages.GLOBAL_CARD_CREATED
    [card] = board_cards(fake_trello, project, "Global Commands")
    card["desc"] = "old instructions"
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.WARN and check.detail == messages.GLOBAL_CARD_OUTDATED
    assert card["desc"] == "old instructions"
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.FIXED and check.detail == messages.GLOBAL_CARD_UPDATED
    assert card["desc"] == messages.GLOBAL_DESC


def test_doctor_reports_malformed_global_commands_state(project):
    path = project.paths.kankan_dir / "global-commands.json"
    path.write_text("{")
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    assert any("global-commands.json" in check.detail for check in checks)


def test_doctor_explains_the_usage_reserve_on_an_upgraded_board(project, fake_trello):
    """usage-reserve F§8 test 1: `doctor` updates the `Global Commands` description and the properties files of a board
    of an earlier version."""
    found = board_cards(fake_trello, project, "Global Commands")
    card = found[0] if found else fake_trello.add_card(project.cfg.lists["kankan"], "Global Commands")
    card["desc"] = "old instructions"
    paths = [project.main_checkout / tune.TUNE_DIR / name for name in (tune.COMMITTED_FILE, tune.LOCAL_FILE)]
    for path in paths:
        lines = path.read_text().splitlines(keepends=True)
        path.write_text("".join(line for line in lines if "usage_" not in line and "=== Usage" not in line))
    doctor.run(project.paths.repo, fix=True, online=True)
    assert card["desc"] == messages.GLOBAL_DESC and "reserve <harness> usage above" in card["desc"]
    for path in paths:
        text = path.read_text()
        assert "#usage_limits=claude: 80, codex: 80, devin: 80\n" in text
        assert "#usage_reserve_short_minutes=30\n" in text and "Percentage of its usage allowance" in text


def test_doctor_updates_the_turbo_description_and_leaves_it_in_report_only_mode(project, fake_trello):
    """turbo-mode F§3, T§7: `doctor` updates an outdated `Global Commands` description with the turbo wording, and
    changes nothing in report-only mode."""
    card = fake_trello.add_card(project.cfg.lists["kankan"], "Global Commands")
    card["desc"] = "It takes effect within about half a minute, while kankan is running."
    checks = doctor.run(project.paths.repo, fix=False, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.WARN and check.detail == messages.GLOBAL_CARD_OUTDATED
    assert card["desc"] == "It takes effect within about half a minute, while kankan is running."
    checks = doctor.run(project.paths.repo, fix=True, online=True)
    [check] = by_name(checks, "global-commands-card")
    assert check.status == doctor.FIXED and check.detail == messages.GLOBAL_CARD_UPDATED
    assert card["desc"] == messages.GLOBAL_DESC
    assert "within one polling cycle" in card["desc"] and "within about half a minute" not in card["desc"]
    assert "Enable turbo mode 🟢" in card["desc"] and "Enable turbo mode 🔴" in card["desc"]


def test_doctor_reports_invalid_turbo_settings(project):
    """turbo-mode F§2, T§1: invalid `turbo_mode` and `turbo_idle_minutes` fall back to their defaults and are
    reported by `doctor`."""
    path = project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE
    tune.write_value(path, "turbo_mode", "maybe")
    tune.write_value(path, "turbo_idle_minutes", "-5")
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    problems = by_name(checks, "settings")
    assert [check.status for check in problems] == [doctor.MANUAL, doctor.MANUAL]
    detail = "\n".join(check.detail for check in problems)
    assert "`turbo_mode` is `maybe`" in detail and "`turbo_idle_minutes` is `-5`" in detail


def test_doctor_reports_malformed_turbo_state(project):
    """turbo-mode T§2: `turbo.json` is one of the state files `doctor` checks."""
    path = project.paths.kankan_dir / "turbo.json"
    path.write_text("{")
    assert path in doctor._state_files(project.paths)
    checks = doctor.run(project.paths.repo, fix=False, online=False)
    assert any("turbo.json" in check.detail for check in checks)
