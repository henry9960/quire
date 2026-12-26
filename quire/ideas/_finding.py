"""What the ideas that look inside books share: how far the person has read, and whether two titles are the same book."""
from __future__ import annotations

import re

from ..util import QuireError, author_sort, match_key

NOTICE = re.compile(r"\*\*\*\s*(START|END) OF (?:THE|THIS) PROJECT GUTENBERG", re.I)


def own_words(text) -> range:
    """The book's own passages, without Project Gutenberg's notices before and after them."""
    first, last = 0, len(text.passages)
    for n, p in enumerate(text.passages):
        if m := NOTICE.search(p.text[:200]):
            if m[1].upper() == "START":
                first = n + 1
            elif n > first:
                last = n
                break
    return range(first, last) if first < last else range(len(text.passages))


def title_key(title: str) -> str:
    """The title without its subtitle and first article: 'The Salt Road: A Novel' becomes 'salt road'."""
    main = match_key(re.split(r"[:;(\[]", title)[0]) or match_key(title)
    return re.sub(r"^(the|a|an) (?=.)", "", main)


PLAIN = re.compile(r"(?:(?:a|an|the) )?(?:\w+ ){0,3}(?:novel|novella|memoir|story|stories|tale|romance|thriller|mystery|edition|translation|"
                   r"unabridged|illustrated|annotated|classics?)")


def same_title(a: str, b: str) -> bool:
    """Whether two titles may be one book. One may leave its subtitle out, but 'Tides: The Flood' isn't 'Tides: The Ebb'."""
    if title_key(a) != title_key(b):
        return False
    one, two = (" ".join(match_key(t).split()) for t in (re.sub(r"^[^:;(\[]*", "", x) for x in (a, b)))
    if not one or not two or PLAIN.fullmatch(one) or PLAIN.fullmatch(two):
        return True
    return set(one.split()) <= set(two.split()) or set(two.split()) <= set(one.split())


def surname(author: str) -> str:
    return match_key(author_sort(author).split(",")[0]) if author else ""


def same_author(a: str, b: str) -> bool:
    """Whether two names may be one person. 'Quill' and 'A. Quill' may both be 'Ada Quill'."""
    if not a or not b:
        return True
    if surname(a) != surname(b):
        return False
    one, two = match_key(a).split()[:-1], match_key(b).split()[:-1]
    return not one or not two or one[0][0] == two[0][0]


class Reached:
    """How far the person has read in each book. Finding the place takes a moment in a long book, so it is remembered."""

    def __init__(self, service):
        self.service, self.lib, self.known = service, service.lib, {}

    def last(self, book: dict) -> tuple[int | None, str]:
        """(the last passage that may be shown, how things stand). None means all of it. `book` is a row from the library.
        The second is finished, unread, reading, or unknown when it's being read but nothing says how far."""
        if book["status"] == "read":
            return None, "finished"
        kindle, here = self.lib.kindle(book["id"]), book["percent"]
        on_kindle = bool(kindle) and kindle["percent"] is not None
        if not on_kindle and here is None:
            return (None, "unread") if not book["status"] else (-1, "unknown")
        files = self.lib.db.execute("SELECT group_concat(sha256) FROM files WHERE book=?", (book["id"],)).fetchone()[0]
        key = (files, here, *(kindle.values() if kindle else ()))
        if self.known.get(book["id"], (None,))[0] != key:
            try:
                at = self.service.here(book["id"]) if on_kindle else self.service.text(book["id"]).at(here)
            except QuireError:
                return -1, "unknown"
            self.known[book["id"]] = key, at
        return self.known[book["id"]][1], "reading"


def reading(idea) -> dict | None:
    """How many books this idea has been through, while some are left. Starts the work again if it stopped."""
    db = idea.lib.db
    total = db.execute("SELECT count(*) FROM books").fetchone()[0]
    done = db.execute("SELECT count(*) FROM studied WHERE idea=?", (idea.key,)).fetchone()[0]
    if done >= total:
        return None
    if not any(j["kind"] == "study" and j["state"] in ("waiting", "running") for j in idea.service.jobs.views()):
        idea.service.study()
    return {"done": done, "total": total}
