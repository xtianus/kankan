import shutil
import subprocess
import sys
import venv
from pathlib import Path
from zipfile import ZipFile

import pytest

from tests.conftest import ROOT

pytestmark = pytest.mark.slow


def test_wheel_installs_and_runs_outside_source_tree(tmp_path, isolated_home, monkeypatch):
    pytest.importorskip("setuptools")
    monkeypatch.delenv("PYTHONPATH", raising=False)
    source = tmp_path / "source"
    shutil.copytree(ROOT / "kankan", source / "kankan", ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT / "deploy", source / "deploy", ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("pyproject.toml", "README.md", "LICENSE", "NOTICE"):
        shutil.copyfile(ROOT / name, source / name)
    dist = tmp_path / "dist"
    build = subprocess.run([sys.executable, "-m", "pip", "wheel", str(source), "-w", str(dist), "--no-deps",
                            "--no-build-isolation", "-q"], capture_output=True, text=True, cwd=tmp_path)
    assert build.returncode == 0, build.stderr
    wheel = next(dist.glob("kankan-*.whl"))
    with ZipFile(wheel) as archive:
        names = archive.namelist()
        skills = ("kankan-workflow", "kankan-analysis", "kankan-implementation", "kankan-review",
                  "kankan-integration", "kankan-teamreview", "kankan-partners")
        for skill in skills:
            assert f"kankan/skills/{skill}/SKILL.md" in names and f"kankan/skills/{skill}/LOADER.md" in names
        for resource in ("adapters_default.json", "hooks/pre-push", "scripts/teamreview-run.sh",
                         "scripts/teamreview-keep.sh", "systemd/kankan-up@.service"):
            assert f"kankan/{resource}" in names
        assert not any(name.startswith("kankan/v2/") for name in names)
        # release-install F§7 test 17: releasing stays in the repository
        assert not any("deploy" in name or "kkghrelease" in name or "ghrelease" in name for name in names)
    env_dir = tmp_path / "venv"
    venv.create(env_dir, with_pip=True)
    python = env_dir / "bin" / "python"
    install = subprocess.run([str(python), "-m", "pip", "install", "-q", "--no-index", "--no-deps", str(wheel)],
                             capture_output=True, text=True, cwd=tmp_path)
    assert install.returncode == 0, install.stderr
    kankan = env_dir / "bin" / "kankan"
    assert not (env_dir / "bin" / "kkghrelease").exists()
    version_out = subprocess.run([str(kankan), "--version"], capture_output=True, text=True, cwd=tmp_path)
    assert version_out.returncode == 0, version_out.stderr
    version = (ROOT / "kankan" / "VERSION").read_text().strip()
    assert version_out.stdout == f"kankan {version}\n"
    metadata = subprocess.check_output([str(python), "-c", "from importlib.metadata import version; "
                                        "print(version('kankan'))"], text=True, cwd=tmp_path)
    assert metadata.strip() == version
    help_out = subprocess.run([str(kankan), "--help"], capture_output=True, text=True, cwd=tmp_path)
    assert help_out.returncode == 0 and "init" in help_out.stdout and "supervisor" not in help_out.stdout
    screen = ROOT / "tests" / "fixtures" / "screens" / "ready__codex_ready.txt"
    check = subprocess.run([str(kankan), "adapter", "check", str(screen), "--harness", "codex", "--json"], capture_output=True, text=True,
                           cwd=tmp_path)
    assert check.returncode == 0 and '"state": "ready"' in check.stdout
    package = Path(subprocess.check_output([str(python), "-I", "-c",
        "import pathlib, kankan; print(pathlib.Path(kankan.__file__).parent)"], text=True, cwd=tmp_path).strip())
    assert package.is_relative_to(env_dir)
    prompt = tmp_path / "prompt"
    prompt.write_text("review this change")
    output = subprocess.check_output(["bash", str(package / "scripts/teamreview-run.sh"), str(prompt), "--", "cat"],
                                     text=True, cwd=tmp_path)
    assert output == prompt.read_text()
    (tmp_path / "prompt.md").write_text("review it again")
    output = subprocess.check_output(["bash", str(package / "scripts/teamreview-keep.sh"), str(tmp_path),
                                      "output.log", "--", "cat"], text=True, cwd=tmp_path)
    assert output == "review it again"
    install = subprocess.run([str(kankan), "skill", "install", "--json"], capture_output=True, text=True, cwd=tmp_path)
    assert install.returncode == 0, install.stderr
    for harness in ("claude", "codex"):
        for skill in skills:
            folder = isolated_home / f".{harness}" / "skills" / skill
            assert folder.is_dir() and not folder.is_symlink()
            loader = folder / "SKILL.md"
            assert loader.is_symlink() and loader.resolve() == package / "skills" / skill / "LOADER.md"
            assert f"kankan skill show {skill}" in loader.read_text()
