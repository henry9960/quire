import io
import os

import pytest
from helpers import epub

from quire import mail
from quire.library import Library
from quire.server import create_app
from quire.service import Service
from quire.util import QuireError

H = {"X-Quire": "1"}


@pytest.fixture
def web(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    app = create_app(s, "secret")
    c = app.test_client()
    c.environ_base["HTTP_X_QUIRE"] = "1"  # as the interface sends with every request
    c.get("/?t=secret")
    c.service = s
    yield c
    s.close()


def test_access_rules(web):
    fresh = web.application.test_client()
    assert fresh.get("/api/books").status_code == 403
    assert fresh.get("/?t=nope").status_code == 403
    assert web.get("/api/books").status_code == 200
    assert web.get("/api/books", headers={"Host": "evil.example"}).status_code == 403
    for r in (web.post("/api/trash/empty", headers={"X-Quire": ""}), web.get("/api/lookup?title=x", headers={"X-Quire": ""}),
              web.get("/api/books", headers={"X-Quire": ""})):
        assert r.status_code == 403
    assert web.post("/api/trash/empty", headers=H).status_code == 200
    for path in ("/static/../server.py", "/static/..%2fserver.py", "/static/%2e%2e/server.py"):
        assert web.get(path).status_code == 404


def test_upload_and_read(web, tmp_path):
    src = epub(tmp_path / "a.epub", extra={"OEBPS/text/evil.js": "alert(1)"})
    r = web.post("/api/import", headers=H, data={"files": [(io.BytesIO(src.read_bytes()), "..\\..\\a.epub")]})
    assert r.status_code == 202
    import time
    while web.get("/api/jobs").json["jobs"][0]["state"] in ("waiting", "running"):
        time.sleep(0.05)
    b = web.get("/api/books").json["books"][0]
    info = web.get(f"/api/read/{b['id']}").json
    page = web.get(info["spine"][0])
    assert "script-src" not in page.headers["Content-Security-Policy"] and "sandbox" in page.headers["Content-Security-Policy"]
    assert b"Chapter 0" in page.data
    seen = {"If-None-Match": page.headers["ETag"]}
    kept = web.get(info["spine"][0], headers=seen)
    assert kept.status_code == 304 and kept.headers["Content-Security-Policy"] == page.headers["Content-Security-Policy"]
    file = next((tmp_path / "lib").rglob("*.epub"))
    os.utime(file, (1, 1))  # another file for the same book
    assert web.get(info["spine"][0], headers=seen).status_code == 200
    assert web.get(f"/read/{b['id']}/OEBPS/text/evil.js").status_code == 404
    assert web.get(f"/read/{b['id']}/../../../x").status_code == 404
    assert web.get(f"/thumb/{b['id']}").data[:2] == b"\xff\xd8"
    r = web.patch(f"/api/books/{b['id']}", headers=H, json={"rating": 9})
    assert r.status_code == 400 and "rating" in r.json["error"]
    assert web.patch(f"/api/books/{b['id']}", headers=H, data="x").status_code == 400
    assert web.post("/api/books/delete", headers=H, json={"ids": ["1"]}).status_code == 400


def test_mail_settings():
    good = {"kindle": "me_1@kindle.com", "sender": "a@b.co", "host": "smtp.b.co", "port": "587"}
    assert mail.check_settings(good)["port"] == 587
    for change in ({"kindle": "me@evil.com"}, {"kindle": "a@kindle.com\nBcc: x@y.z"}, {"sender": "nope"}, {"host": "a b"}, {"port": "x"}):
        with pytest.raises(QuireError):
            mail.check_settings(good | change)


def test_email_message(monkeypatch, tmp_path):
    sent = []

    class Server:
        esmtp_features = {"size": "35000000"}

        def send_message(self, m):
            sent.append(m)

        def quit(self):
            pass
    monkeypatch.setattr(mail, "connect", lambda s, p: Server())
    s = mail.check_settings({"kindle": "me@kindle.com", "sender": "a@b.co", "host": "h.co"})
    p = tmp_path / "x.epub"
    p.write_bytes(b"data")
    mail.send(s, "pw", p, "Tïtle\r\nBcc: evil@x.y", "epub")
    (m,) = sent
    assert m["To"] == "me@kindle.com" and m["Bcc"] is None
    (a,) = m.iter_attachments()
    assert a.get_payload(decode=True) == b"data" and a.get_filename().endswith(".epub")
    p.write_bytes(b"0" * 40_000_000)
    with pytest.raises(QuireError, match="too big"):
        mail.send(s, "pw", p, "T", "epub")
    with pytest.raises(QuireError):
        mail.send(s, "pw", p, "T", "azw3")


def test_uploads_keep_their_type(web, tmp_path):
    import time
    from quire.meta import Meta
    from quire.convert import convert
    src = epub(tmp_path / "k.epub", title="K")
    convert(src, "epub", tmp_path / "k.azw3", "azw3", Meta(title="K", authors=["Z"]))
    files = [("Note One.txt", b"hello there"), ("Page.html", b"<p>hi"), ("K.azw3", (tmp_path / "k.azw3").read_bytes())]
    web.post("/api/import", headers=H, data={"files": [(io.BytesIO(d), n) for n, d in files]})
    while web.get("/api/jobs").json["jobs"][0]["state"] in ("waiting", "running"):
        time.sleep(0.05)
    got = sorted(f["format"] for b in web.get("/api/books").json["books"] for f in b["formats"])
    assert got == ["azw3", "html", "txt"]


def finished(web):
    import time
    while (j := [j for j in web.get("/api/jobs").json["jobs"] if j["kind"] not in ("sync", "details")][-1])["state"] in ("waiting", "running"):
        time.sleep(0.03)
    return j


def kindle_folder(web, tmp_path):
    k = tmp_path / "Kindle"
    (k / "documents").mkdir(parents=True)
    (k / "system" / "thumbnails").mkdir(parents=True)
    web.post("/api/folders", json={"path": str(k)})
    return k, next(d["id"] for d in web.get("/api/devices").json["devices"] if d["connection"] == "folder")


def test_add_and_send_in_one_step(web, tmp_path):
    from quire.convert import convert
    from quire.meta import Meta
    from quire.mobi_read import MobiFile
    k, device = kindle_folder(web, tmp_path)
    src = epub(tmp_path / "k.epub", title="One Step")
    convert(src, "epub", tmp_path / "k.azw3", "azw3", Meta(title="Kindle Only", authors=["Z"]))

    def go(files):
        r = web.post("/api/import", data={"send": device, "files": [(io.BytesIO(d), n) for n, d in files]})
        assert r.status_code == 202, r.json
        return finished(web)
    j = go([("a.epub", src.read_bytes()), ("b.mobi", (tmp_path / "k.azw3").read_bytes()), ("notes.txt", b"hello"), ("bad.xyz", b"?")])
    assert (j["kind"], j["ok"], j["failed"], j["percent"]) == ("addsend", 3, 1, 100), j
    sent = sorted(p.name.split(" - ")[0] + p.suffix for p in (k / "documents" / "Quire").iterdir())
    assert sent == ["Kindle Only.azw3", "One Step.azw3", "notes.azw3"]  # the first with the times of its chapters added
    assert all(MobiFile(p).main for p in (k / "documents" / "Quire").iterdir())
    j = go([("a.epub", src.read_bytes()), ("again.epub", src.read_bytes())])  # already here: sent all the same, once
    assert [r["result"] for r in j["results"]] == ["duplicate"] and j["ok"] == 1
    assert len(list((k / "documents" / "Quire").iterdir())) == 3
    assert not list(web.service.uploads.iterdir())


def test_add_and_send_says_when_a_book_was_only_added(web, tmp_path):
    import shutil
    k, device = kindle_folder(web, tmp_path)
    for n, to in enumerate(("email", "gone")):  # not set up, or unplugged a moment ago: the book is kept
        assert web.post("/api/import", data={"send": to, "files": [(io.BytesIO(b"x%d" % n), f"{to}.txt")]}).status_code == 202
        j = finished(web)
        assert j["failed"] == 1 and "in your library, but wasn't sent" in j["results"][0]["message"]
        assert web.get("/api/books").json["total"] == n + 1 and not list(web.service.uploads.iterdir())
    shutil.rmtree(k)
    web.post("/api/import", data={"send": device, "files": [(io.BytesIO(b"hello"), "a.txt")]})
    j = finished(web)
    assert j["failed"] == 1 and "in your library, but wasn't sent" in j["results"][0]["message"]
    assert web.get("/api/books").json["total"] == 3


def test_edits_reach_books_that_only_have_a_kindle_file(web, tmp_path):
    from quire.convert import convert
    from quire.formats import read
    from quire.meta import Meta
    from quire.mobi_read import MobiFile
    k, device = kindle_folder(web, tmp_path)
    src = epub(tmp_path / "k.epub")
    convert(src, "epub", tmp_path / "k.azw3", "azw3", Meta(title="Old", authors=["Z"], cover=read(src).cover))
    i = web.service.lib.add_file(tmp_path / "k.azw3")["book"]
    assert web.service.best_for(i, "kindle")[0] == web.service.lib.file(i, "azw3")  # untouched, so sent as it is
    web.patch(f"/api/books/{i}", json={"title": "N\u00e9w \u672c", "authors": ["A B", "C D"]})
    web.post(f"/api/devices/{device}/send", json={"ids": [i]})
    assert finished(web)["results"][0] == {"title": "N\u00e9w \u672c", "ok": True, "message": ""}
    (sent,) = (k / "documents" / "Quire").iterdir()
    m, old = MobiFile(sent), MobiFile(tmp_path / "k.azw3")
    assert (m.metadata().title, m.metadata().authors) == ("N\u00e9w \u672c", ["A B", "C D"])
    assert m.raw_text(m.kf8) == old.raw_text(old.kf8) and m.contents().files == old.contents().files
    assert MobiFile(web.service.lib.file(i, "azw3")).metadata().title == "Old"  # the library's own file is untouched


def test_browser_mode_answers_only_to_its_own_name(tmp_path):
    s = Service(Library(tmp_path / "lib2"))
    c = create_app(s, "secret", host="quire-1.localhost").test_client()
    assert c.get("/?t=secret").status_code == 403
    assert c.get("/?t=secret", headers={"Host": "quire-1.localhost:99"}).status_code == 302
    s.close()
