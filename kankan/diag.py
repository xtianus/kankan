"""Diagnostics and administration: status, claims, reconcile, release, seat recover/remove, purge-remote."""

from __future__ import annotations

import re
import time
from datetime import datetime
from types import SimpleNamespace
from typing import TYPE_CHECKING, AbstractSet, Any, Collection, Dict, List, Optional

from kankan.boardreader import LIVE
from kankan import boardconfig, boardsettings, cardsections, cardsections_feedback, clock, listnames, messages, modelcheck, qapool, seats, workflow
from kankan.adapters import ModelEffort, adapter_types
from kankan.config import qa_list_open
from kankan.seatstate import load_state

if TYPE_CHECKING:
    from kankan.config import Config
    from kankan.project import Project
    from kankan.trello import Card, Snapshot


def _age(created: str) -> int:
    try:
        then = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=clock.now().tzinfo)
    except (TypeError, ValueError):
        return -1
    return int((clock.now() - then).total_seconds())


def _seat_order(name: str) -> tuple[str, int, int]:
    """Seats by type, work seats by number, the Q&A pool after them (the router, then the members by number)."""
    agent_type, suffix = name.rsplit("-", 1)
    return (agent_type, 1, qapool.member_number(name)) if suffix.startswith("qa") else (agent_type, 0, int(suffix))


def status(project: Project) -> dict[str, Any]:
    cfg = project.reload_config()
    adapters = boardsettings.adapters_for(project.paths)
    seat_rows: list[dict[str, Any]] = []
    for name in sorted(cfg.seats, key=_seat_order):
        state = load_state(project.paths, name)
        seat = cfg.seats[name]
        seat_row: dict[str, Any] = {"seat": name, "type": seat.type, "liveness": seats.liveness(project, name),
                                    "launcher_state": state.launcher_state, "task": state.task,
                                    "stop_requested": state.stop_requested, "running_selection": None,
                                    "removing": seat.removing, "remove_error": seat.remove_error}
        # A launcher killed without its shutdown leaves the field behind: only a live seat runs an agent.
        if seat_row["liveness"] == "alive":
            seat_row["running_selection"] = state.running_selection
        adapter = adapters.get(seat.type)
        if adapter is not None and adapter.status is not None:
            seat_row.update(status_last=state.status_last, status_silent=state.status_silent)
        seat_rows.append(seat_row)
    # the Q&A seat implements and reviews nothing: only work seats make a type active
    types = {row["type"] for row in seat_rows if row["liveness"] == "alive" and cfg.seats[row["seat"]].role != "qa"}
    snap = project.board.snapshot(LIVE)
    refs = workflow.card_refs(project)
    reasons = workflow.waiting_reasons(project, snap, refs, types=types)
    waiting: list[dict[str, Any]] = [{"card": card_id, "short": snap.cards[card_id].short,
                "title": qapool.plain_title(project.paths, snap.cards[card_id]),
                "reason": reason} for card_id, reason in sorted(reasons.items(), key=lambda i: snap.cards[i[0]].pos)]
    for row in waiting:
        if row["reason"] == "invalid_headings":  # card instructions T§23.3
            parsed = cardsections.parse(snap.cards[row["card"]].desc, adapter_types(project.paths))
            row["problems"] = cardsections.problems_text(parsed.problems)
    settings_state = boardconfig.load(project.paths)
    values = boardconfig._values(settings_state, boardconfig.schema(adapters, boardconfig.roles(project.paths)))
    settings = {}
    for role, value in values.items():
        record = settings_state.settings.get(role, {})
        card_record = settings_state.cards.get(record.get('card_id'), {})
        checks = {}
        for name, pair in value.items():
            if name in adapters:
                result = modelcheck.cached(adapters[name], pair)
                checks[name] = {'status': result.status if result else 'unchecked',
                                'message': result.message if result else '', 'retry_at': result.retry_at if result else None}
        settings[role] = {'value': boardconfig.encode(value), 'card_id': record.get('card_id'),
                          'structural_error': card_record.get('structural') or bool(record.get('invalid')),
                          'probe_failures': card_record.get('probes', {}), 'checks': checks}
    for row in waiting:
        if row['reason'].startswith('model_check_'):
            role = 'implementation' if snap.cards[row['card']].list_id == cfg.backlog else 'review'
            row['model_checks'] = settings[role]['checks']
    settings_list = cfg.settings_list
    available = settings_list is not None and settings_list in snap.lists and not snap.lists[settings_list].closed
    from kankan import login
    login_state = login.status_lines(project)
    for row in seat_rows:  # agentlogin F§8
        if row["type"] in login_state["logged_out"]:
            row["login"] = messages.STATUS_LOGGED_OUT.format(since=login.human(login_state["logged_out"][row["type"]]))
        elif login_state["paused"]:
            row["login"] = messages.STATUS_WAITING_LOGIN
        elif row["type"] in login_state["expiring"]:
            warning = login_state["expiring"][row["type"]]
            row["login"] = messages.STATUS_LOGIN_EXPIRES.format(left=warning["left"], seen=login.human(warning["seen_at"]))
    return {"seats": seat_rows, "waiting": waiting, "qa": _qa_status(project, seat_rows, snap, refs, reasons),
            "login": login_state,
            "branches": branch_divergence(project), 'settings': settings,
            'settings_warning': None if available else messages.SETTINGS_MISSING_LIST,
            'settings_errors': [{'card_id': ident, 'name': record.get('key'), 'structural': record.get('structural', []),
                                 'probe_failures': record.get('probes', {})}
                                for ident, record in settings_state.cards.items() if record.get('invalid')]}


def _qa_status(project: Project, seat_rows: list[dict[str, Any]], snap: Snapshot, refs: dict[str, RefValue],
               reasons: dict[str, str]) -> dict[str, Any] | None:
    """The Q&A seat, its active card and turn, the number of other cards in ``Q&A`` and a warning (questions F§22.2);
    None when no Q&A seat and no ``Q&A`` list are configured."""
    cfg = project.cfg
    seat = cfg.qa_seat()
    if seat is None and cfg.qa_list is None:
        return None
    row = next((r for r in seat_rows if r["seat"] == seat), None)
    active = next((value for value in refs.values() if value.meta.get("phase") == "qa"
                   and value.meta.get("owner") == seat), None) if seat else None
    card = active.meta["card"] if active else None
    task = (row or {}).get("task") or {}
    turn = task.get("turn") if task.get("kind") == "qa" and task.get("card") == card and card else None
    queue = sum(1 for c in snap.cards.values() if c.list_id == cfg.qa_list and not c.closed and c.id != card) \
        if cfg.qa_list else 0
    if not qa_list_open(cfg, snap.lists):
        warning = messages.QA_LIST_MISSING
    elif any(reason == "no_qa_seat" for reason in reasons.values()):
        warning = messages.QA_CARDS_WAIT
    else:
        warning = None
    rows = {r["seat"]: r for r in seat_rows}
    pool = [_pool_row(project, name, rows.get(name) or {}, snap, refs) for name in qapool.pool_seats(cfg)]
    return {"seat": seat, "liveness": row["liveness"] if row else None,
            "launcher_state": row["launcher_state"] if row else None, "card": card,
            "short": active.meta.get("short") if active else None, "turn": turn, "queue": queue, "warning": warning,
            "pool": pool, "waiting_cards": _qa_waiting_cards(project, snap, refs, rows)}


def _pool_row(project: Project, seat: str, row: dict[str, Any], snap: Snapshot,
              refs: dict[str, RefValue]) -> dict[str, Any]:
    """A seat of the Q&A pool: its card (``qa`` ref), launcher state and prompt cache (qapool T§29.11)."""
    value = next((v for v in refs.values() if v.meta.get("phase") == "qa" and v.meta.get("owner") == seat), None)
    card_id = value.meta.get("card") if value else None
    card = snap.cards.get(card_id) if card_id else None
    when, exact = qapool.expiry(project, seat)
    warm = when is not None and when > time.time()
    return {"seat": seat, "liveness": row.get("liveness"), "launcher_state": row.get("launcher_state"),
            "card": card_id, "short": value.meta.get("short") if value else None,
            "title": qapool.plain_title(project.paths, card) if card else None,
            "cache": "warm" if warm else "cold", "expires_at": when,
            "until": time.strftime("%H:%M", time.localtime(when)) if warm else None, "exact": exact}


def _qa_waiting_cards(project: Project, snap: Snapshot, refs: dict[str, RefValue],
                      rows: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The open cards of ``Q&A`` without ``HOLD`` needing an agent, in wait-key order (qapool T§29.5 step 3)."""
    cfg = project.cfg
    if not cfg.qa_list:
        return []
    pool = set(qapool.pool_seats(cfg))
    record = qapool.load_record(project.paths)
    result = []
    for card in snap.cards.values():
        if card.list_id != cfg.qa_list or card.closed or cfg.label_hold in card.label_ids:
            continue
        value = refs.get(card.id)
        owner = value.meta.get("owner") if value is not None and value.meta.get("phase") == "qa" else None
        holder_alive = owner in pool and (rows.get(owner) or {}).get("liveness") == "alive"
        entry = record.get(card.id) or qapool.blank_entry()
        if qapool.needs_agent(entry, value, holder_alive, blank=workflow.no_description(card)):
            result.append({"card": card.id, "short": card.short, "title": qapool.plain_title(project.paths, card),
                           "wait_key": qapool.wait_key(card.id, entry)})
    return sorted(result, key=lambda item: (qa._when(item["wait_key"]), item["card"]))


def branch_divergence(project: Project | SimpleNamespace) -> dict[str, Any]:
    """How far the integration branch and the user branch diverge, in commits (spec §12.5)."""
    cfg, repo = project.cfg, project.paths.repo
    integration, user = cfg.integration_branch, cfg.user_branch
    result: dict[str, Any] = {"integration": integration, "user": None, "ahead": None, "behind": None,
              "oldest_unmerged_integration": None}
    if integration == user or not gitutil.rev(repo, f"refs/heads/{integration}") or \
            not gitutil.rev(repo, f"refs/heads/{user}"):
        return result
    counts = gitutil.out(repo, ["rev-list", "--left-right", "--count", f"refs/heads/{integration}...refs/heads/{user}"])
    ahead, behind = (int(n) for n in counts.split())
    dates = gitutil.out(repo, ["log", "--first-parent", "--merges", "--format=%cI",
                               f"refs/heads/{user}..refs/heads/{integration}"]).splitlines()
    result.update(user=user, ahead=ahead, behind=behind, oldest_unmerged_integration=dates[-1] if dates else None)
    return result


def status_text(data: dict[str, Any]) -> str:
    lines = []
    login_state = data.get("login") or {}
    if login_state.get("paused"):
        lines.append(messages.STATUS_PAUSED.format(types=", ".join(login_state["paused"])))
    for name, ends in (login_state.get("attempts") or {}).items():
        lines.append(messages.STATUS_LOGIN_ATTEMPT.format(type=name, ends=ends))
    lines.append("Seats:")
    if not data["seats"]:
        lines.append("  (none)")
    for row in data["seats"]:
        task = row["task"]
        task_text = f"{task['kind']} {task['short']}" if task else "-"
        running = row.get('running_selection')
        if running:
            task_text += messages.STATUS_RUNNING.format(**running)
        if row.get("status_silent"):
            task_text += messages.STATUS_CHANNEL_SILENT
        elif last := row.get("status_last"):
            task_text += messages.STATUS_CHANNEL_LAST.format(
                status=last["status"], age=max(0, int(time.time() - last["at"])))
        stop = " (stop requested)" if row["stop_requested"] else ""
        if row["stop_requested"] and row["launcher_state"] == "limited" and task:  # stuckseat F§4
            stop = messages.STATUS_LIMIT_STOP.format(seat=row["seat"])
        if row.get("removing"):
            stop += f" removing ({row['removing']})"
        login_text = f" {row['login']}" if row.get("login") else ""
        lines.append(f"  {row['seat']:<10} {row['liveness']:<11} {row['launcher_state']:<13} {task_text}{stop}{login_text}")
        if row.get("remove_error"):
            lines.append(f"    {messages.STATUS_REMOVE_ERROR.format(error=row['remove_error'], seat=row['seat'])}")
    branches = data.get("branches") or {}
    if branches.get("user"):
        lines.append(f"Branches: {branches['integration']} is {branches['ahead']} commits ahead / "
                     f"{branches['behind']} behind {branches['user']}")
    lines.append("Waiting cards:")
    if not data["waiting"]:
        lines.append("  (none)")
    for row in data["waiting"]:
        problems = f": {row['problems']}" if row.get("problems") else ""
        lines.append(f"  {row['short']}  {row['reason']:<16} {row['title']}{problems}")
    if data.get('settings'):
        lines.append(messages.STATUS_SETTINGS)
        for role, record in data['settings'].items():
            value = {name: ModelEffort(**pair) for name, pair in record['value'].items()}
            lines.append(messages.STATUS_SETTING.format(role=role, values=boardconfig.display(value),
                         error=' (Error)' if record['structural_error'] or record['probe_failures'] else ''))
            for name, check in record['checks'].items():
                if check['status'] != 'passed':
                    lines.append(f"    {name}: {check['status']} {check['message']}" + (f" (retry at {check['retry_at']})" if check['retry_at'] else ''))
        if data.get('settings_warning'):
            lines.append('  ' + data['settings_warning'])
    qa_row = data.get("qa")
    if qa_row:
        if qa_row["seat"]:
            lines.append(messages.STATUS_QA.format(seat=qa_row["seat"], liveness=qa_row["liveness"],
                                                   state=qa_row["launcher_state"] or "-",
                                                   card=qa_row["short"] or "-", queue=qa_row["queue"]))
        else:
            lines.append(messages.STATUS_QA_NONE.format(queue=qa_row["queue"]))
        if qa_row["warning"]:
            lines.append(qa_row["warning"])
        if qa_row.get("pool"):
            lines.append(messages.STATUS_QA_POOL)
        for seat in qa_row.get("pool") or []:
            card = f"{seat['short']} {seat['title']}" if seat["short"] and seat["title"] else seat["short"] or "-"
            cache = messages.STATUS_QA_WARM.format(time=seat["until"], kind="exact" if seat["exact"] else "estimated") \
                if seat["cache"] == "warm" else messages.STATUS_QA_COLD
            lines.append(messages.STATUS_QA_POOL_SEAT.format(seat=seat["seat"], liveness=seat["liveness"] or "-",
                                                             state=seat["launcher_state"] or "-", card=card,
                                                             cache=cache))
        if qa_row.get("waiting_cards"):
            lines.append(messages.STATUS_QA_WAITING)
        for card in qa_row.get("waiting_cards") or []:
            lines.append(messages.STATUS_QA_WAITING_CARD.format(**card))
    return "\n".join(lines)


def claims(project: Project) -> list[dict[str, Any]]:
    rows = []
    for card_id, value in sorted(workflow.card_refs(project).items()):
        meta = value.meta
        rows.append({"card": card_id, "short": meta.get("short"), "phase": meta.get("phase"),
                     "owner": meta.get("owner"), "age_s": _age(meta.get("created", "")), "branch": meta.get("branch")})
    return rows


def claims_text(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return "No card refs."
    return "\n".join(f"{r['short']}  {r['phase']:<12} {r['owner'] or '-':<10} {r['age_s']:>7}s  {r['branch']}"
                     for r in rows)


# ---------------------------------------------------------------------- reconcile
from dataclasses import asdict, dataclass  # noqa: E402

from kankan import attachments, auditlog, cards, deps, gitutil, labels, qa, worktrees  # noqa: E402
from kankan.config import check_registry, project_lock, read_json, atomic_write_json  # noqa: E402
from kankan.errors import KankanError  # noqa: E402
from kankan.refstore import CARD_PREFIX, RefValue, card_ref  # noqa: E402

LABEL_AGE_HOURS = 24


@dataclass
class Issue:
    kind: str
    subject: str
    detail: str
    fixed: bool = False


SEAT_LIST_RE = re.compile(r"^([a-z]+-[0-9]+) · (In Progress|Implemented|Review)$")


def seat_list_match(cfg: Optional[Config], name: str) -> Optional[re.Match[str]]:
    """Match a seat list's name with any known prefix (``listnames.base_names``)."""
    return next((m for base in listnames.base_names(cfg, name) if (m := SEAT_LIST_RE.match(base))), None)


def stranded_lists(cfg: Config, snap: Snapshot) -> dict[str, str]:
    """Open seat lists (registered, or named like one: takeover T§25.2) by list id, with their seat name."""
    result = {}
    for list_id, seat in cfg.seat_lists().items():
        lst = snap.lists.get(list_id)
        if lst is not None and not lst.closed:
            result[list_id] = seat
    for lst in snap.lists.values():
        match = seat_list_match(cfg, lst.name)
        if match and not lst.closed and lst.id not in result:
            result[lst.id] = match.group(1)
    return result


def _blocked_worktree_shorts(project: Project) -> set[str]:
    shorts = set()
    for entry in worktrees.worktree_list(project.paths.repo):
        name = entry.get("worktree", "").rsplit("/", 1)[-1]
        if name.startswith("blocked-"):
            shorts.add(name[len("blocked-"):])
    return shorts


def stranded_cards(project: Project, snap: Snapshot, refs: Collection[str], liveness: dict[str, str],
                   *, alive_too: bool = False) -> list[tuple[Card, str, str]]:
    """Open cards without a ref left in the list of a seat that is not alive (any seat with ``alive_too``, for the
    report), or in ``Blocked`` without a ``blocked-`` worktree (takeover F§25.3): ``(card, list name, issue kind)``."""
    cfg = project.cfg
    lists = stranded_lists(cfg, snap)
    blocked = _blocked_worktree_shorts(project)
    result = []
    for card in sorted(snap.cards.values(), key=lambda c: c.pos):
        if card.closed or card.id in refs:
            continue
        if card.list_id in lists:
            if alive_too or liveness.get(lists[card.list_id]) != "alive":
                result.append((card, snap.lists[card.list_id].name, "card_without_ref"))
        elif card.list_id == cfg.blocked and card.short not in blocked:
            result.append((card, snap.lists[card.list_id].name if card.list_id in snap.lists else "Blocked",
                           "blocked_without_ref"))
    return result


def _fix_stranded(project: Project) -> list[Issue]:
    """Move stranded cards to the top of ``Backlog`` with a comment, re-checking refs and seats under the lock."""
    fixed: List[Issue] = []
    # called under the project lock: fresh refs (malformed ones count as present) and lock-free liveness probes
    refs = {ref[len(CARD_PREFIX):]: True for ref in project.refs.list_raw(CARD_PREFIX)}
    liveness = {name: seats._liveness(project, name) for name in project.reload_config().seats}
    snap = project.board.snapshot(LIVE)
    for card, list_name, _ in stranded_cards(project, snap, refs, liveness):
        try:
            project.trello.move_card(card.id, project.cfg.backlog, "top")
            project.trello.add_comment(card.id, messages.STRANDED_MOVED.format(list=list_name),
                                       f"stranded-{card.id}-{card.list_id}")
        except KankanError as err:
            project.log("stranded_move_failed", card=card.id, error=err.message)
            continue
        project.log("stranded_card_moved", card=card.id, list=list_name)
        fixed.append(Issue("stranded_card_moved", card.id, f"{card.short} moved from {list_name} to Backlog", True))
    return fixed


def _fix_parked(project: Project) -> list[Issue]:
    """Under the project lock: accept where the user put the ``parked`` cards whose move is done (§10.4), from
    fresh refs and a live snapshot."""
    fixed: List[Issue] = []
    snap = project.board.snapshot(LIVE)
    for ref, value in cards.parse_refs(project).items():
        if isinstance(value, KankanError):
            continue
        card_id = ref[len(CARD_PREFIX):]
        card = snap.cards.get(card_id)
        target = value.meta.get("target_list")
        if cards.settle_parked(project, ref, value, card):
            assert card is not None
            fixed.append(Issue("parked_target_cleared", card_id,
                               f"{card.short} stays in {_list_name(snap, card.list_id)} (expected {_list_name(snap, target)})",
                               True))
    return fixed


def _list_name(snap: Snapshot, list_id: str | None) -> str:
    lst = snap.lists.get(list_id) if list_id else None
    return lst.name if lst is not None else str(list_id)


def _mismatch_memory(project: Project) -> dict[str, str]:
    memory: dict[str, str] = read_json(project.paths.kankan_dir / "reconcile.json", {}) or {}
    return memory


def reconcile(project: Project, fix: bool = False, *, record: bool = True) -> list[Issue]:
    """Report inconsistencies (§15.3); with ``fix`` repair only the certain cases."""
    cfg = project.reload_config()
    issues: List[Issue] = []
    snap = project.board.snapshot(LIVE)
    try:
        check_registry(cfg, snap.desc)
    except KankanError as err:
        issues.append(Issue("registry_invalid", cfg.board_short, err.message))
    raw = project.refs.list_raw(CARD_PREFIX)
    refs: Dict[str, RefValue] = {}
    for ref, (oid, kind, body) in raw.items():
        card_id = ref[len(CARD_PREFIX):]
        try:
            refs[card_id] = project.refs._parse(ref, oid, kind, body)
        except KankanError as err:
            issues.append(Issue("malformed_blob", card_id, err.message))
    liveness = {name: seats.liveness(project, name) for name in cfg.seats}
    # card refs against lists
    memory = _mismatch_memory(project)
    seen_now = {}
    fetched: dict[str, Card | None] = {}
    qa_ended = set()
    for card_id, value in refs.items():
        meta = value.meta
        card = snap.cards.get(card_id)
        if card is None:
            card = fetched.setdefault(card_id, project.board.card(card_id, LIVE))
        if meta.get("phase") == cards.Phase.QA.value:
            owner = meta.get("owner")
            if owner not in cfg.seats:  # a seat removed while it held the conversation (questions T§22.2)
                issues.append(Issue("qa_owner_unregistered", card_id,
                                    messages.QA_OWNER_UNREGISTERED.format(owner=meta.get("owner"))))
            # questions T§22.3: a conversation whose card left Q&A ends at its seat; reported only without one
            if (card is None or card.closed or card.list_id != cfg.qa_list) \
                    and (owner is None or liveness.get(owner) != "alive"):
                qa_ended.add(card_id)
                issues.append(Issue("qa_conversation_ended", card_id,
                                    f"the card left Q&A and seat {meta.get('owner')} is not alive"))
            continue
        if card is None:
            issues.append(Issue("ref_of_deleted_card", card_id, f"phase {meta.get('phase')}, cause {meta.get('cause')}"))
            continue
        if card.closed:
            issues.append(Issue("ref_of_archived_card", card_id, f"phase {meta.get('phase')}"))
            continue
        if card.board_id and card.board_id != cfg.board_id:
            issues.append(Issue("ref_of_moved_card", card_id, f"phase {meta.get('phase')}, card is on another board"))
            continue
        target = meta.get("target_list")
        if target and card.list_id != target:
            key = f"{card_id}:{value.oid}"
            seen_now[key] = memory.get(key, clock.iso(clock.now()))
            if key in memory:
                issues.append(Issue("phase_list_mismatch", card_id,
                                    f"phase {meta.get('phase')} expects list {target}, card is in {card.list_id}"))
    if record:
        atomic_write_json(project.paths.kankan_dir / "reconcile.json", seen_now)
    for card, list_name, kind in stranded_cards(project, snap, refs, liveness, alive_too=True):
        issues.append(Issue(kind, card.id, f"{card.short} is in {list_name} without a claim"))
    # Done cards
    merged = {m["card"] for m in _all_merges(project)}
    qa_cards = qa.recorded(project.paths)
    for card in snap.cards.values():
        if card.list_id == cfg.done:
            if card.id in refs or card.id in qa_cards:
                pass
            elif card.short not in merged:
                issues.append(Issue("done_without_merge", card.id, f"{card.short} has no Kankan-Card merge on the integration branch"))
    # seats
    for name, state in liveness.items():
        if state == "dead":
            issues.append(Issue("dead_seat", name, "registered seat whose holder died"))
        elif state == "unavailable":
            issues.append(Issue("seat_unavailable", name, "processes of the dead session survive"))
        seat_cfg = cfg.seats[name]
        if seat_cfg.role == "qa":
            continue
        for list_id in (seat_cfg.in_progress, seat_cfg.implemented, seat_cfg.review):
            lst = snap.lists.get(list_id)
            if lst is None or lst.closed:
                issues.append(Issue("seat_without_lists", name, f"list {list_id} is archived or missing"))
                break
    # dependencies
    for card in snap.cards.values():
        if card.list_id == cfg.backlog and deps.dependencies(card):
            try:
                result = deps.dep_status(project, snap, card)
            except KankanError as err:
                result = deps.DepStatus(False, [], [("?", err.message)])
            for short, reason in result.problems:
                issues.append(Issue("unsatisfiable_dependency", card.id, f"{card.short} -> {short}: {reason}"))
    # branches and blocked worktrees
    shorts = {meta.meta.get("short") for meta in refs.values()} | {c.short for c in snap.cards.values()}
    for short in sorted(s for s in shorts if s):
        found = worktrees.find_branches(project.paths.repo, short)
        if len(found) > 1:
            issues.append(Issue("multiple_branches", short, ", ".join(found)))
    blocked_shorts = {c.short for c in snap.cards.values() if c.list_id == cfg.blocked}
    for entry in worktrees.worktree_list(project.paths.repo):
        path = entry.get("worktree", "")
        name = path.rsplit("/", 1)[-1]
        if name.startswith("blocked-") and name[len("blocked-"):] not in blocked_shorts:
            issues.append(Issue("stale_blocked_worktree", path, "its card is no longer in Blocked"))
    # attachment directories of cards without a ref
    ref_shorts = {value.meta.get("short") for value in refs.values()}
    for name in attachments.directories(project.paths):
        if name not in ref_shorts:
            issues.append(Issue("attachment_dir_without_ref", name, "no card ref has this shortLink"))
    # Q&A conversation directories no ref names
    ref_conversations = {value.meta.get("conversation") for value in refs.values()}
    for name in qa.conversations(project.paths):
        if name not in ref_conversations:
            issues.append(Issue("qa_conversation_dir_without_ref", name, "no card ref names this conversation"))
    # old Error/Question labels, only while the card still has them: the user may have removed them
    limit = LABEL_AGE_HOURS * 3600
    for name in cfg.seats:
        for card_id, causes in load_state(project.paths, name).label_causes.items():
            for label_id, entry in causes.items():
                if label_id in (cfg.label_error, cfg.label_question) and _age(entry.get("at", "")) > limit:
                    card = snap.cards.get(card_id)
                    if card is None:
                        card = fetched.setdefault(card_id, project.board.card(card_id, LIVE))
                    if card is None or label_id not in card.label_ids:
                        continue
                    issues.append(Issue("old_label", card_id, f"{entry.get('cause')} since {entry.get('at')}"))
    for card_id, feedback in cardsections_feedback.load(project.paths)["cards"].items():
        written = feedback.get("error_write_started") or feedback.get("error_confirmed")
        if feedback.get("owned_error") and written and _age(feedback.get("at", "")) > limit:
            issues.append(Issue("old_label", card_id, f"sections since {feedback.get('at')}"))
    # push failures
    if cfg.push_main:
        remote_main = gitutil.rev(project.paths.repo, f"refs/remotes/origin/{cfg.integration_branch}")
        for event in auditlog.read(project.paths):
            if event.get("event") == "push_failed" and event.get("merge"):
                if not remote_main or not gitutil.is_ancestor(project.paths.repo, event["merge"], remote_main):
                    issues.append(Issue("push_failed", event["merge"], "the merge is not on origin"))
    for path in worktrees.main_checked_out(project.paths.repo, cfg.integration_branch):
        issues.append(Issue("main_checked_out", str(path), f"{cfg.integration_branch} is checked out"))
    # answer-record entries of archived or deleted cards (qapool T§29.5 step 3), read outside every lock
    answer_gone = _answer_record_gone(project, snap, fetched)
    for card_id, detail in answer_gone.items():
        issues.append(Issue("qa_answer_record_stale", card_id, detail))
    if fix:
        issues += _fix(project, snap, refs, liveness, qa_ended, answer_gone)
    return issues


def _answer_record_gone(project: Project, snap: Snapshot, fetched: dict[str, Card | None]) -> dict[str, str]:
    """The answer-record entries whose card is archived or deleted, one card read each for the cards missing from
    the board snapshot, as ``{card_id: detail}``."""
    gone = {}
    for card_id in sorted(qapool.load_record(project.paths)):
        card = snap.cards.get(card_id)
        if card is None:
            try:
                card = fetched[card_id] if card_id in fetched else project.board.card(card_id, LIVE)
            except KankanError as err:
                project.log("qa_answer_record_read_failed", card=card_id, error=err.message)
                continue
            fetched[card_id] = card
        if card is None or card.closed:
            gone[card_id] = "the card was deleted" if card is None else "the card is archived"
    return gone


def _all_merges(project: Project) -> list[dict[str, str]]:
    from kankan.integrate import merges_on_main
    return merges_on_main(project.paths.repo, project.cfg.integration_branch, 100000)


def _fix(project: Project, snap: Snapshot, refs: dict[str, RefValue], liveness: dict[str, str],
         qa_ended: AbstractSet[str] = frozenset(), answer_gone: dict[str, str] | None = None) -> list[Issue]:
    fixed: List[Issue] = []
    cfg = project.cfg
    gone = _qa_record_gone(project, snap)
    with project_lock(project.paths):
        for card_id, value in refs.items():
            meta = value.meta
            owner = meta.get("owner")
            if owner and liveness.get(owner) == "alive":
                continue
            if card_id in qa_ended:
                if project.refs.delete(f"{CARD_PREFIX}{card_id}", value.oid):
                    fixed.append(Issue("qa_conversation_ref_deleted", card_id, "the card left Q&A", True))
                continue
            card = snap.cards.get(card_id)
            if meta.get("phase") == "integrated" and card is not None and card.list_id == cfg.done:
                if cards.delete_integrated_ref(project, f"{CARD_PREFIX}{card_id}", value):
                    fixed.append(Issue("integrated_ref_deleted", card_id, "card already in Done", True))
            elif cards.parked_ref_can_be_pruned(value) and card is None:
                # F§15.3: the snapshot holds only open cards; read live under the lock (T§28.8)
                live = project.board.card(card_id, LIVE)
                reason = cards.gone_card_reason(cfg, live)
                if reason and cards.delete_card_ref(project, f"{CARD_PREFIX}{card_id}", value):
                    fixed.append(Issue(f"{reason}_card_ref_deleted", card_id, f"parked ref removed ({reason})", True))
        fixed += _fix_parked(project)
        fixed += _fix_stranded(project)
        fixed += _fix_attachment_dirs(project)
        fixed += _fix_qa_record(project, gone)
        answer_gone = answer_gone or {}
        for card_id in qapool.drop(project, answer_gone):  # the answer-record lock after the project lock (T§29.4)
            fixed.append(Issue("qa_answer_record_entry_removed", card_id, answer_gone[card_id], True))
        fixed += _fix_conversation_dirs(project)
        for label_id in labels.gc_resume_labels(project):
            fixed.append(Issue("resume_label_deleted", label_id, "unused or expired", True))
        snap = project.board.snapshot(LIVE)
        for card in snap.cards.values():
            if card.list_id != cfg.done:
                continue
            card_ref_value = refs.get(card.id)
            if card_ref_value is not None and card_ref_value.meta.get("owner") \
                    and liveness.get(card_ref_value.meta["owner"]) == "alive":
                continue
            for label_id in labels.kankan_label_ids(project, card, snap.labels):
                project.trello.remove_label(card.id, label_id)
                fixed.append(Issue("done_label_removed", card.id, label_id, True))
    project.log("reconcile_fix", fixed=len(fixed))
    return fixed


def _fix_attachment_dirs(project: Project) -> list[Issue]:
    """Under the project lock: delete the attachment directories of cards without a ref. Deletes nothing when a
    ref is malformed or has no valid shortLink (its directory could be wrongly taken for an orphan)."""
    current = cards.parse_refs(project)
    shorts = set()
    for value in current.values():
        short = None if isinstance(value, KankanError) else value.meta.get("short")
        if not attachments._valid_short(short):
            project.log("attachment_fix_skipped", reason="a card ref is malformed or has no valid shortLink")
            return []
        shorts.add(short)
    return [Issue("attachment_dir_deleted", name, "no card ref has this shortLink", True)
            for name in attachments.directories(project.paths)
            if name not in shorts and attachments._valid_short(name) and attachments.discard(project.paths, name)]


def _qa_record_gone(project: Project, snap: Snapshot) -> dict[str, tuple[str, str | None]]:
    """Without the project lock: the ``qa.json`` entries whose card is archived or deleted, one card read each for
    the cards missing from the board snapshot, as ``{card_id: (detail, ref oid before the read)}``."""
    gone = {}
    for card_id in sorted(qa.recorded(project.paths) - set(snap.cards)):
        try:
            before = project.refs.read(card_ref(card_id))
            card = project.board.card(card_id, LIVE)
        except KankanError as err:
            project.log("qa_record_read_failed", card=card_id, error=err.message)
            continue
        if card is None or card.closed:
            gone[card_id] = ("the card was deleted" if card is None else "the card is archived",
                             before.oid if before else None)
    return gone


def _fix_qa_record(project: Project, gone: dict[str, tuple[str, str | None]]) -> list[Issue]:
    """Under the project lock: drop the ``qa.json`` entries of cards claimed for implementation since (an
    ``impl``, ``implemented``, ``review`` or ``integrated`` ref), and of the archived or deleted cards found by
    ``_qa_record_gone`` whose card ref did not change since (questions T§22.2)."""
    current = workflow.card_refs(project)
    claimed = {"impl", "implemented", "review", "integrated"}
    fixed = []
    for card_id in sorted(qa.recorded(project.paths)):
        value = current.get(card_id)
        if value is not None and value.meta.get("phase") in claimed:
            detail = f"the card holds a {value.meta.get('phase')} ref"
        elif card_id in gone:
            try:
                now = project.refs.read(card_ref(card_id))
            except KankanError:
                continue
            detail, before = gone[card_id]
            if (now.oid if now else None) != before:
                continue  # changed during the read: decided at the next run
        else:
            continue
        qa.record_remove(project.paths, card_id)
        fixed.append(Issue("qa_record_entry_removed", card_id, detail, True))
    return fixed


def _fix_conversation_dirs(project: Project) -> list[Issue]:
    """Under the project lock: delete the conversation directories no card ref names. Deletes nothing when a
    ref is malformed (its conversation could be wrongly taken for an orphan)."""
    names = set()
    for value in cards.parse_refs(project).values():
        if isinstance(value, KankanError):
            project.log("qa_conversation_fix_skipped", reason="a card ref is malformed")
            return []
        names.add(value.meta.get("conversation"))
    return [Issue("qa_conversation_dir_deleted", name, "no card ref names this conversation", True)
            for name in qa.conversations(project.paths)
            if name not in names and qa.valid_conversation(name) and qa.discard_conversation(project.paths, name)]


def issues_text(issues: list[Issue]) -> str:
    if not issues:
        return "No issues found."
    return "\n".join(f"{'fixed ' if i.fixed else ''}{i.kind}: {i.subject} — {i.detail}" for i in issues)


def issues_data(issues: list[Issue]) -> list[dict[str, Any]]:
    return [asdict(i) for i in issues]


# ---------------------------------------------------------------------- administration
from kankan import messages  # noqa: E402
from kankan.cards import AdminActor, CardMeta, Phase, transition  # noqa: E402
from kankan.errors import Status  # noqa: E402
from kankan.refstore import seat_ref, validate_seat  # noqa: E402


def _find_ref(project: Project, card: str) -> tuple[str, RefValue]:
    for card_id, value in workflow.card_refs(project).items():
        if card in (card_id, value.meta.get("short")):
            return card_id, value
    raise KankanError(Status.INELIGIBLE, f"no card ref for {card}")


def release_force(project: Project, card: str) -> dict[str, str]:
    """Bring a card's ref to ``parked`` (cause admin_release); the card stays where it is."""
    with project_lock(project.paths):
        card_id, value = _find_ref(project, card)
        trello_card = project.board.card(card_id, LIVE) or workflow._gone_card(card_id, value.meta)
        new = CardMeta.from_dict(value.meta).evolve(phase=Phase.PARKED.value, owner=None, session=None,
                                                    cause="admin_release", target_list=None)
        transition(project, AdminActor("release --force"), trello_card, value, new, messages.ADMIN_RELEASED)
        project.log("admin_release", card=card_id, old_owner=value.meta.get("owner"))
    return {"card": card_id, "phase": "parked"}


def seat_recover(project: Project, seat: str, kill: bool, comment: str | None = None) -> dict[str, str | bool]:
    """Recover a seat that is alive but stuck: its session loses ownership (and is killed with ``kill``).

    ``comment`` replaces the default card comment template (``kankan stop --force``: stopall T§24.5)."""
    validate_seat(seat)
    with project_lock(project.paths):
        value = project.refs.read(seat_ref(seat))
        survivors = seats.recover_dead(project, seat, kill_alive=True) if kill else []
        if survivors:
            raise KankanError(Status.NEEDS_ACTION, f"processes of {seat} survive: {survivors}", {"pids": survivors})
        if value is not None and not project.refs.delete(seat_ref(seat), value.oid):
            raise KankanError(Status.INELIGIBLE, f"the ref of {seat} changed meanwhile; retry")
        for card in seats.owned_cards(project, seat, ("impl", "review", "qa")):
            try:
                project.trello.add_comment(card.meta["card"], (comment or messages.ADMIN_SEAT_RECOVERED).format(seat=seat),
                                           f"{'stop-force' if comment else 'admin-recover'}-{value.oid if value else 'none'}")
            except KankanError as err:
                project.log("comment_failed", error=err.message)
        project.log("admin_seat_recover", seat=seat, kill=kill)
    return {"seat": seat, "killed": kill}


def purge_remote(project: Project, remote: str = "origin") -> dict[str, str | list[str]]:
    """Delete refs/agent-* published by mistake (bypassing the local pre-push hook)."""
    out = gitutil.out(project.paths.repo, ["ls-remote", remote, "refs/agent-*"], timeout=120)
    deleted = []
    for line in out.splitlines():
        ref = line.split("\t", 1)[1] if "\t" in line else ""
        if ref.startswith("refs/agent-"):
            gitutil.run(project.paths.repo, ["push", "--no-verify", "-q", remote, "--delete", ref], timeout=120)
            deleted.append(ref)
    project.log("purge_remote", remote=remote, deleted=deleted)
    return {"remote": remote, "deleted": deleted}
