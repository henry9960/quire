"""What do my books say about this? Type a thought and get the passages themselves, from every book in the library."""
from __future__ import annotations

import re
import sqlite3
import unicodedata
from html import escape

from flask import request

from ..booktext import CJK
from ..clippings import Clipping, paired
from ..sidecar import letters
from ..small import AUTHOR
from ..util import QuireError, match_key
from . import Idea
from ._finding import Reached, own_words, reading

STRIDE = 1 << 24  # a passage's row is its book times this, plus its number, so that one book's rows lie together
TOKENS = "tokenize=\"porter unicode61 remove_diacritics 2\""
SHORT, LONG = 450, 1400  # letters: shorter paragraphs are joined, longer ones divided
SEVERAL, EACH = 5000, 30
CSS = """p.by, p.from { text-indent: 0; font-size: .85em; } p.from { margin: .4em 0 2em; font-style: italic; }
p.own { text-indent: 0; margin: 0 0 .5em; }"""
QUOTED = re.compile("[\"\u201c\u201d\u201e\u00ab\u00bb]([^\"\u201c\u201d\u201e\u00ab\u00bb]+)[\"\u201c\u201d\u00ab\u00bb]")
RUN = re.compile(f"(?:{CJK.pattern})+")
KANA = re.compile("[\u3040-\u309f]+")
STOP = frozenset("""
a about above after again against all also am an and any are aren as at be because been before being below between both but by can cannot
could couldn did didn do does doesn doing don down during each else ever few for from further get gets had hadn has hasn have haven having
he her here hers herself him himself his how i if in into is isn it its itself just let like ll make makes many may me might mine more most
much must my myself no nor not now of off on once one only or other our ours ourselves out over own re really same say says shall she should
shouldn so some something such than that the their theirs them themselves then there these they thing things this those though through to
too under until up upon us ve very was wasn we were weren what when where which while who whom whose why will with without won would wouldn
yes yet you your yours yourself yourselves""".split())


def weight(text: str) -> int:
    return len(text) + 2 * len(CJK.findall(text))  # a Chinese or Japanese letter says about as much as three of ours


def divided(text: str) -> list[str]:
    """A very long paragraph, such as a page of a PDF, in parts that end with a sentence where possible."""
    size = LONG // 2 if weight(text) < 2 * len(text) else LONG // 6
    out = []
    while len(text) > 2 * size:
        ends = [m.end() for m in re.finditer("[.!?\u2026][\"\u201d\u2019')]*\\s|[\u3002\uff01\uff1f][\u300d\u300f]*", text[:2 * size])]
        cut = next((e for e in ends if e >= size), None) or text.rfind(" ", size, 2 * size) + 1 or 2 * size
        out.append(text[:cut].strip())
        text = text[cut:]
    return [*out, text.strip()]


def pieces(text) -> list[tuple]:
    """(first passage, last passage, chapter, percent, text) for the whole book: short paragraphs together, never across chapters."""
    own, starts = own_words(text), {c.start: c.title for c in text.chapters}
    chapter, out, held, size = getattr(text.chapter(own.start), "title", ""), [], [], 0

    def close():
        nonlocal size
        if held:
            words = "\n".join(text.passages[n].text for n in held)
            out.append((held[0], held[-1], chapter, text.percent(held[0]), words))
        held.clear()
        size = 0
    for n in own:
        p = text.passages[n]
        if n in starts or p.kind[:1] == "h" and any(text.passages[m].kind[:1] != "h" for m in held):
            close()
            chapter = starts.get(n, chapter)
        if p.kind[:1] == "h" and match_key(p.text) == match_key(chapter):
            continue  # it's named under each passage
        much = weight(p.text)
        if size >= SHORT or held and size + much > LONG:
            close()
        if much > LONG:
            out += [(n, n, chapter, text.percent(n), part) for part in divided(p.text)]
            continue
        held.append(n)
        size += much
    close()
    return [(a, b, c, p, re.sub(r"[\x00-\x09\x0b-\x1f]", " ", t)) for a, b, c, p, t in out if any(x.isalnum() for x in t)]


def pairs(text: str) -> str:
    """Chinese, Japanese and Korean as overlapping pairs of letters, since nothing marks where their words end."""
    return " ".join(" ".join([*(r[i:i + 2] for i in range(len(r) - 1)), r[-1]]) for r in RUN.findall(text))


def plain_words(text: str) -> list[str]:
    return "".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in text).split()


class Term:
    """One word or phrase to look for. `ask` is safe in a search: nothing a person types reaches it but letters and numbers."""

    def __init__(self, text: str):
        self.text = " ".join(plain_words(text))
        if CJK.search(self.text):
            self.text = "".join(self.text.split())
            two = [self.text[i:i + 2] for i in range(len(self.text) - 1)]
            self.ask, self.dense = f'grams : "{" ".join(two)}"' if two else f'grams : "{self.text}" *', True
        else:
            self.ask, self.dense = f'text : "{self.text}"', False


def understood(thought: str) -> tuple[list[Term], list[Term]]:
    """(phrases that must be there, words that should be)."""
    thought = unicodedata.normalize("NFC", thought)[:500]
    phrases = [t for m in QUOTED.finditer(thought) for t in _runs(m[1], whole=True)]
    rest = QUOTED.sub(" ", thought).replace("\u2019", "'")
    words = [w for w in rest.split() if w.strip(".,;:!?()'").casefold().split("'")[0] not in STOP]
    words = [t for w in (words if words or phrases else rest.split()) for t in _runs(re.sub(r"'(s|re|ve|ll|d|m|t)\b", "", w))]
    return phrases[:8], list({t.text.casefold(): t for t in words}.values())[:24]


def _runs(text: str, whole: bool = False) -> list[Term]:
    out = [] if whole and plain_words(RUN.sub(" ", text)) else [w for w in plain_words(RUN.sub(" ", text))]
    if whole and plain_words(RUN.sub(" ", text)):
        out = [" ".join(plain_words(RUN.sub(" ", text)))]
    for run in RUN.findall(text):
        parts = [run] if whole else [p for p in KANA.split(run) if p] or [run]  # the endings between Japanese words say little
        for p in parts:
            out += [p] if whole or len(p) < 3 or re.fullmatch("[\u30a0-\u30ff]+", p) else [p[i:i + 2] for i in range(len(p) - 1)]
    return [Term(w) for w in out]


class Passages(Idea):
    key, group = "passages", "Finding and choosing"
    label = "What do my books say about this?"
    what = "Type a thought and get the passages about it from every book you own."
    off = "Off: there's no page for searching inside your books."
    default = studies = True

    def __init__(self, service):
        super().__init__(service)
        self.reached = Reached(service)
        with self.lib.tx() as db:
            db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS passages_text USING fts5(text, grams, first UNINDEXED, last UNINDEXED, "
                       f"chapter UNINDEXED, percent UNINDEXED, {TOKENS})")
            db.execute("CREATE TRIGGER IF NOT EXISTS passages_gone AFTER DELETE ON books BEGIN "
                       f"DELETE FROM passages_text WHERE rowid BETWEEN OLD.id*{STRIDE} AND OLD.id*{STRIDE}+{STRIDE - 1}; END")

    def routes(self):
        return [("GET", "/search", self.search), ("GET", "/reading", lambda: {"reading": reading(self)}), ("POST", "/send", self.send)]

    def study(self, book_id, text):
        rows = [(book_id * STRIDE + i, t, pairs(t), a, b, c, p) for i, (a, b, c, p, t) in enumerate(pieces(text)[:STRIDE])]
        with self.lib.tx() as db:
            db.execute("DELETE FROM passages_text WHERE rowid BETWEEN ? AND ?", (book_id * STRIDE, book_id * STRIDE + STRIDE - 1))
        for i in range(0, len(rows), 2000):  # a long book in several goes, so that nothing else waits for it
            with self.lib.tx() as db:
                if not db.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
                    return
                db.executemany("INSERT INTO passages_text(rowid,text,grams,first,last,chapter,percent) VALUES(?,?,?,?,?,?,?)", rows[i:i + 2000])

    # -- searching ---------------------------------------------------------------------------
    def search(self):
        """The best passages, by book. `book` asks for more from one, and `later` for those the person hasn't read up to."""
        thought, only = request.args.get("q", ""), request.args.get("book", type=int)
        phrases, words = understood(thought)
        if not phrases and not words:
            raise QuireError("Type a few words to look for.")
        hits = self.ranked(phrases, words, only)
        books = {b["id"]: b for b in self.lib.rows({i // STRIDE for i, *_ in hits})}
        later, found = request.args.get("later") == "1", {}
        for i, score, parts, row in hits:
            b = books.get(i // STRIDE)
            if b is None:
                continue
            if b["id"] not in found:
                last, state = self.reached.last(b)
                found[b["id"]] = {"id": b["id"], "title": b["title"], "authors": b["authors"], "cover": b["cover"], "modified": b["modified"],
                                  "state": state, "last": last, "hits": [], "more": 0, "later": 0}
            to = found[b["id"]]
            ahead = to["last"] is not None and row["last"] > to["last"]
            if ahead and not later:
                to["later"] += 1
            elif ahead == later and (only or len(to["hits"]) < 3):
                to["hits"].append({"id": i, "parts": parts, "chapter": row["chapter"], "percent": row["percent"]})
            elif ahead == later:
                to["more"] += 1
        out = list(found.values())[:40]
        for b in out:
            del b["last"]
        # A book with only later passages gives nothing away, but goes after those with something to read.
        return {"q": thought, "books": sorted(out, key=lambda b: not b["hits"]), "reading": reading(self)}

    def ranked(self, phrases: list[Term], words: list[Term], only: int | None = None) -> list[tuple]:
        """[(row number, score, [[text, marked], ...], row)], best first."""
        db, area = self.lib.db, (only * STRIDE, only * STRIDE + STRIDE - 1) if only else (0, 1 << 62)
        must = " AND ".join(t.ask for t in phrases)
        asks = [must] if must else [" AND ".join(t.ask for t in words)] * (len(words) > 1) + [" OR ".join(f"({t.ask})" for t in words)]
        ranks: dict[int, float] = {}
        for ask in asks:
            for i, rank in db.execute("SELECT rowid, rank FROM passages_text WHERE passages_text MATCH ? AND rowid BETWEEN ? AND ? "
                                      "ORDER BY rank LIMIT ?", (ask, *area, SEVERAL)):
                ranks.setdefault(i, -rank)
        per, chosen = {}, []
        for i in ranks:  # the best of each book, so that a long one can't hide the others
            per[i // STRIDE] = per.get(i // STRIDE, 0) + 1
            if per[i // STRIDE] <= (2 * EACH if only else EACH):
                chosen.append(i)
        chosen = chosen[:1500]
        rows = {}
        for some in (chosen[n:n + 500] for n in range(0, len(chosen), 500)):
            rows |= {r["rowid"]: r for r in db.execute("SELECT rowid, text, last, chapter, percent FROM passages_text "
                                                       f"WHERE rowid IN ({','.join('?' * len(some))})", some)}
        if not rows:
            return []
        terms = phrases + words
        spots, best, out = where({i: r["text"] for i, r in rows.items()}, terms), max(ranks.values()) or 1, []
        for i, found in spots.items():
            held = {t: s for t, s in found.items() if t >= len(phrases)}
            cover = len(held) / len(words) if words else 1
            score = 10 * cover + 3 * closeness(held) + ranks[i] / best
            out.append((i, score, cover, found))
        top = max((c for _, _, c, _ in out), default=0)
        out = [x for x in out if phrases or x[2] >= .6 * top and (len(words) < 3 or len(x[3]) > 1 or top <= 1 / len(words))]
        out.sort(key=lambda x: (-x[1], x[0]))
        return [(i, score, marked(rows[i]["text"], [s for spans in found.values() for s in spans]), rows[i]) for i, score, _, found in out]

    # -- on the Kindle ------------------------------------------------------------------------
    def send(self):
        d = request.get_json(silent=True) or {}
        ids, thought = d.get("ids"), " ".join(str(d.get("q") or "").split())
        if not isinstance(ids, list) or not ids or not all(type(i) is int and 0 < i < 1 << 62 for i in ids):
            raise QuireError("Tick at least one passage first.")
        rows = {}
        for i in dict.fromkeys(ids[:300]):
            if r := self.lib.db.execute("SELECT text, chapter, percent FROM passages_text WHERE rowid=?", (i,)).fetchone():
                rows.setdefault(i // STRIDE, {})[i] = r
        books = {b["id"]: b for b in self.lib.rows(rows)}
        if not books:
            raise QuireError("Those passages have gone. Search again.")
        if len(thought) > 70:
            thought = thought[:70].rsplit(" ", 1)[0] + "\u2026"
        title = f"My books on {thought or 'this'}"
        pages = [("", f"<h1>{escape(title)}</h1><p class='plain'>Passages from {_count(len(books), 'book')} of yours.</p>")]
        for book_id in (b for b in rows if b in books):
            b = books[book_id]
            by = f"<p class='by'>{escape(', '.join(b['authors']))}</p>" if b["authors"] else ""
            pages.append((b["title"], f"<h2>{escape(b['title'])}</h2>{by}" + "".join(
                "".join(f"<p class='own'>{escape(line)}</p>" for line in r["text"].split("\n"))
                + f"<p class='from'>{escape(place(r))}</p>" for _, r in sorted(rows[book_id].items()))))
        self.service.small.make(self.key, f"{thought.casefold()}", title, pages, 
                                {"books": {b: "".join(letters(r["text"]) for _, r in sorted(rows[b].items())) for b in rows if b in books}}, css=CSS)
        return self.service.small.send_now() or {"title": title}

    def answered(self, small, answers, sync):
        """A highlight made in a book of passages belongs with the book the passage came from. One that fits several of them, or none,
        is kept under the small book's own name."""
        # A note may come in later than the highlight it is on.
        before = self.lib.db.execute("SELECT kind, text, location, made FROM small_answers WHERE small=?", (small.id,)).fetchall()
        rows = [{"id": -1 - n, "page": "", **dict(r)} for n, r in enumerate(before)]
        rows += [{"id": n, "kind": a.kind, "text": a.text, "location": a.location, "page": a.page, "made": a.made} for n, a in enumerate(answers)]
        filed, kept = [], []
        for m in paired(rows):
            new = [(kind, text) for kind, text, n in (("highlight", m["text"], m["id"]), ("note", m["note"], m["note_id"])) if text and n is not None and n >= 0]
            book = self._source(small, m["text"]) if new else None
            if book:
                heading = book["title"], book["authors"][0] if book["authors"] else ""
                filed += [(Clipping(*heading, kind, "", "", m["made"], text), book["id"]) for kind, text in new]
            else:
                kept += [Clipping(small.title, AUTHOR, kind, m["page"], m["location"], m["made"], text) for kind, text in new]
        if n := self.lib.add_clippings([c for c, _ in filed]):
            rest = "is now with the book it" if n == 1 else "are now with the books they"
            sync.say(f"{_count(n, 'highlight or note')} from {small.title} {rest} came from.")
        with self.lib.tx() as db:  # another book may have the same title and author
            db.executemany("UPDATE clippings SET book=? WHERE key=?", [(book_id, c.key) for c, book_id in filed])
        if n := self.lib.add_clippings(kept):
            sync.say(f"{_count(n, 'highlight or note')} couldn't be matched to one book, so look under {small.title} in Highlights.")

    def _source(self, small, text: str) -> dict | None:
        """The one book whose passages in this small book hold these words."""
        want, held = letters(text).casefold(), {b: t.casefold() for b, t in small.data["books"].items()}
        for size in (len(want), 30):  # the end may run on into the next passage
            found = [b for b, t in held.items() if len(want) >= max(size, 4) and want[:size] in t]
            if found:
                try:
                    return self.lib.book(int(found[0])) if len(found) == 1 else None
                except QuireError:
                    return None  # it has gone meanwhile
        return None


def _count(n: int, one: str) -> str:
    return f"{n} {one}" if n == 1 else f"{n} {one.replace(' or note', 's and note')}s"


def place(row) -> str:
    """'The well, 41% in'"""
    return ", ".join(filter(None, [row["chapter"], f"{int(row['percent'])}% in"]))


def where(texts: dict[int, str], terms: list[Term]) -> dict[int, dict[int, list[tuple]]]:
    """{row: {number of the term: [(start, end)]}}. A small index of just these passages finds words with other endings too."""
    out: dict[int, dict] = {i: {} for i in texts}
    db = sqlite3.connect(":memory:")
    try:
        db.execute(f"CREATE VIRTUAL TABLE t USING fts5(text, {TOKENS})")
        db.executemany("INSERT INTO t(rowid, text) VALUES(?,?)", texts.items())
        for n, term in enumerate(terms):
            if term.dense:
                for i, text in texts.items():
                    if spans := [m.span() for m in re.finditer(re.escape(term.text), text)]:
                        out[i][n] = spans
                continue
            for i, shown in db.execute("SELECT rowid, highlight(t, 0, char(2), char(3)) FROM t WHERE t MATCH ?", (term.ask,)):
                at, spans = 0, []
                for part in re.split("(\x02[^\x03]*\x03)", shown):
                    size = len(part) - 2 if part[:1] == "\x02" else len(part)
                    if part[:1] == "\x02":
                        spans.append((at, at + size))
                    at += size
                out[i][n] = spans
    finally:
        db.close()
    return out


def closeness(found: dict[int, list[tuple]]) -> float:
    """1 when the words stand side by side, near 0 when they are far apart."""
    if len(found) < 2:
        return 0
    spots = sorted((a, b, t) for t, spans in found.items() for a, b in spans)
    have, first, best = {}, 0, None
    for a, b, t in spots:
        have[t] = have.get(t, 0) + 1
        while have[spots[first][2]] > 1:
            have[spots[first][2]] -= 1
            first += 1
        if len(have) == len(found):
            best = min(best or 1 << 60, b - spots[first][0])
    least = sum(min(b - a for a, b in spans) for spans in found.values()) + len(found) - 1
    return min(1.0, least / max(1, best))


def marked(text: str, spans: list[tuple]) -> list[list]:
    """The text in parts, [words, whether they were looked for]."""
    out, at = [], 0
    for a, b in sorted(spans):
        a = max(a, at)
        if b <= a:
            continue
        if a > at:
            out.append([text[at:a], False])
        if a == at and out and out[-1][1]:
            out[-1][0] += text[a:b]
        else:
            out.append([text[a:b], True])
        at = b
    return [*out, [text[at:], False]] if at < len(text) else out
