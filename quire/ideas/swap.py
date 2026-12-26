"""Swap in a better copy: a new file for a book that keeps its details, its place and its highlights."""
from __future__ import annotations

import bisect
import json
import logging
import shutil
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from flask import request

from . import Idea, _copies
from ..booktext import BookText
from ..library import now
from ..sidecar import letters
from ..util import QuireError, sha256_file

log = logging.getLogger("quire")


def lost_and_found(marks: list[dict], copy: _copies.Copy) -> dict:
    """Which highlights are in the new copy word for word, and the nearest text for the others."""
    flat = copy.text._flat[0].casefold()
    odd = [m for m in marks if letters(m["text"]).casefold() not in flat]
    near = _nearest(odd[:200], copy)
    return {"total": len(marks), "found": len(marks) - len(odd), "close": sum(c for _, c in near),
            "odd": [{"text": m["text"], "note": m["note"], "near": n, "close": c} for m, (n, c) in zip(odd, near)]}


def _nearest(marks: list[dict], copy: _copies.Copy) -> list[tuple[str, bool]]:
    """(the text in the copy most like each highlight, whether only a few words differ)."""
    tokens, starts = copy.tokens
    mine, places = [_copies.words(m["text"]) for m in marks], [Counter() for _ in marks]
    wanted: dict[tuple, list[int]] = {}
    for n, t in enumerate(mine):
        for g in zip(t, t[1:], t[2:]):
            wanted.setdefault(g, []).append(n)
    if wanted:
        for i, g in enumerate(zip(tokens, tokens[1:], tokens[2:])):
            for n in wanted.get(g, ()):
                places[n][bisect.bisect_right(starts, i) - 1] += 1
    # Without three words in a row in common, the rarer words it shares have to do, near where it was in the old copy.
    how_many = Counter(tokens) if any(not p for p in places) else {}
    out, passages = [], copy.text.passages
    for n, m in enumerate(marks):
        at = m.get("percent")
        if not places[n]:
            rare = {w for w in mine[n] if 0 < how_many.get(w, 0) <= max(3, len(tokens) // 2000)}
            a, b = (copy.text.at(max(0, at - 8)), copy.text.at(at + 8) + 1) if at is not None else (0, len(passages))
            for i in range(a, b) if rare else ():
                if shared := rare & set(tokens[starts[i]:starts[i + 1]]):
                    places[n][i] = len(shared)
        if not places[n]:
            out.append(("", False))
            continue
        best = max(places[n], key=lambda i: (places[n][i], -abs(copy.text.percent(i) - at) if at is not None else -i))
        here = tokens[starts[max(0, best - 1)]:starts[min(len(passages), best + 2)]][:4000]
        same = sum(b.size for b in SequenceMatcher(None, mine[n], here, autojunk=False).get_matching_blocks())
        text = passages[best].text
        if len(text) > 320:  # the part of a long paragraph that is alike
            block = SequenceMatcher(None, m["text"], text, autojunk=False).find_longest_match()
            start = max(0, text.rfind(" ", 0, max(1, block.b - block.a)) + 1)
            text = ("\u2026" if start else "") + text[start:start + 320].rsplit(" ", 1)[0] + "\u2026"
        out.append((text, same >= .7 * len(mine[n]) > 0))
    return out


class Swap(Idea):
    key, group = "swap", "Looking after your books"
    label = "Swap in a better copy"
    what = "Gives a book a new file and keeps its details, place and highlights. You see first which highlights fit."
    off = "Off: a new copy comes in as a separate book, without your highlights."
    default = True
    schema = """CREATE TABLE IF NOT EXISTS swaps(id INTEGER PRIMARY KEY AUTOINCREMENT, book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE,
      data TEXT NOT NULL, made TEXT NOT NULL)"""

    def __init__(self, service):
        super().__init__(service)
        self.chosen = _copies.Chosen(service.uploads)
        self.checked: dict[str, dict] = {}  # what the person was shown, by token

    def routes(self):
        return [("POST", "/<int:book_id>/check", self.check), ("POST", "/<int:book_id>/do", self.do), ("POST", "/<int:book_id>/undo", self.undo)]

    def extra(self, books):
        ids = [b["id"] for b in books]
        rows = self.lib.db.execute(f"SELECT book, max(made) FROM swaps WHERE book IN ({','.join('?' * len(ids))}) GROUP BY book", ids)
        return {book: {"swapped": made} for book, made in rows}

    def _state(self, book_id):
        return sorted(tuple(r) for r in self.lib.db.execute("SELECT format, sha256 FROM files WHERE book=?", (book_id,)))

    def check(self, book_id):
        book = self.lib.book(book_id)
        if request.is_json:
            other = (request.get_json(silent=True) or {}).get("other")
            if type(other) is not int or other == book_id:
                raise QuireError("Choose another book from your library.")
            title, have = self.lib.book(other)["title"], self.lib.book(other)["formats"]
            fmt = next((f["format"] for f in have if not f["drm"] and f["format"] != "kfx"), None)
            if fmt is None:
                raise QuireError("That book is locked with DRM, so Quire can't look inside it.")
            path, token, name = self.lib.file(other, fmt), f"book-{other}", title
        else:
            other, (token, path, name) = None, self.chosen.take(request.files.get("file"))

        def work(job):
            try:
                digest = sha256_file(path)
                if any(d == digest for _, d in self._state(book_id)):
                    raise QuireError("That is the same file this book already has.")
                new, fmt = _copies.of_file(path, name, "The new copy")
                report, problem = None, ""
                try:
                    report = _copies.compare(_copies.of_book(self.service, book_id, "Your copy"), new)
                    report["a"] |= {"title": book["title"], "formats": [f["format"] for f in book["formats"]]}
                    report["b"] |= {"title": name, "formats": [fmt]}
                except QuireError as e:  # the old copy may be locked, which is a good reason to swap it
                    problem = f"Quire can't compare them, because it can't read your copy. {e}"
                marks = [m for m in self.service.highlights(book_id) if m["text"]]
                self.checked = dict(list(self.checked.items())[-3:])
                self.checked[token] = {"book": book_id, "digest": digest, "state": self._state(book_id), "other": other, "text": new.text, "fmt": fmt}
                job.results = [{"title": "", "ok": True, "message": "", "token": token, "report": report, "problem": problem,
                                "marks": lost_and_found(marks, new), "kindle": _copies.on_kindle(self.lib, book_id), "again": _copies.AGAIN,
                                "name": name,
                                "old": [f["format"].upper() for f in book["formats"]], "new": fmt.upper(), "other": other}]
            except BaseException:
                self.chosen.drop(token)
                raise
        return self.service.jobs.start("ideas", "swapcheck", "Checking the new copy", 1, work, lambda: self.chosen.drop(token))

    def do(self, book_id):
        asked = request.get_json(silent=True) or {}
        token = str(asked.get("token"))
        seen = self.checked.get(token)
        if not seen or seen["book"] != book_id:
            raise QuireError("That copy has been put away. Choose it again.")
        path = self.lib.file(seen["other"], seen["fmt"]) if seen["other"] else self.chosen.get(token)[0]
        if self._state(book_id) != seen["state"] or sha256_file(path) != seen["digest"]:
            raise QuireError("One of the two copies has changed since you looked. Check the new copy again.")
        position = self.lib.db.execute("SELECT spine, fraction FROM positions WHERE book=?", (book_id,)).fetchone()
        moved = self._position(book_id, seen["text"]) if position and seen["fmt"] != "pdf" else None
        data = {"position": list(position) if position else None, "moved": moved}
        for old in self.lib.book(book_id)["formats"]:
            if old["format"] in ("azw3", "azw", "mobi", "prc"):  # it may be the one on the Kindle, and is needed to read the place there
                try:
                    file, stamp = self.lib.file(book_id, old["format"]), next(d for f, d in seen["state"] if f == old["format"])[:12]
                    shutil.copyfile(file, self.service.kept / f"{book_id}-before.{stamp}.azw3")  # an earlier swap's may still be the one there
                    break
                except (OSError, QuireError):
                    log.info("no copy of the old Kindle file was kept", exc_info=True)
        row, problems = None, []

        def save(db, tokens):
            nonlocal row
            data["tokens"], data["added"] = tokens, _copies.digests(self.lib, book_id, {seen["fmt"]})
            if moved:
                db.execute("UPDATE positions SET spine=?, fraction=? WHERE book=?", (*moved, book_id))
            row = db.execute("INSERT INTO swaps(book,data,made) VALUES(?,?,?)", (book_id, json.dumps(data), now())).lastrowid
        with self.lib._write:
            if self._state(book_id) != seen["state"]:  # pressed twice
                raise QuireError("One of the two copies has changed since you looked. Check the new copy again.")
            _copies.put(self.lib, book_id, [(path, seen["fmt"], False, False)], {f for f, _ in seen["state"]}, save)
        if seen["other"] and asked.get("trash_other") is True:
            gone = self.lib.delete([seen["other"]])
            data["other"], problems = gone["tokens"], gone["errors"]
            with self.lib.tx() as db:
                db.execute("UPDATE swaps SET data=? WHERE id=?", (json.dumps(data), row))
        self.checked.pop(token, None)
        self.chosen.drop(token)
        self.service.study()
        return {"ok": True, "problems": problems}

    def _position(self, book_id: int, new: BookText) -> tuple[int, float] | None:
        """The place in Quire's own reader, found again in the new copy."""
        try:
            percent, old = self.lib.position(book_id)["percent"], self.service.text(book_id)
        except QuireError:
            return None
        return self._same_place(old, percent, new)

    @staticmethod
    def _same_place(old: BookText, percent: float, new: BookText) -> tuple[int, float] | None:
        if not old.passages or not new.passages:
            return None
        spot = new.find(old.passages[old.at(percent)].text[:200], percent)
        n = spot.start if spot else new.at(percent)
        part = [i for i, p in enumerate(new.passages) if p.part == new.passages[n].part]
        size = [len(new.passages[i].text) for i in part]
        return new.passages[n].part, sum(size[:part.index(n)]) / max(1, sum(size))

    def undo(self, book_id):
        self.lib.book(book_id)
        row = self.lib.db.execute("SELECT * FROM swaps WHERE book=? ORDER BY id DESC", (book_id,)).fetchone()
        if row is None:
            raise QuireError("There is no earlier copy to bring back.")
        data = json.loads(row["data"])
        place = self.lib.db.execute("SELECT spine, fraction FROM positions WHERE book=?", (book_id,)).fetchone()
        read_on = place and list(place) != list(data.get("moved") or data["position"] or ())  # in the copy that goes away now
        try:
            text = self.service.text(book_id) if read_on else None
        except QuireError:
            text = None

        def save(db, _):
            if data["position"] and not read_on:
                db.execute("UPDATE positions SET spine=?, fraction=? WHERE book=?", (*data["position"], book_id))
            db.execute("DELETE FROM swaps WHERE id=?", (row["id"],))
        _copies.put_back(self.lib, book_id, data["tokens"], data["added"], save)
        if text:
            try:
                place = self._same_place(text, self.lib.position(book_id)["percent"], self.service.text(book_id))
            except QuireError:
                place = None
            if place:
                with self.lib.tx() as db:
                    db.execute("UPDATE positions SET spine=?, fraction=? WHERE book=?", (*place, book_id))
        problems = self.lib.restore(data["other"])["errors"] if data.get("other") else []
        self.service.study()
        return {"ok": True, "problems": problems}
