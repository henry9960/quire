"""New Kindle, same page: each book's exact Kindle file and the records beside it, kept so that another Kindle can have them."""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import time
import uuid
import zipfile
from pathlib import Path

from ..jobs import each
from ..library import now
from ..mobi_read import as_document, faulty
from ..sidecar import HEAD
from ..util import QuireError, sha256_file
from . import Idea

VERSIONS = 5
PATIENCE = 20    # seconds of one sync that may go on catching up with what is on the Kindle. The rest follows next time.
FORGET = 90      # days to keep the file of a book that has left the library


def who(device) -> str:
    """Which Kindle this is. A Kindle with a drive letter is known by its disk, because the letter can change."""
    if device.connection == "usb":
        return f"usb-{os.stat(device.root).st_dev:x}"
    return device.id


class SamePage(Idea):
    key = "samepage"
    label = "New Kindle, same page"
    what = "Keep each book exactly as it is on your Kindle, with your page and highlights, ready for a new Kindle."
    # `tag` is the short id in the file's name. It stays the same when a book is deleted and restored.
    schema = """CREATE TABLE IF NOT EXISTS samepage(device TEXT NOT NULL, tag TEXT NOT NULL, called TEXT NOT NULL, name TEXT NOT NULL,
          size INTEGER NOT NULL, sha256 TEXT NOT NULL, seen TEXT NOT NULL, PRIMARY KEY(device, tag));
        CREATE TABLE IF NOT EXISTS samepage_records(id INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT NOT NULL, tag TEXT NOT NULL,
          sha256 TEXT NOT NULL, digest TEXT NOT NULL, made TEXT NOT NULL)"""

    def __init__(self, service):
        super().__init__(service)
        self.store = service.lib.private / "samepage"

    # -- keeping ---------------------------------------------------------------------
    def _file(self, sha256: str) -> Path:
        return self.store / f"{sha256}.book"

    def _records(self, digest: str) -> Path:
        return self.store / f"{digest}.zip"

    def _hold(self, path: Path, sha256: str) -> None:
        """Keep this file. Quire never writes into a finished file, so a second name for the same one is enough."""
        self.store.mkdir(exist_ok=True)
        dest = self._file(sha256)
        if dest.is_file():
            return
        tmp = self.store / f"{uuid.uuid4().hex}.part"
        try:
            try:
                os.link(path, tmp)
            except OSError:
                shutil.copyfile(path, tmp)
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)

    def _row(self, device: str, tag: str):
        return self.lib.db.execute("SELECT * FROM samepage WHERE device=? AND tag=?", (device, tag)).fetchone()

    def _note(self, device, called, tag, name, size, sha256) -> None:
        with self.lib.tx() as db:
            db.execute("INSERT OR REPLACE INTO samepage VALUES(?,?,?,?,?,?,?)", (device, tag, called, name, size, sha256, now()))

    def sent(self, device_id, book, name, path):
        device, called = self.service.devices.call(device_id, lambda d: (who(d), d.name), transfer=True)
        tag, sha256 = book["uuid"][:8], sha256_file(path)
        self._hold(path, sha256)
        old = self._row(device, tag)
        if old and old["name"].rpartition(".")[2] == name.rpartition(".")[2]:
            name = old["name"]  # a copy sent again keeps the name it had there
        self._note(device, called, tag, name, Path(path).stat().st_size, sha256)

    def synced(self, sync):
        device, called = sync.call(lambda d: (who(d), d.name))
        ours, end = [f for f in sync.files if f.tag and f.book], time.monotonic() + PATIENCE
        touched = set(sync.moved) | {c["book"] for c in sync.new}
        for f in ours:
            sync.job.check()
            row = self._row(device, f.tag)
            if row is None or row["size"] != f.size:
                sha256 = (self._own_copy(f, sync) or self._fetch(f, sync)) if time.monotonic() < end else None
                if sha256 is None:
                    continue
            else:
                sha256 = row["sha256"]
            self._note(device, called, f.tag, f.name, f.size, sha256)
            have = self.lib.db.execute("SELECT 1 FROM samepage_records WHERE device=? AND tag=? AND sha256=?", (device, f.tag, sha256)).fetchone()
            if f.book in touched or not have and time.monotonic() < end and self.lib.kindle(f.book):
                self._keep_records(device, f.tag, sha256, sync.call(lambda d, f=f: d.sidecars(f)))
        if ours:  # a Kindle with none of them was probably reset, and then what it had is worth most
            there = {f.tag for f in sync.files}
            if not self._was_reset(device, there):
                with self.lib.tx() as db:
                    db.executemany("DELETE FROM samepage WHERE device=? AND tag=?", [(device, tag) for tag in self._had(device) - there])
        self._tidy()

    def _had(self, device: str) -> set[str]:
        return {r[0] for r in self.lib.db.execute("SELECT tag FROM samepage WHERE device=?", (device,))}

    def _was_reset(self, device: str, there) -> bool:
        """Whether most of what this Kindle had is gone at once. After a reset the books come back one by one, and the rest are still wanted."""
        had = self._had(device)
        gone = len(had - set(there))
        return bool(had) and (not there or gone > 2 and 2 * gone > len(had))

    def _own_copy(self, f, sync) -> str | None:
        """The hash of Quire's own copy of a file on the Kindle, once it is kept. None when Quire has no identical one."""
        s, head = self.service, None
        places = [(self.lib.folder(f.book), f"*.{f.format}"), (s.kept, f"{f.book}-*.{f.format}"), (s.cache, f"{f.book}-*.{f.format}")]
        for path in [p for folder, name in places for p in folder.glob(name)]:
            if path.stat().st_size != f.size:
                continue
            if head is None:
                head = sync.call(lambda d: d.reading(f))[1]
            with open(path, "rb") as mine:  # the start of a Kindle file says where all its parts are
                if head and as_document(mine.read(HEAD)) != as_document(head[:HEAD]):  # it may have gone there as a document
                    continue
            sha256 = sha256_file(path)
            self._hold(path, sha256)
            return sha256
        return None

    def _fetch(self, f, sync) -> str | None:
        self.store.mkdir(exist_ok=True)
        tmp = self.store / f"{uuid.uuid4().hex}.part"
        try:
            sync.call(lambda d: d.fetch(f.id, tmp, lambda _: None, f.name))
            if tmp.stat().st_size != f.size:
                return None
            sha256 = sha256_file(tmp)
            self._hold(tmp, sha256)
            return sha256
        finally:
            tmp.unlink(missing_ok=True)

    def _keep_records(self, device: str, tag: str, sha256: str, files: dict[str, bytes]) -> None:
        if not files:
            return
        digest = hashlib.sha256(json.dumps({n: hashlib.sha256(d).hexdigest() for n, d in sorted(files.items())}).encode()).hexdigest()
        last = self.lib.db.execute("SELECT sha256, digest FROM samepage_records WHERE device=? AND tag=? ORDER BY id DESC", (device, tag)).fetchone()
        if last and tuple(last) == (sha256, digest):
            return
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, data in files.items():
                z.writestr(name, data)
        self.store.mkdir(exist_ok=True)
        tmp = self.store / f"{uuid.uuid4().hex}.part"
        try:
            tmp.write_bytes(out.getvalue())
            os.replace(tmp, self._records(digest))
        finally:
            tmp.unlink(missing_ok=True)
        with self.lib.tx() as db:
            db.execute("INSERT INTO samepage_records(device, tag, sha256, digest, made) VALUES(?,?,?,?,?)", (device, tag, sha256, digest, now()))
            db.execute("DELETE FROM samepage_records WHERE device=? AND tag=? AND id NOT IN (SELECT id FROM samepage_records "
                       "WHERE device=? AND tag=? ORDER BY id DESC LIMIT ?)", (device, tag, device, tag, VERSIONS))

    def _tidy(self) -> None:
        """Drop kept files that nothing refers to any more."""
        with self.lib.tx() as db:
            db.execute("DELETE FROM samepage WHERE tag NOT IN (SELECT substr(uuid, 1, 8) FROM books) "
                       "AND julianday('now') - julianday(seen) > ?", (FORGET,))
            db.execute("DELETE FROM samepage_records WHERE NOT EXISTS (SELECT 1 FROM samepage s WHERE s.device=samepage_records.device "
                       "AND s.tag=samepage_records.tag)")
            wanted = {f"{r[0]}.book" for r in db.execute("SELECT sha256 FROM samepage")} | {
                f"{r[0]}.zip" for r in db.execute("SELECT digest FROM samepage_records")}
            for path in self.store.iterdir() if self.store.is_dir() else ():
                if path.name not in wanted:
                    path.unlink(missing_ok=True)

    # -- putting back ------------------------------------------------------------------
    def routes(self):
        return [("GET", "/<device_id>", self.offer), ("POST", "/<device_id>", self.put_back), ("POST", "/<device_id>/hide", self.hide)]

    def _kept(self, device: str, files: list, takes: str) -> list[dict]:
        """What another Kindle had and this one lacks, book or page. A Kindle that was reset is offered its own again.
        An AZW3 isn't offered to a Kindle that gets MOBI, nor one that Quire got wrong to any: a Kindle can stop on a page there."""
        there = {f.tag: f for f in files if f.tag}
        books = {r["uuid"][:8]: r for r in self.lib.db.execute("SELECT id, uuid, title FROM books")}
        rows = self.lib.db.execute("SELECT * FROM samepage ORDER BY seen DESC").fetchall()
        own = {r[0]: r[1] for r in self.lib.db.execute(
            "SELECT tag, group_concat(digest) FROM samepage_records WHERE device=? GROUP BY tag", (device,))}
        out: dict[str, dict] = {}
        reset = self._was_reset(device, there)
        for r in rows:
            tag, f = r["tag"], there.get(r["tag"])
            if takes == "newer kindle" and r["name"].lower().endswith((".azw3", ".azw")):
                continue
            if tag in out or tag not in books or not self._file(r["sha256"]).is_file() or (r["device"] == device and not reset):
                continue
            if f and (f.size != r["size"] or f.name != r["name"]):
                continue  # another file, which these records don't fit
            if not f and r["name"].lower().endswith(".azw3") and faulty(self._file(r["sha256"])):
                continue
            last = self.lib.db.execute("SELECT digest, made FROM samepage_records WHERE device=? AND tag=? AND sha256=? ORDER BY id DESC",
                                       (r["device"], tag, r["sha256"])).fetchone()
            records = last if last and self._records(last["digest"]).is_file() else None
            if f and (not records or records["digest"] in own.get(tag, "")):
                continue
            out[tag] = {**dict(r), "book": books[tag]["id"], "title": books[tag]["title"], "there": bool(f), "page": bool(f) and tag in own,
                        "digest": records and records["digest"]}
        return list(out.values())

    def offer(self, device_id):
        """The books that can go to this Kindle as they were on another one."""
        def look(d):
            if d.profile != "kindle":
                return None
            return who(d), d.list_books(), d.takes
        found = self.service.devices.call(device_id, look)
        rows, hidden = self._kept(*found) if found else [], (self.lib.setting("samepage hidden") or {}).get(found and found[0], [])
        return {"books": [{"book": r["book"], "title": r["title"], "from": r["called"], "there": r["there"], "page": r["page"],
                           "records": bool(r["digest"]), "percent": (self.lib.kindle(r["book"]) or {}).get("percent")}
                          for r in rows if r["tag"] not in hidden]}

    def hide(self, device_id):
        """Stop offering what is offered now. Two Kindles in one house don't have to hold the same books."""
        device, files, takes = self.service.devices.call(device_id, lambda d: (who(d), d.list_books(), d.takes))
        old = self.lib.setting("samepage hidden") or {}
        self.lib.set_setting("samepage hidden", {**old, device: sorted({*old.get(device, []), *(r["tag"] for r in self._kept(device, files, takes))})})
        return {"books": []}

    def put_back(self, device_id):
        from flask import request
        asked = request.get_json(silent=True) or {}
        ids, over = ({i for i in asked.get(k) or [] if type(i) is int} for k in ("books", "over"))
        records, call = asked.get("records") is True, self.service.devices.call
        if not ids:
            raise QuireError("Select at least one book first.")
        info = next((d for d in self.service.devices.list() if d["id"] == device_id), None)
        if info is None:
            raise QuireError("That device is no longer connected.")

        def find(name):
            """The file as this Kindle lists it now."""
            return next((f for f in call(device_id, lambda d: d.list_books(), transfer=True) if f.name == name), None)

        def work(job):
            device, files, takes = call(device_id, lambda d: (who(d), d.list_books(), d.takes), transfer=True)
            each(job, [r for r in self._kept(device, files, takes) if r["book"] in ids], lambda r: r["title"], lambda r: one(job, device, r))

        def one(job, device, r):
            book, path = self.lib.book(r["book"]), self._file(r["sha256"])
            if sha256_file(path) != r["sha256"]:
                raise QuireError("The copy that Quire kept is damaged, so it wasn't sent. Send the book from your library instead.")
            if not r["there"]:
                call(device_id, lambda d: d.send(path, r["name"], job.progress), transfer=True)
                self.service._send_cover(device_id, book, path)
                self.service.ideas.each("sent", device_id, book, r["name"], path)
            elif not records:
                return {"message": "It was there already"}
            if not records or not r["digest"]:
                return {"message": "" if r["digest"] or not records else "Sent without a page, because it was never opened on the other Kindle"}
            f = find(r["name"])
            if f is None or f.size != r["size"]:
                raise QuireError("The book is on the Kindle, but its page couldn't be put back.")
            now_there = call(device_id, lambda d: d.sidecars(f), transfer=True)
            if now_there and r["book"] not in over:
                return {"message": "This Kindle already has its own page in this book, so that was left alone"}
            self._note(device, info["name"], r["tag"], r["name"], r["size"], r["sha256"])
            self._keep_records(device, r["tag"], r["sha256"], now_there)
            with zipfile.ZipFile(self._records(r["digest"])) as z:
                back = {n: z.read(n) for n in z.namelist()}
            call(device_id, lambda d: d.put_sidecars(f, back), transfer=True)
            self._keep_records(device, r["tag"], r["sha256"], back)
            return {}
        return self.service.jobs.start("device", "send", f"Sending to {info['name']}", len(ids), work)
