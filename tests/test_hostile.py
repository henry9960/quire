"""Files made to break or misuse Quire."""
import contextlib
import io
import struct
import time
import zipfile

import pytest
from helpers import epub

from quire.convert import convert
from quire.epub import Epub, parse_html
from quire.images import to_jpeg
from quire.kf8 import language_code
from quire.meta import Meta
from quire.mobi_read import BadMobi, HuffCdic, MobiFile
from quire.util import QuireError, beside, local, namespace, parse_xml, split_authors, text_of
from quire.xhtml import clean, safe_link, serialise


def quick(work, limit=3.0):
    began = time.perf_counter()
    out = work()
    assert time.perf_counter() - began < limit
    return out


def words(html):
    return "".join(clean(parse_html(html)).find("body").itertext())


def test_slow_patterns_are_quick():
    quick(lambda: parse_html(b"<!DOCTYPE " * 20000 + b"<p>x"))
    quick(lambda: parse_html(b"<!DOCTYPE[" * 20000 + b"<p>x"))
    quick(lambda: split_authors("a" + "\t" * 40000 + "b"))
    assert len(quick(lambda: words(b"<body>" + b"a<!-- -->" * 200000))) == 200000
    assert len(quick(lambda: words(b"<body>" + b"a<form></form>" * 100000))) == 100000
    quick(lambda: words(b"<body><p>" + b"line<br/>" * 60000))


def test_too_much_markup_is_refused():
    for make in (lambda: parse_html(b"<b/>" * 1_100_000), lambda: epub_with_opf(b"<a/>" * 1_100_000)):
        with pytest.raises(QuireError):
            quick(make)


def epub_with_opf(junk):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("x.opf", b"<package><metadata>" + junk + b"</metadata></package>")
    return Epub(b.getvalue())


def test_doctype_with_entities_is_dropped():
    page = b'<!DOCTYPE html [<!ENTITY x "boom">]><html xmlns="http://www.w3.org/1999/xhtml"><body><p>a&nbsp;b</p></body></html>'
    assert words(page) == "a\u00a0b"


def test_deep_nesting_keeps_every_word():
    for tag in ("span", "div", "b"):
        page = b"<html><body>" + b"".join(b"<%s>w%d " % (tag.encode(), i) for i in range(3000)) + b"</body></html>"
        assert len(words(page).split()) == 3000
    page = b"<html><body><p>first </p><svg><path/></svg>" + b"<i>x " * 3000 + b"</i></p><img src='a.png'>last </body></html><p>after</p>"
    assert len(words(page).split()) == 3003 and next(clean(parse_html(page)).iter("img")).get("src") == "a.png"
    root = parse_xml(b"<!DOCTYPE a><a xmlns='u' xmlns:l='v' l:k='&nbsp;'>" + b"<b>x " * 3000 + b"</b>" * 3000 + b"</a>")
    assert (local(root), namespace(root), root.get("{v}k")) == ("a", "u", "\u00a0") and len(text_of(root).split()) == 3000


def test_unclosed_tags_are_quick():
    for bit in (b"<title>", b"<iframe>", b"<script>", b"<style></i>", b"<p id='x>", b"<a b=\"", b"</<", b"&#x1"):
        quick(lambda: parse_html(b"<body>" + bit * 100000))  # noqa: B023
    with contextlib.suppress(QuireError):  # nested too deeply for some parsers
        quick(lambda: parse_xml(b"<a><b" + b" " * 100000 + b"/>" + b"<c d='" * 100000))


def test_word_bomb_in_a_kindle_file():
    huff = b"HUFF" + struct.pack(">3I", 24, 24, 24 + 1024) + b"\0" * 8
    huff += struct.pack(">I", 0x188) * 256 + b"\0" * 256  # unused detail: the words below are set directly
    try:
        h = HuffCdic([huff])
    except struct.error:
        pytest.fail("table")
    h.fast = [(1, 0x80, (1 << 32) - 1)] * 256
    h.words = [(b"x" * 60000, 1), (b"x" * 60000, 1)]
    with pytest.raises(BadMobi):
        h.unpack(b"\0" * 1000)


def test_pictures(tmp_path):
    from PIL import Image
    big = io.BytesIO()
    Image.new("L", (9000, 9000)).save(big, "PNG")
    assert to_jpeg(big.getvalue()) is None
    assert to_jpeg(b"%!PS-Adobe-3.0 EPSF-3.0\n%%BoundingBox: 0 0 9 9\n") is None
    photo = io.BytesIO()
    Image.new("RGB", (9000, 9000), "red").save(photo, "JPEG")
    assert to_jpeg(photo.getvalue(), (300, 300))


def test_paths_that_leave_the_folder(tmp_path):
    for bad in ("\\\\evil\\share\\x.png", "//evil/x", "/etc", "C:x", "a/../../b", "..\\b", ""):
        assert beside(tmp_path, bad) is None
    assert beside(tmp_path, "a/b c.png") == tmp_path / "a" / "b c.png"


def test_html_never_looks_at_network_paths(tmp_path, monkeypatch):
    from pathlib import Path
    seen, real = [], Path.resolve
    monkeypatch.setattr(Path, "resolve", lambda self, *a: seen.append(str(self)) or real(self, *a))
    f = tmp_path / "p.html"
    f.write_text('<p>hi<img src="%5C%5Cevil%5Cshare%5Cx.png"><img src="file://evil/x.png"></p>')
    convert(f, "html", tmp_path / "o.epub", "epub", Meta(title="x"))
    assert not [s for s in seen if "evil" in s]


def test_links_that_could_start_programs():
    for bad in ("javascript:x", " java\nscript:x", "search-ms:query", "ms-settings:", "file:///c:/x", "\\\\evil\\x", "data:text/html,x"):
        assert not safe_link(bad)
        assert not bad.strip() or b"evil" not in serialise(clean(parse_html(b'<p><a href="%s">x</a></p>' % bad.encode())))
    for good in ("ch2.xhtml#a", "#x", "https://a.b/c", "mailto:a@b.c", "a%3Ab.html"):
        assert safe_link(good)
    page = serialise(clean(parse_html(
        b'<html><head><link rel="preconnect" href="https://evil.example"/><link rel="stylesheet" href="a.css"/></head>'
        b'<body><link rel="preconnect" href="https://evil.example"/><svg xmlns="http://www.w3.org/2000/svg"><a href="ms-x:evil"><text>t</text></a></svg></body></html>')))
    assert b"evil" not in page and b"a.css" in page


# -- the AZW3 writer ---------------------------------------------------------------

def through_kindle(tmp_path, body, head=b"", attrs=b"", extra=None, language="en"):
    page = b'<html xmlns="http://www.w3.org/1999/xhtml"' + attrs + b"><head>" + head + b"</head><body>" + body + b"</body></html>"
    src = epub(tmp_path / "s.epub", extra={"OEBPS/text/ch0.xhtml": page, **(extra or {})})
    convert(src, "epub", tmp_path / "s.azw3", "azw3", Meta(title="T", authors=["A"], language=language))
    f = MobiFile(tmp_path / "s.azw3")
    return f, f.raw_text(f.kf8)


def test_drawn_pictures_and_svg_covers_survive(tmp_path):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 6 9">'
    f, raw = through_kindle(tmp_path, svg + b'<image xlink:href="../img/cover.png"/></svg><p>x</p>' + svg + b'<rect width="5" height="5"/></svg>')
    page = f.contents().pages[0][1]
    assert page.count(b"<img") == page.count(b" src=") == 2
    # The same in a page that isn't well-formed, where the parser knows nothing of SVG.
    f, raw = through_kindle(tmp_path, b'<p>AT&T<br></p><svg viewBox="0 0 6 9"><image xlink:href="../img/cover.png"/></svg>')
    assert b"kindle:embed:" in raw and b"AT&amp;T" in raw


def test_links_reach_large_sections(tmp_path):
    part = lambda i, n: b'<section id="%s"><h2>H%s</h2>' % (i, i) + b"<p>words words words words</p>" * n + b"</section>"  # noqa: E731
    f, raw = through_kindle(tmp_path, b'<p><a href="#b">go</a></p>' + part(b"a", 120) + part(b"b", 900))
    pages = f.contents().pages
    assert b'href="' in pages[0][1]
    target = pages[0][1].split(b'href="')[1].split(b'"')[0].split(b"#")[1]
    after = pages[0][1].split(b'id="' + target + b'"')[1]
    assert after.index(b"Hb") < 200


def test_direction_media_titles_and_inline_pictures(tmp_path):
    import base64

    from helpers import png
    data = b"data:image/png;base64," + base64.b64encode(png("green", (20, 20)))
    f, raw = through_kindle(
        tmp_path, b'<p id="i" class="x">hi</p><p><a id="i2" name="old">y</a><a href="#old">to old</a></p><img src="' + data + b'"/><object data="../img/cover.png" type="image/png">alt</object>',
        head=b'<title></title><link rel="stylesheet" media="print" href="../css/p.css"/><style media="print">p{display:none}</style>'
             b'<style>@import "../css/p.css" print; .x{background:url("../img/pic one.jpg")} .y{background:URL(../img/pic\\ one.jpg)}</style>',
        attrs=b' dir="rtl" class="dark"', extra={"OEBPS/css/p.css": "p{display:none}"}, language="eng")
    assert b'dir="rtl"' in raw and b'class="dark"' in raw and b"display:none" not in raw and b"<title/>" not in raw
    assert raw.count(b"kindle:embed:") >= 4 and b"alt" in raw
    assert f.main.locale == language_code("en") == 9 and f.main.text(524) == ["en"]
    assert f.main.rec[128:132] == b"\0\0\0\x50"


def test_deep_pages_convert(tmp_path):
    _, raw = through_kindle(tmp_path, b"".join(b"<div>w%d " % i for i in range(400)) + b"</div>" * 400)
    assert all(b"w%d " % i in raw for i in range(400))
