"""Readers that appear as a drive (older Kindles, Kobo), and ordinary folders."""
from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

from ..sidecar import ENDINGS, HEAD
from ..util import QuireError, human_size, within
from .base import (CLIPPINGS, LISTED, PROFILES, SIDECAR_DEPTH, SIDECAR_LIMIT, SUBFOLDER, Device, DeviceFile, Progress, is_screenshot, same_book, settle_name,
                   sidecar_names)

SKIP_DIRS = {"system", ".kobo", ".adobe-digital-editions", "system volume information", "$recycle.bin", ".trashes",
             ".fseventsd", "fonts", "audible", "screenshots", ".quire"}


class StorageDevice(Device):
    def __init__(self, root: str | Path, name: str, profile: str, connection: str = "usb"):
        self.root = Path(root)
        self.name, self.profile, self.connection = name, profile, connection
        digest = hashlib.sha256(str(self.root).casefold().encode()).hexdigest()[:12]
        self.id = f"{connection}-{digest}"
        self.can_eject = connection == "usb" and sys.platform == "win32"

    @property
    def books_root(self) -> Path:
        return self.root / "documents" if self.profile == "kindle" else self.root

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
        if not self._here():
            return QuireError(f"{self.name} was disconnected.")
        return QuireError(f"{self.name} reported a problem: {e.strerror or e}.")

    def list_books(self):
        out = []
        for folder, dirs, files in os.walk(self.books_root):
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
                out.append(DeviceFile(rel, name, rel, st.st_size,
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
        copies = same_book(name, [(p, p.name) for p in folder.glob("*.*")])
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
                try:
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
                     if p.name.lower().endswith(ENDINGS) and p.is_file() and p.stat().st_size < SIDECAR_LIMIT]
            if not found:
                return [], b""
            with open(path, "rb") as f:
                return found, f.read(HEAD)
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
                    if Path(folder, name).stat().st_size <= SIDECAR_LIMIT:
                        out[(inside / name).as_posix()] = Path(folder, name).read_bytes()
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

    def screenshots(self):
        out = []
        for folder in (self.root / "screenshots", self.root) if self.profile == "kindle" else ():
            try:
                for path in folder.iterdir() if folder.is_dir() else ():
                    if is_screenshot(path.name, folder != self.root) and path.is_file():
                        st = path.stat()
                        out.append((path.relative_to(self.root).as_posix(), path.name, st.st_size,
                                    datetime.fromtimestamp(st.st_mtime, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
            except OSError as e:
                raise self._gone(e) from e
        return out

    def fetch_screenshot(self, file_id, dest):
        path = self.root / file_id
        if path.parent not in (self.root, self.root / "screenshots") or not is_screenshot(path.name, path.parent != self.root):
            raise QuireError("That file isn't a screenshot.")
        try:
            copy(path, dest, path.stat().st_size, lambda _: None)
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
        letter = str(self.root)[:2]
        import comtypes.client
        shell = comtypes.client.CreateObject("Shell.Application", dynamic=True)
        item = shell.NameSpace(17).ParseName(letter + "\\")
        if item is None:
            raise QuireError(f"{self.name} was already disconnected.")
        item.InvokeVerb("Eject")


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
        if (root / "documents").is_dir() and (root / "system").is_dir():
            version = root / "system" / "version.txt"
            named = label.strip().lower().startswith("kindle")
            if named or (version.is_file() and b"Kindle" in version.read_bytes()[:200]) or \
                    (root / "system" / "thumbnails").is_dir():
                return label if label else "Kindle", "kindle"
    except OSError:
        pass
    return None


def scan() -> list[StorageDevice]:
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
