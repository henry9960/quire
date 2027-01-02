"""The ideas that look after books: records beside a book, the second copy, a new Kindle, and places that can't be right."""
import hashlib
import time

import pytest
from bench import Bench, story
from fake_kindle import Disk, both_ways, open_kindle
from helpers import spoil

from quire.devices.base import SIDECAR_LIMIT
from quire.devices.storage import StorageDevice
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


@both_ways
def test_records_beside_a_book_over_mtp(tmp_path, way):
    disk = Disk()
    d = open_kindle(way, disk)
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
    if way == "usb":  # unplugged, so plugged in again
        d = open_kindle(way, disk)
        (book, _) = sorted(d.list_books(), key=lambda f: f.name)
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
    bench.turn("samepage", True)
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


def test_a_faulty_file_isnt_put_on_another_kindle(bench):
    bench.turn("samepage", True)
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG)))
    bench.send(book)
    good = bench.file_of(book).read_bytes()
    bench.file_of(book).write_bytes(spoil(good))
    for p in [*bench.s.cache.glob("*.azw3"), *bench.s.kept.glob("*.azw3")]:
        p.write_bytes(spoil(good))
    digest, old = hashlib.sha256(spoil(good)).hexdigest(), bench.s.ideas.all["samepage"].store
    (old / f"{digest}.book").write_bytes(spoil(good))
    with bench.lib.tx() as db:
        db.execute("UPDATE samepage SET sha256=?", (digest,))
    second_kindle(bench)
    assert bench.client().get(f"/api/ideas/samepage/{bench.device}")["books"] == []


def test_books_sent_before_the_switch_and_odd_moments(bench):
    book = bench.add(story(bench.tmp / "a.epub", chapters(LONG)))
    lost = bench.add(story(bench.tmp / "b.epub", chapters(LONG[:4]), title="Lost"))
    bench.send(book, lost)
    bench.read_to(book, 30)
    for p in bench.s.cache.glob(f"{lost}-*.azw3"):
        p.unlink()  # Quire has no copy of this one, so it is fetched
    exact = bench.file_of(lost).read_bytes()
    bench.turn("samepage", True)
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


def test_a_reset_kindle_that_got_one_book_back_keeps_the_rest(bench):
    bench.turn("samepage", True)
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
