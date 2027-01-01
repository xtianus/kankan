"""The team review loop of an implementation (teamreview-loop T§3–§6): the rounds a card may have, who is asked in each,
the record of the requests, and the deletion of the teammates' conversations.

A loop belongs to one task and lives in ``<gcd>/kankan/partners/<instance>/<task_id>/teamreview/``: ``loop.json`` (the
rounds and the conversations) and one numbered folder per request (``prompt.md``; ``started`` once it ran or was
withdrawn, with ``withdrawn`` inside it when kankan withdrew it; ``output.log``, ``report.md``, ``export.json`` and
``exit`` once it ran; ``request.md``, the request of every new look, in one folder of round 1). ``loop.json`` is written
under the instance's partner lock."""

from __future__ import annotations

import os
import re
import shutil
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from kankan import costs, messages, partners, procutil, tokenusage
from kankan.adapters import Adapter, expand, program, template_program
from kankan.config_io import atomic_write_json, read_json
from kankan.errors import KankanError, Status

if TYPE_CHECKING:
    from kankan.agentcmds import AgentContext
    from kankan.cards import Record
    from kankan.config import Paths
    from kankan.model_catalog import AgentType

MAX_ROUNDS = 3
FOLDER = "teamreview"
DIR_VAR = "KANKAN_TEAMREVIEW_DIR"  # set by the wrapper: the request's folder, which marks the teammate's processes
WRAPPER = Path(__file__).resolve().parent / "scripts" / "teamreview-keep.sh"


def returns(record: Record) -> int:
    """How many times the card came back to `Implementation` from a review or a test failure. The ``max`` covers records
    older than ``test_failure_seq``."""
    return record.review_seq + max(record.test_failure_seq, record.test_failures)


def max_rounds(record: Record) -> int:
    return 1 if returns(record) > 0 else MAX_ROUNDS


# ---------------------------------------------------------------------- the options of the command (T§3)

@dataclass(frozen=True)
class Options:
    """A checked call of the command that belongs to the loop."""
    round: int
    max_rounds: int
    returns: int
    checks: dict[int, Path]  # conversation -> its request


def options(record: Record, task_folder: Path, round_number: Optional[int], prompt: Optional[Path],
            fixes: Optional[Path], checks: Sequence[str]) -> Optional[Options]:
    """The options checked against the card and the rounds recorded; None for a round 1 without a request, which only
    lists the commands and records nothing."""
    number = 1 if round_number is None else round_number
    rounds = max_rounds(record)
    if number > rounds:
        raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_LIMIT.format(round=number, rounds=rounds))
    recorded = _load(task_folder / FOLDER)["rounds"]
    if not 1 <= number <= len(recorded) + 1:
        raise _usage(messages.TEAMREVIEW_ROUND_ORDER.format(round=number, next=min(len(recorded) + 1, rounds)))
    if prompt is not None and number > 1:
        raise _usage(messages.TEAMREVIEW_FILE_ROUND)
    if checks and number == 1:
        raise _usage(messages.TEAMREVIEW_CHECK_ROUND)
    if fixes is not None and (rounds > 1 or prompt is None):
        raise _usage(messages.TEAMREVIEW_FIXES_USAGE)
    if number == 1 and prompt is None:
        return None
    asked = {request["conversation"] for request in recorded[number - 2]["requests"]} if number > 1 else set()
    wanted: dict[int, Path] = {}
    for value in checks:
        name, separator, path = value.partition("=")
        if not separator or not path or not re.fullmatch("[0-9]{1,9}", name):
            raise _usage(messages.TEAMREVIEW_CHECK_USAGE.format(value=value))
        conversation = int(name)
        if conversation not in asked:
            raise _usage(messages.TEAMREVIEW_CHECK_UNKNOWN.format(conversation=conversation, round=number - 1))
        if conversation in wanted:
            raise _usage(messages.TEAMREVIEW_CHECK_TWICE.format(conversation=conversation))
        wanted[conversation] = Path(path)
    return Options(number, rounds, returns(record), wanted)


def _usage(text: str) -> KankanError:
    return KankanError(Status.USAGE_ERROR, text)


# ---------------------------------------------------------------------- the record (T§4)

def _load(folder: Path) -> dict[str, Any]:
    try:
        data = read_json(folder / "loop.json", None)
    except (ValueError, NotADirectoryError):
        data = None
    return data if isinstance(data, dict) else {"rounds": [], "conversations": []}


def _numbered(folder: Path) -> list[Path]:
    """The request folders, also those of a dropped round or of an interrupted command."""
    try:
        return [entry for entry in folder.iterdir() if entry.name.isdigit()]
    except (FileNotFoundError, NotADirectoryError):
        return []


def _answered(folder: Path, request: Mapping[str, Any]) -> bool:
    """Whether the request gave an answer: the wrapper records 0 only for a successful command with one."""
    try:
        return (folder / str(request["folder"]) / "exit").read_text(encoding="ascii").strip() == "0"
    except (OSError, ValueError):
        return False


def _claim(directory: Path) -> bool:
    """Withdraw a request, so that the wrapper refuses to run it; False when it ran already or was withdrawn."""
    try:
        (directory / "started").mkdir(mode=0o700)
    except FileExistsError:
        return False
    (directory / "started" / "withdrawn").mkdir(mode=0o700)  # the wrapper creates only ``started``
    return True


def withdraw(paths: Paths, instance: str, task_folder: Path) -> None:
    """Withdraw every request of the loop and end the teammates still running, before the snapshot they were issued for
    is replaced."""
    with partners.partner_lock(paths, instance):
        try:
            survivors = _withdraw_all(_numbered(task_folder / FOLDER))
        except OSError as err:
            raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_RECORD_FAILED.format(error=err)) from err
    if survivors:
        raise KankanError(Status.NEEDS_ACTION, messages.TEAMREVIEW_STILL_RUNNING.format(
            pids=", ".join(map(str, survivors))))


def _withdraw_all(requests: Sequence[Path]) -> list[int]:
    """Returns the teammates' processes that survive."""
    for directory in requests:  # before looking for the teammates: one that starts later is refused by the wrapper
        _claim(directory)
    return [pid for directory in requests for pid in _end_teammate(directory)]


def _find_session(folder: Path, conversation: dict[str, Any]) -> Optional[str]:
    """The conversation's session: the one kankan generated, or the one its first request reported, which is then
    recorded in ``conversation``. Never the caller's own. An ``OSError`` means that it could not be read."""
    session = conversation["session"]
    if session is None and conversation["kept"]:
        directory = folder / str(conversation["folder"])
        try:
            export = read_json(directory / "export.json", None)
        except (FileNotFoundError, NotADirectoryError, IsADirectoryError, ValueError):
            export = None
        if isinstance(export, dict):
            session = export.get("session_id")
        elif conversation["harness"] == "codex":
            session = partners.extract_codex_thread_id(directory / "output.log", strict=True)
        elif program(conversation["harness"]) == "agy":
            from kankan import agy_stream
            session = agy_stream.extract_conversation_id(directory / "output.log", strict=True)
    if not partners.owned_session(conversation, session):
        return None
    conversation["session"] = session
    return str(session)


# ---------------------------------------------------------------------- who is asked (T§3)

@dataclass
class Candidates:
    """The teammates selected on the board: those that can be asked, in the order of the selection, with the adapters
    of their harnesses, and why each of the others cannot."""
    available: list[AgentType] = field(default_factory=list)
    adapters: dict[str, Adapter] = field(default_factory=dict)
    selected: dict[str, AgentType] = field(default_factory=dict)
    reasons: dict[str, str] = field(default_factory=dict)

    @property
    def notes(self) -> list[str]:
        return list(self.reasons.values())


@dataclass(frozen=True)
class Request:
    agent_type: AgentType
    role: str  # ``new``, ``check`` or ``fixes``
    conversation: int
    argv: list[str]


@dataclass
class Round:
    requests: list[Request] = field(default_factory=list)
    not_continued: list[dict[str, Any]] = field(default_factory=list)


def _why_not_continued(folder: Path, conversation: dict[str, Any], last: Mapping[str, Any], candidates: Candidates
                       ) -> Optional[str]:
    name, harness = conversation["type"], conversation["harness"]
    agent_type = candidates.selected.get(name)
    if agent_type is None or (agent_type.harness, agent_type.model, agent_type.effort) != (
            harness, conversation["model"], conversation["effort"]):
        return messages.TEAMREVIEW_NOT_SELECTED
    if name in candidates.reasons:
        return candidates.reasons[name]
    template = candidates.adapters[harness].teamreview_continue
    if not template:
        return messages.TEAMREVIEW_NOT_CONTINUABLE.format(harness=harness)
    if template_program(template, model=agent_type.model, effort=agent_type.effort) is None:
        return messages.TEAMREVIEW_NOT_INSTALLED.format(harness=harness)
    if not _answered(folder, last):
        return messages.TEAMREVIEW_NOT_ANSWERED
    try:
        lost = conversation["session_deleted"] or _find_session(folder, conversation) is None
    except OSError:
        lost = True
    if lost:
        return messages.TEAMREVIEW_NOT_KEPT
    if conversation["discarded"]:
        return messages.TEAMREVIEW_DISCARDED
    return None


def _new_look(folder: Path, data: Mapping[str, Any], earlier: Sequence[Mapping[str, Any]],
              available: Sequence[AgentType]) -> AgentType:
    """Who takes the new look of a round after the first: a teammate that answered its last request before one that did
    not, then the one with fewer new looks after round 1, then the order of the selection."""
    types = {entry["number"]: entry["type"] for entry in data["conversations"]}

    def rank(item: tuple[int, AgentType]) -> tuple[bool, int, int]:
        position, agent_type = item
        last: Optional[Mapping[str, Any]] = None
        looks = 0
        for number, entry in enumerate(earlier, 1):
            for request in entry["requests"]:
                if types[request["conversation"]] == agent_type.name:
                    last = request
                    looks += number > 1 and request["role"] == "new"
        return last is not None and not _answered(folder, last), looks, position
    return min(enumerate(available), key=rank)[1]


# ---------------------------------------------------------------------- recording a round (T§5)

def _write_private(path: Path, *parts: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.writelines(parts)


def _store_env(conversation: Mapping[str, Any]) -> list[str]:
    """The start of a command that uses the recorded session store whatever the environment it runs in. The variable is
    removed when it was not set: naming the default folder is not the same for Claude Code, which then looks for its
    settings file elsewhere."""
    if conversation["session_store"] is None:
        return []
    if program(conversation["harness"]) == "agy":
        return ["env", f"HOME={Path(conversation['session_store']).parent.parent}"]
    variable = partners.SESSION_STORES[conversation["harness"]][0]
    if conversation["store_set"]:
        return ["env", f"{variable}={conversation['session_store']}"]
    return ["env", "-u", variable]


class _Writer:
    """The new requests of a round: their folders, and their entries in ``data``, which the caller publishes."""

    def __init__(self, folder: Path, data: dict[str, Any], candidates: Candidates, snapshot: Path,
                 preambles: Mapping[str, bytes], card: str, short: str) -> None:
        self.folder, self.data, self.candidates = folder, data, candidates
        self.snapshot, self.preambles = snapshot, preambles
        self.card, self.short = card, short
        self.conversations: list[dict[str, Any]] = []  # those begun in this round
        self.created: list[Path] = []
        self.entries: list[dict[str, Any]] = []
        self.round = Round()

    def add(self, agent_type: AgentType, role: str, prompt: bytes,
            conversation: Optional[dict[str, Any]] = None) -> None:
        adapter = self.candidates.adapters[agent_type.harness]
        number = 1 + max((int(entry.name) for entry in _numbered(self.folder)), default=0)
        directory = self.folder / str(number)
        directory.mkdir(mode=0o700)
        self.created.append(directory)
        mark = b""
        if conversation is None:
            template = adapter.teamreview_keep or adapter.teamreview
            conversation = self._conversation(agent_type, adapter, number)
            if program(agent_type.harness) in ("devin", "agy") and conversation["session"] is None:
                # card-cost T§5.1: at the end, so that the cached start of the prompt stays the same
                conversation["prompt_id"] = str(directory)
                mark = ("\n\n" + messages.TEAMREVIEW_PROMPT_ID.format(folder=directory) + "\n").encode("utf-8")
        else:
            template = adapter.teamreview_continue
        _write_private(directory / "prompt.md", self.preambles[role], prompt, mark)
        session = str(conversation["session"] or "")
        command = expand(template, model=agent_type.model, effort=agent_type.effort, session=session,
                         partner_session=session, report=str(directory / "report.md"),
                         export=str(directory / "export.json"))
        answer = "report.md" if partners.has_placeholder(template, "report") else "output.log"
        from kankan import agy_stream
        if program(agent_type.harness) == "agy" and agy_stream.is_agy_stream(command):
            import sys
            command = [sys.executable, "-m", "kankan.agy_stream", "--report", str(directory / "report.md"), "--", *command]
            answer = "report.md"
        self.entries.append({"conversation": conversation["number"], "role": role, "folder": number})
        self.round.requests.append(Request(agent_type, role, conversation["number"], [
            "bash", str(WRAPPER), str(directory), answer, "--", *_store_env(conversation), *command]))

    def _conversation(self, agent_type: AgentType, adapter: Adapter, folder: int) -> dict[str, Any]:
        keep = adapter.teamreview_keep
        store = partners.resolve_store(agent_type.harness, os.environ, str(self.snapshot)) if keep else None
        if keep and program(agent_type.harness) == "agy":
            store = tokenusage.store("agy", os.environ, str(self.snapshot))
        entry = {
            "number": 1 + max((c["number"] for c in self.data["conversations"]), default=0), "folder": folder,
            "type": agent_type.name, "harness": agent_type.harness, "model": agent_type.model,
            "effort": agent_type.effort, "worktree": str(self.snapshot), "kept": bool(keep),
            "session": str(uuid.uuid4()) if partners.has_placeholder(keep, "partner_session") else None,
            "lead_session": os.environ.get(adapter.session_env) if adapter.session_env else None,
            "session_store": str(store) if store is not None else None,
            "store_set": store is not None and agent_type.harness in partners.SESSION_STORES
            and bool(os.environ.get(partners.SESSION_STORES[agent_type.harness][0])),
            "session_deleted": False, "discarded": False, "prompt_id": None,
            "card": self.card, "short": self.short, "created_at": time.time(),  # card-cost T§5.1
        }
        self.data["conversations"].append(entry)
        self.conversations.append(entry)
        return entry


def record_round(ctx: AgentContext, options: Options, candidates: Candidates, snapshot: Path,
                 preambles: Mapping[str, bytes], prompt: Optional[bytes], fixes: Optional[bytes],
                 checks: Mapping[int, bytes]) -> Round:
    """Choose who is asked and publish the requests, or leave the loop as it was. The caller holds the snapshot lock."""
    paths, task_id = ctx.project.paths, str(ctx.task["id"])
    task_folder = partners.task_dir(paths, ctx.instance, task_id)
    folder = task_folder / FOLDER
    with partners.partner_lock(paths, ctx.instance):
        partners.check_start_owner(ctx, task_id, task_folder)
        data = _load(folder)
        earlier, dropped = data["rounds"][:options.round - 1], data["rounds"][options.round - 1:]
        conversations = {c["number"]: c for c in data["conversations"]}
        writer = _Writer(folder, data, candidates, snapshot, preambles, ctx.card_id, ctx.short)
        available = candidates.available
        try:
            if available:
                for request in (request for entry in dropped for request in entry["requests"]):
                    # not withdrawn by kankan, so it ran: its harness conversation may hold an exchange that is no
                    # longer part of the loop
                    if not (folder / str(request["folder"]) / "started" / "withdrawn").is_dir():
                        conversations[request["conversation"]]["discarded"] = True
            continued = []
            for number in checks:
                conversation = conversations[number]
                last = [r for r in earlier[-1]["requests"] if r["conversation"] == number][-1]
                reason = _why_not_continued(folder, conversation, last, candidates)
                if reason is None:
                    continued.append(conversation)
                else:
                    writer.round.not_continued.append({"conversation": number, "type": conversation["type"],
                                                       "reason": reason})
            if not available:
                return writer.round  # a conversation is continued only with an available teammate: nobody can be asked
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            entry: dict[str, Any] = {"requests": writer.entries}
            if prompt is not None:
                if fixes is not None:
                    k = options.returns
                    writer.add(available[(k - 1) % len(available)], "fixes", fixes)
                    writer.add(available[k % len(available)], "new", prompt)
                else:
                    for agent_type in available:
                        writer.add(agent_type, "new", prompt)
                # in a folder of its own round, so that ``loop.json`` publishes the two together
                _write_private(writer.created[0] / "request.md", prompt)
                entry["request"] = int(writer.created[0].name)
            else:
                for conversation in continued:
                    writer.add(candidates.selected[conversation["type"]], "check", checks[conversation["number"]],
                               conversation)
                writer.add(_new_look(folder, data, earlier, available), "new",
                           (folder / str(earlier[0]["request"]) / "request.md").read_bytes())
            data["rounds"] = [*earlier, entry]
            atomic_write_json(folder / "loop.json", data)
        except BaseException as err:
            for directory in writer.created:
                shutil.rmtree(directory, ignore_errors=True)
            if isinstance(err, OSError):
                raise KankanError(Status.INTERNAL_ERROR, messages.TEAMREVIEW_RECORD_FAILED.format(error=err)) from err
            raise
        costs.guard(paths, "start_conversations", ctx.card_id, costs.start_conversations, paths, ctx.card_id, ctx.short,
                    ctx.instance, task_id, writer.conversations)
        return writer.round


# ---------------------------------------------------------------------- deleting the conversations (T§6)

def has_sessions(task_folder: Path) -> bool:
    """Whether a conversation of the task's loop was not deleted yet."""
    return any(not conversation["session_deleted"] for conversation in _load(task_folder / FOLDER)["conversations"])


def _is_dropped(data: Mapping[str, Any], conversation: Mapping[str, Any]) -> bool:
    """Whether the conversation is in no round: the one it began in was repeated."""
    return not any(request["conversation"] == conversation["number"]
                   for entry in data["rounds"] for request in entry["requests"])


def find_conversation(task_folder: Path, number: int) -> Optional[tuple[dict[str, Any], Optional[str], bool]]:
    """The conversation, its session when it is known, and whether its round was dropped; nothing is written."""
    folder = task_folder / FOLDER
    data = _load(folder)
    for conversation in data["conversations"]:
        if conversation["number"] == number:
            return conversation, _find_session(folder, conversation), _is_dropped(data, conversation)
    return None


def _with_descendants(conversation: Mapping[str, Any], session: str) -> list[str]:
    """The conversation's session, after the threads a Codex teammate started from it (card-cost F§6), each before its
    ancestors, so that a failed deletion finds the rest again."""
    store = conversation["session_store"]
    if conversation["harness"] != "codex" or not store:
        return [session]
    reading = tokenusage.by_id("codex", Path(store), conversation["worktree"], {session},
                               float(conversation.get("created_at") or 0), time.time())
    parents = {found.id: found.parent for found in reading.sessions}

    def depth(thread: str) -> int:
        seen: set[str] = set()
        current: Optional[str] = thread
        while current is not None and current != session and current not in seen:
            seen.add(current)
            current = parents.get(current)
        return len(seen)
    return [*sorted((thread for thread in parents if thread != session), key=depth, reverse=True), session]


def delete_sessions(paths: Paths, task_folder: Path) -> bool:
    """End the teammates still running, count and delete the kept conversations; False when something is left for a retry. The
    caller holds the partner lock."""
    folder = task_folder / FOLDER
    # a live process, also one left by a finished teammate, could write a conversation again after the deletion
    if _withdraw_all(_numbered(folder)):
        return False
    data = _load(folder)
    left = [conversation for conversation in data["conversations"] if not conversation["session_deleted"]]
    clean = True
    for conversation in left:
        try:
            session = _find_session(folder, conversation)
        except OSError:  # the only way to the session may be in the unread file: retry later
            clean = False
            continue
        costs.guard(paths, "count_conversation", conversation.get("card"), costs.count_conversation, paths,
                    task_folder.parent.name, task_folder.name, conversation, session,
                    dropped=_is_dropped(data, conversation))
        if session is None and program(conversation["harness"]) == "agy" and partners.owned_session(
                conversation, conversation["session"]):
            session = conversation["session"]
        if costs.unread(conversation):  # card-cost T§5.1: kept until its records can be read
            clean = False
        elif session is None or all(partners.delete_session(
                conversation["harness"], each, conversation["worktree"], lead_session=conversation["lead_session"],
                session_store=conversation["session_store"]) for each in _with_descendants(conversation, session)):
            conversation["session_deleted"] = True
        else:
            clean = False
    if left:
        atomic_write_json(folder / "loop.json", data)
    return clean


def _end_teammate(directory: Path) -> list[int]:
    marker = f"{DIR_VAR}={directory}"
    return procutil.drain(lambda: procutil.pids_with_env(marker), partners.DRAIN_ROUNDS, partners.KILL_GRACE)
