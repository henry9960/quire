"""Passwords in the Mac's login Keychain, asked for directly so that no other program sees them."""
from __future__ import annotations

import ctypes
import queue
import threading
from functools import cache

from .util import QuireError

PATIENCE = 120  # seconds for somebody to answer the Mac's own question about the Keychain
MISSING, REFUSED, LOCKED = -25300, (-128, -25293), (-25308, -25307, -25315, -25294)


@cache
def _frameworks():
    folder = "/System/Library/Frameworks/"
    cf, sec = (ctypes.CDLL(f"{folder}{n}.framework/{n}") for n in ("CoreFoundation", "Security"))
    ref, size = ctypes.c_void_p, ctypes.c_long
    for call, gives, takes in (
            (cf.CFStringCreateWithBytes, ref, (ref, ctypes.c_char_p, size, ctypes.c_uint32, ctypes.c_bool)),
            (cf.CFDataCreate, ref, (ref, ctypes.c_char_p, size)), (cf.CFDataGetLength, size, (ref,)), (cf.CFDataGetBytePtr, ref, (ref,)),
            (cf.CFDictionaryCreate, ref, (ref, ctypes.POINTER(ref), ctypes.POINTER(ref), size, ref, ref)), (cf.CFRelease, None, (ref,)),
            (sec.SecItemAdd, ctypes.c_int32, (ref, ref)), (sec.SecItemUpdate, ctypes.c_int32, (ref, ref)),
            (sec.SecItemDelete, ctypes.c_int32, (ref,)), (sec.SecItemCopyMatching, ctypes.c_int32, (ref, ref))):
        call.restype, call.argtypes = gives, takes
    return cf, sec


class _Words:
    """Dictionaries in the form the Keychain takes, which are let go at the end of the `with`."""

    def __enter__(self):
        self.cf, self.sec = _frameworks()
        self.made = []
        return self

    def __exit__(self, *_):
        for thing in reversed(self.made):
            self.cf.CFRelease(thing)

    def name(self, text: str) -> int:
        return ctypes.c_void_p.in_dll(self.cf if text.startswith("kCF") else self.sec, text).value

    def value(self, v) -> int:
        if v is True:
            return self.name("kCFBooleanTrue")
        if isinstance(v, str) and v.startswith("kSec"):
            return self.name(v)
        raw = v if isinstance(v, bytes) else v.encode("utf-8")
        self.made.append(self.cf.CFDataCreate(None, raw, len(raw)) if isinstance(v, bytes) else
                         self.cf.CFStringCreateWithBytes(None, raw, len(raw), 0x08000100, False))
        return self.made[-1]

    def book(self, **what) -> int:
        many = ctypes.c_void_p * len(what)
        keys, values = many(*(self.name("kSec" + k) for k in what)), many(*map(self.value, what.values()))
        kinds = (ctypes.addressof(ctypes.c_char.in_dll(self.cf, f"kCFTypeDictionary{k}CallBacks")) for k in ("Key", "Value"))
        self.made.append(self.cf.CFDictionaryCreate(None, keys, values, len(what), *kinds))
        return self.made[-1]

    def item(self, target: str, **more) -> int:
        return self.book(Class="kSecClassGenericPassword", AttrService=target, **more)


def _ask(work, seconds: float | None = None):
    """Do some work with the Keychain. The Mac may put up a question that nobody answers, and Quire must not stop for that."""
    done: queue.SimpleQueue = queue.SimpleQueue()

    def run():
        try:
            with _Words() as w:
                done.put(work(w))
        except Exception as e:  # noqa: BLE001 - handed to whoever asked
            done.put(e)
    threading.Thread(target=run, daemon=True, name="keychain").start()
    try:
        found = done.get(timeout=seconds or PATIENCE)
    except queue.Empty as e:
        raise QuireError("Your Mac asked about its Keychain and got no answer. Try again, type your Mac's password when it asks, and choose Always Allow.") from e
    if isinstance(found, Exception):
        raise found
    return found


def _check(status: int) -> None:
    if status in REFUSED:
        raise QuireError("Your Mac didn't let Quire use its Keychain. Try again, and choose Always Allow when it asks.")
    if status in LOCKED:
        raise QuireError("Your Mac's Keychain is locked. Open the Keychain Access app, unlock the login keychain, then try again.")
    if status:
        raise QuireError(f"Your Mac's Keychain couldn't be used (error {status}). Try again.")


def save(user: str, password: str, target: str) -> None:
    new = {"AttrAccount": user, "AttrLabel": target, "ValueData": password.encode("utf-8")}

    def work(w):
        # Putting nothing in place of a password leaves the old one there, so that one goes first.
        status = w.sec.SecItemUpdate(w.item(target), w.book(**new)) if password else w.sec.SecItemDelete(w.item(target)) or MISSING
        return w.sec.SecItemAdd(w.item(target, **new), None) if status == MISSING else status
    _check(_ask(work))


def load(target: str) -> str | None:
    def work(w):
        found = ctypes.c_void_p()
        status = w.sec.SecItemCopyMatching(w.item(target, ReturnData=True), ctypes.byref(found))
        if not found:
            return status, b""
        w.made.append(found.value)
        return status, ctypes.string_at(w.cf.CFDataGetBytePtr(found), w.cf.CFDataGetLength(found))
    status, data = _ask(work)
    if status == MISSING:
        return None
    _check(status)
    return data.decode("utf-8")


def has(target: str) -> bool:
    """Whether there is a password, without reading it. Only reading it makes the Mac ask for permission."""
    try:
        return _ask(lambda w: w.sec.SecItemCopyMatching(w.item(target, ReturnAttributes=True), None), 5) == 0
    except QuireError:
        return False


def forget(target: str) -> None:
    status = _ask(lambda w: w.sec.SecItemDelete(w.item(target)))
    if status != MISSING:
        _check(status)
