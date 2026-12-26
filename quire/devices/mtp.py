"""Newer Kindles (2024 models, Scribe) over MTP, through Windows Portable Devices.

Every call must happen on one thread that has initialised COM; DeviceManager sees to that.
Methods whose generated wrappers mishandle arrays are called through their raw vtable entry.
"""
from __future__ import annotations

import ctypes
import hashlib
import logging
import time
from ctypes import POINTER, byref, c_ubyte, c_ulong, c_ushort, c_wchar_p, cast
from pathlib import Path
from typing import NamedTuple

import comtypes
import comtypes.client
from comtypes import CLSCTX_INPROC_SERVER, COMError, GUID

from ..jobs import Cancelled
from ..sidecar import ENDINGS, HEAD
from ..util import QuireError, human_size
from .base import (CLIPPINGS, LISTED, SIDECAR_DEPTH, SIDECAR_LIMIT, SUBFOLDER, Device, DeviceFile, NotReady, Progress, is_screenshot, same_book,
                   settle_name, sidecar_names)

api = comtypes.client.GetModule("portabledeviceapi.dll")
types = comtypes.client.GetModule("portabledevicetypes.dll")

KEY = api._tagpropertykey


def _key(fmtid: str, pid: int):
    k = KEY()
    ctypes.memmove(byref(k), byref(GUID(fmtid)), 16)
    k.pid = pid
    return k


_OBJ = "{EF6B490D-5CD8-437A-AFFC-DA8B60EE4A3C}"
_CLIENT = "{204D9F0C-2292-4080-9F42-40664E70F859}"
_STORAGE = "{01A3057A-74D6-4E80-BEA7-DC4C212CE50A}"
OBJECT_PARENT_ID, OBJECT_NAME = _key(_OBJ, 3), _key(_OBJ, 4)
OBJECT_FORMAT, OBJECT_CONTENT_TYPE = _key(_OBJ, 6), _key(_OBJ, 7)
OBJECT_SIZE, OBJECT_FILE_NAME = _key(_OBJ, 11), _key(_OBJ, 12)
CLIENT_NAME, CLIENT_MAJOR, CLIENT_MINOR, CLIENT_REVISION = (_key(_CLIENT, n) for n in (2, 3, 4, 5))
CLIENT_SECURITY, CLIENT_ACCESS = _key(_CLIENT, 8), _key(_CLIENT, 9)
DEVICE_MODEL = _key("{26D4979A-E643-4626-9E2B-736DC0C92FDC}", 8)
STORAGE_CAPACITY, STORAGE_FREE = _key(_STORAGE, 4), _key(_STORAGE, 5)
FUNCTIONAL_CATEGORY = _key("{8F052D93-ABCA-4FC5-A5AC-B01DF4DBE598}", 2)
RESOURCE_DEFAULT = _key("{E81E79BE-34F0-41BF-B53F-F1A06AE87842}", 0)
TYPE_FUNCTIONAL = GUID("{99ED0160-17FF-4C44-9D98-1D7A6F941921}")
TYPE_FOLDER = GUID("{27E2E392-A111-48E0-AB0C-E17705A05F85}")
TYPE_FILE = GUID("{0085E0A6-8D34-45D7-BC5C-447E59C73D48}")
CATEGORY_STORAGE = GUID("{23F05BBC-15DE-4C2A-A55B-A9AF5CE412EF}")
FORMAT_UNSPECIFIED = GUID("{30000000-AE6C-4804-98BA-C57B46965FE7}")
FORMAT_PROPERTIES_ONLY = GUID("{30010000-AE6C-4804-98BA-C57B46965FE7}")
ROOT = "DEVICE"
VT_LPWSTR = 31
CHUNK = 256 * 1024
MAX_DEPTH = 8
E_ACCESSDENIED = -2147024891
GONE = {0x8007001F, 0x80070015, 0x800704C7, 0x802A0006, 0x8007048F, 0x80070002, 0x80070079, 0x8007045D, 0x800705B4, 0x8007001D,
        0x80042013}
BUSY = {0x80070005, 0x80070020, 0x800700AA}
STALE = {0x80070490, 0x80042009}  # the object was there when listed and isn't now
SETTLE = 6.0  # seconds to wait for a device to report the size of what it just received
log = logging.getLogger("quire")


def _raw(interface, name: str):
    """The unwrapped method: it takes exactly the C arguments and returns the HRESULT."""
    return getattr(interface, f"_{interface.__name__}__com_{name}")


def _create(coclass, interface):
    return comtypes.client.CreateObject(coclass._reg_clsid_, clsctx=CLSCTX_INPROC_SERVER, interface=interface)


def _values():
    return _create(types.PortableDeviceValues, api.IPortableDeviceValues)


def _guid(values, key) -> GUID | None:
    try:
        g = values.GetGuidValue(byref(key))
        return GUID(str(g))
    except COMError:
        return None


def _text(values, key) -> str:
    try:
        return values.GetStringValue(byref(key)) or ""
    except COMError:
        return ""


def _big(values, key) -> int | None:
    try:
        return int(values.GetUnsignedLargeIntegerValue(byref(key)))
    except COMError:
        return None


def _friendly(e: COMError, name: str) -> QuireError:
    code = e.hresult & 0xFFFFFFFF
    if code in STALE:
        return QuireError(f"{name}'s files changed since they were listed. Open {name} again and retry.")
    if code in GONE:
        return QuireError(f"{name} was disconnected or stopped responding. Unplug it, plug it back in and unlock it.")
    if code in BUSY:
        return QuireError(f"{name} is busy or refused access. Close other programs using it, unlock it and try again.")
    if code == 0x80070070:
        return QuireError(f"{name} is full.")
    return QuireError(f"{name} reported a problem (0x{code:08X}). Unplug it, plug it back in and try again.")


def _unstoppable(progress: Progress) -> Progress:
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


class MtpKindle(Device):
    profile = "kindle"
    connection = "mtp"

    def __init__(self, pnp_id: str, name: str, device):
        self.pnp_id, self.name, self.device = pnp_id, name, device
        self.id = "mtp-" + hashlib.sha256(pnp_id.casefold().encode()).hexdigest()[:12]
        self.content = device.Content()
        self.properties = self.content.Properties()
        self.resources = self.content.Transfer()
        self.keys = _create(types.PortableDeviceKeyCollection, api.IPortableDeviceKeyCollection)
        for k in (OBJECT_NAME, OBJECT_FILE_NAME, OBJECT_CONTENT_TYPE, OBJECT_SIZE, FUNCTIONAL_CATEGORY,
                  STORAGE_CAPACITY, STORAGE_FREE):
            self.keys.Add(byref(k))
        # What each object is. Ids last as long as the session, so only new objects need asking about.
        self._seen: dict[str, Entry] = {}

    def close(self):
        self.content = self.properties = self.resources = self.keys = None
        try:
            self.device.Close()
        except COMError:
            pass
        self.device = None

    # -- walking --------------------------------------------------------------
    def _ids(self, parent: str) -> list[str]:
        enum = self.content.EnumObjects(0, parent, None)
        next_one, out_ids = _raw(api.IEnumPortableDeviceObjectIDs, "Next"), []
        while True:
            out, got = c_wchar_p(), c_ulong(0)
            next_one(enum, 1, byref(out), byref(got))
            if not got.value or not out.value:
                return out_ids
            out_ids.append(out.value)
            ctypes.windll.ole32.CoTaskMemFree(out)

    def _values_of(self, object_id: str):
        """An object's properties; None if it has gone. A busy device gets a moment."""
        for attempt in range(4):
            try:
                return self.properties.GetValues(object_id, self.keys)
            except COMError as e:
                code = e.hresult & 0xFFFFFFFF
                if code in STALE:
                    return None
                if code not in BUSY or attempt == 3:
                    raise
                time.sleep(0.25)
        raise AssertionError

    def _children(self, parent: str, strict: bool = True) -> list[Entry]:
        """Everything directly inside `parent`.

        One object the device can't describe is skipped when not strict, but never a device that has gone.
        """
        out = []
        for object_id in self._ids(parent):
            entry = self._seen.get(object_id)
            if entry is None or entry.parent != parent:
                try:
                    v = self._values_of(object_id)
                except COMError:
                    if strict:
                        raise
                    self.properties.GetValues(ROOT, None)  # raises if it's the device that failed
                    log.info("skipped an object the Kindle couldn't describe")
                    continue
                if v is None:
                    continue
                entry = self._entry(object_id, v, parent)
                if entry.name:
                    self._seen[object_id] = entry
            out.append(entry)
        return out

    @staticmethod
    def _entry(object_id: str, v, parent: str) -> Entry:
        return Entry(object_id, _text(v, OBJECT_FILE_NAME) or _text(v, OBJECT_NAME),
                     _guid(v, OBJECT_CONTENT_TYPE) == TYPE_FOLDER, _big(v, OBJECT_SIZE), parent)

    def _storage(self) -> tuple[str, object]:
        for attempt in range(2):
            try:
                best = None
                for object_id in self._ids(ROOT):
                    v = self._values_of(object_id)
                    if v is not None and _guid(v, FUNCTIONAL_CATEGORY) == CATEGORY_STORAGE:
                        if best is None or (_big(v, STORAGE_CAPACITY) or 0) > (_big(best[1], STORAGE_CAPACITY) or 0):
                            best = (object_id, v)
                if best:
                    return best
                self._seen.clear()
                raise NotReady(f"{self.name} isn't showing its storage. Unlock the Kindle, then try again.")
            except COMError as e:
                if attempt:
                    raise _friendly(e, self.name) from e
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
        v = _values()
        v.SetStringValue(byref(OBJECT_PARENT_ID), parent)
        v.SetStringValue(byref(OBJECT_NAME), name)
        v.SetStringValue(byref(OBJECT_FILE_NAME), name)
        v.SetGuidValue(byref(OBJECT_CONTENT_TYPE), byref(TYPE_FOLDER))
        v.SetGuidValue(byref(OBJECT_FORMAT), byref(FORMAT_PROPERTIES_ONLY))
        made = c_wchar_p()
        _raw(api.IPortableDeviceContent, "CreateObjectWithPropertiesOnly")(self.content, v, byref(made))
        if made.value:
            return made.value
        found = self._find(parent, name, True)
        if not found:
            raise QuireError(f"{self.name} didn't create the {name} folder.")
        return found.id

    # -- Device -----------------------------------------------------------------
    def space(self):
        v = self._storage()[1]
        return _big(v, STORAGE_FREE), _big(v, STORAGE_CAPACITY) or 0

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
        except COMError as e:
            raise _friendly(e, self.name) from e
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
            v = self._values_of(file_id)
        except COMError as x:
            raise _friendly(x, self.name) from x
        now = self._entry(file_id, v, e.parent) if v is not None else None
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
            with open(source, "rb") as f:
                for old, n in copies:
                    if n == name:  # the Kindle has no way to swap a file in one step
                        self._delete([old])
                        replaced = True
                # From here on stopping would leave the Kindle without the book, so the copy is finished first.
                self._upload(parent, name, f, size, _unstoppable(progress) if replaced else progress)
            self._confirm(parent, name, size)
            for old, n in copies:
                if n != name:
                    self._delete([old])
        except COMError as e:
            raise self._after_replacing(_friendly(e, self.name), replaced) from e
        except QuireError as e:
            raise self._after_replacing(e, replaced) from e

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
            self._delete([e.id])
        raise QuireError(f"The copy to {self.name} was incomplete, so it was removed. Try again.")

    def _upload(self, parent: str, name: str, f, size: int, progress: Progress) -> None:
        v = _values()
        v.SetStringValue(byref(OBJECT_PARENT_ID), parent)
        v.SetStringValue(byref(OBJECT_NAME), name)
        v.SetStringValue(byref(OBJECT_FILE_NAME), name)
        v.SetGuidValue(byref(OBJECT_CONTENT_TYPE), byref(TYPE_FILE))
        v.SetGuidValue(byref(OBJECT_FORMAT), byref(FORMAT_UNSPECIFIED))
        v.SetUnsignedLargeIntegerValue(byref(OBJECT_SIZE), size)
        stream, best = POINTER(api.IStream)(), c_ulong(0)
        _raw(api.IPortableDeviceContent, "CreateObjectWithPropertiesAndData")(self.content, v, byref(stream), byref(best), None)
        write = _raw(api.ISequentialStream, "RemoteWrite")
        step, done = min(best.value or CHUNK, 4 << 20), 0
        try:
            while chunk := f.read(step):
                at = 0
                while at < len(chunk):
                    part = (c_ubyte * (len(chunk) - at)).from_buffer_copy(chunk, at)
                    wrote = c_ulong(0)
                    write(stream, part, len(part), byref(wrote))
                    if not wrote.value:
                        raise QuireError(f"{self.name} stopped accepting data. Try again.")
                    at += wrote.value
                done += len(chunk)
                progress(done / max(1, size))
            stream.Commit(0)
        except BaseException:
            try:
                stream.Revert()
            except COMError:
                pass
            raise
        finally:
            stream = None  # an open stream keeps the whole device busy

    def _read(self, object_id: str, size: int | None, sink, progress: Progress, only: int | None = None) -> None:
        """Copy an object into `sink`, or just the first `only` bytes of it."""
        stream, best = POINTER(api.IStream)(), c_ulong(0)
        _raw(api.IPortableDeviceResources, "GetStream")(self.resources, object_id, byref(RESOURCE_DEFAULT), 0,
                                                        byref(best), byref(stream))
        read, step, done = _raw(api.ISequentialStream, "RemoteRead"), min(best.value or CHUNK, 4 << 20), 0
        buf = (c_ubyte * step)()
        try:
            while True:
                got = c_ulong(0)
                read(stream, buf, step, byref(got))
                if not got.value:
                    break
                sink.write(ctypes.string_at(buf, got.value))
                done += got.value
                progress(min(1.0, done / max(1, size or done)))
                if only is not None and done >= only:
                    return
        finally:
            stream = None  # an open stream keeps the whole device busy
        if size is not None and done != size:
            raise QuireError(f"The copy from {self.name} was incomplete. Try again.")

    def fetch(self, file_id, dest, progress, name=None):
        e = self._known(file_id, name)
        try:
            with open(dest, "wb") as out:
                self._read(file_id, e.size, out, progress)
        except COMError as x:
            raise _friendly(x, self.name) from x

    def _delete(self, ids: list[str]) -> None:
        items = _create(types.PortableDevicePropVariantCollection, api.IPortableDevicePropVariantCollection)
        for object_id in ids:
            text = ctypes.create_unicode_buffer(object_id)
            pv = api.tag_inner_PROPVARIANT()
            c_ushort.from_buffer(pv, 0).value = VT_LPWSTR
            ctypes.c_void_p.from_buffer(pv, 8).value = ctypes.addressof(text)
            items.Add(byref(pv))
        result = _raw(api.IPortableDeviceContent, "Delete")(self.content, 0, items, None)
        if result:  # S_FALSE: accepted, but something was not deleted
            raise QuireError(f"{self.name} didn't delete that file.")
        for object_id in ids:
            self._seen.pop(object_id, None)

    def delete(self, file_id, name=None):
        e = self._known(file_id, name)
        try:
            self._delete([file_id])
        except COMError as x:
            raise _friendly(x, self.name) from x
        try:  # the reading position and notes kept beside it; the book itself is already gone
            stem = e.name.rpartition(".")[0]
            beside = self._children(e.parent)
            if not any(not o.folder and o.name.rpartition(".")[0] == stem for o in beside):
                for o in beside:
                    if o.folder and o.name == stem + ".sdr":
                        self._delete_tree(o.id, 0)
        except (COMError, QuireError):
            log.info("a book's sidecar folder couldn't be removed")

    def _delete_tree(self, folder: str, depth: int) -> None:
        for e in self._children(folder):
            if e.folder and depth < 4:
                self._delete_tree(e.id, depth + 1)
            else:
                self._delete([e.id])
        self._delete([folder])

    def clippings(self):
        import io
        try:
            found = self._find(self._documents(), CLIPPINGS, False)
            if not found:
                return None
            self._seen.pop(found.id, None)  # it grows as the person reads, so ask for its size again
            v = self._values_of(found.id)
            out = io.BytesIO()
            self._read(found.id, _big(v, OBJECT_SIZE) if v is not None else None, out, lambda _: None)
            return out.getvalue()
        except COMError as e:
            raise _friendly(e, self.name) from e

    def reading(self, file):
        import io
        try:
            e = self._seen.get(file.id)
            stem = file.name.rpartition(".")[0]
            beside = self._find(e.parent, stem + ".sdr", True) if e else None
            found = []
            for o in self._children(beside.id, strict=False) if beside else []:
                if o.folder or not o.name.lower().endswith(ENDINGS):
                    continue
                self._seen.pop(o.id, None)  # rewritten as the person reads, so ask for its size again
                v = self._values_of(o.id)
                size = _big(v, OBJECT_SIZE) if v is not None else None
                if v is None or (size or 0) > SIDECAR_LIMIT:
                    continue
                out = io.BytesIO()
                self._read(o.id, size, out, lambda _: None)
                found.append(out.getvalue())
            if not found:
                return [], b""
            head = io.BytesIO()
            self._read(file.id, None, head, lambda _: None, only=HEAD)
            return found, head.getvalue()
        except COMError as e:
            raise _friendly(e, self.name) from e

    def sidecars(self, file):
        import io
        out = {}

        def walk(folder, before, depth):
            for o in self._children(folder, strict=False):
                if o.folder:
                    if o.name and depth < SIDECAR_DEPTH:
                        walk(o.id, f"{before}{o.name}/", depth + 1)
                    continue
                self._seen.pop(o.id, None)  # rewritten as the person reads, so ask for its size again
                v = self._values_of(o.id)
                size = _big(v, OBJECT_SIZE) if v is not None else None
                if v is None or not o.name or (size or 0) > SIDECAR_LIMIT:
                    continue
                data = io.BytesIO()
                self._read(o.id, size, data, lambda _: None)
                out[before + o.name] = data.getvalue()
        e = self._known(file.id, file.name)
        try:
            beside = self._find(e.parent, e.name.rpartition(".")[0] + ".sdr", True)
            if beside:
                walk(beside.id, "", 1)
        except COMError as x:
            raise _friendly(x, self.name) from x
        return out

    def put_sidecars(self, file, files):
        import io
        names, e = sidecar_names(files), self._known(file.id, file.name)
        try:
            root = self._folder(e.parent, e.name.rpartition(".")[0] + ".sdr") if names else ""
            for name, (*folders, last) in names.items():
                parent = root
                for f in folders:
                    parent = self._folder(parent, f)
                old = self._find(parent, last, False)
                if old:  # the Kindle has no way to swap a file in one step
                    self._delete([old.id])
                self._upload(parent, last, io.BytesIO(files[name]), len(files[name]), lambda _: None)
                self._confirm(parent, last, len(files[name]))
        except COMError as x:
            raise _friendly(x, self.name) from x

    def screenshots(self):
        try:
            top = self._storage()[0]
            folder = self._find(top, "screenshots", True)
            found = [(e, False) for e in self._children(top, strict=False)] + [(e, True) for e in (self._children(folder.id, strict=False) if folder else [])]
            return [(e.id, e.name, e.size, "") for e, inside in found if not e.folder and is_screenshot(e.name, inside)]
        except COMError as e:
            raise _friendly(e, self.name) from e

    def fetch_screenshot(self, file_id, dest):
        e = self._seen.get(file_id)
        if e is None or e.folder or not is_screenshot(e.name, True):
            raise QuireError("That file is no longer on the device.")
        try:
            with open(dest, "wb") as out:
                self._read(file_id, e.size, out, lambda _: None)
        except COMError as x:
            raise _friendly(x, self.name) from x

    def thumbnail(self, name, data):
        """2024 models are reported to hide the folder this needs, so failure is normal."""
        import io
        try:
            system = self._find(self._storage()[0], "system", True)
            thumbs = self._find(system.id, "thumbnails", True) if system else None
            if not thumbs:
                return False
            old = self._find(thumbs.id, name, False)
            if old:
                if old.size == len(data):
                    return True
                self._delete([old.id])
            self._upload(thumbs.id, name, io.BytesIO(data), len(data), lambda _: None)
            return True
        except (COMError, QuireError):
            return False


class MtpScanner:
    """Keeps one open session per plugged-in Kindle."""

    def __init__(self, manager=None, open_device=None):
        self.manager = manager or _create(api.PortableDeviceManager, api.IPortableDeviceManager)
        self.open_device = open_device or self._open
        self.sessions: dict[str, MtpKindle] = {}
        self.failed: dict[str, float] = {}
        self.troubled: dict[str, dict] = {}  # Kindles that are plugged in but can't be opened

    def ids(self) -> list[str]:
        self.manager.RefreshDeviceList()
        count = c_ulong(0)
        get = _raw(api.IPortableDeviceManager, "GetDevices")
        get(self.manager, None, byref(count))
        if not count.value:
            return []
        array = (c_wchar_p * count.value)()
        get(self.manager, cast(array, POINTER(c_wchar_p)), byref(count))
        out = [array[i] for i in range(count.value) if array[i]]
        for i in range(count.value):
            ctypes.windll.ole32.CoTaskMemFree(ctypes.c_void_p.from_buffer(array, i * ctypes.sizeof(c_wchar_p)))
        return out

    def label(self, pnp_id: str) -> str:
        for name in ("GetDeviceFriendlyName", "GetDeviceDescription"):
            try:
                size, call = c_ulong(256), _raw(api.IPortableDeviceManager, name)
                buf = ctypes.create_unicode_buffer(size.value)
                call(self.manager, pnp_id, cast(buf, POINTER(c_ushort)), byref(size))
                if buf.value.strip():
                    return buf.value.strip()
            except COMError:
                continue
        return "Kindle"

    @staticmethod
    def _open(pnp_id: str):
        for access in (None, 0x80000000):
            v = _values()
            v.SetStringValue(byref(CLIENT_NAME), "Quire")
            v.SetUnsignedIntegerValue(byref(CLIENT_MAJOR), 1)
            v.SetUnsignedIntegerValue(byref(CLIENT_MINOR), 0)
            v.SetUnsignedIntegerValue(byref(CLIENT_REVISION), 0)
            v.SetUnsignedIntegerValue(byref(CLIENT_SECURITY), 0x20000)  # SECURITY_IMPERSONATION
            if access is not None:
                v.SetUnsignedIntegerValue(byref(CLIENT_ACCESS), access)
            device = _create(api.PortableDevice, api.IPortableDevice)
            try:
                device.Open(pnp_id, v)
                return device
            except COMError as e:
                if access is not None or e.hresult != E_ACCESSDENIED:
                    raise
        raise AssertionError

    def scan(self) -> list[MtpKindle]:
        # Drive-letter Kindles are listed here too (as usbstor); those belong to storage.py.
        present = {i for i in self.ids() if "usb#vid_1949&" in i.lower() and "usbstor" not in i.lower()}
        for gone in set(self.sessions) - present:
            self.sessions.pop(gone).close()
        self.failed = {i: t for i, t in self.failed.items() if i in present}
        self.troubled = {i: t for i, t in self.troubled.items() if i in present}
        for pnp_id in present - set(self.sessions):
            if time.monotonic() < self.failed.get(pnp_id, 0):
                continue
            label = self.label(pnp_id)
            kindle = "kindle" in label.lower() or "pid_9981" in pnp_id.lower()
            try:
                device = MtpKindle(pnp_id, label, self.open_device(pnp_id))
                try:
                    model = _text(device.properties.GetValues(ROOT, None), DEVICE_MODEL)
                except COMError:
                    model = ""
                if not kindle and "kindle" not in model.lower():
                    device.close()
                    # Another kind of Amazon device, such as a Fire tablet, if it said so; otherwise ask again shortly.
                    self.failed[pnp_id] = float("inf") if model else time.monotonic() + 10
                    continue
                device.name = next((n for n in (model, label) if "kindle" in n.lower()), "Kindle")
                self.sessions[pnp_id] = device
                self.troubled.pop(pnp_id, None)
            except COMError as e:
                self.failed[pnp_id] = time.monotonic() + 10
                if kindle:
                    name = label if "kindle" in label.lower() else "Kindle"
                    self.troubled[pnp_id] = {"id": "mtp-" + hashlib.sha256(pnp_id.casefold().encode()).hexdigest()[:12], "name": name,
                                             "profile": "kindle", "connection": "mtp", "free": 0, "total": 0, "can_eject": False,
                                             "problem": str(_friendly(e, name))}
        return list(self.sessions.values())

    def forget(self, device: MtpKindle) -> None:
        """Drop a session after an error so the next scan opens a fresh one."""
        if self.sessions.pop(device.pnp_id, None):
            device.close()
