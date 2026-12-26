"""Teach it once: a correction to one book, offered to the others that need it."""
from __future__ import annotations

import itertools
import threading

from flask import request

from ..util import QuireError, match_key
from . import Idea

NOBODY = {"", "unknown", "unknown author", "various", "anonymous"}  # many different people, so not one mistake
FIELDS = ("authors", "series", "publisher", "tags")


class Teach(Idea):
    key, group = "teach", "Looking after your books"
    label = "Teach it once"
    what = "When you correct an author, series, publisher or tag, Quire offers to do the same to your other books."
    off = "Off: a correction changes only the book you edited."
    default = True

    def __init__(self, service):
        super().__init__(service)
        self._undo: dict[int, dict] = {}
        self._numbers = itertools.count(1)
        self._lock, self._busy = threading.Lock(), False

    def routes(self):
        return [("POST", "/offer", self.offer), ("POST", "/apply", self.apply), ("POST", "/undo/<int:n>", self.undo),
                ("GET", "/rules", self.rules), ("DELETE", "/rules/<int:n>", self.forget)]

    def turned(self, on):
        if on and self._saved()["rules"]:  # books added while it was off were left as they are
            with self.lib.tx():
                self.lib.set_setting("teach", {**self._saved(), "upto": self._newest()})

    # -- what was corrected -----------------------------------------------------------------
    def offer(self):
        """What the last edit corrected, and which other books still have it wrong."""
        d = _body()
        book, before = self.lib.book(d.get("book") if type(d.get("book")) is int else 0), d.get("before")
        if not isinstance(before, dict):
            raise QuireError("The request wasn't understood.")
        out = []
        for lesson in _lessons(before, book):
            others = [i for i in self._holding(lesson) if i != book["id"]]
            if others:
                out.append({**lesson, "books": [{"id": b["id"], "title": b["title"], "authors": b["authors"]} for b in self.lib.rows(others)]})
        return {"lessons": out}

    def _holding(self, lesson: dict) -> list[int]:
        """The books that have the old value, by title."""
        field, old = lesson["field"], lesson["old"]
        table = {"authors": "authors", "tags": "tags"}.get(field)
        where = f"id IN (SELECT book FROM {table} WHERE name=? COLLATE NOCASE)" if table else f"{field}=? COLLATE NOCASE"
        found = [r[0] for r in self.lib.db.execute(f"SELECT id FROM books WHERE {where} ORDER BY title_sort COLLATE NOCASE", (old,))]
        return [b["id"] for b in map(self.lib.book, found) if _changed(b, lesson) is not None]

    # -- changing the others ------------------------------------------------------------------
    def apply(self):
        d = _body()
        lesson, ids = _lesson(d), d.get("ids")
        if not isinstance(ids, list) or not all(type(i) is int for i in ids):
            raise QuireError("Select at least one book first.")
        remember = d.get("remember") is True
        if not ids and not remember:
            raise QuireError("Select at least one book first.")
        was, errors = {}, []
        for i in dict.fromkeys(ids):
            try:
                if (change := self._teach(i, lesson)) is not None:
                    was[i] = change
            except QuireError as e:
                errors.append(str(e))
        rule = self._remember(lesson) if remember else None
        n = next(self._numbers)
        self._undo[n] = {"lesson": lesson, "was": was, "rule": rule}
        for old in sorted(self._undo)[:-20]:
            del self._undo[old]
        return {"changed": len(was), "errors": errors, "undo": n}

    def _teach(self, book_id: int, lesson: dict) -> dict | None:
        """Correct one book. Returns how it was, or None when it doesn't have the old value any more."""
        with self.lib.tx():
            book, field = self.lib.book(book_id), lesson["field"]
            value = _changed(book, lesson)
            if value is None:
                return None
            self.lib.update(book_id, {field: value})
            was = {field: book[field]} | ({"author_sort": book["author_sort"]} if field == "authors" else {})
            return {"was": was, "now": self.lib.book(book_id)[field]}

    def undo(self, n):
        done = self._undo.pop(n, None)
        if done is None:
            raise QuireError("That can't be undone any more.")
        field, count = done["lesson"]["field"], 0
        for i, change in done["was"].items():
            try:
                if self.lib.book(i)[field] == change["now"]:  # not edited again since
                    self.lib.update(i, change["was"])
                    count += 1
            except QuireError:
                continue  # deleted meanwhile
        if done["rule"]:
            self.forget(done["rule"])
        return {"changed": count}

    # -- rules for books added later ------------------------------------------------------------
    def _saved(self) -> dict:
        return self.lib.setting("teach") or {"rules": [], "upto": 0, "next": 1}

    def _newest(self) -> int:
        return self.lib.db.execute("SELECT coalesce(max(id), 0) FROM books").fetchone()[0]

    def _remember(self, lesson: dict) -> int | None:
        """The number of a new rule, or None when there is one like it."""
        self._new_books()
        with self.lib.tx():
            s = self._saved()
            if any({k: r[k] for k in lesson} == lesson for r in s["rules"]):
                return None
            # A rule that turned this one's answer back would undo it for every new book.
            clash = lambda r: r["field"] == lesson["field"] and (  # noqa: E731
                r["old"].casefold() == lesson["old"].casefold() or (lesson["old"] in r["new"] and r["old"] in lesson["new"]))
            rules = [r for r in s["rules"] if not clash(r)]
            self.lib.set_setting("teach", {"rules": [*rules, {"n": s["next"], **lesson}], "upto": self._newest(), "next": s["next"] + 1})
            return s["next"]

    def rules(self):
        return {"rules": self._saved()["rules"]}

    def forget(self, n):
        with self.lib.tx():
            s = self._saved()
            self.lib.set_setting("teach", {**s, "rules": [r for r in s["rules"] if r["n"] != n]})
        return self.rules()

    def extra(self, books):
        """The covers are drawn again after books are added, which is the moment to look at the new ones."""
        s = self._saved()
        if s["rules"] and self._newest() > s["upto"]:
            with self._lock:
                if self._busy:
                    return {}
                self._busy = True

            def work(job):
                try:
                    if self._new_books():
                        self.service.filled += 1  # the window redraws
                finally:
                    self._busy = False

            def unused():
                self._busy = False
            self.service.jobs.start("library", "teach", "Correcting the details of new books", 1, work, unused)
        return {}

    def _new_books(self) -> int:
        """Apply the rules to books added since the last time, once each. How many changed."""
        s, newest, changed = self._saved(), self._newest(), set()
        if not s["rules"] or newest <= s["upto"]:
            return 0
        for (i,) in self.lib.db.execute("SELECT id FROM books WHERE id>? AND id<=? ORDER BY id", (s["upto"], newest)).fetchall():
            for rule in s["rules"]:
                try:
                    if self._teach(i, rule) is not None:
                        changed.add(i)
                except QuireError:
                    continue
        with self.lib.tx():
            self.lib.set_setting("teach", {**self._saved(), "upto": newest})
        return len(changed)


def _body() -> dict:
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise QuireError("The request wasn't understood.")
    return d


def _lesson(d: dict) -> dict:
    field, old, new = d.get("field"), d.get("old"), d.get("new")
    if field not in FIELDS or not isinstance(old, str) or not old or not isinstance(new, list) or not all(isinstance(x, str) and x for x in new) \
            or (not new and field != "tags") or (len(new) > 1 and field in ("series", "publisher")):
        raise QuireError("The request wasn't understood.")
    return {"field": field, "old": old, "new": new}


def _lessons(before: dict, after: dict) -> list[dict]:
    """What an edit says about other books: [{field, old, new}], where new is a list, empty when a tag was taken off."""
    out = []
    for field in ("series", "publisher"):
        old, new = before.get(field), after[field]
        if isinstance(old, str) and old.casefold() not in NOBODY and new and new != old:
            out.append({"field": field, "old": old, "new": [new]})
    for field in ("authors", "tags"):
        was = [x for x in before.get(field) or [] if isinstance(x, str)] if isinstance(before.get(field), list) else []
        gone, came = [x for x in was if x not in after[field]], [x for x in after[field] if x not in was]
        if field == "authors" and len(gone) == 1 and came:  # one name put right, or two people who were written as one
            pairs = [(gone[0], came)]
        elif len(gone) == len(came) and (field == "authors" or len(gone) == 1):
            pairs = [(a, [b]) for a, b in zip(gone, came)]
            if len(pairs) > 1 and not all(set(match_key(a).split()) & set(match_key(b[0]).split()) for a, b in pairs):
                pairs = []  # they may have changed places as well
        elif field == "tags" and not came:
            pairs = [(a, []) for a in gone]
        else:
            pairs = []  # no telling which became which
        out += [{"field": field, "old": a, "new": b} for a, b in pairs if a.casefold() not in NOBODY]
    return out


def _changed(book: dict, lesson: dict):
    """The field's corrected value for this book, or None when there's nothing to correct."""
    field, old, new = lesson["field"], lesson["old"], lesson["new"]
    if field in ("series", "publisher"):
        return new[0] if book[field].casefold() == old.casefold() and book[field] != new[0] else None
    out: list[str] = []
    for x in book[field]:
        out += new if x.casefold() == old.casefold() and x not in new else [x]
    seen: set[str] = set()
    out = [x for x in out if not (x.casefold() in seen or seen.add(x.casefold()))]
    return out if out != book[field] else None
