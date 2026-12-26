"""Where a Kindle says you are in a book: the small files it keeps in the .sdr folder beside each one.

They hold typed values, big-endian, some of them wrapped in named objects. The file that changes with every page turn
(.mbs, .azw3f, .yjf) has "lpr", the last page read, and "fpr", the furthest one.
"""
from __future__ import annotations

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
