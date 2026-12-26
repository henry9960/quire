"""Build a new EPUB 3 file (with an NCX for older readers)."""
from __future__ import annotations

import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from lxml import etree

from .epub import parse_html
from .meta import Meta
from .text import xml_text
from .xhtml import clean, serialise

CSS = b"""body { margin: 0 5%; line-height: 1.4; }
h1, h2, h3 { text-align: left; line-height: 1.2; margin: 1.5em 0 .8em; page-break-after: avoid; }
p { margin: 0; text-indent: 1.4em; }
h1 + p, h2 + p, h3 + p, p.first, p.plain { text-indent: 0; }
p.break { text-align: center; text-indent: 0; margin: 1em 0; }
blockquote { margin: 1em 1.5em; }
img { max-width: 100%; }
div.stanza { margin: 1em 0; }
div.full { text-align: center; margin: 0; }
div.full img { max-width: 100%; max-height: 100%; }
"""


class EpubBuilder:
    def __init__(self, meta: Meta, rtl: bool = False):
        self.meta, self.rtl = meta, rtl
        self.pages: list[tuple[str, bytes]] = []
        self.files: dict[str, tuple[str, bytes]] = {}
        self.toc: list[tuple[int, str, str]] = []

    def add_file(self, name: str, kind: str, data: bytes) -> None:
        self.files[name] = (kind, data)

    def add_page(self, name: str, html: bytes, title: str = "", css: bytes | None = CSS, fix=None) -> None:
        tree = clean(parse_html(html))
        if fix:
            fix(tree)
        if css:
            # First, so that a book's own styles have the last word.
            tree.find("head").insert(0, etree.Element("link", rel="stylesheet", type="text/css", href="quire.css"))
            self.files.setdefault("quire.css", ("text/css", css))
        self.pages.append((name, serialise(tree, title or self.meta.title)))

    def save(self, dest: str | Path) -> None:
        m, uid = self.meta, f"urn:uuid:{uuid.uuid4()}"
        manifest, spine = [], []
        for i, (name, _) in enumerate(self.pages):
            manifest.append(f'<item id="p{i}" href="{escape(name)}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="p{i}"/>')
        for i, (name, (kind, _)) in enumerate(self.files.items()):
            manifest.append(f'<item id="f{i}" href="{escape(name)}" media-type="{kind}"/>')
        cover = b""
        if m.cover:
            cover = m.cover
            manifest.append('<item id="cover-image" href="cover.jpg" media-type="image/jpeg" properties="cover-image"/>')
        e = lambda t: escape(xml_text(t))  # noqa: E731
        md = [f'<dc:identifier id="uid">{uid}</dc:identifier>', f"<dc:title>{e(m.title or 'Untitled')}</dc:title>",
              f"<dc:language>{e(m.language or 'en')}</dc:language>",
              f'<meta property="dcterms:modified">{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>']
        md += [f"<dc:creator>{e(a)}</dc:creator>" for a in m.authors]
        md += [f"<dc:subject>{e(t)}</dc:subject>" for t in m.tags]
        for tag, value in (("publisher", m.publisher), ("date", m.pubdate), ("description", m.description)):
            if value:
                md.append(f"<dc:{tag}>{e(value)}</dc:{tag}>")
        if m.series:
            md.append(f'<meta name="calibre:series" content={quoteattr(xml_text(m.series))}/>')
            md.append(f'<meta name="calibre:series_index" content="{m.series_index if m.series_index is not None else 1:g}"/>')
        if cover:
            md.append('<meta name="cover" content="cover-image"/>')
        if m.identifiers.get("isbn"):
            md.append(f"<dc:identifier>urn:isbn:{e(m.identifiers['isbn'])}</dc:identifier>")
        opf = ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
               'unique-identifier="uid"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/">' + "".join(md) +
               '</metadata><manifest><item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
               '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>' + "".join(manifest) +
               f'</manifest><spine toc="ncx"{" page-progression-direction=" + chr(34) + "rtl" + chr(34) if self.rtl else ""}>' + "".join(spine) + "</spine></package>")
        toc = self.toc or [(0, m.title or "Start", self.pages[0][0] if self.pages else "nav.xhtml")]
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml",
                       '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                       '<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>'
                       "</rootfiles></container>")
            z.writestr("OEBPS/content.opf", opf)
            z.writestr("OEBPS/nav.xhtml", nav_html(toc))
            z.writestr("OEBPS/toc.ncx", ncx_xml(toc, uid, m.title))
            for name, data in self.pages:
                z.writestr("OEBPS/" + name, data)
            for name, (_, data) in self.files.items():
                z.writestr("OEBPS/" + name, data)
            if cover:
                z.writestr("OEBPS/cover.jpg", cover)


def _nest(toc):
    """Turn (depth, title, href) rows into nested [title, href, children] lists."""
    root: list = []
    stack = [(-1, root)]
    for depth, title, href in toc:
        node = [title, href, []]
        while stack[-1][0] >= depth:
            stack.pop()
        stack[-1][1].append(node)
        stack.append((depth, node[2]))
    return root


def nav_html(toc) -> str:
    def ol(nodes):
        return "<ol>" + "".join(
            f"<li><a href={quoteattr(h)}>{escape(xml_text(t))}</a>{ol(k) if k else ''}</li>" for t, h, k in nodes) + "</ol>"
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Contents</title></head><body>'
            f'<nav epub:type="toc" id="toc"><h1>Contents</h1>{ol(_nest(toc))}</nav></body></html>')


def ncx_xml(toc, uid: str, title: str) -> str:
    counter = iter(range(1, 1 << 30))

    def points(nodes):
        out = ""
        for t, h, kids in nodes:
            n = next(counter)
            out += (f'<navPoint id="n{n}" playOrder="{n}"><navLabel><text>{escape(xml_text(t))}</text></navLabel>'
                    f"<content src={quoteattr(h)}/>{points(kids)}</navPoint>")
        return out
    return ('<?xml version="1.0" encoding="utf-8"?>\n<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">'
            f'<head><meta name="dtb:uid" content="{uid}"/></head><docTitle><text>{escape(xml_text(title))}</text></docTitle>'
            f"<navMap>{points(_nest(toc))}</navMap></ncx>")
