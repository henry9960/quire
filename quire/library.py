"""The library: a SQLite catalogue plus one folder of ordinary files per book."""
from __future__ import annotations

import itertools
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import threading
import time
import uuid as uuidlib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from . import formats
from .images import normalise_cover, to_jpeg
from .meta import Meta
from .util import (QuireError, author_sort, fold, match_key, safe_name, same_place, sha256_file, split_authors, title_sort,
                   within, without_credits)

SCHEMA = """
CREATE TABLE IF NOT EXISTS books(
  id INTEGER PRIMARY KEY AUTOINCREMENT, uuid TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL, title_sort TEXT NOT NULL, author_sort TEXT NOT NULL,
  series TEXT NOT NULL DEFAULT '', series_index REAL,
  publisher TEXT NOT NULL DEFAULT '', pubdate TEXT NOT NULL DEFAULT '', language TEXT NOT NULL DEFAULT '',
  description TEXT NOT NULL DEFAULT '', rating INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT '', cover INTEGER NOT NULL DEFAULT 0,
  added TEXT NOT NULL, modified TEXT NOT NULL, folder TEXT NOT NULL,
  match TEXT NOT NULL DEFAULT '', search TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS authors(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  pos INTEGER NOT NULL, name TEXT NOT NULL, PRIMARY KEY(book, pos));
CREATE TABLE IF NOT EXISTS tags(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  name TEXT NOT NULL COLLATE NOCASE, PRIMARY KEY(book, name));
CREATE TABLE IF NOT EXISTS identifiers(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  kind TEXT NOT NULL, value TEXT NOT NULL, PRIMARY KEY(book, kind));
CREATE TABLE IF NOT EXISTS files(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  format TEXT NOT NULL, name TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
  drm INTEGER NOT NULL DEFAULT 0, made INTEGER NOT NULL DEFAULT 0, added TEXT NOT NULL, PRIMARY KEY(book, format));
CREATE TABLE IF NOT EXISTS positions(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
  spine INTEGER NOT NULL, fraction REAL NOT NULL, percent REAL NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS kindle(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
  percent REAL, furthest REAL, read_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS reads(id INTEGER PRIMARY KEY AUTOINCREMENT, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  percent REAL, furthest REAL, read_at TEXT NOT NULL, words TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
  parent INTEGER REFERENCES categories(id), colour TEXT NOT NULL, symbol TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS shelved(category INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
  book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, PRIMARY KEY(category, book));
CREATE INDEX IF NOT EXISTS shelved_book ON shelved(book);
CREATE TABLE IF NOT EXISTS tag_home(name TEXT PRIMARY KEY COLLATE NOCASE,
  category INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE);
CREATE VIEW IF NOT EXISTS filed AS SELECT category, book FROM shelved
  UNION SELECT h.category, t.book FROM tag_home h JOIN tags t ON t.name=h.name;
CREATE TABLE IF NOT EXISTS once_called(book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  match TEXT NOT NULL, PRIMARY KEY(book, match));
CREATE TABLE IF NOT EXISTS clippings(id INTEGER PRIMARY KEY, key TEXT NOT NULL UNIQUE,
  book INTEGER REFERENCES books(id) ON DELETE SET NULL, title TEXT NOT NULL, author TEXT NOT NULL,
  kind TEXT NOT NULL, page TEXT NOT NULL, location TEXT NOT NULL, made TEXT NOT NULL, text TEXT NOT NULL,
  imported TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS placed(clipping INTEGER PRIMARY KEY REFERENCES clippings(id) ON DELETE CASCADE,
  spine INTEGER NOT NULL, letters INTEGER NOT NULL, length INTEGER NOT NULL, colour TEXT NOT NULL, words TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS book_notes(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
  text TEXT NOT NULL, updated TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS lists(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS listed(list INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
  book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, added TEXT NOT NULL, PRIMARY KEY(list, book));
CREATE INDEX IF NOT EXISTS listed_book ON listed(book);
CREATE TABLE IF NOT EXISTS edges(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
  words INTEGER NOT NULL, marks TEXT NOT NULL, seen TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS readers(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, title TEXT NOT NULL, checked TEXT NOT NULL, found TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS aboard(device TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
  PRIMARY KEY(device, book));
CREATE TABLE IF NOT EXISTS fresh(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, since REAL NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS files_sha ON files(sha256);
CREATE INDEX IF NOT EXISTS books_match ON books(match);
CREATE INDEX IF NOT EXISTS authors_name ON authors(name);
CREATE INDEX IF NOT EXISTS tags_name ON tags(name);
CREATE INDEX IF NOT EXISTS clippings_book ON clippings(book);
"""
VERSION = 2
log = logging.getLogger("quire")
# Windows allows 259 characters in a path, and Quire adds up to about 155 below the library folder.
MAX_ROOT = 100
# Tables that _delete and _restore look after themselves. A restored book is studied again, which fills "studied".
OWN = {"authors", "tags", "identifiers", "files", "positions", "kindle", "shelved", "listed", "once_called", "clippings", "studied"}
LATER = "Blogs to read"  # the list that saved web pages go on
STATUSES = ("want", "reading", "read")  # a book somebody adds is one they want to read
MARKERS = ("yellow", "green", "blue", "pink")  # for highlights made in Quire
COLOURS = ("blue", "purple", "pink", "red", "orange", "yellow", "green", "grey")
MOST_NOTES = 200_000  # characters, about the length of a short book
NEW_FOR = 31 * 86400  # seconds
FINISHED = 98  # percent; few people page through the notices at the very end
SORTS = {
    "added": "b.added {d}, b.id {d}", "title": "b.title_sort COLLATE NOCASE {d}, b.id",
    "author": "b.author_sort COLLATE NOCASE {d}, b.series COLLATE NOCASE, b.series_index, b.title_sort COLLATE NOCASE",
    "series": "b.series = '', b.series COLLATE NOCASE {d}, b.series_index, b.title_sort COLLATE NOCASE",
    "rating": "b.rating {d}, b.title_sort COLLATE NOCASE", "pubdate": "b.pubdate {d}, b.title_sort COLLATE NOCASE",
    # books whose length isn't known come last either way
    "length": "(SELECT words FROM edges WHERE book=b.id) IS NULL, (SELECT words FROM edges WHERE book=b.id) {d}, b.title_sort COLLATE NOCASE",
    # when it was last read, here or on a Kindle, or changed
    "touched": "max(b.modified, coalesce((SELECT updated FROM positions WHERE book=b.id),''), "
               "coalesce((SELECT read_at FROM kindle WHERE book=b.id),'')) {d}, b.id {d}",
}
EDITABLE = {"title", "authors", "series", "series_index", "publisher", "pubdate", "language", "description", "rating",
            "status", "tags", "identifiers", "title_sort", "author_sort"}
FORMAT_ORDER = ["epub", "azw3", "mobi", "azw", "prc", "kfx", "pdf", "cbz", "fb2", "docx", "html", "txt"]


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class Library:
    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().absolute()
        if sys.platform == "win32" and len(str(self.root)) > MAX_ROOT:
            raise QuireError("That folder's path is too long for Windows. Choose one nearer the top of the drive.")
        self.private = self.root / ".quire"
        self.trash = self.private / "trash"
        self.private.mkdir(parents=True, exist_ok=True)
        self.trash.mkdir(exist_ok=True)
        self.incoming = self.private / "incoming"
        self.incoming.mkdir(exist_ok=True)
        self._local = threading.local()
        self._write = threading.RLock()
        self._connections: list[sqlite3.Connection] = []
        with self.tx() as db:
            found = db.execute("PRAGMA user_version").fetchone()[0]
            if found > VERSION:
                raise QuireError("This library was made by a newer version of Quire. Update Quire to open it.")
            older = db.execute("SELECT 1 FROM sqlite_master WHERE name='kindle'").fetchone() and not db.execute("SELECT 1 FROM sqlite_master WHERE name='aboard'").fetchone()
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            if 0 < found < VERSION:  # the search and matching rules changed
                for (book_id,) in db.execute("SELECT id FROM books").fetchall():
                    self._reindex(db, book_id)
            db.execute("UPDATE books SET series_index=NULL WHERE abs(series_index)>=1e6")  # infinity can't be shown
            if "words" not in [r[1] for r in db.execute("PRAGMA table_info(kindle)")]:
                db.execute("ALTER TABLE kindle ADD COLUMN words TEXT NOT NULL DEFAULT ''")  # the letters that begin the page
            if "device" not in [r[1] for r in db.execute("PRAGMA table_info(kindle)")]:
                db.execute("ALTER TABLE kindle ADD COLUMN device TEXT NOT NULL DEFAULT 'Kindle'")  # or Kobo
            if older:  # books with a place on a Kindle were on it. The next time it is plugged in, Quire knows for certain
                db.execute("INSERT INTO aboard SELECT '', device, lower(device), book FROM kindle")
            if "symbol" not in [r[1] for r in db.execute("PRAGMA table_info(categories)")]:
                db.execute("ALTER TABLE categories ADD COLUMN symbol TEXT NOT NULL DEFAULT ''")
            db.execute("UPDATE books SET status='want' WHERE status=''")  # until 0.2.0 a new book was "not started"
            db.execute(f"PRAGMA user_version={VERSION}")
        self._check()
        try:
            self._reconcile()
        except (OSError, QuireError):
            log.exception("the library's folders couldn't all be checked")

    # -- database -----------------------------------------------------------
    @property
    def db(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = sqlite3.connect(self.private / "library.db", timeout=30, isolation_level=None, check_same_thread=False)
            con.row_factory = sqlite3.Row
            con.execute("PRAGMA journal_mode=WAL")
            con.execute("PRAGMA foreign_keys=ON")
            con.execute("PRAGMA synchronous=FULL")
            con.execute("PRAGMA checkpoint_fullfsync=ON")  # a Mac otherwise says it has saved what a power cut can still lose
            con.create_function("fold", 1, fold, deterministic=True)
            self._local.con = con
            with self._write:
                self._connections.append(con)
        return con

    @contextmanager
    def tx(self):
        """One write transaction at a time. Nested use joins the outer transaction."""
        with self._write:
            db = self.db
            if db.in_transaction:
                yield db
                return
            db.execute("BEGIN IMMEDIATE")
            try:
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def close(self):
        with self._write:
            for con in self._connections:
                con.close()
            self._connections.clear()
            self._local = threading.local()

    def setting(self, key: str, default=None):
        row = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def seen(self, book_id: int) -> None:
        with self.tx() as db:
            db.execute("DELETE FROM fresh WHERE book=?", (book_id,))

    def set_setting(self, key: str, value) -> None:
        with self.tx() as db:
            db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                       (key, json.dumps(value)))

    # -- reading --------------------------------------------------------------
    def book(self, book_id: int) -> dict:
        row = self.db.execute("SELECT * FROM books WHERE id=?", (book_id,)).fetchone()
        if row is None:
            raise QuireError("That book is no longer in the library.")
        return self._expand([row], full=True)[0]

    def _expand(self, rows, full=False) -> list[dict]:
        ids = [r["id"] for r in rows]
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        books = {}
        for r in rows:
            b = {k: r[k] for k in ("id", "title", "title_sort", "author_sort", "series", "series_index", "rating",
                                   "status", "added", "modified", "pubdate", "uuid")}
            b["cover"], b["art"] = bool(r["cover"]), self._art(r)
            if full:
                b.update({k: r[k] for k in ("publisher", "language", "folder")}, description=without_credits(r["description"]))
            books[r["id"]] = b | {"authors": [], "tags": [], "formats": [], "identifiers": {}, "percent": None, "place": None}
        for r in self.db.execute(f"SELECT book,name FROM authors WHERE book IN ({marks}) ORDER BY book,pos", ids):
            books[r[0]]["authors"].append(r[1])
        for r in self.db.execute(f"SELECT book,name FROM tags WHERE book IN ({marks}) ORDER BY name", ids):
            books[r[0]]["tags"].append(r[1])
        for r in self.db.execute(f"SELECT * FROM files WHERE book IN ({marks})", ids):
            books[r["book"]]["formats"].append({"format": r["format"], "size": r["size"], "drm": bool(r["drm"]),
                                                "made": bool(r["made"]), "name": r["name"]})
        for r in self.db.execute(f"SELECT book,percent FROM positions WHERE book IN ({marks})", ids):
            books[r[0]]["percent"] = r[1]
            books[r[0]]["place"] = {"percent": r[1], "kindle": False}
        for b in books.values():
            b["aboard"] = []
            b["new"], b["lists"] = False, []
        for r in self.db.execute(f"SELECT book FROM fresh WHERE since>? AND book IN ({marks})", (time.time() - NEW_FOR, *ids)):
            books[r[0]]["new"] = True
        for r in self.db.execute(f"SELECT book, list FROM listed WHERE book IN ({marks}) ORDER BY list", ids):
            books[r["book"]]["lists"].append(r["list"])
        for r in self.db.execute(f"SELECT * FROM aboard WHERE book IN ({marks}) ORDER BY name", ids):
            books[r["book"]]["aboard"].append({"device": r["device"], "name": r["name"], "kind": r["kind"]})
        for i, percent in self._ahead_on_kindle(ids).items():
            books[i]["place"] = {"percent": percent, "kindle": True}
        if full:
            for r in self.db.execute(f"SELECT * FROM identifiers WHERE book IN ({marks})", ids):
                books[r["book"]]["identifiers"][r["kind"]] = r["value"]
            for b in books.values():
                b["categories"] = [r[0] for r in self.db.execute("SELECT category FROM shelved WHERE book=? ORDER BY category", (b["id"],))]
        for b in books.values():
            b["formats"].sort(key=lambda f: FORMAT_ORDER.index(f["format"]) if f["format"] in FORMAT_ORDER else 99)
        return [books[i] for i in ids]

    def search(self, query: str = "", sort: str = "added", desc: bool = True, offset: int = 0, limit: int = 100,
               reading_first: bool = False) -> dict:
        where, args = parse_query(query)
        order = SORTS.get(sort, SORTS["added"]).format(d="DESC" if desc else "ASC")
        if reading_first:
            order = "b.status = 'reading' DESC, " + order
        total = self.db.execute(f"SELECT count(*) FROM books b WHERE {where}", args).fetchone()[0]
        rows = self.db.execute(f"SELECT b.* FROM books b WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                               (*args, max(1, min(limit, 500)), max(0, offset))).fetchall()
        return {"total": total, "books": self._expand(rows)}

    def rows(self, ids) -> list[dict]:
        ids = list(ids)
        return [b for i in range(0, len(ids), 500) for b in self._expand(self.db.execute(
            f"SELECT b.* FROM books b WHERE b.id IN ({','.join('?' * len(ids[i:i + 500]))})", ids[i:i + 500]).fetchall())]

    def ids(self, query: str = "") -> list[int]:
        where, args = parse_query(query)
        return [r[0] for r in self.db.execute(f"SELECT b.id FROM books b WHERE {where}", args)]

    def facets(self) -> dict:
        rows = lambda sql: [{"name": r[0], "count": r[1]} for r in self.db.execute(sql)]  # noqa: E731
        return {
            "total": self.db.execute("SELECT count(*) FROM books").fetchone()[0],
            "authors": rows("SELECT a.name, count(*) FROM authors a JOIN books b ON b.id=a.book GROUP BY a.name "
                            "ORDER BY min(CASE WHEN a.pos=0 THEN b.author_sort ELSE a.name END) COLLATE NOCASE"),
            "series": rows("SELECT series, count(*) FROM books WHERE series<>'' GROUP BY series ORDER BY series COLLATE NOCASE"),
            "tags": [{"name": r[0], "count": r[1], "category": r[2]} for r in self.db.execute(
                "SELECT t.name, count(*), h.category FROM tags t LEFT JOIN tag_home h ON h.name=t.name GROUP BY t.name ORDER BY t.name")],
            "formats": rows("SELECT format, count(*) FROM files GROUP BY format ORDER BY count(*) DESC"),
            "status": {r[0]: r[1] for r in self.db.execute("SELECT status, count(*) FROM books GROUP BY status")},
            "clippings": self.db.execute("SELECT count(*) FROM clippings").fetchone()[0],
            "categories": self.categories(), "lists": self.lists(),
        }

    # -- what readers elsewhere say about a book ----------------------------------------------------
    def readers(self, book_id: int, title: str) -> dict | None:
        """What was found about it in the last 30 days, or None if it is time to look (again)."""
        row = self.db.execute("SELECT found FROM readers WHERE book=? AND title=? AND checked>date('now', CASE WHEN length(found)<40 THEN '-7 days' ELSE '-30 days' END)",
                              (book_id, title)).fetchone()
        return json.loads(row[0]) if row else None

    def save_readers(self, book_id: int, title: str, found: dict) -> None:
        with self.tx() as db:
            if db.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():  # it may have been deleted meanwhile
                db.execute("INSERT OR REPLACE INTO readers VALUES(?,?,date('now'),?)", (book_id, title, json.dumps(found)))

    # -- the reading list: what is being read, wanted and finished, and the person's own lists -------
    def lists(self) -> list[dict]:
        at = {k: n for n, k in enumerate(self.setting("order_lists", []))}
        found = [dict(r) for r in self.db.execute("SELECT l.id, l.name, count(x.book) AS count FROM lists l LEFT JOIN listed x ON x.list=l.id GROUP BY l.id ORDER BY l.id")]
        return sorted(found, key=lambda x: at.get(x["id"], len(at)))

    @staticmethod
    def _in_order(items: list, wanted: list, key=lambda x: x) -> list:
        """The person's own order, after whatever came since, such as a book just begun."""
        at = {k: n for n, k in enumerate(wanted)}
        return sorted(items, key=lambda x: at.get(key(x), -1))

    def order_lists(self, ids: list[int]) -> None:
        there = [x["id"] for x in self.lists()]
        self.set_setting("order_lists", [i for i in dict.fromkeys(ids) if i in there] + [i for i in there if i not in ids])

    def reading_list(self, most: int = 12) -> dict:
        """The first books of each part, the latest first, but for what is being read. A book can be in several parts, so each is given once, by itself."""
        parts, books = [], {}
        for key in ("reading", "want", "read"):
            found = self.search(f"status:{key}", "touched", limit=200 if key == "want" else most)
            books |= {b["id"]: b for b in found["books"]}
            ids = [b["id"] for b in found["books"]]
            if key == "reading":
                # The one nearest its end first, and the latest of those that are equally far.
                every = self.rows(r[0] for r in self.db.execute(f"SELECT b.id FROM books b WHERE b.status='reading' ORDER BY {SORTS['touched'].format(d='DESC')}"))
                every.sort(key=lambda b: -((b["place"] or {}).get("percent") or 0))
                books, ids = {b["id"]: b for b in every[:most]}, [b["id"] for b in every[:most]]
            parts.append({"key": key, "total": found["total"], "ids": ids})
            if key == "want":
                everything = [r[0] for r in self.db.execute(f"SELECT b.id FROM books b WHERE b.status='want' ORDER BY {SORTS['touched'].format(d='DESC')}")]
                parts[-1]["folders"] = held = self._folders(everything)
                books |= {b["id"]: b for b in self.rows({i for ids in held.values() for i in ids[:6]} - set(books))}  # what looks out of them
        for one in self.lists():
            ids = [r[0] for r in self.db.execute("SELECT book FROM listed WHERE list=? ORDER BY added DESC, book DESC LIMIT ?", (one["id"], most))]
            books |= {b["id"]: b for b in self.rows(i for i in ids if i not in books)}
            parts.append({"id": one["id"], "name": one["name"], "total": one["count"], "ids": ids})
        return {"books": list(books.values()), "parts": parts}

    def _folders(self, ids: list[int]) -> dict[int, list[int]]:
        """{outermost category: those of these books that are in it or below it}, in the order of `ids`."""
        up, inside = dict(self.db.execute("SELECT id, parent FROM categories").fetchall()), {}
        for c, b in self.db.execute("SELECT category, book FROM filed"):
            while up.get(c) is not None:
                c = up[c]
            inside.setdefault(c, set()).add(b)
        return {c: held for c, books in inside.items() if (held := [i for i in ids if i in books])}

    def _list(self, db, ident, change: bool = False) -> None:
        found = db.execute("SELECT name FROM lists WHERE id=?", (ident,)).fetchone()
        if found is None:
            raise QuireError("That list no longer exists.")
        if change and found[0] == LATER:
            raise QuireError(f"“{LATER}” is always there, so it can't be renamed or deleted.")

    def save_list(self, ident: int | None, name) -> int:
        name = " ".join(str(name or "").split())[:80]
        if not name:
            raise QuireError("Give the list a name.")
        with self.tx() as db:
            if db.execute("SELECT 1 FROM lists WHERE name=? AND id IS NOT ?", (name, ident)).fetchone():
                raise QuireError(f"There is already a list called “{name}”.")
            if ident is None:
                return db.execute("INSERT INTO lists(name) VALUES(?)", (name,)).lastrowid
            self._list(db, ident, change=True)
            db.execute("UPDATE lists SET name=? WHERE id=?", (name, ident))
            return ident

    def delete_list(self, ident: int) -> None:
        with self.tx() as db:
            self._list(db, ident, change=True)
            db.execute("DELETE FROM lists WHERE id=?", (ident,))

    def put_on_list(self, ident: int, ids: list[int], into: bool = True) -> None:
        with self.tx() as db:
            self._list(db, ident)
            if into:
                db.executemany("INSERT OR IGNORE INTO listed SELECT ?,id,? FROM books WHERE id=?", [(ident, now(), i) for i in ids])
            else:
                db.executemany("DELETE FROM listed WHERE list=? AND book=?", [(ident, i) for i in ids])

    # -- categories: the person's own shelves, one inside another if they like ------------------
    def categories(self) -> list[dict]:
        """In reading order, each with its depth, the number of different books in it and below it, and what its folder shows.

        A category holds the books put into it and every book that has one of its tags."""
        rows = {r["id"]: dict(r) for r in self.db.execute("SELECT * FROM categories")}
        under: dict = {}
        for r in sorted(rows.values(), key=lambda r: (fold(r["name"]), r["id"])):
            under.setdefault(r["parent"], []).append(r["id"])
        books: dict = {}
        for c, b in self.db.execute("SELECT category,book FROM filed"):
            books.setdefault(c, set()).add(b)
        new = {r["id"]: r for r in self.db.execute("SELECT b.id, b.title, b.cover, b.folder, b.added, b.status, b.rating, (SELECT name FROM authors a WHERE a.book=b.id "
                                                   "ORDER BY pos LIMIT 1) AS author FROM books b WHERE b.id IN (SELECT book FROM filed)")}
        out = []

        def shown(b):
            return {"id": b, "title": new[b]["title"], "authors": [new[b]["author"] or ""], "cover": new[b]["cover"], "art": self._art(new[b])}

        def walk(ident, depth):
            row = rows[ident] | {"depth": depth}
            out.append(row)
            inside = set(books.get(ident, ()))
            for child in under.get(ident, []):
                inside |= walk(child, depth + 1)
            latest = sorted(inside, key=lambda b: (new[b]["added"], b), reverse=True)
            row["count"], row["latest"] = len(inside), new[latest[0]]["added"] if latest else ""
            row["by"] = list(dict.fromkeys(new[b]["author"] for b in latest if new[b]["author"]))[:3]
            row["read"] = sum(new[b]["status"] == "read" for b in inside)
            row["books"] = [shown(b) for b in sorted(latest, key=lambda b: not new[b]["cover"])[:3]]
            row["best"] = next((shown(b) for b in latest if new[b]["rating"] == 5 and new[b]["cover"]), None)
            return inside
        for top in under.get(None, []):
            walk(top, 0)
        return out

    def _category(self, db, ident) -> sqlite3.Row:
        row = db.execute("SELECT * FROM categories WHERE id=?", (ident,)).fetchone() if type(ident) is int else None
        if row is None:
            raise QuireError("That category no longer exists.")
        return row

    def save_category(self, ident: int | None, name: str, colour: str, parent: int | None, symbol: str | None = None) -> int:
        """symbol is the one picked for its folder. "" leaves that to its name, and None leaves it as it is."""
        name = " ".join(str(name or "").split())[:80]
        if not name:
            raise QuireError("Give the category a name.")
        if colour not in COLOURS:
            colour = COLOURS[0]
        if symbol is not None and not (isinstance(symbol, str) and re.fullmatch(r"[a-z]{0,20}", symbol)):
            raise QuireError("That symbol isn't one of Quire's.")
        with self.tx() as db:
            if ident is not None:
                self._category(db, ident)
            above, depth = parent, 0
            while above is not None:
                if above == ident:
                    raise QuireError("A category can't go inside itself.")
                above, depth = self._category(db, above)["parent"], depth + 1
            if depth > 5:
                raise QuireError("Categories can go six levels deep.")
            if db.execute("SELECT 1 FROM categories WHERE parent IS ? AND name=? COLLATE NOCASE AND id IS NOT ?", (parent, name, ident)).fetchone():
                raise QuireError(f"There is already a category called “{name}” there.")
            if ident is None:
                return db.execute("INSERT INTO categories(name,parent,colour,symbol) VALUES(?,?,?,?)", (name, parent, colour, symbol or "")).lastrowid
            db.execute("UPDATE categories SET name=?,parent=?,colour=?,symbol=coalesce(?,symbol) WHERE id=?", (name, parent, colour, symbol, ident))
            return ident

    def delete_category(self, ident: int) -> None:
        """The books stay in the library, and the categories and tags inside this one move up a level."""
        with self.tx() as db:
            parent = self._category(db, ident)["parent"]
            db.execute("UPDATE categories SET parent=? WHERE parent=?", (parent, ident))
            if parent is not None:
                db.execute("UPDATE tag_home SET category=? WHERE category=?", (parent, ident))
            db.execute("DELETE FROM categories WHERE id=?", (ident,))

    def place_tags(self, names: list[str], ident: int | None) -> None:
        """Put tags inside a category, or with None back among the others. A tag is in one place at a time."""
        with self.tx() as db:
            if ident is None:
                db.executemany("DELETE FROM tag_home WHERE name=?", [(n,) for n in names])
            else:
                self._category(db, ident)
                db.executemany("INSERT OR REPLACE INTO tag_home VALUES(?,?)", [(n, ident) for n in names])

    def set_themes(self, book_id: int, names: list[str]) -> None:
        """Themes take the place of a book's tags. It stays in the categories those tags had put it in."""
        with self.tx() as db:
            db.execute("INSERT OR IGNORE INTO shelved SELECT category,book FROM filed WHERE book=?", (book_id,))
            self.update(book_id, {"tags": names})

    def shelve(self, ident: int, ids: list[int], into: bool = True) -> None:
        with self.tx() as db:
            self._category(db, ident)
            if into:
                db.executemany("INSERT OR IGNORE INTO shelved SELECT ?,id FROM books WHERE id=?", [(ident, i) for i in ids])
            else:
                db.executemany("DELETE FROM shelved WHERE category=? AND book=?", [(ident, i) for i in ids])

    def meta(self, book_id: int, with_cover: bool = True) -> Meta:
        b = self.book(book_id)
        cover = self.cover_path(book_id) if with_cover and b["cover"] else None
        return Meta(title=b["title"], authors=b["authors"], series=b["series"], series_index=b["series_index"],
                    publisher=b["publisher"], pubdate=b["pubdate"], language=b["language"],
                    description=b["description"], tags=b["tags"], identifiers=b["identifiers"],
                    cover=cover.read_bytes() if cover and cover.is_file() else None)

    def folder(self, book_id: int) -> Path:
        row = self.db.execute("SELECT folder FROM books WHERE id=?", (book_id,)).fetchone()
        if row is None:
            raise QuireError("That book is no longer in the library.")
        path = self.root / row[0]
        if not within(self.root, path) or path == self.root:
            raise QuireError("This book's folder is outside the library.")
        return path

    def file(self, book_id: int, fmt: str) -> Path:
        row = self.db.execute("SELECT name FROM files WHERE book=? AND format=?", (book_id, fmt)).fetchone()
        if row is None:
            raise QuireError(f"This book has no {fmt.upper()} file.")
        path = self.folder(book_id) / row[0]
        if not path.is_file():
            raise QuireError(f"The {fmt.upper()} file for this book is missing from the library folder.")
        return path

    def _art(self, row) -> str:
        """Changes when the cover does, and at no other time, so that a page can keep the picture it has."""
        try:
            return f"{(self.root / row['folder'] / 'cover.jpg').stat().st_mtime_ns:x}" if row["cover"] else ""
        except OSError:
            return ""

    def cover_path(self, book_id: int) -> Path:
        return self.folder(book_id) / "cover.jpg"

    def thumb_path(self, book_id: int) -> Path | None:
        cover = self.cover_path(book_id)
        if not cover.is_file():
            return None
        thumbs = self.private / "thumbs"
        thumbs.mkdir(exist_ok=True)
        thumb = thumbs / f"{book_id}-{cover.stat().st_mtime_ns:x}.jpg"
        if not thumb.is_file():
            data = to_jpeg(cover.read_bytes(), (360, 540), 84)
            if data is None:
                return None
            for old in thumbs.glob(f"{book_id}-*.jpg"):
                old.unlink(missing_ok=True)
            tmp = thumb.with_suffix(f".{threading.get_ident()}.tmp")
            tmp.write_bytes(data)
            os.replace(tmp, thumb)
        return thumb

    # -- adding -----------------------------------------------------------------
    def _stage(self, path: Path, digest: str | None = None) -> tuple[Path, str]:
        """Copy a file onto the library's drive and check the copy. Moving it into place is then instant."""
        tmp = self.incoming / uuidlib.uuid4().hex
        try:
            shutil.copyfile(path, tmp)
            copied = sha256_file(tmp)
            if digest and copied != digest:
                raise QuireError("The copy didn't match the original, so it was discarded. Try again.")
            return tmp, copied
        except OSError as e:
            tmp.unlink(missing_ok=True)
            raise QuireError(f"The book couldn't be copied into the library ({e.strerror or e}).") from e
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def with_file(self, digest: str):
        return self.db.execute("SELECT f.book, b.title, f.format, f.name, f.drm FROM files f JOIN books b ON b.id=f.book "
                               "WHERE f.sha256=?", (digest,)).fetchone()

    def _known(self, row, tmp: Path | None, digest: str) -> dict | None:
        """The answer for a file that is here already. If it has gone missing from its folder, `tmp` takes its place."""
        if not (self.folder(row["book"]) / row["name"]).is_file():
            if tmp is None:
                return None
            self._place(row["book"], tmp, row["format"], digest, bool(row["drm"]))
            return {"result": "format", "book": row["book"], "title": row["title"], "format": row["format"],
                    "message": "Its file had gone missing, so this copy took its place"}
        return {"result": "duplicate", "book": row["book"], "title": row["title"]}

    def add_file(self, path: str | Path, name: str | None = None, title_first: bool = False, alone: bool = False) -> dict:
        """Copy a file into the library.

        Returns {"result": "added" | "format" | "duplicate", "book": id, "title": ...}.
        """
        path = Path(path)
        fmt = formats.detect(path)
        digest = sha256_file(path)
        if (row := self.with_file(digest)) and (known := self._known(row, None, digest)):
            return known
        m = formats.read(path, fmt, name, title_first)
        tmp, digest = self._stage(path, digest)
        try:
            with self._write:
                if row := self.with_file(digest):  # another job may have added it meanwhile
                    return self._known(row, tmp, digest)
                # Files Quire itself put on a device carry the book's short id.
                tagged = re.search(r"\[q([0-9a-f]{8})\]", name or path.name)
                mine = self.db.execute("SELECT id FROM books WHERE uuid LIKE ?", (tagged.group(1) + "%",)).fetchall() if tagged else []
                target, like = (mine[0][0], None) if len(mine) == 1 else (None, None) if alone else self._same_book(m, fmt)
                if target is not None:
                    title = self.book(target)["title"]
                    if self.db.execute("SELECT 1 FROM files WHERE book=? AND format=?", (target, fmt)).fetchone():
                        return {"result": "duplicate", "book": target, "title": title}
                    self._place(target, tmp, fmt, digest, m.drm)
                    if m.cover and not self.book(target)["cover"]:
                        self._try_cover(target, m.cover)
                    return {"result": "format", "book": target, "title": title, "format": fmt}
                book_id = self.create(m, [(tmp, fmt, digest, m.drm)])
                with self.tx() as db:
                    db.execute("INSERT OR IGNORE INTO fresh VALUES(?,?)", (book_id, time.time()))
                note = ". ".join(filter(None, [like and "Added as a separate book. Another with this title and author was already here", m.problem]))
                return {"result": "added", "book": book_id, "title": m.title, "message": note}
        finally:
            tmp.unlink(missing_ok=True)

    def _same_book(self, m: Meta, fmt: str) -> tuple[int | None, int | None]:
        """(the book this file is another format of, or a book that merely looks alike).

        Joining two different books hides one of them, so anything doubtful stays separate.
        """
        if not m.authors:
            return None, None
        alike = None
        for (book_id,) in self.db.execute("SELECT id FROM books WHERE match=? ORDER BY id", (self._match(m.title, m.authors),)).fetchall():
            b = self.book(book_id)
            clash = (
                (m.series_index is not None and b["series_index"] is not None and m.series_index != b["series_index"])
                or (m.language and b["language"] and m.language[:2].lower() != b["language"][:2].lower())
                or (m.identifiers.get("isbn") and b["identifiers"].get("isbn") and m.identifiers["isbn"] != b["identifiers"]["isbn"])
                or any(f["format"] == fmt for f in b["formats"]))
            if not clash:
                return book_id, None
            alike = alike or book_id
        return None, alike

    @staticmethod
    def _match(title: str, authors: list[str]) -> str:
        return match_key(title) + "|" + (match_key(authors[0]) if authors else "")

    def create(self, m: Meta, files: list[tuple[Path, str, str, bool]], **more) -> int:
        """Add a book with its files, all or nothing. `files` holds staged (path, format, sha256, locked)."""
        with self._write:
            book_id = self._create(m, **more)
            try:
                for tmp, fmt, digest, drm in files:
                    self._place(book_id, tmp, fmt, digest, drm)
            except BaseException:
                self._erase(book_id)
                raise
            if m.cover:
                self._try_cover(book_id, m.cover)
        return book_id

    def _create(self, m: Meta, added: str | None = None, status: str = "want", rating: int = 0,
                sorts: tuple[str, str] | None = None, uid: str | None = None, ident: int | None = None) -> int:
        """`ident` is the number a restored book had, which copies made for the Kindle are filed under."""
        stamp = now()
        with self.tx() as db:
            if ident is not None and db.execute("SELECT 1 FROM books WHERE id=?", (ident,)).fetchone():
                ident = None
            cur = db.execute(
                "INSERT INTO books(id,uuid,title,title_sort,author_sort,series,series_index,publisher,pubdate,language,"
                "description,rating,status,added,modified,folder) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,'')",
                (ident, uid or str(uuidlib.uuid4()), m.title or "Untitled", "", "", m.series, sound_number(m.series_index), m.publisher,
                 m.pubdate, m.language, m.description, rating, status, added or stamp, stamp))
            book_id = cur.lastrowid
            self._set_lists(db, book_id, m.authors, m.tags, m.identifiers)
            title_s, author_s = sorts or ("", "")
            folder = self._folder_name(book_id, m.title, m.authors)
            db.execute("UPDATE books SET title_sort=?, author_sort=?, folder=? WHERE id=?",
                       (title_s or title_sort(m.title), author_s or " & ".join(author_sort(a) for a in m.authors) or "Unknown",
                        folder, book_id))
            self._reindex(db, book_id)
            self._relink(db, book_id)
        return book_id

    @staticmethod
    def _folder_name(book_id: int, title: str, authors: list[str]) -> str:
        author = safe_name(authors[0] if authors else "Unknown", 34, "Unknown")
        return f"{author}/{safe_name(title, 40)} ({book_id})"

    @staticmethod
    def _file_name(title: str, authors: list[str], fmt: str) -> str:
        stem = f"{safe_name(title, 38)} - {safe_name(authors[0] if authors else 'Unknown', 22, 'Unknown')}"
        return f"{safe_name(stem, 64)}.{fmt}"

    def _set_lists(self, db, book_id, authors=None, tags=None, identifiers=None):
        if authors is not None:
            db.execute("DELETE FROM authors WHERE book=?", (book_id,))
            db.executemany("INSERT INTO authors VALUES(?,?,?)", [(book_id, i, a) for i, a in enumerate(dict.fromkeys(authors))])
        if tags is not None:
            db.execute("DELETE FROM tags WHERE book=?", (book_id,))
            db.executemany("INSERT OR IGNORE INTO tags VALUES(?,?)", [(book_id, t) for t in tags if t])
        if identifiers is not None:
            db.execute("DELETE FROM identifiers WHERE book=?", (book_id,))
            db.executemany("INSERT INTO identifiers VALUES(?,?,?)", [(book_id, k, v) for k, v in identifiers.items() if k and v])

    def _reindex(self, db, book_id: int):
        b = self.book(book_id)
        text = " ".join([b["title"], *b["authors"], b["series"], *b["tags"], b["publisher"], *b["identifiers"].values()])
        # A copy on a Kindle keeps the name it was sent under, and so do its highlights.
        db.execute("INSERT OR IGNORE INTO once_called SELECT id,match FROM books WHERE id=? AND match NOT IN ('', ?)",
                   (book_id, self._match(b["title"], b["authors"])))
        db.execute("UPDATE books SET search=?, match=? WHERE id=?",
                   (fold(text), self._match(b["title"], b["authors"]), book_id))

    def _relink(self, db, book_id: int) -> None:
        """Attach highlights that were imported before their book was."""
        key = match_key(self.book(book_id)["title"])
        for title, author in db.execute("SELECT DISTINCT title,author FROM clippings WHERE book IS NULL").fetchall():
            if match_key(title) == key and self.match_book(title, [author] if author else [])[0] == book_id:
                db.execute("UPDATE clippings SET book=? WHERE book IS NULL AND title=? AND author=?", (book_id, title, author))

    def add_format(self, book_id: int, path: str | Path, fmt: str, drm: bool = False, made: bool = False) -> None:
        """Copy a file into a book's folder and record it, replacing any file of the same format."""
        tmp, digest = self._stage(Path(path))
        try:
            self._place(book_id, tmp, fmt, digest, drm, made)
        finally:
            tmp.unlink(missing_ok=True)

    def _place(self, book_id: int, tmp: Path, fmt: str, digest: str, drm: bool = False, made: bool = False) -> None:
        """Move a staged file into a book's folder. The folder can't be renamed meanwhile: the write lock is held."""
        try:
            with self.tx() as db:
                b, folder = self.book(book_id), self.folder(book_id)
                folder.mkdir(parents=True, exist_ok=True)
                name = self._file_name(b["title"], b["authors"], fmt)
                old = db.execute("SELECT name, made FROM files WHERE book=? AND format=?", (book_id, fmt)).fetchone()
                if made and old and not old["made"]:
                    return  # the person's own file arrived while this one was being converted
                db.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?,?,?,?)",
                           (book_id, fmt, name, tmp.stat().st_size, digest, int(drm), int(made), now()))
                db.execute("UPDATE books SET modified=? WHERE id=?", (now(), book_id))
                os.replace(tmp, folder / name)
                if old and old[0] != name and not same_place(folder / old[0], folder / name):
                    (folder / old[0]).unlink(missing_ok=True)
                self._write_opf(book_id)
        except OSError as e:
            raise QuireError(f"The book couldn't be copied into the library ({e.strerror or e}).") from e

    def remove_format(self, book_id: int, fmt: str) -> str:
        """Move one file to the trash. Returns a token that restore() accepts."""
        with self.tx() as db:
            b = self.book(book_id)
            rows = [dict(r) for r in db.execute("SELECT * FROM files WHERE book=?", (book_id,))]
            row = next((r for r in rows if r["format"] == fmt), None)
            if row is None:
                raise QuireError(f"This book has no {fmt.upper()} file.")
            if len(rows) <= 1:
                raise QuireError("This is the book's only file. Delete the book instead.")
            token = f"file-{book_id}-{time.time_ns()}"
            bin_dir, path = self.trash / token, self.folder(book_id) / row["name"]
            db.execute("DELETE FROM files WHERE book=? AND format=?", (book_id, fmt))
            db.execute("UPDATE books SET modified=? WHERE id=?", (now(), book_id))
            bin_dir.mkdir()
            record = {"kind": "file", "uuid": b["uuid"], "title": b["title"], "authors": b["authors"], "files": [row]}
            (bin_dir / "book.json").write_text(json.dumps(record), encoding="utf-8")
            if path.exists():
                try:
                    os.rename(path, bin_dir / row["name"])
                except OSError as e:
                    shutil.rmtree(bin_dir, ignore_errors=True)
                    raise QuireError(f"The {fmt.upper()} file is open in another program. Close it and try again.") from e
        return token

    # -- editing ------------------------------------------------------------------
    def update(self, book_id: int, changes: dict) -> dict:
        clean = _validate({k: v for k, v in changes.items() if k in EDITABLE})
        with self.tx() as db:
            before = self.book(book_id)
            if "title" in clean and "title_sort" not in clean and clean["title"] != before["title"]:
                clean["title_sort"] = title_sort(clean["title"])
            if "authors" in clean and "author_sort" not in clean and clean["authors"] != before["authors"]:
                clean["author_sort"] = " & ".join(author_sort(a) for a in clean["authors"]) or "Unknown"
            self._set_lists(db, book_id, clean.get("authors"), clean.get("tags"), clean.get("identifiers"))
            plain = {k: v for k, v in clean.items() if k not in ("authors", "tags", "identifiers")}
            plain["modified"] = now()
            db.execute(f"UPDATE books SET {','.join(k + '=?' for k in plain)} WHERE id=?", (*plain.values(), book_id))
            self._reindex(db, book_id)
            if "title" in clean or "authors" in clean:
                self._relink(db, book_id)
                self._relocate(db, book_id)
            self._write_opf(book_id)
            return self.book(book_id)

    # -- the person's own notes about a book. A deleted book takes them along to the trash and back (_attached).
    def notes(self, book_id: int) -> dict:
        r = self.db.execute("SELECT text,updated FROM book_notes WHERE book=?", (book_id,)).fetchone()
        return dict(r) if r else {"text": "", "updated": ""}

    def set_notes(self, book_id: int, text) -> dict:
        if not isinstance(text, str):
            raise QuireError("The request wasn't understood.")
        if len(text) > MOST_NOTES:
            raise QuireError(f"Notes can be up to {MOST_NOTES:,} characters for each book.")
        with self.tx() as db:
            self.book(book_id)  # says so if it has gone
            if text.strip():
                db.execute("INSERT OR REPLACE INTO book_notes VALUES(?,?,?)", (book_id, text, now()))
            else:
                db.execute("DELETE FROM book_notes WHERE book=?", (book_id,))
        return self.notes(book_id)

    def bulk(self, ids: list[int], changes: dict) -> dict:
        add, remove = changes.get("add_tags", []), changes.get("remove_tags", [])
        changes = {k: v for k, v in changes.items() if k in EDITABLE}
        for tags in (add, remove):
            _validate(changes | {"tags": tags})
        gone, done, errors = {t.casefold() for t in remove}, 0, []
        for book_id in ids:
            edit = dict(changes)
            try:
                if add or remove:
                    edit["tags"] = [t for t in self.book(book_id)["tags"] if t.casefold() not in gone] + add
                self.update(book_id, edit)
                done += 1
            except QuireError as e:
                errors.append(str(e))
        return {"changed": done, "errors": errors}

    def _relocate(self, db, book_id: int) -> None:
        """Rename the folder and files to match the metadata. A file in use keeps its old name."""
        b = self.book(book_id)
        old, wanted = self.folder(book_id), self._folder_name(book_id, b["title"], b["authors"])
        new = self.root / wanted
        if b["folder"] != wanted and old.is_dir():
            try:
                new.parent.mkdir(parents=True, exist_ok=True)
                os.rename(old, new)
            except OSError:
                self._prune(new.parent)
                return
            db.execute("UPDATE books SET folder=? WHERE id=?", (wanted, book_id))
            self._prune(old.parent)
        here = self.folder(book_id)
        for f in b["formats"]:
            name = self._file_name(b["title"], b["authors"], f["format"])
            if name != f["name"]:
                if (here / name).exists() and not same_place(here / name, here / f["name"]):
                    continue  # Windows refuses to rename over a file. A Mac would lose it
                try:
                    os.rename(here / f["name"], here / name)
                except OSError:
                    continue
                db.execute("UPDATE files SET name=? WHERE book=? AND format=?", (name, book_id, f["format"]))

    def _prune(self, folder: Path) -> None:
        if folder != self.root and within(self.root, folder):
            try:
                if os.listdir(folder) == [".DS_Store"]:  # Finder's note of how the folder looked
                    (folder / ".DS_Store").unlink()
                folder.rmdir()
            except OSError:
                pass

    def set_cover(self, book_id: int, data: bytes) -> None:
        jpeg = normalise_cover(data)
        if jpeg is None:
            raise QuireError("That picture can't be read. Use a JPEG, PNG, GIF or WebP file.")
        tmp = self.incoming / uuidlib.uuid4().hex
        try:
            tmp.write_bytes(jpeg)
            with self.tx() as db:
                path = self.cover_path(book_id)
                path.parent.mkdir(parents=True, exist_ok=True)
                os.replace(tmp, path)
                db.execute("UPDATE books SET cover=1, modified=? WHERE id=?", (now(), book_id))
                self._write_opf(book_id)
        except OSError as e:
            raise QuireError(f"The cover couldn't be saved ({e.strerror or e}).") from e
        finally:
            tmp.unlink(missing_ok=True)

    def _try_cover(self, book_id: int, data: bytes) -> None:
        """A cover that can't be read is no reason to refuse the book."""
        try:
            self.set_cover(book_id, data)
        except QuireError:
            pass

    def _write_opf(self, book_id: int) -> None:
        """Keep a metadata.opf beside each book, so its details can be read without Quire."""
        from .opf import opf_document
        try:
            path = self.folder(book_id) / "metadata.opf"
            tmp = path.with_suffix(".part")
            tmp.write_bytes(opf_document(self.book(book_id)))
            os.replace(tmp, path)
        except OSError:
            pass  # A convenience copy; the database is the record.

    # -- deleting -------------------------------------------------------------------
    def delete(self, ids: list[int]) -> dict:
        """Move books to the library's trash. Returns {"tokens": for restore(), "errors": [...]}."""
        tokens, errors = [], []
        for book_id in dict.fromkeys(ids):
            try:
                tokens.append(self._delete(book_id))
            except QuireError as e:
                errors.append(str(e))
        return {"tokens": tokens, "errors": errors}

    def _delete(self, book_id: int) -> str:
        with self.tx() as db:
            b = self.book(book_id)
            pos = db.execute("SELECT spine,fraction,percent,updated FROM positions WHERE book=?", (book_id,)).fetchone()
            b["position"] = list(pos) if pos else None
            b["files"] = [dict(r) for r in db.execute("SELECT * FROM files WHERE book=?", (book_id,))]
            b["kindle"], b["words"] = self.kindle(book_id), self.kindle_words(book_id)
            b["once_called"] = [r[0] for r in db.execute("SELECT match FROM once_called WHERE book=?", (book_id,))]
            b["clippings"] = [r[0] for r in db.execute("SELECT id FROM clippings WHERE book=?", (book_id,))]
            b["attached"] = self._attached(db, book_id)
            token = f"{book_id}-{time.time_ns()}"
            bin_dir, src = self.trash / token, self.folder(book_id)
            db.execute("DELETE FROM books WHERE id=?", (book_id,))
            try:
                bin_dir.mkdir()
                (bin_dir / "book.json").write_text(json.dumps(b), encoding="utf-8")
                if src.is_dir():
                    os.rename(src, bin_dir / "files")
            except OSError as e:
                shutil.rmtree(bin_dir, ignore_errors=True)
                raise QuireError(f"“{b['title']}” couldn't be moved to the trash. If it's open in another program, close it "
                                 "and try again.") from e
            self._prune(src.parent)
        return token

    @staticmethod
    def _attached(db, book_id: int) -> list[dict]:
        """What the ideas keep about a book, in the order it can be put back."""
        links: dict[str, list] = {}
        for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
            for r in db.execute(f'PRAGMA foreign_key_list("{table}")') if table not in OWN else ():
                links.setdefault(r["table"], []).append((table, r["from"], r["on_delete"] == "SET NULL"))
        out, todo = [], [("books", [book_id])]
        for above, ids in todo:  # grows on the way
            for table, column, stays in links.get(above, ()):
                rows = [dict(r) for i in ids for r in db.execute(f'SELECT rowid AS row_id, * FROM "{table}" WHERE "{column}"=?', (i,))]
                if rows:
                    kept = [{"row_id": r["row_id"], column: r[column]} for r in rows] if stays else rows
                    out.append({"table": table, "column": column, "stays": stays, "rows": kept})
                if table in links and not stays:
                    todo.append((table, [r["id"] for r in rows]))
        return out

    @staticmethod
    def _reattach(db, book_id: int, b: dict) -> None:
        for part in b.get("attached", []):
            table, column = part["table"], part["column"]
            known = {r["name"] for r in db.execute(f'PRAGMA table_info("{table}")')}
            for r in part["rows"] if column in known else ():
                row_id = r.pop("row_id")
                if column == "book":
                    r["book"] = book_id
                if part["stays"]:
                    db.execute(f'UPDATE "{table}" SET "{column}"=? WHERE rowid=? AND "{column}" IS NULL', (r[column], row_id))
                    continue
                r = {k: v for k, v in r.items() if k in known}
                names = ",".join(f'"{k}"' for k in r)
                db.execute(f'INSERT OR IGNORE INTO "{table}"({names}) VALUES({",".join("?" * len(r))})', list(r.values()))

    def restore(self, tokens: list[str]) -> dict:
        """Bring items back from the trash. Returns {"ids": [...], "errors": [...]}."""
        ids, errors = [], []
        for token in tokens:
            title = "That book"
            try:
                if not re.fullmatch(r"(file-)?\d+-\d+", token) or not (self.trash / token / "book.json").is_file():
                    raise QuireError("That book is no longer in the trash.")
                b = json.loads((self.trash / token / "book.json").read_text(encoding="utf-8"))
                title = f"“{b['title']}”"
                ids.append(self._restore_file(token, b) if b.get("kind") == "file" else self._restore(token, b))
            except QuireError as e:
                errors.append(str(e))
            except (OSError, ValueError, KeyError) as e:
                errors.append(f"{title} couldn't be restored ({getattr(e, 'strerror', None) or type(e).__name__}). "
                              "Its files are still in the trash.")
        return {"ids": ids, "errors": errors}

    def _restore_file(self, token: str, b: dict) -> int:
        bin_dir, f = self.trash / token, b["files"][0]
        with self._write:
            row = self.db.execute("SELECT id FROM books WHERE uuid=?", (b["uuid"],)).fetchone()
            if row is None:
                raise QuireError(f"“{b['title']}” isn't in the library any more. Restore the book first.")
            if self.db.execute("SELECT 1 FROM files WHERE book=? AND format=?", (row[0], f["format"])).fetchone():
                raise QuireError(f"“{b['title']}” already has another {f['format'].upper()} file.")
            self.add_format(row[0], bin_dir / f["name"], f["format"], bool(f["drm"]), bool(f["made"]))
        shutil.rmtree(bin_dir, ignore_errors=True)
        return row[0]

    def _restore(self, token: str, b: dict) -> int:
        bin_dir = self.trash / token
        m = Meta(**{k: b[k] for k in ("title", "authors", "series", "series_index", "publisher", "pubdate", "language",
                                      "description", "tags", "identifiers")})
        with self.tx() as db:
            taken = db.execute("SELECT 1 FROM books WHERE uuid=?", (b["uuid"],)).fetchone()
            book_id = self._create(m, b["added"], b["status"] or "want", b["rating"], (b["title_sort"], b["author_sort"]),
                                   None if taken else b["uuid"], b.get("id"))
            files, dest, note = bin_dir / "files", self.folder(book_id), bin_dir / "moved-to"
            if not files.is_dir() and note.is_file():  # an earlier attempt was cut off after the move
                earlier = self.root / note.read_text(encoding="utf-8")
                if earlier.is_dir() and earlier != dest and within(self.root, earlier):
                    files = earlier
            note.write_text(str(dest.relative_to(self.root)), encoding="utf-8")
            dest.parent.mkdir(parents=True, exist_ok=True)
            if files.is_dir():
                if dest.is_dir():  # left by something that never finished; keep it rather than overwrite it
                    os.rename(dest, self.trash / f"stray-{time.time_ns()}")
                os.rename(files, dest)
            else:
                dest.mkdir(exist_ok=True)
            for f in b["files"]:
                f["book"] = book_id
                db.execute("INSERT INTO files(book,format,name,size,sha256,drm,made,added) "
                           "VALUES(:book,:format,:name,:size,:sha256,:drm,:made,:added)", f)
            db.execute("UPDATE books SET cover=? WHERE id=?", (int((dest / "cover.jpg").is_file()), book_id))
            if b["position"]:
                db.execute("INSERT INTO positions VALUES(?,?,?,?,?)", (book_id, *b["position"]))
            if k := b.get("kindle"):
                db.execute("INSERT INTO kindle(book,percent,furthest,read_at,words,device) VALUES(?,?,?,?,?,?)",
                           (book_id, k["percent"], k["furthest"], k["read_at"], b.get("words", ""), k.get("device") or "Kindle"))
            db.executemany("INSERT OR IGNORE INTO once_called VALUES(?,?)", [(book_id, x) for x in b.get("once_called", [])])
            db.executemany("UPDATE clippings SET book=? WHERE id=? AND book IS NULL", [(book_id, c) for c in b["clippings"]])
            db.executemany("INSERT OR IGNORE INTO shelved SELECT id,? FROM categories WHERE id=?", [(book_id, c) for c in b.get("categories", [])])
            db.executemany("INSERT OR IGNORE INTO listed SELECT id,?,? FROM lists WHERE id=?", [(book_id, now(), x) for x in b.get("lists", [])])
            self._reattach(db, book_id, b)
            self._write_opf(book_id)
        shutil.rmtree(bin_dir, ignore_errors=True)
        return book_id

    def _erase(self, book_id: int) -> None:
        folder = self.folder(book_id)
        with self.tx() as db:
            db.execute("DELETE FROM books WHERE id=?", (book_id,))
        shutil.rmtree(folder, ignore_errors=True)
        self._prune(folder.parent)

    def trash_list(self) -> list[dict]:
        out = []
        for item in self.trash.iterdir():
            try:
                b = json.loads((item / "book.json").read_text(encoding="utf-8"))
                kind = b["files"][0]["format"].upper() + " file" if b.get("kind") == "file" else ""
                out.append({"token": item.name, "title": b["title"], "authors": b["authors"], "only": kind,
                            "deleted": int(item.name.rsplit("-", 1)[1]) // 10 ** 6})
            except (OSError, ValueError, KeyError, IndexError):
                continue
        return sorted(out, key=lambda x: -x["deleted"])

    def trash_size(self) -> dict:
        size = sum(f.stat().st_size for f in self.trash.rglob("*") if f.is_file())
        return {"items": sum(1 for f in self.trash.iterdir() if f.name != ".DS_Store"), "size": size}

    def empty_trash(self) -> None:
        for item in list(self.trash.iterdir()):
            shutil.rmtree(item, ignore_errors=True)

    # -- care ---------------------------------------------------------------------------
    def _check(self) -> None:
        """Refuse a damaged catalogue, and keep a few daily copies of a sound one."""
        if self.db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("the catalogue failed its check")
        copies = self.private / "backups"
        copies.mkdir(exist_ok=True)
        today = copies / f"library-{datetime.now():%Y-%m-%d}.db"
        if not today.exists() and self.db.execute("SELECT count(*) FROM books").fetchone()[0]:
            tmp = copies / "copy.part"
            tmp.unlink(missing_ok=True)
            con = sqlite3.connect(tmp)
            try:
                self.db.backup(con)
            finally:
                con.close()
            os.replace(tmp, today)
            for old in sorted(copies.glob("library-*.db"))[:-7]:
                old.unlink(missing_ok=True)

    def _reconcile(self) -> None:
        """Repair what a power cut or crash leaves when it falls between moving files and saving the catalogue."""
        shutil.rmtree(self.incoming, ignore_errors=True)
        self.incoming.mkdir(exist_ok=True)
        folders: dict[str, Path] | None = None
        rows = self.db.execute("SELECT b.id, b.folder, f.format, f.name, f.size, f.sha256 FROM books b LEFT JOIN files f ON f.book=b.id "
                               "ORDER BY b.id").fetchall()
        for book_id, group in itertools.groupby(rows, key=lambda r: r["id"]):
            files = list(group)
            here = self.root / files[0]["folder"]
            if not here.is_dir():
                if folders is None:
                    folders = {}
                    for p in self.root.glob("*/* (*)"):
                        if p.parent != self.private and (n := re.search(r" \((\d+)\)$", p.name)):
                            folders[n.group(1)] = p
                    for p in self.trash.glob("*-*/files"):
                        folders.setdefault(p.parent.name.split("-")[0], p)
                found = folders.get(str(book_id))
                if found and not self._holds(found, files):  # someone else's folder that happens to end in a number
                    found = None
                if found is None:
                    if files[0]["format"] is None:
                        self._erase(book_id)
                    continue
                with self.tx() as db:
                    if within(self.private, found):  # its deletion was never finished
                        here.parent.mkdir(parents=True, exist_ok=True)
                        os.rename(found, here)
                        shutil.rmtree(found.parent, ignore_errors=True)
                    else:
                        here = found
                        db.execute("UPDATE books SET folder=? WHERE id=?", (found.relative_to(self.root).as_posix(), book_id))
            for f in files:
                if f["format"] is None:
                    # Quire stopped before the first file was in place, so there is no book here.
                    if not any(p.suffix.lstrip(".").lower() in FORMAT_ORDER for p in here.iterdir()):
                        self._erase(book_id)
                elif not (here / f["name"]).is_file():
                    match = [p for p in here.glob(f"*.{f['format']}") if p.stat().st_size == f["size"] and sha256_file(p) == f["sha256"]]
                    if match:
                        with self.tx() as db:
                            db.execute("UPDATE files SET name=? WHERE book=? AND format=?", (match[0].name, book_id, f["format"]))

    def _holds(self, folder: Path, files) -> bool:
        if within(self.private, folder):
            return True
        wanted = {(f["size"], f["sha256"]) for f in files if f["format"]}
        return any(p.is_file() and any(p.stat().st_size == size and sha256_file(p) == digest for size, digest in wanted)
                   for p in folder.iterdir())

    # -- reading position ---------------------------------------------------------------
    def position(self, book_id: int) -> dict | None:
        r = self.db.execute("SELECT spine,fraction,percent FROM positions WHERE book=?", (book_id,)).fetchone()
        return dict(r) if r else None

    def set_position(self, book_id: int, spine: int, fraction: float, percent: float) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO positions VALUES(?,?,?,?,?)",
                       (book_id, max(0, int(spine)), min(1.0, max(0.0, float(fraction))),
                        min(100.0, max(0.0, float(percent))), now()))
            db.execute("UPDATE books SET status=? WHERE id=? AND status IN ('want', 'reading')",
                       ("read" if float(percent) >= 100 else "reading", book_id))

    def kindle(self, book_id: int) -> dict | None:
        """How far this book was read on a Kindle, as of the last time one was connected."""
        r = self.db.execute("SELECT percent,furthest,read_at,device FROM kindle WHERE book=?", (book_id,)).fetchone()
        return dict(r) if r else None

    # Which books are on a Kindle or Kobo, as of the last look at it.
    def set_aboard(self, device: str, name: str, kind: str, ids) -> bool:
        """These books and no others are on it. False when that was known."""
        with self.tx() as db:
            was = {tuple(r) for r in db.execute("SELECT device,book FROM aboard WHERE device=? OR kind=? AND (device='' OR name=?)", (device, kind, name))}
            if was == {(device, i) for i in ids}:
                return False
            db.execute("DELETE FROM aboard WHERE device=? OR kind=? AND (device='' OR name=?)", (device, kind, name))
            db.executemany("INSERT INTO aboard VALUES(?,?,?,?)", [(device, name, kind, i) for i in set(ids)])
        return True

    def add_aboard(self, device: str, name: str, kind: str, book_id: int) -> None:
        with self.tx() as db:
            db.execute("INSERT OR REPLACE INTO aboard VALUES(?,?,?,?)", (device, name, kind, book_id))

    def _ahead_on_kindle(self, ids) -> dict[int, float]:
        """{book: percent} for books last read on a Kindle and not in Quire since."""
        marks = ",".join("?" * len(ids))
        return {r[0]: r[1] for r in self.db.execute(
            f"SELECT k.book,k.percent FROM kindle k LEFT JOIN positions p ON p.book=k.book WHERE k.book IN ({marks}) "
            "AND k.percent IS NOT NULL AND (p.updated IS NULL OR k.read_at>p.updated)", list(ids))}

    def kindle_place(self, book_id: int) -> float | None:
        return self._ahead_on_kindle([book_id]).get(book_id)

    def kindle_words(self, book_id: int) -> str:
        row = self.db.execute("SELECT words FROM kindle WHERE book=?", (book_id,)).fetchone()
        return row[0] if row else ""

    def set_kindle(self, book_id: int, percent: float | None, furthest: float | None, read_at: str, words: str = "",
                   device: str = "Kindle") -> bool:
        """Save the place a Kindle or Kobo reports. False when nothing new was read there."""
        with self.tx() as db:
            old = self.kindle(book_id)
            if old and (read_at < old["read_at"] or read_at == old["read_at"]):
                if words and read_at == old["read_at"]:
                    db.execute("UPDATE kindle SET percent=?, furthest=?, words=? WHERE book=?", (percent, furthest, words, book_id))
                return False  # the same place, or an older one from another Kindle
            db.execute("INSERT OR REPLACE INTO kindle(book,percent,furthest,read_at,words,device) VALUES(?,?,?,?,?,?)",
                       (book_id, percent, furthest, read_at, words, device))
            db.execute("INSERT INTO reads(book,percent,furthest,read_at,words) VALUES(?,?,?,?,?)", (book_id, percent, furthest, read_at, words))
            db.execute("UPDATE books SET status=? WHERE id=? AND status IN ('want', 'reading')",
                       ("read" if (percent or 0) >= FINISHED else "reading", book_id))
        return True

    def reads(self, book_id: int) -> list[dict]:
        """Every place a Kindle has reported for this book, oldest first."""
        return [dict(r) for r in self.db.execute("SELECT percent,furthest,read_at,words FROM reads WHERE book=? ORDER BY id", (book_id,))]

    # -- highlights ------------------------------------------------------------------------
    def add_clippings(self, items) -> int:
        added, books = 0, {}
        with self.tx() as db:
            for c in items:
                if ident := getattr(c, "book", None):  # it came out of a file that is known
                    books[c.title, c.author] = ident
                if (c.title, c.author) not in books:
                    authors = [c.author] if c.author else []
                    books[c.title, c.author] = self.match_book(c.title, authors)[0] or self._once_called(c.title, authors)
                values = (c.key, books[c.title, c.author], c.title, c.author, c.kind, c.page, c.location, c.made, c.text, now())
                added += db.execute("INSERT OR IGNORE INTO clippings(key,book,title,author,kind,page,location,made,text,imported) "
                                    "VALUES(?,?,?,?,?,?,?,?,?,?)", values).rowcount
                db.execute("UPDATE clippings SET book=? WHERE key=? AND book IS NULL", (books[c.title, c.author], c.key))
        return added

    # Those made while reading in Quire are rows like the others, whose key starts with "quire:". Where each is in the book is
    # kept beside it, and a note written on one is a second row at the same place, as a Kindle has it.
    def placed(self, book_id: int) -> list[dict]:
        rows = self.db.execute("SELECT c.id, c.key, c.kind, c.text, c.made, p.spine, p.letters, p.length, p.colour, p.words, (SELECT n.text FROM clippings n WHERE n.key=c.key || ':note') AS note "
                               "FROM placed p JOIN clippings c ON c.id=p.clipping WHERE c.book=? ORDER BY p.spine, p.letters", (book_id,))
        return [{k: r[k] for k in r.keys() if k != "key"} | {"note": r["note"] or "", "own": True} for r in rows]

    def add_mark(self, book_id: int, kind: str, at: tuple[int, int, int], percent: float, text: str, colour: str, words: str, note: str = "") -> int:
        if kind not in ("highlight", "bookmark") or colour not in MARKERS or not (0 <= min(at) and max(at) < 1e9) or not 0 <= percent <= 100 or (kind == "highlight") != bool(text.strip()):
            raise QuireError("The request wasn't understood.")
        with self.tx() as db:
            b = self.book(book_id)
            ident = db.execute("INSERT INTO clippings(key,book,title,author,kind,page,location,made,text,imported) VALUES(?,?,?,?,?,'',?,?,?,?)",
                               (f"quire:{uuidlib.uuid4()}", book_id, b["title"], b["authors"][0] if b["authors"] else "", kind, f"~{round(percent * 100)}", now()[:19] + "Z", text.strip()[:20000], now())).lastrowid
            db.execute("INSERT INTO placed VALUES(?,?,?,?,?,?)", (ident, *at, colour, " ".join(words.split())[:200]))
            if note.strip():
                self.edit_mark(ident, note=note)
        return ident

    def _own_mark(self, db, ident: int):
        row = db.execute("SELECT c.* FROM clippings c JOIN placed p ON p.clipping=c.id WHERE c.id=?", (ident,)).fetchone()
        if row is None:
            raise QuireError("That highlight wasn't made in Quire, so it can't be changed here.")
        return row

    def edit_mark(self, ident: int, colour: str | None = None, note: str | None = None) -> None:
        with self.tx() as db:
            c = self._own_mark(db, ident)
            if colour is not None:
                if colour not in MARKERS:
                    raise QuireError("The request wasn't understood.")
                db.execute("UPDATE placed SET colour=? WHERE clipping=?", (colour, ident))
            if note is not None:
                db.execute("DELETE FROM clippings WHERE key=?", (c["key"] + ":note",))
                if note.strip():
                    db.execute("INSERT INTO clippings(key,book,title,author,kind,page,location,made,text,imported) VALUES(?,?,?,?,'note','',?,?,?,?)",
                               (c["key"] + ":note", c["book"], c["title"], c["author"], c["location"], c["made"], note.strip()[:20000], now()))

    def delete_mark(self, ident: int) -> None:
        with self.tx() as db:
            c = self._own_mark(db, ident)
            db.execute("DELETE FROM clippings WHERE key IN (?,?)", (c["key"], c["key"] + ":note"))

    def match_book(self, title: str, authors: list[str]) -> tuple[int | None, bool]:
        """(book, certain). Without an author, one book of that title is a likely match but not a certain one.
        Two books with the same title and author, such as two translations, are no match: nothing says which it is."""
        if authors:
            for name in split_authors(authors[0]) or authors:
                rows = self.db.execute("SELECT id FROM books WHERE match=? LIMIT 2", (self._match(title, [name]),)).fetchall()
                if rows:
                    return (rows[0][0], True) if len(rows) == 1 else (None, False)
            return None, False
        rows = self.db.execute("SELECT id FROM books WHERE match LIKE ? ESCAPE '\\'",
                               (_like(match_key(title)) + "|%",)).fetchall()
        return (rows[0][0] if len(rows) == 1 else None), False

    def _once_called(self, title: str, authors: list[str]) -> int | None:
        """The one book that had this title and author before it was edited."""
        names = [self._match(title, [n]) for n in split_authors(authors[0]) or authors] if authors else [self._match(title, [])]
        found = {r[0] for n in names for r in self.db.execute("SELECT book FROM once_called WHERE match=?", (n,))}
        return found.pop() if len(found) == 1 else None

    def clippings(self, book_id: int | None = None) -> list[dict]:
        sql = "SELECT * FROM clippings" + (" WHERE book=?" if book_id is not None else "") + " ORDER BY title, id"
        return [dict(r) for r in self.db.execute(sql, (book_id,) if book_id is not None else ())]


def sound_number(n: float | None) -> float | None:
    return n if n is not None and abs(n) < 1e6 else None


def _validate(changes: dict) -> dict:
    out: dict = {}
    for k, v in changes.items():
        if k in ("authors", "tags"):
            if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
                raise QuireError(f"The list of {k} isn't valid.")
            items = [" ".join(x.split()) for x in v]
            seen: set[str] = set()
            out[k] = [x for x in items if x and not (x.casefold() in seen or seen.add(x.casefold()))]
        elif k == "identifiers":
            if not isinstance(v, dict):
                raise QuireError("The identifiers aren't valid.")
            out[k] = {str(a).strip().lower(): str(b).strip() for a, b in v.items() if str(a).strip() and str(b).strip()}
        elif k == "series_index":
            try:
                out[k] = None if v in (None, "") else float(v)
            except (TypeError, ValueError) as e:
                raise QuireError("The number in the series has to be a number, such as 2 or 2.5.") from e
            if out[k] is not None and not abs(out[k]) < 1e6:
                raise QuireError("The number in the series is out of range.")
        elif k == "rating":
            if not isinstance(v, int) or not 0 <= v <= 5:
                raise QuireError("A rating is a whole number from 0 to 5.")
            out[k] = v
        elif k == "status":
            if v not in STATUSES:
                raise QuireError("That reading status isn't valid.")
            out[k] = v
        else:
            text = str(v or "")
            out[k] = text.strip() if k == "description" else " ".join(text.split())
            if k == "title" and not out[k]:
                raise QuireError("A book needs a title.")
            if k == "pubdate" and out[k] and not re.fullmatch(r"\d{4}(-\d\d(-\d\d)?)?", out[k]):
                raise QuireError("Write the date as 2024, 2024-05 or 2024-05-31.")
    return out


# -- search ----------------------------------------------------------------------

def _like(text: str) -> str:
    return re.sub(r"([\\%_])", r"\\\1", text)


def parse_query(query: str) -> tuple[str, list]:
    """Turn 'austen tag:classics -status:read rating:>=4' into SQL. Values are always bound."""
    where, args = ["1"], []
    for m in re.finditer(r'(-?)(?:([A-Za-z]+):)?(>=|<=|>|<|=)?(?:"((?:[^"]|"")*)"|(\S+))', query or ""):
        neg, field, op, quoted, bare = m.groups()
        value = quoted.replace('""', '"') if quoted is not None else (bare or "")
        field = (field or "").lower()
        exact = op == "=" or quoted is not None
        if not value and field not in ("tag", "series", "author"):
            continue
        clause, params = None, []
        like = f"%{_like(fold(value))}%"
        if field in ("author", "tag"):
            table = {"author": "authors", "tag": "tags"}[field]
            if not value:
                clause = f"NOT EXISTS(SELECT 1 FROM {table} x WHERE x.book=b.id)"
            elif exact:
                clause, params = f"EXISTS(SELECT 1 FROM {table} x WHERE x.book=b.id AND x.name=? COLLATE NOCASE)", [value]
            else:
                clause, params = f"EXISTS(SELECT 1 FROM {table} x WHERE x.book=b.id AND fold(x.name) LIKE ? ESCAPE '\\')", [like]
        elif field in ("series", "publisher", "language", "title"):
            if not value or exact:
                clause, params = f"b.{field}=? COLLATE NOCASE", [value]
            else:
                clause, params = f"fold(b.{field}) LIKE ? ESCAPE '\\'", [like]
        elif field == "category" and value.isdecimal():
            clause = ("b.id IN (WITH RECURSIVE t(id) AS (SELECT ? UNION SELECT c.id FROM categories c JOIN t ON c.parent=t.id) "
                      "SELECT s.book FROM filed s JOIN t ON s.category=t.id)")
            params = [int(value[:18])]
        elif field == "category":
            clause, params = "EXISTS(SELECT 1 FROM filed s JOIN categories c ON c.id=s.category WHERE s.book=b.id AND fold(c.name) LIKE ? ESCAPE '\\')", [like]
        elif field == "list" and value.isdecimal():
            clause, params = "EXISTS(SELECT 1 FROM listed x WHERE x.book=b.id AND x.list=?)", [int(value[:18])]
        elif field == "format":
            params = [v.strip() for v in value.lower().split(",")][:20]  # any of them
            clause = f"EXISTS(SELECT 1 FROM files x WHERE x.book=b.id AND x.format IN ({','.join('?' * len(params))}))"
        elif field == "status":
            params = ["want" if v.strip() in ("unread", "none") else v.strip() for v in value.lower().split(",")][:20]
            clause = f"b.status IN ({','.join('?' * len(params))})"
        elif field == "words" and re.fullmatch(r"\d{1,9}", value):
            clause, params = f"EXISTS(SELECT 1 FROM edges x WHERE x.book=b.id AND x.words{op or '='}?)", [int(value)]
        elif field == "rating" and re.fullmatch(r"\d", value):
            clause, params = f"b.rating{op or '='}?", [int(value)]
        elif field == "year" and re.fullmatch(r"\d{4}", value):
            clause, params = f"CAST(substr(b.pubdate,1,4) AS INTEGER){op or '='}? AND b.pubdate<>''", [int(value)]
        elif field == "is" and value == "locked":
            clause = "EXISTS(SELECT 1 FROM files x WHERE x.book=b.id AND x.drm=1)"
        else:
            text = m.group(0)[len(neg):].strip('"') if field else (op or "") + value
            clause, params = "b.search LIKE ? ESCAPE '\\'", [f"%{_like(fold(text))}%"]
        where.append(f"NOT ({clause})" if neg else f"({clause})")
        args += params
    return " AND ".join(where), args
