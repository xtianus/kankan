"""``kankan doctor`` (operations technical §4): checks the machine
and, inside a clone, the project; fixes what is safe and lists the manual steps for the rest.

With ``fix`` false (``--no-fix``) nothing is written and nothing is asked; ``online`` false (``--offline``) skips
Trello. On a board of another version or bound to another clone, the board is never repaired: the mismatch is a
manual step. The repairs follow the lock order of workflow T§3.4: the lists and labels are repaired under the
project lock (and their new IDs saved in ``config.json``, read again under it), the setting cards under their own
construction lock outside it, and the model checks outside every lock."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Collection, Dict, List, Mapping, Optional

from kankan import build, gitutil
from kankan.boardreader import LIVE
from kankan.config import Paths, project_lock
from kankan.errors import KankanError, Status
from kankan import adapters, config, listnames, messages, suiteturns, tune
from kankan.trello import BOARD_TOO_MANY_LISTS

if TYPE_CHECKING:
    from kankan.project import Project

OK, FIXED, MANUAL, WARN, SKIPPED = "ok", "fixed", "manual", "warn", "skipped"
MIN_GIT, MIN_TMUX = (2, 38), (3, 2)
LOGIN_TIMEOUT = 15
STALE_DAYS = 7  # workflow T§16: the oldest integration not yet in the user branch
REPORT_WIDTH = 120  # the most characters of a row of a finding (doctor-width F§2)
DETAIL_INDENT = 34  # the width of the first two columns with their spaces
CACHE_VERSION = 2  # this kankan's folder of ``~/.cache/kankan`` (agents T§3.6: ``v2/``)
Ask = Callable[[str], bool]
Found = Callable[["Check"], None]
"""Receives each finding as soon as it is made; the functions that wait between two findings report through it."""


@dataclass
class Check:
    name: str
    status: str
    detail: Optional[str]
    action: Optional[str] = None


def _ignore(_check: Check) -> None:
    pass


def _report(checks: List[Check], found: Found) -> None:
    for check in checks:
        found(check)


def _version(text: str) -> Optional[tuple[int, int]]:
    match = re.search(r"(\d+)\.(\d+)", text)
    return (int(match.group(1)), int(match.group(2))) if match else None


def _run(argv: List[str], timeout: float = 10, cwd: Optional[Path] = None,
         new_session: bool = False) -> Optional[subprocess.CompletedProcess[str]]:
    try:
        return subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout,
                              stdin=subprocess.DEVNULL, cwd=cwd, start_new_session=new_session)
    except (OSError, subprocess.TimeoutExpired):
        return None


def _never(_text: str) -> bool:
    return False


# ---------------------------------------------------------------------- machine (operations T§4)

def check_git() -> Check:
    proc = _run(["git", "--version"])
    version = _version(proc.stdout) if proc and proc.returncode == 0 else None
    if version is None:
        return Check("git", MANUAL, messages.DOCTOR_NOT_FOUND.format(tool="git"), messages.DOCTOR_INSTALL_GIT)
    if version < MIN_GIT:
        return Check("git", MANUAL, messages.DOCTOR_TOO_OLD.format(tool="git", version="%d.%d" % version),
                     messages.DOCTOR_INSTALL_GIT)
    return Check("git", OK, "git %d.%d" % version)


def check_tmux() -> Check:
    proc = _run(["tmux", "-V"]) if shutil.which("tmux") else None
    version = _version(proc.stdout) if proc and proc.returncode == 0 else None
    if version is None:
        return Check("tmux", MANUAL, messages.DOCTOR_NOT_FOUND.format(tool="tmux"), messages.DOCTOR_INSTALL_TMUX)
    if version < MIN_TMUX:
        return Check("tmux", MANUAL, messages.DOCTOR_TOO_OLD.format(tool="tmux", version="%d.%d" % version),
                     messages.DOCTOR_INSTALL_TMUX)
    return Check("tmux", OK, "tmux %d.%d" % version)


KANKAN_PATH_SENTINEL = "kankan-doctor-path:"
"""Starts the line on which the login shell of :func:`check_kankan_path` prints the path of ``kankan``."""


def _pipx_has_kankan() -> bool:
    """Whether pipx has an environment for kankan (release-install T§8)."""
    proc = _run(["pipx", "environment", "--value", "PIPX_LOCAL_VENVS"])
    folder = proc.stdout.strip() if proc is not None and proc.returncode == 0 else ""
    return bool(folder) and (Path(folder) / "kankan").is_dir()


def check_kankan_path() -> Check:
    """``kankan`` on the login ``PATH`` (``bash -lc 'type -P kankan'``, which finds only files, not a shell function):
    Codex runs commands with that ``PATH``.

    The path is read from the last line starting with :data:`KANKAN_PATH_SENTINEL`: whatever the startup files print
    is discarded, and the shell runs in a new session, without a controlling terminal to write to."""
    script = "printf '\\n%%s%%s\\n' '%s' \"$(type -P kankan)\"" % KANKAN_PATH_SENTINEL
    proc = _run(["bash", "-lc", script], new_session=True)
    lines = proc.stdout.splitlines() if proc is not None else []
    marked = [line for line in lines if line.startswith(KANKAN_PATH_SENTINEL)]
    found = marked[-1][len(KANKAN_PATH_SENTINEL):].strip() if marked else ""
    if not found:
        step = messages.DOCTOR_KANKAN_ENSUREPATH if _pipx_has_kankan() else messages.DOCTOR_KANKAN_INSTALL
        return Check("kankan-path", MANUAL, messages.DOCTOR_KANKAN_NOT_ON_PATH, step)
    return Check("kankan-path", OK, found)


def check_harnesses(main_checkout: Optional[Path], configured: Optional[Collection[str]], found: Found) -> None:
    """Each configured harness (``configured``; every harness with an adapter outside a clone or before agents are
    configured): the adapter valid (it refuses a command without its full-access arguments, agents T§2.1), its command
    on the ``PATH`` and its login (a warning). Harnesses of one program share the last two, reported under the harness
    that names the program (agy-quota-groups T§3)."""
    programs = {adapters.program(harness) for harness in configured or ()}
    for harness in adapters.adapter_types(main_checkout):
        if configured and adapters.program(harness) not in programs:
            continue
        try:
            adapter = adapters.load_adapter(main_checkout, harness)
        except KankanError as err:
            files = [str(path) for path in adapters.sources(main_checkout) if _overrides_harness(path, harness)]
            found(Check(f"adapter:{harness}", MANUAL, messages.DOCTOR_ADAPTER_INVALID.format(
                error=err.message, files=", ".join(files) or messages.DOCTOR_ADAPTER_SHIPPED),
                messages.DOCTOR_FIX_ADAPTER.format(files=", ".join(files) or messages.DOCTOR_ADAPTER_SHIPPED)))
            try:  # an invalid name stops this harness only: what its program shares is still checked
                adapter = adapters.load_adapter(main_checkout, harness, names=False)
            except KankanError:
                continue
        if adapters.program(harness) != harness:
            continue
        where = shutil.which(adapter.command[0]) if adapter.command else None
        if where is None:
            found(Check(f"harness:{harness}", WARN, messages.DOCTOR_HARNESS_MISSING.format(
                harness=harness, command=adapter.command[0] if adapter.command else "?"),
                messages.DOCTOR_HARNESS_INSTALL.format(harness=harness)))
            continue
        found(Check(f"harness:{harness}", OK, f"{where} ({' '.join(adapter.full_access) or 'full access'})"))
        if not adapter.login_check:
            found(Check(f"login:{harness}", SKIPPED, messages.DOCTOR_LOGIN_UNCHECKED))
            continue
        proc = _run(list(adapter.login_check), timeout=LOGIN_TIMEOUT)
        if proc is None:
            found(Check(f"login:{harness}", SKIPPED, messages.DOCTOR_LOGIN_NO_ANSWER.format(
                command=" ".join(adapter.login_check))))
        elif proc.returncode == 0:
            found(Check(f"login:{harness}", OK, messages.DOCTOR_LOGGED_IN))
        else:
            found(Check(f"login:{harness}", WARN, messages.DOCTOR_LOGIN_FAILED.format(
                command=" ".join(adapter.login_check)), messages.DOCTOR_LOGIN_STEP.format(command=adapter.command[0])))


def _overrides_harness(path: Path, harness: str) -> bool:
    """Whether the ``agents.json`` at ``path`` changes ``harness``, also through the entry it inherits
    (agy-quota-groups T§3; an unreadable file counts: it may)."""
    if not path.exists():
        return False
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError):
        return True
    return not isinstance(raw, dict) or harness in raw or adapters.program(harness) in raw


def _skill_state(loaded: List[adapters.Adapter]) -> List[Path]:
    """The skill folders whose ``SKILL.md`` is not a link to this installation's loader."""
    package = tune.shipped_skills_dir()
    wrong: List[Path] = []
    seen: set[Path] = set()
    for adapter in loaded:
        if not adapter.skills_dir:
            continue
        folder = Path(os.path.expanduser(adapter.skills_dir))
        if folder in seen:
            continue
        seen.add(folder)
        for skill in tune.SKILLS:
            link = folder / skill / tune.SKILL_FILE
            loader = package / skill / tune.LOADER_FILE
            if not (link.is_symlink() and link.exists() and link.resolve() == loader.resolve()):
                wrong.append(folder / skill)
    return wrong


def check_skills(main_checkout: Optional[Path], fix: bool) -> Check:
    """The skill links (skills technical §2): installed or refreshed as ``kankan skill install`` does, without
    ``--force``; a real file or folder in the way is a manual step."""
    from kankan import skill_install
    try:
        loaded = [adapters.load_adapter(main_checkout, harness, names=False)  # agy-quota-groups T§2: no model needed
                  for harness in adapters.adapter_types(main_checkout)]
    except KankanError as err:
        return Check("skills", SKIPPED, err.message)
    wrong = _skill_state(loaded)
    if not wrong:
        return Check("skills", OK, messages.DOCTOR_SKILLS_OK)
    if not fix:
        return Check("skills", MANUAL, messages.DOCTOR_SKILLS_STALE.format(paths=", ".join(map(str, wrong))),
                     messages.DOCTOR_RUN_FIX)
    skill_install.install(loaded, False)
    left = _skill_state(loaded)
    if left:
        return Check("skills", MANUAL, messages.DOCTOR_SKILLS_IN_THE_WAY.format(paths=", ".join(map(str, left))),
                     messages.DOCTOR_SKILLS_FORCE)
    return Check("skills", FIXED, messages.DOCTOR_SKILLS_INSTALLED.format(count=len(wrong)))


def check_logind() -> Check:
    proc = _run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "KillUserProcesses"]) \
        if shutil.which("loginctl") else None
    if proc is None or proc.returncode != 0 or "=" not in proc.stdout:
        return Check("logind", SKIPPED, messages.DOCTOR_LOGIND_UNKNOWN)
    if proc.stdout.strip().endswith("=yes"):
        return Check("logind", WARN, messages.DOCTOR_KILL_USER_PROCESSES, messages.DOCTOR_KILL_USER_PROCESSES_STEP)
    return Check("logind", OK, "KillUserProcesses=no")


def _units() -> List[Path]:
    folder = Path(os.path.expanduser("~")) / ".config" / "systemd" / "user"
    return sorted(folder.glob("kankan-up@*.service")) if folder.is_dir() else []


def check_linger() -> Check:
    if not _units():
        return Check("linger", SKIPPED, messages.DOCTOR_NO_UNIT)
    proc = _run(["loginctl", "show-user", os.environ.get("USER", ""), "-p", "Linger"]) \
        if shutil.which("loginctl") else None
    if proc is None or proc.returncode != 0:
        return Check("linger", SKIPPED, messages.DOCTOR_LINGER_UNKNOWN)
    if proc.stdout.strip() == "Linger=yes":
        return Check("linger", OK, "Linger=yes")
    return Check("linger", MANUAL, messages.DOCTOR_LINGER_OFF, messages.DOCTOR_LINGER_STEP)


_VERSION_DIR = re.compile(r"^v(\d+)$")


def cache_root() -> Path:
    return Path(os.path.expanduser("~")) / ".cache" / "kankan"


def older_caches(root: Optional[Path] = None) -> List[Path]:
    """The older cache versions and files under ``~/.cache/kankan`` (operations T§4): version 1's top-level
    ``model-checks.json`` and ``*-models.json``, and ``v<n>/`` folders with ``n`` below this kankan's. Newer ``v<n>/``
    folders are another kankan's and never listed."""
    root = root or cache_root()
    if not root.is_dir() or root.is_symlink():
        return []
    found: List[Path] = []
    for entry in sorted(root.iterdir()):
        match = _VERSION_DIR.match(entry.name)
        if match and entry.is_dir() and not entry.is_symlink():
            if int(match.group(1)) < CACHE_VERSION:
                found.append(entry)
        elif entry.is_file() and (entry.name == "model-checks.json" or entry.name.endswith("-models.json")):
            found.append(entry)
    return found


def check_caches(fix: bool, ask: Ask, interactive: bool, root: Optional[Path] = None) -> Check:
    """Older caches: offered for deletion on a terminal; under ``--no-fix`` or without a terminal only reported."""
    found = older_caches(root)
    if not found:
        return Check("caches", OK, messages.DOCTOR_CACHES_OK)
    names = ", ".join(str(path) for path in found)
    if not fix or not interactive or not ask(messages.DOCTOR_CACHES_ASK.format(paths=names)):
        return Check("caches", WARN, messages.DOCTOR_CACHES_OLD.format(paths=names), messages.DOCTOR_CACHES_STEP)
    for path in found:
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
        else:
            path.unlink(missing_ok=True)
    return Check("caches", FIXED, messages.DOCTOR_CACHES_DELETED.format(paths=names))


def configured_harnesses(main_checkout: Optional[Path]) -> List[str]:
    """The harnesses the clone uses: those of ``config.json`` and those with a type in force on a setting card
    (operations T§4, harness-enable T§5); empty outside a clone, without a readable configuration or before agents are
    configured."""
    from kankan import agents_up, boardsettings
    if main_checkout is None:
        return []
    try:
        paths = config.discover(main_checkout)
        agents = config.load_config(paths).agents or {}
        return list(dict.fromkeys(agents_up.harnesses_of(agents) + boardsettings.harnesses_on_cards(paths, agents)))
    except KankanError:
        return []


def machine_checks(main_checkout: Optional[Path], fix: bool, ask: Ask, interactive: bool, found: Found) -> None:
    found(check_git())
    found(check_tmux())
    found(check_kankan_path())
    check_harnesses(main_checkout, configured_harnesses(main_checkout), found)
    found(check_skills(main_checkout, fix))
    found(check_logind())
    found(check_linger())
    found(check_caches(fix, ask, interactive))


# ---------------------------------------------------------------------- project, offline (operations T§4)

def check_properties(main_checkout: Path, fix: bool) -> List[Check]:
    """Both properties files (operations T§2.5): documentation lines added and changed default lines rewritten
    (never a value line or a user's line), invalid values and unknown keys, and the local file ignored by Git."""
    folder = main_checkout / tune.TUNE_DIR
    checks: List[Check] = []
    for name, local in ((tune.COMMITTED_FILE, False), (tune.LOCAL_FILE, True)):
        lines = tune.maintain_file(folder / name, local, write=fix)
        if not lines:
            checks.append(Check(f"properties:{name}", OK, messages.DOCTOR_PROPERTIES_OK))
        elif fix:
            checks.append(Check(f"properties:{name}", FIXED, messages.DOCTOR_PROPERTIES_WRITTEN.format(count=len(lines))))
        else:
            checks.append(Check(f"properties:{name}", WARN, messages.DOCTOR_PROPERTIES_MISSING.format(
                count=len(lines)), messages.DOCTOR_RUN_FIX))
    for problem in tune.Settings.load(main_checkout).problems():
        checks.append(Check("settings", MANUAL, problem, messages.DOCTOR_SETTINGS_STEP))
    relative = f"{tune.TUNE_DIR}/{tune.LOCAL_FILE}"
    if not (folder / tune.LOCAL_FILE).exists():
        return checks
    ignored = _ignored(main_checkout, relative)
    fixed = False
    if not ignored and fix:
        ignore = folder / ".gitignore"
        text = ignore.read_text() if ignore.exists() else ""
        if tune.LOCAL_FILE not in text.splitlines():
            ignore.write_text(text + ("" if not text or text.endswith("\n") else "\n") + f"{tune.LOCAL_FILE}\n")
        ignored = fixed = _ignored(main_checkout, relative)
    if fixed:
        checks.append(Check("local-ignored", FIXED, messages.DOCTOR_LOCAL_IGNORED_FIXED))
    elif ignored:
        checks.append(Check("local-ignored", OK, relative))
    else:
        checks.append(Check("local-ignored", MANUAL, messages.DOCTOR_LOCAL_NOT_IGNORED.format(path=relative),
                            messages.DOCTOR_LOCAL_NOT_IGNORED_STEP.format(path=relative)))
    return checks


def _ignored(main_checkout: Path, relative: str) -> bool:
    """Whether Git ignores the file (a committed file is not ignored, whatever ``.gitignore`` says)."""
    return gitutil.run(main_checkout, ["check-ignore", "-q", relative], check=False).returncode == 0


def _turn_text(minutes: int) -> str:
    """The longest turn in words, such as ``1 hour 30 minutes``."""
    hours, rest = divmod(minutes, 60)
    return " ".join(f"{count} {unit}{'' if count == 1 else 's'}"
                    for count, unit in ((hours, "hour"), (rest, "minute")) if count)


def check_suite_warden(project: Project, fix: bool) -> List[Check]:
    """The suite warden in force, always reported, and with it on, its turn folder (suite warden F§7.3, T§10). Only
    the default folder is ever created."""
    settings = project.settings

    def source(key: str) -> str:
        found = settings.source(key)
        return messages.DOCTOR_SUITE_DEFAULT if found is None else messages.DOCTOR_SUITE_SET_IN.format(file=found)

    if not settings.get("suite_warden"):
        return [Check("suite-warden", OK, messages.DOCTOR_SUITE_WARDEN_OFF.format(warden=source("suite_warden")))]
    raw = settings.get("suite_turn_folder")
    line = messages.DOCTOR_SUITE_WARDEN_ON.format(
        warden=source("suite_warden"), folder=raw, source=source("suite_turn_folder"),
        turn=_turn_text(settings.get("suite_longest_turn_minutes")))
    return [Check("suite-warden", OK, line), _check_suite_folder(raw, fix)]


def _check_suite_folder(raw: str, fix: bool) -> Check:
    folder = suiteturns.folder(raw)
    default = suiteturns.is_default(folder)
    existed = folder.exists()
    result = suiteturns.check(folder, create=fix and default)
    if default and not existed and not fix:
        return Check("suite-folder", WARN, messages.DOCTOR_SUITE_FOLDER_ABSENT.format(folder=raw),
                     messages.DOCTOR_RUN_FIX)
    if result.problem is not None:
        step = messages.DOCTOR_SUITE_FOLDER_STEP.format(folder=raw) if default else \
            messages.DOCTOR_SUITE_FOLDER_COMMANDS.format(commands=" && ".join(suiteturns.commands(folder)))
        return Check("suite-folder", MANUAL,
                     messages.DOCTOR_SUITE_FOLDER_PROBLEM.format(folder=raw, reason=result.problem), step)
    if result.network is not None:
        return Check("suite-folder", WARN,
                     messages.DOCTOR_SUITE_FOLDER_NETWORK.format(folder=raw, kind=result.network),
                     messages.DOCTOR_SUITE_FOLDER_NETWORK_STEP)
    if not existed:
        return Check("suite-folder", FIXED, messages.DOCTOR_SUITE_FOLDER_CREATED.format(folder=raw))
    return Check("suite-folder", OK, messages.DOCTOR_SUITE_FOLDER_OK.format(folder=raw))


_TUNE_FOLDERS = {"skills-override", "skills-extend"}


def check_tune(main_checkout: Path, fix: bool) -> List[Check]:
    """The ``kankan.tune`` structure (skills technical §3.4): missing files created (never a user's file changed),
    unknown folders reported, an unreadable or empty ``SKILL.md`` reported (it is ignored). Files are not reported: a
    project may keep its own there, such as the script of ``phase_check_command``."""
    folder = main_checkout / tune.TUNE_DIR
    created = tune.ensure_structure(main_checkout, write=fix)
    checks: List[Check] = []
    if created:
        checks.append(Check("kankan.tune", FIXED if fix else WARN, messages.DOCTOR_TUNE_CREATED.format(
            files=", ".join(created)) if fix else messages.DOCTOR_TUNE_MISSING.format(files=", ".join(created)),
            None if fix else messages.DOCTOR_RUN_FIX))
    unknown: List[str] = []
    empty: List[str] = []
    if folder.is_dir():
        unknown += [f"{tune.TUNE_DIR}/{entry.name}" for entry in sorted(folder.iterdir())
                    if entry.is_dir() and entry.name not in _TUNE_FOLDERS and not entry.name.startswith(".")]
        for kind in ("skills-override", "skills-extend"):
            base = folder / kind
            if not base.is_dir():
                continue
            for entry in sorted(base.iterdir()):
                if entry.is_dir() and entry.name not in tune.SKILLS:
                    unknown.append(f"{tune.TUNE_DIR}/{kind}/{entry.name}")
                elif entry.is_dir():
                    skill_file = entry / tune.SKILL_FILE
                    if skill_file.exists() and not _skill_text(skill_file):
                        empty.append(f"{tune.TUNE_DIR}/{kind}/{entry.name}/{tune.SKILL_FILE}")
    if unknown:
        checks.append(Check("kankan.tune-unknown", WARN, messages.DOCTOR_TUNE_UNKNOWN.format(paths=", ".join(unknown)),
                            messages.DOCTOR_TUNE_UNKNOWN_STEP))
    if empty:
        checks.append(Check("kankan.tune-empty", WARN, messages.DOCTOR_TUNE_EMPTY.format(paths=", ".join(empty)),
                            messages.DOCTOR_TUNE_EMPTY_STEP))
    if not checks:
        checks.append(Check("kankan.tune", OK, str(folder)))
    return checks


def _skill_text(path: Path) -> str:
    """The body of a ``SKILL.md`` after its front matter, or empty when it is unreadable."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""
    return tune.split_front_matter(text)[1].strip()


def check_hook(paths: Paths, fix: bool) -> Check:
    from kankan import init
    hooks_path = gitutil.run(paths.repo, ["config", "--get", "core.hooksPath"], check=False).stdout.strip()
    if hooks_path:
        return Check("hook", MANUAL, messages.INIT_HOOK_HOOKS_PATH.format(path=hooks_path), messages.DOCTOR_HOOK_STEP)
    hook = paths.gcd / "hooks" / "pre-push"
    current = hook.read_text(errors="replace") if hook.exists() else None
    if current is not None and init.HOOK_MARKER not in current:
        return Check("hook", MANUAL, messages.INIT_HOOK_FOREIGN.format(path=hook), messages.DOCTOR_HOOK_STEP)
    if current == init.hook_content() and os.access(hook, os.X_OK):
        return Check("hook", OK, str(hook))
    if not fix:
        return Check("hook", MANUAL, messages.DOCTOR_HOOK_OUTDATED.format(path=hook), messages.DOCTOR_RUN_FIX)
    warning = init.install_hook(paths)
    return Check("hook", MANUAL, warning, messages.DOCTOR_HOOK_STEP) if warning else Check("hook", FIXED, str(hook))


def check_exclude(paths: Paths, fix: bool) -> Check:
    from kankan import init
    exclude = paths.gcd / "info" / "exclude"
    if exclude.exists() and "/.kankan/" in exclude.read_text().splitlines():
        return Check("exclude", OK, str(exclude))
    if not fix:
        return Check("exclude", MANUAL, messages.DOCTOR_EXCLUDE_MISSING.format(path=exclude), messages.DOCTOR_RUN_FIX)
    init.add_excludes(paths)
    return Check("exclude", FIXED, str(exclude))


def check_branches(project: Project, fix: bool) -> List[Check]:
    """The default integration branch (exists, named in ``git config kankan.integrationBranch``, not checked out,
    divergence from the user branch with the 7-day warning of workflow T§16) and each owned `integration:` branch
    (not checked out, ahead and behind; deleted is information)."""
    from kankan import diag
    cfg, repo = project.cfg, project.paths.repo
    default, user = cfg.integration_branch, cfg.user_branch
    if gitutil.rev(repo, f"refs/heads/{default}") is None:
        return [Check("integration-branch", MANUAL, messages.DOCTOR_BRANCH_MISSING.format(branch=default),
                      messages.DOCTOR_BRANCH_MISSING_STEP)]
    checks: List[Check] = []
    configured = gitutil.run(repo, ["config", "--get", "kankan.integrationBranch"], check=False).stdout.strip()
    if configured != default:
        if fix:
            gitutil.run(repo, ["config", "kankan.integrationBranch", default])
            checks.append(Check("integration-branch", FIXED, messages.DOCTOR_BRANCH_CONFIG_SET.format(branch=default)))
        else:
            checks.append(Check("integration-branch", MANUAL, messages.DOCTOR_BRANCH_CONFIG.format(branch=default),
                                f"git config kankan.integrationBranch {default}"))
    data = diag.integration_branches(project)
    for path in data["default_checked_out"]:
        checks.append(Check("integration-branch", WARN, messages.STATUS_IBRANCH_CHECKED_OUT.format(
            branch=default, path=path), messages.DOCTOR_CHECKED_OUT_STEP.format(path=path, branch=default)))
    if not checks:
        checks.append(Check("integration-branch", OK, default))
    if user != default and gitutil.rev(repo, f"refs/heads/{user}") is not None:
        behind, ahead = (int(n) for n in gitutil.out(repo, ["rev-list", "--left-right", "--count",
                                                            f"refs/heads/{user}...refs/heads/{default}"]).split())
        detail = messages.DOCTOR_DIVERGENCE.format(branch=default, ahead=ahead, behind=behind, user=user)
        dates = gitutil.out(repo, ["log", "--first-parent", "--merges", "--format=%cI",
                                   f"refs/heads/{user}..refs/heads/{default}"]).split()
        # the oldest by date: a merge can carry an older date than its first parent's
        age = (datetime.now(timezone.utc) - min(map(datetime.fromisoformat, dates))).days if dates else 0
        if age >= STALE_DAYS:
            checks.append(Check("divergence", WARN, messages.DOCTOR_STALE.format(detail=detail, days=age),
                                "kankan release"))
        else:
            checks.append(Check("divergence", OK, detail))
    for row in data["branches"]:
        name = f"integration:{row['branch']}"
        if not row["exists"]:
            checks.append(Check(name, OK, messages.STATUS_IBRANCH_DELETED.format(branch=row["branch"])))
            continue
        for path in row["checked_out"]:
            checks.append(Check(name, WARN, messages.STATUS_IBRANCH_CHECKED_OUT.format(branch=row["branch"], path=path),
                                messages.DOCTOR_CHECKED_OUT_STEP.format(path=path, branch=row["branch"])))
        if row["ahead"] is not None:
            checks.append(Check(name, OK, messages.STATUS_IBRANCH.format(branch=row["branch"], ahead=row["ahead"],
                                                                        behind=row["behind"], default=default)))
    return checks


# Common interpreter names can identify generated units even after the old installation disappears.
_PYTHON_PATH = r"(?:/[^/\s]+)*/(?:python|pypy)(?:3(?:\.\d+)?)?(?:[dt]+|-dbg|-c)?"


def _normalized_unit(text: str, current_exec: str) -> str:
    """Compare generated commands across installation paths and the promotion from ``v2 up`` to ``up``."""
    text = re.sub(r"^Environment=PATH=.*$", "Environment=PATH=", text, flags=re.M)
    interpreter = f"(?:{re.escape(sys.executable)}|{_PYTHON_PATH})"
    command = rf'^ExecStart={interpreter} -c "{re.escape(build.BOOTSTRAP)}"(?: v2)? up$'
    return re.sub(command, lambda _: current_exec, text, flags=re.M)


def check_autostart(project: Project, fix: bool) -> Check:
    """The autostart unit (agents T§7.2): a generated unit whose ``PATH`` lacks ``kankan`` or a configured harness, or
    whose command is not this installation's (``kankan v2 up`` before the swap), is rewritten keeping its enabled
    state; an edited unit is a manual step."""
    from kankan import agents_up
    unit = agents_up.unit_path(project.paths)
    if not unit.exists():
        return Check("autostart", SKIPPED, messages.DOCTOR_NO_UNIT)
    text = unit.read_text()
    wanted = agents_up.unit_content(project)
    match = re.search(r"^Environment=PATH=(.*)$", text, re.M)
    have = match.group(1).split(os.pathsep) if match else []
    needed = [part for part in agents_up.unit_search_path(project).split(os.pathsep)
              if part not in agents_up.SYSTEM_PATH]
    missing = [part for part in needed if part not in have]
    exec_line = re.search(r"^ExecStart=.*$", text, re.M)
    current_exec = f"ExecStart={agents_up.unit_exec()}"
    stale_exec = exec_line is None or exec_line.group(0) != current_exec
    if not missing and not stale_exec:
        return Check("autostart", OK, str(unit))
    problems = ([messages.DOCTOR_UNIT_PATH.format(dirs=", ".join(missing))] if missing else []) + \
        ([messages.DOCTOR_UNIT_EXEC] if stale_exec else [])
    if _normalized_unit(text, current_exec) != _normalized_unit(wanted, current_exec):
        return Check("autostart", MANUAL, messages.DOCTOR_UNIT_EDITED.format(unit=unit, problems="; ".join(problems)),
                     messages.DOCTOR_UNIT_EDITED_STEP.format(unit=unit))
    if not fix:
        return Check("autostart", MANUAL, messages.DOCTOR_UNIT_STALE.format(unit=unit, problems="; ".join(problems)),
                     messages.DOCTOR_RUN_FIX)
    unit.write_text(wanted)
    try:
        agents_up.systemctl("daemon-reload")
    except KankanError as err:
        return Check("autostart", WARN, messages.DOCTOR_UNIT_REWRITTEN.format(unit=unit), err.message)
    project.log("autostart_rewritten", unit=str(unit), missing=missing, exec=stale_exec)
    return Check("autostart", FIXED, messages.DOCTOR_UNIT_REWRITTEN.format(unit=unit))


def _state_files(paths: Paths) -> List[Path]:
    root = paths.kankan_dir
    found = [root / name for name in ("dispatcher.state.json", "dispatcher.proc.json", "board-settings.json",
                                      "card-sections.json", "control-cards.json", "agent-login.json", "alerts.json",
                                      "global-commands.json", "turbo.json")]
    instances_dir = root / "instances"
    if instances_dir.is_dir():
        found += sorted(instances_dir.glob("*.json"))
    return [path for path in found if path.exists()]


def check_state(project: Project) -> List[Check]:
    """Malformed state files (read raw: the loaders take a malformed file as empty, workflow T§3.1) and records."""
    from kankan import cards
    checks: List[Check] = []
    for path in _state_files(project.paths):
        try:
            json.loads(path.read_text())
        except (OSError, ValueError) as err:
            checks.append(Check("state", MANUAL, messages.DOCTOR_STATE_MALFORMED.format(path=path, error=err),
                                messages.DOCTOR_STATE_STEP.format(path=path)))
    for card_id, value in sorted(cards.parse_records(project).items()):
        if isinstance(value, KankanError):
            checks.append(Check("records", MANUAL, messages.DOCTOR_RECORD_MALFORMED.format(card=card_id,
                                                                                          error=value.message),
                                messages.DOCTOR_RECORD_STEP))
    return checks or [Check("state", OK, messages.DOCTOR_STATE_OK)]


# ---------------------------------------------------------------------- project, online (operations T§4)

def _repair_lists_and_labels(project: Project, fix: bool, found: Found) -> None:
    """The workflow lists (``Normalization`` only while used) and the `kankan` list, unarchived or recreated at their
    place, and kankan's labels recreated; the new IDs saved in ``config.json`` (read again under the lock)."""
    from kankan import init
    snap = project.board.snapshot(LIVE)
    cfg = project.cfg
    keys = [key for key in config.LIST_KEYS if cfg.normalization or key != "normalization"]
    archived = [key for key in keys if cfg.lists.get(key) in snap.lists and snap.lists[cfg.lists[key]].closed]
    deleted = [key for key in keys if cfg.lists.get(key) not in snap.lists]
    labels = [key for key in config.LABEL_KEYS if cfg.labels.get(key) not in snap.labels]
    if not archived and not deleted:
        found(Check("lists", OK, messages.DOCTOR_LISTS_OK))
    names = ", ".join(config.LIST_NAMES[key] for key in archived + deleted)
    if (archived or deleted) and not fix:
        found(Check("lists", MANUAL, messages.DOCTOR_LISTS_MISSING.format(names=names), messages.DOCTOR_RUN_FIX))
    if labels and not fix:
        found(Check("labels", MANUAL, messages.DOCTOR_LABELS_MISSING.format(
            names=", ".join(config.LABEL_NAMES[key] for key in labels)), messages.DOCTOR_RUN_FIX))
    elif not labels:
        found(Check("labels", OK, messages.DOCTOR_LABELS_OK))
    if not fix or not (archived or deleted or labels):
        return
    with project_lock(project.paths):
        fresh = config.load_config(project.paths)
        for key in archived:
            project.trello.unarchive_list(fresh.lists[key])
        snap = project.board.snapshot(LIVE)
        # without a terminal, an open list of the exact name is adopted without a question
        known = listnames.current(project.paths.repo)
        init.ensure_lists(fresh, project.trello, snap, init.Asker(lambda _question: "", interactive=False),
                          list_prefix=known, old_list_prefix=known)
        init.ensure_labels(fresh, project.trello, project.board.snapshot(LIVE))
        config.save_config(project.paths, fresh)
        project.cfg = fresh
        project.log("doctor_repaired", lists=archived + deleted, labels=labels)
    if archived or deleted:
        found(Check("lists", FIXED, messages.DOCTOR_LISTS_FIXED.format(names=names)))
    if labels:
        found(Check("labels", FIXED, messages.DOCTOR_LABELS_FIXED.format(
            names=", ".join(config.LABEL_NAMES[key] for key in labels))))
        if "hold" in labels:
            found(Check("labels-hold", WARN, messages.DOCTOR_HOLD_RECREATED))


def _setting_cards(project: Project, fix: bool, found: Found) -> None:
    """The setting cards (agents T§3): recreated and synchronized (under their construction lock, outside the project
    lock), the model checks run (outside every lock; with ``--no-fix`` only the cached results), the effective types
    printed; then the `Instructions`, `Alerts` and `Global Commands` cards and a `Login` card left without reason."""
    from kankan import boardsettings, login, settings_setup
    if not boardsettings.configured(project.cfg.agents, "impl"):
        found(Check("setting-cards", SKIPPED, messages.DOCTOR_NO_AGENTS))
    elif fix:
        reports = settings_setup.ensure(
            project, say=lambda report: found(Check("setting-cards", FIXED, report)))
        if not reports:
            found(Check("setting-cards", OK, messages.DOCTOR_SETTING_CARDS_OK))
        boardsettings.run_checks(project, checked=lambda name, status: found(_model_check(name, status)))
        # claude-model-checks T§4: the fresh outcomes reach the setting cards and the episode even without a dispatcher
        boardsettings.record_checks(project)
        boardsettings.drain_actions(project)
    else:
        for title in settings_setup.missing_titles(project):
            found(Check("setting-cards", MANUAL, messages.DOCTOR_SETTING_CARD_MISSING.format(title=title),
                        messages.DOCTOR_RUN_FIX))
        types = boardsettings.effective_types(project)
        _report(_check_lines({agent_type.name: boardsettings.check_status(project, agent_type)
                              for agent_type in types}), found)
    if boardsettings.configured(project.cfg.agents, "impl"):
        for line in boardsettings.effective_lines(project):
            found(Check("effective", OK, line))
    for name, ensure in (("instructions-card", settings_setup.ensure_instructions_card),
                         ("alerts-card", settings_setup.ensure_alerts_card),
                         ("global-commands-card", settings_setup.ensure_global_card)):
        report = ensure(project, write=fix)
        if report:
            found(Check(name, FIXED if fix else WARN, report, None if fix else messages.DOCTOR_RUN_FIX))
        else:
            found(Check(name, OK, messages.DOCTOR_CARD_OK))
    orphan = login.card_orphan(project)
    if orphan and fix:
        project.trello.archive_card(orphan)
        login.change(project.paths, lambda record: record.update(login_card=None))
        found(Check("login-card", FIXED, messages.DOCTOR_LOGIN_CARD_ARCHIVED))
    elif orphan:
        found(Check("login-card", WARN, messages.DOCTOR_LOGIN_CARD_ORPHAN, messages.DOCTOR_RUN_FIX))


def _model_check(name: str, status: str) -> Check:
    if status == "ok":
        return Check(f"model:{name}", OK, messages.DOCTOR_MODEL_OK)
    step = {"needed": messages.DOCTOR_RUN_FIX, "rejected": messages.DOCTOR_MODEL_STEP,
            "logged_out": messages.DOCTOR_MODEL_LOGIN}.get(status, messages.DOCTOR_MODEL_RETRY)
    return Check(f"model:{name}", WARN, messages.DOCTOR_MODEL_STATUS.format(
        status=messages.DOCTOR_MODEL_STATUSES.get(status, status)), step)


def _check_lines(statuses: Mapping[str, str]) -> List[Check]:
    return [_model_check(name, status) for name, status in sorted(statuses.items())]


def _control_cards_in_phases(project: Project, fix: bool, found: Found) -> None:
    """A control card found in a phase list (never dispatched there) is moved back to the bottom of `kankan`
    (workflow T§15.6)."""
    from kankan import controlcards
    from kankan.boardconfig import PHASES
    cfg = project.cfg
    phase_lists = {cfg.lists[key] for key in ("normalization", *PHASES) if cfg.lists.get(key)}
    snap = project.board.snapshot(LIVE)
    for branch, card_id in sorted(controlcards.load(project.paths)["cards"].items()):
        card = snap.cards.get(card_id)
        if card is None or card.closed or card.list_id not in phase_lists:
            continue
        if not fix:
            found(Check("control-card", WARN, messages.DOCTOR_CONTROL_CARD_IN_PHASE.format(branch=branch),
                        messages.DOCTOR_RUN_FIX))
            continue
        with project_lock(project.paths):
            project.trello.move_card(card_id, cfg.lists["kankan"], "bottom")
        project.log("control_card", branch=branch, what="moved back")
        found(Check("control-card", FIXED, messages.DOCTOR_CONTROL_CARD.format(branch=branch,
                                                                              what="moved back to kankan")))


def _refresh_model_catalogs(project: Project, found: Found) -> None:
    """Refresh each harness's model catalog before the setting cards are synchronized (doctor-model-refresh T§1): outside
    every lock, one check per refreshed harness; a failure for one harness never stops the others."""
    from kankan import model_catalog
    fallbacks = {"kankan-cache": messages.DOCTOR_CATALOG_FROM_CACHE, "file": messages.DOCTOR_CATALOG_FROM_FILE,
                 "defaults": messages.DOCTOR_CATALOG_FROM_DEFAULTS}
    for harness in adapters.adapter_types(project.main_checkout):
        name = f"catalog:{harness}"
        try:
            result = model_catalog.refresh_for_doctor(project.main_checkout, harness)
        except KankanError as err:
            found(Check(name, WARN, messages.DOCTOR_CATALOG_ERROR.format(harness=harness, error=err.message)))
            continue
        except (OSError, ValueError) as err:
            found(Check(name, WARN, messages.DOCTOR_CATALOG_ERROR.format(harness=harness, error=err)))
            continue
        if result is None:
            continue
        if result.source == "command":
            found(Check(name, OK, messages.DOCTOR_CATALOG_REFRESHED.format(harness=harness)))
        elif result.source == "none":
            found(Check(name, WARN, messages.DEVIN_CATALOG_UNREAD.format(harness=harness)))
        else:
            fallback = fallbacks[result.source].format(harness=harness)
            found(Check(name, WARN, messages.DOCTOR_CATALOG_FALLBACK.format(harness=harness, fallback=fallback)))
        _report(_named_catalog_checks(project.main_checkout, harness), found)


CATALOG_STALE_SECONDS = 48 * 3600  # devin-harness F§7: doctor warns after two days without a successful reading


def _named_catalog_checks(main_checkout: Path, harness: str) -> List[Check]:
    """devin-harness T§4, T§5: for a named catalog (Devin's), a warning when its last successful reading is older than
    two days, one per model the catalog lists but kankan cannot name, and one per Devin list entry whose model the
    catalog does not list. The models and entries of every harness of ``harness``'s program are reported here, since
    they share the catalog (agy-quota-groups T§3); an invalid one is left to the adapter checks."""
    from kankan import model_catalog
    known = adapters.adapter_types(main_checkout, installed_only=False)
    loaded: List[adapters.Adapter] = []
    for member in adapters.program_harnesses(harness):
        if member not in known:
            continue
        try:
            loaded.append(adapters.load_adapter(main_checkout, member))
        except KankanError:
            continue
    if not loaded or not adapters.named_catalog(loaded[0]):
        return []
    name = f"catalog:{harness}"
    checks: List[Check] = []
    age = model_catalog.catalog_age_seconds(harness)
    if age is not None and age > CATALOG_STALE_SECONDS:
        checks.append(Check(name, WARN, messages.DEVIN_CATALOG_STALE.format(
            harness=harness, age=f"{int(age // 86400)} days")))
    checks += [Check(name, WARN, messages.DEVIN_MODEL_SKIPPED.format(harness=harness, uid=uid, reason=reason))
               for adapter in loaded for uid, reason in adapter.catalog_skipped]
    checks += [Check(name, WARN, messages.DEVIN_NAME_UNLISTED.format(harness=harness, uid=uid))
               for adapter in loaded for uid in adapter.unlisted_names]
    return checks


def _catalog_overrides(main_checkout: Path) -> List[Check]:
    """One warning per harness whose model list a user or project file sets (doctor-model-refresh F§2); an invalid file
    is left to the adapter checks."""
    try:
        found = [(harness, adapters.models_override_source(main_checkout, harness))
                 for harness in adapters.adapter_types(main_checkout)]
    except (KankanError, ValueError):
        return []
    return [Check(f"catalog:{harness}", WARN, messages.DOCTOR_CATALOG_OVERRIDE.format(path=path, harness=harness))
            for harness, path in found if path is not None]


def online_checks(project: Project, fix: bool, found: Found) -> None:
    from kankan import controlcards, diag, init
    rest = messages.DOCTOR_SKIPPED_BOARD
    try:
        me = project.board.me(LIVE)
    except KankanError as err:
        found(Check("credentials", MANUAL, err.message, messages.DOCTOR_REAUTH))
        return
    found(Check("credentials", OK, messages.DOCTOR_CREDENTIALS_OK.format(user=me.get("username", "?"))))
    problems = init.account_warnings(project.trello, project.cfg)
    found(Check("account", MANUAL, problems[0], messages.DOCTOR_ACCOUNT_STEP) if problems
          else Check("account", OK, messages.DOCTOR_ACCOUNT_OK))
    snap = project.board.snapshot(LIVE)
    try:
        config.check_registry(project.cfg, snap.desc)
    except config.BoardVersionError as err:
        found(Check("board-version", MANUAL, err.message, messages.DOCTOR_VERSION_STEP.format(
            step="kankan migrate" if err.board_version < config.BOARD_VERSION else messages.DOCTOR_UPGRADE)))
        found(Check("board", SKIPPED, rest))
        return
    except KankanError as err:
        found(Check("binding", MANUAL, err.message, messages.DOCTOR_TAKEOVER_STEP))
        found(Check("board", SKIPPED, rest))
        return
    found(Check("binding", OK, messages.DOCTOR_BINDING_OK.format(version=config.BOARD_VERSION)))
    _repair_lists_and_labels(project, fix, found)
    if fix:
        _refresh_model_catalogs(project, found)
    _setting_cards(project, fix, found)
    if fix:
        for branch, what in controlcards.run(project, project.board.snapshot(LIVE)):
            found(Check("control-card", FIXED, messages.DOCTOR_CONTROL_CARD.format(branch=branch, what=what)))
    _control_cards_in_phases(project, fix, found)
    issues = diag.reconcile(project)
    found(Check("reconcile", WARN, messages.DOCTOR_RECONCILE.format(count=len(issues)),
                _reconcile_step(project)) if issues else Check("reconcile", OK, messages.DOCTOR_CONSISTENT))
    _obsolete_labels(project, fix, found)


def _obsolete_labels(project: Project, fix: bool, found: Found) -> None:
    """Delete (with ``fix``) or list the dynamic labels no unarchived card carries (obsolete-labels T§3, phase-labels
    T§4). Runs last, so that a failure hides no other finding; the labels deleted before one are reported."""
    from kankan import labels
    name = "obsolete-labels"
    obsolete = labels.obsolete_labels(project)

    def names(of: List[str]) -> str:
        return ", ".join(f"`{label}`" for label in of)

    if not obsolete:
        found(Check(name, OK, messages.DOCTOR_OBSOLETE_LABELS_NONE))
        return
    if not fix:
        found(Check(name, WARN, messages.DOCTOR_OBSOLETE_LABELS_FOUND.format(
            names=names([label.name for label in obsolete])), messages.DOCTOR_RUN_FIX))
        return
    deleted: List[str] = []
    try:
        with project_lock(project.paths):
            for label in obsolete:
                project.trello.delete_label(label.id)
                deleted.append(label.name)
                project.log("obsolete_label_deleted", label=label.name)
    finally:
        if deleted:
            found(Check(name, FIXED, messages.DOCTOR_OBSOLETE_LABELS_DELETED.format(names=names(deleted))))


def _reconcile_step(project: Project) -> str:
    """The step of the ``reconcile`` check (reconcile-fix T§5): start kankan first when its dispatcher is not running
    (``kankan start`` when the last ``kankan stop`` is still recorded, else ``kankan up``), since only a running
    kankan restarts its instances."""
    from kankan import login, stopall
    if login.dispatcher_alive(project.paths):
        return messages.DOCTOR_RECONCILE_STEP
    start = "kankan start" if stopall.load_record(project.paths) is not None else "kankan up"
    return messages.DOCTOR_RECONCILE_START_STEP.format(start=start)


# ---------------------------------------------------------------------- entry point

def _running_side(identity: Mapping[str, Any]) -> str:
    return messages.DOCTOR_RUNNING_SIDE.format(version=identity.get("version") or "?",
                                               package=identity.get("package") or "?", code=identity.get("code"))


def check_running_version(paths: Paths) -> Check:
    """The running dispatcher and launchers against the kankan running this check (doctor version T§2)."""
    from kankan import codecheck
    running = codecheck.running_identities(paths)
    if not running:
        return Check("running-version", SKIPPED, messages.DOCTOR_RUNNING_NONE)
    mine = build.identity()
    others: Dict[str, List[str]] = {}
    shown: Dict[str, Dict[str, Any]] = {}
    for name, identity in running:
        code = identity["code"]
        if code != mine["code"]:
            others.setdefault(code, []).append(name)
            shown.setdefault(code, identity)
    if not others:
        return Check("running-version", OK, messages.DOCTOR_RUNNING_OK.format(version=mine["version"]))
    groups = "; ".join(messages.DOCTOR_RUNNING_GROUP.format(side=_running_side(shown[code]), names=", ".join(names))
                       for code, names in others.items())
    return Check("running-version", MANUAL,
                 messages.DOCTOR_RUNNING_OTHER.format(mine=_running_side(mine), groups=groups),
                 messages.DOCTOR_RUNNING_STEP)


def project_checks(cwd: Path, fix: bool, online: bool, found: Found) -> None:
    from kankan.project import Project
    try:
        paths = config.discover(cwd)
    except KankanError:
        found(Check("project", SKIPPED, messages.DOCTOR_NOT_A_CLONE.format(cwd=cwd)))
        return
    if not config.config_path(paths).exists():
        found(Check("project", MANUAL, messages.DOCTOR_NOT_BOUND.format(repo=paths.repo), "kankan init <board-url>"))
        return
    try:
        project = Project.open(cwd)
    except config.BoardVersionError as err:
        # a clone configured by another version: reported, never repaired (operations F§3)
        step = "kankan migrate" if err.board_version < config.BOARD_VERSION else messages.DOCTOR_UPGRADE
        found(Check("board-version", MANUAL, err.message, messages.DOCTOR_VERSION_STEP.format(step=step)))
        return
    except KankanError as err:
        found(Check("project", MANUAL, err.message, messages.DOCTOR_CONFIG_STEP))
        return
    found(Check("project", OK, messages.DOCTOR_PROJECT.format(repo=paths.repo, board=project.cfg.board_short)))
    found(check_running_version(paths))
    _report(check_tune(project.main_checkout, fix), found)
    _report(check_properties(project.main_checkout, fix), found)
    _report(check_suite_warden(project, fix), found)
    found(check_hook(paths, fix))
    found(check_exclude(paths, fix))
    _report(check_branches(project, fix), found)
    found(check_autostart(project, fix))
    _report(check_state(project), found)
    _report(_catalog_overrides(project.main_checkout), found)
    if not online:
        found(Check("board", SKIPPED, messages.DOCTOR_OFFLINE))
        return
    try:
        online_checks(project, fix, found)
    except KankanError as err:
        if err.status == Status.NEEDS_ACTION and err.data and err.data.get("reason") == BOARD_TOO_MANY_LISTS:
            raise
        found(Check("board", MANUAL, err.message, messages.DOCTOR_BOARD_STEP))


def run(cwd: Optional[Path], *, fix: bool = True, online: bool = True, ask: Ask = _never,
        interactive: bool = False, found: Found = _ignore) -> List[Check]:
    """Every check of operations T§4: the machine's, then, inside a clone, the project's. ``found`` receives each
    finding as soon as it is made; the returned list holds the same findings in the same order."""
    main_checkout: Optional[Path] = None
    if cwd is not None:
        try:
            main_checkout = Paths.discover(cwd, raw={}).repo
        except KankanError:
            main_checkout = None
    checks: List[Check] = []

    def report(check: Check) -> None:
        checks.append(check)
        found(check)

    machine_checks(main_checkout, fix, ask, interactive, report)
    if cwd is not None:
        project_checks(Path(cwd), fix, online, report)
    return checks


def _line_start(check: Check) -> str:
    """The first two columns of a finding, up to where its text begins."""
    label = {OK: "ok", FIXED: "fixed", MANUAL: "MANUAL", WARN: "warn", SKIPPED: "skipped"}
    return f"  {label[check.status]:<8} {check.name:<22} "


def check_line(check: Check) -> str:
    """One finding's line of the report."""
    return f"{_line_start(check)}{check.detail}"


def finding_rows(check: Check) -> str:
    """One finding as shown to a person: rows of at most ``REPORT_WIDTH`` characters, without cutting words."""
    start = _line_start(check)
    rows = textwrap.fill((check.detail or "").lstrip(), width=REPORT_WIDTH, initial_indent=start,
                         subsequent_indent=" " * DETAIL_INDENT, break_long_words=False, break_on_hyphens=False)
    return rows or start.rstrip()


def closing_lines(checks: List[Check]) -> List[str]:
    """The "Manual steps:" and "Suggestions:" sections after the findings; empty when there is none."""
    lines: List[str] = []
    steps = [c for c in checks if c.status == MANUAL]
    if steps:
        lines.append(messages.DOCTOR_MANUAL_STEPS)
        lines += [f"  {i}. {c.action}" for i, c in enumerate(steps, 1)]
    warns = [c for c in checks if c.status == WARN and c.action]
    if warns:
        lines.append(messages.DOCTOR_SUGGESTIONS)
        lines += [f"  - {c.action}" for c in warns]
    return lines


def report_text(checks: List[Check]) -> str:
    return "\n".join([check_line(c) for c in checks] + closing_lines(checks))


def checks_data(checks: List[Check]) -> List[Dict[str, Any]]:
    return [asdict(check) for check in checks]


__all__ = ["Check", "Found", "check_line", "checks_data", "closing_lines", "finding_rows", "older_caches", "report_text",
           "run"]
