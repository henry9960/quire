"""The things a person does with Quire, built from the library, converters and devices."""
from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import re
import shlex
import shutil
import sqlite3
import struct
import sys
import tempfile
import threading
import time
import urllib.parse
import uuid
import zipfile
from collections import Counter, OrderedDict
from itertools import zip_longest
from pathlib import Path

from lxml import etree

from . import articles, booktext, clippings, convert, formats, mail, mend, online, sidecar, themes, zlibrary_source
from .devices.base import PROFILES, TAG
from .devices.manager import DeviceManager
from .dressing import Dressing
from .epub import Epub
from .ideas import Ideas, Sync
from .images import height_of, to_jpeg
from .inside import Inside
from .jobs import Cancelled, Job, Jobs, each
from .kept import DAY, Errands, Kept, cover_id
from .library import Library
from .meta import Meta
from .mobi_read import MobiFile, faulty
from .small import SmallBooks
from .sources import Finder
from .util import BOOK_EXTS, QuireError, beside, fold, language_tag, match_key, safe_name, same_place, sha256_file, within
from .webshelf import WebShelf

log = logging.getLogger("quire")
# What to start from when a book has to be converted, best first.
SOURCES = ("epub", "azw3", "mobi", "azw", "prc", "fb2", "docx", "html", "txt", "cbz")
WORDS_A_PAGE = 275  # in a printed book, roughly


class Service:
    def __init__(self, library: Library, *, jobs: Jobs | None = None, devices: DeviceManager | None = None):
        self.lib, self.jobs = library, jobs or Jobs()
        self.devices = devices or DeviceManager(lambda: self.lib.setting("folders", []))
        self.cache = library.private / "cache"
        self.uploads = library.private / "uploads"
        for d in (self.cache, self.uploads):
            d.mkdir(exist_ok=True)
        shutil.rmtree(self.uploads, ignore_errors=True)
        self.uploads.mkdir(exist_ok=True)
        self.kept = library.private / "kindle"  # copies made for the Kindle with something added, so the same one can go again
        self.kept.mkdir(exist_ok=True)
        self._texts: OrderedDict = OrderedDict()
        self._texts_lock = threading.Lock()
        self._studying = None
        self.inside = Inside(library.private / "inside.db")  # every passage of every book, to search
        self.ideas = Ideas(self)
        self.small = SmallBooks(self)
        self.finder = Finder()
        self._setup: Job | None = None
        self.found = Kept(self.cache)  # what Discover fetched before
        self.errands = Errands()
        self._looked = threading.Lock()
        self.web = WebShelf(self)
        self._ahead: threading.Event | None = None
        self._looking: threading.Thread | None = None  # what looks things up ahead of time
        self.filled = 0  # goes up when a lookup changed a book, so that the window knows to redraw
        self.synced: dict | None = None  # what the latest sync found, for the interface
        self.jobs.after = lambda job: (job.kind in ("import", "fetch", "get", "links", "addsend", "convert") or job.results and job.results[0].get("copied")) and (self.study(), self.fetch_ahead(again=True))
        self.study()
        self.devices.watch(lambda device_id: self.sync(device_id, auto=True))
        for f in self.cache.iterdir():
            # A Kindle file is needed for as long as the book is being read, to know how far into it a place is.
            if f.is_file() and time.time() - f.stat().st_mtime > (365 if f.suffix in (".azw3", ".mobi") else 30) * 86400:
                f.unlink(missing_ok=True)
        for f in self.kept.iterdir():
            if f.suffix == ".part" or "-" not in f.name:  # Quire was closed while it was making one
                f.unlink(missing_ok=True)

    def set_up_search(self) -> Job:
        """Install what searching Z-Library needs. Asking again while that goes on gives the same job."""
        if not self._setup or self._setup.state not in ("waiting", "running"):
            self._setup = self.jobs.start("setup", "setup", "Setting up the Z-Library search", 1, zlibrary_source.set_up)
        return self._setup

    # -- the text of books, for the ideas ---------------------------------
    def text(self, book_id: int) -> booktext.BookText:
        """The book as plain passages. Raises QuireError when it can't be read."""
        path, kind = self.readable(book_id)
        key = self._text_key(book_id, path)
        with self._texts_lock:
            if key in self._texts:
                self._texts.move_to_end(key)
                return self._texts[key]
        kept = self.cache / f"{book_id}-{key}.text"
        if kept.is_file():
            os.utime(kept)
            found = booktext.BookText.load(kept.read_text(encoding="utf-8"))
        else:
            found = booktext.read(path, kind)
            for old in self.cache.glob(f"{book_id}-*.text"):
                old.unlink(missing_ok=True)
            tmp = kept.with_name(f"{uuid.uuid4().hex}.part")
            try:
                tmp.write_text(found.dump(), encoding="utf-8")
                os.replace(tmp, kept)
            except OSError:  # a full disk, or another job is reading the same one: it is only there to save time
                tmp.unlink(missing_ok=True)
        with self._texts_lock:
            self._texts[key] = found
            while len(self._texts) > 4:
                self._texts.popitem(last=False)
        return found

    def _text_key(self, book_id: int, path: Path) -> str:
        source = self.lib.db.execute("SELECT group_concat(format || sha256, '|') FROM (SELECT * FROM files WHERE book=? ORDER BY format)", (book_id,)).fetchone()[0]
        return hashlib.sha256(f"t1|{source}|{path.suffix}".encode()).hexdigest()[:20]

    def here(self, book_id: int) -> int | None:
        """The passage the person has reached on their Kindle. None when it was never opened there."""
        place = self.lib.kindle(book_id)
        if not place or place["percent"] is None:
            return None
        text = self.text(book_id)
        spot = text.find_letters(self.lib.kindle_words(book_id), place["percent"])
        return spot.start if spot else text.at(place["percent"])

    def highlights(self, book_id: int) -> list[dict]:
        """The book's highlights in order, each with its note, and where in the text it is: passage, end, percent and chapter,
        which are None when the words can't be found."""
        marks = clippings.paired(self.lib.clippings(book_id))
        try:
            text = self.text(book_id) if marks else None
        except QuireError:
            text = None
        top = max((m["at"][1] for m in marks), default=0)
        for m in marks:
            place = self.lib.kindle(book_id) or {}
            reached = max(place.get("furthest") or 0, place.get("percent") or 0) or 100
            # Locations only have to choose between repeats of the same words, so a rough guess will do.
            near = m["at"][0] / 100 if m["location"][:1] == "~" else text and m["location"] and text.at_location(m["at"][0]) or (m["at"][0] / top * reached if top else None)
            spot = text and m["text"] and text.find(m["text"], near)
            chapter = text.chapter(spot.start) if spot else None
            m.update(passage=spot.start if spot else None, end=spot.end if spot else None, offset=spot.offset if spot else None, near=near,
                     percent=text.percent(spot.start) if spot else None, chapter=chapter.title if chapter else None)
        return marks

    def pages(self, book_id: int) -> dict[int, dict]:
        """{highlight or note: {page, about}} for those whose words are in the book. A PDF has real pages; elsewhere it is about where
        the page would be in print."""
        marks = [m for m in self.highlights(book_id) if m["passage"] is not None]
        if not marks:
            return {}
        text, pdf = self.text(book_id), self.readable(book_id)[1] == "pdf"
        out = {}
        for m in marks:
            page = text.passages[m["passage"]].part + 1 if pdf else text.words_before[m["passage"]] // WORDS_A_PAGE + 1
            for i in {m["id"], m["note_id"]} - {None}:
                out[i] = {"page": page, "about": not pdf}
        return out

    def passage(self, clipping_id: int) -> dict:
        """Where the reader should open for a highlight or note: {book, part, before, text}, where `before` is how many letters
        of that part come first. Only {book, percent} when its words can't be found, and {book, page} in a PDF."""
        row = next((c for c in self.lib.clippings() if c["id"] == clipping_id), None)
        if not row or not row["book"]:
            raise QuireError("That book isn't in your library.")
        book, (_, kind) = row["book"], self.readable(row["book"])
        key = row["key"].removesuffix(":note")
        for r in self.lib.db.execute("SELECT p.*, c.text FROM placed p JOIN clippings c ON c.id=p.clipping WHERE c.key=?", (key,)):
            return {"book": book, "part": r["spine"], "before": r["letters"], "text": r["text"]}
        marks = self.highlights(book)
        # A note opens at the words it was written on. An older version of one isn't paired, so it goes by its place.
        mark = next((m for m in marks if clipping_id in (m["id"], m["note_id"])), None)
        if mark is None:
            at = clippings.paired([row])[0]["at"][0]
            mark = next((m for m in marks if at and m["at"][0] <= at <= m["at"][1]), None)
        if mark and mark["passage"] is not None:
            passages = self.text(book).passages
            n = mark["passage"]
            part = passages[n].part
            if kind == "pdf":
                return {"book": book, "page": part + 1}
            before, i = mark["offset"], n - 1
            while i >= 0 and passages[i].part == part:
                before += len(sidecar.letters(passages[i].text))
                i -= 1
            return {"book": book, "part": part, "before": before, "text": mark["text"]}
        if kind == "pdf":
            return {"book": book, "page": int(row["page"]) if row["page"].isdecimal() else 1}
        return {"book": book, "percent": mark["near"] if mark else None}

    def study(self) -> None:
        """Let the ideas that are on, and the search inside books, read any book they haven't, in the background."""
        with self._texts_lock:
            if self._studying and self._studying.state == "waiting":
                return
            self._studying = self.jobs.start("ideas", "study", "Reading your books", 0, self._study)

    def _study(self, job: Job) -> None:
        eager = [i for i in self.ideas.active() if i.studies]
        books, indexed = [r[0] for r in self.lib.db.execute("SELECT id FROM books ORDER BY id")], self.inside.sources()
        self.inside.drop(indexed.keys() - set(books))
        job.total, changed, shown = len(books), False, time.monotonic()
        for book_id in books:
            job.step(self._title(book_id))
            job.tick()
            source = self.lib.db.execute("SELECT group_concat(sha256) FROM (SELECT sha256 FROM files WHERE book=? ORDER BY format)", (book_id,)).fetchone()[0]
            done = dict(self.lib.db.execute("SELECT idea, source FROM studied WHERE book=?", (book_id,)).fetchall())
            left = [i for i in eager if done.get(i.key) != f"{i.version}|{source}"]
            fresh = indexed.get(book_id) == (source or "")
            if not left and fresh:
                continue
            try:
                text = self.text(book_id)
            except QuireError:
                text = None
            except OSError:  # in use for a moment, so it's tried again next time
                log.info("book %s couldn't be read now", book_id, exc_info=True)
                continue
            except Exception:
                log.exception("book %s couldn't be read", book_id)
                text = None
            if not fresh:
                try:
                    self.inside.put(book_id, source or "", text)
                except sqlite3.Error:
                    log.exception("book %s can't be searched inside", book_id)
            for idea in left:
                try:
                    if text is not None:
                        idea.study(book_id, text)
                except Exception:
                    log.exception("%s failed on book %s", idea.key, book_id)
                try:
                    with self.lib.tx() as db:
                        db.execute("INSERT OR REPLACE INTO studied VALUES(?,?,?)", (idea.key, book_id, f"{idea.version}|{source}"))
                except sqlite3.IntegrityError:
                    break  # deleted meanwhile
            changed = changed or bool(left)
            if changed and time.monotonic() - shown > 20:  # the window redraws, but not for every book of a whole library
                changed, shown = False, time.monotonic()
                self.filled += 1
        self.filled += changed

    def dressed(self, book_id: int, there: int | None, progress=None, fmt: str = "azw3") -> Path | None:
        """The book's AZW3 or MOBI with what the ideas add to it, or None when it goes as it is.
        `there` is the size of the copy on the Kindle, or None without one. Only a first copy is added to. A copy with additions
        that is on the Kindle already goes again with the same text, so its place and highlights still fit."""
        book = self.lib.book(book_id)
        rows = self.lib.db.execute("SELECT format, sha256, made FROM files WHERE book=? ORDER BY format", (book_id,)).fetchall()
        # A PDF is never the source itself: that is the copy Quire made from it.
        source = [r[1] for r in rows if not r[2] and r[0] != "pdf"] or [r[1] for r in rows if r[0] in ("epub", "pdf")]
        stem = f"{book_id}-{hashlib.sha256('|'.join(['k2', *source]).encode()).hexdigest()[:16]}"
        details = hashlib.sha256(book["modified"].encode()).hexdigest()[:8]
        fresh = self.kept / f"{stem}-{details}-{uuid.uuid4().hex[:8]}.{fmt}"
        if there is not None:
            copies = sorted(self.kept.glob(f"{stem}-*.{fmt}"), key=lambda p: p.stat().st_mtime, reverse=True)
            same = next((p for p in copies if there in (0, p.stat().st_size)), None)  # 0 when the Kindle doesn't say
            if same is None or not faulty(same):
                return same and self._with_new_details(same, f"{stem}-{details}-", book_id, fresh)
            # It can make the Kindle stop, so that one isn't sent again. What follows makes another, like a first copy.
        ideas, have = self.ideas.dresses(), {f["format"]: f for f in book["formats"]}
        if not ideas or not ("epub" in have and not have["epub"]["drm"] or self.source_for(book, fmt) not in (None, "cbz")):
            return None
        tmp = self.kept / uuid.uuid4().hex
        try:
            epub, text = self.produce(book_id, "epub"), self.text(book_id)
            with Epub(epub) as plain:
                plain.metadata(with_cover=False)
                if plain.fixed_layout:
                    return None
            if not self._dress(ideas, book, text, epub, tmp.with_suffix(".epub")):
                return None
            meta = self.lib.meta(book_id)
            meta.uid = book["uuid"]
            convert.convert(tmp.with_suffix(".epub"), "epub", tmp.with_suffix(f".{fmt}"), fmt, meta, progress)
            os.replace(tmp.with_suffix(f".{fmt}"), fresh)
            # Another Kindle may have an earlier one, which is needed to read the place there.
            for old in sorted(self.kept.glob(f"{book_id}-*-*.{fmt}"), key=lambda p: p.stat().st_mtime)[:-4]:
                old.unlink(missing_ok=True)
            return fresh
        except Cancelled:
            raise
        except Exception:
            log.exception("book %s goes to the Kindle without additions", book_id)
            return None
        finally:
            for end in (".epub", f".{fmt}"):
                tmp.with_suffix(end).unlink(missing_ok=True)

    def _dress(self, ideas: list, book: dict, text, epub: Path, dest: Path) -> bool:
        """Write the book with what these ideas add. False when they had nothing to add."""
        ideas = list(ideas)
        while ideas:
            dressing = Dressing(epub)
            try:
                for idea in ideas:
                    try:
                        idea.dress(book, text, dressing)
                    except Cancelled:
                        raise
                    except Exception:
                        log.exception("%s couldn't add to book %s", idea.key, book["id"])
                        ideas.remove(idea)  # and what it did so far goes too: the others start again on a clean copy
                        break
                else:
                    if dressing.changed:
                        dressing.save(dest)
                    return dressing.changed
            finally:
                dressing.close()
        return False

    def _with_new_details(self, path: Path, now: str, book_id: int, dest: Path) -> Path:
        """This kept copy under the details as they are now. The text stays as it is."""
        if path.name.startswith(now):
            return path
        meta, tmp = self.lib.meta(book_id), dest.with_suffix(".part")
        try:
            MobiFile(path).with_details(tmp, meta.title, meta.authors, meta.cover)
            os.replace(tmp, dest)
            return dest
        except (QuireError, struct.error, IndexError):
            log.info("details could not be written into %s", path.name, exc_info=True)
            return path
        finally:
            tmp.unlink(missing_ok=True)

    def _size_there(self, device_id: str, fmt: str) -> dict[str, int]:
        """{short id: size} of the books on a Kindle that Quire sent. Its Kindle file counts before any other. An AZW3 on a Kindle
        that gets MOBI now doesn't count: the MOBI takes its place, and is a first copy."""
        files = self.devices.call(device_id, lambda d: d.list_books())
        return {f.tag: f.size for f in sorted(files, key=lambda f: f.format == fmt) if f.tag and (fmt == "azw3" or f.format != "azw3")}

    def close(self, busy: bool = False) -> bool:
        """False when some work wouldn't stop, in which case the program has to be ended outright. busy: something else still uses the library."""
        self.errands.close()
        if self._ahead:
            self._ahead.set()
        stopped = self.jobs.shutdown() and not busy
        self.devices.close()
        # The library is closed under nobody: Python crashes when that happens in the middle of a question. One that waits for the internet may take too long.
        end = time.monotonic() + .6
        for t in filter(None, [*self.errands.threads, self._looking]):
            t.join(max(0, end - time.monotonic()))
            stopped = stopped and not t.is_alive()
        self.found.close()
        self.inside.close()
        if stopped:
            self.lib.close()
        return stopped

    # -- adding books ----------------------------------------------------------------
    def import_files(self, paths: list[Path], names: dict[Path, str] | None = None, discard: Path | None = None) -> Job:
        names = names or {}

        def work(job: Job):
            try:
                each(job, paths, lambda p: names.get(p, p.name), lambda p: self.lib.add_file(p, names.get(p)))
            finally:
                self.fill_blanks([r["book"] for r in job.results if r.get("result") == "added"])
                if discard:
                    shutil.rmtree(discard, ignore_errors=True)
        return self.jobs.start("library", "import", "Adding books", len(paths), work, lambda: _discard(discard))

    def add_and_send(self, paths: list[Path], names: dict[Path, str], to: str, discard: Path | None = None) -> Job:
        """Add files and put the books straight on a device, or in the Kindle's mailbox when `to` is "email"."""
        try:
            where, send = self._emailer() if to == "email" else self._sender(to)
        except QuireError as e:  # unplugged a moment ago: the books are still worth keeping
            where, reason = "your device", str(e)

            def send(job, book_id):
                raise QuireError(reason)

        def work(job: Job):
            books: dict[int, dict] = {}  # two files of one book are sent once
            try:
                for p in paths:
                    name = names.get(p, p.name)
                    job.step(name)
                    try:
                        found = self.lib.add_file(p, names.get(p))
                        if books.get(found["book"], {}).get("result") != "added":
                            books[found["book"]] = found
                        job.tick()
                    except QuireError as e:
                        job.finish(name, False, str(e))
                    except OSError as e:
                        log.exception("adding %s", name)
                        job.finish(name, False, f"The file couldn't be copied ({e.strerror or e}).")
            finally:
                if discard:
                    shutil.rmtree(discard, ignore_errors=True)
            self.fill_blanks([i for i, found in books.items() if found["result"] == "added"])
            job.done = len(job.results)  # count afresh for the sending
            job.total, left = job.done + len(books), list(books)

            def one(book_id):
                found = books[book_id]
                try:
                    sent = send(job, book_id)
                except mail.MaybeSent:
                    raise
                except QuireError as e:
                    raise QuireError(f"It's in your library, but wasn't sent. {e}") from e
                finally:
                    left.remove(book_id)
                if found.get("format") == "pdf" and not sent.get("message"):
                    sent["message"] = "You already had this book in another format, so that was sent and not the PDF"
                if found.get("message") and not sent.get("message"):
                    sent["message"] = found["message"]
                return {**sent, "result": found["result"], "book": book_id}
            try:
                each(job, list(books), self._title, one)
            except Cancelled:
                for book_id in left:
                    job.finish(self._title(book_id), False, "It's in your library, but wasn't sent.")
                raise
        return self.jobs.start("mail" if to == "email" else "device", "addsend", f"Adding and sending to {where}", len(paths), work,
                               lambda: _discard(discard))

    def fill_blanks(self, ids: list[int], later: bool = False) -> Job | None:
        """Look books up online and fill in details they came without. Details they have are never changed.
        `later` is for books that are in the library already: their tags stay as they are."""
        sort = self.lib.setting("themes", False) and not later
        if not ids:
            return None

        def one(job, book_id):
            before = self.lib.meta(book_id)
            found = online.blanks(before)
            if later:
                found.pop("tags", None)
            if "tags" in found:  # a catalogue's labels say little to a reader
                found["tags"] = themes.themes(before.title, found["tags"], before.description or found.get("description", ""))
                if not found["tags"]:
                    del found["tags"]
            try:
                cover = online.fetch_cover(found["cover_url"]) if found.get("cover_url") else None
            except QuireError:
                cover = None  # the rest is still worth having
            now = self.lib.meta(book_id, with_cover=False)  # the person may have been editing meanwhile
            changes = {k: v for k, v in found.items() if k != "cover_url" and not getattr(now, k)}
            if changes:
                self.lib.update(book_id, changes)
            if cover and not self.lib.book(book_id)["cover"]:
                self.lib.set_cover(book_id, cover)
            sorted_into = self.themes_of(book_id)["themes"] if sort else []
            if sorted_into:
                self.lib.set_themes(book_id, sorted_into)
            self.filled += bool(changes or cover or sorted_into)
            with self._looked:
                self.lib.set_setting("looked", sorted({*self.lib.setting("looked", []), book_id}))
            if len(ids) > 5:
                time.sleep(1)  # a whole shelf at once would be rude
            return {"title": before.title, "filled": sorted(found)}
        return self._books_job("lookup", "details", "Looking up missing details", ids, one)

    def themes_of(self, book_id: int) -> dict:
        """The tags a book has, and the themes that suit it."""
        b, names = self.lib.book(book_id), {c["id"]: c["name"] for c in self.lib.categories()}
        labels = b["tags"] + [names[r[0]] for r in self.lib.db.execute("SELECT DISTINCT category FROM filed WHERE book=?", (book_id,)) if r[0] in names]
        try:
            text = "\n".join(p.text for p in self.text(book_id).passages)
        except (QuireError, OSError):  # locked, or only a scan: its details have to do
            text = ""
        return {"id": book_id, "title": b["title"], "tags": b["tags"], "themes": themes.themes(b["title"], labels, b["description"] or "", text)}

    # -- looking for the next book ------------------------------------------------------------------
    def language(self) -> str:
        """The language most of the library is in, such as "en"."""
        row = self.lib.db.execute("SELECT lower(substr(language,1,2)) AS l FROM books WHERE language<>'' GROUP BY l ORDER BY count(*) DESC LIMIT 1").fetchone()
        return row[0] if row else "en"

    def _ask(self, fetch, days: float, *asked, books: bool = False):
        """An answer that was kept, or a new one. One that is older than this is given at once all the same, and fetched again meanwhile."""
        kept = self.found.get(*asked)

        def again():
            answer = fetch()
            self.found.put(answer, *asked)
            if books:
                self.found.add(answer)
            return answer
        if not kept:
            return again()
        if kept[0] >= days:
            self.errands.add(repr(asked), again, 3)  # a name, because lists and filters can't be looked up as they are
        return kept[1]

    def owned(self, books: list[dict], urgency: int = 4) -> list[dict]:
        """Which of these are in the library already, and whose covers are on this computer. The other covers are fetched for the next time."""
        for b in books:
            b["owned"] = self.lib.match_book(b["title"], b["authors"])[0] if b["authors"] else None
            ident = cover_id(b)
            b["near"] = bool(ident) and self.found.cover(ident).exists()
            if ident and not b["near"] and self._ahead:  # only while the program itself runs
                self.errands.add(("cover", ident), lambda ident=ident: self.cover_of(ident, "M"), urgency)
        return books

    def cover_of(self, ident: int, size: str) -> Path:
        """A cover from Open Library, kept on this computer."""
        path = self.found.cover(ident, size)
        if not path.exists():
            data = online.fetch_cover(f"https://covers.openlibrary.org/b/id/{int(ident)}-{size}.jpg")
            if not data.startswith(b"\xff\xd8"):
                raise QuireError("That cover isn't a picture.")
            self.found.save_cover(ident, size, data)
        return path

    def explore(self, text: str, quick: bool = False, by: bool = False) -> list[dict]:
        """Search Open Library, for anything or for one author's books."""
        text, language, kind = " ".join(text.split()).lower(), self.language(), "author" if by else "search"
        if quick and (full := self.found.get(kind, text, False, language)):
            return self.owned(full[1])
        return self.owned(self._ask(lambda: online.explore(text, language, quick, by), 3, kind, text, quick, language, books=True))

    def browse(self, text: str, sift: dict, by: bool = False) -> list[dict]:
        """Books by what they are like: how long, how old, how well liked and on what theme."""
        text, language = " ".join(text.split()).lower(), self.language()
        sift = {k: v for k, v in sorted(sift.items()) if v}
        found = self._ask(lambda: online.browse(text, sift, language, by), 7, "browse", text, sift, language, *["author"] * by, books=True)
        if by:
            return self.owned([b for b in found if online.wrote(text, b["authors"])])
        # Open Library also looks through a book's other editions and its text. Books that name what was asked for come first, and are enough if there are some.
        asked = fold(text).split()
        named = [b for b in found if all(f" {w}" in f" {fold(' '.join([b['title'], b['subtitle'], *b['authors'], *b['themes']]))}" for w in asked)]
        return self.owned(named if len(named) > 7 else named + [b for b in found if b not in named])

    def known(self, text: str, sift: dict, most: int = 60, by: bool = False) -> list[dict]:
        """The books that fit among those Quire has come across before, which takes no time. Every word has to begin one of the book's."""
        asked, order = fold(text).split(), online.ORDERS.get(sift.get("order"), online.ORDERS["read"] if text else online.ORDERS["rating"])
        found = [b for words, b in self.found.books() if b["cover"] and (online.wrote(text, b["authors"]) if by else all(f" {w}" in words for w in asked)) and online.passes(b, sift)]
        begins = lambda b: bool(asked) and not fold(b["title"]).startswith(" ".join(asked))  # noqa: E731
        return self.owned([dict(b) for b in sorted(found, key=lambda b: (begins(b), order(b)))[:most]])

    def details(self, keys: list[str]) -> dict[str, str]:
        """What each of these books is about. Only what isn't known yet is asked for."""
        out = {}
        for k in dict.fromkeys(keys):
            kept = self.found.get("about", k)
            if kept and (kept[1] or kept[0] < 14):
                out[k] = kept[1]
        left = [k for k in dict.fromkeys(keys) if k not in out]
        for k, about in (online.details(left) if left else {}).items():
            self.found.put(about, "about", k)
            out[k] = about
        return out

    def fetch_ahead(self, again: bool = False) -> None:
        """Look up what the person is likely to open, in the background and unhurried: the books they have, and the pages of Discover."""
        if self._ahead:
            return self._ahead.set()
        if again:  # only once the program itself has started this
            return
        self._ahead = threading.Event()

        def work():
            while not self.errands.over:
                try:
                    self._fetch_ahead()
                except QuireError:
                    pass  # no internet now
                except Exception:
                    if not self.errands.over:
                        log.info("couldn't look things up ahead of time", exc_info=True)
                self._ahead.wait(DAY / 4)
                self._ahead.clear()
        self._looking = threading.Thread(target=work, daemon=True, name="ahead")
        self._looking.start()

    def _fetch_ahead(self) -> None:
        def breath() -> bool:
            time.sleep(.7)
            return self.errands.over
        # Books that were never looked up, because the internet was away or an older Quire was told not to.
        looked = set(self.lib.setting("looked", []))
        self.fill_blanks([i for i in self.lib.ids("") if i not in looked], later=True)
        for book_id in self.lib.ids(""):
            now = self.lib.meta(book_id, with_cover=False)
            kept = self.lib.readers(book_id, now.title)
            if kept is None or "source" not in kept:
                self.readers(book_id)
                if breath():
                    return
        self.recommended()
        mine = [name for name, _ in self._liked().most_common()]
        for name in [*mine, *(n for n in themes.NAMES if n not in mine)]:
            old = self.found.get("theme", name, self.language())
            books = self.themed(name, 8)
            self.details([b["key"] for b in books[:18]])
            if not old and breath():
                return

    def near(self, names: list[str]) -> list[dict]:
        """The person's own books on the same themes, those that share the most first."""
        found = []
        for b in self.lib.rows(self.lib.ids()[-1500:]):
            shared = len(set(names) & set(themes.themes(b["title"], b["tags"])))
            if shared:
                found.append((-shared, -b["rating"], b["id"], b))
        return [b for *_, b in sorted(found, key=lambda x: x[:3])[:4]]

    def readers(self, book_id: int) -> dict:
        """What Open Library knows of a book in the library: what readers gave it, how it begins and what it is about.
        It is kept beside the book's own details and changes none of them."""
        now = self.lib.meta(book_id, with_cover=False)
        kept = self.lib.readers(book_id, now.title)
        if kept is None or "source" not in kept:
            kept, lost = online.readers(now.title, now.authors, self.language()), False
            kept |= {"about": self.details([kept["key"]]).get(kept["key"], "") if kept else "", "source": ""}
            if not kept["about"] and not now.description:
                try:
                    kept["about"], kept["source"] = self.blurb(now.title, now.authors)
                except QuireError:
                    lost = True  # asked again the next time
            if not lost:
                self.lib.save_readers(book_id, now.title, kept)
        return kept | {"themes": themes.themes(now.title, now.tags)} if kept and (kept.get("key") or kept.get("about")) else {}

    def blurb(self, title: str, authors: list[str]) -> tuple[str, str]:
        """What a book is about, from somewhere else than Open Library."""
        return tuple(self._ask(lambda: online.blurb(title, authors, self.language()), 30, "blurb", title, authors))

    def _liked(self) -> Counter:
        """The themes of the books somebody has, those of the books they liked or read twice."""
        count: Counter = Counter()
        for b in self.lib.rows(self.lib.ids()[-1500:]):
            if b["rating"] not in (1, 2):
                count.update(dict.fromkeys(themes.themes(b["title"], b["tags"]), 2 if b["rating"] > 3 or b["status"] in ("reading", "read") else 1))
        return count

    def recommended(self) -> dict:
        """Books somebody might like next, by the themes of those they have, and what many people read this week. Asked for once a day."""
        liked, language = [name for name, _ in self._liked().most_common(4)], self.language()
        by_theme, popular = self._ask(lambda: online.recommended(liked, language), 1, "recommended", liked, language)
        if not self.found.books():
            self.found.add([b for books in (*by_theme, popular) for b in books])
        new = [[b for b in self.owned([dict(b) for b in books]) if not b["owned"]] for books in (*by_theme, popular)]
        *by_theme, popular = new
        picked, seen = [], set()
        for b in (b for row in zip_longest(*by_theme) for b in row if b):  # one of each theme in turn, and one book of each author
            if len(picked) < 18 and b["key"] not in seen and not seen & set(b["authors"][:1]):
                picked.append(b)
                seen |= {b["key"], *b["authors"][:1]}
        return {"themes": tuple(liked), "picked": picked, "popular": [b for b in popular if b["key"] not in seen][:18]}

    def themed(self, theme: str, urgency: int = 4) -> list[dict]:
        """Well-rated books on one theme that aren't in the library, for looking around."""
        if theme not in themes.NAMES:
            raise QuireError("Quire doesn't have that theme.")
        language = self.language()
        books = self._ask(lambda: online.themed(theme, language), 7, "theme", theme, language, books=True)
        return [b for b in self.owned(books, urgency) if not b["owned"]]

    def _same_cover(self, book: int, ident: int) -> None:
        """Give a book the cover it had in Discover, so that it looks the same once it is here. A small one isn't worth it when the file has its own."""
        try:
            data = self.cover_of(ident, "L").read_bytes()
            if height_of(data) >= 350 or not self.lib.book(book)["cover"]:
                self.lib.set_cover(book, data)
        except Exception as e:  # noqa: BLE001 - the book itself has arrived, with whatever cover the file had
            log.info("the cover from Discover wasn't used: %s", type(e).__name__)

    def acquire(self, key: str, agent: bool = False, cover: int | None = None) -> Job:
        """Download a search result into the library. cover: the number of the one it was shown with in Discover."""
        source, book = self.finder.result(key, agent)

        def one(job):
            dest = self.uploads / f"{uuid.uuid4().hex}.{book.format}"
            try:
                source.fetch(book, dest, lambda f: job.progress(f * .95))
                try:
                    formats.detect(dest)
                except QuireError as e:  # often a page asking to sign in
                    raise QuireError(f"{source.name} didn't send a book that Quire can open.") from e
                added = self.lib.add_file(dest, f"{safe_name(book.title, 80)}.{book.format}")
            finally:
                dest.unlink(missing_ok=True)
            if added["result"] == "added":
                if cover:
                    self._same_cover(added["book"], cover)
                self.fill_blanks([added["book"]])
            return added
        return self.jobs.start("online", "get", f"Getting it from {source.name}", 1, lambda job: each(job, [book], lambda b: b.title, lambda b: one(job)))

    def add_links(self, text: str, category: int | None = None, later: bool = False) -> Job:
        """Turn the web pages somebody pasted links to into books, in one of their categories, or in Essays. later: also on the list of blogs to read."""
        links = articles.links_in(text)
        if not links:
            raise QuireError("Paste a link to a page, such as https://example.com/essay.")
        if len(links) > articles.MOST:
            raise QuireError(f"That's {len(links)} links. Quire takes up to {articles.MOST} at a time.")

        def shelf() -> tuple[int, str]:
            all_of = self.lib.categories()
            found = next((c for c in all_of if c["id"] == category), None) or next((c for c in all_of if c["name"].casefold() == "essays"), None)
            return (found["id"], found["name"]) if found else (self.lib.save_category(None, "Essays", "green", None), "Essays")

        def known(url):
            page = articles.same_page(url)
            for book, value in self.lib.db.execute("SELECT book, value FROM identifiers WHERE kind='url'").fetchall():
                if re.match(r"https?://", value) and articles.same_page(value) == page:
                    return {"result": "duplicate", "book": book, "title": self._title(book)}
            return None

        def kept(done):
            if later and done.get("book"):
                self.lib.put_on_list(self.web.list_id(), [done["book"]])
            return done

        def one(job, url):
            if found := known(url):
                return found
            folder = self.uploads / uuid.uuid4().hex
            folder.mkdir()
            try:
                path, article, said = articles.fetch(url, folder, job.progress)
                if article:  # a shortened link leads to an address of its own
                    if article.url != url and (found := known(article.url)):
                        return found
                    url = article.url
                name = Path(urllib.parse.unquote(urllib.parse.urlsplit(url).path)).stem
                added = self.lib.add_file(path, None if article else f"{safe_name(name, 80)}{path.suffix}", alone=bool(article))
            finally:
                shutil.rmtree(folder, ignore_errors=True)
            if added["result"] == "added":
                self.lib.update(added["book"], {"identifiers": {**self.lib.book(added["book"])["identifiers"], "url": url}})
                where, added["where"] = shelf()
                self.lib.shelve(where, [added["book"]])
                if not article:
                    self.fill_blanks([added["book"]])
            # A second page with the same title and author is quite usual on a website, so that isn't worth a word.
            added["message"] = said or ("" if article else added.get("message", ""))
            return added
        return self.jobs.start("online", "links", "Getting pages", len(links), lambda job: each(job, links, lambda u: u, lambda u: kept(one(job, u))))

    def import_path(self, text: str) -> Job:
        path = _named_path(text)
        if not path.is_absolute() or not path.exists():
            raise QuireError("That file or folder doesn't exist. Paste its full path.")
        if path.is_file():
            return self.import_files([path])
        if sys.platform == "darwin":
            try:
                os.listdir(path)
            except PermissionError as e:
                raise QuireError("Your Mac didn't let Quire look in that folder. Allow it in System Settings, Privacy & Security, "
                                 "Files and Folders, then try again.") from e
        if _unpacked(path):
            return self._import_found([path])
        if any(same_place(p, self.lib.root) for p in (path.resolve(), *path.resolve().parents)):
            raise QuireError("That folder is Quire's own library.")
        if (path / "metadata.db").is_file():
            return self.import_calibre(path)
        found = []
        for folder, dirs, files in os.walk(path):
            dirs[:] = [d for d in dirs if d[:1] not in ".$" and not same_place(Path(folder, d), self.lib.root)]
            found += [Path(folder, d) for d in sorted(dirs) if _unpacked(Path(folder, d))]
            dirs[:] = [d for d in dirs if not _unpacked(Path(folder, d))]
            found += [Path(folder, f) for f in sorted(files) if Path(f).suffix.lower().lstrip(".") in BOOK_EXTS
                      and f != "My Clippings.txt" and f[:2] != "._"]  # a Mac's notes about a file, on disks of other systems
        if not found:
            raise QuireError("There are no books in that folder.")
        return self._import_found(found)

    def _import_found(self, found: list[Path]) -> Job:
        """Add files, and books that Apple Books keeps as a folder."""
        def one(job, path):
            if not path.is_dir():
                return self.lib.add_file(path)
            folder = self.uploads / uuid.uuid4().hex
            folder.mkdir()
            try:
                return self.lib.add_file(_pack(path, folder / "book.epub"), path.name)
            finally:
                _discard(folder)

        def work(job):
            try:
                each(job, found, lambda p: p.name, lambda p: one(job, p))
            finally:
                self.fill_blanks([r["book"] for r in job.results if r.get("result") == "added"])
        return self.jobs.start("library", "import", "Adding books", len(found), work)

    def import_calibre(self, root: Path) -> Job:
        """Copy a calibre library, details and covers included. The original is only read."""
        with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
            try:
                for end in ("", "-wal"):  # the second holds recent changes, if calibre is open
                    if (root / f"metadata.db{end}").is_file():
                        shutil.copyfile(root / f"metadata.db{end}", Path(tmp) / f"m.db{end}")
            except OSError as e:
                raise QuireError("That calibre library can't be read. Close calibre and try again.") from e
            db = sqlite3.connect(Path(tmp) / "m.db")
            db.row_factory = sqlite3.Row
            try:
                books = [dict(r) for r in db.execute("SELECT id,title,sort,author_sort,timestamp,pubdate,series_index,path,uuid,has_cover FROM books")]
                many = lambda sql: _group(db.execute(sql))  # noqa: E731
                authors = many("SELECT l.book, a.name FROM books_authors_link l JOIN authors a ON a.id=l.author ORDER BY l.id")
                tags = many("SELECT l.book, t.name FROM books_tags_link l JOIN tags t ON t.id=l.tag")
                series = many("SELECT l.book, s.name FROM books_series_link l JOIN series s ON s.id=l.series")
                publishers = many("SELECT l.book, p.name FROM books_publishers_link l JOIN publishers p ON p.id=l.publisher")
                ratings = many("SELECT l.book, r.rating FROM books_ratings_link l JOIN ratings r ON r.id=l.rating")
                languages = many("SELECT l.book, g.lang_code FROM books_languages_link l JOIN languages g ON g.id=l.lang_code")
                comments = many("SELECT book, text FROM comments")
                files = many("SELECT book, format || '|' || name FROM data")
                ids: dict[int, dict] = {}
                for r in db.execute("SELECT book,type,val FROM identifiers"):
                    ids.setdefault(r[0], {})[r[1]] = r[2]
            except sqlite3.DatabaseError as e:
                raise QuireError("That calibre library can't be read.") from e
            finally:
                db.close()

        def one(b):
            try:
                b["uuid"] = str(uuid.UUID(str(b["uuid"])))
            except ValueError:
                b["uuid"] = str(uuid.uuid4())
            if self.lib.db.execute("SELECT 1 FROM books WHERE uuid=?", (b["uuid"],)).fetchone():
                return {"result": "duplicate"}
            folder = beside(root, b["path"] or "")
            if folder is None or not within(root, folder):
                raise QuireError("This book's folder is outside the calibre library.")
            have: dict[str, Path] = {}
            skipped = []
            for entry in files.get(b["id"], []):
                label, _, name = entry.partition("|")
                if label.upper().startswith("ORIGINAL_"):  # calibre's own backup from before a conversion
                    continue
                path = beside(folder, f"{name}.{label.lower()}")
                try:
                    fmt = formats.detect(path) if path and within(folder, path) and path.is_file() else None
                except (QuireError, OSError):
                    fmt = None
                if fmt is None or fmt in have:
                    skipped.append(label.upper())
                else:
                    have[fmt] = path
            if not have:
                raise QuireError("None of this book's files are in a format Quire supports.")
            digests = {fmt: sha256_file(path) for fmt, path in have.items()}
            if all(self.lib.with_file(d) for d in digests.values()):
                return {"result": "duplicate"}
            cover = folder / "cover.jpg"
            pub = (b["pubdate"] or "")[:10]
            m = Meta(title=b["title"], authors=[a.replace("|", ",") for a in authors.get(b["id"], [])],
                     series=(series.get(b["id"]) or [""])[0], series_index=b["series_index"] if b["id"] in series else None,
                     publisher=(publishers.get(b["id"]) or [""])[0], pubdate="" if pub.startswith("0101") else pub,
                     language=language_tag((languages.get(b["id"]) or [""])[0]), description=(comments.get(b["id"]) or [""])[0],
                     tags=tags.get(b["id"], []), identifiers=ids.get(b["id"], {}),
                     cover=cover.read_bytes() if cover.is_file() else None)
            stamp = re.sub(r"^(\d{4}-\d\d-\d\d)[ T](\d\d:\d\d:\d\d).*$", r"\1T\2.000000Z", b["timestamp"] or "")
            added = stamp if re.match(r"\d{4}-\d\d-\d\dT", stamp) else None
            staged = []
            try:
                for fmt, path in have.items():
                    staged.append((*self.lib._stage(path, digests[fmt]), fmt, _locked(path, fmt)))
                book_id = self.lib.create(m, [(tmp, fmt, digest, drm) for tmp, digest, fmt, drm in staged], added=added,
                                          rating=min(5, int((ratings.get(b["id"]) or [0])[0] + 1) // 2),
                                          sorts=(b["sort"] or "", b["author_sort"] or ""), uid=b["uuid"])
            finally:
                for tmp, *_ in staged:
                    tmp.unlink(missing_ok=True)
            return {"result": "added", "book": book_id,
                    "message": f"Left out: {', '.join(skipped)} (missing, or a kind Quire doesn't handle)" if skipped else ""}

        return self.jobs.start("library", "import", "Copying your calibre library", len(books),
                               lambda job: each(job, books, lambda b: b["title"], one))

    # -- producing files -----------------------------------------------------------------
    def source_for(self, book: dict, target: str) -> str | None:
        """The format to convert from, or None when it can't be done."""
        have = {f["format"]: f for f in book["formats"]}
        return next((s for s in SOURCES if s in have and s != target and not have[s]["drm"] and convert.can_convert(s, target)), None)

    def produce(self, book_id: int, target: str, progress=None, source: str | None = None) -> Path:
        """An up-to-date file in the target format, made from the library's best source and cached."""
        book = self.lib.book(book_id)
        have = {f["format"]: f for f in book["formats"]}
        if source:
            pass
        elif target == "epub" and "epub" in have and not have["epub"]["drm"]:
            source = "epub"
        else:
            source = self.source_for(book, target)
        if source is None:
            locked = [f for f in book["formats"] if f["drm"]]
            if locked and len(locked) == len(book["formats"]):
                raise QuireError("This book is locked with DRM, so Quire can't convert it.")
            raise QuireError(f"Quire can't make {target.upper()} from the formats this book has.")
        path = self.lib.file(book_id, source)
        digest = self.lib.db.execute("SELECT sha256 FROM files WHERE book=? AND format=?", (book_id, source)).fetchone()[0]
        key = hashlib.sha256(f"5|{digest}|{book['modified']}|{book['uuid']}|{target}".encode()).hexdigest()[:20]
        out = self.cache / f"{book_id}-{key}.{target}"
        if out.is_file():
            os.utime(out)
            return out
        meta = self.lib.meta(book_id)
        meta.uid = book["uuid"]
        tmp = self.cache / f"{uuid.uuid4().hex}.{target}"
        try:
            convert.convert(path, source, tmp, target, meta, progress)
            os.replace(tmp, out)
        finally:
            tmp.unlink(missing_ok=True)
        for old in self.cache.glob(f"{book_id}-*.{target}"):
            if old != out:
                try:
                    old.unlink()
                except OSError:
                    pass
        return out

    def current(self, book: dict, fmt: str) -> tuple[Path, str]:
        """(the library's own file, note). A Kindle file is copied with the details as edited in Quire."""
        path = self.lib.file(book["id"], fmt)
        if fmt not in ("azw3", "azw", "mobi", "prc") or any(f["format"] == fmt and f["drm"] for f in book["formats"]):
            return path, ""
        out = None
        try:
            was, meta = formats.read(path, fmt, path.name), self.lib.meta(book["id"])
            if was.title == meta.title and was.authors == meta.authors and was.cover == meta.cover:
                return path, ""
            seen = path.stat()
            key = hashlib.sha256(f"d1|{seen.st_mtime_ns}|{seen.st_size}|{book['modified']}".encode()).hexdigest()[:20]
            out = self.cache / f"{book['id']}-{key}.{fmt}"
            if not out.is_file():
                tmp = self.cache / f"{uuid.uuid4().hex}.{fmt}"
                try:
                    MobiFile(path).with_details(tmp, meta.title, meta.authors, None if was.cover == meta.cover else meta.cover)
                    os.replace(tmp, out)
                finally:
                    tmp.unlink(missing_ok=True)
            os.utime(out)
            return out, ""
        except (QuireError, struct.error, IndexError):
            log.info("details could not be written into %s", path.name, exc_info=True)
            return path, "Sent with the details it came with: your changes couldn't be written into this file"

    def best_for(self, book_id: int, profile: str, progress=None) -> tuple[Path, str, str]:
        """(file, format, note) to put on a device."""
        book = self.lib.book(book_id)
        have = {f["format"]: f for f in book["formats"]}
        first = PROFILES[profile][0]
        if first in ("azw3", "mobi", "epub"):
            # Prefer a fresh copy that carries the details as edited in Quire.
            if self.source_for(book, first) == "epub" or (first == "epub" and "epub" in have and not have["epub"]["drm"]):
                return self.produce(book_id, first, progress), first, ""
        ready = [f for f in PROFILES[profile] if f in have]
        plain = [f for f in ready if not have[f]["drm"] and f != "txt"]
        if plain:
            if first == "mobi" and plain[0] in ("mobi", "prc", "azw3", "azw") and MobiFile(self.lib.file(book_id, plain[0])).kf8:
                return self.produce(book_id, first, progress, plain[0]), first, ""  # an AZW3, or a MOBI with one inside
            if first == "azw3" and plain[0] == "azw3" and faulty(self.lib.file(book_id, "azw3")):  # one that came back from a Kindle
                return self.produce(book_id, first, progress, "azw3"), first, ""
            path, note = self.current(book, plain[0])
            return path, plain[0], note
        if self.source_for(book, first):
            return self.produce(book_id, first, progress), first, ""
        if ready:  # locked files still open on the reader they were bought for
            return self.lib.file(book_id, ready[0]), ready[0], ""
        raise QuireError("This book has no format this device can open, and Quire can't convert it.")

    def convert_books(self, ids: list[int], target: str) -> Job:
        if target not in ("epub", "azw3", "mobi"):
            raise QuireError("Quire converts to EPUB, AZW3 and MOBI.")

        def one(job, book_id):
            book = self.lib.book(book_id)
            if any(f["format"] == target for f in book["formats"]):
                return {"title": book["title"], "message": f"Already has {target.upper()}", "result": "same"}
            path = self.produce(book_id, target, job.progress)
            self.lib.add_format(book_id, path, target, made=True)
            return {"title": book["title"], "book": book_id}
        return self._books_job("library", "convert", f"Converting to {target.upper()}", ids, one)

    def _books_job(self, pool, kind, label, ids, one) -> Job:
        ids = list(dict.fromkeys(ids))
        if not ids:
            raise QuireError("Select at least one book first.")

        return self.jobs.start(pool, kind, label, len(ids),
                               lambda job: each(job, ids, self._title, lambda book_id: one(job, book_id)))

    def _title(self, book_id: int) -> str:
        row = self.lib.db.execute("SELECT title FROM books WHERE id=?", (book_id,)).fetchone()
        return row[0] if row else f"Book {book_id}"

    def export(self, ids: list[int], folder: str) -> Job:
        dest = _named_path(folder)
        if not dest.is_absolute() or not dest.is_dir():
            raise QuireError("That folder doesn't exist. Paste its full path.")

        def one(job, book_id):
            book = self.lib.book(book_id)
            for f in book["formats"]:
                path = self.produce(book_id, "epub") if f["format"] == "epub" and not f["drm"] else self.current(book, f["format"])[0]
                part = dest / f".{uuid.uuid4().hex}.part"
                try:
                    shutil.copyfile(path, part)
                    os.replace(part, free_name(dest, f["name"]))
                finally:
                    part.unlink(missing_ok=True)
            return {"title": book["title"]}
        return self._books_job("library", "export", f"Saving copies to {dest.name or dest}", ids, one)

    # -- devices --------------------------------------------------------------------------
    def device_name(self, book: dict, fmt: str) -> str:
        author = safe_name(book["authors"][0] if book["authors"] else "Unknown", 30, "Unknown")
        return f"{safe_name(book['title'], 60)} - {author} [q{book['uuid'][:8]}].{fmt}"

    def send(self, device_id: str, ids: list[int]) -> Job:
        name, one = self._sender(device_id)
        return self._books_job("device", "send", f"Sending to {name}", ids, one)

    def _sender(self, device_id: str):
        """(device name, function that puts one book on it)."""
        info = next((d for d in self.devices.list() if d["id"] == device_id), None)
        if info is None:
            raise QuireError("That device is no longer connected.")

        there: dict | None = None  # what is on it already

        def one(job, book_id):
            """Convert if needed and copy one book."""
            nonlocal there
            if not self.devices.connected(device_id):  # don't convert a whole shelf for a Kindle that has gone
                now = next((d for d in self.devices.list() if d["id"] == device_id), {})
                raise QuireError(now.get("problem") or f"{info['name']} was disconnected.")
            book = self.lib.book(book_id)
            path, takes = None, self.devices.call(device_id, lambda d: d.takes, transfer=True)
            first = PROFILES[takes][0]
            if info["profile"] == "kindle" and (self.ideas.dresses() or any(self.kept.glob(f"{book_id}-*.{first}"))):
                if there is None:
                    there = self._size_there(device_id, first)
                size = there.get(book["uuid"][:8])
                path = self.dressed(book_id, size, lambda f: job.progress(f * 0.5), first)
            path, fmt, note = (path, first, "") if path else self.best_for(book_id, takes, lambda f: job.progress(f * 0.5))
            name = self.device_name(book, fmt)
            self.devices.call(device_id, lambda d: d.send(path, name, lambda f: job.progress(0.5 + f * 0.5)), transfer=True)
            if info["profile"] in ("kindle", "kobo"):
                self.lib.add_aboard(device_id, info["name"], info["profile"], book_id)
            if info["profile"] == "kindle" and fmt in ("azw3", "mobi", "azw", "prc"):
                self._send_cover(device_id, book, path)
            if info["profile"] == "kindle":
                self.ideas.each("sent", device_id, book, name, path)
            if any(f["format"] == fmt and f["drm"] for f in book["formats"]):
                note = ("Locked with DRM. Kindle books in this format need more than the file, so if it doesn't open, "
                        "download it again from Amazon" if fmt == "kfx" else "Locked with DRM: opens only on the account that bought it")
            return {"title": book["title"], "message": note}
        return info["name"], one

    def _send_cover(self, device_id: str, book: dict, path: Path) -> None:
        """The Kindle looks for a cover named after the id inside the file."""
        cover = self.lib.cover_path(book["id"])
        try:
            exth = MobiFile(path).main
            ident, kind = (exth.text(113) or [""])[0], (exth.text(501) or ["EBOK"])[0]
            data = to_jpeg(cover.read_bytes(), (330, 470), 80) if book["cover"] and cover.is_file() else None
            if data and re.fullmatch(r"[\w-]{8,64}", ident) and re.fullmatch(r"[A-Z]{4}", kind):
                self.devices.call(device_id, lambda d: d.thumbnail(f"thumbnail_{ident}_{kind}_portrait.jpg", data), transfer=True)
        except (QuireError, OSError):
            log.info("no cover was sent for book %s", book["id"])

    def _aboard(self, device_id: str, files: list) -> None:
        """Remember which library books are on a Kindle or Kobo, so that nobody is asked to send them again."""
        info = next((d for d in self.devices.list() if d["id"] == device_id), None)
        if info and info["profile"] in ("kindle", "kobo"):
            self.filled += self.lib.set_aboard(device_id, info["name"], info["profile"], {f.book for f in files if f.book})

    def device_books(self, device_id: str) -> list[dict]:
        files = self.devices.call(device_id, lambda d: d.list_books())
        sure, own = self._match(files), self.small.names()
        self._aboard(device_id, files)
        out = []
        for f in files:
            maybe = sure.get(f.id)
            out.append({"id": f.id, "name": f.name, "title": f.title, "path": f.path, "size": f.size, "format": f.format,
                        "modified": f.modified, "book": f.book or maybe, "sure": bool(f.book) or not maybe, "sent": bool(f.tag), "small": f.name in own})
        out.sort(key=lambda f: match_key(f["title"]))
        return out

    def _match(self, files: list) -> dict[str, int]:
        """Fill in .book where it is certain which library book a file is. Returns {file id: book} for likely ones."""
        tags, ids, likely = {}, set(), {}
        for book_id, uid in self.lib.db.execute("SELECT id, uuid FROM books"):
            tags[uid[:8]] = book_id
            ids.add(book_id)
        came, own = self.lib.setting("fetched", {}), self.small.names()  # Amazon's own files often have names that say nothing
        for f in files:
            if f.name in own:  # one of Quire's small books, even if a copy of it is in the library
                continue
            book, sure = came.get(f"{f.size}|{f.name}"), True
            if f.tag in tags:
                book = tags[f.tag]
            elif book not in ids:  # also a book sent from another library
                guess = formats.guess_from_name(TAG.sub("", Path(f.name).stem), title_first=True)
                book, sure = self.lib.match_book(guess.title, guess.authors)
            if book and sure:
                f.book = book
            elif book:
                likely[f.id] = book
        return likely

    def import_from_device(self, device_id: str, files: list[dict]) -> Job:
        if not files:
            raise QuireError("Select at least one book first.")

        def work(job):
            with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
                def one(f):
                    result = self._take(job, device_id, f["id"], f["name"], Path(tmp))
                    if self._is_locked(result["book"]):
                        result["message"] = "Copied, but locked with DRM: it can't be read or converted here"
                    return result
                each(job, files, lambda f: f["name"], one)
        return self.jobs.start("device", "fetch", "Copying from device", len(files), work)

    def _take(self, job, device_id: str, file_id: str, name: str, tmp: Path) -> dict:
        """Copy one book from a device into the library."""
        dest = tmp / f"{uuid.uuid4().hex}{Path(name).suffix.lower()}"
        self.devices.call(device_id, lambda d: d.fetch(file_id, dest, lambda x: job.progress(x * 0.9), name), transfer=True)
        size = dest.stat().st_size
        try:
            result = self.lib.add_file(dest, name, title_first=True)
            came = {**self.lib.setting("fetched", {}), f"{size}|{name}": result["book"]}
            self.lib.set_setting("fetched", dict(list(came.items())[-5000:]))
        finally:
            dest.unlink(missing_ok=True)
        return result

    def _take_new(self, job, device_id: str, found: list) -> list[str]:
        """Copy the books that are only on the Kindle, and return their titles. One that was in the library before was
        deleted there on purpose, and one that may be there under another name could be a second copy. Both are left alone."""
        likely, own = self._match(found), self.small.names()
        here = set(self.lib.ids())
        met = dict.fromkeys(self.lib.setting("met", []))
        met |= dict.fromkeys(k for k, book in self.lib.setting("fetched", {}).items() if book not in here)
        key = lambda f: f"{f.size}|{f.name}"  # noqa: E731
        new = [f for f in found if not f.book and f.id not in likely and f.name not in own and key(f) not in met
               and f.format != "txt" and "dictionaries" not in f.path.lower().split("/")]
        met |= dict.fromkeys(key(f) for f in found if f.book)
        titles = []
        try:
            if new and self.lib.setting("copy", True):
                job.total = len(new)
                with tempfile.TemporaryDirectory(prefix="quire-") as tmp:
                    for f in new:
                        job.step(f.title)
                        try:
                            result = self._take(job, device_id, f.id, f.name, Path(tmp))
                            f.book = result["book"]
                            titles += [result.get("title") or f.title] if result["result"] == "added" else []
                        except QuireError as e:
                            if not self.devices.connected(device_id):
                                raise
                            log.info("%s wasn't copied from the Kindle: %s", f.name, e)  # a file nothing can be made of isn't copied again each time
                        met[key(f)] = None
                        job.tick()
        finally:
            self.lib.set_setting("met", list(met)[-5000:])
        return titles

    def _is_locked(self, book_id: int) -> bool:
        formats_ = self.lib.book(book_id)["formats"]
        return bool(formats_) and all(f["drm"] for f in formats_)

    def delete_from_device(self, device_id: str, files: list[dict]) -> Job:
        if not files:
            raise QuireError("Select at least one book first.")

        def work(job):
            each(job, files, lambda f: f["name"], lambda f: self.devices.call(device_id, lambda d: d.delete(f["id"], f["name"]), transfer=True))
            try:
                self._aboard(device_id, self.devices.call(device_id, self._matched, transfer=True))
            except QuireError:
                pass  # unplugged by now, and looked at the next time
        return self.jobs.start("device", "remove", "Removing from device", len(files), work)

    def sync(self, device_id: str, auto: bool = False) -> Job:
        if any(d["id"] == device_id and d["profile"] == "kobo" for d in self.devices.list()):
            return self.jobs.start("device", "sync", "Syncing with your Kobo", 1, lambda job: self._sync_kobo(job, device_id))
        return self._sync_kindle(device_id, auto)

    def _sync_kobo(self, job, device_id: str) -> None:
        """Save a Kobo's highlights, notes and reading progress, and copy the books that are only there. Nothing on it is changed."""
        found = self.devices.call(device_id, self._matched, transfer=True)
        copied, known = self._take_new(job, device_id, found), {f.id: f.book for f in found if f.book}
        self._aboard(device_id, found)
        kept = self.devices.call(device_id, lambda d: d.remembered(), transfer=True)
        for file, mark in kept.marks:
            mark.book = known.get(file)
        new = self.lib.add_clippings([m for _, m in kept.marks])
        moved = sum(self.lib.set_kindle(known[file], percent, percent, when, device="Kobo") for file, (percent, when) in kept.places.items() if file in known)
        result = {"highlights": new, "books": moved, "copied": copied, "said": [], "from": "Kobo"}
        self.synced = {"id": job.id, "device": device_id, "at": time.time(), **result}
        job.results = [{"title": "", "ok": True, "message": "", **result}]

    def _sync_kindle(self, device_id: str, auto: bool) -> Job:
        """Save the Kindle's highlights, notes and reading progress, and copy the books that are only there. Nothing on the Kindle is changed."""
        copied = []

        def attempt(job):
            job.done = 0
            data = self.devices.call(device_id, lambda d: d.clippings(), transfer=True)
            # Kept until the ideas have been told, because a sync can stop half-way and the next one finds nothing new.
            untold = self.lib.setting("untold") or {
                "after": self.lib.db.execute("SELECT coalesce(max(id), 0) FROM clippings").fetchone()[0], "moved": {}}
            self.lib.set_setting("untold", untold)
            rest, answers = self.small.split(clippings.parse(data) if data else [])
            self.lib.add_clippings(rest)
            found = self.devices.call(device_id, self._matched, transfer=True)
            copied.extend(self._take_new(job, device_id, found))
            self._aboard(device_id, found)
            job.done, files = 0, [f for f in found if f.book]
            sync = Sync(self, job, device_id, found, [dict(r) for r in self.lib.db.execute(
                "SELECT * FROM clippings WHERE id>? ORDER BY id", (untold["after"],))])
            job.total, new = len(files) + 1, len(sync.new)
            job.tick()
            for f in files:
                job.step(f.title)
                before = self.lib.kindle(f.book)
                try:
                    if self._save_place(f.book, *self.devices.call(device_id, lambda d: d.reading(f), transfer=True)):
                        untold["moved"].setdefault(str(f.book), before)
                        self.lib.set_setting("untold", untold)
                finally:
                    job.tick()
            sync.moved = {int(i): (before, now) for i, before in untold["moved"].items() if (now := self.lib.kindle(int(i)))}
            self._tell_ideas(sync, answers)
            self.lib.set_setting("untold", None)
            self.synced = {"id": job.id, "device": device_id, "at": time.time(), "highlights": new, "books": len(sync.moved), "copied": copied, "said": sync.said}
            job.results = [{"title": "", "ok": True, "message": "", "highlights": new, "books": len(sync.moved), "copied": copied, "said": sync.said}]

        def work(job):
            for left in (2, 1, 0) if auto else (0,):
                try:
                    return attempt(job)
                except QuireError as e:
                    if not left or not self.devices.connected(device_id):
                        if auto:
                            log.info("a Kindle wasn't synced: %s", e)
                        raise
                    time.sleep(1)  # just plugged in, and still waking up
        return self.jobs.start("device", "sync", "Syncing with your Kindle", 1, work)

    def _tell_ideas(self, sync: Sync, answers: dict[int, list]) -> None:
        for small_id, items in answers.items():
            small = self.small.get(small_id)
            try:
                self.ideas.all[small.idea].answered(small, items, sync)
                self.small.answered(small_id, items)
            except QuireError as e:
                sync.say(str(e))
            except Cancelled:
                raise
            except Exception:
                log.exception("%s couldn't handle an answer", small and small.idea)
        self.ideas.each("synced", sync)
        try:
            self.small.deliver(sync.device_id)
        except QuireError as e:  # they go next time
            log.info("small books weren't sent: %s", e)
        except Cancelled:
            raise
        except Exception:
            log.exception("small books weren't sent")

    def _matched(self, device) -> list:
        """The device's books that are certainly in the library, with .book filled in."""
        files = device.list_books()
        self._match(files)
        return files

    def _save_place(self, book_id: int, sidecars: list[bytes], head: bytes) -> bool:
        places = [p for p in map(sidecar.place, sidecars) if p]
        if not places:
            return False
        here = max(places, key=lambda p: p.read_at)
        length, words, notes = self._own_copy(book_id, here.last, sidecar.text_length(head))
        if notes and here.last >= notes:
            return False  # one of the notes that an idea added is open, which isn't a place in the book
        percent = lambda offset: round(min(100.0, 100 * offset / length), 2) if length else None  # noqa: E731
        self.ideas.words = words  # for a judge that wants to know the page itself
        furthest = percent(here.furthest)
        if notes and here.furthest >= notes:  # so was one before
            furthest = max(percent(here.last), (self.lib.kindle(book_id) or {}).get("furthest") or 0)
        last = percent(here.last)
        if last != percent(here.last):  # the words have to belong to the place that is kept
            words = self.lib.kindle_words(book_id)
        return self.lib.set_kindle(book_id, last, furthest, here.read_at, words)

    def _own_copy(self, book_id: int, offset: int, length: int | None) -> tuple[int | None, str, int | None]:
        """(where the text ends, the letters that begin the page, where notes added by an idea begin), from Quire's own copy
        of the file on the Kindle. The length a Kindle book states counts its styles too, so on its own it makes every place look too early."""
        own = [self.lib.folder(book_id) / f"*{e}" for e in (".azw3", ".azw", ".mobi", ".prc")]
        made = [p for folder in (self.kept, self.cache) for e in (".azw3", ".mobi") for p in folder.glob(f"{book_id}-*{e}")]
        for path in [p for g in own for p in g.parent.glob(g.name)] + made:
            try:
                with open(path, "rb") as f:
                    if not length or sidecar.text_length(f.read(sidecar.HEAD)) != length:
                        continue
                book = MobiFile(path)
                raw = book.raw_text(book.main)[:book.text_end(book.main)]
                if path.parent == self.cache:
                    os.utime(path)  # still in use
                back = raw.find(b'id="quire-back"')  # notes that an idea added after the last page aren't part of the book
                notes = raw.find(b'class="quire-note"', back) if back > 0 else -1  # turning the last page leads only to their heading
                return back if back > 0 else len(raw), sidecar.letters_at(raw, offset, book.main.codec), notes if notes > 0 else None
            except (OSError, QuireError, struct.error, IndexError):
                log.info("the place in %s couldn't be read", path.name, exc_info=True)
        return length, "", None

    def add_clippings(self, data: bytes) -> dict:
        items = clippings.parse(data)
        if not items:
            raise QuireError("Quire found no highlights in that file.")
        rest, _ = self.small.split(items)  # answers count only when they come from the Kindle itself
        return {"found": len(items), "added": self.lib.add_clippings(rest)}

    # -- Send to Kindle ------------------------------------------------------------------------
    def for_amazon(self, book_id: int, progress=None) -> tuple[Path, str]:
        """Amazon's service takes EPUB and PDF, and rejects AZW3 and MOBI."""
        book = self.lib.book(book_id)
        have = {f["format"]: f for f in book["formats"]}
        if ("epub" in have and not have["epub"]["drm"]) or ("pdf" not in have and self.source_for(book, "epub")):
            return self._mended(self.produce(book_id, "epub", progress)), "epub"
        if "pdf" in have and not have["pdf"]["drm"]:
            return self.lib.file(book_id, "pdf"), "pdf"
        raise QuireError("Send to Kindle needs an unlocked EPUB or PDF, and this book has neither.")

    def _mended(self, path: Path) -> Path:
        """The EPUB, or a copy without the slips that Amazon turns books away for. Its name makes `produce` clear it away with the other."""
        out = path.with_name(f"{path.stem}.amazon1.epub")
        if out.is_file():
            return out
        tmp = path.with_name(f"{uuid.uuid4().hex}.epub")
        try:
            if not mend.for_amazon(path, tmp):
                return path
            os.replace(tmp, out)
            return out
        except (QuireError, etree.LxmlError, ValueError, KeyError, struct.error):  # as it is, it may still be taken
            log.exception("an EPUB couldn't be mended for Amazon")
            return path
        finally:
            tmp.unlink(missing_ok=True)

    def email(self, ids: list[int]) -> Job:
        address, one = self._emailer()
        return self._books_job("mail", "email", f"Emailing to {address}", ids, one)

    def _emailer(self):
        """(Kindle address, function that emails one book to it)."""
        settings, password = self.lib.setting("mail"), mail.load_password()
        if not settings or not password:
            raise QuireError("Set up Send to Kindle in Settings first.")

        def one(job, book_id):
            path, fmt = self.for_amazon(book_id, job.progress)
            title = self._title(book_id)
            mail.send(settings, password, path, title, fmt)
            return {"title": title}
        return settings["kindle"], one

    def amazon_folder(self, ids: list[int], show) -> Job:
        """Copies named for people, ready to drop on Amazon's Send to Kindle page. show(folder) opens it."""
        folder = self.lib.private / "send-to-kindle"
        made = []

        def one(job, book_id):
            if not made:
                shutil.rmtree(folder, ignore_errors=True)
                folder.mkdir(exist_ok=True)
            book = self.lib.book(book_id)
            path, fmt = self.for_amazon(book_id, job.progress)
            shutil.copyfile(path, free_name(folder, self.lib._file_name(book["title"], book["authors"], fmt)))
            made.append(book_id)
            return {"title": book["title"]}
        ids = list(dict.fromkeys(ids))

        def work(job):
            each(job, ids, self._title, lambda i: one(job, i))
            if made:
                show(folder)
        if not ids:
            raise QuireError("Select at least one book first.")
        return self.jobs.start("mail", "amazon", "Preparing files for Amazon", len(ids), work)

    # -- reading -----------------------------------------------------------------------------
    def readable(self, book_id: int) -> tuple[Path, str]:
        """(path, 'epub' or 'pdf') to show in the built-in reader."""
        book = self.lib.book(book_id)
        have = {f["format"]: f for f in book["formats"]}
        if "epub" in have and not have["epub"]["drm"]:
            return self.lib.file(book_id, "epub"), "epub"
        if self.source_for(book, "epub") and "pdf" not in have:
            return self.produce(book_id, "epub"), "epub"
        if "pdf" in have and not have["pdf"]["drm"]:
            return self.lib.file(book_id, "pdf"), "pdf"
        if have and all(f["drm"] for f in have.values()):
            raise QuireError("This book is locked with DRM, so it opens only in the app or on the device it was bought for.")
        raise QuireError("Quire can't display this format.")


def _discard(folder: Path | None) -> None:
    if folder:
        shutil.rmtree(folder, ignore_errors=True)


def _named_path(text: str) -> Path:
    """The path that somebody pasted, also as a Mac's Terminal writes it: in quotes, or with a backslash before each space."""
    path = Path(text.strip().strip('"')).expanduser()
    if sys.platform != "win32" and not path.exists():
        with contextlib.suppress(ValueError):
            if len(parts := shlex.split(text)) == 1:
                return Path(parts[0]).expanduser()
    return path


def _unpacked(folder: Path) -> bool:
    return folder.suffix.lower() == ".epub" and (folder / "META-INF" / "container.xml").is_file()


def _pack(folder: Path, dest: Path) -> Path:
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
        # Without the time of packing, so that the same book gives the same file and isn't added twice.
        z.writestr(zipfile.ZipInfo("mimetype"), "application/epub+zip", zipfile.ZIP_STORED)
        for path in sorted(p for p in folder.rglob("*") if p.is_file() and not p.is_symlink()):
            if path.name not in (".DS_Store", "mimetype", "iTunesMetadata.plist"):
                z.write(path, path.relative_to(folder).as_posix())
    return dest


def free_name(folder: Path, name: str) -> Path:
    target, n = folder / name, 2
    while target.exists():
        target = folder / f"{Path(name).stem} ({n}){Path(name).suffix}"
        n += 1
    return target


def _group(rows) -> dict:
    out: dict = {}
    for book, value in rows:
        out.setdefault(book, []).append(value)
    return out


def _locked(path: Path, fmt: str) -> bool:
    try:
        return formats.read(path, fmt).drm
    except QuireError:
        return False
