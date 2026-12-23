"""An instance's launcher running a different kankan than the installed one, reported on the instance's card (agents
technical §11). Two detectors share ``report``: an agent command
refused for running different code than its launcher, and a launcher finding that the package on disk changed since
it started (``step``, every poll interval).

``running_identities`` reads the identities recorded by the running dispatcher and launchers, which ``kankan doctor``
compares with its own (doctor version T§1)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Tuple

from kankan import build, clock, procutil
from kankan.boardreader import LIVE
from kankan.config import Paths, file_lock, read_json
from kankan.errors import KankanError
from kankan import cards, instances, labels, messages, notify
from kankan.instancestate import InstanceState, Store, instances_dir, load_state, update_state

if TYPE_CHECKING:
    from kankan.launcher import Launcher
    from kankan.project import Project

CAUSE = "code"


def installed_identity() -> Optional[Dict[str, str]]:
    """The identity of the kankan installed at ``build.PACKAGE`` as it is on disk now; None while it cannot be read
    (an upgrade replacing the files)."""
    try:
        version = (build.PACKAGE / "VERSION").read_text(encoding="ascii").strip()
        return {"code": build.disk_code_id(), "version": version, "package": str(build.PACKAGE)}
    except OSError:
        return None


def _running_identity(path: Path, main: str, boot: str) -> Optional[Dict[str, Any]]:
    """The identity in the process record at ``path`` whose ``main`` process is alive since this boot, else None."""
    try:
        data = read_json(path, None)
    except (OSError, ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("boot_id") != boot:
        return None
    entry, identity = data.get(main), data.get("identity")
    if not isinstance(entry, dict) or not isinstance(identity, dict):
        return None
    pid, start, code = entry.get("pid"), entry.get("start"), identity.get("code")
    # `type` rather than `isinstance`: a bool is no pid; the range keeps the /proc path valid
    if type(pid) is not int or not 0 < pid < 2 ** 31 or type(start) is not int:
        return None
    if not isinstance(code, str) or not code or not procutil.alive(pid, start):
        return None
    return identity


def running_identities(paths: Paths) -> List[Tuple[str, Dict[str, Any]]]:
    """``(name, identity)`` of each running process of the project: the dispatcher first, then the instances by name.
    Takes no lock and creates no file (doctor version T§1)."""
    boot = procutil.boot_id()
    records = [("dispatcher", paths.kankan_dir / "dispatcher.proc.json", "dispatcher")]
    suffix = ".proc.json"
    found = {path.name[:-len(suffix)]: path for path in instances_dir(paths).glob(f"*{suffix}")}
    records += [(name, found[name], "launcher") for name in sorted(found) if instances.NAME_RE.match(name)]
    running = []
    for name, path, main in records:
        identity = _running_identity(path, main, boot)
        if identity is not None:
            running.append((name, identity))
    return running


def _side(info: Dict[str, Any], other: Dict[str, Any]) -> str:
    version = str(info.get("version") or "?")
    return f"{version} (code {info.get('code')})" if version == other.get("version") else version


def _key(launcher: Dict[str, Any], installed: Dict[str, Any]) -> str:
    return f"{launcher.get('code')}:{installed.get('code')}"


def reported(state: InstanceState, card_id: str, error_label: str, launcher: Dict[str, Any],
             installed: Dict[str, Any]) -> bool:
    entry = state.label_causes.get(card_id, {}).get(error_label) or {}
    return entry.get("cause") == CAUSE and entry.get("codes") == _key(launcher, installed)


def report(project: Project, instance: str, launcher: Dict[str, Any], installed: Dict[str, Any]) -> bool:
    """Report a mismatch once per pair of identities and card: `Error` (cause ``code``) and one comment. False when
    a Trello failure leaves it unreported."""
    try:
        lock = instances_dir(project.paths) / f"{instance}.code-mismatch.lock"
        with file_lock(lock, timeout=1, what="code mismatch lock"):
            _report_locked(project, instance, launcher, installed)
    except KankanError as err:
        project.log("code_mismatch_report_failed", instance=instance, error=err.message)
        return False
    return True


def _report_locked(project: Project, instance: str, launcher: Dict[str, Any], installed: Dict[str, Any]) -> None:
    versions = {"launcher": launcher.get("version"), "installed": installed.get("version")}
    state = load_state(project.paths, instance)
    card_id = (state.task or {}).get("card")
    if not card_id:
        project.log("code_mismatch", instance=instance, card=None, **versions)
        return
    error = project.cfg.labels["error"]
    if reported(state, card_id, error, launcher, installed):
        return
    key = _key(launcher, installed)
    op_id = f"code-mismatch-{instance}-{key.replace(':', '-')}"
    text = messages.CODE_MISMATCH_CARD.format(instance=instance, launcher=_side(launcher, installed),
                                              installed=_side(installed, launcher))
    card = project.board.card(card_id, LIVE)
    if card is None:
        project.log("code_mismatch", instance=instance, card=card_id, **versions)
        return
    if error not in card.label_ids:
        labels.set_label(project, card_id, error, CAUSE, Store(project.paths, instance),
                         attribution=cards.error_attribution(project, text, instance=instance, task=state.task))
    project.trello.comment_once(card_id, f"{text} {notify.mention(project, card_id)}".rstrip(), op_id)

    def record(current: InstanceState) -> None:
        entry = current.label_causes.get(card_id, {}).get(error)
        if entry is not None and entry.get("cause") == CAUSE:
            entry["codes"] = key
    update_state(project.paths, instance, record)
    project.log("code_mismatch_reported", instance=instance, card=card_id, **versions)


def clear(project: Project, instance: str) -> None:
    """Remove the `Error` this instance set for a mismatch: called by a launcher whose agent started."""
    state = load_state(project.paths, instance)
    for card_id, causes in list(state.label_causes.items()):
        if (causes.get(project.cfg.labels["error"]) or {}).get("cause") == CAUSE:
            try:
                labels.clear_label(project, card_id, project.cfg.labels["error"], CAUSE,
                                   Store(project.paths, instance))
            except KankanError as err:
                project.log("label_failed", error=err.message)


def step(launcher: Launcher) -> None:
    """The launcher's check (agents T§11): at most every ``poll_seconds``, its identity against the installed one; a
    difference is logged once and reported on the held card once per pair and card. Never ends the launcher."""
    now = clock.monotonic()
    if now < launcher.next_code_check or launcher.lease is None:
        return
    launcher.next_code_check = now + launcher.setting("poll_seconds")
    try:
        installed = installed_identity()
        if installed is None or installed["code"] == launcher.code_identity["code"]:
            return
        card = (launcher.task or {}).get("card") or ""
        done = launcher.code_reported
        if (installed["code"], card) in done:
            return
        launcher.log("code_mismatch", card=card or None, launcher=launcher.code_identity.get("version"),
                     installed=installed["version"])
        if not card or report(launcher.project, launcher.instance, launcher.code_identity, installed):
            done.add((installed["code"], card))
    except Exception as err:  # noqa: BLE001 - old code meeting new files must never end the agent's launcher
        launcher.log("code_check_failed", error=repr(err)[:300])
