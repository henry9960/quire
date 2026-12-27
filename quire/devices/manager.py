"""Owns the one thread that talks to devices, and keeps an up-to-date list of them."""
from __future__ import annotations

import logging
import queue
import sys
import threading
import time
from concurrent.futures import Future
from concurrent.futures import TimeoutError as Late

from ..util import QuireError
from . import storage
from .base import Device, NotReady

log = logging.getLogger("quire")


OPENING = 12  # seconds that a computer may take to open a reader's disk before something is said about it


class DeviceManager:
    def __init__(self, folders=lambda: [], interval: float = 3.0, mtp: bool = True, drives: bool = True):
        self._folders, self._interval, self._want_mtp, self._want_drives = folders, interval, mtp, drives
        self._queue: queue.Queue = queue.Queue()
        self._devices: dict[str, Device] = {}
        self._snapshot: list[dict] = []
        self._stop = threading.Event()
        self.scanned = threading.Event()
        self.mtp_error = ""
        self._since: dict[str, float] = {}  # when each reader's disk was first seen on USB, or 0 once it has opened
        self._busy_with = ""  # the device a transfer is running on
        self._on_ready = None
        self._ready: set[str] = set()  # Kindles that on_ready has been told about
        self._thread = threading.Thread(target=self._run, name="devices", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        self._start_mtp()
        due = 0.0
        while not self._stop.is_set():
            try:
                work, future = self._queue.get(timeout=max(0.05, due - time.monotonic()))
            except queue.Empty:
                try:
                    self._scan()
                except Exception:  # this thread serves every device, so it has to survive
                    log.exception("the device scan failed")
                due = time.monotonic() + self._interval
                continue
            if work is None:
                break
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(work())
                except BaseException as e:
                    future.set_exception(e)
            work = future = None  # an error remembers its frames, and with them any open device stream
            due = min(due, time.monotonic() + self._interval)
        if self._mtp:
            for d in list(self._mtp.sessions.values()):
                d.close()
            self._devices.clear()
            self._mtp = None
            if sys.platform != "win32":
                return
            import gc
            import comtypes
            gc.collect()
            comtypes.CoUninitialize()

    def _start_mtp(self) -> None:
        self._mtp = None
        if sys.platform not in ("win32", "darwin") or not self._want_mtp:
            return
        try:
            if sys.platform == "darwin":
                from .usb import UsbScanner
                self._mtp = UsbScanner()
                return
            sys.coinit_flags = 0  # multithreaded, so no message pump is needed
            import comtypes
            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            from .mtp import MtpScanner
            self._mtp = MtpScanner()
        except Exception as e:
            log.exception("MTP support is unavailable")
            self.mtp_error = f"Newer Kindles can't be detected on this computer ({e})."

    def _scan(self) -> None:
        found: list[Device] = []
        try:
            found += storage.scan() if self._want_drives else []
        except Exception:
            log.exception("drive scan failed")
        if self._mtp:
            try:
                found += self._mtp.scan()
            except Exception:
                log.exception("MTP scan failed")
        for path in self._folders():
            try:
                device = storage.folder_device(path)
                if device.root.is_dir():
                    found.append(device)
            except OSError:  # a share that is offline or a card pulled at the wrong moment
                continue
        fresh = {}
        for d in found:
            fresh[d.id] = self._devices[d.id] if d.connection != "mtp" and d.id in self._devices else d
        self._devices = fresh
        views = []
        for d in list(fresh.values()):
            try:
                views.append(d.describe())
            except Exception as e:
                if d.connection == "mtp" and self._mtp and not isinstance(e, NotReady):
                    self._mtp.forget(d)  # the next scan opens a fresh connection
                    self._devices.pop(d.id, None)
                views.append({"id": d.id, "name": d.name, "profile": d.profile, "connection": d.connection, "free": 0,
                              "total": 0, "can_eject": False,
                              "problem": str(e) if isinstance(e, QuireError) else "The device isn't responding. Unlock it."})
        if self._mtp:
            views += [t for t in self._mtp.troubled.values() if t["id"] not in fresh]
            views += self._unopened(getattr(self._mtp, "disks", {}), {d.profile for d in found if d.connection == "usb"})
        self._snapshot = views
        self.scanned.set()
        self._announce()

    def _unopened(self, plugged: dict[str, str], opened: set[str]) -> list[dict]:
        """Readers that are on USB as a disk, but whose disk the computer hasn't opened. One that was ejected is left in peace."""
        now = time.monotonic()
        self._since = {key: 0 if kind in opened else self._since.get(key, now) for key, kind in plugged.items()}
        return [{"id": f"usb-{abs(hash(key)):x}", "name": plugged[key].title(), "profile": plugged[key], "connection": "usb", "free": 0, "total": 0,
                 "can_eject": False, "problem": f"Your {plugged[key].title()} is plugged in, but its disk hasn't opened. Unlock it, then unplug the "
                 "cable and plug it back in."} for key, since in self._since.items() if since and now - since > OPENING]

    def watch(self, on_ready) -> None:
        """Call on_ready(device id) each time a Kindle or Kobo is plugged in or unlocked, and for any that is here already."""
        def begin():
            self._on_ready = on_ready
            self._announce()
        self._queue.put((begin, Future()))

    def _announce(self) -> None:
        if not self._on_ready:
            return
        ready = {d["id"] for d in self._snapshot if d["profile"] in ("kindle", "kobo") and not d.get("problem")}
        new, self._ready = ready - self._ready, ready
        for device_id in new:
            try:
                self._on_ready(device_id)
            except Exception:
                log.exception("a newly connected Kindle couldn't be synced")

    def list(self) -> list[dict]:
        return self._snapshot

    def rescan(self) -> None:
        try:
            self.on_thread(self._scan, patience=2)
        except QuireError:
            pass  # busy copying; the regular scan follows

    def connected(self, device_id: str) -> bool:
        return any(d["id"] == device_id and not d.get("problem") for d in self._snapshot)

    def on_thread(self, work, patience: float | None = None):
        """Run work() on the device thread and wait for its result.

        With `patience`, give up if the thread is still busy with something else after that many seconds,
        so that a long copy can't hold up the rest of the app.
        """
        if threading.current_thread() is self._thread:
            return work()
        if self._stop.is_set() or not self._thread.is_alive():
            raise QuireError("Quire is closing." if self._stop.is_set() else "Quire lost touch with your devices. Start it again.")
        if patience is not None and self._busy_with:
            raise QuireError(f"Quire is copying to or from {self._busy_with}. Try again when it finishes.")
        future: Future = Future()
        self._queue.put((work, future))
        end = None if patience is None else time.monotonic() + patience
        while True:
            try:
                return future.result(1.0 if end is None else max(0.05, min(1.0, end - time.monotonic())))
            except Late:
                if future.done():  # work() itself raised a timeout
                    raise
                if self._stop.is_set() or not self._thread.is_alive():
                    raise QuireError("Quire is closing.") from None
                if end is not None and time.monotonic() >= end:
                    if future.cancel():
                        raise QuireError("The device is busy. Try again in a moment.") from None
                    end = None  # it has started, so see it through

    def call(self, device_id: str, action, transfer: bool = False):
        """Run action(device) on the device thread. Transfers wait their turn; everything else gives up soon."""
        def work():
            device = self._devices.get(device_id)
            if device is None:
                raise QuireError("That device is no longer connected.")
            self._busy_with = device.name if transfer else ""
            try:
                return action(device)
            except OSError as e:
                raise QuireError(f"{device.name} was disconnected or reported a problem ({e.strerror or e}).") from e
            except QuireError as e:
                if device.connection == "mtp" and self._mtp and not isinstance(e, NotReady):
                    try:
                        device.space()
                    except Exception:
                        self._mtp.forget(device)
                        self._devices.pop(device_id, None)
                raise
            finally:
                self._busy_with = ""
        return self.on_thread(work, None if transfer else 2)

    def close(self) -> None:
        self._stop.set()
        self._queue.put((None, None))
        self._thread.join(timeout=4)
