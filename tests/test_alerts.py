"""Alerts A1–A7 on the `Alerts` card of the `kankan` list (agents functional §10, technical §10), version 0.2."""

import json
import re
from datetime import datetime, timedelta, timezone

import pytest

from kankan import clock
from kankan import alerts, messages, settings_setup
from kankan.errors import KankanError, Status
from tests.helpers import bind_project, write_settings

OBSERVER = {"id": "6b00000000000000000000aa", "username": "watcher", "fullName": "Watcher"}
COLLEAGUE = {"id": "6b00000000000000000000bb", "username": "colleague", "fullName": "Colleague"}
PROBLEM = "the Q&A list is archived"


class Env:
    def __init__(self, project, fake, now):
        self.project, self.fake, self.now = project, fake, now
        self.list_id = project.cfg.lists["kankan"]

    def advance(self, **delta):
        self.now[0] += timedelta(**delta)

    def post(self, text=PROBLEM, kind="launcher_failed", instance="impl-claude-1"):
        return alerts.post(self.project, kind, text, instance=instance)

    def cards(self):
        return [c for c in self.fake.state["cards"].values()
                if c["idList"] == self.list_id and c["name"] == "Alerts" and not c["closed"]]

    def card(self):
        cards = self.cards()
        assert len(cards) == 1
        return cards[0]

    def comments(self, card_id=None):
        card_id = card_id or self.card()["id"]
        rows = [c for c in self.fake.state["comments"].values() if c["data"]["card"]["id"] == card_id]
        return [c["data"]["text"] for c in sorted(rows, key=lambda c: c["date"])]

    def log(self, event):
        path = self.project.paths.kankan_dir / "log.jsonl"
        rows = [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []
        return [row for row in rows if row.get("event") == event]

    def requests(self):
        return len(self.fake.requests)


@pytest.fixture
def env(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, alert_min_interval_minutes=0)
    board_id = project.cfg.board_id
    fake_trello.add_board_member(board_id, OBSERVER, "observer")
    fake_trello.add_board_member(board_id, COLLEAGUE, "normal")
    now = [datetime.now(timezone.utc)]
    monkeypatch.setattr(clock, "now", lambda: now[0])
    return Env(project, fake_trello, now)


def _limit(env, minutes):
    write_settings(env.project.main_checkout, {"alert_min_interval_minutes": minutes})
    assert env.project.settings.get("alert_min_interval_minutes") == minutes


def test_first_alert_creates_the_card_with_members_and_no_mention(env):
    assert env.post() is True
    card = env.card()
    assert card["desc"] == messages.ALERTS_DESC
    assert sorted(card["idMembers"]) == sorted([env.fake.owner["id"], COLLEAGUE["id"]])  # not kankan, not observers
    [text] = env.comments()
    first = text.splitlines()[0]
    assert first == "kankan alert: Launcher failed (impl-claude-1)"
    assert PROBLEM in text and "The supervisor restarts the instance impl-claude-1." in text
    assert "@" not in text and "kankan " in text.split("\n\n")[3]
    assert re.search(r"`kankan:alert-[0-9a-f]{16}-0-\d+`$", text)
    assert env.log("alert_posted")[-1]["repeat"] == 0


def test_alerts_card_created_at_the_top_of_the_list(env):
    other = env.fake.add_card(env.list_id, "Instructions", desc="help")
    env.post()
    assert env.card()["pos"] < other["pos"]


def test_card_without_members_mentions_the_admins_without_reading_the_creator(env):
    card = env.fake.add_card(env.list_id, "Alerts", desc=messages.ALERTS_DESC)
    env.post()
    [text] = env.comments(card["id"])
    assert f"@{env.fake.owner['username']}" in text and "@colleague" not in text and "@kankanbot" not in text
    assert not any("createCard" in path for _, path in env.fake.requests)


def test_card_whose_members_were_removed_gets_no_mention(env):
    card = env.fake.add_card(env.list_id, "Alerts", desc=messages.ALERTS_DESC)
    env.project.trello.add_card_member(card["id"], COLLEAGUE["id"])
    env.fake.state["cards"][card["id"]]["idMembers"].remove(COLLEAGUE["id"])
    env.fake._member_action(card, "removeMemberFromCard", COLLEAGUE["id"], COLLEAGUE["id"])
    env.post()
    assert "@" not in env.comments(card["id"])[0]
    assert env.log("mention_silenced")


def test_a_refused_member_does_not_stop_the_others(env):
    env.fake.inject("POST", r"/idMembers$", "401", times=1)
    env.post()
    assert len(env.card()["idMembers"]) == 1
    assert env.log("card_member_failed")


def test_repeats_replace_the_previous_comment_with_a_counter(env):
    env.post()
    [first] = env.comments()
    first_date = next(c["date"] for c in env.fake.state["comments"].values())
    since = datetime.fromisoformat(first_date.replace("Z", "+00:00")).strftime("%Y-%m-%d %H:%M")
    env.advance(minutes=1)
    env.post()
    [second] = env.comments()
    assert second.splitlines()[0] == f"kankan alert: Launcher failed (impl-claude-1) +1 since {since} UTC"
    env.advance(minutes=1)
    env.post()
    [third] = env.comments()
    assert third.splitlines()[0].endswith(f"+2 since {since} UTC")


def test_repeat_after_the_limit_makes_four_requests(env):
    env.post()
    before = env.requests()
    env.advance(minutes=1)
    env.post()
    assert env.requests() - before == 4  # the list, the card with its comments, the post, the delete


def test_repeat_with_the_fallback_makes_five_requests_and_remembers_it(env):
    env.post()
    env.fake.nested_comments = "refuse"
    before = env.requests()
    env.advance(minutes=1)
    env.post()
    assert env.requests() - before == 6  # list, refused nested read, card, comments, post, delete
    env.fake.nested_comments = "serve"
    before = env.requests()
    env.advance(minutes=1)
    env.post()
    assert env.requests() - before == 5  # remembered for the rest of the process: no nested read any more


def test_fallback_when_the_board_ignores_the_nested_read(env):
    env.post()
    env.fake.nested_comments = "ignore"
    env.advance(minutes=1)
    env.post()
    [text] = env.comments()
    assert "+1 since" in text.splitlines()[0]


def test_repeat_within_the_same_second_still_posts(env):
    env.post()
    env.post()  # the fake clock did not move
    [text] = env.comments()
    assert "+1 since" in text.splitlines()[0]


def test_rate_limit_counts_suppressed_occurrences(env):
    _limit(env, 5)
    env.post()
    before = env.requests()
    assert env.post() is False and env.requests() == before  # no Trello request
    assert env.log("alert_suppressed")[-1]["pending"] == 1
    env.advance(minutes=6)
    env.post()
    [text] = env.comments()
    assert " +2 since " in text.splitlines()[0]  # the suppressed occurrence is counted


def test_reset_lets_the_next_occurrence_post_and_keeps_pending(env):
    _limit(env, 5)
    env.post()
    env.post()  # suppressed: pending 1
    alerts.reset(env.project)
    assert env.post() is True
    assert " +2 since " in env.comments()[0].splitlines()[0]


def test_a_failed_post_counts_as_an_attempt(env):
    _limit(env, 5)
    env.post()
    env.advance(minutes=6)
    env.fake.inject("POST", r"/actions/comments$", "401", times=1)
    assert env.post() is False
    assert env.log("alert_unposted")[-1]["reason"] == "config_error"
    assert len(env.comments()) == 1  # the previous comment stays
    before = env.requests()
    assert env.post() is False and env.requests() == before  # within the limit of the failed attempt
    env.advance(minutes=6)
    env.post()
    [text] = env.comments()
    assert " +3 since " in text.splitlines()[0]


def test_different_texts_and_instances_are_different_alerts(env):
    env.post()
    env.post(text="another problem")
    env.post(instance="impl-claude-2")
    assert len(env.comments()) == 3


def test_repeat_after_24_hours_starts_without_counter_and_leaves_the_old_one(env):
    env.post()
    env.advance(hours=25)
    env.post()
    texts = env.comments()
    assert len(texts) == 2 and all("+" not in t.splitlines()[0] for t in texts)


def test_user_deleting_the_comment_starts_again_without_counter(env):
    env.post()
    for comment_id in list(env.fake.state["comments"]):
        env.fake.user_delete_comment(comment_id)
    env.advance(minutes=1)
    env.post()
    [text] = env.comments()
    assert "+" not in text.splitlines()[0]


def test_user_comments_are_never_matched_nor_deleted(env):
    env.post()
    card_id = env.card()["id"]
    first = env.comments()[0]
    env.fake._comment(card_id, first, env.fake.owner["id"])  # a copy written by the user, marker included
    for _ in range(3):
        env.advance(minutes=1)
        env.post()
    texts = env.comments()
    assert first in texts and len(texts) == 2


def test_previous_kept_when_its_delete_fails(env):
    env.post()
    env.advance(minutes=1)
    env.fake.inject("DELETE", r"/comments$", "401", times=1)
    assert env.post() is True
    assert len(env.comments()) == 2
    assert env.log("alert_previous_kept")


def test_archived_card_is_recreated_at_the_top(env):
    env.post()
    old = env.card()
    env.fake.state["cards"][old["id"]]["closed"] = True
    env.advance(minutes=1)
    env.post()
    new = env.card()
    assert new["id"] != old["id"] and "+" not in env.comments(new["id"])[0].splitlines()[0]
    assert new["idMembers"]


def test_duplicate_cards_use_the_upper_one(env):
    lower = env.fake.add_card(env.list_id, "Alerts", desc="x", pos=2000)
    upper = env.fake.add_card(env.list_id, "Alerts", desc="x", pos=1000)
    env.post()
    assert env.comments(upper["id"]) and not env.comments(lower["id"])


def test_no_kankan_list(env):
    env.fake.state["lists"][env.list_id]["closed"] = True
    assert env.post() is False
    assert env.log("alert_unposted")[-1]["reason"] == "no_list"


def test_archived_list_stops_posts_to_a_previously_used_card(env):
    assert env.post() is True
    previous = env.comments()
    env.fake.state["lists"][env.list_id]["closed"] = True

    assert env.post() is False
    assert env.comments() == previous
    assert env.log("alert_unposted")[-1]["reason"] == "no_list"


def test_new_upper_duplicate_receives_alerts_after_the_first_post(env):
    assert env.post() is True
    lower = env.card()
    previous = env.comments(lower["id"])
    upper = env.fake.add_card(env.list_id, "Alerts", pos=lower["pos"] - 1000)

    assert env.post() is True
    assert env.comments(upper["id"])
    assert env.comments(lower["id"]) == previous


def test_trello_failing_is_logged_and_bounded(env, monkeypatch):
    env.fake.response_delay = 3
    env.fake.inject("GET", r".", "delay", times=99)
    env.fake.inject("POST", r".", "delay", times=99)
    monkeypatch.setattr(alerts, "TIMEOUT", 2.0)
    started = clock.monotonic()
    assert env.post() is False
    assert clock.monotonic() - started < 4
    assert env.log("alert_unposted")[-1]["reason"] == "network_error"


def test_never_raises_on_a_corrupt_record(env):
    (env.project.paths.kankan_dir / "alerts.json").write_text("{not json")
    assert env.post() is True
    (env.project.paths.kankan_dir / "alerts.json").write_text('{"alerts": [1], "people": 3, "card": 5}')
    env.advance(minutes=1)
    assert env.post() is True


def test_credential_removed_from_the_text(env):
    from tests.helpers import KEY, TOKEN
    env.post(text=f"server said {TOKEN} and {KEY}")
    text = env.comments()[0]
    assert TOKEN not in text and KEY not in text and "[redacted]" in text


def test_pruning_keeps_the_latest_30_alerts_and_the_users_comments(env):
    env.post(text="problem 0")
    card_id = env.card()["id"]
    env.fake._comment(card_id, "a user's note", env.fake.owner["id"])
    for index in range(1, 33):
        env.post(text=f"problem {index}")
    texts = env.comments(card_id)
    alerts_left = [t for t in texts if t.startswith("kankan alert:")]
    assert len(alerts_left) == alerts.KEEP and "a user's note" in texts
    assert "problem 32" in alerts_left[-1] and not any("problem 2\n" in t for t in alerts_left)


def test_admins_cached_and_read_again_at_a_first_occurrence(env):
    card = env.fake.add_card(env.list_id, "Alerts", desc=messages.ALERTS_DESC)
    reads = []
    original = env.project.board.members
    env.project.board.members = lambda fresh: reads.append(fresh) or original(fresh)
    env.post()
    first = len(reads)
    env.advance(minutes=1)
    env.post()  # a repeat: the cached list
    assert len(reads) == first
    env.post(text="a different problem")  # a first occurrence: read again
    assert len(reads) == first + 1
    assert all("@boardowner" in t for t in env.comments(card["id"]))


def test_stale_admins_used_when_the_read_fails(env):
    card = env.fake.add_card(env.list_id, "Alerts", desc=messages.ALERTS_DESC)
    env.post()
    def failing(fresh):
        raise KankanError(Status.CONFIG_ERROR, "Trello refused the credentials (401)")
    env.project.board.members = failing
    env.post(text="a different problem")
    assert all("@boardowner" in t for t in env.comments(card["id"]))
    assert env.log("mention_failed")


def test_up_failed_has_no_instance(env):
    env.post(kind="up_failed", text="claude is not installed", instance="impl-claude-1")
    text = env.comments()[0]
    assert text.splitlines()[0] == "kankan alert: Start at boot failed"


def test_problem_of_an_unexpected_exception_is_stable():
    class Thing:
        pass
    one = alerts.problem_of(ValueError(f"bad {Thing()}"))
    two = alerts.problem_of(ValueError(f"bad {Thing()}"))
    assert one == two and one.startswith("unexpected error ValueError: bad ")


def test_alert_repeat_replaces_comment_with_count(env):
    """A7 for an idle instance, repeating: one comment whose counter grows."""
    for _ in range(3):
        env.post(kind="screen_unrecognized", text="Update available! Press 1 to update", instance="review-codex-1")
        env.advance(minutes=1)
    [text] = env.comments()
    assert text.splitlines()[0].startswith("kankan alert: Agent screen not recognized (review-codex-1) +2 since ")
    assert "the instance review-codex-1 takes no card" in text


@pytest.mark.parametrize("kind", list(messages.ALERT_TITLES))
def test_every_kind_posts_with_its_title_and_action(env, kind):
    assert env.post(kind=kind, text=f"problem of {kind}")
    [text] = env.comments()
    assert text.startswith(f"kankan alert: {messages.ALERT_TITLES[kind]}")
    instance = None if kind == "up_failed" else "impl-claude-1"
    assert messages.ALERT_ACTIONS[kind].format(subject=alerts.subject(instance), instance=instance or "") in text


def test_dispatcher_alert_names_the_dispatcher(env):
    env.post(kind="instance_given_up", text="the launcher failed 5 times in 10 minutes", instance="dispatcher")
    [text] = env.comments()
    assert text.splitlines()[0] == "kankan alert: Instance given up (dispatcher)"
    assert "the dispatcher stays stopped" in text


def test_unknown_kind_is_logged_not_raised(env):
    assert env.post(kind="seat_given_up") is False
    assert env.log("alert_unposted")[-1]["reason"] == "error"


def test_ensure_alerts_card_creates_and_keeps_its_description(env):
    assert settings_setup.ensure_alerts_card(env.project, write=False) == messages.ALERTS_CARD_MISSING
    assert settings_setup.ensure_alerts_card(env.project, write=True) == messages.ALERTS_CARD_CREATED
    card = env.card()
    assert card["desc"] == messages.ALERTS_DESC
    env.fake.state["cards"][card["id"]]["desc"] = "edited"
    assert settings_setup.ensure_alerts_card(env.project, write=False) == messages.ALERTS_CARD_OUTDATED
    assert settings_setup.ensure_alerts_card(env.project, write=True) == messages.ALERTS_CARD_UPDATED
    assert env.card()["desc"] == messages.ALERTS_DESC
    assert settings_setup.ensure_alerts_card(env.project, write=True) is None


def test_action_may_name_the_instance(env):
    """Alert A9's action names the instance in a command (assignment fallback F§5)."""
    env.post(text="the agent of impl-claude-1 failed to start", kind="start_failing")
    [text] = env.comments()
    assert text.splitlines()[0] == "kankan alert: Agent not starting (impl-claude-1)"
    assert ("Look at the screen of the instance impl-claude-1 in its tmux session and fix what stops the agent; "
            "kankan keeps restarting it. Once fixed, `kankan instance recover impl-claude-1` lets its agent type "
            "take cards again.") in text
