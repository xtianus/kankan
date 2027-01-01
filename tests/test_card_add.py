"""``kankan card add`` (card creation F§§1-3, T§4): placement, destination, content checks and write outcomes."""
import contextlib
import io
import json

import pytest

from kankan import boardsettings, cli, dispatcher, normalize
from kankan.boardreader import BoardReader
from kankan.config import registry_block, save_config, write_registry_block
from kankan.refstore import INTEGRATION_PREFIX
from tests.helpers import bind_project

CLAUDE = "claude-opus55-medium"
PROMPT = "Investigate why login expires after 30 seconds.\n\n- check the session\n- **fix** it\n"


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


def run(*argv, as_json=True):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["card", "add", *argv, *(["--json"] if as_json else [])])
    if not as_json:
        return code, out.getvalue(), err.getvalue()
    return code, json.loads(out.getvalue().strip().splitlines()[-1])


def creates(fake):
    return [r for r in fake.requests if r[0] == "POST" and r[1] == "/1/cards"]


def ordered(fake, list_id):
    return [c["id"] for c in sorted((c for c in fake.state["cards"].values()
                                     if c["idList"] == list_id and not c.get("closed")), key=lambda c: c["pos"])]


def add_list(fake, project, name, closed=False):
    return fake.add_list(project.cfg.board_id, name, closed=closed)


def test_card_at_the_top_with_title_and_multiline_description(project, fake):
    """F§3 test 1: no --pos puts the card at the top of the list named exactly, with the title and the description
    unchanged, and the envelope gives the link."""
    analysis = project.cfg.lists["analysis"]
    other = fake.add_card(analysis, "Older")
    name = fake.state["lists"][analysis]["name"]
    code, envelope = run(name, "Fix login timeout", PROMPT)
    assert code == 0, envelope
    data = envelope["data"]
    card = fake.state["cards"][data["card"]]
    assert card["name"] == "Fix login timeout" and card["desc"] == PROMPT
    assert ordered(fake, analysis) == [data["card"], other["id"]]
    assert data == {"card": card["id"], "short": card["shortLink"], "url": card["url"], "list": analysis,
                    "list_name": name}
    assert card["url"] in envelope["message"]


def test_text_output_prints_the_url(project, fake):
    code, out, _ = run(project.cfg.lists["impl"], "Task", "Do it.", as_json=False)
    assert code == 0
    card = next(c for c in fake.state["cards"].values() if c["name"] == "Task")
    assert card["url"] in out


def test_list_id_bottom_and_numeric_positions(project, fake):
    """F§3 test 2: by list ID at the bottom, by unique name at a numeric position, also in a user-managed list."""
    mine = add_list(fake, project, "Ideas")
    first = fake.add_card(mine["id"], "First", pos=100)
    last = fake.add_card(mine["id"], "Last", pos=300)
    code, bottom = run(mine["id"], "Bottom", "b", "--pos", "bottom")
    assert code == 0, bottom
    code, middle = run("Ideas", "Middle", "m", "--pos", "2e2")
    assert code == 0, middle
    code, integer = run("Ideas", "Early", "e", "--pos=150")
    assert code == 0, integer
    assert fake.state["cards"][middle["data"]["card"]]["pos"] == 200
    assert ordered(fake, mine["id"]) == [first["id"], integer["data"]["card"], middle["data"]["card"], last["id"],
                                         bottom["data"]["card"]]


def test_list_id_takes_precedence_over_a_name(project, fake):
    """F§3 test 4: a valid open list ID selects that list even when another list's name is that string."""
    target = add_list(fake, project, "Target")
    add_list(fake, project, target["id"])
    code, envelope = run(target["id"], "Task", "d")
    assert code == 0 and envelope["data"]["list"] == target["id"]


@pytest.mark.parametrize("pos", ["middle", "1e999", "nan", "inf", "0x10", "1.2.3", ""])
def test_malformed_positions_are_usage_errors(project, fake, pos):
    code, envelope = run(project.cfg.lists["impl"], "Task", "d", f"--pos={pos}")
    assert envelope["status"] == "usage_error" and code == 41
    assert creates(fake) == []


@pytest.mark.parametrize("title, desc", [("", "d"), ("  ", "d"), ("Task", ""), ("Task", " \n"),
                                         ("Two\nlines", "d"), ("Trailing\n", "d"), ("Sep arated", "d")])
def test_blank_or_multiline_content_is_refused_before_any_write(project, fake, title, desc):
    code, envelope = run(project.cfg.lists["impl"], title, desc)
    assert envelope["status"] == "usage_error", envelope
    assert creates(fake) == []


def test_ambiguous_unknown_and_unavailable_lists(project, fake):
    """F§3 test 4: an ambiguous name lists the IDs, an unknown or archived list lists the open lists; nothing is
    created."""
    one, two = add_list(fake, project, "Twin"), add_list(fake, project, "Twin")
    archived = add_list(fake, project, "Old", closed=True)
    code, envelope = run("Twin", "Task", "d")
    assert envelope["status"] == "needs_action" and code == 14
    assert {entry["id"] for entry in envelope["data"]["lists"]} == {one["id"], two["id"]}
    assert one["id"] in envelope["message"] and two["id"] in envelope["message"]
    for wanted in ("Nowhere", archived["id"], "Old", "twin"):
        code, envelope = run(wanted, "Task", "d")
        assert envelope["status"] == "needs_action", wanted
        names = {entry["name"] for entry in envelope["data"]["lists"]}
        assert "Twin" in names and "Old" not in names
    assert creates(fake) == []


def test_reserved_titles(project, fake, git_repo):
    """F§3 test 5: a state prefix is refused everywhere; reserved and setting titles, and the control card of an owned
    integration branch, only in the `kankan` list."""
    kankan_list = project.cfg.lists["kankan"]
    project.refs.create(INTEGRATION_PREFIX + "26-cms", project.refs.write_blob({"branch": "26-cms"}))
    for title in ("✅ Fix login", "\U0001F477 Busy", "\U0001F6A6 Waiting"):
        code, envelope = run(project.cfg.lists["analysis"], title, "d")
        assert envelope["status"] == "needs_action" and "prefix" in envelope["message"]
    for title in ("Alerts", "Global Commands", "Instructions", "Login", "Analysis Agents", "Team Review Agents", "Integration 26-cms"):
        code, envelope = run(kankan_list, title, "d")
        assert envelope["status"] == "needs_action" and "reserved" in envelope["message"], title
    assert creates(fake) == []
    assert run(project.cfg.lists["analysis"], "Alerts", "d")[0] == 0
    assert run(kankan_list, "Integration other", "d")[0] == 0


def test_board_rejection_is_a_definite_failure(project, fake):
    """F§3 test 6: a position the board refuses gives the reason, without credentials."""
    code, envelope = run(project.cfg.lists["impl"], "Task", "d", "--pos=-5")
    assert envelope["status"] == "trello_error" and code == 21
    assert envelope["data"]["status"] == 400 and envelope["data"]["title"] == "Task"
    fake.inject("POST", "^/1/cards$", "404")
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "trello_error"
    assert fake.token not in envelope["message"] and "[redacted]" in envelope["message"]
    assert not [c for c in fake.state["cards"].values() if c["name"] == "Task"]


def test_lost_answer_is_uncertain_and_never_retried(project, fake):
    """F§3 test 6, T§3: the card is created but the answer is lost: one request, one card, needs_reconciliation with
    the destination and the title."""
    impl = project.cfg.lists["impl"]
    fake.inject("POST", "^/1/cards$", "late_success")
    code, envelope = run(impl, "Task", "d")
    assert envelope["status"] == "needs_reconciliation" and code == 30
    assert envelope["data"] == {"list": impl, "list_name": fake.state["lists"][impl]["name"], "title": "Task"}
    assert len(creates(fake)) == 1
    assert len([c for c in fake.state["cards"].values() if c["name"] == "Task"]) == 1


@pytest.mark.parametrize("fault", ["truncate", "500"])
def test_unreadable_or_server_error_answers_are_uncertain(project, fake, fault):
    fake.inject("POST", "^/1/cards$", fault)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "needs_reconciliation", envelope
    assert len(creates(fake)) == 1


@pytest.mark.parametrize("answer", [
    lambda status, card: (status, {k: v for k, v in card.items() if k != "url"}),  # incomplete
    lambda status, card: (status, {**card, "id": 1, "shortLink": ["x"]}),  # wrong types
    lambda status, card: (201, {}),  # another success status without a card
])
def test_unconfirmed_answers_are_uncertain(project, fake, monkeypatch, answer):
    original = fake.route

    def route(method, path, p):
        status, payload = original(method, path, p)
        if method == "POST" and path == "/1/cards" and isinstance(payload, dict):
            return answer(status, payload)
        return status, payload
    monkeypatch.setattr(fake, "route", route)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "needs_reconciliation", envelope


@pytest.mark.parametrize("field", ["id", "shortLink", "url"])
def test_blank_answer_fields_are_uncertain(project, fake, monkeypatch, field):
    """T§3: a whitespace-only id, shortLink or url does not confirm the card."""
    original = fake.route

    def route(method, path, p):
        status, payload = original(method, path, p)
        if method == "POST" and path == "/1/cards" and isinstance(payload, dict):
            return status, {**payload, field: "  "}
        return status, payload
    monkeypatch.setattr(fake, "route", route)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "needs_reconciliation" and code == 30, envelope
    assert len(creates(fake)) == 1


def _echo_token(fake, monkeypatch, before):
    """The board refuses the create with a body echoing the token after ``before`` characters."""
    original = fake.route

    def route(method, path, p):
        if method == "POST" and path == "/1/cards":
            return 400, "x" * before + fake.token + " y"
        return original(method, path, p)
    monkeypatch.setattr(fake, "route", route)


@pytest.mark.parametrize("before", [100, 150, 190])
def test_rejection_reason_never_shows_part_of_a_credential(project, fake, monkeypatch, before):
    """T§3: the reason is redacted before it is shortened, so a token cut by a length limit leaves no fragment."""
    _echo_token(fake, monkeypatch, before)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "trello_error", envelope
    assert "faketoken" not in json.dumps(envelope)


def test_error_body_is_redacted_before_it_is_shortened(project, fake, monkeypatch):
    """The client keeps 200 characters of an error body: a token crossing that limit leaves no fragment."""
    _echo_token(fake, monkeypatch, 180)
    status, text = project.trello._request("POST", "/1/cards", body={"idList": "x"}, retry=False)
    assert status == 400 and "faketoken" not in text and text.startswith("x" * 180)


def _broken_mark(monkeypatch):
    def broken(self, effect):
        raise OSError("disk full")
    monkeypatch.setattr(BoardReader, "on_write", broken)


def test_a_failing_cache_mark_keeps_a_confirmed_create(project, fake, monkeypatch):
    """T§3: a failing mark of the local board cache after a confirmed create keeps the link, with a warning."""
    _broken_mark(monkeypatch)
    impl = project.cfg.lists["impl"]
    code, envelope = run(impl, "Task", "d")
    assert envelope["status"] == "success" and code == 0, envelope
    card = fake.state["cards"][envelope["data"]["card"]]
    assert card["name"] == "Task" and envelope["data"]["url"] in envelope["message"]
    assert "disk full" in envelope["data"]["cache_warning"] and "disk full" in envelope["message"]
    assert len(creates(fake)) == 1


def test_a_failing_cache_mark_keeps_a_definite_rejection(project, fake, monkeypatch):
    """T§3: a failing mark after a definite rejection still reports the board's reason."""
    _broken_mark(monkeypatch)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d", "--pos=-5")
    assert envelope["status"] == "trello_error" and code == 21, envelope
    assert envelope["data"]["status"] == 400 and "refused" in envelope["message"]


def test_a_failing_cache_mark_keeps_a_lost_create_uncertain(project, fake, monkeypatch):
    _broken_mark(monkeypatch)
    impl = project.cfg.lists["impl"]
    fake.inject("POST", "^/1/cards$", "late_success")
    code, envelope = run(impl, "Task", "d")
    assert envelope["status"] == "needs_reconciliation" and code == 30, envelope
    assert envelope["data"]["list"] == impl and envelope["data"]["title"] == "Task"
    assert "disk full" in envelope["data"]["cache_warning"] and "disk full" in envelope["message"]
    assert len(creates(fake)) == 1
    assert len([c for c in fake.state["cards"].values() if c["name"] == "Task"]) == 1


def test_rate_limited_create_is_uncertain(project, fake):
    """T§3: a 429 is not a refusal: the POST is not retried and its outcome is unknown."""
    fake.inject("POST", "^/1/cards$", "429")
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "needs_reconciliation" and code == 30, envelope
    assert len(creates(fake)) == 1


def _answer_after_create(fake, monkeypatch, status):
    """The board creates the card, then answers ``status`` instead of the card."""
    original = fake.route

    def route(method, path, p):
        answer = original(method, path, p)
        if method == "POST" and path == "/1/cards":
            return status, "elsewhere"
        return answer
    monkeypatch.setattr(fake, "route", route)


@pytest.mark.parametrize("status", [301, 303, 307])
def test_a_redirect_leaves_the_creation_uncertain(project, fake, monkeypatch, status):
    """T§3: a redirect does not confirm or refuse the POST: needs_reconciliation with the destination and title."""
    _answer_after_create(fake, monkeypatch, status)
    impl = project.cfg.lists["impl"]
    code, envelope = run(impl, "Task", "d")
    assert envelope["status"] == "needs_reconciliation" and code == 30, envelope
    assert envelope["data"] == {"list": impl, "list_name": fake.state["lists"][impl]["name"], "title": "Task"}
    assert len(creates(fake)) == 1


@pytest.mark.parametrize("status", [401, 403])
def test_refused_credentials_are_a_definite_rejection(project, fake, monkeypatch, status):
    """T§3: the client's 401/403 rejection keeps its config_error status and is reported as a refusal."""
    original = fake.route

    def route(method, path, p):
        if method == "POST" and path == "/1/cards":
            return status, "unauthorized"
        return original(method, path, p)
    monkeypatch.setattr(fake, "route", route)
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "config_error" and code == 40, envelope
    assert "refused" in envelope["message"] and envelope["data"]["title"] == "Task"
    assert len(creates(fake)) == 1


def test_truncated_rejection_stays_definite(project, fake):
    fake.inject("POST", "^/1/cards$", "truncate")
    code, envelope = run(project.cfg.lists["impl"], "Task", "d", "--pos=-5")
    assert envelope["status"] == "trello_error" and envelope["data"]["status"] == 400, envelope


def test_values_starting_with_a_dash_after_the_delimiter(project, fake):
    """The options first, then ``--`` and the three values (the skill's form)."""
    mine = add_list(fake, project, "-dashed")
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = cli.main(["card", "add", "--json", "--pos=1e3", "--", "-dashed", "-title", "- item\n- item"])
    envelope = json.loads(out.getvalue())
    assert code == 0, envelope
    card = fake.state["cards"][envelope["data"]["card"]]
    assert (card["idList"], card["name"], card["desc"], card["pos"]) == (mine["id"], "-title", "- item\n- item", 1000)


def test_stale_binding_is_refused(project, fake):
    """T§2: the binding is checked on the read that chooses the list."""
    board = fake.state["boards"][project.cfg.board_id]
    board["desc"] = write_registry_block(board["desc"], {**registry_block(board["desc"]), "registry-id": "other"})
    code, envelope = run(project.cfg.lists["impl"], "Task", "d")
    assert envelope["status"] == "config_error"
    assert creates(fake) == []


def test_card_created_in_normalization_is_normalized(project, fake, monkeypatch):
    """F§3 test 3: a card created by the command in `Normalization` is normalized like any other."""
    project.cfg.agents = {"phases": {phase: [{"type": CLAUDE, "max": 1}]
                                     for phase in ("analysis", "impl", "review", "integration")}}
    save_config(project.paths, project.cfg)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    code, envelope = run("kk: Normalization", "Fix login timeout", PROMPT)
    assert code == 0, envelope
    report = dispatcher.cycle(project, start=lambda project, name: True)
    card = fake.state["cards"][envelope["data"]["card"]]
    assert (card["id"], "normalized") in report.normalized
    assert card["name"] == normalize.NORMALIZED + "Fix login timeout"
    assert project.cfg.labels["hold"] in card["idLabels"]
