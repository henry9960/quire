"""Conversions keep what the layout says: scenes, centring, quotes, lists, pictures and direction."""
import re
import zipfile

from helpers import epub, png
from test_careless import book, words

from quire.convert import _mobi_layout, _paragraphs, convert
from quire.epub import Epub, parse_html
from quire.formats import comic_pages
from quire.meta import Meta
from quire.text import decode_text
from quire.xhtml import clean, serialise


def test_deep_quotes_and_wide_pictures_fit_a_kindle(tmp_path):
    page = ("<html xmlns='http://www.w3.org/1999/xhtml'><head><title>t</title><style>blockquote{margin-left:2em} .w{width:1600px;height:303px}</style></head><body>"
            + "<blockquote>" * 11 + "Deep" + "</blockquote>" * 11 + "<p><img class='w' src='../img/wide.png' alt=''/><img src='../img/pic%20one.jpg' alt=''/></p></body></html>")
    src = epub(tmp_path / "a.epub", chapters=1, extra={"OEBPS/text/ch0.xhtml": page, "OEBPS/img/wide.png": png(size=(501, 95))})
    convert(src, "epub", tmp_path / "a.azw3", "azw3", Meta(title="A"))
    convert(tmp_path / "a.azw3", "azw3", tmp_path / "b.epub", "epub", Meta(title="A"))
    with Epub(tmp_path / "b.epub") as b:
        text = "".join(b.read(i.href).decode() for i in b.spine)
    assert text.count("margin-left:0") == 8  # three levels still step in
    wide, small = re.findall(r"<img[^>]*>", text)
    assert "height:auto" in wide and "height:auto" not in small


def test_old_mobi_sizes_scale():
    tree = clean(parse_html(b'<html><body><p width="100%"><font size="5">T</font><font size="+1">u</font></p><p width="1em"><img src="a.png"/></p></body></html>'))
    _mobi_layout(tree)
    out = serialise(tree, "t").decode()
    assert "font-size: 1.42em" in out and "font-size: 1.13em" in out and "size=" not in out.replace("font-size", "")
    assert "100%" not in out and "text-indent: 0" in out


def test_text_after_empty_tags_survives():
    out = serialise(clean(parse_html(b"<p>super<wbr>cali<b>fragi</b> <embed src=x>after <picture><source srcset=a><img src=b></picture> end")), "t").decode()
    assert "super<wbr/>cali<b>fragi</b> after" in out and out.rstrip().endswith("end</p></body></html>")


def test_html_keeps_its_own_layout(tmp_path):
    page = ('<html lang="ar"><head><style>h2{text-align:center}</style></head><body dir="rtl" class="b"><div align="center" class="book" id="all">'
            '<h2>One</h2><p>first</p><h2>Two</h2><p>second</p></div></body></html>')
    _, titles, out = book(tmp_path, "a.html", page)
    with Epub(out) as b:
        pages = [b.read(i.href).decode() for i in b.spine]
    assert titles == ["One", "Two"] and len(pages) == 2
    for p in pages:
        assert 'dir="rtl"' in p and 'class="book"' in p
        assert p.index("quire.css") < p.index("<style")
    assert sum('id="all"' in p for p in pages) == 1


def test_parts_of_one_wrapper_stay_together(tmp_path):
    page = '<body><p>intro</p><div class="x"><h2>One</h2><p>a</p><p>b</p></div><div class="y"><h2>Two</h2><p>c</p><h2>Three</h2><p>d</p><p>e</p></div><p>end</p></body>'
    text, titles, _ = book(tmp_path, "a.html", page)
    assert re.sub(r"\s+", " ", words(text)) == "intro One a b Two c Three d e end"
    assert text.count('class="y"') == 2 and text.count('class="x"') == 1


def test_chinese_paragraphs_stay_apart():
    lines = ["\u6211" * (60 + n % 40) + "\u3002" for n in range(60)]
    assert len(_paragraphs("\n".join(lines))) == 60
    assert decode_text("\uc548\ub155\ud558\uc138\uc694 \uc624\ub298\uc740 \ub0a0\uc528\uac00 \uc88b\uc2b5\ub2c8\ub2e4. ".encode("cp949") * 20).startswith("\uc548\ub155")
    assert decode_text("\u6211\u4eec\u4eca\u5929\u53bb\u5b66\u6821\u5b66\u4e60\u4e2d\u6587\uff0c\u5929\u6c14\u5f88\u597d\u3002".encode("gb18030") * 20).startswith("\u6211\u4eec")


W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def test_word_layout(tmp_path):
    p = lambda t, pr="": f"<w:p><w:pPr>{pr}</w:pPr><w:r><w:t>{t}</w:t></w:r></w:p>"  # noqa: E731
    many = "".join(p(f"para {n}") for n in range(12))
    doc = (f'<w:document {W}><w:body>{p("Start")}{many}<w:p/>{p("New scene")}{p("* * *", "<w:jc w:val=\"center\"/>")}'
           f'{p("Bullet", "<w:pStyle w:val=\"LB\"/>")}{p("Four", "<w:pStyle w:val=\"LN\"/>")}{p("Five", "<w:pStyle w:val=\"LN\"/>")}'
           '<w:p><w:hyperlink w:anchor="spot"><w:r><w:t>go</w:t></w:r></w:hyperlink></w:p>'
           '<w:tbl><w:tr><w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr><w:p/></w:tc></w:tr></w:tbl>'
           f'<w:p><w:bookmarkStart w:id="1" w:name="spot"/><w:r><w:t>here</w:t></w:r></w:p></w:body></w:document>')
    styles = (f'<w:styles {W}><w:style w:styleId="LB"><w:name w:val="List Bullet"/><w:pPr><w:numPr><w:numId w:val="1"/></w:numPr></w:pPr></w:style>'
              '<w:style w:styleId="LN"><w:name w:val="List Number"/><w:pPr><w:numPr><w:numId w:val="2"/></w:numPr></w:pPr></w:style></w:styles>')
    numbers = (f'<w:numbering {W}><w:abstractNum w:abstractNumId="1"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>'
               '<w:abstractNum w:abstractNumId="2"><w:lvl w:ilvl="0"><w:start w:val="4"/><w:numFmt w:val="decimal"/></w:lvl></w:abstractNum>'
               '<w:num w:numId="1"><w:abstractNumId w:val="1"/></w:num><w:num w:numId="2"><w:abstractNumId w:val="2"/></w:num></w:numbering>')
    src = tmp_path / "a.docx"
    with zipfile.ZipFile(src, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", doc)
        z.writestr("word/styles.xml", styles)
        z.writestr("word/numbering.xml", numbers)
    text, _, _ = book(tmp_path, "a.docx", src.read_bytes())
    assert text.count('class="break"') == 1 and "\x00" not in text
    assert re.search(r'text-align: center[^>]*>\* \* \*', text)
    assert "\u2022 Bullet" in text and "4. Four" in text and "5. Five" in text
    assert 'colspan="2"' in text and re.search(r'href="[^"]*#at-spot"', text) and 'id="at-spot"' in text


def test_comic_volumes_stay_in_order(tmp_path):
    with zipfile.ZipFile(tmp_path / "a.cbz", "w") as z:
        for n in ("Vol 2/p001.jpg", "Vol 2/cover.jpg", "Vol 1/p002.jpg", "Vol 1/p001.jpg", "Vol 1/cover.jpg", "cover.jpg"):
            z.writestr(n, b"")
    with zipfile.ZipFile(tmp_path / "a.cbz") as z:
        assert comic_pages(z) == ["cover.jpg", "Vol 1/cover.jpg", "Vol 1/p001.jpg", "Vol 1/p002.jpg", "Vol 2/cover.jpg", "Vol 2/p001.jpg"]
