"""Confirmation of setting choices on the board (setting-confirmation functional §4, technical §5): the acceptance
tests and the recovery cases, with the fake Trello board and the fake `devin` of ``tests.helpers.enable_devin``.

``judge`` lets 30 s pass on the board's clock and reads the `kankan` list, as the next judgement after 10 seconds
without activity; a silence is checked over two judgements."""

import json

import pytest

from kankan import boardsettings, messages, settings_setup
from kankan.boardreader import LIVE
from kankan.config import save_config
from tests.helpers import DEVIN_FULL_FIXTURE, bind_project, enable_devin
from tests.test_phase_settings import (AGENTS, IMPL, REJECTED_MODEL, TEAM, _project_lock_free, age, card, checklists,
                                       choose, has_error, judge, override_models, scenario, tick, ticked, up)
from tests.test_settingtree_board import step, user_tick

ANALYSIS = "Analysis Agents"
DEVIN = "devin-fgemini4neonswe21medium-medium"
THREE = [DEVIN, "claude-opus55-medium", "codex-gpt61sol-high"]
UNCHANGED = "kankan: unchanged; still using "


@pytest.fixture
def project(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    return project


def comments(fake, card_id, start=""):
    """The text of each kankan comment on the card that starts with ``start``, without its op-id marker."""
    found = [c.split("\n`kankan:")[0].rstrip() for c in fake.card_comments(card_id) if c.startswith("kankan:")]
    return [c for c in found if c.startswith(start)]


def unchanged(*types):
    return UNCHANGED + ", ".join(f"`{name}`" for name in types)


def silent(project, fake, card_id, before):
    """Two settled judgements post nothing more than the ``before`` comments of the card."""
    for _ in range(2):
        judge(project, fake)
        assert comments(fake, card_id) == before


def started(project, fake, **kwargs):
    """``up`` judged once: the Implementation Agents card's id, with no comment."""
    up(project, **kwargs)
    judge(project, fake)
    impl = card(project, fake, IMPL)["id"]
    assert comments(fake, impl) == []
    return impl


def round_trip(fake, card_id, harness="claude", item="medium"):
    """The user unticks ``item`` and ticks it again."""
    user_tick(fake, card_id, harness, item, False)
    user_tick(fake, card_id, harness, item)


IMPL_TYPES = ["claude-opus55-medium", "codex-gpt61sol-high"]


def analysis_up(project, fake, agent_path):
    """``up`` with Devin, Claude and Codex on the analysis card, in that order, judged: the card's id."""
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["analysis"] = [{"type": name, "max": 1} for name in THREE]
    project.cfg.agents = agents
    save_config(project.paths, project.cfg)
    settings_setup.apply_seeds(project, agents, None, named=("analysis", "impl", "review", "integration"))
    judge(project, fake)
    analysis = card(project, fake, ANALYSIS)["id"]
    assert comments(fake, analysis) == []
    return analysis


# ---------------------------------------------------------------- functional §4


def test_1_the_sidekick_ticked_again_is_confirmed_with_every_full_type(project, fake_trello, agent_path):  # F§4 test 1
    analysis = analysis_up(project, fake_trello, agent_path)
    before = json.dumps(boardsettings.load(project).settings["analysis"]["value"])
    user_tick(fake_trello, analysis, "devin", "+swe21medium", False)
    step(project)  # the sidekick options appear
    judge(project, fake_trello)  # a choice in progress: nothing
    assert comments(fake_trello, analysis) == []
    user_tick(fake_trello, analysis, "devin", "+swe21medium")
    step(project)
    judge(project, fake_trello)
    assert comments(fake_trello, analysis) == [unchanged(*THREE)]
    assert json.dumps(boardsettings.load(project).settings["analysis"]["value"]) == before
    assert not has_error(project, fake_trello, analysis)
    silent(project, fake_trello, analysis, [unchanged(*THREE)])


def test_2_a_quick_untick_and_tick_is_confirmed(project, fake_trello, agent_path):  # F§4 test 2
    analysis = analysis_up(project, fake_trello, agent_path)
    round_trip(fake_trello, analysis, "claude")
    judge(project, fake_trello)
    assert comments(fake_trello, analysis) == [unchanged(*THREE)]
    silent(project, fake_trello, analysis, [unchanged(*THREE)])
    round_trip(fake_trello, analysis, "claude")  # a second identical round trip has its own comment
    judge(project, fake_trello)
    assert comments(fake_trello, analysis) == [unchanged(*THREE)] * 2


def test_3_a_change_and_a_round_trip_give_only_the_applied_comment(project, fake_trello):  # F§4 test 3
    impl = started(project, fake_trello)
    choose(fake_trello, impl, "codex", "codex-gpt61sol-medium")
    round_trip(fake_trello, impl, "claude")
    judge(project, fake_trello)
    applied = "kankan: applied: `codex-gpt61sol-high` → `codex-gpt61sol-medium`, from the next task"
    assert comments(fake_trello, impl) == [applied]
    silent(project, fake_trello, impl, [applied])


def test_4_a_choice_in_progress_waits_and_its_completion_is_confirmed(project, fake_trello):  # F§4 test 4
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    step(project)
    silent(project, fake_trello, impl, [])
    assert boardsettings.load(project).settings["impl"]["progress"] == ["codex"]
    user_tick(fake_trello, impl, "codex", "sol")
    step(project)
    user_tick(fake_trello, impl, "codex", "high")
    step(project)
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]
    silent(project, fake_trello, impl, [unchanged(*IMPL_TYPES)])


def test_4_a_choice_in_progress_delays_the_confirmation_of_another_checklist(project, fake_trello):  # F§4 test 4
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    round_trip(fake_trello, impl, "claude")
    silent(project, fake_trello, impl, [])
    user_tick(fake_trello, impl, "codex", "sol")
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]
    silent(project, fake_trello, impl, [unchanged(*IMPL_TYPES)])


def test_5_a_repaired_card_gets_the_fixed_comment_only(project, fake_trello):  # F§4 test 5
    impl = started(project, fake_trello)
    tick(fake_trello, impl, "claude", "claude-opus55-high")  # a second effort ticked
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    [invalid] = comments(fake_trello, impl)
    assert invalid.startswith("kankan: claude: two items ticked among effort options")
    user_tick(fake_trello, impl, "claude", "high", False)
    judge(project, fake_trello)
    assert not has_error(project, fake_trello, impl)
    fixed = "kankan: fixed; still using `claude-opus55-medium`, `codex-gpt61sol-high`"
    assert comments(fake_trello, impl) == [invalid, fixed]
    silent(project, fake_trello, impl, [invalid, fixed])


def test_6_up_naming_the_ticked_types_posts_nothing(project, fake_trello):  # F§4 test 6
    impl = started(project, fake_trello)
    up(project)
    silent(project, fake_trello, impl, [])
    for title in (ANALYSIS, "Review Agents", "Integration Agents"):
        assert comments(fake_trello, card(project, fake_trello, title)["id"]) == []


def test_6_a_withdrawn_type_is_rewritten_without_an_unchanged_comment(project, fake_trello, isolated_home):  # F§4 test 6
    impl = started(project, fake_trello)
    choose(fake_trello, impl, "claude", "claude-sonnet5-medium")
    judge(project, fake_trello)
    applied = comments(fake_trello, impl)
    choose(fake_trello, impl, "claude", "claude-opus55-medium")  # ticked, not judged before the withdrawal
    override_models(isolated_home, "claude", {"claude-opus-5-5"})
    settings_setup.ensure(project)
    assert ticked(fake_trello, impl, "claude") == ["claude-sonnet5-medium"]
    retick = "kankan: claude: `claude-opus55-medium` is no longer offered; ticked `claude-sonnet5-medium`, the value in force"
    assert comments(fake_trello, impl) == applied + [retick]
    silent(project, fake_trello, impl, applied + [retick])


def test_7_a_comment_of_the_user_posts_nothing(project, fake_trello):  # F§4 test 7
    impl = started(project, fake_trello)
    fake_trello.user_comment(impl, "which model is this?")
    silent(project, fake_trello, impl, [])


def test_8_an_emptied_optional_checklist_is_left_out_of_the_list(project, fake_trello, agent_path):  # F§4 test 8
    enable_devin(agent_path, catalog=DEVIN_FULL_FIXTURE)
    up(project, teamreview=["claude-opus55-medium", "codex-gpt61sol-high"])
    judge(project, fake_trello)
    team = card(project, fake_trello, TEAM)["id"]
    before = comments(fake_trello, team)
    user_tick(fake_trello, team, "devin", "devin enabled")  # ticked and unticked before kankan reads the card
    user_tick(fake_trello, team, "devin", "devin enabled", False)
    judge(project, fake_trello)
    confirmation = unchanged("claude-opus55-medium", "codex-gpt61sol-high")
    assert comments(fake_trello, team) == before + [confirmation]
    silent(project, fake_trello, team, before + [confirmation])


# ---------------------------------------------------------------- recovery and the other cases of technical §5


def test_a_crash_after_posting_does_not_post_twice(project, fake_trello, monkeypatch):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    finish = boardsettings._finish_action

    def crash(project_, action, changes, **kwargs):
        if action["kind"] == "comment":
            raise RuntimeError("crash before the journal is updated")
        finish(project_, action, changes, **kwargs)
    monkeypatch.setattr(boardsettings, "_finish_action", crash)
    with pytest.raises(RuntimeError):
        judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]
    monkeypatch.setattr(boardsettings, "_finish_action", finish)
    silent(project, fake_trello, impl, [unchanged(*IMPL_TYPES)])
    assert not [a for a in boardsettings.load(project).pending if a["kind"] == "comment"]


def test_a_refused_history_is_read_again_and_confirms_once(project, fake_trello):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    fake_trello.inject("GET", rf"/1/cards/{impl}/actions$", "400")
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == []
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]
    silent(project, fake_trello, impl, [unchanged(*IMPL_TYPES)])


def test_a_tick_without_its_checklist_is_still_confirmed(project, fake_trello):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    for action in fake_trello.state["card_actions"][impl]:
        action["data"].pop("checklist", None)
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]
    silent(project, fake_trello, impl, [unchanged(*IMPL_TYPES)])


def test_a_label_edit_posts_nothing(project, fake_trello):
    impl = started(project, fake_trello)
    fake_trello.user_label(impl, fake_trello.add_label(project.cfg.board_id, "mine", "blue")["id"])
    fake_trello.state["cards"][impl]["dateLastActivity"] = fake_trello._now()
    silent(project, fake_trello, impl, [])


def test_an_upgrade_answers_no_earlier_tick(project, fake_trello):
    """A state without ``confirm`` records, as written before the feature: the ticks before the first read are not
    confirmed; a later one is."""
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    path = project.paths.kankan_dir / "board-settings.json"
    saved = json.loads(path.read_text())
    for record in saved["cards"].values():
        record.pop("confirm", None)
    path.write_text(json.dumps(saved))
    age(fake_trello)
    silent(project, fake_trello, impl, [])
    round_trip(fake_trello, impl)
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]


def up_with_another_codex_type(project):
    """``up`` naming `codex-gpt61sol-medium` for implementation, which rewrites the `codex` checklist."""
    agents = json.loads(json.dumps(AGENTS))
    agents["phases"]["impl"][1]["type"] = "codex-gpt61sol-medium"
    up(project, agents, named=("impl",))


def test_up_replacing_a_checklist_in_progress_posts_no_unchanged(project, fake_trello):
    impl = started(project, fake_trello)
    user_tick(fake_trello, impl, "codex", "sol", False)
    up_with_another_codex_type(project)
    assert ticked(fake_trello, impl, "codex") == ["codex-gpt61sol-medium"]
    judge(project, fake_trello)
    applied = "kankan: applied: `codex-gpt61sol-high` → `codex-gpt61sol-medium`, from the next task"
    assert comments(fake_trello, impl) == [applied]
    silent(project, fake_trello, impl, [applied])


def test_up_replacing_one_checklist_keeps_the_ticks_of_another(project, fake_trello):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl, "claude")  # outstanding, not judged yet
    user_tick(fake_trello, impl, "codex", "sol", False)
    up_with_another_codex_type(project)
    judge(project, fake_trello)
    applied = "kankan: applied: `codex-gpt61sol-high` → `codex-gpt61sol-medium`, from the next task"
    expected = [applied, unchanged("claude-opus55-medium", "codex-gpt61sol-medium")]
    assert comments(fake_trello, impl) == expected
    silent(project, fake_trello, impl, expected)


def test_a_disabled_fast_poll_window_still_confirms(git_repo, fake_trello, monkeypatch):
    project = bind_project(git_repo, fake_trello, monkeypatch, fast_window_seconds=0)
    monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "ok")
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    age(fake_trello)
    assert boardsettings.poll(project) is None  # the dispatcher's read, at its usual pace
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]


def test_a_preview_reads_no_history(project, fake_trello, monkeypatch):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    age(fake_trello)
    read = project.board.settings_cards(boardsettings.kankan_list(project), LIVE)

    def refuse(*args, **kwargs):
        raise AssertionError("a preview makes no history request")
    monkeypatch.setattr(project.board, "check_item_history", refuse)
    boardsettings.apply_read(project, read, write=False)


def test_the_history_is_read_outside_the_project_lock(project, fake_trello, monkeypatch):
    impl = started(project, fake_trello)
    round_trip(fake_trello, impl)
    original, free = project.board.check_item_history, []

    def spy(*args, **kwargs):
        free.append(_project_lock_free(project))
        return original(*args, **kwargs)
    monkeypatch.setattr(project.board, "check_item_history", spy)
    judge(project, fake_trello)
    assert free and all(free)
    assert comments(fake_trello, impl) == [unchanged(*IMPL_TYPES)]


def test_a_rejected_check_keeps_its_error_and_the_confirmation_mentions_nobody(
        git_repo, fake_trello, monkeypatch, agent_path, tmp_path, isolated_home):
    project = bind_project(git_repo, fake_trello, monkeypatch)
    impl = started(project, fake_trello)
    scenario(tmp_path, monkeypatch, probe_exit=1, probe_message=REJECTED_MODEL)
    boardsettings.run_checks(project)
    judge(project, fake_trello)
    assert has_error(project, fake_trello, impl)
    before = comments(fake_trello, impl)
    monkeypatch.setattr(boardsettings.notify, "mention", lambda *args: "@admin")  # what a comment on an `Error` gets
    user_tick(fake_trello, impl, "claude", "medium", False)
    judge(project, fake_trello)  # in progress: the rejection stays
    assert has_error(project, fake_trello, impl) and comments(fake_trello, impl) == before
    user_tick(fake_trello, impl, "claude", "medium")
    judge(project, fake_trello)
    assert comments(fake_trello, impl) == before + [unchanged(*IMPL_TYPES)]
    [posted] = [c for c in fake_trello.card_comments(impl) if c.startswith(UNCHANGED)]
    assert "@" not in posted
    assert has_error(project, fake_trello, impl)
    silent(project, fake_trello, impl, before + [unchanged(*IMPL_TYPES)])


def test_every_setting_card_has_the_help_sentence_once(project, fake_trello, agent_path):
    enable_devin(agent_path)
    up(project)
    settings_setup.ensure(project)
    settings_setup.ensure(project)
    titles = [ANALYSIS, IMPL, "Review Agents", "Integration Agents", TEAM, "Partner Agents"]
    for title in titles:
        desc = card(project, fake_trello, title)["desc"]
        assert desc.count(messages.SETTINGS_HELP_CONFIRM) == 1, title
    assert messages.SETTINGS_HELP_DEVIN in card(project, fake_trello, TEAM)["desc"]
    assert checklists(fake_trello, card(project, fake_trello, TEAM)["id"], "devin")
