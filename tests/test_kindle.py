"""The ideas that write for the Kindle: blind tasting, good places to stop, the fitting and favourite scenes."""
import re
import time
from types import SimpleNamespace

import pypdfium2
import pytest
from bench import Bench, story
from helpers import epub

from quire.ideas import _openings
from quire.ideas.tasting import Tasting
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


def shelf(bench, n=5, **more):
    names = ["Saltmarsh", "The Glass Orchard", "Winter Post", "Ninepence", "A Coat for Ivo"][:n]
    ids = []
    for k, name in enumerate(names):
        ids.append(bench.add(story(bench.tmp / f"{k}.epub", [
            ("Title Page", [name, f"by Writer {k}"]),
            ("Copyright", [f"Copyright \u00a9 2019 Writer {k}. All rights reserved.", "ISBN 978-0-00-000000-0"]),
            ("Dedication", ["For my mother"]),
            ("1. Low water", ["“Say nothing, and they will say it for you.”", "\u2014 Old Proverb of Town " + str(k), f"“Wake up,” said voice{k}."] +
                prose(1500, f"Book{k}")),
            ("2. High water", prose(900, f"Later{k}"))], title=name, author=f"Writer {k}")))
    return ids


# -- blind tasting -----------------------------------------------------------------------------
def test_tasting(bench):
    bench.s.ideas.turn("tasting", True)
    ids, web = shelf(bench), bench.client()
    web.post("/api/ideas/tasting", json={"ids": ids[:2]}, expect=400)
    web.post("/api/ideas/tasting", json={}, expect=202)
    bench.done()
    view = web.get("/api/ideas/tasting")["tastings"][0]
    assert [o["name"] for o in view["openings"]] == list("ABCDE") and view["state"] == "waiting" and not view["told"]
    assert "Saltmarsh" not in str(view) and "Writer" not in str(view)
    sent = web.post("/api/ideas/tasting/send", json={}, expect=202)
    assert sent["job"]
    bench.done()
    (name, path), = bench.files().items()
    shown = bench.shown(path)
    raw = path.read_bytes()
    assert name == "Blind tasting - Quire.azw3" and b"Writer" not in raw and b"Saltmarsh" not in raw
    for hidden in ("Copyright", "ISBN", "For my mother", "Proverb", "Low water", "Later", "Glass"):
        assert hidden not in shown
    assert shown.count("said voice") == 5 and shown.count("Highlight this line to carry on with") == 5
    n = len(re.findall(r"\w+", re.sub("<[^>]+>", " ", shown)))
    assert 5 * 700 < n < 5 * 1100
    # A sentence liked in another opening doesn't outweigh the line, and of two lines the last one counts.
    told = {o["name"]: o for t in bench.s.ideas.all["tasting"]._all() for o in t["openings"]}
    bench.mark("Blind tasting", "Quire", "Highlight this line to carry on with A.")
    bench.mark("Blind tasting", "Quire", "Highlight this line to carry on with C.")
    inside = re.search(r"Book\d 3\. The tide went out", bench.shown(path)[shown.index("carry on with C"):]).group()
    bench.mark("Blind tasting", "Quire", inside, note="lovely")
    said = bench.sync()["said"]
    bench.done()
    assert said == [f"C was {told['C']['title']} by {told['C']['authors'][0]}. The whole book is on its way to your Kindle."]
    assert [n for n in bench.files() if "Quire" in n] == [] and bench.file_of(told["C"]["book"])
    view = web.get("/api/ideas/tasting")["tastings"][0]
    assert view["picked"] == "C" and view["openings"][2]["title"] == told["C"]["title"] and view["state"] == "gone"
    # Another one has another name, so the old highlights say nothing about it.
    web.post("/api/ideas/tasting", json={"ids": ids[:3]}, expect=202)
    bench.done()
    bench.sync()
    assert "Blind tasting 2 - Quire.azw3" in bench.files() and bench.sync()["said"] == []


def test_tasting_when_things_go_wrong(bench):
    bench.s.ideas.turn("tasting", True)
    web = bench.client()
    assert web.get("/api/ideas/tasting") == {"tastings": []}
    job = web.post("/api/ideas/tasting", json={}, expect=202)["job"]
    bench.done()
    assert "at least three unread books" in bench.s.jobs.get(job["id"]).error
    ids = shelf(bench, 3)
    short = bench.add(story(bench.tmp / "short.epub", [("One", ["Too short."])], title="Scrap", author="Nobody"))
    web.post("/api/ideas/tasting", json={"ids": [*ids, short]}, expect=202)
    bench.done()
    view = web.get("/api/ideas/tasting")["tastings"][0]
    assert len(view["openings"]) == 3 and view["missed"] == ["Scrap"]
    bench.sync()
    bench.mark("Blind tasting", "Quire", LINE)  # it's in all of them
    assert "couldn’t tell" in bench.sync()["said"][0] and len(bench.files()) == 1
    assert web.post(f"/api/ideas/tasting/{view['id']}/show", json={})["tastings"][0]["openings"][0]["title"]
    gone = bench.s.ideas.all["tasting"]._all()[0]["openings"][1]
    bench.lib.delete([gone["book"]])
    bench.mark("Blind tasting", "Quire", "a page", note="B")
    assert "no longer in your library" in bench.sync()["said"][0] and not bench.files()
    assert web.get("/api/ideas/tasting")["tastings"][0]["openings"][1]["book"] is None


def test_which_opening_was_meant():
    openings = [{"name": "A", "letters": "ItwascoldBenran"}, {"name": "B", "letters": "Elsasleptwell"}, {"name": "C", "letters": "Theletterslay"}]
    which = lambda text, kind="highlight": (Tasting._which(openings, SimpleNamespace(text=text, kind=kind)) or {"name": ""})["name"]  # noqa: E731
    assert which("Elsa") == "B" and which("line to carry on with C.") == "C" and which("b.", "note") == "B"
    # A heading's letter, words from the first page, and a note that only mentions one.
    assert not any((which("B"), which("E"), which("letters"), which("I won’t carry on with B", "note")))


def test_where_stories_start(bench):
    def first(chapters, title="Harbour", author="Ann Ode"):
        book = bench.add(story(bench.tmp / f"{abs(hash(str(chapters)))}.epub", chapters, title=f"{title} {len(bench.lib.ids())}", author=author))
        return _openings.opening(bench.s.text(book), title, [author])
    body = prose(1200, "Go")
    assert first([("Start", ["HARBOUR", "Ann Ode", "Copyright \u00a9 1999", "All rights reserved.", "For Tom", "CHAPTER ONE",
        *body])])[0][1] == body[0]
    assert first([("Contents", ["Prologue", "One"]), ("Prologue", ["To be born by the sea is to be late.",
        *body])])[0][1] == "To be born by the sea is to be late."
    assert first([("Foreword", prose(400, "Fore")), ("Chapter 1", ["In March, Anna came home.", *body])])[0][1] == "In March, Anna came home."
    cjk = first([("\u7b2c\u4e00\u7ae0", ["\u6d77\u306f\u9759\u304b\u3060\u3063\u305f\u3002" * 30] * 20)])
    assert cjk and sum(len(t) for _, t in cjk) < 2000
    huge = first([("1", [" ".join([LINE] * 200)])])
    assert huge[-1][1].endswith("rest.") and 650 < len(huge[-1][1].split()) <= 1000
    assert first([("1", [])]) == [] and first([("1", ["Only this."])]) == []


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
    bench.s.ideas.turn("stops", True)
    book = bench.add(story(bench.tmp / "a.epub", [("Copyright", ["\u00a9 2020"]), ("1. The Well", LONG), ("Who goes there?", prose(1200)), ("Index",
        prose(900))]))
    bench.send(book)
    first = bench.file_of(book).read_bytes()
    found = lines(bench.file_of(book))
    assert [t for t, _ in found] == ["Copyright", "1. The Well, 35 min", "Stop 1, then 11 min", "Stop 2, then 13 min", "Who goes there? 5 min",
        "Index"]
    assert found[2][1].startswith("Bay 0.") and found[3][1].startswith("Cod 0.")
    web = bench.client()
    web.put("/api/ideas/stops", json={"speed": 5}, expect=400)
    assert web.put("/api/ideas/stops", json={"speed": 480})["speed"] == 480
    bench.send(book)
    assert bench.file_of(book).read_bytes() == first  # what's on the Kindle stays as it was
    other = bench.add(story(bench.tmp / "b.epub", [("The Well", LONG)], title="Again"))
    bench.send(other)
    assert [t for t, _ in lines(bench.file_of(other))] == ["The Well, 18 min"]


def test_stops_find_every_kind_of_break(bench):
    bench.s.ideas.turn("stops", True)
    body = [*prose(2200, "Ash"), "<p>\u00a0</p>", *prose(2200, "Bay"), "<p style='margin-top:2em'>Cod starts here, after a wider "
                                                                       "gap.</p>", *prose(2200, "Cod"),
            "<p class='scene-break'><img src='img/cover.png' alt=''/></p>", *prose(2200, "Dab"), "<p style='margin:2em 3em'>A letter, set "
                                                                                                 "apart.</p>", *prose(2200, "Eel")]
    book = bench.add(story(bench.tmp / "a.epub", [("One", body)]))
    bench.send(book)
    assert [w[:9] for t, w in lines(bench.file_of(book)) if t.startswith("Stop")] == ["Bay 0. Th", "Cod start", "Dab 0. Th"]


@pytest.mark.filterwarnings("ignore:Duplicate name")
def test_breaks_that_only_the_stylesheet_knows(bench):
    bench.s.ideas.turn("stops", True)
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
    bench.s.ideas.turn("stops", True)
    nav = ('<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"><body>'
           '<nav epub:type="toc"><ol><li><a href="text/ch0.xhtml#top0">Part One</a>'
           '<ol><li><a href="text/ch0.xhtml#top0">The Well</a></li>'
           '<li><a href="text/ch1.xhtml#gone">The Mill</a></li></ol></li></ol></nav></body></html>')
    book = bench.add(epub(bench.tmp / "a.epub", chapters=2, extra={"OEBPS/nav.xhtml": nav}))
    bench.send(book)
    assert [t for t, _ in lines(bench.file_of(book))] == ["Part One: The Well, 6 min", "The Mill, 6 min"]


def test_stops_in_odd_books(bench):
    bench.s.ideas.turn("stops", True)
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
    bench.s.ideas.turn("stops", True)
    book = bench.add(story(bench.tmp / "a.epub", [(f"Chapter {n}", [*prose(9000, "Ash"), "* * *", *prose(9000, "Bay")]) for n in range(20)]))
    began = time.monotonic()
    bench.send(book)
    assert time.monotonic() - began < 25
    assert sum(t.startswith("Stop 1") for t, _ in lines(bench.file_of(book))) == 20


def test_books_without_pages_of_their_own(bench):
    """A PDF, and a book that went away."""
    for key in ("tasting", "stops"):
        bench.s.ideas.turn(key, True)
    pdf = bench.tmp / "Plain.pdf"
    doc = pypdfium2.PdfDocument.new()
    doc.new_page(300, 400)
    doc.save(pdf)
    book, web = bench.add(pdf), bench.client()
    bench.send(book)
    assert _openings.opening(bench.s.text(book), "Plain", []) == []
    bench.lib.delete([book])
