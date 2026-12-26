"""The words in a picture, read by the recogniser that comes with Windows. Nothing goes online."""
from __future__ import annotations

import ctypes
import logging
import sys
import time
from ctypes import POINTER, byref, c_int, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

from PIL import Image

from ..images import KINDS
from ._com import ask, call, free, guid, make, start

log = logging.getLogger("quire")
GREY, LARGEST = 62, 2400


def _factory(name: str, interface: str):
    base, text = ctypes.windll.combase, c_void_p()
    base.WindowsCreateString(c_wchar_p(name), len(name), byref(text))
    try:
        return make(base.RoGetActivationFactory, text, guid(interface))
    finally:
        base.WindowsDeleteString(text)


def read(path: Path) -> str:
    """The words in the picture, or "" when Windows can't read it."""
    if sys.platform != "win32":
        return ""
    try:
        with Image.open(path, formats=KINDS) as im:
            im = im.convert("L")
            im.thumbnail((LARGEST, LARGEST))
            dots, width, height = im.tobytes(), im.width, im.height
        base = ctypes.windll.combase
        start()
    except (OSError, AttributeError, ValueError):
        return ""
    held = []
    try:
        def keep(thing):
            held.append(thing)
            return thing
        engine = keep(ask(keep(_factory("Windows.Media.Ocr.OcrEngine", "5bffa85a-3384-3540-9940-699120d428a8")), 10))
        if not engine:  # no reading pack for any of the person's languages
            return ""
        buffer = keep(ask(keep(_factory("Windows.Security.Cryptography.CryptographicBuffer", "320b7e22-3cb0-4cdf-8663-1d28910065eb")), 9,
                          (c_uint32, len(dots)), (ctypes.c_char_p, dots)))
        bitmap = keep(ask(keep(_factory("Windows.Graphics.Imaging.SoftwareBitmap", "df0385db-672f-4a9d-806e-c2442f343e86")), 9,
                          (c_void_p, buffer), (c_int, GREY), (c_int, width), (c_int, height)))
        work = keep(ask(engine, 6, (c_void_p, bitmap)))
        info, state, end = keep(ask(work, 0, (c_void_p, guid("00000036-0000-0000-c000-000000000046")))), c_int(0), time.monotonic() + 20
        while True:
            call(info, 7, (POINTER(c_int), byref(state)))
            if state.value or time.monotonic() > end:
                break
            time.sleep(.02)
        if state.value != 1:
            return ""
        text, size = ask(keep(ask(work, 8)), 8), c_uint32()
        base.WindowsGetStringRawBuffer.restype = c_wchar_p
        try:
            return base.WindowsGetStringRawBuffer(text, byref(size)) or ""
        finally:
            base.WindowsDeleteString(text)
    except (OSError, AttributeError):
        log.info("the words in a picture couldn't be read", exc_info=True)
        return ""
    finally:
        free(*reversed(held))
