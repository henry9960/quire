"""Turn whatever HTML a book contains into predictable, well-formed XHTML."""
from __future__ import annotations

import re

from lxml import etree

from .text import xml_text
from .util import local, namespace

XHTML = "http://www.w3.org/1999/xhtml"
XLINK = "http://www.w3.org/1999/xlink"
XML = "http://www.w3.org/XML/1998/namespace"
SVG = "http://www.w3.org/2000/svg"
FOREIGN = {SVG, "http://www.w3.org/1998/Math/MathML"}
DROP = {"script", "iframe", "embed", "applet", "input", "button", "select", "textarea", "base", "template", "link", "meta", "head"}
UNWRAP = {"noscript", "object", "form", "html", "body"}  # keep what is inside
VOID = {"area", "base", "br", "col", "hr", "img", "input", "link", "meta", "source", "track", "wbr", "param"}
# An HTML parser leaves a drawing that nobody closed when it meets one of these, or the rest of the page would go into it.
LEAVES = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol", "dl", "blockquote", "pre", "hr", "center", "body", "img"}
DEEPEST = 200  # deeper elements are flattened into this level: parsers and readers give up on such books
_NAME = re.compile(r"^[A-Za-z_][\w.\-]*$")
_SCHEME = re.compile(r"[a-z][a-z0-9+.\-]*:", re.I)
# Names an HTML parser lower-cases but SVG needs as they were.
_CAMEL = {n.lower(): n for n in ("viewBox", "preserveAspectRatio", "gradientUnits", "gradientTransform", "patternUnits",
                                 "patternTransform", "clipPathUnits", "textLength", "linearGradient", "radialGradient",
                                 "clipPath", "textPath", "foreignObject")}


def safe_link(value: str, pictures: bool = False) -> bool:
    """Whether a link is relative or of a harmless kind. A book must not start other programs."""
    value = re.sub(r"[\x00-\x20]", "", value[:4000])
    if value.startswith("\\\\"):
        return False
    m = _SCHEME.match(value)
    return not m or m.group(0).lower() in ("http:", "https:", "mailto:", "tel:") or (
        pictures and value[:5].lower() in ("data:", "kindl"))


class _Tree:
    """Builds the new tree. Text is gathered first, since adding to a long string piece by piece is slow."""

    def __init__(self):
        self.at, self.parts = None, []

    def text(self, parent, text):
        if text:
            if parent is not self.at:
                self.flush()
                self.at = parent
            self.parts.append(text)

    def flush(self):
        if self.parts:
            text, last = "".join(self.parts), next(self.at.iterchildren(reversed=True), None)
            if last is None:
                self.at.text = (self.at.text or "") + text
            else:
                last.tail = (last.tail or "") + text
        self.at, self.parts = None, []

    def add(self, parent, tag, **kw):
        self.flush()
        return etree.SubElement(parent, tag, **kw)


def clean(root: etree._Element) -> etree._Element:
    """Return a fresh <html> tree with plain (un-namespaced) HTML tags and safe attributes."""
    html, out = etree.Element("html"), _Tree()
    for key in ("lang", f"{{{XML}}}lang"):
        if root.get(key):
            html.set("lang", root.get(key))
    for key in ("dir", "class", "style"):
        if root.get(key):
            html.set(key, root.get(key))
    head, body = etree.SubElement(html, "head"), etree.SubElement(html, "body")
    src_head = next((e for e in root if local(e).lower() == "head"), None)
    src_body = next((e for e in root if local(e).lower() == "body"), None)
    for el in src_head if src_head is not None else ():
        name = local(el).lower()
        if name in ("title", "style"):
            _copy(el, head, out)
        elif name == "link":
            rel = (el.get("rel") or "").lower().split()
            if "stylesheet" in rel and "alternate" not in rel and safe_link(el.get("href") or ""):
                new = etree.SubElement(head, "link", rel="stylesheet", type="text/css", href=el.get("href") or "")
                if el.get("media"):
                    new.set("media", el.get("media"))
    if src_body is not None:
        _attrs(src_body, body)
        out.text(body, src_body.text)
        for el in src_body:
            _copy(el, body, out)
            out.text(body, el.tail)
        for el in src_body.itersiblings():  # two pages joined into one, or text after </body>
            _copy(el, body, out)
            out.text(body, el.tail)
    elif local(root).lower() != "html":
        _copy(root, body, out)
    else:
        for el in root:
            if local(el).lower() != "head":
                _copy(el, body, out)
    out.flush()
    for el in list(body.iter("table", "ul", "ol")):
        _whole_table(el) if el.tag == "table" else _whole_list(el)
    return html


ROWS = {"tr", "thead", "tbody", "tfoot", "caption", "col", "colgroup"}


def _loose(el) -> bool:
    return bool((el.text or "").strip()) or any((c.tail or "").strip() for c in el)


def _gather(el, belongs, wrap: str) -> None:
    """Put what may not stand directly in el, words included, into elements of the kind that may."""
    children, el_text, box = list(el), el.text, None

    def words(text):
        nonlocal box
        if box is None and not (text or "").strip():
            return
        if box is None:
            box = etree.SubElement(el, wrap)
        last = next(box.iterchildren(reversed=True), None)
        if last is None:
            box.text = (box.text or "") + (text or "")
        else:
            last.tail = (last.tail or "") + (text or "")
    for c in children:
        el.remove(c)
    el.text = None
    words(el_text)
    for c in children:
        tail, c.tail = c.tail, None
        if not isinstance(c.tag, str) or c.tag in belongs:
            box = None
            el.append(c)
        else:
            if box is None:
                box = etree.SubElement(el, wrap)
            box.append(c)
        words(tail)


def _whole_list(el) -> None:
    if _loose(el):  # words between the items
        _gather(el, {"li", *(c.tag for c in el if isinstance(c.tag, str))}, "li")


def _whole_table(table) -> None:
    """A table nobody closed holds the rest of the page. What isn't part of its rows goes behind them."""
    for part in [e for e in table if e.tag in ("thead", "tbody", "tfoot")]:
        if _loose(part) or any(c.tag != "tr" for c in part):
            _gather(part, {"tr"}, "tr")
    for row in [r for r in table if r.tag == "tr"] + [r for p in table if p.tag in ("thead", "tbody", "tfoot") for r in p if r.tag == "tr"]:
        if _loose(row) or any(c.tag not in ("td", "th") for c in row):
            _gather(row, {"td", "th"}, "td")
    if not _loose(table) and all(c.tag in ROWS for c in table):
        return
    _gather(table, ROWS, "div")
    at, tail, now = table, table.tail, table
    table.tail = None
    for c in list(table):
        if c.tag == "div":
            now = None
        elif now is None:  # more rows, behind what stood between them
            now = etree.Element("table", {k: v for k, v in table.attrib.items() if k != "id"})
            at.addnext(now)
            at = now
        if c.tag == "div":
            at.addnext(c)
            at = c
        elif now is not table:
            now.append(c)
    at.tail = tail


def _copy(src, parent, out):
    # An explicit stack: some books nest elements thousands deep.
    made = _open(src, parent, out, False)
    stack = [(src, iter(src) if made is not None else iter(()), made)]
    while stack:
        node, children, made = stack[-1]
        child = next(children, None)
        if child is None:
            stack.pop()
            if stack:
                out.text(stack[-1][2], node.tail)
        elif not isinstance(child.tag, str):
            out.text(made, child.tail)
        else:
            inner = _open(child, made, out, len(stack) > DEEPEST)
            stack.append((child, iter(child) if inner is not None else iter(()), inner))


def _open(node, target, out, deep):
    """Create node's counterpart under target. Returns where its children go, or None to skip them."""
    if not isinstance(node.tag, str):
        return None
    space, plain = namespace(node), local(node)
    name = plain.lower()
    in_svg = target.tag == f"{{{SVG}}}svg" or (target.tag.startswith(f"{{{SVG}}}") and not target.tag.endswith("}foreignObject"))
    if in_svg and not space and name in LEAVES and not any(a.tag == f"{{{SVG}}}foreignObject" for a in target.iterancestors()):
        while target.tag.startswith(f"{{{SVG}}}"):
            target = target.getparent()
        in_svg = False
    if space in FOREIGN or (not space and ":" not in node.tag and (name == "svg" or in_svg)):
        if name == "script" or not _NAME.match(plain):
            return None
        space = space or SVG
        el = out.add(target, f"{{{space}}}{_CAMEL.get(name, plain)}", nsmap={None: space, "xlink": XLINK})
        for k, v in node.attrib.items():
            if k == "xlink:href":  # as an HTML parser leaves it
                k = f"{{{XLINK}}}href"
            attr = k.rpartition("}")[2]
            if attr.lower().startswith("on") or attr == "xmlns" or not _NAME.match(attr):
                continue
            if attr.lower() == "href" and not safe_link(v, name == "image"):
                continue
            el.set(k if k.startswith("{") else _CAMEL.get(k, k), v)
        out.text(el, node.text)
        return el
    if name == "object":
        data = node.get("data") or ""
        if (node.get("type") or "").lower().startswith("image/") or re.search(r"\.(jpe?g|png|gif|svg|webp)$", data, re.I):
            if safe_link(data, True):
                out.add(target, "img", src=data, alt=" ".join("".join(node.itertext()).split())[:300])
            return None
    if name in DROP or (name == "title" and target.tag != "head"):
        return None
    if name in UNWRAP or not _NAME.match(name) or (deep and name not in VOID) or ":" in node.tag.rpartition("}")[2]:
        out.text(target, node.text)
        return target
    el = out.add(target, name)
    _attrs(node, el)
    out.text(el, node.text)
    return el


def _attrs(src, dst):
    for key, value in src.attrib.items():
        name = key
        if key in (f"{{{XML}}}lang", "xml:lang"):
            name = "lang"
        elif key[:1] == "{" or ":" in name:
            continue
        name = name.lower()
        if name.startswith("on") or not _NAME.match(name) or name in ("xmlns", "ping", "srcdoc"):
            continue
        if name in ("href", "src", "poster", "background", "cite", "longdesc") and not safe_link(value, name != "href"):
            continue
        if name == "name" and dst.tag == "a" and "id" not in dst.attrib and "id" not in src.attrib:
            name = "id"
        dst.set(name, value)


def serialise(html: etree._Element, title: str = "", xmlns: bool = True) -> bytes:
    """Serialise a tree from clean() as an XHTML document."""
    if html.find("head/title") is None:
        el = etree.Element("title")
        el.text = xml_text(title) or "Page"
        html.find("head").insert(0, el)
    for el in html.iter():
        if isinstance(el.tag, str) and el.tag not in VOID and "}" not in el.tag and len(el) == 0 and not el.text:
            el.text = ""  # writes <p></p>, never <p/>, which HTML readers misread
    data = etree.tostring(html, encoding="utf-8", with_tail=False)
    if xmlns:
        data = data.replace(b"<html", b'<html xmlns="http://www.w3.org/1999/xhtml"', 1)
        data = b'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n' + data
    return data
