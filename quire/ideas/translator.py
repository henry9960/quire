"""Pick your translator: the same opening in each free translation of a classic, without the names until one is chosen."""
from __future__ import annotations

import csv
import gzip
import logging
import random
import re
import secrets
import shutil

from flask import request

from .. import booktext, formats
from ..booktext import CJK, count_words
from ..epub import NS_OPF, Epub
from ..util import QuireError, local, match_key, safe_name, sha256_file, text_of
from . import Idea
from ._finding import own_words, same_author, surname, title_key

log = logging.getLogger("quire")
MOST, WORDS = 5, 250
FRONT = re.compile(r"^\W*(?:the )?(?:title ?page|cover|copyright|imprint|colophon|contents|table of|dedication|epigraph|preface|"
                   r"fore-?word|introduct|translator|editor|publisher|author.s note|note|notes|a note|biograph|about|chronology|list of|"
                   r"characters|dramatis|principal|persons|acknowledg|half ?title|illustrations|bibliograph|further|uncopyright|endnotes|footnotes|"
                   r"glossary|appendix|transcriber|project gutenberg|advertisement|errata|praise|also by|maps?$|to the reader)", re.I)
START = re.compile(r"^\W*(?:(?:the )?(?:chapter|book|part|canto|act|letter|stave|scene|volume)\W*(?:the )?)?(?:1|i|one|first)\b", re.I)
HEAD = re.compile(r"^\W*(?:chapter|book|part|canto|act|letter|stave|scene|volume)\b.{0,60}$|^[\W\dIVXLC]{1,12}$", re.I)
NAMED = re.compile(r"\b(?:[Tt]ranslated(?: \w+){0,6}? by|TRANSLATED(?: \w+){0,6}? BY) ((?:[A-Z][\w.'\u2019-]*|and|de|van|von)(?: (?:[A-Z][\w.'\u2019-]*|and|de|van|von)){1,7})")
NUMBERS = {"one": "1", "i": "1", "first": "1", "two": "2", "ii": "2", "second": "2", "three": "3", "iii": "3", "four": "4", "iv": "4"}
FILLER = {"the", "a", "an", "of", "by", "in", "into", "english", "translated", "translation", "complete", "s"}


def work_key(title: str, author: str) -> frozenset:
    """'The Odyssey of Homer' and 'The Odyssey' are the same work, but 'Faust: Part One' and 'Faust: Part Two' aren't."""
    main, *rest = re.split(r"[:;(\[]", title)
    main = re.sub("['\u2019]s\\b", "", main)
    parts = {f"part {NUMBERS.get(n, n)}" for n in re.findall(r"\b(?:part|volume|vol|books?) (\d+|" + "|".join(NUMBERS) + r")\b", match_key(" ".join(rest)))}
    return frozenset(set(match_key(main).split()) - FILLER - set(match_key(author).split()) or {title_key(title)}) | parts


def credited(text: str, printed: bool = False) -> str:
    """The translator named in this text, or "". In a book's own pages (`printed`), a story may mention a translated letter."""
    m = NAMED.search(text)
    if not m or printed and m.start() and m[0][0] != "T" and not re.search(r"\u00a9|copyright|\bedition\b|\b\d{4}\b", text, re.I):
        return ""
    name = re.sub(r"( and)+$", "", m[1]).rstrip(".")
    return name.title() if name.isupper() else name


def translator_in(book: Epub) -> str:
    """Who translated it, as the EPUB says."""
    all_ = book._metadata_elements()
    roles = {(e.get("refines") or "").lstrip("#"): text_of(e) for e in all_ if local(e) == "meta" and e.get("property") == "role"}
    people = [e for e in all_ if local(e) in ("contributor", "creator")]
    out = [text_of(e) for e in people if "trl" in (e.get(f"{{{NS_OPF}}}role"), roles.get(e.get("id")))]
    return " and ".join(dict.fromkeys(filter(None, map(_forward, out))))


def _forward(name: str) -> str:
    """'Marsh, Ina, 1850-1920' becomes 'Ina Marsh'."""
    parts = [p.strip() for p in re.sub(r"\([^)]*\)|\[[^\]]*\]", "", name).split(",") if p.strip() and not re.search(r"\d{3}", p)]
    return " ".join([*parts[1:], *parts[:1]])


def openings(text) -> list[tuple[bool, list[str]]]:
    """[(whether it looks like something before the story, its first 250 words or so)], one for the start of each early chapter."""
    own, out = own_words(text), []
    chapters = [c for c in text.chapters if c.start in own][:40]
    starts = [(c.start, c.title) for c in chapters] or [(own.start, "")]
    if starts[0][0] > own.start:
        starts.insert(0, (own.start, "title page"))
    for i, (start, title) in enumerate(starts):
        end = starts[i + 1][0] if i + 1 < len(starts) else own.stop
        body, n = [], 0
        for p in text.passages[start:max(end, start + 1)]:
            loud = p.text.isupper() and len(p.text) < 120
            if not body and (p.kind[:1] == "h" or loud or HEAD.match(p.text) or p.text == title or p.text[:1] in "[("):
                continue
            room = WORDS - n
            words = count_words(p.text)
            if words > room + 40:  # stop at the end of a sentence
                stops = [m.end() for m in re.finditer("[.!?\u2026][\"\u201d\u2019')]*(?=\\s)|[\u3002\uff01\uff1f]", p.text)]
                cut = next((e for e in stops if count_words(p.text[:e]) >= room), None) if len(stops) < 400 else None
                body.append(p.text[:cut] if cut and count_words(p.text[:cut]) < room + 120 else shortened(p.text, room))
                n = WORDS
            else:
                body.append(p.text)
                n += words
            if n >= WORDS - 15:
                break
        if n >= 60 or len(starts) == 1 and body:
            out.append((bool(FRONT.match(title)), START.match(title) is not None, body))
    first = next((i for i, (front, one, _) in enumerate(out) if one and not front), None)
    if first is not None:  # whatever comes before chapter one is before the story, unless it's a prologue
        out = [(front or i < first and not re.match(r"\W*prolog", " ".join(b)[:20], re.I), b) for i, (front, _, b) in enumerate(out)]
    else:
        out = [(front, b) for front, _, b in out]
    if not out and text.chapters:  # chapters of a few lines each
        return openings(booktext.BookText(text.passages[own.start:own.stop]))
    return out[:14]


def shortened(text: str, words: int) -> str:
    if CJK.search(text):
        return text[:round(words * 1.7)] + "\u2026"
    return " ".join(text.split()[:words]) + "\u2026"


def aligned(all_openings: list[list[tuple[bool, list[str]]]]) -> list[list[str]]:
    """One opening for each book, chosen so that they tell the same scene. Translations of a scene share its names and many of its words."""
    def words(body):
        text = " ".join(body)
        return set(re.findall(r"[^\W\d_]{5,}", text.casefold())) | {text[i:i + 2] for i in range(len(text) - 1) if CJK.match(text[i])}

    def near(a, b):
        return len(a & b) / (min(len(a), len(b)) or 1)
    sets = [[words(body) for _, body in one] for one in all_openings]
    pick = [next((i for i, (front, _) in enumerate(one) if not front), len(one) - 1 if one else None) for one in all_openings]
    for _ in range(2):
        for n, one in enumerate(sets):
            others = [sets[m][pick[m]] for m in range(len(sets)) if m != n and pick[m] is not None]
            if pick[n] is None or not others:
                continue
            score = [sum(near(s, o) for o in others) / len(others) for s in one]
            best = max(range(len(one)), key=lambda i: score[i])
            if score[best] > .12 and score[best] > 1.6 * score[pick[n]]:
                pick[n] = best
    return [one[i][1] if i is not None else [] for one, i in zip(all_openings, pick)]


class Translator(Idea):
    key, group = "translator", "Finding and choosing"
    label = "Pick your translator"
    what = "Compare the opening of a classic in its free translations, without the names, and keep the one you like."
    off = "Off: each translation is just another search result."
    default = studies = True
    schema = "CREATE TABLE IF NOT EXISTS translator_of(book INTEGER PRIMARY KEY REFERENCES books(id) ON DELETE CASCADE, name TEXT NOT NULL)"

    def __init__(self, service):
        super().__init__(service)
        self.folder = self.lib.private / "translations"
        shutil.rmtree(self.folder, ignore_errors=True)  # openings from last time
        self.sets: dict[str, dict] = {}
        self._names: tuple = (None, {})

    def routes(self):
        return [("POST", "/groups", self.groups), ("POST", "/look", self.look), ("POST", "/start", self.start),
                ("GET", "/set/<token>", self.view), ("POST", "/set/<token>/pick", self.pick)]

    def study(self, book_id, text):
        name = ""
        try:
            path, kind = self.service.readable(book_id)
            if kind == "epub":
                with Epub(path) as book:
                    name = translator_in(book)
        except QuireError:
            pass
        name = name or next(filter(None, (credited(p.text[:600], True) for p in text.passages[:60])), "")
        with self.lib.tx() as db:
            db.execute("DELETE FROM translator_of WHERE book=?", (book_id,))
            if name and db.execute("SELECT 1 FROM books WHERE id=?", (book_id,)).fetchone():
                db.execute("INSERT INTO translator_of VALUES(?,?)", (book_id, name[:120]))

    def extra(self, books):
        ids = [b["id"] for b in books]
        return {r[0]: {"by": r[1]} for i in range(0, len(ids), 500) for r in self.lib.db.execute(
            f"SELECT book, name FROM translator_of WHERE book IN ({','.join('?' * len(ids[i:i + 500]))})", ids[i:i + 500])}

    # -- which translations there are ------------------------------------------------------------
    def named(self, key: str) -> tuple[object, str]:
        """(a search result, who translated it or ""). Gutenberg's catalogue and Standard's addresses name them; others may in the text."""
        source, f = self.service.finder.result(key)
        if source.id == "gutenberg" and getattr(source, "file", None) and source.file.is_file():
            stamp = source.file.stat().st_mtime
            if self._names[0] != stamp:
                names = {}
                with gzip.open(source.file, "rt", encoding="utf-8", newline="") as rows:
                    for row in csv.DictReader(rows):
                        if "[Translator]" in (row.get("Authors") or ""):
                            names[row["Text#"]] = " and ".join(_forward(p) for p in row["Authors"].split(";") if "[Translator]" in p)
                self._names = (stamp, names)
            return f, self._names[1].get(f.where, "")
        if source.id == "standard":
            parts = f.where.strip("/").split("/")
            return f, " and ".join(p.replace("-", " ").title() for p in parts[3].split("_")) if len(parts) > 3 else ""
        return f, credited(f"{f.title}. {f.summary}")

    def works(self, keys: list[str]) -> list[dict]:
        """Search results that are translations of one work into one language, each translator once."""
        out: dict[tuple, dict] = {}
        for key in keys[:200]:
            try:
                f, name = self.named(key)
            except QuireError:
                continue  # an old result
            if not name or f.format not in ("epub", "azw3", "mobi", "fb2"):
                continue
            author = f.authors[0] if f.authors else ""
            work = out.setdefault((work_key(f.title, author), surname(author), f.language[:2].lower()),
                                  {"title": re.split(r"[:;(\[]", f.title)[0].strip(), "author": author, "versions": {}})
            # Two people who worked together are one translation, whoever is named first.
            who = next((w for w in work["versions"] if set(w) & set(_people(name))), _people(name))
            work["versions"].setdefault(who, key)
        return [{"title": w["title"], "author": w["author"], "keys": list(w["versions"].values())} for w in out.values()]

    def groups(self):
        """From results already on the page, so nothing goes online."""
        keys = (request.get_json(silent=True) or {}).get("keys")
        if not isinstance(keys, list):
            raise QuireError("The request wasn't understood.")
        return {"works": [w for w in self.works([str(k) for k in keys]) if len(w["keys"]) > 1]}

    def look(self):
        """Other translations of a library book, from the free catalogues."""
        book = self.lib.book(_whole((request.get_json(silent=True) or {}).get("book")))
        author = book["authors"][0] if book["authors"] else ""
        main = re.split(r"[:;(\[]", book["title"])[0].strip()
        found = self.service.finder.search(f"{main} {surname(author)}".strip())
        lang, mine = (book["language"] or "en")[:2].lower(), self.extra([book]).get(book["id"], {}).get("by", "")
        keys = []
        for w in self.works([f["key"] for f in found["results"] if not f["language"] or f["language"][:2].lower() == lang]):
            if work_key(w["title"], w["author"]) == work_key(book["title"], author) and same_author(w["author"], author):
                keys += [k for k in w["keys"] if not set(_people(self.named(k)[1])) & set(_people(mine))]
        return {"title": main, "author": author, "keys": keys, "problems": found["problems"]}

    # -- comparing ----------------------------------------------------------------------------------
    def start(self):
        """Fetch the openings. `keys` are search results and `books` are in the library."""
        d = request.get_json(silent=True) or {}
        keys, books = d.get("keys") or [], d.get("books") or []
        if not isinstance(keys, list) or not isinstance(books, list) or len(keys) + len(books) < 2:
            raise QuireError("Comparing needs at least two translations.")
        versions = [{"book": self.lib.book(_whole(i))["id"], "name": ""} for i in books[:MOST]]
        for key in keys[:MOST - len(versions)]:
            f, name = self.named(str(key))
            versions.append({"key": str(key), "name": name, "title": f.title, "source": f.source_name})
        if len(versions) < 2:
            raise QuireError("Comparing needs at least two translations.")
        random.shuffle(versions)  # so that the letters say nothing
        for old in list(self.sets)[:-1]:
            if self.sets[old]["job"].state not in ("waiting", "running"):
                shutil.rmtree(self.folder / old, ignore_errors=True)
                del self.sets[old]
        token = secrets.token_hex(8)
        one = {"title": str(d.get("title") or "")[:200], "versions": versions, "left": max(0, len(keys) + len(books) - len(versions)),
               "picked": None, "openings": None}
        (self.folder / token).mkdir(parents=True)
        one["job"] = self.service.jobs.start("online", "openings", "Getting the openings", len(versions), lambda job: self.fetch(job, token, one))
        self.sets[token] = one
        return {"token": token}

    def fetch(self, job, token: str, one: dict) -> None:
        found = []
        for n, v in enumerate(one["versions"]):
            job.step(f"Translation {n + 1}")
            v["problem"], text = "", None
            try:
                if "book" in v:
                    b = self.lib.book(v["book"])
                    text = self.service.text(v["book"])
                    v["name"] = self.extra([b]).get(v["book"], {}).get("by", "")
                    v["title"], v["source"] = b["title"], "your library"
                else:
                    text = self.read(v, self.folder / token, n, job)
            except QuireError as e:
                v["problem"] = str(e)
            except (OSError, ValueError, KeyError) as e:
                log.exception("an opening couldn't be read")
                v["problem"] = f"This one couldn't be read ({type(e).__name__})."
            found.append(openings(text) if text else [])
            if text and not found[-1] and not v["problem"]:
                v["problem"] = "Quire couldn't find where this one begins."
            job.tick()
        one["openings"] = aligned(found)

    def read(self, v: dict, folder, n: int, job):
        source, f = self.service.finder.result(v["key"])
        path = folder / f"{n}.{f.format}"
        source.fetch(f, path, job.progress)
        try:
            kind = formats.detect(path)
            if kind != "epub":
                from .. import convert
                convert.convert(path, kind, folder / f"{n}-c.epub", "epub", formats.read(path, kind, path.name))
            with Epub(path if kind == "epub" else folder / f"{n}-c.epub") as book:
                says, text = translator_in(book), booktext.from_epub(book)
        except QuireError as e:
            raise QuireError(f"{source.name} didn't send a book that Quire can open.") from e
        if not says and source.id == "standard":  # the name in the address was the illustrator's
            raise QuireError("This one turned out not to be a translation.")
        v["name"], v["path"] = says or v["name"], path
        return text

    def _set(self, token: str) -> dict:
        if token not in self.sets:
            raise QuireError("That comparison has been cleared. Start it again.")
        return self.sets[token]

    def view(self, token):
        one = self._set(token)
        job, out = one["job"], []
        ready = job.state == "done" and one["openings"] is not None
        for n, v in enumerate(one["versions"] if ready else []):
            seen = {"n": n, "letter": chr(65 + n), "text": one["openings"][n], "problem": v["problem"]}
            if one["picked"] is not None:
                seen |= {"by": v["name"], "title": v.get("title", ""), "source": v.get("source", ""), "picked": n == one["picked"]}
            out.append(seen)
        return {"title": one["title"], "state": job.state, "error": job.error, "done": job.done, "total": job.total, "left": one["left"],
                "picked": one["picked"], "versions": out}

    def pick(self, token):
        """Choose one. A free one is added to the library, from the file that is already here."""
        one = self._set(token)
        n = _whole((request.get_json(silent=True) or {}).get("n"))
        if one["openings"] is None or not 0 <= n < len(one["versions"]) or one["versions"][n]["problem"]:
            raise QuireError("Choose one of the openings.")
        v = one["versions"][n]
        if "book" in v:
            self.lib.book(v["book"])  # still there?
            one["picked"] = n
            return {"book": v["book"]}

        def work(job):
            job.step(v["title"])
            added = self.add(v["path"], f"{safe_name(v['title'], 80)}{v['path'].suffix}")
            if added["result"] == "added":
                self.service.fill_blanks([added["book"]])
            job.finish(added.pop("title"), True, added.pop("message", ""), **added)
            one["picked"] = n
        return self.service.jobs.start("library", "get", "Adding your choice", 1, work)

    def add(self, path, name: str) -> dict:
        """Into the library as a book of its own. By title and author it could pass for another format of a different translation."""
        kind, digest = formats.detect(path), sha256_file(path)
        meta = formats.read(path, kind, name)
        if self.lib.with_file(digest) or self.lib._same_book(meta, kind)[0] is None:
            return self.lib.add_file(path, name)
        staged, digest = self.lib._stage(path, digest)
        try:
            book_id = self.lib.create(meta, [(staged, kind, digest, meta.drm)])
        finally:
            staged.unlink(missing_ok=True)
        return {"result": "added", "book": book_id, "title": meta.title,
                "message": "Added as a separate book. Another with this title and author was already here"}


def _people(names: str) -> tuple[str, ...]:
    return tuple(filter(None, (surname(n) for n in names.split(" and "))))


def _whole(n) -> int:
    if type(n) is not int:
        raise QuireError("The request wasn't understood.")
    return n
