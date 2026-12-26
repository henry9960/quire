"""The local web API behind the interface.

It listens on 127.0.0.1 only. Any web page can still send requests to a local port, so every
request must carry this session's cookie and a local Host, and every change needs a header that
other sites cannot send.
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import posixpath
import re
import secrets
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from collections import OrderedDict
from pathlib import Path
from urllib.parse import quote, urlsplit

from flask import Flask, Response, g, jsonify, redirect, request, send_file
from werkzeug.exceptions import HTTPException

from . import __version__, clippings, convert, mail, online, setup_search, sidecar, zlibrary_source
from .epub import Epub, parse_html
from .jobs import Job
from .service import Service
from .util import QuireError, safe_name
from .xhtml import clean, serialise

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("quire")
MAX_REQUEST = 1 << 30
APP_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: "
           "https://covers.openlibrary.org https://archive.org https://*.archive.org https://books.google.com https://books.googleusercontent.com; "
           "media-src 'self' blob:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Book content is untrusted: no scripts, no network, and a sandbox even if opened on its own.
BOOK_CSP = ("default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
            "media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-same-origin")
BOOK_TYPES = {".css": "text/css", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif",
              ".webp": "image/webp", ".svg": "image/svg+xml", ".ttf": "font/ttf", ".otf": "font/otf", ".woff": "font/woff",
              ".woff2": "font/woff2", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "video/mp4"}


AGENT_MAY = {"list_books", "one_book", "all_clippings", "jobs", "devices", "device_send", "email", "sources", "find", "get_book"}


class OpenBooks:
    """Keeps the last few EPUBs open so turning pages is quick."""

    def __init__(self, size: int = 3):
        self.size, self.lock, self.books = size, threading.RLock(), OrderedDict()

    def use(self, path: Path, action):
        key = (str(path), path.stat().st_mtime_ns)
        with self.lock:
            book = self.books.pop(key, None) or Epub(path.read_bytes())
            self.books[key] = book
            while len(self.books) > self.size:
                self.books.popitem(last=False)[1].close()
            return action(book)


def create_app(service: Service, token: str | None = None, pick_folder=None, host: str | None = None,
               quit_app=None, links_file: Path | None = None, agent_token: str | None = None) -> Flask:
    """`host` is the only name to answer to. Without it, any name for this computer will do."""
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = MAX_REQUEST
    token = token or secrets.token_urlsafe(32)
    app.config["TOKEN"] = token
    lib, books_open, agent_may = service.lib, OpenBooks(), set(AGENT_MAY)
    cookie, names = "quire_session", (host,) if host else ("127.0.0.1", "localhost")

    # -- access ----------------------------------------------------------------------
    @app.before_request
    def guard():
        if request.host.rsplit(":", 1)[0] not in names:
            return Response("Forbidden", 403)
        if agent := request.headers.get("X-Quire-Agent"):
            # An assistant working through Quire's MCP can look, fetch books and send. It can't change or delete.
            g.agent = bool(agent_token) and hmac.compare_digest(agent.encode(), agent_token.encode())
            return None if g.agent and request.endpoint in agent_may else Response("Forbidden", 403)
        if request.path == "/" and request.args.get("t"):
            if not hmac.compare_digest(request.args["t"].encode(), token.encode()):
                return Response("This link has expired. Start Quire again.", 403)
            r = redirect("/")
            r.set_cookie(cookie, token, httponly=True, samesite="Strict", path="/")
            return r
        if not hmac.compare_digest(request.cookies.get(cookie, "").encode(), token.encode()):
            return Response("Open Quire from its own window or shortcut.", 403)
        # Pictures and links in a book can make plain requests, so those must not set anything off.
        plain = request.method in ("GET", "HEAD") and (
            not request.path.startswith("/api/") or request.endpoint in ("book_file", "clippings_md"))
        if not plain and request.headers.get("X-Quire") != "1":
            return Response("Forbidden", 403)
        return None

    @app.after_request
    def headers(r):
        r.headers["X-Content-Type-Options"] = "nosniff"
        r.headers["Referrer-Policy"] = "no-referrer"
        r.headers["Cross-Origin-Resource-Policy"] = "same-origin"
        if "Content-Security-Policy" not in r.headers:
            r.headers["Content-Security-Policy"] = APP_CSP
        r.headers.setdefault("Cache-Control", "no-store")
        return r

    @app.errorhandler(QuireError)
    def known(e):
        return jsonify(error=str(e)), 400

    @app.errorhandler(Exception)
    def unknown(e):
        if isinstance(e, HTTPException):
            return jsonify(error=e.description), e.code
        log.exception("request failed: %s", request.path)
        return jsonify(error=f"Something went wrong ({type(e).__name__}). The details are in Quire's log."), 500

    def body() -> dict:
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            raise QuireError("The request wasn't understood.")
        return data

    def id_list(data: dict) -> list[int]:
        if "query" in data:
            return lib.ids(str(data["query"]))
        ids = data.get("ids")
        if not isinstance(ids, list) or not ids or not all(type(i) is int for i in ids):
            raise QuireError("Select at least one book first.")
        return ids

    def started(job):
        return jsonify(job=job.view()), 202

    # -- pages ---------------------------------------------------------------------------
    @app.get("/")
    def index():
        return send_file(STATIC / "index.html")

    @app.get("/static/<path:name>")
    def static_file(name):
        path = (STATIC / name).resolve()
        if STATIC.resolve() not in path.parents or not path.is_file():
            return Response("Not found", 404)
        kind = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}.get(path.suffix)
        return send_file(path, mimetype=kind)

    # -- books ------------------------------------------------------------------------------
    @app.get("/api/books")
    def list_books():
        a = request.args
        found = lib.search(a.get("q", ""), a.get("sort", "added"), a.get("desc") == "1", a.get("offset", 0, int), a.get("limit", 100, int))
        service.ideas.extras(found["books"])
        return jsonify(found)

    @app.get("/api/ids")
    def list_ids():
        return jsonify(ids=lib.ids(request.args.get("q", "")))

    @app.get("/api/facets")
    def facets():
        return jsonify(lib.facets())

    @app.get("/api/books/<int:i>")
    def one_book(i):
        b = lib.book(i)
        b["folder"] = str(lib.folder(i))
        b["clippings"] = lib.clippings(i)
        b["kindle"] = lib.kindle(i)
        service.ideas.extras([b])
        return jsonify(b)

    @app.patch("/api/books/<int:i>")
    def edit_book(i):
        return jsonify(lib.update(i, body()))

    @app.post("/api/books/bulk")
    def bulk():
        data = body()
        changes = data.get("changes")
        if not isinstance(changes, dict):
            raise QuireError("The request wasn't understood.")
        return jsonify(lib.bulk(id_list(data), changes))

    @app.post("/api/books/delete")
    def delete_books():
        return jsonify(lib.delete(id_list(body())))

    @app.post("/api/categories")
    def add_category():
        d = body()
        return jsonify(id=lib.save_category(None, d.get("name"), d.get("colour"), d.get("parent")))

    @app.put("/api/categories/<int:c>")
    def edit_category(c):
        d = body()
        return jsonify(id=lib.save_category(c, d.get("name"), d.get("colour"), d.get("parent")))

    @app.delete("/api/categories/<int:c>")
    def delete_category(c):
        lib.delete_category(c)
        return jsonify(ok=True)

    @app.post("/api/categories/<int:c>/books")
    def shelve(c):
        d = body()
        lib.shelve(c, id_list(d), d.get("into") is not False)
        return jsonify(ok=True)

    @app.put("/api/tags/category")
    def place_tags():
        d = body()
        names = d.get("tags")
        if not isinstance(names, list) or len(names) > 5000 or not all(isinstance(n, str) and n for n in names):
            raise QuireError("The request wasn't understood.")
        lib.place_tags(names, d.get("category"))
        return jsonify(ok=True)

    @app.post("/api/trash/restore")
    def restore():
        tokens = body().get("tokens")
        if not isinstance(tokens, list) or not all(isinstance(t, str) for t in tokens):
            raise QuireError("The request wasn't understood.")
        found = lib.restore(tokens)
        service.study()
        return jsonify(found)

    @app.get("/api/trash")
    def trash():
        return jsonify(items=lib.trash_list())

    @app.post("/api/trash/empty")
    def empty_trash():
        lib.empty_trash()
        return jsonify(lib.trash_size())

    def picture(path):
        if path is None or not path.is_file():
            return Response("No cover", 404)
        r = send_file(path, mimetype="image/jpeg")
        r.headers["Cache-Control"] = "private, max-age=31536000, immutable"  # the address changes with the cover
        return r

    @app.get("/thumb/<int:i>")
    def thumb(i):
        return picture(lib.thumb_path(i))

    @app.get("/cover/<int:i>")
    def cover(i):
        return picture(lib.cover_path(i))

    @app.post("/api/books/<int:i>/cover")
    def set_cover(i):
        lib.book(i)
        if request.is_json:
            lib.set_cover(i, online.fetch_cover(str(body().get("url", ""))))
        else:
            f = request.files.get("file")
            if not f:
                raise QuireError("Choose a picture first.")
            lib.set_cover(i, f.read(50_000_000))
        return jsonify(lib.book(i))

    @app.get("/api/books/<int:i>/files/<fmt>")
    def book_file(i, fmt):
        path = lib.file(i, fmt)
        inline = fmt == "pdf" and request.args.get("inline") == "1"
        r = send_file(path, mimetype="application/pdf" if fmt == "pdf" else "application/octet-stream",
                      as_attachment=not inline, download_name=path.name, conditional=True)
        if inline:
            r.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'unsafe-inline'; object-src 'self'; frame-ancestors 'self'"
        return r

    @app.delete("/api/books/<int:i>/files/<fmt>")
    def remove_file(i, fmt):
        return jsonify(tokens=[lib.remove_format(i, fmt)])

    @app.post("/api/books/<int:i>/reveal")
    def reveal(i):
        open_folder(lib.folder(i))
        return jsonify(ok=True)

    @app.get("/api/lookup")
    def lookup():
        a = request.args
        return jsonify(results=online.search(a.get("title", "")[:300], a.get("author", "")[:200], a.get("isbn", "")[:40]))

    # -- adding, converting, saving ---------------------------------------------------------------
    @app.post("/api/import")
    def import_upload():
        folder = service.uploads / uuid.uuid4().hex
        folder.mkdir()
        names = {}
        for n, f in enumerate(request.files.getlist("files")):
            name = posixpath.basename((f.filename or "").replace("\\", "/"))
            path = folder / f"{n}.{safe_name(Path(name).suffix[1:], 11, 'bin')}"
            f.save(path)
            names[path] = name
        if not names:
            folder.rmdir()
            raise QuireError("Choose at least one file first.")
        to = request.form.get("send", "")
        return started(service.add_and_send(list(names), names, to, folder) if to else service.import_files(list(names), names, folder))

    @app.post("/api/import/path")
    def import_path():
        return started(service.import_path(str(body().get("path", ""))))

    @app.post("/api/import/links")
    def import_links():
        d = body()
        return started(service.add_links(str(d.get("text") or ""), d.get("category")))

    @app.post("/api/pick-folder")
    def pick():
        if pick_folder is None:
            return jsonify(available=False, path=None)
        return jsonify(available=True, path=pick_folder())

    @app.post("/api/convert")
    def convert_books():
        data = body()
        return started(service.convert_books(id_list(data), str(data.get("to", ""))))

    @app.post("/api/export")
    def export():
        data = body()
        return started(service.export(id_list(data), str(data.get("folder", ""))))

    # -- jobs -----------------------------------------------------------------------------------------
    @app.get("/api/jobs")
    def jobs():
        wanted = request.args.get("ids")
        found = service.jobs.views({int(n) for n in wanted.split(",") if n.isdigit()} if wanted is not None else None)
        return jsonify(jobs=[j for j in found if wanted is not None or j["kind"] != "study"])

    @app.post("/api/jobs/<int:n>/cancel")
    def cancel(n):
        job = service.jobs.get(n)
        if job:
            job.cancel()
        return jsonify(ok=bool(job))

    # -- devices -----------------------------------------------------------------------------------------
    @app.get("/api/devices")
    def devices():
        return jsonify(devices=service.devices.list(), warning=service.devices.mtp_error, email=(lib.setting("mail") or {}).get("kindle"), filled=service.filled,
                       synced=service.synced and {**service.synced, "ago": time.time() - service.synced["at"]})

    @app.get("/api/devices/<d>/books")
    def device_books(d):
        return jsonify(books=service.device_books(d))

    @app.post("/api/devices/<d>/send")
    def device_send(d):
        return started(service.send(d, id_list(body())))

    def file_list() -> list[dict]:
        files = body().get("files")
        if not isinstance(files, list) or not all(
                isinstance(f, dict) and isinstance(f.get("id"), str) and isinstance(f.get("name"), str) for f in files):
            raise QuireError("Select at least one book first.")
        return files

    @app.post("/api/devices/<d>/fetch")
    def device_fetch(d):
        return started(service.import_from_device(d, file_list()))

    @app.post("/api/devices/<d>/remove")
    def device_remove(d):
        return started(service.delete_from_device(d, file_list()))

    @app.post("/api/devices/<d>/sync")
    def device_sync(d):
        return started(service.sync(d))

    @app.post("/api/devices/<d>/eject")
    def eject(d):
        service.devices.call(d, lambda x: x.eject())
        return jsonify(ok=True)

    @app.post("/api/folders")
    def add_folder():
        text = str(body().get("path", "")).strip().strip('"')
        path = Path(text)
        if not text or not path.is_absolute() or not path.is_dir():
            raise QuireError("That folder doesn't exist. Paste its full path.")
        root = lib.root.resolve()
        if path.resolve() == root or root in path.resolve().parents or path.resolve() in root.parents:
            raise QuireError("Choose a folder that is separate from Quire's own library.")
        folders = [f for f in lib.setting("folders", []) if f.casefold() != str(path).casefold()]
        lib.set_setting("folders", [*folders, str(path)])
        service.devices.rescan()
        return jsonify(devices=service.devices.list())

    @app.delete("/api/folders/<d>")
    def remove_folder(d):
        from .devices.storage import folder_device
        lib.set_setting("folders", [f for f in lib.setting("folders", []) if folder_device(f).id != d])
        service.devices.rescan()
        return jsonify(devices=service.devices.list())

    # -- highlights ------------------------------------------------------------------------------------------
    @app.get("/api/clippings")
    def all_clippings():
        items = lib.clippings()
        return jsonify(clippings=items, books=lib.rows({c["book"] for c in items if c["book"]}))

    @app.post("/api/clippings/import")
    def import_clippings():
        f = request.files.get("file")
        if not f:
            raise QuireError("Choose the My Clippings.txt file first.")
        return jsonify(service.add_clippings(f.read(100_000_000)))

    @app.get("/api/clippings.md")
    def clippings_md():
        book = request.args.get("book", type=int)
        r = Response(clippings.to_markdown(lib.clippings(book)), mimetype="text/markdown")
        r.headers["Content-Disposition"] = "attachment; filename=highlights.md"
        return r

    # -- settings and email --------------------------------------------------------------------------------------
    @app.get("/api/settings")
    def settings():
        return jsonify(version=__version__, library=str(lib.root), mail=lib.setting("mail"),
                       has_password=mail.has_password(), calibre=bool(convert.find_calibre()),
                       trash=lib.trash_size(), lookup=lib.setting("lookup", True), can_pick=pick_folder is not None, can_quit=quit_app is not None)

    @app.put("/api/settings/mail")
    def save_mail():
        data = body()
        s = mail.check_settings(data)
        password = str(data.get("password") or "") or mail.load_password()
        if not password:
            raise QuireError("Enter the password (or app password) for that email account.")
        if s["host"].lower() == "smtp.gmail.com":
            password = password.replace(" ", "")  # Google shows app passwords in groups of four
        try:
            mail.connect(s, password).quit()
        except OSError:
            pass
        mail.save_password(s["user"], password)
        lib.set_setting("mail", s)
        return jsonify(mail=s, has_password=True)

    @app.delete("/api/settings/mail")
    def forget_mail():
        mail.forget_password()
        lib.set_setting("mail", None)
        return jsonify(mail=None, has_password=False)

    @app.get("/api/prefs")
    def prefs():
        return jsonify(prefs=lib.setting("prefs") or {})

    @app.put("/api/prefs")
    def save_prefs():
        found = body().get("prefs")
        if not isinstance(found, dict) or len(json.dumps(found)) > 5000:
            raise QuireError("The request wasn't understood.")
        lib.set_setting("prefs", found)
        return jsonify(prefs=found)

    # Shortcuts to websites are the person's own, so they are kept in their profile and not with the library.
    @app.get("/api/links")
    def links():
        try:
            found = json.loads(links_file.read_text(encoding="utf-8-sig")) if links_file else []
            return jsonify(links=_links(found, strict=False))
        except (OSError, ValueError, QuireError):
            return jsonify(links=[])

    @app.put("/api/links")
    def save_links():
        found = _links(body().get("links"))
        if links_file is None:
            raise QuireError("Links can't be saved here.")
        tmp = links_file.with_name(links_file.name + ".part")
        tmp.write_text(json.dumps(found, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(tmp, links_file)
        return jsonify(links=found)

    # -- ideas ----------------------------------------------------------------------------------------------
    @app.get("/api/ideas")
    def ideas():
        return jsonify(service.ideas.view())

    def offered(idea, work):
        def answer(**values):
            if not service.ideas.on(idea.key):
                raise QuireError(f"\u201c{idea.label}\u201d isn't ready yet.")
            found = work(**values)
            return found if isinstance(found, Response) else started(found) if isinstance(found, Job) else jsonify(found)
        return answer
    for idea in service.ideas.all.values():
        for method, rule, work, *agents in idea.routes():
            endpoint = f"{idea.key} {method} {rule}".replace(".", "_")
            app.add_url_rule(f"/api/ideas/{idea.key}{rule}", endpoint, offered(idea, work), methods=[method])
            if agents and agents[0]:
                agent_may.add(endpoint)

    # -- find books -------------------------------------------------------------------------------------------
    @app.get("/api/sources")
    def sources():
        # A catalogue's address can hold a private key, so an assistant only gets to see whose it is.
        home = (lambda s: site_of(s.home)) if g.get("agent", False) else lambda s: s.home
        return jsonify(sources=[{"id": s.id, "name": s.name, "home": home(s), "removable": s.removable} for s in service.finder.sources()])

    @app.get("/api/find")
    def find():
        return jsonify(service.finder.search(request.args.get("q", ""), agent=g.get("agent", False)))

    # Only for the window: an assistant can't sign in or install anything.
    def finding():
        source = service.finder.sources()[0]
        return {"ready": setup_search.installed(), "needs_login": getattr(source, "needs_login", False), "saved": zlibrary_source.saved_email()}

    @app.get("/api/find/status")
    def find_status():
        return jsonify(finding())

    @app.post("/api/find/setup")
    def find_setup():
        return started(service.set_up_search())

    @app.put("/api/find/login")
    def save_find_login():
        d = body()
        zlibrary_source.save_login(str(d.get("email") or ""), str(d.get("password") or ""))
        service.finder.reload()
        return jsonify(finding())

    @app.delete("/api/find/login")
    def forget_find_login():
        zlibrary_source.forget_login()
        service.finder.reload()
        return jsonify(finding())

    @app.post("/api/get")
    def get_book():
        d = body()
        return started(service.acquire(str(d.get("key") or ""), agent=g.get("agent", False)))

    @app.put("/api/settings/lookup")
    def set_lookup():
        lib.set_setting("lookup", body().get("on") is True)
        return jsonify(on=lib.setting("lookup"))

    @app.post("/api/quit")
    def leave():
        if quit_app is None:
            raise QuireError("Close the window to quit Quire.")
        threading.Timer(0.5, quit_app).start()
        return jsonify(ok=True)

    @app.post("/api/email")
    def email():
        return started(service.email(id_list(body())))

    @app.post("/api/amazon")
    def amazon():
        def show(folder):
            open_folder(folder)
            webbrowser.open("https://www.amazon.com/sendtokindle")
        return started(service.amazon_folder(id_list(body()), show))

    # -- reader ------------------------------------------------------------------------------------------------------
    @app.get("/api/read/<int:i>")
    def read_info(i):
        path, kind = service.readable(i)
        title = lib.book(i)["title"]
        if kind == "pdf":
            return jsonify(kind="pdf", title=title, url=f"/api/books/{i}/files/pdf?inline=1")

        def info(book: Epub):
            spine = {item.href: n for n, item in enumerate(book.spine)}
            sizes = [book.zip.getinfo(item.href).file_size for item in book.spine]

            def rows(entries, depth=0):
                for e in entries:
                    if e.href in spine:
                        yield {"title": e.title, "depth": depth, "spine": spine[e.href], "fragment": e.fragment}
                    yield from rows(e.children, depth + 1)
            kindle = lib.kindle_place(i)
            if kindle is not None:
                want, near = kindle / 100 * sum(sizes), 0
                while near < len(sizes) - 1 and sum(sizes[:near + 1]) <= want:
                    near += 1
                found = sidecar.find_letters(len(sizes), lambda n: _shown(book, n), lib.kindle_words(i), near)
                kindle = {"percent": kindle, "spine": found and found[0], "letters": found and found[1]}
            return {"kindle": kindle, "spine": [f"/read/{i}/{quote(item.href)}" for item in book.spine], "sizes": sizes,
                    "toc": list(rows(book.toc())), "rtl": book.rtl}
        return jsonify(kind="epub", title=title, position=lib.position(i), **books_open.use(path, info))

    @app.put("/api/read/<int:i>/position")
    def save_position(i):
        d = body()
        try:
            lib.book(i)
            lib.set_position(i, d["spine"], d["fraction"], d["percent"])
        except (KeyError, TypeError, ValueError, OverflowError) as e:
            raise QuireError("The request wasn't understood.") from e
        return jsonify(ok=True)

    @app.get("/read/<int:i>/<path:name>")
    def read_part(i, name):
        path, kind = service.readable(i)
        if kind != "epub":
            return Response("Not found", 404)

        def get(book: Epub):
            real = book.real_name(name)
            if real is None:
                return None
            ext = posixpath.splitext(real)[1].lower()
            item = book.by_href.get(real)
            if any(s.href == real for s in book.spine):
                return serialise(clean(parse_html(book.read(real)))), "application/xhtml+xml"
            if ext in BOOK_TYPES or (item and item.type.startswith(("image/", "font/"))):
                return book.read(real), BOOK_TYPES.get(ext) or item.type
            return None
        found = books_open.use(path, get)
        if found is None:
            return Response("Not found", 404)
        r = Response(found[0], mimetype=found[1])
        r.headers["Content-Security-Policy"] = BOOK_CSP
        r.headers["Cache-Control"] = "private, max-age=600"
        return r

    return app


def site_of(address: str) -> str:
    """Only the website of an address. A name, password, path or query in it may be private."""
    try:
        u = urlsplit(address)
        host, port = u.hostname, u.port
    except ValueError:
        return ""
    if not host:
        return ""
    return f"{u.scheme}://{f'[{host}]' if ':' in host else host}{f':{port}' if port else ''}"


def _shown(book: Epub, n: int) -> str:
    root = clean(parse_html(book.read(book.spine[n].href)))
    return "".join(root.xpath("//*[local-name()='body']//text()[not(ancestor::*[local-name()='rt' or local-name()='rp'])]"))


def _links(found, strict: bool = True) -> list[dict]:
    if not isinstance(found, list) or (strict and not all(isinstance(x, dict) for x in found)):
        raise QuireError("The request wasn't understood.")
    out = []
    for x in [x for x in found if isinstance(x, dict)][:30]:
        name, url = str(x.get("name") or "").strip()[:60], str(x.get("url") or "").strip()[:2000]
        if re.fullmatch(r"[\w-]+(\.[\w-]+)+(:\d+)?([/?#]\S*)?", url):
            url = "https://" + url
        if not re.match(r"https?://[^\s/]+", url, re.I):
            if not strict:
                continue
            raise QuireError("A link has to start with https:// or http://")
        out.append({"name": name or urlsplit(url).hostname or url, "url": url})
    return out


def open_folder(path: Path) -> None:
    if not path.is_dir():
        raise QuireError("That folder is missing.")
    if sys.platform == "win32":
        os.startfile(path)  # noqa: S606 - a folder, opened in Explorer
    elif sys.platform == "darwin":
        if subprocess.run(["open", str(path)], capture_output=True, timeout=30).returncode:
            raise QuireError("Finder couldn't open that folder.")
    else:
        subprocess.Popen(["xdg-open", str(path)])
