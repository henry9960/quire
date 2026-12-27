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

from . import __version__, classics, clippings, convert, inside, mail, marks, online, setup_search, sidecar, zlibrary_source
from .epub import Epub, parse_html
from .ideas.stops import set_speed, speed_of
from .jobs import Job
from .service import Service
from .themes import NAMES as THEMES
from .util import QuireError, safe_name
from .xhtml import clean, serialise

STATIC = Path(__file__).parent / "static"
log = logging.getLogger("quire")
MAX_REQUEST = 1 << 30
APP_CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob: "
           "https://covers.openlibrary.org https://archive.org https://*.archive.org https://books.google.com https://books.googleusercontent.com; "
           "font-src 'self'; media-src 'self' blob:; connect-src 'self'; frame-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Book content is untrusted: no scripts, no network, and a sandbox even if opened on its own.
BOOK_CSP = ("default-src 'none'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; font-src 'self' data:; "
            "media-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'self'; sandbox allow-same-origin"
            # Safari's engine doesn't tell Quire about clicks inside a page that may not run scripts. The book still can't: nothing above lets it.
            + (" allow-scripts" if sys.platform == "darwin" else ""))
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
               quit_app=None, agent_token: str | None = None) -> Flask:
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
        if request.path == "/save":  # the button in the person's browser, which knows only this
            return None if hmac.compare_digest(request.args.get("k", "").encode(), service.web.key().encode()) else Response("Set up the button again, from Quire.", 403)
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
        kind = {".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".woff2": "font/woff2"}.get(path.suffix)
        return send_file(path, mimetype=kind)

    # -- books ------------------------------------------------------------------------------
    @app.get("/api/books")
    def list_books():
        a = request.args
        found = lib.search(a.get("q", ""), a.get("sort", "added"), a.get("desc") == "1", a.get("offset", 0, int), a.get("limit", 100, int),
                           reading_first=a.get("reading") == "1")
        service.ideas.extras(found["books"])
        return jsonify(found)

    @app.get("/api/inside")
    def look_inside():
        a = request.args
        return jsonify(inside.find(service, a.get("q", ""), a.get("among", ""), a.get("book", type=int)))

    @app.get("/api/inside/place")
    def place_inside():
        a = request.args
        return jsonify(inside.place(service, a.get("book", 0, int), a.get("n", 0, int), a.get("q", "")))

    @app.get("/api/ids")
    def list_ids():
        return jsonify(ids=lib.ids(request.args.get("q", "")))

    @app.get("/api/facets")
    def facets():
        return jsonify(lib.facets() | {"themes": THEMES, "speed": speed_of(lib)})

    @app.get("/api/books/<int:i>")
    def one_book(i):
        b = lib.book(i)
        b["folder"] = str(lib.folder(i))
        b["clippings"] = clippings.joined(lib.clippings(i))
        b["kindle"] = lib.kindle(i)
        if not g.get("agent", False):  # an assistant isn't shown what the person wrote for themselves
            b["notes"] = lib.notes(i)
        service.ideas.extras([b])
        return jsonify(b)

    @app.get("/api/books/<int:i>/readers")
    def book_readers(i):
        return jsonify(service.readers(i))

    @app.patch("/api/books/<int:i>")
    def edit_book(i):
        return jsonify(lib.update(i, body()))

    @app.put("/api/books/<int:i>/notes")
    def save_notes(i):
        return jsonify(lib.set_notes(i, body().get("text")))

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
        return jsonify(id=lib.save_category(None, d.get("name"), d.get("colour"), d.get("parent"), d.get("symbol")))

    @app.put("/api/categories/<int:c>")
    def edit_category(c):
        d = body()
        return jsonify(id=lib.save_category(c, d.get("name"), d.get("colour"), d.get("parent"), d.get("symbol")))

    @app.delete("/api/categories/<int:c>")
    def delete_category(c):
        lib.delete_category(c)
        return jsonify(ok=True)

    @app.post("/api/categories/<int:c>/books")
    def shelve(c):
        d = body()
        lib.shelve(c, id_list(d), d.get("into") is not False)
        return jsonify(ok=True)

    @app.get("/api/reading")
    def reading():
        found = lib.reading_list()
        service.ideas.extras(found["books"])
        return jsonify(found)

    @app.put("/api/lists/order")
    def order_lists():
        lib.order_lists(id_list(body()))
        return jsonify(ok=True)

    @app.post("/api/books/<int:i>/seen")
    def seen_book(i):
        lib.seen(i)
        return jsonify(ok=True)

    @app.post("/api/lists")
    def add_list():
        return jsonify(id=lib.save_list(None, body().get("name")))

    @app.put("/api/lists/<int:x>")
    def rename_list(x):
        return jsonify(id=lib.save_list(x, body().get("name")))

    @app.delete("/api/lists/<int:x>")
    def delete_list(x):
        lib.delete_list(x)
        return jsonify(ok=True)

    @app.post("/api/lists/<int:x>/books")
    def put_on_list(x):
        d = body()
        lib.put_on_list(x, id_list(d), d.get("into") is not False)
        return jsonify(ok=True)

    @app.put("/api/tags/category")
    def place_tags():
        d = body()
        names = d.get("tags")
        if not isinstance(names, list) or len(names) > 5000 or not all(isinstance(n, str) and n for n in names):
            raise QuireError("The request wasn't understood.")
        lib.place_tags(names, d.get("category"))
        return jsonify(ok=True)

    @app.post("/api/themes/suggest")
    def suggest_themes():
        return jsonify(books=[service.themes_of(i) for i in id_list(body())[:50]])

    @app.post("/api/themes")
    def use_themes():
        d = body()
        books = d.get("books")
        if not isinstance(books, list) or not all(isinstance(b, dict) and type(b.get("id")) is int and isinstance(b.get("themes"), list) and set(map(str, b["themes"])) <= set(THEMES) for b in books):
            raise QuireError("The request wasn't understood.")
        for b in books:
            lib.set_themes(b["id"], b["themes"])
        lib.set_setting("themes", d.get("later") is True)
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

    # -- from the web: sites to follow, pages to read later ----------------------------
    @app.get("/api/following")
    def following():
        return jsonify(service.web.following())

    @app.post("/api/following")
    def follow():
        return jsonify(service.web.follow(str(body().get("url") or "")))

    @app.put("/api/following/<ident>")
    def rename_site(ident):
        return jsonify(service.web.rename(ident, str(body().get("name") or "")))

    @app.delete("/api/following/<ident>")
    def unfollow(ident):
        service.web.unfollow(ident)
        return jsonify(ok=True)

    @app.post("/api/following/check")
    def check_sites():
        service.web.check()
        return jsonify(service.web.following(look=False))

    @app.post("/api/following/seen")
    def seen_posts():
        service.web.seen([str(u) for u in body().get("urls") or []][:5000])
        return jsonify(ok=True)

    @app.get("/api/later")
    def later():
        return jsonify(service.web.later() | {"save": f"{request.host_url}save?k={service.web.key()}"})

    @app.post("/api/later")
    def read_later():
        d = body()
        return started(service.add_links(str(d.get("url") or ""), later=d.get("keep") is not False))

    @app.get("/save")
    def save():
        """What the button in the browser opens: a small window that says how it went. Without a page to save, how to set the button up."""
        if job := request.args.get("job"):
            j = next((x for x in service.jobs.views({int(job)} if job.isdigit() else set()) if x["kind"] == "links"), None)
            done = j and j["results"][0] if j and j["results"] else None
            book = lib.rows([done["book"]]) if done and done.get("book") else []
            words = service.ideas.extras(book)[0]["x"].get("edges", {}).get("words", 0) if book else 0
            return jsonify(state=j["state"] if j else "gone", title=done["title"] if done else "", ok=bool(done and done["ok"]), message=(done or {}).get("message") or (j or {}).get("error", ""),
                           minutes=round(words / speed_of(lib)) if words else 0)
        once, url, job = secrets.token_urlsafe(12), request.args.get("u"), None
        problem = ""
        if url is not None:
            try:
                job = service.add_links(url, later=True).view()["id"]
            except QuireError as e:
                problem = str(e)
        page = (STATIC / "save.html").read_text(encoding="utf-8").replace("{{once}}", once).replace("{{facts}}", json.dumps(
            {"key": service.web.key(), "at": request.host_url, "job": job, "problem": problem, "asked": url is not None}).replace("<", "\\u003c"))
        r = Response(page, mimetype="text/html")
        r.headers["Content-Security-Policy"] = f"default-src 'none'; script-src 'nonce-{once}'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
        return r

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
        items = clippings.joined(lib.clippings())
        return jsonify(clippings=items, books=lib.rows({c["book"] for c in items if c["book"]}))

    @app.post("/api/clippings/import")
    def import_clippings():
        f = request.files.get("file")
        if not f:
            raise QuireError("Choose the My Clippings.txt file first.")
        return jsonify(service.add_clippings(f.read(100_000_000)))

    @app.get("/api/books/<int:i>/clippings/pages")
    def clipping_pages(i):
        return jsonify(service.pages(i))

    @app.get("/api/clippings/<int:c>/place")
    def clipping_place(c):
        """Where the reader opens for it."""
        to = service.passage(c)
        if "part" not in to:
            return jsonify(to)
        with Epub(service.readable(to["book"])[0]) as book:
            found = sidecar.stretch(marks.shown(book, to["part"]), to["text"], to["before"])
        return jsonify(book=to["book"], spine=to["part"], letters=found[0] if found else to["before"], length=found[1] if found else 0)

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
                       trash=lib.trash_size(), copy=lib.setting("copy", True), speed=speed_of(lib), can_pick=pick_folder is not None, can_quit=quit_app is not None)

    @app.put("/api/settings/speed")
    def save_speed():
        set_speed(lib, body().get("speed"))
        return jsonify(speed=speed_of(lib))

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

    # -- looking for a book to read, without asking Z-Library --------------------------------------------------
    def authors():  # only the books of the author that q names
        return request.args.get("by") == "1" and bool(request.args.get("q", "").strip())

    @app.get("/api/explore")
    def explore():
        return jsonify(books=service.explore(request.args.get("q", ""), request.args.get("quick") == "1", authors()))

    @app.get("/api/explore/recommended")
    def recommended():
        return jsonify(service.recommended())

    @app.get("/api/explore/theme")
    def explore_theme():
        return jsonify(books=service.themed(request.args.get("name", "")))

    @app.get("/api/explore/details")
    def explore_details():
        return jsonify(service.details([k for k in request.args.get("keys", "").split(",") if k][:60]))

    @app.get("/api/explore/blurb")
    def explore_blurb():
        about, source = service.blurb(request.args.get("title", "")[:300], request.args.getlist("author")[:10])
        return jsonify(about=about, source=source)

    def sifted():
        number = lambda k: min(99999, max(0, request.args.get(k, 0, type=int)))  # noqa: E731
        return {k: number(k) for k in ("shortest", "longest", "since", "until")} | {
            "stars": min(5, max(0, request.args.get("stars", 0, type=int))), "theme": one_of("theme", THEMES), "kind": one_of("kind", ("fiction", "fact")),
            "order": one_of("order", online.ORDERS)}

    def one_of(key, allowed):
        return request.args.get(key) if request.args.get(key) in allowed else ""

    @app.get("/api/explore/browse")
    def explore_browse():
        return jsonify(books=service.browse(request.args.get("q", ""), sifted(), authors()))

    @app.get("/api/explore/known")
    def explore_known():
        """The same, from what is on this computer already, so it asks nobody."""
        return jsonify(books=service.known(request.args.get("q", ""), sifted(), by=authors()))

    @app.get("/api/explore/cover/<int:i>")
    def explore_cover(i):
        return send_file(service.cover_of(i, "L"), mimetype="image/jpeg", max_age=86400)

    @app.get("/covers/<int:i>-<size>.jpg")
    def kept_cover(i, size):
        """A cover that was fetched before. A picture on the page can ask for this, so it never fetches one."""
        path = service.found.cover(i, size) if size in ("M", "L") else None
        return send_file(path, mimetype="image/jpeg", max_age=86400) if path and path.exists() else Response("Not found", 404)

    @app.get("/api/welcome")
    def welcome():
        """The books the first-time guide shows. With `wait` it answers once their covers are here, or after a while."""
        classics.fetch(8 if request.args.get("wait") else 0)
        return jsonify(books=classics.books())

    @app.get("/covers/post-<key>.jpg")
    def post_cover(key):
        path = service.web.art(key)
        return send_file(path, mimetype="image/jpeg", max_age=86400) if path else Response("Not found", 404)

    @app.get("/covers/welcome/<int:i>.jpg")
    def welcome_cover(i):
        path = classics.cover(i)
        return send_file(path, mimetype="image/jpeg", max_age=86400) if path.exists() else Response("Not found", 404)

    @app.get("/api/explore/near")
    def explore_near():
        return jsonify(books=service.near(request.args.get("themes", "").split(",")))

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
        return started(service.acquire(str(d.get("key") or ""), agent=g.get("agent", False), cover=int(d["cover"]) if str(d.get("cover") or "").isdecimal() else None))

    @app.put("/api/settings/copy")
    def set_copy():
        lib.set_setting("copy", body().get("on") is True)
        return jsonify(on=lib.setting("copy"))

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
                found = sidecar.find_letters(len(sizes), lambda n: marks.shown(book, n), lib.kindle_words(i), near)
                kindle = {"percent": kindle, "spine": found and found[0], "letters": found and found[1]}
            return {"kindle": kindle, "spine": [f"/read/{i}/{quote(item.href)}" for item in book.spine], "sizes": sizes,
                    "toc": list(rows(book.toc())), "rtl": book.rtl}
        return jsonify(kind="epub", title=title, book=lib.rows([i])[0], position=lib.position(i), **books_open.use(path, info))

    @app.get("/api/read/<int:i>/more")
    def read_more(i):
        """What the reader can do without for a moment: how long the parts are, and what is highlighted."""
        return jsonify(words=marks.lengths(service, i), speed=speed_of(lib), marks=marks.all_marks(service, i))

    @app.get("/api/read/<int:i>/search")
    def read_search(i):
        return jsonify(marks.search(service, i, request.args.get("q", "")))

    @app.post("/api/read/<int:i>/marks")
    def add_mark(i):
        d = body()
        try:
            at = (int(d["spine"]), int(d["letters"]), int(d.get("length") or 0))
            ident = lib.add_mark(i, str(d["kind"]), at, float(d["percent"]), str(d.get("text") or ""), str(d.get("colour") or "yellow"), str(d.get("words") or ""), str(d.get("note") or ""))
        except (KeyError, TypeError, ValueError, OverflowError) as e:
            raise QuireError("The request wasn't understood.") from e
        return jsonify(mark=next(m for m in lib.placed(i) if m["id"] == ident))

    @app.put("/api/marks/<int:m>")
    def edit_mark(m):
        d = body()
        lib.edit_mark(m, *(None if d.get(k) is None else str(d[k]) for k in ("colour", "note")))
        return jsonify(ok=True)

    @app.delete("/api/marks/<int:m>")
    def delete_mark(m):
        lib.delete_mark(m)
        return jsonify(ok=True)

    @app.get("/api/meaning")
    def meaning():
        return jsonify(marks.meaning(request.args.get("of", "")))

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
        at = path.stat()
        tag = f"{at.st_mtime_ns:x}-{at.st_size:x}"  # another file for this book is another page, at the same address
        if request.if_none_match.contains(tag):
            # What is said here takes the place of what the kept page came with, so it has to be the book's rules and not the app's.
            return Response(status=304, headers={"ETag": f'"{tag}"', "Cache-Control": "private, no-cache", "Content-Security-Policy": BOOK_CSP})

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
        r.headers["Cache-Control"] = "private, no-cache"  # kept, and asked about each time
        r.set_etag(tag)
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
