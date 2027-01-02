"""Write AZW3 (KF8) files from EPUB.

An original implementation from public descriptions of the format (MobileRead wiki and the
projects that document it). In short: every chapter is stored as a "skeleton" (the document
shell) followed by the "fragments" that are inserted into it, all concatenated as flow 0.
A fragment names the element it goes in (P) or behind (S). That has to be one in the skeleton: the
Kindle loads fragments as they are needed, so an element in another fragment may not be there yet.
Stylesheets and SVG pictures are further flows. Index tables say where everything goes.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import html as htmllib
import posixpath
import re
import struct
import time
import uuid
import zlib
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

from .epub import FONT_OBFUSCATION, Epub, parse_html, resolve_href
from .images import for_kindle, image_width, sniff_image, to_jpeg
from .meta import Meta
from .text import xml_text
from .util import QuireError, language_tag, local
from .xhtml import XLINK, clean

NONE = 0xFFFFFFFF
RECORD = 4096
FRAGMENT = 8192
MAX_INDEX = 60000
SVG = "http://www.w3.org/2000/svg"
DIGITS = "0123456789ABCDEFGHIJKLMNOPQRSTUV"
# Big tables with aid attributes are reported to break the Kindle's renderer, so they stay in one fragment.
NO_AID = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "col", "colgroup", "br", "hr", "img", "wbr", "head", "link", "title", "style"}


def b32(n: int, width: int = 0) -> str:
    out = ""
    while n:
        n, r = divmod(n, 32)
        out = DIGITS[r] + out
    return (out or "0").rjust(width, "0")


def vwi(n: int) -> bytes:
    """Forward variable-width integer: the last byte has its top bit set."""
    out = [n & 0x7F | 0x80]
    while n := n >> 7:
        out.append(n & 0x7F)
    return bytes(reversed(out))


def vwi_back(n: int) -> bytes:
    """Backward variable-width integer: read from the end, the first byte has its top bit set."""
    out = [n & 0x7F]
    while n := n >> 7:
        out.append(n & 0x7F)
    out[-1] |= 0x80
    return bytes(reversed(out))


def pad4(data: bytes) -> bytes:
    return data + b"\0" * (-len(data) % 4)


def palmdoc_compress(data: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        c = data[i]
        if n - i >= 3:
            low = i - 2047 if i > 2047 else 0
            at = data.rfind(data[i:i + 3], low, i)
            if at >= 0:
                size, top = 3, min(10, n - i)
                while size < top:
                    q = data.rfind(data[i:i + size + 1], low, i)
                    if q < 0:
                        break
                    at, size = q, size + 1
                out += struct.pack(">H", 0x8000 | i - at << 3 | size - 3)
                i += size
                continue
        if c == 0x20 and i + 1 < n and 0x40 <= data[i + 1] <= 0x7F:
            out.append(data[i + 1] ^ 0x80)
            i += 2
        elif c == 0 or 9 <= c < 0x80:
            out.append(c)
            i += 1
        else:
            run = 1
            while run < 8 and i + run < n and (1 <= data[i + run] <= 8 or data[i + run] >= 0x80):
                run += 1
            out.append(run)
            out += data[i:i + run]
            i += run
    return bytes(out)


# -- index tables ---------------------------------------------------------------

class Strings:
    """The CNCX string pool that index entries point into."""

    def __init__(self):
        self.records, self.ids = [bytearray()], {}

    def add(self, text: str) -> int:
        data = (text or " ").encode("utf-8")[:480].decode("utf-8", "ignore").encode("utf-8")
        if data not in self.ids:
            item = vwi(len(data)) + data
            if len(self.records[-1]) + len(item) > MAX_INDEX:
                self.records.append(bytearray())
            self.ids[data] = (len(self.records) - 1) * 0x10000 + len(self.records[-1])
            self.records[-1] += item
        return self.ids[data]

    def output(self) -> list[bytes]:
        return [pad4(bytes(r)) for r in self.records if r]


def index_records(tagx: list[tuple[int, int, int, int]], entries: list[tuple[bytes, bytes]],
                  strings: Strings | None = None) -> list[bytes]:
    """INDX header record, data records and string records, in the order they are stored."""
    pool = strings.output() if strings else []
    groups: list[list[tuple[bytes, bytes]]] = [[]]
    size = 0
    for label, body in entries:
        need = 1 + len(label) + len(body) + 2
        if groups[-1] and size + need > MAX_INDEX:
            groups.append([])
            size = 0
        groups[-1].append((label, body))
        size += need
    data_records, summary = [], []
    for group in groups:
        blob, offsets = bytearray(), []
        for label, body in group:
            offsets.append(192 + len(blob))
            blob += bytes([len(label)]) + label + body
        blob = bytearray(pad4(bytes(blob)))
        head = struct.pack(">4s5I2I", b"INDX", 192, 0, 1, 0, 192 + len(blob), len(group), NONE) + b"\xff" * 4
        idxt = pad4(b"IDXT" + b"".join(struct.pack(">H", o) for o in offsets))
        data_records.append(head.ljust(192, b"\0") + bytes(blob) + idxt)
        summary.append(bytes([len(group[-1][0])]) + group[-1][0] + struct.pack(">H", len(group)))
    table = b"".join(bytes(row) for row in (*tagx, (0, 0, 0, 1)))
    tail = bytearray(b"TAGX" + struct.pack(">2I", 12 + len(table), 1) + table)
    offsets = []
    for s in summary:
        offsets.append(192 + len(tail))
        tail += s
    tail = bytearray(pad4(bytes(tail)))
    idxt_at = 192 + len(tail)
    tail += pad4(b"IDXT" + b"".join(struct.pack(">H", o) for o in offsets))
    head = bytearray(192)
    struct.pack_into(">4s9I", head, 0, b"INDX", 192, 0, 0, 2, idxt_at, len(groups), 65001, NONE, len(entries))
    struct.pack_into(">I", head, 52, len(pool))
    struct.pack_into(">I", head, 180, 192)
    records = [bytes(head) + bytes(tail), *data_records, *pool]
    if any(len(r) > 0xFFFF for r in records):
        raise QuireError("This book is too large for the Kindle format.")
    return records


SKELETON_TAGS = [(1, 1, 3, 0), (6, 2, 12, 0)]
FRAGMENT_TAGS = [(2, 1, 1, 0), (3, 1, 2, 0), (4, 1, 4, 0), (6, 2, 8, 0)]
NCX_TAGS = [(1, 1, 1, 0), (2, 1, 2, 0), (3, 1, 4, 0), (4, 1, 8, 0), (0x15, 1, 0x10, 0), (0x16, 1, 0x20, 0),
            (0x17, 1, 0x40, 0), (6, 2, 0x80, 0)]
GUIDE_TAGS = [(1, 1, 1, 0), (6, 2, 2, 0)]


# -- the book ---------------------------------------------------------------------

@dataclass
class Fragment:
    insert: int    # absolute position in flow 0 of the reassembled text
    selector: str
    file: int
    start: int     # offset within this file's run of fragments
    data: bytes


@dataclass
class TocLine:
    title: str
    fid: int
    off: int
    pos: int = 0


def _add_style(el, style: str) -> None:
    el.set("style", ";".join(filter(None, [(el.get("style") or "").strip().rstrip(";"), style])))


class Writer:
    def __init__(self, book: Epub, meta: Meta, progress=None):
        self.book, self.meta = book, meta
        self.progress = progress or (lambda fraction: None)
        self.resources: list[bytes] = []
        self.by_href: dict[str, int | None] = {}   # zip path -> resource index (0-based)
        self.flows: list[bytes] = []               # flows 1..n
        self.flow_ids: dict[bytes, int] = {}
        self.fragments: list[Fragment] = []
        self.skeletons: list[tuple[int, int, int]] = []  # fragment count, start, length
        self.files: dict[str, int] = {}            # zip path -> file number
        self.first_fragment: list[int] = []
        self.anchors: dict[tuple[int, str], tuple[int, int]] = {}  # (file, id) -> (fid, off)
        self.links: list[tuple[str, str]] = []
        self.chunks: list[bytes] = []              # flow 0 in storage order
        self.encryption = book.encryption()
        self.aid = 0
        self.widths: dict[int, int] = {}
        self.sheets: dict[str, str] = {}

    # -- resources ----------------------------------------------------------------
    def add_resource(self, data: bytes) -> int:
        self.resources.append(data)
        return len(self.resources) - 1

    def image(self, href: str) -> int | None:
        """Resource index for a raster picture inside the EPUB."""
        real = self.book.real_name(href) if href else None
        if real is None:
            return None
        if real not in self.by_href:
            data = for_kindle(self.book.read(real))
            self.by_href[real] = self.add_resource(data) if data and len(data) < 15_000_000 else None
        return self.by_href[real]

    def is_wide(self, index: int) -> bool:
        """Whether a picture is a real one, and not a letter or ornament sized to sit in a line of text."""
        if index not in self.widths:
            self.widths[index] = image_width(self.resources[index])
        return self.widths[index] >= 300

    def inline(self, uri: str) -> int | None:
        """A picture written into the page itself as a data: address."""
        head, _, data = uri.partition(",")
        if not head.lower().endswith(";base64"):
            return None
        try:
            raw = base64.b64decode(re.sub(r"\s", "", htmllib.unescape(data)))
        except (binascii.Error, ValueError):
            return None
        key = "data:" + hashlib.sha256(raw).hexdigest()
        if key not in self.by_href:
            raw = for_kindle(raw)
            self.by_href[key] = self.add_resource(raw) if raw else None
        return self.by_href[key]

    def embed(self, index: int, mime: bool = True) -> str:
        link = f"kindle:embed:{b32(index + 1, 4)}"
        kind = sniff_image(self.resources[index]) if mime else None
        return f"{link}?mime={kind[1]}" if kind else link

    def font(self, href: str) -> str | None:
        real = self.book.real_name(href) if href else None
        if real is None:
            return None
        if real not in self.by_href:
            data = self._plain_font(real)
            index = None
            if sound_font(data):
                index = self.add_resource(b"FONT" + struct.pack(">5I", len(data), 1, 24, 0, 24) + zlib.compress(data, 9))
            self.by_href[real] = index
        index = self.by_href[real]
        return None if index is None else self.embed(index, mime=False)

    def _plain_font(self, real: str) -> bytes:
        data = self.book.read(real)
        method = self.encryption.get(real)
        if method not in FONT_OBFUSCATION:
            return data
        uid = self.book.unique_id()
        if method.startswith("http://www.idpf.org"):
            key, reach = hashlib.sha1(re.sub(r"[\x20\x09\x0d\x0a]", "", uid).encode()).digest(), 1040
        else:
            digits = re.sub(r"[^0-9a-fA-F]", "", uid.split(":")[-1])
            if len(digits) != 32:
                return data
            key, reach = bytes.fromhex(digits), 1024
        head = bytes(b ^ key[i % len(key)] for i, b in enumerate(data[:reach]))
        return head + data[reach:]

    # -- flows -----------------------------------------------------------------------
    def add_flow(self, data: bytes, mime: str) -> str | None:
        if not data.strip():
            return None  # a Kindle refuses a book with an empty flow
        if data not in self.flow_ids:
            self.flows.append(data)
            self.flow_ids[data] = len(self.flows)
        return f"kindle:flow:{b32(self.flow_ids[data], 4)}?mime={mime}"

    def css(self, text: str, base: str, seen: frozenset = frozenset()) -> str:
        text = drop_comments(text)
        text = re.sub(r"@charset[^;]*;", "", text)

        def include(m):
            href = self.book.real_name(resolve_href(base, m.group(1) or m.group(2) or "")[0] or "")
            if not href or href in seen or len(seen) > 10:
                return ""
            return for_media(self.css(decode_css(self.book.read(href)), href, seen | {href}), m.group(3))

        def url(m):
            target = m.group(1) or m.group(2) or re.sub(r"\\(.)", r"\1", m.group(3) or "")
            if target.startswith("kindle:"):
                return m.group(0)
            if target[:5].lower() == "data:":
                index = self.inline(target)
                return f"url({self.embed(index)})" if index is not None else "url()"
            href = resolve_href(base, target.strip())[0]
            if not href or not self.book.has(href):
                return "url()"
            data = self.book.read(href)[:16]
            if sniff_image(data):
                index = self.image(href)
                link = self.embed(index) if index is not None else None
            else:
                link = self.font(href)
            return f"url({link})" if link else "url()"

        text = re.sub(r"""@import\s+(?:url\(\s*["']?([^"')]+)["']?\s*\)|["']([^"']+)["'])([^;]*);""", include, text, flags=re.I)
        text = re.sub(r"""url\(\s*(?:"([^"]*)"|'([^']*)'|((?:\\.|[^"'()\\\s])*))\s*\)""", url, text, flags=re.I)
        # A font face with no usable source would shadow the reader's own font.
        text = re.sub(r"@font-face\s*\{[^}]*\}", lambda m: m.group(0) if "kindle:embed" in m.group(0) else "", text)
        return balanced(text).strip()

    # -- pages -----------------------------------------------------------------------
    def build_pages(self) -> None:
        spine = self.book.spine
        if not spine:
            raise QuireError("This EPUB lists no readable pages.")
        self.files = {item.href: i for i, item in enumerate(spine)}
        position = 0
        for number, item in enumerate(spine):
            tree = clean(parse_html(self.book.read(item.href)))
            position = self.add_page(number, item.href, tree, position)
            self.progress(0.6 * (number + 1) / len(spine))
        self.text = b"".join(self.chunks)

    def next_aid(self) -> str:
        self.aid += 1
        return b32(self.aid)

    def prepare(self, tree, href: str) -> None:
        """Point every reference at its Kindle equivalent and give elements their aid."""
        head, body = tree.find("head"), tree.find("body")
        for el in list(head):
            if el.tag == "style":
                link = self.add_flow(for_media(self.css("".join(el.itertext()), href), el.get("media")).encode("utf-8"), "text/css")
            elif el.tag == "link":
                path = self.book.real_name(resolve_href(href, el.get("href") or "")[0] or "")
                if path and path not in self.sheets:  # every page names the same few, and each may bring fonts
                    self.sheets[path] = self.css(decode_css(self.book.read(path)), path, frozenset({path}))
                link = self.add_flow(for_media(self.sheets[path], el.get("media")).encode("utf-8"), "text/css") if path else None
            else:
                continue
            new = etree.Element("link", rel="stylesheet", type="text/css", href=link or "")
            if link:
                head.replace(el, new)
            else:
                head.remove(el)
        title = head.find("title")
        if title is None:
            title = etree.SubElement(head, "title")
        if not (title.text or "").strip():  # <title/> makes some parsers swallow the page
            title.text = self.meta.title or "Untitled"

        for svg in list(body.iter(f"{{{SVG}}}svg")):
            if any(True for _ in svg.iterancestors(f"{{{SVG}}}svg")):
                continue
            self.replace_svg(svg, href)
        for table in list(body.iter("table")):
            rows = list(table.iter("tr", "td", "th"))
            if len(etree.tostring(table)) > FRAGMENT and sum(r.tag != "tr" for r in rows) <= sum(r.tag == "tr" for r in rows):
                # Nothing is side by side in it: it only holds the page together, and would be one piece that can't be taken apart.
                for el in [table, *rows, *table.iter("thead", "tbody", "tfoot", "caption")]:
                    el.tag = "div"
        for el in body.iter():
            if not isinstance(el.tag, str) or el.tag.startswith("{"):
                continue
            if el.tag == "img":
                self.picture(el, href)
            if el.tag == "blockquote" and sum(a.tag == "blockquote" for a in el.iterancestors()) >= 3:
                # Quotes nested a dozen deep would leave room for one letter per line.
                _add_style(el, "margin-left:0;margin-right:0;padding-left:0;padding-right:0")
            if el.tag == "style":
                el.text = for_media(self.css("".join(el.itertext()), href), el.get("media"))
            for key in ("poster", "background", "srcset", "data"):
                el.attrib.pop(key, None)
            if el.tag in ("audio", "video", "source", "track"):
                el.attrib.pop("src", None)
            if el.tag == "a" and el.get("href") is not None:
                self.link(el, href)
            if "style" in el.attrib and "url(" in el.get("style"):
                el.set("style", self.css(el.get("style"), href))
        if not len(body) and not (body.text or "").strip():
            etree.SubElement(body, "p").text = "\u00a0"
        for el in body.iter():
            if isinstance(el.tag, str):
                if not el.tag.startswith("{") and el.tag not in NO_AID and not self.in_table(el):
                    el.attrib.pop("aid", None)
                    el.set("aid", self.next_aid())
                if len(el) == 0 and not el.text and el.tag not in VOID_TAGS:
                    el.text = ""

    def in_table(self, el) -> bool:
        return any(a.tag == "table" for a in el.iterancestors())

    def picture(self, el, href: str) -> None:
        src = el.get("src") or ""
        if src.startswith("kindle:"):  # already placed, by replace_svg
            return
        if src[:5].lower() == "data:":
            src, index = "", self.inline(src)
        else:
            src = resolve_href(href, src)[0]
            index = self.image(src) if src else None
        if index is not None:
            el.set("src", self.embed(index))
            if self.is_wide(index):  # sized for another screen, it would run off this one or be stretched
                _add_style(el, "max-width:100%;height:auto")
            return
        real = self.book.real_name(src) if src else None
        if real and (real.lower().endswith(".svg") or self.book.by_href.get(real) and
                     self.book.by_href[real].type == "image/svg+xml"):
            try:
                svg = etree.fromstring(self.book.read(real), etree.XMLParser(resolve_entities=False, no_network=True))
                link = self.svg_flow(svg, real)
            except (etree.XMLSyntaxError, ValueError):
                link = None
            if link:
                el.set("src", link)
                return
        # An <img> that shows nothing trips some readers up. What points to it still has to find it.
        name = el.get("id")
        el.tag = "span"
        el.attrib.clear()
        if name:
            el.set("id", name)

    def svg_flow(self, svg, href: str) -> str | None:
        for el in list(svg.iter()):
            if not isinstance(el.tag, str):
                continue
            if local(el) == "script" and el.getparent() is not None:
                el.getparent().remove(el)
                continue
            for key in ("href", f"{{{XLINK}}}href"):
                value = el.get(key)
                if value and not value.startswith("#") and not value.startswith("kindle:"):
                    index = self.image(resolve_href(href, value)[0]) if local(el) == "image" else None
                    if index is not None:
                        el.set(key, self.embed(index))
                    else:
                        el.attrib.pop(key)
        return self.add_flow(etree.tostring(svg, encoding="utf-8", with_tail=False), "image/svg+xml")

    def replace_svg(self, svg, href: str) -> None:
        """An <svg> that merely frames one picture becomes <img>; any other becomes its own flow."""
        pictures = [e for e in svg.iter(f"{{{SVG}}}image")]
        shapes = [e for e in svg.iter() if isinstance(e.tag, str) and local(e) in
                  ("path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "text", "use")]
        img = etree.Element("img", alt=svg.get("aria-label") or "")
        if len(pictures) == 1 and not shapes:
            src = pictures[0].get(f"{{{XLINK}}}href") or pictures[0].get("href") or ""
            index = self.image(resolve_href(href, src)[0])
            if index is not None:
                img.set("src", self.embed(index))
        else:
            link = self.svg_flow(svg, href)
            if link:
                img.set("src", link)
        if svg.get("id"):
            img.set("id", svg.get("id"))
        img.tail = svg.tail
        svg.tail = None
        svg.getparent().replace(svg, img)

    def link(self, el, href: str) -> None:
        target = el.get("href")
        path, fragment = resolve_href(href, target)
        real = self.book.real_name(path) if path else None
        if real in self.files:
            # Same width as the finished link, so patching it later moves nothing.
            el.set("href", f"kindle:pos:fid:0000:off:{b32(len(self.links), 10)}")
            self.links.append((real, fragment))
        elif path or not re.match(r"(https?|mailto|tel):", target.strip(), re.I):
            el.attrib.pop("href")

    def add_page(self, number: int, href: str, tree, start: int) -> int:
        self.prepare(tree, href)
        body = tree.find("body")
        lang = tree.get("lang") or language_tag(self.meta.language)
        attrs = f' lang="{htmllib.escape(lang)}" xml:lang="{htmllib.escape(lang)}"' if lang else ""
        for key in ("dir", "class", "style"):
            if tree.get(key) and "url(" not in tree.get(key).lower():
                attrs += f' {key}="{htmllib.escape(tree.get(key))}"'
        head = etree.tostring(tree.find("head"), encoding="utf-8", with_tail=False)
        shell = bytearray(f'<?xml version="1.0" encoding="UTF-8"?>\n<html xmlns="http://www.w3.org/1999/xhtml"{attrs}>'
                          .encode("utf-8") + head)
        made: list[Fragment] = []
        used = 0

        def walk(el):
            """Put el's own tags in the shell and its contents in fragments."""
            opening, closing = tags_of(el)
            shell.extend(opening)
            pending, size, selector = [], 0, f"P-//*[@aid='{el.get('aid')}']"

            def flush():
                nonlocal used, pending, size
                blob = b"".join(pending)
                if blob.strip():
                    made.append(Fragment(start + len(shell) + used, selector, number, used, blob))
                    used += len(blob)
                else:  # a fragment with nothing to show is one that the Kindle can't place
                    shell.extend(blob)
                pending, size = [], 0

            def add(data: bytes):
                nonlocal size
                if size and size + len(data) > FRAGMENT:
                    flush()
                pending.append(data)
                size += len(data)

            for piece in text_pieces(el.text):
                add(piece)
            for child in el:
                raw = etree.tostring(child, encoding="utf-8", with_tail=False)
                if len(raw) > FRAGMENT and child.get("aid") and (len(child) or (child.text or "").strip()):
                    flush()
                    walk(child)
                    selector = f"S-//*[@aid='{child.get('aid')}']"
                else:
                    add(raw)
                for piece in text_pieces(child.tail):
                    add(piece)
            flush()
            shell.extend(closing)

        walk(body)
        shell.extend(b"</html>")
        if not made:
            raise QuireError("A page in this book couldn't be laid out for Kindle.")
        self.first_fragment.append(len(self.fragments))
        base = len(self.fragments)
        for i, frag in enumerate(made):
            for m in anchors_in(frag.data):
                name = htmllib.unescape(m.group(1).decode("utf-8"))
                self.anchors.setdefault((number, name), (base + i, m.start()))
        # Ids on elements whose tags live in the shell: use the next fragment after them.
        for m in anchors_in(bytes(shell)):
            name = htmllib.unescape(m.group(1).decode("utf-8"))
            after = next((i for i, f in enumerate(made) if f.insert - start - f.start > m.start()), len(made) - 1)
            self.anchors.setdefault((number, name), (base + after, 0))
        self.fragments += made
        self.skeletons.append((len(made), start, len(shell)))
        self.chunks.append(bytes(shell))
        self.chunks += [f.data for f in made]
        return start + len(shell) + used

    def locate(self, href: str, fragment: str) -> tuple[int, int]:
        number = self.files[href]
        return self.anchors.get((number, fragment)) or (self.first_fragment[number], 0)

    def patch_links(self) -> None:
        def patch(m):
            fid, off = self.locate(*self.links[int(m.group(1), 32)])
            return f"kindle:pos:fid:{b32(fid, 4)}:off:{b32(off, 10)}".encode("ascii")
        before = len(self.text)
        self.text = re.sub(rb"kindle:pos:fid:0000:off:([0-9A-V]{10})", patch, self.text)
        assert len(self.text) == before
        if len(self.fragments) >= 32 ** 4:
            raise QuireError("This book has too many parts for the Kindle format.")

    # -- navigation --------------------------------------------------------------------
    def toc_lines(self) -> list[TocLine]:
        """The table of contents in reading order. The Kindle list is flat, so parents come first."""
        out: list[TocLine] = []

        def walk(entries):
            for e in entries:
                if e.href in self.files:
                    fid, off = self.locate(e.href, e.fragment)
                    out.append(TocLine(e.title, fid, off, self.fragments[fid].insert + off))
                walk(e.children)
        walk(self.book.toc())
        if not out:
            fid = self.first_fragment[0]
            out = [TocLine(self.meta.title or "Start", fid, 0, self.fragments[fid].insert)]
        out.sort(key=lambda t: t.pos)
        merged: list[TocLine] = []
        for t in out:
            if merged and merged[-1].pos == t.pos:
                if t.title != merged[-1].title and ": " not in merged[-1].title:  # "Part One: Chapter 1", never a long chain
                    merged[-1].title += f": {t.title}"
            else:
                merged.append(t)
        return merged

    def start_page(self) -> int:
        """The first page after a cover, where reading should begin."""
        cover = self.book.cover_item()
        if len(self.files) > 1 and cover:
            data = self.book.read(self.book.spine[0].href)
            if posixpath.basename(cover.href).encode() in data and len(re.sub(rb"<[^>]+>|\s", b"", data)) < 200:
                return 1
        return 0

    # -- output --------------------------------------------------------------------------
    def write(self, dest: Path) -> None:
        m = self.meta
        cover_at = None
        if m.cover:
            jpeg = m.cover if m.cover[6:10] == b"JFIF" else to_jpeg(m.cover, (1600, 2560))
            thumb = to_jpeg(m.cover, (330, 470), 80)
            if jpeg and thumb:
                cover_at = self.add_resource(jpeg)
                self.add_resource(thumb)
        self.build_pages()
        self.patch_links()
        toc = self.toc_lines()
        text_end = len(self.text)
        spans = [(0, text_end)]
        for flow in self.flows:
            spans.append((spans[-1][1], spans[-1][1] + len(flow)))
        whole = self.text + b"".join(self.flows)

        bounds = [t.pos for t in toc] + [text_end]
        records: list[bytes] = []
        count = -(-len(whole) // RECORD)
        for i in range(count):
            a = i * RECORD
            piece = whole[a:a + RECORD]
            packed = palmdoc_compress(piece)
            extra = 0
            while a + RECORD + extra < len(whole) and extra < 3 and whole[a + RECORD + extra] & 0xC0 == 0x80:
                extra += 1
            packed += whole[a + RECORD:a + RECORD + extra] + bytes([extra])
            records.append(packed + tbs(bounds, a, min(a + RECORD, text_end)))
            if i % 32 == 0:
                self.progress(0.6 + 0.3 * i / count)
        text_records = len(records)
        slack = -sum(map(len, records)) % 4
        if slack:
            records.append(b"\0" * slack)
        first_other = len(records) + 1

        def put(group: list[bytes]) -> int:
            at = len(records) + 1
            records.extend(group)
            return at

        selectors = Strings()
        entries = [(b"%010d" % f.insert, b"\x0f" + vwi(selectors.add(f.selector)) + vwi(f.file) + vwi(n) + vwi(f.start)
                    + vwi(len(f.data))) for n, f in enumerate(self.fragments)]
        fragment_at = put(index_records(FRAGMENT_TAGS, entries, selectors))
        entries = [(b"SKEL%010d" % n, b"\x0a" + vwi(c) * 2 + (vwi(a) + vwi(size)) * 2)
                   for n, (c, a, size) in enumerate(self.skeletons)]
        skeleton_at = put(index_records(SKELETON_TAGS, entries))
        start = self.start_page()
        titles, guide = Strings(), []
        if start:
            guide.append((b"cover", b"\x03" + vwi(titles.add("Cover")) + vwi(self.first_fragment[0]) + vwi(0)))
        guide.append((b"text", b"\x03" + vwi(titles.add("Start")) + vwi(self.first_fragment[start]) + vwi(0)))
        nav = next((i for i in self.book.items.values() if "nav" in i.properties.split() and i.href in self.files), None)
        if nav:
            guide.append((b"toc", b"\x03" + vwi(titles.add("Contents")) + vwi(self.first_fragment[self.files[nav.href]]) + vwi(0)))
        guide_at = put(index_records(GUIDE_TAGS, sorted(guide), titles))
        names = Strings()
        width = max(2, len(f"{len(toc) - 1:X}"))
        entries = [(f"{n:0{width}X}".encode(), b"\x8f" + vwi(t.pos) + vwi(bounds[n + 1] - t.pos) + vwi(names.add(t.title))
                    + vwi(0) + vwi(t.fid) + vwi(t.off)) for n, t in enumerate(toc)]
        ncx_at = put(index_records(NCX_TAGS, entries, names))
        resource_at = put(self.resources) if self.resources else NONE
        fdst_at = put([b"FDST" + struct.pack(">2I", 12, len(spans)) + b"".join(struct.pack(">2I", *s) for s in spans)])
        flis_at = put([bytes.fromhex("464C4953000000080041000000000000FFFFFFFF000100030000000300000001FFFFFFFF")])
        fcis = b"FCIS" + struct.pack(">6I", 20, 16, len(spans) if len(spans) < 3 else 2, 0, len(whole), 0)
        fcis += struct.pack(">I", 0x20) if len(spans) == 1 else struct.pack(">3I", 0x28, 0, 0x28)
        fcis_at = put([fcis + struct.pack(">I2HI", 8, 1, 1, 0)])
        put([b"\xe9\x8e\r\n"])

        uid = m.uid or str(uuid.uuid4())
        exth = self.exth(uid, cover_at, self.fragments[self.first_fragment[start]].insert)
        title = (m.title or "Untitled").encode("utf-8")[:500].decode("utf-8", "ignore").encode("utf-8")
        head = bytearray(280)
        struct.pack_into(">2HI4H", head, 0, 2, 0, len(whole), text_records, RECORD, 0, 0)
        struct.pack_into(">4s5I", head, 16, b"MOBI", 264, 2, 65001,
                         int.from_bytes(hashlib.sha256(uid.encode()).digest()[:4], "big"), 8)
        head[40:80] = b"\xff" * 40
        struct.pack_into(">3I", head, 80, first_other, 280 + len(exth), len(title))
        struct.pack_into(">I", head, 92, language_code(m.language))
        struct.pack_into(">2I", head, 104, 8, resource_at)
        struct.pack_into(">I", head, 128, 0x50 | (0x1000 if any(r[:4] == b"FONT" for r in self.resources) else 0))
        struct.pack_into(">2I", head, 164, NONE, NONE)
        struct.pack_into(">6I", head, 192, fdst_at, len(spans), fcis_at, 1, flis_at, 1)
        struct.pack_into(">I", head, 224, NONE)
        head[232:240] = b"\xff" * 8
        struct.pack_into(">6I", head, 240, 3, ncx_at, fragment_at, skeleton_at, NONE, guide_at)
        struct.pack_into(">4I", head, 264, NONE, 0, NONE, 0)
        record0 = pad4(bytes(head) + exth + title + b"\0\0") + b"\0" * 8192
        self.save(dest, [record0, *records], title)
        self.progress(0.95)

    def exth(self, uid: str, cover_at: int | None, start: int) -> bytes:
        m, rows = self.meta, []

        def text(kind, value):
            if value:
                rows.append((kind, str(value).encode("utf-8")))

        def number(kind, value):
            rows.append((kind, struct.pack(">I", value)))

        for a in m.authors or ["Unknown"]:
            text(100, a)
        text(101, m.publisher)
        text(103, m.description[:6000])
        text(104, m.identifiers.get("isbn"))
        for t in m.tags[:40]:
            text(105, t)
        text(106, m.pubdate)
        text(112, f"quire:{uid}")
        text(113, uid)
        number(116, start)
        if self.resources:
            number(125, len(self.resources))
            number(131, 0)
        if cover_at is not None:
            text(129, f"kindle:embed:{b32(cover_at + 1, 4)}")
            number(201, cover_at)
            number(202, cover_at + 1)
            number(203, 0)
        for kind, value in ((204, 200), (205, 2), (206, 9), (207, 0)):
            number(kind, value)
        text(501, "EBOK")
        text(503, m.title or "Untitled")
        text(524, language_tag(m.language) or "en")
        text(525, "horizontal-rl" if self.book.rtl else "horizontal-lr")
        text(527, "rtl" if self.book.rtl else "ltr")
        text(528, "true")
        body = b"".join(struct.pack(">2I", k, len(v) + 8) + v for k, v in rows)
        return pad4(b"EXTH" + struct.pack(">2I", 12 + len(body), len(rows)) + body)

    @staticmethod
    def save(dest: Path, records: list[bytes], title: bytes) -> None:
        n = len(records)
        if n > 0xFFFF:
            raise QuireError("This book is too large for the Kindle format.")
        name = re.sub(rb"[^A-Za-z0-9._-]+", b"_", title)[:31] or b"book"
        stamp = int(time.time())
        head = struct.pack(">32s2H6I8s2IH", name, 0, 0, stamp, stamp, 0, 0, 0, 0, b"BOOKMOBI", 2 * n - 1, 0, n)
        at, table = 78 + 8 * n + 2, bytearray()
        for i, r in enumerate(records):
            table += struct.pack(">2I", at, 2 * i)
            at += len(r)
        if at > 0xFFFFFFFF:
            raise QuireError("This book is too large for the Kindle format.")
        with open(dest, "wb") as f:
            f.write(head + table + b"\0\0")
            f.writelines(records)


VOID_TAGS = {"br", "hr", "img", "col", "wbr", "area", "input", "source", "track", "link", "meta"}


def tags_of(el) -> tuple[bytes, bytes]:
    """The serialised start and end tag of an element, without its contents."""
    shell = etree.Element(el.tag)
    for k, v in el.attrib.items():
        shell.set(k, v)
    shell.text = "\u0001".replace("\u0001", "X")
    data = etree.tostring(shell, encoding="utf-8")
    cut = data.rindex(b">X</") + 1
    return data[:cut], data[cut + 1:]


def escape_text(text: str | None) -> bytes:
    if not text:
        return b""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").encode("utf-8")


def text_pieces(text: str | None):
    """Text in pieces that each fit in a fragment, cut behind a space where there is one."""
    data = escape_text(text)
    if len(data) <= FRAGMENT:
        if data:
            yield data
        return
    held = b""
    for word in re.findall(r"\S{1,1000}\s{0,1000}|\s{1,1000}", text):  # 1000 letters are at most 5000 bytes
        word = escape_text(word)
        if held and len(held) + len(word) > FRAGMENT:
            yield held
            held = b""
        held += word
    yield held


def anchors_in(data: bytes):
    """Every place a link can point to. Ids come first, so they win over old-style names."""
    yield from re.finditer(rb'<[^<>]*?\sid="([^"]*)"', data)
    yield from re.finditer(rb'<a\b[^<>]*?\sname="([^"]*)"', data)


def drop_comments(text: str) -> str:
    out, at = [], 0
    while (start := text.find("/*", at)) >= 0:
        out.append(text[at:start])
        end = text.find("*/", start + 2)
        if end < 0:
            return "".join(out)
        at = end + 2
    return "".join(out) + text[at:]


def for_media(css: str, media: str | None) -> str:
    """Keep a stylesheet to the media it was written for, so that print rules don't reach the screen."""
    media = " ".join((media or "").split()).lower()
    kinds = {m.strip() for m in media.split(",")} - {""}
    if not css or not kinds or kinds & {"all", "screen"}:
        return css
    if all(re.match(r"(only )?(print|speech|aural|braille|tty|tv|projection|embossed)\b", k) for k in kinds) or re.search(r"[{};]", media):
        return ""
    return f"@media {media}{{{css}}}"


def decode_css(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return xml_text(data.decode("utf-16", "replace"))
    return xml_text(data.decode("utf-8-sig", "replace"))


def balanced(css: str) -> str:
    """A stylesheet whose braces pair up, so that a slip in one can't reach into what follows it."""
    out, at, depth = [], 0, 0
    for m in re.finditer(r""""(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|[{}]""", css):
        if m[0] == "{":
            depth += 1
        elif m[0] == "}" and depth:
            depth -= 1
        elif m[0] == "}":
            out.append(css[at:m.start()])
            at = m.end()
    return "".join([*out, css[at:], "}" * depth])


def sound_font(data: bytes) -> bool:
    """Whether a font is of a kind Kindles take, with all of its tables there."""
    if data[:4] not in (b"\0\1\0\0", b"OTTO", b"true") or len(data) < 12:
        return False
    count = int.from_bytes(data[4:6], "big")
    rows = [struct.unpack_from(">4s3I", data, 12 + 16 * i) for i in range(count)] if 0 < count < 200 and len(data) >= 12 + 16 * count else []
    return {b"cmap", b"head", b"hmtx"} <= {r[0] for r in rows} and all(at + size <= len(data) for _, _, at, size in rows)


def tbs(bounds: list[int], a: int, b: int, kind: int = 8) -> bytes:
    """Trailing bytes telling the reader which contents entries touch this text record. The kind is 8 in AZW3 and 0 in MOBI."""
    touching = [i for i in range(len(bounds) - 1) if bounds[i] < b and bounds[i + 1] > a] if a < b else []
    if not touching:
        return b"\x81"
    first, count = touching[0], len(touching)
    spans = count == 1 and bounds[first] < a and bounds[first + 1] > b
    flags = 2 | (4 if count > 1 else 0) | (1 if spans else 0)
    data = vwi(first << 3 | flags) + vwi(kind)
    if count > 1:
        data += bytes([min(count, 255)])
    if spans:
        data += vwi(0)
    size = len(data) + 1
    while len(vwi_back(size)) + len(data) != size:
        size = len(vwi_back(size)) + len(data)
    return data + vwi_back(size)


PRIMARY = {"ar": 1, "bg": 2, "ca": 3, "zh": 4, "cs": 5, "da": 6, "de": 7, "el": 8, "en": 9, "es": 10, "fi": 11, "fr": 12,
           "he": 13, "hu": 14, "is": 15, "it": 16, "ja": 17, "ko": 18, "nl": 19, "no": 20, "nb": 20, "pl": 21, "pt": 22,
           "ro": 24, "ru": 25, "sk": 27, "sv": 29, "tr": 31, "uk": 34, "af": 54,
           "hr": 26, "sr": 26, "sl": 36, "fa": 41, "vi": 42, "hi": 57, "nn": 20, "et": 37, "lv": 38, "lt": 39, "th": 30, "id": 33,
           "eu": 45, "ga": 60, "cy": 82, "la": 118, "gl": 86, "ur": 32, "ms": 62, "bn": 69, "ta": 73, "te": 74, "mr": 78}
REGION = {("en", "us"): 4, ("en", "gb"): 8, ("en", "au"): 12, ("en", "ca"): 16, ("pt", "br"): 4, ("zh", "tw"): 4,
          ("zh", "cn"): 8, ("fr", "ca"): 12, ("de", "at"): 12, ("de", "ch"): 8}


def language_code(tag: str) -> int:
    main, _, rest = (language_tag(tag) or "en").lower().partition("-")
    return REGION.get((main, rest.split("-")[-1]), 0) << 8 | PRIMARY.get(main, 0)


def write_azw3(source: str | Path, dest: str | Path, meta: Meta, progress=None) -> None:
    """Convert an EPUB file to AZW3, then read the result back to make sure it is intact."""
    with Epub(source) as book:
        if book.drm:
            raise QuireError("This EPUB is locked with DRM, so Quire can't convert it.")
        writer = Writer(book, meta, progress)
        writer.write(Path(dest))
        verify(Path(dest), writer)
    if progress:
        progress(1.0)


def verify(path: Path, writer: Writer) -> None:
    from .mobi_read import MobiFile, misplaced
    f = MobiFile(path)
    if f.kf8 is None or f.raw_text(f.kf8) != writer.text + b"".join(writer.flows) or misplaced(f):
        raise QuireError("The converted book failed its own check, so it was discarded.")
    f.contents()
