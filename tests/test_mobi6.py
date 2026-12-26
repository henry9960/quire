"""MOBI, the format for Kindles from 2024 on."""
import html
import re
import subprocess
import sys
import zipfile

import pytest
from bench import Bench, story
from helpers import epub, png

from quire import convert, kf8, mobi6
from quire.devices.storage import StorageDevice
from quire.epub import Epub, parse_html
from quire.mobi_read import MobiFile, as_document
from quire.util import QuireError, text_of
from quire.xhtml import clean


def text(path):
    f = MobiFile(path)
    return f.raw_text(f.main).decode("utf-8")


def words(markup):
    return "".join(html.unescape(re.sub(r"<[^>]*>", "", markup)).split())


def page(tmp_path, body, css="", more=None):
    """What a page of an EPUB becomes."""
    src = story(tmp_path / "s.epub", [("One", ["<p>First.</p>"])])
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/ch0.xhtml"] = (f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title><style>{css}</style></head>'
                                f"<body>{body}</body></html>").encode()
    files |= more or {}
    with zipfile.ZipFile(src, "w") as z:
        for n, data in files.items():
            z.writestr(n, data)
    with Epub(src) as b:
        meta = b.metadata()
    mobi6.write_mobi(src, tmp_path / "s.mobi", meta)
    return text(tmp_path / "s.mobi").split("<body>", 1)[1].removesuffix("</body></html>")


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    d = tmp_path_factory.mktemp("mobi6")
    src = epub(d / "a.epub", chapters=6, paragraphs=150)
    with Epub(src) as b:
        meta = b.metadata()
    meta.uid = "11111111-2222-3333-4444-555555555555"
    mobi6.write_mobi(src, d / "a.mobi", meta)
    return src, d / "a.mobi"


def test_details_survive(pair):
    f = MobiFile(pair[1])
    m = f.metadata()
    assert f.kf8 is None and not m.drm
    assert (m.title, m.authors, m.pubdate, m.language) == ("The Test Book", ["Zoë Ünïcode"], "1847-10-16", "en-GB")
    assert m.cover and m.identifiers["isbn"] == "9780141441146"
    marked = as_document(pair[1].read_bytes())
    assert len(marked) == pair[1].stat().st_size and marked != pair[1].read_bytes()


def test_words_links_and_contents_survive(pair):
    raw = text(pair[1])
    with Epub(pair[0]) as b:
        want = "".join(text_of(clean(parse_html(b.read(i.href))).find("body")) for i in b.spine)
    assert words(raw.split("<body>", 1)[1]) == "".join(want.split())
    data = raw.encode()
    places = [int(n) for n in re.findall(rb"filepos=(\d{10})", data)]
    assert len(places) > 6 and all(data[p:p + 1] == b"<" for p in places)
    jump = re.search(rb"filepos=(\d+)>jump", data)
    with Epub(pair[0]) as b:
        target = re.search(rb'href="([^"#]+)#([^"]+)"[^>]*>jump', b.read(b.spine[0].href))
        after = b.read(b.real_name("OEBPS/" + target[1].decode()) or b.spine[1].href).split(b'id="%s"' % target[2], 1)[1]
    assert words(data[int(jump[1]):].decode())[:30] == words("<" + after.decode())[:30]
    assert [t for _, t, _, _ in MobiFile(pair[1]).contents().toc][:3] == ["Chapter 0", "Section 0.1", "Chapter 1"]


def test_independent_unpacker_agrees(pair):
    """KindleUnpack (the 'mobi' package) shares no code with Quire."""
    code = "import sys,mobi,pathlib;d,f=mobi.extract(sys.argv[1]);print('FILE',f)"
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(pair[1])], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    for bad in ("unprocessed index bytes", "Should consume", "not recognized as a valid image", "Error", "error"):
        assert bad not in r.stdout + r.stderr, (r.stdout + r.stderr)[-3000:]
    with open(re.search(r"FILE (.+)", r.stdout)[1].strip(), encoding="utf-8") as f:
        assert words(f.read().split("<body>", 1)[1]) == words(text(pair[1]).split("<body>", 1)[1])


def test_contents_marks_differ_from_azw3():
    assert kf8.tbs([0, 99999], 4096, 8192, 0) != kf8.tbs([0, 99999], 4096, 8192)


def test_styles_become_what_the_format_knows(tmp_path):
    got = page(tmp_path, '<p class="a">One <span class="b">two</span></p><p class="c">Three</p><div class="q"><p>Four</p></div>'
               '<p>Now <span class="gone">hidden</span></p>', """
        .a { text-indent: 1.5em; margin: 0; text-align: justify } .b { font-weight: bold; font-style: italic }
        p.c { margin-top: 2em !important; text-align: center } .c { margin-top: 0; page-break-before: always }
        .q { margin-left: 3em } p { margin: 0 } .gone { display: none } @media amzn-kf8 { .a { text-align: right } }""")
    assert 'width="1.5em" align="justify">One <b><i>two</i></b></p>' in got
    assert re.search(r'<mbp:pagebreak/><p height="2em" width="0pt" align="center">Three</p>', got)
    assert "<blockquote><p" in got and "Four</p></blockquote>" in got and "hidden" not in got


def test_sizes_are_relative_and_spaces_kept(tmp_path):
    got = page(tmp_path, "<p>" + "Plain words. " * 20 + '</p><p style="font-size: 150%">Large</p><pre>a\n  b</pre><p>x <i> y</i>\n z</p>')
    assert '<font size="5">Large</font>' in got and "<pre" in got and "a\n  b</pre>" in got and ">x <i>y</i> z</p>" in got.replace("<i> y", "<i>y")


def test_lists_tables_notes_and_pictures(tmp_path):
    got = page(tmp_path, '<ol start="3"><li><p>Three</p><p>More</p></li><li>Four<ul><li>In</li></ul></li></ol>'
               '<table><thead><tr><th colspan="2">H</th></tr></thead><tbody><tr><td>a</td><td><p>b</p></td></tr></tbody></table>'
               '<p>Word<sup><a href="#n1" id="r1">1</a></sup> <a href="https://example.com/?a=1&amp;b=2">site</a></p>'
               '<p><img src="img/p.png" alt=""/></p><p id="n1">Note</p>', more={"OEBPS/img/p.png": png()})
    assert '<ol start="3">' in got and "<ul>" in got and '<td colspan="2"' in got and "<b>H</b>" in got
    assert '<a href="https://example.com/?a=1&amp;b=2">site</a>' in got and re.search(r'<img [^>]*recindex="0000\d"', got)
    at = int(re.search(r"filepos=(\d+)[^>]*>1<", got)[1])
    assert words(text(tmp_path / "s.mobi").encode()[at:].decode()) == "Note"
    for tag in ("ol", "ul", "li", "table", "tr", "td", "p", "a", "sup", "b", "blockquote"):
        assert len(re.findall(rf"<{tag}[ >]", got)) == got.count(f"</{tag}>"), tag


@pytest.mark.parametrize("body", ["", "<p></p>", "<p>\u00a0</p>", "text with no tags", "<div>" * 300 + "deep" + "</div>" * 300, "<table></table>",
                                  "<ul>loose</ul>", "<svg xmlns='http://www.w3.org/2000/svg'><text>x</text></svg>", "<p>" + "日本語" * 3000 + "</p>"])
def test_odd_pages(tmp_path, body):
    got = page(tmp_path, body + "<p>End</p>", "p { margin: 1e9em; font-size: 0 } :is(p) > .x { } p::before { content: 'no' } @import url(none.css); }")
    assert words(got).endswith("End") and "日本語" * 100 in got or "日本語" not in body


def test_a_locked_book_is_refused(tmp_path):
    src = story(tmp_path / "a.epub", [("One", ["Words."])])
    with zipfile.ZipFile(src, "a") as z:
        z.writestr("META-INF/encryption.xml", '<encryption xmlns="urn:oasis:names:tc:opendocument:xmlns:container" '
                   'xmlns:enc="http://www.w3.org/2001/04/xmlenc#"><enc:EncryptedData><enc:EncryptionMethod Algorithm="http://www.w3.org/2001/04/'
                   'xmlenc#aes128-cbc"/><enc:CipherData><enc:CipherReference URI="OEBPS/ch0.xhtml"/></enc:CipherData></enc:EncryptedData></encryption>')
    with Epub(src) as b:
        meta = b.metadata()
    with pytest.raises(QuireError, match="DRM"):
        mobi6.write_mobi(src, tmp_path / "a.mobi", meta)
    assert not (tmp_path / "a.mobi").exists()


@pytest.fixture
def newer(tmp_path, monkeypatch):
    """A service with a Kindle that gets MOBI."""
    b = Bench(tmp_path, on=("stops",))
    monkeypatch.setattr(StorageDevice, "takes", "newer kindle", raising=False)
    yield b
    b.close()


LONG = [(f"Chapter {i}", ["Many words make a chapter long enough to time. " * 30] * 12) for i in range(3)]


def test_a_newer_kindle_gets_mobi(newer):
    book = newer.add(story(newer.tmp / "a.epub", LONG))
    newer.send(book)
    path = newer.file_of(book)
    assert path.suffix == ".mobi" and MobiFile(path).kf8 is None and list(newer.s.kept.glob("*.mobi"))
    first = path.read_bytes()
    newer.send(book)
    assert newer.file_of(book).read_bytes() == first  # the same text, so the place still fits
    newer.read_to(book, 50)
    newer.sync()
    assert 49 < newer.lib.kindle(book)["percent"] < 52


def test_an_azw3_there_makes_way(newer, monkeypatch):
    book = newer.add(story(newer.tmp / "a.epub", LONG))
    monkeypatch.setattr(StorageDevice, "takes", "kindle", raising=False)
    newer.send(book)
    assert newer.file_of(book).suffix == ".azw3"
    monkeypatch.setattr(StorageDevice, "takes", "newer kindle", raising=False)
    newer.send(book)
    assert [p.suffix for p in newer.files().values()] == [".mobi"]


@pytest.mark.parametrize("fmt", ["azw3", "mobi"])
def test_a_library_file_goes_as_plain_mobi(newer, fmt):
    newer.turn("stops", False)
    src = story(newer.tmp / "a.epub", LONG)
    with Epub(src) as b:
        meta = b.metadata()
    convert.convert(src, "epub", newer.tmp / f"b.{fmt}", fmt, meta)
    book = newer.add(newer.tmp / f"b.{fmt}")
    newer.send(book)
    path = newer.file_of(book)
    assert path.suffix == ".mobi" and MobiFile(path).kf8 is None and "Many words make" in text(path)


def test_small_books_go_as_mobi_too(newer):
    newer.turn("stops", False)
    newer.s.small.make("stops", "x", "A question", [("", "<p>Pick <b>one</b>.</p>")])
    newer.sync()
    assert list(newer.files()) == ["A question - Quire.mobi"] and newer.s.device_books(newer.device)[0]["small"]
    newer.s.small.remove(newer.s.small.of("stops")[0].id)
    newer.sync()
    assert not newer.files() and not [p for p in newer.s.small.folder.iterdir() if p.suffix in (".azw3", ".mobi")]
