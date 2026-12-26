import os
import sys

import pytest
from fake_kindle import KINDS, Disk, open_kindle
from helpers import epub, png

from quire import convert, formats
from quire.devices.base import PROFILES
from quire.devices.storage import StorageDevice, identify
from quire.mobi_read import MobiFile, as_document
from quire.util import QuireError


def kindle(tmp_path):
    root = tmp_path / "kindle"
    (root / "documents").mkdir(parents=True)
    (root / "system" / "thumbnails").mkdir(parents=True)
    return root


def quiet(_):
    pass


def test_storage_round_trip(tmp_path):
    root = kindle(tmp_path)
    assert identify(root, "Kindle") == ("Kindle", "kindle")
    d = StorageDevice(root, "Kindle", "kindle")
    src = tmp_path / "b.azw3"
    src.write_bytes(b"x" * 3_000_000)
    d.send(src, "T - A [q12345678].azw3", quiet)
    d.send(src, "T - A [q12345678].azw3", quiet)
    (root / "documents" / "Quire" / "T - A [q12345678].sdr").mkdir()
    (root / "documents" / "My Clippings.txt").write_text("hi")
    (book,) = d.list_books()
    assert (book.tag, book.title, book.size) == ("12345678", "T - A", 3_000_000)
    d.fetch(book.id, tmp_path / "back", quiet)
    assert (tmp_path / "back").read_bytes() == src.read_bytes()
    assert d.clippings() == b"hi" and d.thumbnail("thumbnail_x_EBOK_portrait.jpg", b"j")
    d.delete(book.id)
    assert d.list_books() == [] and not (root / "documents" / "Quire").exists()


@pytest.mark.parametrize("bad", ["../secret.txt", "..\\secret.txt", "C:/Windows/win.ini", "documents/../../secret.txt",
                                 "system/version.txt/../../../secret.txt", "documents/none.azw3"])
def test_storage_refuses_paths_outside(tmp_path, bad):
    root = kindle(tmp_path)
    (tmp_path / "secret.txt").write_text("s")
    d = StorageDevice(root, "Kindle", "kindle")
    with pytest.raises(QuireError):
        d.delete(bad)
    assert (tmp_path / "secret.txt").exists()


pytestmark_win = pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
PNP = r"\\?\usb#vid_1949&pid_9981#g000#{6ac27878-a6fa-4155-ba85-f98f491d4f33}"


@pytest.fixture(params=KINDS)
def mtp_kindle(request):
    disk = Disk()
    return disk, open_kindle(request.param, disk, PNP)


def way_of(d):
    return "usb" if hasattr(d, "session") else "windows"


def test_mtp_round_trip(mtp_kindle, tmp_path):
    disk, d = mtp_kindle
    src = tmp_path / "b.azw3"
    src.write_bytes(bytes(range(256)) * 3000)
    seen = []
    d.send(src, "Títle - A [q12345678].azw3", seen.append)
    assert seen[-1] == 1.0 and len(seen) > 3
    d.send(src, "Títle - A [q12345678].azw3", quiet)  # replaces, never duplicates
    folder = next(n for n in disk.nodes.values() if n.name == "Quire")
    sdr = disk.add("Títle - A [q12345678].sdr", folder.id, folder=True)
    disk.add("inner.azw3r", sdr.id, data=b"1")
    disk.add("My Clippings.txt", disk.documents, data=b"clip")
    disk.add("", disk.storage, folder=True)
    (book,) = d.list_books()
    assert book.path == "documents/Quire/Títle - A [q12345678].azw3" and book.size == 768000
    d.fetch(book.id, tmp_path / "back", quiet)
    assert (tmp_path / "back").read_bytes() == src.read_bytes()
    assert d.clippings() == b"clip"
    assert d.space() == (10 ** 9, 16 * 10 ** 9)
    d.delete(book.id)
    assert d.list_books() == [] and sdr.id not in disk.nodes
    assert d.clippings() == b"clip"
    with pytest.raises(QuireError):
        d.delete(disk.documents)


def test_mtp_failures(mtp_kindle, tmp_path):
    disk, d = mtp_kindle
    src = tmp_path / "b.azw3"
    src.write_bytes(b"z" * 900_000)
    disk.free = 1000
    with pytest.raises(QuireError, match="room"):
        d.send(src, "a.azw3", quiet)
    disk.free = 10 ** 9
    disk.fail_after = 200_000
    with pytest.raises(QuireError, match="disconnected"):
        d.send(src, "a.azw3", quiet)
    disk.fail_after = None
    if way_of(d) == "usb":  # unplugged, so plugged in again
        d = open_kindle("usb", disk)
    disk.truncate = True
    with pytest.raises(QuireError, match="incomplete"):
        d.send(src, "a.azw3", quiet)
    assert d.list_books() == []
    assert d.thumbnail("t.jpg", b"x") is False
    system = disk.add("system", disk.storage, folder=True)
    thumbs = disk.add("thumbnails", system.id, folder=True)
    disk.truncate = False
    assert d.thumbnail("t.jpg", b"xyz") is True and disk.children(thumbs.id)[0].data == b"xyz"


def test_covers_show_on_a_kindle_that_hides_their_folder(mtp_kindle, tmp_path):
    """A store book without a cover in that folder is drawn as plain text, so there the book goes as a document."""
    disk, d = mtp_kindle
    src, back = tmp_path / "b.azw3", tmp_path / "back.azw3"
    meta = formats.read(epub(tmp_path / "b.epub"), "epub", "b.epub")
    meta.uid, meta.cover = "12345678-1234-1234-1234-123456789abc", png()
    convert.convert(tmp_path / "b.epub", "epub", src, "azw3", meta)

    def sent():
        d.send(src, "T - A [q12345678].azw3", quiet)
        (book,) = d.list_books()
        d.fetch(book.id, back, quiet)
        return MobiFile(back)
    mine, there = MobiFile(src), sent()
    assert (mine.main.text(501), there.main.text(501)) == (["EBOK"], ["PDOC"])
    assert there.main.text(113) == mine.main.text(113) and there.metadata().cover == mine.metadata().cover
    a, b = src.read_bytes(), back.read_bytes()
    assert len(a) == len(b) and sum(x != y for x, y in zip(a, b)) == 3  # EBOK and PDOC share the O
    assert as_document(a[:5000]) == as_document(b[:5000]) and as_document(b) == b
    system = disk.add("system", disk.storage, folder=True)
    disk.add("thumbnails", system.id, folder=True)
    assert sent().main.text(501) == ["EBOK"] and back.read_bytes() == a


def test_which_kindles_get_mobi(mtp_kindle, tmp_path):
    disk, d = mtp_kindle
    system = disk.add("system", disk.storage, folder=True)
    assert d.takes == "newer kindle" and PROFILES[d.takes][0] == "mobi" and d.profile == "kindle"
    disk.add("thumbnails", system.id, folder=True)
    assert open_kindle(way_of(d), disk).takes == "kindle"


def test_only_an_unlocked_kindle_book_is_marked_as_a_document(tmp_path):
    src = tmp_path / "b.azw3"
    convert.convert(epub(tmp_path / "b.epub"), "epub", src, "azw3", formats.read(tmp_path / "b.epub", "epub", "b.epub"))
    data = src.read_bytes()
    locked = bytearray(data)
    locked[int.from_bytes(data[78:82], "big") + 13] = 2
    assert as_document(bytes(locked)) == bytes(locked)
    for junk in (b"", b"%PDF-1.7", b"x" * 500, data[:60] + b"BOOKMOBI", data[:60] + b"BOOKMOBI" + b"\xff" * 300):
        assert as_document(junk) == junk
    for end in range(60, 3000, 7):  # a file cut short anywhere is left alone or marked, never broken
        assert len(as_document(data[:end])) == end


@pytestmark_win
def test_mtp_scanner():
    from fake_mtp import Disk, FakeManager, connect
    from quire.devices.mtp import MtpScanner, api
    disk, m = Disk(), FakeManager()
    s = MtpScanner(m.QueryInterface(api.IPortableDeviceManager), lambda _: connect(disk))
    assert s.scan() == []
    m.present = [PNP, r"\\?\swd#wpdbusenum#_??_usbstor#disk&ven_kindle&prod_internal#x", r"\\?\usb#vid_04e8&pid_6860#phone"]
    (d,) = s.scan()
    assert d.name == "Kindle Paperwhite" and s.scan() == [d]
    m.present = []
    assert s.scan() == [] and disk.closed


@pytestmark_win
@pytest.mark.skipif(not os.environ.get("QUIRE_REAL_DEVICES"), reason="it lists whatever is plugged in")
def test_real_windows_api():
    from comtypes import COMError
    from quire.devices.mtp import MtpScanner
    s = MtpScanner()
    assert isinstance(s.ids(), list)
    with pytest.raises(COMError):
        s._open(r"\\?\usb#vid_1949&pid_9981#none")


def test_cancelling_a_copy_leaves_the_kindle_free(mtp_kindle, tmp_path):
    disk, d = mtp_kindle
    disk.add("big.azw3", disk.documents, data=b"q" * 900_000)
    (book,) = d.list_books()

    class Stop(Exception):
        pass

    def stop(_):
        raise Stop
    kept = []
    for action in (lambda: d.fetch(book.id, tmp_path / "x", stop), lambda: d.send(tmp_path / "s.azw3", "s.azw3", stop)):
        (tmp_path / "s.azw3").write_bytes(b"1" * 900_000)
        try:
            action()
        except Stop as e:
            kept.append(e)  # its traceback stays alive, as it does in a finished job
        assert disk.streams == 0 and len(d.list_books()) == 1
    assert len(kept) == 2


def test_renumbered_ids_never_touch_another_book(mtp_kindle):
    disk, d = mtp_kindle
    keep = disk.add("Keep me.azw3", disk.documents, data=b"k")
    book = next(b for b in d.list_books())
    disk.add("Remove me.azw3", disk.documents, data=b"r")
    with pytest.raises(QuireError, match="out of date"):
        d.delete(book.id, "Remove me.azw3")
    keep.name = "Now something else.azw3"
    d.list_books()
    with pytest.raises(QuireError, match="out of date"):
        d.delete(book.id, "Keep me.azw3")
    assert len(disk.children(disk.documents)) == 2


@pytest.mark.parametrize("quirk", [{"late": 3}, {"no_size": True}, {"no_free": True}])
def test_vague_devices_still_accept_books(mtp_kindle, tmp_path, quirk):
    disk, d = mtp_kindle
    src = tmp_path / "b.azw3"
    src.write_bytes(b"z" * 300_000)
    for k, v in quirk.items():
        setattr(disk, k, v)
    d.send(src, "T - A [q12345678].azw3", quiet)
    d.send(src, "New title - A [q12345678].azw3", quiet)
    quirk_folder = next(n for n in disk.nodes.values() if n.name == "Quire")
    # One copy, under its first name so that the reading position is kept.
    assert [n.name for n in disk.children(quirk_folder.id)] == ["T - A [q12345678].azw3"]
    (b,) = d.list_books()
    d.fetch(b.id, tmp_path / "back", quiet, b.name)
    assert (tmp_path / "back").read_bytes() == src.read_bytes()


def test_unplugging_during_a_listing_is_an_error_not_a_short_list(mtp_kindle):
    disk, d = mtp_kindle
    for i in range(20):
        disk.add(f"{i}.azw3", disk.documents, data=b"x")
    assert len(d.list_books()) == 20
    disk.gone_after = disk.gets + 8
    with pytest.raises(QuireError, match="disconnected"):
        d.list_books()


def test_sending_many_does_not_ask_about_everything_again(mtp_kindle, tmp_path):
    disk, d = mtp_kindle
    folder = disk.add("Quire", disk.documents, folder=True)
    for i in range(200):
        disk.add(f"{i}.azw3", folder.id, data=b"x")
    src = tmp_path / "b.azw3"
    src.write_bytes(b"z" * 1000)
    d.send(src, "a.azw3", quiet)
    before = disk.gets
    d.send(src, "b.azw3", quiet)
    assert disk.gets - before < 10


@pytestmark_win
def test_a_kindle_that_answers_late_is_found_again(monkeypatch):
    from comtypes import COMError
    from fake_mtp import Disk, FakeManager, connect
    from quire.devices import mtp
    disk, m, doors = Disk(), FakeManager(), []
    pnp = PNP.replace("9981", "0004")
    s = mtp.MtpScanner(m.QueryInterface(mtp.api.IPortableDeviceManager), lambda _: doors.pop(0)())
    monkeypatch.setattr(s, "label", lambda _: "MTP USB Device")
    m.present, disk.model_fails = [pnp], 1
    doors += [lambda: connect(disk), lambda: connect(disk)]
    assert s.scan() == []
    s.failed[pnp] = 0
    assert [d.name for d in s.scan()] == ["Kindle Paperwhite"]

    def refuse():
        raise COMError(-2147024891, "denied", None)
    m.present, doors[:] = [PNP], [refuse, lambda: connect(disk)]
    assert s.scan() == [] and "busy" in s.troubled[PNP]["problem"]
    s.failed[PNP] = 0
    assert len(s.scan()) == 1 and not s.troubled


def test_a_bad_folder_does_not_stop_the_others(tmp_path, monkeypatch):
    from pathlib import Path
    from quire.devices.manager import DeviceManager
    good, bad = kindle(tmp_path), tmp_path / "bad"
    real = Path.is_dir

    def is_dir(self):
        if self.name == "bad":
            raise PermissionError(5, "Access is denied")
        return real(self)
    monkeypatch.setattr(Path, "is_dir", is_dir)
    m = DeviceManager(lambda: [str(bad), str(good)], interval=0.05, mtp=False)
    try:
        m.rescan()
        assert any(d["name"] == "kindle" for d in m.list())
        monkeypatch.setattr(m, "_folders", lambda: 1 / 0)
        import time
        time.sleep(0.3)
        assert m._thread.is_alive() and m.on_thread(lambda: 5) == 5
    finally:
        m.close()


def test_a_long_copy_does_not_hold_up_the_rest(tmp_path):
    import threading
    import time
    from quire.devices.manager import DeviceManager
    root = kindle(tmp_path)
    m = DeviceManager(lambda: [str(root)], mtp=False)
    m.rescan()
    dev = next(d["id"] for d in m.list() if d["name"] == "kindle")
    go = threading.Event()
    t = threading.Thread(target=lambda: m.call(dev, lambda d: go.wait(5), transfer=True))
    t.start()
    time.sleep(0.1)
    began = time.monotonic()
    with pytest.raises(QuireError, match="copying"):
        m.call(dev, lambda d: d.list_books())
    assert time.monotonic() - began < 0.5
    go.set()
    t.join()
    assert m.call(dev, lambda d: d.list_books()) == []
    m.close()


def test_storage_keeps_one_copy_of_a_retitled_book(tmp_path):
    root = kindle(tmp_path)
    d = StorageDevice(root, "Kindle", "kindle")
    src = tmp_path / "b"
    src.write_bytes(b"x" * 10)
    d.send(src, "Old - A [q12345678].pdf", quiet)
    d.send(src, "Old - A [q12345678].azw3", quiet)
    d.send(src, "New - A [q12345678].azw3", quiet)
    d.send(src, "New - A [q99999999].azw3", quiet)
    assert sorted(b.name for b in d.list_books()) == ["New - A [q99999999].azw3", "Old - A [q12345678].azw3"]


def test_no_usb_leaves_real_devices_alone(tmp_path):
    """Run as a person would start it, because this switch protects whatever is plugged in."""
    import re
    import subprocess
    import sys
    import time
    import urllib.request
    from http.cookiejar import CookieJar
    module, scanner = ("usb", "UsbScanner") if sys.platform == "darwin" else ("mtp", "MtpScanner")
    p = subprocess.Popen([sys.executable, "-c", f"import quire.devices.storage as s, quire.devices.{module} as m, sys\n"
                          "def no(*a): print('TOUCHED', flush=True); raise SystemError\n"
                          f"s.scan = no; m.{scanner} = no\nfrom quire.__main__ import main\nsys.exit(main(sys.argv[1:]))",
                          "--no-open", "--no-usb", "--library", str(tmp_path / "lib")], stdout=subprocess.PIPE, text=True,
                         env={**os.environ, "USERPROFILE": str(tmp_path), "HOME": str(tmp_path)})
    try:
        address = re.search(r"http://\S+", p.stdout.readline()).group(0)
        plain = re.sub(r"//[^:/]+", "//127.0.0.1", address)
        host = re.search(r"//([^/]+)", address).group(1)
        jar = CookieJar()
        web = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), type("N", (urllib.request.HTTPRedirectHandler,), {"redirect_request": lambda *a: None}))
        try:
            web.open(urllib.request.Request(plain, headers={"Host": host}))
        except urllib.error.HTTPError as e:
            cookie = e.headers["Set-Cookie"].split(";")[0]
        time.sleep(1.5)
        got = urllib.request.urlopen(urllib.request.Request(plain.split("?")[0] + "api/devices", headers={"Host": host, "Cookie": cookie, "X-Quire": "1"})).read()
        assert b'"devices":[]' in got.replace(b" ", b"").replace(b"\n", b"")
    finally:
        p.kill()
    assert "TOUCHED" not in p.stdout.read()
