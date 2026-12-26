"""Two copies of one book: how they differ, and putting one file in another's place."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import sqlite3
import time
from collections import Counter
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .. import booktext, convert, formats
from ..booktext import CJK, BookText
from ..epub import Epub, parse_html, resolve_href
from ..meta import Meta
from ..sidecar import letters
from ..util import QuireError, local, sha256_file

TOKEN = re.compile(r"[^\W_]+(?:'[^\W_]+)*")
GRAMS = (5, 10, 20, 40)  # how many words in a row have to match: more in a text that keeps repeating itself, such as a manual
EXTRAS = re.compile(r"copyright|contents|title page|cover|dedication|also by|about the (author|publisher|translator)|acknowledg|imprint|colophon"
                    r"|newsletter|advert|praise for|other books|landmarks|index\b|newsletters?|endpapers", re.I)


def words(text: str) -> list[str]:
    """Lower-case words. Chinese, Japanese and Korean are taken letter by letter."""
    text = text.replace("\u2019", "'").casefold()
    return TOKEN.findall(CJK.sub(r" \g<0> ", text) if CJK.search(text) else text)


@dataclass
class Copy:
    name: str                       # "Your copy", "The new file"
    text: BookText
    meta: Meta = field(default_factory=Meta)
    kind: str = "epub"
    pictures: int | None = None     # None when Quire can't count them
    lost: int = 0                   # pictures its pages show that aren't in the file
    contents: int | None = None
    dead: int = 0                   # entries that lead nowhere
    gaps: list[str] = field(default_factory=list)  # double spaces that show on the page
    seen: int = 0                   # sentences before this passage may be shown
    _grams: dict = field(default_factory=dict, repr=False)

    @property
    def low(self) -> str:
        return self.name[0].lower() + self.name[1:]

    @cached_property
    def tokens(self) -> tuple[list[str], list[int]]:
        """Every word, and where each passage starts among them."""
        out, starts = [], []
        for p in self.text.passages:
            starts.append(len(out))
            out += words(p.text)
        return out, starts + [len(out)]

    def grams(self, size: int) -> list[int]:
        """Every run of `size` words."""
        if size not in self._grams:
            t = self.tokens[0]
            self._grams[size] = [hash(g) for g in zip(*(t[i:] for i in range(size)))]
        return self._grams[size]


def inspect(copy: Copy, path: Path) -> Copy:
    """Count the pictures and the entries in the contents."""
    if copy.kind != "epub":
        return copy
    shown, lost = set(), set()
    with Epub(path) as book:
        cover, ids = book.cover_item(), {}
        for item in book.spine:
            try:
                root = parse_html(book.read(item.href))
            except (KeyError, QuireError, ValueError):
                continue
            ids[item.href] = {e.get("id") or e.get("name") for e in root.iter() if isinstance(e.tag, str)}
            for el in root.iter():
                if local(el).lower() in ("img", "image"):
                    src = el.get("src") or el.get("href") or el.get("{http://www.w3.org/1999/xlink}href") or ""
                    href = resolve_href(item.href, src)[0]
                    if href:
                        real = book.real_name(href)
                        (shown if real else lost).add(real or href)
            for m in re.finditer(r"(\w+[,;]?)(?:\u00a0[ \u00a0]+| \u00a0 ?)(\w+)", "".join(root.itertext())):
                copy.gaps.append(f"{m[1]}  {m[2]}")
        entries = []

        def walk(rows):
            for e in rows:
                entries.append(e)
                walk(e.children)
        walk(book.toc())
        copy.pictures, copy.lost = len(shown - {cover.href if cover else None}), len(lost)
        copy.contents = len(entries)
        copy.dead = sum(e.href not in ids or bool(e.fragment and e.fragment not in ids[e.href]) for e in entries)
    return copy


def of_book(service, book_id: int, name: str) -> Copy:
    """A book in the library."""
    path, kind = service.readable(book_id)
    text = service.text(book_id)
    return inspect(Copy(name, text, service.lib.meta(book_id, with_cover=False), kind, seen=seen(service, book_id, text)), path)


def of_file(path: Path, filename: str, name: str) -> tuple[Copy, str]:
    """(a file from outside the library, its format). Conversions are written beside it."""
    fmt = formats.detect(path)
    meta = formats.read(path, fmt, filename)
    if meta.drm:
        raise QuireError("That file is locked with DRM, so Quire can't look inside it.")
    if fmt not in ("epub", "pdf"):
        if not convert.can_convert(fmt, "epub"):
            raise QuireError(f"Quire can't read the text of {fmt.upper()} files.")
        made = path.with_name(path.name + ".made.epub")
        convert.convert(path, fmt, made, "epub", meta)
        path = made
    kind = "pdf" if fmt == "pdf" else "epub"
    return inspect(Copy(name, booktext.read(path, kind), meta, kind), path), fmt


def seen(service, book_id: int, text: BookText) -> int:
    """How far sentences can be shown without giving anything away: as far as the person has read, or the opening."""
    if service.lib.book(book_id)["status"] == "read":
        return len(text.passages)
    return max(service.here(book_id) or 0, text.at(10)) + 1


# -- scanning errors ---------------------------------------------------------------------

SWAPS = (("rn", "m"), ("m", "rn"), ("cl", "d"), ("vv", "w"), ("1", "l"), ("1", "i"), ("0", "o"), ("ii", "u"), ("li", "h"), ("tli", "th"))
# Both halves of these pairs are real words, so finding one says nothing.
REAL = set("""modern modem corn com barn bam burn bum darn dam stern stem torn tom turn tum urn um horn hom morn mom adorn adom warm warn worm worn harm
harn form fom farm farn arm am clear dear close dose clip dip clock dock cloth doth clown down click dick clad dad clan dan clump dump clash
dash clay day clamp damp cling ding clean dean clove dove club dub clue due clot dot clam dam climb cleft deft clause daily gaily bairn
cairn fern fem tern kern hymn him herm perm germ term team firm film lion hon list hist slim shim flint line hne life live lie he lit hit
lid hid lip hip lint hint lire hire live hive lied hied ltd liar har lilt hilt lie's liver hiver lies hies claw daw clang dang clave dave
clone done""".split())
MISREAD = dict(p.split(":")
               for p in ("tbe:the tbat:that tbis:this tbey:they tben:then tbere:there tbeir:their tbem:them wbich:which wben:when wbat:what "
               "wbere:where wbo:who witb:with bave:have sbe:she sbould:should thc:the thcy:they thcre:there hcr:her bccn:been wcre:were "
               "wbile:while tbough:though tbrough:through tbink:think anotber:another otber:other ratber:rather notbing:nothing").split())
LEFT, RIGHT = "of in to and on at for from by is was with that all".split(), "the and was that with this".split()
JOINED = {a + b: f"{a} {b}" for a in LEFT for b in RIGHT if a != b}
BEFORE_I = re.compile(r"(?:^|[.,;!?\"\u201c\u2018]|\b(?:and|that|but|when|if|as|because|then|where|"
                      r"what|so|which|though|before|after|while|until)) ?$", re.I)
# "a part" and "apart" are both fine, so a short word like these never counts as half of a broken one.
SMALL = set("a an i no to in on be so up out over under some any every all for with my her his the we it is as at or he me us do go of and by not"
            .split())
SUSPENDED = {"and", "or", "to", "und", "oder", "bis", "et", "ou", "en", "of", "y", "o"}
PLAIN_WORD = re.compile(r"[^\W\d_]+")


def _around(text: str, start: int, end: int, reach: int = 34) -> str:
    """The words on both sides of text[start:end]."""
    a, b = max(0, start - reach), min(len(text), end + reach)
    a = text.find(" ", a, start) + 1 if a else 0
    cut = text.rfind(" ", end, b) if b < len(text) else b
    b = cut if cut > end else b
    return ("\u2026" if a else "") + text[a:b].strip() + ("\u2026" if b < len(text) else "")


def slips(copy: Copy, known: Counter) -> list[dict]:
    """Likely scanning errors, in reading order. `known` counts every word in both copies, which is all Quire has to go by."""
    out, passages = [], copy.text.passages
    n = 0

    def found(kind, start, end, maybe=""):
        text = passages[n].text
        out.append({"kind": kind, "word": text[start:end], "maybe": maybe, "text": _around(text, start, end), "at": n, "from": start})
    judged: dict[str, str] = {}

    def misread(word):
        """The word this was probably meant to be, or ""."""
        if word not in judged:
            low, best = word.casefold(), ""
            if low in MISREAD and known[MISREAD[low]] > 3 * known[low]:
                best = MISREAD[low]
            elif low not in REAL and len(low) > 2 and not low.isdigit():
                for bad, good in SWAPS:
                    if bad in low:
                        tries = {low.replace(bad, good, 1), low.replace(bad, good), low[::-1].replace(bad[::-1], good[::-1], 1)[::-1]}
                        for t in tries - REAL:
                            if t.isalpha() and known[t] >= 2 and known[t] >= 4 * known[low] and known[t] > known[best]:
                                best = t
            judged[word] = best
        return judged[word]
    for n, p in enumerate(passages):
        text = p.text
        for m in re.finditer(r"[^\W_]+", text):
            w = m[0]
            if maybe := misread(w):
                found("Letters mixed up", m.start(), m.end(), maybe)
            elif w.casefold() in JOINED and known[w.casefold()] < 5:
                found("A missing space", m.start(), m.end(), JOINED[w.casefold()])
        for m in re.finditer(r"(?<![\d.,:/£$€#=])\b1 (?=(?:am|was|had|have|could|did|think|thought|know|said)\b)", text):
            if BEFORE_I.search(text[:m.start()]):
                found("Letters mixed up", m.start(), m.end() - 1, "I")
        for m in re.finditer(r"\b([^\W\d_]{2,})- ([^\W\d_]{2,})\b", text):
            if m[2].islower() and m[2] not in SUSPENDED and (known[(m[1] + m[2]).casefold()] or not known[m[1].casefold()] > 2):
                found("A stray hyphen", m.start(), m.end(), m[1] + m[2])
        for m in re.finditer(r"\b([^\W\d_]{2,})-([^\W\d_]{2,})\b", text):
            whole = (m[1] + m[2]).casefold()
            if m[2].islower() and known[whole] >= 2 and min(known[m[1].casefold()], known[m[2].casefold()]) <= 1:
                found("A stray hyphen", m.start(), m.end(), m[1] + m[2])
        pieces = list(PLAIN_WORD.finditer(text))
        for a, b in zip(pieces, pieces[1:]):
            if b.start() - a.end() == 1 and text[a.end()] == " " and b[0].islower() and not CJK.search(a[0] + b[0]):
                x, y = a[0].casefold(), b[0].casefold()
                if not {x, y} & SMALL and known[x + y] >= 2 and min(known[x], known[y]) <= 1 and known[x + y] > min(known[x],
                                                                                                                    known[y]) and x + y not in JOINED:
                    found("A broken word", a.start(), b.end(), a[0] + b[0])
        for m in re.finditer(r"\b[^\W\d_]{2,}(?:[,;][^\W\d_]{2,}|[.!?][A-Z][a-z]+)\b", text):
            if not re.search(r"www|http|@", text[max(0, m.start() - 12):m.end()]):
                found("A missing space", m.start(), m.end(), re.sub(r"([,;.!?])", r"\1 ", m[0], count=1))
        for m in re.finditer(r"[^\W\d_]{2,} [,.](?![.\d ]*\.)(?= |$)", text):
            found("A space too many", m.start(), m.end(), m[0].replace(" ", ""))
    out += [{"kind": "A space too many", "word": g, "maybe": re.sub(r"\s+", " ", g), "text": "", "at": len(passages), "from": 0} for g in copy.gaps]
    out += _headers(copy)
    out.sort(key=lambda s: (s["at"], s["from"]))
    return out


def _headers(copy: Copy) -> list[dict]:
    """Page numbers and running titles that a scan left between the paragraphs or in the middle of them."""
    passages, out = copy.text.passages, []
    bare = [re.sub(r"[\W\d_]+", " ", p.text).strip().casefold() if len(p.text) < 60 and len(p.text.split()) < 8 else None for p in passages]
    often = Counter(b for b in bare if b)
    starts = {c.start for c in copy.text.chapters}
    names = [n for n in (copy.meta.title, *copy.meta.authors) if len(n) > 3]
    for i, p in enumerate(passages):
        if bare[i] is not None and i not in starts and 0 < i < len(passages) - 1:
            number = not bare[i] and re.fullmatch(r"\W*\d{1,4}\W*", p.text)
            before, after = passages[i - 1].text, passages[i + 1].text
            # It counts only where it cuts a sentence in two.
            if (number or often[bare[i]] > 2 and bare[i]) and (after[:1].islower() or before[-1:].isalpha() and before[-1:].islower()):
                out.append({"kind": "A page header in the text", "word": p.text, "maybe": "",
                            "text": f"{_around(before, len(before), len(before))} {p.text} {_around(after, 0, 0)}",
                            "at": i, "from": 0})
        for name in names:
            if len(p.text) > len(name) + 30 and name.upper() in p.text:
                for m in re.finditer(rf"(?:\b\d{{1,4}}\s+)?{re.escape(name.upper())}(?:\s+\d{{1,4}}\b)?", p.text):
                    if re.search(r"\d", m[0].replace(name.upper(), "")) and m.start():
                        out.append({"kind": "A page header in the text", "word": m[0], "maybe": "", "text": _around(p.text, m.start(), m.end()),
                                    "at": i, "from": m.start()})
    return out


def _examples(copy: Copy, found: list[dict]) -> list[dict]:
    """Three of them, of different kinds where possible. One from further on than the person has read comes without its sentence."""
    near = sorted(found, key=lambda s: s["at"] >= copy.seen)
    kinds = {s["kind"]: s for s in reversed(near)}
    chosen = [*kinds.values(), *(s for s in near if s is not kinds[s["kind"]])][:3]
    chosen.sort(key=lambda s: s["at"])
    return [{"kind": s["kind"], "word": s["word"], "maybe": s["maybe"], "text": s["text"] if s["at"] < copy.seen else ""} for s in chosen]


# -- comparing ---------------------------------------------------------------------------

def _sections(copy: Copy) -> list[tuple[str, int, int]]:
    """(title, first passage, passage after the last), from the contents or, when they're no use, from the text itself."""
    text, starts = copy.text, {}
    for c in text.chapters:
        starts.setdefault(c.start, c.title)
    if len(starts) < 3:
        starts = {i: p.text[:80] for i, p in enumerate(text.passages) if re.fullmatch("h[1-3]", p.kind)}
    if len(starts) < 3:
        starts, last = {}, -10 ** 9
        for i, before in enumerate(text.words_before[:-1]):
            if before - last >= 1500:
                starts[i], last = "", before
    at = sorted(starts)
    if at and at[0]:
        at, starts[0] = [0, *at], "Title page"
    return [(starts[a], a, b) for a, b in zip(at, [*at[1:], len(text.passages)])]


def _size(a: Copy, b: Copy) -> int | None:
    """How many words in a row say something about where they are. None when even long runs keep coming back."""
    return next((n for n in GRAMS if all(len(set(c.grams(n))) >= .85 * max(1, len(c.grams(n))) for c in (a, b))), None)


def _reach(have: Copy, other: Copy) -> int:
    """How far into `other` the person has read, when they have read `have` as far as have.seen."""
    if not have.seen or not other.text.passages:
        return 0
    for p in reversed(have.text.passages[max(0, have.seen - 60):have.seen]):
        if len(p.text) >= 40 and (spot := other.text.find(p.text, have.text.percent(have.seen - 1))) and \
                letters(p.text).casefold() in letters("".join(q.text for q in other.text.passages[spot.start:spot.end + 1])).casefold():
            return spot.end + 1
    far = have.text.percent(have.seen)
    return len(other.text.passages) if far >= 100 else other.text.at(far) + 1


def _other_language(a: Copy, b: Copy) -> bool:
    """Whether the copies are in different languages, by their commonest words. What a file says about itself is often wrong."""
    counts = [Counter(c.tokens[0]) for c in (a, b)]
    if min(map(len, counts)) >= 150:
        return len(set.intersection(*({w for w, _ in c.most_common(40)} for c in counts))) < 6
    tongues = [c.meta.language[:2].lower() for c in (a, b)]
    return all(tongues) and tongues[0] != tongues[1]


def _missing(have: Copy, lack: Copy, usual: float, size: int) -> tuple[list[dict], list[str]]:
    """(chapters, small extras) of `have` that aren't in `lack`, judged by their words and not by their titles."""
    there, chapters, extras = set(lack.grams(size)), [], []
    for title, a, b in _sections(have):
        start, end = have.tokens[1][a], have.tokens[1][b]
        grams = have.grams(size)[start:max(start, end - size + 1)]
        if len(grams) < 25:
            continue
        share = sum(g in there for g in grams) / len(grams)
        if share > .6 * usual:
            continue
        shown = title or (f"The part that starts \u201c{' '.join(have.text.passages[a].text.split()[:8])}\u201d" if a < have.seen
                          else f"A part {have.text.percent(a):.0f}% of the way in")
        if EXTRAS.search(title):
            extras.append(shown)
        else:
            chapters.append({"title": shown, "words": end - start, "part": share > .35 * usual})
    return chapters, extras


def _lines_up(a: Copy, b: Copy) -> tuple[bool | None, list[str]]:
    """Whether two texts with different words tell the same thing in the same order, and one moment as both put it.
    Names and rarer words have to turn up at the same places."""
    ta, tb = a.tokens[0], b.tokens[0]
    n = min(40, min(len(ta), len(tb)) // 250)
    if n < 4:
        return None, []
    cut = lambda t: [Counter(w for w in t[len(t) * i // n:len(t) * (i + 1) // n] if len(w) > 2 or CJK.match(w)) for i in range(n)]  # noqa: E731
    sa, sb = cut(ta), cut(tb)
    spread = Counter(w for s in sa + sb for w in s)
    rare = {w: math.log(2 * n / d) for w, d in spread.items() if 1 < d <= max(2, .7 * n)}
    size = lambda s: math.sqrt(sum((c * rare.get(w, 0)) ** 2 for w, c in s.items())) or 1  # noqa: E731
    na, nb = [size(s) for s in sa], [size(s) for s in sb]
    alike = [[sum(c * sb[j][w] * rare[w] ** 2 for w, c in sa[i].items() if w in rare and w in sb[j]) / na[i] / nb[j] for j in range(n)]
             for i in range(n)]
    slack = 0 if n < 12 else max(1, n // 15)
    hits = sum(max(row) > .05 and abs(row.index(max(row)) - i) <= slack for i, row in enumerate(alike))
    if hits < max(3, n / 2):
        return False, []
    if n < 12 and hits < max(4, .7 * n):  # in a short text a few places agree by chance
        return None, []
    best, pair = 0, []
    keys = lambda p: set(words(p.text)) & rare.keys() if len(p.text) > 40 else set()  # noqa: E731
    theirs: dict[int, set] = {}
    for i, p in enumerate(a.text.passages[:min(a.seen, 400)]):
        mine, at = keys(p), a.text.percent(i)
        for j in range(b.text.at(at - 6), min(b.seen, b.text.at(at + 6) + 1)) if mine else ():
            if j not in theirs:
                theirs[j] = keys(b.text.passages[j])
            other = theirs[j]
            if len(mine & other) > 1:
                score = sum(rare[w] for w in mine & other) / math.sqrt(len(mine) * len(other))
                if score > best:
                    best, pair = score, [p.text[:260], b.text.passages[j].text[:260]]
    return True, pair


def _count(n: int, one: str, many: str = "") -> str:
    return f"{n:,} {one if n == 1 else many or one + 's'}"


def _and(items: list[str]) -> str:
    return " and ".join(filter(None, [", ".join(items[:-1]), items[-1]])) if items else ""


def compare(a: Copy, b: Copy) -> dict:
    """What differs between two copies, in plain words, and which is better."""
    sides, known = {"a": a, "b": b}, Counter()
    apart = a.seen, b.seen
    a.seen, b.seen = max(a.seen, _reach(b, a)), max(b.seen, _reach(a, b))  # the same place in both, however far the person has read in either
    for c in (a, b):
        known |= Counter(w for p in c.text.passages for w in re.findall(r"[^\W_]+", p.text.casefold()))  # the higher count of the two
    report = {s: {"name": c.name, "title": c.meta.title, "words": c.text.words, "chapters": len(c.text.chapters), "pictures": c.pictures,
                  "contents": c.contents, "kind": c.kind} for s, c in sides.items()}
    findings: list[dict] = []
    good: dict[str, list[tuple[float, str]]] = {"a": [], "b": []}  # what speaks for each copy, and how much
    say = lambda text, items=(): findings.append({"text": text, "items": list(items)})  # noqa: E731
    report |= {"findings": findings, "pair": [], "relation": "same", "verdict": {"better": "unsure", "text": ""}}
    least, most = sorted((a.text.words, b.text.words))
    if least < 100:
        empty = a if a.text.words < b.text.words else b
        report["relation"] = "unknown"
        report["verdict"]["text"] = ("Quire can't tell. Neither copy has text it can read, so they may be scans or comics." if most < 100 else
                                     f"{(b if empty is a else a).name} is better, because {empty.low} has almost no text. "
                                     "It may be a scan, or damaged.")
        report["verdict"]["better"] = "unsure" if most < 100 else "b" if empty is a else "a"
        return report
    size = _size(a, b)
    whole, piece = (" ".join(c.tokens[0]) for c in sorted((a, b), key=lambda c: -len(c.tokens[0])))
    if size is None and piece not in whole:
        a.seen, b.seen = apart
        report["relation"] = "unknown"
        report["verdict"]["text"] = "Quire can't tell. The text repeats itself so much that Quire can't see which parts of it are in both."
        return report
    size = size or GRAMS[-1]
    ga, gb = set(a.grams(size)), set(b.grams(size))
    usual = max(len(ga & gb) / max(1, len(ga)), len(ga & gb) / max(1, len(gb)))
    if usual < .15:
        same, report["pair"] = _lines_up(a, b)
        report["relation"] = "translation" if same else "language" if _other_language(a, b) else "different" if same is False else "unknown"
        say({"translation": "A different translation or edition: the same things happen in the same order, but in other words.",
             "language": "The copies are in different languages, so Quire can't compare their words.",
             "different": "Hardly any sentence is in both, and they don't tell the same things in the same order.",
             "unknown": "The words differ, and there's too little text to tell why."}[report["relation"]])
    elif usual < .45:
        report["relation"] = "edition"
        say("A different edition: much of the wording has been changed, though many sentences are the same.")
    if usual >= .15:
        # The usual share of matching words differs a lot between a clean and a badly scanned pair.
        inside = max(usual, .15)
        gone = {"a": _missing(a, b, inside, size), "b": _missing(b, a, inside, size)}
        shares = {s: sum(c["words"] for c in chapters if not c["part"]) / max(1, sides[s].text.words) for s, (chapters, _) in gone.items()}
        if min(shares.values()) > .4:  # two volumes with the same introduction or sample chapters
            report["relation"], findings[:] = "different", []
            say("Some of the text is in both, but most of each isn't in the other. They may be two volumes, or collections that overlap.")
        for side, have, lack in (("a", a, b), ("b", b, a)):
            chapters, extras = gone[side]
            whole, some = [c for c in chapters if not c["part"]], [c for c in chapters if c["part"]]
            if whole:
                share = shares[side]
                say(f"{lack.name} lacks {_count(len(whole), 'chapter')} that {have.low} has.", [f"{c['title']} ({_count(c['words'], 'word')})"
                                                                                                for c in whole])
                good[side].append((7 + min(6, 20 * share),
                                   f"it has {'a chapter' if len(whole) == 1 else _count(len(whole), 'chapter')} the other lacks"))
            if some:
                say(f"{lack.name} has only part of {_count(len(some), 'chapter')}, or tells {'it' if len(some) == 1 else 'them'} differently.",
                    [c["title"] for c in some])
                good[side].append((2, f"{_count(len(some), 'chapter')} {'is' if len(some) == 1 else 'are'} fuller"))
            if extras:
                say(f"{lack.name} leaves out some pages around the book itself.", extras)
    if least < .9 * most and report["relation"] not in ("different", "language", "unknown"):
        side, short = ("b", a) if a.text.words < b.text.words else ("a", b)
        say(f"{short.name} is {round(100 - 100 * least / most)}% shorter: {least:,} words against {most:,}." +
            (" The longer one may be a collection of several books." if least < .4 * most else ""))
        if report["relation"] == "translation":
            if least < .7 * most:
                good[side].append((3, "the other is so much shorter that it may be abridged"))
        elif not any(w >= 7 for w, _ in good[side]):
            good[side].append((3, "it has more of the text"))
    if report["relation"] in ("different", "language", "unknown"):  # reading one of them gives no leave to show the other
        a.seen, b.seen = apart
    marks = {s: slips(c, known) for s, c in sides.items()}
    rate = {s: 10_000 * len(m) / max(1, sides[s].text.words) for s, m in marks.items()}
    for s, c in sides.items():
        report[s]["errors"] = {"count": len(marks[s]), "rate": round(rate[s], 1), "examples": _examples(c, marks[s])}
    clean, worse = ("a", "b") if rate["a"] <= rate["b"] else ("b", "a")
    if len(marks[worse]) - len(marks[clean]) >= 3 and rate[worse] >= 2 * rate[clean] and rate[worse] - rate[clean] >= 3:
        shown = [f"{rate[s]:.0f}" if rate[s] >= 1 or not marks[s] else "under 1" for s in (worse, clean)]
        say(f"{sides[worse].name} has more scanning errors: about {shown[0]} in every 10,000 words, against {shown[1]}.")
        good[clean].append((2 + min(4, (rate[worse] - rate[clean]) / 25),
                            f"it has {'far ' if rate[worse] >= 5 * rate[clean] else ''}fewer scanning errors"))
    if a.pictures is not None and b.pictures is not None and report["relation"] != "different":
        side, full, bare = ("a", a, b) if a.pictures >= b.pictures else ("b", b, a)
        if full.pictures - bare.pictures >= max(1, .2 * full.pictures):
            say(f"{bare.name} has {_count(bare.pictures, 'picture') if bare.pictures else 'no pictures'}. {full.name} has {full.pictures:,}.")
            good[side].append((2.5 if not bare.pictures and full.pictures > 2 else 1.5, "it has more pictures" if bare.pictures
                               else "it has the pictures"))
    for side, c, other in (("a", b, a), ("b", a, b)):
        if c.lost:
            say(f"{c.name} shows {_count(c.lost, 'picture')} that {'is' if c.lost == 1 else 'are'} missing from its file.")
            if c.lost > other.lost:
                good[side].append((1.5, "none of its pictures are missing" if not other.lost else "fewer of its pictures are missing"))
        if c.contents is not None and c.text.words > 300:
            poor = c.contents < 2
            broken = not poor and c.dead >= max(2, .2 * c.contents)
            if poor and (other.contents or 0) > 2 or poor and c.text.words > 5000:
                say(f"{c.name} has no table of contents.")
            elif broken:
                say(f"{c.name} has a broken table of contents: {c.dead} of its {c.contents} entries lead nowhere.")
            if (poor or broken) and other.contents and other.contents > 2 and other.dead < max(2, .2 * other.contents):
                good[side].append((1.5, "its table of contents works"))
    if a.kind != b.kind and report["relation"] in ("same", "edition"):
        page = a if a.kind == "pdf" else b
        say(f"{page.name} is a PDF, so its text can't fit itself to the Kindle's screen.")
        good["b" if page is a else "a"].append((1.5, "its text fits itself to the Kindle's screen"))
    report["verdict"] = _verdict(report["relation"], sides, good)
    if report["relation"] == "same" and "pdf" not in (a.kind, b.kind) and .9 * most <= least < .98 * most and not any(
            "lacks" in f["text"] or "leaves out" in f["text"] for f in findings):
        short = a if a.text.words < b.text.words else b
        say(f"{short.name} has {_count(most - least, 'word')} fewer, and Quire can't tell which part of the text they come from.")
        if report["verdict"]["better"] == "equal":
            report["verdict"] = {"better": "unsure", "text": f"Quire can't tell. {short.name} is a little shorter, though no whole chapter "
                                                             "seems to be missing."}
    if not findings and report["verdict"]["better"] == "equal":
        say("Same text, same chapters and no damage that sets one apart.")
    return report


def _verdict(relation: str, sides: dict, good: dict) -> dict:
    total = {s: sum(w for w, _ in g) for s, g in good.items()}
    why = {s: _and([t for _, t in sorted(g, key=lambda x: -x[0])[:3]]) for s, g in good.items()}
    why = {s: re.sub(r"(?<=, )it has |(?<=and )it has ", "", t) if t.startswith("it has ") else t for s, t in why.items()}
    ahead, behind = ("a", "b") if total["a"] >= total["b"] else ("b", "a")
    name = sides[ahead].name
    if relation == "different":
        return {"better": "unsure", "text": "These look like two different books, so neither can stand in for the other."}
    if relation in ("translation", "language"):
        extra = f" {name} is in better shape, though: {why[ahead]}." if total[ahead] - total[behind] >= 1.5 else ""
        return {"better": "unsure", "text": ("They're different translations or editions" if relation == "translation"
                                             else "They're in different languages") +
                ", so which is better is up to you." + extra}
    if total[ahead] < 1:
        if relation == "same":
            return {"better": "equal", "text": "They're equally good. Keep whichever you like."}
        return {"better": "unsure", "text": "Quire can't tell. The wording differs, but neither copy is damaged."}
    if total[ahead] - total[behind] < 1.5 and total[behind]:
        return {"better": "unsure", "text": f"Quire can't tell. For {sides[ahead].low}: {why[ahead]}. For {sides[behind].low}: {why[behind]}."}
    return {"better": ahead, "text": f"{name} is better, because {why[ahead]}." + (f" For {sides[behind].low}: {why[behind]}." if total[behind]
                                                                                   else "")}


# -- changing a book's files -----------------------------------------------------------------

def put(lib, book_id: int, new: list[tuple[Path, str, bool, bool]], drop: set[str], then=None) -> list[str]:
    """Give a book new files as (path, format, locked, made by Quire), and move the ones named in `drop` to the trash.
    A new file also replaces the one of its own format. Returns the trash's tokens. Either all of it happens or none, and that goes
    for then(db, tokens) too, which saves whatever belongs with the change. Not for use inside another transaction."""
    tokens, kept = [], []
    with lib._write:  # until the files are back in place as well, when it fails
        try:
            with lib.tx() as db:
                b, folder = lib.book(book_id), lib.folder(book_id)
                rows = [dict(r) for r in db.execute("SELECT * FROM files WHERE book=?", (book_id,))]
                old = [r for r in rows if r["format"] in drop | {n[1] for n in new}]
                if len(old) == len(rows) and not new:
                    raise QuireError("A book needs at least one file.")
                for r in old:
                    token = f"file-{book_id}-{time.time_ns()}"
                    while (lib.trash / token).exists():
                        token = f"file-{book_id}-{time.time_ns()}"
                    (lib.trash / token).mkdir()
                    tokens.append(token)
                    record = {"kind": "file", "uuid": b["uuid"], "title": b["title"], "authors": b["authors"], "files": [r]}
                    (lib.trash / token / "book.json").write_text(json.dumps(record), encoding="utf-8")
                    if (folder / r["name"]).is_file():
                        shutil.copyfile(folder / r["name"], lib.trash / token / r["name"])
                    kept.append((lib.trash / token / r["name"], folder / r["name"]))
                    db.execute("DELETE FROM files WHERE book=? AND format=?", (book_id, r["format"]))
                for path, fmt, drm, made in new:
                    lib.add_format(book_id, path, fmt, drm, made)
                if then:
                    then(db, tokens)
        except BaseException as e:
            safe = True
            for spare, place in kept:  # the catalogue goes back by itself, the files don't
                try:
                    if spare.is_file() and (not place.is_file() or sha256_file(place) != sha256_file(spare)):
                        os.replace(spare, place)  # moved, since the disk may be full
                except OSError:
                    safe = False
            for token in tokens if safe else ():
                shutil.rmtree(lib.trash / token, ignore_errors=True)
            if isinstance(e, (OSError, sqlite3.Error)):
                why = getattr(e, "strerror", None) or e
                raise QuireError(f"The files couldn't be changed ({why}). " + (
                    "Nothing was lost." if safe else "The old file is in Quire's trash.")) from e
            raise
    names = {f["name"] for f in lib.book(book_id)["formats"]}
    for _, place in kept:
        if place.name not in names:
            try:
                place.unlink(missing_ok=True)
            except OSError:
                pass  # open in another program; it's in the trash as well
    return tokens


def put_back(lib, book_id: int, tokens: list[str], added: dict[str, str], then=None) -> list[str]:
    """Undo put(). `added` is {format: checksum} of what it added, which goes to the trash instead. Returns those tokens."""
    rows = lib.db.execute("SELECT format, sha256, made FROM files WHERE book=?", (book_id,)).fetchall()
    have = {r[0]: r[1] for r in rows}
    if any(have.get(fmt) != digest for fmt, digest in added.items()):
        raise QuireError("This book's file has changed since then, so this can't be undone any more. The old file is still in Quire's trash.")
    files = []
    for token in tokens:
        try:
            row = json.loads((lib.trash / token / "book.json").read_text(encoding="utf-8"))["files"][0]
        except (OSError, ValueError, KeyError) as e:
            raise QuireError("The old file is no longer in Quire's trash, so this can't be undone.") from e
        if not (lib.trash / token / row["name"]).is_file():
            raise QuireError("The old file is no longer in Quire's trash, so this can't be undone.")
        files.append((lib.trash / token / row["name"], row["format"], bool(row["drm"]), bool(row["made"])))
    # What Quire has made since then was made from the file that goes away now.
    out = put(lib, book_id, files, set(added) | {r[0] for r in rows if r[2]}, then)
    for token in tokens:
        shutil.rmtree(lib.trash / token, ignore_errors=True)
    return out


def digests(lib, book_id: int, fmts) -> dict[str, str]:
    return {f: d for f, d in lib.db.execute("SELECT format, sha256 FROM files WHERE book=?", (book_id,)) if f in fmts}


def on_kindle(lib, book_id: int) -> bool:
    """Whether the book has been on a Kindle, as far as Quire knows without asking one."""
    return bool(lib.kindle(book_id)) or bool(lib.db.execute("SELECT 1 FROM clippings WHERE book=? LIMIT 1", (book_id,)).fetchone())


AGAIN = ("Your Kindle keeps its old copy until you send the book again. Sending it replaces that copy, and highlights in it can disappear "
         "from the Kindle. Quire keeps the ones it has saved, so sync first.")


# -- files chosen from the computer ------------------------------------------------------------

class Chosen:
    """Files the person picked, kept until they decide or Quire closes."""

    def __init__(self, folder: Path):
        self.folder, self.files = folder, {}

    def take(self, upload) -> tuple[str, Path, str]:
        """(token, path, its name) of an uploaded file."""
        import uuid
        name = os.path.basename((upload.filename or "").replace("\\", "/")) if upload else ""
        if not name:
            raise QuireError("Choose a file first.")
        token = uuid.uuid4().hex
        place = self.folder / f"copy-{token}"
        place.mkdir(parents=True)
        path = place / f"book.{re.sub(r'[^A-Za-z0-9]', '', Path(name).suffix)[:8] or 'bin'}"
        upload.save(path)
        for old in list(self.files)[:-3]:  # someone trying many files shouldn't fill the disk
            self.drop(old)
        self.files[token] = (path, name)
        return token, path, name

    def get(self, token: str) -> tuple[Path, str]:
        found = self.files.get(token)
        if not found or not found[0].is_file():
            raise QuireError("That file has been put away. Choose it again.")
        return found

    def drop(self, token: str) -> None:
        if found := self.files.pop(token, None):
            shutil.rmtree(found[0].parent, ignore_errors=True)
