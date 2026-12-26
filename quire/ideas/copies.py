"""A second copy that proves itself: every book, highlight and detail on a USB stick or in a cloud folder, checked every week."""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path

from ..jobs import Cancelled
from ..library import now
from ..util import QuireError, human_size, within
from . import GROUPS, Idea, _copy
from ._copy import CATALOGUE, FOLDER, MARK, Damaged, Vault, days_since, mark_of

log = logging.getLogger("quire")
WEEK = 7        # days between checks, and until an absent copy is called old
LOOK = 10       # seconds between looks at whether there is something to copy
QUIET = 60      # seconds without a change before it is copied
AGAIN = 900     # seconds to wait after something went wrong


def day(when: str) -> str:
    then, today = datetime.fromisoformat(when).astimezone(), datetime.now().astimezone()
    ago = (today.date() - then.date()).days
    if ago in (0, 1):
        return ("today", "yesterday")[ago]
    return f"{then:%A}" if 1 < ago < 7 else f"on {then.day} {then:%B}" + (f" {then.year}" if then.year != today.year else "")


def some(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


class Copies(Idea):
    key, group = "copies", GROUPS[4]
    label = "A second copy that proves itself"
    what = "Keep everything on a USB stick or in a cloud folder too, and check every week that each book there opens. Set it up first."
    off = "Off: your books are only in your library folder."
    default = True

    def __init__(self, service):
        super().__init__(service)
        # What is known about the copy is kept beside the catalogue, not in it: saving it must not look like a change to copy.
        self.note = self.lib.private / "copies.json"
        try:
            self.state = json.loads(self.note.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.state = {}
        self.job = self._watching = None
        self._saw, self._since, self._retry, self._away, self._drives = None, 0.0, 0.0, False, (None, 0.0)
        if self.state:
            self._watch()

    def _save(self, **changes) -> None:
        self.state = {**self.state, **changes}
        tmp = self.note.with_suffix(".part")
        tmp.write_text(json.dumps(self.state), encoding="utf-8")
        os.replace(tmp, self.note)

    # -- when to copy ---------------------------------------------------------------------
    def _watch(self) -> None:
        if self._watching is None:
            self._watching = threading.Thread(target=self._look, name="copies", daemon=True)
            self._watching.start()

    def _look(self) -> None:
        closing_down = self.service.devices._stop
        while not closing_down.wait(LOOK):
            try:
                self.tick()
            except Exception:
                if not closing_down.is_set():
                    log.exception("the second copy couldn't be looked after")

    def tick(self) -> None:
        """Start copying when something changed, a week has passed or the stick is back."""
        if not self.state or self.busy() or not self.service.ideas.on(self.key):
            return
        if self.find() is None:
            self._away = True
            return
        if self._away:
            self._away, self._retry = False, 0.0
            if self._stamp() != self.state.get("stamp"):
                self.start()
                return
        if time.monotonic() < self._retry:
            return
        if not self.state.get("done") or days_since(self.state.get("checked") or self.state["done"]) >= WEEK:
            self.start()
            return
        stamp = self._stamp()
        if stamp != self._saw:
            self._saw, self._since = stamp, time.monotonic()
        elif stamp != self.state.get("stamp") and time.monotonic() - self._since >= QUIET:
            self.start()

    def _stamp(self) -> list:
        """Different after anything was saved in the catalogue."""
        out = []
        for name in ("library.db", "library.db-wal"):
            try:
                st = os.stat(self.lib.private / name)
                out += [st.st_mtime_ns, st.st_size]
            except OSError:
                out += [0, 0]
        return out

    def busy(self) -> bool:
        return self.job is not None and self.job.state in ("waiting", "running")

    def start(self, check: bool = False):
        if not self.busy():
            self.job = self.service.jobs.start("ideas", "copy", "Making the second copy", 0, lambda job: self._run(job, check))
        return self.job

    # -- where it is --------------------------------------------------------------------------
    def find(self) -> Path | None:
        """The copy's folder, wherever its stick turned up. It is known by the marker in it, not by its drive letter."""
        s = self.state
        if not s:
            return None
        is_it = lambda p: (mark_of(p) or {}).get("id") == s["id"]  # noqa: E731
        if is_it(Path(s["path"])):
            return Path(s["path"])
        drives, (before, when) = _copy.roots(), self._drives
        if s.get("inside") is None or drives == before and time.monotonic() - when < QUIET:
            return None  # don't wake every disk again and again
        found = next((d / s["inside"] for d in drives if is_it(d / s["inside"])), None)
        self._drives = (None if found else drives, time.monotonic())
        if found:
            self._save(path=str(found))
        return found

    def choose(self):
        from flask import request
        text = str((request.get_json(silent=True) or {}).get("path") or "").strip().strip('"')
        place = Path(text).expanduser()
        if not text or not place.is_absolute() or not place.is_dir():
            raise QuireError("That folder doesn't exist. Plug in the stick, or paste the folder's full path.")
        if self.busy():
            raise QuireError("Quire is still working on the second copy. Try again when it has finished.")
        folder = _copy.copy_in(place)
        if folder is None:
            folder, n = place / FOLDER, 2
            while folder.exists() and any(folder.iterdir()):
                folder, n = place / f"{FOLDER} {n}", n + 1
        for a, b in ((self.lib.root, folder), (folder, self.lib.root), (self.lib.root, place)):
            if within(a, b):
                raise QuireError("That is inside your library folder, so it wouldn't be a second copy. Choose another place.")
        library = self.lib.setting("library id")
        if not library:
            library = str(uuid.uuid4())
            self.lib.set_setting("library id", library)
        mark = mark_of(folder)
        if mark and mark.get("library") != library:
            raise QuireError("There is a copy of another Quire library there. Choose another place, or open that copy as a library of its own.")
        mark = mark or {"id": str(uuid.uuid4()), "library": library, "made": now(), "about": "Quire knows its second copy by this file."}
        try:
            folder.mkdir(exist_ok=True)
            (folder / f"{MARK}.part").write_text(json.dumps(mark, indent=1), encoding="utf-8")
            os.replace(folder / f"{MARK}.part", folder / MARK)
        except OSError as e:
            raise QuireError(f"Quire can't write there ({e.strerror or e}). If the stick has a lock switch, slide it back, "
                             "or choose another place.") from e
        inside = next((str(folder.relative_to(r)) for r in _copy.roots() if folder.is_relative_to(r)), None)
        self.state = {}
        self._save(id=mark["id"], path=str(folder), inside=inside, kind=_copy.kind_of(folder, self.lib.root))
        self._retry, self._away, self._drives = 0.0, False, (None, 0.0)
        self._watch()
        return self.start(True)

    def forget(self):
        if self.job:
            self.job.cancel()
        self.state = {}
        self.note.unlink(missing_ok=True)
        return self.status()

    # -- copying and checking ---------------------------------------------------------------------
    def _run(self, job, check: bool) -> None:
        state = self.state
        try:
            self._copy_all(job, check)
        except (Exception, Cancelled) as e:
            self._retry = time.monotonic() + AGAIN
            if not isinstance(e, Cancelled) and self.state and self.state["id"] == state["id"]:
                self._save(error=str(e) if isinstance(e, QuireError) else f"The second copy couldn't be finished ({type(e).__name__}: {e}).")
            raise

    def _copy_all(self, job, check: bool) -> None:
        folder, mine = self.find(), self.state.get("id")
        if folder is None:
            raise QuireError(f"The second copy isn't here. {self._come_back()}")
        if (mark := mark_of(folder)) and mark.get("library") != self.lib.setting("library id"):
            raise QuireError("The second copy is of another library than the one in this folder now, so it was left as it was. "
                             "To get that library back, choose Open a library from a copy.")
        check = check or not self.state.get("checked") or days_since(self.state["checked"]) >= WEEK
        vault, stamp = Vault(folder), self._stamp()
        troubles: dict[str, int | None] = {}  # what to tell, and the book whose own file is no good
        notes = {r[0] for r in self.lib.db.execute("SELECT key FROM clippings")}
        tmp = self.lib.private / "copies.db"
        try:
            tmp.unlink(missing_ok=True)
            with closing(sqlite3.connect(tmp)) as db:
                self.lib.db.backup(db)
                db.execute("PRAGMA journal_mode=DELETE")  # one file that needs no others
            if not _copy.sound(tmp):
                raise QuireError("Your library's own catalogue didn't pass its check, so the one in the second copy was left as it was.")
            with closing(sqlite3.connect(tmp)) as db:
                rows = db.execute("SELECT b.id, b.title, b.folder, b.cover, f.format, f.name, f.sha256 FROM books b LEFT JOIN files f ON f.book=b.id "
                                  "ORDER BY b.id, f.format").fetchall()
            work: dict[str, tuple] = {}
            for book, title, where, cover, fmt, name, digest in rows:
                if cover:
                    work[f"Books/{where}/cover.jpg"] = (book, title, "cover", self.lib.root / where / "cover.jpg", None)
                if fmt:
                    work[f"Books/{where}/{name}"] = (book, title, fmt, self.lib.root / where / name, digest)
            job.total = len(work) * (2 if check else 1) + 1
            if vault.put_catalogue(tmp):
                troubles["Your library went back to an earlier state. The newer catalogue is kept in the second copy's folder called "
                         "catalogues."] = None
            job.tick()
            try:
                for n, (rel, item) in enumerate(work.items()):
                    job.step(item[1])
                    self._put(vault, rel, item, work, job, troubles, check)
                    if n % 50 == 49:
                        vault.save()
                    job.tick()
                vault.retire(set(work))
                found = self._check(vault, work, job, troubles) if check else {}
                vault.write("index.html", _copy.page(self.lib, vault.files))
                vault.save()
            except BaseException:
                if mark_of(folder):
                    with suppress(QuireError):
                        vault.save()  # so that the next try can go on from here
                raise
            if not notes <= vault.notes(tmp):
                raise QuireError("Some highlights didn't arrive in the second copy. Quire tries again shortly.")
        finally:
            tmp.unlink(missing_ok=True)
        if self.state.get("id") != mine:
            return  # another place was chosen meanwhile
        lacking = {work[rel][0] for rel in work if rel not in vault.files and work[rel][2] != "cover"}
        self._save(done=now(), stamp=stamp, error="", troubles=list(troubles)[:200], lacking=len(lacking),
                   hurt=len({*troubles.values()} - lacking - {None}), books=len({w[0] for w in work.values()}), notes=len(notes),
                   size=sum(e["size"] for e in vault.files.values()), old=vault.old()[:1000],
                   kind=_copy.kind_of(folder, self.lib.root), **found)

    def _put(self, vault, rel, item, work, job, troubles, again=True) -> None:
        book, title, fmt, source, digest = item
        fits = _copy.is_picture if fmt == "cover" else lambda p: _copy.opens(p, fmt)
        try:
            vault.put(source, rel, digest, title, fits, job.progress, work, again)
        except Damaged as e:
            row = self.lib.db.execute("SELECT b.folder, f.name, f.sha256 FROM books b JOIN files f ON f.book=b.id "
                                      "WHERE b.id=? AND f.format=?", (book, fmt)).fetchone()
            if row is None or (self.lib.root / row[0] / row[1], row[2]) != (source, digest):
                return  # changed or deleted while this ran: the next copy, which that change starts, has it right
            if rel in vault.files and vault.state(rel) == "bad":
                del vault.files[rel]
            good = rel in vault.files or vault.take(rel, digest, work)
            troubles[f"{e}. The second copy still has a good one." if good else f"{e}, and the second copy doesn't have it."] = book

    def _check(self, vault, work, job, troubles) -> dict:
        """Read everything back, open every book, and replace what didn't survive."""
        closed, neither, online = [], [], 0
        for rel, item in work.items():
            _, title, fmt, source, digest = item
            job.step(title)
            if rel in vault.files:
                state = vault.state(rel)
                if state == "bad":
                    del vault.files[rel]
                    self._put(vault, rel, item, work, job, troubles)
                    if rel in vault.files:
                        troubles[f"The second copy of {title} had been damaged, so Quire made a new one."] = None
                        state = vault.state(rel)
                if state == "online":
                    online += fmt != "cover"
                elif fmt != "cover" and (state == "bad" or not _copy.opens(vault.root / rel, fmt)):
                    (closed if state == "bad" or _copy.opens(source, fmt) else neither).append(title)
            job.tick()
        return {"checked": now(), "closed": closed[:200], "neither": neither[:200], "online": online}

    # -- telling ---------------------------------------------------------------------------------------
    def _come_back(self) -> str:
        s = self.state
        return {"stick": "Plug in the stick.", "disk": "Plug in the drive it is on."}.get(s.get("kind"), f"Quire looks for it at {s.get('path')}.")

    def _line(self, here: bool) -> tuple[str, bool]:
        """(what to say, whether it is a warning)."""
        s = self.state
        if not s:
            return "There is no second copy yet.", False
        if not s.get("done"):
            waiting = "Quire is making the first copy." if self.busy() else "The first copy isn't finished yet."
            return s.get("error") or waiting + ("" if here else f" {self._come_back()}"), bool(s.get("error")) or not here
        age = int(days_since(s["done"]))
        if not here and age >= WEEK:
            return f"The second copy is {age} days old. {self._come_back()}", True
        if s.get("error"):
            return f"{s['error']} What was copied {day(s['done'])} is still there.", True
        if s["kind"] == "same":
            return "The second copy is on the same disk as your library, so one fault could take both. A USB stick or a cloud folder is safer.", True
        if s.get("lacking"):
            return f"The second copy lacks {some(s['lacking'], 'book', 'books')} that Quire couldn't read from your library.", True
        if s.get("hurt"):
            return (f"{some(s['hurt'], 'book', 'books')} in your library {'has' if s['hurt'] == 1 else 'have'} a file that is missing, damaged "
                    "or changed outside Quire. The second copy still has it as it was, in its folder called Books."), True
        if s.get("closed"):
            return f"{some(len(s['closed']), 'book', 'books')} in the second copy can't be opened.", True
        books = "every book opens"
        if s.get("neither"):
            books += f" except {len(s['neither'])} that Quire can't open in your library either"
        if s.get("online"):
            books += f", apart from {s['online']} that are only online"
        line = f"Safe in 2 places. Checked {day(s['checked'])}: {books}, every note is there."
        if not here and self._stamp() != s.get("stamp"):
            line += " What you changed since isn't on it yet."
        return line, False

    def status(self):
        here, s = self.find(), self.state
        line, warn = self._line(here is not None)
        command = Path(__file__).parents[2] / "Start Quire.cmd"
        return {"chosen": bool(s), "line": line, "warn": warn, "here": here is not None, "busy": self.busy(),
                "path": s.get("path"), "kind": s.get("kind"),
                "done": s.get("done"), "books": s.get("books", 0), "notes": s.get("notes", 0), "size": human_size(s.get("size", 0)),
                "troubles": s.get("troubles", []) + [f"{t} can't be opened in the second copy." for t in s.get("closed", [])]
                + [f"Quire can't open {t}, there or in your library." for t in s.get("neither", [])],
                "old": s.get("old", []), "start": f'"{command}"' if command.is_file() else "python -m quire"}

    def routes(self):
        return [("GET", "", self.status), ("PUT", "", self.choose), ("DELETE", "", self.forget), ("POST", "/now", self.copy_now),
                ("POST", "/remove", self.remove_old), ("POST", "/open", self.open_copy)]

    def copy_now(self):
        if self.find() is None:
            raise QuireError(f"The second copy isn't here. {self._come_back()}" if self.state else "Choose a place for the second copy first.")
        return self.start(True)

    def remove_old(self):
        from flask import request
        asked = (request.get_json(silent=True) or {}).get("files")
        rels = {x for x in asked if isinstance(x, str)} if isinstance(asked, list) else set()

        if self.busy():
            raise QuireError("Quire is still working on the second copy. Try again when it has finished.")
        mine = self.state.get("id")

        def work(job):
            folder = self.find()
            if folder is None:
                raise QuireError(f"The second copy isn't here. {self._come_back()}")
            vault = Vault(folder)
            vault.remove(rels)
            vault.write("index.html", _copy.page(self.lib, vault.files))
            if self.state.get("id") == mine:  # nobody chose another place or stopped meanwhile
                self._save(old=vault.old()[:1000], size=sum(e["size"] for e in vault.files.values()))
        self.job = self.service.jobs.start("ideas", "copy", "Removing old files from the second copy", 1, work)
        return self.job

    def open_copy(self):
        from flask import request
        asked = request.get_json(silent=True) or {}
        source = Path(str(asked.get("from") or "").strip().strip('"')).expanduser()
        copy = _copy.copy_in(source) if source.is_absolute() else None
        if copy is None:
            raise QuireError(f"There is no copy made by Quire there. Choose the folder called {FOLDER}.")
        dest = _copy.empty_place(str(asked.get("to") or ""), self.lib.root, copy)
        return self.service.jobs.start("ideas", "export", f"Opening a library in {dest.name}", 1, lambda job: _copy.restore(job, copy, dest))
