"""Where a Kindle says you are in a book: the small files it keeps in the .sdr folder beside each one.

They hold typed values, big-endian, some of them wrapped in named objects. The file that changes with every page turn
(.mbs, .azw3f, .yjf) has "lpr", the last page read, and "fpr", the furthest one.
"""
from __future__ import annotations

import html
import re
import struct
from dataclasses import dataclass
from datetime import datetime, timezone

MAGIC = bytes.fromhex("00000000001ab126")
ENDINGS = (".mbs", ".azw3f", ".yjf")
HEAD = 256 * 1024  # enough of a book to reach its header
_NUMBERS = {0: ">?", 1: ">i", 2: ">q", 4: ">d", 5: ">h", 6: ">f", 7: ">b", 9: ">B"}


@dataclass
class Place:
    last: int                # offset into the book's text
    furthest: int
    read_at: str             # UTC, or "" when the Kindle didn't say


def parse(data: bytes) -> dict[str, list]:
    """The named objects at the top of the file, each with its values in order. Raises ValueError if it isn't one."""
    if data[:8] != MAGIC:
        raise ValueError("not a Kindle reading file")
    at = 8

    def take(n: int) -> bytes:
        nonlocal at
        if at + n > len(data):
            raise ValueError("cut short")
        at += n
        return data[at - n:at]

    def text() -> str:
        return "" if take(1)[0] else take(int.from_bytes(take(2), "big")).decode("utf-8", "replace")

    top: list = []
    stack = [top]
    while at < len(data):
        kind = take(1)[0]
        if kind == 0xFE:
            item = (text(), [])
            stack[-1].append(item)
            stack.append(item[1])
        elif kind == 0xFF:
            if len(stack) == 1:
                raise ValueError("unbalanced")
            stack.pop()
        elif kind == 3:
            stack[-1].append(text())
        elif kind in _NUMBERS:
            form = _NUMBERS[kind]
            stack[-1].append(struct.unpack(form, take(struct.calcsize(form)))[0])
        else:
            raise ValueError(f"unknown value type {kind}")
    return {v[0]: v[1] for v in top if isinstance(v, tuple)}


def _offset(values: list) -> int | None:
    """'7591', '6469:3782:1:...' and 'AcgiAAA0AAAA:1206501' all hold one number that counts."""
    for v in values:
        if isinstance(v, str):
            for part in v.split(":")[:2]:
                if part.isascii() and part.isdigit():
                    return int(part)
            return None
    return None


def place(data: bytes) -> Place | None:
    try:
        found = parse(data)
    except ValueError:
        return None
    last, furthest = _offset(found.get("lpr", [])), _offset(found.get("fpr", []))
    if last is None and furthest is None:
        return None
    when = next((v for v in found.get("lpr", []) if type(v) is int and 10 ** 12 < v < 10 ** 13), None)
    at = datetime.fromtimestamp(when / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if when else ""
    last = furthest if last is None else last
    return Place(last, max(last, furthest or 0), at)


def text_length(head: bytes) -> int | None:
    """How long a MOBI or AZW3 book's text is, from the start of the file."""
    if head[60:68] != b"BOOKMOBI" or len(head) < 82:
        return None
    start = int.from_bytes(head[78:82], "big")
    return int.from_bytes(head[start + 4:start + 8], "big") or None if start + 8 <= len(head) else None


def letters(text: str) -> str:
    """Only letters and digits, so that spacing and punctuation can't get in the way of finding a passage."""
    return "".join(c for c in text if c.isalnum())


def letters_at(raw: bytes, offset: int, encoding: str, count: int = 60) -> str:
    """The first letters shown from this offset of a book's marked-up text."""
    text = raw[max(0, offset):max(0, offset) + 20000].decode(encoding, "ignore")
    close, open_ = text.find(">"), text.find("<")
    if 0 <= close and (close < open_ or open_ < 0):  # it starts inside a tag
        text = text[close + 1:]
    text = re.sub(r"(?s)<(style|title|rt|rp)\b.*?</\1>|<[^>]*>?", " ", text)
    return letters(html.unescape(text))[:count]


def find_letters(parts: int, read, wanted: str, near: int) -> tuple[int, int] | None:
    """(part, letters before it) for the passage, looking outwards from the part it should be in. read(i) gives a part's text."""
    seen: dict[int, str] = {}
    for size in (60, 30, 18):  # fewer when the page runs on into the next chapter
        want = wanted[:size]
        if len(want) < min(size, 18):
            continue
        reach = parts if size == 60 else 4
        for i in sorted(range(max(0, near - reach), min(parts, near + reach + 1)), key=lambda i: abs(i - near)):
            if i not in seen:
                seen[i] = letters(read(i))
            at = seen[i].find(want)
            if at >= 0 and (size > 18 or seen[i].find(want, at + 1) < 0):
                return i, at
    return None


def stretch(shown: str, words: str, near: int) -> tuple[int, int] | None:
    """(letters before it, how many letters) for some words in a part's text, choosing the place closest to `near`."""
    hay, want = letters(shown), letters(words)
    if len(hay.casefold()) == len(hay) and len(want.casefold()) == len(want):
        hay, want = hay.casefold(), want.casefold()
    for size in dict.fromkeys((len(want), 60, 30)):
        if not 0 < size <= len(want):
            continue
        found, at = [], hay.find(want[:size])
        while at >= 0:
            found.append(at)
            at = hay.find(want[:size], at + 1)
        if found:
            at = min(found, key=lambda a: abs(a - near))
            return at, min(len(want), len(hay) - at)
    return None
