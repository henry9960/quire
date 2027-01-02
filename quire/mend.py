"""Put damaged EPUBs back together, as far as what is in them allows.

A download that was cut short, a file with a few bad bytes, or a list of contents that is missing or broken: the chapters are
usually all there. Nothing here changes the file itself. `Epub` reads the mended copy, so whatever is made from it is whole.
"""
from __future__ import annotations

import contextlib
import io
import logging
import posixpath
import re
import struct
import zipfile
import zlib
from html import escape
from pathlib import Path
from urllib.parse import quote

from lxml import etree

from .util import local, namespace

log = logging.getLogger("quire")
MOST = 500 << 20  # a mended copy is held in memory
STEP = 4096
PAGES = (".xhtml", ".html", ".htm", ".xht")
TYPES = {".xhtml": "application/xhtml+xml", ".html": "application/xhtml+xml", ".htm": "application/xhtml+xml", ".xht": "application/xhtml+xml",
         ".css": "text/css", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".svg": "image/svg+xml",
         ".webp": "image/webp", ".ttf": "font/ttf", ".otf": "font/otf", ".ncx": "application/x-dtbncx+xml"}
NS_OPF = "http://www.idpf.org/2007/opf"
NS_DC = "http://purl.org/dc/elements/1.1/"
DUBLIN = {"title", "creator", "subject", "description", "publisher", "contributor", "date", "type", "format", "identifier", "source", "language",
          "relation", "coverage", "rights"}
CONTAINER = ('<?xml version="1.0" encoding="utf-8"?>\n<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
             '<rootfile full-path="{}" media-type="application/oebps-package+xml"/></rootfiles></container>')


def unpack(packed: bytes, method: int, most: int = MOST) -> tuple[bytes, int | None]:
    """(what can be had of an entry, how many packed bytes it took or None when it breaks off)."""
    if method == 0:
        return packed[:most], len(packed)
    if method != 8:
        return b"", None
    d, out, size = zlib.decompressobj(-15), [], 0
    for at in range(0, len(packed), STEP):
        before = d.copy()
        try:
            got = d.decompress(packed[at:at + STEP], most - size + 1)
        except zlib.error:  # a step that fails gives nothing, so this one is taken byte by byte
            with contextlib.suppress(zlib.error):
                for i in range(at, at + STEP):
                    out.append(before.decompress(packed[i:i + 1], most - size + 1))
            return b"".join(out), None
        out.append(got)
        size += len(got)
        if size > most:
            return b"", None
        if d.eof:
            return b"".join(out), min(at + STEP, len(packed)) - len(d.unused_data)
    return b"".join(out), None


def part_of(source, info: zipfile.ZipInfo, most: int) -> bytes:
    """What can be read of a damaged entry: up to where the damage is, or all of it with a few wrong letters."""
    with io.BytesIO(source) if isinstance(source, bytes) else open(source, "rb") as f:
        f.seek(info.header_offset)
        head = f.read(30)
        if head[:4] != b"PK\3\4":
            return b""
        f.seek(info.header_offset + 30 + sum(struct.unpack_from("<2H", head, 26)))
        return unpack(f.read(info.compress_size), info.compress_type, most)[0]


def entries(data: bytes):
    """(name, contents, whether it is whole) of everything in a zip file that lost its own list."""
    at, left = 0, MOST
    while (at := data.find(b"PK\3\4", at)) >= 0 and at + 30 <= len(data):
        needs, flags, method, _, _, crc, packed, size, name_len, extra = struct.unpack_from("<5H3I2H", data, at + 4)
        begin = at + 30 + name_len + extra
        raw = data[at + 30:at + 30 + name_len]
        if needs & 0xFF > 63 or method not in (0, 8) or not raw or begin > len(data) or re.search(rb"[\x00-\x1f]", raw) or flags & 1:
            at += 4
            continue
        try:
            name = raw.decode("utf-8")
        except UnicodeDecodeError:
            name = raw.decode("cp437")
        known = not flags & 8 or packed
        if known:
            body = data[begin:begin + packed]
        else:  # its size is said behind it
            end = data.find(b"PK\3\4", begin) if method == 0 else -1
            body = data[begin:end if end >= 0 else len(data)]
        got, used = unpack(body, method, left)
        whole = used is not None and (not known or len(body) == packed and zlib.crc32(got) == crc)
        left -= len(got)
        if left <= 0:
            return
        if not name.endswith("/"):
            yield name, got, whole
        at = begin + (packed if known else used or 0) if whole else at + 4


def salvage(source) -> tuple[bytes, set[str]] | None:
    """A new zip file with everything that is left in a broken one, and the names of what is only there in part."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    if data[:2] != b"PK" or len(data) > MOST:
        return None
    found: dict[str, tuple[bytes, bool]] = {}
    for name, got, whole in entries(data):
        if got and (name not in found or whole and not found[name][1]):
            found[name] = got, whole
    if not any(n.lower().endswith(PAGES) for n in found):
        return None
    log.info("a broken EPUB was read entry by entry: %d found", len(found))
    return pack({n: got for n, (got, _) in found.items()}), {n for n, (_, whole) in found.items() if not whole}


def pack(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_STORED) as z:
        for name, data in files.items():
            z.writestr(name, data)
    return out.getvalue()


def natural(name: str) -> list:
    """Sorts chapter 2 before chapter 10."""
    return [(0, int(p), "") if p.isdigit() and p.isascii() else (1, 0, p.casefold()) for p in re.split(r"(\d{1,18})", name)]


def in_order(pages: list[str], told: list[str]) -> list[str]:
    """Pages in reading order: the contents know best, and a page they don't name follows the one it is filed behind."""
    out = [p for p in dict.fromkeys(told) if p in pages]
    for i, page in enumerate(pages):
        if page not in out:
            out.insert(out.index(pages[i - 1]) + 1 if i else 0, page)
    return out


def package(root, opf_path: str, names: list[str], items: list, told: list[str]) -> bytes:
    """A new package file that lists everything in the book. From the old one, as far as there is one, come the title and the like,
    and `items`, in its order."""
    new = etree.Element(f"{{{NS_OPF}}}package", nsmap={None: NS_OPF}, version="2.0")
    metadata = etree.SubElement(new, f"{{{NS_OPF}}}metadata", nsmap={"dc": NS_DC, "opf": NS_OPF})
    if root is not None:
        for key in ("version", "unique-identifier"):
            if root.get(key):
                new.set(key, root.get(key))
        for el in list(root.iter()):
            name = local(el)
            if name in DUBLIN or name == "meta":
                el = etree.fromstring(etree.tostring(el, with_tail=False), etree.XMLParser(recover=True))
                if el is not None and (name == "meta" or (el.text or "").strip()):
                    for child in list(el):
                        el.remove(child)
                    el.tag, el.tail = f"{{{NS_OPF if name == 'meta' else NS_DC}}}{name}", None
                    metadata.append(el)
    manifest, spine = etree.SubElement(new, f"{{{NS_OPF}}}manifest"), etree.SubElement(new, f"{{{NS_OPF}}}spine")
    base, ids, aside = posixpath.dirname(opf_path), {}, set()

    def add(name, ident, kind, properties=""):
        while not ident or ident in ids.values():
            ident = f"quire-{len(ids)}" if not ident else ident + "x"
        ids[name] = ident
        el = etree.SubElement(manifest, f"{{{NS_OPF}}}item", id=ident, href=quote(posixpath.relpath(name, base or ".")))
        el.set("media-type", kind)
        if properties:
            el.set("properties", properties)
        if "nav" in properties.split():
            aside.add(name)
    known = {i.href: i for i in items}
    for i in items:
        if i.href not in ids:
            add(i.href, i.id, TYPES.get(posixpath.splitext(i.href)[1].lower()) or i.type or "application/octet-stream", i.properties)
    for name in sorted(names, key=natural):
        kind = TYPES.get(posixpath.splitext(name)[1].lower())
        if name not in ids and kind and not name.startswith("META-INF/"):
            add(name, "", kind)
    pages = [n for n in ids if n in names and n.lower().endswith(PAGES)]
    pages = [p for p in pages if p not in aside] or pages
    if not all(p in known for p in pages):
        pages.sort(key=natural)
    for page in in_order(pages, told):
        etree.SubElement(spine, f"{{{NS_OPF}}}itemref", idref=ids[page])
    if ncx := next((i for n, i in ids.items() if n.lower().endswith(".ncx")), None):
        spine.set("toc", ncx)
    return sound(new)


def sound(opf) -> bytes:
    """A package file as XML that every reader takes. Names and attributes that were garbled beyond use are left out."""
    data = etree.tostring(opf, xml_declaration=True, encoding="utf-8")
    try:
        etree.fromstring(data)
        return data
    except etree.XMLSyntaxError:
        pass
    known = {"": NS_OPF, "opf": NS_OPF, "dc": NS_DC}

    def copy(el, parent):
        space, name = namespace(el), local(el)
        if space not in known.values():
            space = NS_DC if parent is not None and local(parent) == "metadata" and name in DUBLIN else NS_OPF
        if not re.fullmatch(r"[A-Za-z_][\w.-]*", name):
            return
        new = etree.Element(f"{{{space}}}{name}", nsmap={None: NS_OPF, "dc": NS_DC, "opf": NS_OPF}) if parent is None else \
            etree.SubElement(parent, f"{{{space}}}{name}")
        for key, value in el.attrib.items():
            short = key.rpartition("}")[2].rpartition(":")[2]
            if re.fullmatch(r"[A-Za-z_][\w.-]*", short):
                new.set(f"{{{NS_OPF}}}{short}" if space == NS_DC and short in ("role", "file-as", "event", "scheme") else short, value)
        new.text, new.tail = el.text, el.tail
        for child in el:
            copy(child, new)
        return new
    return etree.tostring(copy(opf, None), xml_declaration=True, encoding="utf-8")


def container(opf_path: str) -> bytes:
    return CONTAINER.format(escape(opf_path)).encode()


# -- for Amazon -------------------------------------------------------------------------------------------------------------
# Send to Kindle turns a whole book away for one careless page, and says no more than "internal error".

def for_amazon(source: Path, dest: Path) -> bool:
    """Write a copy of an EPUB without what Amazon stumbles over. False when there is nothing wrong, and then no copy is made."""
    from .epub import Epub
    with Epub(source) as book:
        if book.drm:
            return False
        files = _Repairs(book).run()
        if not files:
            return False
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            spelt = book.spelling()
            for info in book.zip.infolist():
                if info.filename != "mimetype" and not info.is_dir():
                    data = files[info.filename] if info.filename in files else book.read(info.filename)
                    if data is not None:
                        out.writestr(spelt(info), data)
    return True


class _Repairs:
    def __init__(self, book):
        self.book, self.files = book, {}  # {name: its new contents, or None to leave it out}
        self.gone: set[str] = set()       # pictures that can't be shown
        self.opf = etree.fromstring(sound(book.opf))
        self.changed = False

    def run(self) -> dict[str, bytes | None]:
        from .epub import XHTML_TYPES
        items = list(self.book.by_href.values())
        kinds: dict[str, str] = {}
        for item in items:
            if item.type.startswith("image/") and item.type != "image/svg+xml":
                self.picture(item, kinds)
        fonts = self.book.encryption()  # only ever fonts here, and Amazon takes any encryption for a lock
        for name in [*fonts, "META-INF/encryption.xml"] if fonts else []:
            if real := self.book.real_name(name):
                self.files[real] = None
        for item in items:
            if item.type in XHTML_TYPES or item in self.book.spine:
                self.page(item.href)
            elif item.type == "application/x-dtbncx+xml" or item.href.lower().endswith(".ncx"):
                self.ncx(item.href)
        self.package(kinds)
        return self.files

    def picture(self, item, kinds: dict[str, str]) -> None:
        from .images import for_kindle, sniff_image
        data = self.book.read(item.href)
        good = for_kindle(data)
        if good is None:
            self.gone.add(item.href)
            self.files[item.href] = None
            return
        if good is not data:
            self.files[item.href] = good
        if (kind := sniff_image(good)[1]) != item.type:
            kinds[item.href] = kind

    def page(self, href: str) -> None:
        from .epub import parse_html, xml_strict
        from .xhtml import clean, serialise
        data = self.book.read(href)
        head = re.match(rb"\s*(?:\xef\xbb\xbf)?\s*<\?xml[^>]*\?>", data)
        says = re.search(rb"encoding\s*=\s*[\"']([\w-]+)", head[0]) if head else None
        try:
            data.decode("utf-8")
            root = etree.fromstring(data, xml_strict())
            sound = local(root).lower() == "html" and (not says or says[1].lower() in (b"utf-8", b"utf8"))
        except (etree.XMLSyntaxError, ValueError):
            sound = False
        if not sound:
            root = clean(parse_html(data))
        touched = self.links(root, href)
        if not sound:
            self.files[href] = serialise(root, self.book.by_href[href].id)
        elif touched:
            self.files[href] = etree.tostring(root.getroottree(), xml_declaration=True, encoding="utf-8")
        elif not says:
            self.files[href] = b'<?xml version="1.0" encoding="utf-8"?>\n' + (data[head.end():] if head else data.removeprefix(b"\xef\xbb\xbf")).lstrip()

    def links(self, root, href: str) -> bool:
        """Take out pictures that aren't there, and spell links as the files are. Returns whether anything changed."""
        changed = False
        for el in list(root.iter()):
            name = local(el).lower()
            key = {"img": "src", "link": "href", "a": "href"}.get(name)
            if not key:
                continue
            value = el.get(key)
            to, fixed = self.target(href, value)
            if name == "img" and not (value or "").lower().startswith(("data:", "http:", "https:")) and (to is None or to in self.gone):
                ident = el.get("id")
                el.tag = el.tag.replace("img", "span").replace("IMG", "span")
                el.attrib.clear()
                if ident:
                    el.set("id", ident)
                changed = True
            elif fixed:
                el.set(key, fixed)
                changed = True
        return changed

    def target(self, href: str, value: str | None) -> tuple[str | None, str | None]:
        """(the file a link leads to, the link as it should be when it is spelt wrong)."""
        from .epub import resolve_href
        path, fragment = resolve_href(href, value or "")
        if not value or not path or value.startswith("#"):
            return None, None
        real = self.book.real_name(path)
        if real and real != path and real.casefold() == path.casefold():
            return real, quote(posixpath.relpath(real, posixpath.dirname(href) or ".")) + (f"#{quote(fragment)}" if fragment else "")
        return real, None

    def body_id(self, page: str | None) -> str | None:
        from .epub import parse_html
        if page not in self.book.by_href:
            return None
        try:
            return next((e.get("id") for e in parse_html(self.book.read(page)).iter() if local(e).lower() == "body"), None)
        except ValueError:
            return None

    def ncx(self, href: str) -> None:
        from .epub import resolve_href
        from .util import parse_xml
        data = self.book.read(href)
        try:
            root, changed = etree.fromstring(data), False
        except (etree.XMLSyntaxError, ValueError):
            try:
                root, changed = parse_xml(data), True
            except (etree.XMLSyntaxError, ValueError):
                self.files[href] = None
                return
        bodies: dict[str | None, str | None] = {}
        for el in [e for e in root.iter() if local(e) == "content"]:
            value = el.get("src") or ""
            to, fixed = self.target(href, value)
            fragment = resolve_href(href, value)[1]
            if fragment:  # a line of the contents that points at a whole page by the name of its body
                if to not in bodies:
                    bodies[to] = self.body_id(to)
                if bodies[to] == fragment:
                    fixed = (fixed or value).partition("#")[0]
            if fixed:
                el.set("src", fixed)
                changed = True
        if changed:
            self.files[href] = etree.tostring(root, xml_declaration=True, encoding="utf-8")

    def package(self, kinds: dict[str, str]) -> None:
        from .epub import resolve_href
        book, path, changed = self.book, self.book.opf_path, False
        left: set[str | None] = set()
        seen: dict[str, str | None] = {}
        twice = False  # a file or an id that is listed more than once
        part = lambda name: next((e for e in self.opf if local(e) == name), ())  # noqa: E731
        for el in [e for e in part("manifest") if local(e) == "item"]:
            to = resolve_href(path, el.get("href") or "")[0]
            real = book.real_name(to) if to and to != path else None
            if real is None or real in seen or real in self.files and self.files[real] is None:
                twice = twice or real in seen
                if real not in seen:
                    left.add(el.get("id"))
                el.getparent().remove(el)
                changed = True
                continue
            if not el.get("id") or el.get("id") in seen.values():
                el.set("id", f"quire-again-{len(seen)}")
                changed = twice = True
            seen[real] = el.get("id")
            if not el.get("media-type"):
                el.set("media-type", TYPES.get(posixpath.splitext(real)[1].lower(), "application/octet-stream"))
                changed = True
            if real != to and real.casefold() == to.casefold():
                el.set("href", quote(posixpath.relpath(real, posixpath.dirname(path) or ".")))
                changed = True
            if real in kinds:
                el.set("media-type", kinds[real])
                changed = True
        ids = {e.get("id") for e in part("manifest") if local(e) == "item"}
        spine = next((e for e in self.opf if local(e) == "spine"), None)
        if spine is not None and (twice or not any(e.get("idref") in ids for e in spine)):  # its own may point at the wrong one
            for el in list(spine):
                spine.remove(el)
            for item in book.spine:
                if item.href in seen:
                    etree.SubElement(spine, spine.tag.replace("spine", "itemref"), idref=seen[item.href])
            changed = True
        for el in [e for e in part("spine") if local(e) == "itemref"]:
            if el.get("idref") not in ids:
                el.getparent().remove(el)
                changed = True
        for el in [e for e in self.opf.iter() if local(e) == "meta"]:
            if (el.get("name") or "").lower() == "cover" and el.get("content") in left:
                el.getparent().remove(el)
                changed = True
        for el in [e for e in self.opf.iter() if local(e) == "spine" and e.get("toc") and e.get("toc") not in ids]:
            el.attrib.pop("toc")
            changed = True
        for el in [e for e in self.opf.iter() if local(e) == "language"]:
            text = (el.text or "").strip()
            if not re.fullmatch(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*", text) or text[:3].lower() in ("und", "mul", "zxx", "mis"):
                el.text = "en"
                changed = True
        if changed:
            self.files[path] = etree.tostring(self.opf, xml_declaration=True, encoding="utf-8")
