"""Z-Library acquisition, metadata lookup, HTTP safety and assistant integration."""
import email.utils
import json
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import pytest
from helpers import epub, png
from PIL import Image
from quire import mcp, online, sources
from quire.library import Library
from quire.meta import Meta
from quire.server import create_app, site_of
from quire.service import Service
from quire.sources import BookSource, Found, Web
from quire.util import QuireError

FOUND = {"source": "Open Library", "title": "Emma: A Novel", "authors": ["Jane Austen"], "pubdate": "1815", "publisher": "Someone", "tags": ["Classics"], "isbn": "", "description": "Handsome, clever and rich.", "cover_url": "https://covers.openlibrary.org/b/id/1-L.jpg"}

class FakeZLibrary(BookSource):
    id, name, home = "zlibrary", "Z-Library", "https://example.org/"
    def search(self, query):
        return [Found("The Test Book", ["ZoÃ« ÃœnÃ¯code"], where="private-handle", rating=4.25)]
    def fetch(self, book, dest, progress):
        epub(dest)
        progress(1.0)

@pytest.fixture
def service(tmp_path):
    s = Service(Library(tmp_path / "lib"))
    s.finder._source = FakeZLibrary()
    yield s
    s.close()


def wait(service, job):
    end = time.monotonic() + 20
    while job.state in ("waiting", "running") and time.monotonic() < end:
        time.sleep(.02)
    return job.view()



def test_only_blanks_and_only_sure_matches(monkeypatch):
    monkeypatch.setattr(online, "search", lambda *a: [FOUND])
    got = online.blanks(Meta(title="Emma", authors=["Jane Austen"], pubdate="1816"))
    assert set(got) == {"description", "tags", "cover_url"}  # the date is there already; the publisher is another edition's
    monkeypatch.setattr(online, "search", lambda *a: [{**FOUND, "description": "", "work": "/works/OL1W"}])
    monkeypatch.setattr(online, "_get", lambda url, limit: json.dumps({"result": {"/works/OL1W": {"description": "A matchmaker is wrong."}}}).encode())
    assert online.blanks(Meta(title="Emma", authors=["Jane Austen"]))["description"] == "A matchmaker is wrong."
    monkeypatch.setattr(online, "search", lambda *a: [FOUND])
    assert online.blanks(Meta(title="Emma", authors=["Someone Else"])) == {}
    assert online.blanks(Meta(title="Emma's World", authors=["Jane Austen"])) == {}
    assert online.blanks(Meta(title="Emma")) == {}
    monkeypatch.setattr(online, "search", lambda *a: pytest.fail("nothing is missing"))
    assert online.blanks(Meta(title="E", authors=["J"], description="d", pubdate="1", publisher="p", tags=["t"], cover=b"c")) == {}



def test_blanks_are_filled_after_adding(service, tmp_path, monkeypatch):
    monkeypatch.setattr(online, "search", lambda title, *a: [{**FOUND, "title": title, "authors": ["Zo\u00eb \u00dcn\u00efcode"]}])
    monkeypatch.setattr(online, "fetch_cover", lambda url: pytest.fail("it has a cover"))
    wait(service, service.import_files([epub(tmp_path / "a.epub")]))
    end = time.monotonic() + 10
    while not service.filled and time.monotonic() < end:
        time.sleep(.02)
    b = service.lib.search()["books"][0]
    b = service.lib.book(b["id"])
    assert b["description"] == FOUND["description"] and b["pubdate"].startswith("1847") and b["tags"] == ["Classics"]
    # A book from before keeps its tags, and only what is missing comes in. Then it isn't looked up again by itself.
    service.lib.update(b["id"], {"description": "", "tags": [], "publisher": "My own"})
    service.lib.set_setting("looked", [])
    wait(service, service.fill_blanks([b["id"]], later=True))
    b = service.lib.book(b["id"])
    assert b["description"] == FOUND["description"] and b["tags"] == [] and b["publisher"] == "My own" and service.lib.setting("looked", []) == [b["id"]]



@pytest.fixture
def running(service, tmp_path, monkeypatch):
    from waitress import create_server
    app = create_app(service, token="t", host="q.localhost", agent_token="agent")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    server = create_server(app, sockets=[sock], threads=4)
    threading.Thread(target=server.run, daemon=True).start()
    note = tmp_path / "agent.json"
    note.write_text(json.dumps({"port": sock.getsockname()[1], "host": "q.localhost", "token": "agent"}))
    monkeypatch.setattr(mcp, "agent_file", lambda library: note)
    yield mcp.Quire(tmp_path / "lib", start=False)
    server.close()



def call(quire, name, **given):
    r = mcp.answer(quire, {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": given}})["result"]
    return r["isError"], r["content"][0]["text"] if r["isError"] else json.loads(r["content"][0]["text"])



def test_an_assistant_finds_adds_and_sends(running, service, tmp_path):
    k = tmp_path / "Kindle"
    (k / "documents").mkdir(parents=True)
    (k / "system" / "thumbnails").mkdir(parents=True)
    bad, got = call(running, "find_books", query="test")
    assert not bad and [r["title"] for r in got["results"]][:1] == ["The Test Book"] and not any(r["source_name"] == "Shy Site" for r in got["results"])
    bad, book = call(running, "get_book", key=got["results"][0]["key"], send_to_kindle=True)
    assert not bad and book["result"] == "added to the library" and "No Kindle is connected" in book["not_sent"]
    service.lib.set_setting("folders", [str(k)])
    service.devices.rescan()
    bad, sent = call(running, "send_to_kindle", book_ids=[book["book_id"]])
    assert not bad, sent
    assert sent["books"][0]["ok"] and len(list((k / "documents" / "Quire").iterdir())) == 1
    assert call(running, "kindle_status")[1]["devices"][0]["profile"] == "kindle"
    assert call(running, "search_library", query="test")[1]["total"] == 1
    service.lib.set_notes(book["book_id"], "for me only")
    assert call(running, "book_details", book_id=book["book_id"])[1]["title"] == "The Test Book"
    assert "for me only" not in json.dumps(running.ask(f"/api/books/{book['book_id']}"))
    assert call(running, "get_book", key="nonsense")[0] and call(running, "book_details", wrong=1)[0]



def test_an_assistant_can_do_no_more_than_that(service):
    web = create_app(service, token="t", agent_token="agent").test_client()
    ask = lambda method, path, key="agent": getattr(web, method)(path, headers={"X-Quire-Agent": key, "X-Quire": "1"}, json={}).status_code  # noqa: E731
    assert ask("get", "/api/books") == 200 and ask("get", "/api/books", "wrong") == 403
    for method, path in (("post", "/api/books/delete"), ("patch", "/api/books/1"), ("post", "/api/devices/x/remove"), ("get", "/api/settings"), ("post", "/api/sources"),
                         ("put", "/api/settings/mail"), ("post", "/api/import/path"), ("post", "/api/export"), ("post", "/api/quit"), ("get", "/"), ("post", "/api/trash/empty"), ("put", "/api/books/1/notes")):
        assert ask(method, path) == 403, path
    none = create_app(service, token="t").test_client()
    assert none.get("/api/books", headers={"X-Quire-Agent": ""}).status_code == 403
    assert none.get("/api/books", headers={"X-Quire-Agent": "None"}).status_code == 403



def test_mcp_over_a_pipe(tmp_path):
    asks = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-03-26"}}, {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_sources"}},
            {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
    script = Path(__file__).parent.parent / "quire_mcp.py"
    p = subprocess.run([sys.executable, str(script), "--no-start", "--library", str(tmp_path / "none")], cwd=tmp_path,
                       input="not json\n" + "\n".join(map(json.dumps, asks)) + "\n", capture_output=True, text=True, encoding="utf-8", timeout=30)
    got = [json.loads(x) for x in p.stdout.splitlines()]
    assert got.pop(0)["error"]["code"] == -32700
    got.sort(key=lambda g: g["id"])  # a tool may take its time, so the answers come as they are ready
    assert [g["id"] for g in got] == [1, 2, 3, 4], p.stderr
    assert got[0]["result"]["protocolVersion"] == "2025-03-26" and len(got[1]["result"]["tools"]) == 9
    assert got[2]["result"]["isError"] and "isn't open" in got[2]["result"]["content"][0]["text"] and got[3]["error"]["code"] == -32601



def test_web_routes(service):
    web = create_app(service, token="t").test_client()
    web.set_cookie("quire_session", "t")
    h = {"X-Quire": "1"}
    assert web.post("/api/sources", headers=h, json={}).status_code == 405
    assert [x["name"] for x in web.get("/api/sources", headers=h).json["sources"]] == ["Z-Library"]
    got = web.get("/api/find?q=test", headers=h).json
    key = next(r["key"] for r in got["results"] if r["title"] == "The Test Book")
    assert web.post("/api/get", headers=h, json={"key": key}).status_code == 202
    assert web.put("/api/settings/lookup", headers=h, json={"on": False}).status_code in (404, 405)  # it always looks



def test_odd_messages_dont_end_the_mcp_server(tmp_path):
    asks = [b"{oops", b"[" * 200_000, b"\xff\xfe", b"7", b"[]", b"", b'{"id":1,"method":"tools/call","params":[1]}', b'{"id":2,"method":["x"]}', b'{"id":3,"method":"tools/call","params":{"name":["x"]}}',
            b'[{"id":4,"method":"ping"},{"method":"notifications/x"},{"id":5,"method":"ping"}]', b'{"id":6,"method":"ping"}']
    p = subprocess.run([sys.executable, str(Path(__file__).parent.parent / "quire_mcp.py"), "--no-start", "--library", str(tmp_path)], input=b"\n".join(asks), capture_output=True, timeout=30)
    got = [json.loads(x) for x in p.stdout.splitlines()]
    (both,) = [g for g in got if isinstance(g, list)]  # a batch gets one answer
    assert p.returncode == 0 and [g["id"] for g in both] == [4, 5]
    codes = {(g["id"], g.get("error", {}).get("code")) for g in got if g is not both}
    assert codes == {(None, -32700), (None, -32600), (1, -32602), (2, -32600), (3, -32602), (6, None)}



def test_values_have_to_fit_the_schema(running, monkeypatch):
    monkeypatch.setattr(running, "ask", lambda *_: 1 / 0)
    for name, given, said in (("get_book", {"key": "k", "send_to_kindle": "false"}, "true or false"), ("send_to_kindle", {"book_ids": "12"}, "a list"), ("send_to_kindle", {"book_ids": []}, "1 to 50"),
                              ("send_to_kindle", {"book_ids": [True]}, "whole number"), ("book_details", {"book_id": "abc"}, "whole number"), ("read_ahead", {"book_id": 1, "start": -1}, "0 or more")):
        bad, text = call(running, name, **given)
        assert bad and said in text, text
    for t in mcp.TOOLS:
        assert all(p.get("description") for p in t["inputSchema"]["properties"].values()), t["name"]



def test_a_slow_answer_is_not_asked_for_twice(running, monkeypatch, capsys):
    asked = []

    def slow(method, path, data):
        asked.append((method, path))
        raise TimeoutError
    monkeypatch.setattr(running, "_ask", slow)
    bad, text = call(running, "get_book", key="k")
    assert bad and "may still be doing this" in text and asked == [("POST", "/api/get")]
    monkeypatch.setattr(running, "ask", lambda *_: {}["https://example.org/opds/private-key"])
    bad, text = call(running, "list_sources")
    said = capsys.readouterr()
    assert bad and "private-key" not in text and "KeyError" in said.err and not said.out



@pytest.fixture
def shaky():
    """A website that fails in the way its address says, as often as `left` says."""
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, dict(self.headers)))
            how = self.path.strip("/")
            if how == "session":
                ok = "Cookie" not in self.headers
                self.send_response(200 if ok else 401)
            elif how == "away":
                self.send_response(302)
                self.send_header("Location", f"http://localhost:{server.server_port}/fine")
            elif how != "fine" and server.left:
                server.left -= 1
                if how == "drop":
                    return self.connection.close()
                if how in ("busy", "502"):
                    self.send_response(429 if how == "busy" else 502)
                    self.send_header("Retry-After", server.after)
                else:
                    self.send_response(200)
                    self.send_header(*(("Content-Length", "99") if how == "short" else ("Transfer-Encoding", "chunked")))
                    self.end_headers()
                    self.wfile.write(b"3\r\nab")
                    return self.connection.shutdown(2)
            else:
                self.send_response(200)
            self.send_header("Set-Cookie", "session=old")
            self.send_header("Content-Length", "4")
            self.end_headers()
            self.wfile.write(b"book")

        def log_message(self, *a):
            pass
    seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    server.address, server.seen, server.left, server.after = f"http://127.0.0.1:{server.server_port}", seen, 1, ""
    yield server
    server.shutdown()
    server.server_close()



@pytest.mark.parametrize("how", ["drop", "502", "short", "chunked"])
def test_a_dropped_connection_is_tried_again(shaky, tmp_path, monkeypatch, how):
    monkeypatch.setattr(Web, "pause", 0)
    w = Web(shaky.address, 0)
    assert w.read(f"{shaky.address}/{how}") == b"book"
    shaky.left = 1
    w.save(f"{shaky.address}/{how}", tmp_path / "b")
    assert (tmp_path / "b").read_bytes() == b"book" and len(shaky.seen) == 4
    shaky.left = 9
    with pytest.raises(QuireError):
        w.save(f"{shaky.address}/{how}", tmp_path / "b")
    assert len(shaky.seen) == 6  # once more, and no more than that
    monkeypatch.setenv("QUIRE_RETRIES", "0")
    with pytest.raises(QuireError):
        Web(shaky.address, 0).read(f"{shaky.address}/{how}")
    assert len(shaky.seen) == 7



def test_slowing_down_and_signing_in_again(shaky):
    later = email.utils.formatdate(time.time() + 600, usegmt=True)
    for after, least, most in (("5", 3, 5), (later, 590, 601), ("soon", 55, 60), ("999999", 3590, 3600.001)):
        shaky.left, shaky.after, w = 1, after, Web(shaky.address, 0)
        with pytest.raises(QuireError, match="HTTP 429"):
            w.read(f"{shaky.address}/busy")
        assert least <= w._rest - time.monotonic() <= most, after
    w = Web(shaky.address, 0, ("me", "pw"))
    w.read(f"{shaky.address}/fine")  # leaves a cookie, which the site then forgets
    assert w.read(f"{shaky.address}/session") == b"book"
    w = Web(shaky.address, 0)
    w.read(f"{shaky.address}/fine")
    with pytest.raises(QuireError, match="needs a sign-in"):
        w.read(f"{shaky.address}/session")



def test_a_full_disk_is_not_the_websites_fault(shaky, tmp_path):
    with pytest.raises(QuireError, match="couldn't be saved on this computer"):
        Web(shaky.address, 0).save(f"{shaky.address}/fine", tmp_path / "nowhere" / "b")



def test_only_the_website_is_shown_of_a_fair_address():
    assert site_of("https://example.org?apikey=hush") == "https://example.org"



def test_a_catalogue_whose_address_changes(shaky, monkeypatch):
    """Another website's name can be public when it is checked, and lead to this computer when it is used."""
    w = Web(shaky.address, 0)
    assert w.read(f"{shaky.address}/fine") == b"book"  # the person's own choice may be on their own network
    monkeypatch.setattr(Web, "allow", lambda self, url: None)
    before = len(shaky.seen)
    with pytest.raises(QuireError, match="private address"):
        w.read(f"{shaky.address.replace('127.0.0.1', 'localhost')}/fine")
    assert len(shaky.seen) == before


@pytest.mark.parametrize("size, taken", [((330, 500), True), ((120, 180), False)])
def test_a_book_keeps_the_cover_it_had_in_discover(service, monkeypatch, size, taken):
    monkeypatch.setattr(online, "search", lambda *a: [])
    asked = []
    monkeypatch.setattr(online, "fetch_cover", lambda url: asked.append(url) or png("red", size, "JPEG"))
    key = service.finder.search("test")["results"][0]["key"]
    done = wait(service, service.acquire(key, cover=77))
    book = done["results"][0]["book"]
    with Image.open(service.lib.cover_path(book)) as im:
        red = im.convert("RGB").getpixel((5, 5))[0] > 200
    assert asked == ["https://covers.openlibrary.org/b/id/77-L.jpg"] and red is taken  # a tiny one isn't better than the file's own


def test_a_book_arrives_also_when_its_cover_doesnt(service, monkeypatch):
    def broken(url):
        raise QuireError("no")
    monkeypatch.setattr(online, "search", lambda *a: [])
    monkeypatch.setattr(online, "fetch_cover", broken)
    key = service.finder.search("test")["results"][0]["key"]
    assert wait(service, service.acquire(key, cover=77))["results"][0]["ok"]
