"""Answers and handoffs of question cards (workflow technical §11.4-§11.6), ported from ``tests/test_qa_answer.py``:
the parts of a long text, the journal and its crash points, `answer`, `handoff`, the checkout checks and the commit
check (workflow functional §15 test 20)."""
import os
import threading
from types import SimpleNamespace

import pytest

from kankan import auditlog, costs, faults, gitutil
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.trello import COMMENT_MAX, comment_text
from kankan import activation, checklists, instancestate, messages, qa, qa_answer
from tests.agent_helpers import CODEX, Agents, configure, record_of
from tests.helpers import bind_project

OPS = [f"qa-0123456789abcdef-0123456789abcdef-{i}" for i in range(1, 40)]


# ---------------------------------------------------------------------- parts

def _fits(pieces, ops=OPS):
    return all(len(comment_text(piece, op)) <= COMMENT_MAX for piece, op in zip(pieces, ops))


def _bodies(pieces):
    count = len(pieces)
    return [piece[len(f"{index}/{count}\n\n"):] for index, piece in enumerate(pieces, 1)]


def test_short_text_is_one_comment_without_prefix():
    assert qa_answer.chunks("the answer", mention="@bob", op_ids=OPS) == ["the answer\n\n@bob"]
    assert qa_answer.chunks("the answer", mention="", op_ids=OPS, note="Prompt cache") == ["the answer\n\nPrompt cache"]


def test_long_text_gets_numbered_parts_within_the_limit_and_one_mention_and_note():
    paragraph = ("word " * 199 + "word") + "\n\n"
    text = (paragraph * 40).rstrip()
    pieces = qa_answer.chunks(text, mention="@bob @alice", op_ids=OPS, note="Prompt cache may expire at 10:00 (UTC).")
    count = len(pieces)
    assert count >= 3 and _fits(pieces)
    for index, piece in enumerate(pieces, 1):
        assert piece.startswith(f"{index}/{count}\n\n")
        assert ("@bob @alice" in piece) == (index == count) == ("Prompt cache" in piece)
    assert pieces[-1].endswith("\n\n@bob @alice\n\nPrompt cache may expire at 10:00 (UTC).")


def test_split_prefers_a_blank_line_then_a_newline_then_a_hard_cut():
    text = "A" * 10000 + "\n\n" + "B" * 5000 + "\nC" + "C" * 5000
    pieces = qa_answer.chunks(text, mention="", op_ids=OPS)
    assert _fits(pieces) and _bodies(pieces) == ["A" * 10000, "B" * 5000 + "\nC" + "C" * 5000]
    text = "A" * 10000 + "\n" + "B" * 10000
    assert _bodies(qa_answer.chunks(text, mention="", op_ids=OPS)) == ["A" * 10000, "B" * 10000]
    text = "A" * 40000
    pieces = qa_answer.chunks(text, mention="@bob", op_ids=OPS)
    assert len(pieces) == 3 and _fits(pieces)
    bodies = _bodies(pieces)
    bodies[-1] = bodies[-1][:-len("\n\n@bob")]
    assert "".join(bodies) == text
    assert COMMENT_MAX - 4 <= len(comment_text(pieces[0], OPS[0])) <= COMMENT_MAX


def test_split_counts_utf16_units_as_trello_does():
    text = "\U0001F600" * 20000
    pieces = qa_answer.chunks(text, mention="", op_ids=OPS)
    assert len(pieces) == 3
    assert all(len(comment_text(piece, op).encode("utf-16-le")) // 2 <= COMMENT_MAX
               for piece, op in zip(pieces, OPS))
    assert "".join(_bodies(pieces)) == text


def test_chunks_refuses_an_empty_text():
    with pytest.raises(KankanError) as err:
        qa_answer.chunks("  \n", mention="@bob", op_ids=OPS)
    assert err.value.status == Status.USAGE_ERROR


# ---------------------------------------------------------------------- fixtures

@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=False)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def question(project, fake, name="Why?"):
    card = fake.add_card(project.cfg.lists["impl"], name, desc="How does it work?")
    fake.user_label(card["id"], project.cfg.labels["question"])
    checklists.ensure_items(project.board, project.board.card(card["id"], LIVE), checklists.USER_COMMANDS,
                            [(checklists.QUESTION_DONE, False)])
    return card


@pytest.fixture
def conv(project, fake, agents, monkeypatch):
    """A question card activated for impl-claude-1 with one question comment, its first turn started."""
    card = question(project, fake)
    asked = fake.user_comment(card["id"], "and what about X?")["id"]
    agent = agents.activate(card, "impl", kind="question")
    task = agent.state().task
    token = qa.first(project, agent.lease, task)
    return SimpleNamespace(project=project, fake=fake, agent=agent, card=card, question=asked, token=token,
                           worktree=agent.worktree, integration=task["integration"], monkeypatch=monkeypatch,
                           conversation=task["conversation"])


def holding(env, lease=None):
    return qa_answer.Holding(env.project, lease or env.agent.lease, env.agent.state().task)


def answer(env, text, turn=None, kind="answer"):
    return qa_answer.run(holding(env), turn or env.token, text, kind)


def turn_file(env):
    return qa.read_turn(env.project.paths, env.conversation)


def marked(env, prefix="qa"):
    return [text for text in env.fake.card_comments(env.card["id"]) if f"`kankan:{prefix}-" in text]


def signal(env):
    return env.agent.state().signal


def posts(env):
    return sum(1 for method, path in env.fake.requests if method == "POST" and path.endswith("/actions/comments"))


def long_text(paragraphs=40):
    return (("word " * 199 + "word") + "\n\n") * paragraphs


def git(worktree, *args):
    return gitutil.out(worktree, list(args))


# ---------------------------------------------------------------------- answer

def test_answer_posts_records_coverage_and_signals_waiting(conv):
    result = answer(conv, "It works like this.")
    comments = marked(conv)
    assert len(comments) == 1 and comments[0].startswith("It works like this.\n\n")
    assert comments[0].count("\n\n@boardowner\n") == 1  # the card never had members: its creator is mentioned
    assert comments[0].endswith(f"`kankan:qa-{conv.conversation}-{conv.token}-1`")
    assert result["comments"] and result["card"] == conv.card["id"]
    assert turn_file(conv)["covered"] == {"comment": conv.question, "attachments": []}
    assert signal(conv)["kind"] == "waiting" and signal(conv)["payload"]["turn"] == conv.token
    assert qa_answer.read_pending(conv.project.paths, conv.conversation) is None
    assert conv.fake.card_list(conv.card["id"]) == conv.project.cfg.lists["impl"]
    assert record_of(conv.project, conv.card["id"]).holder == conv.agent.instance


def test_answer_through_the_command_line(conv, tmp_path):
    summary = tmp_path / "answer.md"
    summary.write_text("From a file.\n")
    data = conv.agent.ok("answer", "--turn", conv.token, "--file", str(summary))
    assert data["comments"] and marked(conv)[0].startswith("From a file.")
    code, envelope = conv.agent.run("answer", "--turn", conv.token, "--file", str(summary), "and text")
    assert code == Status.USAGE_ERROR.exit_code and envelope["status"] == "usage_error"
    code, envelope = conv.agent.run("ask", "why?")
    assert envelope["status"] == "usage_error"  # a question card answers, it never asks


def test_a_comment_posted_during_the_answer_is_not_covered(conv, monkeypatch):
    real = conv.project.trello.comment_once
    late = {}

    def comment_once(card_id, text, op_id):
        late.setdefault("id", conv.fake.user_comment(conv.card["id"], "one more thing")["id"])
        return real(card_id, text, op_id)
    monkeypatch.setattr(conv.project.trello, "comment_once", comment_once)
    answer(conv, "answer")
    assert turn_file(conv)["covered"]["comment"] == conv.question
    assert qa.pending_inputs(conv.project, conv.card["id"], conv.conversation) == qa.Inputs([late["id"]], [])


def test_covered_follows_turn_coverage_with_context_and_previous(conv):
    att = conv.fake.add_attachment(conv.card["id"], "https://example.com/a")["id"]
    newer = conv.fake.user_comment(conv.card["id"], "context comment")["id"]
    task = conv.agent.state().task
    token = qa.start_turn(conv.project, conv.agent.lease, task, qa.Inputs([conv.question], [att]),
                          qa.Inputs([newer], []))
    answer(conv, "answer", token)
    assert turn_file(conv)["covered"] == {"comment": newer, "attachments": [att]}
    token = qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([conv.question], []))
    answer(conv, "again", token)
    assert turn_file(conv)["covered"] == {"comment": newer, "attachments": [att]}


# ---------------------------------------------------------------------- the journal and its crash points

@pytest.mark.parametrize("crashes", [1, 2])
def test_long_answer_parts_complete_after_crash_at_each_part(conv, monkeypatch, crashes):
    """Workflow F§15 test 20: a crash after any part completes the answer without duplicates, by the next `answer`
    or by the launcher's ``complete_pending``."""
    text = long_text()
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    for done in range(1, crashes + 1):
        with pytest.raises(faults.SimulatedCrash):
            answer(conv, text)
        assert len(marked(conv)) == done
    pending = qa_answer.read_pending(conv.project.paths, conv.conversation)
    assert (pending["kind"], pending["turn"], pending["hash"]) == ("answer", conv.token, qa_answer.text_hash(text))
    assert len(pending["chunks"]) == 3 and len(pending["posted"]) == crashes and pending["card"] == conv.card["id"]
    monkeypatch.delenv("KANKAN_FAULT")
    before = posts(conv)
    if crashes == 1:
        answer(conv, text)
    else:
        task = conv.agent.state().task
        assert qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task,
                                          signal=True) == "answer"
    assert posts(conv) - before == 3 - crashes
    assert [c.split("\n", 1)[0] for c in marked(conv)] == ["1/3", "2/3", "3/3"]
    assert "Prompt cache" in marked(conv)[-1] and not any("Prompt cache" in c for c in marked(conv)[:-1])
    assert turn_file(conv)["covered"]["comment"] == conv.question and signal(conv)["kind"] == "waiting"


@pytest.mark.parametrize("change", ["moved", "hold"])
def test_card_moved_or_on_hold_between_parts_gets_no_further_part(conv, monkeypatch, change):
    """Workflow F§15 test 20: a card moved (or put on `HOLD`) between two parts receives no further part; a late
    `answer` or `handoff` then answers ``not_owner`` without posting."""
    real = conv.project.trello.comment_once
    seen = []

    def comment_once(card_id, text, op_id):
        comment = real(card_id, text, op_id)
        seen.append(op_id)
        if change == "moved":
            conv.fake.user_move(conv.card["id"], conv.project.cfg.lists["done"])
        else:
            conv.fake.user_label(conv.card["id"], conv.project.cfg.labels["hold"])
        return comment
    monkeypatch.setattr(conv.project.trello, "comment_once", comment_once)
    with pytest.raises(KankanError) as err:
        answer(conv, long_text())
    assert err.value.status == Status.NOT_OWNER
    assert len(seen) == 1 and len(marked(conv)) == 1 and signal(conv) is None
    monkeypatch.setattr(conv.project.trello, "comment_once", real)
    for kind in ("answer", "handoff"):
        code, envelope = conv.agent.run(kind, "--turn", conv.token, "late text")
        assert envelope["status"] == "not_owner", envelope
    assert len(marked(conv)) == 1 and not marked(conv, "qh")


def test_late_answer_after_a_release_is_not_owner_and_leaves_no_directory(conv):
    assert activation.release_active(conv.project, conv.agent.lease, conv.card["id"], "hold")
    code, envelope = conv.agent.run("answer", "--turn", conv.token, "late")
    assert envelope["status"] == "not_owner" and marked(conv) == []
    # the conversation stays in the record (released, not ended): its directory too, no orphan re-created
    assert qa.conversations(conv.project.paths) == [conv.conversation]


def test_another_text_for_the_same_turn_while_pending_gives_needs_action(conv, monkeypatch):
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, long_text())
    monkeypatch.delenv("KANKAN_FAULT")
    with pytest.raises(KankanError) as err:
        answer(conv, "something else")
    assert err.value.status == Status.NEEDS_ACTION
    with pytest.raises(KankanError) as err:
        answer(conv, long_text(), kind="handoff")  # the identity includes the kind
    assert err.value.status == Status.NEEDS_ACTION
    assert len(marked(conv)) == 1 and not marked(conv, "qh")


def test_another_text_after_the_turn_was_answered_gives_needs_action(conv):
    answer(conv, "first")
    instancestate.update_state(conv.project.paths, conv.agent.instance, lambda s: setattr(s, "signal", None))
    again = answer(conv, "first")  # the same answer: nothing new
    assert len(marked(conv)) == 1 and again["comments"] and signal(conv) is None
    with pytest.raises(KankanError) as err:
        answer(conv, "second")
    assert err.value.status == Status.NEEDS_ACTION and len(marked(conv)) == 1


def test_two_concurrent_answers_post_each_part_once(conv):
    text = long_text()
    errors = []

    def run():
        try:
            answer(conv, text)
        except Exception as err:  # pragma: no cover - reported below
            errors.append(err)
    threads = [threading.Thread(target=run) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    assert [c.split("\n", 1)[0] for c in marked(conv)] == ["1/3", "2/3", "3/3"]


@pytest.mark.parametrize("fault", ["v2_qa_before_covered", "v2_qa_after_covered", "v2_qa_after_signal"])
def test_crash_around_the_coverage_is_completed_by_complete_pending(conv, monkeypatch, fault):
    monkeypatch.setenv("KANKAN_FAULT", fault)
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, "answer")
    monkeypatch.delenv("KANKAN_FAULT")
    before = len(conv.fake.requests)
    task = conv.agent.state().task
    assert qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task,
                                      signal=True) == "answer"
    assert not any(method == "POST" for method, _ in conv.fake.requests[before:])
    assert len(marked(conv)) == 1 and turn_file(conv)["covered"] == {"comment": conv.question, "attachments": []}
    assert signal(conv)["payload"]["turn"] == conv.token
    assert qa_answer.read_pending(conv.project.paths, conv.conversation) is None
    assert qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task) is None


def test_complete_pending_with_a_replaced_lease_is_not_owner(conv, monkeypatch):
    from dataclasses import replace
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_before_covered")
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, "answer")
    monkeypatch.delenv("KANKAN_FAULT")
    stale = replace(conv.agent.lease, ref_oid="0" * 39 + "1")
    with pytest.raises(KankanError) as err:
        qa_answer.complete_pending(conv.project, conv.conversation, lease=stale, task=conv.agent.state().task,
                                   signal=True)
    assert err.value.status == Status.NOT_OWNER and signal(conv) is None


def test_complete_pending_after_an_end_racing_the_lock_leaves_no_directory(conv, monkeypatch):
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, long_text())
    monkeypatch.delenv("KANKAN_FAULT")
    task = conv.agent.state().task
    conv.fake.user_move(conv.card["id"], conv.project.cfg.lists["done"])
    real = qa.conversation_lock

    def ending_first(paths, conversation, timeout):
        # the conversation ends (the record deleted) between the pending.json check and the lock
        monkeypatch.setattr(qa, "conversation_lock", real)
        from kankan.refstore import card_ref
        value = conv.project.refs.read(card_ref(conv.card["id"]))
        conv.project.refs.delete(card_ref(conv.card["id"]), value.oid)
        return real(paths, conversation, timeout)
    monkeypatch.setattr(qa, "conversation_lock", ending_first)
    with pytest.raises(KankanError) as err:
        qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task)
    assert err.value.status == Status.NOT_OWNER
    assert qa.conversations(conv.project.paths) == []


def test_an_end_while_answer_holds_the_lock_leaves_no_directory(conv, monkeypatch):
    real = conv.project.trello.comment_once

    def comment_once(card_id, text, op_id):
        comment = real(card_id, text, op_id)
        # the record is deleted while `answer` holds the conversation lock: the deletion only tries it
        from kankan.refstore import card_ref
        value = conv.project.refs.read(card_ref(conv.card["id"]))
        conv.project.refs.delete(card_ref(conv.card["id"]), value.oid)
        done = []
        ender = threading.Thread(target=lambda: done.append(qa.discard_conversation(conv.project.paths,
                                                                                     conv.conversation)))
        ender.start()
        ender.join()
        assert done == [False]
        return comment
    monkeypatch.setattr(conv.project.trello, "comment_once", comment_once)
    with pytest.raises(KankanError) as err:
        answer(conv, "answer")
    assert err.value.status == Status.NOT_OWNER
    assert any(e["event"] == "qa_discard_busy" for e in auditlog.read(conv.project.paths))
    assert qa.conversations(conv.project.paths) == []


def test_a_pending_operation_of_an_older_turn_is_completed_first_without_its_signal(conv, monkeypatch):
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_part")
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, long_text())
    monkeypatch.delenv("KANKAN_FAULT")
    later = conv.fake.user_comment(conv.card["id"], "one more")["id"]
    token = qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([later], []))
    task = conv.agent.state().task
    assert qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task,
                                      signal=True) is None  # nothing of the current turn
    assert len(marked(conv)) == 3 and turn_file(conv)["covered"]["comment"] == conv.question
    assert signal(conv) is None
    answer(conv, "the new answer", token)
    assert len(marked(conv)) == 4 and turn_file(conv)["covered"]["comment"] == later
    assert signal(conv)["payload"]["turn"] == token


# ---------------------------------------------------------------------- the checkout checks

def test_crash_between_the_turn_file_and_the_instance_state_posts_nothing_until_a_new_turn(conv, monkeypatch):
    """A crash after the next turn's file is saved and before the instance state names it: an answer for the older
    turn is refused without posting; the turn started again is answered once."""
    later = conv.fake.user_comment(conv.card["id"], "one more")["id"]
    monkeypatch.setenv("KANKAN_FAULT", "v2_qa_after_turn_saved")
    with pytest.raises(faults.SimulatedCrash):
        qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([later], []))
    monkeypatch.delenv("KANKAN_FAULT")
    assert conv.agent.state().task["turn"] == conv.token != turn_file(conv)["token"]
    with pytest.raises(KankanError) as err:
        answer(conv, "answer")
    assert err.value.status == Status.NEEDS_ACTION and marked(conv) == []
    token = qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([later], []))
    assert conv.agent.state().task["turn"] == token == turn_file(conv)["token"]
    answer(conv, "the answer", token)
    assert len(marked(conv)) == 1 and turn_file(conv)["covered"]["comment"] == later


def test_stale_turn_gives_needs_action(conv):
    qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([conv.question], []))
    with pytest.raises(KankanError) as err:
        answer(conv, "answer")
    assert err.value.status == Status.NEEDS_ACTION and "kankan task" in err.value.message
    assert marked(conv) == []


def test_dirty_checkout_gives_needs_action_listing_the_files(conv):
    (conv.worktree / "scratch.txt").write_text("x")
    code, envelope = conv.agent.run("answer", "--turn", conv.token, "answer")
    assert envelope["status"] == "needs_action" and "scratch.txt" in envelope["message"]
    assert "git stash -u" in envelope["message"] and marked(conv) == []


def test_moved_head_gives_needs_action_with_the_restore_command(conv):
    conv.agent.commit("f.txt", "x", "stray")
    with pytest.raises(KankanError) as err:
        answer(conv, "answer")
    assert err.value.status == Status.NEEDS_ACTION
    assert f"git checkout --detach {conv.integration}" in err.value.message and marked(conv) == []


def test_a_commit_with_head_restored_posts_the_answer_and_sets_error_once(conv):
    conv.agent.commit("f.txt", "x", "stray")
    git(conv.worktree, "checkout", "-q", "--detach", conv.integration)
    answer(conv, "answer")
    assert len(marked(conv)) == 1
    error = conv.project.cfg.labels["error"]
    assert error in conv.fake.state["cards"][conv.card["id"]]["idLabels"]
    assert conv.agent.state().label_causes[conv.card["id"]][error]["cause"] == "qa_commit"
    expected = messages.QA_COMMITTED.format(instance=conv.agent.instance)
    [report] = [text for text in conv.fake.card_comments(conv.card["id"]) if text.startswith(expected)]
    assert report.count("@boardowner") == 1
    token = qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([conv.question], []))
    answer(conv, "next", token)
    assert sum(text.startswith(expected) for text in conv.fake.card_comments(conv.card["id"])) == 1


def test_a_plain_checkout_is_not_reported_as_a_commit(conv):
    git(conv.worktree, "checkout", "-q", "--detach", "HEAD")
    git(conv.worktree, "checkout", "-q", "--detach", conv.integration)
    answer(conv, "answer")
    assert conv.project.cfg.labels["error"] not in conv.fake.state["cards"][conv.card["id"]]["idLabels"]


# ---------------------------------------------------------------------- handoff

def test_handoff_posts_the_summary_and_moves_the_card_to_the_bottom_of_analysis(conv):
    cfg = conv.project.cfg
    other = conv.fake.add_card(cfg.lists["analysis"], "already there")
    result = answer(conv, "Implement X as discussed.", kind="handoff")
    summary = marked(conv, "qh")
    assert len(summary) == 1 and summary[0].startswith("Implement X as discussed.")
    assert "Prompt cache" not in summary[0]
    assert summary[0].endswith(f"`kankan:qh-{conv.conversation}-{conv.token}-1`")
    analysis = sorted((c for c in conv.fake.state["cards"].values() if c["idList"] == cfg.lists["analysis"]),
                      key=lambda c: c["pos"])
    assert [c["id"] for c in analysis] == [other["id"], conv.card["id"]] and result["stage"] == "analysis"
    record = record_of(conv.project, conv.card["id"])
    assert (record.kind, record.stage, record.conversation, record.holder) == ("task", "analysis", None, None)
    assert record.handoff == {"comments": result["comments"]}
    raw = conv.fake.state["cards"][conv.card["id"]]
    assert cfg.labels["question"] not in raw["idLabels"]
    card = conv.project.board.card(conv.card["id"], LIVE)
    assert checklists.find(card, checklists.USER_COMMANDS, checklists.QUESTION_DONE) is None
    assert qa.conversations(conv.project.paths) == []
    assert signal(conv)["kind"] == "done" and signal(conv)["payload"]["turn"] == conv.token


def test_the_analyst_after_a_handoff_gets_the_summary_as_its_specification(conv, agents):
    """Workflow F§7, F§15 test 19: the analyst that takes a card handed over from a question gets the summary in its
    task, which prevails over the description (the question)."""
    answer(conv, "Implement X as discussed: add a pause button to the login page.", kind="handoff")
    analyst = agents.activate(conv.card, "analysis", name="analysis-codex-1", agent_type=CODEX)
    task = analyst.ok("task")
    assert task["kind"] == "task" and task["handoff"].startswith("Implement X as discussed: add a pause button")


def test_handoff_goes_to_the_top_of_normalization_when_used(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, normalization=True)
    configure(project, monkeypatch)
    agents = Agents(project, fake_trello, monkeypatch)
    try:
        card = question(project, fake_trello)
        first = fake_trello.add_card(project.cfg.lists["normalization"], "first")
        agent = agents.activate(card, "impl", kind="question")
        token = qa.first(project, agent.lease, agent.state().task)
        data = agent.ok("handoff", "--turn", token, "Implement X.")
        assert data["stage"] == "normalization"
        cards_there = sorted((c for c in fake_trello.state["cards"].values()
                              if c["idList"] == project.cfg.lists["normalization"]), key=lambda c: c["pos"])
        assert [c["id"] for c in cards_there] == [card["id"], first["id"]]
    finally:
        agents.release_all()


@pytest.mark.parametrize("change", ["hold", "moved"])
def test_handoff_refuses_a_card_on_hold_or_moved(conv, change):
    if change == "hold":
        conv.fake.user_label(conv.card["id"], conv.project.cfg.labels["hold"])
    else:
        conv.fake.user_move(conv.card["id"], conv.project.cfg.lists["done"])
    with pytest.raises(KankanError) as err:
        answer(conv, "summary", kind="handoff")
    assert err.value.status == Status.NOT_OWNER
    assert record_of(conv.project, conv.card["id"]).kind == "question" and marked(conv, "qh") == []


@pytest.mark.parametrize("fault", ["v2_qa_after_handoff_summary", "v2_qa_after_handoff_marks",
                                   "v2_transition_after_tx", "v2_transition_after_move"])
def test_crash_during_the_handoff_is_completed_by_complete_pending(conv, monkeypatch, fault):
    monkeypatch.setenv("KANKAN_FAULT", fault)
    with pytest.raises(faults.SimulatedCrash):
        answer(conv, "summary", kind="handoff")
    monkeypatch.delenv("KANKAN_FAULT")
    assert len(marked(conv, "qh")) == 1
    task = conv.agent.state().task
    if fault.startswith("v2_transition"):
        # the transition is written: convergence finishes the move, complete_pending only its own record
        from kankan.refstore import card_ref
        from kankan import cards, instances
        from tests.helpers import MemoryState, dispatcher_actor
        value = conv.project.refs.read(card_ref(conv.card["id"]))
        cards.converge(conv.project, dispatcher_actor(conv.project), {conv.card["id"]: value},
                       conv.project.board.snapshot(LIVE), liveness=instances.liveness_of(conv.project),
                       state=MemoryState())
    assert qa_answer.complete_pending(conv.project, conv.conversation, lease=conv.agent.lease, task=task,
                                      signal=True) == "handoff"
    record = record_of(conv.project, conv.card["id"])
    assert (record.kind, record.stage, record.holder, record.target_list) == ("task", "analysis", None, None)
    assert len(marked(conv, "qh")) == 1 and signal(conv)["kind"] == "done"
    assert conv.fake.card_list(conv.card["id"]) == conv.project.cfg.lists["analysis"]
    assert conv.project.cfg.labels["question"] not in conv.fake.state["cards"][conv.card["id"]]["idLabels"]
    assert qa.conversations(conv.project.paths) == []


def test_a_commit_before_a_handoff_is_reported_with_handoff_wording(conv):
    conv.agent.commit("f.txt", "x", "stray")
    git(conv.worktree, "checkout", "-q", "--detach", conv.integration)
    answer(conv, "implement X", kind="handoff")
    texts = conv.fake.card_comments(conv.card["id"])
    assert any(t.startswith(messages.QA_COMMITTED_HANDOFF.format(instance=conv.agent.instance)) for t in texts)
    assert not any(t.startswith(messages.QA_COMMITTED.format(instance=conv.agent.instance)) for t in texts)


def test_a_reported_commit_is_not_reported_again_in_a_later_turn(conv):
    """Review fix 2: the HEAD already reported is carried into the next turn: no second comment, and an `Error` the
    user removed is not added again."""
    error = conv.project.cfg.labels["error"]
    conv.agent.commit("f.txt", "x", "stray")
    qa_answer.turn_ended(conv.project, conv.agent.lease, conv.agent.state().task)
    expected = messages.QA_COMMITTED.format(instance=conv.agent.instance)
    assert sum(t.startswith(expected) for t in conv.fake.card_comments(conv.card["id"])) == 1
    conv.fake.user_label(conv.card["id"], error, add=False)
    qa.start_turn(conv.project, conv.agent.lease, conv.agent.state().task, qa.Inputs([conv.question], []))
    assert turn_file(conv)["reported"]
    qa_answer.turn_ended(conv.project, conv.agent.lease, conv.agent.state().task)
    assert sum(t.startswith(expected) for t in conv.fake.card_comments(conv.card["id"])) == 1
    assert error not in conv.fake.state["cards"][conv.card["id"]]["idLabels"]


def test_make_task_reads_the_board_outside_the_project_lock(conv, monkeypatch):
    """Review fix 4 (WT§3.4): under `project.lock` only the live card read, the transaction, the move and its
    comment; the label names come from a board read taken before it."""
    import contextlib
    held = []
    real_lock, real_snapshot = qa_answer.project_lock, conv.project.board.snapshot

    @contextlib.contextmanager
    def tracking(paths):
        with real_lock(paths):
            held.append(True)
            try:
                yield
            finally:
                held.pop()
    reads = []

    def snapshot(*args, **kwargs):
        reads.append(bool(held))
        return real_snapshot(*args, **kwargs)
    monkeypatch.setattr(qa_answer, "project_lock", tracking)
    monkeypatch.setattr(conv.project.board, "snapshot", snapshot)
    qa_answer.make_task(holding(conv), conv.token)
    assert reads and not any(reads)


# ---------------------------------------------------------------------- the token count (card-cost T§3.3)

def test_make_task_goes_on_in_a_new_row_of_the_same_assignment(conv):
    """The question's holding ends and a holding of the implementation begins, both of the same assignment."""
    task = conv.agent.state().task
    costs.begin(conv.project.paths, task, conv.agent.instance, "claude", os.environ, activated=True)
    conv.agent.ok("make-task", "--turn", conv.token)
    first, second = costs.load(conv.project.paths, conv.card["id"])["holdings"]
    assert (first["row"], second["row"]) == ("question", "impl")
    assert first["assignment"] == second["assignment"] == task["assignment"]
    assert (first["state"] != "open", second["state"]) == (True, "open")
    assert first["until"] <= second["started_at"]  # no tail: the same conversation goes on
