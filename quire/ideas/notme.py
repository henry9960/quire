"""That wasn't me reading: a jump to the endnotes, or a peek at the end, doesn't count as progress."""
from __future__ import annotations

import re
from datetime import datetime

from ..library import FINISHED
from ..util import QuireError, fold
from . import GROUPS, Idea

FAST = 1000   # words a minute. Nobody reads a book faster than this, though many page through one.
FAR = 20      # percent of the book
NEAR = 1      # percent. Two reports this close are the same place.
# What stands behind the last chapter, in the languages the Kindle speaks best.
BEHIND = re.compile(r"^(the )?(end ?notes?|foot ?notes?|notes?|index|bibliography|references|sources|works cited|glossary|appendi(x|ces)|"
                    r"acknowledge?ments?|further reading|about the (author|publisher|type)|also by|credits|copyright|permissions|"
                    r"anmerkungen|register|literatur(verzeichnis)?|danksagung|anhang|remerciements|bibliographie|notas|indice|agradecimientos|"
                    r"bibliografia|note|ringraziamenti|noten|dankwoord)\b")


def minutes(start: str, end: str) -> float | None:
    try:
        return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 60
    except (TypeError, ValueError):
        return None


class NotMe(Idea):
    key, group = "notme", GROUPS[3]
    label = "That wasn't me reading"
    what = "Keep your place when the Kindle was only turned to the notes or the last page for a moment."
    off = "Off: your place is wherever the Kindle was last open."
    default = True
    # `held` is 1 while the place itself is set aside, and 0 when only the furthest page is. `since` is when the kept place was read.
    schema = """CREATE TABLE IF NOT EXISTS notme(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, percent REAL NOT NULL,
        furthest REAL NOT NULL, words TEXT NOT NULL, read_at TEXT NOT NULL, since TEXT NOT NULL, held INTEGER NOT NULL)"""

    def _row(self, book_id):
        return self.lib.db.execute("SELECT * FROM notme WHERE book=?", (book_id,)).fetchone()

    def _keep(self, book_id, *values):
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO notme VALUES(?,?,?,?,?,?,?)", (book_id, *values))

    def _drop(self, book_id):
        with self.lib.tx() as db:
            db.execute("DELETE FROM notme WHERE book=?", (book_id,))

    def judge(self, book_id, percent, furthest, read_at):
        before, row = self.lib.kindle(book_id), self._row(book_id)
        if percent is None or not read_at or not before or before["percent"] is None or read_at < before["read_at"]:
            return percent, furthest
        kept = before["percent"], before["furthest"]
        held = row is not None and row["held"]
        if held and read_at == row["read_at"]:
            return kept  # the same page as last time, not a second look
        if held and percent >= row["percent"] - NEAR:
            self._drop(book_id)
            return percent, furthest
        since = row["since"] if held else before["read_at"]
        far = max(percent, furthest or 0)
        if read_at != before["read_at"] and self._jumped(book_id, kept[0], percent, since, read_at):
            self._keep(book_id, percent, far, self.service.ideas.words, read_at, since, 1)
            return kept
        # The Kindle goes on calling the end the furthest page after the person has turned back.
        reached = max(percent, kept[1] or 0) if read_at != before["read_at"] or row else far
        if row and percent < row["furthest"] - NEAR and far <= row["furthest"] + NEAR:
            self._keep(book_id, percent, row["furthest"], "", read_at, since, 0)
            return percent, min(far, reached)
        if self._jumped(book_id, reached, far, since, read_at):
            self._keep(book_id, percent, far, "", read_at, since, 0)
            return percent, reached
        if row:
            self._drop(book_id)
        return percent, furthest

    def _jumped(self, book_id, start: float, end: float, since: str, now: str) -> bool:
        """Whether nobody could have read from start to end in that time, and it is a leap or a look at the back of the book."""
        spent = minutes(since, now)
        if end - start < 2 * NEAR or spent is None or spent > 24 * 60:
            return False
        try:
            text = self.service.text(book_id)
        except QuireError:
            return False
        if not text.passages:
            return False
        a, b = text.at(start), text.at(end)
        behind = next((c.start for c in text.chapters if c.start >= len(text.passages) / 2 and BEHIND.match(fold(c.title).strip())), None)
        if end - start <= FAR and (behind is None or not a < behind <= b):
            return False
        return (text.words_before[b] - text.words_before[a]) / FAST > max(0.0, spent)

    def synced(self, sync):
        for book_id in sync.moved:
            row, now = self._row(book_id), self.lib.kindle(book_id)
            if row and row["held"] and now and row["read_at"] == now["read_at"]:
                sync.say(f"{self.lib.book(book_id)['title']} jumped to {row['percent']:.0f}%, so Quire kept your place at {now['percent']:.0f}%.")

    def extra(self, books):
        marks = ",".join("?" * len(books))
        return {r[0]: {"said": r[1], "kept": r[2]} for r in self.lib.db.execute(
            "SELECT n.book, n.percent, k.percent FROM notme n JOIN kindle k ON k.book=n.book AND k.read_at=n.read_at "
            f"WHERE n.held=1 AND n.book IN ({marks})", [b["id"] for b in books])}

    def routes(self):
        return [("POST", "/use/<int:book_id>", self.use)]

    def use(self, book_id):
        """The person says they really are there."""
        with self.lib.tx() as db:
            row = self._row(book_id)
            if not row or not row["held"]:
                raise QuireError("Your place in this book has changed since. Look at it again.")
            place = row["percent"], row["furthest"], row["words"], book_id, row["read_at"]
            if db.execute("UPDATE kindle SET percent=?, furthest=?, words=? WHERE book=? AND read_at=?", place).rowcount:
                db.execute("UPDATE reads SET percent=?, furthest=?, words=? WHERE book=? AND read_at=?", place)
                if row["percent"] >= FINISHED:
                    db.execute("UPDATE books SET status='read' WHERE id=? AND status IN ('', 'reading')", (book_id,))
            db.execute("DELETE FROM notme WHERE book=?", (book_id,))
        return {"percent": place[0]}

    def turned(self, on):
        if not on:  # the next sync takes the Kindle's word for everything
            with self.lib.tx() as db:
                db.execute("DELETE FROM notme")
