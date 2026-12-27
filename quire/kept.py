"""What was fetched for Discover, kept on this computer so that it is there at once the next time.

Answers and covers can be thrown away at any moment: they are only copies of what Open Library says."""
import itertools
import json
import logging
import queue
import re
import sqlite3
import threading
import time
from pathlib import Path

from .util import fold

DAY = 86400
MOST_BOOKS, MOST_COVERS = 8000, 4000
_COVER = re.compile(r"/b/id/(\d{1,12})-L\.jpg$")


def cover_id(book: dict) -> int | None:
    found = _COVER.search(book.get("cover") or "")
    return int(found.group(1)) if found else None


class Kept:
    def __init__(self, folder: Path):
        self.folder, self.covers = folder, folder / "covers"
        self.covers.mkdir(parents=True, exist_ok=True)
        self._lock, self._books = threading.RLock(), None
        self._db = self._open()
        old = sorted(self.covers.iterdir(), key=lambda f: f.stat().st_mtime, reverse=True)
        for f in old[MOST_COVERS:] + [f for f in old if f.suffix == ".part"]:
            f.unlink(missing_ok=True)

    def _open(self) -> sqlite3.Connection:
        path = self.folder / "discover.db"
        for again in (True, False):
            db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=OFF")
                db.execute("CREATE TABLE IF NOT EXISTS answers(asked TEXT PRIMARY KEY, at REAL NOT NULL, answer TEXT NOT NULL)")
                db.execute("CREATE TABLE IF NOT EXISTS books(key TEXT PRIMARY KEY, at REAL NOT NULL, book TEXT NOT NULL)")
                db.execute("DELETE FROM answers WHERE at<?", (time.time() - 90 * DAY,))
                db.execute("DELETE FROM books WHERE key NOT IN (SELECT key FROM books ORDER BY at DESC LIMIT ?)", (MOST_BOOKS,))
                return db
            except sqlite3.DatabaseError:  # damaged, and nothing in it can't be fetched again
                db.close()
                if not again:
                    raise
                path.unlink(missing_ok=True)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- answers ---------------------------------------------------------------------
    def get(self, *asked) -> tuple[float, object] | None:
        """(how old it is in days, the answer), or None if it was never asked."""
        with self._lock:
            row = self._db.execute("SELECT at, answer FROM answers WHERE asked=?", (json.dumps(asked),)).fetchone()
        return ((time.time() - row[0]) / DAY, json.loads(row[1])) if row else None

    def put(self, answer, *asked) -> None:
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO answers VALUES(?,?,?)", (json.dumps(asked), time.time(), json.dumps(answer)))

    # -- every book that was ever in an answer -------------------------------------------
    def add(self, books: list[dict]) -> None:
        with self._lock:
            now = time.time()
            self._db.executemany("INSERT OR REPLACE INTO books VALUES(?,?,?)", [(b["key"], now, json.dumps(b)) for b in books])
            if self._books is not None:
                self._books.update((b["key"], (_words(b), b)) for b in books)

    def books(self) -> list[tuple[str, dict]]:
        with self._lock:
            if self._books is None:
                self._books = {b["key"]: (_words(b), b) for b in (json.loads(r[0]) for r in self._db.execute("SELECT book FROM books"))}
            return list(self._books.values())

    # -- covers -----------------------------------------------------------------------
    def cover(self, ident: int, size: str = "M") -> Path:
        return self.covers / f"{int(ident)}-{size}.jpg"

    def save_cover(self, ident: int, size: str, data: bytes) -> None:
        path = self.cover(ident, size)
        part = path.with_suffix(f".{threading.get_ident()}.part")
        part.write_bytes(data)
        part.replace(path)


class Errands:
    """Small jobs for a few threads in the background, the most urgent first. What fails is simply done the next time somebody asks."""

    def __init__(self, hands: int = 4):
        self.hands, self.wanted, self.queue = hands, set(), queue.PriorityQueue()
        self._lock, self._turn, self.threads, self.over = threading.Lock(), itertools.count(), [], False

    def add(self, name, work, urgency: int = 5) -> None:
        with self._lock:
            if self.over or name in self.wanted:
                return
            self.wanted.add(name)
            self.queue.put((urgency, next(self._turn), name, work))
            if not self.threads:
                self.threads = [threading.Thread(target=self._run, daemon=True, name="errands") for _ in range(self.hands)]
                for t in self.threads:
                    t.start()

    def _run(self) -> None:
        while not self.over:
            _, _, name, work = self.queue.get()
            try:
                if not self.over:
                    work()
            except Exception as e:
                logging.getLogger("quire").info("not fetched ahead: %s", type(e).__name__)
            finally:
                with self._lock:
                    self.wanted.discard(name)

    def close(self) -> None:
        self.over = True
        for _ in range(self.hands):
            self.queue.put((-1, next(self._turn), None, lambda: None))


def _words(book: dict) -> str:
    return f" {fold(' '.join([book['title'], book.get('subtitle') or '', *book['authors'], *book['themes']]))}"
