"""The second copy itself: a folder with every book, the catalogue and a plain web page, written so that a stick may be pulled out at any time."""
from __future__ import annotations

import ctypes
import errno
import json
import os
import re
import shutil
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from urllib.parse import quote

from .. import clippings, formats
from ..images import sniff_image
from ..library import MAX_ROOT, now
from ..util import QuireError, human_size, sha256_file, within

FOLDER, MARK, LIST = "Quire copy", "quire-copy.json", "files.json"
CATALOGUE, VERSIONS, KEEP = "library.db", "catalogues", 10
GRACE = 90          # days that the files of a deleted book stay before the person is asked about them
SPARE = 5_000_000   # bytes to leave free
ONLINE = 0x1000 | 0x40000 | 0x400000  # Windows' marks for a file whose contents are only in the cloud
CLOUDS = re.compile(r"^(onedrive\b.*|dropbox\b.*|google ?drive|my drive|icloud ?drive|nextcloud|owncloud|proton ?drive|pcloud ?drive|box)$", re.I)


class Damaged(QuireError):
    """The library's own file isn't fit to be copied. The rest go on."""


def roots() -> list[Path]:
    """The drives that are here now."""
    if sys.platform != "win32":
        return []
    mask = ctypes.windll.kernel32.GetLogicalDrives()
    return [Path(f"{chr(65 + i)}:\\") for i in range(26) if mask >> i & 1]


def reachable(path: Path) -> Path:
    """The same path in the form that Windows accepts at any length."""
    text = str(path)
    if sys.platform != "win32" or len(text) < 90 or text.startswith("\\\\?\\"):  # up to 150 characters are added to it
        return path
    return Path("\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text)


def online(st) -> bool:
    return bool(getattr(st, "st_file_attributes", 0) & ONLINE)


def quietly(work):
    """work() without Windows' own box about an empty card reader. None when the drive doesn't answer."""
    old = ctypes.c_uint()
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadErrorMode(1, ctypes.byref(old))
    try:
        return work()
    except (OSError, ValueError):
        return None
    finally:
        if sys.platform == "win32":
            ctypes.windll.kernel32.SetThreadErrorMode(old.value, None)


def mark_of(folder: Path) -> dict | None:
    """What says that this folder is a copy, and of which library."""
    found = quietly(lambda: json.loads((folder / MARK).read_text(encoding="utf-8")))
    return found if isinstance(found, dict) and isinstance(found.get("id"), str) else None


def copy_in(folder: Path) -> Path | None:
    """The copy at this folder or directly inside it."""
    return next((p for p in (folder, folder / FOLDER) if mark_of(p)), None)


def kind_of(path: Path, library: Path) -> str:
    """cloud, stick, network, same (the disk the library is on) or disk."""
    if any(CLOUDS.match(part) for part in path.parts) or any(
            (home := os.environ.get(k)) and within(Path(home), path) for k in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")):
        return "cloud"
    drive = ctypes.windll.kernel32.GetDriveTypeW(path.anchor) if sys.platform == "win32" else 0
    if os.stat(path).st_dev == os.stat(library).st_dev:
        return "same"
    return {2: "stick", 4: "network"}.get(drive, "disk")


def sound(path: Path) -> bool:
    """Whether a catalogue passes SQLite's own check."""
    try:
        with closing(sqlite3.connect(path)) as db:
            return db.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok" and bool(db.execute("SELECT count(*) FROM books").fetchone())
    except sqlite3.Error:
        return False


def ahead(old: Path, new: Path) -> bool:
    """Whether the old catalogue knows of something later than the new one: the library went back to an earlier state."""
    if not sound(old):
        return False
    try:
        with closing(sqlite3.connect(new)) as db:
            db.execute("ATTACH ? AS was", (str(old),))
            count = "coalesce((SELECT {} FROM {}.{}), 0)"
            later = [f"{count.format(what, 'was', table)} > {count.format(what, 'main', table)}" for what, table in (
                ("max(id)", "clippings"), ("max(CASE name WHEN 'books' THEN seq END)", "sqlite_sequence"),
                ("max(CASE name WHEN 'reads' THEN seq END)", "sqlite_sequence"))]
            later.append("EXISTS(SELECT 1 FROM was.books o JOIN main.books n ON n.uuid=o.uuid WHERE o.modified>n.modified)")
            return bool(db.execute(f"SELECT {' OR '.join(later)}").fetchone()[0])
    except sqlite3.Error:
        return False


class Vault:
    def __init__(self, folder: Path):
        self.folder, self.root, self.mark = folder, reachable(folder), mark_of(folder)
        try:
            found = json.loads((self.root / LIST).read_text(encoding="utf-8"))["files"]
            self.files: dict[str, dict] = {rel: e for rel, e in found.items() if {"size", "sha256", "from", "title"} <= e.keys()}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.files = {}  # every file is compared again, and the good ones are kept

    # -- writing ------------------------------------------------------------------------
    def trouble(self, e: OSError) -> QuireError:
        if mark_of(self.folder) is None:
            return QuireError("The second copy was disconnected before it was finished. Quire carries on when it's back.")
        if e.errno in (errno.ENOSPC, errno.EDQUOT) or getattr(e, "winerror", 0) in (39, 112):
            return QuireError("There is no room left where the second copy is. Make some space, or choose another place.")
        if e.errno in (errno.EACCES, errno.EPERM, errno.EROFS) or getattr(e, "winerror", 0) == 19:
            return QuireError("Quire isn't allowed to write to the second copy. It may be write-protected, or open in another program.")
        return QuireError(f"The second copy couldn't be written ({e.strerror or e}).")

    def _write(self, rel: str, size: int, fill, digest: str) -> None:
        """Write beside the old file, read it back, and only then let it take its place."""
        dest = self.root / rel
        tmp = dest.with_name(dest.name + ".part")
        try:
            free = shutil.disk_usage(self.root).free
            if free < size + SPARE:
                raise QuireError(f"There is no room left where the second copy is. The next file needs {human_size(size)} and {human_size(free)} "
                                 "is free. Make some space, or choose another place.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "wb") as out:
                fill(out)
                out.flush()
                os.fsync(out.fileno())
            if sha256_file(tmp) != digest:
                raise QuireError("A file came out different from what was written, so the stick or disk may be failing. Use another one.")
            os.replace(tmp, dest)
        except OSError as e:
            raise self.trouble(e) from e
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass

    def write(self, rel: str, data: bytes) -> None:
        import hashlib
        self._write(rel, len(data), lambda out: out.write(data), hashlib.sha256(data).hexdigest())

    def save(self) -> None:
        self.write(LIST, json.dumps({"files": self.files}, ensure_ascii=False).encode())

    def stat(self, rel: str):
        try:
            return os.stat(self.root / rel)
        except FileNotFoundError:
            return None
        except OSError as e:
            raise self.trouble(e) from e

    def put(self, source: Path, rel: str, want: str | None, title: str, fits, tell=lambda f: None, wanted=(), again=False) -> bool:
        """Make the copy hold this file. `want` is the hash the catalogue has for it. fits(path) says whether a file is any good:
        one that isn't never takes the place of another. `again` reads the library's file even if its date is the same.
        Returns whether anything was written."""
        self.files.get(rel, {}).pop("gone", None)
        try:
            st = source.stat()
        except OSError as e:
            raise Damaged(f"The library's own file of {title} is missing") from e
        entry, there, stamp = self.files.get(rel), self.stat(rel), [st.st_size, st.st_mtime_ns]
        if not again and entry and there and there.st_size == entry["size"] and entry["from"] == stamp and want in (None, entry["sha256"]):
            return False
        try:
            digest = sha256_file(source)
        except OSError as e:
            raise Damaged(f"The library's own file of {title} can't be read") from e
        if want and digest != want:
            raise Damaged(f"The library's own file of {title} is damaged, or was changed outside Quire")
        new = {"size": st.st_size, "sha256": digest, "from": stamp, "title": title}
        same = there is not None and there.st_size == st.st_size and (entry and entry["sha256"] == digest or not online(there)
                                                                     and self._hash(rel) == digest)
        if same:
            self.files[rel] = new
            return False
        if there and not fits(source):
            raise Damaged(f"The library's own file of {title} can't be opened, so the older one was kept")
        if not self.take(rel, digest, wanted):
            def fill(out):
                done = 0
                try:
                    f = open(source, "rb")
                except OSError as e:
                    raise Damaged(f"The library's own file of {title} can't be read") from e
                with f:
                    while chunk := f.read(1 << 20):
                        out.write(chunk)
                        done += len(chunk)
                        tell(done / max(1, st.st_size))
            self._write(rel, st.st_size, fill, digest)
        self.files[rel] = new
        return True

    def take(self, rel: str, digest: str, wanted) -> bool:
        """Move the same file here from its older name, if the copy has it: its book was renamed."""
        old = next((r for r, e in self.files.items() if e["sha256"] == digest and r not in wanted and r != rel), None)
        if old is None or self._hash(old) != digest:
            return False
        try:
            (self.root / rel).parent.mkdir(parents=True, exist_ok=True)
            os.replace(self.root / old, self.root / rel)
        except OSError as e:
            raise self.trouble(e) from e
        self.files[rel] = {k: v for k, v in self.files.pop(old).items() if k != "gone"}
        self._prune(old)
        return True

    def _hash(self, rel: str) -> str | None:
        try:
            return sha256_file(self.root / rel)
        except FileNotFoundError:
            return None
        except OSError as e:
            if mark_of(self.folder) is None:
                raise self.trouble(e) from e
            return None  # a worn-out stick can't read it back, which is as good as gone

    def _prune(self, rel: str) -> None:
        for folder in list(Path(rel).parents)[:-2]:  # not the Books folder itself
            try:
                (self.root / folder).rmdir()
            except OSError:
                return

    def state(self, rel: str) -> str:
        """good, bad or online, after reading the whole file back."""
        entry, there = self.files.get(rel), self.stat(rel)
        if entry is None or there is None or there.st_size != entry["size"]:
            return "bad"
        if online(there):
            return "online"
        return "good" if self._hash(rel) == entry["sha256"] else "bad"

    # -- what has left the library ----------------------------------------------------------
    def retire(self, wanted: set[str]) -> None:
        same = {rel.casefold() for rel in wanted}
        for rel, entry in list(self.files.items()):
            if rel.startswith("Books/") and rel not in wanted:
                if rel.casefold() in same:  # only its capitals changed, so to Windows this is the file that is wanted
                    del self.files[rel]
                else:
                    entry.setdefault("gone", now())

    def old(self) -> list[dict]:
        """Files that left the library so long ago that the person may want them gone from the copy as well."""
        return [{"file": rel, "title": e["title"], "size": e["size"], "gone": e["gone"]} for rel, e in sorted(self.files.items())
                if "gone" in e and days_since(e["gone"]) >= GRACE]

    def remove(self, rels: set[str]) -> int:
        """Only what old() lists, whatever was asked for."""
        chosen = [x["file"] for x in self.old() if x["file"] in rels]
        for rel in chosen:
            try:
                (self.root / rel).unlink(missing_ok=True)
            except OSError as e:
                raise self.trouble(e) from e
            del self.files[rel]
            self._prune(rel)
        self.save()
        return len(chosen)

    # -- the catalogue ------------------------------------------------------------------------
    def put_catalogue(self, path: Path) -> bool:
        """The newest catalogue, and one for each of the last days it changed.
        True when the copy's own was newer, which is then kept as well."""
        size, digest = path.stat().st_size, sha256_file(path)
        entry, there = self.files.get(CATALOGUE), self.stat(CATALOGUE)
        if entry and there and entry["sha256"] == digest and there.st_size == size:
            return False

        def fill(out, path=path):
            with open(path, "rb") as f:
                shutil.copyfileobj(f, out, 1 << 20)
        was, newer = path.with_suffix(".old"), False
        try:
            if there and not online(there) and quietly(lambda: shutil.copyfile(self.root / CATALOGUE, was)) and ahead(was, path):
                newer = True
                self._write(f"{VERSIONS}/library-{datetime.now():%Y-%m-%d-%H%M%S}.db", was.stat().st_size,
                            lambda out: fill(out, was), sha256_file(was))
        finally:
            was.unlink(missing_ok=True)
        for rel in (f"{VERSIONS}/library-{datetime.now():%Y-%m-%d}.db", CATALOGUE):
            self._write(rel, size, fill, digest)
        self.files[CATALOGUE] = {"size": size, "sha256": digest, "from": [], "title": "The catalogue"}
        try:
            for old in sorted((self.root / VERSIONS).glob("library-*.db"))[:-KEEP]:
                old.unlink()
        except OSError as e:
            raise self.trouble(e) from e
        return newer

    def notes(self, tmp: Path) -> set[str]:
        """The keys of the highlights and notes in the copied catalogue, read back from there."""
        try:
            shutil.copyfile(self.root / CATALOGUE, tmp)
        except OSError as e:
            raise self.trouble(e) from e
        if not sound(tmp):
            return set()
        with closing(sqlite3.connect(tmp)) as db:
            return {r[0] for r in db.execute("SELECT key FROM clippings")}


def opens(path: Path, fmt: str) -> bool:
    try:
        formats.read(path, fmt)
        return True
    except (QuireError, OSError):
        return False


def is_picture(path: Path) -> bool:
    return bool(sniff_image(path.read_bytes()))


def days_since(when: str) -> float:
    return (datetime.now(timezone.utc) - datetime.fromisoformat(when)).total_seconds() / 86400


# -- the page that works without Quire ----------------------------------------------------------
STYLE = """:root{color-scheme:light dark}body{font:16px/1.55 system-ui,sans-serif;max-width:46rem;margin:2.5rem auto;padding:0 1rem}
h1{font-size:1.7rem}
h2{font-size:1.1rem;margin:0}article{display:grid;grid-template-columns:64px 1fr;gap:0 16px;padding:18px 0;border-top:1px solid #8885}
img{width:64px;border-radius:3px}article>div{grid-column:2}p{margin:.3em 0}small{opacity:.75}
blockquote{margin:.8em 0;padding-left:14px;border-left:3px solid #8888;
white-space:pre-wrap}summary{cursor:pointer}a{margin-right:.7em}"""


def page(lib, have: dict[str, dict]) -> bytes:
    link = lambda rel, text: f'<a href="{quote(rel)}">{escape(text)}</a>'  # noqa: E731
    folders = dict(lib.db.execute("SELECT id, folder FROM books").fetchall())
    marks: dict = {}
    for c in lib.clippings():
        marks.setdefault(c["book"] if c["book"] in folders else (c["title"], c["author"]), []).append(c)

    def quotes(rows):
        out = []
        for m in clippings.paired(rows):
            where = f"Page {m['page']}" if m["page"] else f"Location {m['location']}" if m["location"] else ""
            out.append((f"<blockquote>{escape(m['text'])}</blockquote>" if m["text"] else "")
                       + (f"<p>Note: {escape(m['note'])}</p>" if m["note"] else "")
                       + (f"<p><small>{escape(where)}</small></p>" if where else ""))
        return f"<details><summary>Highlights and notes ({len(out)})</summary>{''.join(out)}</details>" if out else ""
    books = sorted(lib.rows(folders), key=lambda b: (b["author_sort"].casefold(), b["series"].casefold(), b["series_index"] or 0,
                                                     b["title_sort"].casefold()))
    out = []
    for b in books:
        base = f"Books/{folders[b['id']]}/"
        files = [link(base + f["name"], f["format"].upper()) for f in b["formats"] if base + f["name"] in have]
        cover = f'<img src="{quote(base + "cover.jpg")}" alt="" loading="lazy">' if base + "cover.jpg" in have else ""
        by = ", ".join(b["authors"]) or "Unknown author"
        series = f"{b['series']} {b['series_index']:g}" if b["series"] and b["series_index"] is not None else b["series"]
        out.append(f"<article>{cover}<div><h2>{escape(b['title'])}</h2><p>{escape(by)}{'. ' + escape(series) if series else ''}</p>"
                   f"<p>{''.join(files) or 'Its file could not be copied.'}</p>{quotes(marks.pop(b['id'], []))}</div></article>")
    others = "".join(f"<article><div><h2>{escape(k[0])}</h2><p>{escape(k[1])}</p>{found}</div></article>"
                     for k, rows in marks.items() if isinstance(k, tuple) and (found := quotes(rows)))
    gone = [(rel, e) for rel, e in sorted(have.items()) if "gone" in e and not rel.endswith("/cover.jpg")]
    parts = [f"<h1>Your books</h1><p>{len(books)} {'book' if len(books) == 1 else 'books'}, copied by Quire on {datetime.now():%d %B %Y}. "
             "The links open the files beside this page, so you can read them or send them to a Kindle without Quire.</p>"
             "<p>To get the whole library back, open Quire, turn to Second copy and choose Open a library from a copy.</p>", *out]
    if others:
        parts.append(f"<h1>Highlights from other books</h1>{others}")
    if gone:
        parts.append("<h1>No longer in the library</h1><p>Kept here for a while in case you want them back.</p><ul>"
                     + "".join(f"<li>{link(rel, e['title'] + ', ' + rel.rpartition('.')[2].upper())}</li>" for rel, e in gone) + "</ul>")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>Your books</title>'
            f"<style>{STYLE}</style></head><body>{''.join(parts)}</body></html>").encode()


# -- getting a library back -------------------------------------------------------------------------
def empty_place(text: str, library: Path, copy: Path) -> Path:
    dest = Path(text.strip().strip('"')).expanduser()
    if not text.strip() or not dest.is_absolute() or not dest.parent.is_dir():
        raise QuireError("Give the full path of a new, empty folder.")
    if any(within(a, b) for a, b in ((library, dest), (dest, library), (copy, dest), (dest, copy))):
        raise QuireError("Choose a folder outside your library and outside the copy.")
    if dest.exists() and (not dest.is_dir() or any(dest.iterdir())):
        raise QuireError("There is something in that folder already. Quire only opens a copy into a new, empty one.")
    if len(str(dest)) > MAX_ROOT:
        raise QuireError("That folder's path is too long for Windows. Choose one nearer the top of the drive.")
    return dest


def restore(job, copy: Path, dest: Path) -> None:
    """Make a whole library in an empty folder. The copy is only read. The catalogue arrives last, so half a library never looks like a whole one."""
    if dest.exists() and any(dest.iterdir()):  # filled since it was chosen, perhaps by a second press of the button
        raise QuireError("There is something in that folder already. Quire only opens a copy into a new, empty one.")
    root, private, made = reachable(copy), dest / ".quire", [dest / ".quire"]
    spare = {e["sha256"]: rel for rel, e in Vault(copy).files.items()}  # a copy cut short may still have a file under its older name

    def fetch(source: Path, to: Path) -> bool:
        """False when the copy can't be read there. One bad spot on a stick shouldn't cost the rest."""
        with open(to, "wb") as out:
            f = quietly(lambda: open(source, "rb"))
            if f:
                with f:
                    while chunk := quietly(lambda: f.read(1 << 20)):
                        out.write(chunk)
                if chunk is not None:
                    return True
        if mark_of(copy) is None:
            raise QuireError(f"The copy was disconnected. Nothing was left in {dest}.")
        return False
    try:
        private.mkdir(parents=True, exist_ok=True)
        tmp = private / "library.part"
        for path in [root / CATALOGUE, *sorted((root / VERSIONS).glob("library-*.db"), reverse=True)]:
            if fetch(path, tmp) and sound(tmp):
                break
        else:
            raise QuireError("None of the catalogues in that copy can be opened. The books themselves are in its Books folder.")
        with closing(sqlite3.connect(tmp)) as db:
            books = db.execute("SELECT id, title, folder, cover FROM books ORDER BY id").fetchall()
            files: dict = {}
            for book, name, size, digest in db.execute("SELECT book, name, size, sha256 FROM files"):
                files.setdefault(book, []).append((name, size, digest))
        need, free = sum(size for rows in files.values() for _, size, _ in rows), shutil.disk_usage(dest).free
        if need + SPARE > free:
            raise QuireError(f"There isn't enough room there: the books need {human_size(need)} and {human_size(free)} is free.")
        job.total, results = len(books), []
        for book, title, folder, cover in books:
            job.step(title)
            here, bad = dest / folder, []
            if not within(dest, here) or here == dest:
                raise QuireError("The catalogue in that copy isn't sound.")
            made.append(here)
            here.mkdir(parents=True, exist_ok=True)
            for name, _, digest in files.get(book, []):
                if Path(name).name != name:
                    bad.append(name)
                    continue
                places = [root / rel for rel in (f"Books/{folder}/{name}", spare.get(digest)) if rel and within(root, root / rel)]
                if not any(fetch(p, here / name) and sha256_file(here / name) == digest for p in places):
                    (here / name).unlink(missing_ok=True)
                    bad.append(name)
            if cover and not fetch(root / "Books" / folder / "cover.jpg", here / "cover.jpg"):
                (here / "cover.jpg").unlink(missing_ok=True)
            results.append((title, not bad, f"{', '.join(bad)} is missing from the copy, or damaged in it" if bad else "", book))
            job.tick()
        os.replace(tmp, private / CATALOGUE)
    except BaseException as e:
        for folder in made:
            shutil.rmtree(folder, ignore_errors=True)
            if folder.parent != dest:
                quietly(folder.parent.rmdir)
        if isinstance(e, OSError):
            raise QuireError(f"The library couldn't be copied ({e.strerror or e}). Nothing was left in {dest}.") from e
        raise
    job.done = 0
    for title, ok, message, book in results:
        job.finish(title, ok, message, book=book)
