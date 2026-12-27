"""Readers that a Mac shows as a disk. The disk is a real one, made from a disk image, so these need a Mac; a few don't."""
import os
import plistlib
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

import pytest

from quire.devices import storage
from quire.devices.manager import DeviceManager
from quire.devices.storage import StorageDevice
from quire.util import QuireError

mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac")
NAME = "Zoë é - Ünï [q12345678].azw3"


def quiet(_):
    pass


def run(*args):
    return subprocess.run(args, capture_output=True, timeout=60)


@pytest.fixture
def disk(tmp_path, monkeypatch):
    """A small FAT32 disk laid out like a Kindle's."""
    image = tmp_path / "kindle.dmg"
    made = run("hdiutil", "create", "-size", "64m", "-fs", "MS-DOS FAT32", "-volname", "Kindle", str(image))
    assert made.returncode == 0, made.stderr
    got = plistlib.loads(run("hdiutil", "attach", "-plist", "-nobrowse", str(image)).stdout)["system-entities"]
    root = next(e["mount-point"] for e in got if e.get("mount-point"))
    for folder in ("documents", "system/thumbnails"):
        Path(root, folder).mkdir(parents=True)
    monkeypatch.setattr(storage, "IMAGES", True)
    yield Path(root)
    run("hdiutil", "detach", "-force", got[0]["dev-entry"])


def ours():
    return [d for d in storage.scan() if "kindle" in d.name.lower()]


@mac
def test_a_kindle_disk_is_found_filled_read_and_ejected(disk, tmp_path):
    (d,) = ours()
    assert (d.name.lower(), d.profile, d.connection, d.can_eject) == ("kindle", "kindle", "usb", True) and d.root == disk
    free, total = d.space()
    assert 0 < free <= total < 70_000_000

    src = tmp_path / "b.azw3"
    src.write_bytes(os.urandom(3_000_000))
    run("xattr", "-w", "com.apple.quarantine", "0081;00000000;Safari;", str(src))  # as on anything downloaded
    d.send(src, NAME, quiet)
    d.send(src, "Another title [q12345678].azw3", quiet)
    (b,) = d.list_books()
    assert b.name == NAME and b.path == f"documents/Quire/{NAME}" and b.size == 3_000_000
    assert unicodedata.normalize("NFC", b.id) != b.id  # this disk does hand accents back apart
    d.fetch(b.id, tmp_path / "back", quiet, b.name)
    assert (tmp_path / "back").read_bytes() == src.read_bytes()
    assert d.thumbnail("thumbnail_x.jpg", b"j")

    records = {"é.azw3f": b"place", "deep/x.bin": b"1"}
    d.put_sidecars(b, records)
    beside = next(p for p in (disk / "documents" / "Quire").iterdir() if p.suffix == ".sdr")
    litter = [p for p in disk.rglob("*") if storage._litter(p.name)]
    assert litter == []  # Quire made none
    for p in (beside / "._é.azw3f", beside / ".DS_Store", beside.parent / f"._{NAME}", beside.parent / ".DS_Store"):
        p.write_bytes(b"\0\5\x16\7")  # Finder did
    assert d.sidecars(b) == records and d.reading(b)[0] == [b"place"] and len(d.list_books()) == 1
    d.send(src, "Another title [q12345678].azw3", quiet)
    assert [x.name for x in d.list_books()] == [NAME]
    d.delete(b.id)
    assert d.list_books() == [] and not (disk / "documents" / "Quire").exists()

    (disk / "documents" / "My Clippings.txt").write_bytes(b"clip")
    assert d.clippings() == b"clip"
    with subprocess.Popen(["tail", "-f", str(disk / "documents" / "My Clippings.txt")], stdout=subprocess.PIPE) as reader:
        reader.stdout.read(4)
        try:
            with pytest.raises(QuireError, match="tail is still using"):
                d.eject()
        finally:
            reader.kill()
    assert ours()
    d.eject()
    assert not disk.exists() and ours() == [] and not any(m.path == str(disk) for m in storage.mounts())
    for ask in (d.space, d.list_books, d.eject, lambda: d.send(src, NAME, quiet)):
        with pytest.raises(QuireError, match="disconnected"):
            ask()


@mac
def test_a_disk_image_is_not_a_reader(disk, monkeypatch):
    assert ours()
    monkeypatch.setattr(storage, "IMAGES", False)
    assert ours() == []


@mac
def test_a_kindle_disk_through_the_manager(disk):
    m = DeviceManager(interval=0.1, drives=True)
    try:
        m.rescan()
        (d,) = [d for d in m.list() if d["name"].lower() == "kindle"]
        assert d["can_eject"] and not d.get("problem")
        m.call(d["id"], lambda x: x.eject())
        m.rescan()
        assert not [d for d in m.list() if d["name"].lower() == "kindle"]
    finally:
        m.close()


@mac
def test_looking_for_disks_is_quick():
    storage.scan()
    began = time.monotonic()
    storage.scan()
    assert time.monotonic() - began < 0.5
    assert not any(m.path == "/" for m in storage.mounts())


# -- on any system ------------------------------------------------------------------------
@pytest.fixture
def table(tmp_path, monkeypatch):
    """Pretends to be a Mac with these disks. {folder: what diskutil says}"""
    facts, asked = {}, []
    monkeypatch.setattr(storage, "MAC", True)
    monkeypatch.setattr(storage, "_disks", {})
    monkeypatch.setattr(storage, "mounts", lambda: [storage.Mount(str(p), "disk9", (str(p),)) for p in facts])

    def run(args, **_):
        asked.append(args[-1])
        said = next(v for p, v in facts.items() if str(p) == args[-1])
        if isinstance(said, Exception):
            raise said
        return subprocess.CompletedProcess(args, 0, plistlib.dumps(said))
    monkeypatch.setattr(storage.subprocess, "run", run)
    return facts, asked


def reader(root, *folders):
    for f in folders or ("documents", "system/thumbnails"):
        (root / f).mkdir(parents=True)
    return root


def test_which_disks_count_as_readers(table, tmp_path, monkeypatch):
    facts, asked = table
    usb = {"Internal": False, "RemovableMedia": True, "BusProtocol": "USB"}
    facts[reader(tmp_path / "Kindle 1")] = usb | {"VolumeName": "Kindle"}
    facts[reader(tmp_path / "KOBOeReader", ".kobo")] = usb | {"VolumeName": "KOBOeReader"}
    facts[reader(tmp_path / "Image")] = usb | {"BusProtocol": "Disk Image"}
    facts[reader(tmp_path / "Inside")] = {"Internal": True, "RemovableMedia": False}
    facts[reader(tmp_path / "Slow")] = subprocess.TimeoutExpired("diskutil", 5)
    facts[reader(tmp_path / "Backups", "Backups.backupdb")] = usb | {"RemovableMedia": False}
    assert sorted((d.name, d.profile) for d in storage.scan()) == [("Kindle", "kindle"), ("Kobo", "kobo")]
    assert len(asked) == 6
    looked = []
    real = storage.identify
    monkeypatch.setattr(storage, "identify", lambda root, label="": looked.append(root.name) or real(root, label))
    assert len(storage.scan()) == 2 and len(asked) == 6  # each disk is asked about once
    assert sorted(looked) == ["KOBOeReader", "Kindle 1"]  # and a hard disk isn't woken again


def test_a_kindle_is_known_by_the_name_of_its_disk(table, tmp_path):
    facts, _ = table
    usb = {"Internal": False, "RemovableMedia": True, "BusProtocol": "USB"}
    facts[reader(tmp_path / "Kindle", "documents")] = usb | {"VolumeName": "Kindle"}  # its system folder doesn't show
    facts[reader(tmp_path / "Kindle 1", "documents")] = subprocess.TimeoutExpired("diskutil", 5)
    facts[reader(tmp_path / "Papers", "documents")] = usb | {"VolumeName": "Papers"}
    assert sorted((d.name, d.root.name) for d in storage.scan()) == [("Kindle", "Kindle"), ("Kindle 1", "Kindle 1")]


@pytest.mark.parametrize("hidden", [False, True])
def test_a_reader_macos_keeps_shut_is_shown_with_the_reason(table, tmp_path, monkeypatch, hidden):
    """macOS may refuse to list the disk, or may also say that nothing is on it."""
    facts, _ = table
    root = reader(tmp_path / "Kindle", *["x"] * hidden)
    facts[root] = {"Internal": False, "RemovableMedia": True, "BusProtocol": "USB", "VolumeName": "Kindle"}
    real, shut = os.scandir, [True]

    def look(path="."):
        if shut and str(path).startswith(str(root)):
            raise PermissionError(1, "Operation not permitted")
        return real(path)
    monkeypatch.setattr(os, "scandir", look)
    m = DeviceManager(interval=60, mtp=False, drives=True)
    try:
        m.rescan()
        (d,) = m.list()
        assert d["name"] == "Kindle" and "Removable Volumes" in d["problem"]
        shut.clear()  # the person turned it on
        if hidden:
            (root / "documents").mkdir()
        m.rescan()
        assert not m.list()[0].get("problem") and m.list()[0]["id"] == d["id"]
    finally:
        m.close()


def test_what_macos_leaves_behind_is_never_a_book_or_a_record(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "MAC", True)
    root = reader(tmp_path / "kindle")
    d = StorageDevice(root, "Kindle", "kindle")
    src = tmp_path / "b"
    src.write_bytes(b"book")
    home = root / "documents" / "Quire"
    home.mkdir()
    (home / "._Old - A [q12345678].azw3").write_bytes(b"litter")
    d.send(src, unicodedata.normalize("NFD", "Zoë - A [q12345678].azw3"), quiet)
    (b,) = d.list_books()
    assert b.name == "Zoë - A [q12345678].azw3"
    assert d._path(b.id).read_bytes() == b"book"
    beside = d._path(b.id).with_suffix(".sdr")
    beside.mkdir()
    for name in ("x.azw3f", "._x.azw3f", ".DS_Store"):
        (beside / name).write_bytes(b"1")
    assert d.sidecars(b) == {"x.azw3f": b"1"} and len(d.reading(b)[0]) == 1
    (home / ".DS_Store").write_bytes(b"1")
    d.delete(b.id)
    assert not home.exists()


def test_a_disk_macos_will_not_open_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "MAC", True)
    d = StorageDevice(reader(tmp_path / "kindle"), "Kindle", "kindle")

    def refuse(_):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(os, "scandir", refuse)
    with pytest.raises(QuireError, match="Removable Volumes"):
        d.list_books()


@pytest.mark.parametrize("said, problem", [
    (b"Volume failed to eject: dissented by PID 5 (/Applications/Preview.app/Contents/MacOS/Preview)", "Preview is still using Kindle"),
    (b"nothing useful", "Another program is still using Kindle")])
def test_a_refusal_to_eject_in_plain_words(tmp_path, monkeypatch, said, problem):
    monkeypatch.setattr(storage, "MAC", True)
    root = reader(tmp_path / "kindle")
    d = StorageDevice(root, "Kindle", "kindle")
    d.can_eject = True
    monkeypatch.setattr(storage, "mounts", lambda: [storage.Mount(str(root), "disk9", ())])
    monkeypatch.setattr(storage.subprocess, "run", lambda args, **_: subprocess.CompletedProcess(args, 1, said.decode(), ""))
    with pytest.raises(QuireError, match=problem):
        d.eject()
    monkeypatch.setattr(storage, "mounts", lambda: [])
    with pytest.raises(QuireError, match="already disconnected"):
        d.eject()
