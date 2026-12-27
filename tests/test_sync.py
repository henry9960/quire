"""Highlights, notes and reading progress coming back from a Kindle, and the safety of what goes to it."""
import smtplib
import struct
import time

import pytest
from fake_kindle import KINDS, Disk, open_kindle
from helpers import epub, png

from quire import clippings, mail, sidecar
from quire.convert import convert
from quire.devices.manager import DeviceManager
from quire.epub import Epub, parse_html
from quire.jobs import Cancelled
from quire.library import Library
from quire.meta import Meta
from quire.mobi_read import MobiFile
from quire.service import Service
from quire.util import QuireError

CLIPPINGS = ("\ufeffThe Test Book (Zo\u00eb \u00dcn\u00efcode)\r\n- Your Highlight on page 3 | location 40-42 | Added on Friday\r\n\r\nA line worth keeping\r\n==========\r\n"
             "The Test Book (Zo\u00eb \u00dcn\u00efcode)\r\n- Your Note on page 3 | location 42 | Added on Friday\r\n\r\nAsk about this\r\n==========\r\n").encode()


def text(s):
    b = s.encode()
    return b"\x03\x00" + struct.pack(">H", len(b)) + b


def named(name, body):
    return b"\xfe" + text(name)[1:] + body + b"\xff"


def progress_file(last, furthest, when=1798279647568):
    """The shape a 2024 Kindle writes, with a nested object to step over."""
    n = lambda v: b"\x02" + struct.pack(">q", v)  # noqa: E731
    timer = named("timer.model", n(0) + b"\x04" + struct.pack(">d", .5) + named("timer.average", b"\x01" + struct.pack(">i", 2)))
    fpr = named("fpr", text(str(furthest)) + n(-1) + n(-1) + b"\x03\x01" + b"\x03\x01")
    lpr = named("lpr", b"\x07\x02" + text(f"{last}:3782:1:QUJD\nREVG") + n(when))
    return sidecar.MAGIC + n(1) + b"\x01" + struct.pack(">i", 3) + timer + fpr + lpr


def test_progress_files():
    p = sidecar.place(progress_file(6469, 7591))
    assert (p.last, p.furthest, p.read_at) == (6469, 7591, "2026-12-26T10:07:27Z")
    assert sidecar.place(sidecar.MAGIC + named("lpr", text("AcgiAAA0AAAA:1206501"))).last == 1206501  # newer formats
    whole = progress_file(5, 9)
    for n in range(len(whole)):  # cut short anywhere: no answer or a right one, never an error
        cut = sidecar.place(whole[:n])
        assert cut is None or cut.furthest == 9
    assert sidecar.place(b"") is None and sidecar.place(sidecar.MAGIC + b"\xff" * 50) is None
    assert sidecar.text_length(b"not a book" * 20) is None


@pytest.fixture
def service(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    s.lib.add_file(epub(tmp_path / "a.epub"))
    k = tmp_path / "Kindle"
    (k / "documents").mkdir(parents=True)
    (k / "system" / "thumbnails").mkdir(parents=True)
    s.lib.set_setting("folders", [str(k)])
    s.kindle = k
    yield s
    s.close()


def wait(service, kind):
    end = time.monotonic() + 20
    while time.monotonic() < end:
        found = [j for j in service.jobs.views() if j["kind"] == kind]
        if found and all(j["state"] not in ("waiting", "running") for j in found):
            return found[-1]
        time.sleep(.02)
    raise AssertionError(service.jobs.views())


def read_to(service, share, when=1798279647568):
    """As if the person had read on: the Kindle rewrites its file beside the book."""
    (sent,) = (service.kindle / "documents" / "Quire").glob("*.azw3")
    length = sidecar.text_length(sent.read_bytes())
    beside = sent.with_suffix(".sdr")
    beside.mkdir(exist_ok=True)
    (beside / f"{sent.stem}0123.azw3f").write_bytes(progress_file(int(length * share), int(length * min(1, share + .1)), when))
    (beside / f"{sent.stem}0123.azw3r").write_bytes(sidecar.MAGIC)


def test_plugging_in_saves_highlights_and_progress(service):
    (book,) = service.lib.ids()
    service.devices.rescan()
    device = service.devices.list()[0]["id"]
    assert wait(service, "sync")["state"] == "done"  # nothing there yet, and that is fine
    service.send(device, [book])
    wait(service, "send")
    read_to(service, .34)
    (service.kindle / "documents" / "My Clippings.txt").write_bytes(CLIPPINGS)
    before = {p: p.read_bytes() for p in service.kindle.rglob("*") if p.is_file()}

    away = service.kindle.with_name("away")
    service.kindle.rename(away)
    service.devices.rescan()
    away.rename(service.kindle)
    service.devices.rescan()  # plugged in again: it syncs by itself
    end = time.monotonic() + 10
    while (service.synced or {}).get("books") != 1 and time.monotonic() < end:
        time.sleep(.02)
    assert (service.synced["highlights"], service.synced["books"]) == (2, 1)
    k = service.lib.kindle(book)
    assert 33.5 < k["percent"] < 34.5 and 43 < k["furthest"] < 45 and k["read_at"].startswith("2026-12-26")
    assert service.lib.book(book)["status"] == "reading"
    assert [c["kind"] for c in service.lib.clippings(book)] == ["highlight", "note"]
    assert before == {p: p.read_bytes() for p in service.kindle.rglob("*") if p.is_file()}  # nothing on it changed

    service.sync(device)
    assert wait(service, "sync")["results"][0] == {"title": "", "ok": True, "message": "", "highlights": 0, "books": 0, "copied": [], "said": []}
    read_to(service, .10, 1700000000000)  # an older Kindle that was left behind
    service.sync(device)
    wait(service, "sync")
    assert service.lib.kindle(book)["percent"] == k["percent"]
    read_to(service, .99, 1798279999999)
    service.sync(device)
    wait(service, "sync")
    assert service.lib.book(book)["status"] == "read"
    (service.kindle / "documents" / "My Clippings.txt").unlink()  # cleared on the Kindle, kept here
    service.sync(device)
    wait(service, "sync")
    assert len(service.lib.clippings(book)) == 2
    token = service.lib.delete([book])["tokens"]
    (book,) = service.lib.restore(token)["ids"]
    assert service.lib.kindle(book)["percent"] > 98


@pytest.fixture(params=KINDS)
def mtp_kindle(request):
    disk = Disk()
    return disk, open_kindle(request.param, disk)


def test_progress_over_mtp(mtp_kindle, tmp_path):
    disk, k = mtp_kindle
    src = epub(tmp_path / "a.epub")
    convert(src, "epub", tmp_path / "a.azw3", "azw3", Meta(title="A", authors=["B"]))
    k.send(tmp_path / "a.azw3", "A - B [q12345678].azw3", lambda f: None)
    (file,) = k.list_books()
    assert k.reading(file) == ([], b"")
    folder = next(n for n in disk.nodes.values() if n.name == "Quire")
    beside = disk.add("A - B [q12345678].sdr", folder.id, folder=True)
    data = disk.add("A - B [q12345678]77.azw3f", beside.id, data=progress_file(10, 20))
    (file,) = k.list_books()
    found, head = k.reading(file)
    assert sidecar.place(found[0]).last == 10
    assert sidecar.text_length(head) == sidecar.text_length((tmp_path / "a.azw3").read_bytes())
    data.data = progress_file(10000, 20000)  # a different size, as after reading on
    assert sidecar.place(k.reading(file)[0][0]).last == 10000
    assert not disk.streams


def test_cancelling_a_resend_never_leaves_the_kindle_without_the_book(mtp_kindle, tmp_path):
    disk, k = mtp_kindle
    src = tmp_path / "b"
    src.write_bytes(b"old" * 200_000)
    k.send(src, "A - B [q12345678].azw3", lambda f: None)
    src.write_bytes(b"newer" * 200_000)

    def stop(f):
        raise Cancelled
    k.send(src, "A - B [q12345678].azw3", stop)
    assert [n.data for n in disk.nodes.values() if n.name.endswith(".azw3")] == [src.read_bytes()]
    with pytest.raises(Cancelled):  # a new book can be stopped
        k.send(src, "C - D [q99999999].azw3", stop)
    src.unlink()
    with pytest.raises(OSError):  # the source went missing: the copy on the Kindle stays
        k.send(src, "A - B [q12345678].azw3", lambda f: None)
    assert len([n for n in disk.nodes.values() if n.name.endswith(".azw3")]) == 1


def test_a_dropped_mail_connection_is_not_reported_as_unsent(monkeypatch, tmp_path):
    class Server:
        esmtp_features = {}

        def send_message(self, m):
            raise smtplib.SMTPServerDisconnected("gone")

        def quit(self):
            pass
    monkeypatch.setattr(mail, "connect", lambda *a: Server())
    (tmp_path / "b.epub").write_bytes(b"x")
    with pytest.raises(mail.MaybeSent, match="Check whether the book arrived"):
        mail.send({"sender": "a@b.c", "kindle": "k@kindle.com"}, "p", tmp_path / "b.epub", "T", "epub")


def test_a_missing_file_is_replaced_by_adding_it_again(tmp_path):
    lib = Library(tmp_path / "lib")
    src = epub(tmp_path / "a.epub")
    i = lib.add_file(src)["book"]
    lib.file(i, "epub").unlink()
    again = lib.add_file(src)
    assert again["result"] == "format" and again["book"] == i and lib.file(i, "epub").read_bytes() == src.read_bytes()
    assert lib.add_file(src)["result"] == "duplicate"


def test_repair_never_adopts_a_stranger_folder(tmp_path):
    import shutil
    lib = Library(tmp_path / "lib")
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    moved = lib.folder(i)
    shutil.move(moved, tmp_path / "gone")
    photos = lib.root / "Pictures" / f"Holiday ({i})"
    photos.mkdir(parents=True)
    (photos / "beach.jpg").write_bytes(png())
    lib.close()
    lib = Library(tmp_path / "lib")
    assert lib.folder(i) == moved
    (lib.root / "Renamed Author").mkdir()
    shutil.move(tmp_path / "gone", lib.root / "Renamed Author" / f"Renamed ({i})")
    lib.close()
    lib = Library(tmp_path / "lib")
    assert lib.folder(i).name == f"Renamed ({i})" and (photos / "beach.jpg").is_file()


def test_endless_series_numbers(tmp_path):
    import json
    lib = Library(tmp_path / "lib")
    i = lib._create(Meta(title="X", series="S", series_index=float("inf")))
    assert lib.book(i)["series_index"] is None
    json.dumps(lib.search()["books"], allow_nan=False)


def test_a_made_file_never_replaces_the_persons_own(tmp_path):
    lib = Library(tmp_path / "lib")
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    (tmp_path / "own.azw3").write_bytes(b"own")
    (tmp_path / "made.azw3").write_bytes(b"made")
    lib.add_format(i, tmp_path / "own.azw3", "azw3")
    lib.add_format(i, tmp_path / "made.azw3", "azw3", made=True)
    assert lib.file(i, "azw3").read_bytes() == b"own"


def test_the_kindles_place_reaches_the_shelves_and_the_reader(tmp_path):
    from quire.server import create_app
    s = Service(Library(tmp_path / "lib"), devices=DeviceManager(mtp=False, drives=False))
    try:
        one = s.lib.add_file(epub(tmp_path / "a.epub"))["book"]
        assert s.lib.book(one)["place"] is None and s.lib.kindle_place(one) is None
        s.lib.set_position(one, 1, .5, 30)
        assert s.lib.book(one)["place"] == {"percent": 30, "kindle": False}
        s.lib.set_kindle(one, 43.5, 50, "2099-01-01T00:00:00Z")
        assert s.lib.search()["books"][0]["place"] == {"percent": 43.5, "kindle": True} and s.lib.kindle_place(one) == 43.5
        c = create_app(s, token="t").test_client()
        c.get("/?t=t")
        got = c.get(f"/api/read/{one}", headers={"X-Quire": "1"})
        assert got.status_code == 200 and got.json["kindle"]["percent"] == 43.5 and got.json["position"]["percent"] == 30
        s.lib.set_kindle(one, None, None, "2099-01-02T00:00:00Z")  # opened, but how far isn't known
        assert s.lib.book(one)["place"] == {"percent": 30, "kindle": False}
    finally:
        s.close()


def test_highlights_find_a_book_renamed_after_it_was_sent(tmp_path):
    lib = Library(tmp_path / "lib")
    one = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    lib.update(one, {"title": "A Better Name", "authors": ["Someone Else"]})
    lib.add_clippings(clippings.parse(CLIPPINGS))
    assert {c["book"] for c in lib.clippings()} == {one}
    gone = lib.delete([one])["tokens"]
    back = lib.restore(gone)["ids"][0]
    lib.add_clippings(clippings.parse(CLIPPINGS.replace(b"worth keeping", b"found later")))
    assert {c["book"] for c in lib.clippings()} == {back}
    other = lib.add_file(epub(tmp_path / "b.epub", chapters=2))["book"]  # a book really called that comes first
    lib.add_clippings(clippings.parse(CLIPPINGS.replace(b"worth keeping", b"in the other")))
    assert [c["book"] for c in lib.clippings() if "other" in c["text"]] == [other]
    lib.close()


def test_a_book_with_missing_chapters_says_so(tmp_path):
    lib = Library(tmp_path / "lib")
    assert not lib.add_file(epub(tmp_path / "a.epub"))["message"]
    got = lib.add_file(epub(tmp_path / "b.epub", title="Holes", extra={"OEBPS/text/ch2.xhtml": None, "OEBPS/text/ch3.xhtml": None}))
    assert got["result"] == "added" and "2 parts of the book are missing" in got["message"]
    lib.close()


def test_the_kindles_place_is_found_to_the_sentence(tmp_path):
    from quire.server import create_app
    s = Service(Library(tmp_path / "lib"), devices=DeviceManager(mtp=False, drives=False))
    try:
        one = s.lib.add_file(epub(tmp_path / "a.epub"))["book"]
        book = MobiFile(s.produce(one, "azw3"))
        raw = book.raw_text(book.main)
        offset = raw.index("Paragraph 41 of chapter 3".encode())
        assert s._save_place(one, [progress_file(offset, offset, 4070908800000)], book.data[:sidecar.HEAD])
        c = create_app(s, token="t").test_client()
        c.get("/?t=t")
        there = c.get(f"/api/read/{one}", headers={"X-Quire": "1"}).json["kindle"]
        with Epub(s.lib.file(one, "epub")) as e:
            text = sidecar.letters("".join(parse_html(e.read(e.spine[there["spine"]].href)).xpath("//*[local-name()='body']//text()")))
        assert there["spine"] == 3 and text[there["letters"]:].startswith("Paragraph41ofchapter3")
        assert not s._save_place(one, [progress_file(offset, offset, 4070908800000)], book.data[:sidecar.HEAD])
        assert sidecar.find_letters(5, lambda i: "nothing here", "x" * 60, 2) is None and sidecar.find_letters(5, lambda i: "a", "", 2) is None
    finally:
        s.close()


def test_books_only_on_the_kindle_are_copied(tmp_path):
    from bench import Bench
    from quire.util import sha256_file
    b = Bench(tmp_path, on=())
    docs = b.kindle / "documents"
    mine = b.add(epub(tmp_path / "mine.epub", title="Mine", author="Ann Able"))
    b.send(mine)
    theirs = epub(docs / "Theirs - Bo Best.epub", title="Theirs", author="Bo Best")
    (docs / "notes.txt").write_text("not a book")
    (docs / "Broken - No One.epub").write_bytes(b"nothing")
    (docs / "dictionaries").mkdir()
    epub(docs / "dictionaries" / "Words.epub", title="Words", author="Dee Dict")
    there = {p: sha256_file(p) for p in docs.rglob("*") if p.is_file()}
    titles = lambda: sorted(x["title"] for x in b.lib.search()["books"])  # noqa: E731
    assert b.sync()["copied"] == ["Theirs"] and titles() == ["Mine", "Theirs"]
    assert b.sync()["copied"] == [] and titles() == ["Mine", "Theirs"]
    assert {p: sha256_file(p) for p in docs.rglob("*") if p.is_file()} == there  # the Kindle is as it was
    b.lib.delete([x["id"] for x in b.lib.search()["books"]])  # neither comes back by itself, also the one Quire sent
    assert b.sync()["copied"] == [] and titles() == []
    b.lib.set_setting("copy", False)
    epub(docs / "Later - Cy Cole.epub", title="Later", author="Cy Cole")
    assert b.sync()["copied"] == []
    b.lib.set_setting("copy", True)
    assert b.sync()["copied"] == ["Later"] and theirs.exists()
