"""``kankan doctor``: check the installation and the project, fix what is safe, list manual steps (spec §15.5)."""

from __future__ import annotations

import datetime
import os
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, List, Optional, Sequence, cast

from kankan.boardreader import LIVE
from kankan import build, gitutil
from kankan.adapters import WORK_ROLES, Adapter, ModelEffort, adapter_types
from kankan.config import Paths
from kankan.errors import KankanError, Status

if TYPE_CHECKING:
    from kankan.config import Config
    from kankan.project import Project
    from kankan.trello import Snapshot

OK, FIXED, MANUAL, WARN, SKIPPED = "ok", "fixed", "manual", "warn", "skipped"
MIN_GIT, MIN_TMUX = (2, 38), (3, 2)
LOGIN_TIMEOUT = 15
STALE_DAYS = 7
AGENT_NAMES = {"claude": "Claude Code", "codex": "Codex CLI"}


@dataclass
class Check:
    name: str
    status: str
    detail: str | None
    action: Optional[str] = None


def _version(text: str) -> tuple[int, int] | None:
    match = re.search(r"(\d+)\.(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


def _run(argv: list[str], timeout: float = 10) -> subprocess.CompletedProcess[str] | None:
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return None


# ------------------------------------------------------------------ machine checks
def check_git() -> Check:
    proc = _run(["git", "--version"])
    version = _version(proc.stdout) if proc and proc.returncode == 0 else None
    if version is None:
        return Check("git", MANUAL, "git not found", "install Git ≥ 2.38")
    if version < MIN_GIT:
        return Check("git", MANUAL, f"git {version[0]}.{version[1]} is too old", "upgrade Git to ≥ 2.38")
    return Check("git", OK, f"git {version[0]}.{version[1]}")


def check_tmux() -> Check:
    proc = _run(["tmux", "-V"]) if shutil.which("tmux") else None
    version = _version(proc.stdout) if proc and proc.returncode == 0 else None
    if version is None:
        return Check("tmux", MANUAL, "tmux not found", "install tmux ≥ 3.2")
    if version < MIN_TMUX:
        return Check("tmux", MANUAL, f"tmux {version[0]}.{version[1]} is too old", "upgrade tmux to ≥ 3.2")
    return Check("tmux", OK, f"tmux {version[0]}.{version[1]}")


def _shebang(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as handle:
            first = handle.readline().decode(errors="replace").strip()
    except OSError:
        return None
    return first[2:].split()[0] if first.startswith("#!") and first[2:].split() else None


def check_kankan_path() -> Check:
    found = shutil.which("kankan")
    here = Path(sys.executable).parent
    if found is None:
        return Check("kankan-path", MANUAL, "kankan is not on your login PATH (Codex runs commands with that PATH)",
                     "install kankan so that it is on your login PATH: pipx install /path/to/kankan (then "
                     "`pipx ensurepath`), or link an existing kankan command into ~/.local/bin")
    interpreter = _shebang(found)
    if interpreter and os.path.realpath(interpreter) != os.path.realpath(sys.executable):
        return Check("kankan-path", WARN, f"{found} belongs to another installation ({interpreter})",
                     f"remove the other installation or put {here} first on PATH")
    return Check("kankan-path", OK, found)


def _adapter(paths: Paths | None, agent_type: str) -> Adapter:
    from kankan.adapters import load_adapter
    return load_adapter(paths, agent_type)


def check_agents(paths: Paths | None, types: Sequence[str]) -> list[Check]:
    checks: list[Check] = []
    present: dict[str, Adapter | None] = {}
    adapter: Adapter | None
    for agent_type in types:
        try:
            adapter = _adapter(paths, agent_type)
        except KankanError as err:
            checks.append(Check(f"agent:{agent_type}", MANUAL, err.message, "fix the JSON of the agents.json named"))
            present[agent_type] = None
            continue
        present[agent_type] = adapter if shutil.which(adapter.command[0]) else None
    any_present = any(present.values())
    for agent_type in types:
        if any(c.name == f"agent:{agent_type}" for c in checks):
            continue
        adapter = present[agent_type]
        if adapter is not None:
            checks.append(Check(f"agent:{agent_type}", OK, shutil.which(adapter.command[0])))
        else:
            name = AGENT_NAMES.get(agent_type, agent_type)
            checks.append(Check(f"agent:{agent_type}", WARN if any_present else MANUAL, f"{name} not found on PATH",
                                f"install {name} (or ignore it if you use only the other agent type)"))
    for agent_type in types:
        adapter = present.get(agent_type)
        if adapter is None:
            continue
        missing = [arg for arg in adapter.full_access if arg not in adapter.command]
        if missing:
            checks.append(Check(f"full-access:{agent_type}", MANUAL,
                                f"{AGENT_NAMES.get(agent_type, agent_type)} would run with permission prompts or a "
                                f"sandbox: its command `{' '.join(adapter.command)}` lacks {' '.join(missing)}",
                                f"add {' '.join(missing)} to the {agent_type} command in agents.json (kankan's agents "
                                "need full-access mode: git, Trello and the network, without prompts)"))
        else:
            checks.append(Check(f"full-access:{agent_type}", OK, " ".join(adapter.full_access) or "no flag needed"))
    for agent_type in types:
        adapter = present.get(agent_type)
        if adapter is None or not adapter.login_check:
            checks.append(Check(f"login:{agent_type}", SKIPPED, "cannot verify the login"))
            continue
        proc = _run(adapter.login_check, timeout=LOGIN_TIMEOUT)
        if proc is None:
            checks.append(Check(f"login:{agent_type}", SKIPPED, f"`{' '.join(adapter.login_check)}` did not answer"))
        elif proc.returncode == 0:
            checks.append(Check(f"login:{agent_type}", OK, "logged in"))
        else:
            checks.append(Check(f"login:{agent_type}", WARN, f"`{' '.join(adapter.login_check)}` failed",
                                f"start `{adapter.command[0]}` once and check that you are logged in"))
    return checks


def check_skill(fix: bool) -> Check:
    from kankan.skill_install import legacy_links, link_points_to, skill_install, skill_links
    links = skill_links()
    for _, target in links:
        if target.exists() and not target.is_symlink():
            return Check("skill", MANUAL, f"{target} occupies a skill link's destination",
                         f"move {target} away, then run `kankan doctor`")
    stale = [target for source, target in links if not link_points_to(target, source)]
    old = legacy_links(links)
    detail = f"{len(links)} links to bundled skills"
    if not stale and not old:
        return Check("skill", OK, detail)
    if not fix:
        paths = ", ".join(map(str, stale + old))
        return Check("skill", MANUAL, f"skill links need updating: {paths}", "kankan skill install")
    skill_install()
    return Check("skill", FIXED, detail)


def _ensure_skill_links(types: Sequence[str]) -> Check:
    """Preflight: create missing skill links for the agent types being started."""
    from kankan.skill_install import skill_links
    created = []
    for source, target in skill_links(types):
        if not target.exists() and not target.is_symlink():
            target.parent.mkdir(parents=True, exist_ok=True)
            try:
                target.symlink_to(source, target_is_directory=True)
            except FileExistsError:
                continue  # Another preflight already created the link.
            created.append(str(target))
    return Check("skill", FIXED if created else OK, f"linked {', '.join(created)}" if created else "present")


def check_logind() -> Check:
    proc = _run(["busctl", "get-property", "org.freedesktop.login1", "/org/freedesktop/login1",
                 "org.freedesktop.login1.Manager", "KillUserProcesses"]) if shutil.which("busctl") else None
    if proc is None or proc.returncode != 0:
        return Check("logind", SKIPPED, "cannot read KillUserProcesses")
    if proc.stdout.strip() == "b false":
        return Check("logind", OK, "KillUserProcesses=no")
    return Check("logind", WARN, "KillUserProcesses=yes: agents die when you log out",
                 "set KillUserProcesses=no in /etc/systemd/logind.conf")


def _units() -> List[Path]:
    unit_dir = Path(os.path.expanduser("~")) / ".config" / "systemd" / "user"
    return sorted(unit_dir.glob("kankan-up@*.service")) if unit_dir.exists() else []


def check_linger() -> Check:
    if not _units():
        return Check("linger", SKIPPED, "no autostart unit")
    proc = _run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger"]) if shutil.which("loginctl") else None
    if proc is None or proc.returncode != 0:
        return Check("linger", SKIPPED, "cannot read Linger")
    if proc.stdout.strip() == "Linger=yes":
        return Check("linger", OK, "enabled")
    return Check("linger", MANUAL, "disabled: autostarted agents start only after you log in",
                 "loginctl enable-linger (or sudo loginctl enable-linger $USER)")


def machine_checks(fix: bool, types: Sequence[str], paths: Paths | None = None) -> list[Check]:
    return [check_git(), check_tmux(), check_kankan_path(), *check_agents(paths, types), check_skill(fix),
            check_logind(), check_linger()]


# ------------------------------------------------------------------ project checks
def _project_checks(cwd: Path, fix: bool, online: bool, types: Sequence[str]) -> List[Check]:
    from kankan.config import load_config
    try:
        paths = Paths.discover(cwd)
    except KankanError:
        return [Check("project", SKIPPED, f"{cwd} is not inside a Git clone: machine checks only")]
    if not (paths.kankan_dir / "config.json").exists():
        return [Check("project", MANUAL, f"{paths.repo} is not bound to a board", "kankan init <board-url>")]
    cfg = load_config(paths)
    checks = [Check("project", OK, f"{paths.repo} (board {cfg.board_short})")]
    checks.append(_check_adapters(paths, types))
    checks.append(_check_hook(paths, fix))
    checks.append(_check_exclude(paths, fix))
    checks += _check_branches(paths, cfg, fix)
    checks.append(_check_autostart(paths, fix, types))
    if not online:
        return checks + [Check(n, SKIPPED, "offline") for n in ("credentials", "registry", "lists", "labels", "reconcile")]
    return checks + _online_checks(cwd, paths, cfg, fix)


def _check_adapters(paths: Paths, types: Sequence[str]) -> Check:
    for agent_type in types:
        try:
            _adapter(paths, agent_type)
        except KankanError as err:
            return Check("adapters", MANUAL, err.message, "fix the JSON in the agents.json named")
    return Check("adapters", OK, "valid")


def _check_hook(paths: Paths, fix: bool) -> Check:
    from kankan.init import HOOK_MARKER, hook_content, hook_path, install_hook
    hook = hook_path(paths)
    current = hook.read_text(errors="replace") if hook.exists() else None
    if current is not None and HOOK_MARKER not in current:
        return Check("hook", MANUAL, f"a foreign pre-push hook exists at {hook}",
                     "add a check that refuses refs/agent-* to it (see kankan/hooks/pre-push)")
    if current == hook_content() and os.access(hook, os.X_OK):
        return Check("hook", OK, str(hook))
    if not fix:
        return Check("hook", MANUAL, f"{hook} missing, outdated or not executable", "kankan doctor (without --no-fix)")
    install_hook(paths)
    return Check("hook", FIXED, str(hook))


def _check_exclude(paths: Paths, fix: bool) -> Check:
    from kankan.init import add_excludes
    exclude = paths.gcd / "info" / "exclude"
    if exclude.exists() and "/.kankan/" in exclude.read_text().splitlines():
        return Check("exclude", OK, str(exclude))
    if not fix:
        return Check("exclude", MANUAL, f"/.kankan/ missing from {exclude}", "kankan doctor (without --no-fix)")
    add_excludes(paths)
    return Check("exclude", FIXED, str(exclude))


def _check_branches(paths: Paths, cfg: Config, fix: bool) -> list[Check]:
    from kankan import diag, worktrees
    repo, branch = paths.repo, cfg.integration_branch
    if not gitutil.rev(repo, f"refs/heads/{branch}"):
        return [Check("integration-branch", MANUAL, f"{branch} does not exist", "kankan init (creates or adopts it)"),
                Check("branches", SKIPPED, f"{branch} does not exist")]
    checks = []
    from kankan.init import set_hook_branch
    configured = gitutil.run(repo, ["config", "--get", "kankan.integrationBranch"], check=False).stdout.strip()
    expected = branch if branch != cfg.user_branch else ""  # never block pushes of the user's own branch
    checked_out = worktrees.main_checked_out(repo, branch)
    if configured != expected and fix:
        set_hook_branch(paths, cfg)
        checks.append(Check("integration-branch", FIXED, f"{branch} (git config kankan.integrationBranch "
                            f"{'set' if expected else 'removed: it is your branch too'})"))
    elif configured != expected:
        checks.append(Check("integration-branch", MANUAL, "git config kankan.integrationBranch does not match",
                            f"git config kankan.integrationBranch {branch}" if expected else
                            "git config --unset kankan.integrationBranch"))
    if checked_out:
        checks.append(Check("integration-branch", WARN, f"{branch} is checked out in {checked_out[0]}",
                            f"switch {checked_out[0]} to one of your branches: only kankan may move {branch}"))
    elif not checks:
        checks.append(Check("integration-branch", OK, branch))
    if branch == cfg.user_branch:
        checks.append(Check("branches", SKIPPED, f"the agents integrate into your branch {branch}"))
        return checks
    data = diag.branch_divergence(SimpleNamespace(cfg=cfg, paths=paths))
    if data["user"] is None:
        checks.append(Check("branches", SKIPPED, f"your branch {cfg.user_branch} does not exist"))
        return checks
    detail = f"{branch} is {data['ahead']} commits ahead / {data['behind']} behind {data['user']}"
    oldest = data["oldest_unmerged_integration"]
    if oldest:
        age = datetime.datetime.now(datetime.timezone.utc) - datetime.datetime.fromisoformat(oldest)
        if age.days >= STALE_DAYS:
            checks.append(Check("branches", WARN, f"{detail}; the oldest integration waiting is {age.days} days old",
                                f"git merge {branch} on {data['user']}"))
            return checks
    checks.append(Check("branches", OK, detail))
    return checks


def _check_autostart(paths: Paths, fix: bool, types: Sequence[str]) -> Check:
    from kankan import agents_cmd
    holder = SimpleNamespace(paths=paths)
    unit = agents_cmd.unit_path(holder)
    if not unit.exists():
        return Check("autostart", SKIPPED, "no autostart unit for this project")
    text = unit.read_text()
    match = re.search(r"^Environment=PATH=(.*)$", text, re.M)
    unit_path = match.group(1).split(os.pathsep) if match else []
    needed = {str(Path(p).parent) for p in [shutil.which("kankan")] + [shutil.which(t) for t in types] if p}
    missing = sorted(d for d in needed if d not in unit_path)
    legacy = agents_cmd.unit_legacy(text)
    if not missing and not legacy:
        return Check("autostart", OK, str(unit))
    problems = ([f"its PATH lacks {', '.join(missing)}"] if missing else []) + \
        ([f"it runs `-m kankan`, which imports a kankan/ directory of {paths.repo} instead of the installed kankan"]
         if legacy else [])
    up = agents_cmd.UNIT_UP.search(text)
    wanted, qa = agents_cmd.parse_wanted(up.group(1).split()) if up else ({}, None)
    modern = text.replace(f"ExecStart={sys.executable} -m kankan up ", f"ExecStart={agents_cmd.unit_exec()} up ")
    strip = lambda t: re.sub(r"^Environment=PATH=.*$", "", t, flags=re.M)  # noqa: E731
    generated = up is not None and strip(modern) == strip(agents_cmd.unit_content(holder, wanted, qa))
    if not generated:
        steps = ([f"add {os.pathsep.join(missing)} to its Environment=PATH="] if missing else []) + \
            ([f"replace `-m kankan` in its ExecStart= with `-c \"{build.BOOTSTRAP}\"`"] if legacy else [])
        return Check("autostart", MANUAL, f"{unit} was edited and {' and '.join(problems)}", "; ".join(steps))
    if not fix:
        return Check("autostart", MANUAL, f"the unit: {'; '.join(problems)}", "kankan doctor (without --no-fix)")
    # Without a missing directory only the command changes: the unit keeps its PATH.
    unit.write_text(agents_cmd.unit_content(holder, wanted, qa) if missing else modern)
    _run(["systemctl", "--user", "daemon-reload"])
    done = (["PATH updated"] if missing else []) + (["kankan started without -m kankan"] if legacy else [])
    return Check("autostart", FIXED, f"{unit}: {', '.join(done)} (enabled state unchanged)")


def _online_checks(cwd: Path, paths: Paths, cfg: Config, fix: bool) -> list[Check]:
    from kankan import diag, listnames
    from kankan.config import project_lock, registry_block, save_config
    from kankan.init import ensure_labels
    from kankan.project import Project
    rest = ("registry", "lists", "qa-list", "labels", "reconcile")
    try:
        project = Project.open(cwd)
        project.board.me(LIVE)
    except KankanError as err:
        return [Check("credentials", MANUAL, err.message, "kankan init --reauth")] + \
            [Check(n, SKIPPED, "needs credentials") for n in rest]
    checks = [Check("credentials", OK, "valid")]
    from kankan.init import account_warnings
    cfg.kankan_member_id = cfg.kankan_member_id or project.board.me(LIVE)["id"]
    cfg.kankan_username = cfg.kankan_username or project.board.me(LIVE)["username"]
    problems = account_warnings(project.trello, cfg)
    if problems:
        checks.append(Check("notifications", MANUAL, problems[0],
                            "give kankan its own Trello account (user manual §1.3), invite it to the board, then "
                            "kankan init --reauth"))
    else:
        checks.append(Check("notifications", OK, f"kankan acts as @{cfg.kankan_username}; Trello notifies each card's "
                            "members, and cards that never had members get a mention of their creator or the "
                            "board's admins"))
    snap = project.board.snapshot(LIVE)
    block = registry_block(snap.desc) or {}
    if block.get("registry-id") != cfg.registry_id:
        checks.append(Check("registry", MANUAL, f"the board is bound to {block.get('host')}:{block.get('path')}",
                            "stop the other clone's agents, then kankan init --takeover"))
        return checks + [Check(n, SKIPPED, "board bound to another clone") for n in rest[1:]]
    checks.append(Check("registry", OK, "this clone"))
    closed = [name for list_id, name in cfg.required_lists().items()
              if list_id not in snap.lists or snap.lists[list_id].closed]
    checks.append(Check("lists", MANUAL, f"archived or deleted: {', '.join(closed)}",
                        f"unarchive list {closed[0]} on Trello") if closed else Check("lists", OK, "open"))
    checks.append(_check_qa_list(paths, project, cfg, snap, fix))
    missing = [name for attr, name in (("label_hold", "HOLD"), ("label_question", "Question"), ("label_error", "Error"))
               if getattr(cfg, attr) not in snap.labels]
    if not missing:
        checks.append(Check("labels", OK, "present"))
    elif not fix:
        checks.append(Check("labels", MANUAL, f"missing: {', '.join(missing)}", "kankan doctor (without --no-fix)"))
    else:
        from kankan.config import load_config
        with project_lock(paths):
            fresh = load_config(paths)  # a launcher may have registered a seat meanwhile
            ensure_labels(fresh, project.trello, snap)
            save_config(paths, fresh)
        checks.append(Check("labels", FIXED, f"recreated {', '.join(missing)}"))
        checks.append(Check("labels-restart", WARN, "running launchers read label IDs at startup; a recreated HOLD "
                            "does not restore which cards were held",
                            "restart the agents (kankan seat stop <seat>, then kankan seat start <seat>)"))
    checks += settings_checks(project, fix=fix, online=True)
    if fix:
        if listnames.synchronize(project):
            checks.append(Check("list-prefix", FIXED, "applied the configured list prefix"))
    elif listnames.needs_update(cfg, snap.lists):
        checks.append(Check("list-prefix", MANUAL, "list names need the configured prefix",
                            "kankan doctor (without --no-fix)"))
    issues = diag.reconcile(project, record=fix)
    stranded = [i for i in issues if i.kind in ("card_without_ref", "blocked_without_ref")]
    step = "kankan reconcile, then kankan reconcile --fix if appropriate"
    if stranded:  # takeover F§25.3
        step = (f"kankan reconcile --fix moves the {len(stranded)} card(s) left without a claim back to Backlog; "
                "kankan reconcile shows the other issues")
    checks.append(Check("reconcile", WARN, f"{len(issues)} issue(s)", step) if issues
                  else Check("reconcile", OK, "consistent"))
    return checks


def _check_qa_list(paths: Paths, project: Project, cfg: Config, snap: Snapshot, fix: bool) -> Check:
    """The ``Q&A`` list: added when missing from the configuration, unarchived or recreated when gone."""
    from kankan.config import load_config, project_lock, qa_list_open, save_config
    from kankan.init import ensure_qa_list
    if qa_list_open(cfg, snap.lists):
        return Check("qa-list", OK, "open")
    problem = "not configured" if not cfg.qa_list else (
        "archived" if cfg.qa_list in snap.lists else "deleted")
    if not fix:
        return Check("qa-list", MANUAL, f"the Q&A list is {problem}", "kankan doctor (without --no-fix)")
    with project_lock(paths):
        fresh = load_config(paths)  # a launcher may have registered a seat meanwhile
        done = ensure_qa_list(fresh, project.trello, snap)
        save_config(paths, fresh)
    return Check("qa-list", FIXED, f"{done} the Q&A list" if done else "open")


# ------------------------------------------------------------------ entry points
def run(cwd: Optional[Path], fix: bool = True, online: bool = True,
        types: Sequence[str] = ("claude", "codex")) -> List[Check]:
    paths = None
    if cwd is not None:
        try:
            paths = Paths.discover(cwd)
        except KankanError:
            paths = None
    checks = machine_checks(fix, types, paths)
    if cwd is not None:
        checks += _project_checks(Path(cwd), fix, online, types)
    if paths is not None and not online:
        try:
            from kankan.config import load_config
            checks += settings_checks(SimpleNamespace(paths=paths, cfg=load_config(paths)), fix=False, online=False)
        except KankanError as err:
            checks.append(Check("settings", MANUAL, err.message, "kankan doctor"))
    return checks


def settings_checks(project: Project | SimpleNamespace, *, fix: bool, online: bool) -> list[Check]:
    from kankan import boardconfig, boardsettings, model_catalog, seeds, settings_setup
    from kankan.adapters import adapter_types
    paths: Paths = project.paths
    # The offline caller supplies only local configuration. Online checks have a bound project.
    board_project = cast("Project", project) if online else None
    types = adapter_types(paths)
    roles = boardconfig.roles(paths)
    checks = []
    try:
        if online and fix:
            for agent_type in types:
                catalog = model_catalog.refresh(paths, agent_type, force=True)
                checks.append(Check(f"catalog:{agent_type}", OK if catalog['source'] in ('command', 'override') else WARN, catalog['source']))
        adapters = seeds.ensure(paths, types, interactive=online and fix, say=lambda text: print(text, file=sys.stderr), roles=roles)
    except KankanError as err:
        checks.append(Check("settings", MANUAL, err.message, "kankan doctor in a terminal, or set seeds in agents.json"))
        if err.status != Status.NEEDS_ACTION:
            return checks
        fix = False  # Missing seeds leave settings-card synchronization and feedback read-only.
        adapters = boardsettings.adapters_for(paths)
    if board_project is not None:
        try:
            if fix:
                reports = settings_setup.ensure(board_project, adapters, say=lambda text: None)
                checks.extend(Check("settings-created", FIXED, report) for report in reports)
            else:
                report = settings_setup.ensure_instructions_card(board_project, adapter_types(paths), write=False)
                if report:  # card instructions T§23.6
                    checks.append(Check("instructions-card", WARN, report, "kankan doctor (without --no-fix)"))
                report = settings_setup.ensure_alerts_card(board_project, write=False)
                if report:  # alerts T§30.4
                    checks.append(Check("alerts-card", WARN, report, "kankan doctor (without --no-fix)"))
            from kankan import login, messages
            orphan = login.card_orphan(board_project)  # agentlogin F§8
            if orphan and fix:
                board_project.trello.archive_card(orphan)
                login.change(paths, lambda record: record.update(login_card=None, commands_done=[]))
                checks.append(Check("login-card", FIXED, messages.LOGIN_CARD_ARCHIVED))
            elif orphan:
                checks.append(Check("login-card", WARN, messages.LOGIN_CARD_ORPHAN, "kankan doctor (without --no-fix)"))
            read = boardsettings.from_snapshot(board_project, board_project.board.snapshot(LIVE))
            evaluation = boardsettings.apply_read(board_project, read, adapters, write=fix)
            if fix:
                boardsettings.drain_actions(board_project)
            values = evaluation.values
        except KankanError as err:
            if err.status == Status.TRELLO_ERROR and (err.data or {}).get('status') in (400, 404):
                checks.append(Check("settings-backend", WARN, "backend lacks settings checklists; using seeds"))
                values = boardconfig._values(boardconfig.load(paths), boardconfig.schema(adapters, roles))
            else:
                raise
    else:
        values = boardconfig._values(boardconfig.load(paths), boardconfig.schema(adapters, roles))
    from kankan import modelcheck
    for role, value in values.items():
        if role not in roles:
            continue  # evaluated (never an unknown setting) but inactive: no check and no probe
        checks.append(Check(f"settings:{role}", OK, boardconfig.display(value)))
        pairs = cast(dict[str, ModelEffort], value)  # Only role settings hold model/effort pairs.
        for agent_type, pair in pairs.items():
            result = modelcheck.check(adapters[agent_type], pair, read_only=not (online and fix))
            checks.append(Check(f"model:{role}:{agent_type}", OK if result.status == 'passed' else WARN,
                                f"{pair.name}: {result.status}" + (f" ({result.message})" if result.message else '')))
            if board_project is not None and fix:
                state = boardconfig.load(paths)
                request = boardconfig.CheckRequest(role, agent_type, pair, state.settings.get(role, {}).get('revision', 0))
                boardsettings.record_check(board_project, request, result)
    if board_project is not None and fix:
        boardsettings.drain_actions(board_project)
    return checks


def preflight(types: Sequence[str], paths: Paths | None = None, roles: Sequence[str] = WORK_ROLES) -> None:
    """Offline checks before starting agents of ``types``: a missing CLI, kankan or skill stops the start."""
    from kankan import seeds
    seeds.preflight(paths, types, roles)
    if os.environ.get("KANKAN_SKIP_PREFLIGHT") == "1":
        return
    checks = [check_kankan_path(),
              *[c for c in check_agents(paths, types) if c.name.startswith(("agent:", "full-access:"))],
              _ensure_skill_links(types)]
    manual = [c for c in checks if c.status == MANUAL or (c.name.startswith("agent:") and c.status == WARN)]
    if manual:
        raise KankanError(Status.CONFIG_ERROR, "cannot start the agents:\n" + "\n".join(
            f"- {c.detail}: {c.action}" for c in manual), {"checks": [asdict(c) for c in manual]})


def report_text(checks: List[Check]) -> str:
    label = {OK: "ok", FIXED: "fixed", MANUAL: "MANUAL", WARN: "warn", SKIPPED: "skipped"}
    lines = [f"  {label[c.status]:<8} {c.name:<20} {c.detail}" for c in checks]
    steps = [c for c in checks if c.status == MANUAL]
    if steps:
        lines.append("Manual steps:")
        lines += [f"  {i}. {c.action}" for i, c in enumerate(steps, 1)]
    warns = [c for c in checks if c.status == WARN and c.action]
    if warns:
        lines.append("Suggestions:")
        lines += [f"  - {c.action}" for c in warns]
    return "\n".join(lines)
