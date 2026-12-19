"""Effective skills (skills technical §3): resolution of the default, the override and the extension, their
materialization, the claim note and ``kankan skill show``. Acceptance tests 1, 2, 3 and 5 of skills functional §9."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from kankan.errors import KankanError, Status
from kankan import cli as v2_cli
from kankan import tune
from tests.conftest import ROOT, git

REVIEW = "kankan-review"
OVERRIDE = f"kankan.tune/skills-override/{REVIEW}/SKILL.md"
EXTENSION = f"kankan.tune/skills-extend/{REVIEW}/SKILL.md"


def shipped(skill=REVIEW):
    return (Path(tune.__file__).parent / "skills" / skill / "SKILL.md").read_text(encoding="utf-8")


def front_matter(text):
    lines = text.splitlines(keepends=True)
    assert lines[0] == "---\n"
    end = next(i for i in range(1, len(lines)) if lines[i] == "---\n")
    return "".join(lines[:end + 1])


def put(main, relative, content, mtime_ns=None):
    path = Path(main) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    if mtime_ns is not None:
        os.utime(path, ns=(mtime_ns, mtime_ns))
    return path


@pytest.fixture
def main(git_repo):
    return git_repo


@pytest.fixture
def gcd(main):
    return main / ".git"


OWN_FRONT = "---\nname: kankan-review\ndescription: The project's own review skill.\n---\n"


# ------------------------------------------------------------------------------------------------ resolution

def test_default_skill_is_the_shipped_text_when_the_folder_is_missing_or_without_skill_files(main):
    for checkout in (None, main):
        effective = tune.effective(checkout, REVIEW)
        assert effective.text == shipped()
        assert effective.origin == "default" and effective.sources == [] and effective.warnings == []
    tune.ensure_structure(main)  # only readme.md files: no skill text anywhere
    assert tune.effective(main, REVIEW).origin == "default"
    assert tune.claim_note(main, "review") == ""


def test_unknown_skill_is_a_usage_error(main):
    with pytest.raises(KankanError) as err:
        tune.effective(main, "kankan-orchestration")
    assert err.value.status == Status.USAGE_ERROR and "kankan-orchestration" in err.value.message
    assert "kankan-review" in err.value.message  # the known names are listed


def test_override_replaces_and_keeps_shipped_front_matter_when_missing(main):
    put(main, OVERRIDE, OWN_FRONT + "\n# My review\n\nCheck everything twice.\n")
    own = tune.effective(main, REVIEW)
    assert own.text == OWN_FRONT + "\n# My review\n\nCheck everything twice.\n"  # its own front matter is kept
    assert own.origin == "overridden" and own.sources == [OVERRIDE] and own.warnings == []
    assert shipped().split("---\n", 2)[2].strip() not in own.text  # replaced entirely

    put(main, OVERRIDE, "# My review\n\nCheck everything twice.\n")
    bare = tune.effective(main, REVIEW)
    assert bare.text == front_matter(shipped()) + "# My review\n\nCheck everything twice.\n"
    assert bare.origin == "overridden"

    put(main, OVERRIDE, "---\r\nname: kankan-review\r\n---\r\nCRLF text\r\n")  # a CRLF file is still front matter
    assert tune.effective(main, REVIEW).text == "---\r\nname: kankan-review\r\n---\r\nCRLF text\r\n"


def test_override_acceptance_the_claim_note_and_the_next_task_read_it(main):
    """Skills functional §9 test 2: the override applies from the next read; the claim comment mentions it."""
    assert tune.claim_note(main, "review") == ""
    put(main, OVERRIDE, "Review it my way.\n")
    assert tune.claim_note(main, "review") == "(skills: kankan-review overridden)"
    put(main, "kankan.tune/skills-extend/kankan-workflow/SKILL.md", "Also do this.\n")
    assert tune.claim_note(main, "review") == "(skills: kankan-review overridden, kankan-workflow extended)"
    put(main, EXTENSION, "More about reviews.\n")
    assert tune.claim_note(main, "review") == \
        "(skills: kankan-review overridden and extended, kankan-workflow extended)"
    assert tune.claim_note(main, "integration") == "(skills: kankan-workflow extended)"  # other phase skills: default


def test_claim_note_lists_the_skills_the_phase_reads(main):
    for skill in tune.SKILLS:
        put(main, f"kankan.tune/skills-extend/{skill}/SKILL.md", "Extra.\n")
    notes = {phase: tune.claim_note(main, phase) for phase in ("analysis", "impl", "review", "integration")}
    assert notes["analysis"] == "(skills: kankan-analysis extended, kankan-teamreview extended, kankan-workflow extended)"
    assert notes["impl"] == ("(skills: kankan-implementation extended, kankan-partners extended, kankan-teamreview extended, "
                             "kankan-workflow extended)")
    assert notes["review"] == "(skills: kankan-partners extended, kankan-review extended, kankan-workflow extended)"
    assert notes["integration"] == "(skills: kankan-integration extended, kankan-partners extended, kankan-workflow extended)"
    with pytest.raises(ValueError):
        tune.claim_note(main, "normalization")


def test_extension_appended_after_marker_and_strips_extension_front_matter(main):
    """Skills functional §9 test 3, also with an override."""
    marker = f"<!-- extension from {EXTENSION} -->"
    put(main, EXTENSION, "---\nname: ignored\ndescription: ignored\n---\n\n\n## Extra\n\nAlways run the linter.\n\n")
    extended = tune.effective(main, REVIEW)
    assert extended.text == shipped().rstrip() + f"\n\n{marker}\n\n## Extra\n\nAlways run the linter.\n"
    assert "ignored" not in extended.text
    assert extended.origin == "extended" and extended.sources == [EXTENSION]

    put(main, OVERRIDE, OWN_FRONT + "\nMy own review.\n")
    both = tune.effective(main, REVIEW)
    assert both.text == OWN_FRONT + f"\nMy own review.\n\n{marker}\n\n## Extra\n\nAlways run the linter.\n"
    assert both.origin == "overridden and extended" and both.sources == [OVERRIDE, EXTENSION]


def test_header_comment_of_skill_show_is_not_part_of_a_copied_override(main):
    """The documented way to override is to copy what ``skill show`` prints: its first line is kankan's comment."""
    copied = f"<!-- kankan skill {REVIEW}: default — materialized at /x/.git/kankan/skills/{REVIEW}/ -->\n" + shipped()
    put(main, OVERRIDE, copied)
    assert tune.effective(main, REVIEW).text == shipped()


def test_only_skill_folders_and_files_count(main):
    put(main, "kankan.tune/skills-override/kankan-other/SKILL.md", "Not a kankan skill.\n")
    put(main, f"kankan.tune/skills-override/{REVIEW}/readme.md", "Documentation, never a skill.\n")
    for skill in tune.SKILLS:
        assert tune.effective(main, skill).origin == "default"


def test_empty_or_unreadable_override_ignored_with_warning(main):
    label = OVERRIDE
    cases = {
        "empty": b"",
        "blank": b" \n\t\n",
        "front matter only": OWN_FRONT.encode(),
        "invalid utf-8": b"\xff\xfe\x00 not text",
    }
    for name, content in cases.items():
        put(main, OVERRIDE, content)
        effective = tune.effective(main, REVIEW)
        assert effective.text == shipped(), name
        assert effective.origin == "default" and effective.sources == [], name
        assert len(effective.warnings) == 1 and label in effective.warnings[0], name
    assert "UTF-8" in tune.effective(main, REVIEW).warnings[0]

    Path(main / OVERRIDE).unlink()
    (main / OVERRIDE).mkdir()  # a directory named SKILL.md cannot be read
    effective = tune.effective(main, REVIEW)
    assert effective.origin == "default" and "cannot be read" in effective.warnings[0]
    (main / OVERRIDE).rmdir()

    put(main, OVERRIDE, "My review.\n")
    put(main, EXTENSION, "  \n")  # an empty extension is ignored: the override alone applies
    effective = tune.effective(main, REVIEW)
    assert effective.origin == "overridden" and effective.text.endswith("My review.\n")
    assert len(effective.warnings) == 1 and EXTENSION in effective.warnings[0]
    assert tune.claim_note(main, "review") == "(skills: kankan-review overridden)"


# ------------------------------------------------------------------------------------------------ materialization

def test_materialize_writes_the_effective_skill_under_the_git_common_directory(main, gcd):
    folder = tune.materialize(gcd, REVIEW)
    assert folder == gcd / "kankan" / "skills" / REVIEW
    assert (folder / "SKILL.md").read_text(encoding="utf-8") == shipped()
    assert sorted(path.name for path in folder.iterdir()) == ["SKILL.md"]
    assert tune.effective(main, REVIEW, gcd).folder == folder
    assert tune.effective(main, REVIEW).folder is None
    # nothing else is written: no temporary folder, no file in the working tree
    assert sorted(os.listdir(folder.parent)) == [f".{REVIEW}.stamp", REVIEW]
    assert (gcd / "kankan" / "skills.lock").is_file() and git(main, "status", "--porcelain") == ""


def test_materialize_copies_companion_files_extension_wins_excludes_readme(main, gcd):
    put(main, OVERRIDE, "Override text.\n")
    put(main, f"kankan.tune/skills-override/{REVIEW}/readme.md", "override readme")
    put(main, f"kankan.tune/skills-override/{REVIEW}/references/guide.md", "from the override")
    put(main, f"kankan.tune/skills-override/{REVIEW}/references/only-override.md", "kept")
    script = put(main, f"kankan.tune/skills-override/{REVIEW}/scripts/check.sh", "#!/bin/sh\necho override\n")
    script.chmod(0o755)
    put(main, EXTENSION, "Extension text.\n")
    put(main, f"kankan.tune/skills-extend/{REVIEW}/README.md", "extension readme")
    put(main, f"kankan.tune/skills-extend/{REVIEW}/references/guide.md", "from the extension")
    put(main, f"kankan.tune/skills-extend/{REVIEW}/scripts/more.sh", "#!/bin/sh\n")
    folder = tune.materialize(gcd, REVIEW)
    assert (folder / "SKILL.md").read_text() == tune.effective(main, REVIEW).text
    assert (folder / "references" / "guide.md").read_text() == "from the extension"  # the extension wins a name clash
    assert (folder / "references" / "only-override.md").read_text() == "kept"
    assert (folder / "scripts" / "more.sh").is_file()
    assert os.access(folder / "scripts" / "check.sh", os.X_OK)  # scripts stay executable
    assert not any(path.name.lower() == "readme.md" for path in folder.rglob("*"))
    # SKILL.md files of the sources are never copied over the effective one
    assert sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()) == [
        "SKILL.md", "references/guide.md", "references/only-override.md", "scripts/check.sh", "scripts/more.sh"]


def test_materialize_copies_companions_whether_or_not_the_skill_file_applies(main, gcd):
    put(main, OVERRIDE, "")  # ignored with a warning, yet the folder's scripts and references stay available
    put(main, f"kankan.tune/skills-override/{REVIEW}/references/from-override.md", "kept")
    put(main, f"kankan.tune/skills-extend/{REVIEW}/references/from-extension.md", "kept too")  # no SKILL.md at all
    folder = tune.materialize(gcd, REVIEW)
    assert (folder / "SKILL.md").read_text() == shipped()
    assert sorted(path.relative_to(folder).as_posix() for path in folder.rglob("*") if path.is_file()) == [
        "SKILL.md", "references/from-extension.md", "references/from-override.md"]


def test_materialize_refreshes_when_a_source_changes_and_only_then(main, gcd, monkeypatch, tmp_path):
    source = put(main, OVERRIDE, "first text\n", mtime_ns=10**18)
    folder = tune.materialize(gcd, REVIEW)
    marker = folder / "marker"
    marker.write_text("untouched")  # a rebuild replaces the whole folder, so this file tells whether it ran
    assert tune.materialize(gcd, REVIEW) == folder and marker.exists()  # unchanged sources: nothing is rewritten

    source.write_text("other text\n")  # same size, another modification time
    os.utime(source, ns=(10**18 + 10**9, 10**18 + 10**9))
    assert tune.materialize(gcd, REVIEW) == folder
    assert (folder / "SKILL.md").read_text().endswith("other text\n") and not marker.exists()

    marker.write_text("untouched")
    put(main, f"kankan.tune/skills-override/{REVIEW}/references/new.md", "added")  # a companion appears
    tune.materialize(gcd, REVIEW)
    assert (folder / "references" / "new.md").read_text() == "added" and not marker.exists()
    marker.write_text("untouched")
    (main / f"kankan.tune/skills-override/{REVIEW}/references/new.md").unlink()  # and disappears
    tune.materialize(gcd, REVIEW)
    assert not (folder / "references").exists() and not marker.exists()

    marker.write_text("untouched")
    package = tmp_path / "package"  # an upgraded kankan ships another text
    (package / REVIEW).mkdir(parents=True)
    (package / REVIEW / "SKILL.md").write_text("---\nname: x\n---\nNew default.\n")
    monkeypatch.setattr(tune, "shipped_skills_dir", lambda: package)
    Path(main / OVERRIDE).unlink()
    tune.materialize(gcd, REVIEW)
    assert (folder / "SKILL.md").read_text().endswith("New default.\n") and not marker.exists()


def test_materialize_removes_leftovers_of_a_crashed_build(main, gcd):
    folder = tune.materialize(gcd, REVIEW)
    stale = folder.parent / f".build-{REVIEW}-crashed"
    stale.mkdir()
    (stale / "half").write_text("x")
    put(main, OVERRIDE, "Changed.\n")
    tune.materialize(gcd, REVIEW)
    assert not stale.exists()


def test_concurrent_materialize_no_race(main, gcd):
    """Eight processes keep changing and materializing one skill: none fails, the folder is complete at the end and no
    temporary folder is left behind (the lock and the replace by rename)."""
    put(main, OVERRIDE, "Text.\n")
    put(main, f"kankan.tune/skills-override/{REVIEW}/references/guide.md", "guide")
    script = (
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "from kankan import tune\n"
        "main, gcd, ident = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])\n"
        "source = main / 'kankan.tune/skills-override/kankan-review/SKILL.md'\n"
        "for turn in range(25):\n"
        "    tick = time.time_ns() + ident\n"
        "    os.utime(source, ns=(tick, tick))\n"
        "    folder = tune.materialize(gcd, 'kankan-review', main)\n"
        "    assert folder == gcd / 'kankan' / 'skills' / 'kankan-review'\n"
    )
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    procs = [subprocess.Popen([sys.executable, "-c", script, str(main), str(gcd), str(ident)], env=env,
                              stderr=subprocess.PIPE, text=True) for ident in range(8)]
    errors = [proc.communicate()[1] for proc in procs]
    assert [proc.returncode for proc in procs] == [0] * 8, errors
    folder = gcd / "kankan" / "skills" / REVIEW
    assert (folder / "SKILL.md").read_text().endswith("Text.\n")
    assert (folder / "references" / "guide.md").read_text() == "guide"
    assert sorted(os.listdir(folder.parent)) == [f".{REVIEW}.stamp", REVIEW]


# ------------------------------------------------------------------------------------------------ skill show

def show(argv, capsys):
    code = v2_cli.main(["skill", "show", *argv])
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_skill_show_header_comment_format_and_outside_any_project_prints_default(main, gcd, tmp_path, monkeypatch, capsys):
    """Skills functional §9 test 1, and the format of the first line (skills technical §2)."""
    folder = f"{gcd}/kankan/skills/{REVIEW}/"
    monkeypatch.chdir(main)
    code, out, _ = show([REVIEW], capsys)
    first, text = out.split("\n", 1)
    assert code == 0
    assert first == f"<!-- kankan skill {REVIEW}: default — materialized at {folder} -->"
    assert text == shipped()  # the text follows unchanged
    assert (Path(folder) / "SKILL.md").read_text() == shipped()

    put(main, OVERRIDE, "Own text.\n")
    first = show([REVIEW], capsys)[1].split("\n", 1)[0]
    assert first == f"<!-- kankan skill {REVIEW}: overridden ({OVERRIDE}) — materialized at {folder} -->"
    put(main, EXTENSION, "Extra.\n")
    first = show([REVIEW], capsys)[1].split("\n", 1)[0]
    assert first == (f"<!-- kankan skill {REVIEW}: overridden and extended ({OVERRIDE}, {EXTENSION}) — "
                     f"materialized at {folder} -->")
    Path(main / OVERRIDE).unlink()
    first = show([REVIEW], capsys)[1].split("\n", 1)[0]
    assert first == f"<!-- kankan skill {REVIEW}: extended ({EXTENSION}) — materialized at {folder} -->"

    outside = tmp_path / "not-a-repository"
    outside.mkdir()
    monkeypatch.chdir(outside)
    code, out, _ = show([REVIEW], capsys)
    assert code == 0 and out == f"<!-- kankan skill {REVIEW}: default -->\n" + shipped()
    assert not (outside / ".git").exists() and list(outside.iterdir()) == []  # nothing is written

    code, out, _ = show(["kankan-nothing"], capsys)  # an unknown skill is a usage error
    assert code == Status.USAGE_ERROR.exit_code and out == ""


def test_skill_show_json_and_warnings(main, monkeypatch, capsys):
    monkeypatch.chdir(main)
    put(main, OVERRIDE, "")
    code = v2_cli.main(["skill", "show", REVIEW, "--json"])
    captured = capsys.readouterr()
    envelope = json.loads(captured.out)
    assert code == 0 and envelope["ok"] and captured.err.startswith("warning: ")  # stdout is the envelope alone
    data = envelope["data"]
    assert data["skill"] == REVIEW and data["origin"] == "default" and data["text"] == shipped()
    assert data["folder"].endswith(f"/kankan/skills/{REVIEW}") and len(data["warnings"]) == 1
    code, out, err = show([REVIEW], capsys)  # in text, the warning goes to stderr and the output stays the skill
    assert code == 0 and out.startswith("<!-- kankan skill") and "warning: " in err and OVERRIDE in err
    code = v2_cli.main(["--json", "skill", "show", "kankan-nothing"])  # the flag works before the command too
    assert code == 41 and json.loads(capsys.readouterr().out)["status"] == "usage_error"


def test_skill_show_does_not_fail_when_nothing_can_be_materialized(main, gcd, monkeypatch, capsys):
    monkeypatch.chdir(main)
    (gcd / "kankan").write_text("a file where the folder should be")
    code, out, _ = show([REVIEW], capsys)
    assert code == 0 and out.split("\n", 1)[0].startswith(f"<!-- kankan skill {REVIEW}: default — not materialized (")
    assert out.split("\n", 1)[1] == shipped()


def worktree_of(main, name):
    path = main.parent / name
    git(main, "worktree", "add", "-q", "--detach", str(path))
    return path


def test_skill_show_in_a_worktree_reads_the_main_checkout(main, monkeypatch, capsys):
    put(main, OVERRIDE, "Main checkout text.\n")
    worktree = worktree_of(main, "instance")
    put(worktree, OVERRIDE, "A worktree's own file, never read.\n")  # an agent's worktree is never a source
    before = git(worktree, "status", "--porcelain")
    monkeypatch.chdir(worktree)
    code, out, _ = show([REVIEW], capsys)
    assert code == 0 and out.endswith("Main checkout text.\n") and "never read" not in out
    assert f"materialized at {main}/.git/kankan/skills/{REVIEW}/" in out
    assert git(worktree, "status", "--porcelain") == before  # nothing is written in the worktree


def test_two_projects_read_their_own_override(git_repo, tmp_path):
    """Skills functional §9 test 5: two projects on one machine, each reviewer gets its own override, through the
    command a loader runs (from a worktree of each project, in separate processes)."""
    first, second = git_repo, tmp_path / "coding" / "other"
    shutil.copytree(git_repo, second, symlinks=True)
    put(first, OVERRIDE, "Review rule of the first project.\n")
    put(second, OVERRIDE, "Review rule of the second project.\n")
    outputs = []
    for project in (first, second):
        worktree = worktree_of(project, f"{project.name}-instance")
        run = subprocess.run([sys.executable, "-m", "kankan", "skill", "show", REVIEW], cwd=worktree,
                             capture_output=True, text=True, env={**os.environ, "PYTHONPATH": str(ROOT)})
        assert run.returncode == 0, run.stderr
        outputs.append(run.stdout)
    assert "first project" in outputs[0] and "second project" not in outputs[0]
    assert "second project" in outputs[1] and "first project" not in outputs[1]
    assert f"materialized at {first}/.git/kankan/skills/" in outputs[0]
    assert f"materialized at {second}/.git/kankan/skills/" in outputs[1]
    assert (first / ".git/kankan/skills" / REVIEW / "SKILL.md").read_text().endswith("first project.\n")
    assert (second / ".git/kankan/skills" / REVIEW / "SKILL.md").read_text().endswith("second project.\n")
