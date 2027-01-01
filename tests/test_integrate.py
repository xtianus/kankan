"""The integration phase (workflow technical §10): ``kankan sync``, ``verify``, ``integrate``, ``tests-failed`` and
``done`` in integration, through the version 0.2 command line as an integrator runs them."""
import json
import os
import signal
import subprocess
import time

import pytest

from kankan import faults, gitutil, procutil
from kankan.boardreader import LIVE
from kankan.refstore import card_ref
from kankan import cards, checklists, instances, instancestate, integrate, messages, tune
from tests.conftest import git
from tests.agent_helpers import CLAUDE, CODEX, Agents, configure, record_of, write_record
from tests.helpers import bind_project, comments_with, dispatcher_actor

FAILING = "test ! -e fail.txt"


@pytest.mark.parametrize("policy", ["no_changes", "docs_only", "none", "focused", "full"])
@pytest.mark.parametrize("command", [None, "", " \t", " make test "])
def test_verify_required(policy, command):
    assert integrate.verify_required(policy, command) is (policy == "full" and command == " make test ")


@pytest.mark.parametrize("skip_focused", [False, True])
@pytest.mark.parametrize("policy,expected", [
    ("no_changes", ("none", "none", "none", "none", "none")),
    ("docs_only", ("none", "none", "none", "none", "none")),
    ("none", ("none", "none", "none", "none", "none")),
    ("focused", ("focused", "focused", "focused", "focused", "none")),
    ("full", ("full", "full", "focused", "full", "none")),
])
def test_phase_tests(policy, expected, skip_focused):
    """``expected``: analysis, implementation, review, integration, integration with verification. Skipping focused
    tests changes one result, the reviewer's under the policy ``full``."""
    if skip_focused and policy == "full":
        expected = (*expected[:2], "none", *expected[3:])
    for verify in (False, True):
        phases = ("analysis", "impl", "review", "integration")
        assert tuple(integrate.phase_tests(phase, policy, verify, skip_focused) for phase in phases) == (
            *expected[:3], expected[4 if verify else 3])


def test_run_command_tail_length(tmp_path):
    ok, timed_out, code, tail = integrate.run_command("printf abcdefgh", tmp_path, 30, tail=3)
    assert (ok, timed_out, code, tail) == (True, False, 0, "fgh")


def test_run_command_inherits_the_environment_or_replaces_it(tmp_path, monkeypatch):
    """Branch-check T§3: without ``env`` the environment is inherited; with it, it is the whole environment."""
    monkeypatch.setenv("KANKAN_TEST_INHERITED", "yes")
    command = 'echo "${KANKAN_TEST_INHERITED-unset} ${KANKAN_PHASE-unset}"'
    assert integrate.run_command(command, tmp_path, 30)[3] == "yes unset\n"
    env = {"PATH": os.environ["PATH"], "KANKAN_PHASE": "impl"}
    assert integrate.run_command(command, tmp_path, 30, env=env)[3] == "unset impl\n"


def test_run_command_interrupted_leaves_no_process(tmp_path):
    """Release T§4.2: a ``KeyboardInterrupt`` while the command runs still ends its whole process group."""
    pids = tmp_path / "pids"

    def interrupt(*_):
        if pids.exists() and len(pids.read_text().split()) == 2:
            signal.setitimer(signal.ITIMER_REAL, 0)
            raise KeyboardInterrupt

    previous = signal.signal(signal.SIGALRM, interrupt)
    try:
        signal.setitimer(signal.ITIMER_REAL, 0.1, 0.1)
        with pytest.raises(KeyboardInterrupt):
            integrate.run_command(f"sleep 60 & echo $$ $! > {pids}; wait", tmp_path, 30)
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)
    deadline = time.monotonic() + 5
    found = [int(pid) for pid in pids.read_text().split()]
    while any(procutil.alive(pid, None) for pid in found) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not [pid for pid in found if procutil.alive(pid, None)]


def test_diff_paths_known_unknown_and_gitlinks(git_repo):
    """Workflow T§10.2: an empty diff only with a commit ahead; ``None`` when unknown; a gitlink counts whatever the
    configuration."""
    repo = git_repo
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    git(repo, "branch", "-f", "card-empty", main)
    git(repo, "branch", "-f", "card-none", main)
    base = git(repo, "rev-parse", main)
    tree = git(repo, "rev-parse", f"{base}^{{tree}}")
    git(repo, "update-ref", "refs/heads/card-empty", git(repo, "commit-tree", tree, "-p", base, "-m", "empty"))
    assert integrate.diff_paths(repo, main, "card-empty") == []
    assert integrate.diff_paths(repo, main, "card-none") is None
    assert integrate.diff_paths(repo, main, None) is None
    assert integrate.diff_paths(repo, main, "card-missing") is None
    git(repo, "config", "diff.ignoreSubmodules", "all")
    listing = git(repo, "ls-tree", base) + f"\n160000 commit {base}\tsub\n"
    linked = subprocess.run(["git", "-C", str(repo), "mktree"], input=listing, check=True, capture_output=True,
                            text=True).stdout.strip()
    git(repo, "update-ref", "refs/heads/card-link", git(repo, "commit-tree", linked, "-p", base, "-m", "gitlink"))
    assert integrate.diff_paths(repo, main, "card-link") == ["sub"]


@pytest.mark.parametrize("name,expected", [
    (b"   ", "full"),
    ("\u00e9.md".encode(), "docs_only"),
    (b"notes\r.md", "docs_only"),
    (b"notes-\xff.md", "docs_only"),
    (b"notes-\xff.py", "full"),
])
def test_diff_paths_keeps_names_verbatim(git_repo, name, expected):
    """Review 1: a root file named by spaces, a name Git would quote, one holding ``\\r`` and one not UTF-8 are
    changes read as stored, never an empty diff, and documentation globs match them."""
    repo = git_repo
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    base = git(repo, "rev-parse", main)
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"], input="x\n", check=True,
                          capture_output=True, text=True).stdout.strip()
    listing = subprocess.run(["git", "-C", str(repo), "ls-tree", "-z", base], check=True, capture_output=True).stdout
    listing += f"100644 blob {blob}\t".encode() + name + b"\0"
    tree = subprocess.run(["git", "-C", str(repo), "mktree", "-z"], input=listing, check=True,
                          capture_output=True).stdout.decode().strip()
    git(repo, "update-ref", "refs/heads/card-odd", git(repo, "commit-tree", tree, "-p", base, "-m", "odd name"))
    paths = integrate.diff_paths(repo, main, "card-odd")
    assert paths == [name.decode("utf-8", "surrogateescape")]
    assert integrate.policy(paths, ["*.md"], {}) == expected


def test_diff_paths_unknown_with_several_merge_bases(git_repo):
    """Criss-cross: the diff from one merge base is empty although merging the card deletes ``y``; unknown, not empty."""
    repo = git_repo

    def run(args, text=None):
        return subprocess.run(["git", "-C", str(repo), *args], input=text, check=True, capture_output=True,
                              text=True).stdout.strip()

    base = git(repo, "rev-parse", "HEAD")
    listing = git(repo, "ls-tree", base)
    blob_x, blob_y = run(["hash-object", "-w", "--stdin"], "x\n"), run(["hash-object", "-w", "--stdin"], "y\n")
    with_x = run(["mktree"], f"{listing}\n100644 blob {blob_x}\tx\n")
    with_y = run(["mktree"], f"{listing}\n100644 blob {blob_y}\ty\n")
    both = run(["mktree"], f"{listing}\n100644 blob {blob_x}\tx\n100644 blob {blob_y}\ty\n")
    a = git(repo, "commit-tree", with_x, "-p", base, "-m", "x")
    b = git(repo, "commit-tree", with_y, "-p", base, "-m", "y")
    git(repo, "update-ref", "refs/heads/target", git(repo, "commit-tree", both, "-p", a, "-p", b, "-m", "both"))
    git(repo, "update-ref", "refs/heads/card", git(repo, "commit-tree", with_x, "-p", b, "-p", a, "-m", "drop y"))
    assert len(git(repo, "merge-base", "--all", "target", "card").split()) == 2
    assert integrate.diff_paths(repo, "target", "card") is None


def empty_subtree_tree(repo, base):
    """The tree of ``base`` with an empty subtree ``empty`` added: Git lists no changed path for it."""
    empty = subprocess.run(["git", "-C", str(repo), "mktree"], input="", check=True, capture_output=True,
                           text=True).stdout.strip()
    listing = git(repo, "ls-tree", base) + f"\n040000 tree {empty}\tempty\n"
    return subprocess.run(["git", "-C", str(repo), "mktree"], input=listing, check=True, capture_output=True,
                          text=True).stdout.strip()


def test_diff_paths_unknown_when_only_an_empty_subtree_differs(git_repo):
    """Review 2: a commit adding an empty subtree has no changed path but another tree: unknown, so the card's options
    decide (``full`` here), never ``no_changes``."""
    repo = git_repo
    main = git(repo, "symbolic-ref", "--short", "HEAD")
    base = git(repo, "rev-parse", main)
    tree = empty_subtree_tree(repo, base)
    git(repo, "update-ref", "refs/heads/card-subtree", git(repo, "commit-tree", tree, "-p", base, "-m", "subtree"))
    assert git(repo, "diff", "--name-only", main, "card-subtree") == ""
    assert integrate.diff_paths(repo, main, "card-subtree") is None
    assert integrate.revision_diff(repo, base, "card-subtree") is None
    assert integrate.policy(None, ["*.md"], {}) == "full"


def make_project(git_repo, fake_trello, monkeypatch, **settings):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False,
                              **{"test_command": FAILING, "suite_warden": False, **settings})
    configure(project, monkeypatch)
    return project


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    return make_project(git_repo, fake_trello, monkeypatch)


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def integrator(project, fake, agents, files, name="integration-claude-1", agent_type=CLAUDE, title="Card", **fields):
    """A card in `Integration` activated for ``name``, its branch carrying ``files``; ``kankan task`` read."""
    card = fake.add_card(project.cfg.lists["integration"], title)
    agent = agents.activate(card, "integration", name=name, agent_type=agent_type, **fields)
    for path, text in files.items():
        agent.commit(path, text, f"add {path}")
    agent.ok("task")
    return card, agent


def head(agent):
    return git(agent.worktree, "rev-parse", "HEAD")


def tip(project):
    return git(project.paths.repo, "rev-parse", "kankan-agents")


def trailers(project, merge):
    return git(project.paths.repo, "log", "-1", "--format=%B", merge)


def top_of(fake, list_id):
    found = sorted((c for c in fake.state["cards"].values() if c["idList"] == list_id and not c.get("closed")),
                   key=lambda c: c["pos"])
    return found[0]["id"], found[-1]["id"]


def tick(project, card_id, item):
    checklist = project.trello.create_checklist(card_id, checklists.WORKFLOW)
    project.trello.create_check_item(checklist.id, item, True, card_id=card_id)


def remove_verify_seen(agent):
    state_path = instancestate.instances_dir(agent.project.paths) / f"{agent.instance}.state.json"
    state = json.loads(state_path.read_text())
    del state["verify_seen"]
    state_path.write_text(json.dumps(state))


def test_integration_journey_and_failed_verify_returns_card(project, fake, agents):
    """Workflow F§15 test 9: sync, verify, integrate and done merge the card into the integration branch with its
    trailers and close it in `Done`; a failing verify returns the next card to the top of `Implementation` with the
    output and releases the integrator."""
    card, agent = integrator(project, fake, agents, {"src/app.py": "print(1)\n"})
    assert agent.ok("sync")["synced_with"] == tip(project)
    tested = head(agent)
    data = agent.ok("verify", "--tested", tested)
    assert data["ok"] is True and data["skipped"] is False
    assert agent.state().verifications[tested]["ok"] is True
    old = tip(project)
    data = agent.ok("integrate", "--tested", tested)
    merge = data["merge"]
    assert tip(project) == merge and git(project.paths.repo, "rev-parse", f"{merge}^1") == old
    assert git(project.paths.repo, "rev-parse", f"{merge}^2") == tested
    message = trailers(project, merge)
    assert message.startswith("Card\n\n") and card["url"] in message
    assert f"Kankan-Card: {card['shortLink']}" in message and f"Kankan-Tested: {tested}" in message
    assert "Kankan-Merge-Request" not in message
    record = record_of(project, card["id"])
    assert record.stage == "done" and record.merge == merge and record.holder == agent.instance
    assert record.target_list == project.cfg.lists["done"]
    assert agent.ok("integrate", "--tested", tested)["merge"] == merge  # repeated: the recorded merge
    assert tip(project) == merge
    data = agent.ok("done")
    assert data["stage"] == "done" and agent.signal() == "done"
    assert record_of(project, card["id"]) is None
    assert fake.card_list(card["id"]) == project.cfg.lists["done"]
    assert top_of(fake, project.cfg.lists["done"])[0] == card["id"]
    assert len(comments_with(fake, card["id"], f"integrated into `kankan-agents` as `{merge}`")) == 1
    assert git(agent.worktree, "symbolic-ref", "-q", "HEAD", check=False) == ""  # detached

    other, second = integrator(project, fake, agents, {"src/b.py": "x\n", "fail.txt": "boom\n"},
                               name="integration-codex-1", agent_type=CODEX, title="Other")
    second.ok("sync")
    code, envelope = second.run("verify", "--tested", head(second))
    assert code == 14 and envelope["status"] == "needs_action" and envelope["data"]["test_failed"] is True
    assert "stop here" in envelope["message"]
    assert second.signal() == "done"
    record = record_of(project, other["id"])
    assert record.stage == "impl" and record.test_failures == 1 and record.holder is None
    assert record.test_failure_seq == 1
    assert fake.card_list(other["id"]) == project.cfg.lists["impl"]
    assert top_of(fake, project.cfg.lists["impl"])[0] == other["id"]
    failed = comments_with(fake, other["id"], "kankan: tests failed (1/3)")
    assert len(failed) == 1 and "exit code 1" in failed[0]
    assert "@boardowner" not in failed[0]  # the card goes back to Implementation: routine


def test_verify_whose_command_cannot_run_keeps_the_card(git_repo, fake_trello, monkeypatch, tmp_path):
    """Workflow T§10.3: a missing program is no test failure; once it is there, the same `verify` passes."""
    tool = tmp_path / "tool"
    project = make_project(git_repo, fake_trello, monkeypatch, test_command=f"setsid -w '{tool}'")
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card, agent = integrator(project, fake_trello, agents, {"src/a.py": "a\n"})
        agent.ok("sync")
        for exit_code in (127, 126):  # missing, then there but not executable
            code, envelope = agent.run("verify", "--tested", head(agent))
            assert code == 14 and envelope["data"]["cannot_run"] is True and envelope["data"]["exit_code"] == exit_code
            record = record_of(project, card["id"])
            assert record.stage == "integration" and record.test_failures == 0
            assert not comments_with(fake_trello, card["id"], "tests failed")
            tool.write_text("#!/bin/sh\nexit 0\n")
        tool.chmod(0o755)
        assert agent.ok("verify", "--tested", head(agent))["ok"] is True
    finally:
        agents.release_all()


def test_docs_only_and_skip_options(git_repo, fake_trello, monkeypatch):
    """Workflow F§15 tests 10, 43; skills F§9 test 10: a documentation-only card and the test skips integrate without
    a test run, the trailer naming why (`docs-only`, `skipped-all`, `skipped-full-suite`)."""
    project = make_project(git_repo, fake_trello, monkeypatch, test_command="exit 1")
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        both = (integrate.SKIP_FOCUSED, integrate.SKIP_FULL)
        cases = [({"README.md": "doc\n"}, (), "docs_only", "docs-only"),
                 ({"docs/a.md": "doc\n"}, both, "docs_only", "docs-only"),
                 ({"src/a.py": "a\n"}, both, "none", "skipped-all"),
                 ({"src/b.py": "b\n"}, (integrate.SKIP_FULL,), "focused", "skipped-full-suite")]
        for number, (files, items, policy, value) in enumerate(cases):
            card = fake_trello.add_card(project.cfg.lists["integration"], f"Card {number}")
            for item in items:
                tick(project, card["id"], item)
            agent = agents.activate(card, "integration")
            for path, text in files.items():
                agent.commit(path, text)
            agent.ok("task")
            assert agent.state().policy_seen == policy
            agent.ok("sync")
            assert agent.ok("verify", "--tested", head(agent)) == {"tested": head(agent), "ok": True,
                                                                     "skipped": True, "policy": policy}
            merge = agent.ok("integrate", "--tested", head(agent))["merge"]
            assert f"Kankan-Tested: {value}" in trailers(project, merge)
            agent.ok("done")
            assert record_of(project, card["id"]) is None
    finally:
        agents.release_all()


def empty_commit(agent, message="Nothing new to merge from feature (0123456)"):
    git(agent.worktree, "commit", "-q", "--allow-empty", "-m", message)
    return head(agent)


def on_integration_branch(project, path, text):
    """A commit on the integration branch writing ``path``, made in a scratch worktree."""
    scratch = project.paths.worktree_root / "integration-commit"
    git(project.paths.repo, "worktree", "add", "-q", "--detach", str(scratch), "kankan-agents")
    (scratch / path).parent.mkdir(parents=True, exist_ok=True)
    (scratch / path).write_text(text)
    git(scratch, "add", path)
    git(scratch, "commit", "-q", "-m", f"add {path} on the integration branch")
    git(project.paths.repo, "update-ref", "refs/heads/kankan-agents", git(scratch, "rev-parse", "HEAD"))
    git(project.paths.repo, "worktree", "remove", "--force", str(scratch))


@pytest.mark.parametrize("items", [(), (integrate.SKIP_FOCUSED, integrate.SKIP_FULL)], ids=["no-skip", "both-skips"])
def test_no_changes_merge_request_integrates_without_verification(git_repo, fake_trello, monkeypatch, items):
    """Workflow F§15 test 47, skip-focused-tests F§4 test 6: a merge request with nothing new to merge and a failing
    test command, with or without the test options: no tests, no verification, `Kankan-Tested: no-changes` and the
    integration branch's files unchanged."""
    project = make_project(git_repo, fake_trello, monkeypatch, test_command="exit 1")
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = fake_trello.add_card(project.cfg.lists["integration"], "Merge branch feature into kankan-agents")
        for item in items:
            tick(project, card["id"], item)
        agent = agents.activate(card, "integration", kind="merge_request")
        empty_commit(agent)
        before = tip(project)
        task = agent.ok("task")
        assert task["workflow"]["tests"] == "none" and task["workflow"]["verify"] is False
        assert task["no_changes"] is True and agent.state().policy_seen == "no_changes"
        agent.ok("sync")
        assert agent.ok("verify", "--tested", head(agent)) == {"tested": head(agent), "ok": True, "skipped": True,
                                                                 "policy": "no_changes"}
        merge = agent.ok("integrate", "--tested", head(agent))["merge"]
        assert "Kankan-Tested: no-changes" in trailers(project, merge)
        assert agent.state().verifications == {}
        assert git(project.paths.repo, "rev-parse", f"{merge}^{{tree}}") == \
            git(project.paths.repo, "rev-parse", f"{before}^{{tree}}")
        agent.ok("done")
    finally:
        agents.release_all()


def test_no_changes_recognized_after_sync(project, fake, agents):
    """Workflow T§10.2: a card whose change the integration branch made independently reads `full` before `sync`;
    after it, `verify` and `integrate` ask for a new task read, which gives `no_changes`."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    assert agent.state().policy_seen == "full"
    on_integration_branch(project, "src/a.py", "a\n")
    agent.ok("sync")
    assert int(git(project.paths.repo, "rev-list", "--count", f"kankan-agents..{record_of(project, card['id']).branch}")) >= 1
    for command in ("verify", "integrate"):
        code, envelope = agent.run(command, "--tested", head(agent))
        assert code == 14 and "policy is now `no_changes`" in envelope["message"], envelope
    task = agent.ok("task")
    assert task["workflow"]["tests"] == "none" and task["no_changes"] is True
    merge = agent.ok("integrate", "--tested", head(agent))["merge"]
    assert "Kankan-Tested: no-changes" in trailers(project, merge)


def test_no_changes_tree_guard(project, fake, agents, monkeypatch):
    """Workflow T§10.4 step 5: `no_changes` merges only a tree equal to the integration branch's (defence in depth)."""
    monkeypatch.setattr(integrate, "card_policy", lambda *args: "no_changes")
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    before = tip(project)
    code, envelope = agent.run("integrate", "--tested", head(agent))
    assert code == 14 and envelope["message"].endswith(messages.INTEGRATE_NO_CHANGES_STALE), envelope
    assert tip(project) == before and record_of(project, card["id"]).merge is None


def test_empty_subtree_card_integrates_with_its_options(project, fake, agents):
    """Review 2: a card branch whose only difference is an empty subtree reads `full`, is verified and integrates,
    instead of being refused by the `no_changes` tree guard."""
    card, agent = integrator(project, fake, agents, {})
    base = head(agent)
    commit = git(agent.worktree, "commit-tree", empty_subtree_tree(project.paths.repo, base), "-p", base, "-m",
                 "add an empty subtree")
    git(agent.worktree, "reset", "-q", "--hard", commit)
    task = agent.ok("task")
    assert task["no_changes"] is False and agent.state().policy_seen == "full"
    agent.ok("sync")
    assert agent.ok("verify", "--tested", commit)["ok"] is True
    merge = agent.ok("integrate", "--tested", commit)["merge"]
    assert f"Kankan-Tested: {commit}" in trailers(project, merge)
    agent.ok("done")
    assert record_of(project, card["id"]) is None


def test_third_test_failure_blocks(project, fake, agents, tmp_path):
    """Workflow T§10.6: the third failure sends the card to the bottom of `Blocked` (``claim_order`` cleared)."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"}, test_failures=2)
    summary = tmp_path / "summary.md"
    summary.write_text("test_x fails: expected 1, got 2\n")
    data = agent.ok("tests-failed", "--file", str(summary))
    assert data == {"card": card["id"], "stage": "blocked", "test_failures": 3}
    record = record_of(project, card["id"])
    assert record.stage == "blocked" and record.claim_order is None and record.holder is None
    assert record.test_failure_seq == 3  # teamreview-loop T§3: counts from the older `test_failures`
    assert fake.card_list(card["id"]) == project.cfg.lists["blocked"]
    assert top_of(fake, project.cfg.lists["blocked"])[1] == card["id"]
    found = comments_with(fake, card["id"], "kankan: tests failed (3/3)")
    assert len(found) == 1 and "expected 1, got 2" in found[0]
    assert found[0].count("@boardowner") == 1
    assert agent.signal() == "done"


def test_third_failure_with_a_long_summary_keeps_the_mention(project, fake, agents, tmp_path):
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"}, test_failures=2)
    summary = tmp_path / "summary.md"
    summary.write_text("z" * 20000)
    agent.ok("tests-failed", "--file", str(summary))
    [text] = comments_with(fake, card["id"], "kankan: tests failed (3/3)")
    assert len(text) <= 16384 and "… (truncated)" in text
    assert text.count("@boardowner") == 1


def test_failed_push_comment_mentions_the_creator(git_repo, fake_trello, monkeypatch):
    project = make_project(git_repo, fake_trello, monkeypatch, push_main="yes")
    card = fake_trello.add_card(project.cfg.lists["integration"], "Pushed")

    def publish_again():
        fake_trello.requests.clear()
        integrate.publish(project, card["id"], "kankan-agents", tip(project))  # there is no `origin` remote
        # the member history (who was ever on the card) and the creator are both reads of the card's actions
        return [path for method, path in fake_trello.requests
                if method == "GET" and path.endswith(f"/cards/{card['id']}/actions")]

    first = publish_again()
    second = publish_again()
    # the second call reads the comments only, to find the one already posted
    assert len(first) > len(second) == 1
    [text] = comments_with(fake_trello, card["id"], "git push origin kankan-agents")
    assert text.count("@boardowner") == 1


@pytest.mark.parametrize("reopen_from, count, stage", [("done", 1, "impl"), ("integration", 3, "blocked")])
def test_tests_failed_after_reopening(project, fake, agents, tmp_path, reopen_from, count, stage):
    card = fake.add_card(project.cfg.lists["integration"], "Reopened")
    card_id = card["id"]
    write_record(project, card_id, cards.Record(card=card_id, short=card["shortLink"], stage="integration",
                                                test_failures=2, review_cycle=4))
    actor = dispatcher_actor(project)
    if reopen_from == "done":
        fake.user_move(card_id, project.cfg.lists["done"])
        cards.converge(project, actor, cards.parse_records(project), project.board.snapshot(LIVE),
                       liveness=lambda _: "dead")
        assert record_of(project, card_id) is None
    fake.user_move(card_id, project.cfg.lists["impl"])
    cards.converge(project, actor, cards.parse_records(project), project.board.snapshot(LIVE),
                   liveness=lambda _: "dead")
    implementer = agents.activate(card, "impl")
    implementer.commit("src/fix.py", "fix = True\n")
    assert implementer.ok("done")["stage"] == "review"
    assert agents.activate(card, "review").ok("done")["stage"] == "integration"
    agent = agents.activate(card, "integration")
    summary = tmp_path / "summary.md"
    summary.write_text("Tests failed again.\n")

    assert agent.ok("tests-failed", "--file", str(summary)) == {
        "card": card_id, "stage": stage, "test_failures": count,
    }
    assert fake.card_list(card_id) == project.cfg.lists[stage]
    assert len(comments_with(fake, card_id, f"kankan: tests failed ({count}/3)")) == 1


def test_tests_failed_move_preserves_review_cycle(project, fake, agents, tmp_path):
    card, agent = integrator(project, fake, agents, {"src/fix.py": "fix = True\n"}, review_cycle=4, review_seq=7)
    summary = tmp_path / "summary.md"
    summary.write_text("Tests failed.\n")

    assert agent.ok("tests-failed", "--file", str(summary))["stage"] == "impl"
    record = record_of(project, card["id"])
    assert (record.review_cycle, record.review_seq) == (4, 7)


def test_integrate_crash_after_tx_repaired_by_merges_on_main(project, fake, agents, monkeypatch):
    """Workflow T§10.4 step 3: a crash between the transaction and the rest leaves a merge with this card's trailers;
    the repeated `integrate` records it instead of merging again (here the record write is lost by restoring it)."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    before = project.refs.read(card_ref(card["id"]))
    monkeypatch.setenv("KANKAN_FAULT", "v2_after_integrate_tx")
    with pytest.raises(faults.SimulatedCrash):
        agent.run("integrate", "--tested", head(agent))
    monkeypatch.delenv("KANKAN_FAULT")
    merge = tip(project)
    write_record(project, card["id"], cards.Record.from_blob(before.meta))  # as if only the branch had moved
    remove_verify_seen(agent)  # a merge to repair after upgrading kankan
    data = agent.ok("integrate", "--tested", head(agent))
    assert data["merge"] == merge and data["repaired"] is True and tip(project) == merge
    assert record_of(project, card["id"]).merge == merge
    agent.ok("done")
    assert fake.card_list(card["id"]) == project.cfg.lists["done"]


@pytest.mark.parametrize("files,value", [({"README.md": "doc\n"}, "docs-only"), ({}, "no-changes")])
def test_integrate_crash_repair_without_full_policy(project, fake, agents, monkeypatch, files, value):
    """Workflow T§10.4 step 3: after the crash the card branch is in the integration branch, so the merge is judged by
    its own diff (first parent to the tested commit), not by the live diff."""
    card, agent = integrator(project, fake, agents, files)
    if not files:
        empty_commit(agent)
        agent.ok("task")
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    before = project.refs.read(card_ref(card["id"]))
    monkeypatch.setenv("KANKAN_FAULT", "v2_after_integrate_tx")
    with pytest.raises(faults.SimulatedCrash):
        agent.run("integrate", "--tested", head(agent))
    monkeypatch.delenv("KANKAN_FAULT")
    merge = tip(project)
    assert f"Kankan-Tested: {value}" in trailers(project, merge)
    write_record(project, card["id"], cards.Record.from_blob(before.meta))
    data = agent.ok("integrate", "--tested", head(agent))
    assert data["merge"] == merge and data["repaired"] is True and tip(project) == merge
    assert data["tested"] == value
    assert record_of(project, card["id"]).merge == merge and record_of(project, card["id"]).tested == value


def test_done_recognizes_converged_card_after_record_deleted(project, fake, agents):
    """Workflow T§10.4: the launcher's convergence completed the move to `Done` and deleted the record before the
    integrator's `done`, which recognizes the converged card instead of answering ``not_owner``."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    agent.ok("integrate", "--tested", head(agent))
    raw = {card["id"]: project.refs.read(card_ref(card["id"]))}
    events = cards.converge(project, agent.lease.actor(), raw, project.board.snapshot(LIVE),
                            liveness=instances.liveness_of(project))
    assert [event.kind for event in events] == ["moved", "done"]
    assert record_of(project, card["id"]) is None
    data = agent.ok("done")
    assert data["stage"] == "done" and agent.signal() == "done"
    assert git(agent.worktree, "symbolic-ref", "-q", "HEAD", check=False) == ""
    other = fake.add_card(project.cfg.lists["review"], "Elsewhere")
    assert other  # a session that no longer owns the instance is still refused
    instances.release(project, agent.lease)
    code, envelope = agent.run("done")
    assert envelope["status"] in ("not_owner", "no_work") and code != 0


def test_two_integrators_one_main_moved(git_repo, fake_trello, monkeypatch):
    """Workflow F§15 test 12: the second integrator's `integrate` after the first one's answers `main_moved`; it
    syncs, verifies and integrates on top. Beyond ``main_moved_retries`` the card gets `Error` once per task."""
    project = make_project(git_repo, fake_trello, monkeypatch, main_moved_retries="1")
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        first_card, first = integrator(project, fake_trello, agents, {"src/a.py": "a\n"}, title="First")
        second_card, second = integrator(project, fake_trello, agents, {"src/b.py": "b\n"},
                                         name="integration-codex-1", agent_type=CODEX, title="Second")
        for agent in (first, second):
            agent.ok("sync")
            agent.ok("verify", "--tested", head(agent))
        first_merge = first.ok("integrate", "--tested", head(first))["merge"]
        code, envelope = second.run("integrate", "--tested", head(second))
        assert code == 13 and envelope["status"] == "main_moved" and envelope["data"]["attempt"] == 1
        assert tip(project) == first_merge and record_of(project, second_card["id"]).merge is None
        error = project.cfg.labels["error"]
        assert error not in fake_trello.state["cards"][second_card["id"]]["idLabels"]
        code, envelope = second.run("integrate", "--tested", head(second))
        assert envelope["status"] == "main_moved" and envelope["data"]["attempt"] == 2
        assert error in fake_trello.state["cards"][second_card["id"]]["idLabels"]
        [kept] = comments_with(fake_trello, second_card["id"], "kept moving")
        assert kept.count("@boardowner") == 1
        second.ok("sync")
        second.ok("verify", "--tested", head(second))
        merge = second.ok("integrate", "--tested", head(second))["merge"]
        assert git(project.paths.repo, "rev-parse", f"{merge}^1") == first_merge
        assert second.state().main_moved_count == 0
        # one merge per card along the first parent, and `git revert -m 1` undoes exactly the right card
        assert git(project.paths.repo, "rev-list", "--first-parent", "-2", merge).split() == [merge, first_merge]
        assert f"Kankan-Card: {first_card['shortLink']}" in trailers(project, first_merge)
        assert f"Kankan-Card: {second_card['shortLink']}" in trailers(project, merge)
        scratch = project.paths.worktree_root / "revert-check"
        git(project.paths.repo, "worktree", "add", "-q", "--detach", str(scratch), merge)
        git(scratch, "revert", "--no-edit", "-m", "1", first_merge)
        assert not (scratch / "src/a.py").exists() and (scratch / "src/b.py").read_text() == "b\n"
        git(project.paths.repo, "worktree", "remove", "--force", str(scratch))
        assert tip(project) == merge
    finally:
        agents.release_all()


def test_policy_seen_staleness_refused_in_verify_and_integrate(project, fake, agents):
    """Workflow T§10.2, skip-focused-tests F§4 test 7: a policy changed since the task returned it (`skip focused
    tests` ticked on a card that skips the full suite) is refused by `verify` and `integrate` until the agent reads the
    task again."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    tick(project, card["id"], integrate.SKIP_FULL)
    assert agent.ok("task")["workflow"]["tests"] == "focused" and agent.state().policy_seen == "focused"
    agent.ok("sync")
    tick(project, card["id"], integrate.SKIP_FOCUSED)
    for command in ("verify", "integrate"):
        code, envelope = agent.run(command, "--tested", head(agent))
        assert code == 14 and "policy is now `none`" in envelope["message"], envelope
    assert record_of(project, card["id"]).merge is None
    assert agent.ok("task")["workflow"]["tests"] == "none" and agent.state().policy_seen == "none"
    assert agent.ok("verify", "--tested", head(agent))["skipped"] is True
    merge = agent.ok("integrate", "--tested", head(agent))["merge"]
    assert "Kankan-Tested: skipped-all" in trailers(project, merge)


def test_skip_focused_ticked_during_integration_of_a_full_suite_card_merges(project, fake, agents):
    """Skip-focused-tests F§4 test 7: the tick changes neither the integrator's tests nor the verification, so the card
    is verified and merged without reading the task again."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    tick(project, card["id"], integrate.SKIP_FOCUSED)
    tested = head(agent)
    assert agent.ok("verify", "--tested", tested).get("skipped") is not True
    merge = agent.ok("integrate", "--tested", tested)["merge"]
    assert f"Kankan-Tested: {tested}" in trailers(project, merge)


@pytest.mark.parametrize("command", [FAILING, ""], ids=["test-command", "no-test-command"])
def test_a_card_skipping_focused_tests_is_still_tested_in_full(git_repo, fake_trello, monkeypatch, command):
    """Skip-focused-tests F§4 tests 2 and 3: with only `skip focused tests` ticked the integrator's full suite runs, as
    kankan's verification with a test command and as the integrator's own run without one; the merge names the tested
    commit."""
    project = make_project(git_repo, fake_trello, monkeypatch, test_command=command)
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = fake_trello.add_card(project.cfg.lists["integration"], "Card")
        tick(project, card["id"], integrate.SKIP_FOCUSED)
        agent = agents.activate(card, "integration")
        agent.commit("src/a.py", "a\n")
        workflow = agent.ok("task")["workflow"]
        assert workflow["tests"] == ("none" if command else "full") and workflow["verify"] is bool(command)
        assert agent.state().policy_seen == "full"
        agent.ok("sync")
        tested = head(agent)
        assert agent.ok("verify", "--tested", tested)["skipped"] is (not command)
        merge = agent.ok("integrate", "--tested", tested)["merge"]
        assert f"Kankan-Tested: {tested}" in trailers(project, merge)
    finally:
        agents.release_all()


@pytest.mark.parametrize("before,after", [(FAILING, ""), ("", FAILING)])
def test_verification_requirement_changed_since_task(project, fake, agents, before, after):
    settings_path = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
    tune.write_value(settings_path, "test_command", before)
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    tested = head(agent)
    old_tip = tip(project)
    tune.write_value(settings_path, "test_command", after)

    for command in ("verify", "integrate"):
        code, envelope = agent.run(command, "--tested", tested)
        assert code == 14 and envelope["status"] == "needs_action"
        assert "the project's test command was set or cleared" in envelope["message"]
        assert "run `kankan task --json` again" in envelope["message"]
        assert envelope["data"] == {"policy": "full", "policy_seen": "full",
                                    "verify": bool(after), "verify_seen": bool(before)}
    assert tip(project) == old_tip and record_of(project, card["id"]).merge is None
    assert agent.state().verifications == {}

    task = agent.ok("task")
    assert task["workflow"]["tests"] == ("none" if after else "full")
    assert task["workflow"]["verify"] is bool(after)
    assert agent.ok("verify", "--tested", tested)["skipped"] is (not after)
    merge = agent.ok("integrate", "--tested", tested)["merge"]
    assert f"Kankan-Tested: {tested}" in trailers(project, merge)


def test_integration_state_written_before_verify_seen(project, fake, agents):
    _, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    tested = head(agent)
    remove_verify_seen(agent)

    for command in ("verify", "integrate"):
        code, envelope = agent.run(command, "--tested", tested)
        assert code == 14 and envelope["data"]["verify_seen"] is None
        assert "run `kankan task --json` again" in envelope["message"]
    assert agent.ok("task")["workflow"]["verify"] is True
    agent.ok("verify", "--tested", tested)
    merge = agent.ok("integrate", "--tested", tested)["merge"]

    remove_verify_seen(agent)
    assert agent.ok("integrate", "--tested", tested)["merge"] == merge


def test_branch_move_during_verification_requires_sync(project, fake, agents, monkeypatch):
    _, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    tested = head(agent)
    base = tip(project)
    repo = project.paths.repo
    tree = git(repo, "rev-parse", f"{base}^{{tree}}")
    moved = git(repo, "commit-tree", tree, "-p", base, "-m", "Advance integration during verification")
    run_tests = integrate.run_command

    def run_then_move(command, worktree, timeout):
        result = run_tests(command, worktree, timeout)
        git(repo, "update-ref", "refs/heads/kankan-agents", moved, base)
        return result

    with monkeypatch.context() as patch:
        patch.setattr(integrate, "run_command", run_then_move)
        code, envelope = agent.run("verify", "--tested", tested)
    assert code == 14 and envelope["status"] == "needs_action"
    assert "run `kankan sync` first" in envelope["message"]
    assert tested not in agent.state().verifications

    agent.ok("sync")
    assert agent.ok("task")["workflow"]["verify"] is True
    new_tip = head(agent)
    assert new_tip != tested
    assert agent.ok("verify", "--tested", new_tip)["skipped"] is False
    merge = agent.ok("integrate", "--tested", new_tip)["merge"]
    assert f"Kankan-Tested: {new_tip}" in trailers(project, merge)


def test_integrate_refuses_unverified_and_unsynced(project, fake, agents):
    """Workflow T§10.3–10.4: `verify` needs the integration branch tip in the tested commit; `integrate` a successful
    verification of it; `sync` reports conflicts with their files, the merge left in progress."""
    card, agent = integrator(project, fake, agents, {"shared.py": "card\n"})
    code, envelope = agent.run("integrate", "--tested", head(agent))
    assert code == 14 and "no successful `kankan verify" in envelope["message"]
    where = project.paths.worktree_root / "editor"
    git(project.paths.repo, "worktree", "add", "-q", str(where), "kankan-agents")
    (where / "shared.py").write_text("main\n")
    git(where, "add", ".")
    git(where, "commit", "-qm", "main change")
    git(project.paths.repo, "worktree", "remove", str(where))
    code, envelope = agent.run("verify", "--tested", head(agent))
    assert code == 14 and "run `kankan sync` first" in envelope["message"]
    code, envelope = agent.run("sync")
    assert code == 14 and envelope["data"]["conflicts"] == ["shared.py"]
    assert gitutil.rev(agent.worktree, "MERGE_HEAD") is not None


def test_hold_added_after_verification_prevents_integration(project, fake, agents):
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    tested = head(agent)
    verified = agent.ok("verify", "--tested", tested)
    assert verified["ok"] and not verified["skipped"]
    before = tip(project)

    fake.user_label(card["id"], project.cfg.labels["hold"])
    code, envelope = agent.run("integrate", "--tested", tested)
    assert code == 15 and envelope["status"] == "on_hold", envelope
    assert tip(project) == before
    assert record_of(project, card["id"]).merge is None
    assert fake.card_list(card["id"]) == project.cfg.lists["integration"]


def test_reintegration_with_the_same_test_value_merges_the_new_commits(project, fake, agents):
    """Review r1 finding 2: step 3 repairs only a merge of this very commit; a documentation-only card integrated
    once and sent back to `Integration` with a new commit is merged again, not "repaired" onto its old merge."""
    card, agent = integrator(project, fake, agents, {"README.md": "one\n"})
    agent.ok("sync")
    first = agent.ok("integrate", "--tested", head(agent))["merge"]
    agent.ok("done")
    project.trello.move_card(card["id"], project.cfg.lists["integration"], pos="top")
    again = agents.activate(card, "integration", name="integration-codex-1", agent_type=CODEX)
    again.commit("README.md", "two\n")
    again.ok("task")
    again.ok("sync")
    data = again.ok("integrate", "--tested", head(again))
    assert data["merge"] != first and "repaired" not in data
    assert git(project.paths.repo, "rev-parse", f"{data['merge']}^2") == head(again)
    assert tip(project) == data["merge"]


def test_stale_merge_after_a_user_move_is_not_returned(project, fake, agents):
    """Review r1 finding 7: an integrated card the user moved back before `done` loses its `merge` when its record
    follows the move, and `integrate` step 1 returns a recorded merge only for a record still integrated."""
    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    agent.ok("sync")
    agent.ok("verify", "--tested", head(agent))
    old = agent.ok("integrate", "--tested", head(agent))["merge"]
    instances.release(project, agent.lease)  # the integrator is gone: the dispatcher converges the record
    project.trello.move_card(card["id"], project.cfg.lists["impl"], pos="top")
    from tests.helpers import MemoryState, dispatcher_actor
    write_record(project, card["id"], record_of(project, card["id"]).evolve(holder=None, held=None, session=None,
                                                                             assignment=None))
    raw = {card["id"]: project.refs.read(card_ref(card["id"]))}
    cards.converge(project, dispatcher_actor(project), raw, project.board.snapshot(LIVE),
                   liveness=instances.liveness_of(project), state=MemoryState())
    record = record_of(project, card["id"])
    assert record.stage == "impl" and record.merge is None and record.tested is None
    # and a record still carrying a merge outside `Done` is never answered from step 1
    write_record(project, card["id"], record.evolve(stage="integration", merge=old, tested=head(agent)))
    project.trello.move_card(card["id"], project.cfg.lists["integration"], pos="top")
    again = agents.activate(card, "integration", name="integration-codex-1", agent_type=CODEX)
    again.commit("src/b.py", "b\n")
    again.ok("task")
    again.ok("sync")
    again.ok("verify", "--tested", head(again))
    assert again.ok("integrate", "--tested", head(again))["merge"] != old


@pytest.mark.parametrize("recovery", ["repeat", "repair", "converge", "done", "already-published", "push-disabled"])
def test_crashed_integration_publication_recovers_before_closeout(git_repo, fake_trello, monkeypatch, tmp_path, recovery):
    project = make_project(git_repo, fake_trello, monkeypatch,
                           push_main="no" if recovery == "push-disabled" else "yes")
    origin = tmp_path / "origin.git"
    branch_ref = "refs/heads/kankan-agents"
    git(project.paths.repo, "init", "--bare", str(origin))
    git(project.paths.repo, "remote", "add", "origin", str(origin))
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card, agent = integrator(project, fake_trello, agents, {"src/a.py": "a\n"})
        tested = head(agent)
        agent.ok("sync")
        agent.ok("verify", "--tested", tested)
        before = record_of(project, card["id"])
        monkeypatch.setenv("KANKAN_FAULT", "v2_after_integrate_tx")
        with pytest.raises(faults.SimulatedCrash):
            agent.run("integrate", "--tested", tested)
        monkeypatch.delenv("KANKAN_FAULT")
        merge = tip(project)
        assert gitutil.rev(origin, branch_ref) is None
        expected = merge
        if recovery == "repair":
            write_record(project, card["id"], before)
        elif recovery == "already-published":
            expected = git(project.paths.repo, "commit-tree", f"{merge}^{{tree}}", "-p", merge, "-m", "Later merge")
            git(project.paths.repo, "push", "origin", f"{expected}:{branch_ref}")
        if recovery == "converge":
            values = {card["id"]: project.refs.read(card_ref(card["id"]))}
            cards.converge(project, agent.lease.actor(), values, project.board.snapshot(LIVE),
                           liveness=instances.liveness_of(project))
            assert record_of(project, card["id"]) is None
        elif recovery == "done":
            assert agent.ok("done")["stage"] == "done"
        else:
            assert agent.ok("integrate", "--tested", tested)["merge"] == merge
        assert gitutil.rev(origin, branch_ref) == (None if recovery == "push-disabled" else expected)
        assert not comments_with(fake_trello, card["id"], "git push origin kankan-agents")
    finally:
        agents.release_all()


def test_integrate_rechecks_live_label_names_after_the_board_version_read(project, fake, agents, monkeypatch):
    from kankan import agentcmds
    from kankan.errors import KankanError, Status

    card = fake.add_card(project.cfg.lists["integration"], "An integration label changed")
    label = fake.add_label(project.cfg.board_id, "integration:release-candidate", "purple")
    fake.user_label(card["id"], label["id"])
    agent = agents.activate(card, "integration")
    tested = agent.commit("src/a.py", "a\n")
    agent.ok("task")
    agent.ok("sync")
    agent.ok("verify", "--tested", tested)
    agent.env()
    ctx = agentcmds.context("integrate", project=project)
    project.board.snapshot(LIVE)
    monkeypatch.delenv("KANKAN_TEST_NO_CACHE", raising=False)
    fake.state["labels"][label["id"]]["name"] = "integration:production"
    original = gitutil.rev(project.paths.repo, "refs/heads/release-candidate")
    with pytest.raises(KankanError) as err:
        integrate.integrate(ctx, tested)
    assert err.value.status == Status.NEEDS_ACTION
    assert gitutil.rev(project.paths.repo, "refs/heads/release-candidate") == original


def test_done_refuses_replaced_lease_after_publication(project, fake, agents, monkeypatch):
    from kankan.refstore import instance_ref
    from tests.helpers import lease_ref, write_settings

    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    tested = head(agent)
    agent.ok("sync")
    agent.ok("verify", "--tested", tested)
    agent.ok("integrate", "--tested", tested)
    card_id = card["id"]
    before = project.refs.read(card_ref(card_id))
    branch = git(agent.worktree, "branch", "--show-current")
    before_comments = fake.card_comments(card_id)
    write_settings(project.main_checkout, {"push_main": "yes"})

    def publish(*args):
        lease_ref(project, instance_ref(agent.instance))

    calls_before = len(fake.requests)
    monkeypatch.setattr(integrate, "publish", publish)
    _, result = agent.run("done")
    assert fake.card_list(card_id) == project.cfg.lists["integration"]
    assert fake.card_comments(card_id) == before_comments
    assert git(agent.worktree, "branch", "--show-current") == branch
    assert all(method == "GET" for method, _ in fake.requests[calls_before:])
    assert project.refs.read(card_ref(card_id)).oid == before.oid
    assert result["status"] == "not_owner"


def test_integrate_refuses_label_added_after_live_board_snapshot(project, fake, agents, monkeypatch):
    from kankan import agentcmds

    card, agent = integrator(project, fake, agents, {"src/a.py": "a\n"})
    tested = head(agent)
    agent.ok("sync")
    agent.ok("verify", "--tested", tested)
    original_tip = tip(project)
    locked_card = agentcmds.locked_card

    def add_label_then_read(*args, **kwargs):
        label = fake.add_label(project.cfg.board_id, "integration:release-candidate", "purple")
        fake.user_label(card["id"], label["id"])
        return locked_card(*args, **kwargs)

    monkeypatch.setattr(agentcmds, "locked_card", add_label_then_read)
    _, result = agent.run("integrate", "--tested", tested)
    assert tip(project) == original_tip
    assert record_of(project, card["id"]).stage == "integration"
    assert result["status"] == "needs_action"
