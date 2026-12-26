"""Windows' own offline voices, and a sound file to put them in. Nothing is installed and nothing goes online.

The voices are used through SAPI, which also takes the newer ones that Windows keeps in its OneCore list. Media Foundation
writes the MP3.
"""
from __future__ import annotations

import array
import ctypes
import locale
import logging
import sys
import wave
from concurrent.futures import ThreadPoolExecutor
from ctypes import POINTER, byref, c_longlong, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

from ..util import QuireError
from ._com import call, free, guid, make, start

log = logging.getLogger("quire")
BROKEN = "That Windows voice isn't working. Choose another in Design options, with Set up under Carry on walking."
LISTS = ("Speech_OneCore", "Speech")  # the better voices first
RATES = {16000: 18, 24000: 26}        # SAPI's numbers for 16-bit mono


# -- voices ----------------------------------------------------------------------------
def voices() -> list[dict]:
    """[{id, name, language}] of the voices on this computer, best first."""
    if sys.platform != "win32":
        return []
    import winreg
    out, names = [], set()
    for kind in LISTS:
        path = rf"SOFTWARE\Microsoft\{kind}\Voices\Tokens"
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as tokens:
                keys = [winreg.EnumKey(tokens, i) for i in range(winreg.QueryInfoKey(tokens)[0])]
        except OSError:
            continue
        for key in keys:
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{path}\{key}\Attributes") as a:
                    number, name = winreg.QueryValueEx(a, "Language")[0], winreg.QueryValueEx(a, "Name")[0]
                tag = locale.windows_locale[int(number.split(";")[0], 16)].replace("_", "-")
            except (OSError, KeyError, ValueError):
                continue
            name = name.replace("Microsoft ", "").replace(" Desktop", "")
            if (name, tag) not in names:  # an older copy of a voice that's already there
                names.add((name, tag))
                out.append({"id": rf"HKEY_LOCAL_MACHINE\{path}\{key}", "name": name, "language": tag})
    return out


def language_name(tag: str) -> str:
    """"Welsh" for cy or cy-GB."""
    try:
        buf = ctypes.create_unicode_buffer(200)
        if ctypes.windll.kernel32.GetLocaleInfoEx(tag, 0x1001, buf, 200):
            return buf.value
    except (AttributeError, OSError):
        pass
    return tag


# Two threads using SAPI at once bring the whole of Quire down, so this one does all the talking.
_mouth = ThreadPoolExecutor(1, thread_name_prefix="voice")


class Speaker:
    """One voice: with Speaker(...) as s: s.say("Hello.")"""

    def __init__(self, voice: str, speed: int, rate: int):
        self.voice, self.speed, self.rate = voice, speed, rate
        self._sapi = self._new = None

    def __enter__(self):
        self._ask(self._open)
        return self

    def __exit__(self, *_):
        self._ask(self._drop)

    def say(self, text: str) -> bytes:
        """The words as 16-bit mono sound, without the long silence SAPI puts after them."""
        heard = array.array("h", self._ask(self._speak, text))
        end = len(heard)
        while end and abs(heard[end - 1]) < 200:
            end -= 1
        return heard[:end + self.rate // 20].tobytes()

    @staticmethod
    def _ask(work, *args):
        found = _mouth.submit(work, *args).result()
        if found is BROKEN:
            raise QuireError(BROKEN)
        return found

    # -- on the voice's own thread. A failure is handed back as BROKEN, since an exception would hold on to Windows' objects.
    def _open(self):
        try:
            start()
            sys.coinit_flags = 0  # the same kind of thread as the one that talks to devices
            import comtypes.client
            self._new = lambda kind: comtypes.client.CreateObject(f"SAPI.{kind}", dynamic=True)
            token = self._new("SpObjectToken")
            token.SetId(self.voice)
            self._sapi = self._new("SpVoice")
            self._sapi.Voice = token
            self._sapi.Rate = self.speed
        except Exception:  # comtypes has an error of its own beside OSError
            log.info("a voice couldn't be opened", exc_info=True)
            self._drop()
            return BROKEN

    def _drop(self):
        self._sapi = self._new = None

    def _speak(self, text: str):
        try:
            sound = self._new("SpMemoryStream")
            sound.Format.Type = RATES[self.rate]
            self._sapi.AudioOutputStream = sound
            self._sapi.Speak(text, 16)  # 16: it's plain text, whatever signs are in it
            return bytes(sound.GetData() or b"")
        except Exception:
            log.info("a voice stopped working", exc_info=True)
            return BROKEN


# -- sound files -------------------------------------------------------------------------
class Wav:
    suffix, rate, per_second = ".wav", 16000, 32000

    def __init__(self, path: Path):
        self._file = wave.open(str(path), "wb")
        self._file.setparams((1, 2, self.rate, 0, "NONE", ""))

    def write(self, sound: bytes) -> None:
        self._file.writeframesraw(sound)

    def close(self, keep: bool = True) -> None:
        self._file.close()


class Mp3:
    suffix, rate, per_second = ".mp3", 24000, 6000  # 48 kbit/s: plenty for one voice, and 22 MB an hour

    def __init__(self, path: Path):
        start()
        self._mf, self._at = ctypes.windll.mfplat, 0
        library = ctypes.windll.mfreadwrite
        self._mf.MFStartup.restype = ctypes.HRESULT
        self._mf.MFStartup(0x20070, 0)
        self._writer = None
        try:
            self._writer = make(library.MFCreateSinkWriterFromURL, c_wchar_p(str(path)), None, None)
            self._stream = c_uint32()
            self._kind(3, 0x55, {"1aab75c8-cfef-451c-ab95-ac034b8e1731": self.per_second}, (POINTER(c_uint32), byref(self._stream)))
            self._kind(4, 1, {"1aab75c8-cfef-451c-ab95-ac034b8e1731": self.rate * 2, "322de230-9eeb-43bd-ab7a-ff412251541d": 2,
                              "f2deb57f-40fa-4764-aa33-ed4f2d1ff669": 16}, (c_void_p, None))
            call(self._writer, 5)  # BeginWriting
        except BaseException:
            self.close(False)
            raise

    def _kind(self, method: int, form: int, numbers: dict, last: tuple) -> None:
        """Tell the writer what goes in (SetInputMediaType) or comes out (AddStream)."""
        kind = make(self._mf.MFCreateMediaType)
        try:
            for key, value in (("48eba18e-f8c9-4687-bf11-0a74c9f96a8f", "73647561-0000-0010-8000-00aa00389b71"),
                               ("f7e34c9a-42e8-4714-b74b-cb29d72c35e5", f"{form:08x}-0000-0010-8000-00aa00389b71")):
                call(kind, 24, (c_void_p, guid(key)), (c_void_p, guid(value)))
            for key, value in {"37e48bf5-645e-4c5b-89de-ada9e29b696a": 1, "5faeeae7-0290-4c31-9e8a-c534f68d9dba": self.rate, **numbers}.items():
                call(kind, 21, (c_void_p, guid(key)), (c_uint32, value))
            call(self._writer, method, *([(c_uint32, self._stream)] if method == 4 else []), (c_void_p, kind), last)
        finally:
            free(kind)

    def write(self, sound: bytes) -> None:
        if not sound:
            return
        buffer, sample = make(self._mf.MFCreateMemoryBuffer, len(sound)), make(self._mf.MFCreateSample)
        try:
            room, lasts = c_void_p(), len(sound) // 2 * 10_000_000 // self.rate
            call(buffer, 3, (c_void_p, byref(room)), (c_void_p, None), (c_void_p, None))
            ctypes.memmove(room, sound, len(sound))
            call(buffer, 4)
            call(buffer, 6, (c_uint32, len(sound)))
            call(sample, 42, (c_void_p, buffer))
            call(sample, 36, (c_longlong, self._at))
            call(sample, 38, (c_longlong, lasts))
            call(self._writer, 6, (c_uint32, self._stream), (c_void_p, sample))
            self._at += lasts
        finally:
            free(sample)
            free(buffer)

    def close(self, keep: bool = True) -> None:
        writer, self._writer = self._writer, None
        try:
            if writer and keep:
                call(writer, 11)  # Finalize
        finally:
            if writer:
                free(writer)
            self._mf.MFShutdown()


def sound_file(stem: Path):
    """(writer, path): an MP3, or a WAV on a Windows that came without the parts for making one."""
    for kind in (Mp3, Wav):
        path = stem.with_suffix(kind.suffix)
        try:
            return kind(path), path
        except (OSError, AttributeError):
            path.unlink(missing_ok=True)
            if kind is Wav:
                raise
            log.info("Windows can't make MP3 files here", exc_info=True)
    raise AssertionError
