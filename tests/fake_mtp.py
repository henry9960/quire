"""A pretend MTP Kindle built as a real in-process COM server.

Quire's MTP code talks to it through genuine COM vtables, so argument order, pointer handling
and memory rules are exercised even though no Kindle is attached.
"""
import ctypes
from ctypes import POINTER, c_wchar_p

from comtypes import COMObject, GUID
from comtypes.hresult import E_FAIL, S_FALSE, S_OK

from quire.devices import mtp
from quire.devices.mtp import api

E_ACCESS = -2147024891


def co_string(text):
    raw = ctypes.create_unicode_buffer(text)
    ctypes.windll.ole32.CoTaskMemAlloc.restype = ctypes.c_void_p
    p = ctypes.windll.ole32.CoTaskMemAlloc(ctypes.sizeof(raw))
    ctypes.memmove(p, raw, ctypes.sizeof(raw))
    return p


def put_string(target, text):
    ctypes.cast(target, POINTER(ctypes.c_void_p))[0] = co_string(text)


class Node:
    def __init__(self, id, name, parent, folder=False, data=b"", category=None):
        self.id, self.name, self.parent, self.folder, self.data, self.category = id, name, parent, folder, data, category


class Disk:
    def __init__(self, free=10 ** 9):
        self.nodes, self.n, self.free, self.fail_after = {}, 0, free, None
        self.truncate = False
        # Awkward behaviour of real devices, each off unless a test turns it on.
        self.streams = 0          # open streams; Windows reports the device busy while one is open
        self.late = 0             # how many times a new file reports size 0 first
        self.no_size = False      # never reports sizes
        self.no_free = False      # never reports free space
        self.gone_after = None    # unplugged after this many property calls
        self.model = "Kindle Paperwhite"
        self.model_fails = 0
        self.gets = 0
        self.closed = False
        self.locked_system = False
        self.storage = self.add("Internal Storage", "DEVICE", category=mtp.CATEGORY_STORAGE).id
        self.documents = self.add("documents", self.storage, folder=True).id

    def add(self, name, parent, folder=False, data=b"", category=None):
        self.n += 1
        node = Node(f"o{self.n}", name, parent, folder, data, category)
        self.nodes[node.id] = node
        return node

    def children(self, parent):
        return [n for n in self.nodes.values() if n.parent == parent]


class Enum(COMObject):
    _com_interfaces_ = [api.IEnumPortableDeviceObjectIDs]

    def __init__(self, ids):
        super().__init__()
        self.ids = list(ids)

    def Next(self, this, count, out, fetched):
        n = 0
        while n < count and self.ids:
            ctypes.cast(out, POINTER(ctypes.c_void_p))[n] = co_string(self.ids.pop(0))
            n += 1
        if fetched:
            fetched[0] = n
        return S_OK if n == count else S_FALSE


class Stream(COMObject):
    _com_interfaces_ = [api.IStream]

    def __init__(self, disk, data=b"", commit=None):
        super().__init__()
        self.disk, self.data, self.at, self.commit, self.written = disk, data, 0, commit, bytearray()
        disk.streams += 1

    def __del__(self):
        self.disk.streams -= 1

    def ISequentialStream_RemoteRead(self, this, buf, size, got):
        # Deliver short reads, as devices may.
        piece = self.data[self.at:self.at + min(size, 70000)]
        ctypes.memmove(buf, piece, len(piece))
        self.at += len(piece)
        got[0] = len(piece)
        return S_OK

    def ISequentialStream_RemoteWrite(self, this, buf, size, wrote):
        if self.disk.fail_after is not None and len(self.written) >= self.disk.fail_after:
            return -2147024865  # ERROR_GEN_FAILURE, as when the cable is pulled
        take = min(size, 100000)
        self.written += ctypes.string_at(buf, take)
        wrote[0] = take
        return S_OK

    def Commit(self, this, flags):
        self.commit(bytes(self.written))
        return S_OK

    def Revert(self, this):
        return S_OK


class Properties(COMObject):
    _com_interfaces_ = [api.IPortableDeviceProperties]

    def __init__(self, disk):
        super().__init__()
        self.disk = disk

    def GetValues(self, this, object_id, keys, out):
        disk = self.disk
        disk.gets += 1
        if disk.gone_after is not None and disk.gets > disk.gone_after:
            return -2147024865
        if disk.streams:
            return -2147024726  # ERROR_BUSY
        v = mtp._values()
        if object_id == "DEVICE":
            if disk.model_fails:
                disk.model_fails -= 1
                return E_FAIL
            v.SetStringValue(ctypes.byref(mtp.DEVICE_MODEL), disk.model)
        else:
            node = self.disk.nodes.get(object_id)
            if node is None:
                return -2147023728  # ERROR_NOT_FOUND
            v.SetStringValue(ctypes.byref(mtp.OBJECT_NAME), node.name)
            if node.category:
                v.SetGuidValue(ctypes.byref(mtp.OBJECT_CONTENT_TYPE), ctypes.byref(mtp.TYPE_FUNCTIONAL))
                v.SetGuidValue(ctypes.byref(mtp.FUNCTIONAL_CATEGORY), ctypes.byref(node.category))
                v.SetUnsignedLargeIntegerValue(ctypes.byref(mtp.STORAGE_CAPACITY), 16 * 10 ** 9)
                if not disk.no_free:
                    v.SetUnsignedLargeIntegerValue(ctypes.byref(mtp.STORAGE_FREE), disk.free)
            else:
                v.SetStringValue(ctypes.byref(mtp.OBJECT_FILE_NAME), node.name)
                v.SetGuidValue(ctypes.byref(mtp.OBJECT_CONTENT_TYPE),
                               ctypes.byref(mtp.TYPE_FOLDER if node.folder else mtp.TYPE_FILE))
                size = len(node.data)
                if disk.late and node.id == f"o{disk.n}":
                    disk.late, size = disk.late - 1, 0
                if not disk.no_size:
                    v.SetUnsignedLargeIntegerValue(ctypes.byref(mtp.OBJECT_SIZE), size)
        v.AddRef()
        ctypes.cast(out, POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p.from_buffer(v).value
        return S_OK


class Resources(COMObject):
    _com_interfaces_ = [api.IPortableDeviceResources]

    def __init__(self, disk):
        super().__init__()
        self.disk = disk

    def GetStream(self, this, object_id, key, mode, best, out):
        assert key[0].pid == 0 and str(GUID.from_buffer_copy(bytes(key[0])[:16])) == "{E81E79BE-34F0-41BF-B53F-F1A06AE87842}"
        s = Stream(self.disk, self.disk.nodes[object_id].data)
        hand_over(s, api.IStream, out)
        best[0] = 131072
        return S_OK


def hand_over(obj, interface, out):
    p = obj.QueryInterface(interface)
    p.AddRef()
    ctypes.cast(out, POINTER(ctypes.c_void_p))[0] = ctypes.c_void_p.from_buffer(p).value  # cast() would keep p alive


class Content(COMObject):
    _com_interfaces_ = [api.IPortableDeviceContent]

    def __init__(self, disk):
        super().__init__()
        self.disk = disk

    def EnumObjects(self, this, flags, parent, filter, out):
        hand_over(Enum([n.id for n in self.disk.children(parent)]), api.IEnumPortableDeviceObjectIDs, out)
        return S_OK

    def Properties(self, this, out):
        hand_over(Properties(self.disk), api.IPortableDeviceProperties, out)
        return S_OK

    def Transfer(self, this, out):
        hand_over(Resources(self.disk), api.IPortableDeviceResources, out)
        return S_OK

    def _describe(self, v):
        text = lambda k: v.GetStringValue(ctypes.byref(k))  # noqa: E731
        return text(mtp.OBJECT_FILE_NAME), text(mtp.OBJECT_PARENT_ID), mtp._guid(v, mtp.OBJECT_CONTENT_TYPE)

    def CreateObjectWithPropertiesOnly(self, this, values, out):
        name, parent, kind = self._describe(values)
        assert kind == mtp.TYPE_FOLDER and parent in self.disk.nodes
        put_string(out, self.disk.add(name, parent, folder=True).id)
        return S_OK

    def CreateObjectWithPropertiesAndData(self, this, values, out, best, cookie):
        name, parent, kind = self._describe(values)
        assert kind == mtp.TYPE_FILE and parent in self.disk.nodes
        size = values.GetUnsignedLargeIntegerValue(ctypes.byref(mtp.OBJECT_SIZE))

        def commit(data):
            assert len(data) == size
            self.disk.add(name, parent, data=data[:-5] if self.disk.truncate else data)
        hand_over(Stream(self.disk, commit=commit), api.IStream, out)
        best[0] = 131072
        return S_OK

    def Delete(self, this, options, ids, results):
        for i in range(self._count(ids)):
            pv = api.tag_inner_PROPVARIANT()
            mtp._raw(api.IPortableDevicePropVariantCollection, "GetAt")(ids, i, ctypes.byref(pv))
            assert pv.vt == mtp.VT_LPWSTR
            object_id = c_wchar_p.from_buffer(pv, 8).value
            if self.disk.children(object_id) and options == 0:
                return E_FAIL
            if object_id not in self.disk.nodes:
                return S_FALSE
            del self.disk.nodes[object_id]
        return S_OK

    @staticmethod
    def _count(ids):
        n = ctypes.c_ulong()
        mtp._raw(api.IPortableDevicePropVariantCollection, "GetCount")(ids, ctypes.byref(n))
        return n.value


class FakeDevice(COMObject):
    _com_interfaces_ = [api.IPortableDevice]

    def __init__(self, disk):
        super().__init__()
        self.disk = disk

    def Content(self, this, out):
        hand_over(Content(self.disk), api.IPortableDeviceContent, out)
        return S_OK

    def Close(self, this):
        self.disk.closed = True
        return S_OK


class FakeManager(COMObject):
    _com_interfaces_ = [api.IPortableDeviceManager]

    def __init__(self):
        super().__init__()
        self.present = []

    def RefreshDeviceList(self, this):
        return S_OK

    def GetDevices(self, this, out, count):
        if out:
            for i, name in enumerate(self.present):
                ctypes.cast(out, POINTER(ctypes.c_void_p))[i] = co_string(name)
        count[0] = len(self.present)
        return S_OK

    def GetDeviceFriendlyName(self, this, pnp, buf, size):
        data = ctypes.create_unicode_buffer("Kindle")
        ctypes.memmove(buf, data, ctypes.sizeof(data))
        return S_OK


def connect(disk):
    return FakeDevice(disk).QueryInterface(api.IPortableDevice)

