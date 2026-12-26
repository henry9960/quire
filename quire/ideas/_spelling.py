"""Asks the spell checker of Windows or of the Mac whether something is an English word. Nothing leaves the computer."""
from __future__ import annotations

import ctypes
import os
import select
import subprocess
import sys
from ctypes import byref, c_wchar_p

from ._com import ask, call, free, guid, make, start

FACTORY, FACTORY_CLASS = "8E018A9D-2415-4677-BF08-794EA61F94BB", "7AB36653-1796-484B-BDFA-E74F1DB7C1DC"
# The Mac's spell checker belongs to a program's main thread, where Quire has its window, so it gets a program of its own.
MAC = """
import sys
from AppKit import NSSpellChecker
checker = NSSpellChecker.sharedSpellChecker()
known = [x for x in ("en_US", "en_GB", "en") if x in checker.availableLanguages()]
print(len(known), flush=True)
for word in iter(sys.stdin.readline, ""):
    print(int(any(not checker.checkSpellingOfString_startingAt_language_wrap_inSpellDocumentWithTag_wordCount_(
        word.strip(), 0, x, False, 0, None)[0].length for x in known)), flush=True)
"""


class _MacChecker:
    def __init__(self):
        self.program = subprocess.Popen([sys.executable, "-c", MAC], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        env={**os.environ, "PYTHONIOENCODING": "utf-8"})

    def answer(self, seconds: float = 20) -> int | None:
        """The next number it writes, or None when it has stopped or takes too long."""
        if select.select([self.program.stdout], [], [], seconds)[0] and (line := self.program.stdout.readline().strip()).isdigit():
            return int(line)
        self.program.kill()
        return None

    def passes(self, word: str) -> bool:
        try:
            self.program.stdin.write(" ".join(word.split()).encode("utf-8", "replace") + b"\n")
            self.program.stdin.flush()
            return self.answer() != 0
        except OSError:
            return True  # not sure, so the word is left alone

    def close(self) -> None:
        self.program.kill()
        self.program.communicate()


class Speller:
    """real(word), for as long as the `with` lasts. It is None when there is no English spell checker."""

    def __init__(self):
        self.checkers, self.seen, self.mac = [], {}, None

    def __enter__(self):
        if sys.platform == "darwin":
            try:
                self.mac = _MacChecker()
            except OSError:
                return None
            return self.real if self.mac.answer() else None
        if sys.platform != "win32":
            return None
        factory = None
        try:
            start()
            factory = make(ctypes.windll.ole32.CoCreateInstance, guid(FACTORY_CLASS), None, 1, guid(FACTORY))
            for language in ("en-US", "en-GB"):
                has = ctypes.c_int()
                call(factory, 4, (c_wchar_p, language), (ctypes.c_void_p, byref(has)))  # IsSupported
                if has.value:
                    self.checkers.append(ask(factory, 5, (c_wchar_p, language)))  # CreateSpellChecker
        except (OSError, AttributeError):
            pass
        finally:
            free(factory)
        return self.real if self.checkers else None

    def __exit__(self, *_):
        if self.mac:
            self.mac.close()
        free(*self.checkers)
        self.checkers = []

    def real(self, word: str) -> bool:
        if word not in self.seen:
            self.seen[word] = self.mac.passes(word) if self.mac else any(self._passes(c, word) for c in self.checkers)
        return self.seen[word]

    @staticmethod
    def _passes(checker, word: str) -> bool:
        errors = error = None
        try:
            errors = ask(checker, 4, (c_wchar_p, word))  # Check
            error = ask(errors, 3)  # Next, which hands back nothing when there are no more
            return not error
        except OSError:
            return True  # not sure, so the word is left alone
        finally:
            free(error, errors)
