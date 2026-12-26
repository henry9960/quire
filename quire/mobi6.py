"""Write MOBI files, the format Kindles had before AZW3, from EPUB.

On a 2026 Kindle the AZW3 books that Quire made froze on a white screen after a few pages, and this format doesn't. It knows no
stylesheets: a paragraph says how far it is from the one above (height), how far its first line goes in (width) and how its lines
are set (align). So a book's own styles are worked out here and written in those terms.
"""
from __future__ import annotations

import hashlib
import re
import struct
import unicodedata
import uuid
from pathlib import Path
from types import SimpleNamespace

import cssselect
from lxml import etree

from .epub import Epub, parse_html, resolve_href
from .images import image_width, sniff_image, to_jpeg
from .kf8 import (NONE, RECORD, SVG, Strings, Writer, b32, decode_css, drop_comments, for_media, index_records, language_code, pad4,
                  palmdoc_compress, tbs, vwi)
from .meta import Meta
from .util import QuireError, language_tag, local
from .xhtml import XLINK, clean

HEADINGS = {"h1": 2.0, "h2": 1.5, "h3": 1.17, "h4": 1.0, "h5": .83, "h6": .67}
BLOCKS = {"p", "div", "blockquote", "li", "ul", "ol", "table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption", "pre", "dl", "dt", "dd",
          "section", "article", "aside", "header", "footer", "nav", "main", "figure", "figcaption", "center", "address", "hr", "body", *HEADINGS}
TABLES = {"table", "thead", "tbody", "tfoot", "tr", "td", "th", "caption"}
SKIP = {"script", "style", "head", "title", "template", "rp", "rt", "audio", "video", "iframe", "map"}
INHERITED = ("text-align", "text-indent", "font-weight", "font-style", "white-space", "visibility", "direction", "list-style-type")
SIZES = {"xx-small": .6, "x-small": .75, "small": .89, "medium": 1, "large": 1.2, "x-large": 1.5, "xx-large": 2, "smaller": .83, "larger": 1.2}
# What a browser does with these by itself.
USUAL = {**{h: {"font-weight": "bold", "margin-top": ".8em", "margin-bottom": ".8em"} for h in HEADINGS},
         **{t: {"margin-top": "1em", "margin-bottom": "1em"} for t in ("p", "dl", "pre", "ul", "ol")},
         "blockquote": {"margin-top": "1em", "margin-bottom": "1em", "margin-left": "2.5em"}, "dd": {"margin-left": "2.5em"},
         "figure": {"margin-top": "1em", "margin-bottom": "1em"}, "center": {"text-align": "center"}, "th": {"font-weight": "bold"},
         "caption": {"text-align": "center"}, "pre": {"white-space": "pre", "margin-top": "1em", "margin-bottom": "1em"},
         **{t: {"font-weight": "bold"} for t in ("b", "strong")}, **{t: {"font-style": "italic"} for t in ("i", "em", "cite", "dfn", "var", "address")},
         "u": {"text-decoration": "underline"}, "ins": {"text-decoration": "underline"},
         **{t: {"text-decoration": "line-through"} for t in ("s", "strike", "del")},
         "sup": {"vertical-align": "super"}, "sub": {"vertical-align": "sub"}, "small": {"font-size": "smaller"}, "big": {"font-size": "larger"}}
_STATES = re.compile(r"::|:(before|after|first-l|hover|link|visited|active|focus|target)", re.I)
_LENGTH = re.compile(r"(-?\d*\.?\d+)\s*(em|rem|ex|px|pt|pc|in|cm|mm|%|vw|vh)?")
_IN_EMS = {"em": 1, "rem": 1, "ex": .5, "px": 1 / 16, "pt": 1 / 12, "pc": 1, "in": 6, "cm": 2.36, "mm": .236, "%": .2, "vw": .2, "vh": .2}


def ems(value: str | None) -> float:
    """A length in ems. One given as part of the page's width is taken for a narrow page."""
    m = _LENGTH.fullmatch((value or "").strip())
    return max(-60.0, min(60.0, float(m[1]) * _IN_EMS[m[2] or "px"])) if m else 0.0


def scale(value: str | None) -> float:
    """How much larger or smaller than the text around it a font-size makes something."""
    value = (value or "").strip()
    if value in SIZES:
        return SIZES[value]
    size = ems(value) / 20 if value.endswith("%") else ems(value)
    return min(size, 10.0) if size > 0 else 1.0


def said(body: str) -> dict[str, tuple[str, bool]]:
    """{property: (value, whether it is !important)} of a rule."""
    out = {}
    for line in body.split(";"):
        name, _, value = line.partition(":")
        name, value = name.strip().lower(), value.strip().lower()
        firm = value.endswith("important") and "!" in value
        value = value.partition("!")[0].strip()
        if not value or value == "inherit":
            continue
        if name in ("margin", "padding"):
            v = value.split()
            v = {1: v * 4, 2: v * 2, 3: v + v[1:2]}.get(len(v), v[:4])
            out |= {f"{name}-{side}": (x, firm) for side, x in zip(("top", "right", "bottom", "left"), v)}
        elif name == "font":
            for word in value.split():
                if word in ("bold", "italic", "oblique"):
                    out["font-weight" if word == "bold" else "font-style"] = (word, firm)
        elif name in ("break-before", "break-after"):
            out["page-" + name] = (value, firm)
        else:
            out["text-decoration" if name == "text-decoration-line" else name] = (value, firm)
    return out


def seen(text: str | None) -> bool:
    """Whether there is anything but spaces between tags. A hard space is something: books use it for an empty line."""
    return bool((text or "").strip(" \t\r\n\f"))


def rules(css: str) -> list[tuple[str, dict]]:
    """[(selector, what it says)] for this kind of Kindle."""
    css, out = drop_comments(css), []

    def read(text):
        at = 0
        while (start := text.find("{", at)) >= 0:
            head, depth, end = text[at:start].rpartition(";")[2].strip(), 1, start + 1
            while end < len(text) and depth:
                depth += {"{": 1, "}": -1}.get(text[end], 0)
                end += 1
            body, at = text[start + 1:end - 1 if not depth else end], end
            if head[:1] != "@":
                if props := said(body):
                    out.extend((s.strip(), props) for s in head.split(",") if s.strip() and not _STATES.search(s))
            elif re.match(r"@media\b(?!.*(\bnot\b|kf8|print))", head, re.I | re.S):
                read(body)
    read(css)
    return out


class Mobi6(Writer):
    """The pages of a book as one long text. Pictures, the contents list and where to begin are worked out as for AZW3."""

    def __init__(self, book: Epub, meta: Meta, progress=None):
        super().__init__(book, meta, progress)
        self.fragments, self.first_fragment = [SimpleNamespace(insert=0)], [0]  # places are plain offsets here
        self.out: list[bytes] = []
        self.size = 0
        self.places: dict[tuple[str, str], int] = {}       # (file, id) -> offset; the file itself has the id ""
        self.waiting: list[tuple[str, str]] = []           # places that belong to whatever is written next
        self.jumps: list[tuple[int, str, str]] = []        # (piece of `out` to fill in, file, id)
        self.fonts: list[tuple[int, float]] = []           # (piece of `out` to fill in, how large)
        self.letters: dict[float, int] = {}                # how much text there is of each size
        self.sheets: dict[str, list] = {}
        self.gap, self.breaks, self.fresh = 0.0, False, True
        self.lead, self.turn = True, False                 # at the start of a line; a new line is due
        self.selectors: dict[str, tuple | None] = {}
        self.sizes: dict[int, int] = {}                    # how wide each picture that is shown is

    # -- styles --------------------------------------------------------------------------
    def _sheet(self, path: str | None, media: str | None, seen: frozenset = frozenset()) -> list:
        if not path or path in seen:
            return []
        if path not in self.sheets:
            css = decode_css(self.book.read(path))
            found = []
            for m in re.finditer(r"""@import\s+(?:url\(\s*)?["']?([^"')\s;]+)""", drop_comments(css), re.I):
                found += self._sheet(self.book.real_name(resolve_href(path, m[1])[0] or ""), None, seen | {path})
            self.sheets[path] = found + rules(css)
        return self.sheets[path] if for_media("x", media) == "x" else []

    def styles(self, tree, href: str) -> dict:
        """{element: its own properties} for a page."""
        found = []
        for el in tree.find("head"):
            if el.tag == "link":
                found += self._sheet(self.book.real_name(resolve_href(href, el.get("href") or "")[0] or ""), el.get("media"))
            elif el.tag == "style" and for_media("x", el.get("media")) == "x":
                found += rules("".join(el.itertext()))
        here = {f".{c}" for el in tree.iter() for c in (el.get("class") or "").split()} | {f"#{el.get('id')}" for el in tree.iter() if el.get("id")}
        rows: dict = {}
        for order, (selector, props) in enumerate(found):
            if any(name not in here for name in re.findall(r"[.#][\w-]+", re.sub(r"\[[^\]]*\]|:not\([^)]*\)", "", selector))):
                continue
            if selector not in self.selectors:
                try:
                    parsed = cssselect.parse(selector)[0]
                    path = etree.XPath(cssselect.HTMLTranslator().selector_to_xpath(parsed))
                    self.selectors[selector] = (path, parsed.specificity())
                except (cssselect.SelectorError, etree.XPathError, IndexError):
                    self.selectors[selector] = None
            if match := self.selectors[selector]:
                try:
                    chosen = match[0](tree)
                except etree.XPathError:  # it names something from outside HTML
                    chosen, self.selectors[selector] = [], None
                for el in chosen:
                    rows.setdefault(el, []).append((match[1], order, props))
        out = {}
        for el in tree.iter():
            if isinstance(el.tag, str):
                usual = {k: (v, False) for k, v in USUAL.get(el.tag, {}).items()}
                if (align := (el.get("align") or "").lower()) in ("left", "right", "center", "justify"):
                    usual["text-align"] = (align, False)
                kept: dict = {}
                for props in (usual, *(r[2] for r in sorted(rows.get(el, ()), key=lambda r: r[:2])), said(el.get("style") or "")):
                    kept |= {k: v for k, v in props.items() if v[1] or not kept.get(k, ("", False))[1]}
                out[el] = {k: v for k, (v, _) in kept.items()}
        return out

    # -- writing -----------------------------------------------------------------------------
    def put(self, data: str) -> None:
        raw = data.encode("utf-8")
        self.out.append(raw)
        self.size += len(raw)

    def here(self) -> None:
        """Settle the places that were waiting for something to point at."""
        for place in self.waiting:
            self.places.setdefault(place, self.size)
        self.waiting.clear()

    def begin(self) -> None:
        """Called before anything a person can see."""
        if self.breaks and not self.fresh:
            self.put("<mbp:pagebreak/>")
        self.breaks = self.fresh = False
        self.here()

    def text_of_page(self, text: str | None, look: dict) -> None:
        text = unicodedata.normalize("NFC", (text or "").replace("\u00ad", ""))
        if self.turn and seen(text):
            self.put("<br/>")
            self.turn, self.lead = False, True
        if not look["pre"]:
            text = re.sub(r"[ \t\r\n\f]+", " ", text)
            if self.lead:
                text = text.lstrip(" ")
        if not text:
            return
        self.lead = False if not look["pre"] and text[-1:] != " " else self.lead
        self.letters[look["size"]] = self.letters.get(look["size"], 0) + len(text)
        text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        if look["pre"] and not look.get("as is"):
            text = text.replace("\r", "").replace("\n", "<br/>").replace("  ", "\u00a0 ")
        self.put(text)

    def number(self, value: float) -> str:
        value = max(-12.0, min(12.0, value))
        return f"{value:.2f}".rstrip("0").rstrip(".") + "em" if abs(value) >= .05 else "0pt"

    def look(self, el, before: dict) -> dict:
        """How an element looks, from its own styles and what is around it."""
        own = self.own.get(el, {})
        now = {**before, **{k: own[k] for k in INHERITED if k in own}, "own": own}
        now["size"] = before["size"] * scale(own.get("font-size")) if own.get("font-size") else before["size"]
        if el.tag in HEADINGS and "font-size" not in own:
            now["size"] = before["size"] * HEADINGS[el.tag]
        now["pre"] = str(now.get("white-space", "")).startswith("pre")
        line = own.get("text-decoration", "")
        now["under"], now["struck"] = before["under"] or "underline" in line, before["struck"] or "line-through" in line
        if own.get("display") == "none" or el.get("hidden") is not None or now.get("visibility") == "hidden":
            now["gone"] = True
        if el.get("dir"):
            now["direction"] = el.get("dir").lower()
        return now

    def wrap(self, look: dict, given: dict) -> tuple[list[str], dict]:
        """Open the tags that make text look so. Returns the ones to close, and what they give."""
        shut, given = [], dict(given)
        tags = [("b", str(look.get("font-weight")) in ("bold", "bolder", "600", "700", "800", "900")),
                ("i", look.get("font-style") in ("italic", "oblique")), ("u", look["under"]), ("strike", look["struck"])]
        for tag, wanted in tags:
            if wanted and not given.get(tag):
                self.put(f"<{tag}>")
                shut.append(f"</{tag}>")
                given[tag] = True
        if abs(look["size"] - given["size"]) > .02:
            self.put('<font size="')
            self.fonts.append((len(self.out), look["size"]))
            self.put("3")
            self.put('">')
            shut.append("</font>")
            given["size"] = look["size"]
        return shut, given

    def close(self, shut: list[str]) -> None:
        for tag in reversed(shut):
            self.put(tag)

    @staticmethod
    def is_block(el) -> bool:
        return isinstance(el.tag, str) and el.tag in BLOCKS

    def holds_blocks(self, el) -> bool:
        return any(self.is_block(d) for d in el.iterdescendants())

    def shows(self, el) -> bool:
        return any(seen(t) for t in el.itertext()) or any(isinstance(d.tag, str) and local(d) in ("img", "svg", "hr", "br") for d in el.iter())

    def marks(self, el) -> str:
        """What Service._own_copy looks for in the notes that an idea added."""
        return (' id="quire-back"' if el.get("id") == "quire-back" else "") + (' class="quire-note"' if el.get("class") == "quire-note" else "")

    def names(self, el) -> bool:
        if el.get("id"):
            self.waiting.append((self.href, el.get("id")))
        return bool(el.get("id"))

    def block(self, el, before: dict) -> None:
        look = self.look(el, before)
        if look.get("gone") or el.tag in SKIP:
            self.waiting += [(self.href, d.get("id")) for d in el.iter() if isinstance(d.tag, str) and d.get("id")]
            return
        own = look["own"]
        if own.get("page-break-before") in ("always", "left", "right", "page") and not look["cell"]:
            self.breaks = True
        self.names(el)
        self.gap = max(self.gap, ems(own.get("margin-top")) + ems(own.get("padding-top")))
        if el.tag not in ("ul", "ol", "li") and not look["cell"]:
            look["left"] = before["left"] + ems(own.get("margin-left")) + ems(own.get("padding-left"))
        plain = look.get("list-style-type") == "none"
        if el.tag == "hr":
            self.begin()
            self.put('<hr width="60%"></hr>')
        elif el.tag in ("ul", "ol") and not plain:
            self.listed(el, look)
        elif el.tag == "table":
            self.table(el, look)
        elif self.holds_blocks(el):
            note = self.marks(el)
            if note:
                self.begin()
                self.put(f"<div{note}>")
            self.inside(el, look)
            self.put("</div>") if note else None
        elif self.shows(el):
            self.paragraph(el, look)
        self.gap = max(self.gap, ems(own.get("margin-bottom")) + ems(own.get("padding-bottom")))
        if own.get("page-break-after") in ("always", "left", "right", "page") and not look["cell"]:
            self.breaks = True

    def inside(self, el, look: dict) -> None:
        """What a block holds: blocks one by one, and any loose text between them as paragraphs of their own."""
        loose = [("text", el.text)]

        def settle():
            if any(kind == "text" and seen(what) or kind == "el" and self.shows(what) for kind, what in loose):
                self.paragraph(None, look, loose)
            else:
                self.waiting += [(self.href, d.get("id")) for kind, what in loose if kind == "el" for d in what.iter() if isinstance(d.tag, str) and d.get("id")]
            loose.clear()
        for child in el:
            if self.is_block(child):
                settle()
                self.block(child, look)
            elif self.holds_blocks(child):  # <a> or <span> around whole paragraphs
                settle()
                self.names(child)
                if not (inner := self.look(child, look)).get("gone"):
                    self.inside(child, inner)
            else:
                loose.append(("el", child))
            loose.append(("text", child.tail))
        settle()

    def paragraph(self, el, look: dict, loose: list | None = None) -> None:
        """One paragraph, from an element that holds no other, or from loose pieces."""
        bold = str(look.get("font-weight")) in ("bold", "bolder", "600", "700", "800", "900")
        tag = el.tag if el is not None and (el.tag in HEADINGS and bold or el.tag == "pre") else "p"
        indent, left = ems(look.get("text-indent")), look["left"]
        self.begin()
        # A first line that hangs out needs the room it hangs into, which this format makes by itself.
        quotes = 0 if look["cell"] else max(0, min(4, round((left + min(0.0, indent)) / 2.5)))
        self.put("<blockquote>" * quotes) if quotes else None
        attrs = self.marks(el) if el is not None else ""
        if not look["cell"]:
            attrs += f' height="{self.number(max(0.0, self.gap))}" width="{self.number(indent)}"'
        if (align := look.get("text-align")) in ("left", "right", "center", "justify"):
            attrs += f' align="{align}"'
        if look.get("direction") == "rtl":
            attrs += ' dir="rtl"'
        self.put(f"<{tag}{attrs}>")
        self.gap, self.lead, self.turn = 0.0, True, False
        if tag == "pre":
            look = {**look, "as is": True}
        self.run(el, look, loose, {"size": 1.0, "b": tag in HEADINGS})
        self.put(f"</{tag}>" + "</blockquote>" * quotes)
        self.gap = 0.0

    def run(self, el, look: dict, loose: list | None, given: dict) -> None:
        """The words of a paragraph."""
        before = len(self.out), self.size, len(self.fonts)
        shut, given = self.wrap(look, given)
        opened = len(self.out)
        if loose is None:
            self.text_of_page(el.text, look)
            for child in el:
                self.word(child, look, given)
                self.text_of_page(child.tail, look)
        else:
            for kind, what in loose:
                self.text_of_page(what, look) if kind == "text" else self.word(what, look, given)
        if len(self.out) == opened:  # nothing came of it
            del self.out[before[0]:], self.fonts[before[2]:]
            self.size = before[1]
        else:
            self.close(shut)

    def word(self, el, before: dict, given: dict) -> None:
        """Something in a line of text."""
        if not isinstance(el.tag, str):
            return
        look, name = self.look(el, before), local(el)
        if look.get("gone") or name in SKIP:
            self.waiting += [(self.href, d.get("id")) for d in el.iter() if isinstance(d.tag, str) and d.get("id")]
            return
        apart = look["own"].get("display") == "block"  # a <span> set on a line of its own
        if apart and not self.lead:
            self.turn = True
        if self.names(el):
            self.here()
            if name != "a" or not el.get("href"):
                self.put("<a></a>")
        if name in ("br", "wbr"):
            self.put("<br/>") if name == "br" else None
            self.lead = name == "br" or self.lead
        elif name == "img":
            src = el.get("src") or ""
            index = self.inline(src) if src[:5].lower() == "data:" else self.image(resolve_href(self.href, src)[0])
            self.shown(index, el, look)
        elif el.tag == f"{{{SVG}}}svg":
            for e in el.iter(f"{{{SVG}}}image"):
                self.shown(self.image(resolve_href(self.href, e.get(f"{{{XLINK}}}href") or e.get("href") or "")[0]), None, look)
        elif el.tag[:1] == "{":  # a formula, as far as its letters say it
            self.text_of_page(" ".join("".join(el.itertext()).split()), look)
        else:
            shut = self.jump(el) if name == "a" else []
            if name in ("code", "tt", "kbd", "samp") and not look.get("as is"):
                self.put("<tt>")
                shut.append("</tt>")
            if (up := look["own"].get("vertical-align")) in ("super", "sub") and not given.get("up"):
                self.put("<sup>" if up == "super" else "<sub>")
                shut.append("</sup>" if up == "super" else "</sub>")
                given = {**given, "up": True}
                look["size"] = given["size"]  # it is made small by itself
            self.run(el, look, None, given)
            self.close(shut)
            self.turn = apart or self.turn

    def jump(self, el) -> list[str]:
        target = (el.get("href") or "").strip()
        path, fragment = resolve_href(self.href, target)
        real = self.book.real_name(path) if path else None
        if target.startswith("#"):
            real, fragment = self.href, fragment or target[1:]
        if real in self.files:
            self.put("<a filepos=")
            self.jumps.append((len(self.out), real, fragment))
            self.put("0" * 10)
            self.put(">")
        elif re.match(r"(https?|mailto|tel):", target, re.I):
            self.put('<a href="' + target.replace("&", "&amp;").replace('"', "%22").replace("<", "%3C").replace(">", "%3E") + '">')
        else:
            return []
        return ["</a>"]

    def shown(self, index: int | None, el, look: dict) -> None:
        if index is None:
            return
        if index not in self.sizes:  # the old format shows JPEG and GIF everywhere, and PNG only on some
            data = self.resources[index]
            if sniff_image(data)[0] not in ("jpg", "gif"):
                self.resources[index] = to_jpeg(data, (1600, 2560)) or data
            self.sizes[index] = image_width(self.resources[index])
        if self.turn:
            self.put("<br/>")
            self.turn = False
        size = ""
        if el is not None and self.sizes[index] < 300:  # a letter or an ornament that has to fit in the line
            for side in ("width", "height"):
                value = look["own"].get(side) or el.get(side) or ""
                if not value.endswith("%") and ems(value) > 0:
                    size += f' {side}="{round(ems(value) * 16)}"'
        self.put(f'<img align="baseline" recindex="{index + 1:05d}"{size}></img>')
        self.lead = False

    def listed(self, el, look: dict) -> None:
        self.begin()
        look = {**look, "left": 0.0}
        start = el.get("start") or ""
        self.put(f"<{el.tag}" + (f' start="{int(start)}"' if start.isascii() and start.isdigit() else "") + ">")
        for item in el:
            if not isinstance(item.tag, str):
                continue
            now = self.look(item, look)
            if now.get("gone"):
                continue
            if item.tag != "li":
                self.block(item, look)
                continue
            self.names(item)
            self.begin()
            value = item.get("value") or ""
            self.put("<li" + (f' value="{int(value)}"' if value.isascii() and value.isdigit() else "")
                     + f' height="{self.number(max(self.gap, ems(now["own"].get("margin-top"))))}" width="0pt">')
            self.gap = 0.0
            self.first_inside(item, now)
            self.put("</li>")
        self.put(f"</{el.tag}>")

    def first_inside(self, el, look: dict) -> None:
        """What a list item or a table cell holds. Its first paragraph goes right behind the bullet or the edge."""
        self.lead, self.turn = True, False
        if not self.holds_blocks(el):
            self.run(el, look, None, {"size": 1.0})
            return
        first = next((c for c in el if isinstance(c.tag, str)), None)
        if not (el.text or "").strip() and first is not None and first.tag in ("p", "div") and not self.holds_blocks(first):
            now = self.look(first, look)
            self.names(first)
            self.here()
            self.run(first, now, None, {"size": 1.0})
            rest = etree.Element("div")
            rest.text = first.tail
            rest.extend(list(el)[1:])  # the page isn't used again
            self.inside(rest, look)
        else:
            self.inside(el, look)

    def table(self, el, look: dict) -> None:
        self.begin()
        self.gap = 0.0
        look = {**look, "left": 0.0, "cell": True, "text-indent": "0"}
        border = el.get("border") or ""
        self.put("<table" + (f' border="{int(border)}"' if border.isascii() and border.isdigit() else "") + ">")

        def rows(part, before):
            for child in part:
                if not isinstance(child.tag, str):
                    continue
                now = self.look(child, before)
                if now.get("gone"):
                    continue
                self.names(child)
                if child.tag in ("tr", "caption"):
                    self.here()
                    self.put("<tr>")
                    for cell in [child] if child.tag == "caption" else child:
                        if not isinstance(cell.tag, str) or cell.tag not in ("td", "th", "caption"):
                            continue
                        inner = self.look(cell, now)
                        self.names(cell)
                        self.here()
                        spans = "".join(f' {k}="{int(cell.get(k))}"' for k in ("colspan", "rowspan") if re.fullmatch(r"\d{1,3}", cell.get(k) or ""))
                        align = inner.get("text-align")
                        spans += f' align="{align}"' if align in ("left", "right", "center") else ""
                        self.put(f"<td{spans}>")
                        self.first_inside(cell, inner)
                        self.put("</td>")
                    self.put("</tr>")
                elif child.tag in ("thead", "tbody", "tfoot"):
                    rows(child, now)
        rows(el, look)
        self.put("</table>")

    # -- the book ----------------------------------------------------------------------------------
    def locate(self, href: str, fragment: str) -> tuple[int, int]:
        return 0, self.places.get((href, fragment), self.places[href, ""])

    def build_pages(self) -> None:
        spine = self.book.spine
        if not spine:
            raise QuireError("This EPUB lists no readable pages.")
        self.files = {item.href: i for i, item in enumerate(spine)}
        cover_first = self.start_page() if self.meta.cover else 0  # the Kindle shows the cover by itself
        guide = {(el.get("type") or "").lower(): resolve_href(self.book.opf_path, el.get("href") or "") for el in self.book.opf.iter()
                 if isinstance(el.tag, str) and local(el) == "reference"}
        nav = next((i.href for i in self.book.items.values() if "nav" in i.properties.split() and i.href in self.files), None)
        contents = (nav, "") if nav else (self.book.real_name(guide.get("toc", ("", ""))[0] or ""), guide.get("toc", ("", ""))[1])
        self.put("<html><head><guide>")
        for kind, name, (href, fragment) in (("toc", "Table of Contents", contents), ("text", "Begin Reading", (spine[cover_first].href, ""))):
            if href in self.files:
                self.put(f'<reference type="{kind}" title="{name}" filepos=')
                self.jumps.append((len(self.out), href, fragment))
                self.put("0" * 10)
                self.put(" />")  # nothing works without this space
        self.put("</guide></head><body>")
        for number, item in enumerate(spine):
            tree = clean(parse_html(self.book.read(item.href)))
            self.href, body = item.href, tree.find("body")
            self.waiting.append((item.href, ""))
            self.gap, self.breaks = 0.0, True
            if number >= cover_first and self.shows(body):
                self.own = self.styles(tree, item.href)
                root = {"size": 1.0, "left": 0.0, "cell": False, "under": False, "struck": False, "pre": False, "own": {}}
                root = self.look(tree, root)
                root["size"] = 1.0
                if self.own.get(body, {}).get("font-size"):  # the size of the whole book's text is up to the reader
                    self.own[body].pop("font-size")
                self.names(body)
                self.inside(body, {**self.look(body, root), "left": 0.0})
            else:
                self.waiting += [(item.href, d.get("id")) for d in tree.iter() if isinstance(d.tag, str) and d.get("id")]
            self.progress(0.6 * (number + 1) / len(spine))
        self.here()
        self.put("</body></html>")
        for piece, href, fragment in self.jumps:
            self.out[piece] = b"%010d" % self.locate(href, fragment)[1]
        usual = max(self.letters, key=self.letters.get, default=1.0)
        for piece, size in self.fonts:
            self.out[piece] = b"%d" % (1 + sum(size / usual >= edge for edge in (.6, .9, 1.07, 1.3, 1.75, 2.4)))
        self.text = b"".join(self.out)

    def write(self, dest: Path) -> None:
        m, cover = self.meta, None
        if m.cover:
            jpeg = m.cover if m.cover[:3] == b"\xff\xd8\xff" else to_jpeg(m.cover, (1600, 2560))
            thumb = to_jpeg(m.cover, (330, 470), 80)
            if jpeg and thumb:
                cover = self.add_resource(jpeg)
                self.add_resource(thumb)
        self.build_pages()
        text, toc = self.text, self.toc_lines()
        bounds = [t.pos for t in toc] + [len(text)]
        records: list[bytes] = []
        count = -(-len(text) // RECORD)
        for i in range(count):
            a, b = i * RECORD, min((i + 1) * RECORD, len(text))
            extra = 0
            while b + extra < len(text) and extra < 3 and text[b + extra] & 0xC0 == 0x80:
                extra += 1
            records.append(palmdoc_compress(text[a:b]) + text[b:b + extra] + bytes([extra]) + tbs(bounds, a, b, 0))
            if i % 32 == 0:
                self.progress(0.6 + 0.3 * i / count)
        slack = -sum(map(len, records)) % 4
        if slack:
            records.append(b"\0" * slack)
        first_other = ncx_at = len(records) + 1
        names, width = Strings(), max(2, len(f"{len(toc) - 1:X}"))
        records += index_records([(1, 1, 1, 0), (2, 1, 2, 0), (3, 1, 4, 0), (4, 1, 8, 0)], [
            (f"{n:0{width}X}".encode(), b"\x0f" + vwi(t.pos) + vwi(bounds[n + 1] - t.pos) + vwi(names.add(t.title)) + vwi(0))
            for n, t in enumerate(toc)], names)
        pictures_at = len(records) + 1
        records += self.resources
        last = len(records)
        records += [bytes.fromhex("464C4953000000080041000000000000FFFFFFFF000100030000000300000001FFFFFFFF"),
                    b"FCIS" + struct.pack(">8I2HI", 20, 16, 1, 0, len(text), 0, 0x20, 8, 1, 1, 0),
                    b"\xe9\x8e\r\n"]
        if len(records) > 0xFFFE:
            raise QuireError("This book is too large for the Kindle format.")

        uid = m.uid or str(uuid.uuid4())
        rows = [(kind, str(value).encode("utf-8")) for kind, value in (
            *((100, a) for a in m.authors or ["Unknown"]), (101, m.publisher), (103, m.description[:6000]), (104, m.identifiers.get("isbn")),
            *((105, t) for t in m.tags[:40]), (106, m.pubdate), (112, f"quire:{uid}"), (113, uid), (501, "EBOK"), (503, m.title or "Untitled"),
            (524, language_tag(m.language) or "en"), (129, f"kindle:embed:{b32(cover + 1, 4)}" if cover is not None else "")) if value]
        start = self.locate(self.book.spine[self.start_page()].href, "")[1]
        numbers = [(204, 201), (205, 1), (206, 2), (207, 33307), (116, start), (131, 0)]
        if cover is not None:
            numbers += [(201, cover), (203, 0), (202, cover + 1)]
        rows += [(kind, struct.pack(">I", value)) for kind, value in numbers]
        body = b"".join(struct.pack(">2I", k, len(v) + 8) + v for k, v in rows)
        exth = pad4(b"EXTH" + struct.pack(">2I", 12 + len(body), len(rows)) + body)
        title = (m.title or "Untitled").encode("utf-8")[:500].decode("utf-8", "ignore").encode("utf-8")
        head = bytearray(248)
        struct.pack_into(">2HI4H", head, 0, 2, 0, len(text), count, RECORD, 0, 0)
        struct.pack_into(">4s5I", head, 16, b"MOBI", 232, 2, 65001, int.from_bytes(hashlib.sha256(uid.encode()).digest()[:4], "big"), 6)
        head[40:80] = b"\xff" * 40
        struct.pack_into(">4I", head, 80, first_other, 248 + len(exth), len(title), language_code(m.language))
        struct.pack_into(">2I", head, 104, 6, pictures_at)
        struct.pack_into(">I", head, 128, 0x50)
        struct.pack_into(">2I", head, 164, NONE, NONE)
        struct.pack_into(">2H5I", head, 192, 1, last, 1, last + 2, 1, last + 1, 1)
        struct.pack_into(">4I", head, 224, NONE, 0, NONE, NONE)
        struct.pack_into(">2I", head, 240, 3, ncx_at)
        self.save(dest, [pad4(bytes(head) + exth + title + b"\0\0") + b"\0" * 8192, *records], title)
        self.progress(0.95)


def write_mobi(source: str | Path, dest: str | Path, meta: Meta, progress=None) -> None:
    """Convert an EPUB file to MOBI, then read the result back to make sure it is intact."""
    from .mobi_read import MobiFile
    with Epub(source) as book:
        if book.drm:
            raise QuireError("This EPUB is locked with DRM, so Quire can't convert it.")
        writer = Mobi6(book, meta, progress)
        writer.write(Path(dest))
    made = MobiFile(dest)
    if made.kf8 is not None or made.raw_text(made.main) != writer.text:
        raise QuireError("The converted book failed its own check, so it was discarded.")
    made.contents()
    if progress:
        progress(1.0)
