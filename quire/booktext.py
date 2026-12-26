"""A book as plain passages: one per paragraph or heading, in reading order, with the chapters they fall in."""
from __future__ import annotations

import bisect
import json
import re
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .epub import Epub, parse_html
from .sidecar import letters
from .util import QuireError, local
from .xhtml import clean

BLOCKS = {"p", "div", "h1", "h2", "h3", "h4", "h5", "h6", "li", "ul", "ol", "dl", "dt", "dd", "blockquote", "pre", "table", "tr", "td", "th",
          "section", "article", "aside", "header", "footer", "nav", "main", "figure", "figcaption", "body", "hr", "center", "address", "caption",
          "thead", "tbody", "tfoot", "details", "summary"}
SKIPPED = {"script", "style", "head", "template", "rt", "rp", "svg", "math"}
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]")
WORD = re.compile(r"[^\W_]+(?:['’\-][^\W_]+)*")


def count_words(text: str) -> int:
    dense = len(CJK.findall(text))  # written without spaces: about 1.7 characters to a word
    return len(WORD.findall(CJK.sub(" ", text) if dense else text)) + round(dense / 1.7)


def blocks(root) -> list[tuple]:
    """[(element, text, [ids that point at or into it])] for every stretch of text in a page, in order.

    The same page always gives the same list, so a passage's `at` finds its element again in a fresh copy of the page.
    """
    out: list[tuple] = []
    text: list[str] = []
    ids: list[str] = []

    def flush(el):
        shown = re.sub(r"\s+", " ", "".join(text)).strip()
        if shown:
            out.append((el, shown, ids[:]))
            ids.clear()  # ids before an empty stretch belong to what follows
        text.clear()

    def walk(el, holder, depth):
        name = local(el).lower()
        if name in SKIPPED or depth > 200:
            return
        block = name in BLOCKS
        if block:
            flush(holder)
            holder = el
        if name == "br":
            text.append("\n")
        if el.get("id"):
            ids.append(el.get("id"))
        text.append(el.text or "")
        for child in el:
            if isinstance(child.tag, str):
                walk(child, holder, depth + 1)
            text.append(child.tail or "")
        if block:
            flush(holder)
    body = next((e for e in root.iter() if local(e) == "body"), root)
    walk(body, body, 0)
    return out


@dataclass
class Passage:
    part: int    # which file of the book, in reading order
    at: int      # which stretch of text in that file, as blocks() counts them
    text: str
    kind: str    # the element it is in: p, h1, li


@dataclass
class Chapter:
    title: str
    start: int   # its first passage
    depth: int = 0


@dataclass
class Spot:
    """Where some words are: from passage `start` to `end`, `offset` letters into the first."""
    start: int
    end: int
    offset: int


@dataclass
class BookText:
    passages: list[Passage]
    chapters: list[Chapter] = field(default_factory=list)
    parts: list[str] = field(default_factory=list)  # each file's path inside the EPUB; empty for a PDF

    @cached_property
    def _flat(self) -> tuple[str, list[int]]:
        """Every letter of the book in one string, and where each passage starts in it."""
        starts, n, out = [], 0, []
        for p in self.passages:
            starts.append(n)
            out.append(letters(p.text))
            n += len(out[-1])
        return "".join(out), starts

    @cached_property
    def words(self) -> int:
        return sum(count_words(p.text) for p in self.passages)

    @cached_property
    def words_before(self) -> list[int]:
        """How many words come before each passage, with the total at the end."""
        out = [0]
        for p in self.passages:
            out.append(out[-1] + count_words(p.text))
        return out

    def percent(self, n: int) -> float:
        """How far into the book passage n starts."""
        flat, starts = self._flat
        return round(100 * starts[n] / len(flat), 2) if flat and n < len(starts) else 100.0

    def at(self, percent: float) -> int:
        """The passage this far into the book."""
        flat, starts = self._flat
        return max(0, bisect.bisect_right(starts, percent / 100 * len(flat)) - 1) if starts else 0

    def at_location(self, location: float) -> float:
        """Roughly how far into the book a Kindle location is. There is one for every 150 bytes, and a paragraph's tags take about 25."""
        return min(100.0, 100 * max(0, (location - .5) * 150) / max(1, sum(len(p.text.encode()) + 25 for p in self.passages)))

    def chapter(self, n: int) -> Chapter | None:
        """The chapter passage n is in."""
        i = bisect.bisect_right([c.start for c in self.chapters], n) - 1
        return self.chapters[i] if i >= 0 else None

    def chapter_end(self, chapter: Chapter) -> int:
        """The passage after this chapter's last one."""
        return next((c.start for c in self.chapters if c.start > chapter.start), len(self.passages))

    def find(self, text: str, near: float | None = None) -> Spot | None:
        """Where these words are, ignoring spacing and punctuation. `near` (a percentage) decides between several places."""
        flat, starts = self._flat
        want = letters(text)
        if len(want) < 4 or not flat:
            return None
        for hay, needle in ((flat, want), (flat.casefold(), want.casefold())):
            if len(hay) != len(flat):
                continue
            for size in dict.fromkeys((len(needle), *(s for s in (60, 30) if s < len(needle)))):
                found, at = [], hay.find(needle[:size])
                while at >= 0 and len(found) < 500:
                    found.append(at)
                    at = hay.find(needle[:size], at + 1)
                if found:
                    at = found[0] if near is None else min(found, key=lambda a: abs(a - near / 100 * len(flat)))
                    first = bisect.bisect_right(starts, at) - 1
                    last = bisect.bisect_right(starts, min(len(flat) - 1, at + len(needle) - 1)) - 1
                    return Spot(first, last, at - starts[first])
        return None

    def find_letters(self, found: str, near: float | None = None) -> Spot | None:
        """The same for a place saved as its first letters."""
        for size in (60, 30, 18):
            if len(found) >= min(size, 18) and (spot := self.find(found[:size], near)):
                return spot
        return None

    # -- keeping it --------------------------------------------------------------------
    def dump(self) -> str:
        return json.dumps({"p": [[p.part, p.at, p.text, p.kind] for p in self.passages], "parts": self.parts,
                           "c": [[c.title, c.start, c.depth] for c in self.chapters]}, ensure_ascii=False)

    @classmethod
    def load(cls, data: str) -> "BookText":
        d = json.loads(data)
        return cls([Passage(*p) for p in d["p"]], [Chapter(*c) for c in d["c"]], d["parts"])


def from_epub(book: Epub) -> BookText:
    passages, first, ids = [], {}, {}
    for part, item in enumerate(book.spine):
        first[item.href] = len(passages)
        try:
            root = clean(parse_html(book.read(item.href)))
        except (KeyError, QuireError):
            continue
        for at, (el, text, names) in enumerate(blocks(root)):
            for name in names:
                ids.setdefault((item.href, name), len(passages))
            passages.append(Passage(part, at, text, local(el).lower()))
    chapters: list[Chapter] = []

    def walk(entries, depth):
        for e in entries:
            start = ids.get((e.href, e.fragment), first.get(e.href)) if e.fragment else first.get(e.href)
            if start is not None and start < len(passages):
                chapters.append(Chapter(e.title, start, depth))
            walk(e.children, depth + 1)
    walk(book.toc(), 0)
    chapters.sort(key=lambda c: c.start)
    return BookText(passages, chapters, [i.href for i in book.spine])


def from_pdf(path: Path) -> BookText:
    import pypdfium2
    passages, chapters = [], []
    try:
        doc = pypdfium2.PdfDocument(path)
    except pypdfium2.PdfiumError as e:
        raise QuireError("This PDF is damaged or locked, so its text can't be read.") from e
    try:
        for n in range(len(doc)):
            page = doc[n]
            text = page.get_textpage()
            for at, part in enumerate(re.split(r"\n\s*\n", text.get_text_range().replace("\r\n", "\n"))):
                if shown := re.sub(r"\s+", " ", part.replace("\ufffe", "")).strip():
                    passages.append(Passage(n, at, shown, "p"))
            text.close()
            page.close()
    finally:
        doc.close()
    return BookText(passages, chapters)


def read(path: Path, kind: str) -> BookText:
    if kind == "pdf":
        from .formats import _pdf_lock
        with _pdf_lock:  # PDFium is not thread-safe
            return from_pdf(path)
    with Epub(path) as book:
        return from_epub(book)
