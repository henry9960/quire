"""Files as people really have them: old, careless or damaged."""
import random
import re
import zipfile

import pytest
from helpers import epub, png

from quire import formats
from quire.convert import _paragraphs, convert
from quire.epub import Epub, clean_date, parse_html, write_metadata
from quire.meta import Meta
from quire.mobi_read import MobiFile, in_reading_order
from quire.text import decode_page, decode_text
from quire.util import QuireError, parse_xml, split_authors, text_of
from quire.xhtml import clean


def book(tmp_path, name, data, fmt=None):
    """Convert to EPUB; return (all pages as text, contents titles, the EPUB's path)."""
    src, out = tmp_path / name, tmp_path / (name + ".epub")
    src.write_bytes(data if isinstance(data, bytes) else data.encode())
    fmt = fmt or formats.detect(src)
    convert(src, fmt, out, "epub", formats.read(src, fmt))
    with Epub(out) as b:
        pages = [b.read(i.href).decode() for i in b.spine]
        return "\n".join(pages), [t.title for t in b.toc()], out


def words(page):
    return " ".join(re.sub("<[^>]*>", " ", re.sub("<head.*?</head>", "", page, flags=re.S)).split())


def test_word_html_and_undeclared_prefixes(tmp_path):
    text, _, _ = book(tmp_path, "w.html", "<html><body><p class=MsoNormal>Hello<o:p></o:p> <st1:place>Rome</st1:place></p></body></html>")
    assert "Hello Rome" in words(text)
    root = parse_xml(b'<package><metadata><dc:title>Emma</dc:title></metadata></package>')
    assert text_of(root) == "Emma"


@pytest.mark.parametrize("tag", ["<div>", "<blockquote>", "<p><font size=2>", "<ul><li>"])
def test_unclosed_tags_lose_nothing(tag):
    tree = clean(parse_html(b"<html><body>" + b"".join(f"{tag}w{i} ".encode() for i in range(1000))))
    assert len(re.findall(r"w\d+", " ".join(tree.itertext()))) == 1000


def test_slips_that_swallow_a_page():
    """Newer parsers take all that follows for the title, the script or the value, as a browser would."""
    for slip in ("<title>One", "<title>One</tite>", "<title>One</title", "<title/>", "<script src='a.js'/>", "<style>p {}</style ><title>", "<noframes>",
                 "<!-- c --><title>One</head>"):
        got = " ".join(clean(parse_html(f"<html><head>{slip}</head><body><p>Two</p> three <b>four</b></body></html>".encode())).find("body").itertext())
        assert got.split() == ["Two", "three", "four"], slip
    for page in ("<body><p>One</p>Two</body>three <i>four</i>", "<p>One <p<b>Two</b> three</p> four", "One </3 Two<br/>three</body></html>four", "<p>One&#1; Two&#xFFFF;</p><p id='&#2;'>three four",
                 "<body><svg><blockquote<i>One Two</i></blockquote> three</svg> four</body>"):
        got = "".join(clean(parse_html(page.encode())).find("body").itertext()).replace("3", " ")
        assert [w for w in ("One", "Two", "three", "four") if w not in got] == [], page
    xml = parse_xml(b'<a><b id="x>One</b> Two <c d="e" f=\'g>three</c> <i>four &#1;</i></a>')
    assert [w for w in ("One", "Two", "three", "four") if w not in " ".join(xml.itertext())] == []


def test_pages_joined_together():
    for page in (b"<html><body><p>One</p></body></html><html><head><title>no</title></head><body><p>Two</p></body></html>", b"<html><body><p>One</p></body></html><p>Two</p>"):
        got = " ".join(clean(parse_html(page)).itertext())
        assert "One" in got and "Two" in got and "no" not in got


def test_zip_names_in_other_spellings(tmp_path):
    src = epub(tmp_path / "a.epub")
    out = tmp_path / "b.epub"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out, "w") as b:
        for n in a.namelist():
            data = a.read(n)
            if n.endswith(".opf"):
                data = re.sub(rb'href="text/ch0\.xhtml"', 'href="text\\Глава.xhtml"'.encode(), data)
            name = n.replace("text/ch0.xhtml", "text/Глава.xhtml")
            b.writestr(name.replace("Глава", "XXXXXXXXXX"), data)
    out.write_bytes(out.read_bytes().replace(b"XXXXXXXXXX", "Глава".encode()))  # the bytes, without the UTF-8 mark
    with zipfile.ZipFile(out) as z:
        assert any("ch0" not in n and not n.isascii() for n in z.namelist())
    with Epub(src) as a, Epub(out) as b:
        assert len(b.spine) == len(a.spine)


def test_encodings():
    page = '<html><head><meta charset="%s"></head><body>%s</body></html>'
    assert "“It’s”" in decode_page((page % ("iso-8859-1", "“It’s”")).encode("cp1252"))
    assert "①" in decode_page((page % ("Shift_JIS", "①")).encode("cp932"))
    assert "’" in text_of(parse_html(b"<p>It&#146;s</p>"))
    assert "“Good” é" in decode_page(("<p>" + "“Good” é" * 40).encode() + b"\xff</p>")
    assert decode_text(("“Good”" * 20).encode()[:-1]).startswith("“Good”")
    assert decode_text("Привет, мир. Это книга о море.".encode("cp1251")).startswith("Привет")
    assert decode_text("吾輩は猫である。名前はまだ無い。どこで生れたかとんと見当がつかぬ。".encode("cp932")).startswith("吾輩は猫")
    assert decode_text("Plain words here".encode("utf-16-le")) == "Plain words here"
    assert decode_text("Café déjà vu".encode("cp1252")) == "Café déjà vu"


def test_paragraphs_verse_and_indents():
    prose = "It was the best of times, it was the worst of times, it was the\nage of wisdom, it was the age of foolishness, it was the epoch\nof belief, it was the epoch of incredulity."
    poem = "Shall I compare thee to a summer's day?\nThou art more lovely and more temperate:\nRough winds do shake the darling buds of May,\nAnd summer's lease hath all too short a date:"
    assert [len(p) for p in _paragraphs("\n\n".join([prose] * 4 + [poem]))] == [1, 1, 1, 1, 4]
    assert len(_paragraphs("\n".join("   " + prose for _ in range(6)))) == 6
    assert _paragraphs("One line.\nTwo line.") == [["One line."], ["Two line."]]


def test_chapters_inside_wrappers_and_sentences(tmp_path):
    chapter = '<div class="chapter" id="c{0}"><h2>Chapter {0}.<br>Name {0}</h2><p>text {0}</p></div>'
    text, toc, _ = book(tmp_path, "g.html", "<html><body><div id='all'><h1>Book</h1>" + "".join(chapter.format(i) for i in range(4)) + "<a href='#c3'>x</a><a href='other.html'>y</a></div><p>end</p></body></html>")
    assert toc == ["Book"] + [f"Chapter {i}. Name {i}" for i in range(4)]
    assert "other.html" not in text and re.search(r'href="part\d+\.xhtml#c3"', text) and "end" in words(text)
    _, toc, _ = book(tmp_path, "t.txt", "CONTENTS\n\nCHAPTER I\n\nPart one of her wanted to go.\n\nPart Two: The Sea\n\nHello.")
    assert toc == ["t", "CHAPTER I", "Part Two: The Sea"]


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:mc="mc" xmlns:m="m"'


def test_word_keeps_its_text(tmp_path):
    path = tmp_path / "d.docx"
    p = lambda inner, props="": f"<w:p><w:pPr>{props}</w:pPr>{inner}</w:p>"  # noqa: E731
    r = lambda t, props="": f"<w:r><w:rPr>{props}</w:rPr><w:t>{t}</w:t></w:r>"  # noqa: E731
    body = (p(r("First"), '<w:pStyle w:val="My"/>') + p(r("x") + r("2", '<w:vertAlign w:val="superscript"/>') + '<w:r><w:footnoteReference w:id="2"/></w:r>')
            + p("<w:r><w:t>co</w:t><w:noBreakHyphen/><w:t>operate</w:t></w:r><w:moveTo>" + r("moved") + "</w:moveTo><w:del>" + r("gone") + "</w:del><w:fldSimple>" + r("field") + "</w:fldSimple>")
            + p('<w:r><mc:AlternateContent><mc:Choice><w:drawing><w:txbxContent>' + p(r("boxed")) + "</w:txbxContent></w:drawing></mc:Choice><mc:Fallback><w:pict><w:txbxContent>" + p(r("boxed")) + "</w:txbxContent></w:pict></mc:Fallback></mc:AlternateContent></w:r>")
            + p(r("Second"), '<w:pStyle w:val="My"/>') + "".join(p(r(f"item{i}"), '<w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr>') for i in range(3))
            + "<w:customXml>" + p(r("custom")) + "</w:customXml><w:tbl><w:tr><w:tc>" + p(r("cell")) + "</w:tc></w:tr></w:tbl>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", f"<w:document {W}><w:body>{body}</w:body></w:document>")
        z.writestr("word/footnotes.xml", f'<w:footnotes {W}><w:footnote w:id="2">{p(r("the note"))}</w:footnote></w:footnotes>')
        z.writestr("word/styles.xml", f'<w:styles {W}><w:style w:styleId="H1"><w:name w:val="heading 1"/></w:style><w:style w:styleId="My"><w:name w:val="Mine"/><w:basedOn w:val="H1"/></w:style></w:styles>')
        z.writestr("word/numbering.xml", f'<w:numbering {W}><w:abstractNum w:abstractNumId="7"><w:lvl w:ilvl="0"><w:numFmt w:val="lowerRoman"/></w:lvl></w:abstractNum><w:num w:numId="1"><w:abstractNumId w:val="7"/></w:num></w:numbering>')
    text, toc, _ = book(tmp_path, "d.docx", path.read_bytes())
    flat = words(text)
    assert toc == ["First", "Second", "Notes"] and "<sup>2</sup>" in text and "co\u2011operatemovedfield" in flat and "gone" not in flat
    assert flat.count("boxed") == 1 and "iii. item2" in flat and "custom" in flat and "cell" in flat and "the note" in flat


def test_fb2_notes_share_a_page(tmp_path):
    notes = "".join(f'<section id="n{i}"><title><p>{i}</p></title><p>note {i}</p></section>' for i in range(50))
    text, toc, _ = book(tmp_path, "a.fb2", '<FictionBook><description><title-info><book-title>F</book-title></title-info></description><body><section><title><p>One</p><p>Sub</p></title>'
                        f'<p>hi<a href="#n49">*</a></p></section></body><body name="notes">{notes}</body></FictionBook>')
    assert toc == ["One Sub", "Notes"] and "note 49" in text


def test_kindle_contents_are_nested_by_their_links():
    rows = [("a", {4: [0], 22: [2], 23: [3]}), ("b", {4: [0], 22: [4], 23: [4]}), ("a1", {4: [1], 21: [0]}), ("a2", {4: [1], 21: [0]}), ("b1", {4: [1], 21: [1]})]
    order = [(d, next(n for n, t2 in rows if t2 is t)) for d, t in in_reading_order(rows)]
    assert order == [(0, "a"), (1, "a1"), (1, "a2"), (0, "b"), (1, "b1")]


def test_covers_are_replaced_where_they_are(tmp_path):
    src = epub(tmp_path / "a.epub")
    write_metadata(src, tmp_path / "b.epub", Meta(title="T", cover=png("green", (400, 600), "JPEG")))
    with Epub(src) as a, Epub(tmp_path / "b.epub") as b:
        assert a.cover_item().href == b.cover_item().href and a.read(a.cover_item().href) != b.read(b.cover_item().href)


def test_small_things():
    assert clean_date("16 October 1847") == "1847-10-16" and clean_date("10/16/1847") == "1847" and clean_date("20050301") == "2005-03-01"
    assert clean_date("2005") == "2005" and clean_date("2005-3-1") == "2005-03-01" and clean_date("c. 1850s?") in ("", "1850")
    assert split_authors("O'Reilly Media, Inc.") == ["O'Reilly Media Inc."]
    m = formats.guess_from_name("Old Story - Jane Doe", title_first=True)
    assert (m.title, m.authors) == ("Old Story", ["Jane Doe"])


def test_damaged_files_are_reported_in_words(tmp_path):
    """Whatever is wrong with a file, the answer is a sentence and not a crash."""
    rnd = random.Random(5)
    src = epub(tmp_path / "s.epub")
    convert(src, "epub", tmp_path / "s.azw3", "azw3", Meta(title="T", authors=["A"]))
    with zipfile.ZipFile(tmp_path / "s.cbz", "w") as z:
        z.writestr("1.png", png())
    for n in range(240):
        kind = ("azw3", "epub", "cbz")[n % 3]
        data = bytearray((tmp_path / f"s.{kind}").read_bytes())
        for _ in range(rnd.choice((1, 4, 30))):
            data[rnd.randrange(min(len(data), rnd.choice((400, 6000, 10 ** 9))))] = rnd.randrange(256)
        bad = tmp_path / f"bad.{kind}"
        bad.write_bytes(data[:rnd.randrange(len(data))] if n % 5 == 0 else data)
        try:
            fmt = formats.detect(bad)
            convert(bad, fmt, tmp_path / "out.epub", "epub", formats.read(bad, fmt))
            if fmt == "azw3":
                MobiFile(bad).contents()
        except QuireError:
            pass


def test_old_kindle_layout_becomes_styles():
    from quire.convert import _mobi_layout
    tree = clean(parse_html(b'<p height="14em" width="0pt" align="center">May</p><p height="0pt" width="1em" align="left">x</p><p width="-14pt">y</p><p width="junk;x">z</p>'))
    _mobi_layout(tree)
    assert [p.get("style") for p in tree.iter("p")] == ["margin-top: 14em; text-indent: 0pt; text-align: center", "margin-top: 0pt; text-indent: 1em; text-align: left",
                                                         "text-indent: -14pt; margin-left: 14pt", None]


@pytest.mark.parametrize("name, title, authors", [
    ("Mending Nets - A Life at Sea (Ada Quill, tom pell) (z-library.sk, 1lib.sk, z-lib.sk)", "Mending Nets - A Life at Sea", ["Ada Quill", "Tom Pell"]),
    ("Mending Nets (Ada Quill etc.) (books.example.org)", "Mending Nets", ["Ada Quill"]),
    ("Mending Nets (Z-Library)", "Mending Nets", []),
    ("Mending Nets (Revised Edition)", "Mending Nets (Revised Edition)", []),
    ("Mending Nets (2nd ed.)", "Mending Nets (2nd ed.)", []),
])
def test_names_that_download_sites_give(name, title, authors):
    m = formats.guess_from_name(name)
    assert (m.title, m.authors) == (title, authors)
