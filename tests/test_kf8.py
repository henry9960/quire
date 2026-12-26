import re
import subprocess
import sys

import pytest
from helpers import epub

from quire import kf8
from quire.epub import Epub, parse_html
from quire.mobi_read import MobiFile, palmdoc_decompress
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
