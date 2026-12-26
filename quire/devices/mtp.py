"""Newer Kindles (2024 models, Scribe) over MTP, through Windows Portable Devices.

Every call must happen on one thread that has initialised COM; DeviceManager sees to that.
Methods whose generated wrappers mishandle arrays are called through their raw vtable entry.
"""
from __future__ import annotations

import ctypes
import time
from ctypes import POINTER, byref, c_ubyte, c_ulong, c_ushort, c_wchar_p, cast

import comtypes
import comtypes.client
from comtypes import CLSCTX_INPROC_SERVER, COMError, GUID

from ..util import QuireError
from .base import Progress
from .portable import Entry, PortableKindle, Scanner, explain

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
E_ACCESSDENIED = -2147024891
GONE = {0x8007001F, 0x80070015, 0x800704C7, 0x802A0006, 0x8007048F, 0x80070002, 0x80070079, 0x8007045D, 0x800705B4, 0x8007001D,
        0x80042013}
BUSY = {0x80070005, 0x80070020, 0x800700AA}
STALE = {0x80070490, 0x80042009}  # the object was there when listed and isn't now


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
    kind = next((k for k, codes in (("stale", STALE), ("gone", GONE), ("busy", BUSY), ("full", {0x80070070})) if code in codes), "")
    return explain(kind, name, f"0x{code:08X}")


class MtpKindle(PortableKindle):
    Failure = COMError

    def __init__(self, pnp_id: str, name: str, device):
        super().__init__(pnp_id, name)
        self.device = device
        self.content = device.Content()
        self.properties = self.content.Properties()
        self.resources = self.content.Transfer()
        self.keys = _create(types.PortableDeviceKeyCollection, api.IPortableDeviceKeyCollection)
        for k in (OBJECT_NAME, OBJECT_FILE_NAME, OBJECT_CONTENT_TYPE, OBJECT_SIZE, FUNCTIONAL_CATEGORY,
                  STORAGE_CAPACITY, STORAGE_FREE):
            self.keys.Add(byref(k))

    def close(self):
        self.content = self.properties = self.resources = self.keys = None
        try:
            self.device.Close()
        except COMError:
            pass
        self.device = None

    def _explain(self, e):
        return _friendly(e, self.name)

    def _still_there(self):
        self.properties.GetValues(ROOT, None)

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

    def _ask(self, object_id: str, parent: str) -> Entry | None:
        v = self._values_of(object_id)
        if v is None:
            return None
        return Entry(object_id, _text(v, OBJECT_FILE_NAME) or _text(v, OBJECT_NAME),
                     _guid(v, OBJECT_CONTENT_TYPE) == TYPE_FOLDER, _big(v, OBJECT_SIZE), parent)

    def _stores(self):
        out = []
        for object_id in self._ids(ROOT):
            v = self._values_of(object_id)
            if v is not None and _guid(v, FUNCTIONAL_CATEGORY) == CATEGORY_STORAGE:
                out.append((object_id, _big(v, STORAGE_FREE), _big(v, STORAGE_CAPACITY) or 0))
        return out

    def _new_folder(self, parent: str, name: str) -> str | None:
        v = _values()
        v.SetStringValue(byref(OBJECT_PARENT_ID), parent)
        v.SetStringValue(byref(OBJECT_NAME), name)
        v.SetStringValue(byref(OBJECT_FILE_NAME), name)
        v.SetGuidValue(byref(OBJECT_CONTENT_TYPE), byref(TYPE_FOLDER))
        v.SetGuidValue(byref(OBJECT_FORMAT), byref(FORMAT_PROPERTIES_ONLY))
        made = c_wchar_p()
        _raw(api.IPortableDeviceContent, "CreateObjectWithPropertiesOnly")(self.content, v, byref(made))
        return made.value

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

    def _remove(self, object_id: str) -> None:
        items = _create(types.PortableDevicePropVariantCollection, api.IPortableDevicePropVariantCollection)
        text = ctypes.create_unicode_buffer(object_id)
        pv = api.tag_inner_PROPVARIANT()
        c_ushort.from_buffer(pv, 0).value = VT_LPWSTR
        ctypes.c_void_p.from_buffer(pv, 8).value = ctypes.addressof(text)
        items.Add(byref(pv))
        result = _raw(api.IPortableDeviceContent, "Delete")(self.content, 0, items, None)
        if result:  # S_FALSE: accepted, but something was not deleted
            raise QuireError(f"{self.name} didn't delete that file.")


class MtpScanner(Scanner):
    Failure = COMError

    def __init__(self, manager=None, open_device=None):
        super().__init__()
        self.manager = manager or _create(api.PortableDeviceManager, api.IPortableDeviceManager)
        self.open_device = open_device or self._open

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

    def present(self) -> set[str]:
        # Drive-letter Kindles are listed here too (as usbstor); those belong to storage.py.
        return {i for i in self.ids() if "usb#vid_1949&" in i.lower() and "usbstor" not in i.lower()}

    def connect(self, key: str, label: str) -> MtpKindle:
        return MtpKindle(key, label, self.open_device(key))

    def model(self, device: MtpKindle) -> str:
        try:
            return _text(device.properties.GetValues(ROOT, None), DEVICE_MODEL)
        except COMError:
            return ""

    def explain(self, e, name):
        return _friendly(e, name)
