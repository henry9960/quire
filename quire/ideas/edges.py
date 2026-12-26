"""Books with edges: how long each book is, and where in it the person's highlights are."""
from __future__ import annotations

import json
import logging
import threading

from . import Idea

log = logging.getLogger("quire")


class Edges(Idea):
    key, group = "edges", "Covers and shelves"
    label = "Books with edges"
    what = "Covers show their pages: thicker for longer books, with a ribbon at your place and a flag for each highlight."
    off = "Off: every cover is flat, whatever the book's length."
    default = True
    studies = True
    schema = """CREATE TABLE IF NOT EXISTS edges(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
        words INTEGER NOT NULL, marks TEXT NOT NULL, seen TEXT NOT NULL)"""

    def __init__(self, service):
        super().__init__(service)
        self._lock, self._stale = threading.Lock(), set()

    def study(self, book_id, text):
        self._save(book_id, text.words)

    def _save(self, book_id: int, words: int) -> None:
        seen = self._seen([book_id]).get(book_id, "")
        # A flag for each percent of the book is as fine as a cover can show.
        marks = sorted({round(m["percent"]) for m in self.service.highlights(book_id) if m["percent"] is not None}) if seen else []
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO edges SELECT id,?,?,? FROM books WHERE id=?", (words, json.dumps(marks), seen, book_id))

    def _seen(self, ids: list[int]) -> dict[int, str]:
        """{book: something that changes when it gains or loses a highlight}"""
        return {r[0]: f"{r[1]}|{r[2]}" for r in self.lib.db.execute(
            f"SELECT book, count(*), max(id) FROM clippings WHERE book IN ({','.join('?' * len(ids))}) GROUP BY book", ids)}

    def extra(self, books):
        ids = [b["id"] for b in books]
        rows = self.lib.db.execute(f"SELECT * FROM edges WHERE book IN ({','.join('?' * len(ids))})", ids).fetchall()
        seen = self._seen(ids)
        self._refresh({r["book"]: r["words"] for r in rows if r["seen"] != seen.get(r["book"], "")})
        return {r["book"]: {"words": r["words"], "marks": json.loads(r["marks"])} for r in rows if r["words"]}

    def _refresh(self, books: dict[int, int]) -> None:
        """Highlights came in since these were last looked at. Finding them in the text is too slow for a page of covers."""
        with self._lock:
            books = {i: words for i, words in books.items() if i not in self._stale}
            self._stale |= set(books)
        if not books:
            return

        def work(job):
            try:
                for book_id, words in books.items():
                    job.check()
                    try:
                        self._save(book_id, words)
                    except Exception:  # noted as looked at all the same, or the page would ask again for ever
                        log.exception("the highlights of book %s couldn't be placed", book_id)
                        with self.lib.tx() as db:
                            db.execute("UPDATE edges SET seen=? WHERE book=?", (self._seen([book_id]).get(book_id, ""), book_id))
                    job.tick()
            finally:
                with self._lock:
                    self._stale -= set(books)
                self.service.filled += 1  # the window redraws

        def unused():
            with self._lock:
                self._stale -= set(books)
        self.service.jobs.start("ideas", "edges", "Marking your highlights", len(books), work, unused)
