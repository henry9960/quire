"""Words that come back: a word highlighted in one book is explained by its old sentence when a later book uses it."""
from __future__ import annotations

import re
from html import escape

from ..booktext import CJK, WORD, count_words
from ..util import QuireError, language_tag
from . import Idea
from ._margin import Margin, asks, heading, pattern, reached, sentence, uses

EDGES = " \t\n.,;:!?…\"'“”‘’«»()[]{}—–-*。、！？「」『』"


class Words(Idea):
    key, group = "words", "While you read"
    label = "Words that come back"
    what = "Highlight a word, and the next book you send that uses it links it to the sentence where you first met it."
    off = "Off: a highlighted word stays an ordinary highlight."
    unproven = "Not yet tried on a real Kindle."
    schema = """CREATE TABLE IF NOT EXISTS words(id INTEGER PRIMARY KEY, word TEXT NOT NULL, same TEXT NOT NULL UNIQUE,
        language TEXT NOT NULL, book INTEGER REFERENCES books(id) ON DELETE SET NULL, title TEXT NOT NULL,
        sentence TEXT NOT NULL, meaning TEXT NOT NULL DEFAULT '', removed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS words_seen(clip INTEGER PRIMARY KEY)"""

    def routes(self):
        return [("GET", "", lambda: {"words": self.all()}), ("PUT", "/<int:word_id>", self.change)]

    def all(self) -> list[dict]:
        rows = self.lib.db.execute("SELECT id,word,language,book,title,sentence,meaning FROM words WHERE removed=0 ORDER BY id DESC")
        return [dict(r) for r in rows]

    def change(self, word_id: int):
        """Write what a word means to you, or take it off the list and put it back."""
        from flask import request
        d = request.get_json(silent=True) or {}
        with self.lib.tx() as db:
            if "meaning" in d:
                db.execute("UPDATE words SET meaning=? WHERE id=?", (" ".join(str(d["meaning"] or "").split())[:500], word_id))
            if "removed" in d:
                db.execute("UPDATE words SET removed=? WHERE id=?", (d["removed"] is True, word_id))
        return {"words": self.all()}

    # -- keeping them ----------------------------------------------------------------------
    def turned(self, on):
        if on:
            self.look()

    def synced(self, sync):
        self.look()

    def look(self) -> None:
        if self.unseen():
            self.service.jobs.start("ideas", "words", "Keeping the words you marked", 0, self.gather)

    def unseen(self) -> dict[int, set[int]]:
        """{book: highlights not looked at yet}."""
        out: dict[int, set[int]] = {}
        for clip, book in self.lib.db.execute("SELECT id, book FROM clippings WHERE book IS NOT NULL AND kind='highlight' "
                                              "AND length(text) BETWEEN 1 AND 60 AND id NOT IN (SELECT clip FROM words_seen)"):
            out.setdefault(book, set()).add(clip)
        return out

    def gather(self, job) -> None:
        for book_id, clips in self.unseen().items():
            job.check()
            found = []
            try:
                book, text = self.lib.book(book_id), None
                try:
                    text = self.service.text(book_id)
                except QuireError:   # locked: the word is kept, without its sentence
                    pass
                marks = self.service.highlights(book_id)
                top = max((m["at"][1] for m in marks), default=0) or 1
                place = self.lib.kindle(book_id) or {}
                reach = max(place.get("furthest") or 0, place.get("percent") or 0) or 100
                here = ((len(text.passages), 0) if book["status"] == "read" else reached(self.service, book_id)) if text else None
                for m in marks:
                    word = " ".join(m["text"].strip(EDGES).split())
                    if m["id"] not in clips or not WORD.search(word) or count_words(word) > 3 or asks(m["note"]):
                        continue   # the last is a question for Ask in the margin
                    said = self.sentence(text, word, m["at"][0] / top * reach, book, here) if text else ""
                    if said is not None:
                        found.append((word, said))
            except QuireError:   # deleted meanwhile
                found = []
            with self.lib.tx() as db:
                for word, said in found:
                    db.execute("INSERT INTO words(word,same,language,book,title,sentence) VALUES(?,?,?,?,?,?) ON CONFLICT(same) DO UPDATE SET "
                               "removed=0, book=excluded.book, title=excluded.title, sentence=excluded.sentence WHERE removed=1",
                               (word, word.casefold(), language_tag(book.get("language") or "")[:2].lower(), book_id, book["title"], said))
                db.executemany("INSERT OR IGNORE INTO words_seen VALUES(?)", [(c,) for c in clips])

    @staticmethod
    def sentence(text, word: str, near: float, book: dict, here) -> str | None:
        """Where they met it. "" when that can't be found, and None for a name, which would mean nothing in another book."""
        found = uses(text, pattern(word, bend=False))
        if not found:
            return ""
        german = language_tag(book.get("language") or "").lower().startswith("de")   # there, every noun has a capital
        if word[0].isupper() and not german and all(text.passages[n].text[a].isupper() for n, a, _ in found):
            return None
        # Never a sentence they may not have reached: this one is shown in another book.
        found = [f for f in found if here and f[:2] <= here] or found[:1]
        n, at, _ = min(found, key=lambda f: abs(text.percent(f[0]) - near)) if len(found) < 400 else found[0]
        return sentence(text, n, at)

    # -- giving them back ------------------------------------------------------------------
    def dress(self, book, text, dressing):
        margin, language = Margin(dressing, text, self.key, "Notes on words"), language_tag(book.get("language") or "")[:2].lower()
        words = [w for w in self.all() if w["book"] != book["id"] and (w["language"] == language or not w["language"] or not language)
                 and (w["sentence"] or w["meaning"])]
        if not words or not margin.fits:
            return
        firsts: dict[str, list] = {}   # what a match can begin with
        dense = []
        for w in words:
            parts = [forms(p.casefold()) for p in WORD.findall(w["word"])]
            if CJK.search(w["word"]):
                dense.append(w)
            elif parts:
                for form in parts[0]:
                    firsts.setdefault(form, []).append((w, parts))
        done = set()
        for n, p in enumerate(text.passages):
            if heading(p) or len(done) == len(words):
                continue
            tokens = list(WORD.finditer(p.text)) if firsts else []
            for i, t in enumerate(tokens):
                for w, parts in firsts.get(re.sub(r"['’]s$", "", t.group()).casefold(), ()):
                    run = tokens[i:i + len(parts)]
                    if w["id"] in done or len(run) < len(parts) or \
                            any(re.sub(r"['’]s$", "", r.group()).casefold() not in f for r, f in zip(run, parts)):
                        continue
                    before = p.text[:t.start()].rstrip(" \"'“‘(")
                    if t.group()[0].isupper() and w["word"][0].islower() and before and before[-1] not in ".!?…:—":
                        continue   # Rose is not a rose
                    if margin.add(n, t.start(), run[-1].end(), w["word"], self.note(w)):
                        done.add(w["id"])
            for w in dense:
                at = p.text.find(w["word"]) if w["id"] not in done else -1
                if at >= 0 and margin.add(n, at, at + len(w["word"]), w["word"], self.note(w)):
                    done.add(w["id"])
        margin.finish("Words you highlighted in other books, each with the sentence where you met it.",
                      "a.quire-words { color: inherit !important; text-decoration: none !important; border-bottom: 1px dotted; }")

    @staticmethod
    def note(w: dict) -> str:
        said = f"<i>From “{escape(w['title'])}”:</i><br/>{escape(w['sentence'])}" if w["sentence"] else ""
        return "<br/>".join(filter(None, [escape(w["meaning"]), said]))


VOWELS = "aeiou"


def forms(word: str) -> set[str]:
    """A word with its simple English endings, taken off and put on. Some of what comes out isn't a word, which does no harm."""
    out = {word}
    if len(word) < 3 or not word.isascii() or not word.isalpha():
        return out
    bases = {word}
    single = lambda w: re.fullmatch(r"[^aeiouy]+[aeiou][^aeiouwxy]", w)  # noqa: E731   stop, plan: these double their last letter
    for ending in ("ing", "ed"):
        stem = word[:-len(ending)]
        if word.endswith(ending) and len(stem) > 2 and re.search(r"[aeiouy]", stem):
            if stem[-1] == stem[-2] and stem[-1] not in "ls":
                bases.add(stem[:-1])
            elif stem[-1] == stem[-2]:
                bases |= {stem, stem[:-1]}
            elif single(stem):      # hated comes from hate, or it would be hatted
                bases.add(stem + "e")
            else:
                bases |= {stem, stem + "e"}
    if word.endswith("ies") and len(word) > 4 or word.endswith("ied") and len(word) > 4:
        bases.add(word[:-3] + "y")
    elif re.search(r"(?:s|x|z|ch|sh)es$", word):
        bases |= {word[:-2], word[:-1]}
    elif word.endswith("s") and word[-2] not in "sui" and len(word) > 3:
        bases.add(word[:-1])
    for b in bases:
        out.add(b)
        if b.endswith("e"):
            out |= {b + "s", b + "d", b[:-1] + "ing"}
        elif b.endswith("y") and b[-2] not in VOWELS:
            out |= {b[:-1] + "ies", b[:-1] + "ied", b + "ing"}
        else:
            stem = b + b[-1] if single(b) else b
            out |= {b + ("es" if re.search(r"(?:s|x|z|ch|sh)$", b) else "s"), stem + "ed", stem + "ing"}
    return out
