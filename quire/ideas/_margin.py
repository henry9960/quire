"""Notes in a book's margin: a link from words in the text to a note at the back and home again, and places in a book by the letter."""
from __future__ import annotations

import posixpath
import re
from html import escape

from ..booktext import BLOCKS, CJK, SKIPPED, WORD, blocks
from ..epub import TocEntry, resolve_href
from ..util import QuireError, local
from ._names import clip, sentence_at


# -- places. A place is (passage, letters into its text), so two of them compare as they stand. ----------
def reached(service, book_id: int) -> tuple[int, int] | None:
    """Where the page they last had open begins: Service.here() to the letter. None when only a percentage is known, which counts
    the book's markup too and can be chapters off."""
    place = service.lib.kindle(book_id)
    if not place or place["percent"] is None:
        return None
    text = service.text(book_id)
    spot = text.find_letters(service.lib.kindle_words(book_id), place["percent"])
    return (spot.start, letter(text.passages[spot.start].text, spot.offset)) if spot else None


def marked_at(text, words: str, near: float | None, here: tuple[int, int] | None):
    """The Spot of highlighted words. Which of several places was marked is a guess, so it's never one past `here`, and the first
    one when `here` isn't known."""
    spot = text.find(words, near)
    return text.find(words, 0) if spot and (here is None or spot.start > here[0]) else spot


ASKS = re.compile(r"\s*[?？]\s*(?:$|[\s?？]*\w)")


def asks(note: str) -> bool:
    """Whether a note is a question for Ask in the margin. "??" and "?!" are only surprise."""
    return bool(ASKS.match(note))


def letter(text: str, count: int) -> int:
    """Where in a paragraph its nth letter or digit is, counted as BookText.find() counts."""
    for i, c in enumerate(text):
        if c.isalnum():
            if not count:
                return i
            count -= 1
    return len(text) if count else 0


def where(text, n: int) -> str:
    """Which chapter a passage is in, for people."""
    chapter = text.chapter(n)
    return f"From “{clip(chapter.title, 0, 80)}”" if chapter and chapter.title.strip() else f"{text.percent(n):.0f}% in"


def pattern(words: str, bend: bool = True) -> re.Pattern | None:
    """Finds these words whole, whatever stands between them, and with a plural or possessive ending."""
    found = WORD.findall(words)
    if not found:
        return None
    if CJK.search(words):   # written without spaces
        return re.compile(r"[\W_]*".join(map(re.escape, found)), re.I)
    return re.compile(rf"(?<!\w){r'[\W_]+'.join(map(re.escape, found))}{r"(?:['’]s|e?s)?" if bend else ''}(?!\w)", re.I)


def uses(text, wanted: re.Pattern, end: tuple[int, int] | None = None) -> list[tuple[int, int, int]]:
    """[(passage, start, end)] of every match before a place, or in the whole book. Headings don't count."""
    out = []
    for n, p in enumerate(text.passages[:end[0] + 1] if end else text.passages):
        if not heading(p):
            out += [(n, m.start(), m.end()) for m in wanted.finditer(p.text) if not end or (n, m.end()) <= end]
    return out


def heading(passage) -> bool:
    return passage.kind in ("h1", "h2", "h3", "h4", "h5", "h6")


def sentence(text, n: int, at: int, end: tuple[int, int] | None = None, most: int = 320) -> str:
    """The sentence at this letter of a passage, and never a letter from after `end`."""
    whole = text.passages[n].text
    first, last = sentence_at(whole, at)
    if end and n == end[0]:
        last = min(last, end[1])
    return clip(whole[first:last], at - first, most)


# -- links in a book on its way to the Kindle ----------------------------------------------------------
class Margin:
    """One idea's notes at the back of a dressed book. The mark and its note link to each other, which is what makes a Kindle
    show the note over the page instead of going there."""

    def __init__(self, dressing, text, key: str, title: str):
        self.dressing, self.text, self.key, self.title = dressing, text, key, title
        self.page = posixpath.join(posixpath.dirname(dressing.book.opf_path), f"quire-{key}.xhtml")  # as new_page will call it
        self.notes: list[str] = []
        self._blocks: dict[int, list] = {}

    @property
    def fits(self) -> bool:
        """Whether the passages are those of this file."""
        return bool(self.text.parts) and self.text.parts == self.dressing.parts

    def add(self, n: int, start: int, end: int, name: str, note: str) -> bool:
        """Link these letters of a passage to a note. False when they can't carry a link, as inside another one."""
        spot = self._spot(n, start, end)
        if spot is None:
            return False
        node, tail, at = spot
        number, part = len(self.notes) + 1, self.dressing.parts[self.text.passages[n].part]
        whole = node.tail if tail else node.text
        mark = node.makeelement("a", {"id": f"quire-{self.key}-{number}", "class": f"quire-{self.key}",
                                      "href": self.dressing.link(part, self.page, f"n{number}")})
        mark.text, mark.tail = whole[at:at + end - start], whole[at + end - start:]
        if tail:
            node.tail = whole[:at]
            node.getparent().insert(node.getparent().index(node) + 1, mark)
        else:
            node.text = whole[:at]
            node.insert(0, mark)
        back = escape(self.dressing.link(self.page, part, f"quire-{self.key}-{number}"))
        # One paragraph each, because a Kindle may show only the first.
        self.notes.append(f'<div class="quire-note"><p id="n{number}"><a href="{back}">{escape(name)}</a><br/>{note}</p>'
                          f'<p class="quire-back"><a href="{back}">Back to your page</a></p></div>')
        return True

    def finish(self, about: str, css: str) -> None:
        """Write the notes, if there are any. `about` says what they are, for someone who pages through to the back."""
        if not self.notes:
            return
        # The id tells Service._own_copy where the book itself ends.
        self.dressing.new_page(self.key, f'<h2 id="quire-back">{escape(self.title)}</h2><p>{escape(about)}</p>' + "".join(self.notes), self.title)
        self.dressing.toc.append(TocEntry(self.title, self.page))
        self.dressing.styles.append(css + "\ndiv.quire-note { page-break-before: always; }\ndiv.quire-note p { margin: 0 0 1em; text-indent: 0; }")

    def _spot(self, n: int, start: int, end: int):
        """(element, whether it's the text after it, letters into that text), or None."""
        passage = self.text.passages[n]
        if passage.part not in self._blocks:
            self._blocks[passage.part] = blocks(self.dressing.tree(self.dressing.parts[passage.part]))
        found = self._blocks[passage.part]
        # Another idea may have added something to the page, so the count alone isn't enough.
        near = sorted((i for i, b in enumerate(found) if b[1] == passage.text), key=lambda i: abs(i - passage.at))
        if not near:
            return None
        holder = found[near[0]][0]
        if sum(b[0] is holder for b in found) > 1 or any(local(a) == "a" for a in (holder, *holder.iterancestors())) or \
                self._is_note(holder, passage.part):
            return None
        words = passage.text[start:end]
        before = sum(not c.isspace() for c in passage.text[:start])   # spaces differ between the page and the passage

        def texts(el):
            yield el, False, el.text or ""
            for child in el:
                name = local(child).lower() if isinstance(child.tag, str) else ""
                if name and name not in SKIPPED and name not in BLOCKS:
                    yield from texts(child)
                yield child, True, child.tail or ""
        for node, tail, said in texts(holder):
            solid = [i for i, c in enumerate(said) if not c.isspace()]
            if before >= len(solid):
                before -= len(solid)
                continue
            at = solid[before]
            around = node.getparent() if tail else node
            if said[at:at + len(words)] != words or any(local(a) == "a" for a in (around, *around.iterancestors())):
                return None
            return node, tail, at
        return None

    def _is_note(self, holder, part: int) -> bool:
        """Whether this is one of the book's own notes, which leads back to where it's read from. Most of what stands before it is
        still to come for someone who opens it there."""
        parts = self.dressing.parts
        first = next(iter(holder.xpath(".//text()[normalize-space()]")), None)   # often its number is the link
        if first is not None and first.is_text and first.getparent().xpath("ancestor-or-self::a[@href]"):
            return True
        around = next((a for a in holder.iterancestors() if local(a) in ("li", "aside", "dd")), holder)
        to = {self.dressing.book.real_name(resolve_href(parts[part], a.get("href"))[0]) for a in around.iter("a") if a.get("href")}
        return bool(to & set(parts[:part]))


# -- small books about one book ----------------------------------------------------------------------------
def small_book(service, idea: str, book: dict, lead: str, pages: list, data: dict):
    """A small book with a slot of its own for this book. Two books can share a title, and then the author tells them apart."""
    language = (book.get("language") or "en")
    title = book["title"][:70]
    for name in (title, f"{title} by {', '.join(book['authors'][:1])}"[:105], f"{title} {book['id']}"):
        try:
            return service.small.make(idea, str(book["id"]), f"{lead} {name}", pages, data, css=CSS, language=language)
        except QuireError as e:
            problem = e
    raise problem


CSS = """
p { text-indent: 0; margin: 0 0 .7em; }
blockquote { margin: .8em 0 .3em 1em; }
p.from { font-size: .85em; margin: 0 0 1em 1em; }
p.mine { margin: 0 0 1em 1em; }
"""


def quoted(rows: list[tuple[str, str]]) -> str:
    """HTML for [(where it's from, words from the book)]."""
    return "".join(f'<blockquote>{escape(said)}</blockquote><p class="from">{escape(source)}</p>' for source, said in rows)
