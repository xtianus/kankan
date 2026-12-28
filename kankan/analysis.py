"""The analysis step machine (workflow technical §7.3; functional §6.2-§6.3): which hand-over of ``kankan done`` the
analysis accepts at each step, what each one makes kankan do, and what a tick of an approval item moves.

Pure: no Trello, Git or file access. The caller reads the card (a live read under the project lock), gives the option
values as ``Options`` and carries out the effects it gets back, in order. A refusal changes nothing, and no function
changes the progress it is given: each returns the new one.

What the caller owns. The machine does not know the files and the comments, so the caller checks each file (§7.3 step 2,
before the effects) and fills ``Progress.files[A]`` after the ``Upload(A)`` (path, commit, blob, attachment, name), and
sets ``Progress.approval_requested_at`` from the date of the comment it posts for a ``RequestApproval``. The machine
carries ``files`` through untouched and clears ``approval_requested_at`` whenever the step is left or a request is made
again, so a date it holds always belongs to the request of the current ``approve_A`` step.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Mapping, Sequence, Union

from kankan import messages

FUNCTIONAL, TECHNICAL, PLAN = "functional", "technical", "plan"
ARTIFACTS: tuple[str, ...] = (FUNCTIONAL, TECHNICAL, PLAN)  # the order of the analysis; also the artifact names

CLASSIFY = "classify"
COMPLETE = "complete"
_APPROVE = "approve_"
STEPS: tuple[str, ...] = (CLASSIFY, FUNCTIONAL, _APPROVE + FUNCTIONAL, TECHNICAL, _APPROVE + TECHNICAL, PLAN,
                          _APPROVE + PLAN, COMPLETE)

# The items that steer the analysis (workflow functional §4.3). The ``Workflow`` ones are read with
# ``checklists.option``; an approval item lives in ``User Commands`` and counts as on when it is ticked.
SKIP_ITEMS: dict[str, str] = {
    FUNCTIONAL: "skip functional specification",
    TECHNICAL: "skip technical specification",
    PLAN: "skip implementation plan",
}
AUTO_ITEMS: dict[str, str] = {
    FUNCTIONAL: "automatically approve functional specifications",
    TECHNICAL: "automatically approve technical specification",
    PLAN: "automatically approve implementation plan in analysis",
}
APPROVAL_ITEMS: dict[str, str] = {
    FUNCTIONAL: "Functional spec accepted",
    TECHNICAL: "Technical spec accepted",
    PLAN: "Implementation plan accepted",
}
REVISED_PLAN_ITEM = "Revised plan accepted"  # implementation's, unticked together with the analysis ones on rework
WORKFLOW_OPTIONS: tuple[str, ...] = (*SKIP_ITEMS.values(), *AUTO_ITEMS.values())
OPTION_ITEMS: tuple[str, ...] = (*WORKFLOW_OPTIONS, *APPROVAL_ITEMS.values())

# The option values of a call, by item name: whether the item is on. An item that is not in the mapping is off. The
# caller fills every name of ``OPTION_ITEMS`` from one live read of the card: ``checklists.option`` for the
# ``WORKFLOW_OPTIONS``, the tick of the item in ``User Commands`` (off when absent) for the approval items.
Options = Mapping[str, bool]

# The forms of ``kankan done`` that hand something over: one artifact, or the technical file with the plan.
_FORMS: tuple[tuple[str, ...], ...] = ((FUNCTIONAL,), (TECHNICAL,), (PLAN,), (TECHNICAL, PLAN))
_SUFFIXES: dict[str, str] = {FUNCTIONAL: "_spec_functional.md", TECHNICAL: "_spec_technical.md", PLAN: "_plan.md"}


@dataclass
class Progress:
    """The ``analysis`` object of the card's record (workflow technical §3.2, §7.3).

    ``selected`` and ``auto`` hold only the artifacts whose choice was read: ``selected[A]`` (the artifact is not
    skipped) when A's step starts, ``auto[A]`` (A needs no approval) at A's first hand-over; a stored choice is never
    read again. ``approved[A]`` is set once A is approved, by tick or automatically."""
    step: str = CLASSIFY
    selected: dict[str, bool] = field(default_factory=dict)
    auto: dict[str, bool] = field(default_factory=dict)
    files: dict[str, dict[str, Any]] = field(default_factory=dict)
    approved: dict[str, bool] = field(default_factory=dict)
    approval_requested_at: str | None = None

    def copy(self) -> Progress:
        return Progress(self.step, dict(self.selected), dict(self.auto),
                        {artifact: dict(file) for artifact, file in self.files.items()}, dict(self.approved),
                        self.approval_requested_at)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"step": self.step, "selected": dict(self.selected), "auto": dict(self.auto),
                                "files": {artifact: dict(file) for artifact, file in self.files.items()},
                                "approved": dict(self.approved)}
        if self.approval_requested_at is not None:
            data["approval_requested_at"] = self.approval_requested_at
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> Progress:
        """The progress stored in a record's ``analysis`` (None: the analysis has not started). ValueError for a step
        or a field this module does not write."""
        if data is None:
            return cls()
        step = data.get("step", CLASSIFY)
        if step not in STEPS:
            raise ValueError(f"unknown analysis step {step!r}")
        requested = data.get("approval_requested_at")
        if requested is not None and not isinstance(requested, str):
            raise ValueError("approval_requested_at is not a date")
        files = data.get("files", {})
        if not isinstance(files, dict) or not all(isinstance(file, dict) for file in files.values()):
            raise ValueError("analysis files are not a mapping of mappings")
        return cls(step, _flags(data, "selected"), _flags(data, "auto"),
                   {str(artifact): dict(file) for artifact, file in files.items()}, _flags(data, "approved"),
                   requested)


def _flags(data: Mapping[str, Any], key: str) -> dict[str, bool]:
    value = data.get(key, {})
    if not isinstance(value, dict) or not all(isinstance(flag, bool) for flag in value.values()):
        raise ValueError(f"analysis {key} is not a mapping of booleans")
    return {str(artifact): flag for artifact, flag in value.items()}


# ---------------------------------------------------------------------- results and effects


@dataclass(frozen=True)
class Refuse:
    """The call is not accepted (``needs_action``): ``message`` names the current step. Nothing changes."""
    message: str


@dataclass(frozen=True)
class Upload:
    """Upload the committed file of the artifact as its attachment (§7.4) and record ``files[artifact]``."""
    artifact: str


@dataclass(frozen=True)
class RequestApproval:
    """Add the artifact's approval item to ``User Commands`` (unticked, if absent), comment the approval request with
    the cache note, record the comment's date as ``approval_requested_at`` and signal ``waiting``."""
    artifact: str


@dataclass(frozen=True)
class Advance:
    """The artifact is approved and the step moved on to the next selected artifact: ``progress`` is the progress now
    (``progress.step`` is that artifact). After a tick the launcher sends the agent its next prompt."""
    progress: Progress


@dataclass(frozen=True)
class Complete:
    """The artifact is approved and no selected artifact is left, or ``done`` was bare with nothing selected: analysis
    completes directly (§7.5) without waking the agent. ``progress`` is the progress now, at step ``complete``."""
    progress: Progress


Effect = Union[Upload, RequestApproval, Advance, Complete]


@dataclass(frozen=True)
class HandOver:
    """An accepted hand-over: the ``effects`` to carry out in order and the new ``progress``. Of two hand-overs in one
    call (``--technical`` with ``--plan``) the effects of the first come first, ending with the ``Advance`` that makes
    the plan the current artifact; only the last effect's progress is the call's, ``progress``."""
    effects: tuple[Effect, ...]
    progress: Progress


# ---------------------------------------------------------------------- the machine


def _first_selected(work: Progress, options: Options, start: int = 0) -> str | None:
    """The first selected artifact from ``ARTIFACTS[start:]``, reading (and storing in ``work``) the skip option of
    each artifact up to it that has no stored choice."""
    for artifact in ARTIFACTS[start:]:
        if artifact not in work.selected:
            work.selected[artifact] = not options.get(SKIP_ITEMS[artifact], False)
        if work.selected[artifact]:
            return artifact
    return None


def selection(progress: Progress, options: Options) -> list[str]:
    """The artifacts the card selects, as ``kankan task`` reports them while the step is ``classify``: a stored choice,
    otherwise the skip option read now. Nothing is stored."""
    return [artifact for artifact in ARTIFACTS
            if progress.selected.get(artifact, not options.get(SKIP_ITEMS[artifact], False))]


def _refuse(progress: Progress, options: Options) -> Refuse:
    """The refusal of a call the step does not accept, naming the step and what it expects."""
    step = progress.step
    if step == COMPLETE:
        hint = messages.ANALYSIS_HINT_COMPLETE
    elif step == CLASSIFY:
        first = _first_selected(progress.copy(), options)
        hint = (messages.ANALYSIS_HINT_NONE_SELECTED if first is None
                else messages.ANALYSIS_HINT_FIRST.format(artifact=messages.ANALYSIS_ARTIFACTS[first]))
    elif step.startswith(_APPROVE):
        hint = messages.ANALYSIS_HINT_APPROVAL.format(artifact=messages.ANALYSIS_ARTIFACTS[step[len(_APPROVE):]])
    else:
        hint = messages.ANALYSIS_HINT_HAND_OVER.format(artifact=messages.ANALYSIS_ARTIFACTS[step])
    return Refuse(messages.ANALYSIS_REFUSED.format(step=step, hint=hint))


def _move_on(work: Progress, after: str, options: Options) -> Advance | Complete:
    """Move ``work`` (in place) to the next selected artifact after ``after``, reading its skip option and every one
    before it, or to ``complete`` when none is left."""
    next_artifact = _first_selected(work, options, ARTIFACTS.index(after) + 1)
    work.approval_requested_at = None
    if next_artifact is None:
        work.step = COMPLETE
        return Complete(work.copy())
    work.step = next_artifact
    return Advance(work.copy())


def _check_step(work: Progress, artifact: str, options: Options) -> bool:
    """§7.3 step 1: at ``classify`` the artifact must be the first selected one (which starts its step); otherwise it
    must be the current step or its approval step (a resubmission)."""
    if work.step == CLASSIFY:
        if _first_selected(work, options) != artifact:
            return False
        work.step = artifact
        return True
    return work.step in (artifact, _APPROVE + artifact)


def _hand_over_one(work: Progress, artifact: str, options: Options) -> list[Effect]:
    """§7.3 steps 3-6 for one artifact whose step was checked, in place: upload; ``auto`` read once (a resubmission keeps
    it); approval needed and not ticked in the live card read: request it and wait; otherwise approved and moved on."""
    effects: list[Effect] = [Upload(artifact)]
    if artifact not in work.auto:
        work.auto[artifact] = options.get(AUTO_ITEMS[artifact], False)
    if work.auto[artifact] or options.get(APPROVAL_ITEMS[artifact], False):
        work.approved[artifact] = True
        effects.append(_move_on(work, artifact, options))
    else:
        work.step = _APPROVE + artifact
        work.approval_requested_at = None  # the old request, if any, is replaced by the one the caller posts
        effects.append(RequestApproval(artifact))
    return effects


def hand_over(progress: Progress, artifacts: Sequence[str], options: Options) -> HandOver | Refuse:
    """``kankan done --spec|--technical|--plan`` (``artifacts`` is ``["functional"]``, ``["technical"]``, ``["plan"]``)
    or ``--technical`` with ``--plan`` (``["technical", "plan"]``, in that order), at any step.

    The pair is accepted at ``classify`` when the functional file is skipped, and at ``technical``, when the technical
    file needs no approval of its own (``auto.technical`` or its approval item ticked) and the plan is selected; it is
    handled as two hand-overs. At ``approve_technical`` it is refused. A refusal, of either half, stores nothing."""
    form = tuple(artifacts)
    if form not in _FORMS:
        return Refuse(messages.ANALYSIS_REFUSED.format(step=progress.step, hint=messages.ANALYSIS_HINT_COMBINATION))
    work = progress.copy()
    if not _check_step(work, form[0], options):
        return _refuse(progress, options)
    if len(form) == 2 and progress.step == _APPROVE + TECHNICAL:
        return Refuse(messages.ANALYSIS_REFUSED.format(step=progress.step, hint=messages.ANALYSIS_HINT_PAIR_STEP))
    effects = _hand_over_one(work, form[0], options)
    if len(form) == 2:
        if any(isinstance(effect, RequestApproval) for effect in effects):
            return Refuse(messages.ANALYSIS_REFUSED.format(step=progress.step,
                                                           hint=messages.ANALYSIS_HINT_PAIR_APPROVAL))
        if work.step != PLAN:  # the plan is skipped: analysis completed with the technical file
            return Refuse(messages.ANALYSIS_REFUSED.format(step=progress.step,
                                                           hint=messages.ANALYSIS_HINT_PAIR_PLAN_SKIPPED))
        effects += _hand_over_one(work, PLAN, options)
    return HandOver(tuple(effects), work)


def bare_done(progress: Progress, options: Options) -> Complete | Refuse:
    """``kankan done`` without an artifact: completes analysis at step ``complete``, and at ``classify`` when all
    three artifacts are skipped (the skip options are read now and stored); any other step is refused."""
    if progress.step == COMPLETE:
        return Complete(progress.copy())
    if progress.step == CLASSIFY:
        work = progress.copy()
        if _first_selected(work, options) is None:
            work.step = COMPLETE
            return Complete(work)
    return _refuse(progress, options)


def ends_analysis(before: str, result: HandOver | Complete, options: Options) -> bool:
    """Whether an accepted ``done`` is the last of the analysis, when the phase check runs (branch-check T§4):
    ``before`` is the step before it, ``result`` the answer of ``hand_over`` or ``bare_done``. A last file that waits
    for its approval counts; a bare ``done`` at ``complete`` does not, since the last file already passed the check."""
    if isinstance(result, Complete):
        return before == CLASSIFY
    last = result.effects[-1]
    if isinstance(last, RequestApproval):
        return isinstance(on_tick(result.progress, last.artifact, options), Complete)
    return isinstance(last, Complete)


def on_tick(progress: Progress, artifact: str, options: Options) -> Advance | Complete | None:
    """The approval item of ``artifact`` was seen ticked. While the step is ``approve_<artifact>`` the artifact is
    approved and the step moves on, reading the next artifact's skip option: ``Advance`` to it, or ``Complete`` when
    none is left. At any other step the tick is stale (the step never goes back, so an item unticked after the step
    moved on changes nothing) and the result is None."""
    if progress.step != _APPROVE + artifact:
        return None
    work = progress.copy()
    work.approved[artifact] = True
    return _move_on(work, artifact, options)


def reset_for_rework() -> list[str]:
    """The ``User Commands`` items to untick when the user moves the card back to ``Analysis`` from a later list (§3.2):
    the three approvals and the revised plan's. The caller also resets the record's ``analysis`` and ``plan``."""
    return [*APPROVAL_ITEMS.values(), REVISED_PLAN_ITEM]


def file_name_ok(kind: str, path: str, spec_dir: str, plan_dir: str) -> bool:
    """Whether ``path`` (relative to the repository root) is a file name the analysis accepts for the artifact ``kind``
    (§7.3): below ``spec_dir`` for the functional and technical files, ``plan_dir`` for the plan, and named
    ``<topic>_spec_functional.md``, ``<topic>_spec_technical.md`` or ``<topic>_plan.md`` with a non-blank ``<topic>``.
    The folder is compared by path segments, not by text; an absolute path or a ``..`` segment is refused."""
    directory = PurePosixPath(plan_dir if kind == PLAN else spec_dir)
    where = PurePosixPath(path)
    if where.is_absolute() or ".." in where.parts or ".." in directory.parts:
        return False
    depth = len(directory.parts)
    if len(where.parts) <= depth or where.parts[:depth] != directory.parts:
        return False
    suffix = _SUFFIXES[kind]
    return where.name.endswith(suffix) and where.name[:-len(suffix)].strip() != ""
