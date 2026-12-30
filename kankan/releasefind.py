"""The agent that looks for the project's test command (``kankan release --find-test-command``, release T§7). It works
outside the board, in the release folder at the tip of the integration branch, and what it answers is only a proposal:
nothing runs a command before the user has seen and accepted it."""

from __future__ import annotations

import json
import os
import shlex
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from kankan import boardsettings, gitutil, inspector, integrate, messages, release, teamreview, tune, worktrees
from kankan.adapters import expand, load_adapter, partner_failure
from kankan.errors import KankanError, Status
from kankan.model_catalog import AgentType
from kankan.project import Project

if TYPE_CHECKING:
    from kankan.init import Asker

SECONDS = 600
OUTPUT_TAIL = 64_000  # the 4,000 characters of a test tail could cut the answer
MAXIMUM = 1000  # characters of a command
WHERE_CHARS = 500
PROMPT_NAME = "kankan-release-prompt.md"
NONE = "-"


@dataclass(frozen=True)
class Answer:
    """What the agent proposed; ``test_command`` None: it found no full suite."""
    test_command: Optional[str]
    prepare_command: Optional[str]
    where: str


def valid_command(text: str) -> Optional[str]:
    """``text`` stripped when it can be a command (one line without control characters, at most ``MAXIMUM``
    characters), else None. Invisible format characters are refused too: they can make a command read as another."""
    text = text.strip()
    if not text or len(text) > MAXIMUM or any(unicodedata.category(c) in ("Cc", "Cf", "Cs", "Zl", "Zp") for c in text):
        return None
    return text


def parse(output: str) -> Optional[Answer]:
    """The last JSON object of ``output`` that has the key ``test_command``; None when there is none or it holds a
    command that cannot be one."""
    decoder = json.JSONDecoder()
    found: Optional[dict[str, Any]] = None
    start = output.find("{")
    while start >= 0:
        try:
            value, _ = decoder.raw_decode(output, start)
        except (ValueError, RecursionError):
            value = None
        if isinstance(value, dict) and "test_command" in value:
            found = value
        start = output.find("{", start + 1)
    if found is None:
        return None
    commands: list[Optional[str]] = []
    for key in ("test_command", "prepare_command"):
        raw = found.get(key)
        command = valid_command(raw) if isinstance(raw, str) else None
        if raw is not None and command is None:
            return None
        commands.append(command)
    where = found.get("where")
    return Answer(commands[0], commands[1], where if isinstance(where, str) else "")


def command_line(project: Project, agent_type: AgentType, prompt_file: Path) -> str:
    """Write the prompt to ``prompt_file`` and return the command line that asks ``agent_type`` for the answer."""
    fd = os.open(prompt_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        os.fchmod(handle.fileno(), 0o600)
        handle.write(messages.RELEASE_FIND_PROMPT)
    adapter = load_adapter(project.main_checkout, agent_type.harness)
    argv = expand(adapter.teamreview, model=agent_type.model, effort=agent_type.effort)
    return shlex.join(teamreview.with_prompt(argv, prompt_file, harness=agent_type.harness))


def _choose(project: Project) -> AgentType:
    """The first type of ``Analysis``, by name, that can be asked now."""
    facts = teamreview.facts(project, "analysis", True, reserve=False)  # asked for at the terminal (usage-reserve T§7)
    reasons = []
    for agent_type in sorted(boardsettings.phase_types(project, "analysis"), key=lambda found: found.name):
        reason = teamreview.unavailable(project, agent_type, facts)
        if reason is None:
            return agent_type
        reasons.append(reason)
    raise release.refusal("no_agent", messages.RELEASE_FIND_NO_AGENT.format(
        reasons="; ".join(reasons) or messages.RELEASE_FIND_NO_TYPES))


def _ask_agent(project: Project, agent_type: AgentType, say: release.Say) -> Answer:
    """The agent's answer, with a test command: every other outcome raises. The release folder is left as it was."""
    repo, branch = project.paths.repo, project.cfg.integration_branch
    tip = gitutil.rev(repo, f"refs/heads/{branch}")
    if tip is None:
        raise KankanError(Status.CONFIG_ERROR, messages.RELEASE_NO_BRANCH.format(branch=branch))
    folder = release.folder(project, tip)
    prompt_file = worktrees.git_dir(folder) / PROMPT_NAME
    say(messages.RELEASE_FIND_RUNNING.format(type=agent_type.name, folder=folder, minutes=SECONDS // 60))
    try:
        ok, timed_out, code, output = integrate.run_command(
            command_line(project, agent_type, prompt_file), folder, SECONDS, OUTPUT_TAIL)
    finally:
        prompt_file.unlink(missing_ok=True)
        release.folder(project, tip)  # also a branch the agent checked out there is left, not only its changes
    if timed_out:
        raise release.refusal("timeout", messages.RELEASE_FIND_TIMEOUT.format(
            type=agent_type.name, minutes=SECONDS // 60))
    answer = parse(output)
    if not ok and answer is None:
        error = partner_failure(load_adapter(project.main_checkout, agent_type.harness), output) \
            or messages.RELEASE_EXIT_CODE.format(code=code)
        raise release.refusal("agent_failed", messages.RELEASE_FIND_FAILED.format(type=agent_type.name, error=error))
    if answer is None:
        raise release.refusal("invalid_answer", messages.RELEASE_FIND_INVALID.format(type=agent_type.name))
    if answer.test_command is None:
        raise release.refusal("not_found", messages.RELEASE_FIND_NOTHING.format(type=agent_type.name))
    return answer


def _edit(ask: Asker, say: release.Say, question: str, current: str) -> Optional[str]:
    """The command the user wants, ``current`` by default, ``-`` for none. EOFError when the input ends."""
    while True:
        answer = ask.prompt(question.format(current=current)).strip() or current
        if answer == NONE:
            return None
        command = valid_command(answer)
        if command is not None:
            return command
        say(messages.RELEASE_FIND_BAD_COMMAND.format(maximum=MAXIMUM))


def _accept(project: Project, ask: Asker, say: release.Say, answer: Answer) -> Optional[tuple[str, Optional[str]]]:
    """The commands the user accepts, saved for this clone; None when the user declines."""
    try:
        test = _edit(ask, say, messages.RELEASE_FIND_ASK_TEST, str(answer.test_command))
        if test is None:
            return None
        prepare = _edit(ask, say, messages.RELEASE_FIND_ASK_PREPARE, answer.prepare_command or NONE)
    except EOFError:
        return None
    if not ask.yes(messages.RELEASE_FIND_ASK_SAVE, False):
        return None
    local = project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE
    tune.write_value(local, "test_command", test)
    if prepare is not None or project.settings.get("release_prepare_command"):
        tune.write_value(local, "release_prepare_command", prepare or "")
    return test, prepare


def _find(project: Project, ask: Asker, say: release.Say) -> tuple[dict[str, Any], str]:
    agent_type = _choose(project)
    answer = _ask_agent(project, agent_type, say)
    where = " ".join(inspector.redact_values(answer.where, inspector.known_secrets(project)).split())[:WHERE_CHARS]
    proposal = "\n".join([messages.RELEASE_FIND_PROPOSAL.format(
        type=agent_type.name, test=answer.test_command, where=where or messages.RELEASE_FIND_NO_PREPARE,
        prepare=f"`{answer.prepare_command}`" if answer.prepare_command else messages.RELEASE_FIND_NO_PREPARE),
        messages.RELEASE_FIND_WARNINGS])
    data: dict[str, Any] = {"test_command": answer.test_command, "prepare_command": answer.prepare_command,
                            "where": where, "agent_type": agent_type.name, "saved": False}
    if not ask.interactive:
        return data, f"{proposal}\n{messages.RELEASE_FIND_NOT_SAVED}"
    say(proposal)
    accepted = _accept(project, ask, say, answer)
    if accepted is None:
        return data, messages.RELEASE_FIND_DECLINED
    data.update(test_command=accepted[0], prepare_command=accepted[1], saved=True)
    return data, messages.RELEASE_FIND_SAVED


def run(project: Project, ask: Asker, say: release.Say) -> tuple[dict[str, Any], str]:
    """``kankan release --find-test-command``: the data and the text of the proposal, accepted or not; ``needs_action``
    when there is none."""
    current = str(project.settings.get("test_command") or "").strip()
    if current:
        prepare = str(project.settings.get("release_prepare_command") or "").strip()
        return ({"test_command": current, "prepare_command": prepare or None, "where": None, "agent_type": None,
                 "saved": False}, messages.RELEASE_FIND_SET.format(command=current))
    with release.lock(project):
        try:
            return _find(project, ask, say)
        except KeyboardInterrupt:
            # no command was set at the start, so one in the local file means the saving had begun
            began = tune.file_value(project.main_checkout / tune.TUNE_DIR / tune.LOCAL_FILE, "test_command")
            text = messages.RELEASE_FIND_INTERRUPTED_LATE if began else messages.RELEASE_FIND_INTERRUPTED
            raise release.refusal("interrupted", text) from None
