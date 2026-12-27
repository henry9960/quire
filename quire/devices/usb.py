"""Finds newer Kindles on a Mac's USB ports and carries packets to and from them, with libusb."""
from __future__ import annotations

import array
import logging
import os
import plistlib
import re
import signal
import struct
import subprocess
import time
from errno import EACCES, EBUSY, EPIPE

import usb.core
import usb.util

from .mtp_usb import MtpError, Session, UsbKindle, friendly
from .portable import Scanner

AMAZON, KOBO = 0x1949, 0x2237
# The part of macOS that fetches photos. It runs as the person, comes back by itself, and takes whatever could be a camera.
PHOTOS = {"ptpcamerad", "PTPCamera"}
log = logging.getLogger("quire")


def failure(e: Exception) -> MtpError:
    if isinstance(e, usb.core.USBTimeoutError):
        return MtpError("slow")
    return MtpError({EPIPE: "stall", EACCES: "held", EBUSY: "held"}.get(getattr(e, "errno", None), "gone"))


class Pipe:
    """The three ends of a Kindle's MTP interface, for Session."""

    def __init__(self, device, interface, into, out):
        self.device, self.interface, self.into, self.out = device, interface, into.bEndpointAddress, out.bEndpointAddress
        self.packet = into.wMaxPacketSize & 0x7FF
        self.nothing = array.array("B", b"x")
        self.nothing.pop()  # an empty buffer that still has an address, which libusb needs

    @staticmethod
    def _do(action, *args):
        try:
            return action(*args)
        except (usb.core.USBError, NotImplementedError) as e:
            raise failure(e) from e

    def write(self, data, seconds: float) -> int:
        return self._do(self.device.write, self.out, array.array("B", data) if len(data) else self.nothing, int(seconds * 1000))

    def read(self, size: int, seconds: float) -> bytes:
        return self._do(self.device.read, self.into, size, int(seconds * 1000)).tobytes()

    def clear(self) -> None:
        for end in (self.into, self.out):
            self._do(self.device.clear_halt, end)

    def cancel(self, number: int) -> None:
        self._do(self.device.ctrl_transfer, 0x21, 0x64, 0, self.interface, struct.pack("<HI", 0x4001, number), 2000)

    def busy(self) -> bool:
        """Whether it is still tidying up after a cancel."""
        try:
            said = self._do(self.device.ctrl_transfer, 0xA1, 0x67, 0, self.interface, 64, 2000).tobytes()
        except MtpError as e:
            if e.kind != "stall":
                raise
            return False  # it doesn't know the question
        return len(said) >= 4 and struct.unpack_from("<H", said, 2)[0] == 0x2019

    def close(self) -> None:
        for step in (lambda: usb.util.release_interface(self.device, self.interface), lambda: usb.util.dispose_resources(self.device)):
            try:
                step()
            except (usb.core.USBError, NotImplementedError):
                pass


def mtp_interface(device):
    """(interface number, bulk in, bulk out) of the part that speaks MTP, or None. Asks the device nothing."""
    for config in device:
        for i in config:
            ends = {(usb.util.endpoint_type(e.bmAttributes), usb.util.endpoint_direction(e.bEndpointAddress)): e for e in i}
            into, out = ((usb.util.ENDPOINT_TYPE_BULK, way) for way in (usb.util.ENDPOINT_IN, usb.util.ENDPOINT_OUT))
            events = (usb.util.ENDPOINT_TYPE_INTR, usb.util.ENDPOINT_IN)
            if i.bInterfaceClass in (6, 0xFF) and i.bAlternateSetting == 0 and into in ends and out in ends and events in ends:
                return i.bInterfaceNumber, ends[into], ends[out]
        break  # Kindles have one configuration, and it is already the active one
    return None


def is_disk(device) -> bool:
    """Whether it shows itself as a disk, as older Kindles and every Kobo do. macOS opens those. Asks the device nothing."""
    return any(i.bInterfaceClass == 8 for config in device for i in config)


def holders(tree: list) -> list[tuple[int, int, str]]:
    """(the device's vendor, process, program) for everything on USB that a program has to itself, from ioreg's answer."""
    out = []

    def walk(node, vendor):
        vendor = node.get("idVendor", vendor)
        m = re.match(r"pid (\d+), (.+)", str(node.get("UsbExclusiveOwner", "")))
        if m:
            out.append((vendor, int(m.group(1)), m.group(2)))
        for below in node.get("IORegistryEntryChildren", []):
            walk(below, vendor)
    for node in tree:
        walk(node, 0)
    return sorted(set(out))


def ask_ioreg() -> list:
    try:
        got = subprocess.run(["/usr/sbin/ioreg", "-a", "-l", "-r", "-c", "IOUSBHostDevice"], capture_output=True, timeout=5).stdout
        return plistlib.loads(got) if got.strip() else []
    except (OSError, subprocess.SubprocessError, ValueError, plistlib.InvalidFileException):
        return []


class UsbScanner(Scanner):
    Failure = MtpError

    def __init__(self, backend=None):
        super().__init__()
        if backend is None:
            import libusb_package
            backend = libusb_package.get_libusb1_backend()
            if backend is None:
                raise RuntimeError("its USB library didn't load")
        self.backend = backend
        self.plugged: dict[str, object] = {}
        self.disks: dict[str, str] = {}  # readers that are plugged in as a disk, and whether each is a "kindle" or a "kobo"
        self.names: dict[str, tuple[str, str]] = {}
        self.asked: set[str] = set()  # Kindles that macOS's photo import has been asked to let go of

    def present(self):
        found, disks = {}, {}
        for d in usb.core.find(find_all=True, backend=self.backend, custom_match=lambda d: d.idVendor in (AMAZON, KOBO)):
            key = f"usb#vid_{d.idVendor:04x}&pid_{d.idProduct:04x}#{d.bus}-{d.address}"
            try:
                if key in self.plugged or d.idVendor == AMAZON and mtp_interface(d):
                    found[key] = self.plugged.get(key, d)
                elif key in self.disks or is_disk(d):
                    disks[key] = "kindle" if d.idVendor == AMAZON else "kobo"
            except (usb.core.USBError, NotImplementedError):  # pulled out while it was being looked at
                continue
        self.plugged, self.disks = found, disks
        self.names = {k: v for k, v in self.names.items() if k in found}
        self.asked &= set(found)
        return set(found)

    def _about(self, key: str) -> tuple[str, str]:
        """(what it calls itself, its serial number), as far as it says."""
        if key not in self.names:
            d, said = self.plugged[key], []
            for index in (d.iProduct, d.iSerialNumber):
                try:
                    said.append((usb.util.get_string(d, index) or "").strip("\0 ") if index else "")
                except (usb.core.USBError, NotImplementedError, ValueError):
                    said.append("")
            if not all(said):
                return said[0], said[1]  # ask again next time
            self.names[key] = said[0], said[1]
        return self.names[key]

    def label(self, key):
        return self._about(key)[0] or "Kindle"

    def identity(self, key):
        serial = self._about(key)[1]
        return f"{key.rpartition('#')[0]}#{serial}" if serial else key

    def connect(self, key, label):
        device = self.plugged[key]
        try:
            number, into, out = mtp_interface(device)
            self._claim(key, device, number)
        except (usb.core.USBError, NotImplementedError) as e:
            usb.util.dispose_resources(device)
            raise failure(e) from e
        except MtpError:
            usb.util.dispose_resources(device)
            raise
        pipe = Pipe(device, number, into, out)
        try:
            return UsbKindle(key, label, Session(pipe), self.identity(key))
        except BaseException:
            pipe.close()
            raise

    def _claim(self, key: str, device, number: int) -> None:
        try:
            return usb.util.claim_interface(device, number)
        except usb.core.USBError as e:
            if e.errno not in (EACCES, EBUSY):
                raise
        held = holders(ask_ioreg())
        mine = next(((pid, who) for vendor, pid, who in held if vendor == AMAZON), None)
        if mine is None:
            raise MtpError("held")
        pid, who = mine
        if who not in PHOTOS:
            raise MtpError("held", who=who)
        busy_elsewhere = any(p == pid and vendor != AMAZON for vendor, p, _ in held)  # photos may be coming in from a camera
        if key in self.asked or busy_elsewhere:
            raise MtpError("held", who="macOS's photo import")
        self.asked.add(key)
        if not self._let_go(pid, device, number):
            raise MtpError("held", who="macOS's photo import")
        log.info("macOS's photo import had the Kindle and let go of it")

    def _let_go(self, pid: int, device, number: int) -> bool:
        """End the photo import helper, which only has this Kindle, and take the Kindle before a new one starts."""
        for how in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.kill(pid, how)
            except ProcessLookupError:
                pass
            except OSError:  # someone else's, on a Mac with several people signed in
                return False
            end = time.monotonic() + 0.7
            while time.monotonic() < end:
                try:
                    usb.util.claim_interface(device, number)
                    return True
                except usb.core.USBError as e:
                    if e.errno not in (EACCES, EBUSY):
                        raise
                time.sleep(0.02)
        return False

    def model(self, device):
        return device.session.model

    def explain(self, e, name):
        return friendly(e, name)
