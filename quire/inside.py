"""Finds words inside the books: an index of every passage, in a file of its own that can be made again at any time."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
from pathlib import Path

from .booktext import BookText
from .marks import Places
from .sidecar import letters
from .util import QuireError

log = logging.getLogger(__name__)

VERSION = 1
SHIFT = 22  # a row is its book's number and then the passage's
OPEN, SHUT = "\x02", "\x03"  # around the words that were found
FIELDS = {"author", "tag", "series", "publisher", "language", "title", "category", "list", "format", "status", "words", "rating", "year", "is"}
UNSPACED = re.compile("[\u3040-\u30ff\u3400-\u9fff\u0e00-\u0e7f]")  # written without spaces, so there are no words to look up
BEFORE, AFTER = 80, 200


def asked(query: str) -> tuple[list[str], str]:
    """The words to look for inside books, and the rest, which says in which books: 'whale tag:classics' is (['whale'], 'tag:classics')."""
    words, rest = [], []
    for m in re.finditer(r'(-?)(?:([A-Za-z]+):)?(>=|<=|>|<|=)?(?:"((?:[^"]|"")*)"|(\S+))', query or ""):
        if (m[2] or "").lower() in FIELDS:
            rest.append(m[0])
        elif not m[1]:
            words.append(m[0].strip('"'))
    return words[:12], " ".join(rest)


def rules(words: list[str]) -> list[str]:
    """What to ask the index, the best first: the words in a row, then all of them in one passage. The last may still be being typed."""
    parts = [p for w in words if (p := " ".join(re.findall(r"\w+", w)))]
    if not parts:
        return []
    row = f'"{" ".join(parts)}"*'
    return [row] if len(parts) == 1 else [row, " AND ".join(f'"{p}"' for p in parts[:-1]) + f' AND "{parts[-1]}"*']


class Inside:
    def __init__(self, path: Path):
        self._lock, self.db = threading.Lock(), None
        for last in (False, True):
            try:
                self.db = self._open(path)
                return
            except sqlite3.OperationalError:
                log.warning("searching inside books isn't possible here", exc_info=True)  # this Python came without the index
                return
            except sqlite3.DatabaseError:
                if last:
                    log.warning("the index of the books can't be used", exc_info=True)
                    return
                for end in ("", "-wal", "-shm"):  # damaged: it is made again
                    path.with_name(path.name + end).unlink(missing_ok=True)

    @staticmethod
    def _open(path: Path) -> sqlite3.Connection:
        db = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA synchronous=NORMAL")
            if db.execute("PRAGMA user_version").fetchone()[0] != VERSION:
                db.executescript("DROP TABLE IF EXISTS passages; DROP TABLE IF EXISTS books;")
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(text, tokenize='unicode61 remove_diacritics 2')")
            db.execute("CREATE TABLE IF NOT EXISTS books(id INTEGER PRIMARY KEY, source TEXT NOT NULL, passages INTEGER NOT NULL, chapters TEXT NOT NULL)")
            db.execute(f"PRAGMA user_version={VERSION}")
        except BaseException:
            db.close()
            raise
        return db

    def close(self) -> None:
        with self._lock:
            if self.db:
                self.db.close()
                self.db = None

    # -- filling it ----------------------------------------------------------------------
    def sources(self) -> dict[int, str]:
        """Which files of each book are in here."""
        with self._lock:
            return dict(self.db.execute("SELECT id, source FROM books")) if self.db else {}

    def put(self, book: int, source: str, text: BookText | None) -> None:
        """A book that can't be read goes in empty, so that it isn't tried every time."""
        with self._lock:
            if not self.db:
                return
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._drop(book)
                shown = text.passages if text else []
                self.db.executemany("INSERT INTO passages(rowid, text) VALUES(?,?)", ((book << SHIFT | n, p.text) for n, p in enumerate(shown[:1 << SHIFT])))
                self.db.execute("INSERT INTO books VALUES(?,?,?,?)", (book, source, len(shown), json.dumps([[c.start, c.title] for c in text.chapters] if text else [], ensure_ascii=False)))
                self.db.execute("COMMIT")
            except BaseException:
                self.db.execute("ROLLBACK")
                raise

    def drop(self, books) -> None:
        with self._lock:
            for book in books if self.db else ():
                self._drop(book)

    def _drop(self, book: int) -> None:
        self.db.execute("DELETE FROM passages WHERE rowid>=? AND rowid<?", (book << SHIFT, (book + 1) << SHIFT))
        self.db.execute("DELETE FROM books WHERE id=?", (book,))

    # -- looking ---------------------------------------------------------------------------
    def _found(self, words: list[str], books: set[int]):
        """(which rule, its count for each book) for every rule that finds something."""
        for rule in rules(words):
            counts = {b: n for b, n in self.db.execute(f"SELECT rowid>>{SHIFT}, count(*) FROM passages WHERE passages MATCH ? GROUP BY 1", (rule,)) if b in books}
            if counts:
                yield rule, counts

    def search(self, words: list[str], books: set[int], most: int = 12, each: int = 3) -> dict:
        """{total, books: [{id, count, places: [{n, chapter, percent, text: [before, hit, after, ...]}]}]}: books with the words in a row
        come first, then those that have them most often."""
        with self._lock:
            if not self.db or not words:
                return {"total": 0, "books": []}
            if UNSPACED.search("".join(words)):
                return self._scan(words, books, most, each)
            order: dict[int, tuple] = {}
            for rule, counts in self._found(words, books):
                for b, n in sorted(counts.items(), key=lambda x: -x[1]):
                    order.setdefault(b, (rule, n))
            out = []
            for b, (rule, n) in list(order.items())[:most]:  # sentences come before headings and the lines of an index
                rows = self.db.execute(f"SELECT rowid, highlight(passages, 0, '{OPEN}', '{SHUT}') FROM passages WHERE passages MATCH ? AND rowid>=? AND rowid<? "
                                       "ORDER BY length(text)<80, rank LIMIT ?", (rule, b << SHIFT, (b + 1) << SHIFT, each)).fetchall()
                out.append({"id": b, "count": n, "places": self._places(b, rows)})
            return {"total": len(order), "books": out}

    def _scan(self, words: list[str], books: set[int], most: int, each: int) -> dict:
        found: dict[int, list] = {}
        want = "".join(words)
        for row, text in self.db.execute("SELECT rowid, text FROM passages WHERE instr(text, ?)", (want,)):
            if row >> SHIFT in books:
                found.setdefault(row >> SHIFT, []).append((row, text.replace(want, OPEN + want + SHUT)))
        order = sorted(found.items(), key=lambda x: -len(x[1]))
        return {"total": len(order), "books": [{"id": b, "count": len(rows), "places": self._places(b, rows[:each])} for b, rows in order[:most]]}

    def _places(self, book: int, rows) -> list[dict]:
        total, chapters = self.db.execute("SELECT passages, chapters FROM books WHERE id=?", (book,)).fetchone()
        chapters, out = json.loads(chapters), []
        for row, text in sorted(rows):
            n = row & (1 << SHIFT) - 1
            out.append({"n": n, "text": cut(text), "chapter": next((t for start, t in reversed(chapters) if start <= n), ""), "percent": round(100 * n / max(1, total))})
        return out

    def place(self, service, book: int, n: int, words: list[str]) -> dict:
        """Where the reader opens for a passage that was found: {spine, letters, length}, {page} in a PDF, or {percent} if the book has changed since."""
        with Places(service, book) as places:
            shown = places.text.passages
            if not 0 <= n < len(shown):
                return {"percent": 0}
            if places.kind == "pdf":
                return {"page": shown[n].part + 1}
            start, hit = 0, shown[n].text[:80]
            with self._lock:
                rows = [r[0] for rule in (rules(words) if self.db else ()) for r in self.db.execute(
                    f"SELECT highlight(passages, 0, '{OPEN}', '{SHUT}') FROM passages WHERE passages MATCH ? AND rowid=?", (rule, book << SHIFT | n))]
            if rows and rows[0].replace(OPEN, "").replace(SHUT, "") == shown[n].text:
                before, _, rest = rows[0].partition(OPEN)
                start, hit = len(letters(before)), rest.partition(SHUT)[0]
            return places.of(n, start, hit) or {"percent": places.text.percent(n)}


def cut(text: str) -> list[str]:
    """The passage around the first words found, as [plain, found, plain, found, ..., plain]."""
    first = text.find(OPEN)
    start = 0 if first <= BEFORE else text.rfind(" ", 0, first - BEFORE) + 1 or first - BEFORE
    end = first + AFTER
    if end < len(text):
        end = max(text.find(SHUT, first) + 1, text.rfind(" ", first, end))
        text = text[:end] + (SHUT if text.count(OPEN, 0, end) > text.count(SHUT, 0, end) else "") + "\u2026"
    return re.split(f"[{OPEN}{SHUT}]", ("\u2026" if start else "") + text[start:])


def find(service, query: str, among: str, book: int | None = None) -> dict:
    words, rest = asked(query)
    if len("".join(words)) < (1 if UNSPACED.search(query) else 3):
        return {"total": 0, "books": [], "reading": 0}
    every = set(service.lib.ids(f"{rest} {among}"))
    got = service.inside.search(words, every & {book} if book else every, **({"each": 200} if book else {}))
    about = {b["id"]: b for b in service.lib.rows(b["id"] for b in got["books"])}
    got["books"] = [about[b["id"]] | b for b in got["books"] if b["id"] in about]
    got["reading"] = len(every - set(service.inside.sources())) if service.inside.db else 0
    return got


def place(service, book: int, n: int, query: str) -> dict:
    if not service.lib.rows([book]):
        raise QuireError("That book isn't in your library.")
    return {"book": book} | service.inside.place(service, book, n, asked(query)[0])
