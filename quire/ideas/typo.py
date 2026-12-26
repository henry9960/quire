"""Fix a typo from the Kindle: highlight the wrong words, note "fix their", and Quire offers to correct the book."""
from __future__ import annotations

import json
import os
import re
import tempfile
import zipfile
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

from flask import request
from lxml import etree

from .. import clippings, sidecar
from ..booktext import BLOCKS, CJK, SKIPPED, BookText
from ..epub import Epub, parse_html
from ..library import now
from ..mobi_read import MobiFile
from ..util import QuireError, local, namespace
from ..xhtml import VOID, XHTML, clean, serialise
from . import Idea, _copies

NOTE = re.compile(r"\s*fix\b\s*[:\-]?\s+(.+?)\s*|\s*fix\s*:\s*(.+?)\s*", re.I | re.S)
EDGES = " \t\n.,;:!?\u2026\"'\u201c\u201d\u2018\u2019\u00ab\u00bb()[]"
LOCATION = 150  # bytes of a book's marked-up text to one Kindle location
# Words that are right nearly everywhere else, so finding them again means nothing.
COMMON = set("""a an the and or but if in on at of off to too two for from form with by as is are was were be been it its it's he she him her his hers they
them their there they're then than this that these those you your you're we us our were where we're wear who whose who's whom which witch
what when not now know no new one won all any are our out over under up down here hear had has have hat her here him hire lose loose lead
led passed past quiet quite right write read red see sea so sew some sum son sun their through threw though thought tough weather whether
will well would wood could should can can't cant come came do does done did said say says man men month mouth might night day made maid make
mind more most much must my mine never next only open other our own part peace piece place plain plane put rain reign role roll sale sail
same scene seen sight site stair stare steal steel tail tale take time tire turn use used very waist waste wait weight way weigh week weak
went while whole hole wish wont won't world word work year yet affect effect accept except advice advise aloud allowed bare bear board bored
brake break breath breathe buy by bye chose choose coarse course desert dessert die dye fair fare feel fell find fined""".split())


def stretches(root) -> list[tuple[str, list[tuple]]]:
    """The stretches of text that booktext.blocks finds, each as (raw text, [(element, "text" or "tail", where it starts)])."""
    out: list = []
    text: list[str] = []
    nodes: list[tuple] = []

    def flush():
        whole = "".join(text)
        if whole.strip():
            out.append((whole, nodes[:]))
        text.clear()
        nodes.clear()

    def add(el, part):
        if value := getattr(el, part):
            nodes.append((el, part, sum(map(len, text))))
            text.append(value)

    def walk(el, depth):
        name = local(el).lower()
        if name in SKIPPED or depth > 200:
            return
        if name in BLOCKS:
            flush()
        if name == "br":
            text.append("\n")
        add(el, "text")
        for child in el:
            if isinstance(child.tag, str):
                walk(child, depth + 1)
            add(child, "tail")
        if name in BLOCKS:
            flush()
    body = next((e for e in root.iter() if local(e) == "body"), root)
    walk(body, 0)
    flush()
    return out


def pattern(old: str) -> re.Pattern:
    """Exactly these words, whatever the spacing between them, and never as part of a longer word."""
    inner = r"\s+".join(re.escape(w) for w in old.split())
    inner = re.sub("['\u2019]", "['\u2019]", inner)
    if CJK.search(old):
        return re.compile(inner)
    return re.compile(rf"(?<![\w'\u2019-]){inner}(?![\w-]|['\u2019]\w)")


def meant(marked: str, note: str) -> tuple[str, str] | None:
    """(the wrong words, what they should be) from a highlight and what its note says. None when it isn't clear which words are meant."""
    old, new = " ".join(marked.split()), " ".join(note.split())
    if not new or not old:
        return None
    if old[-1] not in new[-1:]:
        old = old.rstrip(EDGES) or old
    if old[0] not in new[:1]:
        old = old.lstrip(EDGES) or old
    words, wanted = old.split(), new.split()
    if len(words) > len(wanted) + 1 and len(words) > 2:  # a longer stretch was highlighted, so look for the words most like the right ones
        tries = [" ".join(words[i:i + n]) for n in {len(wanted), len(wanted) + 1} for i in range(len(words) - n + 1)]
        alike = lambda t: SequenceMatcher(None, t.casefold().strip(EDGES), new.casefold()).ratio()  # noqa: E731
        best = sorted(tries, key=alike, reverse=True)
        if alike(best[0]) < .6 or best[0].strip(EDGES) == new:
            return None
        old = best[0].strip(EDGES)
    if old == new:
        return None
    if old.casefold() != new.casefold():  # "There" becomes "Their" when the note says "their"
        if len(old) > 1 and old.isupper():
            new = new.upper()
        elif old[:1].isupper() and new[:1].islower():
            new = new[0].upper() + new[1:]
    return old, new


def replace(raw: str, nodes: list[tuple], start: int, end: int, new: str) -> None:
    """Put `new` where raw[start:end] stands. Only the words that differ are touched, so markup around the others stays."""
    old_words, new_words = list(re.finditer(r"\S+", raw[start:end])), new.split()
    steps = []
    for tag, a, b, c, d in SequenceMatcher(None, [m[0] for m in old_words], new_words, autojunk=False).get_opcodes():
        if tag == "replace" and b - a == d - c:  # word for word, so that each keeps its own markup
            steps += [(a + i, a + i + 1, c + i, c + i + 1) for i in range(b - a)]
        elif tag != "equal":
            steps.append((a, b, c, d))
    for a, b, c, d in reversed(steps):
        put = " ".join(new_words[c:d])
        if a < b:
            s, e = start + old_words[a].start(), start + old_words[b - 1].end()
            if not put:  # a word that goes takes one space with it
                s, e = (s, start + old_words[b].start()) if b < len(old_words) else (start + old_words[a - 1].end() if a else s, e)
        elif a < len(old_words):
            s = e = start + old_words[a].start()
            put += " "
        else:
            s = e = end
            put = " " + put
        _write(raw, nodes, s, e, put)


def _write(raw: str, nodes: list[tuple], start: int, end: int, new: str) -> None:
    ends = [n[2] for n in nodes[1:]] + [len(raw)]
    done = False
    for (el, part, at), stop in zip(nodes, ends):
        value = getattr(el, part)
        size = min(len(value), stop - at)  # a <br> between two nodes is in the raw text only
        a, b = max(start, at), min(end, at + size)
        if a < b or (not done and at <= start <= at + size and start == end):
            setattr(el, part, value[:a - at] + ("" if done else new) + value[b - at:])
            done = True


def rewrite(source: Path, dest: Path, changes: dict[int, list[tuple[int, int, int, str]]], old: dict[tuple, str]) -> int:
    """A copy of an EPUB with {part: [(stretch, start, end, new words)]} changed. Everything else in it stays as it was."""
    done, pages = 0, {}
    with Epub(source) as book:
        for part, edits in changes.items():
            href = book.spine[part].href
            root = parse_html(book.read(href))
            found = stretches(root)
            for n in {e[0] for e in edits}:
                raw, nodes = found[n]
                before = len(raw)
                for _, start, end, new in sorted((e for e in edits if e[0] == n), key=lambda e: -e[1]):
                    if end <= before and raw[start:end] == old[part, n, start]:
                        replace(raw, nodes, start, end, new)
                        # The nodes' own text has changed behind this point, which the edits still to come lie before.
                        before, done = start, done + 1
            # A page that isn't proper XHTML can't be written back as it was, so it's tidied like the pages Quire makes.
            strict = etree.QName(root).namespace is not None
            if strict:
                for el in root.iter():
                    if isinstance(el.tag, str) and len(el) == 0 and not el.text and local(el).lower() not in VOID and namespace(el) == XHTML:
                        el.text = ""  # <title/> would hide the whole page from a reader that takes it for plain HTML
                head = b'<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n'
                pages[href] = head + etree.tostring(root, encoding="utf-8", with_tail=False)
            else:
                pages[href] = serialise(clean(root))
        spelt = book.spelling()
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
            out.writestr(zipfile.ZipInfo("mimetype"), b"application/epub+zip", zipfile.ZIP_STORED)
            names = {"mimetype"}
            for info in book.zip.infolist():
                if info.filename not in names and not info.is_dir():
                    names.add(info.filename)
                    out.writestr(spelt(info), pages.get(info.filename) or book.read(info.filename), info.compress_type)
    return done


class Typo(Idea):
    key, group = "typo", "Looking after your books"
    label = "Fix a typo from the Kindle"
    what = "Highlight wrong words on the Kindle and note \u201cfix their\u201d. Quire shows the sentence and corrects the book when you say so."
    off = "Off: a note that says \u201cfix\u201d is a note like any other."
    unproven = "Not yet tried on a real Kindle."
    schema = """CREATE TABLE IF NOT EXISTS typo_batches(id INTEGER PRIMARY KEY AUTOINCREMENT, book INTEGER NOT NULL
      REFERENCES books(id) ON DELETE CASCADE,
      data TEXT NOT NULL, made TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS typo_done(mark INTEGER PRIMARY KEY, note INTEGER NOT NULL,
      batch INTEGER REFERENCES typo_batches(id) ON DELETE CASCADE)"""

    def routes(self):
        return [("GET", "", self.view), ("GET", "/count", lambda: {"n": sum(map(len, self.waiting().values()))}), ("GET", "/<int:book_id>",
                                                                                                                   self.look),
                ("POST", "/<int:book_id>/fix", self.fix), ("POST", "/<int:book_id>/undo/<int:batch>", self.undo), ("POST", "/skip/<int:mark>",
                                                                                                                   self.skip)]

    def synced(self, sync):
        fresh = {c["id"] for c in sync.new if c["kind"] == "note"}
        n = sum(m["note_id"] in fresh for marks in self.waiting().values() for m in marks) if fresh else 0
        if n:
            sync.say(f"You marked {'a typo' if n == 1 else f'{n} typos'} to fix. Look under Typos to correct the book.")

    def waiting(self) -> dict[int, list[dict]]:
        """{book: its highlights with a "fix" note that nothing was done about yet}."""
        done = dict(self.lib.db.execute("SELECT mark, note FROM typo_done").fetchall())
        out = {}
        for (book_id,) in self.lib.db.execute("SELECT DISTINCT book FROM clippings WHERE kind='note' AND book IS NOT NULL "
                                             "AND trim(text) LIKE 'fix%'").fetchall():
            marks = [m for m in clippings.paired(self.lib.clippings(book_id)) if m["text"] and (said := NOTE.fullmatch(m["note"]))
                     and done.get(m["id"]) != m["note_id"]
                     and not m.update(fix=said[1] or said[2])]
            if marks:
                out[book_id] = marks
        return out

    def view(self):
        batches = []
        for r in self.lib.db.execute("SELECT t.*, b.title FROM typo_batches t JOIN books b ON b.id=t.book ORDER BY t.id DESC LIMIT 30"):
            data = json.loads(r["data"])
            batches.append({"id": r["id"], "book": r["book"], "title": r["title"], "made": r["made"], "fixes": data["fixes"], "count": data["count"],
                            "undo": all((self.lib.trash / t / "book.json").is_file() for t in data["tokens"])
                            and _copies.digests(self.lib, r["book"], {"epub"}) == data["added"]})
        return {"books": self.lib.rows(self.waiting()), "done": batches}

    # -- finding the words ----------------------------------------------------------------------
    def _source(self, book_id) -> tuple[Path, str]:
        """(the EPUB to correct, what the person should know about it)."""
        book = self.lib.book(book_id)
        have = {f["format"]: f for f in book["formats"]}
        if "epub" in have and not have["epub"]["drm"]:
            return self.lib.file(book_id, "epub"), ""
        kinds = " and ".join(f.upper() for f in have)
        if set(have) == {"pdf"}:
            raise QuireError("This book is a PDF, and Quire can't change the words in one.")
        return self.service.produce(book_id, "epub"), (f"This book is in {kinds}. Quire corrects an EPUB made from it and adds that to the book. "
                                                       f"The {kinds} stays as it is, and the corrected EPUB is what goes to your Kindle.")

    def _stamp(self, book_id) -> str:
        return "|".join(r[0] for r in self.lib.db.execute("SELECT sha256 FROM files WHERE book=? ORDER BY format", (book_id,)))

    def _on_kindle(self, book_id: int, marks: list[dict]) -> tuple[bytes, str] | None:
        """(the marked-up text of the copy on the Kindle, its encoding), from a file Quire kept or made for it. Where there are several,
        the one that has the book's highlights at their locations is the one they were made in. Failing that, the newest."""
        folder, best = self.lib.folder(book_id), None
        paths = [p for found in (self.service.kept.glob(f"{book_id}-*.azw3"), self.service.cache.glob(f"{book_id}-*.azw3"),
                                 [*folder.glob("*.azw3"), *folder.glob("*.mobi")])
                 for p in sorted(filter(Path.is_file, found), key=os.path.getmtime, reverse=True)]
        wanted = [(int((m["at"][0] - .5) * LOCATION), sidecar.letters(m["text"])[:60]) for m in marks if m["location"] and m["text"]]
        wanted = sorted(wanted, key=lambda w: -len(w[1]))[:40]  # the longest say the most
        for path in paths:
            try:
                book = MobiFile(path)
                raw, codec = book.raw_text(book.main)[:book.text_end(book.main)], book.main.codec
            except Exception:  # noqa: BLE001 - a damaged file fails in many ways, and a guess will do instead
                continue
            fits = sum(len(text) for at, text in wanted if text in sidecar.letters_at(raw, at - 2 * LOCATION, codec, 1200)[:900 + len(text)])
            if best is None or fits > best[0]:
                best = fits, raw, codec
            if fits == sum(len(text) for _, text in wanted):
                break
        return best and best[1:]

    def _near(self, book_id: int, text: BookText, m: dict, top: int, kindle: tuple[bytes, str] | None) -> tuple[float, float]:
        """(roughly where in the book the highlight is, how far off that may be), in percent. Short words are in many places, and
        the highlight's location tells them apart."""
        where = int((m["at"][0] - .5) * LOCATION)
        if m["location"] and kindle and 0 <= where < len(kindle[0]):
            rough = 100 * where / len(kindle[0])
            spot = text.find_letters(sidecar.letters_at(kindle[0], where, kindle[1]), rough)
            return (text.percent(spot.start), .2) if spot else (rough, 3)
        if m["location"]:  # without the file itself, its size has to be guessed from the text: a paragraph's tags take about 25 bytes
            rough = text.at_location(m["at"][0])
            return rough, max(3, .3 * rough)
        place = self.lib.kindle(book_id) or {}
        return m["at"][0] / max(1, top) * (max(place.get("furthest") or 0, place.get("percent") or 0) or 100), 100

    def look(self, book_id):
        """The book's waiting corrections, each with every place the same words stand."""
        book = self.lib.book(book_id)
        marks = self.waiting().get(book_id, [])
        out = {"book": book_id, "title": book["title"], "kindle": _copies.on_kindle(self.lib, book_id), "again": _copies.AGAIN, "about": "",
               "problem": "", "fixes": []}
        try:
            source, out["about"] = self._source(book_id)
            text = self.service.text(book_id)
        except QuireError as e:
            return out | {"problem": str(e), "fixes": [{"mark": m["id"], "marked": m["text"], "note": m["note"], "places": []} for m in marks]}
        out["stamp"] = self._stamp(book_id)
        every = clippings.paired(self.lib.clippings(book_id))
        top = max((m["at"][1] for m in every), default=1)
        kindle = self._on_kindle(book_id, every) if marks else None
        here = len(text.passages) if book["status"] == "read" else self.service.here(book_id)
        pages: dict[int, list] = {}
        first = {part: n for n, part in reversed([(n, p.part) for n, p in enumerate(text.passages)])}
        with Epub(source) as epub:
            for m in marks:
                pair = meant(m["text"], m["fix"])
                row = {"mark": m["id"], "marked": m["text"], "note": m["note"], "old": pair[0] if pair else m["text"].strip(), "new": pair[1] if pair
                       else m["text"].strip(), "places": [], "why": ""}
                out["fixes"].append(row)
                if pair is None:
                    row["why"] = ("Quire can't tell which of the words you meant. Highlight only the wrong ones, "
                                  "or write the whole passage as it should be.")
                    pair = (row["old"], row["new"])
                row["places"], at = self._places(epub, text, pages, first, pair[0]), None
                if not row["places"]:
                    row["why"] = "Quire can't find these words in the book's file."
                    continue
                near, give = self._near(book_id, text, m, top, kindle)
                spot = text.find(m["text"], near) if len(m["text"].split()) > 2 else None  # a longer highlight is somewhere for certain
                at = spot.start if spot else None
                alone = spot is not None and text.find(m["text"], 0) == text.find(m["text"], 100)
                best = min(row["places"], key=lambda p: (abs(p["passage"] - at) if at is not None else 0, abs(p["percent"] - near)))
                # Another place as near as this one might be the one that was meant.
                row["sure"] = len(row["places"]) == 1 or alone or not any(abs(p["percent"] - near) < 2 * abs(best["percent"] - near) + give
                                                                          for p in row["places"] if p is not best)
                # The person has read what they marked. A guess at which place that was is no proof that they got there.
                seen = max(here if here is not None else -1, best["passage"] if row["sure"] else min(best["passage"], text.at(near + .2)))
                ordinary = all(w in COMMON for w in pair[0].casefold().replace("\u2019", "'").split())
                common = ordinary or len(row["places"]) > 5 or not CJK.search(pair[0]) and len(pair[0]) < 3
                for p in row["places"]:
                    p["marked"] = p is best
                    p["later"] = p["passage"] > seen
                    p["tick"] = p is best or not common and not row["why"]
                row["common"] = common
                row["places"].sort(key=lambda p: (not p["marked"], p["passage"]))
                row["more"] = max(0, len(row["places"]) - 200)
                row["places"] = row["places"][:200]
        return out

    def _places(self, epub: Epub, text: BookText, pages: dict, first: dict, old: str) -> list[dict]:
        found, words = [], pattern(old)
        parts = Counter(p.part for p in text.passages if words.search(p.text))
        for part in sorted(parts):
            if part not in pages:
                pages[part] = [(" ".join(raw.split()), raw) for raw, _ in stretches(parse_html(epub.read(epub.spine[part].href)))]
            for n, (shown, raw) in enumerate(pages[part]):
                for m in words.finditer(raw):
                    passage = first[part] + n
                    if passage >= len(text.passages) or text.passages[passage].text != shown:  # a careless page, read a little differently
                        passage = next((i for i in range(first[part], len(text.passages)) if text.passages[i].part == part
                                        and text.passages[i].text == shown), first[part])
                    a, b = _sentence(raw, m.start(), m.end())
                    found.append({"id": [part, n, m.start(), m.end()], "passage": passage, "percent": text.percent(passage),
                                  "before": _flat(raw[a:m.start()], "left"),
                                  "words": " ".join(m[0].split()), "after": _flat(raw[m.end():b], "right")})
        return found

    # -- changing the book -----------------------------------------------------------------------
    def fix(self, book_id):
        """Correct the ticked places: {"stamp", "fixes": [{"mark", "old", "new", "places": [id]}]}."""
        asked = request.get_json(silent=True) or {}
        fixes = [f for f in asked.get("fixes") or [] if isinstance(f, dict) and f.get("places")]
        if not fixes:
            raise QuireError("Tick at least one place to correct.")
        if asked.get("stamp") != self._stamp(book_id):
            raise QuireError("This book has changed since you opened this page. Look at the corrections again.")
        source, _ = self._source(book_id)
        waiting = {m["id"]: m for m in self.waiting().get(book_id, [])}
        changes: dict[int, list] = {}
        old: dict[tuple, str] = {}
        with Epub(source) as epub:
            pages: dict[int, list] = {}
            for f in fixes:
                new = " ".join(str(f.get("new") or "").split())
                if f.get("mark") not in waiting or not new or len(new) > 2000 or new == f.get("old"):
                    raise QuireError("Write what the words should be." if f.get("mark") in waiting else "That correction was dealt with already.")
                if not str(f.get("old") or "").strip():
                    raise QuireError("The request wasn't understood.")
                words = pattern(str(f["old"]))
                for place in f["places"]:
                    if not (isinstance(place, list) and len(place) == 4 and all(type(x) is int and x >= 0 for x in place)
                            and place[0] < len(epub.spine)):
                        raise QuireError("The request wasn't understood.")
                    part, n, start, end = place
                    if part not in pages:
                        pages[part] = stretches(parse_html(epub.read(epub.spine[part].href)))
                    if n >= len(pages[part]) or not (m := words.match(pages[part][n][0], start)) or m.end() != end:
                        raise QuireError("Those words have moved. Look at the corrections again.")
                    if any(e[0] == n and e[1] < end and start < e[2] for e in changes.get(part, [])):
                        continue  # two corrections of the same words: the first counts
                    changes.setdefault(part, []).append((n, start, end, new))
                    old[part, n, start] = m[0]
        with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
            made = Path(tmp) / "fixed.epub"
            count = rewrite(source, made, changes, old)
            if not count:
                raise QuireError("Nothing was changed. Look at the corrections again.")
            have = {f["format"]: f for f in self.lib.book(book_id)["formats"]}
            stale = {k for k, f in have.items() if f["made"]
                     and k != "epub"} if "epub" in have else set()  # made from the EPUB with the mistake in it
            batch = None

            def save(db, tokens):
                nonlocal batch
                data = {"tokens": tokens, "added": _copies.digests(self.lib, book_id, {"epub"}), "count": count,
                        "fixes": [{"old": str(f["old"]), "new": " ".join(str(f["new"]).split()), "places": len(f["places"])} for f in fixes]}
                batch = db.execute("INSERT INTO typo_batches(book,data,made) VALUES(?,?,?)", (book_id, json.dumps(data), now())).lastrowid
                db.executemany("INSERT OR REPLACE INTO typo_done VALUES(?,?,?)", [(f["mark"], waiting[f["mark"]]["note_id"], batch) for f in fixes])
            with self.lib._write:
                if asked["stamp"] != self._stamp(book_id):  # pressed twice, or changed while the copy was being written
                    raise QuireError("This book has changed since you opened this page. Look at the corrections again.")
                _copies.put(self.lib, book_id, [(made, "epub", False, bool(have.get("epub", {}).get("made")))], stale, save)
        self.service.study()
        return {"batch": batch, "count": count}

    def undo(self, book_id, batch):
        row = self.lib.db.execute("SELECT * FROM typo_batches WHERE id=? AND book=?", (batch, book_id)).fetchone()
        if row is None:
            raise QuireError("That correction was undone already.")
        data = json.loads(row["data"])
        _copies.put_back(self.lib, book_id, data["tokens"], data["added"], lambda db, _: db.execute("DELETE FROM typo_batches WHERE id=?", (batch,)))
        self.service.study()
        return {"ok": True}

    def skip(self, mark):
        """Leave the words as they are, or think again."""
        if (request.get_json(silent=True) or {}).get("undo") is True:
            with self.lib.tx() as db:
                db.execute("DELETE FROM typo_done WHERE mark=? AND batch IS NULL", (mark,))
            return {"ok": True}
        m = next((m for marks in self.waiting().values() for m in marks if m["id"] == mark), None)
        if m:
            with self.lib.tx() as db:
                db.execute("INSERT OR REPLACE INTO typo_done VALUES(?,?,NULL)", (mark, m["note_id"]))
        return {"ok": True}


def _sentence(text: str, start: int, end: int) -> tuple[int, int]:
    """Where the sentence around text[start:end] begins and ends, no more than 200 letters away."""
    stops = [m.end() for m in re.finditer(r"[.!?\u2026][\"'\u201d\u2019)]*\s+|[\u3002\uff01\uff1f]", text)]
    a = max([0, *(s for s in stops if s <= start)])
    b = min([len(text), *(s for s in stops if s >= end)])
    return max(a, start - 200), min(b, end + 200)


def _flat(text: str, side: str) -> str:
    """One line, keeping the space where it meets the words in the middle."""
    shown = " ".join(text.split())
    if not shown:
        return " " if text else ""
    return shown + (" " if text[-1:].isspace() else "") if side == "left" else (" " if text[:1].isspace() else "") + shown
