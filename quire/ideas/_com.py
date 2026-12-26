"""Calling Windows objects by the number of each method, for the parts of Windows that comtypes can't describe."""
from __future__ import annotations

import ctypes
from ctypes import byref, c_void_p, c_wchar_p
from functools import cache


@cache
def start() -> None:
    """Let every thread use Windows objects, for as long as Quire runs. A thread that already does, in either of the two modes,
    keeps its own, so this can't fail with "Cannot change thread mode", and no object can outlive what it needs."""
    call_it = ctypes.windll.ole32.CoIncrementMTAUsage
    call_it.restype = ctypes.HRESULT
    call_it(byref(c_void_p()))


def guid(text: str):
    raw = (ctypes.c_ubyte * 16)()
    ctypes.windll.ole32.CLSIDFromString(c_wchar_p("{" + text + "}"), raw)
    return raw


def call(thing, index: int, *args: tuple) -> None:
    """Method number `index` of an object, with (type, value) pairs. Raises OSError when it fails."""
    ctypes.WINFUNCTYPE(ctypes.HRESULT, *(t for t, _ in args))(index, "call")(thing, *(v for _, v in args))


def ask(thing, index: int, *args: tuple) -> c_void_p:
    """The same for a method that hands back an object, or 0 for none."""
    found = c_void_p()
    call(thing, index, *args, (c_void_p, byref(found)))
    return found


def make(function, *args) -> c_void_p:
    """The object that a Windows function hands back in its last argument."""
    found = c_void_p()
    function.restype = ctypes.HRESULT
    function(*args, byref(found))
    return found


def free(*things) -> None:
    for thing in things:
        if thing:
            ctypes.WINFUNCTYPE(ctypes.c_ulong)(2, "Release")(thing)
