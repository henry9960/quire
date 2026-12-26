"""Books with edges, walk-in categories, bedside, jackets, and teach it once."""
import sqlite3

import pytest
from bench import Bench, progress_file, story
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
    b = Bench(tmp_path, on=("edges", "walkin", "bedside", "jackets", "teach"))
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
    assert x(bench, book, "edges") == {"words": bench.s.text(book).words, "marks": []}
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


# -- walk-in categories -------------------------------------------------------------------
def shelves(bench, **args):
    return bench.web.get("/api/ideas/walkin/shelves", query_string={"sort": "title", "desc": 0, **args})


def test_walk_in(bench):
    a, b, c, d = (add(bench, t) for t in ("Alder", "Birch", "Cedar", "Dogwood"))
    bench.lib.set_cover(c, png())
    new = bench.lib.save_category
    assert [s["name"] for s in shelves(bench)["shelves"]] == ["Not in a category"]
    fiction, trees = new(None, "Fiction", "blue", None), new(None, "Trees", "green", None)
    crime, old = new(None, "Crime", "red", fiction), new(None, "Old crime", "grey", None)
    new(old, "Old crime", "grey", crime)
    empty = new(None, "Empty", "pink", fiction)
    for shelf, books in ((fiction, [a]), (trees, [a, b]), (crime, [b]), (old, [c])):
        bench.lib.shelve(shelf, books)
    found = shelves(bench)
    assert [(s["name"], s["books"], s["total"]) for s in found["shelves"]] == [
        ("Fiction", [a], 1), ("Trees", [a, b], 2), ("Not in a category", [d], 1)]
    assert [(f["name"], f["count"]) for f in found["shelves"][0]["folders"]] == [("Crime", 2), ("Empty", 0)]
    assert [k["id"] for k in next(x for x in bench.lib.categories() if x["id"] == crime)["books"]] == [c, b]  # the one with a cover first
    books = {k["id"]: k for k in found["books"]}
    assert set(books) == {a, b, d} and len(found["books"]) == 3 and books[a]["x"]["edges"]["words"]  # ready for app.card
    assert [s["books"] for s in shelves(bench, desc=1)["shelves"]][1] == [b, a]
    (one,) = shelves(bench, category=fiction)["shelves"]
    assert one["books"] == [a] and [f["id"] for f in one["folders"]] == [crime, empty]
    assert shelves(bench, category=999)["shelves"] == []

    bench.web.put("/api/ideas/walkin/order", json={"ids": [trees, fiction, 999]})
    bench.web.put("/api/ideas/walkin/order", json={"ids": [empty, crime]})
    found = shelves(bench)["shelves"]
    assert [s["name"] for s in found] == ["Trees", "Fiction", "Not in a category"] and [f["name"] for f in found[1]["folders"]] == ["Empty", "Crime"]
    new(None, "Animals", "blue", None)  # a new one goes to the end, whatever it's called
    bench.lib.delete_category(trees)
    assert [s["name"] for s in shelves(bench)["shelves"]] == ["Fiction", "Animals", "Not in a category"]
    bench.web.put("/api/ideas/walkin/order", json={"ids": "no"}, expect=400)


def test_long_shelves(bench):
    a = add(bench, "Alder")
    with bench.lib.tx() as db:
        columns = [r[1] for r in db.execute("PRAGMA table_info(books)")][1:]
        for n in range(3000):
            values = ",".join("?" if k == "uuid" else k for k in columns)
            db.execute(f"INSERT INTO books({','.join(columns)}) SELECT {values} FROM books WHERE id=?", (f"{n}", a))
    ids = bench.lib.ids()
    shelf = bench.lib.save_category(None, "Many", "blue", None)
    bench.lib.shelve(shelf, ids[:1000])
    found = shelves(bench)["shelves"]
    assert [(len(s["books"]), s["total"]) for s in found] == [(12, 1000), (60, 2001)]
    assert len(shelves(bench, room=180)["shelves"][1]["books"]) == 180


# -- bedside ------------------------------------------------------------------------------
def test_bedside(bench):
    books = [add(bench, t) for t in ("Alder", "Birch", "Cedar", "Dogwood")]
    at = f"/api/ideas/bedside/{bench.device}"
    bench.send(*books[:3])
    (bench.kindle / "documents" / "Someone else's.azw3").write_bytes(b"x" * 100)
    bench.read_to(books[0], "The storm went on through night number 7,")
    path = bench.file_of(books[0])
    (path.with_suffix(".sdr") / f"{path.stem}.azw3r").write_bytes(b"highlights as the Kindle keeps them")
    left = {p.name: p.read_bytes() for p in path.with_suffix(".sdr").iterdir()}
    bench.mark("Alder", "Ada Quill", "Mr Ferris kept the key on a string.")
    now = bench.web.get(at)
    assert now["places"] == 3 and now["others"] == 1 and {f["book"]["title"] for f in now["books"]} == {"Alder", "Birch", "Cedar"}
    home = [{k: f[k] for k in ("id", "name")} for f in now["books"] if f["book"]["id"] == books[0]]

    job = bench.web.post(f"{at}/bring", json={"book": books[3], "home": home}, expect=202)["job"]
    (result,) = bench.done(bench.s.jobs.get(job["id"]))
    assert result["title"] == "Dogwood" and result["message"] == "Alder went home"
    assert {f["book"]["title"] for f in bench.web.get(at)["books"]} == {"Birch", "Cedar", "Dogwood"}
    assert not path.exists() and not path.with_suffix(".sdr").exists() and (bench.kindle / "documents" / "Someone else's.azw3").exists()
    assert len(bench.lib.clippings(books[0])) == 1 and bench.lib.kindle(books[0])["percent"] > 50

    bench.send(books[0])  # back again, by any way of sending
    assert {p.name: p.read_bytes() for p in path.with_suffix(".sdr").iterdir()} == left
    bench.sync()
    assert bench.s.text(books[0]).passages[bench.s.here(books[0])].text.startswith("The storm went on through night number 7,")


def test_bedside_after_a_change(bench):
    """The records follow a new name, never go to a different text, and never replace newer ones."""
    book, at = add(bench, "Alder"), f"/api/ideas/bedside/{bench.device}"

    def go_home():
        home = [{k: f[k] for k in ("id", "name")} for f in bench.web.get(at)["books"]]
        return bench.done(bench.s.jobs.get(bench.web.post(f"{at}/home", json={"home": home}, expect=202)["job"]["id"]))
    bench.send(book)
    bench.read_to(book, 40)
    assert go_home()[0]["title"] == "Alder" and not bench.files()
    bench.lib.update(book, {"title": "Alder and Ash"})
    bench.send(book)
    now = bench.file_of(book)
    assert now.stem.startswith("Alder and Ash") and [p.name for p in now.with_suffix(".sdr").iterdir()] == [f"{now.stem}.azw3f"]
    newer = progress_file(9, 9, bench.clock + 5)
    (now.with_suffix(".sdr") / f"{now.stem}.azw3f").write_bytes(newer)
    bench.send(book)
    assert (now.with_suffix(".sdr") / f"{now.stem}.azw3f").read_bytes() == newer
    go_home()
    bench.lib.add_format(book, story(bench.tmp / "new.epub", SCENES[:2], "Alder and Ash"), "epub")
    bench.send(book)
    assert not bench.file_of(book).with_suffix(".sdr").exists()


def test_nothing_leaves_by_mistake(bench):
    book, at = add(bench, "Alder"), f"/api/ideas/bedside/{bench.device}"
    bench.send(book)
    stranger = bench.kindle / "documents" / "Someone else's.azw3"
    stranger.write_bytes(b"x" * 100)

    def home(*files):
        job = bench.s.jobs.get(bench.web.post(f"{at}/home", json={"home": list(files)}, expect=202)["job"]["id"])
        while job.state in ("waiting", "running"):
            pass
        return job
    (r,) = home({"id": "documents/Someone else's.azw3", "name": stranger.name}).results
    assert not r["ok"] and "isn't in your library" in r["message"] and stranger.exists()
    (r,) = home({"id": "documents/gone.azw3", "name": "gone.azw3"}).results
    assert not r["ok"]
    mine = {k: bench.web.get(at)["books"][0][k] for k in ("id", "name")}
    real, bench.lib.add_clippings = bench.lib.add_clippings, lambda *_: (_ for _ in ()).throw(sqlite3.OperationalError("disk full"))
    job = home(mine)
    bench.lib.add_clippings = real
    assert job.state == "failed" and "nothing was changed" in job.error and bench.file_of(book).exists()
    bench.web.post(f"{at}/home", json={"home": []}, expect=400)
    bench.web.post(f"{at}/bring", json={"home": []}, expect=400)
    bench.web.get("/api/ideas/bedside/nothing", expect=400)


def sent_home(bench, *files):
    """Send these home, or every book on the Kindle. Returns the job when it's over."""
    at = f"/api/ideas/bedside/{bench.device}"
    home = [{k: f[k] for k in ("id", "name")} for f in files or bench.web.get(at)["books"]]
    job = bench.s.jobs.get(bench.web.post(f"{at}/home", json={"home": home}, expect=202)["job"]["id"])
    bench.done()
    return job


def test_an_old_place_goes_back_only_once(bench):
    book = add(bench, "Alder")
    bench.send(book)
    bench.read_to(book, 30)
    sent_home(bench)
    kept = bench.s.ideas.all["bedside"].kept / f"{book}.zip"
    device = type(bench.s.devices.call(bench.device, lambda d: d))
    real, device.put_sidecars = device.put_sidecars, lambda *_: None  # nothing arrives
    try:
        bench.send(book)
    finally:
        device.put_sidecars = real
    assert kept.is_file()
    bench.send(book)
    records = bench.file_of(book).with_suffix(".sdr")
    assert records.is_dir() and not kept.exists()
    bench.read_to(book, 80)
    bench.sync()
    path = bench.file_of(book)
    bench.done(bench.s.delete_from_device(bench.device, [{"id": path.relative_to(bench.kindle).as_posix(), "name": path.name}]))
    bench.send(book)
    assert not records.exists()  # the place at 30% is out of date


def test_two_copies_go_home(bench):
    """The one read last is the one whose place is kept, whichever leaves first."""
    book = add(bench, "Alder")
    bench.send(book)
    bench.read_to(book, 60)
    mine = bench.file_of(book)
    left = (mine.with_suffix(".sdr") / f"{mine.stem}.azw3f").read_bytes()
    other = mine.with_name("Alder - Ada Quill.azw3")
    other.write_bytes(mine.read_bytes())
    other.with_suffix(".sdr").mkdir()
    (other.with_suffix(".sdr") / f"{other.stem}.azw3f").write_bytes(progress_file(5, 5, bench.clock - 5000))
    files = bench.web.get(f"/api/ideas/bedside/{bench.device}")["books"]
    assert len(sent_home(bench, *sorted(files, key=lambda f: not f["sent"])).results) == 2 and not bench.files()
    bench.send(book)
    assert (mine.with_suffix(".sdr") / f"{mine.stem}.azw3f").read_bytes() == left


def test_a_book_that_could_not_come_back_stays(bench):
    book = add(bench, "Alder")
    with bench.lib.tx() as db:
        db.execute("UPDATE files SET drm=1 WHERE book=?", (book,))
    bought = bench.kindle / "documents" / "Alder - Ada Quill.azw3"
    bought.write_bytes(b"x" * 100)
    assert "couldn't come back" in sent_home(bench).results[0]["message"] and bought.exists()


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


def test_books_added_while_it_was_off_are_left_alone(bench):
    a = add(bench, "Alder", "R.W Harrow")
    b = add(bench, "Birch", "R.W Harrow")
    (lesson,) = correct(bench, a, authors=["R. W. Harrow"])
    teach(bench, lesson, [], remember=True)
    bench.s.ideas.turn("teach", False)
    c = add(bench, "Cedar", "R.W Harrow")
    bench.s.ideas.turn("teach", True)
    d = add(bench, "Dogwood", "R.W Harrow")
    bench.web.get("/api/books")
    bench.done()
    assert [bench.lib.book(i)["authors"][0] for i in (b, c, d)] == ["R.W Harrow", "R.W Harrow", "R. W. Harrow"]


def test_names_that_changed_places_teach_nothing():
    of = lambda a, b: [(k["old"], k["new"]) for k in _lessons({"authors": a}, {"authors": b, "series": "", "publisher": "", "tags": []})]  # noqa: E731
    assert of(["Pell Anna", "Ferris Tom"], ["Tom Ferris", "Anna Pell"]) == []
    assert of(["Pell Anna", "Ferris Tom"], ["Anna Pell", "Tom Ferris"]) == [("Pell Anna", ["Anna Pell"]), ("Ferris Tom", ["Tom Ferris"])]
