"""A copy of an EPUB on its way to the Kindle for the first time, which the switches in Design options may add to.

Only a first copy is ever changed. Once a book is on the Kindle its file stays as it is, because a different file can
lose the place and the highlights in it.
"""
from __future__ import annotations

import posixpath
import zipfile
from copy import deepcopy
from pathlib import Path
from urllib.parse import quote

from lxml import etree

from .build import nav_html
from .epub import Epub, parse_html
from .util import local, namespace
from .xhtml import clean, serialise


class Dressing:
    def __init__(self, path: Path):
        self.book = Epub(path)
        self.toc = self.book.toc()        # TocEntry list. Change it freely.
        self.styles: list[str] = []       # CSS that has the last word on every page
        self._trees: dict[str, etree._Element] = {}
        self._pages: list[tuple[str, bytes, bool]] = []
        self.changed = False

    @property
    def parts(self) -> list[str]:
        """Each page's path inside the EPUB, in reading order. The numbers match Passage.part."""
        return [i.href for i in self.book.spine]

    def tree(self, href: str) -> etree._Element:
        """A page to change in place. It is saved with whatever was done to it."""
        if href not in self._trees:
            self._trees[href] = clean(parse_html(self.book.read(href)))
        return self._trees[href]

    def peek(self, href: str) -> etree._Element:
        """The page as it stands, to look at only."""
        return self._trees[href] if href in self._trees else clean(parse_html(self.book.read(href)))

    def new_page(self, name: str, html: str, title: str, first: bool = False) -> str:
        """Add a page at the end of the book, or before everything but the cover. Returns the path links have to use."""
        href = posixpath.join(posixpath.dirname(self.book.opf_path), f"quire-{name}.xhtml")
        root = clean(parse_html(f"<html><head></head><body>{html}</body></html>".encode()))
        self._pages.append((href, serialise(root, title), first))
        self.changed = True
        return href

    @staticmethod
    def link(from_page: str, to_page: str, fragment: str = "") -> str:
        """What an <a> in one page has to say to reach another."""
        path = quote(posixpath.relpath(to_page, posixpath.dirname(from_page) or ".")) if from_page != to_page else ""
        return path + (f"#{quote(fragment)}" if fragment else "")

    def save(self, dest: Path) -> None:
        book, base = self.book, posixpath.dirname(self.book.opf_path)
        rel = lambda href: quote(posixpath.relpath(href, base or "."))  # noqa: E731
        new = {href: data for href, data, _ in self._pages}
        if self.styles:
            for href in self.parts:
                self.tree(href)
            css = posixpath.join(base, "quire-dress.css")
            new[css] = "\n".join(self.styles).encode()
            for href, root in self._trees.items():
                head = next(e for e in root.iter() if local(e) == "head")
                etree.SubElement(head, f"{{{namespace(head)}}}link" if namespace(head) else "link",
                                 rel="stylesheet", type="text/css", href=self.link(href, css))
        opf = deepcopy(book.opf)
        ns = namespace(opf)
        tag = lambda n: f"{{{ns}}}{n}" if ns else n  # noqa: E731
        manifest, spine = (next(e for e in opf if local(e) == n) for n in ("manifest", "spine"))
        for el in manifest:
            if isinstance(el.tag, str) and "nav" in (el.get("properties") or "").split():
                rest = " ".join(p for p in el.get("properties").split() if p != "nav")
                el.attrib.pop("properties")
                if rest:
                    el.set("properties", rest)
        nav = posixpath.join(base, "quire-nav.xhtml")
        etree.SubElement(manifest, tag("item"), id="quire-nav", href=rel(nav), properties="nav", **{"media-type": "application/xhtml+xml"})
        rows = []

        def walk(entries, depth):
            for e in entries:
                rows.append((depth, e.title, rel(e.href) + (f"#{quote(e.fragment)}" if e.fragment else "")))
                walk(e.children, depth + 1)
        walk(self.toc, 0)
        new[nav] = nav_html(rows or [(0, "Start", rel(self.parts[0]))]).encode()
        front = 1 if book.cover_item() and len(book.spine) > 1 else 0
        for n, (href, _, first) in enumerate(self._pages):
            etree.SubElement(manifest, tag("item"), id=f"quire-{n}", href=rel(href), **{"media-type": "application/xhtml+xml"})
            ref = etree.Element(tag("itemref"), idref=f"quire-{n}")
            if first:
                spine.insert(front, ref)
                front += 1
            else:
                spine.append(ref)
        if self.styles:
            etree.SubElement(manifest, tag("item"), id="quire-dress", href=rel(css), **{"media-type": "text/css"})
        new[book.opf_path] = etree.tostring(opf, xml_declaration=True, encoding="utf-8")
        new |= {href: serialise(root) for href, root in self._trees.items()}
        spelt = book.spelling()
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            written = {"mimetype"}
            for info in book.zip.infolist():
                if info.filename not in written and not info.is_dir():
                    written.add(info.filename)
                    out.writestr(spelt(info), new.pop(info.filename, None) or book.read(info.filename))
            for name, data in new.items():
                out.writestr(name, data)

    def close(self) -> None:
        self.book.close()
