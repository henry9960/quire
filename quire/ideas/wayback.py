"""The way back in: two pages for a book left alone for weeks, in its own words and from the part already read."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

from ..booktext import CJK, count_words
from ..util import QuireError
from . import Idea
from ._margin import heading, quoted, reached, small_book, where
from ._names import Cast, clip, sentences

DAYS = 14
AT_ONCE = 3   # small books from one sync, for someone with a dozen books begun


def today() -> datetime:
    return datetime.now(timezone.utc)


class WayBack(Idea):
    key = "wayback"
    label = "The way back in"
    what = "A two-page reminder on your Kindle for a book you left weeks ago: where you stopped, what you marked and who comes next. You can have them made by themselves."
    schema = """CREATE TABLE IF NOT EXISTS wayback(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE,
        percent REAL NOT NULL, read_at TEXT NOT NULL)"""  # the place each book's last pause was dealt with

    @property
    def days(self) -> int:
        return self.lib.setting("wayback_days") or DAYS

    @property
    def by_itself(self) -> bool:
        """Nothing goes onto somebody's Kindle unasked. Whoever chose the days before there was a choice wanted them."""
        chosen = self.lib.setting("wayback_auto")
        return self.lib.setting("wayback_days") is not None if chosen is None else chosen

    def routes(self):
        return [("GET", "/setup", lambda: {"days": self.days, "auto": self.by_itself}), ("PUT", "/setup", self.set_up), ("POST", "/<int:book_id>", self.asked)]

    def set_up(self):
        from flask import request
        asked = request.get_json(silent=True) or {}
        try:
            days = int(asked.get("days"))
        except (TypeError, ValueError):
            days = 0
        if not 1 <= days <= 365:
            raise QuireError("Choose between 1 and 365 days.")
        self.lib.set_setting("wayback_days", days)
        self.lib.set_setting("wayback_auto", asked.get("auto") is True)
        return {"days": days, "auto": self.by_itself}

    def asked(self, book_id: int):
        """The button in a book's details."""
        self.make(self.lib.book(book_id))
        return self.service.small.send_now() or {"waiting": True}

    def synced(self, sync):
        for small in self.service.small.of(self.key):
            place = self.lib.kindle(small.data["book"])
            if not place or self.lib.book(small.data["book"])["status"] == "read" or not self.still(small.data, place):
                self.service.small.remove(small.id)
        if not self.by_itself:
            return
        before = (today() - timedelta(days=self.days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        done, waiting = {r["book"]: dict(r) for r in self.lib.db.execute("SELECT * FROM wayback")}, []
        for book_id in {f.book for f in sync.files if f.book}:
            place = self.lib.kindle(book_id)
            if place and place["read_at"] and place["read_at"] < before and 0.5 < (place["percent"] or 0) < 97 and \
                    not (book_id in done and self.still(done[book_id], place)):
                waiting.append((place["read_at"], book_id))
        made = 0
        for _, book_id in sorted(waiting, reverse=True):
            book = self.lib.book(book_id)
            if made < AT_ONCE and book["status"] != "read":
                try:
                    small = self.make(book)
                    made += 1
                    sync.say(f"{small.title} is on the way to your Kindle.")
                    continue
                except QuireError:
                    pass   # its text can't be read, so there's nothing to quote
            self.note(book_id)

    @staticmethod
    def still(then: dict, now: dict) -> bool:
        """Whether the place is the same. Opening a book and closing it again isn't reading on."""
        return now["percent"] is not None and (then["read_at"] == now["read_at"] or abs(then["percent"] - now["percent"]) < .05)

    def note(self, book_id: int) -> None:
        place = self.lib.kindle(book_id)
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO wayback VALUES(?,?,?)", (book_id, place["percent"], place["read_at"]))

    def make(self, book: dict):
        place, here = self.lib.kindle(book["id"]), reached(self.service, book["id"])
        if here is None and place and place["percent"] is not None:
            raise QuireError("Quire can't tell exactly where you are in this book, so it made no reminder, in case that gave something away.")
        if here is None:
            raise QuireError("Quire doesn't know your place in this book yet. Open it on your Kindle, then plug the Kindle in.")
        text = self.service.text(book["id"])
        pages = [("Where you stopped", f"<h1>The way back into {escape(book['title'])}</h1><h2>Where you stopped</h2>"
                  + (last_passage(text, here) or "<p>You had only just begun.</p>") + "<p>Your page starts here.</p>")]
        second = self.marked(book["id"], here) + self.ahead(text, here)
        if second:
            pages.append(("Before you go on", second))
        small = small_book(self.service, self.key, book, "The way back into", pages,
                           {"book": book["id"], "percent": place["percent"], "read_at": place["read_at"]})
        self.note(book["id"])
        return small

    def marked(self, book_id: int, here) -> str:
        rows = [m for m in self.service.highlights(book_id) if m["text"] and m["passage"] is not None and m["passage"] <= here[0]
                and (m["note"] or count_words(m["text"]) > 3)]   # no single words
        rows = sorted(sorted(rows, key=lambda m: m["id"])[-4:], key=lambda m: m["at"])
        if not rows:
            return ""
        return "<h2>What you marked lately</h2>" + "".join(
            f"<blockquote>{escape(clip(' '.join(m['text'].split())))}</blockquote>"
            + (f'<p class="mine">Your note: {escape(clip(m["note"]))}</p>' if m["note"] else "") for m in rows)

    @staticmethod
    def ahead(text, here) -> str:
        """People they've met who are in what comes next, each with a sentence from before. Nothing else about what comes next."""
        cast = Cast(text)
        chapter = text.chapter(here[0])
        end = text.chapter_end(chapter) if chapter else 0
        following = text.chapter(end) if end < len(text.passages) else None
        if following:
            end = text.chapter_end(following)
        else:   # no chapters, or the last one
            words = text.words_before
            end = next((n for n in range(here[0], len(text.passages)) if words[n] > words[here[0]] + 6000), len(text.passages))
        people, times = cast.people(here), {}
        for m in cast.mentions[cast.before(here):cast.before((end, 0))]:
            if m.form in people:
                times[people[m.form]] = times.get(people[m.form], 0) + 1
        chosen = sorted(times, key=times.get, reverse=True)[:6]
        rows = []
        for person in sorted(chosen, key=lambda p: cast.met(p, here)[0].at):   # as they first came in, which gives nothing away
            for n, said in cast.introduced(person, here, 1):
                name = cast.named(tuple(f for f in person if cast.met((f,), here)))
                rows.append(f"<p><b>{escape(name)}</b></p>{quoted([(where(text, n), said)])}")
        return "<h2>People you’ve met who come up again soon</h2>" + "".join(rows) if rows else ""


def last_passage(text, here) -> str:
    """The last few paragraphs before a place, ending there to the letter."""
    out, left = [], 260
    for n in range(here[0], -1, -1):
        p = text.passages[n]
        said = p.text[:here[1]].rstrip() if n == here[0] else p.text
        if not said:
            continue
        size = count_words(said)
        if size > left:   # its last sentences only
            if out and left < 60:
                break
            letters = left * (2 if CJK.search(said) else 6)
            start = next((a for a, _ in sentences(said) if a >= len(said) - letters), None)
            if start is None:
                start = max(said.rfind(" ", 0, len(said) - letters), 0)
            said = "… " + said[start:].strip()
        out.append(f"<h3>{escape(said)}</h3>" if heading(p) else f"<p>{escape(said)}</p>")
        left -= size
        if left <= 0 or len(out) >= 8:
            break
    return "".join(reversed(out))
