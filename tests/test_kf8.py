import io
import re
import subprocess
import sys

import pytest
from helpers import epub, png, spoil
from PIL import Image

from quire import kf8
from quire.epub import Epub, parse_html
from quire.mobi_read import MobiFile, faulty, misplaced, palmdoc_decompress, read_index
from quire.util import text_of


def test_golden_vectors():
    assert [kf8.vwi(n).hex() for n in (0, 1, 127, 128, 0x11111)] == ["80", "81", "ff", "0180", "042291"]
    assert [kf8.vwi_back(n).hex() for n in (0, 1, 127, 128, 0x11111)] == ["80", "81", "ff", "8100", "842211"]
    assert kf8.tbs([0, 99999], 4096, 8192).hex() == "83888084"
    assert kf8.tbs([0, 4000], 0, 4096).hex() == "828883"
    assert kf8.tbs([0, 1, 2, 5000, 6000, 7000, 20000], 4999, 8000)[0] == 0x96
    assert kf8.b32(8000, 10) == "00000007Q0" and kf8.b32(1000000) == "UGI0" and kf8.b32(32, 4) == "0010"


@pytest.mark.parametrize("data", [b"", b"a", b"\0\1\2\x08\x09\x80\xff" * 30, b"abcabcabcabc" * 400, b" The  cat @ A" * 99,
                                  "日本語テキスト — café ".encode() * 200, bytes(range(256)) * 16])
def test_palmdoc_round_trip(data):
    assert palmdoc_decompress(kf8.palmdoc_compress(data)) == data


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    d = tmp_path_factory.mktemp("kf8")
    src = epub(d / "a.epub", chapters=6, paragraphs=150)
    with Epub(src) as b:
        meta = b.metadata()
    meta.uid = "11111111-2222-3333-4444-555555555555"
    kf8.write_azw3(src, d / "a.azw3", meta)
    return src, d / "a.azw3"


def test_metadata_survives(pair):
    m = MobiFile(pair[1]).metadata()
    assert (m.title, m.authors, m.pubdate, m.language) == ("The Test Book", ["Zoë Ünïcode"], "1847-10-16", "en-GB")
    assert m.cover and m.identifiers["isbn"] == "9780141441146" and not m.drm


def test_text_links_and_toc_survive(pair):
    contents = MobiFile(pair[1]).contents()
    pages = dict(contents.pages)
    with Epub(pair[0]) as b:
        for item, page in zip(b.spine, contents.pages, strict=True):
            want = parse_html(b.read(item.href))
            assert text_of(want.find("{*}body")) == text_of(parse_html(page[1]).find("{*}body"))
    # Every internal link must land exactly where the EPUB's did.
    first = pages["part0000.xhtml"].decode()
    href = re.search(r'href="(part0001\.xhtml)#([^"]+)"[^>]*>jump', first)
    after = pages[href.group(1)].decode().split(f'id="{href.group(2)}"', 1)[1]
    assert re.match(r'></a><p id="p1-149"', after), after[:80]
    assert [t for _, t, _, _ in contents.toc][:3] == ["Chapter 0", "Section 0.1", "Chapter 1"]
    _, _, file, anchor = contents.toc[1]
    assert re.match(r'></a><p id="p0-30"', pages[file].decode().split(f'id="{anchor}"', 1)[1])


def test_independent_unpacker_agrees(pair, tmp_path):
    """KindleUnpack (the 'mobi' package) shares no code with Quire."""
    code = ("import sys,mobi,pathlib;d,f=mobi.extract(sys.argv[1]);print('DIR',d)")
    r = subprocess.run([sys.executable, "-X", "utf8", "-c", code, str(pair[1])], capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    log = r.stdout + r.stderr
    for bad in ("incorrect insert position", "unprocessed index bytes", "Should consume", "not recognized as a valid image",
                "retargeting", "Error", "error"):
        assert bad not in log, log[-3000:]
    from pathlib import Path
    out = Path(re.search(r"DIR (.+)", r.stdout).group(1).strip())
    made = next((out / "mobi8").glob("*.epub"))
    with Epub(made) as got, Epub(pair[0]) as want:
        pages = [p for p in got.spine if "cover" not in p.href.lower()]
        assert len(pages) == len(want.spine)
        for a, b in zip(pages, want.spine):
            assert text_of(parse_html(got.read(a.href)).find("{*}body")) == text_of(parse_html(want.read(b.href)).find("{*}body"))
        assert sum(1 for _ in got.toc()) == 12


def write(tmp_path, body, **extra):
    page = f'<html xmlns="http://www.w3.org/1999/xhtml"><head><title>x</title></head><body>{body}</body></html>'
    src = epub(tmp_path / "s.epub", chapters=1, paragraphs=2, extra={"OEBPS/text/ch0.xhtml": page, **extra})
    with Epub(src) as b:
        kf8.write_azw3(src, tmp_path / "s.azw3", b.metadata())
    return page, MobiFile(tmp_path / "s.azw3")


def pieces(book):
    """(the shell of its page, where it goes, what is in it) for each piece of an AZW3."""
    h, raw = book.kf8, book.raw_text(book.kf8)
    frags, names = read_index(book, h.start + h.fragments)
    out = []
    for _, tags in read_index(book, h.start + h.skeletons)[0]:
        at, size = tags[6][:2]
        shell, at = raw[at:at + size], at + size
        for _, f in frags[len(out):len(out) + tags[1][0]]:
            out.append((shell, names[f[2][0]].decode(), raw[at:at + f[6][1]]))
            at += f[6][1]
    return out


LINE = "<p>Some words that fill a line of the page, number {}, and go on.</p>\n"
LINES = "".join(LINE.format(i) for i in range(300))


@pytest.mark.parametrize("body", [
    LINES,
    f"<div>{LINES}</div>\n loose words \n{LINES}<div><section>{LINES}</section>\n</div>\n<p>end</p>",
    "<ul>" + "<li>an item of a long list</li>\n" * 900 + "</ul>\n<p>end</p>",
    "<p>" + "A very long paragraph &amp; more. " * 900 + "<em>x</em> end</p>",
    "<p>" + "日本語テキスト" * 2000 + "</p>",
    "<pre>" + "a  line\n" * 3000 + "</pre>",
    f"<blockquote>{LINES}</blockquote>{' ' * 9000}<table><tr><td>{LINES}</td></tr></table>{LINES}",
    f"<div>{' ' * 9000}</div>",
], ids=["plain", "nested", "list", "paragraph", "no spaces", "pre", "table", "spaces"])
def test_every_piece_goes_somewhere_in_its_shell(tmp_path, body):
    """A Kindle loads the pieces as it needs them. One that names a place in another piece can stop it, or lose a page."""
    page, book = write(tmp_path, body)
    assert misplaced(book) == 0
    for shell, place, data in pieces(book):
        aid = re.fullmatch(r"[PS]-//\*\[@aid='(\w+)'\]", place)[1]
        assert f' aid="{aid}"'.encode() in shell and data.strip()
        assert len(data) <= kf8.FRAGMENT or b"<table" in data or b" " * 9000 in data  # these stay in one piece
        data.decode("utf-8")  # no letter is cut in two
    (_, made), = book.contents().pages
    words = lambda data: "".join(parse_html(data).find("{*}body").itertext())  # noqa: E731
    assert words(made).strip() == words(page.encode()).strip()


def test_a_misplaced_piece_is_noticed(pair, tmp_path):
    assert misplaced(MobiFile(pair[1])) == 0 and not faulty(pair[1])
    old = tmp_path / "old.azw3"
    old.write_bytes(spoil(pair[1].read_bytes()))
    assert misplaced(MobiFile(old)) > 0 and faulty(old)
    old.write_bytes(old.read_bytes().replace(b"quire:", b"other:"))
    assert not faulty(old)  # somebody else's file is left alone


def test_pictures_a_kindle_could_choke_on(tmp_path):
    out = io.BytesIO()
    Image.new("CMYK", (400, 300)).save(out, "JPEG")
    _, book = write(tmp_path, '<p><img src="../img/a.png"/><img src="../img/b.jpg"/><img src="../img/c.png"/></p>', **{
        "OEBPS/img/a.png": png(size=(6000, 4000)), "OEBPS/img/b.jpg": out.getvalue(), "OEBPS/img/c.png": png(size=(700, 900))})
    found = [Image.open(io.BytesIO(r)) for _, _, r in book.resources().values()]
    assert all(i.width * i.height <= 8_000_000 and i.mode != "CMYK" for i in found)
    assert any(abs(i.width / i.height - 1.5) < .01 and i.width > 3000 for i in found)
    assert any(i.size == (700, 900) and i.format == "PNG" for i in found)  # an ordinary one stays as it is
