"""Books with edges, jackets, and teach it once."""

import pytest
from bench import Bench, story
from helpers import png

from quire.booktext import BookText, Chapter, Passage
from quire.ideas.jackets import LINES, lengths
from quire.ideas.teach import _lessons

SCENES = [("The boat", ["Anna Pell came on the Tuesday boat, and nobody met her."]
           + [f"Gull number {n} watched her climb the hill." for n in range(20)]),
          ("The key", ["Mr Ferris kept the key on a string.", "He said the lamp would not wait."]
           + [f"Step {n} was worn in the middle." for n in range(40)]),
          ("The storm", [f"The storm went on through night number {n}, and the light turned." for n in range(60)])]


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path, on=("edges", "jackets", "teach"))
    b.web = b.client()
    yield b
    b.close()


def add(bench, title, author="Ada Quill", chapters=SCENES, **changes):
    book = bench.add(story(bench.tmp / f"{abs(hash(title))}.epub", chapters, title, author))
    with bench.lib.tx() as db:  # the sample books all come with one
        db.execute("UPDATE books SET cover=0 WHERE id=?", (book,))
    if changes:
        bench.lib.update(book, changes)
    return book


def x(bench, book, key):
    return next(b for b in bench.web.get("/api/books?limit=500")["books"] if b["id"] == book)["x"].get(key)


# -- edges -------------------------------------------------------------------------------
def test_edges(bench):
    book = add(bench, "The Lamp Room")
    assert x(bench, book, "edges") == {"words": bench.s.text(book).words, "speed": 240, "marks": []}
    bench.client().put("/api/settings/speed", json={"speed": 300})
    assert x(bench, book, "edges")["speed"] == 300 == bench.client().get("/api/settings")["speed"]
    bench.send(book)
    bench.mark("The Lamp Room", "Ada Quill", "Mr Ferris kept the key on a string.", note="why?")
    bench.mark("The Lamp Room", "Ada Quill", "The storm went on through night number 59, and the light turned.")
    bench.mark("The Lamp Room", "Ada Quill", "These words are nowhere in the book.")
    bench.sync()
    x(bench, book, "edges")  # drawing the covers is what notices them
    bench.done()
    text = bench.s.text(book)
    assert x(bench, book, "edges")["marks"] == [round(text.percent(text.find(w).start)) for w in ("Mr Ferris kept the key", "night number 59,")]
    before = len(bench.s.jobs.views())
    x(bench, book, "edges")
    assert len(bench.s.jobs.views()) == before  # nothing new, so no more work


def test_edges_when_highlights_cannot_be_placed(bench):
    book = add(bench, "The Lamp Room")
    bench.mark("The Lamp Room", "Ada Quill", "Mr Ferris kept the key on a string.")
    bench.sync()
    bench.s.highlights = lambda _: 1 / 0
    x(bench, book, "edges")
    bench.done()
    before = len(bench.s.jobs.views())
    assert x(bench, book, "edges")["marks"] == [] and len(bench.s.jobs.views()) == before  # tried once, not for ever


def test_edges_of_odd_books(bench):
    dense = add(bench, "灯台の部屋", chapters=[("一", ["灯台守は鍵を持っていた。" * 30])])
    assert x(bench, dense, "edges")["words"] > 100
    idea = bench.s.ideas.all["edges"]
    idea.study(dense, BookText([]))  # a PDF of pictures has no words
    assert x(bench, dense, "edges") is None
    idea.study(999, BookText([]))  # deleted meanwhile
    assert not bench.lib.db.execute("SELECT 1 FROM edges WHERE book=999").fetchone()
    bench.lib.delete([dense])
    assert bench.web.get("/api/books")["books"] == [] and idea.extra([]) == {}


# -- jackets -----------------------------------------------------------------------------
def test_jackets(bench):
    book = add(bench, "The Lamp Room")
    lines = x(bench, book, "jackets")
    assert len(lines) == 3 and max(lines) == lines[2] == 100 and lines[0] < lines[1]
    bench.lib.set_cover(book, png())
    assert x(bench, book, "jackets") is None


def test_chapter_lengths():
    words = [Passage(0, n, "one two three four five " * 12, "p") for n in range(100)]
    assert lengths(BookText(words)) == [] and lengths(BookText([])) == [] and lengths(BookText([], [])) == []
    assert lengths(BookText(words, [Chapter("a", 0), Chapter("a again", 0, 1), Chapter("b", 25)])) == [1500, 4500]
    many = lengths(BookText(words, [Chapter(str(n), n) for n in range(100)]))
    assert len(many) <= LINES and set(many) == {60}
    short = [Passage(0, 0, "For Anna", "p"), *words]
    assert lengths(BookText(short, [Chapter("Dedication", 0), Chapter("One", 1)])) == [6000]


def shelves(bench, **args):
    return bench.web.get("/api/ideas/walkin/shelves", query_string={"sort": "title", "desc": 0, **args})


# -- teach it once ------------------------------------------------------------------------
def correct(bench, book, **changes):
    """Edit a book as the page does, and return what Quire offers."""
    before = bench.web.get(f"/api/books/{book}")
    bench.web.patch(f"/api/books/{book}", json=changes)
    return bench.web.post("/api/ideas/teach/offer", json={"book": book, "before": before})["lessons"]


def teach(bench, lesson, ids=None, **more):
    ids = [b["id"] for b in lesson["books"]] if ids is None else ids
    return bench.web.post("/api/ideas/teach/apply", json={**{k: lesson[k] for k in ("field", "old", "new")}, "ids": ids, **more})


def test_teach(bench):
    a, b, c = (add(bench, t, "R.W Harrow") for t in ("Alder", "Birch", "Cedar"))
    d = add(bench, "Dogwood", "Ada Quill", authors=["Ada Quill", "R.W Harrow"], author_sort="Quill and friend")
    (lesson,) = correct(bench, a, authors=["R. W. Harrow"])
    assert [k["title"] for k in lesson["books"]] == ["Birch", "Cedar", "Dogwood"] and lesson["old"] == "R.W Harrow"
    done = teach(bench, lesson, [b, d])
    assert done["changed"] == 2 and bench.lib.book(d)["authors"] == ["Ada Quill", "R. W. Harrow"] and bench.lib.book(c)["authors"] == ["R.W Harrow"]
    bench.lib.update(b, {"authors": ["Someone Else"]})  # edited since, so undo leaves it
    assert bench.web.post(f"/api/ideas/teach/undo/{done['undo']}")["changed"] == 1
    assert bench.lib.book(d)["authors"] == ["Ada Quill", "R.W Harrow"] and bench.lib.book(d)["author_sort"] == "Quill and friend"
    assert bench.lib.book(b)["authors"] == ["Someone Else"]
    bench.web.post(f"/api/ideas/teach/undo/{done['undo']}", expect=400)
    assert correct(bench, a, title="Alder tree") == []


def test_teach_other_fields(bench):
    a = add(bench, "Alder", series="Tree Tales", publisher="Lamp Hse", tags=["scifi", "Boats", "Sea"])
    b = add(bench, "Birch", series="tree tales", publisher="Lamp Hse", tags=["SciFi", "Sci-fi", "boats"])
    lessons = correct(bench, a, series="Tales of Trees", publisher="Lamp House")
    assert [(k["field"], k["new"]) for k in lessons] == [("series", ["Tales of Trees"]), ("publisher", ["Lamp House"])]
    for k in lessons:
        teach(bench, k)
    assert (bench.lib.book(b)["series"], bench.lib.book(b)["publisher"]) == ("Tales of Trees", "Lamp House")
    (tag,) = correct(bench, a, tags=["Sci-fi", "Boats", "Sea"])
    teach(bench, tag)
    assert sorted(bench.lib.book(b)["tags"]) == ["Sci-fi", "boats"]
    (gone,) = correct(bench, a, tags=["Sci-fi", "Sea"])
    assert gone["new"] == []
    teach(bench, gone)
    assert bench.lib.book(b)["tags"] == ["Sci-fi"]
    bench.web.post("/api/ideas/teach/apply", json={"field": "title", "old": "a", "new": ["b"], "ids": [b]}, expect=400)
    bench.web.post("/api/ideas/teach/apply", json={"field": "series", "old": "a", "new": [], "ids": [b]}, expect=400)


def test_what_an_edit_teaches():
    was = {"authors": [], "series": "", "publisher": "", "tags": []}
    of = lambda a, b: [(k["old"], k["new"]) for k in _lessons({**was, **a}, {**was, **b})]  # noqa: E731
    assert of({"authors": ["A Pell and B Ferris"]}, {"authors": ["A Pell", "B Ferris"]}) == [("A Pell and B Ferris", ["A Pell", "B Ferris"])]
    assert of({"authors": ["Unknown"]}, {"authors": ["A Pell"]}) == []  # many different people
    assert of({"authors": ["A", "B"]}, {"authors": ["C"]}) == [] and of({"authors": ["A"]}, {"authors": []}) == []
    assert of({}, {"authors": ["A"], "series": "S", "tags": ["t"]}) == [] and of({"series": "S"}, {}) == []
    assert of({"tags": ["a"]}, {"tags": ["b", "c"]}) == []  # no telling what became of it
    assert _lessons({}, {**was, "tags": ["b"]}) == [] and _lessons({"tags": 5, "authors": [None]}, was) == []


def test_rules_for_new_books(bench):
    a, b = add(bench, "Alder", "R.W Harrow"), add(bench, "Birch", "R.W Harrow")
    (lesson,) = correct(bench, a, authors=["R. W. Harrow"])
    done = teach(bench, lesson, [], remember=True)
    assert done["changed"] == 0 and [r["old"] for r in bench.web.get("/api/ideas/teach/rules")["rules"]] == ["R.W Harrow"]
    c = add(bench, "Cedar", "R.W Harrow")
    bench.web.get("/api/books")
    bench.done()
    assert bench.lib.book(c)["authors"] == ["R. W. Harrow"] and bench.lib.book(b)["authors"] == ["R.W Harrow"]  # it was left alone
    bench.lib.update(c, {"authors": ["R.W Harrow"]})  # the person's own choice stands
    bench.web.get("/api/books")
    bench.done()
    assert bench.lib.book(c)["authors"] == ["R.W Harrow"]
    (back,) = correct(bench, a, authors=["R.W Harrow"]) or [{"field": "authors", "old": "R. W. Harrow", "new": ["R.W Harrow"]}]
    teach(bench, back, [], remember=True)  # the opposite rule takes the first one's place
    (rule,) = bench.web.get("/api/ideas/teach/rules")["rules"]
    assert rule["new"] == ["R.W Harrow"]
    assert bench.web.delete(f"/api/ideas/teach/rules/{rule['n']}")["rules"] == []
    assert bench.web.post(f"/api/ideas/teach/undo/{done['undo']}")["changed"] == 0


def test_names_that_changed_places_teach_nothing():
    of = lambda a, b: [(k["old"], k["new"]) for k in _lessons({"authors": a}, {"authors": b, "series": "", "publisher": "", "tags": []})]  # noqa: E731
    assert of(["Pell Anna", "Ferris Tom"], ["Tom Ferris", "Anna Pell"]) == []
    assert of(["Pell Anna", "Ferris Tom"], ["Anna Pell", "Tom Ferris"]) == [("Pell Anna", ["Anna Pell"]), ("Ferris Tom", ["Tom Ferris"])]
