"""A made-up Kobo: its database has the columns that others have described. No real one has been tried."""
import sqlite3
import time

import pytest
from helpers import epub

from quire.library import Library
from quire.service import Service


@pytest.fixture
def kobo(tmp_path):
    (tmp_path / "Kobo" / ".kobo").mkdir(parents=True)
    return tmp_path / "Kobo"


@pytest.fixture
def db(kobo):
    db = sqlite3.connect(kobo / ".kobo" / "KoboReader.sqlite")
    db.executescript("""PRAGMA journal_mode=WAL;
        CREATE TABLE content(ContentID TEXT, ContentType TEXT, Title TEXT, Attribution TEXT, ___PercentRead INTEGER, ReadStatus INTEGER, DateLastRead TEXT, ___FileOffset INTEGER, ___FileSize INTEGER);
        CREATE TABLE Bookmark(BookmarkID TEXT, VolumeID TEXT, ContentID TEXT, Text TEXT, Annotation TEXT, DateCreated TEXT, ChapterProgress REAL, Hidden BIT, Type TEXT);""")
    yield db
    db.close()


@pytest.fixture
def service(tmp_path, kobo):
    s = Service(Library(tmp_path / "lib"))
    s.lib.set_setting("folders", [str(kobo)])
    yield s
    s.close()


def synced(service):
    end = time.monotonic() + 20
    service.synced = None
    service.devices.rescan()
    service.sync(service.devices.list()[0]["id"])
    while time.monotonic() < end:
        if service.synced and all(j["state"] not in ("waiting", "running") for j in service.jobs.views()):
            return service.synced
        time.sleep(.02)
    raise AssertionError(service.jobs.views())


def titles(service):
    return [b["title"] for b in service.lib.rows(service.lib.ids())]


def test_a_kobo_is_synced_both_ways(service, kobo, db, tmp_path):
    book = service.lib.add_file(epub(tmp_path / "a.epub", title="The Test Book", author="Ann Lee"))["book"]
    epub(kobo / "Only here.epub", title="Only Here", author="Bo Ek")
    service.devices.rescan()
    service.send(service.devices.list()[0]["id"], [book])
    end = time.monotonic() + 20
    while not list((kobo / "Quire").glob("*.epub")) and time.monotonic() < end:
        time.sleep(.02)
    (sent,) = (kobo / "Quire").glob("*.epub")
    name = f"file:///mnt/onboard/Quire/{sent.name}"
    db.executemany("INSERT INTO content VALUES(?,?,?,?,?,?,?,?,?)", [
        (name, "6", "Another Title Inside", "Ann Lee", 41, 1, "2026-12-20T08:00:00Z", None, None),
        (f"{name}!!c2.xhtml", "9", "Two", None, 0, 0, None, 40, 20), ("shop-id", "6", "From the Shop", "Cy Dee", 10, 1, "2026-12-01T08:00:00Z", None, None),
        ("file:///mnt/onboard/never.epub", "6", "Never", "", 0, 0, None, None, None)])
    db.executemany("INSERT INTO Bookmark VALUES(?,?,?,?,?,?,?,?,?)", [
        ("b2", name, f"{name}!!c2.xhtml", "Later words", "What I thought", "2026-12-20T07:00:00.000", .5, "false", "note"),
        ("b1", name, f"{name}!!c2.xhtml", "Early words", None, "2026-12-20T07:30:00.000", .1, "false", "highlight"),
        ("b3", name, f"{name}!!c2.xhtml", None, None, "2026-12-20T07:30:00.000", .1, "false", "dogear"),
        ("b4", name, f"{name}!!c2.xhtml", "Taken back", None, "2026-12-20T07:30:00.000", .1, "true", "highlight"),
        ("b5", "shop-id", "shop-id!!x", "Bought words", None, "2026-12-20T07:30:00.000", .1, "false", "highlight")])
    db.commit()
    before = {p: p.read_bytes() for p in kobo.rglob("*") if p.is_file() and p.suffix != ".sqlite-shm"}

    got = synced(service)
    assert (got["highlights"], got["books"], got["from"]) == (4, 1, "Kobo") and "Only Here" in titles(service)  # copied as soon as it was plugged in
    assert service.lib.kindle(book) == {"percent": 41, "furthest": 41, "read_at": "2026-12-20T08:00:00Z", "device": "Kobo"}
    assert service.lib.book(book)["status"] == "reading"
    marks = service.highlights(book)
    assert [(m["text"], m["note"]) for m in marks] == [("Early words", ""), ("Later words", "What I thought")]
    assert [c["title"] for c in service.lib.clippings() if c["book"] is None] == ["From the Shop"]
    assert before == {p: p.read_bytes() for p in kobo.rglob("*") if p.is_file() and p.suffix != ".sqlite-shm"}  # only looked at

    again = synced(service)
    assert (again["highlights"], again["books"], again["copied"]) == (0, 0, [])
    db.execute("UPDATE content SET ReadStatus=2, DateLastRead='2026-12-22T08:00:00Z' WHERE ContentID=?", (name,))
    db.commit()
    assert synced(service)["books"] == 1 and service.lib.book(book)["status"] == "read"


def test_a_kobo_that_keeps_things_differently_still_works(service, kobo, db, tmp_path):
    epub(kobo / "Only here.epub", title="Only Here", author="Bo Ek")
    db.executescript("DROP TABLE Bookmark; ALTER TABLE content DROP COLUMN ReadStatus; ALTER TABLE content DROP COLUMN ___FileSize;")
    db.execute("INSERT INTO content(ContentID, ContentType, ___PercentRead, DateLastRead) VALUES('file:///mnt/onboard/Only%20here.epub', 6, 12, '2026-12-20 08:00:00.000+00:00')")
    db.commit()
    got = synced(service)
    assert titles(service) == ["Only Here"] and [k["percent"] for k in map(service.lib.kindle, service.lib.ids())] == [12] and got["highlights"] == 0
    db.close()
    (kobo / ".kobo" / "KoboReader.sqlite").write_bytes(b"something else")
    assert synced(service)["highlights"] == 0
