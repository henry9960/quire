"""Favourite scenes: a book's highlights in their full paragraphs, as a small book to keep."""
from __future__ import annotations

import tempfile
from html import escape
from pathlib import Path

from flask import request

from .. import build
from ..booktext import count_words
from ..meta import Meta
from ..sidecar import letters
from ..util import QuireError
from . import Idea
from ._margin import marked_at, reached
from ._pages import HEADINGS, ORNAMENT

SHORT = 60   # words; a scene with fewer gets the paragraph before and after
ASIDE = 150  # words; a neighbour longer than this would drown the highlight


class Scenes(Idea):
    key, group = "scenes", "While you read"
    label = "Favourite scenes"
    what = ("Make a small book of the passages you highlighted, in their full paragraphs and with your notes. The button is on a book’s highlights "
            "page.")
    off = "Off: highlights are only listed as you marked them."
    default = True

    def routes(self):
        return [("GET", "/<int:book_id>", self.view), ("POST", "/<int:book_id>/send", self.send), ("POST", "/<int:book_id>/epub", self.epub)]

    def scenes(self, book_id: int) -> list[dict]:
        """[{id, chapter, words, paras}]. A paragraph has runs, which are (text, whether it was highlighted), and the notes that go under it."""
        book, marks = self.lib.book(book_id), self.service.highlights(book_id)
        text = self.service.text(book_id) if any(m["passage"] is not None for m in marks) else None
        # Nothing from past the page the person has reached, until the book is finished.
        over = book["status"] == "read"
        here = None if over or text is None else reached(self.service, book_id)
        found: list[dict] = []
        for m in marks:
            if "clipping limit" in m["text"]:  # what the Kindle writes in place of the words, once a book's allowance is used up
                continue
            spot = None
            if m["passage"] is not None:
                spot = text.find(m["text"], m["percent"]) if over else marked_at(text, m["text"], m["percent"], here)
            if spot is None:  # the words aren't in this copy of the book, or it's a note without a highlight
                found.append({"id": m["id"], "a": None, "chapter": "", "paras": [
                    {"runs": [[m["text"], True]] if m["text"] else [], "notes": [m["note"]] if m["note"] else []}]})
                continue
            a, b, start, spans = spot.start, spot.end, spot.offset, {}
            left = len(letters(m["text"]))
            for i in range(a, b + 1):
                size = len(letters(text.passages[i].text))
                spans[i] = [(start, min(size, start + left))]
                left, start = left - (spans[i][0][1] - start), 0
            chapter = text.chapter(a)
            first, last = (text.chapter(a).start if chapter else 0), (text.chapter_end(chapter) if chapter else len(text.passages))
            plain = lambda i: (text.passages[i].kind not in HEADINGS and not ORNAMENT.fullmatch(text.passages[i].text)  # noqa: E731
                               and count_words(text.passages[i].text) <= ASIDE)
            if text.words_before[b + 1] - text.words_before[a] < SHORT:
                a -= a > first and plain(a - 1)
                b += b + 1 < last and (over or here is not None and b + 1 <= here[0]) and plain(b + 1)
            found.append({"id": m["id"], "a": a, "b": b, "spans": spans, "notes": {spot.end: [m["note"]]} if m["note"] else {},
                          "chapter": chapter.title if chapter else ""})
        in_order = sorted((s for s in found if s["a"] is not None), key=lambda s: (s["a"], s["b"]))
        joined: list[dict] = []
        for s in in_order:  # highlights that share a paragraph, or stand in neighbouring ones, are one scene
            last = joined[-1] if joined else None
            if last and s["a"] <= last["b"] + 1 and s["chapter"] == last["chapter"]:
                last["b"], last["id"] = max(last["b"], s["b"]), min(last["id"], s["id"])
                for i, more in s["spans"].items():
                    last["spans"].setdefault(i, []).extend(more)
                for i, more in s["notes"].items():
                    last["notes"].setdefault(i, []).extend(n for n in more if n not in last["notes"].get(i, []))
            else:
                joined.append(s)
        out = []
        for s in joined + [s for s in found if s["a"] is None]:
            placed = s["a"] is not None
            shown = [text.passages[i].text for i in range(s["a"], s["b"] + 1)] if placed else []
            paras = [{"runs": [["* * *", False]] if ORNAMENT.fullmatch(t) else self._runs(t, s["spans"].get(i, [])), "notes": s["notes"].get(i, [])}
                     for i, t in enumerate(shown, s["a"] or 0)] if placed else s["paras"]
            out.append({"id": s["id"], "chapter": s["chapter"], "placed": placed, "paras": paras,
                        "words": sum(count_words(" ".join(["".join(t for t, _ in p["runs"]), *p["notes"]])) for p in paras)})
        return out

    @staticmethod
    def _runs(text: str, spans: list[tuple[int, int]]) -> list[list]:
        """The paragraph in pieces, each with whether it was highlighted. Spans count letters, as the search does."""
        out, n, on = [], 0, False
        for c in text:
            if c.isalnum():
                on = any(a <= n < b for a, b in spans)
                n += 1
            elif on and not any(a < n < b for a, b in spans):  # a highlight ends with its last letter, and the marks right after it
                on = c in ".,!?;:\u2026’”\"')"
            if out and out[-1][1] == on:
                out[-1][0] += c
            else:
                out.append([c, on])
        return out

    # -- the page -------------------------------------------------------------------------
    def view(self, book_id):
        found = self.scenes(book_id)
        try:
            whole = self.service.text(book_id).words
        except QuireError:
            whole = 0
        return {"scenes": found, "whole": whole, "title": self._title(self.lib.book(book_id))}

    @staticmethod
    def _title(book: dict) -> str:
        return f"{book['title'][:100].strip()}: your scenes"  # room for the end, which tells it from the book itself

    def _chosen(self, book_id: int) -> tuple[dict, list[dict]]:
        wanted = (request.get_json(silent=True) or {}).get("ids")
        found = self.scenes(book_id)
        if isinstance(wanted, list):
            found = [s for s in found if s["id"] in wanted]
        if not found:
            raise QuireError("Tick at least one scene.")
        return self.lib.book(book_id), found

    @staticmethod
    def pages(book: dict, found: list[dict]) -> list[tuple[str, str]]:
        """A page for each chapter that has scenes in it."""
        groups: list[tuple[str, list[dict]]] = []
        for s in found:
            name = s["chapter"] if s["placed"] else "Without a place"
            if not groups or groups[-1][0] != name:
                groups.append((name, []))
            groups[-1][1].append(s)
        words = sum(s["words"] for s in found)
        n = len(found)
        by = f" by {escape(', '.join(book['authors']))}" if book["authors"] else ""
        out = [("", f"<h1>{escape(book['title'])}: your scenes</h1><p class='first'>{n} {'scene' if n == 1 else 'scenes'} you marked in "
                    f"{escape(book['title'])}{by}. "
                    f"About {words:,} words. What you highlighted is in bold.</p>")]
        for name, scenes in groups:
            html = f"<h2>{escape(name)}</h2>" if name else ""
            for k, s in enumerate(scenes):
                html += "<hr/>" if k else ""  # the book's own breaks are stars
                for i, p in enumerate(s["paras"]):
                    kind = " class='break'" if p["runs"] == [["* * *", False]] else "" if i else " class='first'"
                    if p["runs"]:
                        html += f"<p{kind}>" + "".join(f"<b>{escape(t)}</b>" if on else escape(t) for t, on in p["runs"]) + "</p>"
                    html += "".join(f"<blockquote><p class='first'><i>You wrote:</i> {escape(note)}</p></blockquote>" for note in p["notes"])
            out.append((name or "Scenes", html))
        return out

    def send(self, book_id):
        book, found = self._chosen(book_id)
        self.service.small.make(self.key, str(book_id), self._title(book), self.pages(book, found), language=book["language"] or "en")
        return self.service.small.send_now() or {"waiting": True}

    def epub(self, book_id):
        """Put it in the library, as a book by the same author."""
        book, found = self._chosen(book_id)
        if book["authors"] and self.lib.match_book(self._title(book), book["authors"])[0]:
            raise QuireError("Your scenes from this book are already in the library. Delete that book first to add them again.")
        with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
            made = build.EpubBuilder(Meta(title=self._title(book), authors=book["authors"], language=book["language"] or "en"))
            for n, (name, html) in enumerate(self.pages(book, found)):
                made.add_page(f"p{n}.xhtml", f"<html><body>{html}</body></html>".encode(), name)
                if name:
                    made.toc.append((0, name, f"p{n}.xhtml"))
            path = Path(tmp) / "scenes.epub"
            made.save(path)
            result = self.lib.add_file(path)
        self.service.study()
        return result

    def answered(self, small, answers, sync):
        sync.say(f"What you highlighted in {small.title} isn’t added to your highlights. Mark it in the book itself to keep it.")
