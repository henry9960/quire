"""Read Kindle files (MOBI, AZW, AZW3, PRC): metadata, DRM state and DRM-free contents.

The layout is documented on the MobileRead wiki. Quire does not remove DRM; a locked
file is reported as locked and left alone.
"""
from __future__ import annotations

import html
import re
import struct
import zlib
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .images import normalise_cover, sniff_image, to_jpeg
from .meta import Meta
from .util import QuireError, isbn_clean, guarded

NONE = 0xFFFFFFFF
MAX_TEXT = 200 * 1024 * 1024


class BadMobi(QuireError):
    pass


def u16(b: bytes, o: int) -> int:
    return struct.unpack_from(">H", b, o)[0]


def u32(b: bytes, o: int) -> int:
    return struct.unpack_from(">I", b, o)[0]


class Header:
    """Record 0 of a MOBI 6 or KF8 section."""

    def __init__(self, rec: bytes, start: int):
        if len(rec) < 16:
            raise BadMobi("This Kindle file is damaged: its header is missing.")
        self.rec, self.start = rec, start
        self.compression, self.text_records = u16(rec, 0), u16(rec, 8)
        self.text_length, self.encryption = u32(rec, 4), u16(rec, 12)
        self.is_mobi = rec[16:20] == b"MOBI" and len(rec) >= 0x84
        self.version, self.codec, self.length = 0, "cp1252", 0
        self.title, self.exth = "", {}
        self.first_image = self.ncx = self.fdst = self.fragments = self.skeletons = NONE
        self.huff = self.huff_count = self.extra_flags = 0
        self.locale = 0
        if not self.is_mobi:
            return
        self.length = u32(rec, 20)
        self.version = u32(rec, 36)
        self.codec = "utf-8" if u32(rec, 28) == 65001 else "cp1252"
        off, size = u32(rec, 84), u32(rec, 88)
        self.title = rec[off:off + size].decode(self.codec, "replace").strip("\0 ")
        self.locale = u32(rec, 92)
        self.first_image = u32(rec, 108)
        self.huff, self.huff_count = u32(rec, 112), u32(rec, 116)

        def at(offset):
            return u32(rec, offset) if self.length + 16 >= offset + 4 and len(rec) >= offset + 4 else NONE

        flags = at(0xF0)
        self.extra_flags = 0 if flags == NONE else flags & 0xFFFF
        self.ncx = at(0xF4)
        if self.version == 8:
            self.fdst, self.fragments, self.skeletons = at(0xC0), at(0xF8), at(0xFC)
        if u32(rec, 128) & 0x40:
            self._read_exth(16 + self.length)

    def _read_exth(self, pos: int):
        rec = self.rec
        if rec[pos:pos + 4] != b"EXTH":
            return
        count, p = u32(rec, pos + 8), pos + 12
        for _ in range(min(count, 2000)):
            if p + 8 > len(rec):
                break
            kind, size = u32(rec, p), u32(rec, p + 4)
            if size < 8 or p + size > len(rec):
                break
            self.exth.setdefault(kind, []).append(rec[p + 8:p + size])
            p += size

    def text(self, kind: int) -> list[str]:
        return [html.unescape(v.decode(self.codec, "replace")).strip("\0 ") for v in self.exth.get(kind, [])]

    def number(self, kind: int) -> int | None:
        v = self.exth.get(kind)
        return u32(v[0], 0) if v and len(v[0]) == 4 else None


def as_document(data: bytes) -> bytes:
    """This Kindle file, or the start of one, marked as a personal document. Nothing else changes, not even its size.

    A Kindle that hides its covers folder shows a store book it doesn't know without a cover. For a document it uses the cover inside."""
    if data[60:68] != b"BOOKMOBI" or len(data) < 86:
        return data
    out, count, sections = bytearray(data), u16(data, 76), [0]
    while sections:
        i = sections.pop()
        at = u32(data, 78 + 8 * i) if i < count and 82 + 8 * i <= len(data) else len(data)
        if data[at + 16:at + 20] != b"MOBI" or len(data) < at + 132:
            continue
        if u16(data, at + 12):  # locked: it only opens as what it was sold as
            return data
        p = at + 16 + u32(data, at + 20)
        if not u32(data, at + 128) & 0x40 or data[p:p + 4] != b"EXTH" or len(data) < p + 12:
            continue
        rows, p = min(u32(data, p + 8), 2000), p + 12
        for _ in range(rows):
            if p + 8 > len(data):
                break
            kind, size = u32(data, p), u32(data, p + 4)
            if size < 8 or p + size > len(data):
                break
            if kind == 501 and data[p + 8:p + size] == b"EBOK":
                out[p + 8:p + size] = b"PDOC"
            elif kind == 121 and size == 12 and i == 0:  # the same book again, for newer Kindles
                sections += [n] if (n := u32(data, p + 8)) else []
            p += size
    return bytes(out)


def _with_exth(h: Header, title: str, authors: list[str]) -> bytes:
    """Record 0 with a new title and authors."""
    rec, pos = h.rec, 16 + h.length
    if not h.is_mobi or not u32(rec, 128) & 0x40 or rec[pos:pos + 4] != b"EXTH":
        raise BadMobi("This Kindle file has no room for details.")
    code = lambda t: " ".join(t.split()).encode(h.codec, "xmlcharrefreplace")  # noqa: E731
    rows, p = [(100, code(a)) for a in authors or ["Unknown"]] + [(503, code(title))], pos + 12
    for _ in range(u32(rec, pos + 8)):
        kind, size = u32(rec, p), u32(rec, p + 4)
        if size < 8 or p + size > len(rec):
            raise BadMobi("This Kindle file's details are damaged.")
        if kind not in (100, 503):
            rows.append((kind, rec[p + 8:p + size]))
        p += size
    body = b"".join(struct.pack(">2I", k, len(v) + 8) + v for k, v in rows)
    exth = b"EXTH" + struct.pack(">2I", 12 + len(body), len(rows)) + body
    exth += b"\0" * (-len(exth) % 4)
    name = code(title)
    head = bytearray(rec[:pos])
    struct.pack_into(">2I", head, 84, pos + len(exth), len(name))
    out = bytes(head) + exth + name + b"\0\0"
    return out + b"\0" * max(-len(out) % 4, len(rec) - len(out))


class MobiFile:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        try:
            self.data = self.path.read_bytes()
        except OSError as e:
            raise BadMobi(f"This file can't be read ({e.strerror}).") from e
        d = self.data
        if len(d) < 86 or d[60:68] not in (b"BOOKMOBI", b"TEXtREAd"):
            raise BadMobi("This is not a Kindle (MOBI) file.")
        n = u16(d, 76)
        if n == 0 or len(d) < 78 + 8 * n:
            raise BadMobi("This Kindle file is cut short.")
        offsets = [u32(d, 78 + 8 * i) for i in range(n)] + [len(d)]
        if any(a > b for a, b in zip(offsets, offsets[1:])) or offsets[0] > len(d):
            raise BadMobi("This Kindle file is damaged: its record table is out of order.")
        self.offsets, self.count = offsets, n
        self.main = Header(self.record(0), 0)
        self.kf8: Header | None = self.main if self.main.version == 8 else None
        boundary = self.main.number(121)
        if self.kf8 is None and boundary not in (None, NONE) and 0 < boundary < n:
            try:
                head = Header(self.record(boundary), boundary)
                if head.is_mobi and head.version == 8:
                    self.kf8 = head
            except (BadMobi, struct.error):
                pass

    def record(self, i: int) -> bytes:
        if not 0 <= i < self.count:
            raise BadMobi("This Kindle file is damaged: it refers to a part that isn't there.")
        return self.data[self.offsets[i]:self.offsets[i + 1]]

    @property
    def drm(self) -> bool:
        return self.main.encryption != 0 or bool(self.kf8 and self.kf8.encryption != 0)

    # -- metadata -----------------------------------------------------------
    def metadata(self, with_cover: bool = True) -> Meta:
        h = self.kf8 or self.main
        one = lambda k: (h.text(k) or self.main.text(k) or [""])[0]  # noqa: E731
        m = Meta(drm=self.drm)
        m.title = one(503) or h.title or self.main.title or \
            self.data[:32].split(b"\0")[0].decode("cp1252", "replace").replace("_", " ")
        m.authors = [a for a in dict.fromkeys(h.text(100) or self.main.text(100)) if a]
        m.publisher, m.description = one(101), one(103)
        m.tags = [t.strip() for v in h.text(105) for t in re.split(r"[;,]", v) if t.strip()]
        from .epub import clean_date
        m.pubdate = clean_date(one(106))
        m.language = one(524) or LANG_CODES.get(h.locale & 0xFF, "")
        isbn = isbn_clean(one(104))
        if isbn:
            m.identifiers["isbn"] = isbn
        asin = one(113) or one(504)
        if re.fullmatch(r"B[0-9A-Z]{9}", asin):
            m.identifiers["amazon"] = asin
        if with_cover:
            m.cover = self._cover()
        return m

    def _cover(self) -> bytes | None:
        for h in (self.main, self.kf8):
            if h is None:
                continue
            first = self.main.first_image if self.main.first_image != NONE else h.first_image + h.start
            for kind in (201, 202):
                off = h.number(kind)
                if off in (None, NONE) or first == NONE:
                    continue
                try:
                    data = self.record(first + off)
                except BadMobi:
                    continue
                if sniff_image(data):
                    cover = normalise_cover(data)
                    if cover:
                        return cover
        return None

    # -- text ---------------------------------------------------------------
    def raw_text(self, h: Header) -> bytes:
        if self.drm:
            raise QuireError("This Kindle book is locked with DRM, so Quire can't open or convert it.")
        if h.compression == 1:
            unpack = lambda b: b  # noqa: E731
        elif h.compression == 2:
            unpack = palmdoc_decompress
        elif h.compression == 17480:
            recs = [self.record(h.start + h.huff + i) for i in range(h.huff_count)]
            unpack = HuffCdic(recs).unpack
        else:
            raise BadMobi("This Kindle file uses a compression method Quire doesn't know.")
        out, total = [], 0
        for i in range(1, h.text_records + 1):
            piece = unpack(strip_trailing(self.record(h.start + i), h.extra_flags))
            total += len(piece)
            if total > MAX_TEXT:
                raise BadMobi("This Kindle file unpacks to an unreasonable size.")
            out.append(piece)
        return b"".join(out)

    def text_end(self, h: Header) -> int | None:
        """Where the pages end and the styles begin, in a KF8 book's text."""
        rec = self.record(h.start + h.fdst) if h.version == 8 and h.fdst != NONE else b""
        return struct.unpack_from(">2I", rec, 12)[1] if rec[:4] == b"FDST" and len(rec) >= 20 else None

    def resources(self) -> dict[int, tuple[str, str, bytes]]:
        """1-based resource number to (file name, media type, data)."""
        first = self.main.first_image
        if first == NONE:
            return {}
        out = {}
        for i in range(first, self.count):
            data = self.record(i)
            head = data[:4]
            if data[:8] == b"BOUNDARY" or head in (b"\xe9\x8e\r\n",):
                if self.kf8 is self.main:
                    break
                continue
            n = i - first + 1
            kind = sniff_image(data)
            if kind:
                out[n] = (f"image{n:05d}.{kind[0]}", kind[1], data)
            elif head == b"FONT":
                font = decode_font(data)
                if font:
                    ext = "otf" if font[:4] == b"OTTO" else "ttf"
                    out[n] = (f"font{n:05d}.{ext}", "font/otf" if ext == "otf" else "font/ttf", font)
        return out

    # -- editing --------------------------------------------------------------
    def with_details(self, dest: Path, title: str, authors: list[str], cover: bytes | None) -> None:
        """Write a copy that carries these details. The text and everything else stay as they are."""
        if self.drm:
            raise BadMobi("This Kindle book is locked with DRM, so its details can't be changed.")
        records = [self.record(i) for i in range(self.count)]
        for h in {id(h): h for h in (self.main, self.kf8) if h}.values():
            records[h.start] = _with_exth(h, title, authors)
            first = self.main.first_image
            for kind, box in ((201, (1600, 2560)), (202, (330, 470))):
                off = h.number(kind)
                at = first + off if off not in (None, NONE) and first != NONE else -1
                if cover and 0 < at < self.count and sniff_image(self.record(at)):
                    records[at] = to_jpeg(cover, box) or records[at]
        table, at = bytearray(self.data[78:78 + 8 * self.count]), self.offsets[0]
        for i, r in enumerate(records):
            struct.pack_into(">I", table, 8 * i, at)
            at += len(r)
        Path(dest).write_bytes(self.data[:78] + table + self.data[78 + 8 * self.count:self.offsets[0]] + b"".join(records))
        made = MobiFile(dest)
        if made.metadata(False).title != " ".join(title.split()) or made.count != self.count or bool(made.kf8) != bool(self.kf8):
            raise BadMobi("The new details couldn't be written into this Kindle file.")

    def contents(self) -> "Contents":
        with guarded("This Kindle file is damaged, so its text can't be read."):
            return unpack_kf8(self) if self.kf8 else unpack_mobi6(self)


@dataclass
class Contents:
    """A book taken apart: (file name, html) pages, other files and a table of contents."""
    pages: list[tuple[str, bytes]] = field(default_factory=list)
    files: dict[str, tuple[str, bytes]] = field(default_factory=dict)  # name -> (type, data)
    toc: list[tuple[int, str, str, str]] = field(default_factory=list)  # depth, title, file, anchor


# -- compression --------------------------------------------------------------

def vwi_backward(data: bytes) -> int:
    value = shift = 0
    for b in reversed(data[-4:]):
        value |= (b & 0x7F) << shift
        shift += 7
        if b & 0x80:
            break
    return value


def strip_trailing(data: bytes, flags: int) -> bytes:
    for bit in range(1, 16):
        if flags >> bit & 1 and data:
            size = vwi_backward(data)
            data = data[:max(0, len(data) - size)] if size else data
    if flags & 1 and data:
        data = data[:max(0, len(data) - (data[-1] & 3) - 1)]
    return data


def palmdoc_decompress(data: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        c = data[i]
        i += 1
        if 1 <= c <= 8:
            out += data[i:i + c]
            i += c
        elif c < 0x80:
            out.append(c)
        elif c >= 0xC0:
            out += bytes((0x20, c ^ 0x80))
        else:
            if i >= n:
                break
            pair = c << 8 | data[i]
            i += 1
            dist, length = (pair & 0x3FFF) >> 3, (pair & 7) + 3
            if dist == 0 or dist > len(out):
                raise BadMobi("This Kindle file's text is damaged.")
            if dist >= length:
                at = len(out) - dist
                out += out[at:at + length]
            else:
                for _ in range(length):
                    out.append(out[-dist])
    return bytes(out)


class HuffCdic:
    def __init__(self, records: list[bytes]):
        if not records or records[0][:4] != b"HUFF":
            raise BadMobi("This Kindle file's compression tables are damaged.")
        huff = records[0]
        off1, off2 = u32(huff, 8), u32(huff, 12)
        self.fast = []
        for v in struct.unpack_from(">256I", huff, off1):
            size = v & 0x1F
            top = ((v >> 8) + 1 << 32 - size) - 1 if size else 0
            self.fast.append((size, v & 0x80, top))
        limits = struct.unpack_from(">64I", huff, off2)
        self.low = [0] + [limits[2 * i] << 31 - i for i in range(32)]
        self.high = [0] + [(limits[2 * i + 1] + 1 << 31 - i) - 1 for i in range(32)]
        self.words: list[tuple[bytes, int] | None] = []
        for rec in records[1:]:
            if rec[:4] != b"CDIC":
                raise BadMobi("This Kindle file's compression tables are damaged.")
            phrases, bits = u32(rec, 8), u32(rec, 12)
            for i in range(min(1 << min(bits, 20), phrases - len(self.words))):
                off = u16(rec, 16 + 2 * i)
                size = u16(rec, 16 + off)
                self.words.append((rec[18 + off:18 + off + (size & 0x7FFF)], size & 0x8000))

    def unpack(self, data: bytes, depth: int = 0) -> bytes:
        if depth > 32:
            raise BadMobi("This Kindle file's text is damaged.")
        left, pos, n, out = len(data) * 8, 0, 32, []
        data += b"\0" * 8
        size_out = 0
        window = struct.unpack_from(">Q", data, 0)[0]
        while True:
            if n <= 0:
                pos += 4
                if pos + 8 > len(data):
                    break
                window = struct.unpack_from(">Q", data, pos)[0]
                n += 32
            code = window >> n & 0xFFFFFFFF
            size, final, top = self.fast[code >> 24]
            if not final:
                while size < 32 and code < self.low[size]:
                    size += 1
                top = self.high[size]
            if size == 0:
                raise BadMobi("This Kindle file's text is damaged.")
            n -= size
            left -= size
            if left < 0:
                break
            index = top - code >> 32 - size
            word = self.words[index] if 0 <= index < len(self.words) else None
            if word is None:
                raise BadMobi("This Kindle file's text is damaged.")
            text, plain = word
            if not plain:
                self.words[index] = None  # guards against a word that contains itself
                text = self.unpack(text, depth + 1)
                self.words[index] = (text, 1)
            out.append(text)
            size_out += len(text)
            if size_out > 65536:  # a text record holds 4 KB, so this one is built to use up memory
                raise BadMobi("This Kindle file's text is damaged.")
        return b"".join(out)


def decode_font(data: bytes) -> bytes | None:
    """Undo the compression and XOR obfuscation of a FONT record."""
    try:
        size, flags, start, key_len, key_at = struct.unpack_from(">5I", data, 4)
        body = bytearray(data[start:])
        if flags & 2 and key_len:
            key = data[key_at:key_at + key_len]
            for i in range(min(52 * key_len, len(body))):
                body[i] ^= key[i % key_len]
        if flags & 1:
            d = zlib.decompressobj()
            return d.decompress(bytes(body), min(size + 1, 64 * 1024 * 1024))
        return bytes(body)
    except (struct.error, zlib.error, ZeroDivisionError):
        return None


# -- indexes ------------------------------------------------------------------

def vwi(data: bytes, pos: int) -> tuple[int, int]:
    value, stop = 0, pos + 5
    while True:
        if pos >= len(data) or pos >= stop:
            raise BadMobi("This Kindle file's index is damaged.")
        b = data[pos]
        pos += 1
        value = value << 7 | b & 0x7F
        if b & 0x80:
            return value, pos


def read_index(book: MobiFile, first: int) -> tuple[list[tuple[bytes, dict[int, list[int]]]], dict[int, bytes]]:
    """Read an INDX table: [(label, {tag: values})] and its string pool."""
    head = book.record(first)
    if head[:4] != b"INDX":
        raise BadMobi("This Kindle file's index is damaged.")
    header_len, data_count, pool_count = u32(head, 4), u32(head, 24), u32(head, 52)
    if head[header_len:header_len + 4] != b"TAGX":
        raise BadMobi("This Kindle file's index is damaged.")
    tagx_len, controls = u32(head, header_len + 4), u32(head, header_len + 8)
    if header_len + tagx_len > len(head) or data_count + pool_count > book.count or not 0 < controls < 32:
        raise BadMobi("This Kindle file's index is damaged.")
    tags = [tuple(head[p:p + 4]) for p in range(header_len + 12, header_len + tagx_len, 4)]
    entries, total = [], 0
    for i in range(first + 1, first + 1 + data_count):
        rec = book.record(i)
        idxt, count = u32(rec, 20), u32(rec, 24)
        if idxt + 4 + 2 * count > len(rec):
            raise BadMobi("This Kindle file's index is damaged.")
        starts = [u16(rec, idxt + 4 + 2 * k) for k in range(count)] + [idxt]
        for a, b in zip(starts, starts[1:]):
            size = rec[a]
            label = rec[a + 1:a + 1 + size]
            values = _tag_values(rec, a + 1 + size, b, tags, controls)
            total += sum(map(len, values.values()))
            if total > 2_000_000:
                raise BadMobi("This Kindle file's index is damaged.")
            entries.append((label, values))
    pool = {}
    for n in range(pool_count):
        rec, p = book.record(first + 1 + data_count + n), 0
        while p < len(rec) and rec[p]:
            at = p
            size, p = vwi(rec, p)
            pool[n * 0x10000 + at] = rec[p:p + size]
            p += size
    return entries, pool


def _tag_values(rec, pos, end, tags, controls) -> dict[int, list[int]]:
    ctrl_at, pos = pos, pos + controls
    ctrl, plan, out = 0, [], {}
    for tag, per, mask, stop in tags:
        if stop:
            ctrl += 1
            continue
        value = rec[ctrl_at + ctrl] & mask
        if not value:
            continue
        if value == mask and mask.bit_count() > 1:
            size, pos = vwi(rec, pos)
            plan.append((tag, None, size))
        else:
            while not mask & 1:
                mask >>= 1
                value >>= 1
            plan.append((tag, value * per, None))
    for tag, count, size in plan:
        values = []
        stop_at = pos + size if size is not None else None
        while (pos < stop_at) if stop_at is not None else len(values) < count:
            v, pos = vwi(rec, pos)
            values.append(v)
        out[tag] = values
    return out


def in_reading_order(entries) -> list[tuple[int, dict]]:
    """(depth, tags) of a contents index. Kindle files list all top entries first, then link their children."""
    rows = [tags for _, tags in entries]
    kids: dict[int, list[int]] = {}
    for i, t in enumerate(rows):
        if 21 in t:
            kids.setdefault(t[21][0], []).append(i)
        elif 22 in t and 23 in t:
            kids.setdefault(i, []).extend(range(t[22][0], min(t[23][0] + 1, len(rows))))
    if not kids:
        return [(t.get(4, [0])[0], t) for t in rows]
    children, out, seen = {k for v in kids.values() for k in v}, [], set()

    def walk(i, depth):
        if i not in seen and i < len(rows) and depth < 20:
            seen.add(i)
            out.append((depth, rows[i]))
            for k in sorted(set(kids.get(i, []))):
                walk(k, depth + 1)
    for i in range(len(rows)):
        if i not in children:
            walk(i, 0)
    return out + [(0, rows[i]) for i in range(len(rows)) if i not in seen]


# -- KF8 ----------------------------------------------------------------------

def misplaced(book: MobiFile) -> int:
    """How many pieces of an AZW3 name a place that isn't in their page's shell. Quire wrote such files up to 0.3.2. A Kindle
    that came to one of these pieces could stop turning pages, skip some, or close the book with an error."""
    h = book.kf8
    if h is None or NONE in (h.fragments, h.skeletons):
        return 0
    frags, names = read_index(book, h.start + h.fragments)
    skels, _ = read_index(book, h.start + h.skeletons)
    raw, k, lost = book.raw_text(h), 0, 0
    for _, tags in skels:
        shell = raw[tags[6][0]:tags[6][0] + tags[6][1]]
        there = set(re.findall(rb'\said="([^"]*)"', shell))
        for _, ftags in frags[k:k + tags[1][0]]:
            aid = re.search(rb"@aid='([^']*)'", names.get(ftags[2][0], b""))
            lost += aid is None or aid[1] not in there
        k += tags[1][0]
    return lost


def faulty(path: Path) -> bool:
    """Whether this is one of the AZW3 files that Quire got wrong. Files that others made are taken to be as they should."""
    try:
        seen = path.stat()
        return _faulty(path, seen.st_mtime_ns, seen.st_size)
    except OSError:
        return False


@lru_cache(512)
def _faulty(path: Path, changed: int, size: int) -> bool:
    try:
        book = MobiFile(path)
        return not book.drm and any(t.startswith("quire:") for t in book.main.text(112)) and misplaced(book) > 0
    except (OSError, QuireError, struct.error, IndexError, KeyError):
        return False

def _b32(text: str) -> int:
    return int(text, 32)


def unpack_kf8(book: MobiFile) -> Contents:
    h = book.kf8
    raw = book.raw_text(h)
    flows = [(0, len(raw))]
    if h.fdst != NONE:
        rec = book.record(h.start + h.fdst)
        if rec[:4] == b"FDST":
            flows = [struct.unpack_from(">2I", rec, 12 + 8 * i) for i in range(u32(rec, 8))]
    text = raw[flows[0][0]:flows[0][1]]
    result = Contents()
    resources = book.resources()
    for name, kind, data in resources.values():
        result.files[name] = (kind, data)

    frags, names = read_index(book, h.start + h.fragments) if h.fragments != NONE else ([], {})
    skels, _ = read_index(book, h.start + h.skeletons) if h.skeletons != NONE else ([], {})
    parts: list[bytes] = []
    frag_at: list[tuple[int, int]] = []  # fragment number -> (part, offset in the assembled part)
    k = 0
    for _, tags in skels:
        start, size = tags[6][0], tags[6][1]
        body, cursor = bytearray(text[start:start + size]), start + size
        for _ in range(tags[1][0]):
            label, ftags = frags[k]
            at, length = int(label) - start, ftags[6][1]
            if not 0 <= at <= len(body):
                raise BadMobi("This Kindle file's pages are damaged.")
            body[at:at] = text[cursor:cursor + length]
            frag_at.append((len(parts), at))
            cursor += length
            k += 1
        parts.append(bytes(body))
    if not parts:
        parts = [text]
        frag_at = [(0, 0)]

    page_name = [f"part{i:04d}.xhtml" for i in range(len(parts))]
    targets: dict[tuple[int, int], str] = {}

    def anchor(fid: int, off: int) -> str:
        if fid >= len(frag_at):
            return page_name[0]
        part, base = frag_at[fid]
        if off == 0 and base == 0:
            return page_name[part]
        targets.setdefault((part, base + off), f"q{part:x}-{base + off:x}")
        return f"{page_name[part]}#{targets[(part, base + off)]}"

    flow_names: dict[int, str] = {}
    for i, (a, b) in enumerate(flows[1:], 1):
        svg = b"<svg" in raw[a:min(b, a + 400)]
        flow_names[i] = f"flow{i:04d}.{'svg' if svg else 'css'}"

    def link(m) -> bytes:
        kind, value = m.group(1), m.group(2).decode("ascii")
        if kind == b"pos:fid":
            fid, _, off = value.partition(":off:")
            return anchor(_b32(fid), _b32(off or "0")).encode()
        n = _b32(value)
        if kind == b"flow":
            return flow_names.get(n, "").encode()
        return resources[n][0].encode() if n in resources else b""

    pattern = re.compile(rb"kindle:(pos:fid|flow|embed):([0-9A-Va-v]+(?::off:[0-9A-Va-v]+)?)(?:\?mime=[A-Za-z0-9/+.\-]*)?")
    linked = [pattern.sub(link, p) if b"kindle:" in p else p for p in parts]
    if h.ncx != NONE:
        entries, pool = read_index(book, h.start + h.ncx)
        for depth, tags in in_reading_order(entries):
            title = pool.get(tags.get(3, [NONE])[0], b"").decode("utf-8", "replace")
            pos = tags.get(6)
            if title and pos:
                file, _, frag = anchor(*pos[:2]).partition("#")
                result.toc.append((depth, title, file, frag))
    # Offsets refer to the text before links were rewritten, so mark the originals and relink.
    for i, part in enumerate(parts):
        wanted = sorted(((o, n) for (p, o), n in targets.items() if p == i), reverse=True)
        if wanted:
            buf = bytearray(part)
            for off, name in wanted:
                _insert_anchor(buf, off, name)
            part = bytes(buf)
            linked[i] = pattern.sub(link, part)
        page = re.sub(rb'\s(?:aid|data-AmznRemoved(?:-M8)?|data-AmznPageBreak)="[^"]*"', b"", linked[i])
        result.pages.append((page_name[i], page))
    for i, (a, b) in enumerate(flows[1:], 1):
        kind = "image/svg+xml" if flow_names[i].endswith("svg") else "text/css"
        result.files[flow_names[i]] = (kind, pattern.sub(link, raw[a:b]))
    return result


def _insert_anchor(buf: bytearray, off: int, name: str) -> None:
    """Put an id at the tag that starts at or after `off`."""
    off = min(off, len(buf))
    tag = f'<a id="{name}"></a>'.encode()
    if buf.rfind(b"<", 0, off) > buf.rfind(b">", 0, off):  # inside a tag: move before it
        off = buf.rfind(b"<", 0, off)
    body = buf.find(b"<body")
    if body >= 0:
        inside = buf.find(b">", body) + 1
        off = max(off, inside)
    close = buf.rfind(b"</body")
    if 0 <= close < off:
        off = close
    buf[off:off] = tag


# -- MOBI 6 -------------------------------------------------------------------

def unpack_mobi6(book: MobiFile) -> Contents:
    h = book.main
    raw = book.raw_text(h)
    result = Contents()
    resources = book.resources()
    for name, kind, data in resources.values():
        result.files[name] = (kind, data)
    toc: list[tuple[int, str, int]] = []
    if h.ncx != NONE:
        try:
            entries, pool = read_index(book, h.start + h.ncx)
            for depth, tags in in_reading_order(entries):
                title = pool.get(tags.get(3, [NONE])[0], b"").decode(h.codec, "replace")
                if title and 1 in tags:
                    toc.append((depth, title, tags[1][0]))
        except (BadMobi, struct.error, IndexError):
            toc = []
    if b"<" not in raw[:20000]:  # a plain text book
        lines = re.split(rb"\r\n|\r|\n", raw.replace(b"&", b"&amp;").replace(b"<", b"&lt;"))
        raw = b"".join(b"<p>%s</p>" % ln for ln in lines if ln.strip())
    if not toc:  # older books only have a contents page, which the guide points to
        m = re.search(rb"""<reference\b[^<>]*\btype=["']?toc\b[^<>]*>""", raw, re.I)
        at = re.search(rb"""filepos=["']?0*(\d{1,10})""", m.group(0)) if m else None
        if at:
            page = re.split(rb"<mbp:pagebreak", raw[int(at.group(1)) + 1:int(at.group(1)) + 400_000], maxsplit=1, flags=re.I)[0]
            for a in re.finditer(rb"""<a\b[^<>]*filepos=["']?0*(\d{1,10})[^<>]*>(.*?)</a>""", page, re.I | re.S):
                title = html.unescape(re.sub(rb"<[^<>]*>", b" ", a.group(2)).decode(h.codec, "replace"))
                if title.strip():
                    toc.append((0, " ".join(title.split()), int(a.group(1))))
    positions = {int(m) for m in re.findall(rb"""filepos=["']?0*(\d{1,10})""", raw)}
    positions |= {p for _, _, p in toc}
    points = []
    for p in (p for p in positions if p <= len(raw)):
        at, near = p, max(0, p - 4096)
        if raw.rfind(b"<", near, at) > raw.rfind(b">", near, at):
            at = raw.rfind(b"<", near, at)
        while at > 0 and raw[at:at + 1] and raw[at] & 0xC0 == 0x80 and h.codec == "utf-8":
            at -= 1
        if raw[at:at + 14].lower() == b"<mbp:pagebreak":  # the page after the break is meant
            at = raw.find(b">", at) + 1 or at
        points.append((at, p))
    pieces, last = [], 0
    for at, p in sorted(points):
        pieces += [raw[last:at], b'<a id="filepos%d"></a>' % p]
        last = at
    marked = b"".join(pieces) + raw[last:]
    chunks = [c for c in re.split(rb"<mbp:pagebreak[^>]*>(?:\s*</mbp:pagebreak>)?", marked, flags=re.I)]
    chunks = [c for c in chunks if re.sub(rb"<(?!img)[^<>]*>|\s|&nbsp;", b"", c, flags=re.I) or b"<a id=" in c] or [marked]
    where = {}
    for i, c in enumerate(chunks):
        for m in re.finditer(rb'<a id="filepos(\d+)">', c):
            where.setdefault(int(m.group(1)), f"part{i:04d}.xhtml")

    def link(m):
        p = int(m.group(1))
        return f'href="{where[p]}#filepos{p}"'.encode() if p in where else b""

    def image(m):
        n = int(m.group(1))
        return f'src="{resources[n][0]}"'.encode() if n in resources else b""

    for i, c in enumerate(chunks):
        c = re.sub(rb"""filepos=["']?0*(\d{1,10})["']?""", link, c)
        c = re.sub(rb"""\b(?:hi|lo)?recindex=["']?0*(\d{1,10})["']?""", image, c)
        c = re.sub(rb"</?(?:mbp|o|st1):[^>]*>", b"", c)
        c = re.sub(rb"</?(?:html|body|head|guide)\b[^>]*>|<reference\b[^>]*>", b"", c, flags=re.I)
        text = c.decode(h.codec, "replace")
        result.pages.append((f"part{i:04d}.xhtml", (
            '<html><head><meta charset="utf-8"/></head><body>' + text + "</body></html>").encode("utf-8")))
    result.toc = [(d, t, where.get(p, "part0000.xhtml"), f"filepos{p}" if p in where else "") for d, t, p in toc]
    return result


LANG_CODES = {4: "zh", 5: "cs", 6: "da", 7: "de", 8: "el", 9: "en", 10: "es", 11: "fi", 12: "fr", 13: "he",
              14: "hu", 15: "is", 16: "it", 17: "ja", 18: "ko", 19: "nl", 20: "no", 21: "pl", 22: "pt",
              24: "ro", 25: "ru", 27: "sk", 29: "sv", 31: "tr", 34: "uk", 1: "ar", 2: "bg", 3: "ca", 54: "af"}
