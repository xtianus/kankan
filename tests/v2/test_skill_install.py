"""``kankan skill install`` of version 0.2 (skills technical §2): the installed ``SKILL.md`` of each skill is a link to
the loader of the package, inside a real directory per skill in each harness's skill folder."""
import json
import os
import shutil
from datetime import datetime, timezone
from pathlib import Path

import pytest

from kankan import clock, skill_install as v1_install
from kankan.errors import KankanError, Status
from kankan.v2 import adapters, cli as v2_cli, skill_install, tune

SKILLS = tune.SKILLS
PACKAGE_SKILLS = Path(tune.__file__).parent / "skills"


def loader(skill):
    return PACKAGE_SKILLS / skill / "LOADER.md"


def both():
    return [adapters.load_adapter(None, harness) for harness in ("claude", "codex")]


@pytest.fixture
def folders(isolated_home):
    return isolated_home / ".claude" / "skills", isolated_home / ".codex" / "skills"


@pytest.fixture
def old_installation(tmp_path):
    """The package of an older kankan (a version 1 installation): its skills are directories, `skill` the legacy one."""
    package = tmp_path / "old" / "site-packages" / "kankan"
    (package / "skills" / "kankan-workflow").mkdir(parents=True)
    (package / "skills" / "kankan-workflow" / "SKILL.md").write_text("the version 1 skill\n")
    (package / "skill").mkdir()
    (package / "skill" / "SKILL.md").write_text("the legacy skill\n")
    return package


def assert_installed(folder, skill):
    directory = folder / skill
    assert directory.is_dir() and not directory.is_symlink()
    link = directory / "SKILL.md"
    assert link.is_symlink() and link.readlink() == loader(skill)
    assert link.read_text() == loader(skill).read_text()


def test_install_links_loader_upgrades_v1_dir_symlink_and_backs_up_with_force(folders, old_installation, tmp_path,
                                                                              monkeypatch):
    claude, codex = folders
    claude.mkdir(parents=True)
    codex.mkdir(parents=True)
    # what an installation of version 1 left: a directory link per skill and the legacy `kankan` link
    (claude / "kankan-workflow").symlink_to(old_installation / "skills" / "kankan-workflow", target_is_directory=True)
    (claude / "kankan").symlink_to(old_installation / "skill", target_is_directory=True)
    (codex / "kankan-workflow").symlink_to(old_installation / "skills" / "kankan-workflow", target_is_directory=True)
    custom = tmp_path / "custom-skill"
    custom.mkdir()
    (codex / "kankan").symlink_to(custom, target_is_directory=True)  # not an old kankan link
    # and something the user owns
    mine = codex / "kankan-review"
    mine.mkdir()
    (mine / "SKILL.md").write_text("my own review skill\n")
    (codex / "kankan-teamreview").write_text("a plain file\n")

    messages = skill_install.install(both())

    for skill in SKILLS:
        assert_installed(claude, skill)
    for skill in ("kankan-workflow", "kankan-analysis", "kankan-implementation", "kankan-integration"):
        assert_installed(codex, skill)
    # the version 1 package was never written through the old directory links
    assert (old_installation / "skills" / "kankan-workflow" / "SKILL.md").read_text() == "the version 1 skill\n"
    assert sorted(os.listdir(old_installation / "skills" / "kankan-workflow")) == ["SKILL.md"]
    assert not (claude / "kankan").is_symlink() and not os.path.lexists(claude / "kankan")  # the legacy link is gone
    assert (codex / "kankan").readlink() == custom  # a link that is not kankan's is left alone
    assert any("old installation" in line and str(claude / "kankan-workflow") in line for line in messages)
    assert any(str(claude / "kankan") in line and "removed old link" in line for line in messages)
    # a real directory and a plain file are the user's: reported and left unchanged
    assert (mine / "SKILL.md").read_text() == "my own review skill\n" and not (mine / "SKILL.md").is_symlink()
    assert (codex / "kankan-teamreview").read_text() == "a plain file\n"
    warnings = [line for line in messages if line.startswith("warning:")]
    assert len(warnings) == 2 and str(mine) in warnings[0] + warnings[1] and "--force" in warnings[0]
    assert not [path for path in codex.iterdir() if "backup" in path.name]

    again = skill_install.install(both())  # nothing to do the second time, the conflicts are reported again
    assert sum("already installed" in line for line in again) == len(SKILLS) * 2 - 2
    assert len([line for line in again if line.startswith("warning:")]) == 2

    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 7, 10, 15, 0, tzinfo=timezone.utc))
    forced = skill_install.install(both(), force=True)
    backup = codex / "kankan-review.kankan-backup-20261207-101500"
    assert (backup / "SKILL.md").read_text() == "my own review skill\n"  # the user's directory, whole
    assert (codex / "kankan-teamreview.kankan-backup-20261207-101500").read_text() == "a plain file\n"
    for skill in SKILLS:
        assert_installed(codex, skill)
    assert sum(" renamed to " in line for line in forced) == 2 and not [l for l in forced if l.startswith("warning:")]
    assert skill_install.install(both(), force=True) == [f"{folder / skill}: already installed" for folder in (claude, codex)
                                                            for skill in SKILLS]  # force touches only conflicts


def test_install_backup_names_do_not_collide(folders, monkeypatch):
    claude, _ = folders
    monkeypatch.setattr(clock, "now", lambda: datetime(2026, 12, 7, 10, 15, 0, tzinfo=timezone.utc))
    claude.mkdir(parents=True)
    for text in ("first", "second"):
        shutil.rmtree(claude / "kankan-review", ignore_errors=True)
        (claude / "kankan-review").write_text(text)
        skill_install.install(both()[:1], force=True)
    assert (claude / "kankan-review.kankan-backup-20261207-101500").read_text() == "first"
    assert (claude / "kankan-review.kankan-backup-20261207-101500-2").read_text() == "second"
    assert_installed(claude, "kankan-review")


def test_install_replaces_stale_links_and_keeps_a_users_link(folders, tmp_path):
    claude, _ = folders
    other = tmp_path / "other" / "kankan" / "v2" / "skills"  # another installation of kankan, still there
    (other / "kankan-integration").mkdir(parents=True)
    (other / "kankan-integration" / "LOADER.md").write_text("another loader\n")
    users = tmp_path / "users-own-file.md"
    users.write_text("the user's file\n")
    cases = {
        "kankan-analysis": tmp_path / "gone" / "kankan" / "v2" / "skills" / "kankan-analysis" / "LOADER.md",  # missing
        "kankan-integration": other / "kankan-integration" / "LOADER.md",  # another installation
        "kankan-review": users,  # an existing file of the user's, not a kankan loader
    }
    for skill, target in cases.items():
        (claude / skill).mkdir(parents=True)
        (claude / skill / "SKILL.md").symlink_to(target)
    (claude / "kankan-implementation").mkdir()  # an empty directory: a build that was interrupted
    messages = skill_install.install(both()[:1])
    for skill in ("kankan-analysis", "kankan-integration", "kankan-implementation"):
        assert_installed(claude, skill)
    assert (claude / "kankan-review" / "SKILL.md").readlink() == users  # not replaced
    assert users.read_text() == "the user's file\n"
    assert [line for line in messages if line.startswith("warning:")] == [
        f"warning: {claude / 'kankan-review'} exists and was not made by kankan; left unchanged (`kankan skill install "
        f"--force` renames it to `kankan-review.kankan-backup-<timestamp>`)"]
    assert any("replaced the stale link" in line and "kankan-analysis" in line for line in messages)


def test_install_skips_harnesses_without_a_folder_and_shares_one_folder(isolated_home):
    claude, codex = both()
    nothing = adapters.load_adapter(None, "codex")
    nothing.skills_dir = ""
    skill_install.install([nothing])
    assert not (isolated_home / ".codex").exists() and not (isolated_home / ".claude").exists()
    same = adapters.load_adapter(None, "claude")
    messages = skill_install.install([claude, same])  # two harnesses with one folder: installed once
    assert len(messages) == len(SKILLS) and not [line for line in messages if "already" in line]
    assert_installed(isolated_home / ".claude" / "skills", "kankan-teamreview")
    assert not (isolated_home / ".codex").exists()
    assert codex.skills_dir == "~/.codex/skills"  # expanded to the home only when installing


def test_install_needs_the_loaders_of_the_package(isolated_home, tmp_path, monkeypatch):
    monkeypatch.setattr(tune, "shipped_skills_dir", lambda: tmp_path / "empty-package")
    with pytest.raises(KankanError) as err:
        skill_install.install(both())
    assert err.value.status == Status.INTERNAL_ERROR and "LOADER.md" in err.value.message
    assert not (isolated_home / ".claude").exists()  # checked before anything is written


def test_skill_install_command(isolated_home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)  # offline and outside any project
    assert v2_cli.main(["skill", "install", "--json"]) == 0
    envelope = json.loads(capsys.readouterr().out)
    assert envelope["ok"] and len(envelope["data"]["installed"]) == len(SKILLS) * 2
    for harness in ("claude", "codex"):
        assert_installed(isolated_home / f".{harness}" / "skills", "kankan-workflow")
    assert v2_cli.main(["skill", "install"]) == 0
    assert capsys.readouterr().out.count("already installed") == len(SKILLS) * 2
    assert v2_cli.main(["skill", "install", "--force"]) == 0
    assert v2_cli.main(["skill", "install", "--unknown"]) == 41


def test_v1_skill_install_unchanged():
    """Version 1's installer still links every folder of ``kankan/skills`` (the existing packaging test installs it
    from a wheel): the version 0.2 skills live in ``kankan/v2/skills`` and never appear there."""
    root = Path(v1_install.__file__).parent / "skills"
    assert sorted(path.name for path in root.iterdir()) == ["kankan-workflow"]
    assert [source.name for source, _ in v1_install.skill_links()][:1] == ["kankan-workflow"]
    assert {source.name for source, _ in v1_install.skill_links()} == {"kankan-workflow"}
