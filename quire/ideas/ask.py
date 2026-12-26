"""Ask in the margin: a note that starts with "?" is a question, answered from the part of the book they've read."""
from __future__ import annotations

import json
import re
from html import escape

from ..booktext import CJK, WORD
from ..util import QuireError
from . import Idea
from ._margin import asks, letter, marked_at, pattern, quoted, reached, sentence, small_book, uses, where
from ._names import Cast, title_before

KEPT = 60    # answers in one small book
THIS = re.compile(r"(this|that|he|she|it|they|him|her|them|these|those|this (person|man|woman|one|guy|place|word|thing)"
                  r"|(this|he|she|it) again|again)?", re.I)
ASKED = re.compile(r"(?:(who)|(what|where|when)|(find))(?:['’]?s|\s+is|\s+are|\s+was|\s+were)?\b\s*(.*)", re.I | re.S)


class Ask(Idea):
    key, group = "ask", "While you read"
    label = "Ask in the margin"
    what = "Highlight something and add a note such as “? who is this”. The next sync brings an answer from the pages before it."
    off = "Off: a note that starts with a question mark is a note like any other."
    unproven = "Not yet tried on a real Kindle."
    # An empty answer: an older version of a note that was changed.
    schema = """CREATE TABLE IF NOT EXISTS asked(note INTEGER PRIMARY KEY,
        book INTEGER NOT NULL REFERENCES books(id) ON DELETE CASCADE, answer TEXT NOT NULL)"""

    def routes(self):
        return [("GET", "/<int:book_id>", lambda book_id: {"answers": self.answers(book_id)})]

    def extra(self, books):
        found = dict(self.lib.db.execute("SELECT book, count(*) FROM asked WHERE answer<>'' GROUP BY book").fetchall())
        return {b["id"]: found[b["id"]] for b in books if b["id"] in found}

    def answers(self, book_id: int) -> list[dict]:
        """Newest first."""
        rows = self.lib.db.execute("SELECT note, answer FROM asked WHERE book=? AND answer<>'' ORDER BY note DESC", (book_id,))
        return [{"note": r[0], **json.loads(r[1])} for r in rows]

    def synced(self, sync):
        left = [r for r in self.lib.db.execute("SELECT id, book, text FROM clippings WHERE book IS NOT NULL AND kind='note' "
                                               "AND substr(ltrim(text), 1, 1) IN ('?', '？') AND id NOT IN (SELECT note FROM asked)") if asks(r[2])]
        for book_id in dict.fromkeys(r[1] for r in left):
            try:
                self.answer_book(book_id, {r[0] for r in left if r[1] == book_id}, sync)
            except QuireError as e:
                sync.say(str(e))

    def answer_book(self, book_id: int, notes: set[int], sync) -> None:
        book = self.lib.book(book_id)
        try:
            text, here = self.service.text(book_id), reached(self.service, book_id)
        except QuireError:   # locked, or a format Quire can't open
            text = here = None
        guess = self.service.here(book_id) if text and not here else None
        cast = None
        new = {}
        for m in self.service.highlights(book_id):
            if m["note_id"] not in notes:
                continue
            kind, words = question(m["note"], m["text"])
            if kind == "who" and text and cast is None:
                cast = Cast(text)
            new[m["note_id"]] = {"question": m["note"].strip(), "marked": m["text"], **self.answer(text, cast, here, m, kind, words, guess)}
        if new:
            both = [new[n] for n in sorted(new, reverse=True)] + self.answers(book_id)
            small = small_book(self.service, self.key, book, "Your questions about", pages(book, both[:KEPT]), {"book": book_id})
            sync.say(f"{'An answer is' if len(new) == 1 else f'{len(new)} answers are'} on the way to your Kindle, in {small.title}.")
        with self.lib.tx() as db:
            db.executemany("INSERT OR IGNORE INTO asked VALUES(?,?,?)",
                           [(n, book_id, json.dumps(new[n], ensure_ascii=False) if n in new else "") for n in notes])

    def answer(self, text, cast, here, mark: dict, kind: str, words: str, guess: int | None = None) -> dict:
        """{title, lead, quotes: [[where from, words]]}, from nothing later than the highlight or the page they had open.
        `guess` is the passage that page may start in, when `here` isn't known. It isn't enough to go by alone."""
        short = words if len(words) <= 60 else words[:60].rsplit(" ", 1)[0] + "…"
        title = {"who": f"Who is {short}", "find": f"Find {short}"}.get(kind, short) if words else mark["note"].strip()
        said = lambda lead, quotes=(): {"title": title, "lead": lead, "quotes": [list(q) for q in quotes]}  # noqa: E731
        if text is None:
            return said("Quire can't read this book's text, so it can't look anything up in it.")
        if not words:
            return said("There were no words to look up. Highlight a name or a word and put the note on that.")
        at = self.place(text, mark, here)
        limits = [p for p in (at, here or (at and guess is not None and (guess, 0))) if p]
        lost = "Quire couldn't tell where in the book this is, so it didn't look, in case the answer gave something away."
        if not limits:
            return said(lost)
        end = min(limits)
        if kind == "who" and (found := self.who(text, cast, end, words, (at[0], at[1] + len(mark["text"])) if end == at else end)):
            return {**said(""), **found}
        found = uses(text, pattern(words), end) if pattern(words) else []
        places = list({(n, sentence(text, n, a, end)): None for n, a, _ in found})
        if not places and kind == "find":   # not side by side, but in one sentence
            places = together(text, words, end)
        if not places and not here and text.find(mark["text"], 100).start > at[0]:   # it comes up again, and either could be the one
            return said(lost)
        if not places:
            return said(f"“{short}” doesn't come up anywhere before this." + (
                " For a longer passage, highlight only the name or word you want." if len(WORD.findall(words)) > 4 else ""))
        rows = [(where(text, n), s) for n, s in places]
        most = 8 if kind == "find" else 6
        count = f"{len(rows)} earlier {'sentence' if len(rows) == 1 else 'sentences'}"
        verb = "has" if len(rows) == 1 else "have"
        if len(rows) <= most:
            return said(f"{count} {verb} this.", rows)
        half = most // 2
        return said(f"{count} {verb} this. Here are the first {half} and the latest {half}.", rows[:half] + rows[-half:])

    @staticmethod
    def place(text, mark: dict, here) -> tuple[int, int] | None:
        """Where the highlight begins."""
        spot = marked_at(text, mark["text"], mark["percent"], here) if mark["passage"] is not None else None
        return (spot.start, letter(text.passages[spot.start].text, spot.offset)) if spot else None

    @staticmethod
    def who(text, cast, end, words: str, known) -> dict | None:
        """The sentences that brought someone in, and the latest one before this. None when the words hold nobody they've met.
        `known` takes in the highlight itself, which may use a name for the first time."""
        people, named = cast.people(known), []
        # A name typed on a Kindle may lack its capital. In anything longer, "the rose" isn't Rose.
        loose = re.I if (words.islower() or words.isupper()) and len(WORD.findall(words)) < 4 else 0
        for f, person in people.items():
            for m in re.finditer(rf"(?<!\w){r'\W+'.join(map(re.escape, f.names))}(?!\w)", words, loose):
                title, titles = title_before(words, m.start()), {g.title for g in person} - {""}
                if not title or not titles or title in titles:   # Mr Pell isn't Mrs Pell
                    named.append((m.start(), m.end(), person))
        # Nor is Anna Pell every other Pell.
        whole = [(a, b, p) for a, b, p in named if not any(c <= a and b <= d and d - c > b - a for c, d, _ in named)]
        found = list(dict.fromkeys(p for _, _, p in sorted(whole, key=lambda w: w[0])))[:3]
        quotes, names = [], []
        for person in found:
            first = cast.introduced(person, end)
            rows = [(where(text, n), s) for n, s in first]
            last = next((m for m in reversed(cast.met(person, end))), None)
            if last and not any(n == last.n for n, _ in first):
                s = sentence(text, last.n, last.start, end)
                rows.append((f"{where(text, last.n)}, the latest before this", s))
            if rows:
                quotes += rows
                names.append(cast.named(tuple(f for f in person if cast.met((f,), end))))
        if not quotes:
            return None
        return {"title": f"Who is {' and '.join(names)}", "lead": "How the book brought them in, in its own words." if len(names) > 1 else
                f"How the book brought {names[0]} in, and where they last came up.", "quotes": [list(q) for q in quotes]}


def question(note: str, marked: str) -> tuple[str, str]:
    """(who, find or what, the words it's about). The words are the highlighted ones unless the note names some."""
    said = note.strip().lstrip("?？ ").strip().rstrip("?？. ").strip()
    marked = " ".join(marked.split()).strip(" .,;:!?\"'“”‘’()[]—–-")
    m = ASKED.fullmatch(said)
    if not m:
        return "what", marked
    rest = m.group(4).strip(" \"'“”‘’")
    if m.group(3):
        return "find", rest or marked
    return "who" if m.group(1) else "what", marked if THIS.fullmatch(rest) else rest


def together(text, words: str, end) -> list[tuple[int, str]]:
    """Sentences that have all of these words, in any order."""
    each = [pattern(w) for w in WORD.findall(words)]
    if len(each) < 2 or CJK.search(words):
        return []
    out = {}
    for n, a, _ in uses(text, max(each, key=lambda p: len(p.pattern)), end):
        said = sentence(text, n, a, end, 1000)
        if all(p.search(said) for p in each):
            out[n, sentence(text, n, a, end)] = None
    return list(out)


def pages(book: dict, answers: list[dict]) -> list[tuple[str, str]]:
    out = []
    for i, a in enumerate(answers):
        top = f"<h1>Your questions about {escape(book['title'])}</h1><p>Answered from the pages before each one, newest first.</p>" if not i else ""
        marked = f"marked “{escape(a['marked'][:300])}” and " if a["marked"] else ""
        out.append((a["title"][:90], f"{top}<h2>{escape(a['title'])}</h2><p>You {marked}wrote “{escape(a['question'][:300])}”</p>"
                    f"<p>{escape(a['lead'])}</p>{quoted(a['quotes'])}"))
    return out
