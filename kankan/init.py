"""``kankan init`` (operations technical §2.1–§2.3): bind a clone to a Trello board for the phase workflow.

Under the project lock, in the order of §2.1: the credentials, the binding (registry block with ``board-version: 2``,
read back after a settle wait), the normalization question and the eight lists of the default order, the four labels,
kankan's account, the test command and documentation globs, the default integration branch, ``config.json``, the
``pre-push`` hook, ``info/exclude``, the ``kankan.tune`` structure, the workflow defaults and the `Instructions`,
`Alerts` and `Global Commands` cards. Each step finds what exists before creating anything, so ``init`` is idempotent. Without a terminal
(``interactive`` false) nothing is asked: the saved answers, or the defaults, are used."""

from __future__ import annotations


import os
import re
import secrets
import socket
import subprocess
import sys
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Collection, List, Optional, Tuple, Union

from kankan import auditlog, clock, fastpoll_titles, gitutil
from kankan.boardreader import LIVE, BoardReader
from kankan.config import CredentialsNotFound, Paths, atomic_write_json, project_lock, registry_block, user_credentials_path, \
    write_registry_block
from kankan.errors import KankanError, Status
from kankan.properties import PropertiesFile
from kankan.refstore import CARD_PREFIX, INTEGRATION_PREFIX, RefStore
from kankan.trello import Snapshot, TList, TrelloClient
from kankan import checklists, ibranches, instances, integrate, listnames, messages, prefix, suiteturns, tune, worktrees
from kankan.config import (BOARD_VERSION, DEFAULT_CREDENTIALS_KEYS, LABEL_KEYS, LABEL_NAMES, LIST_KEYS, LIST_NAMES,
                              BoardVersionError, Config, config_path, discover, load_config, load_credentials,
                              read_json, read_v1, save_config, v1_trello_timeout)

DEFAULT_URL = "https://api.trello.com"
AUTH_URL = "https://trello.com/1/authorize?expiration=never&scope=read,write&response_type=token&key={key}&name=kankan"
LABEL_COLORS = {"hold": "black", "question": "sky", "answer_needed": "blue", "error": "red"}  # operations T§2.1 step 4
HOOK_MARKER = "kankan pre-push hook"  # in this version's hook and in version 1's, which it replaces
SETTLE_SECONDS = 3.0  # the wait before the registry block is read back (operations T§2.1 step 2)
FETCH_SECONDS = 30.0  # git calls to origin under the project lock (the branch fetch, `ls-remote`)
LIST_GAP = 65536  # the ``pos`` step after the last list (workflow T§4.1)
KEY_NAME, TOKEN_NAME = "kankan.trello.key.name", "kankan.trello.token.name"  # operations T§2.2
PENDING_BINDING = "init-binding.json"

Prompt = Callable[[str], str]
Say = Callable[[str], None]


def _say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


def parse_board_url(url: str) -> str:
    """The board's short link from ``https://trello.com/b/<shortLink>[/…]`` (or the short link alone)."""
    match = re.match(r"^(?:https?://trello\.com/b/)?([A-Za-z0-9]{8})(?:[/?#].*)?$", url.strip())
    if not match:
        raise KankanError(Status.USAGE_ERROR, messages.INIT_BAD_URL.format(url=url))
    return match.group(1)


class Asker:
    """The questions of ``init``: asked through ``prompt`` on a terminal, answered with their default otherwise."""

    def __init__(self, prompt: Prompt, interactive: bool) -> None:
        self.prompt = prompt
        self.interactive = interactive

    def text(self, question: str, default: str) -> str:
        if not self.interactive:
            return default
        try:
            answer = self.prompt(question).strip()
        except EOFError:
            return default
        return answer or default

    def yes(self, question: str, default: bool) -> bool:
        """A ``[Y/n]`` or ``[y/N]`` question (the default in capitals)."""
        if not self.interactive:
            return default
        try:
            answer = self.prompt(f"{question} {'[Y/n]' if default else '[y/N]'} ").strip().lower()
        except EOFError:
            return default
        return default if not answer else answer in ("y", "yes", "s", "si", "sì")


def _blank() -> Config:
    """A configuration with nothing bound yet: what a clone without ``config.json`` starts from."""
    return Config(board_id="", board_short="", registry_id="", lists={}, labels={})


def _old_config(paths: Paths) -> Optional[Config]:
    """The saved configuration, or None when the clone has none. A configuration of another version (version 1's,
    without ``schema``) is refused, naming ``kankan migrate`` (``BoardVersionError``), as is an invalid one."""
    if not (paths.kankan_dir / "config.json").exists():
        return None
    return load_config(paths)


# ---------------------------------------------------------------------- credentials (§2.2)

def _credentials_file(cfg: Config, credentials: Optional[Path]) -> None:
    """Record the credentials file given to ``init`` and the key names it declares (or the default names)."""
    if credentials is None:
        return
    path = Path(credentials).expanduser().resolve()
    props = PropertiesFile.load(path, missing_ok=True)
    cfg.credentials_path = str(path)
    cfg.credentials_keys = (props.get(KEY_NAME) or DEFAULT_CREDENTIALS_KEYS[0],
                            props.get(TOKEN_NAME) or DEFAULT_CREDENTIALS_KEYS[1])


def acquire_credentials(cfg: Config, timeout: float, ask: Asker, say: Say, force: bool
                        ) -> Tuple[TrelloClient, dict[str, Any], List[str]]:
    """Step 1: the credentials of the lookup order of §2.2, checked with ``GET /1/members/me``; when they are missing
    or invalid (or with ``force``, ``--reauth``), the key and the token are asked for on a terminal, checked and saved
    in ``~/.config/kankan/credentials`` (mode 600). Without a terminal a missing pair is a ``config_error``."""
    warnings: List[str] = []
    if not force:
        try:
            key, token = load_credentials(cfg)
            client = TrelloClient(key, token, base_url=cfg.trello_base_url, timeout=timeout)
            return client, BoardReader.unbound(client).me(LIVE), warnings
        except CredentialsNotFound:
            if not ask.interactive:
                raise
        except KankanError as err:
            if err.status != Status.CONFIG_ERROR or not ask.interactive:
                raise
            say(messages.INIT_CREDENTIALS_INVALID.format(error=err.message))
    if not ask.interactive:
        raise KankanError(Status.CONFIG_ERROR, messages.INIT_CREDENTIALS_NEED_TERMINAL)
    key = ask.text(messages.INIT_ASK_KEY, "")
    token = ask.text(messages.INIT_ASK_TOKEN.format(url=AUTH_URL.format(key=key)), "")
    client = TrelloClient(key, token, base_url=cfg.trello_base_url, timeout=timeout)
    me = BoardReader.unbound(client).me(LIVE)
    target = user_credentials_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    props = PropertiesFile.load(target, missing_ok=True)
    props.set(DEFAULT_CREDENTIALS_KEYS[0], key)
    props.set(DEFAULT_CREDENTIALS_KEYS[1], token)
    warning = props.save()
    if warning:
        warnings.append(warning)
    say(messages.INIT_CREDENTIALS_SAVED.format(path=target))
    return client, me, warnings


def _renew_for_migration(cfg: Config, timeout: float, credentials: Optional[Path], ask: Asker, say: Say) -> List[str]:
    """Renew and select the user credentials when a version-1 board is still being migrated (operations T§2.2)."""
    if os.environ.get("KANKAN_TRELLO_KEY") and os.environ.get("KANKAN_TRELLO_TOKEN"):
        raise KankanError(Status.CONFIG_ERROR, messages.INIT_REAUTH_ENV)
    if credentials is not None:
        raise KankanError(Status.USAGE_ERROR, messages.INIT_REAUTH_MIGRATION_FILE)
    _, _, warnings = acquire_credentials(cfg, timeout, ask, say, force=True)
    cfg.credentials_path = cfg.credentials_keys = None
    return warnings


def _reauth_v1(paths: Paths, credentials: Optional[Path], ask: Asker, say: Say) -> Tuple[Config, List[str]]:
    raw = read_v1(paths)
    cfg = Config.v1_binding(raw)
    warnings = _renew_for_migration(cfg, v1_trello_timeout(raw), credentials, ask, say)
    raw.pop("credentials_path", None)
    raw.pop("credentials_keys", None)  # v1's loader uses the default pair when the key is absent
    atomic_write_json(config_path(paths), raw)
    return cfg, warnings


# ---------------------------------------------------------------------- binding (§2.3)

def _check_version(block: dict[str, str]) -> None:
    """A registry block of another board version is refused (``kankan migrate`` or an upgrade, operations T§3)."""
    text = block.get("board-version")
    if text is None:
        raise BoardVersionError(1)
    if not (text.isascii() and text.isdigit()):
        raise KankanError(Status.CONFIG_ERROR, messages.BOARD_VERSION_INVALID.format(value=text))
    if int(text) != BOARD_VERSION:
        raise BoardVersionError(int(text))


def _ls_remote(repo: Path, refs: List[str]) -> Optional[set[str]]:
    """The branches of ``refs`` that exist on ``origin``; None when ``origin`` cannot be asked."""
    if "origin" not in gitutil.out(repo, ["remote"], check=False).split():
        return set()
    try:
        proc = gitutil.run(repo, ["ls-remote", "--heads", "origin", *refs], check=False,
                           env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), timeout=FETCH_SECONDS)
    except subprocess.TimeoutExpired:
        return None
    if proc.returncode != 0:
        return None
    return {line.split("\t", 1)[1][len("refs/heads/"):] for line in proc.stdout.splitlines() if "\trefs/heads/" in line}


def stranded(paths: Paths, cfg: Config, snap: Snapshot) -> List[str]:
    """What a takeover would leave stranded (§2.3), as lines to print: the records are in the other clone, so the
    cards of phase lists carrying an instance prefix, the cards in `Blocked` without a local ``blocked-<short>``
    worktree, and the default and `integration:` branches named by cards of the workflow that `origin` lacks."""
    lines: List[str] = []
    # a clone that was never bound knows the lists only by their names
    by_name = {lst.name: lst.id for lst in sorted(snap.lists.values(), key=lambda lst: -lst.pos) if not lst.closed}
    known = listnames.current(paths.repo)
    lists = {key: cfg.lists.get(key) or next((by_name[name] for name in listnames.adoption_names(key, known, known)
                                              if name in by_name), "") for key in LIST_KEYS}
    phase_lists = {lists[key] for key in ("normalization", "analysis", "impl", "review", "integration")} - {""}
    workflow_lists = phase_lists | ({lists["blocked"]} - {""})
    cards = sorted((card for card in snap.cards.values() if not card.closed), key=lambda card: card.pos)
    journal = fastpoll_titles.view_paths(paths)
    effective = fastpoll_titles.effective_names(cards, journal)
    held = [card for card in cards if card.list_id in phase_lists and prefix.plain_title(effective[card.id]) != effective[card.id]
            and not effective[card.id].startswith(prefix.PREFIXES["normalized"].rstrip())]
    if held:
        lines.append(messages.TAKEOVER_HELD.format(cards=", ".join(f"{card.short} ({snap.lists[card.list_id].name})"
                                                                   if card.list_id in snap.lists else card.short
                                                                   for card in held)))
    blocked = [card for card in cards if card.list_id and card.list_id == lists["blocked"]
               and not (paths.worktree_root / f"blocked-{card.short}").exists()]
    if blocked:
        lines.append(messages.TAKEOVER_BLOCKED.format(cards=", ".join(card.short for card in blocked)))
    branches = {cfg.integration_branch or "kankan-agents"} if any(card.list_id in workflow_lists for card in cards) \
        else set()
    for card in cards:
        if card.list_id in workflow_lists:
            names = [snap.labels[label].name for label in card.label_ids if label in snap.labels]
            branches |= {ibranches.label_branch_name(name) for name in ibranches.integration_labels(names)}
    if branches:
        found = _ls_remote(paths.repo, sorted(branches))
        if found is None:
            lines.append(messages.TAKEOVER_ORIGIN_UNKNOWN.format(branches=", ".join(sorted(branches))))
        else:
            missing = sorted(branches - found)
            if missing:
                lines.append(messages.TAKEOVER_MISSING_BRANCHES.format(branches=", ".join(missing)))
    if lines:
        lines.insert(0, messages.TAKEOVER_INTRO)
    return lines


def bind(paths: Paths, cfg: Config, client: TrelloClient, board: dict[str, Any], takeover: bool, ask: Asker,
         say: Say) -> dict[str, Any]:
    """Step 2: write the registry block (a new ``registry-id``, or the clone's own when the block has it) with
    ``board-version: 2``, wait, read it back live; refuse a board of another version and a board bound to another
    clone (unless ``takeover``, after listing what would be stranded and asking). Return the pending setup record
    when it matches the live binding."""
    desc = board.get("desc", "") or ""
    block = registry_block(desc)
    registry_id = block.get("registry-id") if block is not None else None
    binding_path = paths.kankan_dir / PENDING_BINDING
    pending_setup: dict[str, Any] = {}
    if block is not None and registry_id:
        _check_version(block)
        if registry_id != cfg.registry_id:
            pending = read_json(binding_path, None)
            if (isinstance(pending, dict) and pending.get("board_id") == cfg.board_id
                    and pending.get("registry_id") == registry_id):
                cfg.registry_id = registry_id
                pending_setup = pending
        if registry_id != cfg.registry_id:
            if not takeover:
                raise KankanError(Status.CONFIG_ERROR, messages.INIT_BOUND_ELSEWHERE.format(
                    host=block.get("host", "?"), clone=block.get("clone") or block.get("path") or "?"),
                    {"registry": block.get("registry-id")})
            lines = stranded(paths, cfg, BoardReader.unbound(client, cfg.board_id).snapshot(LIVE))
            if lines:
                say("\n".join(lines))
                if not ask.interactive or not ask.yes(messages.TAKEOVER_ASK, False):
                    raise KankanError(Status.NEEDS_ACTION, messages.TAKEOVER_CANCELLED)
    if not registry_id or cfg.registry_id != registry_id:
        cfg.registry_id = secrets.token_hex(16)
        # Record the new binding before writing it to Trello, so a rerun can resume before config.json exists.
        atomic_write_json(binding_path, {"board_id": cfg.board_id, "registry_id": cfg.registry_id})
    fields = {"registry-id": cfg.registry_id, "host": socket.gethostname(), "clone": str(paths.repo),
              "board-version": str(BOARD_VERSION)}
    if block is not None and all(block.get(key) == value for key, value in fields.items()):
        return pending_setup
    client.set_board_desc(cfg.board_id, write_registry_block(desc, fields))
    if SETTLE_SECONDS:
        clock.sleep(SETTLE_SECONDS)
    reread = registry_block(BoardReader.unbound(client).board_info(cfg.board_id).get("desc", "") or "")
    if not reread or reread.get("registry-id") != cfg.registry_id:
        raise KankanError(Status.NEEDS_RECONCILIATION, messages.INIT_REGISTRY_RACE)
    say(messages.INIT_BOUND.format(registry=cfg.registry_id))
    return pending_setup


# ---------------------------------------------------------------------- lists (§2.1 step 3, workflow T§4.1)

def list_pos(order: List[str], key: str, present: dict[str, TList], board_lists: List[TList]) -> Union[float, str]:
    """The ``pos`` of a list kankan creates (workflow T§4.1): right after the nearest preceding list of the default
    ``order`` that exists and is open (halfway to the next open list of the board, or its ``pos`` + 65536 when it is
    last); without one, right before the nearest following one (halfway to the previous open list, or half its
    ``pos`` when it is first); ``bottom`` when no list of the order exists."""
    ordered = sorted((lst for lst in board_lists if not lst.closed), key=lambda lst: lst.pos)
    index = order.index(key)
    for before in reversed(order[:index]):
        anchor = present.get(before)
        if anchor is not None:
            later = [lst.pos for lst in ordered if lst.pos > anchor.pos]
            return (anchor.pos + later[0]) / 2 if later else anchor.pos + LIST_GAP
    for after in order[index + 1:]:
        anchor = present.get(after)
        if anchor is not None:
            earlier = [lst.pos for lst in ordered if lst.pos < anchor.pos]
            return (earlier[-1] + anchor.pos) / 2 if earlier else anchor.pos / 2
    return "bottom"


def ensure_lists(cfg: Config, client: TrelloClient, snap: Snapshot, ask: Asker, *, list_prefix: str,
                 old_list_prefix: str, exclude_adopt: Collection[str] = (), paths: Optional[Paths] = None) -> None:
    """Step 3: each list of the default order (``Normalization`` only when used): the saved one when open, else an
    open list named with ``list_prefix``, ``old_list_prefix`` or no prefix, in this order (offered for adoption,
    keeping its name), else created at its place, named with ``list_prefix``. Turning normalization off archives the
    saved `Normalization` list when it is empty and refuses (``needs_action``, naming its cards) otherwise."""
    old = dict(cfg.lists)
    if not cfg.normalization and old.get("normalization"):
        current = snap.lists.get(old["normalization"])
        if current is not None and not current.closed:
            cards = [card for card in snap.cards.values() if card.list_id == current.id and not card.closed]
            if cards:
                journal = fastpoll_titles.view_paths(paths) if paths is not None else None
                card_names = [fastpoll_titles.effective_name(card, journal) if journal is not None
                              else card.name for card in cards]
                raise KankanError(Status.NEEDS_ACTION, messages.INIT_NORMALIZATION_NOT_EMPTY.format(
                    cards=", ".join(f"{card.short} ({prefix.plain_title(name)})"
                                    for card, name in zip(cards, card_names))))
            client.archive_list(current.id)
    order = [key for key in LIST_KEYS if cfg.normalization or key != "normalization"]
    board_lists = list(snap.lists.values())
    taken = {list_id for key, list_id in old.items() if key in order} | set(exclude_adopt)
    present: dict[str, TList] = {}
    for key in order:
        saved = snap.lists.get(old.get(key, ""))
        if saved is not None and not saved.closed:
            present[key] = saved
    # first every list that exists (saved, or adopted by its exact name), then the missing ones at their place
    for key in order:
        if key in present:
            continue
        names = listnames.adoption_names(key, list_prefix, old_list_prefix)
        match = min((lst for lst in board_lists if lst.name in names and not lst.closed and lst.id not in taken),
                    key=lambda lst: (names.index(lst.name), lst.pos), default=None)
        if match is not None and ask.yes(messages.INIT_ADOPT_LIST.format(name=match.name), True):
            present[key] = match
            taken.add(match.id)
    for key in order:
        if key in present:
            continue
        pos = list_pos(order, key, present, board_lists)
        created = client.create_list(cfg.board_id, listnames.title(key, list_prefix), pos=pos,
                                     exclude={lst.id for lst in board_lists})
        board_lists.append(created)
        present[key] = created
    lists = {key: present[key].id for key in order}
    cfg.lists = lists


def ensure_labels(cfg: Config, client: TrelloClient, snap: Snapshot) -> None:
    """Step 4: kankan's four labels, by saved ID, else by exact name, else created."""
    labels: dict[str, str] = {}
    for key in LABEL_KEYS:
        current = cfg.labels.get(key)
        if current and current in snap.labels:
            labels[key] = current
            continue
        matches = [label for label in snap.labels.values() if label.name == LABEL_NAMES[key]]
        labels[key] = matches[0].id if matches else client.create_label(cfg.board_id, LABEL_NAMES[key],
                                                                        LABEL_COLORS[key]).id
    cfg.labels = labels


def account_warnings(client: TrelloClient, cfg: Config) -> List[str]:
    """Step 5: kankan needs its own account, invited to the board: a token of a board admin is a person's."""
    admins = BoardReader.unbound(client, cfg.board_id).admins(LIVE)
    if any(member_id == cfg.kankan_member_id for member_id, _ in admins):
        return [messages.INIT_TOKEN_IS_ADMIN]
    return []


# ---------------------------------------------------------------------- settings (§2.1 steps 6 and 12)

def _committed(paths: Paths) -> Path:
    return paths.repo / tune.TUNE_DIR / tune.COMMITTED_FILE


def _save(paths: Paths, key: str, value: str) -> None:
    """Write ``key`` only when ``value`` differs from the one in force, to ``config.local.properties`` when that file
    sets the key (it would win over the other), else to ``config.properties`` (suite warden T§10)."""
    current = tune.Settings.load(paths.repo).get(key)
    if value == (("yes" if current else "no") if isinstance(current, bool) else current):
        return
    local = paths.repo / tune.TUNE_DIR / tune.LOCAL_FILE
    tune.write_value(local if tune.file_value(local, key) is not None else _committed(paths), key, value)


def _ask_suite_warden(paths: Paths, ask: Asker, say: Say) -> None:
    """The suite warden questions (suite warden F§7.1), offering the values in force. A folder other than the default
    is checked once; its problem and the commands that prepare it are printed, and ``init`` goes on."""
    settings = tune.Settings.load(paths.repo)
    say(messages.INIT_SUITE_WARDEN_INTRO)
    used = ask.yes(messages.INIT_ASK_SUITE_WARDEN, settings.get("suite_warden"))
    _save(paths, "suite_warden", "yes" if used else "no")
    if not used:
        return
    current = settings.get("suite_turn_folder")
    say(messages.INIT_SUITE_FOLDER_INTRO)
    while True:
        answer = ask.text(messages.INIT_ASK_SUITE_FOLDER.format(current=current), current)
        if answer.startswith(("/", "~/")) and ".." not in PurePosixPath(answer).parts:  # as the `user_path` kind
            break
        say(messages.INIT_BAD_SUITE_FOLDER.format(folder=answer))
    _save(paths, "suite_turn_folder", answer)
    folder = suiteturns.folder(answer)
    if suiteturns.is_default(folder):
        return
    problem = suiteturns.check(folder).problem
    if problem is not None:
        say(messages.INIT_SUITE_FOLDER_PROBLEM.format(folder=answer, reason=problem))
        for command in suiteturns.commands(folder):
            say(f"  {command}")


def ask_settings(paths: Paths, ask: Asker, say: Say) -> None:
    """Step 6: the test command, the suite warden and the documentation globs, offered with the values in force; an
    answer is written only when it differs from them, so accepting the defaults changes nothing."""
    if not ask.interactive:
        return
    settings = tune.Settings.load(paths.repo)
    current = settings.get("test_command")
    answer = ask.text(messages.INIT_ASK_TEST_COMMAND.format(
        current=f"[{current}]" if current else messages.INIT_EMPTY_FOR_NONE), current)
    if answer != current:
        tune.write_value(_committed(paths), "test_command", answer)
    _ask_suite_warden(paths, ask, say)
    globs = settings.get("doc_globs")
    answer = ask.text(messages.INIT_ASK_DOC_GLOBS.format(current=", ".join(globs)), ", ".join(globs))
    wanted = [item.strip() for item in answer.split(",") if item.strip()]
    if wanted and wanted != globs:
        tune.write_value(_committed(paths), "doc_globs", ", ".join(wanted))


def ask_list_prefix(paths: Paths, ask: Asker, pending_prefix: Optional[str]) -> Tuple[str, str]:
    """The prefix of kankan's lists before and after the question, both without surrounding spaces; `-` answers no
    prefix. The pending prefix, when set, becomes the default for a retry. Without a terminal, use the default."""
    old = listnames.current(paths.repo)
    default = old if pending_prefix is None else pending_prefix
    if not ask.interactive:
        return old, default
    answer = ask.text(messages.INIT_ASK_LIST_PREFIX.format(current=default or "-"), default or "-").strip()
    return old, "" if answer == "-" else answer


def ask_workflow_defaults(paths: Paths, ask: Asker, say: Say, user_branch: str) -> None:
    """Step 12: under the title `Workflow customization`, whether new cards get each fixed-name `Workflow` item
    ticked, the file's value as the default; an answer is written only when it differs from that value. Before the
    item that skips the full suite, `kankan release` is explained with the user branch's name. Without a terminal
    nothing is asked."""
    if not ask.interactive:
        return
    say(messages.INIT_WORKFLOW_TITLE)
    path = _committed(paths)
    for item in checklists.WORKFLOW_ITEMS:
        key = "workflow." + item.replace(" ", "-")
        saved = tune.file_value(path, key) == "yes"
        if item == integrate.SKIP_FULL:
            say(messages.INIT_SKIP_FULL_HINT.format(user=user_branch))
        answer = ask.yes(item, saved)
        if answer != saved:
            tune.write_value(path, key, "yes" if answer else "no")


# ---------------------------------------------------------------------- the integration branch (§2.1 step 7)

def _current_branch(repo: Path) -> Optional[str]:
    return gitutil.run(repo, ["symbolic-ref", "-q", "--short", "HEAD"], check=False).stdout.strip() or None


def _in_use(paths: Paths, cfg: Config) -> List[str]:
    """What keeps the default integration branch from changing: running instances, records holding a card, ownership
    refs of `integration:` branches."""
    store = RefStore(paths.repo, cfg.integration_branch, schema=2)
    reasons = [messages.INIT_BRANCH_RUNNING.format(instances=", ".join(held)) for held in [instances.any_held(paths)]
               if held]
    records = []
    for ref in store.list_raw(CARD_PREFIX):
        try:
            value = store.read(ref)
        except KankanError:
            continue  # an unreadable record holds nothing that can be told
        if value is not None and value.meta.get("holder"):
            records.append(ref)
    if records:
        reasons.append(messages.INIT_BRANCH_HELD.format(count=len(records)))
    owned = [ref[len(INTEGRATION_PREFIX):] for ref in store.list_raw(INTEGRATION_PREFIX)]
    if owned:
        reasons.append(messages.INIT_BRANCH_OWNED.format(branches=", ".join(sorted(owned))))
    return reasons


def ensure_integration_branch(paths: Paths, cfg: Config, old: Optional[Config], ask: Asker, say: Say) -> List[str]:
    """Step 7: the default integration branch (asked, default the saved one or ``kankan-agents``) and the user branch
    (``main`` when it exists, else the checked-out branch). A missing branch is created from ``origin/<name>`` when
    that exists, else from the user branch; never reset or force-pushed. A change is refused while an instance runs,
    a record holds a card or kankan owns an `integration:` branch."""
    repo = paths.repo
    if gitutil.rev(repo, "refs/heads/main"):
        cfg.user_branch = "main"
    elif old is None or not gitutil.rev(repo, f"refs/heads/{cfg.user_branch}"):
        cfg.user_branch = _current_branch(repo) or "main"
    previous = old.integration_branch if old is not None else None
    name = ask.text(messages.INIT_ASK_BRANCH.format(default=previous or "kankan-agents"), previous or "kankan-agents")
    if gitutil.run(repo, ["check-ref-format", "--branch", name], check=False).stdout.strip() != name:
        raise KankanError(Status.USAGE_ERROR, messages.INIT_BAD_BRANCH.format(name=name))
    if previous is not None and name != previous:
        reasons = _in_use(paths, old) if old is not None else []
        if reasons:
            raise KankanError(Status.NEEDS_ACTION, messages.INIT_BRANCH_CHANGE_REFUSED.format(
                old=previous, reasons="; ".join(reasons)))
    cfg.integration_branch = name
    if not gitutil.rev(repo, f"refs/heads/{name}"):
        if "origin" in gitutil.out(repo, ["remote"], check=False).split():
            try:  # under the project lock: bounded; a timeout counts as an origin without the branch
                gitutil.run(repo, ["fetch", "-q", "origin", f"+refs/heads/{name}:refs/remotes/origin/{name}"],
                            check=False, env=dict(os.environ, GIT_TERMINAL_PROMPT="0"), timeout=FETCH_SECONDS)
            except subprocess.TimeoutExpired:
                say(messages.INIT_FETCH_TIMEOUT.format(name=name, seconds=int(FETCH_SECONDS)))
        if gitutil.rev(repo, f"refs/remotes/origin/{name}"):
            gitutil.run(repo, ["branch", "--no-track", name, f"refs/remotes/origin/{name}"])
            say(messages.INIT_BRANCH_FROM.format(name=name, start=f"origin/{name}"))
        else:
            start = cfg.user_branch if gitutil.rev(repo, f"refs/heads/{cfg.user_branch}") else "HEAD"
            gitutil.run(repo, ["branch", "--no-track", name, f"refs/heads/{start}" if start != "HEAD" else "HEAD"])
            say(messages.INIT_BRANCH_FROM.format(name=name, start=start))
    warnings = [messages.INIT_BRANCH_IS_USER.format(name=name)] if name == cfg.user_branch else []
    return warnings


def checked_out_warnings(paths: Paths, cfg: Config) -> List[str]:
    """Step 10: the default integration branch and the owned `integration:` branches checked out in a worktree."""
    store = RefStore(paths.repo, cfg.integration_branch, schema=2)
    warnings = []
    for branch in [cfg.integration_branch, *ibranches.owned(store)]:
        for path in worktrees.branch_checked_out(paths.repo, branch):
            warnings.append(messages.INIT_BRANCH_CHECKED_OUT.format(branch=branch, path=path))
    return warnings


# ---------------------------------------------------------------------- the hook (§2.1 step 9)

def hook_content() -> str:
    return resources.files("kankan").joinpath("hooks/pre-push").read_text()


def install_hook(paths: Paths) -> Optional[str]:
    """The ``pre-push`` hook of workflow T§15.1 in ``<gcd>/hooks/pre-push``; a kankan hook (this version's or version
    1's) is brought up to date; a foreign one is reported, never overwritten; with ``core.hooksPath`` set it is a
    manual step. Returns the warning, if any."""
    hooks_path = gitutil.run(paths.repo, ["config", "--get", "core.hooksPath"], check=False).stdout.strip()
    if hooks_path:
        return messages.INIT_HOOK_HOOKS_PATH.format(path=hooks_path)
    hook = paths.gcd / "hooks" / "pre-push"
    content = hook_content()
    if hook.exists():
        current = hook.read_text(errors="replace")
        if HOOK_MARKER not in current:
            return messages.INIT_HOOK_FOREIGN.format(path=hook)
        if current != content:
            hook.write_text(content)
    else:
        hook.parent.mkdir(parents=True, exist_ok=True)
        hook.write_text(content)
    if not os.access(hook, os.X_OK):
        os.chmod(hook, 0o755)
    return None


def add_excludes(paths: Paths) -> None:
    """Step 10: ``/.kankan/`` in ``info/exclude`` under a ``# kankan`` line (copied from version 1's ``init``)."""
    exclude = paths.gcd / "info" / "exclude"
    exclude.parent.mkdir(parents=True, exist_ok=True)
    text = exclude.read_text() if exclude.exists() else ""
    if "/.kankan/" not in text.splitlines():
        if text and not text.endswith("\n"):
            text += "\n"
        exclude.write_text(text + "# kankan\n/.kankan/\n")


# ---------------------------------------------------------------------- init

def init(cwd: Union[str, Path], url: Optional[str], credentials: Optional[Path] = None, takeover: bool = False,
         reauth: bool = False, *, prompt: Prompt = input, say: Say = _say, interactive: bool = True,
         base_url: Optional[str] = None) -> Tuple[Config, List[str]]:
    """Run the steps of operations technical §2.1 under the project lock; returns the configuration and the
    warnings. ``--reauth`` runs only the credentials step."""
    paths = Paths.discover(Path(cwd), raw={}) if reauth else discover(Path(cwd))
    ask = Asker(prompt, interactive)
    warnings: List[str] = []
    paths.kankan_dir.mkdir(parents=True, exist_ok=True)
    with project_lock(paths):
        try:
            old = _old_config(paths)
        except BoardVersionError as err:
            if reauth and err.board_version == 1:
                return _reauth_v1(paths, credentials, ask, say)
            raise
        timeout = tune.Settings.load(paths.repo).get("trello_timeout")
        if (reauth and old is not None and old.migration.get("from") == 1
                and old.migration.get("done") == list(range(1, 7))):
            warnings = _renew_for_migration(old, timeout, credentials, ask, say)
            save_config(paths, old)
            return old, warnings
        url = url or (old.board_short if old is not None else "")
        if not url and not reauth:
            raise KankanError(Status.USAGE_ERROR, messages.INIT_URL_REQUIRED)
        cfg = Config.from_dict(old.to_dict()) if old is not None else _blank()
        cfg.trello_base_url = base_url or os.environ.get("KANKAN_TRELLO_URL") or cfg.trello_base_url or DEFAULT_URL
        _credentials_file(cfg, credentials)
        client, me, found = acquire_credentials(cfg, timeout, ask, say, force=reauth)
        warnings += found
        if reauth:
            if old is not None:
                save_config(paths, cfg)
            return cfg, warnings
        short = parse_board_url(url)
        board = BoardReader.unbound(client).board_info(short)
        if old is not None and old.board_id and old.board_id != board["id"]:
            raise KankanError(Status.CONFIG_ERROR, messages.INIT_OTHER_BOARD)
        cfg.board_id, cfg.board_short = board["id"], board.get("shortLink", short)
        pending_setup = bind(paths, cfg, client, board, takeover, ask, say)
        saved_prefix = None
        if old is None:
            normalization = pending_setup.get("normalization")
            if isinstance(normalization, bool):
                cfg.normalization = normalization
            prefix_answer = pending_setup.get("list_prefix")
            if isinstance(prefix_answer, str):
                saved_prefix = prefix_answer
        cfg.normalization = ask.yes(messages.INIT_ASK_NORMALIZATION, cfg.normalization)
        tune.ensure_structure(paths.repo)
        old_prefix, list_prefix = ask_list_prefix(paths, ask, saved_prefix)
        binding_path = paths.kankan_dir / PENDING_BINDING
        if old is None:
            atomic_write_json(binding_path, {"board_id": cfg.board_id, "registry_id": cfg.registry_id,
                                             "list_prefix": list_prefix, "normalization": cfg.normalization})
        reader = BoardReader.unbound(client, cfg.board_id)
        snap = reader.snapshot(LIVE)
        ensure_lists(cfg, client, snap, ask, list_prefix=list_prefix, old_list_prefix=old_prefix, paths=paths)
        ensure_labels(cfg, client, snap)
        if list_prefix != old_prefix:
            # renamed before the answer is saved: after a failed rename the next run finds the rest by the old prefix
            for list_id, name in listnames.renames(cfg, reader.snapshot(LIVE), old_prefix, list_prefix):
                client.rename_list(list_id, name)
            tune.write_value(_committed(paths), "list_prefix", list_prefix)
        cfg.kankan_member_id = me["id"]
        warnings += account_warnings(client, cfg)
        ask_settings(paths, ask, say)
        warnings += ensure_integration_branch(paths, cfg, old, ask, say)
        save_config(paths, cfg)
        binding_path.unlink(missing_ok=True)
        gitutil.run(paths.repo, ["config", "kankan.integrationBranch", cfg.integration_branch])
        hook = install_hook(paths)
        if hook:
            warnings.append(hook)
        add_excludes(paths)
        warnings += checked_out_warnings(paths, cfg)
        ask_workflow_defaults(paths, ask, say, cfg.user_branch)
        auditlog.append(paths, "init", board=cfg.board_id, registry=cfg.registry_id)
    # step 13 after the project lock: the cards' inputs (the settings state, the members) take their own locks, some
    # of them outer to the project lock (workflow T§3.4); each helper finds before it creates, so a rerun is harmless
    say(messages.INIT_POPULATING_BOARD)
    from kankan import settings_setup
    from kankan.project import Project
    project = Project.open(paths.repo)
    project.trello.on_rate_limit = None
    for done in (settings_setup.ensure_instructions_card(project, write=True),
                 settings_setup.ensure_alerts_card(project, write=True),
                 settings_setup.ensure_global_card(project, write=True)):
        if done:
            say(done)
    return cfg, warnings
