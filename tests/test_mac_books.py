"""What a Mac does in its own way. Those marked so run only there."""
import json
import os
import subprocess
import sys
import threading
import unicodedata
import uuid
import zipfile
from pathlib import Path

import pytest
from helpers import epub
from PIL import Image, ImageDraw
from test_library import lib, service, wait  # noqa: F401 - fixtures

from quire import articles, convert, keychain, mail, server
from quire.ideas._spelling import Speller
from quire.library import Library
from quire.service import _named_path, _pack
from quire.util import QuireError, same_place

mac = pytest.mark.skipif(sys.platform != "darwin", reason="Mac only")


# -- passwords -------------------------------------------------------------------------------------
@mac
def test_a_password_in_the_keychain(tmp_path, monkeypatch):
    """All in one test: while one keychain waits for an answer, the Mac makes every other program wait too."""
    monkeypatch.setattr(keychain, "PATIENCE", 10)
    _in_the_login_keychain()
    if os.environ.get("CI"):  # it changes which keychain the Mac uses
        _in_a_locked_keychain(tmp_path / "own.keychain-db")


def _in_the_login_keychain():
    target = f"Quire/test-{uuid.uuid4()}"
    try:
        assert mail.load_password(target) is None and not mail.has_password(target)
        mail.forget_password(target)
        for user, password in (("ada@example.com", "made-up"), ("ada@example.com", "p\u00e4ss w\u00f6rd \u6e2f\u306e\u706f \U0001f511"), ("bo@example.com", "another"), ("bo@example.com", "")):
            mail.save_password(user, password, target)
            assert mail.load_password(target) == password and mail.has_password(target)
        mail.Vault.save("x", "quite long " * 400, target)
        assert mail.Vault.load(target) == "quite long " * 400
        shown = subprocess.run(["security", "find-generic-password", "-s", target], capture_output=True, text=True, timeout=30)
        assert shown.returncode == 0 and '"acct"<blob>="x"' in shown.stdout
        found = []
        threads = [threading.Thread(target=lambda: found.append(mail.load_password(target))) for _ in range(5)]
        [t.start() for t in threads]
        [t.join(30) for t in threads]
        assert found == ["quite long " * 400] * 5
        mail.Vault.forget(target)
        assert mail.load_password(target) is None and not mail.has_password(target)
    finally:
        subprocess.run(["security", "delete-generic-password", "-s", target], capture_output=True, timeout=30)


def _in_a_locked_keychain(own):
    def security(*args):
        r = subprocess.run(["security", *map(str, args)], capture_output=True, text=True, timeout=30)
        assert r.returncode == 0, r.stderr
        return [line.strip().strip('"') for line in r.stdout.splitlines()]
    usual, every = security("default-keychain")[0], security("list-keychains", "-d", "user")
    security("create-keychain", "-p", "made-up", own)
    try:
        security("list-keychains", "-d", "user", "-s", own)
        security("default-keychain", "-s", own)
        # In a program of its own, since a running one goes on with the keychain that was the usual one when it began.
        r = subprocess.run([sys.executable, "-B", "-c", LOCKED, own], cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=100)
    finally:
        security("default-keychain", "-s", usual)
        security("list-keychains", "-d", "user", "-s", *every)
        security("delete-keychain", own)
    assert r.returncode == 0, r.stderr[-1500:]
    before, there, load, save = json.loads(r.stdout)
    assert (before, there) == ("made-up", True) and "Keychain" in load and "Keychain" in save, r.stdout


LOCKED = """
import json, os, subprocess, sys, time
from quire import keychain, mail
from quire.util import QuireError
keychain.PATIENCE = 8

def said(work):
    began = time.monotonic()
    try:
        return work()
    except QuireError as e:
        return str(e)
    finally:
        assert time.monotonic() - began < 12
mail.save_password("a@b.co", "made-up", "Quire/test")
out = [mail.load_password("Quire/test")]
subprocess.run(["security", "lock-keychain", sys.argv[1]], check=True, timeout=30)
out += [mail.has_password("Quire/test"), said(lambda: mail.load_password("Quire/test")), said(lambda: mail.save_password("a@b.co", "new", "Quire/test"))]
print(json.dumps(out), flush=True)
os._exit(0)  # the Mac still has its question open
"""


def test_a_question_nobody_answers(monkeypatch):
    class Words:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass
    monkeypatch.setattr(keychain, "_Words", Words)
    monkeypatch.setattr(keychain, "PATIENCE", .1)
    never = threading.Event()
    with pytest.raises(QuireError, match="got no answer"):
        keychain._ask(lambda w: never.wait(20))
    never.set()
    assert keychain._ask(lambda w: 5) == 5
    with pytest.raises(ZeroDivisionError):
        keychain._ask(lambda w: 1 / 0)
    for status, words in ((-128, "didn't let"), (-25293, "didn't let"), (-25308, "locked"), (-25300, "error -25300")):
        with pytest.raises(QuireError, match=words):
            keychain._check(status)
    assert keychain._check(0) is None


def test_which_store_is_used(monkeypatch):
    kept = {}
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(keychain, "save", lambda user, password, target: kept.update({target: password}))
    monkeypatch.setattr(keychain, "load", kept.get)
    monkeypatch.setattr(keychain, "has", kept.__contains__)
    monkeypatch.setattr(keychain, "forget", lambda target: kept.pop(target, None))
    mail.save_password("a", "b", "Quire/test")
    assert mail.load_password("Quire/test") == "b" and mail.has_password("Quire/test")
    mail.forget_password("Quire/test")
    assert mail.load_password("Quire/test") is None and not mail.has_password("Quire/test")
    monkeypatch.setattr(sys, "platform", "linux")
    assert mail.load_password() is None and not mail.has_password()
    with pytest.raises(QuireError, match="Mac's Keychain"):
        mail.save_password("a", "b")


def test_email_never_asks_a_mac_for_its_name(monkeypatch):
    """That can take a minute."""
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(mail.socket, "getfqdn", lambda *a: pytest.fail("asked"))
    monkeypatch.setattr(mail.smtplib.SMTP, "connect", lambda self, *a: (220, b""))
    monkeypatch.setattr(mail.smtplib.SMTP, "starttls", lambda self, **k: None)
    monkeypatch.setattr(mail.smtplib.SMTP, "login", lambda self, *a: None)
    for port in (465, 587):
        assert mail.connect({"host": "smtp.b.co", "port": port, "user": "a"}, "pw").local_hostname == "[127.0.0.1]"


# -- letters on covers ------------------------------------------------------------------------------
@pytest.mark.skipif(sys.platform not in ("win32", "darwin"), reason="needs the fonts of Windows or a Mac")
@pytest.mark.parametrize("names, text", [((articles._BOLD,), "Quay\u00e9\u0416\u03a9"), ((articles._PLAIN,), "Quay\u00e9\u0416\u03a9"), ((articles._JAPANESE,), "Q\u591c\u306e\u6e2f\u30ab"),
                                         ((articles._CHINESE,), "Q\u591c\u6e2f\u4e66\u66f8"), ((articles._KOREAN,), "Q\ubc24\uc758\ud56d\uad6c")])
def test_the_fonts_have_the_letters(names, text):
    face = articles._font(names, 60)
    assert Path(face.path).name.rsplit(".")[0] == unicodedata.normalize("NFC", names[0]).rsplit(".")[0], "a font that stands in for it"

    def drawn(c):
        im = Image.new("L", (90, 90))
        ImageDraw.Draw(im).text((5, 5), c, font=face, fill=255)
        return im.tobytes()
    assert drawn("\U0010fffe") not in {drawn(c) for c in text} and len({drawn(c) for c in text}) == len(text)
    if names != (articles._PLAIN,):
        assert any(w in face.getname()[1] for w in ("Bold", "W6")), face.getname()


# -- folders and files ------------------------------------------------------------------------------
def test_books_that_are_folders_and_a_macs_own_files(lib, service, tmp_path):  # noqa: F811
    """Apple Books keeps a book as a folder, and a Mac leaves files of its own on other systems' disks."""
    there = tmp_path / "Books"
    with zipfile.ZipFile(epub(tmp_path / "a.epub", title="Kept as a Folder")) as z:
        z.extractall(there / "One.epub")
    (there / "One.epub" / "page.html").write_text("<p>not a book of its own")
    (there / "One.epub" / ".DS_Store").write_bytes(b"\0\0\0\1Bud1")
    epub(there / "Two.epub", title="Two")
    for junk in ("._Two.epub", ".DS_Store", "._.DS_Store"):
        (there / junk).write_bytes(b"\0\x05\x16\x07" + bytes(60))
    view = wait(service.import_path(str(there)))
    assert view["failed"] == 0 and {r["title"] for r in view["results"]} == {"Kept as a Folder", "Two"}
    view = wait(service.import_path(str(there / "One.epub")))
    assert view["results"][0]["result"] == "duplicate" or lib.search()["total"] == 2
    with zipfile.ZipFile(_pack(there / "One.epub", tmp_path / "packed.epub")) as z:
        assert z.getinfo("mimetype").date_time[0] == 1980, "the time of packing would make it a different file each time"
    assert not list(service.uploads.iterdir())


def test_nothing_is_left_of_an_empty_author(lib, tmp_path):  # noqa: F811
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    author = lib.folder(i).parent
    (author / ".DS_Store").write_bytes(b"x")
    token = lib.delete([i])["tokens"]
    assert not author.exists() and lib.root.is_dir()
    (lib.trash / ".DS_Store").write_bytes(b"x")
    assert lib.trash_size()["items"] == 1 and len(lib.restore(token)["ids"]) == 1


def test_a_new_name_never_replaces_another_file(lib, tmp_path):  # noqa: F811
    i = lib.add_file(epub(tmp_path / "a.epub"))["book"]
    other = lib.folder(i) / lib._file_name("New", lib.book(i)["authors"], "epub")
    other.write_text("the person's own")
    lib.update(i, {"title": "New"})
    assert (lib.folder(i) / other.name).read_text() == "the person's own" and zipfile.is_zipfile(lib.file(i, "epub"))
    other = lib.folder(i) / other.name
    other.unlink()
    lib.update(i, {"title": "Newer"})
    assert "Newer" in lib.file(i, "epub").name


def test_other_capitals_and_accents(lib, tmp_path):  # noqa: F811
    i = lib.add_file(epub(tmp_path / "a.epub", title="Caf\u00e9", author="Zo\u00eb"))["book"]
    for title, author in (("CAF\u00c9", "ZO\u00cb"), ("Cafe\u0301", "Zoe\u0308"), ("caf\u00e9", "zo\u00eb")):
        lib.update(i, {"title": title, "authors": [author]})
        lib.add_format(i, epub(tmp_path / "b.epub", title=title), "epub")
        assert lib.file(i, "epub").is_file() and len([p for p in lib.folder(i).iterdir() if p.suffix == ".epub"]) == 1
    token = lib.delete([i])["tokens"]
    (back,) = lib.restore(token)["ids"]
    assert lib.file(back, "epub").is_file()
    root = lib.root
    lib.close()
    again = Library(root)
    assert again.file(back, "epub").is_file() and again.search("cafe")["total"] == 1
    again.close()


@mac
def test_its_own_library_by_another_name(lib, service):  # noqa: F811
    for name in (str(lib.root).upper(), unicodedata.normalize("NFD", str(lib.root))):
        if same_place(Path(name), lib.root):  # disks can be set up to tell capitals apart
            with pytest.raises(QuireError, match="own library"):
                service.import_path(name)


@mac
def test_a_folder_the_mac_keeps_quire_out_of(service, tmp_path):  # noqa: F811
    (tmp_path / "kept").mkdir()
    (tmp_path / "kept").chmod(0)
    try:
        with pytest.raises(QuireError, match="didn't let Quire look"):
            service.import_path(str(tmp_path / "kept"))
    finally:
        (tmp_path / "kept").chmod(0o700)


@pytest.mark.skipif(sys.platform == "win32", reason="a Terminal writes paths so")
def test_a_path_as_terminal_writes_it(tmp_path):
    book = epub(tmp_path / "It's a (long) name.epub")
    escaped = str(book).replace(" ", "\\ ").replace("'", "\\'").replace("(", "\\(").replace(")", "\\)")
    assert _named_path(escaped + " ") == _named_path(f'"{book}"') == _named_path(str(book)) == book
    assert not _named_path("/nowhere/it's").exists()


@mac
def test_a_folder_in_finder(tmp_path):
    with pytest.raises(QuireError, match="missing"):
        server.open_folder(tmp_path / "none")
    server.open_folder(tmp_path)


def test_calibre_on_a_mac(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(convert.shutil, "which", lambda name: None)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    exe = tmp_path / "Applications" / "calibre.app" / "Contents" / "MacOS" / "ebook-convert"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    if not Path("/Applications/calibre.app").exists():
        assert convert.find_calibre() == str(exe)


# -- spelling ---------------------------------------------------------------------------------------
@mac
def test_the_macs_spell_checker():
    found = []

    def work():
        with Speller() as real:
            found.append(real and [real(w) for w in ("lantern", "colour", "color", "lanternofthe", "na\u00efve", "two words")])
    threads = [threading.Thread(target=work) for _ in range(2)]
    [t.start() for t in threads]
    [t.join(60) for t in threads]
    assert found == [[True, True, True, False, True, True]] * 2


@mac
def test_without_a_spell_checker(monkeypatch):
    monkeypatch.setattr("quire.ideas._spelling.MAC", "raise SystemExit")
    with Speller() as real:
        assert real is None
    monkeypatch.setattr("quire.ideas._spelling.MAC", "print(1, flush=True)")
    with Speller() as real:
        assert real("anything") and real("lanternofthe")  # not sure, so left alone
