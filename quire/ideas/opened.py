"""Did it open? Some Kindles from 2024 show certain books as one blank page and then report them as read to the end."""
from __future__ import annotations

from ..library import FINISHED, now
from ..util import QuireError
from . import GROUPS, Idea
from .notme import NEAR, minutes

FAST = 500    # words a minute: reaching the end sooner than this means the book wasn't read
SLACK = 2     # minutes by which the Kindle's clock may be off, and the least time given to any book


class Opened(Idea):
    key, group = "opened", GROUPS[4]
    label = "Did it open?"
    what = "Ask about a new book that your Kindle calls finished within minutes, because it may have opened as a blank page."
    off = "Off: a book that opened blank is marked as finished."
    default = True
    unproven = "Not yet tried with a book that opens blank on a real Kindle."
    # state: sent, then asked, then fine or blank. The place is what the Kindle reported, which isn't believed until the person says so.
    schema = """CREATE TABLE IF NOT EXISTS opened(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, state TEXT NOT NULL,
        sent TEXT NOT NULL, status TEXT NOT NULL DEFAULT '', percent REAL, furthest REAL, words TEXT NOT NULL DEFAULT '',
        read_at TEXT NOT NULL DEFAULT '')"""

    def _row(self, book_id):
        return self.lib.db.execute("SELECT * FROM opened WHERE book=?", (book_id,)).fetchone()

    def _set(self, book_id, **values):
        with self.lib.tx() as db:
            db.execute(f"UPDATE opened SET {','.join(k + '=?' for k in values)} WHERE book=?", (*values.values(), book_id))

    def sent(self, device_id, book, name, path):
        row = self._row(book["id"])
        if name.endswith((".pdf", ".txt")) or row and row["state"] == "fine":
            return
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO opened(book, state, sent) VALUES(?, 'sent', ?)", (book["id"], now()))

    def judge(self, book_id, percent, furthest, read_at):
        row = self._row(book_id)
        if row is None:
            return percent, furthest
        if row["state"] == "fine":
            # The answer was that it opened, not that it was read, so that one report stays aside.
            return (None, None) if row["read_at"] and read_at <= row["read_at"] else (percent, furthest)
        if row["state"] in ("asked", "blank"):
            if percent is not None and not self._blank(percent, furthest):  # it opens after all
                self._set(book_id, state="fine", read_at="")
                return percent, furthest
            if read_at > row["read_at"]:
                self._set(book_id, percent=percent, furthest=furthest, words=self.service.ideas.words, read_at=read_at)
            return None, None
        if (not self._blank(percent, furthest) or any(r["percent"] is not None for r in self.lib.reads(book_id))
                or not self._too_soon(book_id, row["sent"], read_at)):
            return percent, furthest
        self._set(book_id, state="asked", status=self.lib.book(book_id)["status"], percent=percent, furthest=furthest,
                  words=self.service.ideas.words, read_at=read_at)
        return None, None

    @staticmethod
    def _blank(percent, furthest) -> bool:
        """Whether this could come from a book that shows as one blank page. A page in the middle could not, wherever else they looked."""
        return max(percent or 0, furthest or 0) >= FINISHED and not NEAR < (percent or 0) < FINISHED

    def _too_soon(self, book_id, sent, read_at) -> bool:
        """Whether the end was reached sooner after the book was sent than anyone could read it."""
        spent = minutes(sent, read_at or now())
        if spent is None or spent < -SLACK:  # it was read before this copy went
            return False
        try:
            words = self.service.text(book_id).words
        except QuireError:
            words = 0
        return spent < max(SLACK, words / FAST)

    def synced(self, sync):
        for book_id in sync.moved:
            row = self._row(book_id)
            if not row or row["state"] not in ("asked", "blank"):
                continue
            with self.lib.tx() as db:  # opening it isn't reading it
                db.execute("UPDATE books SET status=? WHERE id=? AND status='reading'", (row["status"], book_id))
            if row["state"] == "asked":
                sync.say(f"{self.lib.book(book_id)['title']} may have opened as a blank page. Quire asks about it above your books.")

    def extra(self, books):
        marks = ",".join("?" * len(books))
        return {r[0]: {"state": r[1]} for r in self.lib.db.execute(
            f"SELECT book, state FROM opened WHERE state IN ('asked', 'blank') AND book IN ({marks})", [b["id"] for b in books])}

    def routes(self):
        return [("GET", "", self.asked), ("POST", "/<int:book_id>", self.answer)]

    def asked(self):
        """The books still to be asked about."""
        return {"books": [dict(r) for r in self.lib.db.execute(
            "SELECT b.id, b.title FROM opened o JOIN books b ON b.id=o.book WHERE o.state='asked' ORDER BY o.read_at DESC")]}

    def answer(self, book_id):
        from flask import request
        fine, row = (request.get_json(silent=True) or {}).get("fine"), self._row(book_id)
        if row is None or row["state"] not in ("asked", "blank") or not isinstance(fine, bool):
            raise QuireError("That question has already been answered.")
        if not fine:
            self._set(book_id, state="blank")
        elif row["percent"] is None or self._too_soon(book_id, row["sent"], row["read_at"]):
            self._set(book_id, state="fine")
        else:  # it has been long enough by now, so the end is where they are
            self._set(book_id, state="fine", read_at="")
            with self.lib.tx() as db:
                place = row["percent"], row["furthest"], row["words"], book_id, row["read_at"]
                db.execute("UPDATE kindle SET percent=?, furthest=?, words=? WHERE book=? AND read_at=?", place)
                db.execute("UPDATE reads SET percent=?, furthest=?, words=? WHERE book=? AND read_at=?", place)
                db.execute("UPDATE books SET status=? WHERE id=? AND status IN ('', 'reading')",
                           ("read" if row["percent"] >= FINISHED else "reading", book_id))
        return self.asked()
