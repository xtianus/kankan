"""Cards no configured agent may ever take (unavailable-agents F§5 and T§6): the decision, the texts and the
dispatcher step."""
from dataclasses import replace

import pytest

from kankan import agentreports, checklists, dispatcher, dispatcherstate, login
from kankan.boardreader import LIVE
from kankan.errors import KankanError, Status
from kankan.workflow import InstanceView
from tests.helpers import comments_with
from tests.test_choose_type import CODEX, ctx_for, types, write_card_values  # noqa: F401
from tests.test_dispatcher_cycle import CLAUDE, fake, project, record_of, run  # noqa: F401

LOW = "claude-opus55-low"
STUCK = "this card is stuck"


def add(project, fake, list_key="impl", ticks=(), labels=(), desc="Card specification.", name="card"):
    raw = fake.add_card(project.cfg.lists[list_key], name, desc=desc)
    for label_name in labels:
        found = [label for label in fake.state["labels"].values() if label["name"] == label_name]
        label = found[0] if found else fake.add_label(project.cfg.board_id, label_name, "orange")
        fake.user_label(raw["id"], label["id"])
    for item in ticks:
        tick(project, raw["id"], item)
    return raw["id"]


def tick(project, card_id, item):
    checklists.ensure_items(project.board, project.trello.card(card_id), checklists.WORKFLOW, [(item, True)])


def set_tick(fake, card_id, name, ticked):
    for checklist in fake.state["checklists"].values():
        if checklist["idCard"] == card_id:
            for item in checklist["checkItems"]:
                if item["name"] == name:
                    fake.user_tick_check_item(card_id, item["id"], ticked)


def error_on(project, fake, card_id):
    return project.cfg.labels["error"] in fake.state["cards"][card_id]["idLabels"]


def comments(fake, card_id):
    return comments_with(fake, card_id, STUCK)


def entries(project):
    return dispatcherstate.load(project.paths).agents_reported


def configure(project, **harnesses):
    write_card_values(project, "impl", harnesses)


def configure_review(project, **harnesses):
    write_card_values(project, "review", harnesses)


def stuck_of(project, types, card_id, phase_types, phase="impl", **kwargs):
    ctx = ctx_for(project, types, phase_types, **kwargs)
    return agentreports.stuck(ctx.snapshot.cards[card_id], phase, ctx)


def view(name, agent_type, state="working", **changes):
    phase, harness, _ = name.split("-")
    return InstanceView(name=name, phase=phase, harness=harness, type=agent_type, liveness="alive", state=state,
                        launcher_state=changes.pop("launcher_state", state), **changes)


# ---------------------------------------------------------------- the decision (T§1)

@pytest.mark.parametrize("ticks, labels, case", [
    (["only use claude for implementation", "only use codex for implementation"], [], "items_conflict"),
    ([f"only use {LOW} for implementation"], [], "items_unavailable"),
    ([], [f"impl: {CLAUDE}", f"impl: {LOW}"], "labels_conflict"),
    (["only use claude for implementation"], [f"impl: {CODEX}"], "label_items"),
    ([], [f"impl: {LOW}"], "label_unavailable"),
    # precedence: the items first, then the labels
    (["only use claude for implementation", "only use codex for implementation"],
     [f"impl: {CLAUDE}", f"impl: {LOW}"], "items_conflict"),
    ([f"only use {LOW} for implementation"], [f"impl: {CLAUDE}", f"impl: {LOW}"], "items_unavailable"),
    (["only use claude for implementation"], [f"impl: {CODEX}", f"impl: {LOW}"], "labels_conflict"),
    # excluded-agents T§4: exclusions, and their place after the `only use` cases
    (["do not use claude for implementation", "do not use codex for implementation"], [], "items_excluded"),
    (["only use claude for implementation", "do not use claude for implementation"], [], "items_excluded"),
    (["only use claude for implementation", "only use codex for implementation",
      "do not use claude for implementation"], [], "items_conflict"),
    ([f"only use {LOW} for implementation", "do not use codex for implementation"], [], "items_unavailable"),
    (["do not use claude for implementation", "do not use codex for implementation"], [f"impl: {CODEX}"],
     "items_excluded"),
    (["do not use codex for implementation"], [f"impl: {CODEX}"], "label_items"),
    (["do not use codex for implementation"], [f"impl: {LOW}"], "label_unavailable"),
])
def test_stuck_cases(project, fake, types, ticks, labels, case):
    configure(project, claude=CLAUDE, codex=CODEX)
    card_id = add(project, fake, ticks=ticks, labels=labels)
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
    assert found.case == case
    assert found.configured == (CLAUDE, CODEX)


@pytest.mark.parametrize("ticks, labels, why, fix", [
    (["only use claude for implementation", "only use codex for implementation"], [],
     "Its `Workflow` checklist has `only use claude for implementation`, `only use codex for implementation` ticked, "
     "and no agent can match them all.", "of these items, leave ticked only those that name the same configured agent"),
    ([f"only use {LOW} for implementation"], [],
     f"Its `Workflow` checklist has `only use {LOW} for implementation` ticked, and no configured agent matches.",
     "untick it and, to choose another agent, tick an `only use` item that names a configured one (add it by hand if "
     "it is missing), or, if the agent it names is still offered, choose it on the `Implementation Agents` "
     "card in the `kankan` list"),
    ([], [f"impl: {CLAUDE}", f"impl: {LOW}"],
     f"Its labels `impl: {CLAUDE}`, `impl: {LOW}` name different agents.", "keep at most one of these labels"),
    (["only use claude for implementation"], [f"impl: {CODEX}"],
     f"Its label `impl: {CODEX}` reserves it for that agent, but its `Workflow` checklist has `only use claude for "
     "implementation` ticked.", "remove the label or untick the item"),
    ([], [f"impl: {LOW}"], f"Its label `impl: {LOW}` reserves it for an agent that is not configured.",
     "remove the label or, if that agent is still offered, choose it on the `Implementation Agents` card in the "
     "`kankan` list"),
    (["do not use claude for implementation", "do not use codex for implementation"], [],
     "Its `Workflow` checklist has `do not use claude for implementation`, `do not use codex for implementation` "
     "ticked, which rules out every configured agent.", "untick one or more of them, or enable an agent they do not "
     "exclude on the `Implementation Agents` "
     "card in the `kankan` list"),
    (["do not use codex for implementation"], [f"impl: {CODEX}"],
     f"Its label `impl: {CODEX}` reserves it for that agent, but its `Workflow` checklist has `do not use codex for "
     "implementation` ticked.", "remove the label or untick the item"),
])
def test_comment_texts(project, fake, types, ticks, labels, why, fix):
    configure(project, claude=CLAUDE, codex=CODEX)
    card_id = add(project, fake, ticks=ticks, labels=labels)
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
    assert agentreports.comment_text(found) == (
        f"kankan: this card is stuck: no agent can take it for implementation. {why} Agents configured for "
        f"implementation: `{CLAUDE}`, `{CODEX}`. To fix it, {fix}. Once an agent matches, the card goes on and "
        "kankan removes the `Error` it set.")


def test_plural_texts(project, fake, types):
    configure(project, claude=CLAUDE, codex=CODEX)
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation", "only use claude for implementation"])
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
    assert found.case == "items_unavailable"
    assert agentreports.fix_text(found).startswith("untick them and, to choose another agent, ")
    assert "if the agent they name is still offered" in agentreports.fix_text(found)
    labelled = add(project, fake, ticks=["only use claude for implementation", f"only use {CLAUDE} for implementation"],
                   labels=[f"impl: {CODEX}"])
    found = stuck_of(project, types, labelled, {"impl": [CLAUDE, CODEX]})
    assert found.case == "label_items"
    assert agentreports.fix_text(found) == "remove the label or untick the items"


def test_one_excluding_item_text(project, fake, types):
    """excluded-agents F§4 with a single item."""
    configure(project, claude=CLAUDE)
    card_id = add(project, fake, ticks=["do not use claude for implementation"])
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE]})
    assert found.case == "items_excluded"
    assert agentreports.fix_text(found) == (
        "untick it, or enable an agent it does not exclude on the `Implementation Agents` card in the `kankan` list")


def test_items_named_in_each_case(project, fake, types):
    """excluded-agents F§8 tests 7 and 13: the `only use` cases name only those items, the new one all of them."""
    configure(project, claude=CLAUDE, codex=CODEX)
    only_low, not_codex = f"only use {LOW} for implementation", "do not use codex for implementation"
    for ticks, labels_, case, items in [
            ([only_low, not_codex], [], "items_unavailable", (only_low,)),
            (["only use claude for implementation", "do not use claude for implementation"], [], "items_excluded",
             ("only use claude for implementation", "do not use claude for implementation")),
            (["only use claude for implementation", not_codex], [f"impl: {CODEX}"], "label_items",
             ("only use claude for implementation", not_codex)),
            (["do not use claude for implementation", not_codex], [f"impl: {CODEX}"], "items_excluded",
             ("do not use claude for implementation", not_codex)),
            (["do not use claude for implementation"], [f"impl: {CLAUDE}"], "label_items",
             ("do not use claude for implementation",))]:
        card_id = add(project, fake, ticks=ticks, labels=labels_)
        found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
        assert (found.case, found.items) == (case, items), ticks


def test_excluded_harness_without_a_type_does_not_delay_the_report(project, fake, types):
    """excluded-agents T§4, `UNKNOWN`: only an unresolved harness the items would accept matters."""
    configure(project, claude=CLAUDE, codex=CODEX)
    excluded = add(project, fake, ticks=["do not use claude for implementation", "do not use codex for implementation"])
    assert stuck_of(project, types, excluded, {"impl": [CLAUDE]}).case == "items_excluded"
    open_ = add(project, fake, ticks=["do not use claude for implementation"])
    assert stuck_of(project, types, open_, {"impl": [CLAUDE]}) == agentreports.UNKNOWN
    required = add(project, fake, ticks=["only use claude for implementation", "do not use claude for implementation"])
    assert stuck_of(project, types, required, {"impl": [CLAUDE]}).case == "items_excluded"  # codex is not wanted
    typed = add(project, fake, ticks=[f"only use {CODEX} for implementation", f"do not use {CODEX} for implementation"])
    assert stuck_of(project, types, typed, {"impl": [CLAUDE]}) == agentreports.UNKNOWN


def test_every_harness_excluded_is_reported_until_one_is_unticked(project, fake):
    """excluded-agents F§8 test 5."""
    configure(project, claude=CLAUDE, codex=CODEX)
    names = ["do not use claude for implementation", "do not use codex for implementation"]
    card_id = add(project, fake, ticks=names)
    for _ in range(2):
        run(project)
    text, = comments(fake, card_id)
    assert all(f"`{name}`" in text for name in names) and error_on(project, fake, card_id)
    set_tick(fake, card_id, names[0], False)
    run(project)
    assert not error_on(project, fake, card_id) and entries(project) == {}
    assert record_of(project, card_id).holder_type == CLAUDE


def test_label_against_an_excluding_item_goes_on_when_unticked(project, fake):
    """excluded-agents F§8 test 6."""
    configure(project, claude=CLAUDE, codex=CODEX)
    name = "do not use codex for implementation"
    card_id = add(project, fake, ticks=[name], labels=[f"impl: {CODEX}"])
    run(project)
    text, = comments(fake, card_id)
    assert f"`impl: {CODEX}`" in text and f"`{name}`" in text and error_on(project, fake, card_id)
    set_tick(fake, card_id, name, False)
    run(project)
    assert not error_on(project, fake, card_id)
    assert record_of(project, card_id).holder_type == CODEX


def test_label_against_an_excluding_item_goes_on_when_the_label_is_removed(project, fake):
    """excluded-agents F§8 test 6: the item stays ticked, so the other harness takes the card."""
    configure(project, claude=CLAUDE, codex=CODEX)
    card_id = add(project, fake, ticks=["do not use codex for implementation"], labels=[f"impl: {CODEX}"])
    run(project)
    assert error_on(project, fake, card_id)
    label = next(found["id"] for found in fake.state["labels"].values() if found["name"] == f"impl: {CODEX}")
    fake.user_label(card_id, label, add=False)
    run(project)
    assert not error_on(project, fake, card_id) and entries(project) == {}
    assert record_of(project, card_id).holder_type == CLAUDE


def test_excluded_review_waits_for_the_busy_agent_without_a_report(project, fake):
    """excluded-agents F§8 test 3."""
    configure_review(project, claude=CLAUDE, codex=CODEX)
    first = add(project, fake, "review", ticks=["do not use codex for review"])
    run(project)
    assert record_of(project, first).holder_type == CLAUDE
    second = add(project, fake, "review", ticks=["do not use codex for review"])
    report = run(project)
    assert report.reasons[second] == dispatcher.UNAVAILABLE
    assert record_of(project, second) is None
    assert not error_on(project, fake, second) and comments(fake, second) == []


def test_both_forms_of_one_label(project, fake, types):
    configure(project, claude=CLAUDE, codex=CODEX)
    both = f"`impl: {CODEX}`, `{CODEX}`"
    for ticks, items, remove in [
            (["only use claude for implementation"], "`only use claude for implementation`", "the item"),
            (["only use claude for implementation", f"only use {CLAUDE} for implementation"],
             f"`only use claude for implementation`, `only use {CLAUDE} for implementation`", "the items")]:
        card_id = add(project, fake, ticks=ticks, labels=[f"impl: {CODEX}", CODEX])
        found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
        assert found.case == "label_items"
        assert agentreports.why_text(found) == (
            f"Its labels {both} reserve it for that agent, but its `Workflow` checklist has {items} ticked.")
        assert agentreports.fix_text(found) == f"remove these labels or untick {remove}"
    card_id = add(project, fake, labels=[f"impl: {LOW}", LOW])
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
    assert found.case == "label_unavailable"
    assert agentreports.why_text(found) == (
        f"Its labels `impl: {LOW}`, `{LOW}` reserve it for an agent that is not configured.")
    assert agentreports.fix_text(found) == (
        "remove these labels or, if that agent is still offered, choose it on the `Implementation Agents` card in the "
        "`kankan` list")


def test_not_stuck_however_unavailable_the_agents_are(project, fake, types):
    configure(project, claude=CLAUDE)
    card_id = add(project, fake, ticks=[f"only use {CLAUDE} for implementation"])
    for views in ([], [view("impl-claude-1", CLAUDE)], [view("impl-claude-1", CLAUDE, launcher_state="limited")],
                  [view("impl-claude-1", CLAUDE, not_starting=True)]):
        assert stuck_of(project, types, card_id, {"impl": [CLAUDE]}, views=views, maxima={("impl", "claude"): 1},
                        logged_out=["claude"], check=lambda t: "rejected") is None


def test_unserved_phase_and_integration_are_never_stuck(project, fake, types):
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    ctx = replace(ctx_for(project, types, {"impl": []}), unserved=["impl"])
    assert agentreports.stuck(ctx.snapshot.cards[card_id], "impl", ctx) is None
    integration = add(project, fake, "integration", labels=[f"impl: {LOW}"])
    assert stuck_of(project, types, integration, {"integration": [CLAUDE]}, phase="integration") is None


def test_question_card_is_not_stuck_for_its_labels(project, fake, types):
    configure(project, claude=CLAUDE)
    card_id = add(project, fake, labels=[f"impl: {LOW}", f"impl: {CODEX}"])
    fake.user_label(card_id, project.cfg.labels["question"])
    assert stuck_of(project, types, card_id, {"impl": [CLAUDE]}) is None


def test_unresolved_type_is_unknown(project, fake, types):
    configure(project, claude=CLAUDE, codex=CODEX)
    named = add(project, fake, ticks=["only use codex for implementation"])
    assert stuck_of(project, types, named, {"impl": [CLAUDE]}) == agentreports.UNKNOWN
    other = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    found = stuck_of(project, types, other, {"impl": [CLAUDE]})
    assert found.configured == (CLAUDE, "codex")
    assert "`codex` (no usable type)" in agentreports.comment_text(found)
    none = add(project, fake, labels=[f"impl: {LOW}"])
    assert stuck_of(project, types, none, {"impl": []}) == agentreports.UNKNOWN
    unparsed = add(project, fake, labels=["impl: other-model1-high"])  # restricts nothing: any harness may resolve
    assert stuck_of(project, types, unparsed, {"impl": []}) == agentreports.UNKNOWN


def test_label_of_a_harness_not_serving_while_no_type_resolves(project, fake, types):
    """Without ticked items the comment never speaks of them, also when no type of the phase is resolved."""
    configure(project, claude=CLAUDE)
    card_id = add(project, fake, labels=[f"impl: {CODEX}"])
    found = stuck_of(project, types, card_id, {"impl": []})
    assert (found.case, found.items) == ("label_unavailable", ())


def test_key_ignores_order_and_follows_types(project, fake, types):
    configure(project, claude=CLAUDE, codex=CODEX)
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    found = stuck_of(project, types, card_id, {"impl": [CLAUDE, CODEX]})
    assert found.key.startswith("impl-")
    assert replace(found, configured=(CODEX, CLAUDE)).key == found.key
    assert replace(found, configured=(CLAUDE,)).key != found.key


def test_state_without_reports_loads():
    assert dispatcherstate.DispatcherState.from_dict({"cycle": 3}).agents_reported == {}


# ---------------------------------------------------------------- the step, F§5

def test_codex_disabled_on_review_reports_and_takes_next(project, fake):
    """F§5 test 1."""
    stuck_id = add(project, fake, "review", ticks=["only use codex for review"])
    other = add(project, fake, "review")
    run(project)
    assert error_on(project, fake, stuck_id) and not error_on(project, fake, other)
    text, = comments(fake, stuck_id)
    assert "`only use codex for review`" in text and f"`{CLAUDE}`" in text and "To fix it, untick it" in text
    assert record_of(project, other).holder is not None
    assert record_of(project, stuck_id) is None or record_of(project, stuck_id).holder is None


def test_tick_names_an_old_type(project, fake):
    """F§5 test 2."""
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    run(project)
    assert error_on(project, fake, card_id)
    assert f"only use {LOW} for implementation" in comments(fake, card_id)[0]
    assert dispatcherstate.load(project.paths).agents_reported[card_id]["posted"]


def test_one_comment_per_problem(project, fake):
    """F§5 test 3."""
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    for _ in range(3):
        run(project)
    assert len(comments(fake, card_id)) == 1
    fake.user_label(card_id, project.cfg.labels["error"], add=False)
    for _ in range(2):
        run(project)
    assert not error_on(project, fake, card_id) and len(comments(fake, card_id)) == 1
    configure(project, claude="claude-opus55-high")
    run(project)
    first, second = comments(fake, card_id)
    assert "claude-opus55-high" in second and error_on(project, fake, card_id)
    assert first.count("@boardowner") == 1 and second.count("@boardowner") == 1


@pytest.mark.parametrize("how", ["untick", "setting"])
def test_fixed_card_loses_error_and_is_taken(project, fake, how):
    """F§5 test 4."""
    name = f"only use {LOW} for implementation"
    card_id = add(project, fake, ticks=[name])
    run(project)
    assert error_on(project, fake, card_id)
    if how == "untick":
        set_tick(fake, card_id, name, False)
    else:
        configure(project, claude=LOW)
    run(project)
    assert not error_on(project, fake, card_id) and entries(project) == {}
    assert record_of(project, card_id).holder is not None
    assert len(comments(fake, card_id)) == 1


def test_two_harnesses_ticked(project, fake):
    """F§5 test 5."""
    card_id = add(project, fake, ticks=["only use claude for implementation", "only use codex for implementation"])
    run(project)
    assert "no agent can match them all" in comments(fake, card_id)[0]


def test_implementer_label_cases(project, fake):
    """F§5 test 6."""
    configure(project, claude=CLAUDE, codex=CODEX)
    contradicting = add(project, fake, labels=[f"impl: {CODEX}"], ticks=["only use claude for implementation"])
    two = add(project, fake, labels=[f"impl: {CLAUDE}", f"impl: {LOW}"])
    merge = add(project, fake, labels=[f"impl: {LOW}"],
                desc=f"kankan-merge-request: main {'a' * 40} kankan-agents top\n")
    question = add(project, fake, labels=[f"impl: {CLAUDE}", f"impl: {LOW}"])
    fake.user_label(question, project.cfg.labels["question"])
    run(project)
    assert "but its `Workflow` checklist has" in comments(fake, contradicting)[0]
    assert "name different agents" in comments(fake, two)[0]
    assert "reserves it for an agent that is not configured" in comments(fake, merge)[0]
    assert comments(fake, question) == [] and not error_on(project, fake, question)


@pytest.mark.parametrize("state", ["busy", "max", "logged_out", "limited", "unchecked"])
def test_temporarily_unavailable_agent_is_not_reported(project, fake, monkeypatch, state):
    """F§5 test 7."""
    from kankan import boardsettings
    if state == "busy":
        monkeypatch.setattr(dispatcher, "instance_views", lambda *a, **k: [view("impl-claude-1", CLAUDE)])
    elif state == "max":
        monkeypatch.setattr(dispatcher, "instance_views",
                            lambda *a, **k: [view("impl-claude-1", LOW, state="idle")])
    elif state == "limited":
        monkeypatch.setattr(dispatcher, "instance_views",
                            lambda *a, **k: [view("impl-claude-1", CLAUDE, launcher_state="limited")])
    elif state == "logged_out":
        login.mark_out(project, "claude", None)
    else:
        monkeypatch.setattr(boardsettings, "check_status", lambda project, agent_type: "pending")
    card_id = add(project, fake, ticks=[f"only use {CLAUDE} for implementation"])
    report = run(project)
    assert report.reasons.get(card_id) is not None
    assert not error_on(project, fake, card_id) and comments(fake, card_id) == []


def test_other_reasons_come_first(project, fake):
    """F§5 test 8."""
    held = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    fake.user_label(held, project.cfg.labels["hold"])
    blocker = fake.add_card(project.cfg.lists["analysis"], "Blocker")
    waiting = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    fake.add_attachment(waiting, f"https://trello.com/c/{blocker['shortLink']}")
    run(project)
    assert comments(fake, held) == [] and comments(fake, waiting) == []
    fake.user_label(held, project.cfg.labels["hold"], add=False)
    for attachment in list(fake.state["cards"][waiting]["attachments"]):
        fake.remove_attachment(waiting, attachment["id"])
    run(project)
    assert len(comments(fake, held)) == 1 and len(comments(fake, waiting)) == 1
    fake.user_label(held, project.cfg.labels["hold"])
    run(project)
    assert error_on(project, fake, held) and held in entries(project)


def test_every_harness_disabled_is_not_reported(project, fake):
    """F§5 test 9."""
    configure(project, claude="")
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    report = run(project)
    assert report.reasons[card_id] == dispatcher.NO_TYPE
    assert not error_on(project, fake, card_id) and comments(fake, card_id) == []


def test_users_error_stays(project, fake):
    """F§5 test 10."""
    name = f"only use {LOW} for implementation"
    card_id = add(project, fake, ticks=[name])
    fake.user_label(card_id, project.cfg.labels["error"])
    run(project)
    assert len(comments(fake, card_id)) == 1
    set_tick(fake, card_id, name, False)
    run(project)
    assert error_on(project, fake, card_id) and entries(project) == {}


def test_fixed_then_stuck_again(project, fake):
    """F§5 test 11."""
    name = f"only use {LOW} for implementation"
    card_id = add(project, fake, ticks=[name])
    run(project)
    set_tick(fake, card_id, name, False)
    fake.user_label(card_id, project.cfg.labels["hold"])
    run(project)
    assert not error_on(project, fake, card_id)
    fake.user_label(card_id, project.cfg.labels["hold"], add=False)
    set_tick(fake, card_id, name, True)
    run(project)
    assert error_on(project, fake, card_id) and len(comments(fake, card_id)) == 2


@pytest.mark.parametrize("target", ["done", "review"])
def test_moved_card_loses_error(project, fake, target):
    """F§5 test 12."""
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    run(project)
    assert error_on(project, fake, card_id)
    fake.user_move(card_id, project.cfg.lists[target])
    run(project)
    assert not error_on(project, fake, card_id) and entries(project) == {}


def test_type_replaced_during_the_settings_step(project, fake, monkeypatch):
    """The label of a type replaced in this very cycle is removed before the report."""
    from kankan import boardsettings
    configure(project, claude=CLAUDE)
    card_id = add(project, fake, labels=[f"impl: {CLAUDE}"])
    real = boardsettings.poll

    def change(project_, *args, **kwargs):
        real(project_, *args, **kwargs)
        configure(project, claude=LOW)
    monkeypatch.setattr(boardsettings, "poll", change)
    run(project)
    assert not error_on(project, fake, card_id) and comments(fake, card_id) == []
    names = [fake.state["labels"][label]["name"] for label in fake.state["cards"][card_id]["idLabels"]]
    assert f"impl: {CLAUDE}" not in names
    assert record_of(project, card_id).holder is not None


# ---------------------------------------------------------------- failures (T§6)

def test_failed_comment_after_the_label(project, fake, monkeypatch):
    name = f"only use {LOW} for implementation"
    card_id = add(project, fake, ticks=[name])
    real = type(project.trello).comment_once

    def failing(self, card, text, op_id):
        raise KankanError(Status.TRELLO_ERROR, "no comment")
    monkeypatch.setattr(type(project.trello), "comment_once", failing)
    run(project)
    assert error_on(project, fake, card_id) and comments(fake, card_id) == []
    assert not entries(project)[card_id]["posted"]
    monkeypatch.setattr(type(project.trello), "comment_once", real)
    run(project)
    assert len(comments(fake, card_id)) == 1 and entries(project)[card_id]["posted"]
    set_tick(fake, card_id, name, False)
    run(project)
    assert not error_on(project, fake, card_id)


def test_crash_after_the_post_before_posted(project, fake):
    card_id = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    run(project)

    def unposted(state):
        state.agents_reported[card_id]["posted"] = False
    dispatcherstate.update(project.paths, unposted)
    run(project)
    assert len(comments(fake, card_id)) == 1 and entries(project)[card_id]["posted"]


def test_failing_card_does_not_stop_the_next(project, fake, monkeypatch):
    first = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    second = add(project, fake, ticks=[f"only use {LOW} for implementation"])
    real = type(project.trello).comment_once

    def failing(self, card, text, op_id):
        if card == first:
            raise KankanError(Status.TRELLO_ERROR, "no comment")
        return real(self, card, text, op_id)
    monkeypatch.setattr(type(project.trello), "comment_once", failing)
    report = run(project)
    assert "agent_reports" not in report.errors
    assert len(comments(fake, second)) == 1


def test_card_corrected_before_the_live_read(project, fake, monkeypatch):
    name = f"only use {LOW} for implementation"
    card_id = add(project, fake, ticks=[name])
    real = agentreports.normalize.notifying

    def correct(project_, card, text):
        set_tick(fake, card_id, name, False)
        return real(project_, card, text)
    monkeypatch.setattr(agentreports.normalize, "notifying", correct)
    run(project)
    assert not error_on(project, fake, card_id) and comments(fake, card_id) == []


def test_no_restricted_card_builds_no_context(project, fake, monkeypatch):
    add(project, fake, "review", labels=[f"review: {CLAUDE}"])
    add(project, fake, "impl")
    snapshot = project.board.snapshot(LIVE)

    def forbidden(*args, **kwargs):
        raise AssertionError("a context was built")
    monkeypatch.setattr(dispatcher, "context", forbidden)
    agentreports.step(project, snapshot, list(snapshot.cards.values()), {}, {}, dispatcherstate.Store(project.paths))
