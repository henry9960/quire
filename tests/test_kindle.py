"""The ideas that write for the Kindle: good places to stop, the fitting and favourite scenes."""
import re
import time

import pypdfium2
import pytest
from bench import Bench, story
from helpers import epub

from quire.mobi_read import MobiFile

LINE = "The tide went out past the third marker and the boats lay down on the mud, one by one, as if somebody had told them to rest."  # 25 words


def prose(n, tag=""):
    """About n words in paragraphs of 50."""
    return [f"{tag} {k}. {LINE} {LINE}" for k in range(max(1, n // 52))]


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


# -- good places to stop --------------------------------------------------------------------------
def lines(path):
    """The contents of a Kindle book, and the words each line leads to."""
    f = MobiFile(path)
    made, out = f.contents(), []
    pages = dict((name, data) for name, data, *_ in made.pages) if isinstance(made.pages, list) else made.pages
    for _, title, file, anchor in made.toc:
        page = pages[file].decode()
        at = page.index(f'id="{anchor}"') if anchor else page.index("<body")
        out.append((title, " ".join(re.sub("<[^>]*>", " ", page[page.index(">", at) + 1:]).split())[:40]))
    return out


SCENE = prose(2500, "Bay")
LONG = [*prose(2500, "Ash"), "* * *", *SCENE, "<hr/>", *prose(2500, "Cod"), "<p>* * *</p>", *prose(400, "Dab")]


def test_stops(bench):
    bench.turn("stops", True)
    book = bench.add(story(bench.tmp / "a.epub", [("Copyright", ["\u00a9 2020"]), ("1. The Well", LONG), ("Who goes there?", prose(1200)), ("Index",
        prose(900))]))
    bench.send(book)
    first = bench.file_of(book).read_bytes()
    found = lines(bench.file_of(book))
    assert [t for t, _ in found] == ["Copyright", "1. The Well, 35 min", "Stop 1, then 11 min", "Stop 2, then 13 min", "Who goes there? 5 min",
        "Index"]
    assert found[2][1].startswith("Bay 0.") and found[3][1].startswith("Cod 0.")
    web = bench.client()
    web.put("/api/settings/speed", json={"speed": 5}, expect=400)
    assert web.put("/api/settings/speed", json={"speed": 480})["speed"] == 480
    bench.send(book)
    assert bench.file_of(book).read_bytes() == first  # what's on the Kindle stays as it was
    other = bench.add(story(bench.tmp / "b.epub", [("The Well", LONG)], title="Again"))
    bench.send(other)
    assert [t for t, _ in lines(bench.file_of(other))] == ["The Well, 18 min"]


def test_stops_find_every_kind_of_break(bench):
    bench.turn("stops", True)
    body = [*prose(2200, "Ash"), "<p>\u00a0</p>", *prose(2200, "Bay"), "<p style='margin-top:2em'>Cod starts here, after a wider "
                                                                       "gap.</p>", *prose(2200, "Cod"),
            "<p class='scene-break'><img src='img/cover.png' alt=''/></p>", *prose(2200, "Dab"), "<p style='margin:2em 3em'>A letter, set "
                                                                                                 "apart.</p>", *prose(2200, "Eel")]
    book = bench.add(story(bench.tmp / "a.epub", [("One", body)]))
    bench.send(book)
    assert [w[:9] for t, w in lines(bench.file_of(book)) if t.startswith("Stop")] == ["Bay 0. Th", "Cod start", "Dab 0. Th"]


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_breaks_that_only_the_stylesheet_knows(bench):
    bench.turn("stops", True)
    p = lambda words, name="": f"<p class='{name or 'body'}'>{words}</p>"  # noqa: E731
    page = ("<html><head><link rel='stylesheet' href='../css/main.css'/></head><body><h1 id='top0'>The Well</h1>" +
        p("Zero opens the chapter without an indent, as is usual.", "x1") + "".join(map(p, prose(2200, "Ash")))
            + p("Bay begins after a gap, the way a new scene does.", "x1") + "".join(map(p, prose(2200, "Bay"))) + p("A sign, in the middle.",
                "sign") + "".join(map(p, prose(2200, "Cod")))
            + p("Dab begins after a gap, the way a new scene does.", "x1") + "".join(map(p, prose(2200, "Dab"))) + "</body></html>")
    css = ("/* plain */ .body { margin: 0; text-indent: 1.2em } p.x1, .other { margin: 2em 0 0; text-indent: 0 } .sign { margin: 2em 0; text-align: "
           "center }")
    book = bench.add(epub(bench.tmp / "a.epub", chapters=1, extra={"OEBPS/text/ch0.xhtml": page, "OEBPS/css/main.css": css}))
    bench.send(book)
    assert [w[:10] for t, w in lines(bench.file_of(book)) if t.startswith("Stop")] == ["Bay begins", "Dab begins"]


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_part_and_chapter_at_one_place(bench):
    bench.turn("stops", True)
    nav = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
           '<nav epub:type="toc"><ol><li><a href="text/ch0.xhtml#top0">Part One</a>'
           '<ol><li><a href="text/ch0.xhtml#top0">The Well</a></li>'
           '<li><a href="text/ch1.xhtml#gone">The Mill</a></li></ol></li></ol></nav></body></html>')
    book = bench.add(epub(bench.tmp / "a.epub", chapters=2, extra={"OEBPS/nav.xhtml": nav}))
    bench.send(book)
    assert [t for t, _ in lines(bench.file_of(book))] == ["Part One: The Well, 6 min", "The Mill, 6 min"]


def test_stops_in_odd_books(bench):
    bench.turn("stops", True)
    plain = bench.add(story(bench.tmp / "a.epub", [("One", ["Hello."])]))
    cjk = bench.add(story(bench.tmp / "b.epub", [("\u4e00", ["\u6d77\u306f\u9759\u304b\u3060\u3063\u305f\u3002" * 20] * 60)], title="Umi",
        language="ja"))
    none = bench.tmp / "c.txt"
    none.write_text("\n\n".join([*prose(4000, "Ash"), "* * *", *prose(4000, "Bay")]), encoding="utf-8")
    none = bench.add(none)
    bench.send(plain, cjk, none)
    assert [t for t, _ in lines(bench.file_of(plain))] == ["One"]
    assert lines(bench.file_of(cjk))[0][0].endswith(" min")
    assert [t for t, _ in lines(bench.file_of(none))][-1] == "Stop 1, then 18 min"


TALE = [("One", ["The lamp room smelled of oil. Mr Ferris kept the key.", "Nobody went up after dark, <not even> Anna.",
    "She counted the steps: ninety-one."]),
        ("Two", ["Anna came on the Tuesday boat.", "“Where is the key?” she asked, and he laughed.", "Nobody laughed with him.", LINE + " " + LINE +
            " " + LINE, "The end of it."])]


def test_a_huge_book(bench):
    bench.turn("stops", True)
    book = bench.add(story(bench.tmp / "a.epub", [(f"Chapter {n}", [*prose(9000, "Ash"), "* * *", *prose(9000, "Bay")]) for n in range(20)]))
    began = time.monotonic()
    bench.send(book)
    assert time.monotonic() - began < 25
    assert sum(t.startswith("Stop 1") for t, _ in lines(bench.file_of(book))) == 20


def test_books_without_pages_of_their_own(bench):
    """A PDF, and a book that went away."""
    bench.turn("stops", True)
    pdf = bench.tmp / "Plain.pdf"
    doc = pypdfium2.PdfDocument.new()
    doc.new_page(300, 400)
    doc.save(pdf)
    book = bench.add(pdf)
    bench.send(book)
    bench.lib.delete([book])


def test_a_book_says_whether_it_is_on_the_kindle(bench):
    book, other = (bench.add(story(bench.tmp / f"{n}.epub", [("One", prose(300))], title=n)) for n in ("First", "Second"))
    on = lambda i: [(a["name"], a["kind"]) for a in bench.lib.book(i)["aboard"]]  # noqa: E731
    assert on(book) == on(other) == []
    bench.send(book)
    assert on(book) == [("Kindle", "kindle")] and on(other) == []
    listed = {b["id"]: b["aboard"] for b in bench.lib.search()["books"]}
    assert listed[book] and not listed[other]
    (there,) = [f for f in bench.s.device_books(bench.device) if f["book"] == book]
    bench.done(bench.s.delete_from_device(bench.device, [there]))
    assert on(book) == []
    bench.send(book, other)
    bench.file_of(other).unlink()  # deleted on the Kindle itself
    bench.sync()
    assert on(book) and on(other) == []


def test_books_read_on_a_kindle_before_count_as_on_it(tmp_path):
    from quire.library import Library
    lib = Library(tmp_path / "lib")
    a, b = (lib.add_file(epub(tmp_path / f"{n}.epub", title=n))["book"] for n in ("One", "Two"))
    lib.set_kindle(a, 20, 20, "2026-12-01T10:00:00Z")
    lib.db.execute("DROP TABLE aboard")
    lib.close()
    lib = Library(tmp_path / "lib")
    assert [x["name"] for x in lib.book(a)["aboard"]] == ["Kindle"] and lib.book(b)["aboard"] == []
    assert lib.set_aboard("d1", "Paperwhite", "kindle", [b]) and not lib.set_aboard("d1", "Paperwhite", "kindle", [b])
    assert lib.book(a)["aboard"] == [] and lib.book(b)["aboard"]
    lib.close()
