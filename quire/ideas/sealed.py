"""Sealed notes: an assistant reads ahead and leaves notes that open once the reader has passed their last clue.

What an assistant sends is only ever text. The page never gets a sealed note's words, only how many there are.
"""
from __future__ import annotations

import re
import sys
from html import escape
from pathlib import Path

from flask import request

from ..library import FINISHED, now
from ..sidecar import letters
from ..util import QuireError
from . import Idea

STRETCH = 24_000   # letters handed over in one reading
LONGEST = 600
MOST = 200         # notes for one book
PAGE = 250         # words on a Kindle page, roughly
ROUGH = 2          # how far out a place can be, in percent, when its words aren't known
LINK = re.compile(r"\w://|\bwww\.|\b(?:mailto|javascript):", re.I)
QUOTED = re.compile(r"[\u201c\"]([^\u201c\u201d\"]{12,})[\u201d\"]")


class Sealed(Idea):
    key, group = "sealed", "Not ready yet"
    label = "Sealed notes"
    what = "Claude reads ahead in the books you choose and leaves notes that open once you\u2019ve passed their last clue."
    switch, ready = True, False
    off = "Off: no assistant can read your books\u2019 text, and sealed notes stay shut."
    unproven = "Not yet tried on a real Kindle."
    schema = ("CREATE TABLE IF NOT EXISTS sealed_books(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE);"
              "CREATE TABLE IF NOT EXISTS sealed(id INTEGER PRIMARY KEY AUTOINCREMENT, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, "
              "after INTEGER NOT NULL, after_words TEXT NOT NULL, about INTEGER NOT NULL, sentence TEXT NOT NULL, text TEXT NOT NULL, "
              "percent REAL NOT NULL, made TEXT NOT NULL, opened TEXT NOT NULL DEFAULT '')")

    def routes(self):
        return [("GET", "/connect", self.connect), ("GET", "/<int:book>", self.view), ("PUT", "/<int:book>", self.allow), ("DELETE", "/<int:book>/notes", self.clear),
                ("GET", "/<int:book>/text", self.read, True), ("POST", "/<int:book>/notes", self.leave, True)]

    def _rows(self, book: int, opened: bool) -> list[dict]:
        return [dict(r) for r in self.lib.db.execute(f"SELECT * FROM sealed WHERE book=? AND opened{'<>' if opened else '='}'' ORDER BY about, id", (book,))]

    def allowed(self, book: int) -> bool:
        return bool(self.lib.db.execute("SELECT 1 FROM sealed_books WHERE book=?", (book,)).fetchone())

    # -- for the person ---------------------------------------------------------------
    def connect(self):
        """The line that adds this copy of Quire to Claude Code. It works in PowerShell and cmd."""
        python = Path(sys.executable).with_name("python.exe")  # the window runs on pythonw.exe, which can't talk back
        own = "" if self.lib.root == Path.home() / "Quire Library" else f' --library "{self.lib.root}"'
        return {"command": f'claude mcp add quire --scope user -- "{python}" "{Path(__file__).parents[2] / "quire_mcp.py"}"{own}'}

    def view(self, book):
        self.lib.book(book)
        out = {"allowed": self.allowed(book), "sealed": 0, "pages": None,
               "opened": [{k: r[k] for k in ("id", "sentence", "text", "opened")} for r in self._rows(book, True)]}
        rows = self._rows(book, False)
        if rows:
            out["sealed"] = len(rows)
            try:
                text, here = self.service.text(book), self.service.here(book) or 0
                words = text.words_before
                out["pages"] = max(0, round((min(words[self._after(r, text) + 1] for r in rows) - words[here]) / PAGE))
            except QuireError:
                pass  # its file is gone or locked, so they stay shut
        return out

    def allow(self, book):
        self.lib.book(book)
        on = (request.get_json(silent=True) or {}).get("on") is True
        if on:
            self.service.text(book)  # says why when it can't be read
        with self.lib.tx() as db:
            db.execute("INSERT OR IGNORE INTO sealed_books VALUES(?)" if on else "DELETE FROM sealed_books WHERE book=?", (book,))
        return self.view(book)

    def clear(self, book):
        with self.lib.tx() as db:
            db.execute("DELETE FROM sealed WHERE book=? AND opened=''", (book,))
        return self.view(book)

    # -- for the assistant ----------------------------------------------------------------
    def _open_book(self, book: int):
        self.lib.book(book)
        if not self.allowed(book):  # without the title, which could be made to read like part of this answer
            raise QuireError("The person hasn't let an assistant read that book. "
                             "They can, in the book's details in Quire: \u201cLet Claude read ahead\u201d.")
        return self.service.text(book)

    def read(self, book):
        text = self._open_book(book)
        start = request.args.get("start", 0, int)
        if not 0 <= start < max(1, len(text.passages)):
            raise QuireError(f"This book's passages go from 0 to {len(text.passages) - 1}.")
        names, out, size = {c.start: c.title for c in text.chapters}, [], 0
        for n in range(start, len(text.passages)):
            shown = text.passages[n].text[:STRETCH]
            if out and size + len(shown) > STRETCH:
                break
            size += len(shown)
            more = {"cut_short": True} if shown != text.passages[n].text else {}
            out.append({"n": n, "text": shown} | ({"chapter": names[n]} if n in names else {}) | more)
        after = start + len(out)
        return {"passages": out, "next_start": after if after < len(text.passages) else None, "last_passage": len(text.passages) - 1,
                "reader_is_at": self.service.here(book) or 0,
                "notes_left": [{"about": r["about"], "opens_after": r["after"]} for r in self._rows(book, False)]}

    def leave(self, book):
        text, d = self._open_book(book), request.get_json(silent=True) or {}
        after, about, clues = d.get("opens_after"), d.get("about"), d.get("clues") or []
        note = "\n".join(filter(None, (" ".join(line.split()) for line in str(d.get("text") or "").splitlines())))
        note = "".join(c for c in note if c == "\n" or c.isprintable())
        last = len(text.passages) - 1
        if not isinstance(clues, list) or not all(type(n) is int and 0 <= n <= last for n in (after, about, *clues)):
            raise QuireError(f"opens_after, about and clues are passage numbers, from 0 to {last}.")
        if not note or len(note) > LONGEST:
            raise QuireError(f"A note needs some text, up to {LONGEST} characters.")
        if LINK.search(note):
            raise QuireError("A note can't hold links.")
        latest = max([about, *clues])
        if after < latest:
            raise QuireError(f"This note uses passage {latest}, so it can't open before that. Set opens_after to {latest} or later.")
        for words in QUOTED.findall(note):
            spot = text.find(words)
            there = letters("".join(p.text for p in text.passages[spot.start:spot.end + 1])) if spot else ""
            if spot and spot.end > after and letters(words).casefold() in there.casefold():
                raise QuireError(f"This note quotes passage {spot.end}, so it can't open before that. Set opens_after to {spot.end} or later.")
        with self.lib.tx() as db:
            if db.execute("SELECT 1 FROM sealed WHERE book=? AND about=? AND text=?", (book, about, note)).fetchone():
                raise QuireError("That note is there already.")
            if db.execute("SELECT count(*) FROM sealed WHERE book=?", (book,)).fetchone()[0] >= MOST:
                raise QuireError(f"This book has {MOST} notes, which is the most it can have.")
            db.execute("INSERT INTO sealed(book,after,after_words,about,sentence,text,percent,made) VALUES(?,?,?,?,?,?,?,?)",
                       (book, after, letters(text.passages[after].text)[:60], about, _cut(text.passages[about].text), note, text.percent(after), now()))
        return {"left": True, "sealed_notes": len(self._rows(book, False))}

    # -- opening them ------------------------------------------------------------------------
    @staticmethod
    def _after(row: dict, text) -> int:
        """The note's last clue in the book as it is now. Its file may have been changed since the note was left."""
        n = row["after"]
        if n < len(text.passages) and letters(text.passages[n].text)[:60] == row["after_words"]:
            return n
        spot = text.find_letters(row["after_words"], row["percent"])
        return spot.start if spot else min(len(text.passages) - 1, text.at(min(100, row["percent"] + ROUGH)) + 1)

    def _due(self, b: dict, text, here: int) -> list[dict]:
        """The notes whose last clue has been read."""
        percent, rows = self.lib.kindle(b["id"])["percent"], self._rows(b["id"], False)
        # Quire calls a book read a few pages before its end. Only the person's own word for it opens everything.
        ended = [r for r in self.lib.reads(b["id"]) if (r["percent"] or 0) >= FINISHED]
        if b["status"] == "read" and not ended:
            return rows
        if percent < FINISHED and not text.find_letters(self.lib.kindle_words(b["id"])):
            here = text.at(max(0, percent - ROUGH))
        words, last = text.words_before, len(text.passages) - 1
        # At the end there may be no page left to turn to, so what is on this one counts as read.
        shown = lambda n: percent >= FINISHED and (words[n + 1] - words[here] <= PAGE or n == here == last)  # noqa: E731
        return [r for r in rows if (n := self._after(r, text)) < here or shown(n)]

    def synced(self, sync):
        for (book,) in self.lib.db.execute("SELECT DISTINCT book FROM sealed WHERE opened=''").fetchall():
            try:
                here = self.service.here(book)
                if here is None:
                    continue
                text, b = self.service.text(book), self.lib.book(book)
            except QuireError:
                continue
            due = self._due(b, text, here)
            if not due:
                continue
            stamp = now()
            with self.lib.tx() as db:
                db.executemany("UPDATE sealed SET opened=? WHERE id=?", [(stamp, r["id"]) for r in due])
            new = f"{len(due)} sealed note{'s' if len(due) > 1 else ''} about {b['title']} opened"
            try:
                sync.say(f"{new}. Look for \u201c{self._write(b, stamp).title}\u201d on your Kindle.")
            except QuireError:
                sync.say(f"{new}. Read {'them' if len(due) > 1 else 'it'} in the book's details.")

    def _write(self, b: dict, stamp: str):
        """The small book of every note that has opened, the new ones first."""
        rows = self._rows(b["id"], True)
        fresh, old = [r for r in rows if r["opened"] == stamp], [r for r in rows if r["opened"] != stamp]
        page = lambda heading, notes: (heading, f"<h1>{heading}</h1>" + "".join(  # noqa: E731
            f"<blockquote>{escape(r['sentence'])}</blockquote>" + "".join(f"<p>{escape(line)}</p>" for line in r["text"].split("\n")) for r in notes))
        pages = [page("Just opened" if old else "Notes", fresh)] + ([page("Opened before", old)] if old else [])
        css = "blockquote { margin: 1.6em 1em .4em; font-style: italic }"
        make = lambda title: self.service.small.make("sealed", str(b["id"]), title, pages, css=css)  # noqa: E731
        try:
            return make(f"Notes on {b['title']}")
        except QuireError:  # two books of the same name
            return make(f"Notes on {b['title'][:80]} ({b['authors'][0] if b['authors'] else b['id']})")


def _cut(text: str, most: int = 280) -> str:
    return text if len(text) <= most else text[:most].rsplit(" ", 1)[0] + "\u2026"
