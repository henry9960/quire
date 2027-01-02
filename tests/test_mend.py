"""Damaged and careless books are put back together, and nothing that can be read is lost."""
import io
import re
import zipfile

import pytest
from helpers import epub, png
from lxml import etree
from PIL import Image

from quire import formats, mend
from quire.convert import convert
from quire.epub import Epub, parse_html
from quire.library import Library
from quire.meta import Meta
from quire.mobi_read import MobiFile, misplaced
from quire.util import QuireError, text_of
from quire.xhtml import clean

META = Meta(title="T", authors=["A"], uid="11111111-2222-3333-4444-555555555555")


def words(pages):
    return re.findall(r"\w+", " ".join(text_of(clean(parse_html(p)).find("body")) for p in pages))


def told(path):
    with Epub(path) as b:
        return words(b.read(i.href) for i in b.spine)


def again(path, change):
    """Write the zip file anew. change(name, data) gives the new contents, or None to leave it out."""
    with zipfile.ZipFile(path) as z:
        files = {n: change(n, z.read(n)) for n in z.namelist()}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in files.items():
            if data is not None:
                z.writestr(name, data)
    return path


def opf(path, pattern, new):
    return again(path, lambda n, d: re.sub(pattern, new, d, flags=re.S) if n.endswith(".opf") else d)


def hurt(path, name):
    """Spoil a few bytes in the middle of one entry."""
    with zipfile.ZipFile(path) as z:
        info = z.getinfo(name)
    data = bytearray(path.read_bytes())
    at = info.header_offset + 30 + len(name.encode()) + info.compress_size // 2
    for i in range(at, at + min(12, info.compress_size // 2)):
        data[i] ^= 0x5A
    path.write_bytes(data)
    return path


def everywhere(path, tmp_path):
    """The words that arrive in each format."""
    out = {}
    for fmt in ("azw3", "mobi", "epub"):
        convert(path, "epub", tmp_path / f"o.{fmt}", fmt, META)
        if fmt == "epub":
            out[fmt] = told(tmp_path / "o.epub")
        else:
            book = MobiFile(tmp_path / f"o.{fmt}")
            assert not misplaced(book)
            out[fmt] = words(p for _, p in book.contents().pages)
    return out


@pytest.mark.parametrize("change", [
    (rb"<spine>.*</spine>", b""), (rb"<spine>.*</spine>", b"<spine/>"), (rb'idref="', b'idref="x'), (rb"<manifest>.*</manifest>", b""),
    (rb"^.*$", b"junk"), (rb"<spine>.*$", b""), (rb"<itemref.*$", b""), (rb"2007/opf", b"2007/o f"), (rb"^.*$", None)],
    ids=["no spine", "empty spine", "wrong ids", "no manifest", "junk", "cut", "cut in the spine", "garbled name", "gone"])
def test_a_broken_package_file_is_made_again(tmp_path, change):
    src = epub(tmp_path / "a.epub", chapters=12, paragraphs=4)  # 12, so that chapter 10 must not come before chapter 2
    want = told(src)
    if change[1] is None:
        again(src, lambda n, d: None if n.endswith(".opf") else d)
    else:
        opf(src, *change)
    assert formats.detect(src) == "epub"
    assert set(map(tuple, everywhere(src, tmp_path).values())) == {tuple(want)}
    with zipfile.ZipFile(tmp_path / "o.epub") as z:  # and what is made from it is whole
        where = re.search(rb'full-path="([^"]+)"', z.read("META-INF/container.xml"))[1].decode()
        root = etree.fromstring(z.read(where))
    assert len(list(root.iter("{*}itemref"))) == 12 and len(list(root.iter("{*}spine"))) == 1


def test_a_download_that_was_cut_short(tmp_path):
    src = epub(tmp_path / "a.epub", chapters=6, paragraphs=40)
    want, data = told(src), src.read_bytes()
    src.write_bytes(data[:-30])  # only the list at the end of the file is hurt
    assert formats.detect(src) == "epub" and told(src) == want
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        end = z.getinfo("OEBPS/text/ch4.xhtml")
    src.write_bytes(data[:end.header_offset + end.compress_size // 2])
    for got in everywhere(src, tmp_path).values():
        assert len(want) * .6 < len(got) < len(want) and got[:1500] == want[:1500]
    lib = Library(tmp_path / "lib")
    assert "cut short" in lib.add_file(src)["message"]
    lib.close()
    src.write_bytes(data[:200])
    with pytest.raises(QuireError):
        formats.detect(src)


@pytest.mark.parametrize("name", ["OEBPS/css/main.css", "OEBPS/img/pic one.jpg", "OEBPS/img/cover.png", "OEBPS/nav.xhtml"])
def test_one_bad_file_doesnt_cost_the_book(tmp_path, name):
    src = epub(tmp_path / "a.epub", chapters=3, paragraphs=40)
    want = told(src)
    assert set(map(tuple, everywhere(hurt(src, name), tmp_path).values())) == {tuple(want)}
    assert not formats.read(src).problem  # nobody would notice


def test_a_bad_chapter_keeps_what_can_be_read_and_says_so(tmp_path):
    src = epub(tmp_path / "a.epub", chapters=3, paragraphs=40)
    want = told(src)
    hurt(src, "OEBPS/text/ch1.xhtml")
    for got in everywhere(src, tmp_path).values():
        assert len(want) * .66 < len(got) < len(want) and got[:800] == want[:800]  # both chapters beside it, and its start
    assert "1 chapter may lack some of the text" in formats.read(src).problem


def test_zip_entries_without_their_list(tmp_path):
    out = io.BytesIO()
    out.seekable = lambda: False  # sizes are then written behind each entry
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("a.xhtml", "<p>PK\3\4 and words " * 500, zipfile.ZIP_DEFLATED)
        z.writestr("dir/é.xhtml", "stored", zipfile.ZIP_STORED)
        z.writestr("b.xhtml", "last", zipfile.ZIP_DEFLATED)
    found = {n: (len(d), whole) for n, d, whole in mend.entries(out.getvalue()[:out.getvalue().rindex(b"PK\1\2")])}
    assert found["a.xhtml"] == (len("<p>PK\3\4 and words " * 500), True) and found["b.xhtml"][0] == 4 and "dir/é.xhtml" in found


def page(tmp_path, body, head="", **extra):
    html = f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title>{head}</head><body>{body}</body></html>'
    return epub(tmp_path / "p.epub", chapters=1, paragraphs=1, extra={"OEBPS/text/ch0.xhtml": html, **extra})


MANY = "".join(f"<p>Words number {i} in a line.</p>" for i in range(300))


@pytest.mark.parametrize("body", [
    f"<p>before<table><tr><td>cell</td></tr>{MANY}", f"<table>{MANY}</table>", f"<table><tbody><p>a</p><tr><p>b</p><td>c</td></tr>{MANY}</tbody></table>",
    f"<table>loose<tr>odd<td>cell</td></tr>words<tr><td>d</td></tr></table>{MANY}", f"<ul>loose<li>a</li>words<li>b</li></ul>{MANY}",
    f"<p>a</p><style>p {{ margin: 0 }}{MANY}", f"<p>a<svg>{MANY}", f"<p>a</p><script>x{MANY}",
], ids=["unclosed table", "no rows", "stray paragraphs", "words in a table", "words in a list", "unclosed style", "unclosed drawing", "unclosed script"])
def test_slips_that_used_to_swallow_text(tmp_path, body):
    got = everywhere(page(tmp_path, body), tmp_path)
    for fmt, found in got.items():
        for i in (1, 150, 299):
            assert f"Words number {i} in a line" in " ".join(found), (fmt, i)
    for word in re.findall(r"loose|odd|cell|words", body.replace(MANY, "")):
        assert all(word in found for found in got.values())


def test_a_table_that_only_holds_the_page_is_taken_apart(tmp_path):
    convert(page(tmp_path, f"<table><tr><td>{MANY}</td></tr></table><table><tr><td>a</td><td>b</td></tr></table>"), "epub", tmp_path / "o.azw3", "azw3", META)
    book = MobiFile(tmp_path / "o.azw3")
    assert book.raw_text(book.kf8).count(b"<table") == 1


def picture(kind="JPEG", mode="RGB", size=(900, 900), **more):
    out = io.BytesIO()
    Image.new(mode, size).save(out, kind, **more)
    return out.getvalue()


@pytest.mark.parametrize("data, shown", [
    (b"", 0), (b"junk", 0), (b"\xff\xd8\xff\xe0junk", 0), (picture()[:900], 1), (picture("PNG")[:200], 1), (picture("WEBP"), 1), (picture(mode="CMYK"), 1),
    (picture("PNG", size=(7000, 7000)), 1), (picture("GIF", "P", save_all=True, append_images=[Image.new("P", (900, 900), 3)]), 1), (picture(size=(300, 300)), 1)],
    ids=["empty", "junk", "only a start", "cut", "cut png", "webp", "cmyk", "huge", "moving", "fine"])
def test_only_pictures_that_open_reach_the_kindle(tmp_path, data, shown):
    src = page(tmp_path, '<p id="a"><img id="i" src="../img/x.jpg"/>word</p><a href="#i">to it</a>', **{"OEBPS/img/x.jpg": data})
    for fmt in ("azw3", "mobi"):
        convert(src, "epub", tmp_path / f"o.{fmt}", fmt, META)
        book = MobiFile(tmp_path / f"o.{fmt}")
        text = book.raw_text(book.main)
        assert text.count(b"<img") == shown
        for _, _, d in book.resources().values():
            im = Image.open(io.BytesIO(d))
            im.load()
            assert im.mode != "CMYK" and im.width * im.height <= 8_000_000 and getattr(im, "n_frames", 1) == 1


def test_styles_and_fonts_that_are_junk_stay_out(tmp_path):
    src = page(tmp_path, MANY, '<link rel="stylesheet" href="../css/a.css"/>', **{
        "OEBPS/css/a.css": b"@font-face { font-family: x; src: url(f.ttf) } p { margin: 0 } } \x01 .a { color: red; b { content: '}' }",
        "OEBPS/css/f.ttf": b"\0\1\0\0junk"})
    convert(src, "epub", tmp_path / "o.azw3", "azw3", META)
    book = MobiFile(tmp_path / "o.azw3")
    css = book.raw_text(book.kf8).partition(b"</html>")[2].rpartition(b"</p>")[2].replace(b"'}'", b"")
    assert css.count(b"{") == css.count(b"}") == 3 and b"\x01" not in css and b"font-face" not in css


def test_a_book_without_contents_gets_its_headings(tmp_path):
    src = opf(epub(tmp_path / "a.epub", chapters=4, paragraphs=2), rb'<item id="nav".*?/>', b"")
    with Epub(src) as b:
        assert [(e.title, e.href) for e in b.toc()] == [(f"Chapter {i}", f"OEBPS/text/ch{i}.xhtml") for i in range(4)]


# -- what goes to Amazon -----------------------------------------------------------------
def test_a_sound_book_goes_to_amazon_as_it_is(tmp_path):
    src = again(epub(tmp_path / "a.epub"), lambda n, d: d if not n.endswith(".xhtml") else
                b'<?xml version="1.0" encoding="utf-8"?>\n' + re.sub(rb"^<\?xml[^>]*\?>", b"", d))
    assert not mend.for_amazon(src, tmp_path / "b.epub") and not (tmp_path / "b.epub").exists()


def test_what_amazon_stumbles_over_is_put_right(tmp_path):
    ncx = ('<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/"><navMap><navPoint id="a"><navLabel><text>One</text></navLabel>'
           '<content src="text/ch0.xhtml#b"/></navPoint></navMap></ncx>')
    src = epub(tmp_path / "a.epub", chapters=3, paragraphs=3, extra={
        "OEBPS/text/ch0.xhtml": '<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body id="b"><p>One é<img alt="x"/>'
                                '<img src="none.jpg"/><img src="../img/bad.jpg"/><img src="../IMG/cover.png"/></p></body></html>',
        "OEBPS/text/ch1.xhtml": "<html><body><p>Two &nbsp; AT&T<br>unclosed", "OEBPS/toc.ncx": ncx,
        "OEBPS/img/bad.jpg": b"junk", "OEBPS/img/new.webp": picture("WEBP")})
    opf(src, rb"</manifest><spine>", b'<item id="n" href="toc.ncx" media-type="application/x-dtbncx+xml"/><item id="g" href="gone.css" media-type="text/css"/>'
        b'<item id="w" href="img/new.webp" media-type="image/webp"/><item id="j" href="img/bad.jpg" media-type="image/jpeg"/>'
        b'<item id="ch2" href="text/ch2.xhtml" media-type="application/xhtml+xml"/></manifest><spine toc="n"><itemref idref="g"/>')
    opf(src, rb"en-GB", b"UND")
    want = told(src)
    assert mend.for_amazon(src, tmp_path / "b.epub")
    assert told(tmp_path / "b.epub") == want
    with zipfile.ZipFile(tmp_path / "b.epub") as z:
        names, root = z.namelist(), etree.fromstring(z.read("OEBPS/content.opf"))
        items = {i.get("id"): i for i in root.iter("{*}item")}
        assert names[0] == "mimetype" and len(items) == len(list(root.iter("{*}item")))
        assert all("OEBPS/" + i.get("href").replace("%20", " ") in names for i in items.values())
        assert all(r.get("idref") in items for r in root.iter("{*}itemref")) and next(root.iter("{*}language")).text == "en"
        assert items["w"].get("media-type") == "image/jpeg" and z.read("OEBPS/img/new.webp")[:3] == b"\xff\xd8\xff"
        for i in range(3):
            data = z.read(f"OEBPS/text/ch{i}.xhtml")
            assert re.match(rb"<\?xml[^>]*encoding=", data)
            for img in etree.fromstring(data).iter("{*}img"):
                assert img.get("src") in ("../img/pic%20one.jpg", "../img/cover.png")
        assert b'src="text/ch0.xhtml"' in z.read("OEBPS/toc.ncx")


def test_hidden_fonts_dont_make_a_book_look_locked(tmp_path):
    src = epub(tmp_path / "a.epub", extra={"OEBPS/f.ttf": b"xx", "META-INF/encryption.xml": '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
        '<EncryptedData><EncryptionMethod Algorithm="http://www.idpf.org/2008/embedding"/><CipherData><CipherReference URI="OEBPS/f.ttf"/></CipherData>'
        '</EncryptedData></encryption>'})
    assert mend.for_amazon(src, tmp_path / "b.epub")
    with zipfile.ZipFile(tmp_path / "b.epub") as z:
        assert not {"META-INF/encryption.xml", "OEBPS/f.ttf"} & set(z.namelist())
