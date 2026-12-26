"""Where a book's story truly starts, after the title page, the copyright notice, the dedication and the epigraph."""
from __future__ import annotations

import re

from ..booktext import CJK, BookText, count_words
from ..sidecar import letters
from ._pages import HEADINGS, NUMBERED, ORNAMENT, is_front

LEAST, ENOUGH, MOST = 700, 850, 1000  # words
NOTICE = re.compile(
    r"©|\bcopyright\b|all rights reserved|\bisbn\b|published (by|in)\b|first (published|edition)|project gutenberg|\bebook\b|www\.|https?:"
    r"|printed (in|by)\b|library of congress|typeset|transcrib|translated (by|from)|illustrated by|cover (design|art|image)|\[illustration", re.I)
DEDICATION = re.compile(r"(for|to|in (loving )?memory of|dedicated to)\b.*", re.I)
SIGNED = re.compile(r"\s*[―—–-]{1,2}\s*\S.*|[A-Z][\w.’' ]+,\s+(from )?[A-Z].*")  # who an epigraph is by


def _words(text: BookText, a: int, b: int) -> int:
    return text.words_before[min(b, len(text.passages))] - text.words_before[a]


def _story(text: BookText) -> tuple[int, bool]:
    """(the first passage of the first real chapter, whether that is certain), as near as the contents and the notices allow."""
    size, real, at, sure = len(text.passages), [], 0, False
    for c in text.chapters:
        end = next((d.start for d in text.chapters if d.start > c.start), size)
        if not is_front(c.title) and _words(text, c.start, end) >= 150:
            real.append(c)
    numbered = next((c for c in real if NUMBERED.fullmatch(c.title.strip())), None)
    if real:
        # A foreword under a name of its own comes before the first numbered chapter, but only near the start of a book.
        chosen = numbered if numbered and text.words_before[numbered.start] <= .15 * text.words else real[0]
        if text.words_before[chosen.start] <= .3 * text.words:
            at, sure = chosen.start, chosen is numbered
    # Some books have one contents line for everything, notices included.
    near = [] if sure else [i for i in range(at, min(size, at + 400))
                            if _words(text, at, i) <= min(3000, .15 * text.words) and NOTICE.search(text.passages[i].text)]
    return (near[-1] + 1 if near and near[-1] + 1 < size else at), sure


def _furniture(text: BookText, i: int, hidden: set[str], sure: bool) -> bool:
    """Whether a passage before the first line is a heading, a title, a dedication or a notice. In a chapter, the last two are likely the story."""
    p = text.passages[i]
    shown, n = p.text, count_words(p.text)
    if p.kind in HEADINGS or letters(shown).casefold() in hidden or ORNAMENT.fullmatch(shown):
        return True
    if n < 15 and (shown.isupper() or shown[-1:].isalnum() and shown[:1] not in "“\"'‘«「"):
        return True
    return not sure and (bool(NOTICE.search(shown)) and n < 120 or n < 12 and bool(DEDICATION.fullmatch(shown)) and shown[-1:] not in "!?,;:")


def _skip_epigraph(text: BookText, at: int) -> int:
    """Past a quotation at the head of a chapter: up to four passages with a name under them, or one set as a quotation."""
    for i in range(at, min(at + 5, len(text.passages) - 1)):
        shown = text.passages[i].text
        if count_words(shown) <= 14 and i > at and SIGNED.fullmatch(shown) and shown[-1:] not in ".!?,;" and _words(text, at, i) <= 200:
            return i + 1
    i = at
    while i < len(text.passages) - 1 and text.passages[i].kind == "blockquote" and i < at + 5:
        i += 1
    return i


def opening(text: BookText, title: str, authors: list[str]) -> list[tuple[str, str]]:
    """[(kind, text)] for the first pages of the story: about 700 to 1,000 words, ending with a paragraph. Empty when there's too little."""
    size = len(text.passages)
    if not size:
        return []
    names = (title, title.split(":")[0], *authors, *(f"by {a}" for a in authors), *(c.title for c in text.chapters))
    hidden = {letters(t).casefold() for t in names} - {""}
    (at, sure), before = _story(text), -1
    while at < size and at != before:  # a heading may come after an epigraph, and an epigraph after a heading
        before = at
        while at < size and _furniture(text, at, hidden, sure):
            at += 1
        at = _skip_epigraph(text, at) if at < size else at
    out, words = [], 0
    starts = {c.start for c in text.chapters}
    for i in range(at, size):
        p = text.passages[i]
        if i in starts and is_front(text.chapter(i).title) and words >= 300:
            break
        if letters(p.text).casefold() in hidden or p.kind in HEADINGS or p.text.lower().startswith("[illustration"):
            if out and out[-1][0] != "break":
                out.append(("break", ""))
            continue
        if ORNAMENT.fullmatch(p.text):
            out.append(("break", ""))
            continue
        n = count_words(p.text)
        if words >= LEAST and words + n > MOST or words >= ENOUGH:
            break
        if words + n > MOST + 200:  # one enormous paragraph: the end of a sentence has to do
            left, kept = MOST - words, ""
            for sentence in re.findall(r".+?(?:[.!?。！？…]+[”’\"'」]*\s*|$)", p.text):
                if kept and count_words(kept + sentence) > left:
                    break
                kept += sentence
            if count_words(kept) > MOST + 200:  # not even that: some books have no full stops
                kept = kept[:round(left * 1.7)] if CJK.search(kept[:200]) else " ".join(kept.split()[:left])
                kept += "\u2026"
            out.append((p.kind, kept.strip()))
            words += count_words(kept)
            break
        out.append((p.kind, p.text))
        words += n
    while out and out[-1][0] == "break":
        out.pop()
    return out if words >= 150 else []
