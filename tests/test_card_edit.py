"""``kankan card read`` and ``kankan card edit`` (card reading and editing F§§2-4, T§§1-4)."""
import contextlib
import copy
import fcntl
import io
import json
import os

import pytest

from kankan import cli
from kankan.boardreader import BoardReader
from kankan.cards import Record
from kankan.config import registry_block, write_registry_block
from kankan.refstore import Create, RefStore, Update, card_ref
from tests.helpers import bind_project

DESC = "Investigate why login expires.\n\n- check the **session**\n\n```\n  indented\n```\n"
NEW = "# New\n\nLine two\n\n- one\n- two\n"
UNCERTAIN = "the description may or may not have been replaced; repeating the same edit is safe"
REFUSED_ROLES = ["kankan", "impl", "review", "integration", "blocked", "done"]


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.chdir(git_repo)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def card(project, fake):
    return fake.add_card(project.cfg.lists["analysis"], "Fix login", desc=DESC)


def raw(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = cli.main(["card", *argv])
    return code, out.getvalue(), err.getvalue()


def run(action, *argv):
    code, out, _ = raw(action, *argv, "--json")
    assert len(out.strip().splitlines()) == 1, out
    return code, json.loads(out)


def puts(fake):
    return [r for r in fake.requests if r[0] == "PUT"]


def writes(fake):
    return [r for r in fake.requests if r[0] != "GET"]


def state_of(fake, card):
    return fake.state["cards"][card["id"]]


def list_name(fake, project, role):
    return fake.state["lists"][project.cfg.lists[role]]["name"]


def put_record(project, card, **fields):
    record = Record(card=card["id"], short=card["shortLink"], stage="analysis", **fields)
    write_ref(project, card, record.to_dict())


def write_ref(project, card, blob):
    oid = project.refs.write_blob(blob)
    assert project.refs.transaction([Create(card_ref(card["id"]), oid)])


def wrap_route(fake, monkeypatch, before=None, after=None):
    """Call ``before(method, path, p)`` or ``after(method, path, p, status, payload)`` around the fake's route; a
    non-None result of either replaces the answer."""
    original = fake.route

    def route(method, path, p):
        if before is not None:
            replaced = before(method, path, p)
            if replaced is not None:
                return replaced
        status, payload = original(method, path, p)
        if after is not None:
            replaced = after(method, path, p, status, payload)
            if replaced is not None:
                return replaced
        return status, payload
    monkeypatch.setattr(fake, "route", route)


def is_card_put(method, path):
    return method == "PUT" and path.startswith("/1/cards/")


def is_board_read(method, path, p):
    return method == "GET" and path.startswith("/1/boards/") and "cards" in p


def after_board_read(fake, monkeypatch, change):
    """``change()`` runs once, after the first board read was answered: between the snapshot and the lock."""
    done = []

    def after(method, path, p, status, payload):
        if is_board_read(method, path, p) and not done:
            done.append(True)
            payload = copy.deepcopy(payload)
            change()
            return status, payload
    wrap_route(fake, monkeypatch, after=after)
    return done


# ---------------------------------------------------------------------- reading (F§3, T§1)

@pytest.mark.parametrize("desc", [DESC, "no final break", "two breaks\n\n", ""],
                         ids=["multiline", "no-break", "two-breaks", "empty"])
def test_read_gives_the_exact_description(project, fake, card, desc):
    """F§3, T§1: JSON has the exact text; text mode prints it and nothing else, with a final break unless empty."""
    state_of(fake, card)["desc"] = desc
    code, envelope = run("read", card["shortLink"])
    assert code == 0, envelope
    assert envelope["data"] == {"card": card["id"], "short": card["shortLink"], "title": "Fix login", "desc": desc,
                                "url": card["url"], "list": project.cfg.lists["analysis"],
                                "list_name": list_name(fake, project, "analysis")}
    assert card["shortLink"] in envelope["message"] and list_name(fake, project, "analysis") in envelope["message"]
    if desc:
        assert desc not in envelope["message"]
    code, out, err = raw("read", card["shortLink"])
    assert (code, err) == (0, "")
    assert out == (desc if not desc or desc.endswith("\n") else desc + "\n")
    assert writes(fake) == []


@pytest.mark.parametrize("role", ["kankan", "normalization", "analysis", "impl", "review", "integration", "blocked",
                                  "done", None], ids=lambda role: role or "users-list")
def test_read_works_in_every_list(project, fake, role):
    """F§3, F§5.2: every configured list and a user's list; no write."""
    list_id = project.cfg.lists[role] if role else fake.add_list(project.cfg.board_id, "Ideas")["id"]
    card = fake.add_card(list_id, "Card", desc=DESC)
    code, envelope = run("read", card["id"])
    assert code == 0 and envelope["data"]["desc"] == DESC and envelope["data"]["list"] == list_id, envelope
    assert writes(fake) == []


def test_read_of_a_held_card(project, fake, card):
    """F§3: reading works while an agent works on the card."""
    put_record(project, card, holder="analysis-claude-1", held="active", assignment="a")
    code, envelope = run("read", card["id"])
    assert code == 0 and envelope["data"]["desc"] == DESC, envelope
    assert writes(fake) == []


# ---------------------------------------------------------------------- the card argument (F§2, T§2)

def set_short(fake, card, short="AbCd1234"):
    state_of(fake, card)["shortLink"] = short
    return short


@pytest.mark.parametrize("form", [
    "{id}", "{short}", " {short}\n", "https://trello.com/c/{short}", "http://trello.com/c/{short}",
    "https://trello.com/c/{short}/", "https://trello.com/c/{short}/12-fix-login",
    "https://trello.com/c/{short}?x=1", "https://trello.com/c/{short}#comment-1",
])
@pytest.mark.parametrize("action", ["read", "edit"])
def test_every_card_form_selects_the_card(project, fake, card, action, form):
    """F§5.3, T§2: ID, short link and link, with or without what follows the short link."""
    short = set_short(fake, card)
    fake.add_card(project.cfg.lists["analysis"], "Other")
    value = form.format(id=card["id"], short=short)
    argv = [value] + ([NEW] if action == "edit" else [])
    code, envelope = run(action, *argv)
    assert code == 0 and envelope["data"]["card"] == card["id"], envelope


@pytest.mark.parametrize("value", [
    "", "   ", "abc", "AbCd123", "AbCd12345", "AbCd-234", "A" * 24, "0" * 23,
    "trello.com/c/AbCd1234", "https://trello.com/b/AbCd1234", "https://example.com/c/AbCd1234",
    "https://trello.com/c/AbCd123", "https://trello.com/c/AbCd12345", "ftp://trello.com/c/AbCd1234",
    "https://trello.com/c/AbCd1234x/1-a",
])
@pytest.mark.parametrize("action", ["read", "edit"])
def test_a_malformed_card_value_is_a_usage_error(project, fake, action, value):
    """F§2, T§2: refused with the text of F§2, before the board is read."""
    fake.requests.clear()
    code, envelope = run(action, value, *([NEW] if action == "edit" else []))
    assert (code, envelope["status"]) == (41, "usage_error"), envelope
    assert envelope["message"] == f"`{value}` is not a card: give its ID, its short link or its link"
    assert fake.requests == []


def missing_cards(project, fake):
    """The values that name no open card of the board (F§2)."""
    card = fake.add_card(project.cfg.lists["analysis"], "Mine", desc=DESC)
    set_short(fake, card)
    archived = fake.add_card(project.cfg.lists["analysis"], "Archived")
    fake.user_archive(archived["id"])
    closed = fake.add_list(project.cfg.board_id, "Old", closed=True)
    hidden = fake.add_card(closed["id"], "Hidden")
    other_board = fake.add_board("other")
    foreign = fake.add_card(fake.add_list(other_board["id"], "Theirs")["id"], "Foreign")
    return {"unknown-id": "0" * 24, "unknown-short": "zzzzzzzz", "other-case": "aBcD1234",
            "archived": archived["id"], "archived-short": archived["shortLink"], "archived-list": hidden["id"],
            "archived-list-short": hidden["shortLink"], "other-board": foreign["id"],
            "other-board-link": f"https://trello.com/c/{foreign['shortLink']}"}


@pytest.mark.parametrize("which", ["unknown-id", "unknown-short", "other-case", "archived", "archived-short",
                                   "archived-list", "archived-list-short", "other-board", "other-board-link"])
@pytest.mark.parametrize("action", ["read", "edit"])
def test_a_card_that_is_not_an_open_card_of_the_board_is_not_found(project, fake, action, which):
    """F§2, F§5.7: the text of F§2, nothing changed."""
    value = missing_cards(project, fake)[which]
    wanted = value.rsplit("/", 1)[-1]
    before = copy.deepcopy(fake.state["cards"])
    code, envelope = run(action, value, *([NEW] if action == "edit" else []))
    assert (code, envelope["status"]) == (14, "needs_action"), envelope
    assert envelope["message"] == f"no open card of this board has the ID or link `{wanted}`"
    assert writes(fake) == [] and fake.state["cards"] == before


# ---------------------------------------------------------------------- editing (F§4)

@pytest.mark.parametrize("new", [NEW, "- item\n- item", "-x", "  padded  \n\n"],
                         ids=["multiline", "dash-list", "dash", "padded"])
def test_edit_replaces_only_the_description(project, fake, card, new):
    """F§4, F§5.1: the text is sent as given; only desc (and the activity date) changes; the texts of F§4."""
    fake.add_label(project.cfg.board_id, "mine")
    state_of(fake, card)["idLabels"] = [project.cfg.labels["hold"]]
    before = copy.deepcopy(fake.state)
    code, out, err = raw("edit", "--json", "--", card["id"], new)
    envelope = json.loads(out)
    assert code == 0, envelope
    name = list_name(fake, project, "analysis")
    assert envelope["message"] == \
        f"description of card `{card['shortLink']}` replaced (`Fix login` in `{name}`): {card['url']}"
    assert envelope["data"] == {"card": card["id"], "short": card["shortLink"], "title": "Fix login",
                                "url": card["url"], "list": project.cfg.lists["analysis"], "list_name": name}
    assert state_of(fake, card)["desc"] == new
    after = copy.deepcopy(fake.state)
    for state in (before, after):
        state["cards"][card["id"]].pop("desc")
        state["cards"][card["id"]].pop("dateLastActivity", None)
        state.pop("actions", None)
        state.pop("card_actions", None)
    assert after == before
    assert len(puts(fake)) == 1


def test_edit_text_output(project, fake, card):
    """F§4: without --json the success sentence is printed."""
    code, out, _ = raw("edit", card["shortLink"], NEW)
    assert code == 0
    assert out == (f"description of card `{card['shortLink']}` replaced (`Fix login` in "
                   f"`{list_name(fake, project, 'analysis')}`): {card['url']}\n")


@pytest.mark.parametrize("blank", ["", "   ", " \n\t\n"])
def test_a_blank_description_is_refused_before_any_request(project, fake, card, blank):
    """F§4: the text of card add."""
    fake.requests.clear()
    code, envelope = run("edit", card["id"], blank)
    assert (code, envelope["status"]) == (41, "usage_error")
    assert envelope["message"] == "the card description is empty"
    assert fake.requests == [] and state_of(fake, card)["desc"] == DESC


@pytest.mark.parametrize("renamed", [False, True], ids=["name", "renamed"])
@pytest.mark.parametrize("role", REFUSED_ROLES)
def test_a_card_in_a_closed_list_is_refused(project, fake, role, renamed):
    """F§4.1: the lists are recognized by role, and the refusal gives the current name."""
    if renamed:
        fake.state["lists"][project.cfg.lists[role]]["name"] = f"Mine {role}"
    name = list_name(fake, project, role)
    card = fake.add_card(project.cfg.lists[role], "Card", desc=DESC)
    code, envelope = run("edit", card["id"], NEW)
    assert (code, envelope["status"]) == (14, "needs_action"), envelope
    assert envelope["message"] == (f"card `{card['shortLink']}` is in `{name}`: the description of a card in that "
                                   "list cannot be edited")
    assert puts(fake) == [] and state_of(fake, card)["desc"] == DESC


@pytest.mark.parametrize("role", ["normalization", "analysis", None], ids=lambda role: role or "users-list")
def test_other_lists_allow_the_edit(project, fake, role):
    """F§4.1-4.2, F§5.6: Normalization with HOLD, Analysis and a user's list; title and HOLD stay."""
    list_id = project.cfg.lists[role] if role else fake.add_list(project.cfg.board_id, "Ideas")["id"]
    card = fake.add_card(list_id, "Card", desc=DESC)
    state_of(fake, card)["idLabels"] = [project.cfg.labels["hold"]]
    code, envelope = run("edit", card["id"], NEW)
    assert code == 0, envelope
    assert state_of(fake, card)["desc"] == NEW and state_of(fake, card)["name"] == "Card"
    assert state_of(fake, card)["idLabels"] == [project.cfg.labels["hold"]]


@pytest.mark.parametrize("held", ["assigned", "active"])
def test_a_held_card_is_refused_and_editable_once_given_back(project, fake, card, held):
    """F§4.2, F§5.5: the refusal names the instance; after the release the same edit succeeds."""
    put_record(project, card, holder="analysis-claude-1", assignment="a", held=held)
    code, envelope = run("edit", card["id"], NEW)
    assert (code, envelope["status"]) == (14, "needs_action"), envelope
    assert envelope["message"] == (f"card `{card['shortLink']}` is held by `analysis-claude-1`: its description "
                                   "cannot be edited until the instance gives it back")
    assert envelope["data"]["holder"] == "analysis-claude-1" and puts(fake) == []
    old = project.refs.read(card_ref(card["id"]))
    released = Record.from_blob(old.meta).evolve(holder=None, assignment=None, held=None)
    assert project.refs.transaction([Update(card_ref(card["id"]), project.refs.write_blob(released.to_dict()),
                                            old.oid)])
    assert run("edit", card["id"], NEW)[0] == 0
    assert state_of(fake, card)["desc"] == NEW


def test_a_record_without_a_holder_allows_the_edit(project, fake, card):
    """T§3: a record left by the workflow, without a holder."""
    put_record(project, card)
    code, envelope = run("edit", card["id"], NEW)
    assert code == 0, envelope


def test_a_held_card_in_a_closed_list_gets_the_list_refusal(project, fake):
    """F§4.2."""
    card = fake.add_card(project.cfg.lists["impl"], "Card", desc=DESC)
    put_record(project, card, holder="impl-claude-1", assignment="a", held="active")
    code, envelope = run("edit", card["id"], NEW)
    assert "cannot be edited" in envelope["message"] and "held by" not in envelope["message"], envelope
    assert puts(fake) == []


@pytest.mark.parametrize("blob", [{"schema": 999}, {"schema": 2, "unexpected": 1}], ids=["schema", "no-card"])
def test_an_unreadable_record_needs_action(project, fake, card, blob):
    """T§3: the holder is unknown: needs_action naming `kankan reconcile`, never needs_reconciliation."""
    write_ref(project, card, blob)
    code, envelope = run("edit", card["id"], NEW)
    assert (code, envelope["status"]) == (14, "needs_action"), envelope
    assert "kankan reconcile" in envelope["message"] and card["shortLink"] in envelope["message"]
    assert puts(fake) == [] and state_of(fake, card)["desc"] == DESC


# ---------------------------------------------------------------------- races and the lock (T§3)

def test_a_card_moved_between_the_snapshot_and_the_lock_is_refused(project, fake, card, monkeypatch):
    """T§3: the card is read again under the lock."""
    done = after_board_read(fake, monkeypatch, lambda: fake.user_move(card["id"], project.cfg.lists["impl"]))
    code, envelope = run("edit", card["id"], NEW)
    assert done and envelope["status"] == "needs_action", envelope
    assert f"is in `{list_name(fake, project, 'impl')}`" in envelope["message"]
    assert puts(fake) == []


def test_a_card_archived_between_the_snapshot_and_the_lock_is_not_found(project, fake, card, monkeypatch):
    """T§3: a card archived meanwhile is not found."""
    done = after_board_read(fake, monkeypatch, lambda: fake.user_archive(card["id"]))
    code, envelope = run("edit", card["id"], NEW)
    assert done and envelope["message"] == f"no open card of this board has the ID or link `{card['id']}`", envelope
    assert puts(fake) == []


def test_a_card_taken_between_the_snapshot_and_the_lock_is_refused(project, fake, card, monkeypatch):
    """T§3: the record is read under the lock."""
    done = after_board_read(fake, monkeypatch, lambda: put_record(
        project, card, holder="analysis-claude-1", assignment="a", held="assigned"))
    code, envelope = run("edit", card["id"], NEW)
    assert done and "is held by `analysis-claude-1`" in envelope["message"], envelope
    assert puts(fake) == []


def test_the_checks_and_the_write_happen_under_the_project_lock(project, fake, card, monkeypatch):
    """T§3: another file description cannot take the lock during the second card read, the read of the record and
    the PUT, and can afterwards."""
    path = project.paths.kankan_dir / "project.lock"

    def locked():
        fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        finally:
            os.close(fd)
        return False

    seen = []

    def before(method, path_, p):
        if path_.startswith("/1/cards/"):
            seen.append((method, locked()))
    wrap_route(fake, monkeypatch, before=before)
    original = RefStore.read

    def read(self, ref):
        if ref == card_ref(card["id"]):
            seen.append(("record", locked()))
        return original(self, ref)
    monkeypatch.setattr(RefStore, "read", read)
    assert run("edit", card["id"], NEW)[0] == 0
    assert seen == [("GET", True), ("record", True), ("PUT", True)] and not locked()


# ---------------------------------------------------------------------- outcomes (F§4.4, T§4)

def assert_uncertain(envelope, card, status="trello_error"):
    assert envelope["status"] == status, envelope
    assert envelope["message"].endswith(": " + UNCERTAIN), envelope
    assert envelope["data"]["card"] == card["id"]


@pytest.mark.parametrize("fault, status, code", [("400", "trello_error", 21), ("401", "config_error", 40),
                                                 ("403", "config_error", 40), ("404", "trello_error", 21)])
def test_a_4xx_is_a_refusal(project, fake, card, fault, status, code):
    """T§4: the board's refusal keeps its status, is reported once and leaves the description."""
    fake.inject("PUT", "^/1/cards/", fault)
    exit_code, envelope = run("edit", card["id"], NEW)
    assert (exit_code, envelope["status"]) == (code, status), envelope
    assert envelope["message"].startswith(
        f"the board refused to edit the description of card `{card['shortLink']}`: ")
    assert UNCERTAIN not in envelope["message"]
    assert fake.token not in envelope["message"]
    assert len(puts(fake)) == 1 and state_of(fake, card)["desc"] == DESC


@pytest.mark.parametrize("before_chars", [0, 100, 180, 190])
def test_a_credential_echoed_in_the_reason_is_redacted(project, fake, card, monkeypatch, before_chars):
    """T§4: reasons go through ``redact``, also when the token crosses a length limit."""
    def before(method, path, p):
        if is_card_put(method, path):
            return 400, "x" * before_chars + fake.token + " " + fake.key
    wrap_route(fake, monkeypatch, before=before)
    code, envelope = run("edit", card["id"], NEW)
    assert envelope["status"] == "trello_error", envelope
    assert "faketoken" not in json.dumps(envelope) and fake.token not in json.dumps(envelope)
    assert fake.key not in json.dumps(envelope)


@pytest.mark.parametrize("fault", ["500", "503", "429"])
def test_a_persisting_server_error_is_a_network_error(project, fake, card, virtual_time, fault):
    """T§4: transient failures after the client's retries are network_error with the sentence on repeating."""
    fake.inject("PUT", "^/1/cards/", fault, times=20)
    code, envelope = run("edit", card["id"], NEW)
    assert code == 20, envelope
    assert_uncertain(envelope, card, "network_error")
    assert len(puts(fake)) > 1


def test_a_transient_error_is_retried(project, fake, card, virtual_time):
    """T§4: the PUT is idempotent and the client retries it."""
    fake.inject("PUT", "^/1/cards/", "500")
    assert run("edit", card["id"], NEW)[0] == 0
    assert len(puts(fake)) == 2 and state_of(fake, card)["desc"] == NEW


def test_a_lost_answer_is_repairable_by_repeating_the_edit(project, fake, card, virtual_time):
    """F§5.8: the write happened, every answer was lost: repeating the same edit succeeds and gives the link."""
    fake.inject("PUT", "^/1/cards/", "late_success", times=20)
    code, envelope = run("edit", card["id"], NEW)
    assert_uncertain(envelope, card, "network_error")
    assert state_of(fake, card)["desc"] == NEW
    fake.faults.clear()
    code, envelope = run("edit", card["id"], NEW)
    assert code == 0 and card["url"] in envelope["message"], envelope


def test_a_truncated_answer_is_uncertain(project, fake, card):
    """T§4."""
    fake.inject("PUT", "^/1/cards/", "truncate")
    code, envelope = run("edit", card["id"], NEW)
    assert code == 21
    assert_uncertain(envelope, card)


@pytest.mark.parametrize("status", [301, 302, 303, 307])
def test_a_redirect_is_uncertain(project, fake, card, monkeypatch, status):
    """T§4: a redirect neither confirms nor refuses."""
    def before(method, path, p):
        if is_card_put(method, path):
            return status, "https://example.invalid/elsewhere"
    wrap_route(fake, monkeypatch, before=before)
    code, envelope = run("edit", card["id"], NEW)
    assert_uncertain(envelope, card)


@pytest.mark.parametrize("answer", [
    lambda payload: {}, lambda payload: {k: v for k, v in payload.items() if k != "id"},
    lambda payload: {**payload, "id": "0" * 24}, lambda payload: [], lambda payload: "ok",
], ids=["empty", "no-id", "other-id", "list", "string"])
def test_an_answer_without_the_cards_id_is_uncertain(project, fake, card, monkeypatch, answer):
    """T§4: only an answer with the edited card's id confirms the edit."""
    def after(method, path, p, status, payload):
        if is_card_put(method, path):
            return 200, answer(payload)
    wrap_route(fake, monkeypatch, after=after)
    code, envelope = run("edit", card["id"], NEW)
    assert_uncertain(envelope, card)


def test_an_answer_with_only_the_id_confirms_the_edit(project, fake, card, monkeypatch):
    """T§4: whatever other fields it lacks; the values come from the read before the write."""
    def after(method, path, p, status, payload):
        if is_card_put(method, path):
            return 200, {"id": card["id"]}
    wrap_route(fake, monkeypatch, after=after)
    code, envelope = run("edit", card["id"], NEW)
    assert code == 0 and envelope["data"]["title"] == "Fix login" and envelope["data"]["url"] == card["url"], envelope


@pytest.mark.parametrize("fault", [None, "400"], ids=["confirmed", "refused"])
def test_a_failing_cache_mark_is_uncertain(project, fake, card, monkeypatch, fault):
    """T§4: the mark of the local board cache fails: the answer is the unclear one, also over a refusal (accepted
    limitation)."""
    def broken(self, effect):
        raise OSError("disk full " + fake.token)
    monkeypatch.setattr(BoardReader, "on_write", broken)
    if fault:
        fake.inject("PUT", "^/1/cards/", fault)
    code, envelope = run("edit", card["id"], NEW)
    assert_uncertain(envelope, card)
    assert "disk full" in envelope["message"] and fake.token not in envelope["message"]


# ---------------------------------------------------------------------- the binding

@pytest.mark.parametrize("action", ["read", "edit"])
def test_a_stale_binding_is_refused(project, fake, card, action):
    """T§2: both commands check the binding on their own live read."""
    board = fake.state["boards"][project.cfg.board_id]
    board["desc"] = write_registry_block(board["desc"], {**registry_block(board["desc"]), "registry-id": "other"})
    code, envelope = run(action, card["id"], *([NEW] if action == "edit" else []))
    assert (code, envelope["status"]) == (40, "config_error"), envelope
    assert writes(fake) == [] and state_of(fake, card)["desc"] == DESC
