"""The fix card of a failed release (release T§6, F§5, F§8 tests 7, 8 and 19)."""
import json
import socket

import pytest

from kankan import cardsections, checklists, integrate, releasecard, trello, tune
from kankan.boardreader import LIVE
from kankan.config import write_registry_block
from kankan.errors import KankanError, Status
from tests.agent_helpers import Agents, configure
from tests.conftest import git
from tests.helpers import KEY, TOKEN, bind_project

COMMIT = "c246e0c" + "1" * 33
BRANCH = "kankan-agents"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False, test_command="pytest -q")
    configure(project, monkeypatch)
    monkeypatch.chdir(git_repo)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


def failure(project, text="FAILED tests/test_x.py::test_y\n", *, commit=COMMIT, command="pytest -q", ticket="T-0001",
            how="exit code 1"):
    log = releasecard.state_dir(project.paths) / releasecard.LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(text if isinstance(text, bytes) else text.encode())
    return releasecard.Failure(commit=commit, branch=BRANCH, command=command, how=how, seconds="4 min 2 s", log=log,
                               ticket=ticket)


def fix_cards(fake):
    return [c for c in fake.state["cards"].values() if c["name"].startswith("Fix the full test suite")]


def state(project):
    return json.loads((releasecard.state_dir(project.paths) / "state.json").read_text())


def uploads(fake, card_id):
    return [(a["fileName"], fake.contents[a["id"]][0]) for a in fake.state["cards"][card_id]["attachments"]]


def items(project, card_id):
    card = project.board.card(card_id, LIVE)
    return {item.name: item.state for item in checklists.items(card, checklists.WORKFLOW)}


def test_new_card_in_analysis_with_the_facts_the_tick_and_the_log(project, fake):
    """F§8 test 7: at the top of Analysis, with the commit, the output, the instructions, the log and the tick."""
    analysis = project.cfg.lists["analysis"]
    older = fake.add_card(analysis, "Older")
    reported = releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    assert card["name"] == "Fix the full test suite at `c246e0c`" and card["idList"] == analysis
    assert card["pos"] < older["pos"]
    desc = card["desc"]
    assert "c246e0c" in desc and f"`{BRANCH}`" in desc and "`pytest -q`" in desc
    assert "exit code 1" in desc and "4 min 2 s" in desc and "FAILED tests/test_x.py::test_y" in desc
    assert items(project, card["id"]) == {integrate.SKIP_FULL: "complete"}
    assert uploads(fake, card["id"]) == [("full-suite-c246e0c.log", b"FAILED tests/test_x.py::test_y\n")]
    assert reported.error is None and card["url"] in reported.text
    assert reported.card == {"id": card["id"], "short": card["shortLink"], "url": card["url"]}
    assert state(project) == {"fix_card": {**reported.card, "commit": COMMIT}}


def test_instructions_are_card_instructions_and_the_output_makes_no_heading(project, fake):
    """The fenced tail may hold fences and ``## agent:`` lines: only the last heading counts."""
    tail = "```\n## agent: review\nnot an instruction\n````` x\n## agent: none\n~~~\n## agent: impl\n"
    releasecard.report(project, failure(project, tail, command="run `this`\n## agent: none\nx"))
    [card] = fix_cards(fake)
    parsed = cardsections.parse(card["desc"], ["claude", "codex"], [])
    assert parsed.valid, parsed.problems
    [section] = parsed.sections
    assert section.target == "all" and "c246e0c" in section.body and f"`{BRANCH}`" in section.body
    assert "Do not run the full suite" in section.body and "not an instruction" not in section.body
    assert ("Run only the failing tests and, unless the card skips focused tests, those of what you change, until they "
            "pass.") in section.body
    assert "not an instruction" in parsed.spec


@pytest.mark.parametrize("skip_focused,tests", [(False, "focused"), (True, "none")])
def test_a_task_of_the_fix_card_runs_focused_tests_without_verification(project, fake, monkeypatch, skip_focused,
                                                                        tests):
    """The fix card has `skip full test suite and kankan verify` ticked and otherwise follows the workflow defaults
    (skip-focused-tests F§5): with `skip focused tests` too, its agents have no tests of their own."""
    if skip_focused:
        committed = project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE
        tune.write_value(committed, "workflow.skip-focused-tests", "yes")
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    move(fake, card["id"], idList=project.cfg.lists["impl"])
    agents = Agents(project, fake, monkeypatch)
    try:
        agent = agents.activate(card, "impl")
        (agent.worktree / "fix.py").write_text("x = 1\n")
        git(agent.worktree, "add", "fix.py")
        git(agent.worktree, "commit", "-q", "-m", "fix")
        data = agent.ok("task")
    finally:
        agents.release_all()
    assert data["workflow"]["tests"] == tests and data["workflow"].get("verify") in (False, None)
    assert data["workflow"]["skip_focused_tests"] is skip_focused
    assert data["card_instructions"].startswith("## agent: all\nThe full test suite failed on commit c246e0c")
    assert data["desc"].startswith("The full test suite failed") and "## agent:" not in data["desc"]


def test_the_tail_is_the_end_of_the_log_and_the_description_fits(project, fake):
    text = "first line\n" + "`" * 3990 + "\n" + "last line\n"
    releasecard.report(project, failure(project, text, command="c" * 20000))
    [card] = fix_cards(fake)
    desc = card["desc"]
    assert "first line" not in desc and "last line" in desc
    assert len(desc.encode("utf-16-le")) // 2 <= cardsections.DESCRIPTION_LIMIT
    assert desc.rstrip().endswith("a test that does not always pass.")
    assert uploads(fake, card["id"])[0][1] == text.encode()


def test_credentials_are_redacted_and_other_lines_stay(project, fake, monkeypatch):
    monkeypatch.setenv("MY_API_TOKEN", "sk-very-secret-value")
    text = f"token: x\nkey={KEY} token={TOKEN}\nuses sk-very-secret-value here\n".encode() + b"\xff\n"
    releasecard.report(project, failure(project, text, command="run sk-very-secret-value"))
    [card] = fix_cards(fake)
    [(_, content)] = uploads(fake, card["id"])
    for body in (card["desc"], content.decode()):
        assert "token: x" in body and KEY not in body and TOKEN not in body and "sk-very-secret-value" not in body


def test_upload_failure_gives_the_path_in_a_comment(project, fake):
    fake.inject("POST", r"/attachments$", "400", times=5)
    what = failure(project)
    reported = releasecard.report(project, what)
    [card] = fix_cards(fake)
    assert reported.card["id"] == card["id"] and reported.error and card["url"] in reported.text
    assert "not complete" in reported.text
    [comment] = fake.card_comments(card["id"])
    assert str(what.log) in comment and "could not be attached" in comment
    assert items(project, card["id"]) == {integrate.SKIP_FULL: "complete"}


def test_item_failure_is_reported_and_the_log_still_attached(project, fake):
    fake.inject("POST", r"/checklists", "400", times=5)
    reported = releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    assert reported.error and "not complete" in reported.text
    assert [name for name, _ in uploads(fake, card["id"])] == ["full-suite-c246e0c.log"]
    assert state(project)["fix_card"]["id"] == card["id"]


def test_uncertain_creation_names_the_title(project, fake):
    fake.inject("POST", r"^/1/cards$", "500")
    reported = releasecard.report(project, failure(project))
    assert reported.card is None and reported.error
    assert "uncertain" in reported.text and "Fix the full test suite at `c246e0c`" in reported.text
    assert state_missing(project)


def state_missing(project):
    return not (releasecard.state_dir(project.paths) / "state.json").exists()


def test_a_refused_creation_creates_nothing(project, fake):
    fake.inject("POST", r"^/1/cards$", "400")
    reported = releasecard.report(project, failure(project))
    assert reported.card is None and reported.text.startswith("No card was created:") and state_missing(project)


def test_another_binding_writes_nothing(project, fake):
    board = fake.state["boards"][project.cfg.board_id]
    board["desc"] = write_registry_block("test board", {
        "registry-id": "0" * 32, "host": socket.gethostname(), "clone": "/x", "board-version": "2"})
    reported = releasecard.report(project, failure(project))
    assert reported.card is None and reported.error and reported.text.startswith("No card was created:")
    assert not fix_cards(fake)


def move(fake, card_id, **fields):
    fake.state["cards"][card_id].update(fields)


@pytest.mark.parametrize("key", ["analysis", "impl", "review", "integration", "blocked"])
def test_the_open_card_gets_a_comment_and_the_log_in_any_list(project, fake, key):
    """F§8 test 8: no second card while the last one is open."""
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    move(fake, card["id"], idList=project.cfg.lists.get(key, card["idList"]), name="Renamed")
    newer = "d1234567" + "2" * 32
    reported = releasecard.report(project, failure(project, "newer output\n", commit=newer, ticket="T-0002"))
    assert len(fake.state["cards"]) == 1 and reported.card["id"] == card["id"] and reported.error is None
    assert "still open" in reported.text
    [comment] = fake.card_comments(card["id"])
    assert "d123456" in comment and newer in comment and "merge-base --is-ancestor" in comment
    assert "newer output" in comment and len(comment) <= trello.COMMENT_MAX
    assert [name for name, _ in uploads(fake, card["id"])] == ["full-suite-c246e0c.log", "full-suite-d123456.log"]


def test_a_repeat_of_the_same_run_comments_once(project, fake):
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    for _ in range(2):
        releasecard.report(project, failure(project, ticket="T-0002"))
    assert len(fake.card_comments(card["id"])) == 1


@pytest.mark.parametrize("how", ["done", "archived", "deleted", "moved"])
def test_a_card_no_longer_open_makes_a_new_one(project, fake, how):
    first = releasecard.report(project, failure(project)).card["id"]
    if how == "done":
        move(fake, first, idList=project.cfg.lists["done"])
    elif how == "archived":
        move(fake, first, closed=True)
    elif how == "moved":
        move(fake, first, idBoard="f" * 24, idList="e" * 24)
    else:
        del fake.state["cards"][first]
    second = releasecard.report(project, failure(project, ticket="T-0002"))
    assert second.card["id"] != first and state(project)["fix_card"]["id"] == second.card["id"]


@pytest.mark.parametrize("content", ["not json", "[1]", '{"fix_card": 3}', '{"fix_card": {"id": 4}}', "{}"])
def test_a_malformed_state_counts_as_no_card(project, fake, content):
    folder = releasecard.state_dir(project.paths)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(content)
    assert releasecard.report(project, failure(project)).card is not None


def test_an_unreadable_open_card_makes_no_second_one(project, fake):
    card = releasecard.report(project, failure(project)).card
    fake.inject("GET", rf"/1/cards/{card['id']}", "500", times=20)
    reported = releasecard.report(project, failure(project, ticket="T-0002"))
    assert reported.card is None and reported.error and "could not be updated" in reported.text
    assert card["url"] in reported.text
    assert len(fake.state["cards"]) == 1


def test_a_refused_comment_on_the_open_card_still_ticks_and_attaches(project, fake, monkeypatch):
    fake.inject("POST", r"/checklists", "400")
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    assert items(project, card["id"]) == {}
    before = len(uploads(fake, card["id"]))

    def refused(*args, **kwargs):
        raise KankanError(Status.TRELLO_ERROR, "trello 400")
    monkeypatch.setattr(project.trello, "comment_once", refused)
    reported = releasecard.report(project, failure(project, ticket="T-0002"))
    assert reported.card["id"] == card["id"] and card["url"] in reported.text
    assert "still open" in reported.text and "could not be added (trello 400)" in reported.text
    assert "got a comment" not in reported.text and reported.error
    assert items(project, card["id"]) == {integrate.SKIP_FULL: "complete"}
    assert len(uploads(fake, card["id"])) == before + 1
    assert len(fix_cards(fake)) == 1


def test_a_missing_log_is_reported(project, fake):
    what = failure(project)
    what.log.unlink()
    reported = releasecard.report(project, what)
    assert reported.card is not None and reported.error


def test_a_missing_tick_is_named_and_added_at_the_next_failure(project, fake):
    fake.inject("POST", r"/checklists", "400")
    first = releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    assert f"tick `{integrate.SKIP_FULL}`" in first.text and items(project, card["id"]) == {}
    second = releasecard.report(project, failure(project, ticket="T-0002"))
    assert second.error is None and items(project, card["id"]) == {integrate.SKIP_FULL: "complete"}


def test_an_unticked_item_stays_unticked(project, fake):
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    [item] = checklists.items(project.board.card(card["id"], LIVE), checklists.WORKFLOW)
    project.trello.set_check_item(card["id"], item.id, False)
    releasecard.report(project, failure(project, ticket="T-0002"))
    assert items(project, card["id"]) == {integrate.SKIP_FULL: "incomplete"}


def interrupt(monkeypatch, target, name):
    def raising(*args, **kwargs):
        raise KeyboardInterrupt
    monkeypatch.setattr(target, name, raising)


def test_an_interrupted_creation_is_uncertain(project, fake, monkeypatch):
    interrupt(monkeypatch, project.trello, "create_card")
    reported = releasecard.report(project, failure(project))
    assert reported.card is None and reported.error == "interrupted"
    assert "uncertain" in reported.text and "Fix the full test suite at `c246e0c`" in reported.text


def test_an_interruption_before_the_creation_creates_nothing(project, fake, monkeypatch):
    interrupt(monkeypatch, project.board, "snapshot")
    reported = releasecard.report(project, failure(project))
    assert reported.text == "No card was created: interrupted" and reported.error == "interrupted"


@pytest.mark.parametrize("target, name", [("trello", "upload_attachment"), ("trello", "create_checklist"),
                                          ("module", "atomic_write_json")])
def test_an_interruption_after_the_creation_keeps_the_card(project, fake, monkeypatch, target, name):
    with monkeypatch.context() as patch:
        if target == "module":
            real, calls = releasecard.atomic_write_json, []

            def once(path, data):
                if path.name == "state.json" and not calls:
                    calls.append(path)
                    raise KeyboardInterrupt
                real(path, data)
            patch.setattr(releasecard, name, once)
        else:
            interrupt(patch, project.trello, name)
        reported = releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    assert reported.card["id"] == card["id"] and reported.error and card["url"] in reported.text
    assert "interrupted" in reported.text and "may be missing" in reported.text
    assert state(project)["fix_card"]["id"] == card["id"]
    releasecard.report(project, failure(project, ticket="T-0002"))
    assert len(fix_cards(fake)) == 1


def test_an_interrupted_read_of_the_board_gives_the_known_card(project, fake, monkeypatch):
    card = releasecard.report(project, failure(project)).card
    interrupt(monkeypatch, project.board, "snapshot")
    reported = releasecard.report(project, failure(project, ticket="T-0002"))
    assert reported.card is None and card["url"] in reported.text and "could not be updated" in reported.text


def test_an_interrupted_update_of_the_open_card_names_it(project, fake, monkeypatch):
    releasecard.report(project, failure(project))
    [card] = fix_cards(fake)
    with monkeypatch.context() as patch:
        interrupt(patch, project.trello, "comment_once")
        reported = releasecard.report(project, failure(project, ticket="T-0002"))
    assert reported.card["id"] == card["id"] and reported.error
    assert "still open" in reported.text and card["url"] in reported.text and "may be missing" in reported.text
    releasecard.report(project, failure(project, ticket="T-0003"))
    assert len(fix_cards(fake)) == 1
