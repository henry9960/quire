"""Newer Kindles on a Mac: the packets, everything that can go wrong with them, and finding one on the USB ports."""
import errno
import os
import struct
import sys
import time
from types import SimpleNamespace

import pytest
from fake_kindle import Disk
from fake_usb import FakePipe

from quire.devices import mtp_usb
from quire.devices.base import NotReady
from quire.devices.mtp_usb import MtpError, Session, UsbKindle
from quire.jobs import Cancelled
from quire.util import QuireError

mac = pytest.mark.skipif(sys.platform != "darwin", reason="needs a Mac")
NAME = "T - A [q12345678].azw3"


def quiet(_):
    pass


def plug(disk=None, **habits):
    disk = disk or Disk()
    pipe = FakePipe(disk, habits.pop("packet", 512))
    for k, v in habits.items():
        assert hasattr(pipe, k)
        setattr(pipe, k, v)
    return disk, pipe, UsbKindle("usb#vid_1949&pid_9981#1-2", "Kindle", Session(pipe))


def book(tmp_path, data):
    (tmp_path / "b").write_bytes(data)
    return tmp_path / "b"


def books_on(disk):
    return {n.name: n.data for n in disk.nodes.values() if n.name.endswith(".azw3")}


# -- the packets ------------------------------------------------------------------------
@pytest.mark.parametrize("packet", [64, 512, 1024])
@pytest.mark.parametrize("habits", [{}, {"header_alone": True}, {"no_empty": True}, {"dribble": 4096},
                                    {"header_alone": True, "no_empty": True, "dribble": 1024}])
def test_every_awkward_size_arrives_whole(tmp_path, packet, habits):
    chunk, piece = mtp_usb.CHUNK, mtp_usb.PIECE
    disk, pipe, d = plug(packet=packet, **habits)
    for size in (0, 1, packet - 13, packet - 12, packet - 11, packet, 2 * packet - 12, chunk - 13, chunk - 12, chunk - 11, chunk,
                 2 * chunk - 12, piece - 12, piece, piece + 1, 2 * piece):
        data = os.urandom(size)
        d.send(book(tmp_path, data), NAME, quiet)
        assert books_on(disk) == {NAME: data}
        for can in (True, False):  # in pieces, and in one go
            d.session.can = {0x101B} if can else set()
            (b,) = d.list_books()
            assert b.size == size
            d.fetch(b.id, tmp_path / "back", quiet, b.name)
            assert (tmp_path / "back").read_bytes() == data
    d.close()
    assert not pipe.session and pipe.closed


def test_a_name_is_sent_as_the_kindle_wants_it(tmp_path):
    disk, _, d = plug()
    for name in ("Zoë Ünïcode – 日本語 🙂.azw3", "x" * 249 + ".azw3"):
        d.send(book(tmp_path, b"1"), name, quiet)
        assert name in books_on(disk)
    with pytest.raises(QuireError, match="too long"):
        d.send(book(tmp_path, b"1"), "x" * 300 + ".azw3", quiet)
    assert len(d.list_books()) == 2


def test_a_file_over_4_gb_reports_its_real_size():
    disk, pipe, d = plug()
    big = disk.add("Big.pdf", disk.documents)
    pipe.sizes[big.id] = 5 * 2 ** 30
    assert [b.size for b in d.list_books()] == [5 * 2 ** 30]
    disk.no_size = True
    assert [b.size for b in d.list_books()] == [0]


def test_a_book_over_4_gb_is_refused_before_anything_changes():
    disk, _, d = plug()
    with pytest.raises(QuireError, match="4 GB"):
        d._upload(disk.documents[1:], "x.pdf", None, 2 ** 32, quiet)
    assert d.list_books() == []


def test_nameless_folders_do_not_get_in_the_way(tmp_path):
    disk = Disk()
    for _ in range(2):  # 2024 models have two of these, and libmtp can't write to them because of it
        disk.add("", disk.storage, folder=True)
    disk, _, d = plug(disk)
    d.send(book(tmp_path, b"1234"), NAME, quiet)
    assert books_on(disk) == {NAME: b"1234"}


def test_a_kindle_that_only_sends_whole_files(tmp_path):
    disk = Disk()
    data = os.urandom(900_000)
    disk.add("a.azw3", disk.documents, data=data)
    disk, pipe, d = plug(disk, refuse={0x101B: 0x2005})  # says that it can, and then can't
    (b,) = d.list_books()
    d.fetch(b.id, tmp_path / "back", quiet)
    assert (tmp_path / "back").read_bytes() == data
    beside = disk.add("a.sdr", disk.documents, folder=True)
    disk.add("a.azw3f", beside.id, data=b"place")
    d.list_books()
    found, head = d.reading(b)
    assert found == [b"place"] and head[:mtp_usb.CHUNK] == data[:mtp_usb.CHUNK] and pipe.cancelled == 1
    assert len(d.list_books()) == 1


# -- when it goes wrong -------------------------------------------------------------------
def test_stopping_half_way_leaves_the_connection_fit(tmp_path):
    disk, pipe, d = plug()
    data = os.urandom(900_000)
    disk.add("a.azw3", disk.documents, data=data)
    (b,) = d.list_books()

    def stop(_):
        raise Cancelled
    for can in ({0x101B}, set()):
        d.session.can = can
        with pytest.raises(Cancelled):
            d.fetch(b.id, tmp_path / "x", stop)
        assert len(d.list_books()) == 1
    with pytest.raises(Cancelled):
        d.send(book(tmp_path, data), NAME, stop)
    assert list(books_on(disk)) == ["a.azw3"] and pipe.cancelled == 2 and not d.session.dead
    d.send(book(tmp_path, data), NAME, quiet)
    assert books_on(disk)[NAME] == data


def test_a_kindle_that_ignores_being_stopped_is_let_go(tmp_path, monkeypatch):
    monkeypatch.setattr(mtp_usb, "OPENING", 0.2)
    disk, pipe, d = plug(deaf_to_cancel=True)

    def stop(_):
        raise Cancelled
    with pytest.raises(Cancelled):
        d.send(book(tmp_path, bytes(900_000)), NAME, stop)
    with pytest.raises(QuireError, match="stopped responding"):
        d.space()


def test_a_book_that_shrinks_while_it_is_copied(tmp_path):
    disk, _, d = plug()
    src = book(tmp_path, bytes(900_000))

    def cut(_):
        os.truncate(src, 300_000) if sys.platform != "win32" else None
    if sys.platform == "win32":  # it can't be cut while it is open there, so say that it is longer than it is
        import io
        d.space()
        with pytest.raises(QuireError, match="changed"):
            d._upload(disk.documents[1:], NAME, io.BytesIO(bytes(1000)), 5000, quiet)
    else:
        with pytest.raises(QuireError, match="changed"):
            d.send(src, "b.pdf", cut)
    assert not [n for n in disk.nodes.values() if n.name == "b.pdf"] and books_on(disk) == {} and len(d.list_books()) == 0


def test_a_kindle_book_that_shrinks_while_it_is_copied_arrives_whole(tmp_path):
    """Where covers can't be stored it is read before the copying starts, so a change after that doesn't matter."""
    disk, _, d = plug()
    src = book(tmp_path, bytes(900_000))
    d.send(src, NAME, lambda _: os.truncate(src, 300_000))
    assert src.stat().st_size == 300_000 and [len(data) for data in books_on(disk).values()] == [900_000]


@pytest.mark.parametrize("end", ["in", "out"])
def test_a_stall_is_cleared(tmp_path, end):
    disk, pipe, d = plug()
    d.send(book(tmp_path, b"1" * 5000), NAME, quiet)
    pipe.stall_next = end
    assert len(d.list_books()) == 1 and pipe.cleared == 1


def test_the_tail_of_a_broken_connection_does_not_stop_the_next(tmp_path):
    disk = Disk()
    disk.add("a.azw3", disk.documents, data=b"1")
    pipe = FakePipe(disk)
    pipe.already_open = True
    pipe.waiting.extend([bytes(700), b"\1" * 600_000])
    d = UsbKindle("usb#vid_1949&pid_9981#1-2", "Kindle", Session(pipe))
    assert len(d.list_books()) == 1


def test_a_stall_in_the_middle_of_a_book_shows_what_was_wrong(tmp_path):
    disk, pipe, d = plug()
    real = pipe.write

    def write(data, seconds):
        if pipe.receiving:  # full after all: it stops listening, then says so
            pipe.coming.clear()
            pipe.expects = pipe.receiving = None
            pipe._say(3, 0x200C, pipe.last)
            pipe.stalled.add("out")
        return real(data, seconds)
    pipe.write = write
    with pytest.raises(QuireError, match="is full"):
        d.send(book(tmp_path, bytes(500_000)), NAME, quiet)
    pipe.write = real
    assert d.list_books() == [] and not d.session.dead


def test_a_kindle_that_stops_answering_does_not_hold_things_up(tmp_path):
    disk, pipe, d = plug()
    disk.add("a.azw3", disk.documents, data=b"1")
    pipe.silent = True
    began = time.monotonic()
    for ask in (d.list_books, d.space, d.clippings, lambda: d.send(book(tmp_path, b"1"), NAME, quiet)):
        with pytest.raises(QuireError, match="stopped responding"):
            ask()
    assert d.thumbnail("t.jpg", b"1") is False
    d.close()
    assert time.monotonic() - began < 6 and pipe.closed


def test_unplugged_half_way_through_replacing_a_book(tmp_path):
    disk, pipe, d = plug()
    d.send(book(tmp_path, b"old"), NAME, quiet)
    disk.fail_after = 200_000
    with pytest.raises(QuireError, match="disconnected.*already been removed"):
        d.send(book(tmp_path, bytes(900_000)), NAME, quiet)
    d.close()
    disk.fail_after = None
    disk, _, d = plug(disk)
    d.send(book(tmp_path, b"new"), NAME, quiet)
    assert books_on(disk) == {NAME: b"new"}


def test_a_locked_kindle_keeps_its_connection(tmp_path):
    disk, pipe, d = plug()
    disk.add("a.azw3", disk.documents, data=b"1")
    (b,) = d.list_books()
    disk.locked = True
    for ask in (d.list_books, d.space, lambda: d.fetch(b.id, tmp_path / "x", quiet), lambda: d.send(book(tmp_path, b"1"), NAME, quiet)):
        with pytest.raises(NotReady, match="Unlock"):
            ask()
    disk.locked = False
    assert len(d.list_books()) == 1 and not d.session.dead


def test_left_over_connections_and_answers():
    disk, pipe, d = plug(already_open=True)  # Quire, or macOS's photo import, stopped without saying goodbye
    assert d.space() == (10 ** 9, 16 * 10 ** 9)
    pipe._say(2, 0x1008, 77, b"old news")
    pipe._say(3, 0x2001, 77)
    assert d.list_books() == [] and d.space()[0] == 10 ** 9


@pytest.mark.parametrize("answer", [b"", b"\x05\0\0\0\1\0\1\x20\0\0\0\0", b"\xff" * 12, bytes(range(64)), b"\x0c\0\0\0\7\0\1\x20\0\0\0\0"])
def test_nonsense_from_a_device_is_an_error(answer):
    disk, pipe, d = plug()
    pipe._arrived = lambda whole: pipe.waiting.append(answer)
    with pytest.raises(QuireError):
        d.list_books()


def test_an_answer_cut_short_inside_is_an_error():
    disk, pipe, d = plug()
    pipe._do = lambda code, number, params, data: pipe._say(2, code, number, struct.pack("<I", 10 ** 9)) or 0x2001
    with pytest.raises(QuireError):
        d.list_books()


# -- finding one ----------------------------------------------------------------------------
class Port:
    """libusb, as pyusb sees it, with a pretend Kindle plugged in."""

    intr_write = intr_read = iso_write = iso_read = None

    def __init__(self):
        self.plugged, self.held = [], {}
        self.claims = self.resets = 0

    def device(self, disk, address=2, product=0x9981, name="Kindle Paperwhite", serial="G000X", interface=0xFF, events=True, vendor=0x1949):
        d = SimpleNamespace(disk=disk, address=address, product=product, name=name, serial=serial, interface=interface, events=events, vendor=vendor,
                            pipe=FakePipe(disk))
        self.plugged.append(d)
        return d

    def _check(self, d):
        import usb.core
        if d not in self.plugged:
            raise usb.core.USBError("gone", -4, errno.ENODEV)

    def _pass(self, action, *args):
        import usb.core
        try:
            return action(*args)
        except MtpError as e:
            code = {"gone": errno.ENODEV, "stall": errno.EPIPE, "slow": errno.ETIMEDOUT}[e.kind]
            raise (usb.core.USBTimeoutError if e.kind == "slow" else usb.core.USBError)(e.kind, -1, code) from None

    def enumerate_devices(self):
        return iter(list(self.plugged))

    def get_parent(self, d):
        return None

    def get_device_descriptor(self, d):
        return SimpleNamespace(bLength=18, bDescriptorType=1, bcdUSB=0x200, bDeviceClass=0, bDeviceSubClass=0, bDeviceProtocol=0,
                               bMaxPacketSize0=64, idVendor=d.vendor, idProduct=d.product, bcdDevice=0x223, iManufacturer=1, iProduct=2,
                               iSerialNumber=3, bNumConfigurations=1, address=d.address, bus=1, port_number=1, port_numbers=(1,), speed=3)

    def get_configuration_descriptor(self, d, n):
        if n:
            raise IndexError
        return SimpleNamespace(bLength=9, bDescriptorType=2, wTotalLength=39, bNumInterfaces=1, bConfigurationValue=1, iConfiguration=0,
                               bmAttributes=0xC0, bMaxPower=50, extra_descriptors=[])

    def get_interface_descriptor(self, d, n, alt, config):
        if n or alt:
            raise IndexError
        return SimpleNamespace(bLength=9, bDescriptorType=4, bInterfaceNumber=0, bAlternateSetting=0, bNumEndpoints=2 + d.events,
                               bInterfaceClass=d.interface, bInterfaceSubClass=0xFF, bInterfaceProtocol=0, iInterface=4, extra_descriptors=[])

    def get_endpoint_descriptor(self, d, e, n, alt, config):
        address, kind, size = [(0x81, 2, 512), (0x01, 2, 512), (0x82, 3, 28)][:2 + d.events][e]
        return SimpleNamespace(bLength=7, bDescriptorType=5, bEndpointAddress=address, bmAttributes=kind, wMaxPacketSize=size, bInterval=6,
                               bRefresh=0, bSynchAddress=0, extra_descriptors=[])

    def open_device(self, d):
        self._check(d)
        return d

    def close_device(self, d):
        pass

    def get_configuration(self, d):
        return 1

    def claim_interface(self, d, n):
        import usb.core
        self._check(d)
        self.claims += 1
        if self.held.get(id(d)):
            raise usb.core.USBError("Access denied (insufficient permissions)", -3, errno.EACCES)

    def release_interface(self, d, n):
        self._check(d)

    def reset_device(self, d):
        self.resets += 1

    def bulk_write(self, d, end, interface, data, timeout):
        self._check(d)
        assert end == 0x01 and data.buffer_info()[0], "libusb needs an address, even for nothing"
        return self._pass(d.pipe.write, data.tobytes(), timeout / 1000)

    def bulk_read(self, d, end, interface, buffer, timeout):
        self._check(d)
        assert end == 0x81
        got = self._pass(d.pipe.read, len(buffer), timeout / 1000)
        for i in range(0, len(got)):
            buffer[i] = got[i]
        return len(got)

    def clear_halt(self, d, end):
        if end == 0x81:
            self._pass(d.pipe.clear)

    def ctrl_transfer(self, d, kind, request, value, index, data, timeout):
        self._check(d)
        if (kind, request) == (0x21, 0x64):
            code, number = struct.unpack("<HI", data.tobytes())
            assert code == 0x4001
            self._pass(d.pipe.cancel, number)
            return 6
        if (kind, request) == (0xA1, 0x67):
            answer = struct.pack("<HH", 4, 0x2019 if self._pass(d.pipe.busy) else 0x2001)
        else:
            assert (kind, request, value >> 8) == (0x80, 6, 3)
            words = {0: None, 1: "Amazon", 2: d.name, 3: d.serial}[value & 0xFF]
            body = b"\x09\x04" if words is None else words.encode("utf-16-le")
            answer = bytes([len(body) + 2, 3]) + body
        for i, b in enumerate(answer):
            data[i] = b
        return len(answer)


@pytest.fixture
def port(monkeypatch):
    pytest.importorskip("usb")
    from quire.devices import usb as ours
    p = Port()
    p.scanner = ours.UsbScanner(p)
    p.owners = []
    monkeypatch.setattr(ours, "ask_ioreg", lambda: p.owners)
    monkeypatch.setattr(ours.signal, "SIGKILL", 9, raising=False)
    return p


def test_a_kindle_is_found_and_used_through_libusb(port, tmp_path):
    disk = Disk()
    port.device(disk)
    port.device(Disk(), address=3, product=0x0004, interface=8, events=False)  # an older Kindle, which is a disk
    port.device(Disk(), address=4, name="Fire", events=False)                 # debugging tools, not MTP
    (d,) = port.scanner.scan()
    assert d.name == "Kindle Paperwhite" and port.scanner.scan() == [d]
    data = os.urandom(2 * mtp_usb.CHUNK - 12)
    d.send(book(tmp_path, data), NAME, quiet)
    (b,) = d.list_books()
    d.fetch(b.id, tmp_path / "back", quiet)
    assert (tmp_path / "back").read_bytes() == data

    def stop(_):
        raise Cancelled
    with pytest.raises(Cancelled):
        d.send(book(tmp_path, bytes(900_000)), "other.azw3", stop)
    assert len(d.list_books()) == 1
    unplugged = port.plugged.pop(0)
    with pytest.raises(QuireError, match="disconnected"):
        d.list_books()
    assert port.scanner.scan() == []
    unplugged.address, unplugged.pipe = 9, FakePipe(disk)
    port.plugged.append(unplugged)
    (again,) = port.scanner.scan()
    assert again is not d and again.id == d.id  # the same Kindle, on whichever port
    assert port.resets == 0  # a 2024 Kindle would leave until it was plugged in again


def test_other_amazon_devices_are_left_alone(port):
    port.device(Disk(), product=0x0012, name="Fire").disk.model = "KFTUWI"
    assert port.scanner.scan() == [] and not port.scanner.troubled
    claims = port.claims
    assert port.scanner.scan() == [] and port.claims == claims


def tree(who, vendor=0x1949, more=()):
    held = {"IOObjectClass": "IOUSBHostInterface", "UsbExclusiveOwner": who}
    return [{"idVendor": 0x05AC, "IORegistryEntryChildren": [
        {"idVendor": vendor, "idProduct": 0x9981, "IORegistryEntryChildren": [{"x": 1, "IORegistryEntryChildren": [held]}]}, *more]}]


def test_another_program_has_the_kindle(port, monkeypatch):
    from quire.devices import usb as ours
    killed = []
    monkeypatch.setattr(ours.os, "kill", lambda *a: killed.append(a))
    d = port.device(Disk())
    port.held[id(d)] = True
    for owner, said in ((tree("pid 77, Brave Browser"), "Brave Browser is using"), ([], "Another program is using")):
        port.owners = owner
        port.scanner.failed.clear()
        assert port.scanner.scan() == []
        ((_, trouble),) = port.scanner.troubled.items()
        assert said in trouble["problem"] and "plug it back in" in trouble["problem"]
    assert not killed
    port.held.clear()
    port.scanner.failed.clear()
    (k,) = port.scanner.scan()
    assert k.id == trouble["id"] and not port.scanner.troubled


def test_macos_photo_import_is_asked_to_let_go_once(port, monkeypatch):
    from quire.devices import usb as ours
    killed = []
    d = port.device(Disk())

    def kill(pid, how):
        killed.append((pid, how))
        port.held.pop(id(d), None)
    monkeypatch.setattr(ours.os, "kill", kill)
    port.held[id(d)], port.owners = True, tree("pid 934, ptpcamerad")
    d.pipe.already_open = True
    assert len(port.scanner.scan()) == 1 and killed == [(934, ours.signal.SIGTERM)]

    port.scanner.forget(port.scanner.scan()[0])  # it came back and took it again: say so, don't fight
    port.held[id(d)] = True
    assert port.scanner.scan() == [] and len(killed) == 1
    assert "photo import is using" in port.scanner.troubled.popitem()[1]["problem"]

    port.plugged.clear()
    port.scanner.scan()
    d = port.device(Disk(), address=8)
    camera = {"idVendor": 0x04A9, "IORegistryEntryChildren": [{"UsbExclusiveOwner": "pid 934, ptpcamerad"}]}
    port.held[id(d)], port.owners = True, tree("pid 934, ptpcamerad", more=[camera])
    assert port.scanner.scan() == [] and len(killed) == 1  # photos may be coming in from a camera


def test_a_kindle_through_the_manager(port, monkeypatch):
    from quire.devices.manager import DeviceManager
    disk = Disk()
    d = port.device(disk)
    m = DeviceManager(interval=0.05)
    try:
        m.on_thread(lambda: setattr(m, "_mtp", port.scanner))
        ready = []
        m.watch(ready.append)

        def until(test):
            end = time.monotonic() + 5
            while not test():
                assert time.monotonic() < end, m.list()
                time.sleep(0.02)
        disk.locked = True
        until(lambda: m.list() and "Unlock" in m.list()[0].get("problem", ""))
        session = next(iter(port.scanner.sessions.values()))
        disk.locked = False
        until(lambda: ready)
        assert next(iter(port.scanner.sessions.values())) is session  # unlocked, still the same connection
        d.pipe.unplugged = True
        until(lambda: m.list() and m.list()[0].get("problem"))
        d.pipe = FakePipe(disk)
        port.scanner.failed.clear()
        until(lambda: port.scanner.failed.clear() or (m.list() and not m.list()[0].get("problem")))
        assert m.call(m.list()[0]["id"], lambda x: x.list_books()) == []
        monkeypatch.setattr(sys, "platform", "darwin")  # nothing of Windows' to tidy up
    finally:
        m.close()
    assert d.pipe.closed is False or not d.pipe.session


def test_a_reader_whose_disk_does_not_open_is_mentioned(port, monkeypatch):
    from quire.devices import manager
    now = [100.0]
    monkeypatch.setattr(manager, "time", SimpleNamespace(monotonic=lambda: now[0]))
    m = manager.DeviceManager(interval=0, mtp=False, drives=False)
    m.close()
    said = lambda *opened: [(t["name"], t["problem"]) for t in m._unopened(port.scanner.disks, set(opened))]  # noqa: E731
    kindle = port.device(Disk(), product=0x0004, interface=8, events=False)
    port.device(Disk(), address=3, product=0x4228, vendor=0x2237, interface=8, events=False)
    port.device(Disk(), address=4, product=0x1234, vendor=0x0781, interface=8, events=False)  # somebody's memory stick
    port.device(Disk(), address=5, name="Fire", events=False)
    assert port.scanner.scan() == [] and sorted(port.scanner.disks.values()) == ["kindle", "kobo"] and not port.claims
    assert said() == []  # the computer gets a moment
    now[0] += 13
    assert [n for n, _ in said("kobo")] == ["Kindle"] and "hasn't opened" in said("kobo")[0][1]
    assert said("kindle") == [] and said() == []  # both have been open, so they were ejected since
    port.plugged.remove(kindle)
    port.scanner.scan()
    said()
    kindle.address = 9
    port.plugged.append(kindle)
    port.scanner.scan()
    assert said() == []
    now[0] += 13
    assert [n for n, _ in said()] == ["Kindle"]


# -- on a real Mac ------------------------------------------------------------------------------
@mac
def test_the_usb_library_loads_and_an_empty_port_is_quick():
    from quire.devices import usb as ours
    s = ours.UsbScanner()
    for _ in range(5):
        began = time.monotonic()
        found = s.scan()
        assert time.monotonic() - began < 2
        if not os.environ.get("QUIRE_REAL_DEVICES"):
            assert found == [] and not s.troubled


@mac
def test_ioreg_answers_in_the_shape_expected():
    from quire.devices import usb as ours
    began = time.monotonic()
    got = ours.ask_ioreg()
    assert isinstance(got, list) and isinstance(ours.holders(got), list) and time.monotonic() - began < 5


@mac
def test_the_manager_starts_with_mtp_on_a_mac():
    from quire.devices.manager import DeviceManager
    m = DeviceManager(mtp=True, drives=True)
    try:
        assert m.scanned.wait(10) and m.mtp_error == "" and m._mtp is not None
    finally:
        m.close()
    assert not m._thread.is_alive()
