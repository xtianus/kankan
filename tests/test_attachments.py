"""Card attachments as task inputs in version 0.2 (skills technical §8): kankan's own uploads are inputs, downloads
are shared by every instance, bounded in size and time, never send credentials elsewhere, and are cleaned up; the
attachments board members add while an instance waits are forwarded with its next prompt (workflow T§20.3)."""
from pathlib import Path

import pytest

from kankan import attachments, forward
from kankan.launcher import Launcher
from tests.agent_helpers import CODEX, Agents, configure
from tests.helpers import bind_project
from tests.launcher_fakes import FakeTmux

CONTENT = b"hello attachment\n"


def make(git_repo, fake, monkeypatch, **settings):
    project = bind_project(git_repo, fake, monkeypatch, normalization=False, **settings)
    configure(project, monkeypatch)
    return project


@pytest.fixture
def fake(fake_trello):
    return fake_trello


@pytest.fixture
def project(git_repo, fake, monkeypatch):
    return make(git_repo, fake, monkeypatch)


@pytest.fixture
def agents(project, fake, monkeypatch):
    found = Agents(project, fake, monkeypatch)
    yield found
    found.release_all()


def download_requests(fake):
    return [path for _, path, _ in fake.auth_log if "/download/" in path]


def att_dir(project, card, att):
    return project.paths.kankan_dir / "attachments" / card["shortLink"] / att["id"]


def by_name(entries):
    return {entry["name"]: entry for entry in entries}


def test_kankan_uploads_are_inputs_and_shared_across_phases(project, fake, agents):
    """Skills T§8 "Who": a board member's file and kankan's own upload are downloaded; an outsider's attachment and a
    link kankan added are listed `not_member` without URL; a card link is a dependency, not listed. The reviewer of
    the card reuses the implementer's copy: one download each."""
    card = fake.add_card(project.cfg.lists["impl"], "Inputs")
    other = fake.add_card(project.cfg.lists["done"], "Dependency")  # satisfied: the card can be taken
    stranger = fake.add_member("stranger")
    fake.upload(card["id"], "user.txt", CONTENT)
    fake.upload(card["id"], "topic_plan.md", b"# Plan\n", member_id=fake.me["id"])
    fake.upload(card["id"], "outsider.txt", CONTENT, member_id=stranger["id"])
    fake.add_attachment(card["id"], "https://example.com/kankan-link", member_id=fake.me["id"])
    fake.add_attachment(card["id"], "https://example.com/spec")
    fake.add_attachment(card["id"], f"https://trello.com/c/{other['shortLink']}/2-dependency")
    implementer = agents.activate(card, "impl")
    found = by_name(implementer.ok("task")["attachments"])
    assert set(found) == {"user.txt", "topic_plan.md", "outsider.txt", "https://example.com/kankan-link",
                          "https://example.com/spec"}
    assert found["user.txt"]["status"] == "ok" and Path(found["user.txt"]["path"]).read_bytes() == CONTENT
    assert found["topic_plan.md"]["status"] == "ok" and Path(found["topic_plan.md"]["path"]).read_bytes() == b"# Plan\n"
    for name in ("outsider.txt", "https://example.com/kankan-link"):
        assert found[name]["status"] == "not_member" and "url" not in found[name] and "path" not in found[name]
    assert found["https://example.com/spec"]["status"] == "ok" and found["https://example.com/spec"]["kind"] == "link"
    assert len(download_requests(fake)) == 2

    from tests.agent_helpers import record_of, write_record
    write_record(project, card["id"], record_of(project, card["id"]).evolve(holder=None, assignment=None,
                                                                            held=None, session=None))
    fake.user_move(card["id"], project.cfg.lists["review"])
    reviewer = agents.activate(card, "review", name="review-codex-1", agent_type=CODEX)
    again = by_name(reviewer.ok("task")["attachments"])
    assert again["user.txt"]["path"] == found["user.txt"]["path"]
    assert len(download_requests(fake)) == 2


def test_attachment_rules(git_repo, fake, monkeypatch, external_host):
    """Skills T§8 "Download": `unexpected_url` gets no request; a redirect to another host gets no credential;
    a file above `attachment_max_bytes` is `too_large` with no partial copy; a name is sanitized inside the card's
    directory; no download starts after the 60 s budget; a removed attachment loses its local copy."""
    project = make(git_repo, fake, monkeypatch, attachment_max_bytes=100000)
    agents = Agents(project, fake, monkeypatch)
    try:
        card = fake.add_card(project.cfg.lists["impl"], "Rules")
        other = fake.add_card(project.cfg.lists["impl"], "Other")
        elsewhere = fake.upload(card["id"], "a.txt", CONTENT)
        elsewhere["url"] = f"{external_host.url}/1/cards/{card['id']}/attachments/{elsewhere['id']}/download/a.txt"
        wrong_card = fake.upload(card["id"], "b.txt", CONTENT)
        wrong_card["url"] = f"https://trello.com/1/cards/{other['id']}/attachments/{wrong_card['id']}/download/b.txt"
        redirected = fake.upload(card["id"], "r.bin", external_host.content)
        fake.redirect_download(redirected["id"], external_host.url + "/f")
        big = fake.upload(card["id"], "big.bin", b"x" * 100001)
        evil = fake.upload(card["id"], "../../evil.txt", CONTENT)
        agent = agents.activate(card, "impl")
        found = {entry["id"]: entry for entry in agent.ok("task")["attachments"]}
        assert found[elsewhere["id"]]["status"] == "unexpected_url" and found[wrong_card["id"]]["status"] == \
            "unexpected_url"
        assert all("path" not in found[att["id"]] for att in (elsewhere, wrong_card, big))
        assert found[big["id"]]["status"] == "too_large" and not att_dir(project, card, big).exists()
        assert not any(big["id"] in path for path in download_requests(fake))
        assert found[redirected["id"]]["status"] == "ok"
        assert Path(found[redirected["id"]]["path"]).read_bytes() == external_host.content
        assert len(external_host.requests) == 1  # the redirect only, never the unexpected URL
        assert not any(name.lower() == "authorization" for name in external_host.requests[0][1])
        evil_path = Path(found[evil["id"]]["path"])
        assert found[evil["id"]]["status"] == "ok" and evil_path.parent == att_dir(project, card, evil)
        assert ".." not in evil_path.name and "/" not in evil_path.name

        fake.remove_attachment(card["id"], evil["id"])
        agent.ok("task")
        assert not att_dir(project, card, evil).exists()

        fresh = fake.upload(card["id"], "late.txt", CONTENT)
        monkeypatch.setattr(attachments, "DOWNLOAD_BUDGET_SECONDS", 0)
        late = {entry["id"]: entry for entry in agent.ok("task")["attachments"]}[fresh["id"]]
        assert late["status"] == "error" and "run `kankan task` again" in late["message"]
        assert not any(fresh["id"] in path for path in download_requests(fake))
        monkeypatch.setattr(attachments, "DOWNLOAD_BUDGET_SECONDS", 60)
        assert {entry["id"]: entry for entry in agent.ok("task")["attachments"]}[fresh["id"]]["status"] == "ok"
    finally:
        agents.release_all()


def test_task_downloads_outside_project_lock(project, fake, agents, monkeypatch):
    """Downloads happen outside the project lock (workflow T§3.4): another process can take it meanwhile."""
    import fcntl
    card = fake.add_card(project.cfg.lists["impl"], "Lock")
    fake.upload(card["id"], "a.txt", CONTENT)
    agent = agents.activate(card, "impl")
    seen = []
    original = attachments._download

    def spy(*args, **kwargs):
        with open(project.paths.kankan_dir / "project.lock", "a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                seen.append("free")
                fcntl.flock(handle, fcntl.LOCK_UN)
            except BlockingIOError:
                seen.append("held")
        return original(*args, **kwargs)
    monkeypatch.setattr(attachments, "_download", spy)
    agent.ok("task")
    assert seen == ["free"]


def test_waiting_instance_gets_new_member_attachments(project, fake, agents):
    """Workflow T§20.3: the attachments board members added since the cursor are downloaded and listed in the
    forwarded prompt as name and local path, once; kankan's own and an outsider's are not forwarded."""
    card = fake.add_card(project.cfg.lists["impl"], "Waiting")
    agent = agents.activate(card, "impl")
    agent.ok("ask", "Can you send the log?")
    cursor = agent.state().comment_cursor[card["id"]]
    stranger = fake.add_member("stranger")
    fake.upload(card["id"], "outsider.txt", CONTENT, member_id=stranger["id"])
    fake.upload(card["id"], "mine.md", CONTENT, member_id=fake.me["id"])
    log = fake.upload(card["id"], "app.log", b"error line\n")
    fake.user_comment(card["id"], "Here it is.")
    launcher = Launcher(project, FakeTmux(), agent.instance)
    launcher.lease = agent.lease
    launcher.task = agent.state().task
    forward.poll(launcher)
    pending = agent.state().pending_forward
    assert pending is not None and pending["status"] == "queued"
    text = pending["text"]
    assert "Here it is." in text and "app.log: " in text and str(att_dir(project, card, log)) in text
    assert "outsider.txt" not in text and "mine.md" not in text
    assert agent.state().comment_cursor[card["id"]] == cursor
    forward.confirm(launcher, forward.forward_op_id(pending))
    assert agent.state().comment_cursor[card["id"]] > cursor
    # the next poll after confirmation forwards nothing again
    forward.poll(launcher)
    assert agent.state().pending_forward is None
    # an attachment alone, without a comment, is forwarded too
    fake.upload(card["id"], "second.log", b"more\n")
    forward.poll(launcher)
    pending = agent.state().pending_forward
    assert pending is not None and "second.log: " in pending["text"] and "app.log" not in pending["text"]


def test_the_usage_file_of_kankan_is_not_given_to_agents(project, fake, agents):
    """card-cost T§7.4: kankan's `card-cost.md` is neither listed nor downloaded; a person's is."""
    card = fake.add_card(project.cfg.lists["impl"], "Counted before")
    fake.upload(card["id"], "card-cost.md", b"# Tokens\n", member_id=fake.me["id"])
    mine = fake.upload(card["id"], "card-cost.md", b"mine\n")
    found = agents.activate(card, "impl").ok("task")["attachments"]
    assert [entry["id"] for entry in found] == [mine["id"]]
    assert Path(found[0]["path"]).read_bytes() == b"mine\n"
    assert len(download_requests(fake)) == 1
