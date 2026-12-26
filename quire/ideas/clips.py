"""Page clips: screenshots taken on the Kindle, saved at each sync and filed with the book they show."""
from __future__ import annotations

import logging
import re
import shutil
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Response, request

from ..images import sniff_image, to_jpeg
from ..library import now
from ..service import free_name
from ..sidecar import letters
from ..util import QuireError, safe_name
from . import Idea, _ocr

log = logging.getLogger("quire")
AT_ONCE = 40                    # new pictures copied in one sync, so that it stays short
LARGEST = 20_000_000
CLOSE, AROUND = timedelta(minutes=10), timedelta(hours=12)
STAMP = re.compile(r"(\d{4})[-_]?(\d\d)[-_]?(\d\d)[T_ ](\d\d)[-_:]?(\d\d)[-_:]?(\d\d)([+-]\d{4}|Z)?")


def taken(name: str, modified: str) -> str:
    """When a screenshot was made, in UTC, from its name or else its date. "" when neither says."""
    if m := STAMP.search(name):
        try:
            at = datetime(*map(int, m.groups()[:6]))
            if m[7]:
                at = at.replace(tzinfo=datetime.strptime(m[7], "%z").tzinfo)  # without a zone, it's taken as this computer's
            return at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        except (ValueError, OverflowError, OSError):
            pass
    return modified


def _time(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text)
    except ValueError:
        return None


class Clips(Idea):
    key, group = "clips", "Looking after your books"
    label = "Page clips"
    what = "Saves the screenshots you take on your Kindle each time it syncs, and files each one with its book."
    off = "Off: screenshots stay on the Kindle."
    default = True
    unproven = "Not yet tried on a real Kindle."
    schema = ("CREATE TABLE IF NOT EXISTS clips(id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, size INTEGER NOT NULL, file TEXT NOT NULL, "
              "book INTEGER REFERENCES books(id) ON DELETE SET NULL, how TEXT NOT NULL DEFAULT '', percent REAL, taken TEXT NOT NULL, added TEXT NOT NULL, "
              "gone INTEGER NOT NULL DEFAULT 0)")

    @property
    def folder(self) -> Path:
        folder = self.lib.private / "clips"
        folder.mkdir(exist_ok=True)
        return folder

    def routes(self):
        return [("GET", "", self.view), ("GET", "/<int:n>/<any(large,small):which>", self.picture), ("PUT", "/<int:n>", self.file_under),
                ("DELETE", "/<int:n>", self.delete), ("POST", "/<int:n>/save", self.save)]

    def extra(self, books):
        ids = [b["id"] for b in books]
        return dict(self.lib.db.execute(f"SELECT book, count(*) FROM clips WHERE gone=0 AND book IN ({','.join('?' * len(ids))}) GROUP BY book", ids).fetchall())

    # -- collecting them ----------------------------------------------------------------
    def synced(self, sync):
        there = sync.call(lambda d: d.screenshots())
        have = {(r[0], r[1]) for r in self.lib.db.execute("SELECT name, size FROM clips")}
        names = {name for name, _ in have}
        new = [s for s in there if ((s[1], s[2]) not in have if s[2] is not None else s[1] not in names) and (s[2] or 0) <= LARGEST]
        new.sort(key=lambda s: taken(s[1], s[3]), reverse=True)
        kept, failed = [], 0
        try:
            for ident, name, _, modified in new[:AT_ONCE]:
                sync.job.check()
                tmp = self.folder / f"{uuid.uuid4().hex}.part"
                try:
                    sync.call(lambda d, ident=ident, tmp=tmp: d.fetch_screenshot(ident, tmp))
                    kept += self._keep(tmp, name, modified)
                except QuireError:  # one that can't be copied mustn't keep the others back
                    failed += 1
                    log.info("the screenshot %s wasn't copied", name, exc_info=True)
                    if failed == 3:
                        break
                finally:
                    tmp.unlink(missing_ok=True)
        finally:
            # With those that were still waiting to be looked at when Quire was closed.
            unread = [r[0] for r in self.lib.db.execute("SELECT id FROM clips WHERE how='new' AND gone=0 ORDER BY id DESC")]
            if kept:
                more = len(new) - AT_ONCE
                sync.say(f"{len(kept)} page clip{'s' if len(kept) > 1 else ''} saved." + (f" The other {more} come at the next syncs." if more > 0 else ""))
            if unread:
                on_kindle = [f.book for f in sync.files if f.book]
                self.service.jobs.start("ideas", "clips", "Finding the pages of your clips", len(unread),
                                        lambda job: self._recognise(job, unread, on_kindle))

    def _keep(self, tmp: Path, name: str, modified: str) -> list[int]:
        """Save one picture. Returns its number in a list, or nothing if it isn't a picture that can be shown."""
        data = tmp.read_bytes()
        kind = sniff_image(data)
        small = to_jpeg(data, (400, 600), 80) if kind else None
        file, at = f"{uuid.uuid4().hex}.{kind[0]}" if small else "", taken(name, modified)
        book, _ = self._by_time(at)
        if small:
            try:
                (self.folder / file).write_bytes(data)
                (self.folder / f"{file}.small").write_bytes(small)
            except OSError:  # the disk is full
                self._forget(file)
                raise
        with self.lib.tx() as db:
            n = db.execute("INSERT INTO clips(name,size,file,book,how,taken,added,gone) VALUES(?,?,?,?,?,?,?,?)",
                           (name, len(data), file, book, "new" if small else "", at, now(), int(not small))).lastrowid
        return [n] if small else []

    def _forget(self, file: str) -> None:
        for name in (file, f"{file}.small"):
            (self.folder / name).unlink(missing_ok=True)

    # -- which book it is -------------------------------------------------------------------
    def _by_time(self, at: str) -> tuple[int | None, list[int]]:
        """(the book that was open then, if that's clear; the likely ones, best first)."""
        when, best = _time(at), {}
        for book, read_at in self.lib.db.execute("SELECT book, read_at FROM reads UNION SELECT book, read_at FROM kindle ORDER BY read_at DESC"):
            read = _time(read_at)
            if read is None:
                continue
            apart = abs(read - when) if when and when.tzinfo and read.tzinfo else timedelta(days=9999)
            best[book] = min(apart, best.get(book, apart))
        likely = sorted(best, key=best.get)
        near = [b for b in likely if best[b] <= AROUND]
        close = [b for b in near if best[b] <= CLOSE]  # with two of them, the nearer isn't always the one that was open
        return (close[0] if len(close) == 1 else near[0] if len(near) == 1 else None), likely

    def _recognise(self, job, clips: list[int], on_kindle: list[int]) -> None:
        """Read each picture and look for its words in the books, which is surer than the clock."""
        for n in clips:
            job.step("")
            row = self.lib.db.execute("SELECT * FROM clips WHERE id=? AND gone=0", (n,)).fetchone()
            words = letters(_ocr.read(self.folder / row["file"])) if row and row["how"] == "new" else ""
            # Pieces from all over the page: a few will have a letter wrong.
            size, step = 30, max(1, (len(words) - 30) // 14)
            pieces = [words[i:i + size] for i in range(0, len(words) - size + 1, step)]
            books = [row["book"] or 0, *self._by_time(row["taken"])[1], *on_kindle] if len(pieces) >= 4 else []
            for book in list(dict.fromkeys(filter(None, books)))[:40]:
                job.check()
                try:
                    text = self.service.text(book)
                except QuireError:
                    continue
                except Exception:
                    log.exception("book %s couldn't be read", book)
                    continue
                spots = sorted(s.start for p in pieces if (s := text.find(p)))
                if len(spots) >= max(3, len(pieces) // 3):
                    with self.lib.tx() as db:
                        db.execute("UPDATE clips SET book=?, how='words', percent=? WHERE id=? AND how<>'you' AND EXISTS(SELECT 1 FROM books WHERE id=?)",
                                   (book, text.percent(spots[len(spots) // 2]), n, book))
                    break
            with self.lib.tx() as db:
                db.execute("UPDATE clips SET how=CASE WHEN book IS NULL THEN '' ELSE 'time' END WHERE id=? AND how='new'", (n,))
            job.tick()
        self.service.filled += 1  # the window redraws

    # -- for the page ------------------------------------------------------------------------
    def view(self):
        book = request.args.get("book", type=int)
        rows = [dict(r) for r in self.lib.db.execute("SELECT id,name,book,how,percent,taken,added FROM clips WHERE gone=0" + (" AND book=?" if book else "") +
                                                     " ORDER BY taken DESC, id DESC", (book,) if book else ())]
        for r in rows:
            r["likely"] = [] if r["book"] else self._by_time(r["taken"])[1][:4]
        return {"clips": rows, "books": self.lib.rows({i for r in rows for i in [r["book"], *r["likely"]] if i})}

    def _clip(self, n: int) -> dict:
        row = self.lib.db.execute("SELECT c.*, b.title FROM clips c LEFT JOIN books b ON b.id=c.book WHERE c.id=? AND gone=0", (n,)).fetchone()
        if row is None or not (self.folder / row["file"]).is_file():
            raise QuireError("That page clip is gone.")
        return dict(row)

    def picture(self, n, which):
        file = self.folder / self._clip(n)["file"]
        if which == "small":
            return Response((self.folder / f"{file.name}.small").read_bytes(), mimetype="image/jpeg")
        data = file.read_bytes()
        return Response(data, mimetype=(sniff_image(data) or ("", "application/octet-stream"))[1])

    def file_under(self, n):
        self._clip(n)
        book = (request.get_json(silent=True) or {}).get("book")
        if type(book) is not int:
            raise QuireError("Choose a book first.")
        self.lib.book(book)
        with self.lib.tx() as db:
            db.execute("UPDATE clips SET percent=CASE WHEN book=? THEN percent END, book=?, how='you' WHERE id=?", (book, book, n))
        return {"ok": True}

    def delete(self, n):
        """Only Quire's copy goes. What it was is remembered, so the same screenshot doesn't come back at the next sync."""
        c = self._clip(n)
        with self.lib.tx() as db:
            db.execute("UPDATE clips SET gone=1, file='' WHERE id=?", (n,))
        self._forget(c["file"])
        return {"ok": True}

    def save(self, n):
        c = self._clip(n)
        dest = Path(str((request.get_json(silent=True) or {}).get("folder") or "").strip().strip('"')).expanduser()
        if not dest.is_absolute() or not dest.is_dir():
            raise QuireError("That folder doesn't exist. Paste its full path.")
        day = c["taken"][:10]
        target = free_name(dest, f"{safe_name(c['title'] or 'Page clip', 60)}{f', {day}' if day else ''}{Path(c['file']).suffix}")
        try:
            shutil.copyfile(self.folder / c["file"], target)
        except OSError as e:
            target.unlink(missing_ok=True)
            raise QuireError(f"It couldn't be saved there ({e.strerror or e}).") from e
        return {"name": target.name}
