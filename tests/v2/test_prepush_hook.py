"""The version 0.2 pre-push hook (workflow technical §15.1)."""
import os
import shutil
import subprocess
from pathlib import Path

import kankan.v2
from kankan.v2 import ibranches
from tests.conftest import git
from tests.v2.helpers import bind_project_v2

HOOK = Path(kankan.v2.__file__).parent / "hooks" / "pre-push"


def push(repo, refspec, **env):
    return subprocess.run(["git", "-C", str(repo), "push", "-q", "origin", refspec], capture_output=True, text=True,
                          env={**os.environ, **env})


def test_pre_push_refuses_internal_refs_and_owned_branch(git_repo, fake_trello, monkeypatch, tmp_path):
    """Operations F§10 test 18: `refs/agent-*` never leave the clone, on either side; the default integration branch
    and an owned `integration:` branch are pushed only with ``KANKAN_PUSH=1``; other branches go through."""
    project = bind_project_v2(git_repo, fake_trello, monkeypatch, normalization=False)
    assert os.access(HOOK, os.X_OK)
    origin = tmp_path / "origin.git"
    subprocess.run(["git", "init", "-q", "--bare", str(origin)], check=True)
    git(git_repo, "remote", "add", "origin", str(origin))
    hooks = Path(git(git_repo, "rev-parse", "--git-common-dir"))
    hooks = (hooks if hooks.is_absolute() else git_repo / hooks) / "hooks"
    hooks.mkdir(exist_ok=True)
    shutil.copy(HOOK, hooks / "pre-push")
    tip = git(git_repo, "rev-parse", "kankan-agents")
    assert ibranches.create(project.refs, "26-cms", tip, [])
    git(git_repo, "update-ref", "refs/agent-cards/x", tip)
    for refspec in ("refs/agent-cards/x:refs/agent-cards/x", "main:refs/agent-x", "kankan-agents:kankan-agents",
                    "26-cms:26-cms"):
        proc = push(git_repo, refspec)
        assert proc.returncode != 0 and "kankan: refusing" in proc.stderr, refspec
    assert git(origin, "for-each-ref") == ""
    assert push(git_repo, "main:main").returncode == 0
    for refspec in ("kankan-agents:kankan-agents", "26-cms:26-cms"):
        assert push(git_repo, refspec, KANKAN_PUSH="1").returncode == 0, refspec
    assert push(git_repo, "refs/agent-cards/x:refs/agent-cards/x", KANKAN_PUSH="1").returncode != 0
    assert "refs/agent-" not in git(origin, "for-each-ref")
