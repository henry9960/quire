"""The one-line install, from a small stand-in for the download. Nothing is fetched or started."""
import os
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
pytestmark = pytest.mark.skipif(not WINDOWS and sys.platform != "darwin", reason="Quire is for Windows and Mac")
START = "Start Quire.cmd" if WINDOWS else "Start Quire.command"


@pytest.fixture
def install(tmp_path):
    def run(version="1", zipped=True):
        with zipfile.ZipFile(tmp_path / "quire.zip", "w") as z:
            for name, text in ({START: "start", "quire_sources.json": "[]", "quire/__init__.py": version} if zipped else {"else.txt": ""}).items():
                z.writestr(f"quire/{name}", text)
        env = {**os.environ, "QUIRE_ZIP": str(tmp_path / "quire.zip"), "QUIRE_DIR": str(tmp_path / "my quire"), "QUIRE_NO_START": "1"}
        script = ROOT / ("install.ps1" if WINDOWS else "install.sh")
        line = ["powershell", "-NoProfile", "-Command", f"Get-Content -Raw -LiteralPath '{script}' | Invoke-Expression"] if WINDOWS else ["/bin/bash"]
        done = subprocess.run(line, input=None if WINDOWS else script.read_text(encoding="utf-8"), env=env, capture_output=True, text=True, timeout=60)
        return done.stdout + done.stderr
    run.to = tmp_path / "my quire"
    return run


def test_it_installs_and_updates(install):
    assert "Quire is in" in install()
    assert (install.to / START).is_file() and (install.to / "quire" / "__init__.py").read_text() == "1"
    (install.to / "quire_sources.json").write_text("mine")
    (install.to / ".env").write_text("mine too")
    assert "Quire is in" in install("2")
    assert (install.to / "quire" / "__init__.py").read_text() == "2"
    assert (install.to / "quire_sources.json").read_text() == "mine" and (install.to / ".env").read_text() == "mine too"


def test_it_leaves_other_folders_alone(install):
    install.to.mkdir()
    (install.to / "essay.txt").write_text("words")
    assert "something else" in install()
    assert [p.name for p in install.to.iterdir()] == ["essay.txt"]
    shutil.rmtree(install.to)
    (install.to / ".git").mkdir(parents=True)
    assert "git copy" in install()


def test_a_bad_download_changes_nothing(install):
    install()
    assert "not complete" in install(zipped=False)
    assert (install.to / "quire" / "__init__.py").read_text() == "1"
