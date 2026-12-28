"""The analysis step machine (workflow technical §7.3, functional §6.2-§6.3): every form of ``kankan done`` at every
step, approval ticks, resets and file names. The expected values are written by hand from the step table of §7.3; item
names are literals, so a misspelt name in the module cannot pass silently."""
import itertools
import json

import pytest

from kankan import analysis, checklists
from kankan.analysis import (Advance, Complete, HandOver, Progress, Refuse, RequestApproval, Upload, bare_done,
                                ends_analysis, hand_over, on_tick)
from kankan.cards import Record

F, T, P = "functional", "technical", "plan"
SKIP_F = "skip functional specification"
SKIP_T = "skip technical specification"
SKIP_P = "skip implementation plan"
AUTO_F = "automatically approve functional specifications"
AUTO_T = "automatically approve technical specification"
AUTO_P = "automatically approve implementation plan in analysis"
TICK_F = "Functional spec accepted"
TICK_T = "Technical spec accepted"
TICK_P = "Implementation plan accepted"


def opts(*on):
    return {name: True for name in on}


def tags(effects):
    """The effects as plain tuples: ``Advance`` by the step it moved to."""
    result = []
    for effect in effects:
        if isinstance(effect, Upload):
            result.append(("upload", effect.artifact))
        elif isinstance(effect, RequestApproval):
            result.append(("request", effect.artifact))
        elif isinstance(effect, Advance):
            result.append(("advance", effect.progress.step))
        elif isinstance(effect, Complete):
            result.append(("complete",))
        else:  # pragma: no cover
            raise AssertionError(effect)
    return result


def run(progress, form, options):
    """The result of ``kankan done`` with the artifacts of ``form`` (empty: bare ``done``) as (effects tags, progress),
    or the Refuse."""
    result = bare_done(progress, options) if form == () else hand_over(progress, list(form), options)
    if isinstance(result, Refuse):
        return result
    if isinstance(result, Complete):
        return tags([result]), result.progress
    assert isinstance(result, HandOver)
    return tags(result.effects), result.progress


# Progress at each step of a card whose three artifacts are all selected and need approval.
AT_CLASSIFY = Progress()
AT_APPROVE_F = Progress(step="approve_functional", selected={F: True}, auto={F: False})
AT_TECHNICAL = Progress(step="technical", selected={F: True, T: True}, auto={F: False}, approved={F: True})
AT_APPROVE_T = Progress(step="approve_technical", selected={F: True, T: True}, auto={F: False, T: False},
                        approved={F: True})
AT_PLAN = Progress(step="plan", selected={F: True, T: True, P: True}, auto={F: False, T: False},
                   approved={F: True, T: True})
AT_APPROVE_P = Progress(step="approve_plan", selected={F: True, T: True, P: True}, auto={F: False, T: False, P: False},
                        approved={F: True, T: True})
AT_COMPLETE = Progress(step="complete", selected={F: True, T: True, P: True}, auto={F: False, T: False, P: False},
                       approved={F: True, T: True, P: True})

REFUSED = None  # the expected value of a refusal


def done(effects, step, selected, auto, approved):
    return effects, step, selected, auto, approved


# (progress, form, options on, expected). The form is the artifacts of ``kankan done`` (``()`` is bare ``done``); the
# expected value is REFUSED or (effects, step, selected, auto, approved) of the new progress.
STEP_TABLE = [
    # ---- classify: the first hand-over classifies the card as a task and must be the first selected artifact
    (AT_CLASSIFY, (F,), {}, done([("upload", F), ("request", F)], "approve_functional", {F: True}, {F: False}, {})),
    (AT_CLASSIFY, (F,), opts(AUTO_F),
     done([("upload", F), ("advance", "technical")], "technical", {F: True, T: True}, {F: True}, {F: True})),
    (AT_CLASSIFY, (F,), opts(AUTO_F, SKIP_T),
     done([("upload", F), ("advance", "plan")], "plan", {F: True, T: False, P: True}, {F: True}, {F: True})),
    (AT_CLASSIFY, (F,), opts(AUTO_F, SKIP_T, SKIP_P),
     done([("upload", F), ("complete",)], "complete", {F: True, T: False, P: False}, {F: True}, {F: True})),
    (AT_CLASSIFY, (F,), opts(TICK_F),  # approved by hand before the file was attached: no wait
     done([("upload", F), ("advance", "technical")], "technical", {F: True, T: True}, {F: False}, {F: True})),
    (AT_CLASSIFY, (T,), {}, REFUSED),
    (AT_CLASSIFY, (P,), {}, REFUSED),
    (AT_CLASSIFY, (T, P), {}, REFUSED),
    (AT_CLASSIFY, (), {}, REFUSED),
    (AT_CLASSIFY, (F,), opts(SKIP_F), REFUSED),
    (AT_CLASSIFY, (T,), opts(SKIP_F),
     done([("upload", T), ("request", T)], "approve_technical", {F: False, T: True}, {T: False}, {})),
    (AT_CLASSIFY, (T, P), opts(SKIP_F, AUTO_T),
     done([("upload", T), ("advance", "plan"), ("upload", P), ("request", P)], "approve_plan",
          {F: False, T: True, P: True}, {T: True, P: False}, {T: True})),
    (AT_CLASSIFY, (T, P), opts(SKIP_F, TICK_T),  # the technical file needs no approval of its own: it is ticked
     done([("upload", T), ("advance", "plan"), ("upload", P), ("request", P)], "approve_plan",
          {F: False, T: True, P: True}, {T: False, P: False}, {T: True})),
    (AT_CLASSIFY, (T, P), opts(SKIP_F, AUTO_T, AUTO_P),
     done([("upload", T), ("advance", "plan"), ("upload", P), ("complete",)], "complete",
          {F: False, T: True, P: True}, {T: True, P: True}, {T: True, P: True})),
    (AT_CLASSIFY, (T, P), opts(SKIP_F), REFUSED),  # the technical file needs approval
    (AT_CLASSIFY, (T, P), opts(AUTO_T), REFUSED),  # the functional file is selected: it comes first
    (AT_CLASSIFY, (T, P), opts(SKIP_F, AUTO_T, SKIP_P), REFUSED),  # nothing to hand over as the plan
    (AT_CLASSIFY, (P,), opts(SKIP_F, SKIP_T),
     done([("upload", P), ("request", P)], "approve_plan", {F: False, T: False, P: True}, {P: False}, {})),
    (AT_CLASSIFY, (P,), opts(SKIP_F, SKIP_T, AUTO_P),
     done([("upload", P), ("complete",)], "complete", {F: False, T: False, P: True}, {P: True}, {P: True})),
    (AT_CLASSIFY, (T,), opts(SKIP_F, SKIP_T), REFUSED),
    (AT_CLASSIFY, (P,), opts(SKIP_F), REFUSED),
    (AT_CLASSIFY, (), opts(SKIP_F, SKIP_T), REFUSED),  # the plan is selected
    (AT_CLASSIFY, (), opts(SKIP_F, SKIP_T, SKIP_P),
     done([("complete",)], "complete", {F: False, T: False, P: False}, {}, {})),
    (AT_CLASSIFY, (F, T), opts(SKIP_F), REFUSED),  # no other combination exists
    (AT_CLASSIFY, (P, T), opts(SKIP_F, AUTO_T), REFUSED),
    # ---- approve_functional: only the functional file again (a resubmission, which keeps auto.functional)
    (AT_APPROVE_F, (F,), {}, done([("upload", F), ("request", F)], "approve_functional", {F: True}, {F: False}, {})),
    (AT_APPROVE_F, (F,), opts(AUTO_F),
     done([("upload", F), ("request", F)], "approve_functional", {F: True}, {F: False}, {})),
    (AT_APPROVE_F, (F,), opts(TICK_F),
     done([("upload", F), ("advance", "technical")], "technical", {F: True, T: True}, {F: False}, {F: True})),
    (AT_APPROVE_F, (T,), {}, REFUSED),
    (AT_APPROVE_F, (P,), {}, REFUSED),
    (AT_APPROVE_F, (T, P), opts(AUTO_T), REFUSED),
    (AT_APPROVE_F, (), {}, REFUSED),
    (AT_APPROVE_F, (), opts(SKIP_T, SKIP_P), REFUSED),
    # ---- technical
    (AT_TECHNICAL, (T,), {},
     done([("upload", T), ("request", T)], "approve_technical", {F: True, T: True}, {F: False, T: False}, {F: True})),
    (AT_TECHNICAL, (T,), opts(AUTO_T),
     done([("upload", T), ("advance", "plan")], "plan", {F: True, T: True, P: True}, {F: False, T: True},
          {F: True, T: True})),
    (AT_TECHNICAL, (T,), opts(AUTO_T, SKIP_P),
     done([("upload", T), ("complete",)], "complete", {F: True, T: True, P: False}, {F: False, T: True},
          {F: True, T: True})),
    (AT_TECHNICAL, (F,), {}, REFUSED),
    (AT_TECHNICAL, (P,), {}, REFUSED),
    (AT_TECHNICAL, (), {}, REFUSED),
    (AT_TECHNICAL, (T, P), {}, REFUSED),  # the technical file needs approval of its own
    (AT_TECHNICAL, (T, P), opts(AUTO_T),
     done([("upload", T), ("advance", "plan"), ("upload", P), ("request", P)], "approve_plan",
          {F: True, T: True, P: True}, {F: False, T: True, P: False}, {F: True, T: True})),
    (AT_TECHNICAL, (T, P), opts(AUTO_T, AUTO_P),
     done([("upload", T), ("advance", "plan"), ("upload", P), ("complete",)], "complete",
          {F: True, T: True, P: True}, {F: False, T: True, P: True}, {F: True, T: True, P: True})),
    (AT_TECHNICAL, (T, P), opts(TICK_T),
     done([("upload", T), ("advance", "plan"), ("upload", P), ("request", P)], "approve_plan",
          {F: True, T: True, P: True}, {F: False, T: False, P: False}, {F: True, T: True})),
    (AT_TECHNICAL, (T, P), opts(AUTO_T, SKIP_P), REFUSED),
    # ---- approve_technical: the technical file again, never together with the plan
    (AT_APPROVE_T, (T,), {},
     done([("upload", T), ("request", T)], "approve_technical", {F: True, T: True}, {F: False, T: False}, {F: True})),
    (AT_APPROVE_T, (T,), opts(AUTO_T),
     done([("upload", T), ("request", T)], "approve_technical", {F: True, T: True}, {F: False, T: False}, {F: True})),
    (AT_APPROVE_T, (T,), opts(TICK_T),
     done([("upload", T), ("advance", "plan")], "plan", {F: True, T: True, P: True}, {F: False, T: False},
          {F: True, T: True})),
    (AT_APPROVE_T, (T, P), opts(TICK_T, AUTO_T), REFUSED),
    (AT_APPROVE_T, (T, P), {}, REFUSED),
    (AT_APPROVE_T, (F,), {}, REFUSED),
    (AT_APPROVE_T, (P,), {}, REFUSED),
    (AT_APPROVE_T, (), {}, REFUSED),
    # ---- plan
    (AT_PLAN, (P,), {},
     done([("upload", P), ("request", P)], "approve_plan", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True})),
    (AT_PLAN, (P,), opts(AUTO_P),
     done([("upload", P), ("complete",)], "complete", {F: True, T: True, P: True}, {F: False, T: False, P: True},
          {F: True, T: True, P: True})),
    (AT_PLAN, (P,), opts(TICK_P),
     done([("upload", P), ("complete",)], "complete", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True, P: True})),
    (AT_PLAN, (F,), {}, REFUSED),
    (AT_PLAN, (T,), {}, REFUSED),
    (AT_PLAN, (T, P), opts(AUTO_T), REFUSED),
    (AT_PLAN, (), {}, REFUSED),
    # ---- approve_plan
    (AT_APPROVE_P, (P,), {},
     done([("upload", P), ("request", P)], "approve_plan", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True})),
    (AT_APPROVE_P, (P,), opts(AUTO_P),
     done([("upload", P), ("request", P)], "approve_plan", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True})),
    (AT_APPROVE_P, (P,), opts(TICK_P),
     done([("upload", P), ("complete",)], "complete", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True, P: True})),
    (AT_APPROVE_P, (F,), {}, REFUSED),
    (AT_APPROVE_P, (T,), {}, REFUSED),
    (AT_APPROVE_P, (), {}, REFUSED),
    # ---- complete: nothing is handed over any more; bare done completes again and changes nothing
    (AT_COMPLETE, (F,), {}, REFUSED),
    (AT_COMPLETE, (T,), {}, REFUSED),
    (AT_COMPLETE, (P,), {}, REFUSED),
    (AT_COMPLETE, (T, P), opts(AUTO_T), REFUSED),
    (AT_COMPLETE, (), {},
     done([("complete",)], "complete", {F: True, T: True, P: True}, {F: False, T: False, P: False},
          {F: True, T: True, P: True})),
]


@pytest.mark.parametrize("progress, form, on, expected", STEP_TABLE,
                         ids=[f"{row[0].step}-{'+'.join(row[1]) or 'bare'}-{'+'.join(sorted(row[2])) or 'plain'}"
                              for row in STEP_TABLE])
def test_every_done_form_at_every_step(progress, form, on, expected):
    before = json.dumps(progress.to_dict(), sort_keys=True)
    result = run(progress, form, on)
    assert json.dumps(progress.to_dict(), sort_keys=True) == before  # the progress given is never changed
    if expected is REFUSED:
        assert isinstance(result, Refuse)
        assert f"`{progress.step}`" in result.message  # the answer names the current step
        return
    assert not isinstance(result, Refuse), result.message
    effects, new = result
    want_effects, want_step, want_selected, want_auto, want_approved = expected
    assert effects == want_effects
    assert new.step == want_step
    assert new.selected == want_selected
    assert new.auto == want_auto
    assert new.approved == want_approved
    assert new.approval_requested_at is None  # the caller records it once the request comment is posted


# ---------------------------------------------------------------------- the named cases


def test_pre_ticked_approval_advances_without_waiting():
    result = hand_over(AT_CLASSIFY, [F], opts(TICK_F))
    assert isinstance(result, HandOver)
    assert [type(effect) for effect in result.effects] == [Upload, Advance]  # no RequestApproval: no wait
    assert result.progress.step == "technical" and result.progress.approved == {F: True}
    assert result.progress.auto == {F: False}  # approved by the tick, not automatically
    # the same file handed over again while the user's tick is already there advances too
    again = hand_over(AT_APPROVE_F, [F], opts(TICK_F))
    assert isinstance(again, HandOver) and again.progress.step == "technical"


def test_last_artifact_approved_completes_directly():
    handed = hand_over(AT_PLAN, [P], opts(AUTO_P))
    assert isinstance(handed, HandOver)
    assert tags(handed.effects) == [("upload", P), ("complete",)] and handed.progress.step == "complete"
    ticked = on_tick(AT_APPROVE_P, P, {})
    assert isinstance(ticked, Complete)
    assert ticked.progress.step == "complete" and ticked.progress.approved == {F: True, T: True, P: True}
    # with the other artifacts skipped, the tick of the only selected one completes analysis too
    only_plan = Progress(step="approve_plan", selected={F: False, T: False, P: True}, auto={P: False})
    completed = on_tick(only_plan, P, {})
    assert isinstance(completed, Complete) and completed.progress.step == "complete"


def test_all_skipped_bare_done_completes():
    result = bare_done(AT_CLASSIFY, opts(SKIP_F, SKIP_T, SKIP_P))
    assert isinstance(result, Complete)
    assert result.progress.step == "complete"
    assert result.progress.selected == {F: False, T: False, P: False}
    # one selected artifact is enough to refuse
    refused = bare_done(AT_CLASSIFY, opts(SKIP_F, SKIP_T))
    assert isinstance(refused, Refuse) and "`classify`" in refused.message
    # step complete: bare done completes again, with nothing left to change
    again = bare_done(result.progress, {})
    assert isinstance(again, Complete) and again.progress == result.progress


def test_untick_after_advance_ignored():
    ticked = on_tick(AT_APPROVE_F, F, opts(SKIP_P))
    assert isinstance(ticked, Advance)
    assert ticked.progress.step == "technical" and ticked.progress.approved == {F: True}
    assert ticked.progress.selected == {F: True, T: True}  # the plan's skip is read when its step starts
    # the user unticks the item and the launcher reads the board again: a tick event of the old step changes nothing,
    # and the next hand-over does not re-read the approval of the step that is past
    assert on_tick(ticked.progress, F, {}) is None
    assert on_tick(ticked.progress, T, {}) is None  # the technical file is not awaiting approval yet
    handed = hand_over(ticked.progress, [T], {})
    assert isinstance(handed, HandOver) and handed.progress.approved == {F: True}
    # even at a later step the first approval stays
    assert on_tick(handed.progress, F, {}) is None


def test_tick_reads_the_next_skip_option_and_clears_the_request_date():
    waiting = Progress(step="approve_functional", selected={F: True}, auto={F: False},
                       approval_requested_at="2026-12-07T10:00:00.000Z")
    skipping = on_tick(waiting, F, opts(SKIP_T))
    assert isinstance(skipping, Advance) and skipping.progress.step == "plan"
    assert skipping.progress.selected == {F: True, T: False, P: True}
    assert skipping.progress.approval_requested_at is None
    ending = on_tick(waiting, F, opts(SKIP_T, SKIP_P))
    assert isinstance(ending, Complete) and ending.progress.selected == {F: True, T: False, P: False}
    assert waiting.approval_requested_at == "2026-12-07T10:00:00.000Z"  # the progress given is untouched
    assert on_tick(waiting, T, {}) is None  # another artifact's item is not the awaited one


def test_selection_is_stored_when_the_step_starts_and_never_read_again():
    # the skip option of the technical file is ticked after its step started: the stored choice stands
    started = Progress(step="technical", selected={F: True, T: True}, auto={F: False}, approved={F: True})
    result = hand_over(started, [T], opts(SKIP_T, SKIP_F))
    assert isinstance(result, HandOver) and tags(result.effects) == [("upload", T), ("request", T)]
    assert result.progress.selected == {F: True, T: True}  # the plan's choice is not read: its step has not started
    refused = bare_done(started, opts(SKIP_T, SKIP_P))
    assert isinstance(refused, Refuse) and "`technical`" in refused.message
    # a skip unticked after the step started does not bring a skipped artifact back
    skipped = Progress(step="approve_functional", selected={F: True, T: False}, auto={F: False})
    ticked = on_tick(skipped, F, {})
    assert isinstance(ticked, Advance) and ticked.progress.step == "plan"
    assert ticked.progress.selected == {F: True, T: False, P: True}
    # a choice read at classify is stored for the artifacts up to the first selected one only
    first = hand_over(AT_CLASSIFY, [T], opts(SKIP_F, SKIP_P))
    assert isinstance(first, HandOver) and first.progress.selected == {F: False, T: True}


def test_auto_is_read_at_the_first_hand_over_and_kept_by_a_resubmission():
    first = hand_over(AT_TECHNICAL, [T], {})
    assert isinstance(first, HandOver) and first.progress.auto == {F: False, T: False}
    again = hand_over(first.progress, [T], opts(AUTO_T))  # the option is ticked meanwhile: this file still waits
    assert isinstance(again, HandOver) and tags(again.effects) == [("upload", T), ("request", T)]
    assert again.progress.auto == {F: False, T: False}


def test_refusing_the_pair_changes_nothing_and_names_the_reason():
    needs_approval = hand_over(AT_TECHNICAL, [T, P], {})
    assert isinstance(needs_approval, Refuse) and "approval" in needs_approval.message
    plan_skipped = hand_over(AT_TECHNICAL, [T, P], opts(AUTO_T, SKIP_P))
    assert isinstance(plan_skipped, Refuse) and "plan" in plan_skipped.message
    waiting = hand_over(AT_APPROVE_T, [T, P], opts(TICK_T))
    assert isinstance(waiting, Refuse) and "`approve_technical`" in waiting.message


def test_files_and_the_request_date_are_the_callers():
    files = {T: {"path": "aispecs/x_spec_technical.md", "commit": "abc", "blob": "def", "attachment": "a1",
                 "name": "x_spec_technical.md"}}
    waiting = Progress(step="approve_technical", selected={F: True, T: True}, auto={F: False, T: False},
                       approved={F: True}, files=files, approval_requested_at="2026-12-07T10:00:00.000Z")
    again = hand_over(waiting, [T], {})
    assert isinstance(again, HandOver) and tags(again.effects) == [("upload", T), ("request", T)]
    assert again.progress.files == files  # filled in by the caller after the upload
    assert again.progress.approval_requested_at is None  # a fresh request replaces the old one
    assert again.progress.files[T] is not files[T]  # copied: the progress given is never shared
    ticked = hand_over(waiting, [T], opts(TICK_T))
    assert isinstance(ticked, HandOver) and ticked.progress.approval_requested_at is None


def test_unsupported_combinations_are_refused():
    for artifacts in ([], [F, T], [T, F], [P, T], [F, T, P], ["spec"], [T, T]):
        result = hand_over(AT_CLASSIFY, artifacts, opts(SKIP_F, AUTO_T))
        assert isinstance(result, Refuse), artifacts


def test_selection_is_what_the_card_selects_now_and_changes_nothing():
    assert analysis.selection(AT_CLASSIFY, {}) == [F, T, P]
    assert analysis.selection(AT_CLASSIFY, opts(SKIP_F, SKIP_P)) == [T]
    assert analysis.selection(AT_CLASSIFY, opts(SKIP_F, SKIP_T, SKIP_P)) == []
    # a stored choice is not read again
    assert analysis.selection(AT_TECHNICAL, opts(SKIP_T)) == [F, T, P]
    assert AT_CLASSIFY.selected == {}


def test_the_option_names_are_those_of_the_specification():
    assert analysis.SKIP_ITEMS == {F: SKIP_F, T: SKIP_T, P: SKIP_P}
    assert analysis.AUTO_ITEMS == {F: AUTO_F, T: AUTO_T, P: AUTO_P}
    assert analysis.APPROVAL_ITEMS == {F: TICK_F, T: TICK_T, P: TICK_P}
    assert analysis.WORKFLOW_OPTIONS == (SKIP_F, SKIP_T, SKIP_P, AUTO_F, AUTO_T, AUTO_P)
    assert set(analysis.WORKFLOW_OPTIONS) <= set(checklists.WORKFLOW_ITEMS)
    assert analysis.OPTION_ITEMS == analysis.WORKFLOW_OPTIONS + (TICK_F, TICK_T, TICK_P)


def test_rework_unticks_the_approval_items_and_the_revised_plan():
    assert analysis.reset_for_rework() == [TICK_F, TICK_T, TICK_P, "Revised plan accepted"]


def test_progress_round_trips_through_the_record():
    progress = Progress(step="approve_technical", selected={F: True, T: True}, auto={F: False, T: False},
                        approved={F: True},
                        files={F: {"path": "aispecs/x_spec_functional.md", "commit": "c1", "blob": "b1",
                                   "attachment": "a1", "name": "x_spec_functional.md"}},
                        approval_requested_at="2026-12-07T10:00:00.000Z")
    record = Record(card="c1", short="abc", stage="analysis", analysis=progress.to_dict())
    stored = json.loads(json.dumps(record.to_dict()))
    assert Progress.from_dict(Record.from_blob(stored).analysis) == progress
    assert Progress.from_dict(None) == Progress() and Progress().step == "classify"
    assert Progress.from_dict({}) == Progress()
    assert "approval_requested_at" not in Progress().to_dict()
    with pytest.raises(ValueError):
        Progress.from_dict({"step": "approve_everything"})


# ---------------------------------------------------------------------- file names (§7.3)

FILE_NAMES = [
    (F, "aispecs/login-pause_spec_functional.md", "aispecs", "aiplans", True),
    (T, "aispecs/login-pause_spec_technical.md", "aispecs", "aiplans", True),
    (P, "aiplans/login-pause_plan.md", "aispecs", "aiplans", True),
    (F, "aispecs/v0.2/workflow_spec_functional.md", "aispecs", "aiplans", True),  # below the folder, in a subfolder
    (F, "./aispecs/x_spec_functional.md", "aispecs", "aiplans", True),
    (F, "docs/specs/x_spec_functional.md", "docs/specs", "docs/plans", True),  # a folder of several segments
    (P, "docs/plans/x_plan.md", "docs/specs", "docs/plans", True),
    (F, "x_spec_functional.md", ".", "aiplans", True),  # the repository root as the folder
    (F, "aispecs/_spec_functional.md", "aispecs", "aiplans", False),  # no topic
    (T, "aispecs/_spec_technical.md", "aispecs", "aiplans", False),
    (P, "aiplans/_plan.md", "aispecs", "aiplans", False),
    (F, "aispecs/ _spec_functional.md", "aispecs", "aiplans", False),  # a blank topic
    (F, "aispecs/../src/x_spec_functional.md", "aispecs", "aiplans", False),
    (F, "../aispecs/x_spec_functional.md", "aispecs", "aiplans", False),
    (F, "aispecs/a/../x_spec_functional.md", "aispecs", "aiplans", False),  # even when it stays inside
    (P, "aiplans/../x_plan.md", "aispecs", "aiplans", False),
    (F, "aispecs2/x_spec_functional.md", "aispecs", "aiplans", False),  # a name prefix is not the folder
    (F, "xaispecs/x_spec_functional.md", "aispecs", "aiplans", False),
    (F, "/aispecs/x_spec_functional.md", "aispecs", "aiplans", False),  # absolute
    (F, "/home/me/repo/aispecs/x_spec_functional.md", "aispecs", "aiplans", False),
    (F, "aiplans/x_spec_functional.md", "aispecs", "aiplans", False),  # a specification belongs under spec_dir
    (P, "aispecs/x_plan.md", "aispecs", "aiplans", False),  # a plan belongs under plan_dir
    (F, "aispecs/x_spec_technical.md", "aispecs", "aiplans", False),  # the suffix is the kind's
    (T, "aispecs/x_spec_functional.md", "aispecs", "aiplans", False),
    (P, "aiplans/x_spec_functional.md", "aispecs", "aiplans", False),
    (F, "aispecs/x_spec_functional.txt", "aispecs", "aiplans", False),
    (F, "aispecs/x_spec_functional.md.bak", "aispecs", "aiplans", False),
    (F, "aispecs", "aispecs", "aiplans", False),
    (F, "", "aispecs", "aiplans", False),
]


@pytest.mark.parametrize("kind, path, spec_dir, plan_dir, ok", FILE_NAMES, ids=[row[1] or "empty" for row in FILE_NAMES])
def test_file_name_ok(kind, path, spec_dir, plan_dir, ok):
    assert analysis.file_name_ok(kind, path, spec_dir, plan_dir) is ok


def test_file_name_ok_rejects_empty_topic_and_dotdot():
    assert analysis.file_name_ok(F, "aispecs/_spec_functional.md", "aispecs", "aiplans") is False
    assert analysis.file_name_ok(F, "aispecs/../aispecs/a_spec_functional.md", "aispecs", "aiplans") is False
    assert analysis.file_name_ok(F, "aispecs/a_spec_functional.md", "aispecs", "aiplans") is True


# ---------------------------------------------------------------- which hand-over ends the analysis (branch-check T§4)

_SKIP = {F: SKIP_F, T: SKIP_T, P: SKIP_P}
_AUTO = {F: AUTO_F, T: AUTO_T, P: AUTO_P}


def _subsets():
    return [subset for n in range(4) for subset in itertools.combinations((F, T, P), n)]


@pytest.mark.parametrize("selected,automatic", [(selected, automatic) for selected in _subsets()
                                                for automatic in _subsets() if set(automatic) <= set(selected)])
def test_only_the_last_hand_over_ends_the_analysis_for_every_selection_and_approval(selected, automatic):
    """The last selected file ends it, with or without an approval of its own; the earlier ones, a revision of them and
    an approval's tick do not; the last file handed over again does; a bare ``done`` ends it only when every file is
    skipped."""
    options = opts(*[_SKIP[a] for a in (F, T, P) if a not in selected], *[_AUTO[a] for a in automatic])
    progress = Progress()
    if not selected:
        result = bare_done(progress, options)
        assert isinstance(result, Complete) and ends_analysis("classify", result, options)
        return
    for artifact in selected:
        last = artifact == selected[-1]
        before = progress.step
        result = hand_over(progress, [artifact], options)
        assert isinstance(result, HandOver)
        assert ends_analysis(before, result, options) is last
        progress = result.progress
        if artifact not in automatic:
            again = hand_over(progress, [artifact], options)
            assert ends_analysis(progress.step, again, options) is last
            tick = on_tick(again.progress, artifact, options)
            progress = tick.progress
    done = bare_done(progress, options)
    assert isinstance(done, Complete) and not ends_analysis(progress.step, done, options)


@pytest.mark.parametrize("skip_functional", [True, False], ids=["from-classify", "after-functional"])
@pytest.mark.parametrize("plan_auto", [True, False], ids=["plan-automatic", "plan-approval"])
def test_the_technical_file_and_the_plan_handed_over_together_end_the_analysis(skip_functional, plan_auto):
    options = opts(AUTO_T, *([AUTO_P] if plan_auto else []), *([SKIP_F] if skip_functional else [AUTO_F]))
    progress = Progress()
    if not skip_functional:
        first = hand_over(progress, [F], options)
        assert not ends_analysis(progress.step, first, options)
        progress = first.progress
    result = hand_over(progress, [T, P], options)
    assert isinstance(result, HandOver) and ends_analysis(progress.step, result, options)


def test_a_skip_item_ticked_later_makes_the_waiting_hand_over_the_last():
    result = hand_over(Progress(), [F], {})
    assert not ends_analysis("classify", result, {})
    assert ends_analysis("classify", result, opts(SKIP_T, SKIP_P))
