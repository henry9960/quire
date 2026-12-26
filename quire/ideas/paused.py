"""Not for now: put a book down without calling it finished or unread."""
from __future__ import annotations

from ..library import FINISHED
from . import Idea


class Paused(Idea):
    key, group = "paused", "Covers and shelves"
    label = "Not for now"
    what = "Put a book down without calling it finished. It keeps your place and waits in its own list."
    off = "Off: a book you've started stays under Reading."
    default = True

    def turned(self, on):
        """Without the list, a book in it would be nowhere. It comes back if it wasn't read or changed in between."""
        with self.lib.tx() as db:
            if on:
                for book_id, read_at in (self.lib.setting("paused") or {}).items():
                    if ((self.lib.kindle(int(book_id)) or {}).get("read_at") or "") == read_at:
                        db.execute("UPDATE books SET status='paused' WHERE id=? AND status='reading'", (int(book_id),))
            else:
                self.lib.set_setting("paused", {str(r[0]): r[1] for r in db.execute(
                    "SELECT b.id, coalesce(k.read_at, '') FROM books b LEFT JOIN kindle k ON k.book=b.id WHERE b.status='paused'")})
                db.execute("UPDATE books SET status='reading' WHERE status='paused'")

    def synced(self, sync):
        for book_id, (before, place) in sync.moved.items():
            book = self.lib.book(book_id)
            if not before or book["status"] != "paused" or place["percent"] == before["percent"]:  # only opened, or a peek that didn't count
                continue
            done = (place["percent"] or 0) >= FINISHED
            self.lib.update(book_id, {"status": "read" if done else "reading"})
            sync.say(f"You finished {book['title']}, so it's now under Finished." if done else
                     f"You picked up {book['title']} again, so it's back under Reading.")
