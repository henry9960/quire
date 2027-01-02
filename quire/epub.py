"""Read EPUB files, and write updated metadata into a copy of one."""
from __future__ import annotations

import io
import logging
import posixpath
import re
import struct
import unicodedata
import zipfile
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlsplit

from lxml import etree

from . import mend
from .images import normalise_cover, sniff_image, to_png
from .meta import Meta
from .text import decode_page, drop_bad_references, expand_entities, xml_text
from .util import NEWER, QuireError, check_markup, isbn_clean, local, namespace, parse_xml, text_of, too_deep

NS_OPF = "http://www.idpf.org/2007/opf"
NS_DC = "http://purl.org/dc/elements/1.1/"
NS_XHTML = "http://www.w3.org/1999/xhtml"
NS_EPUB = "http://www.idpf.org/2007/ops"
XHTML_TYPES = {"application/xhtml+xml", "text/html", "application/x-dtbook+xml", "text/x-oeb1-document"}
FONT_OBFUSCATION = {"http://www.idpf.org/2008/embedding", "http://ns.adobe.com/pdf/enc#RC"}

MAX_ENTRY = 200 * 1024 * 1024
MAX_TOTAL = 2 * 1024 * 1024 * 1024


class BadEpub(QuireError):
    pass


@dataclass
class Item:
    id: str
    href: str  # path inside the zip
    type: str
    properties: str = ""


@dataclass
class TocEntry:
    title: str
    href: str  # path inside the zip
    fragment: str = ""
    children: list["TocEntry"] = field(default_factory=list)


def resolve_href(base_file: str, href: str) -> tuple[str, str]:
    """Resolve a relative link to (zip path, fragment). External links give ('', '')."""
    try:
        parts = urlsplit((href or "").strip())
    except ValueError:
        return "", ""
    if parts.scheme or parts.netloc:
        return "", ""
    fragment = unquote(parts.fragment)
    if not parts.path:
        return base_file, fragment
    path = posixpath.normpath(posixpath.join(posixpath.dirname(base_file), unquote(parts.path).replace("\\", "/")))
    if path.startswith("../") or path in ("..", "."):
        return "", ""
    return path.lstrip("/"), fragment


def _plain_name(name: str) -> str:
    return unicodedata.normalize("NFC", name.replace("\\", "/")).casefold()


def _spellings(info: zipfile.ZipInfo):
    """The names a page may use for this entry. Older zip tools wrote UTF-8 names without saying so."""
    yield _plain_name(info.filename)
    if not info.flag_bits & 0x800 and not info.filename.isascii():
        for code in ("utf-8", "cp932", "gb18030", "cp1251"):
            try:
                yield _plain_name(info.filename.encode("cp437").decode(code))
            except UnicodeError:
                pass


class Epub:
    def __init__(self, source: str | Path | bytes):
        self.hurt: set[str] = set()  # entries that can only be read in part
        self._headings: list[tuple[str, str]] | None = None
        self._source, self.cut = source, False  # cut: the file ends too early, so there may have been more
        try:
            self.zip = zipfile.ZipFile(io.BytesIO(source) if isinstance(source, bytes) else source)
        except (zipfile.BadZipFile, OSError, ValueError, struct.error, NotImplementedError) as e:
            found = mend.salvage(source)
            if not found:
                raise BadEpub(f"This file is not a readable EPUB ({e}).") from e
            self._source, self.hurt = found
            self.cut = True
            self.zip = zipfile.ZipFile(io.BytesIO(self._source))
        try:
            self._list()
            trouble = None
            try:
                self._load_opf()
            except BadEpub as e:
                trouble = e
            if trouble or not self.spine or self._lost:
                self._mend(trouble)
        except BaseException:
            self.zip.close()
            raise

    def _list(self) -> None:
        infos = self.zip.infolist()
        if sum(i.file_size for i in infos) > MAX_TOTAL:
            raise BadEpub("This EPUB unpacks to more than 2 GB, so Quire will not open it.")
        self._names = {i.filename: i.filename for i in infos}
        self._folded = {}
        for i in infos:
            for name in _spellings(i):
                self._folded.setdefault(name, i.filename)

    def _mend(self, trouble: BadEpub | None) -> None:
        """Read the book from a copy with a new package file, when its own is missing, broken or lists no pages."""
        names = [n for n in self._names if not n.endswith("/")]
        pages = [n for n in names if n.lower().endswith(mend.PAGES) and not n.startswith("META-INF/")]
        if not pages or sum(i.file_size for i in self.zip.infolist()) > mend.MOST:
            if trouble:
                raise trouble
            return
        if trouble:  # nothing of it was read
            self.opf = getattr(self, "opf", None)
            self.items, self.by_href, self.spine, self.toc_id, self.fixed_layout, self.missing = {}, {}, [], None, False, 0
            for name in names:
                if name.lower().endswith(".ncx"):
                    self.items[name] = Item(name, name, "application/x-dtbncx+xml")
        path = self.opf_path or ("OEBPS/content.opf" if all(p.startswith("OEBPS/") for p in pages) else "content.opf")
        if trouble or not self.spine:
            if not any("nav" in i.properties.split() for i in self.items.values()):
                for name in [p for p in pages if len(pages) > 1 and b"<nav" in (page := self.read(p)) and b"toc" in page]:
                    known = self.by_href.get(name)
                    self.items[known.id if known else name] = Item(known.id if known else "", name, "application/xhtml+xml", "nav")
            told, entries = [], self._listed_toc()
            while entries:
                told.append(entries[0].href)
                entries = [*entries[0].children, *entries[1:]]
            opf = mend.package(self.opf, path, names, list(self.items.values()), told)
        else:  # only the note that says where the package file is was lost
            opf = self.read(path)
        files = {n: self.read(n) for n in names if n not in ("mimetype", "META-INF/container.xml", path)}
        self.zip.close()
        self._source = mend.pack({"mimetype": b"application/epub+zip", "META-INF/container.xml": mend.container(path), path: opf, **files})
        self.zip = zipfile.ZipFile(io.BytesIO(self._source))
        self._list()
        self._load_opf()

    def spelling(self):
        """What to call each entry in a copy. A name written by an old zip tool is garbled when read, so there it is spelt as the
        book's own list of files has it."""
        hrefs = [resolve_href(self.opf_path, el.get("href") or "")[0] for el in self.opf.iter() if local(el) == "item"]
        listed = {self.real_name(h): h for h in hrefs if h}
        return lambda i: i.filename if i.filename.isascii() or i.flag_bits & 0x800 else listed.get(i.filename, i.filename)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        self.zip.close()

    # -- raw access -------------------------------------------------------
    def real_name(self, path: str) -> str | None:
        return self._names.get(path) or self._folded.get(_plain_name(path))

    def has(self, path: str) -> bool:
        return self.real_name(path) is not None

    def read(self, path: str) -> bytes:
        """An entry's contents. Of a damaged one, as much as can be read: one bad picture is no reason to lose a book."""
        name = self.real_name(path)
        if name is None:
            raise KeyError(path)
        info = self.zip.getinfo(name)
        if info.file_size > MAX_ENTRY:
            raise BadEpub(f"“{path}” inside this EPUB is too large to read.")
        try:
            return self.zip.read(name)
        except Exception as e:  # zlib.error has no common base with the others
            if info.flag_bits & 1:  # it has a password
                raise BadEpub(f"“{path}” inside this EPUB is damaged ({e}).") from e
            try:
                found = mend.part_of(self._source, info, MAX_ENTRY)
            except (OSError, struct.error, MemoryError):
                found = b""
            if name not in self.hurt:
                logging.getLogger("quire").info("an entry of an EPUB is damaged: %d of %d bytes were read", len(found), info.file_size)
                self.hurt.add(name)
            return found

    def check(self) -> None:
        """Read everything once, so that `hurt` is complete."""
        for info in self.zip.infolist():
            if info.file_size > MAX_ENTRY or info.flag_bits & 1 or info.filename in self.hurt:
                continue
            try:
                with self.zip.open(info) as f:
                    while f.read(1 << 20):
                        pass
            except Exception:  # noqa: BLE001 - as in read()
                self.hurt.add(info.filename)

    # -- package ----------------------------------------------------------
    def _load_opf(self):
        opf_path, self.opf_path, self._lost = None, None, False
        if self.has("META-INF/container.xml"):
            try:
                for el in parse_xml(self.read("META-INF/container.xml")).iter():
                    if local(el) == "rootfile" and el.get("full-path"):
                        candidate = unquote(el.get("full-path"))
                        if self.has(candidate):
                            opf_path = self.real_name(candidate)
                            break
            except (etree.XMLSyntaxError, ValueError):
                pass
        if opf_path is None:
            opf_path, self._lost = next((n for n in self._names if n.lower().endswith(".opf")), None), True
        if opf_path is None:
            raise BadEpub("This EPUB has no package file, so its contents can't be read.")
        self.opf_path = opf_path
        try:
            self.opf = parse_xml(self.read(opf_path))
        except (etree.XMLSyntaxError, ValueError) as e:
            raise BadEpub("This EPUB's package file is damaged.") from e

        self.items: dict[str, Item] = {}
        self.by_href: dict[str, Item] = {}
        self.spine: list[Item] = []
        self.fixed_layout = False
        self.missing = 0  # parts of the text that the book lists but doesn't hold
        absent = set()
        manifest = self._section("manifest")
        for el in manifest if manifest is not None else ():
            if local(el) != "item" or not el.get("href"):
                continue
            href, _ = resolve_href(opf_path, el.get("href"))
            real = self.real_name(href) if href else None
            if not real:
                logging.getLogger("quire").info("an EPUB lists a file it doesn't hold")
                absent.add(el.get("id"))
                continue
            item = Item(el.get("id") or real, real, (el.get("media-type") or "").lower().strip(),
                        el.get("properties") or "")
            self.items[item.id] = item
            self.by_href.setdefault(real, item)
        spine = self._section("spine")
        self.toc_id = spine.get("toc") if spine is not None else None
        self.rtl = spine is not None and spine.get("page-progression-direction") == "rtl"
        seen = set()
        for el in spine if spine is not None else ():
            item = self.items.get(el.get("idref") or "") if local(el) == "itemref" else None
            self.missing += not item and local(el) == "itemref" and el.get("idref") in absent
            if item and item.href not in seen and (
                    item.type in XHTML_TYPES or item.href.lower().endswith((".xhtml", ".html", ".htm", ".xml"))):
                seen.add(item.href)
                self.spine.append(item)

    def _section(self, name: str):
        return next((el for el in self.opf if local(el) == name), None)

    @property
    def drm(self) -> bool:
        """True when actual content (not merely embedded fonts) is encrypted."""
        kinds = self.encryption().values()
        return any(k not in FONT_OBFUSCATION for k in kinds) or (
            not kinds and self.has("META-INF/rights.xml") and self.has("META-INF/encryption.xml"))

    def encryption(self) -> dict[str, str]:
        """Map of zip path to encryption algorithm."""
        out: dict[str, str] = {}
        if not self.has("META-INF/encryption.xml"):
            return out
        try:
            root = parse_xml(self.read("META-INF/encryption.xml"))
        except (etree.XMLSyntaxError, ValueError):
            return out
        for data in root.iter():
            if local(data) != "EncryptedData":
                continue
            alg = next((e.get("Algorithm", "") for e in data if local(e) == "EncryptionMethod"), "")
            ref = next((e.get("URI") for e in data.iter() if local(e) == "CipherReference"), None)
            if ref:
                out[unquote(ref).lstrip("/")] = alg
        return out

    def unique_id(self) -> str:
        """The package's declared unique identifier, needed to restore obfuscated fonts."""
        wanted = self.opf.get("unique-identifier")
        found = [el for el in self.opf.iter(f"{{{NS_DC}}}identifier")]
        for el in found:
            if el.get("id") == wanted:
                return "".join(el.itertext()).strip()
        return "".join(found[0].itertext()).strip() if found else ""

    # -- metadata ---------------------------------------------------------
    def _metadata_elements(self) -> list:
        section = self._section("metadata")
        if section is None:
            return []
        return [e for e in section.iter() if e is not section and local(e)]

    def metadata(self, with_cover: bool = True) -> Meta:
        m = Meta(drm=self.drm)
        els = self._metadata_elements()
        refines: dict[str, dict[str, str]] = {}
        named: dict[str, str] = {}
        for el in els:
            if local(el) != "meta":
                continue
            if el.get("refines"):
                refines.setdefault(el.get("refines").lstrip("#"), {})[el.get("property") or ""] = text_of(el)
            elif el.get("property"):
                named.setdefault(el.get("property"), text_of(el))
            elif el.get("name"):
                named.setdefault(el.get("name"), el.get("content") or "")
        self.fixed_layout = named.get("rendition:layout") == "pre-paginated"

        titles, creators, dates = [], [], []
        for el in els:
            if namespace(el) != NS_DC:
                continue
            tag, text, extra = local(el).lower(), text_of(el), refines.get(el.get("id") or "", {})
            if not text:
                continue
            if tag == "title":
                titles.append((extra.get("title-type", "") != "main", text))
            elif tag == "creator":
                role = el.get(f"{{{NS_OPF}}}role") or extra.get("role") or "aut"
                creators.append((role, text))
            elif tag == "publisher":
                m.publisher = m.publisher or text
            elif tag == "language":
                m.language = m.language or text
            elif tag == "description":
                m.description = m.description or "".join(el.itertext()).strip()
            elif tag == "subject":
                m.tags.extend(t.strip() for t in re.split(r"[;,]", text) if t.strip())
            elif tag == "date":
                event = (el.get(f"{{{NS_OPF}}}event") or "").lower()
                if event != "modification":
                    dates.append((event not in ("publication", ""), text))
            elif tag == "identifier":
                scheme = (el.get(f"{{{NS_OPF}}}scheme") or "").lower()
                isbn = isbn_clean(text) if scheme == "isbn" or "isbn" in text.lower() or len(text) in (10, 13, 17) else None
                if isbn:
                    m.identifiers.setdefault("isbn", isbn)
                elif scheme in ("amazon", "mobi-asin", "asin", "google", "goodreads", "doi"):
                    m.identifiers.setdefault({"mobi-asin": "amazon", "asin": "amazon"}.get(scheme, scheme), text)
        titles.sort(key=lambda t: t[0])
        m.title = titles[0][1] if titles else ""
        m.authors = list(dict.fromkeys(t for r, t in creators if r == "aut")) or [t for _, t in creators[:1]]
        dates.sort(key=lambda d: d[0])
        m.pubdate = clean_date(dates[0][1]) if dates else ""
        m.tags = list(dict.fromkeys(m.tags))

        m.series = named.get("calibre:series", "")
        index = named.get("calibre:series_index", "")
        if not m.series:
            for el in els:
                if local(el) == "meta" and el.get("property") == "belongs-to-collection":
                    extra = refines.get(el.get("id") or "", {})
                    if extra.get("collection-type", "series") == "series":
                        m.series, index = text_of(el), extra.get("group-position", "")
                        break
        if m.series:
            try:
                m.series_index = float(index)
            except ValueError:
                m.series_index = None
        if with_cover:
            item = self.cover_item()
            if item:
                try:
                    m.cover = normalise_cover(self.read(item.href))
                except (KeyError, QuireError):
                    pass
        return m

    def cover_item(self, declared: bool = False) -> Item | None:
        """The cover picture. With `declared`, only one that the book itself names as its cover."""
        images = [i for i in self.items.values() if i.type.startswith("image/") and i.type != "image/svg+xml"]
        for item in images:
            if "cover-image" in item.properties.split():
                return item
        for el in self._metadata_elements():
            if local(el) == "meta" and (el.get("name") or "").lower() == "cover":
                ref = el.get("content") or ""
                item = self.items.get(ref) or next((i for i in images if i.href.endswith(ref) and ref), None)
                if item in images:
                    return item
        # A cover page that is only an image: named in the guide, or first in the spine.
        pages = []
        guide = self._section("guide")
        for el in guide if guide is not None else ():
            if local(el) == "reference" and (el.get("type") or "").lower() == "cover":
                pages.append(resolve_href(self.opf_path, el.get("href") or "")[0])
        if self.spine and not declared:
            pages.append(self.spine[0].href)
        for page in pages:
            if not page or not self.has(page):
                continue
            item = self.by_href.get(page)
            if item in images:
                return item
            try:
                root = parse_html(self.read(page))
            except (QuireError, ValueError):
                continue
            body = next((e for e in root.iter() if local(e) == "body"), root)
            if len(text_of(body)) > 60:
                continue
            for el in body.iter():
                if local(el) in ("img", "image"):
                    src = el.get("src") or el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
                    item = self.by_href.get(self.real_name(resolve_href(page, src)[0]) or "")
                    if item in images:
                        return item
        return None if declared else next((i for i in images if "cover" in posixpath.basename(i.href).lower()), None)

    # -- table of contents --------------------------------------------------
    def toc(self) -> list[TocEntry]:
        """The contents, or the headings of the pages for a book that has none."""
        entries = self._listed_toc()
        if entries or len(self.spine) < 3:
            return entries
        if self._headings is None:
            self._headings = []
            for item in self.spine:
                try:
                    root = parse_html(self.read(item.href))
                except (QuireError, ValueError):
                    continue
                head = next((t for e in root.iter() if local(e).lower() in ("h1", "h2", "h3") and (t := text_of(e))), "")
                if head:
                    self._headings.append((head[:150], item.href))
        return [TocEntry(title, href) for title, href in self._headings] if len(self._headings) > 1 else []

    def _listed_toc(self) -> list[TocEntry]:
        nav = next((i for i in self.items.values() if "nav" in i.properties.split()), None)
        if nav:
            try:
                entries = self._toc_nav(nav.href)
                if entries:
                    return entries
            except (QuireError, ValueError):
                pass
        ncx = self.items.get(self.toc_id or "") or next(
            (i for i in self.items.values() if i.type == "application/x-dtbncx+xml" or i.href.lower().endswith(".ncx")), None)
        if ncx:
            try:
                return self._toc_ncx(ncx.href)
            except (etree.XMLSyntaxError, QuireError, ValueError):
                pass
        return []

    def _toc_nav(self, path: str) -> list[TocEntry]:
        root = parse_html(self.read(path))
        navs = [e for e in root.iter() if local(e) == "nav"]
        nav = next((n for n in navs if "toc" in (n.get(f"{{{NS_EPUB}}}type") or n.get("epub:type") or "").split()),
                   navs[0] if navs else None)
        top = next((e for e in nav.iter() if local(e) == "ol"), None) if nav is not None else None

        def walk(ol, depth):
            out = []
            for li in ol:
                if local(li) != "li":
                    continue
                title, href, fragment, kids = "", "", "", []
                for child in li:
                    name = local(child)
                    if name == "ol" and depth < 20:
                        kids = walk(child, depth + 1)
                    elif name and not title:
                        a = child if name == "a" else next((e for e in child.iter() if local(e) == "a"), None)
                        title = text_of(child)
                        if a is not None and a.get("href"):
                            href, fragment = resolve_href(path, a.get("href"))
                href = self.real_name(href) or "" if href else ""
                if not href and kids:
                    href, fragment = kids[0].href, kids[0].fragment
                if title and href:
                    out.append(TocEntry(title, href, fragment, kids))
                else:
                    out.extend(kids)
            return out

        return walk(top, 0) if top is not None else []

    def _toc_ncx(self, path: str) -> list[TocEntry]:
        root = parse_xml(self.read(path))

        def walk(node, depth):
            out = []
            for point in node:
                if local(point) != "navPoint":
                    continue
                title, href, fragment = "", "", ""
                for child in point:
                    if local(child) == "navLabel":
                        title = text_of(child)
                    elif local(child) == "content":
                        href, fragment = resolve_href(path, child.get("src") or "")
                kids = walk(point, depth + 1) if depth < 20 else []
                href = self.real_name(href) or "" if href else ""
                if title and href:
                    out.append(TocEntry(title, href, fragment, kids))
                else:
                    out.extend(kids)
            return out

        nav_map = next((e for e in root.iter() if local(e) == "navMap"), None)
        return walk(nav_map, 0) if nav_map is not None else []


def parse_html(data: bytes) -> etree._Element:
    """Parse a page strictly if it is well-formed and leniently if not."""
    text = expand_entities(decode_page(check_markup(data)))
    try:
        root = etree.fromstring(text.strip().encode("utf-8"), xml_strict())
        if root is not None and local(root).lower() == "html":
            return root
    except (etree.XMLSyntaxError, ValueError):
        pass
    if not re.sub(r"<!--.*?(?:-->|$)", "", text, flags=re.S).strip():
        text = "<html><body></body></html>"
    # The parser doesn't know that these are always empty, and would put the text after them inside.
    text = re.sub(r"<(wbr|source|track|embed|keygen)\b([^<>]*?)/?>(?!</\1>)", r"<\1\2></\1>", text, flags=re.I)
    text = _closed(drop_bad_references(text), {"title", "textarea", "iframe", "xmp", "script", "style"} if NEWER else {"script", "style"})
    if NEWER:
        text = _as_before(text)
    parser = etree.HTMLParser(**HTML)
    root = etree.fromstring(text, parser)
    if too_deep(parser):
        root = etree.fromstring(text, etree.HTMLParser(target=_Deep(), **HTML))
    if root is None:
        raise ValueError("empty document")
    for el in list(root.itersiblings()):  # whatever comes after </html>: some parsers begin another document there
        root.append(el)
    if NEWER:
        for el in (root, *root.findall("html")):
            _outside(el)
    return root


HTML = {"no_network": True, "huge_tree": True, "remove_comments": True, "remove_pis": True}


_STRUCTURE = re.compile(r"<(?:/?(?:html|head|body)|meta|link|style|script|title|h[1-6]|p|div|table|ul|ol|br|hr|img)\b", re.I)
_RAW = re.compile(r"<(title|textarea|iframe|xmp|script|style)\b[^<>]*(?<!/)>", re.I)  # tags mean nothing inside these
_ENDS = re.compile(r"</(?:p|div|h[1-6]|li|table|body)\s*>", re.I)  # no stylesheet holds these
_INLINE = {"a", "abbr", "b", "big", "cite", "code", "em", "font", "i", "img", "kbd", "q", "s", "small", "span", "strong", "sub", "sup", "tt", "u"}


def _closed(text: str, names: set[str]) -> str:
    """Close what nobody closed. The whole rest of a page can go into such a stylesheet, and from libxml2 2.14 on, which reads HTML as
    browsers do, into a title too. Lost words are fine there and not in a book."""
    out, at, past, unclosed = [], 0, 0, set()
    for m in _RAW.finditer(text):
        if m.start() < max(at, past) or m.group(1).lower() not in names:
            continue
        name, end = m.group(1).lower(), m.end()
        close = None if name in unclosed else re.compile(rf"</{name}\b[^<>]*>", re.I).search(text, end)
        if not close:
            unclosed.add(name)  # nor is any later one
        if name in ("title", "style"):
            lost = not close or (_STRUCTURE if name == "title" else _ENDS).search(text, end, close.start())
            stop = re.compile("<(?!!)|\\Z").search(text, end)
        else:
            lost = not close
            stop = re.compile("</[A-Za-z]|\\Z" if name == "script" else "<|\\Z").search(text, end)
        if lost:
            out += [text[at:stop.start()], f"</{name}>"]
            at = stop.start()
        else:
            past = close.end()
    return "".join([*out, text[at:]])


def _as_before(text: str) -> str:
    """From 2.14 on, libxml2 reads HTML as browsers do. This keeps what older ones kept."""
    text = re.sub(r"<(/?)no(?:frames|embed)\b", r"<\1div", text, flags=re.I)
    text = re.sub(r"</(?![A-Za-z>])", "", text)
    return re.sub(r"(<[A-Za-z][^\s<>/]*)(?=<)", r"\1>", text)


def _outside(html) -> None:
    """Text before or after the body gets a paragraph of its own."""
    para = None
    if (html.text or "").strip():
        para = etree.Element("p")
        para.text, html.text = html.text, None
        html.insert(0, para)
    for el in list(html)[para is not None:]:
        if para is not None and local(el) in _INLINE:
            para.append(el)
            continue
        para = None
        if (el.tail or "").strip():
            para = etree.Element("p")
            para.text, el.tail = el.tail, None
            el.addnext(para)


class _Deep:
    """Builds a page that is nested deeper than the parser's own limit, after which it would drop the text."""

    def __init__(self):
        self.build, self.open = etree.TreeBuilder(), []
        self.data = self.build.data
        self.start("div", {})

    def start(self, tag, attributes, nsmap=None):
        self.open.append(tag)
        self.build.start(tag, attributes)

    def end(self, tag):
        if tag == self.open[-1] or tag in self.open:
            while len(self.open) > 1:
                last = self.open.pop()
                self.build.end(last)
                if last == tag:
                    break

    def close(self):
        while self.open:
            self.build.end(self.open.pop())
        return next(iter(self.build.close()), None)


def xml_strict() -> etree.XMLParser:
    return etree.XMLParser(recover=False, resolve_entities=False, no_network=True, load_dtd=False,
                           huge_tree=True, remove_comments=True, remove_pis=True)


MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


def clean_date(text: str) -> str:
    """Keep the part of a date we can trust: YYYY, YYYY-MM or YYYY-MM-DD."""
    text = text or ""
    m = re.match(r"\s*(\d{4})(?:-?(\d\d))?(?:-?(\d\d))?(?!-?\d)", text) or re.match(r"\s*(\d{4})(?:-(\d{1,2}))?(?:-(\d{1,2}))?", text)
    if m:
        year, month, day = m.group(1), int(m.group(2) or 0), int(m.group(3) or 0)
    else:  # "16 October 1847", "October 1847", "10/16/1847" (day and month in doubt, so only the year)
        y = re.search(r"\b(1\d{3}|20\d\d)\b", text)
        if not y:
            return ""
        word = re.search(r"\b(" + "|".join(MONTHS) + r")[a-z]*\b", text, re.I)
        d = re.search(r"\b(\d{1,2})\b", text) if word else None
        year, month, day = y.group(1), MONTHS.index(word.group(1).lower()) + 1 if word else 0, int(d.group(1)) if d else 0
    if year in ("0000", "0101"):
        return ""
    if not 1 <= month <= 12:
        return year
    return f"{year}-{month:02d}" + (f"-{day:02d}" if 1 <= day <= 31 else "")


# -- writing ------------------------------------------------------------------

def write_metadata(source: str | Path, dest: str | Path, meta: Meta) -> None:
    """Copy an EPUB, replacing its metadata and cover with `meta`. The source is not changed."""
    with Epub(source) as book:
        if book.drm:
            raise QuireError("This EPUB is locked with DRM, so its details can't be changed.")
        opf = deepcopy(book.opf)
        replaced = _update_opf(book, opf, meta)
        opf_bytes = mend.sound(opf)
        spelt = book.spelling()
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            written = {"mimetype"}
            for info in book.zip.infolist():
                name = info.filename
                if name in written or info.is_dir():
                    continue
                written.add(name)
                if name == book.opf_path:
                    out.writestr(spelt(info), opf_bytes)
                elif name in replaced:
                    out.writestr(spelt(info), replaced.pop(name))
                else:
                    kind = zipfile.ZIP_STORED if info.compress_type == zipfile.ZIP_STORED else zipfile.ZIP_DEFLATED
                    out.writestr(spelt(info), book.read(name), kind)
            for name, data in replaced.items():
                out.writestr(name, data)


def _update_opf(book: Epub, opf, meta: Meta) -> dict[str, bytes]:
    metadata = next((e for e in opf if local(e) == "metadata"), None)
    if metadata is None:
        metadata = etree.Element(f"{{{NS_OPF}}}metadata", nsmap={"dc": NS_DC, "opf": NS_OPF})
        opf.insert(0, metadata)
    epub3 = (opf.get("version") or "2").startswith("3")
    extra = {}
    for el in list(metadata.iter()):
        if local(el) == "meta" and el.get("refines") and el.get("property") == "role":
            extra[el.get("refines").lstrip("#")] = text_of(el)
    removed_ids = set()
    unique = opf.get("unique-identifier")
    drop_named = {"calibre:series", "calibre:series_index", "calibre:title_sort", "calibre:author_link_map"}
    for el in list(metadata.iter()):
        if el is metadata or not local(el):
            continue
        name = local(el).lower()
        is_dc = namespace(el) == NS_DC
        role = el.get(f"{{{NS_OPF}}}role") or extra.get(el.get("id") or "", "aut")
        drop = (is_dc and (name in ("title", "publisher", "description", "subject", "language")
                           or (name == "creator" and role == "aut")
                           or (name == "date" and (el.get(f"{{{NS_OPF}}}event") or "").lower() != "modification")
                           or (name == "identifier" and el.get("id") != unique
                               and "isbn" in ((el.get(f"{{{NS_OPF}}}scheme") or "") + text_of(el)).lower())))
        if name == "meta" and ((el.get("name") or "") in drop_named
                               or el.get("property") == "belongs-to-collection"):
            drop = True
        if drop:
            if el.get("id"):
                removed_ids.add(el.get("id"))
            el.getparent().remove(el)
    for el in list(metadata.iter()):
        if local(el) == "meta" and (el.get("refines") or "").lstrip("#") in removed_ids:
            el.getparent().remove(el)

    used = {e.get("id") for e in opf.iter() if isinstance(e.tag, str) and e.get("id")}

    def new_id(stem):
        n = 1
        while f"{stem}{n}" in used:
            n += 1
        used.add(f"{stem}{n}")
        return f"{stem}{n}"

    def dc(name, text, **attrs):
        el = etree.SubElement(metadata, f"{{{NS_DC}}}{name}")
        el.text = xml_text(text)
        for k, v in attrs.items():
            el.set(k, v)
        return el

    def prop(refines, name, value):
        el = etree.SubElement(metadata, f"{{{NS_OPF}}}meta", property=name)
        if refines:
            el.set("refines", "#" + refines)
        el.text = xml_text(value)
        return el

    def named(name, value):
        etree.SubElement(metadata, f"{{{NS_OPF}}}meta", name=name, content=xml_text(value))

    dc("title", meta.title or "Untitled")
    for author in meta.authors or ["Unknown"]:
        el = dc("creator", author)
        if epub3:
            el.set("id", new_id("quire-creator-"))
            prop(el.get("id"), "role", "aut").set("scheme", "marc:relators")
        else:
            el.set(f"{{{NS_OPF}}}role", "aut")
    dc("language", meta.language or "en")
    if meta.publisher:
        dc("publisher", meta.publisher)
    if meta.pubdate:
        dc("date", meta.pubdate)
    if meta.description:
        dc("description", meta.description)
    for tag in meta.tags:
        dc("subject", tag)
    if meta.identifiers.get("isbn"):
        dc("identifier", "urn:isbn:" + meta.identifiers["isbn"])
    if meta.series:
        index = f"{meta.series_index if meta.series_index is not None else 1:g}"
        named("calibre:series", meta.series)
        named("calibre:series_index", index)
        if epub3:
            sid = new_id("quire-series-")
            prop("", "belongs-to-collection", meta.series).set("id", sid)
            prop(sid, "collection-type", "series")
            prop(sid, "group-position", index)

    replaced: dict[str, bytes] = {}
    if meta.cover:
        item = book.cover_item(declared=True)
        kind = sniff_image(meta.cover)
        same = meta.cover if item and kind and item.type == kind[1] else to_png(meta.cover) if item and item.type == "image/png" else None
        if same:
            replaced[item.href] = same
        elif kind:
            manifest = next((e for e in opf if local(e) == "manifest"), None)
            if manifest is not None:
                cover_id = new_id("quire-cover-")
                name = f"{cover_id}.{kind[0]}"
                base = posixpath.dirname(book.opf_path)
                for el in list(metadata):
                    if local(el) == "meta" and (el.get("name") or "").lower() == "cover":
                        metadata.remove(el)
                for el in manifest:
                    if local(el) == "item" and "cover-image" in (el.get("properties") or "").split():
                        rest = [p for p in el.get("properties").split() if p != "cover-image"]
                        el.attrib.pop("properties")
                        if rest:
                            el.set("properties", " ".join(rest))
                el = etree.SubElement(manifest, f"{{{NS_OPF}}}item", id=cover_id, href=name)
                el.set("media-type", kind[1])
                if epub3:
                    el.set("properties", "cover-image")
                named("cover", cover_id)
                replaced[posixpath.join(base, name)] = meta.cover
    return replaced
