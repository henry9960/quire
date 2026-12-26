"""Convert between formats. EPUB is the hub: everything becomes EPUB, and EPUB becomes AZW3 or MOBI."""
from __future__ import annotations

import base64
import binascii
import html
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import unquote

from lxml import etree

from .build import EpubBuilder
from .epub import parse_html, write_metadata
from .formats import comic_pages
from .images import sniff_image, to_jpeg
from .meta import Meta
from .mobi_read import MobiFile
from .text import decode_text
from .util import QuireError, beside, guarded, local, parse_xml, text_of, within, zip_read
from .xhtml import clean, serialise

TO_EPUB = {"epub", "mobi", "azw", "azw3", "prc", "txt", "html", "fb2", "docx", "cbz"}
CHAPTER = re.compile(
    r"^\s*(?:(?:chapter|part|book|section|act|volume|letter|canto)\s+(?:[ivxlcdm]+|\d+|one|two|three|four|five|six|seven|"
    r"eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty(?:-\w+)?|"
    r"thirty(?:-\w+)?|the \w+)\b[ \t]*(.{0,80})|prologue|epilogue|introduction|preface|foreword|afterword|acknowledge?ments|"
    r"appendix(?: \w+)?)\s*[.:]?\s*$", re.I)


def can_convert(src: str, dst: str) -> bool:
    if src == dst:
        return True
    if src == "kfx" or src == "pdf":
        return False
    return src in TO_EPUB and dst in ("epub", "azw3", "mobi")


def convert(source: str | Path, src: str, dest: str | Path, dst: str, meta: Meta, progress=None) -> None:
    """Convert a file. `meta` is what the new file will carry."""
    dest = Path(dest)
    if not can_convert(src, dst):
        raise QuireError(f"Quire can't turn {src.upper()} into {dst.upper()}.")
    tmp = dest.with_name(dest.name + ".part")
    try:
        with guarded("This file is damaged, so it can't be converted."):
            _convert(source, src, tmp, dst, meta, progress)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def _convert(source, src, tmp, dst, meta, progress) -> None:
    if dst == "epub":
        to_epub(source, src, tmp, meta)
    elif dst in ("azw3", "mobi"):
        if dst == "azw3":
            from .kf8 import write_azw3 as write
        else:
            from .mobi6 import write_mobi as write
        if src == "epub":
            write(source, tmp, meta, progress)
        else:
            with tempfile.TemporaryDirectory(prefix="quire-") as d:
                middle = Path(d) / "book.epub"
                to_epub(source, src, middle, meta)
                write(middle, tmp, meta, progress)


def to_epub(source: str | Path, src: str, dest: str | Path, meta: Meta) -> None:
    source = Path(source)
    if src == "epub":
        return write_metadata(source, dest, meta)
    maker = {"txt": _from_txt, "html": _from_html, "fb2": _from_fb2, "docx": _from_docx, "cbz": _from_cbz}
    builder = (_from_mobi if src in ("mobi", "azw", "azw3", "prc") else maker[src])(source, meta)
    if not builder.pages:
        raise QuireError("This file has no readable pages.")
    builder.save(dest)


# -- plain text -----------------------------------------------------------------

def _is_chapter(text: str) -> bool:
    m = CHAPTER.match(text) if len(text) < 100 else None
    # "Part one of her wanted to go." is a sentence: a chapter's name starts with a capital.
    return bool(m) and not (m.group(1) and m.group(1)[:1].islower())


SOLID = re.compile("[\u0e00-\u0e7f\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uff60]")  # written without spaces between words


def _join(lines: list[str]) -> str:
    out = lines[0]
    for ln in lines[1:]:
        ln = ln.lstrip()
        tight = out[-1:] in "-\u2014" or (SOLID.match(out[-1:]) and SOLID.match(ln))
        out += ln if tight else " " + ln
    return out


def _paragraphs(text: str) -> list[list[str]]:
    """Paragraphs as lists of lines. Lines broken only to fit a width are joined; verse and lists keep theirs."""
    lines = [ln.expandtabs(4).rstrip() for ln in text.split("\n")]
    filled = [ln for ln in lines if ln]
    if not filled:
        return []
    width = sorted(map(len, filled))[int(len(filled) * 0.95)]
    if width > 100:  # nothing is wrapped
        return [[ln] for ln in filled]

    def full(a, b):  # the next word wouldn't have fitted
        word = b.split()[0]
        return len(a) + 1 + (1 if SOLID.match(word) else len(word)) > 0.85 * width

    pairs = [(a, b) for a, b in zip(lines, lines[1:]) if a and b]
    hard = width >= 50 and bool(pairs) and sum(full(*p) for p in pairs) >= len(pairs) / 2
    spaced = 1 - len(filled) / len(lines) > 0.05
    if not hard and not spaced:
        return [[ln] for ln in filled]
    blocks: list[list[str]] = [[]]
    for ln in lines:
        if ln:
            blocks[-1].append(ln)
        elif blocks[-1]:
            blocks.append([])
    out = []
    for block in filter(None, blocks):
        inset = [ln[:1] in (" ", "\u3000") for ln in block]
        parts: list[list[str]] = [[]]
        for i, ln in enumerate(block):
            starts = i and hard and ((inset[i] and not all(inset)) or (not spaced and not full(block[i - 1], ln)))
            if starts:
                parts.append([])
            parts[-1].append(ln)
        for part in parts:
            rest = list(zip(part, part[1:]))
            capitals = sum(b.lstrip(" \"'“‘(_*")[:1].isupper() for _, b in rest)
            prose = hard and sum(full(*p) for p in rest) >= 0.7 * len(rest) and not (len(part) > 3 and capitals == len(rest))
            if prose or all(b.lstrip()[:1].islower() for _, b in rest):
                part = [_join(part)]
            out.append(part)
    return out


def _from_txt(path: Path, meta: Meta) -> EpubBuilder:
    text = decode_text(path.read_bytes()).replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n\n")
    chapters: list[tuple[str, list[str]]] = [("", [])]
    for p in _paragraphs(text):
        rows = [" ".join(ln.split()) for ln in p]
        whole = " ".join(rows).strip()
        if len(rows) <= 2 and _is_chapter(whole):
            chapters.append((whole, []))
        elif re.fullmatch(r"[\s*#~\-–—_=.·•]{1,20}", whole):
            chapters[-1][1].append(f'<p class="break">{html.escape(whole)}</p>')
        elif whole:
            kind = ' class="plain"' if len(rows) > 1 else ""
            chapters[-1][1].append(f"<p{kind}>{'<br/>'.join(map(html.escape, rows))}</p>")
    chapters = [c for c in chapters if c[0] or c[1]]
    b, n = EpubBuilder(meta), 0
    for title, body in chapters:
        # Very long chapters are split so readers stay quick.
        for k in range(0, max(1, len(body)), 400):
            head = f"<h2>{html.escape(title)}</h2>" if title and k == 0 else ""
            name = f"part{n:04d}.xhtml"
            b.add_page(name, f"<html><body>{head}{''.join(body[k:k + 400])}</body></html>".encode(), title)
            if k == 0 and (title or n == 0):
                b.toc.append((0, title or meta.title or "Start", name))
            n += 1
    return b


# -- html -------------------------------------------------------------------------

def _holds(el) -> bool:
    return bool(text_of(el)) or next(el.iter("img", "svg", "hr", "table"), None) is not None


WRAPPERS = ("div", "article", "main", "section")


def _open_wrappers(body, heads, around: dict) -> None:
    """Take apart every wrapper that holds more than one chapter, so that a page can start at each.

    `around` remembers what each element was inside, so that the wrappers can be put back on every page.
    """
    todo = list(body)
    while todo:
        el = todo.pop()
        if el.tag not in WRAPPERS or sum(1 for _ in zip(range(2), el.iter(*heads))) < 2:
            continue
        kids = list(el)
        if el.get("id") or (el.text or "").strip():
            first = etree.Element("p" if (el.text or "").strip() else "a")
            first.text = el.text
            if el.get("id"):
                first.set("id", el.get("id"))
            kids.insert(0, first)
        if el.tail and el.tail.strip():
            kids[-1].tail = (kids[-1].tail or "") + el.tail
        at = body.index(el)
        body[at:at + 1] = kids
        for kid in kids:
            around[kid] = [*around.get(el, []), el]
        todo += kids


def _split_pages(b: EpubBuilder, root, fallback: str) -> None:
    """Split one long document at its top-level headings."""
    body = whole = root.find("body")
    outer: list = []
    # Descend through lone wrapper elements to the level where the real content sits.
    while len(body) == 1 and body[0].tag in ("div", "article", "main", "section") and not (body.text or "").strip():
        body = body[0]
        outer.append(body)
    around: dict = {}
    level = next((t for t in ("h1", "h2", "h3") if sum(1 for _ in zip(range(2), body.iter(t))) > 1), None)
    if level:
        _open_wrappers(body, ("h1", level), around)
    groups: list[list] = [[]]
    for el in list(body):
        if level and (el.tag in ("h1", level) or (el.tag in WRAPPERS and next(el.iter("h1", level), None) is not None)) and any(map(_holds, groups[-1])):
            groups.append([])
        groups[-1].append(el)
    lead = body.text
    ids: dict[str, str] = {}
    pages = []
    for i, group in enumerate(groups):
        page = etree.Element("html", dict(root.attrib))
        head, new = etree.SubElement(page, "head"), etree.SubElement(page, "body", dict(whole.attrib))
        for el in root.find("head"):
            if el.tag == "style":
                head.append(etree.fromstring(etree.tostring(el, with_tail=False)))
        if i:
            new.attrib.pop("id", None)
        for w in outer:
            new = etree.SubElement(new, w.tag, {k: v for k, v in w.attrib.items() if k != "id" or i == 0})
        if i == 0:
            new.text = lead
        inside: list = []  # the wrappers open at this point: (the original, its copy)
        for el in group:
            chain = [w for w in around.get(el, []) if set(w.attrib) - {"id"}]
            same = next((n for n, (w, pair) in enumerate(zip(chain, inside)) if w is not pair[0]), min(len(chain), len(inside)))
            del inside[same:]
            for w in chain[same:]:
                inside.append((w, etree.SubElement(inside[-1][1] if inside else new, w.tag, {k: v for k, v in w.attrib.items() if k != "id"})))
            (inside[-1][1] if inside else new).append(el)
        name = f"part{i:04d}.xhtml"
        for el in page.iter():
            if isinstance(el.tag, str) and el.get("id"):
                ids.setdefault(el.get("id"), name)
        title = next((text_of(h) for e in group for h in e.iter("h1", "h2", "h3") if text_of(h)), "")
        pages.append((name, page, title))
    for name, page, title in pages:
        for a in page.iter("a"):
            ref = a.get("href") or ""
            if ref.startswith("#") and unquote(ref[1:]) in ids:
                a.set("href", ids[unquote(ref[1:])] + ref)
        if title or not b.toc:
            b.toc.append((0, title or fallback, name))
        b.add_page(name, serialise(page, title or fallback))


def _from_html(path: Path, meta: Meta) -> EpubBuilder:
    b = EpubBuilder(meta)
    root = clean(parse_html(path.read_bytes()))
    for source in list(root.iter("source")):  # the plain <img> beside it is the one that is kept
        _remove(source)
    used: dict[str, str] = {}
    folder = path.parent
    for img in list(root.iter("img")):
        src = img.get("src") or ""
        data = None
        if src.startswith("data:image/") and ";base64," in src:
            try:
                data = base64.b64decode(src.split(",", 1)[1])
            except (binascii.Error, ValueError):
                pass
        elif src:
            try:
                # Only files beside the page: a saved page must not pull in the rest of the disk.
                file = beside(folder, unquote(src.split("?")[0].split("#")[0]))
                if file and within(folder, file) and file.is_file() and file.stat().st_size < 50_000_000:
                    data = file.read_bytes()
            except (OSError, ValueError):
                pass
        name = _add_image(b, data, used, src)
        img.attrib.pop("srcset", None)
        if name:
            img.set("src", name)
        else:
            _remove(img)
    for a in root.iter("a"):  # other pages of the same website aren't in the book
        if a.get("href") and not re.match(r"#|https?:|mailto:", a.get("href"), re.I):
            del a.attrib["href"]
    for media in list(root.iter("video", "audio", "source", "track")):
        if media.getparent() is not None:
            media.attrib.pop("src", None)
            media.attrib.pop("poster", None)
    _split_pages(b, root, meta.title or "Start")
    return b


def _add_image(b: EpubBuilder, data: bytes | None, used: dict[str, str], key: str) -> str | None:
    if key in used:
        return used[key]
    if not data:
        return None
    kind = sniff_image(data)
    if kind and kind[0] in ("bmp", "webp"):
        data, kind = to_jpeg(data), ("jpg", "image/jpeg")
    if not kind or not data:
        return None
    name = used[key] = f"image{len(used):04d}.{kind[0]}"
    b.add_file(name, kind[1], data)
    return name


def _remove(el) -> None:
    parent, tail = el.getparent(), el.tail
    if tail:
        prev = el.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + tail
        else:
            parent.text = (parent.text or "") + tail
        el.tail = None
    parent.remove(el)


# -- fb2 --------------------------------------------------------------------------

def _from_fb2(path: Path, meta: Meta) -> EpubBuilder:
    try:
        root = parse_xml(path.read_bytes())
    except (etree.XMLSyntaxError, ValueError) as e:
        raise QuireError("This FB2 file is damaged.") from e
    b, used, images = EpubBuilder(meta), {}, {}
    for el in root.iter():
        if local(el) == "binary" and el.get("id"):
            try:
                name = _add_image(b, base64.b64decode("".join(el.itertext())), used, el.get("id"))
            except (binascii.Error, ValueError):
                name = None
            if name:
                images[el.get("id")] = name
    simple = {"emphasis": "em", "strong": "strong", "strikethrough": "s", "sub": "sub", "sup": "sup", "code": "code",
              "p": "p", "v": "p", "subtitle": "h3", "epigraph": "blockquote", "cite": "blockquote", "poem": "blockquote",
              "stanza": "div", "text-author": "p", "table": "table", "tr": "tr", "td": "td", "th": "th", "date": "p"}
    pages: list[tuple[int, str, str]] = []  # depth, title, html
    where: dict[str, int] = {}

    def ref(el):
        return next((v for k, v in el.attrib.items() if k.endswith("href")), "")

    def render(el) -> str:
        out = html.escape(el.text or "")
        for child in el:
            out += one(child) + html.escape(child.tail or "")
        return out

    def one(el) -> str:
        name = local(el)
        anchor = f' id="{html.escape(el.get("id"))}"' if name and el.get("id") else ""
        if el.get("id") if name else False:
            where[el.get("id")] = len(pages)
        if name == "image":
            src = images.get(ref(el).lstrip("#"))
            return f'<img src="{src}" alt=""/>' if src else ""
        if name == "empty-line":
            return '<p class="break">&#160;</p>'
        if name == "a":
            return f'<a href="{html.escape(ref(el))}"{anchor}>{render(el)}</a>'
        if name == "title":
            return "<h2>" + "<br/>".join(render(p) for p in el if local(p) == "p") + "</h2>"
        if name in simple:
            tag = simple[name]
            if name == "stanza":
                anchor += ' class="stanza"'
            return f"<{tag}{anchor}>{render(el)}</{tag}>"
        if name in ("section",):
            return f"<div{anchor}>{render(el)}</div>"
        return render(el) if name else ""

    def section(el, depth):
        title = next((text_of(c) for c in el if local(c) == "title"), "")
        subs = [c for c in el if local(c) == "section"]
        if subs and depth < 6:
            own = "".join(one(c) for c in el if local(c) != "section")
            if el.get("id"):
                where[el.get("id")] = len(pages)
                own = f'<div id="{html.escape(el.get("id"))}"></div>' + own
            if own.strip():
                pages.append((depth, title, own))
            for c in subs:
                section(c, depth + 1 if own.strip() else depth)
        else:
            pages.append((depth, title, one(el)))

    for body in (e for e in root if local(e) == "body"):
        intro = "".join(one(c) for c in body if local(c) != "section")
        title = next((text_of(c) for c in body if local(c) == "title"), "")
        if body.get("name", "").lower() in ("notes", "comments", "footnotes"):  # one page, not one for each note
            pages.append((0, title or "Notes", intro + "".join(one(c) for c in body if local(c) == "section")))
            continue
        if intro.strip():
            pages.append((0, title or body.get("name", "").title(), intro))
        for c in body:
            if local(c) == "section":
                section(c, 0)
    for i, (depth, title, content) in enumerate(pages):
        def fix(m):
            target = html.unescape(m.group(1))
            page = where.get(target)
            return f'href="part{page:04d}.xhtml#{m.group(1)}"' if page is not None else 'href=""'
        content = re.sub(r'href="#([^"]*)"', fix, content)
        name = f"part{i:04d}.xhtml"
        b.add_page(name, f"<html><body>{content}</body></html>".encode(), title)
        if title:
            b.toc.append((depth, title, name))
    return b


# -- docx -------------------------------------------------------------------------

def _number(n: int, kind: str) -> str:
    if kind in ("lowerLetter", "upperLetter"):
        out = chr(97 + (n - 1) % 26) * ((n - 1) // 26 + 1)
        return out.upper() if kind == "upperLetter" else out
    if kind in ("lowerRoman", "upperRoman") and 0 < n < 4000:
        out = ""
        for value, sign in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
                            (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
            out, n = out + sign * (n // value), n % value
        return out.upper() if kind == "upperRoman" else out
    return str(n)


GAP = "\x00"  # an empty paragraph, until it is clear what they mean in this document


class _Word:
    """The text of a Word document as HTML."""

    SKIP = {"del", "moveFrom", "Fallback", "instrText", "delText", "delInstrText", "sectPr", "footnoteRef", "endnoteRef"}

    def __init__(self, z: zipfile.ZipFile, b: EpubBuilder):
        self.z, self.b, self.used, self.names = z, b, {}, set(z.namelist())
        self.boxes: list[str] = []   # text boxes met inside the paragraph being read
        self.notes: list[tuple[str, str]] = []
        self.counts: dict[str, list[int]] = {}
        self.rels = {}
        for r in self.part("word/_rels/document.xml.rels"):
            if local(r) == "Relationship":
                self.rels[r.get("Id")] = (r.get("Target") or "", r.get("TargetMode") == "External")
        styles = {self.attr(s, "styleId"): s for s in self.part("word/styles.xml") if local(s) == "style"}
        self.styles = styles
        self.levels = {k: self.style_level(styles, k) for k in styles}
        self.targets: set[str] = set()  # bookmarks that something links to
        shapes, self.lists = {}, {}
        for el in self.part("word/numbering.xml"):
            if local(el) == "abstractNum":
                shapes[self.attr(el, "abstractNumId")] = {
                    self.attr(lvl, "ilvl"): (self.val(self.child(lvl, "numFmt")) or "decimal", self.val(self.child(lvl, "start")))
                    for lvl in el if local(lvl) == "lvl"}
            elif local(el) == "num":
                self.lists[self.attr(el, "numId")] = shapes.get(self.val(self.child(el, "abstractNumId")), {})
        self.note_parts = {kind: {self.attr(n, "id"): n for n in self.part(f"word/{kind}s.xml")} for kind in ("footnote", "endnote")}

    def part(self, name: str):
        return parse_xml(zip_read(self.z, name, 100 << 20)) if name in self.names else []

    @staticmethod
    def attr(el, name: str) -> str:
        return next((v for k, v in el.attrib.items() if k.rpartition("}")[2] == name), "")

    @staticmethod
    def child(el, name: str):
        return next((c for c in el if local(c) == name), None) if el is not None else None

    def val(self, el) -> str:
        return self.attr(el, "val") if el is not None else ""

    def on(self, props, name: str) -> bool:
        el = self.child(props, name)
        return el is not None and self.val(el) not in ("0", "false", "none")

    def style_level(self, styles, key) -> int:
        """1 to 6 when a style is a heading, itself or through the style it is based on; otherwise 0."""
        for _ in range(12):
            style = styles.get(key)
            if style is None:
                return 0
            name = self.val(self.child(style, "name")).lower()
            m = re.match(r"heading ?([1-6])$", name)
            if m or name == "title":
                return int(m.group(1)) if m else 1
            level = self.val(self.child(self.child(style, "pPr"), "outlineLvl"))
            if level.isdigit():
                return int(level) + 1 if int(level) < 6 else 0
            key = self.val(self.child(style, "basedOn"))
        return 0

    def setting(self, props, name: str):
        """A paragraph property: the paragraph's own, or the one its style gives it."""
        key = self.val(self.child(props, "pStyle"))
        for _ in range(12):
            found = self.child(props, name)
            if found is not None:
                return found
            style = self.styles.get(key)
            if style is None:
                return None
            props, key = self.child(style, "pPr"), self.val(self.child(style, "basedOn"))
        return None

    def look(self, props, listed: bool) -> str:
        align = {"center": "center", "right": "right", "end": "right"}.get(self.val(self.setting(props, "jc")))
        style = [f"text-align: {align}", "text-indent: 0"] if align else []
        ind = self.setting(props, "ind")
        left = (self.attr(ind, "left") or self.attr(ind, "start")) if ind is not None and not listed else ""
        if left.isdigit() and int(left) >= 200:  # twentieths of a point; a line of text is about 240
            style.append(f"margin-left: {min(int(left) / 240, 4):.1f}em")
        return f' style="{"; ".join(style)}"' if style else ""

    def picture(self, el) -> str:
        boxes = [x for x in el.iter() if local(x) == "txbxContent"]
        if boxes:
            self.boxes += [self.blocks(x).replace(GAP, "") for x in boxes]
            return ""
        out = ""
        for x in el.iter():
            rid = (self.attr(x, "embed") or (self.attr(x, "id") if local(x) == "imagedata" else "")) if local(x) else ""
            target, outside = self.rels.get(rid, ("", True))
            inner = "word/" + target.lstrip("/").removeprefix("word/")
            if not outside and inner in self.names and self.z.getinfo(inner).file_size < 50_000_000:
                img = _add_image(self.b, self.z.read(inner), self.used, inner)
                out += f'<img src="{img}" alt=""/>' if img else ""
        return out

    def note(self, el, kind: str) -> str:
        source = self.note_parts[kind].pop(self.attr(el, "id"), None)
        if source is None:
            return ""
        n = len(self.notes) + 1
        self.notes.append(("", ""))
        rels, self.rels, boxes, self.boxes = self.rels, {}, self.boxes, []  # a note has its own pictures and links
        text = self.blocks(source).replace(GAP, "")
        self.rels, self.boxes = rels, boxes
        self.notes[n - 1] = (f"note-{n}", text)
        return f'<a id="note-ref-{n}" href="#note-{n}"><sup>{n}</sup></a>'

    def run(self, el) -> str:
        text = ""
        for c in el:
            name = local(c)
            if name == "t":
                text += html.escape(c.text or "")
            elif name in ("br", "cr"):
                text += "<br/>"
            elif name in ("tab", "ptab"):
                text += " "
            elif name == "noBreakHyphen":
                text += "\u2011"
            elif name in ("drawing", "pict", "object"):
                text += self.picture(c)
            elif name in ("footnoteReference", "endnoteReference"):
                text += self.note(c, name.removesuffix("Reference"))
            elif name == "AlternateContent":
                text += "".join(self.run(x) for x in c if local(x) == "Choice")
        props = self.child(el, "rPr")
        if text and props is not None:
            tags = [tag for name, tag in (("b", "b"), ("i", "i"), ("strike", "s")) if self.on(props, name)]
            tags += {"superscript": ["sup"], "subscript": ["sub"]}.get(self.val(self.child(props, "vertAlign")), [])
            for tag in tags:
                text = f"<{tag}>{text}</{tag}>"
        return text

    def inline(self, el) -> str:
        out = ""
        for c in el:
            name = local(c)
            if not name or name in self.SKIP or name.endswith("Pr"):
                continue
            if name == "r":
                out += self.run(c)
            elif name == "hyperlink":
                target, body = self.rels.get(self.attr(c, "id"), ("", False))[0], self.inline(c)
                anchor = self.attr(c, "anchor")
                if not target and anchor in self.targets:
                    target = f"#at-{anchor}"
                out += f'<a href="{html.escape(target)}">{body}</a>' if target.startswith(("http", "mailto", "#")) else body
            elif name == "bookmarkStart":
                out += self.bookmark(c)
            elif name == "f":  # a fraction in an equation
                out += "/".join(self.inline(x) for x in c if local(x) in ("num", "den"))
            elif name in ("sup", "sub") and local(el) in ("sSup", "sSub", "sSubSup", "nary"):
                out += f"<{name}>{self.inline(c)}</{name}>"
            else:
                out += self.inline(c)
        return out

    def bookmark(self, el) -> str:
        name = self.attr(el, "name")
        return f'<a id="at-{html.escape(name)}"></a>' if name in self.targets else ""

    def marker(self, props) -> str:
        """The number or bullet in front of a list paragraph."""
        num = self.setting(props, "numPr")
        key, depth = self.val(self.child(num, "numId")), self.val(self.child(num, "ilvl")) or "0"
        if num is None or key == "0" or not depth.isdigit() or int(depth) > 8:
            return ""
        kind, start = self.lists.get(key, {}).get(depth, ("bullet", ""))
        if kind == "none":
            return ""
        if kind == "bullet":
            return "• "
        counts = self.counts.setdefault(key, [0] * 9)
        if not counts[int(depth)] and start.isdigit():
            counts[int(depth)] = int(start) - 1
        counts[int(depth)] += 1
        counts[int(depth) + 1:] = [0] * (8 - int(depth))
        return f"{_number(counts[int(depth)], kind)}. "

    def blocks(self, el) -> str:
        return "".join(self.block(c) for c in el)

    def block(self, el) -> str:
        name = local(el)
        if name == "p":
            outer, self.boxes = self.boxes, []
            props, body = self.child(el, "pPr"), self.inline(el)
            after, self.boxes = "".join(self.boxes), outer
            if not body.strip():
                return after or GAP
            level = self.levels.get(self.val(self.child(props, "pStyle")), 0)
            own = self.val(self.child(props, "outlineLvl"))
            if own.isdigit():
                level = int(own) + 1 if int(own) < 6 else 0
            mark = self.marker(props)
            if level:
                return f"<h{level}>{body}</h{level}>{after}"
            look = self.look(props, bool(mark))
            return (f'<p class="plain"{look}>{mark}{body}</p>' if mark else f"<p{look}>{body}</p>") + after
        if name == "tbl":
            rows = ""
            for tr in (c for c in el.iter() if local(c) == "tr" and self.table_of(c) is el):
                cells = "".join(f"<td{self.span(tc)}>{self.blocks(tc).replace(GAP, '')}</td>" for tc in tr.iter() if local(tc) == "tc" and self.row_of(tc) is tr)
                rows += f"<tr>{cells}</tr>"
            return f"<table>{rows}</table>"
        if name == "bookmarkStart":
            return self.bookmark(el)
        if not name or name in self.SKIP or name.endswith("Pr"):
            return ""
        return self.blocks(el)

    def span(self, tc) -> str:
        n = self.val(self.child(self.child(tc, "tcPr"), "gridSpan"))
        return f' colspan="{n}"' if n.isdigit() and int(n) > 1 else ""

    @staticmethod
    def table_of(el):
        return next((a for a in el.iterancestors() if local(a) == "tbl"), None)

    @staticmethod
    def row_of(el):
        return next((a for a in el.iterancestors() if local(a) == "tr"), None)

    def html(self) -> str:
        body = self.child(self.part("word/document.xml"), "body")
        if body is None:
            return ""
        self.targets = {self.attr(x, "anchor") for x in body.iter() if local(x) == "hyperlink"} - {""}
        content = self.blocks(body)
        # An empty paragraph marks a new scene, unless the writer puts one between all paragraphs.
        content = re.sub(f"{GAP}+(?=<h[1-6]|<table|$)|(?<=</h[1-6]>){GAP}+|^{GAP}+", "", content)
        rare = len(re.findall(f"{GAP}+", content)) <= 0.25 * content.count("<p")
        content = re.sub(f"{GAP}+", '<p class="break">&#160;</p>' if rare else "", content)
        if self.notes:
            content += "<h1>Notes</h1>" if re.search("<h[1-3]>", content) else "<hr/>"
            for n, (key, text) in enumerate(self.notes, 1):
                content += f'<div id="{key}"><p class="plain"><a href="#note-ref-{n}">{n}</a></p>{text}</div>'
        return content


def _from_docx(path: Path, meta: Meta) -> EpubBuilder:
    b = EpubBuilder(meta)
    with zipfile.ZipFile(path) as z:
        content = _Word(z, b).html()
    _split_pages(b, clean(parse_html(f"<html><body>{content}</body></html>".encode())), meta.title or "Start")
    return b


# -- comics -----------------------------------------------------------------------

def _from_cbz(path: Path, meta: Meta) -> EpubBuilder:
    b = EpubBuilder(meta)
    with zipfile.ZipFile(path) as z:
        info = next((n for n in z.namelist() if n.lower().endswith("comicinfo.xml")), None)
        if info:
            b.rtl = b"YesAndRightToLeft" in zip_read(z, info, 1 << 20)
        if sum(z.getinfo(n).file_size for n in comic_pages(z)) > 1 << 30:
            raise QuireError("This comic holds more than 1 GB of pictures, which is too large to convert.")
        for n, name in enumerate(comic_pages(z)):
            if z.getinfo(name).file_size > 100_000_000:
                continue
            data = z.read(name)
            kind = sniff_image(data)
            if not kind or kind[0] not in ("jpg", "png", "gif"):
                data, kind = to_jpeg(data), ("jpg", "image/jpeg")
            if not data:
                continue
            image = f"page{n:04d}.{kind[0]}"
            b.add_file(image, kind[1], data)
            b.add_page(f"part{n:04d}.xhtml",
                       f'<html><body><div class="full"><img src="{image}" alt="Page {n + 1}"/></div></body></html>'.encode(),
                       f"Page {n + 1}")
    return b


# -- kindle files -----------------------------------------------------------------

# How a Kindle lays out the old format, which has no stylesheets. Quotes inside quotes stop getting narrower.
MOBI_CSS = b"""p { margin: 0; text-indent: 1.5em; }
blockquote { margin: 0 0 0 2em; }
blockquote blockquote blockquote blockquote { margin-left: 0; }
h1, h2, h3, h4, h5, h6 { page-break-after: avoid; }
img { max-width: 100%; height: auto; }
"""
FONT_SIZES = " .63 .75 1 1.13 1.42 2 3".split(" ")  # what <font size> 1 to 7 mean, in ems
_LENGTH = re.compile(r"(-?)(\d{1,4}(?:\.\d+)?)(em|pt|px|%|)$")


def _mobi_layout(tree) -> None:
    """The old format writes the space above as 'height' and the first line's indent as 'width'."""
    for el in tree.iter("p", "div", "blockquote", "li", "ol", "ul", "h1", "h2", "h3", "h4", "h5", "h6"):
        style = []
        above, indent = (_LENGTH.match((el.attrib.pop(k, "") or "").strip()) for k in ("height", "width"))
        if above and not above.group(1):
            style.append(f"margin-top: {above.group(2)}{above.group(3) or 'px'}")
        if el.tag == "p" and el.find(".//img") is not None and not text_of(el):
            style.append("text-indent: 0")
        elif indent and indent.group(3) != "%" and el.tag not in ("li", "ol", "ul"):
            sign, n, unit = indent.groups()
            style.append(f"text-indent: {sign}{n}{unit or 'px'}")
            if sign:  # a hanging first line needs room to hang into
                style.append(f"margin-left: {n}{unit or 'px'}")
        align = (el.attrib.pop("align", "") or "").lower()
        if align in ("left", "right", "center", "justify"):
            style.append(f"text-align: {align}")
        if style:
            el.set("style", "; ".join(filter(None, [(el.get("style") or "").strip().rstrip(";"), *style])))
    for el in tree.iter("font"):  # in ems, so that titles grow and shrink with the text
        m = re.fullmatch(r"\s*([+-]?)(\d)\s*", el.attrib.pop("size", "") or "")
        if m:
            n = int(m.group(2))
            n = {"+": 3 + n, "-": 3 - n}.get(m.group(1), n)
            el.set("style", f"font-size: {FONT_SIZES[max(1, min(7, n))]}em")


def _from_mobi(path: Path, meta: Meta) -> EpubBuilder:
    source = MobiFile(path)
    contents = source.contents()
    old = {} if source.kf8 else {"css": MOBI_CSS, "fix": _mobi_layout}
    b = EpubBuilder(meta)
    for name, (kind, data) in contents.files.items():
        b.add_file(name, kind, data)
    for name, data in contents.pages:
        b.add_page(name, data, **(old or {"css": None}))
    for depth, title, file, anchor in contents.toc:
        b.toc.append((depth, title, f"{file}#{anchor}" if anchor else file))
    return b


# -- calibre, when it is installed ----------------------------------------------

def find_calibre() -> str | None:
    """calibre's converter, used only for pairs Quire can't do itself."""
    found = shutil.which("ebook-convert")
    if found:
        return found
    for root in (os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)")):
        if root and (Path(root) / "Calibre2" / "ebook-convert.exe").is_file():
            return str(Path(root) / "Calibre2" / "ebook-convert.exe")
    for root in ("/Applications", Path.home() / "Applications") if sys.platform == "darwin" else ():
        if (exe := Path(root) / "calibre.app/Contents/MacOS/ebook-convert").is_file():
            return str(exe)
    return None


def calibre_convert(source: Path, dest: Path) -> None:
    exe = find_calibre()
    if not exe:
        raise QuireError("This conversion needs calibre, which isn't installed on this computer.")
    r = subprocess.run([exe, str(source), str(dest)], capture_output=True, timeout=1800,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0 or not dest.is_file():
        raise QuireError("calibre couldn't convert this book.")
