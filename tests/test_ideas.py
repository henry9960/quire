"""The shared parts under the ideas."""
import os
import sqlite3
import time
import zipfile
from pathlib import Path

import pytest
from bench import Bench, story
from helpers import spoil

from quire import booktext, clippings, ideas, sidecar
from quire.devices import base
from quire.devices.manager import DeviceManager
from quire.devices.storage import StorageDevice
from quire.dressing import Dressing
from quire.epub import Epub, parse_html, write_metadata
from quire.library import OWN, Library
from quire.mobi_read import MobiFile, faulty
from quire.service import Service
from quire.util import QuireError

SCENES = [("One", ["The lamp room smelled of oil. Mr Ferris kept the key.", "Nobody went up after dark.", "<p>She <i>counted</i> the steps:<br/>ninety-one.</p>"]),
          ("Two", ["Anna Pell came on the Tuesday boat.", "The lamp room smelled of oil. Mr Ferris kept quiet.", "She asked for the key and he laughed."]),
          ("Three", [f"The storm went on through night number {n}, and the light turned." for n in range(40)])]


class Adds(ideas.Idea):
    key, label, studies, ready = "adds", "Adds", True, False

    def __init__(self, service):
        super().__init__(service)
        self.seen, self.told, self.went = [], [], []

    def study(self, book_id, text):
        self.seen.append((book_id, text.words))

    def dress(self, book, text, dressing):
        dressing.toc[0].title = "One, 1 min"
        page = dressing.new_page("extra", "<h1>Extra</h1><p id='x'>Added by Quire.</p>", "Extra")
        for p in dressing.tree(dressing.parts[0]).iter("p"):
            p.append(p.makeelement("a", {"href": dressing.link(dressing.parts[0], page, "x")}))
            p[-1].text = "more"
            break
        dressing.styles.append("p { margin: 7px }")

    def answered(self, small, answers, sync):
        self.told += [(small.slot, small.data, a.kind, a.text) for a in answers]
        sync.say("Thanks.")

    def sent(self, device_id, book, name, path):
        self.went.append((book["id"], name))


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    b.idea = Adds(b.s)
    b.s.ideas.all["adds"] = b.idea
    yield b
    b.close()


def test_text(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    text = bench.s.text(book)
    assert [c.title for c in text.chapters] == ["One", "Two", "Three"] and text.passages[3].text == "She counted the steps: ninety-one."
    assert text.chapter(5).title == "Two" and text.chapter_end(text.chapters[0]) == 4
    twice = "The lamp room smelled of oil."
    assert text.find(twice).start == 1 and text.find(twice, near=20).start == 6
    assert text.find("smelled of oil, MR FERRIS kept the key! nobody").end == 2  # over two paragraphs, other marks
    assert text.find("not in the book at all") is None
    assert text.at(text.percent(9)) == 9 and text.percent(0) == 0 and text.at(100) == len(text.passages) - 1
    assert bench.s.text(book) is text
    bench.s._texts.clear()
    assert bench.s.text(book).passages == text.passages  # kept on disk


def test_studying(bench):
    book, web = bench.add(story(bench.tmp / "a.epub", SCENES)), bench.client()
    assert not bench.idea.seen
    bench.turn("adds", True)
    assert "adds" in {b["key"] for b in web.get("/api/ideas")["built"]}
    bench.done()
    assert bench.idea.seen == [(book, bench.s.text(book).words)]
    bench.s.study()
    bench.done()
    assert len(bench.idea.seen) == 1  # only once


def test_dressed_copy(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.send(book)
    first = bench.file_of(book).read_bytes()
    shown = bench.shown(bench.file_of(book))
    assert "Added by Quire." in shown and "kindle:pos:fid" in shown and bench.idea.went[0][0] == book
    bench.read_to(book, "The storm went on through night number 7,")
    bench.sync()
    assert bench.s.text(book).passages[bench.s.here(book)].text.startswith("The storm went on through night number 7,")
    bench.turn("adds", False)
    bench.send(book)
    assert bench.file_of(book).read_bytes() == first  # the same file again, so the place still fits


def test_a_faulty_dressed_copy_isnt_sent_again(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.send(book)
    (kept,) = bench.s.kept.glob("*.azw3")
    for file in (kept, bench.file_of(book)):
        file.write_bytes(spoil(file.read_bytes()))
    assert faulty(bench.file_of(book))
    bench.send(book)
    assert not faulty(bench.file_of(book)) and "Added by Quire." in bench.shown(bench.file_of(book))


def test_a_book_already_there_is_left_plain(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.send(book)
    first = bench.file_of(book).read_bytes()
    bench.turn("adds", True)
    bench.send(book)
    assert bench.file_of(book).read_bytes() == first


def test_small_books(bench):
    small = bench.s.small
    bench.turn("adds", True)
    small.make("adds", "ask", "A question", [("", "<p>Pick <b>one</b>.</p>"), ("Two", "<p>Or this.</p>")], {"n": 5})
    bench.sync()
    assert list(bench.files()) == ["A question - Quire.azw3"] and small.of("adds")[0].state == "sent"
    listed = bench.s.device_books(bench.device)
    assert listed[0]["small"] and not listed[0]["book"]
    bench.mark("A question", "Quire", "Pick one", note="yes")
    said = bench.sync()
    assert said["highlights"] == 0 and said["said"] == ["Thanks."] and not bench.lib.clippings()
    assert bench.idea.told == [("ask", {"n": 5}, "highlight", "Pick one"), ("ask", {"n": 5}, "note", "yes")]
    assert bench.sync()["said"] == []  # told once
    small.make("adds", "ask", "Another question", [("", "<p>Again.</p>")])
    bench.sync()
    assert list(bench.files()) == ["Another question - Quire.azw3"]  # one book for each slot
    small.remove(small.of("adds")[0].id)
    bench.sync()
    assert not bench.files() and not small.of("adds")


def test_a_small_book_from_an_earlier_library(bench):
    """After Quire is installed afresh, old answers on the Kindle belong to a book it no longer knows."""
    bench.turn("adds", True)
    bench.mark("A question", "Quire", "An old answer")
    bench.s.small.make("adds", "ask", "A question", [("", "<p>Pick one.</p>")])
    for _ in range(2):
        assert bench.sync()["said"] == []
    bench.mark("A question", "Quire", "Pick one")
    bench.sync()
    assert [t[3] for t in bench.idea.told] == ["Pick one"]


def test_the_place_in_text_with_furigana():
    raw = "<p>x</p><p><ruby>小説<rp>(</rp><rt>しょうせつ</rt><rp>)</rp></ruby>を読む</p>".encode()
    assert sidecar.letters_at(raw, 8, "utf-8") == "小説を読む"


def test_notes_go_with_their_highlights(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.mark("The Lamp Room", "Ada Quill", "She asked for the key", note="who?")
    bench.mark("The Lamp Room", "Ada Quill", "Nobody went up after dark.")
    bench.sync()
    (a, b) = bench.s.highlights(book)
    assert (a["note"], a["chapter"], b["note"], b["chapter"]) == ("who?", "Two", "", "One")
    c = lambda i, kind, loc, text: {"id": i, "kind": kind, "location": loc, "page": "", "text": text}  # noqa: E731
    rows = clippings.paired([c(1, "highlight", "1201-3", "a"), c(2, "note", "1203", "old"), c(3, "note", "1203", "new"), c(4, "note", "9", "alone")])
    assert [(r["text"], r["note"], r["at"]) for r in rows] == [("", "alone", (9, 9)), ("a", "new", (1201, 1203))]


def test_a_highlight_opens_the_book_at_its_words(bench):
    """Also when the words come up more than once, from the note written on them, and when they can't be found."""
    scenes = [("One", ["She turned the key slowly.", "Nobody went up after dark."]), ("Two", ["Filler, \u201cof a sort\u201d. " * 40, "She turned the key slowly.", "The end of it."])]
    book, web = bench.add(story(bench.tmp / "a.epub", scenes)), bench.client()
    bench.mark("The Lamp Room", "Ada Quill", "Nobody went up after dark.", note="why?")
    bench.mark("The Lamp Room", "Ada Quill", "Words that this copy does not have.")
    bench.mark("Another Book", "Someone Else", "Not in the library.")
    bench.sync()
    ids = {c["text"]: c["id"] for c in web.get("/api/clippings")["clippings"]}
    spine = web.get(f"/api/read/{book}")["spine"]

    def at(to):
        page = web.get(spine[to["spine"]]).data
        shown = sidecar.letters("".join(parse_html(page).xpath("//*[local-name()='body']//text()")))
        return shown[to["letters"]:][:to["length"]]
    for text in ("Nobody went up after dark.", "why?"):
        to = web.get(f"/api/clippings/{ids[text]}/place")
        assert to["book"] == book and at(to) == "Nobodywentupafterdark"
    pages = web.get(f"/api/books/{book}/clippings/pages")
    assert pages == {str(ids[t]): {"page": 1, "about": True} for t in ("Nobody went up after dark.", "why?")}
    lost = web.get(f"/api/clippings/{ids['Words that this copy does not have.']}/place")
    assert set(lost) == {"book", "percent"}
    web.get(f"/api/clippings/{ids['Not in the library.']}/place", expect=400)
    web.get("/api/clippings/999999/place", expect=400)
    # The second of two places with the same words, going by its location.
    bench.at = 24
    bench.mark("The Lamp Room", "Ada Quill", "She turned the key slowly.")
    bench.sync()
    ids = {c["text"]: c["id"] for c in web.get("/api/clippings")["clippings"]}
    to = web.get(f"/api/clippings/{ids['She turned the key slowly.']}/place")
    assert at(to) == "Sheturnedthekeyslowly" and to["letters"] > 200
    assert sidecar.stretch("One two. One two.", "ONE TWO", 5) == (6, 6) and sidecar.stretch("abc", "", 0) is None


def test_a_broken_idea_stops_nothing(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.idea.dress = bench.idea.synced = bench.idea.extra = lambda *_: 1 / 0
    bench.turn("adds", True)
    bench.send(book)
    bench.read_to(book, 50)
    assert bench.sync()["books"] == 1 and bench.client().get("/api/books")["total"] == 1


def test_what_is_part_of_quire(tmp_path):
    """Whatever an older version saved about switches."""
    lib = Library(tmp_path / "lib")
    lib.set_setting("switches", {"edges": False, "frost": False, "sealed": True})
    s = Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
    try:
        view = s.ideas.view()
        assert {b["key"] for b in view["later"]} == {"sealed"} and not s.ideas.on("sealed")
        assert {b["key"] for b in view["built"]} == {"edges", "jackets", "pdf", "samepage", "stops", "teach", "wayback", "whois", "midnight", "frost",
                                                     "zipped", "clipped", "faces", "ledger", "paper", "mouth", "sidesearch"}
        assert all(s.ideas.on(b["key"]) for b in view["built"])
    finally:
        s.close()


def test_every_idea_is_described(bench):
    files = {p.stem for p in Path(ideas.__file__).parent.glob("*.py") if p.name[0] != "_"}
    assert set(bench.s.ideas.modules) == files  # one that can't start is left out and only logged
    for i in bench.s.ideas.all.values():
        assert i.key and i.label and (i.key == "adds" or i.what.endswith("."))
    assert base.TAG.search("A question - Quire.azw3") is None


def text_there(bench, book):
    return bench.shown(bench.file_of(book))


def test_new_details_keep_the_added_text(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.send(book)
    first = text_there(bench, book)
    assert "Added by Quire." in first
    bench.lib.update(book, {"title": "The Lantern Room", "status": "reading"})
    bench.send(book)
    (path,) = bench.files().values()
    assert bench.shown(path) == first and MobiFile(path).metadata(False).title == "The Lantern Room"
    bench.read_to(book, "The storm went on through night number 7,")
    bench.sync()
    assert bench.s.text(book).passages[bench.s.here(book)].text.startswith("The storm went on through night number 7,")
    bench.lib.update(book, {"rating": 3})
    bench.send(book)
    assert text_there(bench, book) == first


def test_a_new_first_copy_follows_what_is_on(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.send(book)
    bench.file_of(book).unlink()
    bench.turn("adds", False)
    bench.send(book)
    assert "Added by Quire." not in text_there(bench, book)


def test_half_an_addition_is_left_out(bench):
    class Half(ideas.Idea):
        key, label = "half", "half"

        def dress(self, book, text, dressing):
            next(dressing.tree(dressing.parts[0]).iter("p")).text = "RUINED"
            raise KeyError("half-way")
    bench.s.ideas.all = {"half": Half(bench.s), **bench.s.ideas.all}
    bench.turn("half", True)
    bench.turn("adds", True)
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.send(book)
    assert "RUINED" not in text_there(bench, book) and "Added by Quire." in text_there(bench, book)


def test_a_book_still_goes_when_adding_to_it_fails(bench, monkeypatch):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.idea.dress = lambda book, text, dressing: dressing.styles.append(5) or setattr(dressing, "changed", True)
    bench.send(book)
    assert "Nobody went up after dark." in text_there(bench, book)
    bench.file_of(book).unlink()

    def unreadable(_):
        raise QuireError("Its text can't be read.")
    monkeypatch.setattr(bench.s, "text", unreadable)
    bench.send(book)
    assert bench.file_of(book)


def test_a_sync_that_stops_half_way(bench, monkeypatch):
    one, two = bench.add(story(bench.tmp / "a.epub", SCENES)), bench.add(story(bench.tmp / "b.epub", SCENES, title="Zed"))
    seen, reads = [], []
    bench.idea.synced = lambda sync: seen.append(([c["text"] for c in sync.new], sorted(sync.moved)))
    bench.turn("adds", True)
    bench.send(one, two)
    bench.mark("The Lamp Room", "Ada Quill", "Nobody went up after dark.")
    bench.read_to(one, 30)
    bench.read_to(two, 40)
    real = StorageDevice.reading

    def unplugged(self, file):
        reads.append(file)
        if len(reads) == 2:
            raise QuireError("It was unplugged.")
        return real(self, file)
    monkeypatch.setattr(StorageDevice, "reading", unplugged)
    job = bench.s.sync(bench.device)
    bench.done()
    assert job.state == "failed" and not seen
    assert bench.sync()["highlights"] == 1 and seen == [(["Nobody went up after dark."], [one, two])]
    bench.sync()
    assert seen[1:] == [([], [])]


def test_one_small_book_never_holds_up_another(bench, monkeypatch):
    small, real, refuse = bench.s.small, StorageDevice.send, ["First"]
    bench.turn("adds", True)
    for title in ("First", "Second"):
        small.make("adds", title, title, [("", "<p>Hello.</p>")])

    def send(self, source, name, progress):
        if refuse and name.startswith(refuse[0]):
            raise QuireError("No room.")
        real(self, source, name, progress)
    monkeypatch.setattr(StorageDevice, "send", send)
    bench.sync()
    assert list(bench.files()) == ["Second - Quire.azw3"]
    refuse.clear()
    bench.sync()
    assert len(bench.files()) == 2


def test_a_small_book_replaced_on_its_way(bench, monkeypatch):
    small, real = bench.s.small, StorageDevice.send
    bench.turn("adds", True)
    small.make("adds", "ask", "Older", [("", "<p>Hello.</p>")])

    def send(self, source, name, progress):
        real(self, source, name, progress)
        if name.startswith("Older"):
            small.make("adds", "ask", "Newer", [("", "<p>Hello.</p>")])
    monkeypatch.setattr(StorageDevice, "send", send)
    bench.sync()
    bench.sync()
    assert list(bench.files()) == ["Newer - Quire.azw3"] and [s.title for s in small.of("adds")] == ["Newer"]


def test_a_small_book_leaves_the_kindle_it_is_on(bench):
    small = bench.s.small
    bench.turn("adds", True)
    made = small.make("adds", "ask", "A question", [("", "<p>Hello.</p>")])
    bench.sync()
    other = bench.tmp / "Other"
    for part in ("documents", "system/thumbnails"):
        (other / part).mkdir(parents=True)
    small.remove(made.id)
    bench.lib.set_setting("folders", [str(other)])
    bench.s.devices.rescan()
    bench.done()  # the other Kindle was synced
    assert bench.files() and small.get(made.id).state == "leaving"
    bench.lib.set_setting("folders", [str(bench.kindle)])
    bench.s.devices.rescan()
    bench.done()
    assert not bench.files() and small.get(made.id).state == "gone"


def test_a_small_book_from_an_idea_that_was_taken_out(bench):
    bench.s.small.make("removed", "a", "Left over", [("", "<p>Hello.</p>")])
    bench.sync()
    assert not bench.files() and not bench.s.small.waiting()


def test_small_books_with_nearly_the_same_name(bench):
    bench.s.small.make("adds", "a", "Very " * 20 + "long", [("", "<p>Hello.</p>")])
    with pytest.raises(QuireError, match="already"):  # the file on the Kindle would have the same name
        bench.s.small.make("adds", "b", "Very " * 20 + "short", [("", "<p>Hello.</p>")])


def test_a_small_book_copied_to_the_library(bench):
    bench.turn("adds", True)
    bench.s.small.make("adds", "ask", "A question", [("", "<p>Hello.</p>")])
    bench.sync()
    (there,) = bench.s.device_books(bench.device)
    bench.done(bench.s.import_from_device(bench.device, [there]))
    (there,) = bench.s.device_books(bench.device)
    assert there["small"] and not there["book"]


def test_deleting_and_restoring_keeps_what_ideas_know(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.turn("adds", True)
    bench.send(book)
    first = text_there(bench, book)
    bench.read_to(book, 30)
    bench.sync()
    with bench.lib.tx() as db:
        db.execute("INSERT INTO wayback VALUES(?,30,'2026-12-01')", (book,))
        for table, column, above in (("parents", "book", "books"), ("children", "parent", "parents")):
            db.execute(f"CREATE TABLE {table}(id INTEGER PRIMARY KEY, {column} INTEGER NOT NULL REFERENCES {above}(id) ON DELETE CASCADE)")
        db.execute("INSERT INTO parents VALUES(3,?)", (book,))
        db.execute("INSERT INTO children VALUES(4,3)")
    web, seen = bench.client(), len(bench.idea.seen)
    tokens = web.post("/api/books/delete", json={"ids": [book]})["tokens"]
    assert not bench.lib.db.execute("SELECT 1 FROM wayback").fetchone() and not bench.lib.reads(book)
    assert web.post("/api/trash/restore", json={"tokens": tokens})["ids"] == [book]
    bench.done()
    assert len(bench.lib.reads(book)) == 1 and len(bench.idea.seen) == seen + 1
    assert tuple(bench.lib.db.execute("SELECT * FROM wayback").fetchone()) == (book, 30, "2026-12-01")
    assert tuple(bench.lib.db.execute("SELECT * FROM children").fetchone()) == (4, 3)
    bench.send(book)
    assert text_there(bench, book) == first


@pytest.mark.parametrize("on", [True, False])
def test_everything_at_once(bench, caplog, on):
    bench.s.ideas.all.pop("adds")
    for i in bench.s.ideas.all.values():
        i.ready = on
    long = [(f"Chapter {c}", [f"{'Mr Ferris' if c in (0, 7) else 'Somebody'} walked past the lamp room on evening {c}-{n}, and the sullen wind "
                              "kept on with a fathom of rain behind it, over the wall and the grey water." for n in range(60)]) for c in range(8)]
    books = [bench.add(story(bench.tmp / "a.epub", long)), bench.add(story(bench.tmp / "b.epub", [("一", ["吾輩は猫である。名前はまだ無い。"] * 9)], "猫", "夏目", "ja")),
             bench.add(story(bench.tmp / "c.epub", [("", ["كان الحارس يصعد الدرج كل ليلة."] * 9)], "المصباح", "كاتب", "ar"))]
    (bench.tmp / "d.txt").write_text("One line.\n\nAnother line.", encoding="utf-8")
    books.append(bench.add(bench.tmp / "d.txt"))
    bench.send(*books)
    shown = text_there(bench, books[0])
    assert ("quire-whois" in shown) == on and ("quire-" in shown) == on
    bench.read_to(books[0], "Somebody walked past the lamp room on evening 5-5,")
    bench.read_to(books[1], 50)
    bench.mark("The Lamp Room", "Ada Quill", "sullen")
    bench.mark("猫", "夏目", "吾輩は猫である", note="who?")
    bench.mark("Not in the library", "Nobody", "Words from nowhere", note="why?")
    assert bench.sync()["books"] == 2
    bench.done()
    bench.sync()
    bench.done()
    assert bench.s.text(books[0]).passages[bench.s.here(books[0])].text.startswith("Somebody walked past the lamp room on evening 5-5,")
    web = bench.client()
    assert web.get("/api/books")["total"] == 4 and all(bool(b["x"]) <= on for b in web.get("/api/books")["books"])
    for book in books:
        web.get(f"/api/books/{book}")
    bench.send(*books)
    assert text_there(bench, books[0]) == shown
    assert not [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]


def test_a_library_from_before_the_ideas(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.send(book)
    bench.read_to(book, 30)
    bench.mark("The Lamp Room", "Ada Quill", "Nobody went up after dark.")
    bench.sync()
    bench.s.close()
    db = sqlite3.connect(bench.lib.private / "library.db")
    db.execute("DROP VIEW filed")
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall():
        if table not in OWN - {"studied"} | {"books", "settings", "categories"}:
            db.execute(f"DROP TABLE IF EXISTS {table}")
    db.execute("ALTER TABLE kindle DROP COLUMN words")
    db.commit()
    db.close()
    lib = bench.lib = Library(bench.lib.root)
    bench.s = Service(lib, devices=DeviceManager(lambda: lib.setting("folders", []), mtp=False, drives=False))
    bench.s.devices.rescan()
    bench.done()
    assert 29 < lib.kindle(book)["percent"] < 31 and len(lib.clippings(book)) == 1 and bench.s.here(book) is not None
    bench.read_to(book, 60)
    bench.sync()
    assert len(lib.reads(book)) == 1 and bench.client().get("/api/books")["total"] == 1


def test_kindle_files_outlive_other_leftovers(bench):
    old = time.time() - 60 * 86400
    for name in ("1-a.epub", "1-a.azw3"):
        (bench.s.cache / name).write_bytes(b"x")
        os.utime(bench.s.cache / name, (old, old))
    bench.s.close()
    lib = bench.lib = Library(bench.lib.root)
    bench.s = Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
    assert [p.name for p in bench.s.cache.glob("1-a.*")] == ["1-a.azw3"]  # without it, a place on the Kindle means little


def test_a_note_at_the_back_is_not_a_place(bench):
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.idea.dress = lambda book, text, dressing: dressing.new_page(
        "notes", '<h2 id="quire-back">Notes</h2><p>What they are.</p><div class="quire-note"><p>The first note.</p></div>', "Notes")
    bench.turn("adds", True)
    bench.send(book)
    bench.read_to(book, "The storm went on through night number 7,")
    bench.sync()
    was = bench.lib.kindle(book)
    bench.read_to(book, "The first note.")
    assert bench.sync()["books"] == 0
    assert bench.lib.kindle(book) == was and bench.lib.book(book)["status"] == "reading"
    bench.read_to(book, "The storm went on through night number 9,", furthest=100)
    bench.sync()
    now = bench.lib.kindle(book)
    assert was["percent"] < now["percent"] == now["furthest"] < 98
    bench.read_to(book, "What they are.")  # past the last page of the story
    bench.sync()
    assert bench.lib.book(book)["status"] == "read"


def test_leftovers_of_a_copy_that_was_being_made(bench):
    for name in ("abc.epub", "abc.azw3", "1-a-b.part", "1-a-b.azw3", "1-before.azw3"):
        (bench.s.kept / name).write_bytes(b"x")
    bench.s.close()
    lib = bench.lib = Library(bench.lib.root)
    bench.s = Service(lib, devices=DeviceManager(lambda: [], mtp=False, drives=False))
    assert sorted(p.name for p in bench.s.kept.iterdir()) == ["1-a-b.azw3", "1-before.azw3"]


def test_names_written_by_an_old_zip_tool(tmp_path):
    """They look garbled when read. A copy with other details, or with something added, still has every page."""
    path = story(tmp_path / "a.epub", SCENES)
    with zipfile.ZipFile(path) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace(b'"ch1.xhtml"', "\"caf\u00e9.xhtml\"".encode())
    files["OEBPS/cafXX.xhtml"] = files.pop("OEBPS/ch1.xhtml")
    with zipfile.ZipFile(path, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    path.write_bytes(path.read_bytes().replace(b"cafXX.xhtml", b"caf\xc3\xa9.xhtml"))
    with Epub(path) as book:
        write_metadata(path, tmp_path / "b.epub", book.metadata())
    dressing = Dressing(path)
    dressing.new_page("extra", "<p>More.</p>", "More")
    dressing.save(tmp_path / "c.epub")
    dressing.close()
    assert [len(booktext.read(p, "epub").parts) for p in (path, tmp_path / "b.epub", tmp_path / "c.epub")] == [3, 3, 4]


def test_a_damaged_pdf_has_no_text_but_stops_nothing(tmp_path):
    (tmp_path / "a.pdf").write_bytes(b"%PDF-1.4 and then nothing")
    with pytest.raises(QuireError, match="damaged or locked"):
        booktext.read(tmp_path / "a.pdf", "pdf")


def test_an_early_highlight_in_a_book_read_to_the_end(bench):
    """The only highlight isn't at the furthest place read. Its location says where it is."""
    book = bench.add(story(bench.tmp / "a.epub", SCENES))
    bench.send(book)
    bench.read_to(book, 98)
    bench.at = -9
    bench.mark("The Lamp Room", "Ada Quill", "The lamp room smelled of oil.")
    bench.sync()
    assert bench.s.highlights(book)[0]["chapter"] == "One"
