"""Readers that appear as a drive (older Kindles, Kobo), and ordinary folders."""
from __future__ import annotations

import ctypes
import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import sys
import time
import unicodedata
from datetime import datetime, timezone
from errno import EPERM
from pathlib import Path
from typing import NamedTuple

from ..sidecar import ENDINGS, HEAD
from ..util import QuireError, human_size, within
from . import kobo
from .base import (CLIPPINGS, LISTED, PROFILES, SIDECAR_DEPTH, SIDECAR_LIMIT, SUBFOLDER, Device, DeviceFile, Progress, same_book, settle_name,
                   sidecar_names)

SKIP_DIRS = {"system", ".kobo", ".adobe-digital-editions", "system volume information", "$recycle.bin", ".trashes",
             ".fseventsd", "fonts", "audible", "screenshots", ".quire"}
MAC = sys.platform == "darwin"


def _litter(name: str) -> bool:
    """macOS leaves these on every disk it opens that isn't its own kind."""
    return MAC and (name.startswith("._") or name == ".DS_Store")


def _plain_name(name: str) -> str:
    """macOS hands back "é" as an "e" and an accent. Everywhere else in Quire it is one letter."""
    return unicodedata.normalize("NFC", name) if MAC else name


class StorageDevice(Device):
    def __init__(self, root: str | Path, name: str, profile: str, connection: str = "usb"):
        self.root = Path(root)
        self.name, self.profile, self.connection = name, profile, connection
        digest = hashlib.sha256(str(self.root).casefold().encode()).hexdigest()[:12]
        self.id = f"{connection}-{digest}"
        self.can_eject = connection == "usb" and sys.platform in ("win32", "darwin")

    @property
    def books_root(self) -> Path:
        return self.root / "documents" if self.profile == "kindle" else self.root

    def describe(self):
        if MAC and self.connection == "usb":  # macOS says how full a disk is even when it won't let Quire look inside
            try:
                os.scandir(self.root).close()
            except OSError as e:
                raise self._gone(e) from e
        return super().describe()

    def space(self):
        try:
            u = shutil.disk_usage(self.root)
        except OSError as e:
            raise self._gone(e) from e
        return u.free, u.total

    def _here(self) -> bool:
        try:
            return self.root.is_dir()
        except OSError:  # Python raises for a drive that vanished or a share that refuses us
            return False

    def _gone(self, e: OSError) -> QuireError:
        if not self._here() and not (MAC and e.errno == EPERM):  # a disk that macOS keeps shut can look like one that isn't there
            return QuireError(f"{self.name} was disconnected.")
        if MAC and e.errno == EPERM:
            return QuireError(f"macOS isn't letting Quire use {self.name}. In System Settings, open Privacy & Security, then Files and "
                              "Folders, and turn on Removable Volumes for Quire, or for Terminal if you start Quire there.")
        return QuireError(f"{self.name} reported a problem: {e.strerror or e}.")

    def list_books(self):
        out = []

        def refused(e):
            if MAC and e.errno == EPERM:  # an empty list would look like missing books
                raise self._gone(e) from e
        for folder, dirs, files in os.walk(self.books_root, onerror=refused):
            dirs[:] = [d for d in dirs if d.casefold() not in SKIP_DIRS and not d.casefold().endswith(".sdr") and d[:1] != "."]
            for name in files:
                path = Path(folder) / name
                if path.suffix.lower().lstrip(".") not in LISTED or name == CLIPPINGS or name.startswith("."):
                    continue
                try:
                    st = path.stat()
                except OSError:
                    continue
                rel = path.relative_to(self.root).as_posix()
                out.append(DeviceFile(rel, _plain_name(name), _plain_name(rel), st.st_size,
                                      datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        if not self._here():  # pulled out part way: a short list would look like missing books
            raise QuireError(f"{self.name} was disconnected.")
        return out

    def _path(self, file_id: str) -> Path:
        path = self.root / file_id
        if not within(self.root, path) or path.suffix.lower().lstrip(".") not in LISTED:
            raise QuireError("That file isn't a book on this device.")
        if not path.is_file():
            raise QuireError("That file is no longer on the device.")
        return path

    def send(self, source, name, progress: Progress):
        size = source.stat().st_size
        folder = self.books_root / SUBFOLDER
        copies = same_book(name, [(p, p.name) for p in folder.glob("*.*") if not _litter(p.name)])
        name = settle_name(name, copies)
        dest = folder / name
        free = self.space()[0]
        if size + 1_000_000 > free:
            raise QuireError(f"{self.name} doesn't have room: this book needs {human_size(size)} and {human_size(free)} is free.")
        tmp = folder / f".{name}.part"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            copy(source, tmp, size, progress, sync=True)
            if tmp.stat().st_size != size:
                raise QuireError(f"The copy to {self.name} was incomplete, so it was removed. Try again.")
            os.replace(tmp, dest)
            for old, _ in copies:
                if old != dest and old.is_file():
                    old.unlink()
        except OSError as e:
            raise self._gone(e) from e
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def fetch(self, file_id, dest, progress, name=None):
        path = self._path(file_id)
        try:
            copy(path, dest, path.stat().st_size, progress)
        except OSError as e:
            raise self._gone(e) from e

    def delete(self, file_id, name=None):
        path = self._path(file_id)
        try:
            path.unlink()
            sidecar = path.with_suffix(".sdr")
            siblings = [p for p in path.parent.glob("*") if p.stem == path.stem and p.is_file()]
            if self.profile == "kindle" and sidecar.is_dir() and not siblings:
                shutil.rmtree(sidecar, ignore_errors=True)
            if path.parent.name == SUBFOLDER:
                left = list(path.parent.iterdir()) if MAC else []
                try:
                    if all(_litter(p.name) for p in left):
                        for p in left:
                            p.unlink()
                    path.parent.rmdir()
                except OSError:
                    pass
        except OSError as e:
            raise self._gone(e) from e

    def clippings(self):
        path = self.books_root / CLIPPINGS
        try:
            return path.read_bytes() if self.profile == "kindle" and path.is_file() else None
        except OSError as e:
            raise self._gone(e) from e

    def reading(self, file):
        path = self._path(file.id)
        try:
            beside = path.with_suffix(".sdr")
            if self.profile != "kindle" or not beside.is_dir():
                return [], b""
            found = [p.read_bytes() for p in beside.iterdir()
                     if p.name.lower().endswith(ENDINGS) and not _litter(p.name) and p.is_file() and p.stat().st_size < SIDECAR_LIMIT]
            if not found:
                return [], b""
            with open(path, "rb") as f:
                return found, f.read(HEAD)
        except OSError as e:
            raise self._gone(e) from e

    def remembered(self):
        if self.profile != "kobo":
            return None
        try:
            return kobo.remembered(self.root)
        except OSError as e:
            raise self._gone(e) from e

    def sidecars(self, file):
        path = self._path(file.id)
        root, out = path.with_suffix(".sdr"), {}
        try:
            if self.profile != "kindle" or not root.is_dir():
                return {}
            for folder, dirs, names in os.walk(root):
                inside = Path(folder).relative_to(root)
                dirs[:] = [d for d in dirs if len(inside.parts) + 2 <= SIDECAR_DEPTH and within(root, Path(folder, d))]
                for name in names:
                    if not _litter(name) and Path(folder, name).stat().st_size <= SIDECAR_LIMIT:
                        out[_plain_name((inside / name).as_posix())] = Path(folder, name).read_bytes()
        except OSError as e:
            raise self._gone(e) from e
        if not self._here():  # pulled out part way: half the records would look like all of them
            raise QuireError(f"{self.name} was disconnected.")
        return out

    def put_sidecars(self, file, files):
        if self.profile != "kindle":
            return super().put_sidecars(file, files)
        path, names = self._path(file.id), sidecar_names(files)
        root = path.with_suffix(".sdr")
        try:
            for name, parts in names.items():
                dest = root.joinpath(*parts)
                if not within(path.parent, root) or not within(root, dest):
                    raise QuireError("Those reading records would land outside the book's own folder.")
                dest.parent.mkdir(parents=True, exist_ok=True)
                tmp = dest.with_name(f".{dest.name}.part")
                try:
                    with open(tmp, "wb") as f:
                        f.write(files[name])
                        f.flush()
                        os.fsync(f.fileno())
                    os.replace(tmp, dest)
                finally:
                    tmp.unlink(missing_ok=True)
        except OSError as e:
            raise self._gone(e) from e

    def thumbnail(self, name, data):
        folder = self.root / "system" / "thumbnails"
        try:
            if self.profile != "kindle" or not folder.is_dir():
                return False
            path = folder / name
            if path.is_file() and path.stat().st_size == len(data):
                return True
            path.write_bytes(data)
            return True
        except OSError:
            return False

    def eject(self):
        if not self.can_eject:
            return
        if MAC:
            return self._eject_mac()
        letter = str(self.root)[:2]
        import comtypes.client
        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        item = shell.NameSpace(17).ParseName(letter + "\\")
        if item is None:
            raise QuireError(f"{self.name} was already disconnected.")
        item.InvokeVerb("Eject")

    def _eject_mac(self):
        disk = next((m.disk for m in mounts() if m.path == str(self.root)), None)
        if disk is None:
            raise QuireError(f"{self.name} was already disconnected.")
        try:
            got = subprocess.run([DISKUTIL, "eject", disk], capture_output=True, text=True, errors="replace", timeout=60)
        except subprocess.TimeoutExpired:
            raise QuireError(f"{self.name} is taking too long to eject. Close anything open from it and try again.") from None
        if got.returncode and self._here():
            m = re.search(r"dissented by PID \d+ \((.+?)\)", got.stdout + got.stderr)
            who = f"{Path(m.group(1)).name} is" if m else "Another program is"
            raise QuireError(f"{who} still using {self.name}, so it wasn't ejected. Close anything open from it and try again.")


def copy(source: Path, dest: Path, size: int, progress: Progress, sync: bool = False) -> None:
    done = 0
    with open(source, "rb") as src, open(dest, "wb") as out:
        while chunk := src.read(1 << 20):
            out.write(chunk)
            done += len(chunk)
            progress(done / max(1, size))
        out.flush()
        if sync:
            os.fsync(out.fileno())


_plain: set[int] = set()  # serial numbers of drives that aren't readers, so sleeping disks aren't woken again


def identify(root: Path, label: str = "") -> tuple[str, str] | None:
    """(name, profile) when a drive looks like an e-reader."""
    try:
        if (root / ".kobo").is_dir():
            return label if label and label.lower() != "koboereader" else "Kobo", "kobo"
        if (root / "documents").is_dir():
            version = root / "system" / "version.txt"
            # The name is enough. Some Kindles keep their system folder out of sight.
            if label.strip().lower().startswith("kindle") or (version.is_file() and b"Kindle" in version.read_bytes()[:200]) or \
                    (root / "system" / "thumbnails").is_dir():
                return label if label else "Kindle", "kindle"
    except OSError:
        pass
    return None


# -- on a Mac ---------------------------------------------------------------------------
DISKUTIL = "/usr/sbin/diskutil"
IMAGES = False  # whether a disk image counts as a reader. Only the tests have a use for that.
_disks: dict[tuple, dict | float] = {}  # what diskutil said about each disk, or when to ask it again


class Mount(NamedTuple):
    path: str
    disk: str       # the whole disk, such as "disk4"
    session: tuple  # differs each time a disk is plugged in


class _Statfs(ctypes.Structure):
    _fields_ = [("bsize", ctypes.c_uint32), ("iosize", ctypes.c_int32), ("counts", ctypes.c_uint64 * 5), ("fsid", ctypes.c_int32 * 2),
                ("owner", ctypes.c_uint32), ("type", ctypes.c_uint32), ("flags", ctypes.c_uint32), ("subtype", ctypes.c_uint32),
                ("kind", ctypes.c_char * 16), ("path", ctypes.c_char * 1024), ("source", ctypes.c_char * 1024),
                ("more", ctypes.c_uint32 * 8)]


def mounts() -> list[Mount]:
    """The disks under /Volumes, from the system's own list. Nothing is asked of the disks, so none is woken or waited for."""
    libc = ctypes.CDLL(None, use_errno=True)
    # Intel Macs keep an older function under the plain name.
    ask = getattr(libc, "getfsstat$INODE64", None) or libc.getfsstat
    count = ask(None, 0, 2)  # 2: don't wait for any of them
    if count <= 0:
        return []
    table = (_Statfs * (count + 4))()
    out = []
    for m in table[:max(0, ask(table, ctypes.sizeof(table), 2))]:
        path, disk = os.fsdecode(m.path), re.search(r"\b(disk\d+)(s\d+)*\b", os.fsdecode(m.source))
        if path.startswith("/Volumes/") and disk and m.flags & 0x1000:  # on this computer, not on a network
            out.append(Mount(path, disk.group(1), (path, m.source, *m.fsid)))
    return out


def _disk_facts(m: Mount) -> dict | None:
    """What diskutil says about a disk, asked once each time it is plugged in."""
    facts = _disks.get(m.session, 0.0)
    if isinstance(facts, float):
        if time.monotonic() < facts:
            return None
        try:
            got = subprocess.run([DISKUTIL, "info", "-plist", m.path], capture_output=True, timeout=5)
            facts = plistlib.loads(got.stdout)
            if got.returncode or "Error" in facts:
                raise ValueError
        except (OSError, subprocess.SubprocessError, ValueError, plistlib.InvalidFileException):
            facts = time.monotonic() + 15
        _disks[m.session] = facts
    return facts if isinstance(facts, dict) else None


def _shut(root: Path, label: str) -> tuple[str, str] | None:
    """(name, profile) of a reader that macOS doesn't let Quire look into, going by the name of its disk."""
    kind = next((k for k in ("kindle", "kobo") if label.strip().lower().startswith(k)), None)
    if kind:
        try:
            os.scandir(root).close()
        except OSError as e:
            if e.errno == EPERM:
                return label if kind == "kindle" else "Kobo", kind
    return None


def _scan_mac() -> list[StorageDevice]:
    out, here = [], mounts()
    for gone in set(_disks) - {m.session for m in here}:
        del _disks[gone]
    for m in here:
        facts = _disk_facts(m)
        if facts is None and Path(m.path).name.lower().startswith(("kindle", "kobo")):
            facts = {"RemovableMedia": True}  # diskutil didn't answer, but the disk's name does
        if not facts or facts.get("plain") or facts.get("Internal") and not facts.get("RemovableMedia"):
            continue
        if facts.get("BusProtocol") == "Disk Image" and not IMAGES:
            continue
        label = _plain_name(facts.get("VolumeName") or Path(m.path).name)
        found = identify(Path(m.path), label) or _shut(Path(m.path), label)
        if found:
            out.append(StorageDevice(m.path, *found))
        elif not facts.get("RemovableMedia"):
            facts["plain"] = True  # an ordinary hard disk, which would only be woken by looking again
    return out


def scan() -> list[StorageDevice]:
    if MAC:
        return _scan_mac()
    if sys.platform != "win32":
        return []
    k = ctypes.windll.kernel32
    old = ctypes.c_uint()
    # Keep Windows from showing "no disk in drive" boxes for empty card readers.
    k.SetThreadErrorMode(1, ctypes.byref(old))
    out = []
    try:
        mask = k.GetLogicalDrives()
        for i in range(2, 26):
            root = f"{chr(65 + i)}:\\"
            if not mask >> i & 1 or k.GetDriveTypeW(root) not in (2, 3):
                continue
            if root[:2].casefold() == os.environ.get("SystemDrive", "C:").casefold():
                continue
            label = ctypes.create_unicode_buffer(261)
            serial = ctypes.c_uint32()
            if not k.GetVolumeInformationW(root, label, 261, ctypes.byref(serial), None, None, None, 0) or serial.value in _plain:
                continue
            found = identify(Path(root), label.value)
            if found:
                out.append(StorageDevice(root, *found))
            elif serial.value and k.GetDriveTypeW(root) == 3:
                _plain.add(serial.value)
    finally:
        k.SetThreadErrorMode(old.value, None)
    return out


def folder_device(path: str) -> StorageDevice:
    root = Path(path)
    found = identify(root)
    return StorageDevice(root, root.name or str(root), found[1] if found else "folder", "folder")


assert set(PROFILES["kindle"]) <= LISTED
