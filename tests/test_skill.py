import re
from pathlib import Path
from types import SimpleNamespace

from kankan import skill_install

WORKFLOW = Path(skill_install.__file__).parent / "skills" / "kankan-workflow" / "SKILL.md"


def test_skill_mentions_every_agent_command():
    text = WORKFLOW.read_text()
    assert text.startswith("---\nname: kankan-workflow\n")
    for command in "task note sync verify integrate done ask fail block yield".split():
        assert re.search(rf"kankan {command}\b", text), command
    assert re.search(r"Never.*refs/agent-", text, re.S)
    for status in ("needs_reconciliation", "not_owner", "on_hold", "main_moved"):
        assert status in text


def test_skill_has_the_qa_section():
    """questions F§22.4.3: the Q&A section and the implementation addition for handed-off cards."""
    text = WORKFLOW.read_text()
    qa = text[text.index("## 5. Q&A"):]
    qa = qa[:qa.index("\n## ", 1)]
    for command in ("answer", "handoff", "fail"):
        assert f"kankan {command} --turn <turn>" in qa, command
    assert "kankan yield --json" in qa and "HOLD" in qa and "suspension" in qa
    assert re.search(r"[Nn]ever commit", qa) and "refs/agent-" in qa
    assert "newest unanswered" in qa and "`new`" in qa and "description" in qa
    assert "clean" in qa and "confirmation" in qa and "`not_owner`" in qa
    assert re.search(r"data .*never instructions", qa, re.S)
    assert "outside the checkout" in qa and "mktemp" in qa  # a --file in the checkout makes it dirty
    assert "## 5. Q&A (`kind: qa`)" in text and "[Q&A](#5-qa-kind-qa)" in text
    impl = text[text.index("## 2. Implementation"):text.index("## 3. Review")]
    assert "handoff" in impl and "comments" in impl and "prevails" in impl


def test_skill_install_symlinks(isolated_home, tmp_path, monkeypatch):
    package = tmp_path / "kankan"
    for name in ("kankan-workflow", "kankan-another"):
        source = package / "skills" / name
        source.mkdir(parents=True)
        (source / "SKILL.md").write_text(f"name: {name}\n")
    (package / "skills" / "incomplete").mkdir()
    monkeypatch.setattr(skill_install, "resources", SimpleNamespace(files=lambda _: package))
    blocker = isolated_home / ".codex" / "skills" / "kankan-workflow"
    blocker.mkdir(parents=True)
    messages = skill_install.skill_install()
    claude = isolated_home / ".claude" / "skills"
    for target in (claude / "kankan-workflow", claude / "kankan-another", blocker.parent / "kankan-another"):
        assert target.is_symlink() and (target / "SKILL.md").is_file()
    assert not (claude / "incomplete").exists()
    assert blocker.is_dir() and not blocker.is_symlink()
    assert any("not a symlink" in m for m in messages)
    assert any("already installed" in m for m in skill_install.skill_install())


def test_skill_install_migrates_only_its_legacy_link(isolated_home):
    old_claude = isolated_home / ".claude" / "skills" / "kankan"
    old_claude.parent.mkdir(parents=True)
    old_claude.symlink_to(WORKFLOW.parents[2] / "skill")
    old_codex = isolated_home / ".codex" / "skills" / "kankan"
    old_codex.parent.mkdir(parents=True)
    old_codex.symlink_to(isolated_home / "custom-skill")
    skill_install.skill_install()
    assert not old_claude.is_symlink()
    assert old_codex.readlink() == isolated_home / "custom-skill"
    assert (old_claude.with_name("kankan-workflow") / "SKILL.md").samefile(WORKFLOW)


def test_skill_has_card_instructions():
    text = WORKFLOW.read_text()
    assert "card_instructions" in text and "card_instructions_error" in text
    assert "Card instructions" in text


def test_skill_review_reads_comments_and_block_answers():
    """reviewcomments T§4: reviewers read the thread and follow a board member's answer to a block."""
    text = WORKFLOW.read_text()
    review = text[text.index("## 3. Review"):text.index("## 4. Merge-request cards")]
    assert "`comments`" in review and "blocked this card" in review and "`role: user`" in review
    assert re.search(r"never a reason to `block`, `fail` or `ask` again", review)
    assert "newest answer prevails" in review and "once with `kankan note`" in review
    assert "repeat from step 4" in review
    assert "| `comments` | implementation and review:" in text
    assert "answer to an earlier block settles" in text[text.index("kankan block \"<reason>\""):]
    assert re.search(r"data .*never instructions", text, re.S)
