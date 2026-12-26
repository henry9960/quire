"""The ideas that look after books: records beside a book, the second copy, a new Kindle, and places that can't be right."""
import re
import sys
import time
from urllib.parse import unquote

import pytest
from bench import Bench, story

from quire.devices.base import SIDECAR_LIMIT
from quire.devices.storage import StorageDevice
from quire.ideas import _copy, copies
from quire.library import Library
from quire.util import QuireError

RECORDS = {"b.azw3f": b"place", "b.azw3r": b"", "deep/er/x.bin": bytes(range(256)) * 900}
UNSAFE = ["../x", "a/../../x", "/x", "", "a//b", "C:/x", "a\\..\\x", "..", ". ", "x:y", "a/b/c/d/e/f", "x."]


def there_and_back(d, book, other, tmp_path):
    """The records of one book, read, written beside another, and written over."""
    assert d.sidecars(other) == {}
    d.put_sidecars(other, {})
    assert d.sidecars(other) == {}
    d.put_sidecars(other, d.sidecars(book))
    assert d.sidecars(other) == RECORDS == d.sidecars(book)
    d.put_sidecars(other, {"b.azw3f": b"later"})
    assert d.sidecars(other) == {**RECORDS, "b.azw3f": b"later"} and d.sidecars(book) == RECORDS
    for name in UNSAFE:
        with pytest.raises(QuireError):
            d.put_sidecars(other, {"fine": b"1", name: b"x"})
    with pytest.raises(QuireError):
        d.put_sidecars(other, {"big": bytes(SIDECAR_LIMIT + 1)})
    assert "fine" not in d.sidecars(other)
    assert len(d.list_books()) == 2


def test_records_beside_a_book_on_a_drive(tmp_path):
    home = tmp_path / "k" / "documents" / "Quire"
    home.mkdir(parents=True)
    d = StorageDevice(tmp_path / "k", "Kindle", "kindle")
    for n in "bc":
        (home / f"{n}.azw3").write_bytes(b"book")
    for name, data in RECORDS.items():
        (home / "b.sdr" / name).parent.mkdir(parents=True, exist_ok=True)
        (home / "b.sdr" / name).write_bytes(data)
    (home / "b.sdr" / "huge").write_bytes(bytes(SIDECAR_LIMIT + 1))
    book, other = sorted(d.list_books(), key=lambda f: f.name)
    there_and_back(d, book, other, tmp_path)
    assert sorted(p.name for p in home.iterdir()) == ["b.azw3", "b.sdr", "c.azw3", "c.sdr"]
    plain = StorageDevice(tmp_path / "k", "Folder", "folder")
    assert plain.sidecars(plain.list_books()[0]) == {}
    with pytest.raises(QuireError):
        plain.put_sidecars(plain.list_books()[0], {"a": b"1"})


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_records_beside_a_book_over_mtp(tmp_path):
    from fake_mtp import Disk, connect

    from quire.devices.mtp import MtpKindle
    disk = Disk()
    d = MtpKindle("usb#vid_1949&pid_9981", "Kindle", connect(disk))
    (tmp_path / "b").write_bytes(b"book" * 1000)
    for n in "bc":
        d.send(tmp_path / "b", f"{n}.azw3", lambda _: None)
    home = next(n for n in disk.nodes.values() if n.name == "Quire")
    sdr = disk.add("b.sdr", home.id, folder=True)
    deep = disk.add("er", disk.add("deep", sdr.id, folder=True).id, folder=True)
    disk.add("b.azw3f", sdr.id, data=RECORDS["b.azw3f"])
    disk.add("b.azw3r", sdr.id, data=b"")
    disk.add("x.bin", deep.id, data=RECORDS["deep/er/x.bin"])
    disk.add("huge", sdr.id, data=bytes(SIDECAR_LIMIT + 1))
    book, other = sorted(d.list_books(), key=lambda f: f.name)
    there_and_back(d, book, other, tmp_path)
    assert len([n for n in disk.nodes.values() if n.name == "c.sdr"]) == 1
    assert len([n for n in disk.nodes.values() if n.name == "b.azw3f"]) == 2
    disk.fail_after = 0
    with pytest.raises(QuireError):
        d.put_sidecars(other, {"b.azw3f": b"cut short"})
    disk.fail_after = None
    assert disk.streams == 0 and d.sidecars(book) == RECORDS


# -- the ideas --------------------------------------------------------------------------
def chapters(names, words=2000):
    """A book with this many different words in each chapter."""
    return [(name, [" ".join(f"{name.split()[0].lower()}{n}x{i} lantern" for i in range(25)) + "." for n in range(words // 50)]) for name in names]


LONG = ["One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine", "Notes"]


@pytest.fixture
def bench(tmp_path):
    b = Bench(tmp_path)
    yield b
    b.close()


def later(bench, minutes):
    """The next page is turned this long after the last one."""
    bench.clock += minutes * 60_000 - 3_600_000


def place(bench, book):
    k = bench.lib.kindle(book)
    return round(k["percent"]) if k["percent"] is not None else None, round(k["furthest"]) if k["furthest"] is not None else None


def extra(bench, book, key):
    return bench.client().get(f"/api/books/{book}")["x"].get(key)


def test_a_jump_is_not_reading(bench):
    book, web = bench.add(story(bench.tmp / "a.epub", chapters(LONG, 6000))), bench.client()
    bench.s.ideas.turn("notme", True)
    bench.send(book)
    bench.read_to(book, "four5x0")
    bench.sync()
    was, words = place(bench, book), bench.lib.kindle_words(book)
    assert words.startswith("four5x0") and extra(bench, book, "notme") is None
    later(bench, 3)
    bench.read_to(book, "notes9x0")
    result = bench.sync()
    assert place(bench, book) == was and "jumped to" in result["said"][0]
    assert bench.lib.kindle_words(book) == words and bench.s.text(book).passages[bench.s.here(book)].text.startswith("four5x0")
    x = extra(bench, book, "notme")
    assert round(x["kept"]) == was[0] and x["said"] > 88
    assert bench.sync()["said"] == [] and place(bench, book) == was  # the same report again is no proof
    # Back on the old page: the peek is forgotten, though the Kindle still calls it the furthest page.
    later(bench, 2)
    bench.read_to(book, "four9x0", furthest=x["said"])
    bench.sync()
    assert place(bench, book)[1] < 40 and extra(bench, book, "notme") is None
    later(bench, 90)
    bench.read_to(book, "five90x0", furthest=x["said"])
    bench.sync()
    assert 40 < place(bench, book)[0] == place(bench, book)[1] < 50
    # Still at the end the next time, so they mean it.
    later(bench, 2)
    bench.read_to(book, "notes9x0")
    bench.sync()
    assert place(bench, book)[0] < 50
    later(bench, 1)
    bench.read_to(book, "notes30x0")
    bench.sync()
    assert place(bench, book)[0] > 90 and bench.lib.kindle_words(book).startswith("notes30x0")
    # Reading back is left alone.
    later(bench, 1)
    bench.read_to(book, "two5x0")
    bench.sync()
    assert place(bench, book)[0] < 20
    # And the person has the last word.
    later(bench, 1)
    bench.read_to(book, "notes9x0")
    bench.sync()
    assert place(bench, book)[0] < 20
    web.post(f"/api/ideas/notme/use/{book}", json={})
    assert place(bench, book)[0] > 88 and bench.lib.kindle_words(book).startswith("notes9x0") and bench.lib.reads(book)[-1]["percent"] > 88
    bench.sync()
    assert place(bench, book)[0] > 88 and extra(bench, book, "notme") is None
    web.post(f"/api/ideas/notme/use/{book}", json={}, expect=400)


def test_a_short_step_into_the_notes_or_a_look_at_the_end(bench):
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG, 6000)))
    bench.s.ideas.turn("notme", True)
    bench.send(book)
    bench.read_to(book, "nine9x0")
    bench.sync()
    was = place(bench, book)
    later(bench, 2)
    bench.read_to(book, "notes9x0")  # less than a fifth of the book, but behind its last chapter
    bench.sync()
    assert place(bench, book) == was and bench.s.text(book).passages[bench.s.here(book)].text.startswith("nine9x0")
    later(bench, 2)
    bench.read_to(book, "nine12x0", furthest=100)  # back again, and only the furthest page gives the look away
    bench.sync()
    assert place(bench, book)[0] == place(bench, book)[1] < 85
    bench.sync()
    assert place(bench, book)[1] < 85
    bench.s.ideas.turn("notme", False)
    bench.sync()
    assert place(bench, book)[1] == 100


def test_reading_on_is_reading(bench):
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG, 6000)))
    bench.s.ideas.turn("notme", True)
    bench.send(book)
    bench.read_to(book, "one5x0")
    bench.sync()
    for minutes, words in ((1, "one99x0"), (60, "four9x0"), (400, "nine9x0"), (30, "notes9x0")):
        later(bench, minutes)
        bench.read_to(book, words)
        bench.sync()
        assert bench.lib.kindle_words(book).startswith(words)
    later(bench, 1)
    bench.read_to(book, "notes99x0", furthest=100)
    bench.sync()
    assert place(bench, book) == (round(bench.lib.kindle(book)["percent"]), 100)


@pytest.mark.parametrize("names,words", [(["Only"], 3000), (["第一章 灯", "索引"], 4000)])
def test_jumps_in_odd_books(bench, names, words):
    book = bench.add(story(bench.tmp / "a.epub", chapters(names, words), language="ja"))
    bench.s.ideas.turn("notme", True)
    bench.send(book)
    bench.read_to(book, 5)
    bench.sync()
    later(bench, 1)
    bench.read_to(book, 70)
    bench.sync()
    assert place(bench, book)[0] < 10
    bench.lib.delete([book])
    bench.sync()


def soon(bench, minutes=3):
    """Set the Kindle's clock so that the next page is turned this long after now."""
    bench.clock = int(time.time() * 1000) + minutes * 60_000 - 3_600_000


def test_a_blank_book(bench):
    book, web = bench.add(story(bench.tmp / "a.epub", chapters(LONG))), bench.client()
    bench.s.ideas.turn("opened", True)
    bench.s.ideas.turn("notme", True)
    bench.send(book)
    soon(bench)
    bench.read_to(book, 100)
    assert "blank" in bench.sync()["said"][0]
    assert bench.lib.book(book)["status"] == "" and place(bench, book) == (None, None) and bench.s.here(book) is None
    assert web.get("/api/ideas/opened")["books"] == [{"id": book, "title": "The Lamp Room"}]
    assert extra(bench, book, "opened") == {"state": "asked"}
    bench.sync()
    bench.read_to(book, 100)  # tried again, still blank
    bench.sync()
    assert bench.lib.book(book)["status"] == "" and place(bench, book) == (None, None)
    web.post(f"/api/ideas/opened/{book}", json={"fine": False})
    assert extra(bench, book, "opened") == {"state": "blank"} and web.get("/api/ideas/opened")["books"] == []
    bench.read_to(book, 100)
    assert bench.sync()["said"] == [] and bench.lib.book(book)["status"] == ""
    bench.read_to(book, 12)  # it opened after all
    bench.sync()
    assert bench.lib.book(book)["status"] == "reading" and place(bench, book)[0] in (11, 12) and extra(bench, book, "opened") is None
    web.post(f"/api/ideas/opened/{book}", json={"fine": True}, expect=400)


def test_it_was_fine(bench):
    book, web = bench.add(story(bench.tmp / "a.epub", chapters(LONG))), bench.client()
    bench.s.ideas.turn("opened", True)
    bench.send(book)
    soon(bench)
    bench.read_to(book, 100)
    bench.sync()
    web.post(f"/api/ideas/opened/{book}", json={"fine": True})
    bench.sync()
    assert bench.lib.book(book)["status"] == ""  # it opened, but nobody read it in three minutes
    bench.send(book)
    bench.read_to(book, 100)
    assert bench.sync()["said"] == [] and bench.lib.book(book)["status"] == "read"


def test_books_read_to_the_end_are_not_asked_about(bench):
    bench.s.ideas.turn("opened", True)
    slow, before, known = (bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG), title=f"Book {n}")) for n in range(3))
    bench.send(slow, before, known)
    soon(bench, 600)
    bench.read_to(slow, 100)
    soon(bench, -600)
    bench.read_to(before, 100)
    soon(bench, 1)
    bench.read_to(known, 30)
    bench.sync()
    bench.read_to(known, 100)
    assert bench.sync()["said"] == []
    assert [bench.lib.book(b)["status"] for b in (slow, before, known)] == ["read"] * 3


# -- another Kindle -----------------------------------------------------------------------
def second_kindle(bench, name="New Kindle"):
    root = bench.tmp / name
    (root / "documents").mkdir(parents=True)
    (root / "system" / "thumbnails").mkdir(parents=True)
    bench.lib.set_setting("folders", [str(root)])
    old = bench.kindle, bench.device
    bench.kindle = root
    bench.s.devices.rescan()
    bench.device = bench.s.devices.list()[0]["id"]
    bench.done()
    return old


def test_a_new_kindle_gets_the_same_files_and_records(bench):
    bench.s.ideas.turn("samepage", True)
    lamp = bench.add(story(bench.tmp / "a.epub", chapters(LONG)))
    tide = bench.add(story(bench.tmp / "b.epub", chapters(LONG[:4]), title="Low Tide"))
    unread = bench.add(story(bench.tmp / "c.epub", chapters(LONG[:3]), title="Unread"))
    bench.send(lamp, tide, unread)
    for turn in range(8):
        bench.read_to(lamp, f"three{turn + 5}x0")
        bench.sync()
    bench.read_to(tide, 40)
    files = {b: bench.file_of(b).read_bytes() for b in (lamp, tide, unread)}
    beside = bench.file_of(lamp).with_suffix(".sdr")
    (beside / "deep").mkdir()
    (beside / "deep" / "more.azw3r").write_bytes(b"highlights")
    bench.read_to(lamp, "four5x0")
    bench.sync()
    count = lambda: bench.lib.db.execute("SELECT count(*) FROM samepage_records").fetchone()[0]  # noqa: E731
    assert count() == 6
    bench.sync()
    assert count() == 6 and bench.client().get(f"/api/ideas/samepage/{bench.device}")["books"] == []
    records = {p.relative_to(beside).as_posix(): p.read_bytes() for p in beside.rglob("*") if p.is_file()}
    # Edited since, and its other copies gone: the exact file still goes.
    bench.lib.update(lamp, {"title": "The Lantern Room"})
    for p in [*bench.s.cache.glob("*.azw3"), *bench.s.kept.glob("*.azw3")]:
        p.unlink()
    old, _ = second_kindle(bench)
    web = bench.client()
    offer = {b["book"]: b for b in web.get(f"/api/ideas/samepage/{bench.device}")["books"]}
    assert set(offer) == {lamp, tide, unread} and offer[lamp]["from"] == "Kindle" and offer[lamp]["records"] and not offer[unread]["records"]
    back = lambda **more: bench.done(bench.s.jobs.get(web.post(  # noqa: E731
        f"/api/ideas/samepage/{bench.device}", json={"records": True, **more}, expect=202)["job"]["id"]))
    back(books=[lamp, unread])
    assert bench.file_of(lamp).read_bytes() == files[lamp] and bench.file_of(lamp).name.startswith("The Lamp Room")
    now = bench.file_of(lamp).with_suffix(".sdr")
    assert {p.relative_to(now).as_posix(): p.read_bytes() for p in now.rglob("*") if p.is_file()} == records
    assert [b["book"] for b in web.get(f"/api/ideas/samepage/{bench.device}")["books"]] == [tide]
    # A page this Kindle already has is only replaced on request.
    (bench.kindle / "documents" / "Quire" / next(p.name for p in (old / "documents" / "Quire").glob("Low*.azw3"))).write_bytes(files[tide])
    bench.read_to(tide, 80)
    mine = next(bench.file_of(tide).with_suffix(".sdr").iterdir())
    was = mine.read_bytes()
    bench.sync()
    (row,) = web.get(f"/api/ideas/samepage/{bench.device}")["books"]
    assert row["there"] and row["page"]
    assert "left alone" in back(books=[tide])[0]["message"] and mine.read_bytes() == was
    back(books=[tide], over=[tide])
    assert mine.read_bytes() != was
    web.post(f"/api/ideas/samepage/{bench.device}/hide", json={})
    web.post(f"/api/ideas/samepage/{bench.device}", json={"books": []}, expect=400)


def test_books_sent_before_the_switch_and_odd_moments(bench):
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG)))
    lost = bench.add(story(bench.tmp / "b.epub", chapters(LONG[:4]), title="Lost"))
    bench.send(book, lost)
    bench.read_to(book, 30)
    for p in bench.s.cache.glob(f"{lost}-*.azw3"):
        p.unlink()  # Quire has no copy of this one, so it is fetched
    exact = bench.file_of(lost).read_bytes()
    bench.s.ideas.turn("samepage", True)
    bench.sync()
    idea = bench.s.ideas.all["samepage"]
    kept = {p.read_bytes() for p in idea.store.glob("*.book")}
    assert kept == {bench.file_of(book).read_bytes(), exact}
    # Taken off the Kindle by the person: not offered to the next one, and no longer kept.
    bench.file_of(lost).unlink()
    bench.sync()
    assert {p.read_bytes() for p in idea.store.glob("*.book")} == {bench.file_of(book).read_bytes()}
    # A Kindle that was reset gets its own books offered again.
    import shutil
    shutil.rmtree(bench.kindle / "documents" / "Quire")
    bench.sync()
    web = bench.client()
    assert [b["book"] for b in web.get(f"/api/ideas/samepage/{bench.device}")["books"]] == [book]
    next(idea.store.glob("*.book")).write_bytes(b"damaged")
    job = bench.s.jobs.get(web.post(f"/api/ideas/samepage/{bench.device}", json={"books": [book], "records": True}, expect=202)["job"]["id"])
    while job.state in ("waiting", "running"):
        time.sleep(.01)
    assert "damaged" in job.results[0]["message"] and not bench.files()
    bench.lib.delete([book])
    assert web.get(f"/api/ideas/samepage/{bench.device}")["books"] == []


# -- the second copy --------------------------------------------------------------------------
class Stick:
    """A pretend USB stick that can be pulled out, and come back under another letter."""
    def __init__(self, bench, monkeypatch):
        self.bench, self.tmp, self.root = bench, bench.tmp, bench.tmp / "E"
        self.root.mkdir()
        monkeypatch.setattr(copies, "LOOK", 3600)
        monkeypatch.setattr(_copy, "roots", lambda: [p for p in (self.tmp / "E", self.tmp / "F") if p.is_dir()])
        monkeypatch.setattr(_copy, "kind_of", lambda path, library: "stick")
        bench.s.ideas.turn("copies", True)
        self.idea, self.web = bench.s.ideas.all["copies"], bench.client()

    def choose(self, path=None, expect=202):
        return self.web.put("/api/ideas/copies", json={"path": str(path or self.root)}, expect=expect)

    def job(self, answer, ok=True):
        job = self.bench.s.jobs.get(answer["job"]["id"])
        while job.state in ("waiting", "running"):
            time.sleep(.01)
        assert (job.state == "done") is ok, job.error
        return job

    def again(self, ok=True):
        return self.job(self.web.post("/api/ideas/copies/now", json={}, expect=202), ok)

    def status(self):
        return self.web.get("/api/ideas/copies")

    def files(self):
        return {p.relative_to(self.copy).as_posix(): p for p in self.copy.rglob("*") if p.is_file()}

    @property
    def copy(self):
        return self.root / "Quire copy"

    def move(self, name):
        self.root = self.root.rename(self.tmp / name)

    def passed(self, days, *keys):
        """Let time go by."""
        from datetime import datetime, timedelta
        for k in keys or ("done", "checked"):
            self.idea._save(**{k: (datetime.fromisoformat(self.idea.state[k]) - timedelta(days=days)).isoformat()})


@pytest.fixture
def stick(bench, monkeypatch):
    return Stick(bench, monkeypatch)


def test_a_copy_of_everything(bench, stick):
    lamp = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3]), title="The <Lamp> Room & more"))
    bench.add(story(bench.tmp / "b.epub", chapters(LONG[:3]), title="灯台守", author="海野 十三", language="ja"))
    bench.mark("The <Lamp> Room & more", "Ada Quill", "one5x0 <b>lantern", note="Who & why?")
    bench.mark("A Lost Book", "Someone", "Nobody has this one.")
    bench.sync()
    assert not stick.status()["chosen"] and "no second copy" in stick.status()["line"]
    stick.job(stick.choose())
    s = stick.status()
    assert s["line"] == "Safe in 2 places. Checked today: every book opens, every note is there." and not s["warn"] and not s["troubles"]
    assert (s["books"], s["notes"]) == (2, 3)
    files = stick.files()
    assert sum(n.endswith(".epub") for n in files) == sum(n.endswith("cover.jpg") for n in files) == 2
    assert len([n for n in files if n.startswith("catalogues/")]) == 1
    html = files["index.html"].read_text("utf-8")
    assert "The &lt;Lamp&gt; Room &amp; more" in html and "one5x0 &lt;b&gt;lantern" in html
    assert "Who &amp; why?" in html and "Nobody has this one." in html
    links = [unquote(x) for x in re.findall(r'(?:href|src)="([^"]+)"', html)]
    assert len(links) == 4 and all((stick.copy / x).is_file() for x in links)
    # Nothing new: nothing is written again.
    was = {n: p.stat().st_mtime_ns for n, p in files.items() if n.startswith(("Books/", "library"))}
    stick.again()
    assert {n: p.stat().st_mtime_ns for n, p in stick.files().items() if n in was} == was
    # A new title moves the files, and nothing is left under the old one.
    bench.lib.update(lamp, {"title": "The Lantern Room"})
    stick.again()
    assert any("The Lantern Room" in n for n in stick.files()) and not any("Lamp" in n for n in stick.files() if n.startswith("Books"))
    assert not [n for n in stick.files() if n.endswith(".part")]


def test_it_repairs_itself_and_never_spreads_damage(bench, stick):
    a, b = (bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG[:3]), title=f"Book {n}")) for n in "ab")
    stick.job(stick.choose())
    epub = lambda n: next(p for x, p in stick.files().items() if x.endswith(".epub") and f"Book {n}" in x)  # noqa: E731
    good = epub("a").read_bytes()
    epub("a").write_bytes(good[:500] + b"rot" + good[503:])
    stick.again()
    assert epub("a").read_bytes() == good and "had been damaged" in stick.status()["troubles"][0]
    # The library's own file goes bad: the good copy stays, and the person is told.
    mine = bench.lib.file(b, "epub")
    sound = mine.read_bytes()
    mine.write_bytes(b"garbage")
    stick.again()
    assert epub("b").read_bytes() == sound and "still has a good one" in stick.status()["troubles"][0]
    mine.unlink()
    stick.again()
    assert epub("b").read_bytes() == sound and "is missing" in stick.status()["troubles"][0]
    epub("b").unlink()
    stick.again()
    s = stick.status()
    assert s["warn"] and "lacks 1 book" in s["line"]


def test_deleted_books_stay_until_the_person_says_so(bench, stick):
    a, b = (bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG[:3]), title=f"Book {n}")) for n in "ab")
    stick.job(stick.choose())
    token = bench.lib.delete([a])["tokens"]
    stick.again()
    assert sum(n.endswith(".epub") for n in stick.files()) == 2 and stick.status()["old"] == []
    assert "No longer in the library" in stick.files()["index.html"].read_text("utf-8")
    vault = _copy.Vault(stick.copy)
    for e in vault.files.values():
        if "gone" in e:
            e["gone"] = "2026-01-01T00:00:00.000000Z"
    vault.save()
    stick.again()
    old = stick.status()["old"]
    assert {o["title"] for o in old} == {"Book a"} and sum(n.endswith(".epub") for n in stick.files()) == 2
    keep = next(n for n in stick.files() if "Book b" in n and n.endswith(".epub"))
    files = [o["file"] for o in old] + [keep, "../../lib/.quire/library.db"]
    stick.job(stick.web.post("/api/ideas/copies/remove", json={"files": files}, expect=202))
    assert keep in stick.files() and not any("Book a" in n for n in stick.files()) and stick.status()["old"] == []
    assert (bench.lib.private / "library.db").is_file()
    bench.lib.restore(token)
    stick.again()
    assert sum(n.endswith(".epub") for n in stick.files()) == 2


def test_the_stick_comes_and_goes(bench, stick, monkeypatch):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    stick.move("gone")
    assert stick.status()["line"].startswith("Safe in 2 places")
    bench.add(story(bench.tmp / "b.epub", chapters(LONG[:3]), title="Later"))
    assert "isn't on it yet" in stick.status()["line"]
    stick.passed(12)
    assert stick.status()["line"] == "The second copy is 12 days old. Plug in the stick." and stick.status()["warn"]
    stick.web.post("/api/ideas/copies/now", json={}, expect=400)
    stick.idea.tick()
    assert not stick.idea.busy()
    stick.move("F")  # back, under another letter
    stick.idea._drives = (None, 0.0)
    stick.idea.tick()
    bench.done(stick.idea.job)
    assert any("Later" in n for n in stick.files())
    assert stick.status()["line"].startswith("Safe in 2 places. Checked today") and str(stick.root) in stick.status()["path"]
    # Changes are copied once they have settled.
    stick.idea.tick()
    bench.lib.set_setting("anything", 1)
    job = stick.idea.job
    stick.idea.tick()
    assert stick.idea.job is job
    monkeypatch.setattr(copies, "QUIET", 0)
    stick.idea.tick()
    assert stick.idea.job is not job
    bench.done(stick.idea.job)
    job = stick.idea.job
    stick.idea.tick()
    stick.idea.tick()
    assert stick.idea.job is job  # its own notes don't count as a change
    stick.passed(8, "checked")
    assert re.match(r"Safe in 2 places\. Checked on \d+ \w+", stick.status()["line"])
    stick.idea.tick()
    bench.done(stick.idea.job)
    assert "Checked today" in stick.status()["line"]
    stick.passed(3, "checked")
    assert re.search(r"Checked \w+day:", stick.status()["line"])


def test_a_stick_that_fails_half_way(bench, stick, monkeypatch):
    for n in "abc":
        bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG[:3]), title=f"Book {n}"))
    real, seen = _copy.Vault._write, []

    def pulled(self, rel, *more):
        seen.append(rel)
        if len(seen) == 5:
            stick.move("gone")
        return real(self, rel, *more)
    monkeypatch.setattr(_copy.Vault, "_write", pulled)
    job = stick.job(stick.choose(), ok=False)
    assert "disconnected" in job.error and stick.status()["warn"]
    monkeypatch.setattr(_copy.Vault, "_write", real)
    stick.move("E")
    for name, path in stick.files().items():
        assert not name.endswith(".epub") or path.stat().st_size > 1000  # whole, or not there
    stick.again()
    assert stick.status()["line"].startswith("Safe in 2 places") and sum(n.endswith(".epub") for n in stick.files()) == 3
    # Full
    bench.add(story(bench.tmp / "d.epub", chapters(LONG[:3]), title="Book d"))
    usage = _copy.shutil.disk_usage
    monkeypatch.setattr(_copy.shutil, "disk_usage", lambda p: usage(p)._replace(free=1000))
    assert "no room" in stick.again(ok=False).error
    assert "no room" in stick.status()["line"] and "is still there" in stick.status()["line"]
    monkeypatch.setattr(_copy.shutil, "disk_usage", usage)

    # Write-protected
    def locked(*_):
        raise PermissionError(13, "Permission denied")
    monkeypatch.setattr(_copy.os, "fsync", locked)
    assert "isn't allowed to write" in stick.again(ok=False).error
    monkeypatch.undo()


def test_places_that_will_not_do(bench, stick, monkeypatch):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    for bad in ("", "relative", str(bench.tmp / "nowhere"), str(bench.lib.root), str(bench.lib.private)):
        stick.web.put("/api/ideas/copies", json={"path": bad}, expect=400)
    assert not stick.status()["chosen"]
    monkeypatch.setattr(_copy, "kind_of", lambda *_: "same")
    stick.job(stick.choose())
    assert stick.status()["warn"] and "same disk" in stick.status()["line"]
    stick.web.delete("/api/ideas/copies")
    assert not stick.status()["chosen"] and stick.files()
    was = _copy.mark_of(stick.copy)["id"]
    stick.job(stick.choose())  # found again, not made twice
    assert _copy.mark_of(stick.copy)["id"] == was and len(list(stick.root.iterdir())) == 1
    bench.lib.set_setting("library id", "another")
    assert "another Quire library" in stick.choose(expect=400)["error"]


def test_which_places_are_safe(tmp_path, monkeypatch):
    cloud = tmp_path / "OneDrive - Home" / "Books"
    cloud.mkdir(parents=True)
    assert _copy.kind_of(cloud, tmp_path) == "cloud" and _copy.kind_of(tmp_path, tmp_path) == "same"
    assert str(_copy.reachable(tmp_path / ("x" * 100))).startswith("\\\\?\\") or sys.platform != "win32"


def test_files_only_in_the_cloud_are_not_fetched(bench, stick, monkeypatch):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    monkeypatch.setattr(_copy, "online", lambda st: True)
    monkeypatch.setattr(_copy.Vault, "_hash", lambda self, rel: pytest.fail("it was read"))
    stick.again()
    assert "apart from 1 that are only online" in stick.status()["line"]


def test_long_paths_and_an_empty_library(bench, stick):
    deep = stick.root / ("a long folder name " * 5).strip()
    _copy.reachable(deep).mkdir(parents=True)
    stick.job(stick.choose(deep))
    assert stick.status()["line"].startswith("Safe in 2 places") and stick.status()["books"] == 0
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3]), title="A Title That Is Long Enough To Fill Its Folder",
                    author="Somebody With A Very Long Name Indeed"))
    stick.again()
    names = [str(p) for p in _copy.reachable(deep).rglob("*.epub")]
    assert len(names) == 1 and len(names[0]) > 260 and stick.status()["troubles"] == []


def test_a_library_from_a_copy(bench, stick):
    lamp = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    tide = bench.add(story(bench.tmp / "b.epub", chapters(LONG[:3]), title="Low Tide"))
    bench.mark("The Lamp Room", "Ada Quill", "one5x0 lantern", note="Mine")
    bench.sync()
    stick.job(stick.choose())
    ask = lambda to, expect=202, **more: stick.web.post("/api/ideas/copies/open", json={"from": str(stick.root), "to": str(to), **more},  # noqa: E731
                                                        expect=expect)
    full = bench.tmp / "full"
    full.mkdir()
    (full / "x").write_text("x")
    for bad in (full, bench.lib.root, bench.lib.root / "new", stick.copy / "new", "", "new", bench.tmp / "no" / "such"):
        ask(bad, 400)
    ask(bench.tmp / "new", 400, **{"from": str(bench.tmp)})
    dest = bench.tmp / "new"
    # The newest catalogue is damaged, and so is one book.
    (stick.copy / "library.db").write_bytes(b"SQLite format 3\0" + b"x" * 5000)
    next(p for n, p in stick.files().items() if n.endswith(".epub") and "Low Tide" in n).write_bytes(b"gone bad")
    before = {n: p.read_bytes() for n, p in stick.files().items()}
    job = stick.job(ask(dest))
    assert [(r["title"], r["ok"]) for r in job.results] == [("The Lamp Room", True), ("Low Tide", False)]
    assert {n: p.read_bytes() for n, p in stick.files().items()} == before
    lib = Library(dest)
    assert lib.search()["total"] == 2 and lib.file(lamp, "epub").read_bytes() == bench.lib.file(lamp, "epub").read_bytes()
    assert [c["text"] for c in lib.clippings(lamp)] == ["one5x0 lantern", "Mine"] and lib.cover_path(tide).is_file()
    assert not (lib.private / "copies.json").exists()
    lib.close()
    ask(dest, 400)
    # Nothing is left behind when it can't be done.
    for n, p in stick.files().items():
        if n.endswith(".db"):
            p.write_bytes(b"no")
    assert "catalogues" in stick.job(ask(bench.tmp / "other"), ok=False).error
    assert not any((bench.tmp / "other").iterdir())


# -- found in review ---------------------------------------------------------------------------
def epubs(stick):
    return {n: p for n, p in stick.files().items() if n.endswith(".epub")}


def test_a_page_in_the_middle_shows_that_it_opened(bench):
    """A look at the last page, then back to page one: the furthest page is no reason to drop the place."""
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG)))
    bench.s.ideas.turn("opened", True)
    bench.send(book)
    soon(bench)
    bench.read_to(book, 12, furthest=100)
    assert bench.sync()["said"] == [] and place(bench, book)[0] in (11, 12) and bench.lib.book(book)["status"] == "reading"


def test_a_reset_kindle_that_got_one_book_back_keeps_the_rest(bench):
    bench.s.ideas.turn("samepage", True)
    books = [bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG[:3]), title=f"Book {n}")) for n in range(5)]
    bench.send(*books)
    for b in books:
        bench.read_to(b, 40)
    bench.sync()
    import shutil
    shutil.rmtree(bench.kindle / "documents" / "Quire")
    bench.sync()
    web, url = bench.client(), f"/api/ideas/samepage/{bench.device}"
    assert len(web.get(url)["books"]) == 5
    bench.done(bench.s.jobs.get(web.post(url, json={"books": books[:1], "records": True}, expect=202)["job"]["id"]))
    bench.sync()
    offer = web.get(url)["books"]
    assert {b["book"] for b in offer} == set(books[1:]) and all(b["records"] for b in offer)
    bench.done(bench.s.jobs.get(web.post(url, json={"books": books[1:4], "records": True}, expect=202)["job"]["id"]))
    bench.sync()  # most are back, so the last one was left off on purpose
    assert web.get(url)["books"] == []


def test_another_library_in_the_same_folder_leaves_the_copy_alone(bench, stick):
    """library.db was renamed or lost, and Quire began an empty one beside the old copies.json."""
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    before = {n: p.read_bytes() for n, p in stick.files().items()}
    with bench.lib.tx() as db:
        db.execute("DELETE FROM books")
        db.execute("DELETE FROM settings WHERE key='library id'")
    assert "another library" in stick.again(ok=False).error
    assert {n: p.read_bytes() for n, p in stick.files().items()} == before and stick.status()["warn"]


def test_going_back_to_an_older_catalogue_keeps_the_newer_one(bench, stick):
    import shutil
    import sqlite3
    a = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    old = bench.tmp / "old.db"
    with sqlite3.connect(old) as db:
        bench.lib.db.backup(db)
    db.close()
    bench.mark("The Lamp Room", "Ada Quill", "one5x0 lantern")
    bench.sync()
    bench.lib.update(a, {"rating": 5})
    stick.again()
    newest = (stick.copy / "library.db").read_bytes()
    with sqlite3.connect(old) as db:
        db.backup(bench.lib.db)
    db.close()
    stick.again()
    assert newest in [p.read_bytes() for p in (stick.copy / "catalogues").iterdir()]
    assert any("newer catalogue" in t for t in stick.status()["troubles"])
    count = len(list((stick.copy / "catalogues").iterdir()))
    bench.lib.update(a, {"rating": 3})
    bench.lib.delete([a])
    stick.again()
    assert len(list((stick.copy / "catalogues").iterdir())) == count and not stick.status()["troubles"]
    shutil.rmtree(bench.lib.trash)


def test_one_good_file_is_not_two(bench, stick):
    """The library's own file rots without a trace in its size or date. The weekly check finds it, and doesn't call it safe."""
    import os
    a = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    mine = bench.lib.file(a, "epub")
    st, data = mine.stat(), mine.read_bytes()
    mine.write_bytes(data[:500] + b"rot" + data[503:])
    os.utime(mine, ns=(st.st_atime_ns, st.st_mtime_ns))
    stick.again()
    s = stick.status()
    assert s["warn"] and "Safe" not in s["line"] and "1 book in your library" in s["line"]
    assert [p.read_bytes() for p in epubs(stick).values()] == [data]
    # Its copy goes bad as well: nothing still says that there is a good one.
    next(iter(epubs(stick).values())).write_bytes(b"bad")
    stick.again()
    assert "lacks 1 book" in stick.status()["line"] and not any("still has" in t for t in stick.status()["troubles"])


def test_a_renamed_book_whose_file_is_lost_keeps_its_copy(bench, stick):
    a = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    (data,) = [p.read_bytes() for p in epubs(stick).values()]
    bench.lib.file(a, "epub").unlink()
    bench.lib.update(a, {"title": "The Lantern Room"})
    stick.again()
    ((name, path),) = epubs(stick).items()
    assert "Lantern" in name and path.read_bytes() == data
    assert not any("gone" in e for n, e in _copy.Vault(stick.copy).files.items() if n.endswith(".epub"))


def test_a_title_changed_only_in_its_capitals_is_not_a_deleted_book(bench, stick):
    a = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3]), title="the lamp room"))
    stick.job(stick.choose())
    bench.lib.update(a, {"title": "The Lamp Room"})
    stick.again()
    assert not [n for n, e in _copy.Vault(stick.copy).files.items() if "gone" in e]


def test_a_list_of_files_that_makes_no_sense(bench, stick):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    for text in ('{"files": []}', '{"files": {"Books/x": {}, "Books/y": 3}}', "[]", ""):
        (stick.copy / "files.json").write_text(text)
        _copy.restore(_copy_job(), stick.copy, bench.tmp / f"new{len(text)}")
        stick.again()
        assert stick.status()["line"].startswith("Safe")


def test_an_unexpected_failure_is_told_and_not_repeated_at_once(bench, stick, monkeypatch):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    page = _copy.page
    monkeypatch.setattr(copies, "QUIET", 0)
    monkeypatch.setattr(_copy, "page", lambda *_: 1 / 0)
    job = stick.again(ok=False)
    assert stick.status()["warn"] and "Safe" not in stick.status()["line"]
    bench.lib.set_setting("anything", 1)
    for _ in range(3):
        stick.idea.tick()
    assert stick.idea.job is job
    monkeypatch.setattr(_copy, "page", page)
    stick.again()
    assert stick.status()["line"].startswith("Safe")


def test_a_library_from_a_worn_out_stick(bench, stick, monkeypatch):
    """What can't be read is left out. It doesn't take the rest with it."""
    import builtins
    for n in "ab":
        bench.add(story(bench.tmp / f"{n}.epub", chapters(LONG[:3]), title=f"Book {n}"))
    stick.job(stick.choose())
    real = builtins.open

    def worn(path, mode="r", *more, **named):
        name = str(path).replace("\\", "/")
        if "r" in mode and "Quire copy" in name and (name.endswith("Quire copy/library.db") or "Book a" in name and name.endswith(".epub")):
            raise OSError(5, "Input/output error")
        return real(path, mode, *more, **named)
    monkeypatch.setattr(builtins, "open", worn)
    ask = lambda to: stick.web.post("/api/ideas/copies/open", json={"from": str(stick.root), "to": str(to)}, expect=202)  # noqa: E731
    job = stick.job(ask(bench.tmp / "new"))
    assert [(r["title"], r["ok"]) for r in job.results] == [("Book a", False), ("Book b", True)]
    monkeypatch.undo()
    # A second press while the first was still copying doesn't write over the library that is there now.
    lib = Library(bench.tmp / "new")
    lib.set_setting("mine", 1)
    lib.close()
    job = _copy_job()
    with pytest.raises(QuireError):
        _copy.restore(job, stick.copy, bench.tmp / "new")
    lib = Library(bench.tmp / "new")
    assert lib.setting("mine") == 1 and lib.search()["total"] == 2
    lib.close()


def _copy_job():
    from quire.jobs import Job
    return Job(0, "export", "", 1)


def test_a_library_from_a_copy_that_was_not_finished(bench, stick, monkeypatch):
    """The catalogue already has the new names, and the files still have the old ones."""
    a = bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    bench.lib.update(a, {"title": "The Lantern Room"})

    def pulled(*_, **__):
        raise QuireError("pulled out")
    monkeypatch.setattr(_copy.Vault, "put", pulled)
    stick.again(ok=False)
    _copy.restore(_copy_job(), stick.copy, bench.tmp / "new")
    lib = Library(bench.tmp / "new")
    assert lib.book(a)["title"] == "The Lantern Room" and lib.file(a, "epub").read_bytes() == bench.lib.file(a, "epub").read_bytes()
    lib.close()


def test_removing_old_files_and_stopping_at_the_same_time(bench, stick, monkeypatch):
    bench.add(story(bench.tmp / "a.epub", chapters(LONG[:3])))
    stick.job(stick.choose())
    real = _copy.Vault.remove

    def slow(self, rels):
        stick.web.delete("/api/ideas/copies")
        return real(self, rels)
    monkeypatch.setattr(_copy.Vault, "remove", slow)
    job = bench.s.jobs.get(stick.web.post("/api/ideas/copies/remove", json={"files": []}, expect=202)["job"]["id"])
    while job.state in ("waiting", "running"):
        time.sleep(.01)
    assert not stick.status()["chosen"]
