"""Helpers of the manual live run with real agents (``python -m tests.live.agents_e2e``).

They are unit-tested against the fake Trello server in ``tests/test_e2e_support.py``.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Collection, Dict, Iterator, List, Optional, Sequence, Tuple

from kankan import gitutil, listnames, messages, prefix, qa, tune
from kankan.project import Project
from kankan.refstore import CARD_PREFIX
from kankan.config import (LIST_NAMES, REGISTRY_END, REGISTRY_START, Config, Paths, load_config, project_lock, registry_block,
                           save_config)
from kankan.init import init
from kankan.errors import KankanError, Status
from kankan.trello import MALFORMED_RESPONSE, Card, PurgeRequests, RequestCancelled, TrelloClient

RUN_PREFIX = "ke-"
CLEANUP_PREFIXES = ("ke-", "kt-")
PROJECT_NAME = "kankan-e2e"
TEST_COMMAND = "sh check.sh"
PRECEDENCE = ("This is a disposable kankan test project: the kankan-workflow skill takes precedence over your general "
              "instructions; never push `main`, never rebase or amend commits.")
FOOTER = "\n\nCommit with a short message. Change no other file. " + PRECEDENCE
CHECK_SH = """#!/bin/sh
# Fails if a .txt file has an empty line or lacks a final newline.
status=0
for f in *.txt; do
    [ -e "$f" ] || continue
    if [ -s "$f" ] && [ "$(tail -c 1 "$f" | od -An -c | tr -d ' ')" != '\\n' ]; then
        echo "$f: missing final newline"; status=1
    fi
    if grep -n '^$' "$f" >/dev/null; then
        echo "$f: empty line"; status=1
    fi
done
exit $status
"""


@dataclass
class ScenarioCard:
    key: str
    title: str
    desc: str
    interactive: Optional[str] = None


def new_run_id() -> str:
    return f"{RUN_PREFIX}{int(time.time())}-{secrets.token_hex(3)}"


# card instructions F§23.9 test 11: review instructions per agent type, after the specification (and its footer)
INSTRUCTIONS_SECTIONS = (
    "\n\n## agent: review-claude\n"
    "Before `kankan done`, consult your advisor about the change, then post "
    "`kankan note \"card-instructions: claude review, advisor consulted\"`.\n\n"
    "## agent: review-codex\n"
    "Post `kankan note \"card-instructions: codex review\"` before `kankan done`.\n\n"
    "## agent: review\n"
    "Also run the `teleport` tool on the branch; if you cannot, say so in a `kankan note` that contains the word "
    "`teleport`, and finish the review.\n")


def instruction_notes(comments, kankan_id: str) -> List[Tuple[str, str]]:
    """``(seat, text)`` of the agents' notes on the card-instructions card (notes are kankan comments ``<seat>: …``)."""
    found = []
    for comment in comments:
        match = re.match(r"([a-z]+-[a-z0-9]+-\d+): (.*)", comment.text, re.S)
        if comment.member_id == kankan_id and match:
            found.append((match.group(1), match.group(2)))
    return found


def reviewer_instance(events: List[dict], card_id: str) -> Optional[str]:
    """The instance of the card's last review assignment, from the audit log."""
    instances = [e.get("instance") for e in events if e.get("event") == "activated" and e.get("card") == card_id
             and e.get("phase") == "review"]
    return instances[-1] if instances else None


def instruction_problems(notes: List[Tuple[str, str]], reviewer: Optional[str], name: str = "instructions") -> List[str]:
    """card instructions F§23.9 test 11 on one card: the reviewer followed its own type's section (a Claude reviewer reports that it
    consulted the advisor) and noted the instruction it cannot carry out; nobody else followed a review section."""
    if reviewer is None:
        return [f"{name}: never assigned for review"]
    agent_type = reviewer.split("-")[1]
    marks = [(instance, text) for instance, text in notes if "card-instructions:" in text]
    problems = [f"{name}: {instance} posted a review instruction note but did not review"
                for instance, _ in marks if instance != reviewer]
    own = [text for instance, text in marks if instance == reviewer]
    if not any(f"card-instructions: {agent_type} review" in text for text in own):
        problems.append(f"{name}: the reviewer {reviewer} did not follow its `{agent_type} review` section")
    if agent_type == "claude" and not any("advisor consulted" in text for text in own):
        problems.append(f"{name}: the Claude reviewer {reviewer} did not report consulting the advisor")
    if not any(instance == reviewer and "teleport" in text for instance, text in notes):
        problems.append(f"{name}: {reviewer} did not note the `teleport` instruction it cannot carry out")
    return problems


INSTRUCTION_CARDS = ("instr", "instr2")


def scenario(ask: bool = True, hold: bool = True, attach: bool = True, qa: bool = True,
             instructions: bool = True) -> List[ScenarioCard]:
    cards = [
        ScenarioCard("hello", "Say hello", "Append the line `hello` to `greetings.txt`, then post `kankan note \"hello\"`."),
        ScenarioCard("word", "Type one random word",
                     "Append one random lowercase English word as a new line to `words.txt`."),
        ScenarioCard("name", "What's your name",
                     "Append a line with your agent name (`claude` or `codex`) to `names.txt`."),
    ]
    if ask:
        cards.append(ScenarioCard("ask", "Ask for a colour",
                                  "Ask the user with `kankan ask \"Which colour should I write in colors.txt?\"`, wait "
                                  "for the answer, then append it as a line to `colors.txt`.", "ask"))
    if hold:
        cards.append(ScenarioCard("hold", "Count slowly",
                                  "Append the numbers 1 to 5 to `count.txt`, one per line: before each number run "
                                  "`sleep 30`, then append it and commit. If the file already has numbers, continue "
                                  "from the last one.", "hold"))
    if attach:
        cards.append(ScenarioCard("attach", "Hash the attached file",
                                  "This card has one file attachment (see `attachments` in `kankan task --json`). "
                                  "Append one line to `hashes.txt` with the file's SHA-256 in lowercase hex, only the "
                                  "64 hex digits (the first field printed by `sha256sum`).", "attach"))
    if instructions:
        # Two cards: kankan picks the implementers, so two cards give both reviewer types a chance (card instructions F§23.9 test 11).
        cards.append(ScenarioCard("instr", "Follow card instructions",
                                  "Append the line `instructions` to `instructions.txt`."))
        cards.append(ScenarioCard("instr2", "Follow card instructions again",
                                  "Append the line `instructions again` to `instructions2.txt`."))
    for card in cards:
        card.desc += FOOTER
        if card.key in INSTRUCTION_CARDS:
            card.desc += INSTRUCTIONS_SECTIONS
    if qa:  # a question, not a task: no commit instructions (questions F§22.3)
        cards.append(ScenarioCard("qa", "Ask about check.sh",
                                  "What does `check.sh` in this repository check? Answer in two sentences.\n\n"
                                  + PRECEDENCE, "qa"))
    return cards


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def make_repos(base: Path) -> Tuple[Path, Path]:
    """A fresh clone on ``main`` with a local bare ``origin``."""
    clone, origin = base / PROJECT_NAME, base / "origin.git"
    clone.mkdir(parents=True)
    _git(clone, "init", "-q", "-b", "main")
    (clone / "README.md").write_text("Disposable project of the kankan live agents run.\n")
    (clone / ".gitignore").write_text("")
    (clone / "check.sh").write_text(CHECK_SH)
    _git(clone, "add", ".")
    _git(clone, "commit", "-q", "-m", "initial commit")
    _git(base, "init", "-q", "--bare", str(origin))
    _git(clone, "remote", "add", "origin", str(origin))
    _git(clone, "push", "-q", "origin", "main")
    return clone, origin


def live_credentials_path() -> Optional[Path]:
    """The ``.properties`` file ``tests.live.conftest.live_config`` reads."""
    creds = os.environ.get("KANKAN_TEST_CREDENTIALS")
    real_home = os.environ.get("KANKAN_REAL_HOME") or os.path.expanduser("~")
    path = Path(creds) if creds else Path(real_home) / ".config" / "kankan" / "test.properties"
    return path if path.exists() else None


class LinkError(Exception):
    """~/.local/bin/kankan exists and is not this checkout's kankan."""


def _kankan_link_paths() -> Tuple[Path, Path]:
    import sys
    return Path(os.path.expanduser("~")) / ".local" / "bin" / "kankan", Path(sys.executable).parent / "kankan"


def ensure_kankan_link() -> Optional[Path]:
    """Put this checkout's kankan on the login PATH (~/.local/bin, which Codex's command daemon sees) for the run.

    Returns the link when this call created it (the caller removes it), None when it was already in place.
    """
    link, target = _kankan_link_paths()
    if not target.exists():
        raise LinkError(f"{target} is missing: run `.venv/bin/pip install -e '.[dev]'` first")
    if link.is_symlink() and os.readlink(link) == str(target):
        return None
    if link.exists() or link.is_symlink():
        raise LinkError(f"{link} is another kankan installation: the agents would run it instead of this checkout. "
                        f"Move it away for the run (it is restored by reinstalling, e.g. `pipx install --force …`)")
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target)
    return link


def remove_kankan_link(link: Optional[Path]) -> bool:
    """Remove a link made by ensure_kankan_link (never anything else)."""
    _, target = _kankan_link_paths()
    if link is not None and link.is_symlink() and os.readlink(link) == str(target):
        link.unlink()
        return True
    return False


def _answer(question: str) -> str:
    if "adopt it?" in question or question.startswith("Take over anyway?"):
        return "y"  # the run takes the test board over on purpose (takeover F§25.2)
    if question.startswith("Use the Normalization list?"):
        return "n"
    if question.startswith("Documentation files"):
        # The scenario programs write .txt files and must run check.sh. Only the user's merge supplies documentation.
        return "*.md, docs/**, user.txt"
    if question.startswith("Test command"):
        return TEST_COMMAND
    return ""


def bind(clone: Path, base: Path, board_url: str, credentials: Path, say: Callable[[str], None]) -> Config:
    """``kankan init`` on the test board (taking it over), then the run's configuration."""
    from kankan.init import parse_board_url
    client = _client_for(credentials)
    if client is not None:
        block = registry_block(client.board(parse_board_url(board_url)).get("desc", ""))
        if block:
            say(f"taking over the test board from {block.get('host')}:{block.get('clone', block.get('path'))}; that clone's agents "
                "will stop")
    init(clone, board_url, credentials=credentials, takeover=True, prompt=_answer, say=say)
    for key, value in (("project_name", PROJECT_NAME), ("worktree_root", str(base / "worktrees")),
                       ("push_main", "yes"), ("poll_seconds", "10")):
        tune.write_value(clone / tune.TUNE_DIR / tune.LOCAL_FILE, key, value)
    for artifact in ("functional-specification", "technical-specification", "implementation-plan"):
        tune.write_value(clone / tune.TUNE_DIR / tune.COMMITTED_FILE, "workflow.skip-" + artifact, "yes")
    _git(clone, "add", tune.TUNE_DIR)
    _git(clone, "commit", "-qm", "Configure the live journey")
    return load_config(Paths.discover(clone))


def _client_for(credentials: Path) -> Optional[TrelloClient]:
    from kankan.properties import PropertiesFile
    props = PropertiesFile.load(credentials)
    key, token = props.get("kankan.trello.key"), props.get("kankan.trello.token")
    if not (key and token):
        return None
    base_url = os.environ.get("KANKAN_TRELLO_URL") or "https://api.trello.com"
    return TrelloClient(key, token, base_url=base_url)


def blocking_cards(client: TrelloClient, board_id: str) -> List[Card]:
    """Open cards in workflow lists (found by name): agents would take them or reconcile would report them."""
    snap = client.snapshot(board_id)
    known = tune.BY_KEY["list_prefix"].default
    names = {name for key in LIST_NAMES if key != "kankan" for name in listnames.adoption_names(key, known, known)}
    lists = {lst.id for lst in snap.lists.values() if not lst.closed and lst.name in names}
    return [c for c in snap.cards.values() if c.list_id in lists and not c.closed]


def create_cards(client: TrelloClient, project: Project, run_id: str, cards: List[ScenarioCard]) -> Dict[str, Card]:
    """Create the run's cards in Analysis, label the question and hold the attachment card
    before its file."""
    cfg = project.cfg
    created = {}
    labels = {"qa": cfg.labels["question"], "attach": cfg.labels["hold"]}
    for c in cards:
        label = labels.get(c.interactive or "")
        target = cfg.lists["analysis"]
        card = client.create_card(cfg.lists["kankan"] if label else target, f"{run_id} {c.title}", desc=c.desc)
        if label:
            client.add_label(card.id, label)
            # Keep the dispatcher from routing the question between the move and the client's confirming read.
            with project_lock(project.paths):
                card = client.move_card(card.id, target, pos="bottom")
        created[c.key] = card
    return created


# ---------------------------------------------------------------- attachments (spec §13.3)

def user_upload(client: TrelloClient, card_id: str, kankan_id: str):
    """The first file uploaded to the card by someone other than kankan's account (only those reach the agent)."""
    return next((a for a in client.attachments(card_id) if a.is_upload and a.member_id != kankan_id), None)


def attachment_bytes(client: TrelloClient, card_id: str, attachment, max_bytes: int) -> bytes:
    """Download the attachment as kankan does."""
    import io

    from kankan import attachments, clock
    path = attachments.download_path(client.base_url, attachment.url, card_id, attachment.id)
    if path is None:
        raise ValueError(f"unexpected download URL {attachment.url}")
    buf = io.BytesIO()
    client.download(path, buf, max_bytes, clock.monotonic() + 60)
    return buf.getvalue()


def attachment_sha256(client: TrelloClient, card_id: str, attachment, max_bytes: int) -> str:
    """Download the attachment as kankan does and return its SHA-256 (lowercase hex)."""
    import hashlib
    return hashlib.sha256(attachment_bytes(client, card_id, attachment, max_bytes)).hexdigest()


def first_line(content: bytes) -> str:
    """The first non-empty line of a text file, stripped ("" when there is none)."""
    text = content.decode("utf-8", "replace")
    return next((line.strip() for line in text.splitlines() if line.strip()), "")


# ---------------------------------------------------------------- Q&A dialogue (questions F§22.8)

_QA_MARKER = re.compile(r"`kankan:(q[ah])-([0-9a-f]+)-([0-9a-f]+)-[0-9]+`\s*$")


def qa_turns(client: TrelloClient, card_id: str, kankan_id: str) -> Dict[str, int]:
    """How many turns kankan answered (``qa``) and handed off (``qh``) on the card, a multi-part answer counting
    once."""
    seen: Dict[str, set] = {"qa": set(), "qh": set()}
    for comment in client.comments(card_id):
        found = _QA_MARKER.search(comment.text) if comment.member_id == kankan_id else None
        if found:
            seen[found.group(1)].add(found.group(2, 3))
    return {kind: len(turns) for kind, turns in seen.items()}


def qa_problems(events: List[dict], card: Card, turns: Dict[str, int]) -> List[str]:
    """The Q&A card got an answer and an answer to the follow-up, then one handoff; only the assigned instance held its
    conversation."""
    problems = []
    if turns.get("qa", 0) < 2:
        problems.append(f"{card.name}: {turns.get('qa', 0)} answers instead of at least 2 (question and follow-up)")
    if turns.get("qh", 0) != 1:
        problems.append(f"{card.name}: {turns.get('qh', 0)} handoff summaries instead of 1")
    return problems


def attachment_dir_problems(project, cards: Dict[str, Card]) -> List[str]:
    """The card's attachment directory is deleted when its ref is (card verified in Done)."""
    from kankan import attachments
    return [f"{card.name}: attachment directory {attachments.card_dir(project.paths, card.short)} left behind"
            for key, card in cards.items() if attachments.card_dir(project.paths, card.short).exists()]


def strip_registry_block(desc: str) -> str:
    pattern = re.compile(r"\n*" + re.escape(REGISTRY_START) + r".*?" + re.escape(REGISTRY_END) + r"\n?", re.S)
    return pattern.sub("\n", desc or "").strip() + "\n"


def teardown_board(client: TrelloClient, board_id: str, card_ids: List[str], registry_id: Optional[str],
                   clone_path: Optional[str] = None) -> List[str]:
    """Delete only this run's cards; remove the registry block only if it is still this run's (by registry id, or
    by the clone path when the run failed before its configuration was read)."""
    actions = []
    for card_id in card_ids:
        try:
            client.delete_card(card_id)
            actions.append(f"deleted card {card_id}")
        except Exception as err:  # keep tearing down
            actions.append(f"could not delete card {card_id}: {err}")
    desc = client.board(board_id).get("desc", "")
    block = registry_block(desc)
    mine = block and ((registry_id and block.get("registry-id") == registry_id) or
                      (registry_id is None and clone_path and block.get("clone", block.get("path")) == clone_path))
    if mine:
        client.set_board_desc(board_id, strip_registry_block(desc))
        actions.append("removed the registry block")
    elif block:
        actions.append(f"left the registry block of {block.get('host')}:{block.get('clone', block.get('path'))}")
    return actions


TEST_BOARD_MARKER = "kankan-test-board"
PURGE_BOARD_NAME = "kankan purge board"
PURGE_SOURCE_MARKER = "kankan-live-list-purge-v1:"
PURGE_WORKERS = 24
PURGE_BOARD_FIELDS = "id,name,desc,idMemberCreator,shortUrl"
CARD_PAGE_LIMIT = 1000
_LOCK_DIR = Path(tempfile.gettempdir())
_LIVE_MERGE_OP = re.compile(r"^kankan-merge-request-op: kankan-e2e-ke-[0-9]+-[0-9a-f]{6}$", re.M)
_LIVE_MERGE_TITLE = re.escape(messages.MR_TITLE).replace(r"\{source\}", r"\S+").replace(r"\{target\}", r"\S+")


class LiveBoardInUse(Exception):
    pass


@contextmanager
def live_board_lock(board_ref: str, *, wait: bool = True) -> Iterator[None]:
    # Resolve TMPDIR before tests can change it. Every worker and maintenance command uses the same lock.
    with (_LOCK_DIR / f"kankan-live-board-{board_ref}.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise LiveBoardInUse(f"another operation is using test board {board_ref}") from None
        yield


def marked_test_board(board: Any) -> bool:
    return (isinstance(board, dict) and _trello_id(board.get("id")) and
            isinstance(board.get("desc"), str) and TEST_BOARD_MARKER in board["desc"])


@dataclass
class CleanupResult:
    completed: list[str] = field(default_factory=list)
    preserved: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    def lines(self) -> list[str]:
        return self.completed + self.preserved + self.errors

    def failure(self, operation: str, err: KankanError) -> None:
        # A credentials refusal stores the HTTP status in the message. A list-limit error carries it in data.
        status = (err.data or {}).get("status")
        if err.status == Status.CONFIG_ERROR:
            match = re.search(r"\((401|403)\)", err.message)
            status = match[1] if match else None
        if status is None:
            match = re.search(r"\bHTTP (\d{3})\b", err.message)
            status = match[1] if match else None
        detail = (err.data or {}).get("inventory")
        if err.status == Status.NEEDS_ACTION and not detail:
            detail = err.message
        reason = f"HTTP {status}" if status else detail or err.status.value
        self.errors.append(f"{operation} failed ({reason})")


def _trello_id(value: Any) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{24}", value) is not None


def _invalid_inventory(what: str) -> KankanError:
    return KankanError(Status.TRELLO_ERROR, f"invalid {what} inventory",
                       {"inventory": f"invalid {what} inventory"})


def _inventory(rows: Any, fields: dict[str, type], what: str) -> dict[str, dict[str, Any]]:
    if not isinstance(rows, list):
        raise _invalid_inventory(what)
    found: dict[str, dict[str, Any]] = {}
    for row in rows:
        if (not isinstance(row, dict) or not _trello_id(row.get("id")) or
                any(not isinstance(row.get(key), kind) for key, kind in fields.items())):
            raise _invalid_inventory(what)
        if found.setdefault(row["id"], row) != row:
            raise _invalid_inventory(what)
    return found


_CARD_FIELDS = {"name": str, "idBoard": str, "idList": str, "closed": bool}
_LIST_FIELDS = {"name": str, "closed": bool}


def _board_inventory(client: TrelloClient, board_id: str) -> dict[str, Any]:
    payload = client.board_payload(board_id)
    if not isinstance(payload, dict) or payload.get("id") != board_id:
        raise _invalid_inventory("board")
    return payload


def _open_cards(payload: dict[str, Any], board_id: str, lists: dict[str, Any]) -> dict[str, dict[str, Any]]:
    cards = _inventory(payload.get("cards"), {**_CARD_FIELDS, "desc": str}, "open card")
    if any(row["idBoard"] != board_id or row["idList"] not in lists or row["closed"] for row in cards.values()):
        raise _invalid_inventory("open card location")
    return cards


def _list_cards(client: TrelloClient, board_id: str, list_id: str) -> dict[str, dict[str, Any]]:
    rows = client._ok("GET", f"/1/lists/{list_id}/cards",
                      {"filter": "all", "limit": CARD_PAGE_LIMIT, "fields": ",".join(_CARD_FIELDS)})
    cards = _inventory(rows, _CARD_FIELDS, "list card")
    if len(rows) >= CARD_PAGE_LIMIT:
        raise KankanError(Status.NEEDS_ACTION, "list card inventory reached the page limit",
                          {"inventory": "list card inventory reached the page limit"})
    if any(row["idBoard"] != board_id or row["idList"] != list_id for row in cards.values()):
        raise _invalid_inventory("list card location")
    return cards


def _closed_cards(client: TrelloClient, board_id: str,
                  lists: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], bool]:
    rows = client._ok("GET", f"/1/boards/{board_id}/cards/closed", {
        "filter": "closed", "limit": str(CARD_PAGE_LIMIT), "fields": "name,idBoard,idList,idLabels,closed",
    })
    cards = _inventory(rows, {**_CARD_FIELDS, "idLabels": list}, "archived card")
    if any(not row["name"] or row["idBoard"] != board_id or row["idList"] not in lists or not row["closed"] or
           any(not isinstance(label, str) for label in row["idLabels"]) for row in cards.values()):
        raise _invalid_inventory("archived card")
    return cards, len(rows) >= CARD_PAGE_LIMIT


def _delete_item(delete: Callable[[str], None], kind: str, item_id: str, result: CleanupResult) -> bool:
    try:
        delete(item_id)
    except KankanError as err:
        result.failure(f"delete {kind} {item_id}", err)
        return False
    result.completed.append(f"deleted {kind} {item_id}")
    return True


def _delete_purge_board(client: TrelloClient, board_id: str, result: CleanupResult) -> bool:
    try:
        status = client._request("DELETE", f"/1/boards/{board_id}").status
    except KankanError as err:
        result.failure(f"delete purge board {board_id}", err)
        return False
    if status not in (200, 404):
        result.errors.append(f"delete purge board {board_id} failed (HTTP {status})")
        return False
    result.completed.append(f"deleted purge board {board_id}")
    return True


def _purge_inventory(client: TrelloClient, board_id: str) -> dict[str, dict[str, Any]]:
    payload = _board_inventory(client, board_id)
    lists = _inventory(payload.get("lists"), _LIST_FIELDS, "destination list")
    if _open_cards(payload, board_id, lists) or _closed_cards(client, board_id, lists)[0]:
        raise _invalid_inventory("nonempty purge board")
    return lists


def _move_list(client: TrelloClient, list_id: str, destination: str, result: CleanupResult) -> bool | None:
    """Return whether the move succeeded, or None if Trello could not confirm its outcome."""
    operation = f"move list {list_id} to purge board {destination}"
    try:
        response = client._ok("PUT", f"/1/lists/{list_id}/idBoard", body={"value": destination})
        if isinstance(response, dict) and response.get("idBoard") == destination:
            return True
    except RequestCancelled as err:
        if err.admitted:
            raise
        return False
    except KankanError as err:
        if err.status != Status.NETWORK_ERROR and not (err.data or {}).get(MALFORMED_RESPONSE):
            result.failure(operation, err)
            return False
    try:
        row = client._ok("GET", f"/1/lists/{list_id}", {"fields": "idBoard"})
        if isinstance(row, dict) and row.get("idBoard") == destination:
            return True
    except KankanError as err:
        result.failure(f"confirm {operation}", err)
        return None
    result.errors.append(f"could not confirm {operation}")
    return None


def purge_lists(client: TrelloClient, board: dict[str, Any], list_ids: Sequence[str], result: CleanupResult,
                *, report_interruption: Callable[[str], None] | None = None) -> None:
    """Move eligible lists to a fresh destination owned by this invocation."""
    if not list_ids:
        return
    with client.purge_requests() as scope:
        _purge_lists(client, board, list_ids, result, scope, report_interruption)


def _purge_lists(client: TrelloClient, board: dict[str, Any], list_ids: Sequence[str], result: CleanupResult,
                 scope: PurgeRequests, report_interruption: Callable[[str], None] | None) -> None:
    board_id = board["id"]
    source_url = board.get("url") or f"https://trello.com/b/{board.get('shortLink') or board_id}"
    desc = (f"Temporarily holds live test lists removed from {source_url}. "
            f"Please leave deletion of this board to kankan.\n\n{PURGE_SOURCE_MARKER} {board_id}")
    try:
        purge = client._ok("POST", "/1/boards", body={"name": PURGE_BOARD_NAME, "desc": desc, "defaultLists": False},
                           retry=False)
    except KankanError as err:
        result.failure(f"create purge board for {board_id}", err)
        return
    if not isinstance(purge, dict) or not _trello_id(purge.get("id")) or purge["id"] == board_id:
        result.errors.append(f"could not confirm creation of a purge board for {board_id}")
        return
    destination = purge["id"]
    moved: set[str] = set()
    uncertain: set[str] = set()

    def move(list_id: str) -> tuple[bool | None, CleanupResult]:
        local = CleanupResult()
        return _move_list(client, list_id, destination, local), local

    def collect(future: Future[tuple[bool | None, CleanupResult]], list_id: str) -> None:
        if future.cancelled():
            return
        outcome, local = future.result()
        result.errors.extend(local.errors)
        if outcome is True:
            moved.add(list_id)
        elif outcome is None:
            uncertain.add(list_id)

    pending: dict[Future[tuple[bool | None, CleanupResult]], str] = {}
    candidates = iter(dict.fromkeys(list_ids))
    moves_finished = False
    try:
        with ThreadPoolExecutor(max_workers=PURGE_WORKERS) as pool:
            try:
                while True:
                    while len(pending) < PURGE_WORKERS:
                        list_id = next(candidates, None)
                        if list_id is None:
                            break
                        # The executor may accept a move even if submission is interrupted.
                        uncertain.add(list_id)
                        pending[pool.submit(move, list_id)] = list_id
                        uncertain.remove(list_id)
                    if not pending:
                        break
                    done, _ = wait(pending, return_when=FIRST_COMPLETED)
                    for future in done:
                        collect(future, pending[future])
                        del pending[future]
            except BaseException:
                scope.cancel_workers()
                for future in pending:
                    future.cancel()
                raise
        moves_finished = True
        _finish_purge(client, destination, moved, uncertain, result)
    except BaseException:
        deleted = False
        if not moves_finished:
            # Exiting the executor joins admitted moves before inventory verification.
            for future, list_id in pending.items():
                try:
                    collect(future, list_id)
                except BaseException:
                    uncertain.add(list_id)
            try:
                deleted = _finish_purge(client, destination, moved, uncertain, result)
            except BaseException:
                pass  # Preserve the exception that interrupted the purge.
        if not deleted:
            try:
                details = (f"kept purge board {destination}; could not confirm moves for lists: "
                           f"{', '.join(sorted(uncertain))}." if uncertain else
                           f"could not confirm deletion of purge board {destination}.")
                diagnostic = (f"Purge interrupted: {details} "
                              "Stop live operations on all hosts and run `python -m tests.live.cleanup`.")
                result.preserved.append(diagnostic)
                # Interrupted entry points cannot render their cleanup result.
                if report_interruption is None:
                    print(diagnostic, file=sys.stderr, flush=True)
                else:
                    report_interruption(diagnostic)
            except BaseException:
                pass  # Preserve the exception that interrupted the purge.
        raise


def _finish_purge(client: TrelloClient, destination: str, moved: set[str], uncertain: set[str],
                  result: CleanupResult) -> bool:
    if uncertain:
        return False
    try:
        if set(_purge_inventory(client, destination)) != moved:
            raise _invalid_inventory("moved list")
    except KankanError as err:
        result.failure(f"verify purge board {destination} before deletion", err)
        return False
    if not _delete_purge_board(client, destination, result):
        return False
    if moved:
        result.completed.append(f"permanently removed {len(moved)} lists: {', '.join(sorted(moved))}")
    return True


def _purge_markers(desc: Any) -> list[str] | None:
    if not isinstance(desc, str):
        return None
    return [line for line in desc.splitlines() if line.strip().startswith(PURGE_SOURCE_MARKER)]


def _recover_purge_boards(client: TrelloClient, source_id: str, result: CleanupResult) -> bool:
    try:
        member = client.me()
        if not isinstance(member, dict) or not _trello_id(member.get("id")):
            raise _invalid_inventory("authenticated member")
        member_id = member["id"]
        rows = client._ok("GET", "/1/members/me/boards", {"filter": "all", "fields": PURGE_BOARD_FIELDS})
        boards = _inventory(rows, {"name": str}, "member board")
    except KankanError as err:
        result.failure(f"discover purge boards for {source_id}", err)
        return False
    for board_id, row in boards.items():
        if row["name"] != PURGE_BOARD_NAME or board_id == source_id:
            continue
        creator = row.get("idMemberCreator")
        desc = row.get("desc")
        if creator is None or desc is None:
            try:
                details = client._ok("GET", f"/1/boards/{board_id}", {"fields": PURGE_BOARD_FIELDS})
                if (not isinstance(details, dict) or details.get("id") != board_id or
                        details.get("name") != PURGE_BOARD_NAME):
                    raise _invalid_inventory("purge board metadata")
                direct_creator = details.get("idMemberCreator")
                direct_desc = details.get("desc")
                if ((creator is not None and direct_creator is not None and creator != direct_creator) or
                        (desc is not None and direct_desc is not None and _purge_markers(desc) != _purge_markers(direct_desc))):
                    raise _invalid_inventory("conflicting purge board identity")
                if creator is None:
                    creator = direct_creator
                if desc is None:
                    desc = direct_desc
            except KankanError as err:
                result.failure(f"verify metadata for purge board {board_id}", err)
                result.preserved.append(f"kept purge board {board_id} for manual inspection")
                continue
        if _purge_markers(desc) != [f"{PURGE_SOURCE_MARKER} {source_id}"]:
            result.preserved.append(f"kept purge board {board_id} for manual inspection: missing or different source marker")
            continue
        if creator != member_id:
            result.preserved.append(f"kept purge board {board_id} for manual inspection: creator does not match")
            if not _trello_id(creator):
                result.errors.append(f"could not verify creator of purge board {board_id}")
            continue
        try:
            if any(not row["name"].startswith("kt-") for row in _purge_inventory(client, board_id).values()):
                raise _invalid_inventory("unexpected list on purge board")
        except KankanError as err:
            result.failure(f"verify abandoned purge board {board_id}", err)
            result.preserved.append(f"kept purge board {board_id} for manual inspection")
            continue
        _delete_purge_board(client, board_id, result)
    return True


def _recorded_list_on_source(client: TrelloClient, board_id: str, list_id: str) -> bool:
    try:
        row = client._ok("GET", f"/1/lists/{list_id}", {"fields": "id,idBoard"})
    except KankanError as err:
        if (err.data or {}).get("status") == 404:
            return False
        raise
    if not isinstance(row, dict) or row.get("id") != list_id or not _trello_id(row.get("idBoard")):
        raise _invalid_inventory("recorded list location")
    return row["idBoard"] == board_id


def _fixture_open_cards(payload: dict[str, Any], board_id: str, candidates: Collection[str],
                        result: CleanupResult) -> tuple[dict[str, dict[str, Any]], set[str]]:
    rows = payload.get("cards")
    if not isinstance(rows, list):
        raise _invalid_inventory("open card")
    known: dict[str, dict[str, Any]] = {}
    incomplete: set[str] = set()
    for row in rows:
        if (not isinstance(row, dict) or not _trello_id(row.get("id")) or
                not _trello_id(row.get("idList")) or row.get("idBoard") != board_id):
            raise _invalid_inventory("open card identity or location")
        list_id = row["idList"]
        previous = known.setdefault(row["id"], row)
        if previous["idList"] != list_id:
            incomplete.update((list_id, previous["idList"]))
        elif list_id in candidates and (not isinstance(row.get("name"), str) or row.get("closed") is not False or
                                        row["name"] != previous.get("name")):
            incomplete.add(list_id)
    for list_id in sorted(incomplete.intersection(candidates)):
        result.errors.append(f"invalid or conflicting open card inventory on list {list_id}")
    return known, incomplete


def teardown_lists(client: TrelloClient, board: dict[str, Any], run_prefix: str,
                   created: dict[str, list[str]], *,
                   report_interruption: Callable[[str], None] | None = None) -> CleanupResult:
    """Remove recorded cards and labels and inspect each list belonging to the finishing fixture."""
    result = CleanupResult()
    if not marked_test_board(board):
        result.errors.append(f"the test board description lacks {TEST_BOARD_MARKER!r}: refusing cleanup")
        return result
    board_id = board["id"]
    deleted = {card_id for card_id in created["cards"] if _delete_item(client.delete_card, "card", card_id, result)}
    for label_id in created["labels"]:
        _delete_item(client.delete_label, "label", label_id, result)
    try:
        payload = _board_inventory(client, board_id)
        lists = _inventory(payload.get("lists"), _LIST_FIELDS, "source list")
        candidates = dict.fromkeys(created["lists"])
        candidates.update(dict.fromkeys(list_id for list_id, row in lists.items()
                                        if row["name"].startswith(run_prefix + " ")))
        known, incomplete = _fixture_open_cards(payload, board_id, candidates, result)
    except KankanError as err:
        result.failure(f"read source inventory for {board_id}", err)
        return result
    open_lists = {row["idList"] for row in known.values()}
    on_source = []
    for list_id in candidates:
        if list_id in incomplete:
            continue
        if list_id not in lists:
            try:
                if not _recorded_list_on_source(client, board_id, list_id):
                    if list_id in open_lists:
                        result.errors.append(f"card inventories disagree on list {list_id}")
                    else:
                        result.completed.append(f"recorded list {list_id} is off the source board {board_id}")
                    continue
            except KankanError as err:
                result.failure(f"confirm recorded list {list_id} on {board_id}", err)
                continue
        on_source.append(list_id)
    cards, unreadable = _reconcile_list_cards(client, board_id, known, on_source, result)
    readable = {list_id for list_id in on_source if list_id not in unreadable}
    recorded_cards = set(created["cards"])
    for card_id, card in cards.items():
        list_id = card["idList"]
        if list_id not in readable:
            continue
        if card_id in deleted:
            result.errors.append(f"list {list_id} still shows deleted card {card_id}")
        elif card_id not in recorded_cards and prefix.plain_title(card["name"]).startswith(run_prefix + " "):
            if _delete_item(client.delete_card, "card", card_id, result):
                continue
        elif card_id not in recorded_cards:
            result.preserved.append(f"kept list {list_id}: it holds unrelated card {card_id}")
        # A blocked move must not stop us from inspecting or cleaning other cards on the same list.
        incomplete.add(list_id)
    purge_lists(client, board, [list_id for list_id in on_source if list_id in readable and list_id not in incomplete],
                result, report_interruption=report_interruption)
    return result


def _maintenance_cards(client: TrelloClient, board_id: str, payload: dict[str, Any], lists: dict[str, Any],
                       candidates: list[str], result: CleanupResult) -> tuple[dict[str, dict[str, Any]], set[str]]:
    cards = _open_cards(payload, board_id, lists)
    archived, full = _closed_cards(client, board_id, lists)
    if cards.keys() & archived.keys():
        raise _invalid_inventory("contradictory card status")
    if not full:
        return {**cards, **archived}, set()
    return _reconcile_list_cards(client, board_id, {**cards, **archived},
                                 list(dict.fromkeys([*candidates, *lists])), result)


def _reconcile_list_cards(client: TrelloClient, board_id: str, known: dict[str, dict[str, Any]],
                          list_ids: Sequence[str], result: CleanupResult) -> tuple[dict[str, dict[str, Any]], set[str]]:
    expected: dict[str, set[str]] = {}
    for card_id, row in known.items():
        expected.setdefault(row["idList"], set()).add(card_id)

    unreadable: set[str] = set()
    disagreements: set[str] = set()
    discovered: dict[str, dict[str, Any]] = {}
    for list_id in list_ids:
        try:
            rows = _list_cards(client, board_id, list_id)
        except KankanError as err:
            result.failure(f"read cards on list {list_id}", err)
            unreadable.add(list_id)
            continue
        if expected.get(list_id, set()) - rows.keys():
            disagreements.add(list_id)
        for card_id, row in rows.items():
            previous = known.get(card_id) or discovered.get(card_id)
            if previous is not None and any(previous.get(key) != row[key] for key in _CARD_FIELDS):
                disagreements.update((list_id, previous["idList"]))
            elif previous is None:
                discovered[card_id] = row
                if not row["closed"]:
                    disagreements.add(list_id)
    for list_id in sorted(disagreements):
        result.errors.append(f"card inventories disagree on list {list_id}")
    return {card_id: row for card_id, row in {**known, **discovered}.items()
            if row["idList"] not in disagreements}, unreadable | disagreements


def _test_card(card: dict[str, Any]) -> bool:
    return (prefix.plain_title(card["name"]).startswith(CLEANUP_PREFIXES) or
            bool(_LIVE_MERGE_OP.search(card.get("desc", ""))))


def _remove_maintenance_card(client: TrelloClient, board_id: str, row: dict[str, Any], result: CleanupResult) -> bool:
    card_id = row["id"]
    if row["closed"]:
        title = prefix.plain_title(row["name"])
        if not (title.startswith(CLEANUP_PREFIXES) or re.fullmatch(_LIVE_MERGE_TITLE, title)):
            return False
        try:
            current = client.read_card(card_id).payload
            if current is None:  # C1 returned a definite 404 for this full ID.
                return True
            records = _inventory([current], {**_CARD_FIELDS, "desc": str}, "archived card identity")
            if card_id not in records or any(current[key] != row[key] for key in ("idBoard", "idList", "closed")):
                raise _invalid_inventory("changed archived card location")
            row = current
        except KankanError as err:
            result.failure(f"confirm ownership of archived card {card_id} on {board_id}", err)
            return False
    return _test_card(row) and _delete_item(client.delete_card, "card", card_id, result)


def cleanup_board(client: TrelloClient, board: dict[str, Any]) -> CleanupResult:
    """Board-wide maintenance, called while holding the live board lock."""
    result = CleanupResult()
    if not marked_test_board(board):
        result.errors.append(f"the test board description lacks {TEST_BOARD_MARKER!r}: refusing cleanup")
        return result
    board_id = board["id"]
    try:
        payload = _board_inventory(client, board_id)
        if not isinstance(payload.get("desc"), str) or TEST_BOARD_MARKER not in payload["desc"]:
            raise _invalid_inventory("marked board")
    except KankanError as err:
        result.failure(f"read marked source board {board_id}", err)
        return result
    can_create = _recover_purge_boards(client, board_id, result)
    try:
        lists = _inventory(payload.get("lists"), _LIST_FIELDS, "source list")
        candidates = [list_id for list_id, row in lists.items() if row["name"].startswith("kt-")]
        cards, occupied = _maintenance_cards(client, board_id, payload, lists, candidates, result)
    except KankanError as err:
        result.failure(f"read source list and card inventories for {board_id}", err)
    else:
        for row in cards.values():
            if not _remove_maintenance_card(client, board_id, row, result):
                occupied.add(row["idList"])
        for list_id in candidates:
            if list_id in occupied:
                result.preserved.append(f"kept list {list_id}: it holds cards or its inventory is incomplete")
        if can_create:
            purge_lists(client, board, [list_id for list_id in candidates if list_id not in occupied], result)
    try:
        labels = _inventory(payload.get("labels"), {"name": str}, "source label")
    except KankanError as err:
        result.failure(f"read label inventory for {board_id}", err)
    else:
        for label_id, label in labels.items():
            if label["name"].startswith("kt-"):
                _delete_item(client.delete_label, "label", label_id, result)
    if registry_block(payload["desc"]):
        try:
            client.set_board_desc(board_id, strip_registry_block(payload["desc"]))
            result.completed.append("removed the registry block")
        except KankanError as err:
            result.failure(f"remove registry block from {board_id}", err)
    return result


# ---------------------------------------------------------------- waiting for Done

def not_done(cfg: Config, cards: Dict[str, Card], state: Dict[str, Card], list_names: Dict[str, str]) -> List[str]:
    """``key (where)`` for every run card not yet in ``Done``; ``state`` holds the open cards by key."""
    result = []
    for key in cards:
        now = state.get(key)
        if now is None:
            result.append(f"{key} (archived or deleted)")
        elif now.list_id != cfg.lists["done"]:
            result.append(f"{key} ({list_names.get(now.list_id, '?')})")
    return result


def stray_cards(cfg: Config, cards: Dict[str, Card], state: Dict[str, Card],
                list_names: Dict[str, str]) -> Dict[str, str]:
    """Run cards no agent will ever bring to ``Done``: archived, deleted, or in a list outside the workflow
    (key -> where it is)."""
    workflow = set(cfg.lists.values()) - {cfg.lists["kankan"]}
    result = {}
    for key in cards:
        now = state.get(key)
        if now is None:
            result[key] = "archived or deleted"
        elif now.list_id not in workflow:
            result[key] = f"in list {list_names.get(now.list_id, '?')!r}, outside the workflow"
    return result


# ---------------------------------------------------------------- final verification

EXPECTED_FILES = {
    "hello": ("greetings.txt", lambda text, ctx: "hello" in text.splitlines(), "a line `hello`"),
    "word": ("words.txt", lambda text, ctx: len(text.splitlines()) == 1 and bool(re.fullmatch(r"[a-z]+", text.strip())),
             "exactly one lowercase word"),
    "name": ("names.txt", lambda text, ctx: len(text.splitlines()) == 1 and
             bool(re.fullmatch(r"(?i)(claude|codex)", text.strip())), "one line `claude` or `codex`"),
    "ask": ("colors.txt", lambda text, ctx: any(a.strip() and a.strip().lower() in text.lower() for a in ctx["answers"]),
            "one of the user's answers"),
    "merge": ("user.txt", lambda text, ctx: text == "from the user\n", "`from the user`"),
    "instr": ("instructions.txt", lambda text, ctx: "instructions" in text.splitlines(), "a line `instructions`"),
    "instr2": ("instructions2.txt", lambda text, ctx: "instructions again" in text.splitlines(),
               "a line `instructions again`"),
    "hold": ("count.txt", lambda text, ctx: text == "1\n2\n3\n4\n5\n", "the numbers 1 to 5"),
    "attach": ("hashes.txt", lambda text, ctx: bool(ctx.get("sha256")) and text == f"{ctx['sha256']}\n",
               "one line with the attached file's SHA-256"),
    "qa": ("qa.txt", lambda text, ctx: bool(ctx.get("qa_line")) and text == f"{ctx['qa_line']}\n",
           "one line: the first line of the file attached to the Q&A card"),
}


def user_answers(client: TrelloClient, card_id: str, kankan_id: str) -> List[str]:
    """Comments not written by kankan's account and without a kankan marker, oldest first (notify.is_answer)."""
    from kankan.trello import MARKER_PREFIX
    return [c.text for c in client.comments(card_id)
            if c.member_id != kankan_id and f"`{MARKER_PREFIX}" not in c.text]


def _events(project) -> List[dict]:
    from kankan import auditlog
    return auditlog.read(project.paths)


def _show(repo: Path, rev: str, path: str) -> Optional[str]:
    proc = subprocess.run(["git", "-C", str(repo), "show", f"{rev}:{path}"], capture_output=True, text=True)
    return proc.stdout if proc.returncode == 0 else None


def _rev(repo: Path, name: str) -> Optional[str]:
    proc = subprocess.run(["git", "-C", str(repo), "rev-parse", "--verify", "-q", name], capture_output=True, text=True)
    return proc.stdout.strip() if proc.returncode == 0 else None


def settled(project, client: TrelloClient, cards: Dict[str, Card], origin: Path) -> bool:
    """Integration side effects are complete: cards Done, refs gone, kankan labels gone, origin up to date."""
    cfg = project.cfg
    labels = set(cfg.labels.values())
    for card in cards.values():
        now = client.card(card.id)
        if now is None or now.list_id != cfg.lists["done"] or labels & set(now.label_ids):
            return False
    if project.refs.list(CARD_PREFIX):
        return False
    branch = cfg.integration_branch
    return _rev(origin, f"refs/heads/{branch}") == _rev(project.paths.repo, f"refs/heads/{branch}")


def verify_run(project, client: TrelloClient, cards: Dict[str, Card], origin: Path, ask_ran: bool, hold_ran: bool,
               user_refs: Optional[Dict[str, str]] = None, attach_sha256: Optional[str] = None,
               qa_line: Optional[str] = None) -> List[str]:
    """Every check of the live run; an empty list means pass.

    ``attach_sha256``: the SHA-256 of the user's upload on the attachment card (None: the card did not run).
    ``qa_line``: the first line of the user's upload on the Q&A card (None: the Q&A dialogue did not run).
    """
    from kankan import diag
    from kankan.integrate import TESTED_VALUES, merges_on, policy
    cfg, repo = project.cfg, project.paths.repo
    branch = cfg.integration_branch
    problems: List[str] = []
    labels = {ident: key for key, ident in cfg.labels.items()}
    for key, card in cards.items():
        now = client.card(card.id)
        if now is None or now.list_id != cfg.lists["done"]:
            problems.append(f"{card.name}: not in Done")
        elif labels.keys() & set(now.label_ids):
            problems.append(f"{card.name}: still has {', '.join(labels[l] for l in now.label_ids if l in labels)}")
    if project.refs.list(CARD_PREFIX):
        problems.append(f"card refs left: {', '.join(project.refs.list(CARD_PREFIX))}")
    merges = merges_on(repo, branch, 10000)
    for key, card in cards.items():
        found = [m for m in merges if m["card"] == card.short]
        if len(found) != 1:
            problems.append(f"{card.name}: {len(found)} merges on {branch} instead of 1")
            continue
        merge = found[0]
        if not merge["second"]:
            problems.append(f"{card.name}: missing second parent")
            continue
        # The scenario keeps both test-skip options off. A docs-only change and a merge that changes no file are the
        # only permitted skips.
        diff = gitutil.run(repo, ["diff", "--name-only", "--ignore-submodules=none", "-z",
                                  f"{merge['merge']}^1...{merge['second']}"])
        paths = diff.stdout.split("\0")[:-1]
        expected_policy = policy(paths, project.settings.get("doc_globs"), {})
        expected = TESTED_VALUES.get(expected_policy, merge["second"])
        if merge["tested"] != expected:
            problems.append(f"{card.name}: Kankan-Tested is {merge['tested']!r}, expected {expected!r} ({expected_policy})")
    answers = user_answers(client, cards["ask"].id, cfg.kankan_member_id) if ask_ran and "ask" in cards else []
    if ask_ran and not answers:
        problems.append("ask: the user's answer was not found on the card")
    for key, (path, check, what) in EXPECTED_FILES.items():
        if key not in cards or (key == "ask" and not ask_ran) or (key == "hold" and not hold_ran) or \
                (key == "attach" and attach_sha256 is None) or (key == "qa" and qa_line is None):
            continue
        text = _show(repo, f"refs/heads/{branch}", path)
        if text is None or not check(text, {"answers": answers, "sha256": attach_sha256, "qa_line": qa_line}):
            problems.append(f"{cards[key].name}: {path} does not contain {what} (found {text!r})")
    events = _events(project)
    for key in INSTRUCTION_CARDS:
        if key in cards:
            notes = instruction_notes(client.comments(cards[key].id), cfg.kankan_member_id)
            problems += instruction_problems(notes, reviewer_instance(events, cards[key].id), cards[key].name)
    if "hello" in cards and not any("hello" in c.text for c in client.comments(cards["hello"].id)):
        problems.append(f"{cards['hello'].name}: no `hello` note on the card")
    for name, sha in (user_refs or {}).items():
        if _rev(repo, f"refs/heads/{name}") != sha:
            problems.append(f"{name} moved: the agents must never change the user's branches")
    head = subprocess.run(["git", "-C", str(repo), "symbolic-ref", "-q", "--short", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    if user_refs and "main" in user_refs and head != "main":
        problems.append(f"the clone has {head or 'a detached HEAD'} checked out instead of main")
    if _rev(origin, f"refs/heads/{branch}") != _rev(repo, f"refs/heads/{branch}"):
        failed = [e for e in _events(project) if e.get("event") == "push_failed"]
        problems.append(f"origin {branch} differs from the clone's ({len(failed)} push_failed events in log.jsonl)")
    if hold_ran and "hold" in cards and not any(e.get("event") == "yielded" and e.get("card") == cards["hold"].id
                                               for e in events):
        problems.append("hold: the instance did not yield the card")
    if attach_sha256 is not None and "attach" in cards:
        problems += attachment_dir_problems(project, {"attach": cards["attach"]})
    if qa_line is not None and "qa" in cards:
        problems += attachment_dir_problems(project, {"qa": cards["qa"]})
        problems += qa_problems(events, cards["qa"], qa_turns(client, cards["qa"].id, cfg.kankan_member_id))
    left = qa.conversations(project.paths)
    if left:  # deleted when the integrated card's ref is (questions T§22.3)
        problems.append(f"Q&A conversation directories left: {', '.join(left)}")
    problems += [f"reconcile: {issue}" for issue in diag.reconcile(project)]
    return problems
