"""The setup of Find books, a search and a download, all really run. The website is a stand-in on this computer: no login, no Z-Library.

It downloads about 100 MB, so it only runs when asked: QUIRE_REAL_SETUP=1. .github/workflows/mac-search.yml does that on a Mac."""
import json
import os
import shutil
import signal
import socket
import ssl
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from quire import setup_search, zlibrary_source
from quire.sources import Finder
from quire.tools import fetch_program, find_program, own_program

pytestmark = pytest.mark.skipif(not os.environ.get("QUIRE_REAL_SETUP"), reason="downloads the real search program")
APP = Path(setup_search.__file__).parents[1]
MAC = sys.platform == "darwin"
BOOK = {"id": 7, "hash": "abc", "title": "Emma", "author": "Jane Austen", "extension": "epub", "filesize": 12, "rating": "4.5", "language": "english"}


@pytest.fixture(autouse=True)
def from_finder(monkeypatch):
    """What an app opened from Finder gets."""
    if MAC:
        monkeypatch.setenv("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")
        for name in ("LANG", "LC_ALL", "LC_CTYPE", "VIRTUAL_ENV"):
            monkeypatch.delenv(name, raising=False)


def start(python=sys.executable):
    alone = {} if os.name == "nt" else {"process_group": 0}
    return subprocess.Popen([python, "-m", "quire.setup_search"], cwd=APP, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding="utf-8", errors="replace", **alone)


def finish(python=sys.executable):
    p = start(python)
    said = p.communicate(timeout=600)[0]
    print(said)
    assert p.returncode == 0 and "answered with 13 tools" in said
    return said


def test_setup(tmp_path):
    if (APP / "quire/integrations/zlibrary/node_modules").exists() and not os.environ.get("CI"):
        pytest.skip("this computer's own setup is left as it is")
    for name in ("node", "uv"):  # Quire's own copies, whatever this computer has
        assert setup_search.version(fetch_program(name)) >= {"node": setup_search.NODE, "uv": setup_search.UV}[name]
        assert find_program(name) == own_program(name)
    first = start()
    for line in first.stdout:  # stopped half-way through the Python packages
        if line.startswith("2 of 3"):
            time.sleep(1.5)
            break
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(first.pid)], capture_output=True)
    else:
        os.killpg(first.pid, signal.SIGKILL)
    first.communicate()
    said = finish()
    assert "1 of 3" not in said and "3 of 3" in said
    assert "of 3" not in finish("/usr/bin/python3" if MAC else sys.executable)  # Apple's own is an older Python
    # A folder copied from the other kind of computer brings a Python along that can't work here.
    folder = setup_search.PYTHON.parent
    folder.rename(folder.with_name("bin" if os.name == "nt" else "Scripts"))
    assert "2 of 3" in finish()


@pytest.fixture
def website(tmp_path, monkeypatch):
    """A Z-Library of one book, over HTTPS, and Quire set up for it with files as Windows writes them."""
    class Site(BaseHTTPRequestHandler):
        stuck, stopping, logins = False, threading.Event(), 0

        def answer(self):
            given = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            if self.stuck:
                self.stopping.wait(60)
            kind, body = "application/json", None
            if self.path == "/eapi/user/login" and "email=me%40example.org&password=two+words" == given:
                body = {"success": 1, "user": {"id": 1, "remix_userkey": "key"}}
                Site.logins += 1
            elif self.path == "/eapi/book/search":
                body = {"success": 1, "books": [BOOK]}
            elif self.path == "/eapi/book/7/abc/file":
                body = {"success": 1, "file": {"downloadLink": "/get/emma.epub"}}
            elif self.path == "/get/emma.epub":
                kind, body = "application/epub+zip", b"example book"
            data = body if isinstance(body, bytes) else json.dumps(body).encode()
            self.send_response(200 if body else 400)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        do_GET = do_POST = answer

        def log_message(self, *_):
            pass

    (tmp_path / "ssl.cnf").write_text("[req]\ndistinguished_name=n\nx509_extensions=e\nprompt=no\n[n]\nCN=localhost\n"
                                      "[e]\nsubjectAltName=DNS:localhost\nbasicConstraints=critical,CA:TRUE\n")
    subprocess.run([shutil.which("openssl"), "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-config", "ssl.cnf",
                    "-keyout", "key.pem", "-out", "cert.pem"], cwd=tmp_path, check=True, capture_output=True)
    monkeypatch.setattr(socket, "getfqdn", lambda name="": name)  # a Mac may take half a minute to look its own name up
    server = ThreadingHTTPServer(("127.0.0.1", 0), Site)
    server.daemon_threads = True
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(tmp_path / "cert.pem", tmp_path / "key.pem")
    server.socket = context.wrap_socket(server.socket, server_side=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for name in ("ZLIB_EMAIL", "ZLIB_PASSWORD", "ZLIBRARY_EMAIL", "ZLIBRARY_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "cert.pem"))
    monkeypatch.setenv("QUIRE_CUSTOM_SOURCES_FILE", str(tmp_path / "quire_sources.json"))
    (tmp_path / "quire_sources.json").write_bytes((APP / "quire_sources.json").read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    (tmp_path / ".env").write_bytes(b"ZLIB_EMAIL=me@example.org\r\nZLIB_PASSWORD=two words\r\nZLIBRARY_EAPI_DOMAIN=localhost:%d\r\n" % server.server_port)
    yield Site
    Site.stopping.set()
    server.shutdown()
    server.server_close()


def test_a_refused_login_is_called_that(website, monkeypatch):
    monkeypatch.setenv("ZLIB_PASSWORD", "wrong")  # comes before the one in the file
    problem, = Finder().search("Emma")["problems"]
    zlibrary_source.shut_session()
    assert "Check your email and password" in problem["message"]


def test_search_and_download(website, tmp_path):
    finder, began = Finder(), time.monotonic()
    answer = finder.search("Emma")
    took = time.monotonic() - began
    print(f"The search took {took:.1f} seconds")
    assert not answer["problems"] and took < 30
    row, = answer["results"]
    assert (row["title"], row["authors"], row["format"], row["rating"]) == ("Emma", ["Jane Austen"], "epub", 4.5)
    source, book = finder.result(row["key"])
    (tmp_path / "out").mkdir()
    source.fetch(book, tmp_path / "out" / "book", lambda _: None)
    print(f"With the download {time.monotonic() - began:.1f} seconds")
    assert (tmp_path / "out" / "book").read_bytes() == b"example book"
    began = time.monotonic()
    assert finder.search("Emma")["results"]
    print(f"A second search took {time.monotonic() - began:.2f} seconds")
    assert website.logins == 1 and zlibrary_source._session.open  # one sign-in did for all of it
    zlibrary_source.shut_session()
    assert [f.name for f in (tmp_path / "out").iterdir()] == ["book"]


@pytest.mark.skipif(os.name == "nt", reason="Windows has no process groups")
def test_a_stuck_website_leaves_nothing_running(website):
    def running():
        return subprocess.run(["pgrep", "-f", "python_bridge.py"], capture_output=True, text=True).stdout.split()
    website.stuck = True
    source = Finder().sources()[0]
    seen = []

    def watch():
        while not seen:
            seen.extend(running())
            time.sleep(0.2)
    threading.Thread(target=watch, daemon=True).start()
    with pytest.raises(subprocess.TimeoutExpired):
        zlibrary_source._run([find_program("node"), str(zlibrary_source.BRIDGE)],
                             json.dumps({"operation": "search", "args": {"query": "Emma", "count": 30}}), 15, {**os.environ, **source._env})
    time.sleep(1)
    assert seen and not running()


@pytest.mark.skipif(not MAC, reason="a Mac's own list of certificates")
def test_the_macs_certificates_open_a_website():
    test = "import urllib.request; print(urllib.request.urlopen('https://pypi.org/simple/pip/', timeout=30).status)"
    p = subprocess.run([sys.executable, "-c", test], env={**os.environ, "SSL_CERT_FILE": "/etc/ssl/cert.pem"}, capture_output=True, text=True)
    assert p.stdout.strip() == "200", p.stderr
