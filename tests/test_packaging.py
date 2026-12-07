import shutil
import subprocess
import sys
import venv
from pathlib import Path
from zipfile import ZipFile

import pytest

from tests.conftest import ROOT

pytestmark = pytest.mark.slow


def test_wheel_installs_and_runs_outside_source_tree(tmp_path, isolated_home):
    pytest.importorskip("setuptools")
    source = tmp_path / "source"
    shutil.copytree(ROOT / "kankan", source / "kankan", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, source / name)
    another = source / "kankan" / "skills" / "kankan-another"
    reference = another / "references" / "guide.md"
    reference.parent.mkdir(parents=True)
    reference.write_text("Example skill reference.\n")
    (another / "SKILL.md").write_text("---\nname: kankan-another\ndescription: Example bundled skill.\n---\n")
    dist = tmp_path / "dist"
    build = subprocess.run([sys.executable, "-m", "pip", "wheel", str(source), "-w", str(dist), "--no-deps",
                            "--no-build-isolation", "-q"], capture_output=True, text=True, cwd=tmp_path)
    assert build.returncode == 0, build.stderr
    wheel = next(dist.glob("kankan-*.whl"))
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        assert "kankan/skill/SKILL.md" not in names
        for skill in ("kankan-workflow", "kankan-analysis", "kankan-implementation", "kankan-review",
                      "kankan-integration", "kankan-teamreview"):  # the version 0.2 skills, hidden until the swap
            assert f"kankan/v2/skills/{skill}/SKILL.md" in names and f"kankan/v2/skills/{skill}/LOADER.md" in names
    env_dir = tmp_path / "venv"
    venv.create(env_dir, with_pip=True)
    python = env_dir / "bin" / "python"
    install = subprocess.run([str(python), "-m", "pip", "install", "-q", "--no-index", "--no-deps", str(wheel)],
                             capture_output=True, text=True, cwd=tmp_path)
    assert install.returncode == 0, install.stderr
    kankan = env_dir / "bin" / "kankan"
    version_out = subprocess.run([str(kankan), "--version"], capture_output=True, text=True, cwd=tmp_path)
    assert version_out.returncode == 0, version_out.stderr
    version = (ROOT / "kankan" / "VERSION").read_text().strip()
    assert version_out.stdout == f"kankan {version}\n"
    metadata = subprocess.check_output([str(python), "-c", "from importlib.metadata import version; "
                                        "print(version('kankan'))"], text=True, cwd=tmp_path)
    assert metadata.strip() == version
    help_out = subprocess.run([str(kankan), "--help"], capture_output=True, text=True, cwd=tmp_path)
    assert help_out.returncode == 0 and "init" in help_out.stdout and "supervisor" not in help_out.stdout
    v2_out = subprocess.run([str(kankan), "v2", "--version"], capture_output=True, text=True, cwd=tmp_path)  # hidden, until the swap
    assert v2_out.returncode == 0, v2_out.stderr
    assert v2_out.stdout == f"kankan {version}\n"
    screen = ROOT / "tests" / "fixtures" / "screens" / "ready__codex_ready.txt"
    check = subprocess.run([str(kankan), "adapter", "check", str(screen), "--json"], capture_output=True, text=True,
                           cwd=tmp_path)
    assert check.returncode == 0 and '"state": "ready"' in check.stdout
    files = subprocess.run([str(python), "-c", "import kankan, pathlib; p = pathlib.Path(kankan.__file__).parent; "
                            "print(all((p / f).exists() for f in ['adapters_default.json', 'v2/adapters_default.json', "
                            "'skills/kankan-workflow/SKILL.md', 'v2/skills/kankan-review/LOADER.md', 'hooks/pre-push', "
                            "'systemd/kankan-up@.service']))"], capture_output=True, text=True,
                           cwd=tmp_path)
    assert files.stdout.strip() == "True"
    skills = subprocess.run([str(kankan), "skill", "install", "--json"], capture_output=True, text=True, cwd=tmp_path)
    assert skills.returncode == 0, skills.stderr
    for agent_type in ("claude", "codex"):
        skills_dir = isolated_home / f".{agent_type}" / "skills"
        for name in ("kankan-workflow", "kankan-another"):
            link = skills_dir / name
            assert link.is_symlink() and (link / "SKILL.md").is_file()
            assert link.resolve().is_relative_to(env_dir)
        assert (skills_dir / another.name / "references" / reference.name).read_text() == reference.read_text()
    # the hidden version 0.2 command from the wheel: the skill the loader asks for, then the installation over version 1's
    show = subprocess.run([str(kankan), "v2", "skill", "show", "kankan-review"], capture_output=True, text=True, cwd=tmp_path)
    assert show.returncode == 0, show.stderr
    assert show.stdout.startswith("<!-- kankan skill kankan-review: default -->\n---\nname: kankan-review\n")
    skills_v2 = subprocess.run([str(kankan), "v2", "skill", "install", "--json"], capture_output=True, text=True, cwd=tmp_path)
    assert skills_v2.returncode == 0, skills_v2.stderr
    v1_package_skill = Path(subprocess.check_output([str(python), "-c", "import kankan, pathlib; print(pathlib.Path("
                                                     "kankan.__file__).parent / 'skills' / 'kankan-workflow' / 'SKILL.md')"],
                                                    text=True, cwd=tmp_path).strip())
    assert v1_package_skill.read_text().startswith("---\nname: kankan-workflow\n")  # not written through version 1's link
    for agent_type in ("claude", "codex"):
        skills_dir = isolated_home / f".{agent_type}" / "skills"
        for name in ("kankan-workflow", "kankan-review", "kankan-teamreview"):
            assert (skills_dir / name).is_dir() and not (skills_dir / name).is_symlink()
            loader = skills_dir / name / "SKILL.md"
            assert loader.is_symlink() and loader.resolve().is_relative_to(env_dir)
            assert f"kankan skill show {name}" in loader.read_text()
        assert (skills_dir / "kankan-another").is_symlink()  # a skill version 0.2 does not own
