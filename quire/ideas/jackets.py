"""Jackets: a cover for a book without one, drawn on the page from how long its chapters are."""
from __future__ import annotations

import json

from . import Idea

LINES = 28   # as many as can be told apart on a small cover
SMALL = 50   # words; title pages and dedications aren't chapters


def lengths(text) -> list[int]:
    """The words in each chapter, joined with their neighbours when there are more than fit."""
    starts = sorted({c.start for c in text.chapters})
    before = text.words_before
    found = [before[b] - before[a] for a, b in zip(starts, [*starts[1:], len(text.passages)])]
    found = [n for n in found if n >= SMALL] or [n for n in found if n]
    step = -(-len(found) // LINES)
    return [sum(found[i:i + step]) // len(found[i:i + step]) for i in range(0, len(found), step)] if found else []


class Jackets(Idea):
    key, group = "jackets", "Covers and shelves"
    label = "Jackets"
    what = "Books without a cover get one drawn from their own chapters, a line for each."
    off = "Off: books without a cover show their title on a plain colour."
    default = True
    studies = True
    schema = "CREATE TABLE IF NOT EXISTS jackets(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, lines TEXT NOT NULL)"

    def study(self, book_id, text):
        found = lengths(text)
        longest = max(found, default=0)
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO jackets SELECT id,? FROM books WHERE id=?",
                       (json.dumps([max(4, round(100 * n / longest)) for n in found]), book_id))

    def extra(self, books):
        ids = [b["id"] for b in books if not b["cover"]]
        return {r[0]: json.loads(r[1]) for r in self.lib.db.execute(
            f"SELECT book, lines FROM jackets WHERE book IN ({','.join('?' * len(ids))})", ids)}
