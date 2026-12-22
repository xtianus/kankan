"""A question gets a follow-up and handoff, and a second question becomes work in place."""

import pytest

from kankan.refstore import card_ref
from tests.conftest import git
from tests.journeys import diagnostics, initialize, start
from tests.launcher_helpers import wait_for

pytestmark = [pytest.mark.tmux, pytest.mark.slow]


def test_question_followup_handoff_and_make_task(git_repo, fake_trello, monkeypatch, agent_path, tmux_server, tmp_path):
    scenarios = tmp_path / "scenarios"
    scripts = {"impl-claude-1": ["kankan answer --turn {turn} 'First answer' --json",
                                 "kankan answer --turn {turn} 'Follow-up answer' --json",
                                 "kankan handoff --turn {turn} 'Agreed work' --json",
                                 "before=$PWD && instance=$KANKAN_INSTANCE && kankan make-task --turn {turn} --json && "
                                 "test \"$PWD\" = \"$before\" && echo \"$instance $PWD\" > report.txt && "
                                 "git add report.txt && git commit -qm report && kankan done --json"]}
    project = initialize(git_repo, fake_trello, monkeypatch, tmux_server, scenarios, scripts)
    cfg = project.cfg

    def question(name, *, hold=False):
        card = fake_trello.add_card(cfg.lists["kankan"], name)
        fake_trello.user_label(card["id"], cfg.labels["question"])
        if hold:
            fake_trello.user_label(card["id"], cfg.labels["hold"])
        fake_trello.user_move(card["id"], cfg.lists["analysis"])
        return card["id"]

    def posted(card, text):
        return any(text in comment for comment in fake_trello.card_comments(card))

    first = question("How does this work?")
    start(git_repo)
    assert wait_for(lambda: posted(first, "First answer"), 90), diagnostics(project, scenarios)
    fake_trello.user_comment(first, "And the second part?")
    assert wait_for(lambda: posted(first, "Follow-up answer"), 65), diagnostics(project, scenarios)
    fake_trello.user_label(first, cfg.labels["question"], add=False)
    assert wait_for(lambda: posted(first, "Agreed work") and fake_trello.card_list(first) in (cfg.lists["normalization"], cfg.lists["analysis"]), 65), diagnostics(project, scenarios)
    # Dispatch refreshes the board after routing questions. Keep this card from being claimed in Analysis
    # if it appears between those two steps. The test only scripts the implementation agent.
    second = question("Can you produce a report?", hold=True)
    assert wait_for(lambda: fake_trello.card_list(second) == cfg.lists["impl"], 90), diagnostics(project, scenarios)
    fake_trello.user_label(second, cfg.labels["hold"], add=False)
    assert wait_for(lambda: fake_trello.card_list(second) == cfg.lists["review"], 90), diagnostics(project, scenarios)
    record = project.refs.read(card_ref(second)).meta
    assert cfg.labels["question"] not in fake_trello.state["cards"][second]["idLabels"]
    assert git(git_repo, "show", record["branch"] + ":report.txt") == f"impl-claude-1 {project.paths.worktree_root / 'impl-claude-1'}"
