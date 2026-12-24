"""The project the destroy tests of version 0.2 run on (operations F§7, T§7), adapted from ``tests/test_destroy_run.py``:
a clone set up through version 0.2's real ``init`` against the fake board ``Team Board 2`` (URL slug ``old-name``),
with instances, their worktrees, a team review and a blocked worktree, card records, an `integration:` branch kankan
owns, the dispatcher's lease, cards in every kankan list (one archived), `Resume` labels, a foreign list and labels, a
downloaded attachment, a user exclude line and user-level sentinels."""

import os
from pathlib import Path

import pytest

from kankan import gitutil
from kankan.config import user_credentials_path
from kankan.errors import KankanError, Status
from kankan.refstore import Create, card_ref, dispatcher_ref
from kankan import destroy, ibranches, init, instances, teamreview, tune
from kankan.project import Project
from tests.conftest import git
from tests.fakes.fake_trello import KEY, TOKEN
from tests.helpers import NoTmux

NAME = "Team Board 2"
SLUG = "old-name"
DESC = "Intro text.\n\nMore about the team."
SHORT = "Ab12Cd34"
RESUME = "Resume 2026-11-20 10:00"
RESUME_OUTSIDE = "Resume 2026-11-21 11:00"
AGENT_LABELS = ("analysis: claude-opus56-high", "impl: claude-opus56-low", "review: devin-swe21-medium",
                "integ: claude-sonnet56-low")
IMPL = "impl-claude-1"
REVIEW = "review-codex-1"
OWNED = "26-cmsfix"
KANKAN_LISTS = tuple("kk: " + name for name in (
    "Normalization", "Analysis", "Blocked", "kankan", "Implementation", "Review", "Integration", "Done"))


class Full:
    """What ``full_project`` built, for the assertions."""

    def __init__(self, **kw):
        self.__dict__.update(kw)


def answers(*values, default=""):
    queue = list(values)
    return lambda question: queue.pop(0) if queue else default


def put_record(project, card, holder=None):
    """A version-0.2 card record (destroy only lists the refs)."""
    oid = project.refs.write_blob({"schema": 2, "short": card["shortLink"], "holder": holder, "stage": "impl"})
    project.refs.create(card_ref(card["id"]), oid)


def make_full_project(repo, fake, monkeypatch, home):
    monkeypatch.setenv("KANKAN_TRELLO_URL", fake.url)
    monkeypatch.setenv("KANKAN_TRELLO_KEY", KEY)
    monkeypatch.setenv("KANKAN_TRELLO_TOKEN", TOKEN)
    board = fake.add_board(NAME, DESC, url_slug=SLUG)
    cfg, _ = init.init(repo, board["url"], prompt=answers(), say=lambda text: None, interactive=True)
    project = Project.open(repo)
    board_id = cfg.board_id
    lists = cfg.lists
    resume = fake.add_label(board_id, RESUME)["id"]
    resume_outside = fake.add_label(board_id, RESUME_OUTSIDE)["id"]
    hiring = fake.add_label(board_id, "Resume hiring")["id"]
    owned_label = fake.add_label(board_id, f"integration: {OWNED}")["id"]
    ideas = fake.add_list(board_id, "Ideas")["id"]
    ideas_card = fake.add_card(ideas, "an idea")["id"]
    fake.user_label(ideas_card, resume_outside)
    first = fake.add_card(lists["analysis"], "first")["id"]
    fake.user_label(first, resume)
    fake.user_label(first, owned_label)
    fake.add_card(lists["normalization"], "raw")
    fake.add_card(lists["done"], "done")
    archived = fake.add_card(lists["done"], "archived")["id"]
    fake.user_archive(archived)
    fake.add_card(lists["review"], "in review")
    held = fake.add_card(lists["impl"], "in progress")
    put_record(project, held, holder=IMPL)
    for name, agent_type in ((IMPL, "claude-opus55-medium"), (REVIEW, "codex-gpt61sol-high")):
        instances.create(project, name, agent_type)
    impl_wt = instances.ensure_worktree(project, IMPL)
    review_wt = instances.ensure_worktree(project, REVIEW)
    teamreview_wt = teamreview.snapshot(project, REVIEW)
    blocked_wt = project.paths.worktree_root / f"blocked-{SHORT}"
    git(repo, "worktree", "add", "-q", "--detach", str(blocked_wt), "kankan-agents")
    git(repo, "branch", "26kankan-" + SHORT)
    tip = gitutil.rev(repo, "refs/heads/kankan-agents")
    assert ibranches.create(project.refs, OWNED, tip, [])
    project.refs.transaction([Create(dispatcher_ref(), project.refs.write_blob({"schema": 2, "session": "s"}))])
    instances_dir = project.paths.kankan_dir / "instances"
    instances_dir.mkdir(exist_ok=True)
    (instances_dir / f"{IMPL}.state.json").write_text("{}")
    (instances_dir / f"{IMPL}.lock").write_text("")
    yarn = project.paths.kankan_dir / "attachments" / SHORT / "att1" / "yarn.lock"
    yarn.parent.mkdir(parents=True)
    yarn.write_text("lock content")
    exclude = project.paths.gcd / "info" / "exclude"
    exclude.write_text(exclude.read_text() + "*.tmp\n")
    sentinels = [home / ".config" / "kankan" / "sentinel", home / ".cache" / "kankan" / "sentinel"]
    for path in sentinels:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("keep")
    credentials = user_credentials_path()  # the user's Trello credentials file (operations F§7: kept)
    if not credentials.exists():
        credentials.write_text("TRELLO_API_KEY=key\nTRELLO_TOKEN=token\n")
    user_files = {path: path.read_bytes() for path in (credentials, home / ".config" / "kankan" / "agents.json")}
    fake.requests.clear()  # the setup's own writes; the tests look at destroy's requests only
    return Full(fake=fake, board=board, project=project, cfg=cfg, repo=repo, paths=project.paths, resume=resume,
                resume_outside=resume_outside, hiring=hiring, owned_label=owned_label, ideas=ideas,
                ideas_card=ideas_card, sentinels=sentinels, user_files=user_files, impl_wt=impl_wt, review_wt=review_wt,
                teamreview_wt=teamreview_wt, blocked_wt=blocked_wt, tune=repo / tune.TUNE_DIR)


@pytest.fixture
def full_project(git_repo, fake_trello, monkeypatch, isolated_home):
    return make_full_project(git_repo, fake_trello, monkeypatch, isolated_home)


def add_agent_labels(full):
    """Phase labels F§7 check 12: agent type labels on a card of kankan's lists (two), on the card in ``Ideas`` and on
    no card, and the user's `review: needs-more-work`, `Review overflow` and `integration:cms-rework`. Returns the
    agent type label IDs by name."""
    fake, board_id = full.fake, full.cfg.board_id
    ids = {name: fake.add_label(board_id, name)["id"] for name in AGENT_LABELS}
    for name in ("review: needs-more-work", "Review overflow", "integration:cms-rework"):
        fake.add_label(board_id, name)
    card = next(c for c in fake.state["cards"].values() if c["idList"] == full.cfg.lists["analysis"])["id"]
    fake.user_label(card, ids[AGENT_LABELS[0]])
    fake.user_label(card, ids[AGENT_LABELS[1]])
    fake.user_label(full.ideas_card, ids[AGENT_LABELS[2]])
    fake.requests.clear()
    return ids


class Script:
    """A scripted ``ask``: answers in order (``None`` for Ctrl-C/EOF); an answer may be a callable run first."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply()
        return reply


def no_tty(prompt):
    raise KankanError(Status.USAGE_ERROR, "kankan destroy needs a phrase: run it in a terminal or pass --confirm")


def run(repo, ask=None, confirm=(), said=None, tmux=None):
    said = [] if said is None else said
    ctx = destroy.Ctx.open(repo)
    return destroy.destroy(ctx, tmux=tmux or NoTmux(), ask=ask or no_tty, say=said.append, confirm=list(confirm))


def board_phrase():
    return f"destroy {NAME}"


def writes(fake):
    """Requests that change the board."""
    return [(method, path) for method, path in fake.requests if method in ("DELETE", "PUT", "POST")]


def disk(paths):
    """Every path under the git common dir and the worktree root, with its kind, size and mtime."""
    result = []
    for root in (paths.gcd, paths.worktree_root):
        for path in sorted(Path(root).rglob("*")):
            info = os.lstat(path)
            result.append((str(path), info.st_mode, info.st_size, info.st_mtime_ns))
    return result


def branches(repo):
    return git(repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads")


def agent_refs(repo):
    return git(repo, "for-each-ref", "--format=%(refname)", "refs/agent-cards", "refs/agent-seats",
               "refs/agent-instances", "refs/agent-integration", "refs/agent-dispatcher")


def only_locks(kankan_dir):
    files = [p.relative_to(kankan_dir) for p in kankan_dir.rglob("*") if not p.is_dir()]
    return all(destroy._is_lock(p.parts) for p in files), files


def target_lists(cfg):
    return set(cfg.lists.values())
