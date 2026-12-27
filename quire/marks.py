"""What the reader in Quire keeps and looks for in a book: highlights, bookmarks, searches, and what a word means.

A place in a book is the part it is in and how many letters and digits of that part come before it, as sidecar.py counts them."""
from __future__ import annotations

import html
import json
import re
import urllib.parse

from . import online
from .epub import Epub, parse_html
from .sidecar import letters, stretch
from .util import QuireError
from .xhtml import clean

LONGEST = 160  # letters of a search result shown on each side


def shown(book: Epub, n: int) -> str:
    """The text of one part as the reader shows it."""
    root = clean(parse_html(book.read(book.spine[n].href)))
    return "".join(root.xpath("//*[local-name()='body']//text()[not(ancestor::*[local-name()='rt' or local-name()='rp'])]"))


class Places:
    """Turns a passage of the book's text into the place where the reader finds it."""

    def __init__(self, service, book_id: int):
        self.path, self.kind = service.readable(book_id)
        self.text = service.text(book_id)
        self._before: dict[int, int] = {}
        self._parts: dict[int, str] = {}
        self._book = None

    def __enter__(self):
        if self.kind == "epub":
            self._book = Epub(self.path)
        return self

    def __exit__(self, *_):
        if self._book:
            self._book.close()

    def before(self, n: int) -> int:
        """How many letters of its part come before passage n."""
        if not self._before:
            part = count = None
            for i, p in enumerate(self.text.passages):
                if p.part != part:
                    part, count = p.part, 0
                self._before[i] = count
                count += len(letters(p.text))
        return self._before[n]

    def of(self, n: int, offset: int, words: str) -> dict | None:
        """{spine, letters, length} for words that start `offset` letters into passage n."""
        part = self.text.passages[n].part
        if part not in self._parts:
            self._parts[part] = shown(self._book, part)
        found = stretch(self._parts[part], words, self.before(n) + offset)  # pictures can hold text that the passages leave out
        return found and {"spine": part, "letters": found[0], "length": found[1]}


def all_marks(service, book_id: int) -> list[dict]:
    """Every highlight and bookmark in a book that has a place: those made here, and those from a Kindle or Kobo."""
    own = service.lib.placed(book_id)
    if service.readable(book_id)[1] != "epub":
        return own
    with Places(service, book_id) as places:
        for m in service.highlights(book_id):
            if m["key"].startswith("quire:") or m["passage"] is None or not m["text"]:
                continue
            if at := places.of(m["passage"], m["offset"], m["text"]):
                own.append({"id": m["id"], "kind": "highlight", "text": m["text"], "note": m["note"], "colour": "yellow", "words": "", "own": False, "made": m["made"], **at})
    return sorted(own, key=lambda m: (m["spine"], m["letters"]))


def search(service, book_id: int, text: str, most: int = 200) -> dict:
    """{total, found: [{spine, letters, length, before, hit, after, chapter, percent}]}, in the order of the book."""
    words = [w for w in re.split(r"\s+", text.strip()[:200]) if w]
    if not words or not letters(text):
        return {"total": 0, "found": []}
    rule = re.compile(r"\s+".join(re.escape(w).replace("'", "['’]").replace('"', '["“”]') for w in words), re.I)
    out, total = [], 0
    with Places(service, book_id) as places:
        if places.kind != "epub":
            raise QuireError("Search inside a PDF with Ctrl F.")
        for n, p in enumerate(places.text.passages):
            for m in rule.finditer(p.text):
                total += 1
                if len(out) >= most:
                    continue
                at = places.of(n, len(letters(p.text[:m.start()])), m.group())
                if at:
                    chapter = places.text.chapter(n)
                    before, after = p.text[:m.start()], p.text[m.end():]
                    out.append(at | {"before": ("\u2026" if len(before) > 60 else "") + before[-60:], "hit": m.group(), "after": after[:LONGEST] + ("\u2026" if len(after) > LONGEST else ""),
                                     "chapter": chapter.title if chapter else "", "percent": places.text.percent(n)})
    return {"total": total, "found": out}


def lengths(service, book_id: int) -> list[int]:
    """How many words each part of the book has."""
    text = service.text(book_id)
    out = [0] * max(len(text.parts), 1 + max((p.part for p in text.passages), default=-1))
    for i, p in enumerate(text.passages):
        out[p.part] += text.words_before[i + 1] - text.words_before[i]
    return out


# -- what a word means ------------------------------------------------------------------------
def _plain(text) -> str:
    return " ".join(html.unescape(re.sub(r"<(style|script)\b.*?</\1>|<[^>]+>", "", str(text or ""), flags=re.S)).split())


def _ask(url: str) -> dict:
    try:
        got = json.loads(online._get(url, 2_000_000))
        return got if isinstance(got, dict) else {}
    except online.urllib.error.HTTPError as e:
        if e.code == 404:
            return {}
        raise


def meaning(words: str, language: str = "en") -> dict:
    """{word, meanings: [{kind, text}], about, title, link}. The word is sent to Wiktionary, and to Wikipedia when it isn't in there."""
    word = " ".join(str(words or "").split()).strip(" .,;:!?\"'\u2018\u2019\u201c\u201d()[]\u2026\u2014-")[:80]
    if not letters(word):
        raise QuireError("Choose a word to look up.")
    out, site = {"word": word, "meanings": [], "about": "", "title": "", "link": ""}, lambda w: urllib.parse.quote(w.replace(" ", "_"), safe="")
    try:
        for form in dict.fromkeys((word, word.lower())) if word.count(" ") < 3 else ():
            found = _ask(f"https://en.wiktionary.org/api/rest_v1/page/definition/{site(form)}")
            for entry in found.get(language) or []:
                if not isinstance(entry, dict) or entry.get("partOfSpeech") in ("Symbol", "Letter"):
                    continue
                texts = [t for d in entry.get("definitions") or [] if isinstance(d, dict) and (t := _plain(d.get("definition")))]
                out["meanings"] += [{"kind": str(entry.get("partOfSpeech") or ""), "text": t[:400]} for t in texts[:3]]
            if out["meanings"]:
                return out | {"meanings": out["meanings"][:7], "link": f"https://en.wiktionary.org/wiki/{site(form)}"}
        got = _ask(f"https://en.wikipedia.org/api/rest_v1/page/summary/{site(word)}")
        if got.get("type") == "standard" and got.get("extract"):
            out |= {"about": _plain(got["extract"])[:700], "title": _plain(got.get("title")), "link": f"https://en.wikipedia.org/wiki/{site(str(got.get('title') or word))}"}
        return out
    except (OSError, ValueError) as e:
        raise QuireError("The dictionary couldn't be reached. Check your internet connection.") from e
