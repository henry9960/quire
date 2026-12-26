"""Starting on a Mac, as far as it can be tried anywhere. mac_start.py and mac_window.py try the rest on a real one."""
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as Some

import pytest

from quire import __main__ as entry
from quire import mac

ROOT = Path(__file__).resolve().parents[1]
STARTER = ROOT / "Start Quire.command"


def test_the_starter_can_be_opened_in_finder():
    text = STARTER.read_bytes()
    assert text.startswith(b"#!/bin/bash\n") and b"\r" not in text
    if shutil.which("git") and (ROOT / ".git").exists():
        assert subprocess.run(["git", "ls-files", "-s", STARTER.name], cwd=ROOT, capture_output=True, text=True).stdout.startswith("100755")


@pytest.mark.skipif(sys.platform == "win32", reason="needs a Mac's or Linux's shell")
def test_a_mac_without_python_is_told_what_to_install(tmp_path):
    copy = tmp_path / "it's here" / STARTER.name
    copy.parent.mkdir()
    text = STARTER.read_text(encoding="utf-8")
    for place in ("/Library/Frameworks", "/opt/homebrew", "/usr/local"):
        assert place in text
        text = text.replace(place, str(tmp_path / "none"))
    copy.write_text(text, encoding="utf-8")
    p = subprocess.run(["/bin/bash", str(copy)], env={"HOME": str(tmp_path), "PATH": "/usr/bin:/bin"}, stdin=subprocess.DEVNULL, capture_output=True, text=True)
    assert p.returncode == 1 and "needs Python 3.11 or newer" in p.stdout and "python.org" in p.stdout


def test_the_app_starts_this_copy_and_is_written_only_when_it_changes(tmp_path, monkeypatch):
    app, home = tmp_path / "Quire's app", tmp_path / ".quire"
    (app / "quire" / "static").mkdir(parents=True)
    (app / "quire" / "static" / "quire.icns").write_bytes(b"icns")
    monkeypatch.setattr(sys, "base_prefix", str(tmp_path / "none"))
    bundle = mac.make_app(app, home)
    assert bundle == home / "Quire.app"
    files = {p: p.stat().st_mtime_ns for p in bundle.rglob("*") if p.is_file()}
    assert sorted(p.name for p in files) == ["Info.plist", "Quire", "Quire.icns"]
    info = plistlib.loads((bundle / "Contents" / "Info.plist").read_bytes())
    assert info["CFBundleName"] == "Quire" and (bundle / "Contents" / "MacOS" / info["CFBundleExecutable"]).is_file()
    script = (bundle / "Contents" / "MacOS" / "Quire").read_text(encoding="utf-8")
    assert "'\"'\"'s app" in script and "{" not in script.replace("${", "").replace("say() {", "")
    mac.make_app(app, home)
    assert files == {p: p.stat().st_mtime_ns for p in bundle.rglob("*") if p.is_file()}


def box(x, y, w, h):
    return Some(origin=Some(x=x, y=y), size=Some(width=w, height=h))


@pytest.mark.parametrize("whole, free, expected", [
    (box(0, 0, 1920, 1080), box(0, 80, 1920, 970), {"width": 1280, "height": 840, "x": 320, "y": 95}),  # a menu bar of 30, a Dock of 80
    (box(0, 0, 1280, 800), box(60, 0, 1220, 775), {"width": 1220, "height": 775, "x": 60, "y": 25}),    # a small screen with the Dock at the left
])
def test_the_window_fits_between_the_menu_bar_and_the_dock(monkeypatch, whole, free, expected):
    screen = Some(frame=lambda: whole, visibleFrame=lambda: free)
    monkeypatch.setitem(sys.modules, "AppKit", Some(NSScreen=Some(mainScreen=lambda: screen)))
    assert mac.window_place(1280, 840) == expected


def test_websites_are_trusted_when_python_has_no_list_of_its_own(monkeypatch, tmp_path):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setenv("__PYVENV_LAUNCHER__", "x")
    monkeypatch.setattr(mac.ssl, "get_default_verify_paths", lambda: Some(cafile="there", capath=None))
    mac.prepare()
    assert not {"SSL_CERT_FILE", "__PYVENV_LAUNCHER__"} & set(mac.os.environ)
    (tmp_path / "empty").mkdir()
    monkeypatch.setattr(mac.ssl, "get_default_verify_paths", lambda: Some(cafile=None, capath=str(tmp_path / "empty")))
    monkeypatch.setattr(mac, "Path", lambda p: Some(is_file=lambda: True, iterdir=lambda: iter(()), __str__=None) if p == "/etc/ssl/cert.pem" else Path(p))
    mac.prepare()
    assert "SSL_CERT_FILE" in mac.os.environ
    monkeypatch.delenv("SSL_CERT_FILE")


def test_messages_become_an_alert_when_nobody_can_read_them(monkeypatch):
    shown = []
    monkeypatch.setattr(entry, "MAC", True)
    monkeypatch.setattr(entry, "CONSOLE", False)
    monkeypatch.setattr(entry.sys, "platform", "darwin")
    monkeypatch.setattr(mac, "alert", shown.append)
    monkeypatch.setattr(entry, "mac", mac, raising=False)
    entry.alert("Port 80 is in use.")
    assert shown == ["Port 80 is in use."]
