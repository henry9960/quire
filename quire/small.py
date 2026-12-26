"""Small books that Quire writes itself and puts on the Kindle, and the answers that come back.

A highlight or a note made in one of them is an answer. It arrives in My Clippings.txt like any other, but it goes to
the idea that wrote the book instead of the Highlights page.
"""
from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass
from pathlib import Path

from . import clippings
from .build import EpubBuilder
from .library import now
from .meta import Meta
from .util import QuireError, safe_name

log = logging.getLogger("quire")
AUTHOR = "Quire"
SCHEMA = """
CREATE TABLE IF NOT EXISTS small(id INTEGER PRIMARY KEY AUTOINCREMENT, idea TEXT NOT NULL, slot TEXT NOT NULL, title TEXT NOT NULL,
  name TEXT NOT NULL, data TEXT NOT NULL, state TEXT NOT NULL, device TEXT NOT NULL DEFAULT '', made TEXT NOT NULL, sent TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS small_answers(key TEXT PRIMARY KEY, small INTEGER NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL,
  location TEXT NOT NULL, made TEXT NOT NULL);
"""


@dataclass
class Small:
    id: int
    idea: str
    slot: str    # one book per slot: making another replaces it
    title: str
    name: str    # the file on the Kindle
    data: dict   # whatever the idea needs to understand the answers
    state: str   # waiting, sent, leaving, gone
    device: str
    made: str
    sent: str


class SmallBooks:
    def __init__(self, service):
        self.service, self.lib = service, service.lib
        self.folder = service.lib.private / "small"
        self.folder.mkdir(exist_ok=True)
        with self.lib.tx() as db:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)

    def _rows(self, where: str, *args) -> list[Small]:
        return [Small(**{**dict(r), "data": json.loads(r["data"])}) for r in self.lib.db.execute(f"SELECT * FROM small WHERE {where}", args)]

    def get(self, small_id: int) -> Small | None:
        return next(iter(self._rows("id=?", small_id)), None)

    def of(self, idea: str) -> list[Small]:
        """This idea's small books that are on a Kindle or on their way, newest first."""
        return self._rows("idea=? AND state IN ('waiting','sent') ORDER BY id DESC", idea)

    def names(self) -> set[str]:
        return {r[0] for r in self.lib.db.execute("SELECT name FROM small")}

    def make(self, idea: str, slot: str, title: str, pages: list[tuple[str, str]], data: dict | None = None,
             cover: bytes | None = None, css: str = "", language: str = "en") -> Small:
        """Write a small book from (heading for the contents, HTML) pages. It goes to the Kindle at the next chance.

        The title is what the Kindle shows and what its highlights are filed under, so it must differ between slots.
        """
        from . import build, kf8, mobi6
        title = " ".join(title.split())[:120]
        name = f"{safe_name(title, 80)} - {AUTHOR}.azw3"
        if self._rows("(title=? OR name=? COLLATE NOCASE) AND NOT (idea=? AND slot=?) AND state IN ('waiting','sent')", title, name, idea, slot):
            raise QuireError(f"There is already a small book called {title}.")
        meta = Meta(title=title, authors=[AUTHOR], language=language, cover=cover)
        with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
            builder = EpubBuilder(meta)
            for n, (heading, html) in enumerate(pages):
                builder.add_page(f"p{n}.xhtml", f"<html><body>{html}</body></html>".encode(), heading, css=build.CSS + css.encode())
                if heading:
                    builder.toc.append((0, heading, f"p{n}.xhtml"))
            builder.save(Path(tmp) / "small.epub")
            made = Path(tmp) / "small.azw3"
            kf8.write_azw3(Path(tmp) / "small.epub", made, meta)
            mobi6.write_mobi(Path(tmp) / "small.epub", made.with_suffix(".mobi"), meta)  # for the Kindles that need it
            with self.lib.tx() as db:
                old = self._rows("idea=? AND slot=? AND state<>'gone'", idea, slot)
                for s in old:
                    db.execute("UPDATE small SET state=? WHERE id=?", ("leaving" if s.state != "waiting" and s.name != name else "gone", s.id))
                small_id = db.execute("INSERT INTO small(idea,slot,title,name,data,state,made) VALUES(?,?,?,?,?,'waiting',?)",
                                      (idea, slot, title, name, json.dumps(data or {}), now())).lastrowid
                for path in (made, made.with_suffix(".mobi")):
                    (self.folder / f"{small_id}{path.suffix}").write_bytes(path.read_bytes())
        return self.get(small_id)

    def remember(self, small_id: int, data: dict) -> None:
        with self.lib.tx() as db:
            db.execute("UPDATE small SET data=? WHERE id=?", (json.dumps(data), small_id))

    def remove(self, small_id: int) -> None:
        """Take it off the Kindle at the next chance."""
        with self.lib.tx() as db:
            db.execute("UPDATE small SET state=CASE state WHEN 'waiting' THEN 'gone' ELSE 'leaving' END WHERE id=? AND state<>'gone'", (small_id,))

    def waiting(self) -> list[Small]:
        return self._rows("state IN ('waiting','leaving') ORDER BY id")

    def deliver(self, device_id: str, progress=lambda f: None) -> list[Small]:
        """Put waiting books on the Kindle and take leaving ones off. Only from work in the device queue. Returns what was put there."""
        put, call, problem = [], self.service.devices.call, None
        for s in self.waiting():
            try:
                if self._deliver(s, device_id, call, progress):
                    put.append(s)
            except QuireError as e:  # the others may still go
                problem = problem or e
                if not self.service.devices.connected(device_id):
                    break
        if problem:
            raise problem
        return put

    def _deliver(self, s: Small, device_id: str, call, progress) -> bool:
        path, state = self.folder / f"{s.id}.azw3", "gone"
        if s.state == "waiting" and path.is_file() and s.idea in self.service.ideas.all:  # not one from an idea that was taken out
            if len(self._rows("title=?", s.title)) == 1:
                # The first of its name in this library. Highlights already filed under it answered some earlier library's book.
                old = clippings.parse(call(device_id, lambda d: d.clippings(), transfer=True) or b"")
                self.answered(s.id, [c for c in old if c.title == s.title and c.author == AUTHOR])
            other = path.with_suffix(".mobi")
            if other.is_file() and call(device_id, lambda d: d.takes, transfer=True) == "newer kindle":
                path, s.name = other, s.name.removesuffix(".azw3").removesuffix(".mobi") + ".mobi"
            call(device_id, lambda d: d.send(path, s.name, progress), transfer=True)
            state = "sent"
        elif s.state == "leaving" and not self._rows("name=? COLLATE NOCASE AND id>? AND state='sent'", s.name, s.id):
            there = [f for f in call(device_id, lambda d: d.list_books()) if f.name == s.name]
            if not there and s.device not in ("", device_id):
                return False  # it's on another Kindle
            for f in there:
                call(device_id, lambda d, f=f: d.delete(f.id, f.name), transfer=True)
        with self.lib.tx() as db:
            if not db.execute("UPDATE small SET state=?, device=?, sent=?, name=? WHERE id=? AND state=?",
                              (state, device_id, now() if state == "sent" else s.sent, s.name, s.id, s.state)).rowcount and state == "sent":
                # Replaced or taken back while it was on its way.
                db.execute("UPDATE small SET state='leaving', device=?, name=? WHERE id=?", (device_id, s.name, s.id))
        for end in (".azw3", ".mobi"):
            path.with_suffix(end).unlink(missing_ok=True)
        return state == "sent"

    def send_now(self):
        """Deliver to a Kindle that is plugged in. None when there isn't one: they go at the next plug-in."""
        kindle = next((d for d in self.service.devices.list() if d["profile"] == "kindle" and not d.get("problem")), None)
        if kindle is None or not self.waiting():
            return None

        def work(job):
            for s in self.deliver(kindle["id"], job.progress):
                job.results.append({"title": s.title, "ok": True, "message": ""})
        return self.service.jobs.start("device", "send", f"Sending to {kindle['name']}", 1, work)

    # -- answers -------------------------------------------------------------------------
    def split(self, items: list) -> tuple[list, dict[int, list]]:
        """(clippings for the library, {small book: its new answers}). Answers to an idea that is off wait until it's on."""
        books = {s.title: s for s in self._rows("1 ORDER BY sent<>'', id")}  # one that has been on a Kindle counts first
        rest, answers = [], {}
        for c in items:
            s = books.get(c.title) if c.author == AUTHOR else None
            if s is None:
                rest.append(c)
            elif s.sent and c.text and c.kind in ("highlight", "note") and self.service.ideas.on(s.idea) and \
                    not self.lib.db.execute("SELECT 1 FROM small_answers WHERE key=?", (c.key,)).fetchone():
                answers.setdefault(s.id, []).append(c)
        return rest, answers

    def answered(self, small_id: int, items: list) -> None:
        with self.lib.tx() as db:
            db.executemany("INSERT OR IGNORE INTO small_answers VALUES(?,?,?,?,?,?)",
                           [(c.key, small_id, c.kind, c.text, c.location or c.page, c.made) for c in items])
