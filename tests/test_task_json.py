"""``kankan task`` (skills technical §6): the fields per phase and kind, the verification policy it records
(``policy_seen``, workflow technical §10.2), the integration context (workflow technical §15.5), the review reports and
the text form."""
import contextlib
import io

import pytest

from kankan import gitutil
from kankan import analysis, checklists, cli, ibranches, instancestate, tune
from tests.agent_helpers import CODEX, Agents, configure, record_of
from tests.helpers import bind_project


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


DESC = ("Build the thing.\n\n## agent: all\nRun the full suite.\n\n## agent: impl claude\nUse the advisor.\n\n"
        "## agent: review\nCheck the docs.\n\n## agent: none\nA note for people.")


def test_task_fields_of_an_analysis_task(project, fake, agents):
    card = fake.add_card(project.cfg.lists["analysis"], "Analyse me", desc=DESC)
    agent = agents.activate(card, "analysis")
    data = agent.ok("task")
    assert data["phase"] == "analysis" and data["kind"] == "task" and data["step"] == "classify"
    assert data["workflow"]["analysis"] == {"selected": ["functional", "technical", "plan"],
                                            "approval_needed": ["functional", "technical", "plan"]}
    assert data["workflow"]["teamreview"] is True and data["workflow"]["tests"] == "full"
    assert data["workflow"]["skip_focused_tests"] is False
    assert data["card_id"] == card["id"] and data["short"] == card["shortLink"] and data["title"] == "Analyse me"
    assert data["desc"] == "Build the thing.\n\n"
    assert data["card_instructions"] == "## agent: all\nRun the full suite." and data["card_instructions_error"] is None
    assert data["branch"] == record_of(project, card["id"]).branch and data["integration_branch"] == "kankan-agents"
    assert data["integration_context"] is None and data["hold"] is False and data["resumed"] is False
    assert data["files"] == [] and data["reviews"] == [] and data["merge_request"] is None
    assert data["attachments"] == [] and data["dirty_files"] == [] and data["instructions"]
    assert [c["role"] for c in data["comments"]] == ["kankan"]  # the claim comment
    assert "turn" not in data
    assert agent.state().policy_seen == "full"


def test_task_fields_of_implementation_review_and_question(project, fake, agents):
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    plan = {"files": {"plan": {"path": "aiplans/x_plan.md", "commit": "c" * 40, "blob": "b" * 40}},
            "step": "complete", "approved": {"plan": True}}
    agent = agents.activate(card, "impl", analysis=plan)
    data = agent.ok("task")
    assert data["step"] == "check_plan" and data["workflow"]["revised_plan_approval"] is True
    assert data["workflow"]["tests"] == "full"
    assert data["files"] == [{"artifact": "plan", "path": "aiplans/x_plan.md", "commit": "c" * 40, "approved": True}]
    assert data["card_instructions"] == "## agent: all\nRun the full suite.\n\n## agent: impl claude\nUse the advisor."
    instancestate.update_state(project.paths, agent.instance,
                               lambda state: setattr(state, "suspend_requested", {"reason": "hold"}))
    assert agent.ok("task")["kind"] == "hold_wip"

    review = fake.add_card(project.cfg.lists["review"], "Review me", desc=DESC)
    reviewer = agents.activate(review, "review", name="review-codex-1", agent_type=CODEX)
    data = reviewer.ok("task")
    assert "step" not in data and data["workflow"]["teamreview"] is False
    assert data["workflow"]["tests"] == "focused"
    assert reviewer.state().policy_seen == "full"
    assert data["card_instructions"] == "## agent: all\nRun the full suite.\n\n## agent: review\nCheck the docs."

    question = fake.add_card(project.cfg.lists["impl"], "Why?", desc="## agent: cluade\nnot parsed")
    answerer = agents.activate(question, "impl", name="impl-codex-1", agent_type=CODEX, kind="question")
    data = answerer.ok("task")
    assert data["kind"] == "question" and data["branch"] is None and data["desc"] == "## agent: cluade\nnot parsed"
    assert data["card_instructions"] is None and data["card_instructions_error"] is None
    assert data["question_label_removed"] is False and "turn" in data
    assert data["workflow"]["tests"] == "full" and data["workflow"]["verify"] is False


@pytest.mark.parametrize("command,tests,verify", [("", "full", False), ("make test", "none", True)])
def test_full_policy_integration_task(project, fake, agents, command, tests, verify):
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE, "test_command", command)
    card = fake.add_card(project.cfg.lists["integration"], "Integrate me")
    agent = agents.activate(card, "integration")
    agent.commit("src/code.py", "print(1)")

    data = agent.ok("task")
    assert data["workflow"]["tests"] == tests and data["workflow"]["verify"] is verify
    assert "_policy" not in data and "_verify" not in data
    state = agent.state()
    assert state.policy_seen == "full" and state.verify_seen is verify


def test_task_with_invalid_headings_still_answers(project, fake, agents):
    """Workflow T§18.3: a description broken during the task: the text before the first heading, no instructions,
    the problems."""
    card = fake.add_card(project.cfg.lists["impl"], "Card", desc=DESC)
    agent = agents.activate(card, "impl")
    fake.state["cards"][card["id"]]["desc"] = "Spec.\n## agent: cluade\nx\n## agent claude review\ny"
    data = agent.ok("task")
    assert data["desc"] == "Spec.\n" and data["card_instructions"] is None
    assert "`cluade`" in data["card_instructions_error"] and "phase before the harness" in data["card_instructions_error"]
    assert data["card_instructions_error"].count("line ") == 2


def test_task_policy_docs_only_and_skips(project, fake, agents):
    card = fake.add_card(project.cfg.lists["integration"], "Docs")
    agent = agents.activate(card, "integration")
    agent.commit("docs/guide.md", "words")
    data = agent.ok("task")
    assert data["docs_only"] is True and data["workflow"]["tests"] == "none" and data["workflow"]["verify"] is False
    assert agent.state().policy_seen == "docs_only"
    agent.commit("src/code.py", "print(1)")
    checklists.ensure_items(project.board, project.trello.card(card["id"]), checklists.WORKFLOW,
                            [("skip full test suite and kankan verify", True)])
    data = agent.ok("task")
    assert data["docs_only"] is False and data["workflow"]["tests"] == "focused"
    assert agent.state().policy_seen == "focused"
    assert {"checklist": "Workflow", "name": "skip full test suite and kankan verify", "ticked": True} \
        in data["checklist"]


FOCUSED, FULL, FORMER = "skip focused tests", "skip full test suite and kankan verify", "skip all tests"
STAGES = ("analysis", "impl", "review", "integration")


@pytest.mark.parametrize("on,command,path,tests,verify", [
    ((FOCUSED,), "make test", "src/code.py", ("full", "full", "none", "none"), True),
    ((FOCUSED,), "", "src/code.py", ("full", "full", "none", "full"), False),
    ((FOCUSED, FULL), "make test", "src/code.py", ("none",) * 4, False),
    ((FULL,), "make test", "src/code.py", ("focused",) * 4, False),
    ((), "make test", "docs/guide.md", ("none",) * 4, False),
    ((FOCUSED,), "make test", "docs/guide.md", ("none",) * 4, False),
    ((FULL,), "make test", "docs/guide.md", ("none",) * 4, False),
    ((FOCUSED, FULL), "make test", "docs/guide.md", ("none",) * 4, False),
], ids=["focused-verified", "focused-unverified", "both", "full-suite", "docs", "docs-focused", "docs-full-suite",
        "docs-both"])
def test_task_tests_of_every_phase_by_test_items(project, fake, agents, on, command, path, tests, verify):
    """Skip-focused-tests F§4 tests 2–6: the tests each phase's task asks for, by the two test items."""
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE, "test_command", command)
    for stage, expected in zip(STAGES, tests):
        card = fake.add_card(project.cfg.lists[stage], f"Card of {stage}")
        for item in on:
            workflow_item(fake, card, item)
        agent = agents.activate(card, stage)
        agent.commit(path, "words")
        workflow = agent.ok("task")["workflow"]
        assert (workflow["tests"], workflow["verify"], workflow["skip_focused_tests"]) == \
            (expected, verify, FOCUSED in on), stage


@pytest.mark.parametrize("boxes,default,skips_focused,review,impl", [
    ([(FORMER, True)], False, True, "none", "full"),
    ([(FORMER, True), (FULL, True)], False, True, "none", "none"),
    ([(FORMER, True), (FOCUSED, False)], False, False, "focused", "full"),
    ([(FORMER, False)], True, False, "focused", "full"),
], ids=["former-alone", "former-and-full-suite", "new-item-wins", "unticked-former-beats-default"])
def test_task_of_a_card_with_the_former_box(project, fake, agents, boxes, default, skips_focused, review, impl):
    """Skip-focused-tests F§4 tests 8 and 9: a card that lacks `skip focused tests` is read from its `skip all tests`
    box, which beats the workflow default and skips only the focused tests."""
    from tests.helpers import write_settings
    write_settings(project.paths.repo, {"workflow.skip-focused-tests": default})
    for stage, expected in (("impl", impl), ("review", review)):
        card = fake.add_card(project.cfg.lists[stage], f"Card of {stage}")
        for name, ticked in boxes:
            workflow_item(fake, card, name, ticked)
        workflow = agents.activate(card, stage).ok("task")["workflow"]
        assert (workflow["tests"], workflow["skip_focused_tests"]) == (expected, skips_focused), stage


@pytest.mark.parametrize("source", ["box", "default"])
@pytest.mark.parametrize("stage", ["analysis", "impl"])
def test_task_says_that_the_card_skips_focused_tests(project, fake, agents, stage, source):
    """Skip-focused-tests F§4 test 12: `workflow.skip_focused_tests` from the card's box or the workflow default."""
    card = fake.add_card(project.cfg.lists[stage], "Card")
    if source == "box":
        workflow_item(fake, card, FOCUSED)
    else:
        from tests.helpers import write_settings
        write_settings(project.paths.repo, {"workflow.skip-focused-tests": True})
    workflow = agents.activate(card, stage).ok("task")["workflow"]
    assert workflow["skip_focused_tests"] is True and workflow["tests"] == "full"


@pytest.mark.parametrize("before", [True, False])
def test_task_reads_the_test_settings_once(project, fake, agents, monkeypatch, before):
    """Skip-focused-tests T§4: a workflow default saved while the task is read cannot make `workflow.tests` and
    `workflow.skip_focused_tests` disagree."""
    from kankan import integrate
    from tests.helpers import write_settings
    write_settings(project.paths.repo, {"workflow.skip-focused-tests": before})
    card = fake.add_card(project.cfg.lists["review"], "Card")
    workflow_item(fake, card, FULL)
    agent = agents.activate(card, "review")
    real = integrate.card_policy

    def saved_in_between(*args):
        write_settings(project.paths.repo, {"workflow.skip-focused-tests": not before})
        return real(*args)

    monkeypatch.setattr(integrate, "card_policy", saved_in_between)
    workflow = agent.ok("task")["workflow"]
    assert (workflow["tests"], workflow["skip_focused_tests"]) == (("none", True) if before else ("focused", False))


@pytest.mark.parametrize("on", [(), ("skip focused tests",), ("skip focused tests",
                                                              "skip full test suite and kankan verify")],
                         ids=["no-skip", "focused", "both"])
@pytest.mark.parametrize("stage", ["impl", "review", "integration"])
def test_task_policy_no_changes_in_every_phase(project, fake, agents, stage, on):
    """Workflow T§10.2, skip-focused-tests F§4 test 6: a merge request whose branch has only an empty commit runs no
    tests in any phase, also with a test command, whatever the test options; before its first commit it keeps them."""
    tune.write_value(project.main_checkout / tune.TUNE_DIR / tune.COMMITTED_FILE, "test_command", "make test")
    card = fake.add_card(project.cfg.lists[stage], "Merge branch feature into kankan-agents")
    for item in on:
        workflow_item(fake, card, item)
    agent = agents.activate(card, stage, kind="merge_request")
    if stage == "impl":
        data = agent.ok("task")
        assert data["no_changes"] is False
        assert data["workflow"]["tests"] == ("none" if FULL in on else "full")
    gitutil.out(agent.worktree, ["commit", "-q", "--allow-empty", "-m", "Nothing new to merge from feature (0123456)"])
    data = agent.ok("task")
    assert data["no_changes"] is True and data["docs_only"] is False
    assert data["workflow"]["tests"] == "none" and data["workflow"]["verify"] is False
    assert agent.state().policy_seen == "no_changes"


def test_integration_task_without_own_commits_says_to_block(project, fake, agents):
    """Workflow F§6.7: a card that reaches `Integration` with no commit beyond its integration branch (moved there by
    the user) is blocked by the integrator: its task's instructions say so; once the branch has a commit, they are the
    usual integration steps."""
    from kankan import messages

    card = fake.add_card(project.cfg.lists["integration"], "Moved here by hand")
    agent = agents.activate(card, "integration")
    assert agent.ok("task")["instructions"] == messages.INSTRUCTIONS_NO_COMMIT.format(base="kankan-agents")
    agent.commit("src/code.py", "print(1)")
    assert agent.ok("task")["instructions"] == messages.TASK_INSTRUCTIONS["integration"]


def _merge(repo, branch, subject, trailers, files):
    """A first-parent merge of a side commit changing ``files`` into ``branch``, with ``trailers``."""
    tip = gitutil.out(repo, ["rev-parse", f"refs/heads/{branch}"])
    gitutil.out(repo, ["checkout", "-q", "--detach", tip])
    for path, text in files.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
        gitutil.out(repo, ["add", path])
    gitutil.out(repo, ["commit", "-q", "-m", f"work for {subject}"])
    side = gitutil.out(repo, ["rev-parse", "HEAD"])
    tree = gitutil.out(repo, ["rev-parse", f"{side}^{{tree}}"])
    message = subject + ("\n\n" + "\n".join(f"{key}: {value}" for key, value in trailers.items()) if trailers else "")
    merge = gitutil.out(repo, ["commit-tree", tree, "-p", tip, "-p", side, "-m", message])
    gitutil.out(repo, ["update-ref", f"refs/heads/{branch}", merge, tip])
    gitutil.out(repo, ["checkout", "-q", "main"])
    return merge


def test_task_integration_context(project, fake, agents):
    """Workflow F§15 test 29, skills F§9 test 11: the agents of a card of `26-cmsfix` get the base, the cards
    integrated (not the update merge, nor a reopen merge) and the files changed since the base, specification files
    marked, and no diff; an unlabelled card has none."""
    repo = project.paths.repo
    base = gitutil.out(repo, ["rev-parse", "kankan-agents"])
    assert ibranches.create(project.refs, "26-cmsfix", base, [])
    first = _merge(repo, "26-cmsfix", "Card A", {"Kankan-Card": "AAAAaaaa", "Kankan-Tested": "full"},
                   {"aispecs/a_spec_functional.md": "spec", "src/a.py": "a"})
    _merge(repo, "kankan-agents", "Elsewhere", {"Kankan-Card": "ZZZZzzzz"}, {"src/z.py": "z"})
    _merge(repo, "26-cmsfix", "Merge branch kankan-agents into 26-cmsfix",
           {"Kankan-Card": "MMMMmmmm", "Kankan-Merge-Request": "kankan-agents"}, {"src/m.py": "m"})
    _merge(repo, "26-cmsfix", "Reopen 26-cmsfix", {}, {"src/r.py": "r"})
    second = _merge(repo, "26-cmsfix", "Card B", {"Kankan-Card": "BBBBbbbb"}, {"aiplans/b_plan.md": "plan"})
    card = fake.add_card(project.cfg.lists["impl"], "On the branch")
    fake.user_label(card["id"], fake.add_label(project.cfg.board_id, "integration:26-cmsfix", "green")["id"])
    agent = agents.activate(card, "impl", integration_branch="26-cmsfix", label_snapshot=["integration:26-cmsfix"])
    context = agent.ok("task")["integration_context"]
    assert context["branch"] == "26-cmsfix" and context["base"] == base
    assert context["cards"] == [{"short": "AAAAaaaa", "title": "Card A", "merge": first},
                                {"short": "BBBBbbbb", "title": "Card B", "merge": second}]
    assert {entry["path"]: entry["spec"] for entry in context["files"]} == {
        "aispecs/a_spec_functional.md": True, "src/a.py": False, "src/m.py": False, "src/r.py": False,
        "aiplans/b_plan.md": True}
    assert "diff" not in context
    other = fake.add_card(project.cfg.lists["impl"], "Unlabelled")
    plain = agents.activate(other, "impl", name="impl-codex-1", agent_type=CODEX)
    data = plain.ok("task")
    assert data["integration_context"] is None and data["integration_branch"] == "kankan-agents"


def test_reopened_branch_gives_an_empty_context(project, fake, agents):
    """Workflow F§9.8.6, F§15 test 31: once the work of `26-cms` is in the default integration branch, a new labelled
    card reopens it ("Reopen 26-cms") and its agents get a context with no card and no file: it starts again from the
    new base."""
    repo = project.paths.repo
    base = gitutil.out(repo, ["rev-parse", "kankan-agents"])
    assert ibranches.create(project.refs, "26-cms", base, [])
    done = _merge(repo, "26-cms", "Card A", {"Kankan-Card": "AAAAaaaa"}, {"src/a.py": "a"})
    tree = gitutil.out(repo, ["rev-parse", f"{done}^{{tree}}"])
    into_default = gitutil.out(repo, ["commit-tree", tree, "-p", base, "-p", done, "-m", "Merge 26-cms"])
    gitutil.out(repo, ["update-ref", "refs/heads/kankan-agents", into_default, base])
    card = fake.add_card(project.cfg.lists["impl"], "New work on the branch")
    fake.user_label(card["id"], fake.add_label(project.cfg.board_id, "integration:26-cms", "green")["id"])
    agent = agents.activate(card, "impl")
    tip = gitutil.out(repo, ["rev-parse", "refs/heads/26-cms"])
    assert gitutil.out(repo, ["log", "-1", "--format=%s", tip]) == "Reopen 26-cms"
    assert gitutil.out(repo, ["rev-parse", f"{tip}^1"]) == done
    context = agent.ok("task")["integration_context"]
    assert context["branch"] == "26-cms" and context["base"] == into_default
    assert context["cards"] == [] and context["files"] == []


def test_task_lists_review_reports(project, fake, agents):
    card = fake.add_card(project.cfg.lists["impl"], "Reviewed")
    me = fake.me["id"]
    fake.upload(card["id"], "review_1.md", b"# Review 1 by codex-gpt61sol-high (GPT 6.1 Sol)\n\nfix it", member_id=me)
    fake.upload(card["id"], "review_2.md", b"no header", member_id=me)
    fake.upload(card["id"], "review_3.md", b"# Review 3 by someone (x)\n", member_id=fake.owner["id"])
    agent = agents.activate(card, "impl", review_seq=2, review_cycle=2)
    fake.user_comment(card["id"], "impl-claude-1: Review outcome: review_1.md by codex-gpt61sol-high: 2 objections, "
                                  "0 not valid")
    data = agent.ok("task")
    assert [(r["n"], r["type"], r["outcome_posted"]) for r in data["reviews"]] == [
        (1, "codex-gpt61sol-high", True), (2, "unknown", False)]
    assert all(r["path"] for r in data["reviews"]) and data["review_cycle"] == 2


def test_task_text_without_json(project, fake, agents):
    card = fake.add_card(project.cfg.lists["impl"], "Readable", desc=DESC)
    agent = agents.activate(card, "impl")
    agent.env()
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        assert cli.main(["task"]) == 0
    text = out.getvalue()
    assert "Card " + card["shortLink"] in text and "Specification:" in text and "Use the advisor." in text
    assert analysis.CLASSIFY not in text.split("\n")[0]


def workflow_item(fake, card, name, ticked=True):
    """The card's `Workflow` checklist (created when missing) with the item ``name`` in the state given."""
    with fake.lock:
        found = [c for c in fake.state["checklists"].values() if c["idCard"] == card["id"] and c["name"] == "Workflow"]
        checklist = found[0] if found else {"id": fake.new_id(), "idCard": card["id"], "name": "Workflow", "pos": 1,
                                            "checkItems": []}
        fake.state["checklists"][checklist["id"]] = checklist
        checklist["checkItems"] = [item for item in checklist["checkItems"] if item["name"] != name]
        checklist["checkItems"].append({"id": fake.new_id(), "name": name, "pos": len(checklist["checkItems"]) + 1,
                                        "state": "complete" if ticked else "incomplete"})


def test_workflow_partners_by_phase_and_kind_frozen_within_a_task(project, fake, agents):
    """strong-weak T§4: `workflow.partners` is true in an implementation task that does not tick the item, frozen at
    the first read, recomputed at the next task; false in analysis and on question cards."""
    from kankan import messages
    item = messages.PARTNERS_SKIP_OPTION.format(phase="implementation")
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    agent = agents.activate(card, "impl")
    assert agent.ok("task")["workflow"]["partners"] is True
    assert agent.state().task["partners_enabled"] is True
    workflow_item(fake, card, item)  # ticked during the task: the task keeps its choice
    assert agent.ok("task")["workflow"]["partners"] is True
    again = agents.activate(card, "impl", name="impl-claude-2")  # the next task reads the item afresh
    assert again.ok("task")["workflow"]["partners"] is False
    assert again.state().task["partners_enabled"] is False

    review = fake.add_card(project.cfg.lists["review"], "Review me", desc=DESC)
    reviewer = agents.activate(review, "review", name="review-codex-1", agent_type=CODEX)
    assert reviewer.ok("task")["workflow"]["partners"] is True  # partner-tests T§3: review has partners too
    assert reviewer.state().task["partners_enabled"] is True


def test_workflow_partners_follow_the_workflow_default_without_the_item(project, fake, agents):
    """strong-weak F§3: a card without the item follows the workflow default."""
    from tests.helpers import write_settings
    write_settings(project.paths.repo, {"workflow.skip-partner-in-implementation": True})
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    agent = agents.activate(card, "impl")
    assert agent.ok("task")["workflow"]["partners"] is False


def _item(stage):
    from kankan import messages
    return messages.PARTNERS_SKIP_OPTION.format(phase=messages.PHASE_NAMES[stage])


@pytest.mark.parametrize("kind", ["task", "merge_request"])
@pytest.mark.parametrize("stage", ["review", "integration"])
def test_workflow_partners_in_review_and_integration_follow_their_own_item(project, fake, agents, stage, kind):
    """partner-tests T§3: `workflow.partners` is true in a review or integration task of a task or merge-request card,
    false when that phase's item is ticked, unaffected by the other phases' items, and frozen within the task."""
    title = "Merge branch feature into kankan-agents" if kind == "merge_request" else "Check me"
    others = [s for s in ("impl", "review", "integration") if s != stage]
    card = fake.add_card(project.cfg.lists[stage], title, desc=DESC)
    for other in others:  # the other phases' items leave this phase's choice alone
        workflow_item(fake, card, _item(other))
    agent = agents.activate(card, stage, kind=kind)
    assert agent.ok("task")["workflow"]["partners"] is True
    assert agent.state().task["partners_enabled"] is True
    workflow_item(fake, card, _item(stage))  # ticked during the task: the task keeps its choice
    assert agent.ok("task")["workflow"]["partners"] is True
    again = agents.activate(card, stage, kind=kind, name=f"{stage}-claude-2")  # the next task reads it afresh
    assert again.ok("task")["workflow"]["partners"] is False
    assert again.state().task["partners_enabled"] is False


@pytest.mark.parametrize("stage", ["review", "integration"])
def test_workflow_partners_of_a_phase_follow_its_workflow_default(project, fake, agents, stage):
    """partner-tests T§2: a card without the item follows `workflow.skip-partner-in-<phase>`, which leaves the other
    partner phases alone."""
    from tests.helpers import write_settings
    write_settings(project.paths.repo, {f"workflow.skip-partner-in-{stage}": True})
    card = fake.add_card(project.cfg.lists[stage], "Check me", desc=DESC)
    assert agents.activate(card, stage).ok("task")["workflow"]["partners"] is False
    impl = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    assert agents.activate(impl, "impl").ok("task")["workflow"]["partners"] is True


def test_workflow_partners_stay_false_in_analysis_and_on_question_cards(project, fake, agents):
    """partner-tests T§3: the choice exists only in the partner phases, for task and merge-request cards."""
    card = fake.add_card(project.cfg.lists["analysis"], "Analyse me", desc=DESC)
    assert agents.activate(card, "analysis").ok("task")["workflow"]["partners"] is False
    question = fake.add_card(project.cfg.lists["impl"], "Why?", desc=DESC)
    asker = agents.activate(question, "impl", name="impl-codex-1", agent_type=CODEX, kind="question")
    assert asker.ok("task")["workflow"]["partners"] is False
    assert "partners_enabled" not in asker.state().task


def test_workflow_suite_warden_by_setting_phase_and_kind(project, fake, agents):
    """Suite warden T§12: true with the setting on in a task of a phase that may run the full suite; there is no
    ``test_ticket`` without one."""
    from tests.helpers import write_settings
    write_settings(project.paths.repo, {"suite_warden": False})
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    assert agents.activate(card, "impl").ok("task")["workflow"]["suite_warden"] is False
    write_settings(project.paths.repo, {"suite_warden": True})
    for stage, expected in (("analysis", False), ("impl", True), ("review", True), ("integration", True)):
        card = fake.add_card(project.cfg.lists[stage], "Check me", desc=DESC)
        data = agents.activate(card, stage, name=f"{stage}-claude-2").ok("task")
        assert (data["workflow"]["suite_warden"], data["test_ticket"]) == (expected, None), stage
    question = fake.add_card(project.cfg.lists["impl"], "Why?", desc=DESC)
    asker = agents.activate(question, "impl", name="impl-codex-1", agent_type=CODEX, kind="question")
    assert asker.ok("task")["workflow"]["suite_warden"] is False


DEFAULT_SKIP = [
    {"rule": "likelihood < possible and effects < serious and fix effort > small",
     "ratings": {"likelihood": ["very unlikely", "unlikely"], "effects": ["minor", "moderate"],
                 "fix effort": ["medium", "large"]}},
    {"rule": "likelihood < certain and effects < serious and fix effort > medium",
     "ratings": {"likelihood": ["very unlikely", "unlikely", "possible", "likely"],
                 "effects": ["minor", "moderate"], "fix effort": ["large"]}},
]


def test_workflow_skip_objections_follows_the_setting_at_each_read(project, fake, agents):
    """review-skip T§4 and F§8 tests 1 and 2: committed, local over committed and empty values."""
    card = fake.add_card(project.cfg.lists["impl"], "Implement me", desc=DESC)
    agent = agents.activate(card, "impl")
    folder = project.main_checkout / tune.TUNE_DIR
    folder.mkdir(exist_ok=True)
    first = agent.ok("task")
    assert first["workflow"]["skip_objections"] == DEFAULT_SKIP
    one = [{"rule": "effects = minor and fix effort >= medium",
            "ratings": {"effects": ["minor"], "fix effort": ["medium", "large"]}}]
    tune.write_value(folder / tune.COMMITTED_FILE, "skip_objections_when",
                     "effects = minor and fix effort >= medium")
    second = agent.ok("task")
    assert second["task_id"] == first["task_id"] and second["workflow"]["skip_objections"] == one
    tune.write_value(folder / tune.LOCAL_FILE, "skip_objections_when", "likelihood = very unlikely")
    assert agent.ok("task")["workflow"]["skip_objections"] == [
        {"rule": "likelihood = very unlikely", "ratings": {"likelihood": ["very unlikely"]}}]
    tune.write_value(folder / tune.LOCAL_FILE, "skip_objections_when", "")
    assert agent.ok("task")["workflow"]["skip_objections"] == []


def test_workflow_skip_objections_only_in_implementation_tasks(project, fake, agents):
    """review-skip T§4: not on analysis, review and question tasks, but kept while the card is suspended."""
    analysed = fake.add_card(project.cfg.lists["analysis"], "Analyse me", desc=DESC)
    assert "skip_objections" not in agents.activate(analysed, "analysis").ok("task")["workflow"]
    reviewed = fake.add_card(project.cfg.lists["review"], "Review me", desc=DESC)
    reviewer = agents.activate(reviewed, "review", name="review-codex-1", agent_type=CODEX)
    assert "skip_objections" not in reviewer.ok("task")["workflow"]
    question = fake.add_card(project.cfg.lists["impl"], "Why?", desc=DESC)
    asker = agents.activate(question, "impl", name="impl-codex-1", agent_type=CODEX, kind="question")
    data = asker.ok("task")
    assert data["kind"] == "question" and "skip_objections" not in data["workflow"]
    built = fake.add_card(project.cfg.lists["impl"], "Build me", desc=DESC)
    agent = agents.activate(built, "impl")
    instancestate.update_state(project.paths, agent.instance,
                               lambda state: setattr(state, "suspend_requested", {"reason": "hold"}))
    data = agent.ok("task")
    assert data["kind"] == "hold_wip" and data["workflow"]["skip_objections"] == DEFAULT_SKIP
