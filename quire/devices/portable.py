"""What every newer Kindle needs, whichever way the computer talks MTP to it.

mtp.py does the talking on Windows and mtp_usb.py on a Mac. Both fill in the handful of methods marked "each system".
"""
from __future__ import annotations

import hashlib
import io
import logging
import time
from typing import NamedTuple

from ..jobs import Cancelled
from ..mobi_read import as_document
from ..sidecar import ENDINGS, HEAD
from ..util import QuireError, human_size
from .base import (CLIPPINGS, LISTED, SIDECAR_DEPTH, SIDECAR_LIMIT, SUBFOLDER, Device, DeviceFile, NotReady, Progress, same_book,
                   settle_name, sidecar_names)

MAX_DEPTH = 8
SETTLE = 6.0  # seconds to wait for a device to report the size of what it just received
log = logging.getLogger("quire")


def explain(kind: str, name: str, code: str = "") -> QuireError:
    if kind == "stale":
        return QuireError(f"{name}'s files changed since they were listed. Open {name} again and retry.")
    if kind == "gone":
        return QuireError(f"{name} was disconnected or stopped responding. Unplug it, plug it back in and unlock it.")
    if kind == "busy":
        return QuireError(f"{name} is busy or refused access. Close other programs using it, unlock it and try again.")
    if kind == "full":
        return QuireError(f"{name} is full.")
    return QuireError(f"{name} reported a problem ({code}). Unplug it, plug it back in and try again.")


def device_id(key: str) -> str:
    return "mtp-" + hashlib.sha256(key.casefold().encode()).hexdigest()[:12]


def unstoppable(progress: Progress) -> Progress:
    def report(fraction):
        try:
            progress(fraction)
        except Cancelled:
            pass
    return report


class Entry(NamedTuple):
    id: str
    name: str
    folder: bool
    size: int | None
    parent: str


class PortableKindle(Device):
    profile = "kindle"
    connection = "mtp"
    Failure: type[Exception]  # what this system raises when the device or the connection fails

    def __init__(self, key: str, name: str, identity: str = ""):
        self.key, self.name, self.id = key, name, device_id(identity or key)
        # What each object is. Ids last as long as the session, so only new objects need asking about.
        self._seen: dict[str, Entry] = {}
        self._newer: bool | None = None  # not known yet

    # -- each system ------------------------------------------------------------
    def close(self) -> None:
        raise NotImplementedError

    def _ids(self, parent: str) -> list[str]:
        raise NotImplementedError

    def _ask(self, object_id: str, parent: str) -> Entry | None:
        """What an object is right now; None if it has gone."""
        raise NotImplementedError

    def _still_there(self) -> None:
        """Raises Failure if it's the device that failed, and not just one object on it."""
        raise NotImplementedError

    def _stores(self) -> list[tuple[str, int | None, int]]:
        """(id, free, total) of each storage it shows."""
        raise NotImplementedError

    def _new_folder(self, parent: str, name: str) -> str | None:
        raise NotImplementedError

    def _upload(self, parent: str, name: str, f, size: int, progress: Progress) -> None:
        raise NotImplementedError

    def _read(self, object_id: str, size: int | None, sink, progress: Progress, only: int | None = None) -> None:
        """Copy an object into `sink`, or just the first `only` bytes of it."""
        raise NotImplementedError

    def _remove(self, object_id: str) -> None:
        raise NotImplementedError

    def _explain(self, e: Exception) -> QuireError:
        raise NotImplementedError

    # -- walking ------------------------------------------------------------------
    def _children(self, parent: str, strict: bool = True) -> list[Entry]:
        """Everything directly inside `parent`.

        One object the device can't describe is skipped when not strict, but never a device that has gone.
        """
        out = []
        for object_id in self._ids(parent):
            entry = self._seen.get(object_id)
            if entry is None or entry.parent != parent:
                try:
                    entry = self._ask(object_id, parent)
                except self.Failure:
                    if strict:
                        raise
                    self._still_there()
                    log.info("skipped an object the Kindle couldn't describe")
                    continue
                if entry is None:
                    continue
                if entry.name:
                    self._seen[object_id] = entry
            out.append(entry)
        return out

    def _storage(self) -> tuple[str, int | None, int]:
        for attempt in range(2):
            try:
                stores = self._stores()
                if stores:
                    return max(stores, key=lambda s: s[2])
                self._seen.clear()
                raise NotReady(f"{self.name} isn't showing its storage. Unlock the Kindle, then try again.")
            except self.Failure as e:
                if attempt:
                    raise self._explain(e) from e
                time.sleep(0.5)
        raise AssertionError

    def _find(self, parent: str, name: str, folder: bool) -> Entry | None:
        return next((e for e in self._children(parent) if e.folder == folder and e.name.casefold() == name.casefold()), None)

    def _documents(self) -> str:
        found = self._find(self._storage()[0], "documents", True)
        if not found:
            raise NotReady(f"{self.name} has no documents folder. Unlock the Kindle, then try again.")
        return found.id

    def _folder(self, parent: str, name: str) -> str:
        found = self._find(parent, name, True)
        if found:
            return found.id
        made = self._new_folder(parent, name)
        if made:
            return made
        found = self._find(parent, name, True)
        if not found:
            raise QuireError(f"{self.name} didn't create the {name} folder.")
        return found.id

    # -- Device ---------------------------------------------------------------------
    def space(self):
        return self._storage()[1:]

    def list_books(self):
        out: list[DeviceFile] = []
        self._seen.clear()

        def walk(parent, path, depth):
            for e in self._children(parent, strict=False):
                if e.folder:
                    if e.name and depth < MAX_DEPTH and not e.name.lower().endswith(".sdr") and e.name[:1] != ".":
                        walk(e.id, f"{path}/{e.name}", depth + 1)
                elif self._is_book(e):
                    out.append(DeviceFile(e.id, e.name, f"{path}/{e.name}", e.size or 0))
        try:
            walk(self._documents(), "documents", 0)
        except self.Failure as e:
            raise self._explain(e) from e
        return out

    @staticmethod
    def _is_book(e: Entry) -> bool:
        return not e.folder and e.name.rpartition(".")[2].lower() in LISTED and e.name != CLIPPINGS and e.name[:1] != "."

    def _known(self, file_id: str, name: str | None) -> Entry:
        """Only objects that a listing showed as books may be read or deleted, and only under the name it showed."""
        if file_id not in self._seen:
            self.list_books()
        e = self._seen.get(file_id)
        if e is None or not self._is_book(e):
            raise QuireError("That file is no longer on the device.")
        try:
            now = self._ask(file_id, e.parent)
        except self.Failure as x:
            raise self._explain(x) from x
        if now is None or now.name != e.name or (name is not None and now.name != name):
            self._seen.clear()
            raise QuireError("The list was out of date, so nothing was changed. Look at the updated list and try again.")
        return now

    def send(self, source, name, progress: Progress):
        size = source.stat().st_size
        replaced = False
        try:
            free = self.space()[0]
            if free is not None and size + 1_000_000 > free:
                raise QuireError(f"{self.name} doesn't have room: this book needs {human_size(size)} and {human_size(free)} is free.")
            parent = self._folder(self._documents(), SUBFOLDER)
            files = [(e.id, e.name) for e in self._children(parent) if not e.folder]
            copies = same_book(name, files) or [(i, n) for i, n in files if n.casefold() == name.casefold()]
            name = settle_name(name, copies)
            with self._opened(source, name) as f:
                for old, n in copies:
                    if n == name:  # the Kindle has no way to swap a file in one step
                        self._delete(old)
                        replaced = True
                # From here on stopping would leave the Kindle without the book, so the copy is finished first.
                self._upload(parent, name, f, size, unstoppable(progress) if replaced else progress)
            self._confirm(parent, name, size)
            for old, n in copies:
                if n != name:
                    self._delete(old)
        except self.Failure as e:
            raise self._after_replacing(self._explain(e), replaced) from e
        except QuireError as e:
            raise self._after_replacing(e, replaced) from e

    def _opened(self, source, name: str):
        """The file to copy. Where covers can't be stored, a Kindle book goes as a document, which shows the cover inside it."""
        if name.rpartition(".")[2].lower() in ("azw3", "azw", "mobi", "prc") and not self._covers():
            return io.BytesIO(as_document(source.read_bytes()))
        return open(source, "rb")

    @property
    def takes(self):
        if self._newer is None:
            try:
                self._newer = self._covers() is None  # the models that hide it are the ones an AZW3 can stop on
            except self.Failure as e:
                raise self._explain(e) from e
        return "newer kindle" if self._newer else "kindle"

    def _covers(self) -> Entry | None:
        """The folder for the covers in the Kindle's library. Models from 2024 on hide it."""
        system = self._find(self._storage()[0], "system", True)
        return self._find(system.id, "thumbnails", True) if system else None

    @staticmethod
    def _after_replacing(e: QuireError, replaced: bool) -> QuireError:
        return QuireError(f"{e} The older copy on the Kindle had already been removed.") if replaced else e

    def _confirm(self, parent: str, name: str, size: int) -> None:
        """Check the new file arrived whole. Some devices take a moment to report its size, or never do."""
        end, made = time.monotonic() + SETTLE, []
        while True:
            made = [e for e in self._children(parent) if not e.folder and e.name.casefold() == name.casefold()]
            if any(e.size is None or e.size == size for e in made):
                return
            if time.monotonic() > end:
                break
            for e in made:
                self._seen.pop(e.id, None)
            time.sleep(0.4)
        for e in made:
            self._delete(e.id)
        raise QuireError(f"The copy to {self.name} was incomplete, so it was removed. Try again.")

    def _delete(self, object_id: str) -> None:
        self._remove(object_id)
        self._seen.pop(object_id, None)

    def fetch(self, file_id, dest, progress, name=None):
        e = self._known(file_id, name)
        try:
            with open(dest, "wb") as out:
                self._read(file_id, e.size, out, progress)
        except self.Failure as x:
            raise self._explain(x) from x

    def delete(self, file_id, name=None):
        e = self._known(file_id, name)
        try:
            self._delete(file_id)
        except self.Failure as x:
            raise self._explain(x) from x
        try:  # the reading position and notes kept beside it; the book itself is already gone
            stem = e.name.rpartition(".")[0]
            beside = self._children(e.parent)
            if not any(not o.folder and o.name.rpartition(".")[0] == stem for o in beside):
                for o in beside:
                    if o.folder and o.name == stem + ".sdr":
                        self._delete_tree(o.id, 0)
        except (self.Failure, QuireError):
            log.info("a book's sidecar folder couldn't be removed")

    def _delete_tree(self, folder: str, depth: int) -> None:
        for e in self._children(folder):
            if e.folder and depth < 4:
                self._delete_tree(e.id, depth + 1)
            else:
                self._delete(e.id)
        self._delete(folder)

    def _fresh(self, e: Entry) -> Entry | None:
        """Ask again: the Kindle rewrites these files as the person reads, so the size it gave before may be old."""
        self._seen.pop(e.id, None)
        return self._ask(e.id, e.parent)

    def _bytes(self, object_id: str, size: int | None, only: int | None = None) -> bytes:
        out = io.BytesIO()
        self._read(object_id, size, out, lambda _: None, only)
        return out.getvalue()

    def clippings(self):
        try:
            found = self._find(self._documents(), CLIPPINGS, False)
            if not found:
                return None
            now = self._fresh(found)
            return self._bytes(found.id, now.size if now else None)
        except self.Failure as e:
            raise self._explain(e) from e

    def reading(self, file):
        try:
            e = self._seen.get(file.id)
            stem = file.name.rpartition(".")[0]
            beside = self._find(e.parent, stem + ".sdr", True) if e else None
            found = []
            for o in self._children(beside.id, strict=False) if beside else []:
                if o.folder or not o.name.lower().endswith(ENDINGS):
                    continue
                now = self._fresh(o)
                if now is not None and (now.size or 0) <= SIDECAR_LIMIT:
                    found.append(self._bytes(o.id, now.size))
            if not found:
                return [], b""
            return found, self._bytes(file.id, None, HEAD)
        except self.Failure as e:
            raise self._explain(e) from e

    def sidecars(self, file):
        out = {}

        def walk(folder, before, depth):
            for o in self._children(folder, strict=False):
                if o.folder:
                    if o.name and depth < SIDECAR_DEPTH:
                        walk(o.id, f"{before}{o.name}/", depth + 1)
                    continue
                now = self._fresh(o)
                if now is not None and o.name and (now.size or 0) <= SIDECAR_LIMIT:
                    out[before + o.name] = self._bytes(o.id, now.size)
        e = self._known(file.id, file.name)
        try:
            beside = self._find(e.parent, e.name.rpartition(".")[0] + ".sdr", True)
            if beside:
                walk(beside.id, "", 1)
        except self.Failure as x:
            raise self._explain(x) from x
        return out

    def put_sidecars(self, file, files):
        names, e = sidecar_names(files), self._known(file.id, file.name)
        try:
            root = self._folder(e.parent, e.name.rpartition(".")[0] + ".sdr") if names else ""
            for name, (*folders, last) in names.items():
                parent = root
                for f in folders:
                    parent = self._folder(parent, f)
                old = self._find(parent, last, False)
                if old:  # the Kindle has no way to swap a file in one step
                    self._delete(old.id)
                self._upload(parent, last, io.BytesIO(files[name]), len(files[name]), lambda _: None)
                self._confirm(parent, last, len(files[name]))
        except self.Failure as x:
            raise self._explain(x) from x

    def thumbnail(self, name, data):
        try:
            thumbs = self._covers()
            if not thumbs:
                return False
            old = self._find(thumbs.id, name, False)
            if old:
                if old.size == len(data):
                    return True
                self._delete(old.id)
            self._upload(thumbs.id, name, io.BytesIO(data), len(data), lambda _: None)
            return True
        except (self.Failure, QuireError):
            return False


class Scanner:
    """Keeps one open session per plugged-in Kindle."""
    Failure: type[Exception]

    def __init__(self):
        self.sessions: dict[str, PortableKindle] = {}
        self.failed: dict[str, float] = {}
        self.troubled: dict[str, dict] = {}  # Kindles that are plugged in but can't be opened

    # -- each system ------------------------------------------------------------
    def present(self) -> set[str]:
        """A key for each Amazon device that is plugged in and speaks MTP."""
        raise NotImplementedError

    def label(self, key: str) -> str:
        raise NotImplementedError

    def identity(self, key: str) -> str:
        """The same each time this very Kindle is plugged in."""
        return key

    def connect(self, key: str, label: str) -> PortableKindle:
        raise NotImplementedError

    def model(self, device: PortableKindle) -> str:
        """What the device calls itself, or "" if it wouldn't say."""
        raise NotImplementedError

    def explain(self, e: Exception, name: str) -> QuireError:
        raise NotImplementedError

    def scan(self) -> list[PortableKindle]:
        present = self.present()
        for gone in set(self.sessions) - present:
            self.sessions.pop(gone).close()
        self.failed = {i: t for i, t in self.failed.items() if i in present}
        self.troubled = {i: t for i, t in self.troubled.items() if i in present}
        for key in present - set(self.sessions):
            if time.monotonic() < self.failed.get(key, 0):
                continue
            label = self.label(key)
            kindle = "kindle" in label.lower() or "pid_9981" in key.lower()
            try:
                device = self.connect(key, label)
                model = self.model(device)
                if not kindle and "kindle" not in model.lower():
                    device.close()
                    # Another kind of Amazon device, such as a Fire tablet, if it said so; otherwise ask again shortly.
                    self.failed[key] = float("inf") if model else time.monotonic() + 10
                    continue
                device.name = next((n for n in (model, label) if "kindle" in n.lower()), "Kindle")
                self.sessions[key] = device
                self.troubled.pop(key, None)
            except self.Failure as e:
                self.failed[key] = time.monotonic() + 10
                if kindle:
                    name = label if "kindle" in label.lower() else "Kindle"
                    self.troubled[key] = {"id": device_id(self.identity(key)), "name": name, "profile": "kindle", "connection": "mtp",
                                          "free": 0, "total": 0, "can_eject": False, "problem": str(self.explain(e, name))}
        return list(self.sessions.values())

    def forget(self, device: PortableKindle) -> None:
        """Drop a session after an error so the next scan opens a fresh one."""
        if self.sessions.pop(device.key, None):
            device.close()
