"""A version-1 board and clone, built with version 1's own code, for the tests of `kankan migrate`, `doctor`,
`destroy`, `status` and `stop` on a board that version 0.2 has not migrated yet (operations technical §3).

The lists carry the names version 1's ``init`` and seats give them: the default prefix `kk: ` before `Backlog`, `Done`,
`Blocked`, `Q&A`, `kankan` and each seat's `<seat> · In Progress`, `<seat> · Implemented` and `<seat> · Review` (the
specification calls these `In Progress <seat>`, `Implemented <seat>` and `Review <seat>`)."""

from dataclasses import dataclass, field

from kankan import boardsettings, gitutil, qa, seats, settings_setup, worktrees
from kankan.boardreader import LIVE
from kankan.cards import AdminActor, CardMeta, Phase, transition
from kankan.project import Project
from kankan.seatstate import update_state
from tests.helpers import add_qa_list, add_questions_seed, bind_project

WORK_SEATS = {"claude-1": "claude", "codex-1": "codex"}
QA_SEAT = ("claude-qa", "claude")
PREFIX = "kk: "  # version 1's default list prefix
FIXTURE = AdminActor("v1-board-fixture")


@dataclass
class V1Board:
    """The version-1 project and what the fixture put on its board."""
    project: Project  # version 1's project (``kankan.project.Project``), config.json without ``schema``
    fake_board: dict
    seats: dict = field(default_factory=dict)  # seat -> agent type, the Q&A seat included
    cards: dict = field(default_factory=dict)  # role -> card ID (see ``build_v1_board``)
    branches: dict = field(default_factory=dict)  # role -> card branch


def build_v1_board(repo, fake, monkeypatch, *, seat_refs=True, held=True) -> V1Board:
    """Bind ``repo`` to a version-1 board on ``fake``, as version 1's ``init``, seats and settings leave it.

    - Lists: `kk: Backlog`, `kk: Done`, `kk: Blocked`, `kk: Q&A`, the three lists of each work seat (`claude-1`,
      `codex-1`),
      `kk: kankan` with the setting cards `Implementation Agents`, `Review Agents`, `Q&A Agents` (the Q&A seat
      `claude-qa` is registered) and the `Instructions` and `Alerts` cards. The integration branch is
      `kankan-agents`, the user branch `main`; the registry block has no `board-version` (version 1).
    - Cards (``V1Board.cards``): ``backlog_1`` and ``backlog_2`` in `Backlog` (in that order), ``qa`` in `Q&A` (in the
      questions record), ``implemented`` in `claude-1 · Implemented` (phase ``implemented``, implemented by
      `claude-1`), ``in_progress`` in `codex-1 · In Progress` (phase ``impl``, held by `codex-1`), ``review`` in
      `claude-1 · Review` (phase ``review``, held by `claude-1`, implemented by `codex-1`), ``blocked`` in `Blocked`
      (phase ``parked``, cause ``block``) and ``done`` in `Done` (no record). Each card with a record has its
      branch (``V1Board.branches``), one commit ahead of `kankan-agents`. The records are schema 1, written by
      version 1's ``cards.transition``. Two records have an owner, which `kankan migrate` refuses (operations
      technical §3 step 1); with ``held=False`` the ``in_progress`` and ``review`` cards stay in their lists with
      their branches but without a record, as migrate's step 4 finds cards still in such lists.
    - Seats: each work seat has its worktree and state file and, with ``seat_refs``, the seat ref its stopped
      launcher left behind (no flock held, no live process recorded): the board is quiescent."""
    gitutil.out(repo, ["branch", "kankan-agents", "main"])
    fake_board = fake.add_board("test")
    fake_board["kankan"] = {
        "lists": {name: fake.add_list(fake_board["id"], PREFIX + name)["id"] for name in ("Backlog", "Done", "Blocked")},
        "labels": {name: fake.add_label(fake_board["id"], name, color)["id"]
                   for name, color in (("HOLD", "black"), ("Question", "blue"), ("Error", "red"))}}
    project = bind_project(repo, fake, monkeypatch, board=fake_board, integration_branch="kankan-agents")
    board = V1Board(project=project, fake_board=fake_board)
    add_qa_list(project, fake, name=PREFIX + "Q&A")
    add_questions_seed()
    for seat, agent_type in [*WORK_SEATS.items(), QA_SEAT]:
        seats.ensure_created(project, seat, agent_type)
        board.seats[seat] = agent_type
    settings_setup.ensure(project, boardsettings.adapters_for(project.paths), say=lambda text: None)
    cfg = project.reload_config()

    board.cards["backlog_1"] = fake.add_card(cfg.backlog, "First backlog card")["id"]
    board.cards["backlog_2"] = fake.add_card(cfg.backlog, "Second backlog card")["id"]
    board.cards["qa"] = fake.add_card(cfg.qa_list, "A question")["id"]
    qa.record_add(project.paths, board.cards["qa"])
    board.cards["done"] = fake.add_card(cfg.done, "An integrated card")["id"]

    leases = {seat: seats.acquire(project, agent_type, seat=seat) for seat, agent_type in WORK_SEATS.items()}
    claude, codex = cfg.seats["claude-1"], cfg.seats["codex-1"]
    records = {  # role -> (the actor writing the record, its fields)
        "implemented": (FIXTURE, dict(phase=Phase.IMPLEMENTED.value, implementer="claude-1", implementer_type="claude",
                                      target_list=claude.implemented)),
        "in_progress": (leases["codex-1"], dict(phase=Phase.IMPL.value, owner="codex-1",
                                                session=leases["codex-1"].session, implementer="codex-1",
                                                implementer_type="codex", target_list=codex.in_progress)),
        "review": (leases["claude-1"], dict(phase=Phase.REVIEW.value, owner="claude-1",
                                            session=leases["claude-1"].session, implementer="codex-1",
                                            implementer_type="codex", target_list=claude.review)),
        "blocked": (FIXTURE, dict(phase=Phase.PARKED.value, cause="block", implementer="claude-1",
                                  implementer_type="claude", target_list=cfg.blocked)),
    }
    for role, (actor, fields) in records.items():
        owned = "owner" in fields
        card = project.board.card(fake.add_card(fields["target_list"] if owned and not held else cfg.backlog,
                                                f"The {role.replace('_', ' ')} card")["id"], LIVE)
        branch = worktrees.branch_name(card.short)
        _commit_branch(repo, branch, f"{role} work")
        if held or not owned:
            transition(project, actor, card, None, CardMeta(card=card.id, short=card.short, branch=branch, **fields),
                       None)
        board.cards[role] = card.id
        board.branches[role] = branch

    for seat, lease in leases.items():
        update_state(project.paths, seat, lambda state: setattr(state, "stop_requested", False))
        if seat_refs:
            seats.write_proc(project, seat, reset=True)  # the stopped launcher's record: no live process
            seats._release_fd(lease.fd)  # the flock goes, the seat ref stays, as after a launcher that died
        else:
            seats.release(project, lease)
    return board


def _commit_branch(repo, branch: str, message: str) -> None:
    """Create ``branch`` one empty commit ahead of `kankan-agents`, without touching any checkout."""
    base = gitutil.out(repo, ["rev-parse", "kankan-agents"])
    tree = gitutil.out(repo, ["rev-parse", "kankan-agents^{tree}"])
    commit = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-m", message])
    gitutil.out(repo, ["branch", branch, commit])
