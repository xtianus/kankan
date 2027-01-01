"""tmux session names, the hidden prefix and finding a project's sessions (agents technical §4.3).

The agents' sessions are ``<prefix><project>-<instance>`` (``kk-`` by default), so that users and tools tell them from
kankan's own sessions. Every other session that runs an agent hides behind the **hidden prefix**, the prefix with an
``x`` before its final ``-`` (``kk-`` gives ``kkx-``), so a hidden name never starts with the prefix. The tmux calls are
those of ``kankan.tmux``."""

from __future__ import annotations

import re
import secrets
from pathlib import Path
from typing import TYPE_CHECKING, List, Union

from kankan.errors import KankanError, Status
from kankan.tmux import Tmux, sanitize
from kankan import messages
from kankan.instances import parse_name

if TYPE_CHECKING:
    from kankan.project import Project
    from kankan.tune import Settings

REPO_OPTION = "@kankan_repo"  # set on every session kankan creates: the clone's path (agents T§4.3 "Finding sessions")
# operations technical §2.5: letters, digits or `_`, then `-`; the setting itself is checked by ``tune``
_PREFIX_RE = re.compile(r"^[A-Za-z0-9_]+-\Z")


def sanitize_project(name: str) -> str:
    """The project name as it appears in session names: characters other than letters, digits, ``_`` and ``-``
    become ``_``."""
    return sanitize(name)


def hidden_prefix(prefix: str) -> str:
    """The prefix with ``x`` before its final ``-`` (``kk-`` gives ``kkx-``): it never starts with ``prefix``.
    ``config_error`` when ``prefix`` is not a valid ``session_prefix``."""
    if not isinstance(prefix, str) or not _PREFIX_RE.match(prefix):
        raise KankanError(Status.CONFIG_ERROR, messages.SESSION_PREFIX_INVALID.format(prefix=prefix))
    return prefix[:-1] + "x-"


def session_name(settings: Settings, project: str, instance: str, starting: bool = False) -> str:
    """The session of an agent instance, ``<prefix><project>-<instance>``; with ``starting`` the name it has until its
    launcher renames it, ``<hidden><project>-<instance>-starting-<6 hex>`` (hidden, so that an agent not yet started
    under its name is not taken for an instance's). ``project`` is the project name (``Paths.project``)."""
    parse_name(instance)
    prefix = settings.get("session_prefix")
    if starting:
        return f"{hidden_prefix(prefix)}{sanitize_project(project)}-{instance}-starting-{secrets.token_hex(3)}"
    return f"{prefix}{sanitize_project(project)}-{instance}"


def dispatcher_session(project: str) -> str:
    """The dispatcher's session, ``kankan-<project>``: its pane runs no agent."""
    return f"kankan-{sanitize_project(project)}"


def _hidden_session(settings: Settings, project: str, what: str) -> str:
    return f"{hidden_prefix(settings.get('session_prefix'))}{sanitize_project(project)}-{what}"


def login_session(settings: Settings, project: str, harness: str) -> str:
    """The session of a login attempt of ``harness``."""
    return _hidden_session(settings, project, f"login-{sanitize(harness)}")


def probe_session(settings: Settings, project: str, harness: str) -> str:
    """The session of a login probe of ``harness``, which runs a real agent."""
    return _hidden_session(settings, project, f"probe-{sanitize(harness)}")


def resolve_session(settings: Settings, project: str, short: str) -> str:
    """The session of ``kankan resolve`` for the card ``short``."""
    return _hidden_session(settings, project, f"resolve-{sanitize(short)}")


def project_sessions(tmux: Tmux, repo: Union[str, Path]) -> List[str]:
    """The sessions of the clone ``repo``: those whose ``@kankan_repo`` is its path, found by the option and never by
    name (a prefix change, or a project of the same name, loses or adds none)."""
    return sorted(name for name, owner in tmux.sessions_with_option(REPO_OPTION).items() if owner == str(repo))


def instance_session_targets(project: Project, tmux: Tmux, instance: str, recorded: str) -> List[str]:
    """The owned instance's visible and exact hidden startup sessions, pinned by tmux session ID."""
    project_name = project.paths.project
    names = {session_name(project.settings, project_name, instance), recorded}
    suffix = f"{sanitize_project(project_name)}-{instance}-starting-"
    startup = re.compile(r"[A-Za-z0-9_]+x-" + re.escape(suffix) + r"[0-9a-f]{6}\Z")
    return [target for name, (target, owner) in tmux.session_targets_with_option(REPO_OPTION).items()
            if owner == str(project.paths.repo) and (name in names or startup.fullmatch(name))]


def check_name_free(tmux: Tmux, name: str, repo: Union[str, Path]) -> None:
    """``config_error`` when a session named ``name`` exists and belongs to another clone or to nobody (it has no
    ``@kankan_repo``): the message names the session and its owner and suggests the ``project_name`` setting. A session
    of the clone ``repo`` itself is not a collision. A launcher calls it before it renames its starting session."""
    if not tmux.has_session(name):
        return
    owner = tmux.get_option(name, REPO_OPTION)
    if owner == str(repo):
        return
    who = messages.SESSION_OWNER_CLONE.format(path=owner) if owner else messages.SESSION_OWNER_NOBODY
    raise KankanError(Status.CONFIG_ERROR, messages.SESSION_NAME_TAKEN.format(session=name, owner=who))
