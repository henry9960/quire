"""Asks Windows' own spell checker whether something is an English word. Nothing leaves the computer."""
from __future__ import annotations

import ctypes
import sys
from ctypes import byref, c_wchar_p

from ._com import ask, call, free, guid, make, start

FACTORY, FACTORY_CLASS = "8E018A9D-2415-4677-BF08-794EA61F94BB", "7AB36653-1796-484B-BDFA-E74F1DB7C1DC"


class Speller:
    """real(word), for as long as the `with` lasts. It is None when Windows has no English spell checker."""

    def __init__(self):
        self.checkers, self.seen = [], {}

    def __enter__(self):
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
        free(*self.checkers)
        self.checkers = []

    def real(self, word: str) -> bool:
        if word not in self.seen:
            self.seen[word] = any(self._passes(c, word) for c in self.checkers)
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
