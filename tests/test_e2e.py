"""One real dispatcher and four phase instances carry an Analysis card to Done."""

import pytest

from kankan.refstore import card_ref
from tests.conftest import git
from tests.helpers import kankan_moves
from tests.journeys import diagnostics, initialize, start
from tests.launcher_helpers import wait_for

pytestmark = [pytest.mark.tmux, pytest.mark.slow]


def test_analysis_through_done(git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    scenarios = tmp_path / "scenarios"
    scripts = {"analysis-claude-1": ["kankan done --json"],
               "impl-claude-1": ["echo feature > feature.py && git add feature.py && git commit -qm feature && kankan done --json"],
               "review-claude-1": ["test -f feature.py && kankan done --json"],
               "integration-claude-1": ["kankan task --json && kankan sync --json && tip=$(git rev-parse HEAD) && "
                                        "kankan verify --tested $tip --json && kankan integrate --tested $tip --json && kankan done --json"]}
    project = initialize(git_repo, fake_trello, monkeypatch, tmux_server, scenarios, scripts)
    lists = project.cfg.lists
    card = fake_trello.add_card(lists["analysis"], "Add a feature")
    main = git(git_repo, "rev-parse", "main")
    integration = git(git_repo, "rev-parse", "kankan-agents")
    start(git_repo)
    assert wait_for(lambda: fake_trello.card_list(card["id"]) == lists["done"] and
                    project.refs.read(card_ref(card["id"])) is None, 150), diagnostics(project, scenarios)
    # the hook of the faster pace reached the processes started through tmux: without it they are only slow
    hooked = (scenarios / "hook.log").read_text().splitlines()
    assert "dispatcher" in hooked and "launcher --instance=impl-claude-1" in hooked, hooked
    moves = kankan_moves(fake_trello, card["id"])
    history = sorted(moves, key=lambda move: move["date"])
    assert [m["data"]["listAfter"]["id"] for m in history] == [lists[key] for key in ("impl", "review", "integration", "done")]
    parents = git(git_repo, "show", "-s", "--format=%P", "kankan-agents").split()
    assert len(parents) == 2 and parents[0] == integration
    assert git(git_repo, "show", "kankan-agents:feature.py") == "feature"
    assert f"Kankan-Card: {card['shortLink']}" in git(git_repo, "log", "-1", "--format=%B", "kankan-agents")
    assert git(git_repo, "rev-parse", "main") == main
    assert git(git_repo, "symbolic-ref", "--short", "HEAD") == "main"
